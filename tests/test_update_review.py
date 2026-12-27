"""A build can change while a Hands-on edit is waiting for the person (#1045)."""

import dataclasses
import json
import os
import time

import pytest

from rushes import cache, draft, newest, pipeline, projects, runplan, signoff
from rushes.artifacts import write_artifact
from rushes.cache import RunLock
from rushes.cli import main
from rushes.engines import BoundEngine, Engines
from rushes.engines.depth import flat
from rushes.lease import STUDIO_ENV
from rushes.profiles import load
from rushes.sched import Placement


@pytest.fixture
def edit(tmp_path, monkeypatch):
    """Real stage keys, outputs, run locks and review gates. Stand-ins do no media or device work."""
    take = tmp_path / "Talk"
    take.mkdir()
    (take / "input.txt").write_text("first")
    out = take / "_rushes" / "base"
    source = tmp_path / "edit_build.py"
    source.write_text("BUILD = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    calls = []

    def make(ctx):
        calls.append(ctx.stage)
        ctx.w(f"{ctx.stage}.txt").write_text("done")

    names = ["transcribe", "bokeh", "captions", "render"]
    skipped = {n: {"status": "skipped"} for n in pipeline.STAGE_NAMES if n not in names}
    state = {"take": str(take), "profile": "base", "stages": skipped, "history": [], "files": {}, "notes": []}
    write_artifact(out / "state.json", "state", state)
    needs = {"transcribe": ["<take>/input.txt"], "bokeh": ["work/transcribe.txt"], "render": ["work/bokeh.txt"]}
    for name in names:
        reads = ["captions.max_chars"] if name == "captions" else []
        stage = pipeline.Stage(name, make, reads, needs.get(name, []), [f"work/{name}.txt"], "", module="edit_build")
        monkeypatch.setitem(pipeline.REGISTRY, name, stage)
    # Exercise the recorded engine path too, without probing or running an engine.
    pipeline.REGISTRY["bokeh"].engine = "depth"
    monkeypatch.setattr(Engines, "select", lambda *a, **kw: BoundEngine(flat, ("cpu",)))
    monkeypatch.setattr(runplan, "Inventory", lambda ctx: None)
    monkeypatch.setattr(runplan, "begin", lambda *a, **kw: None)
    monkeypatch.setattr(pipeline, "preflight_plan", lambda *a: {})
    monkeypatch.setattr(pipeline, "placement", lambda *a: Placement("cpu", 0.0))
    monkeypatch.setenv("RUSHES_UNDO_CACHE_GB", "0")

    def run(*settings, wait="signoff", folder=take):
        options = ["review.signoff=true", "hardware.utilization=false", "bokeh.enabled=true"]
        profile = load("base", hardware="cpu", overrides=[*options, *settings])
        ctx = pipeline.Ctx(folder, folder / "_rushes" / "base", profile, serial=True)
        calls.clear()
        try:
            ok = pipeline.run(ctx, only=names)
            assert ok is (wait is None)
            if wait:
                assert ctx.events.waits_for(ctx.failed)["waits_for"] == wait
        finally:
            ctx.events.close()
        return ctx

    return run, calls, source


def test_update_between_two_signoffs_runs_no_finished_step_again(edit):
    run, calls, source = edit
    ctx = run()
    done = calls.copy()
    assert "transcribe" in done and "bokeh" in done
    before = signoff.fingerprints(pipeline.load_state(ctx)["stages"])
    assert pipeline.load_state(ctx)["stages"]["bokeh"]["chosen"]["engine"] == "depth/flat"

    for group in signoff.ORDER:
        assert signoff.holding(ctx)[0]["group"] == group
        signoff.save(ctx.outdir, signoff.sign(signoff.load(ctx.outdir), group, before, at="now"))
        if group == "cut":
            source.write_text("BUILD = 200\n")
            assert pipeline.cache_key(ctx, pipeline.REGISTRY["transcribe"]) != before["transcribe"]
        last = group == "package"
        ctx = run(wait=None if last else "signoff")
        assert calls == (["render"] if last else [])
        assert signoff.fingerprints(pipeline.load_state(ctx)["stages"]) == before
        assert bool(newest.pending_edits(ctx.take)) is not last

    # A new edit follows the current build again.
    run()
    assert calls == done


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize(
    "codes",
    [
        ("40bb5c0b38dd46ec",) * 3,  # 651c06a50
        ("40bb5c0b38dd46ec",) * 3,  # 651c06a50
        ("f74da0ee4c10af6d",) * 3,  # 882f21a9c
        ("f39854b2a385b4df",) * 3,  # 671a81f0a
        ("5d18ae5577bb098b",) * 3,  # 2cc453fdd
        ("7109509a3a23995b", "7109509a3a23995b", "37c660ab93988671"),  # 40005ad76
        ("1f16a95299ade4c4", "1f16a95299ade4c4", "6affd81753f01efd"),  # 0.4.0-beta.2
        ("7b3bb6d5fca3ddf8", "fefbcdb114d8ec1f", "22cf98d85eb740c6"),  # 0.4.0-beta.1
    ],
)
def test_first_update_while_waiting_for_look(edit, monkeypatch, changed, codes):
    run, calls, _ = edit
    stages = ("transcribe", "bokeh", "captions")
    for name in stages:
        pipeline.REGISTRY[name].module = f"rushes.stages.{name}"
    with monkeypatch.context() as old:
        fingerprints = dict(zip(stages, codes))
        old.setattr(cache, "code_fingerprint", lambda module: fingerprints.get(module.split(".")[-1], "old"))
        ctx = run()
        keys = signoff.fingerprints(pipeline.load_state(ctx)["stages"])
        signoff.save(ctx.outdir, signoff.sign({}, "cut", keys, at="now"))
        ctx = run()
    assert signoff.holding(ctx)[0]["group"] == "look"
    state = pipeline.load_state(ctx)
    for record in state["stages"].values():
        record.pop("code", None)
        record.pop("waits_for", None)
    pipeline.state_path(ctx).write_text(json.dumps(state))
    signoff.save(ctx.outdir, signoff.sign(signoff.load(ctx.outdir), "look", keys, at="now"))
    ctx = run(*(["captions.max_chars=17"] if changed else []))
    assert calls == (["captions"] if changed else [])
    if not changed:
        assert signoff.holding(ctx)[0]["group"] == "package"
        signoff.save(ctx.outdir, signoff.sign(signoff.load(ctx.outdir), "package", keys, at="now"))
        run(wait=None)
        assert calls == ["render"]


def test_storyboard_stop_also_preserves_the_light_steps(edit, monkeypatch):
    run, calls, source = edit
    ctx = run("review.storyboard=ask", wait="storyboard")
    light = calls.copy()
    assert "transcribe" in light
    assert newest.pending_edits(ctx.take)[0]["reason"] == "storyboard"
    source.write_text("BUILD = 22\n")
    monkeypatch.setenv(STUDIO_ENV, "1")  # only the person takes the question back (#1119): in the studio
    run("review.storyboard=off")
    assert "bokeh" in calls and not set(calls).intersection(light)


def _sign_all(ctx):
    keys = signoff.fingerprints(pipeline.load_state(ctx)["stages"])
    for group in signoff.ORDER:
        signoff.save(ctx.outdir, signoff.sign(signoff.load(ctx.outdir), group, keys, at="now"))


def _breaks(*ctx):
    raise pipeline.StageFailed("the disk is full")


def _run_that_fails(run, monkeypatch, name, *settings):
    with monkeypatch.context() as broken:
        broken.setattr(pipeline.REGISTRY[name], "fn", _breaks)
        with pytest.raises(AssertionError):  # ``run`` expects it to finish
            run(*settings, wait=None)


def test_a_render_that_fails_after_the_last_signoff_does_not_start_the_edit_over(edit, monkeypatch):
    run, calls, source = edit
    ctx = run()
    _sign_all(ctx)
    source.write_text("BUILD = 22\n")
    _run_that_fails(run, monkeypatch, "render")
    assert pipeline.load_state(ctx)["stages"]["render"]["status"] == "failed" and not calls
    source.write_text("BUILD = 333\n")  # and another update on top
    run(wait=None)
    assert calls == ["render"]


def test_a_step_that_fails_after_the_storyboard_was_approved_keeps_the_ones_before_it(edit, monkeypatch):
    run, calls, source = edit
    ctx = run()
    (ctx.outdir / "signoff.json").unlink(missing_ok=True)
    state = pipeline.load_state(ctx)
    state["stages"]["render"] = {"status": "failed"}
    pipeline.state_path(ctx).write_text(json.dumps(state))
    assert not pipeline._under_review(ctx, state["stages"])
    (ctx.outdir / "storyboard.json").write_text("{}")
    assert pipeline._under_review(ctx, state["stages"])
    state["stages"]["render"] = {"status": "done", "key": "x"}
    assert not pipeline._under_review(ctx, state["stages"])


@pytest.mark.parametrize("group", ["qa", "shorts"])
def test_a_step_after_the_render_that_fails_does_not_undo_the_signoffs(edit, monkeypatch, group):
    run, calls, source = edit
    ctx = run()
    _sign_all(ctx)
    run(wait=None)
    state = pipeline.load_state(ctx)
    state["stages"][group] = {"status": "failed", "error": "the disk is full"}
    pipeline.state_path(ctx).write_text(json.dumps(state))
    source.write_text("BUILD = 22\n")
    run(wait=None)
    assert not calls and not signoff.holding(ctx)


def test_a_run_that_ended_with_the_render_is_not_finished_yet(edit):
    run, calls, source = edit
    ctx = run()
    _sign_all(ctx)
    run(wait=None)
    state = pipeline.load_state(ctx)
    del state["stages"]["qa"]
    pipeline.state_path(ctx).write_text(json.dumps(state))
    source.write_text("BUILD = 22\n")
    run(wait=None)
    assert not calls and not signoff.holding(ctx)


def test_a_draft_between_two_signoffs_keeps_what_is_signed(edit, monkeypatch):
    run, calls, source = edit
    ctx = run()
    _sign_all(ctx)
    source.write_text("BUILD = 22\n")
    monkeypatch.setattr(draft, "SHARED_STAGES", ["transcribe"])
    monkeypatch.setattr(draft, "seed", _breaks)  # the rest of a draft is made in a folder of its own
    calls.clear()
    with pytest.raises(pipeline.StageFailed, match="disk is full"):
        draft.run_draft(ctx)
    assert not calls and not signoff.holding(ctx)


def test_an_edit_nobody_reviews_follows_the_new_build(edit, monkeypatch):
    """Only what a person is approving is held to the build that made it."""
    run, calls, source = edit
    run("review.signoff=false", wait=None)
    done = calls.copy()
    pipeline.REGISTRY["render"].version += 1
    _run_that_fails(run, monkeypatch, "render", "review.signoff=false")
    assert not calls  # the same build: nothing before the render again
    source.write_text("BUILD = 22\n")
    run("review.signoff=false", wait=None)
    assert calls == done


def test_a_finished_video_follows_the_new_build(edit):
    run, calls, source = edit
    ctx = run()
    done = calls.copy()
    _sign_all(ctx)
    run(wait=None)
    source.write_text("BUILD = 22\n")
    run()
    assert calls == done


def test_a_result_that_really_changed_runs_again_with_all_that_is_made_from_it(edit):
    """The version of a step says that its old result is no good; what it made then decides about the steps after it."""
    run, calls, source = edit
    ctx = run()
    _sign_all(ctx)
    source.write_text("BUILD = 22\n")
    pipeline.REGISTRY["transcribe"].version += 1
    made = pipeline.REGISTRY["transcribe"].fn
    pipeline.REGISTRY["transcribe"].fn = lambda ctx: (made(ctx), ctx.w("transcribe.txt").write_text("other words"))
    ctx = run()
    assert calls == ["transcribe", "bokeh"]
    assert {b["group"] for b in signoff.holding(ctx)} == {"cut", "look"}  # signed for what is not there any more


def test_update_keeps_a_fallback_only_while_the_planned_worker_is_still_busy(edit, monkeypatch):
    run, calls, source = edit
    monkeypatch.setattr(pipeline, "_ran_engine_fp", lambda ctx, st, info: "fallback" if st.name == "bokeh" else None)
    monkeypatch.setattr(pipeline, "_planned_worker_busy", lambda *a: True)
    run()
    source.write_text("BUILD = 22\n")
    run()
    assert not calls
    monkeypatch.setattr(pipeline, "_planned_worker_busy", lambda *a: False)
    run()
    assert calls == ["bokeh"]


@pytest.mark.parametrize("change", ["version", "engine", "tool", "missing", "corrupt", "setting", "input", "legacy"])
def test_review_never_excuses_invalid_work(edit, change, monkeypatch):
    run, calls, source = edit
    if change == "tool":
        pipeline.REGISTRY["captions"].tool = "captions-tool"
        monkeypatch.setattr(pipeline, "tool_fingerprint", lambda tool: "one" if tool else None)
    ctx = run()
    source.write_text("BUILD = 22\n")
    overrides = []
    expected = ["captions"]
    if change == "version":
        pipeline.REGISTRY["captions"].version += 1
    elif change == "engine":
        monkeypatch.setattr(flat, "manifest", dataclasses.replace(flat.manifest, version="next"))
        expected = ["bokeh"]
    elif change == "tool":
        monkeypatch.setattr(pipeline, "tool_fingerprint", lambda tool: "two" if tool else None)
    elif change == "missing":
        ctx.w("captions.txt").unlink()
    elif change == "corrupt":
        monkeypatch.setattr(pipeline, "stale_reason", lambda path: "corrupt" if path.name == "captions.txt" else None)
    elif change == "setting":
        overrides.append("captions.max_chars=17")
    elif change == "input":
        (ctx.take / "input.txt").write_text("changed")
        expected = ["transcribe", "bokeh"]
    else:
        state = pipeline.load_state(ctx)
        del state["stages"]["captions"]["code"]
        pipeline.state_path(ctx).write_text(json.dumps(state))
    ctx = run(*overrides)
    assert calls == expected
    for name in expected:
        assert pipeline.load_state(ctx)["stages"][name]["key"] == pipeline.cache_key(ctx, pipeline.REGISTRY[name])


def test_update_waits_for_the_lock_then_the_signoff(tmp_path, capsys, monkeypatch):
    out = tmp_path / "Talk" / "_rushes" / "base"
    args = ["update", "--root", str(tmp_path)]
    monkeypatch.setattr(newest, "method", lambda: "pip")
    monkeypatch.setattr(newest, "_saved", dict)
    monkeypatch.setattr(newest, "_ask", lambda: pytest.fail("checked for an update during review"))
    with RunLock(out):
        assert main([*args, "--json"]) == 0
        assert json.loads(capsys.readouterr().out)["data"]["edits"][0]["reason"] == "running"
        stages = {"transcribe": {"status": "done"}, "bokeh": {"status": "done"}, "render": {"status": "held"}}
        (out / "state.json").write_text(json.dumps({"stages": stages}))
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "Update after this edit" in text and "Talk (base)" in text and "transcribe, bokeh" in text
    assert "pip install" not in text
    stages["render"]["status"] = "done"
    (out / "state.json").write_text(json.dumps({"stages": stages}))
    monkeypatch.setattr(newest, "check", lambda: newest.state() | {"newest": "9.0.0", "newer": True})
    assert main(args) == 0
    assert "pip install" in capsys.readouterr().out


@pytest.mark.parametrize("resume", [False, True])
def test_update_names_the_renamed_project_at_signoff(edit, tmp_path, capsys, resume):
    run, _, _ = edit
    ctx = run()
    renamed = ctx.take.rename(tmp_path / "Greenhouse")
    if resume:
        run(folder=renamed)
    assert main(["update", "--root", str(tmp_path)]) == 0
    text = capsys.readouterr().out
    assert "Greenhouse (base)" in text and "Talk (base)" not in text


def _names(root):
    return [(e["take"], e["name"], e["profile"]) for e in newest.pending_edits(root)]


@pytest.mark.parametrize("sign", ["recording.mp4", "_rushes/start.json"])
def test_a_renamed_project_without_a_record_of_its_run_has_its_new_name(edit, tmp_path, sign):
    """The record of the run (work/events.ndjson) is gone, or an older Rushes wrote none."""
    run, _, _ = edit
    ctx = run()
    ctx.w("events.ndjson").unlink()
    (ctx.take / sign).write_text("{}")
    ctx.take.rename(tmp_path / "Greenhouse")
    assert _names(tmp_path) == [("Greenhouse", "Greenhouse", "base")]


def test_a_run_folder_renamed_with_its_project_has_the_new_name(edit, tmp_path):
    run, _, _ = edit
    ctx = run()
    (ctx.outdir).rename(ctx.outdir.parent / "second")
    ctx.take.rename(tmp_path / "Greenhouse")
    assert _names(tmp_path) == [("Greenhouse", "Greenhouse", "base")]


@pytest.mark.parametrize("out", ["Talk/Custom edit", "Exports/First"])
def test_a_custom_output_of_a_renamed_project_has_the_new_name(tmp_path, out):
    """Inside the project the folder of today counts, elsewhere the newest run (state.json keeps the first name)."""
    folder, inside = tmp_path / out, out.startswith("Talk/")
    (folder / "work").mkdir(parents=True)
    stages = {"render": {"status": "held", "waits_for": "signoff"}}
    state = {"schema": pipeline.STATE_SCHEMA, "take": "/films/Talk", "profile": "base", "stages": stages}
    (folder / "state.json").write_text(json.dumps(state))
    take = "/films/Talk" if inside else "/films/Greenhouse"
    start = {"type": "run_start", "take": take, "outdir": f"/films/{out}"}
    (folder / "work/events.ndjson").write_text(json.dumps(start) + "\n")
    if inside:
        (tmp_path / "Talk").rename(tmp_path / "Greenhouse")
    assert _names(tmp_path) == [("Greenhouse", "Greenhouse", "base")]


def test_a_run_put_beside_another_project_keeps_the_name_of_its_own(tmp_path):
    folder = tmp_path / "Exports/_rushes/base"
    (folder / "work").mkdir(parents=True)
    (tmp_path / "Exports/other.mp4").write_text("x")
    stages = {"render": {"status": "held", "waits_for": "signoff"}}
    state = {"schema": pipeline.STATE_SCHEMA, "take": "/films/Talk", "profile": "base", "stages": stages}
    (folder / "state.json").write_text(json.dumps(state))
    start = {"type": "run_start", "take": "C:\\films\\Talk", "outdir": "C:\\films\\Exports\\_rushes\\base"}
    (folder / "work/events.ndjson").write_text(json.dumps(start) + "\n")
    assert _names(tmp_path) == [("Talk", "Talk", "base")]


def test_update_calls_a_project_what_the_studio_calls_it(edit, tmp_path, capsys):
    run, _, _ = edit
    ctx = run()
    projects.rename(ctx.take, "base", "My garden film")
    assert _names(tmp_path) == [("Talk", "My garden film", "base")]
    assert main(["update", "--root", str(tmp_path)]) == 0
    assert "My garden film (base) is still in progress" in capsys.readouterr().out
    ctx.take.rename(tmp_path / "Greenhouse")
    assert _names(tmp_path) == [("Greenhouse", "My garden film", "base")]


def test_a_review_left_alone_for_a_week_holds_no_update_back(edit, tmp_path):
    run, calls, source = edit
    ctx = run()
    old = time.time() - 8 * 24 * 3600
    for name in ("state.json", "signoff.json"):
        if (ctx.outdir / name).exists():
            os.utime(ctx.outdir / name, (old, old))
    assert newest.pending_edits(tmp_path) == []
    (ctx.take / "edits.json").write_text("{}")
    assert len(newest.pending_edits(tmp_path)) == 1  # the person works on it
    os.utime(ctx.take / "edits.json", (old, old))
    with RunLock(ctx.outdir):
        assert [e["reason"] for e in newest.pending_edits(tmp_path)] == ["running"]  # but one that goes on does
    signoff.save(ctx.outdir, signoff.sign({}, "cut", signoff.fingerprints(pipeline.load_state(ctx)["stages"]), at="now"))
    assert len(newest.pending_edits(tmp_path)) == 1  # a person went on with it
    source.write_text("BUILD = 22\n")
    run()
    assert not calls  # and its steps were kept all the while


def test_a_draft_that_runs_is_one_edit(edit, tmp_path):
    run, _, _ = edit
    ctx = run()
    inner = ctx.outdir / "work/draft"
    inner.mkdir(parents=True)
    (inner / "state.json").write_text((ctx.outdir / "state.json").read_text())
    with RunLock(ctx.outdir), RunLock(inner):
        assert _names(tmp_path) == [("Talk", "Talk", "base")]


def test_a_run_the_studio_started_behind_a_link_is_waited_for(tmp_path):
    (tmp_path / "Exports/Talk/out/base").mkdir(parents=True)
    (tmp_path / "Exports/Talk/out/base/state.json").write_text("{}")  # another run whose folders have the same names
    assert newest.pending_edits(tmp_path, {("Talk", "base")}) == [
        {"take": "Talk", "name": "Talk", "profile": "base", "reason": "running", "steps": []}
    ]


def test_a_record_nobody_can_read_does_not_stop_the_look(edit, tmp_path):
    run, _, _ = edit
    ctx = run()
    ctx.w("events.ndjson").write_text("[" * 200_000)
    (tmp_path / "Other/_rushes/base").mkdir(parents=True)
    (tmp_path / "Other/_rushes/base/state.json").write_text("[" * 200_000)
    assert [p for _, _, p in _names(tmp_path)] == ["base"]


@pytest.mark.parametrize(
    "path",
    [
        "Talk/_rushes/base",
        "Exports/_rushes/base",
        "Export",
        "Talk/Custom edit",
        ".",
        "out/Talk",
        "Talk/_rushes",
        "Talk/_rushes/Exports",
        "Talk/_rushes/Exports/First",
    ],
)
def test_update_checks_both_levels_and_custom_outputs(tmp_path, capsys, monkeypatch, path):
    (tmp_path / "_rushes").mkdir()
    (tmp_path / "state.json").write_text("{}")
    out = tmp_path / path
    out.mkdir(parents=True, exist_ok=True)
    stages = {"transcribe": {"status": "done"}, "render": {"status": "held", "waits_for": "signoff"}}
    state = {"schema": pipeline.STATE_SCHEMA, "take": str(tmp_path / "Talk"), "profile": "base", "stages": stages}
    (out / "state.json").write_text(json.dumps(state))
    monkeypatch.setattr(newest, "check", lambda: newest.state() | {"newer": True, "command": "install"})
    assert main(["update", "--root", str(tmp_path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert not data["command"]
    assert data["edits"] == [{"take": "Talk", "name": "Talk", "profile": "base", "reason": "signoff", "steps": ["transcribe"]}]


def test_update_counts_parent_child_and_custom_lock_but_not_trash(tmp_path):
    stages = {"render": {"status": "held", "waits_for": "signoff"}}
    for path in ("_rushes/base", "Talk/_rushes/base", "Talk/_rushes/.trash/gone", "Talk/_rushes/.stages/transcribe"):
        out = tmp_path / path
        out.mkdir(parents=True)
        (out / "state.json").write_text(json.dumps({"schema": pipeline.STATE_SCHEMA, "stages": stages}))
    with RunLock(tmp_path / "Exports/Talk draft"):
        pending = newest.pending_edits(tmp_path)
        assert sorted(e["reason"] for e in pending) == ["running", "signoff", "signoff"]
    assert {e["take"] for e in newest.pending_edits(tmp_path)} == {tmp_path.name, "Talk"}


def test_update_rechecks_after_looking_up_the_release(tmp_path, capsys, monkeypatch):
    take = tmp_path / "Talk"
    take.mkdir()

    def check():
        # The check started with an empty take, but the edit reached a review stop before it returned.
        out = take / "_rushes" / "base"
        out.mkdir(parents=True)
        stages = {"transcribe": {"status": "done"}, "render": {"status": "held", "waits_for": "signoff"}}
        (out / "state.json").write_text(json.dumps({"stages": stages}))
        return {"newer": True, "command": "install"}

    monkeypatch.setattr(newest, "check", check)
    assert main(["update", "--root", str(take), "--json"]) == 0
    state = json.loads(capsys.readouterr().out)["data"]
    assert state["how"] == "Update after this edit" and not state["command"]
    assert state["edits"] == [{"take": "Talk", "name": "Talk", "profile": "base", "reason": "signoff", "steps": ["transcribe"]}]
