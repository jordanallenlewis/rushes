"""Pieces without words (an edit chosen by picture and sound): listed with a reason, cut, dragged, put back and undone
like the ones with words."""

from __future__ import annotations

import copy
import json

import pytest

from rushes import cut_spans, highlights
from rushes import feedback as fb
from rushes import review_pack as rp
from rushes.artifacts import read_artifact
from rushes.stages.cut import build_edl

from .conftest import has_ffmpeg
from .test_edges import _cut_ctx
from .test_highlights import _activity

PIECES = [
    {"src0": 2.0, "src1": 6.0, "out0": 0.0, "out1": 4.0, "sids": []},
    {"src0": 10.0, "src1": 14.0, "out0": 4.0, "out1": 8.0, "sids": []},
]
SHOTS = {
    "source_s": 90.0,
    "weights": {"picture": 0.5, "loudness": 0.3},
    "shots": [{"src0": 2.0, "src1": 6.0, "score": 0.84}, {"src0": 10.0, "src1": 14.0, "score": 0.7, "asked": True}],
}


def _edl(engine="highlights"):
    return {"engine": engine, "fps": 30.0, "out_fps": 30.0, "pieces": copy.deepcopy(PIECES), "runtime": 8.0} | {
        "source_duration": 20.0,
        "kept_sentences": [],
        "cut_sentences": [],
    }


def _pack(engine="highlights", **kw):
    return rp.pack(_edl(engine), sentences=[], **({"shots": SHOTS} | kw))


def _doc(*decisions):
    return {"schema": "rushes.feedback/1", "decisions": list(decisions)}


def test_a_piece_without_words_says_why_it_is_in_the_edit():
    first, second = _pack()["cuts"]
    assert first["reason"] == "Chosen for its movement and loud sound: 84 of 100"
    assert second["reason"] == "Your style asks for this moment"
    assert "text" not in first
    assert _pack("silence")["cuts"][0]["reason"] == "There is sound here"
    assert "reason" not in _pack(shots=None)["cuts"][0]  # no record knows: nothing is made up


def test_a_rejected_piece_is_left_out_listed_and_can_be_put_back():
    pack = _pack()
    r = fb.apply(pack, _doc({"id": pack["cuts"][0]["id"], "action": "reject"}), {})
    assert r["edits"] == {"cut_spans": ["main:2000-6000"]} and not r["for_agent"]["unmapped"]
    assert fb.rerun_from(r["changes"]) == "cut"
    # before the cut has run again the piece is still in the edit, so it is not listed as left out
    assert not _pack(cut_out=r["edits"]["cut_spans"])["removed"]
    edl = _edl()
    edl["pieces"] = edl["pieces"][1:]
    after = rp.pack(edl, sentences=[], cut_out=r["edits"]["cut_spans"])
    (gone,) = after["removed"]
    assert (gone["src0"], gone["src1"], gone["reasons"], gone["text"]) == (2.0, 6.0, ["edits.json"], "")
    assert "sid" not in gone
    back = fb.apply(after, _doc({"id": gone["id"], "action": "reject"}), r["edits"])
    assert back["edits"] == {}


def test_a_drag_and_its_drag_back_leave_the_edits_as_they_were():
    ed: dict = {"cut_spans": ["cam:1-2"]}
    cut_spans.edit(ed, "cut_spans", "main", 2.0, 3.0)
    cut_spans.edit(ed, "keep_spans", "main", 1.5, 3.0)  # back past where it was
    assert ed == {"cut_spans": ["cam:1-2"], "keep_spans": ["main:1500-2000"]}
    cut_spans.edit(ed, "cut_spans", "main", 1.5, 2.0)
    assert ed == {"cut_spans": ["cam:1-2"]}


@pytest.mark.parametrize("before", [{}, {"cut_spans": ["main:1000-2000", "main:14000-15000"]}])
def test_an_applied_drag_of_both_edges_can_be_undone_and_redone(before):
    pack = _pack()
    drag = {"id": pack["cuts"][0]["id"], "action": "change", "edges": {"src0": 1.5, "src1": 5.0}}
    r = fb.apply(pack, _doc(drag), copy.deepcopy(before), scoped=True)
    log = {"applied": copy.deepcopy(r["applied"]), "undone": []}
    ed = copy.deepcopy(r["edits"])
    fb._undo_scoped(ed, log, drag, set())
    assert {k: v for k, v in ed.items() if v} == before
    fb._redo_scoped(ed, log, drag, set())
    assert {k: v for k, v in ed.items() if v} == r["edits"]


def test_kept_and_cut_stretches_move_nothing_else():
    pieces = [{"src0": 2.0, "src1": 6.0, "sids": []}, {"src0": 10.0, "src1": 14.0, "sids": []}]
    ed = {"keep_spans": ["main:6000-6500", "main:16000-17000"], "cut_spans": ["main:11000-12000"]}
    got = [(p["src0"], p["src1"]) for p in cut_spans.apply(pieces, ed, 30.0, 20.0)]
    assert got == [(2.0, 6.5), (10.0, 11.0), (12.0, 14.0), (16.0, 17.0)]
    assert cut_spans.apply(pieces, {}, 30.0, 20.0) == pieces


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_cut_takes_out_and_puts_in_only_what_was_asked(tmp_path):
    def cut(edits):
        ctx = _cut_ctx(tmp_path, [], [], 90.0, edits=edits)
        ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": []}))
        ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": []}))
        main = {"activity": _activity(90.0, [(10.0, 20.0), (60.0, 70.0)]), "scenes": []}
        ctx.w("analysis.json").write_text(json.dumps({"schema": "rushes.analysis/1", "rushes": {"main": main}}))
        ctx.profile.values.update(
            {"cut.engine": "highlights", "cut.target_s": 12.0, "cut.shot_min_s": 2.0, "cut.shot_max_s": 4.0}
        )
        return ctx, [(p["src0"], p["src1"]) for p in build_edl(ctx)["pieces"]]

    schema = {"schema": "rushes.edits/2"}
    ctx, first = cut(schema)
    assert len(first) >= 3
    assert highlights.STEP and read_artifact(tmp_path / "edits.json", "edits") == schema
    a, b = first[0]
    _, without = cut(schema | {"cut_spans": [cut_spans.name("main", round(a * 1000), round(b * 1000))]})
    assert without == first[1:]
    a, b = first[-1]
    _, longer = cut(schema | {"keep_spans": [cut_spans.name("main", round(b * 1000), round(b * 1000) + 1000)]})
    assert longer[:-1] == first[:-1] and longer[-1] == pytest.approx((a, b + 1.0), abs=1 / 30)
