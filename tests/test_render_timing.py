"""Render timing: the finished master sits on the EDL's output times (#520).

A fixture take whose every frame carries its own frame number (binary bars) is cut into three pieces and rendered; the
master is decoded and each frame's number is compared with the source frame ``edl.json`` places there, and clicks in the
edit's mix are located in the master's audio. Master time must equal EDL output time plus ``master_offset_s`` (what the
master carries in front of the edit: a held lead-in or an intro) to within half a frame, on both render paths.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes.artifacts import write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")

W, H, BITS = 320, 180, 10
RATE = "30000/1001"
CLICKS = (0.5, 1.5, 2.5)  # edit output times of the clicks in the mix


def _ff(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


def _numbered_take(path: Path, seconds: float = 6.0, sound_s: float | None = None, delay: int = 0, noise: bool = False) -> None:
    """Each frame shows its intended index in binary, including the initial video delay in frames.
    Bar b is white when bit b is set. The sound lasts sound_s seconds (default: as long as the picture)."""
    sound = "anoisesrc=r=48000:d=6:seed=520:a=0.3" if noise else f"sine=f=330:sample_rate=48000:d={sound_s or seconds}"
    lum = f"if(bitand(N+{delay}\\,pow(2\\,floor(X*{BITS}/W)))\\,235\\,16)"
    _ff(
        *(["-itsoffset", delay * 1001 / 30000] if delay else []),
        *("-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={RATE}:d={seconds}"),
        *("-f", "lavfi", "-i", sound),
        *("-vf", f"geq=lum='{lum}':cb=128:cr=128"),
        *(["-fps_mode", "passthrough"] if delay else []),
        *("-c:v", "libx264", "-preset", "ultrafast"),
        *("-crf", "10", "-g", "15", "-c:a", "aac", path),
    )


def _frame_numbers(path: Path) -> list[int]:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, H, W)
    band = frames[:, H // 2 - 10 : H // 2 + 10].astype(np.float32)
    out = np.zeros(len(frames), int)
    for b in range(BITS):
        x0, x1 = int(b * W / BITS) + 4, int((b + 1) * W / BITS) - 4
        out |= (band[:, :, x0:x1].mean(axis=(1, 2)) > 125).astype(int) << b
    return out.tolist()


def _clicks_at(path: Path, tmp: Path, near: list[float]) -> list[float]:
    import soundfile as sf

    wav = tmp / "master_audio.wav"
    _ff("-i", path, "-ac", "1", "-c:a", "pcm_f32le", wav)
    y, sr = sf.read(wav)
    out = []
    for t in near:
        lo = max(0, int((t - 0.3) * sr))
        seg = np.abs(y[lo : lo + int(0.6 * sr)])
        assert seg.max() > 0.3, f"no click near {t:.3f}s"
        out.append((lo + int(np.argmax(seg > 0.3))) / sr)
    return out


def _bumper(path: Path, seconds: float) -> None:
    """A bright clip of another size and rate, with its own sound: conformed to ``seconds * 29.97`` frames."""
    _ff(
        *("-f", "lavfi", "-i", f"color=c=white:s=160x120:r=25:d={seconds}", "-f", "lavfi", "-i", f"sine=f=880:d={seconds}"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", path),
    )


def _render(
    tmp_path: Path,
    *,
    lead_pad_frames: int = 0,
    intro: bool = False,
    windows: bool = False,
    outro: bool = False,
    edl_extra: dict | None = None,
    values: dict | None = None,
    sound_s: float | None = None,
    delay: int = 0,
    pieces: list[dict] | None = None,
    mezz: bool = False,
    source_sound: bool = False,
    graphic_at: tuple[float, float] = (0.1, 0.4),
) -> tuple[dict, dict, Path]:
    """Render the numbered take cut into ``pieces``. ``sound_s``: the take's sound runs on this long past its 6 s picture,
    and the real ingest stage probes it (otherwise ingest.json is written by hand). ``mezz``: every piece comes from a
    re-encoded mezzanine file instead of the take."""
    import soundfile as sf

    from rushes import overlays
    from rushes.media import fps_of, probe, video_stream
    from rushes.stages.cut import timeline
    from rushes.stages.ingest import ingest
    from rushes.stages.render import render

    take = tmp_path / "take"
    take.mkdir()
    _numbered_take(take / "take.mp4", sound_s=sound_s, delay=delay, noise=source_sound)
    prof = load("talking-head", hardware="cpu", overrides=[f"render.width={W}", f"render.height={H}"])
    prof.values.update({"matte.enabled": False, "skin.enabled": False, "bokeh.enabled": False})
    if intro:  # 30 frames at 29.97
        _bumper(tmp_path / "intro.mp4", 1.0)
        prof.values["render.intro"] = str(tmp_path / "intro.mp4")
    if outro:
        _bumper(tmp_path / "outro.mp4", 1.0)
        prof.values["render.outro"] = str(tmp_path / "outro.mp4")
    prof.values.update(values or {})
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    fps = fps_of(video_stream(probe(take / "take.mp4")))
    if sound_s:
        ctx.stage = "ingest"
        ingest(ctx)
        ing = json.loads(ctx.w("ingest.json").read_text())
    else:
        ing = {"main": str(take / "take.mp4"), "cam": None, "duration": 6.0, "fps": fps, "offsets": {}, "warnings": []}
        ing |= {"width": W, "height": H, "codec": "h264", "rotation": 0, "audio_streams": 1, "audio_file": None}
        write_artifact(ctx.w("ingest.json"), "ingest", ing)
    if pieces is None:
        pieces = [{"src0": 0.5, "src1": 1.7, "sids": [0]}, {"src0": 2.3, "src1": 3.4, "sids": [1]}]
        pieces += [{"src0": 4.0, "src1": 5.2, "sids": [2]}]
    runtime = timeline(pieces, fps)
    edl = {"engine": "words", "fps": fps, "out_fps": fps, "source": ing["main"], "pieces": pieces, "runtime": runtime}
    edl |= {"source_duration": ing["duration"], "cut_sentences": [], "reject": []}
    edl |= {"kept_sentences": list(range(len(pieces))), "chapters": []}
    edl["warnings"] = []
    if lead_pad_frames:  # what cut writes when the first word has too little room before it
        edl["lead_pad_s"] = edl["master_offset_s"] = round(lead_pad_frames / fps, 4)
    if intro:  # cut plans the intro joined in front the same way
        from rushes.timeline import planned_bumpers

        edl["master_offset_s"] = planned_bumpers(prof.values["render.intro"], None, fps)[0]
    edl |= edl_extra or {}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    plan = {"layout": "single", "fit": "pad", "pre": [], "width": W, "height": H, "pip": None, "plugins_skipped": []}
    write_artifact(ctx.w("picture.json"), "picture", plan)
    if source_sound:
        from rushes.stages.audio import splice

        voice = ctx.w("voice.wav")
        _ff("-i", take / "take.mp4", "-ac", "1", "-c:a", "pcm_f32le", voice)
        splice(voice, pieces, 30, ctx.w("mix.wav"))
    else:
        sr = 48000
        mix = np.zeros(round(runtime * sr), np.float32)
        for c in (*CLICKS, *((runtime - 0.2,) if sound_s else ())):  # and the last word's sound, past the picture
            mix[round(c * sr) : round(c * sr) + 48] = 0.9
        sf.write(ctx.w("mix.wav"), mix, sr, subtype="FLOAT")
    if mezz:  # a pixel stage re-encoded every piece (skin as the writer): the render reads work/mezz, not the take
        from rushes import mezzanine
        from rushes.media import cfr_filter
        from rushes.timeline import from_dicts

        prof.values["skin.enabled"] = True
        ctx.stage = "skin"
        entries = {}
        for k, p in enumerate(from_dicts(pieces, fps)):
            a = round(p.src0 * fps)
            part = tmp_path / f"piece{k}.mkv"
            vf = f"{cfr_filter(fps)},trim=start_frame={a}:end_frame={a + p.frames},setpts=PTS-STARTPTS"
            _ff("-i", take / "take.mp4", "-vf", vf, "-an", "-c:v", "ffv1", part)
            entries[mezzanine.piece_name(k)] = mezzanine.write_piece(ctx, k, part, p.frames, fps, {"piece": k})
        mezzanine.write_manifest(ctx, fps, entries)
    if windows:  # a small graphic in a corner (away from the bars) takes the window path
        still = tmp_path / "g.png"
        _ff("-f", "lavfi", "-i", "color=c=red:s=16x16", "-frames:v", "1", still)
        prof.values["graphics.enabled"] = True
        ctx.stage = "graphics"
        overlays.register(ctx, "g", "graphic", *graphic_at, (0.9, 0.05, 0.05, 0.05), still, 0)
    ctx.stage = "render"
    render(ctx)
    return json.loads(ctx.w("edl.json").read_text()), json.loads(ctx.o("master.json").read_text()), ctx.o("master.mp4")


@ffmpeg_only
@pytest.mark.parametrize(
    ("windows", "lead_pad_frames", "intro"),
    [(False, 0, False), (True, 0, False), (True, 4, False), (True, 1, False), (True, 0, True)],
    ids=["fast", "windows", "lead-pad-4", "lead-pad-1", "intro"],
)
def test_master_time_is_edl_output_time(tmp_path, windows, lead_pad_frames, intro):
    """#520: picture and sound of the master land on edl.json's output times (plus master_offset_s), within half a frame."""
    from rushes.timeline import from_dicts, master_offset_s, output_fps

    edl, master, mp4 = _render(tmp_path, lead_pad_frames=lead_pad_frames, intro=intro, windows=windows)
    assert master["path"] == ("windows" if windows else "fast")
    fps = output_fps(edl)
    off = master_offset_s(edl, master)
    assert master_offset_s(edl) == off  # the plan in edl.json is what the render joined
    assert round(off * fps) == lead_pad_frames + (30 if intro else 0)
    numbers = _frame_numbers(mp4)
    for p in from_dicts(edl["pieces"], fps):
        for j in range(p.frames):
            k = round((p.out0 + j / fps + off) * fps)  # the master frame at this EDL output time
            want = round(p.src0 * fps) + j  # the source frame the EDL puts there
            assert numbers[k] == want, f"master frame {k} shows source frame {numbers[k]}, the EDL places {want} there"
    expected = [c + off for c in CLICKS]
    for got, want in zip(_clicks_at(mp4, tmp_path, expected), expected, strict=True):
        assert abs(got - want) * fps <= 0.5, f"click at {got:.4f}s, the EDL places it at {want:.4f}s"


def _luma(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W).mean(axis=(1, 2))


@ffmpeg_only
@pytest.mark.parametrize("cut_off", [False, True])
def test_h264_avi_keeps_the_recorded_rate_and_sync(tmp_path, cut_off):
    """#1008: the AVI clock ticks twice per picture. A flash and a click both belong at two seconds."""
    from rushes.media import count_frames, fps_of, probe, video_stream
    from rushes.stages.analyze import analyze
    from rushes.stages.audio import splice
    from rushes.stages.cut import cut
    from rushes.stages.ingest import ingest
    from rushes.stages.picture import picture
    from rushes.stages.render import render
    from rushes.storyboard.pins import places

    take = tmp_path / "take"
    take.mkdir()
    source, avi = tmp_path / "source.mp4", take / "recording.avi"
    _ff(
        *("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=10", "-vf", "drawbox=c=white:t=fill:enable='eq(n,60)'"),
        *("-c:v", "libx264", "-bf", 3, "-video_track_timescale", 60, source),
    )
    _ff(
        *("-i", source, "-f", "lavfi", "-i", "aevalsrc='if(between(t,2,2.01),0.9,0)':s=48000:d=10"),
        *("-c:v", "copy", "-c:a", "pcm_s16le", avi),
    )
    if cut_off:
        avi.write_bytes(avi.read_bytes()[: avi.stat().st_size * 3 // 5])
    frames = count_frames(avi)
    assert video_stream(probe(avi))["has_b_frames"]
    prof = load("talking-head", hardware="cpu", overrides=["render.width=320", "render.height=180", "cut.engine=none"])
    prof.values.update({"skin.enabled": False, "models.auto_fetch_core": False, "analyze.width": 160})
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    write_artifact(ctx.w("words.json"), "words", [])
    write_artifact(ctx.w("sentences.json"), "sentences", [])
    ingest(ctx.for_stage("ingest"))
    analyze(ctx.for_stage("analyze"))
    cut(ctx.for_stage("cut"))
    picture(ctx.for_stage("picture"))
    edl = json.loads(ctx.w("edl.json").read_text())
    splice(ctx.w("voice.wav"), edl["pieces"], 30, ctx.w("mix.wav"))
    render(ctx.for_stage("render"))
    ing = json.loads(ctx.w("ingest.json").read_text())
    master = ctx.o("master.mp4")
    assert places(ing)[avi.name] == 0 and ing["clip_files"] == [str(avi)]
    assert ing["fps"] == fps_of(video_stream(probe(master))) == 30
    assert not ing["vfr"]
    luma = _luma(master)
    assert len(luma) == round(ing["duration"] * 30)
    if cut_off:
        assert frames - 1 <= len(luma) <= frames  # a final partial packet may be discarded
    else:
        assert len(luma) == 300
    assert np.argmax(luma) == 60
    assert _clicks_at(master, tmp_path, [2.0])[0] == pytest.approx(2.0, abs=0.5 / 30)


@ffmpeg_only
def test_only_the_h264_avi_needs_display_times(ctx_factory):
    """A Motion JPEG main and a separate H.264 camera, identified by container even with a misleading name."""
    from rushes.media import fps_of, probe, video_stream
    from rushes.stages.ingest import ingest

    ctx = ctx_factory(**{"ingest.cam": "cam.mp4", "ingest.sync": "xcorr"})
    main, cam = ctx.take / "main.avi", ctx.take / "cam.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=2", "-c:v", "mjpeg", main)
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30000/1001:d=2", "-c:v", "libx264", "-bf", 3, "-f", "avi", cam)
    ingest(ctx.for_stage("ingest"))
    ing = json.loads(ctx.w("ingest.json").read_text())
    assert Path(ing["main"]) == main and ing["fps"] == 25
    assert Path(ing["cam"]).is_relative_to(ctx.work)
    assert fps_of(video_stream(probe(ing["cam"]))) == pytest.approx(30000 / 1001)
    assert ing["picture_end"]["cam"] == pytest.approx(2.002, abs=0.001)


@ffmpeg_only
def test_the_avi_working_copy_does_not_replace_a_separate_voice_recording(ctx_factory):
    from rushes.hearing import sources
    from rushes.stages.ingest import ingest

    ctx = ctx_factory(**{"ingest.audio": "*.wav"})
    voice = ctx.take / "mic.wav"
    _ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=1", "-c:v", "libx264", ctx.take / "main.avi")
    _ff("-f", "lavfi", "-i", "sine=d=1", voice)
    ingest(ctx.for_stage("ingest"))
    assert sources(ctx) == [(voice, 0.0, None)]


@ffmpeg_only
@pytest.mark.parametrize("transition_s", [0.3, 0.0], ids=["crossfade", "hard-cut"])
def test_edge_fades_never_black_out_the_bumpers(tmp_path, transition_s):
    """#477: the edit's fade-up and fade-down (edl.json fade_in_s / fade_out_s) shape the edit only. An intro in front
    and an outro after keep their picture; where the insert crossfade softens a join, no fade is added on top of it,
    and after a hard cut the edit still fades up from (and down to) black."""
    from rushes.timeline import from_dicts, output_fps

    values = {"render.bumper_transition_s": transition_s}
    fades = {"fade_in_s": 0.5, "fade_out_s": 0.5}
    edl, master, mp4 = _render(tmp_path, intro=True, outro=True, edl_extra=fades, values=values)
    fps = output_fps(edl)
    luma, numbers = _luma(mp4), _frame_numbers(mp4)
    intro_n, total = master["intro_frames"], master["frames"]
    outro_n = master["bumper_frames"] - intro_n
    assert (intro_n, outro_n) == (30, 30)
    mix = round(transition_s * fps / 2)  # frames on each side of a join that share the crossfade
    bright = luma > 150  # the white 4:3 bumpers, pillarboxed in the 16:9 master
    assert bright[: intro_n - mix].all(), f"intro frames blacked out: {np.flatnonzero(~bright[: intro_n - mix]).tolist()}"
    assert bright[total - outro_n + mix :].all(), "outro frames blacked out"
    edit = [(intro_n + p.f0 + j, round(p.src0 * fps) + j) for p in from_dicts(edl["pieces"], fps) for j in range(p.frames)]
    if mix:  # the crossfade softens both joins: the edit shows as it is outside them
        for k, want in edit[mix:-mix]:
            assert numbers[k] == want, f"master frame {k}: the edit is faded beside a softened bumper join"
    else:  # hard cuts: the edit itself fades up from black and down to black
        assert luma[intro_n] < 20 and luma[total - outro_n - 1] < 30
        up = round(0.5 * fps)
        assert numbers[edit[up][0]] == edit[up][1]  # fully up after fade_in_s


@ffmpeg_only
@pytest.mark.parametrize("windows", [False, True], ids=["fast", "windows"])
def test_last_picture_held_while_the_sound_runs_past_the_video(tmp_path, windows):
    """#467: the take's sound runs 1 s past its last video frame and the last piece keeps that stretch (the end of the
    last line). The master is frame-exact to the EDL, holds the take's last picture through it and carries the sound
    to its end; ingest records where the picture ends and says it will be held."""
    from rushes.timeline import from_dicts, output_fps

    pieces = [{"src0": 0.5, "src1": 1.5, "sids": [0]}, {"src0": 2.0, "src1": 6.8, "sids": [1]}]
    edl, master, mp4 = _render(tmp_path, windows=windows, sound_s=7.0, pieces=pieces)
    ing = json.loads((tmp_path / "run" / "work" / "ingest.json").read_text())
    fps = output_fps(edl)
    last = round(6.0 * fps) - 1  # the take's last video frame
    assert abs(ing["picture_end"]["main"] - (last + 1) / fps) < 0.5 / fps
    assert any("held" in w and "picture" in w for w in ing["warnings"]), ing["warnings"]
    want = sum(p.frames for p in from_dicts(edl["pieces"], fps))
    assert master["frames"] == want
    numbers = _frame_numbers(mp4)
    assert len(numbers) == want
    p = from_dicts(edl["pieces"], fps)[-1]
    for j in range(p.frames):
        assert numbers[p.f0 + j] == min(round(p.src0 * fps) + j, last), f"master frame {p.f0 + j}"
    end = edl["runtime"] - 0.2
    (got,) = _clicks_at(mp4, tmp_path, [end])
    assert abs(got - end) * fps <= 0.5  # the sound past the picture is in the master, where the EDL puts it


@ffmpeg_only
def test_first_picture_held_until_delayed_video_starts(tmp_path):
    """#717: hold the first picture for the missing three frames without shifting later frames."""
    pieces = [{"src0": 0.0, "src1": 3.0, "sids": [0]}]
    _, master, mp4 = _render(tmp_path, windows=True, sound_s=6.0, pieces=pieces, delay=3)
    assert master["path"] == "windows"
    assert _frame_numbers(mp4) == [max(3, i) for i in range(90)]


@ffmpeg_only
@pytest.mark.parametrize("windows", [False, True], ids=["mezzanine", "mezzanine+overlay"])
def test_re_encoded_pieces_never_hold_a_frame_under_speech(tmp_path, monkeypatch, windows):
    """#690: the picture froze for 1.5 s while the voice ran on. Every piece here comes from a re-encoded file (the
    mezzanine a pixel stage writes, as bokeh or skin after a repair); the master has exactly the edit's frames, each
    shows the source frame the EDL places there, and within a piece every frame differs from the one before it (no
    frame is duplicated while the sound runs on)."""
    from rushes.timeline import from_dicts, output_fps

    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    edl, master, mp4 = _render(tmp_path, windows=windows, mezz=True)
    assert master["path"] == "windows" and master["mezzanine_writer"] == "skin"
    fps = output_fps(edl)
    placed = from_dicts(edl["pieces"], fps)
    numbers = _frame_numbers(mp4)
    assert master["frames"] == len(numbers) == sum(p.frames for p in placed)
    for p in placed:
        shown = numbers[p.f0 : p.f1]
        assert shown == list(range(round(p.src0 * fps), round(p.src0 * fps) + p.frames)), f"piece at {p.f0}"
        assert all(b != a for a, b in zip(shown, shown[1:]))  # the picture moves on every frame


@ffmpeg_only
@pytest.mark.parametrize("windows", [False, True], ids=["fast", "windows"])
def test_source_sound_lands_on_edl_times(tmp_path, windows):
    """Locate a distinct source waveform inside each kept piece, including the planned lead-in."""
    import soundfile as sf
    from scipy.signal import correlate

    from rushes.timeline import master_offset_s

    edl, master, mp4 = _render(tmp_path, windows=windows, lead_pad_frames=4 if windows else 0, source_sound=True)
    assert master["path"] == ("windows" if windows else "fast")

    def decode(path):
        wav = tmp_path / "decoded.wav"
        _ff("-i", path, "-ac", "1", "-ar", "48000", "-c:a", "pcm_f32le", wav)
        return sf.read(wav)[0]

    source, delivered = decode(edl["source"]), decode(mp4)
    sr = 48000
    radius = round(6 * sr / edl["out_fps"])
    for p in edl["pieces"]:
        start = round((p["src0"] + 0.25) * sr)
        expected = round((master_offset_s(edl) + p["out0"] + 0.25) * sr)
        ref = source[start : start + sr // 2]
        search = delivered[expected - radius : expected + radius + len(ref)]
        energy = np.cumsum(np.r_[0, search**2])
        norms = np.sqrt(energy[len(ref) :] - energy[: -len(ref)])
        scores = correlate(search, ref, mode="valid") / (np.linalg.norm(ref) * np.maximum(norms, 1e-12))
        lag = int(scores.argmax()) - radius
        assert scores.max() > 0.6, (p, scores.max())
        assert abs(lag) * edl["out_fps"] / sr <= 0.5, (p, lag)


@ffmpeg_only
def test_an_end_card_after_the_edit_is_in_the_master_record(tmp_path):
    """A card that waits for the last word plays only over the held last picture; the tool report must not say it is lost."""
    from rushes import toolreport

    extra = {"tail_pad_s": 1.2, "master_tail_s": 1.2}
    _edl, master, _mp4 = _render(tmp_path, windows=True, edl_extra=extra, graphic_at=(3.7, 4.6))
    assert master["tail_pad_frames"] > 0 and master["overlay_ids"] == ["g"]
    cue = {"id": "g", "kind": "end-card", "engine": "graphics/cinetic", "cinetic_status": "selected"}
    (tmp_path / "run/work/graphics.json").write_text(json.dumps({"engine": "graphics/cinetic", "cues": [cue], "skipped": []}))
    ready = {"Cinetic": (True, "")}
    row = toolreport._graphics(tmp_path / "run", lambda key, default=None: {"graphics.enabled": True}.get(key, default), ready)
    assert row["status"] == "best" and not row["why"]
