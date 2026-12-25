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


def test_a_saved_choice_and_a_message_about_the_same_caption_are_both_applied(tmp_path, capsys):
    """The whole file is applied: a length that was saved and new words said now become one entry. One that was applied
    before is in the edit already, and is not asked for again."""
    take, run, p = _synthetic_run(tmp_path)
    c = p["captions"][0]
    mine = {"id": c["id"], "rev": c["rev"], "action": "change", "hold": 1.5}
    (take / "feedback.json").write_text(json.dumps({"schema": "rushes.feedback/1", "decisions": [mine]}))
    said = lambda t: ("thread", "say", str(take), "--out", str(run), "--id", c["id"], "--text", f'change this caption to "{t}"')  # noqa: E731
    rc, env = _cli(capsys, *said("Other words"))
    assert rc == 0 and env["data"]["reply"]["status"] == "applied"
    row = read_artifact(take / "edits.json", "edits")["captions"][0]
    assert (row["text"], row["hold"]) == ("Other words", 1.5)
    assert _cli(capsys, *said("New words"))[0] == 0
    (entry,) = read_artifact(take / "feedback.json", "feedback")["decisions"]
    assert entry["text"] == "New words" and "hold" not in entry
    row = read_artifact(take / "edits.json", "edits")["captions"][0]
    assert (row["text"], row["hold"]) == ("New words", 1.5)
