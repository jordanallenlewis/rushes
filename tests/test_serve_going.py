"""What stopping the engine would end (/api/going): each kind of work, and that nothing new begins once it is closed."""

import sys
import threading
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import readiness  # noqa: E402
from rushes.serve import going as going_mod  # noqa: E402

from .test_serve_api import AUTH, make_client, root  # noqa: E402, F401

SLEEP = "import time; time.sleep(60)"


@pytest.fixture
def c(root):  # noqa: F811
    client = make_client(root)
    yield client
    client.app.state.makers.shutdown()
    client.app.state.runs.shutdown()


def work(c):
    got = c.get("/api/going", headers=AUTH).json()["data"]
    assert got["busy"] is bool(got["work"])
    return {w["kind"]: w["count"] for w in got["work"]}


def close(c, closed=True):
    r = c.post("/api/going", json={"closed": closed}, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def within(c, monkeypatch, name, send):
    """What goes on while a request that starts ``name`` (module, function) is answered."""
    seen, begun, let = [], threading.Event(), threading.Event()

    def slow(*_a, **_kw):
        begun.set()
        let.wait(10)
        return {}

    monkeypatch.setattr(*name, slow)
    t = threading.Thread(target=lambda: seen.append(send()))
    t.start()
    assert begun.wait(10)
    now = work(c)
    closed = close(c)
    close(c, False)
    let.set()
    t.join(10)
    assert closed["busy"]  # closing never says idle over it
    return now


def test_nothing_goes_on(c):
    assert work(c) == {}
    assert c.get("/api/going").status_code == 401


def test_an_edit_also_when_it_is_paused(c):
    c.app.state.runs.prefix = [sys.executable, "-c", SLEEP]
    r = c.post("/api/takes/take1/run", json={"profile": "talking-head"}, headers=AUTH)
    assert r.status_code == 202, r.text
    assert work(c) == {"edit": 1}
    if sys.platform != "win32":
        c.post(f"/api/runs/{r.json()['data']['run_id']}/pause", headers=AUTH)
        assert work(c) == {"edit": 1}


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends an edit at once")
def test_a_cancelled_edit_counts_until_it_has_ended(c, tmp_path):
    """An update replaces the program: it waits for this too."""
    ready = tmp_path / "ready"
    ignores = (
        f"import pathlib, signal, time; signal.signal(15, signal.SIG_IGN); pathlib.Path({str(ready)!r}).touch(); time.sleep(60)"
    )
    runs = c.app.state.runs
    runs.prefix = [sys.executable, "-c", ignores]
    r = c.post("/api/takes/take1/run", json={"profile": "talking-head"}, headers=AUTH)
    run = runs.get(r.json()["data"]["run_id"])
    for _ in range(400):
        if ready.exists():
            break
        time.sleep(0.05)
    runs.cancel(run, grace_s=1.5)
    assert run.state == "cancelled" and work(c) == {"edit": 1}
    assert run.done.wait(20) and work(c) == {}


def test_a_storyboard_that_is_made(c):
    c.app.state.makers.prefix = [sys.executable, "-c", SLEEP]
    r = c.post("/api/takes/take1/storyboard/make", json={"profile": "talking-head"}, headers=AUTH)
    assert r.status_code == 202, r.text
    assert work(c) == {"storyboard": 1}
    c.app.state.makers.shutdown()
    for _ in range(100):
        if not work(c):
            break
        time.sleep(0.05)
    assert work(c) == {}


def test_an_upload_and_the_moment_before_the_next_file(c, monkeypatch):
    from rushes.serve import home

    put = lambda: c.put("/api/takes/take1/upload/b.mp4", content=b"x" * 10, headers=AUTH)  # noqa: E731
    assert within(c, monkeypatch, (home, "write_all"), put)["upload"] == 1
    assert work(c) == {"upload": 1}
    monkeypatch.setattr(going_mod, "UPLOAD_AFTER_S", 0.0)
    assert work(c) == {}


def test_feedback_that_is_applied(c):
    g = c.app.state.going
    assert going_mod.kind_of("/api/takes/a b/feedback/apply") == "feedback" == going_mod.kind_of("/api/takes/a/thread")
    assert g.enter("feedback")
    assert work(c) == {"feedback": 1}
    g.leave("feedback")
    assert work(c) == {}


def test_feedback_counts_until_saved_after_cancel(c, tmp_path):
    from rushes.serve.runs import Run

    applying, save = threading.Event(), threading.Event()

    def apply():
        applying.set()
        save.wait(10)
        return {"next": True}

    run = Run("r", "take1", "p", tmp_path, [])
    state = c.app.state
    state.pickup.add(run, "review", "1", {"render"}, apply)
    run.cancelled, run.state = True, "cancelled"
    run.done.set()
    try:
        assert applying.wait(5)
        assert close(c)["work"] == [{"kind": "feedback", "count": 1}]
    finally:
        save.set()
    for _ in range(100):
        if not work(c):
            break
        time.sleep(0.01)
    assert not work(c) and state.pickup.view("take1", "p")[0]["state"] == "applied"


def test_shutdown_waits_for_accepted_feedback(c, tmp_path, monkeypatch):
    from rushes.serve.runs import Run

    run = Run("r", "take1", "p", tmp_path, [], state="cancelled", cancelled=True)
    run.done.set()
    closing, save, closed = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(c.app.state.makers, "shutdown", closing.set)

    def serve():
        with c:
            c.app.state.pickup.add(run, "review", "1", set(), lambda: save.wait(10) and {})
        closed.set()

    thread = threading.Thread(target=serve)
    thread.start()
    try:
        assert closing.wait(10)
        assert not closed.wait(0.5)
    finally:
        save.set()
        thread.join(10)
    assert closed.is_set() and c.app.state.pickup.view("take1", "p")[0]["state"] == "applied"


def test_a_download(c, monkeypatch):
    let = threading.Event()
    part = {"id": "x", "name": "X", "licence": "MIT", "size": 1, "download": True}
    monkeypatch.setattr(readiness, "validate", lambda ids: None)
    monkeypatch.setattr(readiness, "inventory", lambda local: {"parts": [dict(part)], "tasks": []})
    monkeypatch.setattr(readiness.models, "fetch", lambda *a, **kw: let.wait(10))
    r = c.post("/api/workers/local/readiness", json={"ids": ["x"]}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert work(c) == {"download": 1}
    url = "/api/workers/local/readiness"
    assert c.post(url, json={"pause": True}, headers=AUTH).json()["data"]["job"]["manual"]
    assert c.post(url, json={"pause": False}, headers=AUTH).json()["data"]["job"]["state"] == "downloading"
    let.set()


def test_speech_without_a_storyboard_counts_until_paused_or_stopped(c, monkeypatch):
    from rushes import speech_model

    monkeypatch.setattr(speech_model, "state", lambda *_: {"state": "missing", "name": "Speech model", "size": 45})
    monkeypatch.setattr(speech_model, "_fetch", lambda job: job.stopped.wait(10))

    def change(**body):
        return c.post("/api/speech", json={"profile": "talking-head", **body}, headers=AUTH)

    assert change().json()["data"]["state"] == "downloading"
    assert work(c) == {"download": 1}
    assert change(pause="yes").status_code == 400
    assert change(stop=True, pause=True).status_code == 400
    assert change(pause=True).json()["data"]["paused"] and work(c) == {}
    assert not change(pause=False).json()["data"]["paused"]
    assert work(c) == {"download": 1}
    assert change(stop=True).json()["data"]["state"] == "missing" and work(c) == {}


def test_anything_else_that_changes_something(c, monkeypatch):
    from rushes import settings

    send = lambda: c.post("/api/setup", json={}, headers=AUTH)  # noqa: E731
    assert within(c, monkeypatch, (settings, "write"), send) == {"other": 1}


def test_a_closed_engine_takes_nothing_new_and_opens_again(c, monkeypatch):
    c.app.state.makers.prefix = c.app.state.runs.prefix = [sys.executable, "-c", SLEEP]
    assert close(c) == {"busy": False, "closed": True, "work": []}
    for send in (
        lambda: c.post("/api/takes/take1/run", json={"profile": "talking-head"}, headers=AUTH),
        lambda: c.post("/api/takes/take1/storyboard/make", json={"profile": "talking-head"}, headers=AUTH),
        lambda: c.put("/api/takes/take1/upload/b.mp4", content=b"x", headers=AUTH),
        lambda: c.post("/api/takes/take1/feedback/apply", json={}, headers=AUTH),
    ):
        r = send()
        assert r.status_code == 503 and "restarts" in r.json()["error"]["message"], r.text
    assert c.get("/api/takes", headers=AUTH).status_code == 200  # looking still works
    assert work(c) == {} and not c.app.state.runs.list()
    assert close(c, False)["closed"] is False
    assert c.post("/api/takes/take1/run", json={"profile": "talking-head"}, headers=AUTH).status_code == 202
    # an app that never came back does not keep it closed
    close(c)
    later = time.monotonic() + going_mod.CLOSED_S + 1
    monkeypatch.setattr(going_mod.time, "monotonic", lambda: later)
    assert c.app.state.going.closed is False


def test_only_this_device_closes_it(root):  # noqa: F811
    far = make_client(root, client=("192.0.2.7", 50000))
    assert far.post("/api/going", json={"closed": True}, headers=AUTH).status_code == 403
    assert far.app.state.going.closed is False
    for bad in ({}, {"closed": 1}, {"closed": True, "x": 1}):
        assert make_client(root).post("/api/going", json=bad, headers=AUTH).status_code == 400


def test_a_job_of_a_paired_device(c):
    g = c.app.state.going
    g.sources = [(k, (lambda: 2) if k == "device" else ask) for k, ask in g.sources]
    assert work(c) == {"device": 2}


def test_what_answers_a_paired_device_past_the_gate_counts_and_is_refused_too(c):
    """`Going.taking` is for a router of its own: from its own thread, with the studio's addresses."""
    g = c.app.state.going
    inside, let, seen = threading.Event(), threading.Event(), []

    def answer():
        with g.taking("PUT", "/api/takes/take1/upload/b.mp4") as taken:
            seen.append(taken)
            inside.set()
            let.wait(10)

    t = threading.Thread(target=answer)
    t.start()
    assert inside.wait(10)
    assert work(c) == {"upload": 1} and close(c)["busy"]
    let.set()
    t.join(10)
    assert seen == [True]
    with g.taking("POST", "/api/takes/take1/run") as taken:
        assert taken is False
    with g.taking("GET", "/api/takes") as taken:
        assert taken is True
    close(c, False)
    with pytest.raises(KeyError), g.taking("POST", "/api/takes/take1/run"):
        raise KeyError  # a handler that fails is counted out as well
    assert "other" not in work(c)


@pytest.mark.parametrize("slow_work", ["storyboard", "lease", "tidier"])
def test_shutdown_uses_the_same_deadline_for_other_work(c, monkeypatch, slow_work):
    from rushes import copies, lease, paused

    monkeypatch.setattr(paused, "ANSWER_S", 0.05)
    slow = threading.Event()
    if slow_work == "storyboard":
        monkeypatch.setattr(c.app.state.makers, "shutdown", lambda: slow.wait(2))
    elif slow_work == "lease":
        monkeypatch.setattr(lease, "release_all_of", lambda device: slow.wait(2))
    else:
        stop = copies.Tidier.stop
        monkeypatch.setattr(copies.Tidier, "stop", lambda tidier: stop(tidier) or slow.wait(2))
    try:
        with c:
            start = time.monotonic()
        assert time.monotonic() - start < 1
    finally:
        slow.set()
