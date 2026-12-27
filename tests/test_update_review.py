"""A build can change while a Hands-on edit is waiting for the person (#1045)."""

import dataclasses
import json

import pytest

from rushes import cache, newest, pipeline, runplan, signoff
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
    skipped = {n: {"status": "skipped"} for group in signoff.GROUPS.values() for n in group if n not in names}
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
    assert data["edits"] == [{"take": "Talk", "profile": "base", "reason": "signoff", "steps": ["transcribe"]}]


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
    assert state["edits"] == [{"take": "Talk", "profile": "base", "reason": "signoff", "steps": ["transcribe"]}]
