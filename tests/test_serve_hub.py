"""The studio's routes for shared styles (#825): the same steps as the commands, behind the same guard."""

import io
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import hub, hub_styles  # noqa: E402
from rushes.profile_builder import user_profiles_dir  # noqa: E402
from rushes.serve.runs import Runs  # noqa: E402
from tests.hub_fake import TOKEN, drip  # noqa: E402
from tests.test_serve_api import AUTH, BASE, make_client  # noqa: E402

REF = "example/quick-cuts"
ONE = f"/api/hub/styles/{REF}"
PAGE = {**AUTH, "Origin": BASE}


@pytest.fixture
def api(fake_hub, tmp_path):
    root = tmp_path / "root"
    (root / "take1").mkdir(parents=True)
    (root / "take1" / "take.mp4").write_bytes(b"\x00" * 10)
    return make_client(root)


def _get(api, path, status=200):
    r = api.get(path, headers=AUTH)
    assert r.status_code == status, r.text
    return r.json()["data"]


def _post(api, path, body=None, status=200, headers=AUTH):
    r = api.post(path, json=body or {}, headers=headers)
    assert r.status_code == status, r.text
    return r.json()["data"]


def _sign_in(api):
    seen = _post(api, "/api/hub/signin")
    for _ in range(100):
        s = _get(api, "/api/hub")
        if s["signin"]["state"] != "waiting":
            break
        time.sleep(0.1)
    assert s["signin"]["state"] == "done" and s["handle"] == "example", s
    return seen


def test_every_route_needs_the_token_and_the_own_page(api, fake_hub):
    from rushes.serve.spec import ENDPOINTS

    ours = [(m, p) for m, p, _ in ENDPOINTS if p.startswith("/api/hub") or p.split("/")[-1] in ("update", "publish")]
    ours.append(("POST", "/api/profiles/{profile}/remove"))
    assert len(ours) == 17
    for m, p in ours:
        p = p.format(handle="example", name="quick-cuts", profile="mine")
        assert api.request(m, p, json={} if m == "POST" else None).status_code == 401, p
        assert (
            api.request(m, p, json={} if m == "POST" else None, headers=AUTH | {"Origin": "https://evil.example"}).status_code
            == 403
        ), p
        if m == "POST":
            assert api.post(p, content=b"{}", headers=AUTH | {"Content-Type": "text/plain"}).status_code == 415, p
    assert fake_hub.asked == []


def test_look_get_update_remove(api, fake_hub):
    assert _get(api, "/api/hub")["enabled"] and fake_hub.asked == []  # the state asks nobody
    assert _get(api, "/api/hub/styles?q=quick&kind=camera&sort=new")["styles"][0]["id"] == REF
    d = _get(api, ONE)
    assert d["versions"][0]["version"] == 1 and d["ratings"][0]["handle"] == "sam" and d["yours"] == []
    plan = _post(api, f"{ONE}/get", {"name": "mine"})
    assert plan["done"] is False and plan["changes"] and plan["question"] and not hub_styles.mine()
    assert _post(api, f"{ONE}/get", {"name": "mine", "yes": True})["done"] and _get(api, ONE)["yours"] == ["mine"]
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    assert _get(api, "/api/hub/updates")["profiles"][0]["newest"] == 2
    assert _post(api, "/api/profiles/mine/update")["to"] == 2 and hub_styles.mine() == {"mine": f"{REF}@1"}
    assert _post(api, "/api/profiles/mine/update", {"yes": True})["done"] and hub_styles.mine() == {"mine": f"{REF}@2"}
    assert _post(api, f"{ONE}/fork", {"name": "own", "yes": True})["done"]
    assert _post(api, "/api/profiles/mine/remove", {"yes": True})["done"] and not hub_styles.mine()
    _post(api, "/api/profiles/talking-head/remove", {"yes": True}, 400)


def test_wrong_fields_are_refused(api, fake_hub):
    for path, body in (
        (f"{ONE}/get", {"yes": "true"}),
        (f"{ONE}/get", {"path": "/etc"}),
        (f"{ONE}/get", {"version": True}),
        (f"{ONE}/get", {"version": -1}),
        (f"{ONE}/get", {"name": "../evil"}),
        (f"{ONE}/fork", {}),
        (f"{ONE}/rating", {"stars": 9}),
        ("/api/hub/styles/con/aux/get", {}),
        ("/api/hub", {"enabled": 1}),
        ("/api/profiles/%2e%2e%2fx/publish", {}),
        ("/api/profiles/nothing/publish", {}),
    ):
        r = api.post(path, json=body, headers=AUTH)
        assert r.status_code in (400, 404, 409), (path, r.text)
    for q in ("kind=x", "sort=x", "page=0", "page=99", "page=1e3"):
        _get(api, f"/api/hub/styles?{q}", 400)
    assert not [1 for m, *_ in fake_hub.asked if m != "GET"] and not list(user_profiles_dir().iterdir())


def test_the_state_of_the_hub_is_a_word_for_the_page(api, fake_hub):
    page = (404, b"<html>", None)
    fake_hub.answers["/hub/v1/profiles"] = page
    fake_hub.answers["/hub/v1/index.json"] = page
    r = api.get("/api/hub/styles", headers=AUTH)
    assert r.status_code == 503 and r.json()["data"]["code"] == "closed" and "not open yet" in r.json()["error"]["message"]
    assert _post(api, f"{ONE}/rating", {"stars": 4}, 409)["code"] == "signed_out"
    assert _post(api, "/api/hub", {"enabled": False})["enabled"] is False
    n = len(fake_hub.asked)
    assert _get(api, "/api/hub/styles", 409)["code"] == _get(api, f"{ONE}/poster.jpg", 409)["code"] == "off"
    assert len(fake_hub.asked) == n
    _post(api, "/api/hub", {"enabled": True})
    fake_hub.answers.clear()
    fake_hub.close()
    assert _get(api, "/api/hub/styles", 503)["code"] == "unreachable" and _get(api, "/api/takes")


def test_the_page_never_gets_the_sign_in(api, fake_hub):
    seen = [_sign_in(api)]
    assert seen[0]["code"] == "BCDF-GHJK" and seen[0]["link"].startswith(fake_hub.url)
    for path in ("/api/hub", "/api/hub/styles", ONE, "/api/hub/updates", "/api/contract"):
        seen.append(api.get(path, headers=AUTH).text)
    assert TOKEN not in str(seen) and "d" * 43 not in str(seen)
    assert _post(api, "/api/hub/signout")["signed_out"] and _get(api, "/api/hub")["handle"] == ""


def test_publishing_from_the_page(api, fake_hub):
    _sign_in(api)
    f = user_profiles_dir() / "my-show.toml"
    f.write_text('description = "My show"\nextends = "talking-head"\n[cut]\nmax_pause = 0.4\n[scan]\nwords = ["zanzibar"]\n')
    look = _post(api, "/api/profiles/my-show/publish", {"good_for": "talks"})
    assert look["file"] and look["left_out"][0]["key"] == "scan.words" and "zanzibar" not in str(look)
    path, good = "/api/profiles/my-show/publish", {"good_for": "talks", "seen": look["seen"], "confirm": "example/my-show"}
    assert _post(api, path, good, 403)["code"] == "confirm"  # not from the page
    assert _post(api, path, good | {"confirm": "yes"}, 403, PAGE)["code"] == "confirm"
    assert _post(api, path, good | {"seen": "0" * 64}, 409, PAGE)["code"] == "changed"
    assert _post(api, path, good | {"good_for": "other"}, 409, PAGE)["code"] == "changed"
    _post(api, path, good | {"yes": True}, 400, PAGE)
    assert not [1 for m, p, *_ in fake_hub.asked if m == "POST" and "/device" not in p]
    assert _post(api, path, good, 200, PAGE)["created"] and 1 in fake_hub.styles["example/my-show"]
    assert _post(api, "/api/hub/styles/example/my-show/withdraw", {})["done"] is False
    assert _post(api, "/api/hub/styles/example/my-show/withdraw", {"yes": True})["done"]


def test_rate_and_report(api, fake_hub):
    fake_hub.add("sam/loud@1")
    _sign_in(api)
    assert (
        _post(api, "/api/hub/styles/sam/loud/rating", {"stars": 4, "aspects": {"pacing": "well"}, "good": "calm"})["version"] == 1
    )
    assert _post(api, "/api/hub/styles/sam/loud/report", {"reason": "spam"})["done"]


def test_a_picture_comes_from_here(api, fake_hub):
    from PIL import Image

    path, raw = f"/hub/v1/previews/{'a' * 64}/poster", io.BytesIO()
    Image.new("RGB", (64, 36), "red").save(raw, "PNG")
    fake_hub.answers[f"/hub/v1/profiles/{REF}"] = (200, fake_hub.card(REF) | {"preview": {"poster": path}}, None)
    fake_hub.answers[path] = (200, raw.getvalue(), {"Content-Type": "text/html"})
    r = api.get(f"{ONE}/poster.jpg", headers=AUTH)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    n = len(fake_hub.asked)
    api.get(f"{ONE}/poster.jpg", headers=AUTH)
    assert len(fake_hub.asked) == n


def test_try_starts_a_draft_with_the_style(fake_hub, tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "take1").mkdir(parents=True)
    seen = []

    class View:
        def view(self):
            return {"run_id": "r"}

    runs = Runs(root)
    monkeypatch.setattr(
        runs, "start", lambda take, prof, out, argv, events: seen.append((take, prof, out, argv, events)) or View()
    )
    api = make_client(root, runs=runs)
    d = _post(api, f"{ONE}/try", {"take": "take1"}, 202)
    assert d["run_id"] == "r" and d["profile"] == "example--quick-cuts" and not list(user_profiles_dir().iterdir())
    take, prof, out, argv, events = seen[0]
    assert (
        argv == ["run", str(Path(root).resolve() / "take1"), "--profile", f"hub:{REF}@1", "--tier", "draft"] and events is False
    )
    assert out.name == "example--quick-cuts"
    for bad in ("../x", "nope", ""):
        assert api.post(f"{ONE}/try", json={"take": bad}, headers=AUTH).status_code == 404


def test_a_slow_hub_holds_up_nothing_else(api, fake_hub, monkeypatch):
    monkeypatch.setattr(hub._ask, "__kwdefaults__", {**hub._ask.__kwdefaults__, "total": 3.0})
    fake_hub.answers["/hub/v1/profiles"] = drip(0.05)
    with api:
        many = [threading.Thread(target=lambda: api.get("/api/hub/styles", headers=AUTH)) for _ in range(12)]
        for t in many:
            t.start()
        time.sleep(0.3)
        start = time.monotonic()
        assert _get(api, "/api/profiles")
        assert _get(api, "/api/takes")
        assert time.monotonic() - start < 2
        for t in many:
            t.join(30)


def test_an_agent_session_cannot_use_them_to_write(api, fake_hub, monkeypatch):
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    for path, body in ((f"{ONE}/get", {"yes": True}), ("/api/hub/signin", {}), ("/api/hub", {"enabled": False})):
        assert _post(api, path, body, 403)["code"] == "agent"
