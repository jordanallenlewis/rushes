"""What the storyboard shows of a picture of numbers is what the build draws, and what one refuses the other refuses."""

import json
from decimal import Decimal

import pytest

from rushes.artifacts import read_artifact
from rushes.scenes import make as M
from rushes.stages import scenes as stage
from rushes.storyboard import drawn, films
from tests import number_scenes as N
from tests.scene_words import TEXTS, timed

from .test_scenes_stage import take  # noqa: F401 - the fixture

LONG = "The world is getting a great deal warmer than it ever was"


@pytest.fixture
def both(take, monkeypatch):  # noqa: F811
    """What the storyboard and the build make of one picture in one profile: (score or None, why) of each."""

    def run(name="bars", size=(1920, 1080), sketch=(1920, 1080), change=None, **values):
        monkeypatch.setitem(TEXTS, name, N.CASES[name]["text"])
        base = {
            "scenes.enabled": False, "render.width": size[0], "render.height": size[1], "captions.position": 0.879, "captions.size": 0.078,
            "captions.max_chars": 32, "captions.outline": 0.05, "qa.min_text_px": 30.0,
        }  # fmt: skip
        ctx = take(name, **{**base, **values})
        N.folder(ctx.take)
        words, data = N.case(name, **(change or {}))
        row = N.row(words, data, file="talk.mp4")
        clock = {"audio_file": "mic.wav", "main": "talk.mp4", "cam": None, "offsets": {"main": 0.0}, "duration": 60.0}
        monkeypatch.setattr(stage, "read_artifact", lambda p, n: clock if n == "ingest" else read_artifact(p, n))
        monkeypatch.setattr(stage, "output_fps", lambda *a: 30.0)
        monkeypatch.setattr(stage, "_draw", lambda ctx, film, clip, *a, **k: clip.write_bytes(b"x"))
        kept, make = [], M.make
        monkeypatch.setattr(stage.M, "make", lambda *a, **k: (kept.append(make(*a, **k)), kept[-1])[1])
        (ctx.take / "edits.json").write_text(json.dumps({"scenes": [row]}))
        stage.scenes(ctx)
        left = read_artifact(ctx.w("scenes.json"), "scenes")["skipped"]
        built = (kept[0].score if kept else None, left[0]["why"] if left else "")
        monkeypatch.setattr(stage.M, "make", make)

        said = timed(TEXTS[name])
        end = round(said[-1].t1 + 2)
        beat = {
            "id": "p0", "at": {"file": "talk.mp4", "t0": 0.0, "t1": float(end)}, "keep": True, "rank": 0, "heard": {"trims": []},
            "next": {"join": "cut"}, "seen": None, "cards": [],
        }  # fmt: skip
        board = {"title": "T", "beats": [beat], "left_out": []}
        spoken = {"p0": {"words": [[w.text, w.t0, w.t1] for w in said], "before": None, "after": None}}
        why: dict = {}
        first = {"width": sketch[0], "height": sketch[1], "fps": 30.0}
        got = drawn.scenes_of(board, spoken, {"scenes/x": row}, ctx.profile, first, take=ctx.take, why=why)
        return built, (got[0]["score"] if got else None, why.get("scenes/x", ""))

    return run


@pytest.mark.parametrize("name", ["bars", "lines", "averages"])
@pytest.mark.parametrize(
    "values",
    [
        {},
        {"qa.min_text_px": 36.0},
        {"captions.position": 0.80},
        {"captions.lines": 2, "captions.position": 0.70},
        {"captions.burn": False},
        {"size": (1080, 1920)},
        {"size": (1080, 1920), "sketch": (1080, 1920), "captions.position": 0.708},
        {"sketch": (1080, 1920)},  # a recording that stands upright in a wide film
        {"sketch": (1440, 1080)},
        {"change": {"title": LONG}},
    ],
)
def test_the_storyboard_and_the_build_agree(both, name, values):
    (built, no), (shown, why) = both(name, **values)
    assert (built is None) == (shown is None) and no == why, (no, why)
    if built is None:
        assert "smaller than 36" in why or "captions" in why or "room" in why, why
    else:
        assert json.dumps(shown, sort_keys=True) == json.dumps(
            drawn.plain(json.loads(json.dumps(built, default=float))), sort_keys=True
        )


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (1080, 1080)])
@pytest.mark.parametrize("burn", [True, False])
def test_bars_fill_the_available_height(both, size, burn):
    from rushes.scenes import check, play

    chart = {"title": "Global temperature", "note": "Annual difference from the 1951 to 1980 average", "marks": None}
    (built, no), (shown, why) = both(size=size, change=chart, **{"captions.burn": burn})
    assert built and shown and drawn.plain(built) == shown, (no, why)
    frame = built["frames"] - 1
    rows = check.boxes(play.ready(built), frame)
    bars = [box for n, _, box in rows if n.get("fill") == "column"]
    h = built["h"]
    low = max(box[3] for box in bars)
    assert low - min(box[1] for box in bars) > (0.42 if burn else 0.58) * h
    assert low > (0.71 if burn else 0.88) * h
    # The names under the bars still clear the caption strip after the camera moves in.
    zoom = play.camera(built, frame)[2]
    bottom = max((box[3] - h / 2) * zoom + h / 2 for _, _, box in rows)
    assert bottom < (0.797 if burn else 0.98) * h


def test_numbers_follow_the_video(both):
    from rushes import profiles

    scenes = profiles.load("talking-head").subset(["scenes"])
    (built, _), (shown, _) = both(**scenes)
    p = built["palette"]
    assert p == shown["palette"] and "look" not in shown
    assert (p["paper"], p["ink"], p["mark"], p["cap"]) == ("#03070d", "#f4f8ff", "#a3ceff", "#ffffff")
    brand = {
        "brand_values.card_color": "#102134dd",
        "brand_values.text_color": "#fff8e4",
        "brand_values.accent_color": "#ffb84d",
    }
    (plain, _), (before, _) = both(**scenes, **brand)
    (poster, _), (after, _) = both(**scenes, **brand, **{"brand_values.font": "Anton"})
    p = after["palette"]
    assert p == poster["palette"] == plain["palette"] == before["palette"]
    assert (p["paper"], p["ink"], p["mark"]) == ("#102134", "#fff8e4", "#ffb84d")
    assert before["shapes"] != after["shapes"] == drawn.plain(poster)["shapes"]


def test_light_cards_and_chosen_materials_keep_their_look(both):
    (built, _), (shown, _) = both(**{"brand_values.card_color": "#fffcf0", "brand_values.text_color": "#163750"})
    assert built["palette"] == shown["palette"]
    assert shown["palette"]["paper"] == "#fffcf0" and "cap" not in shown["palette"]
    (built, _), (shown, _) = both(**{"scenes.enabled": True, "scenes.style": "paper"})
    assert built["look"] == shown["look"] == "paper" and "cap" not in shown["palette"]


def test_choosing_paper_over_the_inherited_setting_changes_the_cache_key(take):  # noqa: F811
    from rushes import profiles

    ctx = take()
    ctx.profile = profiles.load("talking-head")
    enabled = profiles.load("talking-head", overrides=["scenes.enabled=true"])
    assert M.chart_brand(enabled) == M.chart_brand(ctx.profile) is not None
    words, data = N.case("bars")
    (ctx.take / "edits.json").write_text(json.dumps({"scenes": [N.row(words, data)]}))
    values = ctx.profile.subset(["scenes"])
    before = stage._key_values(ctx, values)
    ctx.profile = profiles.load("talking-head", overrides=["scenes.style=paper"])
    assert values == ctx.profile.subset(["scenes"]) and M.chart_brand(ctx.profile) is None
    assert before != stage._key_values(ctx, values)


def test_an_um_that_stays_changes_nothing(both, monkeypatch):
    from tests.number_scenes import CASES

    text = CASES["bars"]["text"]
    for said in (f"{text} Um uh um.", f"Um uh {text}", text.replace("For decades", "For um decades")):
        monkeypatch.setitem(CASES["bars"], "text", said)
        (built, no), (shown, why) = both()
        # the storyboard counts from the first word on, the film from its own start: at most one frame of rounding
        assert built and shown and abs(built["frames"] - shown["frames"]) <= 1 and not no and not why


def test_the_frames_are_the_ones_of_the_film(both):
    (_, _), (shown, _) = both(**{"render.fps": 25.0})
    assert shown["fps"] == 25.0


def test_a_picture_the_build_would_drop_is_refused_in_the_storyboard(both):
    (built, _), (shown, why) = both(**{"qa.min_text_px": 36.0})
    assert built is None and shown is None and "smaller than 36" in why


def test_the_other_drawn_scenes_have_the_text_size_and_the_strip_of_the_profile(monkeypatch):
    from .test_scenes_storyboard import FIRST, Style, board

    seen = []
    monkeypatch.setattr(drawn.M, "make", lambda *a, **k: seen.append((a[6], a[7])) or (_ for _ in ()).throw(ValueError("seen")))
    doc, said = board()
    style = {
        "scenes.enabled": True,
        "captions.position": 0.85,
        "captions.size": 0.071,
        "captions.burn": True,
        "qa.min_text_px": 33.0,
    }
    drawn._score.cache_clear()
    drawn.scenes_of(doc, said, {}, Style({**style, "render.width": 1920, "render.height": 1080}), FIRST)
    (floor, text_px), *_ = seen
    assert text_px == 33.0 and 0.7 < floor < 0.79
    drawn._score.cache_clear()
    drawn.scenes_of(
        doc,
        said,
        {},
        Style({**style, "render.width": 1920, "render.height": 1080}),
        {**FIRST, "width": 1080, "height": 1920},
    )
    assert seen[-1] == (drawn.TALL_FLOOR, 33.0)  # an upright sketch of a wide film keeps clear of its own captions
    drawn._score.cache_clear()
    assert films.paint.__defaults__ == (30.0, False)


@pytest.mark.parametrize("values", [("0.00001", "0.00002", "0.00003"), ("-3.125e-8", "-2e-8", "4e-8")])
def test_the_player_gets_the_exact_record_for_each_year(tmp_path, values):
    from rushes.scenes import play
    from tests.test_numbers_build import small

    raw = "year,change\n" + "".join(f"{2021 + k},{v}\n" for k, v in enumerate(values))
    score = small(tmp_path, raw, "record")
    for version in (score, json.loads(json.dumps(drawn.plain(score)))):
        counter, year = [n for n in version["nodes"] if n["kind"] == "number"]
        for f in range(score["frames"]):
            want = Decimal(values[int(play.value(year["value"], f)) - 2021])
            value = play.value(counter["value"], f)
            assert value == float(want)
            assert Decimal(play.digits(counter, value).replace("−", "-")) == want
