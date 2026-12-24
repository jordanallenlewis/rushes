"""The studio's routes for shared styles (#825): the same steps as the commands, behind the same guard."""

import io
import re
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import hub, hub_styles  # noqa: E402
from rushes.profile_builder import user_profiles_dir  # noqa: E402
from rushes.serve.runs import Runs  # noqa: E402
from tests.hub_fake import TOKEN, drip, when  # noqa: E402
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


def _post(api, path, body=None, status=200, headers=PAGE):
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

    ours = [(m, p) for m, p, _ in ENDPOINTS if p.startswith("/api/hub") or p.split("/")[-1] in ("update", "publish", "back")]
    ours.append(("POST", "/api/profiles/{profile}/remove"))
    assert len(ours) == 26
    for m, p in ours:
        p = p.format(handle="example", name="quick-cuts", profile="mine", id="c1")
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
        r = api.post(path, json=body, headers=PAGE)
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
    assert _post(api, "/api/hub/signout") == {"signed_out": True, "told": True} and _get(api, "/api/hub")["handle"] == ""


ACCOUNT = [
    ("GET", "/api/hub/account"),
    ("POST", "/api/hub/signin"),
    ("POST", "/api/hub/signout"),
    ("POST", f"{ONE}/rating"),
    ("POST", f"{ONE}/rating/remove"),
    ("POST", f"{ONE}/comments"),
    ("POST", "/api/hub/comments/c1/remove"),
    ("POST", f"{ONE}/report"),
    ("POST", f"{ONE}/withdraw"),
    ("POST", "/api/profiles/mine/publish"),
]


def test_the_account_is_for_this_computer_only(fake_hub, tmp_path):
    """A studio that is open to the network (``--host``): the person at the computer, and a device with the same link."""
    at = "192.168.7.20"
    page = AUTH | {"Origin": BASE.replace("127.0.0.1", at)}
    (tmp_path / "root").mkdir()
    owner = make_client(tmp_path / "root", at, (at, 50000))  # its own address: only this computer can come from there
    _post(owner, "/api/hub/signin", headers=page)
    for _ in range(100):
        if _get(owner, "/api/hub")["handle"]:
            break
        time.sleep(0.1)
    assert _get(owner, "/api/hub")["here"] is True and _get(owner, "/api/hub/account")["handle"] == "example"
    other = make_client(tmp_path / "root", at, ("192.168.7.31", 50000))
    n = len(fake_hub.asked)
    seen = _get(other, "/api/hub")
    assert (seen["here"], seen["handle"], seen["signin"], seen["account_page"], seen["shared"]) == (False, "", None, "", {})
    for m, p in ACCOUNT:
        r = other.request(m, p, json={} if m == "POST" else None, headers=page)
        assert (r.status_code, r.json()["data"]["code"]) == (403, "not_here"), p
        assert "example" not in r.json()["error"]["message"] and TOKEN not in r.text, p
    assert len(fake_hub.asked) == n and TOKEN in fake_hub.tokens and hub.account() == "example"
    assert _get(other, ONE)["id"] == REF  # looking and getting go on


def test_no_page_elsewhere_reads_the_account_or_changes_it(api, fake_hub):
    _sign_in(api)
    n = len(fake_hub.asked)
    for m, p in [*ACCOUNT, ("GET", "/api/hub"), ("POST", "/api/hub")]:
        body = {} if m == "POST" else None
        for head in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "http://127.0.0.1:9999"}):
            r = api.request(m, p, json=body, headers=(PAGE if m == "POST" else AUTH) | head)
            assert r.status_code == 403 and '"handle"' not in r.text, (p, head)
        assert api.request(m, p, json=body, headers=PAGE | {"Host": "evil.example"}).status_code == 421, p
        assert api.request(m, p, json=body, headers={"Origin": BASE}).status_code == 401, p
    assert len(fake_hub.asked) == n and hub.account() == "example"


def test_the_account_page_asks_whether_the_sign_in_still_counts(api, fake_hub):
    _sign_in(api)
    fake_hub.answers["/hub/v1/me"] = (200, {"handle": "example", "may_write": False, "since": "2026-12-01T10:00:00Z"}, None)
    assert _get(api, "/api/hub/account") == {"handle": "example", "may_write": False, "since": "2026-12-01T10:00:00Z"}
    fake_hub.answers["/hub/v1/me"] = (503, {"error": "resting", "message": "x"}, None)
    assert _get(api, "/api/hub/account", 503)["code"] == "resting" and _get(api, "/api/hub")["handle"] == "example"
    fake_hub.answers["/hub/v1/me"] = (401, {"error": "bad_token", "message": "x"}, None)
    assert _get(api, "/api/hub/account", 409)["code"] == "signed_out" and _get(api, "/api/hub")["handle"] == ""


@pytest.mark.parametrize(("error", "why"), [("access_denied", "access_denied"), ("expired_token", "expired_token")])
def test_a_sign_in_that_ends_without_one_says_why_in_a_word(api, fake_hub, error, why):
    fake_hub.answers["/hub/v1/device/token"] = (400, {"error": error, "message": "x"}, None)
    _post(api, "/api/hub/signin")
    for _ in range(100):
        s = _get(api, "/api/hub")["signin"]
        if s["state"] != "waiting":
            break
        time.sleep(0.1)
    assert (s["state"], s["why"], s["code"], s["link"]) == ("failed", why, "", "")


def test_a_wait_without_an_answer_is_said_and_goes_on(api, fake_hub):
    fake_hub.answers["/hub/v1/device/token"] = (503, b"<html>", None)
    _post(api, "/api/hub/signin")
    for _ in range(50):
        s = _get(api, "/api/hub")["signin"]
        if s["offline"]:
            break
        time.sleep(0.1)
    assert s["state"] == "waiting" and s["offline"] is True and s["code"] == "BCDF-GHJK"
    _post(api, "/api/hub/signout")


def test_publishing_from_the_page(api, fake_hub):
    _sign_in(api)
    f = user_profiles_dir() / "my-show.toml"
    f.write_text('description = "My show"\nextends = "talking-head"\n[cut]\nmax_pause = 0.4\n[scan]\nwords = ["zanzibar"]\n')
    look = _post(api, "/api/profiles/my-show/publish", {"good_for": "talks"})
    assert look["file"] and look["left_out"][0]["key"] == "scan.words" and "zanzibar" not in str(look)
    path, good = "/api/profiles/my-show/publish", {"good_for": "talks", "seen": look["seen"], "confirm": "example/my-show"}
    assert _post(api, path, good, 403, AUTH)["code"] == "confirm"  # not from the page
    assert _post(api, path, good | {"confirm": "yes"}, 403, PAGE)["code"] == "confirm"
    assert _post(api, path, good | {"seen": "0" * 64}, 409, PAGE)["code"] == "changed"
    assert _post(api, path, good | {"good_for": "other"}, 409, PAGE)["code"] == "changed"
    _post(api, path, good | {"yes": True}, 400, PAGE)
    assert not [1 for m, p, *_ in fake_hub.asked if m == "POST" and "/device" not in p]
    assert look["description"] == "My show" and _get(api, "/api/hub")["shared"] == {}
    assert _post(api, path, good, 200, PAGE)["created"] and 1 in fake_hub.styles["example/my-show"]
    n = len(fake_hub.asked)
    assert _get(api, "/api/hub")["shared"] == {"my-show": {"style": "example/my-show", "version": 1}}
    assert len(fake_hub.asked) == n  # known here, nobody was asked
    assert _post(api, "/api/hub/styles/example/my-show/withdraw", {})["done"] is False
    assert _post(api, "/api/hub/styles/example/my-show/withdraw", {"yes": True})["done"]
    assert _get(api, "/api/hub")["shared"] == {}


def test_rate_and_report(api, fake_hub):
    fake_hub.add("sam/loud@1")
    _sign_in(api)
    assert (
        _post(api, "/api/hub/styles/sam/loud/rating", {"stars": 4, "aspects": {"pacing": "well"}, "good": "calm"})["version"] == 1
    )
    assert _post(api, "/api/hub/styles/sam/loud/report", {"reason": "spam"})["done"]


def test_a_picture_comes_from_here(api, fake_hub):
    from PIL import Image

    raw = io.BytesIO()
    Image.new("RGB", (64, 36), "red").save(raw, "PNG")
    fake_hub.posters[REF] = raw.getvalue()
    r = api.get(f"{ONE}/poster.jpg", headers=AUTH)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    n = len(fake_hub.asked)
    api.get(f"{ONE}/poster.jpg", headers=AUTH)
    assert len(fake_hub.asked) == n


def _with_preview(fake_hub, **preview):
    _, doc, _ = fake_hub.reply("GET", f"/hub/v1/profiles/{REF}", b"", {})
    fake_hub.answers[f"/hub/v1/profiles/{REF}"] = (200, doc | {"preview": preview}, None)


def test_a_clip_comes_from_here_in_parts(api, fake_hub):
    mp4 = b"\0\0\0\x20ftypisom" + bytes(range(200))
    fake_hub.clips[REF] = mp4
    _with_preview(fake_hub, clip=f"/hub/v1/previews/{'b' * 64}/clip")
    assert _get(api, ONE)["clip"] is True and _get(api, ONE)["poster"] is False
    r = api.get(f"{ONE}/clip.mp4", headers=AUTH)
    assert r.status_code == 200 and r.content == mp4 and r.headers["content-type"] == "video/mp4"
    assert r.headers["accept-ranges"] == "bytes" and r.headers["x-content-type-options"] == "nosniff"
    n = len(fake_hub.asked)
    for asked, want in (("bytes=0-3", mp4[:4]), ("bytes=100-", mp4[100:]), ("bytes=-5", mp4[-5:]), ("bytes=200-9999", mp4[200:])):
        r = api.get(f"{ONE}/clip.mp4", headers=AUTH | {"Range": asked})
        assert (r.status_code, r.content) == (206, want), asked
        assert r.headers["content-range"].endswith(f"/{len(mp4)}")
    assert api.get(f"{ONE}/clip.mp4", headers=AUTH | {"Range": "bytes=9999-"}).status_code == 416
    assert len(fake_hub.asked) == n
    _post(api, "/api/hub", {"enabled": False})
    assert _get(api, f"{ONE}/clip.mp4", 409)["code"] == "off"


def test_a_clip_is_the_listed_one_or_none(api, fake_hub):
    values = fake_hub.card(REF)["values_sha256"]
    path, good = f"/hub/v1/previews/{values}/clip", b"\0\0\0\x20ftypisom" + b"1" * 90
    assert _get(api, f"{ONE}/clip.mp4", 404)["code"] == "not_found"  # the list names none
    assert not [p for _, p, _, _ in fake_hub.asked if "previews" in p]
    for listed, sent in ((good, good[:-1] + b"2"), (good, good + b"3"), (b"<html><script>alert(1)</script>",) * 2):
        fake_hub.clips[REF], fake_hub.answers[path] = listed, (200, sent, {"Content-Type": "video/mp4"})
        fake_hub.sequence += 1
        hub._lately.clear()
        assert _get(api, f"{ONE}/clip.mp4", 502)["code"] == "bad_answer"
    fake_hub.clips[REF] = b"\0\0\0\x20ftyp" + b"\0" * hub.CLIP_BYTES  # one that large counts as none
    fake_hub.sequence += 1
    hub._lately.clear()
    assert _get(api, f"{ONE}/clip.mp4", 404)["code"] == "not_found"
    _with_preview(fake_hub, clip="https://evil.example/x")
    assert _get(api, ONE)["clip"] is False


def test_compare_with_a_profile_of_yours(api, fake_hub):
    d = _post(api, f"{ONE}/compare", {"with": "short-vertical"})
    rows = {c["key"]: c for c in d["changes"]}
    assert d["with"] == "short-vertical" and rows["cut.max_pause"]["from"] == 0.45 and rows["cut.max_pause"]["to"] == 1.5
    assert rows["cut.max_pause"]["label"] == "Longest pause kept (s)" and "render.width" in rows
    assert not list(user_profiles_dir().iterdir())
    for bad in ("", "nope", "../x", "hub:example/quick-cuts@1"):
        _post(api, f"{ONE}/compare", {"with": bad}, 400)


def test_back_after_an_update_keeps_your_own_changes(api, fake_hub):
    _post(api, f"{ONE}/get", {"name": "mine", "yes": True})
    assert _get(api, "/api/hub")["back"] == {}
    _post(api, "/api/profiles/mine/back", {}, 400)
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    _post(api, "/api/profiles/mine/update", {"yes": True})
    f = user_profiles_dir() / "mine.toml"
    f.write_text(f.read_text() + "\n[captions]\nsize = 0.07\n")
    assert _get(api, "/api/hub")["back"] == {"mine": 1}
    n = len(fake_hub.asked)
    d = _post(api, "/api/profiles/mine/back")
    assert (d["from"], d["version"]) == (2, 1) and hub_styles.mine() == {"mine": f"{REF}@1"}
    assert "size = 0.07" in f.read_text() and len(fake_hub.asked) == n
    assert _get(api, "/api/hub")["back"] == {}  # version 2 is newer, not older: update takes it again


def test_no_way_back_to_a_blocked_version(api, fake_hub):
    sha = fake_hub.add(f"{REF}@1")
    _post(api, f"{ONE}/get", {"name": "mine", "yes": True})
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    fake_hub.blocked[sha] = "harmful"
    _post(api, "/api/profiles/mine/update", {"yes": True})
    assert _get(api, "/api/hub")["back"] == {}
    _post(api, "/api/profiles/mine/back", {}, 400)


def test_comments_answers_and_reports(api, fake_hub):
    talk = f"{ONE}/comments"
    fake_hub.said = [
        {"id": "c1", "handle": "sam", "author": False, "text": "Nice\u202e<b>x</b>\n\nSecond line", "at": "2026-12-01T10:00:00Z",
         "replies": [{"id": "c2", "handle": None, "author": False, "text": None, "at": None}]},
        {"id": "c3", "handle": None, "author": True, "text": None, "at": None, "replies": []},
        {"id": "../x", "handle": "sam", "text": "bad id", "replies": []},
    ]  # fmt: skip
    [c] = _get(api, talk)["comments"]
    assert c["text"] == "Nice <b>x</b>\nSecond line" and c["replies"] == [] and c["handle"] == "sam"
    assert _post(api, talk, {"text": "Hello"}, 409)["code"] == "signed_out"
    _sign_in(api)
    done = _post(api, talk, {"text": "Thank you\nIt is slow on purpose", "reply_to": "c1"})
    assert done["comments"][0]["replies"][-1]["text"] == "Thank you\nIt is slow on purpose"
    assert done["comments"][0]["replies"][-1]["author"] is True
    for bad in ({"text": " "}, {"text": "x" * 1001}, {"text": "x\n" * 30}, {}, {"text": "a", "reply_to": "../x"},
                {"text": "see /" + "home/someone/secret.txt"}):  # fmt: skip
        r = api.post(talk, json=bad, headers=PAGE)
        assert r.status_code == 400, (bad, r.text)
    assert _post(api, "/api/hub/comments/c1/remove")["done"]
    assert _post(api, f"{ONE}/rating/remove")["done"]
    assert _post(api, f"{ONE}/report", {"reason": "spam", "type": "comment", "id": "c1"})["done"]
    import json

    sent = json.loads(fake_hub.asked[-1][3])
    assert (sent["type"], sent["target"]) == ("comment", "c1")
    for bad in ({"reason": "spam", "type": "person", "id": "sam"}, {"reason": "spam", "type": "comment"}):
        _post(api, f"{ONE}/report", bad, 400)


def test_the_styles_of_one_person(api, fake_hub):
    d = _get(api, "/api/hub/people/example")
    assert d["handle"] == "example" and [s["id"] for s in d["styles"]] == [REF]
    assert _get(api, "/api/hub/people/nobody", 404)["code"] == "not_found"
    _get(api, "/api/hub/people/NO", 400)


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
        assert api.post(f"{ONE}/try", json={"take": bad}, headers=PAGE).status_code == 404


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


def test_a_full_hub_says_when_to_come_back(api, fake_hub):
    fake_hub.answers[f"/hub/v1/profiles/{REF}/comments"] = (503, {"error": "busy", "message": "x"}, {"Retry-After": "90"})
    d = _get(api, f"{ONE}/comments", 503)
    assert (d["code"], d["retry_after"]) == ("busy", 90)


def test_waiting_answers_keep_their_word_and_their_time(api, fake_hub, monkeypatch):
    monkeypatch.setattr(hub.time, "sleep", lambda _s: None)
    for code, status in (("publishing_rests", 503), ("account_again", 429)):
        fake_hub.answers[f"/hub/v1/profiles/{REF}/comments"] = (status, {"error": code, "message": "x"}, {"Retry-After": "3600"})
        d = _get(api, f"{ONE}/comments", status)
        assert (d["code"], d["retry_after"]) == (code, 3600)
    fake_hub.answers["/hub/v1/device/token"] = (429, {"error": "account_again", "message": "x"}, {"Retry-After": "18000"})
    _post(api, "/api/hub/signin")
    for _ in range(100):
        s = _get(api, "/api/hub")["signin"]
        if s["state"] != "waiting":
            break
        time.sleep(0.05)
    assert s["state"] == "failed" and "deleted" in s["message"] and "Sign in again in 5 hours" in s["message"]


def test_a_sign_in_that_ends_during_the_answer_is_never_done_without_a_name(api, fake_hub, monkeypatch):
    from rushes import hub_cli

    go, state, ask = threading.Event(), hub_cli.state, hub.SignIn.ask

    def slow_state():
        d = state()
        go.set()
        time.sleep(0.5)  # the sign-in ends here
        return d

    monkeypatch.setattr(hub.SignIn, "ask", lambda s: go.wait(10) and ask(s))
    _post(api, "/api/hub/signin")
    monkeypatch.setattr(hub_cli, "state", slow_state)
    for _ in range(20):
        s = _get(api, "/api/hub")
        assert s["signin"]["state"] == "waiting" or s["handle"] == "example"
        if s["handle"]:
            break
    assert s["handle"] == "example"


# ---- who may ask
def _hub_routes():
    from rushes.serve.spec import ENDPOINTS

    ours = [
        (m, p)
        for m, p, _ in ENDPOINTS
        if p.startswith("/api/hub") or re.fullmatch(r"/api/profiles/{profile}/(update|publish|back|remove)", p)
    ]
    return [(m, p.format(handle="example", name="quick-cuts", profile="mine", id="c1")) for m, p in ours]


def test_every_post_comes_from_the_studios_own_page(api, fake_hub):
    """The token alone is what a program on this computer has: it does not act in the person's name."""
    _sign_in(api)
    fake_hub.asked.clear()
    bodies = {"/rating": {"stars": 4}, "/report": {"reason": "spam"}, "/comments": {"text": "Hello"}, "/withdraw": {"yes": True}}
    posts = [p for m, p in _hub_routes() if m == "POST"]
    assert len(posts) == 17
    for p in posts:
        body = next((v for k, v in bodies.items() if p.endswith(k)), {})
        assert _post(api, p, body, 403, AUTH)["code"] == "confirm", p
    assert fake_hub.asked == [] and _get(api, "/api/hub")["handle"] == "example"


def test_a_page_elsewhere_cannot_make_the_studio_ask_the_site(api, fake_hub, tmp_path):
    gets = [p for m, p in _hub_routes() if m == "GET"]
    assert len(gets) >= 8 and not any(p.endswith("/compare") for p in gets)
    for p in gets:
        for site in ("cross-site", "same-site"):
            r = api.get(p, headers=AUTH | {"Sec-Fetch-Site": site})
            assert r.status_code == 403, (p, site)
    assert api.get(f"{ONE}/compare?with=short-vertical", headers=AUTH).status_code in (404, 405)
    assert fake_hub.asked == []
    for site in ("same-origin", "none"):
        assert api.get("/api/hub/styles", headers=AUTH | {"Sec-Fetch-Site": site}).status_code == 200


def test_while_the_site_is_closed_the_studio_asks_nothing(api, fake_hub, monkeypatch):
    monkeypatch.delenv("RUSHES_HUB_URL")
    monkeypatch.setattr(hub, "OPEN", False)
    monkeypatch.setattr(hub.socket, "create_connection", lambda *_a, **_kw: pytest.fail("a connection was opened"))
    here = ("/api/hub", "/api/hub/signout", "/back", "/remove")  # these need no site
    for m, p in _hub_routes():
        if p.endswith(here) and "/comments/" not in p and "/rating/" not in p:
            continue
        r = api.get(p, headers=AUTH) if m == "GET" else api.post(p, json={}, headers=PAGE)
        assert r.status_code == 503 and r.json()["data"]["code"] == "closed", (m, p, r.text)


def test_an_old_list_is_said_on_the_page(api, fake_hub):
    assert _get(api, "/api/hub/styles")["list_old"] is None and _get(api, ONE)["list_old"] is None
    kept = hub._copies() / "index.json"
    fake_hub.made = when(-4)
    fake_hub.sequence += 1
    kept.write_bytes(fake_hub.signed())  # four days without a new one
    for path in ("/api/hub/styles", ONE, "/api/hub/people/example"):
        assert _get(api, path)["list_old"] == fake_hub.made, path
