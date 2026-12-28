"""`rushes publish` sends the title, the description, the chapters and the thumbnails only with the video they belong to (#1117)."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from pathlib import Path

import pytest

from rushes import history, pipeline, toolreport
from rushes.agent import tools
from rushes.cache import RunLock
from rushes.cli import build_parser, main
from rushes.profiles import load
from rushes.publish.in_step import OTHER, UNKNOWN, WAITS, before_publishing, typed

P = "talking-head"
INSERT = {
    "schema": "rushes.broll/1",
    "spans": [
        dict(
            id="broll:0123456789",
            key=[],
            insert="clip",
            phrase="here",
            src=0,
            f0=0,
            f1=15,
            out0=0,
            out1=0.5,
            layout="screen",
            playback="restart",
            overrun="hold",
            reason="here",
        )
    ],
}
WORDS = "the title, the description, the chapters and the thumbnails"


class Project:
    """A take whose steps are finished: small stand-in files, with the records the runner itself writes."""

    def __init__(self, take: Path):
        self.take, self.run = take, take / "_rushes" / P

    def ctx(self, **values):
        return pipeline.Ctx(self.take, self.run, load(P, [], None, [f"{k}={v}" for k, v in values.items()]))

    def make(self, *only, to=None, force=False, **values):
        """What `rushes run` does: a step whose key is still right is left alone, every other one is made again."""
        ctx, stages = self.ctx(**values), pipeline.load_stages()
        ctx._shared["tool_ready"] = toolreport.machine(ctx.p, ctx.profile.section)  # as a run does before its first step
        deps, order = pipeline.stage_graph(ctx.profile, stages), []

        def add(n):
            if n not in order:
                for d in sorted(deps[n]):
                    add(d)
                order.append(n)

        for n in pipeline.STAGE_NAMES:
            add(n)
        wanted = set(only) or set(pipeline.STAGE_NAMES)
        if to and not only:
            wanted -= set(pipeline.STAGE_NAMES[pipeline.STAGE_NAMES.index(to) + 1 :])
        made = []
        for n in order:
            rec = pipeline.load_state(ctx)["stages"].get(n, {})
            if n not in wanted or (
                not force
                and rec.get("status") == "done"
                and rec.get("key") == pipeline.cache_key(ctx, stages[n])
                and all((self.run / o).exists() for o in stages[n].outputs)
            ):
                if n in wanted:
                    pipeline._edits_seen(ctx, stages[n])
                continue
            made.append(n)
            before = pipeline._snapshot(ctx)
            self.write(n, stages[n].outputs)
            key = pipeline.cache_key(ctx, stages[n])
            pipeline.mark(ctx, n, "done", key=key, inputs=pipeline._run_inputs(ctx, stages[n]))
            pipeline._record_produced(ctx, n, key, before, stages[n])
        return made

    def write(self, n, outputs):
        edits = json.loads(p.read_text()) if (p := self.take / "edits.json").exists() else {}
        length = 60.0 - 5 * len(edits.get("cut", []))
        for rel in outputs:
            (self.run / rel).parent.mkdir(parents=True, exist_ok=True)
            # what is decided comes out the same for the same edits, as in a real run
            said = {"cut": edits.get("cut")} if rel in pipeline.CONTENT_KEYED else {"by": n, "edits": edits}
            if rel in ("work/graphics.json", "work/screen.json"):
                said = {"by": n}  # a blur or a new caption alone does not move the end screen
            (self.run / rel).write_text(json.dumps(said))
        out = self.run / "out"
        if n == "captions":
            (self.run / "work/captions.json").write_text(json.dumps({"cues": edits.get("captions", [])}))
            (out / "captions.srt").write_text(f"{edits.get('captions')} {length}")
        elif n == "render":
            (out / "master.mp4").write_bytes(b"v" * int(length * 10))
            (out / "master.json").write_text(json.dumps({"runtime": length}))
        elif n == "qa":
            (out / "qa.json").write_text('{"pass": true}')
        elif n == "package":
            meta = {
                "video": str(out / "master.mp4"),
                "snippet": {"title": "The film", "description": f"{edits}"},
                "runtime": length,
            }
            (out / "meta.json").write_text(json.dumps(meta))
        elif n == "thumbnails":
            (out / "thumbnail_1.jpg").write_bytes(b"jpg")

    def edits(self, **sections):
        (self.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **sections}))

    def state(self, change):
        doc = json.loads((self.run / "state.json").read_text())
        change(doc)
        (self.run / "state.json").write_text(json.dumps(doc))

    def command(self, fix):
        """Does what the command in an answer says; the button of the studio does the same."""
        line = fix[fix.index("rushes run") :]
        if os.name == "nt":  # shlex reads a line as Linux does, where a backslash is no part of a path
            line = re.sub(r"\\(?=\w)", "/", line)
        args = build_parser().parse_args(shlex.split(line)[1:])
        if said := before_publishing(self.ctx(), "rushes run x").get("publish_outdated"):
            if "run" in said:
                assert said["run"] == {k: v for k, v in (("only", args.only), ("force", args.force)) if v}
        assert (Path(args.take), args.profile) == (self.take, P)
        values = dict(v.split("=", 1) for v in args.set)
        return self.make(*(args.only or []), to=args.to, force=args.force, **values)


@pytest.fixture(scope="module")
def _base(tmp_path_factory):
    take = tmp_path_factory.mktemp("in-step") / "my take"
    shutil.copytree(Path(__file__).parents[1] / "examples" / "sample-take", take)
    with pytest.MonkeyPatch.context() as mp:  # as in each test: the models of this computer would change what is made
        mp.setenv("RUSHES_CACHE", str(tmp_path_factory.mktemp("cache")))
        Project(take).make()
    return take


@pytest.fixture
def project(_base, tmp_path):
    take = tmp_path / "my take"
    shutil.copytree(_base, take)  # times kept
    return Project(take)


@pytest.fixture
def publish(project, monkeypatch, capsys):
    """Publish, dry and for real: both say the same, and a refusal sends nothing. The error, or None."""
    sent = []

    def upload(meta, privacy=None, confirm_public=False, service=None):
        sent.append(meta)
        return {"video_id": "v", "requested": privacy, "read_back": privacy}

    monkeypatch.setattr("rushes.publish.youtube.upload", upload)

    def run(*argv):
        # nobody can tell from a stand-in video whether it has generated media: say it
        argv = ["publish", str(project.take), "-p", P, "--set", "publish.synthetic_media=false", *argv, "--json"]
        sent.clear()
        capsys.readouterr()
        dry_rc = main([*argv, "--dry-run"])
        dry = json.loads(capsys.readouterr().out)
        assert sent == []
        rc = main(argv)
        env = json.loads(capsys.readouterr().out)
        assert (rc, env["error"]) == (dry_rc, dry["error"])
        assert (rc == 0) == (len(sent) == 1)
        run.waits = env["data"].get("waits")
        assert run.waits == dry["data"].get("waits")
        return env["error"]

    return run


def refused(error, what=WORDS, why=OTHER):
    assert error and error["kind"] == "gate_failed" and error["stage"] == "package", error
    assert f"publish refused: {what} {why}. To bring them up to date: {error['fix']}" == error["message"]
    assert "\n" not in error["message"]
    return error


# ------------------------------------------------------------------------------------------------------ an older edit


def test_the_run_records_the_edit_they_were_made_from(project):
    """No record of its own: the inputs every finished step has, with the cut by its content."""
    made = {n: r.get("inputs", {}).get("work/edl.json") for n, r in pipeline.load_state(project.ctx())["stages"].items()}
    assert made["render"] and made["render"] == made["package"] == made["thumbnails"]
    project.edits(cut=[3])
    project.make(to="qa")
    now = {n: r.get("inputs", {}).get("work/edl.json") for n, r in pipeline.load_state(project.ctx())["stages"].items()}
    assert now["render"] != made["render"] and now["package"] == now["thumbnails"] == made["render"]


def test_a_cut_and_a_run_to_the_check(publish, project):
    assert publish() is None
    project.edits(cut=[3])
    assert {"cut", "render", "qa"} <= set(project.make(to="qa"))
    fix = refused(publish())["fix"]
    assert fix.endswith(" --only package thumbnails")
    assert set(project.command(fix)) == {"package", "thumbnails"}
    assert publish() is None


def test_thumbnails_alone_and_text_alone(publish, project):
    project.edits(cut=[3])
    project.make(to="qa")
    project.make("package")
    refused(publish(), "the thumbnails")
    project.make("thumbnails")
    assert publish() is None
    project.edits(cut=[3, 4])
    project.make(to="qa")
    (project.run / "out/thumbnail_1.jpg").unlink()  # nothing to upload: only the text is of the earlier edit
    refused(publish(), "the title, the description and the chapters")


def test_thumbnails_from_before_a_blur(publish, project):
    """A place blurred later is not in the cut, but the earlier thumbnail can show what the blur hides."""
    project.edits(redact=[{"t0": 1.0, "t1": 2.0, "x": 0, "y": 0, "w": 0.2, "h": 0.2}])
    assert "render" in project.make(to="qa")
    assert "the thumbnails" in publish()["message"]


def test_thumbnails_with_the_title_from_before(publish, project):
    project.make("package", **{"package.title": "Another title"})
    refused(publish("--set", "package.title=Another title"), "the thumbnails", "were made before the title")


@pytest.mark.parametrize("rel", ["work/plan.json", "work/pins/package.json"])
def test_what_the_video_does_not_read_itself(publish, project, rel):
    """The topic, and the title an approved storyboard asks for: the video stays as it is, the text does not."""
    (project.run / rel).parent.mkdir(parents=True, exist_ok=True)
    (project.run / rel).write_text('{"topic": "Something else"}')
    why = "were made before your last change to them" if "pins" in rel else OTHER  # the cut is the same either way
    refused(publish(), "the title, the description and the chapters", why)
    project.make("package", "thumbnails")
    assert publish() is None
    (project.run / rel).write_text('{"topic": "A third thing"}')
    project.edits(cut=[3])
    project.make("cut", "scan")
    # the storyboard's wish can be of the edit that waits; a topic from before the video cannot
    assert (publish() is None) == ("pins" in rel)
    if "plan" in rel:
        project.state(lambda d: d["stages"]["plan"].update(at="2099-01-01T00:00:00Z"))
        assert publish() is None


def test_the_video_counts_and_not_a_later_check(publish, project):
    """A check that ran again after another cut has read that cut; the video is still the one from before."""
    project.edits(cut=[3])
    project.make("cut", "scan", "qa")
    assert publish() is None


def test_text_newer_than_the_video(publish, project):
    """The other way round: the text was made again for an edit that has no video yet. Only a whole run helps."""
    project.edits(cut=[3])
    project.make("cut", "scan", "package", "thumbnails")
    fix = refused(publish())["fix"]
    assert "--only" not in fix
    assert "render" in project.command(fix)
    assert publish() is None


@pytest.mark.parametrize("status", ["failed", "running", "held"])
def test_not_finished(publish, project, status):
    project.state(lambda d: d["stages"]["package"].update(status=status))
    refused(publish(), "the title, the description and the chapters", "are not finished")
    project.state(lambda d: d["stages"]["thumbnails"].update(status=status))
    refused(publish(), WORDS, "are not finished")


def test_two_reasons_in_one_sentence(publish, project):
    project.edits(cut=[3])
    project.make(to="qa")
    project.state(lambda d: d["stages"]["thumbnails"].update(status="failed"))
    said = publish()["message"]
    assert f"the chapters {OTHER}, and the thumbnails are not finished. To" in said


def test_a_step_that_is_switched_off(publish, project):
    """The command alone would leave it out again."""
    skip = 'stages.skip=["thumbnails"]'
    project.state(lambda d: d["stages"]["thumbnails"].update(status="skipped"))
    assert publish("--set", skip) is None  # from an earlier run, and still right
    project.edits(cut=[3])
    project.make(to="qa")
    for later in (False, True):  # also when only a whole run helps
        if later:
            project.edits(cut=[3, 4])
            project.make("cut", "scan")
        error = publish("--set", skip)
        assert "(thumbnails is switched off in stages.skip)" in error["message"]
        assert build_parser().parse_args(shlex.split(error["fix"])[1:]).set[-1] == "stages.skip=[]"
    project.command(error["fix"])
    assert publish("--set", skip) is None


def test_thumbnails_that_are_switched_off_stay_off(publish, project):
    """Only the text is old: the command makes no thumbnail that nobody wants."""
    (project.run / "out/thumbnail_1.jpg").unlink()
    project.edits(cut=[3])
    project.make(to="qa")
    fix = refused(publish("--set", 'stages.skip=["thumbnails"]'), "the title, the description and the chapters")["fix"]
    assert fix.endswith("--only package") and "stages.skip=[]" not in fix


# ------------------------------------------------------------------------------------------------------ still right


def test_still_right_when_only_the_video_was_made_again(publish, project):
    """The text is then older than the video: a comparison of the times would refuse it."""
    project.make("render", "qa", force=True)
    project.state(lambda d: [d["stages"][n].update(at="2020-01-01T00:00:00Z") for n in ("package", "thumbnails")])
    assert publish() is None


def test_still_right_after_a_change_of_the_captions(publish, project):
    """Neither the description nor a thumbnail has the captions in it."""
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    assert "render" in project.make(to="qa")
    assert publish() is None


@pytest.mark.parametrize("key", ["graphics.enabled=false", "cut.max_cuts_per_min=7"])
def test_still_right_after_a_change_of_the_look(publish, project, key):
    project.make(to="qa", **dict([key.split("=")]))
    assert publish() is None


def test_still_right_while_an_edit_waits(publish, project):
    """No run has made it: the video, its text and its thumbnails are all of the edit before."""
    project.edits(cut=[3])
    assert publish() is None
    project.make("cut", "scan")  # a draft makes these too
    assert publish() is None and publish.waits["why"] == WAITS


def test_still_right_after_a_change_by_hand(publish, project):
    meta = project.run / "out/meta.json"
    doc = json.loads(meta.read_text())
    doc["snippet"]["title"] = "A title of my own"
    meta.write_text(json.dumps(doc))
    assert publish() is None
    project.make("thumbnails", force=True)  # with that title on them
    assert publish() is None


def test_still_right_in_a_copied_project(publish, project, tmp_path):
    other = tmp_path / "copy"
    shutil.copytree(project.take, other, copy_function=shutil.copyfile)  # new times
    project.take, project.run = other, other / "_rushes" / P
    assert publish() is None and publish.waits is None


class Versions:
    """`rushes version`, with the real files."""

    def __init__(self, project):
        self.p, self.n = project, 0

    def keep(self):
        self.n += 1
        history.keep(self.p.run, self.p.take, self.n)
        turns = [{"n": k, "version": f"versions/{k}", "outputs": [], "log_n": 0} for k in range(1, self.n + 1)]
        (self.p.run / history.FILE).write_text(json.dumps({"schema": "rushes.history/1", "turns": turns}))

    def back(self, n):
        for f in (self.p.run / "out").iterdir():
            if f.is_file():
                f.unlink()
        for f in (self.p.run / f"versions/{n}/out").iterdir():
            shutil.copy2(f, self.p.run / "out" / f.name)
        edits = self.p.run / f"versions/{n}/edits.json"
        (self.p.take / "edits.json").unlink(missing_ok=True)
        if edits.exists():
            shutil.copy2(edits, self.p.take / "edits.json")


@pytest.fixture
def versions(project):
    return Versions(project)


def test_a_version_put_back_is_judged_by_its_own_records(publish, project, versions):
    versions.keep()  # 1: complete
    project.edits(redact=[{"t0": 1.0, "t1": 2.0, "x": 0, "y": 0, "w": 0.2, "h": 0.2}])
    project.make(to="qa")
    versions.keep()  # 2: blurred, with the thumbnail from before; as long as the first
    assert "the thumbnails" in publish()["message"]
    project.edits(cut=[3])
    project.make()
    versions.keep()  # 3: complete
    assert publish() is None
    versions.back(1)
    assert publish() is None
    project.make(to="qa")  # the video is made again; the text is still its own
    assert publish() is None
    versions.back(2)
    refused(publish(), "the thumbnails")
    first = project.take
    other = project.take.parent / "copy"
    shutil.copytree(first, other, copy_function=shutil.copyfile)  # new times
    project.take, project.run = other, other / "_rushes" / P
    refused(publish(), "the thumbnails")
    project.take, project.run = first, first / "_rushes" / P
    project.command(publish()["fix"])
    assert publish() is None


def test_a_version_of_other_settings_put_back(publish, project, versions):
    """The runner sees nothing to do: its own video is finished, and the one that is there is not its own."""
    project.make(to="qa", **{"picture.exposure": "off"})
    (project.run / "out/master.mp4").write_bytes(b"another size")
    project.state(lambda d: d["files"]["out/master.mp4"].update(id=pipeline._file_id(project.run / "out/master.mp4")))
    versions.keep()
    project.make()
    versions.keep()
    versions.back(1)
    fix = refused(publish(), "the thumbnails")["fix"]
    assert fix.endswith(" --force") and "--only" not in fix
    project.command(fix)
    assert publish() is None


def test_an_older_version_put_back_over_a_newer_cut(publish, project, versions):
    """Its records name no edit, and the working files are of another one: the text alone would be of that."""
    project.edits(cut=[3])
    project.make(to="qa")
    project.state(without_inputs)
    project.state(lambda d: [d["stages"][n].update(at="2020-01-01T00:00:00Z") for n in ("package", "thumbnails")])
    versions.keep()
    project.edits(cut=[3, 4])
    project.make()
    versions.keep()
    versions.back(1)
    fix = refused(publish(), WORDS, UNKNOWN)["fix"]
    assert "--only" not in fix
    project.make("package", "thumbnails", force=True)  # not what it said
    assert publish()["kind"] == "gate_failed"
    project.command(publish()["fix"])
    assert publish() is None


def test_an_earlier_version_of_the_same_video_put_back(publish, project, versions):
    """The runner sees no difference, so the command makes the two steps again whatever it thinks."""
    project.edits(cut=[3])
    project.make(to="qa")
    versions.keep()
    project.make()
    versions.keep()
    assert publish() is None
    versions.back(1)
    state = project.run / "versions/1/state.json"
    records = state.read_text()
    state.unlink()  # as an older Rushes kept it: the length says it
    assert publish()["fix"].endswith("--only package thumbnails --force")
    meta = project.run / "out/meta.json"
    size = json.loads((project.run / "state.json").read_text())["files"]["out/meta.json"]["id"][0]
    doc = json.loads(meta.read_text())
    doc["snippet"]["description"] = ""
    doc["snippet"]["description"] = "x" * (size - len(json.dumps(doc)))
    meta.write_text(json.dumps(doc))  # as many letters as the new text: the size says nothing
    assert meta.stat().st_size == size
    assert publish()["fix"].endswith("--only package thumbnails --force")
    versions.back(1)
    state.write_text(records)
    fix = refused(publish())["fix"]
    assert fix.endswith("--only package thumbnails --force")
    project.command(fix)
    assert publish() is None


def test_a_version_kept_without_records(publish, project, versions):
    """Similar lengths cannot verify the layout of a restored video."""
    versions.keep()
    project.edits(cut=[3])
    project.make(to="qa")
    versions.keep()
    project.edits(cut=[3, 4])
    project.make()
    for f in project.run.glob("versions/*/state.json"):
        f.unlink()
    versions.back(1)
    film = project.run / "out/master.json"
    film.write_text(json.dumps({"runtime": 60.2}))  # a file is some frames longer or shorter than the edit
    assert publish()["kind"] == "gate_failed"
    film.write_text(json.dumps({"runtime": 60.3}))
    assert publish()["kind"] == "gate_failed"
    versions.back(2)
    error = publish()
    assert error["kind"] == "gate_failed" and "--only" not in error["fix"]
    project.command(error["fix"])
    assert publish() is None


def test_a_short_brings_its_own_words(publish, project, monkeypatch):
    """The title and the texts of the long video may be old: a Short that belongs to the cut goes up all the same."""
    monkeypatch.setattr("rushes.shorts_choice.verified", lambda *_: True)  # its own check: tests/test_shorts_choice.py
    clip = project.run / "out/short_1.mp4"
    clip.write_bytes(b"clip")
    items = [{"file": str(clip), "title": "Clip", "text": "Words.", "t0": 0.0, "t1": 1.0, "dur": 1.0}]
    project.edits(cut=[3])
    project.make(to="qa")
    project.make("shorts")
    (project.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": items}))
    error = publish("--short", "1")
    assert error is None


# ------------------------------------------------------------------------------------------ projects from before this


def without_inputs(doc):
    for rec in doc["stages"].values():
        rec.pop("inputs", None)


def test_an_older_rushes_says_so_and_the_command_helps(publish, project):
    """The times alone cannot establish layout or subtitle settings."""
    project.state(without_inputs)
    fix = refused(publish(), WORDS, UNKNOWN)["fix"]
    assert fix.endswith("--force") and "--only" not in fix
    project.command(fix)
    assert publish() is None


def test_an_older_project_whose_cut_moved_on(publish, project):
    """Nothing says of which cut the video is, so nothing is called right, and the text alone does not help."""
    project.state(without_inputs)
    project.edits(cut=[3])
    project.make("cut", "scan")
    project.state(lambda d: [d["stages"][n].update(at="2020-01-01T00:00:00Z") for n in ("render", "package", "thumbnails")])
    fix = publish()["fix"]
    assert "--only" not in fix
    project.make("package", "thumbnails", force=True)
    assert publish()["kind"] == "gate_failed"
    project.command(fix)
    assert publish() is None


@pytest.mark.parametrize("late", ["cut", "scan", "both gone"])
def test_an_older_project_with_text_newer_than_its_video(publish, project, late):
    """The video is older than the cut its text was made from, or nothing says when that was."""
    project.state(without_inputs)

    def times(doc):
        at = {"cut": 1, "scan": 1, "render": 2, "package": 4, "thumbnails": 4} | {late: 3}
        for n in doc["stages"].keys() & at.keys():
            doc["stages"][n]["at"] = f"2026-01-01T00:00:0{at[n]}Z"
        if late not in at.keys() - {"both gone"}:
            for n in ("cut", "scan"):
                del doc["stages"][n]["at"]

    project.state(times)
    assert UNKNOWN in publish()["message"]


def test_records_of_a_much_older_rushes(publish, project):
    """It starts them anew, so nothing is known of the files; they are not unfinished."""
    project.state(lambda d: d.update(schema=1))
    why = UNKNOWN
    project.command(refused(publish(), WORDS.replace("the chapters and", "the chapters, the captions and"), why)["fix"])
    assert publish() is None


@pytest.mark.parametrize("records", [{}, {"stages": {}}, {"package": None}, {"package": {"status": "done", "inputs": "x"}}])
def test_records_that_say_nothing(publish, project, records):
    """Never a traceback, and nothing is sent that is not known to be right."""

    def change(doc):
        keep = {n: doc["stages"][n] for n in ("render", "qa")}
        doc["stages"] = {**keep, **{k: v for k, v in records.items() if v and k != "stages"}}

    project.state(change)
    assert publish()["kind"] == "gate_failed"


# ------------------------------------------------------------------------------------- the command, and who shows it


@pytest.mark.parametrize("how", ["to-qa", "failed", "older", "newer"])
def test_the_command_ends_the_refusal(publish, project, how):
    project.edits(cut=[3])
    if how == "newer":
        project.make("cut", "scan", "package")
    else:
        project.make(to="qa")
    if how == "failed":
        project.state(lambda d: d["stages"]["package"].update(status="failed", key=None))
    elif how == "older":
        project.state(without_inputs)
        project.state(lambda d: d["stages"]["cut"].update(at="2098-01-01T00:00:00Z"))
    error = publish()
    project.command(error["fix"])
    assert publish() is None


def test_the_command_keeps_the_settings_of_the_call(publish, project):
    project.edits(cut=[3])
    project.make(to="qa")
    argv = ["--set", "package.title=My film", "--out", str(project.run), "--hardware", "cpu"]
    fix = publish(*argv)["fix"]
    if os.name != "nt":
        args = build_parser().parse_args(shlex.split(fix)[1:])
        assert (args.set[-1:], args.out, args.hardware) == (["package.title=My film"], str(project.run), "cpu")
        assert args.only == ["package", "thumbnails"]


@pytest.mark.parametrize(
    "damage",
    [
        lambda d: d["files"].update({"out/master.mp4": "x"}),
        lambda d: d["files"]["out/master.mp4"].update(id=5),
        lambda d: d["stages"]["thumbnails"]["inputs"].update({"out/meta.json": 5}),
        lambda d: d["stages"].update(package="x"),
    ],
)
def test_damaged_records_are_no_traceback(publish, project, capsys, damage):
    project.state(damage)
    error = publish()
    assert error is None or error["kind"] == "gate_failed"
    if error:
        (project.run / "state.json").unlink()  # as it says: a run stops at such a file
        project.command(error["fix"])
        assert publish() is None


def test_the_studio_and_the_agent_tools_say_it_before(project, capsys):
    """`rushes status` is what both read."""

    def status():
        capsys.readouterr()
        assert main(["status", str(project.take), "-p", P, "--json"]) == 0
        return json.loads(capsys.readouterr().out)["data"].get("publish_outdated")

    assert status() is None
    project.edits(cut=[3])
    project.make(to="qa")
    said = status()
    assert said["why"] == f"{WORDS} {OTHER}" and said["fix"].startswith("rushes run")
    assert said["run"] == {"only": ["package", "thumbnails"]}
    for name, doc in {"scan": {"policy": "fail", "hits": []}, "sentences": [], "words": []}.items():
        (project.run / f"work/{name}.json").write_text(json.dumps(doc))  # an agent gets nothing that was not looked through
    env = tools.call_tool("rushes_status", {"take": str(project.take), "profile": P}, root=project.take.parent)
    assert env["ok"], env["error"]
    assert env["data"]["publish_outdated"]["why"] == said["why"]  # what an agent gets
    project.state(lambda d: d["stages"]["package"].update(status="running"))
    with RunLock(project.run):
        assert status() is None  # it is being made
    project.state(lambda d: d["stages"]["package"].update(status="done"))
    (project.run / "out/qa.json").write_text('{"pass": false}')
    assert status() is None  # there is nothing to publish yet


def test_another_thumbnail_was_asked_for(publish, project):
    """No part of the video: `state.json` has what edits.json asked of each finished step."""
    project.edits(thumbnail={"text": "Other words"})
    project.make(to="qa")
    refused(publish(), "the thumbnails", "were made before your last change to them")
    project.command(publish()["fix"])
    assert publish() is None


# ------------------------------------------------------------------------------- a step that failed, or was killed in it


@pytest.mark.parametrize("status", ["failed", "running", "held"])
def test_a_step_that_ended_early_took_its_file_with_it(publish, project, status):
    """The thumbnails step removes the thumbnails first. Without them the video would go up with none, and nobody told."""
    (project.run / "out/thumbnail_1.jpg").unlink()
    project.state(lambda d: d["stages"]["thumbnails"].update(status=status, key=None))
    refused(publish(), "the thumbnails", "are not finished")
    project.state(lambda d: d["stages"]["package"].update(status=status, key=None))
    (project.run / "out/meta.json").unlink()
    fix = refused(publish(), WORDS, "are not finished")["fix"]
    assert before_publishing(project.ctx(), "rushes run x")["publish_outdated"]["why"].endswith(
        "are not finished"
    )  # what the studio says
    project.command(fix)
    assert publish() is None


def test_no_thumbnail_where_none_is_wanted(publish, project):
    """Never made, made none, or switched off after it failed: nothing is missing."""
    (project.run / "out/thumbnail_1.jpg").unlink()
    assert publish() is None
    project.state(lambda d: d["stages"]["thumbnails"].update(status="failed", key=None))
    assert publish("--set", 'stages.skip=["thumbnails"]') is None
    project.state(lambda d: d["stages"]["thumbnails"].update(status="skipped"))
    assert publish() is None
    project.state(lambda d: d["stages"].pop("thumbnails"))
    assert publish() is None


def test_text_that_waits_for_the_storyboard_is_still_the_text(publish, project):
    """A held step made nothing: what it finished before is there, and is judged like any other."""

    def hold(doc):
        doc["stages"]["package"] = {"status": "held", "at": "2099-01-01T00:00:00Z", "before": doc["stages"]["package"]}

    project.state(hold)
    assert publish() is None
    project.edits(cut=[3])
    project.make(to="qa")
    refused(publish())


# ---------------------------------------------------------------------------------------------------------- captions


def test_captions_of_another_edit(publish, project):
    """They are uploaded as a file of their own, and a run may end right after them."""
    project.edits(cut=[3])
    project.make(to="captions")
    fix = refused(publish(), "the captions")["fix"]
    assert "--only" not in fix  # only a new video has these captions
    project.command(fix)
    assert publish() is None


@pytest.mark.parametrize("correct", [False, True])
def test_separate_captions_can_be_updated(publish, project, correct):
    settings = {"captions.burn": "false"}
    project.make(**settings)
    master = project.run / "out/master.json"
    master.write_text(json.dumps({**json.loads(master.read_text()), "captions_burned": False}))
    if correct:
        project.edits(captions=[{"t": 0.0, "text": "Other words"}])
        assert publish() is None and publish.waits
    settings["captions.vtt"] = "false"
    assert project.make("captions", **settings) == ["captions"]
    assert (project.run / "work/captions.ass").exists()
    assert publish("--set", "captions.burn=false", "--set", "captions.vtt=false") is None
    assert publish.waits is None
    assert publish("--set", "captions.burn=true") is None
    project.edits(cut=[3])
    assert publish() is None and publish.waits
    project.make(to="captions", **settings)
    refused(publish(), "the captions")


@pytest.mark.parametrize("burned", [True, None, "false"])
def test_captions_with_other_words(publish, project, burned):
    """The same cut, but the video shows the words from before."""
    if burned is not None:
        (project.run / "out/master.json").write_text(json.dumps({"runtime": 60, "captions_burned": burned}))
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    project.make("captions")
    error = refused(publish(), "the captions", "were made again after the finished video")
    assert publish("--set", "captions.burn=false")["kind"] == "gate_failed"
    fix = error["fix"]
    project.command(fix)
    assert publish() is None


@pytest.mark.parametrize("there", [True, False])
@pytest.mark.parametrize("status", ["failed", "running"])
def test_captions_that_are_not_finished(publish, project, status, there):
    project.state(lambda d: d["stages"]["captions"].update(status=status, key=None))
    if not there:
        (project.run / "out/captions.srt").unlink()
    project.command(refused(publish(), "the captions", "are not finished")["fix"])
    assert publish() is None


def test_captions_that_are_still_right(publish, project):
    """Corrected by hand, or no file wanted."""
    srt = project.run / "out/captions.srt"
    srt.write_text("corrected by hand")
    assert publish() is None
    srt.unlink()
    assert publish() is None


def test_captions_of_a_version_put_back(publish, project, versions):
    versions.keep()
    project.edits(cut=[3])
    project.make()
    versions.keep()
    versions.back(1)
    assert publish() is None
    shutil.copy2(project.run / "versions/2/out/captions.srt", project.run / "out/captions.srt")
    fix = refused(publish(), "the captions")["fix"]
    project.command(fix)
    assert publish() is None


def test_captions_of_another_version_and_settings_that_wait(publish, project, versions):
    """The step is finished, so only a forced run writes its file again."""
    versions.keep()
    project.edits(cut=[3])
    project.make()
    shutil.copy2(project.run / "versions/1/out/captions.srt", project.run / "out/captions.srt")
    fix = refused(publish("--set", "picture.exposure=off"), "the captions")["fix"]
    project.command(fix)
    assert publish("--set", "picture.exposure=off") is None


def test_captions_of_an_older_rushes(publish, project):
    project.state(lambda d: d["stages"]["captions"].pop("inputs"))
    project.state(lambda d: d["stages"]["captions"].update(at="2099-01-01T00:00:00Z"))
    fix = refused(publish(), "the captions", UNKNOWN)["fix"]
    project.command(fix)
    assert publish() is None


# ------------------------------------------------------------------------------------- a change no run has made yet

DRAWN = {"overlays": [{"sid": 1, "kind": "callout"}]}
BLUR = [{"t0": 1.0, "t1": 2.0, "x": 0, "y": 0, "w": 0.2, "h": 0.2}]
CHANGES = [
    {"cut": [3]},
    {"redact": BLUR},
    {"captions": [{"t": 0.0, "text": "Other words"}]},
    {"profile": {"picture.layout": "pip"}},  # a setting the thumbnails read as well
    {"redact": BLUR, "cut": [3]},
]


@pytest.mark.parametrize("change", CHANGES, ids=lambda c: "+".join(c))
def test_a_change_that_waits_is_said_and_refuses_nothing(publish, project, change):
    """One rule for every change of the video, a blur as well: it is said until a run has made it."""
    assert publish() is None and publish.waits is None
    project.edits(**change)
    for _ in range(2):
        assert publish() is None
        assert publish.waits["why"] == WAITS and publish.waits["run"] == {}
        project.make("package", "thumbnails")  # neither puts it into the video, nor ends the notice
    project.make(*build_parser().parse_args(shlex.split(publish.waits["fix"])[1:]).only or [])
    assert publish() is None and publish.waits is None


def test_a_change_of_the_thumbnails_and_one_of_the_video(publish, project):
    """Only the thumbnail's own wish refuses, whatever else waits; the other one is said afterwards."""
    project.edits(thumbnail={"text": "Other words"}, redact=BLUR)
    fix = refused(publish(), "the thumbnails", "were made before your last change to them")["fix"]
    project.command(fix)
    assert publish() is None and publish.waits
    project.make()
    assert publish() is None and publish.waits is None


def test_the_status_says_both(project):
    """Also when a setting is in the way of the button: the named command leaves the other change out."""
    project.state(lambda d: d["stages"]["thumbnails"].update(status="failed", key=None))
    project.edits(redact=BLUR)
    for values in ({}, {"stages.skip": '["thumbnails"]'}):
        said = before_publishing(project.ctx(**values), "rushes run x")
        assert "--only" in said["publish_outdated"]["fix"] and said["publish_waits"]["why"] == WAITS
    project.edits(cut=[3])
    project.make(to="captions")
    assert before_publishing(project.ctx(), "rushes run x").keys() == {"publish_outdated"}  # a whole run makes both


def test_a_change_of_the_text(publish, project):
    """The title this video was given, not yet on the text."""
    project.edits(profile={"package.title": "A title of my own"})
    refused(publish(), "the title, the description and the chapters", "were made before your last change to them")
    project.command(publish()["fix"])
    assert publish() is None and publish.waits  # the steps that spell names read it too
    project.make()
    assert publish() is None and publish.waits is None


def older_edits(doc):
    for record in doc["stages"].values():
        record["edits"] = record["edits"][:32]
    doc["stages"]["render"].pop("made_for")


@pytest.mark.parametrize(
    ("change", "what"),
    [
        ({"profile": {"package.title": "My first week at sea"}}, "the title, the description and the chapters"),
        ({"profile": {"package.tags": ["Travel"]}, "cut": [3]}, "the title, the description and the chapters"),
        ({"thumbnail": {"text": "New words"}, "redact": BLUR}, "the thumbnails"),
    ],
)
def test_an_older_run_still_checks_the_text_and_thumbnails(publish, project, change, what):
    project.state(older_edits)
    project.edits(**change)
    fix = refused(publish(), what, "were made before your last change to them")["fix"]
    project.command(fix)
    assert publish() is None


def test_an_older_cover_can_change_alongside_a_blur(publish, project, versions):
    project.edits(thumbnail={"text": "First words"}, profile={"picture.layout": "pip"})
    project.make()
    project.state(older_edits)
    versions.keep()
    project.edits(thumbnail={"text": "First words"}, redact=BLUR)
    assert publish() is None and publish.waits
    project.edits(thumbnail={"text": "New words"}, redact=BLUR)
    refused(publish(), "the thumbnails", "were made before your last change to them")
    (project.run / "versions/1/edits.json").unlink()
    refused(publish(), "the thumbnails", "may not include your latest changes")


def test_a_project_from_before_does_not_guess(publish, project):
    """A blur alone still waits, even though the thumbnails read it too."""
    project.state(older_edits)
    project.edits(redact=BLUR)
    assert publish() is None and publish.waits
    project.edits(thumbnail={"text": "Other words"})
    refused(publish(), "the thumbnails", "were made before your last change to them")  # nothing of the video waits


def test_an_older_project_beside_a_kept_version(publish, project, versions):
    """Every run keeps its version. Its records are a copy, and say no more than those of the project."""
    project.state(lambda d: d["stages"]["render"].pop("made_for"))
    versions.keep()
    project.edits(cut=[3])
    project.make("cut", "scan")
    assert publish() is None and publish.waits["why"] == WAITS


def test_a_second_blur_and_a_draft(publish, project):
    """A draft makes the first steps only: they have the change, the video has not."""
    project.edits(redact=BLUR)
    project.make()
    assert publish() is None and publish.waits is None
    project.edits(redact=[*BLUR, {**BLUR[0], "x": 0.5}])
    assert publish() is None and publish.waits
    project.make("cut", "scan")
    assert publish() is None and publish.waits
    project.make()
    assert publish() is None and publish.waits is None


@pytest.mark.parametrize(("change", "last"), [({"cut": [3]}, "scan"), ({"redact": BLUR}, "scan"), (DRAWN, "graphics")])
def test_a_run_that_ended_before_the_video(publish, project, change, last):
    """Its steps have the change by now, and the video has it not. Undone, the video has everything again."""
    project.edits(**change)
    project.make(to=last)
    assert publish() is None and publish.waits["why"] == WAITS
    project.edits()
    assert publish() is None and publish.waits is None
    project.make()
    assert publish() is None and publish.waits is None


@pytest.mark.parametrize("change", [{"captions": [{"t": 0.0, "text": "Other words"}]}, {"redact": BLUR}, {"cut": [3]}], ids=list)
def test_a_change_after_a_version_was_put_back(publish, project, versions, change):
    """The runner thinks it has made this video already, and would leave the one that was put back."""
    versions.keep()
    project.edits(**change)
    project.make()
    versions.keep()
    versions.back(1)
    project.edits(**change)
    assert publish() is None and publish.waits["fix"].endswith(" --force") and publish.waits["run"] == {"force": True}
    project.command(publish.waits["fix"])
    assert publish() is None and publish.waits is None


@pytest.mark.parametrize(
    "wish", [{"thumbnail": {"text": "New words"}}, {"profile": {"package.title": "Another title"}}], ids=list
)
def test_a_wish_after_a_version_was_put_back(publish, project, versions, wish):
    versions.keep()
    project.edits(cut=[3])
    project.make()
    versions.keep()
    versions.back(1)
    project.edits(**wish)
    error = publish()
    assert "were made before your last change to them" in error["message"]
    project.command(error["fix"])
    assert publish() is None


def test_an_earlier_result_that_was_brought_back(project):
    """It answers the edits as they are now, whatever they were when it was made."""
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    ctx = project.ctx()
    pipeline.mark(ctx, "captions", "done", key="k", note="brought back", edits="0" * 64)
    record = pipeline.load_state(ctx)["stages"]["captions"]
    assert record["edits"] == pipeline.edits_asked(ctx, pipeline.load_stages()["captions"]) != "0" * 64


def test_a_part_that_is_made_again_in_a_copied_project(publish, project, tmp_path):
    """The files have new times there, so a step notes them by their content and no longer by the step that made them."""
    other = tmp_path / "copy"
    shutil.copytree(project.take, other, copy_function=shutil.copyfile)
    project.take, project.run = other, other / "_rushes" / P
    project.make("package", "thumbnails", force=True)
    # nothing tells it from a file that was changed by hand and is as long as before: refused, and said as what it is
    project.command(refused(publish(), why="may be from a different edit than the finished video")["fix"])
    assert publish() is None


@pytest.mark.parametrize("longer", [False, True])
@pytest.mark.parametrize("name", ["redact", "words"])
def test_a_work_file_that_was_changed_by_hand(publish, project, name, longer):
    """A blur that was moved: the video has it in the new place, and the thumbnail can show what it hides now."""
    rel = project.run / f"work/{name}.json"
    text = rel.read_text()
    rel.write_text(text.replace(name if name in text else '"by"', "x" * len(name if name in text else '"by"')) + " " * longer)
    os.utime(rel, ns=(1, 1))
    project.make("render", "qa", force=True)
    why = OTHER if longer else "may be from a different edit than the finished video"
    what = {"redact": "the thumbnails", "words": WORDS.replace("the chapters and", "the chapters, the captions and")}[name]
    project.command(refused(publish(), what, why)["fix"])
    assert publish() is None


def test_captions_beside_a_video_of_captions_changed_by_hand(publish, project):
    (project.run / "work/captions.ass").write_text("changed by hand")
    project.make("render", "qa", force=True)
    assert publish() is None
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    project.make("captions")
    project.state(lambda d: d["stages"]["captions"].update(at="2099-01-01T00:00:00Z"))
    refused(publish(), "the captions", "were made again after the finished video")


@pytest.mark.parametrize("records", ["[" * 100_000 + "]" * 100_000, "[]", "no json"], ids=lambda r: r[:7])
def test_a_text_file_that_is_damaged(publish, project, records):
    (project.run / "out/meta.json").write_text(records)
    project.command(refused(publish(), "the title, the description and the chapters", "cannot be read")["fix"])
    assert publish() is None


def test_two_versions_with_the_same_video(publish, project, versions):
    """It fits the edits of one of them."""
    project.edits(captions=[{"t": 0.0, "text": "Other words"}])
    project.make()
    versions.keep()
    project.state(lambda d: d["stages"]["render"]["made_for"].update(captions="x" * 64))
    assert publish() is None and publish.waits is None


def test_a_video_that_was_changed_by_hand(publish, project, versions):
    """It is judged by the step that made it, like every other file."""
    film = project.run / "out/master.mp4"
    film.write_bytes(film.read_bytes() + b"louder")
    assert publish() is None and publish.waits is None
    project.edits(redact=BLUR)
    assert publish() is None and publish.waits
    project.make(to="qa")
    film.write_bytes(film.read_bytes() + b"louder")
    refused(publish(), "the thumbnails")


@pytest.mark.parametrize("name", ["edl", "words", "ingest", "redact", "picture", "broll"])
def test_everything_that_says_which_edit_it_is(publish, project, name):
    """The video was made again with another one of these than the text and the thumbnails."""

    def change(doc):
        for n in ("package", "thumbnails"):
            doc["stages"][n]["inputs"][f"work/{name}.json"] = "of an earlier run"

    project.state(change)
    refused(publish())


def test_nothing_waits_when_the_edit_is_back(publish, project, versions):
    project.edits(cut=[3])
    assert publish() is None and publish.waits
    project.edits()
    assert publish() is None and publish.waits is None
    versions.keep()
    project.edits(cut=[3])
    project.make()
    versions.keep()
    versions.back(1)  # with the edits of then
    assert publish() is None and publish.waits is None


def test_what_waits_is_said_on_the_terminal_and_in_the_status(project, capsys):
    project.edits(redact=BLUR)
    argv = [str(project.take), "-p", P]
    assert main(["publish", *argv, "--dry-run"]) == 0
    assert f"{WAITS[0].upper()}{WAITS[1:]}. To make them: rushes run " in capsys.readouterr().out
    assert main(["status", *argv, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert "publish_outdated" not in data and data["publish_waits"]["why"] == WAITS


def test_the_warning_comes_before_the_upload(project, capsys, monkeypatch):
    project.edits(redact=BLUR)
    warning = WAITS.capitalize()

    def upload(meta, privacy, confirm_public):
        assert capsys.readouterr().out.count(warning) == 1
        return {"video_id": "v", "requested": privacy, "read_back": privacy}

    monkeypatch.setattr("rushes.publish.youtube.upload", upload)
    assert main(["publish", str(project.take), "-p", P, "--set", "publish.synthetic_media=false"]) == 0
    after = capsys.readouterr().out
    assert "uploaded v" in after and warning not in after


# --------------------------------------------------------------------------------- a killed run, and damaged versions


def _status(project, capsys):
    capsys.readouterr()
    assert main(["status", str(project.take), "-p", P, "--json"]) == 0
    return json.loads(capsys.readouterr().out)["data"].get("publish_outdated")


def test_the_status_after_a_killed_run(publish, project, capsys):
    """Its step is marked "running" for ever; only the lock says whether a run is alive."""
    project.state(lambda d: d["stages"]["thumbnails"].update(status="running"))
    with RunLock(project.run):
        assert _status(project, capsys) is None  # it is being made
        project.state(lambda d: d["stages"]["thumbnails"].update(status="failed"))
        assert _status(project, capsys) is None  # between two steps
    project.state(lambda d: d["stages"]["thumbnails"].update(status="running"))
    said = _status(project, capsys)
    assert said["why"] == "the thumbnails are not finished"
    assert said["why"] in publish()["message"]


@pytest.mark.parametrize("records", ['{"stages":' + "[" * 100_000 + "]" * 100_000 + "}"], ids=["deep"])
def test_a_damaged_file_is_not_the_records_fault(publish, project, records):
    """The length of the video is one thing it is compared by; the records are fine."""
    (project.run / "out/master.json").write_text(records)
    assert publish() is None


@pytest.mark.parametrize("name", ["state.json", "out/qa.json"])
@pytest.mark.parametrize(
    "records", ["[" * 100_000 + "]" * 100_000, "[]", "5", '{"stages":[],"failed":5}', "no json"], ids=lambda r: r[:9]
)
def test_a_file_that_says_the_check_passed_is_damaged(publish, project, name, records):
    (project.run / name).write_text(records)
    error = publish()
    assert error["kind"] == "gate_failed" and f"{Path(name).name} is damaged" in error["message"], error
    (project.run / name).unlink()
    project.command(error["fix"])
    assert publish() is None


@pytest.mark.parametrize(
    "records",
    [
        '{"stages":{},"files":["x"]}',
        '{"stages":{"render":"x"},"files":{}}',
        '{"stages":{},"files":{"out/master.mp4":"x"}}',
        '{"stages":{},"files":{"out/master.mp4":{"id":5}}}',
        '{"stages":{"render":{"inputs":{"work/edl.json":5}}}}',
        '{"stages":' + "[" * 100_000 + "]" * 100_000 + "}",
        '{"stages":' + '{"a":' * 100_000 + "1" + "}" * 100_000 + "}",
        "[]",
        "not json",
    ],
    ids=lambda r: r[:40],
)
def test_a_damaged_version_is_not_the_projects_fault(publish, project, versions, capsys, records):
    """It is as if that version was kept without records; the project's own are fine."""
    versions.keep()
    (project.run / "versions/1/state.json").write_text(records)
    assert publish() is None
    assert _status(project, capsys) is None
    project.edits(cut=[3])
    project.make(to="qa")
    project.command(refused(publish())["fix"])
    assert publish() is None


# ------------------------------------------------------------------------------------------------ the command on Windows


def _as_cmd_reads(line):
    """The words a program gets from a line typed into Windows' command prompt, or None when it splits the line."""
    quoted, passed, signs = False, "", iter(line)
    for c in signs:  # the prompt first
        if c == "^" and not quoted:
            c = next(signs)
        elif c == '"':
            quoted = not quoted
        elif c in "&|<>^()" and not quoted:
            return None
        passed += c
    line = passed
    words, word, quoted, i = [], None, False, 0
    while i < len(line):
        n = len(line[i:]) - len(line[i:].lstrip("\\"))
        i += n
        if n and line[i : i + 1] == '"':
            word = (word or "") + "\\" * (n // 2)
            if n % 2:
                word, i = word + '"', i + 1
            continue
        if n:
            word = (word or "") + "\\" * n
            continue
        c = line[i]
        i += 1
        if c == '"':
            quoted, word = not quoted, word or ""
        elif c in " \t" and not quoted:
            words, word = [*words, *([word] if word is not None else [])], None
        else:
            word = (word or "") + c
    return [*words, *([word] if word is not None else [])]


@pytest.mark.parametrize(
    "words",
    [
        [r"D:\R&D"],
        [r"D:\R&D" + "\\"],
        [r"D:\my takes" + "\\"],
        [r"D:\takes\harbour", "--only", "package"],
        [r"D:\a (1)", r"E:\a(1)", "x^y", "a|b", "a<b>c", ""],
        ["stages.skip=['thumbnails']", 'stages.skip=["thumbnails"]', "package.title=R&D"],
        ['package.title=The "R & D" film', 'a"&|<>^()"b', "end\\"],
    ],
)
def test_a_command_typed_on_windows_keeps_its_words(words):
    line = typed(words, windows=True)
    assert _as_cmd_reads(line) == words
    if words == [r"D:\takes\harbour", "--only", "package"]:
        assert '"' not in line


def test_a_command_typed_elsewhere():
    assert shlex.split(typed(["a b", "x&y", "it's"], windows=False)) == ["a b", "x&y", "it's"]


def test_the_storyboard_command_keeps_the_take_and_output_folders(publish, project, tmp_path):
    project.state(lambda d: d["stages"]["thumbnails"].update(status="failed"))
    out = project.run.rename(tmp_path / "first cut & notes")
    fix = publish("--out", str(out), "--set", "review.storyboard=ask")["fix"]
    command = fix.split("`")[1]
    words = _as_cmd_reads(command) if os.name == "nt" else shlex.split(command)
    assert words == ["rushes", "storyboard", "make", str(project.take), "--profile", P, "--out", str(out)]


@pytest.mark.e2e
def test_a_storyboard_that_waits_for_approval_is_named_first(sample_run, capsys):
    """The command alone would stop at it, and a button would update nothing."""
    from rushes.storyboard import approve

    from .test_storyboard_approve import approve_cli, board, ctx_of, edit

    def said(field):
        return before_publishing(ctx_of(sample_run), "rushes run x").get(field)

    board(sample_run, capsys)
    assert said("publish_waits") is None  # nobody approved it: the video is not behind it
    state = sample_run.out / "state.json"
    records = state.read_text()
    doc = json.loads(records)
    doc["stages"]["thumbnails"].update(status="failed", key=None)
    state.write_text(json.dumps(doc))
    assert said("publish_outdated")["run"]
    approve.remember(sample_run.take, P, "ask")  # somebody wanted to see it first
    old = said("publish_outdated")
    assert old["fix"].startswith("the storyboard comes first: ") and "rushes storyboard approve " in old["fix"]
    assert "; then rushes run x --only" in old["fix"] and "run" not in old
    state.write_text(records)
    assert approve_cli(sample_run) == 0
    capsys.readouterr()
    assert said("publish_waits") == {"why": WAITS, "fix": "rushes run x", "run": {}}  # approved, and not made yet
    edit(sample_run, "title", "Another title", "storyboard-1")
    waiting = said("publish_waits")
    assert waiting["why"] == WAITS and "run" not in waiting and waiting["fix"].endswith("; then rushes run x")
    assert approve_cli(sample_run) == 0
    capsys.readouterr()
    assert said("publish_waits") == {"why": WAITS, "fix": "rushes run x", "run": {}}  # approved, and not made yet


@pytest.mark.e2e
def test_the_button_of_the_studio_on_a_real_server(sample_run):
    """The whole way of a click: the status of a real server, the body the page makes of it (``updateRequestFor``,
    ui/tests/unit/api.test.ts), and a real run. There is no storyboard here, and the run must not wait for one."""
    pytest.importorskip("starlette")
    from .test_serve_runs import AUTH, _wait, make_client

    run = sample_run.take / "_rushes" / P
    shutil.move(str(sample_run.out), run)
    project = Project(sample_run.take)
    project.state(lambda d: d["stages"]["thumbnails"].update(status="failed", key=None))
    project.state(lambda d: d["stages"]["package"].update(status="failed", key=None))
    c = make_client(sample_run.take.parent)

    def said():
        return c.get(f"/api/takes/take/status?profile={P}", headers=AUTH).json()["data"].get("publish_outdated")

    what = said()["run"]
    assert what == {"only": ["package", "thumbnails"]}
    r = c.post("/api/takes/take/run", json={"profile": P, **what, "set": []}, headers=AUTH)
    assert r.status_code == 202, r.text
    v = _wait(c, r.json()["data"]["run_id"], lambda v: v["state"] in ("done", "failed"), secs=120)
    assert v["state"] == "done", v["stderr_tail"]
    records = pipeline.load_state(project.ctx())["stages"]
    assert [records[n]["status"] for n in ("package", "thumbnails")] == ["done", "done"]
    assert said() is None


@pytest.mark.e2e
def test_the_steps_of_the_report(sample_run, capsys):
    """With the real steps: finish, cut the first sentence, run to the check; then the command in the answer."""
    from .conftest import SAMPLE_ARGS

    args = [str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out)]

    def answer(argv):
        capsys.readouterr()
        rc = main([*argv, "--json"])
        return rc, json.loads(capsys.readouterr().out)

    dry = ["publish", *args, "--dry-run"]
    rc, env = answer(dry)
    assert rc == 0
    before = env["data"]["body"]["snippet"]["description"]
    assert "waits" not in env["data"]
    (sample_run.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [0]}))
    rc, env = answer(["run", *args, "--to", "qa"])
    assert rc == 0 and OTHER in env["data"]["publish_outdated"]["why"]
    rc, env = answer(dry)
    assert rc == 1
    refused(env["error"])
    if os.name != "nt":
        rc, ran = answer(shlex.split(env["error"]["fix"])[1:])
        assert rc == 0 and "publish_outdated" not in ran["data"]
        rc, env = answer(dry)
        assert rc == 0 and env["data"]["body"]["snippet"]["description"] != before
        assert "waits" not in env["data"]


@pytest.mark.e2e
def test_a_blur_that_waits_with_the_real_steps(sample_run, capsys):
    """Said, not refused, and the thumbnails alone do not end the notice: only a new video has the blur."""
    from .conftest import SAMPLE_ARGS

    args = [str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out)]

    def answer(argv):
        capsys.readouterr()
        rc = main([*argv, "--json"])
        return rc, json.loads(capsys.readouterr().out)

    box = {"rush": "main", "t0": 1.0, "t1": 3.0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}
    (sample_run.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "redact": [box]}))
    film = (sample_run.out / "out/master.mp4").read_bytes()
    dry = ["publish", *args, "--dry-run"]
    for _ in range(2):
        rc, env = answer(dry)
        assert rc == 0 and env["data"]["waits"]["why"] == WAITS
        rc, ran = answer(["run", *args, "--only", "package", "thumbnails"])
        assert rc == 0 and ran["data"]["publish_waits"]["why"] == WAITS
    assert (sample_run.out / "out/master.mp4").read_bytes() == film
    if os.name != "nt":
        rc, ran = answer(shlex.split(env["data"]["waits"]["fix"])[1:])
        assert rc == 0 and not ran["data"].keys() & {"publish_waits", "publish_outdated"}
        assert (sample_run.out / "out/master.mp4").read_bytes() != film
        rc, env = answer(dry)
        assert rc == 0 and "waits" not in env["data"]


@pytest.mark.parametrize(
    ("name", "data", "needed"),
    [
        ("graphics", {"end_screen": {"slots": [{"x": 0.2}]}}, {"package", "thumbnails"}),
        ("screen", {"decisions": [{"source": "screen"}]}, {"thumbnails"}),
        ("broll", INSERT, {"thumbnails"}),
    ],
)
def test_publish_after_layout_changed_through_qa(publish, project, name, data, needed):
    assert publish() is None
    (project.run / f"work/{name}.json").write_text(json.dumps(data))
    project.make("render", "qa", force=True)
    error = publish()
    assert error and error["kind"] == "gate_failed"
    assert needed <= set(project.command(error["fix"]))
    assert publish() is None


def test_publish_matches_graphics_with_numeric_digest_prefix(publish, project):
    path = project.run / "work/graphics.json"
    path.write_bytes(
        b'{"schema": "rushes.graphics/1", "engine": null, "reason": "no cues", "cues": [], '
        b'"skipped": [{"kind": "lower-third", "t": 48.96, "reason": "no room"}]}'
    )
    project.make("render", "qa", "package", "thumbnails", force=True)
    records = pipeline.load_state(project.ctx())["stages"]
    assert {records[s]["inputs"]["work/graphics.json"] for s in ("qa", "package", "thumbnails")} == {
        "graphics.json:163632188626754e"
    }
    assert publish() is None


@pytest.mark.parametrize("stage", ["qa", "package", "thumbnails"])
def test_publish_needs_layout_evidence(publish, project, stage):
    project.state(lambda d: d["stages"][stage]["inputs"].pop("work/graphics.json", None))
    error = publish()
    assert error and error["kind"] == "gate_failed"
    project.command(error["fix"])
    assert publish() is None


@pytest.mark.parametrize("setting", ["package.title=New", "thumbnails.count=2"])
def test_publish_checks_current_output_settings(publish, project, setting):
    error = publish("--set", setting)
    assert error and error["kind"] == "gate_failed"
    project.command(error["fix"])
    assert publish("--set", setting) is None


@pytest.mark.parametrize(("stage", "setting"), [("package", "package.title"), ("thumbnails", "thumbnails.count")])
def test_incomplete_output_settings_are_replaced(publish, project, stage, setting):
    ctx = project.ctx()
    ctx.profile.values.pop(setting)
    project.state(lambda d: d["stages"][stage].update(style=pipeline.style_values(ctx, stage)))
    error = publish()
    assert error and error["kind"] == "gate_failed"
    fix = before_publishing(project.ctx(), f"rushes run {typed([str(project.take)])} -p {P}")["publish_outdated"]["fix"]
    assert stage in project.command(fix)
    assert publish() is None


@pytest.mark.parametrize("legacy", [True, False])
def test_credits_added_after_package(project, legacy):
    from .test_credit_everywhere import _doc

    rel = "work/broll.json"
    if legacy:
        project.state(lambda d: d["stages"]["package"]["inputs"].pop(rel, None))
    else:
        assert pipeline.load_state(project.ctx())["stages"]["package"]["inputs"][rel] == "empty"
    (project.run / rel).write_text(json.dumps({**INSERT, "sources": {"clip": _doc("walk.mkv")}}))
    project.make("render", "qa", "thumbnails", force=True)
    command = f"rushes run {typed([str(project.take)])} -p {P}"
    error = before_publishing(project.ctx(), command).get("publish_outdated")
    assert error and "package" in project.command(error["fix"])
    assert "publish_outdated" not in before_publishing(project.ctx(), command)


def test_stage_style_does_not_keep_old_private_values(project):
    ctx = project.ctx()
    ctx.profile.values.update({"package.title": "Private working title", "brand_values.logo": r"C:\private\logo.png"})
    pipeline.mark(ctx, "package", "done")
    saved = json.loads((project.run / "state.json").read_text())["stages"]["package"]
    assert "private" not in json.dumps(saved).lower()
    project.state(lambda d: d["stages"]["package"].update(style=ctx.profile.subset(["package", "brand_values"])))
    stage = pipeline.load_state(project.ctx())["stages"]["package"]
    assert "private" not in json.dumps(stage).lower()
    assert stage["style"] != pipeline.style_values(project.ctx(), "package")
