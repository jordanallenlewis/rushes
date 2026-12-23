"""The cut keeps ``cut.max_pause`` by the validator's own measure (issue #901)."""

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes.pipeline import StageFailed
from rushes.stages import cut
from rushes.stages.cut import build_edl, build_pieces, merge_small, snap, validate

from .test_edges import _cut_ctx, words_of


def _E(limit=0.7, pre=0.35, post=0.4, **extra):
    return {"max_pause": limit, "pre_roll": pre, "post_roll": post, "min_piece": 0.6, "max_cuts_per_min": 99, **extra}


def _take(pause, split=False):
    words = words_of([("We", 1.0, 1.4), ("to", 1.5, 2.0), ("build", 2.0 + pause, 2.5 + pause), ("it.", 2.6 + pause, 3.2 + pause)])
    spans = [(0, 1), (2, 3)] if split else [(0, 3)]
    return words, [dict(id=k, w0=a, w1=b) for k, (a, b) in enumerate(spans)]


def _cut(pause, E, fps=60.0, split=False):
    words, sents = _take(pause, split)
    kept = {s["id"] for s in sents}
    pieces = merge_small(build_pieces(words, kept, sents, E), E, [])
    snap(pieces, fps, 9.0)
    return pieces, validate(pieces, words, kept, sents, {**E, "frame": 1 / fps})


def _left(pieces, pause):
    """How much of the pause (2.0 to 2.0 + pause) the pieces keep."""
    return sum(max(0.0, min(p["src1"], 2.0 + pause) - max(p["src0"], 2.0)) for p in pieces)


def test_a_pause_as_long_as_both_rolls_is_tightened():
    """Measured: 103.90 to 104.66 s with max_pause 0.7, post_roll 0.4, pre_roll 0.35. The rolls left 10 ms to remove, the
    two pieces were joined again, and the whole edit was refused over a pause of 0.76 s."""
    pieces, (rej, warn) = _cut(0.76, _E())
    assert not rej and not warn
    assert len(pieces) == 2 and _left(pieces, 0.76) <= 0.7 + 2 / 60 + 1e-6


def test_the_rolls_share_the_limit_in_proportion():
    words, sents = _take(2.0)
    a, b = build_pieces(words, {0}, sents, _E())
    assert (a["src1"] - 2.0) + (4.0 - b["src0"]) == pytest.approx(0.7)
    assert (a["src1"] - 2.0) / (4.0 - b["src0"]) == pytest.approx(0.4 / 0.35)


def test_rolls_that_fit_the_limit_are_kept_as_they_are():
    words, sents = _take(2.0)
    a, b = build_pieces(words, {0}, sents, _E(limit=0.9))
    assert a["src1"] == pytest.approx(2.4) and b["src0"] == pytest.approx(3.65)


def test_a_pause_within_the_tolerance_makes_no_cut():
    pieces, (rej, warn) = _cut(0.74, _E())
    assert len(pieces) == 1 and not rej and not warn


def test_a_key_point_has_its_own_limit():
    E = _E(key_sids={0}, key_pause=0.9, key_post=0.65)
    pieces, (rej, _) = _cut(1.01, E, split=True)
    assert not rej and len(pieces) == 2 and _left(pieces, 1.01) <= 0.9 + 2 / 60 + 1e-6


@settings(deadline=None, max_examples=300)
@example(76, 70, 35, 40, 60.0)
@given(
    st.integers(5, 300),
    st.integers(10, 150),
    st.integers(0, 100),
    st.integers(0, 100),
    st.sampled_from([23.976, 25.0, 30.0, 60.0]),
)
def test_no_setting_leaves_a_pause_the_validator_refuses(pause, limit, pre, post, fps):
    pieces, (rej, warn) = _cut(pause / 100, _E(limit / 100, pre / 100, post / 100), fps)
    assert not [r for r in rej + warn if "pause" in r], pieces


@pytest.mark.parametrize(("pause", "kind"), [(0.75, "ok"), (0.76, "warn"), (0.85, "warn"), (0.86, "reject"), (3.0, "reject")])
def test_a_leftover_is_a_note_with_its_place_and_a_long_silence_still_fails(pause, kind):
    words, sents = _take(pause)
    details = []
    rej, warn = validate([dict(src0=0.5, src1=7.0)], words, {0}, sents, _E(), details=details)
    assert bool(rej) is (kind == "reject") and bool(warn) is (kind == "warn")
    for said in rej + warn:
        assert f"{pause:.2f}s at 0:02" in said
    assert bool(details) is (kind == "reject")


@pytest.mark.parametrize("pre,post", [(0.35, 0.4), (0.4, 0.6)])
def test_the_cut_stage_finishes(tmp_path, pre, post):
    spec = [("We", 1.0, 1.4), ("to", 1.5, 2.0), ("build", 2.76, 3.2), ("it.", 3.3, 3.8)]
    ctx = _cut_ctx(tmp_path, spec, [(1.0, 2.0), (2.76, 3.8)], 6)
    ctx.profile.values.update({"cut.max_pause": 0.7, "cut.pre_roll": pre, "cut.post_roll": post})
    edl = build_edl(ctx)
    assert not edl["reject"] and len(edl["pieces"]) == 2


@pytest.mark.parametrize(
    ("reject", "said"), [("1 pauses above 0.7s left inside pieces", "cut.max_pause"), ("boundary 1.00s", "partly")]
)
def test_the_hint_fits_the_reason(tmp_path, monkeypatch, reject, said):
    ctx = _cut_ctx(tmp_path, [("One.", 1.0, 1.4)], [(1.0, 1.4)], 3)
    monkeypatch.setattr(cut, "validate", lambda *a, **k: ([reject], []))
    with pytest.raises(StageFailed) as e:
        build_edl(ctx)
    assert said in e.value.fix


def test_snapped_neighbours_meet_on_the_same_stored_time():
    """Measured: the earlier piece took the later start before it was rounded (173.78333 against 173.7833), and a 0.03 ms
    overlap refused the whole edit."""
    pieces = [dict(src0=173.5, src1=173.79333333333335), dict(src0=173.79333333333335, src1=175.89333333333335)]
    snap(pieces, 60.0, 1534.0)
    assert pieces[0]["src1"] == pieces[1]["src0"] == 173.7833


@pytest.mark.parametrize(("overlap", "refused"), [(0.00004, False), (0.0001, False), (0.02, True)])
def test_an_overlap_below_the_stored_precision_is_none(overlap, refused):
    words, sents = _take(0.5)
    pieces = [dict(src0=0.5, src1=2.2 + overlap), dict(src0=2.2, src1=7.0)]
    assert any("overlap" in r for r in validate(pieces, words, {0}, sents, _E())[0]) is refused
