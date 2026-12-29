"""Local versions selected by one atomic pointer. The empty slot is the original registry installation.

Invariants:
- A project can name a previously tested version but never a path or a download. Test: tests/test_updates.py::test_approved
- A switch cannot race an edit or a paired job. Test: tests/test_updates.py::test_busy
"""

from __future__ import annotations

import contextlib
import errno
import time
import uuid
from collections.abc import Generator
from contextvars import ContextVar
from pathlib import Path

from . import cache, tools, util
from . import update_catalogue as catalogue
from .contract import RushesError

_selection: ContextVar[dict | None] = ContextVar("rushes_versions", default=None)


def active() -> dict:
    try:
        return util.jload(catalogue.folder() / "active.json")
    except FileNotFoundError:
        return {}


def publish(records: dict) -> None:
    util.jsave(catalogue.folder() / "active.json", records)


def current(eid: str) -> str:
    selection = _selection.get()
    if selection is not None and eid in selection:
        return selection[eid]
    return active().get(eid, {}).get("current", "")


def snapshot() -> dict:
    return {eid: row["current"] for eid, row in active().items() if row.get("current")}


@contextlib.contextmanager
def using(slots: dict) -> Generator[None, None, None]:
    token = _selection.set({**(_selection.get() or {}), **slots})
    try:
        yield
    finally:
        _selection.reset(token)


def for_run(outdir: Path) -> dict:
    here = active()
    if (outdir.name, outdir.parent.name) == ("draft", "work"):
        outdir = outdir.parent.parent
    if not (path := outdir / "storyboard.json").is_file():
        return {eid: info["current"] for eid, info in here.items() if info.get("current")}
    pins = util.jload(path).get("versions", {})
    if not isinstance(pins, dict):
        raise RushesError("bad_input", "The approved versions are unreadable.")
    for eid, slot in pins.items():
        # Graphics have their own proof per part, including a permitted fallback when the plugin is gone.
        if eid.startswith("graphics/"):
            continue
        if not slot or slot not in here.get(eid, {}).get("tested", {}).values():
            raise RushesError("missing_tool", f"The approved version of {eid} is missing. Check Settings, Updates.")
    return {eid: pins[eid] if pins.get(eid) in info["tested"].values() else "" for eid, info in here.items()}


def directory(slot: str) -> Path:
    if not isinstance(slot, str) or not catalogue.HASH.fullmatch(slot):
        raise RushesError("bad_input", "Unknown update version.")
    return catalogue.folder() / "versions" / slot


def release_at(root: Path, eid: str) -> dict:
    """The child renderer has a private HOME. Resolve only the signed release beside the root supplied by its parent."""
    path = root.parent / "catalogue.json"
    if not path.is_file():
        return {}
    doc = catalogue.verify(util.jload(path), installed=True)
    for row in doc["releases"]:
        if row["id"] == eid and row["system"] == tools._platform() and catalogue.fingerprint(row) == root.parent.name:
            return row
    raise RushesError("missing_tool", "This version does not match its signed list.")


def plugin_fields(root: Path, eid: str) -> dict:
    row = release_at(root, eid)
    if not row:
        return {}
    fields = {"version": row["version"], "revision": root.parent.name, "files": {"tree_sha256": row["tree_sha256"]}}
    if eid == "graphics/bloodshot":
        # Only a reviewed film that can *also* supply a coverage mask may offer acceleration.
        # Recompute the signed tree before advertising a new device in the manifest or probing it.
        from . import plugin_inventory  # noqa: PLC0415

        marker = root / "gpu-overlay"
        if marker.is_file() and not marker.is_symlink() and marker.stat().st_size == 2 and marker.read_bytes() == b"1\n":
            files, _ = plugin_inventory._files(root)
            if plugin_inventory._pinned({"id": eid, **fields}, files, root):
                fields["backends"] = ("gpu", "cpu")
    return fields


def approved(choice: dict) -> dict:
    """Resolve a frozen renderer through the installer's local history, never a project-provided location."""
    eid = choice["id"]
    history = active().get(eid, {}).get("tested", {})
    slot = history.get(choice.get("version"))
    return {eid: slot} if slot is not None else {}


def speech(model: str) -> tuple[Path, dict] | None:
    from .engines.asr import MODEL_REVISIONS

    if model not in MODEL_REVISIONS:
        return None
    eid = "speech/" + ("large-v3-turbo" if model == "turbo" else model)
    if installed := selected(eid):
        return installed
    if why := catalogue.withdrawal(eid, MODEL_REVISIONS[model]):
        raise RushesError("missing_tool", why)
    return None


def selected(eid: str, *, listing: bool = False) -> tuple[Path, dict] | None:
    if not (slot := current(eid)):
        return None
    root = directory(slot) / "files"
    row = release_at(root, eid)
    if not row or (not listing and catalogue.withdrawal(eid, row["version"])):
        raise RushesError("missing_tool", "The tested version is missing or was withdrawn. Check Settings, Updates.")
    if not listing:
        verify_files(root, row["files"])
    return root, row


def verify_files(root: Path, files: list[dict]) -> None:
    """Hash once per file identity in this process. A matching size and an old stamp alone cannot approve new bytes."""
    from . import plugin_inventory

    for f in files:
        path = root / f["name"]
        if path.is_symlink() or not path.is_file() or plugin_inventory._file(path) != f["sha256"]:
            raise RushesError("missing_tool", "The tested files have changed. Check Settings, Updates.")


@contextlib.contextmanager
def job() -> Generator[None, None, None]:
    """Many simultaneous readers. OS locks release on process death, unlike a persisted busy flag."""
    base = catalogue.folder()
    marker = base / "jobs" / uuid.uuid4().hex
    with contextlib.ExitStack() as held:
        try:
            with cache.file_lock(base / "switch.lock"):
                held.enter_context(cache.file_lock(marker))
        except OSError as exc:
            # An offline, read-only installation has no installer to race. Never hide a failed edit.
            if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM) or active():
                raise
            yield
            return
        try:
            yield
        finally:
            held.close()
            with contextlib.suppress(PermissionError):
                marker.unlink(missing_ok=True)


def busy() -> None:
    raise RushesError("locked", "Wait for the current job to finish, then try again.")


@contextlib.contextmanager
def idle(*, wait: bool = False) -> Generator[None, None, None]:
    base = catalogue.folder()
    while True:
        with contextlib.ExitStack() as held:
            try:
                held.enter_context(cache.file_lock(base / "switch.lock", waiting=busy))
                for marker in (base / "jobs").glob("*"):
                    with cache.file_lock(marker, waiting=busy):
                        pass
                    marker.unlink(missing_ok=True)
            except RushesError:
                if not wait:
                    raise
            else:
                yield
                return
        # Let nested jobs start and finish while waiting for their parent to release the last reader.
        time.sleep(0.25)
