"""Foreground colour estimation for thumbnail cut-outs.

The optional PyMatting implementation is the quality path.  The fallback is a
deterministic multi-scale reconstruction from opaque foreground neighbours;
both return straight (unpremultiplied) RGB suitable for a later premultiplied
composite.
"""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

Notice = Callable[[str], None]


def _estimates_python(f: np.ndarray, inner: np.ndarray, y: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Only soft pixels use the estimates. Beyond four sigma the Gaussian has no taps."""
    out = np.empty((3, len(y), 4), np.float32)
    for i, sigma in enumerate((24, 10, 3)):
        radius = 4 * sigma
        y0, x0 = max(0, int(y.min()) - radius), max(0, int(x.min()) - radius)
        region = np.s_[y0 : int(y.max()) + radius + 1, x0 : int(x.max()) + radius + 1]
        at = (y - y0, x - x0)
        mask = inner[region].astype(np.float32)
        out[i, :, 3] = ndi.gaussian_filter(mask, sigma)[at]
        for c in range(3):
            out[i, :, c] = ndi.gaussian_filter(f[region][..., c] * mask, sigma)[at]
    return out


def _fallback(rgb: np.ndarray, alpha: np.ndarray, *, compiled: bool = False) -> np.ndarray:
    f = np.asarray(rgb, np.float32)
    a = np.clip(np.asarray(alpha, np.float32), 0, 1)
    edge = (a > 0.005) & (a < 0.97)
    if not edge.any():
        return np.clip(f, 0, 1)
    inner = a >= 0.97
    if inner.any():
        inner = ndi.binary_erosion(inner, iterations=max(6, round(0.025 * min(a.shape))))
    if not inner.any():
        inner = a >= 0.6
    if not inner.any():
        return np.clip(f, 0, 1)
    nearest = ndi.distance_transform_edt(~inner, return_distances=False, return_indices=True)
    y, x = np.nonzero(edge)
    near = f[nearest[0, y, x], nearest[1, y, x]]
    # The dense filter is faster for broad transparent areas.
    area = (int(y.max() - y.min()) + 1) * (int(x.max() - x.min()) + 1)
    if compiled and len(y) * 6 < area and a.shape[1] <= 65536:
        from ..native.exact import pick_arrays
        from ..native.thumbnails import estimates

        smooth = pick_arrays("thumb_estimates", lambda: estimates(f, inner, y, x), lambda: _estimates_python(f, inner, y, x))
    else:
        smooth = _estimates_python(f, inner, y, x)
    estimates_by_scale = []
    for plane in smooth:
        weight = plane[:, 3] + 1e-5
        estimates_by_scale.append(np.where((weight > 0.03)[:, None], plane[:, :3] / weight[:, None], near))
    estimate = 0.18 * estimates_by_scale[0] + 0.27 * estimates_by_scale[1] + 0.55 * estimates_by_scale[2]
    estimate = np.clip(0.55 * estimate + 0.45 * near, 0, 1)
    original = f[y, x]
    spill = np.linalg.norm(original - near, axis=1)
    blend = np.clip((0.97 - a[y, x]) / 0.35, 0, 1) * np.clip((spill - 0.015) / 0.18, 0, 1)
    out = np.clip(f, 0, 1)
    out[y, x] = np.clip(original * (1 - blend[:, None]) + estimate * blend[:, None], 0, 1)
    return out


def estimate_foreground(
    rgb: np.ndarray,
    alpha: np.ndarray,
    *,
    notice: Notice | None = None,
    prefer_pymatting: bool = True,
    compiled: bool = False,
) -> tuple[np.ndarray, str]:
    """Return foreground RGB in 0..1 and the implementation name."""
    f = np.asarray(rgb, np.float32)
    if f.max(initial=0) > 1.0:
        f = f / 255.0
    a = np.clip(np.asarray(alpha, np.float32), 0, 1)
    if prefer_pymatting:
        try:
            from pymatting import estimate_foreground_ml  # type: ignore[import-not-found]  # noqa: PLC0415

            out = estimate_foreground_ml(f.astype(np.float64), a.astype(np.float64))
            return np.clip(np.asarray(out, np.float32), 0, 1), "pymatting.estimate_foreground_ml"
        except (ImportError, ModuleNotFoundError):
            pass
    if notice is not None:
        notice("foreground decontamination: fallback")
    if a.size > 900_000:
        scale = min(1.0, 720.0 / max(a.shape))
        size = (max(1, round(a.shape[1] * scale)), max(1, round(a.shape[0] * scale)))
        small_f = np.asarray(Image.fromarray(np.rint(f * 255).astype(np.uint8)).resize(size, Image.Resampling.LANCZOS)) / 255.0
        small_a = (
            np.asarray(
                Image.fromarray(np.rint(a * 255).astype(np.uint8), "L").resize(size, Image.Resampling.BILINEAR),
                np.float32,
            )
            / 255.0
        )
        estimated = _fallback(small_f, small_a, compiled=compiled)
        lifted = (
            np.asarray(
                Image.fromarray(np.rint(estimated * 255).astype(np.uint8)).resize(
                    (a.shape[1], a.shape[0]), Image.Resampling.BILINEAR
                ),
                np.float32,
            )
            / 255.0
        )
        # Preserve trusted interior pixels exactly; only the soft boundary uses
        # the bounded-resolution estimate.
        np.copyto(lifted, f, where=(a >= 0.97)[..., None])
        return lifted, "multilevel-blur-fusion-720p"
    return _fallback(f, a, compiled=compiled), "multilevel-blur-fusion"
