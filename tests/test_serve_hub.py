"""The studio's routes for shared styles (#825): the same steps as the commands, behind the same guard."""

import io
import json
import re
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import hub, hub_styles, share  # noqa: E402
from rushes.profile_builder import user_profiles_dir  # noqa: E402
from rushes.serve.runs import Runs  # noqa: E402
from tests.hub_fake import TOKEN, drip, when  # noqa: E402
from tests.test_serve_api import AUTH, BASE, make_client  # noqa: E402

REF = "example/quick-cuts"
ANSWER = "/api/hub/signin/answer"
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
    s = _until(api, "confirm")
    assert s["signin"]["handle"] == "example" and s["handle"] == "" == hub.account(), s
    s = _post(api, ANSWER, {"yes": True, "handle": "example"})
    assert s["signin"]["state"] == "done" and s["handle"] == "example", s
    return seen


def _until(api, state):
    for _ in range(150):
        s = _get(api, "/api/hub")
        if s["signin"]["state"] == state:
            return s
        time.sleep(0.05)
    raise AssertionError(s)


def test_every_route_needs_the_token_and_the_own_page(api, fake_hub):
    from rushes.serve.spec import ENDPOINTS

    ours = [(m, p) for m, p, _ in ENDPOINTS if p.startswith("/api/hub") or p.split("/")[-1] in ("update", "publish", "back")]
    ours.append(("POST", "/api/profiles/{profile}/remove"))
    assert len(ours) == 36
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
    assert _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})["done"] and _get(api, ONE)["yours"] == ["mine"]
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    assert _get(api, "/api/hub/updates")["profiles"][0]["newest"] == 2
    assert _post(api, "/api/profiles/mine/update")["to"] == 2 and hub_styles.mine() == {"mine": f"{REF}@1"}
    assert _post(api, "/api/profiles/mine/update", {"yes": True, "seen": 2})["done"] and hub_styles.mine() == {"mine": f"{REF}@2"}
    assert _post(api, f"{ONE}/fork", {"name": "own", "seen": 2, "yes": True})["done"]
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
    ("GET", "/api/hub/library"),
    ("POST", "/api/hub/library"),
    ("POST", "/api/hub/signin"),
    ("POST", "/api/hub/signout"),
    ("POST", ANSWER),
    ("POST", "/api/hub"),  # switching off ends a sign-in under way
    ("POST", f"{ONE}/rating"),
    ("POST", f"{ONE}/rating/remove"),
    ("POST", f"{ONE}/comments"),
    ("POST", "/api/hub/comments/c1/remove"),
    ("POST", f"{ONE}/report"),
    ("POST", f"{ONE}/withdraw"),
    ("POST", f"{ONE}/describe"),
    ("GET", "/api/hub/saved"),
    ("POST", "/api/hub/saved"),
    ("POST", "/api/profiles/mine/publish"),
]
# what another device may do as well: look around, try and get styles, on this computer
FOR_ALL = [
    ("GET", "/api/hub"),
    ("GET", "/api/hub/styles"),
    ("GET", ONE),
    ("GET", f"{ONE}/poster.jpg"),
    ("GET", f"{ONE}/clip.mp4"),
    ("GET", f"{ONE}/comments"),
    ("GET", "/api/hub/people/example"),
    ("GET", "/api/hub/updates"),
    ("GET", "/api/hub/looks/c1"),
    ("GET", "/api/hub/looks/c1/video.mp4"),
    ("POST", "/api/hub/looks/c1/stop"),
    *(("POST", f"{ONE}/{x}") for x in ("compare", "get", "fork", "try", "look")),
    *(("POST", f"/api/profiles/mine/{x}") for x in ("update", "back", "remove")),
]


def test_every_route_is_for_this_computer_only_or_for_all():
    """A new route has to be put into one of the two lists, and the test below asks each one of the first."""
    assert sorted({*ACCOUNT, *FOR_ALL}) == sorted(_hub_routes()) and len(ACCOUNT) + len(FOR_ALL) == len(_hub_routes())


def test_the_account_is_for_this_computer_only(fake_hub, tmp_path):
    """A studio that is open to the network (``--host``): the person at the computer, and a device with the same link."""
    at = "192.0.2.20"
    page = AUTH | {"Origin": BASE.replace("127.0.0.1", at)}
    (tmp_path / "root").mkdir()
    owner = make_client(tmp_path / "root", at, (at, 50000))  # its own address: only this computer can come from there
    _post(owner, "/api/hub/signin", headers=page)
    _until(owner, "confirm")
    _post(owner, ANSWER, {"yes": True, "handle": "example"}, headers=page)
    assert _get(owner, "/api/hub")["here"] is True and _get(owner, "/api/hub/account")["handle"] == "example"
    other = make_client(tmp_path / "root", at, ("192.0.2.31", 50000))
    n = len(fake_hub.asked)
    seen = _get(other, "/api/hub")
    assert (seen["here"], seen["handle"], seen["signin"], seen["account_page"], seen["shared"]) == (False, "", None, "", {})
    for m, p in ACCOUNT:
        r = other.request(m, p, json={} if m == "POST" else None, headers=page)
        assert (r.status_code, r.json()["data"]["code"]) == (403, "not_here"), p
        assert "example" not in r.json()["error"]["message"] and TOKEN not in r.text, p
    assert len(fake_hub.asked) == n and TOKEN in fake_hub.tokens and hub.account() == "example"
    assert _get(other, ONE)["id"] == REF  # looking and getting go on


PROXIED = (
    {"X-Forwarded-For": "203.0.113.9"},
    {"X-Forwarded-Proto": "https"},
    {"Forwarded": "for=203.0.113.9"},
    {"X-Real-IP": "203.0.113.9"},
    {"Via": "1.1 proxy"},
)


def test_what_a_proxy_passes_on_is_not_from_here(api, fake_hub):
    """The proxy runs on this computer, so everybody who comes through it connects from loopback."""
    _sign_in(api)
    n = len(fake_hub.asked)
    for head in PROXIED:
        seen = api.get("/api/hub", headers=AUTH | head).json()["data"]
        assert (seen["here"], seen["account"], seen["handle"], seen["account_page"]) == (False, True, "", ""), head
        for m, p in ACCOUNT:
            r = api.request(m, p, json={} if m == "POST" else None, headers=(PAGE if m == "POST" else AUTH) | head)
            assert (r.status_code, r.json()["data"]["code"]) == (403, "not_here"), (p, head)
        assert api.get(ONE, headers=AUTH | head).status_code == 200  # looking goes on
    assert [m for m, _, _, _ in fake_hub.asked[n:] if m != "GET"] == [] and hub.account() == "example"


def test_a_server_can_do_without_the_account(fake_hub, tmp_path):
    """For a proxy that does not say what it is (``--no-account``)."""
    (tmp_path / "root").mkdir()
    api = make_client(tmp_path / "root", account=False)
    seen = _get(api, "/api/hub")
    assert (seen["here"], seen["account"], seen["handle"]) == (False, False, "")
    for m, p in ACCOUNT:
        r = api.request(m, p, json={} if m == "POST" else None, headers=PAGE if m == "POST" else AUTH)
        assert (r.status_code, r.json()["data"]["code"]) == (403, "not_here"), p


def test_another_device_cannot_end_a_sign_in_by_switching_styles_off(fake_hub, tmp_path):
    (tmp_path / "root").mkdir()
    api = make_client(tmp_path / "root")
    fake_hub.pending = 99
    _post(api, "/api/hub/signin")
    assert _post(api, "/api/hub", {"enabled": False}, 403, PAGE | PROXIED[0])["code"] == "not_here"
    assert _get(api, "/api/hub")["signin"]["state"] == "waiting" and hub.enabled()
    assert _post(api, "/api/hub", {"enabled": False})["signin"] is None


def _held(fake_hub, path):
    """The hub takes its time with one address: (it was asked, it may answer)."""
    asked, go = threading.Event(), threading.Event()

    def slow(say):
        asked.set()
        go.wait(10)
        fake_hub.answers.pop(path, None)
        say.say(*fake_hub.reply(say.command, path, b"{}", say.headers)[:2])

    fake_hub.answers[path] = slow
    return asked, go


@pytest.fixture
def join_sign_ins():
    """Finish this test's workers before the next test changes the hub and settings file."""
    before = set(threading.enumerate())

    def join(timeout=5):
        for worker in set(threading.enumerate()) - before:
            if worker.name == "hub-sign-in":
                worker.join(timeout)
                assert not worker.is_alive()

    return join


@pytest.mark.parametrize("end", ["/api/hub/signout", ANSWER, "/api/hub"])
@pytest.mark.parametrize("path", ["/hub/v1/device/token", "/hub/v1/me"])
def test_cancel_while_the_site_is_asked_signs_nobody_in(api, fake_hub, path, end, join_sign_ins):
    fake_hub.tokens.clear()
    asked, go = _held(fake_hub, path)
    _post(api, "/api/hub/signin")
    assert asked.wait(10)
    _post(api, end, {ANSWER: {"yes": False}, "/api/hub": {"enabled": False}}.get(end, {}))
    if end == "/api/hub":
        _post(api, end, {"enabled": True})
    go.set()
    join_sign_ins()
    if hub.owes():  # it came while styles were off: the hub may be asked again only now
        assert end == "/api/hub"
        hub._rests.clear()
        hub.search()
    assert _get(api, "/api/hub")["signin"] is None and hub.account() == "" and fake_hub.tokens == set() and not hub.owes()


def test_the_person_says_whose_account_it_is_before_anything_is_saved(api, fake_hub, monkeypatch, join_sign_ins):
    """Whoever saw the code can confirm it with their own account, and would then own what is shared from here."""
    fake_hub.people[TOKEN] = "stranger"
    _post(api, "/api/hub/signin")
    s = _until(api, "confirm")
    assert s["signin"]["handle"] == "stranger" and s["handle"] == "" and "code" in s["signin"] and not s["signin"]["code"]
    assert _post(api, ANSWER, {"yes": True, "handle": "example"}, 409)["code"] == "changed"
    assert _post(api, ANSWER, {"yes": True}, 409)["code"] == "changed"
    for bad in ({}, {"yes": 1}, {"yes": "true"}, {"yes": True, "more": 1}):
        _post(api, ANSWER, bad, 400)
    assert hub.account() == ""
    assert _post(api, ANSWER, {"yes": False})["signin"] is None and not fake_hub.tokens and hub.account() == ""
    assert _post(api, ANSWER, {"yes": True, "handle": "stranger"}, 409)["code"] == "changed"
    monkeypatch.setattr(hub, "HOLD_S", 0.3)
    _post(api, "/api/hub/signin")
    s = _until(api, "failed")
    assert s["signin"]["why"] == "no_answer" and hub.account() == ""
    join_sign_ins(2.5)  # The worker returns the device code after the token is gone.
    assert not fake_hub.tokens and not fake_hub.codes


def test_no_leaves_who_was_signed_in_before(api, fake_hub):
    old, new = "rht_" + "o" * 43, "rht_" + "n" * 43
    fake_hub.tokens.clear()
    fake_hub.give, fake_hub.people = [old, new, new], {old: "older", new: "newer"}
    _post(api, "/api/hub/signin")
    _until(api, "confirm")
    _post(api, ANSWER, {"yes": True, "handle": "older"})
    _post(api, "/api/hub/signin")
    _until(api, "confirm")
    _post(api, ANSWER, {"yes": False})
    assert hub.account() == "older" and fake_hub.tokens == {old}
    _post(api, "/api/hub/signin")
    _until(api, "confirm")
    assert _post(api, ANSWER, {"yes": True, "handle": "newer"})["handle"] == "newer" and fake_hub.tokens == {new}


def test_a_second_sign_in_ends_the_first(api, fake_hub, join_sign_ins):
    one, two = "rht_" + "1" * 43, "rht_" + "2" * 43
    fake_hub.tokens.clear()
    fake_hub.give, fake_hub.people = [one, two], {one: "older", two: "newer"}
    _post(api, "/api/hub/signin")
    _until(api, "confirm")
    _post(api, "/api/hub/signin")
    assert fake_hub.tokens == set()
    assert _until(api, "confirm")["signin"]["handle"] == "newer" and fake_hub.tokens == {two}
    _post(api, ANSWER, {"yes": False})
    join_sign_ins()


def test_a_sign_in_that_cannot_be_saved_is_given_back(api, fake_hub, monkeypatch):
    fake_hub.tokens.clear()
    _post(api, "/api/hub/signin")
    _until(api, "confirm")
    monkeypatch.setattr("rushes.lan._write_private", lambda *_a: (_ for _ in ()).throw(OSError("full")))
    s = _post(api, ANSWER, {"yes": True, "handle": "example"})
    assert (s["signin"]["state"], s["signin"]["why"], s["handle"]) == ("failed", "not_saved", "") and not fake_hub.tokens


def test_no_page_elsewhere_reads_the_account_or_changes_it(api, fake_hub):
    _sign_in(api)
    n = len(fake_hub.asked)
    for m, p in [*ACCOUNT, ("GET", "/api/hub")]:
        body = {} if m == "POST" else None
        for head in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "http://127.0.0.1:9999"}):
            r = api.request(m, p, json=body, headers=(PAGE if m == "POST" else AUTH) | head)
            assert r.status_code == 403 and '"handle"' not in r.text, (p, head)
        assert api.request(m, p, json=body, headers=PAGE | {"Host": "evil.example"}).status_code == 421, p
        assert api.request(m, p, json=body, headers={"Origin": BASE}).status_code == 401, p
    assert len(fake_hub.asked) == n and hub.account() == "example"


def test_the_account_page_asks_whether_the_sign_in_still_counts(api, fake_hub):
    _sign_in(api)
    fake_hub.answers["/hub/v1/me"] = (
        200,
        {
            "handle": "example",
            "may_write": False,
            "why_not": {"code": "read_only", "message": "Paused."},
            "since": "2026-12-01T10:00:00Z",
        },
        None,
    )
    assert _get(api, "/api/hub/account") == {
        "handle": "example",
        "may_write": False,
        "why_not": {"code": "read_only", "message": "Paused."},
        "since": "2026-12-01T10:00:00Z",
    }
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
    _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})
    assert _get(api, "/api/hub")["back"] == {}
    _post(api, "/api/profiles/mine/back", {}, 400)
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    _post(api, "/api/profiles/mine/update", {"yes": True, "seen": 2})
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
    _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    fake_hub.blocked[sha] = "harmful"
    _post(api, "/api/profiles/mine/update", {"yes": True, "seen": 2})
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
    d = _post(api, f"{ONE}/try", {"take": "take1", "seen": 1}, 202)
    assert d["run_id"] == "r" and d["profile"] == "example--quick-cuts" and not list(user_profiles_dir().iterdir())
    take, prof, out, argv, events = seen[0]
    assert (
        argv == ["run", str(Path(root).resolve() / "take1"), "--profile", f"hub:{REF}@1", "--tier", "draft"] and events is False
    )
    assert out.name == "example--quick-cuts"
    for bad in ("../x", "nope", ""):
        assert api.post(f"{ONE}/try", json={"take": bad}, headers=PAGE).status_code == 404


def test_a_slow_hub_holds_up_nothing_else(api, fake_hub, monkeypatch):
    monkeypatch.setattr(hub._ask_once, "__kwdefaults__", {**hub._ask_once.__kwdefaults__, "total": 3.0})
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


def test_waiting_answers_keep_their_word_and_their_time(api, fake_hub):
    for code, status in (("publishing_rests", 503), ("account_again", 429)):
        fake_hub.answers[f"/hub/v1/profiles/{REF}/comments"] = (status, {"error": code, "message": "x"}, {"Retry-After": "3600"})
        d = _get(api, f"{ONE}/comments", status)
        assert (d["code"], d["retry_after"]) == (code, 3600)
    fake_hub.answers["/hub/v1/device/token"] = (429, {"error": "account_again", "message": "x"}, {"Retry-After": "18000"})
    _post(api, "/api/hub/signin")
    s = _until(api, "failed")["signin"]
    assert "deleted" in s["message"] and "Sign in again in 5 hours" in s["message"]


def test_a_sign_in_that_ends_during_the_answer_is_never_done_without_a_name(api, fake_hub, monkeypatch):
    from rushes import hub_cli

    go, state = threading.Event(), hub_cli.state

    def slow_state(**kwargs):
        d = state(**kwargs)
        go.set()
        time.sleep(0.5)  # the sign-in ends here
        return d

    _post(api, "/api/hub/signin")
    _until(api, "confirm")
    monkeypatch.setattr(hub_cli, "state", slow_state)
    yes = threading.Thread(target=lambda: go.wait(10) and hub_sign_yes(api))
    yes.start()
    for _ in range(20):
        s = _get(api, "/api/hub")
        assert s["signin"]["state"] == "confirm" or s["handle"] == "example"
        if s["handle"]:
            break
    yes.join()
    assert s["handle"] == "example"


def hub_sign_yes(api):
    _post(api, ANSWER, {"yes": True, "handle": "example"})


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
    assert len(posts) == 23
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
    here = ("/api/hub", "/api/hub/signout", "/api/hub/signin/answer", "/back", "/remove", "/api/hub/saved")  # these need no site
    for m, p in _hub_routes():
        if p.startswith("/api/hub/looks/"):  # what was made on this computer already
            assert (api.get(p, headers=AUTH) if m == "GET" else api.post(p, json={}, headers=PAGE)).status_code in (200, 404)
            continue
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


def test_a_sign_in_under_way_is_said_before_the_engine_stops(api, fake_hub):
    """An update would end it: it counts from the code until the person has said whose account it is."""

    def going():
        r = api.get("/api/going", headers=AUTH)
        return r.json()["data"]["work"]

    assert going() == []
    for yes in (True, False):
        _post(api, "/api/hub/signin")
        assert going() == [{"kind": "other", "count": 1}]
        _until(api, "confirm")
        assert going() == [{"kind": "other", "count": 1}]
        _post(api, ANSWER, {"yes": True, "handle": "example"} if yes else {"yes": False})
        assert going() == []


@pytest.mark.parametrize("through", PROXIED)
def test_what_is_for_the_person_at_the_computer_is_not_done_through_a_proxy(api, through):
    """The other checks of this kind: downloads, sharing, folders, updates."""
    asked = [
        ("/api/going", {"closed": True}),
        ("/api/updates", {"auto": False}),
        ("/api/updates/check", {}),
        ("/api/workers/local/readiness", {}),
        ("/api/sharing/preparation", {}),
        ("/api/sharing", {"on": True, "allow": True}),
        ("/api/sharing/copies/clear", {}),
    ]
    for path, body in asked:
        r = api.post(path, json=body, headers=PAGE | through)
        assert r.status_code == 403, (path, r.text)
    may = api.get("/api/contract", headers=AUTH | through).json()["data"]["serve"]["capabilities"]
    assert (may["open_folder"], may["readiness"], may["updates"]) == (False, False, False)
    assert api.get("/api/contract", headers=AUTH).json()["data"]["serve"]["capabilities"]["updates"] is True


# ---- what a page may do by being opened
def _files(*folders):
    return {str(p): p.read_bytes() if p.is_file() else b"" for f in folders if f.exists() for p in f.rglob("*")}


def test_opening_a_page_stores_and_starts_nothing(fake_hub, tmp_path, monkeypatch):
    """All that the page of a style asks for by itself, as when somebody follows a link to it: nothing is installed,
    nothing runs, no file of the style is here afterwards, and the site is only read."""
    root = tmp_path / "root"
    (root / "take1").mkdir(parents=True)
    runs = Runs(root)
    monkeypatch.setattr(runs, "start", lambda *_a, **_kw: pytest.fail("something was started"))
    api = make_client(root, runs=runs)
    data = share.hub_file(f"hub:{REF}@1").parents[2]
    before = _files(root, user_profiles_dir(), data)
    assert _get(api, ONE)["used"] == {"videos": 0, "tried": False, "version": 0}
    d = _post(api, f"{ONE}/compare", {"with": "talking-head"})
    assert d["changes"] and {r["key"] for r in d["settings"]} >= {"cut.max_pause", "captions.size"}
    _get(api, f"{ONE}/comments"), _get(api, "/api/hub/saved"), _get(api, "/api/hub")
    assert _files(root, user_profiles_dir(), data) == before and not share.hub_file(f"hub:{REF}@1").exists()
    assert {m for m, *_ in fake_hub.asked} == {"GET"}
    for bad in ("..%2f..%2fetc/x", "Example/quick-cuts", "example/quick-cuts%40", "example/" + "a" * 61, "example/con"):
        assert api.get(f"/api/hub/styles/{bad}", headers=AUTH).status_code in (400, 404), bad


def test_only_looking_compares_as_the_installed_style_does(api, fake_hub):
    seen = _post(api, f"{ONE}/compare", {"with": "short-vertical"})
    hub_styles.bring(REF)
    assert _post(api, f"{ONE}/compare", {"with": "short-vertical"}) == seen and seen["changes"]
    fake_hub.blocked[share.sha256(fake_hub.styles[REF][1][0])] = "bad"
    fake_hub.sequence += 1
    assert _post(api, f"{ONE}/compare", {"with": "short-vertical"}, 400)["code"] == "blocked"


def test_a_file_that_is_not_the_listed_one_is_not_even_looked_at(api, fake_hub):
    fake_hub.answers[f"/hub/v1/profiles/{REF}/versions/1.toml"] = (200, b'extends = "builtin:vlog"\n', None)
    fake_hub.with_snapshot = False
    fake_hub.sequence += 1
    hub_styles._peeked.clear()  # the right file, from the test before
    assert _post(api, f"{ONE}/compare", {"with": "talking-head"}, 502)["code"] == "bad_answer"


# ---- saved styles
def test_saved_styles_are_here_without_the_site(api, fake_hub):
    assert _get(api, "/api/hub/saved") == {"styles": []}
    card = _get(api, "/api/hub/styles")["styles"][0]
    n = len(fake_hub.asked)
    assert _post(api, "/api/hub/saved", {"style": REF, "saved": True})["styles"] == [card]
    assert len(fake_hub.asked) == n  # nobody is told
    fake_hub.add("example/other@1")
    _get(api, "/api/hub/styles/example/other")
    two = _post(api, "/api/hub/saved", {"style": "example/other", "saved": True})["styles"]
    assert [c["id"] for c in two] == ["example/other", REF]  # the last one first
    assert "good_for" not in two[0] and "versions" not in two[0]
    fake_hub.close()
    assert [c["id"] for c in _get(api, "/api/hub/saved")["styles"]] == ["example/other", REF]
    _post(api, "/api/hub", {"enabled": False})  # switched off, they are still the person's
    assert _post(api, "/api/hub/saved", {"style": "example/other", "saved": False})["styles"] == [card]
    _post(api, "/api/hub/saved", {"style": "example/never-seen", "saved": True}, 409)
    for body in ({}, {"style": REF}, {"style": "../x", "saved": True}, {"style": REF, "saved": 1}):
        _post(api, "/api/hub/saved", body, 400)


def test_how_often_somebody_used_a_style(fake_hub, tmp_path):
    root = tmp_path / "root"
    for take, prof in (("one", "example--quick-cuts"), ("two", "mine"), ("three", "talking-head"), (".hidden", "mine")):
        (root / take / "_rushes" / prof / "out").mkdir(parents=True)
        (root / take / "_rushes" / prof / "out" / "master.mp4").write_bytes(b"x")
    (root / "two" / "_rushes" / "example--quick-cuts" / "out").mkdir(parents=True)
    api = make_client(root)
    assert _get(api, ONE)["used"]["videos"] == 1
    _post(api, f"{ONE}/get", {"name": "mine", "seen": 1, "yes": True})
    assert _get(api, ONE)["used"]["videos"] == 2


# ---- what the site takes
def test_the_page_knows_what_the_site_takes_now(api, fake_hub):
    assert _get(api, ONE)["takes"] == {"writing": True, "rating_kind": False, "videos": False}
    _sign_in(api)
    _post(api, f"{ONE.replace(REF, 'sam/calm')}/rating", {"stars": 4, "used_for": "camera"}, 400)
    assert not [1 for m, *_ in fake_hub.asked if m == "PUT"]


def test_the_kind_of_video_goes_with_a_rating_where_the_site_keeps_it(api, fake_hub):
    fake_hub.add("sam/calm@1")
    fake_hub.answers["/hub/v1"] = (200, {"hub": "test.hub", "api": 1, "writing": True, "rating_kind": True}, None)
    row = {"id": "x1", "handle": "sam", "stars": 4, "version": 1, "aspects": {}, "good": "", "better": "", "rated_at": when()}
    fake_hub.answers[f"/hub/v1/profiles/{REF}/ratings"] = (
        200, {"ratings": [row | {"kind": "screen"}, row | {"id": "x2", "kind": "<b>"}, row | {"id": "x3", "kind": None}], "aspects": []}, None,
    )  # fmt: skip
    _sign_in(api)
    d = _get(api, ONE)
    assert d["takes"]["rating_kind"] and [r["kind"] for r in d["ratings"]] == ["screen", "", ""]
    _post(api, "/api/hub/styles/sam/calm/rating", {"stars": 4, "used_for": "narrated"})
    _post(api, "/api/hub/styles/sam/calm/rating", {"stars": 5})
    sent = [json.loads(b) for m, _p, _h, b in fake_hub.asked if m == "PUT"]
    assert sent[0]["kind"] == "narrated" and "kind" not in sent[1]
    _post(api, "/api/hub/styles/sam/calm/rating", {"stars": 4, "used_for": "wedding"}, 400)


def test_an_author_changes_what_people_read(api, fake_hub):
    _sign_in(api)
    fake_hub.answers[f"/hub/v1/profiles/{REF}"] = None
    seen = []
    fake_hub.answers[f"/hub/v1/profiles/{REF}"] = lambda h: seen.append(h.command) or h.say(200, {"id": REF})
    video = {"title": "Five tools", "url": "https://video.example.org/watch?v=a1"}
    _post(api, f"{ONE}/describe", {"good_for": "Cooking", "not_for": ""})
    _post(api, f"{ONE}/describe", {"videos": [video]}, 400)  # this site keeps none
    fake_hub.answers["/hub/v1"] = (200, {"hub": "test.hub", "api": 1, "videos": True}, None)
    hub._takes.clear()
    _post(api, f"{ONE}/describe", {"videos": [video, video]})  # twice is once
    for bad in (
        {"title": "x", "url": "http://video.example.org/a"}, {"title": "x", "url": "https://127.0.0.1/a"}, {"title": "x"}, "x",
        {"title": "see https://example.org", "url": video["url"]}, {"title": "x", "url": "https://video.example.org/me@example.com"},
    ):  # fmt: skip
        _post(api, f"{ONE}/describe", {"videos": [bad]}, 400)
    _post(api, f"{ONE}/describe", {"videos": [video] * 7}, 400)
    _post(api, f"{ONE}/describe", {}, 400)
    _post(api, "/api/hub/styles/sam/calm/describe", {"good_for": "x"}, 400)
    sent = [json.loads(b) for m, _p, _h, b in fake_hub.asked if m == "PATCH"]
    assert sent == [{"good_for": "Cooking", "not_for": ""}, {"videos": [video]}] and seen == ["PATCH", "PATCH"]


def test_what_somebody_saved_and_used_is_for_their_own_computer(fake_hub, tmp_path):
    root = tmp_path / "root"
    run = root / "one" / "_rushes" / "example--quick-cuts" / "out"
    run.mkdir(parents=True)
    (run / "master.mp4").write_bytes(b"x")
    own, other = make_client(root), make_client(root, client=("192.168" + ".1.77", 50000))
    _post(own, "/api/hub/saved", {"style": REF, "saved": True})
    assert _get(other, "/api/hub/saved", 403)["code"] == "not_here"
    assert _post(other, "/api/hub/saved", {"style": REF, "saved": False}, 403)["code"] == "not_here"
    assert _get(own, ONE)["used"]["videos"] == 1 and _get(other, ONE)["used"] == {"videos": 0, "tried": False, "version": 0}
    assert len(_get(own, "/api/hub/saved")["styles"]) == 1


def test_remote_hub_state_never_opens_the_store(api, monkeypatch):
    def no_store():
        pytest.fail("reading an account from a remote tab")

    monkeypatch.setattr(hub, "snapshot", no_store)
    monkeypatch.setattr(hub, "owes", no_store)
    for path in ("/api/hub", "/api/hub?signin=1"):
        seen = api.get(path, headers=AUTH | PROXIED[0]).json()["data"]
        assert seen["signin"] is None
        assert not seen.keys() & {"label", "permissions", "maker", "picture", "signed_in", "store_locked"}
