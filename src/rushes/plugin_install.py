"""Trusted recipes for the studio's existing installer and the first-choice tools command.

Invariants:
- A job and a change to the plugin it uses cannot overlap. Test: tests/test_plugin_install.py::test_install_and_remove
- Neither a failed sample nor a broken download can replace a working copy. Test: tests/test_plugin_install.py::test_failed_update
- Personal installs and shared programs are never removed. Test: tests/test_plugin_install.py::test_install_and_remove
- Each desktop install uses its own locked helpers. Test: tests/test_plugin_install.py::test_desktop_helpers
"""

from __future__ import annotations

import hashlib
import tempfile
import urllib.request
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from . import cache, cinetic_wheels, folders, plugin_inventory, tools, update_catalogue, util, versions
from .contract import RushesError
from .plugin_catalogue import WHEEL_LOCK, plugin


def _in_use() -> None:
    raise RushesError("locked", "This plugin is in use. Try again when the job finishes.")


def _lock(eid: str) -> Path:
    plugin(eid)  # validate before deriving the lock name
    root = plugin_inventory.original_dir(eid)
    path = root.parent / "use.lock"
    if not plugin_inventory._safe_root(root) or path.is_symlink():
        raise RushesError("usage", "Rushes cannot change a plugin through a link.")
    return path


@contextmanager
def use(eid: str) -> Generator[None, None, None]:
    """Hold across verification and rendering. Jobs can queue for the same plugin."""
    with cache.file_lock(_lock(eid)):
        yield


def busy(eid: str) -> bool:
    try:
        path = _lock(eid)
        if path.exists():
            with cache.file_lock(path, waiting=_in_use):
                pass
    except (RushesError, OSError):
        return True
    return False


def remove(eid: str) -> None:
    """Remove only the studio copy with an installation receipt. Never follow a personal path."""
    path = _lock(eid)
    with (
        cache.file_lock(update_catalogue.folder() / "install.lock", waiting=_in_use),
        versions.idle(),
        cache.file_lock(path, waiting=_in_use),
    ):
        if not plugin_inventory.status(eid)["managed"]:
            raise RushesError("usage", "Rushes has no copy of this plugin to remove.")
        records = versions.active()
        previous = records.pop(eid, {})
        roots = [plugin_inventory.original_dir(eid)]
        for slot in set(previous.get("tested", {}).values()) - {""}:
            root = versions.directory(slot) / "files"
            if plugin_inventory._safe_root(root) and versions.release_at(root, eid):
                roots.append(root)
        for root in roots:
            if plugin_inventory._safe_root(root) and plugin_inventory._read(eid, root):
                folders.remove_folder(root)
                (root.parent / "tested.json").unlink(missing_ok=True)
        if previous:
            versions.publish(records)


def _download(url: str, digest: str, target: Path) -> None:
    """The two small scripts and their licence are pinned separately from their Python helpers."""
    from .models import _HttpsOnly  # noqa: PLC0415

    request = urllib.request.Request(url, headers={"User-Agent": "rushes-tools"})
    with urllib.request.build_opener(_HttpsOnly()).open(request, timeout=60) as response:
        data = response.read(2 << 20)
    if hashlib.sha256(data).hexdigest() != digest:
        raise RushesError("stage_failed", "A Cinetic file did not match its reviewed copy. Try again later.")
    target.write_bytes(data)


def _cinetic(spec: dict, dest: Path) -> None:
    system = tools._platform()
    lock = WHEEL_LOCK
    if system != "linux-x64":
        wheels = cinetic_wheels.build(system)
        if not wheels or wheels.lock_sha256 != spec["wheel_lock_sha256"]:
            raise RushesError("missing_tool", "Cinetic has no matching Python packages for this computer.")
        lock = wheels.lock
    scripts = dest / "scripts"
    scripts.mkdir(parents=True)
    source = f"https://raw.githubusercontent.com/Leonxlnx/cinetic/{spec['revision']}"
    _download(f"{source}/LICENSE", spec["licence_sha256"], dest / "LICENSE")
    for name in ("kinetic.py", "lettering.py"):
        _download(f"{source}/skills/cinetic-studio/scripts/{name}", spec["files"][name], scripts / name)
    util.log("Installing Cinetic lettering tools.")
    tools._packages("--target", str(dest / "python"), "--only-binary=:all:", "--no-deps", "--require-hashes", "-r", str(lock))


def _prepare(eid: str, dest: Path, root: Path) -> None:
    spec = plugin(eid)
    if eid == "graphics/cinetic":
        _cinetic(spec, dest)
    elif eid == "graphics/bloodshot":
        from .engines import bloodshot  # noqa: PLC0415

        bloodshot.install(spec, dest)
    elif eid == "graphics/hyperframes":
        if tools._platform() == "linux-x64" and not tools.find_node(dest)[0]:
            tools.fetch_node()
        tools.install_hyperframes(directory=dest)
        # The existing installer records absolute paths. Its browser moves with this copy.
        record = util.jload(dest / tools.MANIFEST)
        browser = Path(record["chrome"]).resolve().relative_to(dest.resolve())
        record["chrome"] = str(root.absolute() / browser)
        record["node"] = str(Path(record["node"]).absolute())
        util.jsave(dest / tools.MANIFEST, record)
    else:
        raise ValueError(f"No installer for {eid!r}")


def install(eid: str) -> None:
    """Install or replace a reviewed plugin with explicit consent, without granting permission to use it."""
    from .plugin_render import sample  # noqa: PLC0415
    from .plugin_samples import request  # noqa: PLC0415

    path = _lock(eid)
    with cache.file_lock(update_catalogue.folder() / "install.lock", waiting=_in_use), cache.file_lock(path, waiting=_in_use):
        offer = plugin_inventory.status(eid)
        if offer["ready"]:
            return
        if versions.current(eid):
            raise RushesError("missing_tool", "Restore the previous version in Settings, Updates or remove this plugin first.")
        if not offer["installable"]:
            raise RushesError("missing_tool", offer["reason"])
        root = plugin_inventory.managed_dir(eid)
        if root.exists() and not offer["managed"]:
            raise RushesError("usage", "The plugin folder contains an unknown copy. Move it aside before installing.")
        util.log(f"Preparing {offer['name']} {offer['version']}.")
        with tempfile.TemporaryDirectory(dir=root.parent, prefix=".prepare-") as folder:
            work = Path(folder).absolute()
            new = work / "new"
            previous = work / "previous"
            _prepare(eid, new, root)
            try:
                if root.exists():
                    folders.move_folder(root, previous)
                folders.move_folder(new, root)
                util.log(f"Testing {offer['name']} on an example.")
                scratch = work / "test"
                scratch.mkdir()
                clip = sample(eid, request(eid), scratch)
                plugin_inventory.record_test(eid, clip)
            except BaseException:
                if not new.exists():  # the candidate reached its final path
                    folders.move_folder(root, new)
                if previous.exists():
                    folders.move_folder(previous, root)
                raise
