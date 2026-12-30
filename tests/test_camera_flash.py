"""A short flash of damage in a separate camera file (#705): whatever shows the camera shows the last good picture there.
The camera is a bright picture that is black for a few frames; no output frame that shows it may be dark."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from rushes import holds
from rushes.artifacts import read_artifact, write_artifact
from rushes.render.fastpath import piece_starts
from rushes.stages.cut import hold_camera_flashes
from rushes.timeline import Piece, from_dicts, load_pieces, video_offset_s

from .conftest import has_ffmpeg
from .test_camoverlay import _run, _stage_ctx
from .test_layout_stage import _ctx as _layout_ctx
from .test_layout_stage import _run_layout
from .test_shorts import _run_shorts, _screen_cam_ctx

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
FLASHES = [(20, 24), (75, 80), (118, 121)]  # in a first piece, at the start of a second one, near the end


def _damage(ctx, flashes=FLASHES, fps=30.0) -> list[dict]:
    """Blacks out these frames of the camera file, says so in the analysis, and lets the cut hold the picture there."""
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    cam = Path(ing["cam"])
    whole = cam.with_name("whole" + cam.suffix)
    shutil.move(cam, whole)
    dark = "+".join(f"between(n,{a},{b - 1})" for a, b in flashes)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(whole), "-vf", f"lutyuv=y=16:u=128:v=128:enable='{dark}'", "-pix_fmt",
         "yuv420p", "-c:v", "libx264", "-qp", "8", "-preset", "ultrafast", str(cam)],
        check=True,
    )  # fmt: skip
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    off = video_offset_s(ing, "cam")
    analysis["rushes"].setdefault("cam", {})["damaged"] = [
        {"t0": a / fps - off, "t1": b / fps - off, "frame": a, "frames": b - a, "fps": fps, "kinds": ["black"]}
        for a, b in flashes
    ]
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    assert hold_camera_flashes(ctx, edl["pieces"], fps, off) == []
    assert any(p.get("cam_hold") for p in edl["pieces"]) and not any(p.get("hold") for p in edl["pieces"])
    write_artifact(ctx.w("edl.json"), "edl", edl)
    return edl["pieces"]


def _white_camera(ctx) -> None:
    cam = read_artifact(ctx.w("ingest.json"), "ingest")["cam"]
    seconds = read_artifact(ctx.w("ingest.json"), "ingest")["duration"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0xD0D0D0:s=320x180:r=30:d={seconds}", "-pix_fmt", "yuv420p",
         "-c:v", "libx264", "-preset", "ultrafast", cam],
        check=True,
    )  # fmt: skip


def _luma(path, x=0.5, y=0.5) -> np.ndarray:
    """The brightness of one spot in every frame of a video (behind an alpha channel: of the picture itself)."""
    vf = f"crop=16:16:iw*{x}-8:ih*{y}-8,format=gray"
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-vf", vf, "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 256).mean(axis=1)


@pytest.mark.parametrize("fast", [True, False], ids=["one pass", "in windows"])
def test_the_corner_picture(ctx_factory, tmp_path, fast):
    from rushes.media import probe
    from rushes.pipeline import load_stages
    from rushes.stages import render as R

    ctx, _ = _stage_ctx(ctx_factory, tmp_path, **{"camoverlay.enabled": False, "captions.burn": False, "render.engine": "auto"})
    _white_camera(ctx)
    pieces = _damage(ctx)
    pip = {"corner": "bottom-right", "size": 0.25, "margin": 0.03, "offset": 0.0}
    plan = {"layout": "pip", "fit": "pad", "pre": [], "width": 320, "height": 180, "pip": pip, "plugins_skipped": []}
    ing, edl = read_artifact(ctx.w("ingest.json"), "ingest"), read_artifact(ctx.w("edl.json"), "edl")
    n = pieces[-1]["f1"]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=d={n / 30}:r=48000", str(ctx.w("mix.wav"))], check=True
    )
    assert load_stages()["render"]
    colour = R.output_colour(R.video_stream(probe(ing["main"])))
    if fast:
        R.fast_path(ctx, ing, edl, plan, None, colour)
    else:
        R.window_path(ctx, ing, edl, plan, None, None, colour)
    seen = _luma(ctx.o("master.mp4"), 0.85, 0.85)
    assert len(seen) == n and seen.min() > 180, np.flatnonzero(seen <= 180)


@pytest.mark.parametrize("style", ["rounded", "cutout"])
def test_the_card_in_the_corner(ctx_factory, tmp_path, style):
    from rushes.engines.matte import write_alpha

    ctx, edl = _stage_ctx(ctx_factory, tmp_path, style=style, **{"camoverlay.morph_s": 0.0})
    _white_camera(ctx)
    pieces = _damage(ctx)
    if style == "cutout":  # nobody is found in a black picture: the outline there has to be the still's as well
        ctx.w("matte").mkdir(parents=True)
        recs = {}
        for k, p in enumerate(pieces):
            n, first = p["f1"] - p["f0"], round(p["src0"] * 30)
            dark = {f - first for a, b in FLASHES for f in range(a, b)}
            write_alpha(ctx.w("matte") / f"{k:04d}.mkv", [np.full((180, 320), float(j not in dark), np.float32) for j in range(n)],
                        (320, 180), 30.0)  # fmt: skip
            recs[f"{k:04d}"] = {"engine": "matte/fake", "backend": "cpu", "fps": 30.0, "frames": n, "src": [0, n], "stability": 0.0,
                                "area": 1.0}  # fmt: skip
        doc = {"rush": "cam.mp4", "role": "cam", "engine": "matte/fake", "reason": None, "face_track": True, "pieces": recs}
        write_artifact(ctx.w("matte.json"), "matte", doc)
    out = _run(ctx)
    assert {o["style"] for o in out["overlays"]} == {style}
    for o in out["overlays"]:
        assert _luma(o["clip"]).min() > 180
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", o["clip"], "-vf", "alphaextract,crop=16:16,format=gray", "-f", "rawvideo", "-"],
                             capture_output=True, check=True).stdout  # fmt: skip
        assert np.frombuffer(raw, np.uint8).reshape(-1, 256).mean(axis=1).min() > 200  # and it is there all the time


def test_the_camera_full_frame_and_the_change_to_it(ctx_factory, tmp_path):
    from rushes.stages.camoverlay import _morphs

    ctx, _ = _layout_ctx(ctx_factory, tmp_path)
    _white_camera(ctx)
    doc = _run_layout(ctx)
    beats = [tuple(a["body"]) for a in doc["appearances"]]
    flashes = [(a + 10, a + 14) for a, _ in beats] + [(b - 3, b + 1) for _, b in beats]  # inside, and across the end
    _damage(ctx, sorted(flashes))
    doc = _run_layout(ctx)
    assert [tuple(a["body"]) for a in doc["appearances"]] == beats
    for a in doc["appearances"]:
        seen = _luma(a["clip"])
        assert len(seen) == a["body"][1] - a["body"][0] and seen.min() > 180
    f0 = beats[0][0]
    beat = {"id": "b", "f0": f0, "f1": f0 + 60, "transition_frames": [20, 0], "transition": "camoverlay"}
    lay = {"cam_size": [320, 180], "crop": [0, 0, 320, 180]}
    card = {f0: {"style": "rounded", "crop": [0, 0, 320, 180], "rect": [0, 0, 640, 360], "shadow": False}}
    (m,) = _morphs(ctx, [beat], lay, card, {}, load_pieces(ctx, "cam"), 30.0, (640, 360), ctx.w("camoverlay"))
    assert m["f1"] - m["f0"] == 20 and _luma(m["clip"]).min() > 180


def test_a_short_of_the_camera(tmp_path):
    ctx = _screen_cam_ctx(tmp_path)
    _damage(ctx, [(60, 65), (230, 233)])
    it = _run_shorts(ctx)[0]
    assert it["base"] == "cam"
    plain = _luma(it["file"], 0.2, 0.2)
    assert plain.min() > np.median(plain) - 6


def test_a_private_part_of_the_still_stays_hidden_in_the_corner_and_in_a_short():
    """The box ends where the damage starts, and the still is the last frame before it: hidden for as long as it shows."""
    from rushes.redact import to_output_windows

    pieces = [Piece("main", 1.0, 2.0, 0.0, 1.0, 0, 30, cam_hold=((10, 14),))]
    assert to_output_windows(pieces, 0.0, 40 / 30, 30.0, "cam") == [(0.0, pytest.approx(14 / 30, abs=1e-6))]
    # the main file runs on: up to the box's end and one frame more
    assert to_output_windows(pieces, 0.0, 40 / 30, 30.0) == [(0.0, pytest.approx(11 / 30, abs=1e-6))]


@pytest.mark.parametrize("rush", ["cam", "main"])
def test_the_scan_writes_the_box_for_the_whole_still(ctx_factory, tmp_path, rush):
    import json

    from rushes.stages.scan import build_redactions

    ctx, _ = _stage_ctx(ctx_factory, tmp_path)
    _damage(ctx, [(20, 24)])
    box = {"rush": rush, "t0": 0.0, "t1": 20 / 30, "x": 0.2, "y": 0.2, "w": 0.6, "h": 0.6}
    (ctx.take / "edits.json").write_text(json.dumps({"redact": [box]}), encoding="utf-8")
    ctx.stage = "scan"
    (got,) = build_redactions(ctx, read_artifact(ctx.w("edl.json"), "edl"), [], False)
    assert got["t1"] == pytest.approx((24 if rush == "cam" else 21) / 30, abs=1e-5)  # the still, or one frame more


def test_a_redaction_on_the_still_stays_on_it():
    """A still of a frame with something private in it hides it for as long as the still is shown."""
    from rushes import redact

    src = {"path": "cam.mp4", "f0": 100, "frames": 30}
    before, still, after = holds.held_sources(src, [(10, 14)], 0, 30)
    assert [(r["f0"], r["frames"], r.get("hold", False)) for r in (before, still, after)] == [
        (100, 10, False),
        (109, 4, True),
        (114, 16, False),
    ]
    box = {"rush": "cam", "t0": 0.0, "t1": 10 / 30, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}  # it ends where the damage starts
    for run in (before, still, after):
        redact.camera_source(run, [box], run["f0"] - 100, 30.0, (320, 180))
    assert "between(n,0,9)" in redact.camera_filters(before, "a")
    assert "between(n,-9,0)" in redact.camera_filters(still, "a") and "blurs" not in after


def test_a_run_of_a_piece_reads_its_still_where_the_cut_out_has_one():
    src = {"path": "c", "f0": 50, "frames": 10, "alpha": "a", "alpha_f0": 5, "dissolve": True}
    runs = holds.held_sources(src, [(18, 22)], 20, 60)  # it starts in the middle of the held stretch: the first good frame after
    assert [(r["f0"], r["alpha_f0"], r["frames"], bool(r.get("hold"))) for r in runs] == [(52, 7, 2, True), (52, 7, 8, False)]
    assert [bool(r.get("dissolve")) for r in runs] == [True, False]
    (all_bad,) = holds.held_sources({"f0": 50, "frames": 2}, [(18, 24)], 20, 60)
    assert (all_bad["f0"], all_bad["frames"], all_bad["hold"]) == (47, 2, True)  # frame 17 of the piece
    assert holds.held_sources(src, [(40, 44)], 20, 60) == [src]


def test_each_rush_has_its_own_holds():
    p = Piece("main", 1.0, 2.0, 0.0, 1.0, 0, 30, ((10, 30),), cam_hold=((2, 4),))
    assert piece_starts([p], 30.0) == [(30, 10, False), (39, 20, True)]
    assert piece_starts([p], 30.0, role="cam") == [(30, 2, False), (31, 2, True), (34, 26, False)]
    row = {"src0": 1.0, "src1": 2.0, "out0": 0.0, "out1": 1.0, "f0": 0, "f1": 30, "cam_hold": [[2, 4]]}
    assert from_dicts([row])[0].held("cam") == ((2, 4),) and from_dicts([row])[0].held("main") == ()
