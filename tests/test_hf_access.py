"""Gated downloads use test credentials and a loopback Hub. No system or personal login is read."""

import sys
import time
from types import SimpleNamespace

import pytest

from rushes import credential_store, hf_access, model_hub, profiles
from rushes.engines.remote import redact_url
from rushes.serve.hub_models import HubModels, Refused

from .test_model_hub import PAYLOAD, REPO, REV, finished, offer
from .test_model_hub import hub as hub

TEST_TOKEN = "hf_" + "T" * 24


def _private(*values):
    if any(TEST_TOKEN in str(value) for value in values):
        pytest.fail("A test credential escaped the download.")


@pytest.fixture
def gated(hub, fake_store):
    hub.info["gated"] = True
    studio = HubModels()
    profile = profiles.load("base")
    row = studio.answer(profile, offer())
    assert row["state"] == "signin" and not row["browser"]
    assert not hub.files and not any(bearer for _, bearer in hub.seen)

    def act(action, **kwargs):
        result = studio.answer(profile, dict(action=action, id=row["id"], **kwargs))
        _private(result, studio.task, studio.task.status())
        return result

    try:
        yield studio, act
    finally:
        studio.stop()


def _wait(studio, state):
    for _ in range(300):
        row = studio.task.view()
        if row["state"] == state:
            return row
        time.sleep(0.01)
    pytest.fail(f"Expected the download to reach {state}.")


@pytest.mark.parametrize(("system", "method"), [("win32", "_windows"), ("darwin", "_mac"), ("linux", "_linux")])
def test_only_an_opaque_reference_on_disk(system, method, monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setattr(credential_store, "sys", SimpleNamespace(platform=system))
    entries = {}

    def store(action, name, value, *_):
        if action == "write":
            entries[name] = value
        elif action == "delete":
            entries.pop(name, None)
        return entries.get(name, "")

    monkeypatch.setattr(credential_store, method, store)
    first = hf_access.Grant(TEST_TOKEN)
    hf_access.keep(first)
    assert hf_access.read() == first
    old = hf_access._key()
    assert old in entries
    _private(first, old)
    second = hf_access.Grant(TEST_TOKEN + "2")
    hf_access.keep(second)
    assert old not in entries and hf_access.read() == second
    _private(*(path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()))
    assert hf_access.forget() == second and not hf_access.saved() and not entries


def test_locked_store_offers_one_download(hub, fake_store, monkeypatch):
    def locked(*args, **kwargs):
        raise credential_store.Unavailable

    monkeypatch.setattr(credential_store, "access", locked)
    hub.info["gated"] = True
    studio = HubModels()
    profile = profiles.load("base")
    row = studio.answer(profile, offer())
    assert row["state"] == "signin" and not row["store_available"]
    with pytest.raises(Refused, match="credential store"):
        hf_access.keep(hf_access.Grant(TEST_TOKEN))
    studio.answer(profile, dict(action="token", id=row["id"], token=TEST_TOKEN, save=False))
    assert finished(studio)["state"] == "passed"
    assert not hf_access.saved() and not fake_store and studio.task.grant is None


def test_unverified_write_preserves_the_old_login(tmp_path, fake_store, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    saved = hf_access.Grant(TEST_TOKEN)
    hf_access.keep(saved)
    key = hf_access._key()
    access = credential_store.access

    def incomplete(action, name, *args, **kwargs):
        if action == "read" and name != key:
            return ""
        return access(action, name, *args, **kwargs)

    monkeypatch.setattr(credential_store, "access", incomplete)
    with pytest.raises(Refused, match="credential store"):
        hf_access.keep(hf_access.Grant(TEST_TOKEN + "2"))
    assert list(fake_store) == [key] and hf_access.read() == saved


def test_no_login_for_browsing_or_open_files(hub, fake_store, monkeypatch):
    hf_access.keep(hf_access.Grant(TEST_TOKEN))
    reads = []
    monkeypatch.setattr(hf_access, "read", lambda: reads.append("saved"))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(get_token=lambda: reads.append("other")))
    studio = HubModels()
    profile = profiles.load("base")
    assert studio.answer(profile, {"action": "status"})["signed_in"]
    with pytest.raises(Refused) as exc:
        studio.answer(profile, dict(action="search", job="face", query=TEST_TOKEN))
    _private(exc.value)
    assert not hub.seen
    studio.answer(profile, offer())
    assert finished(studio)["state"] == "passed"
    assert not any(bearer for _, bearer in hub.seen) and not reads


def test_use_another_tools_login_only_after_consent(hub, fake_store, monkeypatch):
    reads = []

    def existing():
        reads.append(True)
        return TEST_TOKEN

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(get_token=existing))
    hub.info["gated"] = True
    studio = HubModels()
    profile = profiles.load("base")
    row = studio.answer(profile, offer())
    assert row["state"] == "signin" and not reads
    studio.answer(profile, dict(action="local", id=row["id"], save=False))
    assert finished(studio)["state"] == "passed" and reads == [True]
    assert not fake_store and not hf_access.saved()


def test_paste_then_review_terms_and_check_again(gated, hub, fake_store, caplog, capsys, tmp_path):
    studio, act = gated
    hub.access = 403
    act("token", token=TEST_TOKEN, save=True)
    pending = _wait(studio, "terms")
    assert not hub.files and not fake_store
    _private(pending, studio.task, studio.task.status())
    hub.access = 200
    act("check")
    done = finished(studio)
    assert done["state"] == "passed" and done["signed_in"]
    assert hf_access.read() == hf_access.Grant(TEST_TOKEN) and hub.tested == [PAYLOAD]
    assert studio.task.grant is None
    paths = [path for path, auth in hub.seen if auth]
    assert paths == [
        f"/api/models/{REPO}/auth-check",
        f"/api/models/{REPO}/auth-check",
        f"/api/models/{REPO}/revision/{REV}?blobs=true",
        *hub.files,
    ]
    assert all(auth == "Bearer " + TEST_TOKEN for _, auth in hub.seen if auth)
    _private(done, paths, caplog.text, capsys.readouterr(), *(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()))


def test_approval_resumes_once_without_a_click(gated, hub, monkeypatch):
    studio, act = gated
    hub.access = 403
    waits = []

    def approve(timeout):
        waits.append(timeout)
        hub.access = 200

    monkeypatch.setattr(studio.task.check, "wait", approve)
    act("token", token=TEST_TOKEN, save=False)
    assert finished(studio)["state"] == "passed"
    assert len(waits) == 1 and waits[0] > 0
    assert len(hub.files) == 1 and hub.tested == [PAYLOAD]


def test_redirected_file_request_leaves_the_token_at_the_hub(gated, hub):
    studio, act = gated
    hub.redirect = True
    act("token", token=TEST_TOKEN, save=False)
    assert finished(studio)["state"] == "passed"
    assert hub.seen[-1] == ("/storage/fixture", None)
    assert hub.seen[-2][1] is not None


def test_cancel_during_terms_forgets_the_grant(gated, hub, fake_store):
    studio, act = gated
    hub.access = 403
    act("token", token=TEST_TOKEN, save=True)
    _wait(studio, "terms")
    assert act("cancel")["state"] == "cancelled"
    hub.access = 200
    with pytest.raises(Refused):
        act("check")
    assert not fake_store and not hub.files and studio.task.grant is None


def test_changed_terms_require_a_new_review(gated, hub):
    studio, act = gated
    hub.access = 403
    act("token", token=TEST_TOKEN, save=False)
    _wait(studio, "terms")
    hub.info["tags"] = ["license:other"]
    hub.access = 200
    act("check")
    row = finished(studio)
    assert row["state"] == "failed" and "licence" in row["message"]
    assert not hub.files and not hub.tested and studio.task.grant is None


def test_offline_sign_out_clears_only_the_rushes_copy(gated, hub, fake_store, monkeypatch):
    studio, act = gated
    fake_store["another-account"] = "unrelated"
    hf_access.keep(hf_access.Grant(TEST_TOKEN))
    hub.access = 403
    act("saved")
    _wait(studio, "terms")
    requests = len(hub.seen)
    monkeypatch.setattr(model_hub, "SITE", "")
    row = studio.answer(profiles.load("base"), {"action": "signout"})
    assert row["state"] == "cancelled" and not row["signed_in"] and not hf_access.saved()
    assert studio.task.grant is None and len(hub.seen) == requests
    assert list(fake_store) == ["another-account"]


def test_refusal_and_errors_do_not_repeat_credentials(gated, hub, caplog, capsys):
    studio, act = gated
    with pytest.raises(Refused) as exc:
        act("token", token=TEST_TOKEN + " invalid", save=False)
    _private(exc.value)
    hub.access = 401
    act("token", token=TEST_TOKEN, save=False)
    refused = _wait(studio, "signin")
    assert "Sign in again" in refused["message"] and not hub.files
    _private(refused, caplog.text, capsys.readouterr(), redact_url("Failed " + TEST_TOKEN))
    assert not refused["signed_in"] and studio.task.grant is None
