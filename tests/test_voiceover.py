"""``rushes voiceover``: a written script spoken, placed at cue times over a screen recording (#465)."""

from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf

from rushes import voiceover as V
from rushes.generate import providers as GP

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def test_parse_script_cues_continuations_and_chunks():
    script = "# intro\n0:00 Welcome back. Today: the dashboard!\n\n[0:04.5] Open settings.\nThen pick a plan.\n12 Done.\n"
    s = V.parse_script(script)
    assert [x.cue_s for x in s] == [0.0, 4.5, 12.0]
    assert s[0].chunks == ["Welcome back.", "Today: the dashboard!"]
    assert s[1].text == "Open settings. Then pick a plan." and s[1].chunks == ["Open settings.", "Then pick a plan."]
    assert V.parse_script("1:02:03 Late line.")[0].cue_s == 3723.0


@pytest.mark.parametrize(
    "script",
    ["No cue first.", "0:05 B.\n0:03 A.", "0:05 A.\n0:05 B.", "0:75 Bad seconds.", "# only a comment\n"],
)
def test_parse_script_rejects_bad_scripts(script):
    with pytest.raises(ValueError):
        V.parse_script(script)


def test_place_holds_the_picture_when_a_line_overruns():
    plan = V.place([(0.0, [1.0, 2.0]), (2.0, [1.0]), (10.0, [0.5])], recording_s=12.0, fps=25.0, gap_s=0.3)
    lines = plan["lines"]
    assert [(x["section"], x["chunk"]) for x in lines] == [(0, 0), (0, 1), (1, 0), (2, 0)]
    assert lines[0]["t0"] == 0.0 and lines[1]["t0"] == pytest.approx(1.3)
    # section 0 ends at 3.3 s; section 1's cue is 2.0 s: the picture holds at 2.0 s for 1.6 s (40 frames)
    assert plan["holds"][0] == {"at_s": 2.0, "hold_s": 1.6, "frames": 40, "before": 1}
    assert lines[2]["t0"] == pytest.approx(3.6)  # cue + holds before it: the section starts with its own picture
    assert lines[3]["t0"] == pytest.approx(11.6) and plan["shift_s"] == [0.0, 1.6, 1.6]
    assert len(plan["holds"]) == 1 and plan["duration_s"] == pytest.approx(13.6)
    for a, b in zip(lines, lines[1:]):
        assert b["t0"] >= a["t1"]


def test_place_holds_the_last_frame_for_a_tail_overrun_in_whole_frames():
    plan = V.place([(0.0, [1.0]), (4.0, [3.01])], recording_s=5.0, fps=30.0)
    tail = plan["holds"][-1]
    assert tail["before"] is None and tail["at_s"] == 5.0 and tail["frames"] == 61  # 2.01 s, rounded up to a frame
    assert plan["duration_s"] >= plan["lines"][-1]["t1"]


def test_place_rejects_a_cue_past_the_recording():
    with pytest.raises(ValueError):
        V.place([(0.0, [1.0]), (9.0, [1.0])], recording_s=8.0, fps=25.0)


def test_hold_filter_cuts_and_clones_whole_frames():
    plan = V.place([(0.0, [3.0]), (2.0, [1.0]), (3.0, [2.0])], recording_s=4.0, fps=25.0)
    graph = V.hold_filter(plan["holds"], 100, 25.0)
    assert "[i0]trim=start_frame=0:end_frame=50,loop=loop=33:size=1:start=49" in graph  # 1.32 s at the 2.0 s cue
    assert graph.startswith("[0:v]split=3[i0][i1][i2];") and graph.endswith("concat=n=3:v=1:a=0[v]")
    assert f"[i2]trim=start_frame=75:end_frame=100,loop=loop={plan['holds'][-1]['frames']}:size=1:start=24" in graph


class FakeVoice(GP.Provider):
    name = "fake-voice"
    kind = GP.ProviderKind.LOCAL
    capabilities = frozenset({GP.Capability.VOICE})
    limits = GP.Limits()
    quality_rank = 10_000
    enabled = True

    def available(self, settings=None):
        return self.enabled

    def generate(self, request):
        seconds = 0.1 + 0.06 * len(request.prompt)  # a longer line takes longer to say
        t = np.arange(round(seconds * 24000)) / 24000
        y = 0.3 * np.sin(2 * np.pi * 220 * t)
        y[:2400] = 0  # 0.1 s of silence before the speech
        sf.write(str(request.output), y.astype(np.float32), 24000)
        return GP.Generated(request.output, model="fake-tts")


@pytest.fixture
def fake_voice():
    provider = GP.register(FakeVoice(), replace=True)
    FakeVoice.enabled = True
    yield provider
    GP.unregister(provider.id)


def _recording(path, seconds=6.0):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s=320x180:r=25:d={seconds}",
            "-metadata",
            "location=+12.3456-098.7654/",  # invented: a phone writes where it was
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )


CTX = {"generate": {"enabled": True}}
SCRIPT = "0:00 Welcome back to the dashboard.\n0:01 Open the settings page and pick the yearly plan today.\n0:05 Done.\n"


@ffmpeg_only
def test_build_writes_a_narrated_take(tmp_path, fake_voice):
    from rushes.media import audio_streams, probe, video_stream

    rec = tmp_path / "rec.mp4"
    _recording(rec)
    out = tmp_path / "take"
    doc = V.build(rec, SCRIPT, out, ctx=CTX, cache_dir=tmp_path / "cache")
    assert len(doc["holds"]) == 1 and doc["holds"][0]["at_s"] == 1.0  # the first line runs past the 0:01 cue
    info = probe(out / "screen.mkv")
    assert "12.3456" in json.dumps(probe(rec)) and "12.3456" not in json.dumps(info)
    assert float(info["format"]["duration"]) == pytest.approx(doc["duration_s"], abs=0.05)
    assert video_stream(info) is not None and len(audio_streams(info)) == 1
    y, sr = sf.read(str(out / "narration.wav"))
    assert sr == 48000 and abs(len(y) / sr - doc["duration_s"]) < 0.05
    first = doc["lines"][0]
    assert first["provider"] == "local:fake-voice" and first["text"] == "Welcome back to the dashboard."
    assert first["speech"][0] == pytest.approx(0.1, abs=0.02)  # the .srt cue starts on the speech, not the silence
    srt = (out / "transcript.srt").read_text()
    assert "Open the settings page and pick the yearly plan today." in srt and srt.count("-->") == 3
    second = doc["lines"][1]
    assert second["t0"] == pytest.approx(1.0 + doc["holds"][0]["hold_s"])
    assert np.abs(y[round(second["t0"] * sr) - 100 : round(second["t0"] * sr)]).max() < 1e-4  # nothing before its start
    assert not (out / "edits.json").exists()
    assert json.loads((out / "voiceover.json").read_text())["schema"] == "rushes.voiceover/1"


@ffmpeg_only
def test_an_hdr_recording_is_narrated_in_ordinary_colours(tmp_path, fake_voice):
    from .test_sdr import film, shown, wanted

    rec = film(tmp_path / "rec.mp4", "hlg", 6)
    V.build(rec, SCRIPT, tmp_path / "take", ctx=CTX, cache_dir=tmp_path / "cache")
    assert np.abs(shown(tmp_path / "take" / "screen.mkv") - wanted("hlg")).max() < 5


@ffmpeg_only
def test_no_voice_provider_is_an_error_naming_the_fix(tmp_path, fake_voice):
    FakeVoice.enabled = False
    rec = tmp_path / "rec.mp4"
    _recording(rec, 2.0)
    with pytest.raises(RuntimeError, match="no voice provider"):
        V.build(rec, "0:00 Hello.", tmp_path / "take", ctx=CTX, cache_dir=tmp_path / "cache")
    assert not (tmp_path / "take" / "narration.wav").exists()


@ffmpeg_only
def test_the_command_writes_a_take_that_rushes_run_edits(tmp_path, fake_voice, capsys):
    from rushes.artifacts import read_artifact
    from rushes.cli import main

    rec = tmp_path / "rec.mp4"
    _recording(rec)
    script = tmp_path / "script.txt"
    script.write_text(SCRIPT)
    profile = tmp_path / "narrated.toml"
    profile.write_text('extends = "talking-head"\n[generate]\nenabled = true\n')
    take = tmp_path / "take"
    assert main(["voiceover", str(rec), "--script", str(script), "--out", str(take), "--profile", str(profile), "--json"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["ok"] and env["data"]["lines"] == 3
    out = tmp_path / "run"
    args = ["run", str(take), "--profile", str(profile), "--hardware", "cpu", "--out", str(out), "--to", "transcribe"]
    assert main([*args, "--set", "transcribe.align=none"]) == 0
    ing = read_artifact(out / "work" / "ingest.json", "ingest")
    assert ing["main"].endswith("screen.mkv") and ing["duration"] == pytest.approx(env["data"]["duration_s"], abs=0.05)
    words = [w["w"].strip(".,!?").lower() for w in json.loads((out / "work" / "words.json").read_text())["words"]]
    assert words[:5] == ["welcome", "back", "to", "the", "dashboard"] and words[-1] == "done"
    assert json.loads((take / "_rushes" / "languages.json").read_text()) == {"screen.mkv": "en"}  # the studio can change it


def test_the_command_reports_a_bad_script(tmp_path, capsys):
    from rushes.cli import main

    rec = tmp_path / "rec.mp4"
    rec.write_bytes(b"")
    script = tmp_path / "script.txt"
    script.write_text("no cue here")
    assert main(["voiceover", str(rec), "--script", str(script), "--out", str(tmp_path / "t"), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "bad_input"
