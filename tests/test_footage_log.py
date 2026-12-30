"""#564: the footage log of a folder of rushes, and find-by-words."""

import json
import socket
import subprocess
import time

import pytest

from rushes import footage_log as FL

from .conftest import has_ffmpeg
from .measurements import in_own_process, with_peak

TOPICS = ["camera", "battery", "tripod", "lens", "microphone", "light", "cable", "monitor", "filter", "bag"]


def words_of(text, t0=0.0, step=0.4):
    return [{"w": w, "t0": round(t0 + k * step, 2), "t1": round(t0 + k * step + 0.3, 2)} for k, w in enumerate(text.split())]


def doc_of(clips):
    """A log document of ``{file: text}`` (words 0.4 s apart), as find reads it."""
    return {"clips": [{"file": f, "words": [[w["w"], w["t0"], w["t1"]] for w in words_of(t)]} for f, t in clips.items()]}


def test_find_returns_the_clip_and_time_of_a_phrase():
    doc = doc_of({"a.mp4": "We open the box first.", "b.mp4": "Then we charge the battery, slowly.", "c.mp4": "Done."})
    hits = FL.find(doc, "charge the Battery")
    assert hits[0] == {"file": "b.mp4", "t0": 0.8, "t1": 1.9, "text": "charge the battery,", "score": 1.0}
    near = FL.find(doc, "we charge the batery")  # a typed or recognised spelling still finds it
    assert (near[0]["file"], near[0]["text"], near[0]["score"]) == ("b.mp4", "we charge the battery,", 1.0)
    assert FL.find(doc, "we charge a battery")[0]["score"] == 0.75
    assert FL.find(doc, "nothing like this at all") == []


def test_pauses_and_repeated_attempts():
    from rushes.profiles import load

    words = words_of("So the first thing", 0.0) + words_of("So the first thing we do is open it.", 3.0)
    for i, w in enumerate(words):
        w["i"] = i
    assert FL.pauses(words) == [{"t": 1.5, "s": 1.5}]
    from rushes.stages.transcribe import sentences_from_words

    sents = sentences_from_words(words, 1.0)
    got = FL.attempts(sents, load("talking-head", hardware="cpu"))
    assert got == [{"t": 0.0, "text": sents[0]["text"], "again": 3.0}]


def test_a_word_heard_once_beside_a_common_one_is_a_probable_mishearing():
    entries = [
        {"words": [["pipeline", 1.0, 1.3]] * 3, "unheard": []},
        {"words": [["the", 0.0, 0.1], ["pipelime", 2.0, 2.4], ["pipelines", 3.0, 3.4]], "unheard": [{"w": "uh", "t0": 5}]},
    ]
    FL.mishearings(entries)
    assert entries[0]["misheard"] == []
    assert [(m["w"], m.get("maybe")) for m in entries[1]["misheard"]] == [("pipelime", "pipeline"), ("uh", None)]


def scene(path, vf="null", seconds=2.0, tone=None):
    """A still scene (one test picture held) with a small box moving over it, through ``vf``; a sine when ``tone``."""
    bg = f"testsrc2=s=320x180:r=30:d=0.04,loop=loop=-1:size=1,trim=duration={seconds}[bg];"
    box = f"color=c=red:s=40x40:r=30:d={seconds}[box];[bg][box]overlay=x='20+t*60':y=70"
    sound = ["-f", "lavfi", "-i", f"sine=f={tone}:d={seconds}", "-map", "1:a", "-c:a", "aac"] if tone else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "nullsrc=s=16x16", *sound[:4], "-filter_complex"]
        + [f"{bg}{box},{vf},scale=320:180[v]", "-map", "[v]", *sound[4:], "-t", str(seconds)]
        + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)],
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_shaky_and_tilted_clips_are_flagged(tmp_path):
    from rushes.media import probe

    specs = {
        "steady": "null",
        "pan": "crop=200:158:x='t*30':y=10",
        "shaky": "crop=280:158:x='20+16*random(0)':y='10+10*random(1)'",
        "tilted": "rotate=5*PI/180",
        "tilted_back": "rotate=-3*PI/180",
    }
    got = {}
    for name, vf in specs.items():
        scene(tmp_path / f"{name}.mp4", vf)
        got[name] = FL.picture(tmp_path / f"{name}.mp4", probe(tmp_path / f"{name}.mp4"))
    assert {n: p["flags"] for n, p in got.items()} == {
        "steady": [],
        "pan": [],
        "shaky": ["shaky"],
        "tilted": ["tilted"],
        "tilted_back": ["tilted"],
    }
    assert got["tilted"]["tilt"] > 0 > got["tilted_back"]["tilt"]  # positive: the picture is turned clockwise


def srt(path, cues):
    def ts(t):
        return f"00:00:{int(t):02d},{round(t % 1 * 1000):03d}"

    path.write_text("\n".join(f"{k}\n{ts(a)} --> {ts(b)}\n{text}\n" for k, (a, b, text) in enumerate(cues, 1)), encoding="utf-8")


def twenty_clips(folder):
    """20 clips with subtitle sidecars: clip 3 restarts its line and pauses, clip 7 holds the one mishearing."""
    folder.mkdir()
    for k in range(1, 21):
        topic = TOPICS[k % len(TOPICS)]
        scene(folder / f"clip{k}.mp4", seconds=4.5 if k == 3 else 3.0, tone=200 + 20 * k)
        cues = [(0.2, 1.2, f"Clip {k} is about the {topic}."), (1.4, 2.8, f"The pipeline takes clip {k} next.")]
        if k == 3:
            cues = [(0.1, 0.8, "So the first thing"), (2.6, 4.2, "So the first thing we do is plug in.")]
        if k == 7:
            cues[1] = (1.4, 2.8, "The pipelime takes clip seven next.")
        srt(folder / f"clip{k}.srt", cues)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_twenty_clips_are_logged_and_searched_offline(tmp_path, capsys, monkeypatch):
    from rushes.cli import main

    folder = tmp_path / "rushes"
    twenty_clips(folder)

    def no_network(*_a, **_k):
        raise AssertionError("the footage log made a network call")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    t = time.monotonic()
    assert main(["log", str(folder), "--hardware", "cpu", "--json"]) == 0
    assert time.monotonic() - t < 120
    env = json.loads(capsys.readouterr().out)
    clips = {c["file"]: c for c in env["data"]["clips"]}
    assert list(clips) == [f"clip{k}.mp4" for k in range(1, 21)]
    c3, c7 = clips["clip3.mp4"], clips["clip7.mp4"]
    assert c3["duration"] == pytest.approx(4.5, abs=0.1)
    assert c3["pauses"] == [{"t": pytest.approx(0.8, abs=0.03), "s": pytest.approx(1.8, abs=0.03)}]
    assert [a["text"] for a in c3["attempts"]] == ["So the first thing"]
    assert c3["first_line"] == "So the first thing" and c3["last_line"] == "So the first thing we do is plug in."
    assert [m.get("maybe") for m in c7["misheard"]] == ["pipeline"]
    assert all(c["picture"]["flags"] == [] for c in clips.values())
    page = (folder / "_rushes" / "log" / "log.md").read_text(encoding="utf-8")
    assert "## clip3.mp4" in page and 'Repeated attempt at 0:00.1: "So the first thing"' in page
    assert "Probably misheard at 0:01.6: 'pipelime' (heard once; 'pipeline' is heard 18 times)" in page

    took = []
    for _ in range(3):  # the best of three: one search on a shared CI machine can stall for reasons of its own
        t = time.monotonic()
        assert main(["log", str(folder), "--find", "the pipeline takes clip 12", "--json"]) == 0
        took.append(time.monotonic() - t)
        hits = json.loads(capsys.readouterr().out)["data"]["hits"]
    assert min(took) < 0.5, took
    assert hits[0]["file"] == "clip12.mp4" and hits[0]["score"] == 1.0
    assert hits[0]["t0"] == pytest.approx(1.4, abs=0.01) and hits[0]["t1"] == pytest.approx(2.55, abs=0.01)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_second_log_reuses_unchanged_clips(tmp_path, monkeypatch):
    import os

    from rushes.profiles import load

    folder = tmp_path / "rushes"
    folder.mkdir()
    scene(folder / "a.mp4", tone=300)
    srt(folder / "a.srt", [(0.1, 1.0, "Hello there.")])
    scene(folder / "b.mp4", tone=500)  # no sidecar: the transcribe stage runs (no recogniser here)
    prof = load("talking-head", hardware="cpu", overrides=["transcribe.engine=none"])
    scene(folder / "a2.mp4")
    scene(folder / "a10.mp4")
    assert [c.name for c in FL.clips_in(folder)] == ["a.mp4", "a2.mp4", "a10.mp4", "b.mp4"]
    for name in ("a2.mp4", "a10.mp4"):
        (folder / name).unlink()
    first = FL.build(folder, prof)
    assert first["clips"][1]["transcript"]["engine"] == "none" and first["clips"][1]["speech"]["words"] == 0
    assert "no speech recogniser" in first["clips"][1]["transcript"]["reason"]
    seen = []
    real = FL.transcript
    monkeypatch.setattr(FL, "transcript", lambda clip, *a: seen.append(clip.name) or real(clip, *a))
    assert FL.build(folder, prof)["clips"] == first["clips"]
    assert seen == []
    st = (folder / "a.srt").stat()
    os.utime(folder / "a.srt", ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))  # an edited transcript is read again
    FL.build(folder, prof)
    assert seen == ["a.mp4"]


def _picture_peak(dst):
    # Importing this test module in the child loads the stages via conftest before tracing starts.
    from rushes.media import probe

    return with_peak(FL.picture, dst, probe(dst))


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_long_clip_is_measured_without_holding_its_frames(tmp_path):
    """The picture pass keeps a handful of frames whatever the clip's length (an hour held at once was about 5 GB)."""
    dst = tmp_path / "long.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=10:d=120", "-pix_fmt", "yuv420p"]
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", str(dst)], check=True)
    got, peak = in_own_process(_picture_peak, dst)
    assert got["shake"] is not None and "error" not in got
    assert peak < 20e6, peak  # all 600 frames at once are 138 MB


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_an_unreadable_picture_is_reported_not_raised(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    got = FL.picture(bad, {"streams": [{"codec_type": "video", "width": 320, "height": 180}], "format": {"duration": "1"}})
    assert got["shake"] is None and got["error"]


def test_shot_without_local_model_is_actionable(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path))
    assert main(["log", str(tmp_path), "--shot", "red car", "--json"]) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["kind"] == "engine_unavailable"
    assert "siglip2" in error["fix"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_shot_search_returns_the_range_that_shows_it(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=blue:s=64x64:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=64x64:d=5",
            "-filter_complex",
            "concat=n=2:v=1:a=0",
            "-pix_fmt",
            "yuv420p",
            str(tmp_path / "shot.mp4"),
        ],
        check=True,
    )
    scene(tmp_path / "other.mp4")

    import sys
    from unittest.mock import Mock

    torch = pytest.importorskip("torch")
    from .picture_weights import checkpoint

    checkpoint(monkeypatch, tmp_path, "siglip2-base-patch16-224")  # the real adapter, with a model that sees red

    def processor(text=None, images=None, **kwargs):
        if text is not None:
            assert text == ["red car"] and kwargs["max_length"] == 64
            return {"input_ids": text}
        return {"pixel_values": images}

    def seen(pixel_values):
        red = [float(f[:, :, 0].mean() / 255 > 0.5 and f[:, :, 2].mean() / 255 < 0.5) for f in pixel_values]
        return torch.tensor([[r, 1 - r] for r in red])

    model = Mock(logit_scale=torch.tensor(3.0), logit_bias=torch.tensor(-10.0))
    model.get_text_features.side_effect = lambda input_ids: torch.tensor([[1.0, 0.0]])
    model.get_image_features.side_effect = seen
    transformers = Mock()
    transformers.AutoProcessor.from_pretrained.return_value = processor
    transformers.AutoModel.from_pretrained.return_value.eval.return_value = model
    monkeypatch.setitem(sys.modules, "transformers", transformers)

    def no_network(*args, **kwargs):
        raise AssertionError("shot search made a network call")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    assert main(["log", str(tmp_path), "--shot", "Red car", "--json"]) == 0
    view = transformers.AutoProcessor.from_pretrained.call_args.args[0]
    assert not view.exists()
    transformers.AutoProcessor.from_pretrained.assert_called_once_with(view, local_files_only=True, trust_remote_code=False)
    transformers.AutoModel.from_pretrained.assert_called_once_with(
        view, local_files_only=True, use_safetensors=True, trust_remote_code=False
    )
    model.get_text_features.assert_called_once()  # the description is read once, whatever the footage's length
    (hit,) = json.loads(capsys.readouterr().out)["data"]["hits"]  # three red frames, one range, up to the end
    assert (hit["file"], hit["t0"], hit["t1"]) == ("shot.mp4", 2, 7.0)
    assert hit["score"] > 0.95
    model.get_image_features.side_effect = lambda pixel_values: torch.tensor([[0.0, 1.0]] * len(pixel_values))
    assert main(["log", str(tmp_path), "--shot", "red car"]) == 0
    assert "not found: red car" in capsys.readouterr().out
