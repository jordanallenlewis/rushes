"""The shared crop + scale camera renderer (rushes.render.camera): reference path, filter text, pixel accuracy."""

import shutil
import subprocess

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.render.camera import EASES, Seg, clamp_centre, ease, move_filter, rect, sample

unit = st.floats(0.0, 1.0, allow_nan=False)
scale = st.floats(1.0, 2.0, allow_nan=False)


@given(s=scale, cx=unit, cy=unit)
def test_rect_never_off_frame(s, cx, cy):
    x, y, w, h = rect(s, cx, cy)
    assert -1e-12 <= x and x + w <= 1 + 1e-12
    assert -1e-12 <= y and y + h <= 1 + 1e-12
    assert w == pytest.approx(1 / s) and h == pytest.approx(1 / s)


@given(s0=scale, s1=scale, c0=st.tuples(unit, unit), c1=st.tuples(unit, unit), n=st.integers(2, 400),
       e=st.sampled_from(EASES))  # fmt: skip
@settings(max_examples=150)
def test_sampled_path_never_off_frame_and_monotonic(s0, s1, c0, c1, n, e):
    lo = min(s0, s1)
    seg = Seg(0, n, s0, s1, clamp_centre(c0, lo), clamp_centre(c1, lo), e)
    sc, cx, cy = sample([seg], n)
    for k in range(n):
        x, y, w, h = rect(sc[k], cx[k], cy[k])
        assert x >= -1e-9 and y >= -1e-9 and x + w <= 1 + 1e-9 and y + h <= 1 + 1e-9
        # the clamped centre equals the planned one: containment holds without clamping (concavity of 0.5 - 0.5 / s)
        assert abs(cx[k] - (x + w / 2)) < 1e-9 and abs(cy[k] - (y + h / 2)) < 1e-9
    d = np.diff(sc)
    assert (d >= -1e-12).all() or (d <= 1e-12).all()  # eased scale is monotonic within a move


@given(u=unit, e=st.sampled_from(EASES))
def test_eases_stay_in_unit_range(u, e):
    assert 0.0 <= ease(e, u) <= 1.0


def test_ease_ends():
    for e in ("linear", "ease-in-out", "ease-in", "ease-out"):
        assert ease(e, 0) == 0 and ease(e, 1) == pytest.approx(1)
    # the flow splits one move at a cut into ease-in, linear, ease-out: the speeds meet (2x the mean, half the length)
    d = 1e-6
    assert (ease("ease-in", 1) - ease("ease-in", 1 - d)) / d == pytest.approx(2, rel=1e-3)
    assert (ease("ease-out", d) - ease("ease-out", 0)) / d == pytest.approx(2, rel=1e-3)
    assert ease("hold", 0.7) == 0


def test_segment_reaches_its_end_scale_on_its_last_frame():
    sc, _, _ = sample([Seg(10, 40, 1.0, 1.05, (0.5, 0.5), (0.5, 0.5), "ease-in-out")], 50)
    assert sc[9] == 1.0 and sc[10] == 1.0 and sc[39] == pytest.approx(1.05) and sc[40] == 1.0  # resets after


def test_move_filter_empty_without_moves():
    assert move_filter([], 0, 100) == ""
    assert move_filter([Seg(200, 300, 1.0, 1.1, (0.5, 0.5), (0.5, 0.5))], 0, 100) == ""  # not in this run


def test_move_filter_is_perspective_per_frame_never_zoompan():
    f = move_filter([Seg(0, 30, 1.0, 1.05, (0.5, 0.5), (0.5, 0.45))], 0, 30)
    assert f.startswith("perspective=") and "eval=frame" in f and "interpolation=cubic" in f
    assert "zoompan" not in f and "crop=" not in f


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize(
    "segs",
    [
        [Seg(2, 10, 1.0, 1.6, (0.5, 0.5), clamp_centre((0.6, 0.35), 1.6), "linear")],  # frames 0-1, 10-11 untouched
        # two segments with skipped frames between them: the filter's frame counter runs through disabled frames
        [Seg(1, 5, 1.0, 1.4, (0.5, 0.5), clamp_centre((0.6, 0.35), 1.4), "linear"),
         Seg(8, 12, 1.2, 1.6, clamp_centre((0.55, 0.4), 1.2), clamp_centre((0.6, 0.35), 1.2), "ease-out")],
        [Seg(0, 12, 1.0, 1.5, (0.5, 0.5), clamp_centre((0.4, 0.4), 1.5), "ease-in")],  # the flow's first part at a cut
    ],
)  # fmt: skip
def test_move_filter_matches_reference_path(tmp_path, segs):
    """A white 2x2 marker on black, rendered through the filter: its centroid lands within 0.5 px of where the reference
    rectangle puts it, on every frame (sub-pixel accurate, no whole-pixel steps)."""
    W, H, n = 320, 180, 12
    mx, my = 200.5, 60.5  # marker centre as a pixel index (pixels 200..201, 60..61)
    vf = f"drawbox=x=200:y=60:w=2:h=2:color=white:t=fill,format=yuv444p,{move_filter(segs, 0, n)}"
    out = tmp_path / "o.raw"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s={W}x{H}:r=10:d={n / 10}", "-vf", vf,
         "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "gray", str(out)],
        check=True,
    )  # fmt: skip
    frames = np.fromfile(out, np.uint8).reshape(n, H, W).astype(float)
    sc, cx, cy = sample(segs, n)
    for k in range(n):
        x, y, w, _h = rect(sc[k], cx[k], cy[k])
        ex, ey = (mx - x * W) * sc[k], (my - y * H) * sc[k]
        f = frames[k]
        tot = f.sum()
        yy, xx = np.mgrid[0:H, 0:W]
        gx, gy = (f * xx).sum() / tot, (f * yy).sum() / tot  # perspective maps pixel index to pixel index
        assert abs(gx - ex) < 0.5 and abs(gy - ey) < 0.5, (k, gx, ex, gy, ey)


@pytest.mark.parametrize("hold", [True, False])
def test_a_long_sampled_move_renders(tmp_path, hold):
    """A path with a point per frame, as the region punch-in writes it: zoom in, hold and out again over 20 s, or five
    seconds that never hold. ffmpeg's parser gives up near 100 nested calls and a command has a length limit. Every
    frame shows its own part of a horizontal ramp."""
    from rushes.render.camera import move_segments
    from rushes.util import fitting_command

    W, H, n, e = 320, 180, 1200 if hold else 300, 24
    path = []
    for k in range(n):
        u = min(1.0, k / (e - 1), (n - 1 - k) / (e - 1)) if hold else k / (n - 1)
        path.append([k, round(1.0 + 0.5 * u, 6), *(round(c, 6) for c in clamp_centre((0.35, 0.5), 1.5))])
    segs = move_segments([{"path": path}])
    out = tmp_path / "o.raw"
    vf = f"geq=lum=X*200/W:cb=128:cr=128,format=yuv444p,{move_filter(segs, 0, n)}"
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s={W}x{H}:r=60:d={n / 60}", "-vf", vf,
           "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "yuv444p", str(out)]  # fmt: skip
    with fitting_command(cmd) as fitting:  # as the render starts it: one Windows command line holds less than this
        r = subprocess.run(fitting, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[-500:]
    luma = np.fromfile(out, np.uint8).reshape(n, 3, H, W)[:, 0, H // 2, 2:12].mean(axis=1)
    sc, cx, cy = sample(segs, n)
    assert sc == pytest.approx([q[1] for q in path])
    want = np.array([(rect(sc[k], cx[k], cy[k])[0] + 7 / W / sc[k]) * 200 for k in range(n)])
    assert np.abs(luma - want).max() < 2.0


box_st = st.tuples(st.floats(0, 0.8), st.floats(0, 0.8), st.floats(0.01, 0.2), st.floats(0.01, 0.2))


@given(b=box_st, s=scale, c=st.tuples(unit, unit))
def test_zoom_box_and_unzoom_region_are_inverse(b, s, c):
    from rushes.render.camera import unzoom_region, zoom_box

    cx, cy = clamp_centre(c, s)
    z = zoom_box(list(b), s, cx, cy)
    assert z[2] == pytest.approx(b[2] * s) and z[3] == pytest.approx(b[3] * s)
    assert list(unzoom_region(tuple(z), s, cx, cy)) == pytest.approx(list(b), abs=1e-9)


def test_transform_at_follows_the_segment_and_is_identity_outside():
    from rushes.render.camera import transform_at

    g = Seg(10, 20, 1.0, 1.2, (0.5, 0.5), (0.5, 0.4), "linear")
    assert transform_at([g], 5) == (1.0, 0.5, 0.5)
    assert transform_at([g], 20) == (1.0, 0.5, 0.5)
    s, _, _ = transform_at([g], 19)
    assert s == pytest.approx(1.2)
    sc, cx, cy = sample([g], 30)
    for f in range(30):
        assert transform_at([g], f) == pytest.approx((sc[f], cx[f], cy[f]))


def test_move_filter_runs_only_on_the_frames_a_segment_touches():
    """Timeline ``enable``: frames outside every segment pass through the filter untouched (no resample, no cost)."""
    f = move_filter([Seg(10, 20, 1.0, 1.1), Seg(40, 45, 1.1, 1.1, ease="hold")], 5, 100)
    assert ":enable='between(n,5,14)+between(n,35,39)'" in f


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_move_ending_at_scale_one_renders_its_last_frame(tmp_path):
    """1.035505 + -0.035505 is 0.9999999999999999 in floating point, so ``1-1/s`` dips below 0 on the move's last
    frame. ffmpeg's clip() is NaN when min > max, which made perspective fail the whole window (EINVAL)."""
    from rushes.render.camera import Seg, move_filter

    segs = [Seg(0, 5, 1.035505, 1.0, (0.517142, 0.482858), (0.5, 0.5), "ease-out")]
    n = 5
    vf = f"format=yuv444p,{move_filter(segs, 0, n)}"
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=10:d={n / 10}", "-vf", vf,
         "-frames:v", str(n), "-f", "framemd5", "-"],
        capture_output=True, text=True,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert sum(1 for line in r.stdout.splitlines() if line and not line.startswith("#")) == n


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_more_moves_than_ffmpeg_adds_up_at_once(tmp_path):
    """ffmpeg refuses a sum of more than 100 terms: 150 separate moves, then 150 stretches of a matched exposure.
    Each touches the first two frames of every four, and the others stay as they are."""
    from rushes import exposure_match
    from rushes.util import run  # as the renders do: Windows starts no command as long as this filter

    n = 600
    src = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=gray:s=64x36:r=30:d={n / 30},drawgrid=w=9:h=7:c=white"]

    def frames(vf: str) -> np.ndarray:
        r = run([*src, "-vf", f"{vf},format=gray", "-frames:v", str(n), "-f", "rawvideo", "-"], capture_output=True)
        return np.frombuffer(r.stdout, np.uint8).reshape(n, 36, 64)

    plain = frames("format=yuv420p")
    moves = move_filter([Seg(f, f + 2, 1.5, 1.5) for f in range(0, n, 4)], 0, n)
    match = exposure_match.filters([(f, f + 2, (1.2, 1.0, 0, 0)) for f in range(0, n, 4)], 0, n).lstrip(",")
    for vf in (moves, match):
        changed = (frames(f"format=yuv420p,{vf}") != plain).any(axis=(1, 2))
        assert changed.tolist() == [f % 4 < 2 for f in range(n)], vf[:80]
