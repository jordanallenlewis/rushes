"""The sign-in to a hub (#825): a code confirmed in the browser, and a token that is seen nowhere."""

import json
import logging
import os
import stat
import time
import urllib.parse
from types import SimpleNamespace

import pytest

import rushes
from rushes import hub, hub_cli, hub_styles, settings, share
from rushes.cli import call, main
from rushes.contract import RushesError
from rushes.profile_builder import user_profiles_dir
from tests.hub_fake import (
    TOKEN,
    FakeHub,
    drip,
    start_hub,  # noqa: F401 - the fake_hub fixture
)


def _code(f, *a, **kw):
    with pytest.raises(hub.HubError) as e:
        f(*a, **kw)
    assert TOKEN not in str(e.value) + repr(e.value.more)
    return e.value.code


def signed_in(fake_hub):
    s = hub.sign_in()
    assert s.ask()
    s.keep()
    return s


def test_sign_in_waits_for_the_person_and_keeps_the_token_to_itself(fake_hub, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    fake_hub.pending = 1
    s = hub.sign_in()
    assert s.link == f"{fake_hub.url}/hub/device?code=BCDF-GHJK" and "ddd" not in repr(s)
    assert not s.ask() and hub.account() == ""
    assert s.ask() and s.handle == "example" and hub.account() == ""  # the person has not said yet that it is theirs
    s.keep()
    assert hub.account() == "example"
    f = settings.path().with_name("hub.json")
    assert json.loads(f.read_text())[fake_hub.url]["token"] == TOKEN
    if os.name == "posix":
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
    others = [x for x in tmp_path.rglob("*") if x.is_file() and x != f]
    assert not [x for x in others if TOKEN.encode() in x.read_bytes()] and TOKEN not in caplog.text
    assert hub.sign_out() == {"signed_out": True, "told": True} and TOKEN not in f.read_text() and not fake_hub.tokens
    assert hub.sign_out() == {"signed_out": False, "told": False}


def test_sign_out_works_without_the_hub_and_says_so(fake_hub, monkeypatch, capsys):
    down = "/hub/v1/device/token"
    for said, told in (
        ((503, {"error": "resting", "message": "x"}, None), False),
        ((200, b"<html>", None), True),
        ((401, {"error": "bad_token", "message": "over"}, None), True),
        ((302, b"", {"Location": "https://evil.example/"}), False),
        (drip(0.05), False),
    ):
        fake_hub.answers.pop(down, None)
        signed_in(fake_hub)
        fake_hub.answers[down] = said
        monkeypatch.setattr(hub, "SIGN_OUT_S", 0.5)
        assert hub.sign_out() == {"signed_out": True, "told": told} and hub.account() == ""
    fake_hub.answers.clear()
    signed_in(fake_hub)
    fake_hub.close()
    assert main(["profile", "sign-out", "--yes"]) == 0
    text = capsys.readouterr().out
    assert "signed out on this computer" in text and "was not told" in text and f"{fake_hub.url}/account" in text
    assert TOKEN not in text and hub.owes()


def test_a_busy_hub_does_not_end_a_sign_in(fake_hub):
    s = hub.sign_in()
    for said in ((503, {"error": "busy", "message": "x"}, {"Retry-After": "7"}), (429, b"", None), (502, b"<html>", None)):
        fake_hub.answers["/hub/v1/device/token"] = said
        assert not s.ask() and s.every <= 60
    fake_hub.answers["/hub/v1/device/token"] = (503, {"error": "busy", "message": "x"}, {"Retry-After": "9999"})
    assert not s.ask() and s.every == 60
    fake_hub.answers.clear()
    assert s.ask()
    fake_hub.answers["/hub/v1/device"] = (503, {"error": "busy", "message": "x"}, {"Retry-After": "90"})
    with pytest.raises(hub.HubError, match="too many people") as e:
        hub.sign_in()
    assert e.value.code == "busy" and "in 2 minutes" in e.value.fix


def test_a_token_whose_person_cannot_be_asked_is_not_lost(fake_hub):
    """The hub gives a token once: when the next answer fails, the same sign-in goes on."""
    s = hub.sign_in()
    fake_hub.answers["/hub/v1/me"] = (503, b"<html>", None)
    assert not s.ask() and s.offline and hub.account() == "" and TOKEN not in repr(s)
    fake_hub.answers["/hub/v1/device/token"] = (400, {"error": "expired_token", "message": "x"}, None)
    del fake_hub.answers["/hub/v1/me"]
    assert s.ask()
    s.keep()
    assert hub.account() == "example" and not s.token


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
        assert hub.account() == "" and _code(hub.as_person, "GET", "/hub/v1/me") == "signed_out"
        assert [p for _, p, _, _ in other.asked] == ["/hub/v1"] and "Authorization" not in other.asked.pop()[2]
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


# ---- no token is left behind
OLD, NEW = "rht_" + "o" * 43, "rht_" + "n" * 43


def _file():
    return settings.path().with_name("hub.json")


def _fresh(fake_hub, *give):
    fake_hub.tokens.clear()
    fake_hub.give = list(give)
    fake_hub.people |= {OLD: "older", NEW: "newer"}


def test_a_token_that_leads_nowhere_is_given_back(fake_hub, monkeypatch):
    def failing(fake_hub, s):
        """The ways a sign-in ends after its token came."""
        me = "/hub/v1/me"
        down = (503, b"<html>", None)

        def no_handle():
            fake_hub.answers[me] = (200, {"handle": None}, None)
            assert _code(s.ask) == "no_handle"

        def left():
            fake_hub.answers[me] = down
            assert not s.ask()
            s.drop()

        def ran_out():
            fake_hub.answers[me] = down
            assert not s.ask()
            s.ends = 0
            assert _code(s.ask) == "expired_token"

        def wrong_kind():
            fake_hub.answers["/hub/v1/device/token"] = (200, {"access_token": NEW, "scope": "compute"}, None)
            fake_hub.tokens.add(NEW)
            with pytest.raises(hub.HubError):
                s._ask()
            fake_hub.answers.clear()
            s.drop()

        def not_theirs():
            assert s.ask()
            s.drop()

        def not_saved():
            assert s.ask()
            with monkeypatch.context() as m:
                m.setattr("rushes.lan._write_private", lambda *_a: (_ for _ in ()).throw(OSError("full")))
                with pytest.raises(OSError):
                    s.keep()
                s.drop()

        def nothing_can_be_written():
            with monkeypatch.context() as m:
                m.setattr("rushes.lan._write_private", lambda *_a: (_ for _ in ()).throw(OSError("full")))
                with pytest.raises(OSError):
                    s.ask()

        return no_handle, left, ran_out, wrong_kind, not_theirs, not_saved, nothing_can_be_written

    for i in range(7):
        fake_hub.answers.clear()
        _fresh(fake_hub, NEW)
        way = failing(fake_hub, hub.sign_in())[i]
        way()
        assert fake_hub.tokens == set() and hub.account() == "", way.__name__
        assert ("DELETE", f"Bearer {NEW}") in [(m, h.get("Authorization")) for m, _, h, _ in fake_hub.asked], way.__name__
        fake_hub.asked.clear()


def test_a_code_that_is_left_is_ended_whatever_became_of_it(fake_hub):
    """The hub ends it by its code: also a token whose answer was lost on the way."""
    _fresh(fake_hub, NEW)
    s = hub.sign_in()
    assert json.loads(fake_hub.asked[-1][3])["version"] == rushes.__version__  # the page there shows it
    s.drop()  # before anybody confirmed it
    assert fake_hub.codes == {} and not hub.owes() and "code:" not in _file().read_text()

    s, path = hub.sign_in(), "/hub/v1/device/token"

    def lost(say):
        fake_hub.answers.clear()
        fake_hub.reply("POST", path, json.dumps({"device_code": s.secret}).encode(), {})
        say.connection.close()

    fake_hub.answers[path] = lost
    assert not s.ask() and s.offline and fake_hub.tokens == {NEW}
    s.drop()
    assert fake_hub.tokens == set() and "code:" not in _file().read_text()


def test_a_code_goes_back_later_when_the_hub_is_down_or_the_program_ends(fake_hub, monkeypatch):
    _fresh(fake_hub, NEW)
    s, path = hub.sign_in(), "/hub/v1/device/token"
    fake_hub.answers[path] = (503, b"<html>", None)
    s.drop()
    assert fake_hub.codes and hub._due() and not hub.owes()  # nobody was signed in, so there is nothing to tell the person
    fake_hub.answers.clear()
    hub._rests.clear()
    hub.search()
    assert not fake_hub.codes and not hub._due()
    hub.sign_in()  # and the program ends
    hub.search()
    assert fake_hub.codes  # it may still be wanted
    later = time.time() + 300 + hub.HOLD_S + 1
    monkeypatch.setattr(hub, "time", SimpleNamespace(**{**vars(time), "time": lambda: later}))
    hub.search()
    assert not fake_hub.codes


def test_a_hub_that_cannot_end_a_code_yet_is_told_once_it_can(fake_hub):
    _fresh(fake_hub, NEW)
    s, path = hub.sign_in(), "/hub/v1/device/token"
    assert s.ask()

    def older(say):  # it knows tokens only
        if not say.headers.get("Authorization"):
            return say.say(401, {"error": "signed_out", "message": "x"})
        fake_hub.tokens.discard(NEW)
        return say.say(200, {"ok": True})

    fake_hub.answers[path] = older
    s.drop()
    assert not fake_hub.tokens and not hub.owes()  # the token is over there, whatever becomes of the code
    assert hub._due() == [hub.CODE + s.secret]
    fake_hub.answers.clear()
    hub._rests.clear()
    hub.search()
    assert not hub._due() and not fake_hub.codes


def test_old_leftovers_do_not_hold_up_a_search(fake_hub):
    signed_in(fake_hub)
    with hub._accounts_open() as rows:
        hub._ended(rows).update({f"{hub.CODE}{n:043}": time.time() - 100 - n for n in range(60)})
    fake_hub.asked.clear()
    hub.search()
    ended = [m for m, _, _, _ in fake_hub.asked].count("DELETE")
    contacts = len(fake_hub.asked) - ended
    assert 0 < ended <= 3 * contacts and len(hub._due()) == 60 - ended
    fake_hub.asked.clear()
    assert hub.sign_out() == {"signed_out": True, "told": True}  # the one that was asked for goes first
    assert fake_hub.asked[0][2]["Authorization"] == f"Bearer {TOKEN}" and len(fake_hub.asked) == 3


def test_signing_out_while_shared_styles_are_off_tells_the_hub(fake_hub):
    signed_in(fake_hub)
    settings.write({}, hub=False)
    assert not hub.enabled()
    fake_hub.asked.clear()
    assert hub.sign_out() == {"signed_out": True, "told": True} and not fake_hub.tokens
    assert [(m, p) for m, p, _, _ in fake_hub.asked] == [("DELETE", "/hub/v1/device/token")]
    with hub._accounts_open() as rows:
        hub._ended(rows)[TOKEN] = time.time() - 1
    hub.settle()  # by itself, nothing is asked while they are off
    assert hub.owes() and len(fake_hub.asked) == 1


def test_the_code_of_a_kept_sign_in_is_never_sent_back(fake_hub):
    """The hub would end the token that came of it."""
    s = hub.sign_in()
    assert s.ask()
    s.keep()
    s.drop()
    hub.settle(1)
    assert fake_hub.tokens == {TOKEN} and "DELETE" not in [m for m, _, _, _ in fake_hub.asked]
    assert "code:" not in _file().read_text() and s.secret not in _file().read_text()


def test_who_may_not_write_is_told_why_and_where(fake_hub):
    signed_in(fake_hub)
    said = {"code": "muted", "message": "You can't share right now.\u202e", "more": "x"}
    fake_hub.answers["/hub/v1/me"] = (200, {"handle": "example", "may_write": False, "why_not": said, "since": None}, None)
    assert hub.whose()["why_not"] == {"code": "muted", "message": "You can't share right now."}
    for bad in (None, "x", ["y"]):
        fake_hub.answers["/hub/v1/me"] = (200, {"handle": "example", "may_write": False, "why_not": bad}, None)
        assert hub.whose()["why_not"] is None
    for status, word in ((403, "muted"), (409, "no_handle")):
        fake_hub.answers["/hub/v1/reports"] = (status, {"error": word, "message": "x"}, None)
        with pytest.raises(hub.HubError) as e:
            hub_styles.report("example/quick-cuts", "spam")
        assert (e.value.code, e.value.fix) == (word, f"open {fake_hub.url}/account#shared")


def test_a_sign_in_that_is_replaced_is_given_back(fake_hub):
    _fresh(fake_hub, OLD, NEW)
    one, two = hub.sign_in(), hub.sign_in()
    assert one.ask() and two.ask()
    one.keep()
    assert hub.account() == "older"
    two.keep()
    hub.settle(1)
    assert hub.account() == "newer" and fake_hub.tokens == {NEW} and not hub.owes()
    assert OLD not in _file().read_text()


def test_a_late_no_to_the_old_sign_in_leaves_the_new_one(fake_hub):
    _fresh(fake_hub, OLD, NEW)
    signed_in(fake_hub)

    def late(say):  # while the old one is being refused, somebody signs in again
        fake_hub.answers.clear()
        signed_in(fake_hub)
        say.say(401, {"error": "bad_token", "message": "x"})

    fake_hub.answers["/hub/v1/me/styles"] = late
    assert hub.as_person("GET", "/hub/v1/me/styles") is not None  # asked again, as the new one
    assert hub.account() == "newer" and fake_hub.asked[-1][2]["Authorization"] == f"Bearer {NEW}"


def test_a_hub_that_was_down_hears_of_it_at_the_next_contact(fake_hub, monkeypatch):
    signed_in(fake_hub)
    token = "/hub/v1/device/token"
    fake_hub.answers[token] = (503, b"<html>", None)
    assert hub.sign_out() == {"signed_out": True, "told": False} and hub.account() == "" and hub.owes()
    assert hub_cli.state()["ending"] is True and TOKEN not in json.dumps(hub_cli.state())
    if os.name == "posix":
        assert stat.S_IMODE(_file().stat().st_mode) == 0o600
    fake_hub.answers.clear()
    fake_hub.asked.clear()
    assert hub.search()["styles"] and not [
        m for m, _, _, _ in fake_hub.asked if m == "DELETE"
    ]  # it just did not answer: not at every request
    hub._rests.clear()
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    hub.search()
    assert hub.owes()  # an agent session says nothing in the person's name, not even this
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert hub.search()["styles"] and not hub.owes() and not fake_hub.tokens and TOKEN not in _file().read_text()
    assert "Authorization" not in next(h for m, p, h, _ in reversed(fake_hub.asked) if m == "GET")


def test_a_program_that_ends_in_between_leaves_no_token(fake_hub, monkeypatch):
    """The token came, and nobody said whose it is: it stands in the file, and goes back when the time for that is over."""
    s = hub.sign_in()
    assert s.ask() and not hub.owes()
    hub.search()
    assert fake_hub.tokens  # there is still time to say yes
    later = time.time() + 300 + hub.HOLD_S + 1
    monkeypatch.setattr(hub, "time", SimpleNamespace(**{**vars(time), "time": lambda: later}))  # this module's clock alone
    assert hub.owes() and hub.search() and not fake_hub.tokens
    assert _code(s.keep) == "expired_token" and hub.account() == ""


def test_at_the_terminal_the_person_says_that_it_is_them(fake_hub, monkeypatch, capsys):
    monkeypatch.setattr(hub_cli.webbrowser, "open", lambda _u: True)
    assert call(["profile", "sign-in"])[0]["error"]["fix"].endswith("--yes") and hub.account() == ""
    monkeypatch.setattr(hub_cli, "_asks", lambda _a: True)
    asked = []
    for said, handle in (("", ""), ("n", ""), ("y", "example")):
        monkeypatch.setattr("builtins.input", lambda q, s=said: asked.append(q) or s)
        assert main(["profile", "sign-in"]) == 0 and hub.account() == handle and bool(fake_hub.tokens - {"x"}) == bool(handle)
    assert "signed in as @example. Is this you?" in asked[0] and "nothing was saved" in capsys.readouterr().out
    assert hub.sign_out()["told"] and main(["profile", "sign-in", "--yes"]) == 0 and hub.account() == "example"


# ---- publishing, rating, reporting
REF = "example/my-show"
MY = 'description = "My show"\nextends = "talking-head"\n[cut]\nmax_pause = 0.4\n[scan]\nwords = ["zanzibar", "somebody"]\n'


def _mine(name="my-show", text=MY):
    f = user_profiles_dir() / f"{name}.toml"
    f.write_text(text)
    return f


def _posts(fake_hub):
    return [(m, p) for m, p, _, _ in fake_hub.asked if m != "GET" and "/device" not in p]


def test_the_person_sees_all_of_it_and_only_that_is_sent(fake_hub):
    signed_in(fake_hub)
    _mine()
    plan = hub_styles.publish("my-show", changes="first one", good_for="talks")
    text = "\n".join(plan.lines)
    assert all(row in text for row in plan.data["file"].splitlines()) and "scan.words" in text and "first one" in text
    assert "zanzibar" not in text + json.dumps(plan.data) and "somebody" not in text + json.dumps(plan.data)
    n = len(json.loads(plan.data["lock"])["shared"])
    assert f"With it goes its lock: all {n} look settings" in text and "Licence CC0-1.0: anyone may use and change it" in text
    assert _posts(fake_hub) == []
    d = plan.do()
    assert d["created"] and d["page"].endswith(f"/styles/{REF}") and not d["note"]
    sent = json.loads(next(b for m, p, _, b in fake_hub.asked if m == "POST" and p.endswith("/versions")))
    assert sent == {"file": plan.data["file"], "lock": plan.data["lock"], "base": 0, "licence": "CC0-1.0",
                    "changes": "first one", "good_for": "talks"}  # fmt: skip
    assert not [1 for m, p, _, b in fake_hub.asked if b"zanzibar" in b or b"somebody" in b or TOKEN.encode() in b]


def test_a_setting_that_only_the_lock_mentions_is_shown(fake_hub):
    """The lock says that you had music of your own, never which: the person reads that before it is public."""
    signed_in(fake_hub)
    _mine(text='extends = "talking-head"\n[cut]\nmax_pause = 1.4\n[sound]\nlibrary = "my-own-sounds"\n')
    plan = hub_styles.publish("my-show")
    said = "\n".join(plan.lines)
    assert plan.data["lock_says_you_set"] == ["sound.library"]
    assert "The lock also says that you set, without the value: sound.library" in said
    assert "my-own-sounds" not in said + json.dumps(plan.data)


def test_publishing_needs_what_was_shown(fake_hub, monkeypatch, capsys):
    signed_in(fake_hub)
    f = _mine()
    for argv in (["publish", "my-show"], ["publish", "my-show", "--yes"], ["publish", "my-show", "--yes", "--json"]):
        assert main(["profile", *argv]) == 0  # no person at a terminal: it only shows
        assert '"done": true' not in capsys.readouterr().out
    monkeypatch.setattr(hub_cli, "_asks", lambda _a: True)
    for typed in ("", "y", "yes", "my-show"):
        monkeypatch.setattr("builtins.input", lambda _q, t=typed: t)
        assert main(["profile", "publish", "my-show", "--yes"]) == 0
    assert _posts(fake_hub) == []
    seen = hub_styles.publish("my-show").data["seen"]
    assert hub_styles.publish("my-show").data["seen"] == seen
    f.write_text(MY.replace("0.4", "0.5"))
    assert hub_styles.publish("my-show").data["seen"] != seen
    assert hub_styles.publish("my-show", good_for="talks").data["seen"] != hub_styles.publish("my-show").data["seen"]
    monkeypatch.setattr("builtins.input", lambda _q: REF)
    assert main(["profile", "publish", "my-show"]) == 0 and [m for m, _ in _posts(fake_hub)] == ["POST"]
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert _code(hub_styles.publish, "my-show") == "agent"


def test_a_version_the_person_did_not_know_of_is_shown_again(fake_hub, monkeypatch, capsys):
    signed_in(fake_hub)
    _mine()
    hub_styles.publish("my-show").do()
    _mine(text=MY.replace("0.4", "0.5"))
    asked = []

    def typed(q):
        asked.append(q)
        if len(asked) == 1:  # meanwhile, on another computer
            fake_hub.styles[REF][2] = fake_hub.styles[REF][1]
        return REF

    monkeypatch.setattr(hub_cli, "_asks", lambda _a: True)
    monkeypatch.setattr("builtins.input", typed)
    assert main(["profile", "publish", "my-show"]) == 0
    text = capsys.readouterr().out
    assert (
        len(asked) == 2 and "another version came in between" in text and "version 3" in text and max(fake_hub.styles[REF]) == 3
    )


def test_a_conflict_without_end_ends(fake_hub, monkeypatch):
    signed_in(fake_hub)
    _mine()
    asked = []
    fake_hub.answers[f"/hub/v1/profiles/{REF}/versions"] = (409, {"error": "version_conflict", "message": "x"}, None)
    monkeypatch.setattr(hub_cli, "_asks", lambda _a: True)
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or REF)
    assert main(["profile", "publish", "my-show"]) != 0 and len(asked) == 4


def test_the_number_of_a_withdrawn_style_goes_on(fake_hub):
    signed_in(fake_hub)
    _mine()
    hub_styles.publish("my-show").do()
    hub_styles.withdraw("my-show").do()
    assert _code(hub_styles.withdraw, "my-show") == "gone" and _code(hub_styles.withdraw, "never-was") == "not_found"
    _mine(text=MY.replace("0.4", "0.5"))
    plan = hub_styles.publish("my-show")
    assert plan.data["base"] == 1 and "public again" in "\n".join(plan.lines)
    assert plan.do()["created"] and max(fake_hub.styles[REF]) == 2 and REF not in fake_hub.withdrawn
    assert _code(hub_styles.withdraw, "my-show@3") == "not_found"
    fake_hub.removed.add(REF)
    n = len(_posts(fake_hub))
    assert _code(hub_styles.publish, "my-show") == "removed" and _code(hub_styles.withdraw, "my-show") == "gone"
    assert len(_posts(fake_hub)) == n


def test_nobody_there_is_a_no(fake_hub, monkeypatch, capsys):
    """An empty input that calls itself a terminal, as on Windows."""

    def empty(_q):
        raise EOFError

    signed_in(fake_hub)
    _mine()
    monkeypatch.setattr(hub_cli, "_asks", lambda _a: True)
    monkeypatch.setattr("builtins.input", empty)
    assert main(["profile", "publish", "my-show"]) == 0 and main(["profile", "get", "example/quick-cuts"]) == 0
    assert _posts(fake_hub) == [] and not (user_profiles_dir() / "quick-cuts.toml").exists()


def test_private_words_stop_a_publish(fake_hub):
    signed_in(fake_hub)
    _mine()
    for kw in (
        {"good_for": "see https://evil.example"},
        {"changes": "mail me@example.org"},
        {"not_for": "x" * 201},
        {"name": "Bad Name"},
    ):
        with pytest.raises(RushesError):
            hub_styles.publish("my-show", **kw)
    assert _posts(fake_hub) == []


def test_a_hub_that_shows_something_else_is_told(fake_hub):
    signed_in(fake_hub)
    _mine()
    plan = hub_styles.publish("my-show")
    other = fake_hub.styles["example/quick-cuts"][1][0]
    fake_hub.answers[f"/hub/v1/profiles/{REF}/versions/1.toml"] = (200, other, None)
    assert "other settings" in plan.do()["note"]


def test_withdraw_rate_and_report(fake_hub):
    fake_hub.add("sam/loud@1")
    assert _code(hub_styles.rate, "sam/loud", 4) == "signed_out"
    signed_in(fake_hub)
    fake_hub.asked.clear()
    assert hub_styles.rate("sam/loud", 4, {"pacing": "well"}, "calm")["version"] == 1
    assert hub_styles.report("sam/loud@1", "spam", "why")["done"]
    assert _code(hub_styles.withdraw, "sam/loud") == "not_yours"
    plan = hub_styles.withdraw("quick-cuts")
    assert [m for m, _ in _posts(fake_hub)] == ["PUT", "POST"]
    plan.do()
    assert "example/quick-cuts" in fake_hub.withdrawn
    for bad in ((0, {}), (6, {}), (None, {}), (True, {}), (3, {"evil": "well"}), (3, {"pacing": "great"})):
        with pytest.raises(RushesError):
            hub_styles.rate("sam/loud", *bad)
    assert _code(hub_styles.rate, "example/quick-cuts", 5) == "own_style"


# ---- while new versions wait, and after an account was deleted
def _me(fake_hub):
    signed_in(fake_hub)
    (user_profiles_dir() / "my-show.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.4\n')


def test_publishing_that_rests_is_said_before_anything_is_typed(fake_hub):
    _me(fake_hub)
    for says, code in (
        ({"writing": True, "publishing": False}, "publishing_rests"),
        ({"writing": False, "publishing": False}, "read_only"),
        ({"writing": False}, "read_only"),
    ):
        fake_hub.answers["/hub/v1"] = (200, {"hub": "test.hub", "api": 1} | says, None)
        with pytest.raises(hub.HubError) as e:
            hub_styles.publish("my-show")
        assert e.value.code == code and "again later" in e.value.fix
    for fine in (
        (200, {"writing": True, "publishing": True}, None),
        (200, {"writing": True}, None),
        (200, {}, None),  # a hub that says nothing about it
        (503, {"error": "resting", "message": "x"}, None),  # not this answer's business: publishing itself says what is wrong
    ):
        fake_hub.answers["/hub/v1"] = fine
        assert hub_styles.publish("my-show").data["version"] == 1


def test_publishing_that_rests_in_between_is_said_plainly(fake_hub):
    _me(fake_hub)
    plan = hub_styles.publish("my-show")
    fake_hub.answers["/hub/v1/profiles/example/my-show/versions"] = (
        503, {"error": "publishing_rests", "message": "x\x1b[2J"}, {"Retry-After": "3600"},
    )  # fmt: skip
    with pytest.raises(hub.HubError) as e:
        plan.do()
    assert e.value.code == "publishing_rests" and e.value.more["retry_after"] == 3600
    assert "nothing was published" in e.value.message and "in 60 minutes" in e.value.fix and "\x1b" not in str(e.value)


def test_a_new_account_on_the_day_the_old_one_was_deleted(fake_hub):
    """Asking again would not help before midnight, so the wait for the code ends."""
    s = hub.sign_in()
    for path, ask in (("/hub/v1/device/token", s.ask), ("/hub/v1/device", hub.sign_in)):
        fake_hub.answers[path] = (429, {"error": "account_again", "message": "x"}, {"Retry-After": "18000"})
        with pytest.raises(hub.HubError) as e:
            ask()
        assert e.value.code == "account_again" and "deleted" in e.value.message and "in 5 hours" in e.value.fix


def test_when_the_day_is_used_up_writing_waits_until_tomorrow_and_reading_goes_on(fake_hub):
    signed_in(fake_hub)
    path = "/hub/v1/profiles/example/quick-cuts/comments"
    for status, word, wait, when in (
        (503, "busy", "30000", "tomorrow"),
        (429, "daily_limit", "30000", "tomorrow"),
        (503, "busy", "60", "in 1 minute"),
        (429, "daily_limit", "600", "in 10 minutes"),
    ):
        fake_hub.answers[path] = (status, {"error": word, "message": "The check rests"}, {"Retry-After": wait})
        with pytest.raises(hub.HubError) as e:
            hub_styles.comment("example/quick-cuts", "Thank you")
        assert e.value.code == word and when in e.value.fix, (word, wait, e.value.fix)
        if when == "tomorrow":
            assert "still work" in e.value.fix and "signing in" not in e.value.message
        assert hub.search()["styles"]


# ---- what goes out in the person's name
LINES = ("rate sam/loud --stars 4", "report sam/loud --reason spam", "withdraw quick-cuts", "sign-out")


def _sent(fake_hub):
    return [(m, p) for m, p, _, _ in fake_hub.asked if m != "GET"]


def test_nothing_is_sent_in_your_name_without_a_yes(fake_hub, monkeypatch, capsys):
    fake_hub.add("sam/loud@1")
    signed_in(fake_hub)
    fake_hub.asked.clear()
    for line in LINES:
        for more in ([], ["--json"]):  # no terminal
            env, code = call(["profile", *line.split(), *more])
            assert code != 0 and "--yes" in env["error"]["fix"], line
    monkeypatch.setattr(hub_cli, "_asks", lambda _a: True)
    asked = []
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "n")
    for line in LINES:
        assert main(["profile", *line.split()]) == 0
    assert len(asked) == len(LINES) and _sent(fake_hub) == [] and hub.account() == "example"
    assert "with your handle" in capsys.readouterr().out
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    for line in LINES:
        assert "for the person to do" in call(["profile", *line.split(), "--yes"])[0]["error"]["message"], line
    assert _sent(fake_hub) == []
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    monkeypatch.setattr("builtins.input", lambda _q: "y")
    assert main(["profile", *LINES[0].split()]) == 0 and len(_sent(fake_hub)) == 1
    monkeypatch.setattr(hub_cli, "_asks", lambda _a: False)
    for line in LINES[1:]:
        assert main(["profile", *line.split(), "--yes"]) == 0
    assert [m for m, _ in _sent(fake_hub)] == ["PUT", "POST", "DELETE", "DELETE"] and hub.account() == ""


def test_the_note_of_a_report_holds_nothing_private(fake_hub):
    signed_in(fake_hub)
    fake_hub.asked.clear()
    for note in ("see https://evil.example", "write to me@example.org", "it is in D:/Videos/take"):
        with pytest.raises(RushesError) as e:
            hub_styles.report("example/quick-cuts", "spam", note)
        assert "the note" in e.value.message
    assert _sent(fake_hub) == []
    assert hub_styles.report("example/quick-cuts", "spam", "It copies mine")["done"]


# ---- the address of a video holds nothing private
PRIVATE = [
    "https://example.com?mail=bob@example.com",
    "https://example.com/?mail=bob@example.com",
    "https://example.com/w?u=bob%40example.com",
    "https://example.com/w?u=bob%2540example.com",  # packed twice
    "https://example.com/w?u=%2562ob%252540example.com",
    "https://example.com/w#bob@example.com",
    "https://example.com/w?u=bob%EF%BC%A0example.com",  # a wide "@"
    "https://example.com/w?next=https://example.org/%3Fmail=bob@example.com",  # behind another address
    "https://example.com/w?e=www.bob@example.com",
    "https://example.com/mailto:bob@example.com",
    "https://bob@example.com/w",
    "https://@example.com/w",
    "https://example.com/w?user=bob",
    "https://example.com/w?a=1&Login=bob",
    "https://example.com/w?access_token=abc123",
    "https://example.com/w?key=ghp_" + "a" * 36,
    "https://nas.local/x",
    "https://NAS.Local/x",
    "https://nas.lan/x",
    "https://nas.home/x",
    "https://nas.home.arpa/x",
    "https://nas.internal/x",
    "https://nas.localdomain/x",
    "https://fritz.box/x",
    "https://nas.fritz.box/x",
    "https://nas.tail1a2b.ts.net/x",
    "https://" + "192.168" + ".1.5.nip.io/x",  # split for the scrub check
    "https://192-168-1-5.example.com/x",
    "https://example.com/w?u=https%3A%2F%2Fnas.local%2Fx",
    "https://example.com/w?ip=" + "192.168" + ".1.5",
    "https://example.com/w?ip=192%252e168.1.5",
    "https://example.com/w?p=http://localhost/x",
    "https://mias-pc.example.com/x",
    "https://example.com/w/MIAS-PC/x",
    "https://example.com/w?by=somebody_mias-pc",
    "https://example.com/w?by=mias%252Dpc",
    "https://b.example.com/v.mp4?X-Amz-Credential=ASIAQQ&x=1",
    "https://x.example.com/v?next=https://y.example.org/w?token=abcdef",  # inside another address
    "https://x.example.com/v?next=https%3A%2F%2Fy.example.org%2Fw%3Femail%3Dbob",
    "https://x.example.com/v?next=https://y.example.org/w?a=b?X-Amz-Signature=abc",
    "https://x.example.com/v?a=b=c/login=bob",
    "https://example.com/w?q=" + "192.168" + ".1.5.",
    "https://example.com/w?q=" + "192.168" + ".001.005",
    "https://example.com/w?sid=1234567890123456789012",
    "https://example.com/w?secret_key=abc",
    "https://example.com/w?passcode=abc",
    "https://example.com/w?u=//nas/v",
    "https://b.example.com/v.mp4?a=1&X-Amz-Security-Token=IQoJb3",
    "https://b.example.com/v.mp4?X-Goog-Signature=abcdef0123",
    *(
        f"https://example.com/w?{k}=abc"
        for k in (
            "client_secret",
            "access_key",
            "api-key",
            "my_token",
            "authkey",
            "jwt",
            "PHPSESSID",
            "user-name",
            "user[name]",
            "account",
        )
    ),
    "https://example.com/w?session=1b2c3d4e-aaaa-bbbb-cccc-0123456789ab",
    *(
        f"https://example.com/w?u={u}"
        for u in (
            "http://[fe80::1]/",
            "http://[fd00::1:2]:80/",
            "http://nas/",
            "nas.localnet",
            "speedport.ip",
            "%5C%5Cnas%5Cshare",
            "http://8.8.8.8/x",
            "http%3A%2F%2Fnas%3A8080",
        )
    ),
]


@pytest.mark.parametrize("url", PRIVATE)
def test_a_video_address_that_tells_something_private_is_refused(url, monkeypatch):
    monkeypatch.setattr(share, "local_names", lambda: ("mias-pc",))
    with pytest.raises(RushesError) as e:
        hub_styles._my_video({"title": "One", "url": url})
    assert "bob" not in e.value.message and "nas" not in e.value.message and "mias" not in e.value.message


@pytest.mark.parametrize(
    "url",
    [
        "https://www.example.com/watch?v=dQw4w9WgXcQ&t=120s&list=PL0123_-x",
        "https://example.com/@some-channel/video/7301234567890123456",
        "https://video.example.org/watch/five-tools",
        "https://player.example.org/video/76979871?h=8272103f6e#t=30",
        "https://example.org/homes/films/my%20week",
        "https://example.org/w/%E2%98%95-caf%C3%A9",
        "https://homes.example/local/lan",
        "https://xn--bcher-kva.example/x",
        "https://example.org/talks/watch?session=12",
        "https://example.org/film_1.2.3.4",
        "https://example.org/release/2.10.3.1/",
        "https://example.org/w?search_query=localhost",
        "https://example.org/top-5-4-3-2-1",
    ],
)
def test_the_plain_address_of_a_video_page_goes_through(url, monkeypatch):
    monkeypatch.setattr(share, "local_names", lambda: ("mias-pc",))
    assert hub_styles._my_video({"title": "One", "url": url}) == {"title": "One", "url": url}


def test_a_link_into_a_home_network_is_shown_to_nobody(fake_hub):
    """Opening it would ask a machine in the visitor's own home."""
    urls = [
        f"https://{h}/x"
        for h in ("nas.local", "router.lan", "fritz.box", "a.home.arpa", "192-168-1-1.example.org", "video.example.org")
    ]
    assert [v["site"] for v in hub._videos([{"title": "", "url": u} for u in urls])] == ["video.example.org"]


@pytest.mark.parametrize("times", range(4))
def test_inside_another_address_it_is_refused_too(times, monkeypatch):
    monkeypatch.setattr(share, "local_names", lambda: ("mias-pc",))
    for url in PRIVATE:
        inner = url
        for _ in range(times):
            inner = urllib.parse.quote(inner, safe="")
        for outer in (f"https://video.example.org/w?a=1&next={inner}", f"https://video.example.org/w/{inner}"):
            assert share.address_problem(outer, share.local_names()) or url == "https://@example.com/w", outer
