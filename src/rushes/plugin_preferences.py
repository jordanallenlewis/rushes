"""Private choices on this computer. Never put personal install locations or refusals in project files."""

from __future__ import annotations

from . import settings, util
from .cache import file_lock
from .plugin_catalogue import JOBS


def _path():
    return settings.path().with_suffix(".plugins.json")


def _read() -> dict:
    try:
        prefs = util.jload(_path())
        return prefs if isinstance(prefs, dict) else {}
    except FileNotFoundError:
        return {}


def preference(eid: str) -> dict:
    value = _read().get(eid, {})
    return {key: value.get(key) is True for key in ("disconnected", "kept", "hidden")}


def change(eid: str, action: str) -> None:
    if eid not in {"graphics/" + name for name in JOBS}:
        raise ValueError("Unknown plugin")
    updates = {
        "keep": {"kept": True, "disconnected": False},
        "disconnect": {"disconnected": True, "kept": False},
        "hide": {"hidden": True},
        "reset": {"hidden": False, "source": ""},
    }[action]
    with file_lock(_path().with_suffix(".lock")):
        prefs = _read()
        prefs[eid] = {**prefs.get(eid, {}), **updates}
        util.jsave(_path(), prefs)


def sync_refusals(before: dict, after: dict, source: str) -> None:
    """Reflect only a change made now. Opening a project or replaying its history never sets a private preference."""

    def hidden(entries: dict) -> set[str]:
        return {
            value["id"]
            for key, value in entries.items()
            if key.startswith("beats/") and key.endswith("/plugin") and value.get("decision") == "always"
        }

    old, new = hidden(before), hidden(after)
    if old == new:
        return
    with file_lock(_path().with_suffix(".lock")):
        prefs = _read()
        for eid in new - old:
            prefs[eid] = {**prefs.get(eid, {}), "hidden": True, "source": source}
        for eid in old - new:
            if prefs.get(eid, {}).get("source") == source:
                prefs[eid].update(hidden=False, source="")
        util.jsave(_path(), prefs)
