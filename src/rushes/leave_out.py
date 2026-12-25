"""Leave a stretch of the recording out of the video: ``rushes edits leave-out <take> 0:05-0:12``.

A part that something is wrong with (light that could not be matched, say) is known by its time. Speech is edited by
sentences and the rest by its place, so the stretch becomes both: every sentence that lies mostly in it goes into ``cut``
and the stretch itself into ``cut_spans``, which never touches a word. It is one change in the history, so one undo takes
it back.

Invariants:
- A sentence that lies mostly outside the stretch stays. Test: tests/test_leave_out.py::test_only_what_lies_in_the_stretch_goes
- One undo brings back exactly what was there. Test: tests/test_leave_out.py::test_one_undo_takes_it_back
"""

from __future__ import annotations

import re
from pathlib import Path

from . import cut_spans, edit_history, edit_log
from .contract import RushesError
from .exposure_match import clock

OVER_S = 0.3  # s of a stretch that may still play under a sentence that stays, before it is worth saying
SHORTEST_S = 0.008  # less than a frame at any rate: nothing would leave the video
# What text programs and phones make of a "-": a hyphen that does not break, the dashes and the minus sign.
_DASHES = re.compile("[\u2010-\u2015\u2212\ufe58\ufe63\uff0d]")
_TIME = re.compile(r"(?:(?:(\d{1,3}):)?(\d{1,5}):)?(\d{1,7}(?:\.\d{1,9})?)")  # no recording runs for years


def _seconds(text: str) -> float | None:
    m = _TIME.fullmatch(text.strip())
    return int(m[1] or 0) * 3600 + int(m[2] or 0) * 60 + float(m[3]) if m else None


def stretch(text: str) -> tuple[float, float]:
    """``0:05-0:12.5`` (or plain seconds, or with hours, or with a long dash) as two times of the recording."""
    first, dash, last = _DASHES.sub("-", text).partition("-")
    a, b = _seconds(first), _seconds(last) if dash else None
    if a is None or b is None or b - a < SHORTEST_S:
        raise RushesError(
            "usage",
            f"{text!r} is not a stretch of the recording",
            fix="give the start and the end, such as 0:05-0:12: rushes edits leave-out <take> 0:05-0:12",
        )
    return a, b


def apply(edits: dict, sentences: list[dict], a: float, b: float) -> list[int]:
    """Put the stretch ``a``..``b`` of the main recording out of ``edits``, in place. Returns the sentences that go."""
    gone = {int(s["id"]) for s in sentences if min(b, s["t1"]) - max(a, s["t0"]) > (s["t1"] - s["t0"]) / 2}
    for field, ids in (("cut", set(edits.get("cut") or []) | gone), ("keep", set(edits.get("keep") or []) - gone)):
        if ids:
            edits[field] = sorted(ids)
        else:
            edits.pop(field, None)
    for _ in range(2):  # what was put in by hand only leaves that list the first time; here it goes out
        cut_spans.edit(edits, "cut_spans", "main", a, b)
    return sorted(gone)


def leave_out(take: Path, sentences: list[dict], text: str, by: str, *, length: float | None = None, dry: bool = False) -> dict:
    """Record it as one change: ``{say, changed, sentences, before, after}``. ``dry``: only what would happen.
    ``length``: of the recording in seconds, where it is known."""
    a, b = stretch(text)
    if length is not None and a >= length:
        raise RushesError("usage", f"the recording ends at {clock(length)}", fix="give a stretch before that")
    b = max(a + SHORTEST_S, min(b, length)) if length is not None else b
    state, history = edit_log._update(take, read_only=dry)  # a hand edit is recorded first: it is a change like any other
    before = edit_log.file_part(state["entries"])
    doc = edit_log.document(before, edit_log.emptied(history["operations"], state))
    gone = apply(doc, sentences, a, b)
    changes = edit_log.difference(before, edit_log._entries(doc))
    after = state["entries"]
    if changes:
        row = edit_history.row(by, say=f"Left out {text.strip()} of the recording", **changes)
        after = edit_log.add_up(history["start"], [*history["operations"], row])["entries"]
        if not dry:
            edit_log.write(take, [row])
    say = f"Left out {text.strip()} of the recording" if changes else f"{text.strip()} of the recording is out already"
    # A sentence is never cut in half, so one that runs over an end of the stretch and stays still plays a piece of it.
    if over := [s for s in sentences if int(s["id"]) not in gone and min(b, s["t1"]) - max(a, s["t0"]) > OVER_S]:
        where = " and ".join(f"{clock(s['t0'])}-{clock(s['t1'])}" for s in over)
        say += f". The sentence at {where} lies mostly outside it and stays; take it out in Review if it should go too"
    return {"say": say, "changed": bool(changes) and not dry, "sentences": gone, "before": state["entries"], "after": after}
