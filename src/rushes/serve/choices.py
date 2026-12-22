"""Studio choices independent of the serve port. Profiles belong to the user, project names to a root."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .. import settings
from ..cache import file_lock
from ..contract import RushesError
from ..hardware import WHERE, WHERE_STAGES
from ..util import jload, jsave


def _valid(store: str, value: object) -> bool:
    if not isinstance(value, dict):
        return False
    if store == "devices":
        return all(
            device in ("off", "advise", "run-it") if stage == "copilot" else stage in WHERE_STAGES and device in WHERE
            for stage, device in value.items()
        )
    return all(isinstance(value.get(key), dict) for key in ("answers", "set"))


def sync(root: Path, body: dict) -> dict:
    store = body.get("store")
    values = body.get("values", {})
    migrate = body.get("migrate", False)
    if (
        store not in ("devices", "profiles")
        or not isinstance(migrate, bool)
        or not isinstance(values, dict)
        or not all(name and _valid(store, value) for name, value in values.items())
    ):
        raise RushesError("usage", "invalid studio choices", fix="send devices or profiles keyed by name")

    directory = settings.path().parent / "studio"
    if store == "devices":
        directory /= hashlib.sha256(bytes(root)).hexdigest()
    path = directory / f"{store}.json"
    with file_lock(path.with_suffix(".lock")):
        saved = jload(path) if path.exists() else {}
        # A previous port can still have stale choices, even after a reset to Auto.
        merged = values | saved if migrate else saved | values
        if merged != saved:
            jsave(path, merged)
        return merged
