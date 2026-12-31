"""The finished video is judged once, and what is weak goes back to the draft at most once."""

import pytest

from rushes import better, copilot, draft_review, roles
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx
from rushes.profiles import load

from .test_copilot import take  # noqa: F401 - the fixture

SHOTS = {"times": [1.0], "pictures": [{"time": 1.0, "why": "a card", "view": "full"}], "cuts": [], "captions": [], "sound": {}}
WEAK = {"kind": "picture", "time": 1.0, "reason": "The card covers the face."}


@pytest.fixture
def desk(take, monkeypatch):  # noqa: F811
    folder, run, _ = take
    prof = load("talking-head", overrides=["review.rounds=5", "llm.frames=true"])
    ctx = Ctx(folder, run, prof)
    write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "failed": [], "gates": {"sound": True}})
    write_artifact(ctx.o("master.json"), "master", {"file": "out/master.mp4", "runtime": 10.0})
    ctx.o("master.mp4").write_text("film")
    seen = {"sent": [], "made": 0, "looks": [[WEAK], []]}
    monkeypatch.setattr(roles, "order", lambda cfg: ["cli:x"])
    monkeypatch.setattr(draft_review, "inputs", lambda *a: (run / "p.mp4", 10.0, [], [], {}, 0.0, {"fps": 24}))
    monkeypatch.setattr(draft_review, "evidence", lambda *a: (SHOTS, ["x"]))
    monkeypatch.setattr(draft_review, "look", lambda *a: (seen["looks"].pop(0) if seen["looks"] else [], {"seen": [[0, 2]]}))
    monkeypatch.setattr(copilot, "_direct", lambda *a: seen.update(directed=True))

    def improve(ctx, profile, cfg, side, draw, request, reload, *, rounds, **_):
        seen["sent"].append((side.findings, rounds))
        return {"rounds": [{"kept": seen.get("kept", True)}]}

    def again():
        seen["made"] += 1
        return True

    monkeypatch.setattr(better, "improve", improve)
    seen["again"] = again
    return ctx, prof, seen


def test_what_is_weak_goes_back_once(desk):
    ctx, prof, seen = desk
    assert copilot.finish(ctx, prof, seen["again"])
    assert seen["made"] == 1 and seen["sent"] == [([WEAK], copilot.SENT_BACK)] and "directed" not in seen
    said = read_artifact(ctx.o("qa.json"), "qa")["copilot"]["verdict"]
    assert said["correct"] and said["weak"] == [] and said["before"] == [WEAK], "the look and the check are told apart"


def test_nothing_better_leaves_the_video_and_says_what_is_weak(desk):
    ctx, prof, seen = desk
    seen["kept"] = False
    assert copilot.finish(ctx, prof, seen["again"]) and seen["made"] == 0
    assert read_artifact(ctx.o("qa.json"), "qa")["copilot"]["verdict"]["weak"] == [WEAK]


def test_a_video_nobody_looked_at_is_not_called_good(desk, monkeypatch, capsys):
    ctx, prof, seen = desk
    monkeypatch.setattr(roles, "order", lambda cfg: [])
    assert copilot.finish(ctx, prof, seen["again"])
    said = read_artifact(ctx.o("qa.json"), "qa")["copilot"]["verdict"]
    assert said["look"] == {} and seen["sent"] == [] and "nobody looked" in "".join(capsys.readouterr())
