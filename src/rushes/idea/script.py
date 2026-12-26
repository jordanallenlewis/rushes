"""The script of a video made from an idea: ``<project>/script.json`` (``rushes.script/1``).

It holds the words that are said and what is wished for over them, and nothing the storyboard decides (order, cuts, length).
A line's number never changes, because its recording (``line-0200.mov``) and so its part of the storyboard are known by it.

``problems`` looks a script over before anything is spoken. What *must* be mended stops every way on; the rest is said.

Invariants:
- A number or a name the person did not say needs a source. Test: tests/test_idea_script.py::test_a_fact_needs_a_source
- A line keeps its number whatever happens to the others. Test: tests/test_idea_script.py::test_a_line_keeps_its_number
- A call that holds one wrong change changes nothing. Test: tests/test_idea_script.py::test_one_wrong_change_changes_nothing
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from ..artifacts import read_artifact, write_artifact
from ..contract import RushesError
from ..media import VIDEO_EXT

FILE = "script.json"
FILES = "line-{:04d}.mov"
IS_LINE = re.compile(r"line-(\d{4})\.\w+$")
STEP = 100  # between two new lines, so that others fit in between
SECONDS = 30.0
WORDS_S = 2.5  # words a voice says in a second
PAUSE_S = 0.7  # around each line
LINE_WORDS = 30  # more is over 12 s: no part of a storyboard is longer
LINES_MOST = 40
KINDS = ("auto", "words", "drawn", "file", "make", "find")
AUTO = {"kind": "auto"}
CHANGES = ("say", "add", "remove", "picture", "record", "speak", "title", "point", "why", "voice")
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
                "what it has to show. title, point: `text`. voice: `text`, how the voice should sound.",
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
    return path(take).is_file()


def load(take: Path) -> dict:
    if not there(take):
        raise RushesError("usage", "There is no script here yet.", fix=f'rushes idea new {take} --idea "one sentence"')
    return complete(read_artifact(path(take), "script"))


def save(take: Path, doc: dict) -> dict:
    write_artifact(path(take), "script", complete(doc))
    return doc


def complete(doc: dict) -> dict:
    """The document with a number for every line, in the order of the lines, and a picture for each."""
    lines = doc["lines"]
    given = [ln["n"] for ln in lines if "n" in ln]
    if len(set(given)) < len(given) or given != sorted(given):
        raise RushesError("usage", "The numbers of the lines are not in rising order.", fix="leave `n` out: Rushes counts them")
    for k, ln in enumerate(lines):
        ln["say"] = " ".join(str(ln["say"]).split())
        if "n" not in ln:
            before = lines[k - 1]["n"] if k else 0
            ln["n"] = _between(before, next((x["n"] for x in lines[k + 1 :] if "n" in x), None))
        ln.setdefault("picture", dict(AUTO))
    return doc


def _between(before: int, after: int | None) -> int:
    n = before + STEP if after is None else (before + after) // 2
    if n in (before, after) or n > 9999:
        raise _no("There is no room for another line at this place.", "change the words of a line next to it")
    return n


def file_of(line: dict) -> str:
    """The name of the line's recording."""
    return FILES.format(line["n"])


def filmed(line: dict) -> bool:
    """Whether the line is a recording of the person's own with a picture: nothing is drawn over it unasked."""
    return Path(str(line.get("record") or "")).suffix.lower() in VIDEO_EXT


def seconds_of(text: str) -> float:
    """About how long a voice needs for these words, with the pause around them."""
    return len(text.split()) / WORDS_S + PAUSE_S


def new(idea: str, *, title: str = "", lines: list[dict] | None = None, by: str = "person", **more: Any) -> dict:
    idea = " ".join(str(idea).split())
    if not idea:
        raise RushesError("usage", "The idea is empty.", fix="say in one sentence what the video should be")
    if len(idea) > 2000:
        raise RushesError("usage", "The idea is longer than 2000 letters.", fix="say it shorter; the lines can hold the rest")
    return {"schema": "rushes.script/1", "idea": idea, "title": title, "lines": lines or [], "by": by, **more}


# ------------------------------------------------------------------------------------------------------- looked over
def english(language: str) -> bool:
    return language.split("-")[0].lower() in ("en", "auto", "")


def unsourced(text: str, known: str, language: str = "en") -> str | None:
    """The number or the name in ``text`` that ``known`` does not hold, or None. In other languages a capital says nothing
    about a name, so only the numbers are looked at."""
    from ..storyboard.propose import _facts, unsupported  # noqa: PLC0415 - the rule for every text of a storyboard

    if english(language):
        why = unsupported(text, known)
        return why and why.removesuffix(" is not in the recordings")
    have = _facts(known) | set(re.findall(r"\d+", known))
    odd = sorted(n for n in _facts(text) if n not in have and n.isdigit())
    return f"the number {odd[0]}" if odd else None


def problems(doc: dict, take: Path | None = None, language: str = "en") -> list[dict]:
    """What is wrong with a script: ``{line, say, must}``, ``line`` the place of the line (0: the whole script)."""
    out: list[dict] = []

    def tell(line: int, say: str, must: bool = True) -> None:
        out.append({"line": line, "say": say, "must": must})

    said: dict[str, int] = {}
    for k, ln in enumerate(doc["lines"], 1):
        words = ln["say"].split()
        if not re.search(r"\w", ln["say"]):
            tell(k, "it has no words")
            continue
        if len(words) > LINE_WORDS:
            tell(k, f"it has {len(words)} words; one part of a video holds at most {LINE_WORDS}. Make two lines of it")
        same = re.sub(r"\W+", " ", ln["say"].lower()).strip()
        if same in said:
            tell(k, f"it says the same as line {said[same]}", must=False)
        said.setdefault(same, k)
        if (odd := unsourced(ln["say"], doc["idea"], language)) and not ln.get("source"):
            tell(k, f"{odd} is not in your idea. Say where it comes from (source), or take it out")
        for why in _picture_problems(ln, take, language):
            tell(k, why)
    known = " ".join([doc["idea"], *(ln["say"] for ln in doc["lines"])])
    for name in ("title", "point"):
        if odd := unsourced(str(doc.get(name) or ""), known, language):
            tell(0, f"the {name}: {odd} is said nowhere in the script")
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
        if take is not None and not (Path(take) / name).is_file():
            return [f"its picture {name} is not in the project"]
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


def refuse(doc: dict, take: Path | None, language: str) -> None:
    """Stop here when the script is not good enough to be spoken."""
    if bad := must(problems(doc, take, language)):
        more = f" ({len(bad) - 3} more)" if len(bad) > 3 else ""
        raise RushesError(
            "bad_input", "The script is not ready: " + " ".join(bad[:3]) + more, fix="mend it with `rushes idea change`"
        )


# ------------------------------------------------------------------------------------------------------------- changes
def change(doc: dict, wanted: Any, own: Any = None) -> list[str]:
    """Carry out ``wanted`` (``CHANGE_SCHEMA``) on ``doc`` and say what was done. ``own(line, file)`` takes a person's
    recording into the project and gives its name."""
    import copy  # noqa: PLC0415

    import jsonschema  # noqa: PLC0415

    bad = next(iter(sorted(jsonschema.Draft202012Validator(CHANGE_SCHEMA).iter_errors(wanted), key=str)), None)
    if bad is not None:
        raise _no(f"This change is not understood: {bad.message[:200]}", "see docs/how-to/idea.md")
    new_, said = copy.deepcopy(doc), []
    places = [ln["n"] for ln in new_["lines"]]  # lines keep these places for the whole call
    for c in wanted:
        said.append(_one(new_, c, places, own))
    if not new_["lines"]:
        raise _no("A script needs at least one line.", "keep one")
    complete(new_)
    _validate(new_)
    doc.clear()
    doc.update(new_)
    return said


def _validate(doc: dict) -> None:
    from ..artifacts import _validator  # noqa: PLC0415

    if e := next(iter(sorted(_validator("script").iter_errors(doc), key=lambda e: list(map(str, e.absolute_path)))), None):
        at = "/".join(map(str, e.absolute_path)) or "script"
        raise _no(f"{at}: {e.message[:200]}", "see docs/how-to/idea.md")


def _one(doc: dict, c: dict, places: list[int], own: Any) -> str:
    do, lines, text = c["do"], doc["lines"], " ".join(str(c.get("text") or "").split())
    if do in ("title", "point", "voice"):
        if not text and do != "voice":
            raise _no(f"{do} needs `text`", "say the words")
        doc[do] = text
        return f"The {do} is “{text}”." if text else "The voice is the usual one."
    if do == "add":
        if not text:
            raise _no("add needs `text`", "say the words of the new line")
        after = c.get("after", len(places))
        if after > len(places):
            raise _no(f"There is no line {after}.", f"the script has {len(places)} lines")
        behind = places[after] if after < len(places) else 10_000  # also when that line went in this call
        at = next((k for k, ln in enumerate(lines) if ln["n"] >= behind), len(lines))
        if len(lines) >= LINES_MOST:
            raise _no(f"A script has at most {LINES_MOST} lines.", "take one out first")
        before, next_ = lines[at - 1]["n"] if at else 0, lines[at]["n"] if at < len(lines) else None
        row = {"n": _between(before, next_), "say": text, **{k: c[k] for k in ("why", "source", "picture") if k in c}}
        lines.insert(at, row)
        return f"New line {at + 1}: “{text}”"
    if "line" not in c:
        raise _no(f"{do} needs `line`", "name a line by its place; 1 is the first")
    n = c["line"]
    row = next((ln for ln in lines if n <= len(places) and ln["n"] == places[n - 1]), None)
    if row is None:
        raise _no(f"There is no line {n}.", f"the script has {len(places)} lines")
    if do == "remove":
        lines.remove(row)
        return f"Line {n} is gone."
    if do == "say":
        if not text:
            raise _no("say needs `text`", "to take the line out use remove")
        row["say"] = text
        row.pop("source", None)  # it was about the words before
        if c.get("source"):
            row["source"] = c["source"]
        if row["picture"]["kind"] == "drawn":  # it was tied to words that may be gone
            row["picture"] = dict(AUTO)
            return f"Line {n} says: “{text}”. Its drawing follows the new words."
        return f"Line {n} says: “{text}”"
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
        return f"Line {n} is said by the made voice again."
    if "file" not in c or own is None:
        raise _no("record needs `file`", "name the recording of this line")
    row["record"] = own(row, c["file"])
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
            "problems": [p["say"] for p in found if p["line"] == k],
        }
        for k, ln in enumerate(doc["lines"], 1)
    ]  # fmt: skip
    return {
        "idea": doc["idea"], "title": doc["title"], "point": doc.get("point", ""), "by": doc.get("by", "person"),
        **{k: doc[k] for k in ("model", "note", "voice") if doc.get(k)}, "seconds": round(sum(r["seconds"] for r in lines), 1),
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
