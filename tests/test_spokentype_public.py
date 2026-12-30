"""The large spoken words on public footage, rendered whole and measured on the finished file (#1047): one speaker, two
speakers, nobody; wide and upright; with a cut and a camera move inside a sentence.

The pictures without people are NASA's, from ``tests/fixtures/real`` (public domain), and run wherever ffmpeg does. No
footage of people is kept in the repository, so the other two need a clip: ``RUSHES_ONE_SPEAKER_CLIP`` and
``RUSHES_TWO_SPEAKERS_CLIP`` name files of at least 8 s. ``RUSHES_PUBLIC_FOOTAGE=1`` reads the one speaker from NASA instead
(the interview of docs/how-to/reproduce-examples.md). They also need the matte and face extras with their models."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pysubs2
import pytest

from rushes.artifacts import read_artifact
from rushes.bigtype import check
from rushes.bigtype import words as W
from rushes.pipeline import Ctx, run
from rushes.profiles import load

from .conftest import SAMPLE_SET

REAL = Path(__file__).parent / "fixtures" / "real"
INTERVIEW = "https://svs.gsfc.nasa.gov/vis/a010000/a014500/a014553/Gavin_SVS_Final_Questions_2.mp4"
TEXT = "The new telescope sees ten times further than the last one did. We never stop looking at the sky above New York City."
SHAPES = {"wide": (640, 360), "upright": (360, 640)}
SECONDS = 8.1


def film(src: list[str], size: tuple[int, int], out: Path) -> None:
    """The take: the picture filling the frame, with a quiet sound (its words are the test's own, not the speaker's)."""
    fill = f"scale={2 * size[0]}:{2 * size[1]}:force_original_aspect_ratio=increase,crop={2 * size[0]}:{2 * size[1]},fps=25"
    cmd = ["ffmpeg", "-v", "error", "-y", *src, "-f", "lavfi", "-i", "anoisesrc=a=0.05:c=pink", "-map", "0:v:0", "-map", "1:a"]
    cmd += [
        "-vf",
        fill,
        "-t",
        str(SECONDS),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        str(out),
    ]
    subprocess.run(cmd, check=True)


def edit(tmp_path: Path, src: list[str], shape: str, *more: str) -> tuple[Ctx, dict, dict]:
    """The whole edit with every sentence large: (ctx, work/type.json, out/qa.json)."""
    take, size = tmp_path / "take", SHAPES[shape]
    take.mkdir()
    film(src, size, take / "take.mp4")
    words = [{"w": w, "t0": round(0.8 + 0.28 * k, 3), "t1": round(1.02 + 0.28 * k, 3)} for k, w in enumerate(TEXT.split())]
    (take / "transcript.json").write_text(json.dumps({"language": "en", "words": words}))
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep": [0, 1]}))
    sets = [*SAMPLE_SET, f"render.width={size[0]}", f"render.height={size[1]}", "graphics.type.where=all", "cut.max_pause=5"]
    prof = load("talking-head", hardware="cpu", overrides=[*sets, 'stages.skip=["thumbnails","shorts","sfx"]', *more])
    ctx = Ctx(take=take, outdir=tmp_path / "out", profile=prof)
    try:
        run(ctx)
    except Exception:  # noqa: BLE001 - noise for a voice fails a sound check; what this test is about is read below
        assert ctx.o("qa.json").exists()
    return ctx, read_artifact(ctx.w("type.json"), "type"), json.loads(ctx.o("qa.json").read_text(encoding="utf-8"))


def holds(ctx: Ctx, doc: dict, qa: dict) -> None:
    """What must be true of every finished video with large words."""
    got = qa["info"]["large_type"]
    assert qa["gates"]["large_type"] and qa["gates"]["caption_alignment"], got
    assert got["lowest"]["contrast"] >= 4.5 and got["phone_px"] >= check.PHONE_PX
    assert not (got["over_faces"] or got["over_hands"] or got["over_text"] or got["refused"])
    assert got["words"] == sum(len(g["words"]) for g in doc["groups"])
    assert got["frames"] == sum(s["f1"] - s["f0"] for s in doc["scenes"])  # measured on every frame
    said = json.loads(ctx.w("words_out.json").read_text(encoding="utf-8"))["words"]
    assert len(said) == len(TEXT.split())  # nothing was cut: a word's index is its place in the text
    burned = pysubs2.load(str(ctx.w("captions.ass")))
    for g in doc["groups"]:
        lines = [w["line"] for w in g["words"]]
        assert 1 <= max(lines) + 1 <= 4 and sum(w["level"] == "big" for w in g["words"]) <= 1
        x, y, w, h = g["box"]
        assert x >= 0 and y >= 0 and x + w <= 1 and y + h <= 1
        middle = (g["f0"] + g["f1"]) / 2 / doc["fps"] * 1000
        assert not [e for e in burned if e.start <= middle < e.end]  # the caption line steps aside
        assert all(abs(said[w["w"]][0] * doc["fps"] - w["f"]) <= 2 for w in g["words"])  # as it is said
    srt = " ".join(e.plaintext.replace("\n", " ") for e in pysubs2.load(str(ctx.o("captions.srt"))))
    assert [W.bare(x) for x in srt.split()] == [W.bare(x) for x in TEXT.split()]  # the file keeps every word


def looked(qa: dict) -> None:
    """The clip shows somebody: a check that found no face and no hand at all has not looked."""
    got = qa["info"]["large_type"]
    assert got["looked_at"] and ((got["faces_seen"] or 0) + (got["hands_seen"] or 0)) > 0, got


def people(name: str) -> list[str]:
    """The input for a clip with people, or a skip that says what is missing."""
    from rushes.engines.face import mediapipe_available
    from rushes.engines.matte_mediapipe import unavailable_reason

    if not mediapipe_available() or unavailable_reason():
        pytest.skip("needs the matte and face extras with their models (rushes models fetch --core)")
    if clip := os.environ.get(name):
        return ["-i", clip]
    if name == "RUSHES_ONE_SPEAKER_CLIP" and os.environ.get("RUSHES_PUBLIC_FOOTAGE"):
        return ["-ss", "131", "-t", "8", "-i", INTERVIEW]
    pytest.skip(f"{name} names no clip")


@pytest.mark.e2e
@pytest.mark.parametrize("shape", list(SHAPES))
def test_footage_without_people(tmp_path, shape):
    ctx, doc, qa = edit(tmp_path, ["-i", str(REAL / "engine.mp4")], shape)  # three hard cuts and a dissolve
    assert doc["groups"], doc["skipped"]
    holds(ctx, doc, qa)


@pytest.mark.slow
@pytest.mark.e2e
@pytest.mark.parametrize("shape", list(SHAPES))
def test_one_speaker(tmp_path, shape):
    ctx, doc, qa = edit(
        tmp_path, people("RUSHES_ONE_SPEAKER_CLIP"), shape, "moves.style=energetic", "moves.max_per_min=20", "moves.min_gap_s=1"
    )
    assert doc["groups"], doc["skipped"]
    holds(ctx, doc, qa)
    looked(qa)
    assert read_artifact(ctx.w("moves.json"), "moves")["moves"]  # a camera move inside a sentence
    speaker = [s for sc in doc["scenes"] for s in sc["shots"] if s["side"] != "none"]
    assert speaker  # framed beside the words
    if shape == "wide":
        for g in doc["groups"]:
            s = next((s for s in speaker if s["f0"] <= g["f0"] < s["f1"]), None)
            if s:
                middle = g["box"][0] + g["box"][2] / 2
                assert (middle < s["face"][0]) if s["side"] == "left" else (middle > s["face"][0] + s["face"][2])


@pytest.mark.slow
@pytest.mark.e2e
@pytest.mark.parametrize("shape", list(SHAPES))
def test_two_speakers(tmp_path, shape):
    ctx, doc, qa = edit(tmp_path, people("RUSHES_TWO_SPEAKERS_CLIP"), shape)
    assert doc["groups"], doc["skipped"]
    holds(ctx, doc, qa)
    looked(qa)
