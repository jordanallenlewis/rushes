"""Hands-on: the cut is asked for right after it is made, and a run that waits is no failure (rushes.signoff, #1062)."""

import json

import pytest

from rushes import events, pipeline, signoff
from rushes.artifacts import write_artifact
from rushes.cli import main
from rushes.contract import RushesError
from rushes.pipeline import load_state, run
from rushes.publish.gate import check_publishable

from .conftest import SAMPLE_ARGS
from .test_open_edit import NAMES, Desk

HANDS_ON = ["--set", "review.signoff=true"]


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


def stream(desk) -> list[dict]:
    lines = (desk.take / "_rushes/t/work/events.ndjson").read_text().splitlines()
    return [json.loads(x) for x in lines]


@pytest.mark.parametrize("schedule", ["dag", "serial"])
def test_the_cut_is_asked_for_before_the_slow_steps(desk, schedule):
    desk.values["hardware.schedule"] = schedule
    assert desk.go() == ["cut"] and not desk.ok
    assert events.check_sequence(stream(desk)) == []
    desk.sign("cut")
    assert desk.go() == ["captions", "matte"] and not desk.ok
    assert events.check_sequence(stream(desk)) == []
    desk.sign("look", "package")
    assert desk.go() == ["render"] and desk.ok


def test_a_change_after_the_question_makes_only_the_cut_again(desk):
    """As often as the person changes it: nothing slow is made for a cut nobody agreed to."""
    desk.own.add("cut.fade_ms")
    desk.go()
    for ms in (6, 7):
        desk.values["cut.fade_ms"] = ms
        assert desk.go() == ["cut"]
    desk.sign("cut")
    assert desk.go() == ["captions", "matte"]
    desk.values["cut.fade_ms"] = 8  # and a cut changed later is asked for again
    assert desk.go() == ["cut"]
    assert {r["group"]: r["state"] for r in signoff.holding(desk.ctx())}["cut"] == "stale"


def test_an_undone_change_finds_the_cut_signed(desk, monkeypatch):
    """What the later steps need is prepared then, though the run began without a signed cut."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    desk.own.add("cut.fade_ms")
    prepared = []
    real = pipeline.preflight_plan
    monkeypatch.setattr(
        pipeline, "preflight_plan", lambda ctx, stages, names: (prepared.append(list(names)), real(ctx, stages, names))[1]
    )
    desk.go()
    assert prepared == [["cut"]], "nothing is fetched or chosen for steps that may not start"
    desk.sign("cut")
    desk.go()
    desk.values["cut.fade_ms"] = 9
    assert desk.go() == ["cut"]
    prepared.clear()
    (desk.take / "_rushes/t/work/captions.json").unlink()
    desk.values["cut.fade_ms"] = 5
    assert desk.go() == ["captions"] and len(prepared) == 2
    assert not signoff.holding(desk.ctx(), groups=("cut",))


def test_what_cannot_be_prepared_after_the_cut_is_a_failure(desk, monkeypatch):
    """The cut is signed while the run is still making it, and then a model is missing: no question is left to answer."""
    real = pipeline.preflight_plan

    def plan(ctx, stages, names):
        if "matte" in names:
            raise RushesError("missing_tool", "no model", fix="fetch it")
        return real(ctx, stages, names)

    monkeypatch.setattr(pipeline, "preflight_plan", plan)
    monkeypatch.setattr(signoff, "gate", lambda ctx, stage="render": None)
    assert "render" not in desk.go() and not desk.ok
    end = stream(desk)[-1]
    assert end["failed"] and "waits_for" not in end and events.check_sequence(stream(desk)) == []


def test_a_run_that_waits_is_recorded_as_waiting(desk):
    desk.go()
    said = stream(desk)
    assert not [e for e in said if e["type"] == "error"]
    held = [e for e in said if e["type"] == "held"]
    assert held and {(e["waits_for"], e["group"]) for e in held} == {("signoff", "cut")} and "sign-off" in held[0]["message"]
    assert (said[-1]["ok"], said[-1]["failed"], said[-1]["waits_for"], said[-1]["group"]) == (False, None, "signoff", "cut")
    ctx = desk.ctx()
    state = load_state(ctx)["stages"]
    assert not [n for n, r in state.items() if r["status"] == "failed"]
    schedule = json.loads(ctx.w("schedule.json").read_text())["stages"]
    assert ("waiting", ["person:cut"]) in [(s["state"], s["waits_on"]) for s in schedule.values()]
    assert not [n for n, s in schedule.items() if s["state"] == "failed"]
    desk.sign("cut")
    desk.go()
    assert stream(desk)[-1]["group"] == "look" and load_state(ctx)["stages"]["render"]["waits_for"] == "look"


@pytest.mark.parametrize("schedule", ["dag", "serial"])
def test_the_look_of_the_cut_before_cannot_be_signed(desk, schedule):
    """A second version stopped at its new cut. What was made after the first one is still there, and is not of this cut."""
    desk.values["hardware.schedule"] = schedule
    desk.own.add("cut.fade_ms")
    can = lambda: {r["group"]: r["can_sign"] for r in signoff.standing(desk.ctx())[1]}  # noqa: E731
    desk.begin()
    assert can() == {"cut": True, "look": True, "package": False}
    desk.sign("look", "package")
    assert desk.go() == ["render"] and signoff.waiting(desk.ctx()) == set()
    desk.values["cut.fade_ms"] = 9
    assert desk.go() == ["cut"]
    assert can() == {"cut": True, "look": False, "package": False}
    desk.sign("cut")
    assert can() == {"cut": True, "look": False, "package": False}, "the slow steps have to work first"
    assert desk.go() == ["captions", "matte"]
    assert can() == {"cut": True, "look": True, "package": False} and signoff.waiting(desk.ctx()) == set()


def test_what_was_made_for_the_cut_before_waits_for_a_run(desk):
    """The same when no step says that it waits: sign-off is switched on once the new cut is there."""
    desk.values["review.signoff"] = False
    desk.own.add("cut.fade_ms")
    desk.go()
    desk.values["cut.fade_ms"] = 9
    assert run(desk.ctx(), stop="cut")
    desk.values["review.signoff"] = True
    desk.sign("cut")
    rows = {r["group"]: r for r in signoff.standing(desk.ctx())[1]}
    assert {r["status"] for r in load_state(desk.ctx())["stages"].values()} == {"done"}
    assert not rows["look"]["can_sign"] and rows["look"]["waiting"] == ["matte"] and rows["package"]["waiting"] == ["captions"]


def test_the_time_at_a_question_counts_no_step_that_is_made(desk, monkeypatch):
    """A change is applied and the run stopped at the new cut: what "Go ahead" makes is what comes after it."""
    from rushes import edit_effects

    desk.stages["cut"].edits = ("cut",)
    desk.stages["cut"].inputs = [pipeline.TAKE_EDITS]
    monkeypatch.setattr(edit_effects, "GROUPS", signoff.GROUPS)
    monkeypatch.setattr(edit_effects, "STAGE_NAMES", NAMES)
    monkeypatch.setattr(edit_effects, "piecewise", lambda st: False)
    desk.begin()
    desk.sign("look", "package")
    assert desk.go() == ["render"]
    monkeypatch.setattr("rushes.kept.last", lambda ctx: ({}, {}))
    doc = {"schema": "rushes.edits/2", "cut": [1]}
    (desk.take / "edits.json").write_text(json.dumps(doc))
    now = {"schema": doc["schema"], "cut/1": 1}
    monkeypatch.setattr(edit_effects.edit_log, "document", lambda entries: doc)
    coming = lambda: edit_effects.waiting(desk.ctx(), now)  # noqa: E731
    assert coming()["stages"] == ["cut"]
    assert desk.go() == ["cut"]
    assert (coming()["stages"], coming()["say"]) == ([], "Nothing is made again before Rushes asks you.")
    desk.sign("cut")
    assert coming()["stages"] == ["matte", "captions"] and coming()["say"].endswith("Then it asks you again.")
    assert desk.go() == ["captions", "matte"]
    assert coming()["stages"] == []
    desk.sign("look", "package")
    assert coming()["stages"] == ["render"]


def test_a_reused_result_ends_the_waiting(desk):
    """Whatever a record says a step read: a run that finds the step finished answers it, so nobody waits for ever."""
    desk.begin()
    state = desk.take / "_rushes/t/state.json"
    doc = json.loads(state.read_text())
    doc["stages"]["matte"]["inputs"] = {"work/cut.json": "as another version noted it"}
    state.write_text(json.dumps(doc))
    assert "matte" in signoff.waiting(desk.ctx())
    assert desk.go() == [] and signoff.waiting(desk.ctx()) == set()


def test_a_step_that_fails_beside_the_question_is_a_failure(desk):
    desk.go()
    desk.sign("cut")
    desk.fail = {"captions"}
    desk.go()
    assert stream(desk)[-1]["failed"] == "captions" and "waits_for" not in stream(desk)[-1]


def test_only_a_person_who_wants_to_see_the_cut_first_is_asked(desk, monkeypatch):
    desk.values["review.signoff"] = False
    assert "render" in desk.go()
    desk.update()
    desk.values["review.signoff"] = True
    ctx = desk.ctx()
    ctx.no_signoff = True
    assert pipeline.run(ctx, stop="render")
    # an agent whose person signs at the end works up to the render
    desk.values["review.signoff"] = False
    monkeypatch.setattr("rushes.agent_rights.reserved", lambda: True)
    assert signoff.before(desk.ctx(), "matte") == () and signoff.before(desk.ctx(), "render") == signoff.ORDER


# ------------------------------------------------------------------------------- what a run that waits says of the project
def finished(desk) -> None:
    """A video that is done, checked and may be published."""
    desk.stages["qa"] = desk.step("qa", ["qa"], ["work/render.json"])
    desk.mp.setattr(pipeline, "STAGE_NAMES", [*NAMES, "qa"])
    desk.own.add("cut.fade_ms")
    desk.values["review.signoff"] = False
    assert run(desk.ctx())
    out = desk.take / "_rushes/t/out"
    out.mkdir(exist_ok=True)
    write_artifact(out / "qa.json", "qa", {"pass": True, "failed": [], "warned": [], "gates": {}, "info": {}})
    (out / "master.mp4").write_bytes(b"video")
    check_publishable(out.parent)


def refused(desk) -> str:
    with pytest.raises(RushesError, match="publish refused") as e:
        check_publishable(desk.take / "_rushes/t")
    assert e.value.kind == "gate_failed" and e.value.fix
    return e.value.message


def test_a_video_from_before_the_question_is_not_published(desk):
    """The person cut something private out and is asked for the new cut: the video on disk still has it."""
    finished(desk)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    assert not run(desk.ctx())
    assert "waits" in refused(desk)
    assert load_state(desk.ctx())["stages"]["render"]["status"] == "held"
    # the answer alone makes no new video, and neither does a run that is stopped or fails before it
    desk.sign("cut")
    refused(desk)
    desk.fail = {"matte"}
    assert not run(desk.ctx())
    refused(desk)
    desk.fail = set()
    assert not run(desk.ctx())  # the look
    refused(desk)
    desk.sign("look", "package")
    assert run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")


def test_a_change_taken_back_makes_the_video_publishable_again(desk, monkeypatch):
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    finished(desk)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    desk.sign("cut")
    assert not run(desk.ctx())
    refused(desk)
    desk.values["cut.fade_ms"] = 5
    desk.ran.clear()
    assert run(desk.ctx()) and desk.ran == []
    check_publishable(desk.take / "_rushes/t")


@pytest.mark.parametrize("schedule", ["dag", "serial"])
def test_a_video_older_than_its_steps_is_not_published(desk, schedule):
    """No step has to wait for that: a part was run, signed, and the rest failed or was never started."""
    desk.values["hardware.schedule"] = schedule
    finished(desk)
    desk.values["cut.fade_ms"] = 9
    assert run(desk.ctx(), stop="cut")
    assert "cut changed" in refused(desk)
    desk.sign("cut")
    desk.values["review.signoff"] = True
    run(desk.ctx(), start="render")  # it uses the old cut-out: its own inputs look the same
    refused(desk)
    desk.fail = {"matte"}
    run(desk.ctx())
    refused(desk)
    desk.fail = set()
    desk.values["review.signoff"] = False
    assert run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")
    desk.fail = {"matte"}  # and only the look changed
    desk.values["matte.enabled"] = "other"
    desk.own.add("matte.enabled")
    assert not run(desk.ctx())
    refused(desk)


def test_a_step_made_again_without_changing_the_video_keeps_it_publishable(desk):
    """The cut was made again and came out the same, so the steps after it stand."""
    finished(desk)
    state = desk.take / "_rushes/t/state.json"
    doc = json.loads(state.read_text())
    doc["stages"]["render"]["made_with"]["cut"] = "the key before"
    state.write_text(json.dumps(doc))
    refused(desk)
    desk.ran.clear()
    assert run(desk.ctx()) and desk.ran == []
    check_publishable(state.parent)


def test_a_video_of_a_version_that_noted_nothing(desk):
    finished(desk)
    state = desk.take / "_rushes/t/state.json"
    doc = json.loads(state.read_text())
    del doc["stages"]["render"]["made_with"]
    state.write_text(json.dumps(doc))
    check_publishable(state.parent)
    desk.values["cut.fade_ms"] = 9
    assert run(desk.ctx(), stop="cut")
    refused(desk)


def rewrite(desk, change) -> None:
    state = desk.take / "_rushes/t/state.json"
    doc = json.loads(state.read_text())
    change(doc["stages"])
    state.write_text(json.dumps(doc))


def test_a_skipped_or_unknown_step_hides_no_outdated_video(desk):
    """A version that noted nothing stamps a skipped step in every run, and may not know a step at all."""
    finished(desk)

    def older(stages):
        del stages["render"]["made_with"], stages["captions"]
        stages["matte"] = {"status": "skipped", "at": "9999-01-01T00:00:00"}

    rewrite(desk, older)
    check_publishable(desk.take / "_rushes/t")
    desk.values["cut.fade_ms"] = 9
    assert run(desk.ctx(), stop="cut")
    assert "cut changed" in refused(desk)


def test_a_step_made_elsewhere_for_now_stands(desk, monkeypatch):
    """The worker was busy, so matte was made here: a cached run counts it as finished, and so does publishing."""
    finished(desk)

    def fallback(stages):
        stages["matte"] |= {"planned_key": stages["matte"]["key"], "key": "made here"}
        stages["render"]["made_with"] |= {"matte": "made here", "cut": "the key before"}

    rewrite(desk, fallback)
    monkeypatch.setattr(pipeline, "_planned_worker_busy", lambda ctx, st: True)
    refused(desk)
    pipeline._note_made_with(desk.ctx(), ran=True)
    check_publishable(desk.take / "_rushes/t")


def test_a_later_step_that_fails_does_not_make_the_video_old(desk):
    finished(desk)
    desk.stages["thumbnails"] = desk.step("thumbnails", ["thumbnails"], ["work/qa.json"])
    desk.mp.setattr(pipeline, "STAGE_NAMES", [*NAMES, "qa", "thumbnails"])
    desk.fail = {"thumbnails"}
    rewrite(desk, lambda stages: stages["render"]["made_with"].update(cut="the key before"))
    assert not run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")


@pytest.mark.parametrize("bad", [5, [1], "x"])
def test_a_damaged_note_of_what_made_the_video_is_no_yes(desk, bad):
    finished(desk)
    rewrite(desk, lambda stages: stages["render"].update(made_with=bad))
    assert "damaged" in refused(desk)


def test_a_step_after_the_video_waits_for_nobody_once_it_is_made(desk):
    """The covers failed once, the cut was asked for and signed, and the new video is made without them."""
    finished(desk)
    desk.stages["thumbnails"] = desk.step("thumbnails", ["thumbnails"], ["work/qa.json"])
    desk.mp.setattr(pipeline, "STAGE_NAMES", [*NAMES, "qa", "thumbnails"])
    desk.fail = {"thumbnails"}
    assert not run(desk.ctx())
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    run(desk.ctx())
    assert load_state(desk.ctx())["stages"]["thumbnails"]["status"] == "held"
    desk.sign("cut")
    run(desk.ctx(), stop="qa")
    desk.sign("look", "package")
    assert run(desk.ctx(), stop="qa")
    assert load_state(desk.ctx())["stages"]["thumbnails"]["status"] == "failed"
    check_publishable(desk.take / "_rushes/t")


def test_a_look_taken_back_makes_nothing_again(desk, monkeypatch):
    """The render itself waits then. The video on disk is still the right one once the change is gone."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    finished(desk)
    desk.sign(*signoff.ORDER)
    desk.values |= {"review.signoff": True, "captions.max_chars": 21}
    desk.own.add("captions.max_chars")
    assert not run(desk.ctx())
    assert load_state(desk.ctx())["stages"]["render"]["waits_for"] == "package"
    refused(desk)
    desk.values["captions.max_chars"] = 30
    desk.ran.clear()
    assert run(desk.ctx()) and desk.ran == []
    check_publishable(desk.take / "_rushes/t")


def test_the_first_step_that_waits_is_the_one_that_is_named(desk):
    from rushes.project_desk import stopped

    row = lambda status, at: {"status": status, "at": at, "error": at}  # noqa: E731
    assert stopped({"render": row("held", "1"), "matte": row("held", "2")})["stage"] == "matte"
    assert (
        stopped({"matte": row("held", "1"), "render": row("failed", "3"), "captions": row("failed", "2")})["stage"] == "captions"
    )


def test_no_report_is_made_of_a_run_that_waits(desk, monkeypatch):
    from types import SimpleNamespace

    from rushes import cli, telemetry

    sent = []
    monkeypatch.setattr(telemetry, "after_run", lambda *a, **k: sent.append(k["failed"]))
    ctx = desk.ctx()
    run(ctx)
    cli._report_usage(SimpleNamespace(no_report=False), ctx, False)
    assert ctx.waits_for == "cut" and sent == []
    desk.sign("cut")
    desk.fail = {"matte"}
    run(ctx := desk.ctx())
    cli._report_usage(SimpleNamespace(no_report=False), ctx, False)
    assert sent == ["matte"]


def test_any_step_that_waits_holds_publishing_back(desk):
    finished(desk)
    ctx = desk.ctx()
    pipeline.mark(ctx, "captions", "held", waits_for="storyboard", fix="approve it")
    assert "captions waits" in refused(desk)


@pytest.mark.parametrize("schedule", ["dag", "serial"])
def test_an_older_failure_does_not_hide_the_question(desk, schedule):
    from rushes.project_desk import stopped
    from rushes.serve.app import _state

    desk.values["hardware.schedule"] = schedule
    desk.own.add("cut.fade_ms")
    desk.begin()
    desk.sign(*signoff.ORDER)
    desk.fail = {"render"}
    desk.go()
    where = desk.take / "_rushes/t"
    assert _state(where) == "failed" and stopped(load_state(desk.ctx())["stages"])["state"] == "failed"
    desk.values["cut.fade_ms"] = 9
    desk.go()
    stages = load_state(desk.ctx())["stages"]
    assert _state(where) == "waiting" and not [n for n, r in stages.items() if r["status"] == "failed"]
    said = stopped(stages)
    assert (said["stage"], said["state"]) != ("render", "held") and "cut" in said["why"]
    # and a failure after the question is news again
    desk.sign("cut")
    desk.fail = {"captions"}
    desk.go()
    assert _state(where) == "failed" and stopped(load_state(desk.ctx())["stages"])["stage"] == "captions"


def test_a_step_of_the_cut_that_failed_stays_failed(desk):
    """No answer mends it: the person cannot sign a cut that was not made."""
    from rushes.serve.app import _state

    desk.fail = {"cut"}
    desk.go()
    run(desk.ctx(), start="matte")
    assert load_state(desk.ctx())["stages"]["cut"]["status"] == "failed" and _state(desk.take / "_rushes/t") == "failed"


# --------------------------------------------- only what the video was made from decides whether it may be published
def with_extras(desk) -> None:
    """A finished video with its covers and shorts."""
    finished(desk)
    for n in ("shorts", "thumbnails"):
        desk.stages[n] = desk.step(n, [n], ["work/qa.json"])
    desk.mp.setattr(pipeline, "STAGE_NAMES", [*NAMES, "qa", "shorts", "thumbnails"])
    assert run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")


def publishable(desk) -> bool:
    try:
        check_publishable(desk.take / "_rushes/t")
    except RushesError as e:
        assert e.kind == "gate_failed", e
        return False
    return True


def records(desk) -> dict:
    return load_state(desk.ctx())["stages"]


@pytest.mark.parametrize("signed", [True, False], ids=["signed", "unsigned"])
@pytest.mark.parametrize("changed", [True, False], ids=["cut changed", "cut unchanged"])
@pytest.mark.parametrize("then", ["only shorts", "covers failed", "shorts failed", "both failed"])
@pytest.mark.parametrize("on", [True, False], ids=["sign-off", "no sign-off"])
def test_only_what_the_video_was_made_from_holds_it_back(desk, on, then, changed, signed):
    """Whatever else waits, failed or was signed: it is held back exactly while the cut is newer than the video."""
    with_extras(desk)
    fail = {"covers failed": {"thumbnails"}, "shorts failed": {"shorts"}, "both failed": {"thumbnails", "shorts"}}.get(
        then, set()
    )
    if fail:
        desk.fail = fail
        for n in sorted(fail):
            assert not run(desk.ctx(), only=[n], force=True)
        assert publishable(desk)
    desk.values["review.signoff"] = on
    if changed:
        desk.values["cut.fade_ms"] = 9
        run(desk.ctx(), stop="cut")
        assert not publishable(desk)
    if signed:
        desk.sign("cut")
        run(desk.ctx(), stop="captions")
        desk.sign("look", "package")
    for _ in range(2):  # and the same command again changes nothing about it
        if then == "only shorts":
            run(desk.ctx(), only=["shorts"], force=True)
        else:
            run(desk.ctx())
        last = {n: len(desk.ran) - desk.ran[::-1].index(n) for n in ("cut", "render")}
        assert publishable(desk) is (last["render"] > last["cut"])
    # by hand: what the rule comes to
    assert publishable(desk) is (not changed or (then != "only shorts" and (signed or not on)))


def test_new_shorts_leave_the_finished_video_publishable(desk):
    """Sign-off is switched on and only shorts are made: they wait, the video is what it was. Signed or not."""
    with_extras(desk)
    desk.values["review.signoff"] = True
    assert not run(desk.ctx(), only=["shorts"], force=True)
    assert records(desk)["shorts"]["status"] == "held" and records(desk)["render"]["status"] == "done"
    check_publishable(desk.take / "_rushes/t")
    desk.sign("cut")
    check_publishable(desk.take / "_rushes/t")
    assert run(desk.ctx(), only=["shorts"], force=True)
    check_publishable(desk.take / "_rushes/t")


def test_a_new_video_is_publishable_when_the_covers_fail_again(desk):
    """Covers and shorts failed, the cut was changed and all is signed. The shorts wait for nobody any more."""
    with_extras(desk)
    desk.fail = {"shorts", "thumbnails"}
    for n in ("shorts", "thumbnails"):
        run(desk.ctx(), only=[n], force=True)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    run(desk.ctx())
    assert {records(desk)[n]["status"] for n in ("shorts", "thumbnails", "render")} == {"held"}
    desk.sign("cut")
    run(desk.ctx())
    desk.sign("look", "package")
    assert not run(desk.ctx(), only=["render", "qa", "thumbnails"])
    assert {n: records(desk)[n]["status"] for n in ("shorts", "thumbnails")} == dict.fromkeys(("shorts", "thumbnails"), "failed")
    check_publishable(desk.take / "_rushes/t")


def test_a_video_held_for_a_change_is_free_again_without_the_render(desk, monkeypatch):
    """The change is taken back and only a part is run: nothing has to be rendered to see that the video is right."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    with_extras(desk)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    run(desk.ctx())
    refused(desk)
    desk.values["cut.fade_ms"] = 5
    desk.ran.clear()
    assert run(desk.ctx(), stop="captions") and desk.ran == []
    check_publishable(desk.take / "_rushes/t")


def test_a_question_that_is_still_open_does_not_hold_the_right_video(desk, monkeypatch):
    """The same, and nobody signed the cut: the steps after it wait on, and what they had made is in the video."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    with_extras(desk)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    assert not run(desk.ctx())
    refused(desk)
    desk.values["cut.fade_ms"] = 5
    assert run(desk.ctx(), stop="cut")
    assert "held" in {r["status"] for r in records(desk).values()}
    check_publishable(desk.take / "_rushes/t")


@pytest.mark.parametrize("schedule", ["dag", "serial"])
@pytest.mark.parametrize("then", [{"stop": "cut"}, {"only": ["cut"]}])
def test_one_of_two_changes_taken_back_does_not_free_the_video(desk, monkeypatch, schedule, then):
    """The run stopped at the cut and never came to the captions, whose record still says that they are done."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    desk.values["hardware.schedule"] = schedule
    desk.stages["captions"].inputs = ["work/cut.json", "work/matte.json", pipeline.TAKE_EDITS]
    with_extras(desk)
    desk.sign(*signoff.ORDER)
    desk.own.add("captions.max_chars")
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9, "captions.max_chars": 21}
    assert not run(desk.ctx())
    refused(desk)
    desk.values["cut.fade_ms"] = 5
    assert run(desk.ctx(), **then)
    refused(desk)
    assert run(desk.ctx(), only=["shorts"], force=True)
    refused(desk)
    for how in ({"only": ["render"]}, {"start": "render"}, {"only": ["qa"]}):  # its own turn does not free it either
        assert run(desk.ctx(), **how)
        refused(desk)
    desk.values["captions.max_chars"] = 30
    assert run(desk.ctx(), only=["shorts"], force=True)
    check_publishable(desk.take / "_rushes/t")


def held_for_two_changes(desk) -> None:
    """A finished video, and a run that stopped at a new cut with new captions behind it. The cut is taken back since."""
    desk.stages["captions"].inputs = ["work/cut.json", "work/matte.json", pipeline.TAKE_EDITS]
    desk.stages["render"].reads.append("render.crf")
    desk.own |= {"captions.max_chars", "render.crf"}
    desk.values["render.crf"] = 18
    with_extras(desk)
    desk.values["render.crf"] = 19
    assert run(desk.ctx())
    desk.sign(*signoff.ORDER)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9, "captions.max_chars": 21}
    assert not run(desk.ctx())
    refused(desk)
    desk.values["cut.fade_ms"] = 5


@pytest.mark.parametrize("asks", [True, False])
def test_an_earlier_video_that_is_brought_back_is_held_as_well(desk, monkeypatch, asks):
    """With sign-off on it is a video to sign like a new one, so it is not even put in place. Without, it is there, and the
    captions that were changed since are not in it."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    held_for_two_changes(desk)
    assert run(desk.ctx(), stop="cut")
    desk.values |= {"render.crf": 18, "review.signoff": asks}
    desk.ran.clear()
    ctx = desk.ctx()
    assert run(ctx, only=["render", "qa"]) is not asks and "render" not in desk.ran
    assert bool(ctx.waits_for) is asks
    refused(desk)


def test_a_full_run_after_an_update_frees_a_video_of_a_version_that_noted_nothing(desk, monkeypatch):
    """The results of the version before count as finished while the edit is open, and the video is settled before that ends."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    held_for_two_changes(desk)
    desk.values["captions.max_chars"] = 30

    def older(stages):
        for r in stages.values():
            for x in (r, r.get("before") or {}):
                x.pop("made_with", None), x.pop("stands", None)

    rewrite(desk, older)
    desk.update()
    desk.ran.clear()
    assert run(desk.ctx()) and desk.ran == []
    check_publishable(desk.take / "_rushes/t")


def test_a_run_stopped_after_the_video_was_found_right_frees_it(desk, monkeypatch):
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    held_for_two_changes(desk)
    desk.values["captions.max_chars"] = 30

    def stop(ctx):
        raise KeyboardInterrupt

    desk.stages["shorts"].fn, desk.stages["shorts"].version = stop, 7
    with pytest.raises(KeyboardInterrupt):
        run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")


def test_a_video_made_past_a_failed_step_is_not_published(desk):
    """The cut-out failed and only the render was run: the new video has the cut-out of before."""
    with_extras(desk)
    desk.stages["render"].reads.append("render.crf")
    desk.own |= {"matte.enabled", "render.crf"}
    desk.values["matte.enabled"] = "other"
    desk.fail = {"matte"}
    assert not run(desk.ctx())
    desk.values["render.crf"] = 30
    desk.fail = set()
    assert run(desk.ctx(), start="render")
    assert "matte changed or failed" in refused(desk)


def test_a_change_of_the_render_itself_holds_the_video(desk):
    """Nothing before it changed, and still the video on disk is not the one that is asked for."""
    with_extras(desk)
    desk.stages["render"].reads.append("render.crf")
    desk.own.add("render.crf")
    desk.values |= {"review.signoff": True, "render.crf": 30}
    assert not run(desk.ctx())
    refused(desk)
    desk.sign("cut")
    assert run(desk.ctx(), only=["shorts"], force=True)
    refused(desk)


def test_a_look_that_waits_holds_the_video(desk):
    """The captions were changed and nobody signed the cut yet, so they could not be made: they are not in the video."""
    with_extras(desk)
    desk.own.add("captions.max_chars")
    desk.values |= {"review.signoff": True, "captions.max_chars": 21}
    assert not run(desk.ctx())
    assert records(desk)["captions"]["status"] == "held"
    refused(desk)
    desk.sign("cut")
    assert run(desk.ctx(), only=["shorts"], force=True)
    refused(desk)


def test_a_question_about_steps_that_stand_holds_no_video(desk):
    """``--force`` asks for finished steps again: until they are made, theirs is the video on disk."""
    with_extras(desk)
    desk.values["review.signoff"] = True
    for n in ("matte", "render", "qa"):
        assert not run(desk.ctx(), only=[n], force=True)
        assert records(desk)[n]["status"] == "held"
        check_publishable(desk.take / "_rushes/t")
    # but a cut that was made again is another one, also under the same key
    assert not run(desk.ctx(), force=True)
    refused(desk)


class Asks:
    """The storyboard waits for its person."""

    closed, mode, preflight = True, "ask", None

    def hold(self, ctx, name):
        if name == "cut":
            return None
        return RushesError("gate_failed", "The storyboard is waiting for your approval.", fix="approve it")

    def plain(self):
        return False

    def settled(self):
        return False


@pytest.mark.parametrize("approved", [False, True])
@pytest.mark.parametrize("only", [["shorts"], None])
def test_a_storyboard_holds_the_video_only_when_it_changed(desk, monkeypatch, approved, only):
    """One asked for the first time is about a new video. One that was approved and changed is an edit of this one."""
    from rushes.storyboard import approve

    with_extras(desk)
    monkeypatch.setattr(approve, "LIGHT", ("cut",))
    monkeypatch.setattr(approve, "open_run", lambda ctx: Asks())
    monkeypatch.setattr(approve, "load", lambda run: {"parts": []} if approved else None)
    assert not run(desk.ctx(), only=only, force=bool(only))
    assert publishable(desk) is not approved
    assert run(desk.ctx(), stop="cut") and publishable(desk) is not approved  # nobody answered
    monkeypatch.setattr(approve, "open_run", lambda ctx: None)
    assert run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")


class Follows(Asks):
    """An approved storyboard, that every step follows from now on."""

    closed, mode = False, "ask"

    def __init__(self, version):
        self.version, self.asked = version, False

    def hold(self, ctx, name):
        from rushes.storyboard import pins

        if name != "cut":
            self.asked = True
            pins.write(ctx.work, {"captions": [{"key": self.version, "kind": "k", "id": "p"}]})

    def plain(self):
        return True

    def settled(self):
        return self.asked


@pytest.mark.parametrize("then", [{"only": ["render"]}, {"start": "render"}, {"only": ["shorts"], "force": True}])
def test_a_video_of_the_storyboard_before_is_held_until_the_new_one_is_followed(desk, monkeypatch, then):
    from rushes.storyboard import approve

    desk.stages["captions"].inputs = ["work/cut.json", "work/matte.json", pipeline.TAKE_EDITS]
    monkeypatch.setattr(approve, "LIGHT", ("cut",))
    monkeypatch.setattr(approve, "load", lambda run: {"parts": []})
    monkeypatch.setattr(approve, "open_run", lambda ctx: Follows("A"))
    with_extras(desk)
    monkeypatch.setattr(approve, "open_run", lambda ctx: Asks())
    assert not run(desk.ctx())
    refused(desk)
    monkeypatch.setattr(approve, "open_run", lambda ctx: Follows("B"))
    assert run(desk.ctx(), **then)
    refused(desk)
    desk.ran.clear()
    assert run(desk.ctx()) and {"captions", "render"} <= set(desk.ran)
    check_publishable(desk.take / "_rushes/t")


@pytest.mark.parametrize(("group", "step"), [("look", "matte"), ("package", "captions")])
def test_a_failed_step_of_the_group_that_is_asked_for_stays_failed(desk, group, step):
    """Nobody can sign a look whose cut-out failed: the page has to show the failure, not a question."""
    from rushes.project_desk import stopped
    from rushes.serve.app import _state

    where = desk.take / "_rushes/t"
    desk.go()
    desk.sign("cut")
    desk.fail = {step}
    desk.go()
    if step == "captions" and records(desk)["matte"]["status"] != "done":
        run(desk.ctx(), only=["matte"])
    if group == "package":
        desk.sign("look")
    run(desk.ctx(), start="render")
    assert records(desk)[step]["status"] == "failed" and _state(where) == "failed"
    assert stopped(records(desk))["stage"] == step


def test_a_failed_step_that_the_group_is_made_from_stays_failed(desk):
    """The arrangement is in no group, but without it there is no cut-out to sign."""
    desk.stages["layout"] = desk.step("layout", ["layout"], ["work/cut.json"])
    desk.stages["matte"].inputs = ["work/layout.json"]
    desk.mp.setattr(pipeline, "STAGE_NAMES", ["cut", "layout", "matte", "captions", "render"])
    desk.go()
    desk.sign("cut")
    desk.fail = {"layout"}
    desk.go()
    run(desk.ctx(), start="render")
    assert records(desk)["layout"]["status"] == "failed"


def test_a_failure_that_waited_is_one_again_when_its_group_is_asked_for(desk):
    """The cut-out failed, then the cut was asked for: signing the cut does not mend the cut-out."""
    desk.values["review.signoff"] = False
    desk.own.add("cut.fade_ms")
    desk.fail = {"matte"}
    desk.go()
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    desk.go()
    assert records(desk)["matte"]["status"] == "held"
    desk.sign("cut")
    run(desk.ctx(), only=["captions"])
    run(desk.ctx(), start="render")
    assert records(desk)["matte"]["status"] == "failed"


# ------------------------------------------------------------------------------- the check belongs to a video, not to a time
def a_second_apart(monkeypatch) -> None:
    """Every record gets a time of its own, as with steps that take a while."""
    import itertools

    seconds = itertools.count()
    monkeypatch.setattr(pipeline, "now", lambda: "2026-01-01T{:02}:{:02}:{:02}Z".format(*_clock(next(seconds))))


def _clock(n: int) -> tuple[int, int, int]:
    return n // 3600, n // 60 % 60, n % 60


@pytest.mark.parametrize("asks", [True, False], ids=["sign-off", "sign-off off again"])
@pytest.mark.parametrize("schedule", ["dag", "serial"])
def test_the_video_of_an_edit_that_came_back_stays_checked(desk, monkeypatch, schedule, asks):
    """A is finished, then B, and A is there again. C waits for its question and is taken back: the video of A and its check
    are the ones from before, though the video was put in place last."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    a_second_apart(monkeypatch)
    desk.values["hardware.schedule"] = schedule
    with_extras(desk)
    for ms in (6, 5):  # B, and back to A
        desk.values["cut.fade_ms"] = ms
        assert run(desk.ctx()) and publishable(desk)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 9}
    assert not run(desk.ctx())
    refused(desk)
    desk.values |= {"cut.fade_ms": 5, "review.signoff": asks}
    desk.ran.clear()
    run(desk.ctx())
    assert "render" not in desk.ran and "qa" not in desk.ran
    check_publishable(desk.take / "_rushes/t")


def test_a_check_of_another_video_counts_for_none(desk, monkeypatch):
    """The video of A is put back alone: the check that is there is the one of B, however late it was made."""
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    a_second_apart(monkeypatch)
    finished(desk)
    desk.values["cut.fade_ms"] = 6
    assert run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")
    desk.values["cut.fade_ms"] = 5
    assert run(desk.ctx(), stop="render")
    assert "qa" in refused(desk)
    rewrite(desk, lambda stages: stages["qa"].update(at="2027-01-01T00:00:00Z"))
    assert "qa" in refused(desk)
    assert run(desk.ctx())
    check_publishable(desk.take / "_rushes/t")


@pytest.mark.parametrize("schedule", ["dag", "serial"])
@pytest.mark.parametrize("then", [{"start": "render"}, {"only": ["render", "qa"]}])
@pytest.mark.parametrize("what", ["the cut", "a setting", "the edits"])
def test_a_video_made_around_steps_that_do_not_fit_is_not_published(desk, what, then, schedule):
    """Only the cut was made again, then the video: it has the new cut, and the sound and the captions of the old one."""
    desk.values["hardware.schedule"] = schedule
    desk.stages["render"].reads.append("render.crf")
    desk.own |= {"captions.max_chars", "render.crf"}
    desk.values["render.crf"] = 18
    finished(desk)
    desk.values["render.crf"] = 20  # so the video is made anew
    if what == "the cut":
        desk.values["cut.fade_ms"] = 9
        assert run(desk.ctx(), stop="cut")
    elif what == "a setting":
        desk.values["captions.max_chars"] = 21
    else:
        (desk.take / "edits.json").write_text('{"captions": [{"t": 0, "text": "x"}]}')
    desk.ran.clear()
    assert run(desk.ctx(), **then) and desk.ran == ["render", "qa"]
    old = "captions, matte" if what == "the cut" else "captions"
    assert f"made with older results of {old} (" in refused(desk)
    assert run(desk.ctx(), **then)  # the same command again changes nothing about it
    assert "captions" in refused(desk)
    desk.ran.clear()
    assert run(desk.ctx()) and {"captions", "render", "qa"} <= set(desk.ran)
    check_publishable(desk.take / "_rushes/t")


def test_what_follows_a_step_that_does_not_fit_does_not_fit_either(desk):
    """The cut-out read the arrangement alone, and that is still the one of the cut before."""
    desk.stages["layout"] = desk.step("layout", ["layout"], ["work/cut.json"])
    desk.stages["matte"].inputs = ["work/layout.json"]
    finished(desk)
    desk.mp.setattr(pipeline, "STAGE_NAMES", ["cut", "layout", "matte", "captions", "render", "qa"])
    assert run(desk.ctx())
    desk.values["cut.fade_ms"] = 9
    assert run(desk.ctx(), stop="cut")
    assert run(desk.ctx(), start="render", force=True)
    assert "older results of captions, layout, matte (" in refused(desk)


def test_an_update_alone_makes_no_step_unfit(desk):
    """The style of the render is changed after an update of a finished edit: the steps before it are of the Rushes before,
    and they are the ones of this edit. The person does not wait for them again to publish."""
    desk.stages["render"].reads.append("render.crf")
    desk.own.add("render.crf")
    desk.values["render.crf"] = 18
    finished(desk)
    desk.update()
    desk.values["render.crf"] = 20
    desk.ran.clear()
    assert run(desk.ctx(), start="render") and desk.ran == ["render", "qa"]
    check_publishable(desk.take / "_rushes/t")


BROKEN = {
    "cut off": '{"stages": {"render": {"status": "do',
    "empty": "",
    "no object": "[]",
    "nested too deep": "[" * 100_000,
    "no text": b"\xff\xfe\x00{",
    "steps that are no table": '{"stages": [1, 2]}',
    "a step that is no table": '{"stages": {"render": "done", "qa": 5}}',
    "a step before the question that is no table": '{"stages": {"render": {"status": "held", "before": "done"}}}',
    "the reads that are no table": '{"stages": {"render": {"status": "done", "key": "k", "at": "1"}, "qa": {"status": "done", "at": "2", "inputs": [1]}}}',
}


@pytest.mark.parametrize("file", ["state.json", "out/qa.json"])
@pytest.mark.parametrize("how", BROKEN)
def test_a_damaged_record_is_said_in_words(desk, capsys, how, file):
    """Nobody can say that the video was checked, so it is refused, by the command as well, and never with a raw error."""
    finished(desk)
    where, text = desk.take / "_rushes/t", BROKEN[how]
    (where / file).write_bytes(text if isinstance(text, bytes) else text.encode())
    if how != "the reads that are no table" or file != "state.json":  # there the time still tells
        refused(desk)
    else:
        check_publishable(where)
    (where / "out/meta.json").write_text("{}")
    capsys.readouterr()
    assert main(["publish", str(desk.take), "--profile", "talking-head", "--out", str(where), "--json"]) != 0
    env = json.loads(capsys.readouterr().out)
    assert env["error"]["kind"] != "internal" and "Traceback" not in json.dumps(env)


# --------------------------------------------------------------------------------------------------- the real pipeline
@pytest.mark.e2e
def test_the_studio_plays_the_cut_when_it_asks_for_it(sample_run, tmp_path, capsys, monkeypatch):
    """The sample, hands-on: it stops after the scan, and the player's plan has picture, sound and captions of this cut
    before any later step worked."""
    import time

    from rushes.serve.live_plan import Plans

    from .test_storyboard_approve import ctx_of

    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    run = tmp_path / "new"
    args = ["run", str(sample_run.take), *SAMPLE_ARGS, "--out", str(run), "--json", *HANDS_ON]
    assert main(args) == 1
    env = json.loads(capsys.readouterr().out)
    assert env["data"]["group"] == "cut" and env["error"]["kind"] == "gate_failed"
    done = {n for n, s in env["data"]["stages"].items() if s == "done"}
    assert done == set(signoff.GROUPS["cut"])
    assert "failed" not in env["data"]["stages"].values()

    sample_run.out = run
    ctx, plans = ctx_of(sample_run), Plans()
    until = time.monotonic() + 60
    while (plan := plans.build(ctx))["making"] and time.monotonic() < until:
        time.sleep(0.2)
    edl = json.loads((run / "work/edl.json").read_text())
    assert plan["state"] == "ready" and plan["frames"] == round(edl["runtime"] * plan["fps"][0] / plan["fps"][1])
    assert plan["sources"]["main"]["files"][0], "a light copy of the picture"
    assert plan["sound"]["voice"], "and the voice"
    assert plan["captions"]["events"], "and the words"
    assert not plan["ready"]["film"]
    assert {n: r["status"] for n, r in load_state(ctx)["stages"].items() if n not in done}.keys() <= {
        n for n in pipeline.STAGE_NAMES if n not in signoff.GROUPS["cut"]
    }


@pytest.mark.e2e
def test_everybody_gets_one_answer_at_the_cut(tmp_path, capsys, monkeypatch):
    """Hands-on, stopped after the cut: the command line, the studio and an agent program are told the same, and the answer
    is the person's. Once it is given, the way on is the run, not a look that nobody has made yet."""
    import shutil

    pytest.importorskip("starlette.testclient")
    from .conftest import SAMPLE
    from .test_serve_api import AUTH, make_client

    root = tmp_path / "root"
    take, where = root / "harbour", root / "harbour/_rushes/talking-head"
    take.mkdir(parents=True)
    for name in ("take.mp4", "transcript.json"):
        shutil.copy2(SAMPLE / name, take / name)

    def say(*args) -> tuple[int, dict]:
        capsys.readouterr()
        try:
            rc = main([*args, "--json"])
        except SystemExit as e:
            rc = e.code
        return rc, json.loads(capsys.readouterr().out)

    def can(rows) -> dict:
        return {r["group"]: r["can_sign"] for r in rows}

    one = [str(take), "--profile", "talking-head"]
    rc, env = say("run", str(take), *SAMPLE_ARGS, *HANDS_ON)
    assert rc == 1 and (env["data"]["waits_for"], env["data"]["group"]) == ("signoff", "cut")
    only_the_cut = {"cut": True, "look": False, "package": False}
    # the command line
    shown = say("project", "show", *one)[1]["data"]
    assert shown["step"] == "draft" and "look at the cut and sign it off" in shown["next"] and shown["stopped"]["sign_off"]
    assert can(shown["signoff"]) == only_the_cut == can(say("signoff", "status", *one)[1]["data"]["groups"])
    # the studio
    c = make_client(root)
    rows = lambda: c.get("/api/takes/harbour/signoff", headers=AUTH).json()["data"]["groups"]  # noqa: E731
    assert can(rows()) == only_the_cut
    # an agent program: it is told the same, may not answer, and goes round it in no way
    with monkeypatch.context() as agent:
        agent.setenv("RUSHES_AGENT_GUARD", "1")
        told = say("project", "show", *one)[1]["data"]
        assert (told["step"], told["next"], told["agent_may_sign"]) == ("draft", shown["next"], False)
        rc, env = say("signoff", "cut", *one)
        assert rc and "an agent cannot sign off the cut here" in env["error"]["message"]
        for more in ([], ["--from", "matte"], ["--only", "render"], ["--set", "review.signoff=false"]):
            rc, env = say("run", str(take), *SAMPLE_ARGS, *more)
            assert rc == 1 and env["data"]["waits_for"] == "signoff", more
    assert not (where / "signoff.json").exists() and not (where / "out/master.mp4").exists()
    # the person signs it in the studio
    assert c.post("/api/takes/harbour/signoff/cut", json={"profile": "talking-head"}, headers=AUTH).json()["ok"]
    assert can(rows()) == only_the_cut and rows()[0]["state"] == "signed"
    shown = say("project", "show", *one)[1]["data"]
    assert shown["step"] == "run" and shown["next"].startswith("The cut is signed off.")
