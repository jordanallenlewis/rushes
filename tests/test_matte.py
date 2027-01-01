"""matte: soft subject alpha per camera piece, behind the matte port (DESIGN 10.6, ADR 0009)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from scipy.ndimage import distance_transform_edt, gaussian_filter

from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.matte import MATTE, MatteReq, fake_engine, read_alpha, write_alpha
from rushes.engines.ports import EngineError
from rushes.engines.testing import engine_contract
from rushes.media import count_frames, probe, video_stream
from rushes.pipeline import LAYERS, STAGE_NAMES, load_stages, run_stage
from rushes.range_cache import piece_range
from rushes.timeline import from_dicts

from .conftest import has_ffmpeg
from .measurements import in_own_process, with_peak

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
FPS = 30.0
BOX = [0.4, 0.2, 0.2, 0.3]


@pytest.fixture(autouse=True)
def user_cache(tmp_path, monkeypatch):
    from rushes.models import models_dir

    monkeypatch.setenv("RUSHES_MODELS", str(models_dir()))  # fetched models stay visible to the slow tests
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "usercache"))


def _ff(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


def _ramp_clip(path: Path, seconds: float = 2.0, rate: str = "30") -> Path:
    """Luma rises 3 video levels per frame (lossless), so a frame's brightness tells its source index."""
    graph = f"nullsrc=s=160x90:r={rate},geq=lum='min(16+N*3\\,250)':cb=128:cr=128"
    _ff(
        "-f",
        "lavfi",
        "-i",
        graph,
        "-t",
        seconds,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-qp",
        0,
        "-pix_fmt",
        "yuv420p",
        path,
    )
    return path


def _face_rows(duration: float, present) -> list[dict]:  # noqa: ANN001
    rows = []
    for i in range(int(duration * 5)):
        t = i / 5
        on = present(t)
        rows.append(
            {
                "t": round(t, 4),
                "box": BOX if on else None,
                "score": 0.9 if on else None,
                "yaw": 0.0 if on else None,
                "pitch": 0.0 if on else None,
                "frontal": bool(on),
                "n": 1 if on else 0,
            }
        )
    return rows


def _ctx(ctx_factory, main: Path, duration: float, spans, present=lambda t: True, fps: float = FPS, **values):  # noqa: ANN001
    from rushes.stages.cut import timeline

    vals = {
        "matte.enabled": True,
        "matte.engine": "matte/fake",
        "matte.stride": 1,
        "matte.params.temporal": 0.0,
        "bokeh.enabled": True,
        "stages.skip": [],
    }
    ctx = ctx_factory(**{**vals, **values})
    ing = {"main": str(main), "cam": None, "audio_file": None, "duration": duration, "width": 160, "height": 90}
    ing |= {"fps": fps, "codec": "h264", "rotation": 0, "audio_streams": 0, "offsets": {}, "warnings": []}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    pieces = [{"src0": a, "src1": b, "sids": [i]} for i, (a, b) in enumerate(spans)]
    runtime = timeline(pieces, fps)
    edl = {"engine": "words", "fps": fps, "out_fps": fps, "source": str(main), "pieces": pieces, "runtime": runtime}
    edl |= {"source_duration": duration, "cut_sentences": [], "kept_sentences": list(range(len(spans))), "chapters": []}
    edl |= {"reject": [], "warnings": []}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    faces = _face_rows(duration, present)
    have = [f for f in faces if f["box"]]
    rush = {"rush": main.name, "offset": 0.0, "samples": len(faces), "size": [160, 90], "face_engine": "face/fake"}
    rush |= {
        "face_reason": None,
        "faces": faces,
        "scenes": [],
        "activity": [{"t": float(s), "value": 0.01} for s in range(int(duration))],
    }
    rush["face_stats"] = {
        "samples": len(faces),
        "found": len(have) / len(faces),
        "present": len(have) / len(faces),
        "median_box": BOX if have else None,
        "jitter": 0.0 if have else None,
    }
    rush["frontal"] = {"share": len(have) / len(faces), "of_faces": 1.0 if have else 0.0, "yaw_max": 0.35, "pitch_max": 0.5}
    write_artifact(ctx.w("analysis.json"), "analysis", {"fps": 5.0, "width": 160, "rushes": {"main": rush}})
    return ctx, edl


@pytest.fixture
def fake_matte():
    engines = []

    def make(**kw):
        eng = fake_engine(**kw)
        MATTE.register(eng)
        engines.append(eng)
        return eng

    yield make
    for eng in engines:
        MATTE._engines.pop(eng.manifest.id, None)


def test_stage_is_registered_in_the_picture_layer():
    assert LAYERS["matte"] == "picture"
    assert STAGE_NAMES.index("audio") < STAGE_NAMES.index("moves") < STAGE_NAMES.index("matte") < STAGE_NAMES.index("render")
    st = load_stages()["matte"]
    assert st.engine == "matte" and "matte" in st.reads and st.outputs == ["work/matte.json"]


def test_scoped_matte_consumers_cannot_read_outside_the_plan(ctx_factory):
    from rushes.stages.matte import matte_asset

    ctx = ctx_factory()
    path = ctx.w("matte/0000-000010-000020.mkv")
    path.parent.mkdir(parents=True)
    path.touch()
    doc = {
        "role": "main",
        "scope_version": 1,
        "pieces": {
            "0000-000010-000020": {
                "piece": 0,
                "out": [10, 20],
                "frames": 10,
            }
        },
    }
    assert matte_asset(ctx, doc, "main", 0, 12, 18, 0, 30) == (path, 2, None)
    with pytest.raises(AssertionError, match="outside the planned ranges"):
        matte_asset(ctx, doc, "main", 0, 9, 18, 0, 30)


@ffmpeg_only
def test_remote_piece_pipeline_overlaps_post_and_respects_its_byte_budget(ctx_factory, tmp_path, monkeypatch):
    """Infer for N+1 starts during post N, while frames x resolution keeps no more pieces live than the budget."""
    import threading
    import time
    from types import SimpleNamespace

    from rushes.engines import Engines
    from rushes.engines.matte import MatteRes, write_alpha
    from rushes.stages import matte as stage_matte

    main = _ramp_clip(tmp_path / "take.mp4", seconds=2.0)
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.0, 0.2), (0.3, 0.5), (0.6, 0.8)])
    piece_bytes = stage_matte._pipeline_bytes(6, 160, 90)
    monkeypatch.setenv("RUSHES_MATTE_BUDGET_MB", repr(2 * piece_bytes / 2**20))
    marks: list[tuple[str, int, float]] = []
    lock = threading.Lock()
    live = peak = 0

    class Client:
        def cancel_all(self):
            return None

    class Bound:
        backend = "remote:cuda"
        engine = SimpleNamespace(client=Client())
        manifest = SimpleNamespace(id="matte/pipeline-fake", version="1", overlap_s=0.0)

        def run(self, req, run_ctx):
            nonlocal live, peak
            weight = stage_matte._pipeline_bytes(req.f1 - req.f0, 160, 90)
            with lock:
                live += weight
                peak = max(peak, live)
                marks.append(("infer", req.f0, time.monotonic()))
            time.sleep(0.04)
            with lock:
                marks.append(("post-start", req.f0, time.monotonic()))
            time.sleep(0.12)
            out = run_ctx.w("scratch") / f"pipeline-{req.f0}.mkv"
            out.parent.mkdir(parents=True, exist_ok=True)
            write_alpha(out, [np.zeros((90, 160), np.float32)] * (req.f1 - req.f0), (160, 90), FPS)
            with lock:
                marks.append(("post-end", req.f0, time.monotonic()))
                live -= weight
            return MatteRes(out, req.f1 - req.f0)

    monkeypatch.setattr(Engines, "select", lambda self, family, **kw: Bound())
    stage_matte.matte(ctx)
    times = {(kind, f0): at for kind, f0, at in marks}
    starts = sorted(f0 for kind, f0, _ in marks if kind == "infer")
    assert times[("infer", starts[1])] < times[("post-end", starts[0])]
    assert peak <= 2 * piece_bytes
    assert list(read_artifact(ctx.w("matte.json"), "matte")["pieces"]) == ["0000", "0001", "0002"]


def test_a_piece_at_the_worker_lends_its_memory_to_the_next_one():
    """With room for one piece only, the next is still prepared and sent while the first is away; two never hold frames
    at once, and the earliest piece gets the memory first."""
    import threading

    from rushes.stages.matte import _Room

    room = _Room(lambda: 10, lambda: False)
    second_away, order, live, peak = threading.Event(), [], [0], [0]
    lock = threading.Lock()

    def work(what: str) -> None:
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            order.append(what)
        with lock:
            live[0] -= 1

    def piece(n: int) -> None:
        with room.held(n, 10):
            work(f"prepare {n}")
        if n == 1:
            second_away.set()
        elif not second_away.wait(20):
            order.append("starved")
        with room.place(n, 10):
            work(f"finish {n}")

    threads = [threading.Thread(target=piece, args=(n,)) for n in (0, 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert "starved" not in order and peak[0] == 1 and room.used == 0
    assert set(order) == {"prepare 0", "finish 0", "prepare 1", "finish 1"}


def test_freed_memory_goes_to_the_earliest_waiter_even_when_empty():
    from rushes.stages.matte import _Room

    room = _Room(lambda: 10, lambda: False)
    room.waiting = [2, 1]
    assert not room._fits(2, 10)
    assert room._fits(1, 12)  # a piece larger than the whole budget runs alone


def test_a_stopped_matte_run_leaves_no_piece_waiting_for_memory():
    from rushes.stages.matte import _Room

    stopped = [False]
    room = _Room(lambda: 10, lambda: stopped[0])
    with room.held(0, 10):
        stopped[0] = True
        for wait in (room.held, room.place):
            with pytest.raises(KeyboardInterrupt), wait(1, 10):
                pass
        assert room.used == 10 and room.waiting == []
    assert room.used == room.finishing == 0
    for wait in (room.held, room.place):
        with pytest.raises(KeyboardInterrupt), wait(1, 10):
            pass


def test_a_4k_piece_leaves_room_for_the_next_one_when_memory_is_free(monkeypatch):
    """#315: one 4K piece took 379 of the 384 MiB all pieces shared, so the remote GPU always waited for this box."""
    from rushes import hardware
    from rushes.engines import matte as mt
    from rushes.stages import matte as stage_matte

    piece = stage_matte._pipeline_bytes(128, 3840, 2160, 15)
    monkeypatch.delenv("RUSHES_MATTE_BUDGET_MB", raising=False)
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 30 * 2**30)
    assert stage_matte._pipeline_budget(3, 3840, 2160) == 3 * piece
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 13 * 2**30)  # a 16 GB computer: two, not three
    assert 2 * piece <= stage_matte._pipeline_budget(3, 3840, 2160) < 3 * piece
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 6 * 2**30)  # a small or busy one: one at a time, as before
    assert stage_matte._pipeline_budget(3, 3840, 2160) == mt.MATTE_FRAME_BUDGET < 2 * piece
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 30 * 2**30)
    monkeypatch.setenv("RUSHES_MATTE_BUDGET_MB", "500")
    assert stage_matte._pipeline_budget(3, 3840, 2160) == 500 * 2**20


@ffmpeg_only
def test_remote_piece_failure_cancels_peers_and_restarts_every_piece_once_locally(ctx_factory, tmp_path, monkeypatch):
    import threading
    import time

    from rushes.engines import BoundEngine, EngineError, Engines, Manifest
    from rushes.engines.matte import MatteRes, read_alpha, write_alpha
    from rushes.stages import matte as stage_matte

    main = _ramp_clip(tmp_path / "take.mp4", seconds=2.0)
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.0, 0.2), (0.3, 0.5), (0.6, 0.8)])
    fake_manifest = Manifest("matte/concurrent-fake", "matte", "1", "MIT", "inproc", ("cuda", "cpu"), {})
    started = threading.Barrier(3)
    cancelled = threading.Event()
    local_calls: list[int] = []
    constructed = 0

    class Client:
        def cancel_all(self):
            cancelled.set()

    class Remote:
        client = Client()
        manifest = fake_manifest

        def cancel_all(self):
            self.client.cancel_all()

        def run(self, req, ectx):
            started.wait(2)
            if req.f0 == 9:
                time.sleep(0.03)
                raise EngineError("unavailable", "worker failed")
            if req.f0 != 0:
                assert cancelled.wait(2)
                raise EngineError("failed", "cancelled peer")
            out = ectx.scratch / "remote.mkv"
            write_alpha(out, [np.full((90, 160), 0.2, np.float32)] * (req.f1 - req.f0), (160, 90), FPS)
            return MatteRes(out, req.f1 - req.f0)

    class Local:
        manifest = fake_manifest

        def run(self, req, ectx):
            nonlocal constructed
            if not local_calls:
                constructed += 1
            local_calls.append(req.f0)
            out = ectx.scratch / "local.mkv"
            write_alpha(out, [np.full((90, 160), 0.8, np.float32)] * (req.f1 - req.f0), (160, 90), FPS)
            return MatteRes(out, req.f1 - req.f0)

    remote = BoundEngine(Remote(), ("remote:cuda",))
    local = BoundEngine(Local(), ("cpu",))
    selections = []

    def select(_self, _family, **kwargs):
        selections.append(kwargs.get("remote"))
        return local if kwargs.get("remote") == "off" else remote

    monkeypatch.setattr(Engines, "select", select)
    stage_matte.matte(ctx)

    assert cancelled.is_set() and selections == [None, "off"]
    assert constructed == 1 and local_calls == [0, 9, 18]
    record = ctx.state["stages"]["matte"]
    assert [(e["engine"], e["backend"]) for e in record["engines"]] == [(fake_manifest.id, "cpu")]
    assert record["fallbacks"] == [
        {"from": f"{fake_manifest.id}:remote:cuda", "to": f"{fake_manifest.id}:cpu", "kind": "unavailable"}
    ]
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert {piece["backend"] for piece in doc["pieces"].values()} == {"cpu"}
    for key in doc["pieces"]:
        assert float(next(read_alpha(ctx.w(f"matte/{key}.mkv"))).mean()) > 0.7


@ffmpeg_only
def test_stage_repairs_only_frames_that_lose_part_of_the_subject_after_raw_recovery(
    ctx_factory, tmp_path, fake_matte, monkeypatch
):
    from rushes.engines import matte as engine_matte
    from rushes.picture import dropout
    from rushes.picture.alpha import MattePost
    from rushes.stages import matte

    fake_matte(pattern="disc")  # constant raw subject, so recovered() sees no loss
    main = tmp_path / "still.mp4"
    _ff("-f", "lavfi", "-i", "color=gray:s=160x90:r=30", "-t", "1", main)
    ctx, _ = _ctx(ctx_factory, main, 1.0, [(0.0, 1.0)])
    monkeypatch.setattr(dropout, "WIDTH", 80)  # exercise lifting the part from the measuring grid
    before, logs = [], []
    push = MattePost.push

    def lose_part(self, *args, **kwargs):
        alpha = push(self, *args, **kwargs).copy()
        if len(before) in (14, 15):
            alpha[:, 98:] = 0
        before.append(alpha.copy())
        return alpha

    monkeypatch.setattr(MattePost, "push", lose_part)
    monkeypatch.setattr(matte, "log", logs.append)
    # A uniform grey picture gives no colour evidence for the disc's soft rim; keep the strand drop out of this
    # byte-for-byte check of the dropout repair (it is tested on its own in test_strands.py).
    monkeypatch.setattr(engine_matte, "drop_strands", lambda q, _rgb: q)
    assert run_stage(ctx, load_stages()["matte"])
    assert any("repaired 2 dropout frame(s) after the finished-matte scan: [14, 15]" in line for line in logs)
    after = list(read_alpha(ctx.w("matte/0000.mkv"), raw=True))
    assert len(before) >= len(after) == 30  # the engine also processes trailing context outside the piece
    for i, (old, new) in enumerate(zip(before, after)):
        if i in (14, 15):
            assert old[45, 104] == 0 and new[45, 104] >= 32768
            assert np.all(new >= old)
        else:
            assert new.tobytes() == old.tobytes()
    rec = read_artifact(ctx.w("matte.json"), "matte")["pieces"]["0000"]
    assert rec["dropouts"] == []
    assert rec["repaired_dropouts"] == [14, 15]


@ffmpeg_only
def test_matte_with_fake_engine_writes_exact_frames(ctx_factory, tmp_path, fake_matte):
    fake_matte(pattern="luma")  # alpha = the frame's luma: frame k of the piece shows its source index
    main = _ramp_clip(tmp_path / "take.mp4")
    ctx, edl = _ctx(ctx_factory, main, 2.0, [(0.2, 0.8), (1.0, 1.9)])
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    pieces = from_dicts(edl["pieces"], FPS)
    assert sorted(doc["pieces"]) == ["0000", "0001"]
    for k, p in enumerate(pieces):
        rec = doc["pieces"][f"{k:04d}"]
        f = ctx.w("matte") / f"{k:04d}.mkv"
        vs = video_stream(probe(f))
        assert (vs["codec_name"], vs["pix_fmt"]) == ("ffv1", "gray16le")
        assert (vs["width"], vs["height"]) == (160, 90)
        assert count_frames(f) == p.frames == rec["frames"]
        assert rec["engine"] == "matte/fake" and rec["backend"] == "cpu"
        assert rec["stability"] is not None and 0 <= rec["stability"] <= 1 and 0 <= rec["area"] <= 1
        s0, s1 = piece_range(p, FPS, FPS)
        first = next(read_alpha(f))  # the piece starts on its own source frame, not on the padded range
        assert round(float(first.mean()) * 219 / 3) == s0  # full-range RGB: 3 video levels = 3 * 255 / 219
        assert s1 - s0 == p.frames
    state = json.loads((ctx.outdir / "state.json").read_text())["stages"]["matte"]
    assert state["status"] == "done" and state["engines"][0]["engine"] == "matte/fake"
    assert state["range_cache"]["misses"] == 2


@ffmpeg_only
def test_matte_skips_pieces_without_face(ctx_factory, tmp_path, fake_matte):
    """Review focus 2: a piece where the camera shows nobody is skipped with a reason, never an empty subject."""
    fake_matte()
    main = _ramp_clip(tmp_path / "take.mp4")
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.2, 0.8), (1.2, 1.9)], present=lambda t: t < 1.0)
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert doc["pieces"]["0000"]["frames"] > 0 and "skipped" not in doc["pieces"]["0000"]
    skipped = doc["pieces"]["0001"]
    assert "no face" in skipped["skipped"] and skipped["stability"] is None and skipped["area"] is None
    assert not (ctx.w("matte") / "0001.mkv").exists()
    assert (ctx.w("matte") / "0000.mkv").exists()


@ffmpeg_only
def test_matte_disabled_writes_an_empty_record(ctx_factory, tmp_path, fake_matte):
    fake_matte()
    main = _ramp_clip(tmp_path / "take.mp4")
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.2, 0.8)], **{"matte.enabled": False})
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert doc["pieces"] == {} and doc["reason"] == "matte.enabled = false"


@ffmpeg_only
def test_matte_with_no_alpha_consumer_selects_no_engine(ctx_factory, tmp_path, fake_matte):
    fake_matte()
    main = _ramp_clip(tmp_path / "take.mp4")
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.2, 0.8)], **{"bokeh.enabled": False})
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert doc["pieces"] == {} and doc["reason"] == "no planned picture range consumes the matte"
    assert "engines" not in ctx.state["stages"].get("matte", {})


def test_birefnet_never_uses_rembg_default_model():
    from rushes.engines import EngineCtx, EngineError
    from rushes.engines.matte_birefnet import birefnet

    model = birefnet.manifest.params_schema["properties"]["model"]
    assert "bria-rmbg" not in model["enum"] and "u2net" not in model["enum"] and "" not in model["enum"]
    assert model["default"] == "auto" and {"hr-matting", "portrait", "general-lite"} <= set(model["enum"])
    req = MatteReq(rush=Path("x.mp4"), f0=0, f1=1, fps=FPS, seed_mask=None)
    for bad in ("", "bria-rmbg"):
        with pytest.raises(EngineError) as e:
            birefnet.fn(req, EngineCtx(backend="cpu", scratch=Path("."), params={"model": bad, "temporal": 0.6}, log=print))
        assert e.value.kind == "bad_input" and "model" in e.value.message


def _flicker_alpha(path: Path, n: int, flicker: bool) -> Path:
    rng = np.random.default_rng(3)
    yy, xx = np.mgrid[0:90, 0:160]
    disc = (((xx - 80) / 30.0) ** 2 + ((yy - 45) / 35.0) ** 2 <= 1).astype(np.float32)
    frames = []
    for i in range(n):
        a = disc.copy()
        if flicker and i % 2:
            a = np.where(rng.random(a.shape) < 0.05, 1 - a, a)  # 5 % of pixels flip every other frame
        frames.append(a)
    write_alpha(path, iter(frames), (160, 90), FPS)
    return path


@ffmpeg_only
def test_stability_gate_fails_on_flicker(tmp_path):
    from rushes.stages.matte import alpha_stats, matte_gates

    steady = alpha_stats(_flicker_alpha(tmp_path / "steady.mkv", 20, False), [True] * 20, [True] * 20)
    noisy = alpha_stats(_flicker_alpha(tmp_path / "noisy.mkv", 20, True), [True] * 20, [True] * 20)
    assert steady["stability"] == 0.0 and noisy["stability"] > 0.03
    assert steady["area"] == pytest.approx(np.pi * 30 * 35 / (160 * 90), abs=0.01)
    doc = {"pieces": {"0000": {"engine": "matte/fake", "backend": "cpu", "frames": 20, **steady}}}
    g, _ = matte_gates(doc, max_flicker=0.010, min_area=0.02)
    assert g == {"matte_stability": True, "matte_empty": True}
    doc["pieces"]["0001"] = {"engine": "matte/fake", "backend": "cpu", "frames": 20, **noisy}
    g, info = matte_gates(doc, max_flicker=0.010, min_area=0.02)
    assert g["matte_stability"] is False and info["matte"]["unstable"] == ["0001"]
    # moving-camera frames do not count towards stability; frames without a face do not count towards area
    moving = alpha_stats(tmp_path / "noisy.mkv", [False] * 20, [True] * 20)
    assert moving["stability"] is None
    faceless = alpha_stats(tmp_path / "steady.mkv", [True] * 20, [False] * 20)
    assert faceless["area"] is None
    empty = {"pieces": {"0000": {"engine": "matte/fake", "backend": "cpu", "frames": 20, "stability": 0.0, "area": 0.005}}}
    assert matte_gates(empty, max_flicker=0.010, min_area=0.02)[0]["matte_empty"] is False


def _studio_samples(sway=5, microphone=False):
    y, x = np.mgrid[:360, :640]
    # A 44 x 120 foam cover, rounded at the top and flush with the bottom edge.
    mic = np.maximum(abs(x - 448.5) - 7, 0) ** 2 + np.maximum(254 - y, 0) ** 2 <= 14.5**2
    samples = []
    for i, dx in enumerate(np.rint(sway * np.sin(np.linspace(0, 2 * np.pi, 13)))):
        body = ((x - 320 - dx) / 115) ** 2 + (np.maximum(278 - y, 0) / 205) ** 2 <= 1
        if microphone:
            body |= mic & ((i != 0) | (y >= 290))
        samples.append(body.astype(np.float32))
    return samples, mic


@pytest.mark.parametrize("sway", [1, 5])
def test_static_foreground_no_ring_on_studio_presenter(sway):
    from rushes.stages.matte import static_foreground_mask

    samples, _ = _studio_samples(sway)
    assert not static_foreground_mask(samples).any()


def _studio_pictures(samples, mic=None):
    """Camera pixels for the samples: a light room, a gray shirt where the person is, the foam cover always in view."""
    frames = []
    for alpha in samples:
        frame = np.full((*alpha.shape, 3), 200, np.uint8)
        frame[alpha >= 0.5] = 90
        if mic is not None:
            frame[mic] = 25
        frames.append(frame)
    return frames


def test_static_foreground_does_not_hold_an_elbow_that_rests_and_then_moves_away():
    """An elbow is as still as a microphone until it lifts; where it was, the picture then shows the room."""
    from rushes.stages.matte import static_foreground_mask

    samples, elbow = _studio_samples(microphone=True)
    frames = _studio_pictures(samples)
    assert not static_foreground_mask(samples, frames).any()
    assert not static_foreground_mask(samples).any()  # no pictures: no evidence that the object is still there
    assert static_foreground_mask(samples, _studio_pictures(samples, elbow)).any()


def test_static_foreground_holds_whole_foam_microphone_and_passes_fragment_qa():
    from rushes.picture.alpha_health import FRAGMENT_FRACTION_LIMIT, fragment_residue
    from rushes.stages.matte import static_foreground_mask

    samples, mic = _studio_samples(microphone=True)
    samples = [gaussian_filter(a, 1.5) for a in samples]  # a matte edge is soft, never a step
    mask = static_foreground_mask(samples, _studio_pictures(samples, mic))
    held = mask >= 0.5
    assert held[distance_transform_edt(mic) > 3].all()  # all of it inside the soft edge
    assert not any(np.any(held & ~mic & (a < 0.5)) for a in samples)  # beside the microphone it adds nothing
    mask[held] = 1
    result = fragment_residue([np.maximum(a, mask) for a in samples])
    assert result["fragment_fraction"] <= FRAGMENT_FRACTION_LIMIT


def _swaying_person(with_arm: bool = False) -> list[np.ndarray]:
    yy, xx = np.mgrid[:90, :160]
    samples = []
    for i, dx in enumerate((-2, -1, 0, 1, 2, 1, 0, -1)):
        distance = np.sqrt(((xx - (80 + dx)) / 30) ** 2 + ((yy - 50) / 38) ** 2)
        alpha = np.clip((1.08 - distance) / 0.18, 0.0, 1.0).astype(np.float32)
        if with_arm:
            alpha[57:61, 100:145] = 0.18 if i % 2 else 0.72
        samples.append(alpha)
    return samples


def test_static_foreground_mask_rejects_a_swaying_person_and_keeps_only_a_microphone_arm():
    from rushes.stages.matte import static_foreground_mask

    assert not np.any(static_foreground_mask(_swaying_person()) >= 0.5)
    mask = static_foreground_mask(_swaying_person(with_arm=True))
    assert mask[59, 135] > 0.5
    assert mask[30, 80] < 0.1  # neither the person core nor its recurring soft edge is held


def test_static_foreground_mask_rejects_textured_chair_fragments_touching_the_person():
    from rushes.stages.matte import static_foreground_mask

    samples = _swaying_person()
    for i, alpha in enumerate(samples):
        texture = (np.indices((24, 28)).sum(axis=0) + i % 2) % 3 != 0
        alpha[48:72, 105:133][texture] = 0.62
    assert not np.any(static_foreground_mask(samples) >= 0.5)


@ffmpeg_only
def test_static_foreground_region_is_clamped_without_alpha_flicker(tmp_path):
    from rushes.stages.matte import _stabilize_foreground, static_foreground_mask

    frames = []
    for i in range(10):
        alpha = np.zeros((90, 160), np.float32)
        alpha[18:86, 55:105] = 1.0
        alpha[57:61, 100:145] = 0.15 if i % 2 else 0.75
        frames.append(alpha)
    mask = static_foreground_mask(frames)
    src, dst = tmp_path / "raw.mkv", tmp_path / "stable.mkv"
    write_alpha(src, frames, (160, 90), FPS)
    stats = _stabilize_foreground(src, dst, mask, (160, 90), FPS, [True] * 10, [True] * 10)
    arm = [float(a[59, 135]) for a in read_alpha(dst)]
    assert stats["frames"] == 10 and stats["foreground_flicker"] == 0.0
    assert stats["foreground_coverage"] == 1.0 and stats["foreground_dropout"] == 0.0
    assert min(arm) > 0.5 and max(arm) - min(arm) < 1e-6

    empty_path = tmp_path / "empty.mkv"
    assert _stabilize_foreground(src, empty_path, np.zeros_like(mask), (160, 90), FPS, [True] * 10, [True] * 10) is None
    assert not empty_path.exists()  # an empty object solve leaves the engine alpha file untouched


def test_detached_fragment_cleanup_keeps_a_briefly_detached_hand():
    from rushes.stages.matte import _detached_fragment_mask

    body = np.zeros((90, 160), np.float32)
    body[18:86, 55:105] = 1.0
    current = body.copy()
    current[48:55, 108:116] = 1.0  # hand separated for this frame by a motion-blurred gap
    current[65:68, 107:110] = 1.0  # persistent nearby chair speck
    adjacent = body.copy()
    adjacent[48:55, 100:116] = 1.0
    adjacent[65:68, 107:110] = 1.0
    remove = _detached_fragment_mask(adjacent, current, adjacent, np.zeros_like(current, bool))
    assert not np.any(remove[48:55, 108:116])
    assert np.any(remove[65:68, 107:110])


def _sample_clip(tmp_path: Path) -> Path:
    return _ramp_clip(tmp_path / "sample.mp4", 0.2)


@pytest.mark.slow
@ffmpeg_only
def test_mediapipe_engine_contract(tmp_path):
    from rushes.engines.matte_mediapipe import mediapipe_matte, unavailable_reason

    why = unavailable_reason()
    if why:
        pytest.skip(why)
    engine_contract(mediapipe_matte, MatteReq(rush=_sample_clip(tmp_path), f0=0, f1=4, fps=FPS, seed_mask=None))


@pytest.mark.slow
@ffmpeg_only
def test_birefnet_engine_contract(tmp_path):
    from rushes.engines.matte_birefnet import birefnet, unavailable_reason

    why = unavailable_reason("general-lite")  # the default model "auto" is general-lite on CPU
    if why:
        pytest.skip(why)
    engine_contract(birefnet, MatteReq(rush=_sample_clip(tmp_path), f0=0, f1=2, fps=FPS, seed_mask=None))


def test_piece_ranges_follow_the_rush_role_and_sync_offset(ctx_factory, tmp_path):
    """Pieces carry the ingest role ("primary" in old EDLs reads as "main"); a camera rush's range is shifted by its
    sync offset, as render shifts it."""
    from rushes.timeline import Piece, load_pieces

    assert from_dicts([{"rush": "primary", "src0": 1.0, "src1": 2.0, "out0": 0.0, "out1": 1.0}], FPS)[0].rush == "main"
    p = Piece("main", 1.0, 2.0, 0.0, 1.0, 0, 30)
    assert piece_range(p, FPS, FPS) == (30, 60)
    assert piece_range(p, FPS, FPS, offset=0.5) == (45, 75)
    assert piece_range(p, FPS, FPS, offset=-2.0) == (0, 30)  # never before the rush starts
    ctx, _ = _ctx(ctx_factory, tmp_path / "missing.mp4", 2.0, [(0.2, 0.8)])
    ing = read_artifact(ctx.w("ingest.json"), "ingest") | {"cam": str(tmp_path / "cam.mp4"), "offsets": {"cam": 0.25}}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    [(piece, rush, off)] = load_pieces(ctx, "cam")
    assert (piece.rush, rush.name, off) == ("main", "cam.mp4", 0.25)


def test_short_engine_name_resolves_to_the_family_id(ctx_factory, fake_matte):
    from rushes.engines import select

    fake_matte(id="matte/fakeshort")
    ctx = ctx_factory(**{"matte.engine": "fakeshort", "matte.params.temporal": 0.5})
    assert select("matte", ctx).manifest.id == "matte/fakeshort"


@ffmpeg_only
def test_matte_pipeline_streams_frames(tmp_path, monkeypatch):
    """Memory does not grow with the range: frames stream from the decoder into the FFV1 pipe, at most a bounded window
    of them in flight (the pipeline's look-ahead, `Plan.frames`), so both ranges are longer than the window. How full
    the window gets depends on thread timing (a slow runner can leave the short range's window part-empty), so the
    growth is bounded by the window itself, which is far less than keeping the 96 extra frames would cost."""
    from rushes.compute import split
    from rushes.engines.matte import _plan, threads

    monkeypatch.setenv("RUSHES_MATTE_THREADS", "4")  # the same window on every machine

    graph = "testsrc2=size=480x270:rate=30"
    clip = tmp_path / "long.mp4"
    _ff("-f", "lavfi", "-i", graph, "-t", 5, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", clip)
    peaks = in_own_process(_matte_peaks, clip)
    frame = 480 * 270 * 4  # one float32 alpha
    window = _plan(480, 270, 1, split((3, 1, 1), total=threads(None))[0]).frames
    in_flight = window * 480 * 270 * (3 + 4 + 4)  # each frame in flight: its RGB, alpha and luma
    kept = 96 * 2 * frame  # 96 more frames would add 96 alphas and lumas if kept
    assert in_flight < kept / 2, (window, in_flight, kept)  # the bound still tells streaming from keeping
    assert peaks[1] < peaks[0] + in_flight, (peaks, window)


def _matte_peaks(clip):
    from rushes.engines import EngineCtx

    eng = fake_engine()
    peaks = []
    for n in (48, 144):
        scratch = clip.parent / f"s{n}"
        scratch.mkdir()
        ctx = EngineCtx("cpu", scratch, {"temporal": 0.6}, lambda s: None)
        res, peak = with_peak(eng.fn, MatteReq(clip, 0, n, FPS), ctx)
        assert res.frames == n, res.frames
        peaks.append(peak)
    return peaks


@ffmpeg_only
def test_4k_matte_frames_in_flight_stay_within_one_budget(tmp_path, monkeypatch):
    """At 4K every queue of the pipeline together holds at most `MATTE_FRAME_BUDGET` bytes of frames (one RGB frame is
    25 MB): with 8 threads and three parallel models (MediaPipe's setup), the traced peak stays far below the 1 GiB a
    MediaPipe matte plans with, model memory aside."""
    from rushes.engines import matte as mt

    monkeypatch.setenv("RUSHES_MATTE_THREADS", "8")
    clip = tmp_path / "uhd.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=30", "-t", 1.5, "-c:v", "libx264", "-preset", "ultrafast", clip)
    frames, peak = in_own_process(_matte_4k_peak, clip)
    assert frames == 45
    frame = 3840 * 2160 * 3
    assert mt.MATTE_FRAME_BUDGET // frame <= 16
    assert peak < 640 * 2**20, peak / 2**20  # the frame budget plus the post-processing's few full-size planes


def _matte_4k_peak(clip):
    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt

    def run(x):
        h, w = x.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w]
        return ((((xx - w / 2) / (0.2 * w)) ** 2 + ((yy - h / 2) / (0.4 * h)) ** 2) <= 1).astype(np.float32)

    model = mt.Model(run=run, parallel=3)
    ctx = EngineCtx("cpu", clip.parent, {"temporal": 0.6}, lambda s: None)
    res, peak = with_peak(mt.run_matte, MatteReq(clip, 0, 45, FPS), ctx, model, 640, in_size=lambda w, h: (640, 360))
    return res.frames, peak


_PEAK = """
import json, resource, sys
from pathlib import Path
from rushes.engines.ports import EngineCtx
from rushes.engines.matte import MatteReq
from rushes.engines.matte_birefnet import birefnet
clip, scratch, model = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
res = birefnet.fn(MatteReq(clip, 0, 3, 30.0), EngineCtx("cpu", scratch, {"model": model, "temporal": 0.6}, print))
print(json.dumps({"frames": res.frames, "peak_gb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2}))
"""


@pytest.mark.slow
@ffmpeg_only
def test_birefnet_peak_memory_within_manifest(tmp_path):
    """The manifest's mem_gb (what workers_for and doctor plan with) covers a real run of a 1024 px model."""
    import sys

    from rushes.engines.matte_birefnet import birefnet, unavailable_reason

    model = next((m for m in ("general-lite", "portrait") if not unavailable_reason(m)), None)
    if model is None:
        pytest.skip(unavailable_reason("portrait"))
    clip = tmp_path / "mem.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30", "-t", 0.2, "-c:v", "libx264", "-preset", "ultrafast", clip)
    out = subprocess.run([sys.executable, "-c", _PEAK, clip, tmp_path, model], capture_output=True, text=True, check=True)
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["frames"] == 3 and got["peak_gb"] <= birefnet.manifest.mem_gb, got


def test_mediapipe_confidence_floor_is_removed():
    from rushes.engines.matte_mediapipe import levels

    out = levels(np.array([0.0, 0.08, 0.12, 0.5, 0.88, 0.98, 1.0]))
    assert out[:3].max() == 0.0 and out[-3:].min() == 1.0 and out[3] == pytest.approx(0.5)


def test_birefnet_auto_model_follows_backend_and_gpu_memory(ctx_factory, monkeypatch):
    """ADR 0009 addendum: CPU or a GPU under 10 GB -> general-lite, >= 10 GB -> portrait, >= 24 GB -> hr-matting; an
    explicit model always wins; BoundEngine.params (cache keys, records) sees the resolved model."""
    from rushes import hardware
    from rushes.engines import BoundEngine
    from rushes.engines.matte_birefnet import auto_model, birefnet

    assert auto_model("cpu")[0] == "general-lite"
    assert [auto_model("cuda", v)[0] for v in (None, 6.0, 12.0, 30.0)] == [
        "general-lite",
        "general-lite",
        "portrait",
        "hr-matting",
    ]
    assert auto_model("metal", 32.0)[0] == "hr-matting"  # metal means coreml for models
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda b: 16.0)
    ctx = ctx_factory(**{"matte.params.model": "auto"})
    gpu = BoundEngine(birefnet, ("cuda", "cpu"))
    assert gpu.params(ctx)["model"] == "portrait"
    assert "16 GB >= 10 GB" in ctx.state["stages"]["matte"]["resolved"]["matte/birefnet"]["why"]
    assert BoundEngine(birefnet, ("cpu",)).params(ctx)["model"] == "general-lite"
    explicit = ctx_factory(**{"matte.params.model": "hr-matting"})
    assert BoundEngine(birefnet, ("cpu",)).params(explicit)["model"] == "hr-matting"


def test_doctor_plan_shows_resolved_matte_model(tmp_path):
    from rushes import hardware
    from rushes.engines import builtin_ports
    from rushes.profiles import Profile

    builtin_ports()
    prof = Profile(
        name="t",
        path=tmp_path / "t.toml",
        values={"hardware.accel": "cpu", "plugins.allow": [], "matte.engine": "matte/birefnet"},
    )
    caps = {"cpu_count": 8, "onnxruntime_providers": ["CPUExecutionProvider"], "gpus": {}}
    m = hardware.stage_plan(prof, caps).get("matte")
    if m is None or m["engine"] is None:
        pytest.skip("onnxruntime is not installed")
    assert m["params"] == {"model": "general-lite", "precision": "fp32"} and "auto on CPU" in m["why"]


def test_auto_model_is_resolved_once_per_backend_and_again_on_fallback(ctx_factory, monkeypatch):
    """The GPU memory probe answers 12 GB, then 4 GB (another job started): every piece keeps the first choice; a
    fallback from cuda to cpu re-resolves with the CPU rule. The device asked is the one ONNX Runtime uses."""
    from rushes import hardware
    from rushes.engines import BoundEngine, EngineError, FnEngine
    from rushes.engines.matte_birefnet import _resolve, birefnet

    vram = iter([12.0, 4.0, 4.0])
    probes: list[str] = []
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda b: probes.append(b) or next(vram))
    seen: list[tuple[str, str]] = []
    gpu_gone = []

    def run(req, ectx):  # noqa: ANN001, ANN202
        seen.append((ectx.backend, ectx.params["model"]))
        if ectx.backend == "cuda" and gpu_gone:
            raise EngineError("unavailable", "the GPU went away")
        return req

    eng = FnEngine(birefnet.manifest, run)
    eng.resolver(_resolve)
    ctx = ctx_factory(**{"matte.params.model": "auto"})
    bound = BoundEngine(eng, ("cuda", "cpu"))
    for piece in range(2):
        bound.attempt(piece, ctx)
    assert seen == [("cuda", "portrait"), ("cuda", "portrait")] and probes == ["cuda"]
    rec = ctx.state["stages"]["matte"]["resolved"]["matte/birefnet"]
    assert rec["backend"] == "cuda" and rec["params"]["model"] == "portrait" and "device 0" in rec["why"]
    gpu_gone.append(True)
    seen.clear()
    _, used, _ = bound.attempt(2, ctx)
    assert used == "cpu" and seen == [("cuda", "portrait"), ("cpu", "general-lite")]
    assert ctx.state["stages"]["matte"]["resolved"]["matte/birefnet"]["backend"] == "cpu"
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "3,1")
    assert hardware.ort_device("cuda") == "3" and hardware.ort_device("cpu") == "0"


def test_key_time_resolution_writes_no_record(ctx_factory, monkeypatch):
    """resolved_changes (stage keys) and check_params (select) resolve "auto" without recording it; the
    record appears when the engine runs, with the same choice."""
    from rushes import hardware
    from rushes.engines import BoundEngine, FnEngine, builtin_ports
    from rushes.engines.matte_birefnet import _effective_precision, _resolve, birefnet
    from rushes.engines.ports import PORTS
    from rushes.engines.select import check_params

    builtin_ports()
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda b: 16.0)
    eng = FnEngine(birefnet.manifest, lambda req, ectx: req)
    eng.resolver(_resolve)
    ctx = ctx_factory(**{"matte.params.model": "auto"})
    ctx.stage = "matte"
    bound = BoundEngine(eng, ("cuda", "cpu"))
    assert bound.resolved_changes(ctx) == {"model": "portrait", "precision": _effective_precision("auto", "cuda")}
    check_params(PORTS["matte"], bound, ctx)
    assert "resolved" not in ctx.state.get("stages", {}).get("matte", {})
    bound.attempt(0, ctx)
    assert ctx.state["stages"]["matte"]["resolved"]["matte/birefnet"]["params"]["model"] == "portrait"


def test_static_flags_use_activity_without_a_face_track():
    """No face engine: faces are ignored (every frame counts as having one) but a pan still is not static."""
    from rushes.stages.matte import _frame_flags

    rush = {"offset": 0.0, "face_engine": None, "faces": [], "scenes": []}
    rush["activity"] = [{"t": 0.0, "value": 0.01}, {"t": 1.0, "value": 0.30}, {"t": 2.0, "value": 0.01}]
    static, face = _frame_flags(rush, 0, 90, FPS, 0.0)
    assert face == [True] * 90
    assert all(static[:30]) and not any(static[30:60]) and all(static[60:])
    # a camera rush 0.5 s ahead of the Take (offset +0.5): the activity of rush second 1 covers rush frames 30..59
    shifted = dict(rush, offset=0.5, activity=[{"t": s - 0.5, "value": a["value"]} for s, a in enumerate(rush["activity"])])
    static, _ = _frame_flags(shifted, 0, 90, FPS, 0.5)
    assert all(static[:30]) and not any(static[30:60]) and all(static[60:])


def test_auto_stride_uses_analyze_motion_and_face_speed_thresholds():
    pytest.importorskip("cv2", reason="auto stride needs OpenCV optical flow; without it every frame is matted")
    from rushes.stages.matte import resolve_stride

    base = {"activity": [{"t": 0.0, "value": 0.02}], "faces": [{"t": 0.0, "box": BOX}, {"t": 1.0, "box": BOX}]}
    assert resolve_stride("auto", base, 0.0, 2.0) == 2
    assert resolve_stride("auto", base | {"activity": [{"t": 0.0, "value": 0.005}]}, 0.0, 2.0) == 3
    assert resolve_stride("auto", base | {"activity": [{"t": 0.0, "value": 0.2}]}, 0.0, 2.0) == 1
    moving = dict(base, faces=[{"t": 0.0, "box": BOX}, {"t": 1.0, "box": [0.6, 0.2, 0.2, 0.3]}])
    assert resolve_stride("auto", moving, 0.0, 2.0) == 1
    assert resolve_stride("auto", None, 0.0, 2.0) == 2
    assert resolve_stride(3, base, 0.0, 2.0) == 3


def _ramp(path: Path, seconds: float, rate: int, vfr: bool = False) -> Path:
    """Like _ramp_clip at ``rate`` (2 levels a frame); ``vfr`` drops every fourth frame and keeps the timestamps (gaps:
    a VFR file)."""
    graph = f"nullsrc=s=160x90:r={rate},geq=lum='min(16+N*2\\,250)':cb=128:cr=128"
    if vfr:
        graph += ",select='not(eq(mod(n\\,4)\\,3))'"
    args = ["-f", "lavfi", "-i", graph, "-t", seconds, "-c:v", "libx264", "-preset", "ultrafast", "-qp", 0]
    _ff(*args, *(["-fps_mode", "vfr"] if vfr else []), "-pix_fmt", "yuv420p", path)
    return path


def _render_means(rush: Path, start: int, frames: int, fps: float, tail_clone: int = 2) -> list[float]:
    """Mean luma per frame of exactly what render's run_chain cuts for ``frames`` from index ``start`` (no seek)."""
    from rushes.engines.matte import luma
    from rushes.render.compose import run_chain

    graph = run_chain("0:v", start, frames, fps, "o", tail_clone=tail_clone)
    cmd = ["ffmpeg", "-v", "error", "-i", str(rush), "-filter_complex", graph, "-map", "[o]", "-fps_mode", "passthrough"]
    raw = subprocess.run([*cmd, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    n = len(raw) // (160 * 90 * 3)
    return [float(luma(np.frombuffer(raw, np.uint8)[i * 43200 : (i + 1) * 43200].reshape(90, 160, 3)).mean()) for i in range(n)]


@ffmpeg_only
@pytest.mark.parametrize(("fps", "rate"), [(30.0, "30"), (30000 / 1001, "30000/1001")])
@pytest.mark.parametrize("delay_ms", [300, -300])
def test_end_of_rush_decoders_hold_for_picture_delay(tmp_path, fps, rate, delay_ms):
    from rushes.engines.matte import decode_range
    from rushes.picture.yuv import layout, planar_fmt
    from rushes.stages.bokeh import _planes
    from rushes.stages.skin import _vf
    from rushes.timeline import video_tail_clone_frames

    rush = _ramp_clip(tmp_path / "take.mp4", seconds=2.0, rate=rate)
    ing = {"video_delays": {"main": {"video_delay_ms": delay_ms, "source": "override"}}}
    tail_clone = video_tail_clone_frames(ing, "main", fps)
    frames = round(0.1 * fps)  # shorter than the positive shift: its first requested frame is already past EOF
    start = round((1.9 + delay_ms / 1000.0) * fps)

    assert len(_render_means(rush, start, frames, fps, tail_clone)) == frames
    assert len(list(decode_range(rush, start, start + frames, fps, tail_clone=tail_clone))) == frames
    assert f"tpad=stop_mode=clone:stop={tail_clone}" in _vf(rush, fps, start, start + frames, "null", tail_clone=tail_clone)[1]
    vs = video_stream(probe(rush))
    lay = layout(planar_fmt(str(vs["pix_fmt"])))
    size = (int(vs["width"]), int(vs["height"]))
    assert len(list(_planes(rush, start, start + frames, fps, lay, size, tail_clone=tail_clone))) == frames


@ffmpeg_only
@pytest.mark.parametrize(("fps", "rate"), [(30.0, "30"), (30000 / 1001, "30000/1001")])
@pytest.mark.parametrize("delay_ms", [300, -300])
def test_matte_last_piece_at_rush_end_survives_picture_delay(ctx_factory, tmp_path, fake_matte, fps, rate, delay_ms):
    rush = _ramp_clip(tmp_path / "take.mp4", seconds=2.0, rate=rate)
    ctx, edl = _ctx(ctx_factory, rush, 2.0, [(1.9, 2.0)], fps=fps)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    ing["video_delays"] = {"main": {"video_delay_ms": delay_ms, "source": "override"}}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    fake_matte(pattern="luma")

    assert run_stage(ctx, load_stages()["matte"])
    rec = read_artifact(ctx.w("matte.json"), "matte")["pieces"]["0000"]
    want = from_dicts(edl["pieces"], fps)[0].frames
    assert "skipped" not in rec
    assert rec["frames"] == want == count_frames(ctx.w("matte/0000.mkv"))


def _set_rates(ctx, rush_fps: float, out_fps: float, spans) -> list:  # noqa: ANN001
    """Re-time the EDL of a _ctx run folder: the rush at ``rush_fps``, pieces cut at ``out_fps``."""
    from rushes.stages.cut import timeline

    ing = read_artifact(ctx.w("ingest.json"), "ingest") | {"fps": rush_fps}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl |= {"fps": out_fps, "out_fps": out_fps, "runtime": timeline(edl["pieces"], out_fps)}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    return from_dicts(edl["pieces"], out_fps)


@ffmpeg_only
@pytest.mark.parametrize("rate,vfr", [(25, False), (30, True)], ids=["25fps-rush-at-30", "vfr-rush-at-30"])
def test_alpha_is_at_the_output_rate_on_render_frames(ctx_factory, tmp_path, fake_matte, rate, vfr):
    """Ruling: matte at the output rate. A 25 fps rush cut at 30 fps and a VFR rush: alpha frame i of a piece is the
    picture render shows on output frame piece.f0 + i (the luma engine makes alpha = that frame's brightness)."""
    fake_matte(pattern="luma")
    main = _ramp(tmp_path / "take.mp4", 3.4, rate, vfr)
    spans = [(0.1, 0.7), (1.13, 1.9), (2.3, 3.1)]  # the last one decodes after an input seek
    ctx, _ = _ctx(ctx_factory, main, 3.4, spans)
    pieces = _set_rates(ctx, float(rate), 30.0, spans)
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    for k, p in enumerate(pieces):
        rec = doc["pieces"][f"{k:04d}"]
        f = ctx.w("matte") / f"{k:04d}.mkv"
        assert rec["fps"] == 30.0 and rec["frames"] == p.frames == count_frames(f)
        assert video_stream(probe(f))["r_frame_rate"] == "30/1"
        s0 = round(p.src0 * 30)
        assert rec["src"] == [s0, s0 + p.frames]
        got = [float(a.mean()) for a in read_alpha(f)]
        want = _render_means(main, s0, p.frames, 30.0)
        assert len(want) == p.frames
        assert np.allclose(got, want, atol=0.5 / 255), (k, got[:5], want[:5])


@ffmpeg_only
def test_last_piece_ending_on_the_final_frame_clones_the_tail(ctx_factory, tmp_path, fake_matte):
    """A piece that ends on (or up to 2 frames past) the rush's last frame is matted, its tail cloned like render's
    tpad; one that needs more is skipped with a coverage reason, not failed."""
    fake_matte(pattern="luma")
    main = _ramp_clip(tmp_path / "take.mp4")  # 60 frames
    ctx, edl = _ctx(ctx_factory, main, 2.0, [(1.0, 2.0), (1.0, 2.05), (1.5, 2.5)])
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    pieces = from_dicts(edl["pieces"], FPS)
    for k in (0, 1):
        p, rec = pieces[k], doc["pieces"][f"{k:04d}"]
        assert "skipped" not in rec and rec["frames"] == p.frames == count_frames(ctx.w("matte") / f"{k:04d}.mkv")
        got = [float(a.mean()) for a in read_alpha(ctx.w("matte") / f"{k:04d}.mkv")]
        assert np.allclose(got, _render_means(main, 30, p.frames, FPS), atol=0.5 / 255)
    assert pieces[1].frames > 30 and doc["pieces"]["0001"]["src"][1] > 60  # past the end: cloned frames
    assert "outside the main rush" in doc["pieces"]["0002"]["skipped"]
    assert not (ctx.w("matte") / "0002.mkv").exists()


@ffmpeg_only
def test_camera_that_starts_late_skips_the_pieces_before_it(ctx_factory, tmp_path, fake_matte):
    """A cam rush that starts 1 s into the Take: only its usable overlay piece is planned and matted."""
    fake_matte(pattern="luma")
    main = _ramp_clip(tmp_path / "take.mp4", 3.0)
    cam = _ramp_clip(tmp_path / "cam.mp4", 2.0)
    ctx, edl = _ctx(
        ctx_factory,
        main,
        3.0,
        [(0.2, 0.8), (1.2, 1.8)],
        **{"camoverlay.enabled": True, "camoverlay.style": "cutout", "camoverlay.corner": "left"},
    )
    ing = read_artifact(ctx.w("ingest.json"), "ingest") | {"cam": str(cam), "offsets": {"cam": -1.0}}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    assert run_stage(ctx, load_stages()["matte"])
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert doc["role"] == "cam" and doc["rush"] == "cam.mp4"
    assert "0000" not in doc["pieces"]
    rec = doc["pieces"]["0001"]
    p = from_dicts(edl["pieces"], FPS)[1]
    assert "skipped" not in rec and rec["src"] == [6, 6 + p.frames]
    got = [float(a.mean()) for a in read_alpha(ctx.w("matte") / "0001.mkv")]
    assert np.allclose(got, _render_means(cam, 6, p.frames, FPS), atol=0.5 / 255)


@pytest.mark.slow
@ffmpeg_only
def test_mediapipe_selfie_variant(tmp_path):
    """The single-class selfie segmenter runs too (mediapipe_model = "selfie"): exact frames, deterministic."""
    from rushes.engines import EngineCtx
    from rushes.engines.matte_mediapipe import mediapipe_matte, unavailable_reason

    why = unavailable_reason("selfie")
    if why:
        pytest.skip(why)
    clip = _sample_clip(tmp_path)
    outs = []
    for k in ("a", "b"):
        scratch = tmp_path / k
        scratch.mkdir()
        params = {"mediapipe_model": "selfie", "temporal": 0.6}
        res = mediapipe_matte.fn(MatteReq(clip, 0, 4, FPS), EngineCtx("cpu", scratch, params, lambda s: None))
        assert res.frames == 4 == count_frames(res.alpha)
        outs.append([a.tobytes() for a in read_alpha(res.alpha, raw=True)])
    assert outs[0] == outs[1]


def test_release_models_clears_the_birefnet_session():
    from rushes.engines.matte import release_models
    from rushes.engines.matte_birefnet import INPUT_SIZE, _session

    assert INPUT_SIZE == {"hr-matting": 2048, "portrait": 1024, "general-lite": 1024}
    _session.cache_clear()
    with pytest.MonkeyPatch.context() as mp:
        from rushes import hardware

        mp.setattr(hardware, "ort_session", lambda *a, **k: object())
        _session("m.onnx", "cpu")
        assert _session.cache_info().currsize == 1
        release_models()
        assert _session.cache_info().currsize == 0


@pytest.mark.parametrize(("backend", "low"), [("cpu", True), ("cuda", False), ("rocm", False), ("directml", False)])
def test_birefnet_low_memory_session_only_on_cpu(backend, low):
    # low-memory options save RAM on CPU but cost about 2.3x per inference on CUDA (540 vs 230 ms); a remote worker
    # runs the same engine with its local GPU backend, so it gets the GPU rule too
    from rushes.engines.matte_birefnet import _session

    seen = {}
    _session.cache_clear()
    with pytest.MonkeyPatch.context() as mp:
        from rushes import hardware

        mp.setattr(hardware, "ort_session", lambda model, providers, **k: seen.update(providers=providers, **k))
        _session("m.onnx", backend)
    _session.cache_clear()
    assert seen["providers"] == [backend]
    assert seen["low_memory"] is low


# ------------------------------------------------------------------------------------------------- refine (M1)
def test_resolve_refine_auto_is_off_over_a_fine_engine():
    from rushes.stages.matte import resolve_refine

    assert resolve_refine("auto", "matte/birefnet") == "off"
    assert resolve_refine("auto", "matte/fake") == "off"
    assert resolve_refine("auto", "matte/mediapipe") == "colour"
    assert resolve_refine("off", "matte/mediapipe") == "off"
    assert resolve_refine("colour", "matte/birefnet") == "colour"  # asked for by name: kept
    assert resolve_refine(None, "matte/mediapipe") == "off"  # unset reads as the default, off


def test_refine_is_off_by_default():
    """Experimental: the shipped profile leaves every engine's alpha as it is (docs/stages/matte.md says why)."""
    from rushes import profiles

    assert profiles.load("base").get("matte.refine") == "off"


def test_matte_stage_key_holds_the_resolved_refine(ctx_factory, fake_matte):
    """Over a fine engine "auto" resolves to "off", and an "off" refine leaves the stage key exactly as it was without
    the key; asking for a method by name changes the key."""
    from rushes.pipeline import cache_key

    fake_matte()
    st = load_stages()["matte"]
    base = {"matte.enabled": True, "matte.engine": "matte/fake", "bokeh.enabled": True}
    k_auto = cache_key(ctx_factory(**base, **{"matte.refine": "auto"}), st)
    k_off = cache_key(ctx_factory(**base, **{"matte.refine": "off"}), st)
    bare = ctx_factory(**base)
    bare.profile.values.pop("matte.refine", None)
    assert k_auto == k_off == cache_key(bare, st)
    assert cache_key(ctx_factory(**base, **{"matte.refine": "colour"}), st) != k_off


def _two_colour_clip(path: Path, seconds: float = 1.0) -> Path:
    """A beige wall with a blue block in the middle (the subject)."""
    graph = f"color=c=0xE0D8C8:s=160x90:r={int(FPS)},drawbox=x=60:y=20:w=40:h=70:color=0x3C466E:t=fill"
    _ff(
        "-f",
        "lavfi",
        "-i",
        graph,
        "-t",
        seconds,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-qp",
        0,
        "-pix_fmt",
        "yuv444p",
        path,
    )
    return path


@pytest.fixture
def soft_matte():
    """A coarse engine stand-in: the block's true mask blurred wide (as an upsampled low-resolution matte looks)."""
    from scipy import ndimage as ndi

    from rushes.engines.matte import run_matte
    from rushes.engines.ports import FnEngine, Manifest

    def run(req, ectx):
        def infer(rgb):
            h, w = rgb.shape[:2]
            m = np.zeros((h, w), np.float32)
            m[20:90, 60:100] = 1.0
            return np.clip(ndi.gaussian_filter(m, 4.0), 0, 1)

        return run_matte(req, ectx, infer, work_width=160)

    m = Manifest(
        id="matte/softfake", family="matte", version="1", licence="MIT", isolation="inproc", backends=("cpu",),
        params_schema={"type": "object", "additionalProperties": False, "properties": {"temporal": {"type": "number"}}},
        unit="range", overlap_s=0.0, mem_gb=0.1,
    )  # fmt: skip
    eng = FnEngine(m, run)
    MATTE.register(eng)
    yield eng
    MATTE._engines.pop(m.id, None)


def _error(path: Path) -> float:
    truth = np.zeros((90, 160), np.float32)
    truth[20:90, 60:100] = 1.0
    return float(np.mean([np.abs(a - truth).mean() for a in read_alpha(path)]))


def _band(path: Path) -> int:
    return sum(int(((a > 0.02) & (a < 0.98)).sum()) for a in read_alpha(path))


@ffmpeg_only
def test_matte_refines_pieces_when_asked_and_caches_them(ctx_factory, tmp_path, soft_matte):
    """matte.refine = "colour" re-estimates the band against the frame: a narrower band, recorded per piece and in
    the stage record; the engine's own range is served from the cache when only the refine changes, and a refined
    piece is served from the range cache on a forced re-run."""
    main = _two_colour_clip(tmp_path / "take.mp4")
    st = load_stages()["matte"]
    ctx, _ = _ctx(ctx_factory, main, 1.0, [(0.0, 0.9)], **{"matte.engine": "matte/softfake", "matte.refine": "off"})
    assert run_stage(ctx, st)
    off = ctx.w("matte") / "0000.mkv"
    band_off = _band(off)
    _error_off = _error(off)
    doc = read_artifact(ctx.w("matte.json"), "matte")
    assert "refine" not in doc["pieces"]["0000"]  # an off refine leaves the record as it was

    ctx2, _ = _ctx(ctx_factory, main, 1.0, [(0.0, 0.9)], **{"matte.engine": "matte/softfake", "matte.refine": "colour"})
    ctx2.outdir = ctx.outdir
    assert run_stage(ctx2, st)
    doc = read_artifact(ctx2.w("matte.json"), "matte")
    assert doc["pieces"]["0000"]["refine"] == "colour"
    assert doc["pieces"]["0000"]["refine_area_loss"] <= 0.01 and doc["pieces"]["0000"]["refine_blockiness"] <= 1.5
    refined = ctx2.w("matte") / "0000.mkv"
    assert _band(refined) < band_off and _error(refined) < _error_off  # closer to the block's true edge
    state = json.loads((ctx2.outdir / "state.json").read_text())["stages"]["matte"]
    assert state["range_cache"]["hits"] == 1  # the engine range: unchanged by the refine
    assert state["refine_cache"] == {"hits": 0, "misses": 1}
    assert run_stage(ctx2, st, force=True)
    state = json.loads((ctx2.outdir / "state.json").read_text())["stages"]["matte"]
    assert state["refine_cache"] == {"hits": 1, "misses": 0}


def test_refine_harm_gates():
    """A refined piece that lost subject area or gained block structure fails qa, whatever bokeh's band gate says; no
    refine gates when nothing was refined."""
    from rushes.stages.matte import matte_gates

    base = {"engine": "matte/mediapipe", "backend": "cpu", "fps": 30.0, "frames": 10, "stability": 0.001, "area": 0.3}
    plain = {"pieces": {"0000": dict(base)}}
    gates, _ = matte_gates(plain, 0.01, 0.02)
    assert "matte_refine_area" not in gates and "matte_refine_blocks" not in gates
    good = {"pieces": {"0000": base | {"refine": "colour", "refine_area_loss": 0.001, "refine_blockiness": 1.05}}}
    gates, _ = matte_gates(good, 0.01, 0.02)
    assert gates["matte_refine_area"] and gates["matte_refine_blocks"]
    cut = {"pieces": {"0000": base | {"refine": "colour", "refine_area_loss": 0.08, "refine_blockiness": 1.05}}}
    gates, info = matte_gates(cut, 0.01, 0.02)
    assert not gates["matte_refine_area"] and info["matte"]["refine_area_lost"] == ["0000"]
    tiles = {"pieces": {"0000": base | {"refine": "colour", "refine_area_loss": 0.0, "refine_blockiness": 3.2}}}
    gates, info = matte_gates(tiles, 0.01, 0.02)
    assert not gates["matte_refine_blocks"] and info["matte"]["refine_blocky"] == ["0000"]


# ------------------------------------------------------------------------------------------------- W43: fast path
def _old_run_matte(req, infer, work_width, strength, q16=False):
    """`run_matte` as it was before 0.3.0rc2 (whole frames, one at a time), as the reference for the fast path."""
    from rushes.engines.face import display_size
    from rushes.engines.matte import FEATHER_PX_AT_1080P, GUIDED_EPS, GUIDED_R_DIV, decode_range, low_size, luma, resize
    from rushes.picture.alpha import feather, guided_upsample, temporal_filter

    W, H = display_size(req.rush)
    lo = low_size((W, H), work_width)
    r = max(2, round(lo[0] / GUIDED_R_DIV))
    px = FEATHER_PX_AT_1080P * W / 1920.0
    ups, ys = [], []
    for rgb in decode_range(req.rush, req.f0, req.f1, req.fps):
        y = luma(rgb)
        a = np.clip(resize(infer(rgb), lo), 0.0, 1.0)
        if q16:  # the 16-bit grid the fast path puts it on
            a = np.rint(a * 65535.0).astype("<u2").astype(np.float32) / np.float32(65535)
        ups.append(guided_upsample(a, y, r, GUIDED_EPS))
        ys.append(y)
    return [np.rint(np.clip(feather(a, px), 0.0, 1.0) * 65535.0).astype("<u2") for a in temporal_filter(ups, ys, strength)]


@ffmpeg_only
@pytest.mark.parametrize("pattern", ["disc", "luma", "noisy"])
def test_fast_run_matte_matches_the_old_path(tmp_path, monkeypatch, pattern):
    """The pipelined, tiled `run_matte` against the old whole-frame loop on a synthetic clip. Two deliberate changes:
    the low-resolution alpha on the 16-bit grid (as it crosses the wire to and from a remote worker) moves an output
    sample by at most 10 16-bit levels (1.5e-4; the guided filter amplifies a 7.6e-6 step by at most
    1 + 1 / (2 sqrt(eps)) = 16.8), and the near-constant fill (`FILL_NEAR`, 4 levels) by at most 2 x 4 + 1; the tiled
    post-processing adds at most 1 level. ``noisy`` (a disc with 0-3 levels of model noise, like BiRefNet's) makes the
    near fill happen, so the whole bound, 19 levels, is checked end to end."""
    import re

    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt
    from rushes.engines.matte import luma

    monkeypatch.setenv("RUSHES_MATTE_THREADS", "3")
    # The old loop predates the strand drop (tested on its own in test_strands.py); compare the post-processing alone.
    monkeypatch.setattr(mt, "drop_strands", lambda q, _rgb: q)
    clip = tmp_path / "c.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=480x270:rate=30", "-t", 1, "-c:v", "libx264", "-preset", "ultrafast", clip)
    req = MatteReq(clip, 2, 26, FPS)

    def run(sub: str) -> tuple[list, float]:
        logs: list[str] = []
        res = fake_engine(pattern).fn(req, EngineCtx("cpu", tmp_path / sub, {"temporal": 0.6}, logs.append))
        pct = [float(m.group(1)) for s in logs for m in [re.search(r"(\d+) % of tiles computed", s)] if m]
        return list(read_alpha(res.alpha, raw=True)), pct[0]

    (tmp_path / "a").mkdir()
    got, pct = run("a")

    def disc(rgb):
        h, w = rgb.shape[:2]
        yy, xx = np.mgrid[0:h, 0:w]
        return ((((xx - w / 2) / (0.2 * w)) ** 2 + ((yy - h / 2) / (0.4 * h)) ** 2) <= 1).astype(np.float32)

    infer = {"luma": luma, "disc": disc, "noisy": mt._noisy_disc(disc)}[pattern]
    old = _old_run_matte(req, infer, 160, 0.6)
    if pattern == "noisy":
        infer = mt._noisy_disc(disc)
    q16 = _old_run_matte(req, infer, 160, 0.6, q16=True)
    assert len(got) == len(old) == 24
    bound, qbound = (19, 9) if pattern == "noisy" else (10, 1)
    for g, o, q in zip(got, old, q16):
        assert np.abs(g.astype(np.int32) - o.astype(np.int32)).max() <= bound
        assert np.abs(g.astype(np.int32) - q.astype(np.int32)).max() <= qbound
    if pattern == "noisy":  # the near fill really happened: without it, more tiles are computed
        monkeypatch.setattr(mt, "FILL_NEAR", 0.0)
        (tmp_path / "b").mkdir()
        _, exact_pct = run("b")
        assert pct < exact_pct, (pct, exact_pct)


@ffmpeg_only
def test_stride_three_reconstructs_slow_synthetic_motion_close_to_stride_one(tmp_path):
    pytest.importorskip("cv2")
    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt

    frames = []
    yy, xx = np.mgrid[:90, :160]
    for i in range(12):
        disc = (xx - (55 + i)) ** 2 + (yy - 45) ** 2 <= 22**2
        frames.append(np.repeat(np.where(disc[..., None], 220, 20).astype(np.uint8), 3, axis=2))
    clip = tmp_path / "slow.mkv"
    mt.write_rgb(clip, frames, FPS)

    def run(stride: int, name: str):
        scratch = tmp_path / name
        scratch.mkdir()
        calls = []

        def infer(rgb):
            calls.append(1)
            return (mt.luma(rgb) > 0.5).astype(np.float32)

        req = MatteReq(clip, 0, len(frames), FPS, stride=stride)
        result = mt.run_matte(req, EngineCtx("cpu", scratch, {"temporal": 0.0}, lambda s: None), infer, work_width=80)
        return result, calls

    exact, exact_calls = run(1, "exact")
    reconstructed, stride_calls = run(3, "stride")
    errors = [float(np.abs(a - b).mean()) for a, b in zip(read_alpha(exact.alpha), read_alpha(reconstructed.alpha), strict=True)]
    assert max(errors) < 0.03
    assert len(stride_calls) < len(exact_calls) == len(frames)


@ffmpeg_only
def test_stride_adaptively_infers_frames_when_warped_neighbours_disagree(tmp_path):
    pytest.importorskip("cv2")
    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt

    frames = [np.full((90, 160, 3), value, np.uint8) for value in (0, 0, 255, 255, 255)]
    clip = tmp_path / "fast.mkv"
    mt.write_rgb(clip, frames, FPS)

    def run(stride: int, name: str):
        scratch = tmp_path / name
        scratch.mkdir()
        calls = []

        def infer(rgb):
            calls.append(1)
            return np.full(rgb.shape[:2], float(rgb[0, 0, 0] > 127), np.float32)

        req = MatteReq(clip, 0, len(frames), FPS, stride=stride)
        result = mt.run_matte(req, EngineCtx("cpu", scratch, {"temporal": 0.0}, lambda s: None), infer, work_width=80)
        return result, calls

    exact, _ = run(1, "exact")
    adaptive, calls = run(3, "adaptive")
    assert len(calls) > len(mt._keyframes(len(frames), 3))
    for a, b in zip(read_alpha(exact.alpha, raw=True), read_alpha(adaptive.alpha, raw=True), strict=True):
        assert np.array_equal(a, b)


def test_stride_is_part_of_request_engine_fingerprint(ctx_factory, tmp_path):
    from rushes.engines import BoundEngine

    engine = fake_engine()
    bound = BoundEngine(engine, ("cpu",))
    ctx = ctx_factory(**{"matte.engine": engine.manifest.id})
    clip = tmp_path / "clip.mkv"
    clip.write_bytes(b"fingerprint only")
    one = MatteReq(clip, 0, 3, FPS, stride=1)
    three = MatteReq(clip, 0, 3, FPS, stride=3)
    assert one.engine_cache_material() == {"stride": 1, "tail_clone": 2, "temporal": 5, "dropout": 3, "strands": 1, "pockets": 11}
    assert bound.fingerprint(ctx=ctx, req=one) != bound.fingerprint(ctx=ctx, req=three)


@pytest.mark.parametrize(
    ("H", "W", "lo"), [(2160, 3840, (360, 640)), (90, 160, (45, 80)), (100, 150, (37, 64)), (64, 64, (64, 64))]
)
def test_luma_lo_is_the_block_mean_of_the_whole_frame_luma(H, W, lo):
    """`luma_lo` (in cache-sized bands, no full-resolution luma kept) is the block mean of `_luma_rgb`, bit for bit;
    `_luma_rgb` (element by element, so a tile's luma equals the frame's) is `luma` to float32 rounding."""
    from rushes.engines.matte import luma, luma_lo
    from rushes.picture.alpha import _block_mean, _luma_rgb

    rgb = np.random.default_rng(1).integers(0, 256, (H, W, 3), dtype=np.uint8)
    ref = _luma_rgb(rgb)
    assert np.array_equal(luma_lo(rgb, lo), _block_mean(ref, lo))
    assert np.abs(ref - luma(rgb)).max() <= 2e-7
    tile = rgb[5:30, 7:40]
    assert np.array_equal(_luma_rgb(tile), ref[5:30, 7:40])


@ffmpeg_only
def test_mediapipe_parallel_segmenters_match_one(tmp_path, monkeypatch):
    """The segmenters run in IMAGE mode (no state between frames), so three in parallel give exactly the frames, in
    order, that one gives."""
    from rushes import compute
    from rushes.engines import EngineCtx
    from rushes.engines import matte_mediapipe as mm

    if mm.unavailable_reason():
        pytest.skip(mm.unavailable_reason())
    clip = tmp_path / "moving.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30", "-t", 1, "-c:v", "libx264", "-preset", "ultrafast", clip)
    monkeypatch.setattr(compute, "available_cores", lambda: 9)
    outs = []
    for n in (1, 3):
        scratch = tmp_path / f"n{n}"
        scratch.mkdir()
        ctx = EngineCtx("cpu", scratch, {"temporal": 0.6}, lambda s: None, threads=3 * n)
        res = mm.mediapipe_matte.fn(MatteReq(clip, 0, 24, FPS), ctx)
        outs.append([a.tobytes() for a in read_alpha(res.alpha, raw=True)])
    assert len(outs[0]) == 24 and outs[0] == outs[1]


def test_timings_line_round_trips_through_the_bench_parser():
    """`Timings.line` carries wall seconds, bytes and CPU ms per frame; `rushes.matte_bench.parse` reads them back."""
    from rushes.engines.matte import Timings
    from rushes.matte_bench import parse, table

    t = Timings()
    t.add("decode", 1.5)
    t.add("luma", 2.0, 0.5)
    with t.span("feather"):
        sum(range(1000))
    t.bytes["upload"] = 2_000_000
    t.note = "26 % of tiles computed, 8 threads"
    got = parse("remote: " + t.line(10, 4.0))
    assert got is not None and got["frames"] == 10 and got["wall"] == 4.0
    assert got["stages"]["decode"] == 1.5 and got["stages"]["luma"] == 2.0 and "feather" in got["stages"]
    assert got["cpu"]["luma"] == 50.0 and "decode" not in got["cpu"] and "feather" in got["cpu"]
    assert got["bytes"] == {"upload": 2.0}
    assert "cpu ms/frame" in table(got, None)


@ffmpeg_only
def test_the_worker_half_refuses_requests_outside_the_models_geometry(tmp_path, monkeypatch):
    """An authenticated client is still not trusted with sizes (protocol 3): the proxy must be the model's input size,
    the low-resolution alpha no wider than it and of a sane shape, the rate finite, the frame count bounded."""
    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt

    proxy = tmp_path / "p.mkv"
    mt.write_rgb(proxy, [np.zeros((32, 32, 3), np.uint8)] * 3, 30.0)
    ctx = EngineCtx("cpu", tmp_path, {}, lambda s: None)

    def low(**kw):
        return mt.run_matte_low(mt.MatteLowReq(**{"proxy": proxy, "width": 32, "height": 18, "fps": 30.0, **kw}),
                                ctx, lambda x: np.zeros(x.shape[:2], np.float32), in_size=(32, 32))  # fmt: skip

    assert low().frames == 3
    for bad in ({"width": 64}, {"width": 1}, {"height": 32 * 9}, {"fps": float("nan")}, {"fps": 0.0}, {"fps": 1e9}):
        with pytest.raises(EngineError) as e:
            low(**bad)
        assert e.value.kind == "bad_input", bad
    big = tmp_path / "big.mkv"
    mt.write_rgb(big, [np.zeros((48, 48, 3), np.uint8)], 30.0)
    with pytest.raises(EngineError) as e:
        low(proxy=big)
    assert e.value.kind == "bad_input" and "48x48" in e.value.message
    monkeypatch.setattr(mt, "MAX_LOW_FRAMES", 2)
    with pytest.raises(EngineError) as e:
        low()
    assert e.value.kind == "bad_input" and "frames" in e.value.message


@settings(deadline=None, max_examples=200)
@given(st.integers(16, 16384), st.integers(16, 16384), st.integers(1, 4), st.integers(1, 16), st.integers(0, 64))
def test_matte_plan_fits_its_byte_budget_or_refuses(W, H, parallel, nthreads, free_gib):
    """Every queue of a matte together holds at most its byte budget of full-resolution frames, at any size: the queues
    shrink to one frame each; a size whose smallest pipeline exceeds `matte_budget()` gets exactly that pipeline's
    bytes when they fit a quarter of the free memory (`rushes.hardware.mem_headroom_bytes`), and only otherwise is
    refused (no floor of frames regardless of their size, which held about 1.3 GB at 8K)."""
    from rushes import hardware
    from rushes.engines import matte as mt

    frame = W * H * 3
    saved = hardware.mem_headroom_bytes
    hardware.mem_headroom_bytes = lambda: free_gib * 2**30
    try:
        plan = mt._plan(W, H, parallel, nthreads)
    except EngineError as e:
        assert e.kind == "bad_input" and "RUSHES_MATTE_BUDGET_MB" in (e.fix or "")
        assert mt.MIN_FRAMES * frame > max(mt.matte_budget(), free_gib * 2**30 // 4)
        return
    finally:
        hardware.mem_headroom_bytes = saved
    assert plan.frames * frame <= plan.budget
    assert plan.budget == mt.matte_budget() or plan.budget == mt.MIN_FRAMES * frame <= free_gib * 2**30 // 4
    assert min(plan.decode, plan.ahead, plan.parallel, plan.lift, plan.post) >= 1 and plan.parallel <= parallel
    assert plan.ahead <= nthreads + 2


def test_matte_plan_at_4k_8k_and_with_a_bigger_budget(monkeypatch):
    """8K at the default budget runs at the smallest pipeline when the machine has the memory (logged as a raised
    budget), and is refused only when a quarter of the free memory cannot hold it either."""
    from rushes import hardware
    from rushes.engines import matte as mt

    monkeypatch.delenv("RUSHES_MATTE_BUDGET_MB", raising=False)
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 64 * 2**30)
    p4 = mt._plan(3840, 2160, 3, 8)
    assert p4.frames <= 16 and p4.parallel == 3 and not p4.raised
    p8 = mt._plan(7680, 4320, 3, 8)  # 95 MiB a frame: the smallest pipeline is 9 of them, 890 MiB
    assert p8.raised and p8.frames == mt.MIN_FRAMES and p8.budget == mt.MIN_FRAMES * 7680 * 4320 * 3
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 2 * 2**30)  # a quarter is 512 MiB: too little
    with pytest.raises(EngineError) as e:
        mt._plan(7680, 4320, 3, 8)
    assert e.value.kind == "bad_input" and "7680x4320" in e.value.message
    monkeypatch.setenv("RUSHES_MATTE_BUDGET_MB", "1024")  # an explicit budget is the starting point
    p8 = mt._plan(7680, 4320, 3, 8)
    assert not p8.raised and p8.frames * 7680 * 4320 * 3 <= 1024 * 2**20


def test_mem_headroom_is_the_lowest_of_memavailable_and_the_cgroup(tmp_path):
    from rushes import hardware

    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:       32000000 kB\nMemAvailable:   8000000 kB\n")
    (tmp_path / "cg" / "job").mkdir(parents=True)
    proc = tmp_path / "cgroup"
    proc.write_text("0::/job\n")
    assert hardware.mem_headroom_bytes(str(meminfo), str(proc), str(tmp_path / "cg")) == 8000000 * 1024
    (tmp_path / "cg" / "job" / "memory.max").write_text(str(3 * 2**30))
    (tmp_path / "cg" / "job" / "memory.current").write_text(str(2 * 2**30))
    assert hardware.mem_headroom_bytes(str(meminfo), str(proc), str(tmp_path / "cg")) == 2**30
    # file cache the kernel drops on demand is free memory there too, as in MemAvailable
    (tmp_path / "cg" / "job" / "memory.stat").write_text(f"anon {2**30}\ninactive_file {2**29}\nactive_file 4096\n")
    assert hardware.mem_headroom_bytes(str(meminfo), str(proc), str(tmp_path / "cg")) == 2**30 + 2**29


@ffmpeg_only
def test_worker_batches_frames_and_splits_tiny_pieces_byte_identically(tmp_path, monkeypatch):
    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt

    proxies = []
    for piece in range(2):
        proxy = tmp_path / f"proxy-{piece}.mkv"
        frames = [np.full((32, 32, 3), piece * 40 + i * 10, np.uint8) for i in range(2)]
        mt.write_rgb(proxy, frames, 30.0)
        proxies.append(proxy)
    calls: list[tuple[int, ...]] = []

    def run(x):
        return np.asarray(x, np.float32).mean(axis=2) / np.float32(255)

    def batch(xs):
        composition = tuple(int(np.asarray(x)[0, 0, 0]) for x in xs)
        calls.append(composition)
        delta = np.float32(sum(composition) / 1000.0)
        return [np.clip(run(x) + delta, 0.0, 1.0) for x in xs]

    monkeypatch.setenv("RUSHES_MATTE_BATCH", "4")
    batched_dir = tmp_path / "batched"
    batched_dir.mkdir()
    reqs = [mt.MatteLowReq(proxy, 32, 32, 30.0) for proxy in proxies]
    got = mt.run_matte_low_batch(
        mt.MatteLowBatchReq(reqs), EngineCtx("cuda", batched_dir, {}, lambda s: None), mt.Model(run=run, batch=batch)
    )
    assert calls == [(0, 10), (40, 50)] and [r.frames for r in got.results] == [2, 2]
    for i, req in enumerate(reqs):
        serial_dir = tmp_path / f"serial-{i}"
        serial_dir.mkdir()
        solo_calls = []

        def solo_batch(xs, _solo_calls=solo_calls):
            before = len(calls)
            ys = batch(xs)
            _solo_calls.extend(calls[before:])
            return ys

        want = mt.run_matte_low(req, EngineCtx("cuda", serial_dir, {}, lambda s: None), mt.Model(run=run, batch=solo_batch))
        assert solo_calls == [calls[i]]
        got_bytes = [frame.tobytes() for frame in mt.read_alpha(got.results[i].alpha, raw=True)]
        want_bytes = [frame.tobytes() for frame in mt.read_alpha(want.alpha, raw=True)]
        assert got_bytes == want_bytes


@pytest.mark.slow
def test_real_birefnet_portrait_batch_four_is_reproducible_and_drift_is_within_one_8bit_code():
    """The real CPU ONNX export repeats batch-four bytes and bounds its deliberate difference from serial inference."""
    from rushes.engines.matte_birefnet import INPUT_SIZE, _model, _session, birefnet_model, unavailable_reason

    why = unavailable_reason("portrait", "cpu")
    if why:
        pytest.skip(why)
    size = INPUT_SIZE["portrait"]
    yy, xx = np.mgrid[:size, :size]
    frames = [
        np.stack(
            ((xx + i * 17) % 256, (yy * 3 + i * 29) % 256, ((xx // 2 + yy // 3) + i * 41) % 256),
            axis=2,
        ).astype(np.uint8)
        for i in range(4)
    ]
    model, _ = birefnet_model(_session(str(_model("portrait")), "cpu"), size)
    prepared = [model.pre(frame) for frame in frames]
    serial = np.stack([model.post(model.run(frame)) for frame in prepared])
    assert model.batch is not None
    batched = np.stack([model.post(out) for out in model.batch(prepared)])
    repeated = np.stack([model.post(out) for out in model.batch(prepared)])
    assert batched.tobytes() == repeated.tobytes()
    drift = np.abs(serial - batched) * np.float32(255)
    max_drift, mean_drift = float(drift.max()), float(drift.mean())
    assert max_drift <= 1.0, f"maximum drift was {max_drift:.6f} 8-bit code values"
    assert mean_drift <= 0.05, f"mean drift was {mean_drift:.6f} 8-bit code values"


def test_remote_birefnet_batch_size_is_not_in_fingerprint_but_is_in_run_record(ctx_factory):
    """The inference batch is a performance setting (review 12-10): batch widths may move alpha by at most about one
    8-bit code (test_real_birefnet_portrait_batch_four...), and the cache treats them as one result."""
    from rushes.engines import BoundEngine
    from rushes.engines import remote as rm
    from rushes.engines.matte_birefnet import birefnet

    class BatchClient(rm.Client):
        def __init__(self, batch):
            super().__init__(rm.RemoteConfig("http://worker.invalid"))
            self.batch = batch

        def health(self, max_age=float("inf"), *, wait_s=0):
            return {
                "engines": {
                    birefnet.manifest.id: {
                        "version": birefnet.manifest.version,
                        "backends": ["cuda"],
                        "cache_material": {"cuda": {"inference_batch": self.batch}},
                    }
                }
            }

    four = BoundEngine(rm.RemoteEngine(birefnet, BatchClient(4)), ("remote:cuda",))
    eight = BoundEngine(rm.RemoteEngine(birefnet, BatchClient(8)), ("remote:cuda",))
    assert four.fingerprint() == eight.fingerprint()
    ctx = ctx_factory()
    ctx.stage = "matte"
    four.note_engine(ctx, "remote:cuda")
    assert ctx.state["stages"]["matte"]["engines"][0]["cache_material"] == {"inference_batch": 4}


@ffmpeg_only
def test_remote_birefnet_effective_batch_is_recorded_but_keeps_the_range_fingerprint(ctx_factory, tmp_path):
    from rushes.engines import BoundEngine
    from rushes.engines import remote as rm
    from rushes.engines.matte import MATTE_FRAME_BUDGET, MatteReq
    from rushes.engines.matte_birefnet import birefnet
    from rushes.engines.ports import engine_cache_material

    class BatchClient(rm.Client):
        def __init__(self, budget):
            super().__init__(rm.RemoteConfig("http://worker.invalid"))
            self.budget = budget

        def health(self, max_age=float("inf"), *, wait_s=0):
            return {
                "engines": {
                    birefnet.manifest.id: {
                        "version": birefnet.manifest.version,
                        "backends": ["cuda"],
                        "cache_material": {"cuda": {"inference_batch_limit": 8, "frame_budget": self.budget}},
                    }
                }
            }

    clip = _ramp_clip(tmp_path / "take.mp4")
    req = MatteReq(clip, 0, 6, FPS)
    ctx = ctx_factory(**{"matte.params.model": "hr-matting"})
    ctx.stage = "matte"
    small = BoundEngine(rm.RemoteEngine(birefnet, BatchClient(64 * 2**20)), ("remote:cuda",))
    normal = BoundEngine(rm.RemoteEngine(birefnet, BatchClient(MATTE_FRAME_BUDGET)), ("remote:cuda",))
    small_material = engine_cache_material(small.engine, "remote:cuda", params=small.params(ctx), req=req)
    normal_material = engine_cache_material(normal.engine, "remote:cuda", params=normal.params(ctx), req=req)
    assert small_material["inference_batch"] == 1 and normal_material["inference_batch"] == 4
    assert small_material["stride"] == normal_material["stride"] == 1
    assert small_material["precision"] in ("fp16", "fp32") and normal_material["precision"] == small_material["precision"]
    assert small.fingerprint(ctx=ctx, req=req) == normal.fingerprint(ctx=ctx, req=req)  # batch 1 and 4: one key
    normal.note_engine(ctx, "remote:cuda", req)
    recorded = ctx.state["stages"]["matte"]["engines"][0]["cache_material"]
    assert recorded["inference_batch"] == 4 and recorded["stride"] == 1 and recorded["precision"] in ("fp16", "fp32")


def test_worker_plan_takes_the_smallest_pipeline_when_memory_allows(monkeypatch):
    from rushes import hardware
    from rushes.engines import matte as mt

    monkeypatch.setenv("RUSHES_MATTE_BUDGET_MB", "64")
    b = mt._low_bytes(2048, 2048 * 4096)
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 16 * 2**30)
    assert mt._low_plan(b, 8) == (1, 1, 1, 1)
    monkeypatch.setattr(hardware, "mem_headroom_bytes", lambda: 2**28)
    with pytest.raises(EngineError) as e:
        mt._low_plan(b, 8)
    assert e.value.kind == "bad_input"


def test_worker_alpha_geometry_has_a_pixel_limit(tmp_path):
    """Protocol 2: the low-resolution alpha a client may ask for is capped in pixels (`MAX_LO_PIXELS`), so one frame
    of it is at most 16 MiB as uint16; an hr-matting request of 2048 x 16384 is refused."""
    from rushes.engines import matte as mt

    req = mt.MatteLowReq(proxy=tmp_path / "none.mkv", width=2048, height=16384, fps=30.0)
    with pytest.raises(EngineError) as e:
        mt._check_low(req, None)
    assert e.value.kind == "bad_input" and "pixels" in e.value.message
    assert mt.MAX_LO_PIXELS * 2 <= 16 * 2**20


@ffmpeg_only
def test_worker_half_memory_at_the_largest_accepted_geometry(tmp_path, monkeypatch):
    """At the largest geometry a worker accepts (hr-matting's 2048 x 2048 input, a 2048 x 4096 alpha) its queues are
    sized in bytes: the traced peak stays within the byte budget plus one frame's working set."""
    from rushes.engines import matte as mt

    monkeypatch.setenv("RUSHES_MATTE_THREADS", "8")
    monkeypatch.delenv("RUSHES_MATTE_BUDGET_MB", raising=False)
    S, lo = 2048, (2048, 4096)
    assert lo[0] * lo[1] <= mt.MAX_LO_PIXELS
    proxy = tmp_path / "p.mkv"
    mt.write_rgb(proxy, [np.full((S, S, 3), i * 20, np.uint8) for i in range(10)], 30.0)
    frames, peak = in_own_process(_worker_peak, proxy, S, lo)
    assert frames == 10
    assert peak <= mt.matte_budget() + mt._low_bytes(S, lo[0] * lo[1]).frame, peak / 2**20


def _worker_peak(proxy, size, lo):
    from rushes.engines import EngineCtx
    from rushes.engines import matte as mt

    model = mt.Model(
        run=lambda x: x[0].mean(axis=0),
        pre=lambda x: np.ascontiguousarray(x.transpose(2, 0, 1)[None], np.float32) / np.float32(255),
    )
    ctx = EngineCtx("cpu", proxy.parent, {}, lambda s: None)
    res, peak = with_peak(mt.run_matte_low, mt.MatteLowReq(proxy, lo[0], lo[1], 30.0), ctx, model, in_size=(size, size))
    return res.frames, peak


def test_scope_counts_camera_bokeh_full_frame_bodies(monkeypatch):
    from types import SimpleNamespace

    from rushes.stages import bokeh as B
    from rushes.stages import matte as M

    values = {"stages.skip": [], "bokeh.enabled": True, "camoverlay.enabled": False}
    ctx = SimpleNamespace(p=lambda k, d=None: values.get(k, d))
    placed = [(SimpleNamespace(f0=0, f1=30), None, 0.0), (SimpleNamespace(f0=30, f1=60), None, 0.0)]
    monkeypatch.setattr(B, "output_ranges", lambda ctx: [(35, 50)])

    ranges = M._scope_ranges(ctx, "cam", placed, 30.0, None)

    assert [(r["piece"], r["f0"], r["f1"], r["consumers"]) for r in ranges] == [(1, 30, 60, ["bokeh"])]


def test_precision_stays_in_the_remote_fingerprint_while_batch_does_not(ctx_factory):
    from rushes.engines import BoundEngine
    from rushes.engines import remote as rm
    from rushes.engines.matte_birefnet import birefnet

    class Client(rm.Client):
        def __init__(self, material):
            super().__init__(rm.RemoteConfig("http://worker.invalid"))
            self.material = material

        def health(self, max_age=float("inf"), *, wait_s=0):
            m = birefnet.manifest
            return {"engines": {m.id: {"version": m.version, "backends": ["cuda"], "cache_material": {"cuda": self.material}}}}

    def fp(material):
        return BoundEngine(rm.RemoteEngine(birefnet, Client(material)), ("remote:cuda",)).fingerprint()

    assert fp({"precision": "fp16", "inference_batch_limit": 1}) == fp({"precision": "fp16", "inference_batch_limit": 4})
    assert fp({"precision": "fp16", "inference_batch": 1}) == fp({"precision": "fp16", "inference_batch": 4})
    assert fp({"precision": "fp16", "frame_budget": 1}) == fp({"precision": "fp16", "frame_budget": 2})
    assert fp({"precision": "fp16"}) != fp({"precision": "fp32"})


def test_the_stage_engine_record_keeps_the_worker_batches_used(ctx_factory):
    from rushes.engines import BoundEngine

    class Eng:
        class manifest:  # noqa: N801
            family, id, version, licence, isolation, terms = "matte", "matte/diag", "1", "MIT", "inproc", None

        def __init__(self):
            self.used = {4}

        def run_diagnostics(self):
            return {"worker_inference_batches": sorted(self.used, reverse=True)}

    eng = Eng()
    b = BoundEngine.__new__(BoundEngine)
    b.engine, b.manifest = eng, Eng.manifest
    ctx = ctx_factory()
    ctx.stage = "matte"
    b.note_engine(ctx, "remote:cuda")
    eng.used |= {2, 1}
    b.note_engine(ctx, "remote:cuda")
    (entry,) = ctx.state["stages"]["matte"]["engines"]
    assert entry["worker_inference_batches"] == [4, 2, 1]


def test_auto_stride_without_opencv_runs_every_frame(monkeypatch):
    """The in-between frames of a stride need OpenCV DIS (the matte extra): without it auto is stride 1, never a failed
    stage; an explicit stride is kept (and fails loudly at reconstruction)."""
    import importlib.util

    from rushes.stages.matte import resolve_stride

    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: None if name == "cv2" else real(name, *a))
    assert resolve_stride("auto", None, 0.0, 10.0) == 1
    assert resolve_stride(2, None, 0.0, 10.0) == 2


def test_flow_reconstruct_disagreement_is_a_share_of_the_subject_not_the_frame():
    """A hand that appears between two keyframes covers a small share of the frame but a large share of the subject:
    the blend of the two warped keys would draw it at half opacity (a ghost hand the bokeh composite cuts out of the
    sharp source), so the frame must be inferred. Disagreement counts against the subject's area (either key's
    alpha >= 0.5), not the whole frame."""
    pytest.importorskip("cv2")
    from rushes.engines import matte as mt

    h, w = 90, 160
    left = np.zeros((h, w), np.float32)
    left[20:, 40:100] = 1.0  # the body: 70 x 60 px, 29 % of the frame
    right = left.copy()
    right[30:54, 110:134] = 1.0  # a hand: 24 x 24 px, 4 % of the frame
    luma_ = np.full((h, w), 0.5, np.float32)
    q = lambda x: mt._quant_lo(x)  # noqa: E731
    alpha, disagreement = mt._flow_reconstruct(q(left), q(right), luma_, luma_, luma_, 0.5)
    assert float(np.count_nonzero(np.abs(left - right) > 0) / left.size) < mt.WARP_DISAGREEMENT_SHARE
    assert disagreement > 1.0  # the score is in units of the refine limit
    same, still = mt._flow_reconstruct(q(left), q(left), luma_, luma_, luma_, 0.5)
    assert still == 0.0


def test_flow_reconstruct_infers_a_frame_where_one_region_disagrees_even_on_a_large_subject():
    """The nasa-60 0007 ghost: a hand present in only one of two keyframes was a few % of a large subject, under the
    10 %-of-subject guard, and the 50/50 blend drew it at alpha 0.5 with the keyframe's sharp outline (the bokeh
    composite then cut a hand-shaped window out of the motion-blurred source). Any one coherent region of
    disagreement bigger than `WARP_BLOB_SHARE` of the frame now forces inference too; a thin moving edge does not."""
    pytest.importorskip("cv2")
    from rushes.engines import matte as mt

    h, w = 144, 256
    left = np.zeros((h, w), np.float32)
    left[10:, 30:200] = 1.0  # a large subject: 73 % of the frame
    right = left.copy()
    right[30:52, 210:232] = 1.0  # a hand: 22 x 22 px, 1.3 % of the frame, 1.8 % of the subject
    luma_ = np.full((h, w), 0.5, np.float32)
    q = lambda x: mt._quant_lo(x)  # noqa: E731
    _, score = mt._flow_reconstruct(q(left), q(right), luma_, luma_, luma_, 0.5)
    assert score > 1.0
    edge = left.copy()
    edge[10:, 200:202] = 1.0  # the body's edge moved 2 px: thin disagreement only
    _, thin = mt._flow_reconstruct(q(left), q(edge), luma_, luma_, luma_, 0.5)
    assert thin <= 1.0


@ffmpeg_only
def test_static_foreground_clamp_never_lowers_a_solid_subject(tmp_path):
    """A hole in the recurring set inside a solid subject (a moving mouth or eye) is smeared soft by the mask's feather;
    the clamp must not print that soft value over the subject as a constant dip in every frame (#88)."""
    from rushes.stages.matte import _stabilize_foreground, static_foreground_mask

    frames = []
    for _ in range(10):
        alpha = np.zeros((180, 320), np.float32)
        alpha[20:175, 90:230] = 1.0
        frames.append(alpha)
    samples = [f.copy() for f in frames]
    for i, s in enumerate(samples):
        s[80:95, 140:170] = 0.0 if i % 2 else 0.05  # not recurring at 0.08: a hole in the candidate set
    mask = static_foreground_mask(samples)
    assert not np.any(mask >= 0.5)
    src, dst = tmp_path / "raw.mkv", tmp_path / "stable.mkv"
    write_alpha(src, frames, (320, 180), FPS)
    assert _stabilize_foreground(src, dst, mask, (320, 180), FPS, [True] * 10, [True] * 10) is None
    assert not dst.exists()


@ffmpeg_only
def test_matte_rerun_from_the_range_cache_leaves_no_temporary_files(ctx_factory, tmp_path, fake_matte):
    """#205: a forced re-run links each piece from the range cache onto the file that is already that entry; rename(2)
    is a no-op between two links to one file, which used to leave ``.0000.mkv.<pid>.tmp`` behind on every run."""
    fake_matte()
    main = _ramp_clip(tmp_path / "take.mp4")
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.2, 0.8), (1.0, 1.9)])
    st = load_stages()["matte"]
    assert run_stage(ctx, st)
    assert run_stage(ctx, st, force=True)
    state = json.loads((ctx.outdir / "state.json").read_text())["stages"]["matte"]
    assert state["range_cache"]["hits"] == 2
    assert sorted(p.name for p in ctx.w("matte").iterdir() if p.name.startswith(".")) == []
    assert (ctx.w("matte") / "0000.mkv").exists() and (ctx.w("matte") / "0001.mkv").exists()


def test_link_leaves_no_temporary_file_on_a_same_file_hit_or_a_failure(tmp_path, monkeypatch):
    from rushes import util

    src = tmp_path / "entry.mkv"
    src.write_bytes(b"alpha")
    dst = tmp_path / "matte" / "0000.mkv"
    util.link_into_place(src, dst)
    util.link_into_place(src, dst)  # dst is already src's inode
    assert dst.read_bytes() == b"alpha" and dst.samefile(src)
    assert [p.name for p in dst.parent.iterdir()] == ["0000.mkv"]

    other = tmp_path / "other.mkv"
    other.write_bytes(b"new")

    def boom(a, b):  # noqa: ANN001, ANN202
        raise OSError("disk full")

    monkeypatch.setattr(util.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        util.link_into_place(other, dst)
    assert [p.name for p in dst.parent.iterdir()] == ["0000.mkv"] and dst.read_bytes() == b"alpha"


def test_stale_temporary_files_of_dead_writers_are_removed(tmp_path):
    import os
    import subprocess
    import sys

    from rushes.util import remove_stale_temps

    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    live = os.getppid()  # a process that is certainly running
    names = [
        f".0000.mkv.{dead.pid}.tmp",
        f".0001.{dead.pid}.repair.mkv",
        f".0002.mkv.{live}.tmp",
        "0000.mkv",
        ".keep",
    ]
    for n in names:
        (tmp_path / n).write_bytes(b"x")
    assert remove_stale_temps(tmp_path) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([f".0002.mkv.{live}.tmp", "0000.mkv", ".keep"])


@ffmpeg_only
@pytest.mark.parametrize("scenario", ["returns", "resume", "cached_later", "fallback", "first", "evicted"])
def test_matte_worker_reconnect_or_resume(ctx_factory, tmp_path, monkeypatch, scenario):
    import io
    import urllib.request

    from rushes.engines import BoundEngine, Engines, Manifest
    from rushes.engines import remote as rm
    from rushes.engines.matte import MatteRes
    from rushes.stages import matte as stage

    main = _ramp_clip(tmp_path / "take.mp4")
    mode = "fallback" if scenario == "fallback" else "wait"
    ctx, _ = _ctx(
        ctx_factory,
        main,
        2,
        [(0, 0.2), (0.3, 0.5), (0.6, 0.8)],
        **{"hardware.remote_busy": mode, "cache.range_max_gb": 0 if scenario == "evicted" else 20},
    )
    monkeypatch.setattr(stage, "PIPELINE_AHEAD", 0)
    waits, finished, warnings, cpu = [], [], [], []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg: warnings.append((kind, msg)))
    lost_at = 0 if scenario in ("first", "cached_later") else 9
    returns = scenario == "returns"
    client = rm.Client(rm.RemoteConfig("fake:", trusted=True), clock=lambda: sum(waits))
    monkeypatch.setattr(client, "health_or_known", lambda: {})
    alpha = tmp_path / "result.mkv"
    write_alpha(alpha, [np.ones((90, 160), np.float32)] * 6, (160, 90), FPS)
    result = MatteRes(alpha, 6)

    class Fake:
        manifest = Manifest("matte/test", "matte", "1", "MIT", "inproc", ("cuda", "cpu"), {}, unit="range")

        def run(self, req, ctx):
            cpu.append(req.f0)
            return result

    def worker(request, timeout):
        if request.selector == "/v1/run":
            msg = json.loads(request.data)
            start = msg["req"]["fields"]["f0"]
            if start == lost_at and not (returns and sum(waits) >= 60):
                raise ConnectionRefusedError
            finished.append(start)
            reply = {"ok": True, "job": msg["job"], "res": rm.encode_value(result, {}, files_root=tmp_path)}
            return io.BytesIO(json.dumps(reply).encode())
        if request.selector.endswith("/files/result.mkv"):
            return io.BytesIO(alpha.read_bytes())
        return io.BytesIO(b"{}")  # input already present, ping or cleanup

    monkeypatch.setattr(urllib.request, "build_opener", lambda *h: SimpleNamespace(open=worker))  # `Client` opens no redirect

    def select(*args, **kwargs):
        if kwargs.get("remote") == "off":
            return BoundEngine(Fake(), ("cpu",))
        engine = rm.RemoteEngine(Fake(), client)
        monkeypatch.setattr(engine._cancelled, "wait", waits.append)
        return BoundEngine(engine, ("remote:cuda", "cpu"))

    monkeypatch.setattr(Engines, "select", select)
    if scenario == "cached_later":
        select().run(MatteReq(main, 18, 24, FPS), ctx)
    if scenario in ("resume", "cached_later"):
        with pytest.raises(EngineError) as caught:
            stage.matte(ctx)
        error = caught.value
        assert error.kind == "unavailable" and not error.fallback
        assert "saved" in error.message and "Start the worker" in error.fix and "run again" in error.fix
        assert sum(waits) == 180 and finished == ([0] if scenario == "resume" else [18])
        returns = True
    stage.matte(ctx)
    assert waits[:3] == [1, 2, 4]
    if scenario in ("first", "fallback", "evicted"):
        assert sum(waits) == 180 and cpu == [0, 9, 18]
        assert any(kind == "warning" and "0.17" in msg and "min" in msg for kind, msg in warnings)
    else:
        assert not cpu and sorted(finished) == [0, 9, 18]


@ffmpeg_only
def test_two_pieces_at_the_worker_results_in_order_and_its_duty_cycle(ctx_factory, tmp_path, monkeypatch):
    """#315: the next piece travels while one is on the GPU, never a third, and the record says how busy the GPU was."""
    import threading
    import time

    from rushes.engines import BoundEngine, Engines, Manifest
    from rushes.engines import remote as rm
    from rushes.engines.matte import MatteRes
    from rushes.stages import matte as stage

    main = _ramp_clip(tmp_path / "take.mp4")
    spans = [(i * 0.3, i * 0.3 + 0.2) for i in range(6)]
    ctx, _ = _ctx(ctx_factory, main, 2, spans, **{"cache.range_max_gb": 0})
    lock, gpu = threading.Lock(), threading.Lock()
    live, peak, done, inside = 0, 0, [], []
    overtaken = threading.Event()

    class Fake:
        manifest = Manifest("matte/test", "matte", "1", "MIT", "inproc", ("cuda", "cpu"), {}, unit="range")

    class FakeWorker(rm.RemoteEngine):
        def _transfer(self, client, req, ctx, wait_s, timings, *, recheck):
            nonlocal live, peak
            with lock:
                inside.append(time.monotonic())
                live += 1
                peak = max(peak, live)
            if req.f0 == 0:
                assert overtaken.wait(60)  # the first upload is slow: the second piece overtakes it
            with gpu:
                time.sleep(0.1)
                self._on_diagnostics({"inference_seconds": 0.1})
            alpha = ctx.scratch / "alpha.mkv"
            write_alpha(alpha, [np.full((90, 160), (req.f0 + 10) / 100, np.float32)] * (req.f1 - req.f0), (160, 90), FPS)
            with lock:
                live -= 1
                done.append(req.f0)
                inside.append(time.monotonic())
            overtaken.set()
            return MatteRes(alpha, req.f1 - req.f0)

    client = rm.Client(rm.RemoteConfig("fake:", trusted=True))
    monkeypatch.setattr(client, "health_or_known", lambda: {})
    monkeypatch.setattr(client, "ping", lambda: None)
    engine = BoundEngine(FakeWorker(Fake(), client), ("remote:cuda",))
    monkeypatch.setattr(Engines, "select", lambda *a, **k: engine)
    t0 = time.monotonic()
    stage.matte(ctx)
    whole = time.monotonic() - t0
    assert peak == rm.IN_FLIGHT == 2 and done[0] != 0 and sorted(done) == [0, 9, 18, 27, 36, 45]
    pieces = sorted(ctx.w("matte").glob("0*.mkv"))
    got = [float(next(iter(read_alpha(p))).mean()) for p in pieces]
    assert got == pytest.approx([(f0 + 10) / 100 for f0 in sorted(done)], abs=0.01)
    entry = ctx.state["stages"]["matte"]["engines"][0]
    # Six jobs of 0.1 s over first upload .. last download: longer than the time inside the transfers, shorter than the
    # stage. Measured here, so a slow machine moves both bounds with it.
    assert 0.6 / whole - 0.001 <= entry["worker_gpu_busy"] <= 0.6 / (max(inside) - min(inside)) + 0.001


def test_matte_keep_alive_stops_on_cancel(monkeypatch):
    import io
    import threading
    import time

    from rushes.engines import remote as rm

    client = rm.Client(rm.RemoteConfig("", heartbeat_s=0.1))
    engine = rm.RemoteEngine(fake_engine(), client)
    pinged = threading.Event()
    calls = []

    def request(method, path, **kwargs):
        calls.append((method, path))
        pinged.set()
        return io.BytesIO(b"{}")

    monkeypatch.setattr(client, "_req", request)
    with engine.keep_alive():
        assert pinged.wait(2)
        engine.cancel_all()
        count = len(calls)
        time.sleep(0.25)
        assert calls == [("GET", "/v1/ping")] * count


@ffmpeg_only
@pytest.mark.skipif(not Path("/proc/self/statm").exists(), reason="needs Linux resident memory counters")
def test_matte_memory_growth_across_small_pieces(ctx_factory, tmp_path):
    """Retaining all 20 pieces' dropout grids would grow RSS by ~190 MiB after piece two."""
    main = _ramp_clip(tmp_path / "take.mp4", seconds=10)
    ctx, _ = _ctx(ctx_factory, main, 10, [(i / 2, i / 2 + 0.4) for i in range(20)])
    alpha = tmp_path / "alpha.mkv"
    write_alpha(alpha, [np.ones((360, 640), np.float32)] * 12, (640, 360), FPS)
    rss = in_own_process(_piece_rss, ctx.take, ctx.outdir, ctx.profile, alpha)
    assert len(rss) == 20
    assert rss[19] - rss[1] < 64 * 2**20, rss


def _piece_rss(take, outdir, profile, alpha):
    import os
    from types import SimpleNamespace

    from rushes.engines import Engines
    from rushes.engines.matte import MatteRes
    from rushes.pipeline import Ctx
    from rushes.stages import matte as stage

    ctx = Ctx(take=take, outdir=outdir, profile=profile)
    rss = []

    def progress(**kwargs):
        rss.append(int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE"))

    bound = SimpleNamespace(
        backend="cpu",
        engine=None,
        manifest=fake_engine().manifest,
        run=lambda req, ctx: MatteRes(alpha, 12),
    )
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(Engines, "select", lambda *args, **kwargs: bound)
        monkeypatch.setattr(ctx.events, "progress", progress)
        stage.matte(ctx)
    return rss


@ffmpeg_only
def test_long_piece_keeps_only_a_window_of_dropout_grids(ctx_factory, tmp_path, fake_matte, monkeypatch):
    import weakref

    from rushes.picture import dropout

    fake_matte(pattern="disc")
    main = tmp_path / "still.mp4"
    _ff("-f", "lavfi", "-i", "color=gray:s=160x90:r=30", "-t", "5", main)
    ctx, _ = _ctx(ctx_factory, main, 5.0, [(0.0, 5.0)])
    sample = dropout.sample_alpha
    live = weakref.WeakValueDictionary()
    peaks = []

    def tracked(alpha, shape):
        grid = sample(alpha, shape)  # what the stage keeps, whether or not the alpha had to be made smaller
        assert grid.base is None and not np.shares_memory(grid, alpha)  # or it would hold the whole frame
        live[id(grid)] = grid
        peaks.append(len(live))
        return grid

    monkeypatch.setattr(dropout, "sample_alpha", tracked)
    assert run_stage(ctx, load_stages()["matte"])
    assert len(peaks) >= 150
    assert max(peaks) <= 3 * dropout.HISTORY + 2


@pytest.mark.parametrize(
    ("says", "kind"),
    [
        ("[vost#0:0/rawvideo] Error encoding a frame: Cannot allocate memory", "oom"),
        ("Task finished with error code: -12 (Cannot allocate memory)", "oom"),
        ("0010.mkv: Invalid data found when processing input", "failed"),
    ],
)
def test_ffmpeg_out_of_memory_is_said_as_such(tmp_path, says, kind):
    """A worker whose memory ran out hands the piece on (`oom`); it used to end the stage as a broken engine."""
    from rushes.engines.matte import _frames_from

    fake = tmp_path / "decode.py"
    fake.write_text(f"import sys; sys.stdout.buffer.write(b'x' * 4); sys.stderr.write({says!r}); sys.exit(1)")
    with pytest.raises(EngineError) as e:
        list(_frames_from([sys.executable, str(fake)], 4, "ffmpeg could not read piece.mkv"))
    assert e.value.kind == kind and says[-20:] in e.value.message


def _subject(h: int = 288, w: int = 512) -> np.ndarray:
    a = np.zeros((h, w), np.float32)
    a[40:, 100:400] = 1.0
    return a


def test_flow_reconstruct_infers_a_frame_whose_blend_has_a_small_see_through_pocket():
    """#301: the keys nearly agree, so neither older guard fires, but the blend is half see-through inside a hand."""
    from rushes.engines import matte as mt

    pytest.importorskip("cv2")
    luma_ = np.zeros((288, 512), np.float32)
    left, right = _subject(), _subject()
    left[150:156, 200:208] = 0.5  # 48 px: 0.06 % of the subject
    q = mt._quant_lo
    blend, score = mt._flow_reconstruct(q(left), q(right), luma_, luma_, luma_, 0.5)
    assert blend[153, 204] < 0.9 * 65535 and score > 1.0
    _, clean = mt._flow_reconstruct(q(right), q(right), luma_, luma_, luma_, 0.5)
    assert clean == 0.0


def test_the_room_seen_through_a_bent_arm_is_not_a_pocket():
    from rushes.engines import matte as mt

    a = _subject()
    yy, xx = np.mgrid[:288, :512]
    a[(yy - 160) ** 2 + (xx - 250) ** 2 < 30**2] = 0.0
    from scipy.ndimage import gaussian_filter

    assert mt._pocket_share(gaussian_filter(a, 1.5)) == 0.0
    a[100:104, 300:308] = 0.5
    assert mt._pocket_share(a) > 0.0


@ffmpeg_only
@pytest.mark.parametrize(
    ("stride", "end", "keep"), [(1, 10, True), (2, 10, True), (3, 10, True), (3, 16, True), (2, 10, False), (3, 16, False)]
)
def test_remote_two_decodes_match_reference(tmp_path, monkeypatch, stride, end, keep):
    """Bit for bit the local result, with two decodes; or with four when the piece is too long to keep its frames."""
    from scipy import ndimage as ndi

    from rushes.engines import matte as mt
    from rushes.engines.ports import EngineCtx
    from rushes.picture import alpha, strands

    pytest.importorskip("cv2")
    # The last case requests more than the clip and its two tail clones.
    req = MatteReq(_ramp_clip(tmp_path / "clip.mp4", seconds=1 / 3), 1, end, FPS, stride=stride)
    ctx = EngineCtx("cpu", tmp_path, {"temporal": 0.6}, lambda *_: None, threads=4)
    yy, xx = np.indices((37, 64))

    def model(x):
        return np.clip((16 + x[0, 0, 0] / 5 - np.hypot(xx - 32, yy - 18)) / 5, 0, 1).astype(np.float32)

    def flow(left, right, g0, g, g1, fraction, dis):
        return left, 2 if g.mean() < 0.04 else 0

    def original_guided(a, g, r, eps):
        def box(x):
            return ndi.uniform_filter(x, size=2 * r + 1, mode="nearest")

        mi, mp = box(g), box(a)
        coef = (box(g * a) - mi * mp) / (box(g * g) - mi * mi + np.float32(eps))
        return box(coef), box(mp - coef * mi), ndi.minimum_filter(a, 3, mode="nearest"), ndi.maximum_filter(a, 3, mode="nearest")

    monkeypatch.setattr(mt, "_flow_reconstruct", flow)
    with monkeypatch.context() as ref:
        ref.setattr(alpha, "guided_lo", original_guided)
        ref.setattr(mt, "luma_lo", lambda y, shape: alpha._block_mean(alpha._luma_rgb(y), shape))
        ref.setattr(strands, "_cv2", None)
        local = mt.run_matte(req, ctx, model, 64, lambda w, h: (64, 37))
        expected = list(read_alpha(local.alpha, raw=True))

    calls = []
    decode = mt.decode_range

    def counted(*args, **kwargs):
        calls.append(args)
        return decode(*args, **kwargs)

    sends = []

    def send(low, timings):
        path = tmp_path / f"low-{len(sends)}.mkv"
        frames = (mt._quant_lo(mt.resize(model(x), (low.width, low.height))) for x in mt.read_rgb(low.proxy))
        n = write_alpha(path, frames, (low.width, low.height), FPS, raw=True)
        sends.append(n)
        return mt.MatteLowRes(path, n)

    spills = []
    temporary = mt.tempfile.TemporaryFile

    def track_spill(*args, **kwargs):
        f = temporary(*args, **kwargs)
        if kwargs.get("dir") == ctx.scratch:
            spills.append(f)
        return f

    monkeypatch.setattr(mt.tempfile, "TemporaryFile", track_spill)
    monkeypatch.setattr(mt, "decode_range", counted)
    if not keep:
        monkeypatch.setattr(mt, "RETAIN_BYTES", 0)
    # Leave no bytes for retention except on the short decode at the tail.
    with mt.frame_budget(mt.MIN_FRAMES * 160 * 90 * 3 if end == 10 else mt.MATTE_FRAME_BUDGET):
        result = mt.run_matte_remote(req, ctx, send, 64, lambda w, h: (64, 37))
    assert len(spills) == (2 if stride > 1 and end == 10 and keep else 0)
    assert all(f.closed for f in spills)
    assert len(sends) == (1 if stride == 1 else 2)
    assert np.array_equal(expected, list(read_alpha(result.alpha, raw=True)))
    assert len(calls) <= (2 if keep else 4)


def test_a_long_uncut_shot_does_not_fill_the_disk(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes.engines import matte as mt

    monkeypatch.setattr(mt.shutil, "disk_usage", lambda p: SimpleNamespace(free=2**40))
    assert mt._retain_limit(tmp_path) == mt.RETAIN_BYTES < 5 * 60 * 30 * 1024 * 576 * 4  # not five minutes of 4K
    monkeypatch.setattr(mt.shutil, "disk_usage", lambda p: SimpleNamespace(free=2**30))
    assert mt._retain_limit(tmp_path) == 2**27  # a nearly full disk keeps next to nothing


@ffmpeg_only
@pytest.mark.parametrize("fail", [False, True])
def test_remote_checks_overlap_in_order(ctx_factory, tmp_path, monkeypatch, fail):
    import threading
    from types import SimpleNamespace

    from rushes.engines import Engines
    from rushes.engines.matte import MatteRes
    from rushes.stages import matte as stage

    main = _ramp_clip(tmp_path / "take.mp4")
    ctx, _ = _ctx(ctx_factory, main, 2.0, [(0.0, 0.2), (0.3, 0.5), (0.6, 0.8)])
    second = threading.Event()
    cancelled = threading.Event()
    messages = []
    original = stage._alpha_stats_samples

    def scan(path, *args):
        if path.stem == "0000":
            assert second.wait(5)
            if fail:
                raise ValueError("scan failed")
        elif path.stem == "0001":
            second.set()
        return original(path, *args)

    class Bound:
        backend = "remote:cuda"
        engine = SimpleNamespace(client=SimpleNamespace(cancel_all=cancelled.set))
        manifest = SimpleNamespace(id="matte/check-fake", version="1", overlap_s=0.0)

        def run(self, req, run_ctx):
            if fail and req.f0 == 18:
                assert cancelled.wait(5)
                raise EngineError("unavailable", "peer disconnected during cancellation")
            out = tmp_path / f"{req.f0}.mkv"
            n = req.f1 - req.f0
            write_alpha(out, [np.zeros((90, 160), np.float32)] * n, (160, 90), FPS)
            return MatteRes(out, n)

    monkeypatch.setattr(Engines, "select", lambda *a, **kw: Bound())
    monkeypatch.setattr(stage, "_alpha_stats_samples", scan)
    monkeypatch.setattr(stage, "log", messages.append)
    if fail:
        with pytest.raises(ValueError, match="scan failed"):
            stage.matte(ctx)
        assert cancelled.is_set()
        assert not any("stability" in m for m in messages)
    else:
        stage.matte(ctx)
        assert [m.split()[2] for m in messages if "stability" in m] == ["0000", "0001", "0002"]


def test_fractional_luma_only_converts_interpolation_taps(monkeypatch):
    from rushes.engines import matte as mt
    from rushes.picture import alpha

    rgb = np.random.default_rng(1).integers(256, size=(216, 384, 3), dtype=np.uint8)
    shape = (58, 102)
    expected = alpha._block_mean(alpha._luma_rgb(rgb), shape)
    original = alpha._luma_rgb
    pixels = 0

    def counted(x):
        nonlocal pixels
        pixels += x.size // 3
        return original(x)

    monkeypatch.setattr(alpha, "_luma_rgb", counted)
    assert np.array_equal(mt.luma_lo(rgb, shape), expected)
    assert pixels <= 4 * np.prod(shape)


def test_fast_filters_match_scipy(monkeypatch):
    from scipy import ndimage as ndi

    from rushes.picture import alpha, strands

    pytest.importorskip("cv2")
    rng = np.random.default_rng(4)
    a = rng.random((101, 1024), dtype=np.float32)
    a[:, 40:80] *= 0.1
    rgb = rng.random((*a.shape, 3), dtype=np.float32)
    with monkeypatch.context() as ref:
        ref.setattr(alpha, "_cv2", None)
        ref.setattr(strands, "_cv2", None)
        guided = alpha.guided_lo(a, rgb[..., 0], 5, 1e-3)
        dropped = strands._evidence(a, rgb, 960)

    def slow(*args, **kwargs):
        pytest.fail("full scipy morphology")

    for name in ("maximum_filter", "minimum_filter", "distance_transform_edt"):
        monkeypatch.setattr(ndi, name, slow)
    assert np.array_equal(guided, alpha.guided_lo(a, rgb[..., 0], 5, 1e-3))
    assert np.array_equal(dropped, strands._evidence(a, rgb, 960))


def test_scan_samples_before_float_conversion(monkeypatch):
    from rushes.stages import matte as stage

    frames = np.array([[[0, 32767], [32768, 65535]], [[32768, 32767], [32767, 65535]]], np.uint16)

    def raw_alpha(path, raw=False):
        assert raw
        return iter(frames)

    grids = []
    monkeypatch.setattr(stage, "read_alpha", raw_alpha)
    stats, samples = stage._alpha_stats_samples(Path("alpha"), [True] * 2, [True] * 2, {0}, grids)
    assert stats == {"area": 0.5, "stability": 0.5}
    assert np.array_equal(grids, frames.astype(np.float32) / 65535)
    assert np.array_equal(samples[0], grids[0])


@ffmpeg_only
@pytest.mark.parametrize("batched", [False, True])
def test_only_the_last_model_call_of_a_worker_job_gives_the_memory_back(tmp_path, batched):
    from rushes.engines import matte as mt
    from rushes.engines.ports import EngineCtx

    proxy = tmp_path / "proxy.mkv"
    n, _ = mt.write_rgb(proxy, [np.zeros((32, 32, 3), np.uint8)] * 7, 30.0, 1)
    held = []

    def run(x):
        return np.zeros((32, 32), np.float32)

    model = mt.Model(run=run, batch=(lambda xs: [run(x) for x in xs]) if batched else None, hold=held.append)
    req = mt.MatteLowReq(proxy=proxy, width=32, height=18, fps=30.0, batch=3 if batched else 0)
    res = mt.run_matte_low(req, EngineCtx("cpu", tmp_path, {}, lambda s: None), model)
    assert n == res.frames == 7 and len(held) >= 2
    assert held == [True] * (len(held) - 1) + [False]
