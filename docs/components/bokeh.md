# bokeh

Generated from `components/registry.yaml`. Licence tiers: **core** (may be a hard dependency or a called program), **plugin** (opt-in, user-installed, out of process), **reference** (ideas only), **exclude** (not used).

## PyTorch

- **Tier:** core
- **Licence:** BSD-3-Clause
- **Pinned:** `2.16.0`  **Update source:** `pypi:torch`
- **Repo:** https://github.com/pytorch/pytorch  **Home:** https://pytorch.org
- **Install:** `pip install "rushes[gpu]" (or the torch build for your GPU from pytorch.org); the desktop app downloads it on request (Hardware, Add graphics filters)`
- **Used by:** bokeh, skin  **Formats:** all  **Hardware:** cuda, rocm, mps
- **Fallback:** each stage's numpy frame path on the CPU (same equations, the reference)

Optional. Runs bokeh's static-plate frame work (composite, grain, QA proxies) on any torch GPU device (CUDA, ROCm, Apple MPS, Intel XPU); `hardware.accel = "cpu"` or no GPU keeps the numpy path. Runs skin evening's per-frame filters on CUDA, ROCm or Apple MPS (`skin.device`), the same frames as the numpy path to float32 rounding. Also used by generate-local.

