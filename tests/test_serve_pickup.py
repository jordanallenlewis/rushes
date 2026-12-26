"""rushes serve: a change made while a run works is kept, picked up, or answered with why not (rushes.serve.pickup, #1050)."""

import json
import sys
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.contract import RushesError
from rushes.serve import pickup

from .test_feedback import _fixed_edit
from .test_review_pack import _write_run
from .test_serve_api import AUTH, make_client

# each start takes the next line of plan.json: the step it does, and whether it ends by itself
FAKE = r"""
import json, os, pathlib, sys, time
argv = sys.argv[1:]
here = pathlib.Path(sys.argv[0]).parent
kind, _, fd = argv[argv.index("--events") + 1].partition(":")
if kind == "handle":
    import msvcrt
    fd = msvcrt.open_osfhandle(int(fd), 0)
fd = int(fd)
say = lambda **k: os.write(fd, (json.dumps({"schema": "rushes.event/1", "seq": 0, "t": 0, "run": "fake", **k}) + "\n").encode())
starts = json.loads((here / "starts.json").read_text())
starts.append(argv)
whole = lambda name, text: ((here / (name + ".new")).write_text(text), os.replace(here / (name + ".new"), here / name))
whole("starts.json", json.dumps(starts))  # it can be stopped at any moment
edits = pathlib.Path(argv[argv.index("run") + 1]) / "edits.json"
whole(f"edits-{len(starts)}.json", edits.read_text() if edits.exists() else "{}")  # what this video will have
steps = [*json.loads((here / "plan.json").read_text()), *([[]] * 99)][len(starts) - 1]
say(type="run_start", stage=None)
for stage in steps:
    stage, _, secs = stage.partition(":")  # "render:0.4": it takes that long
    say(type="start", stage=stage)
    over = time.time() + float(secs or 1e9)
    while not (here / f"finish-{stage}").exists() and time.time() < over:
        time.sleep(0.02)
    say(type="done", stage=stage)
print(json.dumps({"rushes_json": 1, "command": "run", "ok": True, "data": {}, "error": None, "warnings": []}))
"""


@pytest.fixture
def root(tmp_path, monkeypatch):
    from rushes.review_pack import build

    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))  # the notes for Undo are kept beside it

    take = tmp_path / "root" / "take1"
    take.mkdir(parents=True)
    (take / "take.mp4").write_bytes(b"\x00")
    run = take / "_rushes" / "talking-head"
    _write_run(run, _fixed_edit(), [(0, 1, 30, "link-card", "docs", False)], [0])
    build(run, take=take)
    yield tmp_path / "root"
    for step in ("transcribe", "matte", "render"):  # a test that failed leaves no run behind
        (tmp_path / f"finish-{step}").write_text("")


@pytest.fixture
def patch():
    """A patch a test can take back in the middle, without the settings of ``root``."""
    with pytest.MonkeyPatch.context() as own:
        yield own


class Box:
    """A server whose runs do the steps they are told to, until they are told to finish."""

    def __init__(self, root, plan):
        self.dir = root.parent
        self.take = root / "take1"
        (self.dir / "fake.py").write_text(FAKE)
        (self.dir / "plan.json").write_text(json.dumps(plan))
        (self.dir / "starts.json").write_text("[]")
        self.c = make_client(root)
        self.c.headers.update(AUTH)
        self.c.app.state.runs.prefix = [sys.executable, str(self.dir / "fake.py")]

    def start(self, **body):
        r = self.c.post("/api/takes/take1/run", json=body, headers=AUTH)
        assert r.status_code == 202, r.text
        run = self.c.app.state.runs.live_for_take("take1")
        self.until(lambda: run.going)
        return run

    def finish(self, *stages):
        for s in stages:
            (self.dir / f"finish-{s}").write_text("")

    def starts(self):
        return json.loads((self.dir / "starts.json").read_text())

    def graphic(self):
        return self.c.get("/api/takes/take1/review-pack").json()["data"]["graphics"][0]

    def remove_the_graphic(self):
        g = self.graphic()
        fb = {"schema": "rushes.feedback/1", "decisions": [{"id": g["id"], "rev": g["rev"], "action": "reject"}]}
        assert self.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
        return self.c.post("/api/takes/take1/feedback/apply", json={"during": True})

    def waiting(self):
        return self.c.get("/api/takes/take1/live").json()["data"]["waiting"]

    def edits(self):
        f = self.take / "edits.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def until(self, ok, secs=20.0):
        end = time.time() + secs
        while not ok():
            assert time.time() < end, self.waiting()
            time.sleep(0.02)


def test_a_change_stops_only_the_step_that_would_be_made_again(root):
    box = Box(root, [["render"], []])
    first = box.start()
    r = box.remove_the_graphic()
    assert r.status_code == 202, r.text
    assert r.json()["data"]["waiting"]["state"] == "waiting"
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    box.until(lambda: len(box.starts()) == 2)
    assert first.cancelled and box.edits()["graphics"]
    assert "--force" not in box.starts()[1] and "--from" not in box.starts()[1]


def test_a_stopped_run_goes_on_when_the_video_is_free_again(root):
    """The page asks what a change would make again just as the run goes on: that holds the video for a moment."""
    box = Box(root, [["render"], []])
    box.start()
    state = box.c.app.state
    apply = state.pickup._apply
    asked = state.runs.hold("take1")

    def held(change):
        out = apply(change)
        asked.__enter__()
        return out

    state.pickup._apply = held
    assert box.remove_the_graphic().status_code == 202
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    time.sleep(3 * pickup.LOOK_S)
    assert len(box.starts()) == 1
    asked.__exit__(None, None, None)
    box.until(lambda: len(box.starts()) == 2)


def test_a_long_step_the_change_does_not_touch_is_finished_first(root):
    box = Box(root, [["matte", "render"], []])
    run = box.start()
    assert box.remove_the_graphic().status_code == 202
    time.sleep(3 * pickup.LOOK_S)
    assert not run.cancelled and box.waiting()[0]["state"] == "waiting" and not box.edits().get("graphics")
    box.finish("matte")  # now it renders, and only that is made again
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    box.until(lambda: len(box.starts()) == 2)
    assert box.edits()["graphics"]


def test_a_cancelled_run_stays_cancelled_and_the_change_is_kept(root):
    box = Box(root, [["matte"], []])
    run = box.start()
    assert box.remove_the_graphic().status_code == 202
    assert box.c.post(f"/api/runs/{run.run_id}/cancel", json={}).status_code == 200
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    time.sleep(3 * pickup.LOOK_S)
    assert box.edits()["graphics"] and len(box.starts()) == 1


def test_a_run_that_ends_by_itself_is_followed_by_one_that_shows_the_change(root):
    box = Box(root, [["matte"], []])
    box.start()
    assert box.remove_the_graphic().status_code == 202
    box.finish("matte")
    box.until(lambda: len(box.starts()) == 2)
    assert box.waiting()[0]["state"] == "applied"


def test_a_step_somebody_forced_is_not_stopped(root):
    box = Box(root, [["render"], []])
    r = box.c.post("/api/takes/take1/rerun", json={"profile": "talking-head", "stage": "render"})
    run = box.c.app.state.runs.get(r.json()["data"]["run_id"])
    box.until(lambda: run.going)
    assert box.remove_the_graphic().status_code == 202
    time.sleep(3 * pickup.LOOK_S)
    assert not run.cancelled
    box.finish("render")
    box.until(lambda: len(box.starts()) == 2)
    assert "--force" not in box.starts()[1] and "--only" not in box.starts()[1]


def test_a_change_that_cannot_be_applied_says_why(root):
    box = Box(root, [["matte"], []])
    run = box.start()

    def refuse():
        raise RushesError("usage", "that part is gone")

    box.c.app.state.pickup.add(run, "review", "1", {"render"}, refuse)
    box.finish("matte")
    box.until(lambda: box.waiting()[0]["state"] == "refused")
    assert box.waiting()[0]["why"] == "that part is gone"
    time.sleep(3 * pickup.LOOK_S)
    assert len(box.starts()) == 1  # nothing changed, nothing runs


def test_decisions_that_change_nothing_do_not_wait(root):
    box = Box(root, [["matte"]])
    box.start()
    g = box.graphic()
    fb = {"schema": "rushes.feedback/1", "decisions": [{"id": g["id"], "rev": g["rev"], "action": "approve"}]}
    box.c.post("/api/takes/take1/feedback", json=fb)
    r = box.c.post("/api/takes/take1/feedback/apply", json={"during": True})
    assert r.status_code == 200 and r.json()["data"]["waiting"] is None and not box.waiting()
    box.finish("matte")


def test_a_message_during_a_run_is_picked_up(root):
    box = Box(root, [["render"], []])
    box.start()
    body = {"mode": "change", "text": "remove this", "id": box.graphic()["id"], "during": True}
    r = box.c.post("/api/takes/take1/thread", json=body)
    assert r.status_code == 202, r.text
    box.until(lambda: len(box.starts()) == 2)
    said = box.c.get("/api/takes/take1/thread").json()["data"]
    assert [m["from"] for m in said["messages"]] == ["you", "rushes"] and said["messages"][1]["status"] == "applied"
    assert said["waiting"][0]["state"] == "applied"


def test_a_message_is_on_the_picture_before_the_run_has_it(root):
    box = Box(root, [["matte"], []])
    box.start()
    g = box.graphic()["id"]
    body = {"mode": "change", "text": "remove this", "id": g, "during": True}
    r = box.c.post("/api/takes/take1/thread", json=body).json()["data"]["waiting"]
    assert r["state"] == "waiting" and [(c["decision"]["id"], c["decision"]["action"]) for c in r["changes"]] == [(g, "reject")]
    assert box.waiting()[0]["changes"] == r["changes"] and not box.edits()  # shown, not written
    box.finish("matte")
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    done = box.waiting()[0]["result"]
    assert done["shows"] == r["changes"] and done["reply"]["id"]


def during(box, *decisions, **more):
    """Save this feedback file and send it to the run, as Apply in the studio does."""
    fb = {"schema": "rushes.feedback/1", "decisions": list(decisions), **more}
    r = box.c.post("/api/takes/take1/feedback", json=fb)
    assert r.status_code == 200, r.text
    r = box.c.post("/api/takes/take1/feedback/apply", json={"during": True})
    assert r.status_code == 202, r.text


def save(box, *decisions, **more):
    fb = {"schema": "rushes.feedback/1", "decisions": list(decisions), **more}
    assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200


def send(box, *decisions, **more):
    """Like ``during``, for an Apply that may have nothing to do."""
    save(box, *decisions, **more)
    return box.c.post("/api/takes/take1/feedback/apply", json={"during": True})


def no(e):
    return {"id": e["id"], "rev": e["rev"], "action": "reject"}


def left_to_do(box):
    """What the saved file would still change, once the run that went on is over and lets go of the folder."""
    ask = lambda: box.c.post("/api/takes/take1/feedback/apply", json={"dry_run": True})  # noqa: E731
    box.until(lambda: len(box.starts()) == 2 and ask().status_code == 200)
    return ask().json()["data"]


def say(box, text, about=None):
    r = box.c.post("/api/takes/take1/thread", json={"mode": "change", "text": text, "id": about, "during": True})
    assert r.status_code == 202, r.text
    return r.json()["data"]["waiting"]


def hand(e, **fields):
    return {"id": e["id"], "rev": e["rev"], "action": "change", **fields}


def test_a_message_and_a_change_by_hand_to_one_caption_are_both_in_the_edit(root):
    """The message waits, and the hand change is sent meanwhile: each is applied as it was asked, in that order."""
    box = Box(root, [["transcribe"], []])
    box.start()
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    say(box, 'change this caption to "Other words"', c["id"])
    during(box, hand(c, hold=1.5))
    box.finish("transcribe")
    box.until(lambda: [w["state"] for w in box.waiting()] == ["applied", "applied"])
    got = box.edits()["captions"][0]
    assert (got["text"], got["hold"]) == ("Other words", 1.5)
    assert box.waiting()[1]["result"]["applied"][0]["id"] == c["id"]  # it is told as done because it was done
    again = left_to_do(box)
    assert not again["edits_changed"] and not again["conflicts"]  # and the file asks for nothing else now


def test_what_was_asked_last_of_one_thing_is_what_the_edit_has(root):
    box = Box(root, [["transcribe"], []])
    box.start()
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    say(box, 'change this caption to "Said first"', c["id"])
    say(box, "captions at the top")
    during(box, hand(c, text="Typed last"), profile={"captions.position": 0.5})
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    assert box.edits()["captions"][0]["text"] == "Typed last" and box.edits()["profile"]["captions.position"] == 0.5
    again = left_to_do(box)
    assert not again["edits_changed"]


@pytest.mark.parametrize("done_before", [True, False])
def test_an_apply_about_something_else_never_brings_an_older_text_back(root, done_before):
    box = Box(root, [["transcribe"], [], []])
    a, b = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][:2]
    first = hand(a, text="First")
    if done_before:
        fb = {"schema": "rushes.feedback/1", "decisions": [first]}
        assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
        assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
        box.start()
    else:
        box.start()
        during(box, first)
    say(box, 'change this caption to "Second"', a["id"])
    during(box, first, hand(b, hold=1.5))
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    assert [(c.get("text"), c.get("hold")) for c in box.edits()["captions"]] == [("Second", None), (None, 1.5)]


def test_a_text_that_was_there_before_can_be_asked_for_again_while_a_message_waits(root):
    """It was done once before, and it is still what was asked last: the message leaves it in the file."""
    box = Box(root, [["transcribe"], []])
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    for text in ("First", "Second"):
        fb = {"schema": "rushes.feedback/1", "decisions": [hand(c, text=text)]}
        assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
        assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    box.start()
    say(box, 'change this caption to "Third"', c["id"])
    during(box, hand(c, text="First"))
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    assert box.edits()["captions"][0]["text"] == "First"
    assert json.loads((box.take / "feedback.json").read_text())["decisions"][0]["text"] == "First"


def test_a_value_for_the_whole_video_is_not_asked_for_again_by_an_apply_about_something_else(root):
    box = Box(root, [["transcribe"], []])
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][1]
    box.start()
    during(box, profile={"captions.position": 0.5})
    say(box, "captions at the top")
    during(box, hand(c, hold=1.5), profile={"captions.position": 0.5})
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    assert box.edits()["profile"]["captions.position"] == 0.2 and box.edits()["captions"][0]["hold"] == 1.5


def test_a_length_after_a_text_that_waits_does_not_ask_for_that_text_again(root):
    box = Box(root, [["transcribe"], []])
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    box.start()
    during(box, hand(c, text="Typed"))
    during(box, hand(c, text="Typed"))  # pressed twice: it waits once
    assert len(box.waiting()) == 1
    say(box, 'change this caption to "Said later"', c["id"])
    during(box, hand(c, text="Typed", hold=1.5))  # the studio still lists the text beside it
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    got = box.edits()["captions"][0]
    assert (got["text"], got["hold"]) == ("Said later", 1.5)
    assert not left_to_do(box)["edits_changed"]


def test_going_back_to_an_earlier_choice_counts_too(root):
    """Each Apply waits, and the last one asks for what the edit has now."""
    box = Box(root, [["transcribe"], []])
    a, b = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][:2]
    fb = {"schema": "rushes.feedback/1", "decisions": [hand(a, hold=1.5)], "profile": {"captions.position": 0.5}}
    assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    box.start()
    gone = no(b)
    during(box, hand(a, hold=2.5), gone, profile={"captions.position": 0.3})
    during(box, hand(a, hold=2.5), hand(b, text="Shown"), profile={"captions.position": 0.3})
    during(box, hand(a, hold=1.5), gone, profile={"captions.position": 0.5})
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    ed = box.edits()
    assert ed["captions"][0]["hold"] == 1.5 and ed["captions"][1].get("hide") and ed["profile"]["captions.position"] == 0.5
    assert not left_to_do(box)["edits_changed"]


def test_a_new_length_never_brings_back_a_text_from_before_a_message(root):
    box = Box(root, [["transcribe"], []])
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    body = {"mode": "change", "text": 'change this caption to "A"', "id": c["id"], "run": False}
    assert box.c.post("/api/takes/take1/thread", json=body).json()["ok"]
    box.start()
    say(box, 'change this caption to "B"', c["id"])
    during(box, hand(c, text="A", hold=1.5))  # the studio lists the text of the first message beside it
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    got = box.edits()["captions"][0]
    assert (got["text"], got["hold"]) == ("B", 1.5) and not left_to_do(box)["edits_changed"]


def test_a_choice_saved_after_a_message_asks_only_for_what_is_new_in_it(root):
    box = Box(root, [["transcribe"], []])
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    box.start()
    during(box, hand(c, text="Typed"))
    say(box, 'change this caption to "Said"', c["id"])
    later = {"schema": "rushes.feedback/1", "decisions": [hand(c, text="Typed", hold=1.5)]}
    assert box.c.post("/api/takes/take1/feedback", json=later).status_code == 200
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    assert left_to_do(box)["edits_changed"]
    box.until(lambda: box.c.post("/api/takes/take1/feedback/apply", json={}).status_code == 200)
    got = box.edits()["captions"][0]
    assert (got["text"], got["hold"]) == ("Said", 1.5)


def test_a_length_that_is_done_does_not_undo_a_message_after_it(root):
    """The message before it left only the length in the file: that is done too, and the next Apply leaves it."""
    box = Box(root, [["transcribe"], []])
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    box.start()
    during(box, hand(c, text="Typed"))
    say(box, "remove this", c["id"])
    during(box, hand(c, text="Typed", hold=1.5))
    say(box, 'change this caption to "Said"', c["id"])
    say(box, "remove this", c["id"])
    box.finish("transcribe")
    box.until(lambda: {w["state"] for w in box.waiting()} == {"applied"})
    assert box.edits()["captions"][0].get("hide") and not left_to_do(box)["edits_changed"]


def test_what_is_saved_after_apply_waits_for_the_next_apply(root):
    """Apply sends what was there when it was pressed; a later choice in the file is not applied behind your back."""
    box = Box(root, [["transcribe"], []])
    box.start()
    c = box.c.get("/api/takes/take1/review-pack").json()["data"]["captions"][0]
    during(box, hand(c, hold=1.5))
    later = {"schema": "rushes.feedback/1", "decisions": [hand(c, hold=2.5)]}
    assert box.c.post("/api/takes/take1/feedback", json=later).status_code == 200
    box.finish("transcribe")
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    assert box.edits()["captions"][0]["hold"] == 1.5
    saved = json.loads((box.take / "feedback.json").read_text())
    assert saved["decisions"][0]["hold"] == 2.5


def pack_of(box):
    return box.c.get("/api/takes/take1/review-pack").json()["data"]


def finished(box, step="transcribe"):
    box.finish(step)
    box.until(lambda: box.waiting() and not any(w["state"] == "waiting" for w in box.waiting()))


def plan_another_card(box):
    """What a run does when it plans a card anew: the one somebody decided about is not in the edit any more."""
    _write_run(box.take / "_rushes" / "talking-head", _fixed_edit(), [(0, 1, 30, "lower-third", "me", False)], [0])


def test_a_card_that_is_kept_again_before_the_run_has_it_stays(root):
    """Reject it, Apply, take that back, change something else, Apply: only the last list counts."""
    box = Box(root, [["transcribe"], []])
    box.start()
    g, c = box.graphic(), pack_of(box)["captions"][0]
    during(box, no(g))
    during(box, no(c))
    assert len(box.waiting()) == 1  # one Apply waits, the last
    finished(box)
    assert box.edits()["captions"][0]["hide"] and not box.edits().get("graphics")


def test_keep_takes_a_waiting_reject_back(root):
    box = Box(root, [["transcribe"], []])
    box.start()
    g, c = box.graphic(), pack_of(box)["captions"][0]
    during(box, no(g))
    during(box, {"id": g["id"], "rev": g["rev"], "action": "approve"}, no(c))
    finished(box)
    assert box.edits()["captions"][0]["hide"] and not box.edits().get("graphics")


def test_taking_everything_back_leaves_nothing_for_the_run(root):
    box = Box(root, [["transcribe"], []])
    box.start()
    during(box, no(box.graphic()))
    assert send(box).json()["data"]["waiting"] is None and not box.waiting()
    box.finish("transcribe")
    time.sleep(3 * pickup.LOOK_S)
    assert not box.edits() and len(box.starts()) == 1


def test_a_part_of_a_change_that_is_taken_back_is_not_made(root):
    """A text beside a length, one edge of a piece, one word, a value for the whole video, a note."""
    box = Box(root, [["transcribe"], []])
    box.start()
    c, cut = pack_of(box)["captions"][0], next(x for x in pack_of(box)["cuts"] if len(x.get("words") or []) > 1)
    one, two = (w["ref"] for w in cut["words"][:2])
    note = {"t": 0.05, "text": "no music", "scope": "video"}
    during(
        box,
        hand(c, text="Typed", hold=1.5),
        hand(cut, words={"out": [one, two]}),
        profile={"captions.position": 0.5},
        notes=[note],
    )
    during(box, hand(c, hold=1.5), hand(cut, words={"out": [two]}))
    finished(box)
    ed = box.edits()
    assert ed["captions"][0]["hold"] == 1.5 and "text" not in ed["captions"][0]
    assert ed["cut_words"] == [two] and not ed.get("profile")


def test_a_note_added_while_an_apply_waits_is_applied_too(root):
    box = Box(root, [["transcribe"], []])
    box.start()
    c = pack_of(box)["captions"][0]
    during(box, hand(c, hold=1.5))
    during(box, hand(c, hold=1.5), notes=[{"t": 0.05, "text": "no music", "scope": "video"}])
    finished(box)
    assert box.edits()["captions"][0]["hold"] == 1.5 and box.edits()["profile"]["sound.music"] == "none"


def test_a_changed_plan_never_loses_a_change_that_is_told_as_done(root):
    """The run plans another card while two Applies are sent. The text and the length are in the edit, and the card is told."""
    box = Box(root, [["transcribe"], []])
    box.start()
    g, c = box.graphic(), pack_of(box)["captions"][0]
    during(box, hand(c, text="Typed"), no(g))
    during(box, hand(c, text="Typed", hold=1.5), no(g))
    plan_another_card(box)
    finished(box)
    got = box.edits()["captions"][0]
    assert (got["text"], got["hold"]) == ("Typed", 1.5)
    (w,) = box.waiting()
    assert w["state"] == "applied" and "no longer the same" in w["why"]
    assert [a["id"] for a in w["result"]["applied"]] == [c["id"]]


def test_a_message_about_something_else_is_not_stopped_by_a_card_that_is_gone(root):
    """The feedback file still names the card; the message is about the captions."""
    box = Box(root, [["transcribe"], []])
    box.start()
    during(box, no(box.graphic()))
    say(box, "captions at the top")
    plan_another_card(box)
    finished(box)
    assert [w["state"] for w in box.waiting()] == ["refused", "applied"]
    assert box.edits()["profile"]["captions.position"] == 0.2


def test_a_message_about_a_card_that_is_gone_changes_nothing_else(root):
    """ "Remove this" meant the card. It never takes out what is said at that moment instead."""
    box = Box(root, [["transcribe"], []])
    box.start()
    say(box, "remove this", box.graphic()["id"])
    plan_another_card(box)
    finished(box)
    assert not box.edits() and box.waiting()[0]["result"]["reply"]["status"] == "unchanged"


@pytest.mark.parametrize("before", ["done", "sent"])
@pytest.mark.parametrize("meanwhile", [None, "C"])
def test_a_text_that_left_the_list_and_came_back_is_newer_than_the_message(root, before, meanwhile):
    """It is chosen again after the message, whether it was in the edit before or still waited."""
    box = Box(root, [["transcribe"], []])
    c = pack_of(box)["captions"][0]
    if before == "done":
        save(box, hand(c, text="A"))
        assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
        box.start()
    else:
        box.start()
        during(box, hand(c, text="A"))
    say(box, 'change this caption to "B"', c["id"])
    save(box, *([hand(c, text=meanwhile)] if meanwhile else []))
    during(box, hand(c, text="A"))
    finished(box)
    assert box.edits()["captions"][0]["text"] == "A"
    assert not left_to_do(box)["edits_changed"]


def test_an_edge_and_a_place_that_are_taken_back_are_not_made(root):
    """The end of a piece dragged over the sentence after it, and a card put elsewhere; its length stays."""
    box = Box(root, [["transcribe"], []])
    box.start()
    g, cut = box.graphic(), pack_of(box)["cuts"][1]
    gone = pack_of(box)["removed"][0]
    during(box, hand(cut, edges={"src1": gone["src1"]}))
    assert box.waiting()  # that alone brings the sentence back
    during(box, hand(cut, edges={"src1": gone["src1"]}), hand(g, place="top-left", hold=3.0))
    during(box, hand(g, hold=3.0))
    finished(box)
    ed = box.edits()
    assert not ed.get("keep") and "place" not in ed["graphics"][0] and ed["graphics"][0]["hold"] == 3.0


def test_an_apply_made_in_several_turns_is_told_as_one(root):
    """Before the message, between two and after them: the page hears of all of it, once each."""
    box = Box(root, [["transcribe"], []])
    box.start()
    a, b = pack_of(box)["captions"][:2]
    g = box.graphic()
    during(box, hand(a, text="Typed"), no(g))
    say(box, "captions at the top")
    during(box, hand(a, text="Typed"), hand(b, hold=1.5), no(g))
    say(box, 'change this caption to "Said"', b["id"])
    during(box, hand(a, text="Typed", hold=2.5), hand(b, hold=1.5), no(g), profile={"captions.position": 0.5})
    plan_another_card(box)
    finished(box)
    w = next(w for w in box.waiting() if w["kind"] == "review")
    r = w["result"]
    assert sorted(x["id"] for x in r["applied"]) == sorted([a["id"], b["id"]])
    assert [x["id"] for x in r["conflicts"]] == [g["id"]] and "no longer the same" in w["why"]
    assert {c["path"] for c in r["changes"]} == {"captions", "profile.captions.position"} and r["rerun_from"] == "broll"
    assert [d["id"] for d in r["sent"]["decisions"]] == [a["id"], b["id"], g["id"]]
    rows = {c["t"]: c for c in box.edits()["captions"]}
    assert (rows[a["src"]]["text"], rows[a["src"]]["hold"]) == ("Typed", 2.5)
    assert (rows[b["src"]]["text"], rows[b["src"]]["hold"]) == ("Said", 1.5)
    assert box.edits()["profile"]["captions.position"] == 0.5


@pytest.mark.parametrize("times", [1, 9])
def test_a_refused_apply_is_not_told_as_done(root, patch, times):
    """Whatever stops a part of an Apply: what is not in the edit is not in the log, and can be asked for again. What only
    the first part was stopped for is made with the rest."""
    from rushes import feedback

    box = Box(root, [["transcribe"], []])
    box.start()
    c = pack_of(box)["captions"][0]
    during(box, hand(c, text="Typed"))
    say(box, "captions at the top")
    during(box, hand(c, text="Typed", hold=1.5))
    real, asked = feedback.apply_to_run, []

    def not_now(ctx, base, **k):
        if k.get("sent") and not k.get("dry_run"):
            asked.append(k)
            if len(asked) <= times:
                raise RushesError("usage", "not now")
        return real(ctx, base, **k)

    patch.setattr(feedback, "apply_to_run", not_now)
    finished(box)
    patch.undo()
    w = next(w for w in box.waiting() if w["kind"] == "review")
    made = times == 1
    assert (w["state"], w["why"]) == (("applied", None) if made else ("refused", "not now"))
    assert [a["id"] for a in (w["result"] or {}).get("applied", [])] == ([c["id"]] if made else [])
    assert left_to_do(box)["edits_changed"] is not made
    box.until(lambda: box.c.post("/api/takes/take1/feedback/apply", json={}).status_code == 200)
    got = box.edits()["captions"][0]
    assert (got["text"], got["hold"]) == ("Typed", 1.5) and box.edits()["profile"]["captions.position"] == 0.2


@pytest.mark.parametrize("held", ["[]", "3", "null", "", '{"cuts": 5}', '{"captions": [1]}', '{"a": 1}'])
def test_a_damaged_review_never_stops_a_save(root, held):
    box = Box(root, [])
    c = pack_of(box)["captions"][0]
    (box.take / "_rushes/talking-head/work/draft/review.json").write_text(held)
    save(box, hand(c, hold=1.5))
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]


def test_a_damaged_review_is_made_again_when_apply_is_pressed_during_a_run(root):
    box = Box(root, [["transcribe"], []])
    c = pack_of(box)["captions"][0]
    box.start()
    fb = {"schema": "rushes.feedback/1", "decisions": [hand(c, hold=1.5)]}
    assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
    (box.take / "_rushes/talking-head/work/draft/review.json").write_text('{"schema": "rushes.rev')
    r = box.c.post("/api/takes/take1/feedback/apply", json={"during": True})
    assert r.status_code == 202, r.text
    finished(box)
    assert box.edits()["captions"][0]["hold"] == 1.5


def test_an_apply_that_was_read_before_a_message_is_written_is_read_again(root, patch):
    """The text was there before the message. While the server reads the Apply, the run ends and the message is written."""
    from rushes import feedback

    box = Box(root, [["transcribe"], ["transcribe"], []])
    box.start()
    c = pack_of(box)["captions"][0]
    save(box, hand(c, text="Older"))
    say(box, 'change this caption to "Said"', c["id"])
    state, real = box.c.app.state, feedback.as_sent

    def slow(*a):
        got = real(*a)
        patch.undo()
        box.finish("transcribe")
        box.until(lambda: box.waiting()[0]["state"] == "applied")
        return got

    patch.setattr(feedback, "as_sent", slow)
    r = box.c.post("/api/takes/take1/feedback/apply", json={"during": True})
    assert r.json()["ok"], r.text
    box.until(lambda: not state.pickup._working)
    assert box.edits()["captions"][0]["text"] == "Said"


def test_what_is_asked_for_while_a_run_stops_waits_like_everything_else(root, patch):
    """The run was told to stop for the first change and is not gone yet."""
    box = Box(root, [["render"], []])
    c = pack_of(box)["captions"][0]
    run = box.start()
    state = box.c.app.state

    def cancel(r, goes_on=False):
        r.cancelled, r.state = True, "cancelled"  # as the real one: at once, the process ends later

    real = state.runs.cancel
    patch.setattr(state.runs, "cancel", cancel)
    during(box, hand(c, text="First"))
    box.until(lambda: run.state == "cancelled")
    during(box, hand(c, text="Second"))
    say(box, "captions at the top")
    run.state = "running"
    patch.undo()
    real(run, goes_on=True)
    box.until(lambda: not state.pickup._working)
    assert box.edits()["captions"][0]["text"] == "Second" and box.edits()["profile"]["captions.position"] == 0.2


def test_somebody_else_in_the_folder_for_a_moment_refuses_nothing(root, patch):
    box = Box(root, [["transcribe"], []])
    run = box.start()
    say(box, "captions at the top")
    patch.setattr(box.c.app.state.runs, "lock_held", lambda *_: True)
    box.finish("transcribe")
    run.done.wait(20)
    time.sleep(2 * pickup.LOOK_S)
    assert box.waiting()[0]["state"] == "waiting"
    patch.undo()
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    assert box.edits()["profile"]["captions.position"] == 0.2


def test_a_choice_saved_while_a_message_is_written_is_not_written_over(root, monkeypatch):
    from rushes import feedback

    box = Box(root, [["transcribe"], []])
    box.start()
    a, b = pack_of(box)["captions"][:2]
    say(box, 'change this caption to "Said"', a["id"])
    real, once = feedback.save, []

    def meanwhile(take, run, doc, base, *rest, **k):
        if "kept" in k and not once:
            once.append(1)
            real(take, run, {"decisions": [hand(b, hold=1.5)]}, base)
        return real(take, run, doc, base, *rest, **k)

    monkeypatch.setattr(feedback, "save", meanwhile)
    finished(box)
    there = json.loads((box.take / "feedback.json").read_text())["decisions"]
    assert {d["id"] for d in there} == {a["id"], b["id"]} and box.edits()["captions"][0]["text"] == "Said"


def test_a_message_said_again_after_a_change_by_hand_counts_again(root):
    """The log has the message as done, and the hand changed that since."""
    box = Box(root, [["transcribe"], []])
    box.start()
    c = pack_of(box)["captions"][0]
    say(box, "remove this", c["id"])
    during(box, hand(c, text="Typed"))
    say(box, "remove this", c["id"])
    save(box)  # and nothing of it is in the list any more
    finished(box)
    assert box.edits()["captions"][0]["hide"]


def test_a_value_set_back_by_hand_after_a_message_counts(root):
    """The edit has it already, but the message that waits asks for something else, and the hand came last."""
    box = Box(root, [["transcribe"], []])
    fb = {"schema": "rushes.feedback/1", "decisions": [], "profile": {"captions.position": 0.5}}
    assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    save(box)  # the studio takes what is applied out of the file
    box.start()
    say(box, "captions at the top")
    during(box, profile={"captions.position": 0.5})
    finished(box)
    assert box.edits()["profile"]["captions.position"] == 0.5


def test_an_older_length_never_wins_over_a_message_when_a_later_apply_brings_it_again(root):
    box = Box(root, [["transcribe"], []])
    box.start()
    g, c = box.graphic(), pack_of(box)["captions"][0]
    during(box, hand(g, hold=9.0))
    body = {"mode": "change", "text": "hold this 2 seconds longer", "at": g["out0"], "during": True}
    assert box.c.post("/api/takes/take1/thread", json=body).status_code == 202
    asked = box.waiting()[1]["changes"][0]["decision"]["hold"]
    during(box, hand(g, hold=9.0), hand(c, hold=1.5))
    assert [w["kind"] for w in box.waiting()] == ["chat", "review"]
    finished(box)
    assert box.edits()["captions"][0]["hold"] == 1.5 and box.edits()["graphics"][0]["hold"] == asked != 9.0


def test_a_change_after_a_message_took_it_out_brings_all_of_it_back(root):
    """The list and the picture show the text with the new length, so the edit has both."""
    box = Box(root, [["transcribe"], []])
    box.start()
    c = pack_of(box)["captions"][0]
    during(box, hand(c, text="Typed"))
    say(box, "remove this", c["id"])
    during(box, hand(c, text="Typed", hold=1.5))
    finished(box)
    got = box.edits()["captions"][0]
    assert (got.get("text"), got["hold"], got.get("hide")) == ("Typed", 1.5, None)
    assert not left_to_do(box)["edits_changed"]


def test_a_length_from_before_a_message_stays_beside_a_later_start(root):
    """A start set later by hand never takes the length back that was set before a message about something else."""
    captions = root / "take1/_rushes/talking-head/work/captions.json"
    doc = json.loads(captions.read_text())
    doc["cues"][0] |= {"word_t0": doc["cues"][0]["t0"], "long": 0.4}  # another keeps it short: a start alone sets a length too
    doc["lay"] = {"runtime": 2.0, "cues": [], "left": []}
    captions.write_text(json.dumps(doc))
    box = Box(root, [["transcribe"], []])
    box.start()
    c = pack_of(box)["captions"][0]
    during(box, hand(c, hold=1.5))
    say(box, "captions at the top")
    during(box, hand(c, hold=1.5, time=c["t0"] + 0.1))
    finished(box)
    got = box.edits()["captions"][0]
    assert got["hold"] == 1.5 and got["shift"]
    assert not left_to_do(box)["edits_changed"]


@pytest.mark.parametrize(
    ("text", "what"),
    [
        ("no music", {"profile": {"sound.music": "none"}}),
        ("captions bigger", {"profile": {"captions.size"}}),
        ("hold this 2 seconds longer", {"decision": "change"}),
        ("cut this sentence", {"decision": "reject"}),
    ],
)
def test_a_wish_the_phrasebook_reads_is_on_the_picture_before_the_run_has_it_too(root, text, what):
    box = Box(root, [["transcribe"], []])
    box.start()
    at = box.graphic()["out0"] if "hold" in text else 0.05
    r = box.c.post("/api/takes/take1/thread", json={"mode": "change", "text": text, "at": at, "during": True})
    (c,) = r.json()["data"]["waiting"]["changes"]
    if "profile" in what:
        assert set(c["profile"]) == set(what["profile"])
    else:
        assert c["decision"]["action"] == what["decision"]
    assert not box.edits()
    box.finish("transcribe")
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    assert box.waiting()[0]["result"]["shows"] == [c]


def test_a_message_only_a_model_can_read_is_read_while_the_run_works(root, monkeypatch):
    from rushes import directions

    box = Box(root, [["render"], []])
    box.start()
    g = box.graphic()
    asked, plain = [], directions.parse_to_run

    def parse(ctx, base, text, *, llm=False, **k):
        if not llm:
            return plain(ctx, base, text, **k)
        asked.append(text)
        change = {
            "decision": {"id": g["id"], "rev": g["rev"], "action": "reject"},
            "say": "Remove the card",
            "stage": "graphics",
            "t": 1.0,
        }
        return {"understood": True, "changes": [change], "message": "Remove the card", "via": "model", "text": text}

    monkeypatch.setattr(directions, "parse_to_run", parse)
    body = {"mode": "change", "text": "that thing in the corner bothers me", "at": 1.0, "during": True}
    first = box.c.post("/api/takes/take1/thread", json=body).json()["data"]["waiting"]
    assert first["changes"] == []
    box.until(lambda: box.waiting()[0]["changes"])  # it was read, without waiting for the run
    box.until(lambda: len(box.starts()) == 2)  # and the step it makes again stopped for it
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    assert asked == [body["text"]]  # once, not again when it was written
    assert box.edits()["graphics"][0]["hide"] is True


@pytest.mark.parametrize(
    ("argv", "to"),
    [
        (["run", "x", "--from", "cut", "--set=a.b=1"], ["run", "x", "--set=a.b=1"]),
        (["run", "x", "--only", "render", "qa", "--force"], ["run", "x"]),
        (["run", "x", "--only", "render", "--no-signoff"], ["run", "x", "--no-signoff"]),
    ],
)
def test_a_run_goes_on_over_all_steps(argv, to):
    assert pickup.go_on(argv) == to
