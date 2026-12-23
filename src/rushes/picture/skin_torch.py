"""Skin evening on PyTorch, for a GPU (CUDA, ROCm, Apple MPS) or PyTorch's CPU: the same mask, retouch, splice and
gate measurements as the NumPy path (`rushes.picture.skin`, `rushes.stages.skin`), which stays the reference and the
fallback. Issue 61: the NumPy path runs every frame's filters on the CPU while a GPU sits idle.

Every function here mirrors one of the NumPy reference and keeps its arithmetic: SciPy's Gaussian (truncate 4, mode
"reflect" = half-sample symmetric), box and Laplace filters as separable convolutions on reflect-padded tensors, the
Euclidean grow as a disc dilation (``distance_transform_edt(~m) <= r`` is exactly a dilation by the disc of integer
offsets within ``r``), the bilinear resizes with the same pixel-centre mapping, ``map_coordinates`` (order 1, mode
"constant") as a border-clamped ``grid_sample`` zeroed outside the source, and the dither from the same precomputed
screen-space pattern. Results match the reference to float32 rounding (tests/test_skin_torch.py compares both on the
same frames). Images are (C, H, W) float32 tensors on one device; landmarks and polygons stay NumPy (tiny).

PyTorch is optional (the ``gpu`` extra); nothing imports this module unless the skin stage chose a torch device.

Invariants:
- Zero strength produces no replacement frames. Test: tests/test_skin_torch.py::test_no_face_and_zero_strength_change_nothing
- Match NumPy gradients and the reference mask edge width. Test: tests/test_skin_torch.py::test_quantile_and_gradient_match_numpy
"""

from __future__ import annotations

import functools
from dataclasses import dataclass

import numpy as np
import torch
import torch.nn.functional as F

from . import skin as ref

__all__ = ["Download", "Meter", "Prepared", "SkinTorch", "pick_device", "to_device"]


def pick_device(setting: str = "auto") -> torch.device | None:
    """The torch device skin runs on for a ``skin.device`` setting, or None for the NumPy path.

    ``auto``: a GPU when torch sees one (CUDA, which is also how ROCm builds appear, then Apple MPS), else None.
    ``torch``: that GPU, else torch's CPU. ``cpu``: None (the NumPy reference)."""
    if setting == "cpu":
        return None
    if torch.cuda.is_available():
        return torch.device("cuda")
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return torch.device("mps")
    return torch.device("cpu") if setting == "torch" else None


# ------------------------------------------------------------------------------------------------- filters
def _queue(device: torch.device) -> int:
    """The queue work on ``device`` goes to now: the current CUDA stream's handle, 0 elsewhere. Small tensors
    cached across frames are kept per queue: pieces retouched at once each queue on a CUDA stream of their own, and a tensor
    made on one stream is not safe to read on another without a wait (streams do not order each other), nor to free
    while another stream may still read it."""
    return torch.cuda.current_stream(device).cuda_stream if device.type == "cuda" else 0


def _reflect_index(n: int, p: int, device: torch.device) -> torch.Tensor:
    """Indices of a length-``n`` axis padded by ``p`` on both sides, SciPy "reflect" (d c b a | a b c d | d c b a).
    Made on the device (a host copy would wait for the device: face boxes change size every frame)."""
    i = torch.remainder(torch.arange(-p, n + p, device=device), 2 * n)
    return torch.where(i >= n, 2 * n - 1 - i, i)


def _pad(x: torch.Tensor, py: int, px: int, mode: str) -> torch.Tensor:
    """Pad the last two axes of ``x``: ``reflect`` (SciPy's), ``constant`` (zeros) or ``nearest`` (edge)."""
    if mode == "constant":
        return F.pad(x, (px, px, py, py))
    h, w = x.shape[-2:]
    if mode == "nearest":
        iy = torch.arange(-py, h + py, device=x.device).clamp(0, h - 1)
        ix = torch.arange(-px, w + px, device=x.device).clamp(0, w - 1)
    else:
        iy, ix = _reflect_index(h, py, x.device), _reflect_index(w, px, x.device)
    if py:
        x = x.index_select(-2, iy)
    if px:
        x = x.index_select(-1, ix)
    return x


def _band(n: int, k: torch.Tensor, mode: str) -> torch.Tensor:
    """The (n, n) matrix ``M`` with ``M @ v`` the correlation of a length-``n`` vector ``v`` with the 1-D kernel ``k``
    (odd length, centred) under padding ``mode``: each output row holds the kernel's weights at the input samples
    its taps read, so the padding is folded in (reflect and nearest repeat edge samples; constant drops the taps
    that fall outside). Built on the device, no host wait."""
    r, taps = k.numel() // 2, k.numel()
    dev = k.device
    if mode == "constant":
        src = torch.arange(-r, n + r, device=dev)
        weight = (src >= 0) & (src < n)
        src = src.clamp(0, n - 1)
    elif mode == "nearest":
        src, weight = torch.arange(-r, n + r, device=dev).clamp(0, n - 1), None
    else:
        src, weight = _reflect_index(n, r, dev), None
    at = torch.arange(n, device=dev)[:, None] + torch.arange(taps, device=dev)[None, :]  # (out, tap) -> padded index
    w = k[None, :].expand(n, taps)
    if weight is not None:
        w = w * weight[at]
    m = torch.zeros((n, n), dtype=k.dtype, device=dev)
    m.index_put_((torch.arange(n, device=dev)[:, None].expand(n, taps), src[at]), w, accumulate=True)
    return m


def _sep(x: torch.Tensor, ky: torch.Tensor | None, kx: torch.Tensor | None, mode: str) -> torch.Tensor:
    """Separable correlation of every (H, W) plane of ``x`` (..., H, W) with 1-D kernels (odd length, centred).

    On ROCm each kernel runs as one matrix product with its band matrix (`_band`). MIOpen looks up a new algorithm
    for every input shape, and face boxes change shape every frame, so a 1-D convolution there took 0.7-1.1 s per
    call on an AMD 890M. The products take about 11 ms, whatever the kernel's width."""
    shape = x.shape
    if _rocm(x.device):
        y = x.reshape(-1, shape[-2], shape[-1])
        if ky is not None:
            y = _band(shape[-2], ky.to(x.dtype), mode) @ y
        if kx is not None:
            y = y @ _band(shape[-1], kx.to(x.dtype), mode).T
        return y.reshape(shape)
    y = x.reshape(-1, 1, shape[-2], shape[-1])
    if ky is not None:
        r = ky.numel() // 2
        y = F.conv2d(_pad(y, r, 0, mode), ky.view(1, 1, -1, 1))
    if kx is not None:
        r = kx.numel() // 2
        y = F.conv2d(_pad(y, 0, r, mode), kx.view(1, 1, 1, -1))
    return y.reshape(shape)


def _wide(device: torch.device) -> torch.dtype:
    """float64 where the device has it (the reference builds its kernels in float64), else float32 (Apple MPS)."""
    return torch.float32 if device.type == "mps" else torch.float64


def _gauss_kernel(sigma: float, device: torch.device) -> torch.Tensor:
    """SciPy's Gaussian kernel, built on the device (no host copy, so no stall per filter)."""
    r = int(4.0 * float(sigma) + 0.5)  # SciPy's truncate = 4.0
    x = torch.arange(-r, r + 1, dtype=_wide(device), device=device)
    k = torch.exp(-0.5 / (float(sigma) * float(sigma)) * x * x)
    return (k / k.sum()).to(torch.float32)


def gaussian(x: torch.Tensor, sigma: float, mode: str = "reflect") -> torch.Tensor:
    """``ndi.gaussian_filter`` over the last two axes (same sigma on both)."""
    k = _gauss_kernel(float(sigma), x.device)
    return _sep(x, k, k, mode)


def uniform(x: torch.Tensor, size: int) -> torch.Tensor:
    """``ndi.uniform_filter`` (box, odd ``size``, mode reflect) over the last two axes."""
    k = torch.full((size,), 1.0 / size, dtype=x.dtype, device=x.device)
    return _sep(x, k, k, "reflect")


def _laplace_kernel(device: torch.device) -> torch.Tensor:
    return _laplace_kernel_on(device, _queue(device))


@functools.lru_cache(maxsize=8)
def _laplace_kernel_on(device: torch.device, queue: int) -> torch.Tensor:  # noqa: ARG001 - cache key (`_queue`)
    return torch.tensor([1.0, -2.0, 1.0], dtype=torch.float32, device=device)


def laplace(x: torch.Tensor) -> torch.Tensor:
    """``ndi.laplace`` (mode reflect) of an (H, W) plane."""
    k = _laplace_kernel(x.device)
    return _sep(x, k, None, "reflect") + _sep(x, None, k, "reflect")


def resize(x: torch.Tensor, shape: tuple[int, int], antialias: bool = False) -> torch.Tensor:
    """Bilinear resize of (C, H, W) to ``shape`` with pixel centres aligned: OpenCV's ``INTER_LINEAR`` (the skin/5
    work-scale boundary); with ``antialias`` also Pillow's ``BILINEAR`` when shrinking (they agree when enlarging)."""
    if tuple(x.shape[-2:]) == tuple(shape):
        return x
    return F.interpolate(x[None], size=tuple(shape), mode="bilinear", align_corners=False, antialias=antialias)[0]


def blur(x: torch.Tensor, sigma: float) -> torch.Tensor:
    """`rushes.picture.skin._blur` on (C, H, W): wide Gaussians run on a box-decimated copy, then enlarge back."""
    if sigma < 6:
        return gaussian(x, sigma)
    f = int(sigma // 3)
    h, w = x.shape[-2:]
    hh, ww = -(-h // f), -(-w // f)
    big = F.pad(x[None], (0, ww * f - w, 0, hh * f - h), mode="replicate")[0] if (hh * f - h or ww * f - w) else x
    small = F.avg_pool2d(big[None], f)[0]
    small = gaussian(small, sigma / f)
    return resize(small, (hh * f, ww * f))[..., :h, :w]


def _disc(r: float, device: torch.device) -> torch.Tensor:
    R = int(np.floor(r))
    a = torch.arange(-R, R + 1, device=device, dtype=torch.float32)
    return (a[:, None] ** 2 + a[None, :] ** 2 <= float(r) * float(r)).to(torch.float32)  # small integers: exact


DIRECT_GROW_R = 32  # grows up to this radius run as one direct convolution; wider ones through the FFT
FFT_BLOCK = 128
# devices whose torch builds have FFT kernels for every supported torch (>= 2.2): MPS gained them only in 2.3 and
# other backends vary, so wide grows elsewhere run as disc rows (`_grow_rows`), which needs no FFT
FFT_DEVICES = ("cpu", "cuda")
# On ROCm, MIOpen runs a wide direct convolution through im2col: a 65 px disc over a 4K face box asked for a 6.8 GB
# workspace in one allocation (on an integrated GPU that is host RAM). Past this radius ROCm grows by disc rows (also
# instead of the FFT for the widest), which needs no workspace and gives the same 0/1 plane.
ROCM_DIRECT_GROW_R = 4


def _rocm(device: torch.device) -> bool:
    return device.type == "cuda" and bool(getattr(torch.version, "hip", None))


def _direct_grow(device: torch.device, R: int) -> bool:
    """Whether a grow of radius ``R`` runs as one direct convolution on ``device``."""
    if R > DIRECT_GROW_R:
        return False
    return not (_rocm(device) and R > ROCM_DIRECT_GROW_R)


@functools.lru_cache(maxsize=64)
def _disc_rows(r: float) -> tuple[int, ...]:
    """Half-width of each row of `_disc` (radius ``r``): row ``i`` covers columns ``-a..a``, as the disc is convex."""
    k = _disc(r, torch.device("cpu")).numpy()
    return tuple(int(row.sum()) // 2 for row in k)


def _grow_rows(on: torch.Tensor, r: float) -> torch.Tensor:
    """The disc dilation of a 0/1 plane without an FFT: each row of the disc is a horizontal run, found from a running
    count (whole numbers below 2**24, exact in float32), and the runs' rows are OR-ed together shifted. The same
    result as the correlation with `_disc` on any device."""
    rows = _disc_rows(float(r))
    R = len(rows) // 2
    h, w = on.shape
    cs = torch.cumsum(F.pad(on, (R + 1, R)), dim=1)  # count of each row's padded columns up to j
    runs: dict[int, torch.Tensor] = {}
    for a in set(rows):
        runs[a] = F.pad(cs[:, R + a + 1 : R + a + 1 + w] - cs[:, R - a : R - a + w], (0, 0, R, R))
    hit = torch.zeros_like(on)
    for i, a in enumerate(rows):
        hit = torch.maximum(hit, runs[a][i : i + h])
    return hit


def grow(m: torch.Tensor, r: float) -> torch.Tensor:
    """`rushes.picture.skin._grow`: ``m > 0.5`` dilated by the disc of radius ``r`` px, as float 0/1 (H, W)."""
    on = (m > 0.5).to(torch.float32)
    if r < 0.5:  # (an empty mask grows to an empty mask: no host check needed)
        return on
    k = _disc(r, m.device)
    R = k.shape[0] // 2
    h, w = on.shape
    if _direct_grow(m.device, R):
        hit = F.conv2d(F.pad(on, (R, R, R, R))[None, None], k[None, None])[0, 0]
    elif R <= DIRECT_GROW_R or m.device.type not in FFT_DEVICES or _rocm(m.device):  # ROCm: every grow past 4 px
        hit = _grow_rows(on, r)
    else:  # wide grows (4K faces): the same correlation through the FFT; counts are whole numbers, so > 0.5 is exact
        # (sizes rounded up to whole blocks, so the FFT plans are reused from frame to frame instead of rebuilt)
        H, W = -(-(h + 2 * R) // FFT_BLOCK) * FFT_BLOCK, -(-(w + 2 * R) // FFT_BLOCK) * FFT_BLOCK
        a = torch.fft.rfft2(F.pad(on, (R, R, R, R)), s=(H, W))
        b = torch.fft.rfft2(k, s=(H, W))
        hit = torch.fft.irfft2(a * b, s=(H, W))[2 * R : 2 * R + h, 2 * R : 2 * R + w]
    return (hit > 0.5).to(torch.float32)


def _quantile(x: torch.Tensor, q: float) -> float:
    """NumPy's default (linear) quantile of a 1-D tensor; ``q = 0.5`` is ``np.median``."""
    s = torch.sort(x.reshape(-1)).values
    n = s.numel()
    pos = q * (n - 1)
    lo = int(np.floor(pos))
    hi = min(lo + 1, n - 1)
    a, b = float(s[lo]), float(s[hi])
    return a + (b - a) * (pos - lo)


def _masked_median(x: torch.Tensor, keep: torch.Tensor) -> torch.Tensor:
    """``np.median(x[keep])`` as a 0-d tensor on the device, without a host sync (NaN when nothing is kept): the
    kept values sorted first (the rest set to +inf), the two middle ones picked by index and averaged."""
    v = torch.where(keep, x, torch.full((), float("inf"), dtype=x.dtype, device=x.device)).reshape(-1)
    s = torch.sort(v).values
    n = keep.sum()
    lo = ((n - 1).clamp_min(0)) // 2
    hi = torch.minimum(n // 2, (n - 1).clamp_min(0))
    a, b = s[lo].to(_wide(x.device)), s[hi].to(_wide(x.device))
    return torch.where(n > 0, a + (b - a) * 0.5, torch.full((), float("nan"), dtype=a.dtype, device=x.device))


def _gradient(x: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
    """``np.gradient`` of an (H, W) plane: (d/dy, d/dx), central inside, one-sided at the edges (H, W >= 2)."""

    def axis(a: torch.Tensor, dim: int) -> torch.Tensor:
        n = a.shape[dim]
        g = torch.empty_like(a)
        mid = (a.narrow(dim, 2, n - 2) - a.narrow(dim, 0, n - 2)) / 2
        g.narrow(dim, 1, n - 2).copy_(mid)
        g.narrow(dim, 0, 1).copy_(a.narrow(dim, 1, 1) - a.narrow(dim, 0, 1))
        g.narrow(dim, n - 1, 1).copy_(a.narrow(dim, n - 1, 1) - a.narrow(dim, n - 2, 1))
        return g

    return axis(x, 0), axis(x, 1)


def luma(rgb: torch.Tensor, full: float) -> torch.Tensor:
    """`rushes.picture.skin.luma` of (3, H, W): Rec. 709 luma in 8-bit levels, float32."""
    scale = 255.0 / full
    x = rgb.to(torch.float32)
    return (np.float32(0.2126 * scale) * x[0] + np.float32(0.7152 * scale) * x[1] + np.float32(0.0722 * scale) * x[2]).to(
        torch.float32
    )


def _mix(x: torch.Tensor, m: np.ndarray) -> torch.Tensor:
    return torch.stack(
        [
            float(np.float32(m[i, 0])) * x[0] + float(np.float32(m[i, 1])) * x[1] + float(np.float32(m[i, 2])) * x[2]
            for i in range(m.shape[0])
        ]
    )


_WHITE = ref._WHITE.astype(np.float32)
_D = ref._D


def _lab(rgb: torch.Tensor) -> torch.Tensor:
    c = rgb.clamp(0, 1)
    lin = torch.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    xyz = _mix(lin, ref._M)
    t = torch.stack([xyz[c] / float(_WHITE[c]) for c in range(3)])
    f = torch.where(t > _D**3, t.clamp_min(0) ** (1.0 / 3.0), t / (3 * _D * _D) + 4 / 29)
    return torch.stack([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def _rgb(lab: torch.Tensor) -> torch.Tensor:
    fy = (lab[0] + 16) / 116
    f = torch.stack([fy + lab[1] / 500, fy, fy - lab[2] / 200])
    t = torch.where(f > _D, f**3, 3 * _D * _D * (f - 4 / 29))
    t = torch.stack([t[c] * float(_WHITE[c]) for c in range(3)])
    lin = _mix(t, ref._M_INV).clamp(0, 1)
    return torch.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)


def _guided(I: torch.Tensor, r: int, eps: float) -> torch.Tensor:
    k = 2 * r + 1
    m = uniform(I, k)
    v = uniform(I * I, k) - m * m
    a = v / (v + eps)
    b = m - a * m
    return uniform(a, k) * I + uniform(b, k)


def _floor(m: torch.Tensor) -> torch.Tensor:
    return m.masked_fill_(m < ref.MASK_FLOOR, 0.0)


def mask_resize(mask: torch.Tensor, shape: tuple[int, int]) -> torch.Tensor:
    """`rushes.picture.skin.mask_resize` of a (C, H, W) mask: bilinear (OpenCV's), clipped, the floor kept."""
    return _floor(resize(mask, shape).clamp(0, 1))


# ------------------------------------------------------------------------------------------------- geometry
def _beard(shape: tuple[int, int], P: np.ndarray, device: torch.device) -> torch.Tensor:
    """`rushes.picture.skin._beard` on the device."""
    el, er = P[ref.FEATURES["eye_l"]].mean(0), P[ref.FEATURES["eye_r"]].mean(0)
    ec, mc = (el + er) / 2, P[ref.FEATURES["lips"]].mean(0)
    ux = el - er
    iod = float(np.linalg.norm(ux))
    ux = ux / max(iod, 1e-3)
    dy = mc - ec
    ly = float(np.linalg.norm(dy))
    uy = dy / max(ly, 1e-3)
    yy = torch.arange(shape[0], device=device, dtype=torch.float32)[:, None]
    xx = torch.arange(shape[1], device=device, dtype=torch.float32)[None, :]
    vx, vy = xx - float(ec[0]), yy - float(ec[1])
    X = (vx * float(ux[0]) + vy * float(ux[1])).abs() / max(iod, 1e-3)
    Y = (vx * float(uy[0]) + vy * float(uy[1])) / max(ly, 1e-3)
    edge = 0.78 - 0.36 * (X - 0.3).clamp(0, 1.2)
    return ((Y - edge) / 0.12 + 0.5).clamp(0, 1)


def _affine(src_pts: np.ndarray, dst_pts: np.ndarray) -> np.ndarray:
    from ..stages.skin import STABLE  # noqa: PLC0415 - the stage owns the stable-landmark list

    idx = [i for i in STABLE if i < len(src_pts)]
    d = np.c_[np.asarray(dst_pts, np.float64)[idx, :2], np.ones(len(idx))]
    return np.linalg.lstsq(d, np.asarray(src_pts, np.float64)[idx, :2], rcond=None)[0]


def warp_prev(prev: torch.Tensor, pbox, prev_pts: np.ndarray, box, pts: np.ndarray) -> torch.Tensor:  # noqa: ANN001
    """`rushes.stages.skin.warp_prev` on (C, h, w): the previous layer moved by the face's affine motion, bilinear,
    0 outside the previous layer (``map_coordinates`` order 1, mode constant)."""
    x0, y0, x1, y1 = box
    px0, py0 = pbox[0], pbox[1]
    A = _affine(prev_pts, pts)
    dev = prev.device
    yy = torch.arange(y0, y1, device=dev, dtype=torch.float32)[:, None]
    xx = torch.arange(x0, x1, device=dev, dtype=torch.float32)[None, :]
    sx = xx * float(A[0, 0]) + yy * float(A[1, 0]) + float(A[2, 0] - px0)
    sy = xx * float(A[0, 1]) + yy * float(A[1, 1]) + float(A[2, 1] - py0)
    ph, pw = prev.shape[-2:]
    inside = (sx >= 0) & (sx <= pw - 1) & (sy >= 0) & (sy <= ph - 1)
    gx = sx * (2.0 / max(pw - 1, 1)) - 1.0
    gy = sy * (2.0 / max(ph - 1, 1)) - 1.0
    grid = torch.stack([gx, gy], -1)[None]
    out = F.grid_sample(prev[None], grid, mode="bilinear", padding_mode="border", align_corners=True)[0]
    return out * inside.to(out.dtype)


# ------------------------------------------------------------------------------------------------- the engine
@dataclass
class Prepared:
    """One frame's spatial correction on the device (`rushes.picture.skin.PreparedRetouch`)."""

    roi: torch.Tensor | None
    mt: torch.Tensor | None
    mr: torch.Tensor | None
    deltas: torch.Tensor | None
    box: tuple[int, int, int, int]


class SkinTorch:
    """Per-piece state that does not change from frame to frame: the device, the frame size and its dither pattern."""

    def __init__(self, device: torch.device, size: tuple[int, int], full: float):
        self.device = device
        self.W, self.H = int(size[0]), int(size[1])
        self.full = float(full)
        # the fixed screen-space dither (`rushes.picture.skin.dither_round`), computed once in float64 as the
        # reference does, then sliced per box: luma and chroma planes both index it from their own top-left
        self.dither = torch.as_tensor(_dither_pattern(self.H, self.W), device=device)

    # ----------------------------------------------------------------------------------------- io
    def upload(self, a: np.ndarray) -> torch.Tensor:
        """An (H, W, C) or (H, W) array as a (C, H, W) / (H, W) tensor on the device (integers stay integers;
        16-bit samples become int32). On CUDA the array is staged in pinned memory, so the copy is queued on the
        stream instead of synchronising it (a copy from pageable memory waits for all the work queued before it)."""
        return to_device(a, self.device)

    def box_stats(self, mask: torch.Tensor) -> Download:
        """Where ``mask`` (2, H, W) is above 0, for `prepare`: [any, first row, last row, first column, last column],
        queued to the host (`Download.get` waits for it). Asked one frame ahead, so the device never idles on it."""
        on = torch.maximum(mask[0], mask[1]) > 0
        rows, cols = on.any(1), on.any(0)

        def first(v: torch.Tensor) -> torch.Tensor:  # argmax returns the first maximum
            return torch.argmax(v.to(torch.int32))

        def last(v: torch.Tensor) -> torch.Tensor:
            return v.numel() - 1 - torch.argmax(v.flip(0).to(torch.int32))

        stats = torch.stack([rows.any().to(torch.int64), first(rows), last(rows), first(cols), last(cols)])
        return Download(stats)

    # ----------------------------------------------------------------------------------------- the mask
    def mask(
        self,
        frame: torch.Tensor,
        landmarks: np.ndarray,
        seg: np.ndarray | None,
        prev: torch.Tensor | None,
        protect_beard: bool = False,
        feather: float = ref.FEATHER,
    ) -> torch.Tensor:
        """`rushes.picture.skin.skin_mask` -> (2, H, W) float32 [tone, redness] on the device."""
        H, W = self.H, self.W
        dev = self.device
        lm = np.asarray(landmarks, np.float32)[:, :2]
        fw = ref.face_width(lm)
        feather = max(ref.FEATHER, float(feather))
        x0, y0, x1, y1 = ref.face_box(lm, (H, W), feather)
        if fw < 4 or x1 - x0 < 4 or y1 - y0 < 4:
            out = torch.zeros((2, H, W), dtype=torch.float32, device=dev)
            return out if prev is None else _floor(prev * 0.5)
        h, w = y1 - y0, x1 - x0
        P = lm - (x0, y0)
        polys = np.zeros((2, h, w), np.float32)  # the oval and the feature hulls, rasterised on the host, one upload
        polys[0] = ref._poly((h, w), P[ref.OVAL])
        for idx in ref.FEATURES.values():
            np.maximum(polys[1], ref._poly((h, w), ref._hull(P[idx])), out=polys[1])
        polys_t = to_device(polys, dev, hwc=False)
        oval = grow(polys_t[0], ref.OVAL_GROW * fw)
        cut = grow(polys_t[1], ref.FEATURE_GROW * fw)
        if seg is not None:
            sy, sx = seg.shape[0] / H, seg.shape[1] / W
            a0, a1 = int(np.floor(y0 * sy)), max(int(np.floor(y0 * sy)) + 1, int(np.ceil(y1 * sy)))
            b0, b1 = int(np.floor(x0 * sx)), max(int(np.floor(x0 * sx)) + 1, int(np.ceil(x1 * sx)))
            crop = to_device(np.asarray(seg[a0:a1, b0:b1], np.float32), dev)
            s = resize(crop, (h, w), antialias=True)
            skin = ((s[0] - 0.35) / 0.4).clamp(0, 1) * (1 - (s[1] - 0.25) / 0.35).clamp(0, 1)
        else:
            skin = torch.ones((h, w), dtype=torch.float32, device=dev)
        L = luma(frame[:, y0:y1, x0:x1], self.full)
        hp = L - gaussian(L, max(ref.SPLIT_MIN, ref.TEXTURE_SPLIT * fw))
        en = torch.sqrt(blur((hp * hp)[None], max(1.0, ref.GUARD_WINDOW * fw))[0])
        cand = (oval > 0) & (cut == 0)
        # max(GUARD_FLOOR, GUARD_RATIO * median) over the candidates, GUARD_FLOOR without any: on the device (no sync)
        med = _masked_median(en, cand)
        lo = torch.nan_to_num(ref.GUARD_RATIO * med, nan=ref.GUARD_FLOOR).clamp_min(ref.GUARD_FLOOR).to(torch.float32)
        tex = (1 - (en - lo) / lo).clamp(0, 1)
        base = oval * (1 - cut) * skin
        tone = base * tex
        if protect_beard:
            tone = tone * (1 - _beard((h, w), P, dev))
        sigma = max(1.0, feather * fw)
        m = blur(torch.stack([tone, base * tex]), sigma)
        m = m * grow(oval, 4 * feather * fw)[None]
        m = _floor(m).clamp_(0, 1)
        if prev is None or tuple(prev.shape) != (2, H, W):
            out = torch.zeros((2, H, W), dtype=torch.float32, device=dev)
            out[:, y0:y1, x0:x1] = m
            return out
        out = prev * 0.5
        region = out[:, y0:y1, x0:x1]
        region += 0.5 * m
        torch.minimum(region, blur((1 - cut)[None], sigma), out=region)
        return _floor(out)

    # ----------------------------------------------------------------------------------------- the retouch
    def _deltas(self, I: torch.Tensor, mr: torch.Tensor, fw: float, redness: float) -> torch.Tensor:
        st = max(ref.SPLIT_MIN, ref.TEXTURE_SPLIT * fw)
        r = max(2, int(ref.GUIDED_R * fw))
        low = gaussian(I, st)
        lo2 = _guided(low, r, ref.GUIDED_EPS)
        d_tone = gaussian(lo2 - low, st)
        lab = _lab(lo2)
        a = lab[1]
        wgt = mr[0] + 1e-4
        sig = ref.RED_SIGMA * fw
        den = blur(wgt[None], sig)[0]
        amean = blur((a * wgt)[None], sig)[0] / den
        lmean = blur((lab[0] * wgt)[None], sig)[0] / den
        exc = (a - amean - 0.5).clamp_min(0)
        red = (exc > 0) & (mr[0] > 0)
        lab2 = torch.stack(
            [lab[0] + 0.5 * (lmean - lab[0] - 1.5).clamp_min(0) * (exc / 4).clamp(0, 1), a - exc * float(redness), lab[2]]
        )
        d_red = torch.where(red[None], _rgb(lab2) - _rgb(lab), torch.zeros((), device=I.device))
        return torch.cat([d_tone, d_red]).to(torch.float32)

    def prepare(
        self, frame: torch.Tensor, mask: torch.Tensor, face_w: float, strength: float, redness: float,
        work_face: int | None = ref.RETOUCH_WORK_FACE, stats: Download | None = None,
    ) -> Prepared:  # fmt: skip
        """`rushes.picture.skin.retouch_layer_prepare`: the expensive spatial correction of one frame. ``stats``:
        `box_stats` of ``mask`` asked earlier (else it is computed here, waiting for the device)."""
        anything, r0, r1, c0, c1 = (int(v) for v in (stats or self.box_stats(mask)).get())
        if strength == 0 or not anything:
            return Prepared(None, None, None, None, (0, 0, 0, 0))
        fw = max(float(face_w), 1.0)
        st = max(ref.SPLIT_MIN, ref.TEXTURE_SPLIT * fw)
        r = max(2, int(ref.GUIDED_R * fw))
        pad = 2 * r + int(np.ceil(4 * st)) + 2
        H, W = self.H, self.W
        y0, y1 = max(0, r0 - pad), min(H, r1 + 1 + pad)
        x0, x1 = max(0, c0 - pad), min(W, c1 + 1 + pad)
        roi = frame[:, y0:y1, x0:x1].to(torch.float32)
        mt, mr = mask[0:1, y0:y1, x0:x1], mask[1:2, y0:y1, x0:x1]
        I = roi / self.full
        if work_face is not None and fw > work_face:
            scale = float(work_face) / fw
            shape = (max(2, round(I.shape[1] * scale)), max(2, round(I.shape[2] * scale)))
            d = resize(self._deltas(resize(I, shape), resize(mr, shape), fw * scale, redness), tuple(I.shape[1:]))
        else:
            d = self._deltas(I, mr, fw, redness)
        return Prepared(roi, mt, mr, d, (x0, y0, x1, y1))

    def upscale(self, prepared: Prepared, small: tuple[int, int], frame: torch.Tensor, mask: torch.Tensor) -> Prepared:
        """`rushes.picture.skin.retouch_layer_upscale`: a retouch prepared on a ``small`` (h, w) work copy, moved onto
        this engine's full-resolution ``frame`` under its full-resolution ``mask``."""
        if prepared.deltas is None:
            return Prepared(None, None, None, None, (0, 0, 0, 0))
        H, W = self.H, self.W
        h, w = small
        sx, sy = W / w, H / h
        x0, y0, x1, y1 = prepared.box
        X0, Y0 = int(np.floor(x0 * sx)), int(np.floor(y0 * sy))
        X1, Y1 = min(W, int(np.ceil(x1 * sx))), min(H, int(np.ceil(y1 * sy)))
        deltas = resize(prepared.deltas, (Y1 - Y0, X1 - X0))
        roi = frame[:, Y0:Y1, X0:X1].to(torch.float32)
        return Prepared(roi, mask[0:1, Y0:Y1, X0:X1], mask[1:2, Y0:Y1, X0:X1], deltas, (X0, Y0, X1, Y1))

    def moved(self, state, pts: np.ndarray, pts_prev: np.ndarray | None):  # noqa: ANN001, ANN201
        """`rushes.stages.skin._moved`: the carried change layer moved into this frame by the face's motion."""
        if state is None or pts_prev is None:
            return None
        d, box = state
        return warp_prev(d, box, pts_prev, box, pts), box

    def resolve(self, prepared: Prepared, prev=None, carry: float = 0.0):  # noqa: ANN001, ANN201
        """`rushes.picture.skin.retouch_layer_resolve`: the ordered temporal carry; returns (prepared, state)."""
        d = prepared.deltas
        if d is None:
            return prepared, None
        x0, y0, x1, y1 = prepared.box
        if prev is not None and carry > 0:
            pd, (px0, py0, px1, py1) = prev
            ix0, iy0, ix1, iy1 = max(x0, px0), max(y0, py0), min(x1, px1), min(y1, py1)
            if ix1 > ix0 and iy1 > iy0:
                here = d.clone()
                here[:, iy0 - y0 : iy1 - y0, ix0 - x0 : ix1 - x0] = pd[:, iy0 - py0 : iy1 - py0, ix0 - px0 : ix1 - px0]
                d = float(np.float32(carry)) * here + float(np.float32(1 - carry)) * d
        resolved = Prepared(prepared.roi, prepared.mt, prepared.mr, d, prepared.box)
        return resolved, (d, prepared.box)

    def render(self, prepared: Prepared, strength: float) -> tuple[torch.Tensor | None, torch.Tensor | None]:
        """`rushes.picture.skin.retouch_layer_render` over the box only: (retouched roi, change layer), or Nones."""
        if prepared.roi is None or prepared.deltas is None:
            return None, None
        x0, y0, x1, y1 = prepared.box
        d = prepared.deltas
        layer = float(np.float32(self.full * strength)) * (prepared.mt * d[:3] + prepared.mr * d[3:])
        out = torch.floor(prepared.roi + layer + self.dither[y0:y1, x0:x1]).clamp_(0, self.full)
        return out, layer

    # ----------------------------------------------------------------------------------------- the splice
    def splice(self, yuv: list[torch.Tensor], layer: torch.Tensor, box, mask: torch.Tensor, kr: float, kb: float,
               sY: float, sC: float, one: int, sx: int, sy: int):  # noqa: ANN001, ANN201  # fmt: skip
        """`rushes.stages.skin.splice` on the device: (planes as tensors, keep record with the keep maps as device
        tensors). Nothing waits for the device here."""
        x0, y0, x1, y1 = box
        d = layer / float(np.float32(self.full))
        dy = kr * d[0] + (1 - kr - kb) * d[1] + kb * d[2]
        dcb, dcr = (d[2] - dy) / (2 * (1 - kb)), (d[0] - dy) / (2 * (1 - kr))
        on = (mask[:, y0:y1, x0:x1].amax(0) > 0).to(torch.float32)
        reach = F.max_pool2d(on[None, None], 3, stride=1, padding=1)[0, 0] > 0
        Y = yuv[0].clone()
        reg = Y[y0:y1, x0:x1]
        new = torch.floor(reg.to(torch.float32) + sY * dy + self.dither[y0:y1, x0:x1]).clamp_(0, one).to(Y.dtype)
        Y[y0:y1, x0:x1] = torch.where(reach, new, reg)
        cx0, cy0, cx1, cy1 = x0 // sx, y0 // sy, -(-x1 // sx), -(-y1 // sy)
        ph, pw = yuv[1].shape
        cx1, cy1 = min(cx1, pw), min(cy1, ph)
        gh, gw = (cy1 - cy0) * sy, (cx1 - cx0) * sx
        oy, ox = y0 - cy0 * sy, x0 - cx0 * sx

        def cells(a: torch.Tensor, how: str) -> torch.Tensor:
            g = torch.zeros((gh, gw), dtype=torch.float32, device=a.device)
            hh, ww = min(a.shape[0], gh - oy), min(a.shape[1], gw - ox)
            g[oy : oy + hh, ox : ox + ww] = a[:hh, :ww]
            g = g.reshape(cy1 - cy0, sy, cx1 - cx0, sx)
            return g.amax((1, 3)) if how == "any" else g.sum((1, 3))

        valid = torch.ones((y1 - y0, x1 - x0), dtype=torch.float32, device=layer.device)
        count = cells(valid, "sum").clamp_min(1)
        creach = cells(reach.to(torch.float32), "any") > 0
        out = [Y]
        cd = self.dither[cy0:cy1, cx0:cx1]
        for plane, dc in ((yuv[1], dcb), (yuv[2], dcr)):
            c = plane.clone()
            reg = c[cy0:cy1, cx0:cx1]
            mean = cells(dc * valid, "sum") / count
            new = torch.floor(reg.to(torch.float32) + sC * mean + cd).clamp_(0, one).to(c.dtype)
            c[cy0:cy1, cx0:cx1] = torch.where(creach, new, reg)
            out.append(c)
        return out, (box, ~reach, (cx0, cy0, cx1, cy1), ~creach)

    # ----------------------------------------------------------------------------------------- the outside check
    def digest(self, planes: list[torch.Tensor]) -> torch.Tensor:
        """Per-row fingerprints of YUV planes, (2, rows of all planes) int64: each row's samples dotted with two
        fixed random weight vectors (1 .. 2^20), in exact integer arithmetic (a 16-bit sample times a weight, summed
        over a row, stays far below 2^63). Two frames' fingerprints differ whenever one sample of a row differs;
        several differences in a row cancel in both only with odds of about 2^-40."""
        rows = []
        for p in planes:
            w = _digest_weights(int(p.shape[1]), p.device)
            x = p.to(torch.int64)
            rows.append(torch.stack([(x * w[k]).sum(1) for k in range(2)]))
        return torch.cat(rows, 1)


@functools.lru_cache(maxsize=16)
def _digest_weights(width: int, device: torch.device) -> torch.Tensor:
    # fixed seeds: a frame's fingerprints are the same in every run and for every plane width
    w = np.stack([np.random.default_rng(61 + k).integers(1, 2**20, width) for k in range(2)])
    return torch.as_tensor(w, dtype=torch.int64, device=device)


def to_device(a: np.ndarray, device: torch.device, *, hwc: bool = True) -> torch.Tensor:
    """`SkinTorch.upload` for any array: (H, W, C) -> (C, H, W) (``hwc``; else kept as it is), (H, W) kept;
    uint16 -> int32."""
    a = np.ascontiguousarray(a)
    u16 = a.dtype == np.uint16
    if u16:
        a = a.view(np.int16)  # torch moves int16, then widens on the device and drops the sign extension
    if device.type == "cuda":
        host = torch.empty(a.shape, dtype=_TORCH[a.dtype], pin_memory=True)  # cached by torch's pinned allocator
        host.numpy()[...] = a
        t = host.to(device, non_blocking=True)
    else:
        t = torch.from_numpy(a if a.flags.writeable else a.copy()).to(device)  # decoded frames are read-only
    if u16:
        t = t.to(torch.int32) & 0xFFFF
    return t.permute(2, 0, 1) if t.ndim == 3 and hwc else t


_TORCH = {
    np.dtype(k): v
    for k, v in (
        (np.uint8, torch.uint8),
        (np.int16, torch.int16),
        (np.int32, torch.int32),
        (np.int64, torch.int64),
        (np.float32, torch.float32),
        (np.bool_, torch.bool),
    )
}


class Download:
    """Device tensors queued to host memory without waiting: `get` waits for this copy alone (a CUDA event) and
    returns NumPy arrays (one, or a list for a list). On other devices the copy is made at once."""

    def __init__(self, t: torch.Tensor | list[torch.Tensor]):
        self.many = isinstance(t, list)
        ts = t if self.many else [t]
        self.event = None
        if ts and ts[0].device.type == "cuda":
            self.host = []
            for x in ts:
                h = torch.empty(x.shape, dtype=x.dtype, pin_memory=True)
                h.copy_(x, non_blocking=True)
                self.host.append(h)
            self.event = torch.cuda.Event()
            self.event.record()
        else:
            self.host = [x.cpu() for x in ts]

    def get(self):  # noqa: ANN201 - np.ndarray, or a list of them
        if self.event is not None:
            self.event.synchronize()
            self.event = None
        out = [h.numpy() for h in self.host]
        return out if self.many else out[0]


def pack_bits(m: torch.Tensor) -> torch.Tensor:
    """An (h, w) bool map as (h, ceil(w / 8)) uint8 on the device (NumPy's ``packbits(bitorder="little")``)."""
    h, w = m.shape
    x = F.pad(m.to(torch.uint8), (0, -w % 8)).reshape(h, -1, 8).to(torch.int32)
    return (x << torch.arange(8, device=m.device, dtype=torch.int32)).sum(-1).to(torch.uint8)


@functools.lru_cache(maxsize=4)
def _dither_pattern(h: int, w: int) -> np.ndarray:
    """`rushes.picture.skin.dither_round`'s thresholds for a whole (h, w) frame (its float64 formula, float32)."""
    yy = np.arange(0, h, dtype=np.float64)[:, None]
    xx = np.arange(0, w, dtype=np.float64)[None, :]
    return np.modf(52.9829189 * np.modf(0.06711056 * xx + 0.00583715 * yy)[0])[0].astype(np.float32)


# ------------------------------------------------------------------------------------------------- the gate meter
def _meter_base():  # noqa: ANN202 - the stage's meter, imported late (the stage imports this module lazily)
    from ..stages.skin import _Meter  # noqa: PLC0415

    return _Meter


class Meter(_meter_base()):
    """`rushes.stages.skin._Meter` on the device: the same running sums and `result`. The sums stay on the device
    (float64 where it has it), so a frame adds to them without waiting for it; only the first frames with skin, which
    feed the quality samples, read their skin count on the host (the reference skips frames without skin there)."""

    def __init__(self, full: float):
        super().__init__(full)
        self.sums: dict[str, torch.Tensor] | None = None

    def _sums(self, device: torch.device) -> dict[str, torch.Tensor]:
        if self.sums is None:
            keys = ("n_skin", "change", "var_in", "var_out", "shim", "shim_static", "n_shim")
            self.sums = {k: torch.zeros((), dtype=_wide(device), device=device) for k in keys}
        return self.sums

    def add(self, src: torch.Tensor, out: torch.Tensor | None, mask: torch.Tensor | None, layer: torch.Tensor | None,
            box, pts=None) -> None:  # noqa: ANN001  # fmt: skip
        """``src`` is the whole frame (3, H, W); ``out`` and ``layer`` cover ``box`` only."""
        if layer is None or out is None or mask is None:
            self._boundary(0.0)
            self.prev = None
            return
        x0, y0, x1, y1 = box
        m = mask[:, y0:y1, x0:x1]
        skin = m.amax(0) >= 0.5
        if self.quality_samples < 12 and not int(skin.sum()):
            self._boundary(0.0)
            self.prev = None
            return
        full = self.full
        acc = self._sums(src.device)
        wide = acc["change"].dtype
        skinf = skin.to(wide)
        ns = skinf.sum()
        has = (ns > 0).to(wide)  # a frame without skin adds nothing and ends the shimmer chain (as the reference)
        a = src[:, y0:y1, x0:x1].to(torch.float32)
        b = out
        acc["n_skin"] += ns
        change = ((b - a).abs().sum(0).to(wide) * skinf).sum() / (3 * full)
        acc["change"] += change
        self._boundary(change / ns.clamp_min(1))
        ya, yb = luma(a, full), luma(b, full)
        for key, lap in (("var_in", laplace(ya)), ("var_out", laplace(yb))):
            x = lap.to(wide)
            mean = (x * skinf).sum() / ns.clamp_min(1)
            acc[key] += ((x - mean).square() * skinf).sum()  # var * ns, two-pass like NumPy's var
        if self.quality_samples < 12:
            fw = ref.face_width(pts) if pts is not None else max(x1 - x0, 1)
            self.softness = min(self.softness, _edge_width(m) / max(fw, 1.0))
            sigma = max(1.5, 0.0045 * fw)
            ha = ya - gaussian(ya, sigma)
            hb = yb - gaussian(yb, sigma)
            self.hf_in += float(ha[skin].square().sum())
            self.hf_out += float(hb[skin].square().sum())
            patch_sigma = float(np.clip(1.5 * fw / 480.0, 1.0, 2.0))
            diff = (yb - ya) / 255.0
            skinf32 = skin.to(torch.float32)
            support = gaussian(skinf32, patch_sigma, "constant")
            smooth = gaussian(diff * skinf32, patch_sigma, "constant") / support.clamp_min(1e-4)
            dy, dx = _gradient(smooth)
            measured = skin & (support >= 0.5)
            sgy, sgx = _gradient(gaussian(ya, patch_sigma) / 255.0)
            source_gradient = torch.hypot(sgy, sgx)
            peak = F.max_pool2d(_pad(source_gradient[None, None], 2, 2, "reflect"), 5, stride=1)[0, 0]
            flat = measured & (peak < 0.01)
            gradients = torch.hypot(dx, dy)[flat]
            if gradients.numel():
                self.patch_gradient = max(self.patch_gradient, _quantile(gradients, 0.99))
            self.quality_samples += 1
        if self.prev is not None:
            pl, pbox, ppts, phas = self.prev
            px0, py0, px1, py1 = pbox
            ix0, iy0, ix1, iy1 = max(x0, px0), max(y0, py0), min(x1, px1), min(y1, py1)
            here = torch.zeros_like(layer)
            if ix1 > ix0 and iy1 > iy0:
                here[:, iy0 - y0 : iy1 - y0, ix0 - x0 : ix1 - x0] = pl[:, iy0 - py0 : iy1 - py0, ix0 - px0 : ix1 - px0]
            moved = warp_prev(pl, pbox, ppts, box, pts) if pts is not None and ppts is not None else here
            acc["shim_static"] += phas * ((layer - here).abs().sum(0).to(wide) * skinf).sum() / (3 * full)
            acc["shim"] += phas * ((layer - moved).abs().sum(0).to(wide) * skinf).sum() / (3 * full)
            acc["n_shim"] += phas * ns
        self.prev = (layer, box, None if pts is None else np.asarray(pts, np.float32), has)

    def result(self) -> dict:
        if self.sums is not None:  # one read of the device sums, at the end of the piece
            vals = torch.stack(list(self.sums.values())).cpu().tolist()
            got = dict(zip(self.sums, vals))
            self.n_skin, self.n_shim = round(got.pop("n_skin")), round(got.pop("n_shim"))
            for k, v in got.items():
                setattr(self, k, v)
        return super().result()


def _edge_width(mask: torch.Tensor) -> float:
    """`rushes.picture.skin.mask_edge_width` of a (C, h, w) or (h, w) mask."""
    if mask.ndim == 3:
        widths = [_edge_width(mask[c]) for c in range(mask.shape[0]) if float(mask[c].max()) >= 0.1]
        return min(widths, default=0.0)
    transition = (mask >= 0.1) & (mask <= 0.9)
    if not bool(transition.any()):
        return 0.0
    gy, gx = _gradient(mask)
    steepest = float(torch.hypot(gx, gy)[transition].max())
    return 0.8 / steepest if steepest > 0 else 0.0
