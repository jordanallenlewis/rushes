"""What the privacy scan left out is not written into the readable files of a review."""

import json

import pytest

from rushes import privacy, review
from rushes import review_pack as rp

SENTS = [
    {"id": 0, "t0": 0.0, "t1": 1.0, "text": "Welcome back."},
    {"id": 1, "t0": 1.5, "t1": 3.0, "text": "My code is bluebird."},
    {"id": 2, "t0": 3.5, "t1": 4.0, "text": "Let us start."},
]


@pytest.mark.parametrize("digest", ["same", "older"])
def test_transcript_names_no_private_sentence(tmp_path, digest):
    work = tmp_path / "work"
    work.mkdir()
    (work / "sentences.json").write_text(json.dumps(SENTS))
    (work / "flags.json").write_text(json.dumps({"1": ["bluebird"]}))
    scan = {
        "schema": "rushes.scan/1",
        "enabled": True,
        "hits": [],
        "review": [],
        "dropped_sentences": [1],
        "prohibited": [[1.5, 3.0, "scan"]],
        "transcript_digest": privacy.transcript_digest(SENTS) if digest == "same" else "older",
    }
    (work / "scan.json").write_text(json.dumps(scan))
    text = review._transcript_md(tmp_path, {"cut_sentences": [1]})
    assert "bluebird" not in text
    assert "[1] cut  1.5-3.0 (left out by the privacy scan)" in text
    assert "Welcome back." in text and "Let us start." in text


def test_transcript_without_a_scan_is_unchanged(tmp_path):
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "sentences.json").write_text(json.dumps(SENTS))
    assert "cut  1.5-3.0 My code is bluebird." in review._transcript_md(tmp_path, {"cut_sentences": [1]})


def test_review_tables_name_no_private_words():
    pack = {k: [] for k in ("cuts", "chapters", "captions", "graphics", "overlays", "moves", "sound", "splits", "shorts")}
    entry = {"n": 1, "id": "removed:1", "rush": "main", "src0": 1.5, "src1": 3.0}
    pack.update(
        runtime=2.0,
        out_fps=30.0,
        id_scheme="rushes.decision-id/1",
        counts={},
        removed=[
            {**entry, "reasons": ["scan"], "text": "My code is bluebird."},
            {**entry, "src0": 4.0, "src1": 5.0, "reasons": ["retake"], "text": "Let us begin."},
        ],
        trims=[{**entry, "src0": 2.0, "src1": 2.4, "reason": "repeat", "action": "cut", "text": "bluebird"}],
    )
    text = rp.markdown(pack)
    assert "bluebird" not in text and "Let us begin." in text
    assert rp.WHY_REMOVED["scan"] in text
