"""The storyboard and the full edit hear the same words (rushes.hearing, #1016)."""

import json
import os
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import align, hearing
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines import asr
from rushes.stages import transcribe as T
from rushes.storyboard import read
from tests.test_plan_package_text import _ctx

RATE = 16000
SAID = "The bridge was closed for nine years and nobody could say why.".split()


def _voice(seconds, seed):
    """Sound that is unlike any other seed's: noise whose level goes up and down."""
    rng = np.random.default_rng(seed)
    level = np.interp(np.arange(int(seconds * RATE)), np.arange(0, seconds + 1, 0.25) * RATE, rng.random(int(seconds * 4) + 4))
    x = np.convolve(rng.standard_normal(len(level)), np.ones(8) / 8, "same")
    return (0.3 * level * x).astype("float32")


@pytest.fixture
def take(tmp_path, monkeypatch):
    """A take of recordings and a recogniser that hears ``said`` in every sound; ``asked`` counts how often it ran."""
    ctx = _ctx(tmp_path)
    asked, said = [], {"words": SAID}

    def recognise(self, req, ctx):
        asked.append(req)
        words = [{"w": w, "t0": 0.5 + 0.3 * k, "t1": 0.7 + 0.3 * k} for k, w in enumerate(said["words"])]
        return asr.AsrRes(words, "en", version="1")

    engine = type("Fake", (), {"run": recognise})
    monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: engine(), raising=False)
    monkeypatch.setattr(T, "asr_engine", lambda ctx, sidecar=True: "faster-whisper")
    monkeypatch.setattr(T, "align_mode", lambda ctx, engine, exact=False: ("none", "not in this test"))
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: [(0.4, 4.4)])
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [(0.5, 4.3)])
    return ctx, asked, said


def _record(ctx, **sounds):
    for name, x in sounds.items():
        sf.write(ctx.take / f"{name}.wav", x, RATE)


def _look(ctx):
    for path in sorted(ctx.take.glob("*.wav")):
        row = read.look_at_file(path, ctx.take, ctx.take / "_rushes" / "hashes.json", ctx.take / "_rushes" / read.LOOK_DIR)
        read.hear_words(row, ctx.for_stage("storyboard"), 1)


def _edit(ctx, voice, **ingest):
    sf.write(ctx.w("voice.wav"), voice, RATE)
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(ctx.take / "a.wav"), "duration": len(voice) / RATE,
                                                    "width": 1280, "height": 720, "fps": 25.0, **ingest})  # fmt: skip
    ctx = ctx.for_stage("transcribe")
    T.transcribe(ctx)
    return read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("transcribe.json"), "transcribe")


def test_the_full_edit_takes_the_storyboards_transcript(take):
    ctx, asked, _ = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    _look(ctx)
    words, record = _edit(ctx, voice)
    assert len(asked) == 1 and asked[0].all_threads
    assert [w["w"] for w in words] == SAID and record["from"] == "storyboard" and "heard_more" not in record
    assert not any(k.startswith("_") for w in words for k in w)


def test_only_the_same_sound_and_settings_are_reused(take):
    ctx, asked, _ = take
    _record(ctx, a=_voice(6, 1))
    _look(ctx)
    _, record = _edit(ctx, _voice(6, 2))  # another track or another microphone
    assert len(asked) == 2 and "from" not in record
    ctx.profile.values["transcribe.vocabulary"] = ["Rushes"]
    _, record = _edit(ctx, _voice(6, 1))
    assert len(asked) == 3 and "from" not in record


def test_what_the_edit_hears_in_addition_is_named(take, monkeypatch):
    ctx, _, said = take
    _record(ctx, a=_voice(6, 1))
    _look(ctx)
    ctx.profile.values["transcribe.vocabulary"] = ["Rushes"]
    said["words"] = [*SAID, "We", "uh,", "measured", "it."]
    notices = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg, **k: notices.append(msg))
    _, record = _edit(ctx, _voice(6, 1))
    assert [m["words"] for m in record["heard_more"]] == ["We measured it."]
    assert 'The edit heard words the storyboard does not have: "We measured it." at 0:04' in notices


def test_joined_clips_take_each_clips_transcript_at_its_place(take):
    ctx, asked, _ = take
    a, b = _voice(6, 1), _voice(6, 2)
    _record(ctx, a=a, b=b)
    _look(ctx)
    late = np.concatenate([a, np.zeros(800, "float32"), b])  # a joined file holds a little more than the clips
    clips = [{"file": "a.wav", "t0": 0.0, "t1": 6.0}, {"file": "b.wav", "t0": 6.0, "t1": 12.0}]
    words, record = _edit(ctx, late, clips=clips)
    assert len(asked) == 2 and record["from"] == "storyboard" and len(words) == 2 * len(SAID)
    assert words[len(SAID)]["t0"] == pytest.approx(6.55, abs=0.002)
    assert [w["i"] for w in words] == list(range(len(words)))


def test_a_word_heard_as_another_is_no_addition():
    row = lambda text: [{"w": w, "t0": k, "t1": k + 0.5} for k, w in enumerate(text.split())]  # noqa: E731
    assert hearing.added(row("the red boats"), row("the uh read boats")) == []
    assert hearing.added([], []) == []
    assert hearing.added(row("the boats"), row("the red boats")) == [{"t0": 1, "t1": 1.5, "words": "red"}]


# ------------------------------------------------------------------------------- the real recogniser on known speech
def _script():
    text = Path("scripts/make_sample_take.py").read_text(encoding="utf-8")
    lines = re.findall(r'^    \("(.*?)", [\d.]+\),$', text, re.M)
    return [t for t in (re.sub(r"[^a-z]", "", w) for w in " ".join(lines).lower().replace("levelled", "leveled").split()) if t]


@pytest.mark.slow
@pytest.mark.skipif(not os.environ.get("RUSHES_REAL_ASR"), reason="set RUSHES_REAL_ASR=1: needs the speech models")
def test_the_sample_take_is_heard_whole_and_the_same_every_time(tmp_path):
    """Three storyboards of the bundled take and its full transcript: the same words, and every word of its script."""
    pytest.importorskip("faster_whisper")
    if align.readiness() is not None:
        pytest.skip("needs the word aligner")
    heard = []
    for k in range(3):
        ctx = _ctx(tmp_path, f"take{k}")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", "examples/sample-take/take.mp4", "-ac", "1", str(ctx.take / "a.wav")],
                       check=True)  # fmt: skip
        row = read.look_at_file(ctx.take / "a.wav", ctx.take, tmp_path / f"m{k}.json", tmp_path / f"look{k}")
        got = read.hear_words(row, ctx.for_stage("storyboard"), 1 + k)
        assert got["unclear"] == []
        heard.append(json.dumps(got["words"]))
    assert heard[0] == heard[1] == heard[2]
    words = [re.sub(r"[^a-z]", "", w["w"].lower()) for w in json.loads(heard[0])]
    same = SequenceMatcher(None, _script(), words, autojunk=False).get_matching_blocks()
    assert sum(b.size for b in same) == len(_script())
