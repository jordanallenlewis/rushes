"""Setup shares existing transfers, validates a displayed budget and respects deferrals without network access."""

import threading
from types import SimpleNamespace

import pytest

from rushes import first_setup, model_choices, model_devices, model_tests, readiness, speech_model
from rushes.contract import RushesError
from rushes.serve.local_models import LocalModels

from .test_model_advice import device
from .test_model_install import finished


@pytest.fixture
def studio(monkeypatch):
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.delenv("RUSHES_WHISPER_MODEL", raising=False)
    monkeypatch.setattr(model_devices, "readings", lambda _: [device()])
    return LocalModels(readiness.Preparation(), speech_model.Fetch())


def test_unsaved_taste_recalculates_speech_without_saving(studio):
    draft = dict(answers={"name": "Quiet", "base_profile": "talking-head"}, set={"transcribe.language": "en"})
    en = studio.answer("talking-head", [], {"preview": draft})
    draft["set"]["transcribe.language"] = "es"
    es = studio.answer("talking-head", [], {"preview": draft})
    assert en["rows"][0]["current"]["model"] == "small.en"
    assert es["rows"][0]["current"]["model"] == "small"
    assert not es["rows"][1]["enabled"]
    assert not model_choices.path().exists()


def test_incomplete_python_install_gives_just_one_command(studio, monkeypatch):
    bare = device()
    bare["engines"] = {}
    monkeypatch.setattr(model_devices, "readings", lambda _: [bare])
    monkeypatch.delenv("RUSHES_DESKTOP", raising=False)
    monkeypatch.setattr(readiness, "installed", lambda module: False)
    packages = studio.answer("talking-head", [], None)["packages"]
    assert {"speech", "face"} <= set(packages["jobs"])
    assert all(s in packages["command"] for s in ("serve", "asr", "face"))
    assert packages["command"].count("face") == 1
    monkeypatch.setattr(readiness, "installed", lambda module: True)
    assert "packages" not in studio.answer("talking-head", [], None)
    monkeypatch.setenv("RUSHES_DESKTOP", "managed")
    monkeypatch.setattr(readiness, "installed", lambda module: False)
    assert "packages" not in studio.answer("talking-head", [], None)


def test_stale_estimate_never_grants_more_bytes(studio):
    option = studio.answer("talking-head", [], None)["rows"][0]["current"]
    pick = {k: option[k] for k in ("model", "revision", "computer")}
    pick.update(job="speech", use=False, extra=option["extra"] - 1)
    with pytest.raises(RushesError, match="size changed"):
        studio.answer("talking-head", [], {"intent": "setup", "picks": [pick]})
    assert not studio.parts.job and not studio.work.tasks


def test_setup_can_test_installed_files_offline_and_save_only_an_explicit_change(studio, monkeypatch):
    models = {m.model: m.revision for m in model_choices.catalogue()}
    monkeypatch.setattr(model_devices, "readings", lambda _: [device(installed=models)])
    monkeypatch.setattr(readiness, "check", lambda *a, **kw: pytest.fail("downloaded an installed model"))
    monkeypatch.setattr(model_tests, "check", lambda *a, **kw: {})
    picks = [
        dict(job=job, model=name, revision=models[name], computer="local", extra=0, use=job == "face")
        for job, name in (("speech", "small"), ("face", "yunet"))
    ]
    studio.answer("talking-head", [], {"intent": "setup", "picks": picks})
    assert all(r["state"] == "passed" and r["extra"] == 0 for r in finished(studio.work).values())
    assert model_choices.read()["choices"].keys() == {"face"}


def test_poll_joins_jobs_without_duplicate_preparation_or_credentials(studio):
    studio.parts.job = dict(choices=True, state="downloading", done=13, total=40, key="one")
    studio.speech._job = speech_model._Job("small", done=50, total=150)
    hub = SimpleNamespace(lock=threading.Lock(), task=None)
    observed = studio.progress(hub)
    assert not observed["preparation"]
    key = observed["speech"]["id"]
    studio.speech.control(key, "pause")
    assert studio.progress(hub)["speech"]["state"] == "paused"
    with pytest.raises(ValueError):
        studio.speech.control("earlier", "cancel")
    studio.speech.control(key, "cancel")
    assert studio.progress(hub)["speech"] is None
    studio.parts.job.update(choices=False, pair="private")
    assert studio.progress(hub)["preparation"] == {"state": "downloading", "done": 13, "total": 40, "key": "one"}


@pytest.mark.parametrize("choice", ["deferred", "declined", "saved"])
def test_missing_speech_after_setup_needs_a_new_explicit_request(choice, monkeypatch):
    monkeypatch.setattr(first_setup, "read_state", lambda: {"choices": {"speech": {"state": choice}}})
    assert not speech_model.auto_fetch("small") and not speech_model.auto_fetch("small.en")


def test_speech_update_is_the_same_revision_for_an_edit_and_a_helper(tmp_path, monkeypatch):
    from rushes import versions
    from rushes.engines import model_pin

    release = {"files": [{"name": "model.bin", "size": 7, "sha256": "0" * 64}], "version": "new"}
    monkeypatch.setattr(versions, "selected", lambda eid, **kwargs: (tmp_path, release) if eid == "speech/small" else None)
    small = next(m for m in model_choices.catalogue() if m.model == "small")
    assert small.revision == "new" and small.size == 7
    assert speech_model.verified_path("small") == tmp_path
    assert model_pin.installed(model_pin.ASR, ("small",))["small"] == ["new", model_choices.revision(release)]
    assert model_pin.identity(small.choice())["model_digest"] == model_choices.revision(release)
