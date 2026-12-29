"""Compare locally. Only an explicit owner action prepares a complete private release and switches versions.

Invariants:
- Checks do not install. Unknown, personal, restricted and changed-terms copies stay out of Update all. Test: tests/test_updates.py::test_inventory
- A failed sample or interrupted publish leaves the previous set selected. Test: tests/test_updates.py::test_rollback
- No unverified bytes reach the sample. Test: tests/test_updates.py::test_broken_package
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

from . import cache, copies, deps, models, newest, plugin_install, plugin_inventory, speech_model, tools, util, versions
from . import update_catalogue as catalogue
from .contract import RushesError


def _local() -> Iterator[dict]:
    """Discover from receipts and registry stamps only. No programs, model imports or network probes."""
    from .engines.asr import MODEL_REVISIONS

    for p in plugin_inventory.inventory():
        if p["managed"] or p["personal"] or versions.current(p["id"]):
            yield {
                "kind": "plugin",
                "id": p["id"],
                "name": p["name"],
                "installed": p["installed_version"] or None,
                "licence": p["licence"],
                "terms": p["terms"],
                "adapter": p["adapter"],
                "temp": p["temp_bytes"],
                "reason": "" if p["managed"] else "This is your own copy. Update it where you installed it.",
            }
    for m in deps.load_models():
        eid = "model/" + m["id"]
        if versions.current(eid) or models.status(m) == "fetched":
            yield {
                "kind": "model",
                "id": eid,
                "name": m["name"],
                "licence": m["licence"],
                "installed": m["files"][0]["sha256"],
                "names": [f["name"] for f in m["files"]],
                "reason": "" if m["tier"] == "core" and not m.get("unavailable") else "Review this model in Settings, Models.",
            }
    for name, pin in MODEL_REVISIONS.items():
        if name == "turbo":  # alias of large-v3-turbo
            continue
        eid = "speech/" + name
        if versions.current(eid) or speech_model.original_cached(name):
            yield {"kind": "model", "id": eid, "name": f"Speech · {name}", "installed": pin, "licence": "MIT"}
    pins = {r["id"]: r for r in deps.load()}
    deep = util.deep_filter_path()
    if deep.is_file() or versions.current("tool/deepfilternet3"):
        entry = pins["deepfilternet3"]
        pin = entry["files"].get(tools._platform(), {})
        verified = deep.is_file() and plugin_inventory._file(deep) == pin.get("sha256")
        yield {
            "kind": "tool",
            "id": "tool/deepfilternet3",
            "name": "DeepFilterNet",
            "licence": entry["licence"],
            "installed": entry["pinned_version"] if verified else None,
            "reason": "" if verified or versions.current("tool/deepfilternet3") else "Cannot verify this copy.",
            "names": [deep.name],
        }
    for key, name, command in (
        ("ffmpeg", "FFmpeg", "ffmpeg"),
        ("node", "Node", "node"),
        ("whisper-cpp", "Whisper", "whisper-cli"),
        ("auto-editor", "Auto-Editor", "auto-editor"),
        ("ffmpeg-normalize", "FFmpeg Normalize", "ffmpeg-normalize"),
        ("earshot", "earshot", "earshot"),
        ("matanyone-2", "MatAnyone 2", "rushes-engine-matanyone2"),
    ):
        tested = pins.get(key, {}).get("pinned_version")
        private = key == "node" and tested and tools.private_node_bin(tested, tools._platform()).is_file()
        if private or shutil.which(command):
            external = command.startswith("rushes-engine-")
            yield {
                "kind": "plugin" if external else "tool",
                "id": "matte/matanyone2" if external else "tool/" + key,
                "name": name,
                "installed": tested if private else None,
                "tested": tested,
                "reason": "Updated with HyperFrames." if private else "Cannot verify this copy. Its installer handles updates.",
            }
    if plugin_inventory.receipt_path("graphics/hyperframes").is_file():
        yield {"kind": "tool", "id": "tool/chrome", "name": "Chrome", "installed": None, "reason": "Updated with HyperFrames."}


def _compatible(item: dict, row: dict) -> str:
    if item.get("reason"):
        return item["reason"]
    if row["licence"] != item["licence"] or row["terms"] != item.get("terms", ""):
        return f"Review the new terms before installing. {row['licence']} · {row['terms']}"
    if row["version"] == row["from"] or (newest.key(row["from"]) and not newest.newer(row["version"], row["from"])):
        return "This release is not newer."
    names = [f["name"] for f in row["files"]]
    if item["kind"] == "plugin":
        if row["adapter"] != item["adapter"] or names != ["plugin.zip"]:
            return "Update Rushes before updating this plugin."
    elif row["id"].startswith("speech/"):
        required = {"model.bin", "config.json", "tokenizer.json", "check.wav"}
        other = set(names) - required - {"preprocessor_config.json"}
        if not required <= set(names) or other not in ({"vocabulary.txt"}, {"vocabulary.json"}):
            return "This speech model has no matching test."
    elif names != item["names"] or any(n.endswith(".pth") for n in names):
        return "There is no tested installer for this format."
    return ""


def _preferences() -> dict:
    try:
        return util.jload(catalogue.folder() / "choices.json")
    except FileNotFoundError:
        return {}


def _choice(eid: str, choice: dict) -> None:
    util.jsave(catalogue.folder() / "choices.json", _preferences() | {eid: choice})


def _items(doc: dict, valid: bool) -> Iterator[tuple[dict, dict | None]]:
    prefs, installed = _preferences(), versions.active()
    for local in _local():
        eid = local["id"]
        seen = installed.get(eid, {})
        current = seen.get("version", local["installed"])
        previous = seen.get("previous_version")
        pref = prefs.get(eid, {})
        row = catalogue.find(doc, eid, current) if current else None
        reason = local.get("reason", "")
        if row:
            reason = catalogue.withdrawal(eid, row["version"], doc) or _compatible(local, row)
            prior = seen.get("tested", {}).get(row["version"])
            if prior is not None and prior != catalogue.fingerprint(row):
                reason = "That version was already tested with different files."
            if pref.get("failed") == _package(row):
                reason = "The test failed. Rushes kept your previous version."
            if not valid:
                reason = "Check for updates again before installing."
        withdrawn = catalogue.withdrawal(eid, current, doc)
        if not row:
            reason = withdrawn or reason
        if previous and catalogue.withdrawal(eid, previous, doc):
            previous = None
        yield (
            {
                "id": eid,
                "name": local["name"],
                "kind": local["kind"],
                "installed": current,
                "version": row["version"] if row else local.get("tested", current),
                "previous": previous,
                "notes": " ".join(filter(None, [withdrawn, row["notes"]])) if row else "",
                "reason": reason,
                "download_bytes": sum(f["size"] for f in row["files"]) if row else 0,
                "update": bool(row and valid and not reason),
                "pinned": pref.get("keep") is True,
                "later": bool(row and pref.get("later") == row["version"]),
            },
            row,
        )


def _offers() -> tuple[dict, list, str | None]:
    record = catalogue.saved()
    why = record.get("why")
    try:
        doc = catalogue.trusted(record)
        valid = True
    except RushesError as exc:
        why, valid = exc.message, False
        doc = catalogue.trusted(record, installed=True)
    return record, list(_items(doc, valid)), why


def _package(row: dict) -> str:
    """New notes or a different download location do not make a failed package safe to try again."""
    return catalogue.fingerprint({f["name"]: f["sha256"] for f in row["files"]})


def state() -> dict:
    record, offers, why = _offers()
    return {
        "owner": True,
        "revision": catalogue.fingerprint(offers),
        "checked": record.get("checked"),
        "attempted": record.get("attempted"),
        "why": why,
        "items": [item for item, _ in offers],
    }


def preference(eid: str, action: str) -> dict:
    with cache.file_lock(catalogue.folder() / "install.lock", waiting=versions.busy):
        item = next((i for i in state()["items"] if i["id"] == eid), None)
        if not item or (action != "resume" and not item["update"]):
            raise RushesError("usage", "Choose an available update.")
        _choice(eid, {"resume": {}, "keep": {"keep": True}, "later": {"later": item["version"]}}[action])
        return state()


def _plan(eid: str, undo: bool, revision: str | None = None) -> tuple[dict, list[tuple[dict, dict | None]]]:
    record, offers, _ = _offers()
    if revision is not None and revision != catalogue.fingerprint(offers):
        raise RushesError("usage", "The list changed. Review the versions in Settings, Updates.")
    chosen = []
    for item, row in offers:
        if item["id"] != eid and (eid != "all" or undo or item["later"]):
            continue
        eligible = item["previous"] if undo else item["update"] and not item["pinned"]
        if eligible:
            chosen.append((item, row))
    if not chosen:
        raise RushesError("usage", "There is no eligible update for that choice.")
    return record, chosen


def confirm(eid: str, undo: bool, revision: str | None = None) -> str:
    """Bind the supervised job to the exact set and versions the owner chose."""
    return catalogue.fingerprint(_plan(eid, undo, revision)[1])


def _expand(path: Path, dest: Path, row: dict) -> None:
    with zipfile.ZipFile(path) as archive:
        if sum(i.file_size for i in archive.infolist()) != row["unpacked_bytes"]:
            raise ValueError("Unexpected installed size")
        for entry in archive.infolist():
            rel = PurePosixPath(entry.filename)
            if (
                not rel.parts
                or rel.is_absolute()
                or ".." in rel.parts
                or "\\" in entry.filename
                or ":" in entry.filename
                or stat.S_ISLNK(entry.external_attr >> 16)
                or rel.parts[0] in (tools.MANIFEST, "cache")
            ):
                raise ValueError("Unexpected file in plugin")
            if entry.is_dir():
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, target.open("xb") as out:
                shutil.copyfileobj(source, out)
            if entry.external_attr >> 16 & 0o111:
                target.chmod(0o700)
    if row["id"] == "graphics/hyperframes":
        util.jsave(dest / tools.MANIFEST, tools.bundled_runtime(dest))
    if row["id"] == "graphics/bloodshot":
        (dest / ("film.exe" if os.name == "nt" else "film")).chmod(0o700)
    spec = {"id": row["id"], "files": {"tree_sha256": row["tree_sha256"]}}
    if not plugin_inventory._pinned(spec, plugin_inventory._files(dest)[0], dest):
        raise ValueError("Unexpected plugin files")


def _prepare(row: dict, envelope: dict, *, offline: bool = False) -> str:
    eid, slot = row["id"], catalogue.fingerprint(row)
    folder = versions.directory(slot)
    dest = folder / "files"
    if not plugin_inventory._safe_root(dest):
        raise ValueError("Unexpected link in updates")
    folder.mkdir(parents=True, exist_ok=True)
    free, keep = copies.disk_room(folder)
    size = sum(f["size"] for f in row["files"]) + row.get("unpacked_bytes", 0)
    size += plugin_inventory.plugin(eid)["temp_bytes"] if eid.startswith("graphics/") else 64 << 20
    if free - keep < size:
        raise RushesError("locked", f"Free another {copies.size(size - free + keep)} before updating.")
    if (folder / "tested.json").is_file():
        return slot
    if slot in versions.active().get(eid, {}).get("tested", {}).values():
        raise ValueError("Cannot overwrite a previously tested version")
    util.jsave(folder / "catalogue.json", envelope)
    plugin = eid.startswith("graphics/")
    if dest.exists() and plugin:
        shutil.rmtree(dest)  # a private candidate interrupted before the sample succeeded
    dest.mkdir(exist_ok=True)
    next_check = 0.0

    def pause_for_edits(_mid: str, _name: str, done: int, total: int) -> None:
        nonlocal next_check
        if time.monotonic() >= next_check or done == total:
            with versions.idle(wait=True):
                next_check = time.monotonic() + 0.5

    for f in row["files"]:
        path = (folder if plugin else dest) / f["name"]
        if any(p.is_symlink() for p in (path, models._stamp(path), path.with_name(path.name + ".part"))):
            raise ValueError("Unexpected link in updates")
        models._download(f, path, eid, pause_for_edits, resume=True, offline=offline)
        if plugin:
            _expand(path, dest, row)
    if eid == "tool/deepfilternet3":
        (dest / util.deep_filter_path().name).chmod(0o700)
    return slot


def _test(eid: str, slot: str) -> None:
    from . import plugin_render, plugin_samples

    with versions.using({eid: slot}), tempfile.TemporaryDirectory(dir=catalogue.folder()) as tmp:
        if eid.startswith("graphics/"):
            with plugin_install.use(eid):
                root = plugin_inventory.managed_dir(eid)
                if slot:
                    fields = versions.plugin_fields(root, eid)
                    if not fields or not plugin_inventory._pinned({"id": eid, **fields}, plugin_inventory._files(root)[0], root):
                        raise ValueError("Changed plugin")
                elif not plugin_inventory.status(eid)["ready"]:
                    raise ValueError("The original version has changed")
                clip = plugin_render.sample(eid, plugin_samples.request(eid), Path(tmp))
                plugin_inventory.record_test(eid, clip)
                if not plugin_inventory.status(eid)["ready"]:
                    raise ValueError("The test failed")
            return
        selected = versions.selected(eid)
        if not selected:
            # Original registry downloads are immutable. Verify them again before undoing.
            if eid.startswith("model/"):
                m = next(m for m in deps.load_models() if "model/" + m["id"] == eid)
                if not all(models._intact(p, f, deep=True) for p, f in zip(models._files(m), m["files"], strict=True)):
                    raise ValueError("Missing model")
            elif eid.startswith("speech/"):
                if not speech_model.cached(eid.split("/")[1]):
                    raise ValueError("Missing speech model")
            elif plugin_inventory._file(util.deep_filter_path()) != tools.deep_filter_build()["sha256"]:
                raise ValueError("Changed program")
            return
        root, row = selected
        if not all(models._intact(root / f["name"], f, deep=True) for f in row["files"]):
            raise ValueError("Changed files")
        subprocess.run(
            [sys.executable, "-I", "-B", "-m", "rushes.update_sample", eid, str(root), row["files"][0]["name"]],
            cwd=tmp,
            check=True,
            capture_output=True,
            timeout=180,
        )
        util.jsave(root.parent / "tested.json", {"id": eid, "version": row["version"], "tested_at": util.now()})


def apply(eid: str, *, undo: bool = False, expected: str | None = None, offline: bool = False) -> None:
    """Until all samples pass, even killing the installer leaves the last working set active."""
    base = catalogue.folder()
    with cache.file_lock(base / "install.lock", waiting=versions.busy):
        record, plan = _plan(eid, undo)
        if expected and expected != catalogue.fingerprint(plan):
            raise RushesError("usage", "The list changed. Review the versions in Settings, Updates.")
        installed = versions.active()
        candidates = []
        for item, row in plan:
            with versions.idle(wait=bool(expected)):
                pass
            key = item["id"]
            util.log(f"Preparing {item['name']}.")
            try:
                if undo:
                    slot = installed[key]["previous"]
                else:
                    assert row is not None
                    slot = _prepare(row, record["verified"], offline=offline)
            except (ValueError, OSError, zipfile.BadZipFile, RushesError) as exc:
                if isinstance(exc, RushesError) and exc.kind == "locked":
                    raise
                raise RushesError(
                    "stage_failed", f"Rushes could not verify {item['name']}. Your versions have not changed."
                ) from exc
            candidates.append((item, slot, row))
        with versions.idle(wait=bool(expected)):
            if _plan(eid, undo)[1] != plan:
                raise RushesError("usage", "The list changed. Check for updates again.")
            for item, slot, row in candidates:
                key = item["id"]
                util.log(f"Testing {item['name']}.")
                try:
                    _test(key, slot)
                except (OSError, ValueError, subprocess.SubprocessError, RushesError) as exc:
                    if not undo and row is not None:
                        _choice(key, {"failed": _package(row)})
                    raise RushesError(
                        "stage_failed", f"{item['name']} failed its test. Rushes kept your previous version."
                    ) from exc
                old = installed.get(key, {})
                version = item["previous"] if undo else item["version"]
                current = old.get("current", "")
                installed[key] = {
                    "current": slot,
                    "version": version,
                    "previous": current,
                    "previous_version": None if undo else item["installed"],
                    "tested": {**old.get("tested", {}), item["installed"]: current, version: slot},
                }
            with cache.file_lock(base / "check.lock"):
                if _plan(eid, undo)[1] != plan:
                    raise RushesError("usage", "The list changed. Check for updates again.")
                versions.publish(installed)
            for item, _, _ in candidates:
                with contextlib.suppress(OSError):
                    _choice(item["id"], {"keep": True} if undo else {})
                util.log(f"{item['name']} is ready.")
