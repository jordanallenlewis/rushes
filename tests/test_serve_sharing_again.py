"""Others may use this device stays as the owner left it: kept beside the pairs, switched on again when Rushes starts, on the
same private network, for paired computers only and without a pairing code."""

from __future__ import annotations

import json
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import lan, worker  # noqa: E402
from rushes.serve import share_again  # noqa: E402

from .test_serve_api import AUTH, make_client  # noqa: E402


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Start a studio; each call is a new start of Rushes on the same computer."""
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setattr(share_again, "PAUSES", (0.0, 0.05))
    monkeypatch.setattr(worker.Worker, "_probe_engines", lambda self: None)  # its thread would outlive the test
    (tmp_path / "root").mkdir()
    open_, listening = [], []
    share = worker.Sharing.start
    monkeypatch.setattr(worker.Sharing, "start", lambda **kw: listening.append(s := share(**kw)) or s)

    def end() -> None:
        """Rushes ends without a word about sharing, as a process does."""
        for c in open_:
            c.__exit__(None, None, None)
        for s in listening:
            if s.hold is not None:
                s.stop()
        open_.clear()

    def go(**kw):  # noqa: ANN003, ANN202
        end()
        c = make_client(tmp_path / "root", **{"share_host": "127.0.0.1", "share_port": 0, "share_again": True, **kw})
        c.__enter__()  # runs the lifespan, as the server does
        open_.append(c)
        return c

    yield go
    end()


def _say(c, body=None):  # noqa: ANN001, ANN202
    r = c.get("/api/sharing", headers=AUTH) if body is None else c.post("/api/sharing", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _until(c, good) -> dict:  # noqa: ANN001
    end = time.monotonic() + 20
    while time.monotonic() < end:
        if good(state := _say(c)):
            return state
        time.sleep(0.02)
    raise AssertionError(state)


def _pair() -> None:
    lan.Pairing(worker.share_folder() / "pairs.json", "")._save([{"id": "p1", "name": "Editor", "token_sha256": "0" * 64}])


def _kept() -> dict:
    return json.loads((worker.share_folder() / "sharing.json").read_text())


def test_sharing_comes_back_after_a_restart_without_a_code(start):
    first = start()
    assert _say(first)["on"] is False and not (worker.share_folder() / "sharing.json").exists()
    on = _say(first, {"on": True})
    assert on["on"] and not on["restored"] and _kept()["on"] is True
    _pair()
    again = _until(start(), lambda s: s["on"])
    assert again["restored"] and not again["waiting"] and again["error"] is None
    assert again["code"] is None and [p["id"] for p in again["pairs"]] == ["p1"]


def test_footage_of_a_paired_device_keeps_the_app_from_restarting(start, monkeypatch):
    c = start()
    going = lambda: c.get("/api/going", headers=AUTH).json()["data"]  # noqa: E731
    monkeypatch.setattr(worker.Worker, "receiving", lambda self: True)
    assert not going()["busy"]
    _say(c, {"on": True})
    assert going()["work"] == [{"kind": "device", "count": 1}]
    monkeypatch.setattr(worker.Worker, "receiving", lambda self: False)
    assert not going()["busy"]


def test_off_stays_off(start):
    c = start()
    _say(c, {"on": True})
    _pair()
    _say(c, {"on": False})
    c = start()
    time.sleep(0.3)
    state = _say(c)
    assert not state["on"] and not state["waiting"] and not state["restored"]


def test_nothing_listens_while_no_computer_is_paired(start):
    share_again.remember(worker.share_folder(), "127.0.0.1")
    c = start()
    time.sleep(0.3)
    state = _say(c)
    assert not state["on"] and not state["waiting"]


def test_another_network_is_not_shared_on_until_the_owner_says_so(start):
    share_again.remember(worker.share_folder(), "192.0.2.20")
    _pair()
    c = start()
    state = _until(c, lambda s: s["waiting"])
    assert not state["on"] and "another network" in state["error"]
    assert _say(c, {"on": False})["error"] is None  # off, then on: shared here too
    assert _say(c, {"on": True})["on"]
    assert _kept()["networks"] == ["192.0.2.0/24", "127.0.0.0/24"]


def test_a_missing_address_or_port_is_said_and_tried_again(start, monkeypatch):
    share_again.remember(worker.share_folder(), "127.0.0.1")
    _pair()
    here = []
    monkeypatch.setattr(lan, "lan_address", lambda: "127.0.0.1" if here else None)
    c = start(share_host=None)
    state = _until(c, lambda s: s["waiting"])
    assert "no address on a private network" in state["error"]
    here.append(True)
    state = _until(c, lambda s: s["on"])
    assert state["restored"] and state["error"] is None and not state["waiting"]


def test_off_ends_the_waiting(start, monkeypatch):
    share_again.remember(worker.share_folder(), "127.0.0.1")
    _pair()
    monkeypatch.setattr(lan, "lan_address", lambda: None)
    c = start(share_host=None)
    _until(c, lambda s: s["waiting"])
    state = _say(c, {"on": False})
    assert not state["waiting"] and state["error"] is None and _kept()["on"] is False
    monkeypatch.setattr(lan, "lan_address", lambda: "127.0.0.1")
    time.sleep(0.3)
    assert not _say(c)["on"]


def test_a_start_that_fails_is_not_remembered(start, monkeypatch):
    monkeypatch.setattr(lan, "lan_address", lambda: None)
    c = start(share_host=None)
    assert _say(c, {"on": True})["error"]
    assert not (worker.share_folder() / "sharing.json").exists()


def test_a_public_address_is_never_kept_or_used(tmp_path):
    (tmp_path / "sharing.json").write_text('{"on": true, "networks": ["8.8.8.0/24", 7, "nonsense"]}')
    kept = share_again.read(tmp_path)
    assert kept.on and not kept.knows("8.8.8.8") and not kept.knows("198.51.100.4")
    (tmp_path / "sharing.json").write_text("not json")
    assert not share_again.read(tmp_path).on


def test_only_a_started_server_shares_again(start):
    """An app object made for something else (a test, an embedded studio) opens no port by itself."""
    share_again.remember(worker.share_folder(), "127.0.0.1")
    _pair()
    c = start(share_again=False)
    time.sleep(0.2)
    assert not _say(c)["on"]


def test_a_restart_never_asks_the_system_and_waits_for_the_firewall(start, monkeypatch):
    from rushes import firewall

    first = start()
    _say(first, {"on": True})
    _pair()
    state = [firewall.Answer("ask", "Windows asks.")]
    monkeypatch.setattr(firewall, "check", lambda host, port: state[0])
    monkeypatch.setattr(firewall, "allow", lambda host, port: pytest.fail("nobody pressed Continue"))
    again = start()
    got = _until(again, lambda s: s["waiting"])
    assert not got["on"] and got["error"] is None and got["firewall"]["state"] == "ask"
    state[0] = firewall.Answer("open", "Others get in.")
    assert _until(again, lambda s: s["on"])["restored"]
