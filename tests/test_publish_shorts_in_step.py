"""`rushes publish --short N` sends a Short only with the edit, the captions and the settings of the finished video (#1115)."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from rushes import pipeline
from rushes.cli import build_parser
from rushes.publish.in_step import before_publishing
from tests.test_publish_in_step import BLUR, P, _base, project, publish, versions  # noqa: F401 - fixtures


@pytest.fixture(autouse=True)
def listed(project, monkeypatch):  # noqa: F811
    """The step writes a list of two Shorts. Whether their words fit the cut has its own check (tests/test_shorts_choice.py)."""
    monkeypatch.setattr("rushes.shorts_choice.verified", lambda *_: True)
    write = project.write

    def with_shorts(n, outputs):
        write(n, outputs)
        if n == "shorts":
            items = []
            for k in (1, 2):
                clip = project.run / f"out/short_{k}.mp4"
                clip.write_bytes(b"clip" * k)
                items.append({"file": str(clip), "title": "Clip", "text": "Words.", "t0": 0.0, "t1": 1.0, "dur": 1.0})
            (project.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": items}))

    monkeypatch.setattr(project, "write", with_shorts)
    project.make("shorts", force=True)


def refused(error, why="are from a different edit than the finished video"):
    assert error and error["kind"] == "gate_failed" and error["stage"] == "shorts", error
    assert error["message"] == f"publish refused: the Shorts {why}. To make them again: {error['fix']}"
    return error


def command(project, fix):  # noqa: F811
    """Runs the command that an answer names."""
    args = build_parser().parse_args(shlex.split(fix.replace("\\", "/"))[1:])
    assert (Path(args.take), args.profile) == (project.take, P)
    return project.make(*(args.only or []), force=args.force, **dict(v.split("=", 1) for v in args.set))


def said(project):  # noqa: F811
    return before_publishing(project.ctx(), "rushes run x").get("shorts_outdated")


@pytest.mark.parametrize(
    "change",
    [{"cut": [3]}, {"redact": BLUR}, {"captions": [{"t": 0.0, "text": "Other words"}]}, {"profile": {"captions.size": 0.09}}],
    ids=["a cut", "a blur", "other captions", "a caption setting"],
)
def test_an_edit_and_a_run_to_the_check(publish, project, change):  # noqa: F811
    assert publish("--short", "1") is None and said(project) is None
    project.edits(**change)
    project.make(to="qa")
    fix = refused(publish("--short", "1"))["fix"]
    refused(publish("--short", "2"))
    assert said(project)["run"] == {} and said(project)["why"] in refused(publish("--short", "1"))["message"]
    assert "shorts" in command(project, fix)
    assert publish("--short", "1") is None and said(project) is None


@pytest.mark.parametrize(
    ("change", "asks"),
    [({"shorts": [{"from": 1, "to": 2}]}, "another choice"), ({"profile": {"shorts.fit": "crop"}}, "a setting")],
)
def test_a_wish_for_the_shorts_alone(publish, project, change, asks):  # noqa: F811
    project.edits(**change)
    fix = refused(publish("--short", "1"), "were made before your last change to them")["fix"]
    assert publish() is None, "the long video does not need them"
    command(project, fix)
    assert publish("--short", "1") is None


def test_a_style_that_changed(publish, project, monkeypatch):  # noqa: F811
    from rushes import profiles

    read = profiles.load

    def changed(*args, **kwargs):
        prof = read(*args, **kwargs)
        prof.values["shorts.fit"] = "blur"
        return prof

    monkeypatch.setattr(profiles, "load", changed)
    refused(publish("--short", "1"), "were made with other settings")


def test_still_right(publish, project):  # noqa: F811
    """The video alone made again, a change that waits, a flag of one run, and what is not about the Shorts."""
    project.make("render", "qa", force=True)
    assert publish("--short", "1") is None
    project.edits(cut=[3])
    assert publish("--short", "1") is None, "no run has made it: they belong to the video that is there"
    project.edits(redact=BLUR)
    assert publish("--short", "1") is None
    project.edits(thumbnail={"text": "New words"}, profile={"package.title": "Another title"})
    assert publish("--short", "1") is None
    project.edits()
    project.make("shorts", force=True, **{"shorts.count": 2})
    refused(publish("--short", "1"), "were made with other settings")
    assert publish("--short", "1", "--set", "shorts.count=2") is None


def test_sound_of_a_later_run_that_ended_before_the_video(publish, project):  # noqa: F811
    project.make("audio", force=True)
    assert publish("--short", "1") is None
    project.edits(profile={"audio.target_lufs": -18.0})
    project.make(to="audio")
    assert publish("--short", "1") is None
    project.make(to="qa")
    refused(publish("--short", "1"))


@pytest.mark.parametrize("status", ["failed", "running", "held"])
def test_a_step_that_did_not_finish(publish, project, status):  # noqa: F811
    project.state(lambda d: d["stages"]["shorts"].update(status=status))
    error = publish("--short", "1")
    assert error["kind"] == "gate_failed" and f"the Shorts were not finished (the step shorts is {status})" in error["message"]
    assert said(project)["why"] == "the Shorts are not finished"


@pytest.mark.parametrize("gone", ["what they were made from", "every step but these", "readable records"])
def test_missing_records_require_a_new_run(publish, project, gone):  # noqa: F811
    """The cut and the words alone cannot confirm the caption settings."""

    def less(doc):
        for name in ("shorts", "render", "qa"):
            for key in ("inputs", "edits", "style"):
                doc["stages"][name].pop(key, None)
        doc["stages"]["shorts"]["at"] = "2020-01-01T00:00:00Z"
        if gone == "every step but these":
            doc["stages"] = {n: doc["stages"][n] for n in ("shorts", "render", "qa")}
        if gone == "readable records":
            doc["files"] = ["damaged"]

    project.state(less)
    assert said(project)
    assert publish("--short", "1")["kind"] == "gate_failed"


def test_two_notes_that_can_mean_the_same_file(publish, project):  # noqa: F811
    """Different fingerprints can mean either a copy or an edit. Require a new run."""
    plan = "work/picture.json"
    content = pipeline.fhash([project.run / plan])
    project.state(lambda d: d["stages"]["shorts"]["inputs"].update({plan: content}))
    assert said(project) and publish("--short", "1")["kind"] == "gate_failed"
    project.edits(redact=BLUR)
    project.make(to="qa")
    refused(publish("--short", "1"))


def test_a_version_that_was_put_back(publish, project, versions):  # noqa: F811
    versions.keep()
    project.edits(cut=[3])
    project.make()
    versions.keep()
    versions.back(1)
    assert publish("--short", "1") is None, "the Shorts came back with their video"


@pytest.mark.parametrize("off", ["shorts.enabled=false", 'stages.skip=["shorts"]'])
def test_shorts_that_are_switched_off_now(publish, project, off):  # noqa: F811
    """The plain command would make none: it has to switch them on."""
    assert publish("--short", "1", "--set", off) is None
    project.edits(cut=[3])
    project.make(to="qa")
    error = refused(
        publish("--short", "1", "--set", off),
        "are from a different edit than the finished video, and Shorts are switched off now",
    )
    assert error["fix"].rstrip("'\"").endswith("stages.skip=[]" if "skip" in off else "shorts.enabled=true")


@pytest.mark.parametrize("number", ["0", "-1", "3"])
def test_a_number_that_is_not_there(publish, project, number):  # noqa: F811
    project.edits(cut=[3])
    project.make(to="qa")  # that the Shorts are outdated is not the question
    error = publish("--short", number)
    assert error["kind"] == "usage" and f"no short {number}" in error["message"] and "1 to 2" in error["fix"]


def test_without_shorts_nothing_is_said(project):  # noqa: F811
    (project.run / "out/shorts.json").write_text(json.dumps({"schema": "rushes.shorts/2", "items": []}))
    project.edits(cut=[3])
    project.make(to="qa")
    assert said(project) is None
    assert pipeline.load_state(project.ctx())["stages"]["shorts"]["status"] == "done"


@pytest.mark.parametrize("profile", [{"captions.subtitles": "off"}, {"captions.bold": False}])
def test_short_caption_settings_with_identical_cues(publish, project, profile):  # noqa: F811
    before = (project.run / "work/captions.json").read_bytes()
    project.edits(profile=profile)
    project.make("render", "qa", force=True)  # the cut and every caption input stay the same
    assert (project.run / "work/captions.json").read_bytes() == before
    error = publish("--short", "1")
    assert error and error["stage"] == "shorts"
    assert "shorts" in command(project, error["fix"])
    assert publish("--short", "1") is None


def test_short_without_caption_settings_needs_remaking(publish, project):  # noqa: F811
    project.state(lambda d: d["stages"]["shorts"].pop("style"))
    error = publish("--short", "1")
    assert error and error["stage"] == "shorts"
    assert "shorts" in command(project, error["fix"])
    assert publish("--short", "1") is None


@pytest.mark.parametrize("stage", ["shorts", "qa"])
def test_missing_caption_input_is_not_a_match(publish, project, stage):  # noqa: F811
    project.state(lambda d: d["stages"][stage]["inputs"].pop("work/captions.json"))
    error = publish("--short", "1")
    assert error and error["stage"] == "shorts"
    command(project, error["fix"])
    assert publish("--short", "1") is None
