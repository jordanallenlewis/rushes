"""rushes serve: pairs in both directions (rushes.mesh). The studio is one device, the other one is a shared device with
files and an address of its own."""

from __future__ import annotations

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import lan, mesh, workers  # noqa: E402
from rushes.serve import share_again  # noqa: E402
from rushes.worker import share_folder  # noqa: E402

from .test_lan_pairing import _other  # noqa: E402
from .test_mesh import _old_server, device  # noqa: E402, F401
from .test_serve_api import AUTH, make_client  # noqa: E402
from .test_serve_workers import _ok  # noqa: E402


@pytest.fixture
def studio(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "is_this_computer", lambda addr: False)  # every device of a test is on loopback
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    (tmp_path / "root").mkdir()
    c = make_client(tmp_path / "root", share_host="127.0.0.41", share_port=0)
    yield c
    c.post("/api/sharing", json={"on": False}, headers=AUTH)


def _post(studio, path, body, status=200):  # noqa: ANN001, ANN202
    r = studio.post(path, json=body, headers=AUTH)
    assert r.status_code == status, r.text
    return r.json()["data"] if status == 200 else r.json()["error"]


def _add(studio, d, **body):  # noqa: ANN001, ANN003, ANN202
    return _post(studio, "/api/workers", {"address": d.sharing.url, "code": d.sharing.show_code(), **body})


def test_one_dialog_pairs_both_ways_and_shares_this_device(studio, device):  # noqa: F811
    tower = device("tower").share()
    got = _add(studio, tower, share=True)
    assert got["pair"] == {"both": True, "reached": True} and got["worker"]["both"] is True
    assert got["sharing"]["on"] and got["sharing"]["pairs"][0]["both"] is True
    assert share_again.read(share_folder()).on  # the switch in that dialog is the sharing switch: it stays on
    with tower.at():
        assert workers.rows()[0]["state"] == "ok"  # it uses this studio's device
    assert _post(studio, f"/api/workers/{got['worker']['id']}/remove", {})["workers"] == []
    assert tower.uses() == [] and tower.used_by() == []


def test_a_failed_pair_does_not_leave_sharing_on(studio, device):  # noqa: F811
    tower = device("tower").share()
    code = _other(tower.sharing.show_code())
    e = _post(studio, "/api/workers", {"address": tower.sharing.url, "code": code, "share": True}, 400)
    assert "wrong code" in e["message"]
    assert _ok(studio.get("/api/sharing", headers=AUTH))["on"] is False and not share_again.read(share_folder()).on
    _post(studio, "/api/sharing", {"on": True})  # but what was on before stays on
    _post(studio, "/api/workers", {"address": tower.sharing.url, "code": code, "share": True}, 400)
    assert _ok(studio.get("/api/sharing", headers=AUTH))["on"] is True


def test_saying_no_for_this_device_still_pairs(studio, device):  # noqa: F811
    tower = device("tower").share()
    got = _add(studio, tower, share=False)
    assert got["pair"] == {"both": True, "reached": None} and got["sharing"]["on"] is False
    with tower.at():
        assert (workers.rows()[0]["state"], workers.rows()[0]["why"]) == ("off", mesh.NOT_SHARED)
    _post(studio, "/api/sharing", {"on": True})  # later, on the Hardware page
    mesh.Keeper().tick()
    with tower.at():
        assert workers.rows()[0]["state"] == "ok"


def test_an_older_device_is_said_to_be_older(studio, device, monkeypatch):  # noqa: F811
    tower = device("tower").share()
    with monkeypatch.context() as m:
        _old_server(m)
        got = _add(studio, tower, share=True)
    assert got["pair"] == {"both": False, "reached": None} and got["worker"]["both"] is False


def test_the_other_direction_takes_a_click_on_each_device(studio, device, monkeypatch):  # noqa: F811
    tower = device("tower").share()
    with monkeypatch.context() as m:
        _old_server(m)
        wid = _add(studio, tower)["worker"]["id"]
    got = _post(studio, f"/api/workers/{wid}/both", {})
    (ask,) = tower.sharing.pairing.asks()
    assert got["number"] == ask["number"] == got["workers"][0]["offer"] and got["sharing"]["on"]
    assert tower.uses() == []
    tower.sharing.pairing.answer(ask["id"], True)
    mesh.Keeper().tick()
    (row,) = _ok(studio.get("/api/workers", headers=AUTH))["workers"]
    assert row["both"] is True and row["offer"] is None
    assert len(tower.uses()) == 1


@pytest.mark.parametrize("allow", [True, False])
def test_the_owner_of_this_device_is_asked(studio, device, monkeypatch, allow):  # noqa: F811
    tower = device("tower").share()
    address = _post(studio, "/api/sharing", {"on": True})["address"]
    code = _post(studio, "/api/sharing/code", {})["code"]
    with monkeypatch.context() as m:
        _old_server(m)
        with tower.at():
            entry = workers.pair(address, code)
    with tower.at():
        offer = workers.use_both_ways(entry["id"])
    state = _ok(studio.get("/api/sharing", headers=AUTH))
    (ask,) = state["asks"]
    assert ask["number"] == offer["number"] and ask["id"] == state["pairs"][0]["id"] and "token" not in str(state)
    path = f"/api/sharing/pairs/{ask['id']}/answer"
    for bad in ({}, {"allow": "yes"}, {"allow": True, "more": 1}):
        _post(studio, path, bad, 400)
    assert studio.post(path, json={"allow": True}).status_code == 401  # only this studio's owner
    assert _post(studio, path, {"allow": allow})["asks"] == []
    tower.tick()
    assert len(_ok(studio.get("/api/workers", headers=AUTH))["workers"]) == int(allow)
    assert len(tower.used_by()) == int(allow) and len(tower.uses()) == 1
    assert "no longer open" in _post(studio, path, {"allow": True}, 400)["message"]


def test_bad_bodies_are_refused(studio):
    for bad in ({"address": "192.0.2.4", "code": "123456", "share": "yes"}, {"address": "192.0.2.4", "share": True}):
        _post(studio, "/api/workers", bad, 400)
    _post(studio, "/api/workers/nope/both", {}, 404)
