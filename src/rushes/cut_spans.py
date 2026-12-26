"""Stretches of the recording a person takes out of the edit or puts into it: ``edits.json`` ``cut_spans`` and
``keep_spans``.

A piece with words is cut and kept by its sentences (``cut``, ``keep``). A piece without any (from the ``highlights``,
``silence`` and ``auto-editor`` engines, or a wait or a loud moment between the words) has only its place in the
recording, so a rejected piece, the part a dragged edge leaves behind, or the wait it brings back is written down as that
stretch: ``main:5000-8000`` (the rush, start and end in whole milliseconds).
The engine chooses as it would without them; the cut then takes the stretches out of its pieces, or puts them in, so
nothing else in the edit moves. Where the edit goes by words, a stretch never adds or removes a word (``beside_words``).
An approved storyboard chooses instead of an engine; these changes come after it and before it in rank
(``storyboard.follow_cut.Board.by_hand``).

Invariants:
- A stretch is in one of the two lists, never in both, so a drag and its drag back leave the file as it was.
  Test: tests/test_pieces_without_words.py::test_a_drag_and_its_drag_back_leave_the_edits_as_they_were
- Only the asked stretch changes: every other piece keeps its place.
  Test: tests/test_pieces_without_words.py::test_the_cut_takes_out_and_puts_in_only_what_was_asked
- A sentence taken out of an edit that does not go by words takes its quiet along, up to the usual room around a cut.
  Test: tests/test_quiet_beside_a_cut.py::test_the_quiet_at_a_sentence_taken_out_is_that_of_every_other_cut

Pure functions.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from typing import TypeVar

FIELDS = ("cut_spans", "keep_spans")
PATTERN = re.compile(r"^([A-Za-z0-9_-]+):(\d+)-(\d+)$")

SHORTEST_S = 0.12  # a shorter piece plays as a stutter (the cut's validator refuses it)

Span = tuple[int, int]  # whole milliseconds of the recording
T = TypeVar("T", int, float)


def name(rush: str, a: int, b: int) -> str:
    return f"{rush}:{a}-{b}"


def parse(text: str) -> tuple[str, int, int]:
    m = PATTERN.match(str(text))
    if not m or int(m[2]) >= int(m[3]):
        raise ValueError(f"{text!r} is not a stretch of the recording (rush:start-end in milliseconds, start before end)")
    return m[1], int(m[2]), int(m[3])


def minus(spans: Iterable[tuple[T, T]], cut: Iterable[tuple[T, T]]) -> list[tuple[T, T]]:
    out = list(spans)
    for a, b in cut:
        out = [q for s0, s1 in out for q in ((s0, min(s1, a)), (max(s0, b), s1)) if q[1] > q[0]]
    return out


def _of(edits: dict, field: str, rush: str) -> list[Span]:
    return [(a, b) for r, a, b in map(parse, edits.get(field) or []) if r == rush]


def edit(edits: dict, field: str, rush: str, a: float, b: float) -> list[dict]:
    """Put the stretch ``a``..``b`` (seconds) of ``rush`` into ``field`` of ``edits``, in place. What the other list
    holds of it only leaves that list: the edit is then as it was before. Returns the changes (``path``, ``op``,
    ``value``)."""
    other = FIELDS[1 - FIELDS.index(field)]
    want = [(round(a * 1000), round(b * 1000))]
    held = _of(edits, other, rush)
    rest = minus(held, want)
    new = minus(minus(want, held), _of(edits, field, rush))
    changes = []
    for path, before, after in (
        (field, _of(edits, field, rush), [*_of(edits, field, rush), *new]),
        (other, held, rest),
    ):
        old, now = ({name(rush, *s) for s in spans} for spans in (before, after))
        if old == now:
            continue
        full = (set(edits.get(path) or []) - old) | now
        if full:
            edits[path] = sorted(full)
        else:
            edits.pop(path, None)
        changes += [{"path": path, "op": op, "value": sorted(v)} for op, v in (("remove", old - now), ("add", now - old)) if v]
    return changes


def seconds(edits: dict, field: str, rush: str = "main") -> list[list[float]]:
    """The stretches of ``field`` in seconds of the recording."""
    return [[a / 1000, b / 1000] for a, b in _of(edits, field, rush)]


def frames(edits: dict, field: str, fps: float, rush: str = "main") -> list[Span]:
    """The stretches of ``field`` in whole frames, in the order of the recording."""
    spans = [(round(a / 1000 * fps), round(b / 1000 * fps)) for a, b in _of(edits, field, rush)]
    return sorted((a, b) for a, b in spans if b > a)


ATTACK_S = 0.3  # a sentence can be heard this much before and after its written times
FOOTAGE_S = 8.0  # quiet for longer than this is no wait between two sentences: somebody shows something, or the place is seen
BREATH_S = 0.1  # taken along on a side whose long quiet stays: the end of the last sound of the sentence


def with_quiet(
    drops: Sequence[tuple[float, float]],
    stays: Sequence[tuple[float, float]],
    sound: Sequence[tuple[float, float]],
    pre: float,
    post: float,
    duration: float,
    footage: Sequence[float] | None = None,
) -> list[tuple[float, float]]:
    """The sentences ``drops`` that leave the edit, each with the quiet around it (#953): what stays is ``post`` seconds
    after the sound before it and ``pre`` seconds before the sound after it, as at a pause an engine closes. Without this
    the wait before it and the one after it would follow each other. ``stays``: the other sentences. ``sound``: where
    something can be heard; sound that is no part of a dropped sentence stays, and so does its room. ``footage``: the
    engine shows what is quiet too (``highlights``, ``none``), so only a wait between two sounds of one recording goes: not
    quiet of more than ``FOOTAGE_S``, nor what reaches to the start or the end or over one of these joins of two recordings."""

    def own(a: float, b: float) -> tuple[float, float]:
        """The sentence as it is heard: never into another sentence, nor along a sound that goes on around it."""
        lo = min([a, *(x for x, y in sound if x < a < y and x >= a - ATTACK_S)])
        hi = max([b, *(y for x, y in sound if x < b < y and y <= b + ATTACK_S)])
        return max([lo, *(min(y, a) for x, y in stays if x < a)]), min([hi, *(max(x, b) for x, y in stays if y > b)])

    gone = [own(a, b) for a, b in drops]
    rest = [*stays]
    for x, y in sound:
        parts = [(x, y)]
        for a, b in gone:
            parts = [q for s0, s1 in parts for q in ((s0, min(s1, a)), (max(s0, b), s1)) if q[1] - q[0] > 1e-6]
        rest += parts
    out = []
    for a, b in gone:
        before = max((min(y, a) for x, y in rest if x < a - 1e-6), default=None)  # written times can overlap a little
        after = min((max(x, b) for x, y in rest if y > b + 1e-6), default=None)
        lo = 0.0 if before is None else min(a, before + post)
        hi = duration if after is None else max(b, after - pre)
        out.append((lo, hi))
    if footage is None:
        return out
    walls = [0.0, *footage, duration]
    waits = []
    for (a, b), (lo, hi) in zip(gone, out):
        lo = max([lo, *(y for _, y in gone if lo < y <= a)])  # up to another sentence that goes, which has its own turn
        hi = min([hi, *(x for x, _ in gone if b <= x < hi)])
        if a - lo > FOOTAGE_S or any(lo - 1e-6 <= t <= a for t in walls):
            lo = max(lo, a - BREATH_S)
        if hi - b > FOOTAGE_S or any(b <= t <= hi + 1e-6 for t in walls):
            hi = min(hi, b + BREATH_S)
        waits.append((lo, hi))
    return waits


def apply(pieces: Sequence[dict], edits: dict, fps: float, duration: float, rush: str = "main") -> list[dict]:
    """``pieces`` (``src0`` / ``src1`` seconds) with the kept stretches in and the cut ones out, on whole frames.
    A stretch that touches a piece makes it longer; one on its own is a piece. A cut stretch wins over a kept one."""

    keep, cut = frames(edits, "keep_spans", fps, rush), frames(edits, "cut_spans", fps, rush)
    if not keep and not cut:
        return list(pieces)
    out: list[dict] = []
    f = lambda t: round(float(t) * fps)  # noqa: E731
    for a, b in keep:
        touching = [p for p in pieces if f(p["src0"]) <= b and a <= f(p["src1"])]
        pieces = [p for p in pieces if p not in touching]
        first = min([a, *(f(p["src0"]) for p in touching)])
        last = max([b, *(f(p["src1"]) for p in touching)])
        sids = sorted({int(s) for p in touching for s in p.get("sids") or []})
        whole = {"src0": round(first / fps, 4), "src1": min(duration, round(last / fps, 4)), "sids": sids}
        pieces = sorted([*pieces, whole], key=lambda p: p["src0"])
    for p in pieces:
        parts = minus([(f(p["src0"]), f(p["src1"]))], cut)
        if parts == [(f(p["src0"]), f(p["src1"]))]:
            out.append(p)
            continue
        out += [{**p, "src0": round(a / fps, 4), "src1": min(duration, round(b / fps, 4))} for a, b in parts]
    return out


def beside_words(
    pieces: Sequence[dict],
    words: Sequence[dict],
    edits: dict,
    fps: float,
    avoid: Iterable[tuple[float, float]],
    why: str,
    silent: Callable[[dict], bool] = lambda p: not p.get("sids"),
) -> tuple[list[dict], list[str], list[tuple[float, float, dict]]]:
    """``pieces`` of an edit by words (in playing order) with the kept stretches in and the cut ones out, a notice for what
    speech or ``avoid`` (seconds that never play) kept from changing, and what was put in: start, end, the piece it plays in
    or after. A stretch is a piece of its own or makes a piece without words (``silent``) longer; a changed one carries
    ``why``."""
    f = lambda t: round(float(t) * fps)  # noqa: E731
    at = lambda p: (f(p["src0"]), f(p["src1"]))  # noqa: E731
    out, notes, added = [dict(p) for p in pieces], [], []
    shut = [(int(a * fps), -int(-b * fps // 1)) for a, b in avoid]
    speech = [(int(w["t0"] * fps), -int(-w["t1"] * fps // 1)) for w in words]
    for want in frames(edits, "keep_spans", fps):
        free = minus([want], [*shut, *map(at, out)])
        room = minus(free, speech)
        if room != free:
            notes.append("a part you put in has speech in it: put that back by its sentence")
        for a, b in room:
            grow = next((i for i, p in enumerate(out) if silent(p) and abs(at(p)[1] - a) <= 1), None)
            lead = next((i for i, p in enumerate(out) if silent(p) and abs(at(p)[0] - b) <= 1), None)
            new: dict = {}
            if grow is not None:
                i, new = grow, {"src1": round(b / fps, 4)}
            elif lead is not None:
                i, new = lead, {"src0": round(a / fps, 4)}
            elif (b - a) / fps < SHORTEST_S - 1e-6:
                continue
            else:
                i = insert(out, {"src0": round(a / fps, 4), "src1": round(b / fps, 4), "sids": []}, fps)
            out[i] |= new | {"reason": why}
            added.append((a / fps, b / fps, out[i] if new else out[i - 1 if i else min(1, len(out) - 1)]))
    left: list[dict] = []
    cut = frames(edits, "cut_spans", fps)
    for p in out:
        parts = minus([at(p)], cut)
        if parts == [at(p)] or not silent(p):
            if parts != [at(p)]:
                notes.append("a part you left out has speech in it: leave that out by its sentence")
            left.append(p)
            continue
        left += [
            p | {"src0": round(a / fps, 4), "src1": round(b / fps, 4), "reason": why}
            for a, b in parts
            if (b - a) / fps >= SHORTEST_S - 1e-6
        ]
    return left, list(dict.fromkeys(notes)), added


def insert(pieces: list[dict], piece: dict, fps: float) -> int:
    """Put ``piece`` after the one that ends last before it in the recording (in place). Returns its index."""
    f = lambda t: round(float(t) * fps)  # noqa: E731
    before = [(f(p["src1"]), i) for i, p in enumerate(pieces) if f(p["src1"]) <= f(piece["src0"])]
    i = max(before)[1] + 1 if before else 0
    pieces.insert(i, piece)
    return i
