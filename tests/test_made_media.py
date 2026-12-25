"""A video that shows generated pictures says so in its upload details, by itself (#1063)."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import artifacts
from rushes import made_media as M
from rushes.artifacts import read_artifact, write_artifact
from rushes.profiles import load

PIECES = [{"src0": 0.0, "src1": 60.0, "f0": 0, "f1": 1800, "out0": 0.0, "out1": 60.0}]
SPAN = {"id": "broll:0123456789", "key": ["storm", 1], "insert": "storm", "phrase": "storm", "src": 1.0, "f0": 360, "f1": 420,
        "out0": 12.0, "out1": 14.0, "layout": "screen+cam", "playback": "restart", "overrun": "hold", "reason": "x"}  # fmt: skip
MADE = {"provider": "local:wangp", "model": "m", "prompt": "a storm"}


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A finished run with nothing generated in it."""
    real = artifacts._check  # only what this is about has to be complete here
    monkeypatch.setattr(artifacts, "_check", lambda name, *a: real(name, *a) if name == "meta" else None)
    take, out = tmp_path / "take", tmp_path / "take/_rushes/p"
    for d in ("work", "out"):
        (out / d).mkdir(parents=True)
    (take / "cam.mp4").write_bytes(b"a real recording")
    prof = load("talking-head", hardware="cpu")
    me = SimpleNamespace(take=take, outdir=out, profile=prof, o=lambda n: out / "out" / n)
    me.put = lambda name, kind, doc: write_artifact(out / name, kind, doc)
    me.put("work/edl.json", "edl", {"fps": 30.0, "pieces": PIECES, "runtime": 60.0, "lead_pad_s": 0.0})
    me.put("work/ingest.json", "ingest", {"main": str(take / "cam.mp4"), "cam": None, "duration": 60.0, "fps": 30.0})
    me.put("work/broll.json", "broll", {"spans": [SPAN], "fps": 30.0})
    me.card = lambda **more: me.put(
        "out/thumbnails.json", "thumbnails", {"items": [{"file": str(out / "out/thumbnail_1.jpg"), "plates": [], **more}]}
    )
    me.card()
    status = {"privacyStatus": "private", "containsSyntheticMedia": False}
    me.put(
        "out/meta.json",
        "meta",
        {"video": "m.mp4", "thumbnail": str(out / "out/thumbnail_1.jpg"), "snippet": {"title": "T"}, "status": status},
    )

    def says():
        M.declare(me)
        doc = read_artifact(out / "out/meta.json", "meta")
        return doc["status"]["containsSyntheticMedia"], (doc.get("generated") or {}).get("say", "")

    me.says = says
    return me


def scenes(run, **picture):
    row = {
        "id": "scene-00",
        "f0": 1200,
        "f1": 1300,
        "t": 40.0,
        "pictures": [{"file": "x.png", "provider": "p", "generated": True, **picture}],
    }
    run.put("work/scenes.json", "scenes", {"fps": 30.0, "scenes": [row], "skipped": [], "reason": None})


def voiced(run, main="screen.mkv"):
    (run.take / "voiceover.json").write_text(json.dumps({"generated": True, "lines": [{"provider": "cli:voice"}]}))
    run.put("work/ingest.json", "ingest", {"main": str(run.take / main), "cam": None, "duration": 60.0, "fps": 30.0})


def plate(kind, used=True):
    return {
        "plates": [{"id": "a", "kind": kind}, {"id": "b", "kind": "procedural"}],
        "concept_key": {"plate": "a" if used else "b"},
    }


def test_a_plain_video_says_nothing(run):
    before = (run.outdir / "out/meta.json").read_bytes()
    assert run.says() == (False, "") and (run.outdir / "out/meta.json").read_bytes() == before


@pytest.mark.parametrize(("make", "says"), [
    (lambda r: r.put("work/broll.json", "broll", {"spans": [{**SPAN, "generated": MADE}], "fps": 30.0}), "the clip “storm” at 0:12"),
    (lambda r: r.put("work/broll.json", "broll", {"spans": [{**SPAN, "insert": "old_map.png", "generated": {**MADE, "capability": "image"}}], "fps": 30.0}), "the picture “old map” at 0:12"),
    (scenes, "the pictures in the drawn scene at 0:40"),
    (voiced, "the voice"),
    (lambda r: r.card(staged={"scenes": {"scene": {"generated": True, "provider": "local:x"}}}), "the thumbnail"),
    (lambda r: r.card(**plate("provider")), "the thumbnail"),
    (lambda r: (r.take / "cam.mp4").write_bytes(b"xmp trainedAlgorithmicMedia xmp"), "the recording “cam”"),
])  # fmt: skip
def test_what_was_generated_is_declared_and_named(run, make, says):
    make(run)
    assert run.says() == (True, f"This video is marked as containing generated media: {says}.")


def test_what_is_only_drawn_or_not_used_does_not_count(run):
    run.card(**plate("provider", used=False))
    run.put(
        "work/scenes.json",
        "scenes",
        {"fps": 30.0, "scenes": [{"id": "s", "f0": 0, "f1": 9, "t": 0.0}], "skipped": [], "reason": None},
    )
    voiced(run, "cam.mp4")  # another recording took the place of the narrated one
    assert run.says() == (False, "")
    run.card(file=str(run.outdir / "out/thumbnail_2.jpg"), staged={"scenes": {"scene": {"generated": True}}})
    assert run.says() == (False, ""), "only the thumbnail that goes with the video"


def test_all_of_it_is_one_sentence(run):
    run.put("work/broll.json", "broll", {"spans": [{**SPAN, "generated": MADE}], "fps": 30.0})
    voiced(run)
    run.card(**plate("provider"))
    say = run.says()[1]
    assert say == "This video is marked as containing generated media: the clip “storm” at 0:12, the voice and the thumbnail."
    items = [{"what": "clip", "name": f"c{k}", "at": float(k), "provider": None} for k in range(9)]
    assert M.sentence(items, None).endswith("the clip “c4” at 0:04 and 4 more.")


def test_a_setting_by_hand_comes_first(run):
    run.profile.values[M.KEY] = False
    run.card(**plate("provider"))
    assert run.says() == (
        False,
        "You marked this video as not containing generated media, but this was generated: the thumbnail.",
    )
    run.profile.values[M.KEY] = True
    assert run.says() == (True, "You marked this video as containing generated media: the thumbnail.")
    run.card()
    assert run.says() == (True, "You marked this video as containing generated media.")
    run.profile.values[M.KEY] = "auto"
    assert run.says() == (False, ""), "taken back, and nothing is generated any more"


def test_the_narrated_recording_has_the_name_it_is_written_with():
    from rushes.voiceover import TAKE_VIDEO

    assert TAKE_VIDEO in M.NARRATED


def test_the_default_is_left_to_rushes():
    assert load("talking-head", hardware="cpu").get(M.KEY) == "auto" and M.by_hand(load("talking-head", hardware="cpu")) is None
    assert M.by_hand(load("talking-head", hardware="cpu", overrides=[f"{M.KEY}=false"])) is False
    assert M.by_hand(load("talking-head", hardware="cpu", overrides=[f"{M.KEY}=true"])) is True


def test_a_picture_says_itself_that_it_was_made(tmp_path):
    from PIL import Image, PngImagePlugin

    from rushes.generate import _write_metadata

    f = tmp_path / "a.png"
    Image.new("RGB", (8, 8)).save(f)
    assert M.marked(f) is None and M.marked(tmp_path / "gone.png") is None
    _write_metadata(f, {"generated": True, "provider": "local:x", "model": "m"})
    assert M.marked(f) == {"provider": "local:x", "model": "m"}
    alone = tmp_path / "b.png"
    alone.write_bytes(f.read_bytes())  # copied into a project without its record
    assert M.marked(alone) == {"provider": "local:x", "model": "m"}
    Image.new("RGB", (9, 9)).save(f)  # another picture under the old name
    assert M.marked(f) is None
    info = PngImagePlugin.PngInfo()
    info.add_text("rushes.generate", json.dumps({"provider": "none"}))
    Image.new("RGB", (8, 8)).save(alone, pnginfo=info)
    assert M.marked(alone) is None, "a plain background drawn by code"
    big = tmp_path / "c.mp4"
    big.write_bytes(bytes(3 << 20) + b"trainedAlgorithmicMedia")
    assert M.marked(big) == {"provider": None, "model": None}


def test_the_end_of_a_run_completes_the_upload_details(run, monkeypatch):
    """The thumbnails are made after the upload details: the runner looks again, and the package step stays finished."""
    from rushes import pipeline as P

    (run.outdir / "work").mkdir(exist_ok=True)
    ctx = P.Ctx(take=run.take, outdir=run.outdir, profile=run.profile)
    path = run.outdir / "out/meta.json"
    write_artifact(
        P.state_path(ctx),
        "state",
        {"stages": {}, "files": {"out/meta.json": {"stage": "package", "key": "k", "id": P._file_id(path)}}},
    )
    run.card(**plate("provider"))
    P.declare_made_media(ctx)
    assert json.loads(path.read_text())["status"]["containsSyntheticMedia"] is True
    assert P.load_state(ctx)["files"]["out/meta.json"] == {"stage": "package", "key": "k", "id": P._file_id(path)}
    monkeypatch.setattr(M, "declare", lambda ctx: 1 / 0)
    P.declare_made_media(ctx)  # never fails finished work


@pytest.mark.parametrize("short", [False, True])
def test_publishing_looks_again(run, monkeypatch, capsys, short):
    """A video made before this was looked for is uploaded with the right mark."""
    from rushes import cli

    monkeypatch.setattr("rushes.publish.gate.check_publishable", lambda outdir: None)
    run.card(**plate("provider"))
    run.put("out/shorts.json", "shorts", [{"file": "s.mp4", "title": "S", "text": "t"}])
    args = ["publish", str(run.take), "--profile", "talking-head", "--out", str(run.outdir), "--dry-run", "--json"]
    assert cli.main([*args, *(["--short", "1"] if short else [])]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["body"]["status"]["containsSyntheticMedia"] is (not short), "a Short goes up without the thumbnail"
    assert ("generated" in data) is (not short)


def test_publishing_keeps_what_was_decided_for_the_run(run):
    """``--set`` for one run, or a mark in upload details from before, is not lost when publishing runs without it."""
    path = run.outdir / "out/meta.json"
    sent = lambda: M.declared(read_artifact(path, "meta"), run.take, run.outdir, run.profile, settled=True)  # noqa: E731
    run.profile.values[M.KEY] = True
    run.says()
    run.profile.values[M.KEY] = "auto"
    assert sent()["status"]["containsSyntheticMedia"] is True
    run.card(**plate("provider"))
    run.profile.values[M.KEY] = False
    run.says()
    run.profile.values[M.KEY] = "auto"
    assert sent()["status"]["containsSyntheticMedia"] is False
    assert run.says()[0] is True
    (run.outdir / "out/thumbnails.json").unlink()  # the run's own files are gone
    assert sent()["status"]["containsSyntheticMedia"] is True and sent()["generated"]["say"].endswith("the thumbnail.")
    old = read_artifact(path, "meta")
    del old["generated"]
    assert M.declared(old, run.take, run.outdir, run.profile, settled=True)["status"]["containsSyntheticMedia"] is True


def test_a_generated_file_of_the_take_is_known_in_the_storyboards_pictures(tmp_path):
    """A picture somebody put into the project folder says itself that it was made, also as a still over the voice."""
    from .conftest import has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    from PIL import Image

    from rushes.generate import _write_metadata
    from rushes.pipeline import load_stages, run_stage
    from rushes.storyboard import pins

    from .test_broll_stage import _run, _take
    from .test_storyboard_follow import _ctx_of, ask, shows

    folder = _take(tmp_path)
    Image.new("RGB", (640, 360), "green").save(folder / "old_map.png")
    _write_metadata(folder / "old_map.png", {"generated": True, "provider": "local:x", "model": "m", "capability": "image"})
    out = _run(tmp_path, folder, "cut.max_pause=5")
    ctx = _ctx_of(out, folder, tmp_path)
    pins.write(
        ctx.work, {"broll": [{"key": "only", "id": ""}, ask(shows("old_map.png", at=3.0, still=True), spans=((2.0, 6.0),))]}
    )
    assert run_stage(ctx, load_stages()["broll"])
    assert [x["name"] for x in M.found(folder, out) if x["what"] in ("clip", "picture")] == ["old map"]
    assert Path(out).is_dir()
