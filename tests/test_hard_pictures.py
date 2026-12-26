"""Pictures as cameras, phones and bad cards really leave them: damaged inside, very slow, very fast."""

from __future__ import annotations

import shutil
import subprocess
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import media
from rushes.artifacts import read_artifact
from rushes.pipeline import Ctx, StageFailed
from rushes.profiles import load
from rushes.util import jload

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def ff(*args: object) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def whole(tmp_path_factory) -> bytes:
    """Eight seconds of picture and sound, with the index in front as a finished recording has it."""
    f = tmp_path_factory.mktemp("whole") / "whole.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=8", "-f", "lavfi", "-i", "sine=300:d=8", "-c:v", "libx264", "-g", "25",
       "-threads", "1", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", f)  # fmt: skip
    return f.read_bytes()


def _damaged(data: bytes, at: float, size: int) -> bytes:
    i = int(len(data) * at)
    noise = np.random.default_rng(1).integers(0, 256, size, np.uint8).tobytes()
    return data[:i] + noise[: len(data) - i] + data[i + size :]


def _ctx(folder, name: str, data: bytes) -> Ctx:
    take = folder / "take"
    take.mkdir(parents=True)
    (take / name).write_bytes(data)
    return Ctx(take=take, outdir=folder / "run", profile=load("talking-head", hardware="cpu"))


def _analysed(ctx: Ctx) -> dict:
    from rushes.stages.analyze import analyze
    from rushes.stages.ingest import ingest

    ctx.stage = "ingest"
    ingest(ctx)
    ctx.stage = "analyze"
    analyze(ctx)
    return read_artifact(ctx.w("analysis.json"), "analysis")["rushes"]["main"]


def test_a_recording_with_a_damaged_place_inside_is_used(tmp_path, whole):
    ctx = _ctx(tmp_path, "card.mp4", _damaged(whole, 0.4, 3000))
    said = []
    ctx.events.notice = lambda level, msg, **_k: said.append(msg)
    assert _analysed(ctx)["samples"] == 40
    assert any("card.mp4 is damaged inside" in m for m in said)


def test_a_whole_recording_is_not_called_damaged(tmp_path, whole):
    ctx = _ctx(tmp_path, "card.mp4", whole)
    said = []
    ctx.events.notice = lambda level, msg, **_k: said.append(msg)
    assert _analysed(ctx)["samples"] == 40
    assert not any("damaged" in m for m in said)


@settings(deadline=None, max_examples=8)
@given(at=st.floats(0.1, 0.8), size=st.integers(1, 20_000))
def test_damage_anywhere_is_used_or_refused_in_plain_words(tmp_path_factory, whole, at, size):
    ctx = _ctx(tmp_path_factory.mktemp("hit"), "card.mp4", _damaged(whole, at, size))
    try:
        assert _analysed(ctx)["samples"] == 40
    except StageFailed as e:
        assert e.fix and e.detail


@given(rate=st.floats(0.05, 300))
def test_the_editing_rate_is_the_own_rate_or_a_whole_multiple_that_is_smooth(rate):
    fps = media.edit_fps({"avg_frame_rate": str(Fraction(rate).limit_denominator(100_000))})
    own = float(Fraction(rate).limit_denominator(100_000))
    assert fps >= media.SLOWEST_FPS
    if own >= media.SLOWEST_FPS:
        assert fps == own
    else:
        assert 24 - 1e-3 <= fps < 2 * 24 and abs(fps / own - round(fps / own)) < 1e-6


def _shots(tmp_path, first: str, rate: str) -> bytes:
    """Twelve seconds of one picture and then twelve of another; ``first`` picks the frames, ``rate`` they are made at."""
    f = tmp_path / "shots.mp4"
    graph = f"[0:v][1:v]concat=n=2:v=1,select='{first}'[v]"
    ff("-f", "lavfi", "-i", f"testsrc2=s=320x180:r={rate}:d=12", "-f", "lavfi", "-i", f"color=0x305080:s=320x180:r={rate}:d=12",
       "-f", "lavfi", "-i", "sine=300:d=24", "-filter_complex", graph, "-map", "[v]", "-map", "2:a", "-fps_mode", "vfr",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", f)  # fmt: skip
    return f.read_bytes()


@pytest.mark.parametrize(
    ("first", "rate", "at"),
    [
        ("1", "30", 12.0),
        ("if(lt(t,10),1,not(mod(n,3)))", "30", 12.0),  # a phone that slows down in the dark
        ("lt(t,5)+gte(t,12.034)", "30", 12.0667),  # a screen recorder that writes nothing while nothing changes
        ("1", "5", 12.0),
    ],
)
def test_a_cut_is_found_on_its_frame_whatever_the_frame_rate_does(tmp_path, first, rate, at):
    ctx = _ctx(tmp_path, "shots.mp4", _shots(tmp_path, first, rate))
    main = _analysed(ctx)
    fps = read_artifact(ctx.w("ingest.json"), "ingest")["fps"]
    assert [s["frame"] for s in main["scenes"]] == [int(at * fps + 0.5)]


def test_a_very_slow_recording_is_cut_and_shown_at_a_smooth_rate(tmp_path):
    ctx = _ctx(tmp_path, "slow.mp4", _shots(tmp_path, "1", "2"))
    _analysed(ctx)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    assert ing["fps"] == 24
    assert any("only 2 pictures a second" in w for w in ing["warnings"])


@pytest.mark.parametrize(("ext", "bframes"), [("mp4", 3), ("mkv", 3), ("mov", 8), ("mp4", 0)])
def test_a_constant_rate_is_not_called_variable(tmp_path, ext, bframes):
    """Only the first frames are looked at, in the order they are stored; the last of them can be shown out of order."""
    f = tmp_path / f"long.{ext}"
    ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=160x90:r=30:d=14",
        "-c:v",
        "libx264",
        "-bf",
        bframes,
        "-b_strategy",
        0,
        "-pix_fmt",
        "yuv420p",
        f,
    )
    vfr, seen = media.detect_vfr(f)
    assert not vfr, seen


def test_a_rate_that_changes_early_is_called_variable(tmp_path):
    f = tmp_path / "dark.mp4"
    f.write_bytes(_shots(tmp_path, "if(lt(t,4),1,not(mod(n,3)))", "30"))
    assert media.detect_vfr(f)[0]


def test_a_cut_after_a_long_still_picture_costs_only_the_frames_around_it(tmp_path, monkeypatch):
    """A slide stood for ten minutes: every frame of that time was decoded into memory."""
    from rushes.stages import analyze as A

    f = tmp_path / "slides.mp4"
    graph = "[0:v][1:v]concat=n=2:v=1,select='eq(n,0)+gte(n,600)',setpts='if(eq(N,0),0,600+N-1)/TB'[v]"
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=1:d=600", "-f", "lavfi", "-i", "color=0x305080:s=320x180:r=1:d=5",
       "-filter_complex", graph, "-map", "[v]", "-fps_mode", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p", f)  # fmt: skip
    sizes, real = [], A._ffmpeg  # noqa: SLF001
    monkeypatch.setattr(A, "_ffmpeg", lambda *a, **k: sizes.append(len(r := real(*a, **k))) or r)
    frame, diff = A.refine_cut(f, 599.7, 600.1, 24.0, (320, 180), even=False)
    assert frame == 600 * 24 and diff > 0.05
    assert max(sizes) <= 40 * 160 * 90


def test_slow_clips_of_different_shapes_are_joined_at_a_smooth_rate(tmp_path):
    ctx = _ctx(tmp_path, "clip1.mp4", b"")
    for name, size in (("clip1.mp4", "320x180"), ("clip2.mp4", "180x320")):
        ff("-f", "lavfi", "-i", f"testsrc2=s={size}:r=2:d=4", "-f", "lavfi", "-i", "sine=300:d=4", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-c:a", "aac", ctx.take / name)  # fmt: skip
    ctx.profile.values["ingest.clips"] = "clip*"
    from rushes.stages.ingest import ingest

    ctx.stage = "ingest"
    ingest(ctx)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    assert ing["fps"] == 24 and media.fps_of(media.video_stream(media.probe(ing["main"]))) == 24


def test_the_text_of_a_slow_recording_is_read_in_its_own_pictures(tmp_path, ctx_factory, monkeypatch):
    """An edit shows each of them several times: half a frame of the edit before a time there is no new picture."""
    from rushes.stages import scan

    from .test_scan_one_pass import make_scan_inputs

    ctx = ctx_factory(**{"scan.ocr": True, "scan.ocr_step": 0.25, "scan.ocr_scene": 0})
    src = tmp_path / "slow.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=1:d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", src)
    make_scan_inputs(ctx, src=str(src), pieces=((0.0, 2.5), (3.2, 6.0)))
    monkeypatch.setattr(scan, "_ocr_engine", lambda: lambda path: None)
    assert scan.ocr_frames(ctx, read_artifact(ctx.w("edl.json"), "edl")) == ([], {"main": "sampled"})


def test_somebody_who_asks_for_a_slow_film_keeps_the_rate_of_the_recording(tmp_path):
    ctx = _ctx(tmp_path, "slow.mp4", _shots(tmp_path, "1", "10"))
    ctx.profile.values["render.fps"] = 10.0
    main = _analysed(ctx)
    assert read_artifact(ctx.w("ingest.json"), "ingest")["fps"] == 10
    assert [s["frame"] for s in main["scenes"]] == [120]


def test_a_slow_film_asked_for_later_is_made(tmp_path):
    """The rate was read once and never again: the first run at 30 pictures a second stood for the second at 10."""
    from rushes.pipeline import run

    ctx = _ctx(tmp_path, "slow.mp4", _shots(tmp_path, "1", "10"))
    assert run(ctx, None, "ingest") and jload(ctx.w("ingest.json"))["fps"] == 30.0
    for asked, fps in ((10.0, 10.0), (0, 30.0), (25.0, 30.0)):
        again = Ctx(take=ctx.take, outdir=ctx.outdir, profile=load("talking-head", hardware="cpu"))
        again.profile.values["render.fps"] = asked
        assert run(again, None, "ingest") and jload(again.w("ingest.json"))["fps"] == fps, asked


def test_another_rate_alone_reads_no_recording_again():
    """Only where a very slow one would be edited another way."""
    from rushes.stages.ingest import _key_values

    plain = _key_values(None, {"ingest.main": "", "render.fps": 0})
    assert plain == _key_values(None, {"ingest.main": "", "render.fps": 60}) == {"ingest.main": ""}
    assert plain != _key_values(None, {"ingest.main": "", "render.fps": 10})


def test_the_rate_is_decided_once_and_a_new_one_for_the_cards_looks_at_no_picture_again(tmp_path):
    from rushes.pipeline import REGISTRY, cache_key

    ctx = _ctx(tmp_path, "slow.mp4", _shots(tmp_path, "1", "10"))
    main = _analysed(ctx)
    key = cache_key(ctx, REGISTRY["analyze"])
    ctx.profile.values["render.fps"] = 10.0  # ingest still says 30, and every later step counts in its pictures
    assert cache_key(ctx, REGISTRY["analyze"]) == key
    from rushes.stages.analyze import analyze

    shutil.rmtree(ctx.w("analyze-roles"))  # looked at afresh, it still finds the same pictures
    analyze(ctx)
    assert read_artifact(ctx.w("analysis.json"), "analysis")["rushes"]["main"]["scenes"] == main["scenes"]


@pytest.mark.parametrize("vf", ["fps=1", "select='if(lt(t,2.5),1,not(mod(n,20)))'"], ids=["1 a second", "slower and slower"])
def test_a_change_in_a_slow_recording_is_its_own_at_the_end_of_the_film_too(tmp_path, vf):
    """The last check looks a tenth of a second back in the recording, where such a one has no picture."""
    from types import SimpleNamespace

    from rushes.stages.qa import source_makes_jump

    rush = tmp_path / "slow.mp4"
    grey = "color=c=0x606060:s=160x90:r=30:d=4[a];color=c=0x404040:s=160x90:r=30:d=0.9[b];[a][b]concat=n=2:v=1"
    argv = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        grey,
        "-vf",
        vf,
        "-fps_mode",
        "vfr",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
    ]
    subprocess.run([*argv, rush], check=True)
    ing = {"main": str(rush), "fps": 30.0, "vfr": "select" in vf}
    piece = {"rush": "main", "src0": 3.0, "src1": 4.8, "out0": 0.0, "out1": 1.8, "f0": 0, "f1": 54}
    run = SimpleNamespace(fps=30.0, edl={"pieces": [piece], "master_offset_s": 0.0}, master_json={}, art=lambda *_a: ing)
    assert source_makes_jump(run, {"frame": 30, "dY": -27.0, "dU": 0.0, "dV": 0.0})
    assert not source_makes_jump(run, {"frame": 30, "dY": 27.0, "dU": 0.0, "dV": 0.0})


@pytest.mark.parametrize(
    "order",
    [["-bf", 0], ["-bf", 3, "-b_strategy", 0], ["-bf", 8, "-b_strategy", 0]],
    ids=["in order", "out of order", "far out of order"],
)
def test_the_picture_that_stands_is_found_however_the_file_stores_them(tmp_path, order):
    from rushes.stages.analyze import picture_before

    f = tmp_path / "s.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=1:d=30", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    *map(str, order), "-force_key_frames", "8", f], check=True)  # fmt: skip
    assert [picture_before(f, t) for t in (0.5, 7.9, 8.0, 20.4)] == [0.0, 7.0, 8.0, 20.0]
