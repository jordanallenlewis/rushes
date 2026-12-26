"""Messages, undo and Apply at the very moment a run stops, goes on or ends (#1069): the next video has what was asked last."""

import json
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import directions

from .test_review_pack import _fixed_edit, _write_run
from .test_serve_pickup import Box, during, finished, hand, no, pack_of, patch, plan_another_card, root, save, say  # noqa: F401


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


def test_a_question_of_the_page_never_refuses_a_change(root):  # noqa: F811
    """The page asks what the list would make again, which holds the folder, just as the change is about to be written."""
    from rushes.cache import RunLock

    box = Box(root, [["transcribe"]])
    box.start()
    state = box.c.app.state
    say(box, "captions at the top")
    looked, held, free = threading.Event(), threading.Event(), threading.Event()

    def ask():
        looked.wait(20)
        with state.runs.hold("take1"), RunLock(box.take / "_rushes" / "talking-head"):
            held.set()
            free.wait(20)

    page = threading.Thread(target=ask)
    page.start()

    def busy(*_):  # the look before says that nobody is there, and then the page comes
        if not state.runs.live_for_take("take1"):
            looked.set()
            held.wait(20)
        return False

    state.pickup._busy = busy
    box.finish("transcribe")
    held.wait(20)
    time.sleep(0.5)
    waits = box.waiting()[0]["state"]
    free.set()
    quiet(box)
    page.join(20)
    assert waits == "waiting" and box.waiting()[0]["state"] == "applied"
    assert box.edits()["profile"]["captions.position"] == 0.2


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


@pytest.mark.parametrize("during_a_run", [True, False])
def test_a_card_that_was_planned_anew_never_stops_a_later_apply(root, during_a_run):  # noqa: F811
    """The list still has the "no" to the card that is gone: the next Apply says so, and makes the rest."""
    box = Box(root, [["transcribe"], ["transcribe"]])
    g, c = box.graphic(), pack_of(box)["captions"][0]
    box.start()
    during(box, no(g))
    plan_another_card(box)
    finished(box)
    quiet(box)
    pack_of(box)  # the page looks at the new review
    (box.dir / "finish-transcribe").unlink()
    if during_a_run:
        box.start()
        during(box, no(g), hand(c, hold=1.5))
        finished(box)
        r = box.waiting()[-1]["result"]
    else:
        save(box, no(g), hand(c, hold=1.5))
        r = box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]
    assert [x["id"] for x in r["conflicts"]] == [g["id"]] and [x["id"] for x in r["applied"]] == [c["id"]]
    assert box.edits()["captions"][0]["hold"] == 1.5
    bad = {"schema": "rushes.feedback/1", "decisions": [no(g), {"id": "caption:0000000000", "action": "reject"}]}
    assert box.c.post("/api/takes/take1/feedback", json=bad).status_code == 400  # one that never was there is still a mistake


def recut(box, *kept):
    """What a run does when it cuts anew: these sentences stay."""
    words, sents, duration, fps, out_fps, _, g, o = _fixed_edit()
    edit = (words, sents, duration, fps, out_fps, list(kept), g, o)
    _write_run(box.take / "_rushes" / "talking-head", edit, [(0, 1, 30, "link-card", "docs", False)], [0])


@pytest.mark.parametrize(
    ("text", "after", "got"),
    [
        ("cut this sentence", [1, 2], {"cut": [1]}),  # another one is said at that second now
        ("I do not need this", [1, 2], {"cut": [1]}),
        ("cut this sentence", [0, 2], {}),  # it is out already: nothing else goes for it
        ('take out the word "alpha." at 0:00.9', [1, 2], {"cut_words": ["word:main:1489-1612"]}),
        ('change this caption to "Said"', [1, 2], {"captions": 1.316}),
        ('change this caption to "Said"', [0, 2], {}),
    ],
)
def test_a_message_means_what_was_there_when_it_was_sent(root, text, after, got):  # noqa: F811
    """Said with the playhead on the second sentence, while the run cuts the video anew."""
    box = Box(root, [["transcribe"]])
    box.start()
    r = box.c.post("/api/takes/take1/thread", json={"mode": "change", "text": text, "at": 0.9, "during": True})
    assert r.status_code == 202, r.text
    recut(box, *after)
    finished(box)
    quiet(box)
    ed = {k: v for k, v in box.edits().items() if v and k != "schema"}
    if "captions" in got:
        assert [(c["t"], c["text"]) for c in ed.pop("captions")] == [(got.pop("captions"), "Said")]
    assert ed == got
    if not ed and not got and after == [0, 2]:
        assert told(box)[-1]["status"] == "unchanged"


def test_a_piece_that_grew_loses_only_what_was_meant(root):  # noqa: F811
    from rushes import directions as d

    word = lambda n, at: {"ref": f"word:main:{n}", "src0": at, "src1": at + 0.1}  # noqa: E731
    old = {"id": "cut:aaaaaaaaaa", "rev": "0" * 8, "src0": 1.0, "src1": 2.0, "sids": [1], "words": [word(1, 1.2)]}
    new = {
        "id": "cut:bbbbbbbbbb",
        "rev": "1" * 8,
        "src0": 1.0,
        "src1": 3.0,
        "sids": [1, 2],
        "words": [word(1, 1.2), word(2, 2.2)],
    }
    was = d.Heard({"understood": True, "changes": [{"decision": {"id": old["id"], "action": "reject"}}]}, {old["id"]: old}, None)
    (c,) = d.still(was, {"cuts": [new]})["changes"]
    assert c["decision"] == {"id": new["id"], "rev": new["rev"], "action": "change", "words": {"out": ["word:main:1"]}}
    (c,) = d.still(was, {"cuts": [{**new, "sids": [1]}]})["changes"]
    assert (c["decision"]["id"], c["decision"]["action"]) == (new["id"], "reject")
    longer = was._replace(parsed={"understood": True, "changes": [{"decision": {"id": old["id"], "edges": {"src1": 2.5}}}]})
    assert d.still(longer, {"cuts": [new]})["changes"][0]["decision"] == {
        "id": new["id"],
        "rev": new["rev"],
        "edges": {"src1": 2.5},
    }
    assert d.still(was, {"cuts": []})["unavailable"]


def test_a_text_said_between_two_changes_by_hand_stays_and_is_told_as_it_is(root):  # noqa: F811
    """A by hand, "B" in the chat, A with a length by hand: B and the length, and the log never says that A is done. So the
    next length by hand does not bring A back either."""
    box = Box(root, [["transcribe"]])
    box.start()
    c = pack_of(box)["captions"][0]
    during(box, hand(c, text="A"))
    say(box, 'change this caption to "B"', c["id"])
    during(box, hand(c, text="A", hold=1.5))
    finished(box)
    quiet(box)
    row = lambda: (box.edits()["captions"][0]["text"], box.edits()["captions"][0]["hold"])  # noqa: E731
    assert row() == ("B", 1.5)
    done = json.loads((box.take / "_rushes/talking-head/feedback_log.json").read_text())["applied"]
    from rushes import feedback

    assert feedback.entry_fp(hand(c, text="A", hold=1.5)) not in {r["entry"] for r in done}
    there = json.loads((box.take / "feedback.json").read_text())["decisions"]
    assert [(d.get("text"), d["hold"]) for d in there] == [(None, 1.5)]
    save(box, *[{**d, "hold": 2.5} for d in there])
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    assert row() == ("B", 2.5)


def timed_captions(box):
    """Captions that say when their first word is said, so that they can be moved in time."""
    work = box.take / "_rushes/talking-head/work"
    doc = json.loads((work / "captions.json").read_text())
    said = {round(w["i"]): w for w in json.loads((work / "words.json").read_text())["words"]}
    pieces = json.loads((work / "edl.json").read_text())["pieces"]
    for c in doc["cues"]:
        t = said[c["w0"]]["t0"]
        p = next(p for p in pieces if p["src0"] <= t < p["src1"])
        c["word_t0"] = round(t - p["src0"] + p["out0"], 6)
    (work / "captions.json").write_text(json.dumps(doc | {"lay": {"runtime": 2.0, "cues": [], "left": []}}))


@pytest.mark.parametrize("says_so", [True, False])
def test_a_caption_keeps_its_place_on_the_words_when_the_run_changes_the_cut(root, says_so):  # noqa: F811
    """0.1 s earlier than now, asked for while the run takes the sentence before it out: 0.1 s earlier it is."""
    box = Box(root, [["transcribe"]])
    timed_captions(box)
    c = pack_of(box)["captions"][1]
    box.start()
    ask = hand(c, time=round(c["word_t0"] - 0.1, 3), **({"on": {"word": c["word_t0"]}} if says_so else {}))
    during(box, ask)
    recut(box, 1, 2)
    timed_captions(box)
    finished(box)
    quiet(box)
    assert box.edits()["captions"][0]["shift"] == pytest.approx(-0.1, abs=0.0011)
    assert [x["id"] for x in box.waiting()[0]["result"]["applied"]] == [c["id"]]
    save(box, {k: v for k, v in ask.items() if k != "on"})  # a page that does not say it: it is still the same change
    assert not box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]


def test_a_start_goes_with_what_it_lies_on():
    from rushes import feedback as fb

    cuts = [{"id": "cut:aaaaaaaaaa", "src0": 10.0, "src1": 20.0, "out0": 0.0, "out1": 10.0}]
    move = {"id": "move:aaaaaaaaaa", "rev": "0" * 8, "key": ["push-in", "main", 11000], "least": 0.5, "out0": 1.0, "out1": 2.0}
    insert = {
        "id": "broll:aaaaaaaaaa",
        "rev": "0" * 8,
        "key": ["map", 12000],
        "insert": "map",
        "src": 12.0,
        "out0": 2.0,
        "out1": 4.0,
    }
    pack = {"cuts": cuts, "moves": [move], "broll": [insert]}
    index = fb._index(pack)
    asks = [{"id": e["id"], "action": "change", "time": 3.5} for e in (move, insert)]
    asks = [fb.placed(a, index, pack) for a in asks]
    assert [a["on"] for a in asks] == [{"take": 13.5}] * 2 and fb.placed(asks[0], index, {}) == asks[0]
    pack["cuts"] = [{**cuts[0], "src0": 12.0, "out1": 8.0}]  # two seconds less before it
    got = fb.apply(pack, {"decisions": asks}, {})["edits"]
    assert got["moves"][0]["time"] == got["broll"][0]["time"] == 13.5
    pack["cuts"] = [{**cuts[0], "src1": 13.0}]
    left = fb.apply(pack, {"decisions": asks}, {})
    assert not left["applied"] and all("not inside the kept edit" in u["reason"] for u in left["for_agent"]["unmapped"])
    # it goes with the start, and with nothing else
    both = {**asks[0], "hold": 2.0}
    assert fb._parts(both) == [{**{k: v for k, v in both.items() if k not in ("time", "on")}}, asks[0]]
    assert fb.without(both, {"id": move["id"], "action": "change", "time": 1.0}) == {
        "id": move["id"],
        "action": "change",
        "hold": 2.0,
    }
    assert "on" not in fb.added(both, {"id": move["id"], "action": "change", "time": 1.0})
    assert fb.check_entry({"id": move["id"], "action": "change", "hold": 1.0, "on": {"take": 1.0}}, index)


@pytest.mark.parametrize("during_a_run", [True, False])
def test_captions_bigger_means_larger_than_they_are_now(root, during_a_run):  # noqa: F811
    box = Box(root, [["transcribe"]])
    size = lambda: box.edits()["profile"]["captions.size"]  # noqa: E731
    now(box, "captions bigger")
    first = size()
    save(box, profile={"captions.size": round(first * 1.2, 4)})
    assert box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]["edits_changed"]
    save(box)
    by_hand = size()
    if during_a_run:
        box.start()
        shown = say(box, "captions bigger")["changes"][0]["profile"]["captions.size"]
        finished(box)
        assert shown == size()
    else:
        now(box, "captions bigger")
    assert size() == pytest.approx(by_hand * 1.15, abs=1e-3)


def test_a_change_taken_back_in_the_chat_is_in_the_next_video_too(root):  # noqa: F811
    """Undo during a step it does not touch, and that run ends by itself: the video is made again without the change."""
    box = Box(root, [["matte"]])
    c = pack_of(box)["captions"][0]
    said = now(box, 'change this caption to "One"', c["id"])
    box.start()
    undo(box, said)
    finished(box, "matte")
    quiet(box)
    assert len(box.starts()) == 2 and not seen_by_the_last_run(box).get("captions") and told(box)[-1]["text"] == "Undone."


def test_stop_counts_also_while_the_run_only_waits_to_go_on(root):  # noqa: F811
    """The run stopped for a change and starts again in a moment: a person who presses Stop just then means it."""
    box = Box(root, [["render"]])
    run = box.start()
    state = box.c.app.state
    apply = state.pickup._apply

    def meanwhile(change):
        out = apply(change)
        assert box.c.post(f"/api/runs/{run.run_id}/cancel", json={}).status_code == 200
        return out

    state.pickup._apply = meanwhile
    say(box, "captions at the top")
    quiet(box)
    assert len(box.starts()) == 1 and box.edits()["profile"]["captions.position"] == 0.2


def test_a_restart_that_breaks_never_makes_the_next_changes_wait_for_ever(root):  # noqa: F811
    """The disk is full for a moment as the run goes on."""
    box = Box(root, [["render"]])
    box.start()
    runs, broke = box.c.app.state.runs, []
    real = runs.start

    def start(*a, **k):
        if not broke:
            broke.append(1)
            raise OSError(28, "No space left on device")
        return real(*a, **k)

    runs.start = start
    say(box, "captions at the top")
    box.until(lambda: broke and not box.c.app.state.pickup._working)
    r = box.c.post("/api/takes/take1/thread", json={"mode": "change", "text": "captions at the bottom", "during": True})
    assert r.json()["data"]["reply"]["status"] == "applied", r.text  # no run works: it is written at once, and makes one
    quiet(box)
    assert seen_by_the_last_run(box)["profile"]["captions.position"] == 0.879


def test_stop_in_the_very_moment_a_run_starts_again_stops_that_one(root):  # noqa: F811
    box = Box(root, [["render"], ["matte"]])
    run = box.start()
    runs = box.c.app.state.runs
    real, answers = runs.start, []

    def start(*a, **k):
        answers.append(box.c.post(f"/api/runs/{run.run_id}/cancel", json={}).status_code)
        return real(*a, **k)

    runs.start = start
    say(box, "captions at the top")
    quiet(box)
    assert answers == [200] and not runs.live_for_take("take1")


@pytest.mark.parametrize(
    ("text", "want"),
    [("cut this sentence", {"cut": [1]}), ("no caption here", {"captions": [{"t": 1.316, "to": 1.489, "hide": True}]})],
)
def test_a_note_written_on_the_picture_means_what_was_there_when_apply_was_pressed(root, text, want):  # noqa: F811
    box = Box(root, [["transcribe"]])
    box.start()
    during(box, notes=[{"t": 0.9, "text": text, "scope": "video"}])
    recut(box, 1, 2)
    finished(box)
    quiet(box)
    assert {k: v for k, v in box.edits().items() if v and k != "schema"} == want


def test_a_second_a_model_read_says_nothing_in_another_cut():
    """The start of a card and the place of a face are seconds of the edit: after a new cut nothing is put there."""
    from rushes import directions as d

    cuts = [{"id": "cut:aaaaaaaaaa", "out0": 0.0}, {"id": "cut:bbbbbbbbbb", "out0": 10.0}]
    asks = [{"id": "graphic:card:aaaaaaaaaa", "time": 12.0}, {"id": "layout:aaaaaaaaaa", "move": {"out0": 12.0, "out1": 14.0}}]
    for ask in asks:
        sec = "graphics" if "time" in ask else "layout"
        parsed = {"understood": True, "changes": [{"decision": {**ask, "action": "change", "rev": "0" * 8}}]}
        pack = {"cuts": cuts, sec: [{"id": ask["id"], "rev": "1" * 8}]}
        was = d.heard(parsed, None, pack, None, None)
        assert d.still(was, pack)["changes"][0]["decision"]["rev"] == "1" * 8
        assert d.still(was, {**pack, "cuts": [{**cuts[1], "out0": 0.0}]})["unavailable"]
        after = [*cuts, {"id": "cut:cccccccccc", "out0": 20.0}]  # what comes later moves nothing
        assert d.still(was, {**pack, "cuts": after})["changes"]


def test_a_note_keeps_its_meaning_when_apply_is_pressed_again_after_a_new_cut(root):  # noqa: F811
    box = Box(root, [["transcribe"]])
    c = pack_of(box)["captions"][1]
    box.start()
    note = {"t": 0.9, "text": "cut this sentence", "scope": "video"}
    during(box, notes=[note])
    recut(box, 1, 2)
    pack_of(box)  # the page looks at the new review
    during(box, hand(c, hold=1.5), notes=[note])
    finished(box)
    quiet(box)
    assert box.edits()["cut"] == [1]


def test_a_note_about_something_that_is_gone_says_so_and_can_be_written_again(root):  # noqa: F811
    box = Box(root, [["transcribe"]])
    box.start()
    note = {"t": 0.9, "text": "no caption here", "scope": "video"}
    during(box, notes=[note])
    recut(box, 0, 2)
    finished(box)
    (w,) = box.waiting()
    assert (w["state"], w["why"]) == ("refused", "“no caption here”: what it was about is not in the edit any more")
    plain = lambda **more: save(box, **more) or box.c.post("/api/takes/take1/feedback/apply", json={}).json()["data"]  # noqa: E731
    assert not plain(notes=[note])["edits_changed"]  # while it stays in the list it never means something else
    plain()
    pack_of(box)
    assert plain(notes=[note])["edits_changed"] and box.edits()["captions"][0]["t"] == 2.262


def test_a_model_that_answers_after_the_new_cut_was_asked_about_the_old_one(root, monkeypatch):  # noqa: F811
    real, asked, answer = directions.parse_to_run, threading.Event(), threading.Event()
    box = Box(root, [["transcribe"]])
    g = box.graphic()
    entry = {"id": g["id"], "rev": g["rev"], "action": "change", "time": 0.9}
    got = {
        "understood": True,
        "changes": [{"decision": entry, "say": "Later", "stage": "graphics", "t": 0.9}],
        "message": "Later",
    }

    def parse(*a, llm=False, **k):
        if not llm:
            return real(*a, **k)
        asked.set()
        answer.wait(20)
        return got | {"via": "model", "text": "x"}

    monkeypatch.setattr(directions, "parse_to_run", parse)
    box.start()
    body = {"mode": "change", "text": "that thing in the corner bothers me", "at": 0.9, "during": True}
    assert box.c.post("/api/takes/take1/thread", json=body).status_code == 202
    asked.wait(20)
    recut(box, 1, 2)
    pack_of(box)
    answer.set()
    finished(box)
    assert not box.edits() and told(box)[-1]["status"] == "unchanged"


def test_a_save_beside_an_undo_never_brings_the_undone_text_back(root, monkeypatch):  # noqa: F811
    """The page saves its list, which still has the text, in the very moment the undo is written."""
    from rushes import feedback

    box = Box(root, [["transcribe"]])
    a, b = pack_of(box)["captions"][:2]
    said = now(box, 'change this caption to "One"', a["id"])
    listed = json.loads((box.take / "feedback.json").read_text())["decisions"]
    box.start()
    undo(box, said)
    real, once = feedback._authors, []

    def between(*args):  # the save has looked at the version, and has not written yet
        if not once:
            once.append(1)
            box.finish("transcribe")
            end = time.time() + 1.5
            while box.waiting()[0]["state"] == "waiting" and time.time() < end:
                time.sleep(0.02)
        return real(*args)

    monkeypatch.setattr(feedback, "_authors", between)
    save(box, *listed, hand(b, hold=1.5))
    during_or_now = box.c.post("/api/takes/take1/feedback/apply", json={"during": True})
    assert during_or_now.json()["ok"], during_or_now.text
    quiet(box)
    assert [(c["t"], c.get("text")) for c in box.edits()["captions"]] == [(b["src"], None)]
