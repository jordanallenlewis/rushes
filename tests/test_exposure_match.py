"""Synthetic camera footage only. Check the measured plan and the actual FFmpeg pixels."""

import subprocess
from dataclasses import asdict, replace

import numpy as np
import pytest

from rushes.exposure import decide, filter_for, measure_arrays
from rushes.exposure_match import cut_steps, filters, plan_match, samples, source_filter, timeline
from rushes.hardware import mezzanine_encoder
from rushes.render.compose import Source, WindowSources, compose_window
from rushes.render.fastpath import video_graph
from rushes.render.windows import Window
from rushes.timeline import frame_pieces

FPS = 10
FF = ["ffmpeg", "-v", "error", "-threads", "1"]


def clip(subject, background=None):
    rgb = np.empty((len(subject), 36, 64, 3), np.uint8)
    rgb[:] = np.array(subject if background is None else background)[:, None, None, None]
    rgb[:, :, 16:48] = np.array(subject)[:, None, None, None]
    # A fixed horizontal feature on both walls gives the camera a recognisable view.
    rgb[:, :10, :16] //= 2
    rgb[:, :10, -16:] //= 2
    return rgb


def plan(rgb, spans=None, mode="auto", scenes=(), faces=None):
    pieces = frame_pieces(spans or [(0, len(rgb) / FPS)], FPS)
    rows = samples(rgb[::2], faces or [], 5, 0)
    rec = plan_match(rows, mode, 1, 0.9, 0, FPS, scenes)
    return pieces, dict(pre=[], width=64, height=36, fit="pad", exposure=dict(roles={"main": rec})), rec, rows


def video(tmp_path, rgb):
    path = tmp_path / "camera.mkv"
    subprocess.run(
        [
            *FF,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "64x36",
            "-r",
            "10",
            "-i",
            "-",
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "ffv1",
            str(path),
        ],
        input=rgb.tobytes(),
        check=True,
    )
    return path


def pixels(path, graph=None):
    args = ["-filter_complex", graph, "-map", "[v]"] if graph else []
    raw = subprocess.check_output(
        [*FF, "-i", str(path), *args, "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"]
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, 54, 64)


def test_reference_includes_discarded_footage(tmp_path):
    rgb = clip([80] * 30 + [130] * 150)
    pieces, p, rec, rows = plan(rgb, [(0, 3), (16, 18)])
    assert rec["matched"] and rec["reference"]["subject"] > 120
    assert "cuts" not in rec and rec["match_samples"] == len(rows)
    cut = cut_steps(rec, rows, pieces, FPS, "main")[0]
    assert cut["before"] > 40 and cut["after"] < 2
    assert rec["stretches"][0]["after"]["subject"] > 120
    out = pixels(video(tmp_path, rgb), video_graph(pieces, FPS, p, None, None, False))
    assert len(out) == 50 and np.ptp(out[:, 16, 32]) < 3
    assert source_filter(rec, 1) == filters(timeline(p, "main", pieces, FPS), 0, 30)[1:]
    assert not source_filter(rec, 17)
    assert not timeline(p, "cam", pieces, FPS)


def test_slow_change_window_chunks_equal_full_render(tmp_path):
    rgb = clip([85] * 20 + list(range(85, 135)) + [135] * 80)
    pieces, p, rec, rows = plan(rgb)
    assert rec["matched"]
    path = video(tmp_path, rgb)
    spans = timeline(p, "main", pieces, FPS)
    sources = WindowSources(FPS, "10", 64, 36, "yuv420p", [(0, Source(str(path), 0, len(rgb)))], match=spans)

    def render(a, b):
        dst = tmp_path / f"{a}-{b}.mkv"
        compose_window(Window(a / FPS, b / FPS, a, b, ()), sources, None, mezzanine_encoder("ffv1", "yuv420p"), dst)
        return pixels(dst)

    whole = render(0, len(rgb))
    assert np.array_equal(whole, np.concatenate([render(0, 41), render(41, 68), render(68, len(rgb))]))
    assert np.array_equal(whole, pixels(path, video_graph(pieces, FPS, p, None, None, False)))
    y = whole[:, 16, 32].astype(int)
    assert np.ptp(y[:20]) == np.ptp(y[75:]) == 0
    assert np.ptp(y) < 10 and abs(np.diff(y)).max() <= 3


def test_late_background_and_refined_interior_step():
    rgb = clip([80] * 31 + [130] * 119, [95] * 61 + [155] * 89)
    pieces, p, rec, rows = plan(rgb, faces=[dict(t=0, box=[0.4, 0.2, 0.2, 0.2])], scenes=[{"t": 3.1}, {"t": 6.1}])
    spans = timeline(p, "main", pieces, FPS)
    assert spans[0][:2] == (0, 31)
    assert spans[1][:2] == (31, 61)
    assert spans[1][2][1] != 1
    assert max(abs(s[2][0]) for s in spans) <= 0.9
    assert all("background" in s["after"] for s in rec["stretches"])


def test_clipped_majority_loses_and_white_balance_is_bounded():
    rgb = clip([95] * 40 + [150] * 80)
    rgb[:40, :, :, 2] += 30
    rgb[40:, :, 16:26] = 255
    _, _, rec, _ = plan(rgb)
    assert "less clipping" in rec["reference_reason"]
    assert rec["reference"]["subject"] < 110
    assert any(0 < abs(s["start"][2]) <= 5 for s in rec["stretches"])


@pytest.mark.parametrize("level", [28, 160])
def test_steady_no_match_even_with_one_flash(level):
    rgb = clip([level] * 80)
    rgb[36] = 255
    for mode in ("auto", "match"):
        pieces, p, rec, rows = plan(rgb, mode=mode)
        assert not rec["matched"]
        assert not timeline(p, "main", pieces, FPS)
        original = filter_for(decide(measure_arrays([rgb[0]])))
        p["pre"] = [original] if mode == "auto" and original else []
        assert video_graph(pieces, FPS, p, None, None, False) == video_graph(pieces, FPS, dict(p, exposure={}), None, None, False)


@pytest.mark.parametrize("seconds", [0.8, 1.4])
def test_a_short_exposure_jump_inside_a_piece_is_evened_out(tmp_path, seconds):
    """#696: the camera's exposure jumps mid-sentence and comes back a moment later."""
    n = round(seconds * FPS)
    level = [140] * 60 + [205] * n + [140] * 90
    rgb = clip(level)
    faces = [dict(t=i / 5, box=[0.4, 0.2, 0.2, 0.2]) for i in range(len(rgb) // 2)]
    pieces, p, rec, rows = plan(rgb, faces=faces, scenes=[{"t": 6.0}, {"t": 6.0 + seconds}])
    assert [s[:2] for s in timeline(p, "main", pieces, FPS)] == [(60, 60 + n)]  # split exactly at the step
    y = pixels(video(tmp_path, rgb), video_graph(pieces, FPS, p, None, None, False))[:, 12:36, 24:40].mean(axis=(1, 2))
    assert np.ptp(y) < 0.4 * 65 * 219 / 255


def test_a_fade_or_a_passing_face_shadow_is_no_exposure_jump():
    faces = [dict(t=i / 5, box=[0.4, 0.2, 0.2, 0.2]) for i in range(80)]
    shadow = clip([140] * 60 + [70] * 12 + [140] * 88, [140] * 160)  # only the subject changes
    fade = clip([140] * 148 + [int(v) for v in np.linspace(130, 0, 12)])
    for rgb in (shadow, fade):
        assert not plan(rgb, faces=faces)[2]["matched"]


def gate(ctx_factory, p, rows, pieces, mode="auto"):
    from rushes.stages.qa import QARun, subject_exposure_family

    ctx = ctx_factory()
    run = QARun(ctx, {"max_subject_step": 18}, ctx.work / "master.mp4", {})
    run._arts["work/picture.json"] = {"exposure": dict(p["exposure"], mode=mode)}
    run._arts["work/edl.json"] = {"pieces": [asdict(piece) for piece in pieces], "out_fps": FPS}
    run._arts["work/analysis.json"] = {"rushes": {"main": {"light": rows}}}
    subject_exposure_family(run)
    return run


@pytest.mark.parametrize("mode", ["auto", "off", "match"])
def test_capped_step_warns_in_auto_and_off(mode, ctx_factory):
    pieces, p, rec, rows = plan(clip([25] * 30 + [175] * 60), [(0, 3), (3, 9)], mode)
    assert cut_steps(rec, rows, pieces, FPS, "main")[0]["after"] > 18
    run = gate(ctx_factory, p, rows, pieces, mode)
    assert not run.gates["subject_step"]
    assert ("subject_step" in run.warn_only) == (mode != "match")
    if mode == "auto":
        assert "match_max_stops" in run.notices[-1]


def test_an_interview_whose_light_changes_matches_across_the_cut(tmp_path, ctx_factory, monkeypatch):
    """#377, the issue's take through the picture stage, the render graph and QA: a darker, cooler first part, the
    subject brightens at a cut between two answers and the room follows three seconds later."""
    from rushes.artifacts import read_artifact
    from rushes.gatehelp import GATE_HELP
    from rushes.stages.picture import picture

    rgb = clip([85] * 60 + [125] * 180, [75] * 90 + [110] * 150)
    rgb[:60, ..., 2] += 8
    path = video(tmp_path, rgb)
    faces = [dict(t=i / 5, box=[0.4, 0.2, 0.2, 0.2]) for i in range(120)]
    rows = samples(rgb[::2], faces, 5, 0)
    track = dict(faces=faces, light=rows, scenes=[{"t": 6.0}, {"t": 9.0}])
    inputs = dict(ingest=dict(main=str(path), duration=24, fps=FPS), analysis=dict(rushes=dict(main=track)))
    monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, name: inputs[name])
    pieces = frame_pieces([(1, 6), (6.5, 20)], FPS)
    steps, gates = {}, {}
    for mode in ("off", "match"):
        values = {"layout": "single", "fit": "pad", "denoise": "off", "lut": "", "eq": "", "exposure": mode}
        ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 64, "render.height": 36})
        ctx.work.mkdir(parents=True, exist_ok=True)
        ctx.w("analysis.json").touch()
        picture(ctx)
        doc = read_artifact(ctx.w("picture.json"), "picture")
        y = pixels(path, video_graph(pieces, FPS, doc, None, None, False))[:, 12:36, 24:40].mean(axis=(1, 2))
        steps[mode] = abs(y[50] - y[49])  # the delivered pixels on both sides of the cut
        gates[mode] = gate(ctx_factory, doc, rows, pieces, mode).gates["subject_step"]
    assert steps["off"] > 25 and steps["match"] < 5
    assert gates == {"off": False, "match": True}
    stretches = doc["exposure"]["roles"]["main"]["stretches"]
    # Subject and room are darker by the same share, so one gain lifts both; the cooler tint goes too.
    assert 1.4 < stretches[0]["start"][4] <= 2**0.9 and stretches[0]["start"][2] < 0
    assert max(abs(s["start"][0]) for s in stretches) <= 0.9  # recorded and bounded
    assert all(s["before"]["subject"] and s["after"]["subject"] for s in stretches)
    assert GATE_HELP["subject_step"].profile_key == "picture.exposure"


def test_light_measured_by_an_older_version_is_said_and_never_left_out_silently(tmp_path, ctx_factory, monkeypatch):
    """An update changed what is measured; a run that starts after the analysis still finds the old rows."""
    from rushes.exposure_match import SPREAD, outdated
    from rushes.stages.picture import picture

    rgb = clip([85] * 30 + [125] * 60)
    path, faces = video(tmp_path, rgb), [dict(t=i / 5, box=[0.4, 0.2, 0.2, 0.2]) for i in range(45)]
    rows = samples(rgb[::2], faces, 5, 0)
    old = [[*row[: -1 - len(SPREAD)], row[-1]] for row in rows]
    assert outdated(old) and not outdated(rows) and not outdated([])
    for light, warned in ((old, True), (rows, False)):
        track = dict(faces=faces, light=light, scenes=[])
        inputs = dict(ingest=dict(main=str(path), duration=9, fps=FPS), analysis=dict(rushes=dict(main=track)))
        monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, name, inputs=inputs: inputs[name])
        values = {"layout": "single", "fit": "pad", "denoise": "off", "lut": "", "eq": "", "exposure": "auto"}
        ctx = ctx_factory(**{f"picture.{k}": v for k, v in values.items()}, **{"render.width": 64, "render.height": 36})
        ctx.work.mkdir(parents=True, exist_ok=True)
        ctx.w("analysis.json").touch()
        said = []
        monkeypatch.setattr(
            ctx.events, "notice", lambda kind, message, said=said, **k: said.append((kind, message, k.get("fix")))
        )
        picture(ctx)
        assert [k for k, m, fix in said if "older Rushes" in m and "again" in fix] == (["warning"] if warned else [])


def test_capped_step_does_not_hide_uncapped_failure(ctx_factory):
    pieces, p, rec, rows = plan(clip([25] * 30 + [175] * 60), [(0, 3), (3, 9)])
    # A short, uncapped dip just before the second join.
    pieces = frame_pieces([(0, 3), (3, 6), (6, 9)], FPS)
    for row in rows[27:30]:
        row[1] -= 22
    run = gate(ctx_factory, p, rows, pieces)
    assert not run.gates["subject_step"] and "subject_step" not in run.warn_only
    assert run.info["subject_step"]["after"] == 22


def other_room(count):
    return np.roll(clip([180] * count), 12, axis=1)


@pytest.mark.parametrize("mode", ["auto", "match"])
def test_distinct_rooms_keep_their_light(ctx_factory, mode):
    rgb = np.concatenate([clip([65] * 40), other_room(80)])
    assert not plan(rgb, mode=mode)[2]["matched"]
    pieces, p, rec, rows = plan(rgb, [(0, 4), (4, 12)], mode)
    assert len(rec["setups"]) == 2
    assert not timeline(p, "main", pieces, FPS)
    assert cut_steps(rec, rows, pieces, FPS, "main") == [dict(t=4, setups=[1, 2], same_setup=False)]
    assert "subject_step" not in gate(ctx_factory, p, rows, pieces, mode).gates


def test_return_to_room_uses_only_that_rooms_reference(ctx_factory):
    rgb = np.concatenate([other_room(40), clip([80] * 30), other_room(60), clip([130] * 60)])
    pieces, p, rec, rows = plan(rgb)
    assert len(rec["setups"]) == 2
    assert [r[:2] for r in timeline(p, "main", pieces, FPS)] == [(40, 70)]
    pieces, p, rec, rows = plan(rgb, [(0, 4), (4, 7), (13, 19)])
    cross, same = cut_steps(rec, rows, pieces, FPS, "main")
    assert not cross["same_setup"] and same["same_setup"]
    assert same["before"] > 40 and same["after"] < 2
    assert gate(ctx_factory, p, rows, pieces).gates["subject_step"]


def test_pan_has_no_fixed_setup(ctx_factory):
    wall = np.random.default_rng(5).integers(20, 110, size=(36, 200, 3), dtype=np.uint8)
    rgb = np.stack([wall[:, i : i + 64] + (90 if i >= 40 else 0) for i in range(100)])
    pieces, p, rec, rows = plan(rgb, [(0, 4), (4, 10)])
    assert not rec["setups"] and not timeline(p, "main", pieces, FPS)
    assert cut_steps(rec, rows, pieces, FPS, "main")[0]["setups"] == [0, 0]
    assert "subject_step" not in gate(ctx_factory, p, rows, pieces).gates


def test_lost_face_uses_nearest_box_in_same_room(ctx_factory):
    rgb = clip([35] * 120)
    rgb[:, 6:30, 16:26] = 155
    rgb = np.concatenate([other_room(30), rgb])
    faces = [dict(t=2.8, box=[0.6, 0.2, 0.1, 0.25]), dict(t=9, box=[0.26, 0.2, 0.12, 0.25])]
    pieces, p, rec, rows = plan(rgb, [(0, 3), (3, 9), (9, 15)], faces=faces)
    assert not rec["matched"]
    cut = cut_steps(rec, rows, pieces, FPS, "main")[1]
    assert min(cut["levels"]) > 130 and cut["after"] == 0
    assert gate(ctx_factory, p, rows, pieces).gates["subject_step"]


@pytest.mark.parametrize(("pix", "scale", "dtype"), [("yuv420p", 1, "u1"), ("yuv420p10le", 4, "<u2")])
def test_ramp_never_clips_or_overlifts_shadows(pix, scale, dtype):
    levels = np.arange(256 * scale)
    frame = np.tile(levels, (16, 1))
    raw = np.r_[frame.ravel(), np.full(frame.size // 2, 128 * scale)].astype(dtype)
    vf = filters([(0, 1, (0.9, 0.9, 5, -5))], 0, 1)[1:]
    got = subprocess.check_output(
        [*FF, "-f", "rawvideo", "-pix_fmt", pix, "-s", f"{len(levels)}x16", "-i", "-", "-vf", vf, "-f", "rawvideo", "-"],
        input=raw.tobytes(),
    )
    y = np.frombuffer(got, dtype)[: len(levels)].astype(int)
    assert np.all(np.diff(y) >= 0)
    assert np.array_equal(y >= 235 * scale, levels >= 235 * scale)
    assert (y - levels)[: 32 * scale + 1].max() <= 5 * scale


@pytest.mark.parametrize("mode", ["auto", "match"])
@pytest.mark.parametrize("scene", ["steady", "shift", "two_rooms"])
def test_picture_uses_proxy_and_preserves_steady_filter(tmp_path, ctx_factory, monkeypatch, mode, scene):
    from rushes.artifacts import read_artifact
    from rushes.exposure import measure
    from rushes.stages.picture import picture

    ctx = ctx_factory(
        **{
            "picture.layout": "single",
            "picture.fit": "pad",
            "picture.denoise": "light",
            "picture.exposure": mode,
            "picture.lut": "",
            "picture.eq": "contrast=1.01",
            "render.width": 64,
            "render.height": 36,
        }
    )
    rgb = clip([70] * 30 + [135 if scene == "shift" else 70] * 60)
    if scene == "two_rooms":
        rgb[30:] = np.roll(clip([45] * 60), 12, axis=1)
    path = video(tmp_path, rgb)
    faces = [dict(t=i / 5, box=[0.4, 0.2, 0.2, 0.2]) for i in range(45)]
    track = dict(faces=faces, light=samples(rgb[::2], faces, 5, 0))
    inputs = dict(ingest=dict(main=str(path), duration=9, fps=FPS), analysis=dict(rushes=dict(main=track)))
    ctx.work.mkdir(parents=True, exist_ok=True)
    for key in inputs:
        ctx.w(f"{key}.json").touch()
    monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda path, name: inputs[name])
    picture(ctx)
    result = read_artifact(ctx.w("picture.json"), "picture")
    rec = result["exposure"]["roles"]["main"]
    assert rec["matched"] == (scene == "shift")
    expected = ["hqdn3d=1.5:1.5:6:6", "eq=contrast=1.01"]
    if scene != "shift" and mode == "auto":  # nothing to match: the take-wide lift, as ever
        expected.append(filter_for(measure(path, [dict(src0=0, src1=9)], track, 0, "auto", 1)))
        assert rec["stretches"][0]["after"]["subject"] > rec["stretches"][0]["before"]["subject"]
    assert result["pre"] == expected and not result["cam_pre"]


def test_camera_offset_held_frames_and_short_origin():
    pieces, p, rec, rows = plan(clip([80] * 30 + [130] * 60))
    rec["offset"] = 0.5
    p["exposure"]["roles"] = {"cam": rec}
    assert not timeline(p, "main", pieces, FPS)
    assert timeline(p, "cam", pieces, FPS, 17)[0][:2] == (-17, 13)
    assert source_filter(rec, 3.4) and not source_filter(rec, 3.5)


def test_hold_uses_frozen_frame_for_render_and_qa():
    pieces, p, rec, rows = plan(clip([80] * 30 + [130] * 60), [(0, 5), (5, 9)])
    pieces[0] = replace(pieces[0], hold=((25, 50),))
    assert timeline(p, "main", pieces, FPS)[0][:2] == (0, 50)
    cut = cut_steps(rec, rows, pieces, FPS, "main")[0]
    assert cut["before"] > 40 and cut["after"] < 2
    assert cut_steps(rec, rows, pieces, FPS, "cam")[0]["before"] == 0
    pieces = frame_pieces([(0, 2), (2, 9)], FPS)
    pieces[1] = replace(pieces[1], hold=((0, 10),))
    assert timeline(p, "main", pieces, FPS)[0][:2] == (0, 20)
    assert cut_steps(rec, rows, pieces, FPS, "main")[0] == cut | {"t": 2}


def test_camera_card_processed_piece_and_thumbnail_use_original_clock(tmp_path):
    from PIL import Image

    from rushes.media import output_colour
    from rushes.picture.camoverlay import _decode
    from rushes.stages.layout import render_face
    from rushes.stages.thumbnails import _grab

    rgb = clip([80] * 30 + [130] * 60)
    _, _, rec, _ = plan(rgb)
    path = video(tmp_path, rgb)
    src = dict(path=str(path), frames=90, f0=0, exposure=rec)
    crop = (0, 0, 64, 36)
    card = np.stack(list(_decode(src, crop, (64, 36), FPS, "rgb24")))
    assert np.ptp(card[:, 16, 32, 0]) < 4
    still = _grab(str(path), 1, tmp_path / "thumb.png", rec)
    assert abs(int(np.asarray(Image.open(still))[16, 32, 0]) - 130) < 4
    # Processed frame zero belongs to the second, already bright piece.
    processed = dict(path=str(path), frames=10, f0=0, grade_offset=30)
    dst = tmp_path / "face.mkv"
    render_face([processed], crop, (64, 36), FPS, output_colour(None, 36), dst, rec)
    assert np.array_equal(pixels(dst), pixels(path)[:10])


def test_setup_start_uses_refined_frame_without_edit():
    rgb = np.concatenate([other_room(29), clip([80] * 31 + [130] * 60)])
    pieces, p, rec, _ = plan(rgb, scenes=[{"t": 2.9}])
    assert rec["stretches"][0]["src1"] == rec["stretches"][1]["src0"] == 2.9
    assert timeline(p, "main", pieces, FPS)[0][:2] == (29, 60)


def test_take_lift_ignores_distant_face_detections():
    from rushes.exposure import nearest_box

    box = [0.4, 0.2, 0.2, 0.2]
    track = {"faces": [{"t": 1, "box": box}]}
    assert nearest_box(track, 1.75) == box
    assert nearest_box(track, 2) is None


@pytest.mark.parametrize("name", ["skin", "bokeh"])
def test_only_camera_clip_refresh_adds_picture_input(ctx_factory, monkeypatch, name):
    from rushes.pipeline import load_stages

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    stage = load_stages()[name]
    ctx.w("ingest.json").write_text('{"main":"main.mp4"}')
    assert ctx.w("picture.json") not in stage.input_paths(ctx)
    ctx.w("ingest.json").write_text('{"main":"main.mp4","cam":"cam.mp4"}')
    assert ctx.w("picture.json") not in stage.input_paths(ctx)
    monkeypatch.setattr("rushes.stages.layout.face_spans", lambda _: [{"f0": 0, "f1": 10}])
    assert ctx.w("picture.json") in stage.input_paths(ctx)
    assert "work/picture.json" in stage.need_list(ctx.profile)


def test_zero_stop_limit_still_reports_capped_step_with_static_lift():
    from rushes.exposure import apply_lut

    pieces, _, _, rows = plan(clip([25] * 30 + [175] * 60), [(0, 3), (3, 9)])
    rec = plan_match(rows, "auto", 1, 0, 0, FPS)
    assert not rec["matched"]
    rec.update(applied=True, gain=1.4, mode="auto", strength=1)
    cut = cut_steps(rec, rows, pieces, FPS, "main")[0]
    assert cut["capped"]
    assert cut["after"] == round(float(np.ptp(apply_lut(np.array(cut["levels"]), rec))), 2)


@pytest.mark.parametrize("view", ["hidden", "before", "after", "full", "card", "pip"])
def test_subject_step_requires_camera_on_both_sides(ctx_factory, view):
    from rushes.stages.qa import QARun, subject_exposure_family

    pieces, _, rec, rows = plan(clip([25] * 30 + [175] * 60), [(0, 3), (3, 9)], "match")
    ctx = ctx_factory()
    run = QARun(ctx, {}, ctx.work / "master.mp4", {})
    run._arts["work/picture.json"] = {
        "layout": "pip" if view == "pip" else "single",
        "exposure": {"roles": {"cam": rec}, "mode": "match"},
    }
    run._arts["work/edl.json"] = {"pieces": [asdict(piece) for piece in pieces], "out_fps": FPS}
    run._arts["work/analysis.json"] = {"rushes": {"cam": {"light": rows}}}
    spans = {"before": [(0, 30)], "after": [(30, 90)], "full": [(0, 90)]}
    run._arts["work/layout.json"] = {"appearances": [dict(f0=a, f1=b) for a, b in spans.get(view, [])]}
    run._arts["work/camoverlay.json"] = {"overlays": [dict(out0=2, out1=4)] if view == "card" else []}
    subject_exposure_family(run)
    if view in {"hidden", "before", "after"}:
        assert "subject_step" not in run.gates
    else:
        assert run.gates["subject_step"] is False


def test_a_match_stops_where_highlights_would_clip():
    """The light drops for a while; the sky in the picture has no room for the lift that would even the subject out."""

    def stops(sky):
        rgb = clip([150] * 80 + [90] * 40 + [150] * 40)
        rgb[:, :12, 16:48] = sky
        faces = [dict(t=i / 5, box=[0.35, 0.5, 0.3, 0.45]) for i in range(80)]
        _, _, rec, rows = plan(rgb, faces=faces)
        return rec["matched"], max(max(s["start"][0], s["end"][0]) for s in rec["stretches"])

    (_, free), (matched, some), held = stops((90, 90, 90)), stops((140, 180, 222)), stops((140, 190, 238))
    assert free > 0.5
    assert matched and 0 < some < free
    assert held == (False, 0)  # its blue would reach the end of the range with a tenth of a stop


def dimmed(share, sky=None):
    """A white studio whose first seconds are faded: every pixel at ``share`` of what the same view shows later."""
    rgb = np.empty((160, 36, 64, 3), np.uint8)
    rgb[:] = 250
    rgb[:, 20:, :] = (200, 190, 180)
    rgb[:, :10, :12] = 90
    rgb[:, 8:30, 22:42] = (150, 118, 100)
    rgb[:60] = np.rint(rgb[:60] * share)
    if sky:
        rgb[:, :8, 14:] = sky
    return rgb, [dict(t=i / 5, box=[0.36, 0.25, 0.28, 0.5]) for i in range(80)]


def test_an_evenly_dimmed_part_comes_all_the_way_back(tmp_path):
    """A programme that fades its opening: the curve would stop at the white wall and leave the face dark."""
    rgb, faces = dimmed(0.64)
    pieces, p, rec, _ = plan(rgb, faces=faces)
    first, last = rec["stretches"][0], rec["stretches"][-1]
    assert first["start"][4] == pytest.approx(1 / 0.64, abs=0.04)
    assert first["after"]["face"] == pytest.approx(last["after"]["face"], abs=3)
    path = video(tmp_path, rgb)
    out = pixels(path, f"[0:v]{filters(timeline(p, 'main', pieces, FPS), 0, len(rgb)).lstrip(',')}[v]").astype(int)
    assert abs(out[20] - out[120]).max() <= 4  # light and colour


def seen(light, exposure=1.0):
    """What a camera writes for a surface that gives back this much light."""
    return np.rint(255 * np.clip(1.099 * np.power(np.array(light) * exposure, 0.45) - 0.099, 0, 1)).astype(np.uint8)


WALLS = dict(blue=(0.25, 0.36, 0.46), teal=(0.16, 0.40, 0.42), green=(0.27, 0.40, 0.30), wood=(0.40, 0.25, 0.14))
SKINS = dict(light=(0.62, 0.45, 0.37), mid=(0.42, 0.25, 0.18), dark=(0.08, 0.04, 0.025))


def two_parts(tmp_path, wall, skin, room, person, extra=()):
    """The first 6 s with less light on the room and the person, then 10 s as they should be. Returns the colour of the wall,
    the skin and ``extra`` surfaces (at the left edge): recorded, matched, wanted."""
    import cv2

    def frame(on_room, on_person):
        rgb = np.empty((36, 64, 3), np.uint8)
        rgb[:] = seen(wall, on_room)
        rgb[:8, 40:] = seen((0.05, 0.05, 0.05), on_room)  # a shelf: the view is recognised by it
        rgb[8:28, 24:40] = seen(skin, on_person)
        for k, light in enumerate(extra):
            rgb[12 + 6 * k : 18 + 6 * k, :4] = seen(light, on_room)
        return rgb

    rgb = np.stack([frame(room, person)] * 60 + [frame(1, 1)] * 100)
    pieces, p, rec, _ = plan(rgb, faces=[dict(t=i / 5, box=[0.4, 0.25, 0.2, 0.5]) for i in range(80)])
    assert rec["matched"] and rec["reference_reason"] == "most recorded seconds"
    path = video(tmp_path, rgb)
    raw, out = pixels(path), pixels(path, video_graph(pieces, FPS, p, None, None, False))
    spots = [(20, 14), (18, 32), *((14 + 6 * k, 1) for k in range(len(extra)))]
    shown = [cv2.cvtColor(f, cv2.COLOR_YUV2RGB_I420) for f in (raw[30], out[30], raw[120])]
    return [[f[y : y + 2, x : x + 2].reshape(-1, 3).mean(axis=0) for f in shown] for y, x in spots]


def cast(colour, want):
    """How far a colour is off without its brightness (CIE a*, b*), and how much of that is towards blue-green."""
    from rushes.look.read import lab

    (_, a, b) = np.asarray(lab(np.asarray(colour))).ravel() - np.asarray(lab(np.asarray(want))).ravel()
    return float(np.hypot(a, b)), float(-a - b) / 2**0.5


@pytest.mark.parametrize("skin", list(SKINS))
@pytest.mark.parametrize("wall", list(WALLS))
@pytest.mark.parametrize(("room", "person"), [(0.6, 0.6), (0.85, 0.6), (0.6, 0.8)], ids=["both", "person", "room"])
def test_a_coloured_wall_puts_no_tint_on_a_face(tmp_path, wall, skin, room, person):
    """#1101: a blue wall in more light is a stronger blue. That difference was taken for a tint of the light and laid over
    the whole picture, and the face kept its pale colour in the dark: it came out blue-green."""
    _, (raw, matched, want) = two_parts(tmp_path, WALLS[wall], SKINS[skin], room, person)
    before, after = cast(raw, want), cast(matched, want)
    print(f"off in colour {before[0]:.1f} recorded, {after[0]:.1f} matched; towards blue-green {after[1]:.1f}")
    assert after[0] <= max(3.0, before[0])
    assert after[1] <= 2.0


BRIGHT = dict(sky=(0.60, 0.76, 0.95), yellow=(0.65, 0.55, 0.02), vest=(0.50, 0.68, 0.03), red=(0.45, 0.08, 0.07))


@pytest.mark.parametrize(("room", "person"), [(0.7, 0.7), (0.85, 0.7)], ids=["both", "person"])
@pytest.mark.parametrize("name", list(BRIGHT))
def test_bright_and_strong_colours_stay_what_they_are(tmp_path, name, room, person):
    rows = two_parts(tmp_path, (0.42, 0.40, 0.37), SKINS["mid"], room, person, extra=(BRIGHT[name],))
    raw, matched, want = rows[2]
    print(f"{name}: off in colour {cast(raw, want)[0]:.1f} recorded, {cast(matched, want)[0]:.1f} matched")
    assert cast(matched, want)[0] <= max(6.0, cast(raw, want)[0])
    assert np.ptp(matched) > 0.8 * np.ptp(want)


@pytest.mark.parametrize(
    ("room", "person", "limits"),
    [(1.0, 1.5, (5.0, 4.3, 6.2)), (1.0, 1.25, (3.1, 2.3, 2.7)), (0.95, 0.7, (5.8, 3.6, 1.4))],
)
@pytest.mark.parametrize("neutral", [0.18, 0.95], ids=["grey card", "window"])
def test_strong_colours_when_only_the_persons_light_changes(tmp_path, room, person, limits, neutral):
    """The limits are the a*/b* errors with the original luma correction, rounded up."""
    shirt = [(0.04, 0.08, 0.65), (0.65, 0.04, 0.03), (0.55, 0.04, 0.6)]
    rows = two_parts(tmp_path, (0.42, 0.40, 0.37), SKINS["light"], room, person, extra=[*shirt, (neutral,) * 3])
    for (raw, matched, want), limit in zip(rows, (1, 3, *limits, 1), strict=True):
        before, after = cast(raw, want)[0], cast(matched, want)[0]
        assert after <= limit, (before, after)


def full_range(tmp_path, rgb):
    """A recording as phones and webcams make it: full range, and tagged so."""
    path = tmp_path / "phone.mp4"
    size = f"{rgb.shape[2]}x{rgb.shape[1]}"
    raw = ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-r", str(FPS), "-i", "-"]
    look = ["-vf", "scale=out_color_matrix=bt709:out_range=pc,format=yuvj420p", "-color_range", "pc", "-colorspace", "bt709"]
    look += ["-color_primaries", "bt709", "-color_trc", "bt709", "-c:v", "libx264", "-crf", "1"]
    subprocess.run([*FF, *raw, *look, str(path)], input=rgb.tobytes(), check=True)
    return path


@pytest.mark.parametrize(
    ("params", "want"),
    [(None, 60), ((0.0, 1.0, 0, 0, 1.2), 72), ((0.3, 1.0, 0, 0, 1.0), 74), ((-0.3, 1.0, 0, 0, 1.0), 49)],
    ids=["as recorded", "even", "lift", "darker"],
)
def test_a_full_range_recording_keeps_its_grey_and_its_contrast(tmp_path, params, want):
    from rushes.media import output_colour, probe, video_stream

    path = full_range(tmp_path, np.full((3, 36, 64, 3), 60, np.uint8))
    colour = output_colour(video_stream(probe(path)))
    assert colour.src_range == "pc"
    vf = colour.tag() + (filters([(0, 3, params)], 0, 3) if params else "")
    vf += ",scale=in_color_matrix=bt709:out_range=pc,format=rgb24"
    raw = subprocess.check_output([*FF, "-i", str(path), "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-"])
    rgb = np.frombuffer(raw, np.uint8).reshape(-1, 3)
    assert np.ptp(rgb, axis=1).max() <= 2
    assert rgb.mean() == pytest.approx(want, abs=3)


def test_a_full_range_camera_card_and_cover_keep_their_grey(tmp_path):
    from PIL import Image

    from rushes.picture.camoverlay import _decode
    from rushes.stages.thumbnails import _grab

    rgb, faces = dimmed(0.64)
    grey = np.repeat(rgb.mean(axis=3, keepdims=True), 3, axis=3).astype(np.uint8)
    _, _, rec, _ = plan(grey, faces=faces)
    assert rec["stretches"][0]["start"][4] > 1
    path = full_range(tmp_path, grey)
    src = dict(path=str(path), frames=5, f0=0, exposure=rec, matrix="bt709", range="pc")
    card = next(iter(_decode(src, (0, 0, 64, 36), (64, 36), FPS, "rgb24")))
    cover = np.asarray(Image.open(_grab(str(path), 1, tmp_path / "cover.png", rec)).convert("RGB"))
    for shown in (card, cover):
        assert np.ptp(shown.astype(int), axis=2).max() <= 3
        assert abs(shown[28:, 50:].astype(int) - grey[120, 28:, 50:]).max() <= 6


def test_the_highlight_limit_counts_the_colour_that_grows_with_the_light():
    from rushes.exposure import clip_table
    from rushes.exposure_match import _table

    luma_only = clip_table(lambda codes, stops: codes * 2**stops, 1.0)
    with_colour = clip_table(lambda codes, stops: codes * 2**stops, 1.0, lambda stops: 2**stops)
    real = np.triu(np.ones((256, 256), bool))  # the brightest channel is never darker than the luma
    assert (with_colour <= luma_only)[real].all() and with_colour[150, 210] < luma_only[150, 210]
    assert (np.diag(with_colour) == np.diag(luma_only)).all()  # grey has no colour that grows
    assert _table()[150, 210] > 0


def test_a_person_who_moves_does_not_keep_the_faded_part_dark():
    """Measured on a real interview: the fade is even, but the darkest share of the picture (hair, trousers) sits a few
    codes off, because it follows how the person sits."""
    from rushes.exposure_match import _undim

    faded = [77.5, 132.0, 0.2, -0.2, 0.0, 77.0, 79.2, 0.6, 55.5, 77.8, 99.3, 122.5, 145.7, 169.7, 169.7, 171.4]
    rest = [113.1, 194.3, -3.9, 3.0, 0.0, 112.2, 115.9, 0.1, 71.8, 109.6, 148.3, 180.9, 217.0, 235.0, 235.0, 235.0]
    params = _undim(np.array(faded), np.array(rest), 1.0, 0.9)
    assert params and params[4] == pytest.approx(1.7, abs=0.01)
    assert params[2:4] == (0, 0), "the window is blown out in the rest, so the two tints cannot be compared"
    no_white = [*rest[:13], 225.0, 228.0, 230.0]
    assert _undim(np.array(faded), np.array(no_white), 1.0, 0.9) is None, "a window that did not follow the fade"
    other_light = [*rest[:9], 95.0, *rest[10:]]
    assert _undim(np.array(faded), np.array(other_light), 1.0, 0.9) is None


def test_a_lamp_that_did_not_dim_is_not_blown_out():
    """The same fade, but the sky in the window stayed as it was: that is other light, not a faded picture."""
    rgb, faces = dimmed(0.64, sky=(225, 228, 232))
    rec = plan(rgb, faces=faces)[2]
    assert all(s["start"][4] == s["end"][4] == 1 for s in rec["stretches"])


def test_a_handheld_walk_keeps_its_light():
    """The same view for eight seconds while the camera sways with the walk and passes from sun into shade."""
    rng = np.random.default_rng(3)
    wall = np.kron(rng.integers(60, 200, (24, 40)), np.ones((4, 4)))  # texture larger than one sample of the view
    level = np.r_[np.ones(20), np.full(20, 0.6)]

    def film(sway):
        out = np.empty((40, 72, 128, 3), np.uint8)
        for i in range(40):
            dx, dy = rng.integers(0, 3, 2) if sway else (2, 2)
            out[i] = (wall[dy : dy + 72, dx : dx + 128] * level[i])[..., None]
        return out

    for sway in (False, True):
        rows = samples(film(sway), [], 5, 0)
        rec = plan_match(rows, "auto", 1, 0.9, 0, FPS)
        assert rec["matched"] is not sway
        assert any(row[-1] for row in rows) is not sway
