"""Stretches of the recording a person takes out of the edit or puts into it: ``edits.json`` ``cut_spans`` and
``keep_spans``.

A piece with words is cut and kept by its sentences (``cut``, ``keep``). A piece without any (the ``highlights``,
``silence`` and ``auto-editor`` engines) has only its place in the recording, so a rejected piece, or the part a dragged
edge leaves behind, is written down as that stretch: ``main:5000-8000`` (the rush, start and end in whole milliseconds).
The engine chooses as it would without them; the cut then takes the stretches out of its pieces, or puts them in, so
nothing else in the edit moves. An approved storyboard chooses instead of an engine; these changes come after it and
before it in rank (``storyboard.follow_cut.Board.by_hand``).

Invariants:
- A stretch is in one of the two lists, never in both, so a drag and its drag back leave the file as it was.
  Test: tests/test_pieces_without_words.py::test_a_drag_and_its_drag_back_leave_the_edits_as_they_were
- Only the asked stretch changes: every other piece keeps its place.
  Test: tests/test_pieces_without_words.py::test_the_cut_takes_out_and_puts_in_only_what_was_asked

Pure functions.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

FIELDS = ("cut_spans", "keep_spans")
PATTERN = re.compile(r"^([A-Za-z0-9_-]+):(\d+)-(\d+)$")

Span = tuple[int, int]  # whole milliseconds of the recording


def name(rush: str, a: int, b: int) -> str:
    return f"{rush}:{a}-{b}"


def parse(text: str) -> tuple[str, int, int]:
    m = PATTERN.match(str(text))
    if not m or int(m[2]) >= int(m[3]):
        raise ValueError(f"{text!r} is not a stretch of the recording (rush:start-end in milliseconds, start before end)")
    return m[1], int(m[2]), int(m[3])


def minus(spans: Iterable[Span], cut: Iterable[Span]) -> list[Span]:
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
