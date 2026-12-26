"""The edit as the studio plays it before it is rendered (rushes.serve.live_plan, #1050): it follows the render's own plan."""

import json
import os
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


def test_the_page_gets_what_the_captions_and_the_moves_were_laid_out_from(sample_run):
    ctx = ctx_of(sample_run)
    doc = built(ctx)
    lay = doc["captions"]["lay"]
    said = json.loads(ctx.w("captions.json").read_text())
    assert lay["cues"] == said["lay"]["cues"] and lay["rules"]["flash"] == 8 and lay["look"]["lit"].startswith("#")
    left = {x["sid"] for x in lay["left"]}
    kept = set(json.loads(ctx.w("edl.json").read_text())["kept_sentences"])
    assert left and not left & kept  # the captions of the sentences that are out, for when one comes back
    assert doc["camera"] == json.loads(ctx.w("moves.json").read_text()).get("lay")
    # an edit from before that was written down still plays, without a place to lay a change on
    said.pop("lay")
    ctx.w("captions.json").write_text(json.dumps(said))
    old = Plans().build(ctx_of(sample_run))
    assert old["captions"]["events"] and "lay" not in old["captions"]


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


def test_many_colours_are_read_in_one_go(monkeypatch):
    """A recording whose light changes slowly has hundreds of looks; the first picture waits for them."""
    looks = tuple(f"lutyuv=y='val*{0.5 + n / 1000:.3f}'" for n in range(300))
    runs = []
    real = subprocess.run
    monkeypatch.setattr(live_plan.subprocess, "run", lambda *a, **k: runs.append(1) or real(*a, **k))
    got = live_plan.grades("eq=saturation=0.8", looks)
    assert len(got) == 300 and len(runs) <= 5
    for n in (0, 7, 299):
        assert got[n] == live_plan.grade(f"eq=saturation=0.8,{looks[n]}")
    assert live_plan.grades("no-such-filter", looks[:2]) == [None, None]


def test_the_colours_stay_after_the_cut_changed(sample_run):
    """The picture step does not read the cut: its plan is older than the cut and still right."""
    path = sample_run.out / "work/picture.json"
    doc = json.loads(path.read_text()) | {"pre": ["eq=brightness=-0.2"], "fit": "pad"}
    path.write_text(json.dumps(doc))
    was = (sample_run.out / "work/edl.json").stat().st_mtime_ns - 10**9
    os.utime(path, ns=(was, was))
    got = built(ctx_of(sample_run))
    assert got["ready"]["colour"] and got["fit"] == "pad" and got["colour"]["curves"][0][8] < 0.45


def test_the_colours_of_another_format_or_recording_do_not_count(sample_run):
    wide = built(ctx_of(sample_run))
    tall = built(ctx_of(sample_run, **{"render.width": 1080, "render.height": 1920}))
    assert wide["ready"]["colour"] and wide["width"] > wide["height"]
    assert not tall["ready"]["colour"] and tall["width"] < tall["height"]
    says = lambda got: [x["say"] for x in got["stand_ins"] if x["id"] == "colour"]  # noqa: E731
    assert says(wide) == [] and says(tall) == ["The colours are the recording's own here."]  # never without a word
    path = sample_run.out / "work/analysis.json"  # what the step measured is not what is there now
    path.write_text(path.read_text() + " ")
    got = built(ctx_of(sample_run))
    assert not got["ready"]["colour"] and says(got)


def test_a_project_copied_without_its_file_times_says_that_the_colours_are_not_used(sample_run):
    made = os.stat(sample_run.out / "work/analysis.json")
    for f in (sample_run.out / "work").glob("*.json"):
        os.utime(f, ns=(made.st_atime_ns + 10**12, made.st_mtime_ns + 10**12))
    got = built(ctx_of(sample_run))
    assert not got["ready"]["colour"] and [x for x in got["stand_ins"] if x["id"] == "colour"]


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


def test_a_see_through_clip_has_a_picture_for_a_browser_that_cannot_play_it(sample_run):
    from rushes import overlays

    ctx = ctx_of(sample_run, **{"scenes.enabled": True})
    clip = ctx.w("scenes") / "card.mov"
    clip.parent.mkdir(parents=True, exist_ok=True)
    draw = "color=red@0.5:s=64x36:r=30:d=0.6,format=rgba"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", draw, "-c:v", "qtrle", str(clip)], check=True)
    ctx.stage = "scenes"
    overlays.register(ctx, "scene-01", "drawn-scene", 0.5, 1.1, (0, 0, 1, 1), clip, 20)
    layer = next(x for x in built(ctx)["layers"] if x["owner"] == "scenes")
    assert layer["file"] == "000.webm" and layer["ready"] and layer["clear"] == "picture.png"
    still = sample_run.take / "_rushes" / live_plan.read.LOOK_DIR / layer["key"] / "picture.png"
    from PIL import Image

    red, *_, alpha = Image.open(still).getpixel((32, 18))
    assert red > 200 and 100 < alpha < 155  # in its own size, and still see-through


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


def test_live_says_when_the_voice_copy_failed_before_the_mix_was_ready(sample_run):
    ctx = ctx_of(sample_run)
    (ctx.outdir / "work/mix.wav").unlink()
    ing = json.loads((ctx.outdir / "work/ingest.json").read_text())
    voice = live_plan._voice(ing, ctx.take)["file"]
    voice.unlink()
    plans = Plans()
    plans.voices._failed.add(voice)
    doc = plans.build(ctx)
    assert doc["sound"]["voice"] is None and doc["sound"]["mix"] is None
    assert next(s["say"] for s in doc["stand_ins"] if s["id"] == "sound") == "The voice could not be copied for the preview."


def test_the_first_picture_never_waits_for_the_voice_of_the_whole_recording(tmp_path, monkeypatch):
    run, go, pictured = tmp_path / "run", threading.Event(), threading.Event()
    voice = tmp_path / "voice24.wav"
    monkeypatch.setattr(live_plan, "read_artifact", lambda *_a: {"main": str(tmp_path / "clip.mp4")})
    monkeypatch.setattr(live_plan, "_row", lambda *_a: {"kind": "video"})
    monkeypatch.setattr(live_plan, "_voice", lambda *_a: {"file": voice, "row": {}})
    monkeypatch.setattr(live_plan.read, "pieces_of", lambda _row: [])
    monkeypatch.setattr(live_plan, "_jobs", lambda *_a: [(tmp_path / "000.json", pictured.set)])
    monkeypatch.setattr(live_plan.read, "voice_files", lambda _row, **_k: go.wait(20))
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


def test_a_scene_the_step_drew_plays_on_its_own_frames(sample_run):
    """Not a stand-in: the step draws it, and the copy the player shows is that drawing, on the frames the film has it."""
    import numpy as np

    from rushes.pipeline import load_stages

    ctx = ctx_of(sample_run, **{"scenes.enabled": True})
    by_hand = {"objects": {"cam": {"icon": "camera"}}, "steps": [{"word": 4, "do": "show", "of": "cam"}]}
    said, cut = json.loads(ctx.w("words.json").read_text())["words"], json.loads(ctx.w("edl.json").read_text())["pieces"]
    t = next(w["t0"] for w in said if w["t0"] > 3.5 and any(p["src0"] <= w["t0"] and w["t0"] + 2 < p["src1"] for p in cut))
    edits = {"schema": "rushes.edits/2", "scenes": [{"t": t, "words": 14, "scene": by_hand}]}
    (sample_run.take / "edits.json").write_text(json.dumps(edits))
    ctx.stage = "scenes"
    load_stages()["scenes"].fn(ctx)
    (scene,) = json.loads(ctx.w("scenes.json").read_text())["scenes"]
    doc = built(ctx)
    (layer,) = [x for x in doc["layers"] if x["owner"] == "scenes"]
    fps = doc["fps"][0] / doc["fps"][1]
    assert (round(layer["out0"] * fps), round(layer["out1"] * fps)) == (scene["f0"], scene["f1"])
    assert layer["ready"] and layer["file"] == "000.mp4" and "clear" not in layer  # it fills the picture: nothing to see through

    def frames(path):
        cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=160:90", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
        raw = subprocess.run(cmd, capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(-1, 90, 160).astype(int)

    film = frames(ctx.outdir / scene["clip"])
    copy = frames(sample_run.take / "_rushes" / live_plan.read.LOOK_DIR / layer["key"] / "light" / layer["file"])
    assert len(copy) == len(film) == scene["f1"] - scene["f0"]
    assert abs(copy - film).mean() < 3 and abs(film[-1] - film[0]).mean() > 1  # the same drawing, and it moves


def test_what_is_out_of_the_edit_has_the_colours_of_its_own_scene(sample_run, monkeypatch):
    """The page gets the shades of the whole recording too, each colour once."""
    rows = [(0.0, 4.0, 0.4), (4.0, 8.0, -0.3), (8.0, 600.0, 0.4)]
    lit = [{"src0": a, "src1": b, "start": [x, 1.0, 0, 0], "end": [x, 1.0, 0, 0]} for a, b, x in rows]
    monkeypatch.setattr(
        live_plan.exposure_match, "grade", lambda _plan, _role: {"matched": True, "offset": 0.0, "stretches": lit}
    )
    got = built(ctx_of(sample_run))
    fps = got["fps"][0] / got["fps"][1]
    spans, colours = got["scenes"]["spans"], got["scenes"]["colours"]
    assert [k for *_, k in spans] == [0, 1, 0] and len(colours) == 2
    assert [a for a, *_ in spans] == [0, round(4 * fps), round(8 * fps)]
    assert got["shades"]
    for at, _end, colour in got["shades"]:  # where a piece plays, both say the same
        p = next(p for p in got["pieces"] if p["at"] <= at < p["at"] + p["frames"])
        frame = p["start"] + at - p["at"]
        assert colours[next(k for x, y, k in spans if x <= frame < y)] == colour
