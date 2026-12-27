"""The script of a video made from an idea: ``<project>/script.json`` (``rushes.script/1``).

It holds the words that are said and what is wished for over them, and nothing the storyboard decides (order, cuts, length).
A line's number never changes, because its recording (``line-0200.mov``) and so its part of the storyboard are known by it.

``problems`` looks a script over before anything is spoken. What *must* be mended stops every way on; the rest is said.

Invariants:
- A missing recording stops the script before any picture or voice is made. Test: tests/test_idea_pictures.py::test_a_missing_recording_stops_both_pictures_and_speech
- A number or a name the person did not say needs a source. Test: tests/test_idea_script.py::test_a_fact_needs_a_source
- A line keeps its number whatever happens to the others. Test: tests/test_idea_script.py::test_a_line_keeps_its_number
- A new source keeps the drawing and writer. Test: tests/test_idea_script.py::test_a_new_source_keeps_the_drawing_and_the_writer
- A call that holds one wrong change changes nothing. Test: tests/test_idea_script.py::test_one_wrong_change_changes_nothing
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata
from collections.abc import Collection
from pathlib import Path
from typing import Any

from ..artifacts import read_artifact, write_artifact
from ..cache import read_text_shared
from ..contract import RushesError
from ..media import AUDIO_EXT, VIDEO_EXT

FILE = "script.json"
FILES = "line-{:04d}.mov"
IS_LINE = re.compile(r"line-(\d{4})\.mov")
STEP = 100  # between two new lines, so that others fit in between
SECONDS = 30.0
WORDS_S = 2.5  # words a voice says in a second
PAUSE_S = 0.7  # around each line
LINE_WORDS = 30  # more is over 12 s: no part of a storyboard is longer
LINES_MOST = 40
KINDS = ("auto", "words", "drawn", "file", "make", "find")
AUTO = {"kind": "auto"}
CHANGES = ("say", "add", "remove", "picture", "record", "speak", "title", "point", "why", "voice", "language")
CHANGES_MOST = 40

CHANGE_SCHEMA: dict[str, Any] = {
    "type": "array",
    "minItems": 1,
    "maxItems": CHANGES_MOST,
    "description": "The changes, all or none, in order.",
    "items": {
        "type": "object",
        "required": ["do"],
        "additionalProperties": False,
        "properties": {
            "do": {
                "enum": list(CHANGES),
                "description": "say: `line` and `text`, other words for a line. add: `text`, a new line `after` a line (0: first; "
                "default: last). remove: `line`. picture: `line` and `picture`. record: `line` and `file`, the person's own "
                "recording of it instead of the made voice; speak: `line`, back to the made voice. why: `line` and `text`, "
                "what it has to show. title, point: `text`. voice: `text`, how the voice should sound. "
                "language: `text`, the code of the language the lines are in, such as pl.",
            },
            "line": {"type": "integer", "minimum": 1, "description": "The line's place, 1 is the first, as before this call."},
            "after": {"type": "integer", "minimum": 0},
            "text": {"type": "string", "maxLength": 400},
            "source": {
                "type": "string",
                "maxLength": 300,
                "description": "say, add: where a number or a name comes from that the person did not say.",
            },
            "why": {"type": "string", "maxLength": 200},
            "file": {"type": "string", "minLength": 1, "maxLength": 4000},
            "picture": {
                "type": "object",
                "description": "kind auto (what the words name is drawn, else the words stand large), words, drawn (`show`: "
                "[{icon, at}], a pictogram on a word; or `scene`), file (`file` in the project, `from`), make (`say`: the "
                "image service makes it), find (`say`: the storyboard asks for the shot).",
            },
        },
    },
}


def _no(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=f"{fix}. Nothing was changed.")


# ---------------------------------------------------------------------------------------------------------- the document
def path(take: Path) -> Path:
    return Path(take) / FILE


def there(take: Path) -> bool:
    """Whether the project was made from an idea. Another program's ``script.json``, or a link, is none of ours."""
    p = path(take)
    return not p.is_symlink() and p.is_file() and _ours(p)


def in_the_way(take: Path) -> str:
    """Why a folder is no place for a new video from an idea, or "". What Rushes will write there may be somebody's already."""
    if there(take):
        return "has a script already"
    if any(p.suffix.lower() in VIDEO_EXT | AUDIO_EXT and p.is_file() and p.name[0] != "." for p in take.iterdir()):
        return "holds recordings"
    mine = re.compile(r"(line-\d{4}\..+|transcript\.(srt|vtt|json)|words\.json|script\.json)", re.I)  # Mac, Windows: one name
    names = sorted(p.name for p in take.iterdir() if mine.fullmatch(p.name) or p.name.lower() == "recordings" and p.is_file())
    return f"holds {names[0]}, and Rushes writes a file of that name" if names else ""


def _ours(p: Path) -> bool:
    try:
        doc = json.loads(read_text_shared(p))
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(doc, dict) and str(doc.get("schema")).startswith("rushes.script/")


def read(p: Path) -> dict:
    """The script in ``p``, checked."""
    return numbered(read_artifact(p, "script"))


def load(take: Path) -> dict:
    if not there(take):
        raise RushesError("usage", "There is no script here yet.", fix=f'rushes idea new {take} --idea "one sentence"')
    return read(path(take))


def save(take: Path, doc: dict) -> dict:
    _validate(numbered(doc))  # what cannot be read again is never written
    write_artifact(path(take), "script", doc)
    return doc


def clean(text: Any) -> str:
    """Text on one line, without what no voice says and no file holds: control characters and broken halves of letters."""
    return " ".join("".join(" " if unicodedata.category(c) in ("Cc", "Cs", "Co", "Cn") else c for c in str(text)).split())


def clean_idea(text: str) -> str:
    from .facts import list_marks  # noqa: PLC0415

    return clean(list_marks(text))


def numbered(doc: dict) -> dict:
    """The document with a number for every line, in the order of the lines, and a picture for each."""
    lines, gone = doc["lines"], set(doc.get("gone") or [])
    given = [ln["n"] for ln in lines if "n" in ln]
    if len(set(given)) < len(given) or given != sorted(given):
        raise RushesError("usage", "The numbers of the lines are not in rising order.", fix="leave `n` out: Rushes counts them")
    for k in ("idea", "title", "point", "voice"):
        if k in doc:
            doc[k] = clean(doc[k])
    _number(lines, gone)
    for ln in lines:
        for name in ("say", "why", "source", "title"):
            if name in ln:
                ln[name] = clean(ln[name])
        ln.setdefault("picture", dict(AUTO))
    return doc


def _number(lines: list[dict], gone: Collection[int]) -> None:
    """Give every line without a number one that no line ever had: the storyboard may still know what was done to an old one.
    Lines that come together share the room between their neighbours evenly."""
    k = 0
    while k < len(lines):
        j = k
        while j < len(lines) and "n" not in lines[j]:
            j += 1
        before, after = lines[k - 1]["n"] if k else 0, lines[j]["n"] if j < len(lines) else None
        for m in range(k, j):
            before = lines[m]["n"] = _between(before, after, gone, j - m)
        k = j + 1


def _between(before: int, after: int | None, gone: Collection[int] = (), many: int = 1) -> int:
    """A free number between two others, with room behind it for ``many - 1`` more."""
    if after is None and (n := max([before, *gone]) // STEP * STEP + STEP) <= 9999:
        return n
    after = after or 10_000
    free = [k for k in range(before + 1, after) if k not in gone]
    if len(free) < many:
        raise _full()
    want = before + (after - before) // (many + 1)
    return min(free[: len(free) - many + 1], key=lambda k: abs(k - want))


def _full() -> RushesError:
    return _no("There is no room for another line at this place.", "change the words of a line next to it")


def _renumbered(doc: dict) -> None:
    """All lines get new numbers behind every one there ever was. The storyboard takes them for new parts."""
    old = [ln.pop("n") for ln in doc["lines"] if "n" in ln]
    start = max([*old, *(doc.get("gone") or [])]) + 1
    step = min(STEP, (9999 - start) // len(doc["lines"]))
    if step < 1:
        raise _full()
    doc["gone"] = sorted({*(doc.get("gone") or []), *old})
    for k, ln in enumerate(doc["lines"]):
        ln["n"] = start + k * step


def file_of(line: dict) -> str:
    """The name of the line's recording."""
    return FILES.format(line["n"])


def filmed(line: dict) -> bool:
    """Whether the line is a recording of the person's own with a picture: nothing is drawn over it unasked."""
    return bool(line.get("_hand")) or Path(str(line.get("record") or "")).suffix.lower() in VIDEO_EXT


def seconds_of(text: str) -> float:
    """About how long a voice needs for these words, with the pause around them."""
    return words_in(text) / WORDS_S + PAUSE_S


def short_word(text: str) -> bool:
    """Whether a line of one word can stand large: a whole sentence written without spaces cannot."""
    return len(text) <= 24 and words_in(text) == 1


def words_in(text: str) -> int:
    """How many words a text has. A script without spaces has about one for two of its signs."""
    signs = len(re.findall(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]", text))
    return max(len(text.split()) - (1 if signs else 0), 0) + (signs + 1) // 2 if signs else len(text.split())


def new(idea: str, *, title: str = "", lines: list[dict] | None = None, by: str = "person", **more: Any) -> dict:
    idea = clean_idea(idea)
    if not re.search(r"\w", idea):
        raise RushesError("usage", "The idea is empty.", fix="say in one sentence what the video should be")
    if len(idea) > 2000:
        raise RushesError("usage", "The idea is longer than 2000 letters.", fix="say it shorter; the lines can hold the rest")
    return {"schema": "rushes.script/1", "idea": idea, "title": title, "lines": lines or [], "by": by, **more}


# ------------------------------------------------------------------------------------------------------- looked over
def writer(doc: dict, ln: dict) -> str:
    return str(ln.get("by") or doc.get("by") or "person")


def problems(doc: dict, take: Path | None = None, language: str = "en") -> list[dict]:
    """What is wrong with a script: ``{line, say, must}``, ``line`` the place of the line (0: the whole script)."""
    from .facts import unsourced  # noqa: PLC0415
    from .write import language_of  # noqa: PLC0415

    language = str(doc.get("language") or language)
    if language_of(" ".join(ln["say"] for ln in doc["lines"])) == "en":
        language = "en"  # whatever the script says of itself: its names can be looked for
    out: list[dict] = []

    def tell(line: int, say: str, must: bool = True) -> None:
        out.append({"line": line, "say": say, "must": must})

    said: dict[str, int] = {}
    for k, ln in enumerate(doc["lines"], 1):
        words = words_in(ln["say"])
        if not re.search(r"\w", ln["say"]):
            tell(k, "it has no words")
            continue
        if words > LINE_WORDS:
            tell(k, f"it has {words} words; one part of a video holds at most {LINE_WORDS}. Make two lines of it")
        same = re.sub(r"\W+", " ", ln["say"].lower()).strip()
        if same in said:
            tell(k, f"it says the same as line {said[same]}", must=False)
        said.setdefault(same, k)
        if (odd := unsourced(ln["say"], doc["idea"], language)) and not ln.get("source"):
            # a person is their own source, and may still have mistyped; anybody else has to name one
            own = writer(doc, ln) == "person"
            ways = (
                "Look whether it is right, or say where it comes from (source)"
                if own
                else "Say where it comes from (source), or take it out"
            )
            tell(k, f"{odd} is not in your idea. {ways}", must=not own)
        if name := ln.get("record"):
            from . import speak  # noqa: PLC0415

            if take is not None and speak.recording(take, name) is None and not speak.Ledger(take).theirs(take / file_of(ln)):
                tell(k, f"your recording {name} is missing")
            if ln.get("recorded", ln["say"]) != ln["say"]:
                tell(k, f"your recording says “{ln['recorded']}”. Record the line again, or let the voice speak it", must=False)
        for why in _picture_problems(ln, take, language):
            tell(k, why)
    known = " ".join([doc["idea"], *(ln["say"] for ln in doc["lines"])])
    for name in ("title", "point"):
        if odd := unsourced(str(doc.get(name) or ""), known, language):
            wrote = (doc.get("heads") or {}).get(name) or doc.get("by") or "person"
            tell(0, f"the {name}: {odd} is said nowhere in the script", wrote != "person")
    total, wanted = sum(seconds_of(ln["say"]) for ln in doc["lines"]), doc.get("seconds")
    if total > 180:
        tell(0, f"it is about {total:.0f} s long; a video from an idea is at most 180 s")
    elif wanted and not 0.6 * wanted <= total <= 1.5 * wanted:
        tell(0, f"it is about {total:.0f} s long, and {wanted:.0f} s were asked for", must=False)
    return out


def _picture_problems(ln: dict, take: Path | None, language: str) -> list[str]:
    pic = ln["picture"]
    kind = pic["kind"]
    if kind == "file":
        name = str(pic.get("file") or "")
        if not name:
            return ["its picture names no file"]
        if Path(name).name != name:
            return [f"its picture is named by a path ({name}). Put the file in the project and give its name"]
        if take is not None and name not in (there := {f.name for f in Path(take).iterdir() if f.is_file()}):
            near = next((f for f in sorted(there) if f.lower() == name.lower()), "")  # some systems open it, others do not
            return [f"its picture {name} is not in the project" + (f". There is {near}: write it like that" if near else "")]
    if kind in ("make", "find") and not pic.get("say"):
        return ["its picture does not say what is to be seen (say)"]
    if kind == "drawn":
        from .draw import wrong  # noqa: PLC0415

        return wrong(ln["say"], pic, language)
    return []


def must(found: list[dict]) -> list[str]:
    """What has to be mended, in words."""
    return [
        f"Line {p['line']}: {p['say']}." if p["line"] else f"{p['say'][:1].upper()}{p['say'][1:]}." for p in found if p["must"]
    ]


def refuse(doc: dict, take: Path | None, language: str = "en") -> None:
    """Stop here when the script is not good enough to be spoken."""
    if bad := must(problems(doc, take, language)):
        more = f" ({len(bad) - 3} more)" if len(bad) > 3 else ""
        raise RushesError(
            "bad_input", "The script is not ready: " + " ".join(bad[:3]) + more, fix="mend it with `rushes idea change`"
        )


# ------------------------------------------------------------------------------------------------------------- changes
def change(doc: dict, wanted: Any, own: Any = None, by: str = "person") -> list[str]:
    """Carry out ``wanted`` (``CHANGE_SCHEMA``) on ``doc`` and say what was done. ``own(line, file)`` takes a person's
    recording into the project and gives its name; ``by``: who asks for it."""
    import copy  # noqa: PLC0415

    import jsonschema  # noqa: PLC0415

    from ..artifacts import _validator  # noqa: PLC0415

    bad = next(iter(sorted(jsonschema.Draft202012Validator(CHANGE_SCHEMA).iter_errors(wanted), key=str)), None)
    if bad is not None:
        raise _no(f"This change is not understood: {bad.message[:200]}", "see docs/how-to/idea.md")
    shape = _validator("script").schema["$defs"]["picture"]
    for c in wanted:
        if "picture" in c and (e := next(iter(jsonschema.Draft202012Validator(shape).iter_errors(c["picture"])), None)):
            raise _no(f"This picture is not understood: {e.message[:200]}", "see docs/how-to/idea.md")
    new_, said = copy.deepcopy(doc), []
    places = [ln["n"] for ln in new_["lines"]]  # lines keep these places for the whole call
    recordings: dict[int, tuple[dict, str]] | None = {} if own is not None else None
    for c in wanted:
        said.append(_one(new_, c, places, recordings, by))
    if not new_["lines"]:
        raise _no("A script needs at least one line.", "keep one")
    try:
        numbered(new_)
    except RushesError:
        _renumbered(new_)  # so many lines went in at one place that no number is left there
        numbered(new_)
        said.append(
            "The lines were counted anew. What was changed about them in the storyboard has to be done again, "
            "and a file you put in the folder for a line by hand needs the line's new number."
        )
    _validate(new_)
    if recordings:
        for row, file in recordings.values():
            row["record"] = own(row, file)
        _validate(new_)
    doc.clear()
    doc.update(new_)
    return said


def _validate(doc: dict) -> None:
    from ..artifacts import _validator  # noqa: PLC0415

    if e := next(iter(sorted(_validator("script").iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))), None):
        at = "/".join(map(str, e.absolute_path)) or "script"
        raise _no(f"{at}: {e.message[:200]}", "see docs/how-to/idea.md")


def _one(doc: dict, c: dict, places: list[int], recordings: dict[int, tuple[dict, str]] | None, by: str) -> str:
    do, lines, text = c["do"], doc["lines"], clean(c.get("text") or "")
    if do == "language":
        if not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]+)*", text):
            raise _no("language needs a short code as `text`", "for example en, de, fr, pl or pt-BR")
        doc["language"] = text
        return f"The language is {text}."
    if do in ("title", "point", "voice"):
        if not text and do != "voice":
            raise _no(f"{do} needs `text`", "say the words")
        doc[do] = text
        if do != "voice":
            doc["heads"] = {**(doc.get("heads") or {}), do: by}
        return f"The {do} is “{text}”." if text else "The voice is the usual one."
    if do == "add":
        if not text:
            raise _no("add needs `text`", "say the words of the new line")
        after = int(c.get("after", len(places)))
        if after > len(places):
            raise _no(f"There is no line {after}.", f"the script has {len(places)} lines")
        behind = places[after] if after < len(places) else 10_000  # also when that line went in this call
        at = next((k for k, ln in enumerate(lines) if ln.get("n", 0) >= behind), len(lines))
        if len(lines) >= LINES_MOST:
            raise _no(f"A script has at most {LINES_MOST} lines.", "take one out first")
        row = {  # its number comes when all changes are in
            "say": text,
            "by": by,
            **{k: c[k] for k in ("why", "source", "picture") if k in c},
        }
        lines.insert(at, row)
        return f"New line {at + 1}: “{text}”"
    if "line" not in c:
        raise _no(f"{do} needs `line`", "name a line by its place; 1 is the first")
    n = int(c["line"])
    row = next((ln for ln in lines if n <= len(places) and ln.get("n") == places[n - 1]), None)
    if row is None:
        raise _no(f"There is no line {n}.", f"the script has {len(places)} lines")
    if do in ("remove", "speak") and recordings is not None:
        recordings.pop(n, None)
    if do == "remove":
        lines.remove(row)
        doc["gone"] = sorted({*(doc.get("gone") or []), row["n"]})
        return f"Line {n} is gone."
    if do == "say":
        if not text:
            raise _no("say needs `text`", "to take the line out use remove")
        changed = row["say"] != text
        if changed:
            row |= {"say": text, "by": by}
        row.pop("source", None)
        if c.get("source"):
            row["source"] = c["source"]
        told = f"Line {n} says: “{text}”"
        if changed and row["picture"]["kind"] == "drawn":  # it was tied to words that may be gone
            row["picture"] = dict(AUTO)
            told += ". Its drawing follows the new words."
        if (row.get("record") or (recordings and n in recordings)) and row.get("recorded") != text:
            told = told.rstrip(".") + ". It is still your recording of the words before: record it again."
        return told
    if do == "why":
        row["why"] = text
        return f"Line {n} has to show: {text}"
    if do == "picture":
        if not isinstance(c.get("picture"), dict) or c["picture"].get("kind") not in KINDS:
            raise _no("picture needs `picture` with a `kind`", "one of " + ", ".join(KINDS))
        row["picture"] = c["picture"]
        return f"Line {n} shows: {picture_text(row)}"
    if do == "speak":
        row.pop("record", None)
        row.pop("recorded", None)
        return f"Line {n} is said by the made voice again."
    if "file" not in c or recordings is None:
        raise _no("record needs `file`", "name the recording of this line")
    recordings[n] = row, c["file"]
    row["recorded"] = row["say"]
    return f"Line {n} is your own recording {Path(c['file']).name}."


def picture_text(ln: dict) -> str:
    """What is seen over a line, in words."""
    pic = ln["picture"]
    if pic["kind"] == "drawn":
        if "scene" in pic:
            return "a drawing"
        return "drawn: " + ", ".join(s["icon"].replace("-", " ") for s in pic.get("show", []))
    if pic["kind"] == "file":
        return str(pic.get("file"))
    if pic["kind"] in ("make", "find"):
        return f"{'to make' if pic['kind'] == 'make' else 'to find or film'}: {pic.get('say')}"
    return "the words, large" if pic["kind"] == "words" else "what the words name, drawn; else the words, large"


def near_names(name: str, names: list[str], most: int = 4) -> list[str]:
    return difflib.get_close_matches(name, names, most, 0.5)


def view(doc: dict, take: Path, language: str) -> dict:
    """The script for a program or a page, with what is wrong with it."""
    found = problems(doc, take, language)
    lines: list[dict[str, Any]] = [
        {
            "line": k, "n": ln["n"], "say": ln["say"], "seconds": round(seconds_of(ln["say"]), 1), "why": ln.get("why", ""),
            "picture": ln["picture"], "shows": picture_text(ln), **{x: ln[x] for x in ("source", "record", "title") if x in ln},
            "by": writer(doc, ln), "problems": [p["say"] for p in found if p["line"] == k],
        }
        for k, ln in enumerate(doc["lines"], 1)
    ]  # fmt: skip
    return {
        "idea": doc["idea"], "title": doc["title"], "point": doc.get("point", ""), "by": doc.get("by", "person"),
        **{k: doc[k] for k in ("model", "note", "voice", "language") if doc.get(k)}, "seconds": round(sum(r["seconds"] for r in lines), 1),
        "lines": lines, "problems": [p["say"] for p in found if not p["line"]], "ready": not must(found),
    }  # fmt: skip


def text_of(d: dict) -> str:
    """``view`` for a terminal."""
    out = [d["title"] or "Untitled", f"about {d['seconds']:.0f} s, {len(d['lines'])} lines", ""]
    for r in d["lines"]:
        out += [
            f"{r['line']:>3}  {r['say']}",
            f"       {r['shows']}" + (f"; your recording {r['record']}" if "record" in r else ""),
        ]
        out += [f"       why: {r['why']}"] if r["why"] else []
        out += [f"       source: {r['source']}"] if "source" in r else []
        out += [f"       ! {p}" for p in r["problems"]]
    out += [f"! {p}" for p in d["problems"]] + ([d["note"]] if d.get("note") else [])
    return "\n".join(out)
