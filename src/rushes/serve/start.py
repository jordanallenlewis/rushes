"""A project before its first storyboard: its name, and what the person said the video should be.

One small file per take, ``_rushes/start.json``, holds what the start page shows (name, style, shape, length, the words),
so a reload, another device or a restarted server shows the same. Making the storyboard hands the choices on: shape and
length become this video's own settings (``edits.json``), the words its ``brief`` in the edit log. The storyboard, every
run and the history read them from there and never from this file.

Invariants:
- A project without footage stays in the list. Test: tests/test_start.py::test_a_project_without_footage_is_listed
- Two recordings of one name make two projects, whoever is faster. Test: tests/test_start.py::test_each_recording_gets_a_name_of_its_own
- What the storyboard was made with is never overwritten by an older choice. Test: tests/test_start.py::test_words_changed_later_stay
- Removing never deletes a recording. Test: tests/test_start.py::test_only_a_project_without_footage_is_removed
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import edit_log, origin, projects
from ..cache import atomic_write, file_lock
from ..contract import RushesError
from ..storyboard.edits import BRIEF_MOST
from ..util import now
from . import home

FILE = "start.json"
SCHEMA = "rushes.start/1"
FIELDS = ("name", "style", "shape", "length", "about")
PICKED = ("style", "shape", "length")  # what the page works out until the person picks it
SHAPES = ("wide", "upright")
TRANSCRIPTS = ("transcript.srt", "transcript.vtt")  # what the transcribe step reads instead of listening
TRANSCRIPT_MOST = 5 << 20
LENGTH_LEAST, LENGTH_MOST = 10, 3600
_STYLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# What goes together when a video has another shape than its style: the frame, and captions that fit into it.
SHAPE_KEYS: dict[str, dict[str, Any]] = {
    "upright": {
        "render.width": 1080, "render.height": 1920, "picture.fit": "crop",
        "captions.max_chars": 18, "captions.size": 0.056, "captions.outline": 0.05, "captions.position": 0.708,
    },
    "wide": {
        "render.width": 1920, "render.height": 1080, "picture.fit": "crop",
        "captions.max_chars": 32, "captions.size": 0.078, "captions.outline": 0.05, "captions.position": 0.879,
    },
}  # fmt: skip
SAY = "Changed what the video should be"


def _bad(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix)


# ---------------------------------------------------------------------------------------------------------------- names
def called(file: str) -> str:
    """What a project made from this recording is called: the file's name as the person wrote it, without its ending."""
    stem = os.path.splitext(file)[0]
    return " ".join(_CONTROL.sub(" ", unicodedata.normalize("NFC", stem)).split())[: projects.NAME_MAX].strip()


def folder_name(name: str, today: date | None = None) -> str:
    """A folder name for it: plain letters, digits, spaces, dots, dashes; the day where nothing of the name is left."""
    plain = unicodedata.normalize("NFKD", name.replace("ß", "ss")).encode("ascii", "ignore").decode()
    plain = re.sub(r"[^A-Za-z0-9._ -]+", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip(" ._-")[:100].rstrip(" .")
    if not home.new_name_ok(plain) or plain.lower() in ("profiles", "example"):
        plain = f"Video {(today or date.today()).isoformat()}"
    return plain


def create(root: Path, file: str) -> dict:
    """A new project for one recording. The first free name wins, by the ``mkdir`` itself."""
    name = called(file)
    base = folder_name(name)
    for n in range(1, 1000):
        folder = base if n == 1 else f"{base} {n}"
        if home.is_link(root, folder):
            continue
        try:
            if not home.mkdir_beneath(root, folder):
                continue
        except home.Exists:
            continue
        shown = (name or base) if n == 1 else f"{name or base} {n}"
        _write(root / folder, {"schema": SCHEMA, "created": now(), "name": shown, "named": "file"})
        return {"take": folder, "path": str(root / folder), "created": True, "name": shown}
    raise RushesError("locked", "There are too many projects with this name.", fix="Rename the recording and add it again.")


# ----------------------------------------------------------------------------------------------------------- the record
def _path(take: Path) -> Path:
    folder = take / "_rushes"
    if folder.is_symlink() or (folder / FILE).is_symlink():
        raise _bad("The project's own folder is a link.", "Remove the link by hand.")
    return folder / FILE


def read(take: Path) -> dict:
    """The record, or {} where the project was not begun on the start page (or its record cannot be read)."""
    try:
        doc = json.loads(_path(take).read_text(encoding="utf-8"))
    except (OSError, ValueError, RushesError):
        return {}
    return doc if isinstance(doc, dict) and doc.get("schema") == SCHEMA else {}


def _write(take: Path, doc: dict) -> None:
    path = _path(take)
    path.parent.mkdir(exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")


def _checked(field: str, value: Any) -> Any:
    if value is None:
        return None
    if field == "name":
        return projects.check_name(value)
    if field == "style" and isinstance(value, str) and _STYLE.fullmatch(value):
        return value
    if field == "shape" and value in SHAPES:
        return value
    if field == "length" and type(value) is int and (value == 0 or LENGTH_LEAST <= value <= LENGTH_MOST):
        return value
    if field == "likely" and isinstance(value, list) and all(k in PICKED for k in value):
        return sorted(set(value))
    if field == "about" and isinstance(value, str):
        text = _CONTROL.sub("", value.replace("\r\n", "\n"))
        if len(text) > BRIEF_MOST:
            raise _bad(f"This is longer than {BRIEF_MOST} characters.", "Make it shorter.")
        return text
    raise _bad(f"{field} cannot be {value!r}", "Reload the page and choose again.")


def view(take: Path) -> dict:
    """What the start page shows. The words come from the edit log once a storyboard was made with them."""
    doc = read(take)
    about = _told(take) if _handed_on(doc) else doc.get("about") or ""
    return {
        "take": take.name, "name": doc.get("name") or take.name, "named": doc.get("named") or "folder",
        "style": doc.get("style"), "shape": doc.get("shape"), "length": doc.get("length"), "about": about, "likely": doc.get("likely") or [],
    }  # fmt: skip


def _told(take: Path) -> str:
    return str(edit_log.snapshot(take).get("brief") or "") if (take / edit_log.LOG).is_file() else ""


def save(take: Path, body: dict) -> dict:
    """Take over the fields that were sent; the others stay. Two pages at once: the later one wins, field by field."""
    if unknown := sorted(set(body) - {*FIELDS, "likely"}):
        raise _bad(f"unknown field {unknown[0]!r}", f"send any of {', '.join(FIELDS)}")
    new = {k: _checked(k, v) for k, v in body.items()}
    path = _path(take)
    path.parent.mkdir(exist_ok=True)
    with file_lock(path.with_suffix(".lock")):
        doc = read(take) or {"schema": SCHEMA, "created": now()}
        if _handed_on(doc):  # the words may have been changed on the storyboard since
            doc["about"] = doc["applied"]["chosen"]["about"] = _told(take) or None
        for key, value in new.items():
            doc.pop(key, None) if value is None else doc.__setitem__(key, value)
        if "likely" not in new and doc.get("likely"):
            doc["likely"] = [k for k in doc["likely"] if k not in new]  # picked by the person now
        if "name" in new:
            doc.pop("named", None)
            if new["name"]:
                doc["named"] = "person"
        _write(take, doc)
    return view(take)


def name_of(take: Path) -> dict | None:
    """``{name, source, updated}`` the project was given before it had a run: by the person (``manual``) or by its recording."""
    doc = read(take)
    if not doc.get("name"):
        return None
    changed = _path(take).stat().st_mtime
    return {
        "name": str(doc["name"]),
        "source": "manual" if doc.get("named") == "person" else "file",
        "updated": round(changed, 3),
    }


# ------------------------------------------------------------------------------------------------ on to the storyboard
def _chosen(doc: dict) -> dict:
    return {k: doc.get(k) or None for k in ("shape", "length", "about")}


def _handed_on(doc: dict) -> bool:
    """Whether the storyboard was made with what the page shows now."""
    return bool(doc.get("applied")) and doc["applied"].get("chosen") == _chosen(doc)


def shape_of(prof: Any) -> str:
    return "upright" if int(prof.get("render.height") or 0) > int(prof.get("render.width") or 0) else "wide"


def settings_of(doc: dict, prof: Any) -> dict[str, Any]:
    """This video's own settings for the shape and the length that were chosen; nothing for a shape the style has anyway."""
    shape, length = doc.get("shape"), doc.get("length")
    out = dict(SHAPE_KEYS[shape]) if shape in SHAPES and shape != shape_of(prof) else {}
    if length == 0 and float(prof.get("cut.selector_target_s", 0) or 0) > 0:
        out |= {"cut.selector": "off", "cut.selector_target_s": 0.0}  # picked by the person: the style's own length is off
    if length:
        out |= {"cut.selector": "earned-value", "cut.selector_target_s": float(length), "cut.target_s": float(length)}
    return out


def apply(take: Path, prof: Any) -> None:
    """Hand the choices on to the storyboard and the runs. Only what changed since the last time: whatever the person
    set somewhere else meanwhile stays."""
    doc = read(take)
    if not doc:
        return
    values, before = settings_of(doc, prof), doc.get("applied") or {"chosen": {}, "values": {}}
    put = {f"profile/{k}": v for k, v in values.items() if before["values"].get(k) != v}
    gone = [f"profile/{k}" for k in before["values"] if k not in values]
    about, told = (doc.get("about") or "").strip(), (before["chosen"].get("about") or "").strip()
    if about != told:
        if about:
            put["brief"] = about
        else:
            gone.append("brief")
    if put or gone:
        row = {"schema": edit_log.SCHEMA, "op": uuid4().hex, "by": origin.at_page(), "at": now(), "say": SAY}
        edit_log.begin(take, put, tuple(gone), row)
    if put or gone or not doc.get("applied"):
        with file_lock(_path(take).with_suffix(".lock")):
            _write(take, {**read(take), "applied": {"chosen": _chosen(doc), "values": values}})


# -------------------------------------------------------------------------------------------------------------- remove
def discard(take: Path) -> None:
    """Remove a project that holds nothing but this record: never a recording, a run or anything somebody else put there."""
    own = {FILE, "start.lock", "hashes.json", "hashes.json.lock"}
    parts = {"_rushes", edit_log.LOG, ".edit-log.lock", ".edits.lock", ".edits.lock.d"}
    inside = take / "_rushes"
    if inside.is_symlink():
        raise _bad("The project's own folder is a link.", "Remove the link by hand.")
    left = [p for p in take.iterdir() if p.name not in parts and not (p.name[0] == "." and p.suffix in (".part", ".resume"))]
    left += [p for p in inside.iterdir() if p.name not in own] if inside.is_dir() else []
    if left:
        raise _bad(f"{take.name} has files in it, so it stays.", "Remove it from the list instead: your files are kept.")
    for folder in (inside, take / ".edits.lock.d", take):
        if folder.is_symlink():
            folder.unlink()
        elif folder.is_dir():
            for p in list(folder.iterdir()):
                p.unlink()
            folder.rmdir()
