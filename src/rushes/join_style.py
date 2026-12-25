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
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

KINDS = ("broll_in", "broll_out", "layout", "bumper")  # the ones an older key holds the length of
CUTS = ("cut", "chapter")  # the joins inside the recording, which the moves stage draws
CUT_S = 0.25  # a dissolve at a cut without a length of its own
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


def edited(items: list[dict] | None, join: str, t: float, **match: Any) -> dict | None:
    """The entry one join got in review: of kind ``join``, at take time ``t`` (s), with these other fields."""
    for x in items or []:
        if x["join"] == join and abs(float(x["t"]) - float(t)) < 0.0015 and all(x.get(k) == v for k, v in match.items()):
            return x
    return None


def edited_s(entry: dict, seconds: float) -> float:
    """How long the join of a review entry lasts; ``seconds``: what it would last without one."""
    if entry["style"] == "none":
        return 0.0
    given = entry.get("duration_s")
    return max(0.0, float(given)) if given is not None else seconds or CUT_S


def reads(*kinds: str) -> list[str]:
    """The profile keys a stage reads for ``kinds``: each entry and its fallback key (for ``@stage(reads=...)``)."""
    return [k for kind in kinds for k in (f"transitions.{kind}", *([FALLBACK[kind][0]] if kind in FALLBACK else []))]
