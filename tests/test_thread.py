"""The steering thread (#40): a message in plain words is applied as a normal edit, recorded in <take>/thread.json
with Rushes's answer, names the earliest stage the re-run starts at, and never signs off or starts a run."""

from __future__ import annotations

import json

from rushes import thread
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


def test_a_phrasebook_note_is_applied_too(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    rc, env = _cli(capsys, "thread", "say", str(take), "--out", str(run), "--text", "no music please")
    d = env["data"]
    assert rc == 0 and d["reply"]["status"] == "applied", d["reply"]
    assert read_artifact(take / "edits.json", "edits")["profile"]["sound.music"] == "none"
    assert d["rerun_from"] == "audio"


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


def test_preview_and_thread_agree_on_pauses_and_unknown_objects(tmp_path, capsys):
    take, run, _ = _synthetic_run(tmp_path)
    args = [str(take), "--out", str(run), "--at", "0.5", "--text"]
    rc, env = _cli(capsys, "feedback", "parse", *args, "cut the dead air", "--propose")
    assert rc == 0 and not (take / "edits.json").exists()
    (change,) = env["data"]["changes"]
    assert change["profile"] == {"cut.max_pause": 0.72} and "pause" in change["say"]
    rc, env = _cli(capsys, "thread", "say", *args, "cut the dead air")
    assert rc == 0 and change["say"] in env["data"]["reply"]["text"]
    assert env["data"]["rerun_from"] == change["stage"]
    rc, env = _cli(capsys, "thread", "say", *args, "remove the background")
    assert rc == 0 and env["data"]["reply"]["status"] == "noted"
    assert "cut this" in env["data"]["reply"]["text"]
    assert env["data"]["apply"]["notes"][-1]["status"] == "not_understood"
    assert not env["data"]["next"]


def test_mcp_say_turns_on_filler_removal(tmp_path):
    from rushes.agent import tools

    take, run, _ = _synthetic_run(tmp_path)
    (take / "_rushes").mkdir()
    run.rename(take / "_rushes" / "vlog")
    args = {"take": take.name, "profile": "vlog", "text": "cut the ums", "at": 0.5}
    env = tools.call_tool("rushes_say", args, root=tmp_path)
    assert env["ok"], env
    assert "filler" in env["data"]["reply"]["text"].lower()
    edits = read_artifact(take / "edits.json", "edits")
    assert edits["profile"] == {"cut.fillers": "remove"} and "cut" not in edits


def test_only_an_unknown_object_reaches_the_chosen_model(tmp_path, capsys, monkeypatch):
    from rushes import feedback

    take, run, _ = _synthetic_run(tmp_path)
    seen = []

    def propose(provider, pack, for_agent, profile, standing):
        seen.append(for_agent["notes"][0]["text"])
        return [], {"sound.music_under_db": 18}, []

    monkeypatch.setattr(feedback, "propose", propose)
    monkeypatch.setattr("rushes.llm.Provider.enabled", True)
    args = [str(take), "--out", str(run), "-p", "vlog", "--propose", "--text"]
    rc, env = _cli(capsys, "feedback", "parse", *args, "remove filler words")
    assert rc == 0 and env["data"]["via"] == "rules"
    assert env["data"]["changes"][0]["profile"] == {"cut.fillers": "remove"}
    rc, env = _cli(capsys, "feedback", "parse", *args, "drop the volume")
    assert rc == 0 and env["data"]["via"] == "model" and seen == ["drop the volume"]
    assert not (take / "edits.json").exists()
