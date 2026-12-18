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


def _fallback(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    f = np.asarray(rgb, np.float32)
    a = np.clip(np.asarray(alpha, np.float32), 0, 1)
    inner = a >= 0.97
    if inner.any():
        inner = ndi.binary_erosion(inner, iterations=max(6, round(0.025 * min(a.shape))))
    if not inner.any():
        inner = a >= 0.6
    if not inner.any():
        return np.clip(f, 0, 1)
    _d, nearest = ndi.distance_transform_edt(~inner, return_indices=True)
    near = f[nearest[0], nearest[1]]
    # Germer-style coarse-to-fine fusion: broad foreground estimates are
    # progressively replaced by the nearest trustworthy interior colour.
    estimates = []
    for sigma in (24.0, 10.0, 3.0):
        weight = ndi.gaussian_filter(inner.astype(np.float32), sigma) + 1e-5
        smooth = np.stack([ndi.gaussian_filter(f[..., c] * inner, sigma) / weight for c in range(3)], axis=-1)
        estimates.append(np.where((weight > 0.03)[..., None], smooth, near))
    estimate = 0.18 * estimates[0] + 0.27 * estimates[1] + 0.55 * estimates[2]
    estimate = np.clip(0.55 * estimate + 0.45 * near, 0, 1)
    edge = (a > 0.005) & (a < 0.97)
    spill = np.linalg.norm(f - near, axis=2)
    blend = edge * np.clip((0.97 - a) / 0.35, 0, 1) * np.clip((spill - 0.015) / 0.18, 0, 1)
    return np.clip(f * (1 - blend[..., None]) + estimate * blend[..., None], 0, 1)


def estimate_foreground(
    rgb: np.ndarray,
    alpha: np.ndarray,
    *,
    notice: Notice | None = None,
    prefer_pymatting: bool = True,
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
        estimated = _fallback(small_f, small_a)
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
        lifted[a >= 0.97] = f[a >= 0.97]
        return lifted, "multilevel-blur-fusion-720p"
    return _fallback(f, a), "multilevel-blur-fusion"
