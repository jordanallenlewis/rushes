"""Release checks for the small, offline examples. These never launch the plugins."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes import media
from rushes.plugin_catalogue import catalogue, digest
from rushes.plugin_samples import DURATION, EXAMPLES, SAMPLES, START, request

from .conftest import has_ffmpeg

TAKE = Path(__file__).resolve().parents[1] / "examples" / "sample-take"


def test_sample_recipe():
    record = json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))
    assert record["licence"] == "CC0-1.0"
    assert set(EXAMPLES) == {"cinetic", "hyperframes", "bloodshot"}
    for spec in catalogue():
        eid = spec["id"]
        name = eid.split("/")[1]
        render = record["renders"][eid]
        for key in ("version", "revision", "adapter"):
            assert render[key] == spec[key]
        template = spec["jobs"][EXAMPLES[name]]["template"]
        assert render["template"] == template and render["template_sha256"] == spec["templates"][template]
        assert set(render["masters"]) == {f"{name}.mp4", f"{name}.webp"}
        assert all(len(bytes.fromhex(h)) == 32 for h in render["masters"].values())
    files = list(SAMPLES.glob("*.web?"))
    assert {p.name for p in files} == {f"{name}.{ext}" for name in EXAMPLES for ext in ("webp", "webm")}
    assert sum(p.stat().st_size for p in files) < 3_000_000
    assert record["files"] == {p.name: digest(p) for p in files}


def test_installer_word_anchors():
    words = json.loads((TAKE / "transcript.json").read_text(encoding="utf-8"))["words"]
    heard = [word for word in words if START <= word["t0"] < START + DURATION]
    params = request("graphics/hyperframes").params
    assert params["title"].lower() == " ".join(word["w"] for word in heard).lower().rstrip(".")
    assert [float(t) for t in params["onsets"].split(",")] == pytest.approx([w["t0"] - START for w in heard])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("name", EXAMPLES)
def test_offline_scene(name):
    video = SAMPLES / f"{name}.webm"
    info = media.probe(video)
    stream = media.video_stream(info)
    assert media.fps_of(stream) == 60 and not media.audio_streams(info)
    with Image.open(SAMPLES / f"{name}.webp") as picture:
        assert picture.size == (stream["width"], stream["height"]) == (960, 540)
        assert not picture.is_animated
        poster = np.asarray(picture.convert("L").resize((240, 135)), dtype=float)
    data = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(video),
            "-vf",
            "scale=240:135",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-",
        ]
    )
    frames = np.frombuffer(data, np.uint8).reshape(300, 135, 240)
    record = json.loads((SAMPLES / "manifest.json").read_bytes())["renders"]["graphics/" + name]
    assert np.abs(frames[record["poster_frame"]] - poster).mean() < 5
    # Every frame moves, and the seam is no larger than an ordinary transition.
    motion = np.abs(np.diff(frames.astype(np.int16), axis=0, append=frames[:1])).mean(axis=(1, 2))
    assert motion.min() > 0.05 and motion[-1] < 1.5 * motion[:-1].max()
