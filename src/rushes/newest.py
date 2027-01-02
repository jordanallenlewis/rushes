"""Which Rushes runs here, how this installation is updated, and whether GitHub has a newer release.

The desktop app updates itself (desktop/src-tauri/src/update.rs) and then ``method()`` is ``menu``: this module never asks
GitHub in that case. Every other installation is updated by its package manager, so Rushes only says that there is a newer
version and names the one command. After Setup, the local studio checks on opening (at most once in ten minutes,
including failures), daily while open and on request. Turn off automatic checks in Settings → Updates. GitHub sees
the IP address and a request for the latest release, with no installed version, identifier or project data.
Commands never trigger a version check.
"""

from __future__ import annotations

import functools
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__, settings, telemetry
from .cache import file_lock
from .readiness import update_method
from .util import jload, jsave, log

PROJECT = "https://github.com/jordanallenlewis/rushes"
LATEST = PROJECT.replace("github.com", "api.github.com/repos") + "/releases/latest"  # never a pre-release
RELEASES = f"{PROJECT}/releases"
MAX_BYTES = 1 << 20
OPEN_EVERY_S = 10 * 60
AUTO_EVERY_S = 24 * 3600
SUMMARY_MAX = 240

HOW = {
    "menu": ("Rushes updates itself.", ""),
    "package": (
        "This copy was installed as a package. Download the newer .deb from the release page and open it to install it over this one.",
        "",
    ),
    "installer": ("Download the newer installer from the release page and open it. Projects and settings stay.", ""),
    "pipx": ("This copy was installed with pipx. Close Rushes, then run this in a terminal:", "pipx upgrade rushes"),
    "uv": ("This copy was installed with uv. Close Rushes, then run this in a terminal:", "uv tool upgrade rushes"),
    "docker": (
        "This copy runs in a container. Get the newer image, then start the container again:",
        "docker pull ghcr.io/jordanallenlewis/rushes",
    ),
    "source": ("This copy runs from its source code. Get the newer code, then build the studio again:", "git pull"),
    "pip": ("Close Rushes, then run this in the environment it is installed in:", 'python -m pip install -U "rushes[serve,lan]"'),
}


def _direct() -> dict:
    """How pip was told to get Rushes (PEP 610), when it did not come from an index."""
    try:
        found = json.loads(importlib.metadata.distribution("rushes").read_text("direct_url.json") or "{}")
    except (importlib.metadata.PackageNotFoundError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _checkout() -> Path | None:
    """The source checkout this package runs from."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / ".git").exists() and (root / "pyproject.toml").is_file() else None


def method() -> str:
    how = update_method()
    if how != "python":
        return how if how in HOW else "installer"
    if _checkout() is not None or (_direct().get("dir_info") or {}).get("editable"):
        return "source"
    if Path("/.dockerenv").exists() or Path("/run/.containerenv").exists():
        return "docker"
    parts = Path(sys.prefix).parts
    if "pipx" in parts and "venvs" in parts:
        return "pipx"
    if "uv" in parts and "tools" in parts:
        return "uv"
    return "pip"


@functools.cache
def build() -> str:
    """The short commit of a source checkout or of an install from git; empty for a release, which its version names."""
    commit = str((_direct().get("vcs_info") or {}).get("commit_id") or "")
    root = _checkout()
    if not commit and root:
        try:
            commit = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5, encoding="utf-8"
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""
    return commit[:9] if re.fullmatch(r"[0-9a-f]{7,64}", commit) else ""


@functools.cache
def system() -> str:
    """The system and its version, for a bug report: no name of the device or of a person."""
    name, release = platform.system(), platform.release()
    if name == "Darwin":
        name, release = "macOS", platform.mac_ver()[0]
    elif name == "Linux":
        try:
            name, release = platform.freedesktop_os_release().get("PRETTY_NAME", name), ""
        except OSError:
            release = ""
    return ", ".join(x for x in (f"{name} {release}".strip(), platform.machine()) if x)


def key(version: str) -> tuple | None:
    """A version to compare: 0.4.0b2, 0.4.0-beta.2 and 0.4.0rc1 come before 0.4.0, and 0.4.0.1 after it. A nightly comes before
    what it leads to: 0.5.0.dev20270102 before 0.5.0a1, 0.5.0rc2.dev20270102 between rc1 and rc2. None for anything else:
    the version goes into an address and onto the page, so only letters, digits and single ``-``, ``.``, ``+`` pass."""
    m = re.fullmatch(
        r"v?([0-9]{1,9})\.([0-9]{1,9})(?:\.([0-9]{1,9}))?(?:[-.]?(a|b|rc|alpha|beta)[-.]?([0-9]{1,9})|\.([0-9]{1,9}))?"
        r"(?:[-.+][0-9a-z]{1,40}){0,8}",
        str(version).lower(),
    )
    if not m:
        return None
    if m[6]:  # 0.4.7.1
        return int(m[1]), int(m[2]), int(m[3] or 0), 4, int(m[6])
    stage = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2, None: 3}[m[4]]
    place = int(m[1]), int(m[2]), int(m[3] or 0)
    if night := re.search(r"\.dev([0-9]{1,9})(?:\+|$)", str(version).lower()):
        return (*place, stage, int(m[5]) - 1, int(night[1])) if m[4] else (*place, -1, int(night[1]))
    return *place, stage, int(m[5] or 0)


def newer(theirs: str, ours: str = __version__) -> bool:
    a, b = key(theirs), key(ours)
    return a is not None and b is not None and a > b


def summary(notes: str) -> str:
    """The first paragraph of the release notes when it is one short plain sentence or two, else nothing: a heading or a
    list says nothing on its own."""
    first = re.split(r"\n\s*\n", str(notes).replace("\r\n", "\n").strip(), maxsplit=1)[0].strip()
    first = " ".join(first.split())
    if not first or len(first) > SUMMARY_MAX or re.search(r"[<>`\[\]*#|]|^[-+] |https?://", first):
        return ""
    return first


def _path() -> Path:
    return settings.path().parent / "studio" / "updates.json"


def _saved() -> dict[str, Any]:
    try:
        found = jload(_path())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _save(change: dict[str, Any]) -> None:
    with file_lock(_path().with_suffix(".lock")):
        jsave(_path(), _saved() | change)


def set_auto(on: bool) -> None:
    _save({"auto": on})


def testing() -> bool:
    return any(telemetry._set(name) for name in (*telemetry.CI, "PYTEST_CURRENT_TEST"))


def automatic(saved: dict) -> bool:
    """A packaged desktop can have an earlier opt-out in either the menu or the studio."""
    if path := os.getenv("RUSHES_DESKTOP_STATE"):
        try:
            desktop = jload(path)
            if desktop.get("auto_update") is False or not desktop.get("welcomed", True):
                return False
            if method() == "menu":
                return True
        except (OSError, AttributeError, ValueError):
            return False
    return saved.get("auto") is not False


def state() -> dict[str, Any]:
    """Everything the studio shows about versions. Offline."""
    saved, how = _saved(), method()
    text, command = HOW[how]
    newest = saved.get("newest")
    newest = newest if isinstance(newest, str) and key(newest) else None
    checked = saved.get("checked")
    return {
        "version": __version__,
        "build": build(),
        "system": system(),
        "method": how,
        "how": text,
        "command": command,
        "auto": automatic(saved),
        "checked": checked if isinstance(checked, int | float) else None,
        "newest": newest,
        "newer": bool(newest and newer(newest)),
        "summary": summary(saved.get("summary") or ""),
        "url": f"{RELEASES}/tag/v{newest}" if newest else f"{RELEASES}/latest",
        "notes": f"{RELEASES}/tag/{'nightly' if '.dev' in __version__ else f'v{__version__}'}",
        "why": None,
    }


def _ask() -> dict:
    """GitHub's newest release."""
    request = urllib.request.Request(LATEST, headers={"user-agent": "rushes", "accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310 - the constant https address above
            return json.loads(answer.read(MAX_BYTES))
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):
            raise
    # GitHub answers this address a few times an hour for a whole network; the page of the newest release always
    # answers, with the version in the address it leads to and without the notes
    page = urllib.request.Request(f"{RELEASES}/latest", method="HEAD", headers={"user-agent": "rushes"})
    with urllib.request.urlopen(page, timeout=15) as answer:  # noqa: S310
        return {"tag_name": answer.geturl().rstrip("/").rsplit("/", 1)[-1]}


def check(auto: bool = False, opening: bool = False) -> dict[str, Any]:
    """Manual checks always ask. Automatic checks share one attempt time across windows and restarts."""
    now = state()
    if now["method"] == "menu" or testing() or (auto and not now["auto"]):
        return now
    if auto:
        # Reserve the attempt before asking. Other windows and the switch need not wait for GitHub.
        with file_lock(_path().with_suffix(".lock")):
            saved = _saved()
            last = saved.get("attempted", saved.get("failed_at") or saved.get("checked"))
            when = time.time()
            interval = OPEN_EVERY_S if opening else AUTO_EVERY_S
            if not automatic(saved) or (isinstance(last, int | float) and 0 <= when - last < interval):
                return now
            jsave(_path(), saved | {"attempted": when})
    try:
        found = _ask()
        version = str(found["tag_name"]).removeprefix("v")
        if key(version) is None:
            raise ValueError(f"a release called {version!r}")
    except (OSError, ValueError, KeyError, TypeError) as e:
        _save({"failed_at": int(time.time())})
        if not auto:
            log(f"no update check: {e}")
        limited = isinstance(e, urllib.error.HTTPError) and e.code in (403, 429)
        why = "GitHub asks to wait. Try again in an hour." if limited else "GitHub could not be reached."
        return now | {"why": why}
    _save({"failed_at": None, "checked": int(time.time()), "newest": version, "summary": summary(found.get("body") or "")})
    return state()
