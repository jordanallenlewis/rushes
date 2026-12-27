"""Two ways to a chart (#1098): one that is said, and one from a file. They look alike, and keep to the same rules."""

import re

import numpy as np
import pytest

from rushes.scenes import check, draw, plan
from rushes.scenes import doc as D
from rushes.scenes import make as M
from rushes.scenes import say as Y
from rushes.scenes.numbers.base import MARK_CONTRAST, TEXT_CONTRAST, colours, contrast
from rushes.scenes.tableau import LOOKS, NoPictures, look_of, vehicles, wanted
from rushes.scenes.tableau import make as made_scene
from rushes.stages import scenes as stage
from tests import number_scenes
from tests.scene_words import TEXTS, timed
from tests.test_scenes_stage import result, take  # noqa: F401

BRANDS = ("", "#e3b341", "#7b61ff", "#1c8a6d", "#ffffff", "#000000")
SIZES = {"wide": (640, 360), "upright": (360, 640)}


def said(text=TEXTS["solar"]):
    words = timed(text)
    (s,) = plan.choose(words, most=1)
    return s, words[s.i0 : s.i1 + 1]


def said_made(tmp_path, style, size=(640, 360)):
    s, part = said()
    look = look_of(style)
    assert wanted(s.doc, part, size, look) == []
    return made_scene(s.doc, part, s.t1, 99.0, 30.0, look, size, tmp_path, [], [], 0.85)


@pytest.mark.parametrize("own", BRANDS)
@pytest.mark.parametrize("material", sorted(LOOKS))
def test_a_made_chart_and_one_from_a_file_share_paper_letters_and_colour(tmp_path, material, own):
    style = M.style_of({"style": material}, own)
    score = number_scenes.made(tmp_path, "bars", style={"style": material, "accent": own}).score
    look = look_of(style)
    assert score["palette"]["paper"] == look.sky[0] and score["palette"]["ink"] == look.label
    assert score["palette"]["figure"] == look.number and score["look"] == material
    assert score["palette"]["mark"] == look.mark
    column = vehicles.column(look, 100, 100, 1, 1.0).rgba  # the newest column of a made chart
    got, want = column[40:60, 20:60, :3].mean((0, 1)) * 255, draw.rgb(score["palette"]["mark"])
    assert np.abs(got - want).max() < 40
    made = said_made(tmp_path, style)
    assert {th.art for th in made.film.set.things if th.art.startswith("column:")} == {
        "column:0", "column:1", "column:2", "column:line"}  # fmt: skip


def test_a_chart_of_icons_has_the_bars_of_one_from_a_file(tmp_path):
    cfg = {"style": "icons", "paper": "#101418", "ink": "#f4f4f4", "accent": "#33aaff"}
    s, _ = said()
    words = timed(TEXTS["solar"])
    one = M.make(s, words, 30.0, words[-1].t1 + 2, M.style_of(cfg), (640, 360)).score
    other = number_scenes.made(tmp_path, "bars", style=cfg).score
    bars = [[n for n in score["nodes"] if n["kind"] == "turn"] for score in (one, other)]
    assert {n["fill"] for n in bars[0]} == {"mark"} <= {n["fill"] for n in bars[1]}
    assert {n["width"] for some in bars for n in some} == {0} and len({len(n["pairs"][0][0]) for some in bars for n in some}) == 1
    for role in ("paper", "ink", "mark"):
        assert one["palette"][role] == other["palette"][role]


@pytest.mark.parametrize("kind", sorted(number_scenes.CASES))
@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES)
@pytest.mark.parametrize("material", sorted(LOOKS))
def test_every_kind_is_drawn_in_every_material(tmp_path, material, size, kind):
    made = number_scenes.made(tmp_path, kind, size=size, floor=0.8 if size[0] > size[1] else 0.65, style={"style": material})
    first, last = (draw.Painter(made.score, *size).frame(f) for f in (0, made.f1 - made.f0 - 1))
    assert first.shape == (size[1], size[0], 3) and np.abs(first.astype(int) - last).max() > 60


def test_a_name_the_display_face_cannot_write_is_drawn_in_the_plain_one(tmp_path):
    style = M.style_of({"style": "paper"})
    folder = number_scenes.folder(tmp_path)
    raw = {"plain": "city,trams\nOslo,3\nBergen,5\n", "odd": "city,trams\nKraków,3\nŁódź,5\nПермь,4\n"}
    seen = {}
    for name, text in raw.items():
        (folder / "data" / f"{name}.csv").write_text(text, encoding="utf-8")
        words, data = number_scenes.case("bars", file=f"{name}.csv", title="Trams", note=None, unit=None, marks=None)
        (s,), left = M.plans(words, [w.t0 for w in words], [number_scenes.row(words, data)], [], False, 3, 20, folder)
        score = M.make(s, words, 30.0, 40.0, style, (640, 360), take=folder).score
        seen[name] = next(score["shapes"][n["id"]] for n in score["nodes"] if n.get("_text") == "Trams")
    from rushes.scenes import shapes as S

    assert seen["plain"][0][1] == S.text(look_of(style).face, "Trams", 0.012)[0]
    assert seen["odd"][0][1] == S.text(style.big, "Trams", -0.022)[0]


@pytest.mark.parametrize("own", BRANDS)
@pytest.mark.parametrize("material", sorted(LOOKS))
def test_text_is_readable_on_the_shaded_paper(material, own):
    p = colours(M.style_of({"style": material}, own))
    for ground in ("paper", "shade", "land", "sea"):
        for role in ("ink", "quiet"):
            assert contrast(p[role], p[ground]) >= TEXT_CONTRAST, (role, ground)
    assert min(contrast(p["figure"], p[g]) for g in ("paper", "shade")) >= TEXT_CONTRAST
    assert min(contrast(p[c], p["paper"]) for c in ("mark", "cool")) >= MARK_CONTRAST and p["mark"] != p["cool"]


@pytest.mark.parametrize("material", sorted(LOOKS))
def test_the_finished_frame_is_readable_where_the_text_stands(tmp_path, material):
    """Measured in the picture: the letters of the source against the paper round them, with its grain and its shadow."""
    made = number_scenes.made(tmp_path, "bars", style={"style": material})
    img = draw.Painter(made.score, 1920, 1080).frame(made.f1 - made.f0 - 1)
    node = next(n for n in made.score["nodes"] if n["id"] == made.score["_source"])
    x, y = int(node["x"][0][1]), int(node["y"][0][1])
    box = img[y - 22 : y + 4, x : x + 300]
    grey = box.astype(float).mean(-1).reshape(-1)
    ink, paper = (box.reshape(-1, 3)[mask].mean(0) for mask in (grey <= np.percentile(grey, 6), grey >= np.percentile(grey, 60)))
    assert contrast(*("#" + "".join(f"{round(v):02x}" for v in c) for c in (ink, paper))) >= 4.5


def test_the_sheet_is_the_same_on_every_frame(tmp_path):
    score = number_scenes.made(tmp_path, "lines", size=(640, 360), style={"style": "paper"}).score
    one, other = draw.Painter(score, 640, 360), draw.Painter(score, 640, 360)
    a = one.frame(5)
    one.frame(60)
    assert (one.frame(5) == a).all() and (other.frame(5) == a).all()
    assert np.abs(a[:20, 300:340].astype(int) - one.frame(60)[:20, 300:340]).max() == 0


@pytest.mark.parametrize("size", [(640, 360), (1920, 1080), (3840, 2160), (1080, 1920)])
def test_the_grain_is_as_strong_at_every_size(size):
    from rushes.scenes.tableau.sheet import GRAIN, Sheet

    look = LOOKS["paper"]
    paper = draw.rgb(look.sky[0])
    img = Sheet(look, *size, paper).over(np.broadcast_to(paper.astype(np.uint8), (size[1], size[0], 3)).copy())
    middle = img[size[1] // 2 - 60 : size[1] // 2 + 60, size[0] // 2 - 60 : size[0] // 2 + 60].astype(float) / paper
    assert abs(middle.mean() - 1) < 0.02 and 0.7 * GRAIN < middle.std() < 1.3 * GRAIN


# ------------------------------------------------------------------------------------------------------------ one rule
def test_a_number_nobody_said_needs_its_source_and_shows_it(tmp_path):
    words = timed(TEXTS["solar"])
    s, part = said()
    doc = {**s.doc, "steps": [*s.doc["steps"][:-1], {**s.doc["steps"][-1], "number": {"value": 62, "after": "%", "source": "the grid office"}}]}  # fmt: skip
    assert D.problems(doc, part) == []
    bare = {**doc, "steps": [*doc["steps"][:-1], {**doc["steps"][-1], "number": {"value": 62, "after": "%"}}]}
    assert D.problems(bare, part)
    scene = plan.scene_of(doc, words, s.i0, s.i1, M.BY_HAND)
    for size, floor in (((640, 360), 0.8), ((640, 360), None), ((360, 640), 0.65), ((360, 640), None)):
        score = M.make(scene, words, 30.0, words[-1].t1 + 2, M.style_of({"style": "paper"}), size, floor).score
        for f in (0, score["frames"] // 2, score["frames"] - 1):  # whole, on every frame, and above the captions
            (box,) = [r for n, _, r in check.boxes(score, f) if n.get("_text") == "Source: the grid office"]
            assert box[2] - box[0] > 200 and box[3] <= (floor or 0.97) * score["h"]
    for material in LOOKS:  # and in the material of the style, not in another look
        for size in SIZES.values():
            look = look_of(M.style_of({"style": material}))
            assert wanted(doc, part, size, look) == []
            made = made_scene(doc, part, scene.t1, 99.0, 30.0, look, size, tmp_path, [], [], 0.85)
            (line,) = [w for w in made.film.set.words if w.text == "Source: the grid office"]
            assert line.f <= 0 and line.until > made.f1 - made.f0
            film = made.film
            assert np.abs(film.frame(0).astype(int) - film.frame(made.f1 - made.f0 - 1)).max() > 60
    long = {**doc, "steps": [*doc["steps"][:-1], {**doc["steps"][-1], "number": {"value": 62, "source": "W" * 60}}]}
    with pytest.raises(NoPictures, match="too long"):
        made_scene(long, part, scene.t1, 99.0, 30.0, LOOKS["paper"], (640, 360), tmp_path, [], [], 0.85)
    name = "International Energy Agency, World Energy Outlook of 2025"  # goes on in a second line
    long["steps"][-1]["number"]["source"] = name
    for material in LOOKS:
        made = made_scene(long, part, scene.t1, 99.0, 30.0, LOOKS[material], (640, 360), tmp_path, [], [], 0.85)
        assert " ".join(w.text for w in made.film.set.words).count(f"Source: {name}") == 1
    count = {
        "objects": {"t": {"icon": "tree"}},
        "steps": [
            {"word": 1, "do": "show", "of": "t"},
            {"word": 2, "do": "number", "of": "t", "number": {"value": 7, "source": "nobody"}},
        ],
    }
    with pytest.raises(NoPictures, match="where its source has a place"):
        wanted(count, part, (640, 360), LOOKS["paper"])


@pytest.mark.parametrize(
    "third",
    [
        "negative seventeen percent",
        "minus seventeen percent",
        "minus about seventeen percent",
        "-17%",
        "\u221217%",
        "\u201217%",
        "\uff0d17%",
        "minus exactly seventeen percent",
        "minus just seventeen percent",
        "minus more than seventeen percent",
        "minus a full seventeen percent",
        "minus something like seventeen percent",
        "seventeen percent under zero",
        "seventeen percent negative",
    ],  # fmt: skip
)
def test_a_value_below_zero_is_never_a_column_above_it(third):
    for text in (f"In 2010, solar was four percent. In 2018 it was {third}. By 2025 it hit sixty two percent.",):
        words = timed(text)
        for s in plan.choose(words):
            assert not any(x["do"] == "bar" for x in s.doc["steps"])
        a = next(a for i in range(len(words)) if (a := Y.amount(words, i)) and a.value == 17)
        y = next(i for i, w in enumerate(words) if w.text == "2018")
        doc = {
            "objects": {"c": {"kind": "chart"}},
            "steps": [{"word": a.i0, "do": "bar", "of": "c", "number": [a.i0, a.i1], "label": [y, y]}],
        }
        assert "below zero" in D.problems(doc, words)[0]


def test_a_year_among_the_values_keeps_its_shape(tmp_path):
    folder = number_scenes.folder(tmp_path)
    (folder / "data" / "peaks.csv").write_text("country,peak year\nSpain,2007\nPeru,2013\nChile,2010\n", encoding="utf-8")
    score = number_scenes.made(folder, "bars", file="peaks.csv", unit=None, note=None, title="Peak", marks=None).score
    assert {"2007", "2013", "2010"} <= {n.get("_text") for n in score["nodes"]}


@pytest.mark.parametrize("unit", ["ppm", "kg", "Mbps", "days", "years", ""])
@pytest.mark.parametrize("size", SIZES.values(), ids=SIZES)
@pytest.mark.parametrize("material", sorted(LOOKS))
def test_the_counter_stands_clear_of_its_year_with_any_unit(tmp_path, material, size, unit):
    folder = number_scenes.folder(tmp_path)
    head = f"speed ({unit})" if unit else "speed"
    (folder / "data" / "r.csv").write_text(f"year,{head}\n2001,30\n2002,45\n2003,60\n", encoding="utf-8")
    floor = 0.8 if size[0] > size[1] else 0.65
    number_scenes.made(
        folder,
        "record",
        size=size,
        floor=floor,
        file="r.csv",
        note=None,
        unit=f" {unit}" if unit else None,
        style={"style": material},
    )


def test_the_build_takes_the_colours_of_the_profile(take):  # noqa: F811
    ctx = take(
        "solar", **{"scenes.style": "icons", "scenes.paper": "#102030", "scenes.ink": "#f0f0f0", "scenes.accent": "#40c0ff"}
    )
    stage.scenes(ctx)
    got = result(ctx)
    assert got["palette"]["paper"] == "#102030" and got["palette"]["accent"] == "#40c0ff" and got["scenes"]


def test_a_chart_that_was_said_is_made_in_the_material_of_the_style(take):  # noqa: F811
    for material in LOOKS:
        ctx = take("solar", **{"scenes.style": material, "generate.enabled": False})
        stage.scenes(ctx)
        (scene,) = result(ctx)["scenes"]
        assert scene["style"] == material and "style_why" not in scene


def test_only_one_change_draws_a_chart():
    """The storyboard's page, the command line and an agent have one way to add a chart, and it is the same."""
    from rushes.agent import studio_tools
    from rushes.storyboard import steer

    kinds = steer.SCHEMA["items"]["properties"]["do"]["enum"]
    assert [k for k in kinds if re.search("number|chart|scene|map|graph", k)] == ["numbers", "no_numbers"]
    tool = studio_tools.STUDIO["rushes_storyboard_edit"]
    assert "chart" in tool.description and "numbers" in tool.description


def test_nothing_made_before_the_two_were_joined_is_used_again():
    from rushes import cache, pipeline
    from rushes.storyboard import films

    stages = pipeline.load_stages()
    assert stages["scenes"].version >= 2 and films.RECIPE >= 3  # one side had 1 and 1, the other 1 and 2
    parts = cache.fingerprint_modules("rushes.stages.scenes")
    assert {"rushes.scenes.tableau.sheet", "rushes.scenes.numbers.base", "rushes.scenes.tableau.look"} <= set(parts)


def test_a_table_takes_the_place_of_the_chart_that_was_said(tmp_path):
    words = timed(TEXTS["solar"])
    folder = number_scenes.folder(tmp_path)
    data = {"kind": "bars", "file": "temperature.csv", "title": "Warmer", "source": "NASA"}
    took = [w.t0 for w in words]
    alone, _ = M.plans(words, took, [], [], True, 3, 20.0, folder)
    assert [s.doc["steps"][0]["do"] for s in alone] == ["bar"]
    both, left = M.plans(words, took, [number_scenes.row(words, data)], [], True, 3, 20.0, folder)
    assert not left and ["data" in s.doc for s in both] == [True]
