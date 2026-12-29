"""System stores, legacy migration, private account data and revocation across restarts."""

from __future__ import annotations

import ctypes
import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import credential_store as store
from rushes import hub, hub_credentials, lan
from tests.hub_fake import TOKEN, when

CANCEL = "c" * 43
PREVIOUS = "p" * 43
OTHER = "https://hub.example"
ME = dict(account_id="person-1", handle=None, label="Account 123456", expires_at=when(1), permissions=["hub", "saved"])


def old_file(site):
    doc = {
        site: {"handle": "example", "token": TOKEN},
        OTHER: {"handle": "example", "token": TOKEN},
        "ended": {site: {PREVIOUS: time.time() - 1, "code:" + CANCEL: time.time() - 1}},
    }
    path = hub._account_file()
    lan._write_private(path, json.dumps(doc).encode())
    return path


def lock(*args, **kwargs):
    raise store.Unavailable()


def test_interrupted_migration(fake_hub, fake_store, monkeypatch, caplog, tmp_path):
    path = old_file(fake_hub.url)
    original = path.read_bytes()

    def interrupt(*_):
        raise OSError("full")

    with monkeypatch.context() as m:
        m.setattr(lan, "_write_private", interrupt)
        assert hub.snapshot() == ("", {}, {})
        assert path.read_bytes() == original
    assert hub.account() == "example"
    assert len(fake_store) == 4  # two different sites, a cancellation request and an ended token
    assert not fake_hub.asked
    assert hub.owes()
    for value in (TOKEN, PREVIOUS, CANCEL):
        assert value in fake_store.values() and value not in caplog.text
        assert all(value.encode() not in f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())
    assert not hub.identity()["desktop"] and hub.identity()["permissions"] == ["hub"]
    hub.settle()
    assert not hub._due() and list(fake_store.values()) == [TOKEN, TOKEN]
    assert fake_hub.asked[0][2]["Authorization"] == f"Bearer {PREVIOUS}"
    assert json.loads(fake_hub.asked[1][3]) == {"device_code": CANCEL}
    assert hub.sign_out()["signed_out"] and len(fake_store) == 1


def test_unverified_writes_do_not_activate_or_replace_the_file(fake_hub, fake_store, monkeypatch):
    path = old_file(fake_hub.url)
    original = path.read_bytes()
    access = store.access

    def wrong(action, *args, **kwargs):
        return PREVIOUS if action == "read" else access(action, *args, **kwargs)

    monkeypatch.setattr(store, "access", wrong)
    assert not hub.identity() and hub.store_locked() and path.read_bytes() == original
    with pytest.raises(hub.HubError) as exc:
        hub.sign_in()
    assert exc.value.code == "store_locked" and not fake_hub.asked


def test_no_store_no_implicit_session_and_no_migration(fake_hub, fake_store, monkeypatch):
    path = old_file(fake_hub.url)
    original = path.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(store, "access", lock)
        assert hub.snapshot() == ("", {}, {}) and hub.store_locked()
        with pytest.raises(hub.HubError, match="credential store"):
            hub.require_store()
        assert not fake_hub.asked
        s = hub.sign_in(session_only=True)
        assert s.ask() and s.handle == "example"
        s.keep()
        assert hub.identity()["session_only"] and hub.account() == "example"
        assert hub.update_library(TOKEN, {"picture_on": True})
        hub.end_session()
        assert not hub.identity() and not fake_hub.tokens and not fake_store
        assert path.read_bytes() == original
    hub.require_store(unlock=True)
    assert not hub.store_locked() and hub.account() == "example" and TOKEN not in path.read_text()


def test_drop_after_lost_reply_goes_to_exact_site(fake_hub, fake_store, monkeypatch):
    site = fake_hub.url
    hub.hold_desktop(site, CANCEL)
    assert CANCEL not in hub._account_file().read_text() and CANCEL in fake_store.values()
    hub.settle()
    assert not fake_hub.asked
    with monkeypatch.context() as m:
        m.setenv("RUSHES_HUB_URL", "none")
        hub.drop_desktop(site, CANCEL)
        assert not fake_hub.asked and not hub._due()
    fake_hub.answers["/hub/v1/desktop/token"] = (200, {"ok": True}, None)
    hub.search()
    (request,) = [r for r in fake_hub.asked if r[0] == "DELETE"]
    assert request[1] == "/hub/v1/desktop/token" and json.loads(request[3]) == {"device_code": CANCEL}
    assert not fake_store and not hub._due()


def test_locked_after_sign_in_can_still_sign_out_locally(fake_hub, fake_store, monkeypatch):
    site = fake_hub.url
    hub.hold_desktop(site, CANCEL)
    hub.keep_desktop(site, CANCEL, TOKEN, ME)
    assert hub.identity()["label"] == ME["label"] and not hub.account()
    assert hub.update_library(TOKEN, {"saved": ["only on the website"]})
    with pytest.raises(hub.HubError, match="public handle"):
        hub.handle()
    with monkeypatch.context() as m:
        m.setattr(store, "access", lock)
        assert not hub.identity() and hub.store_locked()
        assert hub.sign_out() == {"signed_out": True, "told": False}
        assert not fake_hub.asked
    assert "only on the website" not in hub._account_file().read_text()
    assert not hub.identity() and hub.owes() and list(fake_store.values()) == [TOKEN]
    hub._rests.clear()  # a fresh process with the same credential store
    fake_hub.answers["/hub/v1/desktop/token"] = (200, {"ok": True}, None)
    hub.search()
    (request,) = [r for r in fake_hub.asked if r[0] == "DELETE"]
    assert request[1] == "/hub/v1/desktop/token" and request[2]["Authorization"] == f"Bearer {TOKEN}"
    assert not fake_store and not hub.owes()


def test_cache_and_late_replies_do_not_cross_accounts(fake_hub, fake_store, monkeypatch):
    site = fake_hub.url
    hub.hold_desktop(site, CANCEL)
    hub.keep_desktop(site, CANCEL, TOKEN, ME)
    assert hub.update_library(TOKEN, {"saved": [1], "published": [2]})
    assert hub.library(TOKEN)["saved"] == [1]
    assert not hub.update_identity(TOKEN, ME | {"account_id": "wrong"})
    assert hub.update_identity(TOKEN, ME | {"permissions": ["hub"]})
    assert hub.library(TOKEN) == {"published": [2]}
    assert not hub.update_library(TOKEN, {"saved": [3]})
    hub.hold_desktop(site, CANCEL)
    hub.keep_desktop(site, CANCEL, PREVIOUS, ME | {"account_id": "person-2"})
    assert hub.library(TOKEN) is None and hub.library(PREVIOUS) == {}
    assert not hub.update_library(TOKEN, {"saved": [3]})
    hub._forget(TOKEN)
    assert hub.identity()["account_id"] == "person-2" and hub._token() == PREVIOUS
    with monkeypatch.context() as m:
        m.setenv("RUSHES_AGENT_GUARD", "1")
        assert hub.snapshot() == ("", {}, {}) and not hub.update_library(PREVIOUS, {"saved": [4]})
    with monkeypatch.context() as m:
        m.setenv("RUSHES_HUB_URL", site + "/different")
        assert hub.snapshot() == ("", {}, {})
        with pytest.raises(hub.HubError, match="address changed"):
            hub._call("GET", "/hub/v1/me", token=PREVIOUS, site=site)
        assert not fake_hub.asked


def test_temporary_desktop_session_stays_in_memory(fake_hub, fake_store, monkeypatch):
    monkeypatch.setattr(store, "access", lock)
    site = fake_hub.url
    fake_hub.answers["/hub/v1/desktop/token"] = (200, {"ok": True}, None)
    hub.hold_desktop(site, CANCEL, True)
    hub.keep_desktop(site, CANCEL, TOKEN, ME, True)
    assert hub.update_library(TOKEN, {"saved": [1]})
    assert hub.snapshot()[2] == {"saved": [1]} and hub.identity()["session_only"]
    hub.end_session()
    assert not hub.identity() and not hub_credentials._MEMORY and not fake_store
    assert not hub._account_file().exists()
    assert fake_hub.asked[0][2]["Authorization"] == f"Bearer {TOKEN}"


def test_legacy_code_keeps_its_site(fake_hub, monkeypatch):
    s = hub.sign_in()
    monkeypatch.setenv("RUSHES_HUB_URL", fake_hub.url + "/other")
    with pytest.raises(hub.HubError, match="address changed"):
        s.ask()
    assert len(fake_hub.asked) == 1


def test_windows_uses_local_machine_and_preserves_length(monkeypatch):
    api = Mock()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *a, **kw: api, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 1168, raising=False)
    monkeypatch.setattr(store, "sys", SimpleNamespace(platform="win32"))
    store.access("write", "key", TOKEN)
    item = api.CredWriteW.call_args.args[0]._obj
    assert item.persist == 2 and item.kind == 1 and TOKEN not in item.target
    assert ctypes.string_at(item.data, item.size).decode() == TOKEN

    def read(target, kind, _, out):
        assert target == item.target and kind == 1
        ctypes.cast(out, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(item)
        return True

    api.CredReadW.side_effect = read
    assert store.access("read", "key") == TOKEN
    api.CredFree.assert_called_once()
    store.access("delete", "key")
    api.CredDeleteW.assert_called_once_with(item.target, 1, 0)
    api.CredReadW.side_effect = None
    api.CredReadW.return_value = False
    assert store.access("read", "key") == ""


def test_mac_checks_lock_and_releases_item(monkeypatch):
    api = Mock()
    monkeypatch.setattr(ctypes, "CDLL", lambda _: api)
    monkeypatch.setattr(store, "sys", SimpleNamespace(platform="darwin"))
    api.SecKeychainCopyDefault.side_effect = lambda p: setattr(p._obj, "value", 42)
    api.SecKeychainGetStatus.return_value = 0
    with pytest.raises(store.Unavailable):
        store.access("read", "key")
    api.SecKeychainUnlock.assert_not_called()
    api.SecKeychainUnlock.return_value = 0
    api.SecKeychainAddGenericPassword.return_value = 0
    store.access("write", "key", TOKEN, unlock=True)
    api.SecKeychainUnlock.assert_called_once()
    assert api.SecKeychainAddGenericPassword.call_args.args[-2] == TOKEN.encode()
    data = ctypes.create_string_buffer(TOKEN.encode())

    def found(*args):
        size, value, item = args[-3:]
        size._obj.value = len(TOKEN)
        value._obj.value = ctypes.addressof(data)
        item._obj.value = 100
        return 0

    api.SecKeychainGetStatus.side_effect = lambda chain, status: setattr(status._obj, "value", 1)
    api.SecKeychainFindGenericPassword.side_effect = found
    api.SecKeychainItemDelete.return_value = 0
    assert store.access("read", "key") == TOKEN
    store.access("delete", "key")
    assert api.SecKeychainItemFreeContent.call_count == 2
    api.SecKeychainItemDelete.assert_called_once()


def test_linux_requires_an_unlocked_secret_service(monkeypatch):
    api = Mock()
    monkeypatch.setattr(ctypes, "CDLL", lambda _: api)
    monkeypatch.setattr(store, "sys", SimpleNamespace(platform="linux"))
    api.secret_service_get_sync.return_value = 1
    api.secret_collection_for_alias_sync.return_value = 42
    api.secret_collection_get_locked.return_value = True
    with pytest.raises(store.Unavailable):
        store.access("read", "key")
    api.secret_password_lookup_sync.assert_not_called()
    api.secret_collection_get_locked.return_value = False
    api.secret_schema_new.return_value = 1
    api.secret_password_store_sync.return_value = True
    store.access("write", "key", TOKEN)
    assert api.secret_password_store_sync.call_args.args[3] == TOKEN.encode()
    data = ctypes.create_string_buffer(TOKEN.encode())
    api.secret_password_lookup_sync.return_value = ctypes.addressof(data)
    assert store.access("read", "key") == TOKEN
    api.secret_password_free.assert_called_once()
    store.access("delete", "key")
    assert api.secret_password_clear_sync.call_args.args[-2] == b"key"


def test_no_reflected_credential_in_errors_or_saved_data(fake_hub, caplog):
    site = fake_hub.url
    hub.hold_desktop(site, CANCEL)
    hub.keep_desktop(site, CANCEL, TOKEN, ME | {"handle": "example", "label": "@example"})
    fake_hub.answers["/hub/v1/me"] = (403, {"error": "forbidden", "message": TOKEN}, None)
    with pytest.raises(hub.HubError) as exc:
        hub.whose()
    assert TOKEN not in str(exc.value) + repr(exc.value.more) + caplog.text
    with pytest.raises(hub.HubError):
        hub.update_library(TOKEN, {"maker": TOKEN})
    assert TOKEN not in hub._account_file().read_text()
    fake_hub.answers["/hub/v1/me"] = (401, b"<html>", None)
    with pytest.raises(hub.HubError) as exc:
        hub.whose()
    assert exc.value.code == "signed_out" and not hub.identity()


def test_moving_a_reference_to_another_site_or_account_never_opens_it(fake_hub, monkeypatch):
    site = fake_hub.url
    hub.hold_desktop(site, CANCEL)
    hub.keep_desktop(site, CANCEL, TOKEN, ME)
    assert hub.update_library(TOKEN, {"saved": ["private"]})
    path = hub._account_file()
    account = json.loads(path.read_text())[site]
    lan._write_private(path, json.dumps({site: account | {"account_id": "other"}, OTHER: account}).encode())
    assert hub.snapshot() == ("", {}, {})
    monkeypatch.setenv("RUSHES_HUB_URL", OTHER)
    assert hub.snapshot() == ("", {}, {}) and not fake_hub.asked


def test_expiry_forgets_local_copies_without_contact(fake_hub, fake_store, monkeypatch):
    site = fake_hub.url
    hub.hold_desktop(site, CANCEL)
    hub.keep_desktop(site, CANCEL, TOKEN, ME)
    assert hub.update_library(TOKEN, {"saved": ["private"]})
    later = time.time() + 2 * 86400
    monkeypatch.setattr(hub, "time", SimpleNamespace(**{**vars(time), "time": lambda: later}))
    assert not hub.identity() and not fake_store
    assert "private" not in hub._account_file().read_text() and not fake_hub.asked


def test_driver_failure_never_puts_credentials_in_the_traceback(monkeypatch, caplog, capsys):
    import traceback

    def failed(*args):
        raise OSError(TOKEN)

    monkeypatch.setattr(store, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(store, "_linux", failed)
    with pytest.raises(store.Unavailable) as exc:
        store.access("write", "key", TOKEN)
    rendered = "".join(traceback.format_exception(exc.value))
    assert TOKEN not in rendered + caplog.text + "".join(capsys.readouterr())
    assert TOKEN not in repr(hub.Answer(200, TOKEN.encode(), ""))
