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

Invariants:
- A missing entry or field gives exactly the value of the key it falls back to. Test: tests/test_transition_joins.py::test_entry_wins_over_the_existing_key
- ``style = "none"`` gives a zero-length join whatever the durations say. Test: tests/test_transition_joins.py::test_entry_wins_over_the_existing_key
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

KINDS = ("broll_in", "broll_out", "layout", "bumper")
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


def reads(*kinds: str) -> list[str]:
    """The profile keys a stage reads for ``kinds``: each entry and its fallback key (for ``@stage(reads=...)``)."""
    return [k for kind in kinds for k in (f"transitions.{kind}", FALLBACK[kind][0])]
