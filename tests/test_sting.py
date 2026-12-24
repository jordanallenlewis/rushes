"""rushes style sting: a short branded intro/outro rendered from brand.toml (logo, name, font, colours)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes.contract import RushesError
from rushes.media import audio_streams, count_frames, probe, video_stream

from .conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
W, H, FPS = 320, 180, 10


def _frames(path: Path) -> np.ndarray:
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)


def _brand(tmp_path: Path) -> dict:
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (80, 80), (230, 40, 40, 255)).save(logo)
    return {"name": "Example Show", "logo": str(logo), "card_color": "#1B2230", "accent_color": "#F2C14E"}


def test_the_sting_settles_on_the_brand_and_is_a_usable_bumper(tmp_path):
    from rushes.sting import render

    out = tmp_path / "intro.mp4"
    info = render(_brand(tmp_path), out, width=W, height=H, fps=FPS, seconds=2.0)
    assert info["frames"] == 20 and count_frames(out) == 20
    pr = probe(out)
    vs = video_stream(pr)
    assert (int(vs["width"]), int(vs["height"])) == (W, H)
    assert audio_streams(pr), "a bumper carries an audio track (silent) so the render can join its audio"
    f = _frames(out).astype(int)
    bg = np.array([0x1B, 0x22, 0x30])
    assert np.abs(f[0] - bg).max() < 12  # it opens on the brand's card colour; the marks arrive
    last = f[-1]
    red = (last[..., 0] > 150) & (last[..., 1] < 100) & (last[..., 2] < 100)
    ys, xs = np.nonzero(red)
    assert red.sum() > 200 and abs(xs.mean() - W / 2) < 4  # the logo, centred
    gold = (np.abs(last - np.array([0xF2, 0xC1, 0x4E])).max(axis=-1) < 40).sum()
    assert gold > 20  # the accent rule under the name
    white = (last.min(axis=-1) > 200).sum()
    assert white > 50  # the name, in a text colour that reads on the card colour
    assert np.abs(f[-1] - f[-3]).max() < 12  # settled before the end: it holds, never cut mid-motion


def test_a_brand_with_nothing_to_show_is_refused(tmp_path):
    from rushes.sting import render

    with pytest.raises(RushesError, match="neither a logo nor a name"):
        render({"card_color": "#000000"}, tmp_path / "x.mp4", width=W, height=H, fps=FPS, seconds=1.0)


def test_style_sting_writes_a_clip_for_render_intro(tmp_path, capsys):
    from rushes.cli import main

    brand = _brand(tmp_path)
    lines = [f"{k} = {json.dumps(v)}" for k, v in brand.items()]
    (tmp_path / "brand.toml").write_text("[brand]\n" + "\n".join(lines) + "\n")
    (tmp_path / "show.toml").write_text('extends = "talking-head"\nbrand = "brand.toml"\n')
    out = tmp_path / "outro.mp4"
    argv = ["style", "sting", "--kind", "outro", "--profile", "show", "--profile-path", str(tmp_path)]
    argv += ["--set", f"render.width={W}", "--set", f"render.height={H}", "--seconds", "1.5", "--out", str(out), "--json"]
    assert main(argv) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["path"] == str(out) and data["key"] == "render.outro" and count_frames(out) == data["frames"]
