"""What was undone never comes back (#394, #388): a table of every kind of decision times every order of saying it, saving,
undoing and applying, on one page or two and in one profile or two. What only still stands in the feedback file is no new
answer; the same thing said again is one."""

from __future__ import annotations

import copy
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from rushes import conversation, edit_history, feedback, review_pack
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_feedback import _synthetic_run

BASE = {"n": 1, "anchor": "take", "rev": "00000001", "stale": False, "reason": "why", "out0": 0.6, "out1": 1.0}
CLIP = BASE | {"id": "broll:aaaaaaaaaa", "key": ["map", 1316], "insert": "map", "src": 1.316, "ref": "broll:aaaaaaaaaa"}
CARD = BASE | {"id": "card:bbbbbbbbbb", "key": ["https://example.org", 1316], "url": "https://example.org", "src": 1.316}
MOVE = BASE | {"id": "move:cccccccccc", "key": ["punch-in", "main", 1316], "kind": "punch-in", "src": 1.316}
FACE = BASE | {"id": "layout:dddddddddd", "key": [1316], "kind": "face", "src": 1.316}
MUSIC = BASE | {"id": "music:eeeeeeeeee", "key": ["body"], "kind": "music", "choice": "bed"}
SOUND = BASE | {"id": "sfx:ffffffffff", "key": ["chapter", 1316], "kind": "sfx", "choice": "whoosh"}

SPLIT = BASE | {"id": "split:9999999999", "key": ["main", 1208], "kind": "J", "frames": 4}


def _entries(pack: dict) -> dict[str, dict]:
    """One answer of every kind, with whole numbers where a page writes them differently (1.0 and 1)."""
    first, last = pack["cuts"]
    words, title = {"text": "ROBOT WORDS"}, {"title": "Robots"}
    asks = {
        "caption": (pack["captions"][0], words),
        "caption hidden": (pack["captions"][0], None),
        "chapter title": (pack["chapters"][1], title),
        "chapter": (pack["chapters"][1], None),
        "clip length": (CLIP, {"hold": 2.0}),
        "clip start": (CLIP, {"time": 1.0}),
        "clip": (CLIP, None),
        "dragged edge": (last, {"edges": {"src1": 3.0}}),
        "word": (first, {"words": {"out": [first["words"][0]["ref"]]}}),
        "piece": (first, None),
        "removed sentence": (pack["removed"][0], None),
        "picture": (pack["graphics"][0], {"params": {"label": "ROBOTS"}, "hold": 3.0}),
        "picture taken out": (pack["graphics"][0], None),
        "source card": (CARD, None),
        "camera": (MOVE, {"params": {"centre": [0.0, 1.0], "scale": 2.0}}),
        "full frame": (FACE, None),
        "overlay": (pack["overlays"][0], {"params": {"size": 0.3}}),
        "music": (MUSIC, None),
        "sound": (SOUND, None),
        "sound first": (SPLIT, None),
        "transition": (pack["transitions"][0], {"style": "dissolve", "duration_s": 1.0}),
        "straight cut": (pack["transitions"][0], None),
    }
    return {
        kind: {
            "id": e["id"],
            "rev": e["rev"],
            "key": e["key"],
            **({"action": "reject"} if ask is None else {"action": "change", **ask}),
        }
        for kind, (e, ask) in asks.items()
    }


VALUE = "value of the video"  # a setting for this video: it stands under ``profile`` in the feedback file
KINDS = ["caption", "caption hidden", "chapter title", "chapter", "clip length", "clip start", "clip", "dragged edge", "word",
         "piece", "removed sentence", "picture", "picture taken out", "source card", "camera", "full frame", "overlay",
         "music", "sound", "sound first", "transition", "straight cut", VALUE]  # fmt: skip


class Project:
    """A take with its real files and history; the review pack does not change, as before the video is made again."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RUSHES_SETTINGS", str(tmp / "settings.toml"))
        self.take, self.made, self.pack = _synthetic_run(tmp)
        self.pack |= {
            "broll": [CLIP],
            "cards": [CARD],
            "moves": [MOVE],
            "layout": [FACE],
            "sound": [MUSIC, SOUND],
            "joins": [SPLIT],
        }
        self.profile = load("talking-head")
        self.entries = _entries(self.pack)
        self.other = {"id": self.pack["captions"][-1]["id"], "action": "reject"}
        self.said: list[dict] = []
        self.sees: str | None = None  # the version of the file the page has read
        (self.take / "edits.json").write_text('{"schema": "rushes.edits/2"}')
        edit_history.edit_log.load(self.take)
        monkeypatch.setattr(review_pack, "build", lambda *a, **k: copy.deepcopy(self.pack))
        read = lambda *a, **k: {"understood": True, "changes": self.said}  # noqa: E731
        monkeypatch.setattr(conversation.directions, "parse_to_run", read)
        self.opened("one")

    def opened(self, name: str) -> None:
        self.run = self.take / "_rushes" / name
        self.ctx = Ctx(self.take, self.run, self.profile)
        shutil.copytree(self.made, self.run, dirs_exist_ok=True)
        seen = {k: v for k, v in self.pack.items() if k not in ("path", "summary")}
        (self.run / "work/draft/review.json").write_text(json.dumps(seen))

    def edits(self) -> dict:
        doc = read_artifact(self.take / "edits.json", "edits")
        return {k: v for k, v in doc.items() if k != "schema" and v not in ([], {})}

    def doc(self) -> dict:
        return {k: v for k, v in feedback.read_doc(self.take).items() if v}

    def ask(self, kind: str) -> dict:
        return {"profile": {"cut.max_pause": 1.0}} if kind == VALUE else {"decision": copy.deepcopy(self.entries[kind])}

    def chat(self, kind: str) -> str:
        self.said = [{**self.ask(kind), "say": "Changed it.", "stage": "captions"}]
        reply = conversation.turn(self.ctx, "change", "change this", None, None, None)["reply"]
        assert reply["status"] == "applied"
        return reply["id"]

    def unchat(self, message: str) -> None:
        conversation.turn(self.ctx, "undo", "Undo", None, None, message)

    def step(self, action: str) -> None:
        assert edit_history.act(self.take, action, by="person")["changed"]

    def reads(self) -> None:
        self.sees = feedback.rev(self.take)

    def page(self, *more: dict, doc: dict | None = None) -> None:
        """A page saves everything it lists, in its own way: a note on each answer, no key, 1 where the file says 1.0."""
        doc = json.loads(
            json.dumps(doc or self.doc()), parse_float=lambda s: int(float(s)) if float(s).is_integer() else float(s)
        )
        rows = [{"note": "change", **{k: v for k, v in e.items() if k != "key"}} for e in doc.get("decisions") or []]
        ids = {e["id"] for e in more}
        file = doc | {"decisions": [*(e for e in rows if e["id"] not in ids), *more]}
        feedback.save(self.take, self.run, file, self.profile, self.sees)
        self.reads()

    def write(self, kind: str, by_hand: bool = False) -> None:
        """The answer in the feedback file, as Review or a person with an editor puts it there."""
        ask = self.ask(kind)
        doc = {"schema": "rushes.feedback/1", "decisions": [], "notes": []}
        doc |= {"profile": ask["profile"]} if kind == VALUE else {"decisions": [ask["decision"]]}
        if by_hand:
            write_artifact(self.take / feedback.FILE, "feedback", doc)
        else:
            feedback.save(self.take, self.run, doc, self.profile)

    def apply(self) -> dict:
        return feedback.apply_to_run(self.ctx, self.profile)


@pytest.fixture
def project(tmp_path, monkeypatch) -> Project:
    return Project(tmp_path, monkeypatch)


# Every order ends with the answer undone; the last Apply, which carries something else, must leave it so.
def chat_undo(p: Project, kind: str) -> None:
    p.unchat(p.chat(kind))


def chat_save_undo(p: Project, kind: str) -> None:
    """The order of the review."""
    said = p.chat(kind)
    p.page()
    p.unchat(said)


def chat_save_apply_undo(p: Project, kind: str) -> None:
    said = p.chat(kind)
    p.page()
    p.apply()
    p.unchat(said)


def chat_twice_undo_both(p: Project, kind: str) -> None:
    first = p.chat(kind)
    p.unchat(first)
    second = p.chat(kind)
    p.page()
    p.unchat(second)


def chat_step_back(p: Project, kind: str) -> None:
    p.chat(kind)
    p.step("undo")


def chat_save_step_back(p: Project, kind: str) -> None:
    p.chat(kind)
    p.page()
    p.step("undo")


def chat_step_back_save(p: Project, kind: str) -> None:
    p.chat(kind)
    p.step("undo")
    p.page()


def review_step_back(p: Project, kind: str) -> None:
    p.write(kind)
    p.apply()
    p.step("undo")


def review_apply_twice_step_back(p: Project, kind: str) -> None:
    p.write(kind)
    p.apply()
    p.apply()
    p.step("undo")
    p.apply()


def file_step_back_save(p: Project, kind: str) -> None:
    p.write(kind, by_hand=True)
    p.apply()
    p.step("undo")
    p.page()


def review_step_back_and_forth(p: Project, kind: str) -> None:
    p.write(kind)
    p.apply()
    for action in ("undo", "redo", "undo"):
        p.step(action)


def second_page_saves_late(p: Project, kind: str) -> None:
    """Another page read the file while the answer was in it: its save is refused, and it reads again."""
    said = p.chat(kind)
    p.reads()
    late = p.doc()
    p.unchat(said)
    with pytest.raises(feedback.Changed):
        p.page(doc=late)
    p.reads()
    p.page()


def second_page_saves_between(p: Project, kind: str) -> None:
    said = p.chat(kind)
    p.reads()
    p.page({"id": p.pack["captions"][-1]["id"], "action": "approve"})
    p.page()
    p.unchat(said)


def other_profile_after_chat(p: Project, kind: str) -> None:
    said = p.chat(kind)
    p.page()
    p.opened("two")
    p.apply()
    p.opened("one")
    p.unchat(said)
    p.opened("two")


def other_profile_after_step_back(p: Project, kind: str) -> None:
    p.chat(kind)
    p.page()
    p.step("undo")
    p.opened("two")


def other_profile_applies_first(p: Project, kind: str) -> None:
    p.write(kind)
    p.apply()
    p.opened("two")
    p.apply()
    p.step("undo")
    p.apply()
    p.opened("one")


ORDERS: list[Callable[[Project, str], None]] = [
    chat_undo, chat_save_undo, chat_save_apply_undo, chat_twice_undo_both, chat_step_back, chat_save_step_back,
    chat_step_back_save, review_step_back, review_apply_twice_step_back, file_step_back_save, review_step_back_and_forth,
    second_page_saves_late, second_page_saves_between, other_profile_after_chat, other_profile_after_step_back,
    other_profile_applies_first,
]  # fmt: skip


@pytest.mark.parametrize("order", ORDERS, ids=lambda f: f.__name__)
@pytest.mark.parametrize("kind", KINDS)
def test_what_was_undone_never_comes_back(project: Project, kind: str, order: Callable[[Project, str], None]) -> None:
    p = project
    p.write(kind)
    p.apply()
    asked = p.edits()
    assert asked, "the answer changes the edit"
    p.step("undo")
    feedback.save(p.take, p.run, {"decisions": []}, p.profile)
    assert not p.edits()

    order(p, kind)
    assert not p.edits(), "it is undone"
    p.reads()
    p.page(p.other)
    p.apply()
    hidden = {"t": p.pack["captions"][-1]["src"], "hide": True}
    assert p.edits() == {"captions": [hidden]}
    p.apply()
    assert p.edits() == {"captions": [hidden]}

    p.step("undo")  # the caption too
    p.chat(kind)  # said again: a new answer
    assert p.edits() == asked


@pytest.mark.parametrize("text", ["remove this caption", "bigger captions"])
def test_a_note_that_was_undone_stays_undone_until_it_is_said_again(project: Project, text: str) -> None:
    p = project
    note = {"t": 0.9, "text": text}
    p.page(doc={"decisions": [], "notes": [note]})
    p.apply()
    done = p.edits()
    assert done
    p.step("undo")
    p.page({"id": p.pack["captions"][0]["id"], "action": "approve"})
    p.apply()
    assert not p.edits()
    p.page(doc={"decisions": []})
    p.page(doc={"decisions": [], "notes": [note]})
    p.apply()
    assert p.edits() == done


def test_a_note_for_every_video_reaches_each_profile(project: Project, monkeypatch) -> None:
    """It goes into the profile and not into the edit, so what another profile's run did says nothing."""
    p, wrote = project, []
    monkeypatch.setattr(feedback, "write_always", lambda base, always, take: wrote.append([a["key"] for a in always]) or [])
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "0")
    p.page(doc={"decisions": [], "notes": [{"t": 0.0, "text": "bigger captions", "scope": "always"}]})
    p.apply()
    p.apply()
    p.opened("two")
    p.apply()
    assert wrote[0] and wrote == [wrote[0], [], wrote[0]]


def test_a_log_from_before_still_knows_what_was_applied(project: Project) -> None:
    """Its entries were named with their notes and whole numbers as they were written."""
    p = project
    entry = p.entries["clip length"] | {"hold": 2, "note": "change"}
    p.write("clip length", by_hand=True)
    write_artifact(p.take / feedback.FILE, "feedback", {"decisions": [entry], "notes": []})
    p.apply()
    log = read_artifact(p.run / feedback.LOG_FILE, "feedback_log")
    old = review_pack.digest(entry)[:16]
    assert old != feedback.entry_fp(entry) == log["applied"][0]["entry"]
    log["applied"][0]["entry"] = old
    write_artifact(p.run / feedback.LOG_FILE, "feedback_log", log)
    write_artifact(p.take / feedback.BY_FILE, "feedback_by", {"entries": {old: "agent"}})
    p.step("undo")
    p.reads()
    p.page()
    assert set(feedback.authors(p.take).values()) == {"agent"}
    p.apply()
    assert not p.edits()
    p.opened("two")
    p.apply()
    assert not p.edits()


@pytest.mark.parametrize("kind", ["caption", "clip length"])
@pytest.mark.parametrize("note", [{}, {"note": "longer"}])
def test_an_answer_from_before_that_a_page_wrote_again(project: Project, kind: str, note: dict) -> None:
    """The page left out the key the old name was made with, wrote 2 for 2.0, and added a note where there was none."""
    p = project
    entry = p.entries[kind] | note
    write_artifact(p.take / feedback.FILE, "feedback", {"decisions": [entry], "notes": []})
    p.apply()
    path = p.run / feedback.LOG_FILE
    path.write_text(path.read_text().replace(feedback.entry_fp(entry), review_pack.digest(entry)[:16]))
    p.step("undo")
    p.page(p.other)
    p.apply()
    assert "ROBOT WORDS" not in str(p.edits()) and "broll" not in p.edits()


def test_a_value_from_before_that_another_one_replaced_can_be_given_again(project: Project) -> None:
    p = project
    for value in (1.0, 2.0):
        write_artifact(p.take / feedback.FILE, "feedback", {"profile": {"cut.max_pause": value}})
        p.apply()
    path = p.run / feedback.LOG_FILE
    log = json.loads(path.read_text())
    for row in log["settings"]:
        row.pop("left", None)  # a log from before does not say it
    path.write_text(json.dumps(log))
    (p.take / feedback.BY_FILE).unlink()
    write_artifact(p.take / feedback.FILE, "feedback", {"profile": {"cut.max_pause": 1.0}})
    p.apply()
    assert p.edits()["profile"]["cut.max_pause"] == 1.0


def test_an_older_answer_does_not_return_under_a_newer_one(project: Project) -> None:
    """Saved words, other words in the chat, and then words of the page that are not applied yet: undoing the message leaves
    the newest in the file."""
    p = project
    caption = p.entries["caption"]
    p.page(caption | {"text": "First"})
    said = p.chat("caption")
    p.reads()
    p.page(caption | {"text": "Newest"})
    p.unchat(said)
    assert [e["text"] for e in p.doc()["decisions"]] == ["Newest"]


def test_a_page_of_another_profile_can_save_what_was_applied_in_the_first(project: Project) -> None:
    p = project
    p.write("piece")
    p.apply()
    p.opened("two")
    p.pack["cuts"] = p.pack["cuts"][1:]  # its video has other pieces
    p.opened("two")
    p.reads()
    p.page({"id": p.pack["captions"][0]["id"], "action": "approve"})
    assert len(p.doc()["decisions"]) == 2


def test_a_message_from_before_can_still_be_taken_back(project: Project) -> None:
    """Its row had the old name when the message was sent, and an Apply since gave it the new one."""
    p = project
    said = p.chat("clip length")
    entry = p.entries["clip length"]
    old = review_pack.digest(entry | {"hold": 2})[:16]
    log = json.loads((p.run / feedback.LOG_FILE).read_text())
    receipts = list((p.take.parent / "thread-undo").glob("*.json"))
    assert len(receipts) == 1
    for path in (p.run / feedback.LOG_FILE, *receipts):
        path.write_text(path.read_text().replace(log["applied"][-1]["entry"], old))
    p.page(p.other)
    p.apply()
    p.unchat(said)
    assert "broll" not in p.edits()


def test_a_suggestion_that_was_taken_back_is_not_put_in_by_the_next_run(project: Project) -> None:
    p, cut = project, project.entries["piece"]
    put = lambda **k: feedback.apply_to_run(p.ctx, p.profile, decisions=[dict(cut)], **k)["edits_changed"]  # noqa: E731
    assert put()
    p.step("undo")
    assert not put() and not p.edits()
    p.step("redo")
    assert p.edits()
    edit_history.become(p.take, {}, "Went back", "person")  # to a version from before it
    assert not put() and not p.edits()
    p.opened("two")
    assert not put() and not p.edits()


def test_a_suggestion_does_not_overturn_what_a_person_answered(project: Project) -> None:
    p = project
    mine = p.entries["clip length"] | {"hold": 3.0}
    feedback.apply_to_run(p.ctx, p.profile, decisions=[p.entries["clip length"]])
    p.page(mine)
    p.apply()
    p.page(doc={"decisions": []})
    feedback.apply_to_run(p.ctx, p.profile, decisions=[p.entries["clip length"]])
    assert p.edits()["broll"][0]["hold"] == 3.0


def test_two_chapters_named_at_once_are_undone_at_once(project: Project) -> None:
    """The first change of a chapter writes the whole list: half of it would leave a video with one chapter."""
    p = project
    both = [{"id": c["id"], "action": "change", "title": f"Robots {c['n']}"} for c in p.pack["chapters"]]
    p.page(*both)
    p.apply()
    assert [c["title"] for c in p.edits()["chapters"]] == ["Robots 1", "Robots 2"]
    p.step("undo")
    assert not p.edits()
