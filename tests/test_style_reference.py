"""Learn from my own reference videos (#393): shot rhythm measured by scene detection, proposed as style.targets."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from rushes import style_match
from rushes import style_reference as sr

ffmpeg_only = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def test_rhythm_counts_shot_changes_per_minute_and_the_mean_shot():
    assert sr.rhythm([10.0, 20.0, 40.0], 60.0) == {"runtime_s": 60.0, "cuts_per_min": 3.0, "mean_piece_s": 15.0}
    assert sr.rhythm([0.0, 60.0, 61.0], 60.0)["cuts_per_min"] == 0.0  # the edges are no change
    assert sr.rhythm([], 0.0) == dict.fromkeys(sr.METRICS)


def test_one_video_gives_its_values_with_the_default_tolerance():
    t = sr.targets([{"runtime_s": 60.0, "cuts_per_min": 9.0, "mean_piece_s": 6.0}])
    assert t["cuts_per_min"]["value"] == 9.0 and "tolerance" not in t["cuts_per_min"]
    assert t["cuts_per_min"]["keys"] == list(style_match.METRICS["cuts_per_min"][1])


def test_several_videos_give_the_median_and_half_the_spread_as_tolerance():
    vids = [{"cuts_per_min": v, "mean_piece_s": 6.0, "runtime_s": 60.0} for v in (8.0, 9.0, 12.0)]
    t = sr.targets(vids)
    assert t["cuts_per_min"]["value"] == 9.0 and t["cuts_per_min"]["tolerance"] == 2.0
    assert t["mean_piece_s"]["tolerance"] == 0.3  # no spread: the floor, 5 % of the value
    assert t["cuts_per_min"]["confidence"] == 0.9


def test_every_measured_metric_is_a_style_match_metric():
    assert set(sr.METRICS) <= set(style_match.METRICS)


def test_a_missing_file_or_url_is_refused_before_anything_runs(tmp_path):
    with pytest.raises(FileNotFoundError):
        sr.suggest(["https://example.com/v.mp4"])
    with pytest.raises(FileNotFoundError):
        sr.suggest([tmp_path / "none.mp4"])


def _three_shots(path):
    """6 s of three flat 2 s shots: black, white, black."""
    src = "color=c=black:s=160x90:r=10:d=2[a];color=c=white:s=160x90:r=10:d=2[b];color=c=black:s=160x90:r=10:d=2[c]"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"{src};[a][b][c]concat=n=3"]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )


@ffmpeg_only
def test_cli_measures_a_video_and_writes_nothing(tmp_path, capsys):
    from rushes.cli import main

    v = tmp_path / "mine.mp4"
    _three_shots(v)
    before = sorted(p.name for p in tmp_path.iterdir())
    assert main(["profile", "suggest", str(v), "--style", "--json"]) == 0
    d = json.loads(capsys.readouterr().out)["data"]
    assert d["videos"][0]["shots"] == 3 and d["videos"][0]["cuts_per_min"] == pytest.approx(20.0, abs=0.5)
    assert d["targets"]["mean_piece_s"]["value"] == pytest.approx(2.0, abs=0.1)
    assert "[style.targets]" in d["toml"] and sorted(p.name for p in tmp_path.iterdir()) == before
    assert d["videos"][0]["zooms"] == 0 and d["targets"]["zooms_per_min"]["value"] == 0.0  # flat shots: no zoom


def _texture(seed: int = 1):
    """A 320x180 grey picture with plenty of corners: random blocks, smoothed a little."""
    import cv2
    import numpy as np

    rng = np.random.default_rng(seed)
    small = rng.integers(0, 256, (18, 32), dtype=np.uint8)
    return cv2.GaussianBlur(cv2.resize(small, (320, 180), interpolation=cv2.INTER_NEAREST), (3, 3), 0)


def _punch(img, scale: float):
    """``img`` punched in by ``scale`` about its centre (the crop scaled back to the full frame)."""
    import cv2

    h, w = img.shape
    cw, ch = round(w / scale), round(h / scale)
    x, y = (w - cw) // 2, (h - ch) // 2
    return cv2.resize(img[y : y + ch, x : x + cw], (w, h), interpolation=cv2.INTER_LINEAR)


def test_zoom_scale_reads_a_punch_in_and_out_and_nothing_between_unrelated_shots():
    a = _texture()
    assert sr.zoom_scale(a, _punch(a, 1.3)) == pytest.approx(1.3, abs=0.03)
    assert sr.zoom_scale(_punch(a, 1.3), a) == pytest.approx(1 / 1.3, abs=0.03)
    assert sr.zoom_scale(a, a) == pytest.approx(1.0, abs=0.01)
    assert sr.zoom_scale(a, _texture(seed=2)) is None  # another scene: no match, no scale
    assert sr.zoom_scale(a, a * 0) is None  # a flat frame has no features


def test_a_zoom_is_a_scale_change_past_the_threshold():
    assert sr.is_zoom(1.3) and sr.is_zoom(1 / 1.3) and not sr.is_zoom(1.02) and not sr.is_zoom(None)


def test_zooms_per_min_is_a_measured_metric_with_its_keys():
    assert "zooms_per_min" in sr.METRICS
    t = sr.targets([{"runtime_s": 60.0, "cuts_per_min": 9.0, "mean_piece_s": 6.0, "zooms_per_min": 2.0}])
    assert t["zooms_per_min"]["value"] == 2.0 and "feature matching" in t["zooms_per_min"]["reason"]
    assert t["zooms_per_min"]["keys"] == list(style_match.METRICS["zooms_per_min"][1])
    assert "scene detection" in t["cuts_per_min"]["reason"]


@ffmpeg_only
def test_a_punch_in_between_shots_of_one_scene_counts_as_a_zoom(tmp_path):
    import cv2

    a = _texture()
    frames = [a] * 20 + [_punch(a, 1.3)] * 20 + [_texture(seed=3)] * 20  # 2 s each at 10 fps
    for i, f in enumerate(frames):
        cv2.imwrite(str(tmp_path / f"f{i:03d}.png"), f)
    v = tmp_path / "punch.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-framerate", "10", "-i", str(tmp_path / "f%03d.png")]
        + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "12", str(v)],
        check=True,
    )
    m = sr.measure(v)
    assert m["shots"] == 3 and m["zooms"] == 1
    assert m["zooms_per_min"] == pytest.approx(10.0, abs=0.5)  # one zoom in 6 s
