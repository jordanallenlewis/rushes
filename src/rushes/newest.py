"""Which Rushes runs here, how this installation is updated, and whether GitHub has a newer release.

The desktop app updates itself (desktop/src-tauri/src/update.rs) and then ``method()`` is ``menu``: this module never asks
GitHub in that case. Every other installation is updated by its package manager, so Rushes only says that there is a newer
version and names the one command. It asks GitHub when the person presses Check for updates, or once a day while the
studio is open if they switched that on. It is off at first. The request says nothing about the person or their videos.
With a newer release it reads what the steps of that release are made from, to say whether an open edit keeps its own.
"""

from __future__ import annotations

import functools
import importlib.metadata
import json
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__, settings
from .cache import file_lock
from .open_edit import known_steps
from .readiness import update_method
from .util import jload, jsave, log

PROJECT = "https://github.com/jordanallenlewis/rushes"
LATEST = PROJECT.replace("github.com", "api.github.com/repos") + "/releases/latest"  # never a pre-release
RELEASES = f"{PROJECT}/releases"
# what each step of a release makes its results from (rushes.open_edit), as the release's own code has it
STEPS = PROJECT.replace("github.com", "raw.githubusercontent.com") + "/v{version}/src/rushes/data/steps.json"
MAX_BYTES = 1 << 20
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
        "This copy runs in a container. Get the newer image, then start the container again. "
        "When it brings another FFmpeg, an open edit makes its picture and sound steps again:",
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
    """A version to compare: 0.4.0b2, 0.4.0-beta.2 and 0.4.0rc1 come before 0.4.0. None for anything else:
    the version goes into an address and onto the page, so only letters, digits and single ``-``, ``.``, ``+`` pass."""
    m = re.fullmatch(
        r"v?([0-9]{1,9})\.([0-9]{1,9})(?:\.([0-9]{1,9}))?(?:[-.]?(a|b|rc|alpha|beta)[-.]?([0-9]{1,9}))?"
        r"(?:[-.+][0-9a-z]{1,40}){0,8}",
        str(version).lower(),
    )
    if not m:
        return None
    stage = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2, None: 3}[m[4]]
    return int(m[1]), int(m[2]), int(m[3] or 0), stage, int(m[5] or 0)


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
        "auto": saved.get("auto") is True,
        "checked": checked if isinstance(checked, int | float) else None,
        "newest": newest,
        "newer": bool(newest and newer(newest)),
        "summary": summary(saved.get("summary") or ""),
        "url": f"{RELEASES}/tag/v{newest}" if newest else f"{RELEASES}/latest",
        "notes": f"{RELEASES}/tag/v{__version__}",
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


def _steps(version: str) -> dict | None:
    """The steps of a release; None when it does not say them, or cannot be asked now."""
    request = urllib.request.Request(STEPS.format(version=version), headers={"user-agent": "rushes"})
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310 - the constant https address above
            return known_steps(json.loads(answer.read(MAX_BYTES)))
    except (OSError, ValueError) as e:
        log(f"update check: what {version} changes is not known ({e})")
        return None


def steps() -> dict | None:
    """The steps of the newest release, as the last check found them."""
    return known_steps(_saved().get("steps"))


def wait_for_edits(steps: dict | None, on: bool) -> None:
    """ "Update after this edit": the desktop app's update waits for the edits it would make again. ``steps``: those of the
    version that waits. On disk, so an engine that starts anew still knows it, and only for the Rushes that waits."""
    _save({"wait": {"for": __version__, "steps": steps} if on else None})


def waiting() -> dict | None:
    """What the update that waits is made from, ``{"steps": ...}``; None when none waits."""
    wait = _saved().get("wait")
    if not isinstance(wait, dict) or wait.get("for") != __version__:
        return None
    return {"steps": known_steps(wait.get("steps"))}


def check(auto: bool = False) -> dict[str, Any]:
    """Ask GitHub now, and keep the answer. ``auto``: only when that is switched on and a day has passed."""
    now = state()
    if now["method"] == "menu":
        return now  # the app looks for itself: latest.json of the newest release, whose files are signed (the list is not)
    if auto and (not now["auto"] or (now["checked"] and 0 <= time.time() - now["checked"] < AUTO_EVERY_S)):
        return now
    try:
        found = _ask()
        version = str(found["tag_name"]).removeprefix("v")
        if key(version) is None:
            raise ValueError(f"a release called {version!r}")
    except (OSError, ValueError, KeyError, TypeError) as e:
        log(f"no update check: {e}")
        limited = isinstance(e, urllib.error.HTTPError) and e.code in (403, 429)
        why = "GitHub asks to wait. Try again in an hour." if limited else "GitHub could not be reached."
        return now | {"why": why}
    more = {"steps": _steps(version) if newer(version) else None}
    _save({"checked": int(time.time()), "newest": version, "summary": summary(found.get("body") or ""), **more})
    return state()
