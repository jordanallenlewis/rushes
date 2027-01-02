"""rushes serve: project names in GET /api/takes, rename, delete to the trash, restore, the trash job (#256, #257)."""

# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
import json
import os

import pytest

pytest.importorskip("starlette")

from rushes.cache import RunLock  # noqa: E402
from rushes.serve.app import _takes, empty_trash  # noqa: E402
from rushes.serve.runs import Run, Runs  # noqa: E402

from .test_serve_api import AUTH, make_client  # noqa: E402


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CONFIG_DIR", str(tmp_path / "cfg"))


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    take = r / "take1"
    for prof in ("talking-head", "screencast"):
        (take / "_rushes" / prof / "out").mkdir(parents=True)
        (take / "_rushes" / prof / "out" / "master.mp4").write_bytes(b"\0" * 4096)
    (take / "take.mp4").write_bytes(b"\x00" * 10)
    meta = {"snippet": {"title": "How I run agents at home"}}
    (take / "_rushes" / "talking-head" / "out" / "meta.json").write_text(json.dumps(meta))
    return r


def rows(c) -> dict:
    (t,) = c.get("/api/takes", headers=AUTH).json()["data"]
    return {r["profile"]: r for r in t["runs"]}


def test_master_and_final_checks_are_separate(root):
    od = root / "take1" / "_rushes" / "talking-head"
    master = od / "out/master.mp4"
    report = od / "out/qa.json"
    state = {"render": {"status": "done", "at": "2026-01-01T00:00:00Z"}, "qa": {"status": "done", "at": "2026-01-01T00:00:01Z"}}
    (od / "state.json").write_text(json.dumps({"stages": state}))
    runs = Runs(root)

    def checks():
        row = next(r for r in _takes(root, runs)[0]["runs"] if r["profile"] == "talking-head")
        assert row["master"] and row["status"] == "done"
        return row["checks"]

    assert checks() is None  # render removed the report but an older stage record remains
    for text in (
        "{",
        "{}",
        '{"pass":true,"gates":{}}',
        '{"gates":{"audio":true}}',
        '{"pass":true,"gates":{"audio":"yes"}}',
        '{"pass":true,"gates":{"audio":true},"failed":""}',
        '{"pass":true,"gates":{"audio":false}}',
    ):
        report.write_text(text)
        assert checks() is None
    report.write_text(json.dumps({"pass": True, "gates": {"audio": True, "picture": False}, "warned": ["picture"]}))
    assert checks() == {"passed": 1, "warned": 1, "failed": 0}
    report.write_text(
        json.dumps({"pass": False, "gates": {"audio": False, "picture": False}, "warned": ["picture"], "failed": ["audio"]})
    )
    assert checks() == {"passed": 0, "warned": 1, "failed": 1}
    report.write_text(json.dumps({"pass": True, "gates": {"audio": True}}))
    assert checks() == {"passed": 1, "warned": 0, "failed": 0}
    state["qa"]["at"] = "2025-12-31T23:59:59Z"
    (od / "state.json").write_text(json.dumps({"stages": state}))
    assert checks() is None
    state["qa"]["status"] = "failed"
    (od / "state.json").write_text(json.dumps({"stages": state}))
    assert checks() is None
    state["qa"]["status"] = "done"
    state["qa"]["at"] = "2026-01-01T00:00:01Z"
    (od / "state.json").write_text(json.dumps({"stages": state}))
    later = report.stat().st_mtime_ns + 1_000_000_000
    os.utime(master, ns=(later, later))
    assert checks() is None


def test_only_the_completed_check_owns_its_saved_input(root):
    from rushes.pipeline import run_file_fp

    od = root / "take1" / "_rushes" / "talking-head"
    master = od / "out/master.mp4"
    qa = {"status": "done", "at": "2026-01-02", "inputs": {"out/master.mp4": run_file_fp(od, {}, master, "qa")}}
    stages = {"render": {"status": "done", "at": "2026-01-01"}, "qa": qa}
    (od / "state.json").write_text(json.dumps({"stages": stages}))
    report = od / "out/qa.json"
    report.write_text(json.dumps({"pass": True, "gates": {"sound": True}}))
    runs = Runs(root)

    def row():
        return next(r for r in _takes(root, runs)[0]["runs"] if r["profile"] == "talking-head")

    assert row()["checks"]["passed"] == 1
    master.write_bytes(b"x" * master.stat().st_size)
    report.touch()
    assert row()["checks"] is None
    # A failure keeps the last successful input in the stage record.
    qa["status"] = "failed"
    (od / "state.json").write_text(json.dumps({"stages": stages}))
    report.write_text(json.dumps({"pass": False, "gates": {"sound": False}}))
    assert row()["status"] == "failed"
    assert row()["checks"] == {"passed": 0, "warned": 0, "failed": 1}


def test_takes_list_the_video_title_and_a_rename_sticks(root):
    c = make_client(root)
    r = rows(c)
    assert r["talking-head"]["name"] == "How I run agents at home" and r["talking-head"]["name_source"] == "title"
    assert r["screencast"]["name"] == "take1" and r["screencast"]["name_source"] == "take" and r["screencast"]["title"] is None
    res = c.post("/api/takes/take1/name", json={"profile": "talking-head", "name": "Team demo"}, headers=AUTH)
    assert res.status_code == 200 and res.json()["command"] == "project rename", res.text
    assert rows(c)["talking-head"]["name"] == "Team demo"
    res = c.post("/api/takes/take1/name", json={"profile": "talking-head", "name": None}, headers=AUTH)
    assert res.json()["data"]["name"] == "How I run agents at home"
    assert c.post("/api/takes/take1/name", json={"profile": "talking-head", "name": 3}, headers=AUTH).status_code == 400
    assert c.post("/api/takes/nope/name", json={"profile": "talking-head", "name": "x"}, headers=AUTH).status_code == 404


def test_delete_dry_run_then_trash_then_restore(root):
    c = make_client(root)
    res = c.post("/api/takes/take1/delete", json={"profiles": ["talking-head", "screencast"], "dry_run": True}, headers=AUTH)
    assert res.status_code == 200, res.text
    d = res.json()["data"]
    assert d["bytes"] >= 8192 and [p["name"] for p in d["projects"]] == ["How I run agents at home", "take1"]
    assert len(rows(c)) == 2  # a dry run moves nothing
    d = c.post("/api/takes/take1/delete", json={"profiles": ["talking-head"]}, headers=AUTH).json()["data"]
    tid = d["projects"][0]["trash_id"]
    assert list(rows(c)) == ["screencast"] and (root / "take1" / "take.mp4").is_file()
    trash = c.get("/api/trash", headers=AUTH).json()["data"]["trash"]
    assert [(e["take"], e["trash_id"]) for e in trash] == [("take1", tid)]
    assert empty_trash(root) == 0  # inside the undo window: kept
    res = c.post("/api/takes/take1/restore", json={"id": tid}, headers=AUTH)
    assert res.status_code == 200 and res.json()["data"]["profile"] == "talking-head"
    assert set(rows(c)) == {"talking-head", "screencast"}
    res = c.post("/api/takes/take1/restore", json={"id": tid}, headers=AUTH)
    assert res.status_code == 400  # gone from the trash
    assert c.post("/api/takes/take1/restore", json={}, headers=AUTH).status_code == 400


def test_delete_refuses_a_running_project_and_bad_bodies(root):
    c = make_client(root)
    with RunLock(root / "take1" / "_rushes" / "screencast"):
        res = c.post("/api/takes/take1/delete", json={"profiles": ["screencast"]}, headers=AUTH)
    assert res.status_code == 409 and res.json()["error"]["kind"] == "locked"
    runs = c.app.state.runs  # a run this server accepted, before its process takes the lock
    od = root / "take1" / "_rushes" / "talking-head"
    runs._runs["r1"] = Run("r1", "take1", "talking-head", od, [])
    res = c.post("/api/takes/take1/delete", json={"profile": "talking-head"}, headers=AUTH)
    assert res.status_code == 409 and "/api/runs/r1/cancel" in res.json()["error"]["fix"]
    del runs._runs["r1"]
    for body in ({}, {"profiles": []}, {"profiles": [1]}, {"profiles": ["../x"]}, {"profiles": ["a"], "rm": True}):
        assert c.post("/api/takes/take1/delete", json=body, headers=AUTH).status_code == 400, body
    assert set(rows(c)) == {"talking-head", "screencast"}


def test_permanent_delete_and_the_trash_job(root):
    c = make_client(root)
    d = c.post("/api/takes/take1/delete", json={"profiles": ["screencast"], "permanent": True}, headers=AUTH).json()["data"]
    assert d["projects"][0]["trash_id"] is None and not (root / "take1" / "_rushes" / "screencast").exists()
    c.post("/api/takes/take1/delete", json={"profiles": ["talking-head"]}, headers=AUTH)
    entry = next((root / "take1" / "_rushes" / ".trash").iterdir())
    m = json.loads((entry / ".trashed.json").read_text())
    (entry / ".trashed.json").write_text(json.dumps({**m, "trashed_at": m["trashed_at"] - 8 * 86400}))
    assert empty_trash(root) >= 4096 and not (root / "take1" / "_rushes" / ".trash").exists()
    (t,) = c.get("/api/takes", headers=AUTH).json()["data"]
    assert t["runs"] == [] and t["videos"] == ["take.mp4"]  # the footage stays, ready for a new run


def test_capability_flag(root):
    caps = make_client(root).get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert caps["projects"] is True


def test_serve_empties_expired_trash_at_start(root):
    from rushes import projects

    projects.delete(root / "take1", ["screencast"], now=0.0)  # deleted long ago
    projects.delete(root / "take1", ["talking-head"])  # just now: kept
    with make_client(root) as c:  # the lifespan runs the trash job
        trash = c.get("/api/trash", headers=AUTH).json()["data"]["trash"]
    assert [e["profile"] for e in trash] == ["talking-head"]


def test_hide_a_take_keeps_it_listed_as_hidden_and_restores_it(root):
    c = make_client(root)
    before = {str(f): f.read_bytes() for f in root.rglob("*") if f.is_file()}
    (t,) = c.get("/api/takes", headers=AUTH).json()["data"]
    assert t["hidden"] is False
    res = c.post("/api/takes/take1/hide", json={}, headers=AUTH)
    assert res.status_code == 200 and res.json()["data"] == {"take": "take1", "hidden": True, "changed": True}, res.text
    (t,) = c.get("/api/takes", headers=AUTH).json()["data"]
    assert t["hidden"] is True and len(t["runs"]) == 2
    assert {str(f): f.read_bytes() for f in root.rglob("*") if f.is_file()} == before  # nothing in the take changed
    res = c.post("/api/takes/take1/hide", json={"hidden": False}, headers=AUTH)
    assert res.json()["data"]["hidden"] is False
    assert c.get("/api/takes", headers=AUTH).json()["data"][0]["hidden"] is False
    for body in ({"hidden": "yes"}, {"x": 1}):
        assert c.post("/api/takes/take1/hide", json=body, headers=AUTH).status_code == 400, body
    assert c.post("/api/takes/nope/hide", json={}, headers=AUTH).status_code == 404


def test_delete_with_hide_removes_the_card_and_keeps_the_footage(root):
    c = make_client(root)
    d = c.post("/api/takes/take1/delete", json={"profiles": ["talking-head", "screencast"], "hide": True}, headers=AUTH).json()
    assert d["data"]["hidden"] is True
    (t,) = c.get("/api/takes", headers=AUTH).json()["data"]
    assert t["hidden"] is True and t["runs"] == [] and (root / "take1" / "take.mp4").is_file()


# ---------------------------------------------------------------- round 3: one lock order for start, API delete, CLI delete

SLEEPER = "import sys, time\ntime.sleep(float(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1][0].isdigit() else 30)\n"


def _runs(root, tmp_path):
    import sys

    from rushes.serve.runs import Runs

    script = tmp_path / "sleeper.py"
    script.write_text(SLEEPER)
    runs = Runs(root)
    runs.prefix = [sys.executable, str(script)]  # a run that never takes a lock itself: the server's must cover it
    return runs


def _stop(runs, run):
    """Cancel ``run`` and wait for its real end (``done`` is set once the process is reaped and its output read).
    The bound only stops a hang: a loaded CI runner can take well over 10 s to schedule the kill, the reap and the
    reader threads, so a short wall-clock bound fails tests whose run did end (#559)."""
    runs.cancel(run, grace_s=0.5)
    assert run.done.wait(120), f"run did not end: state={run.state} exited={run.exited} rc={run.proc.poll()}"


@pytest.mark.skipif(not hasattr(__import__("os"), "fork"), reason="the run lock is handed to the run's process on POSIX")
def test_a_cli_delete_after_the_server_accepted_a_run_is_refused(root, tmp_path):
    """Review F1 (round 3): between the server accepting a run and the run's process taking its lock there is no gap;
    a delete from the CLI (no access to the server's registry) is refused for the whole life of the run."""
    from rushes import projects
    from rushes.contract import RushesError

    runs = _runs(root, tmp_path)
    take = root / "take1"
    od = take / "_rushes" / "talking-head"
    run = runs.start("take1", "talking-head", od, [])
    try:
        with pytest.raises(RushesError) as e:
            projects.delete(take, ["talking-head"])
        assert e.value.kind == "locked"
        assert (od / "out" / "master.mp4").is_file()
    finally:
        _stop(runs, run)
    assert projects.delete(take, ["talking-head"])["projects"]  # the run ended: its lock went with its process


def test_a_held_folder_refuses_a_start_and_a_registered_run_refuses_the_hold(root, tmp_path):
    from rushes.contract import RushesError

    runs = _runs(root, tmp_path)
    od = root / "take1" / "_rushes" / "talking-head"
    with runs.hold_folders([od]):
        with pytest.raises(RushesError, match="being deleted"):
            runs.start("take1", "talking-head", od, [])
    runs._runs["r1"] = Run("r1", "take1", "talking-head", od, [])  # accepted, its process not yet started
    with pytest.raises(RushesError) as e:
        with runs.hold_folders([root / "take1" / "_rushes" / "." / "talking-head"]):  # another spelling of it
            pass
    assert e.value.kind == "locked" and "/api/runs/r1/cancel" in e.value.fix
    del runs._runs["r1"]
    with runs.hold_folders([od]):  # holds nest and release
        with runs.hold_folders([od]):
            pass
    assert runs._held_dirs == {}


@pytest.mark.parametrize("permanent", [False, True])
def test_start_and_api_delete_racing_at_a_barrier_never_both_win(root, tmp_path, permanent):
    """Review F1 (round 3): ``Runs.start`` and the API delete (registry hold, then the CLI delete) released together
    from a barrier, many times. Either the delete is refused and the run owns the folder, or the delete finished
    first and the run got a fresh folder at the same path: an accepted run's lock is always on ``<take>/_rushes/<p>``,
    never on a folder moved into the trash."""
    import threading

    from rushes import projects
    from rushes.contract import RushesError
    from rushes.serve.runs import _lock_held

    runs = _runs(root, tmp_path)
    take = root / "take1"
    od = take / "_rushes" / "screencast"
    wins = {"start": 0, "delete": 0, "both": 0}
    for i in range(25):
        od.mkdir(parents=True, exist_ok=True)
        (od / "marker").write_text(str(i))
        gate = threading.Barrier(2)
        got: dict = {}

        def start(gate=gate, got=got):
            gate.wait()
            try:
                got["run"] = runs.start("take1", "screencast", od, [])
            except RushesError as e:
                got["start_err"] = e

        def delete(gate=gate, got=got):
            gate.wait()
            try:
                with runs.hold_folders([od]):  # what POST /api/takes/{take}/delete does around the CLI delete
                    got["deleted"] = projects.delete(take, ["screencast"], permanent=permanent)
            except RushesError as e:
                got["delete_err"] = e

        threads = [threading.Thread(target=start), threading.Thread(target=delete)]
        for t in threads:
            t.start()
        for t in threads:  # wait for both racers' outcomes, not a timing window (#559)
            t.join(120)
            assert not t.is_alive(), f"iteration {i}: a racer is still running: {got}"
        run = got.get("run")
        try:
            assert run or "deleted" in got, got
            for k in ("start_err", "delete_err"):
                assert k not in got or got[k].kind == "locked", got
            if run:
                assert _lock_held(od) if os.name == "posix" else od.is_dir(), (
                    f"iteration {i}: the accepted run's folder was moved away"
                )
                if "deleted" in got:  # the delete finished first: the run has a fresh folder, not the deleted one
                    assert not (od / "marker").exists()
                    wins["both"] += 1
                else:
                    assert (od / "marker").read_text() == str(i)
                    wins["start"] += 1
            else:
                wins["delete"] += 1
        finally:
            if run:
                _stop(runs, run)
    assert sum(wins.values()) == 25
