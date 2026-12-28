"""The copies of footage paired devices sent (`rushes.copies`): they go by age and with the owner's free disk space, on
the owner's word, and never while something uses them; a client whose copy is gone sends it again."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple
from dataclasses import dataclass
from pathlib import Path

import pytest

from rushes import copies
from rushes.cli import main
from rushes.engines import EngineError
from rushes.engines import remote as rm

from .test_remote import ENGINE, PORT, CopyReq, cfg, ectx, worker_factory  # noqa: F401 - a fixture

DAY = 86400.0
OLD = (copies.KEEP_DAYS + 1) * DAY
QUIET = copies.IN_USE_S + 60  # long enough ago that no client counts on it
RUNNING, GO_ON = threading.Event(), threading.Event()


@dataclass(frozen=True)
class HoldRes:  # a client takes result types only from Rushes and the engine's own module
    out: Path
    size: int


if "remotetest/hold" not in PORT.engines():

    @PORT.engine("remotetest/hold", licence="MIT", backends=("cuda",), params={"suffix": {"type": "string"}}, version="1")
    def hold_engine(req: CopyReq, ctx) -> HoldRes:  # noqa: ANN001
        """Reads its input only when the test says so: the copy has to be there until then."""
        RUNNING.set()
        assert GO_ON.wait(20)
        out = ctx.scratch / "out.bin"
        out.write_bytes(Path(req.src).read_bytes())
        return HoldRes(out=out, size=out.stat().st_size)

    hold_engine.keep_results = True


@pytest.fixture(autouse=True)
def _in_process(monkeypatch):
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")  # the engines of these tests exist only in this process


class Disk:
    """A made-up disk: the owner's files and the copies on it."""

    def __init__(self, root: Path, total: int, other: int):
        self.root, self.total, self.other = root, total, other

    def __call__(self, _path: object) -> tuple:
        seen = {(s := p.stat()).st_ino: s.st_size for p in self.root.rglob("*") if p.is_file()}
        used = self.other + sum(seen.values())
        return namedtuple("usage", "total used free")(self.total, used, max(0, self.total - used))


def _store(tmp_path: Path, **kw) -> copies.Store:  # noqa: ANN003
    root = tmp_path / "root"
    (root / "blobs").mkdir(parents=True, exist_ok=True)
    (root / "jobs").mkdir(exist_ok=True)
    return copies.Store(root, **kw)


def _put(store: copies.Store, n: int, size: int = 1000, ago: float = 0.0, *, part: bool = False) -> Path:
    data = bytes([n]) * size
    p = store.blob(hashlib.sha256(data).hexdigest())
    p = p.with_name(p.name + ".part") if part else p
    p.write_bytes(data)
    at = copies.wall() - ago
    os.utime(p, (at, at))
    return p


def _age(p: Path, ago: float) -> None:
    os.utime(p, (time.time() - ago,) * 2)


# ------------------------------------------------------------------------------------------------------ age
def test_a_copy_no_edit_used_for_days_is_removed(tmp_path):
    s = _store(tmp_path)
    old, recent = _put(s, 1, ago=OLD), _put(s, 2, ago=(copies.KEEP_DAYS - 1) * DAY)
    assert s.tidy() == 1000
    assert not old.exists() and recent.exists()


def test_old_copies_go_at_the_start_and_while_the_device_is_idle(tmp_path, worker_factory, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copies, "TIDY_EVERY_S", 0.05)
    root = tmp_path / "again"
    (root / "blobs").mkdir(parents=True)
    old = _put(copies.Store(root), 1, ago=OLD)
    w = worker_factory(root=root).worker
    assert not old.exists()  # before the first request
    later = _put(w.store, 2, ago=OLD)  # no job, no upload: time passes
    end = time.monotonic() + 10
    while later.exists() and time.monotonic() < end:
        time.sleep(0.02)
    assert not later.exists()


def test_a_client_that_asks_for_a_copy_keeps_it(tmp_path):
    s = _store(tmp_path)
    p = _put(s, 1, ago=OLD)
    assert s.promise(p.name) and not s.promise("0" * 64)
    assert s.tidy() == 0 and s.clear()["freed"] == 0 and p.exists()


# ------------------------------------------------------------------------------------------------------ disk
def test_the_default_limit_follows_the_disk(tmp_path, monkeypatch):
    s = _store(tmp_path)

    def free(n: float) -> int:
        monkeypatch.setattr(copies.shutil, "disk_usage", lambda p: namedtuple("u", "total used free")(2e12, 0, int(n)))
        return s.limit()

    assert free(1e12) == copies.MAX_BYTES == 20_000_000_000
    assert free(40e9) == 10_000_000_000
    assert free(12e9) == 2_000_000_000  # `KEEP_FREE` stays the owner's
    assert free(5e9) == 0
    free(40e9)
    assert copies.Store(s.root, 25_000_000_000).limit() == 25_000_000_000  # the owner's own number (--max-blob-gb)


def test_the_store_shrinks_by_itself_when_the_disk_gets_short(tmp_path, worker_factory, monkeypatch):  # noqa: F811
    monkeypatch.setattr(copies, "TIDY_EVERY_S", 0.05)
    disk = Disk(tmp_path / "small", 100_000, 40_000)
    monkeypatch.setattr(copies.shutil, "disk_usage", disk)
    w = worker_factory(root=disk.root).worker
    first, second, used = (_put(w.store, n, 4000, ago=a) for n, a in ((1, 3 * QUIET), (2, 2 * QUIET), (3, 0)))
    time.sleep(0.3)
    assert first.exists() and second.exists() and used.exists()  # 12000 of the 15000 a quarter allows
    disk.other = 65_000  # the owner saves something; nobody sends anything
    end = time.monotonic() + 10
    while first.exists() and time.monotonic() < end:
        time.sleep(0.02)
    time.sleep(0.2)
    assert [p.exists() for p in (first, second, used)] == [False, True, True]  # the one unused longest is enough
    disk.other = 99_000
    end = time.monotonic() + 10
    while second.exists() and time.monotonic() < end:
        time.sleep(0.02)
    time.sleep(0.2)
    assert not second.exists() and used.exists()  # short or not: a client counts on this one


def test_an_upload_that_cannot_fit_takes_nothing_in_use(tmp_path, worker_factory):  # noqa: F811
    w = worker_factory(max_blob_gb=4000 / 1e9).worker
    a = _put(w.store, 1, 1500)
    part = _put(w.store, 2, 2400, part=True)
    data = bytes([3]) * 2000
    with pytest.raises(EngineError) as e:  # 2400 + 2000 > 4000 even without the copy
        w.put_chunk(hashlib.sha256(data).hexdigest(), 0, data, final=False)
    assert e.value.kind == "unavailable" and a.exists() and part.exists()


def test_a_file_over_the_share_is_refused_in_plain_words(tmp_path, worker_factory, monkeypatch):  # noqa: F811
    disk = Disk(tmp_path / "small", 100_000, 40_000)
    monkeypatch.setattr(copies.shutil, "disk_usage", disk)
    w = worker_factory(root=disk.root).worker
    data = bytes(16_000)
    with pytest.raises(EngineError) as e:
        w.put_chunk(hashlib.sha256(data).hexdigest(), 0, data, final=False)
    assert e.value.kind == "unavailable" and "keeps at most" in e.value.message  # the client uses another device


# ------------------------------------------------------------------------------------------------------ in use
def test_a_running_job_keeps_its_files_and_its_result(tmp_path, worker_factory):  # noqa: F811
    """Whatever the copies' dates say; the result is the same file under two names until the client has it."""
    RUNNING.clear(), GO_ON.clear()
    r = worker_factory(engines=["remotetest/hold"])
    w = r.worker
    src = tmp_path / "in.bin"
    src.write_bytes(b"rush" * 500)
    eng = rm.RemoteEngine(PORT.engines()["remotetest/hold"], rm.Client(cfg(r.url)))
    got: list = []
    t = threading.Thread(target=lambda: got.append(eng.run(CopyReq(src=src, times=1), ectx(tmp_path, "remote:cuda"))))
    t.start()
    try:
        assert RUNNING.wait(20)
        blob = w.blob(rm.sha256_file(src))
        _age(blob, OLD)
        w.store.tidy()
        said = copies.Store(w.root).clear()  # another process of the owner: it knows only what the disk says
        assert blob.exists() and said["freed"] == 0 and said["kept"] == 2000 and said["kept_files"] == 1
    finally:
        GO_ON.set()
        t.join(20)
    assert got and got[0].out.read_bytes() == src.read_bytes()
    assert time.time() - blob.stat().st_mtime < copies.IN_USE_S  # its days count from the end of the job


def test_an_unfinished_upload_goes_on_and_an_abandoned_one_goes(tmp_path, worker_factory):  # noqa: F811
    w = worker_factory().worker
    data = b"half" * 1000
    sha = hashlib.sha256(data).hexdigest()
    w.put_chunk(sha, 0, data[:1500], final=False)
    left = _put(w.store, 7, 700, ago=copies.UPLOAD_S + 60, part=True)
    assert w.store.tidy() == 700 and not left.exists()
    said = w.store.clear()
    assert said["freed"] == 0 and said["kept"] == 1500
    assert w.put_chunk(sha, 1500, data[1500:], final=True) == len(data)
    assert w.blob(sha).read_bytes() == data


def test_a_result_under_two_names_counts_once_and_is_freed_once(tmp_path):
    s = _store(tmp_path)
    p = _put(s, 1, 3000, ago=OLD)
    job = s.jobs / ("a" * 32)
    (job / "out").mkdir(parents=True)
    os.link(p, job / "out" / "piece.mkv")
    assert s.usage()["bytes"] == 3000 and s.usage()["files"] == 1
    assert s.tidy() == 0 and p.exists()  # the client has not fetched it
    assert s.clear() | {"limit": 0} == {
        "freed": 0, "removed": 0, "kept": 3000, "kept_files": 1, "locked": 0, "locked_files": 0,
        "bytes": 3000, "files": 1, "limit": 0,
    }  # fmt: skip
    os.utime(job, (time.time() - copies.JOB_S - 60,) * 2)  # nobody fetched it for an hour: both names go
    assert s.clear()["freed"] == 3000
    assert not p.exists() and not job.exists()


def test_a_long_job_is_not_taken_for_an_abandoned_one(tmp_path):
    s = _store(tmp_path, running=lambda: {"a" * 32})
    job, other = s.jobs / ("a" * 32), s.jobs / ("b" * 32)
    for d in (job, other):
        d.mkdir()
        (d / "f").write_bytes(b"x" * 10)
        os.utime(d, (time.time() - copies.JOB_S - 60,) * 2)
    assert s.tidy() == 10 and job.exists() and not other.exists()
    copies.Store(s.root).clear()  # another process sees by its date that it runs
    assert job.exists()


# ------------------------------------------------------------------------------------------------------ sent again
def test_a_client_sends_a_removed_copy_again(tmp_path, worker_factory):  # noqa: F811
    """End to end, with one client that remembers what it sent for as long as it lives."""
    w = worker_factory()
    src = tmp_path / "rush.bin"
    src.write_bytes(b"abc" * 1000)
    client = rm.Client(cfg(w.url))
    eng = rm.RemoteEngine(ENGINE, client)
    log: list[str] = []

    def run() -> bytes:
        ctx = ectx(tmp_path, "remote:cuda")
        ctx.log = log.append
        return eng.run(CopyReq(src=src, times=2), ctx).out.read_bytes()

    def sent() -> int:
        return sum(s.startswith("uploading") for s in log)

    assert run() == b"abc" * 2000 and run() == b"abc" * 2000
    assert sent() == 1  # the copy is why
    blob = w.worker.blob(rm.sha256_file(src))
    _age(blob, QUIET)
    said = w.worker.store.clear()
    assert said["freed"] == 3000 and said["kept"] == 0 and not blob.exists()
    assert client.has_blob(blob.name)  # what it remembers is wrong now
    assert run() == b"abc" * 2000
    assert sent() == 2 and blob.exists() and src.read_bytes() == b"abc" * 1000


def test_a_worker_that_loses_every_copy_is_left_not_fatal(tmp_path, worker_factory, monkeypatch):  # noqa: F811
    """The run goes on elsewhere (``unavailable``); it does not fail on a file it still has."""
    w = worker_factory()
    src = tmp_path / "rush.bin"
    src.write_bytes(b"abc")
    monkeypatch.setattr(w.worker.store, "promise", lambda sha: False)
    with pytest.raises(EngineError) as e:
        rm.RemoteEngine(ENGINE, rm.Client(cfg(w.url))).run(CopyReq(src=src, times=1), ectx(tmp_path, "remote:cuda"))
    assert e.value.kind == "unavailable"


# ------------------------------------------------------------------------------------------------------ two processes
def test_another_process_never_takes_a_promised_copy(tmp_path):
    """The owner's command beside a worker: a copy the worker just promised is there, whatever its date was before."""
    s = _store(tmp_path)
    code = (
        "import sys, time; from pathlib import Path; from rushes.copies import Store\n"
        "s = Store(Path(sys.argv[1])); stop = Path(sys.argv[2]); print('ready', flush=True); n = 0\n"
        "while not stop.exists(): n += s.clear()['removed']; time.sleep(0.01)\n"
        "print(n)"
    )
    stop = tmp_path / "stop"
    p = subprocess.Popen([sys.executable, "-c", code, str(s.root), str(stop)], stdout=subprocess.PIPE, text=True)
    assert p.stdout is not None and p.stdout.readline().strip() == "ready"
    promised = gone = 0
    began = time.monotonic()
    try:  # at least 4 s, and on a slow computer until both sides got there first a few times
        while p.poll() is None and (took := time.monotonic() - began) < 60:
            if took > 4 and promised > 3 and gone > 3:
                break
            blob = _put(s, 1 + (promised + gone) % 250, 50, ago=OLD)
            time.sleep(0.004 * ((promised + gone) % 4))
            if s.promise(blob.name):
                promised += 1
                time.sleep(0.002)
                assert blob.exists()
                blob.unlink()
            else:
                gone += 1
    finally:
        stop.touch()
        out = p.communicate(timeout=30)[0]
    assert p.returncode == 0 and promised > 3 and gone > 3, (out, promised, gone)  # both got there first at times


# ------------------------------------------------------------------------------------------------------ the clock
@pytest.mark.parametrize("jump", [400 * DAY, -400 * DAY, -5 * DAY])
def test_a_clock_that_jumps_removes_nothing_and_keeps_nothing_for_ever(tmp_path, monkeypatch, jump):
    now = {"wall": 1_800_000_000.0, "steady": 1000.0}
    monkeypatch.setattr(copies, "wall", lambda: now["wall"])
    monkeypatch.setattr(copies, "steady", lambda: now["steady"])
    s = _store(tmp_path)
    used, idle = _put(s, 1, ago=60), _put(s, 2, ago=DAY)
    now["wall"] += jump
    now["steady"] += 60
    assert s.tidy() == 0 and used.exists() and idle.exists()
    assert s.clear()["kept_files"] == 1 and used.exists()  # what was in use still is
    fresh = _put(s, 3)
    for k in now:
        now[k] += OLD
    s.tidy()
    assert not used.exists() and not fresh.exists()


def test_a_date_in_the_future_counts_from_now(tmp_path):
    """A clock set back before this start: nothing says by how much."""
    s = _store(tmp_path)
    p = _put(s, 1, ago=-300 * DAY)
    assert s.tidy() == 0 and abs(p.stat().st_mtime - time.time()) < 60


# ------------------------------------------------------------------------------------------------------ a file held open
def test_a_file_another_program_holds_is_skipped_and_tried_again(tmp_path, monkeypatch):
    s = _store(tmp_path)
    held, free = _put(s, 1, 500, ago=QUIET), _put(s, 2, 700, ago=QUIET)
    real = Path.unlink
    locked = [held]

    def unlink(self, *a, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self in locked:
            raise PermissionError(13, "the process cannot access the file")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", unlink)
    said = s.clear()
    assert (said["freed"], said["locked"], said["locked_files"], said["kept"]) == (700, 500, 1, 0) and not free.exists()
    assert s.tidy() == 0 and held.exists()
    locked.clear()  # the owner asked for it: no need to press again
    assert s.tidy() == 500 and not held.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows keeps an open file from being removed")
def test_windows_holds_an_open_file(tmp_path, worker_factory):  # noqa: F811
    w = worker_factory(max_blob_gb=2000 / 1e9).worker
    held = _put(w.store, 1, 1500, ago=OLD)
    data = bytes(1000)
    with held.open("rb"):
        assert w.store.tidy() == 0 and w.store.clear()["locked"] == 1500
        with pytest.raises(EngineError) as e:
            w.put_chunk(hashlib.sha256(data).hexdigest(), 0, data, final=True)
        assert e.value.kind == "unavailable"  # an answer, not a crash
        w.clean()
    assert w.store.tidy() == 1500 and not held.exists()


# ------------------------------------------------------------------------------------------------------ the owner only
def test_a_paired_device_cannot_clear(worker_factory):  # noqa: F811
    w = worker_factory()
    p = _put(w.worker.store, 1, ago=QUIET)
    for method, path in (("POST", "/v1/copies/clear"), ("POST", "/api/sharing/copies/clear"), ("DELETE", f"/v1/blobs/{p.name}")):
        req = urllib.request.Request(w.url + path, b"{}", {"Authorization": "Bearer test-token-0123456789"}, method=method)
        try:
            urllib.request.urlopen(req, timeout=5).read()
        except urllib.error.HTTPError as e:
            assert e.code == 404
        except ConnectionError:
            pass  # Windows: the refusal closed the line before the question was read to its end
        assert p.exists(), path


def test_a_request_answered_without_its_body_leaves_nothing_of_it_unread(worker_factory):  # noqa: F811
    """What stays unread ends the connection on Windows before the answer is read, and is taken for the next request."""
    w = worker_factory()
    u = urllib.parse.urlsplit(w.url)
    for method, path, code in (
        ("POST", "/v1/nothing", 404),
        ("POST", f"/v1/jobs/{'0' * 32}/heartbeat", 404),
        ("DELETE", "/v1/x", 200),
    ):
        s = socket.create_connection((u.hostname, u.port), 5)
        s.sendall(
            f"{method} {path} HTTP/1.1\r\nAuthorization: Bearer test-token-0123456789\r\nContent-Length: 2\r\n\r\n".encode()
        )
        s.settimeout(0.3)
        with pytest.raises(TimeoutError):  # it waits for the body that was announced
            s.recv(100)
        s.settimeout(5)
        s.sendall(b"{}")
        assert f" {code} ".encode() in s.recv(100), path
        s.close()


@pytest.mark.parametrize("length", ["10", "\u00b2", "99999999", "9" * 5000])
def test_a_body_that_never_comes_holds_no_answer_back(length, worker_factory):  # noqa: F811
    w = worker_factory()
    u = urllib.parse.urlsplit(w.url)
    with socket.create_connection((u.hostname, u.port), 10) as s:
        head = f"POST /v1/nothing HTTP/1.1\r\nAuthorization: Bearer test-token-0123456789\r\nContent-Length: {length}\r\n\r\n"
        s.sendall(head.encode("latin-1"))
        assert b" 404 " in s.recv(100)


def test_the_command_shows_and_clears(tmp_path, capsys):
    from rushes.util import user_cache_dir

    assert main(["worker", "copies"]) == 0
    assert "none" in capsys.readouterr().out
    assert not (user_cache_dir() / "worker-share").exists()  # looking makes nothing
    s = copies.Store(copies.share_root())
    s.blobs.mkdir(parents=True)
    old, used = _put(s, 1, 2_000_000, ago=QUIET), _put(s, 2, 1_000_000)
    assert main(["worker", "copies"]) == 0
    text = capsys.readouterr().out
    assert "3.0 MB" in text and "never touches an original" in text and old.exists()
    assert main(["worker", "copies", "--clear", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["cleared"]["freed"] == 2_000_000 and data["cleared"]["kept"] == 1_000_000
    assert data["copies"]["bytes"] == 1_000_000 and not old.exists() and used.exists()
    assert main(["worker", "copies", "--clear"]) == 0
    assert "in use" in capsys.readouterr().out
    other = tmp_path / "elsewhere"
    assert main(["worker", "copies", "--root", str(other), "--json"]) == 0 and not other.exists()
