"""End-to-end: the CC0 sample take through every stage on CPU, then the cache behaviour."""

import json
import os
from pathlib import Path

import jsonschema
import pytest

from rushes.artifacts import read_artifact
from rushes.cli import main
from rushes.media import count_frames
from rushes.pipeline import Ctx, load_state, run
from rushes.profiles import load

from .conftest import PHONE_TAGS, SAMPLE_SET, has_ffmpeg

pytestmark = [pytest.mark.e2e, pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")]


def test_shortening_a_copy_leaves_the_finished_sample_intact(sample_run, _sample_run_base):
    master = sample_run.out / "out/master.mp4"
    original = _sample_run_base / "out/out/master.mp4"
    assert not master.samefile(original)
    assert master.stat().st_mtime_ns == original.stat().st_mtime_ns
    assert master.read_bytes() == original.read_bytes()
    sample_run.cut_sentences(start=2)
    cut = json.loads((sample_run.take / "edits.json").read_text())["cut"]
    assert cut and min(cut) == 2 and not (_sample_run_base / "take/edits.json").exists()
    master.write_bytes(b"damaged")
    assert original.stat().st_size > master.stat().st_size


@pytest.mark.budget
def test_sample_take_end_to_end(sample_run):
    out = sample_run.out
    assert sample_run.rc == 0 and sample_run.envelope["ok"], sample_run.envelope.get("error")
    # DoD v0.2: the sample take end to end on CPU in <= 120 s on CI (CI runs budget tests alone, after the parallel suite).
    # RUSHES_E2E_BUDGET_S raises the limit on a shared, already loaded machine (CI sets it only on the self-hosted pool).
    budget = float(os.environ.get("RUSHES_E2E_BUDGET_S") or "120")
    assert 0 < sample_run.seconds <= budget, f"sample take took {sample_run.seconds:.1f} s (budget {budget:.0f} s)"
    qa = json.loads((out / "out" / "qa.json").read_text())
    assert qa["pass"], qa["failed"]
    tone = qa["info"]["tone"]
    boom = tone["voice"]["sub150_ratio"] <= tone["limits"]["max_boom"] or tone["delta"]["sub150_ratio"] <= 1.0
    bell = read_artifact(out / "work" / "audio.json", "audio")["stages"]["warmth"]["bell_db"]
    assert qa["gates"]["boom"] and boom, {"bell_db": bell, "tone": tone}
    edl = json.loads((out / "work" / "edl.json").read_text())
    schema = Path(__file__).resolve().parents[1] / "src" / "rushes" / "data" / "schema" / "artifacts" / "edl.json"
    jsonschema.validate(edl, json.loads(schema.read_text()))
    assert sum(p["f1"] - p["f0"] for p in edl["pieces"]) == round(edl["runtime"] * edl["out_fps"])
    pad = round(float(edl.get("lead_pad_s") or 0) * edl["out_fps"])  # the held lead-in picture in front of the edit
    assert count_frames(out / "out" / "master.mp4") == sum(p["f1"] - p["f0"] for p in edl["pieces"]) + pad  # frame-exact
    assert qa["gates"]["frame_count"]
    # PF7/PF8: YouTube long-form loudness from the platform file, measured on the delivered master; stereo AAC
    from rushes.media import audio_streams, probe

    loud = qa["info"]["loudness"]
    assert loud["target"] == -14.0 and abs(loud["I"] - -14.0) <= 0.5 and loud["TP"] <= -1.0, loud
    a = audio_streams(probe(out / "out" / "master.mp4"))[0]
    assert int(a["channels"]) == 2 and a["codec_name"] == "aac", a
    assert edl["runtime"] < edl["source_duration"] * 0.75  # pauses, retakes, filler and editor talk removed
    assert {2, 4, 6} <= set(edl["cut_sentences"])  # the false start, "Um." and "let me say that again"
    meta = json.loads((out / "out" / "meta.json").read_text())
    assert meta["status"]["privacyStatus"] == "private"
    for f in ("master.mp4", "captions.srt", "captions.vtt", "thumbnail_1.jpg", "short_1.mp4", "contact.jpg"):
        assert (out / "out" / f).exists(), f

    # second run: everything cached
    prof = load("talking-head", hardware="cpu", overrides=SAMPLE_SET)
    ctx = Ctx(take=sample_run.take, outdir=out, profile=prof)
    before = load_state(ctx)["stages"]
    assert run(ctx)
    after = load_state(ctx)["stages"]
    assert all(after[k]["at"] == before[k]["at"] for k in before)

    # change one captions key: words/cut/audio stay cached, captions and the master after it re-run
    prof2 = load("talking-head", hardware="cpu", overrides=[*SAMPLE_SET, "captions.max_chars=20"])
    ctx2 = Ctx(take=sample_run.take, outdir=out, profile=prof2)
    assert run(ctx2, stop="render")
    st = load_state(ctx2)["stages"]
    for k in ("ingest", "transcribe", "retakes", "plan", "cut", "audio"):
        assert st[k]["at"] == after[k]["at"], f"{k} should be cached"
    assert st["captions"]["key"] != after["captions"]["key"] and st["render"]["key"] != after["render"]["key"]


def test_no_output_repeats_what_the_phone_wrote_into_the_take(sample_run):
    """Every file under out/, whatever makes it: a new output is covered the day it is added."""
    marks = [v.encode() for v in PHONE_TAGS.values()]
    take = (sample_run.take / "take.mp4").read_bytes()
    assert all(m in take for m in marks)
    files = [f for f in (sample_run.out / "out").rglob("*") if f.is_file()]
    assert sample_run.out / "out" / "master.mp4" in files
    assert [f.name for f in files if any(m in f.read_bytes() for m in marks)] == []


def test_publish_dry_run_is_private(sample_run):
    take, out = sample_run.take, sample_run.out
    assert main(["publish", str(take), "--hardware", "cpu", "--out", str(out), "--dry-run"]) == 0
    assert main(["publish", str(take), "--hardware", "cpu", "--out", str(out), "--dry-run", "--privacy", "public"]) == 4
