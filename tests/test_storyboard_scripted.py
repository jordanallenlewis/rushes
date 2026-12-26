"""The storyboard of a script (#904): the one document, page and approval, with the lines as its parts."""

import pytest

from rushes.idea import film, script
from rushes.serve.storyboard import Boards, _first
from rushes.storyboard import approve, drawn, propose, scripted, steer
from tests.idea_help import profile

LINES = [
    {"say": "The village sleeps.", "why": "how quiet it is"},
    {"say": "On one night the baker makes 100 loaves.", "source": "the baker's own book"},
    {"say": "One window is lit, and it smells of bread.", "picture": {"kind": "find", "say": "a lit window at night"}},
    {"say": "Then the sun comes up.", "picture": {"kind": "words"}},
]


@pytest.fixture
def project(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    prof = profile(tmp_path)

    def build(lines=LINES):
        if lines is not None:
            script.save(
                take,
                script.complete(
                    script.new("A baker at night", title="Night shift", lines=[dict(ln) for ln in lines], by="agent")
                ),
            )
        return film.board(take, take / "_rushes" / "idea", prof)["board"]

    build.take, build.prof, build.run = take, prof, take / "_rushes" / "idea"
    return build


def shown(project):
    doc, _, entries, said, _ = approve.current(project.take, project.run, "idea")
    boards = Boards()
    files = boards.files(project.take, "idea")
    return drawn.scenes_of(doc, said, entries, project.prof, _first(doc, files), True, take=project.take), doc


def test_every_line_is_a_part(project):
    doc = project()
    assert [b["heard"]["text"] for b in doc["beats"]] == [ln["say"] for ln in LINES]
    assert [b["at"]["file"] for b in doc["beats"]] == [f"line-0{n}00.mov" for n in (1, 2, 3, 4)]
    assert doc["title"] == "Night shift" and doc["made"]["by"] == "script" and "Read every line" in doc["made"]["note"]
    assert doc["left_out"] == [] and not doc["waiting"] and doc["questions"] == []
    assert (
        doc["beats"][0]["why"] == "how quiet it is"
        and doc["beats"][3]["why"] == scripted.WHY
        and "the baker's own book" in doc["beats"][1]["why"]
    )
    assert "drawing" in doc["beats"][1]["seen"]["shows"] and doc["beats"][3]["seen"]["shows"] == "The words, large"
    assert doc["beats"][2]["seen"]["kind"] == "missing" and doc["beats"][2]["seen"]["say"] == "a lit window at night"
    assert steer.view(project.take, project.run, project.prof)["parts"][2]["shot_needed"] == "a lit window at night"


def test_no_model_touches_a_script(project, monkeypatch):
    monkeypatch.setattr(propose.Story, "ask", lambda *a, **k: pytest.fail("a model was asked"))
    project()
    propose.Maker(project.take, project.prof, project.run).make(model=True)  # as `rushes storyboard make` does


def test_a_drawing_plays_over_its_line(project):
    project()
    scenes, doc = shown(project)
    assert [s["part"] for s in scenes] == [doc["beats"][1]["id"]]
    assert scenes[0]["at"] <= 0.02  # from the cut on: the drawing of the line before stood there for a moment


def test_a_picture_over_a_line_hides_its_drawing(project):
    from PIL import Image

    project()
    Image.new("RGB", (640, 360), "orange").save(project.take / "oven.png")
    film.board(project.take, project.run, project.prof)
    steer.change(project.take, project.run, project.prof, [{"do": "picture", "part": 2, "file": "oven.png"}])
    assert shown(project)[0] == []
    steer.change(project.take, project.run, project.prof, [{"do": "no_picture", "part": 2}])
    assert len(shown(project)[0]) == 1


def test_another_line_keeps_its_part_its_edits_and_its_approval(project):
    before = project()
    steer.change(project.take, project.run, project.prof, [{"do": "camera", "part": 4, "to": "push-in"}])
    approve.approve(project.take, project.run, "idea", profile=project.prof)
    old = {p["id"]: p["approved"] for p in approve.load(project.run)["parts"]}
    after = project([dict(LINES[0], say="The whole village is fast asleep, and so is the dog."), *LINES[1:]])
    same = [b["id"] for b in before["beats"][1:]]
    assert [b["id"] for b in after["beats"][1:]] == same
    doc, _, entries, said, _ = approve.current(project.take, project.run, "idea")
    state = approve.state(project.run, doc, entries, said)
    assert state["state"] == "changed" and {c["id"] for c in state["changes"]} == {before["beats"][0]["id"]}  # that part only
    approve.approve(project.take, project.run, "idea", profile=project.prof)
    assert all(p["approved"] == old[p["id"]] for p in approve.load(project.run)["parts"][1:])
    assert approve.parts_of(doc, entries, said)[3]["camera"] == {"kind": "push-in"}


def test_without_a_script_nothing_changes(project, tmp_path):
    project()
    (project.take / script.FILE).unlink()
    assert scripted.of(project.take) is None and propose.Maker(project.take, project.prof, project.run).script is None


def test_a_damaged_script_counts_as_none(project):
    project()
    (project.take / script.FILE).write_text("{")
    assert scripted.of(project.take)["title"] == "Night shift"  # the one its recordings were made from
    scripted.path(project.take).write_text("{")
    assert scripted.of(project.take) is None


def test_a_change_waits_for_its_storyboard(project):
    project()
    doc = script.load(project.take)
    script.change(doc, [{"do": "picture", "line": 2, "picture": {"kind": "words"}}])
    script.save(project.take, doc)
    assert len(shown(project)[0]) == 1  # what was approved is what is drawn
    project(None)
    assert shown(project)[0] == []


def test_the_recording_at_each_time():
    clips = [{"file": "a", "t0": 0.0, "t1": 2.0}, {"file": "b", "t0": 2.0, "t1": 4.0}]
    assert scripted.files_at([0.3, 1.99, 2.0, 9.0], clips) == ["a", "a", "b", "b"]
    assert scripted.files_at([1.0], []) == [""]
