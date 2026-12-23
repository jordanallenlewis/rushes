"""Measured camera exposure: conservative decision, static curve and QA warning."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest

from rushes.exposure import apply_lut, decide, filter_for, measure_arrays


def _frame(level: int, *, highlight: int | None = None) -> np.ndarray:
    out = np.full((80, 120, 3), level, np.uint8)
    if highlight is not None:
        out[:, :12] = highlight
    return out


def test_well_exposed_is_byte_untouched_and_off_is_unchanged():
    values = np.arange(256, dtype=np.uint8)
    well = decide(measure_arrays([_frame(150, highlight=230)]))
    assert not well["applied"]
    assert np.array_equal(apply_lut(values, well), values)
    assert filter_for(well) == ""
    off = decide(measure_arrays([_frame(85)]), "off")
    assert not off["applied"] and np.array_equal(apply_lut(values, off), values) and filter_for(off) == ""


def test_dark_take_gets_one_monotone_bounded_curve_without_new_white():
    measured = measure_arrays([_frame(v) for v in (82, 86, 84, 160, 83, 85, 81)])  # one odd frame is robustly ignored
    record = decide(measured)
    assert record["applied"] and 0 < record["stops"] <= 1.2
    ramp = np.arange(256, dtype=np.float64)
    lifted = apply_lut(ramp, record)
    assert np.all(np.diff(lifted) >= 0)
    assert lifted[0] == 0 and lifted[16] == 16 and lifted[235] == 235 and lifted[255] == 255
    assert lifted[84] > 110
    quantized = np.rint(lifted).astype(np.uint8)
    assert np.count_nonzero(quantized >= 235) == np.count_nonzero(ramp >= 235)
    assert np.array_equal(apply_lut(ramp, record), apply_lut(ramp, record))  # no per-frame adaptation
    assert "lutyuv=y=" in filter_for(record) and "min(maxval-1" in filter_for(record)


def test_curve_is_accepted_by_ffmpeg():
    record = decide(measure_arrays([_frame(80)] * 5))
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-threads",
            "2",
            "-f",
            "lavfi",
            "-i",
            "color=gray:s=16x16:d=0.04",
            "-vf",
            filter_for(record),
            "-frames:v",
            "1",
            "-f",
            "null",
            "-",
        ],
        check=True,
    )


def test_low_key_highlights_and_dark_skin_in_full_range_scene_stay_untouched():
    low_key = decide(measure_arrays([_frame(35, highlight=235) for _ in range(5)]))
    assert not low_key["applied"] and "highlight" in low_key["reason"]

    scene = np.full((100, 100, 3), 55, np.uint8)  # dark central subject
    scene[:, :30] = 220  # a full-range environment is evidence against global underexposure
    dark_skin = decide(measure_arrays([scene] * 5))
    assert not dark_skin["applied"] and "dark subject alone" in dark_skin["reason"]


def test_measurement_records_subject_method_and_numbers():
    face = [0.35, 0.2, 0.3, 0.3]
    rec = decide(measure_arrays([_frame(90)] * 5, [face] * 5))
    assert rec["samples"] == 5
    assert rec["subject_area"].startswith("face track")
    assert {"scene_p95", "scene_p99", "subject_p50", "subject_p75", "reason", "gain", "stops"} <= rec.keys()


def test_screen_led_main_role_is_never_measured_as_camera():
    from rushes.stages.picture import exposure_roles

    analysis = {"rushes": {"main": {"faces": [{"box": [0.3, 0.2, 0.3, 0.3]}]}}}
    assert exposure_roles({"main": "screen.mp4", "cam": None}, analysis, configured_cam=True) == []
    assert exposure_roles({"main": "camera.mp4", "cam": None}, analysis, configured_cam=False) == ["main"]
    assert exposure_roles({"main": "screen.mp4", "cam": "camera.mp4"}, {}, configured_cam=True) == ["cam"]


def test_picture_stage_records_role_measurement_and_filter(monkeypatch, ctx_factory):
    from rushes.artifacts import read_artifact
    from rushes.stages.picture import picture

    ctx = ctx_factory(
        **{
            "picture.layout": "single",
            "picture.fit": "pad",
            "picture.denoise": "off",
            "picture.lut": "",
            "picture.eq": "",
            "picture.exposure": "auto",
            "picture.exposure_strength": 1.0,
            "picture.plugins": [],
            "render.width": 640,
            "render.height": 360,
            "camoverlay.enabled": False,
        }
    )
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("edl.json").touch()
    ctx.w("analysis.json").touch()
    ingest = {"main": "camera.mp4", "cam": None}
    edl = {"pieces": [{"src0": 1.0, "src1": 3.0}]}
    analysis = {"rushes": {"main": {"faces": [{"t": 2.0, "box": [0.3, 0.2, 0.3, 0.3]}]}}}

    def artifact(_path, name):
        return {"ingest": ingest, "edl": edl, "analysis": analysis}[name]

    measured = decide(measure_arrays([_frame(80)] * 5))
    monkeypatch.setattr("rushes.stages.picture.read_artifact", artifact)
    monkeypatch.setattr("rushes.stages.picture.measure", lambda *_a, **_k: measured)
    picture(ctx)
    plan = read_artifact(ctx.w("picture.json"), "picture")
    record = plan["exposure"]["roles"]["main"]
    assert record["applied"] and record["role"] == "main" and record["samples"] == 5
    assert plan["pre"][-1] == filter_for(record) and plan["cam_pre"] == []


def test_exposure_artifact_invalidates_only_picture_consumers(ctx_factory):
    from rushes.pipeline import load_stages

    ctx = ctx_factory(**{"camoverlay.enabled": True, "layout.enabled": True, "thumbnails.count": 1})
    stages = load_stages()
    for name in ("layout", "camoverlay", "render", "thumbnails"):
        assert "work/picture.json" in stages[name].need_list(ctx.profile)
    assert "work/picture.json" not in stages["audio"].need_list(ctx.profile)


def test_subject_exposure_gate_is_always_warn_only(monkeypatch, ctx_factory, tmp_path):
    from rushes.stages.qa import QARun, subject_exposure_family

    ctx = ctx_factory()
    ctx.outdir = tmp_path
    (tmp_path / "work").mkdir()
    monkeypatch.setattr("rushes.stages.qa.decode_frame", lambda *_a, **_k: _frame(70))
    run = QARun(ctx, {}, tmp_path / "master.mp4", {"format": {"duration": "2"}})
    run._arts["work/picture.json"] = {"exposure": {"roles": {"main": {"applied": True}}}}
    run._arts["work/edl.json"] = {
        "runtime": 2,
        "out_fps": 30,
        "pieces": [{"src0": 0, "src1": 2, "out0": 0, "out1": 2}],
    }
    subject_exposure_family(run)
    assert run.gates["subject_exposure"] is False
    assert "subject_exposure" in run.warn_only
    assert run.info["subject_exposure"]["measured_in"] == "master"


@pytest.mark.parametrize(("pix_fmt", "scale", "dtype"), [("yuv420p", 1, "u1"), ("yuv420p10le", 4, "<u2")])
def test_filter_matches_the_reference_curve_in_8_and_10_bit(pix_fmt, scale, dtype):
    record = {"applied": True, "gain": 2.0}
    levels = np.array([16, 60, 100, 150, 230, 235])
    frame = np.repeat(levels, 16)[None, :].repeat(16, 0) * scale
    chroma = np.full(frame.size // 2, 128 * scale)
    raw = np.concatenate([frame.ravel(), chroma]).astype(dtype).tobytes()
    size = f"{frame.shape[1]}x{frame.shape[0]}"
    cmd = ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", pix_fmt, "-s", size, "-i", "-"]
    cmd += ["-vf", filter_for(record), "-f", "rawvideo", "-pix_fmt", pix_fmt, "-"]
    out = np.frombuffer(subprocess.run(cmd, input=raw, capture_output=True, check=True).stdout, dtype)
    got = out[: frame.shape[1]][8::16] / scale
    assert np.allclose(got, apply_lut(levels, record), atol=1)


def test_a_lift_stops_where_highlights_would_clip():
    """A dim subject under a pale sky: the subject alone asks for a full lift, the sky (and lit skin) has none to give."""

    def outdoors(sky: tuple[int, int, int]) -> np.ndarray:
        frame = _frame(80)
        frame[:24] = sky
        return frame

    room = decide(measure_arrays([_frame(80)] * 5))
    held = decide(measure_arrays([outdoors((120, 170, 228))] * 5))
    assert room["stops"] > 0.8
    assert held["stops"] < room["stops"] / 2
    codes = 16 + 219 * np.array([0.2126 * 120 + 0.7152 * 170 + 0.0722 * 228]) / 255
    lift = (apply_lut(codes, held) - codes)[0] * 255 / 219
    assert 228 + lift < 250  # the blue of the sky survives

    # one bright moment in the take limits the one gain the whole take gets
    moment = decide(measure_arrays([_frame(80)] * 6 + [outdoors((120, 170, 245))]))
    assert not moment["applied"] and "clip skin or sky" in moment["reason"]

    # a small lamp, a dark blue stage light and an already white window take nothing away from a dim room
    lamp, neon, window = _frame(80), _frame(80), _frame(80)
    lamp[:8, :12] = 235
    neon[:, :30] = (0, 20, 235)
    window[:4] = 255
    for frame in (lamp, neon, window):
        assert decide(measure_arrays([frame] * 5))["headroom"] >= room["stops"]
