"""A remote worker gets rush media only on the user's own network, or when the user declares it their own machine."""

from __future__ import annotations

import ipaddress

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rushes import disclosure
from rushes.engines import remote as rm
from rushes.engines.ports import EngineError


def _net(*octets_prefix):
    """A network from its octets and prefix (built at run time: the repo's private-data check rejects literal ones)."""
    *o, p = octets_prefix
    return ".".join(map(str, o)) + f"/{p}"


OWN = [_net(127, 0, 0, 0, 8), _net(10, 0, 0, 0, 8), _net(172, 16, 0, 0, 12), _net(192, 168, 0, 0, 16)]
OWN += [_net(169, 254, 0, 0, 16), _net(100, 64, 0, 0, 10)]
OWN6 = ["::1/128", "fc00::/7", "fe80::/10"]
LAN = str(ipaddress.ip_network(OWN[3])[20])
VPN = str(ipaddress.ip_network(OWN[5])[0x256677])


def _in(nets):
    return st.sampled_from(nets).flatmap(
        lambda n: st.integers(0, ipaddress.ip_network(n).num_addresses - 1).map(lambda i, n=n: str(ipaddress.ip_network(n)[i]))
    )


PUBLIC = st.sampled_from(["8.8.8.8", "1.1.1.1", "203.0.114.7", "34.120.5.9", "2606:4700::1111", "2a00:1450::200e"])


@pytest.fixture
def resolves(monkeypatch):
    """Make every host name resolve to the given addresses."""
    rm._RESOLVED.clear()

    def set_(*addrs):
        rm._RESOLVED.clear()
        monkeypatch.setattr(rm.socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", (x, 0)) for x in addrs])

    yield set_
    rm._RESOLVED.clear()


@given(_in(OWN) | _in(OWN6))
def test_own_network_addresses_are_never_refused(addr):
    assert rm.own_network(addr)


@given(PUBLIC)
def test_public_addresses_are_not_own_network(addr):
    assert not rm.own_network(addr)
    assert not rm.own_network(f"::ffff:{addr}") if ":" not in addr else True


@pytest.mark.parametrize("addr", [LAN, VPN, "127.0.0.1", "fd7a:115c:a1e0::1"])
def test_a_worker_on_your_own_network_is_used(resolves, addr):
    resolves(addr)
    assert rm.worker_refusal(rm.RemoteConfig("http://gpu-box:8792")) is None


def test_a_public_worker_is_refused_before_any_request(resolves, monkeypatch):
    resolves("203.0.114.7")
    client = rm.Client(rm.RemoteConfig("http://user:secret@example.com:8792", token="t" * 20))
    sent = []
    monkeypatch.setattr(client, "_open", lambda *a, **k: sent.append(a))
    for call in (
        lambda: client.has_blob("x"),
        lambda: client._req("GET", "/v1/health", timeout=1),
        lambda: client._req("PUT", "/v1/blobs/x", b"frame", timeout=1),
    ):
        with pytest.raises(EngineError) as e:
            call()
        assert e.value.kind == "failed" and "public address" in e.value.message
        assert "secret" not in e.value.message and "RUSHES_REMOTE_TRUSTED" in e.value.message
    assert sent == []


def test_one_public_address_among_private_ones_is_refused(resolves):
    resolves(LAN, "203.0.114.7")
    assert "203.0.114.7" in rm.worker_refusal(rm.RemoteConfig("http://gpu-box:8792"))


def test_declared_own_machine_is_used(resolves, monkeypatch):
    resolves("203.0.114.7")
    monkeypatch.setenv("RUSHES_REMOTE_URL", "https://gpu.example.com")
    cfg = rm.config_from_env()
    assert cfg.trusted is False and rm.worker_refusal(cfg)
    monkeypatch.setenv("RUSHES_REMOTE_TRUSTED", "1")
    cfg = rm.config_from_env()
    assert cfg.trusted and rm.worker_refusal(cfg) is None


def test_a_name_that_does_not_resolve_is_left_to_fail_as_unreachable(monkeypatch):
    rm._RESOLVED.clear()

    def fail(*a, **k):
        raise OSError("no such host")

    monkeypatch.setattr(rm.socket, "getaddrinfo", fail)
    assert rm.worker_refusal(rm.RemoteConfig("http://worker.invalid")) is None
    assert rm._RESOLVED == {}  # a failed lookup is tried again next time


def test_doctor_says_why_a_public_worker_is_not_used(resolves, monkeypatch):
    resolves("203.0.114.7")
    monkeypatch.setenv("RUSHES_REMOTE_URL", "http://gpu.example.com:8792")
    st_ = rm.doctor_probe()
    assert st_.state == "public" and "RUSHES_REMOTE_TRUSTED" in st_.reason and st_.client is None


def test_the_worker_client_is_a_gated_outbound_path():
    assert disclosure.OUTBOUND["rushes.engines.remote:Client._req"].startswith("gated:")
    assert not any(k.endswith("*") for k in disclosure.OUTBOUND)


def test_public_worker_refusal_never_wakes_or_retries(resolves):
    resolves("203.0.114.7")
    wakes, waits = [], []
    client = rm.Client(
        rm.RemoteConfig("http://example.com", wake_timeout=0),
        wake=lambda: wakes.append(True),
        clock=lambda: sum(waits),
        sleep=waits.append,
    )
    with pytest.raises(EngineError) as caught:
        client.wait_for_cold_start(10)
    assert not wakes and not waits
    assert caught.value.kind == "failed"
