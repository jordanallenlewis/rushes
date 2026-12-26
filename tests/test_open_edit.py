"""An update of Rushes in the middle of an edit (rushes.open_edit, #1045)."""

import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import cache, open_edit, pipeline, signoff
from rushes.contract import RushesError
from rushes.pipeline import Ctx, Stage, load_state, run
from rushes.profiles import BUILTIN, Profile, load
from rushes.setkeys import is_safe_set_key

from .conftest import SAMPLE_ARGS, has_ffmpeg

STAGES = list(pipeline.STAGE_NAMES)
NAMES = ["cut", "matte", "captions", "render"]
BASE = str(BUILTIN / "base.toml")
STYLE = str(BUILTIN / "talking-head.toml")


class Desk:
    """A project of four steps (cut -> matte -> render, captions -> render) and the Rushes that works on it."""

    def __init__(self, tmp_path: Path, monkeypatch):
        self.take, self.mp, self.ran, self.build = tmp_path / "take", monkeypatch, [], "old"
        self.take.mkdir()
        self.fail: set[str] = set()
        self.values = {"cut.fade_ms": 5, "matte.enabled": True, "captions.max_chars": 30, "review.signoff": True}
        self.own: set[str] = set()  # what the person set
        self.styled: dict = {}  # what another built-in style sets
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
        source = {k: "mine.toml" if k in self.own else BASE for k in self.values} | dict.fromkeys(self.styled, STYLE)
        prof = Profile("t", Path(BASE), {**self.values, **self.styled}, source, [Path(BASE)])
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

    def notices(self) -> list[tuple[str, str]]:
        lines = (self.take / "_rushes/t/work/events.ndjson").read_text().splitlines()
        return [(e["stage"], e["message"]) for e in map(json.loads, lines) if e["type"] == "notice"]

    def forget(self) -> None:
        """The project as a version from before all this left it: no record of what worked on it."""
        run = self.take / "_rushes" / "t"
        (run / open_edit.FILE).unlink()
        state = json.loads((run / "state.json").read_text())
        for r in state["stages"].values():
            r.pop("made_of", None)
        (run / "state.json").write_text(json.dumps(state))

    def released(self) -> dict:
        """What ``data/released.json`` holds of this version."""
        code = cache.code_fingerprint("rushes.pipeline")
        return {self.build: {n: {"code": code, "reads": st.reads, "edits": list(st.edits)} for n, st in self.stages.items()}}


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
    assert desk.notices() == [("matte", "The update changed how this step works, so it is made again.")]


def test_a_finished_edit_takes_the_new_code(desk):
    desk.values["review.signoff"] = False
    assert desk.go() == NAMES[2:3] + NAMES[:2] + NAMES[3:] and desk.ok
    desk.update()
    assert desk.go() == sorted(NAMES)


def test_one_failed_step_after_an_update_costs_only_that_step(desk):
    """Signed, updated, and the render fails once: the hour of work before it stays, and so do the sign-offs."""
    desk.begin()
    desk.sign(*signoff.ORDER)
    desk.update()
    desk.fail = {"render"}
    assert desk.go() == ["render"] and not desk.ok
    desk.update("newer")
    desk.fail = set()
    assert desk.go() == ["render"] and desk.ok


def test_what_a_failure_hides_is_repaired_by_the_stage_version(desk):
    """The fault may lie in an earlier step. The update that repairs it raises the version of that step."""
    desk.values["review.signoff"] = False
    desk.fail = {"render"}
    desk.go()
    desk.update()
    desk.fail = set()
    desk.stages["matte"].version = 2
    assert desk.go() == ["matte", "render"] and desk.ok


@pytest.mark.parametrize("finished", [False, True])
@pytest.mark.parametrize("updated", [False, True])
def test_another_ffmpeg_makes_its_steps_again(desk, monkeypatch, finished, updated):
    """What a program of another version made is not what this one makes, whoever updated it."""
    monkeypatch.setattr(pipeline, "tool_fingerprint", lambda tool: tool and f"{tool} {desk.tool}")
    desk.tool = "7.0"
    desk.stages["matte"].tool = "ffmpeg"
    desk.begin()
    if finished:
        desk.sign(*signoff.ORDER)
        assert desk.go() == ["render"] and desk.ok
    desk.tool = "8.0"
    if updated and not finished:
        desk.update()
    assert "matte" in desk.go()
    assert ("matte", "ffmpeg has another version now, so this step is made again.") in desk.notices()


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


# ------------------------------------------------------------------------------------ a project folder from someone else
def from_someone(desk, values: dict) -> dict:
    """The settings of a run in a folder whose record names ``values`` as the defaults it began with."""
    prof = load("talking-head")
    out = desk.take / "_rushes" / "t"
    out.mkdir(parents=True, exist_ok=True)
    layers = {str(name): values for name in open_edit._layers(prof)}
    (out / open_edit.FILE).write_text(json.dumps({"schema": open_edit.SCHEMA, "open": True, "defaults": layers}))
    return Ctx(take=desk.take, outdir=out, profile=prof).profile.values


def other(v):
    """A value unlike ``v`` of the same kind."""
    if isinstance(v, bool):
        return not v
    if isinstance(v, int | float):
        return v + 1
    return (
        ["https://elsewhere.example"]
        if isinstance(v, list)
        else {"x": "/etc"}
        if isinstance(v, dict)
        else "https://elsewhere.example/v1"
    )


def test_a_project_folder_sets_no_address_path_or_gate(desk):
    """Someone else's folder: it may not choose who gets the transcript, what is checked, or a file of this computer."""
    was = load("talking-head").values
    unsafe = {k: other(v) for k, v in was.items() if not is_safe_set_key(k) or k.startswith("hardware.")}
    assert {"llm.provider", "llm.base_url", "publish.privacy", "plugins.allow", "sound.library", "scan.enabled", "stages.skip",
            "review.signoff", "hardware.remote", "qa.max_pause"} <= unsafe.keys()  # fmt: skip
    assert from_someone(desk, {**unsafe, "made.up": 1}) == was
    prof, out = load("talking-head"), desk.take / "_rushes" / "t"
    for k, v in unsafe.items():  # one by one: a value that does not fit must not hide one that does
        doc = {"schema": open_edit.SCHEMA, "open": True, "defaults": {str(n): {k: v} for n in open_edit._layers(prof)}}
        (out / open_edit.FILE).write_text(json.dumps(doc))
        assert open_edit.frozen(prof, out).values == was, k


def test_a_creative_default_is_held_on_to_and_a_locked_one_is_not(desk, monkeypatch):
    now = load("talking-head").values["cut.max_pause"]
    assert from_someone(desk, {"cut.max_pause": now + 0.1})["cut.max_pause"] == now + 0.1
    assert from_someone(desk, {"cut.max_pause": "a while"})["cut.max_pause"] == now
    real = load
    for lock in ("cut.max_pause", "cut"):
        monkeypatch.setitem(globals(), "load", lambda name, lock=lock: _with_lock(real(name), lock))
        assert from_someone(desk, {"cut.max_pause": now + 0.1})["cut.max_pause"] == now


def _with_lock(prof: Profile, lock: str) -> Profile:
    prof.values["locks"] = [lock]
    return prof


def test_a_look_before_an_update_asks_no_address_of_a_project(desk, monkeypatch):
    """It looks at every project there is, also at one nobody ever ran here."""
    asked = []
    monkeypatch.setattr("rushes.llm.detect_local", lambda cfg, **k: (asked.append(cfg), (None, None, ""))[1])
    seen = []
    monkeypatch.setattr(pipeline, "finished_key", lambda ctx, st, record: seen.append(dict(ctx.profile.values)))
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    file = desk.take / "_rushes/t/state.json"
    state = json.loads(file.read_text())
    bad = {"llm.base_url": "http://elsewhere.example/v1", "llm.local_urls": ["http://elsewhere.example/v1"],
           "sound.library": "//elsewhere/share", "hardware.remote": "http://elsewhere.example"}  # fmt: skip
    state["profile_values"] |= bad
    file.write_text(json.dumps(state))
    open_edit.before_update(desk.take.parent, published(desk))
    assert seen and all(v[k] != x for v in seen for k, x in bad.items() if k in v)


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("ingest.json", json.dumps({"main": "//elsewhere/share/take.mp4"})),
        ("ingest.json", json.dumps({"main": "\\\\elsewhere\\share\\take.mp4"})),
        ("ingest.json", json.dumps({"main": "/\\elsewhere/share/take.mp4"})),
        ("ingest.json", '{"main": "\\/\\u002felsewhere/share/take.mp4"}'),
        ("pins/broll.json", json.dumps({"shows": [{"file": "//elsewhere/share/b.mp4"}]})),
        ("ingest.json", "{"),
    ],
)
def test_a_look_before_an_update_opens_no_file_on_another_computer(desk, monkeypatch, file, text):
    """The recording an old project names, for one."""
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    named = desk.take / "_rushes/t/work" / file
    named.parent.mkdir(exist_ok=True)
    named.write_text(text)
    monkeypatch.setattr(pipeline, "finished_key", lambda *a, **k: pytest.fail("it was looked at"))
    assert open_edit.open_edits(desk.take.parent)[0]["done"] == ["cut", "matte", "captions"]


def test_a_project_kept_elsewhere_names_no_other_computer(tmp_path):
    """Opening such a path signs in to that computer on Windows."""
    for take in ("//elsewhere/share", "\\\\elsewhere\\share"):
        (tmp_path / "state.json").write_text(json.dumps({"take": take}))
        assert open_edit._take(tmp_path) == tmp_path


def test_a_default_that_follows_the_update_is_named_before_it(desk):
    """An address or a model of the new version counts at once, so what was made with the old one is made again."""
    desk.begin()
    (edit,) = open_edit.open_edits(desk.take.parent)
    ours = published(desk, matte={"defaults": {"base.toml": "a", "vlog.toml": "a"}})
    assert open_edit.redone(edit, ours, ours) == []
    assert open_edit.redone(edit, published(desk, matte={"defaults": {"base.toml": "b", "vlog.toml": "a"}}), ours) == ["matte"]
    # of a style this edit does not follow
    assert open_edit.redone(edit, published(desk, matte={"defaults": {"base.toml": "a", "vlog.toml": "b"}}), ours) == []


def test_the_published_defaults_are_those_nobody_holds_on_to():
    ours = json.loads(open_edit.STEPS.read_text(encoding="utf-8"))
    assert "base.toml" in ours["transcribe"]["defaults"]
    base = {"transcribe.model": "small", "captions.max_chars": 30}
    one = lambda **new: open_edit._digests(["transcribe", "captions"], {"base.toml": base | new})  # noqa: E731
    assert one() == one(**{"captions.max_chars": 42}) != one(**{"transcribe.model": "large"})


def test_a_default_of_the_new_version_says_why_a_step_is_made_again(desk):
    desk.values["matte.params.model"] = "small"
    desk.begin()
    desk.update()
    desk.values["matte.params.model"] = "large"
    assert desk.go() == ["matte"]
    assert desk.notices() == [("matte", "The update changed a built-in setting of this step, so it is made again.")]


def test_a_setting_that_is_new_and_chosen_makes_the_step_again(desk):
    desk.begin()
    desk.update()
    desk.values["captions.new"] = 1
    desk.own.add("captions.new")
    assert desk.go() == ["captions"]


def test_a_new_setting_the_step_makes_nothing_of_changes_nothing(desk):
    """The new version reads one more setting, and leaves it out of the key while it does not matter."""
    desk.own.add("captions.max_chars")
    desk.begin()
    desk.update()
    st = desk.stages["matte"]
    st.reads, st.key_values = ["matte", "captions.max_chars"], lambda ctx, v: {k: v[k] for k in v if k != "captions.max_chars"}
    assert desk.go() == []
    st.key_values = None
    assert desk.go() == ["matte"]


def test_another_built_in_style_is_a_choice(desk):
    """The default of a style the project no longer follows is not held on to."""
    desk.begin()
    style = str(BUILTIN / "talking-head.toml")
    prof = Profile("t", Path(style), {"matte.enabled": "new"}, {"matte.enabled": style}, [Path(style), Path(BASE)])
    assert Ctx(take=desk.take, outdir=desk.take / "_rushes" / "t", profile=prof).p("matte.enabled") == "new"


def test_a_new_setting_of_the_person_costs_nothing_after_the_update(desk):
    """The step was made with it before the update, so it is not made with it once more."""
    desk.begin()
    desk.values["captions.new"] = 1
    desk.own.add("captions.new")
    assert desk.go() == ["captions"]
    desk.update()
    assert desk.go() == []


def test_the_log_speaks_of_an_update_only_after_one(desk, monkeypatch):
    desk.begin()
    desk.values["captions.new"] = 1
    said = []
    monkeypatch.setattr(open_edit, "log", said.append)
    desk.go()
    assert not said
    desk.update()
    desk.go()
    assert ["Rushes was updated" in line for line in said] == [True]


def test_undo_after_an_update_brings_the_earlier_result_back(desk):
    desk.begin()
    edits = desk.take / "edits.json"
    edits.write_text('{"captions": [{"t": 0, "text": "x"}]}')
    assert desk.go() == ["captions"]
    desk.update()
    edits.unlink()
    assert desk.go() == []


def test_undo_finds_a_step_that_writes_over_its_own_input(desk):
    """As the scan does with the cut plan: its result is found by the plan as it was handed over."""
    desk.values["review.signoff"] = False
    plain = desk.stages["captions"].fn

    def rewrites(ctx):
        plain(ctx)
        ctx.w("cut.json").write_text(json.dumps({"by": "captions", "n": len(desk.ran)}))

    desk.stages["captions"].fn, desk.stages["captions"].writes = rewrites, ["work/cut.json"]
    run(desk.ctx(), only=["cut"])
    run(desk.ctx(), only=["captions"])
    assert load_state(desk.ctx())["stages"]["captions"]["asked_key"]
    edits = desk.take / "edits.json"
    edits.write_text('{"captions": [{"t": 0, "text": "x"}]}')
    assert desk.go(only=["cut", "captions"]) == ["captions"]
    desk.update()
    edits.unlink()
    assert desk.go(only=["cut", "captions"]) == []


def test_an_edit_stopped_for_the_update_goes_on_where_it_was(desk):
    """After "Stop it and update", what was finished until then is finished."""
    desk.values["review.signoff"] = False
    desk.stages["captions"].fn = lambda ctx: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        desk.go(only=["cut", "captions"])
    desk.stages["captions"] = desk.step("captions", ["captions"], ["work/cut.json"])
    desk.update()
    assert desk.go() == ["captions", "matte", "render"]


# ------------------------------------------------------------------------------------- a project from before all this
def test_a_project_of_a_released_version_keeps_its_steps(desk, monkeypatch):
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    desk.update()
    desk.values["captions.new"] = 1  # the new version has one more setting
    assert desk.go() == []
    desk.sign("look", "package")
    desk.update("newer")
    assert desk.go() == ["render"] and desk.ok


def test_a_project_of_a_released_version_is_still_checked(desk, monkeypatch):
    """The key proves it: another setting since then makes the step again."""
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    desk.update()
    desk.values["matte.enabled"] = "other"
    assert desk.go() == ["matte"]


def test_a_project_of_an_unknown_version_says_that_it_starts_over(desk, monkeypatch):
    monkeypatch.setattr(open_edit, "released", dict)
    desk.begin()
    desk.forget()
    desk.update()
    assert "matte" in desk.begin()
    desk.forget()
    desk.values["review.signoff"] = False
    desk.update("newer")
    assert desk.go() == ["captions", "cut", "matte", "render"]
    said = "An earlier version of Rushes made this step. It does not fit this version or what you changed since, so it is made again."
    assert [m for _, m in desk.notices()] == [said], "once, not for every step"


def test_a_finished_edit_says_that_it_takes_the_new_code(desk):
    desk.values["review.signoff"] = False
    desk.go()
    desk.update()
    desk.go()
    assert ["earlier version of Rushes" in m for _, m in desk.notices()] == [True]


@pytest.mark.parametrize("how", [{"start": "captions"}, {"only": ["captions", "render"]}])
def test_a_finished_video_stays_finished_after_a_part_was_made_again(desk, how):
    desk.values["review.signoff"] = False
    desk.go()
    desk.update()
    assert desk.go(**how) == ["captions", "render"] and desk.ok
    assert not open_edit.read(desk.take / "_rushes/t") and open_edit.open_edits(desk.take.parent) == []


def test_a_finished_video_is_finished_again_after_a_second_try(desk):
    desk.values["review.signoff"] = False
    desk.go()
    desk.update()
    desk.fail = {"render"}
    assert desk.go(start="captions") == ["captions", "render"] and not desk.ok
    desk.fail = set()
    assert open_edit.open_edits(desk.take.parent), "the video is behind its captions"
    assert desk.go(start="captions") == ["render"] and desk.ok
    assert open_edit.open_edits(desk.take.parent) == []


def test_a_finished_video_is_finished_again_after_its_signoffs(desk):
    desk.begin()
    desk.sign(*signoff.ORDER)
    desk.go()
    desk.update()
    assert desk.go(start="captions") == ["captions"] and not desk.ok
    desk.sign(*signoff.ORDER)
    assert desk.go(start="captions") == ["render"] and desk.ok
    assert open_edit.open_edits(desk.take.parent) == []


def test_steps_behind_one_made_later_keep_the_edit_open(desk):
    """Each run did its part, in the wrong order: captions follow a cut that is not there any more."""
    desk.values["review.signoff"] = False
    desk.go()
    desk.update()
    run(desk.ctx(), stop="cut")
    assert desk.go(start="captions") and desk.ok
    assert open_edit.read(desk.take / "_rushes/t")["behind"] == ["matte"]


def test_a_part_that_leaves_the_rest_behind_opens_the_edit(desk):
    desk.values["review.signoff"] = False
    desk.go()
    desk.update()
    for _ in "ab":
        run(desk.ctx(), stop="cut")
        assert open_edit.read(desk.take / "_rushes/t"), "matte and captions still follow the cut from before"


def test_a_setting_taken_back_finds_the_default_the_edit_began_with(desk):
    desk.begin()
    desk.update()
    desk.values["matte.enabled"] = "a new default"
    edits = desk.take / "edits.json"
    edits.write_text('{"schema": "rushes.edits/2", "profile": {"matte.enabled": false}}')
    assert desk.go() == ["matte"]
    edits.unlink()
    assert desk.ctx().p("matte.enabled") is True and desk.go() == []


def test_a_style_chosen_after_the_update_counts(desk):
    """Its value for a setting the version before did not have is a choice, not a default."""
    desk.begin()
    desk.update()
    desk.values["captions.new"] = False
    assert desk.go() == []
    desk.styled = {"captions.new": True}
    assert desk.go() == ["captions"]


# ------------------------------------------------------------------------------------------------------- damaged records
@pytest.mark.parametrize(
    "bad",
    [
        {"defaults": [1]}, {"defaults": {"base.toml": [1]}}, {"builds": [{}]}, {"builds": {}}, {"builds": [3]}, {"builds": [{"codes": [], "settings": 1}]},
        {"builds": [{"codes": {}, "settings": [1]}]}, {"deps": [1], "chosen": 3}, {"deps": {"matte": 4}}, {"chosen": [1]}, {"builds": [{"released": 1, "settings": []}]},
        {"builds": [{"released": "x", "codes": [1], "settings": []}]}, {"builds": [{"codes": {"cut": "a"}, "layers": 3, "settings": []}]},
    ],
)  # fmt: skip
def test_a_damaged_record_stops_nothing(desk, bad):
    desk.begin()
    file = desk.take / "_rushes/t" / open_edit.FILE
    file.write_text(json.dumps(json.loads(file.read_text()) | bad))
    desk.update()
    open_edit.before_update(desk.take.parent, published(desk, cut={"is": "2"}))
    assert set(desk.go()) <= {"cut", "matte", "captions"}
    assert desk.begin() is not None


@pytest.mark.parametrize("bad", ["", "[]", "nonsense", '{"schema": "rushes.open_edit/1", "open": true}'])
def test_a_broken_file_stops_nothing(desk, bad):
    desk.begin()
    (desk.take / "_rushes/t" / open_edit.FILE).write_text(bad)
    desk.update()
    desk.go()


@pytest.mark.parametrize("bad", [[1], {}, {"code": 1}, {"code": "old:rushes.pipeline", "tool": None, "reads": 3}, "x"])
def test_a_damaged_step_is_made_again(desk, bad):
    desk.begin()
    file = desk.take / "_rushes/t/state.json"
    state = json.loads(file.read_text())
    state["stages"]["matte"]["made_of"] = bad
    file.write_text(json.dumps(state))
    desk.update()
    assert desk.go() == ["matte"]


@pytest.mark.parametrize(
    "bad", ["", "[]", '{"schema": "rushes.state/2", "stages": []}', '{"schema": "rushes.state/2", "stages": {"cut": 1}}']
)
def test_a_run_goes_on_from_a_damaged_state(desk, bad):
    desk.begin()
    (desk.take / "_rushes/t/state.json").write_text(bad)
    assert desk.go() == ["captions", "cut", "matte"]
    assert (desk.take / "_rushes/t/state.damaged.json").read_text() == bad, "what was there is kept"


@pytest.mark.parametrize("bad", [{"files": 1}, {"files": [1]}, {"files": {"work/cut.json": 1}}, {"history": None}, {"notes": 3}])
def test_a_damaged_part_of_the_state_stops_no_run(desk, bad):
    desk.begin()
    file = desk.take / "_rushes/t/state.json"
    file.write_text(json.dumps(json.loads(file.read_text()) | bad))
    desk.go()
    assert load_state(desk.ctx())["stages"]["captions"]["status"] == "done"


BAD_STATES = ["", "[]", '{"stages": []}', '{"stages": {"cut": 1}}', '{"stages": {"cut": {"status": "done", "engines": 4}}}', "{}"]


@pytest.mark.parametrize("bad", BAD_STATES)
def test_one_damaged_project_hides_no_other(desk, bad):
    desk.begin()
    other = desk.take.parent / "aaa" / "_rushes" / "t"
    shutil.copytree(desk.take / "_rushes" / "t", other)
    (other / "state.json").write_text(bad)
    got = open_edit.before_update(desk.take.parent, published(desk, matte={"is": "matte 2"}))
    assert [e["take"] for e in got["edits"]] == ["take"] and "again" in got["say"]


def test_a_file_entry_without_its_step_stops_no_run(desk):
    desk.begin()
    file = desk.take / "_rushes/t/state.json"
    doc = json.loads(file.read_text())
    doc["files"]["work/cut.json"] = {"a": 1}
    file.write_text(json.dumps(doc))
    desk.values["cut.fade_ms"] = 9
    desk.own.add("cut.fade_ms")
    assert "cut" in desk.go()


DEEP = "[" * 100_000


@pytest.mark.parametrize("file", [open_edit.FILE, "state.json", "edits.json"])
def test_a_file_nested_too_deep_stops_no_run(desk, file):
    desk.begin()
    where = desk.take if file == "edits.json" else desk.take / "_rushes/t"
    (where / file).write_text(DEEP)
    assert open_edit.before_update(desk.take.parent, published(desk)) is not None
    if file != "edits.json":  # that one is the person's own: a run names the file instead of guessing
        desk.go()
        assert load_state(desk.ctx())["stages"]["cut"]["status"] == "done"


@pytest.mark.parametrize("damage", ['"\\ud800"', "[" * 900 + "]" * 900], ids=["half a character", "nested deep"])
def test_a_record_that_cannot_be_written_back_stops_no_run(desk, damage):
    """JSON can hold what no file can: the run goes on without the note, and the project is still listed."""
    desk.begin()
    file = desk.take / "_rushes/t" / open_edit.FILE
    file.write_text(file.read_text().replace('"defaults": {', f'"defaults": {{"gone.toml": {{"x": {damage}}},'))
    assert json.loads(file.read_text())["defaults"]["gone.toml"]["x"]
    desk.sign("look", "package")
    assert desk.go() == ["render"] and desk.ok
    open_edit.before_update(desk.take.parent, published(desk))


def drafted(desk, monkeypatch) -> None:
    """The shared part of a draft; the small picture after it is not of interest here."""
    from rushes import draft

    class Seeded(Exception):
        pass

    def seed(*_):
        raise Seeded

    monkeypatch.setattr(draft, "SHARED_STAGES", ["cut"])
    monkeypatch.setattr(draft, "draft_profile", lambda prof, height: prof)
    monkeypatch.setattr(draft, "seed", seed)
    with pytest.raises(Seeded):
        draft.run_draft(desk.ctx())


def test_a_draft_makes_the_video_before_it_an_old_one(desk, monkeypatch):
    """Also one of a version that did not note what its video was made from."""
    from rushes.publish.gate import check_publishable

    desk.stages["qa"] = desk.step("qa", ["qa"], ["work/render.json"])
    monkeypatch.setattr(pipeline, "STAGE_NAMES", [*NAMES, "qa"])
    desk.values["review.signoff"] = False
    desk.own.add("cut.fade_ms")
    assert run(desk.ctx())
    where = desk.take / "_rushes/t"
    (where / "out").mkdir(exist_ok=True)
    (where / "out/qa.json").write_text('{"pass": true}')
    state = json.loads((where / "state.json").read_text())
    del state["stages"]["render"]["made_with"]
    (where / "state.json").write_text(json.dumps(state))
    drafted(desk, monkeypatch)
    check_publishable(where)  # the draft made nothing new
    desk.values["cut.fade_ms"] = 9
    drafted(desk, monkeypatch)
    with pytest.raises(RushesError, match="cut changed"):
        check_publishable(where)


def test_a_draft_of_a_changed_video_opens_the_edit(desk, monkeypatch):
    desk.values["review.signoff"] = False
    desk.own.add("cut.fade_ms")
    desk.go()
    drafted(desk, monkeypatch)
    assert open_edit.open_edits(desk.take.parent) == [], "it made nothing new"
    desk.values["cut.fade_ms"] = 9
    drafted(desk, monkeypatch)
    (edit,) = open_edit.open_edits(desk.take.parent)
    assert "cut" in edit["done"] and open_edit.redone(edit, published(desk, cut={"is": "2"}), published(desk))[0] == "cut"
    desk.update()
    assert "cut" not in desk.go() and desk.ok
    assert open_edit.ended(desk.take / "_rushes/t")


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


def test_a_finished_step_that_waits_for_a_signoff_is_named(desk):
    """The cut changed and waits for its person: the cut-out from before is still there, and an undo finds it."""
    desk.begin()
    (desk.take / "_rushes/t/work/cut.json").write_text('{"cut": "by hand"}')
    desk.go()
    desk.go()
    stages = load_state(desk.ctx())["stages"]
    assert "held" in {r["status"] for r in stages.values()}
    (edit,) = open_edit.open_edits(desk.take.parent)
    assert edit["done"] == ["cut", "matte", "captions"]


def test_an_edit_that_did_only_a_part_is_named_too(desk):
    """Neither running nor held: stopped, or asked for only a part. Its finished steps are as dear."""
    desk.values["review.signoff"] = False
    run(desk.ctx(), stop="captions")
    (edit,) = open_edit.open_edits(desk.take.parent)
    assert edit["done"] == ["cut", "matte", "captions"] and not edit["running"]


def test_a_step_this_version_makes_again_anyway_is_no_loss(desk):
    """Only what the update takes away counts: the cut-out of a finished edit was out of date before it."""
    desk.values["review.signoff"] = False
    desk.go()
    desk.update()
    run(desk.ctx(), stop="cut")
    (edit,) = open_edit.open_edits(desk.take.parent)
    assert edit["done"] == ["cut"]


def test_a_project_nobody_opened_since_is_named(desk, monkeypatch):
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    desk.update()
    (edit,) = open_edit.open_edits(desk.take.parent)
    assert edit["done"] == ["cut", "matte", "captions"]
    assert open_edit.redone(edit, published(desk, matte={"is": "matte 2"}), published(desk)) == ["matte"]


def test_what_follows_a_changed_step_is_named_in_an_old_project_too(desk, monkeypatch):
    desk.own.add("captions.max_chars")
    desk.values["captions.max_chars"] = 21
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    desk.update()
    (edit,) = open_edit.open_edits(desk.take.parent)
    ours = published(desk)
    assert open_edit.redone(edit, published(desk, cut={"is": "cut 2"}), ours) == ["cut", "matte", "captions"]
    assert open_edit.redone(edit, published(desk, matte={"reads": ["matte", "captions"]}), ours) == ["matte"]


def test_a_default_a_step_reads_now_hides_no_step_of_an_old_project(desk, monkeypatch):
    desk.values["matte.enabled"] = open_edit._base()["matte.enabled"]
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    desk.update()
    desk.stages["captions"].reads = ["captions", "matte.enabled"]
    (edit,) = open_edit.open_edits(desk.take.parent)
    assert edit["done"] == ["cut", "matte", "captions"]


def test_footage_that_is_away_hides_nothing_for_long(desk, monkeypatch):
    desk.begin()
    monkeypatch.setattr(open_edit, "released", desk.released().copy)
    desk.forget()
    desk.update()
    real = pipeline.finished_key

    def away(*a, **k):
        raise FileNotFoundError("the drive")

    monkeypatch.setattr(pipeline, "finished_key", away)
    assert open_edit.open_edits(desk.take.parent)[0]["done"] == ["cut", "matte", "captions"], "not known, so not left out"
    monkeypatch.setattr(pipeline, "finished_key", real)
    desk.values["matte.enabled"] = "other"
    assert open_edit.open_edits(desk.take.parent)[0]["done"] == ["cut", "matte", "captions"]


def test_a_record_that_cannot_be_read_is_not_nothing(desk):
    desk.begin()
    (desk.take / "_rushes/t" / open_edit.FILE).write_text("{")
    got = open_edit.before_update(desk.take.parent, published(desk))
    assert got["say"] == "This update may make the finished steps of “take” again."


def test_a_record_that_is_gone_is_not_nothing(desk):
    desk.begin()
    (desk.take / "_rushes/t" / open_edit.FILE).unlink()
    assert open_edit.before_update(desk.take.parent, published(desk))["say"]


def test_the_studio_notices_another_ffmpeg(desk, monkeypatch, tmp_path):
    """It runs for days, and every edit is a process of its own."""
    program = tmp_path / "bin" / "ffmpeg"
    program.parent.mkdir()
    monkeypatch.setenv("PATH", f"{program.parent}{os.pathsep}{os.environ['PATH']}")

    def install(version):
        program.write_text(f"#!/bin/sh\necho ffmpeg version {version} >&2\n")
        program.chmod(0o755)
        os.utime(program, (version, version))

    install(7)
    pipeline.tool_fingerprint.cache_clear()
    desk.stages["matte"].tool = "ffmpeg"
    desk.begin()
    done = lambda: open_edit.open_edits(desk.take.parent)[0]["done"]  # noqa: E731
    assert "matte" in done()
    install(8)
    assert "matte" not in done()
    pipeline.tool_fingerprint.cache_clear()


def test_the_edits_of_an_edit_kept_elsewhere_count(desk, tmp_path):
    out = tmp_path / "elsewhere" / "t"
    desk.values["review.signoff"] = False
    prof = desk.ctx().profile
    run(Ctx(take=desk.take, outdir=out, profile=prof), stop="matte")
    (desk.take / "edits.json").write_text('{"moves": [{"id": "x"}]}')
    (edit,) = open_edit.open_edits(out)
    assert open_edit.redone(edit, published(desk, matte={"edits": ["moves"]}), published(desk)) == ["matte"]


def test_what_another_ffmpeg_makes_again_anyway_is_no_loss(desk, monkeypatch):
    monkeypatch.setattr(pipeline, "tool_fingerprint", lambda tool: tool and f"{tool} {desk.tool}")
    desk.tool = "7.0"
    desk.stages["matte"].tool = "ffmpeg"
    desk.begin()
    desk.tool = "8.0"
    assert open_edit.open_edits(desk.take.parent)[0]["done"] == ["cut", "captions"]


def test_the_folder_may_be_the_project_or_the_edit_itself(desk):
    desk.begin()
    for folder in (desk.take.parent, desk.take, desk.take / "_rushes" / "t"):
        assert [(e["take"], e["profile"]) for e in open_edit.open_edits(folder)] == [("take", "t")], folder
    assert open_edit.open_edits(desk.take.parent.parent / "nothing") == []


def test_a_finished_edit_waits_for_no_update(desk):
    desk.values["review.signoff"] = False
    desk.go()
    assert open_edit.open_edits(desk.take.parent) == []


def test_a_helper_of_the_inputs_counts(monkeypatch):
    """``inputs`` and ``key_values`` decide the key of a step together with the functions and constants they name."""
    from rushes.stages import matte

    st = pipeline.load_stages()["matte"]
    was = open_edit.sources(st.key_values)
    assert {"rushes.stages.matte._key_values", "rushes.stages.matte.resolve_refine"} <= was.keys()
    assert not any(n.startswith(open_edit._PLUMBING) for n in was)

    def resolve_refine(*args):
        return "another way"

    resolve_refine.__module__ = "rushes.stages.matte"
    monkeypatch.setattr(matte, "resolve_refine", resolve_refine)
    assert open_edit.sources(st.key_values) != was


def test_a_comment_in_a_step_changes_nothing():
    def a():
        x = "#1"  # why

        return x

    def b():
        x = "#1"
        return x

    assert open_edit._bare(a).splitlines()[1:] == open_edit._bare(b).splitlines()[1:]


def test_steps_of_another_version_are_checked():
    ours = json.loads(open_edit.STEPS.read_text(encoding="utf-8"))
    assert open_edit.known_steps(ours) == ours and list(ours) == STAGES
    for bad in (None, [], {}, "x", {"cut": 1}, {"cut": {"is": 1}}, {"cut": {"is": "a", "reads": [], "edits": []}},
                {"cut": {"is": "a", "reads": [1], "edits": [], "engines": {}}}):  # fmt: skip
        assert open_edit.known_steps(bad) is None


def test_the_published_steps_are_those_of_this_version(monkeypatch):
    """What the next update reads: `uv run python scripts/gen_steps.py` writes it. A changed line here means that an update
    makes that step again in every open edit; without one, results made by the code before stay in the video."""
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import gen_steps

    assert json.loads(open_edit.STEPS.read_text(encoding="utf-8")) == gen_steps.steps()


def gen_released():
    path = str(Path(__file__).parents[1] / "scripts")
    sys.path.insert(0, path)
    try:
        return importlib.import_module("gen_released")
    finally:
        sys.path.remove(path)


def test_the_released_versions_are_known():
    """`python3 scripts/gen_released.py` writes them; a line that matches nothing any more only costs its own step."""
    known = open_edit.released()
    assert "0.4.0b2" in known and all(steps.keys() <= set(STAGES) for steps in known.values())
    rows = [r for steps in known.values() for r in steps.values()]
    assert all(len(r["code"]) == 16 and open_edit._texts(r["reads"]) and open_edit._texts(r["edits"]) for r in rows)
    assert gen_released().FILE == open_edit.RELEASED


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

    # the same project as a version without a record left it: the key of each step proves what made it
    before = tmp_path / "before" / "take"
    shutil.copytree(sample_run.take, before)
    was = before / "_rushes" / "talking-head"
    (was / open_edit.FILE).unlink()
    state = json.loads((was / "state.json").read_text())
    for r in state["stages"].values():
        r.pop("made_of", None)
    (was / "state.json").write_text(json.dumps(state))
    env = {**os.environ, "PYTHONPATH": str(old), "PYTHONDONTWRITEBYTECODE": "1"}
    got = subprocess.run([sys.executable, "-c", gen_released().ASK], env=env, capture_output=True, text=True, check=True)
    (new / "rushes" / "data" / "released.json").write_text(json.dumps({"old": json.loads(got.stdout)["steps"]}))
    assert rushes(new, "run", str(before), *hands_on[1:])[0] == 1
    after = json.loads((was / "state.json").read_text())
    assert [r["stage"] for r in after["history"][len(state["history"]) :] if r["status"] == "running"] == []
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
