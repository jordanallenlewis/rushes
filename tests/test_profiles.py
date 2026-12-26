import json
import tomllib
from pathlib import Path

import pytest

from rushes import profiles as P
from rushes import toolreport
from rushes.schema import SPEC, json_schema, reference_markdown

from .conftest import ROOT

BUILTINS = [
    "talking-head",
    "screen-tutorial",
    "podcast-2cam",
    "vlog",
    "gameplay",
    "short-vertical",
    "news-explainer",
    "voiceover-essay",
]


@pytest.mark.parametrize("name", BUILTINS)
def test_builtin_profiles_valid(name):
    prof = P.load(name)
    assert not P.validate(prof)
    assert prof.get("publish.privacy") == "private"


def test_set_changes_one_value_of_a_table():
    """`--set graphics.type.where=key` reaches the stage, which reads the table whole, and keeps its other values."""
    prof = P.load("talking-head", overrides=["graphics.type.where=key", "graphics.type.dark=0.8"])
    assert prof.get("graphics.type") == {"entrance": "words", "accent": "none", "where": "key", "dark": 0.8}
    assert not P.validate(prof)


def test_table_valued_graphics_keys_reach_the_stage_whole(tmp_path):
    """The stage reads each table whole, including names with dots in them."""
    p = tmp_path / "show.toml"
    p.write_text(
        'extends = "talking-head"\n[graphics]\ntype = { entrance = "line", accent = "none" }\n'
        '[graphics.quotes]\n"keep looking" = { title = "We keep looking.", subtitle = "Mission team" }\n'
        '[graphics.logos]\n"Dr. Paint" = { file = "paint.png", aliases = ["the paint app"] }\n',
        encoding="utf-8",
    )
    prof = P.load(str(p))
    assert prof.get("graphics.type") == {"entrance": "line", "accent": "none"}
    assert prof.get("graphics.quotes") == {"keep looking": {"title": "We keep looking.", "subtitle": "Mission team"}}
    assert prof.get("graphics.logos") == {"Dr. Paint": {"file": "paint.png", "aliases": ["the paint app"]}}
    assert not P.validate(prof)


def test_every_builtin_profile_has_no_unknown_keys():
    names = sorted(p.stem for p in P.BUILTIN.glob("*.toml"))
    for name in names:
        prof = P.load(name, validate_it=False)
        assert not [error for error in P.validate(prof) if "unknown" in error], name


@pytest.mark.parametrize("name", ["news-explainer", "voiceover-essay"])
def test_narrated_builtin_profiles_resolve_from_base(name, capsys):
    from rushes.cli import main

    prof = P.load(name)
    assert [path.stem for path in prof.chain] == [name, "base"]
    assert main(["profile", "show", name]) == 0
    assert "unknown key" not in capsys.readouterr().err


def test_narrated_profiles_use_available_graceful_features():
    news = P.load("news-explainer")
    essay = P.load("voiceover-essay")
    assert news.get("layout.enabled") is True
    assert essay.get("transcribe.align") == "auto"
    assert essay.get("chapters.strip") is False
    assert essay.get("graphics.subscribe") is False
    assert essay.get("package.category") == "22"
    assert "emphasis" not in essay.get("description").lower()


def test_camera_only_fallback_is_enabled_only_for_news_explainer():
    for name in BUILTINS:
        assert P.load(name).get("ingest.cam_as_main_when_alone") is (name == "news-explainer")


@pytest.mark.parametrize("name", BUILTINS)
def test_builtin_profiles_default_to_no_move_sfx(name):
    prof = P.load(name)
    assert "moves" not in prof.get("sound.sfx_on")
    if prof.get("sound.sfx") != "off":
        assert prof.get("sound.sfx_on") == ["graphics"]
        assert 0 < prof.get("sound.sfx_max_per_min") <= 1


def test_default_soundscape_keeps_beds_well_below_voice():
    talking = P.load("talking-head")
    tutorial = P.load("screen-tutorial")
    assert talking.get("sound.ambience_db") == tutorial.get("sound.ambience_db") == -58.0
    assert talking.get("sound.music_under_db") >= 24.0


def test_legacy_profile_with_only_subtle_sfx_uses_safe_defaults(tmp_path):
    (tmp_path / "legacy.toml").write_text('[sound]\nsfx = "subtle"\n', encoding="utf-8")
    prof = P.load("legacy", [str(tmp_path)])
    assert not P.validate(prof)
    assert prof.get("sound.sfx") == "subtle"
    assert prof.get("sound.sfx_on") == ["graphics"]
    assert prof.get("sound.sfx_max_per_min") == 1


@pytest.mark.parametrize(("name", "cap"), [("example-tutorials", 1), ("nasa-interview", 6)])
def test_shipped_example_profiles_inherit_silent_camera_moves(name, cap):
    prof = P.load(name, [str(ROOT / "examples" / "profiles")])
    assert prof.get("sound.sfx_on") == ["graphics"]  # moves stay silent; nasa-interview sounds each of its six cards
    assert prof.get("sound.sfx_max_per_min") == cap


def test_intro_defaults_after_the_hook_but_remains_disabled_without_a_clip():
    prof = P.load("base")
    assert prof.get("intro.place") == "after_hook"
    assert prof.get("render.intro") == ""


def test_base_has_every_schema_key():
    base = tomllib.loads((P.BUILTIN / "base.toml").read_text(encoding="utf-8"))
    for sec, keys in SPEC.items():
        for k in keys:
            assert k in base.get(sec, {}), f"base.toml is missing [{sec}] {k}"


@pytest.mark.parametrize("bad", ['provider = "missing"', 'frames = "yes"', "timeout = 10"])
def test_check_settings_kept_for_other_profiles_even_when_loading_the_parent(tmp_path, bad):
    path = tmp_path / "show.toml"
    path.write_text(f'[llm]\nprovider = "none"\n[llm.inherited]\n{bad}\n')
    with pytest.raises(P.ProfileError, match="other profiles"):
        P.load(str(path))


def test_schema_file_in_sync():
    committed = json.loads((P.DATA / "schema" / "profile.schema.json").read_text(encoding="utf-8"))
    assert committed == json_schema(), "run: rushes profile schema > src/rushes/data/schema/profile.schema.json"


def test_camoverlay_corner_schema_accepts_auto_corners_and_side_aliases():
    prop = json_schema()["properties"]["camoverlay"]["properties"]["corner"]
    assert prop["enum"] == ["auto", "bottom-left", "bottom-right", "top-left", "top-right", "left", "right"]


def test_reference_doc_in_sync():
    assert (ROOT / "docs" / "profile-reference.md").read_text(encoding="utf-8") == reference_markdown(), (
        "run: rushes profile schema --markdown > docs/profile-reference.md"
    )


def test_extends_chain_and_provenance():
    prof = P.load("vlog")  # vlog -> talking-head -> base
    names = [p.stem for p in prof.chain]
    assert names == ["vlog", "talking-head", "base"]
    assert prof.get("cut.max_pause") == 1.1 and prof.source["cut.max_pause"].endswith("vlog.toml")
    assert prof.get("picture.fit") == "crop" and prof.source["picture.fit"].endswith("talking-head.toml")
    assert prof.source["audio.true_peak"].endswith("base.toml")


@pytest.mark.parametrize(
    ("keys", "unknown", "hint"),
    [
        (["cutt"], "cutt", "did you mean 'cut'?"),
        (["zzzqqq"], "zzzqqq", "see docs/profile-reference.md"),
        (["cut", "cut.max_paus", "zzzqqq"], "cut.max_paus", "did you mean 'cut.max_pause'?"),
    ],
)
def test_profile_explain_rejects_unknown_keys(keys, unknown, hint, capsys):
    from rushes.cli import main

    with pytest.raises(SystemExit) as exc:
        raise SystemExit(main(["profile", "explain", "talking-head", "--keys", *keys]))
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"'{unknown}'" in captured.err
    assert hint in captured.err


@pytest.mark.parametrize("key", ["cut", "cut.max_pause"])
def test_profile_explain_filters_valid_keys(key, capsys):
    from rushes.cli import main

    assert main(["profile", "explain", "talking-head", "--keys", key]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert rows
    expected = [name for name, _, _ in P.explain(P.load("talking-head")) if name == key or name.startswith(key + ".")]
    assert [row.split()[0] for row in rows] == expected


def test_unknown_key_did_you_mean(tmp_path):
    (tmp_path / "typo.toml").write_text('extends = "talking-head"\n[cut]\nmax_paus = 0.5\n', encoding="utf-8")
    with pytest.raises(P.ProfileError) as e:
        P.load("typo", [str(tmp_path)])
    assert "cut.max_paus" in str(e.value) and "max_pause" in str(e.value)


def test_removed_thumbnail_keys_load_ignored_with_one_warning_each(tmp_path, capsys, monkeypatch):
    from rushes import util

    monkeypatch.setattr(util, "QUIET", False)
    monkeypatch.setattr(P, "_WARNED_DEPRECATED", set())
    (tmp_path / "legacy-thumbs.toml").write_text(
        '[thumbnails]\ntext = "auto"\nmax_words = 4\ntemplates = ["thumbnail/split"]\nface_range = [0.5, 0.65]\n',
        encoding="utf-8",
    )
    profile = P.load("legacy-thumbs", [str(tmp_path)])
    warnings = capsys.readouterr().err
    for key in ("text", "max_words", "templates", "face_range"):
        message = f"WARNING: profile key thumbnails.{key} is no longer used and is ignored"
        assert warnings.count(message) == 1
        assert profile.get(f"thumbnails.{key}") is None
    P.load("legacy-thumbs", [str(tmp_path)])  # the studio loads profiles many times a second: warned once per key and process
    assert capsys.readouterr().err == ""


def test_removed_thumbnail_shim_does_not_allow_other_unknown_keys(tmp_path):
    (tmp_path / "bad-legacy-thumbs.toml").write_text('[thumbnails]\ntext = "auto"\nunknown_legacy_key = true\n', encoding="utf-8")
    with pytest.raises(P.ProfileError, match="thumbnails.unknown_legacy_key: unknown key"):
        P.load("bad-legacy-thumbs", [str(tmp_path)])


def test_bad_enum_and_type(tmp_path):
    (tmp_path / "bad.toml").write_text('[publish]\nprivacy = "everyone"\n[cut]\nmax_pause = "long"\n', encoding="utf-8")
    errs = P.validate(P.load("bad", [str(tmp_path)], validate_it=False))
    assert any("publish.privacy" in e for e in errs) and any("cut.max_pause" in e for e in errs)


def test_generate_provider_tables_validate_and_remain_separate(tmp_path):
    (tmp_path / "generators.toml").write_text(
        '[generate]\nenabled = true\nprovider = "api:openai-compatible"\n'
        '[generate.providers."api:openai-compatible"]\nmodel = "api-model"\nbase_url_env = "IMAGE_URL"\n'
        'api_key_env = "IMAGE_KEY"\nsizes = ["1024x1024"]\nfields = ["model", "prompt", "n", "size"]\n'
        '[generate.providers."local:diffusers"]\nmodel = "local-model"\ntimeout_s = 90.0\n',
        encoding="utf-8",
    )
    profile = P.load("generators", [str(tmp_path)])
    assert profile.get("generate.providers.api:openai-compatible.model") == "api-model"
    assert profile.get("generate.providers.api:openai-compatible.base_url_env") == "IMAGE_URL"
    assert profile.get("generate.providers.local:diffusers.model") == "local-model"
    assert profile.get("generate.providers.local:diffusers.timeout_s") == 90.0


def test_set_override_and_hardware():
    prof = P.load("talking-head", hardware="nvidia", overrides=["cut.max_pause=0.5", 'captions.style="highlight"'])
    assert prof.get("cut.max_pause") == 0.5 and prof.source["cut.max_pause"] == "--set"
    assert prof.get("hardware.accel") == "cuda"
    assert prof.get("captions.style") == "highlight"


def test_user_profile_shadows_and_extends_builtin(tmp_path):
    (tmp_path / "talking-head.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 0.6\n', encoding="utf-8")
    prof = P.load("talking-head", [str(tmp_path)])
    assert prof.get("cut.max_pause") == 0.6
    assert prof.get("picture.fit") == "crop"  # still inherits the built-in talking-head


def test_builtin_qualified_profile_ignores_search_path_shadow(tmp_path):
    (tmp_path / "talking-head.toml").write_text("[cut]\nmax_pause = 9.0\n", encoding="utf-8")
    prof = P.load("builtin:talking-head", [str(tmp_path)])
    assert prof.path == (P.BUILTIN / "talking-head.toml").resolve()
    builtin = tomllib.loads((P.BUILTIN / "talking-head.toml").read_text(encoding="utf-8"))
    assert prof.get("cut.max_pause") == builtin["cut"]["max_pause"] != 9.0


def test_brand_file(tmp_path):
    (tmp_path / "brand.toml").write_text(
        '[brand]\nname = "Example Show"\naccent_color = "#ff8800"\n[brand.links]\nSite = "https://example.org"\n',
        encoding="utf-8",
    )
    (tmp_path / "show.toml").write_text('extends = "talking-head"\nbrand = "brand.toml"\n', encoding="utf-8")
    prof = P.load("show", [str(tmp_path)])
    assert prof.get("brand_values.accent_color") == "#ff8800"
    assert prof.get("brand_values.links") == {"Site": "https://example.org"}


def test_a_brand_templates_dir_is_relative_to_the_brand_file(tmp_path):
    (tmp_path / "kit").mkdir()
    (tmp_path / "kit" / "brand.toml").write_text(
        '[brand]\ntemplates_dir = "templates"\ncard_color = "#1B2230CC"\n', encoding="utf-8"
    )
    (tmp_path / "show.toml").write_text('extends = "talking-head"\nbrand = "kit/brand.toml"\n', encoding="utf-8")
    prof = P.load("show", [str(tmp_path)])
    assert prof.get("brand_values.templates_dir") == str((tmp_path / "kit" / "templates").resolve())
    assert not P.validate(prof)


def test_loading_a_brand_file_as_a_profile_explains_instead_of_crashing(tmp_path):
    (tmp_path / "brand.toml").write_text('[brand]\nname = "Example Show"\n', encoding="utf-8")
    with pytest.raises(P.ProfileError, match="brand file, not a profile"):
        P.load("brand", [str(tmp_path)])


def test_diff_and_new(tmp_path):
    rows = P.diff(P.load("talking-head"), P.load("short-vertical"))
    assert any(k == "render.height" for k, _, _ in rows)
    p = P.new("mine", "screen-tutorial", tmp_path)
    prof = P.load("mine", [str(tmp_path)])
    assert prof.get("picture.layout") == "pip" and p.exists()


def test_extends_loop(tmp_path):
    (tmp_path / "a.toml").write_text('extends = "b"\n', encoding="utf-8")
    (tmp_path / "b.toml").write_text('extends = "a"\n', encoding="utf-8")
    with pytest.raises(P.ProfileError, match="loop"):
        P.load("a", [str(tmp_path)])


def test_cache_subset_only_read_keys():
    a = P.load("talking-head")
    b = P.load("talking-head", overrides=["captions.max_chars=20"])
    assert a.subset(["cut"]) == b.subset(["cut"])
    assert a.subset(["captions"]) != b.subset(["captions"])


def test_reference_doc_independent_of_port_registration_order():
    # A fixture that swaps a port re-inserts it at the end of PORTS; the generated reference must not change.
    from rushes.engines import PORTS, builtin_ports
    from rushes.schema import json_schema

    builtin_ports()
    before, schema_before = reference_markdown(), json_schema()
    real = PORTS.pop("matte")
    PORTS["matte"] = real
    assert reference_markdown() == before
    assert list(json_schema()["properties"]) == list(schema_before["properties"])


def test_bokeh_without_matte_is_valid_and_skips_at_runtime():
    """A profile may switch matte off without also finding and switching off bokeh; the stage reports the skip."""
    prof = P.load("talking-head", overrides=["bokeh.enabled=true", "matte.enabled=false"])
    assert not P.validate(prof)
    assert not P.validate(P.load("talking-head", overrides=["bokeh.enabled=true", "matte.enabled=true"]))


@pytest.mark.parametrize("name", ["talking-head", "screen-tutorial"])
def test_presenter_finish_defaults(name):
    prof = P.load(name)
    assert prof.get("matte.enabled") is False  # opt-in (model download, slow on CPU)
    assert prof.get("skin.enabled") is True and prof.get("skin.rushes") == "auto"
    assert prof.get("skin.strength") == 0.21 and prof.get("skin.protect_beard") is True
    assert prof.get("bokeh.enabled") is False and prof.get("bokeh.strength") == 0.45  # ready for who turns both on


@pytest.mark.parametrize("name", BUILTINS)
def test_a_built_in_profile_never_asks_for_a_blur_it_cannot_make(name, tmp_path):
    """Blur without the cut-out it needs did nothing, and every standard run reported it as a fallback."""
    prof = P.load(name)
    assert prof.get("matte.enabled") or not prof.get("bokeh.enabled")
    row = toolreport._background(tmp_path, prof.get, {"BiRefNet cut-out": (True, "")})
    assert row["status"] == "off" and "matte.enabled = true" in row["fix"]


MEDIAPIPE_BOKEH = ["bokeh.enabled=true", "matte.enabled=true", 'matte.engine="matte/mediapipe"']


def test_bokeh_over_mediapipe_warns_not_errors():
    """Blur over the coarse CPU matte risks the bokeh_band_range gate: a warning that names the gate and the fix, never
    a profile error (the profile loads and validates)."""
    prof = P.load("talking-head", overrides=MEDIAPIPE_BOKEH)
    assert not P.validate(prof)
    ws = P.warnings(prof)
    assert len(ws) == 1
    w = ws[0]
    assert "bokeh_band_range" in w and "matte/mediapipe" in w
    assert "matte/birefnet" in w and "GPU" in w and "remote worker" in w


@pytest.mark.parametrize(
    "overrides",
    [
        ["bokeh.enabled=true", "matte.enabled=true"],  # birefnet (the default engine)
        ["bokeh.enabled=false", "matte.enabled=true", 'matte.engine="matte/mediapipe"'],  # no blur: the matte is fine
        [],
    ],
)
def test_no_bokeh_warning_over_birefnet_or_without_bokeh(overrides):
    assert P.warnings(P.load("talking-head", overrides=overrides)) == []


def test_profile_validate_json_carries_the_warning(capsys):
    from rushes.cli import main

    rc = main(["profile", "validate", "talking-head", *[x for o in MEDIAPIPE_BOKEH for x in ("--set", o)], "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and env["ok"] is True and env["data"]["errors"] == []
    assert any("bokeh_band_range" in w for w in env["warnings"])
    assert env["data"]["warnings"] == env["warnings"]


# ---- PF7: long-form loudness comes from the platform file --------------------------------------------------------------


def test_loudness_target_from_the_platform_file():
    """base says "platform": YouTube long-form resolves to the platform file's -14 LUFS / -1.0 dBTP, and explain names
    the platform file as the source (no number duplicated in the profiles)."""
    for name in ("base", "talking-head", "vlog", "screen-tutorial", "podcast-2cam"):
        prof = P.load(name)
        assert prof.get("audio.target_lufs") == -14.0, name
        assert prof.get("qa.max_true_peak") == -1.0, name
        assert Path(prof.source["audio.target_lufs"]).as_posix().endswith("platforms/youtube.toml"), prof.source[
            "audio.target_lufs"
        ]
    yt = tomllib.loads((P.BUILTIN / "platforms" / "youtube.toml").read_text(encoding="utf-8"))
    assert yt["loudness_reference_lufs"] == -14.0 and yt["true_peak_dbtp"] == -1.0
    assert tomllib.loads((P.BUILTIN / "base.toml").read_text(encoding="utf-8"))["audio"]["target_lufs"] == "platform"


def test_linkedin_platform_preset_loads_and_validates(tmp_path):
    """platforms = ["linkedin"] loads the built-in preset: LinkedIn's own help page caps a feed video at
    15 minutes and 4096x2304, 10 fps floor. Nothing LinkedIn does not publish (title/description caps,
    loudness) is guessed into the file."""
    (tmp_path / "li.toml").write_text('platforms = ["linkedin"]\n', encoding="utf-8")
    prof = P.load("li", [str(tmp_path)])
    assert not P.validate(prof)
    li = prof.platforms["linkedin"]
    assert li["max_duration_s"] == 900
    assert (li["max_width"], li["max_height"]) == (4096, 2304)
    assert li["min_fps"] == 10 and li["container"] == "mp4"
    assert "title_max" not in li and "description_max" not in li
    assert "loudness_reference_lufs" not in li
    raw = (P.BUILTIN / "platforms" / "linkedin.toml").read_text(encoding="utf-8")
    assert "linkedin.com/help/linkedin/answer/a548372" in raw
    assert 'verified = "2026-12-11"' in raw


def test_explicit_loudness_wins_over_the_platform(tmp_path):
    assert P.load("short-vertical").get("audio.target_lufs") == -14.0
    prof = P.load("base", overrides=["audio.target_lufs=-16"])
    assert prof.get("audio.target_lufs") == -16 and prof.source["audio.target_lufs"] == "--set"


@pytest.mark.parametrize("strict", [True, False])
def test_platform_loudness_without_a_platform_falls_back_with_a_warning(tmp_path, capsys, monkeypatch, strict):
    """No listed platform gives a loudness: -16 LUFS / -1.0 dBTP, a WARNING naming the fix, never a failure and never a
    "platform" string left for a stage's float() (the non-strict load too)."""
    import rushes.util

    monkeypatch.setattr(rushes.util, "QUIET", False)
    (tmp_path / "noplat.toml").write_text('platforms = ["vimeo"]\n', encoding="utf-8")
    prof = P.load("noplat", [str(tmp_path)], validate_it=strict)
    assert prof.get("audio.target_lufs") == -16.0 and prof.get("qa.max_true_peak") == -1.0
    assert prof.source["audio.target_lufs"].startswith("default")
    err = capsys.readouterr().err
    assert "WARNING" in err and "audio.target_lufs" in err and "Set audio.target_lufs to a number" in err


def test_loudness_and_true_peak_come_from_the_same_platform(tmp_path):
    """The platform that sets the LUFS also sets the TP gate; a later platform's TP is never mixed in."""
    plats = tmp_path / "platforms"
    plats.mkdir()
    (plats / "loudonly.toml").write_text('name = "loudonly"\nloudness_reference_lufs = -15.0\n', encoding="utf-8")
    (tmp_path / "mix.toml").write_text('platforms = ["loudonly", "youtube"]\n', encoding="utf-8")
    prof = P.load("mix", [str(tmp_path)])
    assert prof.get("audio.target_lufs") == -15.0
    assert prof.get("qa.max_true_peak") == -1.0 and prof.source["qa.max_true_peak"].startswith("default")


def test_platform_word_is_the_only_string_allowed(tmp_path):
    (tmp_path / "bad.toml").write_text('[audio]\ntarget_lufs = "loud"\n', encoding="utf-8")
    errs = P.validate(P.load("bad", [str(tmp_path)], validate_it=False))
    assert any("audio.target_lufs" in e for e in errs)


def test_turning_refine_on_warns():
    from rushes.profiles import load, warnings

    prof = load("talking-head", overrides=["matte.enabled=true", "matte.refine=colour"])
    assert any("matte.refine = colour" in w and "experimental" in w for w in warnings(prof))
    off = load("talking-head", overrides=["matte.enabled=true"])
    assert not any("matte.refine" in w for w in warnings(off))


def test_documented_lumen_and_earshot_provider_keys_validate(tmp_path):
    (tmp_path / "prov.toml").write_text(
        '[generate.providers."local:lumen"]\nstyle = "bloom"\nseed = 7\nrender_height = 540\npath = "/opt/lumen"\n'
        '[generate.providers."local:earshot"]\ncharacter = "calm"\ntheme = "ui"\n'
        "axes = { bright = 0.5, hard = -0.2, ring = 0, size = 0, space = 0.1, width = 1, energy = -1, motion = 0 }\n",
        encoding="utf-8",
    )
    assert not P.validate(P.load("prov", [str(tmp_path)], validate_it=False))
    (tmp_path / "bad.toml").write_text('[generate.providers."local:lumen"]\nstyle = "nope"\n', encoding="utf-8")
    assert P.validate(P.load("bad", [str(tmp_path)], validate_it=False))


def test_existing_take_values_cannot_override_locks():
    prof = P.load("talking-head")
    prof.values["locks"] = ["captions.size"]
    result = P.with_take_values(prof, {"captions.size": 0.123, "captions.position": 0.75}, "edits.json")
    assert result.get("captions.size") == prof.get("captions.size")
    assert result.get("captions.position") == 0.75


@pytest.mark.parametrize("override", ["llm.provider=anthropic", "llm.base_url=https://other.invalid/v1"])
def test_llm_credential_layer(tmp_path, monkeypatch, override):
    settings = {"llm": {"provider": "openai-compatible", "base_url": "https://first.invalid/v1", "api_key_env": "MODEL_KEY"}}
    monkeypatch.setattr(P, "_settings_layer", lambda: (settings, "settings.toml"))
    assert P.load("talking-head").get("llm.api_key_env") == "MODEL_KEY"
    assert P.load("talking-head", overrides=[override]).get("llm.api_key_env") == ""
    path = tmp_path / "other.toml"
    path.write_text('[llm]\nbase_url = "https://other.invalid/v1"\n', encoding="utf-8")
    assert P.load(str(path)).get("llm.api_key_env") == ""
    path.write_text(path.read_text(encoding="utf-8") + 'api_key_env = "OTHER_KEY"\n', encoding="utf-8")
    assert P.load(str(path)).get("llm.api_key_env") == "OTHER_KEY"


# ------------------------------------------------------------------------------------------- keyed tables (#314)
KEYED = {
    "broll.inserts": (
        '[broll.inserts.a]\nphrases = ["alpha"]\n',
        '[broll.inserts.b]\nphrases = ["beta"]\n',
        {"phrases": ["alpha"]},
    ),
    "graphics.callouts": ('[graphics.callouts.a]\ntitle = "A"\n', '[graphics.callouts.b]\ntitle = "B"\n', {"title": "A"}),
    "graphics.links": (
        '[graphics.links.a]\nurl = "https://example.org/a"\n',
        '[graphics.links.b]\nurl = "https://example.org/b"\n',
        {"url": "https://example.org/a"},
    ),
}


@pytest.mark.parametrize("key", sorted(KEYED))
def test_extends_merges_keyed_tables_by_entry_name(tmp_path, key):
    parent, child, a = KEYED[key]
    (tmp_path / "parent.toml").write_text('extends = "talking-head"\n' + parent, encoding="utf-8")
    (tmp_path / "child.toml").write_text('extends = "parent"\n' + child, encoding="utf-8")
    prof = P.load("child", [str(tmp_path)])
    assert sorted(prof.get(key)) == ["a", "b"] and prof.get(key)["a"] == a
    rows = {k: s for k, _v, s in P.explain(prof)}
    assert rows[key] == f"a from {(tmp_path / 'parent.toml').resolve()}; b from {(tmp_path / 'child.toml').resolve()}"


def test_a_child_entry_replaces_the_parents_entry_and_an_empty_one_removes_it(tmp_path):
    (tmp_path / "parent.toml").write_text(
        'extends = "talking-head"\n[graphics.callouts.a]\ntitle = "A"\nsubtitle = "old"\n[graphics.callouts.b]\ntitle = "B"\n',
        encoding="utf-8",
    )
    (tmp_path / "child.toml").write_text(
        'extends = "parent"\n[graphics.callouts]\na = { title = "A2" }\nb = {}\n', encoding="utf-8"
    )
    prof = P.load("child", [str(tmp_path)])
    assert prof.get("graphics.callouts") == {"a": {"title": "A2"}}  # the whole entry replaced, not deep-merged


def test_set_still_replaces_a_keyed_table(tmp_path):
    (tmp_path / "parent.toml").write_text('extends = "talking-head"\n[graphics.callouts.a]\ntitle = "A"\n', encoding="utf-8")
    prof = P.load("parent", [str(tmp_path)], overrides=['graphics.callouts={b = {title = "B"}}'])
    assert prof.get("graphics.callouts") == {"b": {"title": "B"}}


def test_builtin_profiles_resolve_as_they_did_before_keyed_tables_merged(monkeypatch):
    names = [n for n, p, _d in P.list_profiles() if P.BUILTIN.resolve() in p.resolve().parents]
    merged = {n: P.load(n).values for n in names}
    monkeypatch.setattr(P, "MERGED_KEYS", frozenset())
    assert {n: P.load(n).values for n in names} == merged and len(names) > 5
