"""A job with editing skills never runs without them: the next allowed service, smaller parts, or a plain stop (#870)."""

from __future__ import annotations

import json
import re
from io import BytesIO
from types import SimpleNamespace

import pytest

from rushes import copilot, disclosure, draft_review, feedback, job_report, llm, roles, skill_guides
from rushes.artifacts import read_artifact, write_artifact
from tests.test_plan_package_text import _ctx, _sentences

LOCAL = {"provider": "openai-compatible", "base_url": "http://127.0.0.1/v1", "model": "demo", "max_tokens": 200}
ROUTED = {**LOCAL, "routing": "local", "frames": True, "pins": ["review=auto"]}
SCHEMA = {"type": "object"}


class Server:
    """A local model that reads ``room`` characters beside the skills; what it is sent is kept in ``sent``."""

    def __init__(self, monkeypatch, room, answer):
        self.sent, self.answer = [], answer
        monkeypatch.setattr(llm._DIRECT, "open", self.open)
        monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
        monkeypatch.setattr(skill_guides, "context", lambda cfg: 100_000)
        monkeypatch.setattr(skill_guides, "_tokens", self.tokens)
        self.room = room

    def tokens(self, cfg, text):
        blocks = [b for form in ("full", "short") if (b := skill_guides.guidance(cfg["job"], form)[0]) in text]
        if not blocks:
            return 10**6
        return 10**6 if blocks[0] == skill_guides.guidance(cfg["job"], "full")[0] or len(text) - len(blocks[0]) > self.room else 1

    def open(self, req, **kw):
        system, user = (m["content"] for m in json.loads(req.data)["messages"])
        user = user if isinstance(user, str) else "".join(p.get("text", "") for p in user)
        self.sent.append((system, user))
        content = self.answer(user)
        return BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(content)}}]}).encode())


def _guided(server, job, least=2):
    """At least ``least`` requests went out, and each has the whole block of the job's skills."""
    block = skill_guides.guidance(job)[0]
    assert len(server.sent) >= least
    assert all(system.endswith(block) for system, _ in server.sent)


# ------------------------------------------------------------------------------------------- long takes, read in parts
def test_ideas_in_parts(monkeypatch):
    kept = [{"id": i, "text": f"sentence {i} " + "word " * 40} for i in range(40)]

    def answer(user):
        rows = json.loads(user)
        return {"ideas": [{"id": int(next(iter(rows))), "kind": "broll", "idea": "a boat"}]}

    server = Server(monkeypatch, 5000, answer)
    ideas = roles.ideas(ROUTED, kept)["ideas"]
    _guided(server, "ideas")
    assert {int(k) for _, user in server.sent for k in json.loads(user)} == set(range(40))  # no sentence is left out
    assert 2 <= len(ideas) <= roles.IDEAS_MOST


def test_shorts_in_parts(monkeypatch):
    windows = [{"n": i, "text": f"clip {i} " + "word " * 200} for i in range(16)]
    server = Server(
        monkeypatch, 5000, lambda user: {"index": next((i for i, t in enumerate(json.loads(user)) if "clip 13 " in t), 0)}
    )
    assert roles.pick(ROUTED, windows)[0]["n"] == 13
    _guided(server, "shorts", 5)


def _long(ctx):
    return _sentences(
        ctx, [f"The old boat number {i} was mended by hand in the harbour. " + "It took days. " * 25 for i in range(60)]
    )


def _stage_ctx(tmp_path, **values):
    return _ctx(tmp_path, **{"llm." + k: v for k, v in ROUTED.items()} | {"llm.pins": ["ideas=off"]} | values)


def test_plan_in_parts(tmp_path, monkeypatch):
    from rushes.stages.plan import plan

    ctx = _stage_ctx(tmp_path)
    _long(ctx)

    def answer(user):
        ids = [int(i) for i in re.findall(r"^\[(\d+) @", user, re.M)]
        return {
            "topic": "How an old boat was mended by hand",
            "chapters": [{"id": ids[0], "title": "The old boat was mended"}],
        }

    server = Server(monkeypatch, 14_000, answer)
    with disclosure.bound(ctx):
        plan(ctx)
    tier = read_artifact(ctx.w("plan.json"), "plan")["text_tier"]
    assert tier["tier"] == "local", tier
    _guided(server, "plan")
    assert _numbers(server, r"boat number (\d+) ") == set(range(60))


def test_retakes_in_parts(tmp_path, monkeypatch):
    from rushes.stages.retakes import retakes

    ctx = _stage_ctx(tmp_path, **{"retakes.llm": True})
    _long(ctx)
    server = Server(monkeypatch, 5000, lambda user: {})
    with disclosure.bound(ctx):
        retakes(ctx)
    _guided(server, "retakes", 5)
    assert _numbers(server, r"boat number (\d+) ") == set(range(60))


def test_package_in_parts(sample_run, tmp_path, monkeypatch):
    from rushes.stages.package import package
    from tests.test_plan_package_text import _said_ctx

    speech = " ".join(f"the old boat number {i} was mended by hand in the harbour and it took many days" for i in range(200))
    ctx = _said_ctx(sample_run, tmp_path, SimpleNamespace(url="http://127.0.0.1/v1"), speech)
    ctx.profile.values.update({"llm." + k: v for k, v in ROUTED.items()})
    piece = read_artifact(ctx.w("edl.json"), "edl")["pieces"][0]  # the kept part of the sample run holds all of it
    words, step = read_artifact(ctx.w("words.json"), "words"), (piece["src1"] - piece["src0"]) / 4000
    at = [piece["src0"] + step * (i + 1) for i in range(len(words))]
    write_artifact(ctx.w("words.json"), "words", [w | {"t0": t, "t1": t + step / 2} for w, t in zip(words, at, strict=True)])
    reply = {"titles": [{"angle": "plain", "title": "How the old boat was mended by hand"}], "lead": "The old boat was mended."}
    server = Server(monkeypatch, 7000, lambda user: {**reply, "tags": ["boat"], "names": []})
    with disclosure.bound(ctx):
        package(ctx)
    tier = read_artifact(ctx.w("copy.json"), "copy")["text_tier"]
    assert tier["tier"] == "local", tier
    _guided(server, "package")
    assert len(_numbers(server, r"boat number (\d+)")) == 200


def _numbers(server, pattern):
    return {int(n) for _, user in server.sent for n in re.findall(pattern, user)}


def test_review_in_parts(monkeypatch):
    moments = [{"id": i, "words": "word " * 100} for i in range(12)]
    server = Server(monkeypatch, 4000, lambda user: {"findings": []})
    draft_review.assess(ROUTED | {"job": "review"}, 60.0, {"moments": moments}, ["image"] * 12)
    _guided(server, "review")
    assert _numbers(server, r'"id": (\d+)') == set(range(12))


def test_copilot_in_parts(monkeypatch):
    schema = {"type": "object", "properties": {"changes": {"type": "array"}}, "required": ["changes"]}
    server = Server(monkeypatch, 3000, lambda user: {"changes": [len(user)]})
    data = {"decisions": [{"id": i, "words": "word " * 60} for i in range(16)]}
    got = copilot._ask(ROUTED, "Choose.", data, schema, join=lambda parts: {"changes": [c for d in parts for c in d["changes"]]})
    _guided(server, "copilot")
    assert len(got["changes"]) == len(server.sent)


def test_notes_in_parts(tmp_path, monkeypatch):
    from tests.test_feedback import _synthetic_run

    _, _, pack = _synthetic_run(tmp_path)
    notes = [{"t": float(i), "text": f"look {i} " + "word " * 300, "near": []} for i in range(8)]
    server = Server(monkeypatch, 9000, lambda user: {"decisions": [], "profile": {}})
    provider = llm.Provider({**LOCAL, "job": "notes"})
    assert feedback.propose(provider, pack, {"notes": notes})[2] == []
    _guided(server, "notes")
    assert all(any(f"look {i} " in user for _, user in server.sent) for i in range(8))


# ------------------------------------------------------------------------------------- the next service, or a plain stop
def _services(monkeypatch, *names):
    """Every service that is asked, by name; the local one has no room for any skills."""
    asked = []

    def complete(self, system, user, schema=None, **kw):
        asked.append(self.cfg["provider"])
        if self.cfg["provider"] == "openai-compatible":
            self.skills = [{"name": "x", "form": "none", "reason": "small"}]
            raise llm.NoRoom("the editing skills do not fit", self.skills, 9000)
        self.skills = skill_guides.guidance(self.cfg["job"], "full")[1]
        self.sent = True
        return "{}"

    monkeypatch.setattr(llm.Provider, "complete", complete)
    monkeypatch.setattr(llm, "probe", lambda *a, **kw: (True, "demo"))
    return asked


def _tier(name, provider):
    return llm.Tier(name, llm.Provider({"provider": provider, "job": "plan", "routing": "first", "base_url": ""}), provider)


def test_the_next_allowed_service_does_it(tmp_path, monkeypatch):
    asked = _services(monkeypatch)
    ctx = _ctx(tmp_path)
    monkeypatch.setattr(llm, "tiers", lambda cfg: ([_tier("local", "openai-compatible"), _tier("cli", "cli:codex")], ""))
    with disclosure.bound(ctx):
        got = llm.ask_tiers({"routing": "first", "job": "plan"}, "s", "u", SCHEMA)
    assert got.data == {} and asked == ["openai-compatible", "cli:codex"]
    assert [r["outcome"] for r in ctx._shared["ai_jobs"]] == ["no room", "accepted"]
    assert job_report.without_skills(ctx._shared["ai_jobs"]) == []


def test_a_service_that_is_not_allowed_is_never_asked(tmp_path, monkeypatch):
    asked = _services(monkeypatch)
    monkeypatch.setenv("SOME_KEY", "x")
    ctx = _ctx(tmp_path)
    cfg = {**ROUTED, "routing": "first", "services": ["cli:codex"], "pins": ["plan=local"], "job": "plan"}
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, text, **kw: told.append(text))
    with disclosure.bound(ctx):
        got = llm.ask_tiers(cfg, "s", "u", SCHEMA)
        llm.ask_tiers(cfg, "s", "u", SCHEMA)
    assert got.data is None and got.no_room and set(asked) == {"openai-compatible"}
    assert len(told) == 1 and "Content plan: not done by a model" in told[0] and "at least 9000 tokens" in told[0]
    assert [r["outcome"] for r in ctx._shared["ai_jobs"]] == ["no room", "stopped"] * 2


def test_a_prompt_the_server_cut_without_a_word_is_not_used(tmp_path, monkeypatch):
    reply = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 60}}
    monkeypatch.setattr(llm._DIRECT, "open", lambda *a, **kw: BytesIO(json.dumps(reply).encode()))
    monkeypatch.setattr(skill_guides, "context", lambda cfg: 0)
    ctx = _ctx(tmp_path)
    with disclosure.bound(ctx), pytest.raises(llm.NoRoom, match="read only 60 tokens"):
        llm.ask_json(llm.Provider({**LOCAL, "job": "plan"}), "s", "u", SCHEMA)
    rows = ctx._shared["ai_jobs"]
    assert [r["outcome"] for r in rows] == ["no room", "stopped"] and job_report.without_skills(rows) == []


# ---------------------------------------------------------------------------------------------------- the finished run
def _row(job, form, outcome="accepted"):
    return {"job": job, "service": "local", "outcome": outcome, "sent": ["text"], "version": None, "model": "demo"} | (
        {"skills": [{"name": n, "form": form, "sha256": "0" * 64} for n in skill_guides.JOBS[job]]} if form else {}
    )


@pytest.mark.parametrize("form, lost", [("full", []), ("short", []), ("none", ["plan"]), (None, ["plan"])])
def test_a_finished_run_fails_without_the_skills(tmp_path, form, lost):
    ctx = _ctx(tmp_path, **{"llm.routing": "local"})
    report = {"pass": True, "failed": [], "gates": {"first_choice": True}, "info": {}}
    write_artifact(ctx.o("qa.json"), "qa", report)
    ctx._shared["ai_jobs"] = [_row("plan", form), _row("shorts", None, "fallback")]
    assert job_report.finish_report(ctx) == lost
    got = read_artifact(ctx.o("qa.json"), "qa")
    assert got["pass"] is (not lost) and got["gates"]["first_choice"] is (not lost)
    assert got["failed"] == (["first_choice"] if lost else [])
    ctx._shared["ai_jobs"] = [_row("plan", "full")]  # run again with its skills, while QA itself is cached
    assert job_report.finish_report(ctx) == []
    assert read_artifact(ctx.o("qa.json"), "qa")["pass"] is True


def test_the_storyboards_questions_are_in_the_runs_report(tmp_path):
    from rushes.util import jsave

    ctx = _ctx(tmp_path, **{"llm.routing": "local"})
    jsave(ctx.w("storyboard") / "work" / "ai_jobs.json", [_row("storyboard", "short")])
    write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "failed": [], "gates": {}})
    ctx._shared["ai_jobs"] = [_row("plan", "full")]
    job_report.finish_report(ctx)
    assert [r["job"] for r in read_artifact(ctx.o("qa.json"), "qa")["ai_jobs"]] == ["plan", "storyboard"]


def test_turning_the_model_off_keeps_the_record_of_the_conversation(tmp_path):
    from rushes.util import jload, jsave

    ctx = _ctx(tmp_path, **{"llm.provider": "none"})
    jsave(ctx.w("ai_jobs.json"), [_row("notes", "full"), _row("plan", "full")])
    write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "failed": [], "gates": {}})
    job_report.finish_report(ctx)
    assert [r["job"] for r in jload(ctx.w("ai_jobs.json"))] == ["notes"]
