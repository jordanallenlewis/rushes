"""Layer-1 contract: python-zeroconf announces and browses as components/registry.yaml states (DESIGN 8.3)."""

from __future__ import annotations

import socket
import sys
from types import SimpleNamespace

import pytest

from rushes import contracts, discovery, hardware, lan

CONTRACT = contracts.invocation("zeroconf")
HOST, PORT = "192.0.2.2", 8792


@pytest.fixture
def seen(monkeypatch):
    """A recorder in place of python-zeroconf: what announce and search give it."""
    seen: dict = {"network": [], "record": None, "browse": None, "resolve": [], "closed": 0}
    name = f"rushes-0123abcd.{discovery.SERVICE}"

    class Network:
        def __init__(self, **kw):
            seen["network"].append(kw)

        def register_service(self, info):
            seen["registered"] = info

        def get_service_info(self, kind, name, **kw):
            seen["resolve"].append((kind, kw))
            return None

        def close(self):
            seen["closed"] += 1

    def info(kind, name, **kw):
        seen["record"] = {"type": kind, "name": name, **kw}
        return object()

    def browser(net, kind, **kw):
        seen["browse"] = kind
        kw["listener"].add_service(net, kind, name)
        return SimpleNamespace(cancel=lambda: None)

    fake = SimpleNamespace(Zeroconf=Network, ServiceInfo=info, ServiceBrowser=browser)
    monkeypatch.setitem(sys.modules, "zeroconf", fake)
    monkeypatch.setattr(lan, "lan_address", lambda: HOST)
    monkeypatch.setattr(hardware, "detect", lambda **kw: {"gpus": {}})
    monkeypatch.setattr(discovery, "SEARCH_S", 0)
    return seen


def _network_mismatches(got: dict) -> list[str]:
    want = {k: [HOST] if v == ["$host"] else v for k, v in CONTRACT["network"].items()}
    return contracts.kwarg_mismatches(got, want)


def test_the_announcement_honours_the_contract(seen):
    assert discovery.announce(HOST, PORT) is not None and seen["registered"] is not None
    assert _network_mismatches(seen["network"][0]) == []
    record = seen["record"]
    assert record["type"] == CONTRACT["service"] and record["name"].endswith("." + CONTRACT["service"])
    assert record["server"] == record["name"].removesuffix(CONTRACT["service"]) + "local."
    assert record["port"] == PORT and record["addresses"] == [socket.inet_aton(HOST)]
    assert sorted(k.decode() for k in record["properties"]) == sorted(CONTRACT["properties"])


def test_the_search_honours_the_contract(seen):
    discovery.search()
    assert _network_mismatches(seen["network"][0]) == []
    assert seen["browse"] == CONTRACT["service"] and seen["closed"] == 1
    kind, kw = seen["resolve"][0]
    assert kind == CONTRACT["service"] and 0 < kw["timeout"] <= CONTRACT["resolve_timeout_ms"]


@pytest.mark.parametrize("wrong", [{}, {"interfaces": "All"}, {"interfaces": [HOST, "192.0.2.9"]}])
def test_a_dropped_or_wrong_interface_fails_the_contract(wrong):
    """Without ``interfaces`` zeroconf serves every interface, a public one too."""
    assert _network_mismatches(wrong)
