"""Speech or steady background: the voice's level envelope with the background taken out, when level cannot tell them apart.

``rushes.edges`` reads where a voice starts and stops from its level alone. That works in a room, and fails on a take
with a loud, steady background (a cabin, a street, a fan, a compressed feed): the sound between the sentences lies only
a few dB under the speech, so it reads as voice and a clean ending as one that is cut off. Silero VAD, which ships
inside faster-whisper (MIT, on the CPU), hears the difference.

Invariants:
- A take whose pauses are quiet keeps its own envelope, sample for sample. Test: tests/test_voice_activity.py::test_quiet_pauses_change_nothing
- Steady background between the sentences never reads as voice. Test: tests/test_voice_activity.py::test_steady_background_is_not_voice
- What was taken out is quiet for every later reading of the envelope too, also when it is most of the take.
  Test: tests/test_voice_activity.py::test_a_few_words_beside_a_long_roar_leave_a_quiet_start
- A line made up where nobody speaks goes; a word of a spoken sentence stays, also at a wrong time. Test: tests/test_voice_activity.py::test_only_lines_nobody_said_are_left_out
- Without the detector, or when it hears no speech, the level alone decides, as before. Test: tests/test_voice_activity.py::test_without_a_detector_the_level_decides
- Words over loud sound are made up only by two signs: no voice is heard, and they have no length or say one thing over and
  over. Test: tests/test_loud_moments.py::test_words_over_loud_sound_stay_when_they_may_be_real
"""

from __future__ import annotations

import re
from bisect import bisect_right
from pathlib import Path

import numpy as np

from . import edges
from .trims import envelope_file, norm

SPEECH_MIN_S = 1.5  # less voice than this in a file is no speech
RATE = 16000  # the detector's own rate
THRESHOLD = 0.45  # a little under Silero's usual 0.5: a doubtful frame stays voice, so a cut-off word is still caught
RELEASE = 0.4  # Silero's usual 0.3 keeps a sentence going up to 0.2 s into a loud background
PAD_BEFORE_S, PAD_AFTER_S = 0.1, 0.05  # a word's soft first sound comes before the detector is sure
QUIET_DB = -45.0  # at or under this `edges.floor_db` never takes an even level for a voice that goes on throughout
LOUD_S = 0.3  # the sound outside the speech counts as a loud background from this much of it in all ...
NO_LENGTH_S = 0.06  # nobody says a word in less (made-up ones: 0.02), but rough times give real words no length too ...
NO_LENGTH_WORDS, NO_LENGTH_SHARE = 10, 0.8  # ... up to 6 of 10 in a row, measured: so it takes this many, most of them
SAID_AGAIN, PHRASE_WORDS = 3, 3  # one phrase of so many words, this often in a row: "Go! Go! Go!" may be a real shout
LOUD_SHARE = 0.25  # ... and this share: a quiet room's breaths and soft word ends stay under it (about 0.15 measured)


def _samples(path: Path) -> np.ndarray:
    import soundfile as sf  # noqa: PLC0415
    from scipy.signal import resample_poly  # noqa: PLC0415

    parts = []
    rate = sf.info(str(path)).samplerate
    for block in sf.blocks(str(path), blocksize=rate * 60, dtype="float32", always_2d=True):  # never a long take at 48 kHz
        mono = block.mean(axis=1)
        parts.append(mono if rate == RATE else resample_poly(mono, RATE, rate).astype(np.float32))
    return np.concatenate(parts) if parts else np.zeros(0, np.float32)


def speech_spans(path: Path) -> list[tuple[float, float]] | None:
    """Where someone speaks (seconds), or ``None`` without faster-whisper's detector."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: PLC0415
    except ImportError:
        return None
    opts = VadOptions(threshold=THRESHOLD, neg_threshold=RELEASE, min_silence_duration_ms=100, speech_pad_ms=0)
    return [(s["start"] / RATE, s["end"] / RATE) for s in get_speech_timestamps(_samples(path), opts)]


def near(words: list[dict], spans: list[tuple[float, float]] | None, pad: float = 0.4) -> list[dict]:
    """The words that lie where a voice was heard: a recogniser invents text over engines, wind and music."""
    if spans is None:
        return words
    ends = [b + pad for _, b in spans]  # both go up: the detector's stretches never overlap
    at = [bisect_right(ends, w["t0"]) for w in words]
    return [w for w, k in zip(words, at) if k < len(spans) and w["t1"] > spans[k][0] - pad]


def spoken(words: list[dict], spans: list[tuple[float, float]] | None) -> list[dict]:
    """``words`` without what a recogniser made up where nobody speaks. That is a line of its own ("Look at that."). One or
    two words in a sentence that goes on in the voice were said: their times are off, as they often are after a pause. So was
    a line in which the aligner found the letters of most words: the voice was only too quiet for the detector."""
    if spans is None:
        return words
    there = {id(w) for w in near(words, spans)}
    ends = lambda w: bool(re.search(r"[.?!…][\"')\]]*$", w["w"]))  # noqa: E731
    out: list[dict] = []
    k = 0
    while k < len(words):
        n = k
        while n < len(words) and (id(words[n]) in there) == (id(words[k]) in there):
            n += 1
        run = words[k:n]
        goes_on = (k > 0 and not ends(words[k - 1])) or (n < len(words) and not ends(run[-1]))
        found = sum(bool(w.get("aligned")) for w in run) > len(run) / 2
        if id(run[0]) in there or found or (len(run) <= 2 and goes_on):
            out += run
        k = n
    return out


def voiced(words: list[dict], spans: list[tuple[float, float]] | None, pad: float = 0.4) -> list[dict]:
    """``near``, and none at all in a file with too little voice for speech."""
    return [] if spans is not None and sum(b - a for a, b in spans) < SPEECH_MIN_S else near(words, spans, pad)


def made_up(words: list[dict], sents: list[dict], heard: list[dict], loud: list[tuple[float, float]]) -> set[int]:
    """The ids of sentences a recogniser made up over an engine or a crowd. ``heard``: the words with a voice under them
    (``voiced``); ``loud``: the loud moments. That no voice is heard is not enough, since a real one far away can be missed:
    the sentences in a row in one moment must also have words of almost no length, or say the same phrase again and again."""
    known = {w["i"] for w in heard}
    out: set[int] = set()
    for a, b in loud:
        row = []
        for s in sents:
            said = words[s["w0"] : s["w1"] + 1]
            inside = min(b, said[-1]["t1"]) - max(a, said[0]["t0"]) if said else 0.0
            if said and inside >= (said[-1]["t1"] - said[0]["t0"]) / 2 and not any(w["i"] in known for w in said):
                row.append((s["id"], said, tuple(norm(w["w"]) for w in said)))
        short = [w["t1"] - w["t0"] <= NO_LENGTH_S for _, said, _ in row for w in said]
        if len(short) >= NO_LENGTH_WORDS and sum(short) >= NO_LENGTH_SHARE * len(short):
            out |= {sid for sid, _, _ in row}
            continue
        phrases = [text for _, _, text in row]
        out |= {sid for sid, _, text in row if len(text) >= PHRASE_WORDS and phrases.count(text) >= SAID_AGAIN}
    return out


def without_background(env: np.ndarray, spans: list[tuple[float, float]] | None, hop: float = edges.HOP) -> np.ndarray:
    """``env`` with everything outside ``spans`` at one quiet level, when that background is loud enough to read as
    voice; else ``env`` itself. At the room's own level a take with little speech was mostly one even level, which
    `edges.floor_db` reads as someone talking throughout: its floor fell 25 dB and the room became the voice."""
    if not spans or not len(env):
        return env
    speech = np.zeros(len(env), bool)
    for a, b in spans:
        speech[max(0, int((a - PAD_BEFORE_S) / hop)) : int(np.ceil((b + PAD_AFTER_S) / hop))] = True
    floor = edges.speech_relative_floor(env)
    loud = env[~speech] > floor + edges.VOICED_DB  # what the level alone would take for a voice
    if loud.sum() * hop < LOUD_S or loud.mean() < LOUD_SHARE:
        return env
    return np.where(speech, env, min(floor, QUIET_DB))


def voice_envelope(path: Path, hop: float = edges.HOP) -> np.ndarray:
    """The level envelope of the voice in ``path``: ``rushes.trims.envelope_file`` without a loud steady background."""
    env = envelope_file(path, hop)
    return without_background(env, speech_spans(path), hop)
