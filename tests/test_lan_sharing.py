"""A shared computer (rushes.worker.Sharing) on loopback: a second start touches nothing, silent callers are cut and
capped, removing a pair or switching sharing off ends that pair's work, and the GPU runtime is loaded (#776)."""

from __future__ import annotations

import http.client
import multiprocessing
import socket
import threading
import time
import uuid
from types import SimpleNamespace

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("spake2")

import rushes.worker as worker_mod  # noqa: E402
from rushes import lan, mesh, workers  # noqa: E402
from rushes.engines import remote as rm  # noqa: E402
from rushes.engines.ports import EngineError  # noqa: E402
from rushes.worker import Sharing, Worker, share_pairs  # noqa: E402


@pytest.fixture
def share(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    started: list[Sharing] = []

    def start(root=None, port=0, host="127.0.0.1", **kw) -> Sharing:  # noqa: ANN001, ANN003
        s = Sharing.start(host=host, port=port, root=root or tmp_path / "root", folder=tmp_path / "w", engines=[], **kw)
        started.append(s)
        return s

    yield start
    for s in started:
        s.stop()


def _leftovers(root):  # noqa: ANN001, ANN202
    job = root / "jobs" / ("a" * 32)
    (job / "out").mkdir(parents=True)
    (job / "out" / "result.bin").write_bytes(b"done")
    (root / "blobs").mkdir(parents=True, exist_ok=True)
    (root / "blobs" / f"{'b' * 64}.part").write_bytes(b"half")
    return [job / "out" / "result.bin", root / "blobs" / f"{'b' * 64}.part"]


def _client(s: Sharing, entry: dict) -> rm.Client:
    return rm.Client(rm.RemoteConfig(url=s.url, token=entry["token"], pin=entry["pin"]))


def test_a_second_start_fails_and_touches_nothing(share, tmp_path):
    s = share()
    running = _leftovers(tmp_path / "root")  # the running worker's results and partial uploads
    with pytest.raises(RuntimeError, match="already shared"):
        share()  # the studio switch beside `rushes worker share`: the same work folder
    assert all(f.exists() for f in running)

    other = _leftovers(tmp_path / "other")
    with pytest.raises(RuntimeError, match=r"cannot listen on 127\.0\.0\.1:\d+"):
        share(root=tmp_path / "other", port=s.server.server_address[1])  # the same port
    assert all(f.exists() for f in other)
    entry = workers.pair(s.url, s.show_code())
    _client(s, entry).ping()  # the first one still answers

    s.stop()
    again = share()  # once the first is off, the folder is free again, and an earlier run's leftovers are cleaned
    assert again.url and not any(f.exists() for f in running)


@pytest.fixture
def later(monkeypatch):
    """``later(seconds)`` moves the worker's clock on. Its limits stay as long as they are, so a slow computer keeps them."""
    ahead = [0.0]
    monkeypatch.setattr(worker_mod, "time", SimpleNamespace(**{**vars(time), "monotonic": lambda: time.monotonic() + ahead[0]}))

    def go(seconds: float) -> None:
        ahead[0] += seconds

    return go


def _closed(c: socket.socket) -> bool:
    """The worker closes this connection (waits for it)."""
    c.settimeout(60)
    try:
        return c.recv(1) == b""
    except ConnectionError:
        return True


def _peers(s: Sharing) -> set:
    """The far ends of the connections the worker holds."""
    with s.server._conns_lock:
        return {c.getpeername() for c in s.server._conns}


def test_a_silent_caller_is_cut_but_a_paired_upload_is_not(share, later, monkeypatch):
    monkeypatch.setattr(worker_mod, "UNAUTHENTICATED_S", 300)  # far longer than the test: only the worker's clock ends it
    s = share()
    host, port = s.server.server_address[:2]
    entry = workers.pair(s.url, s.show_code())
    assert _soon(lambda: not s.server._conns)
    conn = lan.PinnedConnection(host, port, pin=entry["pin"], timeout=60)
    data = b"x" * 1000
    conn.putrequest("PUT", f"/v1/blobs/{'c' * 64}?offset=0")
    conn.putheader("Authorization", f"Bearer {entry['token']}")
    conn.putheader("Content-Length", str(len(data)))
    conn.endheaders()
    assert _soon(lambda: s.server.pairs_connected())
    (held,) = s.server._conns
    assert held.gettimeout() == worker_mod.AUTHENTICATED_S  # for each read, from when it showed its token

    silent = socket.create_connection((host, port))  # never starts TLS
    assert _soon(lambda: silent.getsockname() in _peers(s))
    later(3 * worker_mod.UNAUTHENTICATED_S)  # a slow upload: three times the limit between the headers and the body
    assert _closed(silent)
    conn.send(data)
    r = conn.getresponse()
    assert r.status == 200, r.read()
    conn.close()


def _tls(s: Sharing, src: str = "127.0.0.1"):  # noqa: ANN202
    raw = socket.create_connection(s.server.server_address[:2], timeout=60, source_address=(src, 0))
    return lan._client_context().wrap_socket(raw)


def _ask(s: Sharing, entry: dict, src: str) -> bytes:
    try:
        with _tls(s, src) as c:
            c.sendall(f"GET /v1/health HTTP/1.0\r\nAuthorization: Bearer {entry['token']}\r\n\r\n".encode())
            return c.recv(15)
    except OSError as e:
        return repr(e).encode()


def test_a_caller_that_drips_its_request_is_cut(share, later):
    s = share()
    c = _tls(s)
    c.sendall(b"GET /v1/ping HTTP/1.0\r\nX: ")
    later(worker_mod.UNAUTHENTICATED_S)
    end = time.monotonic() + 60
    with pytest.raises(OSError):  # noqa: PT012 - whichever send meets the closed connection
        while time.monotonic() < end:  # a byte well inside every single read's limit
            c.sendall(b"a")
            time.sleep(0.1)


def test_strangers_cannot_take_the_connections_of_a_paired_computer(share, monkeypatch):
    monkeypatch.setattr(worker_mod, "MAX_CONNECTIONS", 6)
    monkeypatch.setattr(worker_mod, "RESERVED_CONNECTIONS", 2)
    monkeypatch.setattr(worker_mod, "UNAUTHENTICATED_S", 300)  # none is cut for its silence here
    s = share()
    entry = workers.pair(s.url, s.show_code())
    assert b"200" in _ask(s, entry, "127.0.0.9")  # this address has shown the pair's token
    assert _soon(lambda: not s.server._conns)
    held = [socket.create_connection(s.server.server_address[:2], source_address=(f"127.0.0.{n}", 0)) for n in range(2, 8)]
    assert all(map(_closed, held[4:]))  # strangers get no more than the unreserved ones
    assert _peers(s) == {c.getsockname() for c in held[:4]}
    assert b"200" in _ask(s, entry, "127.0.0.9")
    s.remove_pair(entry["pair"])
    assert b"200" not in _ask(s, entry, "127.0.0.9")  # a removed pair keeps no place
    for c in held:
        c.close()


def test_a_paired_computer_that_went_to_sleep_lets_its_connections_go(share, monkeypatch):
    monkeypatch.setattr(worker_mod, "AUTHENTICATED_S", 1.0)
    s = share()
    entry = workers.pair(s.url, s.show_code())
    c = _tls(s)
    head = (
        f"PUT /v1/blobs/{'a' * 64}?offset=0 HTTP/1.0\r\nAuthorization: Bearer {entry['token']}\r\nContent-Length: 1000\r\n\r\nxx"
    )
    c.sendall(head.encode())
    assert _soon(lambda: s.server.pairs_connected())
    assert _soon(lambda: not s.server._conns)
    c.close()


def test_closing_a_connection_never_drops_its_encryption(share, monkeypatch):
    """`ssl.SSLSocket.shutdown` forgets the TLS state before it closes: a write in between went out in the clear."""
    import ssl

    s = share()
    entry = workers.pair(s.url, s.show_code())
    monkeypatch.setattr(ssl.SSLSocket, "shutdown", lambda *a: pytest.fail("the encryption was dropped first"))
    c = _tls(s)
    c.sendall(
        f"PUT /v1/blobs/{'a' * 64}?offset=0 HTTP/1.0\r\nAuthorization: Bearer {entry['token']}\r\nContent-Length: 9\r\n\r\n".encode()
    )
    assert _soon(lambda: s.server.pairs_connected())
    with s.server._conns_lock:
        (conn,) = [k for k, v in s.server._conns.items() if v.pair]
    s.server.close_connections(entry["pair"])
    assert conn._sslobj is not None or conn.fileno() == -1  # or its own thread has seen the end and closed it whole
    assert c.recv(1) == b""  # the other side sees the end at once
    c.close()
    assert _soon(lambda: not s.server._conns)


def test_a_stranger_cannot_write_to_the_terminal(share, capsys):
    s = share()
    with _tls(s) as c:
        c.sendall(b"GET /\x1b[2JPairing\x9b31m HTTP/1.0\r\n\r\n")
        c.recv(100)
    seen: list[str] = []

    def logged() -> bool:
        seen.append(capsys.readouterr().err)
        return "Pairing" in "".join(seen)

    assert _soon(logged)
    assert "\x1b" not in "".join(seen) and "\x9b" not in "".join(seen)


def test_a_shared_computer_answers_at_once_while_it_looks_at_its_devices_again(share, monkeypatch):
    s = share()
    w = s.worker
    assert _soon(lambda: w._probed is not None)  # it looked by itself when sharing started
    slow, looked, ended = threading.Event(), threading.Event(), []

    def memory(backends):  # noqa: ANN001, ANN202
        looked.set()
        slow.wait(60)
        ended.append(1)
        return {}

    monkeypatch.setattr(w, "_device_memory", memory)
    w._probed = (time.monotonic() - worker_mod.PROBE_S - 1, w._probed[1])
    assert w.health()["engines"] == {} and w.health()["engines"] == {}
    assert looked.wait(60) and not ended  # both answers came while it still looked
    old = w._probed
    slow.set()
    assert _soon(lambda: w._probed is not old)


def test_connections_are_capped_in_total_and_per_address(share, monkeypatch):
    monkeypatch.setattr(worker_mod, "MAX_CONNECTIONS_PER_ADDRESS", 3)
    monkeypatch.setattr(worker_mod, "MAX_CONNECTIONS", 5)
    monkeypatch.setattr(worker_mod, "RESERVED_CONNECTIONS", 0)
    monkeypatch.setattr(worker_mod, "UNAUTHENTICATED_S", 300)  # none is cut for its silence here
    s = share()
    host, port = s.server.server_address[:2]

    def open_from(src: str) -> socket.socket:
        c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        c.bind((src, 0))
        c.settimeout(60)
        c.connect((host, port))
        return c

    # they are let in one after the other: when the last one is refused, all before it have their answer
    held = [open_from("127.0.0.1") for _ in range(3)]
    assert _closed(open_from("127.0.0.1"))  # a fourth from one address
    assert _peers(s) == {c.getsockname() for c in held}
    held += [open_from("127.0.0.2") for _ in range(2)]
    assert _closed(open_from("127.0.0.3"))  # a sixth in all
    assert _peers(s) == {c.getsockname() for c in held}
    held.pop().close()
    assert _soon(lambda: len(s.server._conns) == 4)
    held.append(open_from("127.0.0.3"))  # room again
    assert _soon(lambda: _peers(s) == {c.getsockname() for c in held})
    for c in held:
        c.close()


def _blocking_run(monkeypatch):  # noqa: ANN001, ANN202
    """Worker.run as a job that runs until it is cancelled, saying why."""
    began, ended = threading.Semaphore(0), []

    def run(self, msg, emit, started=None):  # noqa: ANN001, ANN202
        control = self._start_job(msg)
        if started is not None:
            started(control)
        began.release()
        try:
            while not control.event.is_set():
                time.sleep(0.02)
            ended.append(control.reason)
            raise EngineError("failed", f"cancelled: {control.reason}")
        finally:
            self._finish_job(control)

    monkeypatch.setattr(Worker, "run", run)
    return began, ended


def _soon(check) -> bool:  # noqa: ANN001
    """``check()`` becomes true (the job notes its cancel a moment after the socket closes)."""
    end = time.monotonic() + 60
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


def _run_in_thread(client: rm.Client) -> tuple[threading.Thread, list]:
    out: list = []

    def go() -> None:
        msg = {"rushes_worker": rm.PROTOCOL, "job": uuid.uuid4().hex, "lease_s": 30}
        try:
            out.append(client.run(msg, lambda s: None))
        except EngineError as e:
            out.append(e)

    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t, out


def test_removing_a_pair_or_switching_sharing_off_ends_its_work(share, tmp_path, monkeypatch):
    began, ended = _blocking_run(monkeypatch)
    monkeypatch.setattr(Sharing, "WATCH_S", 0.2)
    s = share()
    a = workers.pair(s.url, s.show_code(), name="a")
    b = workers.pair(s.url, s.show_code(), name="b", files=mesh.Files.at(tmp_path / "another-device"))
    ta, out_a = _run_in_thread(_client(s, a))
    tb, out_b = _run_in_thread(_client(s, b))
    assert began.acquire(timeout=10) and began.acquire(timeout=10)
    assert s.jobs() == 2  # the desktop app asks before it closes on them

    pa = next(p["id"] for p in s.pairs() if p["name"] == "a")
    assert share_pairs(s.pairing.store.parent).remove(pa)  # `rushes worker pairs --remove`, another process
    ta.join(10)
    assert not ta.is_alive() and isinstance(out_a[0], EngineError)
    assert _soon(lambda: ended == ["that computer's pair was removed here"])
    assert tb.is_alive()  # the other pair's job goes on

    s.stop()
    tb.join(10)
    assert not tb.is_alive() and isinstance(out_b[0], EngineError)
    assert _soon(lambda: ended[1:] == ["sharing was switched off on that computer"])
    assert _soon(lambda: s.jobs() == 0)
    assert s.worker._closed  # noqa: SLF001


def test_remove_pair_here_ends_its_job_at_once(share, monkeypatch):
    began, ended = _blocking_run(monkeypatch)
    s = share()
    entry = workers.pair(s.url, s.show_code())
    t, out = _run_in_thread(_client(s, entry))
    assert began.acquire(timeout=10)
    (pair,) = s.pairs()
    s.remove_pair(pair["id"])  # Remove in the studio
    t.join(5)
    assert not t.is_alive() and isinstance(out[0], EngineError)
    assert _soon(lambda: ended == ["that computer's pair was removed here"])


def test_a_closed_worker_starts_no_gpu_process(tmp_path, monkeypatch):
    w = Worker(token="t" * 32, root=tmp_path / "w", engines=[])
    spawned: list = []
    monkeypatch.setattr(w.mp, "Process", lambda *a, **k: spawned.append(k), raising=False)
    w.close()
    with pytest.raises(EngineError, match="stopping"):
        w._take_warm_child(("k",), "matte/x", "cuda", {})  # noqa: SLF001 - a queued job after close
    assert spawned == []


def test_sharing_loads_the_gpu_runtime_here_and_in_its_children(share, tmp_path, monkeypatch):
    loaded: list[str] = []
    monkeypatch.setattr(worker_mod, "preload_gpu_runtime", lambda: loaded.append("here"))
    s = share()
    assert loaded == ["here"]

    class Mp:  # the spawn context, without spawning
        Pipe, Event = multiprocessing.get_context("spawn").Pipe, multiprocessing.get_context("spawn").Event
        args: tuple = ()

        def Process(self, target, args, name):  # noqa: ANN001, ANN201, N802
            Mp.args = args
            return type("P", (), {"start": lambda self: None})()

    s.worker.mp = Mp()
    s.worker._new_warm_child(("k",), "matte/x", "cuda", {})  # noqa: SLF001
    assert Mp.args[-1] is True  # the child is told to load it too
    plain = Worker(token="t" * 32, root=tmp_path / "plain", engines=[])  # `serve`: as before
    plain.mp = Mp()
    plain._new_warm_child(("k",), "matte/x", "cuda", {})  # noqa: SLF001
    assert Mp.args[-1] is False
    plain.close()

    class Conn:
        def recv(self):  # noqa: ANN201
            return ("stop",)

        def close(self) -> None:
            pass

    monkeypatch.setattr(worker_mod, "CHILD_HARD_EXIT", False)
    worker_mod._run_engine_child_loop(Conn(), None, None, [], "matte/x", "cuda", {}, tmp_path / "e.txt", True)  # noqa: SLF001
    worker_mod._run_engine_child_loop(Conn(), None, None, [], "matte/x", "cpu", {}, tmp_path / "e.txt", True)  # noqa: SLF001
    assert loaded == ["here", "here"]  # in the CUDA child, not the CPU one


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "gpu-box.local", "8.8.8.8"])
def test_sharing_refuses_every_interface_names_and_public_addresses(share, host):
    with pytest.raises(RuntimeError, match="every network|not an IP address|not on a private network"):
        share(host=host)


def test_sharing_on_an_ipv6_address(share):
    try:
        socket.create_server(("::1", 0), family=socket.AF_INET6).close()
    except OSError:
        pytest.skip("no IPv6 loopback here")
    s = share(host="::1")
    assert s.url.startswith("https://[::1]:")
    entry = workers.pair(s.url, s.show_code())
    _client(s, entry).ping()
    http.client.HTTPConnection  # noqa: B018 - the module is imported for PinnedConnection's base
