"""`rushes publish --short N` sends only a Short that belongs to the edit as it is now (#1115)."""

from __future__ import annotations

import functools
import json
import os
import shlex
import shutil
from pathlib import Path

import pytest

from rushes import cache, kept, pipeline
from rushes.cli import build_parser, main
from rushes.profiles import PATH_KEYS, file_from_anywhere, from_anywhere, is_there, load
from rushes.publish.gate import Shorts, newest_run, pasteable

P = "talking-head"
CODE = functools.lru_cache(None)(cache.code_fingerprint)


class Finished:
    """A take whose every step is finished: small stand-in files, with the keys the runner itself gives them."""

    def __init__(self, take):
        self.take, self.run = take, take / "_rushes" / P
        self.says = {}  # step -> what a model answers it: part of its result, and of no key
        self.also = {}  # step -> a file it writes beside its usual ones, and what is in it
        self.stop_in = None  # the step in which the next run is stopped, its files half written

    def finish(self, *only, but=(), force=None, hardware=None, paths=(), given=(), **values):
        """A run by the real runner, whose steps write stand-in files. The steps that ran. ``only``: made again by force
        unless told otherwise; ``but``: left out; ``given`` and ``values``: its --set."""
        given = [*given, *(f"{k}={v}" for k, v in values.items())]
        ctx = pipeline.Ctx(self.take, self.run, load(P, list(paths), hardware, given))
        ctx._shared["given"] = {"set": given, "hardware": hardware}
        with pytest.MonkeyPatch.context() as mp:
            for n, st in pipeline.load_stages().items():
                mp.setattr(st, "fn", lambda ctx, n=n: self._write(ctx, n))
            mp.setattr(pipeline, "stale_reason", lambda path: None)  # what a stand-in holds is no real artifact
            mp.setattr(pipeline, "preflight_plan", lambda *a: {})
            mp.setattr(kept, "FREE_GB", 0)
            mp.setattr(os, "fsync", lambda fd: None)
            mp.setattr("rushes.utilization.Recorder", None)  # it measures for seconds; a run goes on without it
            mp.setattr(pipeline, "_missing_inputs", lambda *a: [])  # what the schedule says a step waits for
            mp.setattr("rushes.cache.code_fingerprint", CODE)
            names = [n for n in only or pipeline.STAGE_NAMES if n not in but]
            stop_in, force = self.stop_in, bool(only) if force is None else force
            if stop_in:
                with pytest.raises(KeyboardInterrupt):
                    pipeline.run(ctx, only=names, force=force)
                self.stop_in = None
            else:
                assert pipeline.run(ctx, only=names, force=force), ctx.failed
        return [n for n in pipeline.STAGE_NAMES if n in ctx._shared["ran"]]

    def _write(self, ctx, n):
        said = {"by": n, "edits": dict(ctx.edits()), "cut": ctx.profile.section("cut")}  # the same again when these are
        said |= {"model": self.says[n]} if n in self.says else {}
        for rel in pipeline.REGISTRY[n].outputs:
            (self.run / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.run / rel).write_text("half" if n == self.stop_in else json.dumps(said))
        for rel, text in [self.also[n]] if n in self.also else []:
            (self.run / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.run / rel).write_text(text)
        if n == "scan":  # it writes into the plan the cut made
            plan = self.run / "work/edl.json"
            plan.write_text("half" if n == self.stop_in else plan.read_text().rstrip() + "\n")
        if n == self.stop_in:
            raise KeyboardInterrupt
        if n == "qa":
            (self.run / "out/qa.json").write_text('{"schema": "rushes.qa/2", "pass": true, "gates": {}, "failed": []}')
        if n == "package":
            none_made = {"asked": False, "by_run": True}  # a person said: no generated media (``rushes.generated_media``)
            snippet = {"title": "The film", "description": "d"}
            meta = {"video": str(self.run / "out/master.mp4"), "snippet": snippet, "generated": none_made}
            (self.run / "out/meta.json").write_text(json.dumps(meta))
        if n == "shorts":
            on, items = ctx.edits().get("shorts") or (ctx.p("shorts.enabled") and ctx.p("shorts.count") > 0), []
            for k in (1, 2) if on else ():
                f = self.run / f"out/short_{k}.mp4"
                f.write_bytes(os.urandom(4 + k))
                items.append({"file": str(f), "title": f"Clip {k}", "text": "Words", "t0": 0.0, "t1": 1.0, "dur": 1.0})
            (self.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": items}))

    def obey(self, fix):
        """Run the command an answer names, as it stands there."""
        words = shlex.split(fix)
        assert words[:2] == ["rushes", "run"], fix
        args = build_parser().parse_args(words[1:])
        assert Path(args.take).resolve() == self.take.resolve() and args.profile == P and not args.to
        assert args.out is None or Path(args.out) == self.run
        how = {"force": args.force, "hardware": args.hardware, "paths": args.profile_path, "given": args.set}
        return self.finish(*args.only or (), **how)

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
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("RUSHES_MODELS", str(take.parent / "models"))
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


@pytest.fixture
def repaired(publish, project):
    """A refusal whose command, run as it stands, leads to a Short that is accepted."""

    def run(error, *args):
        fix = refused(error, *args)
        if os.name != "nt":
            project.obey(fix[fix.index("rushes run") :])
            assert publish("--short", "1") is None
        return fix

    return run


# ---------------------------------------------------------------------------------------------- a Short that is right


def test_still_right_when_only_the_main_video_was_made_again(publish, sent, project):
    """The Shorts are then older than the render: a comparison of the times would refuse them."""
    project.finish("render", "qa")
    project.state(lambda d: d["stages"]["shorts"].update(at="2020-01-01T00:00:00Z"))
    assert publish("--short", "2") is None
    assert sent[0]["video"] == str(project.run / "out/short_2.mp4") and sent[0]["snippet"]["title"] == "Clip 2"


@pytest.mark.parametrize(("other", "move"), [(2, True), (1, False)])
def test_only_the_missing_or_changed_short_is_refused(publish, sent, project, other, move):
    clip = project.run / f"out/short_{other}.mp4"
    if move:
        clip.rename(project.take.parent / clip.name)
    else:
        clip.write_bytes(b"another video")
    wanted = 3 - other
    assert publish("--short", str(wanted)) is None
    assert sent[0]["video"] == str(project.run / f"out/short_{wanted}.mp4")
    refused(publish("--short", str(other)), "not the ones the last run made")
    listed = Shorts(project.take, project.run, P).outdated_files(["short_1.mp4", "short_2.mp4"])
    assert set(listed) == {clip.name}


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
    project.state(lambda d: d["stages"]["matte"].update(planned_key="of-older-settings", own_key="of-older-settings"))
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
    shorts_fix = refused(wanted({"cut": [["leave_out", 3]]}, True))
    assert "approve it, then rushes run" in shorts_fix  # a run alone stops there
    if os.name != "nt":
        project.obey(shorts_fix[shorts_fix.index("rushes run") :])
        assert wanted({}, False) is None
    assert wanted({"qa": ["x"]}, False) is None, "the check of the main video is no part of a Short"


def test_older_captions(publish, repaired, project):
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    assert "captions" in project.finish(but=("shorts",))
    repaired(publish("--short", "1"))


@pytest.mark.parametrize("key", ["shorts.max_s=31", "cut.max_pause=0.33", "captions.max_chars=21"])
def test_older_settings(publish, repaired, project, key):
    """Settings of the Shorts themselves, and of the steps they are made from. The command names those of the newest run."""
    name, value = key.split("=")
    refused(publish("--short", "1", "--set", key))
    project.finish(but=("shorts",), **{name: value})
    assert key in repaired(publish("--short", "1"))


@pytest.mark.parametrize("newest", [[], ["qa"], ["stopped"]])
def test_made_with_the_settings_of_an_older_run(publish, repaired, project, told, monkeypatch, newest):
    """A run without them came later and ended before the Shorts: the next one would make them anew."""
    project.finish(**{"shorts.fit": "crop"})
    if newest == ["stopped"]:
        with monkeypatch.context() as mp:
            mp.setattr(pipeline, "_run", lambda *a, **k: False)
            main(["run", str(project.take), "-p", P, "--no-report"])
    else:
        project.finish(*newest, but=("shorts",))
    said, files = told()
    assert "not up to date" in said["why"] and files["out/short_1.mp4"]
    assert "shorts.fit" not in repaired(publish("--short", "1"))


@pytest.mark.parametrize("status", ["failed", "running", "held", "skipped", None])
def test_not_finished(publish, repaired, project, status):
    project.state(lambda d: d["stages"].update(shorts={"status": status} if status else {}))
    refused(publish("--short", "1"), "not finished")
    for f in (project.run / "out").glob("short*"):
        f.unlink()  # `rushes run --to qa` on a new video
    repaired(publish("--short", "1"), "not finished")


@pytest.mark.parametrize("what", ["shorts.json", "short_1.mp4", "gone", "{", "null"])
def test_files_that_are_not_the_ones_the_step_made(publish, repaired, project, what):
    """An older version of the video put back, or a file changed by hand: the runner itself does not see it, so the
    command makes the step again whatever its key says."""
    if what == "gone":
        (project.run / "out/short_1.mp4").unlink()
    elif what.startswith("short"):
        os.utime(project.run / "out" / what, (1, 1))
    else:
        (project.run / "out/shorts.json").write_text(what)
    assert "--only shorts --force" in repaired(publish("--short", "1"), "not the ones the last run made")


def test_a_copy_that_lost_the_times_of_its_files(publish, repaired, project):
    """Nobody changed the edit; the next run makes the steps again all the same, so it is refused, and says why."""
    for f in project.run.rglob("*"):
        if f.is_file() and f.name != "state.json":
            os.utime(f, (1, 1))
    said = publish("--short", "1")
    assert "the edit, the captions" not in said["message"]
    repaired(said, "other times than when Rushes made them")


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
def test_what_cannot_be_told_stops_only_publish(publish, repaired, project, told, capsys, monkeypatch, what):
    BROKEN[what](project)
    fix = refused(publish("--short", "1"), "cannot tell")
    said, files = told()
    assert "cannot tell" in said["why"] and "cannot tell" in files["out/short_1.mp4"]
    if what in ("setting", "hardware"):
        assert fix.startswith("rushes run") and "no.such" not in fix and "gone" not in fix
    with monkeypatch.context() as mp:
        mp.setattr(pipeline, "run", lambda *a: True)
        capsys.readouterr()
        assert main(["run", str(project.take), "-p", P, "--no-report"]) == 0
        assert "cannot tell" in capsys.readouterr().out
    if what in ("setting", "hardware"):
        repaired(publish("--short", "1"), "cannot tell")


@pytest.mark.parametrize("given", [["captions.position=0.879", "captions.style=clean"], ["captions.position=0.8"]])
def test_an_undone_edit_does_not_hide_who_set_a_value(publish, repaired, project, given):
    """The first two are what the profile says anyway, but a Short takes its own caption style until somebody asks for
    another one: the next run makes other Shorts."""
    project.edits(cut=[3])
    project.finish(but=("package", "thumbnails", "shorts"), given=given)
    refused(publish("--short", "1"))
    (project.take / "edits.json").unlink()
    fix = repaired(publish("--short", "1"))
    assert all(g in fix for g in given)


def test_an_undone_edit_with_a_setting_that_changes_no_short(publish, project):
    """Said on the command line but as it was, or read by no step of a Short: the next run leaves the Shorts alone."""
    given = ["cut.max_pause=0.9", "thumbnails.count=2"]
    assert load(P).get("cut.max_pause") == 0.9
    project.edits(cut=[3])
    project.finish(but=("package", "thumbnails", "shorts"), given=given)
    (project.take / "edits.json").unlink()
    assert publish("--short", "1") is None
    assert "shorts" not in project.finish(given=given) and publish("--short", "1") is None


OFF = ["shorts.enabled=false", "shorts.count=0", 'stages.skip=["shorts"]']


@pytest.mark.parametrize(("key", "made_with"), [*((key, "shorts.count=2") for key in OFF), ("shorts.count=0", None)])
def test_switching_them_off_makes_no_short_older(publish, repaired, project, told, key, made_with):
    if made_with:
        project.finish(given=[made_with])
    given = [made_with, key] if made_with else [key]
    assert publish("--short", "1", "--set", key) is None
    project.finish(but=("package", "thumbnails", "shorts"), given=given)
    assert publish("--short", "1") is None
    said, files = told()
    assert said is None and not files["out/short_1.mp4"]
    project.edits(cut=[3])
    project.finish(but=("package", "thumbnails", "shorts"), given=given)
    fix = repaired(publish("--short", "1"))
    assert key not in fix and (made_with or "") in fix


@pytest.mark.parametrize("key", OFF)
def test_switching_them_off_changes_no_other_step(publish, project, monkeypatch, key):
    """So it holds as well where no earlier results are kept."""
    monkeypatch.setenv("RUSHES_UNDO_CACHE_GB", "0")
    project.finish()
    assert project.finish(but=("shorts",), given=[key]) == [] and publish("--short", "1") is None


@pytest.mark.parametrize("key", OFF)
def test_a_whole_run_without_shorts(publish, project, told, key):
    """Skipped, they stay as they are. Told to make none, the step empties their list; the answer names the command that
    brings them back, and it does not switch them off again."""
    project.finish(given=[key])
    said = publish("--short", "1")
    if key.startswith("stages"):
        assert said is None
    else:
        assert said["kind"] == "usage" and "no Shorts" in said["message"] and key not in said["fix"]
        assert told()[0] is None, "nothing to say where none were wanted"
        if os.name != "nt":
            project.obey(said["fix"])
            assert publish("--short", "1") is None


@pytest.mark.parametrize("key", OFF[:2])
def test_shorts_that_somebody_chose(publish, repaired, project, key):
    """They are made whatever the settings say, so these switch nothing off."""
    project.edits(shorts=[{"from": 1, "to": 2}])
    project.finish(given=[key])
    assert publish("--short", "1") is None
    project.finish(but=("package", "thumbnails", "shorts"))
    refused(publish("--short", "1"))
    project.finish()
    assert publish("--short", "1") is None
    project.finish(but=("package", "thumbnails", "shorts"), given=[key])
    assert publish("--short", "1") is None
    project.edits(shorts=[{"from": 2, "to": 3}])
    assert key not in repaired(publish("--short", "1"))


@pytest.mark.parametrize("off", ["enabled = false", "count = 0", "skip"])
def test_switched_off_by_the_profile(project, tmp_path, off):
    """Then the command switches them on, as many as there were."""
    (tmp_path / "own").mkdir()
    own = tmp_path / "own/talking-head.toml"
    own.write_text('extends = "talking-head"\n[shorts]\ncount = 2\n')
    paths = [str(own.parent)]
    project.finish(paths=paths)

    def ask():
        shorts = Shorts(str(project.take), project.run, P, paths)
        return shorts.outdated(), shorts

    shorts = {"count = 0": "count = 0", "skip": "count = 2"}.get(off, f"count = 2\n{off}")
    skip = '[stages]\nskip = ["shorts"]\n' if off == "skip" else ""
    own.write_text(f'extends = "talking-head"\n{skip}[shorts]\n{shorts}\n')
    assert ask()[0] is None
    project.edits(cut=[3])
    said, shorts = ask()
    assert shorts.sets == [{"count = 0": "shorts.count=2", "skip": "stages.skip=[]"}.get(off, "shorts.enabled=true")]
    listed = shorts.outdated_files(["short_1.mp4"])["short_1.mp4"]
    assert shorts.command in listed and "Run again" not in listed, "a run from the page would make none"
    if os.name != "nt":
        assert "shorts" in project.obey(said["fix"]) and ask()[0] is None


@pytest.mark.skipif(os.name == "nt", reason="quoted for another shell there")
def test_made_by_a_setting_under_a_profile_that_makes_none(project, tmp_path):
    """The page and `project show` name the whole command: a plain run would take the Shorts away."""
    (tmp_path / "own").mkdir()
    (tmp_path / "own/talking-head.toml").write_text('extends = "talking-head"\n[shorts]\ncount = 0\n')
    paths = [str(tmp_path / "own")]
    project.finish(paths=paths, given=["shorts.count=1"])
    project.edits(cut=[3])
    listed = Shorts(str(project.take), project.run, P, paths).outdated_files(["short_1.mp4"])["short_1.mp4"]
    assert "Run again" not in listed and "--set shorts.count=1" in listed
    project.obey(listed[listed.index("rushes run") :])
    assert Shorts(str(project.take), project.run, P, paths).outdated() is None


def test_a_plain_run_is_named_when_it_makes_shorts(project):
    """Also when only the newest run switched them off, or gave a setting of its own."""
    project.edits(cut=[3])
    for given in (["shorts.count=0"], ["captions.max_chars=21"]):
        project.finish(but=("package", "thumbnails", "shorts"), given=given)
        listed = Shorts(str(project.take), project.run, P).outdated_files(["short_1.mp4"])["short_1.mp4"]
        assert listed.endswith("Run again to make them new.")


def test_switched_off_for_this_video(publish, project):
    """Its own settings come after every --set, so a command alone cannot switch them on."""
    project.edits(profile={"shorts.count": 0})
    assert publish("--short", "1") is None

    def repair(why, **left):
        fix = refused(publish("--short", "1"), why)
        assert fix.startswith('take shorts.count out of the "profile" part of edits.json, then rushes run')
        project.edits(**left)
        if os.name != "nt":
            project.obey(fix[fix.index("rushes run") :])
            assert publish("--short", "1") is None
        project.edits(profile={"shorts.count": 0}, **left)

    project.edits(profile={"shorts.count": 0}, cut=[3])
    repair("not up to date", cut=[3])
    project.state(lambda d: d["stages"]["shorts"].update(status="failed", key=None))
    repair("not finished", cut=[3])
    os.utime(project.run / "out/short_1.mp4", (1, 1))
    repair("not the ones the last run made", cut=[3])


@pytest.mark.parametrize("other", ['stages.skip=["shorts", "broll"]', "shorts.enabled=false"])
def test_only_what_switches_them_off_is_left_out(project, other):
    got = Shorts(project.take, project.run, P, sets=["captions.max_chars=21", other])
    assert "captions.max_chars=21" in got.outdated()["fix"] and "false" not in got.command
    assert got.sets == ["captions.max_chars=21", *(['stages.skip=["broll"]'] if "broll" in other else [])]


def test_a_path_beside_the_run_is_found_from_every_folder(publish, repaired, project, tmp_path, monkeypatch):
    """The run was given `--set audio.music=m.wav`; the publish comes from another folder."""
    (tmp_path / "here").mkdir()
    (tmp_path / "there").mkdir()
    (tmp_path / "here/m.wav").write_bytes(b"one")
    given = ["audio.music=m.wav"]
    monkeypatch.chdir(tmp_path / "here")
    with monkeypatch.context() as mp:
        mp.setattr(pipeline, "run", lambda ctx, *a: pipeline._write_down(ctx) or True)
        main(["run", str(project.take), "-p", P, "--no-report", "--set", *given])
    whole = f"audio.music={tmp_path / 'here/m.wav'}"
    assert newest_run(project.run)[0] == [whole]
    project.finish(given=given)  # the settings as a run loads them
    project.state(lambda d: d["newest_run"].update(set=[whole]))
    assert publish("--short", "1") is None and publish("--short", "1", "--set", *given) is None
    monkeypatch.chdir(tmp_path / "there")
    assert publish("--short", "1") is None
    (tmp_path / "here/m.wav").write_bytes(b"another")
    assert whole in repaired(publish("--short", "1"))


def test_a_hardware_file_beside_the_run_is_found_from_every_folder(publish, repaired, project, tmp_path, monkeypatch):
    (tmp_path / "hw.toml").write_text('[hardware]\naccel = "cpu"\n')
    monkeypatch.chdir(tmp_path)
    with monkeypatch.context() as mp:
        mp.setattr(pipeline, "run", lambda ctx, *a: pipeline._write_down(ctx) or True)
        main(["run", str(project.take), "-p", P, "--no-report", "--hardware", "hw.toml"])
    monkeypatch.chdir(project.take)
    assert newest_run(project.run)[1] == str(tmp_path / "hw.toml")
    project.finish(hardware=str(tmp_path / "hw.toml"))
    assert publish("--short", "1") is None
    project.edits(cut=[3])
    assert "hw.toml" in repaired(publish("--short", "1"))


def test_only_a_setting_that_is_unknown_is_left_out(publish, repaired, project):
    project.finish(**{"captions.max_chars": 21})
    project.state(lambda d: d["newest_run"].update(set=["captions.max_chars=21", "no.such=1"], hardware="gone"))
    fix = repaired(publish("--short", "1"), "cannot tell")
    assert "captions.max_chars=21" in fix and "no.such" not in fix and "gone" not in fix


@pytest.mark.parametrize("off", [["shorts.enabled=false"], ["shorts.count=0"], ['stages.skip=["shorts", "broll"]']])
def test_a_setting_that_is_unknown_beside_one_that_switches_off(publish, repaired, project, off):
    project.state(lambda d: d["newest_run"].update(set=["no.such=1", *off]))
    fix = repaired(publish("--short", "1"), "cannot tell")
    assert "no.such" not in fix and "shorts." not in fix and ("broll" in fix) == ("broll" in off[0])


@pytest.mark.parametrize(
    ("given", "left"),
    [
        (["shorts.min_s=50", "shorts.max_s=40"], ["shorts.max_s=40"]),  # they contradict: the newer one counts
        (["shorts.min_s=70", "shorts.max_s=90", "no.such=1"], ["shorts.min_s=70", "shorts.max_s=90"]),
        (["shorts.max_s=90", "shorts.min_s=70", "no.such=1"], ["shorts.max_s=90", "shorts.min_s=70"]),
    ],
)
def test_the_command_keeps_what_loads_together(publish, repaired, project, given, left):
    project.state(lambda d: d["newest_run"].update(set=given))
    fix = repaired(publish("--short", "1"), "cannot tell")
    assert [w for w in shlex.split(fix) if w.startswith(("shorts", "no."))] == left


@pytest.mark.parametrize("bad", ["stages.skip=5", "shorts.count=[1]", "shorts.enabled=5", "nothing"])
def test_a_damaged_note_stops_only_publish(publish, repaired, project, told, bad):
    project.state(lambda d: d["newest_run"].update(set=[bad]))
    assert "cannot tell" in told()[0]["why"]
    assert bad not in repaired(publish("--short", "1"), "cannot tell")


@pytest.mark.skipif(os.name == "nt", reason="quoted for another shell there")
@pytest.mark.parametrize("off", ["[shorts]\nenabled = false", "[shorts]\ncount = 0", '[stages]\nskip = ["shorts"]'])
def test_a_setting_that_is_unknown_under_a_profile_that_switches_off(project, tmp_path, off):
    (tmp_path / "talking-head.toml").write_text(f'extends = "talking-head"\n{off}\n')
    project.state(lambda d: d["newest_run"].update(set=["no.such=1", "captions.max_chars=21"]))
    paths = [str(tmp_path)]
    said = Shorts(str(project.take), project.run, P, paths).outdated()
    assert "cannot tell" in said["why"] and "captions.max_chars=21" in said["fix"]
    project.obey(said["fix"])
    now = Shorts(str(project.take), project.run, P, paths)
    assert now.outdated() is None and now.pick(1)["title"] == "Clip 1"


def test_a_hardware_file_that_is_no_preset(publish, repaired, project, tmp_path):
    (tmp_path / "hw.toml").write_bytes(b"\xff\xfe")
    project.state(lambda d: d["newest_run"].update(hardware=str(tmp_path / "hw.toml")))
    assert "hw.toml" not in repaired(publish("--short", "1"), "cannot tell").split("rushes run")[1]


def test_a_file_of_the_settings_that_is_gone(publish, project, tmp_path):
    """A run with the same settings would stop on it, so no such command is printed."""
    (tmp_path / "m.wav").write_bytes(b"one")
    project.finish(given=[f"audio.music={tmp_path / 'm.wav'}"])
    (tmp_path / "m.wav").unlink()
    assert "rushes run" not in refused(publish("--short", "1"), "no longer there")
    (tmp_path / "new.wav").write_bytes(b"two")
    assert "new.wav" in refused(publish("--short", "1", "--set", f"audio.music={tmp_path / 'new.wav'}"))
    (tmp_path / "m.wav").write_bytes(b"one")
    assert publish("--short", "1") is None


def test_held_back_for_the_storyboard_and_undone(publish, project):
    """The next run lets the finished step be finished again."""
    project.state(lambda d: d["stages"].update(shorts={"status": "held", "before": d["stages"]["shorts"]}))
    assert publish("--short", "1") is None
    project.edits(cut=[3])
    refused(publish("--short", "1"))


def test_a_project_of_a_rushes_that_noted_no_flags(publish, project):
    """Its settings cannot be told from changes to the profile since, so the answer names them and adds none."""
    project.finish(**{"captions.max_chars": 21})
    project.state(lambda d: d.pop("newest_run"))
    fix = refused(publish("--short", "1"))
    assert "older Rushes did not note (captions.max_chars) to this: rushes run" in fix
    assert publish("--short", "1", "--set", "captions.max_chars=21") is None
    if os.name != "nt":
        project.obey(fix[fix.index("rushes run") :] + " --set captions.max_chars=21")
        assert publish("--short", "1") is None


def test_a_check_that_breaks_names_the_plain_command(publish, repaired, project, monkeypatch):
    def broken(*a):
        raise OSError("the disk does not answer")

    with monkeypatch.context() as mp:
        mp.setattr("rushes.storyboard.approve.wanted", broken)
        fix = refused(publish("--short", "1"), "cannot tell")
    project.edits(cut=[3])
    assert repaired(publish("--short", "1")) == fix


def test_only_the_steps_of_a_short_count_after_an_undone_edit(publish, project, monkeypatch):
    """Not a file of the main video's own steps, and not which device would be chosen today."""
    from rushes.engines import builtin_ports
    from rushes.engines.ports import port

    builtin_ports()
    ran = {"engine": sorted(port("face").engines())[0], "backend": "cpu", "material": {}, "params": {}}
    choice, today = pipeline._engine_choice, pipeline._engine_fp
    monkeypatch.setattr(pipeline, "_engine_choice", lambda ctx, st: ran if st.name == "analyze" else choice(ctx, st))
    project.finish("analyze")
    project.finish()
    project.edits(captions=[{"t": 0.0, "text": "Other"}])
    project.finish(but=("package", "thumbnails", "shorts"))
    project.edits()
    (project.run / "work/sfx.json").write_text("changed by hand")
    monkeypatch.setattr(pipeline, "_engine_fp", lambda ctx, st: "another" if st.name == "analyze" else today(ctx, st))
    assert publish("--short", "1") is None


def test_a_path_that_is_a_link_stays_the_link(tmp_path, monkeypatch):
    """What belongs to a file lies beside the link: its licence, the images of a template."""
    from rushes.audio import soundscape

    (tmp_path / "store/deep").mkdir(parents=True)
    (tmp_path / "store/ab12.wav").write_bytes(b"one")
    try:
        (tmp_path / "bed.wav").symlink_to("store/ab12.wav")
        (tmp_path / "way").symlink_to("store/deep", target_is_directory=True)
    except OSError:
        pytest.skip("this computer makes no links")
    monkeypatch.chdir(tmp_path)
    got = from_anywhere(["audio.music=bed.wav"])
    assert got == [f"audio.music={tmp_path / 'bed.wav'}"]
    assert load(P, overrides=["audio.music=bed.wav"]).get("audio.music") == str(tmp_path / "bed.wav")
    beside = soundscape.licence_file(Path(got[0].split("=", 1)[1]))
    assert beside == tmp_path / "bed.licence.json"
    if os.name != "nt":  # up from a linked folder is up from where it leads, as the system reads it
        through = Path(from_anywhere(["audio.music=way/../ab12.wav"])[0].split("=", 1)[1])
        assert through.read_bytes() == b"one"
    (tmp_path / "hw-real.toml").write_text('[hardware]\naccel = "cpu"\n')
    (tmp_path / "hw.toml").symlink_to("hw-real.toml")
    assert file_from_anywhere("hw.toml") == str(tmp_path / "hw.toml")


@pytest.mark.parametrize("odd", ["~nobodyx/m.wav", "x" * 300, "a\\u0000b"])
def test_a_path_that_cannot_be_looked_up_is_left_as_it_is(odd):
    assert from_anywhere([f'audio.music="{odd}"']) == [f'audio.music="{odd}"']
    assert load(P, overrides=[f'audio.music="{odd}"']).get("audio.music")


def test_a_path_in_the_home_folder_is_looked_up(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "m.wav").write_bytes(b"one")
    assert is_there("~/m.wav") and not is_there("~/other.wav")


def test_a_file_that_this_command_names_and_that_is_not_there(publish):
    """The last run was told nothing of it."""
    said = publish("--short", "1", "--set", "audio.music=typo.wav")
    refused(said, "typo.wav, which this command names, is not there")
    assert said["message"] == publish("--short", "1", "--set", 'audio.music="typo.wav"')["message"]
    assert "last run" not in said["message"]


def test_the_command_can_be_pasted_on_windows():
    words = ["rushes", "run", "C:\\R&D\\my take", "C:\\R&D\\take", "--set", 'stages.skip=["broll"]', "audio.music=C:\\a&b\\m.wav"]
    got = pasteable(words, windows=True)
    assert got == 'rushes run "C:\\R&D\\my take" "C:\\R&D\\take" --set stages.skip=[\\"broll\\"] "audio.music=C:\\a&b\\m.wav"'
    assert shlex.split(pasteable([*words, "/my $HOME/a;b"], windows=False)) == [*words, "/my $HOME/a;b"]
    assert "'/my $HOME/a;b'" in pasteable(["/my $HOME/a;b"], windows=False)
    assert pasteable(["C:\\Films(1)\\t", "a|b"], windows=True) == '"C:\\Films(1)\\t" "a|b"'
    assert pasteable(["C:\\R&D\\", "C:\\take\\"], windows=True) == '"C:\\R&D\\\\" C:\\take\\', "a last backslash is no quote"


def test_every_path_setting_is_noted_in_full(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x").mkdir()
    for key in PATH_KEYS:
        assert from_anywhere([f"{key}=x", f"{key}=missing"]) == [f"{key}={tmp_path / 'x'}", f"{key}=missing"]
    assert "brand_values.templates_dir" in PATH_KEYS and from_anywhere(["shorts.fit=x"]) == ["shorts.fit=x"]


QA = ("package", "thumbnails", "shorts")
ALL_BUT_QA = tuple(n for n in pipeline.STAGE_NAMES if n != "qa")
HISTORIES = {  # edits, and runs: what they leave out and their --set
    "plain": [{"cut": [3]}, (QA, []), {}],
    "a setting a Short takes its own way": [{"cut": [3]}, (QA, ["captions.style=clean"]), {}],
    "a setting as it was": [{"cut": [3]}, (QA, ["cards.enabled=true"]), {}],
    "a setting of a step before": [{"cut": [3]}, (QA, ["captions.max_chars=21"]), {}],
    "another edit stays": [{"cut": [3]}, (QA, []), {"thumbnail": {"text": "Other"}}],
    "another one that shows": [{"cut": [3]}, (QA, []), {"captions": [{"t": 0.0, "text": "Other"}]}],
    "two ways to make them": [((), ["shorts.fit=crop"]), {"cut": [3]}, (QA, []), {}],
    "a setting of a step no Short needs": [{"cut": [3]}, (QA, ["cards.tilt_deg=5"]), {}],
    "a step left out": [{"cut": [3]}, (QA, ['stages.skip=["cards"]']), {}],
    "a step that every profile of the take shares": [(QA, ['transcribe.vocabulary=["X"]']), (ALL_BUT_QA, [])],
    "this video's own setting": [{"profile": {"captions.max_chars": 21}}, (QA, []), {}],
}


@pytest.mark.parametrize("history", HISTORIES)
def test_the_answer_agrees_with_what_the_next_run_does(publish, project, history):
    """The rule itself: a Short may go exactly when the next run with the same settings leaves it alone."""
    given = []
    for step in HISTORIES[history]:
        if isinstance(step, dict):
            project.edits(**step)
        else:
            given = step[1]
            project.finish(but=step[0], given=given)
    said, clip = publish("--short", "1"), project.run / "out/short_1.mp4"
    before = clip.read_bytes()
    project.finish(given=given)
    assert (clip.read_bytes() != before) == (said is not None), said  # made again, or an earlier one is back
    assert publish("--short", "1") is None


@pytest.mark.parametrize("step", ["retakes", "plan"])
def test_a_step_made_again_with_another_result(publish, repaired, project, told, step):
    """A model answers otherwise the second time: the step has the key it had, and the steps after it read other words."""
    project.says[step] = "sentence 8 is filler"
    project.finish(step)
    refused(publish("--short", "1"))
    ran = project.finish(but=QA)
    assert "captions" in ran
    refused(publish("--short", "1"))
    said, files = told()
    assert said and files["out/short_1.mp4"]
    repaired(publish("--short", "1"))


def test_a_step_made_again_with_one_more_file(publish, repaired, project):
    """An overlay it did not draw the first time, and then an edit that comes and goes."""
    project.also["broll"] = ("work/overlays/broll.json", '{"schema": "rushes.overlays/1", "overlays": []}')
    project.finish("broll")
    refused(publish("--short", "1"))
    project.edits(cut=[3])
    project.finish("cut", force=False)
    (project.take / "edits.json").unlink()
    repaired(publish("--short", "1"))


def test_a_step_made_again_with_the_same_result(publish, project):
    """The next run leaves the steps after it alone, and the Shorts."""
    project.finish("retakes")
    assert publish("--short", "1") is None
    assert "shorts" not in project.finish() and publish("--short", "1") is None


@pytest.mark.parametrize("step", ["cut", "audio", "captions"])
def test_still_right_after_a_stopped_run_and_an_undone_edit(publish, project, step):
    """The files of the step that was stopped are half written; the next run brings the ones from before back."""
    project.edits(cut=[3])
    project.stop_in = step
    project.finish()
    refused(publish("--short", "1"))
    (project.take / "edits.json").unlink()
    assert publish("--short", "1") is None
    before = (project.run / "out/short_1.mp4").read_bytes()
    assert "shorts" not in project.finish()
    assert (project.run / "out/short_1.mp4").read_bytes() == before and publish("--short", "1") is None


def test_still_right_when_no_whole_run_made_it(publish, project):
    """Made by `--only shorts` after a run to the check: thumbnails and the package were never finished with that edit."""
    project.edits(cut=[2])
    project.finish(but=QA)
    project.finish("shorts", force=False)
    assert publish("--short", "1") is None
    project.edits(cut=[6])
    project.finish(but=QA)
    refused(publish("--short", "1"))
    project.edits(cut=[2])
    assert publish("--short", "1") is None
    assert "shorts" not in project.finish() and publish("--short", "1") is None


def test_another_result_during_an_edit_that_was_undone(publish, project):
    """The cut from before the edit is still kept, but it was made from other words than the retakes hold now."""
    project.edits(cut=[3])
    project.says["retakes"] = "sentence 8 is filler"
    project.finish("retakes")
    project.finish(but=QA)
    (project.take / "edits.json").unlink()
    refused(publish("--short", "1"))
    assert "shorts" in project.finish() and publish("--short", "1") is None


def test_a_file_only_the_undone_edit_had(publish, project):
    """The next run takes it away with the result it belongs to."""
    project.edits(cut=[3])
    project.also["broll"] = ("work/overlays/broll.json", '{"schema": "rushes.overlays/1", "overlays": []}')
    project.finish(but=QA)
    project.also.clear()
    (project.take / "edits.json").unlink()
    assert (project.run / "work/overlays/broll.json").exists() and publish("--short", "1") is None
    assert "shorts" not in project.finish() and not (project.run / "work/overlays/broll.json").exists()


@pytest.mark.parametrize("keeps", [True, False])
def test_skipped_shorts_are_still_the_ones_their_key_says(publish, project, monkeypatch, keeps):
    if not keeps:
        monkeypatch.setenv("RUSHES_UNDO_CACHE_GB", "0")
        shutil.rmtree(project.run / ".stages")
    skip = ['stages.skip=["shorts"]']
    project.finish(given=skip)
    assert publish("--short", "1") is None
    project.edits(cut=[3])
    project.finish(but=("package", "thumbnails"), given=skip)
    refused(publish("--short", "1"))
    (project.take / "edits.json").unlink()
    if keeps:
        assert publish("--short", "1") is None
    else:  # every step has to be made again: what comes out is not known
        refused(publish("--short", "1"))


def test_the_command_keeps_what_else_the_profile_skips(project, tmp_path):
    (tmp_path / "talking-head.toml").write_text('extends = "talking-head"\n[stages]\nskip = ["shorts", "broll"]\n')
    shorts = Shorts(str(project.take), project.run, P, [str(tmp_path)])
    assert shorts.outdated() and shorts.sets == ['stages.skip=["broll"]']


def test_the_page_says_what_helps_when_a_run_does_not(project):
    (project.take / "take.mp4").unlink()
    listed = Shorts(str(project.take), project.run, P).outdated_files(["short_1.mp4"])["short_1.mp4"]
    assert "put the recording back" in listed and "Run again" not in listed


def test_still_right_when_the_run_that_made_it_stopped_after_it(publish, project, monkeypatch):
    project.edits(cut=[2])
    project.finish(but=QA)
    with monkeypatch.context() as mp:
        mp.setattr(kept, "remember", lambda *a: None)  # what a run notes at its end
        project.finish("shorts", force=False)
    project.edits(cut=[6])
    project.finish(but=QA)
    project.edits(cut=[2])
    assert publish("--short", "1") is None


@pytest.mark.parametrize("between", ["a run that skips them", "the same edit, skipped", "a step before them"])
def test_still_right_when_no_whole_run_made_it_and_another_came_between(publish, project, between):
    project.edits(cut=[2])
    if between == "a step before them":
        project.finish("plan")
    project.finish(but=QA)
    project.finish("shorts", force=False)
    skip, given = ['stages.skip=["shorts"]'], []
    if between == "a step before them":  # the plan gets another key and comes out the same: the Shorts stay
        given = ["plan.chapter_every=100.0"]
        assert project.finish(but=QA, given=given) == ["plan"]
        assert publish("--short", "1") is None
    if between == "the same edit, skipped":
        project.finish(but=("package", "thumbnails"), given=skip)
    project.edits(cut=[6], **({"chapters": [{"id": 0, "title": "A"}]} if given else {}))
    project.finish(but=("package", "thumbnails") if "skips" in between else QA, given=skip if "skips" in between else given)
    refused(publish("--short", "1"))
    project.edits(cut=[2])
    assert publish("--short", "1") is None
    assert "shorts" not in project.finish(given=skip if "skip" in between else given) and publish("--short", "1") is None


def test_a_cut_plan_that_was_half_written(publish, project):
    """The scan writes into the plan the cut made. Stopped while it did, its earlier result is not found again."""
    project.stop_in = "scan"
    project.finish("scan")
    refused(publish("--short", "1"))
    assert "shorts" in project.finish() and publish("--short", "1") is None


def test_what_a_stopped_step_left_behind_counts(publish, project):
    """An overlay it had just written: the next run does not take it away, and the captions keep clear of it."""
    project.edits(cut=[3])
    project.stop_in = "captions"
    project.finish()
    (project.take / "edits.json").unlink()
    assert publish("--short", "1") is None
    (project.run / "work/overlays").mkdir(exist_ok=True)
    (project.run / "work/overlays/broll.json").write_text('{"schema": "rushes.overlays/1", "overlays": []}')
    refused(publish("--short", "1"))
    assert "shorts" in project.finish() and publish("--short", "1") is None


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
    assert "shorts" in project.obey(shlex.join(words))
    assert main(["publish", str(project.take), "-p", P, "--short", "1", "--dry-run", *flags]) == 0


@pytest.mark.parametrize("n", ["0", "-1", "3", "99"])
def test_a_number_that_does_not_exist(publish, project, n):
    said = publish(f"--short={n}")
    assert said["kind"] == "usage" and f"Short {n}" in said["message"] and "--short 1" in said["message"]
    project.edits(cut=[3])
    assert publish(f"--short={n}")["kind"] == ("usage" if int(n) < 1 else "gate_failed")


def test_a_number_when_there_are_no_shorts(publish, project):
    (project.run / "out/shorts.json").write_text('{"schema": "rushes.shorts/2", "items": []}')
    said = publish("--short", "1")
    assert said["kind"] == "usage" and "no Shorts" in said["message"] and said["fix"] in said["message"]
    if os.name != "nt":
        project.obey(said["fix"])
        assert publish("--short", "1") is None


def test_a_video_with_no_part_for_a_short(publish, project, monkeypatch):
    """Making them again would find none again."""
    write = Finished._write

    def none(self, ctx, n):
        write(self, ctx, n)
        if n == "shorts":
            (self.run / "out/shorts.json").write_text('{"schema": "rushes.shorts/2", "items": []}')

    monkeypatch.setattr(Finished, "_write", none)
    project.finish("shorts")
    said = publish("--short", "1")
    assert "no Shorts" in said["message"] and "choose other sentences" in said["fix"] and "rushes run" not in said["fix"]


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


@pytest.mark.e2e
@pytest.mark.skipif(os.name == "nt", reason="quoted for another shell there")
def test_real_runs_with_other_settings(sample_run, capsys, monkeypatch):
    """An undone edit after a run that asked for other captions, and a run that switched the Shorts off."""
    from .conftest import SAMPLE_ARGS

    monkeypatch.setattr("rushes.kept.FREE_GB", 0)
    where, clip = [str(sample_run.take), "--out", str(sample_run.out)], sample_run.out / "out/short_1.mp4"

    def answer(*argv):
        capsys.readouterr()
        rc = main([*argv, "--json"])
        return rc, json.loads(capsys.readouterr().out)

    def publish():
        return answer("publish", *where, "--short", "1", "--dry-run")[1]["error"]

    def to_the_check(*sets):
        flags = [w for s in sets for w in ("--set", s)]
        assert answer("run", where[0], *SAMPLE_ARGS, *where[1:], "--to", "qa", *flags)[0] == 0

    def repair():
        fix, before = refused(publish()), clip.read_bytes()
        assert answer(*shlex.split(fix)[1:])[0] == 0
        assert publish() is None and clip.read_bytes() != before
        return fix

    edits = sample_run.take / "edits.json"
    edits.write_text(json.dumps({"schema": "rushes.edits/2", "cut": [3]}))
    to_the_check("captions.position=0.879", "captions.style=clean")
    refused(publish())
    edits.unlink()
    assert "captions.position=0.879" in repair()
    to_the_check("captions.position=0.879", "captions.style=clean", "shorts.enabled=false")
    assert publish() is None
    edits.write_text(json.dumps({"schema": "rushes.edits/2", "cut": [3]}))
    assert "shorts.enabled" not in repair()
    edits.unlink()
    to_the_check("captions.position=0.879", "captions.style=clean")
    assert repair()
