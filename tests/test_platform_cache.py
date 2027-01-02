"""A platform can change its rules without changing its name."""

from dataclasses import replace

import pytest

from rushes import pipeline, profiles
from rushes.artifacts import read_artifact
from rushes.stages import qa


def test_a_tighter_duration_limit_rechecks_the_same_master(tmp_path, monkeypatch):
    platforms = tmp_path / "platforms"
    platforms.mkdir()
    stage = pipeline.load_stages()["qa"]
    checked = []

    def gates(run):
        run._arts["work/edl.json"] = {"fps": 30, "pieces": []}
        qa.edit_gates(run)
        checked.append(run.gates["platform_channel"])

    monkeypatch.setattr(qa, "GATE_FAMILIES", [gates])
    monkeypatch.setattr(qa, "probe", lambda path: {"format": {"duration": 52.819}})
    monkeypatch.setattr(qa, "_engines", lambda run: {})

    def check(limit):
        (platforms / "channel.toml").write_text(
            f'aspect = "16:9"\nmax_duration_s = {limit}\nloudness_reference_lufs = -14\ntrue_peak_dbtp = -1\n'
        )
        settings = ['platforms=["channel"]', "qa.listen=false", "qa.contact_sheet=false"]
        profile = profiles.load("base", extra=[str(tmp_path)], overrides=settings)
        ctx = pipeline.Ctx(tmp_path, tmp_path / "_rushes" / "base", profile)
        return pipeline.run_stage(ctx, stage)

    assert check(60) and check(60)
    assert checked == [True]
    assert not check(30)
    assert checked == [True, False]
    report = read_artifact(tmp_path / "_rushes/base/out/qa.json", "qa")
    assert report["failed"] == ["platform_channel"]
    assert report["failed_checks"][0]["limit"] == 30


def _keys(ctx):
    """Hold files, engines, tools and code constant across all stages."""
    ctx._shared["code_fingerprint"] = lambda module: "same"
    return {
        name: pipeline.cache_key(ctx, replace(stage, inputs=[], tool=None), engine_fp="same")
        for name, stage in pipeline.load_stages().items()
    }


def _changed(ctx, before):
    after = _keys(ctx)
    return {name for name in before if before[name] != after[name]}


@pytest.fixture
def vertical(ctx_factory):
    ctx = ctx_factory(
        **{
            "platforms": ["channel"],
            "render.width": 1080,
            "render.height": 1920,
            "captions.position": 0.9,
            "captions.size": 0.05,
        }
    )
    ctx.profile.platforms = {
        "channel": {"aspect": "9:16", "max_duration_s": 60, "safe_bottom_px": 320, "safe_top_px": 120, "safe_right_px": 90}
    }
    return ctx


@pytest.mark.parametrize(
    "field, value, readers",
    [
        ("max_duration_s", 30, {"qa"}),
        ("safe_right_px", 180, {"graphics", "qa", "shorts"}),
        ("safe_top_px", 200, {"graphics", "captions", "qa", "shorts"}),
        ("safe_bottom_px", 480, {"broll", "cards", "camoverlay", "graphics", "scenes", "captions", "qa", "shorts"}),
        ("verified", "2026-12-31", set()),
    ],
)
def test_only_readers_of_a_platform_rule_change_keys(vertical, field, value, readers):
    before = _keys(vertical)
    vertical.profile.platforms["channel"][field] = value
    assert _changed(vertical, before) == readers


def test_without_a_caption_band_the_bottom_margin_does_not_move_other_layers(vertical):
    vertical.profile.values["captions.burn"] = False
    before = _keys(vertical)
    vertical.profile.platforms["channel"]["safe_bottom_px"] = 480
    assert _changed(vertical, before) == {"graphics", "captions", "qa", "shorts"}


def test_only_the_duration_limits_for_the_master_apply(ctx_factory):
    ctx = ctx_factory(**{"platforms": ["wide", "tall"], "render.width": 1920, "render.height": 1080})
    ctx.profile.platforms = {
        "wide": {"aspect": "16:9", "max_duration_s": 60},
        "tall": {"aspect": "9:16", "max_duration_s": 45, "safe_right_px": 90},
    }
    before = _keys(ctx)
    ctx.profile.platforms["tall"]["max_duration_s"] = 30
    assert _keys(ctx) == before
    ctx.profile.platforms["wide"]["max_duration_s"] = 30
    after = _keys(ctx)
    assert {name for name in before if before[name] != after[name]} == {"qa"}
    ctx.profile.platforms["wide"]["aspect"] = "9:16"
    assert _keys(ctx)["qa"] != after["qa"]


def test_shorts_follow_the_fallback_only_without_a_vertical_platform(ctx_factory, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_PROFILE_PATH", str(tmp_path))
    fallback = tmp_path / "platforms" / "shorts.toml"
    fallback.parent.mkdir()
    for aspect, count, readers in [("16:9", 1, {"shorts"}), ("9:16", 1, set()), ("16:9", 0, set())]:
        ctx = ctx_factory(**{"platforms": ["channel"], "render.width": 1920, "render.height": 1080, "shorts.count": count})
        ctx.profile.platforms = {"channel": {"aspect": aspect, "safe_right_px": 80}}
        fallback.write_text('aspect = "9:16"\nsafe_right_px = 100\n')
        before = _keys(ctx)
        fallback.write_text('aspect = "9:16"\nsafe_right_px = 200\n')
        assert _changed(ctx, before) == readers
