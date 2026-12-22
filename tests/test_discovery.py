"""Discovery uses only service records. No real multicast on the test host."""

import asyncio
import sys
from types import SimpleNamespace

import pytest

from rushes import __version__, discovery, hardware, lan
from rushes.cli import call


@pytest.fixture
def network(monkeypatch):
    records = {}
    interfaces = []

    class Network:
        def __init__(self, **kwargs):
            interfaces.append(kwargs["interfaces"])
            self.name = None

        def register_service(self, info):
            records[info.name] = info
            self.name = info.name

        def close(self):
            if self.name:
                records.pop(self.name)

        def get_service_info(self, kind, name, timeout):
            assert kind == "_rushes._tcp.local." and timeout > 0
            return records[name]

    def browse(net, kind, listener):
        assert kind == "_rushes._tcp.local."
        for name in records:
            listener.add_service(net, kind, name)
        return SimpleNamespace(cancel=lambda: None)

    def info(kind, name, **kwargs):
        return SimpleNamespace(name=name, **kwargs)

    monkeypatch.setitem(sys.modules, "zeroconf", SimpleNamespace(Zeroconf=Network, ServiceInfo=info, ServiceBrowser=browse))
    monkeypatch.setattr(lan, "lan_address", lambda: "127.0.0.1")
    monkeypatch.setattr(hardware, "detect", lambda **kw: {"gpus": {"nvidia": {"devices": ["Test GPU, driver, 8192 MiB"]}}})
    monkeypatch.setattr(discovery, "SEARCH_S", 0.05)
    return records, interfaces


def test_search_lists_only_private_announcements_until_closed(network):
    records, interfaces = network
    first = discovery.announce("127.0.0.1", 8781)
    second = discovery.announce("127.0.0.1", 8782)
    assert len(records) == 2
    for info in records.values():
        assert info.server.startswith("rushes-") and info.server.endswith(".local.")
        assert set(info.properties) == {b"gpu", b"memory", b"version"}
    result, status = call(["worker", "search", "--json"])
    rows = result["data"]["workers"]
    assert status == 0 and len({r["name"] for r in rows}) == 2
    assert {r["address"] for r in rows} == {"https://127.0.0.1:8781", "https://127.0.0.1:8782"}
    assert all(r["gpu"] == "Test GPU" and r["memory_gb"] == 8 and r["version"] == __version__ for r in rows)
    assert interfaces == [["127.0.0.1"]] * 3
    first.close()
    assert len(discovery.search()["workers"]) == 1
    info = next(iter(records.values()))
    info.addresses = [bytes([8, 8, 8, 8])]
    assert discovery.search()["workers"] == []
    second.close()
    assert not records


def test_no_dependency(monkeypatch):
    monkeypatch.setitem(sys.modules, "zeroconf", None)
    assert discovery.announce("127.0.0.1", 8792) is None
    assert "address" in discovery.search()["note"]


def test_studio_search_requires_a_request_and_authentication(tmp_path, monkeypatch):
    import anyio
    import httpx

    from .test_serve_api import AUTH, make_client

    async def inline(fn, *args):
        return fn(*args)

    monkeypatch.setattr(anyio.to_thread, "run_sync", inline)

    calls = []
    monkeypatch.setattr(discovery, "search", lambda: calls.append(True) or {"workers": [], "note": "empty"})

    async def exercise():
        app = make_client(tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url=str(app.base_url)) as client:
            assert (await client.post("/api/workers/search", json={})).status_code == 401
            assert not calls
            response = await client.post("/api/workers/search", headers=AUTH, json={})
            assert response.json()["data"]["note"] == "empty"
            assert calls == [True]

    asyncio.run(asyncio.wait_for(exercise(), timeout=5))


def test_sharing_lifetime_and_pairing(network, tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    pytest.importorskip("spake2")
    from rushes import workers
    from rushes.worker import Sharing

    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    started = []
    try:
        for i in range(2):
            folder = tmp_path / str(i)
            started.append(Sharing.start(host="127.0.0.1", port=0, root=folder / "work", folder=folder, engines=[]))
        rows = discovery.search()["workers"]
        assert {r["address"] for r in rows} == {s.url for s in started}
        for s in started:
            code = s.show_code()
            with pytest.raises(workers.PairError):
                workers.pair(s.url, f"{(int(code) + 1) % 1000000:06d}")
            workers.pair(s.url, code)
        for entry in workers.entries():
            assert workers.remove(entry["id"])
    finally:
        for s in started:
            s.stop()
    assert not network[0]
