"""The first-release website contract, exercised over real loopback HTTP with a fake issuer."""

import base64
import hashlib
import http.client
import io
import json
import logging
import threading
import time
from urllib.parse import urlsplit

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes import credential_store, hub
from rushes.serve import connect
from tests.hub_fake import TOKEN, when
from tests.test_serve_api import make_client
from tests.test_serve_hub import ANSWER, REF, _get, _post, _until

API = "/api/hub"
SIGNIN = API + "/signin"
SAVED = API + "/library?list=saved"
PUBLISHED = API + "/library?list=published"
PREFIX = "/hub/v1/desktop"
SECRET = "s" * 43
CODE = "a" * 43


class Site:
    """Implements only the documented JSON. Holds and exchanges are separate, including for code sign-in."""

    def __init__(self, fake):
        self.fake = fake
        self.identity = dict(
            account_id="opaque", handle="example", label="@example", expires_at=when(180), permissions=["hub", "saved"]
        )
        self.me = self.identity
        self.calls = []
        self.starts = []
        self.issued = self.revoked = False
        self.pages = [[fake.card(REF)]]
        self.before_reply = lambda: None
        fake.answers[PREFIX + "/features"] = 200, {"browser": True, "code": True, "saved": True}, None
        for suffix in ("", "/token", "/me", "/saved"):
            fake.answers[PREFIX + suffix] = self.reply

    @property
    def start(self):
        return self.starts[-1]

    def reply(self, h):
        method, path, headers, raw = self.fake.asked[-1]
        self.calls.append((method, path))
        body = json.loads(raw) if raw else {}
        bearer = headers.get("Authorization") == f"Bearer {TOKEN}"
        if path == PREFIX:
            self.starts.append(body)
            self.issued = self.revoked = False
            response = {"request_id": "opaque", "device_code": SECRET, "expires_in": 300}
            if body["method"] == "code":
                response.update(user_code="ABCD-EFGH", interval=5, verification_uri="https://unrelated.example/")
            return h.say(200, response)
        if method == "DELETE":
            if bearer or body == {"device_code": SECRET}:
                self.revoked = True
                return h.say(200, {"ok": True})
        if path == PREFIX + "/token":
            if self.start["method"] == "browser":
                proof = hashlib.sha256(body.get("code_verifier", "").encode()).digest()
                good = (
                    body.get("grant_type") == "authorization_code"
                    and body.get("code") == CODE
                    and body.get("redirect_uri") == self.start["redirect_uri"]
                    and self.start["code_challenge_method"] == "S256"
                    and base64.urlsafe_b64encode(proof).decode().rstrip("=") == self.start["code_challenge"]
                )
            else:
                good = body == {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "device_code": SECRET}
            if self.revoked or self.issued or not good:
                return h.say(400, {"error": "invalid_grant"})
            self.issued = True
            self.before_reply()
            ttl = 3600 if self.start["session_only"] else 15552000
            return h.say(200, self.identity | dict(access_token=TOKEN, token_type="Bearer", expires_in=ttl))
        if not bearer or self.revoked:
            return h.say(401, {"error": "invalid_token"})
        if path == PREFIX + "/me":
            return h.say(200, self.me)
        if path.startswith(PREFIX + "/saved?page="):
            if "saved" not in self.me["permissions"]:
                return h.say(403, {"error": "insufficient_scope"})
            page = int(path.partition("=")[2])
            return h.say(200, {"styles": self.pages[page - 1], "more": page < len(self.pages)})
        return h.say(400, {"error": "invalid_request"})


@pytest.fixture
def api(fake_hub, tmp_path):
    root = tmp_path / "projects"
    root.mkdir()
    return make_client(root)


@pytest.fixture
def site(fake_hub, monkeypatch):
    site = Site(fake_hub)
    site.opened = threading.Event()

    def open_browser(url):
        site.browser = url
        site.opened.set()
        return True

    monkeypatch.setattr(connect.webbrowser, "open", open_browser)
    return site


def get(url, **headers):
    target = urlsplit(url)
    assert target.hostname == "127.0.0.1" and target.port
    client = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
    try:
        client.request("GET", target.path + ("?" + target.query if target.query else ""), headers=headers)
        r = client.getresponse()
        return r.status, dict(r.getheaders()), r.read().decode()
    finally:
        client.close()


def open_browser(api, site, **options):
    site.opened.clear()
    seen = _post(api, SIGNIN, options)
    assert seen["method"] == "browser" and seen["state"] == "waiting" and not seen["link"] and not seen["code"]
    assert site.opened.wait(3)
    target = urlsplit(site.browser)
    assert site.start["redirect_uri"] == f"http://127.0.0.1:{target.port}/return"
    status, headers, _ = get(site.browser)
    assert status == 302 and headers["Location"] == site.fake.url + "/hub/connect?request_id=opaque"
    assert headers["Referrer-Policy"] == "no-referrer" and headers["Cache-Control"] == "no-store"
    cookie = headers["Set-Cookie"]
    assert all(s in cookie for s in ("HttpOnly", "Max-Age=300", "SameSite=Lax", "Path=/return"))
    return f"{site.start['redirect_uri']}?state={site.start['state']}&code={CODE}", cookie.split(";")[0]


def login(api, site, **options):
    url, cookie = open_browser(api, site, **options)
    status, headers, page = get(url, Cookie=cookie)
    assert status == 200 and "You're signed in" in page and "rushes://" in page and "history.replaceState" in page
    assert "Max-Age=0" in headers["Set-Cookie"]
    assert all(secret not in page for secret in [TOKEN, SECRET, CODE, site.start["state"]])
    return _until(api, "done")


def test_browser(api, site, tmp_path, caplog, fake_store):
    caplog.set_level(logging.DEBUG)
    assert not _get(api, API)["signed_in"] and not site.fake.asked
    url, cookie = open_browser(api, site)
    assert SECRET in fake_store.values() and not hub.identity()
    assert get(site.browser)[0] == 400
    for link, headers in (
        (url, {}),
        (url, {"Cookie": "wrong"}),
        (url, {"Cookie": cookie, "Host": "localhost"}),
        (url, {"Cookie": cookie, "Via": "proxy"}),
        (url + "&code=more", {"Cookie": cookie}),
        (url.replace("/return", "/other"), {"Cookie": cookie}),
        (url.replace(site.start["state"], "bad"), {"Cookie": cookie}),
    ):
        assert get(link, **headers)[0] == 400
    assert not site.issued
    assert _get(api, API + "?signin=1")["signin"]["state"] == "waiting"
    r = get(url, Cookie=cookie)
    assert "You're signed in" in r[2]
    state = _until(api, "done")
    assert (
        state["signed_in"] and not state["legacy"] and state["label"] == "@example" and state["permissions"] == ["hub", "saved"]
    )
    assert _get(api, API + "?signin=1") == {"signin": {"attempt": state["signin"]["attempt"], "state": "done"}}
    assert not _get(api, API + "/account")["session_only"]
    assert site.calls.count(("POST", PREFIX + "/token")) == 1
    with pytest.raises((OSError, http.client.HTTPException)):
        get(url, Cookie=cookie)
    files = b"".join(f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())
    verifier = json.loads(next(b for m, p, h, b in site.fake.asked if p == PREFIX + "/token" and m == "POST"))["code_verifier"]
    for private in (verifier, SECRET, TOKEN):
        assert private not in str(state) + str(r) + site.browser + caplog.text and private.encode() not in files
    assert _post(api, API + "/signout") == {"signed_out": True, "told": True}
    assert site.revoked and not hub.identity()


def test_no_handle_and_private_lists(api, site, monkeypatch):
    site.identity.update(handle=None, label="Account 123456")
    assert login(api, site)["signed_in"] and not hub.account()
    assert _get(api, API + "/account")["label"] == "Account 123456"
    assert _get(api, SAVED)["styles"][0]["id"] == REF
    assert _get(api, PUBLISHED)["published"] == []
    assert _post(api, f"{API}/styles/{REF}/rating", {"stars": 4}, 400)["code"] == "no_handle"
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert not _get(api, API)["here"] and "Account 123456" not in str(_get(api, API))
    assert _get(api, SAVED, 403)["code"] == "agent"


@pytest.mark.parametrize(
    "bad",
    [
        dict(account_id="other"),
        dict(permissions=["hub"]),
        dict(permissions=["saved"]),
        dict(label="private@example.com"),
        dict(expires_at=when(-1)),
    ],
)
def test_mismatched_identity_is_returned(api, site, bad):
    site.me = site.identity | bad
    url, cookie = open_browser(api, site)
    assert "could not sign you in" in get(url, Cookie=cookie)[2]
    assert not _until(api, "failed")["signed_in"]
    eventually(lambda: site.revoked)


def eventually(predicate):
    for _ in range(100):
        if predicate():
            return
        time.sleep(0.02)
    assert predicate()


def test_denial_and_another_attempt(api, site):
    url, cookie = open_browser(api, site)
    assert "cancelled" in get(url.replace("code=" + CODE, "error=access_denied"), Cookie=cookie)[2]
    assert _until(api, "failed")["signin"]["why"] == "access_denied"
    eventually(lambda: site.revoked)
    url2, cookie2 = open_browser(api, site)
    assert cookie != cookie2 and site.starts[0]["state"] != site.start["state"]
    assert get(url2.replace(site.start["state"], site.starts[0]["state"]), Cookie=cookie2)[0] == 400
    assert not site.issued
    _post(api, ANSWER, {"yes": False})
    assert site.revoked and _get(api, API)["signin"] is None


def test_cancel_while_exchange_is_pending(api, site):
    held = threading.Event()
    site.before_reply = lambda: held.wait(4)
    url, cookie = open_browser(api, site)
    worker = threading.Thread(target=lambda: get(url, Cookie=cookie))
    worker.start()
    eventually(lambda: site.issued)
    _post(api, ANSWER, {"yes": False})
    held.set()
    worker.join(5)
    assert site.revoked and not hub.identity() and _get(api, API)["signin"] is None


def test_no_answer_after_change_of_site(api, site, monkeypatch):
    open_browser(api, site)
    monkeypatch.setenv("RUSHES_HUB_URL", "none")
    eventually(lambda: _get(api, API)["signin"]["state"] == "failed")
    assert not site.issued and not hub.identity()


def test_code_requires_local_confirmation(api, site, monkeypatch):
    def faster(grant):
        begin(grant)
        grant.every = 0.02

    begin = connect.Grant.begin
    monkeypatch.setattr(connect.Grant, "begin", faster)
    for accept in (False, True):
        seen = _post(api, SIGNIN, {"method": "code"})
        assert not site.opened.is_set() and seen["code"] == "ABCD-EFGH" and seen["link"] == site.fake.url + "/hub/device"
        assert _until(api, "confirm")["signin"]["label"] == "@example" and not hub.identity()
        _post(api, ANSWER, {"yes": True, "attempt": "unrelated", "handle": "example"}, 409)
        state = _post(api, ANSWER, {"yes": accept, "attempt": seen["attempt"], "handle": "example"})
        assert state["signed_in"] is accept and site.revoked is not accept


def test_code_slow_down_and_deadline(site):
    grant = connect.start("code", False, False)
    assert grant.every == 5
    for status, reason, delay in [(400, "authorization_pending", 5), (400, "slow_down", 10), (429, "rate_limited", 90)]:
        site.fake.answers[PREFIX + "/token"] = status, {"error": reason}, {"Retry-After": "90"}
        assert not grant.ask() and grant.every == delay
    grant.ends = time.monotonic()
    with pytest.raises(hub.HubError, match="expired"):
        grant.ask()
    site.fake.answers.pop(PREFIX + "/token")
    grant.drop()


def test_session_only_with_locked_store(api, site, monkeypatch):
    def locked(*args, **kwargs):
        raise credential_store.Unavailable()

    monkeypatch.setattr(credential_store, "access", locked)
    assert _post(api, SIGNIN, status=409)["code"] == "store_locked"
    assert not site.fake.asked
    site.identity["expires_at"] = when(1 / 24)
    assert login(api, site, session_only=True)["session_only"]
    assert not hub._account_file().exists()
    hub.end_session()
    assert not hub.identity() and site.revoked


def test_saved_paging_offline_and_revocation(api, site):
    login(api, site)
    card = site.fake.card(REF)
    site.pages.append([card, card | {"id": "example/second"}, card | {"id": "../bad"}])
    saved = _get(api, SAVED)
    assert [s["id"] for s in saved["styles"]] == [REF, "example/second"] and saved["as_of"]
    assert _get(api, API + "/saved")["styles"] == []
    _post(api, API + "/saved", {"style": REF, "saved": True})
    site.fake.answers[PREFIX + "/saved"] = 503, {}, None
    assert _get(api, SAVED) == saved | {"offline": True}
    _post(api, API, {"enabled": False})
    assert _get(api, SAVED)["offline"]
    _post(api, API + "/library", {"clear": True})
    assert not _get(api, SAVED)["styles"]
    assert _get(api, API + "/saved")["styles"][0]["id"] == REF
    _post(api, API, {"enabled": True})
    site.me["permissions"] = ["hub"]
    assert _get(api, API + "/account")["permissions"] == ["hub"]
    before = len(site.calls)
    assert _get(api, SAVED, 403)["code"] == "insufficient_scope" and len(site.calls) == before


def test_publications_picture_and_signout(api, site):
    login(api, site)
    site.fake.add("example/gone@1")
    site.fake.withdrawn.add("example/gone")
    public, withdrawn = _get(api, PUBLISHED)["published"]
    assert public["verified"] and not withdrawn["verified"] and withdrawn["status"] == "withdrawn"
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 32)).save(buf, format="PNG")
    site.fake.answers["/hub/v1/people/example"] = 200, {"handle": "example", "display_name": "Example"}, None
    site.fake.answers["/hub/v1/people/example/picture"] = 200, buf.getvalue(), None
    _post(api, API + "/library", {"picture": True})
    state = _get(api, API)
    assert state["maker"] == "Example" and state["picture"].startswith("data:image/jpeg;base64,")
    assert not any("Authorization" in h for _, p, h, _ in site.fake.asked if "/people/" in p)
    _post(api, API + "/library", {"picture": False})
    assert not _get(api, API)["picture"]
    site.revoked = True
    assert _get(api, API + "/account", 409)["code"] == "signed_out" and not hub.identity()
    assert "gone" not in hub._account_file().read_text()


def test_legacy_does_not_gain_read_permission(api, site):
    site.fake.answers[PREFIX + "/features"] = 404, {}, None
    assert _post(api, SIGNIN)["method"] == "code"
    _until(api, "confirm")
    assert _post(api, ANSWER, {"yes": True, "handle": "example"})["legacy"]
    assert _get(api, SAVED, 403)["code"] == "insufficient_scope"
    assert site.calls == []


@pytest.mark.parametrize("action", ["clear", "replace", "permission"])
def test_late_list_cannot_restore_private_cards(api, site, action):
    ready, release = threading.Event(), threading.Event()

    def slow(h):
        ready.set()
        assert release.wait(5)
        h.say(200, {"styles": site.pages[0], "more": False})

    original = login(api, site)
    assert _get(api, SAVED)["styles"]
    site.fake.answers[PREFIX + "/saved"] = slow
    result = []
    worker = threading.Thread(target=lambda: result.append(_get(api, SAVED, 409)))
    worker.start()
    try:
        assert ready.wait(4)
        if action == "clear":
            _post(api, API + "/library", {"clear": True})
        elif action == "replace":
            # Identical display name, different account. None of the previous list may follow.
            secret = "q" * 43
            hub.hold_desktop(site.fake.url, secret)
            hub.keep_desktop(site.fake.url, secret, "b" * 43, hub.identity() | {"account_id": "replacement"})
            latest = _get(api, API)
            assert latest["connection"] != original["connection"] and latest["label"] == original["label"]
        else:
            site.me["permissions"] = ["hub"]
            assert _get(api, API + "/account")["permissions"] == ["hub"]
    finally:
        release.set()
        worker.join(5)
    assert result == [{"code": "changed"}]
    assert not hub.snapshot()[2].get("saved")
    assert REF not in hub._account_file().read_text()


def test_saved_permission_ends_on_refused_read(api, site):
    login(api, site)
    assert _get(api, SAVED)["styles"]
    site.me["permissions"] = ["hub"]
    assert _get(api, SAVED, 403)["code"] == "insufficient_scope"
    assert _get(api, SAVED + "&cached=1", 403)["code"] == "insufficient_scope"
    assert _get(api, API)["permissions"] == ["hub"]
    assert REF not in hub._account_file().read_text()


def test_lost_exchange_reply_is_revoked(api, site):
    url, cookie = open_browser(api, site)

    def lost(h):
        if h.command == "POST":
            # The site has issued a token, but no part of its reply reaches Rushes.
            site.issued = True
            h.close_connection = True
        else:
            site.reply(h)

    site.fake.answers[PREFIX + "/token"] = lost
    assert "could not sign you in" in get(url, Cookie=cookie)[2]
    assert site.issued and not _until(api, "failed")["signed_in"]
    eventually(lambda: site.revoked)


def test_cancel_while_starting_prevents_launch(api, site):
    ready, release = threading.Event(), threading.Event()

    def slow(h):
        ready.set()
        assert release.wait(5)
        site.reply(h)

    site.fake.answers[PREFIX] = slow
    result = []
    worker = threading.Thread(target=lambda: result.append(_post(api, SIGNIN, status=409)))
    worker.start()
    try:
        assert ready.wait(4)
        _post(api, ANSWER, {"yes": False})
    finally:
        release.set()
        worker.join(5)
    assert result == [{"code": "changed"}]
    assert not site.opened.is_set() and site.revoked and not hub.identity()


def test_expired_browser_closes_and_releases_grant(api, site, monkeypatch):
    original = connect.Grant.begin

    def expire(grant):
        original(grant)
        grant.ends = time.monotonic()

    monkeypatch.setattr(connect.Grant, "begin", expire)
    attempt = _post(api, SIGNIN)["attempt"]
    failed = _until(api, "failed")["signin"]
    assert failed["attempt"] == attempt and failed["why"] == "expired_token"
    assert not site.opened.is_set()
    eventually(lambda: site.revoked)
    with pytest.raises((OSError, http.client.HTTPException)):
        get(site.start["redirect_uri"])


def test_offline_signout_retries_on_contact(api, site, monkeypatch, fake_store):
    login(api, site)
    assert _get(api, SAVED)["styles"]
    site.fake.answers[PREFIX + "/token"] = 503, {}, {"Retry-After": "75"}
    assert _post(api, API + "/signout") == {"signed_out": True, "told": False}
    assert not _get(api, API)["signed_in"] and TOKEN in fake_store.values()
    metadata = hub._account_file().read_text()
    assert REF not in metadata and TOKEN not in metadata
    site.fake.answers[PREFIX + "/token"] = site.reply
    _get(api, API + "/styles?q=quick")
    assert not site.revoked
    monkeypatch.setitem(hub._rests, site.fake.url, 0)
    _get(api, API + "/styles?q=quick")
    assert site.revoked and TOKEN not in fake_store.values() and not hub.owes()


@pytest.mark.parametrize("started", [False, True])
def test_no_space_ends_request_and_keeps_previous_signin(api, site, fake_store, monkeypatch, started):
    def full(*args):
        raise OSError("full")

    previous = "p" * 43
    hold = "h" * 43
    hub.hold_desktop(site.fake.url, hold)
    hub.keep_desktop(site.fake.url, hold, previous, site.identity | {"account_id": "first"})
    if started:
        url, cookie = open_browser(api, site)
    with monkeypatch.context() as m:
        m.setattr("rushes.lan._write_private", full)
        if started:
            assert "could not sign you in" in get(url, Cookie=cookie)[2]
            assert _until(api, "failed")["signin"]["why"] == "not_saved"
        else:
            assert _post(api, SIGNIN, status=409)["code"] == "not_saved"
            assert not site.opened.is_set()
        eventually(lambda: site.revoked)
    assert hub.identity()["account_id"] == "first" and hub._token() == previous
    assert TOKEN not in fake_store.values()


def test_cancellation_secret_cannot_become_display_metadata(api, site, caplog):
    site.identity["account_id"] = SECRET
    url, cookie = open_browser(api, site)
    assert "could not sign you in" in get(url, Cookie=cookie)[2]
    assert not _until(api, "failed")["signed_in"]
    eventually(lambda: site.revoked)
    assert SECRET not in caplog.text + hub._account_file().read_text()


def test_account_lists_are_uncached_by_browser_and_blocked_versions_are_unavailable(api, site):
    from tests.test_serve_api import AUTH

    login(api, site)
    site.fake.blocked[site.fake.card(REF)["file_sha256"]] = "removed"
    for path in (API, API + "/account", SAVED, PUBLISHED):
        response = api.get(path, headers=AUTH)
        assert response.status_code == 200 and "no-store" in response.headers["Cache-Control"]
    entry = response.json()["data"]["published"][0]
    assert entry["id"] == REF and not entry["verified"]
