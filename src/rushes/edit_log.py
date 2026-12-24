"""One append-only edit history per take.

Call append(take, operation) to record a change, sync(take) to pick up hand edits.
Use load(take) for the page. None writes edits.json. The first line freezes its migrated entries. Later file
operations describe differences from the last *observed file*, even when the log
is ahead during a run. A future writer must also record what it materialises.

Invariants:
- Each complete JSON record survives. Only an incomplete tail may be removed.
- Operation ids are unique. Undo points backwards, including to another undo.
- Keys are section/id (singletons use the section alone). Values replace whole
  entries. A drop removes one. Dependencies name entries at the time of replay.
- Only the log lock is held. Validate the whole transaction before repairing or writing.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from . import cut_spans
from .artifacts import _validator, read_artifact, schema_id
from .cache import file_lock
from .contract import RushesError
from .util import now

SCHEMA = schema_id("edit_log")
LOG = "edit-log.ndjson"


def _error(message: str) -> RushesError:
    return RushesError("usage", message, file=LOG, fix="Check the edit and try again.")


def _number(value: object) -> bool:
    return (type(value) is int and abs(value) <= 2**53 - 1) or (isinstance(value, float) and math.isfinite(value))


def _check_value(entry: str, value: object) -> None:
    section = entry.partition("/")[0]
    row = value if isinstance(value, dict) else {}
    if section == "order":
        valid = _number(row.get("rank"))
    elif section == "beats":
        valid = bool(row.keys() & {"keep", "t0", "t1", "camera"}) and isinstance(row.get("keep", True), bool)
        valid &= row.get("camera", "still") in ("still", "push-in")
        valid &= all(_number(row[k]) and row[k] >= 0 for k in ("t0", "t1") if k in row)
    elif section == "sound":
        valid = bool(row) and row.keys() <= {"music", "place"} and row.get("place", "up") in ("up", "down")
        valid &= row.get("music", "none") in ("none", "calm", "warm", "upbeat", "focus")
    elif section == "brief":
        valid = isinstance(value, str)
    elif section == "title":
        valid = isinstance(value, str) and bool(value.strip())
    elif section == "storyboard":
        valid = isinstance(row.get("rev"), str) and bool(row["rev"])
    elif section == "strategy":
        valid = isinstance(row.get("choice"), str) and bool(row["choice"]) and row.get("by") in ("person", "rushes")
        valid &= all(isinstance(e, str) for e in row.get("entries") or [])
    elif section == "files":
        valid = row.get("role") in ("talk", "camera", "screen", "footage", "music", "ignore")
    elif section == "joins":
        valid = isinstance(row.get("style"), str) and _number(row.get("s")) and row["s"] >= 0
    elif section == "needs":
        valid = isinstance(row.get("say"), str) and _number(row.get("hold")) and row["hold"] > 0
    elif section in ("cut", "keep"):
        valid = type(value) is int and entry == f"{section}/{value}"
    elif section in cut_spans.FIELDS:
        valid = isinstance(value, str) and bool(cut_spans.PATTERN.match(value))
    elif section == "keep_trims":
        valid = isinstance(value, str) and value.startswith("trim:")
    elif section == "cold_open":
        valid = value == "off" or type(value) is int and value >= 0
    elif section == "thumbnail":
        valid = isinstance(value, dict)
    elif section == "captions":
        valid = bool(row.keys() & {"text", "hide", "t"}) and isinstance(row.get("hide", False), bool)
        valid &= isinstance(row.get("text", " "), str) and bool(row.get("text", " "))
    elif section == "profile":
        valid = True
    else:
        valid = bool(row)
    if not valid:
        raise _error(f"Invalid value for {entry}.")


_CHECKED: set[str] = set()  # rows that were found right: a long history is not checked again for every new edit


def _check(row: dict) -> None:
    known = repr(row)
    if known in _CHECKED:
        return
    _check_row(row)
    if len(_CHECKED) > 20_000:
        _CHECKED.clear()
    _CHECKED.add(known)


def _check_row(row: dict) -> None:
    if not isinstance(row, dict) or row.get("schema") != SCHEMA:
        raise _error("This version of the edit log is missing or unknown.")
    error = next(_validator("edit_log").iter_errors(row), None)
    if error:
        field = next(iter(error.absolute_path), "record")
        raise _error(f"Check the {field} in the edit log.")
    if "start" in row:
        for entry, value in row["start"].items():
            _check_value(entry, value)
        return
    try:
        datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise _error("Invalid edit time.") from exc
    seen = set()
    for change in row.get("set", []):
        entry = change["entry"]
        if entry in seen:
            raise _error(f"The same edit sets {entry} twice.")
        seen.add(entry)
        if "to" in change:
            _check_value(entry, change["to"])


def _apply(entries: dict, changes: list[dict]) -> None:
    for change in changes:
        key = change["entry"]
        if "drop" in change:
            entries.pop(key, None)
        else:
            entries[key] = change["to"]


def add_up(start: dict, operations: list[dict]) -> dict:
    """Replay without mutating the inputs. Treat returned entry values as read-only.

    waiting maps an operation to missing keys. changed names the later winner
    per key, even for an undone edit, so History can explain a partial or invisible undo.
    order lists moved ids by rank, breaking ties by id.
    """
    _check({"schema": SCHEMA, "start": start})
    seen = set()
    for row in operations:
        _check(row)
        if "start" in row or row["op"] in seen:
            raise _error("Expected a new edit with a unique id.")
        if "undo" in row and row["undo"] not in seen:
            raise _error("Undo must name an earlier edit.")
        seen.add(row["op"])

    undone = set()
    for row in reversed(operations):
        if "undo" in row and row["op"] not in undone:
            undone.add(row["undo"])

    entries = start.copy()
    waiting = {}
    winners = {}
    for i, row in enumerate(operations):
        op = row["op"]
        if op in undone or "undo" in row:
            continue
        missing = [key for key in row.get("needs", []) if key not in entries]
        if missing:
            waiting[op] = missing
            continue
        _apply(entries, row["set"])
        for change in row["set"]:
            winners[change["entry"]] = i

    changed = {}
    for i, row in enumerate(operations):
        for change in row.get("set", []):
            key = change["entry"]
            later = winners.get(key, -1)
            if later > i:
                changed.setdefault(row["op"], {})[key] = operations[later]["op"]

    ranks = [(v["rank"], k[6:]) for k, v in entries.items() if k.startswith("order/")]
    return {
        "entries": entries,
        "waiting": waiting,
        "changed": changed,
        "undone": [r["op"] for r in operations if r["op"] in undone],
        "order": [key for _, key in sorted(ranks, key=lambda pair: (pair[0], pair[1].encode("utf-16-be")))],
    }


# What an entry is called when nobody knows its own name: never the key itself.
_PLAIN = {
    "beats": "a part of the video", "order": "the place of a part", "title": "the title", "brief": "what the video is for",
    "storyboard": "the storyboard you see", "thumbnail": "the thumbnail", "captions": "a caption", "cut": "a cut",
    "keep": "a sentence that stays", "keep_trims": "a word that stays", "cut_spans": "a part left out", "keep_spans": "a part put in",
    "chapters": "a chapter", "joins": "how two parts join",
    "needs": "a missing shot", "files": "what a file is for", "graphics": "a text on the picture", "overlays": "a text on the picture",
    "cards": "a card", "moves": "a camera move", "layout": "the layout", "broll": "a clip over the voice", "profile": "a style setting",
    "redact": "a hidden area", "shorts": "a short", "takes": "the choice of a take", "cold_open": "the opening",
    "strategy": "a decision about the whole video", "sound": "the music and the sound of the place",
}  # fmt: skip


def plain(entry: str, names: dict[str, str] | None = None) -> str:
    """An entry in words a person knows. ``names``: beat id -> what the page calls that part."""
    section, _, rest = entry.partition("/")
    name = (names or {}).get(rest.partition("/")[0])
    if name and section in ("beats", "order"):
        what = {"start": "the start of ", "end": "the end of ", "camera": "the camera in "}.get(rest.rpartition("/")[2], "")
        return f"{'the place of ' if section == 'order' else what}\u201c{name}\u201d"
    return _PLAIN.get(section, "something else")


def reasons(state: dict, op: str, names: dict[str, str] | None = None, say: dict[str, str] | None = None) -> list[str]:
    """Why an edit is not in force, in plain words. ``say``: operation id -> what History calls it."""
    result = [f"Waiting: {plain(key, names)} is not in the video now." for key in state["waiting"].get(op, [])]
    for key, winner in state["changed"].get(op, {}).items():
        later = (say or {}).get(winner)
        name = plain(key, names)
        result.append(f"{name[0].upper()}{name[1:]} was changed again later{f': {later}' if later else ''}.")
    return result


# Use decision anchors, never list positions. Keep repeated anchors distinct.
_ANCHORS = {
    "chapters": ("id",),
    "captions": ("t",),
    "moves": ("kind", "t"),
    "graphics": ("kind", "sid", "k", "t", "end"),
    "broll": ("insert", "t"),
    "layout": ("t", "t0"),
    "takes": ("line",),
    "redact": ("rush", "t0", "x", "y"),
    "overlays": ("sid", "kind"),
    "shorts": ("from",),
    "cards": ("url", "t", "phrase", "trigger"),
}


def _entries(doc: dict) -> dict:
    entries = {}
    for section, value in doc.items():
        if section == "schema":
            continue
        if section == "profile":
            entries.update({f"profile/{k}": v for k, v in value.items()})
        elif isinstance(value, list):
            for item in value:
                if section in ("cut", "keep"):
                    entries[f"{section}/{int(item)}"] = int(item)
                    continue
                anchor = item
                if isinstance(item, dict):
                    fields = _ANCHORS[section]
                    anchor = item[fields[0]] if len(fields) == 1 else {k: item[k] for k in fields if k in item}
                if isinstance(anchor, float) and anchor.is_integer():
                    anchor = int(anchor)
                label = anchor if isinstance(anchor, str) else json.dumps(anchor, separators=(",", ":"))
                base = key = f"{section}/{label}"
                n = 1
                while key in entries:
                    n += 1
                    key = f"{base}#{n}"
                entries[key] = item
        else:
            entries[section] = value
    return entries


def _file_changes(observed: dict, current: dict) -> list[dict]:
    changes = []
    for key in sorted(observed.keys() | current.keys()):
        if key not in current:
            changes.append({"entry": key, "drop": True})
        elif key not in observed or json.dumps(observed[key], sort_keys=True) != json.dumps(current[key], sort_keys=True):
            changes.append({"entry": key, "to": current[key]})
    return changes


def _open_log(path: str, flags: int) -> int:
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0), 0o600)


def _unique_fields(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise _error("An edit log field appears twice.")
    return obj


def _finite(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _error("An edit log number is out of range.")
    return value


def _read(raw: bytes) -> tuple[list[dict], int, bytes]:
    """Return complete records, the safe byte boundary and any missing newline."""
    lines = raw.split(b"\n")
    tail = lines.pop()

    def parse(line: bytes) -> dict:
        return json.loads(line.decode(), object_pairs_hook=_unique_fields, parse_constant=_finite, parse_float=_finite)

    try:
        rows = [parse(line) for line in lines]
    except ValueError as exc:
        raise _error("A complete line of the edit log is unreadable.") from exc
    if tail:
        try:
            rows.append(parse(tail))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return rows, len(raw) - len(tail), b""
        return rows, len(raw), b"\n"
    return rows, len(raw), b""


def _update(
    take: Path, operations: tuple[dict, ...] = (), check: Callable[[dict, dict], None] | None = None, *, read_only: bool = False
) -> tuple[dict, dict]:
    path = take / LOG
    lock = take / ".edit-log.lock"
    if lock.is_symlink():
        raise _error("The edit log lock cannot be a link.")
    with file_lock(lock):
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise _error("The edit log must be a regular file with no links.")
        raw = path.read_bytes() if path.exists() else b""
        rows, end, separator = _read(raw)
        edits = take / "edits.json"
        if edits.is_symlink():
            raise _error("The edits file cannot be a link.")
        current = _entries(read_artifact(edits, "edits")) if edits.exists() else {}
        count = len(rows)
        if not rows:
            rows.append({"schema": SCHEMA, "start": current})
        _check(rows[0])
        if "start" not in rows[0]:
            raise _error("The edit log has no starting entries.")
        start = rows[0]["start"]
        observed = start.copy()
        for row in rows[1:]:
            if isinstance(row, dict) and row.get("by") == "file":
                _check(row)
                _apply(observed, row.get("set", []))
        changes = _file_changes(observed, current)
        if changes:
            rows.append(
                {"schema": SCHEMA, "op": uuid4().hex, "by": "file", "at": now(), "say": "Changed edits.json", "set": changes}
            )
        rows += operations
        history = {"start": start, "operations": rows[1:]}
        state = add_up(**history)
        if read_only:
            return state, history
        if check is not None:
            check(state, history)  # it refuses by raising: nothing is written then
        try:
            payload = separator + b"".join((json.dumps(row, allow_nan=False) + "\n").encode() for row in rows[count:])
        except (ValueError, TypeError) as exc:
            raise _error("The edit contains a value that cannot be saved.") from exc
        if payload or end != len(raw):
            with open(path, "ab", opener=_open_log) as stream:
                if end != len(raw):
                    stream.truncate(end)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        return state, history


def snapshot(take: Path) -> dict:
    """Read the current entries without importing or repairing the log during a run."""
    return _update(take, read_only=True)[0]["entries"]


def load(take: Path) -> dict:
    """Sync and return the start and operations together for replay on the page."""
    return _update(take)[1]


def sync(take: Path) -> dict:
    """Import the starting file once, record any hand changes and return the current state."""
    return _update(take)[0]


def append(take: Path, operation: dict) -> dict:
    """Sync and append one operation. For redo, pass an undo targeting an earlier undo."""
    return record(take, [operation])[0]


def record(take: Path, operations: list[dict], check: Callable[[dict, dict], None] | None = None) -> tuple[dict, dict]:
    """Sync and append operations, all or none: (state, history). ``check(state, history)`` sees the result before
    anything is written and refuses it by raising."""
    for operation in operations:
        if not isinstance(operation, dict):
            raise _error("Expected an edit.")
        if operation.get("by") == "file":
            raise _error("Only changes read from edits.json can be recorded as file edits.")
    return _update(take, tuple(operations), check)
