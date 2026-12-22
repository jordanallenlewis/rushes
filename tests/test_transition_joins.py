"""One house default per join kind (rushes#394): ``[transitions]`` entries fall back to the existing keys."""

from __future__ import annotations

import pytest

from rushes import join_style as J
from rushes.profiles import load, validate

LEGACY = {"broll_in": 0.2, "broll_out": 0.2, "layout": 0.25, "bumper": 0.3}


def p_of(values: dict):  # noqa: ANN201
    return lambda k, d=None: values.get(k, d)


def test_entry_wins_over_the_existing_key() -> None:
    old = {"broll.transition_s": 0.4, "layout.transition_s": 0.5, "render.bumper_transition_s": 0.6}
    assert [J.join_s(p_of(old), k) for k in J.KINDS] == [0.4, 0.4, 0.5, 0.6]  # no entry: the existing key
    assert J.join_s(p_of(old | {"transitions.broll_in": {"style": "none"}}), "broll_in") == 0.0  # hard cut
    assert J.join_s(p_of(old | {"transitions.broll_in": {"style": "none"}}), "broll_out") == 0.4  # per side
    assert J.join_s(p_of(old | {"transitions.layout": {"duration_s": 0.1}}), "layout") == 0.1
    both = {"transitions.bumper": {"style": "dissolve", "duration_s": 0.2}}
    assert J.join_s(p_of(old | both), "bumper") == 0.2
    assert J.join_s(p_of(old | {"transitions.bumper": {"style": "dissolve"}}), "bumper") == 0.6  # length: the old key
    assert J.join_s(p_of({}), "layout") == 0.25  # nothing set: the built-in default


@pytest.mark.parametrize("name", ["base", "talking-head", "screen-tutorial"])
def test_no_profile_changes_behaviour(name: str) -> None:
    prof = load(name)
    for k in J.KINDS:
        assert prof.get(f"transitions.{k}") == {}
        assert J.join_s(prof.get, k) == J.join_s(lambda key, d=None: d if key.startswith("transitions.") else prof.get(key, d), k)
    assert J.join_s(load("base").get, "broll_in") == LEGACY["broll_in"]


def test_a_house_style_in_one_place(tmp_path) -> None:  # noqa: ANN001
    (tmp_path / "house.toml").write_text(
        'extends = "base"\n[transitions]\nlayout = { style = "none" }\nbumper = { style = "none" }\n'
        'broll_in = { style = "dissolve", duration_s = 0.1 }\nbroll_out = { style = "none" }\n'
    )
    prof = load(str(tmp_path / "house.toml"))
    assert [J.join_s(prof.get, k) for k in J.KINDS] == [0.1, 0.0, 0.0, 0.0]
    (tmp_path / "bad.toml").write_text('extends = "base"\n[transitions]\nlayout = { style = "spin" }\n')
    errs = validate(load(str(tmp_path / "bad.toml"), validate_it=False))
    assert any("transitions" in e for e in errs)  # only a style the render code draws


def test_broll_fades_per_side() -> None:
    from rushes.broll import fades_s

    assert fades_s({}, 0.2) == pytest.approx(0.4)
    assert fades_s({}, 0.2, 0.0) == pytest.approx(0.2)  # a hard cut out: only the fade in
    assert fades_s({"transition_s": 0.3}, 0.0, 0.0) == pytest.approx(0.6)  # the insert's own length wins


def test_stages_declare_the_entries_they_read() -> None:
    from rushes.pipeline import load_stages

    st = load_stages()
    for name, kinds in {
        "broll": ("broll_in", "broll_out"),
        "layout": ("layout",),
        "matte": ("layout",),
        "moves": ("layout",),
        "camoverlay": ("layout",),
        "audio": ("bumper",),
        "render": ("bumper",),
    }.items():
        reads = set(st[name].reads)
        for k in kinds:
            assert "transitions" in reads or f"transitions.{k}" in reads, (name, k)


@pytest.mark.parametrize("style", ["dip", "whip", "zoom", "slide"])
def test_broll_house_effect(tmp_path, style: str) -> None:  # noqa: ANN001
    import numpy as np

    from rushes.picture.transitions import house_layer

    profile = tmp_path / "house.toml"
    profile.write_text(f'extends = "base"\n[transitions]\nbroll_in = {{ style = "{style}", duration_s = 0.1 }}\n')
    assert J.join_s(load(str(profile)).get, "broll_in") == 0.1
    image = np.zeros((40, 80, 3), dtype=np.uint8)
    image[:, 10:30] = 255
    assert not house_layer(image, 0, style)[1].any()
    rgb, alpha = house_layer(image, 1, style)
    assert np.array_equal(rgb, image) and np.all(alpha == 255)
    rgb, alpha = house_layer(image, 0.5, style)
    if style == "dip":
        assert not rgb.any() and np.all(alpha == 255)
    elif style == "zoom":
        assert not np.array_equal(rgb, image) and np.all((alpha > 0) & (alpha < 255))
    else:
        assert not alpha[:, :35].any() and np.all(alpha[:, 45:] == 255)
        assert bool(np.any((rgb > 0) & (rgb < 255))) == (style == "whip")


def test_the_schema_lists_every_broll_join():
    from rushes import join_style, schema

    assert schema.BROLL_JOINS == [*join_style.STYLES, *join_style.BROLL_EFFECTS]
