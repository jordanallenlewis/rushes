"""Exact per-section search: label setting over units in source order.

A label is a partial selection of the units so far. Two labels merge only when everything the rest of the section
can see is equal: the **open-relation signature** (kept or dropped, for each earlier unit that still has a relation
to a later one), the kept duration (only when a runtime window exists), and the gap so far of each open evidence
relation. So conditional terms (redundancy, prerequisites, take groups, evidence gaps) never lose the optimum, which
a merge on duration alone does. Of two merged labels the one with the higher objective wins, then the one that kept
earlier units, the same order ``model.rank`` defines, so the result equals exhaustive enumeration.

Work is bounded by ``max_labels`` per unit. Past it the search keeps the best labels by objective (deterministic),
then also explores the relation state alone (no duration), which finds a feasible selection whenever one exists, and
returns the better of the two by rank, reported ``exhausted``, never ``optimal``. The budget bounds the duration
dimension; the relation state is always explored in full, because no smaller search can promise feasibility.
"""

from __future__ import annotations

from collections.abc import Sequence

from .model import (
    Choice,
    Evidence,
    Redundant,
    Requires,
    Section,
    Selection,
    TakeGroup,
    check,
    kept_ticks,
    objective,
    rank,
    selection,
)
from .model import distance as window_distance

MAX_LABELS = 200_000

# what a unit checks against an earlier one when it is decided
_NEEDS_EARLIER, _NEEDED_BY_EARLIER, _EXCLUSIVE, _REDUNDANT, _GAP = range(5)


def solve(section: Section, *, max_labels: int = MAX_LABELS) -> Choice:
    """The best selection for one section by ``model.rank``: nearest the window, then the objective, then earlier kept."""
    if max_labels < 1:
        raise ValueError("max_labels must be >= 1")
    plan = _Plan(section)
    work = 0
    if section.max_ticks is not None:
        # first only selections that fit under the maximum; any that is inside the window beats everything else
        found, n = _run(plan, max_labels, prune_over=section.max_ticks)
        work += n
        if found and found[0] == 0:
            return _choice(section, found, work)
    found, n = _run(plan, max_labels, prune_over=None)
    work += n
    if found is False or (found and found[3]):
        # the budget cut labels, so the search may have lost every feasible completion. The relation state alone
        # (signature and evidence gaps, no duration) decides feasibility; explored in full it finds a feasible
        # selection whenever one exists. The better of the two by rank is the incumbent, never claimed optimal.
        inc, n = _run(plan, None, prune_over=None, track_duration=False)
        work += n
        if inc is not None:
            best = max((f for f in (found, inc) if f), key=lambda f: rank(section, _keep(len(section.units), f[2])))
            return _choice(section, (*best[:3], True), work)
        found = None
    if found is None:
        return fallback(
            section, work, "no selection meets the hard constraints: " + "; ".join(check(section, _all_kept(section)))
        )
    return _choice(section, found, work)


def fallback(section: Section, labels: int, reason: str) -> Choice:
    """What a section with no selection returns: drop nothing but the units that must be cut, and say why."""
    keep = _all_kept(section)
    return Choice(
        keep,
        "infeasible",
        objective(section, keep),
        kept_ticks(section, keep),
        window_distance(section, keep),
        labels,
        reason,
    )


def _all_kept(section: Section) -> tuple[bool, ...]:
    return tuple(u.fixed != "drop" for u in section.units)


def _keep(n: int, mask: int) -> tuple[bool, ...]:
    return tuple(bool(mask >> (n - 1 - i) & 1) for i in range(n))


def _choice(section: Section, found: tuple, work: int) -> Choice:
    _dist, obj, mask, exhausted = found
    keep = _keep(len(section.units), mask)
    return Choice(
        keep,
        "exhausted" if exhausted else "optimal",
        obj,
        kept_ticks(section, keep),
        window_distance(section, keep),
        work,
        "work budget reached: the best selection found, not proven best" if exhausted else "",
    )


class _Plan:
    """The section's relations as checks at the later unit of each pair, plus the signature masks."""

    def __init__(self, section: Section) -> None:
        units = section.units
        n = len(units)
        at = {u.id: i for i, u in enumerate(units)}
        self.n = n
        self.ticks = [u.ticks for u in units]
        self.value = [u.value for u in units]
        self.fixed = [u.fixed for u in units]
        self.lo, self.hi = section.min_ticks, section.max_ticks
        self.later: list[list[tuple[int, int, int]]] = [[] for _ in range(n)]  # (kind, earlier unit, data)
        self.lags: list[tuple[int, int, int]] = []  # (first, last, max_gap)
        self.starts: list[list[int]] = [[] for _ in range(n)]
        last_partner = [-1] * n

        def link(i: int, j: int, kind: int, data: int = 0) -> None:
            e, p = min(i, j), max(i, j)
            self.later[p].append((kind, e, data))
            last_partner[e] = max(last_partner[e], p)

        for r in section.relations:
            if isinstance(r, Requires):
                a, b = at[r.unit], at[r.needs]
                link(a, b, _NEEDS_EARLIER if a > b else _NEEDED_BY_EARLIER)
            elif isinstance(r, Redundant):
                link(at[r.a], at[r.b], _REDUNDANT, r.penalty)
            elif isinstance(r, Evidence):
                lo, hi = sorted((at[r.claim], at[r.evidence]))
                self.starts[lo].append(len(self.lags))
                link(lo, hi, _GAP, len(self.lags))
                self.lags.append((lo, hi, r.max_gap))
            elif isinstance(r, TakeGroup):
                for x, take in enumerate(r.takes):
                    for other in r.takes[x + 1 :]:
                        for a in take:
                            for b in other:
                                link(at[a], at[b], _EXCLUSIVE)
        # after deciding unit p, the signature keeps the bits of units <= p that still relate to a unit > p
        self.open_after = [sum(1 << (n - 1 - e) for e in range(p + 1) if last_partner[e] > p) for p in range(n)]


def _run(
    plan: _Plan, max_labels: int | None, prune_over: int | None, track_duration: bool = True
) -> tuple[tuple | bool | None, int]:
    """Best (distance, objective, mask, exhausted) over complete selections, and the number of labels made."""
    n, lo, hi = plan.n, plan.lo, plan.hi
    windowed = track_duration and (lo is not None or hi is not None)
    # above the minimum (and with no maximum) more duration changes nothing: cap it so those labels merge
    cap = lo if (lo is not None and hi is None) else None
    layer: dict[tuple, tuple[int, int]] = {(0, 0, ()): (0, 0)}  # (signature, duration, gaps) -> (objective, mask)
    made, exhausted = 1, False
    for p in range(n):
        t, v, fixed, bit = plan.ticks[p], plan.value[p], plan.fixed[p], 1 << (n - 1 - p)
        checks, starts, sig_mask = plan.later[p], plan.starts[p], plan.open_after[p]
        nxt: dict[tuple, tuple[int, int]] = {}
        for (_, dur, gaps), (obj, mask) in layer.items():
            for keep in (True, False):
                if fixed is not None and keep != (fixed == "keep"):
                    continue
                o, ok = obj, True
                for kind, e, data in checks:
                    had = mask & (1 << (n - 1 - e))
                    if kind == _NEEDS_EARLIER:
                        ok = not keep or bool(had)
                    elif kind == _NEEDED_BY_EARLIER:
                        ok = keep or not had
                    elif kind == _EXCLUSIVE:
                        ok = not (keep and had)
                    elif kind == _REDUNDANT:
                        if keep and had:
                            o -= data
                    elif keep and had:  # _GAP: data is the evidence relation
                        ok = dict(gaps)[data] <= plan.lags[data][2]
                    if not ok:
                        break
                if not ok:
                    continue
                d = dur
                if keep:
                    o += v
                    if windowed:
                        d = dur + t
                        if prune_over is not None and d > prune_over:
                            continue
                        if cap is not None:
                            d = min(d, cap)
                g = tuple((r, min(gap + t, plan.lags[r][2] + 1) if keep else gap) for r, gap in gaps if plan.lags[r][1] != p)
                if keep and starts:
                    g = tuple(sorted(g + tuple((r, 0) for r in starts)))
                m = mask | bit if keep else mask
                key = (m & sig_mask, d, g)
                best = nxt.get(key)
                if best is None or (o, m) > best:
                    nxt[key] = (o, m)
        made += len(nxt)
        if max_labels is not None and len(nxt) > max_labels:
            exhausted = True
            nxt = dict(sorted(nxt.items(), key=lambda kv: kv[1], reverse=True)[:max_labels])
        layer = nxt
        if not layer:
            return (False if exhausted else None), made  # False: the budget, not the constraints, emptied it
    best = None
    for (_, dur, _), (obj, mask) in layer.items():
        dist = max(0, (lo - dur) if lo is not None else 0, (dur - hi) if hi is not None else 0)
        cand = (-dist, obj, mask)
        if best is None or cand > best:
            best = cand
    assert best is not None
    return (-best[0], best[1], best[2], exhausted), made


def select(sections: Sequence[Section], *, max_labels: int = MAX_LABELS) -> Selection:
    """Solve every section and return the take's drop set."""
    return selection(sections, [solve(s, max_labels=max_labels) for s in sections])
