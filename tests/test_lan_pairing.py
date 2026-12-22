"""Sharing a computer and pairing with it (rushes.lan, rushes.workers, rushes.worker share)."""

from __future__ import annotations

import socket
import urllib.error
import urllib.request

import pytest

pytest.importorskip("cryptography")

from rushes import lan, workers  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.worker import Sharing  # noqa: E402


@pytest.fixture
def share(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    started: list[Sharing] = []

    def start(folder=None) -> Sharing:
        s = Sharing.start(
            host="127.0.0.1", port=0, root=tmp_path / f"root{len(started)}", folder=folder or tmp_path / "w", engines=[]
        )
        s.pairing.opened_at = -1e9
        started.append(s)
        return s

    yield start
    for s in started:
        s.stop()


def _code(s: Sharing) -> str:
    workers.start(s.url)
    got = s.pairing.current()
    assert got is not None
    return got[0]


def _health(entry: dict) -> dict:
    cfg = rm.RemoteConfig(url=entry["url"], token=entry["token"], pin=entry["pin"])
    return rm.Client(cfg).health()


def test_pairing_gives_a_token_that_works_over_the_pinned_connection(share):
    s = share()
    entry = workers.pair(s.url, _code(s), name="studio")
    assert entry["pin"] == lan.fingerprint(lan.ssl.PEM_cert_to_DER_cert((s.pairing.store.parent / "cert.pem").read_text()))
    assert _health(entry)["rushes_worker"] == rm.PROTOCOL
    assert workers.entries()[0]["url"] == s.url
    assert (workers.path().stat().st_mode & 0o777) == 0o600  # it holds the token
    stored = s.pairing.store.read_text()
    assert entry["token"] not in stored  # the worker keeps only the token's sha256


def test_pairing_refuses_wrong_expired_and_reused_codes(share):
    s = share()
    code = _code(s)
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    with pytest.raises(workers.PairError, match="wrong code"):
        workers.pair(s.url, wrong)
    workers.pair(s.url, code)  # a wrong try leaves the right code usable
    with pytest.raises(workers.PairError, match="already used"):
        workers.pair(s.url, code)

    s.pairing.opened_at = -1e9
    code = _code(s)
    s.pairing.code.until = s.pairing.clock() - 1  # two minutes later
    with pytest.raises(workers.PairError, match="expired"):
        workers.pair(s.url, code)

    s.pairing.opened_at = -1e9
    code = _code(s)
    for _ in range(lan.MAX_TRIES):
        with pytest.raises(workers.PairError, match="wrong code"):
            workers.pair(s.url, f"{(int(code) + 1) % 10**6:06d}")
    with pytest.raises(workers.PairError, match="no pairing code is open"):
        workers.pair(s.url, code)  # too many tries closed it


def test_a_proof_over_another_certificate_does_not_pair(share):
    """A code typed into a connection that ends elsewhere (another certificate) is refused by the worker."""
    s = share()
    code = _code(s)
    with pytest.raises(lan.PairingRefused, match="wrong code"):
        s.pairing.pair(lan.proof(code, "0" * 64), "elsewhere")


def test_a_removed_pair_is_refused(share):
    s = share()
    entry = workers.pair(s.url, _code(s))
    assert workers.remove(entry["id"]) is True
    assert workers.entries() == []
    with pytest.raises(rm.EngineError, match="token"):
        _health(entry)  # the worker forgot it too

    s.pairing.opened_at = -1e9
    entry = workers.pair(s.url, _code(s))
    (pair,) = s.pairing.pairs()
    s.pairing.remove(pair["id"])  # removed on the worker's side
    with pytest.raises(rm.EngineError, match="token"):
        _health(entry)


def test_a_changed_certificate_is_refused(share, tmp_path):
    s = share()
    entry = workers.pair(s.url, _code(s))
    port = s.server.server_address[1]
    s.stop()
    # set up again (a new certificate), or another machine, on the same address
    srv = Sharing.start(host="127.0.0.1", port=port, root=tmp_path / "r", folder=tmp_path / "set-up-again", engines=[])
    try:
        with pytest.raises(rm.EngineError, match="another certificate"):
            _health(entry)
        with pytest.raises(workers.PairError, match="certificate changed"):
            workers._post(entry["url"], "/v1/pair", {}, entry["pin"], entry["token"], method="DELETE")  # noqa: SLF001
    finally:
        srv.stop()


def test_pairing_refuses_a_public_address():
    with pytest.raises(workers.PairError, match="own network"):
        workers.pair("8.8.8.8", "123456")


def test_a_shared_computer_never_speaks_plain_http(share):
    s = share()
    with pytest.raises((urllib.error.URLError, ConnectionError, OSError)):
        urllib.request.urlopen(s.url.replace("https://", "http://") + "/v1/ping", timeout=5)  # noqa: S310


def test_stopping_sharing_closes_the_listener(share):
    s = share()
    host, port = s.server.server_address[:2]
    socket.create_connection((host, port), timeout=2).close()
    s.stop()
    with pytest.raises(OSError):
        socket.create_connection((host, port), timeout=2).close()
