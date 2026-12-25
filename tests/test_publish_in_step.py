"""`rushes publish` sends the title, the description, the chapters and the thumbnails only with the video they belong to (#1117)."""

from __future__ import annotations

import json
import os
import shlex
import shutil
from pathlib import Path

import pytest

from rushes import pipeline
from rushes.cli import build_parser, main
from rushes.profiles import load
from rushes.publish.in_step import OTHER, before_publishing

P = "talking-head"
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
        deps, order = pipeline.stage_graph(ctx.profile, stages), []

        def add(n):
            if n not in order:
                for d in sorted(deps[n]):
                    add(d)
                order.append(n)

        for n in pipeline.STAGE_NAMES:
            add(n)
        wanted = set(only) or set(pipeline.STAGE_NAMES)
        wanted -= {"package", "thumbnails", "shorts"} if to == "qa" else set()
        made = []
        for n in order:
            rec = pipeline.load_state(ctx)["stages"].get(n, {})
            if n not in wanted or (
                not force and rec.get("status") == "done" and rec.get("key") == pipeline.cache_key(ctx, stages[n])
            ):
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
            said = {"edits": edits} if rel in pipeline.CONTENT_KEYED else {"by": n, "edits": edits}
            (self.run / rel).write_text(json.dumps(said))
        out = self.run / "out"
        if n == "render":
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
        """Does what the command in an answer says."""
        args = build_parser().parse_args(shlex.split(fix[fix.index("rushes run") :])[1:])
        assert (Path(args.take), args.profile) == (self.take, P)
        values = dict(v.split("=", 1) for v in args.set)
        return self.make(*(args.only or []), to=args.to, force=args.force, **values)


@pytest.fixture(scope="module")
def _base(tmp_path_factory):
    take = tmp_path_factory.mktemp("in-step") / "my take"
    shutil.copytree(Path(__file__).parents[1] / "examples" / "sample-take", take)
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
    refused(publish(), "the thumbnails", "were made before the title")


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
    assert "take thumbnails out of stages.skip, then rushes run" in publish("--set", skip)["fix"]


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


def test_still_right_while_an_edit_waits(publish, project):
    """No run has made it: the video, its text and its thumbnails are all of the edit before."""
    project.edits(cut=[3])
    assert publish() is None
    project.make("cut", "scan")  # a draft makes these too
    assert publish() is None


def test_still_right_after_a_change_by_hand(publish, project):
    meta = project.run / "out/meta.json"
    doc = json.loads(meta.read_text())
    doc["snippet"]["title"] = "A title of my own"
    meta.write_text(json.dumps(doc))
    assert publish() is None


def test_still_right_in_a_copied_project(publish, project, tmp_path):
    other = tmp_path / "copy"
    shutil.copytree(project.take, other, copy_function=shutil.copyfile)  # new times
    project.take, project.run = other, other / "_rushes" / P
    assert publish() is None


def test_an_earlier_version_put_back(publish, project):
    """`rushes version revert` puts the files back, not the records of the run: the two files say it themselves."""
    first = project.run.parent / "first"
    shutil.copytree(project.run / "out", first)
    project.edits(cut=[3])
    project.make(to="qa")
    refused(publish())
    second = project.run.parent / "second"  # a version whose text was old already
    shutil.copytree(project.run / "out", second)
    shutil.copytree(first, project.run / "out", dirs_exist_ok=True)
    (project.take / "edits.json").unlink()
    assert publish() is None
    project.make()
    assert publish() is None
    shutil.copytree(second, project.run / "out", dirs_exist_ok=True)
    assert "--only" not in refused(publish(), "the title, the description and the chapters")["fix"]


def test_an_earlier_version_of_the_same_video_put_back(publish, project):
    """Finished to the check only, then brought up to date, then the version from in between put back."""
    project.edits(cut=[3])
    project.make(to="qa")
    text = (project.run / "out/meta.json").read_text()
    project.make()
    assert publish() is None
    (project.run / "out/meta.json").write_text(text)
    fix = refused(publish(), "the title, the description and the chapters")["fix"]
    assert fix.endswith("--force")
    project.command(fix)
    assert publish() is None


def test_a_short_brings_its_own_words(publish, project):
    clip = project.run / "out/short_1.mp4"
    clip.write_bytes(b"clip")
    items = [{"file": str(clip), "title": "Clip", "text": "Words.", "t0": 0.0, "t1": 1.0, "dur": 1.0}]
    project.edits(cut=[3])
    project.make("cut", "scan", "render", "qa", "shorts")
    project.make(to="qa")
    (project.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": items}))
    error = publish("--short", "1")
    assert error is None or error["stage"] == "shorts"


# ------------------------------------------------------------------------------------------ projects from before this


def without_inputs(doc):
    for rec in doc["stages"].values():
        rec.pop("inputs", None)


def test_an_older_rushes_says_so_and_the_command_helps(publish, project):
    """Its records do not name the edit. The times then say whether the cut came later."""
    project.state(without_inputs)
    assert publish() is None
    project.state(lambda d: d["stages"]["cut"].update(at="2099-01-01T00:00:00Z"))
    fix = refused(publish(), WORDS, "were made by an older Rushes, which did not note the edit they belong to")["fix"]
    assert fix.endswith("--only package thumbnails --force")
    project.command(fix)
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


@pytest.mark.parametrize("how", ["to-qa", "failed", "older", "newer", "put-back"])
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
    elif how == "put-back":
        (project.run / "out/master.mp4").write_bytes(b"another")
        (project.run / "out/master.json").write_text('{"runtime": 99}')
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
    project.state(lambda d: d["stages"]["package"].update(status="running"))
    assert status() is None  # it is being made
    project.state(lambda d: d["stages"]["package"].update(status="done"))
    (project.run / "out/qa.json").write_text('{"pass": false}')
    assert status() is None  # there is nothing to publish yet


def test_what_was_asked_of_the_thumbnails_since(project, monkeypatch):
    """The record of what edits.json asked of a finished step comes with #1118: where it is there, it is used."""
    asked = []

    def still_asks(ctx, st, record, coming=None):
        asked.append(st.name)
        return st.name == "thumbnails"

    monkeypatch.setattr(pipeline, "still_asks", still_asks, raising=False)
    said = before_publishing(project.ctx(), "rushes run x")
    assert said["why"] == "the thumbnails were made before your last change to them" and asked == ["package", "thumbnails"]


@pytest.mark.skipif(not hasattr(pipeline, "still_asks"), reason="comes with #1118")
def test_another_thumbnail_was_asked_for(publish, project):
    project.edits(thumbnail={"text": "Other words"})
    project.make(to="qa")
    refused(publish(), "the thumbnails", "were made before your last change to them")
    project.command(publish()["fix"])
    assert publish() is None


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
