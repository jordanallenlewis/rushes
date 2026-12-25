"""`rushes publish --short N` sends only a Short that belongs to the edit as it is now (#1115)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
from pathlib import Path

import pytest

from rushes import pipeline
from rushes.cli import main
from rushes.profiles import load

P = "talking-head"


class Finished:
    """A take whose every step is finished: small stand-in files, with the keys the runner itself gives them."""

    def __init__(self, take):
        self.take, self.run = take, take / "_rushes" / P

    def ctx(self, **values):
        return pipeline.Ctx(self.take, self.run, load(P, [], None, [f"{k}={v}" for k, v in values.items()]))

    def finish(self, *only, but=(), given=None, **values):
        """What a run does: a step whose key is still right is left alone, every other one is made again."""
        ctx, stages = self.ctx(**values), pipeline.load_stages()
        ctx._shared["given"] = given or {"set": [], "hardware": None}
        deps, order = pipeline.stage_graph(ctx.profile, stages), []

        def add(n):
            if n not in order:
                for d in sorted(deps[n]):
                    add(d)
                order.append(n)

        for n in pipeline.STAGE_NAMES:
            add(n)
        made = []
        for n in order:
            rec = pipeline.load_state(ctx)["stages"].get(n, {})
            if n in but or (only and n not in only) or (n not in only and rec.get("key") == pipeline.cache_key(ctx, stages[n])):
                continue
            made.append(n)
            before = pipeline._snapshot(ctx)
            for rel in stages[n].outputs:
                (self.run / rel).parent.mkdir(parents=True, exist_ok=True)
                (self.run / rel).write_text(json.dumps({"by": n, "n": len(pipeline.load_state(ctx)["history"])}))
            if n == "qa":
                (self.run / "out/qa.json").write_text('{"pass": true}')
            if n == "package":
                meta = {"video": str(self.run / "out/master.mp4"), "snippet": {"title": "The film", "description": "d"}}
                (self.run / "out/meta.json").write_text(json.dumps(meta))
            if n == "shorts":
                self.shorts(2)
            key = pipeline.cache_key(ctx, stages[n])
            pipeline.mark(ctx, n, "done", key=key, inputs=pipeline._run_inputs(ctx, stages[n]))
            pipeline._record_produced(ctx, n, key, before, stages[n])
        return made

    def shorts(self, n):
        items = []
        for k in range(1, n + 1):
            f = self.run / f"out/short_{k}.mp4"
            f.write_bytes(b"clip" * k + os.urandom(4))
            items.append({"file": str(f), "title": f"Clip {k}", "text": f"Words of clip {k}.", "t0": 0.0, "t1": 1.0, "dur": 1.0})
        (self.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": items}))

    def edits(self, **sections):
        (self.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **sections}))

    def state(self, change):
        doc = json.loads((self.run / "state.json").read_text())
        change(doc)
        (self.run / "state.json").write_text(json.dumps(doc))


@pytest.fixture(scope="module")
def _base(tmp_path_factory):
    take = tmp_path_factory.mktemp("shorts") / "my take"
    shutil.copytree(Path(__file__).parents[1] / "examples" / "sample-take", take)
    Finished(take).finish()
    return take


@pytest.fixture
def project(_base, tmp_path):
    take = tmp_path / "my take"
    shutil.copytree(_base, take)  # times kept
    return Finished(take)


@pytest.fixture
def sent(monkeypatch):
    """What an upload would have sent."""
    got = []

    def upload(meta, privacy=None, confirm_public=False, service=None):
        got.append(meta)
        return {"video_id": "v", "requested": privacy, "read_back": privacy}

    monkeypatch.setattr("rushes.publish.youtube.upload", upload)
    return got


@pytest.fixture
def publish(project, sent, capsys):
    """Publish, for real and dry: both say the same, and a refusal sends nothing."""

    def run(*argv):
        argv = ["publish", str(project.take), "-p", P, *argv, "--json"]
        sent.clear()
        capsys.readouterr()
        dry_rc = main([*argv, "--dry-run"])
        dry = json.loads(capsys.readouterr().out)
        assert sent == []
        rc = main(argv)
        env = json.loads(capsys.readouterr().out)
        assert (rc, env["error"]) == (dry_rc, dry["error"])
        assert (rc == 0) == (len(sent) == 1)
        return env["error"]

    return run


def refused(error):
    assert error and error["kind"] == "gate_failed" and error["stage"] == "shorts", error
    assert "\n" not in error["message"] and "rushes run" in error["fix"]
    return error


# ---------------------------------------------------------------------------------------------- a Short that is right


def test_still_right_short_is_sent(publish, sent, project):
    assert publish("--short", "2") is None
    assert sent[0]["video"] == str(project.run / "out/short_2.mp4") and sent[0]["snippet"]["title"] == "Clip 2"


def test_still_right_when_only_the_main_video_was_made_again(publish, project):
    """The Shorts are then older than the render: a comparison of the times would refuse them."""
    project.finish("render", "qa")
    assert [h["stage"] for h in json.loads((project.run / "state.json").read_text())["history"][-2:]] == ["render", "qa"]
    project.state(lambda d: d["stages"]["shorts"].update(at="2020-01-01T00:00:00Z"))
    assert publish("--short", "1") is None


def test_still_right_after_a_change_that_no_short_shows(publish, project):
    """Another title and another check of the main video: neither is in a Short."""
    project.edits(thumbnail={"text": "Other words"})
    assert "shorts" not in project.finish()
    assert publish("--short", "1") is None


def test_still_right_when_a_step_ran_on_the_device_that_was_free(publish, project):
    """A step made on another device than planned is keyed by what ran; its result is of this edit all the same."""

    def other_device(doc):
        rec = doc["stages"]["matte"]
        rec["planned_key"], rec["key"] = rec["key"], "made-on-the-cpu"
        for f in doc["files"].values():
            if f["stage"] == "matte":
                f["key"] = "made-on-the-cpu"

    project.state(other_device)
    project.finish(but=("matte",))
    assert publish("--short", "1") is None
    refused(publish("--short", "1", "--set", "matte.enabled=true"))
    project.state(lambda d: d["stages"]["matte"].update(planned_key="of-older-settings"))
    refused(publish("--short", "1"))


def test_the_clip_of_this_folder_is_sent(publish, sent, project, tmp_path):
    """In a copied project the list still names the clips of the first one, which can be of another edit by now."""
    other = tmp_path / "copy"
    shutil.copytree(project.take, other)
    project.take, project.run = other, other / "_rushes" / P
    assert publish("--short", "1") is None
    assert sent[0]["video"] == str(project.run / "out/short_1.mp4")


def test_still_right_after_a_run_with_its_own_settings(publish, project, capsys):
    """`rushes run --set ...`: publish, the page and the tools go by the settings of that run; the profile and a later
    run without them count again."""
    key = "captions.max_chars=21"
    assert "shorts" in project.finish(given={"set": [key], "hardware": None}, **{"captions.max_chars": 21})
    show = ["project", "show", str(project.take), "-p", P]
    assert publish("--short", "1") is None
    assert not any("outdated" in o for o in _data(capsys, *show)["data"]["outputs"])
    assert "shorts_outdated" not in _data(capsys, "status", str(project.take), "-p", P)["data"]
    project.edits(cut=[3])
    assert key in refused(publish("--short", "1"))["fix"]  # and the command keeps them
    assert any("outdated" in o for o in _data(capsys, *show)["data"]["outputs"])
    (project.take / "edits.json").unlink()
    project.finish("thumbnails")  # a run without them that did not touch the Shorts
    assert publish("--short", "1", "--set", "publish.privacy=unlisted") is None
    project.finish(but=("shorts",))  # the captions are made without them now
    refused(publish("--short", "1"))
    project.finish()
    assert publish("--short", "1") is None


@pytest.mark.parametrize("given", [{"set": ["no.such=1"]}, {"hardware": "gone"}, "x", [1], {"set": 5}])
def test_kept_settings_that_no_longer_load(publish, project, capsys, given):
    """From another version of Rushes: they are left out, and nothing that only reads a run fails over them."""
    project.state(lambda d: d["stages"]["shorts"].update(given=given))
    assert publish("--short", "1") is None
    for command in (["project", "show"], ["status"]):
        _data(capsys, *command, str(project.take), "-p", P)


def test_a_remembered_answer_is_forgotten(project, monkeypatch):
    from rushes.publish import gate

    asked = []
    monkeypatch.setattr(gate, "shorts_outdated", lambda *a: asked.append(1))
    for _ in range(3):
        gate.outdated_files(project.ctx(), ["short_1.mp4"])
    assert len(asked) == 1
    monkeypatch.setattr(gate, "_TOLD_S", -1.0)
    gate.outdated_files(project.ctx(), ["short_1.mp4"])
    assert len(asked) == 2


# ----------------------------------------------------------------------------------------------- a Short that is not


@pytest.mark.parametrize("run_it", ["to-qa", "only-cut", "not-at-all"])
def test_older_edit(publish, project, run_it):
    project.edits(cut=[3])
    if run_it == "to-qa":
        assert {"cut", "render", "qa"} <= set(project.finish(but=("package", "thumbnails", "shorts")))
    elif run_it == "only-cut":
        project.finish("cut")
    said = refused(publish("--short", "1"))
    assert "not up to date" in said["message"]


def test_older_edit_leaves_the_main_video_alone(publish, project):
    project.edits(cut=[3])
    project.finish(but=("package", "thumbnails", "shorts"))
    assert publish() is None


def test_older_edit_made_while_a_run_works(publish, project):
    """It waits in the edit log until that run lets go of edits.json."""
    from rushes import edit_log
    from rushes.cache import EditsLock

    with EditsLock(project.take, shared=True):
        edit = {"schema": "rushes.edit_log/1", "op": "cut3", "needs": [], "set": [{"entry": "cut/3", "to": 3}]}
        edit_log.append(project.take, edit | {"by": "person", "at": "2026-12-25T00:00:00Z", "say": "Cut a sentence"})
        assert not (project.take / "edits.json").exists()
        refused(publish("--short", "1"))
    refused(publish("--short", "1"))


def test_older_storyboard(publish, project, monkeypatch):
    """What the storyboard asks reaches the steps with the next run only."""
    asks = {"cut": [["leave_out", 3]], "qa": ["x"]}
    monkeypatch.setattr("rushes.storyboard.approve.wanted", lambda ctx, entries: (asks, False))
    assert "approve" not in refused(publish("--short", "1"))["fix"]
    monkeypatch.setattr("rushes.storyboard.approve.wanted", lambda ctx, entries: (asks, True))
    assert "approve it, then rushes run" in refused(publish("--short", "1"))["fix"]  # a run alone would stop there
    monkeypatch.setattr("rushes.storyboard.approve.wanted", lambda ctx, entries: ({"qa": ["x"]}, False))
    assert publish("--short", "1") is None, "the check of the main video is no part of a Short"


def test_the_recording_is_gone(publish, project):
    (project.take / "take.mp4").unlink()
    said = publish("--short", "1")
    assert said["kind"] == "gate_failed" and "recording" in said["message"] and "put the recording back" in said["fix"]


def test_older_captions(publish, project):
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    assert "captions" in project.finish(but=("shorts",))
    refused(publish("--short", "1"))


@pytest.mark.parametrize("key", ["shorts.max_s=31", "cut.max_pause=0.33", "captions.max_chars=21"])
def test_older_settings(publish, project, key):
    """Settings of the Shorts themselves, and of the steps they are made from."""
    refused(publish("--short", "1", "--set", key))
    name, value = key.split("=")
    project.finish(but=("shorts",), **{name: value})
    refused(publish("--short", "1", "--set", key))
    project.finish(**{name: value})
    assert publish("--short", "1", "--set", key) is None


@pytest.mark.parametrize("status", ["failed", "running", "held", "skipped", None])
def test_not_finished(publish, project, status):
    def change(doc):
        if status is None:
            del doc["stages"]["shorts"]
        else:
            doc["stages"]["shorts"]["status"] = status

    project.state(change)
    assert "not finished" in refused(publish("--short", "1"))["message"]


@pytest.mark.parametrize("key", ["shorts.enabled=false", "shorts.count=0", 'stages.skip=["shorts"]'])
def test_switched_off(publish, project, key):
    said = refused(publish("--short", "1", "--set", key))
    assert "switched off" in said["message"] and "shorts.count" in said["fix"]


@pytest.mark.parametrize("what", ["list", "clip", "gone", "broken"])
def test_files_that_are_not_the_ones_the_step_made(publish, project, what):
    """An older version of the video put back, or a file changed by hand: the runner itself does not see it, so the
    command makes the step again whatever its key says."""
    f = project.run / ("out/short_1.mp4" if what in ("clip", "gone") else "out/shorts.json")
    if what == "gone":
        f.unlink()
    elif what == "broken":
        f.write_text("{")
    else:
        st = f.stat()
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns - 10**9))
    assert "--only shorts --force" in refused(publish("--short", "1"))["fix"]


def test_the_command_is_shown_without_json(project, capsys):
    project.edits(cut=[3])
    capsys.readouterr()
    assert main(["publish", str(project.take), "-p", P, "--short", "1", "--dry-run"]) == 1
    said = capsys.readouterr()
    assert "not up to date" in said.err + said.out and "rushes run" in said.err + said.out


def test_a_step_that_is_skipped_is_not_waited_for(publish, project):
    skip = {"stages.skip": '["broll"]'}
    project.finish(but=("broll",), **skip)
    project.state(lambda d: d["stages"]["broll"].update(status="skipped", key=None))
    project.finish(but=("broll",), **skip)
    assert publish("--short", "1", "--set", 'stages.skip=["broll"]') is None


def test_a_run_keeps_the_settings_it_was_given(project, monkeypatch, capsys):
    from rushes.publish.gate import given

    def run(ctx, *_):
        pipeline.mark(ctx, "shorts", "done", key="k")
        return True

    monkeypatch.setattr(pipeline, "run", run)
    main(["run", str(project.take), "-p", P, "--set", "captions.max_chars=21", "--hardware", "cpu", "--no-report"])
    assert given(project.run) == {"set": ["captions.max_chars=21"], "hardware": "cpu"}
    main(["run", str(project.take), "-p", P, "--no-report"])
    assert given(project.run) == {"set": [], "hardware": None}


def test_the_command_is_the_one_that_makes_them_again(publish, project):
    """Same folder, profile, hardware and settings as the publish, ready to paste."""
    project.edits(cut=[3])
    argv = ["--set", "captions.max_chars=21", "--out", str(project.run), "--hardware", "cpu"]
    argv += ["--profile-path", str(project.take)]
    fix = refused(publish("--short", "1", *argv))["fix"]
    if os.name == "nt":
        return
    words = shlex.split(fix)
    from rushes.cli import build_parser

    args = build_parser().parse_args(words[1:])
    assert words[:2] == ["rushes", "run"] and args.take == str(project.take)
    assert args.profile_path == [str(project.take)]
    assert (args.profile, args.set, args.out, args.hardware) == (P, ["captions.max_chars=21"], str(project.run), "cpu")


# ------------------------------------------------------------------------------------------------------- the number


@pytest.mark.parametrize("n", ["0", "-1", "-2", "3", "99"])
def test_a_number_that_does_not_exist(publish, n):
    said = publish(f"--short={n}")
    assert said["kind"] == "usage" and f"Short {n}" in said["message"] and "--short 1" in said["fix"]


@pytest.mark.parametrize("n", ["0", "-1"])
def test_a_wrong_number_is_said_first(publish, project, n):
    project.edits(cut=[3])
    assert publish(f"--short={n}")["kind"] == "usage"


def test_not_finished_when_the_run_never_came_to_them(publish, project):
    """`rushes run --to qa` on a new video."""
    for f in (project.run / "out").glob("short*"):
        f.unlink()
    project.state(lambda d: d["stages"].pop("shorts"))
    assert "not finished" in refused(publish("--short", "1"))["message"]


def test_a_number_when_there_are_no_shorts(publish, project):
    (project.run / "out/shorts.json").write_text('{"schema": "rushes.shorts/2", "items": []}')
    said = publish("--short", "1")
    assert said["kind"] == "usage" and "no Shorts" in said["message"]


# --------------------------------------------------------------------------------------------------- the agent tools


def _data(capsys, *argv):
    capsys.readouterr()
    assert main([*argv, "--json"]) == 0
    return json.loads(capsys.readouterr().out)


def test_agent_tools_say_that_the_shorts_are_outdated(project, capsys):
    show = ["project", "show", str(project.take), "-p", P]
    status = ["status", str(project.take), "-p", P]
    got = _data(capsys, *show)["data"]
    assert not any("outdated" in o for o in got["outputs"]) and "shorts_outdated" not in _data(capsys, *status)["data"]
    (project.run / "out/short_7.mp4").write_bytes(b"left over from a run that made more")
    project.edits(cut=[3])
    outputs = {o["path"]: o.get("outdated") for o in _data(capsys, *show)["data"]["outputs"]}
    assert "not up to date" in outputs["out/short_1.mp4"] and outputs["out/master.mp4"] is None
    assert outputs["out/short_7.mp4"]
    said = _data(capsys, *status)["data"]["shorts_outdated"]
    assert "not up to date" in said["why"] and said["fix"].startswith("rushes run")
    capsys.readouterr()
    main(status)
    assert "not up to date" in capsys.readouterr().out
    main(show)
    assert "not up to date" in capsys.readouterr().out


def test_a_left_over_short_is_not_offered(project, capsys):
    """The last run made two; a third is still in the folder from one that made more."""
    (project.run / "out/short_3.mp4").write_bytes(b"old")
    got = {o["path"]: o.get("outdated") for o in _data(capsys, "project", "show", str(project.take), "-p", P)["data"]["outputs"]}
    assert got["out/short_3.mp4"] and got["out/short_1.mp4"] is None
    assert "Run again" not in got["out/short_3.mp4"]


def test_the_listing_says_what_helps(project):
    from rushes.publish.gate import outdated_files

    def said(**values):
        return outdated_files(project.ctx(**values), ["short_1.mp4"]).get("short_1.mp4", "")

    assert said() == ""
    assert "switched off" in said(**{"shorts.count": 0}) and "Run again" not in said(**{"shorts.count": 0})
    project.edits(cut=[3])
    assert said().endswith("Run again to make them new")
    project.state(lambda d: d["stages"]["cut"].update(status="running"))
    assert "not up to date" in said() and "Run again" not in said()
    (project.take / "edits.json").unlink()
    project.state(lambda d: d["stages"]["cut"].update(status="done"))
    (project.run / "out/shorts.json").write_text("{")
    assert "--only shorts --force" in said()
    (project.take / "take.mp4").unlink()
    assert "put the recording back" in said()


def test_the_outputs_page_gets_the_reason_with_each_short(project):
    pytest.importorskip("starlette")
    from .test_serve_api import AUTH, make_client

    def listed(root):
        got = make_client(root).get("/api/takes/take/outputs", headers=AUTH, params={"profile": P}).json()["data"]["files"]
        return {f["path"]: f.get("outdated") for f in got}

    take = project.take.rename(project.take.with_name("take"))
    files = listed(take.parent)
    assert "out/short_1.mp4" in files and not any(files.values())
    Finished(take).edits(cut=[3])
    files = listed(take.parent)
    assert "not up to date" in files["out/short_1.mp4"] and files["out/master.mp4"] is None
    (take / "edits.json").write_text("{")  # nothing can be told from it: the files are listed all the same
    assert set(listed(take.parent)) == set(files)


def test_the_review_pack_marks_them_stale(project):
    from rushes.review_pack import shorts_stale

    def stale():
        return shorts_stale(project.run, json.loads((project.run / "state.json").read_text()))

    assert not stale()
    project.finish("render", "qa")
    assert not stale()
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    project.finish(but=("shorts",))
    assert stale()
    project.finish()
    assert not stale()
    project.state(lambda d: d["stages"]["shorts"].update(status="failed"))
    assert stale()


@pytest.mark.e2e
def test_a_real_run_to_the_check_leaves_the_shorts_behind(sample_run, capsys):
    """The case of the report, with the real steps: a sentence is cut and the run ends at the check; the command in the
    answer makes the Shorts again."""
    from .conftest import SAMPLE_ARGS

    args = [str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out)]
    # without the --set and --hardware of the run: publish and the pack know them from it
    same = [args[0], "--out", str(sample_run.out)]
    dry = ["publish", *same, "--short", "1", "--dry-run", "--json"]
    pack = ["review-pack", *same, "--json"]

    def answer(argv):
        capsys.readouterr()
        rc = main(argv)
        return rc, json.loads(capsys.readouterr().out)

    assert answer(dry)[0] == 0
    assert answer(["run", *args, "--only", "render", "qa", "--force", "--json"])[0] == 0
    assert answer(dry)[0] == 0, "only the main video was made again"
    got = answer(pack)[1]["data"]
    assert got["shorts"] and not got["shorts"][0].get("stale") and "shorts_outdated" not in got
    (sample_run.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [3]}))
    assert "not up to date" in answer(pack)[1]["data"]["shorts_outdated"]["why"]
    rc, env = answer(["run", *args, "--to", "qa", "--json"])
    got = answer(pack)[1]
    assert got["data"]["shorts"][0]["stale"] is True and any("marked stale" in w for w in got["warnings"])
    assert rc == 0 and "not up to date" in env["data"]["shorts_outdated"]["why"]
    rc, env = answer(dry)
    assert rc == 1 and env["error"]["stage"] == "shorts"
    if os.name != "nt":
        rc, ran = answer([*shlex.split(env["error"]["fix"])[1:], "--json"])
        assert rc == 0 and "shorts_outdated" not in ran["data"]
        assert answer(dry)[0] == 0
