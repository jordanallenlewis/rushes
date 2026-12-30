"""Constrained decoding (#463): every structured call carries its JSON Schema through the provider's capability, a
refused constraint falls back to free text with the reason recorded, and a failed reply is re-asked with its rules."""

import json
import sys
import types

import jsonschema
import pytest

from rushes import llm
from rushes.artifacts import read_artifact
from rushes.stages.plan import plan
from tests.fake_llm import FakeLLM
from tests.test_plan_package_text import _ctx, _sentences

SCHEMA = {
    "type": "object",
    "required": ["topic", "n"],
    "properties": {"topic": {"type": "string"}, "n": {"type": "integer", "minimum": 1}},
}
GOOD = json.dumps({"topic": "Tracking temperature anomalies", "n": 2})


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    llm.reset_probes()
    f = FakeLLM([GOOD])
    yield f
    f.close()
    llm.reset_probes()


def _cfg(fake, **kw):
    return {"provider": "openai-compatible", "base_url": fake.url, **kw}


@pytest.mark.parametrize(
    ("provider", "want", "mode"),
    [
        ("openai-compatible", "auto", "json_schema"),
        ("openai-compatible", "grammar", "grammar"),
        ("openai-compatible", "tool", "tool"),
        ("openai", "auto", "json_schema"),
        ("openai", "grammar", "none"),  # api.openai.com has no llama.cpp grammar field
        ("anthropic", "auto", "tool"),
        ("anthropic", "json_schema", "none"),
        ("openai-compatible", "none", "none"),
        ("auto", "auto", "none"),  # resolved per call to the detected local server, which then picks
    ],
)
def test_mode_follows_the_provider_capability(provider, want, mode):
    got, why = llm.structured_mode({"provider": provider, "structured_output": want})
    assert got == mode and why


def test_json_schema_mode_sends_response_format(fake):
    ans = llm.ask_tiers(_cfg(fake), "s", "u", SCHEMA)
    (req,) = fake.completions
    rf = req["body"]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["schema"] == SCHEMA
    assert rf["json_schema"]["strict"] is False  # SCHEMA has open objects: strict mode would reject it
    assert ans.data["n"] == 2 and ans.attempts[0]["constraint"]["mode"] == "json_schema"
    assert ans.attempts[0]["tries"] == 1 and "json_schema" in ans.why


def test_grammar_mode_sends_llama_cpp_json_schema(fake):
    llm.ask_tiers(_cfg(fake, structured_output="grammar"), "s", "u", SCHEMA)
    body = fake.completions[0]["body"]
    assert body["json_schema"] == SCHEMA and "response_format" not in body


def test_tool_mode_reads_the_forced_tool_call(fake):
    call = {"type": "function", "function": {"name": llm.REPLY_TOOL, "arguments": GOOD}}
    fake.respond = lambda body: {"role": "assistant", "content": None, "tool_calls": [call]}
    ans = llm.ask_tiers(_cfg(fake, structured_output="tool"), "s", "u", SCHEMA)
    body = fake.completions[0]["body"]
    assert body["tools"][0]["function"]["parameters"] == SCHEMA
    assert body["tool_choice"]["function"]["name"] == llm.REPLY_TOOL
    assert ans.data == json.loads(GOOD)


def test_none_mode_and_free_text_calls_send_no_constraint(fake):
    llm.ask_tiers(_cfg(fake, structured_output="none"), "s", "u", SCHEMA)
    llm.Provider(_cfg(fake)).complete("s", "u")
    for r in fake.completions:
        assert not set(llm._CONSTRAINT_KEYS) & set(r["body"])


def test_refused_constraint_falls_back_to_free_text_once_and_says_why(fake):
    fake.refuse_schema = True
    ans = llm.ask_tiers(_cfg(fake), "s", "u", SCHEMA)
    assert [("response_format" in r["body"]) for r in fake.completions] == [True, False]
    c = ans.attempts[0]["constraint"]
    assert ans.data["n"] == 2 and c["mode"] == "none" and "HTTP 400" in c["why"] and "refused" in ans.why
    llm.ask_tiers(_cfg(fake), "s", "u", SCHEMA)  # remembered: no second refused request
    assert [("response_format" in r["body"]) for r in fake.completions] == [True, False, False]


def test_local_direction_never_retries_without_its_schema(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    base = llm.DEFAULT_LOCAL_URLS[0]
    sent = []

    def refuse(request, **kwargs):
        sent.append(json.loads(request.data))
        raise HTTPError(request.full_url, 400, "unsupported", {}, BytesIO(b"unsupported"))

    monkeypatch.setattr(llm._DIRECT, "open", refuse)
    monkeypatch.setattr(llm, "_REFUSED", {})
    provider = llm.Provider({"provider": "openai-compatible", "base_url": base, "direction": True})
    with pytest.raises(llm.LLMError):
        provider.complete("s", "u", SCHEMA)
    assert len(sent) == 1 and "response_format" in sent[0]
    llm._REFUSED[base, "json_schema"] = "unsupported"
    with pytest.raises(llm.LLMError):
        provider.complete("s", "u", SCHEMA)
    assert len(sent) == 1


def test_anthropic_uses_a_forced_tool_schema(monkeypatch, cleared):
    seen = {}

    class Messages:
        def create(self, **kw):
            seen.update(kw)
            block = types.SimpleNamespace(type="tool_use", name=llm.REPLY_TOOL, input=json.loads(GOOD))
            return types.SimpleNamespace(stop_reason="tool_use", content=[block])

    class Client:
        def __init__(self, **_kw):
            self.messages = Messages()

    mod = types.SimpleNamespace(Anthropic=Client, APIError=Exception)
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    p = llm.Provider({"provider": "anthropic", "model": "m"})
    assert llm.ask_json(p, "s", "u", SCHEMA) == json.loads(GOOD)
    assert seen["tools"][0]["input_schema"] == SCHEMA and seen["tool_choice"] == {"type": "tool", "name": "reply"}
    assert p.constraint["mode"] == "tool"


def test_a_cut_off_tool_reply_is_retried_even_if_it_parses(monkeypatch, cleared):
    attempts = []

    def answer(**kw):
        attempts.append(kw["messages"][0]["content"])
        reason = "max_tokens" if len(attempts) == 1 else "tool_use"
        block = types.SimpleNamespace(type="tool_use", name=llm.REPLY_TOOL, input={"decisions": []})
        return types.SimpleNamespace(stop_reason=reason, content=[block])

    messages = types.SimpleNamespace(create=answer)
    client = lambda **kw: types.SimpleNamespace(messages=messages)
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=client, APIError=Exception))
    provider = llm.Provider({"provider": "anthropic", "model": "demo", "direction": True})
    llm.ask_json(provider, "s", "u", {"type": "object"})
    assert len(attempts) == 2 and "long" in attempts[1]


def test_retry_shows_the_previous_reply_and_every_failed_rule(fake):
    bad = json.dumps({"topic": 7, "n": 0})
    fake.replies = [bad, GOOD]
    ans = llm.ask_tiers(_cfg(fake), "s", "u", SCHEMA)
    assert ans.data["n"] == 2 and ans.attempts[0]["tries"] == 2
    retry = fake.completions[1]["body"]["messages"][-1]["content"]
    assert bad in retry and "at n: 0 is less than the minimum of 1" in retry and "at topic: 7 is not of type" in retry


@pytest.mark.parametrize("kind", ["no tier", "down", "rejected", "refused then rejected"])
def test_every_fallback_to_rules_records_a_reason(fake, kind):
    """A fallback without a reason is a bug: the stage record's "why" must say what happened."""
    cfg = _cfg(fake)
    if kind == "no tier":
        cfg = {"provider": "none"}
    elif kind == "down":
        fake.close()
    else:
        fake.replies = ['{"topic": "x"}']
        fake.refuse_schema = kind.startswith("refused")
    ans = llm.ask_tiers(cfg, "s", "u", SCHEMA)
    rec = ans.record()
    assert ans.data is None and rec["tier"] == "rules" and rec["why"].strip()
    assert all(a.get("error") for a in rec["attempts"])
    if kind.startswith("refused"):
        assert "HTTP 400" in rec["attempts"][0]["constraint"]["why"]


def test_strict_only_for_closed_schemas():
    closed = {"type": "object", "additionalProperties": False, "required": ["a"], "properties": {"a": {"type": "string"}}}
    assert llm._strict_ok(closed) and not llm._strict_ok(SCHEMA)


# --------------------------------------------------------------------------------- acceptance (DESIGN P0.10, #463)
# Replies a small local model gave the plan stage for the six-sentence fixture, in the order it ranks them. Unconstrained
# it emits the first; under a schema, token masking leaves only what the schema allows, so it emits the first one that
# validates. The shapes are the failures seen on real runs: too few chapters (the 67 s interview), a sentence id that
# does not exist, prose around cut-off JSON, and chapters out of order (a rule no schema carries; the retry fixes it).
def _ch(*ids):
    titles = ["Temperature anomalies explained", "Comparing two weather stations", "Filling gaps in the record"]
    return {
        "topic": "How stations track temperature anomalies",
        "chapters": [{"id": i, "title": titles[k]} for k, i in enumerate(ids)],
    }


GOOD_PLAN = json.dumps(_ch(0, 2, 4))
SHAPES = {
    "good": [GOOD_PLAN],
    "few": [json.dumps(_ch(0)), GOOD_PLAN],
    "bad_id": [json.dumps(_ch(0, 2, 9)), GOOD_PLAN],
    "prose": ['Sure! Here is the plan: {"topic": "How stations track", "chapters": [{"id": 0, "title": "Tem', GOOD_PLAN],
    "order": [json.dumps(_ch(4, 2, 0)), GOOD_PLAN],
}
# 20-call cycle: 7 schema-level failures (35 %) and 1 rule-level one
CYCLE = ["few", "good", "bad_id", "good", "prose", "good", "good", "few", "order", "good",
         "bad_id", "good", "good", "prose", "good", "few", "good", "good", "good", "good"]  # fmt: skip


class SmallModel:
    def __init__(self):
        self.calls = 0
        self.first_try_invalid = 0

    def __call__(self, body):
        prompt = body["messages"][-1]["content"]
        if "previous reply was rejected" in prompt:
            return GOOD_PLAN  # the failed rules were fed back
        ranked = SHAPES[CYCLE[self.calls % len(CYCLE)]]
        self.calls += 1
        schema = (body.get("response_format") or {}).get("json_schema", {}).get("schema") or body.get("json_schema")
        if schema is None:
            return ranked[0]
        for reply in ranked:
            try:
                jsonschema.validate(json.loads(reply), schema)
                return reply
            except (ValueError, jsonschema.ValidationError):
                continue
        raise AssertionError("no reply fits the schema")


@pytest.mark.parametrize("mode", ["none", "json_schema", "grammar"])
def test_small_model_parses_every_plan_call_when_constrained(tmp_path, fake, mode):
    model = SmallModel()
    fake.respond = model
    sources, first_try_ok = [], 0
    for i in range(50):
        ctx = _ctx(tmp_path, f"t{i}", **{"llm.base_url": fake.url, "llm.local_urls": [], "llm.structured_output": mode})
        ctx.profile.values["llm.provider"] = "openai-compatible"
        _sentences(ctx)
        plan(ctx)
        p = read_artifact(ctx.w("plan.json"), "plan")
        sources.append(p["source"])
        first_try_ok += p["source"] == "llm" and p["text_tier"]["attempts"][-1].get("tries") == 1
        if p["source"] == "llm":
            assert p["text_tier"]["attempts"][-1]["constraint"]["mode"] == mode
        else:
            assert p["text_tier"]["why"].strip()
    if mode == "none":
        # unconstrained, the small model fails validation on the first try for >= 30 % of calls
        assert (50 - first_try_ok) / 50 >= 0.30
    else:
        assert sources == ["llm"] * 50  # 100 % parse
        assert first_try_ok >= 47  # only the out-of-order replies need the retry with the failed rules
