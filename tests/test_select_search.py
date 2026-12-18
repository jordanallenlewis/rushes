"""rushes.direct.select search: named cases with hand-checked answers, budgets, and the 15-minute timing budget."""

import random
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.direct.select import (
    Evidence,
    Facts,
    Redundant,
    Requires,
    Section,
    TakeGroup,
    Unit,
    check,
    net_value,
    qualification,
    rank,
    select,
    setup,
    solve,
)


def u(id, t=1, v=0, fixed=None, sentence=None):
    return Unit(id, id if sentence is None else sentence, (), t, v, fixed)


def test_exact_runtime_keeps_the_dominated_take_when_only_it_fits():
    # A1 (4 ticks, 10) dominates A2 (5, 9), but only A2 + B1 makes exactly 10: a Pareto prune loses it
    sec = Section((u("A1", 4, 10), u("A2", 5, 9), u("B1", 5, 10)), (TakeGroup((("A1",), ("A2",))),), 10, 10)
    ch = solve(sec)
    assert ch.keep == (False, True, True) and ch.objective == 19 and ch.distance == 0 and ch.status == "optimal"


def test_equal_duration_prefixes_with_different_history_are_not_merged():
    # X (10) and Y (9) take the same time; the final unit repeats X (penalty 8). Merging on duration keeps X: 12.
    sec = Section(
        (u("X", 3, 10), u("Y", 3, 9), u("sep", 2, 0, "keep"), u("Z", 4, 10, "keep")),
        (TakeGroup((("X",), ("Y",))), Redundant("X", "Z", 8)),
        9,
        9,
    )
    ch = solve(sec)
    assert ch.keep == (False, True, True, True) and ch.objective == 19


def _v(**facts):
    return net_value(Facts(**facts), 3.0, density=0.05)


def test_planted_tangent_and_repeat_are_dropped_and_the_qualification_kept():
    units = (
        u("claim", v=_v(emotion=0.7, story=0.9)),
        u("only-cached", v=_v(story=0.2)),  # the qualification: worth less than its seconds on its own
        u("tangent", v=_v(emotion=0.3, tangent=0.9)),
        u("point", v=_v(emotion=0.8, story=0.7)),
        u("point-again", v=_v(emotion=0.6, story=0.6)),
    )
    assert units[1].value < 0 and units[2].value < 0  # the repeat is worth something alone; together it costs more
    sec = Section(units, (qualification("claim", "only-cached"), Redundant("point", "point-again", 2 * units[4].value)))
    assert solve(sec).keep == (True, True, False, True, False)


def test_a_reveal_without_its_setup_is_dropped_rather_than_orphaned():
    sec = Section((u("setup", v=-50), u("x", v=5), u("reveal", v=40)), (setup("reveal", "setup"),))
    assert solve(sec).keep == (False, True, False)
    sec = Section((u("setup", v=-30), u("x", v=5), u("reveal", v=40)), (setup("reveal", "setup"),))
    assert solve(sec).keep == (True, True, True)


def test_evidence_gap_drops_the_material_in_between():
    sec = Section((u("say", 2, 20), u("aside", 3, 4), u("more", 2, 3), u("show", 1, 20)), (Evidence("say", "show", 2),))
    ch = solve(sec)
    assert ch.keep == (True, False, True, True) and check(sec, ch.keep) == []


def test_an_unreachable_window_returns_the_closest_selection_with_a_diagnostic():
    sec = Section((u("a", 4, 10), u("b", 4, -5)), min_ticks=10, max_ticks=12)
    ch = solve(sec)
    assert ch.keep == (True, True) and ch.distance == 2 and ch.status == "optimal"
    over = Section((u("a", 6, 10, "keep"), u("b", 6, 10, "keep")), max_ticks=10)
    assert solve(over).distance == 2  # must-keeps alone overrun: never a crash


def test_conflicting_hard_constraints_are_infeasible_and_drop_only_the_must_cuts():
    sec = Section((u("a", v=5, fixed="keep"), u("b", v=5, fixed="drop"), u("c", v=-9)), (qualification("a", "b"),))
    ch = solve(sec)
    assert ch.status == "infeasible" and ch.keep == (True, False, True)
    assert "without its qualification" in ch.reason


def test_the_work_budget_returns_a_valid_selection_marked_exhausted():
    units = tuple(u(f"u{i}", 1 + i % 3, (i * 7) % 11 - 3) for i in range(14))
    sec = Section(units, (Redundant("u1", "u5", 4), qualification("u2", "u9")), 10, 14)
    ch = solve(sec, max_labels=4)
    assert ch.status == "exhausted" and "not proven" in ch.reason and check(sec, ch.keep) == []
    assert solve(sec).status == "optimal" and solve(sec).objective >= ch.objective
    with pytest.raises(ValueError):
        solve(sec, max_labels=0)


def test_a_budget_that_strands_every_label_still_returns_a_feasible_selection():
    # with one label per unit the search keeps "a" (the higher value), and "c" can then neither be kept nor dropped;
    # the old fallback returned all-kept, which breaks the take group although (False, True, True) is feasible
    sec = Section((u("a", v=9), u("b", v=1), u("c", v=0, fixed="keep")), (Requires("c", "b"), TakeGroup((("a",), ("b",)))))
    assert solve(sec).keep == (False, True, True)
    ch = solve(sec, max_labels=1)
    assert ch.status == "exhausted" and ch.keep == (False, True, True) and check(sec, ch.keep) == []


@st.composite
def _sections(draw):
    n = draw(st.integers(2, 9))
    units = [
        u(f"u{i}", draw(st.integers(0, 5)), draw(st.integers(-9, 9)), draw(st.sampled_from([None] * 5 + ["keep", "drop"])))
        for i in range(n)
    ]
    ids = [x.id for x in units]
    rels = []
    for _ in range(draw(st.integers(0, 5))):
        a, b = draw(st.lists(st.sampled_from(ids), min_size=2, max_size=2, unique=True))
        rels.append(draw(st.sampled_from([Requires(a, b), Redundant(a, b, 5), Evidence(a, b, draw(st.integers(0, 6)))])))
    if draw(st.booleans()):
        m = draw(st.lists(st.sampled_from(ids), min_size=2, max_size=4, unique=True))
        rels.append(TakeGroup((tuple(m[:1]), tuple(m[1:]))))
    total = sum(x.ticks for x in units)
    lo = draw(st.none() | st.integers(0, total))
    hi = draw(st.none() | st.integers(lo or 0, total + 2))
    return Section(tuple(units), tuple(rels), lo, hi)


@settings(max_examples=500, deadline=None)
@given(_sections(), st.integers(1, 6))
def test_any_budget_returns_a_feasible_selection_whenever_one_exists(sec, max_labels):
    exact = solve(sec)  # the default budget is never reached on these sizes: exact
    assert exact.status in ("optimal", "infeasible")
    got = solve(sec, max_labels=max_labels)
    if exact.status == "infeasible":
        assert got.status == "infeasible"
    else:
        assert got.status != "infeasible" and check(sec, got.keep) == []
        assert rank(sec, got.keep) <= rank(sec, exact.keep)


def test_select_builds_the_drop_set_across_sections():
    a = Section((Unit("a0", 0, (0, 1), 1, 5), Unit("a1", 0, (2,), 1, -5), Unit("b0", 1, (3,), 1, -1)))
    b = Section((Unit("c0", 2, (4,), 1, 3),))
    sel = select([a, b])
    assert sel.drop_sentences == (1,) and sel.drop_words == (2,)
    assert [c.status for c in sel.choices] == ["optimal", "optimal"]


def realistic(seed, n_sections=6, per=50, window=(0.70, 0.80)):
    """A 15-minute talk: 300 clauses of 1.5-4.5 s in 100 ms ticks, six sections, each cut to 70-80 % of its length,
    with qualifications, setups, repeats, evidence and retakes at the density a talk has."""
    rng = random.Random(seed)
    secs, w, s = [], 0, 0
    for k in range(n_sections):
        units = []
        for i in range(per):
            s += bool(i) and rng.random() < 0.5
            nw = rng.randint(4, 12)
            fixed = "keep" if rng.random() < 0.03 else None
            units.append(Unit(f"{k}.{i}", s, tuple(range(w, w + nw)), rng.randint(15, 45), rng.randint(-300, 600), fixed))
            w += nw
        s += 1
        ids = [x.id for x in units]
        rels = []
        for _ in range(5):
            c = rng.randrange(per - 3)
            rels.append(qualification(ids[c], ids[c + rng.randint(1, 3)]))
        for _ in range(3):
            r = rng.randrange(10, per)
            rels.append(setup(ids[r], ids[r - rng.randint(2, 10)]))
        for _ in range(4):
            a = rng.randrange(per - 15)
            rels.append(Redundant(ids[a], ids[a + rng.randint(1, 15)], rng.randint(100, 500)))
        for _ in range(2):
            a = rng.randrange(per - 5)
            rels.append(Evidence(ids[a], ids[a + rng.randint(1, 5)], 30))
        for _ in range(2):
            a = rng.randrange(per - 2)
            rels.append(TakeGroup(((ids[a],), (ids[a + 1], ids[a + 2]))))
        total = sum(x.ticks for x in units)
        secs.append(Section(tuple(units), tuple(rels), round(total * window[0]), round(total * window[1])))
    return secs


@pytest.mark.budget
def test_a_15_minute_take_selects_exactly_within_the_time_budget():
    """Recorded on the maintainer's box (Ryzen AI 9 HX 370, Python 3.15): 0.5-1.6 s per take, 55k-170k labels per
    section, every section optimal and inside its window. The budget leaves room for a slow CI runner."""
    for seed in range(3):
        secs = realistic(seed)
        t0 = time.perf_counter()
        sel = select(secs)
        took = time.perf_counter() - t0
        assert sum(len(x.units) for x in secs) == 300
        assert all(c.status == "optimal" and c.distance == 0 for c in sel.choices)
        assert all(check(x, c.keep) == [] for x, c in zip(secs, sel.choices))
        assert took < 8.0, f"seed {seed}: {took:.2f} s"
