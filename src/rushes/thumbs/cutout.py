"""The subject of one real frame as RGBA, through the ``matte`` port on a still (ADR 0010).

``cutout(frame, matte) -> (rgba_png, info)``: the frame is wrapped as a one-frame lossless clip and matted by the
selected matte engine (any registered one: BiRefNet, MediaPipe, a plugin), with backend fallback on
``unavailable``/``oom``. The light fringe is decontaminated **only where the matte is translucent** by estimating the
foreground colour from the inner subject; then `suppress_rim` pulls a light rim inside the edge (wall spill or a
backlight, a glowing halo on any new background) to the subject colour just inside it and tightens its translucent
ramp (``thumbnails.defringe_px`` at 2160p); then alpha is choked by 1--2 px at 4K and lightly feathered. ``info``: ``engine``, ``backend``,
``coverage`` (subject share of the frame), ``bbox`` (``[x0, y0, x1, y1]`` px of alpha > 0.5, None when empty),
``face`` (``[x, y, w, h]`` px of the largest face found on the still by the first available ``face`` engine, else
None) and ``reason`` when there is no usable subject. Thumbnail callers may request ``skin_strength``: the skin
stage's deterministic frequency-separation retouch is then reused at a deliberately faint strength, followed by
blotch-scale Lab L*/a* evening that preserves the high-frequency band. Eyes, brows, lips and dark textured beard hair
are protected. These are ordinary pixel operations, never face synthesis.

``upscale(img, factor, detect)`` is the only way Rushes enlarges a picture for a thumbnail (a screenshot region in a
callout card): plain Lanczos, no model, and it refuses (``RushesError``) a picture in which ``detect`` finds a face,
or when no face detector can run (it cannot prove there is no face). Faces are never upscaled.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

from ..contract import RushesError
from ..engines.matte import MatteReq, read_alpha
from ..engines.ports import BoundEngine, EngineCtx, EngineError
from ..hardware import workers_for
from ..picture.alpha import feather
from ..util import log

STILL_FPS = 25.0
CHOKE_PX_AT_2160P = 1.5  # a one-to-two-pixel erosion at 4K, scaled down with the still
FEATHER_PX_AT_2160P = 0.7
CORE_BAND_AT_1080P = 24  # px inside the solid core used as the fringe's replacement colour
MIN_COVERAGE = 0.01  # a matte with less subject than this is "no subject"
THUMB_SKIN_MAX = 0.20  # thumbnails stay far below the skin stage's already-conservative 0.8 maximum
RIM_BAND_AT_2160P = 40.0  # px inside the matte edge where a light rim (backlight, wall spill) is pulled to the subject
THUMB_MATTE_ALGO = "full-frame-refine-v8-hair-band"
FULL_MATTE_HEIGHT = 960
_LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)


def picture_workers(threads: int, budget_gb: float, pixels: int) -> int:
    """Allow 200 bytes per pixel for overlapping RGB, masks, distance fields and compositor buffers."""
    return workers_for(max(1.0, pixels * 200 / 1e9), budget_gb, threads)


T = TypeVar("T")
R = TypeVar("R")


def picture_map(fn: Callable[[T], R], items: list[T], workers: int) -> list[R]:
    """Only independent pictures may overlap. Return results in slot order."""
    if workers <= 1 or len(items) < 2:
        return list(map(fn, items))
    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as executor:
        return list(executor.map(fn, items))


def cutout_lane(backend: str) -> str:
    if backend in ("", "cpu", "remote:cpu"):
        return ""
    return "remote GPU (cut-out)" if backend.startswith("remote:") else "local GPU (cut-out)"


def _still_clip(frame: Path, dst: Path) -> Path:
    clip = dst / "still.mkv"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-loop", "1", "-framerate", f"{STILL_FPS:g}", "-i", str(frame)]
    cmd += ["-frames:v", "2", "-c:v", "ffv1", "-pix_fmt", "bgr0", str(clip)]
    subprocess.run(cmd, check=True, capture_output=True)
    return clip


def _still_batch_clip(frames: list[Path], dst: Path) -> Path:
    """One lossless clip containing one frame for each still, in caller order."""
    clip = dst / "stills.mkv"
    for i, frame in enumerate(frames):
        shutil.copyfile(frame, dst / f"still-{i:06d}{frame.suffix.lower()}")
    suffixes = {p.suffix.lower() for p in frames}
    if len(suffixes) != 1:
        for i, frame in enumerate(frames):
            Image.open(frame).convert("RGB").save(dst / f"batch-{i:06d}.png")
        pattern = dst / "batch-%06d.png"
    else:
        pattern = dst / f"still-%06d{next(iter(suffixes))}"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-framerate", f"{STILL_FPS:g}", "-i", str(pattern)]
    cmd += ["-frames:v", str(len(frames)), "-c:v", "ffv1", "-pix_fmt", "bgr0", str(clip)]
    subprocess.run(cmd, check=True, capture_output=True)
    return clip


def choke(a: np.ndarray, px: float) -> np.ndarray:
    """Pull the matte edge in by ``px`` pixels (grey erosion), then soften the fringe."""
    r = max(0, int(round(px)))
    out = ndi.grey_erosion(a, size=(2 * r + 1, 2 * r + 1)) if r else a
    return feather(out, max(0.35, px * FEATHER_PX_AT_2160P / CHOKE_PX_AT_2160P))


def decontaminate(rgb: np.ndarray, a: np.ndarray, band: float, *, compiled: bool = False) -> np.ndarray:
    """Estimate foreground colour in the soft alpha band from the nearest inner subject and outside background.

    This is a compact multilevel foreground estimate: alpha >= .9 supplies local subject colour, alpha <= .01 supplies
    local background colour, and the compositing equation is inverted in between. The estimate is bounded around the
    inner colour before spill-weighted blending. Opaque pixels are byte-for-byte unchanged.
    """
    from .decontam import estimate_foreground  # noqa: PLC0415

    # The ML solver scales superlinearly and can take several minutes on a
    # multi-megapixel still. The deterministic multilevel solver is the quality
    # path at that size; small crops may use PyMatting directly.
    estimated, _method = estimate_foreground(rgb, a, prefer_pymatting=a.size <= 900_000, compiled=compiled)
    return np.rint(estimated * 255).astype(np.uint8)


def rim_samples(inner: np.ndarray, shape: tuple[int, int], y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Sample the same endpoint-aligned grid as linear ndi.zoom without allocating a full-resolution RGB plane."""
    coords = [axis * ((src - 1) / max(1, dst - 1)) for axis, src, dst in zip((y, x), inner.shape[:2], shape, strict=True)]
    return np.stack([ndi.map_coordinates(inner[..., c], coords, order=1) for c in range(3)], -1)


def suppress_rim(rgb: np.ndarray, a: np.ndarray, band: float) -> tuple[np.ndarray, np.ndarray]:
    """Defringe the matte edge: inside a ``band``-pixel ring along the subject's edge, pixels brighter than the subject
    just inside it (the bright wall or window behind, or a rim light, which reads as a glowing halo on any new
    background) are pulled to the local inner subject colour, and the translucent part of that ring is tightened so
    the light ramp does not show. Interior pixels further than ``band`` from the edge are byte-for-byte unchanged."""
    if band <= 0:
        return rgb, a
    sub = a > 0.5
    if not sub.any():
        return rgb, a
    din = ndi.distance_transform_edt(sub)
    core = sub & (din >= band) & (din <= 3 * band)
    if not core.any():
        return rgb, a
    # The local inner colour is smooth at the band's scale: estimate it on a coarse grid, then interpolate back.
    r = max(1, int(band // 8))
    cs, fs = core[::r, ::r].astype(np.float32), rgb[::r, ::r].astype(np.float32)
    w = ndi.gaussian_filter(cs, band / r)
    inner = np.stack([ndi.gaussian_filter(fs[..., c] * cs, band / r) for c in range(3)], -1) / np.maximum(w, 1e-6)[..., None]
    _d, idx = ndi.distance_transform_edt(cs < 0.5, return_indices=True)
    inner = np.where((w > 0.02)[..., None], inner, fs[idx[0], idx[1]])
    y, x = np.nonzero((a > 0.0) & (din < band))
    colours = rim_samples(inner, a.shape, y, x)
    f, ramp = rgb[y, x].astype(np.float32), a[y, x]
    source_luma, inner_luma = np.stack((f, colours)) @ _LUMA
    excess = np.clip((source_luma - inner_luma - 6.0) / 30.0, 0.0, 1.0)
    edge = np.sqrt(np.clip(1.0 - din[y, x] / band, 0.0, 1.0))
    k = excess * np.maximum(edge, (ramp < 0.5).astype(np.float32))
    out, a2 = rgb.copy(), a.copy()
    out[y, x] = np.clip(np.rint(f * (1.0 - k[:, None]) + colours * k[:, None]), 0, 255)
    tight = np.clip((ramp - 0.25) / 0.6, 0.0, 1.0)
    tight = tight * tight * (3.0 - 2.0 * tight)
    a2[y, x] = np.minimum(ramp, np.maximum(tight, ramp * (1.0 - excess)))
    return out, a2


def _face_skin_mask(shape: tuple[int, int], face: list[float], alpha: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    """Face skin prior with eyes, brows, lips, and detected dark high-frequency beard/stubble removed."""
    H, W = shape
    x, y, w, h = (float(v) for v in face)
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    d.ellipse((x + 0.08 * w, y + 0.08 * h, x + 0.92 * w, y + 0.96 * h), fill=255)
    d.ellipse((x + 0.12 * w, y + 0.25 * h, x + 0.48 * w, y + 0.48 * h), fill=0)
    d.ellipse((x + 0.52 * w, y + 0.25 * h, x + 0.88 * w, y + 0.48 * h), fill=0)
    d.ellipse((x + 0.10 * w, y + 0.14 * h, x + 0.49 * w, y + 0.36 * h), fill=0)
    d.ellipse((x + 0.51 * w, y + 0.14 * h, x + 0.90 * w, y + 0.36 * h), fill=0)
    d.ellipse((x + 0.25 * w, y + 0.64 * h, x + 0.75 * w, y + 0.88 * h), fill=0)
    out = np.asarray(m, np.float32) / 255.0
    luma = rgb.astype(np.float32) @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    high = np.abs(luma - ndi.gaussian_filter(luma, max(0.7, 0.006 * w)))
    yy, _xx = np.mgrid[:H, :W]
    face_pixels = out > 0.5
    reference = float(np.median(luma[face_pixels])) if face_pixels.any() else float(np.median(luma))
    lower = yy >= y + 0.52 * h
    beard = face_pixels & lower & (luma < reference - max(7.0, 0.07 * reference)) & (high > 2.5)
    beard = ndi.binary_dilation(beard, iterations=max(1, round(0.012 * w)))
    out[beard] = 0.0
    out = ndi.gaussian_filter(out, max(0.6, 0.01 * w))
    return np.clip(out * alpha, 0.0, 1.0)


def even_skin_tone(rgb: np.ndarray, skin: np.ndarray, face_w: float, amount: float = 0.65) -> np.ndarray:
    """Pull blotch-scale Lab L*/a* deviations 60--70% toward the regional skin mean, preserving fine texture."""
    from ..picture.skin import _lab, _rgb  # noqa: PLC0415

    if not np.any(skin > 0) or amount <= 0:
        return np.asarray(rgb, np.uint8).copy()
    lab = _lab(np.asarray(rgb, np.float32) / 255.0)
    split = max(1.25, 0.006 * face_w)
    low = ndi.gaussian_filter(lab, (split, split, 0), mode="reflect")
    regional_sigma = float(np.clip(0.140 * face_w, 8.0, 25.0))
    weight = np.asarray(skin, np.float32)
    den = ndi.gaussian_filter(weight, regional_sigma, mode="reflect") + 1e-4
    corrected = lab.copy()
    for channel, limit in ((0, 20.0), (1, 24.0)):
        mean = ndi.gaussian_filter(low[..., channel] * weight, regional_sigma, mode="reflect") / den
        delta = np.clip(mean - low[..., channel], -limit, limit) * float(np.clip(amount, 0.0, 0.70))
        corrected[..., channel] += delta * weight
    return np.rint(np.clip(_rgb(corrected), 0, 1) * 255).astype(np.uint8)


def _face_oval_mask(shape: tuple[int, int], face: list[float], alpha: np.ndarray) -> np.ndarray:
    """Soft full-face mask for the grade/key; unlike the skin mask it includes eyes and lips but never shirt/background."""
    H, W = shape
    x, y, w, h = (float(v) for v in face)
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).ellipse((x + 0.02 * w, y - 0.06 * h, x + 0.98 * w, y + 1.02 * h), fill=255)
    out = ndi.gaussian_filter(np.asarray(m, np.float32) / 255.0, max(0.8, 0.018 * w))
    return np.clip(out * alpha, 0.0, 1.0)


def finish_subject(
    rgb: np.ndarray,
    alpha: np.ndarray,
    face: list[float] | None,
    skin_strength: float,
    accent: str | None = None,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Faint frequency separation plus stronger local tone evening, with a face-only colour/key."""
    out = np.asarray(rgb, np.uint8).copy()
    strength = float(np.clip(skin_strength, 0.0, THUMB_SKIN_MAX))
    skin_used = False
    skin = oval = None
    if face is not None and strength > 0:
        from ..picture.skin import _lab, _rgb, retouch  # noqa: PLC0415

        skin = _face_skin_mask(alpha.shape, face, alpha, out)
        oval = _face_oval_mask(alpha.shape, face, alpha)
        if skin.max() > 0:
            out = retouch(
                out,
                np.dstack([skin, 0.75 * skin]),
                max(1.0, float(face[2])),
                min(THUMB_SKIN_MAX, 1.15 * strength),
                0.35,
            )
            out = even_skin_tone(out, skin, max(1.0, float(face[2])), 0.65 * min(1.0, strength / 0.18))
            skin_used = True
    gain = 1.0
    if face is not None and oval is not None and oval.max() > 0:
        f = out.astype(np.float32) / 255.0
        weight = float(oval.sum())
        mean = float(((f @ np.array([0.2126, 0.7152, 0.0722])) * oval).sum() / max(weight, 1e-6))
        gain = float(np.clip(0.50 / max(mean, 1e-3), 0.97, 1.05))
        graded = np.clip((f - 0.5) * 1.02 + 0.5, 0, 1) * gain
        warm = _lab(np.clip(graded, 0, 1))
        warm[..., 2] += 0.6  # warmth in b*, without adding the redness the following a* pull removes
        graded = np.clip(_rgb(warm), 0, 1)
        # A soft, centred frontal key: no invented eye glint or face content, only a broad <= 4.5 % lift.
        x, y, w, h = (float(v) for v in face)
        yy, xx = np.mgrid[0 : alpha.shape[0], 0 : alpha.shape[1]].astype(np.float32)
        key = np.exp(-(((xx - (x + 0.5 * w)) / max(1.0, 0.72 * w)) ** 2 + ((yy - (y + 0.43 * h)) / max(1.0, 0.82 * h)) ** 2))
        graded = np.clip(graded * (1.0 + 0.045 * key[..., None]), 0, 1)
        f = f * (1 - oval[..., None]) + graded * oval[..., None]
        out = np.rint(f * 255).astype(np.uint8)
    return (
        out,
        alpha.astype(np.float32),
        {
            "skin_strength": round(strength, 3) if skin_used else 0.0,
            "skin_method": "frequency-separation-plus-local-lab-evening" if skin_used else "off",
            "tone_evening": "lab-L-a-local-65pct" if skin_used else "off",
            "redness": "local-lab-a-evening" if skin_used else "off",
            "warmth": "face-only-lab-b-plus-0.6" if skin_used else "off",
            "grade_gain": round(gain, 3),
            "relight": "soft-front-key-4.5pct" if skin_used else "off",
            "region": "face-only" if skin_used else "none",
            "protected": "eyes-brows-lips-dark-textured-beard" if skin_used else "none",
            "rim": "off",
        },
    )


# ------------------------------------------------------------------------------------------------- face on a still
def detect_faces(img: Image.Image, *, engine: str = "") -> list[list[float]] | None:
    """Faces on one picture as ``[x, y, w, h, score]`` (normalised, largest first) from the first ``face`` engine whose
    probe passes; None when no face engine can run here."""
    from ..engines.face import FACE, FaceReq  # noqa: PLC0415

    for eng in FACE.engines().values():
        if engine and eng.manifest.id != engine:
            continue
        if eng.manifest.isolation != "inproc" or not eng.probe("cpu"):
            continue
        with tempfile.TemporaryDirectory(prefix="rushes-face-") as td:
            d = Path(td)
            src = d / "still.png"
            img.convert("RGB").save(src)
            clip = _still_clip(src, d)
            params = eng.manifest.param_defaults()
            ectx = EngineCtx(backend="cpu", scratch=d, params=params, log=lambda s: None)
            try:
                res = eng.run(FaceReq(rush=clip, fps=STILL_FPS, width=min(960, img.size[0])), ectx)
            except EngineError:
                continue
            for line in Path(res.path).read_text(encoding="utf-8").splitlines():
                if line.strip():
                    return [list(map(float, b)) for b in json.loads(line).get("boxes") or []]
            return []
    return None


def upscale(img: Image.Image, factor: float, detect: Callable[[Image.Image], list | None] = detect_faces) -> Image.Image:
    """``img`` enlarged ``factor`` times (Lanczos), only when ``detect`` proves it shows no face (ADR 0010)."""
    if factor <= 1.0:
        return img
    faces = detect(img)
    if faces is None:
        raise RushesError(
            "stage_failed",
            "refusing to upscale: no face detector can run, so a face cannot be ruled out",
            fix="install the face extra and its model (rushes models fetch yunet); faces are never upscaled",
        )
    if faces:
        raise RushesError("stage_failed", "refusing to upscale a picture with a face in it (ADR 0010)", fix="use it at 1x")
    w, h = img.size
    return img.resize((max(1, round(w * factor)), max(1, round(h * factor))), Image.LANCZOS)


# ------------------------------------------------------------------------------------------------- cut-out
def _run_matte(
    matte: BoundEngine,
    clip: Path,
    scratch: Path,
    engine_params: dict[str, dict[str, Any]] | None = None,
    threads: int = 1,
    frames: int = 1,
    on_backend: Callable[[str], None] | None = None,
    *,
    pinned: bool = False,
) -> tuple[Any, str]:
    """Keep the model when moving to another device. Only an automatic choice can try a smaller variant."""
    last: EngineError | None = None
    tried = ""
    attempts: list[tuple[str, dict[str, Any], bool]] = []  # backend, params, and whether a smaller model comes next
    for b in matte.backends[matte.backends.index(matte.backend) :]:
        params = dict((engine_params or {}).get(b) or matte.manifest.param_defaults())
        large = b.startswith("remote:") and params.get("model") == "hr-matting"
        attempts.append((b, params, large))
        if large and not pinned:
            attempts.append((b, {**params, "model": "portrait"}, False))
    for b, params, must_fit in attempts:
        if b == tried and last is not None and last.kind != "oom":
            continue  # the worker did not answer: a smaller model does not help
        tried = b
        d = scratch / f"matte-{b.replace(':', '-')}"  # Windows: no folder is called ``remote:cuda``
        d.mkdir(parents=True, exist_ok=True)
        if "temporal" in params:
            params["temporal"] = 0.0
        ectx = EngineCtx(
            backend=b,
            scratch=d,
            params=params,
            log=lambda s, _id=matte.manifest.id: log(f"{_id}: {s}"),
            threads=threads,
            must_fit=must_fit,
        )
        if last is not None and b == "cpu" and callable(warn := getattr(matte.engine, "warn", None)):
            warn(f"thumbnails: the subject is cut out on this computer's processor, which takes longer: {last.message}")
        if on_backend is not None:
            on_backend(b)
        try:
            res = matte.engine.run(MatteReq(rush=clip, f0=0, f1=frames, fps=STILL_FPS), ectx)
            if engine_params is not None:
                engine_params[b] = params
            return res, b
        except EngineError as e:
            if e.kind not in ("unavailable", "oom") or not e.fallback:
                raise
            model = params.get("model") or "its model"
            if must_fit and not pinned and e.kind == "oom":
                log(f"thumbnails: no room for {model} on {b} ({e.message}); portrait is next")
            else:
                log(f"WARNING: thumbnails: cut-out on {b} with {model} failed ({e.message})")
            last = e
    raise last or EngineError("unavailable", f"{matte.manifest.id}: no backend left")


def _finish_cutout(
    frame: Path,
    a: np.ndarray,
    engine: str,
    backend: str,
    face_box: list[float] | None,
    skin_strength: float,
    accent: str | None,
    engine_params: dict[str, dict[str, Any]] | None,
    defringe_px: float,
    refine_head: bool = False,
    face_engine: str = "",
) -> tuple[Path, dict]:
    img = Image.open(frame).convert("RGB")
    rgb = np.asarray(img)
    H, W = rgb.shape[:2]
    if a.shape != (H, W):
        raise EngineError("failed", f"{engine}: the still matte has no frame of {W}x{H}")
    if refine_head:
        from .matte_head import refine_alpha  # noqa: PLC0415

        a = refine_alpha(rgb, a, pull_px=0, face=face_box)
    k = H / 2160.0
    clean = decontaminate(rgb, a, CORE_BAND_AT_1080P * (H / 1080.0), compiled=True)
    clean, a = suppress_rim(clean, a, float(defringe_px) * k)
    a = choke(a, CHOKE_PX_AT_2160P * k)
    clean, a, finish = finish_subject(clean, a, face_box, skin_strength, accent)
    out = frame.with_name(frame.stem + ".cutout.png")
    Image.fromarray(np.dstack([clean, np.rint(a * 255).astype(np.uint8)]), "RGBA").save(out)
    solid = a > 0.5
    coverage = float(solid.mean())
    bbox = None
    if solid.any():
        ys, xs = np.nonzero(solid)
        bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    faces = None
    if face_box is None:
        faces = detect_faces(img, engine=face_engine) if face_engine else detect_faces(img)
    face = list(face_box) if face_box is not None else None
    if faces:
        x, y, w, h = faces[0][:4]
        face = face or [round(x * W, 1), round(y * H, 1), round(w * W, 1), round(h * H, 1)]
    info: dict[str, Any] = {
        "file": str(out),
        "engine": engine,
        "backend": backend,
        "coverage": round(coverage, 4),
        "bbox": bbox,
        "face": face,
        "face_engine": "supplied" if face_box is not None else (None if faces is None else face_engine or "face"),
        "finish": finish,
        "model": (engine_params or {}).get(backend, {}).get("model")
        or (engine_params or {}).get(backend, {}).get("mediapipe_model"),
        "defringe_px": round(float(defringe_px) * k, 2),
        "source_size": [W, H],
    }
    if refine_head:
        from .matte_head import crown_spike  # noqa: PLC0415

        info["crown_spike"] = round(crown_spike(a, face), 5)
    if coverage < MIN_COVERAGE:
        info["reason"] = "the matte found no subject on this frame"
    return out, info


def cutouts(
    frames: list[Path],
    matte: BoundEngine,
    *,
    face_boxes: list[list[float] | None] | None = None,
    workers: int = 1,
    on_backend: Callable[[str], None] | None = None,
    skin_strength: float = 0.0,
    accent: str | None = None,
    engine_params: dict[str, dict[str, Any]] | None = None,
    model_material: dict | None = None,
    face_material: dict | None = None,
    defringe_px: float = RIM_BAND_AT_2160P,
    threads: int = 1,
    head_crop: bool = False,
    steps_s: dict[str, float] | None = None,
) -> list[tuple[Path, dict]]:
    """Cut out ordered stills with one matte engine call (and therefore one remote worker job)."""
    frames = [Path(p) for p in frames]
    if not frames:
        return []
    boxes = list(face_boxes or [None] * len(frames))
    if len(boxes) != len(frames):
        raise ValueError("face_boxes must match frames")
    original_frames = list(frames)
    original_boxes = [list(box) if box is not None else None for box in boxes]
    original_sizes = [Image.open(frame).size for frame in frames]
    crop_boxes: list[tuple[int, int, int, int] | None] = [None] * len(frames)
    if head_crop and all(box is not None for box in boxes):
        # Run one inexpensive whole-person pass instead of replacing the source
        # with a narrow head crop.  Alpha is enlarged and refined against the
        # original pixels below, so the compositor receives real source edges,
        # complete hair and shoulders, while inference stays bounded on CPU.
        aspects = [width / height for width, height in original_sizes]
        if max(aspects) - min(aspects) > 1e-3:
            raise EngineError("bad_input", "thumbnail cut-out batch frames have different aspect ratios")
        target_h = min(FULL_MATTE_HEIGHT, *(height for _width, height in original_sizes))
        target_w = max(1, round(target_h * aspects[0]))
        prepared, prepared_boxes = [], []
        for frame, box, (source_w, source_h) in zip(frames, boxes, original_sizes, strict=True):
            assert box is not None
            image = Image.open(frame).convert("RGB")
            dst = frame.with_name(frame.stem + ".full-matte.png")
            image.resize((target_w, target_h), Image.LANCZOS).save(dst)
            prepared.append(dst)
            sx, sy = target_w / source_w, target_h / source_h
            prepared_boxes.append([box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy])
        frames, boxes = prepared, prepared_boxes
    sizes = [Image.open(frame).size for frame in frames]
    if len(set(sizes)) != 1:
        raise EngineError("bad_input", "thumbnail cut-out batch frames have different sizes")
    scratch = frames[0].with_name(frames[0].stem + ".cutout-batch.d")
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True)
    used = matte
    engine_params = {b: dict(p) for b, p in (engine_params or {}).items()}  # `_run_matte` notes what really ran
    try:
        clip = _still_batch_clip(frames, scratch)
        started = time.monotonic()
        try:
            res, backend = _run_matte(
                matte, clip, scratch, engine_params, threads, len(frames), on_backend, pinned=bool(model_material)
            )
        except EngineError as e:
            if (
                matte.local is None
                or e.kind not in ("unavailable", "oom")
                or not e.fallback
                or (model_material and matte.local.manifest.id != matte.manifest.id)
            ):
                raise
            used = matte.local
            log(f"{matte.manifest.id}: {e.message}; cutting out with {used.manifest.id} on {used.backend} instead")
            res, backend = _run_matte(
                used, clip, scratch, engine_params, threads, len(frames), on_backend, pinned=bool(model_material)
            )
        alphas = list(read_alpha(Path(res.alpha)))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if steps_s is not None:
        steps_s["matte"] += time.monotonic() - started
    started = time.monotonic()
    if len(alphas) != len(frames):
        raise EngineError("failed", f"{used.manifest.id}: batch returned {len(alphas)} of {len(frames)} mattes")

    def finish(i: int) -> tuple[Path, dict]:
        alpha = alphas[i]
        if head_crop:
            mask = Image.fromarray(np.uint8(np.clip(alpha * 255, 0, 255)))
            alpha = np.asarray(mask.resize(original_sizes[i], Image.Resampling.BILINEAR), np.float32) / 255.0
        return _finish_cutout(
            original_frames[i],
            alpha,
            used.manifest.id,
            backend,
            original_boxes[i],
            skin_strength,
            accent,
            engine_params,
            defringe_px,
            refine_head=head_crop,
            face_engine=(face_material or {}).get("engine", ""),
        )

    finished = picture_map(finish, list(range(len(frames))), workers)
    for result, original, original_box, original_size, crop_box in zip(
        finished, original_frames, original_boxes, original_sizes, crop_boxes, strict=True
    ):
        info = result[1]
        info["original_source"] = str(original)
        info["original_source_size"] = list(original_size)
        info["source_face"] = original_box
        info["head_crop"] = list(crop_box) if crop_box is not None else None
    if steps_s is not None:
        steps_s["finish"] += time.monotonic() - started
    return finished


def cutout(
    frame: Path,
    matte: BoundEngine,
    *,
    face_box: list[float] | None = None,
    skin_strength: float = 0.0,
    accent: str | None = None,
    engine_params: dict[str, dict[str, Any]] | None = None,
    defringe_px: float = RIM_BAND_AT_2160P,
    threads: int = 1,
    head_crop: bool = False,
    steps_s: dict[str, float] | None = None,
) -> tuple[Path, dict]:
    """The subject of one frame; retries use this single-frame form after the first choices were batched."""
    return cutouts(
        [frame],
        matte,
        face_boxes=[face_box],
        skin_strength=skin_strength,
        accent=accent,
        engine_params=engine_params,
        defringe_px=defringe_px,
        threads=threads,
        head_crop=head_crop,
        steps_s=steps_s,
    )[0]


def _cache_key(frame: Path, matte: BoundEngine, face: list[float] | None, kwargs: dict) -> str:
    key_input = {
        "frame_sha256": hashlib.sha256(Path(frame).read_bytes()).hexdigest(),
        "face": [round(float(v), 4) for v in face] if face is not None else None,
        "head_crop": bool(kwargs.get("head_crop")),
        "defringe_px": round(float(kwargs.get("defringe_px", RIM_BAND_AT_2160P)), 4),
        "skin_strength": round(float(kwargs.get("skin_strength", 0.0)), 4),
        "accent": kwargs.get("accent"),
        "matte": matte.fingerprint() if hasattr(matte, "fingerprint") else str(matte),
        "engine_params": kwargs.get("engine_params"),
        "model": kwargs.get("model_material"),
        "face_model": kwargs.get("face_material") if face is None else None,
        "algorithm": THUMB_MATTE_ALGO,
    }
    return hashlib.sha256(json.dumps(key_input, sort_keys=True).encode()).hexdigest()[:24]


def cached_cutouts(
    frames: list[Path],
    matte: BoundEngine,
    cache_dir: Path,
    *,
    face_boxes: list[list[float] | None],
    **kwargs: Any,
) -> list[tuple[Path, dict]]:
    """Batch unique misses of compatible geometry, preserving slot order and the per-frame cache."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    keys = [_cache_key(frame, matte, box, kwargs) for frame, box in zip(frames, face_boxes, strict=True)]
    groups: dict[tuple[int, int], list[int]] = {}
    results: dict[str, tuple[Path, dict]] = {}
    pending: set[str] = set()
    for i, key in enumerate(keys):
        if key in pending or key in results:
            continue
        png, meta = cache_dir / f"{key}.png", cache_dir / f"{key}.json"
        if png.is_file() and meta.is_file():
            results[key] = png, {**json.loads(meta.read_text(encoding="utf-8")), "cache": "hit", "file": str(png)}
            continue
        # A supplied still may differ from the video. Never stretch it or downscale
        # its neighbours to the smallest still to make a single clip.
        with Image.open(frames[i]) as image:
            groups.setdefault(image.size, []).append(i)
        pending.add(key)
    for indices in groups.values():
        batch = cutouts([frames[i] for i in indices], matte, face_boxes=[face_boxes[i] for i in indices], **kwargs)
        for i, (made, info) in zip(indices, batch, strict=True):
            key = keys[i]
            png = cache_dir / f"{key}.png"
            shutil.copyfile(made, png)
            stored = {**info, "cache": "miss", "cache_key": key, "file": str(png)}
            png.with_suffix(".json").write_text(json.dumps(stored, sort_keys=True), encoding="utf-8")
            results[key] = png, stored
    ordered = []
    for key in keys:
        png, info = results[key]
        ordered.append((png, info))
        results[key] = png, {**info, "cache": "hit"}
    return ordered
