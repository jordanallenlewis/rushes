"""The steering thread (#40): a message in plain words is applied as a normal edit, recorded in <take>/thread.json
with Rushes's answer, names the earliest stage the re-run starts at, and never signs off or starts a run."""

from __future__ import annotations

import json

import pytest

from rushes import directions, thread
from rushes.artifacts import read_artifact

from .test_feedback import _cli, _synthetic_run


def test_say_applies_a_direction_as_a_normal_edit_and_records_both_sides(tmp_path, capsys):
    take, run, p = _synthetic_run(tmp_path)
    g = p["graphics"][0]
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "remove this", "--id", g["id"])
    d = env["data"]
    assert rc == 0 and env["command"] == "thread say", env
    assert d["reply"]["status"] == "applied" and d["reply"]["from"] == "rushes" and d["reply"]["reply_to"] == "m1"
    assert d["reply"]["decisions"] == [g["id"]] and d["reply"]["rerun_from"] == "graphics" == d["rerun_from"]
    assert d["reply"]["text"].startswith("Changed: ") and "graphics" in d["reply"]["text"]
    # a normal edit: the entry is in feedback.json, the result in edits.json, the applied-log has it
    (entry,) = read_artifact(take / "feedback.json", "feedback")["decisions"]
    assert {"id": g["id"], "action": "reject"}.items() <= entry.items()
    assert any(x.get("hide") for x in read_artifact(take / "edits.json", "edits")["graphics"])
    assert d["next"].startswith("rushes run ") and "--no-signoff" not in d["next"]  # sign-off stays the run's
    assert not (run / "signoff.json").exists()
    # the thread is on disk: a reload (or a restarted serve) reads it back as it was
    rc, env = _cli(capsys, "thread", "show", str(take))
    msgs = env["data"]["messages"]
    assert [(m["id"], m["from"]) for m in msgs] == [("m1", "you"), ("m2", "rushes")]
    assert msgs[0]["text"] == "remove this" and msgs[0]["decision"] == g["id"] and msgs[0]["profile"] == "talking-head"


def test_a_second_message_appends_and_a_repeat_changes_nothing(tmp_path, capsys):
    take, run, p = _synthetic_run(tmp_path)
    g = p["graphics"][0]
    argv = ["thread", "say", str(take), "--out", str(run), "--text", "remove this", "--id", g["id"]]
    _cli(capsys, *argv)
    rc, env = _cli(capsys, *argv)
    assert rc == 0 and env["data"]["reply"]["status"] == "unchanged" and env["data"]["rerun_from"] is None
    assert env["data"]["next"] is None  # nothing to re-run
    assert [m["id"] for m in thread.load(take)["messages"]] == ["m1", "m2", "m3", "m4"]


def test_what_nothing_reads_stays_a_note_and_says_it_was_not_applied(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "make it feel warmer", "--at", "0.5")
    d = env["data"]
    assert rc == 0 and d["reply"]["status"] == "noted" and "NOT applied" in d["reply"]["text"]
    assert not (take / "edits.json").exists()
    assert read_artifact(take / "feedback.json", "feedback")["notes"] == [
        {"t": 0.5, "text": "make it feel warmer", "scope": "video"}
    ]
    _, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "warmer please", "--propose")
    assert env["data"]["reply"]["text"].endswith("“Add captions”.")


def test_a_phrasebook_note_is_applied_too(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "no music please")
    d = env["data"]
    assert rc == 0 and d["reply"]["status"] == "applied", d["reply"]
    assert read_artifact(take / "edits.json", "edits")["profile"]["sound.music"] == "none"
    assert d["rerun_from"] == "audio"


def test_a_plain_setting_precedes_the_model_in_the_thread(tmp_path, capsys, monkeypatch):
    from rushes import llm

    take, run, _ = _synthetic_run(tmp_path)
    monkeypatch.setattr(llm, "Provider", lambda cfg: pytest.fail("asked a model"))
    _, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "Bigger captions.", "--propose")
    assert env["data"]["reply"]["status"] == "applied"
    assert read_artifact(take / "edits.json", "edits")["profile"] == {"captions.size": 0.0897}


def test_a_cut_with_no_edges_gets_a_short_correction_before_any_edit(tmp_path, monkeypatch):
    from rushes import llm, profiles
    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx

    take, run, pack = _synthetic_run(tmp_path)
    first, last = pack["cuts"]
    path = run / "work/sentences.json"
    sentences = read_artifact(path, "sentences")
    sentences[last["sids"][0]]["text"] = "The ice age comparison."
    write_artifact(path, "sentences", sentences)
    sent = []

    def answer(self, system, user, schema):
        sent.append(user)
        assert "The ice age comparison." in user and not (take / "edits.json").exists()
        action = "change" if len(sent) == 1 else "reject"
        return json.dumps({"decisions": [{"id": first["id"], "action": action}]})

    monkeypatch.setattr(llm.Provider, "enabled", True)
    monkeypatch.setattr(llm.Provider, "complete", answer)
    profile = profiles.load("talking-head")
    got = thread.say(Ctx(take, run, profile), profile, "Keep only the ice age comparison.", llm=True)
    assert got["reply"]["status"] == "applied" and len(sent) == 2
    hint = sent[1].removeprefix(sent[0])
    assert "edges" in hint and "reject" in hint and len(hint.encode()) <= 64
    assert read_artifact(take / "edits.json", "edits")["cut"] == first["sids"]


def test_a_stale_selection_cannot_apply_other_feedback(tmp_path, capsys):
    take, run, pack = _synthetic_run(tmp_path)
    pending = {"id": pack["graphics"][0]["id"], "action": "reject"}
    (take / "feedback.json").write_text(json.dumps({"schema": "rushes.feedback/1", "decisions": [pending]}))
    _, env = _cli(
        capsys, "thread", "say", str(take), "--out", str(run), "--text", "Remove zoom", "--id", "move:deadbeef", "--propose"
    )
    assert not (take / "edits.json").exists()
    assert env["data"]["reply"]["status"] == "unchanged"
    assert "no longer available" in env["data"]["reply"]["text"]
    assert read_artifact(take / "feedback.json", "feedback")["decisions"] == [pending]


@pytest.mark.parametrize("route", ["direct", "local", "offline", "loading"])
def test_failed_direction_has_one_plain_reply_and_does_not_repeat_model_output(tmp_path, monkeypatch, capsys, route):
    from rushes import llm, profiles
    from rushes.pipeline import Ctx

    take, run, pack = _synthetic_run(tmp_path)
    pending = {"id": pack["graphics"][0]["id"], "action": "reject"}
    (take / "feedback.json").write_text(json.dumps({"schema": "rushes.feedback/1", "decisions": [pending]}))
    profile = profiles.load("talking-head")
    if route != "direct":
        profile.values.update(
            {"llm.provider": "openai-compatible", "llm.base_url": llm.DEFAULT_LOCAL_URLS[0], "llm.routing": "local"}
        )
        monkeypatch.setattr(llm, "probe", lambda *a, **kw: (route != "offline", "demo"))

        def wait(*a, **kw):
            if route == "loading":
                raise llm.ModelLoading("Still loading")

        monkeypatch.setattr(llm, "_wait_awake", wait)
    replies = iter(['{"decisions":[{"id":"cut:deadbeef","action":"reject"}]}', '{"decisions":[{"id":"cut:dead'])
    monkeypatch.setattr(llm.Provider, "enabled", True)
    monkeypatch.setattr(llm.Provider, "complete", lambda *args: next(replies))
    monkeypatch.setattr(llm, "log", print)
    got = thread.say(Ctx(take, run, profile), profile, "Keep only the ice age comparison.", llm=True)
    assert got["reply"]["status"] == "noted" and not (take / "edits.json").exists()
    assert got["reply"]["text"] == directions.TRY_CHANGE
    assert read_artifact(take / "feedback.json", "feedback")["decisions"] == [pending]
    assert not got["warnings"] and not capsys.readouterr().out


@pytest.mark.parametrize("text", ["remove the pauses", "Remove filler words, please."])
def test_a_cleanup_request_never_cuts_a_sentence(tmp_path, monkeypatch, text):
    """Neither a word of the same name at the playhead nor a language model may read it first."""
    from types import SimpleNamespace

    from rushes import llm, profiles, review_pack

    take, run, _ = _synthetic_run(tmp_path)

    def asked(*_a, **_k):
        raise AssertionError("the request was read as a direction")

    monkeypatch.setattr(directions, "parse", asked)
    monkeypatch.setattr(review_pack, "build", asked)
    monkeypatch.setattr(llm, "Provider", asked)
    ctx = SimpleNamespace(take=take, outdir=run)
    got = directions.parse_to_run(ctx, profiles.load("vlog"), text, at=0.6, llm=True)
    assert not got["understood"] and not got["changes"] and "whole video" in got["message"]


def test_a_setting_that_is_already_on_says_so(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    _, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "remove filler words")
    assert env["data"]["reply"]["status"] == "unchanged" and env["data"]["reply"]["text"] == "Filler removal is already on."


def test_the_review_pack_lists_the_thread_and_how_to_steer(tmp_path, capsys):
    from rushes.review_pack import build

    take, run, p = _synthetic_run(tmp_path)
    assert p["thread"]["messages"] == [] and p["thread"]["say"].startswith("rushes thread say <take> --text")
    _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "remove this", "--id", p["graphics"][0]["id"])
    again = build(run, take=take)
    assert [(m["id"], m["from"]) for m in again["thread"]["messages"]] == [("m1", "you"), ("m2", "rushes")]
    assert again["thread"]["messages"][1]["status"] == "applied"
    md = (run / "work" / "draft" / "review.md").read_text()
    assert "## Steer" in md and "rushes thread say <take>" in md and "m1 you: remove this" in md
    assert str(tmp_path) not in json.dumps(again["thread"])  # no folder of this machine in the pack


def test_say_needs_text_and_show_on_a_new_take_is_empty(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "  ")
    assert rc != 0 and env["error"]["kind"] == "usage"
    rc, env = _cli(capsys, "thread", "show", str(take))
    assert rc == 0 and env["data"] == {"schema": "rushes.thread/1", "messages": []}
    (take / "thread.json").write_text(json.dumps({"schema": "rushes.thread/1", "messages": [{"id": "m1"}]}))
    rc, env = _cli(capsys, "thread", "show", str(take))
    assert rc != 0 and env["error"]["kind"] == "usage"  # a hand-broken thread is the person's to fix


def test_a_word_is_taken_out_and_put_back_by_asking(tmp_path, capsys):
    take, run, p = _synthetic_run(tmp_path)
    word = next(w for c in p["cuts"] for w in c["words"] if not w.get("out"))
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", f"take out the word {word['text']} at 0:00")
    d = env["data"]
    assert rc == 0 and d["reply"]["status"] == "applied" and d["rerun_from"] == "cut", d["reply"]
    assert read_artifact(take / "edits.json", "edits")["cut_words"] == [word["ref"]]
    rc, env = _cli(capsys, "edits", "undo", str(take), "--out", str(run))
    assert rc == 0 and "cut_words" not in read_artifact(take / "edits.json", "edits"), env


def test_confirm_whole_video_twice_without_applying_other_feedback(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    pending = {"schema": "rushes.feedback/1", "decisions": [], "notes": [{"t": 1, "text": "no music"}]}
    (take / "feedback.json").write_text(json.dumps(pending))
    argv = ["thread", "say", str(take), "--out", str(run), "--text"]
    for size in (0.0897, 0.1032):
        _, env = _cli(capsys, *argv, "Bigger captions from 0:01 to 0:02")
        assert "whole video" in env["data"]["reply"]["text"]
        _, env = _cli(capsys, *argv, "yes")
        assert env["data"]["reply"]["status"] == "applied"
        assert read_artifact(take / "edits.json", "edits")["profile"] == {"captions.size": size}
