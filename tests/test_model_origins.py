"""Model advice must distinguish inherited settings from explicit choices without disclosing private references."""

import pytest

from rushes import profiles, settings
from rushes.model_origins import languages, resolve

SAVED = {"engine": "asr/faster-whisper", "model": "large-v3-turbo", "computer": "local", "revision": "pinned"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("RUSHES_WHISPER_MODEL", raising=False)


def test_precedence(tmp_path):
    base = profiles.load("talking-head")
    assert resolve(base, "speech") == {"origin": "automatic"}
    assert resolve(base, "speech", SAVED) == {"origin": "manual", **SAVED}
    (tmp_path / "parent.toml").write_text('[transcribe]\nmodel = "small"\n')
    (tmp_path / "child.toml").write_text('extends = "parent"\n')

    def choice(**kwargs):
        profile = profiles.load("child", [str(tmp_path)], **kwargs)
        pin = resolve(profile, "speech", SAVED)
        assert "revision" not in pin and str(tmp_path) not in str(pin)
        return pin["origin"], pin["model"]

    assert choice() == ("profile", "small.en")
    assert choice(hardware="apple") == ("hardware", "medium.en")
    assert choice(hardware="apple", overrides=["transcribe.model=base"]) == ("--set", "base.en")
    assert choice(overrides=["transcribe.model=tiny", "transcribe.english_only=false"]) == ("--set", "tiny")
    explicit_engine = profiles.load("base", overrides=["transcribe.engine=faster-whisper"])
    assert resolve(explicit_engine, "speech", SAVED) == {"origin": "manual", **SAVED}


def test_languages():
    p = profiles.load("base", overrides=["transcribe.model=medium"])
    assert languages(p) == ("en",)
    assert languages(p, ["en-US", "en", "fr"]) == ("en", "fr")
    assert resolve(p, "speech", usual=["en", "fr"])["model"] == "medium"
    auto = profiles.load("base", overrides=["transcribe.language=auto", "transcribe.model=medium"])
    assert languages(auto, ["en"]) == ("auto",)
    assert resolve(auto, "speech", usual=["en"])["model"] == "medium"
    english = profiles.load("base", overrides=["transcribe.language=en", "transcribe.model=medium"])
    assert resolve(english, "speech", usual=["fr"])["model"] == "medium.en"


def test_private_speech(monkeypatch):
    p = profiles.load("base", overrides=["transcribe.whisper_cpp_model=private.bin"])
    pin = resolve(p, "speech", SAVED)
    assert pin["origin"] == "--set" and pin["engine"] == "whisper.cpp" and "private.bin" not in str(pin)
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", "another.bin")
    pin = resolve(p, "speech", SAVED)
    assert pin["origin"] == "RUSHES_WHISPER_MODEL" and "another.bin" not in str(pin)
    custom = profiles.load("base", overrides=["transcribe.engine=faster-whisper", "transcribe.model=private/model"])
    pin = resolve(custom, "speech", SAVED)
    assert pin["origin"] == "--set" and pin["reason"] and "private" not in str(pin)
    disabled = profiles.load("base", overrides=["transcribe.engine=sidecar"])
    assert "transcript" in resolve(disabled, "speech", SAVED)["reason"]


def test_engine_constraint_and_explicit_person_model():
    manual = {"engine": "matte/mediapipe", "model": "mediapipe-selfie-segmenter", "variant": "selfie"}
    restricted = profiles.load("base", overrides=["matte.engine=birefnet"])
    assert resolve(restricted, "matte", manual) == {"origin": "--set", "engine": "matte/birefnet"}
    portrait = profiles.load("base", overrides=["matte.params.model=portrait"])
    for job in ("matte", "thumbnail"):
        assert resolve(portrait, job, manual)["model"] == "birefnet-portrait"
    face = profiles.load("base", overrides=["face.engine=mediapipe"])
    assert resolve(face, "face") == {"origin": "--set", "engine": "face/mediapipe"}


def test_service_settings_stay_private(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    settings.write({"llm.provider": "auto", "llm.local_model": "my-private-model"})
    pin = resolve(profiles.load("base"), "writing")
    assert pin["origin"] == "settings" and "my-private-model" not in str(pin)
    off = profiles.load("base", overrides=["llm.provider=none"])
    assert resolve(off, "writing")["reason"] == "AI services are off."
    assert resolve(off, "video")["reason"] == "AI services are off."
    assert resolve(profiles.load("base"), "pictures")["reason"] == "Sharing pictures is off."
