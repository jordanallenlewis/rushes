"""Local plugin inventory. Reading it never launches a renderer, probes Node or downloads anything.

Invariants:
- A private copy is ready only while its files, helpers, manifest and passing sample agree. Test: tests/test_plugin_inventory.py::test_receipt
- Adding packages for other systems preserves a tested film. Test: tests/test_plugin_inventory.py::test_linux_film_receipt
- New desktop packages leave both Linux text receipts unchanged. Test: tests/test_plugin_inventory.py::test_linux_text_receipts
- Setup reserves only missing downloads for a pinned system. Test: tests/test_plugin_inventory.py::test_text_systems
- Cinetic and Bloodshot bind their glow effects to the installed OpenCV build. Test: tests/test_plugin_inventory.py::test_glow_helpers
- A personal copy is never a managed install. Test: tests/test_plugin_inventory.py::test_personal
- Setup suggests only reviewed CPU builds that fit together. Test: tests/test_plugin_inventory.py::test_setup_space
- A local film awaiting release stays out of Setup. Test: tests/test_plugin_inventory.py::test_pending_film_is_manual_only
- A missing Bloodshot package never falls back to another system. Test: tests/test_bloodshot.py::test_no_package
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import sys
import time
from functools import lru_cache
from importlib import metadata
from pathlib import Path

from . import cinetic_wheels, copies, hardware, tools, update_catalogue, util, versions
from .contract import RushesError
from .engines.ports import is_permissive
from .plugin_catalogue import catalogue, plugin


def managed_dir(eid: str) -> Path:
    """The installer's own files, separate from existing installs and from all project settings."""
    return _root(plugin(eid))


def _root(spec: dict) -> Path:
    if slot := versions.current(spec["id"]):
        return versions.directory(slot) / "files"
    return original_dir(spec["id"])


def original_dir(eid: str) -> Path:
    name = eid.split("/")[1]
    return util.user_data_dir() / "plugins" / name / "files"


def receipt_path(eid: str) -> Path:
    return managed_dir(eid).parent / "tested.json"


def _personal(eid: str) -> bool:
    if eid == "graphics/bloodshot":
        # The upstream CLI is a viewer. Only the reviewed film can draw this overlay.
        return False
    if eid == "graphics/cinetic":
        from .engines.graphics_cinetic import NEEDED, candidate_dirs  # noqa: PLC0415

        return any(all((folder / name).is_file() for name in NEEDED) for folder in candidate_dirs())
    return tools.hyperframes_bin(tools.install_dir()).is_file()


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _manifest_digest(spec: dict) -> str:
    # The list of other platforms is for display. Preserve both original and signed Linux receipts.
    if spec["id"] in ("graphics/cinetic", "graphics/hyperframes") and tools._platform() == "linux-x64":
        spec = dict(spec, systems=["linux-x64"])
    # The Bloodshot licence hash is already in the file list.
    if spec["id"] == "graphics/bloodshot" and "system" in spec["files"]:
        pins = spec["files"]
        files = {k: pins[k] for k in ("archive_sha256", "contents")}
        spec = dict(spec, systems=[pins["system"]], files=files, licence_sha256="")
    return _digest(spec)


@lru_cache(maxsize=32768)
def _hash(path: Path, identity: tuple[int, ...]) -> str:
    # Reuse only this process's full-file reads while the same inode and change times remain.
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _file(path: Path) -> str:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular file")
    return _hash(path, (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def _files(root: Path) -> tuple[dict[str, str], int]:
    """A content inventory with private paths replaced by relative names. Never descend through links."""
    files = {}
    size = 0
    pending = [root]
    while pending:
        folder = pending.pop()
        for path in folder.iterdir():
            name = path.relative_to(root).as_posix()
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                # npm puts relative links to tools in node_modules/.bin. Hash the link and its target.
                target = path.readlink()
                if target.is_absolute() or not path.resolve(strict=True).is_relative_to(root.resolve()) or not path.is_file():
                    raise ValueError("Unexpected link in plugin")
                files[name] = _digest(["link", str(target)])
            elif stat.S_ISDIR(info.st_mode):
                if getattr(info, "st_reparse_tag", 0):
                    raise ValueError("Unexpected junction in plugin")
                if name != "cache":
                    pending.append(path)
            else:
                files[name] = _file(path)
                size += info.st_size
    if not size:
        raise ValueError("Empty plugin")
    return files, size


def _pinned(spec: dict, files: dict, root: Path) -> bool:
    pins = spec["files"]
    if spec["id"] == "graphics/bloodshot":
        from .engines.bloodshot import FILES, PROGRAM  # noqa: PLC0415

        if not FILES <= files.keys() or not os.access(root / PROGRAM, os.X_OK):
            return False
        if "tree_sha256" not in pins:
            return files == pins.get("contents")
    if "tree_sha256" in pins:
        if spec["id"] == "graphics/cinetic" and not {"scripts/kinetic.py", "scripts/lettering.py", "LICENSE"} <= files.keys():
            return False
        if spec["id"] == "graphics/hyperframes":
            if util.jload(root / tools.MANIFEST) != tools.bundled_runtime(root):
                return False
            files = {k: v for k, v in files.items() if k != tools.MANIFEST}
        return _digest(files) == pins["tree_sha256"]
    if spec["id"] == "graphics/cinetic":
        system = tools._platform()
        if system != "linux-x64" and (
            files.get("LICENSE") != spec["licence_sha256"] or not cinetic_wheels.verify_licences(system, files)
        ):
            return False
        return all(files.get(f"scripts/{name}") == digest for name, digest in pins.items())
    man = util.jload(root / tools.MANIFEST)
    browser = Path(man["chrome"])
    if not browser.is_file() or not browser.resolve().is_relative_to(root.resolve()):
        return False
    if "node_sha256" in pins:
        system = tools._platform()
        # The installer records absolute paths even when RUSHES_DATA is relative.
        root = root.absolute()
        node = tools.private_node_bin(pins["node"], system)
        if (
            Path(man["node"]) != node.absolute()
            or not tools.private_node_ready(system)
            or man["chrome_version"] != pins["chrome"]
            or browser.name != ("chrome-headless-shell.exe" if system == "win-x64" else "chrome-headless-shell")
        ):
            return False
    prefix = browser.parent.relative_to(root).as_posix() + "/"
    lines = "".join(
        f"{name.removeprefix(prefix)}\0{files[name]}\n"
        for name in sorted(files)
        if name.startswith(prefix) and Path(name).name not in {"debug.log", "chrome_debug.log"}
    )
    return (
        hashlib.sha256(lines.encode()).hexdigest() == man["chrome_digest"]
        and man["chrome_digest"] in pins["browser_sha256"]
        and man["lock_sha256"] == files.get("package-lock.json") == pins["package-lock.json"]
        and tools.hyperframes_bin(root).is_file()
        and util.jload(root / "node_modules" / "hyperframes" / "package.json")["version"] == spec["version"]
    )


def _helpers(eid: str, root: Path) -> dict[str, str]:
    """Shared runtimes stay on the machine. Bind readiness to the bytes used by the installer test."""
    from .fonts import BOLD, MEDIUM, REGULAR  # noqa: PLC0415

    files = {"python": _file(Path(sys.executable))}
    if eid != "graphics/bloodshot":
        files.update({p.name: _file(p) for p in (REGULAR, MEDIUM, BOLD)})
    for name in ("ffmpeg", "ffprobe"):
        path = shutil.which(name)
        if not path:
            raise ValueError("Missing FFmpeg")
        files[name] = _file(Path(path))
    if eid == "graphics/hyperframes":
        node = Path(util.jload(root / tools.MANIFEST)["node"])
        if not node.is_absolute():
            raise ValueError("Unexpected HyperFrames runtime")
        files["node"] = _file(node)
    else:
        # Private wheels under files/python are part of the full file inventory.
        shared = (
            ("numpy",) if eid == "graphics/bloodshot" or (root / "python").is_dir() else ("skia-python", "uharfbuzz", "numpy")
        )
        # Title waves and orbit use the studio's own OpenCV. Several wheels can supply cv2.
        opencv = hardware.opencv_distributions()
        if not opencv:
            raise ValueError("Missing OpenCV")
        for name in (*shared, *opencv):
            parts = metadata.files(name)
            if not parts:
                raise ValueError("Missing Python helper")
            files[name] = _digest({str(p): _file(Path(p.locate())) for p in parts if p.suffix != ".pyc" and ".." not in p.parts})
    return files


def _safe_root(root: Path) -> bool:
    return all(
        not p.is_symlink() and not (p.exists() and getattr(p.lstat(), "st_reparse_tag", 0))
        for p in (root, root.parent, root.parent.parent)
    )


def record_test(eid: str, sample: Path) -> None:
    """Called only by the trusted installer after validating the downloaded files and the actual sample."""
    root = managed_dir(eid)
    if not _safe_root(root) or not sample.is_file() or not sample.stat().st_size:
        raise ValueError("Missing plugin or sample")
    files, _ = _files(root)
    spec = plugin(eid) | versions.plugin_fields(root, eid)
    if not _pinned(spec, files, root):
        raise ValueError("The plugin does not match the reviewed release")
    receipt = {
        "id": eid,
        "version": spec["version"],
        "manifest_sha256": _manifest_digest(spec),
        "files": files,
        "helpers": _helpers(eid, root),
        "sample_sha256": _file(sample),
        "tested_at": util.now(),
        "system": tools._platform(),
    }
    util.jsave(receipt_path(eid), receipt)


def _read(eid: str, root: Path) -> dict:
    try:
        path = root.parent / "tested.json"
        if not path.is_symlink():
            data = util.jload(path)
            if (
                isinstance(data, dict)
                and data.get("id") == eid
                and isinstance(data.get("files"), dict)
                and data["files"]
                and isinstance(data.get("helpers"), dict)
                and isinstance(data.get("version"), str)
                and re.fullmatch(r"[\w.+-]{1,100}", data["version"])
                and isinstance(data.get("sample_sha256"), str)
                and re.fullmatch(r"[a-f0-9]{64}", data["sample_sha256"])
                and isinstance(data.get("manifest_sha256"), str)
                and re.fullmatch(r"[a-f0-9]{64}", data["manifest_sha256"])
            ):
                time.strptime(data["tested_at"], "%Y-%m-%dT%H:%M:%SZ")
                return data
    except (KeyError, OSError, TypeError, ValueError):
        pass
    return {}


def _room(path: Path) -> tuple[int, int]:
    existing = next(p for p in (path, *path.parents) if p.exists())
    free, keep = copies.disk_room(existing)
    return existing.stat().st_dev, free - keep


def _why(spec: dict, root: Path, ready: bool, work: Path | None) -> str:
    system = tools._platform()
    if system == "darwin-arm64":
        major = platform.mac_ver()[0].partition(".")[0]
        minimum = 11 if spec["id"] == "graphics/cinetic" else 13
        if major.isdigit() and int(major) < minimum:
            return f"{spec['name']} needs macOS {minimum} or newer."
    pins = spec["files"]
    download = spec["download_bytes"]
    if spec["id"] == "graphics/bloodshot" and not ready and "tree_sha256" not in pins and pins.get("reviewed") is not True:
        from .engines import bloodshot

        try:
            bloodshot.package_path(spec)
            download = 0  # A package awaiting release must already be on disk.
        except RushesError as exc:
            return exc.message
        except OSError:
            return "Rushes could not read the Bloodshot package on this computer."
    if system not in spec["systems"]:
        return f"{spec['name']} has no tested build for this system and processor."
    if system != "linux-x64" and "tree_sha256" not in pins:
        if spec["id"] == "graphics/cinetic" and not spec["wheel_lock_sha256"]:
            return "Cinetic needs a standard 64-bit build of CPython 3.11 through 3.15 with matching packages."
        if spec["id"] == "graphics/hyperframes" and "node_sha256" not in pins:
            return "HyperFrames has no matching browser and Node package for this computer."
    if not _safe_root(root):
        return "The plugin folder is a link. Choose a local folder for Rushes."
    if not all(shutil.which(name) for name in ("ffmpeg", "ffprobe")):
        return "Install FFmpeg and ffprobe first."
    if spec["id"] == "graphics/cinetic" and (sys.implementation.name != "cpython" or not (11 <= sys.version_info.minor <= 15)):
        return "The Cinetic plugin needs CPython 3.11 through 3.15."
    if hardware.free_memory_bytes() < spec["mem_gb"] * 1024**3:
        return f"Free at least {spec['mem_gb']:g} GB of memory to use this plugin."
    need = 0 if ready else download + spec["installed_estimate_bytes"]
    disks: dict[int, tuple[int, int]] = {}
    try:
        for path, amount in ((root, need), (work or root, spec["temp_bytes"])):
            if not amount:
                continue
            device, room = _room(path)
            disks[device] = (room, disks.get(device, (0, 0))[1] + amount)
    except (OSError, StopIteration):
        return "Rushes could not check free disk space."
    for available, required in disks.values():
        if required > available:
            return f"Free another {copies.size(required - available)} of disk space to use this plugin."
    return ""


def _runtime_problem(eid: str) -> str:
    """Check prerequisites of the reviewed Linux builds without loading libraries or launching programs."""
    if sys.platform != "linux":
        return ""
    try:
        libc = os.confstr("CS_GNU_LIBC_VERSION") or ""
    except (ValueError, OSError):
        libc = ""
    # The Skia wheel and private Node binary target glibc 2.28. The native film needs 2.27.
    minor = 27 if eid == "graphics/bloodshot" else 28
    version = re.match(r"glibc (\d+)\.(\d+)", libc)
    if not version or tuple(map(int, version.groups())) < (2, minor):
        return f"This plugin needs GNU C Library 2.{minor} or newer."
    # Minimal Linux systems often omit what Chrome Headless Shell and Skia load.
    needs = {
        "graphics/hyperframes": (
            ("libnspr4.so", "libnss3.so", "libnssutil3.so"),
            "The HyperFrames browser needs the NSS and NSPR libraries.",
        ),
        "graphics/cinetic": (("libEGL.so.1",), "Cinetic needs the EGL library. On Debian and Ubuntu install libegl1."),
    }
    if eid in needs:
        names, problem = needs[eid]
        paths = [p for p in os.environ.get("LD_LIBRARY_PATH", "").split(os.pathsep) if os.path.isabs(p)]
        paths += ["/lib", "/lib64", "/usr/lib", "/usr/lib64", "/lib/x86_64-linux-gnu", "/usr/lib/x86_64-linux-gnu"]
        if not all(any((Path(path) / name).is_file() for path in paths) for name in names):
            return problem
    return ""


def _setup_problem(row: dict) -> str:
    if not (row["ready"] or row["installable"]) or row["files"].get("reviewed") is False:
        return row["reason"] or "Unavailable on this computer."
    if row["tier"] != "core" or not is_permissive(row["licence"]) or row["cost"]:
        return "Check this plugin’s licence and cost before installing it."
    # The three reviewed builds render and pass their installation test on the CPU.
    # A working graphics encoder cannot establish support for a GPU-only renderer.
    if "cpu" not in row["backends"] or row["vram_gb"]:
        return "This renderer needs a graphics card that Setup has not tested."
    if row.get("hidden") or row.get("disconnected"):
        return "You turned this plugin off in Settings."
    if not row["ready"]:
        if row["managed"] or _root(row).exists():
            return "Check the existing copy in Settings before replacing it."
        if row.get("busy"):
            return "Wait for the current job to finish."
        return _runtime_problem(row["id"])
    return ""


def setup_options(rows: list[dict]) -> None:
    """Annotate the owner's inventory. Reserve space for the whole selection in catalogue order."""
    reserved: dict[int, int] = {}
    for row in rows:
        disk = available = 0
        reason = _setup_problem(row)
        if not reason:
            try:
                disk, available = _room(_root(row))
            except (OSError, StopIteration):
                reason = "Rushes could not check free disk space."
        eligible = not reason
        if eligible:
            need = row["temp_bytes"]
            if not row["ready"]:
                need += row["download_bytes"] + row["installed_estimate_bytes"]
            total = reserved.get(disk, 0) + need
            if row["personal"] and not row["ready"]:
                reason = "You already have a personal copy."
            elif total > available:
                reason = "There isn’t enough disk space for all these plugins."
            else:
                reserved[disk] = total
        row.update(
            setup_eligible=eligible,
            setup_suggested=not reason,
            setup_reason=reason,
            setup_disk=disk,
            setup_available_bytes=available,
        )


def setup_suggestions(selected: list[str]) -> list[str]:
    """Freeze only tested choices when creating a project, never an installer request or a grant."""
    from . import plugin_preferences  # noqa: PLC0415

    result = []
    for eid in selected:
        try:
            row = status(eid) | plugin_preferences.preference(eid)
            if row["ready"] and not _setup_problem(row):
                result.append(eid)
        except (OSError, ValueError, RushesError):
            # An interrupted install or a plugin no longer in the catalogue cannot block a first edit.
            continue
    return result


def status(eid: str, *, work: Path | None = None) -> dict:
    """One local offer, with no private paths. Only ready can draw and only installable can offer Install."""
    return _status(plugin(eid), work)


def _status(spec: dict, work: Path | None) -> dict:
    eid = spec["id"]
    root = _root(spec)
    personal = _personal(eid)
    problem = ""
    if versions.current(eid):
        try:
            release = versions.release_at(root, eid)
            if not release or any(release[k] != spec[k] for k in ("adapter", "licence", "terms")):
                raise ValueError
            spec = spec | versions.plugin_fields(root, eid)
        except (ValueError, OSError, RushesError):
            problem = "This version is missing or could not be verified. Check Settings, Updates."
    receipt = _read(eid, root) if _safe_root(root) else {}
    installed = 0
    state, reason = "install", ""
    if receipt:
        state, reason = "unverified", "The plugin or its helpers changed. Install a verified copy."
        try:
            files, installed = _files(root)
            if files == receipt["files"]:
                if receipt["manifest_sha256"] != _manifest_digest(spec) or receipt["version"] != spec["version"]:
                    state, reason = "update", "A different version has been tested with this Rushes release."
                elif (
                    receipt.get("system") == tools._platform()
                    and _pinned(spec, files, root)
                    and receipt["helpers"] == _helpers(eid, root)
                ):
                    state, reason = "ready", ""
        except (KeyError, OSError, TypeError, ValueError, RuntimeError, metadata.PackageNotFoundError):
            pass
    elif personal or root.exists():
        state, reason = "unverified", "Rushes has not verified this copy."
    verified = state == "ready"
    # Keep the cold installation in the contract. The adapter has a private home and cannot see shared downloads.
    if not verified and eid == "graphics/hyperframes" and "node_sha256" in spec["files"]:
        system = tools._platform()
        if tools.private_node_ready(system, installing=True):
            build = tools.HYPERFRAMES_BUILDS[system]
            spec = dict(
                spec,
                download_bytes=spec["download_bytes"] - build["node_download_bytes"],
                installed_estimate_bytes=spec["installed_estimate_bytes"] - build["node_installed_bytes"],
            )
        elif tools.private_node_bin(spec["files"]["node"], system).is_file():
            problem = "The private Node or its npm files have changed. " + tools.NODE_REPAIR
    pending = spec["files"].get("reviewed") is False
    if why := problem or update_catalogue.withdrawal(eid, spec["version"]) or _why(spec, root, verified, work):
        state, reason = "unavailable", why
    elif pending and not reason:
        reason = "This copy of Bloodshot is for local testing only."
    # HyperFrames records absolute browser and Node paths in its local install record.
    # That file must match here, but those paths do not identify the runtime on another machine.
    program = {k: v for k, v in receipt.get("files", {}).items() if k != tools.MANIFEST}
    return {
        **spec,
        "state": state,
        "ready": state == "ready",
        "installable": state in {"install", "update", "unverified"},
        "reason": reason,
        "personal": personal,
        "managed": bool(receipt),
        "installed_bytes": installed,
        "installed_version": receipt.get("version", ""),
        "download_bytes": 0 if verified or pending else spec["download_bytes"],
        "files_sha256": _digest([program, receipt["helpers"]]) if verified else "",
        "sample_sha256": receipt.get("sample_sha256", "") if verified else "",
        "tested_at": receipt.get("tested_at", "") if verified else "",
        "shared": ["FFmpeg", "Python", "Node" if eid == "graphics/hyperframes" else "NumPy"],
    }


def for_choice(choice: dict, work: Path) -> dict:
    with versions.using(versions.approved(choice)):
        return status(choice["id"], work=work)


def inventory(*, work: Path | None = None) -> list[dict]:
    return [_status(spec, work) for spec in catalogue()]
