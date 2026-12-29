"""From a saved model to the files actually read by a transcription stage, with no model downloads."""

from __future__ import annotations

import hashlib
import importlib.machinery
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from rushes import footage_log, model_choices, models, pipeline, profiles, speech_files, speech_model, toolreport
from rushes.artifacts import read_artifact
from rushes.stages import transcribe

from .conftest import has_ffmpeg, heard_voice


def _save(name: str) -> None:
    choice = next(m for m in model_choices.catalogue() if m.job == "speech" and m.model == name)
    model_choices.save("speech", choice, "local")


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    monkeypatch.delenv("RUSHES_WHISPER_MODEL", raising=False)
    monkeypatch.setattr(models, "fetch", lambda *a, **k: pytest.fail("no downloads"))
    runs = []

    class Recogniser:
        def __init__(self, path, *, revision, local_files_only, **options):
            assert local_files_only and options["device"] == "cpu"
            self.name = (Path(path) / "model.bin").read_text()
            runs.append(("loaded", self.name, revision))

        def detect_language(self, *, audio):
            runs.append(("detected", self.name, len(audio)))
            return "en", 0.98, []

        def transcribe(self, audio, *, language, **options):
            runs.append(("heard", self.name, language))
            w = SimpleNamespace(word=" Hello.", start=0.1, end=0.5)
            return [SimpleNamespace(words=[w])], SimpleNamespace(language="en")

    fake = ModuleType("faster_whisper")
    fake.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    fake.WhisperModel = Recogniser
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: [(0.1, 0.5)])
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [(0.1, 0.5)])
    for name in ("tiny", "tiny.en", "medium.en"):
        revision = speech_files.MODEL_REVISIONS[name]
        folder = models.models_dir() / speech_model.entry(name)["id"]
        folder.mkdir(parents=True)
        files = []
        for file in ("config.json", "tokenizer.json", "vocabulary.txt", "model.bin"):
            path = folder / file
            path.write_text(name)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            models._stamp(path).write_text(digest)
            files.append((file, path.stat().st_size, digest))
        monkeypatch.setitem(speech_files.PACKAGES, name, (revision, tuple(files)))
    return runs


def _ctx(tmp_path, *overrides):
    profile = profiles.load("base", overrides=["hardware.accel=cpu", "hardware.remote=off", "transcribe.align=none", *overrides])
    return pipeline.Ctx(tmp_path, tmp_path / "_rushes", profile).for_stage("transcribe")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize(
    ("saved", "overrides", "expected"),
    [
        ("tiny", [], "tiny"),
        ("tiny", ["transcribe.language=en"], "tiny"),
        ("tiny.en", ["transcribe.language=en"], "tiny.en"),
        ("tiny", ["transcribe.language=en", "transcribe.model=medium"], "medium.en"),
    ],
)
def test_saved_choice_reaches_the_recogniser(tmp_path, installed, saved, overrides, expected):
    _save(saved)
    assert speech_model.state(profiles.load("base", overrides=overrides))["state"] == "ready"
    ctx = _ctx(tmp_path, *overrides)
    heard_voice(ctx.w("voice.wav"))
    _save("base")  # changing Settings during a run must not change the next pass of this edit
    stage = pipeline.load_stages()["transcribe"]
    assert pipeline.run_stage(ctx, stage, force=True)
    assert pipeline.run_stage(ctx.for_stage("transcribe"), stage)  # reuse the finished stage
    identity = speech_model.identity(expected)
    assert installed == [
        ("loaded", expected, identity["revision"]),
        *([("detected", expected, 16000)] if not overrides else []),
        ("heard", expected, "en"),
    ]
    record = read_artifact(ctx.w("transcribe.json"), "transcribe")
    assert record["words"] == 1 and record["engine"] == "faster-whisper"
    ran = pipeline.load_state(ctx)["stages"]["transcribe"]["engines"][-1]["ran"]
    for key, value in identity.items():
        assert record[key] == ran[key] == value
    assert str(tmp_path) not in str(ran)


def test_reuse_checks_the_whole_package(tmp_path, installed, monkeypatch):
    _save("tiny")
    ctx = _ctx(tmp_path)
    stage = pipeline.load_stages()["transcribe"]

    def keys():
        return (
            transcribe.hear_key(ctx, "faster-whisper", "none"),
            pipeline.cache_key(ctx, stage),
            footage_log._settings(ctx.profile, tmp_path, None),
        )

    first = keys()
    assert keys() == first
    with monkeypatch.context() as change:
        change.setitem(speech_files.MODEL_REVISIONS, "tiny", "1" * 40)
        assert all(a != b for a, b in zip(first, keys(), strict=True))
    pin, files = speech_files.PACKAGES["tiny"]
    monkeypatch.setitem(speech_files.PACKAGES, "tiny", (pin, (("config.json", 4, "2" * 64), *files[1:])))
    assert all(a != b for a, b in zip(first, keys(), strict=True))
    assert not installed


def test_unavailable_choice_does_not_replace_supplied_words(tmp_path, installed):
    _save("tiny.en")
    ctx = _ctx(tmp_path)  # automatic language detection needs multilingual weights
    heard_voice(ctx.w("voice.wav"))
    with pytest.raises(pipeline.StageFailed, match="multilingual"):
        transcribe.transcribe(ctx)
    (tmp_path / "transcript.json").write_text(json.dumps([{"w": "Hola", "t0": 0.1, "t1": 0.5}]))
    transcribe.transcribe(ctx)
    record = read_artifact(ctx.w("transcribe.json"), "transcribe")
    assert record["engine"] == "sidecar" and "model" not in record and not installed


def test_removed_small_stays_missing(tmp_path, installed, monkeypatch):
    _save("small")
    monkeypatch.setattr(speech_model, "_folder", lambda model: None)
    ctx = _ctx(tmp_path)
    ready = toolreport.machine(ctx.p, ctx.profile.section, ctx.profile.model_decisions)
    assert ready["faster-whisper"] == (False, speech_model.CHOOSE)
    assert speech_model.Fetch().start(ctx.profile, automatic=True)["state"] == "failed"
    with pytest.raises(speech_model.NoSpeechModel, match="Local models"):
        transcribe.faster_whisper(ctx, ctx.w("voice16.wav"))
    assert not installed


def test_unavailable_tool_cannot_reuse_a_silent_edit(tmp_path, installed, monkeypatch):
    monkeypatch.setattr(transcribe, "faster_whisper_here", lambda: False)
    monkeypatch.setattr(transcribe, "_a_worker", lambda: False)
    stage = pipeline.load_stages()["transcribe"]
    silent = pipeline.cache_key(_ctx(tmp_path), stage)
    _save("tiny")
    chosen = _ctx(tmp_path)
    assert pipeline.cache_key(chosen, stage) != silent
    with pytest.raises(speech_model.NoSpeechModel, match="unavailable"):
        transcribe.transcribe(chosen)
    assert not installed


def test_changed_aligner_needs_a_new_choice_only_when_used(tmp_path, installed):
    model = next(m for m in model_choices.catalogue() if m.job == "align")
    model_choices.save("align", model, "local")
    settings = ["transcribe.language=en", "transcribe.align=auto", "cut.fillers=remove", "models.auto_fetch_core=true"]
    ctx = _ctx(tmp_path, *settings)
    with pytest.raises(pipeline.StageFailed, match="word timing model is missing"):
        transcribe.align_mode(ctx, "faster-whisper")
    path = model_choices.path()
    path.write_text(path.read_text().replace(model.revision, "old"))
    stale = _ctx(tmp_path, *settings)
    stage = pipeline.load_stages()["transcribe"]
    assert pipeline.cache_key(stale, stage) != pipeline.cache_key(ctx, stage)
    with pytest.raises(pipeline.StageFailed, match="changed"):
        transcribe.align_mode(stale, "faster-whisper")
    assert transcribe.align_mode(stale, "sidecar", exact=True) == ("none", "not needed")
    assert not installed
