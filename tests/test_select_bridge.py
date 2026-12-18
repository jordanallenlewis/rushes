"""The opt-in earned-value selector in the cut: INV-49 (monotone drop against a frozen baseline) and the flag."""

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import edges
from rushes.direct.select.signals import bridge, facts, sections
from rushes.stages import cut as cut_mod

from .test_edges import _cut_ctx, words_of

IDS = list(range(8))


@settings(max_examples=400, deadline=None)
@given(
    flags=st.frozensets(st.sampled_from(IDS)),
    keep=st.frozensets(st.sampled_from(IDS)),
    prohibit=st.frozensets(st.sampled_from(IDS)),
    choice=st.frozensets(st.sampled_from(IDS)),
    edge=st.functions(like=lambda cut: None, returns=st.frozensets(st.sampled_from(IDS)), pure=True),
)
def test_inv49_the_selector_only_removes_and_never_beats_keeps_or_privacy(flags, keep, prohibit, choice, edge):
    """The cut's order: flags and selector drops, an edge pass that is any function of the cut so far (not monotone,
    like incomplete_ending), then user keeps, then privacy drops last."""

    def decide(selected):
        cut = set(flags) | selected
        cut |= edge(frozenset(cut))
        return (cut - keep) | prohibit

    ids = set(IDS)
    baseline, drops, kept = bridge(ids, decide, lambda b: set(choice))
    assert baseline == ids - decide(set())
    assert kept <= baseline and drops <= baseline  # nothing outside today's cut can enter
    assert not kept & prohibit  # a privacy drop never comes back
    assert (keep - prohibit) & baseline <= kept  # a user keep beats the selector
    assert not (drops - keep) & kept  # every selector drop a keep does not protect is gone


def test_inv49_incomplete_ending_counterexample():
    # the ending rule trims the unfinished last sentence only when a complete one ended within 3 s before it; with the
    # selector dropping that complete sentence, the rule keeps the unfinished one: the bridge must not let it back in
    spec = [("It", 1.0, 1.2), ("is", 1.3, 1.5), ("done.", 1.6, 2.0), ("We", 5.0, 5.2), ("tried", 5.3, 5.6),
            ("twice.", 5.7, 6.0), ("and", 7.0, 7.2), ("then", 7.3, 7.5), ("the", 7.6, 8.0)]  # fmt: skip
    words = words_of(spec)
    sents = [
        {"id": i, "w0": a, "w1": b, "t0": words[a]["t0"], "t1": words[b]["t1"]}
        for i, (a, b) in enumerate([(0, 2), (3, 5), (6, 8)])
    ]

    def decide(selected):
        cut = set(selected)
        return cut | set(edges.incomplete_ending(sents, words, within=3.0, cut=cut, end_t=8.0))

    assert decide(set()) == {2} and decide({1}) == {1}  # the edge pass alone would bring sentence 2 back
    baseline, drops, kept = bridge({0, 1, 2}, decide, lambda b: {1})
    assert baseline == {0, 1} and kept == {0}


def test_sections_fix_the_ends_and_link_antecedents_qualifiers_and_repeats():
    sents = [
        {"id": 0, "t0": 0, "t1": 2, "w0": 0, "w1": 3, "text": "Here is the plan today."},
        {"id": 1, "t0": 2, "t1": 5, "w0": 4, "w1": 9, "text": "Caching doubled throughput across every benchmark run."},
        {"id": 2, "t0": 5, "t1": 7, "w0": 10, "w1": 13, "text": "But only on cached inputs."},
        {"id": 3, "t0": 7, "t1": 9, "w0": 14, "w1": 17, "text": "This matters for real workloads."},
        {"id": 4, "t0": 9, "t1": 12, "w0": 18, "w1": 23, "text": "Caching doubled throughput across every benchmark run!"},
        {"id": 5, "t0": 12, "t1": 13, "w0": 24, "w1": 26, "text": "That is all."},
    ]
    sal = [{"id": 1, "score": 0.4, "reason": "number"}]
    (sec,) = sections(sents, {0, 1, 2, 3, 4, 5}, salience=sal, keep={3}, chapter_starts=set(), density=0.015)
    fixed = {u.id: u.fixed for u in sec.units}
    assert fixed == {"s0": "keep", "s1": None, "s2": None, "s3": "keep", "s4": None, "s5": "keep"}
    kinds = {(type(r).__name__, getattr(r, "why", "")) for r in sec.relations}
    assert ("Requires", "qualification") in kinds and ("Requires", "antecedent") in kinds and ("Redundant", "") in kinds
    two = sections(sents, {0, 1, 2, 3}, salience=sal, keep=set(), chapter_starts={2}, density=0.015)
    assert [len(s.units) for s in two] == [2, 2]
    assert facts("Okay.", None).story < facts("Caching doubled throughput.", None).story


TAKE = [
    ("Here", 1.0, 1.3), ("is", 1.4, 1.5), ("the", 1.6, 1.7), ("plan.", 1.8, 2.3),
    ("We", 3.0, 3.2), ("tried", 3.3, 3.6), ("something", 3.7, 4.1), ("many", 4.2, 4.5), ("times", 4.6, 5.0),
    ("before", 5.1, 5.5), ("anything", 5.6, 6.0), ("worked", 6.1, 6.5), ("out", 6.6, 6.8), ("somehow.", 6.9, 7.6),
    ("Speed", 8.5, 8.7), ("was", 8.8, 9.0), ("twice", 9.1, 9.4), ("as", 9.5, 9.6), ("fast.", 9.7, 10.2),
    ("Thanks", 11.0, 11.4), ("for", 11.5, 11.6), ("watching.", 11.7, 12.3),
]  # fmt: skip
VOICE = [(1.0, 2.3), (3.0, 7.6), (8.5, 10.2), (11.0, 12.3)]


def _ctx(tmp_path, selector, edits=None):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 14.0, edits=edits)
    ctx.profile.values["cut.selector"] = selector
    ctx.profile.values["cut.selector_density"] = 0.05
    return ctx


def test_flag_off_keeps_todays_cut_and_writes_no_selection(tmp_path):
    edl = cut_mod.build_edl(_ctx(tmp_path, "off"))
    assert edl["kept_sentences"] == [0, 1, 2, 3] and not (tmp_path / "run" / "work" / "selection.json").exists()


def test_flag_on_cuts_tighter_and_still_validates(tmp_path):
    off = cut_mod.build_edl(_ctx(tmp_path / "a", "off"))
    on = cut_mod.build_edl(_ctx(tmp_path / "b", "earned-value"))
    assert on["kept_sentences"] == [0, 2, 3] and not on["reject"]
    assert on["runtime"] < off["runtime"] - 3.0
    sel = json.loads((tmp_path / "b" / "run" / "work" / "selection.json").read_text())
    assert sel["drop_sentences"] == [1] and sel["inputs"]["selector"] == "1"


def test_a_user_keep_beats_the_selector_and_a_user_cut_stays(tmp_path):
    edl = cut_mod.build_edl(_ctx(tmp_path, "earned-value", edits={"keep": [1], "cut": [2]}))
    assert edl["kept_sentences"] == [0, 1, 3]


def test_a_selection_the_validator_rejects_restores_the_baseline(tmp_path, monkeypatch):
    real = cut_mod.validate

    def picky(pieces, words, kept, *a, **k):
        rej, warn = real(pieces, words, kept, *a, **k)
        return (rej + ["sentence 1 is only partly kept (test)"] if 1 not in kept else rej), warn

    monkeypatch.setattr(cut_mod, "validate", picky)
    monkeypatch.setattr(cut_mod.edgelib, "absolutely_silent", lambda *a: set())
    edl = cut_mod.build_edl(_ctx(tmp_path, "earned-value"))
    assert edl["kept_sentences"] == [0, 1, 2, 3]
    assert any("baseline kept" in w for w in edl["warnings"])
    assert not (tmp_path / "run" / "work" / "selection.json").exists()


@pytest.mark.parametrize("profile", ["screen-tutorial"])
def test_screen_tutorial_ignores_the_flag(tmp_path, profile):
    from rushes.profiles import load

    ctx = _ctx(tmp_path, "earned-value")
    tut = load(profile, hardware="cpu")
    tut.values.update({"cut.selector": "earned-value", "cut.selector_density": 0.05})
    ctx.profile = tut
    assert cut_mod.build_edl(ctx)["kept_sentences"] == [0, 1, 2, 3]
