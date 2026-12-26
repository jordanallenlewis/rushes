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
- Where something much louder than the voice hides it, that nobody is heard proves nothing: the line stays in the transcript
  and is asked about. Test: tests/test_one_speech_rule.py::test_a_line_the_noise_hides_is_not_lost_on_the_way_to_the_cut
- Without the detector, or when it hears no speech, the level alone decides, as before. Test: tests/test_voice_activity.py::test_without_a_detector_the_level_decides
- A sentence over loud sound is made up only when no voice is heard and it is the recogniser's own hint written back
  (``rushes.primers``). Anything less is doubted, never taken out. Test: tests/test_loud_moments.py::test_real_words_over_loud_sound_stay_and_are_listed
- Doubtful lines alone set no voice level. Test: tests/test_one_speech_rule.py::test_a_doubtful_line_alone_does_not_shorten_the_action
- Quiet footage around a short roar does not make it speech. Test: tests/test_voice_activity.py::test_a_short_roar_in_a_long_recording_is_not_the_voice
- No detector is not the same as nobody heard. Test: tests/test_loud_moments.py::test_without_a_detector_nothing_is_left_out
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import edges
from .loud_moments import LEAST_S, OVER_QUIET_DB
from .primers import written_back
from .trims import envelope_file

SPEECH_MIN_S = 1.5  # less voice than this in a file is no speech
RATE = 16000  # the detector's own rate
THRESHOLD = 0.45  # a little under Silero's usual 0.5: a doubtful frame stays voice, so a cut-off word is still caught
RELEASE = 0.4  # Silero's usual 0.3 keeps a sentence going up to 0.2 s into a loud background
PAD_BEFORE_S, PAD_AFTER_S = 0.1, 0.05  # a word's soft first sound comes before the detector is sure
QUIET_DB = -45.0  # at or under this `edges.floor_db` never takes an even level for a voice that goes on throughout
LOUD_S = 0.3  # the sound outside the speech counts as a loud background from this much of it in all ...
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


def beside(t0: float, t1: float, loud: Sequence[tuple[float, float]]) -> bool:
    """Whether a line lies in a loud moment or reaches to one: no voice under it proves nothing there."""
    return any(t0 < b + NEAR_S and t1 > a - NEAR_S for a, b in loud)


def spoken(words: list[dict], spans: list[tuple[float, float]] | None, loud: Sequence[tuple[float, float]] = ()) -> list[dict]:
    """``words`` without what a recogniser made up where nobody speaks. That is a line of its own ("Look at that."). One or
    two words in a sentence that goes on in the voice were said: their times are off, as they often are after a pause. So was
    a line in which the aligner found the letters of most words: the voice was only too quiet for the detector. A line at a
    ``loud`` moment stays as well: the detector misses real voices under an engine, so ``made_up`` judges it later."""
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
        else:
            while run:
                line = run[: next((j for j, w in enumerate(run) if ends(w)), len(run)) + 1]
                out += line if beside(line[0]["t0"], line[-1]["t1"], loud) else []
                run = run[len(line) :]
        k = n
    return out


def hinted(words: list[dict], sents: list[dict], lang: str) -> set[int]:
    """The ids of the sentences that are surely the recogniser's own hint written back (``rushes.primers``)."""
    return {sents[k]["id"] for k in written_back([words[s["w0"] : s["w1"] + 1] for s in sents], lang)}


def over_noise(path: Path, words: list[dict], sents: list[dict]) -> set[int]:
    """The ids of the sentences that lie over sound as loud as the loud part of the file, when that is no quiet room: where nobody is
    heard at all there is no voice to measure a loud moment against."""
    env = envelope_file(path, edges.HOP)
    top = float(np.percentile(env, 90)) if len(env) else -120.0
    if top <= QUIET_DB:
        loud = env[env > max(QUIET_DB, top + OVER_QUIET_DB)]
        if len(loud) * edges.HOP < LEAST_S:
            return set()
        top = float(np.percentile(loud, 90))
    out = set()
    for s in sents:
        ws = words[s["w0"] : s["w1"] + 1]
        if ws:
            under = env[int(ws[0]["t0"] / edges.HOP) : int(ws[-1]["t1"] / edges.HOP) + 1]
            if len(under) and float(np.median(under)) >= top - AS_LOUD_DB:
                out.add(s["id"])
    return out


class Voice(NamedTuple):
    words: list[dict]  # the words that are the voice a loud moment is measured against
    nobody: set[int]  # sentences over noise in a recording in which nobody is heard and no line is softer
    hint: set[int]  # those of them that are the recogniser's own hint


def voice_of(path: Path, words: list[dict], sents: list[dict], heard: list[dict], lang: str) -> Voice:
    """``heard``: the words with a voice under them (``near``). Where the detector hears nobody, the voice is what does not lie
    over something loud, if anything does not."""
    if heard or not words:
        return Voice(heard, set(), set())
    over = over_noise(path, words, sents)
    hint = over & hinted(words, sents, lang)
    softer = [w for s in sents if s["id"] not in over for w in words[s["w0"] : s["w1"] + 1]]
    return Voice(softer, set() if softer else over, hint)


AS_LOUD_DB = 10.0
NEAR_S = 1.0  # a recogniser puts made-up words a little beside the sound it made them of
DOUBTED = "no voice can be heard there, only something loud"
NOBODY = "no voice can be heard in the whole recording"
FROM_THE_HINT = "they are the hint Rushes gives the speech recogniser, so perhaps nobody said them"


def made_up(
    words: list[dict], sents: list[dict], heard: list[dict], loud: list[tuple[float, float]], lang: str
) -> tuple[set[int], dict[int, str]]:
    """``(made up, doubted)``: the ids of the sentences a recogniser surely made up over something loud, and the ones it
    may have made up, each with why. ``heard``: the words with a voice under them (``voice_of``); ``loud``: the loud moments.

    That no voice is heard is no proof: the detector misses real ones about 10 dB under an engine that the recogniser
    still writes down. Nor are words of no length (the aligner gives them to real words in noise) or a line that comes
    again (a chant). Sentences are left out only when they are also the recogniser's own hint written back."""
    known = {w["i"] for w in heard}
    said = [words[s["w0"] : s["w1"] + 1] for s in sents]

    def unheard(ws: list[dict], near: bool = False) -> bool:
        """No voice under it, and at least half of it inside a loud moment (``near``: it reaches to one)."""
        if not ws or any(w["i"] in known for w in ws):
            return False
        t0, t1 = ws[0]["t0"], ws[-1]["t1"]
        if near:
            return beside(t0, t1, loud)
        return any(min(b, t1) - max(a, t0) >= (t1 - t0) / 2 for a, b in loud)

    def moment(ws: list[dict]) -> int:
        mid = (ws[0]["t0"] + ws[-1]["t1"]) / 2
        return min(range(len(loud)), key=lambda k: max(loud[k][0] - mid, mid - loud[k][1]))

    alone = [unheard(ws) for ws in said]
    out: set[int] = set()
    k = 0
    while k < len(sents):  # neighbours count together only in one loud moment with no voice under any of them
        end = k
        while end < len(sents) and alone[end] and moment(said[end]) == moment(said[k]):
            end += 1
        out |= {sents[k + j]["id"] for j in written_back(said[k:end], lang)}
        k = max(end, k + 1)
    doubted = {sents[j]["id"]: FROM_THE_HINT for j in written_back(said, lang)}
    doubted |= {s["id"]: DOUBTED for s, ws in zip(sents, said) if s["id"] not in doubted and unheard(ws, near=True)}
    return out, {sid: why for sid, why in sorted(doubted.items()) if sid not in out}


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
