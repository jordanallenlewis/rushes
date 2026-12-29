"""A chosen model uses the same files through selection, a real HTTP worker and fallback."""

from __future__ import annotations

import hashlib
import threading

import pytest

from rushes import model_choices, models, speech_model
from rushes.engines import EngineError, model_pin, remote
from rushes.engines.asr import ASR, AsrReq, AsrRes
from rushes.speech_files import PACKAGES

from .test_remote import TOKEN, worker_factory  # noqa: F401 - fixture


@pytest.fixture
def speech(monkeypatch, tmp_path):
    """Small local files. The loader is simulated and the real offline store verifies the bytes."""
    engine = ASR.engines()[model_pin.ASR]
    choice = next(m for m in model_choices.catalogue() if m.model == "base")
    helpers = {"model.bin": b"weights", "tokenizer.json": b"dictionary"}
    files = tuple((name, len(data), hashlib.sha256(data).hexdigest()) for name, data in helpers.items())
    monkeypatch.setitem(PACKAGES, choice.model, (choice.revision, files))
    root = models.models_dir() / speech_model.entry(choice.model)["id"]
    root.mkdir(parents=True)
    for name, data in helpers.items():
        (root / name).write_bytes(data)
        models._stamp(root / name).write_text(hashlib.sha256(data).hexdigest())

    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setattr(engine, "_probe", lambda b: b == "cpu" or threading.current_thread() is not threading.main_thread())
    seen = []

    def recognize(req: AsrReq, ctx):
        seen.append((ctx.backend, req.model))
        return AsrRes([{"w": "hello", "t0": 0, "t1": 1}], "en")

    monkeypatch.setattr(engine, "fn", recognize)
    wav = tmp_path / "sample.wav"
    wav.write_bytes(b"recording")
    return choice, AsrReq(wav, choice.model, "auto"), seen, root


def test_helper_changes_the_digest(monkeypatch, speech):
    choice, *_ = speech
    before = model_pin.identity(choice.choice())
    revision, files = PACKAGES[choice.model]
    monkeypatch.setitem(PACKAGES, choice.model, (revision, (files[0], ("tokenizer.json", 10, "f" * 64))))
    after = model_pin.identity(choice.choice())
    assert after["model_digest"] != before["model_digest"]
    assert after["model_revision"] == before["model_revision"] == choice.revision


def test_missing_worker_speech_points_to_the_speech_installer(monkeypatch):
    monkeypatch.setattr(remote, "computer_name", lambda _: "Desktop")
    fix = remote.model_missing(None, ["tiny"])["fix"]
    assert "Local models" in fix and "tiny" in fix and "models fetch" not in fix


def _select(ctx_factory, choice, computer, **settings):
    ctx = ctx_factory(**settings)
    ctx.profile.model_decisions["speech"] = choice.choice(computer)
    ctx.stage = "transcribe"
    return ctx, ctx.engines.select("asr")


def test_worker_rechecks_files_and_request(ctx_factory, worker_factory, monkeypatch, speech):  # noqa: F811
    choice, req, seen, root = speech
    running = worker_factory(engines=[choice.engine])
    monkeypatch.setenv("RUSHES_REMOTE_URL", running.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx, bound = _select(ctx_factory, choice, "env", **{"hardware.missing": "stop"})
    assert bound.backend == "remote:cuda"
    assert bound.run(req, ctx).language == "en"
    assert seen == [("cuda", "base")]
    entry = ctx.state["stages"]["transcribe"]["engines"][0]
    assert entry["model_id"] == choice.model and entry["model_revision"] == choice.revision
    assert entry["model_digest"] == model_pin.digest(choice.engine, choice.model)
    # A different request cannot reuse a valid pin, even if the worker has both.
    with pytest.raises(EngineError, match="does not match"):
        bound.run(AsrReq(req.audio, "tiny"), ctx)
    # The worker's health is cached. Change a helper under it, leaving its size and stamp alone.
    (root / "tokenizer.json").write_bytes(b"corruption")
    with pytest.raises(EngineError, match="files have changed"):
        bound.run(req, ctx)
    assert seen == [("cuda", "base")]


def test_worker_must_confirm_the_result(ctx_factory, worker_factory, monkeypatch, speech):  # noqa: F811
    choice, req, seen, _ = speech
    running = worker_factory(engines=[choice.engine])
    monkeypatch.setenv("RUSHES_REMOTE_URL", running.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx, bound = _select(ctx_factory, choice, "env")
    run = running.worker.run

    def wrong_result(*args, **kwargs):
        return {**run(*args, **kwargs), "model_pin": {}}

    monkeypatch.setattr(running.worker, "run", wrong_result)
    with pytest.raises(EngineError, match="did not confirm"):
        bound.run(req, ctx)
    assert seen == [("cuda", "base")]
    assert "engines" not in ctx.state["stages"]["transcribe"]


def test_only_workers_with_the_same_files_join(ctx_factory, worker_factory, monkeypatch, speech):  # noqa: F811
    choice, req, seen, _ = speech
    first, second = [worker_factory(engines=[choice.engine]) for _ in range(2)]
    cfgs = [remote.RemoteConfig(r.url, TOKEN, worker_id=k) for r, k in [(first, "first"), (second, "second")]]
    monkeypatch.setattr(remote, "configs_from_env", lambda env: cfgs)
    first_health = remote.shared_client(cfgs[0]).health()
    info = first_health["engines"][choice.engine]
    _, both = _select(ctx_factory, choice, "")
    assert len(both.engine.members) == 2
    _, just_first = _select(ctx_factory, choice, "first")
    assert just_first.engine.members == [remote.shared_client(cfgs[0])]
    info["model_digests"][choice.model][1] = "f" * 64
    ctx, bound = _select(ctx_factory, choice, "")
    assert bound.engine.members == [remote.shared_client(cfgs[1])]
    bound.run(req, ctx)
    assert first.worker.stats["runs"] == 0 and second.worker.stats["runs"] == 1
    assert seen == [("cuda", choice.model)]
    # Missing confirmation on a named computer never sends the job to an unchosen peer.
    del info["model_digests"]
    _, local = _select(ctx_factory, choice, "first")
    assert local.backend == "cpu" and local.notices[0]["reason_kind"] == "model_missing"
    with pytest.raises(EngineError, match="could not confirm"):
        _select(ctx_factory, choice, "first", **{"hardware.missing": "stop"})
    assert _select(ctx_factory, choice, "local")[1].backend == "cpu"


def test_automatic_selection_uses_the_tested_device(ctx_factory, monkeypatch, speech):
    from rushes.engines.select import plan_family

    choice, req, seen, _ = speech
    monkeypatch.setattr(ASR.engines()[choice.engine], "_probe", lambda b: True)
    ctx = ctx_factory()
    ctx.profile.model_decisions["speech"] = dict(choice.choice("local"), backend="cpu")
    ctx.stage = "transcribe"
    assert plan_family(ASR, ctx.profile)[1] == ("cpu",)
    ctx.engines.select("asr").run(req, ctx)
    assert seen == [("cpu", choice.model)]


@pytest.mark.parametrize("policy", ["fail", "fallback", "wait"])
def test_busy_keeps_the_selected_model(ctx_factory, worker_factory, monkeypatch, speech, policy):  # noqa: F811
    choice, req, seen, _ = speech
    running = worker_factory(engines=[choice.engine])
    monkeypatch.setenv("RUSHES_REMOTE_URL", running.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx, bound = _select(ctx_factory, choice, "env", **{"hardware.remote_busy": policy, "hardware.remote_wait_max": 0})
    assert bound.backend == "remote:cuda"
    running.worker.busy_check = lambda: "busy"
    if policy == "fail":
        with pytest.raises(EngineError, match="busy"):
            bound.run(req, ctx)
        assert not seen
    else:
        bound.run(req, ctx)
        assert seen == [("cpu", choice.model)]
        record = ctx.state["stages"]["transcribe"]
        assert record["notices"][0]["kind"] == "remote_busy"
        assert record["engines"][0]["model_revision"] == choice.revision


def test_worker_checks_free_memory_again(ctx_factory, worker_factory, monkeypatch, speech):  # noqa: F811
    choice, req, seen, _ = speech
    card = {"free_mib": 4096, "total_mib": 4096, "used_mib": 0}
    running = worker_factory(engines=[choice.engine], vram_probe=lambda b: card.copy())
    monkeypatch.setenv("RUSHES_REMOTE_URL", running.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx, bound = _select(ctx_factory, choice, "env")
    assert bound.backend == "remote:cuda"
    card.update(free_mib=1024, used_mib=3072)
    bound.run(req, ctx)
    assert seen == [("cpu", choice.model)] and running.worker.stats["runs"] == 0
