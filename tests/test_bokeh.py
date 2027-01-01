"""bokeh: clean-plate layered background blur with edge decontamination (DESIGN 10.8, ADR 0009, ADR 0010)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.matte import write_alpha
from rushes.engines.testing import engine_contract
from rushes.media import count_frames
from rushes.pipeline import LAYERS, MEZZANINE_STAGES, STAGE_NAMES, load_stages, run_stage
from rushes.timeline import from_dicts

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
W, H = 160, 96
FPS = 30.0
RED = np.array([210.0, 40.0, 40.0])
R = 18.0  # subject disc radius (px)


# ------------------------------------------------------------------------------------------------- synthetic scene
def _background(seed: int = 0) -> np.ndarray:
    """A grey scene with fine texture (high frequencies the blur must remove), float 0..255."""
    rng = np.random.default_rng(1000 + seed)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float64)
    check = 30.0 * (((xx // 3) + (yy // 3)) % 2)  # 3 px checker: pure high frequency
    img = 100.0 + check[..., None] + rng.normal(0, 2.0, (H, W, 1))  # camera noise, fresh per frame
    return np.repeat(img, 3, axis=2)


def _disc_alpha(cx: float, cy: float, r: float = R) -> np.ndarray:
    """Exact soft alpha of a disc: 1 inside, a 1.5 px linear ramp at the edge, 0 outside."""
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float64)
    d = np.hypot(xx - cx, yy - cy)
    return np.clip((r - d) / 1.5 + 0.5, 0.0, 1.0)


def _centre(i: int) -> tuple[float, float]:
    """The subject drifts left to right (so the background behind it is seen on other frames)."""
    return 40.0 + 2.5 * i, H / 2


def _frame(i: int) -> tuple[np.ndarray, np.ndarray]:
    a = _disc_alpha(*_centre(i))
    img = a[..., None] * RED + (1 - a[..., None]) * _background(i)
    return np.clip(np.rint(img), 0, 255).astype(np.uint8), a


def _clip(path: Path, n: int, frame=_frame) -> Path:  # noqa: ANN001
    from rushes.picture.skin import rgb_out_filter

    frames = b"".join(frame(i)[0].tobytes() for i in range(n))
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "30"]
    cmd += ["-i", "-", "-vf", rgb_out_filter("bt709", "tv", "yuv420p"), "-c:v", "ffv1", "-colorspace", "bt709"]
    cmd += ["-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", str(path)]
    subprocess.run(cmd, input=frames, check=True, capture_output=True)
    return path


def _yuv(path: Path, n: int, start: int = 0) -> list[tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """The stored yuv420p planes of frames [start, start + n) of a file, untouched by any conversion."""
    vf = f"trim=start_frame={start}:end_frame={start + n},setpts=PTS-STARTPTS"
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-vf",
            vf,
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stdout
    size = W * H * 3 // 2
    out = []
    for k in range(len(raw) // size):
        b = np.frombuffer(raw[k * size : (k + 1) * size], np.uint8)
        y = b[: W * H].reshape(H, W)
        u = b[W * H : W * H + W * H // 4].reshape(H // 2, W // 2)
        v = b[W * H + W * H // 4 :].reshape(H // 2, W // 2)
        out.append((y, u, v))
    return out


def _ctx(ctx_factory, main: Path, duration: float, spans, *, face=lambda t: True, matte=True, skin=None, **values):  # noqa: ANN001
    """A run folder with ingest, edl, analysis (face track per ``face``), matte (exact disc alphas per piece) and,
    with ``skin`` (a callable piece index -> clip path or None), a skin record and its piece files."""
    from rushes.range_cache import piece_range
    from rushes.stages.cut import timeline

    vals = {"bokeh.enabled": True, "bokeh.strength": 0.8, "bokeh.keep_sharp": 0.1, "bokeh.grain": True}
    vals |= {"bokeh.face_sharpen": 0.0, "depth.engine": "depth/flat", "skin.enabled": skin is not None}
    vals |= {"matte.enabled": matte, "hardware.remote": "off", "stages.skip": []}
    ctx = ctx_factory(**{**vals, **values})
    ing = {"main": str(main), "cam": None, "audio_file": None, "duration": duration, "width": W, "height": H}
    ing |= {"fps": FPS, "codec": "ffv1", "rotation": 0, "audio_streams": 0, "offsets": {}, "warnings": []}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    pieces = [{"src0": a, "src1": b, "sids": [i]} for i, (a, b) in enumerate(spans)]
    runtime = timeline(pieces, FPS)
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": str(main), "pieces": pieces, "runtime": runtime}
    edl |= {"source_duration": duration, "cut_sentences": [], "kept_sentences": list(range(len(spans))), "chapters": []}
    edl |= {"reject": [], "warnings": []}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    box = [0.1, 0.2, 0.4, 0.6]
    faces = [
        {"t": round(i / 5, 4), "box": box if face(i / 5) else None, "score": 0.9 if face(i / 5) else None}
        | {"yaw": 0.0 if face(i / 5) else None, "pitch": 0.0 if face(i / 5) else None}
        | {"frontal": face(i / 5), "n": int(face(i / 5))}
        for i in range(int(duration * 5))
    ]
    have = [f for f in faces if f["box"]]
    rush = {"rush": main.name, "offset": 0.0, "samples": len(faces), "size": [W, H], "face_engine": "face/fake"}
    rush |= {"face_reason": None, "faces": faces, "scenes": [], "activity": []}
    rush["face_stats"] = {
        "samples": len(faces),
        "found": len(have) / len(faces),
        "present": len(have) / len(faces),
        "median_box": box if have else None,
        "jitter": 0.0 if have else None,
    }
    rush["frontal"] = {"share": len(have) / len(faces), "of_faces": 1.0, "yaw_max": 0.35, "pitch_max": 0.5}
    write_artifact(ctx.w("analysis.json"), "analysis", {"fps": 5.0, "width": W, "rushes": {"main": rush}})
    placed = from_dicts(edl["pieces"], FPS)
    if matte:
        recs = {}
        ctx.w("matte").mkdir(parents=True, exist_ok=True)
        for k, p in enumerate(placed):
            s0, s1 = piece_range(p, FPS, FPS)
            key = f"{k:04d}"
            if not any(face(t / FPS) for t in range(s0, s1)):
                recs[key] = {"engine": None, "backend": None, "fps": FPS, "frames": p.frames, "src": [s0, s1]}
                recs[key] |= {"stability": None, "area": None, "skipped": "no face in the face track"}
                continue
            write_alpha(ctx.w("matte") / f"{key}.mkv", (_frame(i)[1] for i in range(s0, s1)), (W, H), FPS)
            recs[key] = {"engine": "matte/fake", "backend": "cpu", "fps": FPS, "frames": p.frames, "src": [s0, s1]}
            recs[key] |= {"stability": 0.0, "area": 0.1}
        doc = {"rush": main.name, "role": "main", "engine": "matte/fake", "reason": None, "face_track": True, "pieces": recs}
    else:
        doc = {"rush": None, "role": None, "engine": None, "reason": "matte.enabled = false", "pieces": {}}
    write_artifact(ctx.w("matte.json"), "matte", doc)
    if skin is not None:
        recs = {}
        ctx.w("skin").mkdir(parents=True, exist_ok=True)
        for k, p in enumerate(placed):
            s0, s1 = piece_range(p, FPS, FPS)
            key = f"{k:04d}"
            src = skin(k)
            if src is None:
                recs[key] = {"frames": p.frames, "src": [s0, s1], "skipped": "no face"}
                continue
            _ff(
                "-i",
                src,
                "-vf",
                f"trim=start_frame={s0}:end_frame={s1},setpts=PTS-STARTPTS",
                "-c:v",
                "ffv1",
                ctx.w("skin") / f"{key}.mkv",
            )
            recs[key] = {"frames": p.frames, "src": [s0, s1], "face_frames": p.frames, "change_mean": 0.001}
            recs[key] |= {"texture": 1.0, "shimmer": 0.0, "outside_changed": 0}
        params = {"strength": 0.5, "redness": 0.7, "protect_beard": False}
        write_artifact(ctx.w("skin.json"), "skin", {"rush": main.name, "reason": None, "params": params, "pieces": recs})
    return ctx, edl


def _ff(*args) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, capture_output=True)


@pytest.fixture(autouse=True)
def user_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "usercache"))


# ------------------------------------------------------------------------------------------------- picture units
def test_no_subject_colour_in_plate():
    """A red disc moving over grey: the clean plate holds no red within 3 px of the disc's edge on any frame (the
    subject never bleeds into the background); a disc that never moves is filled from around it, also without red."""
    from scipy import ndimage as ndi

    from rushes.picture.plate import clean_plate

    frames, alphas = zip(*(_frame(i) for i in range(24)))
    plate = clean_plate([f.astype(np.float32) for f in frames], list(alphas))
    assert plate.shape == (H, W, 3)
    redness = plate[..., 0] - plate[..., 1:].mean(-1)
    for a in alphas:
        on = a >= 0.5
        ring = ndi.binary_dilation(on, iterations=3) & ~ndi.binary_erosion(on, iterations=3)
        assert redness[ring].max() < 12.0  # grey background: R == G == B up to the texture and noise
    assert redness.max() < 12.0
    # never uncovered: push-pull fill from the surrounding background
    still = _frame(0)
    plate2 = clean_plate([still[0].astype(np.float32)] * 6, [still[1]] * 6)
    red2 = plate2[..., 0] - plate2[..., 1:].mean(-1)
    assert red2.max() < 12.0
    assert abs(float(plate2[still[1] >= 0.5].mean()) - 115.0) < 12.0  # filled with the scene's grey level


def test_unseen_plate_fill_does_not_make_a_seam_across_a_bright_background_gap():
    """A soft matte lobe can mark a real gap as hidden in every plate sample. The push-pull guess must not replace
    that visible gap with a dark box, while the nearby definite subject must remain isolated from the blur."""
    from rushes.picture.bokeh import band_range_luma, composite, composite_yuv, layered_blur
    from rushes.picture.plate import recover_unseen_background
    from rushes.picture.yuv import layout, rgb_to_yuv
    from rushes.stages.bokeh import _qa_luma_planes

    H, W = 64, 128
    frame = np.full((H, W, 3), 0.8, np.float32)  # bright wall
    frame[:, 24:44] = 0.12  # dark chair arm
    frame[:, 82:] = 0.42  # subject
    alpha = np.zeros((H, W), np.float32)
    alpha[18:54, 66:82] = 0.3  # false soft lobe across part of the real wall gap
    alpha[:, 82:] = 1.0
    plate = frame.copy()
    unseen = np.zeros((H, W), bool)
    unseen[18:54, 66:] = True
    plate[unseen] = 0.18  # push-pull chose the dark side of the never-seen region

    repaired, used = recover_unseen_background(frame, alpha, plate, unseen, grow_px=2)
    old = composite(frame, alpha, layered_blur(plate, None, 4.0), plate)
    new = composite(frame, alpha, layered_blur(repaired, None, 4.0), repaired)
    gap = (slice(24, 48), slice(68, 78))
    assert used and float(new[gap].mean()) > float(old[gap].mean()) + 0.15
    # The hard horizontal edge of the bad unseen fill is gone, and hard subject pixels are bit-exact.
    old_step = np.abs(np.diff(old[:, 68, 0]))
    new_step = np.abs(np.diff(new[:, 68, 0]))
    assert float(new_step.max()) < 0.5 * float(old_step.max())
    assert np.array_equal(new[:, 82:], frame[:, 82:])

    lay = layout("yuv420p")
    assert lay is not None
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    planes, background, clipped = composite_yuv(
        base,
        alpha,
        layered_blur(repaired, None, 4.0),
        repaired,
        (W, H),
        "bt709",
        "tv",
        lay,
        keep=alpha >= 1.0,
        return_background=True,
        return_clipped=True,
    )
    qa_out, qa_src, qa_blur, qa_alpha, qa_clipped = _qa_luma_planes(
        planes[0], base[0], background[0], alpha, clipped, (W, H), "tv", lay
    )
    bad, total, clipped_count = band_range_luma(qa_out, qa_alpha, qa_blur, qa_src, quantum=1 / 219, clipped=qa_clipped)
    assert total > 0 and bad == clipped_count == 0
    assert np.array_equal(planes[0][:, 82:], base[0][:, 82:])


def test_background_high_frequency_drops():
    """The 3 px checker loses most of its high-frequency energy at the default strength, flat or with depth; a pixel
    at defocus 0 (in focus) keeps it."""
    from rushes.picture.bokeh import layered_blur

    plate = (_background()[..., :] / 255.0).astype(np.float32)

    def hf(img: np.ndarray) -> float:
        g = img.mean(-1)
        return float(
            np.abs(g - (np.roll(g, 1, 0) + np.roll(g, -1, 0) + np.roll(g, 1, 1) + np.roll(g, -1, 1)) / 4)[8:-8, 8:-8].mean()
        )

    max_coc = 0.8 * 0.0125 * W  # the default strength: 2.5 % of the width is the largest disc's diameter
    flat = layered_blur(plate, None, max_coc)
    assert flat.shape == plate.shape and flat.dtype == np.float32
    assert hf(flat) < 0.2 * hf(plate)
    assert abs(float(flat.mean()) - float(plate.mean())) < 0.02  # blur moves no brightness
    far = np.ones((H, W), np.float32)
    assert hf(layered_blur(plate, far, max_coc)) < 0.2 * hf(plate)
    focus = np.zeros((H, W), np.float32)
    assert np.allclose(layered_blur(plate, focus, max_coc), plate, atol=1e-4)  # defocus 0: sharp


def test_composite_identity_and_decontamination():
    """alpha 1 -> the frame exactly; alpha below 0.02 (a matte's faint floor) -> the blurred plate; from alpha 0.10 an
    edge pixel that saw a*F + (1-a)*B_old becomes a*F + (1-a)*B_new (no halo of the old background); in between a
    smoothstep, never a hard contour."""
    from rushes.picture.bokeh import composite

    rng = np.random.default_rng(3)
    F = np.full((16, 16, 3), 0.8, np.float32)
    B_old = rng.random((16, 16, 3)).astype(np.float32)
    B_new = np.full((16, 16, 3), 0.2, np.float32)
    a = np.linspace(0, 1, 256, dtype=np.float32).reshape(16, 16)
    I = a[..., None] * F + (1 - a[..., None]) * B_old
    out = composite(I, a, B_new, B_old)
    assert np.array_equal(out[a == 1], I[a == 1])
    assert np.allclose(out[a < 0.02], B_new[a < 0.02])
    band = a >= 0.10
    assert np.allclose(out[band], (a[..., None] * F + (1 - a[..., None]) * B_new)[band], atol=1e-6)
    # continuous in alpha: no step anywhere along the ramp
    assert np.abs(np.diff(out.reshape(-1, 3)[:, 0])).max() < 0.05


def test_composite_is_bounded_when_the_old_background_is_wrong():
    """A dark pixel at low alpha whose old-background estimate is a bright wall: the identity I + (1-a)(B_new - B_old)
    would go below black. The foreground share is clamped to [0, a], so the result stays between the subject's
    possible colours and the blurred background: at least (1-a) * B_new, at most a + (1-a) * B_new."""
    from rushes.picture.bokeh import composite

    a = np.full((4, 4), 0.15, np.float32)
    I = np.full((4, 4, 3), 0.03, np.float32)
    B_old = np.full((4, 4, 3), 0.9, np.float32)
    B_new = np.full((4, 4, 3), 0.85, np.float32)
    out = composite(I, a, B_new, B_old)
    assert (out >= 0.85 * 0.85 - 1e-6).all() and (out <= 0.15 + 0.85 * 0.85 + 1e-6).all()


def test_planar_composite_matches_bokeh2_with_stated_soft_edge_tolerance():
    """bokeh/3 deliberately moves the edge equation into stored YUV and omits bokeh/2's RGB clamp/refinement.  On a
    small synthetic speaker it stays within 14 stored 8-bit levels at the soft edge; 99 % of all samples are exact."""
    from rushes.picture.bokeh import composite_yuv, edge_composite_reference, layered_blur
    from rushes.picture.yuv import layout, rgb_to_yuv, splice

    frame8, a = _frame(8)
    frame = frame8.astype(np.float32) / 255.0
    plate = (_background(8) / 255.0).astype(np.float32)
    blurred = layered_blur(plate, None, 0.8 * 0.0125 * W)
    lay = layout("yuv420p")
    assert lay is not None
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    reference, _ = edge_composite_reference(frame, a, blurred, plate)
    old = splice(rgb_to_yuv(reference, "bt709", "tv", lay), base, a >= 1.0, lay)
    new = composite_yuv(base, a, blurred, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0)
    delta = np.concatenate([np.abs(x.astype(np.int16) - y.astype(np.int16)).ravel() for x, y in zip(old, new)])
    assert delta.max() <= 14
    assert np.percentile(delta, 99) == 0


@settings(max_examples=30, deadline=None)
@given(
    alpha=st.floats(min_value=0.5, max_value=0.99, allow_nan=False, allow_infinity=False),
    foreground=st.floats(min_value=0.15, max_value=0.85, allow_nan=False, allow_infinity=False),
    old_bg=st.floats(min_value=0.1, max_value=0.9, allow_nan=False, allow_infinity=False),
    new_bg=st.floats(min_value=0.1, max_value=0.9, allow_nan=False, allow_infinity=False),
)
@example(alpha=0.95, foreground=0.25, old_bg=0.5, new_bg=0.75)  # #120: the mixed definite sample bounded F (3 codes)
@example(alpha=0.95, foreground=0.15, old_bg=0.2, new_bg=0.5)
@example(alpha=0.98, foreground=0.15, old_bg=0.1, new_bg=0.9)
def test_planar_composite_edge_band_recovers_the_premultiplied_foreground(alpha, foreground, old_bg, new_bg):
    """On the subject side of the soft band, YUV obeys I=aF+(1-a)Bold -> aF+(1-a)Bnew to quantisation. That includes
    alpha >= SUBJECT_ALPHA, where the field's own samples bound the foreground: they are unmixed first (#120)."""
    from rushes.picture.bokeh import composite_yuv
    from rushes.picture.yuv import layout, rgb_to_yuv

    shape = (8, 8, 3)
    a = np.full(shape[:2], alpha, np.float32)
    old = np.full(shape, old_bg, np.float32)
    new = np.full(shape, new_bg, np.float32)
    source = np.full(shape, alpha * foreground + (1.0 - alpha) * old_bg, np.float32)
    expected = np.full(shape, alpha * foreground + (1.0 - alpha) * new_bg, np.float32)
    lay = layout("yuv444p")
    assert lay is not None
    base = rgb_to_yuv(source, "bt709", "tv", lay)
    got = composite_yuv(base, a, new, old, (8, 8), "bt709", "tv", lay)
    want = rgb_to_yuv(expected, "bt709", "tv", lay)
    assert max(int(np.abs(x.astype(np.int16) - y.astype(np.int16)).max()) for x, y in zip(got, want)) <= 2


def test_subject_luma_range_unmixes_definite_samples_below_alpha_one():
    """A definite sample at alpha 0.95 over a bright background is brighter than the subject; its foreground is."""
    from rushes.picture.bokeh import subject_luma_range

    y = np.full((16, 16), 16 + 0.95 * 40 + 0.05 * 200, np.float32)
    a = np.full((16, 16), 0.95, np.float32)
    band = np.zeros((16, 16), bool)
    band[8, 8] = True
    old = np.full((16, 16), 216.0, np.float32)
    mixed = subject_luma_range(y, a, band, 16.0, 235.0)
    unmixed = subject_luma_range(y, a, band, 16.0, 235.0, background=old)
    assert float(mixed[0][0]) == pytest.approx(64.0, abs=0.01)
    assert float(unmixed[0][0]) == pytest.approx(56.0, abs=0.01) and float(unmixed[1][0]) == pytest.approx(56.0, abs=0.01)


def test_planar_composite_keeps_constant_regions_exact():
    from rushes.picture.bokeh import composite_yuv
    from rushes.picture.yuv import layout, rgb_to_yuv

    a = np.zeros((16, 32), np.float32)
    a[:, 12:20] = np.linspace(0.02, 0.99, 8, dtype=np.float32)
    a[:, 20:] = 1.0
    frame = np.full((16, 32, 3), [0.7, 0.3, 0.2], np.float32)
    old = np.full_like(frame, [0.2, 0.4, 0.6])
    new = np.full_like(frame, [0.1, 0.2, 0.3])
    lay = layout("yuv444p")
    assert lay is not None
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    out, background = composite_yuv(base, a, new, old, (32, 16), "bt709", "tv", lay, keep=a >= 1.0, return_background=True)
    assert np.array_equal(out[0][a < 0.02], background[0][a < 0.02])
    assert np.array_equal(out[0][a >= 1.0], base[0][a >= 1.0])


def test_planar_composite_clamps_changed_samples_to_tv_range():
    """A limited-range composite may not create superblack/superwhite luma or chroma in its changed region."""
    from rushes.picture.bokeh import composite_yuv
    from rushes.picture.yuv import layout

    lay = layout("yuv444p")
    assert lay is not None
    shape = (8, 8)
    alpha = np.full(shape, 0.5, np.float32)
    base = tuple(np.full(shape, value, np.uint8) for value in (255, 255, 0))
    new = tuple(np.full(shape, value, np.uint8) for value in (235, 240, 16))
    old = tuple(np.full(shape, value, np.uint8) for value in (16, 16, 240))
    y, u, v = composite_yuv(
        base, alpha, np.zeros((*shape, 3)), np.zeros((*shape, 3)), (8, 8), "bt709", "tv", lay, backgrounds=(new, old)
    )
    assert 16 <= int(y.min()) <= int(y.max()) <= 235
    assert 16 <= int(u.min()) <= int(u.max()) <= 240
    assert 16 <= int(v.min()) <= int(v.max()) <= 240


def test_grain_clamps_luma_to_tv_range():
    from rushes.picture.yuv import layout
    from rushes.stages.bokeh import _grain_luma

    lay = layout("yuv420p")
    assert lay is not None
    y = np.array([[16, 235]], np.uint8)
    grain = np.array([[-100.0, 100.0]], np.float32)
    got = _grain_luma(y, grain, "tv", lay)
    assert got.tolist() == [[16, 235]]


def _pocket_scene():
    """A bright wall (0.9), a mid-grey subject (alpha 1, 0.5) on the right, a 3 px dark chair strip (0.05) in the
    background right next to the subject's soft edge, and a dark pocket in the edge band: alpha 0.15 over the chair."""
    H, W = 48, 96
    x = np.arange(W, dtype=np.float32)[None, :].repeat(H, 0)
    a = np.clip((x - 50) / 8.0, 0.0, 1.0).astype(np.float32)  # soft band x 51..57
    a[20:30, 50:54] = 0.15  # the pocket
    B_true = np.full((H, W, 3), 0.9, np.float32)
    B_true[:, 47:54] = 0.05  # the chair strip behind the band
    F = np.full((H, W, 3), 0.5, np.float32)
    I = a[..., None] * F + (1 - a[..., None]) * B_true
    B_new = np.full((H, W, 3), 0.85, np.float32)  # the blurred background: the strip is smeared into the wall
    plate_bg = np.full((H, W, 3), 0.9, np.float32)  # the clean plate under the hole: the wall around it
    return I, a, B_new, plate_bg


def test_band_range_gate_catches_a_dark_pocket():
    """bokeh_band_range: a band pixel fails when its output lies outside the local range of subject and blurred
    background luma by more than 0.05. The old identity with the wall as the old background (what an eroded,
    thresholded edge fill gives next to a 3 px chair strip) leaves a near-black pocket and fails; the bounded,
    refined edge composite passes."""
    from rushes.picture.bokeh import band_range, edge_composite

    I, a, B_new, plate_bg = _pocket_scene()
    old = I + (1 - a[..., None]) * (B_new - plate_bg)
    old = np.where(a[..., None] < 0.02, B_new, np.where(a[..., None] >= 1, I, old))
    bad, total, clipped = band_range(np.clip(old, 0, 1), a, B_new, raw=old, frame=I)
    assert total > 0 and (bad + clipped) / total > 1e-4
    out, _ = edge_composite(I, a, B_new, plate_bg)
    bad, total, clipped = band_range(out, a, B_new, raw=out, frame=I)
    assert (bad + clipped) / total <= 1e-4


def test_band_range_luma_accounts_for_stored_luma_rounding_only():
    """A code-value tie is not a range failure, but a real excursion beyond that rounding uncertainty still is."""
    from rushes.picture.bokeh import EDGE_LO, RANGE_TOL, band_range_luma

    a = np.full((32, 64), EDGE_LO, np.float32)
    source = np.full_like(a, 0.4)
    blurred = np.full_like(a, 0.4)
    quantum = 1.0 / 219.0
    tied = np.full_like(a, 0.4 + RANGE_TOL + quantum)
    assert band_range_luma(tied, a, blurred, source, quantum=quantum)[0] == 0
    outside = tied + np.float32(1e-4)
    assert band_range_luma(outside, a, blurred, source, quantum=quantum)[0] == a.size


def test_band_range_luma_reports_clipped_band_pixels():
    from rushes.picture.bokeh import EDGE_LO, band_range_luma

    a = np.full((32, 64), EDGE_LO, np.float32)
    luma = np.full_like(a, 0.4)
    clipped = np.zeros_like(a, bool)
    clipped[10:12, 20:23] = True
    bad, total, n_clipped = band_range_luma(luma, a, luma, luma, clipped=clipped)
    assert total == a.size and bad == n_clipped == 6


def test_band_range_proxy_uses_the_stored_matrix_luma():
    """BT.601 red is about 0.299 luma, not Rec.709's 0.213; QA uses the already matrix-coded background plane."""
    from rushes.picture.bokeh import composite_yuv_backgrounds
    from rushes.picture.yuv import layout
    from rushes.stages.bokeh import _qa_luma_planes

    lay = layout("yuv444p")
    assert lay is not None
    red = np.zeros((8, 16, 3), np.float32)
    red[..., 0] = 1.0
    backgrounds = composite_yuv_backgrounds(red, red, (16, 8), "bt601", "tv", lay)
    alpha = np.full((8, 16), 0.5, np.float32)
    out, source, background, qa_alpha, qa_clipped = _qa_luma_planes(
        backgrounds[0][0], backgrounds[0][0], backgrounds[0][0], alpha, None, (8, 4), "tv", lay
    )
    assert np.allclose(out, (81 - 16) / 219, atol=1 / 219)
    assert np.array_equal(source, out) and np.array_equal(background, out)
    assert qa_alpha.shape == qa_clipped.shape == (4, 8) and not qa_clipped.any()


def test_bokeh_pool_pending_count_scales_with_frame_layout(monkeypatch):
    from rushes.picture.yuv import layout
    from rushes.stages import bokeh

    yuv420 = layout("yuv420p")
    yuv444 = layout("yuv444p10le")
    assert yuv420 is not None and yuv444 is not None
    monkeypatch.setattr(bokeh, "frame_workers", lambda: 6)
    monkeypatch.setattr(bokeh.hardware, "mem_headroom_bytes", lambda: 64 * 2**30)
    assert bokeh._pool_limits((1920, 1080), (960, 540), yuv420) == (6, 12)
    assert bokeh._pool_limits((7680, 4320), (960, 540), yuv444) == (6, 12)
    monkeypatch.setattr(bokeh.hardware, "mem_headroom_bytes", lambda: 4 * 2**30)
    assert bokeh._pool_limits((7680, 4320), (960, 540), yuv444) == (2, 2)  # little room: fewer workers
    monkeypatch.setattr(bokeh.hardware, "mem_headroom_bytes", lambda: 2**28)
    assert bokeh._pool_limits((7680, 4320), (960, 540), yuv444) == (1, 1)  # never none


def test_bokeh_pool_keeps_every_core_busy_at_4k(monkeypatch):
    """#318: a 4K piece on a 24-core machine with room had its frames in flight capped at 1 GiB (about 7 frames), so
    about 6 of 24 cores worked. The pool now takes every worker the CPU share gives, with two frames each in flight."""
    from rushes.picture.yuv import layout
    from rushes.stages import bokeh

    yuv420 = layout("yuv420p")
    assert yuv420 is not None
    monkeypatch.setattr(bokeh.hardware, "mem_headroom_bytes", lambda: 30 * 2**30)
    assert bokeh._pool_limits((3840, 2160), (960, 540), yuv420, 23) == (23, 46)
    pool, base, alpha, encode, depth = bokeh._thread_plan(23, with_depth=False)
    assert pool == 23 and base == encode == 5 and alpha == 15 and depth == 1
    assert bokeh._thread_plan(1, with_depth=True) == (1, 1, 3, 1, 3)


def test_refine_alpha_keeps_a_dark_edge_the_matte_missed():
    """A dark sleeve edge the matte gave alpha 0.05 over a bright background: the pixel cannot be 95 % background
    (it is darker than every background estimate by far), so the consistency clamp raises its alpha; alpha 1 stays 1
    and pixels that match the background are left alone."""
    from rushes.picture.bokeh import refine_alpha

    H, W = 32, 64
    a = np.zeros((H, W), np.float32)
    a[:, 40:] = 1.0
    a[:, 36:40] = 0.05  # the missed dark edge
    I = np.full((H, W, 3), 0.8, np.float32)
    I[:, 36:] = 0.02
    bgs = [np.full((H, W, 3), 0.8, np.float32)]
    r = refine_alpha(I, a, bgs)
    assert (r[:, 40:] == 1.0).all()
    assert (r[:, 36:40] > 0.9).all()
    assert (r[:, :30] < 0.02).all()


def test_grain_sigma_measures_camera_noise():
    from rushes.picture.bokeh import grain_sigma

    rng = np.random.default_rng(0)
    flat = np.clip(np.rint(120 + rng.normal(0, 3.0, (200, 300, 1)).repeat(3, 2)), 0, 255).astype(np.uint8)
    alpha = np.zeros((200, 300), np.float32)
    s = grain_sigma(flat, alpha)
    assert 2.4 < s < 3.6
    assert grain_sigma(flat, np.ones((200, 300), np.float32)) == 0.0  # no background to measure: no grain


def test_defocus_keeps_near_objects_sharp():
    """Disparity: subject 0.6, wall 0.2, a microphone in front at 0.9. Behind the subject the defocus grows with
    distance; the microphone (nearer than the subject by more than keep_sharp of the span) stays sharp."""
    from rushes.picture.bokeh import defocus

    d = np.full((40, 60), 0.2, np.float32)
    a = np.zeros((40, 60), np.float32)
    a[10:30, 20:40] = 1.0
    d[10:30, 20:40] = 0.6
    d[32:40, 25:35] = 0.9  # the microphone
    d[0:5, :] = 0.4  # a shelf between the subject and the wall
    t, near, focus = defocus(d, a, keep_sharp=0.1)
    assert abs(focus - 0.6) < 1e-6
    assert float(t[20, 5]) > float(t[2, 5]) > 0.0  # the wall blurs more than the shelf
    assert float(near[36, 30]) == 1.0 and float(near[20, 5]) == 0.0
    assert float(t[20, 30]) < float(t[2, 5])  # the focus plane blurs least (behind the subject: at least FLOOR)


# ------------------------------------------------------------------------------------------------- depth engines
@ffmpeg_only
def test_flat_depth_engine_contract(tmp_path):
    from rushes.engines.depth import DepthReq, flat

    clip = _clip(tmp_path / "c.mkv", 6)
    engine_contract(flat, DepthReq(rush=clip, f0=0, f1=4, fps=FPS))
    m = flat.manifest
    assert m.family == "depth" and m.backends == ("cpu",)
    from rushes.engines.ports import EngineCtx

    res = flat(DepthReq(rush=clip, f0=0, f1=4, fps=FPS), EngineCtx("cpu", tmp_path, {}, lambda s: None))
    assert res.depth is None and res.frames == 4  # no depth: the bokeh is a flat blur of the clean plate


def test_vda_windows_stitch_to_one_scale():
    """Windows of 32 frames, 10 overlapping: each window's arbitrary scale and shift is fitted to the previous one on
    the overlap, so a scene whose true disparity is constant comes back constant over the whole range."""
    from rushes.engines.depth import stitch_windows

    truth = np.linspace(0.2, 1.0, 12, dtype=np.float32).reshape(3, 4)
    calls = []

    def window(frames: list[int]) -> np.ndarray:
        k = len(calls)
        calls.append(frames)
        s, b = 1.0 + 0.5 * k, 0.3 * k  # every window comes back at its own scale and shift
        return np.stack([s * truth + b for _ in frames])

    out = stitch_windows(75, window)
    assert out.shape == (75, 3, 4)
    assert all(len(f) == 32 for f in calls) and calls[0][0] == 0 and calls[-1][-1] == 74
    ref = out[0]
    assert np.allclose(out, ref[None], atol=1e-4)
    short = stitch_windows(5, lambda f: np.stack([truth for _ in f]))
    assert short.shape == (5, 3, 4)


@pytest.mark.slow
@ffmpeg_only
def test_vda_small_engine_contract(tmp_path):
    from rushes.engines.depth import DepthReq, read_depth, unavailable_reason, vda_small

    why = unavailable_reason()
    if why:
        pytest.skip(why)
    assert "cuda" in vda_small.manifest.backends and vda_small.manifest.backends[-1] == "cpu"
    clip = _clip(tmp_path / "c.mkv", 8)
    engine_contract(vda_small, DepthReq(rush=clip, f0=0, f1=6, fps=FPS))
    from rushes.engines.ports import EngineCtx

    res = vda_small(
        DepthReq(rush=clip, f0=0, f1=6, fps=FPS), EngineCtx("cpu", tmp_path, vda_small.manifest.param_defaults(), print)
    )
    maps = list(read_depth(res.depth))
    assert res.frames == len(maps) == 6
    assert all(0.0 <= m.min() and m.max() <= 1.0 for m in maps)


# ------------------------------------------------------------------------------------------------- the stage
def test_stage_is_registered_after_skin():
    assert LAYERS["bokeh"] == "picture"
    assert STAGE_NAMES.index("matte") < STAGE_NAMES.index("skin") < STAGE_NAMES.index("bokeh") < STAGE_NAMES.index("render")
    assert MEZZANINE_STAGES[-1] == "bokeh"
    s = load_stages()["bokeh"]
    assert {"bokeh", "depth"} <= set(s.reads) and s.outputs == ["work/bokeh.json"]
    from rushes.profiles import load
    from rushes.schema import json_schema

    props = json_schema()["properties"]
    assert "depth_engine" not in props["bokeh"]["properties"]  # one engine key per family: depth.engine
    assert "engine" in props["depth"]["properties"]
    base = load("base")
    assert base.get("depth.engine") in ("flat", "depth/flat") and base.get("bokeh.enabled") is False
    assert base.get("bokeh.strength") == 0.8 and base.get("bokeh.keep_sharp") == 0.1
    assert base.get("bokeh.grain") is True and base.get("bokeh.face_sharpen") == 0.0


@ffmpeg_only
def test_bokeh_disabled_writes_an_empty_record(ctx_factory, tmp_path):
    main = _clip(tmp_path / "take.mkv", 12)
    ctx, _ = _ctx(ctx_factory, main, 0.4, [(0.0, 0.4)], **{"bokeh.enabled": False})
    assert run_stage(ctx, load_stages()["bokeh"])
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    assert doc["pieces"] == {} and doc["reason"] == "bokeh.enabled = false"
    assert not ctx.w("mezz.json").exists()


@ffmpeg_only
def test_bokeh_writes_mezzanine_per_piece(ctx_factory, tmp_path):
    from rushes.stages.bokeh import bokeh_gates

    main = _clip(tmp_path / "take.mkv", 30)
    ctx, edl = _ctx(ctx_factory, main, 1.0, [(0.1, 0.5), (0.6, 0.9)])
    assert run_stage(ctx, load_stages()["bokeh"])
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    man = read_artifact(ctx.w("mezz.json"), "mezz")
    assert man["writer"] == "bokeh" and man["rate"] == "30/1"
    for k, p in enumerate(from_dicts(edl["pieces"], FPS)):
        key = f"{k:04d}"
        rec = doc["pieces"][key]
        assert "skipped" not in rec and rec["base"] == "source" and rec["depth"] == "depth/flat"
        assert count_frames(ctx.w("mezz") / f"{key}.mkv") == p.frames == rec["frames"]
        assert man["pieces"][key]["frames"] == p.frames
        assert rec["subject_changed"] == 0
        assert rec["plate_flicker"] <= rec["source_flicker"]
        assert rec["halo"] is not None and rec["halo_source"] is not None
        assert rec["band_bad_share"] <= 1e-4 and rec["band_clipped"] == 0
    g, info = bokeh_gates(doc)
    assert all(g.values()) and set(g) >= {"bokeh_halo", "bokeh_band_range", "bokeh_halo_p90", "bokeh_subject"}
    assert info["bokeh"]["pieces"] == 2
    # the background really is blurred: the checker's high frequencies are gone far from the subject
    out = _yuv(ctx.w("mezz") / "0001.mkv", 1)[0][0].astype(np.float64)
    src = _yuv(main, 1, start=18)[0][0].astype(np.float64)

    def hf(y: np.ndarray) -> float:
        z = y[:, 110:]  # the right side: background on every frame of the piece
        return float(
            np.abs(z - (np.roll(z, 1, 0) + np.roll(z, -1, 0) + np.roll(z, 1, 1) + np.roll(z, -1, 1)) / 4)[4:-4, 4:-4].mean()
        )

    assert hf(out) < 0.35 * hf(src)
    state = json.loads((ctx.outdir / "state.json").read_text())["stages"]["bokeh"]
    assert state["status"] == "done"


@ffmpeg_only
def test_subject_pixels_unchanged_where_alpha_one(ctx_factory, tmp_path):
    """In the delivered file (decoded, no colour conversion): every luma sample where the alpha is 1, and every chroma
    sample whose block holds such a pixel, is the source's exactly (YUV splice); the background did change."""
    main = _clip(tmp_path / "take.mkv", 20)
    ctx, _ = _ctx(ctx_factory, main, 0.6, [(0.1, 0.5)])
    assert run_stage(ctx, load_stages()["bokeh"])
    out = _yuv(ctx.w("mezz") / "0000.mkv", 12)
    src = _yuv(main, 12, start=3)
    assert len(out) == len(src) == 12
    for i, ((yo, uo, vo), (ys, us, vs)) in enumerate(zip(out, src)):
        a = _disc_alpha(*_centre(3 + i))
        one = a >= 1.0
        assert one.sum() > 500
        assert np.array_equal(yo[one], ys[one])
        block = one.reshape(H // 2, 2, W // 2, 2).any(axis=(1, 3))
        assert np.array_equal(uo[block], us[block]) and np.array_equal(vo[block], vs[block])
        assert np.abs(yo[a == 0].astype(int) - ys[a == 0]).mean() > 2.0  # the background did change


@ffmpeg_only
def test_a_lighting_step_inside_a_piece_never_shares_one_plate(ctx_factory, tmp_path):
    """Issue 689: the camera's exposure jumped part-way through a piece. One clean plate for the piece then mixes both
    lightings (the dominant one everywhere, the other only where the subject uncovered the background), so a bright
    silhouette of the subject's old place showed behind him and the background no longer followed the picture. A piece
    whose background level steps is filled per frame instead, and the last frame's background follows its own light."""
    main = _clip(tmp_path / "take.mkv", 40)
    stepped = tmp_path / "stepped.mkv"
    _ff("-i", main, "-vf", "lutyuv=y=val+50:enable='gte(n,24)'", "-c:v", "ffv1", stepped)
    ctx, _ = _ctx(ctx_factory, main, 1.3, [(0.1, 1.2)], skin=lambda k: stepped)
    assert run_stage(ctx, load_stages()["bokeh"])
    rec = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]
    assert rec["plate"] == "fill"
    out = _yuv(ctx.w("mezz") / "0000.mkv", 1, start=31)[0][0].astype(np.float64)
    base = _yuv(stepped, 1, start=34)[0][0].astype(np.float64)
    assert abs(out[:, 110:].mean() - base[:, 110:].mean()) < 6.0  # the right side is background on every frame


@ffmpeg_only
def test_a_filled_piece_runs_its_frames_on_the_frame_pool(ctx_factory, tmp_path, monkeypatch):
    """#318: a piece filled per frame (no shared plate) composites on every frame worker, not one frame at a time."""
    from rushes.stages import bokeh as stage

    pools, real = [], stage.ordered_frame_pool

    def spy(source, fn, **k):  # noqa: ANN001, ANN003, ANN202
        pools.append(k.get("thread_name_prefix"))
        return real(source, fn, **k)

    monkeypatch.setattr(stage, "ordered_frame_pool", spy)
    main = _clip(tmp_path / "take.mkv", 40)
    stepped = tmp_path / "stepped.mkv"
    _ff("-i", main, "-vf", "lutyuv=y=val+50:enable='gte(n,24)'", "-c:v", "ffv1", stepped)
    ctx, _ = _ctx(ctx_factory, main, 1.3, [(0.1, 1.2)], skin=lambda k: stepped)
    assert run_stage(ctx, load_stages()["bokeh"])
    assert read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]["plate"] == "fill"
    assert pools[:2] == ["rushes-bokeh-scan", "rushes-bokeh"]  # the analysis pass, then the composite (then the check)


def _stand_then_walk(i: int) -> tuple[float, float]:
    """Issue 689's subject: stands still for 26 frames, then moves sideways out of where he stood."""
    return (40.0 if i < 26 else 40.0 + 5.0 * (i - 25)), H / 2


def _stand_then_walk_frame(i: int) -> tuple[np.ndarray, np.ndarray]:
    a = _disc_alpha(*_stand_then_walk(i))
    img = a[..., None] * RED + (1 - a[..., None]) * _background(i)
    return np.clip(np.rint(img), 0, 255).astype(np.uint8), a


@ffmpeg_only
def test_the_background_layer_never_shows_the_subject_where_he_is_not(ctx_factory, tmp_path):
    """Issue 689: the matte missed the lower half of the speaker while he stood still (most of the piece), then he
    moved sideways. The shared clean plate is the median of the samples, so it kept his missed half where he stood,
    and once he moved a duplicate of him sat in the blurred background, apart from him. Away from where the subject
    really is (the picture, not the matte), the background layer holds none of his colour on any frame."""
    from scipy import ndimage as ndi

    n, s0 = 40, 3
    main = _clip(tmp_path / "take.mkv", n, _stand_then_walk_frame)
    ctx, _ = _ctx(ctx_factory, main, 1.3, [(0.1, 1.2)], **{"bokeh.grain": False})
    yy = np.mgrid[0:H, 0:W][0]
    missed = (_stand_then_walk_frame(i)[1] * (yy < H / 2) if i < 26 else _stand_then_walk_frame(i)[1] for i in range(s0, 36))
    write_alpha(ctx.w("matte") / "0000.mkv", missed, (W, H), FPS)
    assert run_stage(ctx, load_stages()["bokeh"])
    frames = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]["frames"]
    out = _yuv(ctx.w("mezz") / "0000.mkv", frames)
    assert len(out) == frames == 33
    for i, (_y, _u, v) in enumerate(out):
        there = ndi.binary_dilation(_stand_then_walk_frame(s0 + i)[1] > 0, iterations=6)
        away = ~there.reshape(H // 2, 2, W // 2, 2).any(axis=(1, 3))
        red = np.abs(v.astype(int) - 128)[away]  # the background is grey: any red there is the subject's
        assert red.max() <= 3, f"frame {i}: the subject's colour shows {red.max()} codes away from him"


def test_a_plate_that_holds_part_of_the_subject_is_found():
    """A plate from good mattes agrees with every sample (camera noise and texture are no ghost); one whose matte
    missed half of the subject while it stood still does not, on the samples after it moved away."""
    from rushes.picture.plate import clean_plate, plate_agrees

    frames, alphas = zip(*(_frame(i) for i in range(24)))
    frames = [f.astype(np.float32) / 255.0 for f in frames]
    assert plate_agrees(frames, alphas, clean_plate(frames, list(alphas)))
    walk = [_stand_then_walk_frame(i) for i in range(40)]
    frames = [f.astype(np.float32) / 255.0 for f, _ in walk]
    top = np.mgrid[0:H, 0:W][0] < H / 2
    alphas = [a * top if i < 26 else a for i, (_, a) in enumerate(walk)]
    assert not plate_agrees(frames, alphas, clean_plate(frames, alphas))


def test_a_chair_arm_that_shifts_keeps_the_shared_plate():
    """A seated speaker nudges the chair: a thin part of the background sits a few pixels aside on some samples. That
    is no duplicate of the speaker (seen on 11 of 29 pieces of a real interview), so the piece keeps its shared plate;
    the same change in a patch as large as a missed shoulder does not."""
    from rushes.picture.plate import clean_plate, plate_agrees

    def shot(width: int, shift: int) -> list[np.ndarray]:
        frames = []
        for i in range(24):
            f = np.full((540, 960, 3), 0.7, np.float32)
            x = 200 + (shift if i >= 18 else 0)
            f[380:500, x : x + width] = 0.2
            frames.append(f)
        return frames

    alphas = [np.zeros((540, 960), np.float32)] * 24
    arm, shoulder = shot(12, 6), shot(60, 60)
    assert plate_agrees(arm, alphas, clean_plate(arm, alphas))
    assert not plate_agrees(shoulder, alphas, clean_plate(shoulder, alphas))


@pytest.mark.parametrize("shape", [(1, 1), (1, 39), (47, 1), (73, 95)])
def test_growing_only_around_the_subject_matches_full_frame_distances(shape):
    from scipy import ndimage as ndi

    from rushes.picture.plate import HOLE_ALPHA, hole_mask

    rng = np.random.default_rng(47)
    alpha = np.zeros(shape, np.float32)[:, ::-1]
    for centre in (None, (0, 0), tuple(n // 2 for n in shape), (-1, -1)):
        if centre is not None:
            alpha[centre] = 1.0
        on = alpha > HOLE_ALPHA
        for radius in (0, 1, 2**0.5, 5, 100):
            want = ndi.distance_transform_edt(~on) <= radius if on.any() else on
            np.testing.assert_array_equal(hole_mask(alpha, radius), want)
    alpha[:] = rng.random(shape) + HOLE_ALPHA
    assert hole_mask(alpha, 4).all()


def test_frame_agreement_checks_every_channel_at_the_threshold():
    from rushes.picture.plate import GHOST_DIFF, frame_agrees

    alpha = np.zeros((19, 31), np.float32)
    plate = np.zeros((*alpha.shape, 3), np.float32)
    for channel in range(3):
        frame = plate.copy()
        frame[..., channel] = -GHOST_DIFF
        assert frame_agrees(frame, alpha, plate, 2)
        frame[..., channel] = np.nextafter(np.float32(-GHOST_DIFF), np.float32(-1.0))
        assert not frame_agrees(frame, alpha, plate, 2)
        assert frame_agrees(frame, np.ones_like(alpha), plate, 2)


def test_the_patch_filter_is_a_binary_opening():
    """One axis at a time gives scipy's opening with a square to the pixel, also at the frame's borders."""
    from scipy import ndimage as ndi

    from rushes.picture.plate import _patches

    rng = np.random.default_rng(3)
    for side in (3, 5, 19):
        on = ndi.gaussian_filter(rng.random((97, 143)), side / 3) > 0.5
        want = ndi.binary_opening(on, np.ones((side, side), bool))
        assert want.any() and not want.all()
        assert np.array_equal(_patches(on, side), want), side


@pytest.mark.parametrize("place", [(40, 60, 50, 90), (0, 9, 0, 30), (100, 120, 170, 200)])  # inside, two corners
@pytest.mark.parametrize("grow", [2, 9])  # the Gaussian reaches less far and farther than the colour test
@pytest.mark.parametrize("scipy_only", [False, True])
def test_recovering_a_plate_reads_only_the_candidates_surroundings(monkeypatch, place, grow, scipy_only):
    """The colour test over the box around the candidates is the one over the whole frame, also at its borders."""
    import sys

    from scipy import ndimage as ndi

    from rushes.picture.plate import HOLE_ALPHA, recover_unseen_background

    rng = np.random.default_rng(5)
    H, W = 120, 200
    frame = ndi.gaussian_filter(rng.random((H, W, 3)), (4, 4, 0)).astype(np.float32) * 3 - 1
    alpha = (rng.random((H, W)) * 0.03).astype(np.float32)  # scattered hidden pixels, so few neighbours are visible
    y0, y1, x0, x1 = place
    alpha[y0:y1, x0:x1] = 0.3
    unseen = np.zeros((H, W), bool)
    unseen[y0:y1, x0:x1] = True
    if scipy_only:
        monkeypatch.setitem(sys.modules, "cv2", None)
    plate = rng.random(frame.shape, np.float32)
    plate[::3, ::3] = -0.0
    frame, alpha, plate, unseen = (a[:, ::-1] for a in (frame, alpha, plate, unseen))
    for a in (frame, alpha, plate, unseen):
        a.setflags(write=False)
    got, used = recover_unseen_background(frame, alpha, plate, unseen, grow_px=grow)

    seen = (alpha < HOLE_ALPHA)[..., None]
    size = (13, 13, 1)  # reach 6 at this width
    lo, hi = ndi.minimum_filter(np.where(seen, frame, np.inf), size), ndi.maximum_filter(np.where(seen, frame, -np.inf), size)
    safe = unseen & np.all((frame >= lo - 0.05) & (frame <= hi + 0.05), axis=-1)
    assert used and 0 < safe.sum() < unseen.sum()
    weight, support = (ndi.gaussian_filter(m.astype(np.float32), grow / 2.0, mode="nearest") for m in (safe, unseen))
    weight = np.clip(np.divide(weight, support, out=np.zeros_like(weight), where=support > 1e-4), 0.0, 1.0)[..., None]
    weight = np.where(safe[..., None], weight, 0.0)
    assert np.array_equal(got[~safe], plate[~safe])
    assert got.tobytes() == (weight * frame + (1.0 - weight) * plate).astype(np.float32).tobytes()


@pytest.mark.parametrize("shape", [(1, 1), (1, 51), (19, 1), (71, 87)])
def test_repair_without_visible_background_returns_the_plate(shape):
    from rushes.picture.plate import recover_unseen_background

    alpha = np.full(shape, 0.2, np.float32)
    frame = np.ones((*shape, 3), np.float32)
    plate = np.zeros_like(frame)
    for unseen in (np.zeros(shape, bool), np.ones(shape, bool)):
        got, used = recover_unseen_background(frame, alpha, plate, unseen)
        assert got is plate and not used


@pytest.mark.parametrize("dy, dx", [(0, 6), (0, -6), (6, 0), (-6, 0), (6, 6), (-6, -6)])
def test_the_farthest_visible_pixel_in_reach_still_counts(dy, dx):
    """One hidden pixel, one visible pixel of its colour exactly at the reach (6 px at this width): recovered. One
    pixel farther: not."""
    from rushes.picture.plate import recover_unseen_background

    def used(step: float) -> bool:
        frame, alpha = np.full((60, 80, 3), 0.5, np.float32), np.ones((60, 80), np.float32)
        unseen = np.zeros((60, 80), bool)
        unseen[30, 40], alpha[30, 40] = True, 0.3
        alpha[30 + int(dy * step), 40 + int(dx * step)] = 0.0
        return recover_unseen_background(frame, alpha, np.zeros_like(frame), unseen, grow_px=2)[1]

    assert used(1) and not used(7 / 6)


def test_lighting_steps_are_found_from_the_background_levels():
    from rushes.picture.plate import lighting_steady

    frames, alphas = zip(*(_frame(i) for i in range(24)))
    frames = [f.astype(np.float32) / 255.0 for f in frames]
    assert lighting_steady(frames, list(alphas))
    lit = [f * (1.0 if i < 16 else 1.5) for i, f in enumerate(frames)]
    assert not lighting_steady(lit, list(alphas))
    dead = [np.zeros_like(f) if i in (5, 6, 7, 8, 9, 10, 11) else f for i, f in enumerate(frames)]
    assert not lighting_steady(dead, [np.zeros_like(a) if i in (5, 6, 7, 8, 9, 10, 11) else a for i, a in enumerate(alphas)])


@ffmpeg_only
def test_bokeh_composites_over_skin_output(ctx_factory, tmp_path):
    """With skin on, bokeh's base for a retouched piece is work/skin/<piece>.mkv: the delivered subject is the
    retouched one, not the source's (neither stage's output is lost)."""
    main = _clip(tmp_path / "take.mkv", 20)
    retouched = tmp_path / "skin-src.mkv"
    _ff("-i", main, "-vf", "lutyuv=y=val+6", "-c:v", "ffv1", retouched)  # a visible stand-in for the skin retouch
    ctx, _ = _ctx(ctx_factory, main, 0.6, [(0.1, 0.5)], skin=lambda k: retouched)
    assert run_stage(ctx, load_stages()["bokeh"])
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    assert doc["pieces"]["0000"]["base"] == "skin"
    out = _yuv(ctx.w("mezz") / "0000.mkv", 12)
    base = _yuv(retouched, 12, start=3)
    for i, ((yo, _, _), (yb, _, _)) in enumerate(zip(out, base)):
        one = _disc_alpha(*_centre(3 + i)) >= 1.0
        assert np.array_equal(yo[one], yb[one])


@ffmpeg_only
def test_bokeh_skips_pieces_without_face_or_matte(ctx_factory, tmp_path):
    """Review focus 2: a piece with no face (so no matte) passes through with a recorded reason and the stage never
    fails; when skin retouched that piece, its retouched file still reaches the mezzanine. Without any matte, every
    piece passes through with the reason."""
    main = _clip(tmp_path / "take.mkv", 30)
    retouched = tmp_path / "skin-src.mkv"
    _ff("-i", main, "-vf", "lutyuv=y=val+6", "-c:v", "ffv1", retouched)
    ctx, _ = _ctx(ctx_factory, main, 1.0, [(0.0, 0.4), (0.6, 1.0)], face=lambda t: t < 0.5, skin=lambda k: retouched)
    assert run_stage(ctx, load_stages()["bokeh"])
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    assert "skipped" not in doc["pieces"]["0000"] and "no face" in doc["pieces"]["0001"]["skipped"]
    man = read_artifact(ctx.w("mezz.json"), "mezz")
    assert man["writer"] == "bokeh" and "skipped" not in man["pieces"]["0001"]  # skin's piece is delivered
    assert man["pieces"]["0001"]["passthrough"] == "skin"
    y_out = _yuv(ctx.w("mezz") / "0001.mkv", 1)[0][0]
    assert np.array_equal(y_out, _yuv(retouched, 1, start=18)[0][0])

    ctx2, _ = _ctx(ctx_factory, main, 1.0, [(0.0, 0.4)], matte=False)
    ctx2.w("mezz.json").unlink(missing_ok=True)
    assert run_stage(ctx2, load_stages()["bokeh"])
    doc2 = read_artifact(ctx2.w("bokeh.json"), "bokeh")
    assert "needs matte" in doc2["reason"] and "matte" in doc2["pieces"]["0000"]["skipped"]
    man2 = read_artifact(ctx2.w("mezz.json"), "mezz") if ctx2.w("mezz.json").exists() else None
    assert man2 is None or man2["writer"] != "bokeh"  # without a matte bokeh never owns the mezzanine


@ffmpeg_only
def test_screen_camera_bokeh_only_feeds_full_frame_face_spans(ctx_factory, tmp_path):
    """The camera card keeps its unblurred skin source; only layout's full-frame body consumes camera bokeh."""
    from rushes.stages.bokeh import output_ranges

    main = _clip(tmp_path / "screen.mkv", 24)
    cam = _clip(tmp_path / "cam.mkv", 24)
    ctx, edl = _ctx(
        ctx_factory,
        main,
        0.8,
        [(0.0, 0.3), (0.4, 0.7)],
        **{"render.width": W, "render.height": H},
    )
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    ing["cam"] = str(cam)
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis")
    analysis["rushes"]["cam"] = analysis["rushes"]["main"] | {"rush": cam.name}
    write_artifact(ctx.w("analysis.json"), "analysis", analysis)
    matte = read_artifact(ctx.w("matte.json"), "matte")
    matte |= {"rush": cam.name, "role": "cam"}
    write_artifact(ctx.w("matte.json"), "matte", matte)
    p0 = from_dicts(edl["pieces"], FPS)[0]
    face = ctx.w("layout") / "face-0000.mkv"
    appearance = {
        "id": "layout:test",
        "key": [0],
        "f0": p0.f0,
        "f1": p0.f1,
        "out0": p0.out0,
        "out1": p0.out1,
        "src": p0.src0,
        "reason": "test",
        "body": [p0.f0, p0.f1],
        "clip": str(face),
    }
    layout = {"reason": None, "timeline": [], "appearances": [appearance], "crop": [0, 0, W, H]}
    write_artifact(ctx.w("layout.json"), "layout", layout)

    assert output_ranges(ctx) == [(p0.f0, p0.f1)]
    assert run_stage(ctx, load_stages()["bokeh"])
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    assert doc["role"] == "cam" and doc["ranges"] == [[p0.f0, p0.f1]]
    assert "skipped" not in doc["pieces"]["0000"]
    assert "not full frame" in doc["pieces"]["0001"]["skipped"]
    assert face.exists() and count_frames(face) == p0.frames
    man = read_artifact(ctx.w("mezz.json"), "mezz")
    assert all("skipped" in p for p in man["pieces"].values())  # the main screen is never replaced by camera bokeh


def test_bokeh_gates_fail_on_a_bad_piece():
    from rushes.stages.bokeh import bokeh_gates

    ok = {"frames": 10, "halo": 0.10, "halo_source": 0.09, "plate_flicker": 0.001, "source_flicker": 0.004}
    ok |= {"subject_changed": 0, "band_bad_share": 0.0, "halo_p90": 0.5, "halo_p90_source": 0.45}
    doc = {
        "params": {"face_sharpen": 0.0},
        "pieces": {
            "0000": ok,
            "0001": ok | {"halo": 0.30, "plate_flicker": 0.01},
            "0002": {"frames": 5, "skipped": "x"},
        },
    }
    g, info = bokeh_gates(doc)
    assert g == {
        "bokeh_halo": False,
        "bokeh_plate_flicker": False,
        "bokeh_subject": True,
        "bokeh_band_range": True,
        "bokeh_halo_p90": True,
    }
    assert info["bokeh"]["failing"] == ["0001"]
    assert not bokeh_gates({"pieces": {"0000": ok | {"band_bad_share": 2e-4}}})[0]["bokeh_band_range"]
    assert not bokeh_gates({"pieces": {"0000": ok | {"halo_p90": 0.8}}})[0]["bokeh_halo_p90"]
    # a ProRes mezzanine is not checked bit-exact: recorded as null and the subject gate is skipped, not passed as 0
    g, info = bokeh_gates({"pieces": {"0000": ok | {"subject_changed": None}}})
    assert "bokeh_subject" not in g and info["bokeh"]["subject_unchecked"] == ["0000"]
    assert bokeh_gates({"pieces": {"0000": {"frames": 5, "skipped": "x"}}}) == ({}, {})
    assert not bokeh_gates({"pieces": {"0000": ok | {"subject_changed": 3}}})[0]["bokeh_subject"]
    # no halo measurable (no edge with a visible step): the halo gate passes
    assert bokeh_gates({"pieces": {"0000": ok | {"halo": None, "halo_source": None}}})[0]["bokeh_halo"]


@pytest.fixture
def fake_depth():
    from rushes.engines.depth import DEPTH, fake_engine

    eng = fake_engine()
    DEPTH.register(eng)
    try:
        yield eng
    finally:
        DEPTH._engines.pop(eng.manifest.id, None)


@ffmpeg_only
def test_bokeh_with_a_depth_engine_grades_the_blur(ctx_factory, tmp_path, fake_depth):
    """With a depth engine (a floor receding upwards: near at the bottom), the far top of the frame is blurred and
    the bottom, nearer than the subject by more than keep_sharp, stays sharp; the depth result goes through the range
    cache, the subject stays bit-exact."""
    main = _clip(tmp_path / "take.mkv", 20)
    ctx, edl = _ctx(ctx_factory, main, 0.6, [(0.1, 0.5)], **{"depth.engine": "depth/fake", "bokeh.grain": False})
    assert run_stage(ctx, load_stages()["bokeh"])
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    rec = doc["pieces"]["0000"]
    assert doc["depth"] == "depth/fake" and rec["depth"] == "depth/fake" and rec["subject_changed"] == 0
    out = _yuv(ctx.w("mezz") / "0000.mkv", 1)[0][0].astype(np.float64)
    src = _yuv(main, 1, start=3)[0][0].astype(np.float64)

    def hf(z: np.ndarray) -> float:
        return float(
            np.abs(z - (np.roll(z, 1, 0) + np.roll(z, -1, 0) + np.roll(z, 1, 1) + np.roll(z, -1, 1)) / 4)[1:-1, 1:-1].mean()
        )

    top, bottom = (slice(2, 14), slice(110, 158)), (slice(82, 94), slice(110, 158))
    assert hf(out[top]) < 0.35 * hf(src[top])
    assert hf(out[bottom]) > 0.9 * hf(src[bottom])  # in front of the subject: kept sharp
    state = json.loads((ctx.outdir / "state.json").read_text())["stages"]["bokeh"]
    assert state["range_cache"]["misses"] == 1


def test_grain_sigma_ignores_fine_background_texture():
    """A 3 px checker reads as noise spatially; with the frame before, the temporal estimate finds the real noise."""
    from rushes.picture.bokeh import grain_sigma

    a, b = _background(1), _background(2)  # same checker, fresh noise (sigma 2)
    alpha = np.zeros((H, W), np.float32)
    assert grain_sigma(a, alpha) > 4.0
    assert 1.6 < grain_sigma(a, alpha, prev=b) < 2.5


def test_matte_reason_follows_the_presenter_role():
    from rushes.stages.bokeh import _matte_reason

    assert _matte_reason({"role": "cam", "reason": None, "pieces": {}}, "cam") is None
    why = _matte_reason({"role": "main", "reason": None, "pieces": {}}, "cam")
    assert "needs matte" in why and "cam" in why


def test_clean_plate_raises_no_warning_and_touches_no_warning_filters(monkeypatch):
    """Review (ADR 0020): stages overlap, so the plate never swaps the process-wide warning filters; a pixel the
    subject never left gives no all-NaN warning either."""
    import warnings

    import numpy as np

    from rushes.picture.plate import clean_plate

    frames = [np.full((8, 8, 3), v, np.float32) for v in (0.2, 0.4)]
    alphas = [np.zeros((8, 8), np.float32) for _ in frames]
    for a in alphas:
        a[2:6, 2:6] = 1.0  # the subject covers the middle on every frame: never seen there
    before = list(warnings.filters)
    with warnings.catch_warnings(record=True) as got:
        warnings.simplefilter("always")
        # a swap of the process-wide filters is a bug here: the plate module gets no warnings module to swap with
        monkeypatch.setattr("rushes.picture.plate.warnings", None, raising=False)
        plate = clean_plate(frames, alphas)
    assert not got and plate.shape == (8, 8, 3) and np.isfinite(plate).all()
    assert list(warnings.filters) == before


@pytest.mark.parametrize("n", [1, 2, 5, 8])
def test_the_plates_median_is_numpys_and_runs_on_every_core(monkeypatch, n):
    """#318: the plate of a 4K shot was one core's work for ten seconds. Bands of rows on a pool, the same bits."""
    import threading

    from rushes.picture import plate

    rng = np.random.default_rng(n)
    F = rng.random((n, 77, 40, 3), dtype=np.float32)
    hide = rng.random((n, 77, 40)) < 0.5
    hide[0] &= ~hide.all(0)  # one frame at least shows every pixel, as `clean_plate` guarantees
    used, take = set(), np.take_along_axis
    monkeypatch.setenv("RUSHES_NATIVE", "off")  # it is Python's own bands that are counted
    monkeypatch.setattr(np, "take_along_axis", lambda *a, **k: (used.add(threading.current_thread().name), take(*a, **k))[1])
    got = plate._hidden_median(F, hide)
    monkeypatch.undo()
    assert got.dtype == np.float32 and np.array_equal(got, np.nanmedian(np.where(hide[..., None], np.nan, F), axis=0))
    assert used and all(name.startswith("rushes-plate") for name in used)


def test_planar_composite_does_not_count_the_sources_own_footroom_as_clipped():
    """Camera footage often stores luma below code 16 (footroom). Clamping those codes to black is not something the
    composite did: only a sample the composite pushes further out of range than the source sample itself, by more
    than the half code that rounding absorbs, counts as clipped."""
    from rushes.picture.bokeh import composite_yuv
    from rushes.picture.yuv import layout

    lay = layout("yuv444p")
    assert lay is not None
    shape = (8, 8)
    alpha = np.full(shape, 0.999, np.float32)  # just inside the subject: still part of the soft band
    base = (np.full(shape, 10, np.uint8), np.full(shape, 128, np.uint8), np.full(shape, 128, np.uint8))
    grey = tuple(np.full(shape, value, np.uint8) for value in (60, 128, 128))
    zeros = np.zeros((*shape, 3))
    planes, clipped = composite_yuv(
        base, alpha, zeros, zeros, (8, 8), "bt709", "tv", lay, backgrounds=(grey, grey), return_clipped=True
    )
    assert not clipped.any()
    assert int(planes[0].min()) >= 16  # the output is still legal limited range

    pushed = (np.full(shape, 30, np.uint8), np.full(shape, 16, np.uint8), np.full(shape, 128, np.uint8))
    new = tuple(np.full(shape, value, np.uint8) for value in (60, 16, 128))
    old = tuple(np.full(shape, value, np.uint8) for value in (60, 240, 128))
    half = np.full(shape, 0.5, np.float32)
    _, clipped = composite_yuv(
        pushed, half, zeros, zeros, (8, 8), "bt709", "tv", lay, backgrounds=(new, old), return_clipped=True
    )
    assert clipped.all()  # chroma 16 + 0.5 * (16 - 240) leaves the range: a real clip


def test_grain_clip_is_measured_against_the_source():
    from rushes.picture.yuv import layout
    from rushes.stages.bokeh import _grain_luma

    lay = layout("yuv420p")
    assert lay is not None
    y = np.array([[16, 16, 100]], np.uint8)
    source = np.array([[8, 40, 100]], np.uint8)
    grain = np.array([[-3.0, -3.0, -0.2]], np.float32)
    got, clipped = _grain_luma(y, grain, "tv", lay, return_clipped=True, source=source)
    assert got.tolist() == [[16, 16, 100]]
    assert clipped.tolist() == [[False, True, False]]


@pytest.mark.parametrize(
    ("out", "source", "blurred", "counts"),
    [
        (0.0, 0.02, 0.03, False),  # black on black
        (0.03, 0.06, 0.05, False),  # dark clothes, a few codes darker
        (1.0, 1.0, 0.995, False),  # white on white
        (0.0, 0.02, 0.4, True),  # a black rim against a lit wall
        (0.0, 0.4, 0.02, True),  # the subject's lit edge gone black
        (0.0, 0.08, 0.08, True),  # black beside something only a little brighter
        (1.0, 0.96, 0.96, True),  # the same number of codes shows in white
        (0.4, 0.4, 0.4, True),  # not near an end of the range: no noise gets there
    ],
)
def test_a_clamp_counts_only_when_it_can_be_seen_at_that_brightness(out, source, blurred, counts):
    """#991: the clamp changed the pixel by ``out`` against what belongs there."""
    from rushes.picture.bokeh import band_range_luma

    shape = (64, 96)
    a = np.full(shape, 0.5, np.float32)
    clipped = np.zeros(shape, bool)
    clipped[20:24, 30:40] = True
    maps = [np.full(shape, v, np.float32) for v in (out, source, blurred)]
    maps[2][:, ::12], maps[2][:, 6::12] = 0.0, 1.0  # black and white nearby: the local range excuses any rim
    maps[2][20:24, 30:40] = blurred
    assert band_range_luma(maps[0], a, maps[2], maps[1], quantum=1 / 219, grain=clipped)[0] == (40 if counts else 0)
    # what the composite itself pushed out of range, a colour too, counts whatever the luma shows
    assert band_range_luma(maps[0], a, maps[2], maps[1], quantum=1 / 219, clipped=clipped)[0] == 40


def _on_the_card(monkeypatch) -> None:  # noqa: ANN001
    """The graphics card's code, on PyTorch's processor device."""
    torch = pytest.importorskip("torch")
    from rushes.stages import bokeh as stage_module

    monkeypatch.setattr(stage_module, "_planned_device", lambda _ctx: torch.device("cpu"))


@pytest.mark.parametrize(("subject", "background"), [(131, 131), (180, 90), (60, 60)])
def test_a_black_rim_with_black_nearby_counts(subject, background):
    """A black line in the picture lets the local range allow black; the rim it hides behind still shows."""
    from rushes.picture.bokeh import band_range_luma
    from rushes.picture.yuv import layout
    from rushes.stages.bokeh import _grain_luma

    lay = layout("yuv420p")
    assert lay is not None
    x = np.mgrid[:270, :480][1]
    a = np.clip((240 - x) / 6 + 0.5, 0, 1).astype(np.float32)
    source = np.where(x < 240, subject, background).astype(np.uint8)
    source[:, 230:233] = 16
    out = source.copy()
    out[(a > 0.1) & (a < 0.9)] = 16
    grain = np.random.default_rng(0).normal(0, 2, a.shape).astype(np.float32) * (1 - a)
    luma, clipped = _grain_luma(out, grain, "tv", lay, return_clipped=True, source=source)
    share = lambda y: (y.astype(np.float32) - 16) / 219  # noqa: E731
    blurred = np.full(a.shape, (background - 16) / 219, np.float32)
    bad, total, _ = band_range_luma(share(luma), a, blurred, share(source), quantum=1 / 219, grain=clipped)
    assert bad / total > 0.1


@ffmpeg_only
@pytest.mark.parametrize("card", [False, True])
def test_grain_on_black_beside_a_bright_pixel_is_judged_before_downsampling(ctx_factory, tmp_path, monkeypatch, card):
    from rushes.stages import bokeh as stage_module

    if card:
        _on_the_card(monkeypatch)
    monkeypatch.setattr(stage_module, "WORK_WIDTH", W // 2)
    a = np.zeros((H, W), np.float32)
    a[:, 80:84] = [0.03, 0.37, 0.75, 0.96]
    a[:, 84:] = 1

    def frame(i):
        y = np.rint(16 + 84 * a)
        y[:, 50:54] = 14
        return np.vstack([y, np.full((H // 2, W), 128)]).astype(np.uint8)

    monkeypatch.setattr(stage_module, "grain_sigma_luma", lambda *_: 2.0)
    ctx = _dark_edge_ctx(ctx_factory, tmp_path, n=6, frame=frame)
    write_alpha(ctx.w("matte") / "0000.mkv", [a] * 6, (W, H), FPS)
    assert run_stage(ctx, load_stages()["bokeh"], force=True)
    rec = read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]
    assert rec["grain_sigma"] > 0
    assert rec["band_clipped"] == 0 and rec["band_bad_share"] == 0


def _dark_edge_frame(i: int) -> np.ndarray:
    """yuv420p planes in one array: a black chair behind a person in dark clothes, camera noise, some of it under 16."""
    rng = np.random.default_rng(500 + i)
    y = np.full((H, W), 90.0)
    y[:, 30:] = 17.5  # the chair
    y[:, 104:] = 19.0  # the clothes
    y += rng.normal(0, 1.6, (H, W))
    uv = np.full((H // 2, W), 128.0)
    return np.concatenate([np.clip(np.rint(y), 1, 254), uv]).astype(np.uint8)


def _dark_edge_ctx(ctx_factory, tmp_path, n: int = 24, frame=_dark_edge_frame, **values):  # noqa: ANN001
    src = tmp_path / "dark.mkv"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}", "-r", "30", "-i", "-"]
    cmd += ["-c:v", "ffv1", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    frames = b"".join(frame(i).tobytes() for i in range(n))
    subprocess.run([*cmd, str(src)], input=frames, check=True, capture_output=True)
    ctx, _ = _ctx(ctx_factory, src, n / FPS, [(0.0, n / FPS)], **values)
    a = np.zeros((H, W), np.float32)
    a[:, 98:104] = np.linspace(0.1, 0.9, 6)
    a[:, 104:] = 1.0
    write_alpha(ctx.w("matte") / "0000.mkv", [a] * n, (W, H), FPS)
    return ctx


@ffmpeg_only
@pytest.mark.parametrize("card", [False, True])
def test_a_dark_object_at_the_edge_with_luma_under_black_passes(ctx_factory, tmp_path, monkeypatch, card):
    """#991: a black chair behind dark clothes, about 1 % and more of it stored under legal black. Nothing is visible."""
    from rushes.stages.bokeh import bokeh_gates

    luma = np.stack([_dark_edge_frame(i)[:H, 98:] for i in range(24)])
    assert (luma < 16).mean() > 0.01
    if card:
        _on_the_card(monkeypatch)
    ctx = _dark_edge_ctx(ctx_factory, tmp_path)
    assert run_stage(ctx, load_stages()["bokeh"], force=True)
    doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
    assert doc["pieces"]["0000"]["grain_sigma"] > 0.5
    assert doc["pieces"]["0000"]["frames_on"] == ("torch:cpu" if card else "cpu")
    assert bokeh_gates(doc)[0]["bokeh_band_range"], doc["pieces"]["0000"]


@ffmpeg_only
@pytest.mark.parametrize("way", ["frames at once", "one by one", "card"])
def test_every_way_to_blur_asks_whether_clamped_grain_shows(ctx_factory, tmp_path, monkeypatch, way):
    """The grain that the clamp held back reaches the measure on each path: seen, it counts; unseen, it does not."""
    from rushes.picture import bokeh as picture
    from rushes.stages.bokeh import bokeh_gates

    real, shows = picture.clamp_unseen, False

    def unseen(out, belongs):  # noqa: ANN001, ANN202
        return real(out, belongs) & (not shows)

    monkeypatch.setattr(picture, "clamp_unseen", unseen)
    if way == "card":
        _on_the_card(monkeypatch)
        from rushes.picture import plate_torch

        monkeypatch.setattr(plate_torch, "clamp_unseen", unseen)
    ctx = _dark_edge_ctx(ctx_factory, tmp_path, **({"bokeh.face_sharpen": 0.3} if way == "one by one" else {}))
    for shows in (False, True):
        monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / f"kept-{shows}"))
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        doc = read_artifact(ctx.w("bokeh.json"), "bokeh")
        assert bokeh_gates(doc)[0]["bokeh_band_range"] is not shows, doc["pieces"]["0000"]


@ffmpeg_only
@pytest.mark.parametrize("card", [False, True])
@pytest.mark.parametrize("rim", ["dark", "bright"])
def test_a_rim_that_can_be_seen_still_fails_the_gate(ctx_factory, tmp_path, monkeypatch, rim, card):
    """The same recording with a composite that leaves a bright line at the dark edge, or a black one at a lit edge."""
    from rushes.stages import bokeh as stage_module

    real = stage_module.composite_yuv

    def broken(base, alpha, *args, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        planes, clipped, used = real(base, alpha, *args, **kw)
        y = planes[0].copy()
        line = (alpha > 0.3) & (alpha < 0.5)
        y[line] = 16 if rim == "dark" else 70
        return (y, *planes[1:]), clipped, used

    monkeypatch.setattr(stage_module, "composite_yuv", broken)
    if card:
        _on_the_card(monkeypatch)
        from rushes.picture.bokeh_torch import TorchPiece

        right = TorchPiece._composite

        def wrong(self, src, a, new, old, seed):  # noqa: ANN001, ANN202
            out, qa = right(self, src, a, new, old, seed)
            out[0][(a > 0.3) & (a < 0.5)] = 16 if rim == "dark" else 70
            return out, (((self._area(out[0], self.work) - 16) / 219).clamp(0, 1), *qa[1:])

        monkeypatch.setattr(TorchPiece, "_composite", wrong)
    if rim == "dark":
        main = _clip(tmp_path / "lit.mkv", 24)
        ctx, _ = _ctx(ctx_factory, main, 24 / FPS, [(0.0, 24 / FPS)])
    else:
        ctx = _dark_edge_ctx(ctx_factory, tmp_path)
    assert run_stage(ctx, load_stages()["bokeh"], force=True)
    assert not stage_module.bokeh_gates(read_artifact(ctx.w("bokeh.json"), "bokeh"))[0]["bokeh_band_range"]
    assert stage_module.BAND_BAD_MAX == 1e-4  # the limit is not the way out


@ffmpeg_only
def test_a_kept_piece_that_failed_the_old_measure_is_measured_again(ctx_factory, tmp_path, monkeypatch):
    """A project made before #991 keeps its blurred pieces and their numbers. One that failed is asked again; one that
    passed is kept."""
    from rushes.range_cache import RangeCache
    from rushes.stages import bokeh as stage_module

    made = []
    real_piece, real_put = stage_module._bokeh_piece, RangeCache.put
    monkeypatch.setattr(stage_module, "_bokeh_piece", lambda *a, **k: made.append(1) or real_piece(*a, **k))
    share, rule = [3e-4], [{}]

    def old_put(self, key, src, meta=None):  # noqa: ANN001, ANN202
        meta = {k: v for k, v in (meta or {}).items() if k != "band_rule"} | {"band_bad_share": share[0]} | rule[0]
        return real_put(self, key, src, meta)

    # rule 2 told the grain apart on the processor only
    for old, by, runs in ((3e-4, {}, 2), (0.0, {}, 1), (3e-4, {"band_rule": 2}, 2)):
        share[0], rule[0] = old, by
        made.clear()
        folder = tmp_path / f"{runs}-{len(by)}"
        folder.mkdir()
        monkeypatch.setenv("RUSHES_CACHE", str(folder / "cache"))
        ctx = _dark_edge_ctx(ctx_factory, folder)
        monkeypatch.setattr(RangeCache, "put", old_put)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        monkeypatch.setattr(RangeCache, "put", real_put)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)
        assert len(made) == runs
        assert read_artifact(ctx.w("bokeh.json"), "bokeh")["pieces"]["0000"]["band_bad_share"] == 0.0


def _band_scene(source_luma: float):
    """Synthetic soft band, all in normalised luma: a mid-grey subject (alpha 1) on the right, a uniform grey
    background (0.3, plate and blur alike) on the left and a 4 px band at alpha 0.1 between them whose source pixels
    are ``source_luma``, inconsistent with the matte when far from 0.1 * F + 0.9 * 0.3 (a dark chair arm or a
    bright shirt edge the matte left mostly background)."""
    from rushes.picture.yuv import layout, rgb_to_yuv

    H, W = 32, 64
    lay = layout("yuv420p")
    assert lay is not None
    a = np.zeros((H, W), np.float32)
    a[:, 32:36] = 0.1
    a[:, 36:] = 1.0
    frame = np.full((H, W, 3), 0.3, np.float32)
    frame[:, 32:36] = source_luma
    frame[:, 36:] = 0.5
    plate = np.full((H, W, 3), 0.3, np.float32)
    return lay, a, rgb_to_yuv(frame, "bt709", "tv", lay), plate


@pytest.mark.parametrize("source_luma", [0.0, 0.95])
def test_planar_composite_bounds_the_premultiplied_foreground(source_luma):
    """bokeh/2 keeps aF = I - (1 - a) B_old within [0, a]; the planar path must too (on luma), or a black chair arm
    behind a band at alpha 0.1 stays sharp and black (a dark rim) and a shirt edge the matte gave 0.1 stays a bright
    notch, both outside the band's local range (``bokeh_band_range``)."""
    from rushes.picture.bokeh import band_range_luma, composite_yuv
    from rushes.stages.bokeh import _qa_luma_planes

    lay, a, base, plate = _band_scene(source_luma)
    H, W = a.shape
    planes, background, clipped, used = composite_yuv(
        base, a, plate, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0,
        return_background=True, return_clipped=True, return_alpha=True,
    )  # fmt: skip
    # Alpha 0.1 is the background side of the edge and is not promoted from an unreliable plate mismatch. The local
    # subject-colour clamp, rather than a discontinuous alpha correction, keeps the result in range.
    assert np.array_equal(used, a)
    qa_out, qa_src, qa_blur, qa_a, qa_clipped = _qa_luma_planes(
        planes[0], base[0], background[0], used, clipped, (W, H), "tv", lay
    )
    bad, total, n_clipped = band_range_luma(qa_out, qa_a, qa_blur, qa_src, quantum=1 / 219, clipped=qa_clipped)
    assert total == H * 4 and n_clipped == 0
    assert bad == 0


@pytest.mark.parametrize(("subject_luma", "source_luma"), [(0.3, 0.6), (0.5, 0.05)])
def test_planar_composite_keeps_the_foreground_within_the_local_subject_range(subject_luma, source_luma):
    """A bright gap of wall between a chair arm and a shirt (or a dark one) at alpha 0.3, where the low-resolution
    plate misses the gap's brightness: ``aF = I - (1 - a) B_old`` stays inside ``[0, a]`` and so the gap stays sharp,
    brighter (or darker) than the subject and the blurred background around it. The foreground colour of an edge
    pixel is the subject's own nearby colour, so ``aF`` is kept within ``a`` times the local subject luma range."""
    from rushes.picture.bokeh import band_range_luma, composite_yuv
    from rushes.picture.yuv import layout, rgb_to_yuv
    from rushes.stages.bokeh import _qa_luma_planes

    H, W = 32, 64
    lay = layout("yuv420p")
    assert lay is not None
    a = np.zeros((H, W), np.float32)
    a[:, 32:36] = 0.3
    a[:, 36:] = 1.0
    frame = np.full((H, W, 3), 0.3, np.float32)
    frame[:, 32:36] = source_luma
    frame[:, 36:] = subject_luma
    plate = np.full((H, W, 3), 0.3, np.float32)
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    planes, background, clipped = composite_yuv(
        base, a, plate, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0, return_background=True, return_clipped=True
    )
    qa_out, qa_src, qa_blur, qa_a, qa_clipped = _qa_luma_planes(planes[0], base[0], background[0], a, clipped, (W, H), "tv", lay)
    bad, total, _ = band_range_luma(qa_out, qa_a, qa_blur, qa_src, quantum=1 / 219, clipped=qa_clipped)
    assert total == H * 4
    assert bad == 0
    assert np.array_equal(planes[0][:, 36:], base[0][:, 36:])  # the subject itself is untouched


def test_planar_composite_without_subject_in_reach_uses_background_not_a_fake_foreground():
    """Far from any alpha >= 0.5 sample, a low-alpha feature is background rather than black/white foreground."""
    from rushes.picture.bokeh import composite_yuv
    from rushes.picture.yuv import layout, rgb_to_yuv

    H, W = 16, 160
    lay = layout("yuv420p")
    assert lay is not None
    a = np.zeros((H, W), np.float32)
    a[:, 8:12] = 0.3
    a[:, 150:] = 1.0  # out of the window's reach
    frame = np.full((H, W, 3), 0.3, np.float32)
    frame[:, 2:12] = 0.6  # visible beside the band too (2-8): the background explains it, so alpha stays 0.3
    plate = np.full((H, W, 3), 0.3, np.float32)  # the low-resolution plate misses that brightness
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    planes = composite_yuv(base, a, plate, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0)
    assert abs(float(planes[0][:, 8:12].mean()) - (16 + 0.3 * 219)) <= 1.0


def _ghost_hand_scene(width: int = 192):
    """A dark motion-blurred hand (luma 0.2) over a bright wall (0.6) that the matte gave only alpha 0.5, far from any
    definite subject: the nasa-60 0012 failure (out 0.315, the blurred wall 0.63, no subject sample in the window)."""
    from rushes.picture.yuv import layout, rgb_to_yuv

    H, W = 64, width
    lay = layout("yuv420p")
    assert lay is not None
    a = np.zeros((H, W), np.float32)
    a[20:44, 40:72] = 0.5
    frame = np.full((H, W, 3), 0.6, np.float32)
    frame[20:44, 40:72] = 0.2
    plate = np.full((H, W, 3), 0.6, np.float32)
    return lay, a, rgb_to_yuv(frame, "bt709", "tv", lay), plate


def test_planar_composite_makes_an_inconsistent_alpha_consistent_instead_of_a_ghost():
    """bokeh/2 raised a band alpha that cannot explain the frame (`refine_alpha`); the planar path dropped that step
    and clamped the foreground instead, so an under-matted dark hand came out a translucent grey ghost far outside the
    band's local range (``bokeh_band_range`` 0.000135 on the nasa-60 benchmark). The alpha is now raised to the least
    value that explains the pixel and the hand keeps its own luma."""
    from rushes.picture.bokeh import band_range_luma, composite_yuv
    from rushes.stages.bokeh import _qa_luma_planes

    lay, a, base, plate = _ghost_hand_scene()
    H, W = a.shape
    planes, background, clipped, used = composite_yuv(
        base, a, plate, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0,
        return_background=True, return_clipped=True, return_alpha=True,
    )  # fmt: skip
    hand = (slice(22, 42), slice(42, 70))
    assert float(used[hand].min()) >= 0.6  # (0.6 - 0.2) / 0.6 = 0.67 explains a black-or-darker foreground
    assert float(used[a == 0].max()) == 0.0  # outside the band nothing changes
    src_y = (base[0][hand].astype(np.float32) - 16) / 219
    out_y = (planes[0][hand].astype(np.float32) - 16) / 219
    assert float(np.abs(out_y - src_y).max()) <= 0.02  # not lightened towards the wall: no ghost
    qa_out, qa_src, qa_blur, qa_a, qa_clipped = _qa_luma_planes(planes[0], base[0], background[0], a, clipped, (W, H), "tv", lay)
    bad, total, _ = band_range_luma(qa_out, qa_a, qa_blur, qa_src, quantum=1 / 219, clipped=qa_clipped)
    assert total > 0 and bad == 0


def test_band_range_does_not_admit_a_low_alpha_background_sample_as_subject():
    """An alpha-0.1 background feature cannot admit its own 0.2 luma into the range over a 0.6 plate."""
    from rushes.picture.bokeh import band_range_luma, composite_yuv
    from rushes.picture.yuv import layout, rgb_to_yuv
    from rushes.stages.bokeh import _qa_luma_planes

    H, W = 24, 64
    lay = layout("yuv420p")
    assert lay is not None
    alpha = np.full((H, W), 0.1, np.float32)
    frame = np.full((H, W, 3), 0.2, np.float32)
    plate = np.full((H, W, 3), 0.6, np.float32)
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    planes, background, clipped, corrected = composite_yuv(
        base,
        alpha,
        plate,
        plate,
        (W, H),
        "bt709",
        "tv",
        lay,
        return_background=True,
        return_clipped=True,
        return_alpha=True,
    )
    assert np.array_equal(corrected, alpha)
    qa_out, qa_src, qa_blur, qa_alpha, qa_clipped = _qa_luma_planes(
        planes[0], base[0], background[0], alpha, clipped, (W, H), "tv", lay
    )
    bad, total, _ = band_range_luma(qa_out, qa_alpha, qa_blur, qa_src, quantum=1 / 219, clipped=qa_clipped)
    assert total == H * W and bad == 0


def test_planar_composite_leaves_a_band_alpha_the_visible_background_explains():
    """A dark chair arm seen through the band at alpha 0.1 that is also visible beside it lies inside the background
    envelope: its alpha stays, so the arm is blurred with the background instead of becoming sharp subject."""
    from rushes.picture.bokeh import composite_yuv
    from rushes.picture.yuv import layout, rgb_to_yuv

    H, W = 32, 96
    lay = layout("yuv420p")
    assert lay is not None
    a = np.zeros((H, W), np.float32)
    a[:, 40:44] = 0.1
    a[:, 44:] = 1.0
    frame = np.full((H, W, 3), 0.6, np.float32)
    frame[:, 30:44] = 0.05  # the arm: visible at 30-40, under the band at 40-44
    frame[:, 44:] = 0.4
    plate = np.full((H, W, 3), 0.6, np.float32)
    base = rgb_to_yuv(frame, "bt709", "tv", lay)
    _, used = composite_yuv(base, a, plate, plate, (W, H), "bt709", "tv", lay, keep=a >= 1.0, return_alpha=True)
    assert np.array_equal(used, a)


def test_flicker_measured_off_thread_is_the_same_number():
    """#318: the flicker pairs are computed on an executor, off the thread feeding the frame pool; the sum is still
    taken in frame order, so the gate's number is unchanged."""
    from concurrent.futures import ThreadPoolExecutor

    from rushes.stages.bokeh import _Flicker

    rng = np.random.default_rng(4)
    frames = [rng.random((54, 96, 3), dtype=np.float32) for _ in range(30)]
    bg = rng.random((54, 96)) > 0.3
    still = [i % 7 != 3 for i in range(30)]
    inline = _Flicker()
    with ThreadPoolExecutor(2) as pool:
        offloaded = _Flicker(pool)
        for img, s in zip(frames, still):
            inline.add(img, bg, s)
            offloaded.add(img, bg, s)
        assert offloaded.value() == inline.value() is not None
    assert _Flicker().value() is None


def test_alpha_float_on_the_workers_matches_read_alpha(tmp_path):
    """#318: the frame pool converts raw alpha itself; the float frames are read_alpha's exactly."""
    from rushes.engines.matte import read_alpha
    from rushes.stages.bokeh import _alpha_float

    frames = [np.linspace(0, 1, 64 * 48, dtype=np.float32).reshape(48, 64) ** (k + 1) for k in range(3)]
    path = tmp_path / "a.mkv"
    write_alpha(path, frames, (64, 48), 30.0)
    for f, raw in zip(read_alpha(path), read_alpha(path, raw=True)):
        assert np.array_equal(_alpha_float(raw), f)


@ffmpeg_only
def test_bokeh_reserves_gpu_before_compositing(ctx_factory, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes import lease
    from rushes.picture import bokeh_torch

    main = _clip(tmp_path / "take.mkv", 12)
    ctx, _ = _ctx(ctx_factory, main, 0.4, [(0.0, 0.4)], **{"hardware.remote_busy": "fallback"})
    monkeypatch.setattr(bokeh_torch, "torch_device", lambda accel: SimpleNamespace(type="cuda"))
    monkeypatch.setattr(bokeh_torch, "device_label", lambda device: pytest.fail("used a busy GPU"))
    lease.open_run(ctx)
    monkeypatch.setattr(lease, "try_acquire", lambda *a, **kw: False)
    assert run_stage(ctx, load_stages()["bokeh"])
    notice = ctx.state["stages"]["bokeh"]["notices"][0]
    assert notice["kind"] == "device_busy" and notice["engine"] == "bokeh" and notice["to"] == "cpu"


@ffmpeg_only
@pytest.mark.parametrize("sharpen", [0.0, 0.1])
def test_sideways_move_between_plate_samples(ctx_factory, tmp_path, monkeypatch, sharpen):
    """A missed shoulder on every plate sample becomes visible only between samples."""
    _check_sideways_move(ctx_factory, tmp_path, monkeypatch, sharpen)


@ffmpeg_only
def test_worker_engine_checks_between_plate_samples(ctx_factory, tmp_path, monkeypatch):
    _check_sideways_move(ctx_factory, tmp_path, monkeypatch, 0.0, worker_engine=True)


def _check_sideways_move(ctx_factory, tmp_path, monkeypatch, sharpen, remote="off", worker_engine=False):
    from rushes.stages import bokeh as stage

    monkeypatch.setattr(stage, "PLATE_SAMPLES", 3)

    def scene(i: int):
        a = _disc_alpha(105 if 7 <= i < 15 else 40, H / 2)
        return np.rint(a[..., None] * RED + (1 - a[..., None]) * 115).astype(np.uint8), a

    main = _clip(tmp_path / "take.mkv", 40, scene)
    ctx, _ = _ctx(
        ctx_factory, main, 1.3, [(0.1, 1.2)], **{"bokeh.grain": False, "bokeh.face_sharpen": sharpen, "hardware.remote": remote}
    )
    top = np.arange(H)[:, None] < H / 2
    masks = [scene(i)[1] if 7 <= i < 15 else scene(i)[1] * top for i in range(3, 36)]
    matte = ctx.w("matte") / "0000.mkv"
    write_alpha(matte, iter(masks), (W, H), FPS)
    if worker_engine:
        from rushes.engines.frames import bokeh_piece
        from rushes.engines.ports import EngineCtx
        from rushes.stage_bench import requests

        req = requests(main, 3, 33, matte, tmp_path)["bokeh"]
        req.settings["grain"] = False
        result = bokeh_piece.run(req, EngineCtx("cpu", tmp_path, {}, lambda message: None))
        _check_vacated_background(result.video)
        return
    assert run_stage(ctx, load_stages()["bokeh"])
    _check_vacated_background(ctx.w("mezz") / "0000.mkv")
    if not sharpen:
        write_alpha(ctx.w("matte") / "0000.mkv", (scene(i)[1] for i in range(3, 36)), (W, H), FPS)
        assert run_stage(ctx, load_stages()["bokeh"], force=True)  # no matte stage ran, so its key did not change
        dark = tmp_path / "dark.mkv"
        _ff("-i", ctx.w("mezz") / "0000.mkv", "-vf", "eq=brightness=-0.2:enable=between(n\\,4\\,11)", "-c:v", "ffv1", dark)
        _check_vacated_background(dark)


def _check_vacated_background(path: Path):
    frames = _yuv(path, 34)
    assert len(frames) == 33
    for i, (_, _, v) in enumerate(frames, 3):
        # Measure the duplicate's chroma only where the true subject has vacated its old footprint.
        visible = _disc_alpha(40, H / 2) * (1 - _disc_alpha(105 if 7 <= i < 15 else 40, H / 2, R + 6))
        assert (np.abs(v.astype(int) - 128) * visible[::2, ::2]).max() <= 3, i


@pytest.mark.parametrize("level", [0.0, 1.0])
def test_recovered_gap_never_blurs_subject_colour_into_plate(level):
    from rushes.picture.bokeh import layered_blur
    from rushes.picture.plate import recover_unseen_background

    plate = np.full((H, W, 3), 0.45, np.float32)
    for x in range(30, 90, 5):
        alpha = np.zeros((H, W), np.float32)
        alpha[:, x - 4 : x] = 0.3  # a soft lobe over real background adjacent to the speaker
        alpha[:, x : x + 40] = 1
        frame = np.where(alpha[..., None] == 1, level, plate)
        recovered, used = recover_unseen_background(frame, alpha, plate, alpha > 0)
        assert used
        diff = np.abs(layered_blur(recovered, None, 4) - layered_blur(plate, None, 4))
        assert (diff * alpha[..., None]).max() < 1e-6, x


@pytest.mark.parametrize("shape", [(1, 1), (1, 21), (33, 1), (27, 35), (21, 1921), (31, 3847)])
@pytest.mark.parametrize("bits", [8, 10])
@pytest.mark.parametrize("levels", ["tv", "pc"])
def test_unmixing_the_band_matches_unmixing_the_whole_frame(shape, bits, levels):
    from rushes.picture import bokeh, yuv

    lay = yuv.layout("yuv420p" if bits == 8 else "yuv420p10le")
    black, white = yuv.plane_bounds(lay, levels, 0)
    h, w = shape
    rng = np.random.default_rng(389)
    y, bg = rng.integers(0, 2**bits, (2, h, w * 2), lay.dtype)[:, ::-1, ::2]
    a = rng.choice(np.array([0.0, 0.3, 0.949, 0.95, 0.999, 1.0], np.float32), (h, 2 * w))[:, ::-2]
    band = np.zeros_like(a, bool)
    # The crop must keep the full frame's block size, with a partial block at the right edge.
    band[h // 2, w // 2 : w // 2 + 13] = True
    for x in (a, bg, y):
        x.setflags(write=False)
    assert bokeh.unmixed_foreground(y, a, bg, np.zeros(shape, bool), black, white) is y
    for alpha in (a, np.full(shape, 0.95, np.float32), np.ones(shape, np.float32)):
        mask = alpha >= bokeh.SUBJECT_ALPHA
        mixed = mask & (alpha < 1.0)
        want = y
        if mixed.any():
            want = y.astype(np.float32)
            av, old = alpha[mixed], bg.astype(np.float32)[mixed]
            want[mixed] = np.clip(black + ((want[mixed] - black) - (1.0 - av) * (old - black)) / av, black, white)
        got = bokeh.unmixed_foreground(y, alpha, bg, mask, black, white)
        assert got.dtype == want.dtype and got.tobytes() == want.tobytes()
        expected = bokeh.subject_luma_range(want, alpha, band, black, white)
        actual = bokeh.subject_luma_range(y, alpha, band, black, white, background=bg)
        for low_or_high, ref in zip(actual, expected, strict=True):
            assert low_or_high.tobytes() == ref.tobytes()
