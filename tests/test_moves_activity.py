"""Camera activity is sampled on the clock of each eligible piece."""

import shutil
import subprocess

import numpy as np
import pytest

from rushes.stages import moves


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize(("fps", "ticks"), [("25", 12800), ("30000/1001", 30000)])
def test_activity_matches_individual_reads(tmp_path, monkeypatch, fps, ticks):
    path = tmp_path / "activity.mp4"
    source = f"testsrc2=size=320x180:rate={fps}:duration=5"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "libx264", "-g", "20"]
    subprocess.run([*cmd, "-video_track_timescale", str(ticks), path], check=True)
    src = (320, 180)
    # Overlap, a 25 fps rounding boundary, a gap, then a request past the end.
    windows = [(0.328934, 1.5), (0.54, 1.7325), (1.87504, 1.3001), (3.51, 1.8)]
    expected = [moves._gray_frames(path, t, d, 4.0, 160, src) for t, d in windows]
    actual = moves._gray_batch(path, windows, src)
    for batch, single in zip(actual, expected, strict=True):
        assert len(single) > 1 and np.array_equal(batch, single)

    # Exclusions apply before grouping. Event timestamps remain on the take clock even with a picture offset.
    ing = {"main": str(path), "offsets": {"main": 0.12}}
    pieces = [{"src0": t - 0.12, "src1": t - 0.12 + d} for t, d in windows]
    pieces += [{"src0": 1, "src1": 3}, {"src0": 2, "src1": 4, "rush": "cam"}, {"src0": 0, "src1": 0.99}]
    reference = [event for p in pieces[:4] for event in moves.region_events(ing, [p], set(), src)]
    calls = []
    run = moves.run

    def record(cmd, **kwargs):
        calls.append(cmd)
        return run(cmd, **kwargs)

    monkeypatch.setattr(moves, "run", record)
    assert moves.region_events(ing, pieces, {4}, src) == reference
    assert len(calls) == 1 and "split=4" in calls[0][calls[0].index("-filter_complex") + 1]


def test_activity_retries_per_piece_and_keeps_sparse_seeks(tmp_path, monkeypatch):
    path = tmp_path / "take.mp4"
    groups, reads = [], []

    def broken(path, group, src):
        groups.append(group)
        raise OSError

    def single(path, start, duration, fps, width, src):
        reads.append((start, duration))
        return []

    monkeypatch.setattr(moves, "_gray_batch", broken)
    monkeypatch.setattr(moves, "_gray_frames", single)
    windows = [(0.0, 1.1), (1.5, 1.3), (9.0, 2.0)]
    assert list(moves._region_reads(path, windows, (1920, 1080))) == [[], [], []]
    assert groups == [windows[:2]] and reads == windows
