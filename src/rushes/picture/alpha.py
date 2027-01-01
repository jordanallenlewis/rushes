"""Temporal alpha filter, guided upsample and feather (numpy + scipy; OpenCV, when installed, speeds up `MattePost`).

Every matte engine's raw alpha goes through ``temporal_filter`` so static shots do not boil and moving
subjects do not lag; ``guided_upsample`` lifts a low-resolution matte onto the full-resolution luma without
letting the edge leave the 3x3 uncertainty band of the low-resolution matte.

Arrays: alpha float32 in [0, 1] shaped HxW; luma float32 in [0, 1] shaped HxW.

Invariants:
- Temporal filtering preserves frame shape and returns float32 alpha in [0, 1]. Test: tests/test_alpha.py::test_output_in_unit_interval
- Clamp guided upsampling to the interpolated local minimum and maximum. Test: tests/test_alpha.py::test_guided_upsample_respects_clamp
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

import numpy as np
from scipy import ndimage as ndi

from .. import native

try:  # the matte extra brings it (mediapipe); its filters release the GIL and are SIMD, scipy's fallback is exact too
    import cv2 as _cv2
except ImportError:  # pragma: no cover - depends on the environment
    _cv2 = None

__all__ = ["TEMPORAL_VERSION", "feather", "guided_upsample", "temporal_filter"]

TEMPORAL_VERSION = 5  # 4: bounded hold at unchanged source pixels; 5: a large alpha step is taken whole
_MOTION_BLUR = 9  # box size for the local frame-difference estimate
_HOLD_DELTA = 0.05
_STEP_MOTION = 0.5 / 255  # blurred luma change above which a large alpha step counts as real
_STEP_FROM, _STEP_FULL = 0.2, 0.5  # alpha changes from here on are smoothed less, and from there on not at all
_W_MIN = 0.5  # minimum new-frame weight outside the hold
_W_GAIN = 8.0  # weight gained per unit of blurred luma difference


def _axis_weights(n_in: int, n_out: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Corner-aligned linear interpolation taps (same grid as ``scipy.ndimage.zoom`` order 1)."""
    if n_in == 1:
        return np.zeros(n_out, np.intp), np.zeros(n_out, np.intp), np.zeros(n_out, np.float32)
    pos = np.arange(n_out, dtype=np.float64) * ((n_in - 1) / max(n_out - 1, 1))
    i0 = np.minimum(np.floor(pos).astype(np.intp), n_in - 2)
    return i0, i0 + 1, (pos - i0).astype(np.float32)


def _resize(x: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Separable bilinear resize to ``shape`` (corner-aligned, deterministic)."""
    if x.shape == shape:
        return x
    r0, r1, rw = _axis_weights(x.shape[0], shape[0])
    c0, c1, cw = _axis_weights(x.shape[1], shape[1])
    x = np.asarray(x, dtype=np.float32)
    cols = np.take(x, c0, axis=1)  # columns first: the wide pass runs on the short image
    d = np.take(x, c1, axis=1)
    d -= cols
    d *= cw[None, :]
    cols += d  # (h, W)
    out = np.take(cols, r0, axis=0)
    d = np.take(cols, r1, axis=0)
    d -= out
    d *= rw[:, None]
    out += d
    return out


def _block_mean(x: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """Downsample ``x`` to ``shape``: exact block mean for integer ratios, bilinear otherwise."""
    fh, fw = x.shape[0] // shape[0], x.shape[1] // shape[1]
    if fh >= 1 and fw >= 1 and x.shape == (shape[0] * fh, shape[1] * fw):
        acc = np.zeros(shape, np.float32)
        for i in range(fh):
            for j in range(fw):
                acc += x[i::fh, j::fw]
        acc /= np.float32(fh * fw)
        return acc
    return _resize(x, shape)


def _luma(guide: np.ndarray) -> np.ndarray:
    g = np.asarray(guide, dtype=np.float32)
    if g.ndim == 3:
        g = g[..., :3] @ np.array([0.299, 0.587, 0.114], dtype=np.float32) if g.shape[2] >= 3 else g[..., 0]
    return g.astype(np.float32, copy=False)


def guided_upsample(alpha_lo: np.ndarray, guide_hi: np.ndarray, r: int, eps: float) -> np.ndarray:
    """Fast guided filter (He and Sun): fit alpha = A*luma + b at low resolution, apply it at full resolution.

    The result is clamped between the 3x3-eroded and 3x3-dilated low-resolution matte (upsampled), so the edge
    can only move inside the matte's own uncertainty; dark hair on a dark background has no contrast to follow
    and an unbounded guided filter would smear it.
    """
    a = np.clip(np.asarray(alpha_lo, dtype=np.float32), 0.0, 1.0)
    g_hi = _luma(guide_hi)
    hi_shape = g_hi.shape
    coef, off, mn, mx = guided_lo(a, _block_mean(g_hi, a.shape), r, eps)
    q = _resize(coef, hi_shape) * g_hi + _resize(off, hi_shape)
    lo = _resize(mn, hi_shape)
    hi = _resize(mx, hi_shape)
    return np.clip(q, lo, hi).astype(np.float32)


def guided_lo(a: np.ndarray, g_lo: np.ndarray, r: int, eps: float) -> tuple[np.ndarray, ...]:
    """The low-resolution half of `guided_upsample`: ``(coef, off, min3, max3)`` for a clipped alpha ``a`` and the
    luma ``g_lo`` at its size; the full-resolution half is ``clip(R(coef) * luma + R(off), R(min3), R(max3))``."""
    size = 2 * int(r) + 1

    def box(x: np.ndarray) -> np.ndarray:
        if _cv2 is None or x.shape[1] % 128:
            return ndi.uniform_filter(x, size=size, mode="nearest")
        # A power-of-two row stride thrashes the cache on the vertical pass.
        # Keep scipy's double accumulator and float32 rounding between axes.
        padded = np.empty((x.shape[0], x.shape[1] + 16), x.dtype)[:, : x.shape[1]]
        padded[:] = x
        return ndi.uniform_filter(padded, size=size, mode="nearest", output=padded)

    a = np.asarray(a, dtype=np.float32)
    mi, mp = box(g_lo), box(a)
    cov = box(g_lo * a) - mi * mp
    var = box(g_lo * g_lo) - mi * mi
    coef = cov / (var + np.float32(eps))
    off = mp - coef * mi
    coef, off = box(coef), box(off)
    if _cv2 is not None:
        return coef, off, _cv2.erode(a, None), _cv2.dilate(a, None)
    return coef, off, ndi.minimum_filter(a, size=3, mode="nearest"), ndi.maximum_filter(a, size=3, mode="nearest")


def _guided_maps(a: np.ndarray, g_lo: np.ndarray, r: int, eps: float) -> np.ndarray:
    """`guided_lo`'s four maps in one array ``(h, w, 4)``."""
    return native.pick(
        "guided",
        lambda: native.guided(a, g_lo, r, eps),
        lambda: np.stack(guided_lo(a, g_lo, r, eps), axis=-1),
    )


def _temporal_weight(diff: np.ndarray, motion: np.ndarray, delta: np.ndarray, strength: float) -> np.ndarray:
    """Hold small model fluctuations at unchanged pixels without trapping earlier alpha errors."""
    w = np.clip(_W_MIN + _W_GAIN * motion, _W_MIN, 1.0)
    w = 1.0 - strength * (1.0 - w)
    if strength > 0:
        # A large step where the picture moved is the subject arriving or leaving, not model boil. Averaging it left the
        # wall seen a frame ago inside a passing hand of about the wall's brightness: a see-through patch in solid skin
        # (#301). Where nothing moved, a one-frame model dip stays damped.
        step = np.clip((np.abs(delta) - _STEP_FROM) / (_STEP_FULL - _STEP_FROM), 0.0, 1.0)
        w = np.where(motion > _STEP_MOTION, np.maximum(w, step), w).astype(np.float32, copy=False)
        still = diff <= np.finfo(np.float32).eps  # Allow rounding between tiled and matrix RGB conversion.
        w[still & (np.abs(delta) < _HOLD_DELTA)] = 0
    return w


def temporal_filter(alphas: Iterable[np.ndarray], lumas: Iterable[np.ndarray], strength: float) -> Iterator[np.ndarray]:
    """Motion-adaptive EMA over a matte sequence (frames in order).

    Weight of the new frame is ``w = clip(0.5 + 8 d, 0.5, 1)`` with ``d`` the 9x9-mean luma
    difference to the previous frame, then scaled by ``strength``: ``w' = 1 - strength * (1 - w)``. Still
    pixels hold their alpha for changes below 0.05, and a change of 0.5 or more where the picture moved is taken whole (a real arrival). ``strength`` 0 passes the input through.
    """
    s = float(np.clip(strength, 0.0, 1.0))
    prev_a: np.ndarray | None = None
    prev_l: np.ndarray | None = None
    for a, l in zip(alphas, lumas):
        a = np.clip(np.asarray(a, dtype=np.float32), 0.0, 1.0)
        l = np.asarray(l, dtype=np.float32)
        if prev_a is None or prev_l is None:
            out = a
        else:
            diff = np.abs(l - prev_l)
            d = ndi.uniform_filter(diff, size=_MOTION_BLUR, mode="nearest")
            delta = a - prev_a
            w = _temporal_weight(diff, d, delta, s)
            out = np.clip(prev_a + w * delta, 0.0, 1.0).astype(np.float32)
        prev_a, prev_l = out, l
        yield out


def feather(alpha: np.ndarray, px: float) -> np.ndarray:
    """Gaussian feather with sigma ``px`` pixels (0 or less leaves the matte untouched)."""
    a = np.clip(np.asarray(alpha, dtype=np.float32), 0.0, 1.0)
    if px <= 0:
        return a
    return np.clip(ndi.gaussian_filter(a, sigma=float(px), mode="nearest"), 0.0, 1.0).astype(np.float32)


# ------------------------------------------------------------------------------------------------- tiled, streaming
TILE = 64  # px per side of a `MattePost` tile (measured at 4K: 64 beats 128 and 256 with 4-8 threads)


_LUMA = (np.float32(0.299), np.float32(0.587), np.float32(0.114))


def _luma_rgb(rgb: np.ndarray) -> np.ndarray:
    """Luma 0..1 (float32) of uint8 RGB ``(..., 3)``, element by element (so a tile's luma is bit-identical to the
    whole frame's): ``(0.299 R + 0.587 G + 0.114 B) / 255``."""
    return native.pick("luma_rgb", lambda: native.luma_rgb(rgb), lambda: _luma_rgb_python(rgb))


def _luma_rgb_python(rgb: np.ndarray) -> np.ndarray:
    r, g, b = _LUMA
    y = rgb[..., 0].astype(np.float32)
    y *= r
    t = rgb[..., 1].astype(np.float32)
    t *= g
    y += t
    t = rgb[..., 2].astype(np.float32)
    t *= b
    y += t
    y /= np.float32(255)
    return y


def _box_tiles(x: np.ndarray, size: int) -> np.ndarray:
    """``size`` x ``size`` box mean of each tile of a stack ``(n, h, w)``; exact in each tile's centre (a ``size // 2``
    border is halo: OpenCV runs the stack as one tall image, so a tile's halo rows see the next tile)."""
    if _cv2 is not None:
        n, h, w = x.shape
        flat = np.ascontiguousarray(x, np.float32).reshape(n * h, w)
        return _cv2.blur(flat, (size, size), borderType=_cv2.BORDER_REPLICATE).reshape(n, h, w)
    return ndi.uniform_filter(x, size=(1, size, size), mode="nearest")


def _gauss_tiles(x: np.ndarray, px: float, rad: int) -> np.ndarray:
    """`gaussian_filter` (sigma ``px``, radius ``rad``) of each tile of a stack ``(n, h, w)``; exact in each tile's
    centre (a ``rad`` border is halo), like `_box_tiles`."""
    if _cv2 is not None:
        n, h, w = x.shape
        flat = np.ascontiguousarray(x, np.float32).reshape(n * h, w)
        k = 2 * rad + 1
        return _cv2.GaussianBlur(flat, (k, k), px, sigmaY=px, borderType=_cv2.BORDER_REPLICATE).reshape(n, h, w)
    return ndi.gaussian_filter(x, sigma=(0.0, px, px), mode="nearest")


def _temporal_tiles(now: np.ndarray, before: np.ndarray, alpha: np.ndarray, last: np.ndarray, strength: float) -> np.ndarray:
    """`temporal_filter`'s step for a stack of tiles ``(n, h, w)``: the new alpha from this frame's and the last result.
    ``now`` and ``before`` are the tiles' luma with a halo of ``_MOTION_BLUR // 2`` on every side."""
    return native.pick(
        "temporal",
        lambda: native.temporal(now, before, alpha, last, strength),
        lambda: _temporal_tiles_python(now, before, alpha, last, strength),
    )


def _temporal_tiles_python(
    now: np.ndarray, before: np.ndarray, alpha: np.ndarray, last: np.ndarray, strength: float
) -> np.ndarray:
    h = _MOTION_BLUR // 2
    diff = np.abs(now - before)
    motion = _box_tiles(diff, _MOTION_BLUR)[:, h:-h, h:-h]
    delta = alpha - last
    w = _temporal_weight(diff[:, h:-h, h:-h], motion, delta, strength)
    return np.clip(last + w * delta, 0.0, 1.0).astype(np.float32, copy=False)


def _gauss_weights(px: float, rad: int) -> np.ndarray:
    """The weights of `gaussian_filter` (sigma ``px``, radius ``rad``); a single 1 without a radius."""
    w = np.exp(-0.5 * (np.arange(-rad, rad + 1) / px) ** 2) if rad else np.ones(1)
    return (w / w.sum()).astype(np.float32)


def _soft_tiles(x: np.ndarray, px: float, rad: int, side: int) -> np.ndarray:
    """`feather` and `_quant` of a stack of tiles that carry ``rad`` more pixels on every side."""
    return native.pick(
        "soften",
        lambda: native.soften(x, _gauss_weights(px, rad), side),
        lambda: _soft_tiles_python(x, px, rad, side),
    )


def _soft_tiles_python(x: np.ndarray, px: float, rad: int, side: int) -> np.ndarray:
    if px > 0:
        g = _gauss_tiles(x, px, rad)
        x = np.clip(g[:, rad : rad + side, rad : rad + side], 0.0, 1.0).astype(np.float32, copy=False)
    return _quant(x)


def _quant(a: np.ndarray) -> np.ndarray:
    """`rushes.engines.matte.write_alpha`'s quantisation of a 0..1 float map to uint16."""
    return np.rint(np.clip(a, 0.0, 1.0) * 65535.0).astype("<u2")


def _window_reduce(op, x: np.ndarray, rwin: np.ndarray, cwin: np.ndarray, pad: float) -> np.ndarray:  # noqa: ANN001
    """``op`` (np.minimum / np.maximum) over ``x[ra:rb+1, ca:cb+1]`` for every pair of row and column windows (inclusive,
    possibly overlapping): reduceat over interleaved start / end indices, keeping the even results."""
    xp = np.pad(np.asarray(x, np.float32), ((0, 1), (0, 1)), constant_values=pad)
    ri = np.stack([rwin[:, 0], rwin[:, 1] + 1], axis=1).ravel()
    ci = np.stack([cwin[:, 0], cwin[:, 1] + 1], axis=1).ravel()
    rows = op.reduceat(xp, ri, axis=0)[::2]
    return op.reduceat(rows, ci, axis=1)[:, ::2]


class MattePost:
    """`guided_upsample` -> `temporal_filter` -> `feather` -> 16-bit quantisation, one frame at a time, in tiles.

    The same result as the three functions applied to whole frames (`rushes.engines.matte.run_matte` before 0.3.0rc2),
    much faster at 4K:

    - A tile whose result is provably constant is filled, not computed. It is constant when the 3x3 min and max of the
      low-resolution matte under its bilinear taps are one value ``c``: the guided result is clamped to ``[c, c]``; if
      the previous frame's tile was ``c`` too, the temporal blend gives ``c``, and a Gaussian of a constant region is
      that constant. Most of a frame (solid subject, empty background) is such tiles.
    - The other tiles are gathered into stacks (border tiles padded by repeating the edge, which is the filters'
      ``nearest`` mode) and computed with a few large array operations per chunk of tiles, chunks in parallel on
      ``pool`` (large numpy and scipy operations release the GIL; per-tile calls would not scale).

    Exactness: the guided upsample runs the same float32 operations per element as `_resize` (column pass then row
    pass), so it is bit-identical. The temporal filter's 9x9 box blur and the feather's Gaussian run per stack of tiles
    with a full halo (OpenCV when installed, else scipy); their sums round differently from the whole frame's (a
    running sum depends on where a line starts, OpenCV adds in SIMD order), in the last float32 bits: an output sample
    moves by at most one 16-bit level (tested with and without OpenCV).

    ``luma`` may be the frame's RGB (uint8) instead: the luma is then computed only in the tiles that need it
    (`_luma_rgb`, element by element, so the same values as the whole frame's).

    ``near`` (0 = exact) also fills a tile whose values span at most ``near`` with their midpoint on the 16-bit grid:
    model noise of a few levels on a solid background or inside the subject (BiRefNet leaves 0-3 levels) otherwise
    makes nearly every tile computed. Static pixels retain the approximation until their luma changes."""

    def __init__(
        self,
        hi_shape: tuple[int, int],
        lo_shape: tuple[int, int],
        r: int,
        eps: float,
        strength: float,
        px: float,
        pool=None,  # noqa: ANN001 - a concurrent.futures executor, or None (all here)
        tile: int = TILE,
        timings: dict[str, float] | None = None,
        chunks: int = 0,
        near: float = 0.0,
        cpu: dict[str, float] | None = None,
    ):
        self.hi, self.lo = tuple(hi_shape), tuple(lo_shape)
        self.r, self.eps = int(r), float(eps)
        self.s = float(np.clip(strength, 0.0, 1.0))
        self.px = float(px)
        self.rad = int(4.0 * self.px + 0.5) if self.px > 0 else 0  # gaussian_filter's radius (truncate 4.0)
        self.halo_t = _MOTION_BLUR // 2
        self.pool = pool
        self.near = float(near)  # a tile whose values span at most this is filled with their 16-bit midpoint
        self._near_lv = float(np.rint(self.near * 65535.0)) + 1e-2 if self.near > 0 else 0.0  # on the 16-bit grid
        self.chunks = int(chunks) or (getattr(pool, "_max_workers", 1) * 2 if pool is not None else 1)
        self.tile = T = max(16, int(tile), self.rad, self.halo_t)  # a feather halo reaches the next tiles only
        H, W = self.hi
        lh, lw = self.lo
        self.interp = self.lo != self.hi  # `_resize` interpolates unless the shapes are equal
        if self.interp:
            self.r0, self.r1, self.rw = _axis_weights(lh, H)
            self.c0, self.c1, self.cw = _axis_weights(lw, W)
        self.ys = list(range(0, H, T))
        self.xs = list(range(0, W, T))
        if self.interp:  # low-resolution rows / columns each tile's taps read (inclusive)
            self.lo_rows = [(int(self.r0[y]), int(self.r1[min(y + T, H) - 1])) for y in self.ys]
            self.lo_cols = [(int(self.c0[x]), int(self.c1[min(x + T, W) - 1])) for x in self.xs]
        else:
            self.lo_rows = [(y, min(y + T, H) - 1) for y in self.ys]
            self.lo_cols = [(x, min(x + T, W) - 1) for x in self.xs]
        self._rwin = np.array(self.lo_rows, np.intp)
        self._cwin = np.array(self.lo_cols, np.intp)
        self._boxes = np.array([(a, b + 1, c, d + 1) for a, b in self.lo_rows for c, d in self.lo_cols], np.uint32)
        self.prev_l: np.ndarray | None = None
        self.prev_a: np.ndarray | None = None
        self.prev_c: dict[tuple[int, int], float] = {}
        self.t = timings if timings is not None else {}
        self.tc = cpu if cpu is not None else {}  # CPU seconds per stage (the threads that ran it)
        self.computed = 0  # tiles computed in the feather pass (the rest filled), for the profile
        self.tiles = 0

    def _add(self, k: str, dt: float, cpu: float = 0.0) -> None:
        self.t[k] = self.t.get(k, 0.0) + dt
        self.tc[k] = self.tc.get(k, 0.0) + cpu

    def _chunked(self, fn, keys: list) -> list:  # noqa: ANN001
        """``fn(chunk)`` over ``keys`` split into chunks, on the pool; results in order."""
        if not keys:
            return []
        n = max(1, min(self.chunks, len(keys)))
        step = -(-len(keys) // n)
        parts = [keys[i : i + step] for i in range(0, len(keys), step)]
        if self.pool is None or len(parts) == 1:
            return [fn(p) for p in parts]
        return list(self.pool.map(fn, parts))

    def g_lo(self, luma: np.ndarray) -> np.ndarray:
        """The luma at the low resolution, as `guided_upsample` takes it (`_block_mean`). Thread-safe."""
        src = np.asarray(luma, np.float32)
        return native.pick("guide", lambda: native.guide(src, self.lo), lambda: _block_mean(src, self.lo))

    def _flat(self, mn: np.ndarray, mx: np.ndarray, maps: np.ndarray | None = None) -> dict[tuple[int, int], float | None]:
        """Per tile, the constant ``c`` its guided result is clamped to (min3 == max3 == c over its taps), else None."""

        def python() -> np.ndarray:
            lo = _window_reduce(np.minimum, mn, self._rwin, self._cwin, np.inf)
            hi = _window_reduce(np.maximum, mx, self._rwin, self._cwin, -np.inf)
            return np.where(self._within(lo, hi), self._mid(lo, hi), np.nan).ravel()

        def compiled() -> np.ndarray | None:
            if maps is None and mn is not mx:
                return None
            return native.constants(mn if maps is None else maps, self._boxes, self._near_lv)

        values = native.pick("flat", compiled, python)
        return {divmod(k, len(self.xs)): (c if c == c else None) for k, c in enumerate(values.tolist())}

    def _within(self, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
        """Whether a span is filled: one value (exact mode), or at most ``near`` 16-bit levels, compared in levels with
        a 0.01-level tolerance (an exact span of ``near`` levels can round above ``near`` as a float32 difference)."""
        lo, hi = np.asarray(lo), np.asarray(hi)
        if self.near <= 0:
            return lo == hi
        return (hi.astype(np.float64) - lo.astype(np.float64)) * 65535.0 <= self._near_lv

    def _mid(self, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
        """The value a near-constant tile is filled with: the range's midpoint on the 16-bit grid (exactly ``lo`` when the
        range is one value, so exact mode stays bit-identical)."""
        if self.near <= 0:
            return lo
        m = np.rint((np.asarray(lo, np.float64) + np.asarray(hi, np.float64)) * (65535.0 / 2.0)) / 65535.0
        return np.where(lo == hi, lo, m.astype(np.float32))

    def _idx(self, keys: list[tuple[int, int]], halo: int) -> tuple[np.ndarray, np.ndarray]:
        """Row and column indices (n, T + 2 halo) of each tile and its halo, clamped to the frame (``nearest``)."""
        return native.pick(
            "indices", lambda: native.indices(keys, self.hi, self.tile, halo), lambda: self._idx_python(keys, halo)
        )

    def _idx_python(self, keys: list[tuple[int, int]], halo: int) -> tuple[np.ndarray, np.ndarray]:
        T, (H, W) = self.tile, self.hi
        off = np.arange(-halo, T + halo)
        ry = np.clip(np.array([self.ys[i] for i, _ in keys])[:, None] + off, 0, H - 1)
        cx = np.clip(np.array([self.xs[j] for _, j in keys])[:, None] + off, 0, W - 1)
        return ry, cx

    def _gather(self, img: np.ndarray, ry: np.ndarray, cx: np.ndarray) -> np.ndarray:
        """The tiles ``img[ry[k]][:, cx[k]]`` stacked: a slice copy per tile inside the frame (measured 8x faster at 4K
        than one vectorised take), a clamped fancy index for the border tiles."""
        n, th, tw = len(ry), ry.shape[1], cx.shape[1]
        out = np.empty((n, th, tw, *img.shape[2:]), img.dtype)
        for k in range(n):
            y0, x0 = int(ry[k, 0]), int(cx[k, 0])
            if int(ry[k, -1]) - y0 == th - 1 and int(cx[k, -1]) - x0 == tw - 1:
                out[k] = img[y0 : y0 + th, x0 : x0 + tw]
            else:
                out[k] = img[ry[k][:, None], cx[k][None, :]]
        return out

    def _lum(self, img: np.ndarray, ry: np.ndarray, cx: np.ndarray) -> np.ndarray:
        """`_gather` of the luma, from a luma frame or (computed for the tiles only) an RGB one."""
        if img.ndim == 2:
            return self._gather(img, ry, cx)
        return native.pick("tile_light", lambda: native.tiles(img, ry, cx), lambda: _luma_rgb(self._gather(img, ry, cx)))

    def _guided_tiles(
        self, maps: np.ndarray, keys: list[tuple[int, int]], iy: np.ndarray, ix: np.ndarray, light: np.ndarray
    ) -> np.ndarray:
        """The full-resolution half of `guided_upsample` for a stack of tiles, from the low-resolution maps and the luma."""
        if not self.interp:
            return native.pick(
                "apply",
                lambda: native.tiles(maps, iy, ix, light),
                lambda: self._apply(maps[iy[:, :, None], ix[:, None, :]], light),
            )
        rows, cols = (self.r0[iy], self.r1[iy], self.rw[iy]), (self.c0[ix], self.c1[ix], self.cw[ix])
        return native.pick(
            "enlarge",
            lambda: native.enlarge(maps, light, rows, cols),
            lambda: self._apply(self._enlarge_python(maps, keys, rows, cols), light),
        )

    def _enlarge_python(self, maps: np.ndarray, keys: list[tuple[int, int]], rows: native.Taps, cols: native.Taps) -> np.ndarray:
        """`_resize` of the maps for the tiles only: the column pass on the low-res rows a tile reads, then the row pass."""
        (r0, r1, rw), (c0, c1, cw) = rows, cols
        lh, lw = maps.shape[:2]
        start = self._rwin[[i for i, _ in keys], 0]
        K = int((self._rwin[[i for i, _ in keys], 1] - start).max()) + 1
        wr = np.minimum(start[:, None] + np.arange(K), lh - 1)[:, :, None]  # (n, K, 1)
        flat4 = maps.reshape(-1, 4)
        col = np.take(flat4, wr * lw + c0[:, None, :], axis=0)  # (n, K, T, 4)
        d = np.take(flat4, wr * lw + c1[:, None, :], axis=0)
        d -= col
        d *= cw[:, None, :, None]
        col += d
        n, T = col.shape[0], col.shape[2]
        lines = col.reshape(n * K, T * 4)  # whole rows: a row take (take_along_axis is 20x slower here)
        base = (np.arange(n) * K - start)[:, None]
        top = np.take(lines, (r0 + base).ravel(), axis=0).reshape(n, -1, T, 4)  # (n, T, T, 4)
        bot = np.take(lines, (r1 + base).ravel(), axis=0).reshape(n, -1, T, 4)
        bot -= top
        bot *= rw[:, :, None, None]
        top += bot
        return top

    @staticmethod
    def _apply(m: np.ndarray, light: np.ndarray) -> np.ndarray:
        """The filter's line for each pixel, kept between the least and greatest matte value around it."""
        q = m[..., 0] * light + m[..., 1]
        return np.clip(q, m[..., 2], m[..., 3]).astype(np.float32, copy=False)

    def _mask(self, keys: list[tuple[int, int]]) -> np.ndarray:
        """Per tile, the mask of its pixels inside the frame (border tiles are padded)."""
        T, (H, W) = self.tile, self.hi
        off = np.arange(T)
        ry = np.array([self.ys[i] for i, _ in keys])[:, None] + off
        cx = np.array([self.xs[j] for _, j in keys])[:, None] + off
        return (ry < H)[:, :, None] & (cx < W)[:, None, :]

    def _tile_values(self, keys: list[tuple[int, int]], ot: np.ndarray) -> list[float | None]:
        """Constant tiles after smoothing, ignoring their padding."""

        def compiled() -> np.ndarray | None:
            t, (h, w) = self.tile, self.hi
            boxes = np.array(
                [(k * t, k * t + min(t, h - self.ys[i]), 0, min(t, w - self.xs[j])) for k, (i, j) in enumerate(keys)], np.uint32
            )
            return native.constants(ot.reshape(-1, t), boxes, self._near_lv)

        def python() -> np.ndarray:
            v = np.where(self._mask(keys), ot, ot[:, :1, :1])
            lo, hi = v.min(axis=(1, 2)), v.max(axis=(1, 2))
            return np.where(self._within(lo, hi), self._mid(lo, hi), np.nan)

        return [c if c == c else None for c in native.pick("tile_values", compiled, python).tolist()]

    @staticmethod
    def _fills_python(cv: np.ndarray) -> np.ndarray:
        known = ~np.isnan(cv)
        lo_n = ndi.minimum_filter(np.where(known, cv, -1.0), size=3, mode="nearest")
        hi_n = ndi.maximum_filter(np.where(known, cv, 2.0), size=3, mode="nearest")
        return known & (lo_n == hi_n)

    def _put(self, dst: np.ndarray, keys: list[tuple[int, int]], vals: np.ndarray) -> None:
        """Write each tile's pixels inside the frame into ``dst`` (a slice per tile; the padding left out)."""
        T, (H, W) = self.tile, self.hi
        for k, (i, j) in enumerate(keys):
            y, x = self.ys[i], self.xs[j]
            h, w = min(T, H - y), min(T, W - x)
            dst[y : y + h, x : x + w] = vals[k, :h, :w]

    def prepare(self, alpha_lo: np.ndarray, g_lo: np.ndarray) -> tuple[np.ndarray, dict]:
        """The low-resolution half of a frame: the guided filter's maps and the constant tiles. Independent of other
        frames and thread-safe, so a pipeline runs it ahead on a pool; `push` takes the result."""
        a = np.clip(np.asarray(alpha_lo, dtype=np.float32), 0.0, 1.0)
        maps = _guided_maps(a, g_lo, self.r, self.eps)
        return maps, self._flat(maps[..., 2], maps[..., 3], maps)  # (lo_h, lo_w, 4): one gather per tap

    def push_guided(self, alpha: np.ndarray, rgb: np.ndarray, *, reset: bool = False) -> np.ndarray:
        """An already guided full-resolution matte still gets the same temporal history, feather and quantisation."""
        assert self.lo == self.hi == alpha.shape
        return self.push(alpha, rgb, prepared=(alpha, self._flat(alpha, alpha)), reset=reset)

    def push(
        self,
        alpha_lo: np.ndarray,
        luma: np.ndarray,
        g_lo: np.ndarray | None = None,
        prepared: tuple | None = None,
        *,
        reset: bool = False,
    ) -> np.ndarray:
        """The next frame's quantised alpha (uint16, ``hi_shape``) for a low-resolution alpha and the frame's luma
        (``prepared``: `prepare`'s result for them, else computed here). ``reset`` starts temporal state from this
        frame, used at the first kept frame after range-cache lead context."""
        import time  # noqa: PLC0415

        t0, c0 = time.perf_counter(), time.thread_time()
        if reset:
            self.prev_l, self.prev_a, self.prev_c = None, None, {}
        l = np.asarray(luma) if np.asarray(luma).ndim == 3 else np.asarray(luma, dtype=np.float32)
        if prepared is None:
            if g_lo is None:
                g_lo = self.g_lo(_luma_rgb(l) if l.ndim == 3 else l)
            prepared = self.prepare(alpha_lo, g_lo)
        maps, flat = prepared
        H, W = self.hi
        first = self.prev_a is None
        out = np.empty(self.hi, np.float32)
        keys = [(i, j) for i in range(len(self.ys)) for j in range(len(self.xs))]
        consts: dict[tuple[int, int], float] = {}
        todo = []
        for ij in keys:
            c = flat[ij]
            if c is not None and (first or self.prev_c.get(ij) == c):
                consts[ij] = c
            else:
                todo.append(ij)
        for ij, c in consts.items():
            i, j = ij
            out[self.ys[i] : self.ys[i] + self.tile, self.xs[j] : self.xs[j] + self.tile] = np.float32(c)
        self._add("lo", time.perf_counter() - t0, time.thread_time() - c0)
        h = 0 if first else self.halo_t
        prev_l, prev_a = self.prev_l, self.prev_a

        def stage1(chunk: list[tuple[int, int]]) -> tuple[list, tuple, tuple]:
            s0, k0_ = time.perf_counter(), time.thread_time()
            ry, cx = self._idx(chunk, h)
            iy, ix = (ry[:, h : h + self.tile], cx[:, h : h + self.tile]) if h else (ry, cx)
            if maps.ndim == 2:
                at = native.pick("gather", lambda: native.tiles(maps, iy, ix), lambda: maps[iy[:, :, None], ix[:, None, :]])
            else:
                at = self._guided_tiles(maps, chunk, iy, ix, self._lum(l, iy, ix))
            s1, k1_ = time.perf_counter(), time.thread_time()
            at = np.clip(at, 0.0, 1.0)  # temporal_filter's own clip (a no-op here, kept for parity)
            if first:
                ot = at
            else:
                assert prev_a is not None and prev_l is not None
                pa = self._gather(prev_a, iy, ix)
                ot = _temporal_tiles(self._lum(l, ry, cx), self._lum(prev_l, ry, cx), at, pa, self.s)
            self._put(out, chunk, ot)
            res = self._tile_values(chunk, ot)
            return res, (s1 - s0, k1_ - k0_), (time.perf_counter() - s1, time.thread_time() - k1_)

        for chunk_res in self._chunked(lambda c: (c, stage1(c)), todo):
            chunk, (res, tu, tt) = chunk_res
            self._add("upsample", *tu)
            self._add("temporal", *tt)
            for ij, c in zip(chunk, res):
                if c is not None:
                    consts[ij] = c
        q16 = np.empty(self.hi, "<u2")
        ni, nj = len(self.ys), len(self.xs)
        cache: dict[float, np.ndarray] = {}
        # a tile is filled when it and its 3x3 neighbours (those inside the frame) are the same constant
        cv = np.full((ni, nj), np.nan)
        for (i, j), c in consts.items():
            cv[i, j] = c
        same = native.pick("fills", lambda: native.fills(cv), lambda: self._fills_python(cv))
        fill = [((int(i), int(j)), consts[(int(i), int(j))]) for i, j in zip(*np.nonzero(same))]
        todo2 = [(int(i), int(j)) for i, j in zip(*np.nonzero(~same))]
        for ij, c in fill:
            if c not in cache:  # a Gaussian of a constant region, exactly as a computed tile's
                k = 2 * self.rad + 1
                one = np.full((1, k, k), np.float32(c), np.float32)
                if self.px > 0:
                    one = np.clip(_gauss_tiles(one, self.px, self.rad), 0.0, 1.0).astype(np.float32)
                cache[c] = _quant(one)[0, self.rad, self.rad]
            i, j = ij
            q16[self.ys[i] : self.ys[i] + self.tile, self.xs[j] : self.xs[j] + self.tile] = cache[c]

        def stage2(chunk: list[tuple[int, int]]) -> tuple[float, float]:
            s0, k0_ = time.perf_counter(), time.thread_time()
            hf = self.rad
            ry, cx = self._idx(chunk, hf)
            blk = self._gather(out, ry, cx)
            self._put(q16, chunk, _soft_tiles(blk, self.px, hf, self.tile))
            return time.perf_counter() - s0, time.thread_time() - k0_

        done = self._chunked(stage2, todo2)
        self._add("feather", float(sum(d for d, _ in done)), float(sum(c for _, c in done)))
        self.tiles += len(keys)
        self.computed += len(todo2)
        self.prev_l, self.prev_a, self.prev_c = l, out, consts
        return q16
