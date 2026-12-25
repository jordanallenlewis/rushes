"""The house default per join kind (rushes#394): one ``[transitions]`` entry per kind of join.

Each entry is ``{ style, duration_s }`` and is optional. ``style`` is ``none`` (a hard cut) or ``dissolve`` (the
render code's existing fade or crossfade at that join); ``duration_s`` is the dissolve's length. A missing entry, or a
missing field, falls back to the key that held the setting before, so no profile changes behaviour:

- ``broll_in`` / ``broll_out``: into and out of a B-roll insert, ``broll.transition_s``.
  The side style overrides transitions.style and also supports dip, whip, zoom and slide. An insert's own
  ``broll.inserts.<name>.transition_s`` still wins (it is more specific than the house default).
- ``layout``: the presenter's full-frame appearances, ``layout.transition_s`` (``layout.transition`` still picks
  crossfade or morph; a ``none`` entry makes either a hard cut).
- ``bumper``: the intro and outro sting edges, ``render.bumper_transition_s``.
- ``cut``: every cut between two kept pieces of the recording. Without an entry the moves stage decides per cut, as
  before (``moves.*``). ``none``: always a straight cut (the framing may still change on it); ``dissolve``: a dissolve
  wherever the picture allows one.
- ``chapter``: the cut a chapter starts on. Without an entry it is a cut like any other: ``cut``.

One join of one video can differ (``edits.json`` ``transitions``, written by ``rushes feedback apply``): ``edited``
finds its entry, which wins over all of the above.

Invariants:
- A missing entry or field gives exactly the value of the key it falls back to. Test: tests/test_transition_joins.py::test_entry_wins_over_the_existing_key
- ``style = "none"`` gives a zero-length join whatever the durations say. Test: tests/test_transition_joins.py::test_entry_wins_over_the_existing_key
- Without a ``cut`` and a ``chapter`` entry the moves are planned as before. Test: tests/test_transition_joins.py::test_no_entry_plans_the_same_moves
- A chapter is a cut only where its first sentence is the first one after that cut. Test: tests/test_transition_joins.py::test_a_chapter_is_a_cut_only_where_it_starts_on_one
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

KINDS = ("broll_in", "broll_out", "layout", "bumper")  # the ones an older key holds the length of
CUTS = ("cut", "chapter")  # the joins inside the recording, which the moves stage draws
CUT_S = 0.25  # a dissolve at a cut without a length of its own
CHAPTER_LEAD_S = 0.36  # how long before its first word a chapter's time counts from (cut.pre_roll of our profiles, at most)
CHAPTER_LATE_S = 0.25  # later than this after the start of a piece, something is said there before the chapter
STYLES = ("none", "dissolve")
BROLL_EFFECTS = ("dip", "whip", "zoom", "slide")
FALLBACK = {
    "broll_in": ("broll.transition_s", 0.2),
    "broll_out": ("broll.transition_s", 0.2),
    "layout": ("layout.transition_s", 0.25),
    "bumper": ("render.bumper_transition_s", 0.3),
}


def join_s(p: Callable[..., Any], kind: str) -> float:
    """The length (seconds, 0 = a hard cut) of a ``kind`` join: ``transitions.<kind>``, else its fallback key.
    ``p``: a profile lookup ``(key, default) -> value`` (``ctx.p`` or ``Profile.get``)."""
    entry = p(f"transitions.{kind}") or {}
    if entry.get("style") == "none":
        return 0.0
    if entry.get("duration_s") is not None:
        return max(0.0, float(entry["duration_s"]))
    key, default = FALLBACK[kind]
    return max(0.0, float(p(key, default) or 0.0))


def cut_join(p: Callable[..., Any], kind: str) -> tuple[str, float] | None:
    """What the profile says about a ``cut`` or a ``chapter`` join: ``(style, seconds)``, or None to decide per cut."""
    entry = p(f"transitions.{kind}") or {}
    if kind == "chapter":
        cut = p("transitions.cut") or {}
        if not entry.get("style"):
            entry = cut
        elif entry.get("duration_s") is None and cut.get("style") == entry["style"]:
            entry = {**entry, "duration_s": cut.get("duration_s")}
    style = entry.get("style")
    if style not in STYLES:
        return None
    given = entry.get("duration_s")
    secs = CUT_S if given is None else float(given)
    return ("none", 0.0) if style == "none" or secs <= 0 else (style, secs)


def apart(pieces: list[dict], k: int) -> bool:
    """Whether something else plays between piece ``k`` and the one before it (the intro, placed after the hook): there
    is no cut between the two, so nothing to blend."""
    return int(pieces[k - 1]["f1"]) != int(pieces[k]["f0"])


def chapter_cuts(pieces: list[dict], chapters: list[dict]) -> set[int]:
    """The pieces whose first cut a chapter starts on. A chapter's ``t`` is a little before its first word (``cut.pre_roll``)
    and the piece starts there too, or not quite: its sentence says whether anything is said in that piece before it. A
    sentence can be in several pieces (two parts of a storyboard share one): the time says which. Without one of these
    pieces' sentences only the time says it."""
    out = set()
    body = [k for k, p in enumerate(pieces) if not p.get("cold_open")]  # the copy at the head is no chapter
    for c in chapters:
        t, sid = float(c["t"]), c.get("id")
        on = next((k for k in body if abs(float(pieces[k]["out0"]) - t) < 0.011), None)  # t has two decimals
        mine = [k for k in body if sid is not None and sid in (pieces[k].get("sids") or ())]
        if on is None and mine:
            late = {k: t - float(pieces[k]["out0"]) for k in mine if pieces[k]["sids"][0] == sid}
            can = [k for k in late if late[k] <= CHAPTER_LATE_S and (len(mine) == 1 or -late[k] <= CHAPTER_LEAD_S)]
            on = min(can, key=lambda k: abs(late[k]), default=None)
        elif on is None:
            on = next((k for k in body if 0 <= float(pieces[k]["out0"]) - t <= CHAPTER_LEAD_S), None)
        if on:
            out.add(on)
    return out


def edited(items: list[dict] | None, join: str, t: float, **match: Any) -> dict | None:
    """The entry one join got in review: of kind ``join``, at take time ``t`` (s), with these other fields."""
    for x in items or []:
        if x["join"] == join and abs(float(x["t"]) - float(t)) < 0.0015 and all(x.get(k) == v for k, v in match.items()):
            return x
    return None


def edited_cut(items: list[dict] | None, piece: dict) -> dict | None:
    """The entry the cut into ``piece`` got in review. A cold open copies pieces: the copy's cut is one of its own."""
    copy = bool(piece.get("cold_open"))
    mine = [x for x in items or [] if bool(x.get("cold_open")) == copy]
    return edited(mine, "cut", float(piece["src0"]), rush=str(piece.get("rush", "main")))


def edited_s(entry: dict, seconds: float) -> float:
    """How long the join of a review entry lasts; ``seconds``: what it would last without one."""
    if entry["style"] == "none":
        return 0.0
    given = entry.get("duration_s")
    return max(0.0, float(given)) if given is not None else seconds or CUT_S


def reads(*kinds: str) -> list[str]:
    """The profile keys a stage reads for ``kinds``: each entry and its fallback key (for ``@stage(reads=...)``)."""
    return [k for kind in kinds for k in (f"transitions.{kind}", *([FALLBACK[kind][0]] if kind in FALLBACK else []))]
