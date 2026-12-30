"""Hashed model downloads (`rushes models list|fetch|path`): network only in `fetch`, verified, atomic."""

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
from unittest.mock import Mock

import pytest

from rushes import copies, models, readiness, util
from rushes.cli import main
from rushes.contract import EXIT, RushesError
from rushes.engines.ports import is_permissive

BLOB = b"rushes test weights " * 1000


fails: list[int] = []  # HTTP errors the server answers before it serves the file


@pytest.fixture
def server(tmp_path):
    root = tmp_path / "www"
    root.mkdir()
    (root / "w.bin").write_bytes(BLOB)
    fails.clear()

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
            super().do_GET()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.02), daemon=True).start()  # fast shutdown
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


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
    assert not list(store.rglob("*.bin")) and not [p for p in store.rglob("*") if p.is_file()], "nothing stored"
    with pytest.raises(RushesError):
        models.model_path("toy", registry=bad)
    # a wrong size is refused the same way
    with pytest.raises(RushesError):
        models.fetch("toy", registry=_reg(server, size=len(BLOB) + 1))
    assert not [p for p in store.rglob("*") if p.is_file()]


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


def _saved(reg, data):
    m = reg[0]
    path = models._files(m)[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".bin.part")
    part.write_bytes(data)
    models._identity(part).write_text(models._pin(m, m["files"][0]))
    return part


def _reply(body, status=200, **headers):
    reply = io.BytesIO(body)
    reply.status, reply.headers = status, headers
    return reply


@pytest.mark.parametrize("end", [100, 8000])
def test_a_restart_keeps_the_longest_part(monkeypatch, end):
    reg = _reg("https://example.com")
    part = _saved(reg, BLOB[:5000])
    opener = Mock()
    opener.open.side_effect = [_reply(BLOB[:end]), _reply(BLOB)]
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(RushesError):
        models.fetch("toy", registry=reg, retry=lambda run, _: run())
    assert part.read_bytes() == BLOB[: max(end, 5000)]
    monkeypatch.setattr(copies, "disk_room", lambda _: (len(BLOB) - max(end, 5000), 10**9))
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    assert [call.args[0].get_header("Range") for call in opener.open.call_args_list] == [
        "bytes=5000-",
        f"bytes={max(end, 5000)}-",
    ]


def test_a_damaged_beginning_restarts_only_that_file(monkeypatch):
    reg = _reg("https://example.com")
    _saved(reg, b"wrong")
    files = reg[0]["files"]
    files.insert(0, {**files[0], "name": "helper"})
    opener = Mock()
    opener.open.side_effect = [_reply(BLOB), _reply(BLOB[5:], 206), _reply(BLOB)]
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    completed = []

    def progress(mid, name, done, total):
        if done == total:
            completed.append(name)

    folder = models.fetch("toy", registry=reg, progress=progress)
    assert completed == ["helper", "w.bin"]
    assert (folder / "helper").read_bytes() == (folder / "w.bin").read_bytes() == BLOB
    assert [call.args[0].get_header("Range") for call in opener.open.call_args_list] == [None, "bytes=5-", None]


@pytest.mark.parametrize("end", [8000, len(BLOB)])
def test_a_failed_move_keeps_the_longer_repair(monkeypatch, end):
    reg = _reg("https://example.com")
    part = _saved(reg, b"wrong")
    opener = Mock()
    opener.open.side_effect = [_reply(BLOB[:end]), _reply(BLOB[end:], 206)]
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    replace = models.os.replace

    def full(src, dst):
        if dst == part:
            raise OSError(errno.ENOSPC, "full")
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(models.os, "replace", full)
        with pytest.raises(RushesError):
            models.fetch("toy", registry=reg, retry=lambda run, _: run())
    assert models.remaining("toy", registry=reg) == len(BLOB) - end
    monkeypatch.setattr(copies, "disk_room", lambda _: (len(BLOB) - end, 0))
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    if end == len(BLOB):
        assert opener.open.call_count == 1
    else:
        assert opener.open.call_args.args[0].get_header("Range") == f"bytes={end}-"


def test_an_unrelated_file_cannot_displace_a_finished_download(monkeypatch):
    reg = _reg("https://example.com")
    part = _saved(reg, BLOB)
    other = models._restart(part)
    other.write_bytes(BLOB + b"more")
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: pytest.fail("already complete"))
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    models.drop_partial("toy", registry=reg)
    assert other.read_bytes() == BLOB + b"more"


def test_repeated_repairs_preserve_earlier_copies(server):
    reg = _reg(server)
    path = models.fetch("toy", registry=reg)
    for damage in (b"first", b"second"):
        path.write_bytes(damage)
        assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    assert path.with_name(path.name + ".damaged").read_bytes() == b"first"


def test_a_bad_reply_cannot_destroy_the_saved_beginning(monkeypatch):
    reg = _reg("https://example.com")
    part = _saved(reg, BLOB[:5000])
    opener = Mock()
    opener.open.side_effect = [_reply(b"x" * (len(BLOB) - 5000), 206), ConnectionRefusedError()]
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(RushesError):
        models.fetch("toy", registry=reg)
    assert part.read_bytes() == BLOB[:5000]


@pytest.mark.parametrize("length,kind", [(5000, ""), (len(BLOB), ""), (8000, "text/html")])
def test_a_conflicting_response_never_replaces_a_good_beginning(monkeypatch, length, kind):
    reg = _reg("https://example.com")
    part = _saved(reg, BLOB[:5000])
    opener = Mock()
    opener.open.return_value = _reply(b"x" * length, **{"content-type": kind})
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(RushesError):
        models.fetch("toy", registry=reg, retry=lambda run, _: run())
    assert part.read_bytes() == BLOB[:5000]


def test_both_names_for_one_model_can_finish_the_same_download(monkeypatch):
    reg = _reg("https://example.com", core_set=True, id="face-landmarker")
    _saved(reg, BLOB[:5000])
    reg.insert(0, {**reg[0], "id": "mediapipe-face-landmarker"})
    opener = Mock()
    opener.open.return_value = _reply(BLOB[5000:], 206)
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    assert models.remaining(reg[0]["id"], registry=reg) == len(BLOB) - 5000
    models.fetch_core(registry=reg)
    assert opener.open.call_count == 1 and opener.open.call_args.args[0].get_header("Range") == "bytes=5000-"


def test_a_server_refusing_ranges_can_repair_a_bad_beginning(monkeypatch):
    reg = _reg("https://example.com")
    _saved(reg, b"wrong")
    opener = Mock()
    opener.open.side_effect = [urllib.error.HTTPError("", 416, "", None, None), _reply(BLOB)]
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB
    assert [call.args[0].get_header("Range") for call in opener.open.call_args_list] == ["bytes=5-", None]


def test_a_failed_update_leaves_the_previous_model_usable(server):
    reg = _reg(server)
    path = models.fetch("toy", registry=reg)
    update = _reg(server, sha="0" * 64)
    with pytest.raises(RushesError, match="sha256"):
        models.fetch("toy", registry=update)
    assert models.model_path("toy", registry=reg) == path


def test_a_blocked_destination_keeps_both_verified_versions(server, monkeypatch):
    reg = _reg(server)
    dest = models.fetch("toy", registry=reg)
    updated = BLOB[::-1]
    update = _reg(server, sha=hashlib.sha256(updated).hexdigest())
    part = _saved(update, updated)
    replace = models.os.replace

    def full(src, dst):
        if dst == dest:
            raise OSError(errno.ENOSPC, "full")
        replace(src, dst)

    monkeypatch.setattr(models.os, "replace", full)
    with pytest.raises(RushesError, match="disk is full"):
        models.fetch("toy", registry=update)
    assert part.read_bytes() == updated
    assert models.model_path("toy", registry=reg).read_bytes() == BLOB


def test_an_incorrect_range_is_not_appended(monkeypatch):
    reg = _reg("https://example.com")
    part = _saved(reg, BLOB[:5])
    opener = Mock()
    opener.open.side_effect = [_reply(BLOB[7:10], 206, **{"content-range": f"bytes 7-9/{len(BLOB)}"}), ConnectionRefusedError()]
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(RushesError):
        models.fetch("toy", registry=reg, retry=lambda run, _: run())
    assert part.read_bytes() == BLOB[:5]


@pytest.mark.parametrize("failure", ["rename", "stamp"])
def test_verified_bytes_survive_a_full_disk(monkeypatch, server, store, failure):
    reg = _reg(server)
    dest = store / "toy" / "w.bin"
    replace = models.os.replace

    def full(src, dst):
        if dst == (dest if failure == "rename" else models._stamp(dest)):
            raise OSError(errno.ENOSPC, "full", str(dst))
        replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(models.os, "replace", full)
        with pytest.raises(RushesError) as err:
            models.fetch("toy", registry=reg)
        assert readiness.disk_full(err.value) and str(store) not in str(err.value)
    assert models.remaining("toy", registry=reg) == 0
    monkeypatch.setattr(copies, "disk_room", lambda _: (0, 0))
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: pytest.fail("already downloaded"))
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB


def test_a_pause_after_the_last_byte_keeps_the_file(server):
    reg = _reg(server)

    def pause(mid, name, done, total):
        if done == total:
            raise RushesError("locked", "Paused.")

    with pytest.raises(RushesError, match="Paused"):
        models.fetch("toy", registry=reg, progress=pause)
    assert models.remaining("toy", registry=reg) == 0


def test_progress_counts_only_bytes_already_saved(monkeypatch):
    reg = _reg("https://example.com")
    monkeypatch.setattr(models, "CHUNK", 500)
    opener = Mock()
    opener.open.return_value = _reply(BLOB)
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)

    def progress(mid, name, done, total):
        assert models.remaining(mid, registry=reg) == total - done

    models.fetch("toy", registry=reg, progress=progress)


def test_download_messages_keep_private_details_out(monkeypatch, store, waits, capsys):
    monkeypatch.setattr(util, "QUIET", False)
    opener = Mock()
    opener.open.side_effect = urllib.error.URLError(TimeoutError("private-proxy"))
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: opener)
    with pytest.raises(RushesError) as err:
        models.fetch("toy", registry=_reg("https://example.com"))
    log = capsys.readouterr().err
    assert "try" in log and "private-proxy" not in json.dumps(err.value.as_dict()) + log
    opener.open.side_effect = OSError(errno.EACCES, "no", str(store))
    with pytest.raises(RushesError) as err:
        models.fetch("toy", registry=_reg("https://example.com"))
    assert str(store) not in str(err.value)


@pytest.mark.parametrize(("codes", "waited"), [([503] * 9, 3), ([403], 0), ([404], 0)])
def test_fetch_gives_up_with_the_plain_error(server, store, waits, codes, waited):
    fails.extend(codes)
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server))
    assert f"HTTP {codes[0]}" in e.value.message and len(waits) == waited
    assert not [p for p in store.rglob("*") if p.is_file()], "nothing stored"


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
    assert not store.exists() or not [p for p in store.rglob("*") if p.is_file()]
    assert models.fetch("toy", accept_licence=True, registry=reg).is_file()


@pytest.mark.parametrize("target", ["file:///etc/hostname", "ftp://example.invalid/w.bin", "http://example.invalid/w.bin"])
def test_redirect_to_disallowed_scheme_is_refused(server, store, target):
    reg = _reg(server)
    reg[0]["files"][0]["url"] = f"{server}/redir/{urllib.parse.quote(target, safe='')}"
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=reg)
    # urllib itself refuses file:// redirects (stage_failed); ours refuses ftp:// and plain http (usage)
    assert e.value.kind in {"usage", "stage_failed"}
    assert not [p for p in store.rglob("*") if p.is_file()]


def test_redirect_to_loopback_http_is_followed(server):
    reg = _reg(server)
    reg[0]["files"][0]["url"] = f"{server}/redir/{urllib.parse.quote(server + '/w.bin', safe='')}"
    assert models.fetch("toy", registry=reg).read_bytes() == BLOB


def test_oversize_stream_stops_early_and_stores_nothing(server, store):
    with pytest.raises(RushesError) as e:
        models.fetch("toy", registry=_reg(server, size=10))
    assert "more than" in e.value.message
    assert not [p for p in store.rglob("*") if p.is_file()]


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
    assert not [p for p in store.rglob("*") if p.is_file()]


@pytest.mark.parametrize("target", ["toy", "--core"])
def test_explicit_fetch_checks_bytes_even_with_a_cached_hash(server, monkeypatch, target):
    reg = _core_reg(server)
    monkeypatch.setattr(models, "load", lambda: reg)
    p = models.fetch("toy")
    monkeypatch.setattr(models, "digest", lambda _: reg[0]["files"][0]["sha256"])
    p.write_bytes(b"x" * len(BLOB))
    assert main(["models", "fetch", target]) == 0
    assert p.read_bytes() == BLOB


def test_the_whole_set_must_fit_before_the_first_file(server, monkeypatch):
    reg = _reg(server, core_set=True) + [{**_reg(server, core_set=True)[0], "id": "two"}]
    monkeypatch.setattr(copies, "disk_room", lambda _: (len(BLOB), 0))
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: pytest.fail("no room"))
    with pytest.raises(RushesError, match="40.*kB") as err:
        models.fetch_core(registry=reg)
    assert "20" in str(err.value) and readiness.disk_full(err.value)


def test_freeing_the_requested_space_is_enough_even_below_the_reserve(monkeypatch):
    monkeypatch.setattr(copies, "disk_room", lambda _: (80_000_000, 100_000_000))
    with pytest.raises(RushesError, match="30.0 MB"):
        models._room(10_000_000)
    models._room(20_000)
    monkeypatch.setattr(copies, "disk_room", lambda _: (110_000_000, 100_000_000))
    models._room(10_000_000)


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
    assert fa["fix"] == 'pip install "rushes[align]" && rushes models fetch --core'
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
