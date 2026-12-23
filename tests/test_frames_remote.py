"""skin and bokeh pieces on a remote worker (#702, #318): a real worker on loopback, PyTorch's CPU as its GPU."""

from __future__ import annotations

import contextlib
import shutil
import sys
import threading

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from rushes.artifacts import read_artifact  # noqa: E402
from rushes.engines import builtin_ports, frames  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.engines.ports import EngineError  # noqa: E402
from rushes.media import count_frames  # noqa: E402
from rushes.pipeline import load_stages, load_state, run_stage  # noqa: E402
from rushes.stages import bokeh as bokeh_stage  # noqa: E402
from rushes.stages import skin as skin_stage  # noqa: E402
from rushes.worker import Worker  # noqa: E402

from . import test_bokeh as tb  # noqa: E402
from . import test_skin as ts  # noqa: E402
from .conftest import has_ffmpeg  # noqa: E402
from .test_remote import TOKEN, Running  # noqa: E402

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
CPU = torch.device("cpu")
SPANS = [(0.0, 0.3), (0.4, 0.7), (0.8, 1.1)]


@pytest.fixture
def worker(tmp_path, monkeypatch):
    """A loopback worker whose "cuda" is PyTorch's CPU. The client side sees no GPU of its own."""
    import rushes.picture.bokeh_torch as bt

    builtin_ports()
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    for eng in (frames.skin_piece, frames.bokeh_piece):
        monkeypatch.setattr(eng, "_probe", lambda b: b in ("cuda", "cpu"))
    here = threading.local()  # set on the worker's job threads only

    class Served(Worker):
        def run(self, *a, **k):  # noqa: ANN002, ANN003, ANN202
            here.worker = True
            return super().run(*a, **k)

    def on_worker() -> bool:
        return getattr(here, "worker", False)

    monkeypatch.setattr(skin_stage, "skin_device", lambda *a: (CPU, "torch:cpu") if on_worker() else (None, "cpu"))
    monkeypatch.setattr(bt, "torch_device", lambda *a: CPU if on_worker() else None)
    models = (ts.FakeLandmarker, None, {"landmarker": "fake", "segmenter": None})
    monkeypatch.setattr(skin_stage, "open_models", lambda ctx: models)
    w = Running(Served(token=TOKEN, root=tmp_path / "worker", engines=["skin/torch", "bokeh/torch"]))
    monkeypatch.setenv("RUSHES_REMOTE_URL", w.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    rm.reset_clients()
    # backends are ranked as if the probe above were the worker's only: this machine has just its CPU
    monkeypatch.setattr(sys.modules["rushes.engines.select"], "probed_backends", lambda eng, accel="auto": ("cpu",))
    yield w
    w.stop()
    rm.reset_clients()


def _skin(ctx_factory, main, **values):  # noqa: ANN001, ANN003, ANN202
    ctx, _ = ts._ctx(ctx_factory, main, 1.2, SPANS, **values)
    assert run_stage(ctx, load_stages()["skin"])
    files = {f.name: ts._yuv(f, 0, count_frames(f)) for f in sorted(ctx.w("skin").glob("*.mkv"))}
    return ctx, read_artifact(ctx.w("skin.json"), "skin"), files


def test_skin_pieces_run_on_the_worker_and_match_the_local_ones(ctx_factory, tmp_path, monkeypatch, worker):
    main = ts._face_clip(tmp_path / "take.mkv", 36)
    ctx, doc, files = _skin(ctx_factory, main)
    assert worker.worker.stats["runs"] == 3 and doc["device"] == "torch:cuda"
    rec = load_state(ctx)["stages"]["skin"]
    assert [(e["engine"], e["backend"]) for e in rec["engines"]] == [("skin/torch", "remote:cuda")]
    assert not rec.get("fallbacks")
    assert run_stage(ctx, load_stages()["skin"]) and worker.worker.stats["runs"] == 3  # the stage key holds
    shutil.rmtree(ctx.outdir)

    _, local, want = _skin(ctx_factory, main, **{"hardware.remote": "off"})
    assert worker.worker.stats["runs"] == 3 and local["device"] == "cpu"
    assert files.keys() == want.keys() and len(files) == 3
    for name in files:
        d = np.abs(files[name].astype(np.int16) - want[name].astype(np.int16))
        assert d.max() <= 1 and (d > 0).mean() < 0.001, name
    for key, rec in local["pieces"].items():
        got = doc["pieces"][key]
        assert got["face_frames"] == rec["face_frames"] and got["outside_changed"] == rec["outside_changed"] == 0
        assert got["texture"] == pytest.approx(rec["texture"], rel=0.02)
    assert skin_stage.skin_gates(doc)[0] == skin_stage.skin_gates(local)[0]


@pytest.mark.parametrize("retry", [False, True])
def test_a_failing_worker_falls_back_here_and_says_so(ctx_factory, tmp_path, monkeypatch, worker, retry):
    """The second piece comes back, the first and third fail: those two run here, the finished piece is kept, and the
    run has a warning event, a fallback and a notice naming where the work went."""
    real, second_done = frames.skin_piece.fn, threading.Event()

    def flaky(req: frames.SkinReq, ctx: object) -> frames.PieceRes:  # the worker takes the request type it names
        if req.f0 != 12:
            assert second_done.wait(30)
            raise EngineError("unavailable", "the GPU fell off the bus")
        return real(req, ctx)

    downloaded = rm.Client.delete_job  # the client deletes a job once it has its files
    monkeypatch.setattr(rm.Client, "delete_job", lambda self, job: (downloaded(self, job), second_done.set()))
    monkeypatch.setattr(worker.worker, "gpu", contextlib.nullcontext())  # the failing job must not hold the gate
    monkeypatch.setattr(
        worker.worker.sessions, "hold", lambda *a, **k: contextlib.nullcontext()
    )  # nor the one-job device session
    monkeypatch.setattr(frames.skin_piece, "fn", flaky)
    if retry:
        changes = iter([{1: (0.09, "to keep the original skin detail")}, {}])
        monkeypatch.setattr(skin_stage, "_adjustments", lambda *_: next(changes))
    main = ts._face_clip(tmp_path / "take.mkv", 36)
    ctx, _ = ts._ctx(ctx_factory, main, 1.2, SPANS)
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda level, msg, **k: said.append((level, msg)))
    assert run_stage(ctx, load_stages()["skin"])
    doc = read_artifact(ctx.w("skin.json"), "skin")
    assert doc["device"] == ("cpu" if retry else "torch:cuda + cpu") and len(list(ctx.w("skin").glob("*.mkv"))) == 3
    assert [p["frames_on"] for p in doc["pieces"].values()] == ["cpu", "cpu" if retry else "torch:cuda", "cpu"]
    if retry:
        assert doc["pieces"]["0001"]["strength"] == 0.09
    rec = load_state(ctx)["stages"]["skin"]
    assert rec["frames_on"] == "cpu"
    assert [(f["from"], f["to"]) for f in rec["fallbacks"]] == [("remote:cuda", "cpu")]
    assert "fell off the bus" in rec["notices"][0]["message"]
    assert [lv for lv, m in said if "2 piece(s) run on cpu here" in m] == ["warning"]


def test_an_unreachable_worker_is_said_not_silent(ctx_factory, tmp_path, monkeypatch, worker):
    worker.stop()
    main = ts._face_clip(tmp_path / "take.mkv", 36)
    ctx, _ = ts._ctx(ctx_factory, main, 1.2, SPANS, **{"hardware.remote_cold_start_s": 0})
    said = []
    monkeypatch.setattr(ctx.events, "notice", lambda level, msg, **k: said.append((level, msg)))
    assert run_stage(ctx, load_stages()["skin"])
    from rushes.pipeline import preflight_plan

    plan = preflight_plan(ctx, load_stages(), ["skin"])["skin"]
    assert plan["backend"] == "cpu" and plan["decision"] == "local_remote_unavailable" and "unreachable" in plan["remote_reason"]
    rec = load_state(ctx)["stages"]["skin"]
    assert rec["fallbacks"] and rec["notices"][0]["kind"] == "remote_unused"
    assert any(lv == "warning" and "remote worker not used for skin/torch" in m for lv, m in said)


def _bokeh(ctx_factory, main, **values):  # noqa: ANN001, ANN003, ANN202
    ctx, _ = tb._ctx(ctx_factory, main, 1.2, SPANS, **values)
    assert run_stage(ctx, load_stages()["bokeh"])
    return ctx, read_artifact(ctx.w("bokeh.json"), "bokeh")


def test_bokeh_pieces_run_on_the_worker_with_every_gate(ctx_factory, tmp_path, worker):
    main = tb._clip(tmp_path / "take.mkv", 36)
    ctx, doc = _bokeh(ctx_factory, main, **{"hardware.remote": "auto"})
    assert worker.worker.stats["runs"] == 3 and list(doc["pieces"]) == ["0000", "0001", "0002"]
    assert all(p["frames_on"] == "torch:cpu" and p["subject_changed"] == 0 for p in doc["pieces"].values())
    rec = load_state(ctx)["stages"]["bokeh"]
    assert ("bokeh/torch", "remote:cuda") in [(e["engine"], e["backend"]) for e in rec["engines"]]
    shutil.rmtree(ctx.outdir)
    _, local = _bokeh(ctx_factory, main)
    gates = bokeh_stage.bokeh_gates(doc)[0]
    assert gates == bokeh_stage.bokeh_gates(local)[0] and all(gates.values())


def test_a_worker_made_bokeh_piece_samples_around_damaged_frames_like_a_local_one(ctx_factory, tmp_path, monkeypatch, worker):
    """#706 on the worker: the damaged offsets travel with the request, so the worker's piece reads its plate, grain and
    flicker from the same frames as one made here with the same PyTorch device, and is cached under a key saying so."""
    import rushes.picture.bokeh_torch as bt
    from rushes import mezzanine
    from rushes.artifacts import write_artifact

    main = tb._clip(tmp_path / "take.mkv", 40)
    dark = tmp_path / "dark.mkv"
    tb._ff("-i", main, "-vf", "lutyuv=y=16:u=128:v=128:enable='between(n,12,17)'", "-c:v", "ffv1", dark)
    real, sent = frames.bokeh_piece.fn, []

    def spy(req: frames.BokehReq, ctx: object) -> frames.PieceRes:  # the worker takes the request type it names
        sent.append(req.damaged)
        return real(req, ctx)

    monkeypatch.setattr(frames.bokeh_piece, "fn", spy)

    def run(**values):  # noqa: ANN003, ANN202
        ctx, _ = tb._ctx(ctx_factory, dark, 1.3, [(0.1, 1.2)], **values)
        doc = read_artifact(ctx.w("analysis.json"), "analysis")
        fps = float(tb.FPS)
        doc["rushes"]["main"]["damaged"] = [
            {"t0": 12 / fps, "t1": 18 / fps, "frame": 12, "frames": 6, "fps": fps, "kinds": ["black"]}
        ]
        write_artifact(ctx.w("analysis.json"), "analysis", doc)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        rec = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]
        out = tb._yuv(ctx.w("mezz") / "0000.mkv", count_frames(ctx.w("mezz") / "0000.mkv"))
        manifest = mezzanine.load_manifest(ctx)
        shutil.rmtree(ctx.outdir)
        return rec, out, manifest

    there, there_out, there_mezz = run(**{"hardware.remote": "auto"})
    assert worker.worker.stats["runs"] == 1 and sent and sent[0]  # the worker was told which frames are damaged
    assert there["frames_on"] == "torch:cpu" and there["plate"] == "median"
    monkeypatch.setattr(bt, "torch_device", lambda *a: CPU)  # this machine composites on the same PyTorch device
    here, here_out, _ = run(**{"hardware.remote": "off"})
    assert worker.worker.stats["runs"] == 1 and here["frames_on"] == "torch:cpu"
    assert {k: v for k, v in there.items() if k != "frames_on"} == {k: v for k, v in here.items() if k != "frames_on"}
    assert len(there_out) == len(here_out) and all(
        all(np.array_equal(a, b) for a, b in zip(fa, fb)) for fa, fb in zip(there_out, here_out)
    )
    assert there_mezz is not None and there_mezz["pieces"]["0000"].get("file")  # the worker's piece is the mezzanine


def test_bokeh_falls_back_to_this_machine_and_says_so(ctx_factory, tmp_path, monkeypatch, worker):
    def broken(req: frames.BokehReq, ctx: object) -> frames.PieceRes:  # the worker takes the request type it names
        raise EngineError("oom", "out of GPU memory")

    monkeypatch.setattr(frames.bokeh_piece, "fn", broken)
    main = tb._clip(tmp_path / "take.mkv", 36)
    ctx, doc = _bokeh(ctx_factory, main, **{"hardware.remote": "auto"})
    assert all(p["frames_on"] == "cpu" for p in doc["pieces"].values())
    rec = load_state(ctx)["stages"]["bokeh"]
    assert [(f["from"], f["to"], f["kind"]) for f in rec["fallbacks"]] == [("remote:cuda", "cpu", "oom")]


def test_the_run_plan_says_where_the_frames_go_and_why(ctx_factory, worker):
    from rushes.pipeline import placement, preflight_plan

    stages = load_stages()
    values = {"skin.enabled": True, "bokeh.enabled": True, "depth.engine": "depth/flat", "stages.skip": []}
    ctx = ctx_factory(**values)
    plan = preflight_plan(ctx, stages, ["skin", "bokeh"])
    for name in ("skin", "bokeh"):
        assert plan[name]["backend"] == "remote:cuda" and plan[name]["decision"] == "remote" and plan[name]["why"]
        assert placement(ctx, stages[name]).lane == plan[name]["lane"] == "remote:remote worker"
    # a bench found one lane far faster (the other under frames.SHARE_MIN of it): its numbers decide, the plan quotes them
    frames.save_speeds("skin", {"cpu": 9.0, "remote:remote worker": 0.4})
    frames.save_speeds("bokeh", {"cpu": 1.0, "remote:remote worker": 30.0})
    plan = preflight_plan(ctx, stages, ["skin", "bokeh"])
    assert plan["skin"]["backend"] == "cpu" and "0.4 frames/s on remote" in plan["skin"]["why"]
    assert plan["bokeh"]["backend"] == "remote:cuda" and "measured 30 frames/s" in plan["bokeh"]["why"]
    assert preflight_plan(ctx_factory(**values, **{"hardware.remote": "on"}), stages, ["skin"])["skin"]["decision"] == "remote"


def test_stage_bench_measures_each_device_and_saves(tmp_path, worker, capsys):
    import json

    from rushes import stage_bench

    main = tb._clip(tmp_path / "take.mkv", 12)
    argv = [str(main), "--stages", "bokeh", "--devices", "cpu,gpu,remote", "--frames", "12", "--save", "--json"]
    # the client's own probe says no GPU here (the fixture's fake one is the worker's)
    assert stage_bench.main(argv) == 0
    rows = {r["device"]: r for r in json.loads(capsys.readouterr().out)}
    assert 0 < rows["cpu"]["cpu_share"] <= 1
    assert rows["cpu"]["fps"] > 0 and rows["remote"]["fps"] > 0 and rows["remote"]["name"] == "remote:remote worker"
    assert "PyTorch sees no GPU" in rows["gpu"]["reason"]
    assert frames.speeds("bokeh") == {"cpu": rows["cpu"]["fps"], "remote:remote worker": rows["remote"]["fps"]}


def test_depth_scales_inside_the_decode(tmp_path, monkeypatch):
    """#318: the depth model reads small pictures, so no full-size RGB frame is ever made for it."""
    from types import SimpleNamespace

    from PIL import Image

    from rushes.engines import EngineCtx, depth
    from rushes.engines import matte as mt

    clip = tb._clip(tmp_path / "take.mkv", 12)
    size = depth.model_size(depth.display_size(clip), 28)
    real, shapes = mt.decode_range, []

    def spy(*a, **k):  # noqa: ANN002, ANN003, ANN202
        for rgb in real(*a, **k):
            shapes.append(rgb.shape[1::-1])
            yield rgb

    sess = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="x")],
        run=lambda out, feeds: [np.ones((1, feeds["x"].shape[1], *feeds["x"].shape[3:]), np.float32)],
    )
    monkeypatch.setattr(depth, "decode_range", spy)
    monkeypatch.setattr(depth, "_model", lambda: tmp_path / "vda.onnx")
    monkeypatch.setattr(depth, "_session", lambda *a: sess)
    ctx = EngineCtx(backend="cpu", scratch=tmp_path, params={"vda_short_side": 28}, log=lambda s: None)
    assert depth.vda_small.fn(depth.DepthReq(clip, 2, 10, 30.0), ctx).frames == 8
    assert size != depth.display_size(clip) and set(shapes) == {size} and len(shapes) == 8
    # the same frames, and the picture the model saw before to within the rounding of two bilinear scalers
    small = list(real(clip, 2, 10, 30.0, size=size))
    full = [np.asarray(Image.fromarray(f).resize(size, Image.BILINEAR)) for f in real(clip, 2, 10, 30.0)]
    assert len(small) == len(full) == 8
    assert max(np.abs(a.astype(int) - b.astype(int)).mean() for a, b in zip(small, full)) < 2.0


def test_the_worker_keeps_a_piece_so_the_next_stage_does_not_upload_it(tmp_path, worker):
    """skin's piece is bokeh's base: the worker already has it under its sha256."""
    main = ts._face_clip(tmp_path / "take.mkv", 12)
    from rushes.media import output_colour, probe, video_stream

    fmt = {"size": (ts.SIZE, ts.SIZE), "colour": output_colour(video_stream(probe(main))), "pix": "rgb24"}
    fmt |= {"ypix": "yuv420p", "kind": "ffv1"}
    settings = {"strength": 0.5, "redness": 0.7, "protect_beard": False, "feather": 0.015}
    client = rm.Client(rm.RemoteConfig(url=worker.url, token=TOKEN))
    from rushes.engines import EngineCtx

    ctx = EngineCtx(backend="remote:cuda", scratch=tmp_path / "s", params={}, log=lambda s: None)
    ctx.scratch.mkdir()
    res = rm.RemoteEngine(frames.skin_piece, client).run(
        frames.SkinReq(main, 0, 12, 30.0, None, settings, fmt, 2), ctx
    )  # fmt: skip
    assert client.has_blob(rm.sha256_file(res.video))


def test_worker_checks_between_plate_samples_after_rematte(ctx_factory, tmp_path, monkeypatch, worker):
    tb._check_sideways_move(ctx_factory, tmp_path, monkeypatch, 0.0, remote="auto")
    assert worker.worker.stats["runs"] == 2
