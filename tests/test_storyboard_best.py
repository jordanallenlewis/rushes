"""The best storyboard so far stays: when it is made again, when no model answers, and when it is stopped half way."""

import json
import shutil

import pytest

from rushes.storyboard import best, board, promise, propose
from tests.storyboard_look import profile, spoken
from tests.test_storyboard_propose import answers, by_kind, last, story, understood  # noqa: F401


@pytest.fixture
def again(tmp_path, monkeypatch):
    """A maker for the same recordings, as often as it is asked for one."""
    monkeypatch.setattr("rushes.storyboard.read.give_roles", lambda rows: None)
    monkeypatch.setattr(propose, "library", lambda ctx: [])

    def make(look=None, **values):
        look, told = look or spoken(), []
        m = propose.Maker(tmp_path, profile(**values), tmp_path / "run", lambda kind, **d: told.append((kind, d)), 1)

        def read(on_words=None):
            m.reader.rows = look["files"]
            on_words()
            m.reader.seconds["read"] = 1.0
            return {"files": look["files"], "seconds": {}}

        m.reader.read = read
        return m, told

    return make


def on_disk(m):
    return json.loads((m.dir / "proposal.json").read_text())


def test_a_restart_without_a_model_keeps_the_better_board(again, monkeypatch):
    """The rules sketch took the place of a finished storyboard as soon as it was made again."""
    m, _ = again()
    by_kind(monkeypatch, story=understood(ending=6))
    m.make(improve=False)
    good = on_disk(m)
    assert good["made"]["by"] != "rules" and good["title"]
    m, told = again()
    answers(monkeypatch)  # the model is gone
    doc = m.make()
    assert on_disk(m)["title"] == good["title"] and on_disk(m)["beats"] == good["beats"] == doc["beats"]
    assert "no model" in doc["made"]["note"].lower()
    assert "HOW IT WAS MADE" in board.show(doc) and "No model answered this time" in board.show(doc)
    assert all(d.get("board", good)["title"] == good["title"] for k, d in told if k == "done")


def test_a_board_read_back_is_the_same_plan(tmp_path):
    st, plan = story(tmp_path, spoken())
    st.settle(plan)
    plan.title, plan.point, plan.by = "Eleven years under water", "The boat floats again.", "model"
    first = board.group(st.by_n, plan)[-1][0]
    promise.open_with(st, plan, {"first": first, "units": [first], "how": "again", "cost": 0.0})
    st.settle(plan)
    for k, g in enumerate(board.group(st.by_n, plan)):
        plan.notes[g[0]] = {"title": f"Beat {k}", "why": "The oak kept its shape."} | ({"push": True} if k == 1 else {})
    wish = {"kind": "missing", "say": "the boat on the sea bed", "hold": 2.0}
    plan.notes[plan.order[0]]["seen"] = wish
    plan.chapters = {board.group(st.by_n, plan)[1][0]: "The boat"}
    doc = json.loads(json.dumps(board.lay_out(st.look, st.units, plan, st.prof, made={"by": "m"})))
    back = best.plan_of(st, doc)
    assert back is not None
    assert json.loads(json.dumps(board.lay_out(st.look, st.units, back, st.prof, made={"by": "m"}))) == doc
    doc["beats"][0]["at"]["t1"] += 1.0  # the recordings fall into other parts now
    assert best.plan_of(st, doc) is None


def test_a_file_that_was_replaced_ends_the_old_storyboard(tmp_path):
    st, plan = story(tmp_path, spoken())
    look = st.look
    look["files"][0]["dir"] = "x/aaaa-r3"
    doc = board.lay_out(look, st.units, st.settle(plan), st.prof, made={"by": "m", "prints": best.prints(look)})
    assert best.finished(doc, look)
    look["files"][0]["dir"] = "x/bbbb-r3"
    assert not best.finished(doc, look)
    assert not best.finished(doc | {"made": {"by": "rules"}}, look) and not best.finished(None, look)


class Stopped(BaseException):
    """As a kill: nothing in between may catch it."""


@pytest.mark.parametrize("after", [1, 4, 12, 30, 45, 52])
def test_stopped_at_any_moment_the_best_version_is_there(again, monkeypatch, tmp_path, after):
    """Ended inside any question, of the ideas, of a comparison or of a round, the last whole version is on disk, and one that
    was finished before is only gone when a better one took its place."""
    from tests.test_storyboard_rounds import HARBOUR, LONG, STRONG, Model, fault, first_line, run

    monkeypatch.setattr("rushes.storyboard.rounds.means_of", lambda story: STRONG)
    mend = {"change": "It begins on the crane", "point": "The boat floats again.", "runs": run((9, 9), (2, 8), (10, 10))}
    model, asked, written = Model(likes=HARBOUR, finds=[[fault(1, "sister")]], **{"rework mend": mend}), [], []

    def made(stop=None):
        m, _ = again(spoken(LONG), **{"retakes.enabled": False})
        real = m.write
        monkeypatch.setattr(m, "write", lambda doc: written.append(json.loads(json.dumps(real(doc)))) or doc)

        def reply(req):
            asked.append(req["label"])
            if stop and len(asked) > stop:
                raise Stopped
            return model(req)

        answers(monkeypatch, *[reply] * 600)
        m.make()
        return m

    with pytest.raises(Stopped):
        made(after)
    folder = tmp_path / "run/work/storyboard"
    assert best.there(folder)["beats"] == written[-1]["beats"]
    done = best.there(made().dir)
    assert first_line(done).startswith("Nobody in the harbour")
    asked.clear()
    with pytest.raises(Stopped):
        made(after)
    assert first_line(best.there(folder)).startswith("Nobody in the harbour")


def test_a_version_is_another_video_and_says_what_is_different(again, monkeypatch):
    m, _ = again()
    by_kind(monkeypatch, story=understood(ending=6))
    one = m.make(improve=False)
    first = best.versions(m.dir)
    assert [v["say"] for v in first] == ["The first version"]
    wished = json.loads(json.dumps(one))
    seen = wished["beats"][0]["seen"]
    wished["beats"][0]["seen"] = {"kind": "missing", "say": "the boat on the sea bed", "hold": 2.0, "until_then": seen}
    m.write(wished)  # nobody who watches it sees a difference: it takes the place of the last one
    assert [v["say"] for v in best.versions(m.dir)] == ["The first version"] and best.versions(m.dir)[0]["rev"] != first[0]["rev"]
    other = json.loads(json.dumps(one)) | {"title": "The oak"}
    other["beats"][0]["seen"] = {"kind": "clip", "file": "boat.mp4", "from": 0.0, "hold": 2.0, "otherwise": seen}
    m.write(other)
    assert best.versions(m.dir)[0]["say"] == "Another title, other pictures"


def test_another_version_of_rushes_left_one_that_can_be_opened_again(again, monkeypatch):
    """A project from before there was a list of versions, and one that was stopped between two files."""
    m, _ = again()
    by_kind(monkeypatch, story=understood(ending=6))
    m.make(improve=False)
    (m.dir / best.FILE).unlink()
    shutil.rmtree(m.dir / best.FOLDER)
    old = best.rev(best.there(m.dir))
    m.write(best.there(m.dir) | {"title": "The oak"})
    assert [v["say"] for v in best.versions(m.dir)] == ["Another title", "From before"] and best.versions(m.dir)[1]["rev"] == old


@pytest.mark.parametrize("text", ["[]", "3", "{}", '{"made": 1}', "{"])
def test_a_file_that_is_no_storyboard_is_as_good_as_none(tmp_path, text):
    (tmp_path / "proposal.json").write_text(text)
    assert best.there(tmp_path) is None
