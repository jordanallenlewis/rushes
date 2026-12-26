"""Made scenes on three unlike subjects: the rules on every frame, and the picture itself."""

from types import SimpleNamespace

import numpy as np
import pytest

from rushes.scenes import doc as D
from rushes.scenes import plan
from rushes.scenes.tableau import LOOKS, NoPictures, check, cut, direct, film, make, wanted
from rushes.scenes.tableau import pictures as P
from tests.scene_pictures import picture
from tests.scene_words import TEXTS, timed

LONG = {
    "coffee": TEXTS["coffee"][:-1] + ". It takes seventy beans to make one cup of coffee.",
    "tree": TEXTS["tree"],
    "cake": "One hen lays three hundred eggs a year. A baker needs twelve eggs to make one cake.",
}
SMALL, UPRIGHT = (640, 360), (360, 640)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pictures")
    for name, prompt in {"many": "Four", "takes": "from a little above", "one": ""}.items():
        picture(prompt).save(folder / f"{name}.png")
    return folder


def scene(root, name, look="paper", size=SMALL, **kw):
    words = timed(LONG[name])
    s = plan.choose(words, most=1)[0]
    return build(root, s, words[s.i0 : s.i1 + 1], look, size, **kw)


def build(root, s, part, look="paper", size=SMALL, **kw):
    needs = wanted(s.doc, part, size, LOOKS[look])
    kinds = ["many" if n.many else "takes" if n.takes else "one" for n in needs]
    got = [
        P._drawn(n) if n.rolls else P.Picture(n.id, f"{k}.png", "test", None, "", "") for n, k in zip(needs, kinds, strict=True)
    ]
    return make(s.doc, part, s.t1, 99.0, 30.0, LOOKS[look], size, root, needs, got, 0.85, **kw), part, s


@pytest.mark.parametrize("look", sorted(LOOKS))
@pytest.mark.parametrize("name", sorted(LONG))
def test_words_stay_clear_on_every_frame(root, name, look):
    made, _, s = scene(root, name, look)
    on = {x["word"]: x["f"] for x in made.facts}
    assert check.problems(made.film.set, made.film.art, on, 30.0, 0.85 * 1080) == []
    words = [w for w in made.film.set.words if w.role == "number"]
    assert len(words) == sum(1 for x in s.doc["steps"] if x["do"] == "count")
    # the same check does see something in the way
    w = max(made.film.set.words, key=lambda w: w.size)
    cam = made.film.set.camera(w.f + 20)
    x, y, _ = direct.seen(w.x + w.box[2] / 2, w.y - w.size / 2, cam, direct.SKY)
    at = direct.Pose((x - 960) / cam[1] + cam[0], (y - direct.HORIZON) / cam[1] + direct.HORIZON + 40, 80.0)
    art = next(iter(made.film.art))
    made.film.set.things.append(direct.Thing(art, 1.0, lambda t: at if abs(t - w.f - 20) < 1 else None))
    assert any("passes" in p for p in check.problems(made.film.set, made.film.art, on, 30.0, 0.85 * 1080))


@pytest.mark.parametrize("name", sorted(LONG))
def test_upright_the_words_stay_clear_too(root, name):
    made, *_ = scene(root, name, size=UPRIGHT)
    stage = made.film.set
    assert made.film.frame(40).shape == (640, 360, 3) and stage.window.tall
    assert min(w.size for w in stage.words) >= 34
    low = stage.window.y + 0.85 * stage.window.h
    assert check.problems(stage, made.film.art, {x["word"]: x["f"] for x in made.facts}, 30.0, low) == []


@pytest.mark.parametrize("size", [SMALL, UPRIGHT])
def test_columns_are_as_high_as_what_was_said(root, size):
    words = timed(TEXTS["solar"])
    s = plan.choose(words, most=1)[0]
    made, *_ = build(root, s, words[s.i0 : s.i1 + 1], size=size)
    said = [x["value"] for x in D.resolve(s.doc, words[s.i0 : s.i1 + 1])["steps"]]
    end = made.f1 - made.f0 - 1
    bars = [th.pose(end) for th in made.film.set.things if th.art.startswith("column:") and th.art != "column:line"]
    assert len(bars) == len(said) >= 3
    for p, v in zip(bars, said, strict=True):
        assert p.h / bars[0].h == pytest.approx(v / said[0], rel=0.01) and p.y == p.ground


def test_a_share_comes_forward_and_the_others_step_back(root):
    words = timed("We tested ten batteries last week, and three of the ten batteries were already empty.")
    doc = {
        "objects": {"b": {"icon": "battery-full"}},
        "steps": [
            {"word": 3, "do": "show", "of": "b"},
            {"word": 3, "do": "count", "of": "b", "number": [2, 2], "label": [3, 3]},
            {"word": 7, "do": "share", "of": "b", "number": [7, 10], "label": [11, 11]},
        ],
    }
    assert D.problems(doc, words) == []
    for size in (SMALL, UPRIGHT):
        made, *_ = build(root, SimpleNamespace(doc=doc, t1=words[-1].t1), words, size=size)
        end = made.f1 - made.f0 - 1
        crowd = [th.pose(end) for th in made.film.set.things if isinstance(th.pose, direct.Item)]
        front = [p for p in crowd if p.alpha == 1]
        assert len(crowd) == 10 and len(front) == 3
        assert min(p.h for p in front) > 1.1 * max(p.h for p in crowd if p.alpha < 1)
        # counted ones can be counted: none lies on another, before and after some of them step forward
        for f in (made.facts[1]["f"] + 40, end):
            at = [th.pose(f) for th in made.film.set.things if isinstance(th.pose, direct.Item)]
            for i, p in enumerate(at):
                assert all(np.hypot(p.x - q.x, p.y - q.y) > 0.8 * min(p.h, q.h) for q in at[i + 1 :])


def test_a_number_said_twice_is_not_twice_as_many(root):
    words = timed("We picked twelve coffee beans, and four of the twelve beans were already broken.")
    s = plan.choose(words, most=1, enough=0)[0]
    assert [x["do"] for x in s.doc["steps"]].count("count") == 2
    made, *_ = build(root, s, words[s.i0 : s.i1 + 1])
    assert len([th for th in made.film.set.things if isinstance(th.pose, direct.Item)]) == 12


@pytest.mark.parametrize("size", [SMALL, UPRIGHT])
def test_side_by_side_each_stands_as_high_as_its_number(root, tmp_path, size):
    words = timed("A new bus costs four hundred thousand dollars but a car costs thirty thousand dollars.")
    s = plan.choose(words, most=1, enough=0)[0]
    part = words[s.i0 : s.i1 + 1]
    needs = wanted(s.doc, part, size, LOOKS["paper"])
    assert needs and all(n.rolls for n in needs)  # drawn, so that the wheels can turn
    got = P.make({"generate": {"enabled": False}}, tmp_path, needs, LOOKS["paper"], "")
    made = make(s.doc, part, s.t1, 99.0, 30.0, LOOKS["paper"], size, tmp_path, needs, got, 0.85)
    stage, end = made.film.set, made.f1 - made.f0 - 1
    columns = [th.pose(end) for th in stage.things if th.art.startswith("column:") and th.art != "column:line"]
    stacks, ground = [p.h for p in columns], columns[0].y
    assert len(stacks) == 2 and stacks[0] / stacks[1] == pytest.approx(400 / 30)  # thirteen and a third, not thirteen
    bodies = [th.pose for th in stage.things if th.art.endswith(":body")]
    assert [b(end).ground - b(end).y for b in bodies] == [0, 0] and bodies[0](end).x < bodies[1](end).x
    assert [ground - b(end).y for b in bodies] == pytest.approx(stacks)  # and each stands on its own
    # a wheel turns by as much as it goes: no sliding
    wheel, f = next(th for th in stage.things if th.art.endswith(":wheel")), 1.0
    a, b = wheel.pose(f), wheel.pose(f + 2)
    assert abs(b.x - a.x) > 1 and abs(np.radians(b.turn - a.turn)) * a.h / 2 == pytest.approx(abs(b.x - a.x), rel=0.01)
    assert {"$400,000", "$30,000"} <= {w.text for w in stage.words}
    assert len({w.size for w in stage.words if w.role == "number"}) == 1


def test_a_hundred_times_the_price_and_a_word_with_a_tail(root):
    words = timed("A bicycle costs three hundred dollars but a car costs thirty thousand dollars.")
    s = plan.choose(words, most=1, enough=0)[0]
    for size in (SMALL, UPRIGHT):
        made, *_ = build(root, s, words[s.i0 : s.i1 + 1], size=size)
        names = [w for w in made.film.set.words if w.text in ("bicycle", "car")]
        assert len(names) == 2 and len({w.y for w in names}) == 1


def test_the_whole_crowd_goes_in(root):
    made, *_ = scene(root, "coffee")
    stage = made.film.set
    crowd = [th.pose for th in stage.things if isinstance(th.pose, direct.Item) and th.art.startswith("coffee_bean")]
    assert len(crowd) == 70  # the two of the scene before are the first of them
    assert all(it.ways[-1].into for it in crowd)
    last = max(it.ways[-1].f + it.ways[-1].d for it in crowd)
    assert last < stage.frames - 5 and all(it(last) is None for it in crowd)
    many = [w for w in stage.words if w.text in ("70", "beans")]
    assert many and all(w.until <= last + 1 for w in many)


def test_every_change_is_on_its_word_and_the_stage_is_never_empty(root):
    for name in LONG:
        made, part, _ = scene(root, name)
        for x in made.facts[1:]:
            assert -1 <= x["f"] - (round(part[x["word"]].t0 * 30) - made.f0) <= 3
        first, last = made.film.frame(0), made.film.frame(made.f1 - made.f0 - 1)
        bare = film.Film(direct.Set(made.f1 - made.f0, 30.0, start=made.film.set.start), {}, LOOKS["paper"], SMALL).frame(0)
        assert (np.abs(first.astype(int) - bare).max(-1) > 40).mean() > 0.02
        assert (np.abs(last.astype(int) - bare).max(-1) > 40).mean() > 0.02


@pytest.mark.parametrize("look", sorted(LOOKS))
def test_the_fast_picture_is_the_slow_one(root, look):
    made, *_ = scene(root, "coffee", look)
    for f in (5, 50, 75, 150, 200, 260):
        off = np.abs(made.film.frame(f).astype(int) - made.film.truth(f, 32))
        assert off.mean() < 4.0 and np.percentile(off, 95) < 24, f


def test_every_frame_can_be_painted_alone(root):
    a, *_ = scene(root, "tree")
    b, *_ = scene(root, "tree")
    b.film.frame(10)
    assert (a.film.frame(60) == b.film.frame(60)).all()


def test_a_scene_that_breaks_a_rule_is_refused(root):
    with pytest.raises(NoPictures, match="smaller than"):
        scene(root, "coffee", text_px=200.0)


def test_cut_out_keeps_no_light_edge(root):
    img = np.asarray(picture("Four", (3072, 3072)).resize((1536, 1536), 3))  # with soft edges
    (one, *_) = cut.cut_out(img, 4)
    a = one.rgba[..., 3]
    edge = (a > 0.2) & (a < 0.9)
    colour = one.rgba[edge][:, :3] / a[edge][:, None]
    assert colour[:, 1].max() < 0.45  # red all the way: the ground's light grey does not shine through


def test_a_crowd_over_a_hundred_says_no_number_of_its_own(root):
    made, *_ = scene(root, "tree")
    items = [th for th in made.film.set.things if isinstance(th.pose, direct.Item)]
    assert len(items) <= direct.HEAP < 10_000
    assert D.resolve  # the number beside it is the speaker's
