"""Which Rushes runs here, how this installation is updated, and whether GitHub has a newer release.

The desktop app updates itself (desktop/src-tauri/src/update.rs) and then ``method()`` is ``menu``: this module never asks
GitHub in that case. Every other installation is updated by its package manager, so Rushes only says that there is a newer
version and names the one command. It asks GitHub when the person presses Check for updates, or once a day while the
studio is open if they switched that on. It is off at first. The request says nothing about the person or their videos.
"""

from __future__ import annotations

import contextlib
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
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from . import __version__, settings
from .cache import file_lock
from .readiness import update_method
from .util import jload, jsave, log

PROJECT = "https://github.com/jordanallenlewis/rushes"
LATEST = PROJECT.replace("github.com", "api.github.com/repos") + "/releases/latest"  # never a pre-release
RELEASES = f"{PROJECT}/releases"
MAX_BYTES = 1 << 20
AUTO_EVERY_S = 24 * 3600
SUMMARY_MAX = 240
LEFT_S = 7 * 24 * 3600  # a review nobody touched for this long holds no update back; its steps are kept all the same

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


def _update_runs(root: Path) -> Iterator[Path]:
    """A projects folder can itself be a take. Custom --out folders have no fixed name."""
    for folder, dirs, files in os.walk(root):
        here = Path(folder)
        if (
            here.name == "work"
            and "draft" in dirs
            and (here.parent.parent.name == "_rushes" or (here.parent / "state.json").exists())
        ):
            dirs.remove("draft")  # the draft of the run above: one edit, not two
        if here.name == "_rushes" and ".trash" in dirs:
            dirs.remove(".trash")
        if ".stages" in dirs and (here.name == "_rushes" or "state.json" in files):
            dirs.remove(".stages")
        dirs.sort()
        if here.parent.name == "_rushes" or "state.json" in files or ".lock" in files:
            yield here


def _begun(root: Path, run: Path) -> tuple[PurePosixPath, PurePosixPath] | None:
    """The project folder and the run folder as the newest run in ``run`` had them; None where it left no record."""
    from .serve.guard import Refused, open_beneath  # noqa: PLC0415

    try:
        rel = (run / "work/events.ndjson").relative_to(root).as_posix()
        with open(open_beneath(root, rel), encoding="utf-8") as f:
            start = json.loads(f.readline(MAX_BYTES))
    except (Refused, OSError, ValueError, RecursionError):
        return None
    if not isinstance(start, dict) or start.get("type") != "run_start":
        return None
    take, out = start.get("take"), start.get("outdir")
    if not isinstance(take, str) or not take or not isinstance(out, str) or not out:
        return None
    return PurePosixPath(take.replace("\\", "/")), PurePosixPath(out.replace("\\", "/"))


def _touched(run: Path) -> float:
    """When the edit last went on: a step, a sign-off, an approval, a new storyboard, or what the person changed or said."""
    files = [run / name for name in ("state.json", "signoff.json", "storyboard.json", "work/storyboard/proposal.json")]
    if run.parent.name == "_rushes":
        files += [run.parent.parent / name for name in ("edits.json", "feedback.json", "thread.json")]
    last = 0.0
    for file in files:
        with contextlib.suppress(OSError):
            last = max(last, file.lstat().st_mtime)
    return last


def _has_footage(folder: Path) -> bool:
    from .stages.ingest import media_files  # noqa: PLC0415

    try:
        return (folder / "_rushes/start.json").is_file() or bool(media_files(folder))
    except OSError:
        return False


def _project(root: Path, run: Path, recorded: object) -> tuple[Path | None, str]:
    """The project folder ``run`` lies in, None when it lies elsewhere (``--out``), and what the project's folder is called.
    A path in a record is from before the folder was renamed or moved: where it says that the run lay in its project, the
    folder of today counts. ``recorded``: the project folder in state.json, for a run that left no record of its start."""
    own = run.parent.parent if run.parent.name == "_rushes" else None
    if begun := _begun(root, run):
        take, out = begun
        inside = out.parts[len(take.parts) :] if out.is_relative_to(take) else ()
        if inside and run.parts[-len(inside) :] == inside:
            folder = run.parents[len(inside) - 1]
            return folder, folder.name
        if own is not None and len(inside) == 2 and inside[0] == "_rushes":  # the run folder has another name now, too
            return own, own.name
        return None, take.name or run.name
    name = PurePosixPath(recorded.replace("\\", "/")).name if isinstance(recorded, str) else ""
    if own is not None and (not name or name == own.name or _has_footage(own)):
        return own, own.name
    return None, name or run.name


def pending_edits(root: Path, live: set[tuple[str, str]] | None = None) -> list[dict]:
    """Edits an update must wait for, including runs started outside the studio or held across a restart.

    Read the lock first. A process lets go of it only after writing its review stop. A stale lock file or a
    "running" record left by a crash is not a reason to wait. Only return project names and step names: ``take`` is the
    project's folder, ``name`` what the studio calls it.
    """
    from . import projects, signoff  # noqa: PLC0415
    from .pipeline import STAGE_NAMES, STATE_SCHEMA, finished_record  # noqa: PLC0415
    from .profiles import name_problem  # noqa: PLC0415
    from .serve.guard import Refused, open_beneath  # noqa: PLC0415
    from .serve.runs import _lock_held  # noqa: PLC0415

    edits = []
    live = live or set()
    seen = set()
    for run in _update_runs(root):
        standard = run.parent.name == "_rushes" and not name_problem(run.name)
        take, profile = run.parent.parent.name, run.name
        if standard:
            seen.add((take, profile))
        active = (standard and (take, profile) in live) or (not (run / ".lock").is_symlink() and _lock_held(run))
        try:
            with open(open_beneath(root, (run / "state.json").relative_to(root).as_posix()), encoding="utf-8") as f:
                state = json.load(f)
        except (Refused, OSError, ValueError, RecursionError):
            state = {}
        if not isinstance(state, dict):
            state = {}
        known = state.get("schema") in (STATE_SCHEMA, 2)
        if not standard and not active and not known:
            continue
        folder: Path | None = run.parent.parent if standard else None
        if known or not standard:
            folder, take = _project(root, run, state.get("take"))
            profile = state.get("profile") or (profile if standard else "custom")
            if name_problem(profile):
                profile = "custom"
        stages = state.get("stages", {})
        if not isinstance(stages, dict):
            stages = {}
        records = {n: stages[n] for n in STAGE_NAMES if isinstance(stages.get(n), dict)}
        held = [r for r in records.values() if r.get("status") == "held"]
        if active:
            reason = "running"
        elif held:
            # Older builds recorded the gate's message without a separate reason.
            signing = any(r.get("waits_for") == "signoff" or str(r.get("error", "")).startswith(signoff.SAYS) for r in held)
            reason = "signoff" if signing else "storyboard"
        elif not stages and not (run / "storyboard.json").exists():
            # The studio can make a storyboard separately, before the first pipeline step.
            try:
                with open(open_beneath(root, (run / "work/storyboard/proposal.json").relative_to(root).as_posix()), "rb"):
                    reason = "storyboard"
            except Refused:
                continue
        else:
            continue
        if not active and time.time() - _touched(run) > LEFT_S:
            continue
        steps = [n for n, r in records.items() if finished_record(r)]
        # the studio lists a project by the name a person or its video gave it, and so does this
        name = projects.display_name(take, run)["name"] if standard and folder == run.parent.parent else take
        edits.append({"take": take, "name": name, "profile": profile, "reason": reason, "steps": steps})
    # a project behind a link is not looked into, but the studio knows that it runs
    edits += [{"take": t, "name": t, "profile": p, "reason": "running", "steps": []} for t, p in sorted(live - seen)]
    return edits


def for_edits(state: dict, edits: list[dict]) -> dict:
    """A manual install is offered only when the same projects the app waits for are clear."""
    if not edits:
        return state
    how = "Update after this edit" if len(edits) == 1 else "Update after these edits"
    return state | {"edits": edits, "command": "", "how": how}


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
    _save({"checked": int(time.time()), "newest": version, "summary": summary(found.get("body") or "")})
    return state()
