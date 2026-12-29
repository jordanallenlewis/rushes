"""Reply cache and replay (rushes.reply_cache): keys, fingerprints, record / replay / strict, atomic writes."""

from __future__ import annotations

import hashlib
import itertools
import json
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import llm, reply_cache
from rushes.contract import RushesError
from rushes.reply_cache import ReplyStore, fingerprint, request_key, using

SCHEMA = {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]}
LOCAL = {"provider": "openai-compatible", "base_url": "http://127.0.0.1:9/v1", "model": "local", "max_tokens": 900}

json_val = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda c: st.lists(c, max_size=3) | st.dictionaries(st.text(max_size=5), c, max_size=3),
    max_leaves=10,
)


@settings(max_examples=200, derandomize=True)
@given(req=st.dictionaries(st.text(max_size=6), json_val, min_size=1, max_size=5), fp=st.text(min_size=1, max_size=10))
def test_key_is_stable_under_dict_order_and_changes_with_request_or_model(req: dict, fp: str) -> None:
    reordered = dict(reversed(list(req.items())))
    assert request_key("ask_json", fp, req) == request_key("ask_json", fp, reordered)
    assert request_key("ask_json", fp, req) != request_key("ask_json", fp + "x", req)
    k = next(iter(req))
    assert request_key("ask_json", fp, req) != request_key("ask_json", fp, {**req, k: ["changed", req[k]]})
    assert request_key("ask_json", fp, req) != request_key("ask_tiers", fp, req)


def test_the_output_constraint_is_part_of_the_key() -> None:
    assert reply_cache._constraint(LOCAL) != reply_cache._constraint({**LOCAL, "structured_output": "none"}) == "none"


def test_where_the_model_runs_is_not_part_of_the_request() -> None:
    a = reply_cache.request_params({**LOCAL, "timeout": 30, "detect_timeout": 0.2})
    b = reply_cache.request_params({**LOCAL, "base_url": "http://127.0.0.1:8080/v1", "timeout": 300})
    assert a == b == {"max_tokens": 900}


class Model:
    """A provider whose every reply differs (a sampling model): replay is the only way two runs agree."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.calls = itertools.count()

    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        return json.dumps({"topic": f"topic {next(self.calls)}"})


class Down(Model):
    def complete(self, system: str, user: str, schema: dict | None = None) -> str:
        raise AssertionError("the model was asked during a replay hit")


@pytest.fixture(autouse=True)
def no_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reply_cache, "_props", lambda base, timeout: None)


def test_record_then_replay_answers_without_the_model(tmp_path: Path) -> None:
    root = tmp_path / "reply-cache"
    with using(ReplyStore(root)):
        first = llm.ask_json(Model(LOCAL), "sys", "transcript", SCHEMA)
    replays = []
    for _ in range(2):
        store = ReplyStore(root, "replay")
        with using(store):
            replays.append(llm.ask_json(Down(LOCAL), "sys", "transcript", SCHEMA))
        assert store.summary() == {"mode": "replay", "hits": 1, "misses": 0, "recorded": 0}
    assert replays == [first, first]


def test_replay_miss_asks_the_model_and_records_it(tmp_path: Path) -> None:
    store = ReplyStore(tmp_path, "replay")
    with using(store):
        got = llm.ask_json(Model(LOCAL), "sys", "new transcript", SCHEMA)
    assert store.summary()["misses"] == 1 and store.summary()["recorded"] == 1
    with using(ReplyStore(tmp_path, "strict")):
        assert llm.ask_json(Down(LOCAL), "sys", "new transcript", SCHEMA) == got
        with pytest.raises(RushesError, match="replay=strict"):
            llm.ask_json(Down(LOCAL), "sys", "never recorded", SCHEMA)


def test_a_reply_that_no_longer_validates_is_a_miss(tmp_path: Path) -> None:
    with using(ReplyStore(tmp_path)):
        llm.ask_json(Model(LOCAL), "sys", "t", SCHEMA)
    with using(ReplyStore(tmp_path, "strict")), pytest.raises(RushesError):
        llm.ask_json(Down(LOCAL), "sys", "t", SCHEMA, check=lambda d: ["topic rejected by the current check"])
    for entry in tmp_path.rglob("*.json"):
        entry.write_text("{not json")  # a corrupt entry is a miss too
    with using(ReplyStore(tmp_path, "strict")), pytest.raises(RushesError):
        llm.ask_json(Down(LOCAL), "sys", "t", SCHEMA)


def test_a_different_model_or_param_misses(tmp_path: Path) -> None:
    with using(ReplyStore(tmp_path)):
        llm.ask_json(Model(LOCAL), "sys", "t", SCHEMA)
    for cfg in ({**LOCAL, "model": "other"}, {**LOCAL, "max_tokens": 901}, {**LOCAL, "structured_output": "none"}):
        with using(ReplyStore(tmp_path, "strict")), pytest.raises(RushesError):
            llm.ask_json(Down(cfg), "sys", "t", SCHEMA)


def test_no_store_or_no_model_goes_straight_through(tmp_path: Path) -> None:
    assert llm.ask_json(Model(LOCAL), "s", "u", SCHEMA) == {"topic": "topic 0"}
    with using(ReplyStore(tmp_path, "strict")), pytest.raises(llm.LLMError):
        llm.ask_json(llm.Provider({"provider": "none"}), "s", "u", SCHEMA)  # no model: never a replay miss


def test_ask_tiers_replays_the_recorded_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = itertools.count()
    monkeypatch.setattr(llm, "probe", lambda url, timeout, strict, wake=0: (True, "local"))
    monkeypatch.setattr(llm.Provider, "complete", lambda self, s, u, schema=None: json.dumps({"topic": f"t{next(calls)}"}))
    with using(ReplyStore(tmp_path)):
        rec = llm.ask_tiers(LOCAL, "sys", "transcript", SCHEMA, label="plan")
    assert rec.data == {"topic": "t0"} and rec.tier == "local"

    def down(*a: object) -> str:
        raise AssertionError("asked the model on a hit")

    monkeypatch.setattr(llm.Provider, "complete", down)
    monkeypatch.setattr(llm, "probe", lambda url, timeout, strict, wake=0: (False, None))
    for _ in range(2):
        with using(ReplyStore(tmp_path, "strict")):
            got = llm.ask_tiers(LOCAL, "sys", "transcript", SCHEMA, label="plan")
        assert (got.data, got.tier, got.why, got.attempts, got.model) == (rec.data, rec.tier, rec.why, rec.attempts, rec.model)
    with using(ReplyStore(tmp_path, "strict")), pytest.raises(RushesError):
        llm.ask_tiers(LOCAL, "sys", "transcript", SCHEMA, label="plan", prefer_hosted=True)


def test_ask_tiers_records_once_not_per_inner_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm, "probe", lambda url, timeout, strict, wake=0: (True, "local"))
    monkeypatch.setattr(llm.Provider, "complete", lambda self, s, u, schema=None: json.dumps({"topic": "x"}))
    store = ReplyStore(tmp_path, "replay")
    with using(store):
        llm.ask_tiers(LOCAL, "sys", "u", SCHEMA)
    assert store.summary() == {"mode": "replay", "hits": 0, "misses": 1, "recorded": 1}


def test_local_fingerprint_is_the_gguf_sha256(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gguf = tmp_path / "model.gguf"
    gguf.write_bytes(b"GGUF weights v1")
    monkeypatch.setattr(reply_cache, "_props", lambda base, timeout: {"model_path": str(gguf)})
    store = ReplyStore(tmp_path / "cache")
    assert fingerprint(LOCAL, store) == "gguf-sha256:" + hashlib.sha256(b"GGUF weights v1").hexdigest()
    gguf.write_bytes(b"GGUF weights v2 (swapped behind the same alias)")
    v2 = fingerprint(LOCAL, store)
    assert v2 == "gguf-sha256:" + hashlib.sha256(gguf.read_bytes()).hexdigest()
    # the server is down: the model it served last (offline replay of a recorded run)
    monkeypatch.setattr(reply_cache, "_props", lambda base, timeout: None)
    assert fingerprint(LOCAL, ReplyStore(tmp_path / "cache")) == v2
    # a remote server's file is not on this machine: its file name
    monkeypatch.setattr(reply_cache, "_props", lambda base, timeout: {"model_path": "/models/qwen3-8b-q4_k_m.gguf"})
    remote = {**LOCAL, "base_url": "http://192.0.2.7:8080/v1"}
    assert fingerprint(remote, store) == "gguf:qwen3-8b-q4_k_m.gguf"


def test_hosted_fingerprint_is_model_id_and_date(tmp_path: Path) -> None:
    store = ReplyStore(tmp_path)
    assert fingerprint({"provider": "openai", "model": "gpt-4o-2024-08-06"}, store) == "openai:gpt-4o-2024-08-06@20240806"
    assert fingerprint({"provider": "anthropic", "model": "claude-x"}, store) == "anthropic:claude-x@undated"


def test_parallel_writers_leave_one_valid_entry(tmp_path: Path) -> None:
    """On Windows a file being replaced cannot be opened, and one being read cannot be replaced, for a moment."""
    store = ReplyStore(tmp_path)
    key = request_key("ask_json", "fp", {"u": 1})
    errors: list[BaseException] = []

    def write(i: int) -> None:
        try:
            for _ in range(20):
                store.put(key, "ask_json", "fp", {"u": 1}, {"data": {"topic": "same"}})
                assert store.get(key) == {"data": {"topic": "same"}}
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == [f"{key}.json"]


def test_each_stage_runs_with_the_runs_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rushes import pipeline

    seen = []
    monkeypatch.setattr(pipeline, "_run_stage", lambda ctx, st, force, lane: seen.append(reply_cache.active()) or True)
    store = ReplyStore(tmp_path, "replay")

    class Ctx:
        outdir = tmp_path
        _shared = {"reply_cache": store}

    class Stage:
        name = "plan"

    assert pipeline.run_stage(Ctx(), Stage())  # type: ignore[arg-type]
    assert seen == [store] and reply_cache.active() is None


def test_replay_is_for_the_full_tier(tmp_path: Path) -> None:
    from rushes.cli import main

    assert main(["run", str(tmp_path), "--tier", "draft", "--replay"]) == 2


def test_two_replays_of_a_take_make_the_same_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The acceptance: a sampling model answers differently each time; replays write identical plan.json bytes, also
    once the server is gone."""
    from rushes.artifacts import read_artifact
    from rushes.stages.plan import plan
    from tests.fake_llm import FakeLLM
    from tests.test_plan_package_text import _ctx, _sentences

    monkeypatch.undo()  # the real /props probe: the fake server has none, so the fingerprint is its model id
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    llm.reset_probes()
    fake = FakeLLM()

    def answer(topic: str) -> str:
        chapters = [
            {"id": 0, "title": "Intro"},
            {"id": 2, "title": "Why stations disagree"},
            {"id": 4, "title": "Averaging the anomalies"},
        ]
        return json.dumps({"topic": topic, "chapters": chapters})

    ctx = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": []})
    _sentences(ctx)
    root = ctx.work / "reply-cache"
    try:
        fake.replies = [answer("How stations track temperature anomalies")]
        with using(ReplyStore(root)):
            plan(ctx)
        recorded = ctx.w("plan.json").read_bytes()
        fake.replies = [answer("Why weather stations disagree on temperature")]
        runs = []
        for mode in ("replay", "replay"):
            with using(ReplyStore(root, mode)):
                plan(ctx)
            runs.append(ctx.w("plan.json").read_bytes())
    finally:
        fake.close()
        llm.reset_probes()
    with using(ReplyStore(root, "strict")):
        plan(ctx)
    runs.append(ctx.w("plan.json").read_bytes())
    assert runs == [recorded] * 3
    assert read_artifact(ctx.w("plan.json"), "plan")["topic"] == "How stations track temperature anomalies"
