"""Scan drops are prohibited: persisted in work/scan.json and applied after every user keep, so a keep cannot bring a
sentence with a secret back, and a cut re-run keeps them out (INV-49: privacy drops survive user keeps)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import privacy
from rushes.artifacts import read_artifact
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
