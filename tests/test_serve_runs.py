"""rushes serve: run control (start, 409 when locked, cancel, pause / resume, rerun) and the events WebSocket."""

import json
import os
import select
import subprocess
import sys
import time

import pytest

pytest.importorskip("starlette")

from rushes.cache import RunLock  # noqa: E402
from rushes.serve.runs import Run, step_seconds  # noqa: E402

from .conftest import has_ffmpeg  # noqa: E402
from .programs import RUN_WITH_PROGRAM  # noqa: E402
from .test_serve_api import AUTH, BASE, PORT, TOKEN, make_client  # noqa: E402, F401

WS = {**AUTH, "Host": f"127.0.0.1:{PORT}"}  # the test client sends Host: testserver on WebSockets

# A stand-in for `rushes`: emits run_start on the --events fd, then sleeps (or exits with the envelope).
FAKE = r"""
import json, os, sys, time
argv = sys.argv[1:]
kind, _, fd = argv[argv.index("--events") + 1].partition(":") if "--events" in argv else ("", "", None)
if fd is not None:
    if kind == "handle":
        import msvcrt
        fd = msvcrt.open_osfhandle(int(fd), 0)
    fd = int(fd)
    os.write(fd, (json.dumps({"schema": "rushes.event/1", "type": "run_start", "seq": 0, "t": 0, "run": "fake-1", "stage": None}) + "\n").encode())
open(os.environ["FAKE_ARGV"], "w").write(json.dumps(argv))
time.sleep(float(os.environ.get("FAKE_SLEEP", "30")))
end = json.loads(os.environ.get("FAKE_END", "{}"))
print(json.dumps({"rushes_json": 1, "command": "run", "ok": True, "data": {}, "error": None, "warnings": [], **end.get("env", {})}))
sys.exit(end.get("rc", 0))
"""


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_rushes.py"
    script.write_text(FAKE)
    argv_file = tmp_path / "argv.json"
    monkeypatch.setenv("FAKE_ARGV", str(argv_file))

    def install(client):
        client.app.state.runs.prefix = [sys.executable, str(script)]
        return argv_file

    return install


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "take1").mkdir(parents=True)
    (r / "take1" / "take.mp4").write_bytes(b"\x00")
    return r


def _wait(c, run_id, pred, secs=20.0):
    t0 = time.time()
    while time.time() - t0 < secs:
        v = c.get(f"/api/runs/{run_id}", headers=AUTH).json()["data"]
        if pred(v):
            return v
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} never reached the state: {v}")


def test_run_argv_and_finish(root, fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    argv_file = fake(c)
    body = {"profile": "talking-head", "from": "cut", "to": "captions", "set": ["cut.max_pause=0.6"], "no_signoff": True}
    r = c.post("/api/takes/take1/run", json=body, headers=AUTH)
    assert r.status_code == 202 and r.json()["command"] == "serve run"
    run = r.json()["data"]
    v = _wait(c, run["run_id"], lambda v: v["state"] == "done")
    assert v["exit_code"] == 0 and v["envelope"]["ok"] is True and v["events_run"] == "fake-1"
    argv = json.loads(argv_file.read_text())
    assert argv[:4] == ["run", str((root / "take1").resolve()), "--profile", "talking-head"]
    assert "--from" in argv and "--to" in argv and "--no-signoff" in argv and "--set=cut.max_pause=0.6" in argv
    assert argv[-2] == "--events" and argv[-3] == "--json"
    assert c.get("/api/runs", headers=AUTH).json()["data"][0]["run_id"] == run["run_id"]


def test_rerun_maps_to_force_only(root, fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    argv_file = fake(c)
    r = c.post("/api/takes/take1/rerun", json={"profile": "talking-head", "stage": "captions"}, headers=AUTH)
    assert r.status_code == 202
    _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] == "done")
    argv = json.loads(argv_file.read_text())
    assert argv[argv.index("--only") + 1] == "captions" and "--force" in argv and "--from" not in argv


def test_repeat_what_the_rules_made_is_one_flag_and_not_for_a_draft(root, fake, monkeypatch):
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    argv_file = fake(c)
    r = c.post("/api/takes/take1/run", json={"retry_model": True, "tier": "draft"}, headers=AUTH)
    assert r.status_code == 400 and "retry_model" in r.json()["error"]["fix"]
    r = c.post("/api/takes/take1/run", json={"retry_model": True}, headers=AUTH)
    assert r.status_code == 202
    _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] == "done")
    argv = json.loads(argv_file.read_text())
    assert "--retry-model" in argv and "--force" not in argv and "--only" not in argv


def test_run_409_when_locked(root, fake):
    c = make_client(root)
    fake(c)
    with RunLock(root / "take1" / "_rushes" / "talking-head"):
        r = c.post("/api/takes/take1/run", json={}, headers=AUTH)
    assert r.status_code == 409 and r.json()["error"]["kind"] == "locked" and r.json()["error"]["fix"]
    r = c.post("/api/takes/take1/run", json={}, headers=AUTH)
    assert r.status_code == 202
    r2 = c.post("/api/takes/take1/run", json={}, headers=AUTH)  # our own live run holds it
    assert r2.status_code == 409 and r2.json()["error"]["kind"] == "locked"
    c.post(f"/api/runs/{r.json()['data']['run_id']}/cancel", json={}, headers=AUTH)


@pytest.mark.skipif(not os.path.isdir("/proc"), reason="POSIX signals and /proc (Linux)")
def test_pause_resume_cancel(root, fake):
    import os

    c = make_client(root)
    fake(c)
    run = c.post("/api/takes/take1/run", json={}, headers=AUTH).json()["data"]
    rid, pid = run["run_id"], run["pid"]
    _wait(c, rid, lambda v: v["events_run"] == "fake-1")
    assert c.post(f"/api/runs/{rid}/pause", json={}, headers=AUTH).json()["data"]["state"] == "paused"

    def state():
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(") ")[1][0]

    t0 = time.time()
    while state() != "T" and time.time() - t0 < 5:  # the stop is delivered asynchronously
        time.sleep(0.02)
    assert state() == "T"
    assert c.post(f"/api/runs/{rid}/resume", json={}, headers=AUTH).json()["data"]["state"] == "running"
    c.post(f"/api/runs/{rid}/pause", json={}, headers=AUTH)
    # Control endpoints accept a genuinely empty POST as well as the JSON body used by the browser client.
    r = c.post(f"/api/runs/{rid}/cancel", headers=AUTH)  # a paused run is continued so it can take the SIGTERM
    assert r.status_code == 200 and r.json()["data"]["state"] == "cancelled"
    v = _wait(c, rid, lambda v: v["ended"] is not None)
    assert v["state"] == "cancelled" and v["exit_code"] != 0
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert c.post(f"/api/runs/{rid}/cancel", json={}, headers=AUTH).status_code == 409
    assert c.post(f"/api/runs/{rid}/pause", json={}, headers=AUTH).status_code == 409
    assert c.get("/api/runs/nope", headers=AUTH).status_code == 404


def test_cancel_route_accepts_a_bodyless_post(root, monkeypatch):
    """The guard accepts an empty control POST for both missing and real runs."""
    c = make_client(root)
    r = c.post("/api/runs/nope/cancel", headers=AUTH)
    assert r.status_code == 404 and r.json()["error"]["kind"] == "not_found"

    stub = Run("stub", "take1", "talking-head", root / "take1" / "_rushes" / "talking-head", [])
    c.app.state.runs._runs[stub.run_id] = stub

    def cancel(run):
        assert run is stub
        run.state = "cancelled"

    monkeypatch.setattr(c.app.state.runs, "cancel", cancel)
    r = c.post("/api/runs/stub/cancel", headers=AUTH)
    assert r.status_code == 200 and r.json()["data"]["state"] == "cancelled"


def test_cancel_kills_a_group_that_ignores_sigterm(root, tmp_path):
    script = tmp_path / "stubborn.py"
    ready = tmp_path / "ready"
    script.write_text(
        f"import pathlib, signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\npathlib.Path({str(ready)!r}).touch()\ntime.sleep(60)\n"
    )
    c = make_client(root)
    runs = c.app.state.runs
    runs.prefix = [sys.executable, str(script)]
    run = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", ["run"])
    deadline = time.monotonic() + 30
    while not ready.exists() and time.monotonic() < deadline:  # SIGTERM must reach it after it chose to ignore it
        time.sleep(0.05)
    runs.cancel(run, grace_s=0.5)
    assert run.done.wait(10) and run.state == "cancelled" and run.exit_code == (-9 if os.name == "posix" else 137)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_real_run_over_api(sample_run):
    """A real `rushes run --to cut` through the API: events arrive on the pipe and in work/events.ndjson."""
    import shutil

    root = sample_run.take.parent
    shutil.move(str(sample_run.out), sample_run.take / "_rushes" / "talking-head")
    c = make_client(root)
    r = c.post("/api/takes/take/run", json={"to": "cut", "set": ["render.width=640", "render.height=360"]}, headers=AUTH)
    assert r.status_code == 202, r.text
    v = _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] in ("done", "failed"), secs=120)
    assert v["state"] == "done", v["stderr_tail"]
    assert v["envelope"]["command"] == "run" and v["envelope"]["ok"] and v["last_event"]["type"] == "run_end"
    lines = (sample_run.take / "_rushes" / "talking-head" / "work" / "events.ndjson").read_text().splitlines()
    assert json.loads(lines[0])["run"] == v["events_run"]


# ------------------------------------------------------------------------------------------------ events WebSocket


def _ev(run, seq, type_="progress", stage="cut"):
    return json.dumps({"schema": "rushes.event/1", "type": type_, "seq": seq, "t": 0, "run": run, "stage": stage}) + "\n"


def test_ws_replays_then_follows_and_restarts(root):
    work = root / "take1" / "_rushes" / "talking-head" / "work"
    work.mkdir(parents=True)
    f = work / "events.ndjson"
    f.write_text(_ev("r1", 0, "run_start", None) + _ev("r1", 1, "start") + _ev("r1", 2))
    c = make_client(root)
    with c.websocket_connect("/api/events/take1?profile=talking-head", headers=WS) as ws:
        assert [json.loads(ws.receive_text())["seq"] for _ in range(3)] == [0, 1, 2]
        with open(f, "a") as h:
            h.write(_ev("r1", 3)[:20])  # a partial line is held back
            h.flush()
            time.sleep(0.4)
            h.write(_ev("r1", 3)[20:])
        assert json.loads(ws.receive_text())["seq"] == 3
        f.write_text(_ev("r2", 0, "run_start", None))  # a new run truncates the file
        m = json.loads(ws.receive_text())
        assert m["run"] == "r2" and m["seq"] == 0
        with open(f, "a") as h:
            h.write(_ev("r2", 1, "start"))
        assert json.loads(ws.receive_text())["seq"] == 1


def test_ws_waits_for_the_file(root):
    c = make_client(root)
    (root / "take1" / "_rushes" / "talking-head").mkdir(parents=True)
    with c.websocket_connect("/api/events/take1", headers=WS) as ws:
        time.sleep(0.3)
        work = root / "take1" / "_rushes" / "talking-head" / "work"
        work.mkdir()
        (work / "events.ndjson").write_text(_ev("r1", 0, "run_start", None))
        assert json.loads(ws.receive_text())["run"] == "r1"


def test_ws_needs_token_host_origin(root):
    from starlette.websockets import WebSocketDisconnect

    c = make_client(root)
    (root / "take1" / "_rushes" / "talking-head" / "work").mkdir(parents=True)
    for headers, url in (
        ({"Host": WS["Host"]}, "/api/events/take1"),
        ({**WS, "Origin": "http://evil.example"}, "/api/events/take1"),
        (AUTH, "/api/events/take1"),
        (WS, "/api/events/..%2F..%2Fetc"),
        (WS, "/api/events/take1?profile=../x"),
    ):
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect(url, headers=headers) as ws:
                ws.receive_text()
    with c.websocket_connect(f"/api/events/take1?t={TOKEN}", headers={"Origin": BASE, "Host": WS["Host"]}) as ws:
        pass


def test_ws_forwards_unknown_event_types_verbatim(root):
    work = root / "take1" / "_rushes" / "talking-head" / "work"
    work.mkdir(parents=True)
    line = '{"schema":"rushes.event/1","type":"considering","seq":0,"run":"r","candidates":[1,2],"x":{"y":null}}'
    (work / "events.ndjson").write_text(line + "\n", encoding="utf-8", newline="\n")
    with make_client(root).websocket_connect("/api/events/take1", headers=WS) as ws:
        assert ws.receive_text() == line


def test_draft_run_argv(root, fake, monkeypatch):
    from rushes.cli import build_parser
    from rushes.serve.spec import capabilities

    if not capabilities(build_parser())["draft"]:
        pytest.skip("R1 not in this build")
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    argv_file = fake(c)
    r = c.post("/api/takes/take1/run", json={"tier": "draft", "height": 720}, headers=AUTH)
    assert r.status_code == 202, r.text
    _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] == "done")
    argv = json.loads(argv_file.read_text())
    assert argv[argv.index("--tier") + 1] == "draft" and argv[argv.index("--height") + 1] == "720" and "--events" not in argv


# ------------------------------------------------------------------------------------------------ fix round 1


def test_control_after_exit_never_signals(root, fake, monkeypatch):
    """Once the process has exited (even before it is reaped and the state flips), pause / resume / cancel refuse and
    send no signal: the pid and process group may belong to someone else by then."""
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    fake(c)
    rid = c.post("/api/takes/take1/run", json={}, headers=AUTH).json()["data"]["run_id"]
    _wait(c, rid, lambda v: v["state"] == "done")
    run = c.app.state.runs.get(rid)
    sent = []
    monkeypatch.setattr("os.killpg", lambda pgid, sig: sent.append(sig), raising=False)  # none on Windows
    monkeypatch.setattr("os.kill", lambda pid, sig: sent.append(sig) if sig else None)
    monkeypatch.setattr("rushes.procs.terminate_job", sent.append)
    actions = ("pause", "resume", "cancel") if os.name == "posix" else ("cancel",)  # Windows cannot pause a run
    for action in actions:
        r = c.post(f"/api/runs/{rid}/{action}", json={}, headers=AUTH)
        assert r.status_code == 409 and r.json()["error"]["kind"] == "locked", action
    run.state = "running"  # the window the review found: exited, not yet marked done
    assert run.exited
    assert c.post(f"/api/runs/{rid}/{actions[0]}", json={}, headers=AUTH).status_code == 409
    assert sent == [] and run.state == "running"


def test_ended_runs_are_pruned_and_logs_closed(root, fake, monkeypatch):
    import rushes.serve.runs as R

    monkeypatch.setattr(R, "KEEP_ENDED", 2)
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    fake(c)
    runs, ids = c.app.state.runs, []
    for _ in range(4):
        rid = c.post("/api/takes/take1/run", json={}, headers=AUTH).json()["data"]["run_id"]
        _wait(c, rid, lambda v: v["state"] == "done")
        ids.append(rid)
    first = ids[0]
    kept = [r["run_id"] for r in c.get("/api/runs", headers=AUTH).json()["data"]]
    assert first not in kept and ids[-1] in kept and len(kept) <= 3
    assert runs.get(first) is None


def test_ws_connections_capped_per_take(root):
    from contextlib import ExitStack

    from starlette.websockets import WebSocketDisconnect

    import rushes.serve.app as A

    work = root / "take1" / "_rushes" / "talking-head" / "work"
    work.mkdir(parents=True)
    (work / "events.ndjson").write_text(_ev("r1", 0, "run_start", None))
    c = make_client(root)
    with ExitStack() as stack:
        for _ in range(A.WS_PER_TAKE):
            ws = stack.enter_context(c.websocket_connect("/api/events/take1", headers=WS))
            ws.receive_text()
        with pytest.raises(WebSocketDisconnect) as e:
            with c.websocket_connect("/api/events/take1", headers=WS) as ws:
                ws.receive_text()
        assert e.value.code == 1013
    with c.websocket_connect("/api/events/take1", headers=WS) as ws:  # freed when they close
        assert json.loads(ws.receive_text())["seq"] == 0


def test_ws_drops_a_runaway_line(root, monkeypatch):
    import rushes.serve.app as A

    monkeypatch.setattr(A, "WS_MAX_LINE", 1000)
    work = root / "take1" / "_rushes" / "talking-head" / "work"
    work.mkdir(parents=True)
    (work / "events.ndjson").write_text(_ev("r1", 0, "run_start", None) + "x" * 5000 + "\n" + _ev("r1", 1))
    with make_client(root).websocket_connect("/api/events/take1", headers=WS) as ws:
        assert [json.loads(ws.receive_text())["seq"] for _ in range(2)] == [0, 1]


# ------------------------------------------------------------------------------------------------ fix round 2

# The leader exits on SIGTERM; its child (same process group) ignores SIGTERM and lives on. The leader holds the signal
# back and waits for it: a handler and a sleep lose one that comes between the two, and the leader sleeps on.
LEADER = r"""
import os, signal, sys, time
signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
pid = os.fork()
if pid == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    fd = os.open(os.devnull, os.O_RDWR)
    for i in (0, 1, 2):
        os.dup2(fd, i)
    time.sleep(300)
    os._exit(0)
open(os.environ["CHILD_PID"], "w").write(str(pid))
signal.sigwait({signal.SIGTERM})
os._exit(1)
"""


@pytest.mark.skipif(not hasattr(os, "pidfd_open"), reason="POSIX process groups and pidfd (Linux)")
def test_cancel_kills_children_that_outlive_the_leader(root, tmp_path, monkeypatch):
    script = tmp_path / "leader.py"
    script.write_text(LEADER)
    pid_file = tmp_path / "child.pid"
    monkeypatch.setenv("CHILD_PID", str(pid_file))
    c = make_client(root)
    runs = c.app.state.runs
    runs.prefix = [sys.executable, str(script)]
    run = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", ["run"])
    t0 = time.time()
    while not pid_file.exists() or not pid_file.read_text():
        assert time.time() - t0 < 10
        time.sleep(0.05)
    child = os.pidfd_open(int(pid_file.read_text()))  # this process and no later one with its number
    try:
        runs.cancel(run, grace_s=300)  # the leader exits at once on SIGTERM; the kill timer would be far too late
        assert run.done.wait(30) and run.state == "cancelled"
        # the system says when it has ended; it would live for minutes. A busy machine may take seconds over it.
        assert select.select([child], [], [], 30)[0], "the child outlived the cancelled run"
    finally:
        os.close(child)


@pytest.mark.skipif(os.name == "nt", reason="Windows ends a run and its programs in one step")
@pytest.mark.parametrize("what", ["edit", "storyboard"])
def test_stop_in_the_studio_reaches_the_run_before_its_programs(root, tmp_path, what):
    """Else ffmpeg can end before the run hears of the stop, and the studio says that a step failed."""
    from rushes.serve import storyboard

    script, ready, asked = tmp_path / "run.py", tmp_path / "ready", tmp_path / "asked"
    script.write_text(RUN_WITH_PROGRAM)
    argv = [sys.executable, str(script), str(ready), str(asked)]
    if what == "edit":
        runs = make_client(root).app.state.runs
        runs.prefix = argv[:2]
        run = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", argv[2:], events=False)
        proc = run.proc
    else:
        proc = subprocess.Popen(argv, cwd=tmp_path, start_new_session=True)
    t0 = time.time()
    while not ready.exists():
        assert time.time() - t0 < 20
        time.sleep(0.02)
    if what == "edit":
        runs.cancel(run)
        assert run.done.wait(20) and run.state == "cancelled"
    else:
        makers = storyboard.Makers(root)
        makers._all[("take1", "talking-head")] = storyboard.Making(proc)
        assert makers.stop("take1", "talking-head")["state"] == "running"  # until it has ended
    assert proc.wait(20) == 143 and not asked.exists()


# The program of an edit starts another one (as it starts FFmpeg), which writes as long as it lives.
WITH_CHILD = r"""
import os, subprocess, sys, time
beat = "import sys, time\nwhile True:\n    open(sys.argv[1], 'a').write('.')\n    time.sleep(0.05)"
quiet = {k: subprocess.DEVNULL for k in ("stdin", "stdout", "stderr")}
subprocess.Popen([sys.executable, "-c", beat, os.environ["BEAT"]], **quiet)
time.sleep(60)
"""


@pytest.mark.parametrize("how", ["cancel", "shutdown"])
def test_what_an_edit_started_ends_with_it(root, tmp_path, monkeypatch, how):
    """On every system: a cancelled edit, and one that runs when the server ends, leave no program behind."""
    script, beat = tmp_path / "with_child.py", tmp_path / "beat"
    script.write_text(WITH_CHILD)
    monkeypatch.setenv("BEAT", str(beat))
    runs = make_client(root).app.state.runs
    runs.prefix = [sys.executable, str(script)]
    run = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", ["run"], events=False)
    t0 = time.time()
    while not beat.exists():
        assert time.time() - t0 < 20
        time.sleep(0.05)
    if how == "cancel":
        runs.cancel(run)
    else:
        runs.shutdown()
    assert run.done.wait(10) and run.state == "cancelled"
    time.sleep(0.3)
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size


def test_shutdown_survives_a_failing_cancel(root, fake, monkeypatch):
    c = make_client(root)
    fake(c)
    runs = c.app.state.runs
    a = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", ["run"])
    (root / "take2").mkdir()
    b = runs.start("take2", "talking-head", root / "take2" / "_rushes" / "talking-head", ["run"])
    real = runs.cancel
    calls = []

    def flaky(run, grace_s=5.0):
        calls.append(run.run_id)
        if len(calls) == 1:
            raise OSError("boom")
        return real(run, grace_s=grace_s)

    monkeypatch.setattr(runs, "cancel", flaky)
    runs.shutdown()  # the first cancel raises; the other run is still cancelled
    assert len(calls) == 2
    other, failed = runs.get(calls[1]), runs.get(calls[0])
    assert other.done.wait(10) and other.state == "cancelled"
    real(failed, grace_s=0.5)
    assert failed.done.wait(10) and {a.run_id, b.run_id} == set(calls)


def test_pruned_run_view_is_safe(root, fake, monkeypatch):
    """A run record still held by a caller after pruning (its log closed) still renders its stderr tail."""
    import rushes.serve.runs as R

    monkeypatch.setattr(R, "KEEP_ENDED", 0)
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    fake(c)
    runs = c.app.state.runs
    first = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", ["run"])
    assert first.done.wait(10)
    second = runs.start("take1", "talking-head", root / "take1" / "_rushes" / "talking-head", ["run"])
    assert runs.get(first.run_id) is None and first.log.closed
    assert isinstance(first.view()["stderr_tail"], str)
    assert second.done.wait(10)


def test_ws_refused_without_a_run_folder_and_capped_globally(root, monkeypatch):
    from contextlib import ExitStack

    from starlette.websockets import WebSocketDisconnect

    import rushes.serve.app as A

    c = make_client(root)
    # take1 has never run: no _rushes/talking-head. It opens first: a browser is told no code of a refused socket
    with c.websocket_connect("/api/events/take1", headers=WS) as ws, pytest.raises(WebSocketDisconnect) as e:
        ws.receive_text()
    assert e.value.code == 4404
    monkeypatch.setattr(A, "WS_TOTAL", 3)
    c = make_client(root)
    for i in range(4):
        take = root / f"t{i}"
        (take / "_rushes" / "talking-head" / "work").mkdir(parents=True)
        (take / "_rushes" / "talking-head" / "work" / "events.ndjson").write_text(_ev("r", 0, "run_start", None))
    with ExitStack() as stack:
        for i in range(3):
            ws = stack.enter_context(c.websocket_connect(f"/api/events/t{i}", headers=WS))
            ws.receive_text()
        with pytest.raises(WebSocketDisconnect) as e:
            with c.websocket_connect("/api/events/t3", headers=WS) as ws:
                ws.receive_text()
        assert e.value.code == 1013


def test_signoff_field_turns_the_render_gate_on(root, fake, monkeypatch):
    """Hands-on mode: `signoff: true` asks for review.signoff without opening the set allowlist to a gate key."""
    monkeypatch.setenv("FAKE_SLEEP", "0")
    c = make_client(root)
    argv_file = fake(c)
    r = c.post("/api/takes/take1/run", json={"signoff": True}, headers=AUTH)
    assert r.status_code == 202, r.text
    _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] == "done")
    assert "--set=review.signoff=true" in json.loads(argv_file.read_text())
    r = c.post("/api/takes/take1/rerun", json={"stage": "cut", "signoff": True}, headers=AUTH)
    assert r.status_code == 202, r.text
    _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] == "done")
    assert "--set=review.signoff=true" in json.loads(argv_file.read_text())
    for body in (
        {"signoff": False},
        {"signoff": None},
        {"signoff": "true"},
        {"signoff": 1},
        {"signoff": True, "no_signoff": True},
    ):
        r = c.post("/api/takes/take1/run", json=body, headers=AUTH)
        assert r.status_code == 400, body
    assert c.post("/api/takes/take1/run", json={"set": ["review.signoff=true"]}, headers=AUTH).status_code == 400


@pytest.mark.parametrize(
    ("rc", "kind", "stage", "status", "state"),
    [
        (6, "needs_answer", "plan", "held", "waiting"),
        (1, "gate_failed", "render", "held", "waiting"),  # a sign-off
        (2, "bad_input", "plan", "held", "failed"),  # the profile could not make a storyboard: no person can answer that
        (1, "gate_failed", "qa", "failed", "failed"),
        (1, "stage_failed", "cut", "failed", "failed"),
    ],
)
def test_a_run_that_waits_for_a_person_is_waiting_not_failed(root, fake, monkeypatch, rc, kind, stage, status, state):
    monkeypatch.setenv("FAKE_SLEEP", "0")
    error = {"kind": kind, "message": "look", "stage": stage, "file": None, "fix": ""}
    monkeypatch.setenv(
        "FAKE_END", json.dumps({"rc": rc, "env": {"ok": False, "data": {"stages": {stage: status}}, "error": error}})
    )
    c = make_client(root)
    fake(c)
    run = c.post("/api/takes/take1/run", json={}, headers=AUTH).json()["data"]
    v = _wait(c, run["run_id"], lambda v: v["ended"] is not None)
    assert v["state"] == state and v["exit_code"] == rc


def test_the_project_list_names_the_checks_a_finished_video_passed_with_a_remark(root):
    run = root / "take1" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "out" / "master.mp4").write_bytes(b"x")
    (run / "state.json").write_text(json.dumps({"stages": {"cut": {"status": "done", "at": "2026-01-01T10:00:00Z"}}}))
    c = make_client(root)

    def warned(text):
        (run / "out" / "qa.json").write_text(text)
        got = c.get("/api/takes", headers=AUTH).json()["data"][0]["runs"][0]
        assert got["status"] == "done"
        return got.get("warned")

    assert warned(json.dumps({"pass": True, "warned": ["shot_rhythm"]})) == ["shot_rhythm"]
    assert warned(json.dumps({"pass": True, "warned": ["shot_rhythm", "loudness"]})) == ["shot_rhythm", "loudness"]  # read again
    # nothing to say, or a file nobody can read, is no reason to lose the list
    for text in (json.dumps({"warned": []}), json.dumps({"warned": 3}), json.dumps({"warned": [1, None]}), "[]", "{", "null"):
        assert warned(text) is None, text


def test_the_project_list_says_what_a_project_waits_for(root):
    run = root / "take1" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "out" / "master.mp4").write_bytes(b"x")
    c = make_client(root)

    def row(**stages):
        doc = {n: {"at": f"2026-01-01T10:00:0{i}Z", **s} for i, (n, s) in enumerate(stages.items())}
        (run / "state.json").write_text(json.dumps({"stages": doc}))
        got = c.get("/api/takes", headers=AUTH).json()["data"][0]["runs"][0]
        return {k: got.get(k) for k in ("status", "waits_for", "checks_failed")}

    board = {"status": "held", "error": "The storyboard is waiting for your approval."}
    sign = {"status": "held", "error": "review.signoff is on and the final render needs cut signed"}
    qa = {"status": "failed", "failed_checks": [{"id": "a"}, {"id": "b"}]}
    nothing = {"waits_for": None, "checks_failed": None}
    assert row(plan=board) == {"status": "waiting", "waits_for": "storyboard", "checks_failed": None}
    assert row(qa=qa, plan=board)["status"] == "waiting"  # the check failed in the build before
    assert row(render=sign) == {"status": "waiting", "waits_for": "signoff", "checks_failed": None}
    assert row(cut={"status": "done"}, qa=qa) == {"status": "failed", "waits_for": None, "checks_failed": 2}
    assert row(cut={"status": "failed"}, qa=qa) == {"status": "failed", **nothing}
    assert row(cut={"status": "done"}) == {"status": "done", **nothing}
    # the check failed for the video before this one: this one has not been checked yet
    assert row(render={"status": "done"}, qa=qa) == {"status": "failed", "waits_for": None, "checks_failed": 2}
    assert row(qa=qa, render={"status": "done"}) == {"status": "partial", **nothing}
    # a damaged file is no reason to lose the list
    for odd in (3, "x", {"a": 1}, None):
        assert row(qa={"status": "failed", "failed_checks": odd}) == {"status": "failed", **nothing}
    for odd in ([], [1], {"stages": []}, {"stages": 3}, {"stages": {"cut": 3, "qa": None}}):
        (run / "state.json").write_text(json.dumps(odd))
        assert c.get("/api/takes", headers=AUTH).status_code == 200

    def cut_short(**stages):
        row(**stages)
        return c.get("/api/takes", headers=AUTH).json()["data"][0]["runs"][0].get("interrupted")

    assert cut_short(cut={"status": "failed", "kind": "interrupted"}) is True
    assert cut_short(cut={"status": "failed", "kind": "internal"}) is False
    assert cut_short(cut={"status": "done"}) is None


def test_the_project_list_says_that_all_is_signed(root):
    from rushes import signoff

    run = root / "take1" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "out" / "master.mp4").write_bytes(b"x")  # the video of an earlier build
    done = {"status": "done", "key": "k", "at": "2026-01-01T10:00:00Z"}
    held = {"status": "held", "at": "2026-01-01T11:00:00Z", "error": "review.signoff is on and the final render needs cut signed"}
    stages = {n: done for names in signoff.GROUPS.values() for n in names} | {"render": held}
    (run / "state.json").write_text(json.dumps({"stages": stages}))
    c = make_client(root)
    row = lambda: c.get("/api/takes", headers=AUTH).json()["data"][0]["runs"][0]  # noqa: E731
    assert row()["status"] == "waiting" and "ready" not in row()
    doc: dict = {}
    for group in signoff.ORDER:
        doc = signoff.sign(doc, group, signoff.fingerprints(stages), at="2026-01-01T12:00:00Z")
    signoff.save(run, doc)
    assert row()["ready"] == "signoff", "nobody made the new video yet: the project is not simply done"


def test_a_run_keeps_what_each_step_took_before_it_and_when_it_was_paused(root, fake):
    """The studio's bar and time follow one expectation for the whole run, though the build writes its own times over it."""
    c = make_client(root)
    fake(c)
    state = root / "take1" / "_rushes" / "talking-head" / "state.json"
    state.parent.mkdir(parents=True)
    rows = {
        "cut": {"status": "done", "secs": 12.5},
        "matte": {"status": "running", "secs": 300},  # its program was killed: the time is the one before
        "qa": {"status": "failed", "secs": 0.2},  # how long it took to fail
        "scan": {"status": "done"},
        "render": {"status": "done", "secs": True},
    }
    state.write_text(json.dumps({"stages": rows}))
    run = c.post("/api/takes/take1/run", json={}, headers=AUTH).json()["data"]
    want = {"cut": 12.5, "matte": 300.0}
    assert run["expected"] == want and run["pauses"] == []
    state.write_text(json.dumps({"stages": {"cut": {"status": "done", "secs": 1}}}))
    assert c.get("/api/runs", headers=AUTH).json()["data"][0]["expected"] == want
    if os.name == "posix":
        one = c.post(f"/api/runs/{run['run_id']}/pause", json={}, headers=AUTH).json()["data"]["pauses"]
        assert len(one) == 1 and one[0][0] >= run["started"] and one[0][1] is None
        c.post(f"/api/runs/{run['run_id']}/pause", json={}, headers=AUTH)
        two = c.post(f"/api/runs/{run['run_id']}/resume", json={}, headers=AUTH).json()["data"]["pauses"]
        assert len(two) == 1 and two[0][1] >= two[0][0] == one[0][0]
    c.post(f"/api/runs/{run['run_id']}/cancel", json={}, headers=AUTH)
    _wait(c, run["run_id"], lambda v: v["ended"] is not None)


def test_a_first_run_and_a_damaged_state_expect_nothing(tmp_path):
    assert step_seconds(tmp_path) == {}
    for text in ("{", "[]", '{"stages": []}', '{"stages": {"cut": "x"}}', '{"stages": {"cut": {"status": "done", "secs": NaN}}}'):
        (tmp_path / "state.json").write_text(text)
        assert step_seconds(tmp_path) == {}


@pytest.mark.parametrize("signoff", [True, False])
def test_the_project_list_keeps_the_runs_signoff_choice_at_the_storyboard(root, signoff):
    run = root / "take1" / "_rushes" / "talking-head"
    run.mkdir(parents=True)
    board = {"status": "held", "error": "The storyboard is waiting for your approval."}
    state = {"stages": {"plan": board}, "profile_values": {"review.signoff": signoff}}
    (run / "state.json").write_text(json.dumps(state))
    row = make_client(root).get("/api/takes", headers=AUTH).json()["data"][0]["runs"][0]
    assert row["waits_for"] == "storyboard"
    assert row["signoff"] is signoff
