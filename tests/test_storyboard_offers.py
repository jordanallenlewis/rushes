"""Pictures of the style and new files that a storyboard could show and does not, and every picture of a part (#1088)."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")

from rushes import edit_log
from rushes.contract import RushesError
from rushes.profiles import load
from rushes.serve.storyboard import Boards
from rushes.serve.storyboard import view as page
from rushes.storyboard import approve, offers, steer
from rushes.storyboard.propose import phrases_in

from .test_serve_storyboard import A, B, C, D, take  # noqa: F401 - the fixture

BASE = load("talking-head")


class Style:
    """The built-in profile with footage of its own."""

    def __init__(self, folder, inserts, **more):
        self.own = {"broll.enabled": True, "broll.inserts": inserts, "broll.library": str(folder), **more}

    def __getattr__(self, name):
        return getattr(BASE, name)

    def get(self, key, default=None):
        return self.own.get(key, BASE.get(key, default))

    def section(self, name):
        return BASE.section(name) | {k.partition(".")[2]: v for k, v in self.own.items() if k.startswith(f"{name}.")}


@pytest.fixture
def it(take, tmp_path, monkeypatch):  # noqa: F811
    run, folder = take / "_rushes" / "talking-head", tmp_path / "style"
    folder.mkdir()
    for name in ("wall.mp4", "map.mp4", "boat.mp4"):
        (folder / name).write_bytes(name.encode())
    monkeypatch.setattr(Boards, "_seconds", lambda self, p: 9.0)
    monkeypatch.setattr(Boards, "prepare", lambda self, *a: None)
    path = run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["beats"][2]["seen"]["otherwise"] = {"kind": "speaker"}  # as every board made by Rushes has it
    doc["made"] |= {"files": ["harbour.mov"], "clips": ["wall.mp4", "map.mp4", "boat.mp4"], "style": {"broll.inserts": {}}}
    path.write_text(json.dumps(doc))
    me = SimpleNamespace(take=take, run=run, prof=Style(folder, {}), folder=folder)

    def shown():
        monkeypatch.setattr("rushes.serve.storyboard._profile", lambda *a: me.prof)
        return page(Boards(), take, run, "talking-head", [], None, None, "")

    me.style = lambda **inserts: setattr(me, "prof", Style(folder, inserts))
    me.do = lambda *changes: steer.change(take, run, me.prof, list(changes))
    me.page = shown
    me.pictures = lambda key: offers.pictures(next(b for b in shown()["board"]["beats"] if b["id"] == key))
    return me


BOAT = {"file": "boat.mp4", "phrases": ["the boat"], "max_s": 2.0}
WALL = {"file": "wall.mp4", "phrases": ["tied it"], "max_s": 1.0}


def test_a_picture_added_after_the_approval_is_named(it, monkeypatch):
    approve.approve(it.take, it.run, "talking-head")
    before = (it.run / approve.FILE).read_bytes()
    assert it.page()["offers"] == []
    it.style(boat=BOAT, wall=WALL, nobody={"file": "map.mp4", "phrases": ["a volcano"]})
    got = it.page()
    assert [(o["file"], o["part"], o["word"], o["hold"], o["of"]) for o in got["offers"]] == [
        ("boat.mp4", A, "The boat", 2.0, "style"), ("wall.mp4", B, "tied it", 1.0, "style"),
    ]  # fmt: skip
    assert got["approval"]["state"] == "approved" and (it.run / approve.FILE).read_bytes() == before

    # the run follows the approval and says what that leaves out
    told = []
    events = SimpleNamespace(notice=lambda kind, message, fix="": told.append(message))
    ctx = SimpleNamespace(take=it.take, profile=it.prof, events=events)
    gate = SimpleNamespace(run=it.run, left_out=[])
    approve.Gate._name_left_out(gate, ctx)
    assert [(r["file"], r["part"]) for r in gate.left_out] == [("boat.mp4", 1), ("wall.mp4", 2)]
    assert "2 pictures of your style are not in the approved storyboard: boat.mp4 (part 1), wall.mp4 (part 2)" in told[0]


def test_the_report_of_a_run_names_them(tmp_path, monkeypatch):
    from rushes import job_report

    kept = {}
    (tmp_path / "qa.json").write_text("{}")
    monkeypatch.setattr(job_report, "attempts", lambda ctx: [])
    monkeypatch.setattr(job_report, "read_artifact", lambda *a: {"info": {"storyboard_left_out": ["old"]}, "gates": {}})
    monkeypatch.setattr(job_report, "write_artifact", lambda path, kind, doc: kept.update(doc))
    ctx = SimpleNamespace(o=lambda n: tmp_path / n, p=lambda k: None, _shared={"storyboard": SimpleNamespace(left_out=["new"])})
    job_report.finish_report(ctx)
    assert kept["info"]["storyboard_left_out"] == ["new"]
    ctx._shared = {}
    job_report.finish_report(ctx)
    assert "storyboard_left_out" not in kept["info"]


def test_an_offer_is_taken_or_left(it):
    it.style(boat=BOAT, wall=WALL)
    boat, wall = it.page()["offers"]
    it.do({"do": "take_offer", "offer": boat["id"]})
    assert [(p["file"], p["hold"]) for p in it.pictures(A)] == [("boat.mp4", 2.0)]
    assert [o["file"] for o in it.page()["offers"]] == ["wall.mp4"]
    it.do({"do": "leave_offer", "offer": wall["id"]})
    got = it.page()
    assert got["offers"] == [] and got["board"]["beats"][1]["seen"]["kind"] == "missing"
    assert edit_log.snapshot(it.take)[f"offers/{wall['id']}"] == {"left": True}
    it.style(boat=BOAT, wall={**WALL, "max_s": 1.4})  # the style says something else about it
    assert [o["file"] for o in it.page()["offers"]] == ["wall.mp4"]
    with pytest.raises(RushesError, match="no offer"):
        it.do({"do": "take_offer", "offer": "nobody"})


def test_an_offer_can_be_one_frame_short_of_half_a_second(it):
    it.style(boat=BOAT | {"max_s": 0.48})
    (offer,) = it.page()["offers"]
    assert offer["seconds"] == 0.48 and offer["set"]


def test_offer_too_short_for_the_output_rate_cannot_be_taken(it):
    it.style(boat=BOAT | {"max_s": 0.47})
    it.prof.own["render.fps"] = 60
    (offer,) = it.page()["offers"]
    assert not offer["set"]
    with pytest.raises(RushesError, match="no time"):
        it.do({"do": "take_offer", "offer": offer["id"]})
    assert not it.pictures(A)


def test_what_was_taken_off_by_hand_is_not_offered(it):
    path = it.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["made"]["style"]["broll.inserts"] = {"boat": BOAT}
    pic = {"kind": "clip", "file": "boat.mp4", "from": 0.0, "hold": 2.0, "start": {"word": "The boat", "t": 2.0}}
    doc["beats"][0]["seen"] = {**pic, "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc))
    it.style(boat=BOAT)
    assert it.page()["offers"] == []
    it.do({"do": "no_picture", "part": 1})
    assert it.page()["offers"] == []


def test_a_picture_that_was_replaced_moved_or_made_longer_is_offered(it):
    path = it.run / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["made"]["style"]["broll.inserts"] = {"boat": BOAT}
    pic = {"kind": "clip", "file": "boat.mp4", "from": 0.0, "hold": 2.0, "start": {"word": "The boat", "t": 2.0}}
    doc["beats"][0]["seen"] = {**pic, "otherwise": {"kind": "speaker"}}
    path.write_text(json.dumps(doc))
    it.style(boat={**BOAT, "max_s": 3.0})
    (longer,) = it.page()["offers"]
    assert (longer["file"], longer["hold"], longer["instead"]) == ("boat.mp4", 3.0, "")
    it.style(boat={**BOAT, "file": "map.mp4"})
    (other,) = it.page()["offers"]
    assert (other["file"], other["instead"]) == ("map.mp4", "boat.mp4")
    it.style(boat={**BOAT, "phrases": ["tied it"]})
    (moved,) = it.page()["offers"]
    assert moved["part"] == B
    it.do({"do": "take_offer", "offer": moved["id"]})
    assert it.pictures(A) == [] and [p["file"] for p in it.pictures(B)] == ["boat.mp4"] and it.page()["offers"] == []


def test_new_files_are_offered_without_a_new_storyboard(it):
    rev = it.page()["rev"]
    (it.take / "iron-ring.png").write_bytes(b"x")
    (it.take / "harbour_02.mp4").write_bytes(b"y")
    (it.folder / "gulls.mp4").write_bytes(b"z")
    got = it.page()
    rows = {o["file"]: o for o in got["offers"]}
    assert got["rev"] == rev and set(rows) == {"iron-ring.png", "harbour_02.mp4", "gulls.mp4"}
    assert rows["harbour_02.mp4"]["part"] == A and rows["harbour_02.mp4"]["word"] == "harbour"  # somebody says its name
    assert rows["gulls.mp4"]["part"] is None and rows["iron-ring.png"]["kind"] == "still"
    it.do({"do": "take_offer", "offer": rows["gulls.mp4"]["id"], "part": 1})
    assert [p["file"] for p in it.pictures(A)] == ["gulls.mp4"]
    doc = json.loads((path := it.run / "work/storyboard/proposal.json").read_text())
    del doc["made"]["files"]  # from before this was kept: nobody knows what is new
    path.write_text(json.dumps(doc))
    assert "iron-ring.png" not in {o["file"] for o in it.page()["offers"]}


def test_every_picture_of_a_part_can_be_changed(it):
    it.do({"do": "picture", "part": 1, "file": "boat.mp4", "seconds": 0.8})
    it.do({"do": "picture", "part": 1, "file": "wall.mp4", "word": "under", "seconds": 0.6, "also": True})
    it.do({"do": "picture", "part": 1, "file": "map.mp4", "word": "eleven", "also": True})
    assert [p["file"] for p in it.pictures(A)] == ["boat.mp4", "wall.mp4", "map.mp4"]
    first, second, third = it.pictures(A)
    it.do({"do": "picture", "part": 1, "which": 2, "file": "harbour.mov"})
    assert it.pictures(A)[0] == first and it.pictures(A)[2] == third
    assert it.pictures(A)[1]["file"] == "harbour.mov" and it.pictures(A)[1]["start"] == second["start"]
    it.do({"do": "picture", "part": 1, "which": 2, "seconds": 0.9})
    assert it.pictures(A)[1]["hold"] == 0.9
    it.do({"do": "picture", "part": 1, "which": 2, "word": "harbour"})
    assert it.pictures(A)[1]["start"]["word"] == "harbour" and it.pictures(A)[1]["hold"] == 0.9
    it.do({"do": "no_picture", "part": 1, "which": 2})
    assert it.pictures(A) == [first, third]
    with pytest.raises(RushesError, match="has 2 pictures"):
        it.do({"do": "no_picture", "part": 1, "which": 3})
    with pytest.raises(RushesError, match="same word"):
        it.do({"do": "picture", "part": 1, "file": "wall.mp4", "word": "eleven", "also": True})
    # what is approved asks the picture step for each of them
    approved = approve.approve(it.take, it.run, "talking-head")
    assert [s["file"] for s in (approved["parts"][0]["seen"], *approved["parts"][0]["seen"]["more"])] == ["boat.mp4", "map.mp4"]


@pytest.mark.parametrize("bad", [
    {"more": [{"kind": "filmed"}]}, {"more": "x"}, {"more": [{"kind": "clip", "file": "../x.mp4", "from": 0, "hold": 1}]},
    {"more": [{"kind": "clip", "file": "x.mp4", "from": 0, "hold": 1, "more": []}]},
])  # fmt: skip
def test_further_pictures_are_checked_like_the_first(bad):
    good = {"kind": "clip", "file": "a.mp4", "from": 0, "hold": 1}
    edit_log._check_value("beats/x/seen", {"seen": {**good, "more": [{**good, "start": {"word": "a", "t": 1}}]}})
    with pytest.raises(RushesError, match="Invalid value"):
        edit_log._check_value("beats/x/seen", {"seen": {**good, **bad}})


def test_phrases_are_found_as_they_are_said():
    words = "The heatwaves came, then more heat waves.".split()
    assert list(phrases_in(words, ["heat waves"])) == [(1, "heatwaves"), (5, "heat waves")]


def test_a_clip_that_came_later_gets_its_light_copy_once(take, monkeypatch):  # noqa: F811
    from rushes.storyboard import read

    looked = []
    monkeypatch.setattr(read, "look_at_file", lambda p, *a: looked.append(p.name) or {"kind": "still"})
    monkeypatch.setattr("threading.Thread.start", lambda self: self.run())
    boards, run = Boards(), take / "_rushes" / "talking-head"
    (take / "new.png").write_bytes(b"x")
    for _ in range(3):
        boards.prepare(take, run, None, {"new.png", "gone.mp4", "harbour.mov"}, {"harbour.mov": {}})
    assert looked == ["new.png"]
    (take / "gone.mp4").write_bytes(b"x")  # it arrived
    boards.prepare(take, run, None, {"new.png", "gone.mp4"}, {})
    assert looked == ["new.png", "gone.mp4"]


def test_plain_words():
    text = Path(offers.__file__).read_text(encoding="utf-8")
    assert not re.search(r"\bbeat\b", " ".join(re.findall(r'f"([^"]*)"', text.split("def say")[1])))
    assert offers.say([{"file": "a.mp4", "part": 2}]).startswith("1 picture of your style is not in")
