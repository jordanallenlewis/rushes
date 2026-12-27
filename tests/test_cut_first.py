"""Hands-on: the cut is asked for right after it is made, before anything slow, and a run that waits is no failure
(rushes.signoff, #1062)."""

import json
from pathlib import Path

import pytest

from rushes import cache, events, pipeline, signoff
from rushes.artifacts import write_artifact
from rushes.contract import RushesError
from rushes.pipeline import Ctx, Stage, load_state, run
from rushes.profiles import BUILTIN, Profile
from rushes.publish.gate import check_publishable

NAMES = ["cut", "matte", "captions", "render", "qa"]
BASE = str(BUILTIN / "base.toml")


class Desk:
    """A project of five steps (cut -> matte -> render -> qa, cut -> captions -> render)."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.take, self.mp, self.ran, self.fail = tmp_path / "take", monkeypatch, [], set()
        self.take.mkdir()
        self.values = {"cut.fade_ms": 5, "matte.enabled": True, "captions.max_chars": 30, "review.signoff": True}
        self.stages = {
            "cut": self.step("cut", ["cut"], []),
            "matte": self.step("matte", ["matte"], ["work/cut.json"]),
            "captions": self.step("captions", ["captions"], ["work/cut.json"]),
            "render": self.step("render", ["render"], ["work/matte.json", "work/captions.json"]),
            "qa": self.step("qa", ["qa"], ["work/render.json"]),
        }
        monkeypatch.setattr(pipeline, "load_stages", lambda: self.stages)
        monkeypatch.setattr(pipeline, "REGISTRY", self.stages)
        monkeypatch.setattr(pipeline, "STAGE_NAMES", NAMES)
        monkeypatch.setattr(pipeline, "stale_reason", lambda p: None)
        monkeypatch.setattr(cache, "code_fingerprint", lambda module: module)
        monkeypatch.setattr(signoff, "GROUPS", {"cut": ("cut",), "look": ("matte",), "package": ("captions",)})
        monkeypatch.setattr("rushes.kept.FREE_GB", 0)

    def step(self, name, reads, inputs) -> Stage:
        def fn(ctx):
            self.ran.append(name)
            if name in self.fail:
                raise pipeline.StageFailed(f"{name} broke")
            ctx.w(f"{name}.json").write_text(json.dumps({"n": len(self.ran), "of": [ctx.p(f"{name}.{k}") for k in ("fade_ms",)]}))
            if name == "qa":
                write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "failed": [], "warned": [], "gates": {}, "info": {}})
                ctx.o("master.mp4").write_bytes(b"video")

        return Stage(name, fn, reads, inputs, [f"work/{name}.json"], "", module="rushes.pipeline")

    @property
    def run(self) -> Path:
        return self.take / "_rushes" / "t"

    def ctx(self, **how) -> Ctx:
        prof = Profile("t", Path(BASE), dict(self.values), dict.fromkeys(self.values, BASE), [Path(BASE)])
        return Ctx(take=self.take, outdir=self.run, profile=prof, **how)

    def go(self, **how) -> list[str]:
        """Run on; the steps that worked."""
        self.ran.clear()
        self.ok = run(self.ctx(), **how)
        assert events.check_sequence(self.stream()) == []
        return sorted(self.ran)

    def sign(self, *groups: str) -> None:
        for g in groups:
            fps = signoff.fingerprints(self.records())
            signoff.save(self.run, signoff.sign(signoff.load(self.run), g, fps, at="now"))

    def records(self) -> dict:
        return load_state(self.ctx())["stages"]

    def can_sign(self) -> dict[str, bool]:
        return {r["group"]: r["can_sign"] for r in signoff.standing(self.ctx())[1]}

    def stream(self) -> list[dict]:
        return [json.loads(x) for x in (self.run / "work/events.ndjson").read_text(encoding="utf-8").splitlines()]

    def finished(self) -> None:
        """A video that is done, checked and may be published, made without questions."""
        self.values["review.signoff"] = False
        assert self.go() == sorted(NAMES)
        self.values["review.signoff"] = True
        check_publishable(self.run)


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


@pytest.mark.parametrize("schedule", ["dag", "serial"])
def test_the_cut_is_asked_for_before_the_slow_steps(desk, schedule):
    desk.values["hardware.schedule"] = schedule
    assert desk.go() == ["cut"] and not desk.ok
    desk.sign("cut")
    assert desk.go() == ["captions", "matte"] and not desk.ok
    desk.sign("look", "package")
    assert desk.go() == ["qa", "render"] and desk.ok


def test_a_change_after_the_question_makes_only_the_cut_again(desk):
    """As often as the person changes it: nothing slow is made for a cut nobody agreed to."""
    desk.go()
    for ms in (6, 7):
        desk.values["cut.fade_ms"] = ms
        assert desk.go() == ["cut"]
    desk.sign("cut")
    assert desk.go() == ["captions", "matte"]
    desk.values["cut.fade_ms"] = 8  # and a cut changed later is asked for again
    assert desk.go() == ["cut"]
    assert {r["group"]: r["state"] for r in signoff.holding(desk.ctx())}["cut"] == "stale"


def test_a_change_of_the_look_leaves_the_cut_signed(desk):
    desk.go()
    desk.sign("cut")
    desk.go()
    desk.sign("look", "package")
    desk.values["matte.enabled"] = "other"
    assert desk.go() == ["matte"] and desk.stream()[-1]["group"] == "look"


def test_nothing_is_prepared_for_steps_that_may_not_start(desk, monkeypatch):
    """No model is fetched before the question. An undone change finds the cut signed: then it is prepared, once."""
    prepared, real = [], pipeline.preflight_plan
    monkeypatch.setattr(
        pipeline, "preflight_plan", lambda ctx, stages, names: (prepared.append(list(names)), real(ctx, stages, names))[1]
    )
    desk.go()
    assert prepared == [["cut"]]
    desk.sign("cut")
    desk.go()
    desk.values["cut.fade_ms"] = 9
    assert desk.go() == ["cut"]
    prepared.clear()
    desk.values |= {"cut.fade_ms": 5, "captions.max_chars": 31}
    assert "captions" in desk.go() and "render" not in desk.ran
    assert sorted(n for names in prepared for n in names if n != "cut") == ["captions", "matte", "qa", "render"]


def test_what_cannot_be_prepared_after_the_cut_is_a_failure(desk, monkeypatch):
    """The cut is signed while the run is still going, and then a model is missing: no question is left to answer."""
    real = pipeline.preflight_plan

    def plan(ctx, stages, names):
        if "matte" in names:
            raise RushesError("missing_tool", "no model", fix="fetch it")
        return real(ctx, stages, names)

    monkeypatch.setattr(pipeline, "preflight_plan", plan)
    monkeypatch.setattr(signoff, "gate", lambda ctx, stage="render": None)
    assert "render" not in desk.go() and not desk.ok
    end = desk.stream()[-1]
    assert end["failed"] and "waits_for" not in end


def test_a_run_that_waits_is_recorded_as_waiting(desk):
    desk.go()
    said = desk.stream()
    assert not [e for e in said if e["type"] == "error"]
    held = [e for e in said if e["type"] == "held"]
    assert held and {(e["waits_for"], e["group"]) for e in held} == {("signoff", "cut")} and "cut" in held[0]["message"]
    assert (said[-1]["ok"], said[-1]["failed"], said[-1]["waits_for"], said[-1]["group"]) == (False, None, "signoff", "cut")
    assert {r["status"] for r in desk.records().values()} == {"done", "held"}
    from rushes.serve.app import _state

    assert _state(desk.run) == "waiting"


def test_an_older_failure_is_no_news_while_the_run_waits(desk):
    desk.values["review.signoff"] = False
    desk.fail = {"matte"}
    desk.go()
    desk.fail, desk.values["review.signoff"], desk.values["cut.fade_ms"] = set(), True, 9
    desk.go()
    assert not [n for n, r in desk.records().items() if r["status"] == "failed"]


def test_a_step_that_fails_after_the_question_is_a_failure(desk):
    desk.go()
    desk.sign("cut")
    desk.fail = {"captions"}
    desk.go()
    assert desk.stream()[-1]["failed"] == "captions" and "waits_for" not in desk.stream()[-1]


def test_the_look_of_the_cut_before_cannot_be_signed(desk):
    """A second version stopped at its new cut. What was made for the first one is still there, and is not of this cut."""
    desk.go()
    desk.sign("cut")
    desk.go()
    desk.sign("look", "package")
    assert desk.go() == ["qa", "render"]
    desk.values["cut.fade_ms"] = 9
    assert desk.go() == ["cut"] and desk.can_sign() == {"cut": True, "look": False, "package": False}
    desk.sign("cut")
    assert desk.can_sign() == {"cut": True, "look": False, "package": False}, "the slow steps have to work first"
    assert desk.go() == ["captions", "matte"] and desk.can_sign()["look"]


def test_an_undone_change_makes_nothing_again(desk):
    """The question was asked for the new cut; taken back, everything stands: signatures, results and the video."""
    desk.go()
    desk.sign("cut")
    desk.go()
    desk.sign("look", "package")
    desk.go()
    desk.values["cut.fade_ms"] = 9
    desk.go()
    desk.values["cut.fade_ms"] = 5
    assert desk.go() == [] and desk.ok
    check_publishable(desk.run)


# ------------------------------------------------------------------------------------- the video from before the question
def test_a_video_from_before_the_question_is_not_published(desk):
    """The person cut something private out and is asked for the new cut: the video on disk still has it."""
    desk.finished()
    desk.values["cut.fade_ms"] = 9

    def refused() -> None:
        with pytest.raises(RushesError, match="publish refused"):
            check_publishable(desk.run)

    desk.go()
    refused()
    desk.sign("cut")  # the answer alone makes no new video, and neither does a run that fails before it
    refused()
    desk.fail = {"matte"}
    desk.go()
    refused()
    desk.fail = set()
    desk.go()  # the look
    refused()
    desk.sign("look", "package")
    assert desk.go() == ["qa", "render"] and desk.ok
    check_publishable(desk.run)


def test_a_finished_video_is_asked_nothing(desk):
    """An older project, made without questions: turning them on asks only when something is to be made."""
    desk.finished()
    assert desk.go() == [] and desk.ok
    check_publishable(desk.run)


# ------------------------------------------------------------------------------------------------------ who is asked
def test_only_a_person_who_wants_to_see_the_cut_first_is_asked(desk, monkeypatch):
    desk.values["review.signoff"] = False
    assert desk.go() == sorted(NAMES)
    desk.values |= {"review.signoff": True, "cut.fade_ms": 6}
    assert run(desk.ctx(no_signoff=True))
    # an agent whose person only keeps the signatures works up to the final video
    desk.values["review.signoff"] = False
    monkeypatch.setattr("rushes.agent_rights.reserved", lambda: True)
    assert signoff.before(desk.ctx(), "matte") == () and signoff.before(desk.ctx(), "render") == signoff.ORDER


def test_a_part_of_the_steps_asks_as_well(desk):
    desk.go(stop="cut")
    assert desk.ok, "up to the cut there is no question"
    assert desk.go(only=["matte"]) == [] and desk.stream()[-1]["group"] == "cut"
    desk.sign("cut")
    assert desk.go(only=["matte"]) == ["matte"] and desk.ok


def test_a_draft_to_look_at_waits_for_nothing(desk):
    from rushes.draft import DraftCtx, SharedCtx

    for kind in (DraftCtx, SharedCtx):
        ctx = desk.ctx()
        assert pipeline._signoff_gate(kind(take=ctx.take, outdir=ctx.outdir, profile=ctx.profile), desk.stages["matte"])


def test_every_step_after_the_cut_waits():
    """The names of the real steps: none that works on the picture, the sound or the texts goes ahead."""
    from rushes.pipeline import STAGE_NAMES

    ctx = type("C", (), {"p": lambda self, k, d=None: k == "review.signoff" or d})()
    free = [n for n in STAGE_NAMES if not signoff.before(ctx, n)]
    assert free == ["ingest", "analyze", "transcribe", "retakes", "plan", "cut", "scan"]


def test_a_project_an_older_rushes_left_waiting_goes_on(desk):
    """Before, everything was made and only the render waited, for all three sign-offs at once. Nothing of it is made again."""
    desk.values["review.signoff"] = False
    desk.go(only=["cut", "matte", "captions"])
    desk.values["review.signoff"] = True
    path = desk.run / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    for record in state["stages"].values():
        for new in ("before", "pieces_kept"):
            record.pop(new, None)
    old = "review.signoff is on: cut (not signed), look (not signed), package (not signed)"
    state["stages"]["render"] = {
        "status": "held",
        "error": old,
        "kind": "gate_failed",
        "fix": "rushes signoff cut",
        "at": "2026-12-01T00:00:00Z",
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    assert desk.go() == [] and desk.stream()[-1]["group"] == "cut"
    desk.sign("cut")
    assert desk.go() == [] and desk.stream()[-1]["group"] == "look"
    desk.sign("look", "package")
    assert desk.go() == ["qa", "render"] and desk.ok
