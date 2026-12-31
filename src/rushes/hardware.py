"""Hardware detection and per-stage backend selection.

CPU is the guaranteed baseline (and what CI runs). Every stage that can use a GPU declares its backends in
STAGE_BACKENDS; `[hardware] accel = "auto"` picks the fastest backend that is installed AND passes a live probe,
and every stage falls back to CPU automatically when a GPU path fails at run time.
"""

from __future__ import annotations

import contextlib
import contextvars
import functools
import importlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import subprocess
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from . import procs
from .util import find_deep_filter, log, user_cache_dir, which

# The backend vocabulary, in one place.
# Model-runtime backends (ONNX Runtime execution providers, torch devices) an engine may list, best first, CPU last.
MODEL_BACKENDS: tuple[str, ...] = ("cuda", "rocm", "coreml", "directml", "webgpu", "openvino", "mps", "cpu")
# Accel values that only pick ffmpeg encoders/decoders (and whisper.cpp's GGML backends); they leave engines alone,
# except the explicit aliases below.
ENCODER_ACCELS: tuple[str, ...] = ("vulkan", "vaapi", "qsv", "amf", "metal", "videotoolbox")
# hardware.accel value -> the model backend it means: "metal" (the Apple GPU) runs ONNX models through CoreML.
ACCEL_MODEL_BACKEND: dict[str, str] = {"metal": "coreml"}
ACCELS = ["auto", "cpu", *(b for b in MODEL_BACKENDS if b != "cpu"), *ENCODER_ACCELS]


def model_backend(accel: str) -> str:
    """The model-runtime backend a ``hardware.accel`` value (or engine backend) names: ``metal`` -> ``coreml``."""
    return ACCEL_MODEL_BACKEND.get(accel, accel)


# What each stage can run on, fastest first. "encode"/"decode" are ffmpeg; "asr" is whisper.cpp / faster-whisper;
# "onnx" is ONNX Runtime execution providers (matting, OCR, detection); "torch" is PyTorch devices (plugins).
STAGE_BACKENDS: dict[str, dict[str, list[str]]] = {
    "transcribe": {"whisper.cpp": ["cuda", "vulkan", "metal", "rocm", "cpu"], "faster-whisper": ["cuda", "cpu"]},
    "render": {
        "encode": ["cuda", "videotoolbox", "qsv", "vaapi", "amf", "cpu"],
        "decode": ["cuda", "videotoolbox", "qsv", "vaapi", "cpu"],
    },
    "shorts": {"encode": ["cuda", "videotoolbox", "qsv", "vaapi", "amf", "cpu"]},
    "picture": {
        "onnx": ["cuda", "rocm", "directml", "coreml", "webgpu", "openvino", "cpu"],
        "torch": ["cuda", "rocm", "mps", "cpu"],
    },
    "scan": {"onnx": ["cuda", "rocm", "directml", "coreml", "webgpu", "openvino", "cpu"]},
    "audio": {"cpu": ["cpu"]},
}

# ffmpeg H.264 / HEVC / AV1 encoders per accel
ENCODERS = {
    "cuda": {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "av1": "av1_nvenc"},
    "vaapi": {"h264": "h264_vaapi", "hevc": "hevc_vaapi", "av1": "av1_vaapi"},
    "qsv": {"h264": "h264_qsv", "hevc": "hevc_qsv", "av1": "av1_qsv"},
    "videotoolbox": {"h264": "h264_videotoolbox", "hevc": "hevc_videotoolbox"},
    "amf": {"h264": "h264_amf", "hevc": "hevc_amf", "av1": "av1_amf"},
    "cpu": {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1"},
}


def encoder_probe_file() -> Path:
    """The working-encoder probe result, in the user cache folder (``util.user_cache_dir``)."""
    return user_cache_dir() / "encoder_probe.json"


def _cmd(args: list[str], timeout: int = 10) -> str:
    if args[0] == "nvidia-smi":
        return _NVIDIA.query(args, min(timeout, CHECK_S)) or ""
    try:
        r = procs.run_group(args, timeout=timeout, encoding="utf-8", errors="replace")
        return r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _cmd_bounded(args: list[str], timeout: int = 10) -> str:
    """Run `_cmd` in a daemon thread. Return ``""`` after ``timeout`` plus a second even if a killed process
    is still stuck in the kernel (nvidia-smi on a wedged driver)."""
    out: list[str] = []
    t = threading.Thread(target=lambda: out.append(_cmd(args, timeout)), name="rushes-cmd", daemon=True)
    t.start()
    t.join(timeout + 1)
    return out[0] if out else ""


CHECK_S = 10.0  # time limit of one graphics check
CHECK_AGAIN_S = 60.0  # leave a timed-out program alone for a minute
CHECK_MAX_AGE_S = 300.0  # after a failure, use a successful check for at most five minutes


class Check:
    """Share one graphics check between callers and keep its last successful result briefly."""

    def __init__(self, *command: str) -> None:
        self.command = list(command)
        self._lock = threading.Lock()
        self._kept: tuple[float, str] | None = None
        self._running: tuple[float, threading.Event, procs.Children] | None = None
        self._late = float("-inf")

    def ask(self) -> str | None:
        """Return the latest successful answer, or None if none is recent."""
        with self._lock:
            if self._running is None:
                self._running = (time.monotonic(), threading.Event(), procs.Children())
                threading.Thread(target=self._run, args=self._running[1:], name="rushes-check", daemon=True).start()
            began, done, children = self._running
        # A driver stuck in the kernel may not respond even to a kill.
        try:
            done.wait(max(0.0, began + CHECK_S + 1 - time.monotonic()))
        except KeyboardInterrupt:
            children.cancel()
            raise
        with self._lock:
            if self._kept and time.monotonic() - self._kept[0] <= CHECK_MAX_AGE_S:
                return self._kept[1]
            return None

    def query(self, command: list[str], timeout: float) -> str | None:
        """All queries to one program share its timeout cooldown, never each other's output."""
        if time.monotonic() - self._late < CHECK_AGAIN_S:
            return None
        try:
            r = procs.run_group(command, timeout=timeout, encoding="utf-8", errors="replace")
            return r.stdout if r.returncode == 0 and r.stdout.strip() else None
        except subprocess.TimeoutExpired:
            self._late = time.monotonic()
            log(f"hardware: {command[0]} timed out after {timeout:g} s")
        except OSError:
            pass
        return None

    def _run(self, done: threading.Event, children: procs.Children) -> None:
        said = None
        try:
            children.bind()
            said = self.query(self.command, CHECK_S)
        finally:
            with self._lock:
                if said is not None:
                    self._kept = (time.monotonic(), said)
                self._running = None
            done.set()


_NVIDIA = Check("nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader")
_ROCM = Check("rocminfo")
_VULKAN = Check("vulkaninfo", "--summary")


def _pci_vendors() -> set[str]:
    v = set()
    for p in Path("/sys/class/drm").glob("card*/device/vendor"):
        try:
            v.add(p.read_text(encoding="utf-8").strip().lower())
        except OSError:
            pass
    return v


def render_node() -> str | None:
    nodes = sorted(Path("/dev/dri").glob("renderD*")) if Path("/dev/dri").exists() else []
    return str(nodes[0]) if nodes else None


PCI_VENDORS = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}  # PCI / Vulkan vendor id -> `detect` gpus key


def render_node_vendor() -> str | None:
    """Whose GPU the VAAPI render node is (``amd``, ``intel``, ``nvidia``): the one VAAPI export runs on."""
    node = render_node()
    if node is None:
        return None
    try:
        return PCI_VENDORS.get(
            Path(f"/sys/class/drm/{Path(node).name}/device/vendor").read_text(encoding="utf-8").strip().lower()
        )
    except OSError:
        return None


_VK_TYPES = {"PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU": "integrated", "PHYSICAL_DEVICE_TYPE_DISCRETE_GPU": "discrete"}


def vulkan_devices(summary: str) -> list[dict]:
    """The GPUs ``vulkaninfo --summary`` lists: vendor (a `detect` gpus key), the driver's full name without its
    codename, and whether it is ``integrated`` (built into the processor) or ``discrete``. Software devices are left out."""
    out = []
    for block in re.split(r"^GPU\d+:\s*$", summary, flags=re.M)[1:]:
        f = dict(re.findall(r"^\s*(\w+)\s*=\s*(.+?)\s*$", block, re.M))
        kind, vendor = _VK_TYPES.get(f.get("deviceType", "")), PCI_VENDORS.get(f.get("vendorID", "").lower())
        if kind and vendor and f.get("deviceName"):
            name = re.sub(r"\s*\([A-Z0-9_]+(?: [A-Z0-9_]+)*\)$", "", f["deviceName"]).strip()  # "(RADV GFX1103_R1)"
            out.append({"vendor": vendor, "name": name, "type": kind})
    return out


def cpu_name(cpuinfo: str | None = None) -> str | None:
    """The processor's name ("AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"); ``cpuinfo`` is /proc/cpuinfo's text."""
    if cpuinfo is None and platform.system() == "Windows":
        # platform.processor() usually gives only a family, model number and stepping here.
        with contextlib.suppress(ImportError, OSError):
            import winreg  # noqa: PLC0415

            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
                if isinstance(name, str) and name.strip():
                    return " ".join(name.split())
        return platform.processor() or None
    if cpuinfo is None and platform.system() == "Darwin":
        return _cmd(["sysctl", "-n", "machdep.cpu.brand_string"]).strip() or None
    if cpuinfo is None:
        try:
            cpuinfo = Path("/proc/cpuinfo").read_text(errors="replace", encoding="utf-8")
        except OSError:
            cpuinfo = ""
    m = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.M)
    return " ".join(m[1].split()) if m else (platform.processor() or None)


NO_NVIDIA_DRIVER = "Rushes found the card, but the NVIDIA driver did not report it. Models run on the processor."


def nvidia_download_mb() -> int:
    """The size the desktop bundled for this OS. Call only for a detected NVIDIA card."""
    if os.getenv("RUSHES_DESKTOP") != "cpu" or os.getenv("RUSHES_MANAGED") != "1":
        return 0
    if os.getenv("CUDA_VISIBLE_DEVICES", "0").strip() in ("", "-1"):
        return 0
    size = os.getenv("RUSHES_GRAPHICS_MB", "")
    return int(size) if size.isdecimal() and len(size) <= 6 else 0


def graphics() -> tuple[dict[str, dict], list[str]]:
    """The graphics cards by vendor (`detect`'s ``gpus``), and the programs that never said what they see (`Check`)."""
    sysname, mach = platform.system(), platform.machine()
    vendors, silent = _pci_vendors(), []
    gpus: dict[str, dict] = {}
    if which("nvidia-smi"):
        said = _NVIDIA.ask()
        if said is None:
            silent.append("nvidia-smi")
        q = (said or "").strip()
        if q and "failed" not in q.lower():
            gpus["nvidia"] = {"devices": [x.strip() for x in q.splitlines()]}
    if "0x10de" in vendors and "nvidia" not in gpus:
        gpus["nvidia"] = {"devices": ["NVIDIA GPU (driver tools not found)"], "driver_missing": True}
    if "0x1002" in vendors:
        info: dict = {"devices": ["AMD GPU"]}
        if which("rocminfo"):
            said = _ROCM.ask()
            if said is None:
                silent.append("rocminfo")
            names = re.findall(r"Marketing Name:\s+(.+)", said or "")
            info["rocm"] = True
            if names:
                info["devices"] = sorted(set(n.strip() for n in names if "CPU" not in n))
        gpus["amd"] = info
    if "0x8086" in vendors:
        gpus["intel"] = {"devices": ["Intel GPU"]}
    if sysname == "Darwin":
        gpus["apple"] = {"devices": [f"Apple {mach}"], "metal": mach == "arm64"}
    return gpus, silent


def detect(probe_encoders: bool = True, accel: str = "auto") -> dict:
    """Everything `rushes doctor` reports. Cheap except the optional live encoder probe (cached per ffmpeg build).
    ``accel`` is the profile's ``hardware.accel``: with ``cpu`` the Vulkan driver is not asked at all.
    ``not_known`` names the graphics programs that have given no answer in time (`Check`)."""
    from .compute import available_cores  # noqa: PLC0415

    sysname, mach = platform.system(), platform.machine()
    gpus, silent = graphics()
    vk = _VULKAN.ask() if accel != "cpu" and which("vulkaninfo") else ""
    if vk is None:
        silent.append("vulkaninfo")
        vk = ""
    vulkan = "deviceName" in vk

    ff = {"present": bool(which("ffmpeg"))}
    if ff["present"]:
        asks = (["-version"], ["-hide_banner", "-hwaccels"], ["-hide_banner", "-encoders"], ["-hide_banner", "-filters"])
        with ThreadPoolExecutor(len(asks), thread_name_prefix="rushes-ffmpeg") as pool:
            version, hw, enc, filters = pool.map(lambda ask: _cmd(["ffmpeg", *ask]), asks)
        ff["version"] = version.splitlines()[0] if version else "?"
        ff["hwaccels"] = [h for h in hw.split() if h not in ("Hardware", "acceleration", "methods:")]
        ff["encoders"] = _listed_encoders(enc)
        ff["filters"] = {f: bool(re.search(rf"\s{f}\s", filters)) for f in ("ass", "loudnorm", "ebur128", "libvmaf", "lut3d")}
        ff["working_encoders"] = working_encoders(ff["encoders"]) if probe_encoders else {}

    tools = {}
    for t in ("ffmpeg", "ffprobe", "whisper-cli", "auto-editor", "deep-filter", "gitleaks", "node", "npx", "ffmpeg-normalize"):
        tools[t] = find_deep_filter() if t == "deep-filter" else which(t)
    node_v = _cmd(["node", "--version"]).strip() if tools["node"] else ""
    py = {}
    for mod in ("faster_whisper", "onnxruntime", "mediapipe", "torch", "rapidocr", "googleapiclient", "anthropic", "pyloudnorm"):
        py[mod] = importlib.util.find_spec(mod) is not None
    ort = []
    if py["onnxruntime"]:
        try:
            import onnxruntime  # noqa: PLC0415

            ort = onnxruntime.get_available_providers()
        except Exception:  # noqa: BLE001
            ort = []
    ct2_cuda = 0
    if py["faster_whisper"] and os.getenv("RUSHES_DESKTOP") != "cpu":
        try:
            import ctranslate2  # noqa: PLC0415

            ct2_cuda = ctranslate2.get_cuda_device_count()
        except Exception:  # noqa: BLE001
            ct2_cuda = 0
    devices = gpu_devices()
    return {
        "gpu_devices": devices,
        "device_hints": device_hints(devices),
        "os": sysname,
        "machine": mach,
        "cpu_count": available_cores(),
        "cpu_name": cpu_name(),
        "gpus": gpus,
        "not_known": silent,
        "vulkan": vulkan,
        "vulkan_devices": vulkan_devices(vk),
        "vaapi_device": render_node(),
        "vaapi_vendor": render_node_vendor(),
        "ffmpeg": ff,
        "tools": tools,
        "node": node_v,
        "python": py,
        "onnxruntime_providers": ort,
        "ctranslate2_cuda_devices": ct2_cuda,
    }


# Every PyPI build of OpenCV installs the same top-level ``cv2`` package; with two of them the last one installed wins.
OPENCV_DISTRIBUTIONS = (
    "opencv-python",
    "opencv-python-headless",
    "opencv-contrib-python",
    "opencv-contrib-python-headless",
)


def opencv_distributions(names: Iterator[str] | list[str] | None = None) -> list[str]:
    """The OpenCV distributions installed in this environment (``names``: installed distribution names, for tests)."""
    if names is None:
        names = (dist.metadata["Name"] or "" for dist in importlib.metadata.distributions())
    found = {re.sub(r"[-_.]+", "-", name).lower() for name in names}
    return [name for name in OPENCV_DISTRIBUTIONS if name in found]


def opencv_conflict(dists: list[str]) -> str | None:
    """A doctor warning when more than one OpenCV distribution shares the ``cv2`` module, else None."""
    if len(dists) < 2:
        return None
    if os.getenv("RUSHES_DESKTOP"):
        return "Several OpenCV packages are installed. Reinstall the engine if video processing fails."
    keep = "opencv-python-headless" if "opencv-python-headless" in dists else dists[0]
    return (
        f"{len(dists)} OpenCV distributions are installed ({', '.join(dists)}) and all install the same cv2 module, so "
        "the one installed last wins (here, typically: mediapipe pulls opencv-contrib-python, rapidocr "
        "opencv-python-headless). Rushes uses core OpenCV only and works on any of them, but other code that needs a "
        "contrib module may not, and uninstalling one of them breaks cv2 for the rest; to repair cv2, run: "
        f"pip install --force-reinstall --no-deps {keep}"
    )


def decoder_args(accel: str, caps: dict) -> list[str]:
    """FFmpeg input arguments for a best-effort hardware decode, or ``[]`` for software.

    Thumbnail pre-selection is deliberately the only decision path that uses this helper: its low-resolution
    measurements are broad ranking signals, while the quality gates keep their existing software decode.  Callers
    must retry without these arguments when FFmpeg rejects the device or codec.
    """
    available = set((caps.get("ffmpeg") or {}).get("hwaccels") or [])
    requested = str(accel or "auto").lower()
    if requested in ("cpu", "none", "off"):
        return []
    if requested in ("auto", "cuda", "nvenc") and "cuda" in available and (caps.get("gpus") or {}).get("nvidia"):
        return ["-hwaccel", "cuda"]
    if requested in ("auto", "vaapi", "qsv") and "vaapi" in available:
        device = caps.get("vaapi_device")
        if device:
            return ["-hwaccel", "vaapi", "-hwaccel_device", str(device)]
    return []


# GPU device nodes the hardware encoders open: VAAPI / QSV through a DRM render node, NVENC through the NVIDIA nodes.
GPU_DEVICE_GLOBS: tuple[str, ...] = ("/dev/dri/renderD*", "/dev/nvidia*")
PROBE_TTL_S = 7 * 86400.0  # the encoder probe is redone at least weekly (drivers and groups change under it)
_wall = time.time  # the probe cache's clock (tests replace it)


def _dev_access(path: str) -> bool:
    return os.access(path, os.R_OK | os.W_OK)


def _group_ids() -> list[int]:
    try:
        return sorted(set(os.getgroups()) | {os.getegid()})
    except (OSError, AttributeError):  # not on Unix
        return []


def _is_char_device(path: str) -> bool:
    """A character device node (a GPU node), not a directory such as /dev/nvidia-caps or a stray file."""
    import stat  # noqa: PLC0415

    try:
        return stat.S_ISCHR(os.stat(path).st_mode)
    except OSError:
        return False


def _dev_group(path: str) -> tuple[str, int | None]:
    """The owning group of a device node: (name, gid); ("", None) when unknown."""
    try:
        gid = os.stat(path).st_gid
    except OSError:
        return "", None
    try:
        import grp  # noqa: PLC0415 - Unix only

        return grp.getgrgid(gid).gr_name, gid
    except (ImportError, KeyError):
        return str(gid), gid


def gpu_devices() -> list[dict]:
    """Each GPU device node (`GPU_DEVICE_GLOBS`) with whether this user may read and write it, its group and whether
    the user is in that group (by the process's group ids: a group added since login counts after the next login)."""
    import glob  # noqa: PLC0415

    groups = set(_group_ids())
    out = []
    for pattern in GPU_DEVICE_GLOBS:
        for path in sorted(glob.glob(pattern)):
            if not _is_char_device(path):
                continue
            name, gid = _dev_group(path)
            out.append({"path": path, "access": _dev_access(path), "group": name, "gid": gid, "in_group": gid in groups})
    return out


def device_hints(devices: list[dict]) -> list[str]:
    """Why a hardware encoder cannot work although its device exists: one line per node this user cannot open."""
    hints = []
    for d in devices:
        if d["access"]:
            continue
        what = "NVENC" if Path(d["path"]).name.startswith("nvidia") else "VAAPI / QSV"
        if d["group"] and d["gid"] not in (0, None) and not d["in_group"]:  # never suggest joining root
            hints.append(
                f"{what} unavailable: {d['path']} is not accessible (not in group {d['group']}): "
                f"sudo usermod -aG {d['group']} $USER, then log out and back in"
            )
        else:
            hints.append(f"{what} unavailable: {d['path']} is not accessible; check its permissions (ls -l {d['path']})")
    return hints


def _probe_key(ver: list[str], listed: list[str]) -> str:
    """What the encoder probe result depends on: the ffmpeg build, the listed encoders, the render node, which GPU
    device nodes this user can open, and the user's groups."""
    devs = [[d["path"], d["access"]] for d in gpu_devices()]
    return json.dumps([ver, listed, render_node(), devs, _group_ids()])


def _listed_encoders(output: str) -> list[str]:
    all_enc = {e for accel in ENCODERS.values() for e in accel.values()}
    return sorted(e for e in all_enc if re.search(rf"\s{e}\s", output))


def _encoder_works(enc: str) -> bool:
    """A 0.2 s test encode with ``enc``."""
    accel = next(a for a, m in ENCODERS.items() if enc in m.values())
    pre, vf, _ = encoder_args(accel, enc)
    source = ["-f", "lavfi", "-i", "testsrc2=s=256x144:d=0.2:r=30", "-vf", ",".join(["format=yuv420p"] + vf)]
    cmd = ["ffmpeg", "-v", "error", *pre, *source, "-c:v", enc, "-f", "null", "-"]
    try:
        return procs.run_group(cmd, timeout=30, encoding="utf-8", errors="replace").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


_PROBING = threading.Lock()


def working_encoders(listed: list[str] | None = None) -> dict[str, bool]:
    """Probe each listed hardware encoder with a 0.2 s test encode (listing != working). Cached per ffmpeg build, GPU
    device access and group ids (`_probe_key`), for at most `PROBE_TTL_S`. Two callers at once share one probe. The
    encoders of one kind of device are tried one after the other, and the kinds side by side: starting ffmpeg a dozen
    times in a row takes most of a minute on a computer whose virus scanner reads it for the first time."""
    if listed is None:  # the worker needs only ffmpeg, even while the graphics driver is still being checked
        if not which("ffmpeg"):
            return {}
        listed = _listed_encoders(_cmd(["ffmpeg", "-hide_banner", "-encoders"]))
    with _PROBING:
        ver = _cmd(["ffmpeg", "-version"]).splitlines()[:1]
        key = _probe_key(ver, listed)
        cf = encoder_probe_file()
        try:
            c = json.loads(cf.read_text(encoding="utf-8"))
            saved = c.get("saved_at")
            fresh = isinstance(saved, (int, float)) and 0 <= _wall() - saved < PROBE_TTL_S
            if c.get("key") == key and fresh:
                return c["result"]
        except (OSError, ValueError, AttributeError):
            pass
        kinds = [[e for e in listed if e in m.values()] for m in ENCODERS.values()]
        with ThreadPoolExecutor(len(kinds), thread_name_prefix="rushes-encoders") as pool:
            works = {}
            for some in pool.map(lambda kind: {e: _encoder_works(e) for e in kind}, kinds):
                works |= some
        res = {e: works[e] for e in listed}
        try:
            cf.parent.mkdir(parents=True, exist_ok=True)
            cf.write_text(json.dumps({"key": key, "saved_at": _wall(), "result": res}), encoding="utf-8")
        except OSError:
            pass
        return res


def encoder_args(accel: str, enc: str, quality: int = 20) -> tuple[list[str], list[str], list[str]]:
    """(args before -i, filters to append to the video chain, codec args) for an encoder."""
    if accel == "vaapi":
        return (
            ["-vaapi_device", render_node() or "/dev/dri/renderD128"],
            ["format=nv12", "hwupload"],
            ["-c:v", enc, "-qp", str(quality)],
        )
    if accel == "cuda":
        return [], [], ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", str(quality), "-b:v", "0"]
    if accel == "qsv":
        return [], [], ["-c:v", enc, "-global_quality", str(quality)]
    if accel == "videotoolbox":
        return [], [], ["-c:v", enc, "-q:v", str(max(1, 100 - quality * 2))]
    if accel == "amf":
        return [], [], ["-c:v", enc, "-rc", "cqp", "-qp_i", str(quality), "-qp_p", str(quality)]
    if enc == "libsvtav1":
        return [], [], ["-c:v", enc, "-crf", str(quality + 10), "-preset", "8"]
    return [], [], ["-c:v", enc, "-crf", str(quality), "-preset", "medium", "-pix_fmt", "yuv420p"]


@dataclass(frozen=True)
class EncoderChoice:
    """One video encoder with its ffmpeg arguments: the delivery encode (lossy, hardware or CPU) or the mezzanine."""

    accel: str
    encoder: str
    pre: tuple[str, ...] = ()  # before the first -i (e.g. -vaapi_device)
    vf_tail: tuple[str, ...] = ()  # appended to the video filter chain (e.g. format=nv12,hwupload)
    cargs: tuple[str, ...] = ()  # codec arguments, starting with -c:v
    lossless: bool = False
    pix_fmt: str | None = None

    @classmethod
    def delivery(cls, accel: str, enc: str, quality: int = 20) -> "EncoderChoice":
        pre, tail, cargs = encoder_args(accel, enc, quality)
        return cls(accel, enc, tuple(pre), tuple(tail), tuple(cargs))


MEZZANINE_CODECS = ("ffv1", "prores")


def mezzanine_encoder(kind: str = "ffv1", pix_fmt: str = "yuv420p") -> EncoderChoice:
    """Lossless FFV1 (intra-only, sliced, CRC-checked) or, when asked, ProRes 422 HQ (near-lossless, one more generation)."""
    if kind == "prores":
        return EncoderChoice(
            "cpu", "prores_ks", cargs=("-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0"), pix_fmt="yuv422p10le"
        )
    if kind != "ffv1":
        raise ValueError(f"unknown mezzanine codec {kind!r} (known: {', '.join(MEZZANINE_CODECS)})")
    cargs = ("-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "4", "-slicecrc", "1")
    return EncoderChoice("cpu", "ffv1", cargs=cargs, lossless=True, pix_fmt=pix_fmt)


def mezzanine_pix_fmt(source_pix_fmt: str | None) -> str:
    """yuv420p, or the source's own pixel format when it carries more than 8 bits (10-bit footage stays 10-bit)."""
    f = source_pix_fmt or ""
    return f if re.search(r"(9|10|12|14|16)(le|be)$", f) else "yuv420p"


def pick_encoder(pref: str, codec: str = "h264", caps: dict | None = None) -> tuple[str, str]:
    """(accel, encoder) for `[hardware] accel` + `[render] codec`. auto = first working GPU encoder, else CPU."""
    caps = caps if caps is not None else detect()
    working = caps.get("ffmpeg", {}).get("working_encoders", {})
    order = STAGE_BACKENDS["render"]["encode"] if pref == "auto" else [pref, "cpu"]
    for accel in order:
        enc = ENCODERS.get(accel, {}).get(codec)
        if not enc:
            continue
        if accel == "cpu" or working.get(enc):
            return accel, enc
    return "cpu", ENCODERS["cpu"].get(codec, "libx264")


ENCODES = ["auto", "cpu", "cuda", "vaapi", "qsv", "amf", "videotoolbox"]  # hardware.encode values
WHERE = ("auto", "cpu", "gpu", "remote")  # hardware.where.<stage> values
WHERE_STAGES = ("transcribe", "analyze", "matte", "skin", "bokeh", "thumbnails", "render")  # stages a device can be chosen for


def where_value(key: str, where: str, value: object) -> object:
    """``hardware.accel`` or ``hardware.remote`` (``key``, its profile ``value``) for a stage whose
    ``hardware.where.<stage>`` is ``where``. ``remote`` never overrides ``hardware.remote = "off"``: media goes to a
    worker only when the user's own profile allows one (the stage says it, `where_problem`)."""
    if where == "cpu":
        return {"hardware.accel": "cpu", "hardware.remote": "off"}[key]
    if where == "gpu":
        return "off" if key == "hardware.remote" else ("auto" if value == "cpu" else value)
    if where == "remote" and key == "hardware.remote":
        return "off" if value == "off" else "on"
    return value


def where_problem(where: str, remote: object, backends: tuple[str, ...]) -> str | None:
    """Why the device chosen for a stage (``hardware.where.<stage>``) is not what runs it, or None. ``remote`` is the
    profile's own ``hardware.remote``, ``backends`` the stage engine's chosen order."""
    if where == "remote" and remote == "off":
        return "the remote worker was chosen for it, but hardware.remote = off keeps every stage on this computer"
    if where == "gpu" and not any(b != "cpu" and not b.startswith("remote:") for b in backends):
        return "this computer's GPU was chosen for it, but its engine can use no GPU here"
    return None


def delivery_encoder(encode: str, accel: str, codec: str = "h264", caps: dict | None = None) -> tuple[str, str]:
    """(accel, encoder) for the delivery encode: ``hardware.encode`` apart from ``hardware.accel`` (ADR 0020, finding
    23). A named encoder is used when it works (else CPU, like `pick_encoder`). ``auto`` takes the best *working* local
    encoder from the probe cache whatever ``accel`` says; an encoder-only ``accel`` (vaapi, qsv, amf, videotoolbox: the
    hardware profiles) is tried first, a model backend (cuda for a remote worker) is not a wish for its encoder."""
    if encode and encode != "auto":
        got = pick_encoder(encode, codec, caps)
        if got[0] != encode:
            from .util import log  # noqa: PLC0415

            log(f"hardware.encode = {encode}: its {codec} encoder failed this machine's probe; encoding with {got[1]}")
        return got
    caps = caps if caps is not None else detect()
    working = caps.get("ffmpeg", {}).get("working_encoders", {})
    order = list(STAGE_BACKENDS["render"]["encode"])
    if accel in ENCODER_ACCELS and accel in ENCODERS:
        order = [accel, *[a for a in order if a != accel]]
    for a in order:
        enc = ENCODERS.get(a, {}).get(codec)
        if enc and (a == "cpu" or working.get(enc)):
            return a, enc
    return "cpu", ENCODERS["cpu"].get(codec, "libx264")


def ort_providers(pref: str, caps: dict | None = None) -> list[str]:
    caps = caps if caps is not None else detect(probe_encoders=False)
    order = STAGE_BACKENDS["picture"]["onnx"] if pref == "auto" else [pref, "cpu"]
    return ort_provider_names(order, caps.get("onnxruntime_providers", []))


def asr_device(pref: str, caps: dict | None = None) -> tuple[str, str]:
    """(device, compute_type) for faster-whisper."""
    caps = caps if caps is not None else detect(probe_encoders=False)
    if pref in ("auto", "cuda") and caps.get("ctranslate2_cuda_devices", 0) > 0:
        return "cuda", "float16"
    if pref == "cuda":
        log("hardware: CUDA requested for faster-whisper but no CUDA device is visible; using CPU")
    return "cpu", "int8"


def suggest_profile(caps: dict) -> str:
    g = caps.get("gpus", {})
    if "nvidia" in g:
        return "nvidia"
    if "apple" in g:
        return "apple"
    if "amd" in g:
        return "amd"
    if "intel" in g:
        return "intel"
    return "cpu"


# --- memory-aware workers, ONNX sessions, per-stage plan (DESIGN 8.7, 13) ---------------------------------------


def _read_int(path: str) -> int | None:
    try:
        txt = Path(path).read_text(encoding="utf-8").strip()
        return int(txt) if txt.isdigit() else None
    except (OSError, ValueError):
        return None


def cgroup_limit_gb(proc_cgroup: str | None = None, root: str | None = None) -> tuple[float, str] | None:
    """The memory limit of this process's cgroup v2 in GB and the file it comes from, or None (no limit, not Linux,
    no cgroup v2): the path from ``proc_cgroup`` (``/proc/self/cgroup``, its ``0::<path>`` line), then ``memory.max``
    and ``memory.high`` at that path under ``root`` (``/sys/fs/cgroup``) and at every parent up to ``root``, the
    lowest value that is not ``max``. Under cgroup v1, ``memory/<path>/memory.limit_in_bytes`` for the process's own
    ``N:memory:<path>`` line and its parents counts too."""
    proc_cgroup = proc_cgroup or PROC_CGROUP
    base = Path(root or CGROUP_ROOT)
    rel, rel_v1 = "", ""
    try:
        for line in Path(proc_cgroup).read_text(encoding="utf-8").splitlines():
            if line.startswith("0::"):
                rel = line[3:].strip()
            parts_v1 = line.split(":", 2)
            if len(parts_v1) == 3 and "memory" in parts_v1[1].split(","):
                rel_v1 = parts_v1[2].strip()
    except OSError:
        rel, rel_v1 = "", ""
    parts = [p for p in rel.split("/") if p and p not in (".", "..")]
    found: list[tuple[int, str]] = []
    for depth in range(len(parts), -1, -1):
        d = base.joinpath(*parts[:depth])
        for name in ("memory.max", "memory.high"):
            v = _read_int(str(d / name))
            if v:
                found.append((v, str(d / name)))
    v1_parts = [p for p in rel_v1.split("/") if p and p not in (".", "..")]
    for depth in range(len(v1_parts), -1, -1):  # cgroup v1: the process's own memory cgroup, then its parents
        v1 = base.joinpath("memory", *v1_parts[:depth], "memory.limit_in_bytes")
        v = _read_int(str(v1))
        if v and v < 1 << 60:  # v1 reports "no limit" as a huge number
            found.append((v, str(v1)))
    if not found:
        return None
    v, where = min(found)
    return v / 1024**3, where


PROC_CGROUP = "/proc/self/cgroup"
CGROUP_ROOT = "/sys/fs/cgroup"
PROC_MEMINFO = "/proc/meminfo"


def mem_headroom_bytes(meminfo: str | None = None, proc_cgroup: str | None = None, root: str | None = None) -> int:
    """Memory this process could still take now, in bytes: ``MemAvailable`` (``/proc/meminfo``), lowered to its
    cgroup's headroom (the limit `cgroup_limit_gb` finds minus ``memory.current``, or ``memory.usage_in_bytes`` under
    cgroup v1) when that is less. File cache the kernel drops on demand (``inactive_file`` of ``memory.stat``) counts
    as free there, as it does in ``MemAvailable``: a run that wrote gigabytes of pieces has not used up its memory.
    Without ``/proc/meminfo`` (not Linux): half the RAM it may use."""
    avail: int | None = None
    try:
        for line in Path(meminfo or PROC_MEMINFO).read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                avail = int(line.split()[1]) * 1024
                break
    except (OSError, ValueError, IndexError):
        avail = None
    if avail is None:
        return int(0.5 * total_ram_gb(root) * 1024**3)
    lim = cgroup_limit_gb(proc_cgroup, root)
    if lim is not None:
        where = Path(lim[1])
        limit = _read_int(str(where)) or int(lim[0] * 1024**3)
        used = _read_int(str(where.parent / "memory.current")) or _read_int(str(where.parent / "memory.usage_in_bytes"))
        held = max(0, (used or 0) - _idle_file_cache(where.parent / "memory.stat"))
        avail = min(avail, max(0, limit - held))
    return avail


def free_memory_bytes() -> int:
    """Memory that is free right now, in bytes, on every system: `mem_headroom_bytes` on Linux; what Windows calls
    available; on macOS the pages that are free or given back on demand (inactive ones that only mirror a file). Where it cannot be read, `mem_headroom_bytes`."""
    sysname = platform.system()
    free = None
    if sysname == "Windows":
        free = _windows_memory()[1]
    elif sysname == "Darwin":
        vm = _cmd(["vm_stat"])
        page = re.search(r"page size of (\d+) bytes", vm)
        kinds = ("Pages free", "Pages speculative", "Pages inactive", "File-backed pages")
        n = [int(m[1]) if (m := re.search(rf"{kind}:\s*(\d+)", vm)) else 0 for kind in kinds]
        if page and n[0]:
            free = int(page[1]) * (n[0] + n[1] + min(n[2], n[3]))
    return free if free else mem_headroom_bytes()


def _windows_memory() -> tuple[int, int]:
    """``(all, available)`` bytes of RAM (Windows; zeros when the call fails)."""
    import ctypes  # noqa: PLC0415

    class _Mem(ctypes.Structure):
        _fields_ = [  # noqa: RUF012
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    st = _Mem()
    st.dwLength = ctypes.sizeof(_Mem)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
        return 0, 0
    return int(st.ullTotalPhys), int(st.ullAvailPhys)


def rss_mb(pids: list[int], proc: str = "/proc") -> float:
    """The memory these processes hold now, in MB (10^6 bytes); 0 for one that is gone, and on Windows (what they
    will take then counts in full)."""
    kb = 0
    if platform.system() == "Darwin":
        found = _cmd(["ps", "-o", "rss=", "-p", ",".join(map(str, pids))]) if pids else ""
        return sum(int(x) for x in found.split() if x.isdigit()) * 1024 / 1e6
    for pid in pids:
        try:
            for line in Path(proc, str(pid), "status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    kb += int(line.split()[1])
                    break
        except (OSError, ValueError, IndexError):
            continue
    return kb * 1024 / 1e6


def _idle_file_cache(stat: Path) -> int:
    """``inactive_file`` bytes of a cgroup's ``memory.stat`` (0 when unreadable)."""
    try:
        rows = dict(line.split(maxsplit=1) for line in stat.read_text(encoding="utf-8").splitlines() if " " in line)
        return max(0, int(rows.get("total_inactive_file", rows.get("inactive_file", 0))))
    except (OSError, ValueError):
        return 0


def total_ram_gb(cgroup_root: str | None = None) -> float:
    """RAM this process may use in GB: physical RAM, capped by its cgroup's limit (`cgroup_limit_gb`); 8 GB, logged,
    when unknown."""
    return memory_source(cgroup_root)[0]


def memory_source(cgroup_root: str | None = None) -> tuple[float, str]:
    """``(GB, where it comes from)``: ``"host RAM"`` or ``"cgroup <file>"`` when the cgroup limit is lower."""
    sysname = platform.system()
    host: float | None = None
    try:
        if sysname == "Windows":
            total = _windows_memory()[0]
            host = total / 1024**3 if total else None
        elif sysname == "Darwin":
            out = _cmd(["sysctl", "-n", "hw.memsize"]).strip()
            host = int(out) / 1024**3 if out.isdigit() else None
        else:
            host = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    except (OSError, ValueError, AttributeError):
        host = None
    if host is None:
        log("hardware: could not detect physical RAM; assuming 8 GB (set hardware.max_memory_gb to override)")
        host = 8.0
    if sysname == "Linux":
        lim = cgroup_limit_gb(None, cgroup_root)
        if lim is not None and lim[0] < host:
            return lim[0], f"cgroup {lim[1]}"
    return host, "host RAM"


def max_memory_gb(configured: float | None = 0, total_gb: float | None = None) -> float:
    """`hardware.max_memory_gb`; 0 or unset means 60 % of the RAM this process may use (`total_ram_gb`: physical RAM,
    or its cgroup's ``memory.max`` / ``memory.high`` when lower)."""
    if configured and configured > 0:
        return float(configured)
    return 0.6 * (total_gb if total_gb is not None else total_ram_gb())


def workers_for(mem_gb: float, max_memory_gb: float, cpu_count: int) -> int:
    """clamp(floor(max_memory_gb / mem_gb), 1, cpu_count): never zero, never more than the CPUs."""
    cpus = max(1, int(cpu_count))
    if mem_gb <= 0:
        return cpus
    fit = max_memory_gb // mem_gb
    return max(1, cpus if fit >= cpus else int(fit))


# model backend -> ONNX Runtime execution providers, best first (the one place this mapping lives; mps is torch only)
BACKEND_PROVIDERS: dict[str, tuple[str, ...]] = {
    "cuda": ("CUDAExecutionProvider",),
    "rocm": ("MIGraphXExecutionProvider", "ROCMExecutionProvider"),
    "coreml": ("CoreMLExecutionProvider",),
    "directml": ("DmlExecutionProvider",),
    "webgpu": ("WebGpuExecutionProvider",),  # any graphics card with Vulkan, Direct3D 12 or Metal (onnxruntime-webgpu)
    "openvino": ("OpenVINOExecutionProvider",),
    "mps": (),
    "cpu": ("CPUExecutionProvider",),
}
assert set(BACKEND_PROVIDERS) == set(MODEL_BACKENDS)


def ort_backend_available(backend: str) -> bool:
    """onnxruntime is installed and offers an execution provider for ``backend`` (CPU: always)."""
    if importlib.util.find_spec("onnxruntime") is None:
        return False
    b = model_backend(backend)
    if b == "cpu":
        return True
    if b == "webgpu" and not _own_graphics():
        return False
    import onnxruntime as ort  # noqa: PLC0415

    return bool(set(BACKEND_PROVIDERS.get(b, ())) & set(ort.get_available_providers()))


def _own_graphics() -> bool:
    """WebGPU has a graphics card to run on. Without one that this user may open, Linux offers Vulkan drawn by the processor,
    which is slower than the processor by itself."""
    if platform.system() != "Linux":
        return True
    return any(os.access(p, os.R_OK | os.W_OK) for p in Path("/dev/dri").glob("renderD*"))


def ort_provider_names(backends: list[str], available: list[str]) -> list[str]:
    """Map backends to execution providers; drop unavailable ones (logged); CPU is always last."""
    out: list[str] = []
    for b in backends:
        names = BACKEND_PROVIDERS.get(model_backend(b), (b,))  # a full provider name passes through
        got = [n for n in names if n in available and n != "CPUExecutionProvider"]
        if not got and b != "cpu" and not b.endswith("ExecutionProvider"):
            log(f"hardware: onnxruntime has no provider for backend {b}; dropped")
        out += [n for n in got if n not in out]
    return out + ["CPUExecutionProvider"]


def _env_share(default: float = 0.05) -> float:
    try:
        v = float(os.environ.get("RUSHES_ORT_MAX_CPU_SHARE") or default)
    except ValueError:
        v = default
    return min(1.0, max(0.0, v))


class _CpuShareGuard:
    """A GPU onnxruntime session whose second run (past warm-up) is profiled: onnxruntime can list the GPU provider
    first and still place nodes it cannot run there on the CPU. Their names and share of that run's time are logged;
    above ``RUSHES_ORT_MAX_CPU_SHARE`` (default 0.05) the session is ``unavailable`` (``RUSHES_ORT_CPU_NODES=1``: no
    limit), and with every node on the CPU it always is. Everything else is the session's own."""

    CHECK_RUN = 2

    def __init__(self, sess, model: str, gpu: list[str], share: float = 0.05) -> None:  # noqa: ANN001
        self._sess, self._model, self._gpu, self._share = sess, model, gpu, share
        self._runs = 0

    def __getattr__(self, k: str):  # noqa: ANN204
        return getattr(self._sess, k)

    def __del__(self) -> None:
        if self._runs < self.CHECK_RUN:  # never checked: stop profiling and drop the file it wrote
            with contextlib.suppress(Exception):
                Path(self._sess.end_profiling()).unlink(missing_ok=True)

    def run(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        out = self._sess.run(*a, **k)
        self._after_run()
        return out

    def run_with_iobinding(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        """Keep the GPU-node guard active when an engine uses ONNX Runtime I/O binding."""
        out = self._sess.run_with_iobinding(*a, **k)
        self._after_run()
        return out

    def _after_run(self) -> None:
        self._runs += 1
        if self._runs == self.CHECK_RUN:
            self._check()

    def _check(self) -> None:
        from .engines.ports import EngineError  # noqa: PLC0415 - engines import hardware

        try:
            path = Path(self._sess.end_profiling())
            events = json.loads(path.read_text(encoding="utf-8"))
            path.unlink(missing_ok=True)
        except (OSError, ValueError, AttributeError) as e:
            log(f"hardware: could not read the onnxruntime profile of {self._model}: {e}")
            return
        runs = [e for e in events if e.get("cat") == "Session" and e.get("name") == "model_run"]
        if not runs:
            return
        last = runs[-1]
        t0, t1 = last["ts"], last["ts"] + last["dur"]
        nodes = [
            e for e in events
            if e.get("cat") == "Node" and t0 <= e.get("ts", -1) <= t1 and "provider" in (e.get("args") or {})
        ]  # fmt: skip
        cpu = [e for e in nodes if e["args"]["provider"] == "CPUExecutionProvider"]
        if not cpu:
            return
        share = sum(e.get("dur", 0) for e in cpu) / max(1, last["dur"])
        cpu.sort(key=lambda e: -e.get("dur", 0))
        names = ", ".join(str(e["name"]).removesuffix("_kernel_time") for e in cpu[:12])
        more = f" and {len(cpu) - 12} more" if len(cpu) > 12 else ""
        what = f"{len(cpu)} of {len(nodes)} nodes of {self._model} ran on the CPU, {100 * share:.1f} % of a run: {names}{more}"
        log(f"hardware: {what}")
        if len(cpu) == len(nodes):
            raise EngineError("unavailable", f"onnxruntime ran every node of {self._model} on the CPU, not on {', '.join(self._gpu)}",
                              fix="install the GPU runtime the provider needs (e.g. onnxruntime-gpu[cuda,cudnn]), or set "
                              'hardware.accel = "cpu"')  # fmt: skip
        limit = _env_share(self._share)
        nolimit = os.environ.get("RUSHES_ORT_CPU_NODES", "") in ("1", "true", "yes")
        if not nolimit and share > limit:
            raise EngineError(
                "unavailable",
                f"{what} (more than {100 * limit:g} %)",
                fix="use a GPU runtime that supports these operators, raise RUSHES_ORT_MAX_CPU_SHARE, or set "
                "RUSHES_ORT_CPU_NODES=1 for no limit",
            )


CUDA_ARENA_RESERVE_MIB = 1536
CUDA_ARENA_MIN_MIB = 1024


def cuda_arena_limit_mib(memory: tuple[int, int] | dict | None) -> int | None:
    """Bound an ORT CUDA arena below currently free VRAM, retaining 1.5 GiB for the desktop and driver.

    A caller with only total memory gets the conservative 80% fallback. The minimum is one GiB because ORT cannot
    usefully load these vision models below that; process isolation remains the hard cleanup boundary.
    """
    if memory is None:
        return None
    if isinstance(memory, dict):
        free, total = memory.get("free_mib"), memory.get("total_mib")
    else:
        free, total = memory
    if isinstance(free, (int, float)) and free > 0:
        return max(CUDA_ARENA_MIN_MIB, int(free) - CUDA_ARENA_RESERVE_MIB)
    if isinstance(total, (int, float)) and total > 0:
        return max(CUDA_ARENA_MIN_MIB, int(float(total) * 0.8))
    return None


class _ArenaShrinkSession:
    """Add ORT's CUDA arena-shrink request to every run, falling back once if this ORT build lacks it.

    With ``kSameAsRequested`` a shrink gives all of a run's memory back to the driver, and the next run allocates it
    again: 48 of 225 ms a frame for BiRefNet on an RTX 5080. A caller that knows more calls follow at once says so
    before each one (`hold_arena`); its last call then releases the memory."""

    _warned = False

    def __init__(self, sess) -> None:  # noqa: ANN001
        self._sess = sess
        self._enabled = True
        self._hold = False

    def hold_arena(self, more: bool) -> None:
        """Keep the memory of the next run for the one after it (``more``), or give it back as usual."""
        self._hold = more

    def __getattr__(self, name: str):  # noqa: ANN204
        return getattr(self._sess, name)

    def _options(self):  # noqa: ANN202
        import onnxruntime as ort  # noqa: PLC0415

        opts = ort.RunOptions()
        opts.add_run_config_entry("memory.enable_memory_arena_shrinkage", "gpu:0")
        return opts

    def _unsupported(self, e: Exception) -> None:
        self._enabled = False
        if not type(self)._warned:
            type(self)._warned = True
            log(f"hardware: onnxruntime arena shrinkage is unavailable; continuing without it ({type(e).__name__}: {e})")

    def run(self, outputs, inputs, run_options=None):  # noqa: ANN001, ANN201
        if run_options is not None:
            return self._sess.run(outputs, inputs, run_options)
        if self._hold or not self._enabled:
            return self._sess.run(outputs, inputs)
        try:
            return self._sess.run(outputs, inputs, self._options())
        except Exception as e:  # noqa: BLE001 - older ORT builds reject this optional run entry
            if not isinstance(e, (AttributeError, TypeError)) and not any(
                text in str(e).lower() for text in ("arena_shrink", "arena shrink", "run config", "run option")
            ):
                raise
            self._unsupported(e)
            return self._sess.run(outputs, inputs)

    def run_with_iobinding(self, binding, run_options=None):  # noqa: ANN001, ANN201
        if run_options is not None:
            return self._sess.run_with_iobinding(binding, run_options)
        if self._hold or not self._enabled:
            return self._sess.run_with_iobinding(binding)
        try:
            return self._sess.run_with_iobinding(binding, self._options())
        except Exception as e:  # noqa: BLE001
            if not isinstance(e, (AttributeError, TypeError)) and not any(
                text in str(e).lower() for text in ("arena_shrink", "arena shrink", "run config", "run option")
            ):
                raise
            self._unsupported(e)
            return self._sess.run_with_iobinding(binding)


def _provider_error_reason(error: BaseException) -> str:
    """A short runtime reason safe to send off this machine."""
    text = " ".join(str(error).split())
    home = str(Path.home())
    if home:
        text = re.sub(re.escape(home), "<home>", text, flags=re.IGNORECASE)
    text = re.sub(r"(?i)([A-Z]:[\\/](?:Users|Documents and Settings)[\\/])[^\\/\s:;]+", r"\1<user>", text)
    text = re.sub(r"/(?:home|Users)/[^/\s:;]+", "/<home>", text)
    return text[:300]


@functools.cache
def _preload_cuda() -> None:
    """Use the NVIDIA wheels beside the managed GPU runtime before the first CUDA session."""
    import onnxruntime as ort  # noqa: PLC0415

    ort.preload_dlls(directory="")


def ort_session(
    model: Path,
    providers: list[str],
    *,
    low_memory: bool = False,
    threads: int = 0,
    graph_optimization: str | None = None,
    provider_options: dict[str, dict[str, object]] | None = None,
    prepend_providers: list[str] | None = None,
    graph: bytes | None = None,
    cpu_share: float = 0.05,
):  # noqa: ANN201
    """An ONNX Runtime session with the CPU memory arena disabled (about 0.4 GB saved per worker).

    ``low_memory`` (big vision models such as BiRefNet): no memory pattern pre-planning and no graph optimisation
    (fused graphs keep larger intermediates alive; measured on BiRefNet portrait at 1024 px on CPU: peak 8.2 GB with
    full optimisation, 7.6 GB without, about 15 % slower), one inter-op thread. ``threads`` caps intra-op threads
    (0 = onnxruntime's default). ``graph`` is the model to load instead of the file, changed for the backend.
    ``cpu_share`` is how much of a run may stay on the processor for this model.

    When a GPU backend is asked for, the session must really run on one of its providers: onnxruntime silently builds a
    CPU session when the provider is not compiled in or its libraries (CUDA, cuDNN) fail to load, and that is raised
    as ``EngineError("unavailable")`` so the engine falls back to its next backend explicitly, with the fallback
    recorded, instead of reporting a CPU run as a GPU one. A GPU session also checks where its nodes ran
    (`_CpuShareGuard`): a few on the CPU are logged by name, too much CPU time (``RUSHES_ORT_MAX_CPU_SHARE``) or every
    node on the CPU is ``unavailable``."""
    import tempfile  # noqa: PLC0415

    import onnxruntime as ort  # noqa: PLC0415 - optional extra

    if os.environ.get("ORT_DISABLE_TELEMETRY") == "1":
        # the variable stops the 1DS uploader only; a Windows build with the older TraceLogging backend needs the call
        getattr(ort, "disable_telemetry_events", lambda: None)()
    if os.getenv("RUSHES_DESKTOP") == "cuda" and ("cuda" in providers or "CUDAExecutionProvider" in providers):
        _preload_cuda()
    opts = ort.SessionOptions()
    opts.enable_cpu_mem_arena = False
    if low_memory:
        opts.enable_mem_pattern = False
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        opts.inter_op_num_threads = 1
    if graph_optimization == "all":
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    elif graph_optimization not in (None, "disabled"):
        raise ValueError(f"unknown ONNX Runtime graph optimization {graph_optimization!r}")
    if threads > 0:
        opts.intra_op_num_threads = int(threads)
    available = ort.get_available_providers()
    names = [n for n in (prepend_providers or []) if n in available]
    names += [n for n in ort_provider_names(providers, available) if n not in names]
    if "DmlExecutionProvider" in names:  # DirectML runs without memory pattern (execution stays sequential)
        opts.enable_mem_pattern = False
    gpu = [n for n in names if n != "CPUExecutionProvider"]
    wanted = [b for b in providers if model_backend(b) != "cpu" and b != "CPUExecutionProvider"]
    if wanted and gpu:  # profile the first runs to see where the nodes went (`_CpuShareGuard`)
        opts.enable_profiling = True
        opts.profile_file_prefix = str(Path(tempfile.gettempdir()) / f"rushes-ort-{os.getpid()}-{Path(model).stem}")
    kwargs: dict[str, object] = {"sess_options": opts, "providers": names}
    effective_options = {name: dict(opts) for name, opts in (provider_options or {}).items()}
    if "CUDAExecutionProvider" in names:
        cuda = effective_options.setdefault("CUDAExecutionProvider", {})
        cuda.setdefault("arena_extend_strategy", "kSameAsRequested")
        cuda.setdefault("cudnn_conv_use_max_workspace", "0")
        limit = cuda_arena_limit_mib(gpu_memory_mib("cuda"))
        if limit is not None:
            cuda.setdefault("gpu_mem_limit", str(limit * (1 << 20)))
    if "WebGpuExecutionProvider" in names:  # with two graphics cards, the fast one
        effective_options.setdefault("WebGpuExecutionProvider", {}).setdefault("powerPreference", "high-performance")
    if effective_options:
        kwargs["provider_options"] = [effective_options.get(name, {}) for name in names]
    try:
        sess = ort.InferenceSession(graph or str(model), **kwargs)
    except TypeError as e:
        if "provider_options" not in str(e) or "provider_options" not in kwargs:
            raise
        # Compatibility with old/minimal ORT bindings; the disposable worker child remains the hard memory boundary.
        log("hardware: this onnxruntime build does not accept CUDA provider memory options")
        kwargs.pop("provider_options")
        sess = ort.InferenceSession(graph or str(model), **kwargs)
    if wanted:
        active = list(sess.get_providers() or [])
        if not active or active[0] not in gpu:
            from .engines.ports import ProviderCreationError  # noqa: PLC0415 - engines import hardware

            asked = ", ".join(gpu) or f"a provider for {', '.join(wanted)}"
            reason = ""
            add_config = getattr(opts, "add_session_config_entry", None)
            if callable(add_config) and gpu:
                del sess
                try:
                    add_config("session.disable_cpu_ep_fallback", "1")
                    # the CPU named in the list contradicts that option: the answer would be about the options, not the GPU
                    keep = [i for i, n in enumerate(names) if n != "CPUExecutionProvider"]
                    alone = {**kwargs, "providers": [names[i] for i in keep]}
                    if "provider_options" in kwargs:
                        alone["provider_options"] = [kwargs["provider_options"][i] for i in keep]
                    diagnostic = ort.InferenceSession(graph or str(model), **alone)
                    del diagnostic
                except Exception as error:  # noqa: BLE001 - this is the provider's own diagnostic
                    reason = _provider_error_reason(error)
            raise ProviderCreationError(
                "unavailable",
                f"onnxruntime runs {model.name} on {active[0] if active else 'nothing'} instead of {asked}"
                + (f"; provider error: {reason}" if reason else ""),
                fix="install the GPU runtime the provider needs (e.g. onnxruntime-gpu[cuda,cudnn]), or set "
                'hardware.accel = "cpu"',
            )
        if "CUDAExecutionProvider" in names:
            sess = _ArenaShrinkSession(sess)
        return _CpuShareGuard(sess, model.name, gpu, cpu_share)
    return sess


# Environment variables that choose which GPUs a runtime sees; ONNX Runtime uses the first visible one (device 0).
_VISIBLE_DEVICES = {"cuda": ("CUDA_VISIBLE_DEVICES",), "rocm": ("HIP_VISIBLE_DEVICES", "ROCR_VISIBLE_DEVICES")}


def ort_device(backend: str) -> str:
    """The GPU an ONNX Runtime session on ``backend`` runs on, as ``nvidia-smi -i`` / ``rocm-smi -d`` take it.

    `ort_session` sets no ``device_id``, so ONNX Runtime uses device 0 of the visible devices: the first entry of
    ``CUDA_VISIBLE_DEVICES`` (``HIP_VISIBLE_DEVICES`` / ``ROCR_VISIBLE_DEVICES`` on ROCm) when set, else device 0. The
    vendor tools number devices in PCI bus order; CUDA does too with ``CUDA_DEVICE_ORDER=PCI_BUS_ID`` (on a machine with
    two different GPUs, set it so both agree)."""
    for var in _VISIBLE_DEVICES.get(model_backend(backend), ()):
        first = (os.environ.get(var) or "").split(",")[0].strip()
        if first:
            return first
    return "0"


# backend -> GB (None = unknown) that `gpu_vram_gb` answers instead of asking this machine's tools: a remote worker's
# device memory while an engine's resolver picks a model for that worker (`assume_device_memory`).
_ASSUMED_VRAM: contextvars.ContextVar[dict[str, float | None] | None] = contextvars.ContextVar("rushes_vram", default=None)


@contextlib.contextmanager
def assume_device_memory(backend: str, gb: float | None) -> Iterator[None]:
    """Inside the block, `gpu_vram_gb(backend)` is ``gb`` (None: unknown) instead of this machine's GPU memory, so an
    engine resolver (``model = "auto"``) chooses for another machine's GPU, a remote worker's, from its health."""
    cur = dict(_ASSUMED_VRAM.get() or {})
    cur[model_backend(backend)] = gb
    tok = _ASSUMED_VRAM.set(cur)
    try:
        yield
    finally:
        _ASSUMED_VRAM.reset(tok)


def assumed_device_memory(backend: str) -> bool:
    """True inside `assume_device_memory` for ``backend``: the GPU in question is another machine's, not one of ours."""
    assumed = _ASSUMED_VRAM.get()
    return assumed is not None and model_backend(backend) in assumed


def gpu_vram_gb(backend: str) -> float | None:
    """Total memory in GB of the GPU a model backend runs on (`ort_device`; cuda: nvidia-smi, rocm: rocm-smi); None when
    unknown (CPU, other backends, tools missing). Total, not free: free memory changes from run to run, and a model
    choice must not. Best effort, never raises. Inside `assume_device_memory` it answers the assumed value."""
    b = model_backend(backend)
    assumed = _ASSUMED_VRAM.get()
    if assumed is not None and b in assumed:
        return assumed[b]
    dev = ort_device(b)
    try:
        if b == "cuda" and which("nvidia-smi"):
            out = _cmd(["nvidia-smi", "-i", dev, "--query-gpu=memory.total", "--format=csv,noheader,nounits"])
            vals = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", out)]
            return vals[0] / 1024 if vals else None
        if b == "rocm" and which("rocm-smi"):
            cards = json.loads(_cmd(["rocm-smi", "-d", dev, "--showmeminfo", "vram", "--json"]) or "{}")
            for c in cards.values():
                tot = c.get("VRAM Total Memory (B)") if isinstance(c, dict) else None
                if tot is not None:
                    return float(tot) / 1024**3
            return None
    except (ValueError, TypeError, AttributeError):
        return None
    return None


def gpu_memory_mib(backend: str) -> tuple[int, int] | None:
    """``(free, total)`` MiB of the GPU a model backend runs on right now (`ort_device`; cuda: nvidia-smi), or None when
    unknown (CPU, other backends, no tool). Unlike `gpu_vram_gb` this is free memory, which other programs change from
    moment to moment: a remote worker sizes a job's inference batch with it, never a model choice or a cache key. On a
    Windows (WDDM) desktop GPU the free figure is what is left after the owner's apps (browser, chat, games). Best
    effort, never raises."""
    if model_backend(backend) != "cuda" or not which("nvidia-smi"):
        return None
    out = _cmd(["nvidia-smi", "-i", ort_device(backend), "--query-gpu=memory.free,memory.total",
                "--format=csv,noheader,nounits"], timeout=5)  # fmt: skip
    vals = re.findall(r"\d+(?:\.\d+)?", out.splitlines()[0] if out.strip() else "")
    if len(vals) < 2:
        return None
    return int(float(vals[0])), int(float(vals[1]))


def gpu_programs(backend: str, exclude: tuple[int, ...] = ()) -> list[dict]:
    """Other programs using memory on the GPU a model backend runs on (`ort_device`; cuda: nvidia-smi), largest first:
    ``{"pid", "name", "mib"}``. Empty when the driver does not say (other backends, no tool, a Windows WDDM GPU that
    reports no per-process memory). This process and ``exclude`` are left out. Best effort, never raises."""
    if model_backend(backend) != "cuda" or not which("nvidia-smi"):
        return []
    out = _cmd_bounded(["nvidia-smi", "-i", ort_device(backend), "--query-compute-apps=pid,process_name,used_memory",
                        "--format=csv,noheader,nounits"], timeout=5)  # fmt: skip
    skip = {os.getpid(), *exclude}
    found = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or not parts[0].isdigit() or not re.fullmatch(r"\d+(?:\.\d+)?", parts[-1]):
            continue
        pid = int(parts[0])
        if pid not in skip:
            name = re.split(r"[\\/]", ",".join(parts[1:-1]))[-1] or "unknown"
            found.append({"pid": pid, "name": name, "mib": int(float(parts[-1]))})
    return sorted(found, key=lambda p: -p["mib"])


def available_backends(caps: dict) -> list[str]:
    """Model-runtime backends the detected onnxruntime providers offer, best first, CPU last."""
    have = set(caps.get("onnxruntime_providers", []))
    out = [b for b in STAGE_BACKENDS["picture"]["onnx"] if b != "cpu" and have & set(BACKEND_PROVIDERS.get(b, ()))]
    return out + ["cpu"]


# Backends no runner has confirmed yet (DESIGN 19, Hardware verification); everything else here has a real run behind it.
UNTESTED_BACKENDS = frozenset({"cuda", "rocm", "coreml", "directml", "openvino", "mps"})
# Engine id -> what is slow on CPU (DESIGN 13 budgets).
SLOW_ON_CPU = {
    "matte/birefnet": "about 6.5 s a frame with general-lite (about 200x real time at 30 fps, measured at 1080p); "
    "a GPU backend avoids this, matte/mediapipe is about 0.25 s a frame"
}
# Families whose engines are not registered yet: engine and memory placeholders only (none left: matte has engines).
PLACEHOLDER_FAMILIES: dict[str, dict] = {}


def stage_plan(profile, caps: dict, remote=None) -> dict[str, dict]:  # noqa: ANN001
    """Per family: the engine id and backend this machine would use, workers and warnings (DESIGN 8.7).

    ``remote`` (a `rushes.engines.remote.RemoteStatus` from `doctor_probe`): when its state is ``ok``, a family the
    worker would run shows ``remote:<backend>`` with a ``remote`` block (worker address, GPU name, GPU memory) and an
    ``estimate`` from the DESIGN 13 budgets instead of the CPU warning; otherwise the local plan."""
    from .contract import RushesError  # noqa: PLC0415
    from .engines import PORTS  # noqa: PLC0415
    from .engines.asr_model import profile_model  # noqa: PLC0415
    from .engines.ports import device_label, required_models  # noqa: PLC0415
    from .engines.select import plan_family  # noqa: PLC0415

    decision_api = importlib.import_module(".model_decision", __package__)
    if hasattr(profile, "model_decisions"):
        profile = decision_api.apply(profile)
    cap_mem = max_memory_gb(profile.get("hardware.max_memory_gb", 0))
    from .compute import available_cores  # noqa: PLC0415

    cpus = int(caps.get("cpu_count") or available_cores())
    worker = remote if remote is not None and remote.state == "ok" and remote.client is not None else None
    order = None
    if worker is not None:
        # Remote transport is not stage output code, so keep it out of the static stage fingerprint graph.
        rm = importlib.import_module("rushes.engines.remote")

        accel = profile.get("hardware.accel", "auto") or "auto"
        opts = {
            "remote": profile.get("hardware.remote", "auto") or "auto",
            "families": profile.get("hardware.remote_families") or None,
        }

        def order(eng, backends):  # noqa: ANN001, ANN202
            return rm.plan_backends(eng, backends, accel, worker.client, decision=decision, **opts)

    plan: dict[str, dict] = {}
    for fam, prt in PORTS.items():
        if not prt.core or not prt.engines():
            continue
        try:
            job = "speech" if fam == "asr" else fam
            decision = (getattr(profile, "model_decisions", None) or {}).get(job, {})
            offered = (lambda e, o=order: any(b.startswith("remote:") for b in o(e, ()))) if order else None
            eid, backends, man = plan_family(prt, profile, caps, offered)
            eng = prt.engines()[eid]
            if order is not None:
                backends = order(eng, backends)
            section = {k[len(fam) + 7 :]: v for k, v in profile.values.items() if k.startswith(f"{fam}.params.")}
            props = (man.params_schema or {}).get("properties") or {}
            params = {**man.param_defaults(), **{k: v for k, v in section.items() if k in props}}
            planned_engine = rm.RemoteEngine(eng, worker.client) if backends[0].startswith("remote:") else eng
            resolved, why = getattr(planned_engine, "resolve_params", lambda p, b: (p, ""))(params, backends[0])
            model_ids = required_models(planned_engine, resolved, backends[0])
            remote_warning = ""
            if backends[0].startswith("remote:") and model_ids:
                advertised = (worker.engines.get(eid) or {}).get("models")
                missing = [model for model in model_ids if isinstance(advertised, list) and model not in advertised]
                if missing:
                    fix = "; ".join(f"rushes models fetch {model}" for model in missing)
                    remote_warning = (
                        f"remote worker lacks model {', '.join(missing)}; run on the worker: {fix}; local lane planned"
                    )
                    backends = tuple(b for b in backends if not b.startswith("remote:"))
                    if not backends:
                        eid, backends, man = plan_family(prt, profile, caps)
                        eng = prt.engines()[eid]
                        props = (man.params_schema or {}).get("properties") or {}
                        params = {**man.param_defaults(), **{k: v for k, v in section.items() if k in props}}
                    planned_engine = eng
                    resolved, why = getattr(eng, "resolve_params", lambda p, b: (p, ""))(params, backends[0])
                    model_ids = required_models(eng, resolved, backends[0])
            plan[fam] = _entry(eid, backends[0], man.mem_gb, cap_mem, cpus)
            if backends[0].startswith("remote:"):
                plan[fam] |= _remote_entry(eid, backends[0], worker)
            plan[fam]["lane"] = device_label(planned_engine, backends[0])
            plan[fam]["model"] = (
                profile_model(profile.get)
                if eid == "asr/faster-whisper"
                else model_ids[0]
                if len(model_ids) == 1
                else ", ".join(model_ids)
                if model_ids
                else "none"
            )
            if decision.get("revision"):
                plan[fam]["revision"] = decision["revision"]
            if decision.get("reason"):
                plan[fam]["warnings"].append(decision["reason"])
            if remote_warning:
                plan[fam]["warnings"].append(remote_warning)
            if model_ids and not backends[0].startswith("remote:"):
                from .models import model_path  # noqa: PLC0415

                for model in model_ids:
                    try:
                        model_path(model)
                    except RushesError:
                        plan[fam]["warnings"].append(f"model {model} is not downloaded: rushes models fetch {model}")
            if why:
                plan[fam]["params"] = {k: v for k, v in resolved.items() if params.get(k) != v}
                plan[fam]["why"] = why
        except RushesError as e:
            plan[fam] = {"engine": None, "backend": None, "workers": 0, "warnings": [f"{fam}: {e}"]}
    for fam, ph in PLACEHOLDER_FAMILIES.items():
        if fam in plan or (fam in PORTS and PORTS[fam].engines()):
            continue
        choice = profile.get(f"{fam}.engine", "auto") or "auto"
        eid = ph["engine"] if choice == "auto" else (choice if "/" in choice else f"{fam}/{choice}")
        accel = profile.get("hardware.accel", "auto") or "auto"
        avail = available_backends(caps)
        backend = avail[0] if accel == "auto" else (accel if accel in avail else "cpu")
        plan[fam] = _entry(eid, backend, ph["mem_gb"], cap_mem, cpus)
    return plan


# DESIGN 13 budget classes, as doctor names them.
_CLASS_NAMES = {"cpu": "CPU", "igpu": "integrated GPU", "dgpu": "discrete GPU"}


def _remote_entry(engine_id: str, backend: str, worker) -> dict:  # noqa: ANN001
    """The plan fields of a family the remote worker runs: where, on what GPU, and how fast at its budget."""
    from .engines.budgets import BUDGETS  # noqa: PLC0415

    b = backend.removeprefix("remote:")
    mem = worker.device_memory_gb.get(b)
    out: dict = {
        "workers": 1,  # the worker runs one job at a time
        "remote": {
            "worker": worker.worker,
            "machine": worker.machine,
            "device_memory_gb": mem if isinstance(mem, (int, float)) and not isinstance(mem, bool) else None,
        },
    }
    cls = "cpu" if b == "cpu" else ("dgpu" if b in ("cuda", "directml") else "igpu")
    rtf = (BUDGETS.get(engine_id) or {}).get(cls)
    if rtf is not None:
        out["estimate"] = {
            "rtf": rtf,
            "class": cls,
            "text": f"about {rtf:g}x real time (DESIGN 13 budget for a {_CLASS_NAMES[cls]}; not measured here)",
        }
    return out


def _entry(engine_id: str, backend: str, mem_gb: float, cap_mem: float, cpus: int) -> dict:
    warnings: list[str] = []
    if backend == "cpu" and engine_id in SLOW_ON_CPU:
        warnings.append(f"{engine_id} on CPU: {SLOW_ON_CPU[engine_id]}")
    if backend in UNTESTED_BACKENDS:
        warnings.append(f"{engine_id} on {backend}: implemented, untested (no runner has confirmed this backend yet)")
    return {"engine": engine_id, "backend": backend, "workers": workers_for(mem_gb, cap_mem, cpus), "warnings": warnings}


def shared_memory_gpu(device) -> bool:  # noqa: ANN001 - torch.device | None
    """Whether ``device`` is a GPU whose memory is host RAM: Apple's MPS (unified memory), or an integrated GPU (an
    AMD APU under ROCm, an integrated CUDA device)."""
    if device is None:
        return False
    if device.type == "mps":
        return True
    if device.type != "cuda":
        return False
    try:
        import torch  # noqa: PLC0415

        props = torch.cuda.get_device_properties(device)
    except Exception:  # noqa: BLE001 - unknown: count it as dedicated, the RSS check still applies
        return False
    if hasattr(props, "is_integrated"):  # the driver's own answer (an AMD APU under ROCm reports 1); a discrete GPU 0
        return bool(props.is_integrated)
    # an older PyTorch without the field: ROCm reports an APU's memory as the share of system RAM it may map (GTT)
    return bool(getattr(torch.version, "hip", None)) and props.total_memory / 1024**3 >= 0.4 * total_ram_gb()


def cap_shared_gpu_memory(device, gb: float) -> float | None:  # noqa: ANN001 - torch.device | None
    """On a GPU that shares host RAM (`shared_memory_gpu`), cap this process's PyTorch allocations at ``gb`` (past it
    PyTorch raises an out-of-memory error instead of taking RAM the host needs: those pages are not charged to the
    process's cgroup). Returns the fraction set, or None (a dedicated GPU, no GPU, or a backend without the setting)."""
    if not shared_memory_gpu(device):
        return None
    try:
        import torch  # noqa: PLC0415

        if device.type == "mps":
            total = float(torch.mps.recommended_max_memory())
            frac = min(1.0, max(1e-6, gb * 1024**3 / total))  # exactly ``gb``: no floor above it
            torch.mps.set_per_process_memory_fraction(frac)
            return frac
        index = device.index if device.index is not None else torch.cuda.current_device()  # the setter needs one
        total = float(torch.cuda.get_device_properties(index).total_memory)
        frac = min(1.0, max(1e-6, gb * 1024**3 / total))  # exactly ``gb``: no floor above it
        torch.cuda.set_per_process_memory_fraction(frac, index)
        return frac
    except Exception:  # noqa: BLE001 - the cap is a guard; the memory headroom check still bounds the pieces
        return None
