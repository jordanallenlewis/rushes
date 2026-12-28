"""qa v0.2: picture-layer gates through the stages' own gate functions, overlay gates, VMAF when available, the
bumper-aware audio offset, the engines/plugins/licences block, and the `rushes review` pack."""

import importlib
import json
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import write_artifact

from .conftest import SAMPLE_ARGS, has_ffmpeg

QA_KEYS = {"qa.matte_stability": 0.01, "qa.matte_min_area": 0.02, "qa.overlay_margin": 0.02, "qa.min_vmaf": 90.0}


def test_interior_alpha_gate_rejects_dips_and_accepts_clean_synthetic_alpha():
    from rushes.stages.qa import _alpha_health_result, _alpha_health_rows

    clean = np.zeros((180, 240), np.float32)
    clean[15:170, 30:210] = 1.0
    damaged = clean.copy()
    damaged[70:74, 55:185] = 0.45
    good_rows = _alpha_health_rows("clean.mkv", iter([clean] * 4), 4)
    bad_rows = _alpha_health_rows("damaged.mkv", iter([damaged] * 4), 4)
    assert _alpha_health_result(good_rows, "matte_interior_dips")[0] is True
    ok, info = _alpha_health_result(bad_rows, "matte_interior_dips")
    assert ok is False
    assert info["worst"]["dip_pixels"] == 520
    assert "dip_fraction" in info["message"] and "520 pixels" in info["message"]


@pytest.mark.parametrize(("role", "picture"), [("cam", "skin/cam/gap.mkv"), ("main", "skin/gap.mkv")])
def test_interior_alpha_gate_uses_matching_picture_evidence_for_a_real_gap(ctx_factory, monkeypatch, role, picture):
    from rushes.engines import matte
    from rushes.stages import qa

    alpha = np.zeros((180, 240), np.float32)
    alpha[15:170, 25:215] = 1.0
    alpha[70:120, 95:145] = 0.65
    alpha[80:110, 105:135] = 0.1
    shirt = np.full((180, 240, 3), [105, 65, 45], np.uint8)
    camera = shirt.copy()
    camera[70:120, 95:145] = [35, 160, 215]

    ctx = ctx_factory()
    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    r._arts["work/matte.json"] = {"role": role, "pieces": {"gap": {"frames": 1}}}
    for path in (ctx.w("matte/gap.mkv"), ctx.w(picture)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    importlib.import_module("rushes.stages.matte")  # Bind the real reader before QA imports stages under the patch.
    monkeypatch.setattr(matte, "read_alpha", lambda path, **kw: iter([alpha]))
    monkeypatch.setattr(qa, "_alpha_health_pictures", lambda path: iter([camera]))

    qa.interior_alpha_family(r)
    assert r.gates["matte_interior_dips"] is True
    assert r.info["matte_interior_dips"]["worst"]["hole_pixels"] == 2500


def test_cutout_colour_is_recovered_from_premultiplied_frames():
    """Stored premultiplied, a hole in the shirt is darker than the shirt; its own colour is still the shirt's."""
    from rushes.picture.alpha_health import DIP_FRACTION_LIMIT, interior_dips
    from rushes.stages.qa import _overlay_picture

    alpha = np.zeros((180, 240), np.float32)
    alpha[15:170, 25:215] = 1.0
    alpha[70:120, 95:145] = 0.4
    shirt = np.full((180, 240, 3), [105, 65, 45], np.uint8)
    gap = shirt.copy()
    gap[70:120, 95:145] = [35, 160, 215]
    for camera, fault in ((shirt, True), (gap, False)):
        stored = np.rint(camera * alpha[..., None]).astype(np.uint8)
        colour = _overlay_picture(alpha, stored)
        assert np.abs(colour[alpha > 0.1].astype(int) - camera[alpha > 0.1]).max() <= 2
        assert (interior_dips(alpha, colour)["dip_fraction"] > DIP_FRACTION_LIMIT) is fault
    assert _overlay_picture(alpha, shirt) is shirt  # straight colour is used as it is


def test_interior_alpha_treats_an_exterior_connected_limb_gap_as_background():
    from rushes.picture.alpha_health import interior_dips

    alpha = np.zeros((180, 240), np.float32)
    alpha[15:, 25:215] = 1.0
    # A narrow gap opens through the bottom of the frame. Its 0.58 shoulders made alpha > 0.5 look like one filled
    # silhouette, but at the gate's 0.9 contour the 0.35 core is visibly connected to the exterior.
    alpha[70:, 105:135] = 0.58
    alpha[70:, 113:127] = 0.35
    health = interior_dips(alpha)
    assert health["dip_pixels"] == 0


def test_interior_alpha_keeps_enclosed_contours_and_soft_torso_holes_as_dips():
    from rushes.picture.alpha_health import interior_dips

    alpha = np.zeros((180, 240), np.float32)
    alpha[15:175, 25:215] = 1.0
    alpha[55:58, 70:170] = 0.45  # thin enclosed contour
    alpha[95:135, 85:155] = 0.72  # broad enclosed soft hole
    health = interior_dips(alpha)
    assert health["dip_pixels"] == 3100
    assert health["largest_dip_component"] == 2800


def test_blank_frame_and_soft_insert_edge_detectors_use_pixels_not_render_metadata():
    from rushes.stages.qa import flat_frame_indices, soft_edge_metric

    rng = np.random.default_rng(4)
    textured = rng.integers(0, 255, (20, 18, 32), dtype=np.uint8)
    textured[7] = 18
    assert flat_frame_indices(textured) == [7]
    hard = np.zeros((20, 18, 32), np.uint8)
    hard[10:] = 220
    assert soft_edge_metric(hard, 10, 5)["hard"] is True
    soft = np.zeros_like(hard)
    for i in range(5, 15):
        soft[i] = round((i - 5) / 9 * 220)
    soft[15:] = 220
    assert soft_edge_metric(soft, 10, 5)["hard"] is False


def test_emphasis_hold_gate_checks_ocr_and_contrast(ctx_factory, monkeypatch):
    from PIL import Image, ImageDraw

    from rushes.stages import qa

    ctx = ctx_factory(**{"qa.caption_min_contrast": 4.5})
    image = Image.new("RGB", (640, 360), "#777777")
    draw = ImageDraw.Draw(image)
    draw.rectangle((190, 250, 450, 330), fill="#101010")
    draw.rectangle((230, 270, 410, 310), fill="white")  # synthetic high-contrast glyph region
    monkeypatch.setattr(qa, "_screen_sample", lambda *_a, **_k: image)
    monkeypatch.setattr(qa, "caption_ocr_text", lambda _im: ("24/7", "rapidocr"))
    r = qa.QARun(ctx=ctx, Q={"caption_min_contrast": 4.5}, master=Path("master.mp4"), probe={})
    r._arts["work/edl.json"] = {"fps": 30.0, "runtime": 2.0}
    r._arts["out/master.json"] = {"intro_frames": 0}
    captions = {
        "mode": "emphasis",
        "cues": [{"t0": 0.2, "t1": 1.4, "text": "24/7"}],
        "placement": {"cues": [{"box": [190 / 640, 250 / 360, 260 / 640, 80 / 360]}]},
    }
    qa.captions_render_gate(r, captions)
    assert r.gates["captions_render"] is True
    captions["hidden"] = [0]
    captions["cues"].insert(0, {"t0": 0.0, "t1": 0.1, "text": "Hidden"})
    qa.captions_render_gate(r, captions)
    assert r.gates["captions_render"] is True and len(r.info["captions_render"]) == 1
    monkeypatch.setattr(
        qa, "caption_ocr_text", lambda _im: ("12 PM", "rapidocr")
    )  # different text (stray plate marks alone are tolerated)
    qa.captions_render_gate(r, captions)
    assert r.gates["captions_render"] is False


# ------------------------------------------------------------------------------------------------ picture layer


def test_picture_layer_calls_skin_gates_when_present(ctx_factory):
    from rushes.stages.qa import picture_layer_gates

    ctx = ctx_factory(**QA_KEYS)
    ok = {"frames": 10, "face_frames": 10, "change_mean": 0.002, "texture": 1.0, "shimmer": 0.0004, "outside_changed": 0}
    doc = {"rush": "take.mp4", "reason": None, "pieces": {"0000": ok, "0001": ok | {"texture": 0.5}}}
    write_artifact(ctx.w("skin.json"), "skin", doc)
    g, info = picture_layer_gates(ctx, ctx.profile.section("qa"))
    assert g["skin_texture"] is False and g["skin_change_mean"] is True
    assert info["skin"]["failing"] == ["0001"]
    assert not any(k.startswith("matte_") for k in g)  # no matte.json: no matte gates


def test_picture_layer_calls_bokeh_gates_when_present(ctx_factory, monkeypatch):
    from rushes.stages import bokeh, qa

    calls = []

    def fake(doc):
        calls.append(doc)
        return {"bokeh_halo": False}, {"bokeh": {"failing": ["0000"]}}

    monkeypatch.setattr(bokeh, "bokeh_gates", fake)
    ctx = ctx_factory(**QA_KEYS)
    write_artifact(ctx.w("bokeh.json"), "bokeh", {"rush": None, "reason": "bokeh.enabled = false", "pieces": {}})
    g, info = qa.picture_layer_gates(ctx, ctx.profile.section("qa"))
    assert g == {"bokeh_halo": False} and calls and calls[0]["reason"] == "bokeh.enabled = false"
    assert info["bokeh"]["failing"] == ["0000"]


def test_picture_layer_registry_takes_a_new_stage_without_qa_changes(ctx_factory, monkeypatch):
    from rushes.stages import qa

    monkeypatch.setitem(
        sys.modules, "rushes_fake_pic", types.SimpleNamespace(pic_gates=lambda doc, lim: ({"pic": doc["v"] < lim}, {}))
    )
    monkeypatch.setattr(qa, "PICTURE_LAYER_GATES", [qa.StageGates("fakepic", "rushes_fake_pic", "pic_gates", lambda Q: (1.0,))])
    ctx = ctx_factory(**QA_KEYS)
    ctx.w("fakepic.json").write_text(json.dumps({"v": 2.0}))
    assert qa.picture_layer_gates(ctx, ctx.profile.section("qa"))[0] == {"pic": False}


def test_picture_layer_without_its_stage_module_records_a_reason(ctx_factory, monkeypatch):
    from rushes.stages import qa

    monkeypatch.setitem(sys.modules, "rushes_fake_pic", None)  # import raises ImportError
    monkeypatch.setattr(qa, "PICTURE_LAYER_GATES", [qa.StageGates("fakepic", "rushes_fake_pic", "pic_gates")])
    ctx = ctx_factory(**QA_KEYS)
    ctx.w("fakepic.json").write_text(json.dumps({"pieces": {}}))
    g, info = qa.picture_layer_gates(ctx, ctx.profile.section("qa"))
    assert g == {} and "not checked" in info["picture_gates"]["fakepic"]


def _probe_reading(lags: dict[str, int], strong: bool = True):
    """A fake ``sync_probe.measure``: every window of file ``video`` reads ``lags[video.name]`` frames (30 fps probe)."""

    def measure(video, *_a, ranges=None, **_k):
        lag = lags[Path(video).name]
        corr = 0.4 if strong else 0.05
        rows = [
            {
                "t": round(t, 2),
                "duration": round(d, 2),
                "lag_frames": lag,
                "lag_ms": round(lag * 1000 / 30),
                "corr": corr,
                "peak_ratio": 3,
                "face": 1,
            }
            for t, d in ranges
        ]
        good = rows if strong else []
        return {
            "windows": rows,
            "used": len(good),
            "lag_ms": round(lag * 1000 / 30) if good else None,
            "spread_frames": 0 if good else None,
            "signal": "jawOpen",
            "low_confidence": False,
        }

    return measure


def _lip_run(ctx, delay_ms: float = 0.0):
    """A cam presenter, two 12 s pieces of it full frame, the cam 2 s ahead of the take clock."""
    from rushes.stages import qa

    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    pieces = [
        {"rush": "main", "src0": 10.0, "src1": 22.0, "out0": 0.0, "out1": 12.0, "f0": 0, "f1": 360},
        {"rush": "main", "src0": 40.0, "src1": 52.0, "out0": 12.0, "out1": 24.0, "f0": 360, "f1": 720},
    ]
    r._arts |= {
        "work/edl.json": {"out_fps": 30.0, "pieces": pieces},
        "out/master.json": {"intro_frames": 0},
        "work/layout.json": {"appearances": [{"body": [0, 720]}]},
        "work/ingest.json": {
            "main": "main.mp4",
            "cam": "cam.mp4",
            "offsets": {"cam": 2.0},
            "video_delays": {"cam": {"video_delay_ms": delay_ms}},
        },
    }
    return r


def test_lip_sync_windows_map_master_time_back_to_the_source_through_the_edl():
    """A body across a cut gives one window per piece (never one across the cut), each with its take time."""
    from rushes.stages import qa

    pieces = [
        {"rush": "main", "src0": 10.0, "src1": 18.0, "out0": 0.0, "out1": 8.0, "f0": 0, "f1": 240},
        {"rush": "main", "src0": 30.0, "src1": 34.0, "out0": 8.0, "out1": 12.0, "f0": 240, "f1": 360},  # 4 s: too short
        {"rush": "main", "src0": 50.0, "src1": 70.0, "out0": 12.0, "out1": 32.0, "f0": 360, "f1": 960},
    ]
    got = qa.lip_sync_windows({"appearances": [{"body": [0, 960]}]}, {"pieces": pieces}, 30.0, 0.5)
    assert got == [(0.5, 8.0, 10.0), (16.5, 12.0, 54.0)]  # (master start, seconds, take start); 12 s around the centre


@pytest.mark.parametrize(("master", "source", "passes"), [(-10, -10, True), (-10, -4, False), (-4, -4, True), (-2, -4, True)])
def test_lip_sync_fails_only_on_what_the_render_adds(ctx_factory, monkeypatch, master, source, passes):
    """#425: a source whose own probe reads far off (-333 ms) with an exact render passes; a render that shifts the
    picture by 200 ms fails, whatever the source reads; two frames (67 ms) is the tolerance."""
    from rushes.stages import qa

    seen = []
    measure = _probe_reading({"master.mp4": master, "cam.mp4": source})
    monkeypatch.setattr("rushes.models.model_path", lambda _name: Path("face-landmarker.task"))
    monkeypatch.setattr(
        "rushes.sync_probe.measure",
        lambda video, *a, **k: seen.append((Path(video).name, k["ranges"])) or measure(video, *a, **k),
    )
    r = _lip_run(ctx_factory())
    qa.lip_sync_gate(r)
    assert r.gates["lip_sync"] is passes, r.info["lip_sync"]
    assert seen == [("master.mp4", [(0.0, 12.0), (12.0, 12.0)]), ("cam.mp4", [(12.0, 12.0), (42.0, 12.0)])]
    info = r.info["lip_sync"]
    assert info["master_lag_ms"] == round(master * 1000 / 30) and info["source_lag_ms"] == round(source * 1000 / 30)
    assert info["render_shift_ms"] == round((master - source) * 1000 / 30)
    assert "suggested_override" not in info  # the source's own reading is ingest's advice, never a QA fix


def test_lip_sync_expects_the_picture_delay_ingest_applied(ctx_factory, monkeypatch):
    """A 300 ms picture delay moves the master's reading 300 ms earlier than the source's: that is no render error."""
    from rushes.stages import qa

    monkeypatch.setattr("rushes.models.model_path", lambda _name: Path("face-landmarker.task"))
    monkeypatch.setattr("rushes.sync_probe.measure", _probe_reading({"master.mp4": -4, "cam.mp4": 5}))
    r = _lip_run(ctx_factory(), delay_ms=300)
    qa.lip_sync_gate(r)
    assert r.gates["lip_sync"] is True and r.info["lip_sync"]["expected_difference_ms"] == -300
    monkeypatch.setattr("rushes.sync_probe.measure", _probe_reading({"master.mp4": 5, "cam.mp4": 5}))
    r = _lip_run(ctx_factory(), delay_ms=300)  # the delay was asked for but the render did not apply it
    qa.lip_sync_gate(r)
    assert r.gates["lip_sync"] is False and r.info["lip_sync"]["render_shift_ms"] == 300


def test_lip_sync_is_not_checked_without_a_confident_source_reading(ctx_factory, monkeypatch):
    from rushes.stages import qa

    real = _probe_reading({"master.mp4": -10})
    weak = _probe_reading({"cam.mp4": -4}, strong=False)
    monkeypatch.setattr("rushes.models.model_path", lambda _name: Path("face-landmarker.task"))
    monkeypatch.setattr(
        "rushes.sync_probe.measure", lambda v, *a, **k: (real if Path(v).name == "master.mp4" else weak)(v, *a, **k)
    )
    r = _lip_run(ctx_factory())
    qa.lip_sync_gate(r)
    assert "lip_sync" not in r.gates and r.info["lip_sync"]["status"] == "not checked"


@pytest.mark.parametrize("cam", [{}, {"cam": "cam.mp4"}])
def test_lip_sync_gate_uses_edl_presenter_when_talking_head_has_no_layout_appearances(tmp_path, monkeypatch, cam):
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import qa

    measured = {
        "windows": [{"t": 0, "duration": 8, "lag_frames": -4, "lag_ms": -133, "corr": 0.4, "peak_ratio": 3, "face": 1}],
        "used": 1,
        "lag_ms": -133,
        "spread_frames": 0,
        "signal": "jawOpen",
        "low_confidence": False,
    }
    seen = {}

    def measure(video, **kwargs):
        seen[Path(video).name] = kwargs["ranges"]
        return measured | {"windows": [measured["windows"][0] | {"t": kwargs["ranges"][0][0]}]}

    monkeypatch.setattr("rushes.models.model_path", lambda _name: Path("face-landmarker.task"))
    monkeypatch.setattr("rushes.sync_probe.measure", measure)
    profile = load("talking-head", hardware="cpu", overrides=["picture.layout=pip"])
    ctx = Ctx(take=tmp_path / "take", outdir=tmp_path / "run", profile=profile)
    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    r._arts |= {
        "work/edl.json": {
            "out_fps": 30.0,
            "runtime": 8.0,
            "pieces": [{"rush": "main", "src0": 1.0, "src1": 9.0, "out0": 0.0, "out1": 8.0, "f0": 0, "f1": 240}],
        },
        "out/master.json": {"intro_frames": 0},
        "work/ingest.json": {"main": "main.mp4", **cam},
        "work/picture.json": {"layout": "single"},
        "work/layout.json": {"appearances": []},
        "work/analysis.json": {
            "rushes": {
                "main": {
                    "face_engine": "face/fake",
                    "faces": [{"t": t, "box": [0.3, 0.1, 0.4, 0.6], "frontal": True} for t in range(1, 9)],
                }
            }
        },
    }
    qa.lip_sync_gate(r)
    assert r.gates["lip_sync"] is True
    assert seen == {"master.mp4": [(0.0, 8.0)], "main.mp4": [(1.0, 8.0)]}


# ------------------------------------------------------------------------------------------------ overlays


def _ov(id_, t0, t1, x, y, w, h):
    return {"id": id_, "kind": "graphic", "owner": "graphics", "out0": t0, "out1": t1, "box": {"x": x, "y": y, "w": w, "h": h}}


def test_blank_overlay_box_gate_on_synthetic_frames():
    from rushes.stages.qa import overlays_not_blank_gate

    box = {"x": 0.2, "y": 0.2, "w": 0.6, "h": 0.5}
    blank = np.full((120, 200, 3), 110, np.uint8)
    blank[24:84, 40:160] = 18
    detailed = blank.copy()
    detailed[45:50, 60:140] = 245
    detailed[60:65, 70:150] = 245
    samples = [{"id": "gfx-0", "point": "intro", "frame_index": 2, "box": box, "frame": blank}]
    ok, info, heal = overlays_not_blank_gate(samples)
    assert not ok and info["blank"][0]["id"] == "gfx-0" and heal == {"gfx-0": {"head_frames": 3}}
    ok, info, heal = overlays_not_blank_gate([{**samples[0], "frame": detailed}])
    assert ok and not info["blank"] and heal == {}


def test_overlay_over_a_caption_fails():
    from rushes.stages.qa import overlay_gates

    ovs = [_ov("g1", 1.0, 3.0, 0.3, 0.7, 0.4, 0.2)]
    clear = [{"t0": 0.0, "t1": 2.0, "box": [0.2, 0.1, 0.6, 0.1]}]
    hit = [{"t0": 2.5, "t1": 4.0, "box": [0.2, 0.75, 0.6, 0.1]}]
    later = [{"t0": 3.0, "t1": 4.0, "box": [0.2, 0.75, 0.6, 0.1]}]  # same place, after the overlay ended
    assert overlay_gates(ovs, clear + later, 1920, 1080, 0.02, [])[0]["overlay_captions"] is True
    g, info = overlay_gates(ovs, clear + hit, 1920, 1080, 0.02, [])
    assert g["overlay_captions"] is False
    assert info["overlays"]["caption_hits"][0]["overlay"] == "g1"


def test_cutout_shadow_room_may_pass_behind_a_caption_but_visible_crop_may_not():
    from rushes.stages.qa import overlay_gates

    cam = _cam("cam-0", "cutout", 0.65, 0.55, 0.35, 0.45)
    cam["content"] = {"x": 0.70, "y": 0.58, "w": 0.30, "h": 0.42}
    cue = {"t0": 1.0, "t1": 2.0, "box": [0.60, 0.80, 0.08, 0.08]}
    assert overlay_gates([cam], [cue], 1920, 1080, 0.0, [])[0]["overlay_captions"] is True
    cue["box"] = [0.68, 0.80, 0.08, 0.08]
    assert overlay_gates([cam], [cue], 1920, 1080, 0.0, [])[0]["overlay_captions"] is False


def test_overlays_overlapping_each_other_fail():
    from rushes.stages.qa import overlay_gates

    a = _ov("cam-0001", 0.0, 5.0, 0.7, 0.05, 0.25, 0.3)
    b = _ov("g1", 4.0, 6.0, 0.6, 0.2, 0.3, 0.2)  # overlaps a in space and in 4..5 s
    c = _ov("g2", 5.0, 7.0, 0.7, 0.05, 0.25, 0.3)  # a's place, after a ended
    assert overlay_gates([a, c], [], 1920, 1080, 0.02, [])[0]["overlay_overlap"] is True
    g, info = overlay_gates([a, b, c], [], 1920, 1080, 0.02, [])
    assert g["overlay_overlap"] is False
    assert {"a": "cam-0001", "b": "g1"} in [{k: p[k] for k in ("a", "b")} for p in info["overlays"]["overlaps"]]


def test_overlay_outside_the_safe_zone_fails():
    from rushes.stages.qa import overlay_gates

    inside = _ov("g1", 0.0, 1.0, 0.05, 0.05, 0.2, 0.2)
    edge = _ov("g2", 2.0, 3.0, 0.79, 0.85, 0.2, 0.14)  # 1 % from the right edge: outside a 2 % margin
    assert overlay_gates([inside], [], 1920, 1080, 0.02, [])[0]["overlay_safe"] is True
    g, info = overlay_gates([inside, edge], [], 1920, 1080, 0.02, [])
    assert g["overlay_safe"] is False and info["overlays"]["unsafe"] == ["g2"]
    # a vertical master also keeps clear of the platform UI (safe_bottom_px at 1080x1920)
    low = _ov("g3", 0.0, 1.0, 0.1, 0.8, 0.5, 0.1)  # bottom at 0.9 of the height: inside the bottom 300 px band
    plats = [{"aspect": "9:16", "safe_bottom_px": 300, "safe_right_px": 120}]
    assert overlay_gates([low], [], 1920, 1080, 0.02, plats)[0]["overlay_safe"] is True  # horizontal: not applied
    assert overlay_gates([low], [], 1080, 1920, 0.02, plats)[0]["overlay_safe"] is False


def test_vertical_overlays_stay_below_the_top_controls():
    from rushes.stages.qa import overlay_gates

    plats = [{"aspect": "9:16", "safe_top_px": n} for n in (150, 100)]
    for y in (116, 149, 150, 151):
        overlay = _ov("logo", 0.0, 1.0, 0.1, y / 1920, 0.2, 0.2)
        for w, h in ((1080, 1920), (720, 1280), (1920, 1080)):
            gates, _ = overlay_gates([overlay], [], w, h, 0.02, plats)
            assert gates["overlay_safe"] == (w >= h or y >= 150)


def test_safe_zone_reads_the_visible_content_not_the_shadow_room():
    """A camera card registers its box with room for a soft shadow that may reach the frame edge; the safe zone holds
    the visible card (``content``), so the shadow room alone never fails it, and a card past the margin still does."""
    from rushes.stages.qa import overlay_gates

    shadow_to_edge = _ov("cam-0000", 0.0, 9.0, 0.724, 0.68, 0.276, 0.32)  # box ends at the frame edge
    shadow_to_edge["content"] = {"x": 0.755, "y": 0.735, "w": 0.214, "h": 0.22}  # card ends 3 % from the edges
    g, info = overlay_gates([shadow_to_edge], [], 1920, 1080, 0.02, [])
    assert g["overlay_safe"] is True and info["overlays"]["unsafe"] == []
    past = dict(shadow_to_edge, id="cam-0001", content={"x": 0.79, "y": 0.735, "w": 0.2, "h": 0.22})  # 1 % from the right
    g, info = overlay_gates([past], [], 1920, 1080, 0.02, [])
    assert g["overlay_safe"] is False and info["overlays"]["unsafe"] == ["cam-0001"]
    # without content the whole box is held, as before
    bare = _ov("g9", 0.0, 1.0, 0.724, 0.68, 0.276, 0.32)
    assert overlay_gates([bare], [], 1920, 1080, 0.02, [])[0]["overlay_safe"] is False


def _cam(id_, style, x, y, w, h):
    return {**_ov(id_, 0.0, 9.0, x, y, w, h), "kind": "camera", "owner": "camoverlay", "style": style}


def test_cutout_camera_may_stand_on_the_bottom_edge():
    """The cut-out style stands the person on the bottom edge by design: overlay_safe skips the bottom margin for a
    cut-out camera only. Its other edges keep the margin; other styles and graphics keep every edge."""
    from rushes.stages.qa import overlay_gates

    standing = _cam("cam-0000", "cutout", 0.70, 0.62, 0.27, 0.38)  # bottom at 1.0, 3 % from the right
    g, info = overlay_gates([standing], [], 1920, 1080, 0.02, [])
    assert g["overlay_safe"] is True and info["overlays"]["unsafe"] == []
    side = _cam("cam-0001", "cutout", 0.72, 0.62, 0.275, 0.38)  # also 0.5 % from the right edge
    assert overlay_gates([side], [], 1920, 1080, 0.02, [])[0]["overlay_safe"] is False
    top = _cam("cam-0002", "cutout", 0.70, 0.005, 0.27, 0.995)  # reaches the top
    assert overlay_gates([top], [], 1920, 1080, 0.02, [])[0]["overlay_safe"] is False
    for style in ("rounded", "circle"):
        assert overlay_gates([_cam("cam-9", style, 0.70, 0.62, 0.27, 0.38)], [], 1920, 1080, 0.02, [])[0]["overlay_safe"] is False
    graphic = _ov("g1", 0.0, 1.0, 0.70, 0.62, 0.27, 0.38)
    assert overlay_gates([dict(graphic, style="cutout")], [], 1920, 1080, 0.02, [])[0]["overlay_safe"] is False


def test_cutout_on_a_vertical_master_still_stands_on_the_frame_bottom():
    from rushes.stages.qa import overlay_gates

    plats = [{"aspect": "9:16", "safe_bottom_px": 300, "safe_right_px": 120}]
    standing = _cam("cam-0000", "cutout", 0.30, 0.60, 0.40, 0.40)
    assert overlay_gates([standing], [], 1080, 1920, 0.02, [])[0]["overlay_safe"] is True
    assert overlay_gates([standing], [], 1080, 1920, 0.02, plats)[0]["overlay_safe"] is True


def test_no_overlays_no_overlay_gates():
    from rushes.stages.qa import overlay_gates

    assert overlay_gates([], [{"t0": 0, "t1": 1, "box": [0, 0, 1, 1]}], 1920, 1080, 0.02, []) == ({}, {})


# ------------------------------------------------------------------------------------------------ VMAF


def test_vmaf_not_available_is_recorded_never_a_failure(monkeypatch):
    from rushes.stages import qa

    monkeypatch.setattr(qa, "vmaf_available", lambda: False)
    g, info = qa.vmaf_result(None, None, 90.0)
    assert g == {} and info["vmaf"].startswith("not available")


def test_vmaf_is_informational_never_a_gate(monkeypatch):
    """The mezzanine is the picture before the grade, overlays and captions: a score against it is a hint, not a
    quality gate, so it is reported with the reason and never fails or warns."""
    from rushes.stages import qa

    monkeypatch.setattr(qa, "vmaf_available", lambda: True)
    log = "[Parsed_libvmaf_4 @ 0x1] VMAF score: 87.512\n"
    assert qa.parse_vmaf(log) == pytest.approx(87.512)
    g, info = qa.vmaf_result([87.512, 95.0], "work/mezz", 90.0)
    assert g == {} and info["vmaf"]["min"] == pytest.approx(87.512) and info["vmaf"]["below_threshold"] is True
    assert "informational" in info["vmaf"] and "captions" in info["vmaf"]["informational"]
    assert qa.vmaf_result([95.0], "work/mezz", 90.0)[0] == {}
    assert qa.vmaf_result([95.0], "work/mezz", 90.0)[1]["vmaf"]["below_threshold"] is False
    assert qa.vmaf_result([], None, 90.0)[1]["vmaf"].startswith("not checked")
    g, info = qa.vmaf_result(None, None, 90.0, skip="the master is fitted with pad")
    assert g == {} and info["vmaf"].startswith("not checked") and "pad" in info["vmaf"]


def test_vmaf_skipped_when_the_fit_reshapes_the_picture():
    from rushes.stages import qa

    assert "pad" in qa.vmaf_skip_reason("pad", (1080, 1920), (1920, 1080))
    assert "crop" in qa.vmaf_skip_reason("crop", (1080, 1080), (1920, 1080))
    assert qa.vmaf_skip_reason("crop", (1280, 720), (1920, 1080)) is None  # same shape: the fit is only a scale
    assert qa.vmaf_skip_reason("pad", (1280, 720), None) is not None  # no piece to look at


# ------------------------------------------------------------------------------------------------ audio offset


def _tone_bursts(sr: int, secs: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal(int(sr * secs)).astype(np.float32) * 0.1
    env = (np.sin(np.arange(x.size) / sr * 2 * np.pi * 1.3) > 0).astype(np.float32)
    return x * env


def test_audio_offset_is_measured_after_an_intro(tmp_path):
    from rushes.stages.qa import audio_offset_ms, audio_offset_skip

    sr = 16000
    voice = _tone_bursts(sr, 4.0, 1)
    intro = _tone_bursts(sr, 1.5, 2)
    sf.write(tmp_path / "ref.wav", voice, sr)
    sf.write(tmp_path / "master.wav", np.concatenate([intro, voice]), sr)
    assert abs(audio_offset_ms(tmp_path / "ref.wav", tmp_path / "master.wav", skip_s=1.5)) < 1.0
    # the intro length comes from master.json (intro_frames at the output rate); an old master without it is a reason
    assert audio_offset_skip({"bumper_frames": 45, "intro_frames": 45}, 30.0) == 1.5
    assert audio_offset_skip({"bumper_frames": 0}, 30.0) == 0.0
    assert isinstance(audio_offset_skip({"bumper_frames": 45}, 30.0), str)


def test_audio_offset_with_bumpers_is_stated_in_qa(ctx_factory, tmp_path):
    """With an intro/outro joined, audio_offset is measured after the intro and qa info says the bumpers' own audio is
    not checked; a master that cannot be measured (no intro_frames recorded) gives a notice, not a silent skip."""
    from rushes.stages import qa

    sr = 16000
    voice, intro = _tone_bursts(sr, 4.0, 1), _tone_bursts(sr, 1.5, 2)
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    sf.write(ctx.w("voice_edit.wav"), voice, sr)
    wav = tmp_path / "master.wav"
    sf.write(wav, np.concatenate([intro, voice]), sr)
    edl = {"fps": 30.0, "out_fps": 30.0}

    def run(master_json):
        r = qa.QARun(ctx=ctx, Q={"av_sync_ms": 40.0}, master=Path("unused.mp4"), probe={})
        r._arts |= {"out/master.json": master_json, "work/edl.json": edl}
        qa.audio_offset_check(r, wav)
        return r

    r = run({"bumper_frames": 45, "intro_frames": 45})
    assert r.gates["audio_offset"] is True and r.notices == []
    assert r.info["audio_offset_ms"]["after_intro_s"] == 1.5 and "not checked" in r.info["audio_offset_ms"]["bumpers"]
    r = run({"bumper_frames": 45})
    assert "audio_offset" not in r.gates and r.notices and r.notices[0].startswith("audio_offset: not checked")
    r = run({"bumper_frames": 0})
    assert "bumpers" not in r.info["audio_offset_ms"] and r.notices == []


# ------------------------------------------------------------------------------------------------ engines and licences


def test_qa_lists_plugins_and_licences():
    from rushes.stages.qa import engines_block

    state = {
        "stages": {
            "ingest": {"status": "done"},
            "transcribe": {"status": "done"},
            "matte": {
                "status": "done",
                "engines": [
                    {"family": "matte", "engine": "matte/birefnet", "licence": "MIT", "isolation": "inproc", "backend": "cpu",
                     "version": "3"},
                    {"family": "matte", "engine": "matte/rvm", "licence": "GPL-3.0-only", "isolation": "subprocess",
                     "backend": "cuda", "version": "1.0"},
                ],
            },
            "skin": {"status": "skipped"},
            "bokeh": {
                "status": "done",
                "engines": [
                    {"family": "depth", "engine": "depth/vda-small", "licence": "Apache-2.0", "isolation": "inproc",
                     "backend": "remote:cuda", "version": "2"},
                ],
            },
        }
    }  # fmt: skip
    tools = {"ingest": "ffmpeg", "transcribe": "ffmpeg", "matte": "ffmpeg", "skin": "ffmpeg"}
    extra = {"transcribe": [{"engine": "faster-whisper", "version": "small int8", "backend": "cpu"}]}
    block = engines_block(state, tools, extra, lambda tool: "ffmpeg version 7.1.6")
    eng = block["engines"]
    by = {(e["stage"], e["engine"]): e for e in eng}
    assert by[("matte", "matte/birefnet")]["licence"] == "MIT" and by[("matte", "matte/birefnet")]["backend"] == "cpu"
    assert by[("matte", "matte/birefnet")]["version"] == "3"
    assert by[("ingest", "ffmpeg")]["version"] == "ffmpeg version 7.1.6" and "LGPL" in by[("ingest", "ffmpeg")]["licence"]
    assert by[("transcribe", "faster-whisper")]["licence"].startswith("MIT")  # licence from the component registry
    assert not any(e["stage"] == "skin" for e in eng)  # only stages that ran
    assert by[("bokeh", "depth/vda-small")]["family"] == "depth" and by[("bokeh", "depth/vda-small")]["backend"] == "remote:cuda"
    plugins = block["plugins"]
    assert [p["engine"] for p in plugins] == ["matte/rvm"]
    assert plugins[0]["licence"] == "GPL-3.0-only" and "plugins.allow" in plugins[0]["terms"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_sample_run_qa_has_engines_block(sample_run):
    qa = json.loads((sample_run.out / "out" / "qa.json").read_text())
    assert qa["pass"], qa["failed"]
    assert any(e["engine"] == "ffmpeg" and e["stage"] == "render" and e["licence"] for e in qa["engines"])
    assert qa["plugins"] == []
    assert "vmaf" in qa["info"]  # recorded either way


# ------------------------------------------------------------------------------------------------ review pack


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_review_pack_has_one_strip_per_cut(sample_run, capfd):
    from rushes.cli import main
    from rushes.timeline import from_dicts, output_fps

    rc = main(["review", str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--json"])
    env = json.loads(capfd.readouterr().out)
    assert rc == 0 and env["ok"], env
    edl = json.loads((sample_run.out / "work" / "edl.json").read_text())
    pieces = [p for p in from_dicts(edl["pieces"], output_fps(edl)) if p.frames > 0]
    rev = sample_run.out / "out" / "review"
    strips = sorted(rev.glob("cut_*.png"))
    assert len(pieces) > 1 and len(strips) == len(pieces) - 1 == len(env["data"]["cuts"])
    assert (rev / "contact.jpg").stat().st_size > 0
    table = json.loads((rev / "gates.json").read_text())
    assert table["pass"] is True and {r["name"] for r in table["gates"]} >= {"loudness", "frame_count"}
    assert all(set(r) >= {"name", "pass", "warn_only", "status"} for r in table["gates"])
    md = (rev / "gates.md").read_text()
    assert "| frame_count |" in md
    assert (rev / "review.md").exists()


def test_review_without_a_master_is_a_usage_error(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    take.mkdir()
    rc = main(["review", str(take), "--out", str(tmp_path / "run"), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 2 and env["error"]["kind"] == "usage" and "rushes run" in env["error"]["fix"]


def test_contract_lists_review():
    from rushes.cli import build_parser
    from rushes.contract import contract

    c = contract(build_parser())
    assert "review" in c["commands"] and "--json" in c["commands"]["review"]["flags"]


def test_vendored_timeline_view_keeps_its_licence():
    import rushes.vendor.video_use.timeline_view as tv

    src = Path(tv.__file__).read_text()
    assert "MIT License" in src.split('"""')[0] and "Browser Use" in src.split('"""')[0]
    assert callable(tv.render_timeline)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_review_strip_has_a_cut_marker(tmp_path):
    import subprocess

    from PIL import Image

    from rushes.review import MARKER, WAVE_Y, strip

    clip = tmp_path / "clip.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4", "-f", "lavfi", "-i",
         "sine=f=440:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip)],
        check=True,
    )  # fmt: skip
    dst = tmp_path / "cut.png"
    x = strip(clip, 0.5, 3.5, dst, None, 6, cut_t=1.25)  # a quarter of the way in
    im = Image.open(dst).convert("RGB")
    x0, x1 = 50, None  # the waveform band starts where the filmstrip does
    row = [im.getpixel((i, WAVE_Y[0] + 1)) for i in range(im.width)]
    x1 = max(i for i, p in enumerate(row) if p != (18, 18, 22) and p != MARKER)
    assert abs(x - (x0 + 0.25 * (x1 - x0))) <= 2
    for y in (60, 140, 200, WAVE_Y[0] + 10, (WAVE_Y[0] + WAVE_Y[1]) // 2, WAVE_Y[1] - 5):  # filmstrip and waveform
        assert im.getpixel((x, y)) == MARKER, y
    assert im.getpixel((x + 8, 140)) != MARKER  # thin


def test_qa_inputs_include_words_and_voice_when_present(ctx_factory):
    from rushes.pipeline import load_stages

    ctx = ctx_factory()
    st = load_stages()["qa"]
    assert ctx.w("words_out.json") not in st.input_paths(ctx)
    write_artifact(ctx.w("words_out.json"), "words_out", [[0.0, 0.5, "hi"]])
    ctx.w("voice_edit.wav").write_bytes(b"RIFF")
    paths = st.input_paths(ctx)
    assert ctx.w("words_out.json") in paths and ctx.w("voice_edit.wav") in paths


def test_qa_declares_lip_sync_fallback_inputs(ctx_factory):
    from rushes.pipeline import load_stages

    ctx = ctx_factory()
    st = load_stages()["qa"]
    assert {"work/analysis.json", "work/picture.json"} <= set(st.need_list(ctx.profile))
    assert {ctx.w("analysis.json"), ctx.w("picture.json")} <= set(st.input_paths(ctx))
    assert "picture.layout" in st.reads


@pytest.mark.parametrize("stage", ["skin", "bokeh"])
def test_enabled_pixel_stage_that_changed_nothing_is_a_qa_notice(ctx_factory, stage):
    """An enabled skin or bokeh stage that processed 0 pieces has no gates; qa must still say so (a notice)."""
    from rushes.stages import qa as qa_mod

    mod = importlib.import_module(f"rushes.stages.{stage}")
    idle = {"rush": "main.mkv", "reason": None, "pieces": {"0000": {"frames": 30, "src": [0, 30], "skipped": "no face"}}}
    (n,) = mod.notices(idle)
    assert n.startswith(f"{stage}: enabled but no piece") and "no face" in n
    assert mod.notices({"rush": None, "reason": f"{stage}.enabled = false", "pieces": {}}) == []
    assert mod.notices({"rush": "main.mkv", "reason": None, "pieces": {"0000": {"frames": 30}}}) == []

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w(f"{stage}.json"), stage, idle)
    r = qa_mod.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa_mod.notice_family(r)
    assert any(x.startswith(f"{stage}: enabled but no piece") for x in r.notices)


def test_caption_ocr_agreement_tolerates_plate_marks_but_not_other_text():
    from rushes.stages.qa import caption_ocr_matches

    assert caption_ocr_matches("TWO RELIABLE", "‘TWO RELIABLE psu") is True  # stray marks at the plate edge
    assert caption_ocr_matches("SEVEN PRACTICAL", "SEVEN PRACTlCAL") is True  # one misread glyph
    assert caption_ocr_matches("THREE USEFUL", "") is None  # nothing read: contrast decides
    assert caption_ocr_matches("FIVE SMALL", "FOUR LARGE") is False and caption_ocr_matches("ONE TOOL", "ONE TOOL BOX") is True


def test_no_blank_frames_allows_the_edits_own_fade_up():
    from types import SimpleNamespace

    from rushes.stages.qa import insert_picture_gates

    frames = np.full((30, 18, 32), 120, np.uint8)
    frames[:, :, ::2] = 40  # textured picture
    frames[0] = 0  # the first frame of a 0.3 s fade-up from black
    r = SimpleNamespace(master_json={}, fps=10.0, edl={"runtime": 3.0, "fade_in_s": 0.3, "out_fps": 10.0}, gates={}, info={})
    insert_picture_gates(r, frames)
    assert r.gates["no_blank_frames"] is True
    r.edl["fade_in_s"] = 0.0
    insert_picture_gates(r, frames)
    assert r.gates["no_blank_frames"] is False and r.info["blank_frames"]["first"][0]["frame"] == 0


def test_sting_clear_of_speech_uses_master_energy_and_aligned_word_end():
    from types import SimpleNamespace

    from rushes.stages.qa import sting_clear_of_speech_gate

    energy = np.full(800, -60.0)
    energy[100:200] = -12.0
    energy[448:460] = -12.0
    base = {
        "edl": {"out_fps": 100.0, "intro": {"place": "after_hook", "at_frame": 460, "frames": 50}},
        "master_json": {"insert_edges": [{"frame": 460}], "timeline_intro_frames": 50},
        "fps": 100.0,
        "speech_words": [[4.0, 4.5, "word"]],
        "gates": {},
        "info": {},
    }
    r = SimpleNamespace(**base)
    sting_clear_of_speech_gate(r, energy)
    assert r.gates["sting_clear_of_speech"] is False
    assert r.info["sting_clear_of_speech"] == {
        "boundary_s": 4.6,
        "word_end_s": 4.5,
        "gap_ms": 100.0,
        "window_level_dbfs": -12.0,
        "floor_dbfs": -47.0,
    }
    r = SimpleNamespace(**{**base, "gates": {}, "info": {}, "speech_words": [[4.0, 4.4, "word"]]})
    sting_clear_of_speech_gate(r, energy)
    assert r.gates["sting_clear_of_speech"] is True
    # a held lead-in picture in front of the edit: the edit's word ends move by it in master time (#90)
    edl = {**base["edl"], "lead_pad_s": 0.1, "master_offset_s": 0.1}
    r = SimpleNamespace(**{**base, "edl": edl, "gates": {}, "info": {}, "speech_words": [[3.9, 4.4, "word"]]})
    sting_clear_of_speech_gate(r, energy)
    assert r.info["sting_clear_of_speech"]["word_end_s"] == 4.5 and r.gates["sting_clear_of_speech"] is False


def test_insert_flat_asset_frames_are_exempt_but_other_flat_frames_fail(monkeypatch):
    from types import SimpleNamespace

    from rushes.stages import qa as qa_mod

    frames = np.full((30, 18, 32), 120, np.uint8)
    frames[:, :, ::2] = 40
    frames[17:19] = 10
    r = SimpleNamespace(
        master_json={"insert_edges": [{"frame": 15}, {"frame": 20}], "timeline_intro_frames": 5, "bumper_transition_s": 0.3},
        fps=10.0,
        edl={"runtime": 3.0, "out_fps": 10.0, "intro": {"place": "after_hook", "at_frame": 15, "frames": 5}},
        gates={},
        info={},
        warn_only=set(),
    )
    monkeypatch.setattr(qa_mod, "_authored_flat_master_frames", lambda _r: {17, 18})
    qa_mod.insert_picture_gates(r, frames)
    assert r.gates["no_blank_frames"] is True
    frames[5] = 10
    qa_mod.insert_picture_gates(r, frames)
    assert r.gates["no_blank_frames"] is False
    frames[5] = frames[4]
    frames[16] = 10
    monkeypatch.setattr(qa_mod, "_authored_flat_master_frames", lambda _r: {17, 18})
    qa_mod.insert_picture_gates(r, frames)
    assert r.gates["no_blank_frames"] is False and r.info["blank_frames"]["first"][0]["frame"] == 16


def test_insert_start_jump_is_reported_as_a_warning(monkeypatch):
    from types import SimpleNamespace

    from rushes.stages import qa as qa_mod

    checker = (np.indices((8, 8)).sum(axis=0) % 2) * 30
    levels = [50]
    for i in range(1, 20):
        levels.append(levels[-1] + (8 if i == 10 else 3))
    frames = np.asarray([checker + x for x in levels], dtype=np.uint8)
    r = SimpleNamespace(
        master_json={
            "insert_edges": [{"frame": 10, "transition_frames": 4}],
            "timeline_intro_frames": 5,
            "bumper_transition_s": 0.3,
        },
        fps=10.0,
        edl={"runtime": 2.0, "out_fps": 10.0, "intro": {"place": "after_hook", "at_frame": 10, "frames": 5}},
        gates={},
        info={},
        warn_only=set(),
    )
    monkeypatch.setattr(qa_mod, "_authored_flat_master_frames", lambda _r: set())
    qa_mod.insert_picture_gates(r, frames)
    assert r.gates["soft_insert_edges"] is True
    assert r.gates["insert_start_jump"] is False
    assert "insert_start_jump" in r.warn_only
    assert r.info["insert_edges"]["insert_start"]["ratio"] > 2.0


def test_interior_dips_count_only_visible_pixels(ctx_factory, monkeypatch):
    from rushes.engines import matte
    from rushes.stages import qa

    ctx = ctx_factory(**QA_KEYS)
    path = ctx.w("matte") / "0001.mkv"
    path.parent.mkdir(exist_ok=True)
    path.touch()
    alpha = np.ones((120, 160), np.float32)
    alpha[90:95, 50:100] = 0.65
    importlib.import_module("rushes.stages.matte")  # Bind the real reader before QA imports stages under the patch.
    monkeypatch.setattr(matte, "read_alpha", lambda path, **kw: iter([alpha]))
    rec = {"frames": 1, "out": [40, 41], "piece": 1, "consumers": ["bokeh"]}
    docs = {
        "matte": {"role": "cam", "pieces": {"0001": rec}},
        "layout": {"crop": [10, 0, 140, 80], "appearances": [{"body": [40, 41]}]},
    }
    r = types.SimpleNamespace(ctx=ctx, art=lambda path, name, default: docs.get(name, default), gates={}, info={})
    qa.interior_alpha_family(r)
    assert r.gates["matte_interior_dips"]
    assert r.info["matte_interior_dips"]["outside_crop"][0]["dip_pixels"] == 250
    alpha[78:82, 50:100] = 0.65
    qa.interior_alpha_family(r)
    assert not r.gates["matte_interior_dips"]
    assert r.info["matte_interior_dips"]["worst"]["dip_pixels"] == 100


def test_main_matte_uses_render_fit_and_camera_move():
    from rushes.render.camera import move_segments
    from rushes.stages.qa import _matte_visibility

    picture = {"width": 100, "height": 100, "fit": "crop"}
    moves = move_segments([{"path": [[51, 2, 0.25, 0.5], [52, 2, 0.25, 0.5]]}])
    visible = _matte_visibility({"role": "main"}, {}, {}, picture, moves)
    rec = {"out": [50, 53], "consumers": ["bokeh"]}
    mask = visible(rec, 0, (100, 200))
    assert mask.sum() == 10000 and mask[:, 50:150].all()
    mask = visible(rec, 1, (100, 200))
    assert mask.sum() == 2500 and mask[25:75, 25:75].all()


def test_matte_dips_do_not_depend_on_piece_boundaries(ctx_factory, monkeypatch):
    from rushes.engines import matte
    from rushes.picture import alpha_health
    from rushes.stages import qa

    clean = np.zeros((180, 240), np.float32)
    clean[15:170, 30:210] = 1
    damaged = clean.copy()
    damaged[70:74, 55:185] = 0.45
    frames = [clean] * 120
    frames[37] = damaged  # between the old evenly spaced samples
    measured = []
    measure = alpha_health.interior_dips

    def count(alpha, *args, **kwargs):
        measured.append(alpha is damaged)
        return measure(alpha, *args, **kwargs)

    monkeypatch.setattr(alpha_health, "interior_dips", count)
    ctx = ctx_factory()
    ctx.w("matte").mkdir(exist_ok=True)
    for cuts in ((0, 120), (0, 37, 65, 120)):
        measured.clear()
        pieces = {}
        for start, end in zip(cuts, cuts[1:], strict=False):
            pieces[str(start)] = {"frames": end - start, "src": [start, end]}
            ctx.w(f"matte/{start}.mkv").touch()

        def read(path, pieces=pieces, **kw):
            a, b = pieces[path.stem]["src"]
            return iter(frames[a:b])

        monkeypatch.setattr(matte, "read_alpha", read)
        r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
        r._arts["work/matte.json"] = {"role": "main", "pieces": pieces}
        qa.interior_alpha_family(r)
        assert not r.gates["matte_interior_dips"]
        info = r.info["matte_interior_dips"]
        assert info["samples"] == 120 and info["worst"]["source_frame"] == 37
        assert measured.count(True) == 1 and len(measured) <= 12 * len(pieces) + 1  # the slow check only where it can matter


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_matte_pictures_are_the_stored_frames_whatever_the_rate(tmp_path):
    """A file without a stated frame rate (timestamps only): picture ``k`` is stored frame ``k``, none repeated."""
    from rushes.stages.qa import _alpha_health_pictures

    f = tmp_path / "p.mkv"
    grey = "geq=lum='16+20*N':cb=128:cr=128"
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=black:s=64x64:r=30:d=0.3",
        "-vf",
        f"{grey},settb=1/1000,setpts=N*N*7+N*33",
    ]
    subprocess.run([*cmd, "-fps_mode", "passthrough", "-c:v", "ffv1", str(f)], check=True)
    levels = [float(p.mean()) for p in _alpha_health_pictures(f)]
    assert len(levels) == 9 and all(b > a + 10 for a, b in zip(levels, levels[1:], strict=False)), levels


def test_dip_bound_is_never_below_the_measurement():
    """The quick bound may send a clean frame to the full measurement, but it never lets a dip through."""
    from rushes.picture.alpha_health import dip_bound, interior_dips

    rng = np.random.default_rng(301)
    above = 0
    for _ in range(60):
        alpha = np.zeros((120, 160), np.float32)
        y, x = rng.integers(0, 30, 2)
        alpha[y : y + 85, x : x + 110] = 1
        for _ in range(rng.integers(1, 6)):  # holes, notches, soft patches, some of them reaching the frame edge
            a, b = rng.integers(0, 110), rng.integers(0, 150)
            alpha[a : a + rng.integers(1, 40), b : b + rng.integers(1, 40)] = rng.choice([0.0, 0.03, 0.4, 0.6, 0.8, 0.95])
        mask = None
        if rng.random() < 0.5:
            mask = np.zeros(alpha.shape, bool)
            mask[20:100, 30:140] = True
        got = interior_dips(alpha, visible=mask)["dip_fraction"]
        assert dip_bound(alpha, mask) >= got
        above += got > 0
    assert above > 15  # the made-up frames do hold dips


def test_dip_bound_leaves_out_only_certain_openings():
    from rushes.picture.alpha_health import dip_bound

    alpha = np.ones((80, 80), np.float32)
    alpha[:20, :20] = 0
    assert dip_bound(alpha) == 0
    alpha[20:24, 20:24] = 0.7  # only diagonally adjacent to the opening
    assert dip_bound(alpha) > 0
    alpha[20:24, 20:24] = 1
    alpha[:40, 50:54] = 0.7  # touching the frame alone does not prove an opening
    assert dip_bound(alpha) > 0
    alpha[0, 50] = 0.4
    assert dip_bound(alpha) == 0


def test_a_slight_dip_between_the_samples_must_last_two_frames():
    from rushes.stages.qa import _alpha_health_result

    def rows(*fractions, between=True):
        return [
            {"file": "a", "frame": i, "dip_fraction": f, "dip_pixels": 1, "largest_dip_component": 1, "between": between}
            for i, f in enumerate(fractions)
        ]

    assert _alpha_health_result(rows(0, 0.0006, 0), "g")[0]
    assert not _alpha_health_result(rows(0, 0.0006, 0.0006, 0), "g")[0]
    assert not _alpha_health_result(rows(0, 0.0011, 0), "g")[0]
    assert not _alpha_health_result(rows(0, 0.0006, 0, between=False), "g")[0]
    split = [*rows(0, 0.0006), {**rows(0.0006)[0], "file": "b", "frame": 2}]
    assert _alpha_health_result(split, "g")[0]  # neighbours are frames of the same piece


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("fault", [False, True])
def test_matte_gap_in_motion_preserves_adjacent_cloth_fault(reverse, fault):
    from rushes.stages.qa import _alpha_health_result, _alpha_health_rows

    solid = np.ones((200, 300), np.float32)
    opened, soft = solid.copy(), solid.copy()
    opened[80:120, 140:155] = 0
    soft[80:120, 140:155] = 0.7
    cloth = np.full((200, 300, 3), 120, np.uint8)
    room, blurred = cloth.copy(), cloth.copy()
    room[80:120, 140:155] = 20
    blurred[74:126, 134:161] = 20
    if fault:
        soft[80:120, 162:172] = 0.4
    frames, pictures = [opened, soft, solid], [room, blurred, cloth]
    if reverse:
        frames.reverse()
        pictures.reverse()
    rows = _alpha_health_rows("arm", frames, 3, pictures, source_start=50)
    assert rows[1]["source_frame"] == 51
    assert rows[1]["dip_pixels"] == (400 if fault else 0)
    assert _alpha_health_result(rows, "matte_interior_dips")[0] is not fault
    # A gap two frames away cannot clear a dip.
    frames.insert(1 if not reverse else 2, solid)
    pictures.insert(1 if not reverse else 2, cloth)
    rows = _alpha_health_rows("arm", frames, 4, pictures, source_start=50)
    assert not _alpha_health_result(rows, "matte_interior_dips")[0]
