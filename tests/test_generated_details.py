"""One mark for generated media, with what is known of each made picture below it (#1063, #1099): the notes of the finished
files decide whether the upload is marked and what the sentence says; which picture, the request, the service and the seed
come along in the same notes, and never decide anything."""

from __future__ import annotations

import json
import shutil

import pytest

pytest.importorskip("starlette")

from rushes import generate, origin
from rushes import generated_media as M
from rushes import made_facts as F
from rushes.artifacts import read_artifact, write_artifact
from rushes.stages import broll, ingest
from rushes.storyboard import made

from .test_generated_media import NO, NOT_KNOWN, YES, Run, _the_talk_has_a_length, sent  # noqa: F401 - fixtures

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
GIVEN = {"kind": "clip", "part": "a", "request": "A pine forest", "prompt": "A pine forest. Calm.", "seed": 7, "service": "local:pictures",
         "name": "Pictures", "model": "small", "version": "1", "doubts": [], "key": ""}  # fmt: skip


def _picture(run, words="Pine forest", suffix=".mp4", **more) -> str:
    n, path = made.new_place(run.take, words, suffix)
    path.write_bytes(f"a picture {n}".encode())
    return made.keep(run.take, n, {**GIVEN, "file": path.name, **more})["file"]


def _shows(run, name, **span):
    run.broll(insert=name, file=f"/work/{name}", generated=made.provenance(made.record_of(run.take, name)), **span)


def test_what_is_known_of_a_made_picture_stands_with_the_mark(tmp_path, sent):  # noqa: F811
    run = Run(tmp_path)
    a, b = _picture(run), _picture(run, "Harbour", ".png", kind="drawing", request="A harbour", seed=None)
    _shows(run, a, out0=1.5)
    _shows(run, b, out0=2.0)
    _shows(run, a, out0=3.25)
    said = run.make().meta()["generated"]
    assert said["text"] == "Marked as containing generated media: it has a generated picture and a generated clip."
    base = {"service": "local:pictures", "name": "Pictures", "model": "small"}
    assert said["details"] == [
        {"file": a, "kind": "clip", "request": "A pine forest", "seed": 7, "at": [1.5, 3.25], **base},
        {"file": b, "kind": "drawing", "request": "A harbour", "seed": None, "at": [2.0], **base},
    ]
    assert set(sent(run).values()) == {YES}


def test_a_short_names_only_the_pictures_it_shows(tmp_path):
    run = Run(tmp_path)
    a, b = _picture(run), _picture(run, "Harbour")
    _shows(run, a), _shows(run, b)
    run.short_shows = {"broll-0001"}
    meta = run.make().meta()
    short = read_artifact(run.ctx.o("shorts.json"), "shorts")[0]
    assert [r["file"] for r in M.answer(meta, run.ctx.outdir, M.Choice(), short=short)["generated"]["details"]] == [b]
    run.short_shows = set()
    short = read_artifact(run.make().ctx.o("shorts.json"), "shorts")[0]
    assert "details" not in M.answer(meta, run.ctx.outdir, M.Choice(), short=short)["generated"]


@pytest.mark.parametrize("told", [True, False])
def test_a_choice_by_hand_keeps_the_list_and_the_one_sentence(tmp_path, sent, told):  # noqa: F811
    run = Run(tmp_path, asked=told)
    a = _picture(run)
    _shows(run, a)
    said = run.make().meta()["generated"]
    assert "because you set it so" in said["text"] and [r["file"] for r in said["details"]] == [a]
    assert set(sent(run).values()) == {YES if told else NO}


def test_details_never_decide(tmp_path, sent):  # noqa: F811
    """Rows without a find, damaged rows and rows that somebody wrote in change neither the answer nor the sentence."""
    run = Run(tmp_path)
    run.make()
    path = run.ctx.o("master.json")
    doc = read_artifact(path, "master")
    row = {"file": "made-001-x.mp4", "kind": "clip"}
    path.write_text(json.dumps({**doc, "generated": {**doc["generated"], "details": [row]}}))
    M.finish(run.ctx)
    assert run.meta()["generated"]["answer"] == NO and "details" not in run.meta()["generated"]
    assert set(sent(run).values()) == {NO}
    for odd in ("x", 3, {"a": 1}, [None, 3, "x"], [{"file": 5, "seed": "7", "request": ["x"], "at": "now", "kind": "film"}]):
        path.write_text(json.dumps({**doc, "generated": {**doc["generated"], "found": ["clip"], "details": odd}}))
        M.finish(run.ctx)
        said = run.meta()["generated"]
        assert (said["answer"], said["text"]) == (YES, "Marked as containing generated media: it has a generated clip."), odd
    assert said["details"] == [
        {"file": "master.mp4", "kind": "clip", "request": None, "service": None, "name": None, "model": None, "seed": None}
    ]


def test_details_go_with_the_video_they_were_noted_for(tmp_path):
    """While the run goes on, and when somebody puts another video there, nothing is said of a picture."""
    run = Run(tmp_path)
    _shows(run, _picture(run))
    assert "details" in run.make().meta()["generated"]
    M.reopen(run.ctx)
    assert run.meta()["generated"]["answer"] == NOT_KNOWN and "details" not in run.meta()["generated"]
    run.ctx.o("master.mp4").write_bytes(b"another video, put there by hand")
    M.finish(run.ctx)
    assert run.meta()["generated"]["answer"] == NOT_KNOWN and "details" not in run.meta()["generated"]


def test_a_clip_made_from_a_prompt_in_the_style_is_listed_too(tmp_path):
    run = Run(tmp_path)
    g = {"provider": "local:wangp", "model": "m", "prompt": "Clouds", "asset": "generated/ab.mp4", "capability": "video-clip"}
    run.broll(insert="sky", file="/work/generated/ab.mp4", generated=g)
    rows = run.make().meta()["generated"]["details"]
    assert [(r["file"], r["request"], r["service"], r["seed"]) for r in rows] == [("sky", "Clouds", "local:wangp", None)]


def test_what_rushes_drew_itself_is_no_generated_picture_and_no_detail(tmp_path):
    run = Run(tmp_path)
    run.broll(insert="sky", file="x.mkv", generated={"provider": "none", "capability": "image", "prompt": "Clouds"})
    said = run.make().meta()["generated"]
    assert said["answer"] == NO and "details" not in said


@pytest.mark.parametrize("deleted", [False, True])
def test_an_exact_copy_is_known_wherever_it_is_used(tmp_path, deleted):
    """As a recording of its own, as the camera and as the outro: also without a mark inside (a signed clip has none), and after
    the version was deleted. The same picture twice is one picture."""
    run = Run(tmp_path)
    a = _picture(run)
    copy = run.take / "my forest.mp4"
    copy.write_bytes(made.file_of(run.take, a).read_bytes())
    if deleted:
        with origin.acting(origin.PERSON):
            assert not made.delete(run.take, a)["kept"]
    _shows(run, a, out0=1.0)
    run.ing["cam"] = str(copy)
    run.files.append(copy)
    said = run.make().meta()["generated"]
    assert said["video"] == ["clip"] and "it has a generated clip and a generated picture in the thumbnail." in said["text"]
    assert [(r["file"], r["seed"], r["at"]) for r in said["details"]] == [(a, 7, [1.0])]
    other = run.take / "real.mp4"
    other.write_bytes(b"x" * copy.stat().st_size)
    assert F.look(other, run.take).generated is False
    assert F.look(copy, run.take, shown=False, heard=True).generated is None  # its sound alone: only the person can say


def test_a_made_picture_with_a_damaged_record_is_marked_and_named(tmp_path):
    run = Run(tmp_path)
    a = _picture(run)
    (made.folder(run.take) / "made-001.json").write_text("{")
    said = F.look(made.file_of(run.take, a))
    (row,) = said.details.values()
    assert list(said.found.values()) == ["clip"] and (row["file"], row["service"], row["request"]) == (a, "unknown", None)
    copy = run.take / "my forest.mp4"  # a copy without a note inside is still known by the file itself
    copy.write_bytes(made.file_of(run.take, a).read_bytes())
    assert F.look(copy, run.take).found == said.found


def test_a_copy_is_known_where_nobody_says_which_take_it_is_from(tmp_path):
    """A montage, a source card, a narrated recording: the take is found from where the file lies."""
    run = Run(tmp_path)
    a = _picture(run)
    shots = run.take / "shots"
    shots.mkdir()
    (shots / "x.mp4").write_bytes(made.file_of(run.take, a).read_bytes())
    facts = F.of_files([shots / "x.mp4", made.file_of(run.take, a)])
    assert list(facts.found.values()) == ["clip"] and [r["seed"] for r in facts.details.values()] == [7]
    assert F.page([shots / "x.mp4"]) == "clip"


def test_two_projects_with_the_same_names_are_not_mixed_up(tmp_path):
    first, second = Run(tmp_path / "1"), Run(tmp_path / "2")
    for run, said, seed in ((first, "Storm clouds", 11), (second, "Blue sky", 22)):
        _shows(run, _picture(run, request=said, seed=seed), out0=2.0)
        style = {"provider": "x", "prompt": f"{said} again", "asset": "a.mp4", "capability": "video-clip"}
        run.broll(insert="sky", file=f"/{seed}/a.mp4", generated=style)
    first.make()
    second.files.append(first.out / "master.mp4")
    rows = [(r["request"], r["seed"], r.get("at")) for r in second.make().meta()["generated"]["details"]]
    assert rows == [
        ("Blue sky", 22, [2.0]),
        ("Blue sky again", None, None),
        ("Storm clouds", 11, None),
        ("Storm clouds again", None, None),
    ]


def test_the_broll_step_and_the_marking_say_the_same(tmp_path, monkeypatch):
    """The two ways to know a picture, side by side, for a version, a copy under another name and a recording."""
    run = Run(tmp_path)
    a, still = _picture(run), _picture(run, suffix=".png", kind="still")
    (run.take / "copy.mp4").write_bytes(made.file_of(run.take, a).read_bytes())
    names = {a: "clip", still: "picture", "copy.mp4": "clip", "talk.mp4": "none"}
    shows = [{"file": n, "still": False} for n in names]
    monkeypatch.setattr(broll.pins, "asks", lambda ctx, stage: [{"key": "x", "shows": shows}])
    monkeypatch.setattr(broll, "probe", lambda p: {"format": {"duration": "2.0"}, "streams": [{"codec_type": "video"}]})
    monkeypatch.setattr(ingest, "library_videos", lambda ctx: [])
    found = broll._board_found(run.ctx, 30.0)
    assert {n: f["made"] for n, f in found.items()} == names
    assert {n for n, f in found.items() if "generated" in f} == {n for n, kind in names.items() if kind != "none"}


def test_a_finished_video_in_another_one_brings_what_is_known_along(tmp_path):
    first = Run(tmp_path / "1")
    a = _picture(first)
    _shows(first, a, out0=1.0)
    first.make()
    assert F.look(first.out / "master.mp4", shown=False, heard=True).details == {}  # only its sound is used
    second = Run(tmp_path / "2")
    second.files.append(first.out / "master.mp4")
    rows = second.make().meta()["generated"]["details"]
    assert [(r["file"], r["request"]) for r in rows] == [(a, "A pine forest")] and "at" not in rows[0]  # its times were others


@ffmpeg_only
def test_a_clip_whose_rate_was_fitted_keeps_a_mark(tmp_path, monkeypatch):
    """A signed clip has no mark of ours; written at another rate it is not signed any more, so it gets one."""
    from .test_generate_wangp import _ff

    said: list[str] = []
    monkeypatch.setattr(ingest, "log", said.append)
    clip = tmp_path / "in.mp4"
    _ff("-f", "lavfi", "-i", "testsrc=s=64x64:r=16:d=1", clip)
    out, rate = ingest.fit_rate(clip, 30.0)
    assert rate and F._marked(out) == "clip" and F._marked(clip) is None
    assert not said
    out.unlink()
    with clip.open("ab") as f:
        f.write((24).to_bytes(4, "big") + b"uuid" + generate.C2PA)
    ingest.fit_rate(clip, 30.0)
    assert len(said) == 1 and "lost its signed content credentials" in said[0]


def test_the_schemas_take_what_the_notes_hold(tmp_path):
    run = Run(tmp_path)
    _shows(run, _picture(run), out0=1)
    run.make()
    for name in ("master", "shorts", "meta"):  # written and read through their schemas
        doc = read_artifact(run.ctx.o(f"{name}.json"), name)
        rows = (doc[0] if name == "shorts" else doc)["generated"]["details"]
        assert rows[0]["seed"] == 7
        write_artifact(run.ctx.o(f"{name}.json"), name, doc)
