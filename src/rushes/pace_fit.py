"""The pace a taste aims for (``style.targets`` ``cuts_per_min``): the pause limit that comes nearest to it.

A pause longer than the limit is a cut, so a lower limit cuts more often. ``nearest`` tries at most ``TRIES`` limits
between ``LEAST_S`` and the longest pause the taste lets through its final check (``qa.max_pause``) and keeps the best.
Code measures and decides; no model is asked.

Invariants:
- A locked ``cut.max_pause``, and one set for this video or this run, stays. Test: tests/test_pace_fit.py::test_what_a_person_set_stays
- A limit that already gives the wanted pace stays, and so does an edit without a target. Test: tests/test_pace_fit.py::test_a_limit_that_fits_stays
- A target that cannot be reached is said. Test: tests/test_pace_fit.py::test_a_target_out_of_reach_is_said
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .style_match import DEFAULT_TOLERANCE

TRIES = 6
LEAST_S = 0.25  # speech sounds rushed with shorter pauses
METRIC, KEY = "cuts_per_min", "cut.max_pause"
BY_HAND = ("--set", "edits.json")  # where a value for this run or this video comes from


def target(prof: Any) -> tuple[float, float] | None:
    """Cuts a minute the edit aims for and how far off is still right, or None when there is nothing to fit."""
    row = (prof.get("style.targets") or {}).get(METRIC) or {}
    if not row.get("value") or prof.get("cut.engine", "words") != "words":
        return None
    from .profiles import _locked  # noqa: PLC0415

    if _locked([KEY], prof.get("locks") or []) or getattr(prof, "source", {}).get(KEY) in BY_HAND:
        return None
    value, tolerance = float(row["value"]), row.get("tolerance")
    return value, float(tolerance) if tolerance is not None else value * DEFAULT_TOLERANCE


def limits(prof: Any) -> list[float]:
    """The pause limits that are tried: the taste's own first, then even steps over what it allows."""
    own = float(prof.get(KEY, 0.9))
    low, high = min(LEAST_S, own), max(own, float(prof.get("qa.max_pause", own)))
    steps = [round(low + k * (high - low) / (TRIES - 2), 3) for k in range(TRIES - 1)]
    return list(dict.fromkeys([own, *steps]))


def nearest(prof: Any, measure: Callable[[float], float]) -> float | None:
    """The pause limit whose edit is nearest to the wanted pace, or None without one. ``measure``: cuts a minute with a
    limit. The taste's own limit wins where it is close enough, and the nearest to it where two are as good."""
    if (want := target(prof)) is None:
        return None
    own, *others = limits(prof)
    if abs((as_it_is := measure(own)) - want[0]) <= want[1]:
        return own
    tried = {own: as_it_is} | {x: measure(x) for x in others}
    return min(tried, key=lambda x: (round(abs(tried[x] - want[0]), 3), abs(x - own)))


def per_minute(cuts: int, seconds: float) -> float:
    return 60.0 * cuts / seconds if seconds > 0 else 0.0


def out_of_reach(prof: Any, got: float) -> str:
    """What to say when the finished cut is not at the wanted pace; "" when it is."""
    want = target(prof)
    if want is None or abs(got - want[0]) <= want[1]:
        return ""
    return (
        f"Your taste aims for {want[0]:.0f} cuts a minute. With other pauses this recording comes to {got:.0f}, "
        "so the video does not reach that pace."
    )
