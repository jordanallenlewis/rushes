"""PF6: Shorts from the master (face-centred 9:16 reframe, safe zones, loudness, review ids)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from rushes.shorts_reframe import crop_path, crop_size, face_frames, sendcmd_lines

FPS = 30.0
SRC_W, SRC_H = 1920, 1080


def moving_face(n: int, fps: float, x0: float, speed: float, w: float, wobble: float = 0.0, rate: float = 5.0):
    """A face track sampled at ``rate`` fps (normalised boxes), moving at ``speed`` frame widths per second."""
    out = []
    for k in range(int(n / fps * rate) + 1):
        t = k / rate
        cx = x0 + speed * t + wobble * math.sin(2 * t)
        cx = min(max(cx, w / 2), 1 - w / 2)
        out.append({"t": t, "box": [cx - w / 2, 0.3, w, w * 16 / 9]})
    return out


def inside_every_frame(path, samples, n) -> bool:
    left, right = face_frames(samples, n, FPS, SRC_W)
    cw, _ = path.crop
    x = path.x
    ok = np.isnan(left) | ((x <= np.floor(left) + 1e-9) & (x + cw >= np.ceil(right) - 1e-9))
    return bool(ok.all())


def test_crop_size_is_nine_by_sixteen_full_height():
    assert crop_size(1920, 1080) == (608, 1080)
    assert crop_size(3840, 2160) == (1216, 2160)
    w, h = crop_size(1080, 1920)  # already vertical: the whole frame
    assert (w, h) == (1080, 1920)


def test_static_face_gives_a_static_centred_crop():
    n = 300
    samples = moving_face(n, FPS, 0.3, 0.0, 0.1)
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=[0, 150])
    assert len(set(p.x.tolist())) == 1
    cw, _ = p.crop
    assert abs(p.x[0] + cw / 2 - 0.3 * SRC_W) <= 2


def test_no_face_holds_the_centre_and_says_why():
    p = crop_path(90, FPS, SRC_W, SRC_H, [], bounds=[0])
    cw, _ = p.crop
    assert set(p.x.tolist()) == {(SRC_W - cw) // 2}
    assert p.groups[0]["reason"].startswith("no face")


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    n=st.integers(30, 600),
    x0=st.floats(0.05, 0.95),
    speed=st.floats(-0.15, 0.15),
    w=st.floats(0.04, 0.25),
    wobble=st.floats(0.0, 0.1),
    groups=st.lists(st.integers(1, 599), max_size=6),
)
def test_face_box_inside_crop_on_every_frame(n, x0, speed, w, wobble, groups):
    samples = moving_face(n, FPS, x0, speed, w, wobble)
    bounds = sorted({0, *[g for g in groups if g < n]})
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=bounds)
    assert len(p.x) == n
    cw, _ = p.crop
    assert (p.x >= 0).all() and (p.x + cw <= SRC_W).all()
    assert inside_every_frame(p, samples, n)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    n=st.integers(60, 600),
    x0=st.floats(0.05, 0.95),
    speed=st.floats(-0.1, 0.1),
    w=st.floats(0.04, 0.2),
    groups=st.lists(st.integers(1, 599), max_size=6),
)
def test_moves_are_static_eased_or_cut_and_bounded(n, x0, speed, w, groups):
    """Between moves the crop holds still; an eased move is monotonic, no longer than its planned length and never
    faster than max_speed; anything else is an instant reframe on a segment boundary."""
    max_speed = 0.6
    samples = moving_face(n, FPS, x0, speed, w)
    bounds = sorted({0, *[g for g in groups if g < n]})
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=bounds, move_s=0.5, max_speed=max_speed)
    moving = np.zeros(n, bool)
    for m in p.moves:
        a, b = m["f0"], m["f1"]
        if m["kind"] == "ease":
            seg = p.x[a - 1 : b + 1] if a > 0 else p.x[a : b + 1]
            d = np.diff(seg)
            assert (d >= 0).all() or (d <= 0).all(), m
            assert np.abs(d).max() <= max_speed * SRC_W / FPS * 1.0 + 1, m  # one pixel of rounding
            moving[a:b] = True
        else:
            assert m["kind"] == "cut" and b == a
    starts = {g["f0"] for g in p.groups}
    for f in range(1, n):
        if p.x[f] != p.x[f - 1] and not moving[f] and not moving[f - 1]:
            assert f in starts, f  # a jump only where a group starts


def test_an_ease_is_smoothstep_shaped():
    n = 120
    samples = [{"t": t / 5, "box": [0.35 if t < 10 else 0.43, 0.3, 0.1, 0.18]} for t in range(int(n / FPS * 5) + 1)]
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=[0, 60], move_s=0.5)
    eases = [m for m in p.moves if m["kind"] == "ease"]
    assert eases, p.moves
    m = eases[0]
    seg = p.x[m["f0"] : m["f1"]].astype(float)
    d = np.abs(np.diff(seg))
    assert d[len(d) // 2] >= d[0] and d[len(d) // 2] >= d[-1]  # slow in, fast middle, slow out


def test_reframe_lands_on_an_edit_cut_instantly():
    n = 120
    samples = [{"t": t / 5, "box": [0.35 if t < 10 else 0.43, 0.3, 0.1, 0.18]} for t in range(int(n / FPS * 5) + 1)]
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=[0, 60], cuts=[60])
    assert [m["kind"] for m in p.moves] == ["cut"] and p.moves[0]["f0"] == 60
    assert "edit cut" in p.moves[0]["reason"]


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    cut=st.integers(20, 280),
    xa=st.floats(0.05, 0.4),
    xb=st.floats(0.55, 0.85),  # a detection box lies inside the frame (xb + w <= 1)
    w=st.floats(0.05, 0.12),
    phase=st.floats(0, 0.199),
    left_first=st.booleans(),
)
def test_face_jumping_at_an_edit_cut_reframes_exactly_on_the_cut(cut, xa, xb, w, phase, left_first):
    """A different shot after the cut (the face elsewhere): one instant reframe on the cut frame, none before it, and
    the real face inside the crop on every frame. Samples (5 Hz) are never interpolated or held across the cut."""
    n = 300
    if not left_first:
        xa, xb = xb, xa
    real = lambda f: xa if f < cut else xb  # noqa: E731 - the face's left edge (normalised) on frame f
    samples = []
    for k in range(int(n / FPS * 5) + 1):
        t = phase + k / 5
        if t * FPS < n:
            samples.append({"t": t, "box": [real(math.floor(t * FPS + 1e-6)), 0.3, w, w * 16 / 9]})
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=[0], cuts=[cut])
    assert [(m["kind"], m["f0"]) for m in p.moves] == [("cut", cut)], p.moves
    cw, _ = p.crop
    for f in range(n):
        lo, hi = real(f) * SRC_W, (real(f) + w) * SRC_W
        assert p.x[f] <= math.floor(lo) and p.x[f] + cw >= math.ceil(hi), (f, p.x[f], lo, hi)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(at_end=st.booleans(), xa=st.floats(0.05, 0.4), xb=st.floats(0.55, 0.85), off=st.integers(0, 12))
def test_no_face_is_read_across_a_boundary_at_or_beyond_the_shorts_ends(at_end, xa, xb, off):
    """A piece boundary on or just outside the Short's first or last frame: the samples on its far side (the
    other shot) never reach a frame of the Short, by interpolation or by a hold."""
    n, w = 90, 0.08
    edge = n + off if at_end else -off  # the boundary, in Short frames
    inside = (lambda t: t * FPS < edge) if at_end else (lambda t: t * FPS >= edge)
    samples = [{"t": k / 10 - 1.0, "box": [xa if inside(k / 10 - 1.0) else xb, 0.3, w, 0.14]} for k in range(31)]
    left, _ = face_frames(samples, n, FPS, SRC_W, cuts=[edge])
    seen = left[~np.isnan(left)] / SRC_W
    assert seen.size and np.allclose(seen, xa), (edge, sorted(set(np.round(seen, 3))))


def test_a_face_that_fits_holds_across_the_cut():
    n = 200
    samples = [{"t": k / 5, "box": [0.40 if k < 20 else 0.42, 0.3, 0.08, 0.14]} for k in range(int(n / FPS * 5) + 1)]
    p = crop_path(n, FPS, SRC_W, SRC_H, samples, bounds=[0], cuts=[120])
    assert p.moves == [] and len(set(p.x.tolist())) == 1


def test_no_face_starts_on_the_safe_width_aim():
    p = crop_path(90, FPS, SRC_W, SRC_H, [], bounds=[0], centre=0.47)
    cw, _ = p.crop
    assert set(p.x.tolist()) == {round(SRC_W / 2 - cw * 0.47)}


def test_tall_source_crops_on_the_face_vertically():
    from rushes.shorts_reframe import crop_y

    w, h = crop_size(1080, 2400)  # a phone frame taller than 9:16
    assert (w, h) == (1080, 1920)
    face = [{"t": 0, "box": [0.4, 0.05, 0.2, 0.1]}, {"t": 1, "box": [0.4, 0.06, 0.2, 0.1]}]
    y = crop_y(face, 2400, h)
    assert 0 <= y <= 2400 - h
    assert y <= 0.05 * 2400 and y + h >= 0.16 * 2400  # the whole face inside
    assert crop_y([], 2400, h) == (2400 - h) // 2
    assert crop_y(face, 1080, 1080) == 0  # landscape: full height, nothing to choose


def test_sendcmd_lines_reproduce_the_path():
    x = np.array([10, 10, 12, 14, 14, 20])
    text = sendcmd_lines(x, 30.0, "crop@rf")
    rows = [r.strip().rstrip(";").split() for r in text.strip().splitlines()]
    assert rows[0][1:] == ["crop@rf", "x", "10"]
    times = [float(r[0]) for r in rows]
    frames = [math.ceil(t * 30.0) for t in times]
    assert frames == [0, 2, 3, 5]
    assert [int(r[3]) for r in rows] == [10, 12, 14, 20]


# ---- layout: safe zones, re-placed overlays, the caption band ----------------------------------------------------------

from rushes.shorts_layout import caption_band, layout_gates, place_overlays, safe_box  # noqa: E402

PLATS = [
    {"aspect": "9:16", "safe_bottom_px": 420, "safe_right_px": 120, "safe_top_px": 150},
    {"aspect": "9:16", "safe_bottom_px": 300, "safe_right_px": 140},
    {"aspect": "16:9"},
]


def test_safe_box_takes_the_strictest_vertical_platform():
    x0, y0, x1, y1 = safe_box(1080, 1920, PLATS, margin=0.05)
    assert (x0, y0) == (54, 150)
    assert x1 == 1080 - 140 and y1 == 1920 - 420
    assert 0.20 <= 420 / 1920 <= 0.25  # the bottom zone is in the 20-25 % band


def test_caption_band_sits_above_the_bottom_zone_and_left_of_the_right_zone():
    sb = safe_box(1080, 1920, PLATS)
    band = caption_band(sb, 1080, 1920, size=0.045, lines=2)
    assert band["baseline"] * 1920 <= sb[3]
    assert band["top"] >= sb[1]
    assert band["cx"] - band["max_w"] / 2 >= sb[0] and band["cx"] + band["max_w"] / 2 <= sb[2]


boxes = st.tuples(st.floats(0, 0.9), st.floats(0, 0.9), st.floats(0.05, 1.0), st.floats(0.05, 1.0)).map(
    lambda b: (b[0], b[1], min(b[2], 1 - b[0]), min(b[3], 1 - b[1]))
)
W, H = 1080, 1920
MASTER = (1920, 1080)


def _ov(i, kind, box, t0=0.0, t1=5.0, text_px=None, z=20):
    o = {"id": i, "kind": kind, "out0": t0, "out1": t1, "z": z, "box": dict(zip("xywh", box, strict=True))}
    if text_px is not None:
        o["text_px"] = text_px
    return o


def _layout(src, avoid, plats=PLATS):
    sb = safe_box(W, H, plats)
    band = caption_band(sb, W, H, size=0.045, lines=2)
    return sb, band["top"], place_overlays(src, MASTER, W, H, sb, band["top"], avoid=avoid)


def test_text_cards_sharing_an_insert_take_different_corners_or_are_left_out():
    full, low = (0.0, 0.0, 1.0, 1.0), (0.0, 0.5, 0.25, 0.5)
    src = [_ov("a", "broll", full, z=5), _ov("b", "broll", full, z=5)]
    src += [_ov(f"t{n}", "graphic", low, text_px=30.0) for n in range(3)]
    sb, band_top, placed = _layout(src, None)
    cards = [p for p in placed if p["id"].startswith("t")]
    assert len({p["px"][1] for p in cards if p["px"]}) == len([p for p in cards if p["px"]])
    assert all(p["px"] or p["skipped"] for p in cards) and cards[0]["px"]
    gates, info = layout_gates(placed, sb, band_top, None)
    assert all(gates.values()), info


@settings(max_examples=400, deadline=None)
@given(
    ovs=st.lists(
        st.tuples(boxes, st.sampled_from(["camera", "graphic", "text", "insert"]), st.floats(0, 20), st.floats(0.5, 10)),
        min_size=1,
        max_size=4,
    ),
    avoid=st.none() | st.tuples(st.integers(0, 1500), st.integers(60, 600)).map(lambda a: (a[0], a[0] + a[1])),
)
@example(  # two texts that ask for the same place over a full-frame camera (#643): one place holds one text
    ovs=[((0.0, 0.0, 1.0, 1.0), "camera", 0.0, 1.0)] * 2 + [((0.0, 0.0, 0.25, 0.5), "text", 0.0, 1.0)] * 2, avoid=None
)
def test_laid_out_overlays_pass_the_layout_gates_and_the_text_floor(ovs, avoid):
    src = []
    for i, (b, k, t, d) in enumerate(ovs):
        box = (0, 0, 1, 1) if k == "insert" else b
        src.append(
            _ov(
                f"o{i}",
                "broll" if k == "insert" else ("graphic" if k == "text" else k),
                box,
                t,
                t + d,
                text_px=30.0 if k == "text" else None,
                z=5 if k == "insert" else 20,
            )
        )
    sb, band_top, placed = _layout(src, avoid)
    assert [p["id"] for p in placed] == [o["id"] for o in src]
    for p in placed:
        assert (p["px"] is None) == bool(p.get("skipped"))
        if p["px"] is None:
            continue
        x, y, w, h = p["px"]
        assert w >= 2 and h >= 2 and w % 2 == 0 and h % 2 == 0 and x % 2 == 0 and y % 2 == 0
        if p.get("text_px"):
            assert p["short_text_px"] >= 30.0 * W / 1080 - 1e-6  # never below the floor
        if p["kind"] == "camera":
            assert avoid is None  # the presenter cut-out is dropped whenever the presenter is on screen
    gates, info = layout_gates(placed, sb, band_top, avoid)
    assert all(gates.values()), info


def test_a_full_screen_insert_fills_the_width_of_its_zone_clear_of_the_face():
    face = (150, 740)
    src = [_ov("map", "broll", (0, 0, 1, 1), z=5)]
    sb, band_top, (p,) = _layout(src, face)
    x, y, w, h = p["px"]
    assert y >= face[1]  # below the face, never over it
    assert y + h <= band_top  # and above the captions
    assert w / h == pytest.approx(16 / 9, abs=0.02)  # the whole picture, not cropped
    assert w >= 0.8 * W  # large enough to read, not a box on the chest
    assert abs(x + w / 2 - W / 2) <= 2  # centred across the frame


def test_a_number_card_keeps_its_text_size_with_and_without_an_insert():
    """The same card laid out twice: alone (its own band) and over a full-screen insert (no room beside it)."""
    face = (150, 740)
    card = _ov("n", "graphic", (0.66, 0.06, 0.3, 0.24), text_px=30.0)
    floor = 30.0 * W / 1080
    sb, band_top, (alone,) = _layout([card], face)
    assert alone["px"] is not None and alone["short_text_px"] >= floor
    assert alone["px"][2] >= 0.3 * 1920 * W / 1920  # not the 90 px label the wide layout shrank it to
    insert = _ov("map", "broll", (0, 0, 1, 1), z=5)
    sb, band_top, (m, n) = _layout([insert, card], face)
    assert n["px"] is not None and n["short_text_px"] >= floor
    assert n["host"] == "map"  # no room beside the insert: it sits in the insert's corner
    mx, my, mw, mh = m["px"]
    x, y, w, h = n["px"]
    assert mx <= x and my <= y and x + w <= mx + mw and y + h <= my + mh
    gates, info = layout_gates([m, n], sb, band_top, face)
    assert all(gates.values()), info


def test_a_card_that_cannot_stay_readable_is_left_out_not_shrunk():
    wide = _ov("w", "graphic", (0.0, 0.5, 1.0, 0.2), text_px=30.0)  # as wide as the master: 1920 px of card, 906 px of room
    _, _, (p,) = _layout([wide], None)
    assert p["px"] is None and "readable" in p["skipped"]
    crowded = _ov("c", "graphic", (0.04, 0.5, 0.46, 0.28), text_px=30.0)
    _, _, (p,) = _layout([crowded], (150, 1240))  # the face leaves less than the card needs anywhere
    assert p["px"] is None


def test_the_presenter_cutout_is_dropped_when_the_presenter_is_on_screen():
    cam = _ov("cam", "camera", (0.72, 0.53, 0.28, 0.47))
    _, _, (p,) = _layout([cam], (150, 740))
    assert p["px"] is None and "presenter" in p["skipped"]
    _, _, (q,) = _layout([cam], None)  # no face track: kept, like any small overlay
    assert q["px"] is not None


def test_layout_gates_flag_an_overlay_on_the_face_over_the_captions_or_overlapping():
    sb = safe_box(W, H, PLATS)
    a = {"id": "a", "out0": 0, "out1": 5, "px": (54, 600, 400, 200)}
    b = {"id": "b", "out0": 1, "out1": 4, "px": (200, 700, 400, 200)}
    g, info = layout_gates([a, b], sb, 1258, (100, 650))
    assert not g["overlay_face"] and not g["overlay_overlap"] and g["overlay_captions"]
    c = {"id": "c", "out0": 0, "out1": 5, "px": (54, 1200, 400, 200)}
    g, _ = layout_gates([c], sb, 1258, None)
    assert not g["overlay_captions"]


def test_overlay_text_gate_holds_short_cards_to_the_floor_at_the_shorts_width():
    from rushes.stages.qa import overlay_text_gate

    cards = [{"id": "ok", "kind": "graphic", "text_px": 30.0}, {"id": "small", "kind": "graphic", "text_px": 12.0}]
    g, info = overlay_text_gate(cards, W, 30.0)  # the floor is stated at 1080 lines, a Short is held at 1080 of width
    assert g == {"overlay_text_size": False}
    assert [s["id"] for s in info["overlay_text"]["small"]] == ["small"]


# ---- audio: renormalised to the Short's target through the chain's gain solver ------------------------------------------


@pytest.mark.parametrize("channels", [1, 2])
def test_short_audio_hits_target_loudness_and_true_peak(tmp_path, channels):
    import soundfile as sf

    from rushes.audio.dsp import integrated_loudness, true_peak_db
    from rushes.stages.shorts import short_audio

    sr = 48000
    rng = np.random.default_rng(3)
    t = np.arange(sr * 40) / sr
    bursts = (np.sin(2 * np.pi * 0.7 * t) > -0.2).astype(np.float32)  # speech-like on/off
    x = rng.standard_normal(len(t)).astype(np.float32) * 0.05 * bursts
    x[sr * 12 : sr * 12 + 40] = 0.9  # a transient that would clip after the gain
    if channels == 2:
        x = np.stack([x, x * 0.8], 1)
    mix = tmp_path / "mix.wav"
    sf.write(mix, x, sr, subtype="FLOAT")
    dst = tmp_path / "short.wav"
    rep = short_audio(mix, 5.0, 35.0, dst, target=-14.0, tp=-1.0)
    y, sr2 = sf.read(dst, dtype="float32")
    assert sr2 == sr and abs(len(y) / sr - 30.0) < 1e-3
    assert (y.ndim == 2) == (channels == 2)
    lufs, tp = integrated_loudness(y, sr), true_peak_db(y, sr)
    assert abs(lufs - -14.0) <= 0.5, lufs
    assert tp <= -1.0 + 1e-6, tp
    assert rep["lufs"] == pytest.approx(lufs, abs=0.05) and rep["true_peak"] == pytest.approx(tp, abs=0.05)
    assert rep["gain_db"] > 0  # it was quieter than the target


# ---- the render: a synthetic take with a moving face, a camera card and a graphic ---------------------------------------

import json  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

from .conftest import has_ffmpeg  # noqa: E402

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
MW, MH, SW, SH = 960, 540, 540, 960  # master, Short
BG = 0x30
FACE = 76  # px square, white, moving right 20 px/s from x = 240


def _ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def _face_x(t: float) -> float:
    return 240 + 20 * t


def _png(path: Path, rgb: tuple[int, int, int]) -> Path:
    _ff("-f", "lavfi", "-i", f"color=c=0x{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}:s=64x64:d=0.1", "-frames:v", 1, path)
    return path


SENTS = [
    (0, 0.6, 2.9, "I built a small robot."),
    (1, 3.0, 5.9, "The arm moves on its own."),
    (2, 6.6, 8.9, "The camera follows my face."),
    (3, 9.0, 11.4, "It works every time."),
]


def _take_ctx(tmp_path: Path, fit: str = "reframe"):
    import soundfile as sf

    from rushes import overlays as O
    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.captions import output_words
    from rushes.stages.cut import timeline

    take = tmp_path / "take"
    take.mkdir()
    _ff(
        *("-f", "lavfi", "-i", f"color=c=0x{BG:02x}{BG:02x}{BG:02x}:s={MW}x{MH}:r=30:d=12"),
        *("-f", "lavfi", "-i", f"color=c=white:s={FACE}x{FACE}:r=30:d=12"),
        *("-filter_complex", "[0][1]overlay=x='240+20*t':y=200:eval=frame,format=yuv420p[v]", "-map", "[v]"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-r", "30"),
        take / "take.mp4",
    )
    over = [
        "shorts.count=1",
        "shorts.min_s=8",
        "shorts.max_s=11",
        f"shorts.width={SW}",
        f"shorts.height={SH}",
        f"shorts.fit={fit}",
        f"render.width={MW}",
        f"render.height={MH}",
    ]
    prof = load("talking-head", hardware="cpu", overrides=over)
    prof.values.update({"camoverlay.enabled": True, "graphics.enabled": True, "chapters.strip": True})
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=prof)
    ing = {"main": str(take / "take.mp4"), "cam": None, "duration": 12.0, "fps": 30.0, "offsets": {}, "warnings": []}
    ing |= {"width": MW, "height": MH, "codec": "h264", "rotation": 0, "audio_streams": 0, "audio_file": None}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    pieces = [{"src0": 0.5, "src1": 6.0, "sids": [0, 1]}, {"src0": 6.5, "src1": 11.5, "sids": [2, 3]}]
    runtime = timeline(pieces, 30.0)
    edl = {"engine": "words", "fps": 30.0, "out_fps": 30.0, "source": ing["main"], "pieces": pieces, "runtime": runtime}
    edl |= {"source_duration": 12.0, "cut_sentences": [], "kept_sentences": [0, 1, 2, 3], "chapters": [], "reject": []}
    edl["warnings"] = []
    write_artifact(ctx.w("edl.json"), "edl", edl)
    plan = {"layout": "single", "fit": "crop", "pre": [], "width": MW, "height": MH, "pip": None, "plugins_skipped": []}
    write_artifact(ctx.w("picture.json"), "picture", plan)
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": i, "t0": a, "t1": b, "text": t} for i, a, b, t in SENTS])

    source = []
    for _i, a, b, text in SENTS:
        ws = text.split()
        d = (b - a) / len(ws)
        source += [{"t0": round(a + k * d, 3), "t1": round(a + (k + 1) * d - 0.02, 3), "w": w} for k, w in enumerate(ws)]
    write_artifact(ctx.w("words.json"), "words", source)
    write_artifact(ctx.w("words_out.json"), "words_out", output_words(source, pieces))
    faces = [{"t": k / 5, "box": [_face_x(k / 5) / MW, 200 / MH, FACE / MW, FACE / MH], "score": 0.9} for k in range(60)]
    for s in faces:
        s |= {"yaw": 0.0, "pitch": 0.0, "frontal": True, "n": 1}
    rush = {"rush": "take.mp4", "offset": 0.0, "samples": 60, "face_engine": "fake", "face_reason": None, "faces": faces}
    rush |= {"face_stats": {"found": 1.0, "present": 1.0, "median_box": faces[30]["box"]}, "frontal": {"share": 1.0}}
    rush |= {"activity": [], "scenes": []}
    write_artifact(ctx.w("analysis.json"), "analysis", {"fps": 5.0, "width": 960, "rushes": {"main": rush}})
    sr = 48000
    rng = np.random.default_rng(1)
    x = (rng.standard_normal((round(runtime * sr), 2)) * 0.02).astype(np.float32)
    sf.write(ctx.w("mix.wav"), x, sr, subtype="FLOAT")
    ctx.stage = "camoverlay"
    O.register(ctx, "cam-0001", "camera", 1.0, 9.0, (0.72, 0.64, 0.25, 0.3), _png(tmp_path / "cam.png", (230, 20, 20)), 10)
    ctx.stage = "graphics"
    O.register(ctx, "g-0001", "graphic", 2.0, 6.0, (0.05, 0.74, 0.4, 0.12), _png(tmp_path / "g.png", (20, 210, 20)), 20)
    ctx.stage = "chapterstrip"
    O.register(
        ctx,
        "chapter-strip-0001",
        "chapter-strip",
        3.0,
        8.0,
        (0.04, 0.04, 0.3, 0.08),
        _png(tmp_path / "strip.png", (80, 80, 80)),
        25,
    )
    ctx.stage = "shorts"
    return ctx


def _run_shorts(ctx) -> dict:
    from rushes.artifacts import read_artifact
    from rushes.pipeline import load_stages

    load_stages()["shorts"].fn(ctx)
    return read_artifact(ctx.o("shorts.json"), "shorts")


def test_short_caption_modes_turn_off_or_shift_selected_emphasis(ctx_factory):
    from rushes.artifacts import write_artifact
    from rushes.stages.shorts import short_caption_subs

    ctx = ctx_factory(**{"captions.mode": "off"})
    cfg = {
        "captions": {
            "mode": "off",
            "size": 0.05,
            "position": 0.72,
            "emphasis_position": 0.72,
            "emphasis_build": False,
        },
        "brand": {"accent_color": "#12AB34", "text_color": "#FFFFFF"},
    }
    assert list(short_caption_subs(ctx, 10.0, 20.0, cfg, 540, 960, [], 10.0)) == []

    ctx.profile.values["captions.mode"] = "emphasis"
    cfg["captions"]["mode"] = "emphasis"
    write_artifact(
        ctx.w("captions.json"),
        "captions",
        {
            "mode": "emphasis",
            "chunks": 2,
            "lint": [],
            "cues": [
                {
                    "t0": 12.0,
                    "t1": 13.5,
                    "text": "42 CUSTOMERS",
                    "words": [[12.0, 12.3, "42"], [12.4, 12.8, "customers"]],
                    "accent_i": 0,
                    "w0": 0,
                    "w1": 1,
                },
                {
                    "t0": 25.0,
                    "t1": 26.0,
                    "text": "OUTSIDE SHORT",
                    "words": [[25.0, 25.3, "outside"], [25.4, 25.8, "short"]],
                    "accent_i": 1,
                    "w0": 2,
                    "w1": 3,
                },
            ],
        },
    )
    [event] = list(short_caption_subs(ctx, 10.0, 20.0, cfg, 540, 960, [], 10.0))
    assert event.start == 2000 and event.end == 3500
    assert "42" in event.text and "CUSTOMERS" in event.text and "OUTSIDE" not in event.text


def _add_after_hook_sting(ctx, tmp_path: Path) -> tuple[float, float]:
    import soundfile as sf

    from rushes.artifacts import read_artifact, write_artifact

    intro = tmp_path / "sting.mp4"
    _ff(
        *("-f", "lavfi", "-i", f"color=c=red:s={MW}x{MH}:r=30:d=1.5"),
        *("-f", "lavfi", "-i", "sine=f=880:sample_rate=48000:d=1.5"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest"),
        intro,
    )
    ctx.profile.values.update({"render.intro": str(intro), "shorts.min_s": 10.0, "shorts.max_s": 13.0})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"][1].update({"out0": 7.0, "out1": 12.0, "f0": 210, "f1": 360})
    edl.update(
        {
            "runtime": 12.0,
            "intro": {
                "place": "after_hook",
                "requested": "after_hook",
                "fallback": False,
                "at_frame": 165,
                "at": 5.5,
                "at_take": 6.0,
                "frames": 45,
                "duration": 1.5,
                "reason": "test sting",
            },
        }
    )
    write_artifact(ctx.w("edl.json"), "edl", edl)
    sr = 48000
    t = np.arange(12 * sr) / sr
    mix = (0.03 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    gap = (t >= 5.5) & (t < 7.0)
    mix[gap] = 0.08 * np.sin(2 * np.pi * 880 * t[gap])
    sf.write(ctx.w("mix.wav"), np.column_stack((mix, mix)), sr, subtype="FLOAT")
    return 5.5, 7.0


def _frames(path: Path, w: int, h: int, fmt: str = "rgb24") -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", fmt, "-"], capture_output=True, check=True
    ).stdout
    c = 3 if fmt == "rgb24" else 1
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, c)


def _gray(frames: np.ndarray) -> np.ndarray:
    """The mean of each pixel's colours, in 4 bytes: whole videos as 8-byte numbers took 7 GB a test."""
    return frames.mean(-1, dtype=np.float32)


@ffmpeg_only
def test_reframed_short_from_the_master(tmp_path):
    from rushes.audio.dsp import integrated_loudness, true_peak_db
    from rushes.media import count_frames, probe, video_stream
    from rushes.shorts_layout import safe_box

    ctx = _take_ctx(tmp_path)
    items = _run_shorts(ctx)
    assert len(items) == 1
    it = items[0]
    assert it["from"] == 0 and it["to"] == 3 and it["fit"] == "reframe"
    dst = Path(it["file"])
    vs = video_stream(probe(dst))
    assert (vs["width"], vs["height"]) == (SW, SH)
    assert count_frames(dst) == it["frames"] == round(10.5 * 30)  # frame-exact: the whole window, cut included
    # review ids: the Short and every crop group
    assert it["id"].startswith("short:") and all(g["id"].startswith("crop:") for g in it["crop"]["groups"])
    assert it["crop"]["faces"] > 0 and it["crop"]["size"] == [304, 540]
    # loudness of the delivered file
    wav = tmp_path / "a.wav"
    _ff("-i", dst, "-vn", "-c:a", "pcm_f32le", wav)
    import soundfile as sf

    y, sr = sf.read(wav, dtype="float32")
    assert abs(integrated_loudness(y, sr) - -14.0) <= 0.5
    assert true_peak_db(y, sr) <= -1.0 + 0.1  # the AAC encode may move a peak by a hair
    assert abs(it["audio"]["lufs"] - -14.0) <= 0.5 and it["audio"]["true_peak"] <= -1.0
    fr = _frames(dst, SW, SH)
    gray = _gray(fr)
    sb = safe_box(SW, SH, [{"aspect": "9:16", "safe_bottom_px": 420, "safe_right_px": 120, "safe_top_px": 150}])
    band_top = it["captions"]["top"]
    # the face: whole (never cut by the crop's edges) on every frame, above the overlays and captions
    fy0, fy1 = round(200 * SH / MH), round((200 + FACE) * SH / MH)
    for k, g in enumerate(gray):
        face = g[fy0 + 4 : fy1 - 4] > 200
        cols = np.flatnonzero(face.any(0))
        assert cols.size, k
        assert cols[0] > 0 and cols[-1] < SW - 1, (k, cols[0], cols[-1])
    # the graphic (green) is present where it was re-placed, while it shows; the camera card (red) is left out: the
    # presenter is the Short's own picture
    ov = {o["id"]: o for o in it["overlays"]}
    assert set(ov) == {"g-0001"}
    assert [(o["id"], "presenter" in o["reason"]) for o in it["overlays_skipped"]] == [("cam-0001", True)]
    assert (fr[round(4.0 * 30)].astype(int) == np.array((230, 20, 20))).all(2).sum() == 0  # no red card anywhere
    for oid, t, want in (("g-0001", 3.5, (20, 210, 20)),):
        x, y, w, h = ov[oid]["px"]
        f = round(t * 30)
        patch = fr[f, y + h // 4 : y + 3 * h // 4, x + w // 4 : x + 3 * w // 4].reshape(-1, 3).mean(0)
        assert np.abs(patch - np.array(want)).max() < 30, (oid, patch)
        assert x >= sb[0] and y >= sb[1] and x + w <= sb[2] and y + h <= sb[3]
    # the safe zones hold nothing but the picture (the flat background there)
    for f in range(0, len(fr), 15):
        for zone in (fr[f, sb[3] :, :], fr[f, : sb[1], :]):  # top and bottom: only the flat background
            assert np.abs(zone.astype(int) - BG).max() <= 12, f
        right = fr[f, :, sb[2] :].astype(int)  # the face may pass under the buttons; no overlay colour may
        assert (right.max(2) - right.min(2)).max() <= 40, f
    # Sample "built" at 0.6 s. The frame at 1 s falls in the gap before "a small robot."
    assert (gray[round(0.6 * 30), band_top : sb[3]] > 200).sum() > 50
    # and never inside the right-hand zone
    assert (gray[:, band_top : sb[3], sb[2] :] > 200).sum() == 0


@ffmpeg_only
def test_blur_fit_still_renders(tmp_path):
    from rushes.media import count_frames, probe, video_stream

    ctx = _take_ctx(tmp_path, fit="blur")
    it = _run_shorts(ctx)[0]
    dst = Path(it["file"])
    vs = video_stream(probe(dst))
    assert (vs["width"], vs["height"]) == (SW, SH) and it["fit"] == "blur"
    assert count_frames(dst) == it["frames"]
    assert abs(it["audio"]["lufs"] - -14.0) <= 0.5
    assert json.loads(json.dumps(it))["id"].startswith("short:")


@ffmpeg_only
@pytest.mark.parametrize("fit", ["reframe", "blur"])
def test_short_crossing_after_hook_sting_has_its_picture_audio_and_caption_gap(tmp_path, fit):
    import pysubs2
    import soundfile as sf

    ctx = _take_ctx(tmp_path, fit=fit)
    a, b = _add_after_hook_sting(ctx, tmp_path)
    item = _run_shorts(ctx)[0]
    assert item["frames"] == 360

    frame = _frames(Path(item["file"]), SW, SH)[round((a + 0.5) * 30)]
    centre = frame[SH // 2 - 100 : SH // 2 + 100, SW // 2 - 100 : SW // 2 + 100]
    assert centre[..., 0].mean() > 180
    assert centre[..., 0].mean() > centre[..., 1].mean() * 2

    wav = tmp_path / f"{fit}.wav"
    _ff("-i", item["file"], "-vn", "-c:a", "pcm_f32le", wav)
    audio, sr = sf.read(wav, dtype="float32", always_2d=True)
    mid = audio[round((a + 0.2) * sr) : round((b - 0.2) * sr), 0]
    peak = np.fft.rfftfreq(len(mid), 1 / sr)[np.argmax(np.abs(np.fft.rfft(mid)))]
    assert peak == pytest.approx(880, abs=3)

    subs = pysubs2.load(str(ctx.w("short1.ass")))
    post = [ev for ev in subs.events if "camera" in ev.plaintext.lower()]
    assert post and min(ev.start for ev in post) >= round(b * 1000)


@ffmpeg_only
@pytest.mark.parametrize("fit", ["blur", "crop", "pad"])
def test_fit_short_remaps_post_sting_redaction_to_collapsed_aroll(tmp_path, monkeypatch, fit):
    from rushes.artifacts import write_artifact
    from rushes.stages import shorts as shorts_mod

    ctx = _take_ctx(tmp_path, fit=fit)
    _add_after_hook_sting(ctx, tmp_path)
    write_artifact(
        ctx.w("redact.json"),
        "redact",
        {"boxes": [{"rush": "main", "t0": 7.5, "t1": 8.5, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}]},
    )
    captured = {}

    def fake_encode(_ctx, graph, _inputs, _aud, _fps, _frames, _dst, _colour):
        captured["graph"] = graph
        return "fake"

    monkeypatch.setattr(shorts_mod, "encode", fake_encode)
    monkeypatch.setattr(shorts_mod, "_check", lambda *_args: None)
    shorts_mod.render_fit(ctx, 1, 0.0, 12.0, ctx.w("mix.wav"))

    assert "between(n,180,209)" in captured["graph"]
    assert "between(n,225,254)" not in captured["graph"]


# ---- review: every Short and crop hold has a stable id, listed in the review pack ---------------------------------------


@ffmpeg_only
def test_short_and_crop_ids_are_stable_and_in_the_review_pack(tmp_path):
    from rushes.review_pack import build

    ctx = _take_ctx(tmp_path)
    a = _run_shorts(ctx)[0]
    b = _run_shorts(ctx)[0]  # a re-run names the same decisions
    assert a["id"] == b["id"] and [g["id"] for g in a["crop"]["groups"]] == [g["id"] for g in b["crop"]["groups"]]
    assert len({g["id"] for g in a["crop"]["groups"]}) == len(a["crop"]["groups"])
    pk = build(ctx.outdir)
    assert [e["id"] for e in pk["shorts"]] == [a["id"]]
    e = pk["shorts"][0]
    assert e["fit"] == "reframe" and [g["id"] for g in e["crop"]] == [g["id"] for g in a["crop"]["groups"]]
    assert "out/shorts.json" in pk["inputs"]
    md = Path(pk["summary"]).read_text()
    assert a["id"] in md and a["crop"]["groups"][0]["id"] in md


def test_short_id_anchors_on_take_time_not_output_time():
    from rushes.stages.shorts import _ids

    sents = {0: {"id": 0, "t0": 12.5, "t1": 14.0, "text": "x"}}
    w1 = {"from": 0, "to": 3, "t0": 4.0, "t1": 30.0}
    w2 = dict(w1, t0=9.0, t1=35.0)  # the same sentences later in the output (an earlier cut changed)
    assert _ids(w1, sents, None, "reframe")["id"] == _ids(w2, sents, None, "reframe")["id"]


# ---- camera moves (MV1): the Short crops the pre-move base, so a punch-in is never applied twice -----------------------


def _punch_in_moves(n: int) -> dict:
    """A work/moves.json (rushes.moves/1) with a 1.10 punch-in off the face, as the moves stage writes it."""
    m = {
        "id": "move:0123456789",
        "kind": "punch-in",
        "out0": 2.0,
        "out1": 7.0,
        "f0": 60,
        "f1": 210,
        "scale0": 1.10,
        "scale1": 1.10,
        "centre": [[0.75, 0.5], [0.75, 0.5]],
        "ease": "hold",
        "reason": "test: punch-in away from the face",
    }
    doc = {"schema": "rushes.moves/1", "style": "subtle", "over_headroom": "cap", "max_upscale": 1.0, "headroom": 1.0}
    return doc | {"fps": 30.0, "frames": n, "moves": [m], "cuts": [], "warnings": []}


@ffmpeg_only
def test_punched_in_master_short_keeps_the_face_and_never_moves_twice(tmp_path):
    """The master carries a 1.10 punch-in (work/moves.json). The Short is cut from the base picture before the move,
    where the analyze face track is true, so it is frame-identical to the Short without the move and the face stays
    whole inside the crop on every frame."""
    ctx = _take_ctx(tmp_path)
    a = _run_shorts(ctx)[0]
    plain = _frames(Path(a["file"]), SW, SH).copy()
    ctx.w("moves.json").write_text(json.dumps(_punch_in_moves(round(10.5 * 30))))
    from rushes.stages.render import load_moves

    assert load_moves(ctx), "the master's renderer reads this punch-in (MV1): the Short must not"
    b = _run_shorts(ctx)[0]
    moved = _frames(Path(b["file"]), SW, SH)
    assert b["frames"] == a["frames"] and b["crop"]["groups"] == a["crop"]["groups"]
    assert np.array_equal(plain, moved)  # no second move: the Short never reads the master's transform
    fy0, fy1 = round(200 * SH / MH), round((200 + FACE) * SH / MH)
    for k, g in enumerate(_gray(moved)):
        cols = np.flatnonzero((g[fy0 + 4 : fy1 - 4] > 200).any(0))
        assert cols.size and cols[0] > 0 and cols[-1] < SW - 1, k


# ---- the mezzanine: qa keeps it for a reframed Short, the Short removes it, a missing one falls back loudly ------------

MZ = (0x80, 0x30, 0x80)  # the "retouched" background the mezzanine writer leaves (magenta), vs the source's grey


def _qa_verdict(ctx, passed: bool) -> None:
    from rushes.artifacts import write_artifact

    write_artifact(ctx.o("qa.json"), "qa", {"pass": passed, "gates": {"frames": passed}, "failed": [] if passed else ["frames"]})


def _write_mezzanine(ctx) -> None:
    from rushes import mezzanine
    from rushes.artifacts import read_artifact, write_artifact

    edl = read_artifact(ctx.w("edl.json"), "edl")
    d = ctx.w(mezzanine.DIR)
    d.mkdir(parents=True, exist_ok=True)
    pieces = {}
    for k, p in enumerate(edl["pieces"]):
        n = int(p["f1"]) - int(p["f0"])
        name = mezzanine.piece_name(k)
        _ff(
            *("-f", "lavfi", "-i", f"color=c=0x{MZ[0]:02x}{MZ[1]:02x}{MZ[2]:02x}:s={MW}x{MH}:r=30"),
            *("-f", "lavfi", "-i", f"color=c=white:s={FACE}x{FACE}:r=30"),
            *("-filter_complex", f"[0][1]overlay=x='240+20*(t+{p['src0']})':y=200:eval=frame,format=yuv420p[v]"),
            *("-map", "[v]", "-frames:v", n, "-c:v", "ffv1", d / f"{name}.mkv"),
        )
        pieces[name] = {"file": f"{name}.mkv", "frames": n}
    write_artifact(ctx.w(mezzanine.MANIFEST), "mezz", {"writer": "skin", "rate": "30/1", "pieces": pieces})


@ffmpeg_only
def test_reframe_reads_the_mezzanine_and_falls_back_when_it_is_gone(tmp_path):
    from rushes import mezzanine
    from rushes.mezzanine import shorts_need_mezzanine
    from rushes.stages.qa import cleanup_after_pass

    ctx = _take_ctx(tmp_path)
    ctx.profile.values["skin.enabled"] = True
    _write_mezzanine(ctx)
    assert not ctx.o("qa.json").exists()  # built beside the render: no verdict on the master yet (#384)
    assert shorts_need_mezzanine(ctx)
    it = _run_shorts(ctx)[0]
    assert it["mezzanine_writer"] == "skin" and "mezzanine_fallback" not in it
    fr = _frames(Path(it["file"]), SW, SH)
    corner = fr[60, 100:140, 40:80].reshape(-1, 3).mean(0)  # background above the face, left of it
    assert np.abs(corner - np.array(MZ)).max() < 20, corner  # the writer's picture, not the source
    assert (ctx.w(mezzanine.DIR) / "0000.mkv").exists()  # the Short never removes it: the runner does
    _qa_verdict(ctx, True)
    cleanup_after_pass(ctx)  # what qa does after a passed master: the mezzanine stays
    assert (ctx.w(mezzanine.DIR) / "0000.mkv").exists()
    assert mezzanine.release_after_run(ctx, {"qa": "done", "shorts": "done"}, True)  # the end of the run
    assert not ctx.w(mezzanine.DIR).exists()
    b = _run_shorts(ctx)[0]  # gone (and not in the range cache): the source pieces, with the reason
    assert "missing" in b["mezzanine_fallback"] and "skin" in b["mezzanine_fallback"]
    corner = _frames(Path(b["file"]), SW, SH)[60, 100:140, 40:80].reshape(-1, 3).mean(0)
    assert np.abs(corner - BG).max() < 12, corner


@ffmpeg_only
def test_a_held_last_picture_is_a_warning_event(tmp_path, monkeypatch):
    """What `rushes.render.compose` has to say about a recording reaches the run's events from a Short too."""
    from rushes.stages import shorts

    ctx, seen, real = _take_ctx(tmp_path), [], shorts.compose_window
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **k: seen.append((kind, message)))
    monkeypatch.setattr(shorts, "compose_window", lambda w, S, *a, **k: (S.warn("held"), real(w, S, *a, **k)))
    _run_shorts(ctx)
    assert ("warning", "held") in seen


@ffmpeg_only
def test_a_source_fallback_is_a_warning_event_and_a_review_pack_warning(tmp_path, monkeypatch):
    from rushes.review_pack import build

    ctx = _take_ctx(tmp_path)
    ctx.profile.values["skin.enabled"] = True  # a writer, but no mezzanine anywhere: the source fallback
    seen = []
    monkeypatch.setattr(ctx.events, "emit", lambda type_, stage, **f: seen.append({"type": type_, "stage": stage, **f}))
    monkeypatch.setattr(ctx.events, "_current", lambda stage=None: "shorts")  # inside the shorts stage of a run
    it = _run_shorts(ctx)[0]
    notes = [e for e in seen if e["type"] == "notice"]
    assert it["mezzanine_fallback"] and len(notes) == 1, seen
    assert notes[0]["kind"] == "warning" and it["mezzanine_fallback"] in notes[0]["message"] and notes[0]["fix"]
    pk = build(ctx.outdir)
    assert any(it["id"] in w and "mezzanine" in w for w in pk["warnings"]), pk["warnings"]


def test_the_runner_releases_the_mezzanine_only_when_nothing_needs_it(ctx_factory):
    """End of run (#384): the mezzanine goes once the master passed and no reframed Short of this run still needs it;
    a failed or ungated master keeps it for the re-render, and so does ``render.keep_mezzanine``."""
    from rushes import mezzanine
    from rushes.artifacts import write_artifact
    from rushes.mezzanine import shorts_need_mezzanine
    from rushes.stages.qa import cleanup_after_pass

    reframe = {"shorts.count": 1, "shorts.fit": "reframe"}
    for values, verdict, states, need, gone in (
        (reframe, True, {"shorts": "done"}, True, True),  # the Short is done: it goes
        (reframe, True, {"shorts": "failed"}, True, False),  # its re-run needs it
        (reframe, True, {}, True, False),  # --stop qa: a later --only shorts needs it
        (reframe, False, {"shorts": "done"}, True, False),  # a failed master keeps it for the re-render
        (reframe, None, {"shorts": "done"}, True, False),  # no verdict yet (a new, ungated master)
        ({**reframe, "render.keep_mezzanine": True}, True, {"shorts": "done"}, True, False),
        ({"shorts.count": 0}, True, {}, False, True),  # no Short wants it
        ({**reframe, "shorts.fit": "blur"}, True, {}, False, True),
        ({**reframe, "stages.skip": ["shorts"]}, True, {}, False, True),
        ({**reframe, "shorts.enabled": False}, True, {}, False, True),
    ):
        ctx = ctx_factory(**values)
        ctx.w(mezzanine.DIR).mkdir(parents=True, exist_ok=True)
        ctx.w("render").mkdir(parents=True, exist_ok=True)
        if verdict is not None:
            write_artifact(ctx.o("qa.json"), "qa", {"pass": verdict, "gates": {}, "failed": [] if verdict else ["frames"]})
        if verdict:
            cleanup_after_pass(ctx)  # what qa does after a passed master: the render parts go, the mezzanine stays
            assert not ctx.w("render").exists() and ctx.w(mezzanine.DIR).exists(), values
        assert shorts_need_mezzanine(ctx) == need, values
        ok = all(v == "done" for v in states.values())
        assert mezzanine.release_after_run(ctx, {"qa": "done", **states}, ok) == gone, (values, verdict, states)
        assert ctx.w(mezzanine.DIR).exists() != gone, (values, verdict, states)


def test_a_stale_passed_verdict_never_releases_the_mezzanine(ctx_factory):
    """A passed ``out/qa.json`` from an earlier run says nothing about this run's master (#406 review): a run whose
    render failed, or that stopped before qa, or that was not ok, keeps the mezzanine for the re-render."""
    from rushes import mezzanine
    from rushes.artifacts import write_artifact

    for values, states, ok in (
        ({}, {"render": "failed", "qa": "cancelled", "shorts": "done"}, False),  # the review's repro
        ({}, {"render": "done", "shorts": "done"}, True),  # --stop render / --only shorts: no qa in this run
        ({"shorts.count": 0}, {"render": "done"}, True),  # stopped before qa, no Short wanted
        ({}, {"render": "done", "qa": "failed", "shorts": "done"}, False),
        ({}, {"render": "done", "qa": "done", "shorts": "done", "package": "failed"}, False),  # the run is not ok
    ):
        ctx = ctx_factory(**{"shorts.count": 1, "shorts.fit": "reframe", **values})
        ctx.w(mezzanine.DIR).mkdir(parents=True, exist_ok=True)
        write_artifact(ctx.o("qa.json"), "qa", {"pass": True, "gates": {}, "failed": []})  # stale: an earlier run's
        assert not mezzanine.release_after_run(ctx, states, ok), (values, states, ok)
        assert ctx.w(mezzanine.DIR).is_dir(), (values, states, ok)


@ffmpeg_only
def test_fit_short_inside_hold_clones_original_donor(tmp_path, monkeypatch):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages import shorts as shorts_mod

    ctx = _take_ctx(tmp_path, fit="pad")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"][0]["hold"] = [[30, 120]]
    write_artifact(ctx.w("edl.json"), "edl", edl)
    graphs = []
    monkeypatch.setattr(shorts_mod, "encode", lambda _, graph, *args: graphs.append(graph))
    monkeypatch.setattr(shorts_mod, "_check", lambda *_: None)
    shorts_mod.render_fit(ctx, 1, 2.0, 3.0, ctx.w("mix.wav"))
    assert "trim=start_pts=44:end_pts=45,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=29" in graphs[0]


@ffmpeg_only
@pytest.mark.parametrize("mode", ["running", "off"])
def test_a_short_without_captions_asks_ffmpeg_for_no_caption_filter(mode, tmp_path, monkeypatch):
    """`captions.mode = "off"` is the way out that Rushes names for an ffmpeg without libass."""
    from rushes.stages import shorts as shorts_mod

    ctx = _take_ctx(tmp_path, fit="pad")
    ctx.profile.values["captions.mode"] = mode
    graphs = []
    monkeypatch.setattr(shorts_mod, "encode", lambda _, graph, *args: graphs.append(graph))
    monkeypatch.setattr(shorts_mod, "_check", lambda *_: None)
    shorts_mod.render_fit(ctx, 1, 0.0, 6.0, ctx.w("mix.wav"))
    assert ("ass=" in graphs[0]) == (mode == "running") and graphs[0].endswith("format=yuv420p[v]")


# ---- screen + camera takes (#385): the speaker layer is the Short's base, not a crop of the screen ---------------------

SCREEN = (20, 40, 200)  # the screen recording: flat blue, no face


def _screen_cam_ctx(tmp_path: Path):
    """The synthetic take as a screen + camera take: ``main`` is a blue screen recording, ``cam`` the face rush (its
    face track under ``rushes.cam``), laid out as a picture-in-picture in the master."""
    from rushes.artifacts import read_artifact, write_artifact

    ctx = _take_ctx(tmp_path)
    take = ctx.take
    _ff(
        *("-f", "lavfi", "-i", f"color=c=0x{SCREEN[0]:02x}{SCREEN[1]:02x}{SCREEN[2]:02x}:s={MW}x{MH}:r=30:d=12"),
        *("-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-g", "30"),
        take / "screen.mp4",
    )
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    ing |= {"main": str(take / "screen.mp4"), "cam": str(take / "take.mp4")}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    an = read_artifact(ctx.w("analysis.json"), "analysis")
    cam = an["rushes"].pop("main")
    an["rushes"] = {"cam": cam, "main": {**cam, "rush": "screen.mp4", "faces": []}}
    write_artifact(ctx.w("analysis.json"), "analysis", an)
    plan = read_artifact(ctx.w("picture.json"), "picture")
    plan |= {"layout": "pip", "pip": {"corner": "bottom-right", "size": 0.25, "margin": 0.03, "offset": 0.0}}
    write_artifact(ctx.w("picture.json"), "picture", plan)
    return ctx


@ffmpeg_only
def test_a_screen_and_camera_short_reframes_the_speaker_not_the_screen(tmp_path):
    ctx = _screen_cam_ctx(tmp_path)
    it = _run_shorts(ctx)[0]
    assert it["base"] == "cam" and "pip" not in it  # nothing is dropped: the camera is the picture
    assert it["crop"]["faces"] > 0 and it["crop"]["size"] == [304, 540]
    fr = _frames(Path(it["file"]), SW, SH)
    gray = _gray(fr)
    fy0, fy1 = round(200 * SH / MH), round((200 + FACE) * SH / MH)
    for k, g in enumerate(gray):  # the speaker's face, whole on every frame
        cols = np.flatnonzero((g[fy0 + 4 : fy1 - 4] > 200).any(0))
        assert cols.size and cols[0] > 0 and cols[-1] < SW - 1, k
    corner = fr[60, 100:140, 40:80].reshape(-1, 3).mean(0)  # the camera's background, not the blue screen
    assert np.abs(corner - BG).max() < 12, corner


@ffmpeg_only
@pytest.mark.parametrize(("rush", "hidden"), [("cam", True), ("main", False)])
def test_a_camera_short_blurs_the_cameras_redaction_boxes_not_the_screens(tmp_path, rush, hidden):
    """A redaction box belongs to one rush: with the camera as the base, the camera's box still hides what it covers,
    and a box drawn on the screen recording does not land on the speaker."""
    from rushes.artifacts import write_artifact

    ctx = _screen_cam_ctx(tmp_path)
    box = {"rush": rush, "t0": 0.0, "t1": 1000.0, "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    write_artifact(ctx.w("redact.json"), "redact", {"boxes": [box]})
    it = _run_shorts(ctx)[0]
    assert it["base"] == "cam"
    y = round((200 + FACE / 2) * SH / MH)  # a row through the face: a sharp edge unless the box blurs it
    rows = _gray(_frames(Path(it["file"]), SW, SH)[:, y])
    steps = np.abs(np.diff(rows, axis=1)).max(1)
    assert (steps.max() < 40) if hidden else (steps.min() > 80), (steps.min(), steps.max())


@ffmpeg_only
def test_shorts_base_main_keeps_the_screen_and_says_the_pip_is_dropped(tmp_path):
    ctx = _screen_cam_ctx(tmp_path)
    ctx.profile.values["shorts.base"] = "main"
    it = _run_shorts(ctx)[0]
    assert it["base"] == "main" and it["pip"]
    corner = _frames(Path(it["file"]), SW, SH)[60, 100:140, 40:80].reshape(-1, 3).mean(0)
    assert np.abs(corner - np.array(SCREEN)).max() < 20, corner


@ffmpeg_only
def test_a_camera_short_shows_skins_retouched_camera_piece(tmp_path):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.skin import piece_file

    ctx = _screen_cam_ctx(tmp_path)
    ctx.profile.values["skin.enabled"] = True
    edl = read_artifact(ctx.w("edl.json"), "edl")
    recs = {}
    for k, p in enumerate(edl["pieces"]):
        n, key = int(p["f1"]) - int(p["f0"]), f"{k:04d}"
        dst = piece_file(ctx, "cam", key)
        dst.parent.mkdir(parents=True, exist_ok=True)
        x = f"240+20*(t+{p['src0']})"
        _ff(
            *("-f", "lavfi", "-i", f"color=c=0x{MZ[0]:02x}{MZ[1]:02x}{MZ[2]:02x}:s={MW}x{MH}:r=30"),
            *("-f", "lavfi", "-i", f"color=c=white:s={FACE}x{FACE}:r=30"),
            *("-filter_complex", f"[0][1]overlay=x='{x}':y=200:eval=frame,format=yuv420p[v]"),
            *("-map", "[v]", "-frames:v", n, "-c:v", "ffv1", dst),
        )
        recs[key] = {"frames": n, "src": [0, n], "face_frames": n, "change_mean": 0.001}
        recs[key] |= {"texture": 1.0, "shimmer": 0.0, "outside_changed": 0}
    params = {"strength": 0.5, "redness": 0.7, "protect_beard": False}
    doc = {"rush": "take.mp4", "role": "cam", "reason": None, "params": params, "pieces": recs}
    write_artifact(ctx.w("skin.json"), "skin", doc)
    it = _run_shorts(ctx)[0]
    assert it["base"] == "cam"
    corner = _frames(Path(it["file"]), SW, SH)[60, 100:140, 40:80].reshape(-1, 3).mean(0)
    assert np.abs(corner - np.array(MZ)).max() < 20, corner  # skin's camera, as the camera card shows it
