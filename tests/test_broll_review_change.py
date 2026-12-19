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

INS = {"w": {"kind": "footage", "phrases": ["warming"], "min_s": 4.0, "max_s": 6.0}}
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


def _pack():
    return {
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
        ]
    }


def test_feedback_change_on_a_broll_span_writes_hold_and_time():
    p = _pack()
    i = p["broll"][0]["id"]
    r = fb.apply(p, {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "change", "hold": 6.5}]}, {})
    assert r["edits"]["broll"] == [{"insert": "w", "t": 30.0, "hold": 6.5}]
    r = fb.apply(p, {"schema": "rushes.feedback/1", "decisions": [{"id": i, "action": "change", "time": 28.0}]}, r["edits"])
    assert r["edits"]["broll"] == [{"insert": "w", "t": 30.0, "hold": 6.5, "time": 28.0}]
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
