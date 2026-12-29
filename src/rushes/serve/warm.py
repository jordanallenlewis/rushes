"""Warm up once per engine after the studio has drawn.

On Windows a virus scanner can keep a new native library under the loader lock for
seconds. A separate process warms the system file cache and the shared encoder
probe cache there, so this work cannot hold the server's thread creation lock.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .. import __version__
from ..procs import WINDOWS, run_group
from ..util import log, user_cache_dir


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


def _prepare() -> None:
    _try("libraries", _libraries)
    _try("hardware", _hardware)
    with contextlib.suppress(OSError):
        _mark().parent.mkdir(parents=True, exist_ok=True)
        _mark().write_text(json.dumps(_this()), encoding="utf-8")


def _warm() -> None:
    if not is_first():
        return
    if WINDOWS:
        # run_group closes stdin and puts the process and its children in a kill-on-close job.
        run_group(
            [sys.executable, "-P", "-m", "rushes.serve.warm"],
            timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).check_returncode()
    else:
        _prepare()


def first_start() -> threading.Thread:
    """The first valid studio drawn signal starts this thread. Even the cache check can wait."""
    t = threading.Thread(target=_try, args=("first start", _warm), daemon=True, name="rushes-first-start")
    t.start()
    return t


if __name__ == "__main__":
    _prepare()
