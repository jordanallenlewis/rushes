"""Release checks for the small, offline examples. These never launch the plugins."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes import media
from rushes.plugin_catalogue import catalogue, digest, template_digest
from rushes.plugin_samples import DURATION, FPS, SAMPLES, START, request

from .conftest import has_ffmpeg

TAKE = Path(__file__).resolve().parents[1] / "examples" / "sample-take"


def test_sample_recipe():
    record = json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))
    assert record["licence"] == "CC0-1.0"
    assert record["take_sha256"] == digest(TAKE / "take.mp4")
    assert record["audio_start_s"] == START
    names = {"before"}
    for spec in catalogue():
        eid = spec["id"]
        req = request(eid)
        job = next(iter(spec["jobs"].values()))
        names.add(job["sample"])
        render = record["renders"][eid]
        for key in ("version", "revision", "adapter"):
            assert render[key] == spec[key]
        assert render["request"] == {**asdict(req), "template": job["template"]}
        assert render["template_sha256"] == template_digest(req.template)
        assert len(bytes.fromhex(render["clip_sha256"])) == 32
    assert record["files"] == {p.name: digest(p) for name in names for p in (SAMPLES / f"{name}.webp", SAMPLES / f"{name}.webm")}


def test_word_anchors():
    words = json.loads((TAKE / "transcript.json").read_text(encoding="utf-8"))["words"]
    heard = [word for word in words if START <= word["t0"] < START + DURATION]
    params = request("graphics/hyperframes").params
    assert params["title"].lower() == " ".join(word["w"] for word in heard).lower().rstrip(".")
    assert [float(t) for t in params["onsets"].split(",")] == pytest.approx([w["t0"] - START for w in heard])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("name", ["before", "cinetic", "hyperframes", "bloodshot"])
def test_offline_comparison(name):
    video = SAMPLES / f"{name}.webm"
    info = media.probe(video)
    stream = media.video_stream(info)
    assert media.fps_of(stream) == FPS
    assert len(media.audio_streams(info)) == 1
    with Image.open(SAMPLES / f"{name}.webp") as picture:
        assert picture.size == (stream["width"], stream["height"]) == (480, 270)
        assert not picture.is_animated
    # Count bright letters in the text band, away from the sun. The recording has no text.
    data = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-threads", "1", "-i", str(video), "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    )
    frames = np.frombuffer(data, np.uint8).reshape(round(FPS * DURATION), 270, 480)
    ink = (frames[:, 98:170] > 190).sum(axis=(1, 2))
    if name == "before":
        assert ink.max() == 0
    elif name == "bloodshot":
        # The upper ring moves up as its layers separate, then returns to the middle.
        upper = (frames[:, :72, 100:350] > 170).sum(axis=(1, 2))
        assert upper[0] < 50 and upper[54] > 1000 and upper[-1] < 50
    else:
        assert ink[0] < ink[12] < ink[54]
        assert ink[54] > 2000
        if name == "hyperframes":
            # “stays” and “natural” arrive separately, well after the opening words.
            assert ink[18] < ink[33] < ink[54]
