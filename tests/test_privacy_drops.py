"""Scan drops are prohibited: persisted in work/scan.json and applied after every user keep, so a keep cannot bring a
sentence with a secret back, and a cut re-run keeps them out (INV-49: privacy drops survive user keeps)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import privacy
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import StageFailed
from rushes.stages import scan as scan_mod
from rushes.stages.cut import build_edl

from .test_edges import TAKE, VOICE, _cut_ctx

# TAKE has three sentences: 0 "Hello there everyone.", 1 "Here is the second point.", 2 "And so we" (a fragment)


def _scan_cut(ctx, word: str = "second") -> None:
    ctx.profile.values.update({"scan.enabled": True, "scan.on_hit": "cut", "scan.words": [word]})
    ctx.profile.values.update({"scan.secrets": False, "scan.pii": False, "scan.ocr": False, "scan.redact": True})
    scan_mod.scan(ctx)


def test_a_user_keep_cannot_bring_back_a_scan_drop(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx)
    _scan_cut(ctx)
    assert 1 not in read_artifact(ctx.w("edl.json"), "edl")["kept_sentences"]
    (tmp_path / "edits.json").write_text(json.dumps({"keep": [1]}))
    edl = build_edl(ctx)  # the cut re-runs after the keep
    assert 1 not in edl["kept_sentences"]
    assert all(not (p["src0"] < 6.9 and p["src1"] > 5.0) for p in edl["pieces"])  # no piece reads the dropped words


def test_scan_drops_survive_a_cut_re_run(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx)
    _scan_cut(ctx)
    res = read_artifact(ctx.w("scan.json"), "scan")
    assert res["dropped_sentences"] == [1]
    assert [s[:2] for s in res["prohibited"]] == [[5.0, 6.9]]
    edl = build_edl(ctx)
    assert 1 not in edl["kept_sentences"] and edl["scan_dropped"] == [1]
    assert privacy.prohibited_spans(ctx) == [(5.0, 6.9)]


def test_stale_scan_drops_still_cover_their_source_time(tmp_path):
    """A re-transcription changes the digest: the persisted spans still keep every overlapping sentence out."""
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx)
    _scan_cut(ctx)
    p = ctx.w("scan.json")
    doc = json.loads(p.read_text())
    doc["transcript_digest"] = "stale"
    p.write_text(json.dumps(doc))
    assert 1 not in build_edl(ctx)["kept_sentences"]


def test_a_redaction_span_is_prohibited(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0, edits={"redact": [dict(rush="main", t0=2.0, t1=3.0, x=0, y=0, w=0.5, h=0.5)]})
    build_edl(ctx)
    _scan_cut(ctx, word="nomatch")
    assert privacy.prohibited_spans(ctx) == [(2.0, 3.0)]
    assert read_artifact(ctx.w("scan.json"), "scan")["dropped_sentences"] == []


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(keep=st.sets(st.sampled_from([0, 1, 2])), drop=st.sets(st.sampled_from([0, 1, 2]), min_size=1, max_size=2),
       cut=st.sets(st.sampled_from([0, 1, 2])))  # fmt: skip
def test_no_keep_or_cut_lets_a_scan_drop_into_the_edit(keep, drop, cut):
    """INV-49 (privacy part): whatever edits.json keeps or cuts, the kept set never meets the scan drops."""
    with tempfile.TemporaryDirectory() as d:
        ctx = _cut_ctx(Path(d), TAKE, VOICE, 12.0, edits={"keep": sorted(keep), "cut": sorted(cut - keep)})
        try:
            edl = build_edl(ctx, prohibit=drop)
        except Exception as e:  # noqa: BLE001 - an empty edit is a refusal, which also keeps the drop out
            assert "empty" in str(e) or "rejected" in str(e)
            return
        assert not set(edl["kept_sentences"]) & drop
        assert set(edl.get("scan_dropped", [])) == drop


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    first=st.sampled_from(["cut", "fail", "warn", None]),
    then=st.sampled_from(["cut", "fail", "warn"]),
    word=st.sampled_from(["second", "everyone", "Hello"]),
)
def test_no_sentence_with_a_hit_is_in_the_final_edit_unflagged(first, then, word):
    """For any on_hit mode after any earlier scan (a persisted cut included), every kept sentence with a hit is flagged:
    in ``hits``, and in ``review`` under fail (which then stops the run) or recorded under warn. A sentence an earlier
    cut kept out must not come back silently."""
    with tempfile.TemporaryDirectory() as d:
        ctx = _cut_ctx(Path(d), TAKE, VOICE, 12.0)
        build_edl(ctx)
        if first:
            try:
                _scan_cut(ctx, word) if first == "cut" else _scan_mode(ctx, first, word)
            except StageFailed:
                pass
        failed = False
        try:
            _scan_mode(ctx, then, word)
        except StageFailed:
            failed = True
        edl = read_artifact(ctx.w("edl.json"), "edl")
        res = read_artifact(ctx.w("scan.json"), "scan")
        sents = read_artifact(ctx.w("sentences.json"), "sentences")
        with_hit = {s["id"] for s in sents if word.lower() in s["text"].lower()}
        flagged = {h["sentence"] for h in res["hits"] if "sentence" in h}
        for sid in with_hit & set(edl["kept_sentences"]):
            assert then != "cut", f"cut kept sentence {sid} with a hit"
            assert sid in flagged
            if then == "fail":
                assert failed and sid in {h["sentence"] for h in res["review"] if "sentence" in h}


def _scan_mode(ctx, mode: str, word: str) -> None:
    ctx.profile.values.update({"scan.enabled": True, "scan.on_hit": mode, "scan.words": [word]})
    ctx.profile.values.update({"scan.secrets": False, "scan.pii": False, "scan.ocr": False, "scan.redact": True})
    scan_mod.scan(ctx)


def test_changing_cut_to_fail_flags_the_restored_sentence(tmp_path):
    """The reported case: a persisted cut, then on_hit = fail. The sentence comes back and the scan fails on it."""
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx)
    _scan_cut(ctx)
    assert 1 not in read_artifact(ctx.w("edl.json"), "edl")["kept_sentences"]
    try:
        _scan_mode(ctx, "fail", "second")
        raised = False
    except StageFailed:
        raised = True
    res = read_artifact(ctx.w("scan.json"), "scan")
    assert 1 in read_artifact(ctx.w("edl.json"), "edl")["kept_sentences"]
    assert raised and [h["sentence"] for h in res["review"]] == [1]


def test_partial_sentence_hit_fails_scan(tmp_path, monkeypatch):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values["cut.engine"] = "silence"
    monkeypatch.setattr("rushes.stages.cut.silence_pieces", lambda *_: [{"src0": 5.6, "src1": 6.4, "sids": []}])
    assert build_edl(ctx)["kept_sentences"] == [1]
    with pytest.raises(StageFailed, match="hit"):
        _scan_mode(ctx, "fail", "second")


def test_nonword_edits_override_highlights(tmp_path, monkeypatch):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0, edits={"cut": [1], "keep": [2]})
    ctx.profile.values["cut.engine"] = "highlights"
    monkeypatch.setattr("rushes.stages.cut.highlight_pieces", lambda *_: [{"src0": 1.0, "src1": 7.0, "sids": [0, 1]}])
    edl = build_edl(ctx)
    assert edl["kept_sentences"] == [0, 2]
    assert all(p["src1"] <= 5 or p["src0"] >= 6.9 for p in edl["pieces"])


def test_split_piece_ids_exclude_dropped_text(tmp_path):
    from rushes.review_pack import pack

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values["cut.engine"] = "none"
    edl = build_edl(ctx, prohibit={1})
    assert [p["sids"] for p in edl["pieces"]] == [[0], [2]]
    sentences = read_artifact(ctx.w("sentences.json"), "sentences")
    review = pack(edl, sentences=sentences)
    assert [p["text"] for p in review["cuts"]] == [sentences[0]["text"], sentences[2]["text"]]


def _drop_everything(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE[:3], VOICE[:1], 4.0)
    build_edl(ctx)
    for name in privacy.EXPORTS:
        ctx.o(name).touch()
    with pytest.raises(StageFailed, match="empty"):
        _scan_cut(ctx, "Hello")
    return ctx


def test_empty_scan_cut_can_reconcile_changed_policy(tmp_path):
    from rushes.stages.cut import cut

    ctx = _drop_everything(tmp_path)
    ctx.profile.values["scan.on_hit"] = "warn"
    cut(ctx)
    scan_mod.scan(ctx)
    assert read_artifact(ctx.w("edl.json"), "edl")["kept_sentences"] == [0]
    assert read_artifact(ctx.w("scan.json"), "scan")["hits"][0]["sentence"] == 0


def test_empty_scan_removes_exports(tmp_path):
    ctx = _drop_everything(tmp_path)
    assert not any(ctx.o(name).exists() for name in privacy.EXPORTS)


def test_scan_checks_final_pieces_with_stale_kept_ids(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values["cut.engine"] = "none"
    edl = build_edl(ctx)
    edl["kept_sentences"] = []
    edl["pieces"] = [dict(rush="main", src0=5.6, src1=6.4, out0=0.0, out1=0.8, f0=0, f1=24)]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    with pytest.raises(StageFailed, match="hit"):
        _scan_mode(ctx, "fail", "second")


def test_invalid_box_removes_exports_before_validation(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx)
    (tmp_path / "edits.json").write_text(json.dumps({"redact": [dict(rush="cam", t0=1, t1=2, x=0, y=0, w=0.5, h=0.5)]}))
    with pytest.raises(StageFailed, match="redact"):
        _scan_cut(ctx, "nomatch")
    assert not any(ctx.o(name).exists() for name in privacy.EXPORTS)


def test_invalid_box_schema_leaves_no_exports(tmp_path):
    from rushes.contract import RushesError

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    build_edl(ctx)
    (tmp_path / "edits.json").write_text(json.dumps({"redact": [{"rush": "main", "t0": 1, "t1": 2}]}))
    with pytest.raises(RushesError, match="redact"):
        _scan_cut(ctx, "nomatch")
    assert not any(ctx.o(name).exists() for name in privacy.EXPORTS)
