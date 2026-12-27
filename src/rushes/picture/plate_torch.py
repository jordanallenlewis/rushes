"""The clean plate, the lens blur and the edge measurements on a graphics card, through PyTorch (issue #1086).

`rushes.picture.plate`, `rushes.picture.bokeh` and `rushes.picture.halo` stay the reference; every function here has
the name of the one it follows and computes the same equations on float32 device tensors. Pictures are (3, H, W)
instead of (H, W, 3), masks and alphas (H, W). What the reference does with a distance transform (`hole_mask`) or a
filter that mirrors the frame's border is the same set of pixels here: a dilation by the disc of that radius, and a
window that stops at the border.

PyTorch is optional (see `rushes.picture.bokeh_torch`), so it is imported inside the functions only.

Invariants:
- The mask around the subject is the reference's, pixel for pixel. Test: tests/test_plate_torch.py::test_the_mask_around_the_subject_is_the_same
- Every other result differs from the reference by rounding only. Test: tests/test_plate_torch.py::test_each_step_gives_the_reference_result
"""

from __future__ import annotations

import functools
import math
from typing import Any

import numpy as np
from scipy.fft import next_fast_len

from .bokeh import EDGE_LO, GAMMA, RANGE_TOL, clamp_unseen, disc_kernel
from .halo import BAND_PX_AT_1080P, MIN_STEP
from .plate import GHOST_DIFF, GHOST_SHARE, GHOST_SIZE, HOLE_ALPHA, LIGHT_SPREAD

MEDIAN_ROWS = 64  # rows of the plate's median sorted at once: 48 samples at 960 px wide take about 100 MB


@functools.lru_cache(maxsize=64)
def _weights(n_in: int, n_out: int) -> np.ndarray:
    """(n_out, n_in): Pillow's bilinear resize of one axis (a triangle as wide as the shrink factor)."""
    scale = n_in / n_out
    wide = max(scale, 1.0)
    centre = (np.arange(n_out) + 0.5)[:, None] * scale
    w = np.clip(1.0 - np.abs((np.arange(n_in) + 0.5)[None] - centre) / wide, 0.0, None)
    return (w / w.sum(1, keepdims=True)).astype(np.float32)


@functools.lru_cache(maxsize=64)
def _on(device: Any, n_in: int, n_out: int) -> Any:
    import torch  # noqa: PLC0415

    with torch.inference_mode(False):
        return torch.from_numpy(_weights(n_in, n_out)).to(device)


def resize(x: Any, size: tuple[int, int]) -> Any:
    """`plate.resize` of (..., H, W) to ``size`` (w, h)."""
    h, w = x.shape[-2:]
    if (w, h) == tuple(size):
        return x
    return _on(x.device, h, size[1]) @ (x @ _on(x.device, w, size[0]).T)


def _windowed(x: Any, reach: int, outside: float) -> Any:
    """The maximum of (..., H, W) over ``2 * reach + 1`` px squares; ``outside`` is the value beyond the frame."""
    import torch.nn.functional as F  # noqa: PLC0415, N812

    size, shape = 2 * reach + 1, x.shape
    x = F.pad(x.reshape(-1, 1, *shape[-2:]), (reach,) * 4, value=outside)
    return F.max_pool2d(F.max_pool2d(x, (size, 1), stride=1), (1, size), stride=1).reshape(shape)


def _highest(x: Any, reach: int) -> Any:
    return _windowed(x, reach, -math.inf)


def _lowest(x: Any, reach: int) -> Any:
    return -_windowed(-x, reach, -math.inf)


def dilate(mask: Any, reach: int) -> Any:
    return _windowed(mask.float(), reach, 0.0) > 0


def erode(mask: Any, reach: int, outside: bool = True) -> Any:
    """``outside``: beyond the frame counts as mask (scipy's ``border_value``)."""
    return _windowed((~mask).float(), reach, 0.0 if outside else 1.0) == 0


def _separable(x: Any, kernel: Any, mirror: bool = False) -> Any:
    """(C, H, W) filtered along both axes; the border's pixel is repeated, or the picture mirrored at the border."""
    import torch  # noqa: PLC0415
    import torch.nn.functional as F  # noqa: PLC0415, N812

    r = kernel.numel() // 2
    if mirror:
        x = torch.cat([x[:, :r].flip(1), x, x[:, -r:].flip(1)], 1)
        x = torch.cat([x[..., :r].flip(2), x, x[..., -r:].flip(2)], 2)[:, None]
    else:
        x = F.pad(x[:, None], (r,) * 4, mode="replicate")
    return F.conv2d(F.conv2d(x, kernel.view(1, 1, -1, 1)), kernel.view(1, 1, 1, -1))[:, 0]


def gaussian(x: Any, sigma: float, mirror: bool = False) -> Any:
    """`scipy.ndimage.gaussian_filter` of (H, W) with ``mode="nearest"``, or its own default (``mirror``)."""
    import torch  # noqa: PLC0415

    r = int(4.0 * sigma + 0.5)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    return _separable(x[None], torch.from_numpy((k / k.sum()).astype(np.float32)).to(x.device), mirror)[0]


def hole_mask(alpha: Any, grow: int) -> Any:
    import torch  # noqa: PLC0415

    on = alpha > HOLE_ALPHA
    if grow <= 0:
        return on
    y, x = np.mgrid[-grow : grow + 1, -grow : grow + 1]
    disc = torch.from_numpy((x * x + y * y <= grow * grow).astype(np.float32)).to(alpha.device)
    return torch.nn.functional.conv2d(on.float()[None, None], disc[None, None], padding=grow)[0, 0] > 0.5


def _halve(x: Any) -> Any:
    import torch.nn.functional as F  # noqa: PLC0415, N812

    h, w = x.shape[-2:]
    if h % 2 or w % 2:
        x = F.pad(x, (0, w % 2, 0, h % 2), mode="replicate")
    return F.avg_pool2d(x, 2)


def push_pull(img: Any, weight: Any, levels: int = 12, confidence: float = 4.0) -> Any:
    import torch  # noqa: PLC0415

    w = weight.clamp(0.0, 1.0)
    cur = torch.cat([img * w, w[None]])[None]  # the weighted picture and its weights go down together
    pyr = [cur]
    while len(pyr) < levels and min(pyr[-1].shape[-2:]) > 2:
        pyr.append(_halve(pyr[-1]))
    full, some = torch.stack([torch.stack([(p[0, 3] > 0).all(), (p[0, 3] > 0).any()]) for p in pyr]).T.tolist()
    if not some[0]:
        return img.clone()
    if True in full:
        pyr = pyr[: full.index(True) + 1]
    fill = None
    for p in reversed(pyr):
        w_l = p[0, 3]
        own = p[0, :3] / w_l.clamp_min(1e-8)
        if fill is None:
            on = (w_l > 0).float()
            fill = torch.where(w_l > 0, own, ((own * on).sum((1, 2)) / on.sum().clamp_min(1.0))[:, None, None])
            continue
        a = (w_l * confidence).clamp(0.0, 1.0)
        fill = a * own + (1.0 - a) * resize(fill, (w_l.shape[1], w_l.shape[0]))
    return torch.where(w >= 1.0, img, fill)


def clean_plate(frames: list[Any], alphas: list[Any], grow: int) -> tuple[Any, Any]:
    """``(plate, unseen)``."""
    import torch  # noqa: PLC0415

    F = torch.stack(frames)
    holes = torch.stack([hole_mask(a, grow) for a in alphas])
    seen = (~holes).sum(0)
    hide = holes & (seen > 0)
    med = torch.empty_like(F[0])
    for y in range(0, F.shape[2], MEDIAN_ROWS):
        rows = slice(y, y + MEDIAN_ROWS)
        s = torch.where(hide[:, None, rows], math.inf, F[:, :, rows]).sort(dim=0).values
        n = (~hide[:, rows]).sum(0)[None, None].expand(1, 3, -1, -1)
        med[:, rows] = (s.gather(0, (n - 1) // 2)[0] + s.gather(0, n // 2)[0]) / 2.0
    valid = seen >= (2 if len(frames) >= 4 else 1)
    return push_pull(torch.where(valid, med, 0.0), valid.float()), ~valid


def lighting_steady(frames: list[Any], alphas: list[Any], grow: int) -> bool:
    import torch  # noqa: PLC0415

    rows = []
    for f, a in zip(frames, alphas, strict=True):
        out = (~hole_mask(a, grow)).float()
        rows.append(torch.stack([(f.mean(0) * out).sum(), out.sum()]))
    levels = [total / n for total, n in torch.stack(rows).tolist() if n]
    if len(levels) < 2:
        return True
    return (max(levels) - min(levels)) <= LIGHT_SPREAD * max(float(np.median(levels)), 1e-3)


def frame_agrees(frame: Any, alpha: Any, plate: Any, grow: int) -> bool:
    far = ((frame - plate).abs().amax(0) > GHOST_DIFF) & ~hole_mask(alpha, grow)
    if float(far.float().mean()) <= GHOST_SHARE:
        return True
    reach = (max(3, round(GHOST_SIZE * plate.shape[2])) | 1) // 2
    return float(dilate(erode(far, reach, outside=False), reach).float().mean()) <= GHOST_SHARE


def recover_unseen_background(frame: Any, alpha: Any, plate: Any, unseen: Any, grow: int) -> tuple[Any, bool]:
    import torch  # noqa: PLC0415

    candidate = unseen & (alpha >= HOLE_ALPHA) & (alpha < 0.5)
    visible = alpha < HOLE_ALPHA
    reach = max(6, round(24 * frame.shape[2] / 1920))
    lo = _lowest(torch.where(visible, frame, math.inf), reach)
    hi = _highest(torch.where(visible, frame, -math.inf), reach)
    safe = candidate & ((frame >= lo - 0.05) & (frame <= hi + 0.05)).all(0)
    if not bool(safe.any()):
        return plate, False
    sigma = max(1.0, grow / 2.0)
    weight, support = gaussian(safe.float(), sigma), gaussian(unseen.float(), sigma)
    weight = torch.where(support > 1e-4, weight / support.clamp_min(1e-4), 0.0)
    weight = torch.where(safe, weight, 0.0).clamp(0.0, 1.0)
    return weight * frame + (1.0 - weight) * plate, True


def fill_background(frame: Any, alpha: Any, grow: int) -> Any:
    """The frame outside the subject's hole and a push-pull fill of its own background inside it."""
    hole = hole_mask(alpha, grow)
    if not bool(hole.any()):
        return frame
    keep = (1.0 - gaussian(hole.float(), max(1.0, grow / 2.0), mirror=True)).clamp(0.0, 1.0) * ~hole
    return keep * frame + (1.0 - keep) * push_pull(frame, keep**2)


def layered_blur(plate: Any, max_coc_px: float) -> Any:
    """The flat plate (no depth) as a lens would blur it."""
    import torch  # noqa: PLC0415
    import torch.nn.functional as F  # noqa: PLC0415, N812

    if max_coc_px <= 0.25:
        return plate
    k = torch.from_numpy(disc_kernel(max_coc_px)).to(plate.device)
    p, (h, w) = k.shape[0] // 2, plate.shape[-2:]
    mode = "reflect" if min(plate.shape[-2:]) > p else "replicate"
    lin = F.pad((plate.clamp(0.0, 1.0) ** GAMMA)[:, None], (p,) * 4, mode=mode)[:, 0]
    # through the frequencies, as the reference: the disc has thousands of samples, and `conv2d` took 55 ms of the 62 ms a
    # 1080p frame needs on an RTX 5080
    size = [next_fast_len(n, real=True) for n in lin.shape[-2:]]
    out = torch.fft.irfft2(torch.fft.rfft2(lin, s=size) * torch.fft.rfft2(k, s=size), s=size)
    return out[:, 2 * p : 2 * p + h, 2 * p : 2 * p + w].clamp(0.0, 1.0) ** (1.0 / GAMMA)


def band_range_luma(out: Any, alpha: Any, blurred: Any, frame: Any, quantum: float, clipped: Any, grain: Any = None) -> Any:
    """``(bad, total, clipped)`` as a tensor of three counts. ``grain``: where only the added noise left the range."""
    import torch  # noqa: PLC0415

    band = (alpha >= EDGE_LO) & (alpha < 1.0)
    r = max(12, round(24 * alpha.shape[1] / 1920))
    sub = alpha >= 0.5
    lo = torch.minimum(_lowest(torch.where(sub, frame, math.inf), r), _lowest(blurred, r))
    hi = torch.maximum(_highest(torch.where(sub, frame, -math.inf), r), _highest(blurred, r))
    tolerance = RANGE_TOL + quantum
    hit = band & clipped
    if grain is not None:
        hit |= band & grain & ~clamp_unseen(out, alpha * frame + (1.0 - alpha) * blurred)
    fail = band & ((out < lo - tolerance) | (out > hi + tolerance))
    return torch.stack([(fail | hit).sum(), band.sum(), hit.sum()])


def halo_deviations(alpha: Any, *lumas: Any) -> list[np.ndarray | None]:
    """`halo.halo_deviations` for each of ``lumas`` on the same alpha."""
    import torch  # noqa: PLC0415

    on = alpha >= 0.5
    k = max(2, round(BAND_PX_AT_1080P * alpha.shape[1] / 1920))
    size = 12 * k + 1
    box = torch.full((size,), 1.0 / size, device=alpha.device)
    inside, outside = erode(on, 2 * k), ~dilate(on, 2 * k)
    band = dilate(on, k) & ~erode(on, k)
    masks = torch.stack([inside, outside]).float()
    share = _separable(masks, box)
    got: list[np.ndarray | None] = []
    for luma in lumas:
        yi, yo = _separable(luma * masks, box) / share.clamp_min(1e-6)
        step = (yi - yo).abs()
        ok = band & (share > 0.02).all(0) & (step >= MIN_STEP)
        expect = alpha * yi + (1.0 - alpha) * yo
        dev = ((luma - expect).abs()[ok] / step[ok]).clamp_max(1.0).cpu().numpy()
        got.append(dev if dev.size else None)
    return got


class Flicker:
    """`rushes.stages.bokeh._Flicker` on the device: the differences are read back once, at the end."""

    def __init__(self) -> None:
        self.rows: list[Any] = []
        self.prev: Any = None

    def add(self, img: Any, bg: Any, static: bool) -> None:
        import torch  # noqa: PLC0415

        if self.prev is not None and static:
            with torch.inference_mode():
                n = bg.sum()
                diff = ((img - self.prev).abs() * bg).sum() if img is not self.prev else torch.zeros((), device=n.device)
                self.rows.append(torch.stack([diff / (3 * n).clamp_min(1), (n > 0).float()]))
        self.prev = img

    def value(self) -> float | None:
        import torch  # noqa: PLC0415

        seen = [v for v, on in torch.stack(self.rows).tolist() if on] if self.rows else []
        return round(sum(seen) / len(seen), 7) if seen else None
