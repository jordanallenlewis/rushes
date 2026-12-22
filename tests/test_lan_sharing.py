"""A shared computer (rushes.worker.Sharing) on loopback: a second start touches nothing, silent callers are cut and
capped, removing a pair or switching sharing off ends that pair's work, and the GPU runtime is loaded (#776)."""

from __future__ import annotations

import http.client
import multiprocessing
import socket
import threading
import time
import uuid

import pytest

pytest.importorskip("cryptography")
pytest.importorskip("spake2")

import rushes.worker as worker_mod  # noqa: E402
from rushes import lan, workers  # noqa: E402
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


def test_a_silent_caller_is_cut_but_a_paired_upload_is_not(share, monkeypatch):
    monkeypatch.setattr(worker_mod, "UNAUTHENTICATED_S", 0.5)
    s = share()
    host, port = s.server.server_address[:2]
    silent = socket.create_connection((host, port), timeout=5)  # never starts TLS
    t0 = time.monotonic()
    assert silent.recv(1) == b""  # the worker closed it
    assert time.monotonic() - t0 < 4

    entry = workers.pair(s.url, s.show_code())
    conn = lan.PinnedConnection(host, port, pin=entry["pin"], timeout=10)
    data = b"x" * 1000
    conn.putrequest("PUT", f"/v1/blobs/{'c' * 64}?offset=0")
    conn.putheader("Authorization", f"Bearer {entry['token']}")
    conn.putheader("Content-Length", str(len(data)))
    conn.endheaders()
    time.sleep(1.5)  # a slow upload: three times the limit between the headers and the body
    conn.send(data)
    r = conn.getresponse()
    assert r.status == 200, r.read()
    conn.close()


def test_connections_are_capped_in_total_and_per_address(share, monkeypatch):
    monkeypatch.setattr(worker_mod, "MAX_CONNECTIONS_PER_ADDRESS", 3)
    monkeypatch.setattr(worker_mod, "MAX_CONNECTIONS", 5)
    s = share()
    host, port = s.server.server_address[:2]

    def open_from(src: str) -> socket.socket:
        c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        c.bind((src, 0))
        c.settimeout(2)
        c.connect((host, port))
        return c

    def is_open(c: socket.socket) -> bool:
        c.settimeout(0.5)
        try:
            return c.recv(1) != b""
        except TimeoutError:
            return True
        except OSError:
            return False

    held = [open_from("127.0.0.1") for _ in range(3)]
    time.sleep(0.2)
    assert all(map(is_open, held))
    assert not is_open(open_from("127.0.0.1"))  # a fourth from one address
    held += [open_from("127.0.0.2") for _ in range(2)]
    time.sleep(0.2)
    assert all(map(is_open, held))
    assert not is_open(open_from("127.0.0.3"))  # a sixth in all
    held.pop().close()
    time.sleep(0.3)
    assert is_open(open_from("127.0.0.3"))  # room again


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
    """``check()`` becomes true within a few seconds (the job notes its cancel a moment after the socket closes)."""
    for _ in range(100):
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


def test_removing_a_pair_or_switching_sharing_off_ends_its_work(share, monkeypatch):
    began, ended = _blocking_run(monkeypatch)
    monkeypatch.setattr(Sharing, "WATCH_S", 0.2)
    s = share()
    a = workers.pair(s.url, s.show_code(), name="a")
    b = workers.pair(s.url.replace("127.0.0.1", "localhost"), s.show_code(), name="b")
    ta, out_a = _run_in_thread(_client(s, a))
    tb, out_b = _run_in_thread(_client(s, b))
    assert began.acquire(timeout=10) and began.acquire(timeout=10)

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
