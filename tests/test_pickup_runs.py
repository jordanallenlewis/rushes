"""Messages, undo and Apply at the very moment a run stops, goes on or ends (#1069): the next video has what was asked last."""

import json
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import directions

from .test_serve_pickup import Box, during, finished, hand, no, pack_of, patch, root, save, say  # noqa: F401


def seen_by_the_last_run(box):
    """The edit as the last run found it: what the next video has."""
    return json.loads((box.dir / f"edits-{len(box.starts())}.json").read_text() or "{}")


@pytest.fixture
def slow(monkeypatch):
    """Reading the next message takes until it is let go."""
    real, go, on = directions.parse_to_run, threading.Event(), threading.Event()

    def parse(*a, **k):
        if on.is_set() and threading.current_thread().name != "own":
            on.clear()
            go.wait(20)
        return real(*a, **k)

    monkeypatch.setattr(directions, "parse_to_run", parse)
    return on, go


def quiet(box):
    """No run and nothing that waits, for good."""
    state = box.c.app.state
    still = lambda: not state.pickup._working and not any(r.state == "running" for r in state.runs.list())  # noqa: E731
    box.until(lambda: still() and (time.sleep(0.3) or still()))


def test_a_message_that_was_read_while_the_run_stopped_is_in_the_video(root, slow):  # noqa: F811
    """The run stops for a caption that was changed after it, before the server has read the message."""
    on, go = slow
    box = Box(root, [["render"]])
    a, b = pack_of(box)["captions"][:2]
    run = box.start()
    on.set()
    talk = threading.Thread(target=say, args=(box, 'change this caption to "Said"', a["id"]))
    talk.start()
    box.until(lambda: not on.is_set())
    during(box, hand(a, text="Typed"), hand(b, hold=1.5))
    run.done.wait(20)
    time.sleep(0.5)
    go.set()
    talk.join(20)
    quiet(box)
    got = {c["t"]: c for c in seen_by_the_last_run(box)["captions"]}
    assert got[a["src"]]["text"] == "Typed" and got[b["src"]]["hold"] == 1.5  # it was typed after the message was sent


@pytest.mark.parametrize("when", ["the next run works", "the next run is over"])
def test_a_change_sent_to_a_run_that_has_ended_is_in_the_video(root, when):  # noqa: F811
    """It was stopped for another change, and the next one is under way, or over, before this one is taken."""
    box = Box(root, [["render"], ["matte"]])
    first = box.start()
    say(box, "captions at the top")
    box.until(lambda: len(box.starts()) == 2)
    state = box.c.app.state
    if when == "the next run is over":
        box.finish("matte")
    box.until(lambda: not state.pickup._working and (when == "the next run works" or not state.runs.live_for_take("take1")))

    def write():
        (box.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [1]}))
        return {"next": "run"}

    began = time.time()
    state.pickup.add(first, "review", "1", {"matte"}, write)
    quiet(box)
    assert time.time() - began < 10 and seen_by_the_last_run(box).get("cut") == [1]


def test_a_run_a_person_stopped_stays_stopped_also_for_a_change_sent_before(root):  # noqa: F811
    box = Box(root, [["render"], ["matte"]])
    first = box.start()
    say(box, "captions at the top")
    box.until(lambda: len(box.starts()) == 2 and box.c.app.state.runs.live_for_take("take1"))
    second = box.c.app.state.runs.live_for_take("take1")
    assert box.c.post(f"/api/runs/{second.run_id}/cancel", json={}).status_code == 200
    second.done.wait(20)
    box.c.app.state.pickup.add(first, "review", "1", {"matte"}, lambda: {"next": "run"})
    quiet(box)
    assert len(box.starts()) == 2


def test_a_question_of_the_page_never_refuses_a_change(root, monkeypatch):  # noqa: F811
    """The page asks what the list would make again, which holds the folder, just as the run ends."""
    from rushes import feedback

    box = Box(root, [["transcribe"]])
    c = pack_of(box)["captions"][0]
    real = feedback._effect

    def slowly(*a):
        time.sleep(0.4)
        return real(*a)

    run = box.start()
    during(box, hand(c, text="Typed"))
    say(box, "captions at the top")
    monkeypatch.setattr(feedback, "_effect", slowly)
    ask = lambda: box.c.post("/api/takes/take1/feedback/apply", json={"dry_run": True, "feedback": {"decisions": []}})  # noqa: E731
    box.finish("transcribe")
    run.done.wait(20)
    asked = [threading.Thread(target=ask) for _ in range(3)]
    for t in asked:
        t.start()
        time.sleep(0.05)
    quiet(box)
    for t in asked:
        t.join(20)
    assert [w["state"] for w in box.waiting()] == ["applied", "applied"]
    got = box.edits()
    assert got["captions"][0]["text"] == "Typed" and got["profile"]["captions.position"] == 0.2


def undo(box, reply):
    r = box.c.post("/api/takes/take1/thread", json={"mode": "undo", "text": "Undo", "undo": reply, "during": True})
    assert r.status_code == 202, r.text
    return r.json()["data"]["waiting"]


def told(box):
    """The answers of the conversation, oldest first."""
    return [m for m in box.c.get("/api/takes/take1/thread").json()["data"]["messages"] if m["from"] == "rushes"]


def now(box, text, about=None):
    """Say it while nothing runs."""
    body = {"mode": "change", "text": text, "id": about, "run": False}
    r = box.c.post("/api/takes/take1/thread", json=body)
    assert r.json()["ok"], r.text
    return r.json()["data"]["reply"]["id"]


def test_what_an_undo_brings_back_never_wins_over_the_message_after_it(root):  # noqa: F811
    """Reject a caption, Apply, say "One" for it. During a run: undo that, and say "Two". Two it is, and it stays."""
    box = Box(root, [["transcribe"], [], []])
    a, b = pack_of(box)["captions"][:2]
    save(box, no(a))
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    one = now(box, 'change this caption to "One"', a["id"])
    box.start()
    undo(box, one)
    say(box, 'change this caption to "Two"', a["id"])
    finished(box)
    quiet(box)
    row = lambda: next(c for c in box.edits()["captions"] if c["t"] == a["src"])  # noqa: E731
    assert row().get("text") == "Two" and not row().get("hide")
    there = json.loads((box.take / "feedback.json").read_text())["decisions"]
    assert [d["action"] for d in there if d["id"] == a["id"]] == ["change"]
    mine = [d for d in there if d["id"] == a["id"]]
    save(box, *mine, hand(b, hold=1.5))
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    assert row().get("text") == "Two" and not row().get("hide")


def camera_picture(root):  # noqa: F811
    """The run has a camera picture in a corner, as the review lists it."""
    from rushes.util import jsave

    layers = root / "take1/_rushes/talking-head/work/overlays"
    layers.mkdir(parents=True, exist_ok=True)
    box = {"x": 0.7, "y": 0.7, "w": 0.25, "h": 0.25}
    layer = {"id": "cam", "owner": "camoverlay", "kind": "camera", "out0": 0.0, "out1": 2.0, "box": box, "corner": "bottom-right"}
    layer |= {"z": 10, "clip": "cam.mov"}
    jsave(layers / "camoverlay.json", {"schema": "rushes.overlays/1", "overlays": [layer]})
    jsave(root / "take1/edits.json", {"schema": "rushes.edits/2", "profile": {"camoverlay.enabled": True}})


def corner(e, at, **more):
    return hand(e, params={"corner": at, **more})


def test_the_corner_asked_for_in_the_chat_after_a_drag_is_what_the_video_has(root):  # noqa: F811
    """Drag the camera picture top left and Apply, say "bottom right", make it larger and Apply."""
    camera_picture(root)
    box = Box(root, [["transcribe"], []])
    cam = pack_of(box)["overlays"][0]
    box.start()
    during(box, corner(cam, "top-left"))
    say(box, "move the camera to the bottom right")
    during(box, corner(cam, "top-left", size=0.3))
    finished(box)
    quiet(box)
    got = seen_by_the_last_run(box)["profile"]
    assert (got["camoverlay.corner"], got["camoverlay.size"]) == ("bottom-right", 0.3)


@pytest.mark.parametrize("during_a_run", [True, False])
def test_the_corner_dragged_after_the_chat_is_what_the_video_has(root, during_a_run):  # noqa: F811
    """The other way round, also when the page still lists what was asked in the chat, and later Applies change nothing of it."""
    camera_picture(root)
    box = Box(root, [["transcribe"]])
    cam, c = pack_of(box)["overlays"][0], pack_of(box)["captions"][0]
    now(box, "move the camera to the bottom right")
    asked = {"camoverlay.corner": "bottom-right"}
    assert json.loads((box.take / "feedback.json").read_text())["profile"] == asked
    drag = corner(cam, "top-left")
    if during_a_run:
        box.start()
        during(box, drag, profile=asked)
        finished(box)
        quiet(box)
    else:
        save(box, drag, profile=asked)
        assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    assert box.edits()["profile"]["camoverlay.corner"] == "top-left"
    save(box, drag, hand(c, hold=1.5), profile=asked)
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    assert box.edits()["profile"]["camoverlay.corner"] == "top-left"
    now(box, "move the camera to the bottom right")
    assert box.edits()["profile"]["camoverlay.corner"] == "bottom-right"
    there = json.loads((box.take / "feedback.json").read_text())
    assert there["profile"] == asked and [d["id"] for d in there["decisions"]] == [c["id"]]  # one name for one thing


def test_a_drag_after_a_message_that_waits_keeps_its_place_in_the_file(root):  # noqa: F811
    camera_picture(root)
    box = Box(root, [["transcribe"], []])
    cam = pack_of(box)["overlays"][0]
    box.start()
    say(box, "move the camera to the bottom right")
    during(box, corner(cam, "top-left", size=0.3))
    finished(box)
    quiet(box)
    assert seen_by_the_last_run(box)["profile"]["camoverlay.corner"] == "top-left"
    there = json.loads((box.take / "feedback.json").read_text())
    assert not there.get("profile") and there["decisions"][0]["params"] == {"corner": "top-left", "size": 0.3}


def test_an_undo_brings_the_dragged_corner_back(root):  # noqa: F811
    camera_picture(root)
    box = Box(root, [["transcribe"]])
    cam = pack_of(box)["overlays"][0]
    save(box, corner(cam, "top-left", size=0.3))
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    said = now(box, "move the camera to the bottom right")
    box.start()
    undo(box, said)
    finished(box)
    assert box.edits()["profile"]["camoverlay.corner"] == "top-left"
    assert json.loads((box.take / "feedback.json").read_text())["decisions"][0]["params"] == {"corner": "top-left", "size": 0.3}
