"""`rushes publish --short N` sends only a Short that belongs to the edit as it is now (#1115)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

from rushes import kept, pipeline
from rushes.cli import build_parser, main
from rushes.profiles import load
from rushes.publish.gate import Shorts, newest_run

P = "talking-head"


class Finished:
    """A take whose every step is finished: small stand-in files, with the keys the runner itself gives them."""

    def __init__(self, take):
        self.take, self.run = take, take / "_rushes" / P

    def finish(self, *only, but=(), **values):
        """What a run does: it writes down its --set, a step whose key is still right is left alone, every other one is
        made again."""
        given = [f"{k}={v}" for k, v in values.items()]
        ctx, stages = pipeline.Ctx(self.take, self.run, load(P, [], None, given)), pipeline.load_stages()
        ctx._shared["given"] = {"set": given, "hardware": None}
        pipeline._write_down(ctx)
        made = []
        for n in TopologicalSorter(pipeline.stage_graph(ctx.profile, stages)).static_order():
            rec = pipeline.load_state(ctx)["stages"].get(n, {})
            if n in but or (only and n not in only) or (n not in only and rec.get("key") == pipeline.cache_key(ctx, stages[n])):
                continue
            made.append(n)
            kept.before_writing(ctx, stages[n])
            before = pipeline._snapshot(ctx)
            said = {"by": n, "edits": ctx.edits(), "cut": ctx.profile.section("cut")}  # the same again when these are
            for rel in stages[n].outputs:
                (self.run / rel).parent.mkdir(parents=True, exist_ok=True)
                (self.run / rel).write_text(json.dumps(said))
            if n == "qa":
                (self.run / "out/qa.json").write_text('{"pass": true}')
            if n == "package":
                meta = {"video": str(self.run / "out/master.mp4"), "snippet": {"title": "The film", "description": "d"}}
                (self.run / "out/meta.json").write_text(json.dumps(meta))
            if n == "shorts":
                items = []
                for k in (1, 2):
                    f = self.run / f"out/short_{k}.mp4"
                    f.write_bytes(os.urandom(4 + k))
                    items.append({"file": str(f), "title": f"Clip {k}", "text": "Words", "t0": 0.0, "t1": 1.0, "dur": 1.0})
                (self.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": items}))
            key = pipeline.cache_key(ctx, stages[n])
            pipeline.mark(ctx, n, "done", key=key, inputs=pipeline._run_inputs(ctx, stages[n]))
            pipeline._record_produced(ctx, n, key, before, stages[n])
        if not only and not but:
            kept.remember(ctx, pipeline.STAGE_NAMES)
        return made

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
    shutil.copytree(_base, tmp_path / "take")  # times kept
    return Finished(tmp_path / "take")


@pytest.fixture
def sent(monkeypatch):
    """What an upload would have sent."""
    got = []
    answer = {"video_id": "v", "requested": "private", "read_back": "private"}
    monkeypatch.setattr("rushes.publish.youtube.upload", lambda meta, *a, **k: got.append(meta) or answer)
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


@pytest.fixture
def told(project, capsys):
    """What `rushes status` and `rushes project show` say: (shorts_outdated, file -> outdated)."""

    def data(*argv):
        capsys.readouterr()
        assert main([*argv, str(project.take), "-p", P, "--json"]) == 0
        return json.loads(capsys.readouterr().out)["data"]

    def ask():
        files = {o["path"]: o.get("outdated") for o in data("project", "show")["outputs"]}
        return data("status").get("shorts_outdated"), files

    return ask


def refused(error, why="not up to date"):
    assert error and (error["kind"], error["stage"]) == ("gate_failed", "shorts") and why in error["message"], error
    assert "\n" not in error["message"] and error["fix"] in error["message"]
    return error["fix"]


# ---------------------------------------------------------------------------------------------- a Short that is right


def test_still_right_when_only_the_main_video_was_made_again(publish, sent, project):
    """The Shorts are then older than the render: a comparison of the times would refuse them."""
    project.finish("render", "qa")
    project.state(lambda d: d["stages"]["shorts"].update(at="2020-01-01T00:00:00Z"))
    assert publish("--short", "2") is None
    assert sent[0]["video"] == str(project.run / "out/short_2.mp4") and sent[0]["snippet"]["title"] == "Clip 2"


def test_still_right_after_a_change_that_no_short_shows(publish, project):
    project.edits(thumbnail={"text": "Other words"})
    assert publish("--short", "1") is None
    assert "shorts" not in project.finish() and publish("--short", "1") is None


def test_still_right_after_an_undone_edit(publish, project):
    """The next run brings the earlier results back and leaves the Shorts alone."""
    project.edits(cut=[3])
    project.finish(but=("package", "thumbnails", "shorts"))
    refused(publish("--short", "1"))
    (project.take / "edits.json").unlink()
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
    project.state(lambda d: d["stages"]["matte"].update(planned_key="of-older-settings"))
    refused(publish("--short", "1"))


def test_still_right_when_a_step_is_skipped(publish, project):
    skip = {"stages.skip": '["broll"]'}
    project.state(lambda d: d["stages"]["broll"].update(status="skipped", key=None))
    project.finish(but=("broll",), **skip)
    assert publish("--short", "1") is None


# each changes a step the Shorts are made from, and not what that step hands to them
@pytest.mark.parametrize("key", ["cards.tilt_deg=5", "retakes.min_shared_words=4", "qa.card_reading_margin_s=0.5"])
def test_still_right_when_the_newest_run_left_them_alone(publish, project, told, key):
    """Made by a run with a setting and left alone by one without it, and the other way round: the newest run counts."""
    name, value = key.split("=")
    project.finish(**{name: value})
    assert publish("--short", "1") is None
    assert "shorts" not in project.finish() and publish("--short", "1") is None
    assert publish("--short", "1", "--set", key) is None, "a run with it left the same Shorts"
    assert "shorts" not in project.finish(**{name: value}) and publish("--short", "1") is None
    said, files = told()
    assert said is None and not any(files.values())


# ----------------------------------------------------------------------------------------------- a Short that is not


@pytest.mark.parametrize("run", [True, False])
def test_older_edit(publish, project, told, run):
    """A sentence is cut, with and without a run to the check after it. The main video may go all the same."""
    (project.run / "out/short_3.mp4").write_bytes(b"left over from a run that made more")
    said, files = told()
    assert said is None and files["out/short_1.mp4"] is None and "left over" in files["out/short_3.mp4"]
    project.edits(cut=[3])
    if run:
        assert {"cut", "render", "qa"} <= set(project.finish(but=("package", "thumbnails", "shorts")))
    fix = refused(publish("--short", "1"))
    said, files = told()
    assert "not up to date" in said["why"] and said["fix"] == fix and fix.startswith("rushes run")
    assert files["out/short_1.mp4"].endswith("Run again to make them new.") and files["out/master.mp4"] is None
    assert publish() is None
    project.state(lambda d: d["stages"]["cut"].update(status="running"))
    assert "Run again" not in told()[1]["out/short_1.mp4"]


def test_a_run_before_does_not_vouch_for_what_changed_since(publish, project, tmp_path):
    """The same decisions made these Shorts, but one step has run again on other music, or a file is another one."""
    music = {"audio.music": str(tmp_path / "music.wav")}
    (tmp_path / "music.wav").write_bytes(b"one")
    project.finish(**music)
    assert publish("--short", "1") is None
    (tmp_path / "music.wav").write_bytes(b"another")
    assert project.finish("audio", **music) == ["audio"]
    refused(publish("--short", "1"))
    project.finish(**music)
    assert publish("--short", "1") is None
    (project.run / "work/mix.wav").write_text("changed by hand")
    refused(publish("--short", "1"))


@pytest.mark.parametrize("undone", [False, True])
def test_a_run_before_does_not_vouch_for_a_file_that_is_gone(publish, project, undone):
    """A step no longer names it among what it reads; it would come out another way all the same."""
    if undone:
        project.edits(cut=[3])
        project.finish(but=("package", "thumbnails", "shorts"))
        (project.take / "edits.json").unlink()
    (project.take / "transcript.json").unlink()
    refused(publish("--short", "1"))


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
    """What the storyboard asks reaches the steps with the next run only. It is asked with the edits in force."""

    def wanted(asks, waits):
        monkeypatch.setattr("rushes.storyboard.approve.wanted", lambda ctx, entries: (asks, waits))
        return publish("--short", "1")

    assert wanted({}, False) is None
    project.edits(thumbnail={"text": "Other words"})
    asked = []
    monkeypatch.setattr("rushes.storyboard.approve.wanted", lambda ctx, entries: asked.append(entries) or ({}, False))
    assert publish("--short", "1") is None and "thumbnail" in str(asked[0])
    assert "approve" not in refused(wanted({"cut": [["leave_out", 3]]}, False))
    assert "approve it, then rushes run" in refused(wanted({"cut": [["leave_out", 3]]}, True))  # a run alone stops there
    assert wanted({"qa": ["x"]}, False) is None, "the check of the main video is no part of a Short"


def test_older_captions(publish, project):
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    assert "captions" in project.finish(but=("shorts",))
    refused(publish("--short", "1"))


@pytest.mark.parametrize("key", ["shorts.max_s=31", "cut.max_pause=0.33", "captions.max_chars=21"])
def test_older_settings(publish, project, key):
    """Settings of the Shorts themselves, and of the steps they are made from. The command names those of the newest run."""
    name, value = key.split("=")
    refused(publish("--short", "1", "--set", key))
    project.finish(but=("shorts",), **{name: value})
    assert key in refused(publish("--short", "1"))
    project.finish(**{name: value})
    assert publish("--short", "1") is None


@pytest.mark.parametrize("newest", [[], ["qa"], ["stopped"]])
def test_made_with_the_settings_of_an_older_run(publish, project, told, monkeypatch, newest):
    """A run without them came later and ended before the Shorts: the next one would make them anew."""
    project.finish(**{"shorts.fit": "crop"})
    if newest == ["stopped"]:
        monkeypatch.setattr(pipeline, "_run", lambda *a, **k: False)
        main(["run", str(project.take), "-p", P, "--no-report"])
    else:
        project.finish(*newest, but=("shorts",))
    assert "shorts.fit" not in refused(publish("--short", "1"))
    said, files = told()
    assert "not up to date" in said["why"] and files["out/short_1.mp4"]


@pytest.mark.parametrize("status", ["failed", "running", "held", "skipped", None])
def test_not_finished(publish, project, status):
    project.state(lambda d: d["stages"].update(shorts={"status": status} if status else {}))
    refused(publish("--short", "1"), "not finished")
    for f in (project.run / "out").glob("short*"):
        f.unlink()  # `rushes run --to qa` on a new video
    refused(publish("--short", "1"), "not finished")


@pytest.mark.parametrize("key", ["shorts.enabled=false", "shorts.count=0", 'stages.skip=["shorts"]'])
def test_switched_off(publish, key):
    assert "shorts.count" in refused(publish("--short", "1", "--set", key), "switched off")


@pytest.mark.parametrize("what", ["shorts.json", "short_1.mp4", "gone", "{", "null"])
def test_files_that_are_not_the_ones_the_step_made(publish, project, what):
    """An older version of the video put back, or a file changed by hand: the runner itself does not see it, so the
    command makes the step again whatever its key says."""
    if what == "gone":
        (project.run / "out/short_1.mp4").unlink()
    elif what.startswith("short"):
        os.utime(project.run / "out" / what, (1, 1))
    else:
        (project.run / "out/shorts.json").write_text(what)
    assert "--only shorts --force" in refused(publish("--short", "1"), "not the ones the last run made")


def test_the_recording_is_gone(publish, project):
    (project.take / "take.mp4").unlink()
    assert "put the recording back" in refused(publish("--short", "1"), "recording")


BROKEN = {
    "edit log": lambda p: (p.take / "edit-log.ndjson").write_text("{broken\n"),
    "storyboard": lambda p: (p.run / "storyboard.json").write_text("{broken"),
    "setting": lambda p: p.state(lambda d: d.update(newest_run={"set": ["no.such=1"], "hardware": None})),
    "hardware": lambda p: p.state(lambda d: d.update(newest_run={"set": [], "hardware": "gone"})),
}


@pytest.mark.parametrize("what", BROKEN)
def test_what_cannot_be_told_stops_only_publish(publish, project, told, capsys, monkeypatch, what):
    BROKEN[what](project)
    fix = refused(publish("--short", "1"), "cannot tell")
    said, files = told()
    assert "cannot tell" in said["why"] and "cannot tell" in files["out/short_1.mp4"]
    if what in ("setting", "hardware"):
        assert fix.startswith("rushes run") and "no.such" not in fix and "gone" not in fix
    monkeypatch.setattr(pipeline, "run", lambda *a: True)
    capsys.readouterr()
    assert main(["run", str(project.take), "-p", P, "--no-report"]) == 0
    assert "cannot tell" in capsys.readouterr().out


# ------------------------------------------------------------------------------------- the record, the command, the number


def test_a_run_writes_down_what_it_was_given(project, monkeypatch):
    """Before its first step, so one that is stopped counts too; one that is refused because another works does not."""
    from rushes.cache import RunLock

    def stopped(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(pipeline, "_run", stopped)
    run = ["run", str(project.take), "-p", P, "--no-report"]
    main([*run, "--set", "captions.max_chars=21", "--hardware", "cpu"])
    assert newest_run(project.run) == (["captions.max_chars=21"], "cpu")
    with RunLock(project.run):
        main(run)
    assert newest_run(project.run) == (["captions.max_chars=21"], "cpu")
    main(run)
    assert newest_run(project.run) == ([], None)
    for damaged in (5, "x", [1], {"set": 5, "hardware": 5}, {"set": []}):
        project.state(lambda d, kept=damaged: d.update(newest_run=kept))
        assert newest_run(project.run) == ([], None)


def test_the_last_of_two_settings_wins(project):
    project.finish("qa", **{"shorts.max_s": 31})
    got = Shorts(project.take, project.run, P, sets=["shorts.max_s=40", "shorts.max_s=31"])
    assert got.sets == ["shorts.max_s=40", "shorts.max_s=31"]
    got = Shorts(project.take, project.run, P, sets=["shorts.max_s=40"], hardware="cpu")
    assert (got.sets, got.hardware) == (["shorts.max_s=31", "shorts.max_s=40"], "cpu"), "this command's own come last"


def test_the_profile_folder_counts(project, tmp_path):
    (tmp_path / "mine.toml").write_text('extends = "talking-head"\n[shorts]\nmax_s = 31\n')
    assert "cannot tell" in Shorts(project.take, project.run, "mine").outdated()["why"]
    assert "not up to date" in Shorts(project.take, project.run, "mine", [str(tmp_path)]).outdated()["why"]


@pytest.mark.skipif(os.name == "nt", reason="quoted for another shell there")
def test_the_command_is_the_one_that_makes_them_again(project, capsys):
    """Same folder, profile, hardware and settings as the publish, ready to paste, and shown without --json too."""
    project.edits(cut=[3])
    flags = [
        "--set",
        "captions.max_chars=21",
        "--out",
        str(project.run),
        "--hardware",
        "cpu",
        "--profile-path",
        str(project.take),
    ]
    assert main(["publish", str(project.take), "-p", P, "--short", "1", "--dry-run", *flags]) == 1
    said = capsys.readouterr()
    words = shlex.split((said.err + said.out).split("To make it right: ")[1].splitlines()[0])
    args = build_parser().parse_args(words[1:])
    assert words[:2] == ["rushes", "run"] and (args.take, args.profile) == (str(project.take), P)
    assert (args.profile_path, args.set) == ([str(project.take)], ["captions.max_chars=21"])
    assert (args.out, args.hardware) == (str(project.run), "cpu")


@pytest.mark.parametrize("n", ["0", "-1", "3", "99"])
def test_a_number_that_does_not_exist(publish, project, n):
    said = publish(f"--short={n}")
    assert said["kind"] == "usage" and f"Short {n}" in said["message"] and "--short 1" in said["fix"]
    project.edits(cut=[3])
    assert publish(f"--short={n}")["kind"] == ("usage" if int(n) < 1 else "gate_failed")


def test_a_number_when_there_are_no_shorts(publish, project):
    (project.run / "out/shorts.json").write_text('{"schema": "rushes.shorts/2", "items": []}')
    said = publish("--short", "1")
    assert said["kind"] == "usage" and "no Shorts" in said["message"]


def test_the_outputs_page_gets_the_reason_with_each_short(project):
    pytest.importorskip("starlette")
    from .test_serve_api import AUTH, make_client

    client = make_client(project.take.parent)

    def files():
        got = client.get("/api/takes/take/outputs", headers=AUTH, params={"profile": P})
        assert got.status_code == 200
        return {f["path"]: f.get("outdated") for f in got.json()["data"]["files"]}

    assert "out/short_1.mp4" in files() and not any(files().values())
    project.edits(cut=[3])
    assert "not up to date" in files()["out/short_1.mp4"] and files()["out/master.mp4"] is None
    (project.take / "edits.json").unlink()
    assert not any(files().values())
    (project.run / "work/words.json").write_text("changed by hand")
    assert files()["out/short_1.mp4"], "seen at once, not after a while"
    (project.run / "out/shorts.json").write_text("null")
    project.state(lambda d: d.update(newest_run={"set": 1, "hardware": 5}))
    assert files()["out/short_1.mp4"]
    (project.take / "edits.json").write_text("{")
    assert "cannot tell" in files()["out/short_1.mp4"], "and the files are listed all the same"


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
    assert "shorts_outdated" not in answer(pack)[1]["data"]
    (sample_run.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [3]}))
    assert "not up to date" in answer(pack)[1]["data"]["shorts_outdated"]["why"]
    rc, env = answer(["run", *args, "--to", "qa", "--json"])
    assert rc == 0 and "not up to date" in env["data"]["shorts_outdated"]["why"]
    rc, env = answer(dry)
    assert rc == 1 and env["error"]["stage"] == "shorts"
    if os.name != "nt":
        rc, ran = answer([*shlex.split(env["error"]["fix"])[1:], "--json"])
        assert rc == 0 and "shorts_outdated" not in ran["data"]
        assert answer(dry)[0] == 0
