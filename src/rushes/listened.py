"""Whether an empty transcript means that nobody speaks, or only that nobody listened.

Without a speech recogniser (the optional extra is not installed, or ``transcribe.engine = "none"``) a talk has no words
either. Taken for a film without speech, its voice got no treatment at all, and the first loudness check stopped the
edit of any talk, the sample take's too.

Invariants:
- No words mean no speech only when somebody listened. Test: tests/test_hard_sound.py::test_no_words_mean_no_speech_only_when_somebody_listened
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .artifacts import read_artifact
from .audio import soundrun
from .contract import RushesError
from .media import holds_nothing
from .voice_activity import speech_spans, voice_envelope

STEADY_DB = 6.0  # a voice comes and goes; sound whose level stays within this is a fan, a street or a waterfall


def transcript(words: Path) -> list[dict] | None:
    """`soundrun.transcript`, and None too when there are no words because no recogniser ran and somebody may speak."""
    got = soundrun.transcript(words)
    return None if got == [] and somebody_may_speak(words.parent) else got


def somebody_may_speak(work: Path) -> bool:
    """No recogniser ran on this take, there is something on its sound track, and nothing says that it is no voice: not
    the speech detector where it is installed, nor a level that never changes where it is not."""
    voice = work / "voice.wav"
    try:
        engine = read_artifact(work / "transcribe.json", "transcribe").get("engine")
    except (OSError, RushesError):
        return False
    if engine != "none" or not voice.is_file() or holds_nothing(voice):
        return False
    spans = speech_spans(voice)
    if spans is not None:
        return bool(spans)
    env = voice_envelope(voice)
    return len(env) > 0 and float(np.percentile(env, 95) - np.percentile(env, 10)) > STEADY_DB
