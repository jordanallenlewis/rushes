"""The cut-edge drag rule (#602) on the cases the studio's mirror (ui/src/lib/cutEdges.ts) runs too:
tests/fixtures/cut_edges.json, including sentences split over two pieces and drags back after an Apply."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes import feedback as fb

DATA = json.loads((Path(__file__).parent / "fixtures" / "cut_edges.json").read_text())
REFUSE = {"nothing": fb.NO_MOVE, "every": fb.ALL_GONE}


@pytest.mark.parametrize("case", DATA["cases"], ids=[c["name"] for c in DATA["cases"]])
def test_cut_edge_case(case):
    pack = DATA["packs"][case["pack"]]
    piece = pack["cuts"][case["piece"]]
    edges = {"src0" if case["edge"] == "in" else "src1": case["t"]}
    want = case["expect"]
    fx = fb.edge_effect(pack, piece, edges)
    silent = not piece["sids"]
    if want["refuse"] and silent:
        assert fx["why"] and fx["why"].startswith(fb.STILL)
    elif want["refuse"]:
        assert fx["why"] and fx["why"].startswith(REFUSE[want["refuse"]])
    else:
        assert fx["why"] is None
        got = {k: fx[k] for k in ("back", "gone", "trims", "drop_trims")}
        assert got == {k: want[k] for k in got}
        assert (fx["longer"], fx["shorter"]) == (want.get("longer", []), want.get("shorter", []))
    assert any("stops at" in w for w in fx["warnings"]) is want["clamped"]
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": piece["id"], "action": "change", "edges": edges}]}
    r = fb.apply(pack, doc, case["edits"])
    assert r["edits"] == want["edits"]
    assert bool(r["for_agent"]["unmapped"]) is bool(want["refuse"])


def test_a_start_past_the_piece_end_is_refused_before_anything_is_applied():
    """Through the CLI an edge can be anything: one given alone is checked against the piece's other edge."""
    pack = DATA["packs"]["split"]
    c = pack["cuts"][0]
    index = fb._index(pack)
    (err,) = fb.check_entry({"id": c["id"], "action": "change", "edges": {"src0": 5.0}}, index)
    assert "not before the end" in err and "reject the piece" in err
    assert fb.check_entry({"id": c["id"], "action": "change", "edges": {"src1": 0.3}}, index)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "3", True])
def test_edges_must_be_finite_numbers(bad):
    pack = DATA["packs"]["split"]
    c = pack["cuts"][0]
    (err,) = fb.check_entry({"id": c["id"], "action": "change", "edges": {"src1": bad}}, fb._index(pack))
    assert "finite numbers" in err


def test_a_split_sentence_left_out_says_it_leaves_the_other_piece_too():
    pack = DATA["packs"]["split"]
    piece = pack["cuts"][2]
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": piece["id"], "action": "change", "edges": {"src0": 5.8}}]}
    r = fb.apply(pack, doc, {})
    assert any("sentence 2 also runs in another piece" in w for w in r["warnings"])
