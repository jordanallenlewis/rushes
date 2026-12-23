"""The sign-in to a hub (#825): a code confirmed in the browser, and a token that is seen nowhere."""

import json
import logging
import os
import stat

import pytest

from rushes import hub, settings
from tests.hub_fake import TOKEN, FakeHub


def _code(f, *a, **kw):
    with pytest.raises(hub.HubError) as e:
        f(*a, **kw)
    assert TOKEN not in str(e.value) + repr(e.value.more)
    return e.value.code


def signed_in(fake_hub):
    s = hub.sign_in()
    assert s.ask()
    return s


def test_sign_in_waits_for_the_person_and_keeps_the_token_to_itself(fake_hub, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    fake_hub.pending = 1
    s = hub.sign_in()
    assert s.link == f"{fake_hub.url}/hub/device?code=BCDF-GHJK" and "ddd" not in repr(s)
    assert not s.ask() and hub.account() == ""
    assert s.ask() and s.handle == hub.account() == "example"
    f = settings.path().with_name("hub.json")
    assert json.loads(f.read_text())[fake_hub.url]["token"] == TOKEN
    if os.name == "posix":
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    others = [x for x in tmp_path.rglob("*") if x.is_file() and x != f]
    assert not [x for x in others if TOKEN.encode() in x.read_bytes()] and TOKEN not in caplog.text
    assert hub.sign_out() and not hub.sign_out() and TOKEN not in f.read_text()


def test_the_sign_in_goes_nowhere_else(fake_hub, tmp_path, monkeypatch):
    signed_in(fake_hub)
    fake_hub.asked.clear()
    hub.search()
    hub.index()
    hub.style("example/quick-cuts")
    assert not [1 for _, _, head, _ in fake_hub.asked if "Authorization" in head]  # reading is anonymous
    hub.as_person("GET", "/hub/v1/me")
    assert fake_hub.asked[-1][2]["Authorization"] == f"Bearer {TOKEN}"
    other = FakeHub(tmp_path)
    try:
        monkeypatch.setenv("RUSHES_HUB_URL", other.url)
        assert hub.account() == "" and _code(hub.as_person, "GET", "/hub/v1/me") == "signed_out" and not other.asked
        monkeypatch.setenv("RUSHES_HUB_URL", fake_hub.url)
        fake_hub.answers["/hub/v1/me"] = (307, b"", {"Location": f"{other.url}/hub/v1/me"})
        assert _code(hub.as_person, "GET", "/hub/v1/me") == "bad_answer" and not other.asked
    finally:
        other.close()


def test_the_page_to_open_is_always_the_hubs_own(fake_hub):
    good = {"device_code": "d" * 43, "user_code": "BCDF-GHJK", "expires_in": 300, "interval": 1}
    for uri in (
        "https://evil.example/hub/device",
        "javascript:alert(1)",
        "//evil.example",
        "/x\x1b[2J",
        None,
        "file:///hub/device",
    ):
        fake_hub.answers["/hub/v1/device"] = (200, good | {"verification_uri": uri}, None)
        assert hub.sign_in().link == f"{fake_hub.url}/hub/device?code=BCDF-GHJK"
    for change in (
        {"user_code": "\x1b[2J"},
        {"user_code": "a&b"},
        {"device_code": "short"},
        {"expires_in": 10**9},
        {"device_code": 4},
    ):
        fake_hub.answers["/hub/v1/device"] = (200, good | change, None)
        assert _code(hub.sign_in) == "bad_answer"
    fake_hub.answers["/hub/v1/device"] = (200, good | {"interval": 0}, None)
    assert hub.sign_in().every == 5


def test_no_and_too_late_end_the_sign_in(fake_hub):
    s = hub.sign_in()
    for word, code in (("access_denied", "access_denied"), ("expired_token", "expired_token"), ("\x1b[2J", "expired_token")):
        fake_hub.answers["/hub/v1/device/token"] = (400, {"error": word}, None)
        assert _code(s.ask) == code
    fake_hub.answers["/hub/v1/device/token"] = (400, {"error": "slow_down"}, None)
    before = s.every
    assert not s.ask() and s.every == before + 5
    fake_hub.answers["/hub/v1/device/token"] = (200, {"access_token": "x\r\nX-Evil: 1", "scope": "hub"}, None)
    assert _code(s.ask) == "bad_answer"
    s.ends = 0
    assert _code(s.ask) == "expired_token" and hub.account() == ""


def test_a_sign_in_the_hub_forgot_is_forgotten_here(fake_hub):
    signed_in(fake_hub)
    fake_hub.answers["/hub/v1/me"] = (401, {"error": "signed_out", "message": "no"}, None)
    assert _code(hub.as_person, "GET", "/hub/v1/me") == "signed_out" and hub.account() == ""


def test_an_agent_session_has_no_name_on_the_hub(fake_hub, monkeypatch):
    signed_in(fake_hub)
    fake_hub.asked.clear()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert _code(hub.as_person, "GET", "/hub/v1/me") == "agent" and not fake_hub.asked
