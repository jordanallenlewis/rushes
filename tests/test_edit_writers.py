"""Every writer of edits.json goes through the one history (#850): decisions, messages, finished versions."""

import json

import pytest

from rushes import conversation, edit_history, edit_log, feedback, kept, origin, thread
from rushes.artifacts import read_artifact
from rushes.pipeline import STAGE_NAMES, STATE_SCHEMA, Ctx
from rushes.profiles import load

from .test_feedback import _synthetic_run


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    take, run, pack = _synthetic_run(tmp_path)
    return Ctx(take, run, load("talking-head")), pack


def decided(pack: dict) -> list[dict]:
    cut, cap = pack["cuts"][0], pack["captions"][-1]
    return [
        {"id": cut["id"], "action": "reject", "rev": cut["rev"]},
        {"id": cap["id"], "action": "change", "text": "Changed words", "rev": cap["rev"]},
    ]


def save(ctx: Ctx, decisions: list[dict]) -> None:
    (ctx.take / "feedback.json").write_text(json.dumps({"schema": "rushes.feedback/1", "decisions": decisions}))


def shown(ctx: Ctx) -> list[dict]:
    return edit_history.view(edit_log.load(ctx.take))["changes"]


def test_one_apply_is_one_change_for_each_decision(project):
    ctx, pack = project
    save(ctx, decided(pack))
    with origin.acting(origin.PERSON):
        done = feedback.apply_to_run(ctx, load("talking-head"))
    rows = shown(ctx)
    assert done["history"] == [r["op"] for r in rows] and len(rows) == 2
    assert [r["sections"] for r in rows] == [["cut"], ["captions"]] and {r["by"] for r in rows} == {"person"}
    assert "Changed words" in rows[1]["say"] and all("/" not in r["say"] for r in rows)
    edit_history.act(ctx.take, "undo", op=rows[0]["op"], by="person")  # the older one alone
    edits = read_artifact(ctx.take / "edits.json", "edits")
    assert not edits.get("cut") and edits["captions"][0]["text"] == "Changed words"


def test_an_undone_decision_can_be_applied_again(project):
    ctx, pack = project
    save(ctx, decided(pack)[:1])
    feedback.apply_to_run(ctx, load("talking-head"))
    assert not feedback.apply_to_run(ctx, load("talking-head"))["edits_changed"]  # in place already
    edit_history.act(ctx.take, "undo", by="person")
    again = feedback.apply_to_run(ctx, load("talking-head"))
    assert again["edits_changed"] and read_artifact(ctx.take / "edits.json", "edits")["cut"]
    assert [r["state"] for r in shown(ctx)] == ["undone", "on"]


@pytest.mark.parametrize("door", ["thread", "conversation", "feedback"])
@pytest.mark.parametrize("first", ["cut", "word", "caption", "setting", "note", "style note"])
def test_an_unrelated_change_keeps_the_undo(project, door, first):
    ctx, pack = project
    a, b = pack["cuts"][0], pack["cuts"][-1]
    text, selected = {
        "cut": ("remove this", a["id"]),
        "word": (f"take out the word {a['words'][0]['text']} at 0:00", None),
        "caption": ('change this caption to "New words"', pack["captions"][0]["id"]),
        "setting": ("Captions: off", None),
        "note": ("hide this distracting caption", None),
        "style note": ("no music please", None),
    }[first]

    def change(message, target):
        if door == "conversation":
            return conversation.turn(ctx, "change", message, 0.2, target, None)["reply"]["status"]
        return thread.say(ctx, ctx.profile, message, at=0.2, selected=target)["reply"]["status"]

    assert change(text, selected) == "applied"
    if first in ("note", "style note"):
        assert feedback.read_doc(ctx.take)["notes"][0]["text"] == text
    original = ctx.edits()
    for action in ("undo",) if first == "cut" else ("undo", "redo", "undo"):
        assert edit_history.act(ctx.take, action, by="person")["changed"]
        assert ctx.edits() == (original if action == "redo" else {"schema": "rushes.edits/2"})

    if door == "feedback":
        doc = feedback.read_doc(ctx.take)
        doc["decisions"].append({"id": b["id"], "action": "reject"})
        feedback.save(ctx.take, ctx.outdir, doc, ctx.profile)
        preview = feedback.apply_to_run(ctx, ctx.profile, dry_run=True)
        assert [r["id"] for r in preview["applied"]] == [b["id"]]
        assert all(n["status"] == "already" for n in preview["notes"])
        assert feedback.apply_to_run(ctx, ctx.profile)["edits_changed"]
    else:
        assert change("remove this", b["id"]) == "applied"
    assert ctx.edits() == {"schema": "rushes.edits/2", "cut": b["sids"]}
    assert not feedback.apply_to_run(ctx, ctx.profile)["edits_changed"]
    assert [r["state"] for r in shown(ctx)] == ["undone", "on"]
    assert change(text, selected) == "applied"  # explicitly asked for again


def test_the_agents_change_says_so(project):
    ctx, pack = project
    save(ctx, decided(pack)[1:])
    with origin.acting(origin.AGENT):
        feedback.apply_to_run(ctx, load("talking-head"))
    assert [r["by"] for r in shown(ctx)] == ["agent"]


def test_a_message_and_its_undo_are_in_the_history(project):
    ctx, pack = project
    conversation.turn(ctx, "change", "no music", None, None, None)
    assert [r["state"] for r in shown(ctx)] == ["on"]
    conversation.turn(ctx, "undo", "Undo", None, None, "m2")
    assert [r["state"] for r in shown(ctx)] == ["undone"]  # its own change taken back, not a new one
    cut = pack["cuts"][0]
    conversation.turn(ctx, "change", "remove this", None, cut["id"], None)
    assert ctx.edits() == {"schema": "rushes.edits/2", "cut": cut["sids"]}


def test_a_dry_run_says_what_is_made_again_and_writes_nothing(project):
    ctx, pack = project
    stages = {n: {"status": "done", "key": n, "secs": 10.0} for n in STAGE_NAMES}
    state = {"schema": STATE_SCHEMA, "stages": stages, "files": {}, "history": [], "notes": []}
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    direct = {"schema": "rushes.feedback/1", "decisions": decided(pack)[1:]}
    done = feedback.apply_to_run(ctx, load("talking-head"), dry_run=True, direction=direct)
    assert done["effect"]["stages"][0] == "captions" and "cut" not in done["effect"]["stages"]
    assert done["effect"]["say"].startswith("Makes ") and done["history"] == []
    assert not (ctx.take / "edits.json").exists() and not (ctx.take / edit_log.LOG).exists()
    kept.folder(ctx).mkdir()
    (kept.folder(ctx) / kept.LAST).write_text(
        json.dumps({"edits": {"cut": [1]}, "asks": {}})
    )  # an earlier change the video still shows
    done = feedback.apply_to_run(ctx, load("talking-head"), dry_run=True, direction=direct)
    assert done["effect"]["stages"][0] == "cut"  # the next run makes both
