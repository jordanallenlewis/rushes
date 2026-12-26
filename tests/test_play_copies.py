"""An edit planned without the studio has its light copies too (rushes.play_copies, #1069)."""

import json
import subprocess
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import play_copies
from rushes.play_copies import PlayCopies
from rushes.profiles import load
from rushes.serve import live_plan

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")


def ctx_of(run):
    from rushes.pipeline import Ctx

    return Ctx(take=run.take, outdir=run.out, profile=load("talking-head", hardware="cpu"))


def light_of(run) -> Path:
    ing = json.loads((run.out / "work/ingest.json").read_text())
    return Path(live_plan._row(Path(ing["main"]), run.take)["dir"])


def test_a_run_on_the_command_line_leaves_the_copies_the_studio_plays(sample_run):
    folder = light_of(sample_run)  # made by the session's run, which no studio started
    assert (folder / "voice24.wav").is_file() and (folder / "light/000.json").is_file()
    plan = live_plan.Plans().build(ctx_of(sample_run))
    assert plan["sources"]["main"]["files"][0] and plan["sound"]["voice"]
    assert not [s for s in plan["stand_ins"] if s["id"] == "sound"]


def test_a_run_the_studio_started_leaves_them_to_the_studio(monkeypatch, tmp_path):
    from rushes import pipeline

    seen = []
    monkeypatch.setattr(pipeline, "_run", lambda ctx, *_a, **_k: bool(seen.append(ctx._shared["play_copies"])) or True)
    ctx = pipeline.Ctx(take=tmp_path / "take", outdir=tmp_path / "out", profile=load("talking-head", hardware="cpu"))
    ctx.take.mkdir()
    pipeline.run(ctx, only=["cut"])
    monkeypatch.setenv(pipeline.INHERITED_LOCK_ENV, "999")
    pipeline.run(ctx, only=["cut"])
    assert isinstance(seen[0], PlayCopies) and seen[1] is None


def fake(monkeypatch, tmp_path, make):
    """Three light copies and a voice, made by ``make``; the edit opens on the third."""
    light = tmp_path / "light"
    light.mkdir()
    pieces = [(k, 30.0 * k, 30.0 * k + 30) for k in range(3)]
    work = tmp_path / "work"
    work.mkdir()
    (work / "edl.json").write_text("{}")

    def read_artifact(path, kind):
        return {"edl": {"pieces": [{"src0": 61.0, "src1": 64.0}, {"src0": 2.0, "src1": 5.0}]}, "ingest": {"main": "a.mp4"}}[kind]

    monkeypatch.setattr(play_copies, "read_artifact", read_artifact)
    monkeypatch.setattr(live_plan, "_row", lambda *_a: {"kind": "video", "dir": str(tmp_path)})
    monkeypatch.setattr(live_plan, "_voice", lambda *_a: {"file": None, "row": {}})
    monkeypatch.setattr(live_plan.read, "pieces_of", lambda _row: pieces)
    monkeypatch.setattr(live_plan.read, "light_copy", lambda _row, piece, *_a: make(light / f"{piece[0]:03d}.json"))
    return PlayCopies(type("C", (), {"outdir": tmp_path, "take": tmp_path})())


def test_what_the_edit_opens_on_is_finished_and_the_rest_is_stopped(monkeypatch, tmp_path):
    made, go = [], threading.Event()

    def make(dst):
        go.wait(20)
        dst.write_text("{}")
        made.append(dst.stem)

    copies = fake(monkeypatch, tmp_path, make)
    copies.on_done("ingest")
    copies.on_done("cut")  # while the first one is made
    threading.Timer(0.2, go.set).start()
    copies.close(True)
    assert made == ["000", "002"]  # the one that was being made, then the one the edit opens on; not the other
    assert not any(t.is_alive() for t in copies._threads)


def test_a_run_that_starts_with_the_cut_makes_them_too(monkeypatch, tmp_path):
    made = []
    copies = fake(monkeypatch, tmp_path, lambda dst: (dst.write_text("{}"), made.append(dst.stem)))
    copies.on_done("cut")  # rushes run --from cut: ingest was done in an earlier run
    copies.close(True)
    assert "002" in made  # the one the edit opens on


def test_an_interrupted_run_stops_its_copies_at_once(monkeypatch, tmp_path):
    from rushes.storyboard import read

    copies = fake(monkeypatch, tmp_path, lambda _dst: read.in_the_background(["sleep", "30"]))
    copies.on_done("ingest")
    end = time.time() + 10
    while not copies._children.started and time.time() < end:
        time.sleep(0.02)
    began = time.monotonic()
    copies.close(False)
    assert time.monotonic() - began < 5
    assert copies._children.started and all(p.poll() is not None for p in copies._children.started)


@pytest.mark.parametrize("code", [-9, -15, 255, 130, 1])
@pytest.mark.parametrize("seconds", [0.05, 0.25, 0.5, 0.95])
def test_an_interrupted_voice_copy_leaves_neither_wav(monkeypatch, tmp_path, code, seconds):
    read = live_plan.read
    source = tmp_path / "recording.wav"
    sf.write(source, np.zeros(48000), 48000)
    voice = live_plan._voice({"main": str(source)}, tmp_path)
    real = read.in_the_background

    def stopped(cmd, hurry):
        i = cmd.index("-i")
        short = real([*cmd[:i], "-t", str(seconds), *cmd[i:]], hurry=hurry)
        assert short.returncode == 0 and sf.info(cmd[-1]).duration == pytest.approx(seconds)
        return subprocess.CompletedProcess(cmd, code, b"", b"")

    with monkeypatch.context() as m:
        m.setattr(read, "in_the_background", stopped)
        with pytest.raises(OSError, match="voice"):
            read.voice_files(voice["row"], quiet=True)
    assert not voice["file"].exists()
    assert not (voice["file"].parent / read.VOICE).exists()
    play, hear = read.voice_files(voice["row"])
    assert [sf.info(p).duration for p in (play, hear)] == [1, 1]


def test_live_retries_an_older_short_voice_copy_once(tmp_path, monkeypatch):
    source = tmp_path / "recording.wav"
    sf.write(source, np.zeros(48000), 48000)
    ing = {"main": str(source)}
    folder = live_plan._voice(ing, tmp_path)["file"].parent
    for name, rate in (("voice24.wav", 24000), (live_plan.read.VOICE, 16000)):
        sf.write(folder / name, np.zeros(rate // 2), rate)
    voice = live_plan._voice(ing, tmp_path)
    assert not voice["file"].exists()
    row = voice["row"]
    row["duration"] = 2.0  # even a complete audio track can end before the picture
    both = live_plan.read.voice_files(row)
    assert all(sf.info(p).duration == 1 for p in both)
    monkeypatch.setattr(live_plan.read, "in_the_background", lambda *a, **kw: pytest.fail("already complete"))
    assert live_plan.read.voice_files(row) == both
    assert live_plan._voice(ing, tmp_path)["file"].is_file()


def test_a_run_goes_on_when_no_copy_can_be_made(monkeypatch, tmp_path):
    def broken(_dst):
        raise OSError("no room left")

    copies = fake(monkeypatch, tmp_path, broken)
    copies.on_done("ingest")
    copies.close(True)
    monkeypatch.setattr(play_copies, "read_artifact", lambda *_a: {}["ingest"])
    PlayCopies(copies.ctx).on_done("ingest")
