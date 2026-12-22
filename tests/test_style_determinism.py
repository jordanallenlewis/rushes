"""Locks, seeds and recorded AI choices for a reproducible house style (#395)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from rushes import llm, style_match
from rushes import profiles as P
from rushes.feedback import model_keys
from rushes.review_pack import pack
from tests.fake_llm import FakeLLM

SCHEMA = {"type": "object", "required": ["topic"], "properties": {"topic": {"type": "string"}}}
PACK_SCHEMA = Path(__file__).resolve().parents[1] / "src" / "rushes" / "data" / "schema" / "artifacts" / "review_pack.json"


@pytest.fixture
def fake():
    f = FakeLLM([json.dumps({"topic": "three good words"})])
    yield f
    f.close()


def test_seed_goes_with_every_request_and_the_choice_is_recorded(fake):
    cfg = {"provider": "openai-compatible", "base_url": fake.url, "model": "m", "seed": 7}
    ans = llm.ask_tiers(cfg, "sys", "user", SCHEMA)
    body = next(r["body"] for r in fake.requests if r["method"] == "POST")
    assert body["seed"] == 7
    rec = ans.record()
    assert rec["chosen_by"] == "model" and rec["provider"] == "openai-compatible" and rec["seed"] == 7
    assert rec["model"] == "m" and rec["prompt"] == llm.prompt_digest("sys", "user", SCHEMA)
    assert "provider_version" not in rec  # only a program's answer has one
    assert llm.choice_of(rec) == {k: rec[k] for k in llm.CHOICE_KEYS if k in rec}


def test_rules_result_records_no_model_choice():
    ans = llm.ask_tiers({"provider": "none"}, "s", "u", SCHEMA)
    assert "chosen_by" not in ans.record() and llm.choice_of(ans.record()) == {}


def test_prompt_digest_is_stable_and_tells_prompts_apart():
    assert llm.prompt_digest("a", "b", SCHEMA) == llm.prompt_digest("a", "b", SCHEMA)
    assert llm.prompt_digest("a", "b", SCHEMA) != llm.prompt_digest("a", "c", SCHEMA)
    assert len(llm.prompt_digest("a", "b")) == 16


def test_base_profile_seeds_by_default():
    assert P.load("talking-head").get("llm.seed") == 0


def test_style_choose_limits_the_keys_a_model_may_set_and_locks_win(tmp_path):
    (tmp_path / "mine.toml").write_text(
        'extends = "talking-head"\nlocks = ["captions.size"]\n[style]\nchoose = ["captions.size", "cut.max_pause"]\n'
    )
    prof = P.load("mine", [str(tmp_path)])
    assert model_keys(prof) == ["cut.max_pause"]
    everything = model_keys(P.load("talking-head"))
    assert "captions.size" in everything and len(everything) > 10  # empty choose: every key a take may set


def _edl():
    sents = [{"id": 0, "w0": 0, "w1": 1, "t0": 1.0, "t1": 2.0, "text": "a b."}]
    from tests.test_review_pack import make_pieces

    edl = {"fps": 30.0, "pieces": make_pieces(sents, [0], 30.0, 4.0), "kept_sentences": [0]}
    return edl | {"chapters": [{"t": 0, "title": "Intro", "id": 0}]}, sents


def test_model_chapters_are_marked_chosen_by_model_in_the_review_pack():
    edl, sents = _edl()
    plan = [{"id": 0, "title": "Intro"}]
    llm_pack = pack(edl, sentences=sents, plan=plan, plan_source="llm")
    rules_pack = pack(edl, sentences=sents, plan=plan, plan_source="rules")
    assert llm_pack["chapters"][0]["chosen_by"] == "model" and "chosen_by" not in rules_pack["chapters"][0]
    assert llm_pack["chapters"][0]["rev"] == rules_pack["chapters"][0]["rev"]  # who chose is not a change
    item = json.loads(PACK_SCHEMA.read_text())["properties"]["chapters"]["items"]
    jsonschema.validate(llm_pack["chapters"][0], item)


def test_stability_of_two_runs():
    a = {"score": 90.0, "measured": {"cuts_per_min": 8.0, "zooms_per_min": None}}
    b = {"score": 93.5, "measured": {"cuts_per_min": 8.5, "zooms_per_min": 2.0}}
    st = style_match.stability(a, b)
    assert st == {"scores": [90.0, 93.5], "delta": 3.5, "tolerance": 5.0, "stable": True, "metrics": {"cuts_per_min": 0.5}}
    assert style_match.stability(a, {"score": 80.0})["stable"] is False
    assert style_match.stability(a, {"score": None})["stable"] is None
    assert "stability: 90 vs 93.5, 3.5 points apart (stable" in style_match.text_report(
        {"targets": [{"metric": "cuts_per_min", "value": 8, "tolerance": 1, "measured": 8, "direction": None}], "score": 90}
        | {"stability": st}
    )


def test_style_match_cli_compares_two_runs(tmp_path, capsys):
    from rushes.cli import main
    from tests.test_style_match import _run_with_edl

    take = tmp_path / "take"
    take.mkdir()
    _run_with_edl(tmp_path / "run1")
    _run_with_edl(tmp_path / "run2")
    target = "style.targets={cuts_per_min = {value = 1.5, tolerance = 0.1}}"
    args = ["style-match", str(take), "--out", str(tmp_path / "run1"), "--compare", str(tmp_path / "run2")]
    assert main([*args, "--json", "--set", target]) == 0
    st = json.loads(capsys.readouterr().out)["data"]["stability"]
    assert st["stable"] is True and st["delta"] == 0.0 and st["compare"].endswith("review.json")


def test_an_agent_set_on_a_locked_key_is_blocked_by_lock(tmp_path, monkeypatch):
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\nlocks = ["captions.size"]\n')
    assert P.load("mine", [str(tmp_path)], overrides=["captions.size=0.1"]).get("captions.size") == 0.1  # the user's own
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(P.ProfileError, match=r"blocked_by_lock: captions\.size"):
        P.load("mine", [str(tmp_path)], overrides=["captions.size=0.1"])
    assert P.load("mine", [str(tmp_path)], overrides=["cut.max_pause=0.5"]).get("cut.max_pause") == 0.5


def _retakes_ctx(ctx_factory, url):
    from rushes.artifacts import write_artifact

    llm_cfg = {"llm.provider": "openai-compatible", "llm.base_url": url, "llm.model": "m", "llm.seed": 3}
    ctx = ctx_factory(**{"retakes.enabled": True, "retakes.llm": True, "retakes.script": ""}, **llm_cfg)
    sents = [
        {"id": 0, "w0": 0, "w1": 2, "t0": 0.0, "t1": 1.0, "text": "This is the point."},
        {"id": 1, "w0": 3, "w1": 5, "t0": 1.5, "t1": 2.5, "text": "Anyway my cat is lovely."},
    ]
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    ctx.stage = "retakes"
    return ctx


def test_retake_labels_a_model_added_are_recorded_with_the_choice(ctx_factory, monkeypatch):
    from rushes.stages.retakes import retakes

    f = FakeLLM([json.dumps({"1": ["tangent"]})])
    try:
        ctx = _retakes_ctx(ctx_factory, f.url)
        seen = []
        monkeypatch.setattr(ctx.events, "decided", lambda msg, why, **kw: seen.append((msg, why, kw)))
        retakes(ctx)
    finally:
        f.close()
    doc = json.loads(ctx.w("flags.json").read_text())
    assert doc["flags"]["1"] == ["tangent"] and doc["model"] == {"1": ["tangent"]}
    (_msg, _why, kw), *_ = [s for s in seen if s[0].startswith("retake labels")]
    chosen = kw["chosen"]
    assert chosen["labels"] == {"1": ["tangent"]} and chosen["chosen_by"] == "model"
    assert chosen["provider"] == "openai-compatible" and chosen["model"] == "m" and chosen["seed"] == 3
    assert len(chosen["prompt"]) == 16


def test_retakes_without_a_model_record_no_model_labels(ctx_factory):
    from rushes.stages.retakes import retakes

    ctx = _retakes_ctx(ctx_factory, "http://127.0.0.1:9/v1")
    ctx.profile.values["retakes.llm"] = False
    retakes(ctx)
    assert "model" not in json.loads(ctx.w("flags.json").read_text())


def test_sentences_a_model_cut_are_marked_chosen_by_model_in_the_review_pack():
    from tests.test_review_pack import make_pieces

    sents = [
        {"id": 0, "w0": 0, "w1": 1, "t0": 1.0, "t1": 2.0, "text": "a b."},
        {"id": 1, "w0": 2, "w1": 3, "t0": 3.0, "t1": 4.0, "text": "c d."},
        {"id": 2, "w0": 4, "w1": 5, "t0": 5.0, "t1": 6.0, "text": "uh um."},
    ]
    edl = {"fps": 30.0, "pieces": make_pieces(sents, [0], 30.0, 8.0), "kept_sentences": [0]}
    flags = {"1": ["tangent"], "2": ["filler"]}
    p = pack(edl, sentences=sents, flags=flags, model_flags={"1": ["tangent"]})
    by_sid = {e["sid"]: e for e in p["removed"]}
    assert by_sid[1]["chosen_by"] == "model" and "chosen_by" not in by_sid[2]
    assert by_sid[1]["rev"] == pack(edl, sentences=sents, flags=flags)["removed"][0]["rev"]  # who chose is not a change
    item = json.loads(PACK_SCHEMA.read_text())["properties"]["removed"]["items"]
    jsonschema.validate(by_sid[1], item)
