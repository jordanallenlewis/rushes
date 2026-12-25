"""``work/decisions.json`` (``rushes.decisions/1``): choices a stage made on its own that a reviewer may want to see,
one entry per decision ``id`` (a later entry with the same id replaces the earlier one)."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .cache import atomic_write

FILE = "decisions.json"
_LOCK = threading.Lock()


def replace(work: Path, old: Callable[[dict[str, Any]], bool], rows: list[dict[str, Any]]) -> None:
    """Put ``rows`` in place of every entry ``old`` says yes to. Without either nothing is written."""
    path = Path(work) / FILE
    with _LOCK:
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            there = [d for d in loaded["decisions"] if isinstance(d, dict)]
        except (OSError, ValueError, KeyError, TypeError):
            there = []
        kept = [d for d in there if not old(d)]
        if len(kept) == len(there) and not rows:
            return
        with atomic_write(path) as temp:
            doc = {"schema": "rushes.decisions/1", "decisions": [*kept, *rows]}
            temp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def record(work: Path, decision: dict[str, Any]) -> None:
    """Add ``decision`` (it carries an ``id``) to ``work/decisions.json``, replacing any entry with that id."""
    path = Path(work) / FILE
    with _LOCK:
        current: dict[str, Any] = {"schema": "rushes.decisions/1", "decisions": []}
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("decisions"), list):
                current = loaded
        except (OSError, ValueError):
            pass
        current["decisions"] = [
            item for item in current["decisions"] if not isinstance(item, dict) or item.get("id") != decision["id"]
        ] + [decision]
        with atomic_write(path) as temp:
            temp.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
