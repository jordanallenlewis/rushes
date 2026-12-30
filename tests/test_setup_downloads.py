"""Setup shares existing transfers, validates a displayed budget and respects deferrals without network access."""

import threading
import tomllib
from dataclasses import replace
from types import SimpleNamespace

import pytest

from rushes import first_setup, model_choices, model_devices, model_tests, readiness, speech_model, tools
from rushes.contract import RushesError
from rushes.engines import EngineCtx, lanes
from rushes.engines.matte import MatteReq
from rushes.serve.local_models import LocalModels

from .test_model_advice import GIB, device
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


def test_edge_choice_uses_birefnet_and_only_suggests_it_on_a_roomy_graphics_card(studio, monkeypatch):
    from rushes.profile_builder import ProfileBuilderError, build_profile

    draft = dict(answers={"name": "Interview"}, set={"matte.enabled": True, "matte.params.edge": "best"})
    assert tomllib.loads(build_profile(draft["answers"], draft["set"]))["matte"]["params"]["edge"] == "best"
    with pytest.raises(ProfileBuilderError):
        build_profile(draft["answers"], {"matte.params.edge": "anything"})

    def option(d):
        monkeypatch.setattr(model_devices, "readings", lambda _: [d])
        result = studio.answer("talking-head", [], {"preview": draft})
        row = next(r for r in result["rows"] if r["job"] == "matte")
        assert {o["engine"] for o in row["options"]} == {"matte/birefnet"}
        return row["current"]

    cpu = option(device())
    assert cpu["engine"] == "matte/birefnet" and not cpu["edge"]["suggest"]
    gpu = device(engines={"matte/birefnet": ["cuda"]})
    assert option(gpu)["edge"]["suggest"]
    assert not option(gpu | {"busy": True})["edge"]["suggest"]
    gpu["cards"]["cuda"]["total"] = 8 * GIB
    assert not option(gpu)["edge"]["suggest"]


def test_edge_speed_compares_only_completed_local_runs_with_matching_settings(studio, monkeypatch, tmp_path):
    from rushes.edge_timing import record

    monkeypatch.setattr(lanes, "store", lambda: tmp_path / "speed.json")
    gpu = device(engines={"matte/birefnet": ["cuda"]})
    monkeypatch.setattr(model_devices, "readings", lambda _: [gpu])
    draft = dict(answers={"name": "Interview"}, set={"matte.enabled": True})

    def edge():
        reply = studio.answer("talking-head", [], {"preview": draft})
        return next(r["current"] for r in reply["rows"] if r["job"] == "matte")["edge"]

    # Only the six required frames are available at the end of the recording. The last 15 are padding.
    req = MatteReq(tmp_path / "clip", 0, 21, 30, stride=2)
    params = {"model": "portrait", "precision": "fp16"}
    ctx = EngineCtx("cuda", tmp_path, params, lambda _: None, take=tmp_path)
    best = replace(ctx, params={**params, "edge": "best"})
    # Older comparisons could mix different smoothing settings.
    lanes.learn(lanes.HERE, "matte-edge/1:portrait:cuda:ratio", 10.5)
    for other in (replace(best, take=None), replace(best, backend="remote:cuda"), replace(best, cancelled=lambda: True)):
        record(other, req, 64, 36, 6, 10.5, 7.5)
    record(best, req, 64, 36, 5, 10.5, 7.5)
    record(best, replace(req, temporal_reset=6), 64, 36, 6, 10.5, 7.5)
    assert edge() == {"suggest": True, "ratio": None, "extra": None}
    record(ctx, replace(req, stride=1), 64, 36, 6, 1, None)
    record(replace(ctx, params={**params, "trt": True}), req, 64, 36, 6, 1, None)
    record(replace(ctx, params={**params, "temporal": 0}), req, 64, 36, 6, 1, None)
    record(replace(ctx, params={**params, "cuda_algo": "heuristic"}), req, 64, 36, 6, 1, None)
    record(ctx, req, 128, 72, 6, 1, None)
    record(best, req, 64, 36, 6, 10.5, 7.5)
    assert edge() == {"suggest": True, "ratio": None, "extra": 1.25}
    record(ctx, req, 64, 36, 6, 3, None)
    assert edge()["ratio"] == 3.5
    record(best, req, 64, 36, 6, 6, 3)
    assert edge()["ratio"] == 2


def test_missing_tools_offer_only_runtime_ids_and_a_separate_preview(studio, monkeypatch):
    bare = device(engines={})
    monkeypatch.setattr(model_devices, "readings", lambda _: [bare])
    monkeypatch.setattr(readiness, "installed", lambda module: False)
    monkeypatch.setattr(tools, "can_install_runtimes", lambda: True)
    result = studio.answer("talking-head", [], None)
    packages = result["packages"]
    assert {"speech", "face"} <= set(packages["jobs"])
    assert "command" not in packages and not bare["engines"]
    assert not result["rows"][0]["options"]
    runtimes = {r["id"]: r for r in packages["runtimes"]}
    assert {"faster-whisper", "onnxruntime"} <= runtimes.keys()
    assert {"face", "speech"} <= set(runtimes["onnxruntime"]["jobs"])
    assert all(r["size"] and r["licence"] for r in runtimes.values())
    option = packages["previews"]["speech"]
    assert option["model"] == "small" and option["computer"] == "local"
    pick = {k: option[k] for k in ("model", "revision", "computer", "extra")}
    with pytest.raises(RushesError, match="unavailable"):
        studio.answer("talking-head", [], {"intent": "setup", "picks": [dict(pick, job="speech", use=False)]})
    bare["disk"] = 0
    assert "packages" not in studio.answer("talking-head", [], None)
    bare["disk"] = 10**10
    monkeypatch.setattr(readiness, "installed", lambda module: True)
    assert "packages" not in studio.answer("talking-head", [], None)


def test_only_a_source_checkout_without_an_installer_offers_one_command(studio, monkeypatch):
    monkeypatch.setattr(model_devices, "readings", lambda _: [device(engines={})])
    monkeypatch.delenv("RUSHES_DESKTOP", raising=False)
    monkeypatch.setattr(readiness, "installed", lambda module: False)
    monkeypatch.setattr(tools, "can_install_runtimes", lambda: False)
    packages = studio.answer("talking-head", [], None)["packages"]
    assert packages["source"] and "runtimes" not in packages
    assert all(s in packages["command"] for s in ("serve", "asr", "matte"))
    monkeypatch.setenv("RUSHES_DESKTOP", "external")
    assert "packages" not in studio.answer("talking-head", [], None)


def test_setup_hand_off_installs_only_reviewed_runtime_packages(monkeypatch):
    from rushes.cli import main

    seen = []
    monkeypatch.setattr(tools, "can_install_runtimes", lambda: True)
    monkeypatch.setattr(tools, "_packages", lambda *requirements: seen.append(requirements))
    monkeypatch.setattr(tools, "best_plan", lambda: pytest.fail("requested all optional tools"))
    args = ["tools", "install", "best", "--yes", "--json", "--setup-runtime"]
    assert main([*args, "faster-whisper", "--setup-runtime", "mediapipe"]) == 0
    assert seen == [("--only-binary=:all:", "faster-whisper>=1.2", "requests>=2.32", "mediapipe>=0.10.14,<0.10.34")]
    assert main([*args, "unlisted"]) != 0
    monkeypatch.setattr(tools, "can_install_runtimes", lambda: False)
    assert main([*args, "faster-whisper"]) != 0
    assert len(seen) == 1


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
