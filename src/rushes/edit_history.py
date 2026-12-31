"""Undo, redo, go back, take one older change out, and name a state, for every edit of a take (#850).

All of it is rows of the one log (``rushes.edit_log``); this module works out which rows, and says in plain words what
a step means before it is taken. ``act`` never guesses: when a later change needs the one to be undone, or changed the
same thing again, it answers with ``ask`` and changes nothing until it is called again with those changes ``agreed``.

``steps`` turns what a writer did to edits.json (feedback, going back to a finished version, a reply taken back) into
rows, one for each decision, with what each needs.

Invariants:
- Undoing a change that a later one needs asks first. Test: tests/test_edit_history.py::test_undo_asks_when_a_later_change_needs_it
- One change can always be undone alone, and no later one is lost. Test: tests/test_edit_history.py::test_only_this_one_leaves_the_later_ones_alone
- Changes and undos in any order give what the remaining changes make. Test: tests/test_edit_undo_properties.py::test_the_edit_is_what_the_remaining_changes_make
- Two people at once: neither step is lost, and one undone twice is undone once. Test: tests/test_edit_history.py::test_two_people_at_once
- Two versions differ only where somebody changed something, not in what Rushes notes with a change. Test: tests/test_clips_in_time.py::test_comparing_versions_names_only_what_somebody_changed
- An undo while a run reads the edits is kept, and reaches edits.json afterwards. Test: tests/test_edit_history.py::test_undo_while_a_run_reads_the_edits
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from . import cut_spans, edit_log
from .contract import RushesError
from .edit_log import undoes
from .util import now

START = "start"  # ``back`` to before the first change
ACTIONS = ("undo", "redo", "back", "name", "forget")
MOST_NAME = 80
SAY_MOST = 160


class Shows(Protocol):
    """What a storyboard shows (``serve.storyboard.Showing``), for ``compare``."""

    def state(self, entries: dict) -> dict | None:
        """What one sees and hears with these edits: style -> its title and its parts in order, with their pictures. None:
        there is no storyboard to ask, or not every one the edits were made on can be opened."""

    def own_note(self, entry: str) -> bool:
        """Whether an ``offers/<id>`` is the note of a picture somebody took off a part, which Rushes writes with that change."""


def _usage(message: str, fix: str) -> RushesError:
    return RushesError("usage", message, file=edit_log.LOG, fix=fix)


def row(by: str, **what: Any) -> dict:
    return {"schema": edit_log.SCHEMA, "op": uuid4().hex, "by": by, "at": now(), **what}


# ------------------------------------------------------------------------------------------------- what a step means
def said(row: dict) -> str:
    """What a change is called."""
    if row.get("by") == "file":
        return "Changed edits.json by hand"
    return row.get("say") or f"Changed {edit_log.plain(row['set'][0]['entry'] if row.get('set') else '')}"


def _order_note(row: dict) -> bool:
    """The order of the lists, told to a log of an earlier version that did not know it."""
    return row.get("by") == "file" and "say" not in row and row.get("set") == []


def quiet(row: dict) -> bool:
    """No change of its own: the note of which storyboard an edit was made on, which goes with that edit, or of an order."""
    return (
        _order_note(row)
        or "set" in row
        and "say" not in row
        and bool(k := _keys(row))
        and all(x.startswith("storyboard/") for x in k)
    )


def _keys(row: dict) -> set[str]:
    return {c["entry"] for c in row.get("set", [])}


def _changed(row: dict) -> set[str]:
    """The entries a change is about, without those Rushes writes with it: two changes of one part do not meet there."""
    return {k for k in _keys(row) if not edit_log.AUTOMATIC.fullmatch(k)}


def latest(operations: list[dict]) -> tuple[str | None, str | None]:
    """What Undo and Redo act on: the last change in force, and the last step back that no change followed."""
    off = out_of_force(operations)
    sets = {r["op"] for r in operations if "set" in r and not quiet(r)}
    undo = next((r["op"] for r in reversed(operations) if r["op"] in sets - off), None)
    for r in reversed(operations):
        if r["op"] in off:
            continue
        if r["op"] in sets:
            break
        if not sets.isdisjoint(undoes(r)):  # a step back; one that only undid a step back was itself a redo
            return undo, r["op"]
    return undo, None


def out_of_force(operations: list[dict]) -> set[str]:
    """The operations that an undo in force took back."""
    off: set[str] = set()
    for r in reversed(operations):
        if r["op"] not in off:
            off.update(undoes(r))
    return off


def undone(take: Path) -> set[str]:
    """The operations of a take that are not in force; none without a history."""
    if not (Path(take) / edit_log.LOG).is_file():
        return set()
    return out_of_force(edit_log._update(Path(take), read_only=True)[1]["operations"])


def become(take: Path, doc: dict, say: str, by: str, *, undo: list[str] | None = None) -> None:
    """Make edits.json say ``doc``, as one change in the history. ``undo``: the rows that made the difference; when
    undoing them gives exactly ``doc`` that is what is recorded. The caller holds the take's ``EditsLock``."""
    state, history = edit_log._update(take)
    want = edit_log._entries(doc, edit_log.file_part(state["entries"]), edit_log.told(history))
    known = {r["op"] for r in history["operations"]} - out_of_force(history["operations"])
    if undo and known.issuperset(undo):
        new = row(by, undo=undo)
        after = edit_log.add_up(history["start"], [*history["operations"], new])["entries"]
        if not edit_log.differ(edit_log.document(after), doc):
            edit_log.write(take, [new], held=True)
            return
    if changes := edit_log.difference(edit_log.file_part(state["entries"]), want):
        edit_log.write(take, [row(by, say=say, **changes)], held=True)


def _about_names(operations: list[dict]) -> set[str]:
    """The rows that give a name, take one away or bring one back: no change of the edit."""
    names: set[str] = set()
    for r in operations:
        if "name" in r or undoes(r) and names.issuperset(undoes(r)):
            names.add(r["op"])
    return names


def _in_force(operations: list[dict]) -> set[str]:
    """The changes and names that count."""
    return {r["op"] for r in operations if not undoes(r)} - out_of_force(operations)


def _made_on(operations: list[dict], op: str) -> list[str]:
    """The note of which storyboard an edit of it was made on: it goes with the edit."""
    at = next(n for n, r in enumerate(operations) if r["op"] == op)
    if not _keys(operations[at]) - edit_log.file_part(dict.fromkeys(_keys(operations[at]))).keys():
        return []
    last = next((r for r in reversed(operations[:at]) if any(k.startswith("storyboard/") for k in _keys(r))), None)
    return [last["op"]] if last and quiet(last) else []


def put_back(operations: list[dict], op: str) -> list[list[str]]:
    """What to undo, row by row, so that ``op`` counts again and everything else stays as it is. The steps that took it
    away go; what else they had undone is undone on its own first, so Redo can still bring the rest back. The page does the
    same (ui/src/lib/editLog.ts), held to the same cases (tests/data/edit-log-examples.json)."""
    want = _in_force(operations) | {op, *_made_on(operations, op)}
    lift: list[str] = []
    hold: list[str] = []
    while True:
        rows = [k for k in (hold, lift) if k]
        trial = [*operations, *({"op": f"trial {n}", "undo": k} for n, k in enumerate(rows))]
        off, on = out_of_force(trial), _in_force(trial)
        gone = want - on
        above = [r["op"] for r in operations if r["op"] not in off and not gone.isdisjoint(undoes(r))]
        others = [r["op"] for r in operations if r["op"] in on - want]
        if not above and not others:
            return rows
        lift += above
        hold += others


def _again(keys: set[str], touched: set[str]) -> list[str]:
    """The entries of ``keys`` that change something ``touched`` did: the same entry, or a stretch of the recording that
    meets one of its stretches (an edge dragged twice leaves two of them side by side)."""

    def stretches(entries: set[str]) -> dict[str, tuple[str, int, int]]:
        found = (k.partition("/") for k in entries)
        return {f"{s}/{rest}": cut_spans.parse(rest) for s, _, rest in found if s in cut_spans.FIELDS and "#" not in rest}

    before = stretches(touched).values()
    meets = {k for k, (r, a, b) in stretches(keys).items() if any(r == q and a <= y and x <= b for q, x, y in before)}
    return sorted(keys & touched | meets)


def with_it(start: dict, operations: list[dict], op: str) -> dict[str, list[str]]:
    """The later changes that undoing ``op`` would leave without effect or without meaning, and why: each needs
    something only an undone change set, or changed the same thing again. In log order, ``op`` itself left out."""
    before = edit_log.add_up(start, operations)
    off = set(before["undone"])
    chosen, why = {op}, {}
    while True:
        trial = {"schema": edit_log.SCHEMA, "op": "trial", "by": "person", "at": "2026-01-01T00:00:00Z", "undo": sorted(chosen)}
        after = edit_log.add_up(start, [*operations, trial])
        touched: set[str] = set()
        found = {}
        for r in operations:
            if r["op"] in chosen:
                touched |= _changed(r)
            elif r["op"] not in off and "set" in r:
                if gone := [k for k in after["waiting"].get(r["op"], []) if r["op"] not in before["waiting"]]:
                    found[r["op"]] = [f"It needs {edit_log.plain(k)}, which this change made." for k in gone]
                elif again := _again(_changed(r), touched):
                    found[r["op"]] = [f"It changed {edit_log.plain(k)} again." for k in again]
        if not found:
            order = [r["op"] for r in operations]
            return {k: list(dict.fromkeys(why[k])) for k in sorted(why, key=order.index)}
        why |= found
        chosen |= set(found)


# -------------------------------------------------------------------------------------------------------- taking a step
class _Moved(Exception):
    """Somebody else recorded something since the step was worked out."""


def act(
    take: Path,
    action: str,
    *,
    by: str,
    op: str | None = None,
    name: str | None = None,
    agreed: list[str] | tuple[str, ...] = (),
    alone: bool = False,
    check: Callable[[dict, dict], None] | None = None,
    dry: bool = False,
) -> dict:
    """Take one step: ``undo`` (``op``, or the last change), ``redo`` (the step back ``op``, or the last one), ``back``
    (to just after ``op``, a change or a named version; ``start``: before everything), ``name`` (the state now), or
    ``forget`` (the name ``op``).

    ``{"changed", "say", "ops", "ask", "written", "before", "after"}``: ``ask`` lists later changes that have to go with
    it (``op``, ``say``, ``why``) and nothing was changed; ``written`` is False while a run still reads edits.json (it
    follows by itself); ``before`` and ``after`` are the entries. ``dry``: only what would happen. ``alone``: undo this one
    change and leave every later one where it is, without a question; ``say`` tells what became of them.
    ``check(state, history)`` may refuse by raising."""
    if action not in ACTIONS:
        raise _usage(f"There is no step {action!r}.", f"Use one of {', '.join(ACTIONS)}.")
    take = Path(take)
    for _ in range(20):
        # the order of a list counts as well
        _, history = edit_log._update(
            take, read_only=dry, ordered=True
        )  # a hand edit is recorded first: it is a change like any other
        start, operations = history["start"], history["operations"]
        new, answer = _work_out(start, operations, action, by, op, name, set(agreed), alone)
        answer |= {"ops": [r["op"] for r in new], "changed": bool(new) and not dry, "written": True}
        answer["before"] = edit_log.add_up(start, operations)["entries"]
        answer["after"] = edit_log.add_up(start, [*operations, *new])["entries"]
        if dry or not new:
            return answer
        known = len(operations) + len(new)

        def unmoved(state: dict, got: dict, known: int = known) -> None:
            if len(got["operations"]) != known:
                raise _Moved
            if check:
                check(state, got)

        try:
            answer["written"] = edit_log.write(take, new, unmoved)[2]
            return answer
        except _Moved:
            continue
    raise _usage("The edits keep changing.", "Try again in a moment.")


def _stays(start: dict, operations: list[dict], new: dict, op: str) -> list[str]:
    """What became of the later changes that lean on ``op`` once it alone was undone by ``new``."""
    before, state = edit_log.add_up(start, operations), edit_log.add_up(start, [*operations, new])
    by_op = {r["op"]: r for r in operations}
    waits = [r["op"] for r in operations if r["op"] in state["waiting"] and r["op"] not in before["waiting"]]
    named = "; ".join(said(by_op[k]) for k in waits[:3]) + (f" and {len(waits) - 3} more" if len(waits) > 3 else "")
    out = [f"Not in the video until it is back: {named}."] if waits else []
    same = not edit_log.moved(before["entries"], state["entries"])
    if same and not waits:
        again = _again_later(state, operations, op)
        out.append("You see no difference: it was changed again later, and that stays." if again else "You see no difference.")
    return out


def _again_later(state: dict, operations: list[dict], op: str) -> bool:
    """Whether later changes in force decided everything ``op`` did, the order of a list included."""
    at = next(n for n, r in enumerate(operations) if r["op"] == op)
    off = {*state["undone"], *state["waiting"]}
    later = {k for r in operations[at + 1 :] if r["op"] not in off for k, order in r.get("lists", {}).items() if order}
    return _keys(operations[at]) == state["changed"].get(op, {}).keys() and later.issuperset(
        k for k, order in operations[at].get("lists", {}).items() if order
    )


def _what(rows: list[dict]) -> str:
    changes = [r for r in rows if "set" in r and not quiet(r)]
    if not changes:
        return "; ".join(f"the name “{r['name']}”" for r in rows if "name" in r) or "the version of the storyboard"
    return said(changes[0]) if len(changes) == 1 else f"{len(changes)} changes"


def _work_out(
    start: dict, operations: list[dict], action: str, by: str, op: str | None, name: str | None, agreed: set[str], alone: bool
) -> tuple[list[dict], dict]:
    """The rows of one step, none when there is nothing to do or something to agree to first, and the answer."""
    off = out_of_force(operations)
    by_op = {r["op"]: r for r in operations}
    if op is not None and op not in by_op and not (action == "back" and op == START):
        raise _usage("This change is not in the history.", "Reload the page.")
    if action == "name":
        clean = " ".join(str(name or "").split())
        if not 0 < len(clean) <= MOST_NAME:
            raise _usage(f"A name has 1 to {MOST_NAME} characters.", "Give a short name.")
        return [row(by, name=clean)], {"say": f"Named this version “{clean}”.", "ask": []}
    if action == "forget":
        target = by_op.get(op or "")
        if not target or "name" not in target:
            raise _usage("This is not a named version.", "Reload the page.")
        if op in off:
            return [], {"say": "This name is gone already.", "ask": []}
        return [row(by, undo=op)], {"say": f"Took the name “{target['name']}” away. The changes stay.", "ask": []}
    last_undo, last_redo = latest(operations)
    if action == "undo":
        op = op or last_undo
        if op is None:
            return [], {"say": "There is nothing to undo.", "ask": []}
        target = by_op[op]
        if "set" not in target:
            raise _usage("Only a change can be undone.", "Use redo to take a step back again.")
        if op in off:
            return [], {"say": f"Undone already: {said(target)}.", "ask": []}
        also = with_it(start, operations, op)
        if alone:
            new = row(by, undo=op)
            return [new], {"say": " ".join([f"Undone: {said(target)}.", *_stays(start, operations, new, op)]), "ask": []}
        if set(also) - agreed:
            count = "one later change" if len(also) == 1 else f"{len(also)} later changes"
            ask = [{"op": k, "say": said(by_op[k]), "why": " ".join(v)} for k, v in also.items()]
            return [], {"say": f"{said(target)}: {count} {'goes' if len(also) == 1 else 'go'} with it.", "ask": ask}
        both = [r["op"] for r in operations if r["op"] == op or r["op"] in also]
        more = f" and {len(also)} later" if also else ""
        new = row(by, undo=both if also else op)
        stays = [] if also else _stays(start, operations, new, op)
        return [new], {"say": " ".join([f"Undone: {said(target)}{more}.", *stays]), "ask": []}
    if action == "redo":
        op = op or last_redo
        if op is None:
            return [], {"say": "There is nothing to redo.", "ask": []}
        target = by_op[op]
        if not undoes(target):  # asked for by the change itself: it alone comes back
            new = [row(by, undo=k) for k in put_back(operations, op)] if op in off else []
        else:  # a step back is taken back whole
            new = [row(by, undo=op)] if op not in off else []
        if not new:
            return [], {
                "say": "This is in place already." if not undoes(target) else "This step was taken back already.",
                "ask": [],
            }
        after = [*operations, *new]
        state = edit_log.add_up(start, after)
        was, now_ = _in_force(operations), _in_force(after)
        out = [f"{lead}: {_what([r for r in operations if r['op'] in ops])}."
               for lead, ops in (("Back in place", now_ - was), ("Undone", was - now_)) if ops]  # fmt: skip
        held = [why for r in operations if r["op"] in now_ - was for why in edit_log.reasons(state, r["op"])]
        return new, {"say": " ".join([*(out or ["Nothing is different."]), *held]), "ask": []}
    at = 0 if op == START else [r["op"] for r in operations].index(op or operations[-1]["op"]) + 1
    names = _about_names(operations)
    later = [r["op"] for r in operations[at:] if r["op"] not in names and not _order_note(r)]
    target = by_op.get(op or "", {})
    there = f"to “{target['name']}”" if "name" in target else f"to: {said(target)}" if target else "here"
    where = "before the first change" if op == START else there
    there_, here = (edit_log.add_up(start, rows)["entries"] for rows in (operations[:at], operations))
    if not later or not edit_log.moved(here, there_):
        return [], {"say": "Nothing is different: the edit is as it was then.", "ask": []}
    return [row(by, undo=later)], {"say": f"Went back {where}.", "ask": []}


def choose_shorts(take: Path, shorts: list[dict], by: str) -> bool:
    """Make ``shorts`` the chosen Shorts (none: Rushes picks them again), as one change that can be undone. Whether
    edits.json has it already: while a run reads the file it follows by itself."""
    take = Path(take)
    say = f"Chose {'a Short' if len(shorts) == 1 else f'{len(shorts)} Shorts'}" if shorts else "Let Rushes pick the Shorts"
    for _ in range(20):
        state, history = edit_log._update(take)
        now_ = edit_log.document(state["entries"])
        want = {k: v for k, v in now_.items() if k != "shorts"} | ({"shorts": shorts} if shorts else {})
        changes = edit_log.difference(edit_log.file_part(state["entries"]), edit_log._entries(want))
        if not changes:
            return edit_log.settle(take)
        known = len(history["operations"])

        def unmoved(_: dict, got: dict, known: int = known) -> None:
            if len(got["operations"]) != known + 1:
                raise _Moved

        try:
            return edit_log.write(take, [row(by, say=say, **changes)], unmoved)[2]
        except _Moved:
            continue
    raise _usage("The edits keep changing.", "Try again in a moment.")


# ----------------------------------------------------------------------------------------------------------- the list
def view(history: dict, names: dict[str, str] | None = None) -> dict:
    """The history for a page: the changes in log order with who made them, whether each is in force and why not, the
    named versions, and what Undo and Redo act on."""
    start, operations = history["start"], history["operations"]
    state = edit_log.add_up(start, operations)
    off = set(state["undone"])
    say = {r["op"]: said(r) for r in operations if "set" in r}
    changes, versions = [], []
    done = 0
    for r in operations:
        if "name" in r:
            if r["op"] not in off:
                versions.append({"op": r["op"], "name": r["name"], "at": r["at"], "by": r["by"], "after": done})
        elif "set" in r and not quiet(r):
            done += 1
            how = "undone" if r["op"] in off else "waiting" if r["op"] in state["waiting"] else "on"
            why = edit_log.reasons(state, r["op"], names, say) if how != "undone" else []
            sections = sorted({k.partition("/")[0] for k in _keys(r)} | set(r.get("lists", {})))
            changes.append({"op": r["op"], "say": say[r["op"]], "by": r["by"], "at": r["at"], "state": how, "why": why,
                            "sections": sections})  # fmt: skip
    undo, redo = latest(operations)
    return {"changes": changes, "versions": versions, "undo": undo, "redo": redo, "total": len(operations)}


def _until(history: dict, op: str | None) -> list[dict]:
    """The rows up to a named version or a change, with it; None: all of them; ``start``: none."""
    operations = history["operations"]
    if op == START:
        return []
    if op is not None:
        at = next((i for i, r in enumerate(operations) if r["op"] == op), None)
        if at is None:
            raise _usage("This version is not in the history.", "Reload the page.")
        operations = operations[: at + 1]
    return operations


def entries_at(history: dict, op: str | None) -> dict:
    """The entries as they were at a named version or just after a change; None: now; ``start``: before everything."""
    return edit_log.add_up(history["start"], _until(history, op))["entries"]


def _pictures(value: dict, *without: str) -> list[dict]:
    """The pictures of a ``beats/<id>/seen``, one after the other, without these fields."""
    first = value["seen"]
    return [{k: v for k, v in s.items() if k not in ("more", *without)} for s in (first, *first.get("more", []))]


_SEEN_ON_THE_BOARD = re.compile(r"beats/[^/]+/(?:start|end|seen|camera|keep)|order/.+|title")


def _with(entries: dict, key: str, other: dict) -> dict:
    """``entries`` with this one as ``other`` has it, or without it."""
    return {k: v for k, v in entries.items() if k != key} | ({key: other[key]} if key in other else {})


def _same_to_see(key: str, was: dict, now_: dict, shows: Shows | None, states: tuple[dict | None, dict | None]) -> bool:
    """Whether an entry that is not the same makes no difference anybody sees: both show the same, or neither
    would show anything else with the entry of the other one (``states``: what they show). A clip the words placed starts
    where they say now, whatever start is written down."""
    if shows is not None and states[0] is not None and states[1] is not None:
        return (
            states[0] == states[1]
            or shows.state(_with(was, key, now_)) == states[0]
            and shows.state(_with(now_, key, was)) == states[1]
        )
    if not (key.endswith("/seen") and key in was and key in now_):
        return False
    # no storyboard to ask: only a note that is missing in one of the two says nothing
    who = [(a.get("placed"), b.get("placed")) for a, b in zip(_pictures(was[key]), _pictures(now_[key]))]
    known = all(a == b or None in (a, b) for a, b in who)
    return known and _pictures(was[key], "placed") == _pictures(now_[key], "placed")


def _chosen_boards(history: dict, op: str | None) -> set[str]:
    """The ``storyboard/<style>`` entries that somebody changed up to this version, not only the first edit by its note."""
    operations = _until(history, op)
    off = out_of_force(operations)
    said_ = {k for r in operations if "set" in r and r["op"] not in off and not quiet(r) for k in _keys(r)}
    return {k for k in said_ | set(history["start"]) if k.startswith("storyboard/")}


def compare(history: dict, a: str | None, b: str | None, shows: Shows | None = None) -> list[dict]:
    """What is different in ``b`` against ``a``, each in plain words: ``{"entry", "say", "was", "now"}``. What Rushes notes
    with a change, by itself, is no difference, and neither is an edit of the storyboard that shows nothing else (``shows``)."""
    was, now_ = entries_at(history, a), entries_at(history, b)
    chosen = _chosen_boards(history, a) | _chosen_boards(history, b)
    boards = {k: v for e in (now_, was) for k, v in e.items() if k.startswith("storyboard/")}  # which one each was made on
    was_, new = boards | was, boards | now_
    states = (shows.state(was_), shows.state(new)) if shows is not None else (None, None)
    told, unseen = [], []
    for key in [*was, *(k for k in now_ if k not in was)]:
        both = key in was and key in now_
        if edit_log.AUTOMATIC.fullmatch(key) or (both and was[key] == now_[key]):
            continue
        if not both and key.startswith("storyboard/") and key not in chosen:
            continue  # which storyboard the first edit was made on: nobody chose another one
        if key.startswith("offers/") and shows is not None and shows.own_note(key):
            continue
        same = _SEEN_ON_THE_BOARD.fullmatch(key) and _same_to_see(key, was_, new, shows, states)
        (unseen if same else told).append(key)
    if unseen and states[0] != states[1] and not any(_SEEN_ON_THE_BOARD.fullmatch(k) for k in told):
        told += unseen  # each of them alone changes nothing, all of them together do
    out = []
    for key in told:
        what = edit_log.plain(key)
        how = "only in the first" if key not in now_ else "only in the second" if key not in was else "different"
        out.append({"entry": key, "say": f"{what[0].upper()}{what[1:]}: {how}", "was": was.get(key), "now": now_.get(key)})
    for section, keys in edit_log.moved(was, now_).get("lists", {}).items():
        had = [k for k in was if k.partition("/")[0] == section]
        name = edit_log.plain_list(section)
        out.append({"entry": section, "say": f"The order of {name}: different", "was": had, "now": keys})
    return out


# ------------------------------------------------------------------------------------------- what a writer did, as rows
def _about(value: Any, sentences: list[dict]) -> list[int]:
    """The sentences an edit is about: by number, or by the moment of the recording it names."""
    if type(value) is int:
        return [value]
    if not isinstance(value, dict):
        return []
    found = [int(value[k]) for k in ("sid", "id", "from", "to") if type(value.get(k)) is int]
    t = value.get("t")
    if not found and isinstance(t, (int, float)) and sentences:
        n = bisect.bisect_right([float(s["t0"]) for s in sentences], float(t)) - 1
        if n >= 0 and float(t) <= float(sentences[n]["t1"]):
            found = [int(sentences[n]["id"])]
    return found


def needs(entries: dict, changes: list[dict], sentences: list[dict] | None = None) -> list[str]:
    """What the changes of one row lean on: a sentence somebody brought back, a style switch somebody turned on."""
    own = {c["entry"] for c in changes}
    ordered = sorted(sentences or [], key=lambda s: float(s["t0"]))
    out = []
    for c in changes:
        section, _, rest = c["entry"].partition("/")
        if "drop" in c or section in ("cut", "keep"):
            continue
        if section == "profile":
            switch = f"profile/{rest.rpartition('.')[0]}.enabled"
            out += [switch] if entries.get(switch) is True else []
        else:
            out += [key for sid in _about(c["to"], ordered) if (key := f"keep/{sid}") in entries]
    return sorted(set(out) - own)


def steps(
    take: Path,
    before: dict,
    after: dict,
    decided: list[tuple[list[dict], str, str]],
    by: str,
    sentences: list[dict],
    settings: dict[str, str] | None = None,
) -> list[dict]:
    """The rows that turn the document ``before`` into ``after``: one for each decision that changed something, in
    order, then the remaining settings grouped by author. ``decided``: (its changes as ``feedback.apply`` reports them,
    what it is called, who made it). Decisions that changed the same entry are one row."""
    state, history = edit_log._update(take, read_only=True)
    past = edit_log.told(history)
    was = edit_log._entries(before, edit_log.file_part(state["entries"]), past)
    now_ = edit_log._entries(after, was, past)
    left = {c["entry"]: c for c in edit_log._file_changes(was, now_)}
    groups: list[tuple[list[str], list[str], str]] = []  # (entries, names, who)
    owner: dict[str, int] = {}
    for changes, say, who in decided:
        keys = [k for c in changes for k in made_by(c, left)]
        if not keys:
            continue
        home = next((owner[k] for k in keys if k in owner), None)
        if home is None:
            home = len(groups)
            groups.append(([], [], who))
        groups[home][0].extend(k for k in dict.fromkeys(keys) if k not in owner)
        groups[home][1].append(say)
        owner |= {k: owner.get(k, home) for k in keys}
    rest: dict[str, list[str]] = {}
    for key in left:
        if key not in owner:
            rest.setdefault((settings or {}).get(key, by), []).append(key)
    for who, keys in rest.items():
        groups.append((keys, [_words(left[k]) for k in keys[:3]], who))
    rows, entries = [], dict(was)
    for keys, names, who in groups:
        changes = [left[k] for k in keys]
        lean = needs(entries, changes, sentences)
        text = "; ".join(dict.fromkeys(n for n in names if n)) or "Changed the edit"
        text = text if len(text) <= SAY_MOST else text[: SAY_MOST - 1].rstrip() + "…"
        rows.append(row(who, say=text, set=changes) | ({"needs": lean} if lean else {}))
        edit_log._apply(entries, rows[-1])
    order = edit_log.difference(entries, now_).get("lists")
    if order and rows:
        rows[-1]["lists"] = order
    elif order:
        rows.append(row(by, say="Changed the order", set=[], lists=order))
    return rows


def made_by(change: dict, changes: dict[str, dict]) -> list[str]:
    """Which of ``changes`` (entry -> its ``to`` or ``drop``) one change of a decision made: at one place there may be
    several things, so it is the one that holds the value, when there is one."""
    value = change.get("value")
    values = value if isinstance(value, list) else [value]
    out = []
    for place in _entry_keys(change):
        here = [
            k for k, c in changes.items() if (edit_log.based_on(k, c["to"]) if "to" in c else re.sub(r"#\d+$", "", k)) == place
        ]
        out += [k for k in here if "to" in changes[k] and any(edit_log._same(changes[k]["to"], v) for v in values)] or here
    return out


def _entry_keys(change: dict) -> list[str]:
    section, value = str(change["path"]), change.get("value")
    if section.startswith("profile."):
        return [f"profile/{section[8:]}"]
    if section in ("cold_open", "thumbnail") or section.startswith("thumbnail"):
        return [section.partition(".")[0]]
    try:
        return list(edit_log._entries({section: value if isinstance(value, list) else [value]}))
    except (KeyError, TypeError, ValueError):
        return []


def _words(change: dict) -> str:
    section, _, rest = change["entry"].partition("/")
    if section == "profile":
        what = rest.replace(".", " ").replace("_", " ")
        value = change.get("to")
        if "drop" in change:
            return f"Put the taste setting {what} back"
        shown = (
            "on"
            if value is True
            else "off"
            if value is False
            else value
            if isinstance(value, (int, float, str))
            else "a new value"
        )
        return f"Set {what} to {shown}"
    return f"{'Took back' if 'drop' in change else 'Changed'} {edit_log.plain(change['entry'])}"
