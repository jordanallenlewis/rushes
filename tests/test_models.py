"""Hashed model downloads (`rushes models list|fetch|path`): network only in `fetch`, verified, atomic."""

import contextlib
import errno
import hashlib
import http.server
import io
import json
import socket
import threading
import urllib.error
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import models, util
from rushes.cli import main
from rushes.contract import EXIT, RushesError
from rushes.engines.ports import is_permissive

BLOB = b"rushes test weights " * 1000


fails: list[int] = []  # HTTP errors the server answers before it serves the file
breaks: list[int] = []  # how many bytes the server sends before it drops the connection, one entry per request
asked: list[str] = []  # the Range header of each request
resumes = [True]  # whether the server can go on in the middle of a file


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "www"
    root.mkdir()
    (root / "w.bin").write_bytes(BLOB)
    (root / "login.html").write_text("<html>Welcome to the hotel</html>")
    fails.clear()
    breaks.clear()
    asked.clear()
    resumes[:] = [True]

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)

        def do_GET(self):
            if self.path.startswith("/redir/"):
                self.send_response(302)
                self.send_header("Location", urllib.parse.unquote(self.path[len("/redir/") :]))
                self.end_headers()
                return
            if fails:
                return self.send_error(fails.pop(0))
            rng = self.headers.get("range", "")
            asked.append(rng)
            if self.path != "/w.bin" or (not rng and not breaks):
                return super().do_GET()
            data = (root / "w.bin").read_bytes()
            start = int(rng.removeprefix("bytes=").rstrip("-")) if rng and resumes[0] else 0
            self.send_response(206 if start else 200)
            if start:
                self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(data) - start))
            self.end_headers()
            self.wfile.write(data[start : start + breaks.pop(0)] if breaks else data[start:])

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()  # fast shutdown
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _kept(store):
    """Every file of the store but the lock."""
    return [p for p in store.rglob("*") if p.is_file() and p.name != ".lock"]


def _reg(url, *, sha=None, size=None, tier="core", **extra):
    f = {"name": "w.bin", "url": f"{url}/w.bin", "sha256": sha or hashlib.sha256(BLOB).hexdigest(), "size": size or len(BLOB)}
    return [{"id": "toy", "name": "Toy", "licence": "MIT", "tier": tier, "files": [f], **extra}]


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    return tmp_path / "models"


def test_fetch_verifies_hash(server, store):
    bad = _reg(server, sha="0" * 64)
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=bad)
    assert e.value.kind == "stage_failed" and "sha256" in e.value.message
    assert not list(store.rglob("*.bin")) and not _kept(store), "nothing stored"
    with pytest.raises(RushesError):
        models.model_path("toy", registry=bad)
    # a wrong size is refused the same way
    with pytest.raises(RushesError):
        models.fetch("toy", registry=_reg(server, size=len(BLOB) + 1))
    assert not _kept(store)


@pytest.fixture
def waits(monkeypatch):
    """The waits asked for on this thread, skipped. Any other thread still sleeps for real: a poller left by an earlier
    test must neither count here nor spin."""
    asked, sleep, me = [], util.time.sleep, threading.get_ident()
    monkeypatch.setattr(util.time, "sleep", lambda s: asked.append(s) if threading.get_ident() == me else sleep(s))
    return asked


def test_a_wait_on_another_thread_is_not_counted(waits):
    t = threading.Thread(target=util.time.sleep, args=(0.01,))
    t.start()
    t.join()
    util.time.sleep(5)
    assert waits == [5]


def test_fetch_tries_again_after_a_passing_error(server, waits):
    fails.extend([504, 429])
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert waits == [2.0, 8.0]


@pytest.mark.parametrize(("codes", "waited"), [([503] * 9, 3), ([403], 0), ([404], 0)])
def test_fetch_gives_up_with_the_plain_error(server, store, waits, codes, waited):
    fails.extend(codes)
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server))
    assert f"HTTP {codes[0]}" in e.value.message and len(waits) == waited
    assert not _kept(store), "nothing stored"


def test_a_broken_download_goes_on_where_it_stopped(server, store, waits):
    breaks.extend([5000, 3000])
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert asked == ["", "bytes=5000-", "bytes=8000-"] and waits == [2.0, 8.0]
    assert sorted(p.name for p in _kept(store)) == ["w.bin", "w.bin.sha256"]


def test_what_arrived_stays_for_the_next_command_and_is_said(server, store, waits):
    breaks.extend([5000, 0, 0, 0, 0])  # the last one for the whole file
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server))
    assert "The connection to 127.0.0.1 broke" in e.value.message and "the next try goes on from there" in e.value.message
    assert "could not be reached" not in e.value.message
    assert "run the same command again" in e.value.fix
    with pytest.raises(RushesError):
        models.model_path("toy", registry=_reg(server))  # half a file is no model
    asked.clear()
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert asked == ["bytes=5000-"]


def test_a_slow_line_that_still_brings_something_is_not_begun_again(server, store, waits):
    breaks.extend([5000, 0, 0, 100])
    with pytest.raises(RushesError, match="broke"):
        models.fetch("toy", registry=_reg(server))
    assert asked == ["", "bytes=5000-", "bytes=5000-", "bytes=5000-"]
    assert (store / "toy" / "w.bin.part").stat().st_size == 5100


def test_a_slow_line_that_breaks_often_gets_there(server, waits, monkeypatch):
    """Every try that brings the file forward counts the tries anew; only a line that brings nothing gives up."""
    monkeypatch.setattr(models, "CHUNK", 1000)
    breaks.extend([2000] * 9)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert waits == [2.0] * 9


def test_a_server_that_always_begins_again_is_given_up(server, store, waits, monkeypatch):
    """It ignores the place asked for and breaks here and there: only more of the file than ever before is a step forward."""
    monkeypatch.setattr(models, "CHUNK", 1000)
    resumes[0] = False
    breaks.extend([1500, 9000] * 50)
    with pytest.raises(RushesError, match="broke"):
        models.fetch("toy", registry=_reg(server))
    assert len(asked) == 6  # 1500, 9000 (a step forward), three more tries, and once for the whole file


@pytest.mark.parametrize("raised", [PermissionError(13, "Permission denied"), OSError(30, "Read-only file system")])
def test_a_models_folder_that_cannot_be_written_is_a_failed_download(raised, server, store, monkeypatch):
    """An edit with `models.auto_fetch_core` goes on without the model after it (`degraded`), so no other error may come."""
    real = Path.mkdir

    def mkdir(self, *a, **k):
        if store in (self, *self.parents):
            raise type(raised)(*raised.args, str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server))
    assert e.value.kind == "stage_failed" and f"toy: Rushes has no permission to use {store}" in e.value.message
    assert asked == []


def test_a_whole_file_without_its_stamp_needs_no_room(server, store, monkeypatch):
    """A full disk had no room for the stamp: the file is there and is only checked."""
    reg = _core_reg(server)
    models.fetch_core(registry=reg)
    for stamp in store.rglob("*.sha256"):
        stamp.write_text("", encoding="utf-8")
    asked.clear()
    monkeypatch.setattr(models.shutil, "disk_usage", lambda p: SimpleNamespace(free=0))
    assert models.fetch_core(registry=reg) and not asked


def test_a_disk_without_locks_still_gets_its_model(server, store, monkeypatch):
    @contextlib.contextmanager
    def none(path, waiting):
        raise OSError(errno.ENOLCK, "No locks available")
        yield

    monkeypatch.setattr(models, "file_lock", none)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB


def test_the_answer_for_programs_says_why_a_download_failed(store, monkeypatch, capsys):
    from tests.fake_llm import closed_port_url

    monkeypatch.setattr(models, "load", lambda path=None: _core_reg(closed_port_url().removesuffix("/v1")))
    assert main(["models", "fetch", "--core", "--json"]) == EXIT["stage_failed"]
    said = json.loads(capsys.readouterr().out)["error"]["message"]
    assert "127.0.0.1 could not be reached: " in said and "refused" in said


def test_a_server_that_cannot_go_on_sends_the_whole_file(server, waits):
    resumes[0] = False
    breaks.append(5000)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB


def test_a_login_page_costs_nothing_that_arrived(server, store):
    reg = _reg(server)
    reg[0]["files"][0]["url"] = f"{server}/login.html"
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:5000])
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=reg)
    assert "sign in" in e.value.fix and (store / "toy" / "w.bin.part").read_bytes() == BLOB[:5000]


def test_the_lock_is_where_the_file_is(server, store, monkeypatch, tmp_path):
    """Two people, or two containers, with one folder for the models and a cache of their own."""
    seen = []
    real = models.file_lock
    monkeypatch.setattr(models, "file_lock", lambda p, waiting: (seen.append(p), real(p, waiting))[1])
    models.fetch("toy", registry=_reg(server))
    assert seen[0].parent.parent == store


def test_a_damaged_part_is_thrown_away_once(server, store):
    reg = _reg(server)
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(b"x" * 5000)
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    assert asked == ["bytes=5000-", ""]


def test_two_commands_at_once_fetch_it_once(server, monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    got = []
    both = [threading.Thread(target=lambda: got.append(models.fetch("toy", registry=_reg(server)))) for _ in range(4)]
    for t in both:
        t.start()
    for t in both:
        t.join(30)
    assert len(got) == 4 and asked == [""] and got[0].read_bytes() == BLOB


def test_a_firewall_that_refuses_parts_of_a_file_costs_no_model(server, store, waits, monkeypatch):
    real = models.urllib.request.Request
    ranges = []

    def request(url, headers):
        ranges.append(headers.get("range"))
        if "range" in headers:
            fails.append(403)
        return real(url, headers=headers)

    monkeypatch.setattr(models.urllib.request, "Request", request)
    breaks.append(5000)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert ranges == [None, "bytes=5000-", None]


@pytest.mark.parametrize("answer", [401, 405, 500, 501, 503, "closed", "pieces", "a web page"])
def test_a_server_that_fails_in_the_middle_of_a_file_costs_no_model(answer, server, store, waits, monkeypatch):
    """What an earlier command left must not stand in the way of every later one."""
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:5000])
    real, ranges = models.urllib.request.OpenerDirector.open, []

    def open_(self, req, *a, **k):
        ranges.append(req.get_header("Range"))
        if ranges[-1] and isinstance(answer, int):
            raise urllib.error.HTTPError(req.full_url, answer, "no", None, None)
        if ranges[-1] and answer == "closed":
            raise ConnectionResetError
        r = real(self, req, *a, **k)
        if ranges[-1] and answer == "pieces":  # 100 bytes of what was asked for
            r.headers.replace_header("Content-Length", "100")
            r.headers.replace_header("Content-Range", f"bytes 5000-5099/{len(BLOB)}")
        elif ranges[-1]:
            r.headers.add_header("Content-Type", "text/html")
        return r

    monkeypatch.setattr(models.urllib.request.OpenerDirector, "open", open_)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert ranges == ["bytes=5000-"] * (len(waits) + 1) + [None]


def test_what_arrived_stays_when_the_whole_file_does_not_come_either(server, store, waits):
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:5000])
    fails.extend([503] * 5)
    with pytest.raises(RushesError, match="HTTP 503"):
        models.fetch("toy", registry=_reg(server))
    assert not fails and (store / "toy" / "w.bin.part").read_bytes() == BLOB[:5000]


def test_a_whole_file_that_breaks_off_costs_nothing_that_arrived(server, store, waits):
    """The server was away for all tries, comes back for the last one, and the line breaks early in it."""
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:15000])
    fails.extend([503] * 4)
    breaks.append(1000)
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server))
    assert "broke" in e.value.message and "503" not in e.value.message and "0.0 of 0.0 MB are here" in e.value.message
    assert [p.name for p in _kept(store)] == ["w.bin.part"] and _kept(store)[0].read_bytes() == BLOB[:15000]
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert asked == ["", "bytes=15000-"]


def test_a_server_that_cannot_go_on_is_known_in_the_first_command_too(server, store, waits, monkeypatch):
    real = models.urllib.request.OpenerDirector.open

    def open_(self, req, *a, **k):
        if req.get_header("Range"):
            raise urllib.error.HTTPError(req.full_url, 405, "no", None, None)
        return real(self, req, *a, **k)

    monkeypatch.setattr(models.urllib.request.OpenerDirector, "open", open_)
    breaks.append(5000)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert asked == ["", ""] and {p.name for p in _kept(store)} == {"w.bin", "w.bin.sha256"}


def test_without_room_for_two_a_full_response_extends_the_part(server, store, waits, monkeypatch):
    monkeypatch.setattr(models.shutil, "disk_usage", lambda p: type("U", (), {"free": len(BLOB)})())
    monkeypatch.setattr(models, "SPARE_BYTES", 0)
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:15000])
    resumes[0] = False
    breaks.append(1000)
    seen = []
    real = models.open if hasattr(models, "open") else open
    monkeypatch.setattr(models, "open", lambda p, *a: (seen.append(Path(p).name), real(p, *a))[1], raising=False)
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB
    assert "w.bin.part.new" not in seen


def test_a_place_the_server_does_not_know_costs_nothing_that_arrived(server, store, waits):
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:15000])
    (store / "toy" / "w.bin.part.new").write_bytes(b"left by a command that was killed")
    fails.extend([416, 501, 501])
    with pytest.raises(RushesError, match="HTTP 501"):
        models.fetch("toy", registry=_reg(server))
    assert [p.name for p in _kept(store)] == ["w.bin.part"] and _kept(store)[0].read_bytes() == BLOB[:15000]


def test_a_file_that_was_replaced_is_still_said_after_a_broken_try(server, store):
    (store / "toy").mkdir(parents=True)
    (store / "toy" / "w.bin.part").write_bytes(BLOB[:5000])
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server, size=len(BLOB) + 7))
    assert "update Rushes" in e.value.fix and asked == ["bytes=5000-", ""]


def test_a_small_model_needs_no_large_reserve(server, store, monkeypatch):
    monkeypatch.setattr(models.shutil, "disk_usage", lambda p: type("U", (), {"free": 3 * len(BLOB)})())
    assert models.fetch("toy", registry=_reg(server)).read_bytes() == BLOB


def test_a_full_disk_is_said_before_the_download(server, store, monkeypatch):
    monkeypatch.setattr(models.shutil, "disk_usage", lambda p: type("U", (), {"free": 10 * 10**6})())
    for ask in (
        lambda: models.fetch("toy", registry=_reg(server, size=400 * 10**6)),
        lambda: models.fetch_core(registry=_core_reg(server, size=400 * 10**6)),
    ):
        with pytest.raises(RushesError) as e:
            ask()
        assert "not enough free space" in e.value.message and "has 10 MB" in e.value.message
        assert "free some space" in e.value.fix and "RUSHES_MODELS" in e.value.fix
    assert asked == []


def test_a_disk_that_fills_up_meanwhile_is_no_network_problem(server, store, monkeypatch, waits):
    real = open

    def full(path, mode="r", *a, **k):
        if str(path).endswith(".part") and "b" in mode and "r" not in mode:
            raise OSError(28, "No space left on device", str(path))
        return real(path, mode, *a, **k)

    monkeypatch.setattr(models, "open", full, raising=False)
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server))
    assert "disk is full" in e.value.message and "free some space" in e.value.fix and waits == []


def test_only_passing_network_errors_are_tried_again():
    passing = [TimeoutError(), ConnectionResetError(), urllib.error.URLError(TimeoutError())]
    lasting = [None, ConnectionRefusedError(), OSError(28, "disk full"), urllib.error.URLError(socket.gaierror(-2, "no name"))]
    assert all(map(util.passing_network_error, passing)) and not any(map(util.passing_network_error, lasting))


def test_fetch_stores_verified_file_and_is_idempotent(server, store):
    reg = _reg(server)
    p = models.fetch("toy", registry=reg)
    assert p == models.model_path("toy", registry=reg) and p.read_bytes() == BLOB
    assert p.parent == store / "toy"
    p.write_bytes(b"x")  # damaged on disk: path no longer trusts it, fetch repairs it
    with pytest.raises(RushesError):
        models.model_path("toy", registry=reg)
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB


def test_model_path_missing_has_fix():
    with pytest.raises(RushesError) as e:
        models.model_path("toy", registry=_reg("http://127.0.0.1:9"))
    assert e.value.kind == "missing_tool" and e.value.fix == "rushes models fetch toy"


def test_plugin_model_needs_accept(server, store):
    reg = _reg(server, tier="plugin", licence="CC-BY-NC-4.0")
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=reg)
    assert e.value.kind == "licence_blocked" and "--accept-licence" in e.value.fix
    assert not store.exists() or not _kept(store)
    assert models.fetch("toy", accept_licence=True, registry=reg).is_file()


@pytest.mark.parametrize("target", ["file:///etc/hostname", "ftp://example.invalid/w.bin", "http://example.invalid/w.bin"])
def test_redirect_to_disallowed_scheme_is_refused(server, store, target):
    reg = _reg(server)
    reg[0]["files"][0]["url"] = f"{server}/redir/{urllib.parse.quote(target, safe='')}"
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=reg)
    # urllib itself refuses file:// redirects (stage_failed); ours refuses ftp:// and plain http (usage)
    assert e.value.kind in {"usage", "stage_failed"}
    assert not _kept(store)


def test_redirect_to_loopback_http_is_followed(server):
    reg = _reg(server)
    reg[0]["files"][0]["url"] = f"{server}/redir/{urllib.parse.quote(server + '/w.bin', safe='')}"
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB


def test_oversize_stream_stops_early_and_stores_nothing(server, store):
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server, size=10))
    assert "more than" in e.value.message
    assert not _kept(store)


def test_model_path_requires_the_verified_stamp(server):
    reg = _reg(server)
    p = models.fetch("toy", registry=reg)
    assert (p.parent / "w.bin.sha256").read_text().strip() == reg[0]["files"][0]["sha256"]
    (p.parent / "w.bin.sha256").unlink()  # a same-size file nobody verified
    with pytest.raises(RushesError) as e:
        models.model_path("toy", registry=reg)
    assert e.value.kind == "missing_tool"
    models.fetch("toy", registry=reg)  # re-verifies and restamps
    assert models.model_path("toy", registry=reg) == p


@pytest.mark.parametrize("failure", ["fsync", "replace", "windows"])
def test_verified_download_survives_finalization_failure(failure, store, monkeypatch):
    from rushes import cache

    reg = _reg("https://example.org")
    opener = Mock()
    opener.open.return_value = io.BytesIO(BLOB)
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    dest = store / "toy" / "w.bin"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"old")
    replace = models.os.replace

    def locked(src, dst):
        if dst == dest:
            raise PermissionError(errno.EACCES, "locked", str(dst))
        replace(src, dst)

    with monkeypatch.context() as patch:
        if failure == "fsync":
            patch.setattr(models.os, "fsync", Mock(side_effect=OSError(errno.ENOSPC, "full")))
        else:
            patch.setattr(cache, "_on_windows", lambda: failure == "windows")
            patch.setattr(cache, "_sleep", lambda _: None)
            patch.setattr(models.os, "replace", locked)
        with pytest.raises(RushesError):
            models.fetch("toy", registry=reg)
    assert dest.read_bytes() == b"old" and not models._stamp(dest).exists()
    assert models._part(dest).read_bytes() == BLOB
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    assert models.model_path("toy", registry=reg) == dest
    opener.open.assert_called_once()


def test_disconnected_model_drive_names_a_next_step(store, monkeypatch):
    monkeypatch.setattr(Path, "exists", lambda self: False)
    with pytest.raises(RushesError, match="folder") as error:
        models._room(10, "the models", store)
    assert "RUSHES_MODELS" in error.value.fix


@pytest.mark.parametrize("name", ["w.bin.part", "w.bin"])
def test_a_whole_file_is_checked_before_downloading_again(store, monkeypatch, name):
    reg = _reg("https://example.com")
    path = store / "toy" / name
    path.parent.mkdir(parents=True)
    path.write_bytes(BLOB)
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: pytest.fail("already downloaded"))
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    assert models.model_path("toy", registry=reg) == store / "toy" / "w.bin"
    assert not list(store.rglob("*.part"))


def test_a_complete_partial_file_still_has_to_match_the_pin(store, monkeypatch):
    path = store / "toy" / "w.bin.part"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x" * len(BLOB))
    monkeypatch.setattr(models.urllib.request, "build_opener", Mock(side_effect=OSError("offline")))
    with pytest.raises(RushesError):
        models.fetch("toy", registry=_reg("https://example.com"))
    assert not list(store.rglob("*.sha256")) and not list(store.rglob("*.bin"))


def test_unavailable_entry_and_vanished_upstream(server):
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server, unavailable=True))
    assert e.value.kind == "engine_unavailable"
    gone = _reg(server)
    gone[0]["files"][0]["url"] = f"{server}/nope.bin"
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=gone)
    assert e.value.kind == "engine_unavailable"


def test_unknown_model_is_usage_error():
    with pytest.raises(RushesError) as e:
        models.fetch("nope", registry=[])
    assert e.value.kind == "usage"


def test_real_registry_entries_are_pinned():
    reg = models.load()
    ids = {m["id"] for m in reg}
    assert {"yunet", "birefnet-portrait", "mediapipe-selfie-multiclass", "video-depth-anything-small"} <= ids
    for m in reg:
        assert m["tier"] in {"core", "plugin"} and m["licence"]
        for f in m["files"]:
            assert len(f["sha256"]) == 64 and f["size"] > 0 and f["url"].startswith("https://")
        if m["tier"] == "core":
            assert is_permissive(m["licence"]), m["id"]
    assert "u2net" not in ids and not any("bria" in i for i in ids)


def test_cli_list_path_fetch(server, store, monkeypatch, capsys):
    monkeypatch.setattr(models, "load", lambda path=None: _reg(server))
    assert main(["models", "list", "--json"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["data"][0]["id"] == "toy" and env["data"][0]["status"] == "missing"
    assert main(["models", "path", "toy", "--json"]) == EXIT["missing_tool"]
    assert json.loads(capsys.readouterr().out)["error"]["fix"] == "rushes models fetch toy"
    assert main(["models", "fetch", "toy", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)["data"]["path"]
    assert Path(got).read_bytes() == BLOB
    assert main(["models", "path", "toy"]) == 0
    assert capsys.readouterr().out.strip() == got


@pytest.mark.e2e
def test_run_never_downloads(sample_run):
    """No in-process connection or DNS lookup during the session's sample-take run, with an empty model store
    (attempts are recorded, so a swallowed error cannot hide one; see conftest ``_build_sample_run``).

    Subprocesses (ffmpeg and friends) are not covered by this patch.
    """
    assert sample_run.rc == 0
    assert sample_run.network == []


def test_the_connection_record_ignores_only_a_left_over_thread_calling_this_computer():
    from .conftest import _blocked

    go, calls = threading.Event(), []

    slot: list = []

    def call(host):
        go.wait(5)
        with pytest.raises(OSError):
            slot[0]("create_connection")((host, 80))

    old = [threading.Thread(target=call, args=(h,)) for h in ("127.0.0.1", "example.com")]
    for t in old:
        t.start()
    slot.append(_blocked(calls))
    new = threading.Thread(target=call, args=("127.0.0.1",))
    new.start()
    go.set()
    for t in (*old, new):
        t.join(5)
    assert sorted(calls) == ["create_connection(('127.0.0.1', 80),)", "create_connection(('example.com', 80),)"]


# ---------------------------------------------------------------------------------------------- the core set (CI2)
def _core_reg(url, **extra):
    reg = _reg(url, core_set=True, **extra)
    big = {"name": "big.bin", "url": f"{url}/missing-big.bin", "sha256": "1" * 64, "size": 10}
    reg.append({"id": "big", "name": "Big", "licence": "MIT", "tier": "core", "files": [big]})  # not in the core set
    return reg


def test_core_ids_are_the_flagged_permissive_entries(server):
    reg = _core_reg(server)
    reg.append({**reg[0], "id": "nc", "tier": "plugin", "licence": "CC-BY-NC-4.0"})  # flagged but not permissive
    assert models.core_ids(reg) == ["toy"]
    assert models.missing_core(reg) == ["toy"]


def test_real_core_set_is_permissive_and_under_420_mb():
    reg = models.load()
    core = models.core_ids(reg)
    assert {"yunet", "mediapipe-face-detector"} <= set(core)
    by_id = {m["id"]: m for m in reg}
    assert all(by_id[i]["tier"] == "core" and is_permissive(by_id[i]["licence"]) for i in core)
    assert sum(f["size"] for i in core for f in by_id[i]["files"]) < 420e6  # 21 MB + the 378 MB filler aligner


def test_fetch_reports_progress(server):
    seen = []
    models.fetch("toy", registry=_reg(server), progress=lambda mid, name, done, total: seen.append((mid, name, done, total)))
    assert seen and seen[-1] == ("toy", "w.bin", len(BLOB), len(BLOB))
    assert all(a[2] <= b[2] for a, b in zip(seen, seen[1:]))


def test_cli_fetch_core_fetches_only_the_core_set_with_progress(server, store, monkeypatch, capsys):
    monkeypatch.setattr(models, "load", lambda path=None: _core_reg(server))
    assert main(["models", "fetch", "--core", "--json"]) == 0
    cap = capsys.readouterr()
    env = json.loads(cap.out)
    assert [r["id"] for r in env["data"]["fetched"]] == ["toy"] and env["data"]["missing"] == []
    assert "toy" in cap.err and "100%" in cap.err
    assert models.model_path("toy", registry=_core_reg(server)).read_bytes() == BLOB
    assert not (store / "big").exists()
    assert main(["models", "fetch", "--core"]) == 0  # again: nothing to do
    assert "core models: all fetched" in capsys.readouterr().out


def test_cli_fetch_core_verifies_checksums(server, store, monkeypatch, capsys):
    monkeypatch.setattr(models, "load", lambda path=None: _bad_core(server))
    assert main(["models", "fetch", "--core", "--json"]) == EXIT["stage_failed"]
    assert "sha256" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not _kept(store)


def _bad_core(url):
    reg = _core_reg(url)
    reg[0]["files"][0]["sha256"] = "0" * 64
    return reg


def test_cli_fetch_needs_an_id_or_core(capsys):
    assert main(["models", "fetch", "--json"]) == EXIT["usage"]
    assert "--core" in json.loads(capsys.readouterr().out)["error"]["fix"]


def test_doctor_names_the_core_fetch_command(server, monkeypatch, capsys):
    from rushes import hardware

    caps = {"os": "Linux", "machine": "x86_64", "cpu_count": 4, "gpus": {}, "vulkan": False, "vaapi_device": None}
    caps |= {"ffmpeg": {"present": True, "working_encoders": {}}, "onnxruntime_providers": [], "tools": {"ffmpeg": "/x"}}
    caps |= {"python": {}, "node": ""}
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    monkeypatch.setattr(models, "load", lambda path=None: _core_reg(server))
    main(["doctor", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert env["data"]["core_models"] == {"missing": ["toy"], "fix": "rushes models fetch --core"}
    assert any("rushes models fetch --core" in w for w in env["warnings"])
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: dict(caps, ffmpeg={"present": False}))
    main(["doctor"])
    assert "core models missing (toy): rushes models fetch --core" in capsys.readouterr().out
    models.fetch("toy", registry=_core_reg(server))
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    main(["doctor", "--json"])
    assert json.loads(capsys.readouterr().out)["data"]["core_models"]["missing"] == []


def test_doctor_reports_filler_alignment_readiness(server, monkeypatch, capsys):
    from rushes import align, hardware

    caps = {"os": "Linux", "machine": "x86_64", "cpu_count": 4, "gpus": {}, "vulkan": False, "vaapi_device": None}
    caps |= {"ffmpeg": {"present": True, "working_encoders": {}}, "onnxruntime_providers": [], "tools": {"ffmpeg": "/x"}}
    caps |= {"python": {}, "node": ""}
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    monkeypatch.setattr(align, "have_onnxruntime", lambda: False)
    main(["doctor", "--json"])
    env = json.loads(capsys.readouterr().out)
    fa = env["data"]["filler_alignment"]
    assert fa["ready"] is False and fa["model"] == align.MODEL_ID and "onnxruntime" in fa["problem"]
    assert "align" in fa["fix"] and "install.md#" in fa["fix"] and fa["fix"].endswith(models.CORE_CMD)
    assert any("filler cuts" in w and fa["fix"] in w for w in env["warnings"])  # talking-head removes fillers
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: dict(caps, ffmpeg={"present": False}))
    main(["doctor"])
    assert "filler cuts (word alignment): not ready" in capsys.readouterr().out
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    monkeypatch.setattr(align, "readiness", lambda registry=None: None)
    main(["doctor", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert env["data"]["filler_alignment"] == {"ready": True, "model": align.MODEL_ID, "problem": None, "fix": None}
    assert not any("filler cuts" in w for w in env["warnings"])
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: dict(caps, ffmpeg={"present": False}))
    main(["doctor"])
    assert "filler cuts (word alignment): ready" in capsys.readouterr().out


def test_doctor_on_another_language_says_so_without_a_warning(tmp_path, monkeypatch):
    from rushes import align
    from rushes.cli import _filler_alignment
    from rushes.profiles import Profile

    monkeypatch.setattr(align, "have_onnxruntime", lambda: False)
    prof = Profile(name="t", path=tmp_path / "t.toml", values={"transcribe.language": "de", "cut.fillers": "remove"})
    data, warn = _filler_alignment(prof)
    assert data["ready"] is False and "'de'" in data["problem"] and 'cut.fillers = "keep"' in data["fix"]
    assert warn == []


# ---------------------------------------------------------------------------------------------- a run that degrades
def _run_ctx(ctx_factory, **values):
    import io

    from rushes.events import Events

    ctx = ctx_factory(**values)
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["analyze"], take="take", profile="t")
    ctx.events.stage_start("analyze")
    ctx.stage = "analyze"
    return ctx, sink


def _evs(sink):
    return [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]


def test_degraded_warns_once_per_run_with_a_notice_event(server, ctx_factory, monkeypatch):
    monkeypatch.setattr(models, "load", lambda path=None: _core_reg(server))
    logs: list[str] = []
    monkeypatch.setattr(models, "log", logs.append)
    ctx, sink = _run_ctx(ctx_factory)
    assert models.degraded(ctx, ["toy"], "analyze: no face engine, face tracks stay empty") is False
    assert models.degraded(ctx, ["toy"], "analyze: no face engine, face tracks stay empty") is False
    warn = [x for x in logs if x.startswith("WARNING")]
    assert len(warn) == 1 and "rushes models fetch --core" in warn[0] and "toy" in warn[0]
    (n,) = [e for e in _evs(sink) if e["type"] == "notice"]
    assert n["kind"] == "warning" and n["fix"] == "rushes models fetch --core" and n["stage"] == "analyze"
    assert "toy" in n["message"] and n["models"] == ["toy"]
    assert not [p for p in models.models_dir().rglob("*") if p.is_file()]  # offline: nothing fetched


def test_degraded_names_the_model_when_it_is_outside_the_core_set(server, ctx_factory, monkeypatch):
    reg = _core_reg(server)
    reg[1]["files"][0] = dict(reg[0]["files"][0])  # "big" served (the same toy file)
    monkeypatch.setattr(models, "load", lambda path=None: reg)
    ctx, sink = _run_ctx(ctx_factory)
    assert models.degraded(ctx, ["big"], "thumbnails: no subject cut-out") is False
    (n,) = [e for e in _evs(sink) if e["type"] == "notice"]
    assert n["fix"] == "rushes models fetch big"


def test_auto_fetch_core_fetches_on_first_need_with_progress(server, ctx_factory, monkeypatch):
    monkeypatch.setattr(models, "load", lambda path=None: _core_reg(server))
    ctx, sink = _run_ctx(ctx_factory, **{"models.auto_fetch_core": True})
    assert models.degraded(ctx, ["toy"], "analyze: no face engine") is True
    assert models.model_path("toy", registry=_core_reg(server)).read_bytes() == BLOB
    evs = _evs(sink)
    assert not [e for e in evs if e["type"] == "notice"]
    msgs = [e.get("message") or "" for e in evs if e["type"] == "progress"]
    assert any("fetching toy" in m for m in msgs)


def test_auto_fetch_failure_degrades_with_the_notice(server, ctx_factory, monkeypatch):
    monkeypatch.setattr(models, "load", lambda path=None: _bad_core(server))
    ctx, sink = _run_ctx(ctx_factory, **{"models.auto_fetch_core": True})
    assert models.degraded(ctx, ["toy"], "analyze: no face engine") is False
    (n,) = [e for e in _evs(sink) if e["type"] == "notice"]
    assert "sha256" in n["message"] and n["fix"] == "rushes models fetch --core"


def test_auto_fetch_core_key_is_in_the_schema_and_off_by_default():
    from rushes.profiles import load

    assert load("talking-head").get("models.auto_fetch_core") is False


def test_cli_fetch_core_with_an_id_is_a_usage_error(capsys):
    assert main(["models", "fetch", "yunet", "--core", "--json"]) == EXIT["usage"]
    assert "--core" in json.loads(capsys.readouterr().out)["error"]["message"]


def test_a_failed_auto_fetch_is_not_retried_in_the_same_run(server, ctx_factory, monkeypatch):
    """Review round 1: no network, many thumbnail candidates: one fetch attempt per model per run, not one each."""
    monkeypatch.setattr(models, "load", lambda path=None: _core_reg(server))
    tries: list[str] = []

    def offline(mid, **k):
        tries.append(mid)
        raise RushesError("stage_failed", f"{mid}: download failed: offline", fix="check the network")

    monkeypatch.setattr(models, "fetch", offline)
    ctx, sink = _run_ctx(ctx_factory, **{"models.auto_fetch_core": True})
    for _ in range(4):
        assert models.degraded(ctx, ["toy"], "thumbnails: no subject cut-out") is False
    assert tries == ["toy"]
    assert len([e for e in _evs(sink) if e["type"] == "notice"]) == 1


@pytest.mark.parametrize(
    "body", [b"", BLOB[:5000], b"x" * 16000, BLOB[:17000], BLOB], ids=["empty", "early", "changed", "longer", "complete"]
)
def test_full_retry_preserves_the_prefix_on_a_small_disk(body, store, waits, monkeypatch):
    dest = store / "toy" / "w.bin"
    dest.parent.mkdir(parents=True)
    part = models._part(dest)
    part.write_bytes(BLOB[:15000])
    monkeypatch.setattr(models.shutil, "disk_usage", lambda p: SimpleNamespace(free=16000))
    monkeypatch.setattr(models, "CHUNK", 4096)
    requests = []

    def retry(req, **kwargs):
        requests.append(req.get_header("Range"))
        if requests[-1]:
            raise ConnectionResetError
        return io.BytesIO(body)

    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *args: SimpleNamespace(open=retry))
    reg = _reg("https://example.org")
    if body == BLOB:
        assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    else:
        with pytest.raises(RushesError):
            models.fetch("toy", registry=reg)
        assert part.read_bytes() == (body if body.startswith(BLOB[:15000]) else BLOB[:15000])
    assert requests == ["bytes=15000-"] * 4 + [None]


def test_bad_download_length_is_reported(store, monkeypatch):
    response = io.BytesIO(BLOB)
    response.headers = {"content-length": "9" * 4400}
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *args: Mock(open=lambda *a, **kw: response))
    with pytest.raises(RushesError, match="length"):
        models.fetch("toy", registry=_reg("https://example.org"))
    assert not _kept(store)


def test_damaged_stamp_is_rewritten_offline(store):
    dest = store / "toy" / "w.bin"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(BLOB)
    models._stamp(dest).write_bytes(b"\xff")
    assert models.fetch("toy", registry=_reg("https://example.org")) == dest
    assert models._stamp(dest).read_text().strip() == hashlib.sha256(BLOB).hexdigest()
