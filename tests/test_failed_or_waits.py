"""A step that failed wins over a step that waits for a person, whichever came first: the run names it as the step it
ended at (the Run page, the notices and the command line follow that), and the project list says the same."""

import json
import time

import pytest

from rushes import pipeline, project_desk, signoff
from rushes.artifacts import write_artifact
from rushes.contract import RushesError
from rushes.profiles import load
from rushes.serve.app import _standing


def _until(ctx, name, status):
    for _ in range(2000):
        if pipeline.load_state(ctx)["stages"].get(name, {}).get("status") == status:
            return
        time.sleep(0.01)
    raise AssertionError(f"{name} was never {status}")


@pytest.fixture
def build(tmp_path, monkeypatch):
    """``build(first)``: a real run of the render, which is held for a sign-off, and the thumbnails, which fail."""
    take, out = tmp_path / "take", tmp_path / "take" / "_rushes" / "talking-head"
    out.mkdir(parents=True)
    done = {n: {"status": "done", "key": f"k-{n}", "at": "2026-01-01T10:00:00Z"} for n in pipeline.STAGE_NAMES}
    doc = {"take": str(take), "stages": done, "history": [], "notes": [], "files": {}}
    write_artifact(out / "state.json", "state", doc)
    pipeline.load_stages()
    ctx = pipeline.Ctx(take=take, outdir=out, profile=load("talking-head", None, None, ["review.signoff=true"]))
    gate = pipeline._signoff_gate
    monkeypatch.setattr(pipeline, "cpu_slots", lambda ctx: 4)  # both at once, on any computer

    def run(first: str | None, only=("render", "thumbnails"), error: BaseException | None = None):
        def thumbnails(c):
            if first == "render":
                _until(ctx, "render", "held")
            if first:
                raise error or RushesError("stage_failed", "no picture could be made")

        def signoffs(c):
            if first == "thumbnails":
                _until(ctx, "thumbnails", "failed")
                time.sleep(1.1)  # times are kept in whole seconds: the hold is the later one in the file too
            return gate(c)

        monkeypatch.setattr(pipeline.REGISTRY["thumbnails"], "fn", thumbnails)
        monkeypatch.setattr(pipeline, "_signoff_gate", signoffs)
        assert pipeline.run(ctx, only=list(only), force=True) is False
        events = [json.loads(x) for x in (out / "work/events.ndjson").read_text().splitlines()]
        return ctx, pipeline.load_state(ctx)["stages"], events

    run.ctx = ctx
    return run


@pytest.mark.parametrize("first", ["thumbnails", "render"])
def test_a_failure_wins_over_a_wait_in_both_orders(build, first):
    ctx, stages, events = build(first)
    ends = [(e["type"], e["stage"]) for e in events if e["type"] in ("error", "held")]
    assert sorted(ends) == [("error", "thumbnails"), ("held", "render")] and ends[0][1] == first
    assert "waits_for" not in events[-1], "it is not told as a wait"
    assert stages["render"]["status"] == "held" and stages["thumbnails"]["status"] == "failed"
    assert ctx.failed == "thumbnails" and events[-1]["failed"] == "thumbnails", "what the Run page and the notices follow"
    assert _standing(ctx.outdir) == {"status": "failed", "interrupted": False}, "what the project list says"
    got = project_desk.stopped(stages, ctx.outdir)
    assert got["stage"] == "thumbnails" and got["state"] == "failed"


def test_a_failure_of_an_older_build_does_not_hide_the_wait(build):
    build("thumbnails")
    time.sleep(1.1)
    ctx, stages, events = build(None, only=["render"])
    assert stages["thumbnails"]["status"] == "failed", "this build did not come to it"
    assert ctx.failed == "render" and events[-1]["failed"] is None and events[-1]["waits_for"] == "signoff"
    assert _standing(ctx.outdir) == {"status": "waiting", "waits_for": "signoff"}


def test_when_its_build_began_is_only_said_of_a_step_that_is_held(build, monkeypatch):
    ctx, stages, _ = build(None)
    assert stages["render"]["since"] <= stages["render"]["at"]
    ctx.no_signoff = True
    monkeypatch.setattr(pipeline.REGISTRY["render"], "fn", lambda c: None)
    assert pipeline.run(ctx, only=["render"], force=True)
    assert "since" not in pipeline.load_state(ctx)["stages"]["render"]
    assert signoff.GATED_STAGE == "render"


def test_a_stop_by_a_person_wins_too(build):
    with pytest.raises(KeyboardInterrupt):
        build("render", error=KeyboardInterrupt())
    ctx = build.ctx
    events = [json.loads(x) for x in (ctx.outdir / "work/events.ndjson").read_text().splitlines()]
    assert ctx.failed == "thumbnails" and events[-1]["failed"] == "thumbnails"
    assert _standing(ctx.outdir) == {"status": "failed", "interrupted": True}


def test_what_failed_since_the_build_began_wins():
    held = {"status": "held", "kind": "gate_failed", "error": "review.signoff is on", "at": "2026-01-01T10:00:05Z"}
    held["since"] = "2026-01-01T10:00:00Z"
    cut = {"status": "failed", "kind": "interrupted", "at": "2026-01-01T10:00:03Z"}
    assert project_desk.waits_for({"render": held, "thumbnails": cut}) is None
    assert project_desk.waits_for({"render": held, "thumbnails": {**cut, "at": "2026-01-01T09:59:59Z"}}) == "signoff"
    assert project_desk.waits_for({"render": {**held, "since": 7}}) == "signoff", "a damaged file"


@pytest.mark.parametrize("newer", [False, True])
def test_a_build_that_repaired_itself_once_is_a_whole_build(build, monkeypatch, newer):
    """The second pass starts in the middle; it counts when it followed the same approval as the first one."""
    from types import SimpleNamespace

    ctx, passes = build.ctx, []

    def one_pass(c, start, stop, force, only, **more):
        passes.append(start)
        c._shared["storyboard"] = SimpleNamespace(follows="b" if newer and len(passes) == 2 else "a")
        if len(passes) == 1:
            c._shared["qa_heal"] = {"audio": True}
        return len(passes) == 2

    monkeypatch.setattr(pipeline, "_run", one_pass)
    monkeypatch.setattr(pipeline, "_useful_heal", lambda c, heal, ran: heal)
    monkeypatch.setattr(pipeline, "_repair_changes_the_edit", lambda *a: True)
    ctx.profile = load("talking-head", None, None, None)
    assert pipeline.run(ctx) and passes == [None, "audio"]
    follows = pipeline.load_state(ctx)["stages"]["render"].get("follows")
    assert follows is None if newer else follows["rev"] == "a"
