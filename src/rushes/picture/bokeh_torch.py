"""bokeh's frame work on a GPU through PyTorch: a whole piece (issue #1086), and the composite, grain and QA proxies of
one frame (issue #318).

`TorchPiece` is what the stage uses: a frame is uploaded once, and everything between decoding and encoding happens on
the device (the working-size picture, the clean plate or the frame's own fill, the lens blur, the composite, the gates'
measurements), with `rushes.picture.plate_torch`. The CPU decodes, encodes and measures the grain.

The numpy functions in `rushes.picture.bokeh` (`composite_yuv`, `consistent_alpha_yuv`, `subject_luma_range`) and
the stage's grain and QA proxies stay the reference. `TorchFrames` runs the same equations on a torch device for the
flat blur (``depth/flat``) without face sharpening, one frame per call: with the piece's shared clean plate, or with
each frame's own filled background when the piece has none (its light steps, the camera moves). Differences from the reference, all bounded by the equivalence tests:

- the local luma ranges (`_masked_range`) are taken over the whole frame instead of a crop around the band, so a range
  can see up to one block more of the frame at the crop's far edge (never less);
- the grain is the same distribution, seeded per source frame as before, but drawn by torch's generator on the device:
  a re-run on the same device class is identical; the noise differs sample by sample from the CPU path's;
- float rounding: a stored code can differ by one from the CPU path's where a value lies on a rounding boundary.

Hard subject samples (alpha 1) are copied from the base exactly as on the CPU path, so ``bokeh_subject`` still holds.

Optional: PyTorch is not a core dependency (``pip install torch`` from pytorch.org for your GPU: CUDA, ROCm (seen by
torch as ``cuda``), Apple ``mps`` or Intel ``xpu``). Without it, or without a GPU, the stage runs the numpy path.

Invariants:
- Seeded grain must repeat exactly and leave opaque subject luma unchanged. Test: tests/test_bokeh_torch.py::test_torch_grain_is_seeded_and_spares_the_subject
- A piece filled frame by frame composites on the device with the numpy path's gates and measurements. Test: tests/test_bokeh_torch.py::test_a_filled_piece_composites_on_the_torch_device_like_numpy
- A piece on the device takes the numpy path's decisions and passes its gates, codes within two of its. Test: tests/test_bokeh_torch.py::test_a_whole_piece_on_the_device_is_the_numpy_piece
- Automatic selection skips shared-memory CUDA devices unless the skip is disabled. Test: tests/test_bokeh_torch.py::test_auto_leaves_an_integrated_gpu_to_the_cpu_path
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

from . import plate_torch
from .bokeh import A_MAX, CLAMP_TOL, EDGE_HI, EDGE_LO, SUBJECT_ALPHA, SUBJECT_REACH, visible_grain
from .plate import HOLE_ALPHA
from .yuv import _K, Layout, _scale, plane_bounds

__all__ = ["TorchFrames", "TorchPiece", "torch_device"]

# hardware.accel -> torch device types to try, in order. ROCm builds of torch expose the AMD GPU as "cuda".
_DEVICES = {
    "auto": ("cuda", "mps", "xpu"),
    "cuda": ("cuda",),
    "rocm": ("cuda",),
    "mps": ("mps",),
    "metal": ("mps",),
}
GPU_FRAMES = 3  # frames on the device at once (each holds about 25 float32 full-size planes)


# ``auto`` leaves an integrated CUDA/ROCm GPU (one that shares host RAM) to the numpy path. Measured when only the
# composite ran on the device: on an AMD 890M the torch path took 723 s for a 67 s 4K interview against 665 s on the CPU,
# as the copies to and from the device compete with the CPU work for the same memory. Not measured again since the whole
# frame moved to the device (#1086). ``hardware.accel = "cuda"`` or ``"rocm"`` still uses it.
INTEGRATED_SKIP = True


def _integrated(device: Any) -> bool:
    from ..hardware import shared_memory_gpu  # noqa: PLC0415

    return INTEGRATED_SKIP and shared_memory_gpu(device)


def torch_device(accel: str = "auto") -> Any:
    """The torch device for ``hardware.accel`` (``auto``: the first of CUDA/ROCm, Apple MPS, Intel XPU, but not an
    integrated CUDA/ROCm GPU, see `INTEGRATED_SKIP`), or None: no torch, no such GPU, or an accel that means the CPU
    (``cpu``) or an encoder only."""
    kinds = _DEVICES.get(str(accel or "auto"))
    if not kinds:
        return None
    try:
        import torch  # noqa: PLC0415
    except ImportError:
        return None
    for kind in kinds:
        try:
            mod = getattr(torch, kind, None) if kind != "cuda" else torch.cuda
            if mod is not None and mod.is_available():
                if accel in (None, "", "auto") and kind == "cuda" and _integrated(torch.device(kind)):
                    continue  # see INTEGRATED_SKIP
                return torch.device(kind)
        except Exception:  # noqa: BLE001 - a broken backend is "not available", the numpy path runs
            continue
    return None


def device_label(device: Any) -> str:
    """``cuda:NVIDIA L4``, ``mps``: what the stage record says ran the frames."""
    import torch  # noqa: PLC0415

    if device.type == "cuda":
        name = torch.cuda.get_device_name(device)
        return f"{'rocm' if getattr(torch.version, 'hip', None) else 'cuda'}:{name}"
    return f"torch:{device.type}" if device.type == "cpu" else str(device.type)


class TorchFrames:
    """Per-piece state on the device (the static backgrounds, constants) and `frame`, the per-frame work.

    ``static_backgrounds``: the piece's expanded new/old YUV backgrounds (`composite_yuv_backgrounds`), uploaded
    once; None for a piece without a shared clean plate, whose every frame passes its own (``recovered``). ``work``:
    the QA proxy size (w, h). ``sigma``: grain in 8-bit levels (0: none)."""

    def __init__(
        self,
        device: Any,
        lay: Layout,
        matrix: str,
        rng: str,
        size: tuple[int, int],
        work: tuple[int, int],
        static_backgrounds: tuple[tuple[np.ndarray, ...], tuple[np.ndarray, ...]] | None,
        sigma: float,
    ) -> None:
        import torch  # noqa: PLC0415

        self.torch = torch
        self.dev = device
        self.lay, self.matrix, self.rng, self.size, self.work = lay, matrix, rng, size, work
        self.sigma = float(sigma)
        self.gate = threading.BoundedSemaphore(GPU_FRAMES)
        self.static = None if static_backgrounds is None else tuple(tuple(self._up(p) for p in bg) for bg in static_backgrounds)
        self.scale = float(1 << (lay.bits - 8))
        self.span = float((1 << lay.bits) - 1) if rng == "pc" else 219.0 * self.scale

    # ------------------------------------------------------------------------------------------- helpers
    def _up(self, a: np.ndarray) -> Any:
        """A numpy plane to a float32 device tensor."""
        arr = a if a.flags.writeable and a.flags.c_contiguous else np.array(a)  # decoded planes are read-only
        t = self.torch.from_numpy(arr)
        if t.dtype == self.torch.uint16:  # older torch builds cannot cast uint16 on every device
            t = t.to(self.torch.int32)
        return t.to(self.dev, non_blocking=True).float()

    def _block_range(self, y: Any, mask: Any, reach: int) -> tuple[Any, Any]:
        """`rushes.picture.bokeh._masked_range` over the whole frame: per pixel, the min and max of ``y`` over
        ``mask`` within ``reach`` px, on blocks of ``W // 960`` px (inf / -inf: none in reach)."""
        torch, F = self.torch, self.torch.nn.functional
        H, W = y.shape
        k = max(1, W // 960)
        ph, pw = -(-H // k) * k, -(-W // k) * k
        inf = torch.tensor(float("inf"), device=self.dev)
        lo = torch.where(mask, y, inf)
        hi = torch.where(mask, y, -inf)
        if (ph, pw) != (H, W):
            lo = F.pad(lo, (0, pw - W, 0, ph - H), value=float("inf"))
            hi = F.pad(hi, (0, pw - W, 0, ph - H), value=float("-inf"))
        lo_b = -F.max_pool2d(-lo[None, None], k)
        hi_b = F.max_pool2d(hi[None, None], k)
        size = 2 * max(1, -(-reach // k)) + 1
        lo_b = -F.max_pool2d(-lo_b, size, stride=1, padding=size // 2)
        hi_b = F.max_pool2d(hi_b, size, stride=1, padding=size // 2)
        lo_f = lo_b[0, 0].repeat_interleave(k, 0).repeat_interleave(k, 1)[:H, :W]
        hi_f = hi_b[0, 0].repeat_interleave(k, 0).repeat_interleave(k, 1)[:H, :W]
        return lo_f, hi_f

    def _subject_range(self, y: Any, a: Any, black: float, white: float, background: Any) -> tuple[Any, Any, Any]:
        """`subject_luma_range` without fallback: ``(f_lo, f_hi, found)`` per pixel (black/white where none found)."""
        torch = self.torch
        W = y.shape[1]
        reach = max(12, round(SUBJECT_REACH * W / 1920))
        definite = a >= SUBJECT_ALPHA
        mixed = definite & (a < 1.0)
        unmixed = torch.clamp(black + ((y - black) - (1.0 - a) * (background - black)) / a.clamp_min(1e-6), black, white)
        yv = torch.where(mixed, unmixed, y)
        lo, hi = self._block_range(yv, definite, reach)
        found = torch.isfinite(lo)
        return lo, hi, found

    def _consistent_alpha(self, y: Any, a: Any, old_y: Any, black: float, white: float) -> Any:
        """`consistent_alpha_yuv` on the device."""
        torch = self.torch
        band = (a >= 0.5) & (a < 1.0)
        W = a.shape[1]
        reach = max(6, round(12 * W / 1920))
        v_lo, v_hi = self._block_range(y, a < EDGE_LO, reach)
        B = old_y
        env_lo = torch.minimum(B, torch.where(torch.isfinite(v_lo), v_lo, B))
        env_hi = torch.maximum(B, torch.where(torch.isfinite(v_hi), v_hi, B))
        tol = CLAMP_TOL * (white - black)
        f_lo, f_hi, found = self._subject_range(y, a, black, white, old_y)
        f_lo = torch.where(found, f_lo, torch.full_like(f_lo, black))
        f_hi = torch.where(found, f_hi, torch.full_like(f_hi, white))
        den_dark = torch.where(B - f_lo > tol, B - f_lo, B - black)
        den_bright = torch.where(f_hi - B > tol, f_hi - B, white - B)
        zero = torch.zeros_like(y)
        need = torch.where(
            y < env_lo - tol,
            (B - y) / den_dark.clamp_min(1.0),
            torch.where(y > env_hi + tol, (y - B) / den_bright.clamp_min(1.0), zero),
        )
        return torch.where(band, torch.maximum(a, need.clamp(0.0, A_MAX)), a)

    @staticmethod
    def _smoothstep(torch: Any, x: Any) -> Any:
        t = ((x - EDGE_LO) / (EDGE_HI - EDGE_LO)).clamp(0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)

    def _area(self, x: Any, size: tuple[int, int]) -> Any:
        """Area-average resize of a (H, W) tensor to ``size`` (w, h) (an integer factor: the block mean, as OpenCV)."""
        F = self.torch.nn.functional
        H, W = x.shape
        w, h = size
        if (W, H) == (w, h):
            return x
        if W % w == 0 and H % h == 0 and W // w == H // h:
            return F.avg_pool2d(x[None, None], W // w)[0, 0]
        return F.interpolate(x[None, None], size=(h, w), mode="area")[0, 0]

    def _expand(self, small: np.ndarray, plate: np.ndarray) -> tuple[tuple[Any, ...], tuple[Any, ...]]:
        """`composite_yuv_backgrounds` on the device: working-size RGB -> full-size stored planes (bilinear, as
        OpenCV's linear resize) for a frame whose background was rebuilt."""
        from_numpy = self.torch.from_numpy
        got = [from_numpy(np.ascontiguousarray(rgb, np.float32)).to(self.dev) for rgb in (small, plate)]
        return self._full(got[0][..., 0], got[0][..., 1], got[0][..., 2]), self._full(
            got[1][..., 0], got[1][..., 1], got[1][..., 2]
        )

    def _full(self, R: Any, G: Any, B: Any) -> tuple[Any, ...]:
        """One working-size RGB picture's full-size stored planes."""
        F = self.torch.nn.functional
        torch = self.torch
        kr, kb = _K.get(self.matrix, _K["bt709"])
        kg = 1.0 - kr - kb
        yo, yr, co, cr = _scale(self.lay, self.rng)
        full = float((1 << self.lay.bits) - 1)
        w, h = self.size
        cw, ch = self.lay.chroma_size(w, h)
        Y = kr * R + kg * G + kb * B
        Cb = (B - Y) / (2.0 * (1.0 - kb))
        Cr = (R - Y) / (2.0 * (1.0 - kr))
        planes = []
        for comp, (pw, ph), off, span in ((Y, (w, h), yo, yr), (Cb, (cw, ch), co, cr), (Cr, (cw, ch), co, cr)):
            up = F.interpolate(comp[None, None], size=(ph, pw), mode="bilinear", align_corners=False)[0, 0]
            planes.append(torch.round(off + span * up).clamp(0.0, full))
        return tuple(planes)

    # ------------------------------------------------------------------------------------------- one frame
    def frame(
        self,
        planes: tuple[np.ndarray, np.ndarray, np.ndarray],
        alpha: np.ndarray,
        seed: int,
        recovered: tuple[np.ndarray, np.ndarray] | None = None,
    ) -> tuple[tuple[np.ndarray, np.ndarray, np.ndarray], tuple[np.ndarray, ...]]:
        """One frame of the fast static-plate path: ``(planes, (qa_out, qa_src, qa_blur, qa_clipped, qa_grain))``; the
        last marks visible clamps of the added grain.

        ``recovered``: ``(blurred, plate)`` at working size when this frame's background was rebuilt
        (`recover_unseen_background`), else the piece's static backgrounds are used. The QA proxies are the
        stage's `_qa_luma_planes` (without the alpha, which the stage resizes itself)."""
        with self.gate, self.torch.inference_mode():
            return self._frame(planes, alpha, seed, recovered)

    def _frame(self, planes, alpha, seed, recovered):  # noqa: ANN001, ANN202
        torch = self.torch
        src = [self._up(p) for p in planes]
        a = torch.from_numpy(np.ascontiguousarray(alpha, np.float32)).to(self.dev, non_blocking=True)
        if recovered is None and self.static is None:
            raise ValueError("a piece without a shared clean plate passes every frame's own background")
        new, old = self._expand(*recovered) if recovered is not None else self.static
        out, qa = self._composite(src, a, new, old, seed)
        return tuple(_down(p, self.lay.dtype) for p in out), tuple(t.cpu().numpy() for t in qa)

    def _composite(self, src, alpha, new, old, seed):  # noqa: ANN001, ANN202
        """The stored planes and QA proxies of one uploaded frame, still on the device."""
        torch, lay, rng = self.torch, self.lay, self.rng
        y_lo, y_hi = plane_bounds(lay, rng, 0)
        a = self._consistent_alpha(src[0], alpha, old[0], float(y_lo), float(y_hi))
        keep = a >= 1.0  # consistent alpha never raises a sample to 1 (A_MAX), so this is the matte's own alpha 1
        H, W = a.shape
        by, bx = 1 << lay.sy, 1 << lay.sx
        ph, pw = -(-H // by) * by, -(-W // bx) * bx
        out = []
        clipped_full = torch.zeros((H, W), dtype=torch.bool, device=self.dev)
        for i, (sv, nv, ov) in enumerate(zip(src, new, old)):
            lo, hi = (float(v) for v in plane_bounds(lay, rng, i))
            if i == 0:
                ap = a
            else:
                ap = self._area(a, (sv.shape[1], sv.shape[0]))
            band = (ap >= EDGE_LO) & (ap < 1.0)
            if i == 0:
                f_lo, f_hi, found = self._subject_range(sv, ap, lo, hi, ov)
                fb = ap < 0.5
                f_lo = torch.where(found, f_lo, torch.where(fb, ov, torch.full_like(ov, lo)))
                f_hi = torch.where(found, f_hi, torch.where(fb, ov, torch.full_like(ov, hi)))
                fg = torch.minimum(torch.maximum((sv - lo) - (1.0 - ap) * (ov - lo), ap * (f_lo - lo)), ap * (f_hi - lo))
                physical = lo + fg + (1.0 - ap) * (nv - lo)
            else:
                physical = sv + (1.0 - ap) * (nv - ov)
            s = self._smoothstep(torch, ap)
            values = s * physical + (1.0 - s) * nv
            clipped = band & ((values < torch.clamp(sv, max=lo) - 0.5) | (values > torch.clamp(sv, min=hi) + 0.5))
            dst = torch.where(band, torch.round(values).clamp(lo, hi), nv.clamp(lo, hi))
            if i == 0:
                clipped_full |= clipped
                dst = torch.where(keep, sv, dst)
            else:
                clipped_full |= clipped.repeat_interleave(by, 0).repeat_interleave(bx, 1)[:H, :W]
                kp = keep
                if (ph, pw) != (H, W):
                    kp = torch.nn.functional.pad(kp[None, None].float(), (0, pw - W, 0, ph - H), mode="replicate")[0, 0] > 0
                kept = torch.nn.functional.max_pool2d(kp[None, None].float(), (by, bx))[0, 0] > 0
                dst = torch.where(kept, sv, dst)
            out.append(dst)
        a_used = a
        noisy = torch.zeros_like(clipped_full)
        if self.sigma > 0.0:
            gen = torch.Generator(device=self.dev)
            gen.manual_seed(int(seed) * 1_000_003 + 7)
            g = torch.randn((H, W), generator=gen, device=self.dev) * self.sigma * (1.0 - a_used)
            y0 = out[0]
            raw = y0 + g * self.span / 255.0
            src_y = src[0]
            lo_ok = torch.clamp(src_y, max=float(y_lo))
            hi_ok = torch.clamp(src_y, min=float(y_hi))
            noisy = ((raw < lo_ok - 0.5) | (raw > hi_ok + 0.5)) & ~keep & (a >= EDGE_LO)
            out[0] = torch.where(keep, y0, torch.round(raw).clamp(float(y_lo), float(y_hi)))
        off = 0.0 if rng == "pc" else 16.0 * self.scale

        def proxy(y: Any) -> Any:
            return ((self._area(y, self.work) - off) / self.span).clamp(0.0, 1.0)

        clipped, grain = (self._area(m.float(), self.work) > 0.0 for m in (clipped_full, noisy))
        if self.sigma > 0.0:
            grain = visible_grain(grain, noisy, alpha, out[0], src[0], new[0], off, self.span)
        return out, (proxy(out[0]), proxy(src[0]), proxy(new[0]), clipped, grain)


class TorchPiece(TorchFrames):
    """One piece of the flat blur with every frame's work on the device. The stage calls `look` for each frame of the
    first pass, `settle` once with what it kept, and `blur` for each frame of the second."""

    def __init__(self, device: Any, lay: Layout, matrix: str, rng: str, size: tuple[int, int], work: tuple[int, int], grow: int):
        super().__init__(device, lay, matrix, rng, size, work, None, 0.0)
        self.grow = grow
        self.plate = self.unseen = self.blurred = None

    def _codes(self, a: np.ndarray) -> Any:
        """Stored codes as float32 on the device; 16-bit ones travel as they are, not as 32-bit."""
        t = self.torch.from_numpy(np.array(a.view(np.int16) if a.dtype.itemsize == 2 else a)).to(self.dev)
        return (t.to(self.torch.int32) & 0xFFFF).float() if a.dtype.itemsize == 2 else t.float()

    def _small(self, src: list[Any]) -> Any:
        """`rushes.picture.yuv.yuv_to_rgb_resized`, as (3, h, w)."""
        torch, F = self.torch, self.torch.nn.functional
        kr, kb = _K.get(self.matrix, _K["bt709"])
        kg = 1.0 - kr - kb
        yo, yr, co, cr = _scale(self.lay, self.rng)
        w, h = self.work
        Y = (self._area(src[0], self.work) - yo) / yr
        Cb, Cr = (
            (F.interpolate(c[None, None], size=(h, w), mode="bilinear", align_corners=False)[0, 0] - co) / cr for c in src[1:]
        )
        R = Y + 2.0 * (1.0 - kr) * Cr
        B = Y + 2.0 * (1.0 - kb) * Cb
        return torch.stack([R, (Y - kr * R - kb * B) / kg, B]).clamp(0.0, 1.0)

    def _load(self, planes: tuple[np.ndarray, ...], raw: np.ndarray) -> tuple[list[Any], Any, Any, Any]:
        src = [self._codes(p) for p in planes]
        a = self._codes(raw) / 65535.0
        return src, a, self._small(src), plate_torch.resize(a, self.work)

    def look(self, planes: tuple[np.ndarray, ...], raw: np.ndarray) -> tuple[Any, Any, Any]:
        """``(picture, alpha, background)`` of one frame at working size, on the device."""
        with self.gate, self.torch.inference_mode():
            _, _, small, a_s = self._load(planes, raw)
            return small, a_s, ~plate_torch.hole_mask(a_s, self.grow)

    def settle(self, samples: list[Any], alphas: list[Any], still: bool, radius: float, sigma: float) -> str:
        """Decide between one clean plate for the piece and a fill per frame; what stood against the plate, or ``""``."""
        self.radius, self.sigma = radius, float(sigma)
        with self.torch.inference_mode():
            if not still or not samples:
                return ""
            if not plate_torch.lighting_steady(samples, alphas, self.grow):
                return "light"
            plate, unseen = plate_torch.clean_plate(samples, alphas, self.grow)
            if not all(plate_torch.frame_agrees(f, a, plate, self.grow) for f, a in zip(samples, alphas, strict=True)):
                return "subject"
            self.plate, self.unseen, self.blurred = plate, unseen, plate_torch.layered_blur(plate, radius)
            self.static = self._full(*self.blurred), self._full(*plate)
        return ""

    def _background(self, small: Any, a_s: Any, sampled: bool) -> tuple[Any, bool]:
        if self.plate is None or (not sampled and not plate_torch.frame_agrees(small, a_s, self.plate, self.grow)):
            return plate_torch.fill_background(small, a_s, self.grow), True
        return plate_torch.recover_unseen_background(small, a_s, self.plate, self.unseen, self.grow)

    def blur(self, planes: tuple[np.ndarray, ...], raw: np.ndarray, seed: int, sampled: bool, halo: bool) -> dict:
        """One finished frame: its ``planes``, the ``blurred`` background and the mask it is ``seen`` through (for the
        flicker, on the device), the band's three ``counts``, the ``halo`` pair and ``changed`` subject samples."""
        with self.gate, self.torch.inference_mode():
            src, a, small, a_s = self._load(planes, raw)
            bg, own = self._background(small, a_s, sampled)
            blurred = plate_torch.layered_blur(bg, self.radius) if own else self.blurred
            new, old = (self._full(*blurred), self._full(*bg)) if own else self.static
            out, (qa_out, qa_src, qa_blur, qa_clipped, qa_grain) = self._composite(src, a, new, old, seed)
            counts = plate_torch.band_range_luma(qa_out, a_s, qa_blur, qa_src, 1.0 / self.span, qa_clipped | qa_grain)
            changed = self._changed(out, src, a)
            pair = None
            if halo and self.plate is None:  # a filled frame is measured at full size, as on the CPU
                yo, yr, _, _ = _scale(self.lay, self.rng)
                pair = plate_torch.halo_deviations(a, *(((y - yo) / yr).clamp(0.0, 1.0) for y in (out[0], src[0])))
            elif halo:
                pair = plate_torch.halo_deviations(a_s, qa_out, qa_src)
            seen = ~plate_torch.hole_mask(a_s, self.grow) if self.plate is None else a_s < HOLE_ALPHA
            *band, n = self.torch.cat([counts, changed[None]]).tolist()
            return {
                "planes": tuple(_down(p, self.lay.dtype) for p in out),
                "blurred": blurred,
                "seen": seen,
                "counts": band,
                "halo": pair,
                "changed": n,
            }

    def _changed(self, out: list[Any], src: list[Any], a: Any) -> Any:
        """Stored samples of alpha-1 pixels that differ from the base: luma per pixel, chroma per block holding one."""
        F = self.torch.nn.functional
        keep = a >= 1.0
        by, bx = 1 << self.lay.sy, 1 << self.lay.sx
        H, W = keep.shape
        k = F.pad(keep[None, None].float(), (0, -W % bx, 0, -H % by), mode="replicate")
        block = F.max_pool2d(k, (by, bx))[0, 0] > 0
        return sum(((o != s) & m).sum() for o, s, m in zip(out, src, (keep, block, block)))


def _down(t: Any, dtype: np.dtype) -> np.ndarray:
    """A device tensor of stored codes back to a numpy plane of ``dtype``."""
    import torch  # noqa: PLC0415

    small = t.to(torch.int32 if dtype.itemsize > 1 else torch.uint8)
    return small.cpu().numpy().astype(dtype, copy=False)
