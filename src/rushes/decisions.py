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
            if not isinstance(loaded, dict) or not isinstance(loaded.get("decisions"), list):
                loaded = {}
        except (OSError, ValueError):
            loaded = {}
        there = loaded.get("decisions", [])
        kept = [d for d in there if not isinstance(d, dict) or not old(d)]
        if kept == there and not rows:
            return
        with atomic_write(path) as temp:
            doc = {"schema": "rushes.decisions/1", **loaded, "decisions": [*kept, *rows]}
            temp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def record(work: Path, decision: dict[str, Any]) -> None:
    """Add ``decision`` (it carries an ``id``) to ``work/decisions.json``, replacing any entry with that id."""
    replace(work, lambda item: item.get("id") == decision["id"], [decision])
