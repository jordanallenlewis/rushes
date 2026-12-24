"""Gate optional MediaPipe imports before the native usage logger can start (INV-54)."""

import importlib.metadata
import importlib.util
import sys
from pathlib import Path


def mediapipe_available() -> bool:
    """Only known non-reporting releases are safe to import, even outside the pinned extras."""
    try:
        version = importlib.metadata.version("mediapipe")
        release = tuple(int(part) for part in version.split("."))
        return len(release) >= 3 and release < (0, 10, 34) and importlib.util.find_spec("mediapipe") is not None
    except (ImportError, ValueError):
        return False


def model_option(path: Path) -> dict[str, str | bytes]:
    """How ``BaseOptions`` is told of a model file. On Windows MediaPipe cannot open one below a folder with a letter
    outside English, such as the home folder of a user called Jörg: there it gets the file's bytes."""
    if sys.platform == "win32" and not str(path).isascii():
        return {"model_asset_buffer": Path(path).read_bytes()}
    return {"model_asset_path": str(path)}
