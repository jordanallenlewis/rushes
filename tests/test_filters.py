"""The graphics filters of the desktop app, against a small server of its own: no real PyTorch, no network."""

import hashlib
import http.server
import io
import json
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import filters, models, readiness, util

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
FAKE = f"torch_{filters.ID}_fake"  # the fake wheel's module: nothing of a real PyTorch is touched


def wheel(files: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return out.getvalue()


@pytest.fixture
def app(tmp_path, monkeypatch):
    """An engine of the desktop app, and a server with the two files of its list."""
    files = {
        "/torch.whl": wheel(
            {"torch/__init__.py": "raise ImportError('broken card')", "torch/include/x.h": "x", "torch/a.lib": "x"}
        ),
        "/small.whl": wheel({f"{FAKE}.py": "HERE = 1", "data.txt": "y" * 5000}),
    }
    asked: list[tuple[str, str | None]] = []
    cut: dict[str, int] = {}  # path -> the connection drops after so many bytes, once
    gone: set[str] = set()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            span = self.headers.get("range")
            asked.append((self.path, span))
            if self.path in gone:
                self.send_error(404)
                return
            body = files[self.path]
            start = int(span[6:-1]) if span else 0
            self.send_response(206 if span else 200)
            self.send_header("content-length", str(len(body) - start))
            self.end_headers()
            self.wfile.write(body[start : cut.pop(self.path, None)])

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    rows = [
        {"name": p[1:-4], "url": base + p, "sha256": hashlib.sha256(b).hexdigest(), "size": len(b), "unpacked": 6000}
        for p, b in files.items()
    ]
    abi = f"{sys.version_info[0]}.{sys.version_info[1]}"
    doc = {"version": "9.9.0", "python": abi, "systems": {"linux-x86_64": rows, "windows-amd64": rows, "macos-arm64": rows}}
    engine = tmp_path / "app" / "engines" / "0.4.0"
    engine.mkdir(parents=True)
    (engine / "rushes-engine.json").write_text("sha\ncpu\n")
    monkeypatch.setattr(sys, "prefix", str(engine))
    monkeypatch.setattr(sys, "path", list(sys.path))
    if "torch" in sys.modules:
        monkeypatch.setitem(sys.modules, "torch", sys.modules["torch"])
    else:
        monkeypatch.setitem(sys.modules, "torch", None)
        del sys.modules["torch"]
    monkeypatch.setattr(filters, "_module", None)
    monkeypatch.setattr(filters, "pins", lambda: doc)
    monkeypatch.setattr(filters, "_system", lambda: ("linux-x86_64", "nvidia"))
    monkeypatch.setattr(filters, "_old_driver", lambda: False)
    monkeypatch.setattr(filters, "works", lambda root: True)
    monkeypatch.setattr(util, "DOWNLOAD_WAITS_S", (0.0,))
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    monkeypatch.setenv("RUSHES_MANAGED", "1")
    monkeypatch.setattr(readiness, "probe", lambda: ({"bokeh/torch": ["cpu"]}, {"nvidia": {}}, {}))
    monkeypatch.setattr(readiness, "installed", lambda m: filters.ready() is not None if m == "torch" else True)
    yield SimpleNamespace(files=files, asked=asked, cut=cut, gone=gone, doc=doc, engine=engine, rows=rows)
    server.shutdown()
    server.server_close()
    sys.modules.pop(FAKE, None)


def quiet(*a):
    pass


def finish(parts):
    end = time.monotonic() + 20
    while parts.job["state"] == "downloading" and time.monotonic() < end:
        time.sleep(0.01)
    return parts.job


def test_the_app_adds_them_where_its_engine_finds_them(app):
    parts = readiness.Preparation()
    part = next(p for p in parts.report()["parts"] if p["id"] == filters.ID)
    assert part["download"] and part["finish"] and part["size"] == sum(r["size"] for r in app.rows)
    assert "BSD-3-Clause" in part["licence"] and "NVIDIA" in part["licence"]
    parts.request([filters.ID])
    assert finish(parts)["state"] == "done", parts.job
    assert parts.job["done"] == parts.job["total"]
    root = filters.ready()
    assert root == app.engine.parent.parent / "graphics-filters" / f"9.9.0-{filters._abi()}"
    assert sys.path[-1] == str(root)
    assert __import__(FAKE).HERE == 1
    names = {p.name for p in root.rglob("*")}
    assert not names & {"x.h", "a.lib"} and not any(n.endswith((".whl", ".part", ".sha256")) for n in names)
    report = parts.report()
    assert filters.ID not in {p["id"] for p in report["parts"]}
    assert report["added"][0]["id"] == filters.ID


def test_a_dropped_connection_goes_on_where_it_stopped(app):
    app.cut["/torch.whl"] = 100
    filters.install(quiet)
    assert [a for a in app.asked if a[0] == "/torch.whl"] == [("/torch.whl", None), ("/torch.whl", "bytes=100-")]
    assert filters.ready()


def test_trying_again_keeps_the_files_that_arrived(app):
    app.gone.add("/small.whl")
    parts = readiness.Preparation()
    parts.request([filters.ID])
    job = finish(parts)
    assert job["state"] == "failed" and "kept" in job["message"]
    assert filters.ready() is None and str(filters.folder()) not in sys.path
    app.gone.clear()
    app.asked.clear()
    parts.request([filters.ID])
    assert finish(parts)["state"] == "done"
    assert app.asked == [("/small.whl", None)]


def test_a_broken_download_is_never_used(app):
    app.rows[1]["sha256"] = "0" * 64
    parts = readiness.Preparation()
    parts.request([filters.ID])
    assert finish(parts)["state"] == "failed"
    assert filters.ready() is None
    assert not list(filters.folder().glob("*.whl*"))
    filters.sync()
    assert str(filters.folder()) not in sys.path


def test_a_stopped_download_leaves_nothing(app, monkeypatch):
    parts, unpack = readiness.Preparation(), filters._unpack

    def stopped_in_the_middle(*a):
        parts.cancel()
        unpack(*a)

    monkeypatch.setattr(filters, "_unpack", stopped_in_the_middle)
    parts.request([filters.ID])
    job = finish(parts)
    assert (job["state"], job["message"]) == ("failed", "Download cancelled.")
    assert not filters.folder().exists()


def test_no_room_and_no_network_are_said(app, monkeypatch):
    monkeypatch.setattr(filters, "room", lambda: 10)
    parts = readiness.Preparation()
    with pytest.raises(ValueError, match="free disk space"):
        parts.request([filters.ID])
    monkeypatch.setattr(filters, "room", lambda: 10**12)
    app.rows[0]["url"] = "http://127.0.0.1:9/torch.whl"  # nothing listens
    parts.request([filters.ID])
    assert "interrupted" in finish(parts)["message"]
    assert filters.ready() is None


def test_a_card_that_cannot_run_them_gets_them_removed(app, monkeypatch):
    monkeypatch.setattr(filters, "works", WORKS)
    parts = readiness.Preparation()
    parts.request([filters.ID])
    job = finish(parts)  # the fake torch raises on import, in a process of its own
    assert job["state"] == "failed" and job["message"] == filters.UNUSABLE
    assert not filters.folder().exists()


WORKS = filters.works


def test_an_app_update_keeps_them(app, monkeypatch):
    filters.install(quiet)
    old = filters.ready()
    new = app.engine.parent / "0.5.0"
    new.mkdir()
    (new / "rushes-engine.json").write_text("sha\ncpu\n")
    monkeypatch.setattr(sys, "prefix", str(new))
    assert filters.ready() == old
    app.doc["version"] = "10.0.0"  # the new app names a newer PyTorch: the old one goes on until it is replaced
    assert filters.ready() == old
    filters.tidy()
    assert old.is_dir()


def test_they_can_be_removed_and_added_again(app):
    parts = readiness.Preparation()
    filters.install(quiet)
    parts.remove()
    assert filters.ready() is None and not filters.folder().exists()
    assert not any("graphics-filters" in p for p in sys.path)
    assert sys.modules["torch"] is None  # nothing starts to use what this process has loaded
    filters.install(quiet)
    assert sys.modules.get("torch", 1) is not None


def test_tidy_deletes_what_nobody_needs(app, monkeypatch):
    base = app.engine.parent.parent / "graphics-filters"
    for name, state in (("1.0.0-cp313", "removed"), ("2.0.0-cp27", "partial")):
        (base / name).mkdir(parents=True)
        (base / name / "state.json").write_text(json.dumps({"state": state}))
    filters.folder().mkdir()
    filters._write(filters.folder(), "partial", [])
    filters.tidy()
    assert [p.name for p in base.iterdir()] == [filters.folder().name]  # an interrupted download may go on
    later = time.time() + filters.KEPT_S + 60
    monkeypatch.setattr(time, "time", lambda: later)
    filters.tidy()
    assert not list(base.iterdir())


@pytest.mark.parametrize(
    ("system", "vendors", "says"),
    [
        (("linux-x86_64", "nvidia"), {"amd"}, "NVIDIA card, or a Mac"),
        (("macos-arm64", "apple"), {"apple"}, ""),
        (("windows-amd64", "nvidia"), {"nvidia", "intel"}, ""),
        (("", ""), {"apple"}, "Apple silicon"),
    ],
)
def test_who_is_offered_them(app, monkeypatch, system, vendors, says):
    monkeypatch.setattr(filters, "_system", lambda: system)
    said = filters.refusal(vendors)
    assert (says in said) if says else said == ""
    part = readiness.filters_part(vendors, True)
    assert part["download"] is (not says) and part["finish"] is (not says)
    assert ("NVIDIA" in part["licence"]) is (not says and "nvidia" in vendors)


def test_an_old_driver_and_another_engine_are_told_apart(app, monkeypatch):
    monkeypatch.setattr(filters, "_old_driver", lambda: True)
    assert "newer NVIDIA driver" in filters.refusal({"nvidia"})
    monkeypatch.setattr(sys, "prefix", str(app.engine.parent.parent))
    assert "pip install" in filters.refusal({"nvidia"})
    assert filters.home() is None and filters.ready() is None


def test_a_paired_computer_reads_of_them_and_cannot_start_them(app):
    there = readiness.inventory(False)
    part = next(p for p in there["parts"] if p["id"] == filters.ID)
    assert not part["download"] and part["finish"]
    here = readiness.remote_report(json.loads(json.dumps(there)))
    mine = next(p for p in here["parts"] if p["id"] == filters.ID)
    assert mine["size"] == part["size"] and "Add graphics filters" in mine["fix"] and not mine["download"]
    parts = readiness.Preparation(SimpleNamespace())
    with pytest.raises(ValueError, match="itself"):
        parts.request([filters.ID], "pair")


def test_setup_names_only_what_can_be_finished(app, monkeypatch):
    monkeypatch.setattr(readiness, "probe", lambda: ({}, {"amd": {}}, {}))
    monkeypatch.setattr(filters, "_system", lambda: ("windows-amd64", "nvidia"))
    monkeypatch.setattr(readiness, "speech_cached", lambda: False)
    parts = {p["id"]: p for p in readiness.inventory(True)["parts"]}
    assert parts["faster-whisper"]["finish"] is False  # it comes by itself with the first transcription
    assert parts[filters.ID]["finish"] is False


def test_a_previous_engine_cannot_remove_filters(app, monkeypatch):
    filters.install(quiet)
    monkeypatch.delenv("RUSHES_MANAGED")
    assert "added" not in readiness.inventory(True)
    with pytest.raises(ValueError, match="current desktop engine"):
        readiness.Preparation().remove()
    assert filters.ready() is not None


def test_the_studio_adds_stops_and_removes_them(app, tmp_path):
    from .test_serve_api import AUTH, make_client

    client, path = make_client(tmp_path), "/api/workers/local/readiness"
    assert client.post(path, json={"stop": True}, headers=AUTH).status_code == 200
    assert client.post(path, json={"remove": "birefnet"}, headers=AUTH).status_code == 400
    assert client.post("/api/workers/other/readiness", json={"remove": filters.ID}, headers=AUTH).status_code == 400
    filters.install(quiet)
    got = client.post(path, json={"remove": filters.ID}, headers=AUTH)
    assert got.status_code == 200 and "added" not in got.json()["data"]
    assert filters.ready() is None


def test_the_list_is_the_one_of_the_lock_file():
    pytest.importorskip("packaging")
    import graphics_filters

    root = Path(__file__).resolve().parents[1]
    if subprocess.run(["git", "diff", "--quiet", "--", "uv.lock"], cwd=root, capture_output=True, check=False).returncode == 1:
        pytest.skip("uv.lock was resolved anew here (fresh-install.yml): the app is built from the committed one")
    doc = json.loads(graphics_filters.OUT.read_text(encoding="utf-8"))
    assert graphics_filters.problems(doc) == [], "run: uv run python scripts/graphics_filters.py"
    for wheels in doc["systems"].values():
        assert wheels[0]["name"] == "torch"
        assert all(w["url"].startswith("https://") and w["size"] > 0 and w["unpacked"] > 0 for w in wheels)


def test_a_pause_for_another_part_does_not_fetch_them_twice(app, monkeypatch):
    """Hardware asks for the filters and the face models in one request. With the filters added, little space is left."""
    import errno

    parts, room, tries = readiness.Preparation(), [10**9], []
    monkeypatch.setattr(readiness, "PAUSE_S", (0.02,))
    monkeypatch.setattr(filters, "room", lambda: room[0])
    face = "mediapipe-face-landmarker"
    both = [{"id": i, "download": True, "size": 5, "name": i, "licence": "MIT"} for i in (filters.ID, face)]
    monkeypatch.setattr(readiness, "inventory", lambda local: {"parts": both})

    def fetch(mid, progress):
        tries.append(mid)
        room[0] = 0  # far less than the filters would need once more
        if len(tries) == 1:
            raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(models, "fetch", fetch)
    parts.request([filters.ID, face])
    for _ in range(500):
        if parts.job["state"] in ("done", "failed"):
            break
        time.sleep(0.01)
    assert parts.job["state"] == "done" and tries == [face, face] and filters.ready() is not None
    assert len(app.asked) == 2, "each file once"


def test_checked_filters_wait_for_an_idle_studio(app):
    from rushes.serve.going import Going

    going = Going()
    jobs = [1]
    going.sources.append(("device", lambda: jobs[0]))
    parts = readiness.Preparation(activate_if_idle=going.activate_if_idle)
    parts.request([filters.ID])
    assert finish(parts)["state"] == "paused"
    assert parts.downloading()  # switching engines now would lose the pending activation
    assert filters.ready() is None
    with going.taking("POST", "/api/run") as taken:
        assert taken
        jobs[0] = 0
        assert not going.activate_if_idle(lambda: pytest.fail("a new edit just started"))
    parts.wake.set()
    end = time.monotonic() + 5
    while parts.snapshot()["state"] != "done" and time.monotonic() < end:
        time.sleep(0.02)
    assert filters.ready() and len(app.asked) == 2
    entered = []
    assert going.activate_if_idle(lambda: entered.append(going.enter("edit")))
    assert entered == [False] and not going.closed
