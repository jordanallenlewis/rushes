"""The graphics filters (PyTorch) as a download of the desktop app: with them skin smoothing and background blur run on
the computer's own graphics card.

The app's engine comes without PyTorch, which is larger than all the rest. ``data/graphics_filters.json``
(``scripts/graphics_filters.py`` writes it from uv.lock) names each file for the three systems of the app by URL, size and
SHA-256. `install` downloads them one after the other (`rushes.models`, the same code as for models), unpacks them, runs a
small sum on the card, and only then says ``ready``. They live beside the engines and not in one, so an app update, which
brings an engine folder of its own, keeps them:

    <app data>/engines/0.4.0/            the engine this process runs from
    <app data>/graphics-filters/2.15.0-cp313/   the filters, with ``state.json``

`sync` puts that folder last on ``sys.path``: what the engine has itself always wins. It runs at the import of ``rushes``,
so this module imports only the standard library, and next to nothing of that, before it is asked for more.

Invariants:
- Files that are not complete and checked are never imported. Test: tests/test_filters.py::test_a_broken_download_is_never_used
- A dropped connection goes on where it stopped; a stopped download leaves nothing. Test: tests/test_filters.py::test_a_dropped_connection_goes_on_where_it_stopped
- An app update keeps the filters. Test: tests/test_filters.py::test_an_app_update_keeps_them
- Every version and hash is the one of uv.lock. Test: tests/test_filters.py::test_the_list_is_the_one_of_the_lock_file
"""

from __future__ import annotations

import functools
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

ID = "pytorch"
ENGINES = {"skin/torch": "smooth skin", "bokeh/torch": "blur the background"}
FOLDER, STATE = "graphics-filters", "state.json"
SYSTEMS = {  # platform.system(), platform.machine() -> the list to download, and whose graphics it runs on
    ("Linux", "x86_64"): ("linux-x86_64", "nvidia"),
    ("Windows", "AMD64"): ("windows-amd64", "nvidia"),
    ("Darwin", "arm64"): ("macos-arm64", "apple"),
}
DRIVER = 580  # the first NVIDIA driver for CUDA 13
KEPT_S = 7 * 86400  # an interrupted download may go on for this long
CHECK_S = 600  # the first import of PyTorch reads gigabytes, on Windows past a virus scanner
UNUSABLE = "The graphics filters did not run on this graphics card, so they were removed. Update its driver and try again."

_module: Any = None  # PyTorch as this process loaded it, while the filters are removed


class Unusable(Exception):
    """The files are right, but this computer cannot run them."""


# ------------------------------------------------------------------------------------------- where and what
def home() -> Path | None:
    """The desktop app's data folder when this process runs from an engine the app installed, else None."""
    from .engine_use import MARKER  # noqa: PLC0415

    engine = Path(sys.prefix)
    return engine.parent.parent if engine.parent.name == "engines" and (engine / MARKER).is_file() else None


@functools.cache
def pins() -> dict:
    return json.loads(Path(__file__).with_name("data").joinpath("graphics_filters.json").read_text(encoding="utf-8"))


def _abi() -> str:
    return f"cp{sys.version_info[0]}{sys.version_info[1]}"


def folder() -> Path:
    base = home()
    if base is None:
        raise Unusable("Only the desktop app's own engine can add the graphics filters.")
    return base / FOLDER / f"{pins()['version']}-{_abi()}"


def _system() -> tuple[str, str]:
    import platform  # noqa: PLC0415

    return SYSTEMS.get((platform.system(), platform.machine()), ("", ""))


def wheels() -> list[dict]:
    return pins()["systems"].get(_system()[0], [])


def size() -> int:
    return sum(w["size"] for w in wheels())


def wanted(name: str) -> bool:
    """A file of a wheel that running needs: C++ headers and import libraries are for building against PyTorch, and their
    long paths do not fit on every Windows."""
    return not name.startswith("torch/include/") and not name.endswith((".lib", ".a"))


def _old_driver() -> bool:
    from . import hardware  # noqa: PLC0415

    said = hardware._cmd_bounded(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"])  # noqa: SLF001
    major = said.strip().partition(".")[0]
    return major.isdecimal() and int(major) < DRIVER


def refusal(vendors: Iterable[str]) -> str:
    """Why the filters are not offered on a computer with graphics of ``vendors``; "" when they are."""
    if home() is None:
        return "This engine is not the app's own. Run python -m pip install 'rushes[gpu]' in its environment and restart Rushes."
    system, vendor = _system()
    if not system or vendor not in set(vendors) or f"cp{pins()['python'].replace('.', '')}" != _abi():
        return "They need an NVIDIA card, or a Mac with Apple silicon. Here this work runs on the processor."
    if vendor == "nvidia" and _old_driver():
        return f"They need a newer NVIDIA driver, version {DRIVER} or later. Update it and check again."
    return ""


def lacking(vendors: Iterable[str]) -> str:
    """How this computer could get the filters it does not have: ``app``, ``pip``, or "" when it has them or cannot."""
    import importlib.util  # noqa: PLC0415

    vendors = set(vendors)
    if importlib.util.find_spec("torch") is not None or not vendors & {"nvidia", "apple"}:
        return ""
    if home() is None:
        return "pip"
    return "" if refusal(vendors) else "app"


# ------------------------------------------------------------------------------------------- what is there
def _read(root: Path) -> dict:
    try:
        found = json.loads((root / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _write(root: Path, state: str, done: list[str]) -> None:
    from .cache import atomic_write  # noqa: PLC0415

    with atomic_write(root / STATE) as tmp:
        tmp.write_text(json.dumps({"state": state, "system": _system()[0], "done": done}) + "\n", encoding="utf-8")


def _sets() -> list[Path]:
    base = home()
    try:
        return sorted(p for p in (base / FOLDER).iterdir() if p.is_dir()) if base else []
    except OSError:
        return []


def ready() -> Path | None:
    """The complete filters: this version's, else an earlier one's that fits this Python (the app was updated)."""
    found = [p for p in _sets() if p.name.endswith("-" + _abi()) and _read(p).get("state") == "ready"]
    return next((p for p in found if p == folder()), found[-1] if found else None)


def sync() -> None:
    """Make this process see the filters that are there now, and no longer those that were removed."""
    global _module  # noqa: PLW0603
    base = home()
    if base is None:
        return
    root, there = ready(), str(base / FOLDER) + os.sep
    old = [p for p in sys.path if p.startswith(there) and p != str(root)]
    if old:
        sys.path[:] = [p for p in sys.path if p not in old]
    if root is None:
        if old:  # PyTorch cannot be unloaded, but nothing starts to use it any more
            _module = sys.modules.get("torch") or _module
            sys.modules["torch"] = None  # type: ignore[assignment]
        return
    if str(root) not in sys.path:
        import importlib  # noqa: PLC0415

        sys.path.append(str(root))
        importlib.invalidate_caches()
        if sys.modules.get("torch", root) is None:
            del sys.modules["torch"]
            if _module is not None:
                sys.modules["torch"] = _module


def tidy() -> None:
    """Delete what is left of removed filters, of a download nobody went on with, and of an older version."""
    import time  # noqa: PLC0415

    now = ready()
    for root in _sets():
        state = _read(root).get("state")
        if root == now or (state == "ready" and now is None):
            continue
        try:
            fresh = state == "partial" and root == folder() and time.time() - (root / STATE).stat().st_mtime < KEPT_S
        except OSError:
            fresh = False
        if not fresh:
            _delete(root)


def _delete(root: Path) -> None:
    import shutil  # noqa: PLC0415

    shutil.rmtree(root, ignore_errors=True)  # Windows keeps files that are in use: `tidy` at the next start


# ------------------------------------------------------------------------------------------- adding and removing
def _done() -> list[str]:
    found = _read(folder())
    return list(found.get("done") or []) if found.get("state") == "partial" and found.get("system") == _system()[0] else []


def need() -> int:
    """Free bytes an install needs from here on: what is unpacked, and the largest file beside it for a moment."""
    left = [w for w in wheels() if w["name"] not in _done()]
    return sum(w["unpacked"] for w in left) + max((w["size"] for w in left), default=0)


def room() -> int:
    """Free bytes on the app's disk, less what stays free for its owner."""
    from .copies import disk_room  # noqa: PLC0415

    base = home()
    if base is None:
        return 0
    free, keep = disk_room(base)
    return max(0, free - keep)


def install(
    progress: Callable[[str, str, int, int], None], *, activate: Callable[[Callable[[], None]], None] | None = None
) -> None:
    """Download, unpack and check the filters. ``progress`` (as `rushes.models.fetch`) may raise to stop: then call
    `discard`. After any other error the finished files stay, and the next call goes on from them."""
    from . import models  # noqa: PLC0415
    from .util import retry_download  # noqa: PLC0415

    root, done = folder(), _done()
    if not done and _read(root).get("state") != "partial":
        _delete(root)
    root.mkdir(parents=True, exist_ok=True)
    _write(root, "partial", done)
    for w in wheels():
        file = {"name": w["url"].rsplit("/", 1)[1], **{k: w[k] for k in ("url", "sha256", "size")}}
        wheel = root / file["name"]
        if w["name"] not in done:
            if not models._intact(wheel, file, deep=True, root=root):  # noqa: SLF001
                once = functools.partial(models._download, file, wheel, ID, progress, resume=True)  # noqa: SLF001
                retry_download(once, f"{ID}: {w['name']}")
            _unpack(wheel, root, lambda n=file["name"], s=w["size"]: progress(ID, n, s, s))
            done.append(w["name"])
            _write(root, "partial", done)
            wheel.unlink(missing_ok=True)
            models._stamp(wheel).unlink(missing_ok=True)  # noqa: SLF001
        progress(ID, file["name"], w["size"], w["size"])
    if not works(root):
        discard()
        raise Unusable(UNUSABLE)
    progress(ID, "", 0, 0)  # stopped during the check

    def publish() -> None:
        _write(root, "ready", done)
        sync()

    if activate is None:
        publish()
    else:
        activate(publish)


def _unpack(wheel: Path, root: Path, tell: Callable[[], None]) -> None:
    import zipfile  # noqa: PLC0415

    top = root.resolve()
    with zipfile.ZipFile(wheel) as z:
        for member in z.infolist():
            if member.is_dir() or not wanted(member.filename):
                continue
            tell()  # a stop is heard between two files
            if not (top / member.filename).resolve().is_relative_to(top):
                raise Unusable(f"{wheel.name} has a file outside its folder")
            to = z.extract(member, top)
            if os.name != "nt" and member.external_attr >> 16 & 0o111:
                os.chmod(to, 0o755)


def works(root: Path) -> bool:
    """Run `check` in a process of its own: a library that crashes must not take the studio with it."""
    import subprocess  # noqa: PLC0415

    from .util import log  # noqa: PLC0415

    cmd = [sys.executable, "-P", "-c", "import sys; from rushes import filters; filters.check(sys.argv[1])", str(root)]
    hidden: dict[str, Any] = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        r = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=CHECK_S, check=False, **hidden)
    except (OSError, subprocess.TimeoutExpired) as e:
        log(f"graphics filters: the check did not finish ({type(e).__name__})")
        return False
    if r.returncode:
        log("graphics filters: " + (r.stderr.strip().splitlines() or [f"the check ended with {r.returncode}"])[-1][:300])
    return r.returncode == 0


def check(root: str) -> None:
    """A small convolution on the graphics card with the PyTorch in ``root``; raises when it does not run there."""
    sys.path.append(root)
    import torch  # noqa: PLC0415

    from .picture.bokeh_torch import torch_device  # noqa: PLC0415

    device = torch_device("auto")
    if device is None:
        raise RuntimeError("PyTorch sees no graphics card")
    x = torch.ones(1, 1, 64, 64, device=device)
    y = torch.nn.functional.conv2d(x, torch.ones(1, 1, 3, 3, device=device))
    if float(y.min().cpu()) != 9.0:
        raise RuntimeError("wrong result on the graphics card")


def discard() -> None:
    """Take the filters away, complete or not. What Windows still holds open goes at the next start (`tidy`)."""
    for root in _sets():
        try:
            _write(root, "removed", [])
        except OSError:  # a full disk
            (root / STATE).unlink(missing_ok=True)
    sync()
    for root in _sets():
        _delete(root)
