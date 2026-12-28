"""The ``skin`` and ``bokeh`` ports: one piece's picture work as an engine, so a remote worker's GPU can run it.

Both stages run their frames in process on this machine (NumPy, or PyTorch on a local GPU). These engines wrap the same
piece functions (`rushes.stages.skin._retouch_piece_torch`, `rushes.stages.bokeh._bokeh_piece`), so a worker of the same
version writes the piece a local GPU of the same kind would. The stages ask `worker_lane` whether a configured worker
goes first; without one, or after it refused, they run the piece here as before and say so in the run. When a bench
measured both the worker and this machine (`speeds`), the pieces are shared: `split` gives each piece to the lane that
would finish it first, counting the measured upload of what the worker does not hold yet (`transfer_rate`), and both
lanes work at once. That split is only the start: a lane that runs out of its own pieces takes one the other has not begun
when it would finish it sooner at the speeds of this run (`Shares`), so neither computer ends idle behind the other.

The rush (or bokeh's base) is uploaded once, the matte per piece; the written piece comes back. ``keep_results`` lets the
worker keep what it made under its sha256, so bokeh's base (skin's output) is not uploaded again.

Invariants:
- A piece made on a worker has the pixels and the record of the same piece made here. Test: tests/test_frames_remote.py::test_skin_pieces_run_on_the_worker_and_match_the_local_ones
- A worker that fails hands the stage to this machine with a warning and a recorded fallback. Test: tests/test_frames_remote.py::test_a_failing_worker_falls_back_here_and_says_so
- Pieces are shared only by measured speed: without both numbers every piece goes to the one chosen lane. Test: tests/test_frames_share.py::test_split_gives_each_piece_to_the_lane_that_finishes_it_first
- Taking a piece publishes its worker future before the queue empties. Test: tests/test_frames_share.py::test_last_worker_piece_has_a_future_before_request_construction
- Cancelling a losing copy affects only its batch. Test: tests/test_frames_share.py::test_cancelling_a_losing_copy_leaves_the_next_skin_batch_usable
- A shared run makes the same pictures, within the stages' tolerance, as one made here. Test: tests/test_frames_share.py::test_skin_pieces_are_shared_with_a_worker_process
"""

from __future__ import annotations

import functools
import importlib
import importlib.util
import json
import math
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import asdict, dataclass, field, is_dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..cache import atomic_write
from ..util import fhash, link_into_place, log, put_in_place, user_cache_dir
from . import lanes
from .ports import PORTS, BoundEngine, EngineCtx, EngineError, Port, device_label, refuse_lists

if TYPE_CHECKING:
    from ..pipeline import Ctx

GPU_BACKENDS = ("cuda", "rocm", "mps")
RACE_AFTER_S = 5.0  # a piece's own speed here counts after this long
RACE_GAIN = 1.3  # the worker starts a piece over when this machine would need this many times as long for the rest
IN_FLIGHT = 2  # pieces at the worker at once: one computes while the other's files travel
SHARE_MIN = 0.05  # both lanes take pieces only when the slower measured at least this share of the faster one's speed
TRANSFER = "transfer"  # stage-speed.json: MB/s of uploads to each worker, beside the families' frames per second


def _fmt_types() -> dict[str, type]:
    """The typed values of a piece's format, by key. They travel as plain fields: a worker decodes no type but the
    engine's own request (#711), and `_wire_fmt` makes them again there."""
    from ..media import Colour  # noqa: PLC0415
    from ..picture.yuv import Layout  # noqa: PLC0415

    return {"colour": Colour, "lay": Layout}


def _plain_fmt(fmt: dict) -> dict:
    out = dict(fmt)
    for key, cls in _fmt_types().items():
        if isinstance(out.get(key), cls) and is_dataclass(out[key]):
            out[key] = asdict(out[key])
    return out


class _PlainFmt:
    def __post_init__(self) -> None:
        object.__setattr__(self, "fmt", _plain_fmt(self.fmt))  # type: ignore[attr-defined]


@dataclass(frozen=True)
class SkinReq(_PlainFmt):
    """``f0``/``f1``: frame indices of ``rush`` conformed to ``fps`` (end exclusive), as in `MatteReq`."""

    rush: Path
    f0: int
    f1: int
    fps: float
    matte: Path | None
    settings: dict
    fmt: dict
    tail_clone: int


@dataclass(frozen=True)
class BokehReq(_PlainFmt):
    """``base`` is the rush or skin's piece and ``b0`` its first frame; ``f0``/``f1`` are the rush frames (grain seeds)."""

    base: Path
    b0: int
    f0: int
    f1: int
    fps: float
    alpha: Path
    settings: dict
    fmt: dict
    static: list
    tail_clone: int
    damaged: list = field(default_factory=list)  # [k0, k1) offsets in the piece: no plate, grain or flicker sample there
    hold: list = field(default_factory=list)  # [k0, k1) offsets in the piece that show a still (``rushes.holds``)


@dataclass(frozen=True)
class PieceRes:
    video: Path
    record: dict
    frames: int


SKIN: Port[SkinReq, PieceRes] = Port("skin", core=False, result=PieceRes)
BOKEH: Port[BokehReq, PieceRes] = Port("bokeh", core=False, result=PieceRes)


def _version(*modules: str) -> str:
    """The code that decides the pixels: the stage and its picture modules. Client and worker must agree on it."""
    specs = [importlib.util.find_spec(m) for m in modules]  # not imported: skin_torch needs PyTorch
    return fhash([s.origin for s in specs if s is not None and s.origin])[:12]


def _torch_kind(device: Any) -> str:
    """The engine backend name of a torch device (ROCm builds of PyTorch call the AMD GPU ``cuda``)."""
    if device.type != "cuda":
        return str(device.type)
    import torch  # noqa: PLC0415

    return "rocm" if getattr(torch.version, "hip", None) else "cuda"


def _wire_fmt(fmt: dict) -> dict:
    out = {**fmt, "size": tuple(int(n) for n in fmt["size"])}  # JSON made the size a list
    names = [*out.values(), *(v for t in out.values() if isinstance(t, dict) for v in t.values())]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]*", v) for v in names if isinstance(v, str)):  # they go into ffmpeg filters
        raise EngineError("bad_input", "not a picture format")
    for key, cls in _fmt_types().items():
        if isinstance(out.get(key), dict):
            out[key] = cls(**out[key])
    return out


class _WorkerCtx:
    """What `_hw_decode` reads of a run's context, on the worker: its own capabilities, no profile."""

    @functools.cached_property
    def caps(self) -> dict:
        from ..hardware import detect  # noqa: PLC0415

        return detect(probe_encoders=False)

    def p(self, _key: str, default: Any = None) -> Any:
        return default


@SKIN.engine(
    "skin/torch",
    licence="Apache-2.0",
    backends=(*GPU_BACKENDS, "cpu"),
    params={},
    mem_gb=3.0,
    version=_version("rushes.stages.skin", "rushes.picture.skin", "rushes.picture.skin_torch"),
)
def skin_piece(req: SkinReq, ctx: EngineCtx) -> PieceRes:
    from ..stages import skin as stage  # noqa: PLC0415

    refuse_lists(req.rush, req.matte)
    fmt, dst, frames = _wire_fmt(req.fmt), ctx.scratch / "piece.mkv", req.f1 - req.f0
    new_landmarker, segmenter, _ = stage.open_models(None)
    models = (new_landmarker, segmenter)
    try:
        if ctx.backend == "cpu":
            rec = stage._retouch_piece(
                req.rush, req.f0, frames, req.fps, dst, models, req.settings, fmt, ctx.threads, req.matte, req.tail_clone
            )
        else:
            device, _ = stage.skin_device("auto")
            if device is None:
                raise EngineError("unavailable", "skin/torch: PyTorch sees no GPU")
            hwdec = stage._hw_decode(_WorkerCtx(), req.rush, fmt, req.fps) if device.type == "cuda" else []
            rec = stage._retouch_piece_torch(
                req.rush, req.f0, frames, req.fps, dst, models, req.settings, fmt, device, ctx.threads, req.matte,
                req.tail_clone, hwdec,
            )  # fmt: skip
    finally:
        if segmenter is not None:
            segmenter.close()
    return PieceRes(video=dst, record=_plain(rec), frames=frames)


@BOKEH.engine(
    "bokeh/torch",
    licence="Apache-2.0",
    backends=(*GPU_BACKENDS, "cpu"),
    params={},
    mem_gb=3.0,
    version=_version("rushes.stages.bokeh", "rushes.picture.bokeh", "rushes.picture.bokeh_torch", "rushes.picture.plate_torch"),
)
def bokeh_piece(req: BokehReq, ctx: EngineCtx) -> PieceRes:
    from ..picture import bokeh_torch  # noqa: PLC0415
    from ..stages import bokeh as stage  # noqa: PLC0415

    device = None
    if ctx.backend != "cpu":
        device = bokeh_torch.torch_device("auto")
        if device is None:
            raise EngineError("unavailable", "bokeh/torch: PyTorch sees no GPU")
    refuse_lists(req.base, req.alpha)
    dst, frames = ctx.scratch / "piece.mkv", req.f1 - req.f0
    info = {"static": req.static, "track": None, "damaged": req.damaged, "s0": req.f0, "t0": 0.0, "threads": ctx.threads}
    info |= {"tail_clone": req.tail_clone, "device": device, "hold": req.hold}
    rec = stage._bokeh_piece(
        req.base, req.b0, frames, req.fps, req.alpha, None, dst, req.settings, _wire_fmt(req.fmt), info
    )  # fmt: skip
    return PieceRes(video=dst, record=_plain(rec), frames=frames)


for _eng in (skin_piece, bokeh_piece):
    _eng.keep_results = True  # the worker keeps the piece as a blob: bokeh's base is skin's output


@skin_piece.prober
def _skin_probe(backend: str) -> bool:
    """A GPU PyTorch sees, plus the two face models: the record names both, so a worker without one is not used."""
    if backend == "cpu":
        return True
    from ..models import model_path  # noqa: PLC0415
    from ..stages import skin as stage  # noqa: PLC0415

    device, _ = stage.skin_device("auto")
    if device is None or _torch_kind(device) != backend or not stage.mediapipe_available():
        return False
    return all(model_path(m) for m in (stage.LANDMARKER_MODEL, stage.SEGMENTER_MODEL))  # raises when one is missing


@bokeh_piece.prober
def _bokeh_probe(backend: str) -> bool:
    if backend == "cpu":
        return True
    from ..picture import bokeh_torch  # noqa: PLC0415

    device = bokeh_torch.torch_device("auto")
    return device is not None and _torch_kind(device) == backend


def _plain(rec: dict) -> dict:
    """The record with NumPy scalars as Python ones: it travels as JSON."""
    return {k: v.item() if hasattr(v, "item") else v for k, v in rec.items()}


# ------------------------------------------------------------------------------------------------- the stages' side
def worker_lane(ctx: Ctx, family: str, *, probe: bool = False) -> BoundEngine | None:
    """The engine bound to a configured worker's GPU when it goes before this machine's devices, else None.

    ``probe`` (stage keys, placement) never waits and records nothing. In a run, a configured worker that is passed over
    leaves its notice and fallback in the stage record (the warning event is sent by the selection itself)."""
    remote_api = importlib.import_module("rushes.engines.remote")
    try:
        if not remote_api.configs_from_env():
            return None
    except (OSError, ValueError):
        return None
    bound = ctx.engines.select(family, probe=probe)
    backend, _ = choose(ctx, bound)
    if share(ctx, bound) is not None:  # this machine may have measured faster: the worker still takes its share
        backend = next(b for b in bound.backends if b.startswith(remote_api.PREFIX))
    if backend.startswith(remote_api.PREFIX):
        bound.backend, bound.backends, bound.local = backend, (backend,), None  # the stage itself runs the local path
        return bound
    if not probe:
        rec = bound.record(ctx)
        for n in bound.notices:
            bound._notice(rec, n)
            if n.get("kind") in ("remote_unused", "remote_busy"):
                fb = {"from": n.get("from"), "to": n.get("to"), "kind": n.get("reason_kind") or n["kind"]}
                rec.setdefault("fallbacks", []).append({**fb, "error": n.get("reason")})
                if n["kind"] == "remote_busy":  # a busy worker's notice went to the progress line only
                    ctx.events.notice("warning", n["message"], stage=ctx.stage)
    return None


SLOW_HERE = {"skin": "Smoothing the skin", "bokeh": "Blurring the background"}


def say_before_start(ctx: Ctx, names: list[str]) -> None:
    """Warn at the start of a run about each of ``names`` that will run on the processor although the graphics filters
    would bring it to a graphics card, here or on a paired computer that is on. Never fails a run."""
    from .. import filters  # noqa: PLC0415
    from ..picture.bokeh_torch import torch_device  # noqa: PLC0415
    from ..stages.skin import skin_device  # noqa: PLC0415

    remote_api = importlib.import_module("rushes.engines.remote")
    accel = str(ctx.p("hardware.accel", "auto") or "auto")
    for name in names:
        try:
            here = torch_device(accel) if name == "bokeh" else skin_device(str(ctx.p("skin.device", "auto") or "auto"), accel)[0]
            if here is not None or accel == "cpu" or (name == "skin" and ctx.p("skin.device", "auto") == "cpu"):
                continue
            engine = PORTS[name].engines()[f"{name}/torch"]
            clients = []
            if (ctx.p("hardware.remote", "auto") or "auto") != "off":
                clients = [remote_api.shared_client(c) for c in remote_api.configs_from_env()]
            if any(remote_api.all_remote_backends(engine, c) for c in clients):
                continue
            rows = [remote_api.left_out(engine, c) for c in clients]
            missing = [r for r in rows if r["code"] == "filters_missing"]
            how = filters.lacking(ctx.caps.get("gpus") or ())
            if how:
                fix = "Open Hardware and choose Add graphics filters" if how == "app" else "python -m pip install 'rushes[gpu]'"
                missing.insert(0, {"why": "This device has the graphics card for it, but not the graphics filters", "fix": fix})
            if missing:
                why = ". ".join(r["why"] for r in missing)
                said = f"{SLOW_HERE[name]} will run on the processor, which can take far longer. {why}."
                ctx.events.emit("notice", name, kind="warning", message=remote_api.printable(said, 600), fix=missing[0]["fix"])
        except Exception as e:  # noqa: BLE001 - a hint before the work, not the work
            log(f"{name}: could not look ahead ({type(e).__name__}: {e})")


def speeds_file() -> Path:
    return user_cache_dir() / "stage-speed.json"


def speeds(family: str) -> dict[str, float]:
    """Frames per second per device measured by ``python -m rushes.stage_bench --save`` (``cpu``, ``gpu``,
    ``remote:<machine>``), or {}. Only a bench writes it, so a run never changes where the next one goes."""
    try:
        found = json.loads(speeds_file().read_text(encoding="utf-8")).get(family)
    except (OSError, ValueError, AttributeError):
        return {}
    items = found.items() if isinstance(found, dict) else ()
    return {str(k): float(v) for k, v in items if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}


def save_speeds(family: str, found: dict[str, float]) -> None:
    f = speeds_file()
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    doc = doc if isinstance(doc, dict) else {}
    doc[family] = {**speeds(family), **{k: round(v, 3) for k, v in found.items()}}
    f.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(f) as tmp:
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def transfer_rate(name: str) -> float | None:
    """Bytes per second this machine measured uploading to the worker ``name`` (`speed_name`), or None."""
    try:
        found = (json.loads(speeds_file().read_text(encoding="utf-8")).get(TRANSFER) or {}).get(name)
    except (OSError, ValueError, AttributeError):
        return None
    ok = isinstance(found, (int, float)) and not isinstance(found, bool) and found > 0
    return float(found) * 1e6 if ok else None


def save_transfer(name: str, bytes_per_s: float) -> None:
    """Keep the upload rate to the worker ``name``: `rushes.stage_bench` times the rush's upload."""
    f = speeds_file()
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    doc = doc if isinstance(doc, dict) else {}
    known = doc.get(TRANSFER) if isinstance(doc.get(TRANSFER), dict) else {}
    doc[TRANSFER] = {**known, name: round(bytes_per_s / 1e6, 3)}
    f.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(f) as tmp:
        tmp.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def speed_name(bound: BoundEngine, backend: str) -> str:
    """The name a device's measured speed is kept under."""
    if backend.startswith("remote:"):
        return device_label(bound.engine, backend)
    return "cpu" if backend == "cpu" else "gpu"


def choose(ctx: Ctx, bound: BoundEngine) -> tuple[str, str]:
    """(backend, why): the faster of the worker and this machine's best device when a bench measured both, else the
    selection's own order (the GPU that ranks higher, CPU last). ``hardware.remote = "on"`` (the user chose the worker)
    is not second-guessed."""
    remote = next((b for b in bound.backends if b.startswith("remote:")), None)
    local = next((b for b in bound.backends if not b.startswith("remote:")), None)
    first = bound.backend
    if remote is None or local is None:
        return first, "the only device that can run it"
    known = speeds(bound.manifest.family)
    there, here = known.get(speed_name(bound, remote)), known.get(speed_name(bound, local))
    if there and here and ctx.p("hardware.remote", "auto") != "on":
        best = remote if there >= here else local
        return best, f"measured {there:g} frames/s on the worker, {here:g} here"
    return first, "a GPU goes before the CPU; no measured speeds (python -m rushes.stage_bench --save)"


def share(ctx: Ctx, bound: BoundEngine) -> tuple[float, float] | None:
    """(worker frames/s, this machine's) when both lanes take pieces: ``hardware.remote = "auto"``, a bench measured
    both (`speeds`), and the slower is not negligible (`SHARE_MIN`). ``bound``: a selection with all its backends."""
    remote = next((b for b in bound.backends if b.startswith("remote:")), None)
    local = next((b for b in bound.backends if not b.startswith("remote:")), None)
    if remote is None or local is None or ctx.p("hardware.remote", "auto") != "auto":
        return None
    known = speeds(bound.manifest.family)
    there, here = known.get(speed_name(bound, remote)), known.get(speed_name(bound, local))
    if not there or not here or min(there, here) < SHARE_MIN * max(there, here):
        return None
    return there + _others(bound, there), here


def _others(bound: BoundEngine, first: float) -> float:
    """Frames per second the other workers of the pool add, as far as they were measured. Which device goes first never
    depends on it: only how the pieces are split at the start."""
    members = list(getattr(bound.engine, "members", ()))[1:]
    if not members:
        return 0.0
    remote_api = importlib.import_module("rushes.engines.remote")
    learned = [lanes.known(remote_api.computer_id(c), bound.manifest.id) for c in members]
    return sum(min(first, 1.0 / s) for s in learned if s)


def shared(ctx: Ctx, family: str) -> tuple[float, float] | None:
    """`share` of ``family``'s selection now (never waits): the stages, their placement and the run plan ask it."""
    return share(ctx, ctx.engines.select(family, probe=True))


def split(pieces: list[tuple[int, dict[str, int]]], there: float, here: float, rate: float | None = None) -> list[bool]:
    """For each piece ``(frames, {input: bytes the worker does not hold})``, True when the worker makes it.

    Longest piece first, each goes to the lane that would finish it soonest: ``frames / speed`` after the work already
    given to that lane, plus on the worker the upload of the inputs not sent before at ``rate`` bytes/s (an input that
    pieces share, the rush, is sent once). Without a rate transfers are not counted: the bench's worker speed already
    holds each piece's own uploads and download. A tie goes to the worker. The same numbers give the same split."""
    out = [False] * len(pieces)
    busy_there = busy_here = 0.0
    sent: set[str] = set()
    for i in sorted(range(len(pieces)), key=lambda i: (-pieces[i][0], i)):
        frames, inputs = pieces[i]
        new = {k: v for k, v in inputs.items() if k not in sent}
        up = sum(new.values()) / rate if rate else 0.0
        if busy_there + up + frames / there <= busy_here + frames / here:
            busy_there += up + frames / there
            sent |= new.keys()
            out[i] = True
        else:
            busy_here += frames / here
    return out


def unsent(bound: BoundEngine, files: list[Path]) -> dict[str, int]:
    """``{file: bytes}`` of the ``files`` the worker behind ``bound`` does not hold (asked by sha256, as it keeps them)."""
    remote_api = importlib.import_module("rushes.engines.remote")
    client = getattr(bound.engine, "client", None)
    out: dict[str, int] = {}
    for f in dict.fromkeys(files):
        try:
            held = client is not None and client.has_blob(remote_api.sha256_file(f))
        except (OSError, EngineError):
            held = False
        if not held:
            out[str(f)] = f.stat().st_size
    return out


def share_pieces(ctx: Ctx, bound: BoundEngine, pieces: list[tuple[int, list[Path]]], measured: tuple[float, float]) -> list[bool]:
    """`split` of a stage's pieces ``(frames, input files)`` between ``bound``'s worker and this machine, said in the log
    and in the stage record (``shared``)."""
    there, here = measured
    rate = transfer_rate(speed_name(bound, bound.backend))
    held = unsent(bound, [f for _, fs in pieces for f in fs]) if rate else {}
    out = split([(n, {str(f): held[str(f)] for f in fs if str(f) in held}) for n, fs in pieces], there, here, rate)
    up = f", uploads at {rate / 1e6:g} MB/s" if rate else ", uploads not measured"
    why = f"measured {there:g} frames/s on the worker, {here:g} here{up}"
    n_there, f_there = sum(out), sum(n for (n, _), w in zip(pieces, out, strict=True) if w)
    f_here = sum(n for n, _ in pieces) - f_there
    bound.record(ctx)["shared"] = {"worker": n_there, "here": len(out) - n_there, "why": why}
    log(
        f"{ctx.stage}: {n_there} piece(s) ({f_there} frames) on the remote worker and {len(out) - n_there} "
        f"({f_here} frames) here at once ({why})"
    )
    return out


def plan(ctx: Ctx, family: str) -> dict:
    """Where ``family``'s frames will run and why: its entry in the run plan (`rushes.pipeline.preflight_plan`)."""
    stage = importlib.import_module(f"rushes.stages.{family}")
    eid = f"{family}/torch"
    out = {"family": family, "engine": eid, "model": "none", "params": {}, "available": True, "waited_s": 0.0, "attempts": 0}
    lane = stage._worker_lane(ctx, probe=True)
    both = shared(ctx, family) if lane is not None else None
    if lane is not None and both is None:
        why = choose(ctx, ctx.engines.select(family, probe=True))[1]
        row = {"backend": lane.backend, "lane": device_label(lane.engine, lane.backend), "decision": "remote", "why": why}
    elif lane is not None and both is not None:  # the stage holds this machine's lane; the worker takes its share too
        backend = _local_backend(stage, ctx)
        why = f"pieces shared by measured speed: {both[0]:g} frames/s on the worker, {both[1]:g} here"
        row = {"backend": backend, "lane": device_label(None, backend), "decision": "shared", "why": why}
        row |= {"remote_backend": lane.backend, "remote_lane": device_label(lane.engine, lane.backend)}
    else:
        backend = _local_backend(stage, ctx)
        why = "no GPU here that can run it" if backend == "cpu" else "this machine's GPU"
        row = {"backend": backend, "lane": device_label(None, backend), "decision": "local", "why": why}
        known = speeds(family)
        if known:
            row["why"] += "; measured " + ", ".join(f"{v:g} frames/s on {k}" for k, v in sorted(known.items()))
        unused = _worker_unused(ctx, family)
        if unused:
            row |= {"decision": f"local_remote_{unused[0]}", "remote_reason": unused[1]}
    return {**out, **row, "candidates": [{"engine": eid, "available": True, **row}]}


def _local_backend(stage: Any, ctx: Ctx) -> str:
    """The engine backend name of the device the stage's own frames would use here."""
    planned = stage._planned_device(ctx)
    device = planned[0] if isinstance(planned, tuple) else planned
    return _torch_kind(device) if device is not None and device.type != "cpu" else "cpu"


def _worker_unused(ctx: Ctx, family: str) -> tuple[str, str] | None:
    """(kind, reason) when a configured worker could have run ``family`` but does not offer it; None otherwise."""
    remote_api = importlib.import_module("rushes.engines.remote")
    engine = PORTS[family].engines()[f"{family}/torch"]
    remote, families = str(ctx.p("hardware.remote", "auto") or "auto"), ctx.p("hardware.remote_families") or None
    try:
        gate = remote_api._gate(engine, ctx.p("hardware.accel", "auto"), os.environ, remote, families)
    except OSError:  # an unreadable token file
        return None
    if gate is None or remote_api.all_remote_backends(engine, client := remote_api.shared_client(gate[0][0])):
        return None
    return remote_api.why_not_offered(engine, client)


def torch_name(bound: BoundEngine) -> str:
    """``torch:cuda`` or ``torch:mps``: the local name of the worker's device class, so a piece made there and one
    made on a local GPU of the same kind share their keys."""
    kind = bound.backend.split(":", 1)[1]
    return "torch:mps" if kind == "mps" else "torch:cuda"


def run_piece(bound: BoundEngine, req: Any, ctx: Ctx, dst: Path) -> dict:
    """Run ``req`` on the worker and put the piece at ``dst``; returns its record. Raises EngineError."""
    res, _, scratch = bound.attempt(req, ctx)
    try:
        link_into_place(Path(res.video), dst)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    return dict(res.record)


def may_fall_back(ctx: Ctx, e: BaseException) -> bool:
    """Whether the piece may run here after the worker failed with ``e``: not after a cancel or a ``fail`` policy.
    ``bad_input`` counts too (a file larger than the worker's store): input that is really bad fails here again."""
    return isinstance(e, EngineError) and e.fallback and e.kind in ("unavailable", "oom", "bad_input") and not _cancelled(ctx)


def _cancelled(ctx: Ctx) -> bool:
    return bool(ctx._shared.get("cancelled"))


def fell_back(ctx: Ctx, bound: BoundEngine, e: EngineError, to: str, pieces: int, *, relane: bool = True) -> None:
    """Say that the worker's remaining ``pieces`` run on ``to`` here: a warning event, a fallback and a notice.
    ``relane``: the stage moves from the worker's lane to this machine's (not when it shared and holds it already)."""
    rec = bound.record(ctx)
    rec.setdefault("fallbacks", []).append({"from": bound.backend, "to": to, "kind": e.kind, "error": e.message})
    slow = ", which can be far slower" if to == "cpu" else ""
    msg = f"{ctx.stage}: the remote worker stopped ({e.message}); {pieces} piece(s) run on {to} here instead{slow}"
    notice = e.notice or {"kind": "remote_lost", "engine": bound.manifest.id, "from": bound.backend, "reason": e.message}
    bound._notice(rec, {**notice, "to": to, "message": msg})
    log(f"WARNING: {msg}")
    ctx.events.notice("warning", msg, stage=ctx.stage)
    if relane and ctx.on_backend is not None:  # the stage leaves the worker's lane and is admitted on this machine's
        ctx.on_backend(bound, to.removeprefix("torch:"))


class Superseded(Exception):  # noqa: N818 - not an error: the other computer finished this piece first
    """Raised in this machine's piece at its next frame once the worker's copy of it is done (`Shares.race`)."""


class Shares:
    """A stage's pieces while both computers make them. Each lane starts with its part of `split`, longest piece first;
    with none left it takes one the other lane has not begun, if it would be done before the other gets through all it
    still has, both at the speeds seen so far in this run (the bench's until a lane finished a piece). After the worker
    was lost (`lose`) this machine takes everything left. When every piece is begun and the worker has nothing to do, it
    also makes the one this machine would need longest for, if starting over there is still sooner (`race`): this machine
    may be far slower than it measured, with other work beside it. The first copy done is kept. Pieces are plain dicts of the stage; every method is
    thread-safe."""

    def __init__(self, jobs: list[dict], frames: list[int], there: list[bool], measured: tuple[float, float]):
        order = sorted(range(len(jobs)), key=lambda i: (-frames[i], i))
        self.jobs = {id(j): j for j in jobs}
        self.queue = {w: [(jobs[i], frames[i]) for i in order if there[i] is w] for w in (True, False)}
        self.speed = {True: measured[0], False: measured[1]}
        self.active: dict[bool, dict[int, tuple[int, float]]] = {True: {}, False: {}}  # id(job) -> (frames, started)
        self.made = {True: 0, False: 0}  # frames finished
        self.busy = {True: 0.0, False: 0.0}  # seconds a lane had at least one piece
        self.since: dict[bool, float] = {}
        self.count = {True: 0, False: 0}
        self.moved = 0
        self.frames_done: dict[int, tuple[float, float]] = {}  # id(job) here -> (frames done, at)
        self.raced_there = 0
        self.raced: dict[int, bool | None] = {}  # id(job) -> which computer's copy is kept; None: both are at it
        self.lost: BaseException | None = None
        self.stopped = False
        self.cancelled: Callable[[], bool] = lambda: False
        self.changed = threading.Condition()

    def _left(self, there: bool, now: float) -> float:
        """Seconds the lane needs for what it holds: its queue and the rest of its pieces in work."""
        rate = self.speed[there]
        begun = self.active[there].values()
        doing = sum(n for n, _ in begun) - rate * (now - min((t for _, t in begun), default=now))
        return (max(0.0, doing) + sum(n for _, n in self.queue[there])) / rate

    def take(self, there: bool) -> dict | None:
        """The lane's next piece, or None when it has nothing better to do than stop."""
        with self.changed:
            if self.cancelled():
                if there:
                    return None
                raise KeyboardInterrupt("run cancelled")
            alone = self.lost is not None or self.stopped
            if there and alone:
                return None
            now = time.monotonic()
            mine, other = self.queue[there], self.queue[not there]
            if mine:
                job, n = mine.pop(0)
            else:
                spare = self._left(not there, now) if not alone else math.inf
                at = next((i for i, (_, n) in enumerate(other) if n / self.speed[there] < spare), None)
                if at is None:
                    return None
                job, n = other.pop(at)
                self.moved += 1
            if there:
                job["future"] = Future()
            if not self.active[there]:
                self.since[there] = now
            self.active[there][id(job)] = (n, now)
            self.count[there] += 1
            self.changed.notify_all()
            return job

    def check(self, job: dict) -> Callable[[float], None]:
        """For `Events.piece` of a piece made here: notes its frames, and ends it when the worker's copy is done."""

        def seen(n: float) -> None:
            if self.cancelled():
                raise KeyboardInterrupt("run cancelled")
            if self.raced.get(id(job)):
                raise Superseded
            self.frames_done[id(job)] = (float(n), time.monotonic())

        return seen

    def _race_target(self, now: float) -> int | None:
        """The piece in work here that the worker, starting over, would still finish well before this machine."""
        best, longest = None, 0.0
        for key, (n, since) in self.active[False].items():
            did, at = self.frames_done.get(key, (0.0, now))
            if key in self.raced or did <= 0 or at - since < RACE_AFTER_S:
                continue
            left = (n - did) * (at - since) / did
            if left > max(longest, RACE_GAIN * n / self.speed[True]):
                best, longest = key, left
        return best

    def race(self) -> dict | None:
        """For a worker lane with nothing to take: a piece this machine is at, to be made there too; waits while there may
        be one. None when this machine is through, or the worker lost."""
        with self.changed:
            while self.active[False] and self.lost is None and not self.stopped and not self.cancelled():
                now = time.monotonic()
                if (key := self._race_target(now)) is not None:
                    self.raced[key] = None
                    self.raced_there += 1
                    self.count[True] += 1
                    n = self.active[False][key][0]
                    if not self.active[True]:
                        self.since[True] = now
                    self.active[True][key] = (n, now)
                    return self.jobs[key]
                self.changed.wait(1.0)
            return None

    def claim(self, there: bool, job: dict, future: Any = None) -> bool:
        """Whether this computer's copy of the piece is the one kept: the first to ask. ``future``: the worker's result,
        in place before this machine's copy stops."""
        with self.changed:
            if self.raced.setdefault(id(job), there) is None:
                self.raced[id(job)] = there
            won = self.raced[id(job)] is there
            if won and future is not None:
                job["future"] = future
            return won

    def left_here(self, job: dict) -> None:
        """Wait until this machine let go of the piece (and of its file)."""
        with self.changed:
            while id(job) in self.active[False] and not self.stopped:
                self.changed.wait(0.5)

    def done(self, there: bool, job: dict) -> bool:
        """The lane is through with the piece; False when the other computer's copy is kept instead."""
        kept = self.claim(there, job)
        with self.changed:
            now = time.monotonic()
            n, _ = self.active[there].pop(id(job))
            if not kept:
                self.count[there] -= 1
                self.changed.notify_all()
                return False
            self.made[there] += n
            self.busy[there] += now - self.since[there]
            self.since[there] = now
            if self.busy[there] > 0:
                self.speed[there] = self.made[there] / self.busy[there]
            self.changed.notify_all()
            return True

    def lose(self, error: BaseException) -> None:
        with self.changed:
            self.lost = self.lost or error
            self.changed.notify_all()

    def stop(self) -> None:
        with self.changed:
            self.stopped = True
            self.changed.notify_all()

    def all_begun(self) -> bool:
        """Wait until every piece was taken by a lane (True), or the worker was lost or the stage stopped (False)."""
        with self.changed:
            while any(self.queue.values()) and self.lost is None and not self.stopped:
                if self.cancelled():
                    raise KeyboardInterrupt("run cancelled")
                self.changed.wait(0.5)
            return not any(self.queue.values())

    def note(self, ctx: Ctx, bound: BoundEngine) -> None:
        """What each computer made in the end, in the stage record and the log."""
        rec = bound.record(ctx).setdefault("shared", {})
        # A losing copy can still be in flight. Failed assignments were completed here outside the queues.
        with self.changed:
            worker = self.count[True] - len(self.active[True])
        here = sum(j.get("reason") is None for j in self.jobs.values()) - worker
        rec |= {"worker": worker, "here": here, "moved": self.moved}
        if self.raced_there:
            rec["raced"] = self.raced_there
            log(f"{ctx.stage}: the worker also made {self.raced_there} piece(s) this computer was slow with; the first was kept")
        if self.moved:
            log(f"{ctx.stage}: {self.moved} piece(s) changed computer while running: {worker} on the worker, {here} here")


class Remote:
    """A stage's pieces at the worker: at most `IN_FLIGHT` at once, results asked for in order, cancelled with the run."""

    def __init__(self, ctx: Ctx, bound: BoundEngine):
        from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

        if hasattr(bound.engine, "for_frame_batch"):
            bound = replace(bound, engine=bound.engine.for_frame_batch())
        self.ctx, self.bound = ctx, bound
        lanes = getattr(bound.engine, "lanes", 1)  # several workers: each gets IN_FLIGHT pieces at once
        self.width = IN_FLIGHT * max(1, lanes)
        self.pool = ThreadPoolExecutor(self.width, thread_name_prefix="rushes-remote-piece")
        self.shares: Shares | None = None
        self.hooks = ctx._shared.setdefault("cancel_hooks", set())
        self.cancel = bound.engine.cancel_all  # type: ignore[attr-defined]
        self.hooks.add(self.cancel)

    def submit(self, req: Any, dst: Path, **piece: Any):  # noqa: ANN201 - Future[dict]
        """``piece``: the arguments of `Events.piece`, so the worker's frame counts move the stage's progress."""

        def work() -> dict:
            with self.ctx.events.stage_thread(self.ctx.stage), self.ctx.events.piece(**piece):
                return run_piece(self.bound, req, self.ctx, dst)

        return self.pool.submit(work)

    def serve(self, shares: Shares, request: Callable[[dict], tuple[Any, Path, dict]]) -> None:
        """Make the worker's part of ``shares`` and what it can take over: ``request(piece)`` gives the arguments of
        `submit`; the piece's ``future`` holds its result. The first failure ends the worker's lane."""
        self.shares = shares
        if callable(expect := getattr(self.bound.engine, "expect", None)):  # what the workers have before them
            expect(lambda: sum(n for _, n in list(shares.queue[True])))
        shares.cancelled = lambda: _cancelled(self.ctx)

        def lane() -> None:
            while (job := shares.take(True)) is not None:
                make(job)
                if shares.lost is not None:
                    return
            while (job := shares.race()) is not None:
                make_too(job)

        def make_too(job: dict) -> None:
            """The worker's copy of a piece this machine is at: a file of its own until it is the one kept."""
            copy = None
            future: Future = Future()
            try:
                req, dst, _ = request(job)
                copy = dst.with_name(f".{dst.stem}.there{dst.suffix}")
                with self.ctx.events.stage_thread(self.ctx.stage):
                    made = run_piece(self.bound, req, self.ctx, copy)
                if shares.claim(True, job, future):
                    shares.left_here(job)
                    if shares.stopped or shares.cancelled():
                        future.cancel()
                        return
                    put_in_place(copy, dst)
                    shares.done(True, job)
                    future.set_result(made)
                else:
                    shares.done(True, job)
            except BaseException as e:  # noqa: BLE001 - this machine is still at the piece, so nothing is lost with it
                if job.get("future") is future:
                    future.set_exception(e)
                if not shares.stopped:
                    log(f"{self.ctx.stage}: the worker's copy of a piece failed ({e}); this computer finishes its own")
                shares.lose(e)
            finally:
                if copy is not None:
                    copy.unlink(missing_ok=True)

        def make(job: dict) -> None:
            future = job["future"]
            try:
                req, dst, piece = request(job)
                with self.ctx.events.stage_thread(self.ctx.stage), self.ctx.events.piece(**piece):
                    made = run_piece(self.bound, req, self.ctx, dst)
                shares.done(True, job)
            except BaseException as e:  # noqa: BLE001 - handed to the stage with the piece's result
                future.set_exception(e)
                shares.lose(e)
                return
            future.set_result(made)

        for _ in range(self.width):
            self.pool.submit(lane)

    def close(self, *, abandon: bool = False) -> None:
        if self.shares is not None:
            self.shares.stop()
        if abandon or (self.shares is not None and self.shares.active[True]):  # what still runs there lost its race
            self.cancel("the stage stopped using the worker")
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.hooks.discard(self.cancel)
