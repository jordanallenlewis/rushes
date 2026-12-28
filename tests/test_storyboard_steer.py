"""The storyboard as data, and one call that changes it (rushes storyboard view / edit)."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")

from rushes import edit_log, origin
from rushes.contract import RushesError
from rushes.profiles import load
from rushes.serve.storyboard import Boards
from rushes.serve.storyboard import view as page
from rushes.storyboard import approve, edits, steer

from .test_serve_storyboard import A, B, C, D, E, take  # noqa: F401 - the fixture

ROOT = Path(__file__).parents[1]


@pytest.fixture
def it(take, monkeypatch):  # noqa: F811
    """The harbour storyboard with two clips to lay over its parts."""
    run, prof = take / "_rushes" / "talking-head", load("talking-head")
    doc = json.loads((path := run / "work/storyboard/proposal.json").read_text())
    doc["beats"][2]["seen"]["otherwise"] = {"kind": "speaker"}  # as every board made by Rushes has it
    doc["alternative_titles"] = ["A boat comes back", "One dry night"]
    path.write_text(json.dumps(doc))
    clips = {
        "low-water.mp4": {"key": "a", "kind": "video", "duration": 9.0, "voice": False},
        "short.mp4": {"key": "b", "kind": "video", "duration": 1.2, "voice": False},
        "map.png": {"key": "c", "kind": "still", "duration": 6.0, "voice": False},
    }
    real = Boards.files
    monkeypatch.setattr(Boards, "files", lambda self, t, p: {**real(self, t, p), **clips})
    return SimpleNamespace(
        take=take, run=run, prof=prof,
        view=lambda: steer.view(take, run, prof),
        do=lambda *changes: steer.change(take, run, prof, list(changes)),
        ops=lambda: edit_log.load(take)["operations"],
    )  # fmt: skip


def part(got, key):
    return next(p for p in [*got["parts"], *got["left_out"]] if p["id"] == key)


def test_view_says_what_there_is(it):
    got = it.view()
    assert [p["id"] for p in got["parts"]] == [A, B, C, D] and [p["id"] for p in got["left_out"]] == [E]
    assert got["title"] == "The boat under the harbour" and got["approval"]["state"] == "none"
    first = got["parts"][0]
    assert first["n"] == 1 and first["at"] == 0 and first["text"].startswith("The boat lay") and first["why"]
    assert part(got, B)["shot_needed"] == "the old iron ring in the harbour wall"
    assert {p["file"] for p in got["pictures"]} == {"harbour.mov", "low-water.mp4", "short.mp4", "map.png"}
    assert json.loads(json.dumps(got)) == got and str(it.take) not in json.dumps(got)


def test_storyboard_counts_the_quiet_the_cut_keeps_around_speech(it):
    got = it.view()
    # This sentence has over a second of quiet either side.
    assert part(got, B)["seconds"] == pytest.approx(3.5 + it.prof.get("cut.pre_roll") + it.prof.get("cut.post_roll"))
    assert got["seconds"] == pytest.approx(sum(p["seconds"] for p in got["parts"]))
    assert part(got, C)["at"] == pytest.approx(part(got, A)["seconds"] + part(got, B)["seconds"])


def _remove_second_part(it, *, milliseconds=False):
    from rushes import review_pack, thread
    from rushes.pipeline import Ctx

    from .test_review_pack import _write_run

    approve.approve(it.take, it.run, it.prof.name)
    doc = approve.load(it.run)
    words, sentences = [], []
    for n, p in enumerate(doc["parts"]):
        start = len(words)
        for w, a, b in p["words"]:
            words.append({"i": len(words), "w": w, "t0": a, "t1": b})
        sentences.append({"id": n, "t0": p["t0"], "t1": p["t1"], "w0": start, "w1": len(words) - 1, "text": p["text"]})
    if milliseconds:  # the proposal rounds the sentence edges to hundredths
        sentences[1].update(t0=6.996, t1=10.504)
    _write_run(it.run, (words, sentences, 21.0, 30.0, 30.0, [0, 1, 2, 3], [], []))
    ctx = Ctx(take=it.take, outdir=it.run, profile=it.prof)
    before = it.view()
    cut = review_pack.build(it.run, take=it.take)["cuts"][1]
    assert thread.say(ctx, it.prof, "remove this", selected=cut["id"])["reply"]["status"] == "applied"
    return before, doc


def test_say_leaves_a_piece_out_of_the_approved_board_until_undo(it):
    from rushes import edit_history

    before, doc = _remove_second_part(it)
    after = it.view()
    assert [p["id"] for p in after["parts"]] == [A, C, D]
    assert B in [p["id"] for p in after["left_out"]] and after["seconds"] < before["seconds"]
    assert [p["n"] for p in after["parts"]] == [1, 2, 3]
    assert approve.load(it.run) == doc  # no new signature on anyone's behalf
    edit_history.act(it.take, "undo", by="person")
    assert it.view()["parts"] == before["parts"]


def test_storyboard_undo_survives_the_next_cut(it):
    from rushes import review_pack, thread
    from rushes.pipeline import Ctx
    from rushes.serve.storyboard import edit

    _remove_second_part(it)
    undo = {"op": "restore", "undo": it.ops()[-1]["op"]}
    edit(Boards(), it.take, it.run, it.prof.name, {"operations": [undo]}, dirs=[])
    assert [p["id"] for p in it.view()["parts"]] == [A, B, C, D]
    ctx = Ctx(take=it.take, outdir=it.run, profile=it.prof)
    cut = review_pack.build(it.run, take=it.take)["cuts"][2]
    assert thread.say(ctx, it.prof, "remove this", selected=cut["id"])["reply"]["status"] == "applied"
    assert json.loads((it.take / "edits.json").read_text())["cut"] == [2]
    assert [p["id"] for p in it.view()["parts"]] == [A, B, D]


def test_bring_back_allows_rounding_to_hundredths(it):
    before, _ = _remove_second_part(it, milliseconds=True)
    it.do({"do": "bring_back", "part": B})
    assert it.view()["parts"] == before["parts"]


def test_the_page_plays_the_same_parts_as_chat(it):
    _remove_second_part(it)
    shown = page(Boards(), it.take, it.run, it.prof.name, [], None, None, "")
    playing, chat = shown["playing"], it.view()
    assert [(p["id"], p["n"], p["from"], p["s"]) for p in playing["parts"] if p["keep"]] == [
        (p["id"], p["n"], p["at"], p["seconds"]) for p in chat["parts"]
    ]
    assert playing["seconds"] == chat["seconds"]
    assert "Keep these 4 parts" not in json.dumps(shown["strategy"])


def test_the_page_can_restore_a_part_removed_by_chat(it):
    from rushes.serve.storyboard import edit

    before, _ = _remove_second_part(it, milliseconds=True)
    row = {"op": "restore", "set": [{"entry": f"beats/{B}/keep", "to": {"keep": True}}]}
    edit(Boards(), it.take, it.run, it.prof.name, {"operations": [row]}, dirs=[])
    assert it.view()["parts"] == before["parts"]


def test_the_page_updates_when_the_approved_video_finishes(it, monkeypatch):
    from rushes import agent_rights, kept

    _, doc = _remove_second_part(it)
    boards = Boards()
    stamp = page(boards, it.take, it.run, it.prof.name, [], None, None, "")["stamp"]
    monkeypatch.setattr(kept, "last", lambda ctx: ({"cut": [1]}, {"qa": [approve.said_rev(doc)]}))
    monkeypatch.setattr(agent_rights, "recorded", lambda *_: {"runtime": 32.6})
    (it.run / "out").mkdir(exist_ok=True)
    (it.run / "out/master.mp4").touch()
    assert it.view()["seconds"] == 32.6
    shown = page(boards, it.take, it.run, it.prof.name, [], None, None, stamp)
    assert shown["playing"]["seconds"] == 32.6


def test_questions_keep_the_edits_of_a_removed_part(it):
    it.do({"do": "camera", "part": B, "to": "push-in"})
    _remove_second_part(it)
    assert "does not fit the storyboard" not in json.dumps(it.view())


def test_questions_use_the_parts_still_in_the_video(it):
    _remove_second_part(it)
    got = it.view()
    assert "Keep these 4 parts" not in json.dumps(got["questions"])
    current = [o["seconds"] for q in got["questions"] for o in q["options"] if o["now"]]
    assert current and set(current) == {got["seconds"]}


@pytest.mark.parametrize("other", [[], [2]])
def test_bring_back_undoes_only_the_cut_of_that_part(it, other):
    from rushes import edit_history

    _, doc = _remove_second_part(it)
    edits_file = it.take / "edits.json"
    if other:
        edits_file.write_text(json.dumps({**json.loads(edits_file.read_text()), "cut": [1, *other]}))
    before = it.view()["parts"]
    got = it.do({"do": "bring_back", "part": B})
    assert got["parts"] == 4 - len(other) and [p["id"] for p in it.view()["parts"]] == ([A, B, D] if other else [A, B, C, D])
    assert json.loads(edits_file.read_text()).get("cut", []) == other
    assert approve.load(it.run) == doc
    edit_history.act(it.take, "undo", by="person")
    assert it.view()["parts"] == before


def test_a_restored_part_can_be_removed_again_without_repeating_other_cuts(it):
    from rushes import review_pack, thread
    from rushes.pipeline import Ctx

    _, doc = _remove_second_part(it)
    ctx = Ctx(take=it.take, outdir=it.run, profile=it.prof)
    it.do({"do": "bring_back", "part": B})
    for n, key in [(2, C), (1, B), (2, C)]:
        cut = review_pack.build(it.run, take=it.take)["cuts"][n]
        result = thread.say(ctx, it.prof, "remove this", selected=cut["id"])
        assert result["reply"]["status"] == "applied"
        assert json.loads((it.take / "edits.json").read_text())["cut"] == [n]
        assert [p["id"] for p in it.view()["parts"]] == [k for k in (A, B, C, D) if k != key]
        assert thread.say(ctx, it.prof, "remove this", selected=cut["id"])["reply"]["status"] == "unchanged"
        assert it.do({"do": "bring_back", "part": key})["parts"] == 4
    assert approve.load(it.run) == doc


def test_the_studio_chat_can_remove_a_restored_part_again(it, tmp_path, monkeypatch):
    from rushes import conversation, review_pack
    from rushes.pipeline import Ctx

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    _, doc = _remove_second_part(it)
    ctx = Ctx(take=it.take, outdir=it.run, profile=it.prof)
    it.do({"do": "bring_back", "part": B})
    for n, key in [(2, C), (1, B), (2, C)]:
        cut = review_pack.build(it.run, take=it.take)["cuts"][n]
        reply = conversation.turn(ctx, "change", "remove this", None, cut["id"], None)["reply"]
        assert reply["status"] == "applied" and reply["undoable"]
        assert json.loads((it.take / "edits.json").read_text())["cut"] == [n]
        assert conversation.turn(ctx, "change", "remove this", None, cut["id"], None)["reply"]["status"] == "unchanged"
        conversation.turn(ctx, "undo", "Undo", None, None, reply["id"])
        assert [p["id"] for p in it.view()["parts"]] == [A, B, C, D]
        assert conversation.turn(ctx, "change", "remove this", None, cut["id"], None)["reply"]["status"] == "applied"
        assert it.do({"do": "bring_back", "part": key})["parts"] == 4
    assert approve.load(it.run) == doc


def test_a_piece_without_words_is_left_out_by_its_source_time(it, monkeypatch):
    from rushes.artifacts import write_artifact

    monkeypatch.setattr(Boards, "words", staticmethod(lambda *_: {}))
    approve.approve(it.take, it.run, it.prof.name)
    source = part(it.view(), B)["source"]
    span = f"main:{round(1000 * source['from'])}-{round(1000 * source['to'])}"
    write_artifact(it.take / "edits.json", "edits", {"cut_spans": [span]})
    assert [p["id"] for p in it.view()["parts"]] == [A, C, D]
    assert it.do({"do": "bring_back", "part": B})["parts"] == 4
    assert not json.loads((it.take / "edits.json").read_text()).get("cut_spans")


def test_bring_back_leaves_a_cut_that_crosses_parts_alone(it, monkeypatch):
    from rushes.artifacts import write_artifact

    monkeypatch.setattr(Boards, "words", staticmethod(lambda *_: {}))
    a, b = (part(it.view(), key)["source"] for key in (A, B))
    span = f"main:{round(1000 * a['from'])}-{round(1000 * b['to'])}"
    write_artifact(it.take / "edits.json", "edits", {"cut_spans": [span]})
    before = it.view()
    with pytest.raises(RushesError, match="outside"):
        it.do({"do": "bring_back", "part": B})
    assert it.view() == before


def test_view_says_when_the_video_has_no_clean_start(it, monkeypatch):
    real = Boards.said

    def said(self, *a):
        words = real(self, *a)
        return words | {A: words[A] | {"no_start": [[2.0, "runs_on"]]}}

    monkeypatch.setattr(Boards, "said", said)
    assert any(n.startswith("The video cannot start here: ") for n in it.view()["notices"])


def test_parts_move_leave_and_come_back(it):
    got = it.do({"do": "leave_out", "part": 2}, {"do": "move", "part": 4, "to": "first"}, {"do": "bring_back", "part": E})
    assert len(got["changed"]) == 3 and got["parts"] == 4
    assert [p["id"] for p in it.view()["parts"]] == [E, D, A, C]
    it.do({"do": "move", "part": D, "after": A})
    assert [p["id"] for p in it.view()["parts"]] == [E, A, D, C]
    it.do({"do": "move", "part": E, "to": "last"})
    assert [p["id"] for p in it.view()["parts"]] == [A, D, C, E]
    it.do({"do": "move", "part": E, "to": "first"})
    it.do({"do": "move", "part": C, "before": E})
    assert [p["id"] for p in it.view()["parts"]] == [C, E, A, D]


def test_a_part_ends_and_starts_at_a_word_in_one_step(it):
    it.do({"do": "start_at", "part": 1, "word": "boat"}, {"do": "end_at", "part": 1, "word": "the harbour"})
    p = part(it.view(), A)
    assert p["text"] == "boat lay under the harbour" and p["shortened"]
    it.do({"do": "whole", "part": 1})
    assert "shortened" not in part(it.view(), A)


@pytest.mark.parametrize(
    "change, says",
    [
        ({"do": "end_at", "part": 1, "word": "sailor"}, "not said"),
        ({"do": "end_at", "part": 9, "word": "boat"}, "no part"),
        ({"do": "leave_out"}, "needs part"),
        ({"do": "dance"}, "dance"),
        ({"do": "move", "part": 1}, "one of after"),
        ({"do": "move", "part": 1, "after": 1}, "next to another part"),
        ({"do": "music", "to": "loud"}, "not possible"),
        ({"do": "picture", "part": 1, "file": "../secret.mp4"}, "no picture"),
        ({"do": "picture", "part": 1, "file": "low-water.mp4", "from": 8.9}, "no time"),
        ({"do": "answer", "question": "nonsense", "text": "x"}, "no question"),
        ({"do": "title", "text": "x" * 121}, "at most 120"),
        ({"do": "use_newest"}, "newest"),
    ],
)
def test_one_wrong_change_changes_nothing(it, change, says):
    with pytest.raises(RushesError, match=says):
        it.do({"do": "leave_out", "part": 2}, change)
    assert it.ops() == []


def test_a_word_said_twice_has_to_be_told_apart(it, monkeypatch):
    twice = {
        "words": [["the", 2.0, 2.3], ["boat", 2.4, 2.7], ["the", 3.6, 3.9], ["years", 5.2, 5.5]],
        "before": None,
        "after": None,
    }
    monkeypatch.setattr(Boards, "said", lambda self, *a: dict.fromkeys((A, B, C, D, E), twice))
    with pytest.raises(RushesError, match="2 times"):
        it.do({"do": "end_at", "part": 1, "word": "the"})


def test_one_undo_takes_the_whole_call_back(it):
    from rushes import edit_history

    before = it.view()["parts"]
    it.do({"do": "leave_out", "part": 2}, {"do": "title", "text": "Another"}, {"do": "camera", "part": 1, "to": "push-in"})
    pin, row = it.ops()
    assert "say" not in pin and "Another" in row["say"] and row["by"] == origin.who()
    edit_log.append(it.take, edit_history.row("person", undo=row["op"]))
    assert it.view()["parts"] == before
    it.do({"do": "leave_out", "part": 3})
    assert [p["id"] for p in it.view()["parts"]] == [A, B, D]


def test_a_title_an_agent_wrote_is_not_the_persons(it, monkeypatch):
    it.do({"do": "title", "text": "Mine"})
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    it.do({"do": "title", "text": "Another"})
    assert next(d for d in it.view()["decided"] if d["id"] == "title")["by"] == "agent"


def test_a_picture_is_added_swapped_and_removed(it):
    it.do({"do": "picture", "part": 1, "file": "low-water.mp4", "word": "harbour", "from": 1})
    (pic,) = part(it.view(), A)["pictures"]
    assert pic["file"] == "low-water.mp4" and pic["word"] == "harbour" and pic["at"] > 1.5 and pic["from"] == 1
    assert "do not show" in pic["note"]  # 8 s of clip left, less than 2 s of part
    it.do({"do": "picture", "part": 1, "file": "map.png"})
    assert [p["file"] for p in part(it.view(), A)["pictures"]] == ["map.png"]
    it.do({"do": "no_picture", "part": 1}, {"do": "no_picture", "part": 3})
    got = it.view()
    assert part(got, A)["pictures"] == part(got, C)["pictures"] == []
    it.do({"do": "proposed_picture", "part": 3}, {"do": "picture", "part": 2, "file": "short.mp4"})
    got = it.view()
    assert [p["file"] for p in part(got, C)["pictures"]] == ["low-water.mp4"]
    assert "shot_needed" not in part(got, B) and part(got, B)["pictures"][0]["seconds"] == 1.2


def test_the_page_and_the_approval_have_the_picture(it):
    it.do({"do": "picture", "part": 1, "file": "low-water.mp4", "word": "lay"})
    shown = page(Boards(), it.take, it.run, "talking-head", [], None, None, "")
    assert shown["board"]["beats"][0]["seen"]["file"] == "low-water.mp4"
    doc = approve.approve(it.take, it.run, "talking-head", seen=it.view()["approval"]["seen"])
    seen = doc["parts"][0]["seen"]
    assert seen["start"] == {"word": "lay", "t": 2.8} and seen["otherwise"] == {"kind": "speaker"}
    it.do({"do": "no_picture", "part": 1})
    changed = it.view()["approval"]
    assert changed["state"] == "changed" and [c["id"] for c in changed["changes"]] == [A]


def test_a_question_is_answered(it):
    questions = it.view()["questions"]
    assert questions and all(o["id"] for q in questions for o in q["options"])
    q = next(q for q in questions if q["options"])
    got = it.do({"do": "answer", "question": q["id"], "option": q["options"][0]["id"]})
    assert q["id"] not in [x["id"] for x in got["questions"]]
    row = next(d for d in it.view()["decided"] if d["id"] == q["id"])
    assert row["by"] == origin.who()  # a program answered, and it says so
    it.do({"do": "decide_rest"})
    assert it.view()["questions"] == []


def test_own_words_answer_where_they_are_taken(it):
    q = next(q for q in it.view()["questions"] if q.get("text") == "your own title")
    it.do({"do": "answer", "question": q["id"], "text": "Eleven  years"})
    assert it.view()["title"] == "Eleven years"
    closed = next((q for q in it.view()["questions"] if "text" not in q), None)
    if closed:
        with pytest.raises(RushesError, match="no words of your own"):
            it.do({"do": "answer", "question": closed["id"], "text": "later"})


def test_a_changed_style_is_said(it):
    path = it.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    assert not [n for n in it.view()["notices"] if "style changed" in n]  # one from before this was kept
    from rushes.pipeline import Ctx

    doc["made"] |= json.loads(json.dumps(steer.style_of(Ctx(take=it.take, outdir=it.run / "work/storyboard", profile=it.prof))))
    path.write_text(json.dumps(doc))
    assert not [n for n in it.view()["notices"] if "style changed" in n]
    lib = it.take.parent / "clips"
    lib.mkdir()
    (lib / "new.mp4").write_bytes(b"x")
    it.prof = load("talking-head", overrides=[f"broll.library={lib}", "cut.max_pause=0.3"])
    (said,) = [n for n in steer.view(it.take, it.run, it.prof)["notices"] if "style changed" in n]
    assert "broll.library" in said and "cut.max_pause" in said and "new clip new.mp4" in said


def test_large_words_are_rewritten_moved_and_taken_away(it, monkeypatch):
    from rushes.storyboard import large_type

    with pytest.raises(RushesError, match="no words large"):
        it.do({"do": "large_words", "part": 1, "word": "boat", "text": "Under the harbour"})
    it.prof = load("talking-head", overrides=['graphics.type.where="all"'])
    it.do = lambda *changes: steer.change(it.take, it.run, it.prof, list(changes))
    words = steer.Table(it.take, it.run, it.prof).said[A]["words"]
    block = {"t": words[0][1], "t1": words[3][2], "n": 4, "text": "The boat lay under", "dur": 1.0, "place": [0.5, 0.5]}
    monkeypatch.setattr(large_type, "placed", lambda *a: a[-1] | {A: a[-1][A] | {"type": [block]}})
    (shown,) = steer.view(it.take, it.run, it.prof)["parts"][0]["large_words"]
    assert shown["text"] == "The boat lay under" and shown["at"] >= 0

    entry = f"beats/{A}/type@{round(words[0][1] * 1000)}"
    now = lambda: steer.Table(it.take, it.run, it.prof).entries.get(entry)  # noqa: E731
    same = {"do": "large_words", "part": 1, "word": "boat"}  # any word of them names them
    it.do({**same, "text": "Under the harbour"}, {**same, "x": 0.3, "y": 0.7, "size": 1.2})
    assert now() == {"type": {"words": 4, "text": "Under the harbour", "place": [0.3, 0.7], "size": 1.2}}
    it.do({**same, "to": "off"})
    assert now()["type"]["off"] is True
    it.do({**same, "later": 0.2})  # large again
    assert "off" not in now()["type"] and now()["type"]["shift"] == 0.2
    it.do({**same, "to": "auto"})
    assert now() is None
    for bad in ({}, {"x": 0.2}, {"text": " "}, {"to": "off", "size": 1}, {"to": "larger"}):
        with pytest.raises(RushesError) as e:
            it.do({**same, **bad})
        assert "Nothing was changed" in e.value.fix


def test_every_setting_the_storyboard_reads_is_compared():
    """A new ``prof.get`` in what makes a storyboard belongs in STYLE_KEYS."""
    read = set()
    for name in ("board", "propose", "read"):
        text = (ROOT / f"src/rushes/storyboard/{name}.py").read_text(encoding="utf-8")
        read |= set(re.findall(r'(?:prof|ctx)\.(?:get|p)\("([a-z_]+(?:\.[a-z_]+)?)"', text))
    machine = {k for k in read if k.partition(".")[0] in ("hardware", "llm")}
    assert read - machine <= set(steer.STYLE_KEYS)


def test_every_change_is_documented():
    text = (ROOT / "docs/reference/storyboard-changes.md").read_text(encoding="utf-8")
    assert not [c for c in steer.CHANGES if f"`{c}`" not in text]


def test_places_agree_with_the_page(it):
    """``_place`` puts a part where the page would, also when two ranks are equal."""
    t = steer.Table(it.take, it.run, it.prof)
    for to in range(4):
        ranks = steer._place(t, A, to)
        entries = {f"order/{k}": {"rank": r} for k, r in ranks.items()}
        kept = [r["id"] for r in edits.resolve(t.doc, t.said, entries)["parts"] if r["keep"]]
        assert kept.index(A) == to


def test_an_approval_of_an_agent_does_not_stand_in_for_the_persons(it, monkeypatch):
    """The agent approved its own project; then the person asks to see the storyboard first."""
    from rushes import agent_rights, project_desk
    from rushes.pipeline import Ctx

    monkeypatch.delenv(agent_rights.ENV, raising=False)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    agent_rights._save(it.run, {"started_by": "agent", "profile": "talking-head"})
    seen = it.view()["approval"]["seen"]
    say = lambda by: approve.approve(it.take, it.run, "talking-head", seen=seen, profile=it.prof, by=by)["by"]  # noqa: E731
    ctx = Ctx(take=it.take, outdir=it.run, profile=it.prof)
    shown = lambda: project_desk.show(it.take, it.prof, it.run)  # noqa: E731
    assert say("person") == "agent" and it.view()["approval"]["state"] == "approved"
    assert approve.Gate(ctx, "ask")._refusal(ctx) is None
    approve.remember(it.take, "talking-head", "ask")
    assert (
        it.view()["approval"]["state"] == "none" and "waiting for your approval" in approve.Gate(ctx, "ask")._refusal(ctx).message
    )
    assert (shown()["storyboard"]["state"], shown()["step"], shown()["agent_may_sign"]) == ("made", "approve", False)
    with pytest.raises(RushesError, match="the person's"):
        say("person")
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert say("person") == "person"
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert it.view()["approval"]["state"] == "approved" and shown()["step"] == "run"
    monkeypatch.setenv(agent_rights.ENV, "all")
    assert say("person") == "person"  # exactly this was approved by the person, and stays so


def test_pictures_chosen_by_hand_leave_no_flash_in_the_view(it):
    """The agent's view shows them as the build lays them (#994)."""
    it.do({"do": "no_picture", "part": 2}, {"do": "no_picture", "part": 3})
    # Leave 0.85 s to the next picture, including the quiet after “harbour”.
    it.do({"do": "picture", "part": 1, "file": "low-water.mp4", "word": "harbour", "seconds": 1.1})
    it.do({"do": "picture", "part": 2, "file": "map.png"})
    a, b = (part(it.view(), k)["pictures"][0] for k in (A, B))
    assert abs(a["at"] + a["seconds"] - b["at"]) < 0.01 and "runs up to the picture next to it" in a["note"]
