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


@pytest.mark.parametrize("cut, chapter", [(0.8, 0), (0, 0.4), (0.6, 0.2), (0, 0)])
def test_approval_keeps_the_proposed_screen_joins(cut, chapter):
    from rushes.storyboard import board

    seconds = (3.0,) * 3
    prof = load("talking-head")
    for kind, length in (("cut", cut), ("chapter", chapter)):
        prof.values[f"transitions.{kind}"] = {"style": "dissolve", "duration_s": length} if length else {"style": "none"}
    units = {n: {"n": n, "t0": n * 4, "t1": n * 4 + 3, "file": "a.mp4", "shot": 1, "text": "words"} for n in range(3)}
    beats = [{"seen": {"kind": "scene"}, "camera": None, "chapter": c} for c in ("One", "One", "Two")]
    board._joins(beats, [[0], [1], [2]], units, board.Plan(by="rules"), prof)
    asks = {f"{k}/join": k for k, b in enumerate(beats, 1) if b["next"]["join"] == "dissolve"}
    opts = dict(
        seconds=seconds,
        chapters=[{"t": 6.0}],
        screen_pieces=[0, 1, 2],
        join_motion={1: 0.01, 2: 0.01},
        house_cut=J.cut_join(prof.get, "cut"),
        house_chapter=J.cut_join(prof.get, "chapter"),
        transition_s=0.2,
    )
    before = _cuts(**opts)[1]
    after = _cuts(**opts, approved_joins={1, 2}, asked_dissolve=asks, asked_frames=6)[1]
    assert [(d["f"], d["frames"]) for d in after.dissolves] == list(_drawn(before).items())


@pytest.mark.parametrize("k", [1, 2])
@pytest.mark.parametrize("frames", range(12, 22))
def test_a_lone_storyboard_dissolve_can_use_both_shots(k, frames):
    from .test_moves_covers import box

    pieces, plan = _cuts([box()] * 3, seconds=(3, frames / 30, 3), asked_dissolve={"part/join": k}, asked_frames=30)
    assert _drawn(plan) == {pieces[k]["f0"]: 2 * min(15, frames - 1)}


def test_dissolves_on_short_shots_never_overlap() -> None:
    from .test_moves_covers import box

    pieces, plan = _cuts([box()] * 4, seconds=(2.0, 0.3, 0.3, 2.0), house_cut=("dissolve", 1.0))
    spans = sorted((d["f"] - d["frames"] // 2, d["f"] + d["frames"] // 2) for d in plan.dissolves)
    assert len(spans) >= 2 and all(a[1] <= b[0] for a, b in zip(spans, spans[1:], strict=False)), spans


def test_a_short_neighbour_leaves_the_rest_of_the_shot_for_a_longer_blend():
    from .test_moves_covers import box

    _, plan = _cuts(
        [box()] * 3,
        seconds=(3, 0.6, 3),
        chapters=[{"t": 3.6}],
        house_cut=("dissolve", 1.0),
        house_chapter=("dissolve", 0.4),
    )
    assert [d["frames"] for d in plan.dissolves] == [24, 12]


def test_a_storyboard_dissolve_leaves_room_for_a_neighbouring_morph():
    from .test_moves_covers import box

    _, plan = _cuts(
        [box(), box(), box(0.0035)],
        seconds=(3, 0.6, 3),
        chapters=[{"t": 3.6}],
        asked_dissolve={"part/join": 1},
        asked_frames=30,
        min_cut_step=0.12,
    )
    first, second = sorted(plan.dissolves, key=lambda d: d["f"])
    assert first["approved"] and second["morph"] and first["f1"] <= second["f0"]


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


# ------------------------------------------------------------------------------------------------ the intro inside the edit
def _with_intro(pieces: list[dict], k: int, frames: int = 30) -> list[dict]:
    """``pieces`` with an intro of ``frames`` frames in front of piece ``k`` (``rushes.intro`` shifts what follows)."""
    from .test_moves import FPS

    for p in pieces[k:]:
        p |= {"f0": p["f0"] + frames, "f1": p["f1"] + frames, "out0": p["out0"] + frames / FPS, "out1": p["out1"] + frames / FPS}
    return pieces


def _over_the_intro(kind: str) -> dict:
    """A cut the intro stands in, in a take where every way to a dissolve finds a reason for one there."""
    from rushes.picture import moves as M

    from .test_moves import FPS, cfg, make_pieces, salience_for, sentences_for, words_for
    from .test_moves_covers import box, track

    pieces = _with_intro(make_pieces([3.0] * 4), 2)
    # the face jumps 8 px at every cut, or there is none: a screen
    faces = track(pieces, [box(0.004 * (k % 2)) for k in range(4)])
    more: dict = {
        "house": {"house_cut": ("dissolve", 0.4)},
        "review": {"join_edits": [{"join": "cut", "t": pieces[2]["src0"], "rush": "main", "style": "dissolve"}]},
        "storyboard": {"asked_dissolve": {"beat/join": 2}},
        "cover": {},
        "screen": {"cover_screen_cuts": True, "transition_s": 0.4},
        "plain": {"style": "off", "house_cut": ("dissolve", 0.4)},
        "chapter": {"house_chapter": ("dissolve", 0.4)},
    }[kind]
    if kind == "screen":
        faces = [{"t": i / 2, "box": None} for i in range(60)]
    chapters = [{"t": pieces[2]["out0"], "title": "Two"}] if kind == "chapter" else []
    plan = M.plan(pieces, words_for(pieces), faces, FPS, cfg(**more), chapters=chapters, sentences=sentences_for(pieces),
                  salience=salience_for(pieces, [0.0] * 4))  # fmt: skip
    return {"pieces": pieces, "plan": plan}


@pytest.mark.parametrize("kind", ["house", "review", "storyboard", "cover", "screen", "plain", "chapter"])
def test_no_dissolve_reaches_into_the_intro(kind: str) -> None:
    """The intro plays between the two pieces there: a dissolve has no frames to mix, and the render would stop."""
    from rushes.picture import moves as M

    got = _over_the_intro(kind)
    pieces, plan = got["pieces"], got["plan"]
    assert pieces[2]["f0"] == pieces[1]["f1"] + 30
    assert pieces[2]["f0"] not in _drawn(plan)
    for d in plan.dissolves:  # every other one lies inside two pieces that touch
        assert any(a["f1"] == b["f0"] == d["f"] and a["f0"] < d["f0"] and d["f1"] < b["f1"] for a, b in zip(pieces, pieces[1:]))
    if kind == "storyboard":
        assert plan.odd["beat/join"][0] == "not_possible" and "intro" in plan.odd["beat/join"][1]
    if kind in ("house", "review", "plain", "chapter"):
        assert "intro" in {c["f"]: c["exempt"] for c in plan.cuts}[pieces[2]["f0"]]
    assert all(M.gates(plan.doc())[0].values())


def test_no_morph_cut_reaches_into_the_intro() -> None:
    from rushes.picture import moves as M

    from .test_moves import FPS, cfg, make_pieces, words_for
    from .test_moves_no_small_steps import _jumping_track

    def morphs(intro: bool) -> list[int]:
        pieces = make_pieces([3.0] * 5)
        if intro:
            _with_intro(pieces, 3)
        chapters = [{"t": pieces[3]["out0"], "title": "two"}]  # a chapter start gets no other cover
        plan = M.plan(
            pieces, words_for(pieces), _jumping_track(pieces, 3, 0.0035), FPS, cfg(min_cut_step=0.12), chapters=chapters
        )
        return [d["piece"] for d in plan.dissolves if d.get("morph")]

    assert morphs(False) == [3] and morphs(True) == []


def test_a_soft_cut_does_not_reach_into_the_intro() -> None:
    """A punch-in right after the intro keeps its step; the short dissolve that softens it has nothing to mix."""
    from rushes.picture import moves as M

    from .test_moves import FPS
    from .test_moves_flow import _soften

    pieces, plan, got = _soften()
    k = got[0]["piece"]
    track = [{"t": t / 10, "box": [0.45, 0.3, 0.05, 0.08], "frontal": True} for t in range(round(pieces[-1]["src1"] * 10) + 1)]

    def soft() -> list[int]:
        ds = M._soften(plan, pieces, {"main": track}, plan.moves, set(), FPS, pieces[-1]["f1"], [], lambda *_: False,
                       lambda x: "r", lambda t: int(t * 1000))  # fmt: skip
        return [d["piece"] for d in ds]

    assert k in soft()
    pieces[k - 1]["f1"] -= 30  # the intro takes the place of its last second
    assert k not in soft()


# ------------------------------------------------------------------------------------------------ where a chapter starts
def _take(*sids: list[int], seconds: float = 3.0) -> list[dict]:
    from .test_moves import make_pieces

    return [p | {"sids": s} for p, s in zip(make_pieces([seconds] * len(sids)), sids, strict=True)]


def test_a_chapter_is_a_cut_only_where_it_starts_on_one() -> None:
    pieces = _take([1], [2, 3], [4], [5])
    at = lambda *chapters: J.chapter_cuts(pieces, list(chapters))  # noqa: E731
    assert at({"t": 4.6, "title": "x", "id": 3}) == set()  # inside a piece: no cut is the chapter's
    assert at({"t": 2.75, "title": "x", "id": 2}) == {1}  # its time counts from a little before the first word (cut.pre_roll)
    assert at({"t": 0.0, "title": "x", "id": 1}, {"t": 6.0, "title": "y", "id": 4}) == {2}
    assert at({"t": 6.0, "title": "x"}, {"t": 7.5, "title": "y"}) == {2}  # a chapter without a sentence goes by its time
    assert at({"t": 8.8, "title": "x", "id": 99}) == {3}  # of an approved part, whose sentence has another number here
    split = _take([1], [2], [2, 3], [4])  # a word taken out inside its first sentence
    assert J.chapter_cuts(split, [{"t": 2.75, "title": "x", "id": 2}]) == {1}
    # a sentence shared by two parts of a storyboard: the chapter starts with the second half
    halves = _take([1], [2], [2, 3], [4])
    assert J.chapter_cuts(halves, [{"t": 5.9, "title": "x", "id": 2}]) == {2}
    early = J.chapter_cuts(_take([1], [2]), [{"t": 2.2, "title": "x", "id": 2}])
    assert early == {1}  # a long cut.pre_roll: only one piece has its sentence, so there is no doubt
    assert J.chapter_cuts(_take([1], [2, 3]), [{"t": 3.43, "title": "x", "id": 2}]) == set()  # words come before it
    assert J.chapter_cuts(_take([1, 2], [2]), [{"t": 2.52, "title": "x", "id": 2}]) == set()  # it starts in the first one
    close = _take([1], [2], [2, 3], seconds=0.4)  # both halves near its time: the nearer one
    assert J.chapter_cuts(close, [{"t": 0.75, "title": "x", "id": 2}]) == {2}
    assert J.chapter_cuts(halves, [{"t": 4.8, "title": "x", "id": 2}]) == set()  # inside the piece: no cut there
    assert J.chapter_cuts(_take([1, 2], [2], [3]), [{"t": 2.9, "title": "x", "id": 2}]) == {1}


def test_a_chapter_after_a_cold_open_starts_where_the_video_does() -> None:
    pieces = _take([4], [1], [2, 3], [4])
    pieces[0]["cold_open"] = True
    chapters = [{"t": 3.0, "title": "One", "id": 1}, {"t": 8.75, "title": "Four", "id": 4}]
    assert J.chapter_cuts(pieces, chapters) == {1, 3}  # sentence 4 plays first, its chapter starts in the body


@pytest.mark.parametrize("off", [{}, {"style": "off"}, {"faces": False}])
def test_a_chapter_inside_a_piece_dissolves_no_cut(off: dict) -> None:
    pieces, plan = _cuts(house_cut=("none", 0.0), house_chapter=("dissolve", 0.2), chapters=[{"t": 7.5, "title": "Two"}], **off)
    assert plan.dissolves == [] and {c.get("asked") for c in plan.cuts} == {"none"}


def test_the_storyboard_dissolves_only_into_the_part_a_chapter_starts_with() -> None:
    from rushes.storyboard import board

    prof = load("base")
    prof.values |= {"transitions.cut": {"style": "none"}, "transitions.chapter": {"style": "dissolve"}}
    by_n = {n: {"n": n, "t0": 5.0 * n, "t1": 5.0 * n + 2, "file": "a.mp4", "shot": 1, "text": "words"} for n in range(1, 5)}
    beats = [{"seen": {"kind": "speaker"}, "camera": None, "chapter": c} for c in ("one", "one", "two", "two")]
    board._joins(beats, [[1], [2], [3], [4]], by_n, board.Plan(by="rules"), prof)
    assert [b["next"]["join"] for b in beats] == ["cut", "dissolve", "cut", "end"]
