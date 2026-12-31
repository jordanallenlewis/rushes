"""The edit as the studio plays it before it is rendered (rushes.serve.live_plan, #1050): it follows the render's own plan."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from rushes.profiles import load
from rushes.serve import live_plan
from rushes.serve.live_plan import Plans

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")
MOVES = json.loads((Path(__file__).parent / "fixtures/live_moves.json").read_text(encoding="utf-8"))


def ctx_of(run, **values):
    from rushes.pipeline import Ctx

    prof = load("talking-head", hardware="cpu")
    prof.values.update(values)
    return Ctx(take=run.take, outdir=run.out, profile=prof)


def built(ctx, plans=None):
    """The plan once every light copy is made."""
    plans = plans or Plans()
    end = time.time() + 60
    while (doc := plans.build(ctx))["making"]:
        assert time.time() < end, doc
        time.sleep(0.1)
    return doc


class Stop(Exception):
    pass


def render_sources(ctx, monkeypatch):
    """What the render is about to read: ``WindowSources`` as the render step fills it."""
    from rushes.artifacts import read_artifact
    from rushes.media import output_colour
    from rushes.stages import render

    got = {}

    def stop(**kw):
        got.update(kw)
        raise Stop

    monkeypatch.setattr(render, "WindowSources", stop)
    work = ctx.outdir / "work"
    ing, edl, plan = (read_artifact(work / f"{n}.json", n) for n in ("ingest", "edl", "picture"))
    with pytest.raises(Stop):
        render.window_path(ctx, ing, edl, plan, work / "captions.ass", None, output_colour(None, int(plan["height"])))
    return got


def test_pieces_are_the_frames_the_render_reads(sample_run, monkeypatch):
    ctx = ctx_of(sample_run)
    doc = built(ctx)
    src = render_sources(ctx, monkeypatch)
    mine = [(p["at"] + k, a, n, held) for p in doc["pieces"] for k, a, n, held in p["runs"]]
    assert mine == [(at, s.start, s.frames, s.hold) for at, s in src["base"]] and mine
    assert [doc["width"], doc["height"]] == [src["width"], src["height"]]
    assert f"{doc['fps'][0]}/{doc['fps'][1]}" == src["rate"]
    assert [(m["f0"], m["f1"], m["s0"], m["s1"]) for m in doc["moves"]] == [(s.f0, s.f1, s.s0, s.s1) for s in src["moves"]]
    assert {a: n for a, n in doc["dissolves"]} == dict(src["dissolves"])
    assert doc["frames"] == sum(p["frames"] for p in doc["pieces"])
    # everything it names is there to be played
    main = doc["sources"]["main"]
    assert all(main["files"]) and doc["ready"]["captions"] and doc["ready"]["film"] and not doc["stand_ins"]
    assert doc["captions"]["events"] and doc["captions"]["w"] / doc["captions"]["h"] == pytest.approx(
        doc["width"] / doc["height"], 0.01
    )


def test_a_held_stretch_is_one_frame(sample_run, monkeypatch):
    edl = sample_run.out / "work/edl.json"
    doc = json.loads(edl.read_text())
    doc["pieces"][1]["hold"] = [[3, 9]]
    edl.write_text(json.dumps(doc))
    ctx = ctx_of(sample_run)
    got = Plans().build(ctx)
    src = render_sources(ctx, monkeypatch)
    assert [(p["at"] + k, a, n, h) for p in got["pieces"] for k, a, n, h in p["runs"]] == [
        (at, s.start, s.frames, s.hold) for at, s in src["base"]
    ]
    assert sum(h for p in got["pieces"] for *_, h in p["runs"]) == 1


def test_a_flash_in_the_camera_file_stands_still_in_the_corner(sample_run):
    work = sample_run.out / "work"
    docs = {n: json.loads((work / f"{n}.json").read_text(encoding="utf-8")) for n in ("edl", "ingest", "picture")}
    docs["edl"]["pieces"][1]["cam_hold"] = [[3, 9]]
    docs["ingest"]["cam"], docs["ingest"]["offsets"] = docs["ingest"]["main"], {"cam": 0.5}
    docs["picture"]["pip"] = {"corner": "bottom-right", "size": 0.25, "margin": 0.03, "offset": 0.5}
    for n, doc in docs.items():
        (work / f"{n}.json").write_text(json.dumps(doc), encoding="utf-8")
    pieces = Plans().build(ctx_of(sample_run))["pieces"]
    first = round((docs["edl"]["pieces"][1]["src0"] + 0.5) * docs["edl"]["out_fps"])
    n = pieces[1]["frames"]
    assert pieces[1]["cam_runs"] == [[0, first, 3, False], [3, first + 2, 6, True], [9, first + 9, n - 9, False]]
    assert "cam_runs" not in pieces[0] and [r[3] for r in pieces[1]["runs"]] == [False]


def test_the_player_keeps_polling_for_the_camera_alone(sample_run):
    ctx, plans = ctx_of(sample_run), Plans()
    built(ctx, plans)  # all the copies of the main recording are there
    for name, change in (
        ("ingest.json", {"cam": str(ctx.o("master.mp4"))}),
        ("picture.json", {"pip": {"corner": "bottom-right", "size": 0.25, "margin": 0.03, "offset": 0.0}}),
    ):
        path = ctx.w(name)
        doc = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(doc | change), encoding="utf-8")
    first = plans.build(ctx)
    assert all(first["sources"]["main"]["files"]) and not any(first["sources"]["cam"]["files"])
    assert first["making"] == len(first["sources"]["cam"]["files"]) > 0
    assert all(built(ctx, plans)["sources"]["cam"]["files"])


def test_an_old_layer_is_not_shown_on_a_new_cut(sample_run):
    ctx = ctx_of(sample_run)
    before = built(ctx)
    edl = sample_run.out / "work/edl.json"  # the cut as the cut step writes it again: one piece shorter
    doc = json.loads(edl.read_text())
    gone = doc["pieces"].pop()
    doc["runtime"] = gone["t0"] if "t0" in gone else gone["f0"] / (before["fps"][0] / before["fps"][1])
    edl.write_text(json.dumps(doc))
    plans = Plans()
    first = plans.build(ctx)  # it plays at once; the captions of the new cut follow
    assert first["captions"] is None and first["making"] and "captions" in [s["id"] for s in first["stand_ins"]]
    now = built(ctx, plans)
    assert before["moves"] is not None and before["sound"]["mix"]
    assert now["moves"] == [] and now["dissolves"] == [] and now["sound"]["mix"] is None and not now["ready"]["film"]
    assert not now["ready"]["captions"] and now["captions"]["events"]  # its own captions, made early
    assert now["sound"]["voice"] and [s["id"] for s in now["stand_ins"]] == ["skin", "sound"]
    assert now["rev"] != before["rev"]


def test_the_early_captions_leave_the_run_alone(sample_run):
    ctx = ctx_of(sample_run)
    out = sample_run.out
    state = json.loads((out / "state.json").read_text())
    state["stages"]["captions"]["status"] = "running"
    (out / "state.json").write_text(json.dumps(state))
    early = out / "work" / live_plan.EARLY

    def seen():
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in out.rglob("*") if p.is_file() and early not in p.parents}

    was = seen()
    final = live_plan.captions(out / "work/captions.ass", lambda *_: "", lambda _: [1, 0.8, 0.2])
    doc = built(ctx)
    assert seen() == was
    assert doc["captions"]["events"] == final["events"]  # the same step on the same words: the same captions
    made = [(p, p.stat().st_mtime_ns) for p in early.glob(f"*/{live_plan.DONE}")]
    assert len(made) == 1
    assert Plans().build(ctx)["making"] == 0
    assert [(p, p.stat().st_mtime_ns) for p in early.glob(f"*/{live_plan.DONE}")] == made  # once for a cut


def test_nothing_to_play_before_there_is_a_cut(sample_run):
    (sample_run.out / "work/edl.json").unlink()
    assert Plans().build(ctx_of(sample_run)) == {"state": "none"}


def test_a_missing_approved_title_is_shown_at_once(sample_run):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import mark
    from rushes.storyboard import bind, pins

    from .test_storyboard_bind import approved, part

    ctx, plans = ctx_of(sample_run), Plans()
    assert built(ctx, plans)["ready"]["graphics"]  # no approval and no graphics
    doc = approved([part(1, 0, 4, cards=[{"kind": "title-card", "text": "Opening"}])], [])
    doc["title"] = ""
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", doc)
    assert not plans.build(ctx)["stand_ins"]  # only an older run has finished so far
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    wanted = bind.pins_of(doc, bind.fit(doc, [], ing), ing)
    pins.write(ctx.work, wanted)
    why = "Part 1, the card “Opening” is missing. HyperFrames reported the drawing tool could not start."
    mark(ctx, "graphics", "held", error=why, kind="gate_failed", storyboard_missing=True)
    live = plans.build(ctx)
    assert not live["ready"]["graphics"] and not live["ready"]["film"]
    (gap,) = live["stand_ins"]
    assert not gap["ready"] and "Opening" in gap["say"] and "could not start" in gap["say"]
    mark(ctx, "graphics", "running")
    assert not any("could not start" in s["say"] for s in built(ctx, plans)["stand_ins"])
    why = "Part 1 is missing the opening title."
    mark(ctx, "graphics", "held", error=why, kind="gate_failed", storyboard_missing=True)
    held = plans.build(ctx)
    assert not held["ready"]["film"] and why in [s["say"] for s in held["stand_ins"]]
    assert not any(layer["plain"] for layer in held["layers"])


def test_the_camera_cases_are_what_the_render_does():
    """tests/fixtures/live_moves.json: the studio's own copy of the formula runs the same cases (live-plan.test.ts)."""
    from rushes.render.camera import Seg, rect

    for case in MOVES["cases"]:
        m = case["move"]
        seg = Seg(m["f0"], m["f1"], m["s0"], m["s1"], tuple(m["c0"]), tuple(m["c1"]), m["ease"])
        for f, want in case["at"]:
            assert rect(*seg.at(f))[:3] == pytest.approx(want, abs=1e-6)


def test_the_framing_cases_are_what_the_render_does():
    """The speaker beside the large words (#1047), as `place` counts it; the studio runs the same cases."""
    from rushes.bigtype import place

    for case in MOVES["framing"]:
        for f, want in case["at"]:
            g = next(r for r in case["rows"] if r["f0"] <= f < r["f1"])
            u = place.glide(f, g["scene0"], g["scene1"], g["lead"], g["tail"])
            v = place.between(place.WHOLE, place.View(g["x"], g["y"], g["s"]), u)
            assert (v.x, v.y, 1 / v.s) == pytest.approx(want, abs=1e-6)


def test_the_large_words_play_with_their_framing(sample_run, monkeypatch):
    from rushes.bigtype import saved
    from rushes.stages.render import load_framing

    ctx = ctx_of(sample_run, **{"graphics.type": {"where": "all"}})
    assert saved.is_on(ctx.profile)
    state = json.loads((ctx.outdir / "state.json").read_text())
    done = state["stages"].pop("spokentype")  # not run yet
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    doc = Plans().build(ctx)
    assert "large" in [s["id"] for s in doc["stand_ins"]] and doc["framing"] == []

    shot = {"f0": 10, "f1": 60, "side": "right", "view": [-0.1, 0.0, 1.2]}
    scene = {"id": "spoken-type-00", "f0": 10, "f1": 60, "lead": 5, "tail": 5, "shots": [shot]}
    ctx.w("type.json").touch()  # made on this cut
    monkeypatch.setattr(saved, "load", lambda _ctx: {"scenes": [scene], "groups": [{"id": "type:1"}]})
    state["stages"]["spokentype"] = {**done, "status": "done"}
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    doc = Plans().build(ctx)
    assert "large" not in [s["id"] for s in doc["stand_ins"]]
    assert doc["framing"] == [vars(g) for g in load_framing(ctx)] and len(doc["framing"]) == 1


def test_the_colour_of_the_plan_is_read_as_curves():
    assert live_plan.grade("") == {}
    dark = live_plan.grade("eq=brightness=-0.2")
    assert len(dark["curves"]) == 3 and dark["curves"][0][8] < 0.45
    assert live_plan.grade("eq=saturation=0")["colour"] < 0.1
    assert live_plan.grade("no-such-filter") is None


def test_an_overlay_clip_keeps_its_transparency(tmp_path):
    src = tmp_path / "card.mov"
    make = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=red@0.5:s=64x36:r=30:d=0.3,format=rgba",
        "-c:v",
        "ffv1",
        str(src),
    ]
    subprocess.run(make, check=True)
    what = live_plan.clip_copy(src, tmp_path / "copy", 320)
    assert what["alpha"] and what["file"].suffix == ".webm"
    live_plan.make_clip(src, what)
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", str(what["file"]), "-frames:v", "1", "-pix_fmt", "rgba", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    assert 100 < out[4 * (64 * 18 + 32) + 3] < 155


def test_copies_nobody_used_for_a_week_go(tmp_path):
    for name, age in (("used", 9), ("new", 0), ("old", 9)):
        d = tmp_path / name
        d.mkdir()
        (d / live_plan.CLIP).write_text("{}")
        os.utime(d / live_plan.CLIP, (time.time() - age * 86400,) * 2)
    (tmp_path / "recording").mkdir()  # not one of these: the storyboard's
    live_plan._tidy(tmp_path, {"used"})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["new", "recording", "used"]


def test_the_beats_under_the_edit(tmp_path):
    import numpy as np
    import soundfile as sf

    sr = 48000
    t = np.arange(12 * sr) / sr
    hit = np.exp(-((t % 0.5) * 60)) * np.sin(2 * np.pi * 90 * t) * 0.5
    sf.write(tmp_path / "fx_bus.wav", hit.astype(np.float32), sr, subtype="FLOAT")
    live_plan.make_beats(tmp_path / "fx_bus.wav", tmp_path / "a/beats.json")
    beats = json.loads((tmp_path / "a/beats.json").read_text())
    assert len(beats) > 15 and all(min(b % 0.5, 0.5 - b % 0.5) < 0.05 for b in beats)
    sf.write(tmp_path / "quiet.wav", np.zeros(sr, np.float32), sr)
    live_plan.make_beats(tmp_path / "quiet.wav", tmp_path / "b/beats.json")
    assert json.loads((tmp_path / "b/beats.json").read_text()) == []


def test_the_routes(sample_run, tmp_path):
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from .test_serve_api import AUTH, make_client, serve_layout

    root = serve_layout(sample_run)
    c = make_client(root)
    c.headers.update(AUTH)
    take = next(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    url = f"/api/takes/{take}/live"
    end = time.time() + 60
    while (doc := c.get(url).json()["data"])["making"]:
        assert time.time() < end
        time.sleep(0.1)
    assert doc["state"] == "ready" and doc["waiting"] == []
    again = c.get(url, params={"rev": doc["rev"]}).json()["data"]
    assert again == {"state": "ready", "same": True, "rev": doc["rev"], "making": 0, "waiting": []}
    main = doc["sources"]["main"]
    assert c.get(f"/media/{take}/@light/{main['key']}/light/{main['files'][0]}").headers["content-type"] == "video/mp4"
    assert c.get(f"/media/{take}/talking-head/@sound/mix.wav", headers={"Range": "bytes=0-3"}).content == b"RIFF"
    assert c.get(f"/media/{take}/talking-head/@sound/voice.wav").status_code == 404
    font = next(iter(doc["captions"]["styles"].values()))["font"]
    assert c.get(f"/media/{take}/@font/{font}").headers["content-type"].startswith("font/")
    assert c.get(f"/media/{take}/@font/{'0' * 20}").status_code == 404


def test_unchanged_approval_reads_no_clip_even_while_copies_arrive(ctx_factory, monkeypatch):
    from rushes import overlays, plugin_proof
    from rushes.artifacts import write_artifact
    from rushes.pipeline import mark
    from rushes.storyboard import pins

    ctx, plans = ctx_factory(**{"render.width": 640, "render.height": 360}), Plans()
    clip, proxy = ctx.w("card.mov"), ctx.work / "light/000.json"
    clip.write_bytes(b"drawn")
    board = ctx.outdir / pins.FILE
    board.touch()
    ctx.w("edl.json").touch()
    ctx.stage = "graphics"
    overlays.register(ctx, "title", "graphic", 0, 1, (0, 0, 1, 1), clip, 10)
    ctx.stage = None
    cue = dict(id="title", kind="graphic", template="card", f0=0, f1=30, frames=30, out0=0, out1=1, clip=str(clip))
    cue["box"] = {"x": 0, "y": 0, "w": 1, "h": 1}
    write_artifact(ctx.w("graphics.json"), "graphics", {"engine": "fake", "reason": None, "skipped": [], "cues": [cue]})
    docs = {"ingest": {"main": str(ctx.take / "take.mp4")}, "edl": {"pieces": [], "runtime": 1}}
    monkeypatch.setattr(live_plan, "read_artifact", lambda path, kind: docs[kind])
    monkeypatch.setattr(live_plan, "stale_against_edl", lambda *_: (False, ""))
    monkeypatch.setattr(live_plan, "_row", lambda *_: {"dir": str(ctx.work), "fps": 30})
    monkeypatch.setattr(live_plan.Copies, "want", lambda *_: None)
    probes = []

    def probe(path):
        probes.append(path)
        return {"streams": [{"codec_type": "video"}]}

    monkeypatch.setattr(live_plan, "probe", probe)
    monkeypatch.setattr(plugin_proof, "_sha", lambda _path: pytest.fail("the drawing was read"))
    first = plans.build(ctx)
    assert first["making"] and plans.build(ctx) == first
    proxy.parent.mkdir()
    proxy.touch()
    assert plans.build(ctx)["rev"] != first["rev"]
    mark(ctx, "broll", "done")
    assert plans.build(ctx) and probes == [clip]
    mark(ctx, "broll", "held", error="Part 1, a picture is missing.", kind="gate_failed", storyboard_missing=True)
    board.write_text("new", encoding="utf-8")
    assert "could not be read" in str(plans.build(ctx)["stand_ins"]) and probes == [clip]


def test_the_first_picture_never_waits_for_the_voice_of_the_whole_recording(tmp_path, monkeypatch):
    run, go, pictured = tmp_path / "run", threading.Event(), threading.Event()
    voice = tmp_path / "voice24.wav"
    monkeypatch.setattr(live_plan, "read_artifact", lambda *_a: {"main": str(tmp_path / "clip.mp4")})
    monkeypatch.setattr(live_plan, "_row", lambda *_a: {"kind": "video"})
    monkeypatch.setattr(live_plan, "_voice", lambda *_a: {"file": voice, "row": {}})
    monkeypatch.setattr(live_plan.read, "pieces_of", lambda _row: [])
    monkeypatch.setattr(live_plan, "_jobs", lambda *_a: [(tmp_path / "000.json", pictured.set)])
    monkeypatch.setattr(live_plan.read, "voice_files", lambda _row: go.wait(20))
    try:
        live_plan.Plans().prepare(tmp_path, run)
        assert pictured.wait(10)  # while the voice is still being read
    finally:
        go.set()


@pytest.mark.skipif(os.name == "nt", reason="Windows has no nice values")
def test_copies_are_made_behind_everything_else():
    was = os.nice(0)
    r = live_plan.read.in_the_background([sys.executable, "-c", "import os; print(os.nice(0))"])
    assert int(r.stdout) == min(19, was + 10)


def test_only_the_first_copy_hurries(tmp_path, monkeypatch):
    made = []

    def light_copy(_row, piece, threads, hurry):
        made.append((piece[0], threads, hurry))
        (tmp_path / "light").mkdir(exist_ok=True)
        (tmp_path / f"light/{piece[0]:03d}.json").write_text("{}")

    monkeypatch.setattr(live_plan, "affinity_cpus", lambda: set(range(8)))
    monkeypatch.setattr(live_plan.read, "light_copy", light_copy)
    for _dst, job in live_plan._jobs({"dir": str(tmp_path)}, [(4, 120.0, 150.0), (0, 0.0, 30.0)]):
        job()
    assert made == [(4, 8, True), (0, 4, False)]


def test_a_copy_that_was_stopped_ends_no_other(tmp_path, monkeypatch):
    """ffmpeg told to end says 255: the copies after it are still made, and that one is tried again, not for ever."""
    codes, row = [255, 255], {"dir": str(tmp_path), "path": "x", "width": 64, "height": 36, "fps": 30.0}
    ended = lambda *_a: subprocess.CompletedProcess([], codes.pop() if codes else 255, b"", b"")  # noqa: E731
    monkeypatch.setattr(live_plan.read, "in_the_background", ended)
    copies, other = live_plan.Copies(), threading.Event()
    one = (tmp_path / "light/000.json", lambda: live_plan.read.light_copy(row, (0, 0.0, 30.0), 1))
    copies.want("a", [one, (tmp_path / "001.json", other.set)])
    assert other.wait(10)
    deadline = time.monotonic() + 10
    while not copies.failed(one[0]) and time.monotonic() < deadline:
        copies.want("a", [one])
        time.sleep(0.02)
    assert copies.failed(one[0]) and not codes


def test_a_clip_that_was_stopped_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(live_plan.read, "in_the_background", lambda *_a: subprocess.CompletedProcess([], 255, b"", b""))
    with pytest.raises(live_plan.read.Stopped):
        live_plan.make_clip(tmp_path / "a.mov", {"file": tmp_path / "k/light/000.mp4", "alpha": False, "side": 640})


def test_a_drawn_scene_plays_once_it_is_drawn(sample_run):
    from rushes import overlays

    ctx = ctx_of(sample_run, **{"scenes.enabled": True})
    state = json.loads((ctx.outdir / "state.json").read_text())
    done = state["stages"].pop("scenes")  # not run yet
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    assert "scenes" in [s["id"] for s in Plans().build(ctx)["stand_ins"]]

    clip = ctx.w("scenes") / "scene.mov"
    clip.parent.mkdir(parents=True, exist_ok=True)
    draw = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=64x36:d=1:r=30", "-c:v", "qtrle", str(clip)]
    subprocess.run(draw, check=True)
    ctx.stage = "scenes"  # as the step puts it there
    overlays.register(ctx, "scene-01", "drawn-scene", 0.5, 1.5, (0, 0, 1, 1), clip, 20, layer="base")
    state["stages"]["scenes"] = {**done, "status": "done"}
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    doc = built(ctx)
    assert "scenes" not in [s["id"] for s in doc["stand_ins"]]
    assert [(x["out0"], x["out1"], x["ready"]) for x in doc["layers"] if x["owner"] == "scenes"] == [(0.5, 1.5, True)]


def test_a_copy_that_arrives_during_the_plan_gets_another_poll(sample_run, monkeypatch):
    from rushes import overlays

    ctx, plans = ctx_of(sample_run, **{"scenes.enabled": True}), Plans()
    built(ctx, plans)  # only the new layer will be missing
    ctx.stage = "scenes"
    clip = ctx.take / "take.mp4"
    overlays.register(ctx, "scene-01", "drawn-scene", 0.5, 1.5, (0, 0, 1, 1), clip, 20, layer="base")
    folder = ctx.take / "_rushes" / live_plan.read.LOOK_DIR / live_plan.clip_key(clip)
    dst = live_plan.clip_copy(clip, folder, live_plan.CLIP_SIDE)["file"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    pending = dst.with_suffix(".part")
    pending.write_bytes(clip.read_bytes())
    is_file = Path.is_file

    def arrives(path):
        there = is_file(path)
        if path == dst and not there:
            pending.replace(dst)  # the worker finishes just after the plan checks this layer
        return there

    monkeypatch.setattr(Path, "is_file", arrives)
    first = plans.build(ctx)
    assert [x["ready"] for x in first["layers"] if x["owner"] == "scenes"] == [False]
    assert first["making"] == 1
    second = plans.build(ctx)
    assert [x["ready"] for x in second["layers"] if x["owner"] == "scenes"] == [True]
    assert second["making"] == 0 and second["rev"] != first["rev"]


def test_the_cut_plays_with_sound_and_small_pictures_right_after_the_cut(sample_run):
    """What there is when the sign-off for the cut is asked for: nothing after the scan (#1062)."""
    from rushes import signoff
    from rushes.pipeline import load_stages

    done = {"ingest", "transcribe", "analyze", "retakes", "plan", *signoff.GROUPS["cut"]}
    keep = {o for n, s in load_stages().items() if n in done for o in s.outputs}
    for n, s in load_stages().items():
        for out in s.outputs if n not in done else ():
            path = sample_run.out / out
            if out in keep:
                continue
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    path = sample_run.out / "state.json"
    state = json.loads(path.read_text(encoding="utf-8"))
    state["stages"] = {n: r for n, r in state["stages"].items() if n in done}
    path.write_text(json.dumps(state), encoding="utf-8")
    _check_cut_playback(ctx_of(sample_run))


def test_playback_while_waiting_for_cut_signoff(sample_run):
    from rushes.pipeline import Ctx, run

    from .conftest import SAMPLE_SET

    profile = load("talking-head", hardware="cpu", overrides=[*SAMPLE_SET, "review.signoff=true"])
    ctx = Ctx(sample_run.take, sample_run.out.parent / "held", profile)
    assert not run(ctx)
    assert ctx.events.waits_for(ctx.failed)["group"] == "cut"
    assert not ctx.w("audio.json").exists() and not ctx.w("picture.json").exists()
    _check_cut_playback(ctx)


def _check_cut_playback(ctx):
    doc = built(ctx)
    assert doc["sources"]["main"]["files"] and all(doc["sources"]["main"]["files"])
    assert doc["state"] == "ready" and doc["sound"]["voice"] and doc["sound"]["mix"] is None and doc["frames"] > 0
    assert (
        next(s["say"] for s in doc["stand_ins"] if s["id"] == "sound") == "You hear the voice as recorded. The mix comes later."
    )
