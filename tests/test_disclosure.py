"""INV-54: no transcript text leaves the machine (a hosted model, or an endpoint off loopback) before local discovery
has covered it, and never when it holds a secret or a prohibited span. Fake providers count outbound calls."""

from __future__ import annotations

import json

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import llm, privacy
from rushes.artifacts import write_artifact
from tests.fake_llm import FakeLLM

SCHEMA = {"type": "object", "required": ["topic"], "properties": {"topic": {"type": "string"}}}
REPLY = json.dumps({"topic": "a clean topic"})
SECRET = "AKIA" + "ABCDEFGHIJKLMNOP"  # split so secret scanners do not flag the fixture


@pytest.fixture
def fake():
    f = FakeLLM([REPLY] * 200)
    yield f
    f.close()


@pytest.fixture
def remote(monkeypatch, fake):
    """The fake server as if it were another machine: not on loopback, so a call to it is a disclosure."""
    monkeypatch.setattr(llm, "is_loopback", lambda url: not url.startswith(fake.url))
    return {"provider": "openai-compatible", "base_url": fake.url, "model": "m"}


def _posts(fake) -> int:
    return sum(r["method"] == "POST" for r in fake.requests)


def _take(ctx_factory, texts, **values):
    ctx = ctx_factory(**values)
    ctx.work.mkdir(parents=True, exist_ok=True)
    sents = [{"id": i, "t0": 2.0 * i, "t1": 2.0 * i + 1.5, "text": t} for i, t in enumerate(texts)]
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    return ctx


def test_a_secret_in_the_transcript_means_zero_outbound_calls(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, ["hello there", f"the key is {SECRET}"])
    with privacy.bound(ctx), pytest.raises(llm.LLMError, match="refused"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_a_covered_clean_transcript_may_be_sent(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, ["hello there", "a clean sentence"])
    with privacy.bound(ctx):
        assert llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)["topic"]
    assert _posts(fake) == 1


def test_no_transcript_yet_is_unchecked_and_refused(ctx_factory, fake, remote):
    ctx = ctx_factory()
    with privacy.bound(ctx), pytest.raises(llm.LLMError, match="unchecked"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_a_prohibited_span_is_refused(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, ["hello there", "a clean sentence"])
    ctx.w("scan.json").write_text(json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[1.0, 2.0, "redact"]]}))
    with privacy.bound(ctx), pytest.raises(llm.LLMError, match="prohibited"):
        llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
    assert _posts(fake) == 0


def test_a_loopback_model_is_not_a_disclosure(ctx_factory, fake):
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    with privacy.bound(ctx):
        llm.ask_json(llm.Provider({"provider": "openai-compatible", "base_url": fake.url}), "s", "u", SCHEMA)
    assert _posts(fake) == 1


def test_the_tiers_skip_a_refused_tier_without_a_call(ctx_factory, fake, remote):
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    with privacy.bound(ctx):
        ans = llm.ask_tiers(remote, "s", "u", SCHEMA)
    assert ans.data is None and "refused" in ans.attempts[0]["error"] and _posts(fake) == 0


def test_the_refusal_names_no_secret(ctx_factory):
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    why = privacy.refusal("api_model", ctx)
    assert why and SECRET not in why and "sentence 0" in why


def test_the_coverage_record_names_its_source_detector_and_policy(ctx_factory):
    ctx = _take(ctx_factory, ["hello there"], **{"scan.words": ["nope"]})
    rec = privacy.transcript_coverage(ctx)
    assert rec["state"] == "complete" and rec["modality"] == "transcript" and rec["member"] == "main"
    assert rec["interval"] == [0.0, 1.5] and rec["detector"].startswith("rushes.scan")
    assert rec["source"] and rec["policy"] and rec["hits"] == []


def test_every_stage_runs_bound_to_its_run(ctx_factory, monkeypatch):
    from rushes import pipeline

    ctx = ctx_factory()
    seen = []
    st = pipeline.Stage("probe", lambda c: seen.append(privacy.current()), [], [], [], "probe")
    monkeypatch.setitem(pipeline.REGISTRY, "probe", st)
    pipeline._run_stage(ctx, st, True, None)
    assert seen == [ctx] and privacy.current() is None


def test_the_codex_cli_tier_is_refused_without_running(ctx_factory, monkeypatch):
    from rushes.thumbs import creative

    ran = []
    real = creative.shutil.which
    monkeypatch.setattr(
        creative.shutil, "which", lambda name, *a, **k: "/usr/bin/codex" if name == "codex" else real(name, *a, **k)
    )
    monkeypatch.setattr(creative.subprocess, "run", lambda *a, **k: ran.append(a))
    ctx = _take(ctx_factory, [f"the key is {SECRET}"])
    with privacy.bound(ctx):
        brief, attempts = creative._ask_codex("s", "u", None, 5.0)
    assert brief is None and "refused" in attempts[0]["error"] and ran == []


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
@given(
    st.lists(
        st.sampled_from(["a clean line", "we ship today", f"key {SECRET}", "mail me at a@b.example"]), min_size=1, max_size=6
    )
)
def test_a_model_off_loopback_is_called_only_for_a_clean_covered_transcript(ctx_factory, fake, remote, texts):
    """INV-54 (and INV-44's model-context read path): outbound calls happen exactly when discovery finds nothing."""
    llm.reset_probes()
    before = _posts(fake)
    ctx = _take(ctx_factory, texts)
    privacy._COVERAGE.clear()
    clean = all(t in ("a clean line", "we ship today") for t in texts)
    with privacy.bound(ctx):
        try:
            llm.ask_json(llm.Provider(remote), "s", "u", SCHEMA)
        except llm.LLMError:
            assert not clean
    assert _posts(fake) - before == (1 if clean else 0)


def test_the_scan_writes_a_coverage_record_per_member_and_modality(ctx_factory):
    from rushes.artifacts import read_artifact
    from rushes.stages import scan as scan_mod

    from .test_redact import make_scan_inputs

    ctx = ctx_factory(**{"scan.ocr": False, "scan.secrets": True, "scan.pii": True})
    make_scan_inputs(ctx)
    scan_mod.scan(ctx)
    recs = read_artifact(ctx.w("scan.json"), "scan")["coverage"]["records"]
    assert [(r["member"], r["modality"], r["state"]) for r in recs] == [
        ("main", "transcript", "complete"),
        ("main", "ocr", "off"),
    ]
    assert all({"source", "interval", "detector", "policy"} <= set(r) for r in recs)
