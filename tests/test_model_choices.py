import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from rushes import model_choices as choices
from rushes import models, profiles, settings, share


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "separate" / "settings.toml"))


def test_catalogue_has_runnable_choices_and_pins_every_helper():
    items = choices.catalogue()
    assert {m.job for m in items} == set(choices.JOBS)
    assert len({m.revision for m in items if m.job == "speech"}) == 10
    registry = {m["id"]: m for m in models.load()}
    for m in items:
        if m.job != "speech":
            assert registry[m.model]["tier"] == "core"
    assert not {"video-depth-anything-small", "depth-anything-v2-small", "parakeet"} & {m.model for m in items}
    entry = registry["ced-base-onnx"]
    before = choices.revision(entry)
    entry["files"][1]["sha256"] = "a" * 64
    assert choices.revision(entry) != before
    assert next(m for m in items if m.model == "yunet").size == 232589


def test_preferences_do_not_finish_setup_or_travel_with_styles(tmp_path):
    assert choices.read()["choices"] == {}
    speech = choices.catalogue()[0]
    choices.save("speech", speech, "device-abc", languages=["en", "es"])
    assert not settings.exists()
    assert choices.path().parent == settings.path().parent
    if os.name != "nt":
        assert choices.path().stat().st_mode & 0o777 == 0o600
    assert choices.read()["choices"]["speech"] == speech.choice("device-abc")
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\n[captions]\nsize = 0.05\n')
    exported = share.export(profiles.load("mine", [str(tmp_path)]), names=())
    for private in ("device-abc", speech.revision):
        assert private not in exported.lock + exported.shared.text()
    choices.save("speech")
    assert choices.read() == {"version": 1, "choices": {}, "languages": ["en", "es"]}


def test_merge_and_bad_version():
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda m: choices.save(m.job, m), choices.catalogue()))
    assert set(choices.read()["choices"]) == set(choices.JOBS)
    choices.path().write_text("version = 2")
    with pytest.raises(ValueError):
        choices.save("speech")
    assert choices.path().read_text() == "version = 2"


def test_switches_always_win():
    p = profiles.load("base")
    assert not choices.enabled(p, "matte")
    assert not choices.enabled(p, "depth")
    assert choices.enabled(p, "speech")
    assert not choices.enabled(profiles.load("base", overrides=["transcribe.align=none"]), "align")
