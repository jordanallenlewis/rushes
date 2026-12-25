"""An update of Rushes in the middle of an edit (rushes.open_edit, #1045)."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import cache, open_edit, pipeline, signoff
from rushes.pipeline import Ctx, Stage, load_state, run
from rushes.profiles import BUILTIN, Profile

from .conftest import SAMPLE_ARGS, has_ffmpeg

STAGES = list(pipeline.STAGE_NAMES)
NAMES = ["cut", "matte", "captions", "render"]
BASE = str(BUILTIN / "base.toml")


class Desk:
    """A project of four steps (cut -> matte -> render, captions -> render) and the Rushes that works on it."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.take, self.mp, self.ran, self.build = tmp_path / "take", monkeypatch, [], "old"
        self.take.mkdir()
        self.fail: set[str] = set()
        self.values = {"cut.fade_ms": 5, "matte.enabled": True, "captions.max_chars": 30, "review.signoff": True}
        self.own: set[str] = set()  # what the person set
        self.stages = {
            "cut": self.step("cut", ["cut"], []),
            "matte": self.step("matte", ["matte"], ["work/cut.json"]),
            "captions": self.step("captions", ["captions"], ["work/cut.json", pipeline.TAKE_EDITS], edits=("captions",)),
            "render": self.step("render", ["render"], ["work/matte.json", "work/captions.json"]),
        }
        monkeypatch.setattr(pipeline, "load_stages", lambda: self.stages)
        monkeypatch.setattr(pipeline, "REGISTRY", self.stages)
        monkeypatch.setattr(pipeline, "STAGE_NAMES", NAMES)
        monkeypatch.setattr(pipeline, "stale_reason", lambda p: None)
        monkeypatch.setattr(cache, "code_fingerprint", lambda module: f"{self.build}:{module}")
        monkeypatch.setattr(signoff, "GROUPS", {"cut": ("cut",), "look": ("matte",), "package": ("captions",)})

    def step(self, name, reads, inputs, **more) -> Stage:
        def fn(ctx):
            self.ran.append(name)
            if name in self.fail:
                raise pipeline.StageFailed(f"{name} broke")
            ctx.w(f"{name}.json").write_text(json.dumps({"made by": self.build, "n": len(self.ran)}))

        return Stage(name, fn, reads, inputs, [f"work/{name}.json"], "", module="rushes.pipeline", **more)

    def ctx(self) -> Ctx:
        source = {k: "mine.toml" if k in self.own else BASE for k in self.values}
        prof = Profile(name="t", path=Path(BASE), values=dict(self.values), source=source, chain=[Path(BASE)])
        return Ctx(take=self.take, outdir=self.take / "_rushes" / "t", profile=prof)

    def go(self, **how) -> list[str]:
        """Run on; the steps that worked."""
        self.ran.clear()
        self.ok = run(self.ctx(), stop="render", **how)
        return sorted(self.ran)

    def begin(self) -> list[str]:
        """The edit up to the sign-offs before the render, with the cut signed as soon as it can be."""
        first = self.go()
        self.sign("cut")
        return sorted([*first, *self.go()])

    def sign(self, *groups: str) -> None:
        ctx = self.ctx()
        for g in groups:
            fps = signoff.fingerprints(load_state(ctx)["stages"])
            signoff.save(ctx.outdir, signoff.sign(signoff.load(ctx.outdir), g, fps, at="now"))

    def update(self, build: str = "new") -> None:
        self.build = build


@pytest.fixture
def desk(tmp_path, monkeypatch) -> Desk:
    return Desk(tmp_path, monkeypatch)


def test_an_update_between_two_signoffs_runs_no_finished_step_again(desk):
    assert desk.begin() == ["captions", "cut", "matte"] and not desk.ok  # it waits for the person before the render
    desk.update("new")
    assert desk.go() == []
    desk.sign("look")
    desk.update("newer")
    assert desk.go() == []
    desk.sign("package")
    assert desk.go() == ["render"] and desk.ok


CHANGES = {
    "a setting of the person": (lambda d: (d.own.add("matte.enabled"), d.values.update({"matte.enabled": "other"})), ["matte"]),
    "an input": (lambda d: (d.take / "_rushes/t/work/cut.json").write_text('{"cut": "by hand"}'), ["captions", "matte"]),
    "the edits": (lambda d: (d.take / "edits.json").write_text('{"captions": [{"t": 0, "text": "x"}]}'), ["captions"]),
    "the stage version": (lambda d: setattr(d.stages["matte"], "version", 2), ["matte"]),
    "an output that is gone": (lambda d: (d.take / "_rushes/t/work/captions.json").unlink(), ["captions"]),
}


@pytest.mark.parametrize("what", CHANGES)
def test_a_result_that_is_out_of_date_is_made_again(desk, what):
    """The update excuses the code, and nothing else."""
    desk.begin()
    desk.update()
    assert desk.go() == []
    change, made = CHANGES[what]
    change(desk)
    if (
        what == "an input"
    ):  # the cut itself: it is signed again. A file changed by hand is keyed by its content, whoever wrote it first
        assert set(made) <= set(desk.begin())
    else:
        assert desk.go() == made
    assert desk.go() == [], "once"


def test_a_step_the_new_version_changed_says_so(desk):
    desk.begin()
    desk.update()
    desk.stages["matte"].version = 2
    desk.go()
    lines = (desk.take / "_rushes/t/work/events.ndjson").read_text().splitlines()
    said = [e for e in map(json.loads, lines) if e["type"] == "notice"]
    assert [(e["stage"], e["message"]) for e in said] == [
        ("matte", "The update changed how this step works, so it is made again.")
    ]


def test_a_finished_edit_takes_the_new_code(desk):
    desk.values["review.signoff"] = False
    assert desk.go() == NAMES[2:3] + NAMES[:2] + NAMES[3:] and desk.ok
    desk.update()
    assert desk.go() == sorted(NAMES)


def test_an_edit_that_failed_takes_the_new_code(desk):
    """The update may be the repair, and the fault may lie in any step before the one that failed."""
    desk.values["review.signoff"] = False
    desk.fail = {"render"}
    assert "render" in desk.go() and not desk.ok
    desk.update()
    desk.fail = set()
    assert desk.go() == sorted(NAMES) and desk.ok


def test_results_of_the_edit_before_do_not_come_along(desk):
    """An open edit knows the versions that worked on it, not every version there ever was."""
    desk.values["review.signoff"] = False
    desk.go()
    desk.update("second")
    desk.values["review.signoff"] = True
    assert run(desk.ctx(), stop="cut")  # the next edit began, with the new code
    desk.sign("cut")
    desk.update("third")
    assert desk.go() == ["captions", "matte"]


def test_the_defaults_stay_those_the_edit_began_with(desk):
    desk.begin()
    desk.update()
    desk.values.update({"matte.enabled": "a new default", "captions.max_chars": 44, "captions.new": 1})
    desk.own.add("captions.max_chars")
    assert desk.go() == ["captions"]  # what the person chose counts; what the new version decides by itself does not
    assert desk.ctx().p("matte.enabled") is True and desk.ctx().p("captions.max_chars") == 44
    desk.sign(*signoff.ORDER)
    assert desk.go() == ["render"] and desk.ok
    assert desk.ctx().p("matte.enabled") == "a new default"


def test_a_setting_that_is_new_and_chosen_makes_the_step_again(desk):
    desk.begin()
    desk.update()
    desk.values["captions.new"] = 1
    desk.own.add("captions.new")
    assert desk.go() == ["captions"]


def test_another_built_in_style_is_a_choice(desk):
    """The default of a style the project no longer follows is not held on to."""
    desk.begin()
    style = str(BUILTIN / "talking-head.toml")
    prof = Profile("t", Path(style), {"matte.enabled": "new"}, {"matte.enabled": style}, [Path(style), Path(BASE)])
    assert Ctx(take=desk.take, outdir=desk.take / "_rushes" / "t", profile=prof).p("matte.enabled") == "new"


def test_an_edit_stopped_for_the_update_goes_on_where_it_was(desk):
    """After "Stop it and update", what was finished until then is finished."""
    desk.values["review.signoff"] = False
    desk.stages["captions"].fn = lambda ctx: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        desk.go(only=["cut", "captions"])
    desk.stages["captions"] = desk.step("captions", ["captions"], ["work/cut.json"])
    desk.update()
    assert desk.go() == ["captions", "matte", "render"]


# ------------------------------------------------------------------------------------------------------ before the update
def published(desk, **more) -> dict:
    """What a Rushes says its steps are made from."""
    out = {}
    for n, st in desk.stages.items():
        out[n] = {"is": f"{n} {st.version}", "reads": list(st.reads), "edits": list(st.edits), "engines": {}} | more.get(n, {})
    return out


def test_what_an_update_makes_again_is_known_before_it(desk):
    desk.own.add("captions.max_chars")
    desk.begin()
    root, ours = desk.take.parent, published(desk)
    (edit,) = open_edit.open_edits(root)
    assert (edit["take"], edit["profile"], edit["running"], edit["done"]) == ("take", "t", False, ["cut", "matte", "captions"])
    told = lambda theirs: open_edit.redone(edit, theirs, ours)  # noqa: E731
    assert told(ours) == [] and told(None) is None
    assert told(published(desk, matte={"is": "matte 2"})) == ["matte"]
    assert told(published(desk, cut={"is": "cut 2"})) == ["cut", "matte", "captions"]  # and what uses it
    # it reads one more setting: one the person chose is not known to have been followed, a default changes nothing
    assert told(published(desk, matte={"reads": ["matte", "captions"]})) == ["matte"]
    assert told(published(desk, captions={"reads": ["captions", "matte"]})) == []
    assert told(published(desk, matte={"edits": ["moves"]})) == []
    (desk.take / "edits.json").write_text('{"moves": [{"id": "x"}]}')
    assert told(published(desk, matte={"edits": ["moves"]})) == ["matte"]


def test_a_finished_edit_waits_for_no_update(desk):
    desk.values["review.signoff"] = False
    desk.go()
    assert open_edit.open_edits(desk.take.parent) == []


def test_steps_of_another_version_are_checked():
    ours = json.loads(open_edit.STEPS.read_text(encoding="utf-8"))
    assert open_edit.known_steps(ours) == ours and list(ours) == STAGES
    for bad in (None, [], {}, "x", {"cut": 1}, {"cut": {"is": 1}}, {"cut": {"is": "a", "reads": [], "edits": []}}):
        assert open_edit.known_steps(bad) is None


def test_the_published_steps_are_those_of_this_version(monkeypatch):
    """What the next update reads: `uv run python scripts/gen_steps.py` writes it. A changed line here means that an update
    makes that step again in every open edit; without one, results made by the code before stay in the video."""
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import gen_steps

    assert json.loads(open_edit.STEPS.read_text(encoding="utf-8")) == gen_steps.steps()


# --------------------------------------------------------------------------------------------- a real update, on a real edit
@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_real_update_keeps_a_real_edit(sample_run, tmp_path):
    """Two copies of Rushes with different code edit one video: the second goes on after the cut was signed off."""
    src = Path(open_edit.__file__).parents[1]
    run_dir = sample_run.take / "_rushes" / "talking-head"

    def rushes(build: Path, *argv: str) -> tuple[int, dict]:
        env = {**os.environ, "PYTHONPATH": str(build), "PYTHONDONTWRITEBYTECODE": "1"}
        got = subprocess.run([sys.executable, "-m", "rushes", *argv, "--json"], env=env, capture_output=True, text=True)
        return got.returncode, json.loads(got.stdout)

    def build(name: str) -> Path:
        shutil.copytree(src, tmp_path / name, ignore=shutil.ignore_patterns("__pycache__", "ui"))
        for file in (tmp_path / name).rglob("*.py"):
            if file.stat().st_size:
                file.write_text(file.read_text(encoding="utf-8") + f"\n# {name}\n", encoding="utf-8")
        return tmp_path / name

    old, new = build("old"), build("new")
    args = [str(sample_run.take), *SAMPLE_ARGS]
    hands_on = [*args, "--set", "review.signoff=true"]
    at = lambda: json.loads((run_dir / "state.json").read_text())  # noqa: E731
    assert rushes(old, "run", *hands_on)[0] == 1 and rushes(old, "signoff", "cut", *args[:3])[0] == 0
    assert rushes(old, "run", *hands_on)[0] == 1 and at()["stages"]["render"]["status"] == "held"
    finished = {n: r["key"] for n, r in at()["stages"].items() if r["status"] == "done"}
    assert "captions" in finished
    seen = len(at()["history"])

    assert rushes(new, "run", *hands_on)[0] == 1
    rows = at()["history"][seen:]
    assert [r["stage"] for r in rows if r["status"] == "running"] == []
    assert {n: r["key"] for n, r in at()["stages"].items() if r["status"] == "done"} == finished
    assert rushes(new, "signoff", "status", *args[:3])[1]["data"]["groups"][0]["state"] == "signed"

    # what is really out of date is made again, by the new version as by the old one
    seen = len(at()["history"])
    assert rushes(new, "run", *hands_on, "--set", "captions.max_chars=21")[0] == 1
    made = {r["stage"] for r in at()["history"][seen:] if r["status"] == "running"}
    assert "captions" in made and not made & {*signoff.GROUPS["cut"], "picture", "audio", "moves"}
