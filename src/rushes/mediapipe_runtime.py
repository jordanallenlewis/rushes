"""Gate optional MediaPipe imports before the native usage logger can start (INV-54)."""

import ctypes
import importlib
import importlib.metadata
import importlib.util
import platform
import sys
from pathlib import Path

NO_BUILD = "MediaPipe has no build for this kind of computer"


def mediapipe_builds() -> bool:
    """MediaPipe has no wheels for Linux and Windows on ARM (the ``face`` extra leaves it out there too)."""
    return platform.machine() not in ("aarch64", "ARM64")


def mediapipe_available() -> bool:
    """Only known non-reporting releases are safe to import, even outside the pinned extras."""
    try:
        version = importlib.metadata.version("mediapipe")
        release = tuple(int(part) for part in version.split("."))
        spec = importlib.util.find_spec("mediapipe") if len(release) >= 3 and release < (0, 10, 34) else None
    except (ImportError, ValueError):
        return False
    return spec is not None and not _unloadable(tuple(getattr(spec, "submodule_search_locations", None) or ()))


def mediapipe_problem() -> str:
    """What to do about a MediaPipe that is installed and cannot start, because a library of the system is missing;
    "" where it can start or is not installed."""
    crashed = importlib.import_module(".crashed", __package__)  # words, not part of what a stage makes
    spec = importlib.util.find_spec("mediapipe")
    error = _unloadable(tuple(getattr(spec, "submodule_search_locations", None) or ())) if spec else ""
    return crashed.fix(OSError(error), "install rushes[face] again: MediaPipe cannot start") if error else ""


_OPENED: set[tuple[str, ...]] = set()  # only a success is remembered: a missing library can be installed any time


def _unloadable(folders: tuple[str, ...]) -> str:
    """Why MediaPipe's own library does not open on this Linux, "" when it does. Opening it starts nothing."""
    if folders in _OPENED or not sys.platform.startswith("linux"):
        return ""
    for file in (f for folder in folders for f in Path(folder).glob("tasks/c/libmediapipe.so")):
        try:
            ctypes.CDLL(str(file))
        except OSError as error:
            return str(error)
    _OPENED.add(folders)
    return ""


def model_option(path: Path) -> dict[str, str | bytes]:
    """How ``BaseOptions`` is told of a model file. On Windows MediaPipe cannot open one below a folder with a letter
    outside English, such as the home folder of a user called Jörg: there it gets the file's bytes."""
    if sys.platform == "win32" and not str(path).isascii():
        return {"model_asset_buffer": Path(path).read_bytes()}
    return {"model_asset_path": str(path)}
