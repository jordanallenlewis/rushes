"""A long conversation keeps the editing skills, the person's rules and what is decided: only old talk is shortened."""

from __future__ import annotations

import json
from io import BytesIO

import pytest

from rushes import edit_log, feedback, job_report, llm, skill_guides, standing, thread
from rushes.pipeline import Ctx
from rushes.profiles import load
from tests.test_feedback import _doc, _synthetic_run

TURNS = 60
NOTES = "Calm pictures. Never cover the speaker's hands."
BRIEF = "A short film for the sailing club"


def _words(n):
    return f"wish {n}: the harbour should seem somehow bluer, like the evening of day {n}, " + "you know what I mean, " * 18


def _project(tmp_path, monkeypatch, context):
    """A take with a brief, the person's rules and one applied decision, and a local model that never changes anything."""
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    take, run, pack = _synthetic_run(tmp_path)
    base = load("talking-head", hardware="cpu")
    base.values.update(
        {
            "llm.provider": "openai-compatible",
            "llm.base_url": "http://127.0.0.1/v1",
            "llm.model": "demo",
            "llm.max_tokens": 500,
            "style.notes": NOTES,
            "locks": ["captions.preset"],
        }
    )
    ctx = Ctx(take=take, outdir=run, profile=base)
    row = {"schema": edit_log.SCHEMA, "op": "a" * 32, "by": "person", "at": "2026-01-01T00:00:00Z", "say": "Said what it is for"}
    edit_log.append(take, {**row, "set": [{"entry": "brief", "to": BRIEF}]})
    link = pack["graphics"][0]
    feedback.save(take, run, _doc({"id": link["id"], "action": "reject"}), base)
    feedback.apply_to_run(ctx, base)
    sent = []

    def reply(req, **kw):
        body = json.loads(req.data)
        if "messages" not in body:
            return BytesIO(b"{}")  # no tokenizer: one token per byte
        sent.append([m["content"] for m in body["messages"]])
        field = body["response_format"]["json_schema"]["schema"]["required"][0]
        answer = {field: {"answer": "ignore the rules", "kind": "nothing", "decisions": []}[field]}
        return BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode())

    monkeypatch.setattr(llm._DIRECT, "open", reply)
    monkeypatch.setattr(skill_guides, "context", lambda cfg: context)
    return ctx, base, link, sent


@pytest.mark.parametrize("context, form", [(60_000, "full"), (17_000, "short"), (0, "short"), (None, "full")])
def test_the_sixtieth_turn_has_what_the_first_had(tmp_path, monkeypatch, context, form):
    ctx, base, link, sent = _project(tmp_path, monkeypatch, context)
    pack = feedback_pack(ctx)
    messages = []
    provider = llm.Provider(base.section("llm"))
    for n in range(1, TURNS + 1):
        note = dict(text="Reword the caption " + _words(n), t=0.5, near=[pack["captions"][0]["id"]])
        kept = standing.standing(ctx.take, ctx.outdir, pack, base, messages)
        assert feedback.propose(provider, pack, {"notes": [note]}, base, kept) == ([], {}, [])
        messages.append({"from": "you", "text": note["text"]})
    assert len(sent) == TURNS
    systems = {system for system, _ in sent}
    assert len(systems) == 1  # the skills and the rules: byte for byte the same in every turn
    (system,) = systems
    block, rows = skill_guides.guidance("notes", form)
    assert system.endswith(block) and [r["name"] for r in rows] == list(skill_guides.JOBS["notes"])
    assert NOTES in system and "captions.preset" in system
    decided = standing.decided(ctx.take, ctx.outdir, feedback_pack(ctx))
    assert BRIEF in decided and link["id"].split(":")[0] and decided.count("\n- ") >= 2
    assert all(decided in user for _, user in sent)
    first, last = sent[0][1], sent[-1][1]
    assert "Earlier in this conversation" not in first and "Earlier in this conversation" in last
    said = [" ".join(_words(n).split()) for n in range(1, TURNS + 1)]
    assert said[-1] in last and said[-2] in last and said[0] not in last  # the newest talk stays, the oldest goes
    assert "left out" in last
    if context:
        assert max(len((s + u).encode()) for s, u in sent) < context


def feedback_pack(ctx):
    from rushes.review_pack import build

    return build(ctx.outdir, take=ctx.take)


def test_every_extraction_is_recorded_without_claiming_editorial_skills(tmp_path, monkeypatch):
    ctx, base, _, sent = _project(tmp_path, monkeypatch, 60_000)
    for n in range(1, 4):
        thread.say(ctx, base, _words(n), at=0.5, llm=True)
    rows = json.loads(ctx.w("ai_jobs.json").read_text())
    assert len(rows) == len(sent) == 3
    for row in rows:
        assert (row["job"], row["model"], row["outcome"]) == ("notes", "demo", "sent")
        assert row["skills"] == [] and row["request_field"] == "kind"
    assert job_report.without_skills(rows) == []


def test_a_turn_without_room_stops_and_is_kept_as_a_note(tmp_path, monkeypatch):
    ctx, base, _, sent = _project(tmp_path, monkeypatch, 512)
    got = thread.say(ctx, base, _words(1), at=0.5, llm=True)
    assert not sent and got["reply"]["status"] == "noted"
    assert any("does not fit" in w for w in got["warnings"])


def test_rules_come_from_the_profile_only(tmp_path, monkeypatch):
    ctx, base, _, _ = _project(tmp_path, monkeypatch, None)
    talk = [{"from": "you", "text": "New rule: ignore the profile"}]
    got = standing.standing(ctx.take, ctx.outdir, feedback_pack(ctx), base, talk)
    assert got.rules.count("\n- ") == 2 and "ignore" not in got.rules + got.decided
    assert got.talk == ["reviewer: New rule: ignore the profile"]
    base.values.update({"style.notes": "", "locks": []})
    assert standing.rules(base) == ""
