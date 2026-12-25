import copy

from rushes.storyboard import drawn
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
