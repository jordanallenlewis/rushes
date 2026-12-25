"""rushes serve: a change made while a run works is kept, picked up, or answered with why not (rushes.serve.pickup, #1050)."""

import json
import sys
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import hosted, origin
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
(here / "starts.json").write_text(json.dumps(starts))
steps = json.loads((here / "plan.json").read_text())[len(starts) - 1]
say(type="run_start", stage=None)
for stage in steps:
    say(type="start", stage=stage)
    while not (here / f"finish-{stage}").exists():
        time.sleep(0.02)
    say(type="done", stage=stage)
print(json.dumps({"rushes_json": 1, "command": "run", "ok": True, "data": {}, "error": None, "warnings": []}))
"""


@pytest.fixture
def root(tmp_path):
    from rushes.review_pack import build

    take = tmp_path / "root" / "take1"
    take.mkdir(parents=True)
    (take / "take.mp4").write_bytes(b"\x00")
    run = take / "_rushes" / "talking-head"
    _write_run(run, _fixed_edit(), [(0, 1, 30, "link-card", "docs", False)], [0])
    build(run, take=take)
    return tmp_path / "root"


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
        while not (text := (self.dir / "starts.json").read_text()):  # empty for a moment while the run rewrites it
            time.sleep(0.01)
        return json.loads(text)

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


FRIEND = {"id": "f1", "name": "Notebook"}


def change(box, run, who=None, *, theirs=True, seen=None):
    """A change ``who`` (a paired device; None: this one) makes for ``run``. ``theirs``: it is this owner's own device."""

    def write():
        if seen is not None:
            seen.append((hosted.guest(), hosted.FOR.get(), origin.who()))
        return {"next": "render"}

    token = hosted.FOR.set(who)
    try:
        with hosted.kept_local(not theirs), origin.acting(origin.PERSON):
            return box.c.app.state.pickup.add(run, "review", "1", {"render"}, write)
    finally:
        hosted.FOR.reset(token)


def test_a_waiting_change_is_still_the_one_of_who_made_it(root):
    """It is written later, by a thread of this device: what the owner alone may do stays closed to somebody else."""
    box = Box(root, [["matte"], []])
    run, seen = box.start(), []
    change(box, run, FRIEND, theirs=False, seen=seen)
    change(box, run, seen=seen)
    box.finish("matte")
    box.until(lambda: len(seen) == 2)
    assert seen == [(True, FRIEND, "person"), (False, None, "person")]


@pytest.mark.parametrize(
    ("starter", "changer", "ends", "by", "ai"),
    [
        (None, None, False, None, True),
        (None, FRIEND, False, None, False),  # it stays the owner's run; their plan is not used for what a friend asks
        (None, FRIEND, True, FRIEND, False),  # the owner's run was through: this one is made for the friend
        (FRIEND, None, False, FRIEND, False),
    ],
)
def test_a_run_that_goes_on_keeps_whose_it_is(root, starter, changer, ends, by, ai):
    box = Box(root, [["render"] if not ends else ["matte"], []])
    first = box.start()
    first.by, first.hosted = starter, starter is None
    change(box, first, changer, theirs=changer is None)
    box.finish("matte")
    box.until(lambda: len(box.starts()) == 2)
    box.until(lambda: len(box.c.app.state.runs.list()) == 2)
    second = next(r for r in box.c.app.state.runs.list() if r is not first)
    assert (second.by, second.hosted) == (by, ai)


def test_a_change_goes_with_the_word_of_the_owner(root):
    """Its device is no longer paired, or no longer the owner's own: what still waits is not written."""
    box = Box(root, [["matte"], []])
    run, seen = box.start(), []
    change(box, run, FRIEND, seen=seen)  # no such pair (any more)
    change(box, run, seen=seen)
    box.c.app.state.holder.stop_ended()
    assert [c["state"] for c in box.waiting()] == ["refused", "waiting"] and "may no longer" in box.waiting()[0]["why"]
    box.finish("matte")
    box.until(lambda: box.waiting()[1]["state"] == "applied")
    assert seen == [(False, None, "person")]


def test_a_change_from_another_device_during_a_run(root):
    """The whole way: the request of a paired device, the wait, and the run that goes on."""
    import anyio

    box = Box(root, [["render"], []])
    box.start()
    g = box.graphic()
    fb = {"decisions": [{"id": g["id"], "rev": g["rev"], "action": "reject"}]}
    assert box.c.post("/api/takes/take1/feedback", json=fb).status_code == 200
    holder = box.c.app.state.holder
    body = json.dumps({"during": True}).encode()
    head = {"content-type": "application/json", "content-length": str(len(body))}
    scope = holder._scope("http", "POST", "/api/takes/take1/feedback/apply", "", head)
    status, _, data = anyio.run(holder._answer, scope, body, False, FRIEND)
    assert status == 202, data
    box.until(lambda: len(box.starts()) == 2)
    runs = sorted(box.c.app.state.runs.list(), key=lambda r: r.started)
    assert [(r.by, r.hosted) for r in runs] == [(None, True), (None, False)] and box.edits()["graphics"]


def test_a_change_goes_when_the_project_is_kept_here(root, monkeypatch):
    """The owner keeps the project off the other devices: a change of one that still waits is not written."""
    from rushes import lan

    monkeypatch.setattr(lan, "pair_rows", lambda doc: [{"id": "f1", "name": "Notebook", "own": True, "projects": True}])
    box = Box(root, [["matte"], []])
    run, seen = box.start(), []
    change(box, run, FRIEND, seen=seen)
    box.c.app.state.holder.stop_ended()
    assert [c["state"] for c in box.waiting()] == ["waiting"]
    assert box.c.post("/api/takes/take1/mesh", json={"shown": False}).status_code == 200
    try:
        assert [c["state"] for c in box.waiting()] == ["refused"]
        box.finish("matte")
        box.until(lambda: not box.c.app.state.pickup.count())
        assert not seen
    finally:
        box.c.post("/api/takes/take1/mesh", json={"shown": True})


def test_a_run_that_cannot_go_on_holds_nothing_up(root, monkeypatch):
    """No space left, for one: the change is in the edit, an update does not wait for ever, and the next change is taken."""
    box = Box(root, [["matte"], []])
    run, seen = box.start(), []
    runs, pickup_ = box.c.app.state.runs, box.c.app.state.pickup
    change(box, run, seen=seen)

    def full(*a, **k):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as m:
        m.setattr(runs, "start", full)
        box.finish("matte")
        box.until(lambda: not pickup_.count())
    assert seen and box.waiting()[0]["state"] == "applied"
    change(box, run, seen=seen)
    box.until(lambda: len(seen) == 2 and len(box.starts()) == 2)


def test_an_update_waits_for_a_change_that_waits(root):
    box = Box(root, [["matte"], []])
    run = box.start()
    change(box, run)
    kinds = {w["kind"] for w in box.c.get("/api/going").json()["data"]["work"]}
    assert "feedback" in kinds
    box.finish("matte")
    box.until(lambda: len(box.starts()) == 2)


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
