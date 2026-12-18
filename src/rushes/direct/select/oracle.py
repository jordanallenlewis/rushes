"""The reference answer: enumerate every keep vector, keep the feasible ones, take the best by ``model.rank``.

It shares nothing with the search but the problem definition in ``model`` (``check``, ``rank``), so a bug in the
search's state or merge rule shows up as a disagreement. Exponential: a test oracle for small sections only.
"""

from __future__ import annotations

import itertools

from .model import Choice, Section, check, distance, kept_ticks, objective, rank
from .search import fallback

MAX_UNITS = 20


def brute_force(section: Section) -> Choice:
    """The provably best selection for a section of at most ``MAX_UNITS`` units."""
    n = len(section.units)
    if n > MAX_UNITS:
        raise ValueError(f"{n} units: brute force is for sections of at most {MAX_UNITS}")
    free = [i for i, u in enumerate(section.units) if u.fixed is None]
    keep = [u.fixed == "keep" for u in section.units]  # fixed units are never enumerated: any other value breaks check
    best, best_rank, seen = None, None, 0
    for bits in itertools.product((False, True), repeat=len(free)):
        seen += 1
        for i, b in zip(free, bits):
            keep[i] = b
        if check(section, keep):
            continue
        r = rank(section, keep)
        if best_rank is None or r > best_rank:
            best, best_rank = tuple(keep), r
    if best is None:
        return fallback(section, seen, "no selection meets the hard constraints")
    return Choice(best, "optimal", objective(section, best), kept_ticks(section, best), distance(section, best), seen)
