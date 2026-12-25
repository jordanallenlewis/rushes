import copy
import threading

import pytest

from rushes.generate import register, unregister
from rushes.media import count_frames
from rushes.scenes.tableau import LOOKS
from rushes.scenes.tableau import pictures as P
from rushes.storyboard import drawn, films
from rushes.storyboard.read import LOOK_DIR
from tests.scene_pictures import Service
from tests.scene_words import TEXTS, timed


class Style(dict):
    def section(self, name):
        return {k.split(".")[1]: v for k, v in self.items() if k.startswith(name + ".")}


def board():
    beats, said, clock = [], {}, 0.0
    for k, text in enumerate(["Welcome back, today we look at something that grows.", TEXTS["coffee"]]):
        words = timed(text)
        end = words[-1].t1 + 0.5
        at = {"file": "talk.mp4", "t0": 0.0, "t1": end}
        beats.append(
            {
                "id": f"p{k}",
                "at": at,
                "keep": True,
                "rank": k,
                "heard": {"trims": []},
                "next": {"join": "cut"},
                "seen": None,
                "cards": [],
            }
        )
        said[f"p{k}"] = {"words": [[w.text, w.t0, w.t1] for w in words], "before": None, "after": None}
        clock += end
    return {"title": "Coffee", "beats": beats, "left_out": []}, said


FIRST = {"width": 1920, "height": 1080, "fps": 30.0}


def test_a_scene_follows_its_words():
    doc, said = board()
    (a,) = drawn.scenes_of(doc, said, {}, Style({"scenes.enabled": True}), FIRST, True)
    assert a["part"] == "p1" and a["score"]["nodes"]
    gone = copy.deepcopy(doc)
    gone["beats"][0]["keep"] = False
    (b,) = drawn.scenes_of(gone, said, {}, Style({"scenes.enabled": True}), FIRST, True)
    assert (b["part"], b["dur"]) == ("p1", a["dur"]) and abs(b["at"] - a["at"]) < 0.05
    assert drawn.scenes_of(doc, said, {"beats/p1/keep": {"keep": False}}, Style({"scenes.enabled": True}), FIRST, True) == []


def test_none_unless_asked_for():
    doc, said = board()
    assert drawn.scenes_of(doc, said, {}, Style(), FIRST, True) == []
    assert drawn.scenes_of(doc, said, {}, None, FIRST, True) == []


MADE = Style({"scenes.enabled": True, "scenes.style": "paper", "generate.enabled": True, "generate.provider": "local:scene-test"})


@pytest.fixture
def service():
    s = Service()
    register(s, replace=True)
    yield s
    unregister(s.id)


def settled(shelf):
    for t in threading.enumerate():
        if getattr(t, "_target", None) == shelf._paint:
            t.join(60)


def test_looking_never_asks_a_service(tmp_path, service):
    doc, said = board()
    shelf = films.Films()
    (scene,) = drawn.scenes_of(doc, said, {}, MADE, FIRST, True, shelf.on(tmp_path, MADE))
    assert "film" not in scene and scene["score"]["nodes"] and service.prompts == []
    assert not list(tmp_path.rglob("*"))


def test_a_made_scene_plays(tmp_path, service, monkeypatch, ctx_factory):
    monkeypatch.setattr(films, "SIZE", (320, 180))
    doc, said = board()
    ctx = ctx_factory(**MADE)
    drawn.scenes_of(doc, said, {}, MADE, FIRST, True, films.Pictures(ctx))
    asked = len(service.prompts)
    assert asked == 3
    shelf = films.Films()
    (first,) = drawn.scenes_of(doc, said, {}, MADE, FIRST, True, shelf.on(ctx.take, MADE))
    assert "film" not in first  # the icons play until it is painted
    settled(shelf)
    assert shelf.done == 1
    (scene,) = drawn.scenes_of(doc, said, {}, MADE, FIRST, True, shelf.on(ctx.take, MADE))
    film = scene["film"]
    clip = ctx.take / "_rushes" / LOOK_DIR / film["key"] / "light" / "000.mp4"
    assert count_frames(clip) == round(film["dur"] * 30) and 0 <= film["at"] - scene["at"] < 1.0
    assert len(service.prompts) == asked
    ink = Style({**MADE, "scenes.style": "ink"})
    (other,) = drawn.scenes_of(doc, said, {}, ink, FIRST, True, shelf.on(ctx.take, ink))
    assert "film" not in other and set(LOOKS) == {"paper", "ink"} and P.folder(ctx.take).is_dir()
