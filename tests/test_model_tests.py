"""Local speed results and the short check have separate effects and the same sample requirements."""

import copy
import os
import threading
import time

import pytest

from rushes import model_advice, model_choices, model_tests, profiles
from rushes.contract import RushesError
from rushes.serve.model_work import Work

from .test_model_advice import device

SPEED = dict(load=2.0, seconds=4.75, ram=123, graphics=None, workload="Ten seconds of speech.")


@pytest.fixture
def choice():
    m = next(m for m in model_choices.catalogue() if m.model == "base.en")
    d = device(installed={m.model: m.revision}, versions={m.engine: "1"})
    old = next(m for m in model_choices.catalogue() if m.model == "tiny.en")
    model_choices.save("speech", old, "local", languages=["en"])
    return m, d


def start(work, m, d, intent="use", **changes):
    advice = model_advice.advise(profiles.load("base"), [d])
    pick = dict(job=m.job, computer=d["id"], model=m.model, revision=m.revision) | changes
    work.start(dict(intent=intent, picks=[pick]), advice, [d])


def done(work):
    for _ in range(500):
        result = work.view()[0]
        if not result["active"]:
            return result
        time.sleep(0.01)
    pytest.fail("Test did not stop")


def saved():
    return model_choices.read()["choices"]["speech"]["model"]


def test_only_an_explicit_successful_use_changes_the_choice(choice, monkeypatch):
    m, d = choice
    work = Work()
    monkeypatch.setattr(model_tests, "check", lambda *a, **kw: SPEED)
    start(work, m, d, "measure")
    assert done(work)["state"] == "passed" and saved() == "tiny.en"
    model_tests.include([d])
    option = model_advice.advise(profiles.load("base"), [d])["rows"][0]["suggested"]
    assert option["model"] == m.model and option["speed"] == 6.75
    assert option["measurement"] == SPEED and option["unit"] == "minute"
    start(work, m, d)
    assert done(work)["state"] == "passed" and saved() == m.model
    if os.name != "nt":  # Windows has no such bits, the user's own folder protects the file there
        assert not model_tests._path().stat().st_mode & 0o077


def test_timings_do_not_follow_settings_or_hardware_changes(choice, monkeypatch):
    m, d = choice
    model_tests.record(m, d, "cuda", SPEED)
    for changes in [dict(id="other"), dict(threads=1), dict(cpu="new"), dict(versions={m.engine: "2"}), dict(cores=64)]:
        assert model_tests.fingerprint(m, d, "cuda") != model_tests.fingerprint(m, d | changes, "cuda")
    for key in ("driver", "name", "total"):
        other = copy.deepcopy(d)
        other["cards"]["cuda"][key] = "new"
        assert model_tests.fingerprint(m, d, "cuda") != model_tests.fingerprint(m, other, "cuda")
    model_tests.record(m, d, "cpu", SPEED)
    monkeypatch.setattr(model_tests, "VERSION", 99)
    model_tests.include([d])
    assert not d.get("timings")


def test_stale_missing_and_injected_choices_cannot_run(choice):
    m, d = choice
    with pytest.raises(RushesError):
        start(Work(), m, d, revision="old")
    with pytest.raises(ValueError):
        start(Work(), m, d, url="unreviewed")
    with pytest.raises(RushesError):
        start(Work(), m, d | dict(installed={}), "measure")
    assert saved() == "tiny.en"


def test_timeout_leaves_old_choice_and_measurement(choice, monkeypatch):
    m, d = choice
    model_tests.record(m, d, "cpu", SPEED)

    def timeout(*a, **kw):
        raise RushesError("locked", "This took more than a minute.", fix="Choose a smaller one.")

    monkeypatch.setattr(model_tests, "check", timeout)
    work = Work()
    for intent in ("use", "measure"):
        start(work, m, d, intent)
        result = done(work)
        assert result["state"] == "failed" and "minute" in result["message"]
    model_tests.include([d])
    assert saved() == "tiny.en" and list(d["timings"].values()) == [SPEED]


def test_cancellation_before_activation_keeps_old_choice(choice, monkeypatch):
    m, d = choice
    gate = threading.Event()

    def wait(*a, cancel, **kw):
        gate.set()
        assert cancel.wait(3)
        return SPEED

    monkeypatch.setattr(model_tests, "check", wait)
    work = Work()
    start(work, m, d)
    assert gate.wait(3)
    work.control(dict(control="cancel", id=work.view()[0]["id"]))
    assert done(work)["state"] == "cancelled" and saved() == "tiny.en"
