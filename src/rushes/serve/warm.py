"""The first start after an install or an update: read in what the first screens need while the app's start page still
says that the engine is starting.

The system has none of it in memory yet: Python opens hundreds of new files, and a virus scanner reads each
one, large native libraries too. On Windows no thread can start while such a library is loaded, so a request that needs
one would hold up every other one, and the studio would stand still. So the native libraries are loaded before the
server says that it is ready, for at most `WAIT_S`. What the setup step shows about the hardware is looked up after that,
in the background; the page that asks for it meanwhile gets the same result.

Later starts skip all of it: the files are known to the system by then, and the modules load when something needs them.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import json
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .. import __version__
from ..util import log, user_cache_dir

WAIT_S = 45.0  # well within what the app gives the engine to start (desktop/core/src/engine.rs START_TIMEOUT)


def _mark() -> Path:
    return user_cache_dir() / "studio_warm.json"


def _this() -> dict:
    return {"version": __version__, "python": sys.prefix}


def is_first() -> bool:
    try:
        return json.loads(_mark().read_text(encoding="utf-8")) != _this()
    except (OSError, ValueError):
        return True


def _libraries() -> None:
    """The native libraries behind Setup and Hardware: NumPy, SciPy and OpenCV, and the two that run models."""
    from .. import tools  # noqa: PLC0415

    tools.best_plan()
    for name in ("onnxruntime", *(("ctranslate2",) if os.getenv("RUSHES_DESKTOP") != "cpu" else ())):  # as hardware.detect
        if importlib.util.find_spec(name) is not None:
            importlib.import_module(name)


def _hardware() -> None:
    from .. import devices  # noqa: PLC0415

    devices.report()  # keeps which encoders work (hardware.encoder_probe_file)


def _try(what: str, step: Callable[[], None]) -> None:
    try:
        step()
    except Exception as e:  # noqa: BLE001 - the page that needs it says what is wrong
        log(f"first start: the {what} could not be read in ({type(e).__name__}: {e})")


def first_start(wait_s: float = WAIT_S) -> threading.Thread | None:
    """Warm up once per installed version. Returns when the libraries are loaded, or after ``wait_s``; the thread goes on
    with the hardware."""
    if not is_first():
        return None
    loaded = threading.Event()

    def run() -> None:
        _try("libraries", _libraries)
        loaded.set()
        _try("hardware", _hardware)
        with contextlib.suppress(OSError):
            _mark().parent.mkdir(parents=True, exist_ok=True)
            _mark().write_text(json.dumps(_this()), encoding="utf-8")

    t = threading.Thread(target=run, daemon=True, name="rushes-first-start")
    t.start()
    if not loaded.wait(wait_s):
        log("first start: this computer is slow to read the new files; the studio opens meanwhile")
    return t
