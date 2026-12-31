"""The ``matte`` port: a rush range in, a soft subject alpha out (DESIGN 8.6, 10.6, ADR 0009).

``MatteReq(rush, f0, f1, fps, seed_mask, stride)`` -> ``MatteRes(alpha, frames)``. ``f0``/``f1`` index the rush's frames
**after the constant frame rate conform at** ``fps`` (end exclusive): the grid render cuts on. The matte stage asks
at the output rate, ``rushes.range_cache.piece_range(piece, out_fps, out_fps, offset)``: rush positions, not output
positions, which shift whenever an earlier piece changes, so a cached range survives edits elsewhere. ``alpha`` is an
FFV1 ``gray16le`` file at the rush's display size and rate ``fps`` holding ``frames`` frames (at most 2 past the end
of the rush, cloned as render's ``tpad`` clones them); 0 = background, 65535 = subject.

Matte engines are ``unit = "range"``: ``BoundEngine.run`` pads the request by ``overlap_s``, serves cached ranges and
trims the result to exactly ``f1 - f0`` frames. The temporal filter resets on the first kept frame so discarded lead
context cannot fade a new subject region in from zero.

Every core engine shares `run_matte`: decode the range at full size and ``infer`` low-resolution keyframe alphas (put
on the 16-bit grid). With stride 2 or 3, intervening frames are DIS-flow reconstructed and high-disagreement frames
are inferred adaptively. A part of the subject the model loses for a few frames while the camera still shows it (a
motion-blurred hand) is put back (`rushes.picture.dropout`), and a patch inside the subject that it leaves half
see-through becomes subject or room where the frames around it say which (`rushes.picture.pockets`). The low alpha is lifted onto full-resolution luma (`rushes.picture.alpha.guided_upsample`), smooth it over
time (``temporal_filter``, strength ``params.temporal``), feather 0.8 px at 1920 px wide (scaled to the width) and
encode. The stages overlap on a thread pool and the post-processing runs in tiles that skip provably constant regions
(`rushes.picture.alpha.MattePost`, the same result as the three whole-frame functions within one 16-bit level); per
piece a ``timings`` log line gives the seconds per stage. On a remote worker (protocol 3) the work splits:
`run_matte_remote` sends a lossless proxy of the model's input frames, the worker's `run_matte_low` returns the
low-resolution alpha, and the client lifts it.
Engines: ``matte/birefnet`` (``matte_birefnet``) and ``matte/mediapipe`` (``matte_mediapipe``), registered in that
(``auto``) order. ``fake_engine`` builds a weightless test engine.

Invariants:
- Keep all frame queues within the effective byte budget or refuse the request. Test: tests/test_matte.py::test_matte_plan_fits_its_byte_budget_or_refuses
- Best edge reserves space for blending and never queues another inference behind a close-up. Test: tests/test_best_edge.py::test_best_edge_budget_at_4k
- With smoothing off, each picture gets its own close-ups. Test: tests/test_best_edge.py::test_zero_temporal_keeps_each_key_pictures_own_edge
- Retained guides cannot occupy a lent frame budget. Test: tests/test_matte_finish.py::test_a_prefetched_piece_cannot_keep_the_next_pieces_frame_budget
- Check the worker's low alpha before finishing. Test: tests/test_matte_finish.py::test_finish_checks_the_low_alpha_before_decoding
- Remote stride reconstruction and refinement reuse the proxy pass. Test: tests/test_matte.py::test_remote_two_decodes_match_reference
- Low-resolution luma must equal block means of full-frame luma bit for bit. Test: tests/test_matte.py::test_luma_lo_is_the_block_mean_of_the_whole_frame_luma
"""

from __future__ import annotations

import contextlib
import contextvars
import itertools
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, ClassVar

import numpy as np

from .. import native
from ..events import tick
from ..ffpipe import Pipe
from ..media import MEDIA_INPUT, conformed_read, fps_rational, probe_media, video_stream
from ..picture.alpha import TEMPORAL_VERSION
from ..picture.dropout import DROPOUT_VERSION, recovered
from ..picture.pockets import POCKET_VERSION
from ..picture.strands import STRAND_VERSION, drop_strands
from ..timeline import TAIL_CLONE
from .face import display_size
from .ports import MADE_BY, EngineCtx, EngineError, FnEngine, Manifest, Port

if TYPE_CHECKING:
    from ..picture.best_edge import Crops

MADE_BY["matte"] = native.made_by
ALPHA_PIX_FMT = "gray16le"
FEATHER_PX_AT_1080P = 0.8  # Gaussian sigma in px at 1920 px wide; scaled to the rush width
GUIDED_EPS = 1e-3  # guided filter regularisation on 0..1 luma (smaller follows weaker edges)
GUIDED_R_DIV = 192  # guided filter radius = low-res width / this (5 px at 1024 wide), at least 2
OVERLAP_S = 0.5  # context on each side of a cached piece; temporal state resets at the first kept frame
# A post-processing tile whose values span at most this (4 of 65535 levels) is filled with their midpoint instead of
# computed (`rushes.picture.alpha.MattePost` ``near``): BiRefNet leaves 0-3 levels of noise on the background and inside
# the subject, so exact constancy alone computes about 3/4 of every 4K frame. Invisible: a 10-bit picture step is 64.
FILL_NEAR = 4 / 65535
PREROLL_S = 1.0  # decode starts this long before a range, so the conform grid is settled at its first frame
RECONSTRUCT_VERSION = 4  # 2: disagreement is a share of the subject; 3: one coherent disagreeing region is enough; 4: or a pocket
WARP_DISAGREEMENT = 0.12  # refine when the 90th percentile (over the subject) of the two warped key alphas differs by more
WARP_DISAGREEMENT_SHARE = 0.10  # equivalent guard: more than this share of the subject differs by WARP_DISAGREEMENT
WARP_BLOB_SHARE = 0.004  # ... or one connected disagreeing region, thin edges opened away, covers this share of the frame
WARP_POCKET_SHARE = 0.0002  # ... or see-through pockets inside the subject cover this share of it (the qa limit is 0.0005)
WARP_OPEN_PX = 2  # the opening's iterations at 1024 px wide (scaled): moving edges disagree in bands thinner than this

TEMPORAL = {
    "temporal": {
        "type": "number",
        "minimum": 0,
        "maximum": 1,
        "default": 0.6,
        "description": "Strength of the motion-adaptive temporal alpha filter: 0 = per-frame mattes, 1 = strongest "
        "smoothing on still pixels (moving pixels always follow the new frame).",
    },
}


@dataclass(frozen=True)
class MatteReq:
    """``f0``/``f1``: frame indices of ``rush`` conformed to ``fps`` from its start (end exclusive), not output frames.

    ``seed_mask``: an optional first-frame subject mask (a greyscale image) for engines that take one."""

    rush: Path
    f0: int
    f1: int
    fps: float
    seed_mask: Path | None = None
    stride: int = 1
    tail_clone: int = TAIL_CLONE
    temporal_reset: int = field(default=0, metadata={"range_cache": False, "wire_optional": True})

    def engine_cache_material(self) -> dict[str, int]:
        """Output-affecting temporal sampling, folded into local and remote engine fingerprints."""
        material = {"stride": int(self.stride), "tail_clone": int(self.tail_clone), "temporal": TEMPORAL_VERSION}
        material["dropout"] = DROPOUT_VERSION
        material["strands"] = STRAND_VERSION
        material["pockets"] = POCKET_VERSION
        if self.stride > 1:  # the in-between frames' reconstruction: bump when its guard or blend changes
            material["reconstruct"] = RECONSTRUCT_VERSION
        return material


@dataclass(frozen=True)
class MatteRes:
    alpha: Path
    frames: int
    range_field: ClassVar[str] = "alpha"

    def trim(self, lead: int, keep: int, dst: Path) -> MatteRes:
        """Frames ``[lead, lead + keep)`` copied losslessly to ``dst`` (FFV1 is intra-only: every frame is a key)."""
        vs = video_stream(probe_media(self.alpha)) or {}
        size = (int(vs.get("width") or 0), int(vs.get("height") or 0))
        fps = float(fps_rational(_rate(vs)))
        n = write_alpha(dst, itertools.islice(read_alpha(self.alpha, raw=True), lead, lead + keep), size, fps, raw=True)
        return replace(self, alpha=dst, frames=n)


SEED_ENGINES = ("matte/birefnet", "matte/mediapipe")  # seed = "auto": the first of these that runs, best first
SEED_THRESHOLD = 0.5  # a seed alpha above this is subject


def _take_file(take: Path | None, rel: object, eid: str) -> Path:
    """``rel``, a file inside the take folder; anything else (absolute, ``..``, a link out, missing) is bad input."""
    fix = "set matte.params.seed_mask to an image path relative to the take folder, e.g. masks/first-frame.png"
    if not isinstance(rel, str) or not rel.strip():
        raise EngineError("bad_input", f"{eid}: seed = 'mask' needs matte.params.seed_mask", fix=fix)
    if take is None:
        raise EngineError("bad_input", f"{eid}: seed_mask {rel!r} needs a take folder (rushes run)", fix=fix)
    root = Path(take).resolve()
    p, w = Path(rel), PureWindowsPath(rel)  # a profile written on Windows: C:x, \\host\share, ..\ are refused too
    if p.is_absolute() or w.is_absolute() or w.drive or w.root or ".." in p.parts or ".." in w.parts:
        raise EngineError("bad_input", f"{eid}: seed_mask {rel!r} must be a path inside the take folder", fix=fix)
    full = (root / p).resolve()
    if not full.is_relative_to(root):
        raise EngineError("bad_input", f"{eid}: seed_mask {rel!r} leads outside the take folder", fix=fix)
    if not full.is_file():
        raise EngineError("bad_input", f"{eid}: seed_mask {rel!r} not found in the take folder", fix=fix)
    return full


def _seed_params(eng: object, backend: str) -> dict:
    """The seed engine's own defaults, resolved for ``backend`` (``model = "auto"``); the user's ``matte.params`` are
    the plugin's, so they never reach the seed engine."""
    defaults = eng.manifest.param_defaults()  # type: ignore[attr-defined]
    resolve = getattr(eng, "resolve_params", None)
    return resolve(defaults, backend)[0] if callable(resolve) else defaults


def _seed_choice(ctx: EngineCtx) -> tuple[str, object, str] | None:
    """The first `SEED_ENGINES` engine that is registered and probes on ``ctx.backend`` (else CPU): ``(id, engine,
    backend)``. `_builtin_seed` tries the same order; `seed_key` keys the range cache by it."""
    for sid in SEED_ENGINES:
        eng = MATTE.engines().get(sid)
        if eng is None:
            continue
        for b in dict.fromkeys((ctx.backend, "cpu")):
            if b in eng.manifest.backends and eng.probe(b):
                return sid, eng, b
    return None


def seed_key(req: MatteReq, ctx: EngineCtx, m: Manifest) -> dict | None:
    """Range-cache key material for what `seed_request` will add: the seed mask's content (a request mask, or the
    ``mask`` file in the take folder) or the id and fingerprint of the ``auto`` seed engine. None for other engines."""
    from ..util import fhash  # noqa: PLC0415
    from .ports import engine_fingerprint  # noqa: PLC0415

    if not m.first_frame_mask:
        return None
    mode = ctx.params.get("seed", "auto")
    if req.seed_mask is not None:
        return {"seed": mode, "mask": fhash([req.seed_mask])}
    if mode == "mask":
        try:
            return {"seed": mode, "mask": fhash([_take_file(ctx.take, ctx.params.get("seed_mask"), m.id)])}
        except EngineError:
            return {"seed": mode, "mask": None}  # the run itself reports the bad path
    if mode == "auto":
        got = _seed_choice(ctx)
        if got is None:
            return {"seed": mode, "engine": None}
        sid, eng, b = got
        return {"seed": mode, "engine": sid, "fingerprint": engine_fingerprint(eng.manifest, b)}  # type: ignore[attr-defined]
    return {"seed": mode}


def _builtin_seed(req: MatteReq, ctx: EngineCtx, eid: str) -> Path:
    """Matte the range's first frame with the first `SEED_ENGINES` engine that runs; write it thresholded at
    `SEED_THRESHOLD` as ``seed-<engine>.png`` in the job folder."""
    from PIL import Image  # noqa: PLC0415

    if not Path(req.rush).is_file():
        raise EngineError("bad_input", f"{eid}: {Path(req.rush).name} not found")
    tried = []
    for sid in SEED_ENGINES:
        eng = MATTE.engines().get(sid)
        if eng is None:
            tried.append(f"{sid} not installed")
            continue
        backends = [b for b in dict.fromkeys((ctx.backend, "cpu")) if b in eng.manifest.backends]
        for b in backends:
            if not eng.probe(b):
                tried.append(f"{sid} unavailable on {b}")
                continue
            scratch = ctx.scratch / f"seed-{sid.split('/')[-1]}-{b}"
            scratch.mkdir(parents=True, exist_ok=True)
            params = _seed_params(eng, b)
            sctx = EngineCtx(
                backend=b,
                scratch=scratch,
                params=params,
                log=ctx.log,
                take=ctx.take,
                threads=ctx.threads,
                utilization=ctx.utilization,
            )
            try:
                res = eng.run(MatteReq(rush=req.rush, f0=req.f0, f1=req.f0 + 1, fps=req.fps, tail_clone=req.tail_clone), sctx)
                first = next(read_alpha(Path(res.alpha)))
            except EngineError as e:
                tried.append(f"{sid} on {b}: {e.kind}")
                continue
            except StopIteration:
                tried.append(f"{sid} on {b}: no frame")
                continue
            mask = (first > SEED_THRESHOLD).astype(np.uint8) * 255
            out = ctx.scratch / f"seed-{sid.split('/')[-1]}.png"
            Image.fromarray(mask).save(out)
            ctx.log(f"seeded frame {req.f0} with {sid} on {b} (alpha > {SEED_THRESHOLD})")
            return out
    raise EngineError(
        "unavailable",
        f"{eid}: no built-in matte engine could seed frame {req.f0} (seed = 'auto'): {'; '.join(tried) or 'none'}",
        fix='fetch the BiRefNet or MediaPipe model (rushes models fetch), or set matte.params.seed = "mask" '
        "and matte.params.seed_mask = a first-frame mask image in the take folder",
    )


def seed_request(req: MatteReq, ctx: EngineCtx, m: Manifest) -> MatteReq:
    """The request an engine that declares ``first_frame_mask`` gets (``params.seed``):

    - ``auto`` (default): the request's own ``seed_mask`` (``rushes bench --seed-mask``), else the range's first frame
      matted by the best built-in engine available (`SEED_ENGINES`), thresholded at `SEED_THRESHOLD`;
    - ``mask``: the request's ``seed_mask``, else ``params.seed_mask``, a file inside the take folder;
    - anything else (``sam3``): unchanged; the engine seeds itself.
    """
    if not m.first_frame_mask:
        return req
    mode = ctx.params.get("seed", "auto")
    if mode not in ("auto", "mask") or req.seed_mask is not None:
        return req
    if mode == "mask":
        return replace(req, seed_mask=_take_file(ctx.take, ctx.params.get("seed_mask"), m.id))
    return replace(req, seed_mask=_builtin_seed(req, ctx, m.id))


MATTE: Port[MatteReq, MatteRes] = Port("matte", result=MatteRes, prepare=seed_request, key=seed_key)

# Callables that drop what engines keep between pieces (ONNX sessions); the stage calls `release_models` at its end.
_RELEASE: list[Callable[[], None]] = []


def on_release(fn: Callable[[], None]) -> Callable[[], None]:
    """Register ``fn`` to run when the matte stage ends (free a cached model session)."""
    _RELEASE.append(fn)
    return fn


def release_models() -> None:
    for fn in _RELEASE:
        fn()


def _rate(vs: dict) -> float:
    num, _, den = str(vs.get("r_frame_rate") or "30/1").partition("/")
    return float(num) / float(den or 1) if float(den or 1) else 30.0


# ------------------------------------------------------------------------------------------------- alpha files
def read_alpha(path: Path, raw: bool = False, threads_: int | None = None) -> Iterator[np.ndarray]:
    """Frames of an alpha file as float32 0..1 (HxW), or as the stored uint16 with ``raw``."""
    vs = video_stream(probe_media(path))
    if vs is None:
        raise EngineError("bad_input", f"{Path(path).name} has no video stream")
    w, h = int(vs["width"]), int(vs["height"])
    from ..compute import split  # noqa: PLC0415

    dec, filt, enc = split((1, 1, 1), total=threads(threads_))
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-threads",
        str(dec),
        *MEDIA_INPUT,
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-filter_threads",
        str(filt),
        "-threads",
        str(enc),
        "-f",
        "rawvideo",
        "-pix_fmt",
        ALPHA_PIX_FMT,
        "-",
    ]
    n = w * h * 2
    for buf in _frames_from(cmd, n, f"ffmpeg could not read {Path(path).name}", reuse=True):
        a = np.frombuffer(buf, "<u2").reshape(h, w)
        yield a.copy() if raw else np.divide(a, np.float32(65535), dtype=np.float32)


def write_alpha(
    path: Path,
    frames: Iterable[np.ndarray],
    size: tuple[int, int],
    fps: float,
    raw: bool = False,
    threads_: int | None = None,
) -> int:
    """Encode float 0..1 frames (or uint16 with ``raw``) as FFV1 gray16le at ``size`` (w, h); returns the frame count."""
    w, h = size
    r = fps_rational(fps)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", ALPHA_PIX_FMT, "-s", f"{w}x{h}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-", "-c:v", "ffv1", "-level", "3", "-g", "1"]
    cmd += ["-threads", str(threads(threads_)), "-pix_fmt", ALPHA_PIX_FMT, str(path)]
    proc = Pipe(cmd, stdin=True)
    n = 0
    assert proc.stdin is not None
    try:
        for a in frames:
            q = np.asarray(a, "<u2") if raw else np.rint(np.clip(a, 0.0, 1.0) * 65535.0).astype("<u2")
            if q.shape != (h, w):
                raise EngineError("failed", f"alpha frame is {q.shape[1]}x{q.shape[0]}, the file is {w}x{h}")
            try:
                proc.stdin.write(q.tobytes())
            except BrokenPipeError:
                break  # ffmpeg stopped: _finish reports why
            n += 1
    except BaseException:
        proc.abort()
        raise
    _finish_proc(proc, f"ffmpeg could not write {Path(path).name}")
    return n


def _frames_from(cmd: list[str], size: int, what: str, *, reuse: bool = False) -> Iterator[bytes | bytearray]:
    """Fixed-size raw frames from an ffmpeg pipe. A consumer that stops early kills ffmpeg quietly; a failed decode
    raises ``EngineError(failed)`` once the stream ends."""
    proc = Pipe(cmd, stdout=True)
    assert proc.stdout is not None
    try:
        if reuse:  # read_alpha copies or converts before yielding. RGB consumers retain views of their buffers.
            frame = bytearray(size)
            while proc.stdout.readinto(frame) == size:
                yield frame
        else:
            while len(buf := proc.stdout.read(size)) == size:
                yield buf
    except BaseException:
        proc.abort()
        raise
    _finish_proc(proc, what)


# what ffmpeg prints for ENOMEM, on every system
_NO_MEMORY = re.compile(r"Cannot allocate memory|Not enough memory|Error code: -12\b", re.I)


def _finish_proc(proc: Pipe, what: str) -> None:
    """Wait for the process (stderr went to a file, never a pipe); a failure raises with its stderr's tail."""
    code, err = proc.finish()
    if code != 0:
        kind = "oom" if _NO_MEMORY.search(err) else "failed"  # no memory left: another backend or computer may have some
        raise EngineError(kind, f"{what}: {err[-400:]}")


# ------------------------------------------------------------------------------------------------- shared pipeline
def decode_range(
    rush: Path,
    f0: int,
    f1: int,
    fps: float,
    threads_: int | None = None,
    *,
    tail_clone: int = TAIL_CLONE,
    size: tuple[int, int] | None = None,
) -> Iterator[np.ndarray]:
    """RGB frames ``[f0, f1)`` of ``rush`` conformed to ``fps``, at its display size, exactly as render cuts them.
    ``size`` (w, h): scaled to it inside the decode, so a model with a small input never sees full-size RGB frames.

    The conform (`rushes.media.cfr_filter`) runs on the rush's own timestamps from its start, so frame ``k`` is the one
    render's ``run_chain`` takes for index ``k`` (VFR sources and rate changes included): the input seek lands
    ``PREROLL_S`` before ``f0`` and ``setpts`` adds the seek back. Like render, ``tail_clone`` frames past the end of
    the rush are clones of its last frame; fewer frames come out only beyond that."""
    w, h = display_size(rush)
    seek, vf = conformed_read(rush, f0, fps, PREROLL_S, tail_clone)
    vf += f",tpad=stop_mode=clone:stop={max(0, int(tail_clone))},trim=start_pts={f0}:end_pts={f1},setpts=PTS-STARTPTS"
    if size is not None and tuple(size) != (w, h):
        w, h = size
        vf += f",scale={w}:{h}:flags=bilinear+accurate_rnd+full_chroma_int"
    from ..compute import split  # noqa: PLC0415

    dec, filt, enc = split((1, 1, 1), total=threads(threads_))
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", str(dec), *seek, *MEDIA_INPUT, "-i", str(rush)]
    cmd += ["-map", "0:v:0", "-an"]
    cmd += ["-filter_threads", str(filt), "-vf", vf, "-fps_mode", "passthrough", "-frames:v", str(f1 - f0)]
    cmd += ["-threads", str(enc), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        for buf in _frames_from(cmd, w * h * 3, f"ffmpeg could not decode {Path(rush).name}"):
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    except EngineError as e:
        raise EngineError("bad_input", e.message) from None


def luma(rgb: np.ndarray) -> np.ndarray:
    return (rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)) / np.float32(255)


def luma_lo(rgb: np.ndarray, lo_shape: tuple[int, int], band: int = 32) -> np.ndarray:
    """The frame's luma at the low resolution: ``_block_mean(_luma_rgb(rgb), lo_shape)``, computed in bands of rows
    that stay in the CPU cache, without keeping the full-resolution luma (the 4K frame as float32 is 33 MB). The block
    mean adds each band's samples in the same order as the whole-frame one, so the result is bit-identical."""
    from ..picture.alpha import _block_mean, _luma_rgb  # noqa: PLC0415

    H, W = rgb.shape[:2]
    lh, lw = lo_shape
    fh, fw = H // lh, W // lw
    if not (fh >= 1 and fw >= 1 and (H, W) == (lh * fh, lw * fw)):
        if fh < 2 or fw < 2:
            return _block_mean(_luma_rgb(rgb), lo_shape)
        # Fractional scale uses corner-aligned bilinear interpolation. Convert only
        # its four RGB taps, retaining _resize's horizontal then vertical arithmetic.
        from ..picture.alpha import _axis_weights  # noqa: PLC0415

        r0, r1, rw = _axis_weights(H, lh)
        c0, c1, cw = _axis_weights(W, lw)
        pixels = rgb.reshape(-1, 3)

        def horizontal(rows: np.ndarray) -> np.ndarray:
            start = rows[:, None] * W
            left = _luma_rgb(np.take(pixels, start + c0, axis=0))
            right = _luma_rgb(np.take(pixels, start + c1, axis=0))
            return left + (right - left) * cw

        top = horizontal(r0)
        return top + (horizontal(r1) - top) * rw[:, None]
    step = max(1, band // fh) * fh
    g = np.empty(lo_shape, np.float32)
    for r in range(0, H, step):
        yb = _luma_rgb(rgb[r : r + step])
        g[r // fh : (r + len(yb)) // fh] = _block_mean(yb, (len(yb) // fh, lw))
    return g


def resize(a: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Bilinear resize of a float HxW map to ``size`` (w, h)."""
    from PIL import Image  # noqa: PLC0415

    if (a.shape[1], a.shape[0]) == size:
        return np.asarray(a, np.float32)
    return np.asarray(Image.fromarray(np.asarray(a, np.float32), "F").resize(size, Image.BILINEAR), np.float32)


def low_size(src: tuple[int, int], width: int) -> tuple[int, int]:
    """The low-resolution matte size: ``width`` px wide at most, the source's aspect ratio."""
    w = max(2, min(int(width), src[0]))
    return w, max(2, round(w * src[1] / src[0]))


Infer = Callable[[np.ndarray], np.ndarray]


@dataclass(frozen=True)
class Model:
    """An engine's inference in three steps, so the model never waits for the CPU: ``pre`` (thread-safe; e.g.
    normalisation) and ``post`` (thread-safe; e.g. a sigmoid) run on a thread pool, ``run`` (one frame at a time, in
    order: the ONNX session or a segmenter) on its own thread. ``post(run(pre(x)))`` is the plain ``Infer``."""

    run: Callable[[np.ndarray], object]
    pre: Callable[[np.ndarray], object] = lambda x: x
    post: Callable[[object], np.ndarray] = lambda y: y  # type: ignore[assignment,return-value]
    parallel: int = 1  # ``run`` may be called from this many threads at once (CPU models with one instance each)
    batch: Callable[[list[object]], list[object]] | None = None  # one model call for an ordered frame batch
    frame_mib: float = 0.0  # device memory one more frame in a batch costs (0: unknown, the batch is not planned)
    vram_limit_mib: int | None = None  # the CUDA provider arena ceiling chosen when the session was created
    hold: Callable[[bool], None] | None = None  # before a call: True when another follows at once (keep GPU memory)


def _model(infer: Infer | Model) -> Model:
    return infer if isinstance(infer, Model) else Model(run=infer)


InSize = Callable[[int, int], tuple[int, int]]  # the source (W, H) -> the frame size the model is given


def prep(rgb: np.ndarray, size: tuple[int, int] | None) -> np.ndarray:
    """The frame a model is given: ``rgb`` resized (PIL bilinear) to ``size`` (w, h), unchanged when None or equal."""
    from PIL import Image  # noqa: PLC0415

    if size is None or (rgb.shape[1], rgb.shape[0]) == tuple(size):
        return rgb
    return np.asarray(Image.fromarray(rgb).resize(tuple(size), Image.BILINEAR))


@dataclass(frozen=True)
class MatteLowReq:
    """The remote half of a matte (protocol 3): ``proxy`` is an FFV1 RGB file of the frames the model is given (made by
    the client with `prep`, lossless), in order; the worker infers each and returns the low-resolution alpha
    (``width`` x ``height``, quantised to 16 bits). ``batch`` is the inference width the client asks for (0 is the
    worker default); the worker may run narrower calls to fit free device memory. It is not part of the cache key. The client lifts the result
    onto its own full-resolution frames."""

    proxy: Path
    width: int
    height: int
    fps: float
    batch: int = 0  # protocol 3: effective width fixed by the client; 0 uses the worker default


@dataclass(frozen=True)
class MatteLowRes:
    alpha: Path
    frames: int


@dataclass(frozen=True)
class MatteLowBatchReq:
    """Protocol 3: several tiny proxy pieces carried by one worker job, in client order."""

    requests: list[MatteLowReq]


@dataclass(frozen=True)
class MatteLowBatchRes:
    """The per-piece low mattes from a `MatteLowBatchReq`, in the same order."""

    results: list[MatteLowRes]


class Timings:
    """Seconds per stage of one piece (CPU time summed over threads for pooled stages), for the profile log line."""

    ORDER = ("decode", "luma", "resize", "proxy", "upload", "infer", "lift", "download", "upsample", "temporal",
             "feather", "encode")  # fmt: skip

    def __init__(self) -> None:
        import threading  # noqa: PLC0415

        self.d: dict[str, float] = {}
        self.c: dict[str, float] = {}  # CPU seconds of the threads that ran a stage (load-independent; not ffmpeg's)
        self.bytes: dict[str, int] = {}
        self.note = ""
        self.frames: int | None = None  # local-only hint for protocol-3 tiny-piece batching
        self._lock = threading.Lock()

    def add(self, k: str, dt: float, cpu: float | None = None) -> None:
        with self._lock:
            self.d[k] = self.d.get(k, 0.0) + dt
            if cpu is not None:
                self.c[k] = self.c.get(k, 0.0) + cpu

    def span(self, k: str):  # noqa: ANN201 - a context manager
        """Time a stage's step on this thread: wall and this thread's CPU seconds."""
        import contextlib  # noqa: PLC0415
        import time  # noqa: PLC0415

        @contextlib.contextmanager
        def cm():  # noqa: ANN202
            w, c = time.perf_counter(), time.thread_time()
            try:
                yield
            finally:
                self.add(k, time.perf_counter() - w, time.thread_time() - c)

        return cm()

    def line(self, frames: int, wall: float) -> str:
        keys = [k for k in self.ORDER if k in self.d] + sorted(k for k in self.d if k not in self.ORDER)
        parts = [f"{k} {self.d[k]:.2f}s" for k in keys]
        parts += [f"{k} {v / 1e6:.1f} MB" for k, v in self.bytes.items()]
        fps = frames / wall if wall > 0 else 0.0
        note = f" ({self.note})" if self.note else ""
        cpu = ""
        if self.c and frames:
            ck = [k for k in keys if k in self.c]
            cpu = "; cpu ms/frame: " + ", ".join(f"{k} {1000 * self.c[k] / frames:.1f}" for k in ck)
        return f"timings for {frames} frames: wall {wall:.2f}s = {fps:.1f} fps; " + ", ".join(parts) + cpu + note


MATTE_FRAME_BUDGET = 384 * 2**20  # default bytes of frames all of a matte's queues may hold together
MIN_FRAMES = 9  # the smallest pipeline: one frame in each queue, the decoder's and the post-processing's own
# Best edge makes its local model calls on the stage thread. A native call can register its own stop hook.
INFERENCE_HOOKS: contextvars.ContextVar[tuple[set, Callable[[], bool]] | None] = contextvars.ContextVar(
    "rushes_matte_hooks", default=None
)
_FRAME_BUDGET: contextvars.ContextVar[int | None] = contextvars.ContextVar("rushes_matte_frame_budget", default=None)
_FRAME_POOL: contextvars.ContextVar[ThreadPoolExecutor | None] = contextvars.ContextVar("rushes_matte_pool", default=None)


def _frame_pool(n: int) -> contextlib.AbstractContextManager[ThreadPoolExecutor]:
    """Borrow the stage pool, or own a temporary one for standalone calls."""
    pool = _FRAME_POOL.get()
    return contextlib.nullcontext(pool) if pool is not None else ThreadPoolExecutor(n, thread_name_prefix="rushes-matte")


def matte_budget() -> int:
    """Bytes of frames a matte's queues may hold together: ``RUSHES_MATTE_BUDGET_MB``, else `MATTE_FRAME_BUDGET`."""
    import os  # noqa: PLC0415

    try:
        mb = float(os.environ.get("RUSHES_MATTE_BUDGET_MB") or 0)
    except ValueError:
        mb = 0.0
    budget = int(mb * 2**20) if mb > 0 else MATTE_FRAME_BUDGET
    limit = _FRAME_BUDGET.get()
    return min(budget, limit) if limit is not None else budget


@contextlib.contextmanager
def frame_budget(limit: int, pool: ThreadPoolExecutor | None = None) -> Iterator[None]:
    """Limit `matte_budget` in this piece task so concurrent client pipelines share one aggregate byte budget."""
    shared = _FRAME_POOL.set(pool)
    token = _FRAME_BUDGET.set(max(1, int(limit)))
    try:
        yield
    finally:
        _FRAME_BUDGET.reset(token)
        _FRAME_POOL.reset(shared)


@dataclass(frozen=True)
class Plan:
    """Queue depths of one matte, in frames: ``decode`` (decoded, waiting), ``ahead`` (being prepared), ``parallel``
    (models running at once, each with one waiting), ``lift``, ``post`` (waiting for the tiled post-processing)."""

    decode: int
    ahead: int
    parallel: int
    lift: int
    post: int
    budget: int = MATTE_FRAME_BUDGET  # the bytes of frames it was sized for
    raised: bool = False  # the budget was raised to the smallest pipeline for this size (`_plan`)
    blend: int = 0  # working space in RGB frame equivalents

    @property
    def frames(self) -> int:
        """Full-resolution frames alive at most: the queues, the one the decoder holds, the one being post-processed
        and the previous one the temporal filter keeps. Not counted: up to `rushes.picture.dropout.REACH` more (100 MB
        at 4K) that `recovered` holds only while it judges a frame whose subject just shrank, or
        `rushes.picture.pockets.AHEAD` (375 MB) where a half see-through patch begins."""
        return self.decode + 1 + self.ahead + self.parallel + 1 + self.lift + self.post + 2 + self.blend


def _plan(W: int, H: int, parallel: int, nthreads: int, *, best: bool = False) -> Plan:
    """Queue depths that keep every frame in flight within `matte_budget` (a 4K RGB frame is 25 MB: 16 of them at the
    default): the smallest pipeline (`MIN_FRAMES`) first, then more models in parallel, two-deep queues, and the
    preparation's look-ahead up to the threads + 2 that keep the pool busy. A size whose smallest pipeline does not
    fit (8K at the default) gets exactly that pipeline's bytes as its budget when they fit a quarter of the free
    memory (`rushes.hardware.mem_headroom_bytes`: MemAvailable, or the cgroup's headroom); only otherwise is it
    refused."""
    from .. import hardware  # noqa: PLC0415

    frame = max(1, W * H * 3)
    budget = matte_budget()
    raised = False
    # Three full-size float planes (four RGB frames), plus crop work, small predictions and filter strips.
    blend = 7 if best else 0
    if budget // frame < MIN_FRAMES + blend:  # the smallest pipeline, if memory allows
        need = (MIN_FRAMES + blend) * frame
        safe = hardware.mem_headroom_bytes() // 4
        if need > safe:
            raise EngineError(
                "bad_input",
                f"a {W}x{H} matte needs at least {need / 2**20:.0f} MiB of frames in flight, more than the "
                f"{budget / 2**20:.0f} MiB budget and a quarter of the free memory ({safe / 2**20:.0f} MiB)",
                fix="free memory, or set RUSHES_MATTE_BUDGET_MB higher on a machine that has it",
            )
        budget, raised = need, True
    cap = budget // frame
    d = {"decode": 1, "ahead": 1, "parallel": 1, "lift": 1, "post": 1}
    if best:  # finish a picture's close-ups before feeding another to the model
        return Plan(**d, budget=budget, raised=raised, blend=blend)
    spare = cap - MIN_FRAMES
    for key, top in (("parallel", max(1, parallel)), ("decode", 2), ("lift", 2), ("post", 2), ("ahead", nthreads + 2)):
        add = max(0, min(spare, top - d[key]))
        d[key] += add
        spare -= add
    return Plan(**d, budget=budget, raised=raised)


def threads(configured: int | None = None) -> int:
    """Threads for matte per-frame work, capped by affinity and cgroup quota."""
    import os  # noqa: PLC0415

    from ..compute import thread_count  # noqa: PLC0415

    try:
        n = int(os.environ.get("RUSHES_MATTE_THREADS") or 0) if not configured else int(configured)
    except ValueError:
        n = 0
    return thread_count(n)


def _timed(it: Iterable, t: Timings, key: str) -> Iterator:
    import time  # noqa: PLC0415

    it = iter(it)
    while True:
        t0 = time.perf_counter()
        try:
            x = next(it)
        except StopIteration:
            return
        t.add(key, time.perf_counter() - t0)
        yield x


def prefetch(it: Iterable, ahead: int) -> Iterator:
    """``it`` produced on its own thread, at most ``ahead`` items in advance; its exceptions are raised here. A consumer
    that stops early stops the producer (and closes ``it``)."""
    import queue  # noqa: PLC0415
    import threading  # noqa: PLC0415

    q: queue.Queue = queue.Queue(maxsize=max(1, ahead))
    stop = threading.Event()
    end = object()

    def put(x: object) -> bool:
        while not stop.is_set():
            try:
                q.put(x, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def run() -> None:
        src = iter(it)
        try:
            for x in src:
                if not put((None, x)):
                    break
            put((None, end))
        except BaseException as e:  # noqa: BLE001 - handed to the consumer
            put((e, None))
        finally:
            close = getattr(src, "close", None)
            if callable(close):
                close()

    th = threading.Thread(target=run, daemon=True, name="rushes-matte-prefetch")
    th.start()
    try:
        while True:
            err, x = q.get()
            if err is not None:
                raise err
            if x is end:
                return
            yield x
    finally:
        stop.set()
        th.join(timeout=30)


def omap(pool, fn: Callable, it: Iterable, ahead: int) -> Iterator:  # noqa: ANN001
    """``map(fn, it)`` on ``pool``, in order, at most ``ahead`` items in flight."""
    from collections import deque  # noqa: PLC0415

    pending: deque = deque()
    try:
        for x in it:
            pending.append(pool.submit(fn, x))
            if len(pending) >= ahead:
                yield pending.popleft().result()
        while pending:
            yield pending.popleft().result()
    finally:
        for f in pending:
            f.cancel()


def _quant_lo(a: np.ndarray) -> np.ndarray:
    """A low-resolution alpha on the 16-bit grid it crosses the wire on (local and remote runs agree exactly)."""
    return np.rint(np.clip(a, 0.0, 1.0) * 65535.0).astype("<u2")


def _lift(model: Model, lo: tuple[int, int]) -> Callable[[object], np.ndarray]:
    def lift(y: object) -> np.ndarray:
        return _quant_lo(resize(model.post(y), lo))

    return lift


def _flow_reconstruct(
    previous: np.ndarray,
    following: np.ndarray,
    previous_luma: np.ndarray,
    luma_: np.ndarray,
    following_luma: np.ndarray,
    weight: float,
    dis: object | None = None,
) -> tuple[np.ndarray, float]:
    """Warp neighbouring low-resolution alphas into one frame and blend them by temporal distance.

    DIS is asked for target-to-neighbour flow, which is directly usable as a remap from each neighbour into target
    coordinates. Returns the blend and a disagreement score in units of the refine limit (above 1: infer the frame):
    the larger of (a) the share of the subject's pixels (either warped alpha >= 0.5) whose two warped alphas lie
    farther apart than `WARP_DISAGREEMENT`, over `WARP_DISAGREEMENT_SHARE`, and (b) the largest connected region of
    such pixels after an opening of `WARP_OPEN_PX` (a moving edge disagrees in a thin band, an object present in one
    key only in a solid blob), as a share of the frame over `WARP_BLOB_SHARE`; and (c) half see-through pockets inside
    the subject over `WARP_POCKET_SHARE`: two keys that nearly agree can still blend to a small hole in a moving hand,
    where the model itself sees none (#301). Counted against the whole frame, a hand
    that appears between two keyframes (4.96 % of a 4K frame, 16 % of the subject) passed; counted against the
    subject, a hand a few % of a large subject still passed in a reviewed fixture, and the blend drew it at half opacity.
    """
    try:
        import cv2  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError as e:
        raise EngineError("unavailable", "matte stride reconstruction needs OpenCV DIS (install the matte extra)") from e

    if dis is None:
        cv2.setNumThreads(1)
        dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
    target = np.ascontiguousarray(np.rint(np.clip(luma_, 0.0, 1.0) * 255.0).astype(np.uint8))
    h, w = target.shape
    yy, xx = np.mgrid[:h, :w].astype(np.float32)

    def warped(alpha: np.ndarray, source_luma: np.ndarray) -> np.ndarray:
        source = np.ascontiguousarray(np.rint(np.clip(source_luma, 0.0, 1.0) * 255.0).astype(np.uint8))
        flow = dis.calc(target, source, None)  # type: ignore[attr-defined]
        return cv2.remap(
            np.asarray(alpha, np.float32) / np.float32(65535),
            xx + flow[..., 0],
            yy + flow[..., 1],
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )

    a, b = warped(previous, previous_luma), warped(following, following_luma)
    mask = np.abs(a - b) > WARP_DISAGREEMENT
    differ = np.count_nonzero(mask)
    score = 0.0
    if differ:
        from scipy import ndimage as ndi  # noqa: PLC0415

        subject = np.count_nonzero((a >= 0.5) | (b >= 0.5))
        score = float(differ) / max(subject, 1) / WARP_DISAGREEMENT_SHARE
        solid = ndi.binary_opening(mask, iterations=max(1, round(WARP_OPEN_PX * w / 1024)))
        if solid.any():
            labels, n = ndi.label(solid)
            largest = int(np.bincount(labels.ravel())[1:].max()) if n else 0
            score = max(score, largest / mask.size / WARP_BLOB_SHARE)
    blend = (1.0 - weight) * a + weight * b
    if score <= 1.0:
        score = max(score, _pocket_share(blend) / WARP_POCKET_SHARE)
    return _quant_lo(blend), score


def _pocket_share(alpha: np.ndarray) -> float:
    """Half see-through pixels enclosed by the subject, as a share of the subject. An enclosed region with a clear core
    (the room seen through a bent arm) is a real opening and does not count."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    from ..picture.alpha_health import CLEAR_ALPHA, soft_components  # noqa: PLC0415

    labels, opening = soft_components(alpha, max(1.0, 0.015 * min(alpha.shape)))
    if len(opening) < 2:
        return 0.0
    index = np.arange(1, len(opening))
    pocket = ~opening[1:] & (ndi.minimum(alpha, labels, index) >= CLEAR_ALPHA)
    sizes = np.bincount(labels.ravel(), minlength=len(opening))[1:]
    return float(sizes[pocket].sum()) / max(1, np.count_nonzero(alpha >= 0.5))


def _dis_flow() -> object:
    try:
        import cv2  # type: ignore[import-not-found]  # noqa: PLC0415
    except ImportError as e:
        raise EngineError("unavailable", "matte stride reconstruction needs OpenCV DIS (install the matte extra)") from e
    cv2.setNumThreads(1)
    return cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)


def _keyframes(frames: int, stride: int) -> list[int]:
    """Scheduled inference frames, always including both ends of a non-empty range."""
    if frames <= 0:
        return []
    out = list(range(0, frames, max(1, int(stride))))
    if out[-1] != frames - 1:
        out.append(frames - 1)
    return out


def _geometry(req: MatteReq, ctx: EngineCtx, work_width: int) -> tuple[int, int, tuple[int, int], int, float, float]:
    if req.f1 <= req.f0 or req.f0 < 0:
        raise EngineError("bad_input", f"bad range {req.f0}..{req.f1}")
    W, H = display_size(req.rush)
    lo = low_size((W, H), work_width)
    r = max(2, round(lo[0] / GUIDED_R_DIV))
    px = FEATHER_PX_AT_1080P * W / 1920.0
    strength = float(ctx.params.get("temporal", TEMPORAL["temporal"]["default"]))
    return W, H, lo, r, px, strength


def _finish(
    req: MatteReq,
    ctx: EngineCtx,
    work_width: int,
    lows: Callable[[object, Timings], Iterable[tuple]],
    t: Timings,
    t0: float,
    post_ahead: int = 2,
    pool_threads: int | None = None,
    encode_threads: int | None = None,
    crops: Crops | None = None,
) -> MatteRes:
    """Lift, smooth, feather and encode the low-resolution alphas ``lows(pool, t)`` yields as ``(alpha_u16, frame RGB,
    luma_lo)`` per frame, in order."""
    import time  # noqa: PLC0415

    from ..picture.alpha import MattePost  # noqa: PLC0415

    W, H, lo, r, px, strength = _geometry(req, ctx, work_width)
    n_thr = threads(pool_threads or ctx.threads)
    out = ctx.scratch / "alpha.mkv"
    with _frame_pool(n_thr) as pool:
        shape = (H, W) if crops else (lo[1], lo[0])
        post = MattePost((H, W), shape, r, GUIDED_EPS, strength, px, pool, timings=t.d, chunks=2 * n_thr, near=FILL_NEAR, cpu=t.c)

        def prepared(item: tuple) -> tuple:
            a16, y, g = item
            with t.span("lo"):
                pre = post.prepare(a16.astype(np.float32) / np.float32(65535), g)
            return y, pre

        restored: list[int] = []
        settled: list[int] = []
        undecided: list[int] = []

        def pushed() -> Iterator[tuple[np.ndarray, np.ndarray]]:
            whole = recovered(lows(pool, t), lambda i, _found: restored.append(i), settled.append, undecided.append)
            if crops is not None:
                from ..picture.best_edge import BestEdge  # noqa: PLC0415

                edge = BestEdge(H, W)
                stride = max(1, min(3, int(req.stride)))
                for i, (a16, y, g) in enumerate(whole):
                    reset = i == req.temporal_reset
                    if reset or not strength:
                        edge.previous.clear()
                    with t.span("edge"):
                        a = edge.refine(
                            y,
                            a16,
                            crops,
                            lambda: _cancelled(ctx),
                            guide=g if stride > 1 and strength else None,
                            refresh=reset or i % stride == 0,
                        )
                    _cancelled(ctx)
                    q = post.push_guided(a, y, reset=reset)
                    del a
                    yield q, y
                return
            for i, (y, pre) in enumerate(omap(pool, prepared, whole, post_ahead)):
                yield post.push(None, y, prepared=pre, reset=i == req.temporal_reset), y  # type: ignore[arg-type]

        def unstranded(item: tuple) -> tuple:
            q, y = item
            with t.span("strands"):
                return drop_strands(q, y), y  # ghost lines the picture shows as background (issue 179)

        def frames() -> Iterator[tuple[np.ndarray, np.ndarray]]:
            yield from omap(pool, unstranded, pushed(), post_ahead)

        def written() -> Iterator[np.ndarray]:
            it = frames() if crops is not None else prefetch(frames(), 2)
            done = 0
            while True:
                s = time.perf_counter()
                try:
                    q, y = next(it)
                except StopIteration:
                    return
                t.add("wait", time.perf_counter() - s)
                done += 1
                tick(done, image=y, alpha=q)  # consumer thread keeps the open Events.piece context
                if crops is not None:
                    _cancelled(ctx)
                yield q

        s = time.perf_counter()
        gen = written()
        try:
            n = write_alpha(out, gen, (W, H), req.fps, raw=True, threads_=encode_threads)
        finally:
            gen.close()
        t.add("encode", time.perf_counter() - s - t.d.get("wait", 0.0))
        t.d.pop("wait", None)
    if n == 0:
        raise EngineError("bad_input", f"{Path(req.rush).name} has no frames in {req.f0}..{req.f1}")
    wall = time.perf_counter() - t0
    ctx.log(f"{n} frames {req.f0}..{req.f0 + n} at {W}x{H} (low-res {lo[0]}x{lo[1]}, temporal {strength:g})")
    if post.tiles:
        tile_note = f"{100.0 * post.computed / post.tiles:.0f} % of tiles computed, {n_thr} threads"
        t.note = f"{t.note}; {tile_note}" if t.note else tile_note
    if restored:
        ctx.log(f"restored a part of the subject the model dropped on {len(restored)} frame(s): "
                + ", ".join(str(req.f0 + i) for i in restored[:20]) + (" ..." if len(restored) > 20 else ""))  # fmt: skip
    if undecided:
        ctx.log("Some patches were unclear, so they were left unchanged.")
    if settled:
        ctx.log(f"settled a half see-through patch on {len(settled)} frame(s): "
                + ", ".join(str(req.f0 + i) for i in settled[:20]) + (" ..." if len(settled) > 20 else ""))  # fmt: skip
    ctx.log(t.line(n, wall))
    if ctx.take is not None and ctx.params.get("model"):
        from ..edge_timing import record  # noqa: PLC0415

        record(ctx, req, W, H, n, wall, t.d.get("edge"))
    return MatteRes(alpha=out, frames=n)


def finish_low(req: MatteReq, ctx: EngineCtx, low: Path, work_width: int, temporal: float) -> MatteRes:
    """The full-size alpha of ``req`` from its finished low-resolution one ``low`` (the last half of `_remote_piece`)."""
    from dataclasses import replace  # noqa: PLC0415

    from ..compute import split  # noqa: PLC0415

    t0, t = time.perf_counter(), Timings()
    ctx = replace(ctx, params={**ctx.params, "temporal": temporal})
    W, H, lo, *_ = _geometry(req, ctx, work_width)
    if req.f1 - req.f0 > MAX_LOW_FRAMES:
        raise EngineError("bad_input", f"matte finish exceeds {MAX_LOW_FRAMES} frames")
    _check_low(MatteLowReq(low, *lo, req.fps), None)
    vs = video_stream(probe_media(low))
    if not vs or (int(vs["width"]), int(vs["height"])) != lo:
        raise EngineError("bad_input", f"expected a {lo[0]}x{lo[1]} low-resolution alpha")
    pool_threads, decode_threads, alpha_threads, encode_threads = split((3, 1, 1, 1), total=threads(ctx.threads))
    plan = _plan(W, H, 1, pool_threads)

    def lows(pool, t: Timings) -> Iterator[tuple]:  # noqa: ANN001
        decoded = prefetch(
            _timed(decode_range(req.rush, req.f0, req.f1, req.fps, decode_threads, tail_clone=req.tail_clone), t, "decode"),
            plan.decode,
        )
        alphas = read_alpha(low, raw=True, threads_=alpha_threads)
        try:
            for (y, g, _), a in zip(omap(pool, _luma_task(lo, None, t), decoded, plan.ahead), alphas):
                yield a, y, g
        finally:
            alphas.close()

    return _finish(req, ctx, work_width, lows, t, t0, plan.post, pool_threads=pool_threads, encode_threads=encode_threads)


def _luma_task(lo: tuple[int, int], in_size: tuple[int, int] | None, t: Timings, pre: Callable | None = None):  # noqa: ANN202
    """Per decoded frame, on the pool: (the frame, its luma at the low resolution, the model's input or None)."""

    def task(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, object]:
        with t.span("luma"):
            g = luma_lo(rgb, (lo[1], lo[0]))
        x = None
        if pre is not None:
            with t.span("resize"):
                x = pre(prep(rgb, in_size))
        return rgb, g, x  # the full-resolution luma is computed per tile, only where needed (`MattePost`)

    return task


def run_matte(req: MatteReq, ctx: EngineCtx, infer: Infer | Model, work_width: int, in_size: InSize | None = None) -> MatteRes:
    """Decode ``req``'s range, infer a low-resolution alpha per frame, then upsample, smooth, feather, encode.

    ``infer`` gets each frame resized to ``in_size(W, H)`` (`prep`; the full frame without ``in_size``) and returns an
    alpha of any size, 0..1; it is resized to ``work_width`` px wide (the source aspect ratio), so an engine whose model
    squashes the frame to a square gets its aspect back here, and put on the 16-bit grid (`_quant_lo`). A `Model`
    splits ``infer`` so its CPU steps run on the pool while the model runs. Decode, preparation, inference and the
    tiled post-processing (`rushes.picture.alpha.MattePost`) run concurrently; per-stage timings are logged."""
    import time  # noqa: PLC0415

    t0 = time.perf_counter()
    t = Timings()
    W, H, lo, *_ = _geometry(req, ctx, work_width)
    model = _model(infer)
    size = in_size(W, H) if in_size else None
    from ..compute import split  # noqa: PLC0415

    pool_threads, decode_threads, encode_threads = split((3, 1, 1), total=threads(ctx.threads))
    best = ctx.params.get("edge") == "best"
    plan = _plan(W, H, model.parallel, pool_threads, best=best)
    if plan.raised:
        ctx.log(f"warning: a {W}x{H} matte does not fit the {matte_budget() / 2**20:.0f} MiB frame budget; "
                f"using {plan.budget / 2**20:.0f} MiB (the smallest pipeline) for this run")  # fmt: skip

    stride = max(1, min(3, int(req.stride)))
    telemetry_lock = threading.Lock()
    last_telemetry: float | None = None

    def model_run(x: object) -> object:
        """The plain one-frame call also emits batch telemetry; long local jobs limit it to once per 20 seconds."""
        nonlocal last_telemetry
        _cancelled(ctx)
        c0 = _clock()
        out = model.run(x)
        _cancelled(ctx)
        c1 = _clock()
        with telemetry_lock:
            if last_telemetry is None or c1 - last_telemetry >= 20.0:
                _log_batch_call(ctx, model, 1, lo, c1 - c0)
                last_telemetry = c1
        return out

    def crops(views: list[np.ndarray]) -> Iterator[np.ndarray]:
        # The same session, on the same thread as the whole frames. Never queue a frame of model inputs.
        for view in views:
            _cancelled(ctx)
            x = model.pre(prep(view, size))
            yield _quant_lo(model.post(model_run(x)))

    def lows(pool, t: Timings) -> Iterator[tuple]:  # noqa: ANN001
        task = _luma_task(lo, size, t, None if stride > 1 else model.pre)
        decoded = prefetch(
            _timed(decode_range(req.rush, req.f0, req.f1, req.fps, decode_threads, tail_clone=req.tail_clone), t, "decode"),
            plan.decode,
        )
        pres = omap(pool, task, decoded, plan.ahead)

        def one(item: tuple) -> tuple:
            y, g, x = item
            with t.span("infer"):
                out = model_run(x)
            return out, y, g

        if stride > 1:
            dis = _dis_flow()
            inferred = refined = total = 0

            def model_input(y: np.ndarray, x: object | None) -> object:
                if x is not None:
                    return x
                with t.span("resize"):
                    return model.pre(prep(y, size))

            def key(item: tuple[int, tuple]) -> tuple[int, np.ndarray, np.ndarray, object, np.ndarray]:
                nonlocal inferred
                i, (y, g, x) = item
                x = model_input(y, x)
                with t.span("infer"):
                    out = model_run(x)
                with t.span("lift"):
                    alpha = _lift(model, lo)(out)
                inferred += 1
                return i, y, g, x, alpha

            def gap(
                left: tuple[int, np.ndarray, np.ndarray, object, np.ndarray],
                middle: list[tuple[int, np.ndarray, np.ndarray, object]],
                right: tuple[int, np.ndarray, np.ndarray, object, np.ndarray],
            ) -> Iterator[tuple]:
                nonlocal inferred, refined
                yield left[4], left[1], left[2]
                width = right[0] - left[0]
                for i, y, g, x in middle:
                    with t.span("flow"):
                        alpha, disagreement = _flow_reconstruct(
                            left[4], right[4], left[2], g, right[2], (i - left[0]) / width, dis
                        )
                    if disagreement > 1.0:
                        x = model_input(y, x)
                        with t.span("infer"):
                            out = model_run(x)
                        with t.span("lift"):
                            alpha = _lift(model, lo)(out)
                        inferred += 1
                        refined += 1
                    yield alpha, y, g

            source = enumerate(pres)
            first = next(source, None)
            if first is None:
                return
            left = key(first)
            middle: list[tuple[int, np.ndarray, np.ndarray, object]] = []
            for item in source:
                total = item[0] + 1
                if item[0] % stride:
                    middle.append((item[0], *item[1]))
                    continue
                right = key(item)
                yield from gap(left, middle, right)
                left, middle = right, []
            if middle:
                right_item = middle.pop()
                right = key((right_item[0], right_item[1:]))
                yield from gap(left, middle, right)
                left = right
            yield left[4], left[1], left[2]
            total = max(total, left[0] + 1)
            t.note = f"stride {stride}, inferred {inferred}/{total}, adaptive {refined}"
            return

        fed = _timed(pres, t, "starved")  # time the model waits for its next input (0 when infer is the wall)

        def ran() -> Iterator[tuple]:
            if plan.parallel <= 1:
                for item in fed:
                    yield one(item)
                return
            with ThreadPoolExecutor(plan.parallel, thread_name_prefix="rushes-matte-infer") as ipool:
                yield from omap(ipool, one, fed, plan.parallel + 1)

        lift = _lift(model, lo)

        def lifted(item: tuple) -> tuple:
            with t.span("lift"):
                a = lift(item[0])
            return a, item[1], item[2]

        yield from omap(pool, lifted, ran(), plan.lift)

    return _finish(
        req,
        ctx,
        work_width,
        lows,
        t,
        t0,
        plan.post,
        pool_threads=pool_threads,
        encode_threads=encode_threads,
        crops=crops if best else None,
    )


# ------------------------------------------------------------------------------------------------- remote split
def write_rgb(path: Path, frames: Iterable[np.ndarray], fps: float, threads_: int | None = None) -> tuple[int, tuple[int, int]]:
    """Encode RGB uint8 frames losslessly (FFV1); returns (frames, (w, h)). Decoding gives the same bytes back."""
    it = iter(frames)
    first = next(it, None)
    if first is None:
        return 0, (0, 0)
    h, w = first.shape[:2]
    r = fps_rational(fps)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-", "-c:v", "ffv1", "-level", "3", "-g", "1"]
    cmd += ["-slices", "4", "-threads", str(threads(threads_)), "-pix_fmt", "gbrp", str(path)]
    proc = Pipe(cmd, stdin=True)
    n = 0
    assert proc.stdin is not None
    try:
        for f in itertools.chain([first], it):
            if f.shape != (h, w, 3):
                raise EngineError("failed", f"proxy frame is {f.shape[1]}x{f.shape[0]}, the file is {w}x{h}")
            try:
                proc.stdin.write(np.ascontiguousarray(f, np.uint8).tobytes())
            except BrokenPipeError:
                break
            n += 1
    except BaseException:
        proc.abort()
        raise
    _finish_proc(proc, f"ffmpeg could not write {Path(path).name}")
    return n, (w, h)


def read_rgb(path: Path, threads_: int | None = None) -> Iterator[np.ndarray]:
    """Frames of an RGB file (a `write_rgb` proxy) as uint8 HxWx3, in stored order."""
    vs = video_stream(probe_media(path))
    if vs is None:
        raise EngineError("bad_input", f"{Path(path).name} has no video stream")
    w, h = int(vs["width"]), int(vs["height"])
    from ..compute import split  # noqa: PLC0415

    dec, filt, enc = split((1, 1, 1), total=threads(threads_))
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", str(dec), *MEDIA_INPUT, "-i", str(path), "-map", "0:v:0"]
    cmd += ["-filter_threads", str(filt), "-threads", str(enc), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    for buf in _frames_from(cmd, w * h * 3, f"ffmpeg could not read {Path(path).name}"):
        yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)


MAX_LOW_FRAMES = 100_000  # frames one protocol-2 request may carry (about 55 min at 30 fps; pieces are seconds long)
MAX_LO_ASPECT = 8  # the low-resolution alpha's height may be at most this many times its width
MAX_LO_PIXELS = 2048 * 4096  # and at most this many pixels (16 MiB a frame as uint16; hr-matting's 9:16 is 7.5 M)


@dataclass(frozen=True)
class LowBytes:
    """Bytes one frame takes in each queue of the worker's half (BiRefNet-shaped: an S x S RGB proxy frame, the model's
    float32 3 x S x S input, its S x S float32 output, the alpha as float and uint16)."""

    rgb: int
    pre: int
    lift: int
    out: int

    @property
    def frame(self) -> int:
        """One frame's working set through every stage."""
        return self.rgb + self.pre + self.lift + self.out


def _low_bytes(side: int, lo_px: int) -> LowBytes:
    sq = side * side
    return LowBytes(rgb=3 * sq, pre=12 * sq, lift=4 * sq + 6 * lo_px, out=2 * lo_px)


def _low_depths(b: LowBytes, nthreads: int, budget: int) -> tuple[int, int, int, int]:
    """Queue depths for an already validated byte budget."""
    fixed = b.rgb + b.pre + b.lift + b.out

    def used(d: int, a: int, li: int, o: int) -> int:
        return fixed + d * b.rgb + a * b.pre + li * b.lift + o * b.out

    q = [1, 1, 1, 1]
    if used(*q) > budget:
        return q[0], q[1], q[2], q[3]
    grown = True
    while grown:
        grown = False
        for i, top in ((1, nthreads + 2), (2, nthreads + 2), (0, 2), (3, 2)):
            if q[i] < top and used(*[v + (k == i) for k, v in enumerate(q)]) <= budget:
                q[i] += 1
                grown = True
    return q[0], q[1], q[2], q[3]


def _low_plan(b: LowBytes, nthreads: int) -> tuple[int, int, int, int]:
    """(decode, ahead, lift, out) queue depths of the worker's half within `matte_budget`, counted in bytes (frames
    of different stages differ in size): one each first, then the model's look-ahead and the lift's up to the
    threads + 2 that keep the pool busy. Refused when even that does not fit."""
    budget = matte_budget()
    fixed = b.rgb + b.pre + b.lift + b.out  # the decoder's frame, the one in the model, the lift's, the writer's

    def used(d: int, a: int, li: int, o: int) -> int:
        return fixed + d * b.rgb + a * b.pre + li * b.lift + o * b.out

    q = [1, 1, 1, 1]
    if used(*q) > budget:  # as `_plan`: the smallest pipeline when a quarter of the free memory holds it
        from .. import hardware  # noqa: PLC0415

        safe = hardware.mem_headroom_bytes() // 4
        if used(*q) > safe:
            raise EngineError(
                "bad_input",
                f"this protocol-2 matte needs at least {used(*q) / 2**20:.0f} MiB of frames in flight, more than the "
                f"{budget / 2**20:.0f} MiB budget and a quarter of the free memory ({safe / 2**20:.0f} MiB)",
                fix="free memory, or set RUSHES_MATTE_BUDGET_MB higher on the worker",
            )
        return 1, 1, 1, 1
    return _low_depths(b, nthreads, budget)


def _check_low(req: MatteLowReq, in_size: tuple[int, int] | None) -> tuple[int, int]:
    """A protocol-2 request within the model's geometry (an authenticated client is still not trusted with sizes): the
    proxy is exactly the model's input size, the low-resolution alpha no wider than it (`run_matte_remote` asks for
    ``work_width`` = the model's size) and at most `MAX_LO_ASPECT` times taller, the rate finite."""
    import math  # noqa: PLC0415

    w, h = int(req.width), int(req.height)
    max_w = in_size[0] if in_size else 4096
    if not (2 <= w <= max_w and 2 <= h <= MAX_LO_ASPECT * w):
        raise EngineError("bad_input", f"bad low-resolution size {w}x{h} (at most {max_w} wide)")
    if w * h > MAX_LO_PIXELS:
        raise EngineError("bad_input", f"low-resolution size {w}x{h} has more than {MAX_LO_PIXELS} pixels")
    fps = float(req.fps)
    if not (math.isfinite(fps) and 1.0 <= fps <= 1000.0):
        raise EngineError("bad_input", f"bad frame rate {req.fps!r}")
    if in_size is not None:
        vs = video_stream(probe_media(req.proxy))
        got = (int(vs["width"]), int(vs["height"])) if vs else None
        if got != tuple(in_size):
            g = f"{got[0]}x{got[1]}" if got else "no video"
            raise EngineError("bad_input", f"proxy is {g}, not the model's {in_size[0]}x{in_size[1]} input")
    return w, h


def matte_batch_for_backend(backend: str, env: Mapping[str, str] = os.environ) -> int:
    """Frames per inference call on ``backend``: the environment override or a conservative VRAM default."""
    raw = (env.get("RUSHES_MATTE_BATCH") or "").strip()
    if raw:
        try:
            return max(1, min(32, int(raw)))
        except ValueError:
            return 1
    if backend == "cpu":
        return 1
    from ..hardware import gpu_vram_gb  # noqa: PLC0415

    memory = gpu_vram_gb(backend)
    return 8 if memory is not None and memory >= 24 else 4


def matte_effective_batch(
    side: int,
    lo_pixels: int,
    backend: str,
    *,
    budget: int | None = None,
    limit: int | None = None,
) -> int:
    """The inference width fixed before a request runs, from geometry, byte budget and the configured limit."""
    cap = matte_batch_for_backend(backend) if limit is None else max(1, min(32, int(limit)))
    memory = matte_budget() if budget is None else max(1, int(budget))
    # The fixed ten-frame prepare/lift ceiling (8 + 2) makes this independent of the worker thread count. The queue
    # planner and ONNX caller therefore cannot silently change the numerical batch shape after fingerprinting.
    n_pre = _low_depths(_low_bytes(side, lo_pixels), 8, memory)[1]
    return max(1, min(cap, n_pre))


# A remote worker's GPU is a desktop's (ADR 0011): the owner's browser, chat and games take device memory at any time.
# An inference batch that no longer fits does not fail on Windows (WDDM), it spills into shared system memory and
# crawls: BiRefNet portrait fp16 at batch 4 ran at about 26 s a frame instead of about 1.5 s with 15.8 of 16 GB used.
# So the worker sizes the batch to the memory free when a job starts, and shrinks it when inference slows to a crawl.
# The batch is a performance setting (`ports.PERFORMANCE_MATERIAL`): alpha may differ at the ULP level between widths,
# and the range cache treats them as the same result; the widths used are recorded for diagnostics only.
VRAM_MARGIN_MIB = 1024  # kept free beside the planned batch: cuDNN workspaces, arena rounding, the desktop's next tab
SLOW_S_PER_FRAME = 5.0  # throughput floor: slower than this per frame (RUSHES_MATTE_SLOW_S_PER_FRAME) ...
SLOW_SUSTAIN_S = 30.0  # ... for this long (RUSHES_MATTE_SLOW_SUSTAIN_S) halves the batch, down to 1
SLOW_CAP_TTL_S = 600.0  # later jobs of the same session keep the shrunk batch this long, then plan from free memory again
_clock = time.monotonic  # injectable for tests
_PLAN_LOCK = threading.Lock()
_HELD_MIB = 0.0  # the largest batch's memory planned since the sessions were built: their arena keeps it
_SLOW_CAP: tuple[int, float] | None = None  # (batch, until): the batch a slow job shrank to
_WARNED_PLAN: int | None = None  # the last reduced batch a warning was sent for (one warning per change, not per piece)


@on_release
def _forget_plans() -> None:
    """The sessions (and their arenas) are gone: plan from scratch next time."""
    global _HELD_MIB, _SLOW_CAP, _WARNED_PLAN
    with _PLAN_LOCK:
        _HELD_MIB, _SLOW_CAP, _WARNED_PLAN = 0.0, None, None


def _env_float(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name) or default)
    except ValueError:
        return default
    return v if v > 0 else default


def plan_batch(
    requested: int,
    *,
    free_mib: int,
    frame_mib: float,
    held_mib: float = 0.0,
    limit_mib: int | None = None,
) -> tuple[int, str]:
    """``(batch, reason)``: the largest inference batch up to ``requested`` whose frames fit the device memory free now
    plus what this session's arena already holds (``held_mib``), less `VRAM_MARGIN_MIB`. At least 1; when free device
    memory cannot fit one frame and the margin, 1 with a warning that it may spill and crawl."""
    # Host decode/preprocess queues are bounded separately. Device cost follows the model input size, already reflected
    # in frame_mib, rather than the source/proxy aspect ratio or resolution.
    free_available = free_mib + held_mib
    available = free_available
    if limit_mib is not None:
        available = min(available, max(0, int(limit_mib)))
    room = available - VRAM_MARGIN_MIB
    fits = int(room // frame_mib) if frame_mib > 0 else requested
    held = f" + {held_mib:.0f} MiB this session holds" if held_mib else ""
    ceiling = f", {limit_mib} MiB arena limit" if limit_mib is not None else ""
    facts = f"{free_mib} MiB free{held}, about {frame_mib:.0f} MiB a frame, {VRAM_MARGIN_MIB} MiB margin{ceiling}"
    if fits < 1:
        if free_available < frame_mib + VRAM_MARGIN_MIB:
            return 1, f"{facts}: less than one frame fits, so batch 1 (expect a crawl: close apps using the GPU)"
        return 1, f"batch 1: this model needs about {frame_mib:.0f} MiB a frame, {free_available:.0f} MiB free"
    batch = max(1, min(requested, fits))
    if batch == 1 and requested > 1:
        return 1, f"batch 1: this model needs about {frame_mib:.0f} MiB a frame, {free_available:.0f} MiB free"
    return batch, facts + ("" if batch == requested else f": batch {requested} -> {batch} so it fits")


def _warn(ctx: EngineCtx, msg: str) -> None:
    ctx.log(f"warning: {msg}")
    if ctx.warn is not None:
        ctx.warn(msg)


def _log_batch_call(ctx: EngineCtx, model: Model, count: int, frame_size: tuple[int, int], per_frame: float) -> None:
    """Log device memory and throughput for one model call group, including the non-batched batch-1 path."""
    from .. import hardware  # noqa: PLC0415

    mem = hardware.gpu_memory_mib(ctx.backend)
    if mem is None:
        return
    used = max(0, mem[1] - mem[0])
    limit = model.vram_limit_mib if model.vram_limit_mib is not None else mem[1]
    ctx.log(
        f"matte batch {count} frames {frame_size[0]}x{frame_size[1]}: "
        f"vram {used}/{mem[1]} MiB (limit {limit}), {per_frame:.3f} s/frame"
    )


def _vram_batch(ctx: EngineCtx, model: Model, batch: int) -> int:
    """The worker's batch for this job on CUDA: the request's, capped by free device memory and a recent slow job."""
    global _HELD_MIB, _WARNED_PLAN
    from .. import hardware  # noqa: PLC0415

    if model.frame_mib <= 0 or hardware.model_backend(ctx.backend) != "cuda" or batch < 1:
        return batch
    with _PLAN_LOCK:
        cap = _SLOW_CAP if _SLOW_CAP is not None and _SLOW_CAP[1] > _clock() else None
        held = _HELD_MIB
    mem = hardware.gpu_memory_mib(ctx.backend)
    if mem is None:
        ctx.log(f"inference batch {batch}: free GPU memory unknown, not planned")
        chosen, reason = batch, ""
    else:
        chosen, reason = plan_batch(
            batch,
            free_mib=mem[0],
            frame_mib=model.frame_mib,
            held_mib=held,
            limit_mib=model.vram_limit_mib,
        )
        ctx.log(f"inference batch {chosen} (requested {batch}): {reason}")
    if cap is not None and cap[0] < chosen:
        ctx.log(f"inference batch {cap[0]}: kept from a job that slowed down")
        return cap[0]
    with _PLAN_LOCK:
        _HELD_MIB = max(_HELD_MIB, chosen * model.frame_mib)
        low_free = mem is not None and mem[0] + held < model.frame_mib + VRAM_MARGIN_MIB
        reduced_warning = chosen < batch and (chosen > 1 or low_free)
        warn = mem is not None and (reduced_warning or chosen * model.frame_mib > mem[0] + held) and _WARNED_PLAN != chosen
        if warn:
            _WARNED_PLAN = chosen
    if warn:
        _warn(ctx, f"matte on the remote GPU: {reason}")
    return chosen


def _slowed(ctx: EngineCtx, per_frame: float, batch: int) -> int:
    """The halved batch after a sustained crawl, remembered for this session's next jobs, and the warning."""
    global _SLOW_CAP
    from .. import hardware  # noqa: PLC0415

    new = max(1, batch // 2)
    with _PLAN_LOCK:
        _SLOW_CAP = (new, _clock() + SLOW_CAP_TTL_S)
    mem = hardware.gpu_memory_mib(ctx.backend)
    free = f"{mem[0]} MiB free" if mem is not None else "free memory unknown"
    _warn(
        ctx,
        f"matte on the remote GPU slowed to {per_frame:.1f} s/frame (likely VRAM pressure: {free}); batch {batch} -> {new}",
    )
    return new


def matte_batch(ctx: EngineCtx) -> int:
    """The configured inference batch limit for this engine context."""
    return matte_batch_for_backend(ctx.backend)


def _cancelled(ctx: EngineCtx) -> None:
    if ctx.cancelled():
        raise EngineError("failed", "The cut-out was cancelled or its lease expired.")


def _run_matte_low_many(
    requests: list[MatteLowReq], ctx: EngineCtx, infer: Infer | Model, in_size: tuple[int, int] | None
) -> list[MatteLowRes]:
    """Run one ordered worker pipeline over one or more proxy pieces, then split its lossless low alpha by piece."""
    import time  # noqa: PLC0415
    from contextlib import nullcontext  # noqa: PLC0415

    if not requests:
        raise EngineError("bad_input", "a matte low batch must contain at least one request")
    t0 = time.perf_counter()
    t = Timings()
    model = _model(infer)
    geometries = [_check_low(req, in_size) for req in requests]
    lo = geometries[0]
    if any(g != lo or req.fps != requests[0].fps for g, req in zip(geometries, requests, strict=True)):
        raise EngineError("bad_input", "every proxy in a matte low batch must have the same size and frame rate")
    side = in_size[0] if in_size else 0
    if not side:
        vs = video_stream(probe_media(requests[0].proxy))
        side = max(int(vs["width"]), int(vs["height"])) if vs else 2
    from ..compute import split  # noqa: PLC0415

    nthreads, decode_threads, encode_threads = split((3, 1, 1), total=threads(ctx.threads))
    n_dec, n_pre, n_lift, n_out = _low_plan(_low_bytes(side, lo[0] * lo[1]), nthreads)  # queues counted in bytes
    effective = matte_effective_batch(side, lo[0] * lo[1], ctx.backend) if model.batch is not None else 1
    requested = {int(req.batch) for req in requests}
    if len(requested) != 1 or any(width < 0 or width > 32 for width in requested):
        raise EngineError("bad_input", "every proxy in a matte low batch must have the same valid inference width")
    batch = requested.pop() or effective
    capacity = matte_effective_batch(side, lo[0] * lo[1], ctx.backend, limit=32)
    if batch > capacity:
        raise EngineError("bad_input", f"inference batch {batch} does not fit this worker's frame budget")
    if model.batch is not None:
        batch = _vram_batch(ctx, model, batch)
    floor = _env_float("RUSHES_MATTE_SLOW_S_PER_FRAME", SLOW_S_PER_FRAME)
    sustain = _env_float("RUSHES_MATTE_SLOW_SUSTAIN_S", SLOW_SUSTAIN_S)
    lift = _lift(model, lo)
    combined = ctx.scratch / ("alpha-lo.mkv" if len(requests) == 1 else "alpha-lo-all.mkv")
    counts = [0] * len(requests)
    widths: set[int] = set()  # the batch widths inference actually used (it may shrink mid-job)
    with ThreadPoolExecutor(nthreads, thread_name_prefix="rushes-matte") as pool:

        def pre(item: tuple[int, np.ndarray]) -> tuple[int, object]:
            s = time.perf_counter()
            piece, x = item
            y = model.pre(x)
            t.add("resize", time.perf_counter() - s)
            return piece, y

        def lifted(y: object) -> np.ndarray:
            s = time.perf_counter()
            a = lift(y)
            t.add("lift", time.perf_counter() - s)
            return a

        def frames() -> Iterator[tuple[int, np.ndarray]]:
            for piece, req in enumerate(requests):
                for i, x in enumerate(read_rgb(req.proxy, decode_threads)):
                    _cancelled(ctx)
                    if i >= MAX_LOW_FRAMES:
                        raise EngineError("bad_input", f"proxy has more than {MAX_LOW_FRAMES} frames")
                    counts[piece] += 1
                    yield piece, x

        pres = omap(pool, pre, prefetch(_timed(frames(), t, "decode"), n_dec), n_pre)
        model_s = [0.0]  # the model's own time, without the wait for another job's batch: the GPU's duty cycle

        def ran() -> Iterator[object]:
            width = batch
            slow_since: float | None = None  # when the current run of too-slow batches began (the model's own time)
            warm = False  # the first call at a width is warm-up (cuDNN algorithm search, an fp16 check): not counted

            def inferred(xs: list[object], more: bool) -> Iterator[object]:
                nonlocal width, slow_since, warm
                batched = model.batch is not None and len(xs) > 1
                widths.add(len(xs) if batched else 1)  # the call shapes the model actually ran (tail batches too)
                _cancelled(ctx)
                s = time.perf_counter()
                gate = ctx.infer_lock if ctx.infer_lock is not None else nullcontext()
                with gate:
                    _cancelled(ctx)
                    c0 = _clock()  # inside the gate: waiting for another job's batch is not slowness
                    if model.hold is not None:  # in the gate too: jobs share the session
                        model.hold(more)
                    ys = model.batch(xs) if model.batch is not None and len(xs) > 1 else [model.run(x) for x in xs]
                    c1 = _clock()
                t.add("infer", time.perf_counter() - s)
                model_s[0] += c1 - c0
                per_frame = (c1 - c0) / len(xs)
                _log_batch_call(ctx, model, len(xs), lo, per_frame)
                if len(ys) != len(xs):
                    raise EngineError("failed", f"model returned {len(ys)} frames for an inference batch of {len(xs)}")
                if not warm:
                    warm = True
                elif per_frame <= floor:
                    slow_since = None
                else:
                    slow_since = c0 if slow_since is None else slow_since
                    if c1 - slow_since >= sustain and width > 1 and model.batch is not None:
                        width = _slowed(ctx, per_frame, width)
                        slow_since, warm = None, False
                yield from ys

            piece = -1
            xs: list[object] = []
            for next_piece, x in pres:
                if xs and (next_piece != piece or len(xs) >= width):
                    yield from inferred(xs, True)
                    xs = []
                piece = next_piece
                xs.append(x)
            if xs:
                yield from inferred(xs, False)

        gen = prefetch(omap(pool, lifted, ran(), n_lift), n_out)

        def reported() -> Iterator[np.ndarray]:
            for i, a in enumerate(gen, 1):
                tick(i)  # relayed to the protocol-2 client while inference is still running
                yield a

        report = reported()
        try:
            n = write_alpha(combined, report, lo, requests[0].fps, raw=True, threads_=encode_threads)
            tick(n, force=True)
        finally:
            report.close()
            gen.close()
    if n == 0:
        raise EngineError("bad_input", f"{Path(requests[0].proxy).name} has no frames")
    for req, count in zip(requests, counts, strict=True):
        if count == 0:
            raise EngineError("bad_input", f"{Path(req.proxy).name} has no frames")
    ctx.log(t.line(n, time.perf_counter() - t0))
    if ctx.diagnostics is not None:
        ctx.diagnostics({"inference_seconds": round(model_s[0], 3)})
    used = sorted(widths, reverse=True)
    if model.batch is not None and used:  # diagnostics only: the batch is not part of the result's cache key
        ctx.log(f"inference batches used: {', '.join(map(str, used))}")
        if ctx.diagnostics is not None:
            ctx.diagnostics({"inference_batches": used})
    if len(requests) == 1:
        return [MatteLowRes(alpha=combined, frames=n)]
    alphas = read_alpha(combined, raw=True, threads_=decode_threads)
    results: list[MatteLowRes] = []
    try:
        for i, (req, count) in enumerate(zip(requests, counts, strict=True)):
            _cancelled(ctx)
            out = ctx.scratch / f"alpha-lo-{i}.mkv"
            wrote = write_alpha(out, itertools.islice(alphas, count), lo, req.fps, raw=True, threads_=encode_threads)
            results.append(MatteLowRes(alpha=out, frames=wrote))
    finally:
        alphas.close()
        combined.unlink(missing_ok=True)
    return results


def run_matte_low(req: MatteLowReq, ctx: EngineCtx, infer: Infer | Model, in_size: tuple[int, int] | None = None) -> MatteLowRes:
    """The worker's half (protocol 3): decode ahead and infer frames in configurable GPU batches."""
    return _run_matte_low_many([req], ctx, infer, in_size)[0]


def run_matte_low_batch(
    req: MatteLowBatchReq, ctx: EngineCtx, infer: Infer | Model, in_size: tuple[int, int] | None = None
) -> MatteLowBatchRes:
    """Protocol 3 worker half for tiny pieces: one job and model pipeline, ordered results."""
    return MatteLowBatchRes(_run_matte_low_many(list(req.requests), ctx, infer, in_size))


Send = Callable[[MatteLowReq, Timings], MatteLowRes]


def run_matte_remote(req: MatteReq, ctx: EngineCtx, send: Send, work_width: int, in_size: InSize) -> MatteRes:
    """A matte whose inference runs on a remote worker: the client makes the proxy (each frame as the model is given
    it, `prep`, lossless), ``send`` runs `run_matte_low` on the worker and brings the 16-bit low-resolution alpha back,
    and the client lifts it onto its own full-resolution frames. Same frames, same result as `run_matte` on the
    worker's backend; only the proxy and the low-resolution alpha cross the network."""
    with contextlib.ExitStack() as scratch:
        return _remote_piece(req, ctx, send, work_width, in_size, scratch)


RETAIN_BYTES = 8 * 2**30  # at most this much of a piece's small frames is kept on disk: about 70 s of 4K


def _retain_limit(scratch: Path) -> int:
    """Bytes one piece may keep: `RETAIN_BYTES`, and an eighth of the free disk (several pieces run at once)."""
    try:
        return min(RETAIN_BYTES, shutil.disk_usage(scratch).free // 8)
    except OSError:
        return 0


# What the matte stage puts around the parts of a remote piece that hold full-size frames here. While the piece is at the
# worker it holds none, so the stage lends its memory to the next one (`rushes.stages.matte._Room`).
HOLDS_FRAMES: contextvars.ContextVar[Callable[[], contextlib.AbstractContextManager]] = contextvars.ContextVar(
    "rushes_matte_holds_frames", default=contextlib.nullcontext
)
# The stage's choice of where a piece is finished: a context whose value is None (here, its frame memory held meanwhile) or
# a function that has the paired computer's processor do it: ``there(req, low alpha, work_width, temporal, ctx)``.
FINISH_PLACE: contextvars.ContextVar[Callable[[], contextlib.AbstractContextManager]] = contextvars.ContextVar(
    "rushes_matte_finish_place", default=contextlib.nullcontext
)


def _remote_piece(
    req: MatteReq, ctx: EngineCtx, send: Send, work_width: int, in_size: InSize, scratch: contextlib.ExitStack
) -> MatteRes:
    t0 = time.perf_counter()
    t = Timings()
    W, H, lo, *_ = _geometry(req, ctx, work_width)
    size = in_size(W, H)
    from ..compute import split  # noqa: PLC0415

    nthreads, decode_threads, alpha_threads, encode_threads = split((3, 1, 1, 1), total=threads(ctx.threads))
    best = ctx.params.get("edge") == "best"
    plan = _plan(W, H, 1, nthreads, best=best)
    if plan.raised:
        ctx.log(f"warning: a {W}x{H} matte does not fit the {matte_budget() / 2**20:.0f} MiB frame budget; "
                f"using {plan.budget / 2**20:.0f} MiB (the smallest pipeline) for this run")  # fmt: skip
    proxy = ctx.scratch / f"proxy-{req.f0}-{req.f1}.mkv"
    stride = max(1, min(3, int(req.stride)))

    batch = int(ctx.cache_material.get("inference_batch") or 0)
    total = req.f1 - req.f0
    key_indices = _keyframes(total, stride) if stride > 1 else []
    wanted = set(key_indices)
    # Fixed-size records. Use only the unused bytes of the frame plan for
    # retention, spilling longer ranges to anonymous files in piece scratch.
    spare = plan.budget - plan.frames * W * H * 3
    luma_bytes = lo[0] * lo[1] * 4
    proxy_bytes = size[0] * size[1] * 3

    def store(nbytes: int):  # noqa: ANN202
        nonlocal spare
        # These files outlive the proxy pass. A shared budget belongs to the next piece by then.
        if HOLDS_FRAMES.get() is contextlib.nullcontext and nbytes <= spare:
            spare -= nbytes
            return scratch.enter_context(tempfile.SpooledTemporaryFile(max_size=max(1, nbytes), dir=ctx.scratch))
        return scratch.enter_context(tempfile.TemporaryFile(dir=ctx.scratch))

    # A ten-minute uncut 4K shot would keep about 70 GB: past the limit the blend and the refinement decode again.
    keep = stride > 1 and total * luma_bytes + (total - len(wanted)) * proxy_bytes <= _retain_limit(ctx.scratch)
    lumas = store(total * luma_bytes) if keep else None
    extras = store((total - len(wanted)) * proxy_bytes) if keep else None

    def prepare(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
        with t.span("resize"):
            x = prep(rgb, size)
        if lumas is None:
            return x, None
        with t.span("luma"):
            return x, luma_lo(rgb, (lo[1], lo[0]))

    def picked(frames: Iterable[tuple]) -> Iterator[np.ndarray]:
        nonlocal total
        held = None
        total = 0
        for i, (x, g) in enumerate(frames):
            _cancelled(ctx)
            total = i + 1
            if lumas is not None:
                lumas.write(g)
            if stride > 1 and i not in wanted:
                if extras is not None:
                    extras.write(x)
                held = x
            else:
                held = None
                yield x
        if held is not None:  # padded past the rush: key the actual last frame
            yield held

    @contextlib.contextmanager
    def pass_over(fn: Callable) -> Iterator[Iterator]:
        """``fn`` of every frame of the range, in order, from a new decode."""
        with _frame_pool(nthreads) as pool:
            decoded = _timed(
                decode_range(req.rush, req.f0, req.f1, req.fps, decode_threads, tail_clone=req.tail_clone), t, "decode"
            )
            with contextlib.closing(prefetch(decoded, plan.decode)) as frames:
                with contextlib.closing(omap(pool, fn, frames, plan.ahead)) as out:
                    yield out

    with HOLDS_FRAMES.get()(), t.span("proxy"), pass_over(prepare) as prepared:
        n, _ = write_rgb(proxy, picked(prepared), req.fps, encode_threads)

    def guides() -> Iterator[np.ndarray]:
        if lumas is None:
            task = _luma_task(lo, None, t)
            with pass_over(lambda rgb: task(rgb)[1]) as again:
                yield from again
            return
        lumas.seek(0)
        for _ in range(total):
            yield np.frombuffer(lumas.read(luma_bytes), np.float32).reshape(lo[1], lo[0])

    candidate: Path | None = None
    adaptive: MatteLowRes | None = None
    refine_indices: list[int] = []
    if stride == 1:
        if n == 0:
            raise EngineError("bad_input", f"{Path(req.rush).name} has no frames in {req.f0}..{req.f1}")
        t.bytes["upload"] = proxy.stat().st_size
        t.frames = n
        try:
            res = send(MatteLowReq(proxy=proxy, width=lo[0], height=lo[1], fps=req.fps, batch=batch), t)
        finally:
            proxy.unlink(missing_ok=True)
        if res.frames != n:
            raise EngineError("failed", f"remote worker returned {res.frames} low-resolution frames for {n}")
        t.bytes["download"] = Path(res.alpha).stat().st_size
    else:
        if total < req.f1 - req.f0:
            if total == 0:
                proxy.unlink(missing_ok=True)
                raise EngineError("bad_input", f"{Path(req.rush).name} has no frames in {req.f0}..{req.f1}")
            key_indices = [i for i in key_indices if i < total]
            if key_indices[-1] != total - 1:
                key_indices.append(total - 1)
        wanted = set(key_indices)
        if n != len(key_indices):
            proxy.unlink(missing_ok=True)
            raise EngineError("bad_input", f"{Path(req.rush).name} yielded {n} of {len(key_indices)} matte keyframes")
        t.bytes["upload"] = proxy.stat().st_size
        t.frames = n
        try:
            keys = send(MatteLowReq(proxy=proxy, width=lo[0], height=lo[1], fps=req.fps, batch=batch), t)
        finally:
            proxy.unlink(missing_ok=True)
        if keys.frames != n:
            raise EngineError("failed", f"remote worker returned {keys.frames} low-resolution keyframes for {n}")
        t.bytes["download"] = Path(keys.alpha).stat().st_size

        dis = _dis_flow()
        key_alphas = read_alpha(Path(keys.alpha), raw=True, threads_=alpha_threads)
        candidate = ctx.scratch / f"alpha-candidate-{req.f0}-{req.f1}.mkv"

        def candidates() -> Iterator[np.ndarray]:
            source = enumerate(guides())
            left = (0, next(source)[1], next(key_alphas))
            middle: list[tuple[int, np.ndarray]] = []
            for i, g in source:
                _cancelled(ctx)
                if i not in wanted:
                    middle.append((i, g))
                    continue
                right = (i, g, next(key_alphas))
                yield left[2]
                width = right[0] - left[0]
                for j, target_luma in middle:
                    _cancelled(ctx)
                    with t.span("flow"):
                        alpha, disagreement = _flow_reconstruct(
                            left[2], right[2], left[1], target_luma, right[1], (j - left[0]) / width, dis
                        )
                    if disagreement > 1.0:
                        refine_indices.append(j)
                    yield alpha
                left, middle = right, []
            if middle:
                raise EngineError("failed", "matte keyframe plan did not include the final frame")
            yield left[2]

        decodes = contextlib.nullcontext() if keep else HOLDS_FRAMES.get()()  # a very long shot is read again here
        try:
            with decodes:
                wrote = write_alpha(candidate, candidates(), lo, req.fps, raw=True, threads_=encode_threads)
        finally:
            key_alphas.close()
        if wrote != total:
            raise EngineError("failed", f"matte reconstruction made {wrote} low-resolution frames for {total}")
        if refine_indices:
            refine_proxy = ctx.scratch / f"proxy-refine-{req.f0}-{req.f1}.mkv"

            def refinements() -> Iterator[np.ndarray]:
                if extras is None:
                    chosen = set(refine_indices)
                    with pass_over(lambda rgb: rgb) as again:
                        for i, rgb in enumerate(again):
                            _cancelled(ctx)
                            if i in chosen:
                                yield prep(rgb, size)
                    return
                for i in refine_indices:
                    _cancelled(ctx)
                    # Before this non-key are 1 + i // stride regular keys.
                    extras.seek((i - 1 - i // stride) * proxy_bytes)
                    yield np.frombuffer(extras.read(proxy_bytes), np.uint8).reshape(size[1], size[0], 3)

            with contextlib.nullcontext() if keep else HOLDS_FRAMES.get()(), t.span("proxy"):
                count, _ = write_rgb(refine_proxy, refinements(), req.fps, encode_threads)
            if count != len(refine_indices):
                refine_proxy.unlink(missing_ok=True)
                raise EngineError("failed", f"matte refinement proxy has {count} frames, expected {len(refine_indices)}")
            t.bytes["upload"] += refine_proxy.stat().st_size
            t.frames = count
            try:
                adaptive = send(MatteLowReq(refine_proxy, lo[0], lo[1], req.fps, batch), t)
            finally:
                refine_proxy.unlink(missing_ok=True)
            if adaptive.frames != count:
                raise EngineError("failed", f"remote worker returned {adaptive.frames} adaptive frames for {count}")
            t.bytes["download"] += Path(adaptive.alpha).stat().st_size
        t.note = f"stride {stride}, inferred {len(key_indices) + len(refine_indices)}/{total}, adaptive {len(refine_indices)}"
        res = MatteLowRes(candidate, total)

    def lows(pool, t: Timings) -> Iterator[tuple]:  # noqa: ANN001
        task = _luma_task(lo, None, t)
        decoded = prefetch(
            _timed(decode_range(req.rush, req.f0, req.f1, req.fps, decode_threads, tail_clone=req.tail_clone), t, "decode"),
            plan.decode,
        )
        if lumas is None:
            pres = omap(pool, task, decoded, plan.ahead)
        else:
            pres = ((y, g, None) for y, g in zip(decoded, guides()))
        alphas = low_alphas()
        try:
            for (y, g, _), a in zip(pres, alphas):
                yield a, y, g
        finally:
            alphas.close()

    def low_alphas() -> Iterator[np.ndarray]:
        """The worker's alpha per frame, with the in-between frames it inferred after all."""
        alphas = read_alpha(Path(res.alpha), raw=True, threads_=alpha_threads)
        replacements = read_alpha(Path(adaptive.alpha), raw=True, threads_=alpha_threads) if adaptive is not None else None
        refine_set = set(refine_indices)
        try:
            for i, a in enumerate(alphas):
                if i in refine_set:
                    assert replacements is not None
                    a = next(replacements)
                yield a
        finally:
            alphas.close()
            if replacements is not None:
                replacements.close()

    if best:
        # A worker can reuse alpha-lo.mkv for every reply. Keep the whole-picture answers out of its way.
        if stride == 1:
            res = replace(res, alpha=Path(res.alpha).replace(ctx.scratch / "whole.mkv"))
        if adaptive is not None:
            adaptive = replace(adaptive, alpha=Path(adaptive.alpha).replace(ctx.scratch / "adaptive.mkv"))

    def crops(views: list[np.ndarray]) -> Iterator[np.ndarray]:
        # One bounded proxy per picture, using the same worker protocol. No source rush crosses the wire.
        _cancelled(ctx)
        path = ctx.scratch / "close.mkv"
        try:
            t.frames, _ = write_rgb(path, (prep(view, size) for view in views), req.fps, encode_threads)
            t.bytes["upload"] += path.stat().st_size
            _cancelled(ctx)
            result = send(MatteLowReq(path, *size, req.fps, batch=1), t)
        finally:
            path.unlink(missing_ok=True)
        try:
            _cancelled(ctx)
            if result.frames != len(views):
                raise EngineError("failed", f"The worker returned {result.frames} cut-outs for {len(views)} close-ups.")
            t.bytes["download"] += Path(result.alpha).stat().st_size
            yield from read_alpha(result.alpha, raw=True, threads_=alpha_threads)
        finally:
            Path(result.alpha).unlink(missing_ok=True)

    while True:
        with FINISH_PLACE.get()() as there:
            if there is None:
                return _finish(
                    req,
                    ctx,
                    work_width,
                    lows,
                    t,
                    t0,
                    plan.post,
                    pool_threads=nthreads,
                    encode_threads=encode_threads,
                    crops=crops if best else None,
                )
            low = Path(res.alpha)
            if refine_indices:
                low = ctx.scratch / f"alpha-low-{req.f0}-{req.f1}.mkv"
                write_alpha(low, low_alphas(), lo, req.fps, raw=True, threads_=encode_threads)
            strength = float(ctx.params.get("temporal", TEMPORAL["temporal"]["default"]))
            made = there(req, low, work_width, strength, ctx)
            if made is not None:
                ctx.log(t.line(made.frames, time.perf_counter() - t0))
                return made  # None: that computer could not, and is not asked again; the next place is here


# ------------------------------------------------------------------------------------------------- fake
def _noisy_disc(disc: Infer) -> Infer:
    """``disc`` plus 0-3 16-bit levels of deterministic noise per frame (in call order), toward the inside: model
    noise on a solid background and subject, like BiRefNet's."""
    count = itertools.count()

    def infer(rgb: np.ndarray) -> np.ndarray:
        a = disc(rgb)
        noise = np.random.default_rng(next(count)).integers(0, 4, a.shape) / 65535.0
        return np.where(a > 0.5, a - noise, a + noise).astype(np.float32)

    return infer


def fake_engine(pattern: str = "disc", *, id: str = "matte/fake") -> FnEngine:  # noqa: A002
    """A weightless range engine for tests: ``disc`` (an ellipse in the middle of every frame), ``flicker`` (the
    ellipse with 5 % of its pixels flipped on every other frame), ``noisy`` (the ellipse with 0-3 levels of model
    noise) or ``luma`` (alpha = the frame's luma, so a frame's value tells which source frame it came from). Not registered: tests call ``MATTE.register``."""
    if pattern not in ("disc", "flicker", "luma", "noisy"):
        raise ValueError(f"unknown fake pattern {pattern!r}")

    def run(req: MatteReq, ctx: EngineCtx) -> MatteRes:
        count = itertools.count()

        def infer(rgb: np.ndarray) -> np.ndarray:
            i = next(count)
            if pattern == "luma":
                return luma(rgb)
            h, w = rgb.shape[:2]
            yy, xx = np.mgrid[0:h, 0:w]
            a = ((((xx - w / 2) / (0.2 * w)) ** 2 + ((yy - h / 2) / (0.4 * h)) ** 2) <= 1).astype(np.float32)
            if pattern == "flicker" and (req.f0 + i) % 2:
                flip = np.random.default_rng(req.f0 + i).random(a.shape) < 0.05
                a = np.where(flip, 1 - a, a)
            return a

        if pattern == "noisy":
            return run_matte(req, ctx, _noisy_disc(infer), work_width=160)

        return run_matte(req, ctx, infer, work_width=160)

    m = Manifest(
        id=id,
        family="matte",
        version="1",
        licence="MIT",
        isolation="inproc",
        backends=("cpu",),
        params_schema={"type": "object", "additionalProperties": False, "properties": dict(TEMPORAL)},
        unit="range",
        overlap_s=OVERLAP_S,
        mem_gb=0.1,
    )
    return _FakeEngine(m, run, pattern)


class _FakeEngine(FnEngine):
    """`fake_engine`'s result; it pickles as its recipe, so a spawned process (``rushes bench``) can rebuild it."""

    def __init__(self, manifest: Manifest, fn, pattern: str):
        super().__init__(manifest, fn)
        self.pattern = pattern

    def __reduce__(self):
        return (_rebuild_fake, (self.pattern, self.manifest))


def _rebuild_fake(pattern: str, manifest: Manifest) -> FnEngine:
    eng = fake_engine(pattern, id=manifest.id)
    eng.manifest = manifest
    return eng
