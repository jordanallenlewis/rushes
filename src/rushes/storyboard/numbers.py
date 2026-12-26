"""Numbers shown on a part of the storyboard (#1098): from "show this file here" to a row of ``scenes`` in the history.

The command line, an agent and the page all come through `compose`, which looks the document over and draws it once in
memory: what cannot be drawn is refused with its reason before anything is written.

An entry is ``scenes/{"file":<recording>,"t":<first word>}``. It belongs to the part that starts its words.

Invariants:
- A new picture cannot hide one already on the storyboard. Test: tests/test_numbers_storyboard.py::test_a_second_picture_cannot_hide_the_first
- A document that cannot be drawn never reaches the history. Test: tests/test_numbers_storyboard.py::test_what_cannot_be_drawn_changes_nothing
- The page, the command line and an agent write the same row. Test: tests/test_numbers_storyboard.py::test_one_document_everywhere
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..contract import RushesError
from ..edit_log import key_of
from ..scenes import numbers
from ..scenes.numbers import D, T

NEAR_S = 0.02


def _no(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, fix=fix + ". Nothing was changed.")


def tables(take: Path) -> list[dict]:
    """The tables of a take with their columns; one that cannot be read says why."""
    out = []
    for name in T.names(take):
        try:
            out.append(_as_found(T.read(take, name)))
        except (T.BadTable, OSError) as e:
            out.append({"file": name, "problem": str(e)})
    return out


def _as_found(table: T.Table) -> dict:
    """What a table holds, and which of its columns a picture takes when nobody names them: the form shows these. One that is
    called like a place and can be something else (``unsure``) is taken only when there is no other."""
    doc = {"kind": "bars"}
    x, y = D._columns(doc, table)  # noqa: SLF001
    sure, unsure = D.places_of(table)
    if D.unordered(doc, table):
        able = [c for c in table.columns if table.kind(c) == "number" and c not in sure]
        x, y = "", [] if len(able) > 1 and able[0] in unsure else able[:1]
    elif y and D.unsure(doc, table):
        y = []
    lat, lon = (c if c in sure else "" for c in D._whereabouts({}, table))  # noqa: SLF001
    found = {"x": x, "y": y[0] if y else "", "lat": lat, "lon": lon}
    found |= {"places": [c for c in table.columns if c in sure and c not in (lat, lon)]}
    found |= {"unsure": [c for c in table.columns if c in unsure]}
    return {**table.about(), "found": {k: v for k, v in found.items() if v}}


def of_part(entries: dict[str, Any], beat: dict) -> list[tuple[str, dict]]:
    """The data pictures of one part: (entry, row)."""
    at = beat["at"]
    return [
        (k, v)
        for k, v in entries.items()
        if k.startswith("scenes/")
        and numbers.is_one(v.get("scene"))
        and v.get("file", at["file"]) == at["file"]
        and at["t0"] - NEAR_S <= v["t"] < at["t1"]
    ]


def row_ok(row: Any, beats: Sequence[dict]) -> bool:
    """Whether a row could be one of the storyboard's: a sound document on the words of a part that is there."""
    import jsonschema  # noqa: PLC0415

    if not isinstance(row, dict) or set(row) != {"file", "t", "until", "scene"} or not numbers.is_one(row["scene"]):
        return False
    if not all(isinstance(row[k], (int, float)) and row[k] >= 0 for k in ("t", "until")) or row["until"] < row["t"]:
        return False
    if set(row["scene"]) != {"data"} or not jsonschema.Draft202012Validator(D.SCHEMA).is_valid(row["scene"]["data"]):
        return False
    return any(
        b["at"]["file"] == row["file"] and b["at"]["t0"] - NEAR_S <= row["t"] and row["until"] <= b["at"]["t1"] + NEAR_S
        for b in beats
    )


def compose(take: Path, file: str, words: Sequence[Sequence[Any]], data: dict) -> tuple[str, dict]:
    """(entry, row) for a document on ``words`` (``[text, t0, t1]`` of the recording ``file``). The checksum is filled in."""
    if not words:
        raise _no("Nobody speaks here, and a picture of numbers follows the words.", "choose a part in which something is said")
    try:
        table = T.read(take, str(data.get("file") or ""))
    except T.BadTable as e:
        have = ", ".join(T.names(take)) or "none yet"
        raise _no(f"{e}.", f"the tables here: {have}. Add one with `rushes project add <take> --file numbers.csv`") from None
    if "sha256" in data:  # one that was kept before, as it is now looked at again
        data = {**data, "sha256": table.sha256}
    first, last = words[0][1], words[-1][1]
    if wrong := [w for w in D.problems(data, table, _words(words))]:
        raise _no("; ".join(wrong) + ".", "correct the document")
    if ask := D.unsure({k: v for k, v in data.items() if k != "sha256"}, table.told(data.get("decimal"), data.get("letters"))):
        raise _no(ask + ".", "correct the document")  # it is sent now: that it was kept once does not say which column is meant
    data = {**D.settled(data, table), "sha256": table.sha256}
    if outside := [m for m in numbers.moments(data) if not first - NEAR_S <= m.get("t", first) <= last + NEAR_S]:
        raise _no(f"{outside[0].get('word') or 'A moment'!r} is not said while the picture is shown.", "choose a word of these")
    row = {"file": file, "t": first, "until": last, "scene": {"data": data}}
    return f"scenes/{key_of('scenes', row)}", row


def asked(
    take: Path, text: str, file: str | None, words: Sequence[Sequence[Any]], cfg: dict | None, told: dict | None = None
) -> list[tuple[dict, dict]]:  # fmt: skip
    """A request in words as documents to try, the best first, each with who wrote it. ``told``: how the file is written, when
    that had to be asked (``decimal``, ``letters``)."""
    told = told or {}
    from ..scenes.numbers import write  # noqa: PLC0415

    have = T.names(take)
    if file is None and len(have) != 1:
        names = ", ".join(have) or "none yet: add one with `rushes project add <take> --file numbers.csv`"
        raise _no("Say which table to show.", f"the tables here: {names}")
    try:
        table = T.read(take, file or have[0]).told(told.get("decimal"), told.get("letters"))
        text_, ways = T.decode(T.contents(take, table.name), table.name)
        raw = ways.get(told.get("letters", ""), text_)[:4000]
        got, who = write.write(cfg, text, table, _words(words), raw)
        rules = write.by_rule(text, table, _words(words), raw)
    except (T.BadTable, ValueError) as e:
        raise _no(f"{str(e).rstrip('.')}.", "say it in other words, or fill in the fields") from None
    got, rules = ({**d, **told} for d in (got, rules))
    return (
        [(got, who), (rules, {"by": "rules", "why": "the model's picture could not be drawn"})]
        if who["by"] == "model"
        else [(got, who)]
    )


def _words(words: Sequence[Sequence[Any]]) -> list:
    from ..scenes.say import Word  # noqa: PLC0415

    return [Word(float(a), float(b), str(t)) for t, a, b in words]


def drawn(
    take: Path, doc: dict, said: dict, entries: dict[str, Any], entry: str, profile: Any, first: dict, captions: bool
) -> dict:
    """The scene of one entry as the storyboard would play it. Refused with the reason when it cannot be drawn."""
    from . import drawn as board  # noqa: PLC0415

    why: dict[str, str] = {}
    got = board.scenes_of(doc, said, entries, profile, first, captions, take=take, why=why)
    found = next((s for s in got if s.get("entry") == entry), None)
    clash = False
    if why.keys() - {entry}:
        others = {k: v for k, v in entries.items() if k != entry}
        before = board.scenes_of(doc, said, others, profile, first, captions, take=take)
        clash = any(s.get("entry") in why for s in before)
    if found is None and not clash:
        alone = {k: v for k, v in entries.items() if not k.startswith("scenes/") or k == entry}
        if len(alone) < len(entries):
            single = board.scenes_of(doc, said, alone, profile, first, captions, take=take)
            clash = any(s.get("entry") == entry for s in single)
    if clash:
        raise _no("These pictures overlap or leave too little time to read one of them.", "choose words farther apart")
    if found is None:
        reason = why.get(entry) or "the step that draws scenes is switched off in this style"
        raise _no(f"This picture cannot be drawn: {reason}.", "change what it shows or the words it is shown on")
    return found


def _with_columns(take: Path, data: dict) -> dict:
    """A kept document with the names of the columns it is drawn from, when an earlier version left them out and that is sure."""
    try:
        table = T.read(take, data["file"])
        if data.get("sha256") != table.sha256:
            return data
        return data if D.unsure(data, table.told(data.get("decimal"), data.get("letters"))) else D.settled(data, table)
    except (T.BadTable, OSError):
        return data


def view(doc: dict, entries: dict[str, Any], why: dict[str, str], take: Path) -> dict[str, list[dict]]:
    """Part -> its data pictures, for the page and for ``rushes storyboard view``."""
    out = {}
    for b in [*doc["beats"], *doc["left_out"]]:
        if rows := of_part(entries, b):
            out[b["id"]] = [
                {
                    "entry": k,
                    "t": v["t"],
                    "until": v.get("until"),
                    "data": _with_columns(take, v["scene"]["data"]),
                    "problem": why.get(k, ""),
                }
                for k, v in rows
            ]
    return out


def stamp(take: Path) -> list:
    """Changes when a table does."""
    out = []
    for name in T.names(take):
        st = (Path(take) / T.FOLDER / name).stat()
        out.append([name, st.st_mtime_ns, st.st_size])
    return out


def as_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)
