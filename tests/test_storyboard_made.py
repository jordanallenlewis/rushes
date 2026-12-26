"""The files of the made pictures, and the work under way (#1099)."""

import json
import os
import shutil
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette")

from rushes import decisions, edit_log, generated_media, made_facts, origin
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
    assert [r["file"] for r in made.records(take)] == [a]  # it came back, so it stays until somebody deletes it again
    assert made.restore(take, a) == {"file": a, "kept": True}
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
    """What the notes on the finished video keep of each, from the b-roll step's spans: each once, with every time it shows."""
    a, b = one(take), one(take, suffix=".png", kind="still")
    ctx, facts = _video(take, a, a, b), made_facts.of_span({"insert": "harbour.mov", "out0": 0.0, "made": "none"}, take)
    for span in json.loads(ctx.w("broll.json").read_text())["spans"]:
        facts += made_facts.of_span(span, take)
    rows = facts.record(made.file_of(take, a))["details"]
    assert [(r["file"], r["kind"], r["seed"], len(r["at"])) for r in rows] == [(a, "clip", 7, 2), (b, "still", 7, 1)]
    assert [(r["request"], r["service"], r["model"]) for r in rows] == [("A pine forest", "local:pictures", "small")] * 2
    assert generated_media._named(list(facts.found.values()), False) == "a generated picture and a generated clip"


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
    package.package(ctx)
    meta = json.loads(ctx.o("meta.json").read_text())
    if by_hand is None:  # what it shows is known when it is finished, and until then nothing is said
        assert "containsSyntheticMedia" not in meta["status"] and meta["generated"]["answer"] == generated_media.NOT_KNOWN
    provenance = {"provider": "local:pictures", "name": "Pictures", "model": "m", "prompt": "A forest.", "request": "A forest", "seed": None,
                  "capability": "video-clip", "kind": "clip", "file": "made-001-a.mp4"}  # fmt: skip
    ctx.o("master.mp4").write_bytes(b"the finished video")
    facts = made_facts.of_span({"insert": "x", "out0": 1.0, "generated": provenance} if made_here else {"made": "none"}, ctx.take)
    note = {"file": "master.mp4", "runtime": 4.0, "generated": facts.record(ctx.o("master.mp4"))}
    write_artifact(ctx.o("master.json"), "master", note)
    (ctx.outdir / "state.json").write_text('{"stages": {"thumbnails": {"status": "skipped"}}}')
    generated_media.finish(ctx)
    meta = json.loads(ctx.o("meta.json").read_text())
    assert meta["status"]["containsSyntheticMedia"] is says
    row = {"file": "made-001-a.mp4", "kind": "clip", "name": "Pictures", "service": "local:pictures", "model": "m", "request": "A forest",
           "seed": None, "at": [1.0]}  # fmt: skip
    assert meta["generated"].get("details") == ([row] if made_here else None)


def test_a_setting_by_hand_comes_first(tmp_path):
    mine = tmp_path / "mine.toml"
    mine.write_text('extends = "talking-head"\n[publish]\nsynthetic_media = false\n')
    assert generated_media.told(load("mine", [str(tmp_path)])).value is False
    assert generated_media.told(load("talking-head")).value == generated_media.AUTO


def _made_by(ctx, st, key):
    """The files of ``st`` as they stand are its finished result under ``key``."""
    from rushes import pipeline

    with pipeline.as_runner():
        pipeline.mark(ctx, st.name, "done", key=key, secs=1.0, inputs={})
        pipeline._record_produced(ctx, st.name, key, {}, st)


def test_the_decisions_follow_a_result_that_undo_brings_back(take, monkeypatch):  # noqa: F811
    """An undone edit brings the b-roll step's files back without running it: the record names that picture again."""
    from rushes import kept
    from rushes.artifacts import write_artifact
    from rushes.pipeline import load_stages

    monkeypatch.setattr(kept, "FREE_GB", 0)
    a, b = one(take), one(take, seed=8)
    ctx, st = Ctx(take=take, outdir=take / "_rushes/talking-head", profile=load("talking-head")), load_stages()["broll"]

    def shows(name):
        span = {"id": "broll:0123456789", "key": ["x"], "insert": name, "phrase": "", "src": 0.0, "f0": 0, "f1": 30, "out0": 0.0,
                "out1": 1.0, "layout": "screen", "playback": "restart", "overrun": "hold", "reason": "x"}  # fmt: skip
        span["generated"] = made.provenance(made.record_of(take, name))
        write_artifact(ctx.w("broll.json"), "broll", {"spans": [span]})

    def named():
        rows = json.loads((ctx.work / "decisions.json").read_text())["decisions"]
        return [(r["asset"], r["seed"]) for r in rows if r.get("of") == "storyboard"]

    shows(a)
    broll._say_generated(ctx)
    _made_by(ctx, st, "a" * 16)
    kept.before_writing(ctx, st)
    shows(b)
    broll._say_generated(ctx)
    _made_by(ctx, st, "b" * 16)
    assert named() == [(b, 8)]
    assert kept.bring_one(ctx, st, "a" * 16) and named() == [(a, 7)]
    assert kept.bring_one(ctx, st, "b" * 16) and named() == [(b, 8)]  # and a redo


@pytest.mark.parametrize("folder", ["own", "shared"])
def test_a_made_picture_copied_among_the_recordings_keeps_its_mark(take, tmp_path, monkeypatch, folder):  # noqa: F811
    """Under any name: what counts is what is in the file. A recording of the same length is none."""
    from rushes.stages import ingest

    a = one(take)
    where = take if folder == "own" else tmp_path / "shared"
    where.mkdir(exist_ok=True)
    copy, other = where / "my forest.mp4", where / "real.mp4"
    copy.write_bytes(made.file_of(take, a).read_bytes())
    other.write_bytes(b"x" * copy.stat().st_size)
    monkeypatch.setattr(ingest, "library_videos", lambda ctx: [copy, other] if folder == "shared" else [])
    monkeypatch.setattr(
        broll.pins, "asks", lambda ctx, stage: [{"shows": [{"file": p.name, "still": False} for p in (copy, other)]}]
    )
    monkeypatch.setattr(broll, "probe", lambda p: {"format": {"duration": "2.0"}, "streams": [{"codec_type": "video"}]})
    ctx = Ctx(take=take, outdir=take / "_rushes/talking-head", profile=load("talking-head"))
    found = broll._board_found(ctx, 30.0)
    assert found[copy.name]["generated"]["seed"] == 7 and "generated" not in found[other.name]


def test_a_copy_the_style_shows_by_its_words_keeps_its_mark_too(take):  # noqa: F811
    a = one(take)
    copy = take / "my forest.mp4"
    copy.write_bytes(made.file_of(take, a).read_bytes())
    ctx = Ctx(take=take, outdir=take / "_rushes/talking-head", profile=load("talking-head"))
    found = broll.insert_files(ctx, {"broll": {"forest": {"file": str(copy), "duration": 2.0}}})
    assert found["forest"]["generated"]["file"] == a
    assert not made.delete(take, a)["kept"] and made.records(take) == []  # its own file is gone, and what it was is still known
    found = broll.insert_files(ctx, {"broll": {"forest": {"file": str(copy), "duration": 2.0}}})
    assert found["forest"]["generated"]["seed"] == 7
    assert "generated" not in broll.insert_files(ctx, {"broll": {"x": {"file": str(take / "harbour.mov")}}})["x"]


def test_a_made_picture_whose_record_is_damaged_is_still_marked(take, monkeypatch):  # noqa: F811
    a = one(take)
    (made.folder(take) / "made-001.json").write_text('{"file": "' + a + '"}')
    monkeypatch.setattr(broll.pins, "asks", lambda ctx, stage: [{"shows": [{"file": a, "still": False}]}])
    monkeypatch.setattr(broll, "probe", lambda p: {"format": {"duration": "2.0"}, "streams": [{"codec_type": "video"}]})
    ctx = Ctx(take=take, outdir=take / "_rushes/talking-head", profile=load("talking-head"))
    assert broll._board_found(ctx, 30.0)[a]["generated"]["file"] == a
    assert made.records(take) == []  # and it breaks no list


def test_one_brought_back_by_undo_stays_after_it_is_taken_off(take):  # noqa: F811
    """Also when nobody looked at the list while it was in the video."""
    from rushes.storyboard import steer

    run, prof = take / "_rushes/talking-head", load("talking-head")
    a, never = one(take), one(take)
    show(take, a)
    steer.change(take, run, prof, [{"do": "no_picture", "part": 1}])
    off = next(row["op"] for row in reversed(edit_log.load(take)["operations"]) if "set" in row)
    made.delete(take, a)
    with origin.acting(origin.AGENT):
        made.delete(take, never)
    _undo(take, off)
    steer.change(take, run, prof, [{"do": "no_picture", "part": 1}])
    assert [r["file"] for r in made.records(take)] == [a]
    assert made.delete(take, a)["kept"] and made.records(take) == []  # and it can be deleted again


DAMAGED = [
    '{"id": "0123456789ab"}',
    '{"id": "0123456789ab", "started": 1.0}',
    '{"id": "0123456789ab", "state": "running"}',
    '{"id": "0123456789ab", "state": 7, "started": "x"}',
    '{"id": 7, "state": "running"}',
    "[]",
    "{",
    "",
]


@pytest.mark.parametrize("text", [*DAMAGED, "[" * 200_000])
def test_a_damaged_file_breaks_no_list(take, capsys, text):  # noqa: F811
    from rushes.cli import main

    a = one(take)
    path = made.job_path(take, "0123456789ab")
    path.parent.mkdir(parents=True)
    path.write_text(text)
    (made.folder(take) / "made-002.json").write_text(text)
    assert main(["storyboard", "pictures", str(take)]) == 0 and a in capsys.readouterr().out
    assert made.stop(take) == [] and made.jobs(take) == []
    made.tidy(take)


@pytest.mark.parametrize("looked", [None, "x", 7, []])
def test_a_record_that_does_not_say_who_looked_is_not_checked(take, looked):  # noqa: F811
    from rushes.storyboard.make_picture import looked_text

    one(take, looked=looked)
    (row,) = made.records(take)
    assert row["looked"]["model"] == "" and looked_text(row).startswith("Not checked.")


def test_the_name_of_a_file_is_no_phone_number_by_chance(take):  # noqa: F811
    """Its number and the numbers of a request side by side read like one, and then an agent's answer is held back."""
    from rushes.detect import scan_text

    for words in ("300 ships", "300, 1945: ships", "747 (1969) in the rain", "2024, 2025, 2026"):
        _, path = made.new_place(take, words, ".mp4")
        assert not scan_text(path.name) and made.NAME.fullmatch(path.name), path.name
    assert made.new_place(take, "Ships in 1945", ".mp4")[1].name.endswith("-ships-in-1945.mp4")
    assert scan_text(made.new_place(take, "call 415 555 0133", ".mp4")[1].name)  # what a person wrote stays what it is


def test_the_name_of_a_job_never_reads_as_a_number_of_somebody():
    """It stands in the folder a signed-in program is told to write to, and in every answer to an agent."""
    from rushes.detect import scan_text

    ids = [made.new_job() for _ in range(3000)]
    assert len(set(ids)) == 3000 and all(made.JOB.fullmatch(i) for i in ids)
    assert not [i for i in ids if scan_text(f"/tmp/{made.NEW}{i}-12345678/{i}")]


def _off(take):  # noqa: F811
    from rushes.storyboard import steer

    steer.change(take, take / "_rushes/talking-head", load("talking-head"), [{"do": "no_picture", "part": 1}])
    return next(row["op"] for row in reversed(edit_log.load(take)["operations"]) if "set" in row)


def test_an_edit_at_the_moment_of_a_deletion_keeps_its_picture(take, monkeypatch):  # noqa: F811
    """Another tab puts it into the video while it is deleted: one of the two waits, and neither loses the file."""
    import threading

    a = one(take)
    real, others, failed = made._files_of, [], []

    def put():
        try:
            show(take, a)
        except RushesError as e:
            failed.append(e)

    def slow(entries):
        got = real(entries)
        if not others and threading.current_thread() is threading.main_thread():
            others.append(threading.Thread(target=put))
            others[0].start()
            time.sleep(0.5)
        return got

    monkeypatch.setattr(made, "_files_of", slow)
    monkeypatch.setattr(made, "in_use", lambda take, real=made.in_use: real(take))
    made.delete(take, a)
    others[0].join()
    shown = made.in_use(take)[0]
    assert (made.file_of(take, a) is None and failed and a not in shown) or (made.file_of(take, a) and a in shown)


def test_a_deleted_number_is_never_free_for_a_moment(take, monkeypatch):  # noqa: F811
    a, free = one(take), []
    real = made.Path.unlink
    monkeypatch.setattr(
        made.Path, "unlink", lambda self, **k: (real(self, **k), free.append((made.folder(take) / "made-001.json").exists()))[0]
    )
    made.delete(take, a)
    assert free and all(free)


def test_a_deleted_version_takes_nothing_from_a_recording(take):  # noqa: F811
    """A copy among the recordings has the same bytes, so the same light copy; and what was heard in it is not made again."""
    look = take / "_rushes/.look"
    keys = [f"{c * 20}-r1" for c in "123"]
    rows = [one(take, key=k) for k in keys]
    for k in keys:
        (look / k).mkdir(parents=True)
    (take / "copy.mp4").write_bytes(made.file_of(take, rows[0]).read_bytes())
    (look / keys[1] / "words-base.json").write_text("[]")
    for name in rows:
        made.delete(take, name)
    assert [(look / k).is_dir() for k in keys] == [True, True, False]


@pytest.mark.parametrize("at", [None, "x", -3, True, 10**9])
def test_a_damaged_mark_of_a_deletion_breaks_no_list(take, at):  # noqa: F811
    a = one(take)
    made.keep(take, 1, {**made.record_of(take, a), "deleted": True, "deleted_at": at})
    assert made.records(take) == []
    show_it = {"kind": "clip", "file": a, "from": 0.0, "hold": 2.0}
    row = {
        "schema": edit_log.SCHEMA,
        "op": "x",
        "by": "person",
        "at": "2026-01-01T00:00:00Z",
        "set": [{"entry": f"beats/{A}/seen", "to": {"seen": show_it}}],
    }
    edit_log.write(take, [row], lambda state, history: None)
    assert [r["file"] for r in made.records(take)] == [a]  # it is in the video, whatever the mark says


def test_a_history_that_was_begun_again_hides_nothing(take):  # noqa: F811
    a = one(take)
    show(take, a)
    _off(take)
    made.delete(take, a)
    assert made.records(take) == []
    (take / edit_log.LOG).unlink()
    show(take, one(take))
    assert a not in [r["file"] for r in made.records(take)]
    row = {"schema": edit_log.SCHEMA, "op": "y", "by": "person", "at": "2026-01-01T00:00:00Z",
           "set": [{"entry": f"beats/{A}/seen", "to": {"seen": {"kind": "clip", "file": a, "from": 0.0, "hold": 2.0}}}]}  # fmt: skip
    edit_log.write(take, [row], lambda state, history: None)
    assert a in [r["file"] for r in made.records(take)]


def test_a_long_history_is_read_quickly(take, monkeypatch):  # noqa: F811
    """Only the edits of the part that showed it can bring it back; the others are not replayed for it."""
    a = one(take)
    show(take, a)
    off = _off(take)
    made.delete(take, a)
    rows = []
    for n in range(400):
        rows.append(
            {
                "schema": edit_log.SCHEMA,
                "op": f"t{n}",
                "by": "person",
                "at": "2026-01-01T00:00:00Z",
                "set": [{"entry": "title", "to": f"T {n}"}],
            }
        )
        rows.append({"schema": edit_log.SCHEMA, "op": f"u{n}", "by": "person", "at": "2026-01-01T00:00:00Z", "undo": f"t{n}"})
    edit_log.write(take, rows, lambda state, history: None)
    real, asked = edit_log.add_up, []
    monkeypatch.setattr(edit_log, "add_up", lambda *a, **k: asked.append(1) or real(*a, **k))
    assert made.records(take) == [] and len(asked) <= 2
    _undo(take, off)
    assert [r["file"] for r in made.records(take)] == [a]


def test_a_light_copy_that_is_missing_is_made_again(take, monkeypatch):  # noqa: F811
    """One that failed once, and the one of a style's clip that went with an identical version."""
    from rushes.stages import ingest
    from rushes.storyboard import read

    from .conftest import has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    a, style = one(take), take.parent / "styles-own.mp4"
    clip = make_clip(style)
    made.file_of(take, a).write_bytes(clip)
    look, prof, run = take / "_rushes/.look", load("talking-head"), take / "_rushes/talking-head"
    monkeypatch.setattr(ingest, "library_videos", lambda ctx: [style])
    row = read.look_at_file(made.folder(take) / a, take, take / "_rushes/hashes.json", look)
    boards = Boards()

    def until_light(name, wanted=()):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            files = boards.files(take, prof.name)
            if files.get(name, {}).get("light") == [True]:
                return True
            boards.prepare(take, run, prof, set(wanted), files)
            time.sleep(0.05)
        return False

    assert boards.files(take, prof.name)[a]["light"] == [False]
    assert until_light(a) and until_light(style.name, [style.name])
    shutil.rmtree(row["dir"])
    made.delete(take, a)
    assert until_light(style.name, [style.name])


def make_clip(path):
    import subprocess

    src = ["-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=1"]
    subprocess.run(["ffmpeg", "-v", "error", *src, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path.read_bytes()
