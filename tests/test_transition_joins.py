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


# ------------------------------------------------------------------------------------------------ cuts inside the recording
def _cuts(boxes=None, *, faces=True, chapters=(), seconds=(3.0, 3.0, 3.0, 3.0), **kw):  # noqa: ANN001, ANN202
    """(pieces, plan) of a face take whose face jumps 8 px at the first cut."""
    from rushes.picture import moves as M

    from .test_moves import FPS, cfg, make_pieces, salience_for, sentences_for, words_for
    from .test_moves_covers import box, track

    pieces = make_pieces(list(seconds))
    boxes = boxes or [box(), *[box(0.004)] * (len(pieces) - 1)]
    return pieces, M.plan(
        pieces, words_for(pieces), track(pieces, boxes) if faces else None, FPS, cfg(**kw), chapters=list(chapters),
        sentences=sentences_for(pieces), salience=salience_for(pieces, [0.0] * len(pieces)),
    )  # fmt: skip


def _drawn(plan) -> dict:  # noqa: ANN001
    return {d["f"]: d["frames"] for d in plan.dissolves}


def test_no_entry_plans_the_same_moves() -> None:
    _p, old = _cuts()
    _p, new = _cuts(house_cut=J.cut_join(p_of({}), "cut"), house_chapter=J.cut_join(p_of({}), "chapter"), join_edits=[])
    assert J.cut_join(p_of({"transitions.cut": {}, "transitions.chapter": {}}), "chapter") is None
    assert new.doc() == old.doc() and new.considered == old.considered and len(old.dissolves) == 1


def test_a_style_with_straight_cuts_blends_none() -> None:
    from rushes.picture import moves as M

    pieces, plan = _cuts(house_cut=("none", 0.0), house_chapter=("none", 0.0), min_cut_step=0.12)
    assert plan.dissolves == []
    assert {c["exempt"] for c in plan.cuts} == {M.HARD_CUT} and {c["asked"] for c in plan.cuts} == {"none"}
    assert all(M.gates(plan.doc())[0].values())
    assert not [n for n in M.notices(plan.doc()) if "jump cut" in n]  # asked for: nothing to warn about


def test_a_style_that_dissolves_does_so_where_the_picture_allows_it() -> None:
    from rushes.picture import moves as M

    from .test_moves_covers import box

    pieces, plan = _cuts(
        [box(), box(0.001), box(0.03)], seconds=(3.0,) * 3, house_cut=("dissolve", 0.4), house_chapter=("dissolve", 0.4)
    )
    f1, f2 = (p["f0"] for p in pieces[1:])
    assert _drawn(plan) == {f1: 12}  # 0.4 s at 30 fps; at the second cut the face is 56 px away
    why = {c["f"]: c["exempt"] for c in plan.cuts}
    assert why[f1] is None
    assert any(m["f0"] == f2 for m in plan.moves) or "two of them" in why[f2]  # covered by another framing, or said
    assert all(M.gates(plan.doc())[0].values())


def test_a_chapter_goes_by_its_own_entry_else_by_the_cut() -> None:
    values = {"transitions.cut": {"style": "none"}, "transitions.chapter": {"style": "dissolve"}}
    assert J.cut_join(p_of(values), "chapter") == ("dissolve", J.CUT_S) and J.cut_join(p_of(values), "cut") == ("none", 0.0)
    assert J.cut_join(p_of({"transitions.cut": {"style": "none"}}), "chapter") == ("none", 0.0)
    long = {"transitions.cut": {"style": "dissolve", "duration_s": 0.5}, "transitions.chapter": {"style": "dissolve"}}
    assert J.cut_join(p_of(long), "chapter") == ("dissolve", 0.5)  # a length left out is the cut's
    assert J.cut_join(p_of({"transitions.chapter": {"style": "none"}}), "cut") is None
    pieces, plan = _cuts(house_cut=("none", 0.0), house_chapter=("dissolve", 0.2), chapters=[{"t": 6.0, "title": "Two"}])
    assert _drawn(plan) == {pieces[2]["f0"]: 6}


@pytest.mark.parametrize("off", [{"style": "off"}, {"faces": False}])
def test_the_default_holds_without_camera_moves(off: dict) -> None:
    """Straight cuts with a dissolve at every chapter must not need the camera moves to be on, or a face finder."""
    pieces, plan = _cuts(house_cut=("none", 0.0), house_chapter=("dissolve", 0.2), chapters=[{"t": 3.0, "title": "One"}], **off)
    assert plan.moves == [] and _drawn(plan) == {pieces[1]["f0"]: 6}
    assert [c.get("asked") for c in plan.cuts] == ["dissolve", "none", "none"]
    before = _cuts(**off)[1]
    assert before.dissolves == [] and not any("asked" in c for c in before.cuts)


def test_one_cut_can_differ_from_the_default() -> None:
    from .test_moves_covers import box

    same = [box()] * 4
    pieces = _cuts(same)[0]
    edits = [{"join": "cut", "t": pieces[2]["src0"], "rush": "main", "style": "none"}]
    pieces, plan = _cuts(same, house_cut=("dissolve", 0.2), join_edits=edits)
    assert _drawn(plan) == {pieces[1]["f0"]: 6, pieces[3]["f0"]: 6}
    edits = [{"join": "cut", "t": pieces[2]["src0"], "rush": "main", "style": "dissolve", "duration_s": 0.4}]
    pieces, plan = _cuts(same, join_edits=edits)
    assert _drawn(plan) == {pieces[2]["f0"]: 12} and plan.dissolves[0]["reason"].endswith("in Review")


def test_dissolves_on_short_shots_never_overlap() -> None:
    from .test_moves_covers import box

    pieces, plan = _cuts([box()] * 4, seconds=(2.0, 0.3, 0.3, 2.0), house_cut=("dissolve", 1.0))
    spans = sorted((d["f"] - d["frames"] // 2, d["f"] + d["frames"] // 2) for d in plan.dissolves)
    assert len(spans) >= 2 and all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False)), spans


def test_a_length_needs_a_style() -> None:
    from rushes.profiles import value_errors

    prof = load("base")
    assert value_errors(prof, {"transitions.cut": {"duration_s": 0.2}})
    assert value_errors(prof, {"transitions.cut": {"style": "whip"}})  # the render has no such cut inside the recording
    assert not value_errors(prof, {"transitions.cut": {"style": "dissolve"}, "transitions.chapter": {"style": "none"}})


def test_the_storyboard_proposes_what_the_style_does() -> None:
    from rushes.storyboard import board

    prof = load("base")
    prof.values |= {"transitions.cut": {"style": "dissolve"}, "transitions.broll_in": {"style": "whip"}}
    unit = lambda n, t0, t1: {"n": n, "t0": t0, "t1": t1, "file": "a.mp4", "shot": 1, "text": "words"}  # noqa: E731
    by_n = {1: unit(1, 0, 2), 2: unit(2, 5, 7), 3: unit(3, 9, 11)}
    beat = lambda kind: {"seen": {"kind": kind}, "camera": None}  # noqa: E731
    beats = [beat("speaker"), beat("speaker"), beat("clip")]
    board._joins(beats, [[1], [2], [3]], by_n, board.Plan(by="rules"), prof)
    assert [b["next"]["join"] for b in beats] == ["dissolve", "whip", "end"]
