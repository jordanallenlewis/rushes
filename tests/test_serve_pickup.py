"""rushes serve: a change made while a run works is kept, picked up, or answered with why not (rushes.serve.pickup, #1050)."""

import json
import os
import subprocess
import sys
import threading
import time
from unittest.mock import MagicMock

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
argv, parent, end = sys.argv[1:], os.getppid(), time.monotonic() + 300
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
        if os.getppid() != parent or time.monotonic() > end:
            sys.exit("nobody is left to finish this run")  # the tests were cut off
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
    yield tmp_path / "root"
    while Box.made:  # also after a test that failed: its runs end with it
        Box.made.pop().c.app.state.runs.shutdown()


class Box:
    """A server whose runs do the steps they are told to, until they are told to finish."""

    made: list = []

    def __init__(self, root, plan):
        self.dir = root.parent
        self.take = root / "take1"
        (self.dir / "fake.py").write_text(FAKE)
        (self.dir / "plan.json").write_text(json.dumps(plan))
        (self.dir / "starts.json").write_text("[]")
        self.c = make_client(root)
        self.c.headers.update(AUTH)
        self.c.app.state.runs.prefix = [sys.executable, str(self.dir / "fake.py")]
        self.made.append(self)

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


@pytest.mark.skipif(os.name != "posix", reason="on Windows the server's job object ends its runs")
def test_a_stand_in_ends_when_the_tests_are_cut_off(tmp_path):
    (tmp_path / "fake.py").write_text(FAKE)
    (tmp_path / "plan.json").write_text('[["render"]]')
    (tmp_path / "starts.json").write_text("[]")
    cut_off = f"""
import os, pathlib, subprocess, sys, time
pid = subprocess.Popen([sys.executable, "{tmp_path / "fake.py"}", "--events", "fd:1"]).pid
while pathlib.Path("{tmp_path / "starts.json"}").read_text() in ("", "[]"):
    time.sleep(0.01)
os._exit(0)
"""
    # the stand-in holds the pipe open: this returns once it has ended too
    subprocess.run([sys.executable, "-c", cut_off], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=True)


def test_a_change_stops_only_the_step_that_would_be_made_again(root):
    box = Box(root, [["render"], []])
    first = box.start()
    r = box.remove_the_graphic()
    assert r.status_code == 202, r.text
    assert r.json()["data"]["waiting"]["state"] == "waiting"
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    box.until(lambda: len(box.starts()) == 2)
    assert first.done.is_set() and first.state == "cancelled" and box.edits()["graphics"]
    assert "--force" not in box.starts()[1] and "--from" not in box.starts()[1]


def test_pickup_rechecks_after_waiting_for_pause(root):
    box = Box(root, [["render"], []])
    run = box.start()
    runs = box.c.app.state.runs
    waiting = threading.Event()
    lock, run.lock = run.lock, MagicMock()
    run.lock.__enter__.side_effect = lambda: (waiting.set(), lock.acquire())
    run.lock.__exit__.side_effect = lambda *_: lock.release()
    with lock:
        assert box.remove_the_graphic().status_code == 202
        assert waiting.wait(5)
        run.state = "paused"  # pause succeeded while pickup waited for the lock
    try:
        assert not run.done.wait(3 * pickup.LOOK_S)
        assert not run.cancelled and box.waiting()[0]["state"] == "waiting"
    finally:
        if not run.cancelled:
            runs.cancel(run)
    box.until(lambda: box.waiting()[0]["state"] == "applied")
    assert len(box.starts()) == 1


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
    try:
        time.sleep(3 * pickup.LOOK_S)
        assert len(box.starts()) == 1
        assert state.going.close()["busy"]
    finally:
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


@pytest.mark.parametrize("legacy", [True, False])
def test_apply_keeps_the_submitted_choices_when_another_save_arrives(root, legacy):
    box = Box(root, [["matte"], []])
    box.start()
    url = "/api/takes/take1/feedback"
    first = {"schema": "rushes.feedback/1", "profile": {"captions.position": 0.7}}
    later = {**first, "profile": {"captions.position": 0.8}}
    rev = box.c.post(url, json=first).json()["data"]["rev"]
    body = {"during": True} if legacy else {"during": True, "feedback": first, "rev": rev}
    response = box.c.post(url + "/apply", json=body)
    assert response.status_code == 202, response.text
    assert response.json()["data"]["profile_changes"] == first["profile"]
    assert box.c.post(url, params={"rev": rev}, json=later).status_code == 200
    box.finish("matte")
    box.until(lambda: box.waiting()[0]["state"] != "waiting")
    assert box.edits()["profile"] == first["profile"]
    assert box.waiting()[0]["result"]["profile_changes"] == first["profile"]
    assert box.c.get(url).json()["data"]["profile"] == later["profile"]
    log = json.loads((box.take / "_rushes/talking-head/feedback_log.json").read_text())
    assert [(r["value"], r["by"]) for r in log["settings"]] == [(0.7, "person")]


@pytest.mark.parametrize("during", [False, True])
def test_apply_refuses_an_old_revision_or_different_choices_without_writing(root, during):
    box = Box(root, [["matte"]])
    if during:
        box.start()
    url = "/api/takes/take1/feedback"
    mine = {"schema": "rushes.feedback/1", "profile": {"captions.position": 0.7}}
    theirs = {**mine, "profile": {"captions.burn": True}}
    old = box.c.post(url, json=mine).json()["data"]["rev"]
    new = box.c.post(url, json=theirs).json()["data"]["rev"]
    wrong_type = {**theirs, "profile": {"captions.burn": 1}}
    for rev, doc in [(old, mine), (new, mine), (old, theirs), (new, wrong_type)]:
        response = box.c.post(url + "/apply", json={"feedback": doc, "rev": rev, "during": during})
        assert response.status_code == 409, response.text
        assert response.json()["data"]["code"] == "changed" and response.json()["error"]["fix"]
        assert not box.waiting() and not box.edits()
        assert not (box.take / "_rushes/talking-head/feedback_log.json").exists()
        assert box.c.get(url).json()["data"] == {**theirs, "rev": new}
    if during:
        box.finish("matte")


def test_apply_uses_the_saved_decision_once_with_its_original_author(root):
    from rushes import feedback, origin, profiles

    box = Box(root, [])
    url = "/api/takes/take1/feedback"
    g = box.graphic()
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": g["id"], "rev": g["rev"], "action": "reject"}]}
    run = box.take / "_rushes/talking-head"
    with origin.acting(origin.MODEL):
        feedback.save(box.take, run, doc, profiles.load("talking-head"))
    rev = box.c.get(url).json()["data"]["rev"]
    body = {"feedback": doc, "rev": rev, "during": True}
    for bad in ({"rev": None}, {"rev": rev, "feedback": []}, {"rev": rev}):
        assert box.c.post(url + "/apply", json=bad).status_code == 400
        assert not box.edits()
    first = box.c.post(url + "/apply", json=body)
    assert first.status_code == 200, first.text
    assert first.json()["data"]["applied"][0]["by"] == origin.MODEL
    assert box.edits()["graphics"]
    again = box.c.post(url + "/apply", json=body).json()["data"]
    assert not again["edits_changed"] and again["already"][0]["id"] == g["id"]
    assert len(json.loads((run / "feedback_log.json").read_text())["applied"]) == 1


def test_save_replies_with_its_own_revision_even_if_another_write_follows(root, monkeypatch):
    from rushes import feedback

    box = Box(root, [])
    save = feedback.save
    first = {"profile": {"captions.position": 0.7}}
    later = {"profile": {"captions.position": 0.8}}

    def followed_by_another(take, run, doc, profile, *args, **kwargs):
        reply = save(take, run, doc, profile, *args, **kwargs)
        revisions.append(feedback.rev(take))
        save(take, run, later, profile)
        return reply

    revisions = []
    monkeypatch.setattr(feedback, "save", followed_by_another)
    response = box.c.post("/api/takes/take1/feedback", json=first)
    assert response.json()["data"]["rev"] == revisions[0] != feedback.rev(box.take)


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


@pytest.mark.parametrize("style", ["", " in #vlog"])
def test_a_message_during_a_run_is_picked_up(root, style):
    box = Box(root, [["render"], []])
    box.start()
    body = {"mode": "change", "text": "remove this" + style, "id": box.graphic()["id"], "during": True}
    r = box.c.post("/api/takes/take1/thread", json=body)
    assert r.status_code == 202, r.text
    box.until(lambda: len(box.starts()) == 2)
    said = box.c.get("/api/takes/take1/thread").json()["data"]
    assert [m["from"] for m in said["messages"]] == ["you", "rushes"] and said["messages"][1]["status"] == "applied"
    if style:
        assert "#vlog" in said["messages"][1]["text"]
    assert said["waiting"][0]["state"] == "applied"
    log = json.loads((box.take / "_rushes/talking-head/feedback_log.json").read_text())
    assert log["applied"][-1]["by"] == "person"


def test_a_sentence_named_during_a_run_is_the_one_it_was_when_it_was_said(root):
    """The run cuts the video again before it picks the message up: another sentence is the last one by then."""
    box = Box(root, [["matte"], []])
    box.start()
    take = next(p for p in root.rglob("edl.json") if "draft" not in p.parts)
    edl = json.loads(take.read_text())
    said = [s for p in edl["pieces"] for s in p["sids"]]
    assert len(said) > 1
    r = box.c.post(
        "/api/takes/take1/thread", json={"mode": "change", "text": "remove the last sentence", "at": 0.0, "during": True}
    )
    assert r.status_code == 202, r.text
    for p in edl["pieces"]:  # an earlier request took it out already
        p["sids"] = [s for s in p["sids"] if s != said[-1]]
    edl["kept_sentences"] = said[:-1]
    take.write_text(json.dumps(edl))
    box.finish("matte")
    box.until(lambda: box.waiting()[0]["state"] != "waiting")
    answer = box.c.get("/api/takes/take1/thread").json()["data"]["messages"][-1]["text"]
    assert "cut" not in box.edits() and "not in the video any more" in answer


def test_whole_style_during_a_run_is_not_queued_without_confirmation(root):
    box = Box(root, [["render"]])
    box.start()
    try:
        body = {"mode": "change", "text": "Use #vlog", "during": True}
        response = box.c.post("/api/takes/take1/thread", json=body)
        assert response.json()["data"]["confirm_style"] == "vlog"
        assert not box.waiting() and not (box.take / "feedback.json").exists()
    finally:
        box.finish("render")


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


def test_restart_failure_releases_the_worker(root, monkeypatch):
    runs = pickup.Runs(root)
    changes = pickup.PickUp(runs)
    run = pickup.Run("r", "take1", "p", root, [], state="done")
    run.done.set()
    monkeypatch.setattr(runs, "start", MagicMock(side_effect=OSError("read only")))
    workers = []
    monkeypatch.setattr(threading.Thread, "start", lambda worker: workers.append(worker))
    changes.add(run, "review", "1", set(), lambda: {"next": True})
    workers.pop().run()
    assert changes.count_going() == 0
    changes.add(run, "review", "2", set(), lambda: {})
    workers.pop().run()
    assert [c["state"] for c in changes.view("take1", "p")] == ["applied", "applied"]


def test_unexpected_failure_releases_the_worker(root, monkeypatch):
    changes = pickup.PickUp(pickup.Runs(root))
    run = pickup.Run("r", "take1", "p", root, [], state="done")
    run.done.set()
    workers = []
    monkeypatch.setattr(threading.Thread, "start", lambda worker: workers.append(worker))
    monkeypatch.setattr(changes, "_apply", MagicMock(side_effect=RuntimeError))
    changes.add(run, "review", "1", set(), lambda: {})
    with pytest.raises(RuntimeError):
        workers.pop().run()
    assert changes.count_going() == 0


def test_no_restart_after_shutdown_begins(root):
    box = Box(root, [["render"], []])
    run = box.start()
    state = box.c.app.state

    def change():
        state.runs.shutdown()
        return {"next": True}

    state.pickup.add(run, "review", "1", {"render"}, change)
    box.until(lambda: not state.pickup.count_going())
    assert state.pickup.view(run.take, run.profile)[0]["state"] == "applied"
    assert state.runs.list() == [run]


@pytest.mark.skipif(os.name != "posix", reason="POSIX supervisor")
def test_shutdown_leaves_feedback_for_reopening_when_supervisor_stalls(root, monkeypatch):
    import signal

    from rushes import paused

    box = Box(root, [["matte"]])
    runs = box.c.app.state.runs
    monkeypatch.setattr(paused, "ANSWER_S", 0.15)
    with box.c:
        run = box.start()
        runs.pause(run)
        assert box.remove_the_graphic().status_code == 202
        saved = (box.take / "feedback.json").read_bytes()
        os.kill(run.proc.proc.pid, signal.SIGSTOP)
        rescue = threading.Timer(4, os.kill, args=(run.proc.proc.pid, signal.SIGCONT))
        rescue.start()
    try:
        assert rescue.is_alive() and not run.done.is_set()
        box.until(lambda: not box.c.app.state.pickup.count_going(), secs=1)
        assert (box.take / "feedback.json").read_bytes() == saved
        with make_client(root) as reopened:
            data = reopened.get("/api/takes/take1/feedback", headers=AUTH).json()["data"]
            assert data["decisions"] == json.loads(saved)["decisions"]
    finally:
        if rescue.is_alive():
            rescue.cancel()
            os.kill(run.proc.proc.pid, signal.SIGCONT)
        assert run.done.wait(10)
    assert len(box.starts()) == 1


def test_failed_thread_start_releases_the_worker(root, monkeypatch):
    changes = pickup.PickUp(pickup.Runs(root))
    run = pickup.Run("r", "take1", "p", root, [])
    run.done.set()
    rejected, accepted = MagicMock(return_value={}), MagicMock(return_value={})
    monkeypatch.setattr(threading.Thread, "start", MagicMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        changes.add(run, "chat", "1", set(), rejected)
    assert changes.count_going() == 0
    workers = []
    monkeypatch.setattr(threading.Thread, "start", lambda worker: workers.append(worker))
    changes.add(run, "chat", "2", set(), accepted)
    workers.pop().run()
    accepted.assert_called_once()
    rejected.assert_not_called()


@pytest.mark.parametrize("during_batch", [False, True])
def test_pickup_does_not_write_after_the_deadline(root, monkeypatch, during_batch):
    from rushes import paused

    changes = pickup.PickUp(pickup.Runs(root))
    run = pickup.Run("r", "take1", "p", root, [], state="cancelled", cancelled=True)
    workers, apply = [], MagicMock(return_value={})
    monkeypatch.setattr(threading.Thread, "start", lambda worker: workers.append(worker))
    monkeypatch.setattr(paused, "ANSWER_S", 0)

    def first():
        changes.runs.shutdown()
        return {}

    if during_batch:
        changes.add(run, "review", "1", set(), first)
    changes.add(run, "review", "2", set(), apply)
    if not during_batch:
        changes.runs.shutdown()
    run.done.set()
    workers.pop().run()
    apply.assert_not_called()
    assert changes.count_going() == 0
