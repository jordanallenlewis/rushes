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


@pytest.fixture
def wall(monkeypatch):
    """A made-up firewall in front of this studio: ``wall.now`` is what it says, ``wall.after`` once the person answered."""
    from types import SimpleNamespace

    from rushes import firewall

    w = SimpleNamespace(now=firewall.Answer("ask", "Windows asks."), after=None, asked=0)

    def allow(host, port, shown):  # noqa: ANN001, ANN202
        assert shown == w.now
        w.asked += 1
        w.now = w.after or w.now
        return w.now

    monkeypatch.setattr(firewall, "check", lambda host, port: w.now)
    monkeypatch.setattr(firewall, "allow", allow)
    w.open = firewall.Answer("open", "Others get in.")
    w.public = firewall.Answer("blocked", "A public network.", ("Make it private.",))
    return w


def test_the_firewall_is_asked_before_anything_is_paired(studio, device, wall, monkeypatch):  # noqa: F811
    tower = device("tower").share()
    code = tower.sharing.show_code()
    body = {"address": tower.sharing.url, "code": code, "share": True}
    with monkeypatch.context() as m:
        m.setattr(workers, "pair", lambda *a, **kw: pytest.fail("the code was sent before the firewall was asked"))
        for now in (wall.now, wall.public):
            wall.now = now
            got = _post(studio, "/api/workers", body)
            assert got["worker"] is None and got["pair"] is None and not got["sharing"]["on"]
            assert got["sharing"]["firewall"]["state"] == now.state and wall.asked == 0
        wall.now = wall.after = now = wall.public  # No: the same state, said again
        assert _post(studio, "/api/workers", {**body, "allow": True})["worker"] is None and wall.asked == 1
    state = _ok(studio.get("/api/sharing", headers=AUTH))
    assert state["firewall"]["state"] is None and not state["pairs"] and not share_again.read(share_folder()).on
    assert tower.used_by() == tower.uses() == []
    wall.after = wall.open  # Yes, with the code that is still open: no try was used up
    got = _post(studio, "/api/workers", {**body, "allow": True})
    assert got["pair"] == {"both": True, "reached": True} and got["sharing"]["on"]


def test_going_on_without_the_firewall_is_one_way(studio, device, wall):  # noqa: F811
    tower = device("tower").share()
    got = _add(studio, tower)
    assert got["pair"]["reached"] is None and not got["sharing"]["on"] and wall.asked == 0
    with tower.at():
        assert (workers.rows()[0]["state"], workers.rows()[0]["why"]) == ("off", mesh.NOT_SHARED)


def test_the_other_direction_waits_for_the_firewall_too(studio, device, wall, monkeypatch):  # noqa: F811
    tower = device("tower").share()
    with monkeypatch.context() as m:
        _old_server(m)
        wid = _add(studio, tower)["worker"]["id"]
    got = _post(studio, f"/api/workers/{wid}/both", {})
    assert got["number"] is None and got["sharing"]["firewall"]["state"] == "ask" and not tower.sharing.pairing.asks()
    wall.after = wall.open
    assert _post(studio, "/api/sharing", {"on": True, "allow": True})["on"]
    assert _post(studio, f"/api/workers/{wid}/both", {})["number"]


def test_a_device_that_was_kept_out_is_said_until_it_gets_through(studio, device, monkeypatch):  # noqa: F811
    tower = device("tower").share()
    seen = []
    tower.sharing.pairing.on_pair = seen.append
    real = lan.peer_fingerprint
    blocked = [True]

    def peer(url, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if blocked[0] and "127.0.0.41" in url and a == (lan.REACH_S,):
            raise TimeoutError("no answer")
        return real(url, *a, **kw)

    monkeypatch.setattr(lan, "peer_fingerprint", peer)
    got = _add(studio, tower, share=True)
    assert got["pair"] == {"both": True, "reached": False} and got["worker"]["reached"] is False
    assert seen[0]["both"] is True and seen[0]["reached"] is False
    blocked[0] = False
    tower.tick()  # its next hello gets here
    assert _ok(studio.get("/api/workers", headers=AUTH))["workers"][0]["reached"] is True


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
    for bad in (
        {"address": "192.0.2.4", "code": "123456", "share": "yes"},
        {"address": "192.0.2.4", "share": True},
        {"address": "192.0.2.4", "code": "123456", "allow": True},
    ):
        _post(studio, "/api/workers", bad, 400)
    _post(studio, "/api/workers/nope/both", {}, 404)
