"""A project before its first storyboard: its name, and what the person said the video should be.

The start page saves its choices in ``_rushes/start.json``. Making the storyboard hands the settings and the brief
to the edit log. The storyboard, runs and history read them from there.

Invariants:
- A project without footage stays in the list. Test: tests/test_start.py::test_a_project_without_footage_is_listed
- Two recordings of one name make two projects, whoever is faster. Test: tests/test_start.py::test_each_recording_gets_a_name_of_its_own
- Typed and automatic names share the same list. Test: tests/test_start.py::test_typed_and_automatic_names_share_one_list
- What the storyboard was made with is never overwritten by an older choice. Test: tests/test_start.py::test_words_changed_later_stay
- Removing never deletes a recording. Test: tests/test_start.py::test_only_a_project_without_footage_is_removed
- What the page worked out by itself is marked, so nobody learns it as the person's taste. Test: tests/test_start.py::test_untouched_projects_teach_nothing
- Setup choices are copied only at creation. Test: tests/test_setup_taste.py::test_defaults_are_a_snapshot
- A style with captions of its own shows them until the person chooses; captions it only has from base.toml stay in the
  Shorts of a wide video. Test: tests/test_start.py::test_a_style_with_its_own_captions_shows_them
- Setup can suggest verified plugins without granting access. Test: tests/test_storyboard_plugins.py::test_setup_suggestions
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import edit_log, feedback, origin, profiles, projects
from ..cache import atomic_write, file_lock
from ..contract import RushesError
from ..storyboard.edits import BRIEF_MOST
from ..util import now
from . import home

FILE = "start.json"
SCHEMA = "rushes.start/1"
FIELDS = ("name", "style", "shape", "length", "about", "subtitles")
PICKED = ("style", "shape", "length")  # what the page works out until the person picks it
SUBTITLES = ("on", "shorts", "off")
SHAPES = ("wide", "upright")
TRANSCRIPTS = ("transcript.srt", "transcript.vtt")  # what the transcribe step reads instead of listening
TRANSCRIPT_MOST = 5 << 20
LENGTH_LEAST, LENGTH_MOST = 10, 3600
MARK = re.compile(r"[0-9a-f]{8,64}")  # what the page tells one file from another by
SENT = "uploads.json"  # name -> which file was sent as it
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")

# What goes together when a video has another shape than its style: the frame, and Rushes' own captions in it. The
# captions of a style are read against these numbers (``captions_in``).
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
TOP = 0.6  # captions that stand higher than this were put there on purpose, so they stay
SIZE_MOST = {"upright": 0.088, "wide": 0.17}  # larger letters no longer hold a long word in one line
CHARS_LEAST = 10
BUSY_S = 120  # a partial file written to since then belongs to an upload that is going on
SAY = "Changed what the video should be"


def _bad(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix)


def _text(value: str) -> str:
    try:
        value.encode()
    except UnicodeEncodeError:
        raise _bad("This text has a broken character in it.", "Type it again.") from None
    return value


# Signs that stand beside a letter only when a file was read in the wrong code page: Polish, or an old Mac file.
_NOT_WESTERN = re.compile(r"[^\W\d_][¹³¿¶±¼¾¥£§†‡ƒŸ]|[¹³¶±¼¾¥£†‡ƒ][^\W\d_]")
_POLISH = set("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")


def _decoded(raw: bytes) -> str | None:
    """The text of a subtitle file, whichever program wrote it; None when its letters cannot be told."""
    for code in ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        with contextlib.suppress(UnicodeDecodeError):
            return raw.decode(code)
    for code in ("cp1252", "cp1250", "iso8859-2"):
        with contextlib.suppress(UnicodeDecodeError):
            text = raw.decode(code)
            letters = [c for c in text if c.isalpha()]
            other = [c for c in letters if c > "\x7f"]
            # another alphabet read as a western one is nearly all accented letters
            few = len(other) <= len(letters) * (0.3 if len(letters) >= 20 else 0.6)
            clean = not any("\x80" <= c < "\xa0" for c in text) and not _NOT_WESTERN.search(text)
            if few and clean and (code == "cp1252" or set(other) <= _POLISH):
                return text
    return None


def transcript(raw: bytes, name: str, seconds: float | None = None) -> bytes:
    """A transcript of the person's own as the transcribe step reads it, in UTF-8; refused when it holds no words, or
    none with a time in a recording of ``seconds``."""
    from ..stages.transcribe import read_sidecar  # noqa: PLC0415

    if (said := _decoded(raw)) is None:
        raise _bad("The letters in this file cannot be read.", "Save it as UTF-8 and choose it again.")
    text = said.encode()
    with tempfile.TemporaryDirectory() as d:
        (p := Path(d) / name).write_bytes(text)
        try:
            words = read_sidecar(p)
        except (ValueError, StopIteration):
            words = []
    if not words:
        raise _bad("There are no words with times in this file.", "Choose an .srt or .vtt file of what is said in the recording.")
    if not any(w["t1"] > w["t0"] and w["t0"] < (seconds or w["t1"]) for w in words):
        raise _bad("The times in this file do not fit this recording.", "Choose the .srt or .vtt file that belongs to it.")
    return text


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


_names = threading.Lock()


def _free_name(take: Path, name: str) -> str:
    def key(text: str) -> str:
        return unicodedata.normalize("NFC", text).casefold()

    used = set()
    for other in take.parent.iterdir():
        if other == take:
            continue
        used.add(key(other.name))
        if other.is_symlink() or not other.is_dir():
            continue
        used.add(key(str(read(other).get("name") or other.name)))
        runs = other / "_rushes"
        if not runs.is_symlink() and runs.is_dir():
            for run in runs.iterdir():
                if not run.is_symlink() and run.is_dir() and profiles.name_problem(run.name) is None:
                    used.add(key(projects.display_name(other.name, run)["name"]))
    if key(name) not in used:
        return name
    for n in itertools.count(2):
        suffix = f" {n}"
        candidate = name[: projects.NAME_MAX - len(suffix)].rstrip() + suffix
        if key(candidate) not in used:
            return candidate


def _defaults() -> dict:
    """Only project choices. No account, permissions, paths or service details travel with a project."""
    from .. import first_setup, languages  # noqa: PLC0415

    state = first_setup.read_state()
    saved = state["defaults"]
    choices: dict = {}
    if state.get("choices", {}).get("extras", {}).get("state") == "saved" and "features" in state:
        from .. import plugin_inventory  # noqa: PLC0415

        choices["plugin_suggestions"] = plugin_inventory.setup_suggestions(state["features"])
    if profiles.name_problem(saved.get("profile")) is None:
        choices["style"] = saved["profile"]
    if saved.get("subtitles") in SUBTITLES:
        choices["subtitles"] = saved["subtitles"]
    if code := languages.tag(saved.get("language")):
        choices["language"] = code
    return choices


def seed(take: Path) -> None:
    """For a newly copied example, leave any choices made in another window alone."""
    choices = _defaults()
    if not choices:
        return
    path = _path(take)
    path.parent.mkdir(exist_ok=True)
    with file_lock(path.with_suffix(".lock")):
        if not path.exists() and _fresh(take, {"fresh": True}):
            _write(take, {"schema": SCHEMA, "created": now(), "fresh": True, **choices})


def create(root: Path, file: str) -> dict:
    """A new project for one recording. The first free folder wins, by the ``mkdir`` itself."""
    name = called(_text(file))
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
        with _names:
            shown = _free_name(root / folder, name or folder)
            doc = {"schema": SCHEMA, "created": now(), "name": shown, "named": "file", "fresh": True}
            _write(root / folder, doc | _defaults())
        return {"take": folder, "path": str(root / folder), "created": True, "name": shown}
    raise RushesError("locked", "There are too many projects with this name.", fix="Rename the recording and add it again.")


# ----------------------------------------------------------------------------------------------------------- the record
def _path(take: Path) -> Path:
    folder = take / "_rushes"
    if any(p.is_symlink() for p in (folder, folder / FILE, (folder / FILE).with_suffix(".lock"))):
        raise _bad("The project's own folder is a link.", "Remove the link by hand.")
    return folder / FILE


def read(take: Path) -> dict:
    """The record, or {} where the project was not begun on the start page (or its record cannot be read)."""
    try:
        doc = json.loads(_path(take).read_text(encoding="utf-8"))
    except (OSError, ValueError, RushesError):
        return {}
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return {}
    if doc.get("subtitles") not in SUBTITLES:
        doc.pop("subtitles", None)
    done = doc.get("applied")
    if done is not None and not (isinstance(done, dict) and all(isinstance(done.get(k), dict) for k in ("chosen", "values"))):
        doc.pop("applied")  # damaged by hand: the choices are handed on once more
    return doc


def _write(take: Path, doc: dict) -> None:
    path = _path(take)
    path.parent.mkdir(exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")


def _checked(field: str, value: Any) -> Any:
    if value is None:
        return None
    if field == "subtitles":
        if value not in SUBTITLES:
            raise _bad("Choose On, Only in Shorts or Off.", "Choose again under Subtitles.")
        return value
    if isinstance(value, str):
        _text(value)
    if field == "name":
        return projects.check_name(value)
    if field == "style" and profiles.name_problem(value) is None:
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


def _fresh(take: Path, doc: dict) -> bool:
    if doc.get("fresh") is not True or doc.get("applied") or (take / "edits.json").exists() or (take / edit_log.LOG).exists():
        return False
    return not any((take / "_rushes").glob("*/state.json"))


def view(take: Path) -> dict:
    """What the start page shows. The words come from the edit log once a storyboard was made with them."""
    doc = read(take)
    about = _told(take) if _handed_on(doc) else doc.get("about") or ""
    return {
        "fresh": _fresh(take, doc), "subtitles": doc.get("subtitles"),
        "take": take.name, "name": doc.get("name") or take.name, "named": doc.get("named") or "folder",
        "style": doc.get("style"), "shape": doc.get("shape"), "length": doc.get("length"), "about": about, "likely": doc.get("likely") or [],
    }  # fmt: skip


def _told(take: Path) -> str:
    return str(edit_log.snapshot(take).get("brief") or "") if (take / edit_log.LOG).is_file() else ""


def save(take: Path, body: dict) -> dict:
    """Take over the fields that were sent; the others stay. Two pages at once: the later one wins, field by field, but
    what a page only worked out (``likely``) never replaces what the person picked."""
    if unknown := sorted(set(body) - {*FIELDS, "likely"}):
        raise _bad(f"unknown field {unknown[0]!r}", f"send any of {', '.join(FIELDS)}")
    new = {k: _checked(k, v) for k, v in body.items()}
    path = _path(take)
    path.parent.mkdir(exist_ok=True)
    with file_lock(path.with_suffix(".lock")), _names if new.get("name") else contextlib.nullcontext():
        if new.get("name"):
            new["name"] = _free_name(take, new["name"])
        doc = read(take) or {"schema": SCHEMA, "created": now()}
        # worked out by a page that has not seen what the person picked on another one: the pick stays
        held = [k for k in new.get("likely") or () if doc.get(k) is not None and k not in (doc.get("likely") or ())]
        new = {k: [f for f in v if f not in held] if k == "likely" else v for k, v in new.items() if k not in held}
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


def subtitles(prof: Any) -> tuple[str, str]:
    """Mode and reason the buttons are disabled, for both Start and Review."""
    if "captions" in (prof.get("stages.skip") or ()):
        return "off", "This taste makes no subtitles."
    return prof.get("captions.mode"), feedback.subtitle_lock(prof.get("locks"))


def own_captions(prof: Any) -> bool:
    """Whether the style itself says how its captions are. A file of Rushes that only repeats a value of base.toml does not."""
    files = [str(f) for f in prof.chain]
    usual = profiles.flatten(profiles._read(Path(files[-1])))  # noqa: SLF001
    return any(
        key.startswith("captions.")
        and where in files[:-1]
        and not (Path(where).is_relative_to(profiles.BUILTIN) and prof.values.get(key) == usual.get(key))
        for key, where in prof.source.items()
    )


def captions_decided(prof: Any) -> bool:
    """Whether captions stand in the video although nobody chose anything: the style has its own and does not turn them off."""
    return prof.get("captions.mode") != "off" and prof.get("captions.burn") is not False and own_captions(prof)


def captions_in(shape: str, prof: Any) -> dict[str, Any]:
    """The style's captions in a frame of another shape: as much larger or smaller than Rushes' own as they are in the
    style, in lines that fill as much of the width, and at the top when they stand there."""
    to, own = SHAPE_KEYS[shape], SHAPE_KEYS[shape_of(prof)]

    def of(key: str) -> float:
        return float(prof.get(f"captions.{key}") or own[f"captions.{key}"])

    size = min(to["captions.size"] * of("size") / own["captions.size"], SIZE_MOST[shape])
    # letters across the frame, in frame widths: never more than in Rushes' own captions
    style_tall = float(prof.get("render.height") or own["render.height"]) / float(prof.get("render.width") or own["render.width"])
    own_fill = own["captions.max_chars"] * own["captions.size"] * own["render.height"] / own["render.width"]
    filled = min(of("max_chars") * of("size") * style_tall / own_fill, 1.0)
    chars = int(filled * to["captions.max_chars"] * to["captions.size"] / size + 0.5)
    outline = prof.get("captions.outline")
    return {
        "captions.max_chars": max(CHARS_LEAST, chars),
        "captions.size": round(size, 4),
        "captions.outline": to["captions.outline"] if outline is None else outline,
        "captions.position": of("position") if of("position") < TOP else to["captions.position"],
    }


def own_length(values: dict[str, Any]) -> int:
    """The length a style asks for itself, in seconds; 0: none."""
    return round(float(values.get("cut.selector_target_s") or 0)) if values.get("cut.selector", "off") != "off" else 0


def settings_of(doc: dict, prof: Any) -> dict[str, Any]:
    """This video's own settings for the shape and the length that were chosen; nothing for a shape the style has anyway."""
    shape, length = doc.get("shape"), doc.get("length")
    if "shape" in (doc.get("likely") or ()) and doc.get("style") not in (None, getattr(prof, "name", None)):
        shape = None  # worked out for another style
    out = SHAPE_KEYS[shape] | captions_in(shape, prof) if shape in SHAPES and shape != shape_of(prof) else {}
    if length == 0 and float(prof.get("cut.selector_target_s", 0) or 0) > 0:
        out |= {"cut.selector": "off", "cut.selector_target_s": 0.0}  # picked by the person: the style's own length is off
    if length:
        out |= {"cut.selector": "earned-value", "cut.selector_target_s": float(length), "cut.target_s": float(length)}
    return out


def _follows(doc: dict, values: dict[str, Any]) -> dict[str, Any]:
    """The part of ``values`` (``settings_of``) that nobody picked: the captions and the crop that go with a shape, and the
    shape or the length itself where the page worked it out."""
    likely = doc.get("likely") or ()
    picked = set() if "shape" in likely else {"render.width", "render.height"}
    picked |= set() if "length" in likely else {k for k in values if k.startswith("cut.")}
    return {k: v for k, v in values.items() if k not in picked}


def worked_out(take: Path) -> dict[str, Any]:
    """The settings of this video that this page worked out by itself. They say nothing about what the person likes."""
    doc = read(take)
    done = doc.get("applied") or {}
    if "worked_out" in done:
        return done["worked_out"] if isinstance(done["worked_out"], dict) else {}
    if not done:
        return {}
    out = _follows(doc, done["values"])  # from before it was written down
    if doc.get("subtitles") is None:
        out["captions.burn"] = int(done["values"].get("render.height", 0)) > int(done["values"].get("render.width", 1))
    return out


def apply(take: Path, prof: Any) -> None:
    """Hand the choices on to the storyboard and the runs. Only what changed since the last time: whatever the person
    set somewhere else meanwhile stays."""
    doc = read(take)
    if not doc:
        return
    values, before = settings_of(doc, prof), doc.get("applied") or {"chosen": {}, "values": {}}
    put = {f"profile/{k}": v for k, v in values.items() if before["values"].get(k) != v}
    # Only the first handoff from Start. Later runs must never undo a choice made in Review.
    mode, lock = subtitles(prof)
    choice = doc.get("subtitles")
    mine = {k: v for k, v in worked_out(take).items() if k in ("captions.burn", "captions.mode")} | _follows(doc, values)
    if not lock and (choice or mode != "off") and _fresh(take, doc):
        upright = shape_of(values if "render.width" in values else prof) == "upright"
        patch = {"captions.mode": "off"} if choice == "off" else {"captions.burn": upright or choice == "on"}
        if choice is None and captions_decided(prof):
            patch = {"captions.burn": True}
        if mode == "off" and choice != "off":
            patch["captions.mode"] = "running"
        profiles.with_take_values(prof, patch, "Start")
        put.update({f"profile/{k}": v for k, v in patch.items()})
        if choice is None:
            mine |= patch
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
            _write(take, {**read(take), "applied": {"chosen": _chosen(doc), "values": values, "worked_out": mine}})


# ------------------------------------------------------------------------------------------------ which file was sent
def _sent(take: Path) -> dict:
    try:
        doc = json.loads((_path(take).parent / SENT).read_text(encoding="utf-8"))
    except (OSError, ValueError, RushesError):
        return {}
    return doc if isinstance(doc, dict) else {}


def remember(take: Path, name: str, mark: str) -> None:
    """``name`` is the file that ``mark`` stands for, as it is now. Only a help for the next upload: never an error."""
    with contextlib.suppress(OSError, RushesError):
        if not mark:
            return
        st, path = (take / name).stat(), _path(take).parent / SENT
        path.parent.mkdir(exist_ok=True)
        if path.is_symlink() or path.with_suffix(".lock").is_symlink():
            return
        with file_lock(path.with_suffix(".lock")):
            doc = {k: v for k, v in _sent(take).items() if (take / k).is_file()} | {name: [mark, st.st_size, st.st_mtime_ns]}
            with atomic_write(path) as tmp:
                tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def upload_marks(take: Path) -> dict[str, str]:
    """Content marks of uploads that have not changed since they arrived."""
    marks = {}
    for name, row in _sent(take).items():
        if not home.new_name_ok(name) or not isinstance(row, list) or len(row) != 3:
            continue
        with contextlib.suppress(OSError):
            st = (take / name).lstat()
            if row[1:] == [st.st_size, st.st_mtime_ns] and isinstance(row[0], str) and MARK.fullmatch(row[0]):
                marks[name] = row[0]
    return marks


def sent_before(take: Path, mark: str) -> str:
    """The name under which the file ``mark`` stands for was sent; "" when it was not, or was changed since."""
    return next((name for name, got in upload_marks(take).items() if mark == got), "")


# -------------------------------------------------------------------------------------------------------------- remove
def discard(take: Path, mine: frozenset[str] = frozenset()) -> None:
    """Remove a project that holds nothing but this record: never a recording, a run or anything somebody else put there.
    ``mine``: the marks of files that the asker was sending and gives up."""
    if not read(take):
        raise _bad(f"{take.name} was not begun here, so it stays.", "Remove it from the list instead.")
    if any(
        p.name[0] == "."
        and p.suffix in (".part", ".resume")
        and time.time() - p.stat().st_mtime < BUSY_S
        and p.stem.partition("~")[2] not in mine - {""}
        for p in take.iterdir()
    ):
        raise _bad(f"A recording is on its way to {take.name}.", "Cancel it first, or wait two minutes.")
    own = {FILE, "start.lock", "hashes.json", "hashes.json.lock", SENT, "uploads.lock"}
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
