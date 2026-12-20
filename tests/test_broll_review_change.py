"""A B-roll span's length and start set in review (#453): feedback ``change`` with ``hold`` / ``time`` on a ``broll:``
decision becomes an edits.json ``broll`` entry, and the broll stage places that span with the new length and start."""

from __future__ import annotations

import json

import pytest

from rushes import broll as B
from rushes import feedback as fb
from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.timeline import frame_pieces

from .test_broll import FPS, _sents, _words

INS = {"w": {"kind": "footage", "phrases": ["warming"], "min_s": 4.0, "max_s": 6.0, "repeat": True}}
CFG = {"min_gap_s": 5.0, "max_per_min": 4}


def _plan(edits=None):
    words = _words(" ".join((["warming"] + ["x"] * 59) * 3), step=0.5)  # a mention every 30 s
    s = _sents(words, [len(words) - 1])
    return B.plan(words, s, frame_pieces([(0.0, 90.0)], FPS), [], 90.0, FPS, INS, CFG, edits)


def test_a_length_set_in_review_lengthens_that_span_only():
    base = _plan()
    one = base.spans[1]
    hold = round((one["f1"] - one["f0"]) / FPS + 2.0, 3)
    got = _plan([{"insert": "w", "t": round(one["src"], 3), "hold": hold}])
    assert [x["id"] for x in got.spans] == [x["id"] for x in base.spans]
    now = got.spans[1]
    assert now["f0"] == one["f0"] and now["f1"] - now["f0"] == round(hold * FPS)
    assert "set in review" in now["reason"]
    assert [(x["f0"], x["f1"]) for k, x in enumerate(got.spans) if k != 1] == [
        (x["f0"], x["f1"]) for k, x in enumerate(base.spans) if k != 1
    ]


def test_a_start_set_in_review_moves_the_span_and_stops_at_its_neighbours():
    base = _plan()
    one, nxt = base.spans[1], base.spans[2]
    got = _plan([{"insert": "w", "t": round(one["src"], 3), "time": one["out0"] + 1.0}])
    now = got.spans[1]
    assert now["f0"] == one["f0"] + round(1.0 * FPS) and now["f1"] - now["f0"] == one["f1"] - one["f0"]
    far = _plan([{"insert": "w", "t": round(one["src"], 3), "hold": 999.0}]).spans[1]
    assert far["f1"] == nxt["f0"] and "stopped at the next" in far["reason"]


def test_a_review_change_never_makes_a_span_shorter_than_its_on_screen_floor():
    """A start past the next span, past the end, or a tiny length: the span keeps its floor (the stricter of
    broll.min_on_screen_s and the insert's min_s, 4 s here) and the plan says why, never a one-frame flash."""
    base = _plan()
    one, nxt, last = base.spans[1], base.spans[2], base.spans[-1]
    floor = round(4.0 * FPS)
    past = _plan([{"insert": "w", "t": round(one["src"], 3), "time": nxt["out0"] + 10}])
    assert past.spans[1]["f1"] - past.spans[1]["f0"] >= floor and past.spans[1]["f1"] <= nxt["f0"]
    assert any("stops at" in w for w in past.warnings)
    end = _plan([{"insert": "w", "t": round(last["src"], 3), "time": 500.0}])
    assert end.spans[-1]["f1"] - end.spans[-1]["f0"] >= floor
    assert any("no longer in the edit" in w for w in end.warnings)  # 500 s is past the take: its own start stays
    tiny = _plan([{"insert": "w", "t": round(one["src"], 3), "hold": 0.001}])
    assert tiny.spans[1]["f1"] - tiny.spans[1]["f0"] == floor
    assert any("on-screen floor" in w for w in tiny.warnings)


def test_a_start_set_in_review_follows_its_words_through_a_later_recut():
    """``time`` is kept in take seconds: when a later change cuts 10 s before the span, it moves up with its words."""
    words = _words(" ".join((["warming"] + ["x"] * 59) * 3), step=0.5)
    s = _sents(words, [len(words) - 1])
    edit = [{"insert": "w", "t": 30.0, "time": 32.0}]  # the second span (anchored at take 30 s) starts at take 32 s
    whole = B.plan(words, s, frame_pieces([(0.0, 90.0)], FPS), [], 90.0, FPS, INS, CFG, edit)
    recut = B.plan(words, s, frame_pieces([(0.0, 10.0), (20.0, 90.0)], FPS), [], 80.0, FPS, INS, CFG, edit)
    one = next(x for x in whole.spans if abs(x["src"] - 30.0) < 0.5)
    two = next(x for x in recut.spans if abs(x["src"] - 30.0) < 0.5)
    assert one["f0"] == round(32.0 * FPS)
    assert two["f0"] == round(22.0 * FPS)  # take 32 s is output 22 s once 10-20 s is cut


def test_a_broll_length_or_start_must_be_a_finite_number():
    p = _pack()
    i = p["broll"][0]["id"]
    for bad in (float("nan"), float("inf"), -1.0):
        doc = {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "change", "time": bad}]}
        with pytest.raises(RushesError, match="finite number"):
            fb.apply(p, doc, {})


def _pack():
    return {
        "cuts": [{"id": "cut:0123456789", "rev": "00000000", "src0": 10.0, "src1": 90.0, "out0": 0.0, "out1": 80.0}],
        "broll": [
            {
                "id": "broll:0123456789",
                "rev": "00000000",
                "key": ["w", 30000],
                "insert": "w",
                "src": 30.0,
                "out0": 29.5,
                "out1": 34.5,
            }
        ],
    }


def test_feedback_change_on_a_broll_span_writes_hold_and_time():
    p = _pack()
    i = p["broll"][0]["id"]
    r = fb.apply(p, {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "change", "hold": 6.5}]}, {})
    assert r["edits"]["broll"] == [{"insert": "w", "t": 30.0, "hold": 6.5}]
    r = fb.apply(p, {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "change", "time": 28.0}]}, r["edits"])
    # output 28 s is take 38 s (the edit starts at take 10 s): kept in take time, so it stays on its words
    assert r["edits"]["broll"] == [{"insert": "w", "t": 30.0, "hold": 6.5, "time": 38.0}]
    r2 = fb.apply(p, {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "change", "time": 85.0}]}, {})
    assert r2["edits"] == {} and "not inside the kept edit" in r2["for_agent"]["unmapped"][0]["reason"]
    r = fb.apply(p, {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "reject"}]}, r["edits"])
    assert r["edits"]["broll"] == [{"insert": "w", "t": 30.0, "hide": True}]
    assert fb.rerun_from(r["changes"]) == "broll"


def test_edits_json_takes_a_broll_length_and_start(tmp_path):
    ok = {"schema": "rushes.edits/2", "broll": [{"insert": "w", "t": 30.0, "hold": 6.5, "time": 28.0}]}
    (tmp_path / "edits.json").write_text(json.dumps(ok))
    assert read_artifact(tmp_path / "edits.json", "edits")["broll"][0]["hold"] == 6.5
    for bad in ({"insert": "w", "t": 30.0}, {"insert": "w", "t": 30.0, "hold": 0}, {"insert": "w", "t": 1.0, "colour": 1}):
        (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "broll": [bad]}))
        with pytest.raises(RushesError):
            read_artifact(tmp_path / "edits.json", "edits")


def test_broll_boundary_maps_to_incoming_piece():
    p = _pack()
    p["cuts"][0].update(out1=10, src1=20)
    p["cuts"].append({"id": "cut:1234567890", "out0": 10, "out1": 30, "src0": 40, "src1": 60})
    doc = {"decisions": [{"id": p["broll"][0]["id"], "action": "change", "time": 10}]}
    assert fb.apply(p, doc, {})["edits"]["broll"][0]["time"] == 40


def test_review_hold_preserves_read_time_and_fades():
    words = _words("warming " + "x " * 60, step=0.5)
    ins = {"w": {**INS["w"], "transition_s": 0.2}}
    plan = B.plan(
        words,
        _sents(words, [len(words) - 1]),
        frame_pieces([(0, 30)], FPS),
        [],
        30,
        FPS,
        ins,
        CFG,
        [{"insert": "w", "t": 0, "hold": 1}],
        reads={"w": 5},
    )
    span = plan.spans[0]
    assert span["f1"] - span["f0"] >= round(5.4 * FPS)
