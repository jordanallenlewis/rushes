"""A cut piece's dragged edge (#602): a ``cut:`` change with ``edges`` becomes sentence keeps and cuts in edits.json,
so the cut stage honours it (and the captions, sound, B-roll and graphics follow the new EDL)."""

from __future__ import annotations

import json

import pytest

from rushes import feedback as fb
from rushes.review_pack import pack
from rushes.stages.cut import place, snap

FPS = 25.0
# four sentences of four words; sentence 1 is cut, so the edit has two pieces with a gap between them
TEXT = ["one two three four.", "five six seven eight.", "nine ten eleven twelve.", "thirteen fourteen fifteen sixteen."]
STARTS = [0.5, 2.5, 4.5, 6.5]


def _take():
    words, sents = [], []
    for sid, (text, t) in enumerate(zip(TEXT, STARTS)):
        w0 = len(words)
        for k, w in enumerate(text.split()):
            words.append({"i": len(words), "w": w, "t0": round(t + k * 0.375, 3), "t1": round(t + k * 0.375 + 0.3, 3)})
        sents.append({"id": sid, "w0": w0, "w1": len(words) - 1, "t0": t, "t1": words[-1]["t1"], "text": text})
    return words, sents


def _pack(kept=(0, 2, 3), trims=None):
    words, sents = _take()
    groups, cur = [], []
    for s in sents:  # consecutive kept sentences share a piece
        if s["id"] in kept:
            cur.append(s)
        elif cur:
            groups.append(cur)
            cur = []
    groups += [cur] if cur else []
    pieces = [{"src0": g[0]["t0"] - 0.1, "src1": g[-1]["t1"] + 0.1, "sids": [s["id"] for s in g]} for g in groups]
    snap(pieces, FPS, 10.0)
    pieces = place(pieces, FPS)
    edl = {
        "engine": "words",
        "fps": FPS,
        "out_fps": FPS,
        "pieces": pieces,
        "runtime": pieces[-1]["out1"],
        "source_duration": 10.0,
        "chapters": [],
        "cut_sentences": [s["id"] for s in sents if s["id"] not in kept],
        "kept_sentences": list(kept),
    }
    return pack(edl, words=words, sentences=sents, trims=trims)


def _doc(*decisions):
    return {"schema": "rushes.feedback/1", "decisions": list(decisions)}


def test_cut_entries_carry_their_sentences_take_times():
    p = _pack()
    second = p["cuts"][1]
    assert second["sentences"] == [
        {"sid": 2, "src0": 4.5, "src1": 5.925, "text": TEXT[2]},
        {"sid": 3, "src0": 6.5, "src1": 7.925, "text": TEXT[3]},
    ]
    entry = {"id": second["id"], "action": "change", "sid": 2}
    assert fb.check_entry(entry, fb._index(p)) == []
    assert fb.check_entry({**entry, "sid": 1}, fb._index(p))
    assert fb.check_entry({**entry, "edges": {"src0": 5.0}}, fb._index(p))


def test_dragging_a_start_outwards_brings_the_removed_sentence_back():
    p = _pack()
    second = p["cuts"][1]
    # sentence 1 runs 2.5-3.925 s: its middle is 3.2125 s
    r = fb.apply(p, _doc({"id": second["id"], "action": "change", "edges": {"src0": 3.0}}), {})
    assert r["edits"]["keep"] == [1] and not r["edits"].get("cut")
    assert r["applied"][0]["changes"] == [
        {"path": "keep", "op": "add", "value": [1], "source": second["id"]},
        {"path": "cut", "op": "remove", "value": [1], "source": second["id"]},
    ]
    assert r["for_agent"]["unmapped"] == [] and r["warnings"] == []


def test_dragging_an_end_inwards_drops_the_sentences_it_passes():
    p = _pack()
    second = p["cuts"][1]
    r = fb.apply(p, _doc({"id": second["id"], "action": "change", "edges": {"src1": 6.0}}), {"keep": [3]})
    assert r["edits"] == {"cut": [3]}  # a list the drag leaves empty leaves the file


def test_a_drag_that_passes_no_sentence_middle_and_enters_no_wait_changes_nothing_and_says_why():
    p = _pack()
    second = p["cuts"][1]
    r = fb.apply(p, _doc({"id": second["id"], "action": "change", "edges": {"src0": 4.35}}), {})
    assert r["edits"] == {} and r["applied"] == []
    (u,) = r["for_agent"]["unmapped"]
    assert u["id"] == second["id"] and "middle" in u["reason"]


def test_an_edge_is_clamped_to_the_neighbouring_piece_and_the_source():
    p = _pack()
    first, second = p["cuts"]
    r = fb.apply(p, _doc({"id": second["id"], "action": "change", "edges": {"src0": 0.0, "src1": 99.0}}), {})
    assert r["edits"]["keep"] == [1]  # sentence 0 belongs to the first piece: the start stops at its end
    assert any(f"{first['src1']:.2f} s" in w and "piece before" in w for w in r["warnings"])
    assert any("10.00 s" in w and "end of the source" in w for w in r["warnings"])


def test_a_dragged_edge_brings_back_a_removed_filler():
    trim = {"rush": "main", "reason": "filler", "words": ["um"], "action": "cut", "t0": 2.1, "t1": 2.3}
    trim |= {"cut0": 2.05, "cut1": 2.35, "anchor": "trim:main:2100-2300"}
    p = _pack(trims=[trim])
    first = p["cuts"][0]
    r = fb.apply(p, _doc({"id": first["id"], "action": "change", "edges": {"src1": 3.3}}), {})
    assert r["edits"]["keep_trims"] == ["trim:main:2100-2300"] and r["edits"]["keep"] == [1]


def test_edges_are_checked_like_any_change_field():
    p = _pack()
    c = p["cuts"][0]
    index = fb._index(p)
    assert fb.check_entry({"id": c["id"], "action": "change", "edges": {"src0": 1.0}}, index) == []
    assert fb.check_entry({"id": c["id"], "action": "change", "edges": {"src0": 3.0, "src1": 2.0}}, index)
    assert fb.check_entry({"id": c["id"], "action": "change", "edges": {}}, index)
    assert fb.check_entry({"id": c["id"], "action": "change", "text": "x"}, index)
    rm = p["removed"][0]
    assert fb.check_entry({"id": rm["id"], "action": "change", "edges": {"src0": 1.0}}, index)


def test_the_feedback_file_takes_edges(tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.contract import RushesError

    p = _pack()
    c = p["cuts"][0]
    (tmp_path / "feedback.json").write_text(json.dumps(_doc({"id": c["id"], "action": "change", "edges": {"src1": 3.3}})))
    assert read_artifact(tmp_path / "feedback.json", "feedback")["decisions"][0]["edges"] == {"src1": 3.3}
    (tmp_path / "feedback.json").write_text(json.dumps(_doc({"id": c["id"], "action": "change", "edges": {"in": 1}})))
    with pytest.raises(RushesError):
        read_artifact(tmp_path / "feedback.json", "feedback")


def test_the_cut_stage_lengthens_the_piece_after_an_applied_drag(tmp_path):
    """The applied keep reaches the cut: the piece the edge was dragged on comes out longer in the new EDL."""
    from rushes.stages.cut import build_edl

    from .test_edges import _cut_ctx

    words, sents = _take()
    spec = [(w["w"], w["t0"], w["t1"]) for w in words]
    voiced = [(s["t0"], s["t1"]) for s in sents]
    ctx = _cut_ctx(tmp_path, spec, voiced, 10.0, edits={"schema": "rushes.edits/2", "cut": [1]})
    before = build_edl(ctx)
    assert 1 in before["cut_sentences"]
    words2 = json.loads(ctx.w("words.json").read_text())["words"]
    sents2 = json.loads(ctx.w("sentences.json").read_text())["sentences"]
    p = pack(before, words=words2, sentences=sents2)
    after_cut = next(c for c in p["cuts"] if c["src0"] > 3.0)  # the piece after the cut sentence
    gap_mid = (sents2[1]["t0"] + sents2[1]["t1"]) / 2
    edits = json.loads((tmp_path / "edits.json").read_text())
    r = fb.apply(p, _doc({"id": after_cut["id"], "action": "change", "edges": {"src0": gap_mid - 0.2}}), edits)
    assert r["applied"], r["for_agent"]["unmapped"]
    (tmp_path / "edits.json").write_text(json.dumps(r["edits"]))
    after = build_edl(ctx)
    assert 1 in after["kept_sentences"]
    grown = next(x for x in after["pieces"] if 1 in (x.get("sids") or []))
    assert grown["src0"] < after_cut["src0"] - 1.0
    assert after["runtime"] > before["runtime"] + 1.0


def test_retimed_sentence_conflicts_with_pinned_drag(monkeypatch):
    before = _pack()["cuts"][1]
    words, sents = _take()
    sents[2]["t1"] -= 0.2
    monkeypatch.setitem(globals(), "_take", lambda: (words, sents))
    after = _pack()
    assert after["cuts"][1]["id"] == before["id"]
    doc = _doc({"id": before["id"], "rev": before["rev"], "action": "change", "edges": {"src1": 6}})
    assert fb.apply(after, doc, {})["conflicts"]


def test_drag_out_back_out_reapplies():
    p = _pack()
    doc = _doc({"id": p["cuts"][1]["id"], "action": "change", "edges": {"src0": 3}})
    first = fb.apply(p, doc, {})
    assert fb.apply(p, doc, first["edits"], log={"applied": first["applied"]})["already"]
    expanded = _pack((0, 1, 2, 3))
    back = fb.apply(expanded, _doc({"id": expanded["cuts"][0]["id"], "action": "change", "edges": {"src0": 4}}), first["edits"])
    assert 1 not in back["edits"].get("keep", [])
    again = fb.apply(p, doc, back["edits"], log={"applied": first["applied"] + back["applied"]})
    assert again["applied"] and 1 in again["edits"]["keep"]
