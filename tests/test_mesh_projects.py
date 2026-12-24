"""One pool of projects for a device mesh (ADR 0027): real studios in processes of their own, each with its own settings,
projects, certificate and address, paired over TLS on loopback. The page is this test."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import http.client
import json
import os
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

for needed in ("starlette", "httpx", "uvicorn", "cryptography", "spake2", "websockets"):
    pytest.importorskip(needed)

import httpx  # noqa: E402

from rushes import lan  # noqa: E402
from rushes.serve import mesh_holder  # noqa: E402

HERE = Path(__file__).resolve().parent
TOKEN = "studio-token-0123456789-{}"
CLIP = bytes(range(256)) * 4 * 1024 * 10  # 10 MB: three pieces
SAY = """import json, os, sys, time
from pathlib import Path
take, prof = Path(sys.argv[2]), sys.argv[4]
work = take / "_rushes" / prof / "work"
work.mkdir(parents=True, exist_ok=True)
with open(work / "events.ndjson", "w") as f:
    for n in range(400):
        f.write(json.dumps({"type": "run_start" if n == 0 else "progress", "seq": n, "run": "r", "note": str(take),
                            "hosted": os.environ.get("RUSHES_HOSTED_AI", "on")}) + "\\n")
        f.flush()
        time.sleep(0.05)
"""


class Studio:
    """One device."""

    n = 60

    def __init__(self, base: Path, name: str, **given):  # noqa: ANN003
        Studio.n += 1
        self.name, self.home = name, base / name.replace(" ", "-")
        self.root = self.home / "Videos"
        self.root.mkdir(parents=True)
        (self.home / "say.py").write_text(SAY)
        self.token = TOKEN.format(Studio.n)
        self.given = {"name": name, "root": str(self.root), "token": self.token, "share_host": f"127.0.0.{Studio.n}", **given}
        self.proc: subprocess.Popen | None = None

    def start(self, **more) -> Studio:  # noqa: ANN003
        self.given |= more
        env = {k: v for k, v in os.environ.items() if not k.startswith(("RUSHES_", "XDG_"))}
        env |= {
            "HOME": str(self.home),
            "RUSHES_SETTINGS": str(self.home / "config" / "settings.toml"),
            "RUSHES_CONFIG_DIR": str(self.home / "config"),
            "RUSHES_CACHE": str(self.home / "cache"),
            "RUSHES_MODELS": str(self.home / "models"),
            "RUSHES_WORKER_ISOLATE": "0",
            "RUSHES_LLM_DETECT": "0",
        }
        self.err = open(self.home / "err.txt", "ab")  # noqa: SIM115
        args = [sys.executable, str(HERE / "mesh_studio.py"), json.dumps(self.given | {"say": str(self.home / "say.py")})]
        self.proc = subprocess.Popen(args, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err)
        line = self.proc.stdout.readline()
        assert line, self.said()
        self.port = json.loads(line)["port"]
        self.given["port"] = self.port
        self.http = httpx.Client(
            base_url=f"http://127.0.0.1:{self.port}",
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=60,
            trust_env=False,
        )
        for _ in range(200):
            with contextlib.suppress(httpx.TransportError):
                if self.http.get("/api/runs").status_code == 200:
                    return self
            time.sleep(0.05)
        raise AssertionError(self.said())

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.stdin.close()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.http.close()
            self.err.close()
            self.proc = None

    def said(self) -> str:
        return (self.home / "err.txt").read_text(errors="replace")

    def get(self, path: str, status: int = 200, **kw):  # noqa: ANN003, ANN201
        r = self.http.get(path, **kw)
        assert r.status_code == status, (path, r.status_code, r.text[:500])
        return r.json()["data"]

    def post(self, path: str, body: dict | None = None, status: int = 200, **kw):  # noqa: ANN003, ANN201
        r = self.http.post(path, json=body or {}, **kw)
        assert r.status_code == status, (path, r.status_code, r.text[:500])
        return r.json()["data"]

    def share(self) -> None:
        got = self.post("/api/sharing", {"on": True})
        assert got["on"], got
        self.given |= {"share_port": int(got["address"].rsplit(":", 1)[1]), "share_again": True}
        self.address = got["address"]

    def pair(self, other: Studio) -> None:
        """This owner types the code the other device shows."""
        code = other.post("/api/sharing/code")["code"]
        got = self.post("/api/workers", {"address": other.address, "code": code, "share": True})
        assert got["pair"]["both"], got
        self.share()

    def grant(self, name: str) -> dict:
        return next(p for p in self.get("/api/sharing")["pairs"] if p["name"] == name)

    def says(self, name: str, **body: bool) -> None:
        self.post(f"/api/sharing/pairs/{self.grant(name)['id']}/projects", body)

    def sees(self, name: str, want: Callable[[dict], bool] = lambda d: d["state"] != "checking", within: float = 25) -> dict:
        end = time.monotonic() + within
        while time.monotonic() < end:
            d = next((d for d in self.get("/api/mesh")["devices"] if d["name"] == name), None)
            if d and want(d):
                return d
            time.sleep(0.1)
        raise AssertionError((d, self.said()))

    @property
    def files(self) -> Path:
        return self.home / "config" / "worker"


def project(studio: Studio, name: str, clip: bytes = CLIP, profile: str = "talking-head") -> Path:
    t = studio.root / name
    run = t / "_rushes" / profile
    (run / "work").mkdir(parents=True)
    (run / "out").mkdir()
    (t / "take.mp4").write_bytes(b"\0" * 1000)
    (run / "out" / "master.mp4").write_bytes(clip)
    return t


@pytest.fixture(scope="module")
def two(tmp_path_factory):
    """``(holder, member, device id)``: paired, open to each other's projects, both owners said it is their own."""
    base = tmp_path_factory.mktemp("two")
    pc, book = Studio(base, "Studio PC").start(), Studio(base, "Notebook").start()
    try:
        pc.share()
        book.pair(pc)
        pc.says("Notebook", own=True, allow=True)
        book.says("Studio PC", own=True, allow=True)
        for n in ("demo", "My talk", "private"):
            project(pc, n)
        project(book, "demo", b"the notebook's own")
        did = book.sees("Studio PC", lambda d: d["state"] == "ready")["device"]
        yield pc, book, f"/mesh/{did}"
    finally:
        book.stop()
        pc.stop()


@pytest.fixture
def fresh(tmp_path):
    """Studios of one test, stopped after it."""
    made: list[Studio] = []

    def make(name: str, **kw) -> Studio:  # noqa: ANN003
        made.append(Studio(tmp_path, name, **kw).start())
        return made[-1]

    yield make
    for s in made:
        s.stop()


# ------------------------------------------------------------------------------------------------ permission
def test_a_pair_never_opens_projects_by_itself(fresh):
    pc, book = fresh("Studio PC"), fresh("Notebook")
    project(pc, "demo")
    pc.share()
    book.pair(pc)
    row = pc.grant("Notebook")
    assert row["projects"] is None and row["own"] is None  # not asked yet, which is no
    assert [a["name"] for a in pc.get("/api/mesh")["ask"]] == ["Notebook"]  # asked by this device, of its own owner
    d = book.sees("Studio PC")
    assert d["state"] == "not_allowed" and d["takes"] == [] and d["capabilities"] == {}
    r = book.http.get(f"/mesh/{d['device']}/api/takes")
    assert r.status_code == 403 and r.json()["data"]["code"] == "not_allowed" and "demo" not in r.text
    # what the other owner says on their own device opens nothing here
    book.says("Studio PC", own=True, allow=True)
    assert book.http.get(f"/mesh/{d['device']}/api/takes").status_code == 403
    for bad in ({}, {"allow": "yes"}, {"allow": True, "x": 1}):
        assert pc.http.post(f"/api/sharing/pairs/{row['id']}/projects", json=bad).status_code == 400
    assert pc.http.post("/api/sharing/pairs/nobody/projects", json={"allow": True}).status_code == 404
    pc.says("Notebook", allow=False)
    assert pc.get("/api/mesh")["ask"] == []  # an answer is kept and not asked again
    pc.says("Notebook", allow=True)
    d = book.sees("Studio PC", lambda d: d["state"] == "ready")
    assert [t["take"] for t in d["takes"]] == ["demo"] and d["level"] == "full"
    # the pair ends: the kept list goes too
    kept = book.files / "mesh-projects.json"
    book.get("/api/mesh")
    assert "demo" in kept.read_text() and (os.name == "nt" or kept.stat().st_mode & 0o777 == 0o600)
    book.post(f"/api/workers/{d['worker']}/remove")
    assert book.get("/api/mesh")["devices"] == [] and "demo" not in kept.read_text()
    assert book.http.get(f"/mesh/{d['device']}/api/takes").status_code == 404


def test_permission_is_read_every_time(fresh):
    """Taken back while a video plays and while events run: both end, and the kept list goes."""
    from websockets.sync.client import connect

    pc, book = fresh("Studio PC"), fresh("Notebook")
    project(pc, "demo", CLIP * 6)  # 60 MB: more than what sits in buffers on the way
    pc.share()
    book.pair(pc)
    pc.says("Notebook", allow=True)
    d = book.sees("Studio PC", lambda d: d["state"] == "ready")
    at = f"/mesh/{d['device']}"
    book.post(f"{at}/api/takes/demo/run", {"profile": "talking-head"}, 202)
    head = {"Authorization": f"Bearer {book.token}"}
    with connect(f"ws://127.0.0.1:{book.port}{at}/api/events/demo?profile=talking-head", additional_headers=head) as ws:
        assert json.loads(ws.recv(timeout=20))["type"] == "run_start"
        got = 0
        with book.http.stream("GET", f"{at}/media/demo/talking-head/master") as r:
            with pytest.raises(httpx.RemoteProtocolError):
                for part in r.iter_bytes(1 << 16):
                    if not got:
                        pc.says("Notebook", allow=False)
                    got += len(part)
        assert 0 < got < len(CLIP) * 6
        with pytest.raises(Exception) as gone:  # noqa: PT011 - the socket's own
            while True:
                ws.recv(timeout=20)
        assert ws.protocol.close_code == 4403, gone
    assert pc.get("/api/runs")[0]["state"] == "running"  # the run is the holder's: it goes on
    book.sees("Studio PC", lambda d: d["state"] == "not_allowed" and d["takes"] == [])
    book.get("/api/mesh")
    assert "demo" not in (book.files / "mesh-projects.json").read_text()


# ------------------------------------------------------------------------------------------------ one pool
def test_the_list_a_project_and_its_video(two):
    pc, book, at = two
    d = book.sees("Studio PC", lambda d: len(d["takes"]) == 3)
    assert [t["take"] for t in d["takes"]] == ["My talk", "demo", "private"]
    assert d["capabilities"]["storyboard"] and not d["capabilities"]["open_folder"] and not d["capabilities"]["hub"]
    assert d["hosted_ai"] is True
    # the same name on both devices stays two projects
    here, there = book.http.get("/media/demo/talking-head/master"), book.http.get(f"{at}/media/demo/talking-head/master")
    assert here.content == b"the notebook's own" and there.content == CLIP
    assert there.headers["content-type"] == "video/mp4" and there.headers["accept-ranges"] == "bytes"
    assert book.get(f"{at}/api/takes/My%20talk/status", params={"profile": "talking-head"})
    assert {f["name"] for f in book.get(f"{at}/api/takes/demo/files")["files"]} == {"take.mp4"}


@pytest.mark.parametrize(
    ("ask", "first", "last"),
    [
        ("bytes=0-", 0, len(CLIP) - 1),
        ("bytes=5-9", 5, 9),
        ("bytes=4194300-4194310", 4194300, 4194310),
        ("bytes=-7", len(CLIP) - 7, len(CLIP) - 1),
        (f"bytes=-{len(CLIP) * 2}", 0, len(CLIP) - 1),
        (f"bytes=9000000-{10**12}", 9000000, len(CLIP) - 1),
    ],
)
def test_parts_of_a_video(two, ask, first, last):
    _, book, at = two
    r = book.http.get(f"{at}/media/demo/talking-head/master", headers={"Range": ask})
    assert r.status_code == 206 and r.content == CLIP[first : last + 1]
    assert r.headers["content-range"] == f"bytes {first}-{last}/{len(CLIP)}"
    assert int(r.headers["content-length"]) == last - first + 1


def test_parts_that_are_none(two):
    _, book, at = two
    url = f"{at}/media/demo/talking-head/master"
    r = book.http.get(url, headers={"Range": f"bytes={len(CLIP)}-"})
    assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{len(CLIP)}"
    for odd in ("bytes=9-3", "bytes=0-1,5-6", "items=0-1", "bytes=a-b"):
        assert book.http.get(url, headers={"Range": odd}).content == CLIP
    whole = book.http.get(url, headers={"Range": "bytes=0-1"})
    assert book.http.get(url, headers={"Range": "bytes=0-1", "If-Range": whole.headers["etag"]}).content == CLIP[:2]
    assert book.http.get(url, headers={"Range": "bytes=0-1", "If-Range": '"old"'}).content == CLIP
    head = book.http.head(url)
    assert head.status_code == 200 and head.headers["content-length"] == str(len(CLIP)) and not head.content


def test_a_video_made_again_never_mixes_with_the_old_one(two):
    pc, book, at = two
    t = project(pc, "again", CLIP * 6)
    master = t / "_rushes" / "talking-head" / "out" / "master.mp4"
    got = bytearray()
    with book.http.stream("GET", f"{at}/media/again/talking-head/master") as r:
        with pytest.raises(httpx.RemoteProtocolError):
            for part in r.iter_bytes(1 << 16):
                if not got:
                    new = master.with_name("new.mp4")
                    new.write_bytes(b"N" * len(CLIP) * 6)
                    new.replace(master)
                got += part
    assert b"NNNN" not in got and got == (CLIP * 6)[: len(got)]


def test_changing_running_and_events(two):
    from websockets.sync.client import connect

    pc, book, at = two
    project(pc, "work")
    q = {"profile": "talking-head"}
    # a note from the notebook is on the PC; two devices at once never lose one without a word
    note = {"schema": "rushes.feedback/1", "decisions": [], "notes": [{"t": 1, "text": "from the notebook"}]}
    seen = pc.get("/api/takes/work/feedback", params=q)["rev"]
    book.post(f"{at}/api/takes/work/feedback", note, params={**q, "rev": seen})
    assert "from the notebook" in (pc.root / "work" / "feedback.json").read_text()
    r = pc.http.post("/api/takes/work/feedback", json=note, params={**q, "rev": seen})
    assert r.status_code == 409 and r.json()["data"]["code"] == "changed"
    book.post(f"{at}/api/takes/work/name", {"profile": "talking-head", "name": "Launch"})
    assert next(t for t in pc.get("/api/takes") if t["take"] == "work")["runs"][0]["name"] == "Launch"
    # a run started from the notebook runs on the PC, and its events come live
    run = book.post(f"{at}/api/takes/work/run", {"profile": "talking-head"}, 202)
    assert book.http.post(f"{at}/api/takes/work/run", json={"profile": "talking-head"}).status_code == 409
    assert [r["run_id"] for r in pc.get("/api/runs")][:1] == [run["run_id"]]
    head = {"Authorization": f"Bearer {book.token}"}
    with connect(f"ws://127.0.0.1:{book.port}{at}/api/events/work?profile=talking-head", additional_headers=head) as ws:
        got = [json.loads(ws.recv(timeout=20)) for _ in range(20)]
    assert [e["seq"] for e in got] == list(range(20)) and {e["hosted"] for e in got} == {"on"}
    assert {e["note"] for e in got} == {"work"}  # not the holder's folders
    ended = book.post(f"{at}/api/runs/{run['run_id']}/cancel")
    assert ended["run_id"] == run["run_id"]
    # an odd one: nothing was ever run with this profile
    with connect(f"ws://127.0.0.1:{book.port}{at}/api/events/work?profile=other", additional_headers=head) as ws:
        with contextlib.suppress(Exception):
            ws.recv(timeout=20)
        assert ws.protocol.close_code == 4404


def test_a_new_project_there_with_footage_from_here(two):
    pc, book, at = two
    assert book.post(f"{at}/api/takes", {"name": "from here"}, 201)["created"]
    data = os.urandom(9 << 20)
    url = f"{at}/api/takes/from%20here/upload/clip.mp4"
    half = 8 << 20
    part = {"Content-Range": f"bytes 0-{half - 1}/{len(data)}", "Content-Type": "application/octet-stream"}
    assert book.http.put(url, content=data[:half], headers=part).status_code in (200, 202)
    assert book.get(url)  # how far it got: a broken upload goes on from there
    part["Content-Range"] = f"bytes {half}-{len(data) - 1}/{len(data)}"
    assert book.http.put(url, content=data[half:], headers=part).status_code in (200, 201)
    there = pc.root / "from here" / "clip.mp4"
    assert hashlib.sha256(there.read_bytes()).digest() == hashlib.sha256(data).digest()
    assert book.http.put(f"{at}/api/takes/from%20here/upload/..%2fx.mp4", content=b"x").status_code == 404
    assert book.http.put(f"{at}/api/takes/from%20here/upload/x.sh", content=b"x").status_code == 400
    assert not (pc.root / "x.mp4").exists()


# ------------------------------------------------------------------------------------------------ what stays
STAYS = [
    ("GET", "/api/contract"), ("GET", "/api/ai"), ("GET", "/api/ai?job=other"), ("POST", "/api/ai/signin"), ("GET", "/api/setup"),
    ("POST", "/api/setup/tools"), ("GET", "/api/telemetry"), ("GET", "/api/doctor"), ("GET", "/api/hardware"), ("GET", "/api/workers"),
    ("POST", "/api/workers"), ("GET", "/api/sharing"), ("POST", "/api/sharing"), ("POST", "/api/sharing/code"), ("GET", "/api/hub"),
    ("POST", "/api/hub/signin"), ("POST", "/api/takes/demo/delete"), ("POST", "/api/takes/demo/restore"), ("POST", "/api/takes/demo/open"),
    ("POST", "/api/takes/demo/hide"), ("GET", "/api/trash"), ("POST", "/api/takes/demo/keep"), ("GET", "/api/takes/demo/keep"),
    ("POST", "/api/takes/demo/mesh"), ("POST", "/api/profile/save"), ("GET", "/api/profiles/talking-head/explain"),
    ("POST", "/api/profiles/talking-head/publish"), ("POST", "/api/takes/example"), ("GET", "/api/mesh"), ("GET", "/api/nothing"),
    ("GET", "/"), ("GET", "/index.html"), ("GET", "/media/demo/source/..%2f..%2fx"), ("GET", "/media/demo/talking-head/file/..%2f..%2ftake.mp4"),
]  # fmt: skip


@pytest.mark.parametrize(("method", "path"), STAYS)
def test_what_is_not_on_the_list_does_not_pass(two, method, path):
    """Asked through the studio, and by a hostile member straight at the holder's port."""
    pc, book, at = two
    r = book.http.request(method, at + path, json={} if method == "POST" else None)
    assert r.status_code == 404, r.text
    status, _, body = straight(book, method, path, b"{}" if method == "POST" else b"")
    assert status == 404 and b"Videos" not in body, body


def test_no_way_on_to_a_third_device(two):
    pc, book, at = two
    did = pc.get("/api/mesh")["devices"][0]["device"]
    for path in (f"/mesh/{did}/api/takes", f"/api/takes/../../mesh/{did}/api/takes"):
        assert book.http.get(at + path).status_code == 404
        assert straight(book, "GET", path)[0] == 404


def straight(member: Studio, method: str, path: str, body: bytes = b"", headers: dict | None = None, token: str | None = None):  # noqa: ANN201
    """What a member that does not keep to its studio sends to the holder's port: ``(status, headers, body)``."""
    w = json.loads((member.home / "config" / "workers.json").read_text())["workers"][0]
    host, port = w["url"].removeprefix("https://").rsplit(":", 1)
    conn = http.client.HTTPSConnection(host, int(port), context=ssl._create_unverified_context(), timeout=20)
    conn.putrequest(method, mesh_holder.PREFIX + path, skip_accept_encoding=True)
    given = {"Authorization": f"Bearer {token or w['token']}", mesh_holder.VERSION_HEADER: mesh_holder._version()}
    given |= {"Content-Length": str(len(body))} if body and "Transfer-Encoding" not in (headers or {}) else {}
    for k, v in {**given, **(headers or {})}.items():
        conn.putheader(k, v)
    conn.endheaders(body or None)
    try:
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    finally:
        conn.close()


def test_a_project_kept_here_does_not_exist(two):
    pc, book, at = two
    project(pc, "secret")
    with contextlib.suppress(OSError):
        (pc.root / "alias").symlink_to(pc.root / "secret", target_is_directory=True)
    (pc.root / "papers").mkdir()
    (pc.root / "papers" / "tax.pdf").write_bytes(b"x")
    assert book.get(f"{at}/api/takes/secret/files")
    run = pc.post("/api/takes/secret/run", {"profile": "talking-head"}, 202)["run_id"]
    pc.post("/api/takes/secret/mesh", {"shown": False})
    assert next(t for t in pc.get("/api/takes") if t["take"] == "secret")["kept"] is True
    for name in (
        "secret",
        "SECRET",
        "Secret",
        "secret.",
        "secret%20",
        "alias",
        "./secret",
        "papers",
        "profiles",
        "%2e",
        "_rushes",
    ):
        for path in (f"/api/takes/{name}/files", f"/api/takes/{name}/status", f"/media/{name}/talking-head/master"):
            assert straight(book, "GET", path)[0] == 404, path
        assert straight(book, "POST", f"/api/takes/{name}/run", b'{"profile": "talking-head"}')[0] == 404
    assert "secret" not in json.dumps(book.get(f"{at}/api/takes")) and "papers" not in json.dumps(book.get(f"{at}/api/takes"))
    assert run not in json.dumps(book.get(f"{at}/api/runs"))
    assert book.http.get(f"{at}/api/runs/{run}").status_code == 404
    assert book.http.post(f"{at}/api/runs/{run}/cancel", json={}).status_code == 404
    status, _, body = straight(book, "POST", "/api/takes", b'{"name": "secret", "exist_ok": true}')
    assert status == 409, body
    pc.post(f"/api/runs/{run}/cancel")
    pc.post("/api/takes/secret/mesh", {"shown": True})
    assert book.get(f"{at}/api/takes/secret/files")
    pc.post("/api/takes/secret/hide", {"hidden": True})  # hidden from the owner's own list: from the others' too
    assert book.http.get(f"{at}/api/takes/secret/files").status_code == 404


def test_answers_hold_no_folder_of_the_holder(two):
    pc, book, at = two
    project(pc, "paths")
    run = book.post(f"{at}/api/takes/paths/run", {"profile": "talking-head"}, 202)
    q = "?profile=talking-head"
    texts = [json.dumps(run)]
    for path in ("/api/takes", "/api/runs", f"/api/runs/{run['run_id']}", "/api/profiles", f"/api/takes/paths/status{q}",
                 f"/api/takes/paths/outputs{q}", f"/api/takes/paths/storyboard{q}", f"/api/takes/paths/qa{q}", "/api/takes/paths/files",
                 f"/api/takes/paths/thread{q}", f"/api/takes/paths/versions{q}", f"/api/takes/paths/signoff{q}",
                 f"/api/takes/paths/review-pack{q}", f"/api/takes/paths/feedback{q}", f"/api/takes/paths/edits{q}"):  # fmt: skip
        r = book.http.get(at + path)
        assert r.status_code in (200, 400, 404, 409, 500, 503), (path, r.text)
        texts.append(r.text)
    texts.append(json.dumps(book.get("/api/mesh")))
    for text in texts:
        assert str(pc.home) not in text and str(pc.root) not in text and "mesh_studio" not in text, text[:600]
    assert run["argv"] == [] and run["pid"] is None and run["stderr_tail"] == ""
    pc.post(f"/api/runs/{run['run_id']}/cancel")


def test_hosted_ai_needs_both_owners_to_say_it_is_theirs(two):
    from websockets.sync.client import connect

    pc, book, at = two
    project(pc, "whose")
    head = {"Authorization": f"Bearer {book.token}"}

    def runs_with() -> str:
        run = book.post(f"{at}/api/takes/whose/run", {"profile": "talking-head"}, 202)
        with connect(f"ws://127.0.0.1:{book.port}{at}/api/events/whose?profile=talking-head", additional_headers=head) as ws:
            while True:
                e = json.loads(ws.recv(timeout=20))
                if e["seq"] == 1:
                    break
        pc.post(f"/api/runs/{run['run_id']}/cancel")
        end = time.monotonic() + 15
        while pc.get(f"/api/runs/{run['run_id']}")["state"] in ("running", "paused") and time.monotonic() < end:
            time.sleep(0.05)
        (pc.root / "whose" / "_rushes" / "talking-head" / "work" / "events.ndjson").unlink()
        return e["hosted"]

    try:
        assert runs_with() == "on"
        pc.says("Notebook", own=False)  # this owner says it is somebody else's
        assert runs_with() == "off"
        assert book.sees("Studio PC", lambda d: not d["hosted_ai"])["state"] == "ready"
        pc.says("Notebook", own=True)
        book.says("Studio PC", own=False)  # the other one says so
        assert runs_with() == "off"
    finally:
        pc.says("Notebook", own=True)
        book.says("Studio PC", own=True)
    assert runs_with() == "on"


def test_limits(two):
    pc, book, at = two
    big = b"x" * (mesh_holder.BODY_MAX + 1)
    assert straight(book, "POST", "/api/takes/demo/run", big)[0] == 413
    assert (
        straight(book, "PUT", "/api/takes/demo/upload/a.mp4", b"", {"Content-Length": str(mesh_holder.UPLOAD_MAX + 1)})[0] == 413
    )
    assert straight(book, "POST", "/api/takes/demo/run", b"2\r\n{}\r\n0\r\n\r\n", {"Transfer-Encoding": "chunked"})[0] == 411
    assert straight(book, "POST", "/api/takes/demo/run", b"{}", {"Content-Length": "-2"})[0] in (400, 411)
    # a whole file is never sent in one piece
    status, headers, body = straight(book, "GET", "/media/demo/talking-head/master")
    assert status == 206 and len(body) == mesh_holder.PIECE and headers["content-range"].endswith(f"/{len(CLIP)}")
    assert (
        len(straight(book, "GET", "/media/demo/talking-head/master", headers={"Range": "bytes=0-99999999"})[2])
        == mesh_holder.PIECE
    )
    # not one request behind another on a connection, and no more streams than the limit
    w = json.loads((book.home / "config" / "workers.json").read_text())["workers"][0]
    host, port = w["url"].removeprefix("https://").rsplit(":", 1)
    open_, codes = [], []
    time.sleep(1)  # the streams of the tests before this one were just closed
    (pc.root / "demo" / "_rushes" / "talking-head" / "work" / "events.ndjson").write_text('{"type": "run_start", "seq": 0}\n')
    for _ in range(mesh_holder.STREAMS + 1):
        c = http.client.HTTPSConnection(host, int(port), context=ssl._create_unverified_context(), timeout=20)
        c.request(
            "GET", mesh_holder.PREFIX + "/api/events/demo?profile=talking-head", headers={"Authorization": f"Bearer {w['token']}"}
        )
        r = c.getresponse()
        codes.append(r.status)
        open_.append((c, r))
    assert codes == [200] * mesh_holder.STREAMS + [429]
    for c, r in open_:
        r.close()
        c.close()
    end = time.monotonic() + 1  # a place is free at once when the other side went away: a page that
    while straight_events(book) != 200:  # is loaded again finds one, and is not told that the device is busy
        assert time.monotonic() < end
        time.sleep(0.05)


def straight_events(book: Studio) -> int:
    w = json.loads((book.home / "config" / "workers.json").read_text())["workers"][0]
    host, port = w["url"].removeprefix("https://").rsplit(":", 1)
    c = http.client.HTTPSConnection(host, int(port), context=ssl._create_unverified_context(), timeout=20)
    try:
        c.request(
            "GET", mesh_holder.PREFIX + "/api/events/demo?profile=talking-head", headers={"Authorization": f"Bearer {w['token']}"}
        )
        return c.getresponse().status
    finally:
        c.close()


def test_a_stranger_gets_nothing(two):
    _, book, _ = two
    for path in ("", "/api/takes", "/media/demo/talking-head/master"):
        status, _, body = straight(book, "GET", path, token="x" * 43)
        assert status == 401 and b"demo" not in body and b"allowed" not in body


def test_many_requests_at_once_wait_instead_of_failing(two):
    _, book, at = two
    codes: list[int] = []

    def ask() -> None:
        with httpx.Client(headers={"Authorization": f"Bearer {book.token}"}, timeout=60, trust_env=False) as c:
            codes.append(c.get(f"http://127.0.0.1:{book.port}{at}/api/takes/demo/files").status_code)

    threads = [threading.Thread(target=ask) for _ in range(40)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert codes == [200] * 40


def test_the_logs_hold_no_name_of_a_project(two):
    pc, book, at = two
    book.http.get(f"{at}/media/private/talking-head/master")
    book.http.post(f"{at}/api/takes/private/name", json={"profile": "talking-head", "name": "Quiet words"})
    said = pc.said()
    assert "POST /api/takes/{take}/name 200 (pair " in said
    for name in ("private", "Quiet words", "/v1/projects"):
        assert name not in said, said[-2000:]


# ------------------------------------------------------------------------------------------------ a web page
def test_a_web_page_cannot_use_it(two):
    pc, book, at = two
    url = f"http://127.0.0.1:{book.port}{at}/api/takes"
    cookie = {"Cookie": f"rushes_t_{book.port}={book.token}"}
    with httpx.Client(trust_env=False, timeout=20) as c:
        assert c.get(url, headers={**cookie, "Sec-Fetch-Site": "same-origin"}).status_code == 200
        for site in ("cross-site", "same-site"):  # another page, and one on another port of this computer
            for path in (f"{at}/api/takes", f"{at}/media/demo/talking-head/master", "/api/mesh"):
                r = c.get(f"http://127.0.0.1:{book.port}{path}", headers={**cookie, "Sec-Fetch-Site": site})
                assert r.status_code == 403 and "demo" not in r.text, path
        assert c.get(url, headers={**cookie, "Origin": "http://evil.example"}).status_code == 403
        assert c.get(url, headers={**cookie, "Host": "evil.example"}).status_code == 421
        assert c.get(url).status_code == 401
        r = c.post(
            f"http://127.0.0.1:{book.port}{at}/api/takes/demo/run",
            content=b"{}",
            headers={**cookie, "Content-Type": "text/plain"},
        )
        assert r.status_code == 415
        handshake = {
            **cookie, "Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13",
            "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(),
        }  # fmt: skip
        events = f"http://127.0.0.1:{book.port}{at}/api/events/demo?profile=talking-head"
        assert c.get(events, headers={**handshake, "Origin": "http://evil.example"}).status_code == 403
        assert c.get(events, headers={**handshake, "Sec-Fetch-Site": "cross-site"}).status_code == 403


# ------------------------------------------------------------------------------------------------ gone, back, another release
def test_a_holder_that_restarts(fresh):
    pc, book = fresh("Studio PC"), fresh("Notebook")
    project(pc, "demo")
    pc.share()
    book.pair(pc)
    pc.says("Notebook", allow=True)
    d = book.sees("Studio PC", lambda d: d["state"] == "ready")
    at = f"/mesh/{d['device']}"
    pc.stop()
    r = book.http.get(f"{at}/api/takes/demo/files")
    assert r.status_code == 503 and r.json()["data"]["code"] == "offline"
    d = book.sees("Studio PC", lambda d: d["state"] in ("offline", "not_shared"))
    assert [t["take"] for t in d["takes"]] == ["demo"] and d["seen"]  # still listed, with when it was last seen
    began = time.monotonic()
    book.get("/api/mesh")
    assert time.monotonic() - began < 1  # a device that is off holds up nothing
    book.stop()  # and after a restart of this one, too
    book.start()
    assert [t["take"] for t in book.get("/api/mesh")["devices"][0]["takes"]] == ["demo"]
    pc.start()
    book.sees("Studio PC", lambda d: d["state"] == "ready", within=60)
    assert book.get(f"{at}/api/takes/demo/files")["files"]


def test_another_release_can_only_be_looked_at(fresh):
    pc, book = fresh("Studio PC", version="0.1.9"), fresh("Notebook")
    project(pc, "demo")
    pc.share()
    book.pair(pc)
    pc.says("Notebook", allow=True)
    d = book.sees("Studio PC", lambda d: d["state"] == "ready")
    assert d["level"] == "look" and d["version"] == "0.1.9" and d["update"] == "the other device"
    at = f"/mesh/{d['device']}"
    assert book.get(f"{at}/api/takes/demo/files") and book.http.get(f"{at}/media/demo/talking-head/master").content == CLIP
    r = book.http.post(f"{at}/api/takes/demo/run", json={"profile": "talking-head"})
    assert r.status_code == 409 and r.json()["data"]["code"] == "update" and "that device" in r.json()["error"]["fix"]
    assert straight(book, "POST", "/api/takes/demo/run", b'{"profile": "talking-head"}')[0] == 409  # the holder says so too
    assert pc.get("/api/runs") == []


def test_three_devices(fresh):
    """Each pair is a permission of its own, and nobody gets through one device to the next."""
    pc, book, tower = fresh("Studio PC"), fresh("Notebook"), fresh("Tower")
    for s, name in ((pc, "on the pc"), (tower, "on the tower")):
        project(s, name)
        s.share()
    book.pair(pc)
    book.pair(tower)
    pc.pair(tower)
    pc.says("Notebook", allow=True)
    tower.says("Notebook", allow=True)
    got = {n: [t["take"] for t in book.sees(n, lambda d: d["state"] == "ready")["takes"]] for n in ("Studio PC", "Tower")}
    assert got == {"Studio PC": ["on the pc"], "Tower": ["on the tower"]}
    assert pc.sees("Tower")["state"] == "not_allowed"  # the tower's owner said nothing about the PC
    ids = {d["name"]: d["device"] for d in book.get("/api/mesh")["devices"]}
    assert book.http.get(f"/mesh/{ids['Studio PC']}/mesh/{ids['Tower']}/api/takes").status_code == 404
    book.post(f"/api/workers/{book.sees('Tower')['worker']}/remove")
    assert [d["name"] for d in book.get("/api/mesh")["devices"]] == ["Studio PC"]
    assert book.get(f"/mesh/{ids['Studio PC']}/api/takes")


# ------------------------------------------------------------------------------------------------ what stays the owner's
ALWAYS = {"decisions": [], "notes": [{"t": 1.0, "text": "bigger captions", "scope": "always"}]}


def test_somebody_else_changes_no_style(two):
    """A note for all videos writes into the owner's profile: another person can neither save one, nor apply one that waits."""
    pc, book, at = two
    project(pc, "styled", profile="mine")
    (pc.root / "profiles").mkdir(exist_ok=True)
    style = pc.root / "profiles" / "mine.toml"
    style.write_text('extends = "talking-head"\n')
    was, saved = style.read_bytes(), pc.root / "styled" / "feedback.json"
    save, apply = "/api/takes/styled/feedback?profile=mine", "/api/takes/styled/feedback/apply?profile=mine"
    pc.says("Notebook", own=False)
    try:
        r = book.http.post(at + save, json=ALWAYS)
        assert not r.json()["ok"] and "Only the owner" in r.json()["error"]["message"] and not saved.exists()
        assert b"Only the owner" in straight(book, "POST", save, json.dumps(ALWAYS).encode(), {mesh_holder.OWN_HEADER: "1"})[2]
        assert book.post(at + save, {"decisions": [], "notes": [{"t": 1.0, "text": "bigger captions"}]})  # for this video: yes
        pc.post(save, ALWAYS)  # one of the owner's own waits
        assert book.post(at + save, ALWAYS | {"notes": [*ALWAYS["notes"], {"t": 2.0, "text": "more music"}]})
        r = book.http.post(at + apply, json={})
        assert not r.json()["ok"] and "Only the owner" in r.json()["error"]["message"]
        changed = {"notes": [ALWAYS["notes"][0] | {"text": "smaller captions"}]}
        assert "Only the owner" in book.http.post(at + save, json=ALWAYS | changed).text
        assert style.read_bytes() == was
    finally:
        pc.says("Notebook", own=True)
    assert book.post(at + save, ALWAYS)  # one person's two devices: their own style


def ends(studio: Studio, run: str, within: float) -> str:
    end = time.monotonic() + within
    while (state := studio.get(f"/api/runs/{run}")["state"]) in ("running", "paused") and time.monotonic() < end:
        time.sleep(0.05)
    return state


def test_a_run_ends_with_the_word_of_the_owner(fresh):
    """A run another device started has the owner's AI services only as long as the owner calls that device their own."""
    pc, book = fresh("Studio PC"), fresh("Notebook")
    for name in ("a", "b", "mine"):
        project(pc, name)
    pc.share()
    book.pair(pc)
    pc.says("Notebook", own=True, allow=True)
    book.says("Studio PC", own=True)
    at = f"/mesh/{book.sees('Studio PC', lambda d: d['state'] == 'ready')['device']}"

    def start(take: str) -> str:
        return book.post(f"{at}/api/takes/{take}/run", {"profile": "talking-head"}, 202)["run_id"]

    own = pc.post("/api/takes/mine/run", {"profile": "talking-head"}, 202)["run_id"]
    first = start("a")
    assert pc.get(f"/api/runs/{first}")["started_by"] == "Notebook" and pc.get(f"/api/runs/{own}")["started_by"] is None
    pc.says("Notebook", own=False)
    assert ends(pc, first, 3) == "cancelled"
    second = start("b")  # local models only: it may go on without that word
    pc.says("Notebook", own=False)
    assert pc.get(f"/api/runs/{second}")["state"] == "running"
    env = {**os.environ, "HOME": str(pc.home), "RUSHES_CONFIG_DIR": str(pc.home / "config")}
    env["RUSHES_SETTINGS"] = str(pc.home / "config" / "settings.toml")
    gone = ["worker", "pairs", "--remove", pc.grant("Notebook")["id"]]  # removed by another process
    subprocess.run([sys.executable, "-m", "rushes", *gone], env=env, check=True, capture_output=True)
    assert ends(pc, second, 8) == "cancelled"
    assert pc.get(f"/api/runs/{own}")["state"] == "running"


@pytest.mark.parametrize("passed_on", ["X-Forwarded-For", "Forwarded", "Via", "X-Real-IP"])
def test_only_the_person_at_the_device_gives_something(two, passed_on):
    """A studio opened on another computer, or through a proxy, says nothing about who may do what here."""
    pc, _, _ = two
    row = pc.grant("Notebook")
    head = {passed_on: "192.0.2.7"}
    assert pc.http.get("/api/mesh", headers=head).json()["data"]["here"] is False
    for path, body in (
        (f"/api/sharing/pairs/{row['id']}/projects", {"allow": True, "own": True}),
        ("/api/takes/private/mesh", {"shown": True}),
        ("/api/mesh/leave", {}),
    ):
        r = pc.http.post(path, json=body, headers=head)
        assert r.status_code == 403 and "at this device" in r.json()["error"]["message"]
    assert pc.get("/api/mesh")["here"] is True and pc.grant("Notebook") == row | {"used": pc.grant("Notebook")["used"]}


def test_here_is_an_address_of_this_computer():
    from types import SimpleNamespace as N

    from rushes.serve.guard import here

    def asks(client: str | None, server: str = "192.0.2.5", **headers: str) -> bool:
        return here(N(client=N(host=client) if client else None, scope={"server": (server, 80)}, headers=headers))

    assert asks("127.0.0.1") and asks("::1") and asks("192.0.2.5")
    assert not asks("192.0.2.6") and not asks(None) and not asks("mesh") and not asks("127.0.0.1", **{"x-forwarded-host": "a"})


def test_a_kept_project_stays_kept_under_another_name(two):
    pc, book, at = two
    project(pc, "before")
    pc.post("/api/takes/before/mesh", {"shown": False})
    (pc.root / "before").rename(pc.root / "after")
    names = lambda: [t["take"] for t in book.get(f"{at}/api/takes")]  # noqa: E731
    assert not {"before", "after"} & set(names())
    assert book.http.get(f"{at}/api/takes/after/files").status_code == 404
    assert next(t for t in pc.get("/api/takes") if t["take"] == "after")["kept"] is True
    pc.post("/api/takes/after/mesh", {"shown": True})
    assert "after" in names()
    pc.post("/api/takes/after/mesh", {"shown": False})  # also when the folder of the runs is deleted by hand
    import shutil

    shutil.rmtree(pc.root / "after" / "_rushes")
    assert "after" not in names()
    # renamed by hand, seen by nobody but the paired device that asks, and then cleaned
    project(pc, "one")
    pc.post("/api/takes/one/mesh", {"shown": False})
    (pc.root / "one").rename(pc.root / "two")
    assert "two" not in names()
    shutil.rmtree(pc.root / "two" / "_rushes")
    assert "two" not in names() and book.http.get(f"{at}/api/takes/two/files").status_code == 404


def test_own_devices_open_each_others_projects_without_a_second_code(fresh):
    """Three real processes: two devices paired with the PC, all called their own, meet by themselves (rushes.members);
    removed on one device, a device is gone from all of them."""
    pc, book, tower = (fresh(n, quick=True, share_again=True) for n in ("Studio PC", "Notebook", "Tower"))
    for s, name in ((pc, "on the pc"), (book, "on the notebook"), (tower, "on the tower")):
        project(s, name)
        s.share()
    book.pair(pc)
    tower.pair(pc)
    for name in ("Notebook", "Tower"):
        pc.says(name, own=True, allow=True)
    for s in (book, tower):
        s.says("Studio PC", own=True, allow=True)
    for s, name, take in ((book, "Tower", "on the tower"), (tower, "Notebook", "on the notebook")):
        d = s.sees(name, lambda d: d["state"] == "ready", within=60)
        assert [t["take"] for t in d["takes"]] == [take] and d["own"] and d["hosted_ai"]
        assert s.http.get(f"/mesh/{d['device']}/media/{take}/talking-head/master").content == CLIP
        assert s.grant(name)["via"] == "Studio PC"
    assert book.get("/api/mesh")["ask"] == []  # answered with the word about the PC
    assert book.sees("Studio PC")["brought"] == ["Tower"] and pc.sees("Notebook")["brought"] == []
    assert next(p for p in book.get("/api/sharing")["pairs"] if p["name"] == "Studio PC")["brought"] == ["Tower"]
    for body in ({"also": 1}, {"all": True}):
        pc.post(f"/api/sharing/pairs/{pc.grant('Tower')['id']}/remove", body, 400)
    gone = book.sees("Tower")["device"]
    pc.post(f"/api/sharing/pairs/{pc.grant('Tower')['id']}/remove")
    end = time.monotonic() + 30
    while any(d["name"] == "Tower" for d in book.get("/api/mesh")["devices"]) or tower.get("/api/mesh")["devices"]:
        assert time.monotonic() < end, book.said()
        time.sleep(0.2)
    assert book.http.get(f"/mesh/{gone}/api/takes").status_code == 404
    assert book.sees("Studio PC", lambda d: d["state"] == "ready")
    assert pc.post("/api/mesh/leave")["left"] == 1 and pc.get("/api/sharing")["pairs"] == []


# ------------------------------------------------------------------------------------------------ an update that waits
def test_a_closed_engine_takes_nothing_from_a_paired_device(two):
    """Before an update stops the engine it takes nothing new, whoever asks: a run, a note or footage of a paired device
    would end with it. Looking goes on, and so does everything when it opens again."""
    pc, book, at = two
    w = json.loads((book.home / "config" / "workers.json").read_text())["workers"][0]

    def piece() -> tuple[int, dict]:
        """Footage for a job on the other device."""
        host, port = w["url"].removeprefix("https://").rsplit(":", 1)
        c = http.client.HTTPSConnection(host, int(port), context=ssl._create_unverified_context(), timeout=20)
        data = b"footage"
        sha = hashlib.sha256(data).hexdigest()
        c.request("PUT", f"/v1/blobs/{sha}?offset=0&final=1", data, {"Authorization": f"Bearer {w['token']}"})
        r = c.getresponse()
        got = r.status, json.loads(r.read())
        c.close()
        return got

    note = {"decisions": [], "notes": [{"t": 1.0, "text": "later"}]}
    change = (
        ("POST", "/api/takes/demo/run", b'{"profile": "talking-head"}'),
        ("POST", "/api/takes/demo/feedback?profile=talking-head", json.dumps(note).encode()),
        ("POST", "/api/takes", b'{"name": "new one"}'),
    )
    end = time.monotonic() + 15
    while pc.get("/api/going")["busy"]:  # what the tests before this one sent
        assert time.monotonic() < end
        time.sleep(0.1)
    runs = pc.get("/api/runs")
    assert pc.post("/api/going", {"closed": True})["closed"] is True
    try:
        for method, path, body in change:
            status, _, said = straight(book, method, path, body)
            assert status == 503 and json.loads(said)["data"]["code"] == "locked" and b"restarts" in said, path
        r = book.http.post(f"{at}/api/takes/demo/run", json={"profile": "talking-head"})
        assert r.status_code == 503 and "restarts" in r.json()["error"]["message"]
        status, said = piece()
        assert status == 503 and said["busy"] is True and "restarts" in said["reason"]
        assert book.get(f"{at}/api/takes/demo/files") and pc.get("/api/runs") == runs
        assert not (pc.root / "new one").exists()
        assert pc.get("/api/going")["work"] == []
    finally:
        pc.post("/api/going", {"closed": False})
    assert piece()[0] == 200 and pc.get("/api/going")["busy"] is True  # and footage counts as work that would end
    assert straight(book, *change[1])[0] == 200


# ------------------------------------------------------------------------------------------------ hostile answers
class Hostile:
    """A holder that answers what it likes, over TLS with the certificate this studio paired with."""

    def __init__(self, folder: Path):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        pem, self.pin, _ = lan.ensure_cert(folder)
        me = self
        self.asked: list[tuple[str, dict]] = []
        self.answer: Callable = lambda h: None

        class H(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                me.asked.append((self.path, dict(self.headers)))
                me.answer(self)

            do_POST = do_GET  # noqa: N815

            def log_message(self, *a) -> None:  # noqa: ANN002
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.socket = lan.server_context(pem).wrap_socket(self.server.socket, server_side=True)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"

    def says(self, status: int, headers: dict, body: bytes) -> None:
        def answer(h) -> None:  # noqa: ANN001
            h.send_response(status)
            for k, v in {"Content-Length": str(len(body)), **headers}.items():
                h.send_header(k, v)
            h.end_headers()
            with contextlib.suppress(OSError):
                h.wfile.write(body)

        self.answer = answer


@pytest.fixture
def hostile(tmp_path, monkeypatch):
    from .test_serve_api import make_client

    h = Hostile(tmp_path / "other")
    f = tmp_path / "workers.json"
    f.write_text(json.dumps({"workers": [{"id": "w1", "url": h.url, "token": "T" * 40, "pin": h.pin, "name": "Odd"}]}))
    monkeypatch.setenv("RUSHES_WORKERS", str(f))
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    (tmp_path / "root").mkdir()
    with make_client(tmp_path / "root") as c:
        c.headers["Authorization"] = "Bearer test-token-0123456789"
        yield h, c, f"/mesh/{h.pin[:16]}"
    h.server.shutdown()


HELLO = {"projects": 1, "version": mesh_holder._version(), "name": "Odd", "allowed": True, "capabilities": {}, "takes": []}


def _hello(h: Hostile, **more) -> None:  # noqa: ANN003
    h.says(200, {}, json.dumps({"ok": True, "data": HELLO | more}).encode())


def test_a_hostile_holder(hostile):
    h, c, at = hostile
    _hello(h, takes=[{"take": "../x", "videos": [], "sources": [], "profiles": [], "runs": []}, {"take": 3}, "x", None],
           capabilities={"open_folder": True, "x": "<b>"}, name="\x1b[31m" + "a" * 500)  # fmt: skip
    c.get("/api/mesh")
    end = time.monotonic() + 10
    while (d := c.get("/api/mesh").json()["data"]["devices"][0])["state"] == "checking" and time.monotonic() < end:
        time.sleep(0.05)
    assert d["state"] == "ready" and d["takes"] == [] and d["capabilities"] == {"open_folder": True} and d["name"] == "Odd"
    # a page instead of a picture: a download at most, in a sandbox, without the headers it would like
    h.says(200, {"Content-Type": "text/html", "Set-Cookie": "a=b", "Location": "http://evil.example", "X-Evil": "1",
                 "Content-Security-Policy": "script-src *", "ETag": '"a"\t'}, b"<script>1</script>")  # fmt: skip
    r = c.get(f"{at}/media/demo/talking-head/master", headers={"Cookie": "secret=1"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    assert r.headers["content-disposition"] == "attachment" and "sandbox" in r.headers["content-security-policy"]
    assert not {"set-cookie", "location", "x-evil", "etag"} & set(r.headers) and "script-src *" not in str(r.headers)
    for kind in ("image/svg+xml", "text/html; charset=utf-8", "application/xhtml+xml", "video/mp4\r\nx: y", "text/javascript"):
        with contextlib.suppress(ValueError):
            h.says(200, {"Content-Type": kind.split("\r")[0]}, b"x")
            got = c.get(f"{at}/media/demo/talking-head/master").headers["content-type"]
            assert got in ("application/octet-stream", "video/mp4")
    # what went there: its own token, never the page's
    path, sent = h.asked[-1]
    low = {k.lower(): v for k, v in sent.items()}
    assert low["authorization"] == "Bearer " + "T" * 40 and "cookie" not in low and "test-token" not in json.dumps(sent) + path
    # nonsense, too much, a redirect, a lie about lengths
    for status, headers, body in [
        (200, {}, b"<html>"),
        (302, {"Location": "http://127.0.0.1:1/"}, b""),
        (101, {}, b""),
        (200, {}, b"[" + b" " * (mesh_holder.ANSWER_MAX + 1) + b"]"),
    ]:
        h.says(status, headers, body)
        assert c.get(f"{at}/api/takes").status_code in (502, 503)
    h.says(206, {"Content-Range": "bytes 0-9/5", "Content-Type": "video/mp4"}, b"0123456789")
    assert c.get(f"{at}/media/demo/talking-head/master").status_code == 502
    h.says(206, {"Content-Range": "bytes 0-9/10", "Content-Type": "video/mp4"}, b"012")
    assert c.get(f"{at}/media/demo/talking-head/master").status_code == 502
    h.says(401, {}, b'{"ok": false, "error": {"message": "x"}}')
    assert c.get(f"{at}/api/takes").status_code == 403  # never the 401 that would send the page to its own sign-in


def test_the_studio_asks_nobody_else(hostile):
    h, c, at = hostile
    _hello(h)
    for path in (
        "/mesh/0000000000000000/api/takes",
        "/mesh/127.0.0.1:80/api/takes",
        f"/mesh/{h.pin}/api/takes",
        "/mesh//api/takes",
    ):
        assert c.get(path).status_code == 404, path
    before = len(h.asked)
    assert c.get(f"{at}/api/workers").status_code == 404 and c.get(f"{at}/http://evil.example/").status_code == 404
    assert len(h.asked) == before  # what does not pass is not sent at all
    # another certificate at that address: nothing is sent, not even the token
    import rushes.workers as workers

    doc = json.loads(workers.path().read_text())
    doc["workers"][0]["pin"] = "0" * 64
    workers.path().write_text(json.dumps(doc))
    assert c.get("/mesh/0000000000000000/api/takes").status_code == 503
    assert len(h.asked) == before


def test_an_older_rushes_says_so(hostile):
    h, c, at = hostile
    h.says(404, {}, b'{"ok": false, "error": {"message": "not found"}}')
    c.get("/api/mesh")
    end = time.monotonic() + 10
    while (d := c.get("/api/mesh").json()["data"]["devices"][0])["state"] == "checking" and time.monotonic() < end:
        time.sleep(0.05)
    assert d["state"] == "update" and d["level"] == "none"


def test_the_command_line_says_the_same(tmp_path, monkeypatch, capsys):
    """`rushes worker projects`, for a device without a screen."""
    from rushes import mesh, worker
    from rushes.cli import main
    from rushes.serve.mesh_holder import Kept

    home, take = tmp_path / "share", tmp_path / "root" / "trip"
    take.mkdir(parents=True)
    home.mkdir()
    monkeypatch.setattr(worker, "share_folder", lambda: home)
    files = mesh.Files(home / "pairs.json", tmp_path / "workers.json")
    monkeypatch.setattr(mesh.Files, "at", staticmethod(lambda *a: files))
    with files.change() as d:
        d.grants.append({"id": "p1", "name": "Notebook", "sha256": "0" * 64, "added": 1.0, "used": None})

    def said(*argv: str) -> dict:
        assert main(["worker", "projects", *argv, "--json"]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    assert said()["pairs"] == [{"id": "p1", "name": "Notebook", "own": None, "projects": None}]
    assert said("p1", "--allow", "--mine")["pairs"][0] == {"id": "p1", "name": "Notebook", "own": True, "projects": True}
    assert said("p1", "--refuse")["pairs"][0]["projects"] is False
    assert said("--keep", str(take))["kept"] == [str(take.resolve())] and Kept(home).all()
    assert said("--show", str(take))["kept"] == []
    assert main(["worker", "projects", "nobody", "--allow"]) != 0
    assert main(["worker", "projects", "--allow"]) != 0
    assert main(["worker", "leave", "--json"]) == 0  # a pair in one direction is in no mesh
    assert json.loads(capsys.readouterr().out)["data"] == {"left": 0} and said()["pairs"]


DEEP = b"[" * 200_000


@pytest.mark.parametrize(
    "body", [DEEP, b'{"ok": true, "data": ' + DEEP, b'{"ok": true, "data": {"projects": NaN}}', b"\xff", b""]
)
def test_nonsense_does_not_stick(hostile, body):
    h, c, at = hostile

    def state(want: str) -> dict:
        end = time.monotonic() + 40
        while (d := c.get("/api/mesh").json()["data"]["devices"][0])["state"] != want:
            assert time.monotonic() < end, d["state"]
            time.sleep(0.05)
        return d

    h.says(200, {}, body)
    state("bad_answer")
    r = c.get(f"{at}/api/takes/x/files")
    assert r.status_code == 502 and r.json()["data"]["code"] == "bad_answer"
    _hello(h)
    state("ready")  # it is asked again


def test_only_known_fields_of_a_list_reach_the_page(hostile):
    h, c, at = hostile
    run = {
        "profile": "p",
        "status": {"a": 1},
        "master": "yes",
        "updated": 1e400,
        "name": "N\u202e" + "x" * 999,
        "argv": ["/srv/x"],
    }
    take = {
        "take": "good", "path": "/etc", "videos": ["a.mp4", 7], "profiles": ["p", {}], "evil": {"x": []}, "hidden": True,
        "sources": [{"file": "a.mp4", "duration": True, "role": ["main"], "x": 1}, 5], "runs": [run, {"status": "done"}],
    }  # fmt: skip
    data = HELLO | {"takes": [take, {"take": "../x"}, None], "capabilities": {"storyboard": True, "__proto__": True, "a": 1}}
    h.says(200, {}, json.dumps({"ok": True, "data": data}).encode().replace(b"Infinity", b"1e400"))
    end = time.monotonic() + 20
    while not (d := c.get("/api/mesh").json()["data"]["devices"][0])["takes"]:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert d["capabilities"] == {"storyboard": True}
    (got,) = d["takes"]
    assert got.pop("runs") == [
        {"profile": "p", "status": None, "running": None, "outdir": "", "master": False, "updated": None, "name": "N" + "x" * 298}
    ]
    assert got == {
        "take": "good", "path": "good", "videos": ["a.mp4"], "profiles": ["p"],
        "sources": [{"file": "a.mp4", "role": None, "duration": None}],
    }  # fmt: skip


def test_a_refusal_comes_with_its_reason_whatever_was_sent(two):
    """Not as a broken connection, which would look like a device that is off."""
    _, book, _ = two
    for _ in range(5):
        for path, n in (("/api/takes/demo/run", mesh_holder.BODY_MAX + 1), ("/api/trash/empty", 1 << 20)):
            status, _, body = straight(book, "POST", path, b"x" * n)
            assert status in (404, 413) and json.loads(body)["error"]["message"]


def test_a_deep_message_to_the_holder_is_refused(two):
    _, book, _ = two
    for path in ("/api/takes/demo/run", "/api/takes", "/api/takes/demo/feedback"):
        for deep in (DEEP, DEEP[:5000]):
            status, _, body = straight(book, "POST", path, deep)
            assert status in (400, 413, 500) and b"Traceback" not in body
    assert book.sees("Studio PC", lambda d: d["state"] == "ready")


def test_an_upload_to_another_device_counts_between_its_pieces(two):
    """The studio that sends footage on is not idle between two pieces: an update there would cut the upload."""
    pc, book, at = two
    end = time.monotonic() + 15
    while book.get("/api/going")["busy"] or pc.get("/api/going")["busy"]:
        assert time.monotonic() < end
        time.sleep(0.1)
    r = book.http.put(f"{at}/api/takes/demo/upload/long.mp4", content=b"x" * 100, headers={"Content-Range": "bytes 0-99/200"})
    assert r.status_code < 300, r.text
    for studio in (book, pc):
        assert [w["kind"] for w in studio.get("/api/going")["work"]] == ["upload"], studio.name


def test_a_slow_body_does_not_hold_an_update_back(fresh):
    """A paired device that sends a byte now and then is let go, and what it held counts no more."""
    pc, book = fresh("Studio PC", patience=1.5), fresh("Notebook")
    pc.share()
    book.pair(pc)
    pc.says("Notebook", own=True, allow=True)
    project(pc, "demo")
    w = json.loads((book.files.parent / "workers.json").read_text())["workers"][0]
    host, port = w["url"].removeprefix("https://").rsplit(":", 1)
    sha = hashlib.sha256(b"x" * 1000).hexdigest()
    for method, path in (
        ("PUT", mesh_holder.PREFIX + "/api/takes/demo/upload/a.mp4"),
        ("POST", mesh_holder.PREFIX + "/api/takes/demo/feedback"),
        ("PUT", f"/v1/blobs/{sha}?offset=0&final=1"),
    ):
        c = http.client.HTTPSConnection(host, int(port), context=ssl._create_unverified_context(), timeout=20)
        c.putrequest(method, path)
        for k, v in (
            ("Authorization", f"Bearer {w['token']}"),
            (mesh_holder.VERSION_HEADER, mesh_holder._version()),
            ("Content-Length", "1000"),
        ):
            c.putheader(k, v)
        c.endheaders()
        t0, busy = time.monotonic(), False
        with contextlib.suppress(OSError):
            while time.monotonic() - t0 < 6:
                c.send(b"x")
                time.sleep(0.2)
                now = pc.http.get("/api/going").json()["data"]["work"]
                busy = busy or bool(now)
                if busy and not [x for x in now if x["count"]]:
                    break
        took = time.monotonic() - t0
        c.close()
        assert busy and took < 6, (path, took)
        end = time.monotonic() + 7  # the grace after a piece
        while pc.get("/api/going")["busy"]:
            assert time.monotonic() < end, path
            time.sleep(0.1)
