"""Gate optional MediaPipe imports before the native usage logger can start (INV-54)."""

import importlib.metadata
import importlib.util


def mediapipe_available() -> bool:
    """Only known non-reporting releases are safe to import, even outside the pinned extras."""
    try:
        version = importlib.metadata.version("mediapipe")
        release = tuple(int(part) for part in version.split("."))
        return len(release) >= 3 and release < (0, 10, 34) and importlib.util.find_spec("mediapipe") is not None
    except (ImportError, ValueError):
        return False
