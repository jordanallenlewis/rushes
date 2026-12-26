"""rushes serve: the words and the frame of one thumbnail, changed in Outputs (rushes.serve.thumbnails, #1075)."""

import json

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from rushes.serve import pickup
from rushes.serve.thumbnails import changed

from .test_serve_api import AUTH
from .test_serve_pickup import Box, root  # noqa: F401 - the take these tests change
from .test_thumbs import ffmpeg_only

URL = "/api/takes/take1/thumbnails"


def _box(root, plan) -> Box:  # noqa: ANN001, F811
    box = Box(root, plan)
    box.finish("thumbnails", "render")
    return box


def _post(box: Box, **body):  # noqa: ANN003, ANN202
    r = box.c.post(URL, json=body, headers=AUTH)
    box.until(lambda: box.c.app.state.runs.live_for_take("take1") is None)
    return r


def test_one_thumbnail_is_changed_and_the_others_keep_theirs(root):  # noqa: F811
    box = _box(root, [[]] * 4)
    r = _post(box, candidate=2, text="  why ice   melts ")
    assert r.status_code == 202 and r.json()["data"]["run"]["take"] == "take1"
    assert box.edits()["thumbnail"] == {"candidates": [{"candidate": 2, "text": "why ice melts"}]}
    assert _post(box, candidate=1, frame=12.3456).status_code == 202
    assert _post(box, candidate=2, frame=3).status_code == 202
    first, second = box.edits()["thumbnail"]["candidates"]
    assert first == {"candidate": 1, "frame": 12.346}
    assert second == {"candidate": 2, "text": "why ice melts", "frame": 3.0}
    assert _post(box, candidate=2, text=None).status_code == 202
    assert box.edits()["thumbnail"]["candidates"] == [first, {"candidate": 2, "frame": 3.0}]
    for argv in box.starts():
        assert argv[argv.index("--only") + 1] == "thumbnails" and "--force" not in argv


def test_the_same_again_starts_nothing(root):  # noqa: F811
    box = _box(root, [[]])
    _post(box, candidate=1, text="SNOW FELL")
    r = _post(box, candidate=1, text="SNOW FELL")
    assert r.status_code == 200 and r.json()["data"] == {
        "say": "Changed the words of thumbnail 1", "changed": False, "run": None, "waiting": None,
    }  # fmt: skip
    assert len(box.starts()) == 1


def test_a_change_is_one_step_in_the_history(root):  # noqa: F811
    box = _box(root, [[]])
    _post(box, candidate=3, text="SNOW FELL", frame=4)
    changes = box.c.get("/api/takes/take1/edits").json()["data"]["changes"]
    assert [row["say"] for row in changes] == ["Changed the words and the picture of thumbnail 3"]
    assert box.c.post("/api/takes/take1/edits", json={"action": "undo"}, headers=AUTH).status_code == 200
    assert "thumbnail" not in box.edits()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"candidate": 1},
        {"candidate": 0, "text": "A"},
        {"candidate": True, "text": "A"},
        {"candidate": 1, "text": 5},
        {"candidate": 1, "text": "A" * 81},
        {"candidate": 1, "frame": -1},
        {"candidate": 1, "frame": "now"},
        {"candidate": 1, "frame": True},
        {"candidate": 1, "text": "A", "more": 1},
    ],
)
def test_anything_else_is_refused_and_writes_nothing(root, body):  # noqa: F811
    box = _box(root, [])
    before = box.edits()
    assert box.c.post(URL, json=body, headers=AUTH).status_code == 400
    assert box.edits() == before and box.starts() == []


def _recorded(box: Box, tmp_path) -> None:  # noqa: ANN001
    """The run knows its recording (4 s long) and has made two thumbnails."""
    import subprocess

    from rushes.artifacts import write_artifact

    film = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=4", "-pix_fmt", "yuv420p"]
    subprocess.run([*film, str(box.take / "take.mp4")], check=True)
    run = box.take / "_rushes" / "talking-head"
    ingest = {"main": str(box.take / "take.mp4"), "cam": None, "audio_file": None, "duration": 4.0, "width": 320, "height": 180}
    more = {"fps": 10.0, "codec": "h264", "rotation": 0, "audio_streams": 0, "offsets": {}, "warnings": []}
    write_artifact(run / "work" / "ingest.json", "ingest", ingest | more)
    items = [{"file": f"thumbnail_{n}.jpg"} for n in (1, 2)]
    (run / "out").mkdir(exist_ok=True)
    (run / "out" / "thumbnails.json").write_text(json.dumps({"items": items}))


@ffmpeg_only
def test_what_cannot_be_made_is_refused_before_it_is_saved(root, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr("rushes.fonts._candidates", lambda *_a: ())
    box = _box(root, [[]])
    _recorded(box, tmp_path)
    before = box.edits()
    for body, said in (
        ({"candidate": 1, "frame": 5999}, "ends at 0:04.0"),
        ({"candidate": 1, "text": "Why 氷 melts"}, "氷"),
        ({"candidate": 1, "text": "mail me@example.org"}, "private"),
        ({"candidate": 1, "text": "\u200b"}, "no letter"),
        ({"candidate": 3, "text": "Ice melts"}, "2 thumbnails"),
    ):
        r = box.c.post(URL, json=body, headers=AUTH)
        assert r.status_code == 400 and said in r.json()["error"]["message"], r.text
    assert box.edits() == before and box.starts() == []
    assert _post(box, candidate=2, text="Почему тает лёд?", frame=4).status_code == 202
    assert box.edits()["thumbnail"]["candidates"] == [{"candidate": 2, "text": "Почему тает лёд?", "frame": 4.0}]


def test_while_a_run_works_the_change_waits_for_it(root):  # noqa: F811
    box = Box(root, [["render"], []])
    box.start()
    r = box.c.post(URL, json={"candidate": 1, "text": "SNOW FELL"}, headers=AUTH)
    assert r.status_code == 202 and r.json()["data"]["waiting"]["say"] == "Changed the words of thumbnail 1"
    assert "thumbnail" not in box.edits()
    box.finish("render")
    box.until(lambda: len(box.starts()) == 2 and box.waiting()[0]["state"] == "applied")
    assert box.edits()["thumbnail"] == {"candidates": [{"candidate": 1, "text": "SNOW FELL"}]}


def test_a_second_change_during_the_first_never_starts_the_whole_video(root):  # noqa: F811
    box = Box(root, [["thumbnails"], []])
    assert box.c.post(URL, json={"candidate": 1, "text": "SNOW FELL"}, headers=AUTH).status_code == 202
    box.until(lambda: len(box.starts()) == 1)
    assert box.c.post(URL, json={"candidate": 2, "text": "RAIN FELL"}, headers=AUTH).json()["data"]["waiting"]
    box.finish("thumbnails")
    box.until(lambda: len(box.starts()) == 2)
    argv = box.starts()[1]
    assert argv[argv.index("--only") + 1] == "thumbnails"
    assert len(box.edits()["thumbnail"]["candidates"]) == 2


def test_a_run_of_one_step_goes_on_as_one_only_when_nothing_else_changed():
    argv = ["run", "t", "--only", "thumbnails", "--force", "--json"]
    assert pickup.go_on(argv, {"thumbnails"}) == ["run", "t", "--only", "thumbnails", "--json"]
    assert pickup.go_on(argv, {"thumbnails", "render"}) == ["run", "t", "--json"]


def test_the_single_entry_stays_under_the_changes():
    now = {"text": "ALL OF THEM", "frame": 2.0}
    got = changed(now, {"candidate": 2, "text": "ONLY THIS ONE"})
    assert got == {**now, "candidates": [{"candidate": 2, "text": "ONLY THIS ONE"}]}
    assert changed(got, {"candidate": 2, "text": None}) == now


def _designed(box: Box) -> None:
    """The run has made two thumbnails from ideas, and an older one without."""
    run = box.take / "_rushes" / "talking-head"
    (run / "out").mkdir(exist_ok=True)
    items = [{"file": f"thumbnail_{n}.jpg", "design": {"format": "statement"}} for n in (1, 2)] + [{"file": "thumbnail_3.jpg"}]
    doc = {"items": items, "ideas": [{"id": "i1"}, {"id": "i4"}], "layouts": [{"id": "statement"}, {"id": "number"}]}
    doc["formats"] = {"chart": {"fits": False, "why": "no numbers are said that make a line"}}
    (run / "out" / "thumbnails.json").write_text(json.dumps(doc))


def test_a_layout_and_an_idea_can_be_chosen(root):  # noqa: F811
    box = _box(root, [[]] * 4)
    _designed(box)
    assert _post(box, candidate=1, text="WHY ICE MELTS", frame=2).status_code == 202
    assert _post(box, candidate=2, format="number").status_code == 202
    first, second = box.edits()["thumbnail"]["candidates"]
    assert second == {"candidate": 2, "format": "number"}
    _designed(box)
    assert _post(box, candidate=2, idea="i4").status_code == 202
    assert box.edits()["thumbnail"]["candidates"] == [first, {"candidate": 2, "idea": "i4"}], "an idea brings its own layout"
    _designed(box)
    assert _post(box, candidate=1, idea="i1").status_code == 202
    assert box.edits()["thumbnail"]["candidates"][0] == {"candidate": 1, "frame": 2.0, "idea": "i1"}, "and its own words"


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"candidate": 1, "format": "poster"}, "The layout is one of"),
        ({"candidate": 1, "idea": "../i1"}, "The idea is one of"),
        ({"candidate": 1, "format": "chart"}, "no numbers are said that make a line"),
        ({"candidate": 1, "format": "before_after"}, "does not fit this video"),
        ({"candidate": 1, "idea": "i9"}, "not one of this video"),
        ({"candidate": 3, "format": "number"}, ""),
    ],
)
def test_a_layout_or_an_idea_that_cannot_be_is_refused(root, body, said):  # noqa: F811
    box = _box(root, [])
    _designed(box)
    before = box.edits()
    r = box.c.post(URL, json=body, headers=AUTH)
    assert r.status_code == 400 and said in r.text
    assert box.edits() == before and box.starts() == []
