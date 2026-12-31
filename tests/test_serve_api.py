"""rushes serve: the guard over HTTP, confinement, CLI parity, sign-off, feedback 501, data, open-folder."""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

import httpx  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from rushes.cli import main  # noqa: E402
from rushes.serve.app import Config, build_app  # noqa: E402
from rushes.serve.guard import allowed_hosts  # noqa: E402

from .conftest import has_ffmpeg  # noqa: E402
from .programs import set_home

PORT = 8765
TOKEN = "test-token-0123456789"
BASE = f"http://127.0.0.1:{PORT}"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_client(root: Path, host: str = "127.0.0.1", client=("127.0.0.1", 50000), **kw) -> TestClient:
    cfg = Config(root=root, token=TOKEN, hosts=allowed_hosts(host, PORT), port=PORT, **kw)
    hp = f"[{host}]:{PORT}" if ":" in host else f"{host}:{PORT}"
    return TestClient(build_app(cfg), base_url=f"http://{hp}", client=client)


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "root"
    (r / "take1").mkdir(parents=True)
    (r / "take1" / "take.mp4").write_bytes(b"\x00" * 10)
    return r


def serve_layout(sample_run) -> Path:
    """The session's sample run laid out as a serve root: <root>/take/_rushes/talking-head."""
    root = sample_run.take.parent
    dst = sample_run.take / "_rushes" / "talking-head"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(sample_run.out), dst)
    for junk in ("session.json",):
        (root / junk).unlink(missing_ok=True)
    return root


@pytest.fixture
def served(sample_run):
    return serve_layout(sample_run)


# ------------------------------------------------------------------------------------------------ guard


def test_no_token_401(root):
    c = make_client(root)
    for path in ("/api/takes", "/api/contract", "/", "/media/take1/talking-head/master"):
        r = c.get(path)
        assert r.status_code == 401, path
        env = r.json()
        assert env["rushes_json"] == 1 and env["ok"] is False and env["error"]["fix"]
    assert c.get("/api/takes", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/api/takes?t=nope").status_code == 401


def test_token_by_header_query_and_cookie(root):
    c = make_client(root)
    assert c.get("/api/takes", headers=AUTH).status_code == 200
    r = c.get(f"/api/takes?t={TOKEN}")  # a fetch (not a page load) with ?t= is answered and sets the cookie
    assert r.status_code == 200 and f"rushes_t_{PORT}=" in r.headers["set-cookie"]
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=Lax" in r.headers["set-cookie"]
    assert r.headers["referrer-policy"] == "no-referrer" and r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/takes").status_code == 200  # the cookie now carries it


@pytest.mark.parametrize("rotate_before_guard", [False, True])
def test_live_server_reloads_rotated_token(root, tmp_path, monkeypatch, rotate_before_guard):
    from rushes.serve import main as serve_main
    from rushes.serve.app import Guard

    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "user-data"))
    old = serve_main.server_token(root)
    path = serve_main.token_path(root)
    cfg = Config(root=root, token=old, token_file=path, hosts=allowed_hosts("127.0.0.1", PORT), port=PORT)
    new = serve_main.server_token(root, new=True) if rotate_before_guard else None

    async def app(_scope, _receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    guard = Guard(app, cfg)

    async def request(token):
        sent = []
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/takes",
            "query_string": b"",
            "headers": [(b"host", f"127.0.0.1:{PORT}".encode()), (b"authorization", f"Bearer {token}".encode())],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await guard(scope, receive, send)
        return next(message["status"] for message in sent if message["type"] == "http.response.start")

    if new is None:
        assert asyncio.run(request(old)) == 200
        new = serve_main.server_token(root, new=True)

    assert asyncio.run(request(old)) == 401
    assert asyncio.run(request(new)) == 200


def test_cookie_is_named_per_port(root):
    c = make_client(root)
    c.cookies.set("rushes_t", TOKEN)  # the unported name (or another port's) is not this server's cookie
    c.cookies.set(f"rushes_t_{PORT + 1}", TOKEN)
    assert c.get("/api/takes").status_code == 401


def test_page_load_with_token_redirects_without_it(root):
    c = make_client(root)
    for headers in ({"Sec-Fetch-Mode": "navigate"}, {"Accept": "text/html,application/xhtml+xml"}):
        c.cookies.clear()
        r = c.get(f"/?t={TOKEN}&take=take1", headers=headers, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/?take=take1", headers
        assert f"rushes_t_{PORT}={TOKEN}" in r.headers["set-cookie"] and r.headers["referrer-policy"] == "no-referrer"
        assert c.get(r.headers["location"], headers=headers).status_code == 200
    r = make_client(root).get(
        f"/media/take1/talking-head/master?t={TOKEN}", headers={"Sec-Fetch-Mode": "no-cors"}, follow_redirects=False
    )
    assert r.status_code != 303  # a <video> request keeps ?t= as a fallback
    assert make_client(root).get("/?t=wrong", headers={"Sec-Fetch-Mode": "navigate"}, follow_redirects=False).status_code == 401


def test_bad_host_421(root):
    c = make_client(root)
    for host in ("evil.example", f"evil.example:{PORT}", "127.0.0.1:1", "localhost"):
        assert c.get("/api/takes", headers={**AUTH, "Host": host}).status_code == 421, host
    assert c.get("/api/takes", headers={**AUTH, "Host": f"localhost:{PORT}"}).status_code == 200


def test_bad_origin_403(root):
    c = make_client(root)
    for o in ("http://evil.example", "null", f"http://127.0.0.1:{PORT + 1}", "tauri://localhost"):
        r = c.get("/api/takes", headers={**AUTH, "Origin": o})
        assert r.status_code == 403, o
        assert "access-control-allow-origin" not in r.headers
    assert c.get("/api/takes", headers={**AUTH, "Origin": BASE}).status_code == 200


def test_no_cors_for_any_other_origin(root):
    c = make_client(root)
    for o in ("tauri://localhost", "http://tauri.localhost"):
        r = c.get("/api/takes", headers={**AUTH, "Origin": o})
        assert r.status_code == 403 and "access-control-allow-origin" not in r.headers
    r = c.options("/api/takes", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"})
    assert r.status_code == 403 and "access-control-allow-origin" not in r.headers


def test_post_needs_json_content_type(root):
    c = make_client(root)
    for ct in (None, "text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"):
        h = {**AUTH, **({"Content-Type": ct} if ct else {})}
        r = c.post("/api/takes/take1/run", content=b"{}", headers=h)
        assert r.status_code == 415, ct
    assert c.post("/api/takes/take1/feedback", json={}, headers=AUTH).status_code == 200  # an empty document


def test_lan_bind_hosts(root):
    c = make_client(root, host="169.254.1.20", client=("169.254.1.30", 5000))
    assert c.get("/api/takes", headers=AUTH).status_code == 200
    assert c.get("/api/takes", headers={**AUTH, "Origin": f"http://169.254.1.20:{PORT}"}).status_code == 200
    assert c.get("/api/takes", headers={**AUTH, "Host": f"127.0.0.1:{PORT}"}).status_code == 421
    assert c.get("/api/takes", headers={**AUTH, "Origin": f"http://127.0.0.1:{PORT}"}).status_code == 403


def test_static_ui_needs_token(tmp_path, root):
    ui = tmp_path / "ui"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("<html>ui</html>")
    (ui / "assets" / "app.js").write_text("1")
    c = make_client(root, ui_dir=ui)
    assert c.get("/assets/app.js").status_code == 401
    assert c.get(f"/?t={TOKEN}").text == "<html>ui</html>"
    assert c.get("/assets/app.js").status_code == 200  # cookie


def test_studio_files_keep_their_types_when_the_system_has_wrong_ones(tmp_path, root, monkeypatch):
    """On Windows Python reads file types from the registry. A script sent as text/plain left the window black."""
    import mimetypes

    mimetypes.init()
    monkeypatch.setattr(mimetypes, "_db", mimetypes.MimeTypes())
    monkeypatch.setattr(mimetypes, "types_map", dict(mimetypes.types_map))
    for ext in (".js", ".css", ".svg"):
        mimetypes.add_type("text/plain", ext)
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<html>ui</html>")
    for name in ("app.js", "app.css", "icon.svg"):
        (ui / name).write_text("1")
    c = make_client(root, ui_dir=ui)
    c.get(f"/?t={TOKEN}")
    sent = {n: c.get(f"/{n}").headers["content-type"].split(";")[0] for n in ("app.js", "app.css", "icon.svg")}
    assert sent == {"app.js": "text/javascript", "app.css": "text/css", "icon.svg": "image/svg+xml"}


def test_profile_builder_endpoints_preview_save_and_confine(tmp_path, root, monkeypatch):
    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # the home folder on Windows

    async def scenario():
        cfg = Config(root=root, token=TOKEN, hosts=allowed_hosts("127.0.0.1", PORT), port=PORT)
        transport = httpx.ASGITransport(app=build_app(cfg), client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as c:
            q = await c.get("/api/profile/questions", headers=AUTH)
            assert q.status_code == 200 and q.json()["data"][0]["id"] == "name"
            answers = {
                "name": "My Channel",
                "base_profile": "talking-head",
                "brand_font_family": "Inter",
                "brand_font_file": "",
                "accent_colour": "#ff8800",
                "caption_position": "bottom",
                "caption_style": "clean",
                "camoverlay_style": "rounded",
                "camoverlay_corner": "auto",
                "audio_track": "auto",
                "ambience": True,
                "pacing": "natural",
                "intro": "",
                "outro": "",
            }
            preview = await c.post("/api/profile/draft", json={"answers": answers}, headers=AUTH)
            assert preview.status_code == 200 and preview.json()["data"]["errors"] == []
            assert 'name = "My Channel"' in preview.json()["data"]["toml"]
            bad = await c.post("/api/profile/draft", json={"answers": answers | {"pacing": "frantic"}}, headers=AUTH)
            assert bad.status_code == 200 and bad.json()["data"]["toml"] is None and bad.json()["data"]["errors"]

            saved = await c.post("/api/profile/save", json={"answers": answers}, headers=AUTH)
            assert saved.status_code == 200
            path = Path(saved.json()["data"]["path"])
            assert path == tmp_path / "home" / ".config" / "rushes" / "profiles" / "my-channel.toml"
            assert os.name == "nt" or path.stat().st_mode & 0o777 == 0o600  # private tastes on POSIX
            again = await c.post("/api/profile/save", json={"answers": answers}, headers=AUTH)
            assert again.status_code == 409 and again.json()["error"]["kind"] == "locked"
            overwritten = await c.post("/api/profile/save", json={"answers": answers, "overwrite": True}, headers=AUTH)
            assert overwritten.status_code == 200

            escaped = await c.post("/api/profile/save", json={"answers": answers | {"name": "../outside"}}, headers=AUTH)
            assert escaped.status_code == 400
            assert not (tmp_path / "home" / ".config" / "rushes" / "outside.toml").exists()

    asyncio.run(scenario())


def test_profile_draft_and_save_take_reviewed_keys(tmp_path, root, monkeypatch):
    """capabilities.profile_keys (#723): the studio's profile editor sends "set", reviewed keys written after the answers."""
    import tomllib  # noqa: PLC0415

    from rushes import profiles  # noqa: PLC0415
    from rushes.profile_builder import defaults  # noqa: PLC0415

    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))  # the home folder on Windows
    answers = defaults() | {"name": "Graded", "base_profile": "talking-head"}
    base = profiles.load(str(profiles.BUILTIN / "talking-head.toml"), extra=[str(profiles.BUILTIN)]).values
    look = {"skin.enabled": True, "skin.strength": 0.3, "bokeh.enabled": True, "moves.style": "off", "cut.max_pause": 0.5}

    async def scenario():
        cfg = Config(root=root, token=TOKEN, hosts=allowed_hosts("127.0.0.1", PORT), port=PORT)
        transport = httpx.ASGITransport(app=build_app(cfg), client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as c:
            caps = (await c.get("/api/contract", headers=AUTH)).json()["data"]["serve"]["capabilities"]
            assert caps["profile_keys"] is True

            draft = (await c.post("/api/profile/draft", json={"answers": answers, "set": look}, headers=AUTH)).json()
            assert draft["data"]["errors"] == []
            written = base | profiles.flatten(tomllib.loads(draft["data"]["toml"]))  # the layer keeps what differs
            assert {k: written[k] for k in look} == look  # a set key wins over the answers' own (pacing: cut.max_pause)
            assert any(base.get(k) != v for k, v in look.items())

            for bad, why in (
                ({"brand_values.font_dir": "/elsewhere"}, "not a key the studio may set"),
                ({"skin.strength": "lots"}, "skin.strength"),
                ({"skin.enabled": [True]}, "skin.enabled"),
                (["skin.enabled=true"], "object"),
            ):
                r = await c.post("/api/profile/draft", json={"answers": answers, "set": bad}, headers=AUTH)
                assert r.status_code == 200 and r.json()["data"]["toml"] is None, bad
                assert why in r.json()["data"]["errors"][0], (bad, r.json()["data"]["errors"])

            saved = await c.post("/api/profile/save", json={"answers": answers, "set": look}, headers=AUTH)
            assert saved.status_code == 200, saved.text
            on_disk = base | profiles.flatten(tomllib.loads(Path(saved.json()["data"]["path"]).read_text(encoding="utf-8")))
            assert {k: on_disk[k] for k in look} == look
            refused = await c.post(
                "/api/profile/save",
                json={"answers": answers, "overwrite": True, "set": {"brand_values.font_dir": "/x"}},
                headers=AUTH,
            )
            assert refused.status_code == 400 and "not a key the studio may set" in refused.json()["error"]["message"]

    asyncio.run(scenario())


def test_profile_builder_endpoints_require_the_normal_token(root):
    async def scenario():
        cfg = Config(root=root, token=TOKEN, hosts=allowed_hosts("127.0.0.1", PORT), port=PORT)
        transport = httpx.ASGITransport(app=build_app(cfg), client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as c:
            for method, path in (
                ("get", "/api/profile/questions"),
                ("post", "/api/profile/draft"),
                ("post", "/api/profile/save"),
            ):
                r = await c.get(path) if method == "get" else await c.post(path, json={})
                assert r.status_code == 401, path

    asyncio.run(scenario())


# ------------------------------------------------------------------------------------------------ confinement


def test_named_project_inherits_setup_only_on_creation(root, monkeypatch):
    from rushes import first_setup  # noqa: PLC0415

    monkeypatch.setattr(first_setup, "read_state", lambda: {"defaults": {"profile": "vlog", "subtitles": "off"}})
    c = make_client(root)
    assert c.post("/api/takes", headers=AUTH, json={"name": "new"}).status_code == 201
    view = c.get("/api/takes/new/start", headers=AUTH).json()["data"]
    assert view["fresh"] and view["style"] == "vlog" and view["subtitles"] == "off"
    assert c.post("/api/takes", headers=AUTH, json={"name": "take1", "exist_ok": True}).status_code == 200
    assert c.get("/api/takes/take1/start", headers=AUTH).json()["data"]["style"] is None
    rows = c.get("/api/profiles?facts=1", headers=AUTH).json()["data"]
    camera = next(row["facts"] for row in rows if row["name"] == "screen-tutorial")
    assert camera["camoverlay.style"] and camera["camoverlay.corner"]


def test_take_outside_root_refused(tmp_path, root):
    secret = tmp_path / "secret"
    (secret / "_rushes" / "talking-head" / "out").mkdir(parents=True)
    (secret / "_rushes" / "talking-head" / "out" / "master.mp4").write_bytes(b"x")
    os.symlink(secret, root / "linked")
    c = make_client(root)
    for path in (
        "/api/takes/..%2Fsecret/status",
        "/api/takes/%2e%2e/status",
        "/api/takes/linked/status",
        "/api/takes/_rushes/status",
        "/media/linked/talking-head/master",
        "/media/take1/..%2F..%2Fsecret/master",
        "/media/take1/talking-head/preview/..%2F..%2F..%2Fsecret%2F_rushes%2Ftalking-head%2Fout%2Fmaster.mp4",
        "/media/take1/talking-head/preview/out/../../../secret/_rushes/talking-head/out/master.mp4",
    ):
        r = c.get(path, headers=AUTH)
        assert r.status_code in (404, 400), (path, r.status_code)
        assert r.content != b"x"
    takes = c.get("/api/takes", headers=AUTH).json()["data"]
    assert [t["take"] for t in takes] == ["take1"]


def test_profile_must_be_a_name(root):
    c = make_client(root)
    for p in ("../x", "x.toml", "/etc/passwd"):
        r = c.get("/api/takes/take1/status", params={"profile": p}, headers=AUTH)
        assert r.status_code == 400 and r.json()["error"]["kind"] == "usage", p


def test_status_without_profile_uses_running_run(root):
    from rushes.serve.app import select_status_profile
    from rushes.serve.runs import Run, Runs

    newest = root / "take1" / "_rushes" / "vlog"
    running = root / "take1" / "_rushes" / "screen-tutorial"
    newest.mkdir(parents=True)
    running.mkdir()
    os.utime(newest, (200, 200))
    os.utime(running, (100, 100))
    runs = Runs(root)
    run = Run("live", "take1", "screen-tutorial", running.resolve(), [])
    runs._runs[run.run_id] = run

    assert select_status_profile("take1", root / "take1", runs, None) == "screen-tutorial"


def test_status_without_profile_uses_run_lock_held_by_another_process(root):
    from rushes.cache import RunLock
    from rushes.serve.app import select_status_profile
    from rushes.serve.runs import Runs

    active = root / "take1" / "_rushes" / "screen-tutorial"
    newest = root / "take1" / "_rushes" / "vlog"
    active.mkdir(parents=True)
    newest.mkdir()
    os.utime(active, (100, 100))
    os.utime(newest, (200, 200))

    with RunLock(active):
        os.utime(active, (100, 100))
        assert select_status_profile("take1", root / "take1", Runs(root), None) == "screen-tutorial"


def test_status_without_profile_ignores_stale_unlocked_lock_file(root):
    from rushes.serve.app import select_status_profile
    from rushes.serve.runs import Runs

    stale = root / "take1" / "_rushes" / "screen-tutorial"
    newest = root / "take1" / "_rushes" / "vlog"
    stale.mkdir(parents=True)
    newest.mkdir()
    (stale / ".lock").write_text("123")
    os.utime(stale, (100, 100))
    os.utime(newest, (200, 200))

    assert select_status_profile("take1", root / "take1", Runs(root), None) == "vlog"


def test_status_without_profile_excludes_exited_in_memory_run(root):
    from rushes.serve.app import select_status_profile
    from rushes.serve.runs import Run, Runs

    exited = root / "take1" / "_rushes" / "screen-tutorial"
    newest = root / "take1" / "_rushes" / "vlog"
    exited.mkdir(parents=True)
    newest.mkdir()
    os.utime(exited, (100, 100))
    os.utime(newest, (200, 200))
    runs = Runs(root)
    run = Run("exited", "take1", "screen-tutorial", exited.resolve(), [], exited=True)
    runs._runs[run.run_id] = run

    assert select_status_profile("take1", root / "take1", runs, None) == "vlog"


def test_status_without_profile_uses_most_recent_run_folder(root):
    from rushes.serve.app import select_status_profile
    from rushes.serve.runs import Runs

    old = root / "take1" / "_rushes" / "talking-head"
    newest = root / "take1" / "_rushes" / "vlog"
    old.mkdir(parents=True)
    newest.mkdir()
    os.utime(old, (100, 100))
    os.utime(newest, (200, 200))

    assert select_status_profile("take1", root / "take1", Runs(root), None) == "vlog"


def test_status_without_profile_uses_default_when_take_has_no_run(root):
    from rushes.serve.app import select_status_profile
    from rushes.serve.runs import Runs

    assert select_status_profile("take1", root / "take1", Runs(root), None) == "talking-head"


def test_preview_only_media_under_out_or_work(root):
    run = root / "take1" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "out" / "contact.jpg").write_bytes(b"jpg")
    (run / "state.json").write_text("{}")
    (run / "out" / "qa.json").write_text("{}")
    c = make_client(root)
    assert c.get("/media/take1/talking-head/preview/out/contact.jpg", headers=AUTH).content == b"jpg"
    assert c.get("/media/take1/talking-head/preview/state.json", headers=AUTH).status_code == 404
    assert c.get("/media/take1/talking-head/preview/out/qa.json", headers=AUTH).status_code == 404


# ------------------------------------------------------------------------------------------------ parity with the CLI


def _cli(argv, capsys) -> dict:
    capsys.readouterr()
    main([*argv, "--json"])
    return json.loads(capsys.readouterr().out)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_parity_with_cli(served, capsys):
    c = make_client(served)
    take = str(served / "take")
    cases = [
        ("/api/takes/take/status", ["status", take, "--profile", "talking-head"]),
        ("/api/takes/take/review-pack", ["review-pack", take, "--profile", "talking-head"]),
        ("/api/takes/take/signoff", ["signoff", "status", take, "--profile", "talking-head"]),
        ("/api/contract", ["contract"]),
    ]
    for path, argv in cases:
        got = c.get(path, headers=AUTH)
        want = _cli(argv, capsys)
        assert got.status_code == 200, (path, got.text[:300])
        assert got.json() == want, path
    takes = c.get("/api/takes", headers=AUTH).json()["data"]
    assert takes[0]["take"] == "take" and takes[0]["runs"][0]["status"] == "done" and takes[0]["runs"][0]["master"]


def test_contract_serve_section(root, capsys):
    env = _cli(["contract"], capsys)
    sv = env["data"]["serve"]
    caps = sv["capabilities"]
    assert caps["feedback"] is True and caps["outputs"] is True and caps["frame_history"] is True and "draft" in caps
    paths = {(e["method"], e["path"]) for e in sv["endpoints"]}
    assert ("GET", "/api/takes/{take}/status") in paths and ("WS", "/api/events/{take}") in paths
    c = make_client(root, client=("169.254.1.30", 5000), host="169.254.1.20")
    remote = c.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert remote["open_folder"] is False
    assert "scan_ocr" not in remote and "scan_gitleaks" not in remote
    c = make_client(root)
    local = c.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]
    assert isinstance(local["scan_ocr"], bool) and isinstance(local["scan_gitleaks"], bool)
    assert c.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]["open_folder"] is True
    assert c.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]["signoff"] is True


def test_openapi_lists_every_route(root):
    import yaml

    from rushes.serve.spec import ENDPOINTS

    spec = yaml.safe_load((Path(__file__).resolve().parents[1] / "docs" / "reference" / "serve-api.yaml").read_text())
    assert spec["openapi"].startswith("3.1")
    assert {"checking", "waiting"} <= set(spec["components"]["schemas"]["Run"]["properties"]["state"]["enum"])
    app = make_client(root).app
    routes = {r.path for r in app.routes if hasattr(r, "path") and r.path not in ("/", "")}
    spec_paths = set(spec["paths"])
    spec_paths |= {p.replace("{path}", "{path:path}") for p in spec_paths}
    assert routes <= spec_paths, routes - spec_paths
    for m, p, _ in ENDPOINTS:
        assert p in spec["paths"], p
        assert (m.lower() if m != "WS" else "get") in spec["paths"][p], (m, p)


# ------------------------------------------------------------------------------------------------ sign-off, feedback


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_signoff_post_signs_and_409_when_locked(served):
    from rushes.cache import RunLock

    c = make_client(served)
    r = c.post("/api/takes/take/signoff/cut", json={"profile": "talking-head", "note": "pieces ok"}, headers=AUTH)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["signed"] == "cut" and d["groups"][0]["state"] == "signed" and d["groups"][0]["note"] == "pieces ok"
    r = c.post("/api/takes/take/signoff/package", json={}, headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["kind"] == "usage"  # out of order
    with RunLock(served / "take" / "_rushes" / "talking-head"):
        r = c.post("/api/takes/take/signoff/look", json={}, headers=AUTH)
    assert r.status_code == 409 and r.json()["error"]["kind"] == "locked" and r.json()["error"]["fix"]
    assert c.post("/api/takes/take/signoff/nope", json={}, headers=AUTH).status_code == 404


def test_feedback_live_and_apply_without_a_file_names_the_fix(root):
    c = make_client(root)
    assert c.get("/api/takes/take1/feedback", headers=AUTH).status_code == 200
    r = c.post("/api/takes/take1/feedback/apply", json={}, headers=AUTH)
    assert r.status_code == 400 and r.json()["error"]["fix"]  # no feedback.json yet (and no run)


def test_draft_tier_body_rules(root):
    from rushes.cli import build_parser
    from rushes.serve.spec import capabilities

    c = make_client(root)
    if not capabilities(build_parser())["draft"]:
        assert c.post("/api/takes/take1/run", json={"tier": "draft"}, headers=AUTH).status_code == 501
        return
    for body in ({"tier": "draft", "to": "cut"}, {"tier": "draft", "only": ["cut"]}, {"tier": "draft", "height": 1080}):
        assert c.post("/api/takes/take1/run", json=body, headers=AUTH).status_code == 400, body


def test_run_body_validated(root):
    c = make_client(root)
    for body in ({"to": "nope"}, {"only": "cut"}, {"set": ["novalue"]}, {"tier": "x"}, {"profile": "../x"}):
        r = c.post("/api/takes/take1/run", json=body, headers=AUTH)
        assert r.status_code == 400, body
    assert c.post("/api/takes/take1/run", content=b"[1]", headers={**AUTH, "Content-Type": "application/json"}).status_code == 400
    assert c.post("/api/takes/take1/rerun", json={"profile": "talking-head"}, headers=AUTH).status_code == 400


# ------------------------------------------------------------------------------------------------ data, qa, open


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_data_words_edl_qa(served):
    c = make_client(served)
    edl = c.get("/api/takes/take/data/edl", headers=AUTH).json()
    assert edl["ok"] and edl["command"] == "serve data" and edl["data"]["pieces"]
    words = c.get("/api/takes/take/data/words", headers=AUTH).json()["data"]
    assert words["words"][0][2]
    qa = c.get("/api/takes/take/qa", headers=AUTH).json()
    assert qa["ok"] and qa["data"]
    assert c.get("/api/takes/take/data/secrets", headers=AUTH).status_code == 404


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_check_results_of_a_video_with_a_storyboard_load(served):
    file = next((served / "take" / "_rushes").glob("*/out/qa.json"))
    before = file.read_bytes()
    qa = json.loads(before)
    qa["info"] = (qa.get("info") or {}) | {"storyboard_match": {"faults": 0, "differences": [], "how": [], "states": {}}}
    try:
        file.write_text(json.dumps(qa), encoding="utf-8")
        # in a process of its own, as a studio that was just started and has not made a video yet
        code = "import sys; from pathlib import Path; from tests.test_serve_api import AUTH, make_client; "
        code += "print(make_client(Path(sys.argv[1])).get('/api/takes/take/qa', headers=AUTH).text)"
        got = subprocess.run(
            [sys.executable, "-c", code, str(served)], capture_output=True, text=True, cwd=Path(__file__).parents[1]
        )
        assert got.stdout, got.stderr[-2000:]
        qa = json.loads(got.stdout.splitlines()[-1])
        assert qa["ok"] and qa["data"]["info"]["storyboard_match"]["faults"] == 0
    finally:
        file.write_bytes(before)


def test_data_missing_has_fix(root):
    r = make_client(root).get("/api/takes/take1/data/edl", headers=AUTH)
    assert r.status_code == 404 and "--to cut" in r.json()["error"]["fix"]


def test_open_folder(root, monkeypatch):
    import rushes.serve.app as A

    opened = []
    monkeypatch.setattr(A, "launch_folder", lambda p: opened.append(p))
    run = root / "take1" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    c = make_client(root)
    r = c.post("/api/takes/take1/open", json={"profile": "talking-head", "what": "out"}, headers=AUTH)
    assert r.status_code == 200 and r.json()["data"]["path"] == str((run / "out").resolve())
    assert opened == [(run / "out").resolve()]
    r = c.post("/api/takes/take1/open", json={"what": "take"}, headers=AUTH)
    assert r.status_code == 200 and opened[-1] == (root / "take1").resolve()
    assert c.post("/api/takes/take1/open", json={"what": "/etc"}, headers=AUTH).status_code == 400
    assert c.post("/api/takes/..%2F..%2Fetc/open", json={"what": "take"}, headers=AUTH).status_code == 404
    lan = make_client(root, host="169.254.1.20", client=("169.254.1.30", 5000))
    r = lan.post("/api/takes/take1/open", json={"what": "out"}, headers=AUTH)
    assert r.status_code == 403 and str(run) not in r.text and r.json()["error"]["file"] is None  # nothing disclosed
    r = lan.post("/api/takes/no-such-take/open", json={"what": "out"}, headers=AUTH)
    assert r.status_code == 403  # the loopback check comes first: no probing of take names either
    assert len(opened) == 2

    def missing(p):
        raise FileNotFoundError(2, "No such file", "xdg-open")

    monkeypatch.setattr(A, "launch_folder", missing)
    r = c.post("/api/takes/take1/open", json={"what": "out"}, headers=AUTH)
    assert r.status_code == 503 and r.json()["error"]["kind"] == "missing_tool"


# ------------------------------------------------------------------------------------------------ fix round 1


def test_set_keys_limited_to_the_safe_list(root):
    """The llm exfiltration attack: --set llm.base_url + llm.api_key_env would send any server env var anywhere."""
    c = make_client(root)
    for bad in (
        ["llm.base_url=http://evil.example", "llm.api_key_env=HOME"],
        ['plugins.allow=["x"]'],
        ["brand.logo=/etc/passwd"],
        ['stages.skip=["qa"]'],
    ):
        r = c.post("/api/takes/take1/run", json={"set": bad}, headers=AUTH)
        assert r.status_code == 400 and bad[0].split("=")[0] in r.json()["error"]["message"], bad
        r = c.post("/api/takes/take1/rerun", json={"stage": "cut", "set": bad}, headers=AUTH)
        assert r.status_code == 400, bad
    assert c.get("/api/runs", headers=AUTH).json()["data"] == []  # nothing started


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_signoff_note_starting_with_a_dash_is_a_value(served):
    c = make_client(served)
    r = c.post("/api/takes/take/signoff/cut", json={"note": "--profile=evil", "sample": "-x"}, headers=AUTH)
    assert r.status_code == 200, r.text
    g = r.json()["data"]["groups"][0]
    assert g["note"] == "--profile=evil" and g["sample"] == "-x"


def _escape_links(root, tmp_path):
    """Every file the API reads under a run folder, replaced by a symlink to a file outside the root."""
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "s.json").write_text('{"secret": true}')
    (secret / "s.bin").write_bytes(b"SECRET")
    run = root / "take1" / "_rushes" / "talking-head"
    for rel, target in (
        ("out/master.mp4", "s.bin"), ("work/draft/draft.mp4", "s.bin"), ("work/live/matte.jpg", "s.bin"),
        ("out/qa.json", "s.json"), ("work/words_out.json", "s.json"), ("work/edl.json", "s.json"),
        ("out/contact.jpg", "s.bin"), ("state.json", "s.json"),
    ):  # fmt: skip
        (run / rel).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(secret / target, run / rel)
    os.symlink(secret / "s.bin", root / "take1" / "linked.mp4")
    return run


def test_symlink_escape_refused_on_every_route(root, tmp_path):
    _escape_links(root, tmp_path)
    c = make_client(root)
    for path in (
        "/media/take1/talking-head/master",
        "/media/take1/talking-head/draft",
        "/media/take1/talking-head/live/matte.jpg",
        "/media/take1/talking-head/preview/out/contact.jpg",
        "/api/takes/take1/qa",
        "/api/takes/take1/data/words",
        "/api/takes/take1/data/edl",
        "/api/takes/take1/data/peaks",
        "/media/take1/talking-head/beforeafter/render?at=1",
    ):
        r = c.get(path, headers=AUTH)
        assert r.status_code == 404, (path, r.status_code)
        assert b"SECRET" not in r.content and b"secret" not in r.content, path
    t = c.get("/api/takes", headers=AUTH).json()["data"][0]
    assert "linked.mp4" not in t["videos"] and all(s["file"] != "linked.mp4" for s in t["sources"])
    assert t["runs"][0]["master"] is False and t["runs"][0]["status"] == "none"


def test_symlinked_run_folder_parts_refused(root, tmp_path):
    """A link on a folder (work/ itself) is caught too: resolution covers every component."""
    secret = tmp_path / "secretwork"
    (secret / "live").mkdir(parents=True)
    (secret / "live" / "x.jpg").write_bytes(b"SECRET")
    run = root / "take1" / "_rushes" / "talking-head"
    run.mkdir(parents=True)
    os.symlink(secret, run / "work")
    r = make_client(root).get("/media/take1/talking-head/live/x.jpg", headers=AUTH)
    assert r.status_code == 404 and b"SECRET" not in r.content


# ------------------------------------------------------------------------------------------------ fix round 2


def test_post_content_type_parsed_exactly(root):
    c = make_client(root)
    for ct in ("application/jsonp", "application/json-patch+json", "application/jsonx; charset=utf-8", "text/json"):
        r = c.post("/api/takes/take1/feedback", content=b"{}", headers={**AUTH, "Content-Type": ct})
        assert r.status_code == 415, ct
    for ct in ("application/json", "Application/JSON; charset=utf-8", "application/json ;charset=UTF-8"):
        r = c.post("/api/takes/take1/feedback", content=b"{}", headers={**AUTH, "Content-Type": ct})
        assert r.status_code == 200, ct  # past the guard: an empty feedback document is saved


def test_open_confines_only_the_chosen_target(root, tmp_path, monkeypatch):
    """what=take opens the take even when its run folder is a link out of the root (which itself stays refused)."""
    import rushes.serve.app as A

    opened = []
    monkeypatch.setattr(A, "launch_folder", lambda p: opened.append(p))
    outside = tmp_path / "elsewhere"
    (outside / "out").mkdir(parents=True)
    (root / "take1" / "_rushes").mkdir(parents=True, exist_ok=True)
    os.symlink(outside, root / "take1" / "_rushes" / "talking-head")
    c = make_client(root)
    r = c.post("/api/takes/take1/open", json={"what": "take"}, headers=AUTH)
    assert r.status_code == 200 and opened == [(root / "take1").resolve()]
    for what in ("run", "out"):
        assert c.post("/api/takes/take1/open", json={"what": what}, headers=AUTH).status_code == 404, what
    assert c.post("/api/takes/take1/open", json={"what": "nope"}, headers=AUTH).status_code == 400


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_status_serves_lane_and_waits_on_per_stage(served):
    """ADR 0020: the GUI draws lanes from GET /api/takes/{take}/status: each stage's lane, what it waited on, and the
    derived graph."""
    from rushes.pipeline import STAGE_NAMES

    c = make_client(served)
    r = c.get("/api/takes/take/status", headers=AUTH)
    assert r.status_code == 200, r.text[:300]
    data = r.json()["data"]
    assert data["schedule"]["mode"] == "dag"
    assert set(data["schedule"]["deps"]["analyze"]) == {"ingest"}
    for s in STAGE_NAMES:
        row = data["stages"][s]
        assert row["lane"] == "cpu" and row["waits_on"] == [] and row["schedule"] == "done", (s, row)


def test_studio_choices_across_ports(root, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    url = "/api/studio/choices"
    first = make_client(root)
    assert first.post(url, json={}).status_code == 401
    for store, values in [
        ("devices", {"take1": {"render": "gpu"}}),
        ("profiles", {"wide": {"answers": {"name": "wide"}, "set": {}}}),
    ]:
        body = {"store": store, "values": values}
        assert first.post(url, headers=AUTH, json=body).status_code == 200
        port = PORT + 1
        cfg = Config(root=root, token=TOKEN, hosts=allowed_hosts("127.0.0.1", port), port=port)
        second = TestClient(build_app(cfg), base_url=f"http://127.0.0.1:{port}")
        assert second.post(url, headers=AUTH, json={"store": store}).json()["data"] == values
    stale = {"store": "devices", "values": {"take1": {"render": "cpu"}, "other": {}}, "migrate": True}
    assert second.post(url, headers=AUTH, json=stale).json()["data"] == {"take1": {"render": "gpu"}, "other": {}}
    assert second.post(url, headers=AUTH, json={"store": "devices", "values": {"take1": {}}}).json()["data"]["take1"] == {}
    assert first.post(url, headers=AUTH, json={"store": "devices", "values": {"take1": {"render": "bad"}}}).status_code == 400
    assert not (tmp_path / "settings.toml").exists()


def test_devices_follow_the_root_but_saved_profiles_follow_the_user(root, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    other = tmp_path / "other"
    other.mkdir()
    first, second = make_client(root), make_client(other)
    url = "/api/studio/choices"
    for store, values in [("devices", {"take1": {"skin": "cpu"}}), ("profiles", {"wide": {"answers": {}, "set": {}}})]:
        assert first.post(url, headers=AUTH, json={"store": store, "values": values}).status_code == 200
        assert second.post(url, headers=AUTH, json={"store": store}).json()["data"] == (values if store == "profiles" else {})


def test_desktop_replaces_install_commands_in_diagnostics_only(monkeypatch):
    from rushes.serve.app import _ok

    command = "pip install 'rushes[cut]'"
    data = {"message": command, "fix": command, "warnings": [command], "title": command}
    assert json.loads(_ok("test", data).body)["data"] == data
    monkeypatch.setenv("RUSHES_DESKTOP", "external")
    shown = json.loads(_ok("test", data).body)["data"]
    assert shown.pop("title") == command
    assert "pip install" not in str(shown)


def test_the_studio_says_that_it_drew(root):
    """The desktop app must not take a loaded but empty page for an open studio (desktop/core/src/drawn.rs)."""
    client, url = make_client(root), "/api/studio/shown"
    assert client.get(url).status_code == client.post(url, json={}).status_code == 401
    assert client.get("/", headers=AUTH).status_code == 200  # the page alone says nothing
    assert client.get(url, headers=AUTH).json()["data"] == {"shown": False}
    assert client.post(url, headers=AUTH, json={"shown": False}).status_code == 400
    assert client.post(url, headers=AUTH, json={}).json()["data"] == {"shown": True}
    assert client.get(url, headers=AUTH).json()["data"] == {"shown": True}
