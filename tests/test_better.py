"""The loop on the draft: code offers and applies the repairs, a model only names and compares."""

import json
from types import SimpleNamespace

import pytest

from rushes import better, edit_log, feedback, review_pack
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_copilot import take  # noqa: F401 - the fixture


@pytest.fixture
def desk(take, monkeypatch, tmp_path):  # noqa: F811
    """A project with a draft nobody renders. ``says`` answers the critic, ``votes`` the comparisons, in order."""
    folder, run, _ = take
    d = SimpleNamespace(
        folder=folder, run=run, prof=load("talking-head"), says=[], votes=[], asked=[], drawn=0, length=None, looked=[]
    )
    d.ctx = Ctx(folder, run, d.prof)
    d.faults = {}

    def ask(cfg, prompt, data, images, schema, deadline):
        d.asked.append({"prompt": prompt, "data": data, "images": images, "schema": schema})
        if "better" in schema["properties"]:
            got = d.votes.pop(0)
            return got and {"difference": "It reads better.", "better": got}
        got = d.says.pop(0) if d.says else {"matters": "nobody would notice", "repair": "none"}
        return got and {
            "weak": "The card says it again",
            "cause": "a card too many",
            "time": 1.0,
            "matters": "a viewer would notice",
            **got,
        }

    monkeypatch.setattr(better, "_ask", ask)
    monkeypatch.setattr(better.roles, "order", lambda cfg: ["local"])
    monkeypatch.setattr(
        better.draft_review, "_sampled", lambda video, rows, offset, *a: (rows, [f"{video.stem}{r['t']}" for r in rows])
    )

    def draw(at=0.0):
        d.drawn += 1
        d.looked.append(at)
        video = run / "work/draft/draft.mp4"
        video.parent.mkdir(parents=True, exist_ok=True)
        video.unlink(missing_ok=True)
        video.write_text(str(d.drawn))
        pack = review_pack.build(run, take=folder)
        data = {"pictures": [{"time": 1.0, "why": "a card", "view": "full"}], "captions": [], "cuts": [], "sound": {}}
        side = better.Side(
            video, d.length or 10.0, 0.0, 24, pack, data, ["one"], [{"time": 1.0, "kind": "picture", "reason": "twice"}]
        )
        side.faults = d.faults.get(d.drawn, [])
        return side

    def reload():
        fresh = Ctx(folder, run, d.prof)
        d.ctx.profile, d.ctx.own = fresh.profile, fresh.own

    d.draw = draw
    d.improve = lambda **kw: better.improve(d.ctx, d.prof, {"frames": True}, draw(), draw, "Keep it short", reload, **kw)
    d.card = review_pack.build(run, take=folder)["graphics"][0]["id"]
    d.edits = lambda: json.loads((folder / "edits.json").read_text()) if (folder / "edits.json").exists() else {}
    return d


def hidden(d):
    return bool(d.edits().get("graphics") or d.edits().get("overlays"))


def test_a_repair_that_wins_both_times_stays(desk):
    desk.says, desk.votes = [{"repair": desk.card}], ["B", "A"]
    got = desk.improve()
    assert [r["kept"] for r in got["rounds"]] == [True, False] and got["stopped"] == "nothing important is left"
    assert desk.looked[1] is not None, "the changed part is looked at again"
    assert hidden(desk) and not (desk.run / "work/draft" / better.TRYING).exists()
    first, second = (a for a in desk.asked if "better" in a["schema"]["properties"])
    assert first["images"][: len(first["images"]) // 2] == second["images"][len(second["images"]) // 2 :], "each is first once"
    assert "new" not in json.dumps([first["data"], second["data"]]), "never told which is new"


@pytest.mark.parametrize("votes", [["A"], ["same"], ["B", "B"], ["B", "same"], [None]])
def test_anything_less_is_taken_back(desk, votes):
    desk.says, desk.votes = [{"repair": desk.card}], votes
    before = desk.edits()
    got = desk.improve()
    assert not got["rounds"][0]["kept"] and not hidden(desk)
    assert {k: v for k, v in desk.edits().items() if v} == before or not hidden(desk)
    assert desk.asked[-1]["data"]["did_not_help"] and desk.card not in desk.asked[-1]["schema"]["properties"]["repair"]["enum"]


def test_a_new_fault_loses_without_a_question(desk):
    desk.says, desk.faults = [{"repair": desk.card}], {2: [{"t": 1, "t1": 1.1, "what": "the picture flashes"}]}
    got = desk.improve()
    assert got["rounds"][0]["result"] == "It brings a new flash." and not hidden(desk)
    assert not any("better" in a["schema"]["properties"] for a in desk.asked)


def test_what_was_found_elsewhere_is_not_forgotten(desk):
    old, new = desk.draw(), desk.draw()
    old.findings += [{"time": 9.5, "kind": "picture", "reason": "a dark face", "decision": {"id": "x"}}]
    assert [f["reason"] for f in better.still_there(old, new, 1.0)] == ["a dark face"]


def test_it_stops(desk):
    settings = [k for k in better.repairs(desk.draw(), desk.prof, desk.ctx.p, [{"time": 1.0}], set()) if "=" in k]
    assert len(settings) > 1
    desk.says, desk.votes = [{"repair": k} for k in (desk.card, *settings)], ["same"] * 9
    got = desk.improve()
    assert len(got["rounds"]) == better.MISSES and got["stopped"] == "the last repairs were no better"
    assert desk.improve(limit_s=0)["rounds"] == []
    desk.says = [None]
    assert desk.improve()["stopped"] == "nobody answered"


def test_a_setting_moves_one_step_for_this_video_alone(desk):
    menu = better.repairs(desk.draw(), desk.prof, desk.ctx.p, [{"time": 1.0}], set())
    key = next(k for k in menu if k.startswith("cut.max_pause="))
    desk.says, desk.votes = [{"repair": key}], ["B", "A"]
    desk.improve()
    assert desk.edits()["profile"] == menu[key]["setting"]
    with pytest.raises(RushesError, match="not a setting a model may change"):
        feedback.apply_to_run(desk.ctx, desk.prof, decisions=[], settings={"publish.visibility": "public"})


def test_a_stopped_or_killed_run_leaves_the_best_version(desk, monkeypatch):
    desk.says = [{"repair": desk.card}]

    def stopped(*a):
        raise KeyboardInterrupt

    monkeypatch.setattr(better, "prefers", stopped)
    with pytest.raises(KeyboardInterrupt):
        desk.improve()
    assert not hidden(desk)
    # killed outright: the note beside the draft names the repair, and the next run takes it back first
    item = next(g for g in review_pack.build(desk.run, take=desk.folder)["graphics"] if g["id"] == desk.card)
    done = feedback.apply_to_run(desk.ctx, desk.prof, decisions=[{"id": item["id"], "rev": item["rev"], "action": "reject"}])
    assert hidden(desk)
    better._note(desk.ctx, done["history"])
    better.settle(desk.ctx)
    assert not hidden(desk) and all(r["by"] != "person" for r in edit_log._update(desk.folder, read_only=True)[1]["operations"])


def test_what_the_person_decided_is_never_offered_again(desk):
    item = next(g for g in review_pack.build(desk.run, take=desk.folder)["graphics"] if g["id"] == desk.card)
    (desk.folder / "feedback.json").write_text(
        json.dumps({"schema": "rushes.feedback/1", "decisions": [{"id": item["id"], "rev": item["rev"], "action": "approve"}]})
    )
    desk.says = [{"repair": desk.card}]
    got = desk.improve()
    assert got["rounds"][0]["result"].startswith("it could not be done") and not hidden(desk)


def test_a_long_answer_is_cut_at_a_sentence_and_never_an_id():
    got = better._short({"weak": "The card covers the face. " + "and " * 90, "cause": "x " * 200, "repair": "graphic:abc"})
    assert got["weak"] == "The card covers the face." and len(got["cause"]) <= 241 and got["repair"] == "graphic:abc"
