"""OCR sampling covers what the viewer sees: piece edges, a step grid, picture changes, and windows to the neighbours."""

from __future__ import annotations

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from rushes.artifacts import read_artifact
from rushes.stages import scan as scan_mod
from tests.test_redact import TimedOCR, ff, has_ffmpeg, make_scan_inputs

FRAME = 1 / 30

times = st.floats(0, 100, allow_nan=False).map(lambda x: round(x, 3))


@st.composite
def piece_and_text(draw):
    """A kept piece, a step, scene changes in it, and a span of it where text is on screen."""
    src0 = draw(times)
    src1 = src0 + draw(st.floats(FRAME * 2, 40).map(lambda x: round(x, 3)))
    step = draw(st.floats(0.25, 10))
    scenes = draw(st.lists(st.floats(src0, src1, exclude_max=True), max_size=8))
    a = draw(st.floats(src0, src1, exclude_max=True))
    b = draw(st.floats(a, src1))
    return src0, src1, step, sorted(scenes), a, b


def _covered(samples, step, a, b):
    """Simulate OCR: a sample inside [a, b] reads the text; its window must then reach over all of [a, b]."""
    wins = [(lo, hi) for t, lo, hi in scan_mod.hit_windows(samples, step) if a <= t <= b]
    if not wins:
        return None
    return min(lo for lo, _ in wins) <= a and max(hi for _, hi in wins) >= b


@given(piece_and_text())
def test_text_seen_once_is_covered_for_its_whole_span(case):
    src0, src1, step, scenes, a, b = case
    samples = scan_mod.sample_times(src0, src1, step, FRAME, scenes)
    assert _covered(samples, step, a, b) is not False


@given(piece_and_text())
def test_text_at_a_piece_edge_is_always_read(case):
    """The first and last frame of every piece are read: text visible there can never be missed (the reported case:
    an address shown for the first 0.5 s of a piece, then zoomed off frame)."""
    src0, src1, step, scenes, a, b = case
    samples = scan_mod.sample_times(src0, src1, step, FRAME, scenes)
    last = max(src0, src1 - FRAME)
    assert samples[0] == src0 and samples[-1] == last
    assert _covered(samples, step, src0, b)  # on screen from the piece's first frame
    assert _covered(samples, step, min(a, last), last)  # on screen up to its last frame


@given(piece_and_text())
def test_text_on_longer_than_a_step_is_always_read(case):
    src0, src1, step, scenes, a, b = case
    assume(b - a >= step)
    samples = scan_mod.sample_times(src0, src1, step, FRAME, scenes)
    assert _covered(samples, step, a, b)


@given(piece_and_text())
def test_text_starting_at_a_picture_change_is_read(case):
    src0, src1, step, scenes, a, b = case
    assume(scenes)
    s = scenes[0]
    samples = scan_mod.sample_times(src0, src1, step, FRAME, scenes)
    last = max(src0, src1 - FRAME)
    assert any(abs(t - min(s, last)) <= FRAME / 2 + 1e-9 for t in samples)  # samples closer than half a frame are one
    assert all(src0 <= t < src1 for t in samples) and samples == sorted(samples)


def test_samples_follow_the_configured_step(ctx_factory):
    ctx = ctx_factory(**{"scan.ocr_step": 1.0, "scan.ocr_scene": 0})
    assert scan_mod.ocr_settings(ctx) == (1.0, 0.0)
    assert scan_mod.sample_times(0.0, 3.0, 1.0, FRAME) == [0.0, 1.0, 2.0, pytest.approx(3.0 - FRAME)]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_scene_times_finds_a_cut_away(tmp_path):
    src = tmp_path / "cut.mkv"
    ff(
        "-f", "lavfi", "-i", "color=c=black:s=320x180:r=30:d=2",
        "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-c:v", "ffv1", src,
    )  # fmt: skip
    ts = scan_mod.scene_times(str(src), 0.5, 4.0, 0.0, scan_mod.SCENE_THRESHOLD)
    assert ts and abs(ts[0] - 2.0) < 0.1
    assert scan_mod.scene_times(str(src), 0.5, 4.0, 0.0, 0) == []
    shifted = scan_mod.scene_times(str(src), 0.0, 3.5, 0.5, scan_mod.SCENE_THRESHOLD)  # video runs 0.5 s ahead
    assert shifted and abs(shifted[0] - 1.5) < 0.1


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_text_in_the_first_half_second_of_a_piece_is_blurred(ctx_factory, monkeypatch, tmp_path):
    """The reported case: a key on screen only for the piece's first 0.4 s. The old grid (src0 + 0.5 s, then every
    3 s) never read it."""
    ctx = ctx_factory(**{"scan.ocr": True, "scan.secrets": True, "scan.redact": True, "scan.redact_pad": 0.0})
    src = tmp_path / "main.mkv"
    ff("-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=8", "-c:v", "ffv1", src)
    make_scan_inputs(ctx, src=str(src), pieces=((2.0, 8.0),))
    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: TimedOCR(2.0, 2.4))
    scan_mod.scan(ctx)
    boxes = read_artifact(ctx.w("redact.json"), "redact")["boxes"]
    assert boxes and min(b["t0"] for b in boxes) <= 0.0 and max(b["t1"] for b in boxes) >= 0.4
    det = [r for r in read_artifact(ctx.w("scan.json"), "scan")["coverage"]["records"] if r["modality"] == "ocr"]
    assert "first and last frame" in det[0]["detector"] or det[0]["detector"] == "rapidocr absent"
