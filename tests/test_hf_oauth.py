"""Real loopback redirects and a fake issuer. No live app, user credentials or model weights."""

import base64
import hashlib
import json
import queue
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from rushes import hf_access, profiles
from rushes.serve import hf_oauth
from rushes.serve.hub_models import HubModels, Refused

from .test_model_hub import finished, offer
from .test_model_hub import hub as hub


@pytest.fixture
def issuer(hub, monkeypatch, fake_store):
    hub.info["gated"] = True
    monkeypatch.setattr(hf_access, "CLIENT_ID", "public-test")
    launched = queue.Queue()
    monkeypatch.setattr(hf_oauth.webbrowser, "open", launched.put)
    hub.launch = lambda: {k: v[0] for k, v in parse_qs(urlsplit(launched.get(timeout=3)).query).items()}
    hub.posts = []
    hub.grant = dict(access_token="fixture-access", refresh_token="fixture-refresh", scope="gated-repos", expires_in=3600)
    hub.answers = []

    def send(handler):
        form = parse_qs(handler.rfile.read(int(handler.headers["Content-Length"])).decode())
        hub.posts.append((handler.path, {k: v[0] for k, v in form.items()}))
        data = hub.answers.pop(0) if hub.answers else hub.grant
        handler.send_response(400 if data.get("error") else 200)
        handler.end_headers()
        handler.wfile.write(json.dumps(data).encode())

    hub.oauth = send
    return hub


def launch(issuer):
    studio = HubModels()
    profile = profiles.load("base")
    row = studio.answer(profile, offer())
    assert row["browser"] and row["state"] == "signin"
    act = dict(id=row["id"], action="browser", save=True)
    studio.answer(profile, act)
    return studio, issuer.launch()


def callback(auth, **override):
    args = dict(code="fixture-code", state=auth["state"]) | override
    return urllib.request.urlopen(auth["redirect_uri"] + "?" + urlencode(args), timeout=2)


def test_pkce_pin_resume_once_and_sign_out(issuer):
    studio, auth = launch(issuer)
    assert set(auth) == {
        "client_id",
        "redirect_uri",
        "scope",
        "state",
        "code_challenge",
        "code_challenge_method",
        "response_type",
    }
    assert auth["scope"] == "gated-repos" and auth["code_challenge_method"] == "S256"
    redirect = urlsplit(auth["redirect_uri"])
    assert redirect.hostname == "127.0.0.1" and redirect.port and redirect.path == hf_oauth.CALLBACK
    for changed, args in ((auth, {"state": "wrong"}), (auth | {"redirect_uri": auth["redirect_uri"] + "/wrong"}, {})):
        with pytest.raises(urllib.error.HTTPError) as failure:
            callback(changed, **args)
        assert failure.value.code == 400 and not issuer.posts
    with callback(auth) as response:
        assert response.status == 200 and b"fixture-code" not in response.read()
    assert finished(studio)["state"] == "passed"
    assert len(issuer.posts) == 1 and len(issuer.files) == 1
    path, form = issuer.posts[0]
    assert path == "/oauth/token"
    digest = hashlib.sha256(form.pop("code_verifier").encode()).digest()
    assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == auth["code_challenge"]
    assert form == dict(
        client_id="public-test", grant_type="authorization_code", code="fixture-code", redirect_uri=auth["redirect_uri"]
    )
    with pytest.raises(urllib.error.URLError):
        callback(auth)
    assert hf_access.saved()
    studio.answer(profiles.load("base"), {"action": "signout"})
    assert [p for p, _ in issuer.posts][1:] == ["/oauth/revoke", "/oauth/revoke"]
    assert not hf_access.saved()


def test_cancel_or_timeout_closes_listener(issuer, monkeypatch):
    studio, auth = launch(issuer)
    studio.stop()
    time.sleep(0.4)
    with pytest.raises(urllib.error.URLError):
        callback(auth)
    monkeypatch.setattr(hf_oauth, "LIFE", 0.05)
    other, new = launch(issuer)
    assert new["state"] != auth["state"]
    time.sleep(0.4)
    assert other.task.state == "signin" and not issuer.posts and not issuer.files


def test_renewal_and_rejection(issuer):
    profile = profiles.load("base")
    old = hf_access.Grant("old-access", "old-refresh", time.time() - 1, True)
    hf_access.keep(old)
    studio = HubModels()
    row = studio.answer(profile, offer())
    studio.answer(profile, dict(id=row["id"], action="saved"))
    assert finished(studio)["state"] == "passed"
    assert hf_access.read().refresh != old.refresh
    assert issuer.posts[0][1]["grant_type"] == "refresh_token"
    issuer.answers.append({"error": "invalid_grant"})
    with pytest.raises(Refused):
        hf_oauth.renew(old)
    with pytest.raises(Refused):
        hf_oauth.renew(hf_access.Grant("old-access", "", time.time() - 1, True))
    with pytest.raises(Refused):
        hf_oauth._issued(issuer.grant | {"scope": "read-repos"})
    assert len(issuer.posts) == 2


def test_no_id_cannot_launch(hub, monkeypatch):
    monkeypatch.setattr(hf_oauth.webbrowser, "open", lambda *_: pytest.fail("unexpected browser"))
    with pytest.raises(Refused):
        hf_oauth.browser(threading.Event())
    assert not hub.seen


def test_failed_browser_returns_to_the_other_choices(issuer, monkeypatch):
    monkeypatch.setattr(hf_oauth.webbrowser, "open", lambda _: False)
    studio = HubModels()
    profile = profiles.load("base")
    row = studio.answer(profile, offer())
    studio.answer(profile, dict(id=row["id"], action="browser", save=False))
    for _ in range(200):
        if studio.task.state == "signin":
            break
        time.sleep(0.01)
    assert studio.task.state == "signin" and not issuer.posts and not issuer.files


def _device(**kw):
    from rushes import paired_hub

    return (
        dict(
            user_code="AB12-XY34",
            device_code="only-on-destination",
            verification_uri=paired_hub.VERIFY,
            expires_in=120,
            interval=1,
        )
        | kw
    )


def test_device_slow_down_and_resume(issuer, monkeypatch):
    issuer.answers[:] = [_device(), {"error": "authorization_pending"}, {"error": "slow_down"}, issuer.grant]
    studio = HubModels()
    profile = profiles.load("base")
    row = studio.answer(profile, offer())
    waits = []

    def wait(delay):
        waits.append(delay)
        assert studio.task.status()["user_code"] == "AB12-XY34"
        if "only-on-destination" in str(studio.task.view()):
            pytest.fail("The private code left the computer.")
        return False

    monkeypatch.setattr(studio.task.cancel, "wait", wait)
    studio.answer(profile, dict(action="device", id=row["id"]))
    assert finished(studio)["state"] == "passed"
    assert waits == [1, 1, 6] and not hf_access.saved()
    assert issuer.posts[0] == ("/oauth/device", dict(client_id="public-test", scope="gated-repos"))
    assert len(issuer.files) == 1


@pytest.mark.parametrize("reason", ["expired", "denied", "cancelled", "wrong page"])
def test_device_ends_without_download(issuer, monkeypatch, reason):
    cancel = threading.Event()
    issuer.answers[:] = [_device(), {"error": "access_denied"}]
    if reason == "wrong page":
        issuer.answers[0]["verification_uri"] = "https://example.org"
    if reason == "expired":
        clock = iter([0, 121])
        from types import SimpleNamespace

        monkeypatch.setattr(hf_oauth, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    if reason == "cancelled":
        cancel.set()
    with pytest.raises(Refused):
        hf_oauth.device(cancel, lambda *_: None)
    assert len(issuer.posts) == {"expired": 1, "denied": 2, "cancelled": 0, "wrong page": 1}[reason]
    assert not issuer.files and not hf_access.saved()
