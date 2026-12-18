"""rushes.direct.select: the exact search equals brute force, and every relation holds on what it returns."""

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.direct.select import (
    Evidence,
    Redundant,
    Requires,
    Section,
    TakeGroup,
    Unit,
    check,
    rank,
    solve,
)
from rushes.direct.select.oracle import MAX_UNITS, brute_force

from .test_select_search import realistic


@st.composite
def sections(draw, max_units=10):
    n = draw(st.integers(1, max_units))
    units, s = [], 0
    for i in range(n):
        s += bool(i) and draw(st.booleans())
        fixed = draw(st.sampled_from([None] * 6 + ["keep", "drop"]))
        units.append(Unit(f"u{i}", s, (i,), draw(st.integers(0, 6)), draw(st.integers(-8, 8)), fixed))  # small: ties are common
    ids = [u.id for u in units]
    rels = []
    if n >= 2:
        for _ in range(draw(st.integers(0, 6))):
            a, b = draw(st.lists(st.sampled_from(ids), min_size=2, max_size=2, unique=True))
            kind = draw(st.sampled_from(["requires", "redundant", "evidence"]))
            if kind == "requires":
                rels.append(Requires(a, b, draw(st.sampled_from(["qualification", "setup", "antecedent"]))))
            elif kind == "redundant":
                rels.append(Redundant(a, b, draw(st.integers(1, 40))))
            else:
                rels.append(Evidence(a, b, draw(st.integers(0, 8))))
    if n >= 2 and draw(st.booleans()):
        members = draw(st.lists(st.sampled_from(ids), min_size=2, max_size=min(5, n), unique=True))
        cut = draw(st.integers(1, len(members) - 1))
        rels.append(TakeGroup((tuple(members[:cut]), tuple(members[cut:]))))
    total = sum(u.ticks for u in units)
    lo = draw(st.none() | st.integers(0, total + 3))
    hi = draw(st.none() | st.integers(lo or 0, total + 3))
    return Section(tuple(units), tuple(rels), lo, hi)


@settings(max_examples=1000, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(sections())
def test_the_search_equals_brute_force(sec):
    got, want = solve(sec), brute_force(sec)
    assert (got.keep, got.status, got.objective, got.distance) == (want.keep, want.status, want.objective, want.distance)


@settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(sections(), st.integers(1, 8))
def test_every_returned_selection_keeps_every_relation(sec, max_labels):
    """INV-48 on everything the search returns, also when the work budget cuts it short: then it is still feasible
    whenever the reference is, no better than it, and never claims to be optimal unless it is."""
    ref = brute_force(sec)
    got = solve(sec, max_labels=max_labels)
    assert (got.status == "infeasible") == (ref.status == "infeasible")
    if got.status == "infeasible":
        return
    assert check(sec, got.keep) == []
    assert rank(sec, got.keep) <= rank(sec, ref.keep)
    if got.status == "optimal":
        assert got.keep == ref.keep


def _named_20():
    """20 units with both counterexamples inside: the dominated take that alone fits, and the equal-duration prefixes
    whose history differs, plus a qualification, a setup and an evidence gap around them."""
    v = [10, 9, 10, 10, 9, 0, 10, 4, -6, 12, 3, -2, 8, 5, -4, 7, 6, 1, -3, 9]
    t = [4, 5, 5, 3, 3, 2, 4, 2, 1, 3, 2, 2, 3, 2, 1, 3, 2, 2, 1, 3]
    fixed = {5: "keep", 6: "keep", 10: "drop", 17: "keep"}  # the separator and Z stay, as in the counterexample
    units = tuple(Unit(f"u{i}", i, (i,), t[i], v[i], fixed.get(i)) for i in range(20))
    rels = (
        TakeGroup((("u0",), ("u1",))),  # A1 / A2, then B1
        TakeGroup((("u3",), ("u4",))),  # X / Y, separator u5, then Z repeats X
        Redundant("u3", "u6", 8),
        Requires("u9", "u8", "qualification"),
        Requires("u15", "u11", "setup"),
        Evidence("u12", "u16", 5),
        Redundant("u13", "u19", 6),
    )
    return Section(units, rels, 30, 34)


def test_brute_force_and_search_agree_on_a_20_unit_fixture():
    sec = _named_20()
    got, want = solve(sec), brute_force(sec)
    assert got.keep == want.keep and got.objective == want.objective and got.status == "optimal"
    assert want.labels == 2**16 and check(sec, got.keep) == []
    with pytest.raises(ValueError):
        brute_force(Section(tuple(Unit(f"u{i}", i, (), 1, 0) for i in range(MAX_UNITS + 1))))


@pytest.mark.parametrize("seed", range(3))
def test_the_search_equals_cp_sat_on_full_size_sections(seed):
    """Sections of 50 units are far past enumeration: OR-Tools CP-SAT proves the reference (dev only; skips without)."""
    pytest.importorskip("ortools")
    from .select_cpsat import best

    for sec in realistic(seed):
        got = solve(sec)
        assert (got.distance, got.objective) == best(sec)
