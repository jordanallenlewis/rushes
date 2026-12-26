"""The pictures of a made scene: what is asked for, what is refused, and what is kept."""

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from rushes.generate import register, unregister
from rushes.scenes import doc as D
from rushes.scenes import plan
from rushes.scenes.tableau import LOOKS, cut, vehicles
from rushes.scenes.tableau import pictures as P
from tests.scene_pictures import GROUND, Service, picture
from tests.scene_words import TEXTS, timed

ON = {"generate": {"enabled": True, "provider": "local:scene-test"}}
WIDE = (1920, 1080)


def needs_of(text):
    words = timed(text)
    s = plan.choose(words)[0]
    part = words[s.i0 : s.i1 + 1]
    return P.needs(s.doc, D.resolve(s.doc, part), part, WIDE), P.said_for(part)


@pytest.fixture
def service():
    made = []

    def start(**kw):
        made.append(Service(**kw))
        register(made[-1], replace=True)
        return made[-1]

    yield start
    for s in made:
        unregister(s.id)


def test_each_thing_gets_one_picture_and_a_crowd_a_sheet():
    needs, _ = needs_of(TEXTS["coffee"])
    assert [(n.words, n.many) for n in needs] == [("coffee tree", False), ("cherries", True), ("beans (coffee bean)", True)]


def test_a_bad_picture_is_made_again_once(tmp_path, service):
    needs, said = needs_of(TEXTS["coffee"])
    s = service(bad=lambda thing, n: "cherries" in thing and n == 1)
    got = P.make(ON, tmp_path, needs, LOOKS["paper"], said)
    assert [p.id for p in got] == [n.id for n in needs] and len(s.prompts) == 4
    assert "touches the edge" in next(p.prompt for p in got if p.id == "cherries")
    s = service(bad=lambda thing, n: "beans" in thing)
    with pytest.raises(P.NoPictures, match="no good twice: something touches the edge"):
        P.make(ON, tmp_path / "other", needs, LOOKS["paper"], said)
    assert s.tries["Four loose beans (coffee bean)"] == 2
    assert P.kept(tmp_path / "other", needs, LOOKS["paper"]) is None


def test_pictures_are_kept(tmp_path, service):
    needs, said = needs_of(TEXTS["coffee"])
    s = service()
    got = P.make(ON, tmp_path, needs, LOOKS["paper"], said)
    assert s.refs[0] == () and all(len(r) == 1 for r in s.refs[1:])  # the first one is the style of the others
    unregister(s.id)
    assert P.make({}, tmp_path, needs, LOOKS["paper"], "said otherwise") == got
    assert P.kept(tmp_path, needs, LOOKS["ink"]) is None
    (tmp_path / got[0].file).unlink()
    assert P.kept(tmp_path, needs, LOOKS["paper"]) is None


def test_without_a_service_it_says_so(tmp_path):
    needs, said = needs_of(TEXTS["coffee"])
    with pytest.raises(P.NoPictures, match="no service that makes pictures is ready"):
        P.make({"generate": {"enabled": False}}, tmp_path, needs, LOOKS["paper"], said)


def test_no_names_and_no_people():
    words = timed("Anna Berg says one coffee tree in Brazil gives about two thousand cherries, and each cherry holds two beans.")
    said = P.said_for(words)
    assert not {"Anna", "Berg", "Brazil"} & set(said.split()) and "coffee tree" in said
    words = timed("Berg says one tree makes nine thousand acorns.")
    assert "Berg" not in P.said_for(words)  # also where every word has a capital
    with pytest.raises(P.NoPictures, match="people"):
        words = timed("Ten teachers.")
        doc = {"objects": {"a": {"kind": "icon", "icon": "user"}}, "steps": [], "sources": []}
        P.needs({}, doc, words, WIDE)


def test_what_it_cannot_play_is_drawn_with_icons():
    words = timed(TEXTS["coffee"])
    s = plan.choose(words)[0]
    with pytest.raises(P.NoPictures, match="16:9"):
        P.needs(s.doc, D.resolve(s.doc, words), words, (1080, 1080))


def test_looking_over(monkeypatch):
    one, four = P.Need("a", "tree", "tree"), P.Need("b", "nut", "nuts", many=True)
    whole, sheet = (np.asarray(picture(x)) for x in ("", "Four"))
    assert len(P.look_over(whole, one)) == 1 and len(P.look_over(sheet, four)) == 4
    with pytest.raises(cut.BadPicture, match="4 separate things, not 1"):
        P.look_over(sheet, one)
    noisy = whole.copy()
    noisy[: len(noisy) // 2, :60] = 215
    with pytest.raises(cut.BadPicture, match="ground"):
        P.look_over(noisy, one)
    tiny = np.full_like(whole, GROUND)
    tiny[700:800, 700:800] = 20
    with pytest.raises(cut.BadPicture, match="too small"):
        P.look_over(tiny, one)

    class Read:
        boxes, txts, scores = [1], ("SALE",), (0.99,)

    monkeypatch.setattr(P, "_reader", lambda: lambda img: Read)
    with pytest.raises(cut.BadPicture, match="writing"):
        P.look_over(whole, one)


def test_other_words_are_other_pictures():
    needs, _ = needs_of(TEXTS["coffee"])
    keys = {P.key_of(needs, LOOKS["paper"]), P.key_of(needs, LOOKS["ink"])}
    keys.add(P.key_of([dataclasses.replace(needs[0], words="apple tree"), *needs[1:]], LOOKS["paper"]))
    assert len(keys) == 3


SHIP = P.Need("boat", "boat", "container ship", False, False, True)


def test_nothing_travels_backwards(tmp_path, service, monkeypatch):
    service()
    say, shown = {}, []

    def answer(cfg, system, user, schema, **kw):
        shown.append(cfg["images"])
        return SimpleNamespace(data=say or None, why="off")

    monkeypatch.setattr("rushes.llm.ask_tiers", answer)
    ctx = SimpleNamespace(profile=SimpleNamespace(section=lambda name: {}))
    img = np.asarray(picture("", (640, 640))).copy()
    img[300:340, 500:600] = 0
    assert P.points(ctx, img, SHIP) is None  # nobody answered
    say = {"picture": "unsure", "because": "both ends look alike"}
    assert P.points(ctx, img, SHIP) is None
    say = {"picture": "first", "because": "the bow"}
    got = {P.points(ctx, img, SHIP), P.points(ctx, img[:, ::-1].copy(), SHIP)}
    say = {"picture": "second", "because": "the bow"}
    assert got <= {"left", "right"} and {P.points(ctx, img, SHIP), *got} == {"left", "right"}
    assert all(len(pair) == 2 and pair[0] != pair[1] for pair in shown)

    monkeypatch.setattr(P, "points", lambda *a: None)  # not known: it is never sent off backwards
    (one,) = P.make(ON, tmp_path, [SHIP], LOOKS["paper"], "")
    assert one.drawn and P.kept(tmp_path, [SHIP], LOOKS["paper"]) == [one]  # seen from two sides, so always drawn
    other = dataclasses.replace(SHIP, id="scooter", icon="scooter", words="scooter")
    assert vehicles.has_front("scooter") and not vehicles.can_draw("scooter")
    with pytest.raises(P.NoPictures, match="which way"):
        P.make(ON, tmp_path / "b", [other], LOOKS["paper"], "")
    monkeypatch.setattr(P, "points", lambda *a: "left")
    (left,) = P.make(ON, tmp_path / "c", [other], LOOKS["paper"], "")
    a, _ = P.load(tmp_path / "c", [other], [left], LOOKS["paper"])
    b, _ = P.load(tmp_path / "c", [other], [dataclasses.replace(left, faces="right")], LOOKS["paper"])
    assert (a["scooter"].rgba == b["scooter"].rgba[:, ::-1]).all()


def test_a_vehicle_needs_no_service(tmp_path):
    off = {"generate": {"enabled": False}}
    (one,) = P.make(off, tmp_path, [SHIP], LOOKS["ink"], "")
    cuts, art = P.load(tmp_path, [SHIP], [one], LOOKS["ink"])
    assert one.drawn and art.aspect["boat"] > 1.5 and cuts["boat"].rgba[..., 3].max() == 1
    assert P.kept(tmp_path, [], LOOKS["ink"]) == []
