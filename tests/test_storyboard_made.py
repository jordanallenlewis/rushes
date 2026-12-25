"""The files of the made pictures, and the work under way (#1099)."""

import json
import os
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")

from rushes import decisions, edit_log, origin
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.serve.storyboard import Boards, edit
from rushes.stages import broll, package
from rushes.storyboard import made

from .test_serve_storyboard import A, take  # noqa: F401 - the fixture

GIVEN = {
    "file": "", "kind": "clip", "part": A, "request": "A pine forest", "look": "Calm.", "prompt": "A pine forest. Calm.", "seed": 7,
    "service": "local:pictures", "model": "small", "version": "1", "doubts": [], "key": "0" * 20 + "-r1",
}  # fmt: skip


@pytest.fixture(autouse=True)
def person():
    with origin.acting(origin.PERSON):
        yield


def one(take, words="Pine forest", suffix=".mp4", **more):  # noqa: F811
    n, path = made.new_place(take, words, suffix)
    path.write_bytes(b"a picture " + str(n).encode())
    return made.keep(take, n, {**GIVEN, "file": path.name, **more})["file"]


def show(take, name):  # noqa: F811
    seen = {"kind": "clip", "file": name, "from": 0.0, "hold": 2.0, "start": {"word": "The", "t": 2.0}, "shows": "Pines"}
    body = {"operations": [{"op": f"show-{name[5:8]}", "say": "x", "set": [{"entry": f"beats/{A}/seen", "to": {"seen": seen}}]}]}
    edit(Boards(), take, take / "_rushes/talking-head", "talking-head", body)


def test_every_version_gets_a_number_of_its_own(take):  # noqa: F811
    a, b = one(take), one(take, "Ünïcode only: ✨")
    assert a == "made-001-pine-forest.mp4" and b.startswith("made-002-") and made.NAME.fullmatch(b)
    assert [r["file"] for r in made.records(take)] == [a, b]
    assert made.record_of(take, "harbour.mov") == {} and made.file_of(take, "../../harbour.mov") is None
    n, _ = made.new_place(take, "never finished", ".mp4")  # its process was killed
    assert n == 3 and len(made.records(take)) == 2


def test_a_picture_in_the_video_is_not_deleted(take):  # noqa: F811
    a = one(take)
    show(take, a)
    with pytest.raises(RushesError, match="in the video"):
        made.delete(take, a)
    assert made.file_of(take, a)


def test_a_deleted_picture_an_undo_needs_is_kept(take):  # noqa: F811
    a, b = one(take), one(take)
    show(take, a)
    edit_log.write(take, [{"schema": edit_log.SCHEMA, "op": "back", "by": "person", "at": "2026-01-01T00:00:00Z", "undo": "show-001"}],
                   lambda state, history: None)  # fmt: skip
    assert made.delete(take, a) == {"file": a, "kept": True}
    assert made.delete(take, b) == {"file": b, "kept": False} and made.file_of(take, b) is None
    assert made.records(take) == [] and made.file_of(take, a) is not None
    names = [p["file"] for p in Boards().pictures(take, take / "_rushes/talking-head", None, {})]
    assert a not in names  # it is not offered any more, and an undo would still find it
    assert a in Boards._there(take, take / "_rushes/talking-head", None)
    with origin.acting(origin.AGENT):
        c = one(take)
        assert made.delete(take, c)["kept"]  # an agent deletes nothing for good


def _undo(take, op):  # noqa: F811
    row = {"schema": edit_log.SCHEMA, "op": f"un-{op}", "by": "person", "at": "2026-01-01T00:00:00Z", "undo": op}
    edit_log.write(take, [row], lambda state, history: None)


def test_an_undo_brings_a_deleted_picture_back_whole(take):  # noqa: F811
    """Taken off, deleted, and back in the video by undo: it is a picture like any other again."""
    from rushes.storyboard import steer

    run = take / "_rushes/talking-head"
    a = one(take)
    show(take, a)
    steer.change(take, run, load("talking-head"), [{"do": "no_picture", "part": 1}])
    off = next(row["op"] for row in reversed(edit_log.load(take)["operations"]) if "set" in row)
    assert made.delete(take, a)["kept"] and made.records(take) == []
    _undo(take, off)
    assert [r["file"] for r in made.records(take)] == [a] and "deleted" not in made.records(take)[0]
    assert Boards._there(take, run, None)[a][1] == "made here"  # so it can be made longer, moved and shown elsewhere
    with pytest.raises(RushesError, match="in the video"):
        made.delete(take, a)
    steer.change(take, run, load("talking-head"), [{"do": "no_picture", "part": 1}])
    assert made.records(take) == [] and made.restore(take, a) == {"file": a, "kept": True}
    assert made.delete(take, a)["kept"]  # and it can be deleted again


def test_a_deleted_picture_can_be_restored(take):  # noqa: F811
    a, b = one(take), one(take)
    with origin.acting(origin.AGENT):
        made.delete(take, a)
    made.delete(take, b)  # a person's, and nothing needs it: its file is gone
    assert made.restore(take, a)["file"] == a and [r["file"] for r in made.records(take)] == [a]
    for gone in (b, "harbour.mov", "../../harbour.mov"):
        with pytest.raises(RushesError, match="cannot be brought back"):
            made.restore(take, gone)


def test_work_that_lost_its_process_is_over(take):  # noqa: F811
    doc = {"id": "0123456789ab", "part": A, "state": "running", "started": 1.0, "made": []}
    made.save_job(take, doc)
    assert made.jobs(take)[0]["state"] == "running"
    assert made.stop(take) == ["0123456789ab"] and made.stopped(take, "0123456789ab")
    old = time.time() - made.LOST_S - 5
    os.utime(made.job_path(take, doc["id"]), (old, old))
    assert made.jobs(take)[0]["state"] == "failed" and "closed" in made.jobs(take)[0]["error"]
    assert made.stop(take) == []


def _video(take, *names):  # noqa: F811
    """A run whose broll step showed these."""
    work = take / "_rushes/talking-head/work"
    spans = [{"insert": n, "out0": 1.5 + k, "generated": made.provenance(r)} if (r := made.record_of(take, n)) else {"insert": n, "out0": 0.0}
             for k, n in enumerate(names)]  # fmt: skip
    (work / "broll.json").write_text(json.dumps({"schema": "rushes.broll/1", "spans": spans}))
    return SimpleNamespace(work=work, take=take, w=lambda n: work / n, outdir=work.parent)


def test_the_decisions_name_what_shows_now(take, monkeypatch):  # noqa: F811
    monkeypatch.setattr(broll, "read_artifact", lambda p, kind: json.loads(p.read_text()))
    a, b = one(take), one(take, suffix=".png", kind="still")
    ctx = _video(take, a, b, "harbour.mov")
    decisions.record(ctx.work, {"id": "generated:other", "generated": True, "capability": "music"})
    broll._say_generated(ctx)
    rows = json.loads((ctx.work / "decisions.json").read_text())["decisions"]
    assert [r.get("asset") for r in rows] == [None, a, b]
    assert (rows[1]["provider"], rows[1]["request"], rows[1]["seed"]) == ("local:pictures", "A pine forest", 7)
    broll._say_generated(_video(take, b))  # the first was taken out: nothing says any more that it is in the video
    rows = json.loads((ctx.work / "decisions.json").read_text())["decisions"]
    assert [r.get("asset") for r in rows] == [None, b]


def test_the_broll_step_says_it_at_the_end(take, monkeypatch):  # noqa: F811
    said = []
    monkeypatch.setattr(broll.pins, "asks", lambda *a: [])
    monkeypatch.setattr(broll.pins, "record", lambda *a: said.append("record"))
    monkeypatch.setattr(broll, "_broll", lambda *a: {})
    monkeypatch.setattr(broll, "_say_generated", lambda ctx: said.append("generated"))
    broll.broll(SimpleNamespace(take=take))
    assert said == ["generated", "record"]


def test_the_package_page_and_the_upload_details_name_them(take, monkeypatch):  # noqa: F811
    monkeypatch.setattr(broll, "read_artifact", lambda p, kind: json.loads(p.read_text()))
    a, b = one(take), one(take, suffix=".png", kind="still")
    ctx = _video(take, a, a, b, "harbour.mov")
    rows = package.shown_generated(ctx)
    assert [(r["file"], r["kind"], r["seed"], len(r["at"])) for r in rows] == [(a, "clip", 7, 2), (b, "still", 7, 1)]
    assert package.generated_note(rows) == "This video shows 1 generated clip and 1 generated picture."
    assert ctx.w("broll.json") in package._inputs(ctx)
    assert ctx.w("broll.json") not in package._inputs(_video(take, "harbour.mov"))  # nothing generated: the text stays as it is


def test_the_broll_step_marks_what_was_made(take, monkeypatch):  # noqa: F811
    """The mark begins where the approved storyboard's files are looked up: without it nothing later can know."""
    a, b = one(take), one(take, suffix=".png", kind="still")
    monkeypatch.setattr(broll.pins, "asks", lambda ctx, stage: [{"shows": [
        {"file": a, "still": False}, {"file": b, "still": True}, {"file": "harbour.mov", "still": False}]}])  # fmt: skip
    monkeypatch.setattr(broll, "probe", lambda p: {"format": {"duration": "2.0"}, "streams": [{"codec_type": "video"}]})
    monkeypatch.setattr(broll.ff, "ffmpeg", lambda cmd, **kw: SimpleNamespace(returncode=0, stderr=""))
    ctx = Ctx(take=take, outdir=take / "_rushes/talking-head", profile=load("talking-head"))
    found = broll._board_found(ctx, 30.0)
    assert {n: f.get("generated", {}).get("file") for n, f in found.items()} == {a: a, b: b, "harbour.mov": None}
    assert found[a]["generated"]["request"] == "A pine forest" and found[a]["generated"]["seed"] == 7
    (take / a).write_bytes(b"a recording of the person with the same name")
    assert "generated" not in broll._board_found(ctx, 30.0)[a]


@pytest.mark.parametrize(
    ("made_here", "by_hand", "says"), [(True, None, True), (False, None, False), (True, False, False), (False, True, True)]
)
def test_the_upload_says_by_itself_that_pictures_are_generated(ctx_factory, monkeypatch, made_here, by_hand, says):
    """The whole package step: the flag the upload sends follows what the video shows, and a person's own setting wins."""
    from rushes.artifacts import write_artifact

    prof = load("talking-head", None, None, [] if by_hand is None else [f"publish.synthetic_media={str(by_hand).lower()}"])
    ctx = ctx_factory()
    ctx.profile = prof
    ctx.work.mkdir(parents=True, exist_ok=True)
    piece = {"rush": "main", "src0": 0.0, "src1": 4.0, "out0": 0.0, "out1": 4.0, "f0": 0, "f1": 120, "sids": []}
    edl = {
        "schema": "rushes.edl/1",
        "engine": "silence",
        "fps": 30.0,
        "out_fps": 30.0,
        "source": "harbour.mov",
        "pieces": [piece],
    }
    lists = dict.fromkeys(("cut_sentences", "kept_sentences", "chapters", "reject", "warnings"), [])
    write_artifact(ctx.w("edl.json"), "edl", {**edl, **lists, "runtime": 4.0, "source_duration": 21.0})
    row = {"file": "made-001-a.mp4", "kind": "clip", "name": "Pictures", "service": "local:pictures", "model": "m", "request": "A forest",
           "seed": None, "at": [1.0]}  # fmt: skip
    monkeypatch.setattr(package, "shown_generated", lambda ctx: [row] if made_here else [])
    package.package(ctx)
    meta = json.loads(ctx.o("meta.json").read_text())
    assert meta["status"]["containsSyntheticMedia"] is says
    assert meta.get("generated") == ([row] if made_here else None)


def test_a_setting_by_hand_comes_first(tmp_path):
    mine = tmp_path / "mine.toml"
    mine.write_text('extends = "talking-head"\n[publish]\nsynthetic_media = false\n')
    assert package._set_by_hand(load("mine", [str(tmp_path)]), "publish.synthetic_media")
    assert not package._set_by_hand(load("talking-head"), "publish.synthetic_media")
