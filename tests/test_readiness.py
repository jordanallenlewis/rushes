"""Preparation never needs a real model or a listening socket."""

import hashlib
import io
import json
import secrets
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import lan, models, readiness, worker, workers

MODEL = "birefnet-general-lite"


@pytest.fixture
def parts(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(readiness, "installed", lambda module: False)
    monkeypatch.setattr(readiness, "probe", lambda: ({"matte/birefnet": ["cuda"]}, {"nvidia"}, {}))
    monkeypatch.setattr(readiness, "available", lambda: 10**10)
    return readiness.Preparation()


def finish(parts):
    for _ in range(200):
        if parts.job["state"] != "downloading":
            return parts.job
        time.sleep(0.01)
    pytest.fail("download did not finish")


def test_report(parts):
    report = parts.report()
    assert report["tasks"][0]["state"] == "missing"
    model = next(p for p in report["parts"] if p["id"] == MODEL)
    assert model["size"] == 224005088 and model["licence"] == "MIT"
    assert any(p["id"] == "faster-whisper" and not p["download"] for p in report["parts"])


@pytest.mark.parametrize("ids", [[], ["unknown"], ["https://192.0.2.1"], ["../file"], ["pytorch"], [MODEL, MODEL], [{}]])
def test_only_known_models(parts, ids):
    with pytest.raises(ValueError):
        parts.request(ids)


def test_disk_and_hash(parts, monkeypatch):
    monkeypatch.setattr(readiness, "available", lambda: 0)
    with pytest.raises(ValueError, match="space"):
        parts.request([MODEL])
    monkeypatch.setattr(readiness, "available", lambda: 10**10)
    reg = models.load()
    next(m for m in reg if m["id"] == MODEL)["files"][0]["size"] = 3
    monkeypatch.setattr(models, "load", lambda: reg)
    monkeypatch.setattr(
        models.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(b"bad"))
    )
    parts.request([MODEL])
    assert finish(parts)["state"] == "failed"
    assert not any(models.models_dir().rglob("*.sha256"))


def test_two_workers(parts, tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "private", lambda addr: addr == "192.0.2.2")
    monkeypatch.setattr(worker, "_SharedServer", lambda addr, handler: SimpleNamespace(handler=handler, trust=Mock()))
    fetch = Mock()
    monkeypatch.setattr(models, "fetch", fetch)
    servers = []
    for i in range(2):
        root = tmp_path / str(i)
        pairing = lan.Pairing(root / "pairs.json", "")
        token = secrets.token_hex()
        pairing._save([{"id": "paired", "token_sha256": hashlib.sha256(token.encode()).hexdigest()}])
        w = worker.Worker(token=secrets.token_hex(), root=root, pairing=pairing, lan_only=True)
        handler = worker.make_server(w, "", 0).handler
        servers.append((w, handler, token))

    def post(i, body, credential=None):
        w, handler, token = servers[i]
        h = handler.__new__(handler)
        data = json.dumps(body).encode()
        h.path, h.command, h.client_address = "/v1/prepare", "POST", ("192.0.2.2", 0)
        h.connection, h.rfile, h._json = Mock(), io.BytesIO(data), Mock()
        h.headers = {"Content-Length": str(len(data)), "Authorization": "Bearer " + (credential or token)}
        if body is None:
            h.command, h.path = "GET", "/v1/readiness"
            h.do_GET()
        else:
            h.do_POST()
        return h._json.call_args.args

    try:
        w, _, token = servers[0]
        body = {"ids": [MODEL]}
        assert post(0, None)[0] == 200
        assert post(1, None, token)[0] == 401
        assert post(1, body, token)[0] == 401
        assert post(0, body, w.token)[0] == 403
        assert post(0, dict(body, url="x"))[0] == 400
        status, result = post(0, body)
        assert status == 200 and result["job"]["state"] == "waiting"
        assert post(0, body)[0] == 429
        fetch.assert_not_called()
        assert "key" not in result["job"]
        w.preparation.decide(w.preparation.snapshot()["key"], False)
        fetch.assert_not_called()
        second = servers[1][0]
        second.preparation.automatic = True
        assert post(1, body)[0] == 200
        assert finish(second.preparation)["state"] == "done"
        fetch.assert_called_once()
        w.pairing.remove("paired")
        assert post(0, body)[0] == 401
    finally:
        for w, _, _ in servers:
            w.close()


def test_disconnect(parts, monkeypatch):
    monkeypatch.setattr(workers, "find", lambda _: {"url": "https://192.0.2.1", "pin": "p", "token": "t"})
    monkeypatch.setattr(workers, "_checked", lambda url: [url])
    monkeypatch.setattr(workers, "_post", Mock(side_effect=workers.PairError("offline")))
    assert "offline" in readiness.check("one", parts)["message"].lower()


def test_cli(parts, monkeypatch, capsys):
    from rushes import cli

    monkeypatch.setattr("sys.stdin", io.StringIO("n\n" * 10))
    for action in ("check", "prepare"):
        assert cli.main(["worker", action, "local", "--json"]) == 0
        data = json.loads(capsys.readouterr().out)["data"]
        assert data["computers"]["local"]["tasks"][0]["state"] == "missing"


def test_studio(parts, tmp_path, monkeypatch):
    from .test_serve_api import AUTH, make_client

    client = make_client(tmp_path)
    path = "/api/workers/local/readiness"
    assert client.get(path, headers=AUTH).json()["data"]["tasks"]
    assert client.post(path, json={"ids": ["not-known"]}, headers=AUTH).status_code == 400
    assert client.post(path, json={"ids": [MODEL], "url": "x"}, headers=AUTH).status_code == 400
    assert client.post("/api/sharing/preparation", json={"automatic": True}, headers=AUTH).status_code == 400
    other = make_client(tmp_path, client=("192.0.2.2", 5000))
    assert other.post("/api/sharing/preparation", json={"automatic": True}, headers=AUTH).status_code == 403
    assert other.post(path, json={"ids": [MODEL]}, headers=AUTH).status_code == 403


def test_only_offered_models_with_permissive_licences(parts, monkeypatch):
    reg = models.load()
    next(m for m in reg if m["id"] == MODEL)["tier"] = "plugin"
    monkeypatch.setattr(models, "load", lambda: reg)
    with pytest.raises(ValueError, match="restricted"):
        parts.request([MODEL])
    with pytest.raises(ValueError, match="missing"):
        parts.request(["yunet"])


def test_owner_and_busy(parts, monkeypatch):
    import threading

    pairing = SimpleNamespace(pairs=lambda: [{"id": "one"}])
    w = SimpleNamespace(pairing=pairing, _closed=False, active={}, running=1, busy_check=lambda: "")
    parts.worker = w
    with pytest.raises(ValueError, match="job"):
        parts.request([MODEL], "one")
    parts.last.clear()
    w.running = 0
    job = parts.request([MODEL], "one")
    with pytest.raises(ValueError):
        parts.decide("stale", True)
    entered, proceed = threading.Event(), threading.Event()

    def fetch(mid, progress):
        progress(mid, "file", 7, 20)
        entered.set()
        assert proceed.wait(5)
        progress(mid, "file", 20, 20)

    monkeypatch.setattr(models, "fetch", fetch)
    parts.decide(job["key"], True)
    assert entered.wait(5)
    assert parts.report("one")["job"]["done"] == 7
    assert "job" not in parts.report("other")
    with pytest.raises(ValueError, match="progress"):
        parts.request([MODEL], "other")
    parts.cancel("one")
    proceed.set()
    assert finish(parts)["message"] == "Download cancelled."


def test_studio_owner(parts, tmp_path, monkeypatch):
    from .test_serve_api import AUTH, make_client

    pairs = lambda: [{"id": "one"}]
    fake = SimpleNamespace(
        worker=SimpleNamespace(preparation=parts),
        pairing=SimpleNamespace(current=lambda: None, asks=list, on_pair=None),
        server=SimpleNamespace(server_address=("192.0.2.1", 8792)),
        pairs=pairs,
        jobs=lambda: 0,
        url="https://192.0.2.1",
    )
    monkeypatch.setattr(lan, "require_pairing", lambda: None)  # nothing is paired here, so the lan extra is not needed
    monkeypatch.setattr(worker.Sharing, "start", lambda **kw: fake)
    client = make_client(tmp_path, share_host="127.0.0.1")

    def post(body):
        return client.post("/api/sharing/preparation", headers=AUTH, json=body)

    assert not client.post("/api/sharing", headers=AUTH, json={"on": True}).json()["data"]["automatic"]
    job = parts.request([MODEL], "one")
    assert post({"key": job["key"], "allow": False}).json()["data"]["preparation"]["state"] == "declined"
    assert post({"key": job["key"], "allow": True}).status_code == 400
    assert post({"automatic": True}).json()["data"]["automatic"]
    assert not post({"automatic": False}).json()["data"]["automatic"]
    assert post({"automatic": "yes"}).status_code == 400


def test_pinned_request_and_versions(parts, monkeypatch):
    import urllib.error

    entry = {"url": "https://192.0.2.1", "pin": "p", "token": "t"}
    monkeypatch.setattr(workers, "find", lambda _: entry)
    monkeypatch.setattr(workers, "_checked", lambda url: [url])
    post = Mock(return_value=readiness.inventory(False))
    monkeypatch.setattr(workers, "_post", post)
    readiness.check("one", parts, [MODEL])
    post.assert_called_with(entry["url"], "/v1/prepare", {"ids": [MODEL]}, "p", "t", method="POST")
    post.return_value = {"version": "0.0.1", "method": "package"}
    assert ".deb" in readiness.check("one", parts)["step"]
    post.return_value = {"version": "99.0"}
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    monkeypatch.setenv("RUSHES_UPDATE_METHOD", "menu")
    assert readiness.check("one", parts)["can_update"]
    post.side_effect = workers.PairError("old")
    post.side_effect.__cause__ = urllib.error.HTTPError(entry["url"], 404, "", {}, None)
    assert "Update Rushes there" in readiness.check("one", parts)["message"]


def test_processor_and_memory(parts, monkeypatch):
    monkeypatch.setattr(readiness, "probe", lambda: ({"matte_finish/tiles": ["cpu"]}, set(), {}))
    report = readiness.inventory(False)
    assert [t["id"] for t in report["tasks"] if t["state"] == "ready"] == ["matte_finish/tiles"]
    assert report["parts"] == []
    monkeypatch.setattr(readiness, "probe", lambda: ({"matte/birefnet": ["cuda"]}, {"nvidia"}, {"cuda": 16}))
    assert readiness.inventory(False)["tasks"][0]["missing"] == ["onnxruntime", "birefnet-portrait"]


def test_verified_download_refreshes_the_report(parts, monkeypatch):
    content = b"tiny fixture"
    reg = models.load()
    entry = next(m for m in reg if m["id"] == MODEL)
    entry["files"][0].update(size=len(content), sha256=hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(models, "load", lambda: reg)
    monkeypatch.setattr(readiness, "installed", lambda module: module == "onnxruntime")

    class Response(io.BytesIO):
        status, headers = 200, {"content-length": str(len(content))}

    monkeypatch.setattr(
        models.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=lambda *a, **kw: Response(content))
    )
    parts.request([MODEL])
    assert finish(parts)["state"] == "done"
    report = parts.report()
    assert report["job"]["done"] == len(content)
    assert report["tasks"][0]["state"] == "ready"
    assert MODEL not in {p["id"] for p in report["parts"]}
    with pytest.raises(ValueError, match="missing"):
        parts.request([MODEL])


def test_no_room_for_a_download_is_said_as_such(parts, monkeypatch):
    monkeypatch.setattr(models.shutil, "disk_usage", lambda p: SimpleNamespace(free=0))
    parts.request([MODEL])
    job = finish(parts)
    assert job["state"] == "failed" and "Not enough disk space" in str(job)


def test_expiry_and_poll_limit(parts):
    parts.request([MODEL], "one")
    parts.expires = 0
    assert parts.poll("one")["job"]["state"] == "failed"
    parts.reads["one"] = (time.monotonic(), 24)
    with pytest.raises(TimeoutError):
        parts.poll("one")


def test_probe_and_nvidia_instructions(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path))
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    monkeypatch.setenv("RUSHES_GRAPHICS_MB", "2000")
    monkeypatch.setattr(readiness.hardware, "detect", lambda: {"gpus": {"nvidia": {}}, "ffmpeg": {"present": True}})
    original = worker.worker_engines

    def engines(ids):
        return {} if len(ids) > 1 else original(ids)

    monkeypatch.setattr(worker, "worker_engines", engines)
    monkeypatch.setattr(readiness, "installed", lambda name: False)
    readiness._probe.cache_clear()
    try:
        report = readiness.inventory(False)
        part = next(p for p in report["parts"] if p["id"] == readiness.NVIDIA)
        assert not part["download"] and "NVIDIA" in part["licence"]
        assert part["size"] == 2_000_000_000 and "review the licence" in part["fix"]
    finally:
        readiness._probe.cache_clear()


def test_the_desktop_app_does_not_promise_a_part_it_leaves_out(monkeypatch):
    fix = readiness.manual("pytorch", "menu", 0)["fix"]
    assert "leaves this part out" in fix and "newer" not in fix


def test_word_timing_is_only_in_this_computers_own_list(parts, monkeypatch):
    monkeypatch.setattr(readiness, "installed", lambda module: True)
    here = readiness.inventory(True)
    task = next(t for t in here["tasks"] if t["id"] == readiness.ALIGN)
    assert task["missing"] == ["wav2vec2-base-960h-onnx"]
    part = next(p for p in here["parts"] if p["id"] == task["missing"][0])
    assert part["download"] and part["name"] == "Word timing" and part["licence"] == "Apache-2.0"
    assert readiness.ALIGN not in {t["id"] for t in readiness.inventory(False)["tasks"]}
