"""An answer about a transition counts once, when it is given (#394). What only still stands in the feedback file never
overturns a newer choice, whichever way that was made."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import pytest

from rushes import conversation, edit_history, feedback, history, origin, review_pack
from rushes.artifacts import read_artifact, write_artifact
from rushes.cache import EditsLock
from rushes.decision_id import digest
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_feedback import _synthetic_run

# RUSHES_SEQUENCES=2048 for the long proof (a minute or two); every test run plays the first of them
SHARDS, STEPS = 8, 9
PER_SHARD = int(os.environ.get("RUSHES_SEQUENCES", "384")) // SHARDS
IDS = {"cut": "transition:4970a35f1d", "clip": "transition:aaaaaaaaaa", "ends": "transition:bbbbbbbbbb"}
STANDS = {"clip": {"join": "broll_out", "insert": "map", "t": 0.9}, "cut": {"join": "cut", "rush": "main", "t": 1.208}}
NONE = {"style": "none"}


class Video:
    """One take, its real files and its real history; the review pack is the synthetic one with two more joins, drawn as the
    last ``render`` found the edit."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("RUSHES_SETTINGS", str(tmp / "settings.toml"))
        self.take, self.run, self.pack = _synthetic_run(tmp)
        self.profile = load("talking-head")
        self.ctx = Ctx(self.take, self.run, self.profile)
        (cut,) = self.pack["transitions"]
        assert cut["id"] == IDS["cut"]
        clip = cut | {"id": IDS["clip"], "n": 2, "join": "broll_out", "insert": "map", "src": 0.9}
        clip.pop("rush")
        self.pack["transitions"] = [cut, clip, cut | {"id": IDS["ends"], "n": 3, "join": "bumper", "src": None}]
        self.captions = [c["id"] for c in self.pack["captions"]]
        self.said: list[dict] = []
        self.render()
        (self.take / "edits.json").write_text('{"schema": "rushes.edits/2"}')
        edit_history.edit_log.load(self.take)  # the history starts here: a first change by hand is a step like any other
        monkeypatch.setattr(review_pack, "build", lambda *a, **k: self.pack)
        read = lambda *a, **k: {"understood": True, "changes": self.said}  # noqa: E731
        monkeypatch.setattr(conversation.directions, "parse_to_run", read)

    def edits(self) -> dict:
        p = self.take / "edits.json"
        return read_artifact(p, "edits") if p.exists() else {}

    def looks(self) -> dict[str, dict]:
        """How the edit says each join looks; nothing for one it does not name."""
        ed = self.edits()
        rows = {("clip" if x["join"] == "broll_out" else "cut"): x for x in ed.get("transitions") or []}
        ends = (ed.get("profile") or {}).get("transitions.bumper")
        rows |= {"ends": ends} if ends else {}
        return {k: {f: x[f] for f in ("style", "duration_s") if f in x} for k, x in rows.items()}

    def render(self) -> None:
        looks = self.looks()
        for join, t in zip(IDS, self.pack["transitions"], strict=True):
            look = looks.get(join, {"style": "dissolve", "duration_s": 0.4})
            t |= {"style": look["style"], "duration_s": look.get("duration_s", 0.0), "rev": digest(look)[:8]}
        pack = {k: x for k, x in self.pack.items() if k not in ("path", "summary")}
        write_artifact(self.run / "work/draft/review.json", "review_pack", pack)

    def answer(self, join: str, look: dict, pinned: bool = False) -> dict:
        entry = {"id": IDS[join], "action": "reject"} if look == NONE else {"id": IDS[join], "action": "change", **look}
        rev = next(t["rev"] for t in self.pack["transitions"] if t["id"] == IDS[join])
        return entry | ({"rev": rev} if pinned else {})

    def file(self) -> list[dict]:
        return feedback.read_doc(self.take).get("decisions") or []

    def write(self, entries: list[dict], by_hand: bool = False, profile: dict | None = None) -> None:
        doc = {"schema": "rushes.feedback/1", "decisions": entries} | ({"profile": profile} if profile else {})
        if by_hand:
            (self.take / "feedback.json").write_text(json.dumps(doc))
        else:
            feedback.save(self.take, self.run, doc, self.profile)

    def hidden(self) -> set[str]:
        """The captions that the edit leaves out."""
        out = {c["t"] for c in self.edits().get("captions") or [] if c.get("hide")}
        return {c["id"] for c in self.pack["captions"] if c["src"] in out}

    def apply(self) -> dict:
        return feedback.apply_to_run(self.ctx, self.profile)

    def merged(self, *entries: dict) -> list[dict]:
        ids = {e["id"] for e in entries}
        return [*(e for e in self.file() if e["id"] not in ids), *entries]

    def studio(self, *entries: dict) -> dict:
        """Apply in Review: saved, applied, and what was applied leaves the file, as the studio leaves it: the reject of a
        caption stays on its list."""
        self.write(self.merged(*entries))
        got = self.apply()
        done = {a["id"] for a in got["applied"] + got["already"]} - set(self.captions)
        self.write([e for e in self.file() if e["id"] not in done])
        return got

    def chat(self, entry: dict) -> dict:
        self.said = [{"decision": entry, "say": "Changed it.", "stage": "moves"}]
        return conversation.turn(self.ctx, "change", "change this", None, None, None)["reply"]

    def by_hand(self, join: str, look: dict) -> None:
        ed = self.edits()
        if join == "ends":
            ed["profile"] = {**(ed.get("profile") or {}), "transitions.bumper": look}
        else:
            kind = STANDS[join]["join"]
            rest = [x for x in ed.get("transitions") or [] if x["join"] != kind]
            ed["transitions"] = sorted([*rest, STANDS[join] | look], key=lambda x: x["t"])  # in order, as the file is written
        (self.take / "edits.json").write_text(json.dumps({**ed, "schema": "rushes.edits/2"}))

    def go_to(self, edits: dict) -> None:
        """Go back to a finished version, as ``history.revert`` writes it."""
        with EditsLock(self.take, shared=False):
            edit_history.become(self.take, {k: v for k, v in edits.items() if k != "schema"}, "Went back", origin.who())


@pytest.fixture
def video(tmp_path, monkeypatch) -> Video:
    return Video(tmp_path, monkeypatch)


DISSOLVE = {"style": "dissolve", "duration_s": 0.4}


def test_the_four_steps_of_the_review(video) -> None:
    """Reject the dissolve, choose it again, change only a caption: the dissolve stays. ``studio`` leaves the file as the
    page does since then (ui/tests/unit/session.test.ts proves that half, and fails without it)."""
    v = video
    v.studio(v.answer("cut", NONE, pinned=True))
    v.render()
    v.studio(v.answer("cut", DISSOLVE, pinned=True))
    v.render()
    got = v.studio({"id": v.captions[0], "action": "reject"})
    assert [a["id"] for a in got["applied"]] == [v.captions[0]] and v.looks()["cut"] == DISSOLVE


@pytest.mark.parametrize("join", list(IDS))
@pytest.mark.parametrize("way", ["undo", "version", "hand", "chat", "back"])
def test_an_answer_that_still_stands_there_never_overturns_a_newer_choice(video, join: str, way: str) -> None:
    v, old = video, {"style": "dissolve", "duration_s": 0.7}
    v.by_hand(join, {"style": "dissolve", "duration_s": 0.2})
    first = v.edits()
    v.write([v.answer(join, old)], by_hand=True)
    v.apply()
    assert v.looks()[join] == old
    want = {"style": "dissolve", "duration_s": 0.2}
    if way == "undo":
        edit_history.act(v.take, "undo", by="person")
    elif way == "back":
        edit_history.act(v.take, "back", op=edit_history.START, by="person")
        want = None
    elif way == "version":
        v.go_to(first)
    elif way == "hand":
        want = {"style": "dissolve", "duration_s": 0.3}
        v.by_hand(join, want)
    else:
        want = {"style": "dissolve", "duration_s": 0.5}
        assert v.chat(v.answer(join, want))["status"] == "applied"
        v.write([v.answer(join, want), {"id": v.captions[0], "action": "approve"}], by_hand=True)
    v.write([*v.file(), {"id": v.captions[-1], "action": "reject"}], by_hand=True)
    assert [a["id"] for a in v.apply()["applied"] if a["action"] == "reject"] == [v.captions[-1]]
    assert v.looks().get(join) == want
    v.studio(v.answer(join, old))  # it stood in the file: the same words there are not a new answer...
    v.studio(v.answer(join, old))  # ...but the studio took it out, and now it is given again
    assert v.looks()[join] == old


def test_an_old_length_never_stops_an_apply(video) -> None:
    v = video
    v.write([v.answer("cut", {"duration_s": 0.3})], by_hand=True)
    v.apply()
    v.by_hand("cut", NONE)
    v.render()
    v.write([*v.file(), {"id": v.captions[0], "action": "reject"}], by_hand=True)
    assert len(v.apply()["applied"]) == 1 and v.looks()["cut"] == NONE


def test_a_length_given_again_to_a_straight_cut_is_refused_when_it_is_saved(video) -> None:
    v = video
    v.studio(v.answer("cut", {"duration_s": 0.3}))
    v.by_hand("cut", NONE)
    v.render()
    with pytest.raises(feedback.RushesError, match="straight cut has no length"):
        v.studio(v.answer("cut", {"duration_s": 0.3}))
    assert v.studio({"id": v.captions[0], "action": "reject"})["applied"]


def after(v: Video, *steps: dict) -> dict:
    """The look of the cut once a caption was rejected in Review, which asks for nothing about the cut."""
    v.studio(*steps, {"id": v.captions[-1], "action": "reject"})
    return v.looks()["cut"]


SHORT = {"style": "dissolve", "duration_s": 0.2}


@pytest.mark.parametrize("more", [{"note": "change"}, {"duration_s": 1}])
def test_a_page_that_writes_an_old_answer_in_its_own_way_gives_nothing_anew(video, more: dict) -> None:
    v, old = video, video.answer("cut", {"style": "dissolve", "duration_s": 1.0})
    v.write([old], by_hand=True)
    v.apply()
    v.by_hand("cut", SHORT)
    assert after(v, old | more) == SHORT


def test_a_value_written_as_a_whole_number_is_the_same_value(video) -> None:
    v = video
    v.write([], profile={"transitions.bumper": {"style": "dissolve", "duration_s": 1.0}})
    v.apply()
    v.by_hand("ends", SHORT)
    v.write([], profile={"transitions.bumper": {"style": "dissolve", "duration_s": 1}})
    v.apply()
    assert v.looks()["ends"] == SHORT


def test_a_message_said_twice_and_taken_back_once_is_an_old_answer(video) -> None:
    v = video
    v.studio(v.answer("cut", DISSOLVE))
    v.chat(v.answer("cut", NONE))
    edit_history.act(v.take, "undo", by="person")
    reply = v.chat(v.answer("cut", NONE))
    conversation.turn(v.ctx, "undo", "Undo", None, None, reply["id"])
    assert after(v) == DISSOLVE


def test_a_page_that_saves_a_message_does_not_keep_it_from_being_taken_back(video) -> None:
    v = video
    v.by_hand("cut", SHORT)
    reply = v.chat(v.answer("cut", DISSOLVE))
    v.write([*(e | {"note": "change"} for e in v.file()), {"id": v.captions[0], "action": "approve"}])
    conversation.turn(v.ctx, "undo", "Undo", None, None, reply["id"])
    assert after(v) == SHORT


def test_messages_taken_back_one_after_the_other_leave_an_old_answer(video) -> None:
    v = video
    replies = [v.chat(v.answer("cut", look)) for look in (NONE, SHORT, NONE)]
    for reply in replies[:0:-1]:
        conversation.turn(v.ctx, "undo", "Undo", None, None, reply["id"])
    assert v.looks()["cut"] == NONE
    v.by_hand("cut", DISSOLVE)
    assert after(v) == DISSOLVE


def test_an_answer_that_still_waits_outlives_a_message_that_is_taken_back(video) -> None:
    v = video
    v.studio(v.answer("cut", NONE))
    v.by_hand("cut", SHORT)
    v.write([v.answer("cut", NONE)])  # saved, not applied
    reply = v.chat(v.answer("cut", DISSOLVE))
    conversation.turn(v.ctx, "undo", "Undo", None, None, reply["id"])
    assert v.looks()["cut"] == SHORT and after(v) == NONE


def test_another_profile_does_not_apply_it_once_more(video) -> None:
    v = video
    v.run = v.take / "_rushes" / "one"
    v.ctx = Ctx(v.take, v.run, v.profile)
    v.render()
    v.write([v.answer("cut", NONE)], by_hand=True)
    v.apply()
    v.by_hand("cut", SHORT)
    v.run = v.take / "_rushes" / "two"
    v.ctx = Ctx(v.take, v.run, v.profile)
    v.render()
    assert after(v) == SHORT
    v.studio(v.answer("cut", NONE))
    assert v.looks()["cut"] == NONE


def _profiles(v: Video) -> dict[str, tuple[Path, Ctx]]:
    runs = {name: v.take / "_rushes" / name for name in ("one", "two")}
    return {name: (run, Ctx(v.take, run, v.profile)) for name, run in runs.items()}


@pytest.mark.parametrize("back", ["one", "two"])
def test_taken_out_and_put_back_by_hand_with_two_profiles(video, back: str) -> None:
    """Applied in the first profile, taken out while the second one applies, and put back: a new answer in either."""
    v, at = video, _profiles(video)
    v.run, v.ctx = at["one"]
    v.render()
    v.write([v.answer("cut", NONE)], by_hand=True)
    v.apply()
    v.by_hand("cut", SHORT)
    v.run, v.ctx = at["two"]
    v.render()
    v.write([], by_hand=True)
    v.apply()
    v.write([v.answer("cut", NONE)], by_hand=True)
    v.run, v.ctx = at[back]
    v.apply()
    assert v.looks()["cut"] == NONE
    v.by_hand("cut", SHORT)
    for v.run, v.ctx in at.values():  # and once only
        v.apply()
        assert v.looks()["cut"] == SHORT


DAMAGED = [
    b"\xff\xfe{",
    b"[]",
    b"{",
    b'{"applied": [3]}',
    b'{"applied": 3}',
    b'{"schema": "rushes.feedback_log/9", "applied": []}',
]


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_damaged_log_of_another_profile_stops_nothing(video, damage: bytes) -> None:
    v = video
    v.run, v.ctx = _profiles(v)["one"]
    v.render()
    other = v.take / "_rushes" / "two" / feedback.LOG_FILE
    other.parent.mkdir(parents=True)
    other.write_bytes(damage)
    v.studio(v.answer("cut", NONE))
    assert v.looks()["cut"] == NONE and other.read_bytes() == damage


@pytest.mark.parametrize("damage", DAMAGED)
def test_a_damaged_log_of_its_own_says_so(video, damage: bytes) -> None:
    v = video
    v.write([v.answer("cut", NONE)])
    (v.run / feedback.LOG_FILE).write_bytes(damage)
    with pytest.raises(feedback.RushesError):
        v.apply()


def test_a_save_while_an_apply_reads_gives_nothing_anew(video, monkeypatch) -> None:
    v = video
    v.write([v.answer("cut", NONE)])
    v.apply()
    v.by_hand("cut", SHORT)
    build = review_pack.build

    def meanwhile(*a, **k) -> dict:
        v.write([])
        return build(*a, **k)

    monkeypatch.setattr(review_pack, "build", meanwhile)
    v.apply()
    assert v.looks()["cut"] == SHORT


@pytest.mark.parametrize("value", [False, True])
def test_an_apply_without_it_between_two_files_written_by_hand(video, value: bool) -> None:
    """Nobody saves anything: only the log can tell that the answer was gone for a while."""
    v, old = video, {"style": "dissolve", "duration_s": 0.7}
    file = ([], True, {"transitions.bumper": old}) if value else ([v.answer("ends", old)], True)
    v.write(*file)
    v.apply()
    v.by_hand("ends", NONE)
    v.apply()
    assert v.looks()["ends"] == NONE
    v.write([], by_hand=True)
    v.apply()
    v.write(*file)
    v.apply()
    assert v.looks()["ends"] == old


def test_taken_out_by_hand_and_put_back_by_hand_is_given_again(video) -> None:
    v = video
    v.write([v.answer("cut", NONE)])
    v.apply()
    v.by_hand("cut", SHORT)
    v.write([], by_hand=True)
    v.write([{"id": v.captions[0], "action": "approve"}])
    v.write([v.answer("cut", NONE)], by_hand=True)
    v.apply()
    assert v.looks()["cut"] == NONE


def test_an_answer_an_agent_applied_directly_can_be_given_in_the_file(video) -> None:
    v = video
    suggest = lambda: feedback.apply_to_run(v.ctx, v.profile, decisions=[v.answer("cut", NONE)])  # noqa: E731
    suggest()
    assert v.looks()["cut"] == NONE
    v.by_hand("cut", SHORT)
    suggest()  # by the next run: it was suggested once, and a person chose something else since
    assert v.looks()["cut"] == SHORT
    v.write([v.answer("cut", NONE)], by_hand=True)
    v.apply()
    assert v.looks()["cut"] == NONE


def test_a_suggestion_leaves_a_look_chosen_by_hand(video) -> None:
    v = video
    v.by_hand("cut", SHORT)
    feedback.apply_to_run(v.ctx, v.profile, decisions=[v.answer("cut", NONE)])
    assert v.looks()["cut"] == SHORT


def test_a_value_that_only_stands_in_the_file_is_reported_as_applied_already(video) -> None:
    """So the page takes it off its list."""
    v = video
    v.write([], profile={"transitions.bumper": SHORT})
    v.apply()
    got = v.apply()
    assert [a["id"] for a in got["already"]] == ["profile:transitions.bumper"] and not got["changes"]


def test_the_same_message_twice_counts_twice(video) -> None:
    v = video
    v.chat(v.answer("cut", NONE))
    v.by_hand("cut", DISSOLVE)
    assert v.chat(v.answer("cut", NONE))["status"] == "applied" and v.looks()["cut"] == NONE


def test_a_message_that_is_taken_back_brings_no_old_answer_back(video) -> None:
    v = video
    v.studio(v.answer("cut", DISSOLVE))
    v.write([v.answer("cut", NONE)])
    v.apply()
    v.by_hand("cut", {"style": "dissolve", "duration_s": 0.2})
    reply = v.chat(v.answer("cut", {"style": "dissolve", "duration_s": 0.9}))
    v.studio({"id": v.captions[0], "action": "reject"})  # Review takes what the message wrote out of the file
    conversation.turn(v.ctx, "undo", "Undo", None, None, reply["id"])
    assert v.looks()["cut"] == {"style": "dissolve", "duration_s": 0.2} and v.answer("cut", NONE) in v.file()
    v.studio({"id": v.captions[-1], "action": "reject"})
    assert v.looks()["cut"] == {"style": "dissolve", "duration_s": 0.2}


@pytest.mark.parametrize("before", [None, {"style": "dissolve", "duration_s": 0.7}])
def test_a_value_for_the_intro_and_outro_counts_once_too(video, before: dict | None) -> None:
    """Also one that asked for what the edit had already."""
    v, old = video, {"style": "dissolve", "duration_s": 0.7}
    if before:
        v.by_hand("ends", before)
    v.write([], by_hand=True, profile={"transitions.bumper": old})
    v.apply()
    v.by_hand("ends", NONE)
    v.apply()
    assert v.looks()["ends"] == NONE
    v.write([])
    v.write([], profile={"transitions.bumper": old})
    v.apply()
    assert v.looks()["ends"] == old


def test_a_look_before_saving_knows_what_is_given_again(video) -> None:
    v = video
    v.studio(v.answer("cut", NONE))
    v.by_hand("cut", DISSOLVE)
    look = lambda *entries: feedback.apply_to_run(  # noqa: E731
        v.ctx, v.profile, dry_run=True, direction={"schema": "rushes.feedback/1", "decisions": list(entries)}
    )
    assert look(v.answer("cut", NONE))["edits_changed"]
    v.write([v.answer("cut", NONE)])
    v.apply()
    v.by_hand("cut", DISSOLVE)
    assert not look(v.answer("cut", NONE))["edits_changed"]


def test_going_back_to_a_version_is_the_step_the_random_test_takes() -> None:
    import inspect

    assert "edit_history.become(take, edits" in inspect.getsource(history.revert)


class Person:
    """The model: what somebody last chose for each join. Every change is a state on a pile; undo takes the top one off and
    redo puts it back, nothing else is known of the program."""

    def __init__(self) -> None:
        self.pile: list[dict] = [{}]
        self.off: list[list[dict]] = []

    @property
    def now(self) -> dict:
        return self.pile[-1]

    def choose(self, new: dict) -> None:
        if new != self.now:
            self.pile.append(new)
            self.off = []

    def undo(self, n: int = 1) -> None:
        if n and len(self.pile) > n:
            self.pile, gone = self.pile[:-n], self.pile[-n:]
            self.off.append(gone)

    def redo(self) -> None:
        if self.off:
            self.pile += self.off.pop()


def play(v: Video, rng: random.Random) -> list[str]:
    """One sequence of ``STEPS`` steps, checked after each against the model. Returns what was done."""
    p, told, chats, hidden = Person(), [], [], set()
    versions: list[tuple[dict, dict]] = [({}, {})]

    def other() -> list[dict]:
        """A caption taken out as well: any Apply can carry one."""
        left = [c for c in v.captions if c not in hidden]
        if not left or rng.random() < 0.6:
            return []
        hidden.add(left[0])
        return [{"id": left[0], "action": "reject"}]

    def choose(join: str) -> dict:
        now = p.now.get(join, NONE)
        drawn = next(t for t in v.pack["transitions"] if t["id"] == IDS[join])
        base = now["style"] if now != NONE else drawn["style"]
        if base != "none" and rng.random() < 0.25:
            return {"duration_s": rng.choice([0.3, 0.6])}
        return rng.choice([NONE, NONE, {"style": "dissolve", "duration_s": 0.3}, {"style": "dissolve", "duration_s": 0.6}])

    def result(join: str, look: dict) -> dict:
        if "style" in look:
            return look
        now = p.now.get(join, NONE)
        drawn = next(t for t in v.pack["transitions"] if t["id"] == IDS[join])
        return {"style": now["style"] if now != NONE else drawn["style"], **look}

    for _ in range(STEPS):
        join = rng.choice(list(IDS))
        way = rng.choice(["studio"] * 3 + ["command"] * 3 + ["file", "chat", "chat", "chat", "unchat", "unchat", "undo", "redo", "back", "version", "hand",
                                                             "only", "only", "render"])  # fmt: skip
        told.append(way)
        if way in ("studio", "command", "file", "chat"):
            look = choose(join)
            entry = v.answer(join, look, pinned=rng.random() < 0.3)
            told[-1] += f" {join} {entry}"
            new = way == "chat" or entry not in v.file()  # word for word in the file already: nobody gave it now
            chosen = {**p.now, join: result(join, look)} if new else p.now
            if way == "chat":
                p.choose(chosen)
                reply = v.chat(entry)
                chats = [*chats, reply["id"]] if reply["status"] == "applied" else []
            else:
                extra = other()
                p.choose(chosen)
                if way == "studio":
                    v.studio(entry, *extra)
                else:
                    v.write(v.merged(entry, *extra), by_hand=way == "file")
                    v.apply()
                for e in extra:
                    p.choose({**p.now, e["id"]: True})
        elif way == "only":  # the step that let an old answer through: nothing about a transition is asked for
            extra = other()
            v.write([*v.file(), *extra], by_hand=rng.random() < 0.5)
            v.apply()
            for e in extra:
                p.choose({**p.now, e["id"]: True})
        elif way == "undo":
            edit_history.act(v.take, "undo", by="person")
            p.undo()
        elif way == "unchat" and chats:
            conversation.turn(v.ctx, "undo", "Undo", None, None, chats.pop())
            p.undo()
        elif way == "redo":
            edit_history.act(v.take, "redo", by="person")
            p.redo()
        elif way == "back":
            n = rng.randrange(1, 4)
            ops = [c["op"] for c in edit_history.view(edit_history.edit_log.load(v.take))["changes"] if c["state"] == "on"]
            if n < len(ops):
                edit_history.act(v.take, "back", op=ops[-n - 1], by="person")
                p.undo(n)
        elif way == "version":
            edits, chose = rng.choice(versions)
            v.go_to(edits)
            p.choose(chose)
        elif way == "hand":
            look = rng.choice([NONE, {"style": "dissolve", "duration_s": 0.5}])
            v.by_hand(join, look)
            p.choose({**p.now, join: look})
            edit_history.edit_log.load(v.take)
        elif way == "render":
            v.render()
            versions.append((v.edits(), p.now))
        if way not in ("chat", "unchat"):
            chats = []  # a message is taken back only while nothing came after it
        assert v.looks() == {k: x for k, x in p.now.items() if k in IDS}, "\n".join(told)
        assert v.hidden() == {k for k in p.now if k in v.captions}, "\n".join(told)
    return told


@pytest.mark.parametrize("shard", range(SHARDS))
def test_the_edit_is_what_the_person_last_chose(tmp_path_factory, monkeypatch, shard: int) -> None:
    ways: set[str] = set()
    for n in range(PER_SHARD):
        with monkeypatch.context() as m:
            v = Video(tmp_path_factory.mktemp("v"), m)
            ways |= {w.split()[0] for w in play(v, random.Random(shard * PER_SHARD + n))}
    assert len(ways) == 12
