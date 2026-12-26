"""Sharing a computer and pairing with it (rushes.lan, rushes.workers, rushes.worker share). The attacks are acted out
over loopback: a relay in the middle with its own certificate, a fake server, a stranger on the network."""

from __future__ import annotations

import json
import multiprocessing
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("spake2")

from rushes import lan, worker, workers  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.worker import Sharing, share_pairs  # noqa: E402


@pytest.fixture
def share(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    started: list[Sharing] = []

    def start(folder=None, **kw) -> Sharing:  # noqa: ANN003
        s = Sharing.start(
            host="127.0.0.1",
            port=0,
            root=tmp_path / f"root{len(started)}",
            folder=folder or tmp_path / "w",
            engines=[],
            **kw,
        )
        started.append(s)
        return s

    yield start
    for s in started:
        s.stop()


def _health(entry: dict) -> dict:
    cfg = rm.RemoteConfig(url=entry["url"], token=entry["token"], pin=entry["pin"])
    return rm.Client(cfg).health()


def _other(code: str) -> str:
    return f"{(int(code) + 1) % 10**6:06d}"


def _post(url: str, path: str, body: dict, pin: str) -> tuple[int, dict]:
    req = urllib.request.Request(url + path, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="POST")
    try:
        with lan.opener(pin).open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class _TLSServer:
    """A loopback HTTPS server with its own certificate whose handler is ``handle(path, body) -> (status, dict)``."""

    def __init__(self, folder, handle):  # noqa: ANN001
        pem, self.fp, _ = lan.ensure_cert(folder)
        self.seen: list[tuple[str, dict]] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a) -> None:  # noqa: ANN002
                pass

            def _answer(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                outer.seen.append((self.path, body))
                status, doc = handle(self.path, body)
                data = json.dumps(doc).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_GET = _answer  # noqa: N815

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.socket = lan.server_context(pem).wrap_socket(self.srv.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


def test_pairing_gives_a_token_that_works_over_the_pinned_connection(share):
    s = share()
    entry = workers.pair(s.url, s.show_code(), name="studio")
    assert entry["pin"] == lan.ensure_cert(s.pairing.store.parent)[1]
    assert _health(entry)["rushes_worker"] == rm.PROTOCOL
    assert workers.entries()[0]["url"] == s.url
    if os.name != "nt":  # Windows: the user profile folder keeps others out
        assert (workers.path().stat().st_mode & 0o777) == 0o600  # it holds the token
    stored = s.pairing.store.read_text()
    assert entry["token"] not in stored  # the worker keeps only the token's sha256


def test_pairing_package_failure_answers_json(share, monkeypatch):
    import sys

    s = share()
    s.show_code()
    monkeypatch.setitem(sys.modules, "spake2", None)
    status, answer = _post(s.url, "/v1/pair", {"msg": "00"}, s.pairing.cert_fp)
    assert status == 503 and "spake2" in answer["error"]["message"]


def test_pairing_refuses_wrong_expired_and_reused_codes(share):
    s = share()
    code = s.show_code()
    with pytest.raises(workers.PairError, match=r"wrong code \(2 tries left\)"):
        workers.pair(s.url, _other(code))
    assert workers.entries() == []
    workers.pair(s.url, code)  # a wrong try leaves the right code usable
    with pytest.raises(workers.PairError, match="already used"):
        workers.pair(s.url, code)

    code = s.show_code()
    s.pairing.code.until = s.pairing.clock() - 1  # two minutes later
    with pytest.raises(workers.PairError, match="expired"):
        workers.pair(s.url, code)

    code = s.show_code()
    for _ in range(lan.MAX_TRIES):
        with pytest.raises(workers.PairError, match="wrong code"):
            workers.pair(s.url, _other(code))
    with pytest.raises(workers.PairError, match="too many tries"):
        workers.pair(s.url, code)  # three exchanges used the code up
    with pytest.raises(workers.PairError, match="no pairing code is open"):
        workers.pair(s.url, code)
    assert len(s.pairs()) == 1


def test_a_relay_with_its_own_certificate_does_not_pair(share, tmp_path):
    """Someone in the middle answers on the address the person typed with its own certificate and passes every request
    on to the real worker. The keys of the two sides differ (each binds the certificate it sees), so the worker's proof
    fails on the client: the client stores and pins nothing, never sends its own proof, and the worker makes no pair."""
    s = share()
    real_fp = lan.ensure_cert(s.pairing.store.parent)[1]

    def forward(path, body):  # noqa: ANN001, ANN202
        return _post(s.url, path, body, real_fp)

    relay = _TLSServer(tmp_path / "relay", forward)
    try:
        code = s.show_code()
        with pytest.raises(workers.PairError, match="wrong code"):
            workers.pair(relay.url, code)  # the victim types the right code into the relay's address
        assert workers.entries() == []  # nothing stored, nothing pinned
        assert [p for p, _ in relay.seen] == ["/v1/pair"]  # the client's proof never went out
        assert s.pairs() == []
        # what the relay saw lets it pair no better than a stranger: its own exchange with the real worker fails too
        ex = lan.ClientExchange(code, relay.fp)
        status, got = _post(s.url, "/v1/pair", {"msg": ex.msg.hex(), "name": "relay"}, real_fp)
        assert status == 200
        with pytest.raises(lan.PairingRefused, match="wrong code"):
            ex.finish(bytes.fromhex(got["msg"]), got["confirm"])
    finally:
        relay.stop()


def test_a_fake_server_does_not_pair(tmp_path):
    """A server that does not know the code (it guesses 000000, or just sends a token) is never paired with."""

    def guess(path, body):  # noqa: ANN001, ANN202
        if path == "/v1/pair":
            from spake2 import SPAKE2_B

            s = SPAKE2_B(b"000000", idA=lan.CLIENT_ID, idB=lan.worker_identity(fake.fp))
            out = s.start()
            key = s.finish(bytes.fromhex(body["msg"]))
            confirm = lan._confirm(key, lan.WORKER_CONFIRM, bytes.fromhex(body["msg"]) + out)  # noqa: SLF001
            return 200, {"ok": True, "session": "s", "msg": out.hex(), "confirm": confirm, "tries_left": 2}
        return 200, {"ok": True, "token": "x" * 40, "id": "fake"}

    fake = _TLSServer(tmp_path / "fake", guess)
    try:
        with pytest.raises(workers.PairError, match="wrong code"):
            workers.pair(fake.url, "123456")
        assert workers.entries() == []
        assert [p for p, _ in fake.seen] == ["/v1/pair"]  # no client proof to test guesses against offline
    finally:
        fake.stop()

    lazy = _TLSServer(tmp_path / "lazy", lambda path, body: (200, {"ok": True, "token": "y" * 40, "id": "fake"}))
    try:
        with pytest.raises(workers.PairError):
            workers.pair(lazy.url, "000000")
        assert workers.entries() == []
    finally:
        lazy.stop()


OFF_CURVE = b"B" + b"\x02" + b"\x00" * 31


@pytest.mark.parametrize(
    "answer",
    [
        {"msg": OFF_CURVE.hex(), "confirm": "x"},
        {"msg": "", "confirm": "x"},
        {"confirm": "\u00e9"},  # with a good message: see below
        ["not", "an", "object"],
        {"msg": "zz", "confirm": None, "pad": "x" * (1 << 20)},
    ],
)
def test_a_hostile_answer_is_a_clear_pairing_error(tmp_path, answer):
    def reply(path, body):  # noqa: ANN001, ANN202
        if answer == {"confirm": "\u00e9"}:
            return 200, {"msg": lan._spake("worker", "000000", fake.fp).start().hex(), **answer}
        return 200, answer

    fake = _TLSServer(tmp_path / "fake", reply)
    try:
        with pytest.raises(workers.PairError):
            workers.pair(fake.url, "123456")
    finally:
        fake.stop()
    assert workers.entries() == []


def test_a_hostile_message_is_refused_by_the_worker(tmp_path):
    p = lan.Pairing(tmp_path / "pairs.json", "ab" * 32)
    p.open()
    for msg in (b"A" + OFF_CURVE[1:], b"", b"A" + b"\xff" * 32):
        with pytest.raises(lan.PairingRefused):
            p.begin(msg, "x")


def test_a_passing_read_error_keeps_the_certificate_and_the_pairs(tmp_path, monkeypatch):
    pem, fp, _ = lan.ensure_cert(tmp_path / "w")

    def busy(p):  # noqa: ANN001, ANN202
        raise PermissionError(13, "in use")

    with monkeypatch.context() as m:
        m.setattr(lan, "_check_pem", busy)
        with pytest.raises(RuntimeError, match="cannot read"):
            lan.ensure_cert(tmp_path / "w")
    assert lan.ensure_cert(tmp_path / "w") == (pem, fp, None)


def test_an_unpaired_caller_cannot_open_or_replace_a_code(share):
    s = share()
    fp = lan.ensure_cert(s.pairing.store.parent)[1]
    assert s.pairing.current() is None
    for path in ("/v1/pair/start", "/v1/pair/open", "/v1/pair/close"):
        status, _ = _post(s.url, path, {}, fp)
        assert status == 401, path
    assert s.pairing.current() is None  # nothing on the network opens a code
    code = s.show_code()
    for path in ("/v1/pair/start", "/v1/pair/confirm"):
        _post(s.url, path, {"session": "nope", "confirm": "0" * 64}, fp)
    assert s.pairing.current()[0] == code  # nor replaces or closes one
    workers.pair(s.url, code)


def test_the_sharing_computer_lists_and_removes_its_pairs(share):
    said: list[str] = []
    s = share(show=said.append)
    entry = workers.pair(s.url, s.show_code(), name="laptop")
    assert any("Pairing code:" in t for t in said)
    assert any(t.startswith("Paired with laptop") for t in said)  # announced on the sharing computer
    (row,) = s.pairs()
    assert row["name"] == "laptop" and row["added"] and set(row) == {"id", "name", "added", "used", "both"}
    _health(entry)
    assert share_pairs(s.pairing.store.parent).pairs()[0]["used"]  # last used, also for another process
    assert share_pairs(s.pairing.store.parent).remove(row["id"])  # `rushes worker pairs --remove`
    with pytest.raises(rm.EngineError, match="token"):
        _health(entry)
    assert s.pairs() == []


def test_a_removed_pair_is_refused(share):
    s = share()
    entry = workers.pair(s.url, s.show_code())
    assert workers.remove(entry["id"]) is True
    assert workers.entries() == []
    with pytest.raises(rm.EngineError, match="token"):
        _health(entry)  # the worker forgot it too

    entry = workers.pair(s.url, s.show_code())
    (pair,) = s.pairs()
    s.remove_pair(pair["id"])  # removed on the worker's side
    with pytest.raises(rm.EngineError, match="token"):
        _health(entry)


def test_a_changed_certificate_is_refused(share, tmp_path):
    s = share()
    entry = workers.pair(s.url, s.show_code())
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


def test_a_pinned_request_never_follows_a_redirect(tmp_path):
    """A worker's address that answers 302 to a service on this computer gets no request sent there, token or not."""
    hits: list[str] = []

    class Plain(BaseHTTPRequestHandler):
        def log_message(self, *a) -> None:  # noqa: ANN002
            pass

        def do_GET(self) -> None:  # noqa: N802
            hits.append(self.headers.get("Authorization", ""))
            self.send_response(200)
            self.end_headers()

    plain = ThreadingHTTPServer(("127.0.0.1", 0), Plain)
    threading.Thread(target=plain.serve_forever, daemon=True).start()
    target = f"http://127.0.0.1:{plain.server_address[1]}/private"

    class Hop(BaseHTTPRequestHandler):
        def log_message(self, *a) -> None:  # noqa: ANN002
            pass

        def do_GET(self) -> None:  # noqa: N802
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()

    pem, fp, _ = lan.ensure_cert(tmp_path / "hop")
    hop = ThreadingHTTPServer(("127.0.0.1", 0), Hop)
    hop.socket = lan.server_context(pem).wrap_socket(hop.socket, server_side=True)
    threading.Thread(target=hop.serve_forever, daemon=True).start()
    try:
        cfg = rm.RemoteConfig(url=f"https://127.0.0.1:{hop.server_address[1]}", token="t" * 32, pin=fp)
        with pytest.raises(rm.EngineError):
            rm.Client(cfg).health()
        assert hits == []
    finally:
        for srv in (plain, hop):
            srv.shutdown()
            srv.server_close()


def _first_start(folder: str, out) -> None:  # noqa: ANN001
    out.put(lan.ensure_cert(__import__("pathlib").Path(folder))[1])


def test_the_certificate_is_one_file_made_once_and_made_again_when_damaged(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    out = ctx.Queue()
    procs = [ctx.Process(target=_first_start, args=(str(tmp_path / "w"), out)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
    fps = {out.get(timeout=5) for _ in procs}
    assert len(fps) == 1  # four first starts at once made one certificate
    pem, fp, note = lan.ensure_cert(tmp_path / "w")
    assert fps == {fp} and note is None and [f.name for f in (tmp_path / "w").glob("*.pem")] == ["worker.pem"]
    if os.name != "nt":  # Windows: the user profile folder keeps others out
        assert (pem.stat().st_mode & 0o777) == 0o600

    other = lan.ensure_cert(tmp_path / "other")[0].read_text()
    key = pem.read_text().split("-----BEGIN CERTIFICATE-----")[0]
    pem.write_text(key + other[other.index("-----BEGIN CERTIFICATE-----") :])  # a key and a certificate that differ
    _, fp2, note = lan.ensure_cert(tmp_path / "w")
    assert fp2 != fp and "made a new one" in note and "pair again" in note
    pem.write_text("")
    _, fp3, note = lan.ensure_cert(tmp_path / "w")
    assert fp3 not in (fp, fp2) and note


def test_a_damaged_certificate_does_not_block_sharing(share, tmp_path):
    s = share()
    workers.pair(s.url, s.show_code())
    s.stop()
    (tmp_path / "w" / "worker.pem").write_text("")
    said: list[str] = []
    s2 = share(show=said.append)
    assert any("pair again" in t for t in said)
    assert s2.pairs() == []  # those pairs pinned the old certificate


def test_pairing_refuses_a_public_address():
    with pytest.raises(workers.PairError, match="own network"):
        workers.pair("8.8.8.8", "123456")


@pytest.mark.parametrize("typed", ["host:99999", "[::1", "127.0.0.20/path", "host:0"])
def test_a_bad_address_is_a_pair_error(typed):
    with pytest.raises(workers.PairError, match="address"):
        workers.address(typed)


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


def _append_many(tag: str, n: int, together) -> None:  # noqa: ANN001
    together.wait(60)
    for i in range(n):
        workers._add({"id": f"{tag}{i}", "url": f"https://h{tag}{i}", "token": "t", "pin": "p"})  # noqa: SLF001
        workers.set_name(f"{tag}{i}", f"name {tag}{i}")
        workers.set_device(f"{tag}{i}", "cuda", False)


def test_two_processes_keep_every_entry(tmp_path, monkeypatch):
    """The studio and the CLI changing workers.json at once: every pair either made stays, with every change."""
    monkeypatch.setenv("RUSHES_WORKERS", str(tmp_path / "workers.json"))  # the spawned processes inherit it
    ctx = multiprocessing.get_context("spawn")
    together = ctx.Barrier(2)
    procs = [ctx.Process(target=_append_many, args=(tag, 40, together)) for tag in "ab"]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    got = workers.entries()
    assert len(got) == 80
    assert all(w["name"] == f"name {w['id']}" and w["off"] == ["cuda"] for w in got)


@pytest.mark.skipif(
    sys.platform != "linux", reason="a copy of the socket is taken by fork, and only Linux ends all copies at once"
)
def test_a_closed_listener_is_closed_for_a_program_that_is_just_starting_too():
    """Switched off, this computer still took connections for as long as another program was being started."""
    server = worker._Server(("127.0.0.1", 0), BaseHTTPRequestHandler)
    copy = server.socket.dup()  # what that program holds
    try:
        server.server_close()
        with pytest.raises(OSError):
            socket.create_connection(copy.getsockname(), timeout=2).close()
    finally:
        copy.close()
