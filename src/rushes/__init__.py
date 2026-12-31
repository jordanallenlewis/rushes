"""Rushes: the open-source AI video editor."""

import os
import sys

__version__ = "0.4.7.1"

# Libraries Rushes loads that report usage to their maker unless told not to. Set here, before any of them is imported
# and inherited by every child process: ONNX Runtime sends events to Microsoft by default in its official builds, and
# reads this only when it initializes. A value you set yourself is kept.
LIBRARY_TELEMETRY_OFF = {"ORT_DISABLE_TELEMETRY": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
for _name, _value in LIBRARY_TELEMETRY_OFF.items():
    os.environ.setdefault(_name, _value)

# Windows looks for programs in the current folder first, which is the folder of the videos: only PATH counts.
if sys.platform == "win32":
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
    if sys.version_info < (3, 12):  # shutil.which reads that variable from Python 3.12 on
        import shutil

        from .which import which_on_path

        shutil.which = which_on_path

# Once PyTorch is loaded, MediaPipe prints its debug lines (thousands in one run) unless the shared logger's level is given.
os.environ.setdefault("GLOG_v", "0")

# glibc can raise its mmap threshold to 32 MiB, stranding freed 4K frames in thread arenas.
# Fix it before loading numeric libraries. Respect any allocator tuning supplied by the caller.
if (
    sys.platform == "linux"
    and not any(k.startswith("MALLOC_") for k in os.environ)
    and "glibc.malloc." not in os.getenv("GLIBC_TUNABLES", "")
):
    import ctypes

    try:
        _libc = ctypes.CDLL(None)
        if hasattr(_libc, "gnu_get_libc_version"):
            _libc.mallopt(-3, 1 << 20)  # M_MMAP_THRESHOLD
    except (AttributeError, OSError):
        pass

if os.path.isfile(os.path.join(sys.prefix, "rushes-engine.json")):  # the desktop app's own engine
    import importlib

    # by name: where a step runs is not part of any stage's code fingerprint (`rushes.cache.fingerprint_modules`)
    importlib.import_module("rushes.filters").sync()
