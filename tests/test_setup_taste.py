"""Setup defaults, the saved taste and the actual choices used for an edit."""

import os

import pytest

from rushes import edit_log, first_setup, fonts, languages, profile_builder, profiles
from rushes.serve import start


def test_defaults_are_a_snapshot(tmp_path, monkeypatch):
    defaults = {}
    monkeypatch.setattr(first_setup, "read_state", lambda: {"defaults": defaults})
    old = tmp_path / start.create(tmp_path, "First.mp4")["take"]
    defaults.update(profile="vlog", subtitles="on", language="es", review="guided")
    take = tmp_path / start.create(tmp_path, "Second.mp4")["take"]
    run = take / "_rushes" / "vlog"
    defaults.update(profile="gameplay", language="en", subtitles="off")
    assert start.view(old)["style"] is None
    assert start.view(take)["style"] == "vlog"
    assert start.view(take)["subtitles"] == "on"
    assert "review" not in start.read(take)
    assert languages.saved(profiles.load("vlog"), take, run).get("transcribe.language") == "es"
    # A style override on the start page wins, including on the next visit.
    start.save(take, {"style": "talking-head", "subtitles": "off"})
    start.seed(take)
    assert start.view(take)["style"] == "talking-head"
    start.apply(take, profiles.load("talking-head"))
    assert edit_log.snapshot(take)["profile/captions.mode"] == "off"


def test_example_gets_the_same_taste_and_locks_win(tmp_path, monkeypatch):
    defaults = dict(profile="my-show", subtitles="off", language="de")
    monkeypatch.setattr(first_setup, "read_state", lambda: {"defaults": defaults})
    take = tmp_path / "example"
    take.mkdir()
    start.seed(take)
    assert start.view(take)["style"] == "my-show"
    profile = profiles.load("talking-head")
    profile.values["locks"] = ["captions", "transcribe"]
    start.apply(take, profile)
    assert "profile/captions.mode" not in edit_log.snapshot(take)
    assert languages.saved(profile, take, take / "_rushes" / "run").get("transcribe.language") == "auto"
    explicit = profiles.load("talking-head", overrides=["transcribe.language=it"])
    assert languages.saved(explicit, take, take / "_rushes" / "run").get("transcribe.language") == "it"


def test_saved_private_copy_matches_preview(tmp_path):
    answers = dict(name="My talking head", base_profile="talking-head", accent_colour="#f4c340", brand_font_family="Anton")
    keys = {
        "skin.enabled": False,
        "review.level": "guided",
        "captions.lines": 2,
        "captions.burn": True,
        "transcribe.language": "zh-Hant",
    }
    preview, _, changed = profile_builder.draft_profile(answers, keys)
    saved = profile_builder.save_profile(answers, keys=keys, directory=tmp_path)
    if os.name == "posix":
        assert saved.stat().st_mode & 0o077 == 0
    read = profiles.load(str(saved))
    assert all(preview.get(key) == read.get(key) for key in changed)
    assert read.get("skin.enabled") is False
    assert read.get("brand_values.font") == "Anton"
    assert read.get("transcribe.language") == "zh-Hant"
    assert profiles.load("talking-head").get("skin.enabled") is True
    with pytest.raises(profile_builder.ProfileExistsError):
        profile_builder.save_profile(answers, keys=keys, directory=tmp_path)
    with pytest.raises(profile_builder.ProfileBuilderError, match="spoken language"):
        profile_builder.build_profile(answers, {"transcribe.language": "../x"})


def test_no_private_copy_when_font_missing(tmp_path, monkeypatch):
    monkeypatch.setitem(fonts.BUNDLED, "anton", tmp_path / "missing.ttf")
    with pytest.raises(profile_builder.ProfileBuilderError, match="Anton font is missing"):
        profile_builder.save_profile(dict(name="My show", brand_font_family="Anton"), directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_delivery_checks_match_the_saved_video_settings(tmp_path):
    answers = dict(name="Work", base_profile="talking-head")
    set_keys = {"platforms": "linkedin,vimeo", "package.tags": " film, lumière, film", "qa.min_vmaf": 95}
    preview, _, changed = profile_builder.draft_profile(answers, set_keys)
    saved = profiles.load(str(profile_builder.save_profile(answers, keys=set_keys, directory=tmp_path)))
    assert saved.get("package.tags") == ["film", "lumière"]
    assert saved.get("qa.min_vmaf") == 95
    assert list(saved.platforms) == list(preview.platforms) == ["linkedin", "vimeo"]
    assert all(saved.get(k) == preview.get(k) for k in [*changed, *profiles.PLATFORM_KEYS])
    _, _, same = profile_builder.draft_profile(answers, {"platforms": "youtube", "package.tags": ""})
    assert "platforms" not in same and "package.tags" not in same


@pytest.mark.parametrize(
    "key, value",
    [
        ("platforms", "../x"),
        ("package.tags", "one\ntwo"),
        ("qa.max_true_peak", 0),
        ("qa.min_vmaf", 0),
        ("qa.min_vmaf", False),
    ],
)
def test_only_listed_platforms_and_quality_notices(key, value):
    with pytest.raises(profile_builder.ProfileBuilderError):
        profile_builder.draft_profile({"name": "Mine"}, {key: value})


def test_private_taste_checks_stop_or_cut_only(tmp_path, monkeypatch):
    answers = {"name": "Private"}
    monkeypatch.setattr(profile_builder, "screen_reader_installed", lambda: False)
    with pytest.raises(profile_builder.ProfileBuilderError, match="RapidOCR"):
        profile_builder.draft_profile(answers, {"scan.ocr": True})
    monkeypatch.setattr(profile_builder, "screen_reader_installed", lambda: True)
    profile, _, _ = profile_builder.draft_profile(answers, {"scan.on_hit": "fail"})
    assert profile.get("scan.enabled") and profile.get("scan.on_hit") == "fail"
    path = profile_builder.save_profile(answers, keys={"scan.on_hit": "cut", "scan.ocr": True}, directory=tmp_path)
    saved = profiles.load(str(path))
    assert all(saved.get(k) for k in ("scan.ocr", "scan.redact", "scan.enabled", "scan.pii", "scan.secrets"))
    assert saved.get("scan.on_hit") == "cut"
    for changes in ({"scan.on_hit": "warn"}, {"scan.words": ["example"]}, {"scan.ocr": False}, {"scan.enabled": False}):
        with pytest.raises(profile_builder.ProfileBuilderError):
            profile_builder.build_profile(answers, changes)
