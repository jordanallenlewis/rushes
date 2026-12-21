"""A note drawn on the frame (#601): a shape normalised to the picture, the source time, the version and the decisions
on screen; it round-trips through feedback.json and steers what the note applies to."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import feedback as fb
from rushes.contract import RushesError

from .test_feedback import _doc, _fixed, _synthetic_run
from .test_notes import _apply


def _mark(**kw):
    return {"shape": "circle", "x0": 0.1, "y0": 0.7, "x1": 0.4, "y1": 0.9, "src": 3.2, "version": "master"} | kw


def _twins():
    """The fixture's pack with a second graphic on screen at the same time as the first: a note on it needs a pick."""
    p, ga = _fixed()
    g = p["graphics"][0]
    twin = {**g, "id": f"{g['id'].rsplit(':', 1)[0]}:00000000ab", "rev": "0000beef"}
    return {**p, "graphics": [g, twin]}, {**ga, twin["id"]: ga.get(g["id"])}, g, twin


def test_a_note_drawn_on_a_graphic_resolves_to_that_graphic_without_asking():
    p, ga, g, twin = _twins()
    at = (g["out0"] + g["out1"]) / 2
    assert _apply(p, ga, {"t": at, "text": "remove this graphic"})["notes"][0]["status"] == "needs_pick"
    for pick in (twin, g):
        n = _apply(p, ga, {"t": at, "text": "remove this graphic", "mark": _mark(decisions=[pick["id"]])})["notes"][0]
        assert n["status"] == "applied" and n["reject"] == pick["id"]


def test_a_marked_decision_of_another_kind_or_not_on_screen_does_not_steer_the_note():
    p, ga, g, twin = _twins()
    at = (g["out0"] + g["out1"]) / 2
    cap = p["captions"][0]["id"]
    n = _apply(p, ga, {"t": at, "text": "remove this graphic", "mark": _mark(decisions=[cap])})["notes"][0]
    assert n["status"] == "needs_pick"


def test_a_note_the_phrasebook_does_not_understand_reaches_the_agent_with_its_mark():
    p, ga, g, twin = _twins()
    at = (g["out0"] + g["out1"]) / 2
    mark = _mark(shape="arrow", decisions=[twin["id"]])
    left = _apply(p, ga, {"t": at, "text": "make this one pop more", "mark": mark})["for_agent"]["notes"]
    assert left[0]["mark"] == mark and left[0]["near"][0] == twin["id"]  # what was drawn on comes first


def test_a_mark_round_trips_through_feedback_json_and_a_bad_one_is_refused(tmp_path):
    take, run, _p = _synthetic_run(tmp_path)
    mark = _mark(decisions=["graphic:link-card:0123456789"])
    doc = _doc(notes=[{"t": 1.0, "text": "this one", "mark": mark}])
    fb.save(take, run, doc, None)
    assert fb.read_doc(take)["notes"][0]["mark"] == mark
    assert json.loads((take / "feedback.json").read_text())["notes"][0]["mark"] == mark
    for bad in (
        _mark(shape="star"),
        _mark(x1=1.5),
        _mark(y0=-0.1),
        _mark(colour="red"),
        _mark(decisions=["x"] * 17),
        {k: v for k, v in _mark().items() if k != "shape"},
    ):
        with pytest.raises(RushesError) as e:
            fb.save(take, run, _doc(notes=[{"t": 1.0, "text": "this one", "mark": bad}]), None)
        assert e.value.kind == "usage"


@settings(max_examples=40, deadline=None)
@given(st.floats(0, 1), st.floats(0, 1), st.floats(0, 1), st.floats(0, 1), st.sampled_from(["circle", "box", "arrow"]))
def test_any_shape_inside_the_frame_is_accepted(x0, y0, x1, y1, shape):
    from rushes.artifacts import _check

    _check("feedback", _doc(notes=[{"t": 0.0, "text": "x", "mark": _mark(shape=shape, x0=x0, y0=y0, x1=x1, y1=y1)}]), "f")


def test_the_mark_does_not_change_which_note_the_applied_log_holds():
    """The log keys a note on its time, text and scope: drawing it again does not apply it twice."""
    assert fb.note_fp({"t": 1.0, "text": "x"}) == fb.note_fp({"t": 1.0, "text": "x", "mark": _mark()})


def test_the_model_path_is_told_the_shape_and_what_it_was_drawn_on():
    from .test_feedback import _Replies

    p, _ga, _g, twin = _twins()
    mark = _mark(shape="box", decisions=[twin["id"]])
    fa = {"notes": [{"t": 0.5, "text": "hold this a bit", "near": [twin["id"]], "mark": mark}], "text": None}
    llm = _Replies(json.dumps({"decisions": []}), json.dumps({"decisions": []}))
    fb.propose(llm, p, fa)
    assert f"drawn: a box from (0.10, 0.70) to (0.40, 0.90) on {twin['id']}" in llm.prompts[0][1]


def _two_inserts():
    """The fixture's pack with two b-roll inserts on screen at once (a split layout): "hold this" needs a pick."""
    p, ga = _fixed()
    c = p["cuts"][0]
    a = {"id": "broll:street:00000000a1", "n": 1, "insert": "street", "src": round(c["src0"], 3)}
    a |= {"out0": c["out0"], "out1": c["out0"] + 1.5, "layout": "full", "reason": "phrase"}
    b = {**a, "id": "broll:market:00000000b2", "n": 2, "insert": "market", "layout": "split"}
    return {**p, "graphics": [], "broll": [a, b]}, ga, a, b


@pytest.mark.parametrize(
    ("text", "hold"),
    [
        ("hold this two seconds longer", 3.5),
        ("keep it on screen 2.5 s longer", 4.0),
        ("hold this a little longer", 2.5),
        ("show this one second shorter", 0.5),
    ],
)
def test_hold_this_longer_on_a_marked_insert_changes_that_inserts_length(text, hold):
    p, ga, a, b = _two_inserts()
    at = (a["out0"] + a["out1"]) / 2
    assert _apply(p, ga, {"t": at, "text": text})["notes"][0]["status"] == "needs_pick"
    r = _apply(p, ga, {"t": at, "text": text, "mark": _mark(decisions=[b["id"]])})
    n = r["notes"][0]
    assert n["status"] == "applied" and n["intent"].startswith("hold_") and n["change"] == b["id"]
    assert r["edits"]["broll"] == [{"insert": "market", "t": b["src"], "hold": hold}]
    assert r["for_agent"]["notes"] == []


def test_hold_this_longer_on_a_marked_graphic_sets_that_graphics_hold():
    p, ga, g, twin = _twins()
    r = _apply(
        p, ga, {"t": (g["out0"] + g["out1"]) / 2, "text": "hold this two seconds longer", "mark": _mark(decisions=[g["id"]])}
    )
    n = r["notes"][0]
    assert n["status"] == "applied" and n["change"] == g["id"]
    assert [x["hold"] for x in r["edits"]["graphics"]] == [round(g["out1"] - g["out0"] + 2, 3)]


def test_hold_longer_is_not_keep_this_and_never_goes_below_the_floor():
    from rushes import notes

    assert notes.intent("keep this a bit longer") == "hold_longer"
    assert notes.intent("keep this") == "keep_this"
    assert notes.intent("pauses are too long") == "tighter"
    p, ga, a, _b = _two_inserts()
    note = {"t": a["out0"] + 0.1, "text": "hold this ten seconds shorter", "mark": _mark(decisions=[a["id"]])}
    r = _apply(p, ga, note)
    assert r["notes"][0]["status"] == "applied" and r["edits"]["broll"][0]["hold"] == notes.HOLD_MIN_S
