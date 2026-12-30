"""A set makes one request per destination. Its tests run only after a verified download."""

import hashlib
import io
import time
from types import SimpleNamespace

import pytest

from rushes import model_advice, model_choices, model_devices, model_tests, models, paired_trial, profiles, readiness
from rushes.contract import RushesError
from rushes.serve import model_work

from .test_model_advice import device


@pytest.fixture
def parts(monkeypatch):
    monkeypatch.setattr(model_work, "POLL_S", 0.01)
    monkeypatch.setattr(readiness, "available", lambda *_: 10**10)
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.setattr(readiness, "inventory", lambda local: dict(parts=[]))
    return readiness.Preparation()


def request(work, devices, *picks, intent="install", profile=None):
    advice = model_advice.advise(profile or profiles.load("talking-head"), devices)
    selected = [dict(job=m.job, computer=wid, revision=m.revision, model=m.model) for m, wid in picks]
    return work.start(dict(intent=intent, picks=selected), advice, devices)


def finished(work):
    for _ in range(500):
        rows = work.view()
        if not any(r["active"] for r in rows):
            return {r["job"]: r for r in rows}
        time.sleep(0.01)
    pytest.fail(str(work.view()))


def model(mid, job=None):
    return next(m for m in model_choices.catalogue() if m.model == mid and (job is None or m.job == job))


@pytest.mark.parametrize("intent,success,changed", [("install", True, False), ("use", True, True), ("use", False, False)])
def test_prepare_locally_then_try_only_verified_bytes(parts, monkeypatch, intent, success, changed):
    items = models.load()
    package = next(m for m in items if m["id"] == "yunet")
    data = b"test data"
    package["files"][0].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(models, "load", lambda: items)
    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *a: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(data)))
    d = device()
    monkeypatch.setattr(model_devices, "local", lambda *a: d)
    old = model("mediapipe-face-detector")
    model_choices.save("face", old, "local")
    target = model("yunet")
    seen = []

    def trial(m, d, b, *, timed, cancel):
        assert models.model_path(m.model).read_bytes() == data
        assert not timed and not cancel.is_set()
        seen.append(m)
        if not success:
            raise RushesError("stage_failed", "The sample failed.")
        return {}

    monkeypatch.setattr(model_tests, "check", trial)
    work = model_work.Work(parts)
    request(work, [d], (target, "local"), intent=intent)
    result = finished(work)["face"]
    assert result["state"] == ("passed" if success else "failed"), result
    assert parts.job["choices"] and parts.job["state"] == "done" and seen == [target]
    assert model_choices.read()["choices"]["face"] == (target if changed else old).choice("local")


def test_two_destinations_and_reconnect_without_a_second_approval(parts, monkeypatch):
    speech, face = model("small"), model("yunet")
    chosen = []
    key = "a" * 16
    reports = iter([dict(message="Offline."), dict(job=dict(key=key, state="done"))])

    def check(wid, local, ids=None, *, choices=False):
        assert local is parts
        if ids is not None:
            assert choices
            chosen.append((wid, ids))
            if wid == "local":
                return dict(job=dict(key=key, state="done"))
            return dict(job=dict(key=key, state="waiting"))
        assert wid == "desk"
        return next(reports)

    monkeypatch.setattr(readiness, "check", check)
    tested = []
    monkeypatch.setattr(model_tests, "check", lambda m, *a, **kw: tested.append(("local", m)))
    monkeypatch.setattr(paired_trial, "run", lambda m, *a, **kw: tested.append(("desk", m)))
    work = model_work.Work(parts)
    request(work, [device(), device("desk")], (speech, "desk"), (face, "local"))
    assert all(r["state"] == "passed" for r in finished(work).values())
    assert sorted(chosen) == [("desk", [readiness.choice_id(speech)]), ("local", ["yunet"])]
    assert sorted(tested) == [("desk", speech), ("local", face)]
    assert not model_choices.path().exists()


def test_refusal_does_not_cancel_an_installed_local_test(parts, monkeypatch):
    speech, face = model("small"), model("yunet")
    monkeypatch.setattr(
        readiness, "check", lambda *a, **kw: dict(job=dict(key="a" * 16, state="declined", message=readiness.SAY["no"]))
    )
    monkeypatch.setattr(model_tests, "check", lambda *a, **kw: {})
    monkeypatch.setattr(paired_trial, "run", lambda *a, **kw: pytest.fail("a refused model was tried"))
    work = model_work.Work(parts)
    request(work, [device(installed={"yunet": face.revision}), device("desk")], (speech, "desk"), (face, "local"))
    rows = finished(work)
    assert rows["speech"]["state"] == "failed" and rows["speech"]["message"] == readiness.SAY["no"]
    assert rows["face"]["state"] == "passed"


def test_shared_uses_one_download_but_separate_samples(parts, monkeypatch):
    profile = profiles.load("talking-head", overrides=["matte.enabled=true", "thumbnails.style=face", "thumbnails.count=2"])
    both = [model("birefnet-general-lite", job) for job in ("matte", "thumbnail")]
    calls = []

    def check(wid, local, ids, *, choices):
        calls.append(ids)
        return dict(job=dict(key="a" * 16, state="done"))

    monkeypatch.setattr(readiness, "check", check)
    tested = []
    monkeypatch.setattr(model_tests, "check", lambda m, *a, **kw: tested.append(m))
    work = model_work.Work(parts)
    request(work, [device(disk=both[0].size)], *((m, "local") for m in both), profile=profile)
    assert all(r["state"] == "passed" for r in finished(work).values())
    assert calls == [[both[0].model]] and tested == both


def test_recheck_the_total_before_sending_any_request(parts):
    speech, face = model("small"), model("yunet")
    with pytest.raises(RushesError, match="232.6 kB more disk space"):
        request(model_work.Work(parts), [device(disk=speech.size)], (speech, "local"), (face, "local"))
    assert not parts.job


def test_control_cannot_cross_a_pair_or_previous_download(parts):
    parts.expires = time.monotonic() + 60
    parts.job = dict(choices=True, pair="desk", state="waiting", ids=["yunet"], key="b" * 16)
    cmd = dict(control="cancel", key=parts.job["key"])
    for body, pair in [(cmd, "other"), (dict(cmd, key="a" * 16), "desk"), (dict(cmd, url="unexpected"), "desk")]:
        with pytest.raises(ValueError):
            model_work.control_download(parts, body, pair)
    assert parts.job["state"] == "waiting"
    model_work.control_download(parts, cmd, "desk")
    assert parts.job["state"] == "declined"


def test_a_later_failed_download_still_tests_the_first_package(parts, monkeypatch):
    face, speech = model("yunet"), model("small")
    files = {readiness.choice_id(face): face.size, readiness.choice_id(speech): 50}
    monkeypatch.setattr(
        readiness,
        "check",
        lambda *a, **kw: dict(job=dict(key="a" * 16, state="failed", files=files, message=readiness.SAY["failed"])),
    )
    checked = []
    monkeypatch.setattr(model_tests, "check", lambda m, *a, **kw: checked.append(m))
    work = model_work.Work(parts)
    request(work, [device()], (face, "local"), (speech, "local"))
    rows = finished(work)
    assert checked == [face]
    assert rows["face"]["state"] == "passed" and rows["speech"]["state"] == "failed"
    assert not model_choices.path().exists()
