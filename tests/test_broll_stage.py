"""B-roll inserts end to end on synthetic media: ingest roles, the stage, the render, moves/bokeh/camoverlay under spans."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _ff(*args) -> None:  # noqa: ANN002
    from .conftest import atomic_ffmpeg

    atomic_ffmpeg(Path(args[-1]), *args[:-1])  # the last argument is the output; written atomically


@pytest.fixture(scope="module", autouse=True)
def _prepared_media(session_clip, tmp_path_factory):
    """Reuse prepared clips, measurements of identical media and the unchanged source tree."""
    import functools
    import hashlib

    from rushes import cache, media
    from rushes.stages import analyze

    root = tmp_path_factory.mktemp("broll-inputs")
    out = media.out
    probes = {}

    def measured(cmd, **kwargs):
        # One render asks ffprobe about the same file dozens of times. Preserve option and filename
        # differences and re-probe every changed byte, even when the stage overwrites a file in place.
        if cmd[0] != "ffprobe" or kwargs or not Path(cmd[-1]).is_file():
            return out(cmd, **kwargs)
        key = tuple(map(str, cmd)), hashlib.sha256(Path(cmd[-1]).read_bytes()).digest()
        if key not in probes:
            probes[key] = out(cmd)
        return probes[key]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(media, "out", measured)
        mp.setitem(globals(), "_ff", lambda *args: session_clip(Path(args[-1]), *args[:-1]))
        # The role key includes the camera file hash, offset, settings and engine.
        mp.setattr(analyze, "_checkpoint", lambda ctx, role: root / f"{role}.json")
        # These tests vary footage and profiles, never the source tree.
        mp.setattr(cache, "code_fingerprint", functools.cache(cache.code_fingerprint))
        yield


def _aroll(path: Path, seconds: float, size: str = "320x180", colour: str = "blue") -> Path:
    _ff("-f", "lavfi", "-i", f"color=c={colour}:s={size}:r=30:d={seconds}", "-f", "lavfi", "-i",
        f"sine=frequency=300:duration={seconds}", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", path)  # fmt: skip
    return path


def _screen(path: Path, seconds: float, size: str = "320x180", colour: str = "red", audio: bool = False, busy=False) -> Path:  # noqa: ANN001
    src = f"testsrc2=s={size}:r=30:d={seconds},noise=alls=40:allf=t" if busy else f"color=c={colour}:s={size}:r=30:d={seconds}"
    args = ["-f", "lavfi", "-i", src]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=900:duration={seconds}", "-shortest", "-c:a", "aac"]
    _ff(*args, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)
    return path


INS = {"gis": {"file": "screen-map*", "phrases": ["warming"], "min_s": 2.0, "max_s": 3.0}}


@ffmpeg_only
@pytest.mark.parametrize("main_glob", ["", "cam*"])
def test_ingest_keeps_a_short_silent_screen_out_of_main_and_records_it(tmp_path, main_glob):
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.ingest import ingest

    take = tmp_path / "take"
    take.mkdir()
    _aroll(take / "cam.mp4", 6.0, "160x90")
    _screen(take / "screen-map.mp4", 2.0, "640x360", busy=True)  # larger file than the A-roll, no audio: today's "main"
    _screen(take / "screen-extra.mp4", 1.0, "160x90", audio=True)
    sets = {"broll.inserts": {**INS, "other": {"file": "screen-extra*", "phrases": ["x"]}}}
    if main_glob:
        sets["ingest.main"] = main_glob
    prof = load("talking-head", hardware="cpu")
    prof.values.update(sets)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    ctx.stage = "ingest"
    ingest(ctx)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    assert ing["main"].endswith("cam.mp4") and ing["cam"] is None
    b = ing["broll"]["gis"]
    assert b["file"].endswith("screen-map.mp4") and not b["has_audio"] and b["width"] == 640
    assert abs(b["duration"] - 2.0) < 0.1 and abs(b["fps"] - 30) < 0.01
    assert ing["broll"]["other"]["has_audio"] and ing["broll"]["other"]["muted"]


@ffmpeg_only
def test_without_broll_the_screen_becomes_main(tmp_path):
    """Today's behaviour the inserts fix: the larger screen recording becomes main and is edited as a silent video."""
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.ingest import ingest

    take = tmp_path / "take"
    take.mkdir()
    _aroll(take / "cam.mp4", 3.0, "160x90")
    _screen(take / "screen-map.mp4", 2.0, "640x360", busy=True)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.stage = "ingest"
    ingest(ctx)
    assert read_artifact(ctx.w("ingest.json"), "ingest")["main"].endswith("screen-map.mp4")


def test_ingest_key_ignores_broll_while_it_is_off():
    from rushes.stages.ingest import _key_values

    base = {"ingest.main": "", "broll.enabled": True, "broll.inserts": {}}
    assert _key_values(None, base) == {"ingest.main": ""}
    assert _key_values(None, base | {"broll.enabled": False, "broll.inserts": INS}) == {"ingest.main": ""}
    assert _key_values(None, base | {"broll.inserts": INS})["broll.inserts"] == INS


# ------------------------------------------------------------------------------------------------- end to end
W_, H_ = 320, 180


def _take(
    tmp_path: Path, *, overrun: str = "hold", layout: str = "screen", playback: str = "restart", extra: str = "", short=False
) -> Path:
    """A blue A-roll with a voice, a 2 s red screen B-roll, words every 0.4 s ("warming" triggers the insert), a profile."""
    import json

    take = tmp_path / "take"
    take.mkdir()
    # Keep the full 3 s insert plus blue frames on both sides. Other modules use the original 10 s take.
    trigger, count = (2, 12) if short else (7, 24)
    _aroll(take / "cam.mp4", 5.0 if short else 10.0)
    _screen(take / "screen-map.mp4", 2.0, "640x360", colour="red")
    words = [
        {"w": "warming" if k == trigger else f"w{k}", "t0": round(0.2 + k * 0.4, 3), "t1": round(0.5 + k * 0.4, 3)}
        for k in range(count)
    ]
    (take / "transcript.json").write_text(json.dumps({"words": words}))
    # On tiny variants writing every wait to schedule.json costs more than overlapping the stages saves.
    # Keep the normal scheduler on the shared baseline, data insert and multi-span renders.
    schedule = '[hardware]\nschedule = "serial"\n' if short else ""
    (tmp_path / "br.toml").write_text(
        f"""extends = "talking-head"
{schedule}[ingest]
main = "cam*"
[render]
width = {W_}
height = {H_}
[cut]
fillers = "keep"
false_starts = "keep"
[moves]
style = "off"
[qa]
warn_only = ["pause_floor", "crest", "limiter"]  # a sine is no voice
[broll]
transition_s = 0.2
[broll.inserts.map]
kind = "footage"
file = "screen-map*"
phrases = ["warming"]
min_s = 2.0
max_s = 3.0
overrun = "{overrun}"
layout = "{layout}"
playback = "{playback}"
{extra}"""
    )
    return take


def _run(tmp_path: Path, take: Path, *sets: str) -> Path:
    from rushes.cli import main

    out = tmp_path / "out"
    args = ["run", str(take), "--profile", str(tmp_path / "br.toml"), "--hardware", "cpu", "--out", str(out)]
    for s in (
        "cut.lead_in=0",
        "cut.tail=0",
        "qa.min_lead_s=0",
        "qa.min_tail_s=0",
        *sets,
    ):  # frames are indexed on the edit: no held first picture, no fades
        args += ["--set", s]
    assert main([*args, "--to", "render"]) == 0
    return out


@pytest.fixture
def plain_run(tmp_path, share_run, monkeypatch):
    """One validated hold render, private copies for the frame, review and caption checks."""
    from .conftest import SampleRun

    base = tmp_path / "plain"
    base.mkdir()
    run = SampleRun(base / "take", base / "out", 0, {}, [], base=base)

    def make():
        with monkeypatch.context() as mp:
            mp.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
            _run(base, _take(base))

    share_run("broll-hold", run, make)
    return run


def _frames(path: Path) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H_, W_, 3).astype(float)


def _is(colour: str, f: np.ndarray) -> bool:
    m = f[20:-20, 20:-20].reshape(-1, 3).mean(0)
    return {"red": m[0] > 200 and m[2] < 50, "blue": m[2] > 200 and m[0] < 50}[colour]


@ffmpeg_only
def test_render_places_the_broll_frame_exact_and_holds_the_last_frame(plain_run):
    from rushes.artifacts import read_artifact

    out = plain_run.out
    doc = read_artifact(out / "work" / "broll.json", "broll")
    assert len(doc["spans"]) == 1
    sp = doc["spans"][0]
    assert "fill" not in sp["picture"]  # already 16:9
    assert sp["id"].startswith("broll:") and sp["f1"] - sp["f0"] == 90  # 3 s at 30 fps (max_s)
    assert sp["overrun_frames"] == 30  # a 2 s clip over a 3 s span: the last second holds
    fr = _frames(out / "out" / "master.mp4")
    fade = round(0.2 * 30)
    lead = int(read_artifact(out / "out" / "master.json", "master").get("intro_frames") or 0)  # a held first picture
    f0, f1 = sp["f0"] + lead, sp["f1"] + lead
    assert all(_is("blue", fr[k]) for k in (0, f0 - 2, f0 - 1, f1, f1 + 1, len(fr) - 1))  # the A-roll outside
    assert all(_is("red", fr[k]) for k in range(f0 + fade + 1, f1 - fade - 1))  # the B-roll inside (held at the end)
    ing = read_artifact(out / "work" / "ingest.json", "ingest")
    assert ing["main"].endswith("cam.mp4")
    # the voice goes on: the master audio is the A-roll's tone through the span
    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(out / "out" / "master.mp4"), "-ac", "1", "-ar", "8000", "-f", "f32le", "-"],
        capture_output=True,
        check=True,
    ).stdout
    a = np.frombuffer(pcm, np.float32)
    seg = a[int(sp["out0"] * 8000) + 800 : int(sp["out1"] * 8000) - 800]
    assert np.sqrt((seg**2).mean()) > 0.01


@ffmpeg_only
def test_loop_overrun_crossfades_back_to_the_start(tmp_path):
    """A clip red for 1 s then green for 1 s, looped over a 3 s span: green before the seam, red again after it."""
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True, overrun="loop")
    _ff("-f", "lavfi", "-i", "color=c=red:s=640x360:r=30:d=1", "-f", "lavfi", "-i", "color=c=green:s=640x360:r=30:d=1",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", take / "screen-map.mp4")  # fmt: skip
    out = _run(tmp_path, take)
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    fr = _frames(out / "out" / "master.mp4")
    f0 = sp["f0"]
    g = fr[f0 + 45].reshape(-1, 3).mean(0)  # 1.5 s in: the green half
    r = fr[f0 + 70].reshape(-1, 3).mean(0)  # 2.33 s in: past the 0.2 s seam crossfade, red again
    assert g[1] > 100 and g[0] < 60, g
    assert r[0] > 200 and r[1] < 60, r


@ffmpeg_only
def test_slow_overrun_stretches_the_clip_over_the_span_with_no_hold(tmp_path):
    """A clip red for 1 s then green for 1 s, slowed over a 3 s span (2/3 speed): red to 1.5 s, green after."""
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True, overrun="slow")
    _ff("-f", "lavfi", "-i", "color=c=red:s=640x360:r=30:d=1", "-f", "lavfi", "-i", "color=c=green:s=640x360:r=30:d=1",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", take / "screen-map.mp4")  # fmt: skip
    out = _run(tmp_path, take)
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    assert abs(sp["speed"] - 60 / 90) < 1e-6 and sp["overrun_frames"] == 0
    fr = _frames(out / "out" / "master.mp4")
    f0 = sp["f0"]
    r = fr[f0 + 35].reshape(-1, 3).mean(0)  # 1.17 s in: clip 0.78 s, red
    g = fr[f0 + 80].reshape(-1, 3).mean(0)  # 2.67 s in: clip 1.78 s, green (not held on a frozen frame early)
    assert r[0] > 200 and r[1] < 60, r
    assert g[1] > 100 and g[0] < 60, g


@ffmpeg_only
def test_a_data_insert_eases_in_over_its_transition(tmp_path):
    """kind = data: a smoothstep fade (overlay fade.ease = smooth). A quarter of the way in, the B-roll shows less
    than a linear fade would (smoothstep(0.25) = 0.156); halfway it is an even mix."""
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, extra="transition_s = 0.9\nmin_read_s = 3.0")
    p = tmp_path / "br.toml"
    p.write_text(p.read_text().replace('kind = "footage"', 'kind = "data"'))
    out = _run(tmp_path, take)
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    ov = read_artifact(out / "work" / "overlays" / "broll.json", "overlays")
    fd = ov["overlays"][0]["fade"]
    assert fd["ease"] == "smooth" and abs(fd["in"] - 0.9) < 1e-9
    fr = _frames(out / "out" / "master.mp4")
    f0 = sp["f0"]
    q = fr[f0 + 7][20:-20, 20:-20].reshape(-1, 3).mean(0)  # t = 7/27 of the fade
    x = 7 / 27
    want = 3 * x * x - 2 * x**3
    assert abs(q[0] / 255 - want) < 0.08, (q, want)
    assert q[0] / 255 < x - 0.05  # below the straight line


@ffmpeg_only
def test_broll_off_keeps_every_key_and_writes_no_overlay(tmp_path):
    from rushes.pipeline import Ctx, load_stages
    from rushes.profiles import load

    take = _take(tmp_path, short=True)
    out = _run(tmp_path, take, "broll.enabled=false")
    assert not (out / "work" / "overlays" / "broll.json").exists()
    assert not (out / "work" / "broll").exists()
    prof = load(str(tmp_path / "br.toml"), hardware="cpu")
    prof.values["broll.enabled"] = False
    ctx = Ctx(take=take, outdir=out, profile=prof)
    st = load_stages()
    from rushes.stages.broll import broll_input

    assert broll_input(ctx) == []  # moves, bokeh, camoverlay and render key on broll.json only when it places a span
    for name in ("moves", "bokeh", "camoverlay", "render"):
        assert ctx.w("broll.json") not in st[name].input_paths(ctx)


@ffmpeg_only
def test_camoverlay_draws_the_aroll_in_its_card_over_a_screen_cam_span(tmp_path, monkeypatch):
    from rushes.artifacts import read_artifact

    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    take = _take(tmp_path, short=True, layout="screen+cam", extra="")
    out = _run(tmp_path, take, "camoverlay.enabled=true", "camoverlay.style=rounded")
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    co = read_artifact(out / "work" / "camoverlay.json", "camoverlay")
    assert co["source"] == "broll" and len(co["overlays"]) == 1
    ov = co["overlays"][0]
    ovs = read_artifact(out / "work" / "overlays" / "camoverlay.json", "overlays")["overlays"]
    assert ovs[0]["z"] > read_artifact(out / "work" / "overlays" / "broll.json", "overlays")["overlays"][0]["z"]
    bov = read_artifact(out / "work" / "overlays" / "broll.json", "overlays")["overlays"][0]
    # the card never shares a frame with the large speaker: it waits for the B-roll to cover the picture (the end of
    # the fade in) and is gone before the fade out starts, popping on its own curve in between
    head, tail = round(bov["fade"]["in"] * 30), round(bov["fade"]["out"] * 30)
    assert ov["broll"] == sp["id"] and ov["frames"] == sp["f1"] - sp["f0"] - head - tail
    assert ovs[0]["broll"] == bov["id"] and "fade" not in ovs[0] and ovs[0]["pop"]["in"] > 0 and ovs[0]["pop"]["out"] > 0
    assert ovs[0]["out0"] == pytest.approx((sp["f0"] + head) / 30) and ovs[0]["out1"] == pytest.approx((sp["f1"] - tail) / 30)
    from rushes.stages.qa import broll_overlay_fade_gate, overlay_alpha

    assert broll_overlay_fade_gate([bov, ovs[0]], 30.0)[0] == {"broll_overlays_fade": True}
    for f in [*range(sp["f0"], sp["f0"] + head), *range(sp["f1"] - tail, sp["f1"])]:  # both dissolves
        assert overlay_alpha(ovs[0], f / 30) == 0.0, f
    fr = _frames(out / "out" / "master.mp4")
    mid = (sp["f0"] + sp["f1"]) // 2
    x, y, w, h = ov["box_px"][0] + ov["overlay_px"][0], ov["box_px"][1] + ov["overlay_px"][1], *ov["overlay_px"][2:]
    card = fr[mid, y + h // 4 : y + 3 * h // 4, x + w // 4 : x + 3 * w // 4].reshape(-1, 3).mean(0)
    assert card[2] > 200 and card[0] < 50, card  # the blue A-roll inside the card
    assert _is("red", fr[mid][:, : W_ // 2]) or fr[mid, 10:60, 10:100].reshape(-1, 3).mean(0)[0] > 200  # the B-roll round it
    assert _is("blue", fr[sp["f0"] - 1]) and _is("blue", fr[sp["f1"]])  # no card outside the span (full-frame A-roll)


@ffmpeg_only
def test_no_card_over_text_the_broll_shows_in_both_corners(tmp_path, monkeypatch):
    """#694: the B-roll's own text (a legend, a label) where either card would sit: no card over that span."""
    from rushes.artifacts import read_artifact
    from rushes.stages import camoverlay as CO

    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    legends = [(0.02, 0.55, 0.3, 0.4), (0.68, 0.55, 0.3, 0.4)]
    monkeypatch.setattr(CO, "_card_text", lambda bspans, top: ({str(b["id"]): legends for b in bspans}, "tesseract"))
    out = _run(
        tmp_path,
        _take(tmp_path, short=True, layout="screen+cam", extra=""),
        "camoverlay.enabled=true",
        "camoverlay.style=rounded",
    )
    co = read_artifact(out / "work" / "camoverlay.json", "camoverlay")
    assert co["overlays"] == [] and co["text_probe"] == "tesseract"
    assert [p["skipped"] for p in co["pieces"].values()] == ["the card would cover text in the B-roll (a legend or a label)"]


@ffmpeg_only
def test_no_card_over_the_marked_line_of_a_page(tmp_path, monkeypatch):
    """#1102: the speaker never stands on the line of a page the viewer is asked to read."""
    from rushes.artifacts import read_artifact
    from rushes.stages import camoverlay as CO

    real = CO.load_spans
    page = {"page": {"line": [0.02, 0.6, 0.96, 0.3]}}
    monkeypatch.setattr(CO, "load_spans", lambda ctx: [{**b, "picture": {**(b.get("picture") or {}), **page}} for b in real(ctx)])
    monkeypatch.setattr(CO, "_card_text", lambda bspans, top: ({}, "none"))
    out = _run(
        tmp_path,
        _take(tmp_path, short=True, layout="screen+cam", extra=""),
        "camoverlay.enabled=true",
        "camoverlay.style=rounded",
    )
    assert read_artifact(out / "work" / "camoverlay.json", "camoverlay")["overlays"] == []


@ffmpeg_only
def test_layout_screen_draws_no_card(tmp_path):
    from rushes.artifacts import read_artifact

    out = _run(tmp_path, _take(tmp_path, short=True, layout="screen"), "camoverlay.enabled=true")
    co = read_artifact(out / "work" / "camoverlay.json", "camoverlay")
    assert co["overlays"] == [] and "camera rush" in co["reason"]


@ffmpeg_only
def test_review_pack_lists_the_span_and_a_reject_vetoes_exactly_it(plain_run, monkeypatch):
    import json

    from rushes import feedback as fb
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx, _input_fps, load_stages
    from rushes.profiles import load
    from rushes.review_pack import build
    from rushes.stages.broll import broll

    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
    take, out, tmp_path = plain_run.take, plain_run.out, plain_run.base
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    p = build(out, tmp_path / "pack")
    assert [e["id"] for e in p["broll"]] == [sp["id"]] and p["counts"]["broll"] == 1
    assert not any(e.get("owner") == "broll" for e in p["overlays"])  # listed once, as broll:, never as overlay:
    e = p["broll"][0]
    doc = {"schema": "rushes.feedback/1", "decisions": [{"id": e["id"], "action": "reject", "rev": e["rev"]}]}
    r = fb.apply(p, doc, {}, graphics_anchors={})
    assert r["edits"]["broll"] == [{"insert": "map", "t": round(sp["src"], 3), "hide": True}]
    assert fb.apply(p, doc, r["edits"], graphics_anchors={})["edits"] == r["edits"]  # idempotent
    errs = fb.check_entry({"id": e["id"], "action": "change", "params": {}}, fb._index(p))
    assert errs and "it takes hold, time" in " ".join(errs)  # a span's length and start, never params (#453)

    ctx = Ctx(take=take, outdir=out, profile=load(str(tmp_path / "br.toml"), hardware="cpu"))
    st = load_stages()
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": []}))
    before = {n: _input_fps(ctx, st[n].input_paths(ctx), n) for n in ("cut", "broll", "graphics")}
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [], **r["edits"]}))
    after = {n: _input_fps(ctx, st[n].input_paths(ctx), n) for n in ("cut", "broll", "graphics")}
    assert after["broll"] != before["broll"] and after["cut"] == before["cut"] and after["graphics"] == before["graphics"]
    ctx.stage = "broll"
    broll(ctx)
    doc2 = read_artifact(out / "work" / "broll.json", "broll")
    assert doc2["spans"] == [] and any(d["reason"].startswith(f"vetoed in review ({sp['id']})") for d in doc2["dropped"])


@ffmpeg_only
def test_captions_stage_passes_the_opaque_span_as_hidden(plain_run, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import captions as cap

    take, out, tmp_path = plain_run.take, plain_run.out, plain_run.base
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    seen = {}
    real = cap.faces_in_output

    def spy(*a, **k):  # noqa: ANN002, ANN003, ANN202
        seen.update(k)
        return real(*a, **k)

    monkeypatch.setattr(cap, "faces_in_output", spy)
    ctx = Ctx(take=take, outdir=out, profile=load(str(tmp_path / "br.toml"), hardware="cpu"))
    ctx.stage = "captions"
    cap.captions(ctx)
    ((a, b),) = seen["hidden"]
    from rushes.broll import opaque_frames

    fa, fb = opaque_frames(sp, 30.0)  # the shared frame-exact rule: frame fb - 1 sits at out1 - fade, still opaque
    assert abs(a - fa / 30.0) < 1e-6 and abs(b - fb / 30.0) < 1e-6
    assert abs(a - (sp["out0"] + sp["fade"]) - 2 / 30.0) < 1e-6 and abs(b - (sp["out1"] - sp["fade"]) - 1 / 30.0) < 1e-6


def _pillarboxed_still(path: Path) -> None:
    """A still red picture 160 px wide centred on black at 640x360: a pillarbox, and nothing moves."""
    _ff("-f", "lavfi", "-i", "color=c=red:s=160x360:r=30:d=2", "-vf", "pad=640:360:240:0:black", "-c:v", "libx264",
        "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)  # fmt: skip


def _broll_qa(tmp_path: Path, out: Path, take: Path):  # noqa: ANN202
    from rushes.media import probe
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.qa import QARun, broll_picture_gate

    prof = load(str(tmp_path / "br.toml"), hardware="cpu")
    prof.values.update({"broll.max_static_s": 2.0, "broll.fit": "auto"})
    master = out / "out" / "master.mp4"
    r = QARun(ctx=Ctx(take=take, outdir=out, profile=prof), Q={}, master=master, probe=probe(master))
    broll_picture_gate(r)
    return r


@ffmpeg_only
def test_a_pillarboxed_still_insert_fills_the_frame_and_pushes_in(tmp_path):
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True)
    _pillarboxed_still(take / "screen-map.mp4")
    out = _run(tmp_path, take)
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    pic = sp["picture"]
    assert pic["bars"]["left"] == pytest.approx(0.375, abs=0.01) and pic["fit"] == "blur" and pic["still"]
    assert pic["fill"]["mode"] == "solid"
    assert pic["push"] == [1.0, 1.06]
    fr = _frames(out / "out" / "master.mp4")
    lead = int(read_artifact(out / "out" / "master.json", "master").get("intro_frames") or 0)
    mid = fr[sp["f0"] + lead + 45]
    assert mid[:, :12].reshape(-1, 3).mean(0)[0] > 230  # the red picture continues to the left edge
    r = _broll_qa(tmp_path, out, take)
    assert r.gates == {"broll_no_flash": True, "broll_no_bars": True, "broll_not_static": True}, r.info


@ffmpeg_only
def test_qa_fails_a_contained_pillarbox_held_still(tmp_path):
    """The reviewed render: a still globe pillarboxed on black for 3.5 s. Rendered with the old look (fit = contain,
    no push-in), the master fails both gates once broll.fit is back to auto."""
    take = _take(tmp_path, short=True)
    _pillarboxed_still(take / "screen-map.mp4")
    out = _run(tmp_path, take, "broll.fit=contain", "broll.push_in=1.0")
    r = _broll_qa(tmp_path, out, take)
    assert r.gates == {"broll_no_flash": True, "broll_no_bars": False, "broll_not_static": False}, r.info
    # a one-line caption reaches into the bars, but at most 68 % of the width: 16 % always stays dark on each side
    assert r.info["broll_picture"]["spans"][0]["bars"]["left"] >= 0.16


@ffmpeg_only
def test_master_flash_gate_checks_both_sides_of_borders_with_intro(tmp_path):
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.qa import QARun, broll_picture_gate

    master = tmp_path / "master.mp4"
    # Three isolated flashes and a lasting cut. The master has five extra frames before the edit.
    _ff(
        "-f",
        "lavfi",
        "-i",
        "color=black:s=160x90:r=30:d=2",
        "-vf",
        "negate=enable='eq(n,14)+eq(n,25)+eq(n,36)+gte(n,45)'",
        "-c:v",
        "libx264",
        master,
    )
    ctx = Ctx(take=tmp_path, outdir=tmp_path, profile=load("talking-head", hardware="cpu"))
    r = QARun(ctx, {}, master, {})
    r._arts = {
        "work/edl.json": {"out_fps": 30, "pieces": [{"f0": 0}, {"f0": 10}]},
        "out/master.json": {"intro_frames": 5},
        "work/broll.json": {"spans": [{"f0": 5, "f1": 50}]},
    }
    broll_picture_gate(r)
    assert not r.gates["broll_no_flash"]
    assert r.info["broll_flash_frames"] == [14, 25, 36]


@ffmpeg_only
def test_material_style_carries_the_aroll_shape_into_the_insert(tmp_path):
    """transitions.style = material (rushes#297): a yellow panel on the A-roll (left) and one in the insert (right).
    The insert enters with its panel on the A-roll panel and moves it to its own place; the overlay fade is baked into
    the clip's alpha, and broll.json records both matched seams."""
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True)
    _ff("-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30:d=5,drawbox=x=40:y=60:w=60:h=44:color=yellow:t=fill",
        "-f", "lavfi", "-i", "sine=frequency=300:duration=5", "-shortest", "-c:v", "libx264", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p", "-c:a", "aac", take / "cam.mp4")  # fmt: skip
    _ff("-f", "lavfi", "-i", "color=c=0x202040:s=640x360:r=30:d=2,drawbox=x=400:y=150:w=120:h=88:color=yellow:t=fill",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", take / "screen-map.mp4")  # fmt: skip
    out = _run(tmp_path, take, "transitions.style=material")
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    assert set(sp["seams"]) == {"in", "out"} and sp["seams"]["in"]["frames"] == 12
    assert sp["fade_in"] == pytest.approx(12 / 30)
    ov = read_artifact(out / "work" / "overlays" / "broll.json", "overlays")["overlays"][0]
    assert not (ov.get("fade") or {}).get("in")  # the clip carries the entrance in its alpha
    fr = _frames(out / "out" / "master.mp4")
    lead = int(read_artifact(out / "out" / "master.json", "master").get("intro_frames") or 0)
    f0 = sp["f0"] + lead

    def yellow(f: np.ndarray, x: int, y: int) -> bool:
        r, g, b = f[y - 2 : y + 3, x - 2 : x + 3].reshape(-1, 3).mean(0)
        return r > 170 and g > 170 and b < 110

    assert yellow(fr[f0 - 1], 70, 82) and not yellow(fr[f0 - 1], 230, 97)  # the A-roll panel before the seam
    assert yellow(fr[f0 + 6], 150, 90)  # halfway: the insert's panel is between the two places, fully opaque
    assert not yellow(fr[f0 + 6], 70, 82)
    assert yellow(fr[f0 + 20], 230, 97) and not yellow(fr[f0 + 20], 150, 90)  # at rest in its own place


def _disc(path: Path, background: int, width: int = 180, height: int = 180, radius: int = 70) -> None:
    from .conftest import atomic_ffmpeg

    y, x = np.ogrid[:height, :width]
    rgb = np.full((height, width, 3), background, np.uint8)
    rgb[(x - width / 2) ** 2 + (y - height / 2) ** 2 < radius**2] = (255, 126, 24)
    atomic_ffmpeg(
        path,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        "30",
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        input=rgb.tobytes() * 60,
    )


@ffmpeg_only
@pytest.mark.parametrize("background,width,radius", [(0, 180, 70), (255, 180, 70), (0, 320, 86)])
def test_disc_continues_its_background_after_any_bar_crop(tmp_path, background, width, radius):
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True)
    _disc(take / "screen-map.mp4", background, width, radius=radius)
    out = _run(tmp_path, take, "picture.fit=blur")
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    pic = sp["picture"]
    assert bool(pic["box"]) == (width == 320)
    assert pic["fill"]["mode"] == "solid", pic
    assert pic["fill"]["reason"]
    frame = _frames(Path(sp["clip"]))[0]
    assert abs(frame[:, :65] - background).max() < 5
    assert frame[90, 160, 0] > 240
    # Check both joins away from the disc itself when the bar crop touches its rim.
    edge = 74 if width == 320 else 70
    for x in (edge, -edge):
        assert abs(frame[:30, x - 1] - frame[:30, x]).max() < 5
    assert _broll_qa(tmp_path, out, take).gates["broll_no_bars"]


@ffmpeg_only
@pytest.mark.parametrize(
    "size,source,reason,edge",
    [
        (
            "180x180",
            "testsrc2=s=180x180:r=30,noise=alls=35:all_seed=42,trim=end_frame=1,tpad=stop_mode=clone:stop=59",
            "textured border",
            70,
        ),
        ("100x180", "color=red:s=100x180:r=30:d=2,drawbox=x=50:w=50:h=ih:c=blue:t=fill", "opposite borders differ", 110),
        (
            "180x180",
            "color=red:s=180x180:r=30:d=2,drawbox=w=iw:h=ih:c=blue:t=fill:enable='gte(t,1)'",
            "border changes over time",
            70,
        ),
        ("320x100", "testsrc2=s=320x100:r=30:d=2", "textured border", 40),
    ],
)
def test_blur_softens_only_the_exposed_edges(tmp_path, size, source, reason, edge):
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True)
    path = take / "screen-map.mp4"
    _ff("-f", "lavfi", "-i", source, "-c:v", "libx264", "-pix_fmt", "yuv420p", path)
    out = _run(tmp_path, take, "picture.fit=blur", "broll.push_in=1.0")
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    fill = sp["picture"]["fill"]
    assert fill["mode"] == "blur" and fill["reason"] == reason, fill
    frames = _frames(Path(sp["clip"]))
    if size == "320x100":
        frames = frames.swapaxes(1, 2)
    for x in (edge, -edge):
        assert abs(frames[:, :, x] - frames[:, :, x - 1]).mean() < 4
    if "changes" in reason:
        # On a uniform red frame the backdrop should be dimmer and less saturated.
        bg, fg = frames[0, 90, 10], frames[0, 90, 160]
        assert bg.mean() < fg.mean() and np.ptp(bg) < np.ptp(fg)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", path, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    w, h = map(int, size.split("x"))
    original = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
    if size == "320x100":
        original = original.swapaxes(0, 1)
    assert abs(frames[0, :, edge + 8 : -edge - 8] - original[:, 8:-8]).mean() < 2


@ffmpeg_only
def test_spans_of_one_insert_with_different_pictures_get_their_own_fill_analysis(tmp_path):
    """Two windows of one clip show different pictures (a narrow and a wider pillarbox): each span's fill is measured
    on its own crop box and axis, not copied from the first span of that insert."""
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, playback="continue")
    prof = tmp_path / "br.toml"
    prof.write_text(prof.read_text().replace('phrases = ["warming"]', 'phrases = ["warming", "w17"]'))
    path = take / "screen-map.mp4"
    narrow = "color=c=red:s=160x360:r=30:d=3,pad=640:360:240:0:black"
    wide = "color=c=blue:s=360x360:r=30:d=3,pad=640:360:140:0:black"
    _ff("-f", "lavfi", "-i", narrow, "-f", "lavfi", "-i", wide, "-filter_complex", "[0][1]concat=n=2:v=1:a=0", "-c:v", "libx264",
        "-preset", "ultrafast", "-pix_fmt", "yuv420p", path)  # fmt: skip
    out = _run(tmp_path, take, "picture.fit=blur", "broll.merge_gap_s=0", "broll.min_gap_s=0")
    spans = read_artifact(out / "work" / "broll.json", "broll")["spans"]
    assert len(spans) == 2
    boxes = [sp["picture"]["box"] for sp in spans]
    assert boxes[0][2] == pytest.approx(0.25, abs=0.01) and boxes[1][2] == pytest.approx(0.5625, abs=0.01)
    for sp in spans:
        _x, _y, bw, _h = sp["picture"]["box"]
        ratio = (640 * bw * H_) / (360 * W_)
        assert sp["picture"]["fill"]["share"] == pytest.approx((1 - min(ratio, 1 / ratio)) / 2, abs=0.01)


@ffmpeg_only
def test_house_slide_into_broll_overrides_global_cut(tmp_path):
    from rushes.artifacts import read_artifact

    take = _take(tmp_path, short=True, extra='[transitions]\nstyle = "cut"\nbroll_in = { style = "slide", duration_s = 0.2 }')
    out = _run(tmp_path, take)
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    assert sp["fade_in"] == 0.2 and sp["fade_out"] == 0
    fr = _frames(out / "out" / "master.mp4")
    mid = fr[sp["f0"] + 3]
    assert _is("blue", mid[:, :80]) and _is("red", mid[:, -80:])
    assert _is("red", fr[sp["f1"] - 1])


@ffmpeg_only
def test_unmatched_material_cuts_without_fading(tmp_path):
    from rushes.artifacts import read_artifact

    out = _run(tmp_path, _take(tmp_path, short=True), "transitions.style=material")
    sp = read_artifact(out / "work" / "broll.json", "broll")["spans"][0]
    assert not sp.get("seams")
    assert sp["fade_in"] == sp["fade_out"] == sp["fade"] == 0
    frames = _frames(out / "out" / "master.mp4")
    for edge in (sp["f0"], sp["f1"] - 1):
        assert _is("red", frames[edge])
