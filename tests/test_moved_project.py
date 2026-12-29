"""An edit moves with its recordings."""

import shutil

import pytest

from rushes import draft, stage_store
from rushes.pipeline import Ctx, _record_produced, _snapshot, load_state, run, run_file_fp
from rushes.profiles import load
from rushes.util import jload, jsave


def project(take, folder="first"):
    return Ctx(take=take, outdir=take / "_rushes" / folder, profile=load("talking-head", hardware="cpu"))


def test_finished_steps_follow_the_project(sample_take, tmp_path):
    ctx = project(sample_take)
    assert run(ctx, stop="analyze")
    snapshot = _snapshot(ctx)
    external = str(sample_take.with_name("take library") / "extra.mp4")
    source = str(sample_take / "take.mp4")
    jsave(ctx.w("edl.json"), {"source": source, "title": source})
    jsave(ctx.w("broll.json"), {"spans": [{"file": external, "clip": str(ctx.w("clip.mp4"))}]})
    jsave(ctx.w("overlays/cards.json"), {"overlays": [{"clip": str(ctx.w("cards/a.mov"))}]})
    jsave(ctx.o("meta.json"), {"video": str(ctx.o("master.mp4"))})
    jsave(ctx.o("timeline.otio"), {"media_reference": {"target_url": source}})
    _record_produced(ctx, "cut", "cut-key", snapshot)
    draft.seed(ctx, draft.DraftCtx(ctx.take, ctx.w("draft"), draft.draft_profile(ctx.profile)))
    # The draft record is written after the stages finish. Review compares its date with the edit's.
    jsave(ctx.w("draft/draft.json"), {"video": {"file": str(ctx.w("draft/draft.mp4"))}})
    jsave(ctx.w("draft/work/overlays/graphics.json"), {"overlays": [{"clip": str(ctx.w("draft/work/card.png"))}]})
    jsave(ctx.w("draft/review.json"), {"graphics": [{"clip": str(ctx.w("graphic.mov"))}]})
    dates = [ctx.w(name).stat().st_mtime_ns for name in ("edl.json", "draft/draft.json")]
    before = load_state(ctx)["stages"]
    edl_key = run_file_fp(ctx.outdir, {}, ctx.w("edl.json"))
    for dest in (tmp_path / "早い edit", tmp_path / "folder" / "早い edit", tmp_path / "copy"):
        dest.parent.mkdir(exist_ok=True)
        if dest.name == "copy":
            shutil.copytree(ctx.take, dest)
        else:
            ctx.take.rename(dest)
        ctx = project(dest)
        assert run(ctx, stop="analyze")
        assert not ctx._shared["ran"]
        state = load_state(ctx)
        assert state["stages"] == before
        assert state["take"] == str(dest)
        assert jload(ctx.w("edl.json")) == {"source": str(dest / "take.mp4"), "title": source}
        assert run_file_fp(ctx.outdir, {}, ctx.w("edl.json")) == edl_key
        assert jload(ctx.o("timeline.otio"))["media_reference"]["target_url"] == str(dest / "take.mp4")
        assert jload(ctx.w("broll.json"))["spans"] == [{"file": external, "clip": str(ctx.w("clip.mp4"))}]
        assert jload(ctx.w("overlays/cards.json"))["overlays"][0]["clip"] == str(ctx.w("cards/a.mov"))
        assert jload(ctx.o("meta.json"))["video"] == str(ctx.o("master.mp4"))
        assert run_file_fp(ctx.outdir, state["files"], ctx.w("broll.json")) == "broll.json:cut:cut-key"
        assert jload(ctx.w("ingest.json"))["main"] == str(dest / "take.mp4")
        assert jload(ctx.w("draft/draft.json"))["video"]["file"] == str(ctx.w("draft/draft.mp4"))
        assert jload(ctx.w("draft/work/ingest.json"))["main"] == str(dest / "take.mp4")
        child = jload(ctx.w("draft/state.json"))
        assert child["take"] == str(dest)
        assert run_file_fp(ctx.w("draft"), child["files"], ctx.w("draft/work/broll.json")) == "broll.json:cut:cut-key"
        assert jload(ctx.w("draft/work/overlays/graphics.json"))["overlays"][0]["clip"] == str(ctx.w("draft/work/card.png"))
        assert jload(ctx.w("draft/review.json"))["graphics"][0]["clip"] == str(ctx.w("graphic.mov"))
        assert [ctx.w(name).stat().st_mtime_ns for name in ("edl.json", "draft/draft.json")] == dates


def test_another_profile_reuses_moved_ingest(sample_take, tmp_path):
    assert run(project(sample_take), stop="ingest")
    ctx = project(sample_take.rename(tmp_path / "new"), "second")
    assert run(ctx, stop="ingest")
    assert not ctx._shared["ran"]
    assert jload(ctx.w("ingest.json"))["main"] == str(ctx.take / "take.mp4")


@pytest.mark.parametrize("changed", [False, True], ids=["missing", "replaced"])
def test_moved_recording_must_match(sample_take, tmp_path, changed):
    assert run(project(sample_take), stop="ingest")
    ctx = project(sample_take.rename(tmp_path / "new"))
    recording = ctx.take / "take.mp4"
    if changed:
        with recording.open("r+b") as f:
            f.seek(recording.stat().st_size // 2)
            f.write(b"different")
    else:
        recording.unlink()
    assert not run(ctx, stop="ingest")
    failed = load_state(ctx)["stages"]["ingest"]
    assert "take.mp4" in failed["error"] and failed["fix"]


def test_old_store_with_drive_letters_and_joined_clips(ctx_factory):
    ctx = ctx_factory()
    old = r"D:\séance 1"
    work = old + r"\_rushes\other\work"
    for name in ("uno.mp4", "dos.mp4", "son.wav", "顔.mp4"):
        (ctx.take / name).touch()
    joined = ctx.w("clips/joined.mkv")
    joined.parent.mkdir()
    joined.touch()
    listing = joined.with_name("clips.txt")
    listing.write_text(f"file '{old}\\uno.mp4'\nduration 1.500000\n", encoding="utf-8")
    doc = {
        "main": work + r"\clips\joined.mkv",
        "clip_files": [old + r"\uno.mp4", old + r"\dos.mp4"],
        "cam": old + r"\顔.mp4",
        "audio_file": old + r"\son.wav",
        "broll": {"one": {"file": old + r"\extra\uno.mp4"}, "two": {"file": r"E:\library\b.mp4"}},
    }
    jsave(ctx.w("ingest.json"), doc)
    assert stage_store.save(ctx, "ingest", "key", ["work/ingest.json", "work/clips/joined.mkv", "work/clips/clips.txt"], {})
    manifest = stage_store.entry(ctx, "ingest", "key") / "manifest.json"
    jsave(manifest, {k: v for k, v in jload(manifest).items() if k not in ("take", "outdir")})
    joined.unlink()
    assert stage_store.restore(ctx, "ingest", "key") == {}
    got = jload(ctx.w("ingest.json"))
    assert got["main"] == str(joined) and joined.exists()
    assert listing.read_text(encoding="utf-8") == f"file '{ctx.take / 'uno.mp4'}'\nduration 1.500000\n"
    assert got["clip_files"] == [str(ctx.take / f) for f in ("uno.mp4", "dos.mp4")]
    assert got["cam"] == str(ctx.take / "顔.mp4") and got["audio_file"] == str(ctx.take / "son.wav")
    assert got["broll"]["one"]["file"] == str(ctx.take / "extra" / "uno.mp4")
    assert got["broll"]["two"] == doc["broll"]["two"]


def test_joined_ingest_follows_both_run_folders(sample_take, tmp_path):
    shutil.copy(sample_take / "take.mp4", sample_take / "take2.mp4")
    first = project(sample_take)
    first.profile.values["ingest.clips"] = "take*.mp4"
    assert run(first, stop="ingest")
    moved = sample_take.rename(tmp_path / "moved")
    for style in ("first", "second"):
        ctx = project(moved, style)
        ctx.profile.values["ingest.clips"] = "take*.mp4"
        assert run(ctx, stop="ingest")
        assert not ctx._shared["ran"]
        ing = jload(ctx.w("ingest.json"))
        assert ing["main"] == str(ctx.w("clips/joined.mp4")) and ctx.w("clips/joined.mp4").is_file()
        assert set(ing["clip_files"]) == {str(moved / f) for f in ("take.mp4", "take2.mp4")}


def test_normalized_camera_must_come_from_the_store(ctx_factory):
    first = ctx_factory()
    second = project(first.take, "second")
    main = first.take / "take.mp4"
    main.touch()
    cam = first.w("clips/cam-123.mov")
    cam.parent.mkdir()
    cam.write_bytes(b"normalized")
    jsave(first.w("ingest.json"), {"main": str(main), "cam": str(cam)})
    for key, files in (("missing", []), ("complete", ["work/clips/cam-123.mov"])):
        assert stage_store.save(first, "ingest", key, ["work/ingest.json", *files], {})
    here = second.w("clips/cam-123.mov")
    here.parent.mkdir()
    here.write_bytes(b"unrelated")
    assert stage_store.restore(second, "ingest", "missing") is None
    assert stage_store.restore(second, "ingest", "complete") == {}
    assert jload(second.w("ingest.json"))["cam"] == str(here) and here.read_bytes() == b"normalized"
