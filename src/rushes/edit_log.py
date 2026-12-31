"""One append-only edit history per take.

Call append(take, operation) to record a change, sync(take) to pick up hand edits.
Use load(take) for the page. None of these writes edits.json. The first line freezes its migrated entries. Later file
operations describe differences from the last *observed file*, even when the log
is ahead during a run.

settle(take) writes edits.json, the part of the state the stages read, and then the line ``wrote``: the file holds
everything above it. When a crash fell between the two, the file is compared with both the last observed file and the
state, and the nearer one is what it was made from. ``rushes.edit_history`` records and settles in one call.

A row sets entries, undoes one or several earlier rows (``undo`` as a list is one step), or gives the state above it a
name (a named version: a place in the log, never a copy). ``lists`` keeps the order of a section whose order counts.

Invariants:
- A preview creates neither a lock nor a history. Test: tests/test_numbers_storyboard.py::test_a_preview_leaves_existing_edits_alone
- Each complete JSON record survives. Only an incomplete tail may be removed.
- Operation ids are unique. Undo points backwards, including to another undo.
- Keys are section/id (singletons use the section alone). Values replace whole
  entries. A drop removes one. Dependencies name entries at the time of replay.
- Validate the whole transaction before repairing or writing.
- Plugin decisions replay like other edits. Test: tests/test_storyboard_plugins.py::test_refusal_and_undo
- Half a character (an emoji cut in two) is refused, and read as a whole one where it is there already: no answer could
  hold it. Test: tests/test_edit_log.py::test_half_a_character_is_refused
- Everything undone leaves the starting document, order included. Test: tests/test_edit_history.py::test_everything_undone_is_the_start
- A crash at any write ends in the recorded state. Test: tests/test_edit_history.py::test_a_crash_at_any_write_is_finished_later
- What a person chose before the first edit is where the history starts, never a step to undo. Test: tests/test_start.py::test_the_choices_are_where_the_history_starts
"""

from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Callable
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from . import cut_spans, word_cuts
from .artifacts import _check as _check_artifact
from .artifacts import _validator, read_artifact, schema_id, write_artifact
from .cache import EditsLock, atomic_write, file_lock
from .contract import RushesError
from .util import now

SCHEMA = schema_id("edit_log")
LOG = "edit-log.ndjson"


AUTOMATIC = re.compile(r"beats/[^/]+/fit")  # written with an edit, by Rushes: two edits that both write it do not meet there


def _error(message: str) -> RushesError:
    return RushesError("usage", message, file=LOG, fix="Check the edit and try again.")


def _number(value: object) -> bool:
    return (type(value) is int and abs(value) <= 2**53 - 1) or (isinstance(value, float) and math.isfinite(value))


_HALF = re.compile("[\ud800-\udfff]")  # half of a character that takes two places in a page's own text


def _whole(value: object, *, mend: bool) -> Any:
    """``value`` without half characters: replaced (``mend``), or refused."""
    if isinstance(value, str):
        if not _HALF.search(value):
            return value
        if not mend:
            raise _error("The edit has half a character in it, such as an emoji that was cut in two.")
        return _HALF.sub("\ufffd", value)
    if isinstance(value, dict):
        return {_whole(k, mend=mend): _whole(v, mend=mend) for k, v in value.items()}
    return [_whole(v, mend=mend) for v in value] if isinstance(value, list) else value


PICTURES_MOST = 20  # on one part


def _seen(seen: object) -> bool:
    """What is laid over a part: a picture and the ones after it (``more``), or ``{"kind": "filmed"}`` for none."""
    if seen == {"kind": "filmed"}:
        return True
    if not isinstance(seen, dict):
        return False
    more = seen.get("more", [])
    first = {k: v for k, v in seen.items() if k != "more"}
    return isinstance(more, list) and len(more) < PICTURES_MOST and all(_picture(s) for s in (first, *more))


def _picture(seen: object) -> bool:
    """One picture, by the bare name of its file."""
    if not isinstance(seen, dict) or seen.get("kind") not in ("clip", "still", "screen"):
        return False
    if (
        seen.keys() - {"kind", "file", "from", "hold", "start", "shows", "why", "layout", "insert", "placed", "runs_on"}
        or not {"file", "from", "hold"} <= seen.keys()
    ):
        return False
    file, start = seen["file"], seen.get("start")
    named = isinstance(file, str) and bool(file) and not file.startswith(".") and not set(file) & set("/\\\0")
    timed = _number(seen["from"]) and seen["from"] >= 0 and _number(seen["hold"]) and seen["hold"] > 0
    said = start is None or (isinstance(start, dict) and isinstance(start.get("word"), str) and _number(start.get("t")))
    over = seen.get("layout", "screen") in ("screen+cam", "screen")  # whether the speaker stays over it
    over = over and isinstance(seen.get("runs_on", True), bool)  # the picture of the part before goes on
    over = over and seen.get("placed", "hand") in ("words", "hand")  # who chose the part of the clip that shows
    return named and timed and said and over and all(isinstance(seen.get(k, ""), str) for k in ("shows", "why", "insert"))


def _fit(clips: object) -> bool:
    """What decides which part of each clip shows (``storyboard.in_time.follow``): file -> its row."""
    small = lambda x: _number(x) and abs(x) < 1e9  # noqa: E731 - seconds and years

    def one(fit: object) -> bool:
        if not isinstance(fit, dict) or fit.keys() - {"run", "read", "at_s", "window", "cumulative"}:
            return False
        run = fit.get("run", [[0, 0]])
        pairs = (
            isinstance(run, list) and bool(run) and all(isinstance(p, list) and len(p) == 2 and all(map(small, p)) for p in run)
        )
        plain = small(fit.get("at_s", 0)) and fit.get("window", "end") in ("start", "end")
        return pairs and plain and all(isinstance(fit.get(k, False), bool) for k in ("cumulative", "read"))

    def insert(x: object) -> bool:
        if not isinstance(x, dict) or x.keys() != {"insert", "phrases", "fit"} or not isinstance(x["phrases"], list):
            return False
        said = all(isinstance(p, list) and all(isinstance(w, str) for w in p) for p in x["phrases"])
        return isinstance(x["insert"], str) and said and one(x["fit"])

    def clip(c: object) -> bool:
        if not isinstance(c, dict) or not {"seconds", "fit"} <= c.keys() <= {"seconds", "fit", "fits"}:
            return False
        rows = c.get("fits", [])
        return small(c["seconds"]) and c["seconds"] > 0 and one(c["fit"]) and isinstance(rows, list) and all(map(insert, rows))

    return isinstance(clips, dict) and bool(clips) and all(map(clip, clips.values()))


def _noted(rows: object) -> bool:
    """The pictures the words placed, of an edit that does not say it itself: [file, second of its word, start in the clip]."""
    one = lambda x: isinstance(x, list) and len(x) == 3 and isinstance(x[0], str) and (x[1] is None or _number(x[1]))  # noqa: E731
    return isinstance(rows, list) and all(one(x) and _number(x[2]) for x in rows)


def _check_value(entry: str, value: object) -> None:
    section = entry.partition("/")[0]
    row = value if isinstance(value, dict) else {}
    if section == "order":
        valid = _number(row.get("rank"))
    elif section == "beats" and entry.endswith("/plugin"):
        from .storyboard.plugins import valid_decision  # noqa: PLC0415

        valid = entry.count("/") == 2 and valid_decision(value)
    elif section == "beats":
        valid = bool(row.keys() & {"keep", "t0", "t1", "camera", "seen", "type", "fit"}) and isinstance(
            row.get("keep", True), bool
        )
        valid &= row.get("camera", "still") in ("still", "push-in")
        valid &= "seen" not in row or _seen(row["seen"])
        valid &= "fit" not in row or _fit(row["fit"]) and _noted(row.get("free", []))
        valid &= "type" not in row or isinstance(row["type"], dict) and bool(row["type"])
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
    elif section == "offers":
        valid = row == {"left": True}
    elif section == "strategy":
        valid = isinstance(row.get("choice"), str) and bool(row["choice"]) and row.get("by") in ("person", "agent", "rushes")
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
    elif section == word_cuts.FIELD:
        valid = isinstance(value, str) and bool(word_cuts.PATTERN.match(value))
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
    if "wrote" in row:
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


def undoes(row: dict) -> list[str]:
    """The operations a row undoes (none for a change or a name)."""
    undo = row.get("undo", [])
    return [undo] if isinstance(undo, str) else undo


def _apply(entries: dict, row: dict) -> None:
    for change in row.get("set", []):
        key = change["entry"]
        if "drop" in change:
            entries.pop(key, None)
        else:
            entries[key] = change["to"]
    for section, keys in row.get("lists", {}).items():
        place = {key: n for n, key in enumerate(keys)}
        mine = [key for key in entries if key.partition("/")[0] == section]
        for key in sorted(mine, key=lambda k: place.get(k, len(place))):
            entries[key] = entries.pop(key)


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
        if "op" not in row or row["op"] in seen:
            raise _error("Expected a new edit with a unique id.")
        if not seen.issuperset(undoes(row)):
            raise _error("Undo must name an earlier edit.")
        seen.add(row["op"])

    undone = set()
    for row in reversed(operations):
        if row["op"] not in undone:
            undone.update(undoes(row))

    entries = start.copy()
    waiting = {}
    winners = {}
    for i, row in enumerate(operations):
        op = row["op"]
        if op in undone or "set" not in row:
            continue
        missing = [key for key in row.get("needs", []) if key not in entries]
        if missing:
            waiting[op] = missing
            continue
        _apply(entries, row)
        for change in row["set"]:
            winners[change["entry"]] = i

    changed = {}
    for i, row in enumerate(operations):
        for change in row.get("set", []):
            key = change["entry"]
            later = winners.get(key, -1)
            if later > i and not AUTOMATIC.fullmatch(key):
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
    "keep": "a sentence that stays", "keep_trims": "a word that stays", "cut_words": "a word taken out", "cut_spans": "a part left out", "keep_spans": "a part put in",
    "chapters": "a chapter", "joins": "how two parts join",
    "needs": "a missing shot", "files": "what a file is for", "graphics": "a text on the picture", "overlays": "a text on the picture",
    "cards": "a card", "moves": "a camera move", "layout": "the layout", "broll": "a clip over the voice", "profile": "a taste setting",
    "redact": "a hidden area", "shorts": "a short", "takes": "the choice of a take", "cold_open": "the opening",
    "scenes": "a drawn scene", "type": "words shown large", "strategy": "a decision about the whole video", "sound": "the music and the sound of the place",
    "offers": "a picture you were offered",
}  # fmt: skip


# The lists of edits.json whose order is kept, as a person calls them.
_LISTS = {
    "chapters": "the chapters", "redact": "the hidden areas", "overlays": "the added texts on the picture", "shorts": "the shorts",
    "captions": "the changed captions", "scenes": "the drawn scenes", "type": "the words shown large", "moves": "the camera moves",
    "graphics": "the texts on the picture", "broll": "the clips over the voice", "cards": "the cards", "layout": "the layouts",
    "takes": "the choices of a take",
}  # fmt: skip


def plain_list(section: str) -> str:
    """A list of edits.json in words a person knows."""
    return _LISTS.get(section, "the edits")


def plain(entry: str, names: dict[str, str] | None = None) -> str:
    """An entry in words a person knows. ``names``: beat id -> what the page calls that part."""
    section, _, rest = entry.partition("/")
    name = (names or {}).get(rest.partition("/")[0])
    if name and section in ("beats", "order"):
        leads = {"start": "the start of ", "end": "the end of ", "camera": "the camera in ", "seen": "the picture on "}
        what = (leads | {"type": "the large type in "}).get(rest.rpartition("/")[2].partition("@")[0], "")
        return f"{'the place of ' if section == 'order' else what}\u201c{name}\u201d"
    return _PLAIN.get(section, "something else")


def reasons(state: dict, op: str, names: dict[str, str] | None = None, say: dict[str, str] | None = None) -> list[str]:
    """Why an edit is not in force, in plain words. ``say``: operation id -> what History calls it."""
    lost = "Waiting: the change it was made on is undone. Put that one back to see it."
    result = [
        lost if key in state["entries"] else f"Waiting: {plain(key, names)} is not in the video now."
        for key in state["waiting"].get(op, [])
    ]  # there again by another, later change: this one still belongs to the one before
    for key, winner in state["changed"].get(op, {}).items():
        later = (say or {}).get(winner)
        name = plain(key, names)
        result.append(f"{name[0].upper()}{name[1:]} was changed again later{f': {later}' if later else ''}.")
    return result


# Use decision anchors, never list positions. Keep repeated anchors distinct.
_ANCHORS = {
    "chapters": ("id",),
    "captions": ("t",),
    "scenes": ("t",),
    "type": ("t",),
    "moves": ("kind", "t", "ask"),
    "graphics": ("kind", "sid", "k", "t", "end", "ask"),
    "broll": ("insert", "t", "ask"),
    "layout": ("t", "t0"),
    "takes": ("line",),
    "redact": ("rush", "t0", "x", "y"),
    "overlays": ("sid", "kind"),
    "shorts": ("from",),
    "cards": ("url", "t", "phrase", "trigger"),
}


def key_of(section: str, item: object) -> str:
    """What an item of a list is called in the log. A scene that names its recording is called by both, for two recordings
    can have a word at the same second."""
    anchor = item
    if isinstance(item, dict):
        fields = ("file", "t") if section == "scenes" and "file" in item else _ANCHORS[section]
        if section == "type" and item.get("ask"):  # keep the old time-only history keys
            fields = ("t", "ask")
        anchor = item[fields[0]] if len(fields) == 1 else {k: item[k] for k in fields if k in item}
    if isinstance(anchor, float) and anchor.is_integer():
        anchor = int(anchor)
    return anchor if isinstance(anchor, str) else json.dumps(anchor, separators=(",", ":"))


# Two of these at the same place are two things (two graphics on one sentence); of all others the second replaces the first.
_TWINS = ("overlays", "shorts")


def _base(section: str, item: object) -> str:
    """The key an item of a list has when it is alone at its place."""
    return f"{section}/{key_of(section, item)}"


def _same(a: object, b: object) -> bool:
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def based_on(key: str, value: object) -> str:
    """The key without the number that tells several things at one place apart, from what the entry holds."""
    section = key.partition("/")[0]
    try:
        return _base(section, value) if section in _ANCHORS else key
    except (KeyError, TypeError, ValueError):
        return key


def told(history: dict) -> list[tuple[str, object]]:
    """Every entry a log ever set, undone or not, in order: the keys that belong to something already."""
    rows = [(c["entry"], c["to"]) for r in history["operations"] for c in r.get("set", []) if "to" in c]
    return [*history["start"].items(), *rows]


def _entries(doc: dict, like: dict | None = None, past: list[tuple[str, object]] | None = None) -> dict:
    """The entries of an edits.json. Several things at one place are told apart by what they are, never by where they
    stand in the list: each has the key it has in ``like`` (the entries before), else the one it had in ``past``
    (``told``), and something new gets a key nothing else ever had. Without the two they are numbered in order."""
    entries: dict = {}
    groups: dict[str, dict[str, list[str]]] = {}  # section -> place -> its keys before
    for key, value in (like or {}).items():
        section = key.partition("/")[0]
        if section in _ANCHORS and doc.get(section):
            groups.setdefault(section, {}).setdefault(based_on(key, value), []).append(key)
    for section, value in doc.items():
        if section == "schema":
            continue
        if section == "profile":
            entries.update({f"profile/{k}": v for k, v in value.items()})
        elif not isinstance(value, list):
            entries[section] = value
        elif section in _SETS:  # twice the same is once
            value = [int(item) for item in value] if section in ("cut", "keep") else value
            entries.update({_base(section, item): item for item in value})
        else:
            keys = _keys_of(section, value, groups.get(section, {}), like or {}, past or [])
            entries.update(zip(keys, value, strict=True))
    return entries


def _in_file(edits: Path) -> dict:
    """edits.json as it is, half characters mended; {} without one."""
    return _whole(read_artifact(edits, "edits"), mend=True) if edits.exists() else {}


def _keys_of(section: str, items: list, known: dict[str, list[str]], like: dict, past: list[tuple[str, object]]) -> list[str]:
    text = [json.dumps(item, sort_keys=True) for item in items]
    places: dict[str, list[int]] = {}
    for n, item in enumerate(items):
        places.setdefault(_base(section, item), []).append(n)
    out: dict[int, str] = {}
    for base, mine in places.items():
        left = dict.fromkeys(known.get(base, ()))
        by_text: dict[str, list[str]] = {}
        for k in left:
            by_text.setdefault(json.dumps(like[k], sort_keys=True), []).append(k)
        for n in mine:  # the same thing as before
            if by_text.get(text[n]):
                out[n] = by_text[text[n]].pop(0)
                del left[out[n]]
        for n, key in zip([n for n in mine if n not in out], left, strict=False):  # changed
            out[n] = key
    if len(out) == len(items):
        return [out[n] for n in range(len(items))]
    had: dict[str, dict[str, None]] = {}  # place -> its keys
    held: dict[tuple[str, str], dict[str, None]] = {}  # place and thing -> the keys that ever held it
    for key, value in past:
        if key.partition("/")[0] == section:
            base = based_on(key, value)
            had.setdefault(base, {})[key] = None
            held.setdefault((base, json.dumps(value, sort_keys=True)), {})[key] = None
    taken = {k for k in like if k.partition("/")[0] == section}
    for base, mine in places.items():
        before = had.get(base, {})
        apart = section in _TWINS or len(mine) > 1
        count = 0
        for n in mine:  # there once, or new
            if n in out:
                continue
            key = next((k for k in held.get((base, text[n]), ()) if k not in taken), None)
            while key is None:
                count += 1
                key = base if count == 1 else f"{base}#{count}"
                if key in taken or apart and key in before or count > 1 and key in places:
                    key = None
            out[n] = key
            taken.add(key)
    return [out[n] for n in range(len(items))]


def _file_changes(observed: dict, current: dict) -> list[dict]:
    changes = []
    for key in sorted(observed.keys() | current.keys()):
        if key not in current:
            changes.append({"entry": key, "drop": True})
        elif key not in observed or json.dumps(observed[key], sort_keys=True) != json.dumps(current[key], sort_keys=True):
            changes.append({"entry": key, "to": current[key]})
    return changes


_SETS = ("cut", "keep", "keep_trims", word_cuts.FIELD, *cut_spans.FIELDS)  # their order means nothing: always written sorted


def file_part(entries: dict) -> dict:
    """The entries edits.json holds; the storyboard's own stay in the log."""
    known = _validator("edits").schema["properties"]
    return {k: v for k, v in entries.items() if k.partition("/")[0] in known}


def emptied(operations: list[dict], state: dict) -> set[str]:
    """The lists that lost an entry to a change in force: written as an empty list when nothing is left, which says
    that somebody took everything out."""
    off = {*state["undone"], *state["waiting"]}
    gone = {c["entry"] for r in operations if r["op"] not in off for c in r.get("set", []) if "drop" in c}
    return {k.partition("/")[0] for k in gone if "/" in k and not k.startswith("profile/")}


def document(entries: dict, empty: set[str] | frozenset[str] = frozenset()) -> dict:
    """The edits.json these entries make: the inverse of reading one. ``empty``: lists to write even without entries."""
    doc: dict = {k: [] for k in empty}
    for key, value in file_part(entries).items():
        section, slash, rest = key.partition("/")
        if section == "profile":
            doc.setdefault(section, {})[rest] = value
        elif slash:
            doc.setdefault(section, []).append(value)
        else:
            doc[section] = value
    doc |= {k: sorted(doc[k]) for k in _SETS if k in doc}
    order = _validator("edits").schema["properties"]
    return {"schema": schema_id("edits"), **{k: doc[k] for k in order if k in doc}}


def differ(a: dict, b: dict) -> bool:
    """Whether two edits.json say something else, the order of their lists included."""
    return bool(difference(_entries(a), _entries(b)))


def _listed(entries: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for key in entries:
        section, slash, _ = key.partition("/")
        if slash and section != "profile" and section not in _SETS:
            out.setdefault(section, []).append(key)
    return out


def difference(before: dict, after: dict) -> dict:
    """What turns the file entries ``before`` into ``after``, as the ``set`` and ``lists`` of a row; {} for nothing."""
    changes = _file_changes(before, after)
    got = dict(before)
    _apply(got, {"set": changes})
    have = _listed(got)
    lists = {section: keys for section, keys in _listed(after).items() if have.get(section) != keys}
    return ({"set": changes} | ({"lists": lists} if lists else {})) if changes or lists else {}


def moved(before: dict, after: dict) -> dict:
    """``difference`` of two states of a log: the storyboard's own entries have no order, the lists of the file have."""
    got = difference(before, after)
    known = _validator("edits").schema["properties"]
    lists = {section: keys for section, keys in got.get("lists", {}).items() if section in known}
    return {"set": got["set"]} | ({"lists": lists} if lists else {}) if got and (got["set"] or lists) else {}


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
        row = json.loads(line.decode(), object_pairs_hook=_unique_fields, parse_constant=_finite, parse_float=_finite)
        return _whole(row, mend=True) if b"\\ud" in line.lower() else row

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
    take: Path,
    operations: tuple[dict, ...] = (),
    check: Callable[[dict, dict], None] | None = None,
    *,
    read_only: bool = False,
    write: bool = False,
    ordered: bool = False,
) -> tuple[dict, dict]:
    path = take / LOG
    lock = take / ".edit-log.lock"
    if lock.is_symlink():
        raise _error("The edit log lock cannot be a link.")
    with nullcontext() if read_only and not lock.exists() else file_lock(lock):
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise _error("The edit log must be a regular file with no links.")
        raw = path.read_bytes() if path.exists() else b""
        rows, end, separator = _read(raw)
        edits = take / "edits.json"
        if edits.is_symlink():
            raise _error("The edits file cannot be a link.")
        in_file = _in_file(edits)
        count = len(rows)
        if not rows:
            rows.append({"schema": SCHEMA, "start": _entries(in_file)})
        _check(rows[0])
        if "start" not in rows[0]:
            raise _error("The edit log has no starting entries.")
        start = rows[0]["start"]
        rows += _hand_edit(start, rows[1:], in_file, ordered=ordered or bool(operations))
        rows += operations
        history = {"start": start, "operations": [r for r in rows[1:] if not (isinstance(r, dict) and "wrote" in r)]}
        for row in rows[1:]:
            _check(row)
        state = add_up(**history)
        if read_only:
            return state, history
        if check is not None:
            check(state, history)  # it refuses by raising: nothing is written then
        doc = document(state["entries"], emptied(history["operations"], state))
        behind = write and differ(in_file, doc)
        if behind:
            _check_artifact("edits", doc, "edits.json")  # an edit the file cannot hold is not recorded either
        _append(path, rows[count:], raw, end, separator)
        if behind:
            write_artifact(edits, "edits", doc)
            raw = path.read_bytes()
            _append(path, [{"schema": SCHEMA, "wrote": True}], raw, len(raw), b"")
        if operations and any(c["entry"].endswith("/plugin") for r in history["operations"] for c in r.get("set", [])):
            from .decision_id import digest  # noqa: PLC0415
            from .plugin_preferences import sync_refusals  # noqa: PLC0415

            before = add_up(start, history["operations"][: -len(operations)])["entries"]
            sync_refusals(before, state["entries"], digest(str(take.resolve())))
        return state, history


def _hand_edit(start: dict, rows: list, in_file: dict, *, ordered: bool) -> list[dict]:
    """The rows that explain edits.json as it is now: none when it is the file seen last. A new order alone counts when
    the log knows the order of the file; an old log that does not hears it when a step is about to be taken
    (``ordered``)."""
    observed = file_part(start)
    done: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            break  # refused below, with the reason
        if "wrote" in row:
            observed = file_part(add_up(start, done)["entries"])
            continue
        done.append(row)
        if row.get("by") == "file":
            _check(row)
            _apply(observed, row)
    if not differ(document(observed), in_file):
        return []
    past = told({"start": start, "operations": done})
    changes = difference(observed, _entries(in_file, observed, past))
    knows = _keeps_order(rows)
    if not changes["set"] and not knows:
        # nobody moved anything: an old log hears the order, before the file is written from it
        return [{k: v for k, v in _hand_row(changes).items() if k != "say"}] if ordered else []
    state = file_part(add_up(start, done)["entries"])
    since = difference(state, _entries(in_file, state, past))
    if _size(since) < _size(changes):  # settled, and stopped before it could say so
        settled = {"schema": SCHEMA, "wrote": True}
        return [settled, _hand_row(since)] if since else [settled]
    return [_hand_row(changes)]


def _size(changes: dict) -> int:
    return len(changes.get("set", [])) + len(changes.get("lists", {}))


def _keeps_order(rows: list) -> bool:
    """Whether the log says in which order the lists of the file stand. An earlier version noted a list somebody changed
    by hand without its order."""
    knows = True
    for r in rows:
        if not isinstance(r, dict):
            continue
        if "wrote" in r or "lists" in r:
            knows = True
        elif r.get("by") == "file" and _ordered_sections(r):
            knows = False
    return knows


def _ordered_sections(changes: dict) -> set[str]:
    return {c["entry"].partition("/")[0] for c in changes.get("set", [])} & _ANCHORS.keys()


def _hand_row(changes: dict) -> dict:
    """The row of a change made by hand. A list it touched without moving anything has an empty order, which says that
    much and moves nothing."""
    if lists := dict.fromkeys(sorted(_ordered_sections(changes)), []) | changes.get("lists", {}):
        changes = changes | {"lists": lists}
    return {"schema": SCHEMA, "op": uuid4().hex, "by": "file", "at": now(), "say": "Changed edits.json", **changes}


def _append(path: Path, rows: list[dict], raw: bytes, end: int, separator: bytes) -> None:
    try:
        payload = separator + b"".join((json.dumps(row, allow_nan=False) + "\n").encode() for row in rows)
    except (ValueError, TypeError) as exc:
        raise _error("The edit contains a value that cannot be saved.") from exc
    if payload or end != len(raw):
        with open(path, "ab", opener=_open_log) as stream:
            if end != len(raw):
                stream.truncate(end)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())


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
    _refuse_foreign(operations)
    return _update(take, tuple(operations), check)


def _refuse_foreign(operations: list[dict]) -> None:
    for operation in operations:
        if not isinstance(operation, dict):
            raise _error("Expected an edit.")
        if operation.get("by") == "file" or "op" not in operation:
            raise _error("Only changes read from edits.json can be recorded as file edits.")
        _whole(operation, mend=False)


def write(
    take: Path, operations: list[dict], check: Callable[[dict, dict], None] | None = None, *, held: bool = False
) -> tuple[dict, dict, bool]:
    """``record``, and edits.json follows: (state, history, whether the file holds the state). While a run reads the
    file the edit is recorded all the same and the file follows with the next call, run or end of a run.
    ``held``: the caller holds the take's ``EditsLock``."""
    _refuse_foreign(operations)
    lock = nullcontext() if held else EditsLock(take, shared=False)
    try:
        lock.__enter__()
    except RushesError as exc:
        if exc.kind != "locked":
            raise
        return *_update(take, tuple(operations), check), False
    try:
        return *_update(take, tuple(operations), check, write=True), True
    finally:
        lock.__exit__(None, None, None)


def begin(take: Path, put: dict, drop: tuple[str, ...], operation: dict) -> None:
    """Set the entries ``put`` and remove ``drop`` as what a project starts from. Without a recorded operation they
    become the first line itself, so nobody undoes them by accident; a history that has begun records ``operation``."""
    path, edits = take / LOG, take / "edits.json"
    changes = [{"entry": k, "to": v} for k, v in put.items()] + [{"entry": k, "drop": True} for k in drop]
    if not _begin(take, path, edits, put, drop):
        write(take, [{**operation, "set": changes}])


def _begin(take: Path, path: Path, edits: Path, put: dict, drop: tuple[str, ...]) -> bool:
    """False where the history has begun, or a run reads the file now."""
    try:
        lock = EditsLock(take, shared=False).__enter__()
    except RushesError as exc:
        if exc.kind != "locked":
            raise
        return False
    try:
        with file_lock(take / ".edit-log.lock"):
            return _first_line(take, path, edits, put, drop)
    finally:
        lock.__exit__(None, None, None)


def _first_line(take: Path, path: Path, edits: Path, put: dict, drop: tuple[str, ...]) -> bool:
    if path.is_symlink() or edits.is_symlink() or (take / ".edit-log.lock").is_symlink():
        raise _error("The edit history cannot be a link.")
    rows = _read(path.read_bytes())[0] if path.exists() else []
    if any(not isinstance(r, dict) or not r.keys() & {"start", "wrote"} for r in rows):
        return False
    current = _entries(read_artifact(edits, "edits")) if edits.exists() else {}
    held = rows[0].get("start") or {} if rows else {}
    own = {k: v for k, v in held.items() if not file_part({k: v})}  # what edits.json has no place for
    start = {k: v for k, v in {**current, **own}.items() if k not in drop} | put
    first = {"schema": SCHEMA, "start": start}
    _check(first)
    doc = document(start)
    _check_artifact("edits", doc, "edits.json")
    if difference(current, _entries(doc)):
        write_artifact(edits, "edits", doc)  # before the line: a crash in between leaves a file the log starts from
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(first, allow_nan=False) + "\n", encoding="utf-8")
    return True


_SETTLED: dict[str, tuple] = {}  # take -> (log, file) as they were when nothing was left to write


def settle(take: Path) -> bool:
    """Bring edits.json up to the log when an edit waits for it: whether it holds the state now. Cheap when nothing
    changed since the last call; a take without a log is left alone."""
    take = Path(take)

    def stamp() -> tuple:
        found = [p.stat() if p.is_file() else None for p in (take / LOG, take / "edits.json")]
        return tuple((s.st_mtime_ns, s.st_size) if s else None for s in found)

    if (before := stamp())[0] is None or _SETTLED.get(str(take)) == before:
        return True
    state, history = _update(take, read_only=True)
    edits = take / "edits.json"
    current = _entries(_in_file(edits))
    waits = difference(current, _entries(document(state["entries"])))
    if waits.get("set") or waits and _keeps_order(history["operations"]):
        return write(take, [])[2]
    if stamp() == before:
        _SETTLED[str(take)] = before
    return True
