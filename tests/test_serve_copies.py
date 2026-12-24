"""The studio's side of the copies (`rushes.copies`): their size beside the switch, Clear copies for the person at this
device only, and old copies that go while sharing is off."""

from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import copies  # noqa: E402

from .test_copies import OLD, QUIET, _put  # noqa: E402
from .test_serve_api import AUTH, make_client  # noqa: E402

CLEAR = "/api/sharing/copies/clear"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    (tmp_path / "root").mkdir()
    return tmp_path / "root"


@pytest.fixture
def store(root):
    s = copies.Store(copies.share_root())
    s.blobs.mkdir(parents=True)
    s.jobs.mkdir()
    return s


def test_shows_and_clears_with_sharing_off_and_on(root, store):
    c = make_client(root, share_host="127.0.0.1", share_port=0)
    _put(store, 1, 2000, ago=QUIET), _put(store, 2, 300)
    state = c.get("/api/sharing", headers=AUTH).json()["data"]
    assert state["on"] is False and state["copies"]["bytes"] == 2300 and state["copies"]["files"] == 2
    got = c.post(CLEAR, json={}, headers=AUTH)
    assert got.status_code == 200, got.text
    data = got.json()["data"]
    assert data["cleared"]["freed"] == 2000 and data["cleared"]["kept"] == 300 and "in use" in data["cleared"]["said"]
    assert data["copies"]["bytes"] == 300
    try:
        assert c.post("/api/sharing", json={"on": True}, headers=AUTH).json()["data"]["on"]
        _put(store, 3, 5000, ago=QUIET)
        assert c.post(CLEAR, json={}, headers=AUTH).json()["data"]["cleared"]["freed"] == 5000
    finally:
        c.post("/api/sharing", json={"on": False}, headers=AUTH)


def test_only_the_person_at_this_device_clears(root, store):
    p = _put(store, 1, ago=QUIET)
    c = make_client(root, client=("192.0.2.10", 50000))
    assert c.post(CLEAR, json={}, headers=AUTH).status_code == 403
    assert make_client(root).post(CLEAR, json={}).status_code == 401
    assert make_client(root).post(CLEAR, json={"all": True}, headers=AUTH).status_code == 400
    assert p.exists()


def test_old_copies_go_while_the_studio_is_open_and_sharing_is_off(root, store, monkeypatch):
    monkeypatch.setattr(copies, "TIDY_EVERY_S", 0.05)
    first = _put(store, 1, ago=OLD)
    with make_client(root):
        for p in (first, None):
            p = p or _put(store, 2, ago=OLD)
            end = time.monotonic() + 10
            while p.exists() and time.monotonic() < end:
                time.sleep(0.02)
            assert not p.exists()


def test_a_studio_that_never_shared_makes_no_folder(root, monkeypatch):
    monkeypatch.setattr(copies, "TIDY_EVERY_S", 0.05)
    with make_client(root) as c:
        time.sleep(0.2)
        assert c.get("/api/sharing", headers=AUTH).json()["data"]["copies"]["files"] == 0
    assert not os.path.exists(copies.share_root())


def test_a_clock_that_jumps_while_the_studio_is_idle_removes_nothing(root, store, monkeypatch):
    """`rushes worker share` in a terminal may have promised the copy; the studio looks after the same folder."""
    monkeypatch.setattr(copies, "TIDY_EVERY_S", 0.05)
    p = _put(store, 1)
    with make_client(root):
        time.sleep(0.3)
        monkeypatch.setattr(copies, "wall", lambda: time.time() + 400 * 86400)
        time.sleep(0.5)
        assert p.exists()
