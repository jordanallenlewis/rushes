"""The ``encode`` port: render's one delivery encode as an engine, so a remote worker's hardware encoder can run it.

The window path (`rushes.stages.render.window_path`) ends in one lossy encode of its lossless FFV1 parts plus the
finished audio (`rushes.render.compose.encode_delivery`). ``encode/ffmpeg`` runs that same encode wherever it is: on
this machine as before, or on a worker whose encoder (NVENC on its card) is faster. The parts, the audio and the
watermark image are uploaded, the worker writes the concat list for its own copies and encodes, and the master comes
back. Only the encoder differs: the frames, their durations, the fades, the mark and the audio are the request's.

Where it runs (`lane`): the worker only when ``hardware.where.render = "remote"``, or when ``python -m rushes.stage_bench --stages render --save`` measured the worker faster end to end, the upload of the
parts and the download of the master included. Without a measurement the encode stays here: sending gigabytes of
lossless frames is not a guess the run makes for you. Every choice is in the run plan with its reason, and a worker that
fails hands the encode back to this machine with a warning (#84).

Invariants:
- An encode made on a worker has the frames and the sound of the same encode made here with that encoder. Test: tests/test_encode_remote.py::test_render_encodes_on_the_worker_and_matches_the_same_encode_here
- Without a measurement or a choice the encode stays here and the plan says why. Test: tests/test_encode_remote.py::test_the_encode_goes_to_the_worker_only_when_chosen_or_measured_faster
"""

from __future__ import annotations

import importlib
import re
from dataclasses import asdict, dataclass, field, is_dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .ports import BoundEngine, EngineCtx, EngineError, Port, device_label, refuse_lists

if TYPE_CHECKING:
    from ..hardware import EncoderChoice
    from ..pipeline import Ctx

FAMILY = "encode"
GPU_ENCODERS = ("cuda", "vaapi", "qsv", "amf", "videotoolbox")  # hardware encoder accels, as `rushes.hardware.ENCODERS`


@dataclass(frozen=True)
class EncodeReq:
    """``parts``/``counts``: the lossless parts in order and their frames (the concat list's durations); ``colour``,
    ``mark`` travel as plain fields (``mark_image`` is the watermark's file, ``mark_size`` the picture's (w, h))."""

    parts: list[Path]
    counts: list
    audio: Path
    fps: float
    frames: int
    codec: str
    quality: int
    audio_bitrate: str
    colour: dict | None
    fades: list
    mark_image: Path | None = None
    mark: dict = field(default_factory=dict)
    mark_size: list = field(default_factory=list)
    mark_skip: list = field(default_factory=list)

    def __post_init__(self) -> None:
        if is_dataclass(self.colour):
            object.__setattr__(self, "colour", asdict(self.colour))  # type: ignore[arg-type]


@dataclass(frozen=True)
class EncodeRes:
    video: Path
    encoder: dict  # {accel, encoder, args}: what ran, as render's master.json says it


ENCODE: Port[EncodeReq, EncodeRes] = Port(FAMILY, core=False, result=EncodeRes)


def _version() -> str:
    import importlib.util  # noqa: PLC0415

    from ..util import fhash  # noqa: PLC0415

    modules = (
        "rushes.engines.encode",
        "rushes.render.compose",
        "rushes.render.ff",
        "rushes.render.sound_peaks",
        "rushes.render.watermark",
    )
    specs = [importlib.util.find_spec(m) for m in modules]
    return fhash([s.origin for s in specs if s is not None and s.origin])[:12]


def encoder_choice(backend: str, codec: str, quality: int) -> EncoderChoice | None:
    """The delivery encoder of ``backend`` for ``codec`` on this machine, or None when it has none that works."""
    from ..hardware import ENCODERS, EncoderChoice, detect  # noqa: PLC0415

    enc = ENCODERS.get(backend, {}).get(codec)
    if not enc:
        return None
    if backend != "cpu" and not (detect().get("ffmpeg", {}).get("working_encoders", {}) or {}).get(enc):
        return None
    return EncoderChoice.delivery(backend, enc, quality)


# exactly what `rushes.render.compose.edge_fades` writes: another device sends these, and ffmpeg filters can open files
_FADE = re.compile(r"fade=t=(?:in|out):st=-?\d+\.\d+:d=\d+\.\d+(?::enable='(?:gte|lt)\(t,-?\d+\.\d+\)')?")


@ENCODE.engine(
    "encode/ffmpeg",
    licence="Apache-2.0",
    backends=(*GPU_ENCODERS, "cpu"),
    params={},
    mem_gb=1.0,
    version=_version(),
)
def delivery(req: EncodeReq, ctx: EngineCtx) -> EncodeRes:
    from ..contract import RushesError  # noqa: PLC0415
    from ..media import Colour  # noqa: PLC0415
    from ..render import watermark  # noqa: PLC0415
    from ..render.compose import concat_windows, encode_delivery  # noqa: PLC0415

    if not all(isinstance(f, str) and _FADE.fullmatch(f) for f in req.fades):
        raise EngineError("bad_input", "encode/ffmpeg: a fade is not one Rushes makes")
    refuse_lists(*req.parts, req.audio)
    choice = encoder_choice(ctx.backend, req.codec, int(req.quality))
    if choice is None:
        raise EngineError("unavailable", f"encode/ffmpeg: no working {req.codec} encoder for {ctx.backend} here")
    listing, dst = ctx.scratch / "joined.ffconcat", ctx.scratch / "master.mp4"
    mark = None
    if req.mark_image is not None:
        refuse_lists(picture=req.mark_image)
        w, h = (int(v) for v in req.mark_size)
        mark = watermark.chain(watermark.Mark(Path(req.mark_image), **req.mark), w, h, [tuple(s) for s in req.mark_skip])
    try:
        concat_windows([(Path(p), int(n)) for p, n in zip(req.parts, req.counts, strict=True)], float(req.fps), listing)
        encode_delivery(
            listing,
            Path(req.audio),
            choice,
            dst,
            fps=float(req.fps),
            frames=int(req.frames),
            audio_bitrate=req.audio_bitrate,
            colour=Colour(**req.colour) if req.colour else None,
            fades=list(req.fades),
            mark=mark,
        )
    except RushesError as e:  # a hardware encoder that fails on this input: this machine's encoders take over
        raise EngineError("unavailable", e.message) from None
    return EncodeRes(dst, {"accel": choice.accel, "encoder": choice.encoder, "args": list(choice.cargs)})


@delivery.prober
def _probe(backend: str) -> bool:
    if backend == "cpu":
        return True
    from ..hardware import ENCODERS, detect  # noqa: PLC0415

    working = detect().get("ffmpeg", {}).get("working_encoders", {}) or {}
    return any(working.get(e) for e in ENCODERS.get(backend, {}).values())


# ------------------------------------------------------------------------------------------------- render's side
def _here(ctx: Ctx) -> str:
    """The speed name of this machine's delivery encoder: ``gpu`` for a hardware one, else ``cpu``."""
    from ..render.fastpath import delivery_choices  # noqa: PLC0415

    try:
        return "cpu" if delivery_choices(ctx)[0].accel == "cpu" else "gpu"
    except Exception:  # noqa: BLE001 - a broken probe means the CPU encoder
        return "cpu"


def worker_configured() -> bool:
    remote_api = importlib.import_module("rushes.engines.remote")
    try:
        return remote_api.config_from_env() is not None
    except (OSError, ValueError):
        return False


def lane(ctx: Ctx) -> tuple[BoundEngine | None, str]:
    """``(engine bound to the worker, why)`` when the delivery encode goes to a worker, else ``(None, why it stays)``.

    The selection never waits for a busy worker: a busy one fails the attempt, and the encode runs here with a
    warning. Only the window path asks."""
    frames_api = importlib.import_module("rushes.engines.frames")
    remote_api = importlib.import_module("rushes.engines.remote")
    if not worker_configured():
        return None, "no remote worker is configured (or its settings cannot be read)"
    try:
        bound = ctx.engines.select(FAMILY, probe=True)
    except EngineError as e:
        return None, e.message
    there = next((b for b in bound.backends if b.startswith(remote_api.PREFIX)), None)
    # hardware.where.render = remote, never a run-wide hardware.remote = on: that is a wish for the model stages' GPU,
    # not for sending every lossless frame of the edit
    chosen = str(ctx.profile.get("hardware.where.render", "auto") or "auto") == "remote"
    if there is None:
        why = next((n.get("reason") for n in bound.notices if n.get("reason")), None)
        return None, f"the remote worker cannot encode it ({why or 'it offers no hardware encoder'})"
    known, here = frames_api.speeds(FAMILY), _here(ctx)
    fast_there, fast_here = known.get(frames_api.speed_name(bound, there)), known.get(here)
    if chosen:
        why = "the remote worker was chosen for it"
    elif fast_there and fast_here and fast_there > fast_here:
        why = f"measured {fast_there:g} frames/s on the worker with the transfer, {fast_here:g} here"
    elif fast_there and fast_here:
        return None, f"measured {fast_here:g} frames/s here, {fast_there:g} on the worker with the transfer"
    else:
        return None, "no measured encode speeds (python -m rushes.stage_bench --stages render --save)"
    bound.backend, bound.backends, bound.local = there, (there,), None
    return bound, why


def plan(ctx: Ctx) -> dict:
    """Render's entry in the run plan: where the delivery encode runs and why."""
    bound, why = lane(ctx)
    base = {"family": FAMILY, "engine": "encode/ffmpeg", "model": "none", "params": {}, "available": True}
    base |= {"waited_s": 0.0, "attempts": 0}
    if bound is not None:
        row = {"backend": bound.backend, "lane": device_label(bound.engine, bound.backend), "decision": "remote"}
    else:
        backend = "cpu" if _here(ctx) == "cpu" else "gpu"
        row = {"backend": backend, "lane": device_label(None, backend), "decision": "local"}
    row["why"] = why
    return {**base, **row, "candidates": [{"engine": "encode/ffmpeg", "available": True, **row}]}


def run_remote(bound: BoundEngine, req: EncodeReq, ctx: Ctx, dst: Path) -> dict:
    """Encode ``req`` on the worker into ``dst``; returns the encoder that ran. Raises EngineError."""
    import shutil  # noqa: PLC0415

    from ..util import link_into_place  # noqa: PLC0415

    res, _, scratch = bound.attempt(req, ctx)
    try:
        link_into_place(Path(res.video), dst)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    return {**dict(res.encoder), "where": device_label(bound.engine, bound.backend)}


def request(
    parts: list[tuple[Path, int]],
    audio: Path,
    *,
    fps: float,
    frames: int,
    codec: str,
    quality: int,
    audio_bitrate: str,
    colour: Any,
    fades: list[str],
    mark: Any = None,
    size: tuple[int, int] = (0, 0),
    skip: list[tuple[float, float]] | None = None,
) -> EncodeReq:
    """The request for one delivery encode of ``parts`` (render's arguments of `encode_delivery`)."""
    extra: dict[str, Any] = {}
    if mark is not None:
        fields = {k: v for k, v in asdict(mark).items() if k != "image"}
        extra = {
            "mark_image": Path(mark.image),
            "mark": fields,
            "mark_size": list(size),
            "mark_skip": [list(s) for s in skip or []],
        }
    return EncodeReq(
        [Path(p) for p, _ in parts], [int(n) for _, n in parts], Path(audio), float(fps), int(frames), codec, int(quality),
        audio_bitrate, colour, list(fades), **extra,
    )  # fmt: skip
