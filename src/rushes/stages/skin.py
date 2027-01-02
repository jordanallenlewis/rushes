"""skin: very faint, deterministic skin evening on the camera's face (DESIGN 10.7, ADR 0010: never generative).

Per kept piece of the presenter rush (``cam`` when a take has one, otherwise ``main``), at the **output rate** (the
grid render cuts on, as matte): frames are decoded to RGB with the accurate colour flags, MediaPipe face landmarks (a landmarker fresh for
every piece, so a piece never depends on the pieces before it; EMA 0.55, reset when the face jumps more than 1.5 % of
its width) and, every 5th frame, the selfie multiclass segmenter's face-skin and hair classes place the mask
(`rushes.picture.skin.skin_mask`, blended 50/50 with the previous frame's); the pixels change only through frequency
separation, a self-guided filter on the low band and a Lab a* redness pull (`rushes.picture.skin.retouch_layer`, its
change layer carried over from the previous frame by ``CARRY``, moved with the face), blended at ``skin.strength``.
The same frames are also decoded as YUV planes; the change layer goes through the matrix and is added to them, and
the source's samples are kept exactly outside the mask grown by 1 px (and in chroma cells it does not reach)
(`splice`). With ``skin.work_height`` set below the source's height, landmarks, segmenter, mask and retouch run on
an area-averaged copy that tall; the change fields and the mask are resized back and applied to the full-resolution
frame, so the output, the splice and the gate measurements stay at the source size. Writes ``work/skin/<piece>.mkv``
(exactly ``piece.frames`` frames at ``out_fps``, the rush's size, pixel format and colour tags; lossless FFV1 or
``render.mezzanine``) for downstream stages. A separate camera uses
``work/skin/cam/<piece>.mkv``; layout and camoverlay consume it while the main screen stays unchanged. A single-camera
take writes the mezzanine through `rushes.mezzanine.write_piece` when skin is the writer (skin enabled, bokeh not), and ``work/skin.json``
(``rushes.skin/1``) with measurements per piece that the qa gates read (`skin_gates`): mean change inside skin,
mask softness, high-frequency texture kept, smoothness of the difference map, shimmer, and samples of the written file,
decoded, that differ from the source decode outside the grown mask.

Pass-through with a recorded reason, never a failure: pieces outside the rush's coverage, pieces where the analyze
face track has no face, and pieces where the landmarker finds no face on any frame (also range-cached). Frames without
a face inside a processed piece are copied unchanged. Off in the base profile: then only an empty record is written.

Invariants:
- Check the closed lossless file against the first source read, in order. Test: tests/test_skin.py::test_skin_checks_original_samples_in_written_order
- A weaker retry after a worker failure runs here. Test: tests/test_frames_remote.py::test_a_failing_worker_falls_back_here_and_says_so
- Check cached and fresh blends before delivery. Test: tests/test_skin.py::test_skin_remeasures_weaker_pieces_even_from_cache
- Disabled skin processing runs no landmark detection and writes no mezzanine. Test: tests/test_skin.py::test_skin_disabled_writes_an_empty_record
- Mark faceless pieces as skipped and write no processed clip for them. Test: tests/test_skin.py::test_skin_skips_pieces_without_face
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

from .. import mezzanine, native
from ..artifacts import read_artifact, write_artifact
from ..cache import hashes_memo, read_text_shared, rush_hash
from ..engines.matte import PREROLL_S, TAIL_CLONE, read_alpha
from ..engines.ports import device_label
from ..events import tick
from ..frame_pool import frame_workers, ordered_frame_pipeline
from ..hardware import cap_shared_gpu_memory, mezzanine_encoder, mezzanine_pix_fmt, shared_memory_gpu
from ..media import conformed_read, fps_rational, output_colour, probe, video_stream
from ..mediapipe_runtime import mediapipe_available, model_option
from ..picture import skin as picture_skin
from ..picture.skin import (
    CARRY,
    FEATURES,
    SWS_FLAGS,
    Carry,
    face_box,
    face_width,
    luma,
    mask_edge_width,
    mask_resize,
    retouch_layer_prepare,
    retouch_layer_render,
    retouch_layer_resolve,
    retouch_layer_upscale,
    rgb_in_filter,
    skin_mask,
)
from ..pipeline import MEZZANINE_KEYS, Ctx, StageFailed, stage, writes_mezzanine
from ..range_cache import DEFAULT_MAX_GB, RangeCache, default_root, piece_range
from ..timeline import load_pieces, output_fps, video_tail_clone_frames
from ..util import fhash, link_into_place, log, put_in_place
from .matte import _coverage, _has_face, _shows_face, rush_frames

DIR = "skin"
ALGO = "skin/10"  # measured endpoints and per-piece strength retries
LANDMARKER_MODEL = "mediapipe-face-landmarker"
SEGMENTER_MODEL = "mediapipe-selfie-multiclass"
_SHA = {LANDMARKER_MODEL: "64184e229b26", SEGMENTER_MODEL: "c6748b1253a9"}
LANDMARK_WIDTH = 1280  # landmarks are found on a copy at most this wide (a face there is >= ~200 px: plenty)
LANDMARK_EMA = 0.55  # weight of the previous frame's landmarks on a still face
JUMP = 0.015  # a median landmark move above this share of the face width resets the smoothing (no lag halo)
SEG_EVERY = 5  # the segmenter runs on every 5th frame; its map is blended 50/50 with the last one
SEG_WIDTH = 256  # the segmenter's input width (its native size)
SEG_SCALE = 4  # the frame-wide segment map is kept at 1/4 of the frame size

# qa gates (DESIGN 10.7), in full-scale units (1/255 = one 8-bit level). DESIGN states the change limit at the default
# strength: the change grows linearly with the strength, so above the default that limit scales by
# strength / DEFAULT_STRENGTH. Texture, shimmer and outside are absolute at every strength.
DEFAULT_STRENGTH = 0.3
# skin.strength's schema maximum: with the motion-compensated shimmer measure, a reviewed interview (30 frames of
# speech with head motion) gives 0.221/255 at 0.8, 0.249/255 at 0.9 and 0.276/255 at 1.0; 0.8 keeps a margin.
STRENGTH_MAX = 0.8
CHANGE_MAX = 1.0 / 255  # mean change inside skin
TEXTURE_MIN = 0.85  # high-frequency luma energy in skin kept, against the source
MASK_SOFTNESS_MIN = 0.01  # minimum 10--90 % mask transition, as a share of face width
PATCH_GRAD_MAX = 0.6 / 255  # limit on the 99th percentile of locally averaged retouch gradients
SHIMMER_MAX = 0.25 / 255  # mean frame-to-frame change of the retouch layer inside skin


def _inputs(ctx: Ctx) -> list[Path]:
    paths = [ctx.w(n) for n in ("ingest.json", "edl.json", "analysis.json", "matte.json", "layout.json")]
    try:
        ing = json.loads(read_text_shared(ctx.w("ingest.json")))
    except (OSError, ValueError):
        return paths
    role = skin_role(ing, str(ctx.p("skin.rushes", "auto") or "auto"))
    if role == "cam":
        from .layout import layout_input  # noqa: PLC0415

        if layout_input(ctx):  # refresh_face_clips grades the full-frame camera appearances
            paths.extend([ctx.w("picture.json"), ctx.w("redact.json")])
    paths += [Path(ing[role])] if role and ing.get(role) and Path(ing[role]).is_file() else []
    try:  # a run that passed through for a missing landmarker re-runs once it is downloaded
        from ..models import model_path  # noqa: PLC0415

        paths.append(model_path(LANDMARKER_MODEL))
    except Exception:  # noqa: BLE001 - not downloaded: the key says so by its absence
        pass
    return paths


def skin_role(ing: dict, setting: str = "auto") -> str | None:
    """Ingest role retouched by ``skin.rushes``. Auto follows the semantic camera role, then the main talking head."""
    if setting == "auto":
        return "cam" if ing.get("cam") else ("main" if ing.get("main") else None)
    return setting if setting in {"main", "cam"} else None


def piece_file(ctx: Ctx, role: str, key: str) -> Path:
    """Retouched piece path. Main keeps the original flat path; camera pieces live below ``work/skin/cam``."""
    return ctx.w(DIR) / (f"{key}.mkv" if role == "main" else f"{role}/{key}.mkv")


def skinned_piece(ctx: Ctx, role: str, key: str, doc: dict | None = None) -> Path | None:
    """A completed retouch for ``role``/EDL piece ``key``, or None when that source must pass through."""
    if not ctx.p("skin.enabled", False):
        return None
    if doc is None:
        f = ctx.w("skin.json")
        doc = read_artifact(f, "skin") if f.exists() else None
    rec = ((doc or {}).get("pieces") or {}).get(key)
    path = piece_file(ctx, role, key)
    doc_role = (doc or {}).get("role") or (role if (doc or {}).get("rush") else None)  # v0.3 artifacts had no role
    return path if doc_role == role and rec and not rec.get("skipped") and path.is_file() else None


# ------------------------------------------------------------------------------------------------- models
class _Landmarker:
    """MediaPipe Face Landmarker (VIDEO mode, one face): RGB frame -> (478, 2) pixel coordinates, or None."""

    def __init__(self, path: Path):
        import mediapipe as mp  # noqa: PLC0415 - optional extra
        from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415

        self.mp = mp
        opts = vision.FaceLandmarkerOptions(
            base_options=BaseOptions(**model_option(path)),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=1,
            min_face_detection_confidence=0.4,
            min_tracking_confidence=0.4,
        )
        self.lm = vision.FaceLandmarker.create_from_options(opts)
        self.ts = -1

    def detect(self, rgb: np.ndarray, ts_ms: int) -> np.ndarray | None:
        from PIL import Image  # noqa: PLC0415

        H, W = rgb.shape[:2]
        small = (
            rgb
            if W <= LANDMARK_WIDTH
            else np.asarray(Image.fromarray(rgb).resize((LANDMARK_WIDTH, round(H * LANDMARK_WIDTH / W)), Image.BOX))
        )
        self.ts = max(int(ts_ms), self.ts + 1)
        r = self.lm.detect_for_video(
            self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(small)), self.ts
        )
        if not r.face_landmarks:
            return None
        return np.array([(p.x * W, p.y * H) for p in r.face_landmarks[0]], np.float32)

    def close(self) -> None:
        self.lm.close()


class _Segmenter:
    """MediaPipe selfie multiclass segmenter on a face crop: RGB crop -> (h, w, 2) [face-skin, hair] probabilities."""

    def __init__(self, path: Path):
        import mediapipe as mp  # noqa: PLC0415
        from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415

        self.mp = mp
        opts = vision.ImageSegmenterOptions(
            base_options=BaseOptions(**model_option(path)), output_confidence_masks=True, output_category_mask=False
        )
        self.seg = vision.ImageSegmenter.create_from_options(opts)
        self.path = path

    def segment(self, rgb: np.ndarray) -> np.ndarray:
        from PIL import Image  # noqa: PLC0415

        H, W = rgb.shape[:2]
        small = np.asarray(Image.fromarray(rgb).resize((SEG_WIDTH, max(2, round(H * SEG_WIDTH / W))), Image.BOX))
        cm = self.seg.segment(
            self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(small))
        ).confidence_masks
        sh = small.shape[:2]
        # classes: 0 background, 1 hair, 2 body skin, 3 face skin, 4 clothes, 5 others
        return np.dstack(
            [np.asarray(cm[3].numpy_view(), np.float32).reshape(sh), np.asarray(cm[1].numpy_view(), np.float32).reshape(sh)]
        )

    def close(self) -> None:
        self.seg.close()


class _Shared:
    """One segmenter for pieces retouched at once: calls take turns (it runs on every ``SEG_EVERY``-th frame only)."""

    def __init__(self, seg):  # noqa: ANN001

        self.inner = seg
        self.lock = threading.Lock()

    def segment(self, rgb: np.ndarray) -> np.ndarray:
        with self.lock:
            return self.inner.segment(rgb)

    def close(self) -> None:
        self.inner.close()


PIECE_THREADS = 5  # threads per piece when several pieces are retouched at once
PIECES_AT_ONCE = 4
# Host memory one piece in flight takes at 3840x2160, in GB, scaled by pixel count for other sizes. Measured on a 4K
# interview (ROCm, AMD 890M): a piece's own process held about 2.5 GB (PyTorch, the models, its frames in flight) and
# its decode/encode pipes about 1.3 GB more; the NumPy path holds its frames and the same pipes in the stage's process.
# Host memory one 4K piece in flight takes, measured on a 60 GB AMD 890M box: four NumPy pieces
# peaked at 16.9 GB for the stage's process (about 3 GB each over its own ~4.5 GB); a second piece in a process of its
# own added 4.5 GB (13.5 GB against 9 GB for one in-process piece).
PIECE_GB_4K = {"numpy": 3.0, "torch": 2.2, "process": 4.5}
# The part of a process that is the same at any picture size: PyTorch and the models. Only its frames and pipes shrink.
# Measured with PyTorch on an AMD card (ten pieces each, peak of a process with its pipes): 2.7 GB at 1080p and at 720p.
PROCESS_GB = 2.2
# Extra for a GPU that shares host RAM (an integrated GPU: its allocations do not show in the process's RSS and may not
# be charged to its cgroup, so the headroom check would not see them): the piece's frames and filter buffers there.
SHARED_GPU_GB_4K = 1.2  # measured: 0.7-1.05 GB of GTT for one 4K piece on an AMD 890M under ROCm, 1.74 GB for two
# The hard ceiling a piece's PyTorch allocator may take on a shared-memory GPU (4K; scaled by the pixels): past it the
# piece fails with an out-of-memory error instead of taking RAM the host and the other services need. Kept well above
# the allowance: a transient buffer may be larger than what a piece holds on average.
SHARED_GPU_CAP_GB_4K = 5.0
MEMORY_SHARE = 0.75  # of the headroom the pieces may take together; the rest is for the stages running beside this one


def piece_memory_gb(size: tuple[int, int], *, device=None, processes: bool = False) -> float:  # noqa: ANN001
    """Host memory one piece in flight takes (`PIECE_GB_4K`, of which `PROCESS_GB` at any size), plus its device buffers on a shared-memory GPU."""
    scale = max(0.1, size[0] * size[1] / (3840 * 2160))
    kind = "process" if processes else "torch" if device is not None else "numpy"
    fixed = PROCESS_GB if processes else 0.0
    gb = fixed + (PIECE_GB_4K[kind] - fixed) * scale
    if shared_memory_gpu(device):
        gb += SHARED_GPU_GB_4K * scale
    return gb


def shared_gpu_cap_gb(size: tuple[int, int]) -> float:
    """The hard per-piece ceiling on a shared-memory GPU (`SHARED_GPU_CAP_GB_4K`, scaled by the pixels), at least 1 GB."""
    return max(1.0, SHARED_GPU_CAP_GB_4K * size[0] * size[1] / (3840 * 2160))


def memory_concurrency(conc: int, per_piece_gb: float, headroom_gb: float | None = None) -> int:
    """``conc`` lowered so the pieces in flight fit `MEMORY_SHARE` of the memory this process may still take
    (`rushes.hardware.mem_headroom_bytes`: free RAM, or its cgroup's headroom when lower). At least one."""
    if headroom_gb is None:
        from ..hardware import mem_headroom_bytes  # noqa: PLC0415

        headroom_gb = mem_headroom_bytes() / 1024**3
    fits = int(MEMORY_SHARE * headroom_gb // max(0.1, per_piece_gb))
    return max(1, min(conc, fits))


def skin_device(setting: str = "auto", accel: str = "auto"):  # noqa: ANN201 - (torch.device | None, name)
    """(torch device or None, its name for the record) for ``skin.device``: ``auto`` runs the per-frame filters on a
    GPU when PyTorch is installed (the ``gpu`` extra) and sees one (CUDA, ROCm, Apple MPS), and on the NumPy CPU path
    otherwise or when ``hardware.accel = "cpu"``; ``torch`` uses PyTorch on its best device (its CPU included);
    ``cpu`` always the NumPy path (the reference). An asked-for ``torch`` without PyTorch fails with the fix."""
    if setting == "cpu" or (setting == "auto" and accel == "cpu"):
        return None, "cpu"
    if importlib.util.find_spec("torch") is None:
        if setting == "torch":
            raise StageFailed(
                "skin.device = torch needs PyTorch",
                fix="pip install 'rushes[gpu]', or set skin.device = auto",
                detail="Choose automatic processing to use an available device.",
            )
        return None, "cpu"
    from ..picture.skin_torch import pick_device  # noqa: PLC0415

    device = pick_device(setting)
    if device is None:
        return None, "cpu"
    return device, f"torch:{device.type}"


def _reserve_gpu(ctx: Ctx, device, name: str, stage_name: str = "skin"):  # noqa: ANN001, ANN202 - (torch.device | None, name)
    """Hold the run's GPU lease (`rushes.lease`) before the frames go to ``device``: skin and bokeh run PyTorch directly, not
    through an engine. A GPU another run holds is waited for, then (or at once) the stage takes the NumPy path with a
    ``device_busy`` warning, per ``hardware.remote_busy``; ``fail`` stops the stage."""
    from .. import lease  # noqa: PLC0415
    from ..engines.ports import EngineError  # noqa: PLC0415

    try:
        lease.for_stage(ctx, device.type)
    except EngineError as e:
        if not e.fallback or e.notice is None:
            raise StageFailed(
                e.message, kind="engine_unavailable", fix=e.fix or "", detail=f"The selected {stage_name} device is unavailable."
            ) from None
        note = lease.fallback_notice(ctx, e.notice, stage_name, None, name, "cpu")
        record = ctx.state.setdefault("stages", {}).setdefault(stage_name, {})
        record.setdefault("notices", []).append(note)
        record["frames_on"] = "cpu"
        return None, "cpu"
    return device, name


def _torch_file() -> str:
    from ..picture import skin_torch  # noqa: PLC0415

    return str(skin_torch.__file__)


def piece_concurrency(budget: int, pieces: int) -> int:
    """How many pieces skin retouches at once: one per ``PIECE_THREADS`` of the stage's CPU share, at most
    ``PIECES_AT_ONCE`` (each holds a few full-resolution frames in flight) and never more than there are pieces."""
    return max(1, min(pieces, PIECES_AT_ONCE, budget // PIECE_THREADS))


class _NewLandmarker:
    """A landmarker factory that pickles (a piece retouched in a process of its own opens its models there)."""

    def __init__(self, path: Path):
        self.path = path

    def __call__(self) -> _Landmarker:
        return _Landmarker(self.path)


def open_models(ctx: Ctx):  # noqa: ANN201
    """(landmarker factory, segmenter or None, info). A fresh landmarker is made per piece (VIDEO mode tracks across
    frames: a piece's landmarks must not depend on the pieces before it). The landmarker is required (the stage was asked to run); the segmenter
    is optional: without it the face oval and the hair guard bound the mask, and the record says so."""
    from ..models import model_path  # noqa: PLC0415

    if not mediapipe_available():
        raise StageFailed(
            "skin needs mediapipe<0.10.34 for face landmarks",
            fix="install the face extra: pip install 'rushes[face]'",
            detail="The face landmark runtime is missing or unsupported.",
        )
    try:
        lm_path = model_path(LANDMARKER_MODEL)
    except Exception as e:  # noqa: BLE001 - missing_tool and registry problems alike
        raise StageFailed(
            f"skin needs the {LANDMARKER_MODEL} model",
            fix=f"rushes models fetch {LANDMARKER_MODEL}",
            detail="The tool that finds faces is missing.",
        ) from e
    try:
        seg_path: Path | None = model_path(SEGMENTER_MODEL)
    except Exception:  # noqa: BLE001
        seg_path = None
        log(f"skin: {SEGMENTER_MODEL} is not downloaded; the mask uses the face oval and the hair guard only")
    info = {"landmarker": f"{LANDMARKER_MODEL}:{_SHA[LANDMARKER_MODEL]}"}
    info["segmenter"] = f"{SEGMENTER_MODEL}:{_SHA[SEGMENTER_MODEL]}" if seg_path else None
    return _NewLandmarker(lm_path), (_Segmenter(seg_path) if seg_path else None), info


# ------------------------------------------------------------------------------------------------- io
_KR_KB = {"bt709": (0.2126, 0.0722), "smpte170m": (0.299, 0.114), "bt470": (0.299, 0.114), "bt2020": (0.2627, 0.0593)}


def yuv_layout(pix: str) -> tuple[str, int, int, int]:
    """(planar pixel format, bit depth, chroma x step, chroma y step) the pieces are spliced in for the mezzanine's
    ``pix``: yuv420p / yuv422p / yuv444p and their 9-16 bit forms as they are; semi-planar ``p010`` and the like as
    their planar 4:2:0 equivalent (a lossless repack on encode); anything else as planar 4:2:0 of its depth."""
    m = re.fullmatch(r"yuvj?(420|422|444)p(\d+)?(le|be)?", pix)
    if m:
        sub, depth = m[1], int(m[2] or 8)
    else:
        d = re.search(r"(\d+)(le|be)$", pix)
        sub, depth = "420", int(d[1]) if d else 8
        depth = 10 if depth == 10 or pix.startswith("p010") else depth
    planar = f"yuv{sub}p" + (f"{depth}le" if depth > 8 else "")
    return planar, depth, (1 if sub == "444" else 2), (2 if sub == "420" else 1)


def _plane_shapes(ypix: str, size: tuple[int, int]) -> list[tuple[int, int]]:
    w, h = size
    _, _, sx, sy = yuv_layout(ypix)
    c = (-(-h // sy), -(-w // sx))
    return [(h, w), c, c]


def _vf(rush: Path, rush_fps: float, f0: int, f1: int, convert: str, *, tail_clone: int = TAIL_CLONE) -> tuple[list[str], str]:
    """Seek arguments and the conform filter for frames ``[f0, f1)`` (render's grid, as `engines.matte.decode_range`),
    ending in ``convert``."""
    seek, vf = conformed_read(rush, f0, rush_fps, PREROLL_S, tail_clone)
    vf += f",tpad=stop_mode=clone:stop={max(0, int(tail_clone))},trim=start_pts={f0}:end_pts={f1},setpts=PTS-STARTPTS,"
    return seek, vf + convert


def _read(cmd: list[str], n: int, what: str):  # noqa: ANN202
    """Fixed-size raw frames from an ffmpeg command's stdout (stderr to a file: it can never fill a pipe and stall)."""
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err)
        assert proc.stdout is not None
        stopped = False
        try:
            while True:
                buf = proc.stdout.read(n)
                if len(buf) < n:
                    break
                yield buf
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                stopped = True
                proc.kill()
            if proc.wait() and not stopped:  # a killed process ends with -9 on Linux and macOS, with 1 on Windows
                err.seek(0)
                msg = err.read().decode(errors="replace").strip()
                if msg:
                    log(f"skin: decode of {what}: {msg[-300:]}")


def _decode(
    rush: Path,
    f0: int,
    f1: int,
    fps: float,
    colour,
    pix: str,
    size: tuple[int, int],
    threads_: int = 1,
    *,
    tail_clone: int = TAIL_CLONE,
    hwdec: list[str] | None = None,
):  # noqa: ANN001, ANN202
    """RGB frames ``[f0, f1)`` of the rush conformed to ``fps``, converted with the source's matrix and range and the
    accurate flags (what the mask and the retouch see). ``hwdec``: hardware decoder arguments (`_hw_decode`)."""
    w, h = size
    seek, vf = _vf(rush, fps, f0, f1, rgb_in_filter(colour.matrix, colour.src_range, pix), tail_clone=tail_clone)
    from ..compute import split  # noqa: PLC0415

    # the accurate RGB conversion, not the decode, is the slow part: it gets most of the threads (slice-threaded,
    # byte-identical to one thread)
    dec, filt = split((1, 3), total=threads_)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", *(hwdec or []), "-threads", str(dec), *seek, "-i", str(rush)]
    cmd += ["-map", "0:v:0", "-an", "-filter_threads", str(filt), "-vf", vf, "-fps_mode", "passthrough"]
    cmd += ["-frames:v", str(f1 - f0)]
    cmd += ["-threads", "1", "-f", "rawvideo", "-"]
    dt = np.uint16 if pix == "rgb48le" else np.uint8
    for buf in _read(cmd, w * h * 3 * np.dtype(dt).itemsize, rush.name):
        yield np.frombuffer(buf, dt).reshape(h, w, 3)


def _planes(buf: bytes, ypix: str, size: tuple[int, int]) -> list[np.ndarray]:
    planar, depth, _, _ = yuv_layout(ypix)
    dt = np.dtype(np.uint16 if depth > 8 else np.uint8)
    out, at = [], 0
    for ph, pw in _plane_shapes(ypix, size):
        k = ph * pw * dt.itemsize
        out.append(np.frombuffer(buf, dt, ph * pw, at).reshape(ph, pw))
        at += k
    return out


def _frame_bytes(ypix: str, size: tuple[int, int]) -> int:
    depth = yuv_layout(ypix)[1]
    return sum(h * w for h, w in _plane_shapes(ypix, size)) * (2 if depth > 8 else 1)


def _decode_yuv(
    src: Path,
    f0: int,
    f1: int,
    fps: float | None,
    colour,
    ypix: str,
    size: tuple[int, int],
    threads_: int = 1,
    *,
    tail_clone: int = TAIL_CLONE,
    hwdec: list[str] | None = None,
):  # noqa: ANN001, ANN202
    """YUV planes of frames ``[f0, f1)``: of the rush through the same conform as `_decode` (``fps`` given), or of a
    written piece as stored (``fps`` None). Planar ``yuv_layout(ypix)``, range kept (no matrix step)."""
    planar = yuv_layout(ypix)[0]
    from ..compute import split  # noqa: PLC0415

    dec, filt, enc = split((1, 1, 1), total=threads_)
    keep = f"scale=in_range={colour.src_range}:out_range={colour.src_range}:flags={SWS_FLAGS},format={planar}"
    if fps is None:
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-threads", str(dec), "-i", str(src), "-map", "0:v:0", "-an"]
        cmd += ["-filter_threads", str(filt), "-fps_mode", "passthrough", "-threads", str(enc)]
        cmd += ["-f", "rawvideo", "-pix_fmt", planar, "-"]
    else:
        seek, vf = _vf(src, fps, f0, f1, keep, tail_clone=tail_clone)
        cmd = ["ffmpeg", "-v", "error", "-nostdin", *(hwdec or []), "-threads", str(dec), *seek, "-i", str(src)]
        cmd += ["-map", "0:v:0", "-an", "-filter_threads", str(filt), "-vf", vf, "-fps_mode", "passthrough"]
        cmd += ["-frames:v", str(f1 - f0), "-threads", str(enc), "-f", "rawvideo", "-"]
    for buf in _read(cmd, _frame_bytes(ypix, size), src.name):
        yield _planes(buf, ypix, size)


def _encoder(
    dst: Path, size: tuple[int, int], fps: float, colour, ypix: str, kind: str, err, threads_: int = 1
) -> subprocess.Popen:  # noqa: ANN001
    """FFV1 (or ``kind``) from raw planar YUV on stdin; stderr into the open file ``err`` (never a pipe)."""
    w, h = size
    r = fps_rational(fps)
    enc = mezzanine_encoder(kind, ypix)
    from ..compute import split  # noqa: PLC0415

    filt, encode = split((1, 1), total=threads_)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", yuv_layout(ypix)[0], "-s", f"{w}x{h}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-"]
    # tag the frames themselves: an untagged input with tagged output options makes ffmpeg convert the colours
    cmd += ["-filter_threads", str(filt), "-vf", colour.setparams(colour.src_range), *enc.cargs]
    cmd += ["-threads", str(encode), "-pix_fmt", enc.pix_fmt or ypix]
    cmd += ["-colorspace", colour.space, "-color_primaries", colour.primaries, "-color_trc", colour.trc]
    cmd += ["-color_range", colour.src_range, "-an", str(dst)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)


Keep = tuple[tuple[int, int, int, int], np.ndarray, tuple[int, int, int, int], np.ndarray]


def splice(
    yuv: list[np.ndarray],
    layer: np.ndarray,
    box: tuple[int, int, int, int],
    mask: np.ndarray,
    colour,
    ypix: str,
    full: float,  # noqa: ANN001
) -> tuple[list[np.ndarray], Keep]:
    """The retouched frame as YUV planes: the source's planes plus the retouch layer taken through the matrix (YUV is
    linear in the gamma-encoded RGB, so the change converts on its own, without a round trip of the picture). The
    source's samples are kept exactly wherever the mask, grown by 1 px, is 0 (luma) and in every chroma cell with no
    such pixel. Returns the planes and what was kept (luma box + keep map, chroma box + keep map) for the check."""
    _, depth, sx, sy = yuv_layout(ypix)
    kr, kb = _KR_KB.get(colour.matrix, _KR_KB["bt709"])
    one = 2**depth - 1
    sY, sC = (219 * 2 ** (depth - 8), 224 * 2 ** (depth - 8)) if colour.src_range != "pc" else (one, one)
    x0, y0, x1, y1 = box
    # chroma: whole cells covering the box; the change is the mean over the cell's pixels inside the frame
    ph, pw = yuv[1].shape
    cbox = x0 // sx, y0 // sy, min(-(-x1 // sx), pw), min(-(-y1 // sy), ph)
    numbers = full, kr, 1 - kr - kb, kb, 2 * (1 - kb), 2 * (1 - kr), sY, sC, one
    Y, cb, cr, keep, keep_c = native.pick(
        "splice",
        lambda: native.splice(yuv, layer, mask, (box, cbox), numbers, (sx, sy)),
        lambda: _splice_python(yuv, layer, mask, (box, cbox), (full, kr, kb, sY, sC, one), (sx, sy)),
        strict=True,
    )
    return [Y, cb, cr], (box, keep, cbox, keep_c)


def _splice_python(
    yuv: list[np.ndarray],
    layer: np.ndarray,
    mask: np.ndarray,
    boxes: tuple[native.Box, native.Box],
    numbers: tuple[float, ...],
    step: tuple[int, int],
) -> tuple[np.ndarray, ...]:
    (x0, y0, x1, y1), (cx0, cy0, cx1, cy1) = boxes
    full, kr, kb, sY, sC, one = numbers
    sx, sy = step
    d = layer / np.float32(full)
    dy = kr * d[..., 0] + (1 - kr - kb) * d[..., 1] + kb * d[..., 2]
    dcb, dcr = (d[..., 2] - dy) / (2 * (1 - kb)), (d[..., 0] - dy) / (2 * (1 - kr))
    reach = ndi.binary_dilation(np.asarray(mask[y0:y1, x0:x1]).max(-1) > 0, np.ones((3, 3), bool))
    Y = yuv[0].copy()
    reg = Y[y0:y1, x0:x1]
    reg[:] = np.where(reach, np.clip(picture_skin._dither_python(reg + sY * dy, y0, x0), 0, one), reg)
    gh, gw = (cy1 - cy0) * sy, (cx1 - cx0) * sx

    def cells(a: np.ndarray, how: str) -> np.ndarray:
        g = np.zeros((gh, gw), np.float32)
        oy, ox = y0 - cy0 * sy, x0 - cx0 * sx
        hh, ww = min(a.shape[0], gh - oy), min(a.shape[1], gw - ox)
        g[oy : oy + hh, ox : ox + ww] = a[:hh, :ww]
        g = g.reshape(cy1 - cy0, sy, cx1 - cx0, sx)
        return g.max((1, 3)) if how == "any" else g.sum((1, 3))

    valid = np.zeros((y1 - y0, x1 - x0), np.float32) + 1  # pixels of the box (all inside the frame)
    count = np.maximum(cells(valid, "sum"), 1)
    creach = cells(reach.astype(np.float32), "any") > 0
    out = [Y]
    for plane, dc in ((yuv[1], dcb), (yuv[2], dcr)):
        c = plane.copy()
        reg = c[cy0:cy1, cx0:cx1]
        mean = cells(dc * valid, "sum") / count
        c[cy0:cy1, cx0:cx1] = np.where(creach, np.clip(picture_skin._dither_python(reg + sC * mean, cy0, cx0), 0, one), reg)
        out.append(c)
    return (*out, ~reach, ~creach)


def _protected_digest(planes: list[np.ndarray], keep: Keep | None) -> bytes:
    """Consume a private snapshot, zeroing only the samples the splice was allowed to change."""
    if keep is not None:
        (x0, y0, x1, y1), ky, (cx0, cy0, cx1, cy1), kc = keep
        planes[0][y0:y1, x0:x1] *= ky
        for c in (1, 2):
            planes[c][cy0:cy1, cx0:cx1] *= kc
    digest = hashlib.sha256()
    for plane in planes:
        digest.update(plane)
    return digest.digest()


def _source_stamp(rush: Path) -> tuple[int, ...]:
    st = rush.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _protected_match(
    written: Path,
    frames: int,
    fmt: dict,
    keeps: list[Keep | None],
    digests: list[bytes],
    threads_: int,
) -> bool:
    """Check every frame of the closed file against its protected source samples, in order."""
    readback = _decode_yuv(written, 0, frames, None, fmt["colour"], fmt["ypix"], fmt["size"], threads_)
    n = 0
    same = True
    for planes in readback:
        if same and n < frames:
            same = _protected_digest([p.copy() for p in planes], keeps[n]) == digests[n]
        n += 1
    if n != frames:
        raise StageFailed(
            f"skin: {written.name} decoded {n} frames for the outside check; the piece has {frames}",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    return same


def _outside_changed(
    written: Path,
    rush: Path,
    s0: int,
    frames: int,
    fps: float,
    fmt: dict,
    keeps: list[Keep | None],
    threads_: int = 1,
    tail_clone: int = TAIL_CLONE,
) -> int:
    """Samples of the written piece, decoded, that differ from the source decode where the splice kept the source
    (everywhere on frames without a change; outside the grown mask on the others)."""
    size, colour, ypix = fmt["size"], fmt["colour"], fmt["ypix"]
    from ..compute import split  # noqa: PLC0415

    written_threads, source_threads = split((1, 1), total=threads_)
    bad = n = 0
    pairs = zip(
        _decode_yuv(written, 0, frames, None, colour, ypix, size, written_threads),
        _decode_yuv(rush, s0, s0 + frames, fps, colour, ypix, size, source_threads, tail_clone=tail_clone),
    )
    for (a, b), keep in zip(pairs, keeps, strict=False):
        n += 1
        diff = [pa != pb for pa, pb in zip(a, b, strict=True)]
        if keep is not None:
            (x0, y0, x1, y1), ky, (cx0, cy0, cx1, cy1), kc = keep
            diff[0][y0:y1, x0:x1] &= ky
            for c in (1, 2):
                diff[c][cy0:cy1, cx0:cx1] &= kc
        bad += sum(int(np.count_nonzero(dm)) for dm in diff)
    if n != frames:
        raise StageFailed(
            f"skin: {written.name} decoded {n} frames for the outside check; the piece has {frames}",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    return bad


# ------------------------------------------------------------------------------------------------- one piece
# Landmarks that move with the head, not with speech or expression: eye corners, nose bridge and tip, forehead,
# temples and cheekbones (no lips, no jaw). The shimmer meter fits the frame-to-frame motion on these.
STABLE = [33, 133, 362, 263, 6, 168, 197, 195, 5, 4, 10, 151, 9, 127, 356, 234, 454, 93, 323, 116, 345]


def _affine(src_pts: np.ndarray, dst_pts: np.ndarray) -> np.ndarray:
    """(3, 2) least-squares affine map with ``[dst, 1] @ A ~= src`` (current frame -> previous frame coordinates)."""
    idx = [i for i in STABLE if i < len(src_pts)]
    d = np.c_[np.asarray(dst_pts, np.float64)[idx, :2], np.ones(len(idx))]
    return np.linalg.lstsq(d, np.asarray(src_pts, np.float64)[idx, :2], rcond=None)[0]


def warp_prev(prev: np.ndarray, pbox, prev_pts: np.ndarray, box, pts: np.ndarray) -> np.ndarray:  # noqa: ANN001
    """The previous frame's change layer (over ``pbox``) warped onto this frame's ``box`` by the face's motion: an
    affine fit on the stable landmarks, sampled bilinearly (0 where the previous layer has no data)."""
    A = _affine(prev_pts, pts)
    return native.pick("warp", lambda: native.warp(prev, A, pbox[:2], box), lambda: _warp_python(prev, A, pbox, box))


def _warp_python(prev: np.ndarray, A: np.ndarray, pbox, box) -> np.ndarray:  # noqa: ANN001
    x0, y0, x1, y1 = box
    px0, py0 = pbox[0], pbox[1]
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
    sx = xx * A[0, 0] + yy * A[1, 0] + A[2, 0] - px0
    sy = xx * A[0, 1] + yy * A[1, 1] + A[2, 1] - py0
    out = np.empty((y1 - y0, x1 - x0, prev.shape[2]), np.float32)
    for c in range(prev.shape[2]):
        out[..., c] = ndi.map_coordinates(prev[..., c], [sy, sx], order=1, mode="constant", cval=0.0)
    return out


class _Meter:
    """Running sums for the gate measurements of one piece (the outside check runs on the written file).

    Shimmer is temporal instability of the retouch relative to the face: the previous frame's change layer is warped
    to this frame by the face's motion (`warp_prev`) before the difference is taken. The fixed-position difference is
    kept as ``shimmer_static`` (informational: it also counts the layer simply moving with the face)."""

    def __init__(self, full: float):
        self.full = full
        self.first_change = None
        self.last_change = 0.0
        self.n_skin = 0
        self.change = 0.0
        self.var_in = 0.0
        self.var_out = 0.0
        self.shim = 0.0
        self.shim_static = 0.0
        self.n_shim = 0
        self.quality_samples = 0
        self.softness = float("inf")
        self.hf_in = 0.0
        self.hf_out = 0.0
        self.patch_gradient = 0.0
        self.prev: tuple[np.ndarray, tuple[int, int, int, int], np.ndarray] | None = None

    def add(self, src: np.ndarray, out: np.ndarray, mask: np.ndarray, layer: np.ndarray | None, box, pts=None) -> None:  # noqa: ANN001
        if layer is None:
            self._boundary(0.0)
            self.prev = None
            return
        x0, y0, x1, y1 = box
        m = mask[y0:y1, x0:x1]
        skin = (np.maximum(m[..., 0], m[..., 1]) if m.shape[-1] == 2 else m.max(-1)) >= 0.5
        a, b = src[y0:y1, x0:x1], out[y0:y1, x0:x1]
        at = np.flatnonzero(skin)
        if not at.size:
            self._boundary(0.0)
            self.prev = None
            return

        def difference(delta: np.ndarray) -> float:
            # All three sums select the same RGB triples in row order. Keep NumPy's original sum.
            np.abs(delta, out=delta)
            return float(delta.reshape(-1, 3).take(at, axis=0).sum()) / (3 * self.full)

        ns = at.size
        self.n_skin += ns
        change = difference(b.astype(np.float32) - a)
        self.change += change
        self._boundary(change / ns)
        ya, yb = luma(a), luma(b)
        la, lb = ndi.laplace(ya), ndi.laplace(yb)
        self.var_in += float(la[skin].var()) * ns
        self.var_out += float(lb[skin].var()) * ns
        if self.quality_samples < 12:
            fw = face_width(pts) if pts is not None else max(x1 - x0, 1)
            self.softness = min(self.softness, mask_edge_width(m) / max(fw, 1.0))
            sigma = max(1.5, 0.0045 * fw)
            ha = ya - ndi.gaussian_filter(ya, sigma, mode="reflect")
            hb = yb - ndi.gaussian_filter(yb, sigma, mode="reflect")
            self.hf_in += float(np.square(ha[skin]).sum())
            self.hf_out += float(np.square(hb[skin]).sum())
            # A gradient of the raw 8-bit difference map measures quantisation: one rounded code changing beside an
            # unchanged pixel is already larger than the patch limit.  Average at roughly 1.5 px on a 480 px face
            # first.  Normalising by the filtered skin support prevents the zero change outside the mask from being
            # pulled into the measurement; a constant retouch therefore stays constant right up to its soft mask.
            patch_sigma = float(np.clip(1.5 * fw / 480.0, 1.0, 2.0))
            diff = (yb - ya) / 255.0
            support = ndi.gaussian_filter(skin.astype(np.float32), patch_sigma, mode="constant")
            smooth = ndi.gaussian_filter(diff * skin, patch_sigma, mode="constant") / np.maximum(support, 1e-4)
            dy, dx = np.gradient(smooth)
            measured = skin & (support >= 0.5)
            # A correction following a natural crease is not evidence of a patch on flat skin.
            source_gradient = np.hypot(*np.gradient(ndi.gaussian_filter(ya, patch_sigma) / 255.0))
            flat = measured & (ndi.maximum_filter(source_gradient, size=5) < 0.01)
            gradients = np.hypot(dx, dy)[flat]
            if gradients.size:
                self.patch_gradient = max(self.patch_gradient, float(np.percentile(gradients, 99)))
            self.quality_samples += 1
        if self.prev is not None:
            pl, pbox, ppts = self.prev
            px0, py0, px1, py1 = pbox
            ix0, iy0, ix1, iy1 = max(x0, px0), max(y0, py0), min(x1, px1), min(y1, py1)
            here = np.zeros_like(layer)  # the previous layer placed in this frame's box (0 where it had none)
            if ix1 > ix0 and iy1 > iy0:
                here[iy0 - y0 : iy1 - y0, ix0 - x0 : ix1 - x0] = pl[iy0 - py0 : iy1 - py0, ix0 - px0 : ix1 - px0]
            static = difference(layer - here)
            moved = warp_prev(pl, pbox, ppts, box, pts) if pts is not None and ppts is not None else here
            self.shim += difference(layer - moved)
            self.shim_static += static
            self.n_shim += ns
        self.prev = (layer, box, None if pts is None else np.asarray(pts, np.float32))

    def _boundary(self, change) -> None:  # noqa: ANN001 - device scalars stay on the GPU until result()
        if self.first_change is None:
            self.first_change = change
        self.last_change = change

    def result(self) -> dict:
        r = lambda v: round(float(v), 7)  # noqa: E731
        return {
            "first_change": r(self.first_change if self.first_change is not None else 0.0),
            "last_change": r(self.last_change),
            "change_mean": r(self.change / self.n_skin) if self.n_skin else 0.0,
            "texture": round(self.var_out / self.var_in, 5) if self.var_in > 0 else 1.0,
            "texture_kept": round(self.hf_out / self.hf_in, 5) if self.hf_in > 0 else 1.0,
            "mask_softness": round(self.softness if np.isfinite(self.softness) else 1.0, 5),
            "patch_gradient": r(self.patch_gradient),
            "quality_samples": self.quality_samples,
            "shimmer": r(self.shim / self.n_shim) if self.n_shim else 0.0,
            "shimmer_static": r(self.shim_static / self.n_shim) if self.n_shim else 0.0,
        }


def _moved(state: Carry | None, pts: np.ndarray, pts_prev: np.ndarray | None) -> Carry | None:
    """The previous frame's carry state resampled into this frame's coordinates (over the same box) by the face's
    motion: the sub-pixel affine fit on the stable landmarks that the shimmer meter uses (`warp_prev`)."""
    if state is None or pts_prev is None:
        return None
    d, box = state
    return warp_prev(d, box, pts_prev, box, pts), box


def _as_rgb8(a: np.ndarray, full: float) -> np.ndarray:
    """A frame on the 0..``full`` scale as 8-bit RGB (for the live frame only)."""
    if a.dtype == np.uint8:
        return a
    return np.clip(np.asarray(a, np.float32) * (255.0 / full), 0, 255).astype(np.uint8)


def work_shape(size: tuple[int, int], work_height: int) -> tuple[int, int] | None:
    """(h, w) of the copy ``skin.work_height`` has skin work on for frames of ``size`` (w, h), or None when the frame
    is no taller than that (or the key is 0): then the frame itself is used, exactly as without the key."""
    w, h = size
    if work_height <= 0 or h <= work_height:
        return None
    return int(work_height), max(2, round(w * work_height / h))


def _downscale(frame: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """``frame`` (RGB uint8 or uint16) area-averaged to ``shape`` (h, w), same dtype."""
    h, w = shape
    try:
        import cv2  # type: ignore[import-not-found]  # noqa: PLC0415

        return cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
    except ImportError:
        from PIL import Image  # noqa: PLC0415

        chans = [
            np.asarray(Image.fromarray(np.ascontiguousarray(frame[..., c], np.float32), "F").resize((w, h), Image.BOX))
            for c in range(frame.shape[2])
        ]
        return np.clip(np.rint(np.dstack(chans)), 0, np.iinfo(frame.dtype).max).astype(frame.dtype)


def _smooth_landmarks(pts: np.ndarray, prev: np.ndarray) -> np.ndarray:
    # Speech can move the lips substantially while the median landmark motion stays near zero.
    smoothed = LANDMARK_EMA * prev + (1 - LANDMARK_EMA) * pts
    smoothed[FEATURES["lips"]] = pts[FEATURES["lips"]]
    return smoothed


def _mask_extent(pts: np.ndarray, shape: tuple[int, ...], feather: float, previous: native.Box | None) -> native.Box:
    """The mask is zero outside the union of face boxes since tracking last reset."""
    x, y, r, b = face_box(pts, shape, max(picture_skin.FEATHER, feather))
    if previous is None:
        return x, y, r, b
    left, top, right, bottom = previous
    return min(x, left), min(y, top), max(r, right), max(b, bottom)


def _retouch_piece(
    rush: Path,
    s0: int,
    frames: int,
    fps: float,
    dst: Path,
    models,
    params: dict,
    fmt: dict,
    workers: int | None = None,
    matte: Path | None = None,
    tail_clone: int = TAIL_CLONE,
) -> dict:  # noqa: ANN001
    """Retouch one piece's frames into ``dst`` with a landmarker fresh for this piece (``models[0]`` makes one, so
    the pixels never depend on which pieces ran before); returns its record (frames with a face, measurements)."""
    new_landmarker, segmenter = models
    from ..compute import split  # noqa: PLC0415

    budget = frame_workers(workers, reserve=0)
    frame_threads, rgb_threads, yuv_threads, encode_threads = split((3, 1, 1, 1), total=budget)
    size, colour, pix, ypix, kind = fmt["size"], fmt["colour"], fmt["pix"], fmt["ypix"], fmt["kind"]
    # skin.work_height: landmarks, mask and retouch on a smaller copy; the change is applied at full resolution
    small = work_shape(size, int(params.get("work_height") or 0))
    up = np.array([size[0] / small[1], size[1] / small[0]], np.float32) if small else None
    full = 65535.0 if pix == "rgb48le" else 255.0
    tmp = dst.with_name(f".{dst.stem}.part{dst.suffix}")
    meter = _Meter(full)
    source_stamp = _source_stamp(rush) if mezzanine_encoder(kind, ypix).lossless else None
    originals: deque[list[np.ndarray]] = deque()
    digests: list[bytes] = []
    keeps: list[Keep | None] = []
    mask_prev = seg = state = track_prev = carry_prev = None
    n = faces = 0
    landmarker = new_landmarker()
    with tempfile.TemporaryFile() as err:
        proc = _encoder(tmp, size, fps, colour, ypix, kind, err, encode_threads)
        assert proc.stdin is not None
        try:
            pictures = zip(
                _decode(rush, s0, s0 + frames, fps, colour, pix, size, rgb_threads, tail_clone=tail_clone),
                _decode_yuv(rush, s0, s0 + frames, fps, colour, ypix, size, yuv_threads, tail_clone=tail_clone),
            )
            mattes = read_alpha(matte, threads_=rgb_threads) if matte is not None else (None for _ in range(frames))
            frames_in = zip(pictures, mattes)
            try:
                import cv2  # type: ignore[import-not-found]  # noqa: PLC0415

                cv2.setNumThreads(1)  # frame workers own parallelism; avoid nested OpenCV pools
            except ImportError:
                pass

            def inputs():  # noqa: ANN202
                nonlocal mask_prev, seg, track_prev
                extent = None
                for i, ((frame, yuv), subject) in enumerate(frames_in):
                    if source_stamp is not None:
                        # Freeze the source before any processing. Only the bounded set of frames in flight
                        # waits for the splice to tell us which luma and chroma samples to hash.
                        originals.append([p.copy() for p in yuv])
                    work = frame if small is None else _downscale(frame, small)
                    pts = landmarker.detect(work if pix == "rgb24" else (work >> 8).astype(np.uint8), round(i * 1000 / fps))
                    mask = None
                    fw = 0.0
                    reset = pts is None
                    if pts is None:
                        track_prev = mask_prev = None
                    else:
                        fw = face_width(pts)
                        if track_prev is not None:
                            jump = float(np.median(np.linalg.norm(pts - track_prev, axis=1))) / max(fw, 1.0)
                            if jump < JUMP:
                                pts = _smooth_landmarks(pts, track_prev)
                                reset = False
                            else:
                                mask_prev = None  # the face moved fast: no lagging mask or carried change
                                reset = True
                        if segmenter is not None and (seg is None or i % SEG_EVERY == 0):
                            seg = _segment(segmenter, work, pts, seg)
                        extent = _mask_extent(pts, work.shape, params["feather"], None if mask_prev is None else extent)
                        mask = skin_mask(
                            work,
                            pts,
                            seg,
                            mask_prev,
                            protect_beard=params["protect_beard"],
                            feather=params["feather"],
                            extent=extent,
                        )
                        if subject is not None:
                            sub = np.asarray(subject, np.float32)
                            if small is not None:
                                sub = mask_resize(sub[..., None], small)[..., 0]
                            x, y, r, b = extent
                            mask[y:b, x:r] *= sub[y:b, x:r, None]
                        mask_prev = mask
                        track_prev = pts
                    yield i, frame, work, yuv, pts, mask, fw, reset, extent

            def prepare(item):  # noqa: ANN001, ANN202
                i, frame, work, yuv, pts, mask, fw, reset, extent = item
                prepared = (
                    retouch_layer_prepare(work, mask, fw, params["strength"], params["redness"], extent=extent)
                    if mask is not None
                    else None
                )
                return i, frame, yuv, pts, mask, prepared, reset

            def resolve(item):  # noqa: ANN001, ANN202
                nonlocal carry_prev, state
                i, frame, yuv, pts, mask, prepared, reset = item
                if prepared is None or pts is None:
                    state = carry_prev = None
                    return i, frame, yuv, pts, mask, None
                if reset:
                    state = None
                resolved, state = retouch_layer_resolve(prepared, prev=_moved(state, pts, carry_prev), carry=CARRY)
                carry_prev = pts
                return i, frame, yuv, pts, mask, resolved

            def finish(item):  # noqa: ANN001, ANN202
                i, frame, yuv, pts, mask, resolved = item
                if small is not None and pts is not None and mask is not None:
                    # back to the source's size: landmarks for the meter, the mask, and the change on the full frame
                    pts, mask = pts * up, mask_resize(mask, frame.shape[:2])
                    if resolved is not None:
                        resolved = retouch_layer_upscale(resolved, frame, mask)
                rendered = retouch_layer_render(resolved) if resolved is not None else (frame.copy(), None, (0, 0, 0, 0))
                return i, frame, yuv, pts, mask, rendered

            for _i, frame, yuv, pts, mask, rendered in ordered_frame_pipeline(
                inputs(), prepare, resolve, finish, workers=frame_threads, thread_name_prefix="rushes-skin"
            ):
                planes, keep = yuv, None
                out, layer, box = rendered
                if pts is None or mask is None:
                    meter.add(frame, frame, np.zeros((1, 1, 2), np.float32), None, (0, 0, 0, 0))
                else:
                    meter.add(frame, out, mask, layer, box, pts)
                    if layer is not None:
                        planes, keep = splice(yuv, layer, box, mask, colour, ypix, full)
                    faces += 1
                shown = frame if pts is None else out
                tick(_i + 1, image=lambda s=shown: _as_rgb8(s, full))  # progress inside the piece (throttled)
                if source_stamp is not None:
                    digests.append(_protected_digest(originals.popleft(), keep))
                    keeps.append(keep)
                try:
                    for pl in planes:
                        proc.stdin.write(memoryview(np.ascontiguousarray(pl)).cast("B"))
                except BrokenPipeError:
                    break
                n += 1
        except BaseException:
            proc.kill()
            proc.wait()
            tmp.unlink(missing_ok=True)
            raise
        finally:
            landmarker.close()
        proc.stdin.close()
        if proc.wait() != 0:
            err.seek(0)
            tmp.unlink(missing_ok=True)
            raise StageFailed(
                f"skin: encoding {dst.name} failed: {err.read().decode(errors='replace').strip()[-400:]}",
                detail="A retouched clip could not be saved.",
            )
    if n != frames:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"skin: piece {dst.stem} decoded {n} frames; the piece has {frames}",
            kind="gate_failed",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    outside = None
    if source_stamp is not None:
        same = _protected_match(tmp, frames, fmt, keeps, digests, budget)
        outside = 0
        if not same or _source_stamp(rush) != source_stamp:
            # A mismatch needs an exact sample count. A changed recording needs a fresh source read too.
            outside = _outside_changed(tmp, rush, s0, frames, fps, fmt, keeps, budget, tail_clone)
            if not same and not outside:
                raise StageFailed(
                    f"skin: inconsistent read-back of {tmp.name} during the outside check",
                    detail="The protected samples of a processed clip could not be verified.",
                    reportable=True,
                )
    put_in_place(tmp, dst)
    return {"face_frames": faces, "matte": matte is not None, **meter.result(), "outside_changed": outside}


def _retouch_piece_torch(
    rush: Path,
    s0: int,
    frames: int,
    fps: float,
    dst: Path,
    models,
    params: dict,
    fmt: dict,
    device,
    workers: int | None = None,
    matte: Path | None = None,
    tail_clone: int = TAIL_CLONE,
    hwdec: list[str] | None = None,
) -> dict:  # noqa: ANN001
    """`_retouch_piece` with every per-frame filter on a torch device (`rushes.picture.skin_torch`, issue 61): the same
    landmarks, tracking, mask, carry, splice and measurements, so the record and the written piece match the NumPy
    path to float32 rounding.

    The work is a pipeline of threads, each a few frames ahead of the next, so no step waits on another: the RGB and
    the YUV decode (``hwdec``: the decoder's hardware arguments, from `_hw_decode`), the landmarks and tracking, the
    segmenter, this thread queueing the device work, and a writer that takes the retouched boxes back to the host and
    feeds the encoder. The device work of a frame waits for nothing on the host: the mask's box is read a frame later
    (`SkinTorch.box_stats`), the gate sums stay on the device, uploads go through pinned memory, and only the changed
    boxes come back. The lossless-outside check fingerprints the planes on the device as they are written and
    compares the decoded file against them (`_outside_changed_torch`), so the source is not decoded a second time."""
    from ..picture import skin_torch as gt  # noqa: PLC0415

    new_landmarker, segmenter = models
    from ..compute import split  # noqa: PLC0415

    budget = frame_workers(workers, reserve=0)
    # the RGB decode's colour conversion is the costliest CPU step per frame, then the lossless encode
    rgb_threads, yuv_threads, encode_threads = split((3, 1, 2), total=budget)
    size, colour, pix, ypix, kind = fmt["size"], fmt["colour"], fmt["pix"], fmt["ypix"], fmt["kind"]
    full = 65535.0 if pix == "rgb48le" else 255.0
    _, depth, sx, sy = yuv_layout(ypix)
    kr, kb = _KR_KB.get(colour.matrix, _KR_KB["bt709"])
    one = 2**depth - 1
    sY, sC = (219 * 2 ** (depth - 8), 224 * 2 ** (depth - 8)) if colour.src_range != "pc" else (one, one)
    eng = gt.SkinTorch(device, size, full)
    # skin.work_height: landmarks, mask and retouch on a smaller copy; the change is applied at full resolution
    small = work_shape(size, int(params.get("work_height") or 0))
    up = np.array([size[0] / small[1], size[1] / small[0]], np.float32) if small else None
    work_eng = gt.SkinTorch(device, (small[1], small[0]), full) if small else eng
    tmp = dst.with_name(f".{dst.stem}.part{dst.suffix}")
    lossless = mezzanine_encoder(kind, ypix).lossless
    meter = gt.Meter(full)
    keeps: list = []
    digests: list = []
    pipe = _Pipe()
    landmarker = new_landmarker()

    def decoded():  # noqa: ANN202 - (i, (RGB frame, YUV planes, matte or None)), each decode on its own thread
        rgb = pipe.ahead(
            _decode(rush, s0, s0 + frames, fps, colour, pix, size, rgb_threads, tail_clone=tail_clone, hwdec=hwdec),
            "rushes-skin-rgb",
        )
        yuv = pipe.ahead(
            _decode_yuv(rush, s0, s0 + frames, fps, colour, ypix, size, yuv_threads, tail_clone=tail_clone, hwdec=hwdec),
            "rushes-skin-yuv",
        )
        mattes = read_alpha(matte, threads_=rgb_threads) if matte is not None else (None for _ in range(frames))
        try:
            yield from enumerate(zip(rgb, yuv, mattes))
        finally:
            rgb.close()
            yuv.close()

    def landmarks(items):  # noqa: ANN001, ANN202 - landmarks and tracking: CPU, in frame order
        track_prev = None
        for i, (frame, yuv, subject) in items:
            work = frame if small is None else _downscale(frame, small)
            pts = landmarker.detect(work if pix == "rgb24" else (work >> 8).astype(np.uint8), round(i * 1000 / fps))
            reset, fw = pts is None, 0.0
            if pts is None:
                track_prev = None
            else:
                fw = face_width(pts)
                if track_prev is not None:
                    jump = float(np.median(np.linalg.norm(pts - track_prev, axis=1))) / max(fw, 1.0)
                    if jump < JUMP:
                        pts = _smooth_landmarks(pts, track_prev)
                        reset = False
                    else:
                        reset = True
                track_prev = pts
            yield i, frame, work, yuv, subject, pts, fw, reset

    def segments(items):  # noqa: ANN001, ANN202 - the segmenter map, every SEG_EVERY-th frame with a face
        seg = None
        for i, frame, work, yuv, subject, pts, fw, reset in items:
            if pts is not None and segmenter is not None and (seg is None or i % SEG_EVERY == 0):
                seg = _segment(segmenter, work, pts, seg)
            yield i, frame, work, yuv, subject, pts, fw, reset, seg

    mask_prev = state = carry_prev = None
    faces = 0

    def queue_mask(item):  # noqa: ANN001, ANN202 - frame N: upload, the mask, and its box asked for (no wait)
        nonlocal mask_prev
        i, frame, work, yuv, subject, pts, fw, reset, seg = item
        yt = [eng.upload(pl) for pl in yuv]
        if pts is None:
            mask_prev = None
            return item, yt, None, None, None, None
        if reset:
            mask_prev = None  # the face moved fast: no lagging mask or carried change
        ft = eng.upload(frame)
        wt = ft if small is None else work_eng.upload(work)
        mask = work_eng.mask(wt, pts, seg, mask_prev, protect_beard=params["protect_beard"], feather=params["feather"])
        if subject is not None:
            sub = eng.upload(np.asarray(subject, np.float32))[None]
            mask = mask * (sub if small is None else gt.mask_resize(sub, small))
        mask_prev = mask
        return item, yt, ft, wt, mask, work_eng.box_stats(mask)

    def queue_retouch(masked):  # noqa: ANN001, ANN202 - frame N-1: retouch, meter, splice, fingerprint, download
        nonlocal state, carry_prev, faces
        (i, frame, _work, yuv, _subject, pts, fw, reset, _seg), yt, ft, wt, mask, stats = masked
        planes, boxes, down, shown = yt, None, None, frame
        if pts is None:
            state = carry_prev = None
            meter.add(None, None, None, None, (0, 0, 0, 0))
        else:
            prepared = work_eng.prepare(wt, mask, fw, params["strength"], params["redness"], stats=stats)
            if reset:
                state = None
            resolved, state = work_eng.resolve(prepared, prev=work_eng.moved(state, pts, carry_prev), carry=CARRY)
            carry_prev = pts
            if small is not None:  # back to the source's size: landmarks for the meter, the mask, the change
                pts, mask = pts * up, gt.mask_resize(mask, (size[1], size[0]))
                resolved = eng.upscale(resolved, small, ft, mask)
            out, layer = eng.render(resolved, params["strength"])
            meter.add(ft, out, mask, layer, resolved.box, pts)
            if layer is not None:
                planes, (box, keep_y, cbox, keep_c) = eng.splice(yt, layer, resolved.box, mask, kr, kb, sY, sC, one, sx, sy)
                (x0, y0, x1, y1), (cx0, cy0, cx1, cy1) = box, cbox
                boxes = (box, cbox)
                down = gt.Download(
                    [planes[0][y0:y1, x0:x1], planes[1][cy0:cy1, cx0:cx1], planes[2][cy0:cy1, cx0:cx1],
                     gt.pack_bits(keep_y), gt.pack_bits(keep_c)]
                )  # fmt: skip
                shown = (frame, out, resolved.box)
            faces += 1
        if lossless:
            digests.append(eng.digest(planes))
        return i, yuv, boxes, down, shown

    broken: list[bool] = []

    def write(job, stdin) -> None:  # noqa: ANN001 - the writer thread: the changed boxes into the source's planes
        i, yuv, boxes, down, shown = job
        planes, keep = yuv, None
        if down is not None:
            (x0, y0, x1, y1), (cx0, cy0, cx1, cy1) = boxes
            ry, rb, rr, ky, kc = down.get()
            planes = [pl.copy() for pl in yuv]
            planes[0][y0:y1, x0:x1] = ry
            planes[1][cy0:cy1, cx0:cx1] = rb
            planes[2][cy0:cy1, cx0:cx1] = rr
            keep = (boxes[0], ky, boxes[1], kc)  # packed: unpacked only if the outside check has to count
        tick(i + 1, image=lambda s=shown: _as_rgb8(_composed(s), full))  # live frame, built only when shown
        keeps.append(keep)
        if broken:
            return
        try:
            for pl in planes:
                stdin.write(np.ascontiguousarray(pl).data)
        except BrokenPipeError:  # the encoder stopped: its own error is reported below
            broken.append(True)

    # one CUDA stream per piece: the pieces retouched at once queue their kernels side by side, and a host read of one
    # piece's result waits for that piece's work only
    stream = torch_stream(device)
    n = 0
    with tempfile.TemporaryFile() as err, stream_scope(stream):
        proc = _encoder(tmp, size, fps, colour, ypix, kind, err, encode_threads)
        assert proc.stdin is not None
        writer = _Writer(write, proc.stdin, pipe.stop)
        items = pipe.ahead(segments(pipe.ahead(landmarks(decoded()), "rushes-skin-landmarks")), "rushes-skin-segment")
        try:
            pending = None
            for item in items:
                masked = queue_mask(item)
                if pending is not None:
                    writer.put(queue_retouch(pending))
                    n += 1
                pending = masked
            if pending is not None:
                writer.put(queue_retouch(pending))
                n += 1
            writer.finish()
        except BaseException:
            writer.abandon()
            proc.kill()
            proc.wait()
            tmp.unlink(missing_ok=True)
            raise
        finally:
            items.close()
            pipe.close()  # every thread has ended before the landmarker is closed
            landmarker.close()
        proc.stdin.close()
        if proc.wait() != 0:
            err.seek(0)
            tmp.unlink(missing_ok=True)
            raise StageFailed(
                f"skin: encoding {dst.name} failed: {err.read().decode(errors='replace').strip()[-400:]}",
                detail="A retouched clip could not be saved.",
            )
        if n != frames:
            tmp.unlink(missing_ok=True)
            raise StageFailed(
                f"skin: piece {dst.stem} decoded {n} frames; the piece has {frames}",
                kind="gate_failed",
                detail="A processed clip no longer matches the length of the original.",
                reportable=True,
            )
        outside = None
        if lossless:
            outside = _outside_changed_torch(eng, tmp, fmt, digests, budget)
            if outside:  # a fingerprint differs: count the differing samples exactly, against a fresh source decode
                exact = [None if k is None else (k[0], _unpack(k[1], k[0]), k[2], _unpack(k[3], k[2])) for k in keeps]
                outside = _outside_changed(tmp, rush, s0, frames, fps, fmt, exact, budget, tail_clone)
    put_in_place(tmp, dst)
    return {"face_frames": faces, "matte": matte is not None, **meter.result(), "outside_changed": outside}


PROCESS_DEVICES = ("cuda", "mps")  # devices whose pieces run in processes of their own when several run at once


def piece_processes(device, conc: int, models) -> bool:  # noqa: ANN001
    """Whether the torch path retouches each piece in a process of its own: on a GPU, with several pieces at once and
    models that can be reopened there. A piece's device work is thousands of small kernel launches per frame, queued
    from Python: pieces sharing one interpreter take turns on its lock (four of them ran no faster than one on an L4),
    while processes queue in parallel. The pixels are the same; a piece's segmenter is then its own (it keeps no
    state between frames), and live preview frames show the source."""
    seg = models[1]
    return (
        conc > 1
        and device is not None
        and device.type in PROCESS_DEVICES
        and (seg is None or isinstance(getattr(seg, "inner", None), _Segmenter))
    )


def _piece_main(conn, args: dict, quiet: bool) -> None:  # noqa: ANN001
    """`_retouch_piece_proc`'s process: open the models, run the piece with its progress relayed, send the result."""
    import traceback  # noqa: PLC0415

    import torch  # noqa: PLC0415

    from .. import events, util  # noqa: PLC0415

    util.QUIET = quiet
    seg = None
    try:
        seg_path = args.pop("seg")
        seg = _Segmenter(seg_path) if seg_path else None
        args["models"] = (args.pop("new_landmarker"), seg)
        args["device"] = torch.device(args["device"])
        cap_gb = args.pop("gpu_cap_gb", None)
        if cap_gb:  # this process's share of a GPU that shares host RAM (`cap_shared_gpu_memory`)
            cap_shared_gpu_memory(args["device"], cap_gb)
        with events.relay(lambda m: conn.send(("tick", m["frames"]))):
            out = _retouch_piece_torch(**args)
        conn.send(("ok", out))
    except BaseException as e:  # noqa: BLE001 - every failure goes back to the stage
        conn.send(("err", (type(e).__name__, str(getattr(e, "message", e)), getattr(e, "fix", ""), traceback.format_exc())))
    finally:
        if seg is not None:
            seg.close()
        conn.close()


def _retouch_piece_proc(models, device, **args) -> dict:  # noqa: ANN001, ANN003
    """`_retouch_piece_torch` in a spawned process of its own (`piece_processes`): the same arguments and result; its
    progress ticks come back to the open piece. A failure there fails the stage here, with its traceback logged."""
    import multiprocessing  # noqa: PLC0415

    from .. import procs, util  # noqa: PLC0415

    mp = multiprocessing.get_context("spawn")
    recv, send = mp.Pipe(duplex=False)
    seg = models[1]
    args |= {"new_landmarker": models[0], "seg": seg.inner.path if seg is not None else None, "device": str(device)}
    args["gpu_cap_gb"] = shared_gpu_cap_gb(args["fmt"]["size"])
    proc = mp.Process(target=_piece_main, args=(send, args, util.QUIET), name="rushes-skin-piece", daemon=True)
    with procs.installed_modules_only():
        proc.start()
    send.close()
    try:
        while True:
            try:
                kind, val = recv.recv()
            except EOFError:
                break
            if kind == "tick":
                tick(val)
            elif kind == "ok":
                return val
            else:
                name, message, fix, tb = val
                log(f"skin: the piece's process failed:\n{tb}")
                raise StageFailed(f"skin: {name}: {message}", fix=fix or "", detail="Retouching stopped before a clip was ready.")
        proc.join()
        raise StageFailed(
            f"skin: the process retouching a piece ended without a result (exit code {proc.exitcode})",
            detail="Retouching stopped before a clip was ready.",
        )
    finally:
        recv.close()
        if proc.is_alive():
            proc.terminate()
        proc.join()


HWDEC_CHECK_FRAMES = 3


def _hw_decode(ctx: Ctx, rush: Path, fmt: dict, fps: float) -> list[str]:
    """FFmpeg's CUDA decoder (NVDEC) arguments for the torch path's decodes, or ``[]`` for the software decoder.

    Used only when ``hardware.accel`` allows it and the first frames, decoded both ways through the same conform and
    conversion, are byte-identical (H.264 / HEVC decoding is exact by the standard, and FFmpeg falls back to software
    for profiles NVDEC lacks; the check also covers the NV12 hand-over before the conversion). The pixels, the range
    cache key and the outside check are the same either way; the CPU is left to the landmarks and the encoder."""
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    from ..hardware import decoder_args  # noqa: PLC0415

    args = decoder_args(str(ctx.p("hardware.accel", "auto")), ctx.caps)
    if args[:2] != ["-hwaccel", "cuda"]:
        return []
    size, colour, pix, ypix = fmt["size"], fmt["colour"], fmt["pix"], fmt["ypix"]
    n = HWDEC_CHECK_FRAMES

    def grab(job: tuple[bool, list[str]]) -> bytes:
        yuv, hw = job
        if yuv:
            frames = _decode_yuv(rush, 0, n, fps, colour, ypix, size, 1, hwdec=hw)
            return b"".join(np.ascontiguousarray(p).tobytes() for planes in frames for p in planes)
        return b"".join(np.ascontiguousarray(f).tobytes() for f in _decode(rush, 0, n, fps, colour, pix, size, 1, hwdec=hw))

    jobs = [(yuv, hw) for yuv in (False, True) for hw in ([], args)]
    with ThreadPoolExecutor(len(jobs)) as pool:
        sw_rgb, hw_rgb, sw_yuv, hw_yuv = pool.map(grab, jobs)
    if sw_rgb and sw_yuv and sw_rgb == hw_rgb and sw_yuv == hw_yuv:
        log("skin: decoding on the GPU (NVDEC; the first frames match the software decode byte for byte)")
        return args
    log("skin: software decode (the GPU decoder is unavailable here or its frames differ)")
    return []


def _unpack(bits: np.ndarray, box) -> np.ndarray:  # noqa: ANN001
    """`skin_torch.pack_bits` undone for a keep map over ``box`` (x0, y0, x1, y1)."""
    x0, _y0, x1, _y1 = box
    return np.unpackbits(bits, axis=1, bitorder="little")[:, : x1 - x0].astype(bool)


def _outside_changed_torch(eng, written: Path, fmt: dict, digests: list, threads_: int = 1) -> int:  # noqa: ANN001
    """Frames of the written piece whose decoded planes differ from what was written (`SkinTorch.digest` of each,
    computed on the device as the frame was queued): 0 when the file decodes to exactly those planes, so it holds the
    source's samples wherever the splice kept them. The written planes are the source's planes outside the splice's
    reach by construction, so this proves what `_outside_changed` counts without decoding the source again; when a
    frame differs (or the count is off), the caller counts the differing samples exactly with `_outside_changed`."""
    import torch  # noqa: PLC0415

    bad = torch.zeros((), dtype=torch.int64, device=eng.device)
    n = 0
    pipe = _Pipe()
    decode = _decode_yuv(written, 0, len(digests), None, fmt["colour"], fmt["ypix"], fmt["size"], threads_)
    planes = pipe.ahead(decode, "rushes-skin-check")
    try:
        for got, want in zip(planes, digests, strict=False):
            bad += (eng.digest([eng.upload(p) for p in got]) != want).any()
            n += 1
    finally:
        planes.close()
        pipe.close()
    return int(bad) + abs(len(digests) - n)


class _Failed:
    def __init__(self, error: BaseException):
        self.error = error


_END = object()


class _Pipe:
    """The threads of one piece's pipeline (`ahead`) and the event that stops them all (`close`)."""

    def __init__(self) -> None:

        self.stop = threading.Event()
        self.threads: list = []

    def ahead(self, items, name: str, depth: int = 3):  # noqa: ANN001, ANN201
        """Iterate ``items`` on a thread of its own, up to ``depth`` items ahead of the caller (with the caller's
        context variables, so progress ticks reach the open piece). Its exceptions are raised in the caller; the
        caller closing this early (its thread only) or `close` (all of them) ends the thread and closes ``items`` (a
        decode's ffmpeg is stopped there)."""
        import contextvars  # noqa: PLC0415
        import queue  # noqa: PLC0415

        q: queue.Queue = queue.Queue(depth)
        closed = threading.Event()
        stop = self.stop

        def put(x) -> bool:  # noqa: ANN001
            while not stop.is_set() and not closed.is_set():
                try:
                    q.put(x, timeout=0.1)
                    return True
                except queue.Full:
                    pass
            return False

        def run() -> None:
            try:
                for x in items:
                    if not put(x):
                        break
                else:
                    put(_END)
            except BaseException as e:  # noqa: BLE001 - handed to the caller, which raises it
                put(_Failed(e))
            finally:
                close = getattr(items, "close", None)
                if close is not None:
                    close()

        t = threading.Thread(target=contextvars.copy_context().run, args=(run,), name=name, daemon=True)
        self.threads.append(t)
        t.start()

        def consume():  # noqa: ANN202
            try:
                while True:
                    try:
                        x = q.get(timeout=0.2)
                    except queue.Empty:
                        if t.is_alive() or not q.empty():
                            continue
                        return  # stopped by `close`
                    if x is _END:
                        return
                    if isinstance(x, _Failed):
                        raise x.error
                    yield x
            finally:
                closed.set()

        return consume()

    def close(self, timeout: float = 30.0) -> None:
        """Stop every thread and wait for them (so nothing still uses the landmarker when it is closed)."""
        self.stop.set()
        for t in self.threads:
            t.join(timeout)


class _Writer:
    """A thread that runs ``write(job, stdin)`` for each job in order (the encoder's pipe and the host copies off the
    device thread). Its error is raised in the caller at the next `put` or at `finish`."""

    def __init__(self, write, stdin, stop, depth: int = 4):  # noqa: ANN001
        import contextvars  # noqa: PLC0415
        import queue  # noqa: PLC0415

        self.q: queue.Queue = queue.Queue(depth)
        self.error: BaseException | None = None
        self.stop = stop
        self.write, self.stdin = write, stdin
        self.thread = threading.Thread(
            target=contextvars.copy_context().run, args=(self._run,), name="rushes-skin-write", daemon=True
        )
        self.thread.start()

    def _run(self) -> None:
        import queue  # noqa: PLC0415

        while True:
            try:
                job = self.q.get(timeout=0.2)
            except queue.Empty:
                if self.stop.is_set():
                    return
                continue
            if job is _END:
                return
            try:
                self.write(job, self.stdin)
            except BaseException as e:  # noqa: BLE001 - raised in the device thread
                self.error = e
                self.stop.set()
                return

    def _check(self) -> None:
        if self.error is not None:
            raise self.error

    def put(self, job) -> None:  # noqa: ANN001
        import queue  # noqa: PLC0415

        while True:
            self._check()
            if not self.thread.is_alive():
                raise StageFailed(
                    "skin: the frame writer stopped early",
                    detail="A processed clip no longer matches the length of the original.",
                    reportable=True,
                )
            try:
                self.q.put(job, timeout=0.2)
                return
            except queue.Full:
                pass

    def finish(self) -> None:
        self.put(_END)
        self.thread.join()
        self._check()

    def abandon(self) -> None:
        self.stop.set()
        self.thread.join(timeout=5)


def _composed(shown) -> np.ndarray:  # noqa: ANN001 - a frame, or (frame, retouched box tensor, box)
    """The live preview frame of the torch path: the source frame with the retouched box copied in (on demand)."""
    if isinstance(shown, np.ndarray):
        return shown
    frame, out, (x0, y0, x1, y1) = shown
    composed = frame.copy()
    composed[y0:y1, x0:x1] = out.permute(1, 2, 0).cpu().numpy().astype(frame.dtype)
    return composed


_IDLE_STREAMS: dict[int, list] = {}  # GPU number -> CUDA streams no piece uses now
_STREAMS_LOCK = threading.Lock()


def torch_stream(device):  # noqa: ANN001, ANN201
    """A CUDA stream on ``device`` that no other piece is using, or None (other devices use their default queue).

    PyTorch keeps freed memory per stream, so a new stream for every piece would leave each piece's buffers (about
    500 MB) out of reach of the next one until the GPU is full. `stream_scope` gives the stream back for the next piece."""
    import torch  # noqa: PLC0415

    if device.type != "cuda":
        return None
    with _STREAMS_LOCK:
        # "cuda" is the current GPU; a stream always says which one it is on ("cuda:0")
        idle = _IDLE_STREAMS.get(torch.cuda.current_device() if device.index is None else device.index)
        if idle:
            return idle.pop()
    return torch.cuda.Stream(device)


@contextlib.contextmanager
def stream_scope(stream):  # noqa: ANN001, ANN201
    """Issue the work inside to ``stream`` (None: the current queue). It first waits for the work already queued on
    the current stream (the piece's engines, made before: their tensors must be complete before the piece reads
    them, and PyTorch's streams do not order each other). Afterwards the stream is free for the next piece."""
    if stream is None:
        yield
        return
    import torch  # noqa: PLC0415

    try:
        stream.wait_stream(torch.cuda.current_stream(stream.device))
        with torch.cuda.stream(stream):
            yield
    finally:
        with _STREAMS_LOCK:
            _IDLE_STREAMS.setdefault(stream.device.index, []).append(stream)


def _segment(segmenter, frame: np.ndarray, pts: np.ndarray, prev: np.ndarray | None) -> np.ndarray:  # noqa: ANN001
    """The segmenter on the face box, placed in a frame-wide map at 1/SEG_SCALE size, blended 50/50 with ``prev``."""
    from PIL import Image  # noqa: PLC0415

    H, W = frame.shape[:2]
    x0, y0, x1, y1 = face_box(pts, frame.shape)
    out = np.zeros((max(1, -(-H // SEG_SCALE)), max(1, -(-W // SEG_SCALE)), 2), np.float32)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return out if prev is None else 0.5 * prev + 0.5 * out
    crop = frame[y0:y1, x0:x1]
    if crop.dtype != np.uint8:
        crop = (crop >> 8).astype(np.uint8)
    s = segmenter.segment(np.ascontiguousarray(crop))
    a0, b0 = y0 // SEG_SCALE, x0 // SEG_SCALE
    a1, b1 = max(a0 + 1, -(-y1 // SEG_SCALE)), max(b0 + 1, -(-x1 // SEG_SCALE))
    for c in range(2):
        out[a0:a1, b0:b1, c] = np.asarray(Image.fromarray(s[..., c], "F").resize((b1 - b0, a1 - a0), Image.BILINEAR))
    return out if prev is None or prev.shape != out.shape else 0.5 * prev + 0.5 * out


# ------------------------------------------------------------------------------------------------- gates
def notices(doc: dict) -> list[str]:
    """Explain weaker or omitted skin smoothing in the QA notes."""
    if doc.get("reason") == "skin.enabled = false":
        return []
    pieces = doc.get("pieces") or {}
    requested = (doc.get("params") or {}).get("strength")
    notes = []
    for key, piece in pieces.items():
        if requested and piece.get("adjustment"):
            action = (
                f"reduced skin smoothing from {requested:g} to {piece['strength']:g}"
                if piece["strength"]
                else "left the skin untouched"
            )
            notes.append(f"Piece {key}: {action} {piece['adjustment']}.")
    if any(not p.get("skipped") for p in pieces.values()):
        return notes
    why = doc.get("reason") or "; ".join(dict.fromkeys(str(p["skipped"]) for p in pieces.values())) or "no kept piece"
    return notes + [f"skin: enabled but no piece was retouched ({why})"]


def _change_limit(strength: float) -> float:
    return CHANGE_MAX * max(1.0, strength / DEFAULT_STRENGTH)


def _piece_gates(p: dict, requested: float) -> dict[str, bool]:
    """One definition for the retry decision and the final independent QA check."""
    texture_ok = p.get("texture_kept", p["texture"]) >= TEXTURE_MIN
    return {
        "skin_change_mean": p["change_mean"] <= _change_limit(p.get("strength", requested)),
        "skin_texture": texture_ok,
        "skin_mask_softness": p.get("mask_softness", MASK_SOFTNESS_MIN) >= MASK_SOFTNESS_MIN,
        "skin_texture_kept": texture_ok and p.get("patch_gradient", 0.0) <= PATCH_GRAD_MAX,
        "skin_shimmer": p["shimmer"] <= SHIMMER_MAX,
        "skin_outside": p.get("outside_changed") in (0, None),
    }


def _weaker(rec: dict) -> float | None:
    """Use the final checks on every candidate, including range hits. None means keep it."""
    gates = _piece_gates(rec, rec["strength"])
    if all(gates.values()):
        return None
    strength = rec["strength"]
    ratio = max(
        1.0,
        rec["shimmer"] / SHIMMER_MAX,
        rec.get("patch_gradient", 0) / PATCH_GRAD_MAX,
        (1 - rec.get("texture_kept", rec["texture"])) / (1 - TEXTURE_MIN),
        rec["change_mean"] / CHANGE_MAX if not gates["skin_change_mean"] else 0,
    )
    target = strength * 0.9 / ratio
    if not gates["skin_outside"] or not gates["skin_mask_softness"]:
        # These do not scale linearly. Try a conservative reduction and check the written file again.
        target = min(target, strength / 2)
    return round(target, 4)


def _adjustments(plan: list[dict], scenes: list[float]) -> dict[int, tuple[float, str]]:
    """Finish quality repairs before comparing the actual changes on either side of each join."""
    changes = {}
    for job in plan:
        rec = job["rec"]
        if job["reason"] or not rec["face_frames"]:
            continue
        lower = _weaker(rec)
        if lower is not None:
            if rec.get("outside_changed"):
                why = "because smoothing changed pixels outside the skin"
            elif rec.get("mask_softness", MASK_SOFTNESS_MIN) < MASK_SOFTNESS_MIN:
                why = "because the edge of the smoothing was too sharp"
            elif rec["shimmer"] > SHIMMER_MAX:
                why = "because the smoothing flickered"
            else:
                why = "to keep the original skin detail"
            changes[job["k"]] = (lower, why)
    if changes:
        return changes
    for left, right in zip(plan, plan[1:]):
        a, b = left["rec"], right["rec"]
        lo, hi = sorted((left["p"].src1, right["p"].src0))
        if any(lo <= t <= hi for t in scenes):
            continue
        if any(not j["rec"].get("face_frames") and not j.get("adjustment") for j in (left, right)):
            continue
        if abs(a.get("last_change", 0) - b.get("first_change", 0)) <= SHIMMER_MAX:
            continue
        low = min(a["strength"], b["strength"])
        for job in (left, right):
            k = job["k"]
            if low < job["rec"]["strength"] and (k not in changes or low < changes[k][0]):
                changes[k] = (low, "to keep the smoothing even across the cut")
    return changes


def skin_gates(doc: dict) -> tuple[dict[str, bool], dict]:
    """qa gates on ``skin.json``: every retouched piece within ``CHANGE_MAX`` (stated at the default strength, scaled
    by strength / DEFAULT_STRENGTH above it), ``TEXTURE_MIN``, ``MASK_SOFTNESS_MIN``, ``PATCH_GRAD_MAX`` and
    ``SHIMMER_MAX`` (absolute), and its written file identical to the source outside the grown mask
    (``outside_changed`` 0; None when the mezzanine codec is lossy and cannot be compared byte for byte). No gates when
    no piece was retouched."""
    done = {k: p for k, p in (doc.get("pieces") or {}).items() if not p.get("skipped")}
    if not done:
        return {}, {}
    requested = float((doc.get("params") or {}).get("strength", DEFAULT_STRENGTH))
    checks = {k: _piece_gates(p, requested) for k, p in done.items()}
    gates = {g: all(row[g] for row in checks.values()) for g in next(iter(checks.values()))}
    failing = sorted(k for k, row in checks.items() if not all(row.values()))
    info = {
        "skin": {
            "pieces": len(done),
            "worst_change_mean": max(p["change_mean"] for p in done.values()),
            "worst_texture": min(p["texture"] for p in done.values()),
            "worst_texture_kept": min(p.get("texture_kept", p["texture"]) for p in done.values()),
            "worst_mask_softness": min(p.get("mask_softness", MASK_SOFTNESS_MIN) for p in done.values()),
            "worst_patch_gradient": max(p.get("patch_gradient", 0.0) for p in done.values()),
            "worst_shimmer": max(p["shimmer"] for p in done.values()),
            "worst_shimmer_static": max(p.get("shimmer_static", 0.0) for p in done.values()),  # informational
            "limits": {
                "change_mean": _change_limit(requested),
                "texture_kept": TEXTURE_MIN,
                "mask_softness": MASK_SOFTNESS_MIN,
                "patch_gradient": PATCH_GRAD_MAX,
                "shimmer": SHIMMER_MAX,
            },
            "failing": failing,
        }
    }
    return gates, info


# ------------------------------------------------------------------------------------------------- the stage
_link = link_into_place


# The worker's engine runs only with both models, so a piece made there records both.
WORKER_MODELS = {
    "landmarker": f"{LANDMARKER_MODEL}:{_SHA[LANDMARKER_MODEL]}",
    "segmenter": f"{SEGMENTER_MODEL}:{_SHA[SEGMENTER_MODEL]}",
}


def _planned_device(ctx: Ctx):  # noqa: ANN202
    return skin_device(str(ctx.p("skin.device", "auto") or "auto"), str(ctx.p("hardware.accel", "auto")))


def _worker_lane(ctx: Ctx, *, probe: bool = False):  # noqa: ANN202 - BoundEngine | None
    """The configured worker's GPU when it retouches the pieces (``skin.device = auto``). The lane's code is loaded by
    name: where a piece runs is not part of the stage's code fingerprint."""
    if str(ctx.p("skin.device", "auto") or "auto") != "auto":
        return None
    return importlib.import_module("rushes.engines.frames").worker_lane(ctx, "skin", probe=probe)


def _key_values(ctx: Ctx, values: dict) -> dict:
    if not ctx.p("skin.enabled", False):
        return values
    values = {**values, "algorithm": ALGO}
    try:
        lane = _worker_lane(ctx, probe=True)
        if lane is not None:
            frames_api = importlib.import_module("rushes.engines.frames")
            there = frames_api.torch_name(lane)
            if frames_api.shared(ctx, "skin") is not None:  # the pieces are split by speed: both lanes make some
                return {**values, "frames_on": f"{there} + {_planned_device(ctx)[1]}"}
            return {**values, "frames_on": there}
        _, name = _planned_device(ctx)
    except StageFailed:
        name = "unavailable"  # report a missing requested torch installation inside the stage
    return {**values, "frames_on": name}


@stage(
    "skin",
    key_values=_key_values,
    reads=[
        "skin",
        *MEZZANINE_KEYS,
        "render.mezzanine",
        "cache.range_max_gb",
        *("plugins.allow", "hardware.accel", "hardware.remote", "hardware.remote_families"),
    ],
    inputs=_inputs,
    outputs=["work/skin.json"],
    tool="ffmpeg",
    needs=[
        "work/ingest.json",
        "work/edl.json",
        "work/picture.json",
        "work/redact.json",
        "work/analysis.json",
        "work/matte.json",
        "work/matte/**",
        "work/layout.json",
    ],
    writes=["work/skin/**", "work/layout/**", "work/mezz/**", "work/mezz.json"],
    cpu_cost=4,
)
def skin(ctx: Ctx) -> None:
    """Very faint deterministic skin evening per kept piece with a face (frequency separation, never generative)."""
    out_dir = ctx.w(DIR)
    if not ctx.p("skin.enabled", False):
        shutil.rmtree(out_dir, ignore_errors=True)
        write_artifact(ctx.w("skin.json"), "skin", {"rush": None, "reason": "skin.enabled = false", "pieces": {}})
        log("skin: disabled (skin.enabled = false)")
        return
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    role = skin_role(ing, str(ctx.p("skin.rushes", "auto") or "auto"))
    if role is None or not ing.get(role):
        shutil.rmtree(out_dir, ignore_errors=True)
        why = f"skin.rushes = {ctx.p('skin.rushes', 'auto')} found no presenter rush"
        write_artifact(ctx.w("skin.json"), "skin", {"rush": None, "role": role, "reason": why, "pieces": {}})
        log(f"skin: {why}")
        return
    placed = load_pieces(ctx, role)
    rush_path, offset = (placed[0][1], placed[0][2]) if placed else (Path(ing[role]), 0.0)
    vs = video_stream(probe(rush_path))
    if vs is None:
        raise StageFailed(
            f"skin: {rush_path.name} has no video stream",
            fix="check the camera file; re-run ingest",
            detail="Check that the camera recording plays and shows a picture.",
        )
    out_fps = output_fps(edl, ing)
    tail_clone = video_tail_clone_frames(ing, role, out_fps)
    n_rush = rush_frames(rush_path, out_fps)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else None
    track = ((analysis or {}).get("rushes") or {}).get(role)
    matte_doc = read_artifact(ctx.w("matte.json"), "matte") if ctx.w("matte.json").exists() else None
    mattes = (matte_doc or {}).get("pieces") or {} if (matte_doc or {}).get("role") == role else {}
    from ..engines.face import display_size  # noqa: PLC0415

    out_pix = mezzanine_pix_fmt(vs.get("pix_fmt"))
    kind = str(ctx.p("render.mezzanine", "ffv1") or "ffv1")
    ypix = mezzanine_encoder(kind, out_pix).pix_fmt or out_pix
    fmt = {
        "size": display_size(rush_path),
        "colour": output_colour(vs),
        "pix": "rgb24" if yuv_layout(ypix)[1] <= 8 else "rgb48le",
        "ypix": ypix,
        "kind": kind,
    }
    params = {
        "strength": min(STRENGTH_MAX, max(0.0, float(ctx.p("skin.strength", DEFAULT_STRENGTH)))),
        "redness": float(ctx.p("skin.redness", 0.7)),
        "protect_beard": bool(ctx.p("skin.protect_beard", False)),
        "feather": max(0.015, float(ctx.p("skin.feather", 0.015))),
    }
    work_height = max(0, int(ctx.p("skin.work_height", 0) or 0))
    if work_shape(fmt["size"], work_height) is not None:  # only when it changes the pixels (cache keys stay otherwise)
        params["work_height"] = work_height
    frames_api = importlib.import_module("rushes.engines.frames")
    lane = _worker_lane(ctx)  # the configured worker's GPU, or None: the pieces are retouched here
    # measured speeds of both lanes: the worker and this machine each make a share of the pieces at once
    both = frames_api.shared(ctx, "skin") if lane is not None else None
    there_name = frames_api.torch_name(lane) if lane is not None else None

    def local_device():  # noqa: ANN202 - (torch.device | None, its name)
        dev, name = _planned_device(ctx)
        if dev is not None and dev.type != "cpu":
            dev, name = _reserve_gpu(ctx, dev, name)
        if name != "cpu":  # progress and done events say what runs the frames, not the stage's default cpu lane
            log(f"skin: per-frame filters on {name}")
            ctx.events.set_lane(f"cpu + gpu:{name}")
        return dev, name

    device, here_name = local_device() if lane is None or both is not None else (None, None)
    writer = writes_mezzanine(ctx, "skin")
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = ctx.p("cache.range_max_gb")
    cache = RangeCache(default_root(), DEFAULT_MAX_GB if cap is None else float(cap))
    recs: dict[str, dict] = {}
    mezz: dict[str, dict] = {}
    models = None
    unavailable: str | None = None
    info: dict = {}
    rhash = None
    total = sum(q.frames for q, _, _ in placed)
    before = 0

    def look_up(job: dict, there: bool, *, reuse: bool = True) -> bool:
        """The job's range-cache key when the worker (``there``) or this machine makes it, and its cached piece when
        there is one (True)."""
        matte_file = job["matte"]
        on, job_info = (there_name, WORKER_MODELS) if there else (here_name, info)
        # Range hits reuse the meter results too. Version them from both the meter and its image helpers.
        meters = [__file__, picture_skin.__file__, *([_torch_file()] if on != "cpu" else [])]
        material = {
            "algo": ALGO,
            "measurement": fhash(meters),
            "device": on,
            **job["params"],
            **job_info,
            "fps": str(fps_rational(out_fps)),
            "matte": fhash([matte_file]) if matte_file is not None else None,
            **{k_: str(v) for k_, v in fmt.items()},
        }
        job["ckey"] = cache.key(rhash or "", job["s0"], job["s1"], ALGO, material, engine="skin")
        job["on"], job["info"], job["there"] = on, job_info, there
        if not reuse:
            return False  # a worker result is already in place
        hit = cache.get(job["ckey"])
        meta = (cache.record(job["ckey"]) or {}).get("meta") if hit else None
        if hit is not None and meta:
            _link(hit, job["dst"])
            job["rec"] |= meta
            job["cached"] = True
            log(f"skin: piece {job['key']} from the range cache")
            return True
        return False

    def open_here() -> str | None:
        """Open the models on this machine; returns why every piece passes through instead, or None."""
        nonlocal models, info
        try:
            new_lm, sg, info = open_models(ctx)
        except StageFailed as e:
            # a default-on finish must not stop a hands-off run: pass every piece through, say why and how
            from ..models import degraded  # noqa: PLC0415

            if not degraded(ctx, [LANDMARKER_MODEL], "skin passes every piece through unretouched", fix=e.fix):
                return f"skin unavailable: {e.message}"
            new_lm, sg, info = open_models(ctx)
        models = (new_lm, _Shared(sg) if sg is not None else None)
        return None

    def keep(job: dict, made: dict) -> None:
        """A finished piece goes into the range cache at once: what a worker made survives a later failure."""
        job["rec"] |= made | {"frames_on": job["on"]}
        # cached also when no frame had a face (a pass-through result): a re-run skips its decode
        scratch = ctx.w("scratch") / f"skin-{os.getpid()}-{job['key']}.mkv"
        _link(job["dst"], scratch)
        cache.put(job["ckey"], scratch, meta={k_: v for k_, v in job["rec"].items() if k_ not in ("frames", "src")})
        job["cached"] = True

    # 1. in order: what each piece needs (pass through, the range cache, or a retouch)
    plan: list[dict] = []
    for k, (p, _, _) in enumerate(placed):
        key = mezzanine.piece_name(k)
        raw0 = round((p.src0 + offset) * out_fps)
        s0, s1 = piece_range(p, out_fps, out_fps, offset=offset)
        dst = piece_file(ctx, role, key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        reason = _coverage(p, raw0, n_rush, role, out_fps, tail_clone) if p.frames > 0 else "empty piece"
        face = _shows_face(track, p, 0, p.frames, out_fps, offset) if role == "main" else _has_face(track, p.src0, p.src1)
        if reason is None and face is False:
            reason = f"no face in the face track for {p.src0:.2f}-{p.src1:.2f} s"
        rec = {"frames": p.frames, "src": [s0, s1], "strength": params["strength"]}
        if reason is None and unavailable:
            reason = unavailable
        if reason is None and rhash is None:
            if lane is None:
                unavailable = reason = open_here()
            elif both is not None and (why := open_here()) is not None:
                log(f"skin: every piece goes to the remote worker ({why} here)")
                both, models = None, None
            if lane is not None and both is None:
                info = dict(WORKER_MODELS)
            if reason is None:
                rhash = rush_hash(rush_path, hashes_memo(ctx.outdir))
        job = {"k": k, "p": p, "key": key, "s0": s0, "s1": s1, "dst": dst, "rec": rec, "reason": reason, "ckey": None}
        job["params"] = params
        if reason is None:
            mrec = mattes.get(key)
            matte_file = ctx.w("matte") / f"{key}.mkv"
            matte_file = matte_file if mrec and not mrec.get("skipped") and matte_file.is_file() else None
            job["matte"] = matte_file
            # a piece either lane made earlier is kept: both make the same picture within the tolerance checks
            lanes = [True, *([False] if both is not None else [])] if lane is not None else [False]
            if not any(look_up(job, there) for there in lanes):
                look_up(job, lanes[0])
        plan.append(job)
    starts = {j["k"]: sum(q.frames for q, _, _ in placed[: j["k"]]) for j in plan}
    todo = [j for j in plan if j["reason"] is None and not j.get("cached")]
    there_jobs, here_jobs = (todo, []) if lane is not None else ([], todo)
    if both is not None and todo and here_name is not None:
        pieces = [(j["p"].frames, [rush_path, *([j["matte"]] if j["matte"] is not None else [])]) for j in todo]
        mine = frames_api.share_pieces(ctx, lane, pieces, both)
        there_jobs = [j for j, w in zip(todo, mine, strict=True) if w]
        here_jobs = [j for j, w in zip(todo, mine, strict=True) if not w]
        if here_jobs and there_jobs:
            ctx.events.set_lane(f"{device_label(lane.engine, lane.backend)} + {here_name}")

    # 2. the retouches here, several pieces at once: a piece never depends on another (a landmarker fresh for each),
    # and one piece alone leaves most cores idle behind its ordered landmark/mask/encode steps
    def retouch_here(todo: list[dict], shares=None) -> dict[int, dict]:  # noqa: ANN001 - frames.Shares | None
        """The pieces ``todo``, or with ``shares`` those this machine takes from it while the worker makes the others."""
        if not todo:
            return {}
        budget = ctx.compute_threads()
        conc = piece_concurrency(budget, len(todo))
        hwdec = _hw_decode(ctx, rush_path, fmt, out_fps) if device is not None and device.type == "cuda" else []
        procs = models is not None and piece_processes(device, conc, models)
        if conc > 1:  # as many pieces as the memory left holds, not only as the cores allow (a 4K piece is several GB)
            per_piece = piece_memory_gb(fmt["size"], device=device, processes=procs)
            fits = memory_concurrency(conc, per_piece)
            if fits < conc:
                log(f"skin: {fits} piece(s) at a time instead of {conc}: about {per_piece:.1f} GB each, memory left for them")
                conc = fits
                procs = models is not None and piece_processes(device, conc, models)
        if device is not None and not procs:  # one process holds every piece in flight: cap it for all of them
            frac = cap_shared_gpu_memory(device, conc * shared_gpu_cap_gb(fmt["size"]))
            if frac is not None:
                log(f"skin: GPU shares host RAM: PyTorch capped at {frac:.0%} of it ({conc} piece(s) in flight)")

        def retouch(job: dict) -> dict:
            p, params = job["p"], job["params"]
            with ctx.events.stage_thread(ctx.stage), ctx.events.piece(
                piece=job["k"], pieces=len(placed), before=starts[job["k"]], frames=p.frames, total=total,
                t_out0=p.out0, fps=out_fps, check=shares.check(job) if shares is not None else None,
            ):  # fmt: skip
                if procs:
                    return _retouch_piece_proc(
                        models, device, rush=rush_path, s0=job["s0"], frames=p.frames, fps=out_fps, dst=job["dst"],
                        params=params, fmt=fmt, workers=max(1, budget // conc), matte=job["matte"],
                        tail_clone=tail_clone, hwdec=hwdec,
                    )  # fmt: skip
                if device is not None:
                    return _retouch_piece_torch(
                        rush_path, job["s0"], p.frames, out_fps, job["dst"], models, params, fmt, device,
                        max(1, budget // conc), job["matte"], tail_clone, hwdec,
                    )  # fmt: skip
                return _retouch_piece(
                    rush_path,
                    job["s0"],
                    p.frames,
                    out_fps,
                    job["dst"],
                    models,
                    params,
                    fmt,
                    max(1, budget // conc),
                    job["matte"],
                    tail_clone,
                )

        made: dict[int, dict] = {}

        def take_turns() -> None:
            while (job := shares.take(False)) is not None:
                if shares.lost is not None and not frames_api.may_fall_back(ctx, shares.lost):
                    return  # the run was cancelled or may not go on here
                try:
                    rec = {} if look_up(job, False) else retouch(job)
                except frames_api.Superseded:
                    rec = {}
                if shares.done(False, job):  # else the worker had it first
                    made[job["k"]] = rec
                    job["here"] = True

        if conc <= 1:
            if shares is not None:
                take_turns()
                return made
            return {job["k"]: retouch(job) for job in todo}
        from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

        log(f"skin: {len(todo)} pieces to retouch, {conc} at a time" + (" (a process each)" if procs else ""))
        with ThreadPoolExecutor(conc, thread_name_prefix="rushes-skin-piece") as pool:
            if shares is not None:
                for turn in [pool.submit(take_turns) for _ in range(conc)]:
                    turn.result()
                return made
            # the longest pieces first, so the last one to finish is a short one
            futures = {j["k"]: pool.submit(retouch, j) for j in sorted(todo, key=lambda j: -j["p"].frames)}
            return {k_: fut.result() for k_, fut in futures.items()}

    def render_batch(there_jobs: list[dict], here_jobs: list[dict]) -> None:
        nonlocal device, here_name, both, lane, unavailable
        done_jobs: dict[int, dict] = {}
        batch, there_first = [*there_jobs, *here_jobs], [True] * len(there_jobs) + [False] * len(here_jobs)
        # the worker's share is queued first, this machine's runs meanwhile, then the worker's comes back in order
        lost = None
        shares = None
        if lane is not None and (there_jobs or (both is not None and here_jobs)):
            log(f"skin: {len(there_jobs)} piece(s) to retouch on the remote worker")
            remote = frames_api.Remote(ctx, lane)
            settled = False

            def request(j: dict) -> tuple:
                p, s0 = j["p"], j["s0"]
                req = frames_api.SkinReq(rush_path, s0, s0 + p.frames, out_fps, j["matte"], j["params"], fmt, tail_clone)
                where = {"piece": j["k"], "pieces": len(placed), "before": starts[j["k"]], "frames": p.frames}
                return req, j["dst"], {**where, "total": total, "t_out0": p.out0, "fps": out_fps}

            try:
                if both is None:
                    for j in there_jobs:
                        req, dst, where = request(j)
                        j["future"] = remote.submit(req, dst, **where)
                    done_jobs |= retouch_here(here_jobs)
                else:
                    shares = frames_api.Shares(batch, [j["p"].frames for j in batch], there_first, both)
                    remote.serve(shares, request)
                    done_jobs |= retouch_here(here_jobs or batch[:1], shares)
                    shares.all_begun()
                    there_jobs = [j for j in batch if not j.get("here")]  # with those nobody began after a failure
                try:
                    for j in there_jobs:
                        if both is None or j.get("future") is not None:
                            made = j["future"].result()
                            if not j["there"]:
                                look_up(j, True, reuse=False)
                            keep(j, made)
                except BaseException as e:  # noqa: BLE001 - the worker's jobs end with the stage, whatever stopped it
                    lost = e
                    if not frames_api.may_fall_back(ctx, e):
                        raise
                settled = lost is None
            finally:
                remote.close(abandon=not settled)
        else:
            done_jobs |= retouch_here(here_jobs)
        if lost is not None:  # the rest runs here, under this machine's keys
            for j in there_jobs:  # pieces that came back beside the failed one are kept
                made = j.get("future")
                if made is None or j.get("cached"):
                    continue
                if made.done() and not made.cancelled() and made.exception() is None:
                    if not j["there"]:
                        look_up(j, True, reuse=False)
                    keep(j, made.result())
            rest = [j for j in there_jobs if not j.get("cached")]
            if here_name is None:
                device, here_name = local_device()
            was_alone = both is None
            both = None  # a later round of weaker smoothing is not shared with it again
            lane.record(ctx)["frames_on"] = here_name
            frames_api.fell_back(ctx, lane, lost, here_name, len(rest), relane=was_alone)
            why = open_here() if models is None else None
            unavailable = why
            for j in rest:
                j["reason"] = why
                if why is None:
                    look_up(j, False)
            done_jobs |= retouch_here([j for j in rest if j["reason"] is None and not j.get("cached")])
        for job in batch:
            if job["reason"] is None and not job.get("cached"):
                keep(job, done_jobs[job["k"]])
        if shares is not None:
            shares.note(ctx, lane)
        if lost is not None:
            lane = None

    scenes = [float(scene["t"]) for scene in (track or {}).get("scenes") or []]
    try:
        render_batch(there_jobs, here_jobs)
        while changes := _adjustments(plan, scenes):
            there_jobs, here_jobs = [], []
            for k, (strength, why) in changes.items():
                job = plan[k]
                # A destination can be a hard link to a cached candidate. Never overwrite it in place.
                job["dst"].unlink(missing_ok=True)
                job["adjustment"] = why
                job["rec"] = {"frames": job["p"].frames, "src": [job["s0"], job["s1"]], "strength": strength}
                if strength <= 0 or job.get("retries", 0) >= 2:
                    job["reason"] = "skin left untouched " + why
                    job["rec"]["strength"] = 0.0
                    continue
                job["retries"] = job.get("retries", 0) + 1
                job["params"] = {**params, "strength": strength}
                job["cached"] = False
                job.pop("here", None), job.pop("future", None)
                if unavailable:
                    job["reason"] = unavailable
                    continue
                if not look_up(job, lane is not None and job["there"]):
                    (there_jobs if job["there"] else here_jobs).append(job)
            render_batch(there_jobs, here_jobs)
    finally:
        if models is not None and models[1] is not None:
            models[1].close()
    # 3. Only accepted pieces reach the mezzanine and the final record.
    for job in plan:
        k, p, key, s0, s1, dst, rec = job["k"], job["p"], job["key"], job["s0"], job["s1"], job["dst"], job["rec"]
        reason = job["reason"]
        if reason is None and rec["face_frames"] == 0:
            reason = "no face landmarks on any frame of the piece"
        if reason:
            dst.unlink(missing_ok=True)
            recs[key] = {"frames": p.frames, "src": [s0, s1], "skipped": reason, "strength": 0.0}
            if job.get("adjustment"):
                recs[key]["adjustment"] = job["adjustment"]
            if writer:
                mezz[key] = mezzanine.skip_piece(p.frames, reason)
            log(f"skin: piece {key} passed through ({reason})")
            before += p.frames
            ctx.events.progress(piece=k, pieces=len(placed), frames=before, fraction=before / max(1, total))
            continue
        if job.get("adjustment"):
            rec["adjustment"] = job["adjustment"]
        recs[key] = rec
        if writer and role == "main":
            material = {
                "rush": rhash,
                "src": [s0, s1],
                "engine": ALGO,
                **job["params"],
                **(job.get("info") or {}),
                "codec": fmt["kind"],
            }
            mezz[key] = mezzanine.write_piece(ctx, k, dst, p.frames, out_fps, material | {"skin_key": job["ckey"]})
        elif writer:
            mezz[key] = mezzanine.skip_piece(p.frames, "skin retouched the camera rush; the main screen stays unchanged")
        log(
            f"skin: piece {key} at strength {rec['strength']} {p.frames} frames ({rec['face_frames']} with a face): change {rec['change_mean'] * 255:.3f}/255,"
            f" texture {rec['texture']:.4f}, shimmer {rec['shimmer'] * 255:.3f}/255"
        )
        ctx.events.frame(dst, t=p.frames / 2 / out_fps, piece=k, t_out=p.out0 + p.frames / 2 / out_fps)  # live, throttled
        before += p.frames
        ctx.events.progress(piece=k, pieces=len(placed), frames=before, fraction=before / max(1, total))
    for f in out_dir.rglob("*.mkv"):
        if f.stem not in recs or recs[f.stem].get("skipped"):
            f.unlink(missing_ok=True)
    made_on = {str(r.get("frames_on")) for r in recs.values() if not r.get("skipped") and r.get("frames_on")}
    lanes_used = [n for n in dict.fromkeys((there_name, here_name)) if n in made_on]
    doc = {
        "rush": rush_path.name,
        "role": role,
        "reason": None,
        "params": params,
        "device": " + ".join(lanes_used) or there_name or here_name or "cpu",  # what made the pieces, worker first
        "version": ALGO,
        "models": info or None,
        "pieces": recs,
    }
    write_artifact(ctx.w("skin.json"), "skin", doc)
    if role == "cam":
        from .layout import refresh_face_clips  # noqa: PLC0415

        refresh_face_clips(ctx, "skin")
    if writer:
        mezzanine.write_manifest(ctx, out_fps, mezz)
    done = sum(1 for r in recs.values() if not r.get("skipped"))
    log(f"skin: {done}/{len(recs)} piece(s) retouched, requested strength {params['strength']}")
