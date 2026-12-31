"""What a step cannot make by its own rule is one question, answered once (#1326)."""

import json
import shutil
import subprocess

import pytest

from rushes import origin
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.pipeline import load_stages, load_state, run_stage
from rushes.serve import storyboard as page
from rushes.stages import graphics
from rushes.storyboard import approve, bind, pins

from .conftest import has_ffmpeg
from .test_approved_drawing import _approve, take  # noqa: F401
from .test_approved_media import clip30  # noqa: F401
from .test_graphics import fake_graphics  # noqa: F401
from .test_storyboard_approve import PROF, approve_cli, board, edit, go
from .test_storyboard_bind import part

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
NO_ROOM = 'Part 1: the card "{}" has no room beside the face, the captions and the other pictures.'


@pytest.fixture
def two_cards(take, fake_graphics, monkeypatch):  # noqa: F811
    """A card without room between two that have some, one of them after it."""
    cards = [{"kind": "callout", "text": word, "t": t} for t, word in ((3.0, "Lake"), (10.0, "Back"), (20.0, "Harbour"))]
    _approve(take, [part(1, 0, 30, cards=cards)])
    place, full = graphics.place, {"Back"}
    monkeypatch.setattr(graphics, "place", lambda c, *a: None if c["params"]["title"] in full else place(c, *a))
    take.profile.values["review.storyboard"] = "ask"
    return take, full


def after(ctx, step="graphics", again=False):
    """The run comes to ``step`` once more (``again``: and makes it anew): what its gate says."""
    ctx._shared.pop("storyboard", None)
    gate = approve.Gate(ctx, "ask")
    assert run_stage(ctx, load_stages()[step], force=again), load_state(ctx)["stages"][step].get("error")
    return gate.after(ctx, step)


def say_yes(ctx):
    doc = approve.load(ctx.outdir)
    for u in doc["unsupported"]:
        u["accepted"] = True
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", doc)


def test_a_card_without_room_is_one_question_answered_once(two_cards):
    ctx, full = two_cards
    err = after(ctx)
    assert err.message == NO_ROOM.format("Back") + " Continue without it?"
    assert "approve" in err.fix and type(err) is not approve.MissingItem
    assert [c["params"]["title"] for c in read_artifact(ctx.w("graphics.json"), "graphics")["cues"]] == ["Lake", "Harbour"]
    assert after(ctx).message == err.message, "asked again until it is answered"
    say_yes(ctx)
    assert after(ctx) is None and after(ctx) is None
    full.add("Lake")  # another one is another question, and names only what is open
    assert after(ctx, again=True).message == NO_ROOM.format("Lake") + " Continue without it?"


def test_all_items_of_a_step_are_asked_about_together(two_cards):
    ctx, full = two_cards
    full.add("Lake")
    assert after(ctx).message == f"{NO_ROOM.format('Lake')} {NO_ROOM.format('Back')} Continue without them?"


def test_another_reason_is_another_question(two_cards, monkeypatch):
    ctx, _ = two_cards
    after(ctx)
    say_yes(ctx)
    monkeypatch.setattr(graphics, "NO_PLACE", "it is wider than the picture")
    assert "is wider than the picture" in after(ctx, again=True).message


def test_a_storyboard_nobody_approved_never_waits(two_cards):
    ctx, _ = two_cards
    doc = approve.load(ctx.outdir) | {"by": "profile"}
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", doc)
    said = []
    ctx.events.notice = lambda level, text, **_: said.append(text)
    assert after(ctx) is None
    assert said == [f"The video goes on without it. {NO_ROOM.format('Back')}"]


def test_a_failed_tool_is_never_a_question(two_cards, fake_graphics, monkeypatch):  # noqa: F811
    from rushes.engines.ports import EngineError

    ctx, full = two_cards
    full.clear()

    def fails(*_a):
        raise EngineError("failed", "The drawing stopped.")

    monkeypatch.setattr(fake_graphics, "run", fails)
    err = after(ctx)
    assert isinstance(err, approve.MissingItem) and "Continue without" not in err.message
    assert not approve.load(ctx.outdir)["unsupported"]


@pytest.fixture
def no_room(sample_run, capsys, fake_graphics, monkeypatch):  # noqa: F811
    """The sample take with a card without room on its longest part."""
    board(sample_run, capsys)
    path = sample_run.out / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    own = max(doc["beats"], key=lambda b: b["at"]["t1"] - b["at"]["t0"])
    own["cards"] = [{"kind": "callout", "text": "Back", "t": own["at"]["t0"] + 0.5}]
    path.write_text(json.dumps(doc))
    place = graphics.place
    monkeypatch.setattr(graphics, "place", lambda c, *a: None if c["params"].get("title") == "Back" else place(c, *a))
    return sample_run, doc, own["id"]


def test_a_yes_stays_when_something_else_about_the_part_changes(no_room, capsys):
    run, doc, own = no_room
    until = ("--to", "graphics")
    assert approve_cli(run) == 0
    rc, out = go(run, capsys, *until)
    assert rc != 0 and 'the card "Back" has no room' in out["error"]["message"]
    ranks = [b["rank"] for b in doc["beats"]]
    last = max(ranks) + ("z" if isinstance(ranks[0], str) else 1)
    for n, (entry, to) in enumerate((
        ("title", "Another title"), (f"beats/{own}/camera", {"camera": "push-in"}), (f"order/{own}", {"rank": last}),
    )):  # fmt: skip
        assert approve_cli(run) == 0
        rc, out = go(run, capsys, *until)
        assert rc == 0, (n, out.get("error"))
        edit(run, entry, to, f"c{n}")
    assert approve_cli(run) == 0
    rc, out = go(run, capsys, *until)
    assert rc == 0, out.get("error")


def test_what_an_answer_is_about():
    cards = [{"kind": "callout", "text": "Lake", "t": 1.0}]
    choice = {"id": "graphics/cinetic", "name": "Cinetic", "t": 1.0, "anchors": []}
    one = part(1, 0, 9, cards=cards, plugin=choice)
    names = {"title": "A film", "music": None, "spelling": [], "chapters": []}
    of = lambda p, **more: approve._versions({**names, **more, "parts": [p]})  # noqa: E731
    was = of(one)
    keys = {k.split("/")[-1].split(":")[0]: k for k in bind.items({**names, "parts": [one]})["graphics"]} | {
        "words": f"{one['id']}/words", "fit": one["id"], "title": "title"}  # fmt: skip
    differs = lambda now: {n for n, k in keys.items() if now.get(k) != was[k]}  # noqa: E731
    assert differs(of({**one, "camera": {"kind": "push-in"}, "rank": 9.0, "join": "dissolve", "rev": "other"})) == set()
    assert differs(of({**one, "cards": [{**cards[0], "text": "Sea"}]})) == {"card"}
    assert differs(of({**one, "plugin": {**choice, "t": 2.0}})) == {"plugin", "fit"}
    assert differs(of({**one, "trims": [[2.0, 3.0]]})) == {"words", "fit"}
    assert differs(of(one, title="Another")) == {"title"}


def test_what_an_automatic_run_left_out_is_no_yes_of_the_person(no_room, capsys):
    run, _, _ = no_room
    until = ("--to", "graphics")
    rc, out = go(run, capsys, *until, ask="auto")
    assert rc == 0, out.get("error")
    doc = approve.load(run.out)
    assert doc["by"] == "profile" and [u["accepted"] for u in doc["unsupported"]] == [True]

    def shown():
        with origin.acting(origin.PERSON):
            return page.view(page.Boards(), run.take, run.out, PROF, [], None, None, "")["approval"]

    with origin.acting(origin.PERSON):
        page.decide(run.take, run.out, PROF, {"seen": shown()["seen"]})
    now = shown()
    assert now["by"] == "person" and now["state"] == "changed" and 'the card "Back" has no room' in now["question"]
    rc, out = go(run, capsys, *until)
    assert rc != 0 and out["error"]["message"] == now["question"]
    assert approve_cli(run) == 0
    assert shown()["state"] == "approved"
    rc, out = go(run, capsys, *until)
    assert rc == 0, out.get("error")


def test_the_yes_of_an_agent_is_no_yes_of_the_person(no_room, capsys):
    run, _, _ = no_room
    until = ("--to", "graphics")
    assert approve_cli(run) == 0
    assert go(run, capsys, *until)[0] != 0
    assert approve_cli(run) == 0
    doc = approve.load(run.out)
    assert [u["accepted"] for u in doc["unsupported"]] == [True]
    write_artifact(run.out / approve.FILE, "storyboard_approved", doc | {"by": origin.AGENT})
    edit(run, "title", "Another title", "later")
    with origin.acting(origin.PERSON):
        for state in ("changed", "approved"):
            shown = page.view(page.Boards(), run.take, run.out, PROF, [], None, None, "")["approval"]
            page.decide(run.take, run.out, PROF, {"seen": shown["seen"]})
            now = page.view(page.Boards(), run.take, run.out, PROF, [], None, None, "")["approval"]
            assert now["by"] == "person" and now["state"] == state
            assert ('the card "Back" has no room' in now.get("question", "")) == (state == "changed")


def test_a_question_asked_while_the_person_approves_stays_open(no_room, capsys, monkeypatch):
    """A step asks between the look and the click: nobody saw the question, so the click does not answer it."""
    run, _, _ = no_room
    until = ("--to", "graphics")
    assert approve_cli(run) == 0
    assert go(run, capsys, *until)[0] != 0
    asked = approve.load(run.out)
    write_artifact(run.out / approve.FILE, "storyboard_approved", asked | {"unsupported": []})

    class Asks:
        """The approval's lock, just after a step held it to ask."""

        def __enter__(self):
            write_artifact(run.out / approve.FILE, "storyboard_approved", asked)

        def __exit__(self, *_):
            pass

    with origin.acting(origin.PERSON):
        seen = page.view(page.Boards(), run.take, run.out, PROF, [], None, None, "")["approval"]["seen"]
        with monkeypatch.context() as m:
            m.setattr(approve, "_LOCK", Asks())
            with pytest.raises(RushesError, match="changed since you looked"):
                page.decide(run.take, run.out, PROF, {"seen": seen})
    assert [u["accepted"] for u in approve.load(run.out)["unsupported"]] == [False]


@pytest.mark.parametrize("place", ["studio", "command line"])
def test_the_thumbnail_of_another_clip_is_asked_about_and_yes_holds(sample_run, capsys, place):
    """The run stops with one question, the page and an agent show the same one, and after the yes it ends for good."""
    run = sample_run
    shutil.copyfile(run.take / "take.mp4", run.take / "boat.mp4")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", run.take / "take.mp4", "-t", "3", "-an", "-crf", "40", run.take / "boat.mp4"],
        check=True,
    )
    board(run, capsys)
    path = run.out / "work/storyboard/proposal.json"
    doc = json.loads(path.read_text())
    doc["thumbnail"] = {"shot": 1, "file": "boat.mp4", "time": 1.0, "idea": "The boat, big"}
    path.write_text(json.dumps(doc))
    assert approve_cli(run) == 0
    rc, out = go(run, capsys)
    asked = out["error"]["message"]
    assert rc != 0 and asked == (
        "The thumbnail: thumbnails are made from take.mp4, and the idea is a moment of boat.mp4. Continue without it?"
    )
    done = {n for n, s in load_state_of(run).items() if s["status"] == "done"}
    assert {"cut", "captions", "audio"} <= done, "the finished work of the others stays"
    with origin.acting(origin.PERSON):
        shown = page.view(page.Boards(), run.take, run.out, PROF, [], None, None, "")["approval"]
        assert shown["state"] == "changed" and shown["question"] == asked
        if place == "studio":
            page.decide(run.take, run.out, PROF, {"seen": shown["seen"]})
    if place == "command line":
        assert main_view(run, capsys).count(asked) == 1
        assert approve_cli(run) == 0
    for _ in range(2):
        rc, out = go(run, capsys)
        assert rc == 0, out.get("error")
    edit(run, "title", "Another title", "later")
    assert approve_cli(run) == 0
    assert [u["accepted"] for u in approve.load(run.out)["unsupported"]] == [True], "the answer stays with the thumbnail"


def load_state_of(run):
    return json.loads((run.out / "state.json").read_text())["stages"]


def main_view(run, capsys):
    from rushes.cli import main

    capsys.readouterr()
    assert main(["storyboard", "view", str(run.take), "--profile", PROF, "--out", str(run.out)]) == 0
    return capsys.readouterr().out
