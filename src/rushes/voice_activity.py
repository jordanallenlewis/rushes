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
- A detection shorter than the words gets a second listen. Test: tests/test_made_up_words.py::test_every_line_with_too_little_voice_is_checked_again
- A quiet or far-away voice keeps its words: a line goes only when the detector hears nobody at a normal level either, and
  something else says that it is made up. Test: tests/test_made_up_words.py::test_a_line_goes_only_for_a_second_reason
- Without the detector, or when it hears no speech, the level alone decides, as before. Test: tests/test_voice_activity.py::test_without_a_detector_the_level_decides
- Words over loud sound are made up only by two signs: no voice is heard, and they have no length or say one thing over and
  over. Test: tests/test_loud_moments.py::test_words_over_loud_sound_stay_when_they_may_be_real
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Collection
from pathlib import Path

import numpy as np

from . import edges
from .cut_spans import minus
from .trims import envelope_file, norm
from .util import log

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
# The second look at a line without a voice (``Ear``). Measured on 15 voices in 18 versions each (down to 55 dB quieter, far
# away in a room, under an engine, a fan and a roar) and on engines, crowds, hums and music without a voice.
LOOK_ROOM_S = 1.5  # the detector needs some sound before a word to find its feet
LOOK_LEVEL = 0.1  # the loudest twentieth of the stretch is raised or lowered to this level (-20 dBFS)
LOOK_RUMBLE_HZ = (0, 150, 300)  # and the detector asked again without the rumble under these
LOOK_SURE, LOOK_S = 0.2, 0.3  # a voice is there when it is at least this sure for this long in all
LOUDER_DB = 1.0  # a sound this far over the take's voice, with no voice in it, is what a recogniser makes words up over
STILL_DB, UNDER_DB = 3.0, 10.0  # a stretch whose level stays within this, this far under the voice, is an empty room
NOTHING_DB = -100.0  # there is no sound at all: even the last bit of a 16-bit file is louder
NO_TIME_S, LEAST_S = 0.04, 0.06  # nobody says a word in the first; and the voice of a line lasts the second for every word
MANY = 5  # words from which on impossible times and repeats say something
LINE_GAP_S = 1.0  # a longer pause ends a line, also without a full stop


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


def has_detector() -> bool:
    try:
        import faster_whisper.vad  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def near(words: list[dict], spans: list[tuple[float, float]] | None, pad: float = 0.4) -> list[dict]:
    """The words that lie where a voice was heard: a recogniser invents text over engines, wind and music."""
    if spans is None:
        return words
    ends = [b + pad for _, b in spans]  # both go up: the detector's stretches never overlap
    at = [bisect_right(ends, w["t0"]) for w in words]
    return [w for w, k in zip(words, at) if k < len(spans) and w["t1"] > spans[k][0] - pad]


def _ends(w: dict) -> bool:
    return bool(re.search(r"[.?!…][\"')\]]*$", w["w"]))


def _found(line: list[dict]) -> bool:
    """The aligner found the letters of most words."""
    return sum(bool(w.get("aligned")) for w in line) > len(line) / 2


def spoken(
    words: list[dict],
    spans: list[tuple[float, float]] | None,
    stays: Callable[[list[list[dict]], set[int]], list[bool]] | None = None,
) -> list[dict]:
    """``words`` without what a recogniser made up where nobody speaks. That is a line of its own ("Look at that."). One or
    two words in a sentence that goes on in the voice were said: their times are off, as they often are after a pause. So was
    a line in which the aligner found the letters of most words: the voice was only too quiet for the detector.
    ``stays``: which of the lines without a voice were said all the same (``Ear.stays``); without it none was. It is asked
    about lines without letters that stand among lines with letters too: their places are in the second argument."""
    if spans is None:
        return words
    there = {id(w) for w in near(words, spans)}
    short: set[int] = set()
    if stays is not None:
        short = {
            id(w)
            for line in lines(words)
            if any(id(w) in there for w in line) and too_little_voice(line, spans, words)
            for w in line
        }
        there -= short
    out: list[list[dict]] = []
    lost: list[int] = []  # the places in ``out`` that hold a line without a voice
    doubt: set[int] = set()  # those of them in a stretch in which the aligner found most words
    k = 0
    while k < len(words):
        n = k
        while n < len(words) and (id(words[n]) in there) == (id(words[k]) in there):
            n += 1
        run = words[k:n]
        goes_on = (k > 0 and not _ends(words[k - 1])) or (n < len(words) and not _ends(run[-1]))
        fragment = len(run) <= 2 and goes_on and not any(id(w) in short for w in run)
        if id(run[0]) in there or (stays is None and _found(run)) or fragment:
            out.append(run)
        else:
            parts = lines(run)
            if _found(run):
                doubt |= {len(out) + j for j in range(len(parts))}
            lost += [len(out) + j for j, line in enumerate(parts) if stays is None or id(line[0]) in short or not _found(line)]
            out += parts
        k = n
    said = (
        stays([out[j] for j in lost], {n for n, j in enumerate(lost) if j in doubt})
        if stays is not None and lost
        else [False] * len(lost)
    )
    gone = {j for j, yes in zip(lost, said) if not yes}
    return [w for j, line in enumerate(out) if j not in gone for w in line]


def lines(words: list[dict]) -> list[list[dict]]:
    """``words`` as lines: up to a full stop or a long pause."""
    out: list[list[dict]] = []
    for w in words:
        if out and not _ends(out[-1][-1]) and w["t0"] - out[-1][-1]["t1"] <= LINE_GAP_S:
            out[-1].append(w)
        else:
            out.append([w])
    return out


def in_no_time(line: list[dict]) -> bool:
    """Most words of a longer line last too short for anybody to say them."""
    return len(line) >= MANY and sum(w["t1"] - w["t0"] <= NO_TIME_S for w in line) > len(line) / 2


def over_and_over(line: list[dict]) -> bool:
    """A line that is the same few words again and again ("the data, the data, the data, the data")."""
    said = [re.sub(r"\W", "", w["w"]).casefold() for w in line]
    return any(
        len(said) >= max(MANY, 4 * n) and sum(a == b for a, b in zip(said, said[n:])) >= 0.9 * (len(said) - n)
        for n in range(1, len(said) // 4 + 1)
    )


def too_little_voice(line: list[dict], spans: list[tuple[float, float]], words: list[dict]) -> bool:
    """A brief sound can put every word nearby without lasting long enough for the line."""
    duration = sum(w["t1"] - w["t0"] for w in line)
    if in_no_time(line):
        return voice_beside(line, spans, words) < max(duration, LEAST_S * len(line))
    a, b = line[0]["t0"], max(w["t1"] for w in line)
    first = bisect_right(spans, a, key=lambda s: s[1])
    end = bisect_left(spans, b, key=lambda s: s[0])
    heard = sum(y - x for x, y in spans[first:end])
    return heard + 1e-6 < duration


def voice_beside(line: list[dict], spans: list[tuple[float, float]], words: list[dict], pad: float = 0.4) -> float:
    """How long the voice is that touches a line and has no other words: all of it, since a sentence written into one instant
    was said around it. The times of ``words`` are taken a little wide: a voice sounds on between two of them."""
    a, b = line[0]["t0"] - pad, max(w["t1"] for w in line) + pad
    own = {id(w) for w in line}
    others = [(w["t0"] - 0.15, w["t1"] + 0.15) for w in words if id(w) not in own]
    return sum(y - x for x, y in minus([s for s in spans if s[0] < b and a < s[1]], others))


class Ear:
    """A second look at the lines where the detector heard nobody (``spans``) in the sound of ``path``.

    The detector follows a voice at a usual level. One across the room, or a recording made too quietly, it can miss from
    the first word to the last, and a recogniser reads both. So it is asked again about such a line, with the sound raised
    to a usual level and the rumble taken out. Where it still hears nobody, that alone deletes nothing: the line goes when
    the aligner looked for its letters in vain, when nobody can say it in that time, when it is one phrase over and over,
    when the sound there is louder than the voice of the take, when nothing at all moves in it, or when nobody is heard in
    the whole recording."""

    def __init__(self, path: Path, spans: list[tuple[float, float]] | None):
        self.path, self.spans = path, spans
        self._y: np.ndarray | None = None
        self._voice: float | None = None

    def spoken(self, words: list[dict]) -> list[dict]:
        return spoken(words, self.spans, self.stays)

    @property
    def y(self) -> np.ndarray:
        if self._y is None:
            self._y = _samples(self.path)
        return self._y

    def _levels(self, a: float, b: float) -> np.ndarray:
        n = RATE // 20
        x = self.y[int(max(0.0, a) * RATE) : int(b * RATE)]
        x = x[: len(x) // n * n].reshape(-1, n)
        return 10 * np.log10(np.mean(x**2, axis=1) + 1e-12)

    def voice(self) -> float:
        """The level of the voice in this recording (dB)."""
        if self._voice is None:
            parts = [self._levels(a, b) for a, b in self.spans or []]
            loud = np.concatenate(parts) if parts else np.zeros(0)
            self._voice = float(np.median(loud)) if len(loud) else -np.inf
        return self._voice

    def heard(self, a: float, b: float, pad: float = 0.4) -> float:
        """For how long a voice is heard from ``a`` to ``b`` at a usual level (s), at best over ``LOOK_RUMBLE_HZ``."""
        from scipy.signal import butter, sosfilt  # noqa: PLC0415

        try:
            from faster_whisper.vad import get_vad_model  # noqa: PLC0415
        except ImportError:
            return 0.0
        model, frame, best = get_vad_model(), 512, 0.0
        first = int(max(0.0, a - LOOK_ROOM_S) * RATE)
        part = self.y[first : int((b + LOOK_ROOM_S) * RATE)]
        if len(part) < frame:
            return 0.0
        i, j = (max(0, int((t * RATE - first) / frame)) for t in (a - pad, b + pad))
        for low in LOOK_RUMBLE_HZ:
            x = sosfilt(butter(4, low, "high", fs=RATE, output="sos"), part) if low else part
            n = RATE * 30 // 1000
            level = np.percentile(np.sqrt(np.mean(x[: len(x) // n * n].reshape(-1, n) ** 2, axis=1)), 95)
            x = np.clip(x * (LOOK_LEVEL / (level + 1e-7)), -1.0, 1.0).astype(np.float32)
            sure = np.asarray(model(np.pad(x, (0, -len(x) % frame)))).ravel()
            best = max(best, float((sure[i : j + 1] > LOOK_SURE).sum()) * frame / RATE)
        return best

    def stays(self, found: list[list[dict]], doubt: Collection[int] = ()) -> list[bool]:
        """Which of these lines without a voice were said all the same. ``doubt``: the places of those that stand among lines
        the aligner found: a voice too quiet for the detector is there, so only sound louder than the voice takes them out."""
        heard = [self.heard(line[0]["t0"], max(w["t1"] for w in line)) for line in found]
        nobody = not self.spans and max(heard, default=0.0) < LOOK_S
        long = [s >= max(LOOK_S, LEAST_S * len(line)) for s, line in zip(heard, found)]  # long enough for its words
        loud = [self._level(line) >= self.voice() + LOUDER_DB for line in found]
        gone = [not _found(line) and (loud[n] if n in doubt else nobody or self._made_up(line)) for n, line in enumerate(found)]
        if self.spans and self.voice() <= NOTHING_DB:
            gone = [out and not near(line, self.spans, pad=0) for line, out in zip(found, gone)]
        if any(not yes and not out for yes, out in zip(long, gone)):
            log("Some words were hard to hear, so they were kept.")
        return [yes or not out for yes, out in zip(long, gone)]

    def _level(self, line: list[dict]) -> float:
        level = self._levels(line[0]["t0"], max(w["t1"] for w in line))
        return float(np.median(level)) if len(level) else -np.inf

    def _made_up(self, line: list[dict]) -> bool:
        """What says of a line without a voice that nobody said it."""
        if any("aligned" in w for w in line) or in_no_time(line) or over_and_over(line):  # most letters were not found
            return True
        level = self._levels(line[0]["t0"], max(w["t1"] for w in line))
        if not len(level):
            return False
        mid, even = float(np.median(level)), np.percentile(level, 95) - np.percentile(level, 5) <= STILL_DB
        empty = np.percentile(level, 95) <= NOTHING_DB or (even and mid <= self.voice() - UNDER_DB)
        return bool(empty or mid >= self.voice() + LOUDER_DB)


def voiced(words: list[dict], spans: list[tuple[float, float]] | None, pad: float = 0.4) -> list[dict]:
    """``near``, and none at all in a file with too little voice for speech."""
    return [] if spans is not None and sum(b - a for a, b in spans) < SPEECH_MIN_S else near(words, spans, pad)


def made_up(words: list[dict], sents: list[dict], heard: list[dict], loud: list[tuple[float, float]]) -> set[int]:
    """The ids of sentences a recogniser made up over an engine or a crowd, in a transcript ``Ear`` did not look through
    (a supplied or an older one). ``heard``: the words with a voice under them (``near``); ``loud``: the loud moments. That
    no voice is heard is not enough, since a real one far away can be missed: the sentences in a row in one moment must
    also have words of almost no length, or say the same phrase again and again. A line in which the aligner found the
    letters of most words was said."""
    known = {w["i"] for w in heard}
    out: set[int] = set()
    for a, b in loud:
        row = []
        for s in sents:
            said = words[s["w0"] : s["w1"] + 1]
            if not said or _found(said) or any(w["i"] in known for w in said):
                continue
            if min(b, said[-1]["t1"]) - max(a, said[0]["t0"]) >= (said[-1]["t1"] - said[0]["t0"]) / 2:
                row.append((s["id"], said, tuple(norm(w["w"]) for w in said)))
        short = [w["t1"] - w["t0"] <= NO_LENGTH_S for _, said, _ in row for w in said]
        if len(short) >= NO_LENGTH_WORDS and sum(short) >= NO_LENGTH_SHARE * len(short):
            out |= {sid for sid, said, _ in row if sum(w["t1"] - w["t0"] <= NO_LENGTH_S for w in said) > len(said) / 2}
        phrases = [text for _, _, text in row]
        again = {text for text in phrases if len(text) >= PHRASE_WORDS and phrases.count(text) >= SAID_AGAIN}
        out |= {sid for sid, said, text in row if text in again or over_and_over(said)}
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
