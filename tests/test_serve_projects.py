"""rushes serve: project names in GET /api/takes, rename, delete to the trash, restore, the trash job (#256, #257)."""

# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
import json

import pytest

pytest.importorskip("starlette")

from rushes.cache import RunLock  # noqa: E402
from rushes.serve.app import empty_trash  # noqa: E402
from rushes.serve.runs import Run  # noqa: E402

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
