"""Read a storyboard message against one view, then save one checked edit.

Invariants:
- No part of an unclear message is applied. Test: tests/test_storyboard_words.py::test_unknown_clause_is_named_and_never_queued
- Numbers name parts on the board the person saw. Test: tests/test_storyboard_words.py::test_stale_numbers_cannot_be_confirmed
- A maximum holds on the saved board. Test: tests/test_storyboard_words.py::test_maximum_on_the_saved_board
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..broll import phrase_tokens
from ..contract import RushesError
from ..llm import Provider
from ..serve import storyboard as page
from . import approve, edits, steer, strategy

# Tokenize quotes before looking for separators. Keep the original slices for error messages.
_TOKEN = re.compile(
    r"""(?P<quote>"[^"]*"|“[^”]*”|'[^']*'|‘[^’]*’)"""
    r"""|(?P<broken>["“”‘]|(?<!\w)')"""
    r"|(?P<stop>[,;!?\r\n]|\.(?!\d)|\band\b)|\d+\.\d+|\w+(?:['’]\w+)*|.",
    re.I,
)
_ACTION = re.compile(
    r"(leave out|bring back|(?:open|start|end) with|move(?=\s+part\b)|(?:make it )?(?:at most|about))\s+(.+)", re.I
)
_EXAMPLE = "For example, “Leave out part 2.”"


class Unclear(Exception):
    """An explanation for the person who wrote the message."""


def _unknown(text: str) -> Unclear:
    return Unclear(f"I didn't understand “{text}”. {_EXAMPLE}")


def _clauses(text: str, sheet: strategy.Sheet) -> list[str]:
    start, out = 0, []
    for token in _TOKEN.finditer(text):
        if token.lastgroup == "broken":
            raise _unknown(text[start:].strip())
        if token.lastgroup != "stop":
            continue
        piece = text[start : token.start()].strip()
        tail = text[token.end() :].lstrip()
        if token[0].lower() in ("and", ","):
            if re.match(r"(?:and )?(?:part )?\d+\b", tail, re.I):
                continue  # a list of numbers
            if token[0].lower() == "and" and (not tail or tail[0] in ".,;!?"):
                raise _unknown(piece + " and")
            # Keep a name like "Sea and land" together.
            if name := re.fullmatch(r"(?:leave out|bring back) (.+)", piece, re.I):
                prefix = (name[1] + (" and " if token[0].lower() == "and" else ", ")).casefold()
                if any(sheet.name(k).casefold().startswith(prefix) for k in sheet.beats):
                    continue
        if piece:
            out.append(piece)
        start = token.end()
    if last := text[start:].strip():
        out.append(last)
    return out


@dataclass(frozen=True)
class Request:
    text: str
    kind: str
    key: str = ""
    other: str = ""
    seconds: float = 0


def _sentence(t: steer.Table, quoted: str, first: bool, text: str) -> str:
    want = phrase_tokens(quoted)
    matches = []
    for part in approve.parts_of(t.doc, t.entries, t.said):
        lines = [phrase_tokens(line) for line in re.split(r"(?<=[.!?…])\s+", part["text"])]
        if want and want in lines:
            matches.append((part, lines[0 if first else -1] == want))
    if len(matches) != 1:
        raise _unknown(text)
    part, fits = matches[0]
    if not fits:
        where = "first" if first else "last"
        raise Unclear(f"That sentence isn't the {where} one heard in part {part['n']}.")
    return part["id"]


def _expand(text: str) -> list[str]:
    """Expand only a complete list of part numbers."""
    match = re.fullmatch(r"(leave out|bring back) parts? (\d+(?:(?:, ?(?:and )?| and )(?:part )?\d+)+)", text, re.I)
    return [f"{match[1]} part {n}" for n in re.findall(r"\d+", match[2])] if match else [text]


def _read(t: steer.Table, sheet: strategy.Sheet, text: str) -> Request:
    match = _ACTION.fullmatch(text)
    if not match:
        raise _unknown(text)
    action, value = match[1].lower(), match[2]
    if action in ("leave out", "bring back"):
        if number := re.fullmatch(r"part ([1-9][0-9]*)", value, re.I):
            rows = [r for r in t.rows if r["keep"] == (action == "leave out")]
            found = [r["id"] for i, r in enumerate(rows, 1) if str(i) == number[1]]
        else:
            name = value[1:-1] if _quoted(value) else value
            found = [key for key in t.beats if sheet.name(key).casefold() == name.casefold()]
        if len(found) == 1:
            return Request(text, action, found[0])
    elif action.endswith(" with"):
        first = action != "end with"
        if _quoted(value):
            key = _sentence(t, value[1:-1], first, text)
        elif (number := re.fullmatch(r"part ([0-9]+)", value, re.I)) and number[1] in t.numbers:
            key = t.numbers[number[1]]
        else:
            raise _unknown(text)
        return Request(text, "first" if first else "last", key)
    elif action == "move":
        if move := re.fullmatch(r"part ([0-9]+) (before|after) part ([0-9]+)", value, re.I):
            a, b = t.numbers.get(move[1]), t.numbers.get(move[3])
            if a and b and a != b:
                return Request(text, move[2].lower(), a, b)
    elif length := re.fullmatch(r"([0-9]{1,9}(?:\.[0-9]+)?) (minutes?|seconds?)", value, re.I):
        seconds = float(length[1]) * (60 if length[2].lower().startswith("m") else 1)
        if seconds > 0:
            return Request(text, action.removeprefix("make it "), seconds=seconds)
    raise _unknown(text)


def _quoted(value: str) -> bool:
    match = _TOKEN.fullmatch(value)
    return bool(match and match.lastgroup == "quote")


def _conflict(a: Request, b: Request) -> Unclear:
    return Unclear(f"“{a.text}” conflicts with “{b.text}”. Which should I use?")


def _length(sheet: strategy.Sheet, rows: list[dict], requests: list[Request]) -> set[str]:
    """Choose whole parts. Keep both ends, hand edits and every part the message uses."""
    goal = limit = None
    for req in requests:
        if req.kind == "about":
            if goal and goal.seconds != req.seconds:
                raise _conflict(goal, req)
            goal = req
        if req.kind == "at most" and (not limit or req.seconds < limit.seconds):
            limit = req
    if goal and limit and goal.seconds > limit.seconds:
        raise _conflict(goal, limit)
    if not (target := goal or limit):
        return set()
    sizes = {r["id"]: round(1000 * r["s"]) for r in rows}
    total = sum(sizes.values())
    aim = 1000 * target.seconds
    if total <= aim:
        return set()
    fixed = {rows[0]["id"], rows[-1]["id"]}
    fixed.update(key for req in requests for key in (req.key, req.other))
    fixed.update(key for key in sizes if sheet.touched_by_hand(key) or sheet.beats[key].get("again"))
    shortest = sum(sizes[k] for k in fixed if k in sizes)
    if limit and shortest > limit.seconds * 1000:
        wanted = " and ".join(f"“{r.text}”" for r in requests if r.key or r == limit)
        raise Unclear(f"I can't do {wanted}. The shortest storyboard with those parts is {shortest / 1000} seconds.")
    drop = set()
    for key in sorted((k for k in sizes if k not in fixed), key=sheet.strength):
        if total <= aim:
            break
        left = total - sizes[key]
        if abs(left - aim) < total - aim or (limit and total > limit.seconds * 1000):
            drop.add(key)
            total = left
    return drop


def _plan(t: steer.Table, sheet: strategy.Sheet, requests: list[Request]) -> tuple[dict, float]:
    """Resolve all references before moving anything. Check the result of the combined edit."""
    changes: dict[str, dict] = {}
    omitted = {r.key: r for r in requests if r.kind == "leave out"}
    for r in requests:
        if r.kind != "leave out":
            for k in (r.key, r.other):
                if k in omitted:
                    raise _conflict(omitted[k], r)
        if r.kind in ("leave out", "bring back"):
            changes[f"beats/{r.key}/keep"] = {"keep": r.kind == "bring back"}

    def resolve() -> list[dict]:
        return edits.resolve(t.doc, t.said, t.entries | changes)["parts"]

    t.rows = resolve()
    # For "A before B, B before C", put B in place first. Check cycles on the final order too.
    pending = [r for r in requests if r.other]
    moves = []
    while pending:
        moving = {r.key for r in pending}
        ready = next((r for r in pending if r.other not in moving), pending[0])
        pending.remove(ready)
        moves.append(ready)
    moves.extend(r for r in requests if r.kind in ("first", "last"))
    for r in moves:
        move = {r.kind: r.other} if r.other else {"to": r.kind}
        for change in steer.move(t, move, t.part(r.key)):
            changes[change["entry"]] = change["to"]
        t.rows = resolve()
    rows = [row for row in t.rows if row["keep"]]
    if not rows:
        raise Unclear("At least one part must stay.")
    for key in _length(sheet, rows, requests):
        changes[f"beats/{key}/keep"] = {"keep": False}
    final = [row for row in resolve() if row["keep"]]
    position = {row["id"]: i for i, row in enumerate(final)}
    seconds = edits.r3(sum(row["s"] for row in final))
    for r in requests:
        if r.kind == "at most" and seconds > r.seconds:
            raise Unclear(f"That would take {seconds} seconds.")
        if r.kind in ("leave out", "bring back") and (r.key in position) != (r.kind == "bring back"):
            raise _unknown(r.text)
    for i, r in enumerate(moves):
        if r.other:
            a, b = position[r.key], position[r.other]
            fits = a < b if r.kind == "before" else a > b
        else:
            fits = position[r.key] == (0 if r.kind == "first" else len(final) - 1)
        if not fits:
            # Only moving one of the two parts (or setting the same end) can reverse this request.
            for later in reversed(moves[i + 1 :]):
                if later.key in (r.key, r.other) or (not r.other and later.kind == r.kind):
                    raise _conflict(r, later)
            raise _unknown(r.text)
    if list(position) == [row["id"] for row in sheet.kept]:
        raise Unclear(
            f"The storyboard is already {seconds} seconds long."
            if any(r.seconds for r in requests)
            else "It's already like that."
        )
    return changes, seconds


def say(take: Path, run: Path, prof: Any, text: str, *, seen: dict | None, fallback: bool = False) -> dict | None:
    """None hands an unrelated direction back to the existing cut conversation."""
    try:
        t = steer.Table(take, run, prof)
        if seen != {"rev": t.rev, "ops": t.start}:
            raise Unclear("The storyboard changed. Check the part numbers and try again.")
        if any(ord(c) < 32 and c not in "\r\n\t" for c in text):
            raise Unclear(f"I couldn't read that message. {_EXAMPLE}")
        sheet = strategy.Sheet(t.doc, t.said, t.history)
        clauses = _clauses(text, sheet)
        if fallback and clauses and not any(_ACTION.match(c) for c in clauses) and Provider(prof.section("llm")).enabled:
            return None
        requests = [_read(t, sheet, c) for clause in clauses for c in _expand(clause)]
        if not requests:
            raise _unknown(text)
        changes, seconds = _plan(t, sheet, requests)
        op = uuid4().hex
        pin = f"storyboard/{prof.name}"
        operations = []
        if pin not in t.entries:
            operations.append({"op": uuid4().hex, "set": [{"entry": pin, "to": {"rev": t.rev}}]})
        operations.append(
            {
                "op": op,
                "say": strategy.clip(" ".join(text.split()), page.SAY_MOST - 1),
                "set": [{"entry": k, "to": v} for k, v in changes.items()],
            }
        )
        page.edit(t.boards, take, run, prof.name, {"operations": operations}, profile=prof, expected=t)
        return {"status": "applied", "text": f"Storyboard updated. It lasts {seconds} seconds.", "op": op}
    except (Unclear, RushesError) as error:
        reason = error.message if isinstance(error, RushesError) else str(error)
        return {"status": "unchanged", "text": f"{reason} Nothing changed."}
