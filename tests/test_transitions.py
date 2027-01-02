"""Matched seams (rushes#297): pure transitions of two frames and t, the region match, focus boxes, the bake and gate."""

from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest

from rushes.picture import transitions as T

W, H = 192, 108
GREY = (90, 90, 90)
RED = (220, 40, 40)


def frame(bg=GREY, box=None, colour=RED, circle=None):  # noqa: ANN001, ANN201
    f = np.zeros((H, W, 3), np.uint8)
    f[:] = bg
    if box:
        x, y, w, h = box
        f[y : y + h, x : x + w] = colour
    if circle:
        cx, cy, r = circle
        yy, xx = np.mgrid[0:H, 0:W]
        f[(xx - cx) ** 2 + (yy - cy) ** 2 <= r * r] = colour
    return f


def iou(p, q) -> float:  # noqa: ANN001
    left, top = max(p[0], q[0]), max(p[1], q[1])
    right, bottom = min(p[0] + p[2], q[0] + q[2]), min(p[1] + p[3], q[1] + q[3])
    inter = max(0.0, right - left) * max(0.0, bottom - top)
    return inter / (p[2] * p[3] + q[2] * q[3] - inter)


A = frame(box=(20, 30, 40, 30))  # a red panel on the left
B = frame(bg=(30, 30, 60), box=(120, 50, 48, 36), colour=(230, 60, 50))  # a similar panel on the right, darker scene


def seam() -> T.Seam:
    s = T.choose(T.salient_region(A), T.salient_region(B), 0.3)
    assert s is not None
    return s


def test_enter_and_leave_are_exact_at_the_ends() -> None:
    s = seam()
    assert np.array_equal(T.enter(A, B, 0.0, s), A)
    assert np.array_equal(T.enter(A, B, 1.0, s), B)
    assert np.array_equal(T.leave(B, A, 0.0, s), B)
    assert np.array_equal(T.leave(B, A, 1.0, s), A)
    mid = T.enter(A, B, 0.5, s)
    assert not np.array_equal(mid, A) and not np.array_equal(mid, B)


def test_salient_region_finds_the_shape() -> None:
    r = T.salient_region(A)
    assert r is not None
    assert iou((r.x, r.y, r.w, r.h), (20 / W, 30 / H, 40 / W, 30 / H)) > 0.6
    assert r.colour[0] > 150 and r.colour[1] < 100  # red
    c = T.salient_region(frame(circle=(140, 60, 20), colour=(250, 240, 80)))
    assert c is not None and abs(c.centre[0] - 140 / W) < 0.05 and abs(c.centre[1] - 60 / H) < 0.05


def test_flat_frame_has_no_region_and_no_seam() -> None:
    assert T.salient_region(frame()) is None
    assert T.choose(T.salient_region(frame()), T.salient_region(B), 0.0) is None


def test_match_scoring_and_threshold() -> None:
    a, b = T.salient_region(A), T.salient_region(B)
    s = T.match_score(a, b)
    assert 0.3 < s <= 1.0
    # a thin bar of another colour is a worse match for the panel than the panel-like shape
    bar = T.salient_region(frame(bg=(30, 30, 60), box=(10, 50, 170, 6), colour=(40, 200, 90)))
    assert T.match_score(a, bar) < s
    assert T.choose(a, b, s) is not None  # at the threshold: matched
    assert T.choose(a, b, s + 0.01) is None  # above it: the side keeps its plain transition


def test_seam_starts_on_the_outgoing_region() -> None:
    """Early in the seam the insert's panel is drawn over the A-roll panel; at rest it is back in its own place."""
    s = seam()
    m = T.transform(0.0, s, (W, H))
    bx, by = s.b.centre
    p = m @ np.array([bx * W, by * H, 1.0])
    assert abs(p[0] / W - s.a.centre[0]) < 1e-6 and abs(p[1] / H - s.a.centre[1]) < 1e-6
    assert np.allclose(T.transform(1.0, s, (W, H)), [[1, 0, 0], [0, 1, 0]])
    rgb, alpha = T.layer(B, 0.05, s)
    ax, ay = (round(v) for v in (s.a.centre[0] * W, s.a.centre[1] * H))
    assert alpha[ay, ax] > 0
    assert rgb[ay, ax][0] > 150  # the panel's red covers the A-roll panel


def test_colour_eases_from_the_outgoing_colour() -> None:
    s = seam()
    rgb0, _ = T.layer(B, 1e-6, s)
    ax, ay = (round(v) for v in (s.a.centre[0] * W, s.a.centre[1] * H))
    # at the start the insert's region carries the A-roll region's colour (within rounding)
    assert np.allclose(rgb0[ay, ax].astype(float), s.a.colour, atol=6)


def test_focus_boxes_map_box_to_box() -> None:
    green = frame(bg=(10, 10, 10), box=(100, 20, 60, 40), colour=(20, 200, 40))
    a = T.focus_region(A, (20 / W, 30 / H, 40 / W, 30 / H))
    b = T.focus_region(green, (100 / W, 20 / H, 60 / W, 40 / H))
    assert a.source == b.source == "focus"
    s = T.choose(a, b, 0.99)  # colours differ, the author's boxes still match
    assert s is not None and s.score == 1.0
    assert np.array_equal(T.enter(A, green, 0.0, s), A) and np.array_equal(T.enter(A, green, 1.0, s), green)
    too_small = T.focus_region(green, (0.5, 0.5, 0.01, 0.01))
    assert T.choose(T.focus_region(A, (0, 0, 1, 1)), too_small, 0.0) is None  # beyond MAX_SCALE


def test_focus_boxes_come_from_the_one_focus_loader(tmp_path) -> None:  # noqa: ANN001
    """Seams read focus boxes through rushes.broll_focus (one parser): the profile box wins over the sidecar, each
    box holds until the next, and it lands in the output through the fit and the clip's move on that frame."""
    from rushes import broll_focus as F
    from rushes.stages.broll import _focus_box

    clip = tmp_path / "ui.mp4"
    clip.write_bytes(b"")
    (tmp_path / "ui.focus.json").write_text(
        json.dumps([{"t": 2.0, "x": 960, "y": 540, "w": 384, "h": 216}, {"t": 0.0, "x": 192, "y": 108, "w": 384, "h": 216}])
    )
    entries, source = F.track(None, clip)
    assert source == "ui.focus.json"
    still = (1.0, 0.5, 0.5)
    assert _focus_box(entries, 1.0, (1920, 1080), None, "pad", (1920, 1080), still) == pytest.approx((0.1, 0.1, 0.2, 0.2))
    assert _focus_box(entries, 9.0, (1920, 1080), None, "pad", (1920, 1080), still) == pytest.approx((0.5, 0.5, 0.2, 0.2))
    # a 4:3 clip fitted inside 16:9 (pillarbox), and pushed in 2x about the centre
    assert _focus_box(entries, 0.0, (1440, 1080), None, "pad", (1920, 1080), still)[0] == pytest.approx(0.125 + 0.75 * 192 / 1440)
    assert _focus_box(entries, 9.0, (1920, 1080), None, "pad", (1920, 1080), (2.0, 0.5, 0.5)) == pytest.approx(
        (0.5, 0.5, 0.4, 0.4)
    )
    profile, src = F.track([0, 0, 960, 540], clip)
    assert src == "profile"
    assert _focus_box(profile, 5.0, (1920, 1080), None, "pad", (1920, 1080), still) == pytest.approx((0.0, 0.0, 0.5, 0.5))
    assert _focus_box(F.track([0, 0, 0, 0], clip)[0], 0.0, (1920, 1080), None, "pad", (1920, 1080), still) is None


def test_seam_frames_range() -> None:
    assert T.seam_frames(12, 300) == 12
    assert T.seam_frames(100, 300) == T.MAX_FRAMES
    assert T.seam_frames(12, 24) == 8  # a third of the span
    assert T.seam_frames(12, 15) == 0  # too short for a matched seam


def test_default_style_is_dissolve() -> None:
    from rushes.profiles import load

    assert load("talking-head").get("transitions.style") == "dissolve"  # the output without the key is unchanged


def test_broll_seams_gate() -> None:
    from rushes.stages.broll import broll_gates

    span = {"id": "broll:a", "f0": 0, "f1": 90, "out0": 0.0, "out1": 3.0}
    gates, info = broll_gates({"fps": 30, "spans": [span]})
    assert "broll_seams" not in gates  # no matched seam: the gate is not judged (dissolve output unchanged)
    ok = span | {"seams": {"in": {"frames": 12}, "out": {"frames": 12}}}
    gates, info = broll_gates({"fps": 30, "spans": [ok]})
    assert gates["broll_seams"] and info["broll_seams"] == 2
    bad = span | {"seams": {"in": {"frames": 40}}}
    gates, info = broll_gates({"fps": 30, "spans": [bad]})
    assert not gates["broll_seams"] and info["broll_bad_seams"][0]["side"] == "in"


def test_seams_clear_of_words() -> None:
    """No matched seam starts (way in) or finishes (way out) inside a spoken word; the audio cut is never moved."""
    from rushes.stages.broll import seam_speech_check

    span = {"id": "broll:a", "f0": 30, "f1": 120, "seams": {"in": {"frames": 12}, "out": {"frames": 12}}}
    words = [(0.2, 0.9, "we"), (1.1, 3.8, "launch"), (4.2, 4.6, "now")]  # edit time; 30 fps
    assert seam_speech_check([span], words, 30.0) == (True, {"seams": 2, "in_word": []})
    assert seam_speech_check([{"id": "b", "f0": 0, "f1": 30}], words, 30.0) == (None, {})  # no seam: not judged
    mid = span | {"f0": 15}  # the way in starts at 0.5 s, inside "we"
    ok, info = seam_speech_check([mid], words, 30.0)
    assert not ok and info["in_word"] == [{"id": "broll:a", "side": "in", "t": 0.5, "word": "we"}]
    late = span | {"f1": 129}  # the way out finishes at 4.3 s, inside "now"
    ok, info = seam_speech_check([late], words, 30.0)
    assert not ok and info["in_word"][0]["side"] == "out"
    edge = span | {"f0": 27}  # 0.9 s: exactly where "we" ends is not inside it
    assert seam_speech_check([edge], words, 30.0)[0]


def test_qa_runs_the_seam_word_gate() -> None:
    from rushes.stages import qa

    assert qa.broll_seams_speech_gate in qa.GATE_FAMILIES


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="no ffmpeg")
def test_bake_seams_writes_alpha_and_keeps_frames(tmp_path) -> None:  # noqa: ANN001
    from rushes.media import output_colour
    from rushes.stages.broll import bake_seams, clip_rgb

    n, fps = 30, 30.0
    clip = tmp_path / "span-0000.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=red:s={W}x{H}:r=30", "-frames:v", str(n)]
        + ["-c:v", "ffv1", "-pix_fmt", "yuv420p", str(clip)],
        check=True,
    )
    colour = output_colour(None)
    bs = clip_rgb(clip, 0, 8, (W, H), colour)
    s = seam()
    head = [T.layer(bs[k], k / 8, s) for k in range(8)]
    tail = [T.layer(bs[k], 1.0 - (k + 1) / 8, s) for k in range(8)]
    bake_seams(clip, n, fps, "30", colour, head, tail)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-vf", "alphaextract,format=gray", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
    ).stdout
    alpha = np.frombuffer(raw, np.uint8).reshape(-1, H, W)
    assert alpha.shape[0] == n
    assert alpha[0].max() == 0  # the first frame is all A-roll
    assert alpha[n // 2].min() >= 250  # the middle is the insert, opaque
    assert alpha[-1].max() == 0  # and the last frame is back on the A-roll


def test_qa_checks_each_caption_frame_of_a_seam(monkeypatch) -> None:  # noqa: ANN001
    from types import SimpleNamespace

    from rushes.stages import qa

    span = {"id": "broll:a", "f0": 30, "f1": 120, "seams": {"in": {"frames": 12}, "out": {"frames": 12}}}
    cue = {"t0": 1.1, "t1": 1.3, "box": [0.25, 0.25, 0.5, 0.5]}
    docs = {"broll": {"spans": [span]}, "captions": {"placement": {"cues": [cue]}}}
    run = SimpleNamespace(
        art=lambda path, name, default: docs.get(name, default),
        speech_words=[(0.9, 1.3, "one"), (3.5, 3.7, "two")],
        fps=30,
        gates={},
        info={},
        master=None,
        probe={"streams": []},
        master_json={"captions_burned": True, "intro_frames": 15},
        Q={"caption_min_contrast": 5},
        edl={"fps": 30},
    )
    sampled = []

    def sample(master, t):  # noqa: ANN001, ANN202
        i = round(t * 30)
        sampled.append(i)
        rgb = np.zeros((40, 40, 3), np.uint8)
        rgb[:, 20:] = 255
        if i == 51:
            rgb[10:30, 10:30] = 128
        return rgb

    monkeypatch.setattr(qa, "_master_frame", sample)
    qa.broll_seams_speech_gate(run)
    assert not run.gates["broll_seams_clear_of_words"]
    assert [h["word"] for h in run.info["broll_seams_clear_of_words"]["in_word"]] == ["one"]  # "two" is under the seam only
    assert sampled == list(range(48, 54))
    assert not run.gates["broll_seams_caption_contrast"]
    assert run.info["broll_seams_caption_contrast"]["failed"] == [{"id": "broll:a", "side": "in", "frame": 36, "contrast": 1.0}]
    run.speech_words = [(0.8, 1.0), (1.4, 3.6), (4.0, 4.3)]
    cue["t1"] = 1.2
    qa.broll_seams_speech_gate(run)
    assert run.gates["broll_seams_clear_of_words"] and run.gates["broll_seams_caption_contrast"]
    # Caption times are frame boundaries rounded to milliseconds. 1.167 is frame 35, excluded.
    sampled.clear()
    cue["t1"] = 1.167
    qa.broll_seams_speech_gate(run)
    assert sampled == [48, 49]
    del cue["box"]  # a caption whose place is not known is neither measured nor failed
    run.gates.pop("broll_seams_caption_contrast")
    qa.broll_seams_speech_gate(run)
    assert sampled == [48, 49] and "broll_seams_caption_contrast" not in run.gates


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_seam_frames_match_individual_seeks(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes.stages import qa

    master = tmp_path / "master.mp4"
    source = "testsrc2=size=320x180:rate=30000/1001:duration=2"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "libx264", "-g", "15", master], check=True)
    run = SimpleNamespace(master=master, fps=30000 / 1001, probe=qa.probe(master))
    indices = [0, 1, 14, 15, 16, 59]
    expected = [qa._master_frame(master, (i - 0.1) / run.fps) for i in indices]
    calls = []
    original = subprocess.run

    def record(cmd, **kwargs):
        calls.append(cmd)
        return original(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", record)
    got = list(qa._seam_frames(run, indices))
    assert len(calls) == 3
    assert all(np.array_equal(a, b) for a, b in zip(got, expected, strict=True))


@pytest.mark.parametrize("fault", ["short", "gap", "failed"])
def test_unverified_seam_batch_uses_the_original_seeks(monkeypatch, fault):
    from types import SimpleNamespace

    from rushes.stages import qa

    stream = {"codec_type": "video", "width": 4, "height": 4, "pix_fmt": "yuv420p"}
    run = SimpleNamespace(master="master.mp4", fps=25, probe={"streams": [stream]})
    raw = bytes(48 if fault == "short" else 96)
    times = b"[showinfo] n: 0 pts: 1 pts_time:0.004\n[showinfo] n: 1 pts: 2 pts_time:"
    times += b"0.084" if fault == "gap" else b"0.044"
    result = subprocess.CompletedProcess([], int(fault == "failed"), stdout=raw, stderr=times)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: result)
    monkeypatch.setattr(qa, "_master_frame", lambda path, t: t)
    assert list(qa._seam_frames(run, [40, 41])) == [39.9 / 25, 40.9 / 25]
