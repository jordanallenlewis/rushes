"""Computer headings, local aliases and sharing failures, including without the optional LAN extra."""

import io
import socket
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import devices, firewall, lan, settings, worker, workers
from rushes.engines import remote

from .test_serve_api import AUTH, make_client

URL = "https://192.0.2.2:8792"


def test_rename_is_local_and_guarded(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_REMOTE_URL", URL)
    workers._add({"id": "abc", "url": "https://192.0.2.3", "pin": "p", "token": "t", "off": ["cuda"]})  # noqa: SLF001
    c = make_client(tmp_path)
    route = "/api/workers/local/name"
    body = {"name": "Desk"}
    assert c.post(route, json=body).status_code == 401
    assert c.post(route, json=body, headers={**AUTH, "Origin": "null"}).status_code == 403
    for bad in ["x" * 61, "line\nbreak", "x\x00", False, None]:
        assert c.post(route, json={"name": bad}, headers=AUTH).status_code == 400
    assert c.post("/api/workers/gone/name", json=body, headers=AUTH).status_code == 404
    for wid, name in [("local", "🎬" * 60), ("env", 'Studio "A"'), ("abc", "左 · 1")]:
        r = c.post(f"/api/workers/{wid}/name", json={"name": name}, headers=AUTH)
        assert r.json()["data"]["name"] == name
    settings.write({"hardware.remote": "on"})
    assert settings.read() == {"hardware.remote": "on"}
    assert workers.local_name() == "🎬" * 60
    assert workers.find("abc")["off"] == ["cuda"]
    st = remote.RemoteStatus("ok", machine="Example GPU", worker=URL)
    monkeypatch.setattr(remote, "doctor_probe_config", lambda *_a, **_kw: st)
    monkeypatch.setattr(remote, "doctor_probe", lambda: st)
    assert devices._worker_row("on")["name"] == 'Studio "A"'  # noqa: SLF001
    assert [w["name"] for w in workers.rows()] == ['Studio "A"', "左 · 1"]
    for wid in ("local", "env", "abc"):
        assert c.post(f"/api/workers/{wid}/name", json={"name": ""}, headers=AUTH).is_success
    assert not settings.computer_names()
    assert [w["name"] for w in workers.rows()] == ["Example GPU"] * 2
    st.machine = ""
    assert workers.rows()[0]["name"] == URL


@pytest.mark.parametrize("wid", ["", "abc"])
def test_offline_and_old_workers_keep_their_components(tmp_path, monkeypatch, wid):
    monkeypatch.setattr(remote, "known_health_dir", lambda: tmp_path)
    cfg = remote.RemoteConfig(URL, worker_id=wid, off=("cuda",))
    client = remote.Client(cfg)
    client._remember(
        {  # noqa: SLF001
            "rushes_worker": remote.PROTOCOL,
            "machine": "Example GPU",
            "computer": "Studio",
            "engines": {"model": {"backends": ["cuda"]}},
            "device_memory_gb": {"cuda": 12},
            "components": [
                {"name": "Example GPU", "kind": "GPU", "backend": "cuda"},
                {"name": "Example CPU", "kind": "CPU"},
                {"name": "Graphics", "kind": "Built-in graphics"},
            ],
        }
    )
    for state in ("unreachable", "protocol"):
        st = remote.RemoteStatus(state, client=remote.Client(cfg))
        monkeypatch.setattr(remote, "doctor_probe_config", lambda *_a, answer=st, **_kw: answer)
        row = workers.row(cfg)
        assert row["state"] == ("missing" if state == "unreachable" else "update")
        assert row["name"] == "Studio"
        assert row["devices"] == [{"backend": "cuda", "on": False, "memory_gb": 12, "kind": "GPU", "name": "Example GPU"}]
        assert [d["name"] for d in row["components"]] == ["Example CPU", "Graphics"]


def test_a_pair_from_before_names_shows_the_computer_not_its_graphics_card(tmp_path, monkeypatch):
    monkeypatch.setattr(remote, "known_health_dir", lambda: tmp_path)
    workers._add({"id": "abc", "url": URL, "pin": "p", "token": "t", "name": "Example GPU"})  # noqa: SLF001
    cfg = remote.RemoteConfig(URL, worker_id="abc")
    client = remote.Client(cfg)
    client._remember({"rushes_worker": remote.PROTOCOL, "machine": "Example GPU", "computer": "Studio", "engines": {}})  # noqa: SLF001
    st = remote.RemoteStatus("ok", machine="Example GPU", client=client)
    monkeypatch.setattr(remote, "doctor_probe_config", lambda *_a, **_kw: st)
    assert workers.row(cfg)["name"] == "Studio"
    workers.set_name("abc", "Edit desk")
    assert workers.row(cfg)["name"] == "Edit desk"


@pytest.mark.parametrize(
    ("node", "shown"), [("desk.local", "desk"), ("desk.lan", "desk"), ("DESK-1", "DESK-1"), ("a.example.org", "a.example.org")]
)
def test_the_own_name_has_no_network_suffix(monkeypatch, node, shown):
    monkeypatch.setattr(workers.platform, "node", lambda: node)
    assert workers.local_name() == shown


def test_pair_sends_local_name(monkeypatch):
    workers.set_name("local", "Edit desk")
    monkeypatch.setattr(workers, "_reach", lambda *_a, **_kw: (URL, "p"))
    monkeypatch.setattr(lan, "ClientExchange", lambda *_: SimpleNamespace(msg=b"", finish=lambda *_: ""))
    post = Mock(side_effect=[{}, {"token": "x" * 16}])
    monkeypatch.setattr(workers, "_post", post)
    workers.pair(URL, "123456")
    assert post.call_args_list[0].args[2]["name"] == "Edit desk"


def test_add_worker_refuses_this_computer(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "lan_address", lambda: "192.0.2.2")
    c = make_client(tmp_path)
    r = c.post("/api/workers", json={"address": URL, "code": "123456"}, headers=AUTH)
    assert r.status_code == 400 and "this computer" in r.json()["error"]["message"]


def test_missing_pairing_package(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "spake2", None)
    c = make_client(tmp_path)
    state = c.post("/api/sharing", headers=AUTH, json={"on": True}).json()["data"]
    assert not state["on"] and not state["code"] and not state["address"]
    assert "spake2" in state["error"] and "pip install" in state["error"]
    r = c.post("/api/sharing/code", headers=AUTH, json={})
    assert r.status_code == 503 and "spake2" in r.json()["error"]["message"]
    pairing = lan.Pairing(tmp_path / "pairs.json", "")
    with pytest.raises(RuntimeError, match="spake2"):
        pairing.open()
    assert pairing.current() is None


def test_pair_runtime_error_is_json(monkeypatch):
    server = SimpleNamespace()
    monkeypatch.setattr(worker, "_SharedServer", lambda addr, handler: server.__dict__.update(handler=handler) or server)
    pairing = Mock()
    pairing.begin.side_effect = RuntimeError("Install spake2")
    worker.make_server(SimpleNamespace(pairing=pairing), "192.0.2.1", 8792)
    connection = Mock()  # the body is read with a time limit on the socket
    connection.gettimeout.return_value = None
    request = SimpleNamespace(headers={"Content-Length": "2"}, rfile=io.BytesIO(b"{}"), connection=connection, _json=Mock())
    server.handler._pair(request, "/v1/pair")  # noqa: SLF001
    request._json.assert_called_once_with(503, {"ok": False, "error": {"kind": "unavailable", "message": "Install spake2"}})  # noqa: SLF001


def test_windows_exclusive_before_bind(monkeypatch):
    monkeypatch.setattr(socket, "SO_EXCLUSIVEADDRUSE", 123, raising=False)
    server = object.__new__(worker._SharedServer)  # noqa: SLF001
    server.socket = Mock()

    def bind(s):
        s.socket.setsockopt.assert_called_once_with(socket.SOL_SOCKET, 123, 1)
        raise OSError("Port in use")

    monkeypatch.setattr(worker.ThreadingHTTPServer, "server_bind", bind)
    with pytest.raises(OSError, match="Port in use"):
        worker._SharedServer.server_bind(server)  # noqa: SLF001


def test_worker_health_reports_computer_and_devices(tmp_path, monkeypatch):
    from rushes import hardware

    caps = {"cpu_name": "Processor 8", "gpus": {"nvidia": {"devices": ["Card"]}, "intel": {"devices": ["Intel GPU"]}}}
    monkeypatch.setattr(hardware, "detect", lambda **kw: caps)
    monkeypatch.setattr(worker.Worker, "_device_memory", lambda *_: {"cuda": 8.0})
    monkeypatch.setattr(worker.Worker, "machine", lambda _: "Card")
    workers.set_name("local", "Spare")
    w = worker.Worker(root=tmp_path / "work", token="t" * 16, engines=[])
    try:
        health = w.health()
        assert health["computer"] == "Spare" and health["machine"] == "Card"
        assert [part["kind"] for part in health["components"]] == ["GPU", "CPU", "Built-in graphics"]
        assert health["components"][0]["backend"] == "cuda"
    finally:
        w.close()


def test_taken_port_leaves_no_address(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "require_pairing", Mock())
    monkeypatch.setattr(lan, "ensure_cert", lambda _: (None, "", None))
    monkeypatch.setattr(lan, "server_context", Mock())
    monkeypatch.setattr(worker, "_share_host", lambda _: "192.0.2.1")
    monkeypatch.setattr(firewall, "check", lambda *_: firewall.Answer("open", ""))
    monkeypatch.setattr(worker, "make_server", Mock(side_effect=OSError("Port in use")))
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    c = make_client(tmp_path, share_port=8792)
    state = c.post("/api/sharing", headers=AUTH, json={"on": True}).json()["data"]
    assert not state["on"] and not state["address"] and not state["code"]
    assert "port 8792" in state["error"]
