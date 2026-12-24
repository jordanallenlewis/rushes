"""rushes serve: workers on the local network (#776, #723): share this computer, show a code there, pair with it,
test, switch a device, remove (from either side); sharing off closes the listener."""

from __future__ import annotations

import socket

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import workers  # noqa: E402

from .test_serve_api import AUTH, make_client  # noqa: E402


@pytest.fixture
def studio(tmp_path, monkeypatch):
    from rushes import lan

    # The test uses two sides of a pair on loopback.
    monkeypatch.setattr(lan, "is_this_computer", lambda addr: False)
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    (tmp_path / "root").mkdir()
    c = make_client(tmp_path / "root", share_host="127.0.0.1", share_port=0)
    yield c
    c.post("/api/sharing", json={"on": False}, headers=AUTH)


def _ok(r):  # noqa: ANN001, ANN202
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_capabilities_say_workers_and_sharing_are_real(studio):
    caps = studio.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert caps["workers"] is True and caps["sharing"] is True


def test_share_pair_test_switch_remove_and_stop_sharing(studio):
    assert _ok(studio.get("/api/workers", headers=AUTH)) == {
        "local": workers.local_name(),
        "workers": [],
        "sharing": _ok(studio.get("/api/sharing", headers=AUTH)),
    }
    on = _ok(studio.post("/api/sharing", json={"on": True}, headers=AUTH))
    assert on["jobs"] == 0
    assert on["on"] and on["address"].startswith("https://127.0.0.1:") and "pair" in on["about"]
    address = on["address"]

    # pairing: the code opens on the shared computer (here the same studio) and is typed here
    assert _ok(studio.get("/api/sharing", headers=AUTH))["code"] is None
    shown = _ok(studio.post("/api/sharing/code", json={}, headers=AUTH))
    code = shown["code"]
    assert code and len(code.replace(" ", "")) == 6 and shown["code_s"] > 0
    wrong = f"{(int(code.replace(' ', '')) + 1) % 10**6:06d}"
    r = studio.post("/api/workers", json={"address": address, "code": wrong}, headers=AUTH)
    assert r.status_code == 400 and "wrong code" in r.json()["error"]["message"]
    got = _ok(studio.post("/api/workers", json={"address": address, "code": code}, headers=AUTH))
    w = got["worker"]
    assert w["source"] == "paired" and w["state"] == "ok" and w["address"] == address
    assert "token" not in str(got)
    state = _ok(studio.get("/api/sharing", headers=AUTH))
    assert state["code"] is None  # used: closed
    (pair,) = state["pairs"]  # the sharing computer lists the pair and announces it
    assert state["paired"]["id"] == pair["id"] and pair["added"] and "token" not in str(state)

    tested = _ok(studio.post(f"/api/workers/{w['id']}/test", json={}, headers=AUTH))
    assert tested["ok"] is True and "No footage was sent" in tested["message"]

    rows = _ok(studio.post(f"/api/workers/{w['id']}/device", json={"backend": "cuda", "on": False}, headers=AUTH))["workers"]
    assert rows[0]["id"] == w["id"]

    assert workers.find(w["id"])["off"] == ["cuda"]

    assert _ok(studio.post(f"/api/workers/{w['id']}/remove", json={}, headers=AUTH))["workers"] == []
    assert studio.post(f"/api/workers/{w['id']}/test", json={}, headers=AUTH).status_code == 404
    assert _ok(studio.get("/api/sharing", headers=AUTH))["pairs"] == []  # the client asked it to forget the pair

    # the sharing computer removes a pair itself
    code = _ok(studio.post("/api/sharing/code", json={}, headers=AUTH))["code"]
    w = _ok(studio.post("/api/workers", json={"address": address, "code": code}, headers=AUTH))["worker"]
    (pair,) = _ok(studio.get("/api/sharing", headers=AUTH))["pairs"]
    assert _ok(studio.post(f"/api/sharing/pairs/{pair['id']}/remove", json={}, headers=AUTH))["pairs"] == []
    assert studio.post(f"/api/sharing/pairs/{pair['id']}/remove", json={}, headers=AUTH).status_code == 404
    tested = _ok(studio.post(f"/api/workers/{w['id']}/test", json={}, headers=AUTH))
    assert tested["ok"] is False  # its token is refused now

    # sharing off: the listener closes
    host, port = address.removeprefix("https://").rsplit(":", 1)
    socket.create_connection((host, int(port)), timeout=2).close()
    assert _ok(studio.post("/api/sharing", json={"on": False}, headers=AUTH))["on"] is False
    with pytest.raises(OSError):
        socket.create_connection((host, int(port)), timeout=2).close()


def test_the_presence_question_never_reaches_the_worker_of_the_environment(studio, monkeypatch):
    """Asked at every start of a page and each minute, so only over the pinned connection of a pair."""
    from types import SimpleNamespace

    asked = []
    monkeypatch.setattr(workers, "_configs", lambda: [SimpleNamespace(worker_id=""), SimpleNamespace(worker_id="abc")])
    monkeypatch.setattr(workers, "quiet", lambda cfg: False)
    monkeypatch.setattr(workers, "row", lambda cfg, ask: asked.append(cfg.worker_id) or {"id": cfg.worker_id or "env"})
    assert [w["id"] for w in _ok(studio.get("/api/workers?only=paired", headers=AUTH))["workers"]] == ["abc"]
    assert asked == ["abc"]
    _ok(studio.get("/api/workers", headers=AUTH))
    assert asked[1:] == ["", "abc"]


def test_bad_bodies_are_refused(studio):
    assert studio.post("/api/workers", json={"address": "x"}, headers=AUTH).status_code == 400
    r = studio.post("/api/workers", json={"address": "8.8.8.8", "code": "123456"}, headers=AUTH)
    assert r.status_code == 400 and "own network" in r.json()["error"]["message"]
    r = studio.post("/api/workers", json={"address": "host:99999", "code": "123456"}, headers=AUTH)
    assert r.status_code == 400 and "address" in r.json()["error"]["message"]
    assert studio.post("/api/workers/pair", json={"address": "127.0.0.20"}, headers=AUTH).status_code in (404, 405)
    assert studio.post("/api/sharing/code", json={}, headers=AUTH).status_code == 400  # sharing is off
    assert studio.post("/api/sharing", json={"on": "yes"}, headers=AUTH).status_code == 400
    assert studio.post("/api/workers/nope/remove", json={}, headers=AUTH).status_code == 404


def test_doctor_lists_a_paired_worker(studio, monkeypatch):
    from rushes.cli import _remote_lines
    from rushes.engines.remote import RemoteStatus

    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    assert "none configured" in _remote_lines(RemoteStatus("none"))[0]
    address = _ok(studio.post("/api/sharing", json={"on": True}, headers=AUTH))["address"]
    code = _ok(studio.post("/api/sharing/code", json={}, headers=AUTH))["code"]
    _ok(studio.post("/api/workers", json={"address": address, "code": code}, headers=AUTH))
    (line,) = _remote_lines(RemoteStatus("none"))
    assert line.startswith("paired worker: ") and "ok (" in line
    _ok(studio.post("/api/sharing", json={"on": False}, headers=AUTH))
    (line,) = _remote_lines(RemoteStatus("none"))
    assert "missing (" in line
