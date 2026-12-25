"""The first picture of a ten-minute edit nothing was made for is there within 10 seconds (#1069)."""

import json
import subprocess
import time

import pytest

from rushes.artifacts import write_artifact
from rushes.serve import live_plan
from rushes.serve.storyboard import still

from .conftest import has_ffmpeg

LIMIT_S = 10.0


@pytest.mark.budget
@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")
def test_the_first_picture_of_a_ten_minute_edit_without_copies(tmp_path):
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    take = tmp_path / "take"
    take.mkdir()
    src = take / "talk.mp4"
    minute = tmp_path / "minute.mp4"
    draw, tone = "testsrc2=s=1920x1080:r=30:d=60", "sine=f=220:r=48000:d=60"
    say = ["ffmpeg", "-v", "error", "-y"]
    coded = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "250", "-c:a", "aac"]
    subprocess.run([*say, "-f", "lavfi", "-i", draw, "-f", "lavfi", "-i", tone, *coded, str(minute)], check=True)
    subprocess.run([*say, "-stream_loop", "10", "-i", str(minute), "-c", "copy", str(src)], check=True)  # eleven minutes
    ctx = Ctx(take=take, outdir=take / "_rushes/talking-head", profile=load("talking-head", hardware="cpu"))
    ing = {"main": str(src), "width": 1920, "height": 1080, "fps": 30.0, "duration": 660.0, "offsets": {}}
    ctx.w("x").parent.mkdir(parents=True, exist_ok=True)
    pieces, f = [], 0
    for k in range(60):  # ten seconds of every eleven, the first of them deep in the file
        a = (k * 11.0 + 300) % 649
        pieces.append({"rush": "main", "src0": a, "src1": a + 10, "out0": f / 30, "out1": (f + 300) / 30, "f0": f, "f1": f + 300})
        f += 300
    edl = {"engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "talk.mp4", "pieces": pieces, "runtime": 600.0, "source_duration": 660.0,
           "cut_sentences": [], "kept_sentences": [], "chapters": [], "reject": [], "warnings": []}  # fmt: skip
    ctx.w("ingest.json").write_text(json.dumps({"schema": "rushes.ingest/2", **ing}))
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(ctx.w("words.json"), "words", [])

    began = time.monotonic()
    plan = live_plan.Plans().build(ctx)
    first = plan["pieces"][0]
    picture, _ = still(take, plan["sources"]["main"]["key"], first["start"] / 30)
    took = time.monotonic() - began
    assert plan["state"] == "ready" and plan["frames"] == 18000 and picture.startswith(b"\xff\xd8")
    assert not any(plan["sources"]["main"]["files"])  # nothing was there to play from
    assert took < LIMIT_S, f"{took:.1f} s"
