"""render's delivery encode on a remote worker's encoder (#702): a real worker on loopback, libx264 as its "NVENC"."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PIL import Image

from rushes import mezzanine
from rushes.engines import builtin_ports, encode, frames
from rushes.engines import remote as rm
from rushes.engines.ports import EngineError
from rushes.hardware import EncoderChoice
from rushes.media import count_frames
from rushes.pipeline import load_stages, preflight_plan
from rushes.stages.render import render
from rushes.worker import Worker

from .conftest import has_ffmpeg
from .test_remote import TOKEN, Running
from .test_render_windows import _ff, _full_ctx

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def worker(tmp_path, monkeypatch):
    """A loopback worker whose "cuda" encoder is libx264 with the same arguments as this machine's CPU encoder."""
    builtin_ports()
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "usercache"))
    monkeypatch.setattr(encode.delivery, "_probe", lambda b: b in ("cuda", "cpu"))
    monkeypatch.setattr(encode, "encoder_choice", lambda backend, codec, q: EncoderChoice.delivery("cpu", "libx264", q))
    monkeypatch.setattr(Worker, "machine", lambda self: "")  # not the name of this computer's own GPU
    w = Running(Worker(token=TOKEN, root=tmp_path / "worker", engines=["encode/ffmpeg"]))
    monkeypatch.setenv("RUSHES_REMOTE_URL", w.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    rm.reset_clients()
    # this machine has just its CPU: the worker's "cuda" is the only hardware encoder
    monkeypatch.setattr(sys.modules["rushes.engines.select"], "probed_backends", lambda eng, accel="auto": ("cpu",))
    yield w
    w.stop()
    rm.reset_clients()


def _take(tmp_path: Path, **values) -> tuple:  # noqa: ANN003
    """A run at the render stage on the window path: piece 0 from a pixel stage's mezzanine, a watermark, fades."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (40, 20), (250, 40, 40, 200)).save(logo)
    values = {"skin.enabled": True, "render.watermark": True, "render.watermark_image": str(logo)} | values
    ctx, edl = _full_ctx(tmp_path, **values)
    fps, p0 = edl["out_fps"], edl["pieces"][0]
    a, n = round(p0["src0"] * fps), p0["f1"] - p0["f0"]
    piece0 = tmp_path / "piece0.mkv"
    _ff(
        "-i",
        ctx.take / "take.mp4",
        "-vf",
        f"fps=30000/1001,trim=start_frame={a}:end_frame={a + n},negate",
        "-c:v",
        "ffv1",
        "-an",
        piece0,
    )
    ctx.stage = "skin"
    entries = {"0000": mezzanine.write_piece(ctx, 0, piece0, n, fps, {"test": "ffv1"})}
    for k in (1, 2):
        entries[f"{k:04d}"] = mezzanine.skip_piece(edl["pieces"][k]["f1"] - edl["pieces"][k]["f0"], "no face")
    mezzanine.write_manifest(ctx, fps, entries)
    ctx.stage = "render"
    return ctx, edl


def _md5(path: Path, stream: str) -> str:
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:{stream}", "-f", "md5", "-"], capture_output=True, text=True
    )
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


def test_render_encodes_on_the_worker_and_matches_the_same_encode_here(tmp_path, worker):
    there, edl = _take(tmp_path / "a", **{"hardware.where.render": "remote"})
    render(there)
    master = json.loads(there.o("master.json").read_text())
    assert worker.worker.stats["runs"] == 1
    assert master["encoder"]["where"] == "remote:remote worker" and master["encoder"]["encoder"] == "libx264"
    assert count_frames(there.o("master.mp4")) == master["frames"] == round(edl["runtime"] * edl["out_fps"])

    here, _ = _take(tmp_path / "b")  # no choice and no measurement: this machine encodes
    render(here)
    assert worker.worker.stats["runs"] == 1
    assert "where" not in json.loads(here.o("master.json").read_text())["encoder"]
    for stream in ("v", "a"):  # the same frames, mark, fades and sound: only where the encoder ran differs
        assert _md5(there.o("master.mp4"), stream) == _md5(here.o("master.mp4"), stream)


def test_the_encode_goes_to_the_worker_only_when_chosen_or_measured_faster(tmp_path, worker):
    auto = {"hardware.accel": "auto", "hardware.encode": "cpu"}  # a worker for every family that can use one
    ctx, _ = _take(tmp_path, **auto)
    stages = load_stages()
    assert encode.lane(ctx)[0] is None and "no measured encode speeds" in encode.lane(ctx)[1]
    plan = preflight_plan(ctx, stages, ["render"])["render"]
    assert plan["decision"] == "local" and plan["backend"] == "cpu" and "stage_bench" in plan["why"]

    frames.save_speeds("encode", {"cpu": 40.0, "remote:remote worker": 90.0})  # the worker's number includes the upload
    bound, why = encode.lane(ctx)
    assert bound is not None and bound.backend == "remote:cuda" and "measured 90 frames/s on the worker" in why
    plan = preflight_plan(ctx, stages, ["render"])["render"]
    assert plan["decision"] == "remote" and plan["lane"] == "remote:remote worker"
    from rushes.pipeline import placement

    assert placement(ctx, stages["render"]).lane == "remote:remote worker"

    frames.save_speeds("encode", {"cpu": 120.0})  # this machine is faster once the transfer counts
    assert encode.lane(ctx)[0] is None and "measured 120 frames/s here" in encode.lane(ctx)[1]
    chosen, _ = _take(tmp_path / "chosen", **{"hardware.where.render": "remote"})
    assert encode.lane(chosen)[1] == "the remote worker was chosen for it"


def test_a_failing_worker_encode_runs_here_and_says_so(tmp_path, worker, monkeypatch):
    def broken(req: encode.EncodeReq, ctx: object) -> encode.EncodeRes:  # the worker takes the request type it names
        raise EngineError("unavailable", "the encoder has no free session")

    monkeypatch.setattr(encode.delivery, "fn", broken)
    ctx, _ = _take(tmp_path, **{"hardware.where.render": "remote"})
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda level, msg, **k: said.append((level, msg)))
    render(ctx)
    assert "where" not in json.loads(ctx.o("master.json").read_text())["encoder"]
    rec = ctx.state["stages"]["render"]
    assert [(f["from"], f["to"]) for f in rec["fallbacks"]] == [("remote:cuda", "cpu")]
    assert [lv for lv, m in said if "no free session" in m and "run on cpu here" in m] == ["warning"]


def test_a_chosen_worker_that_cannot_encode_is_said(tmp_path, worker, monkeypatch):
    worker.stop()
    rm.reset_clients()
    ctx, _ = _take(tmp_path, **{"hardware.where.render": "remote", "hardware.remote_cold_start_s": 0})
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda level, msg, **k: said.append((level, msg)))
    render(ctx)
    assert any(lv == "warning" and "chosen for the delivery encode" in m for lv, m in said)


def test_where_render_cpu_means_the_cpu_encoder(ctx_factory, monkeypatch):
    from rushes.render import fastpath

    caps = {"ffmpeg": {"working_encoders": {"h264_vaapi": True}}}
    ctx = ctx_factory(**{"hardware.encode": "auto", "hardware.where.render": "cpu"})
    monkeypatch.setattr(type(ctx), "caps", property(lambda self: caps), raising=False)
    ctx.stage = "render"
    assert [c.accel for c in fastpath.delivery_choices(ctx)] == ["cpu"]
    ctx.stage = "shorts"  # no device choice for it: the best working encoder as before
    assert fastpath.delivery_choices(ctx)[0].accel == "vaapi"


def test_stage_bench_measures_the_encode_with_its_transfer_and_saves(tmp_path, worker, capsys):
    from rushes import stage_bench

    from .test_bokeh import _clip

    main = _clip(tmp_path / "take.mkv", 12)
    argv = [str(main), "--stages", "render", "--devices", "cpu,gpu,remote", "--frames", "12", "--save", "--json"]
    assert stage_bench.main(argv) == 0
    rows = {r["device"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["cpu"]["fps"] > 0 and rows["cpu"]["frames"] == 12
    assert rows["remote"]["fps"] > 0 and rows["remote"]["name"] == "remote:remote worker"
    assert worker.worker.stats["runs"] == 1  # the part went up inside the clock: nothing was sent before it
    assert rows["gpu"]["fps"] > 0  # the fixture's "cuda" encoder probes here too
    want = {"cpu": rows["cpu"]["fps"], "gpu": rows["gpu"]["fps"], "remote:remote worker": rows["remote"]["fps"]}
    assert frames.speeds("encode") == want
