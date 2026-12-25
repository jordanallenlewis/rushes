# foundation

Generated from `components/registry.yaml`. Licence tiers: **core** (may be a hard dependency or a called program), **plugin** (opt-in, user-installed, out of process), **reference** (ideas only), **exclude** (not used).

## FFmpeg

- **Tier:** core (flags: gpl)
- **Licence:** LGPL-2.1+ (GPL-2+ when built with x264/x265, as Debian does)
- **Pinned:** `7.1.6 (Debian 13 7:7.1.6-0+deb13u1)`  **Update source:** `debian:ffmpeg`
- **Repo:** https://git.ffmpeg.org/ffmpeg.git  **Home:** https://ffmpeg.org
- **Install:** `apt install ffmpeg   # or a static build with libvmaf when VMAF is wanted`
- **Used by:** ingest, cut, picture, captions, audio, render, qa, shorts  **Formats:** all  **Hardware:** cpu, vaapi, cuda, qsv, apple, vulkan
- **Fallback:** GStreamer 1.26 (gstreamer1.0-plugins-bad va elements)

Call as an external binary only (never link), which keeps the core permissive whatever the build. No libvmaf filter in the Debian build.

## python-zeroconf

- **Tier:** plugin
- **Licence:** LGPL-2.1-or-later
- **Pinned:** `0.154.1`  **Update source:** `pypi:zeroconf`
- **Repo:** https://github.com/python-zeroconf/python-zeroconf  **Home:** https://python-zeroconf.readthedocs.io/
- **Install:** `pip install 'rushes[discovery]'`
- **Used by:** worker  **Formats:** all  **Hardware:** cpu
- **Fallback:** Type the address to pair.

Optional mDNS discovery on the local network. Only sharing computers announce themselves.

## typed-ffmpeg

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `v4.6.2`  **Update source:** `pypi:typed-ffmpeg`
- **Repo:** https://github.com/lucemia/typed-ffmpeg  **Home:** https://livefiredev.github.io/typed-ffmpeg/
- **Install:** `pip install typed-ffmpeg`
- **Used by:** render, picture, audio  **Formats:** all  **Hardware:** cpu, vaapi, cuda, qsv, apple
- **Fallback:** plain subprocess strings

Type-checked filter graphs; ffmpeg-python is stale. Last commit 2026-12-03.

## OpenTimelineIO

- **Tier:** core
- **Licence:** Apache-2.0
- **Pinned:** `v0.18.1`  **Update source:** `pypi:opentimelineio`
- **Repo:** https://github.com/AcademySoftwareFoundation/OpenTimelineIO  **Home:** https://opentimeline.io
- **Install:** `pip install opentimelineio`
- **Used by:** plan, export  **Formats:** all  **Hardware:** cpu
- **Fallback:** FCPXML via auto-editor export

ASWF project. The edit decision list exported as OTIO lets a human open any auto-edit in Resolve/Kdenlive/Premiere.

## NVIDIA CUDA runtime libraries (cuBLAS, cuDNN, cuFFT, cuRAND, NVRTC, nvJitLink)

- **Tier:** plugin (flags: proprietary)
- **Licence:** NVIDIA proprietary (CUDA Toolkit EULA)
- **Pinned:** `9.26.0.51`  **Update source:** `pypi:nvidia-cudnn-cu13`
- **Repo:** https://pypi.org/project/nvidia-cudnn-cu13/  **Home:** https://docs.nvidia.com/cuda/
- **Install:** `optional: the desktop app downloads them from PyPI after the person agrees, or the desktop-cuda extra`
- **Used by:** transcribe, matte  **Formats:** talking-head, podcast, screen-tutorial  **Hardware:** cuda
- **Fallback:** the processor (CTranslate2 int8, ONNX Runtime CPU)

Not open source. Never part of the installer or the wheel; versions and hashes come from uv.lock. The graphics filters of the desktop app (PyTorch for NVIDIA cards, src/rushes/data/graphics_filters.json) bring these and more of NVIDIA's libraries under the same licence, also only after the person agrees.

## ONNX Runtime (CPU; -gpu, -rocm, -directml builds per extra)

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `1.32.0`  **Update source:** `pypi:onnxruntime`
- **Repo:** https://github.com/microsoft/onnxruntime  **Home:** https://onnxruntime.ai
- **Install:** `pip install 'rushes[matte]' (also the ocr, align, face, cuda, rocm, directml and apple extras)`
- **Used by:** matte, face, transcribe, depth, screen  **Formats:** all  **Hardware:** cpu, cuda, rocm, apple
- **Fallback:** the stage's CPU heuristic or its off switch

Runs every ONNX model in the models list (BiRefNet, YuNet, wav2vec2, depth). The lock file pins the installed version; this entry tracks it for the component pages.

## OpenCV (headless wheel)

- **Tier:** core
- **Licence:** Apache-2.0
- **Pinned:** `5.1.0.95`  **Update source:** `pypi:opencv-python-headless`
- **Repo:** https://github.com/opencv/opencv-python  **Home:** https://opencv.org
- **Install:** `pip install rushes (a core dependency)`
- **Used by:** picture, thumbnails, screen  **Formats:** all  **Hardware:** cpu
- **Fallback:** none (core)

Extras may pull opencv-contrib-python (mediapipe) instead; they all install the same cv2 module.

