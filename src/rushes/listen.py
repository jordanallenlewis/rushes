"""Two witnesses for what a viewer hears (#561): the sound itself, and the speech recogniser.

A recogniser alone cries wolf: it skips words, invents words in a pause and gives times that are off by half a second.
So the sound is measured first. The level of the recording (``work/voice.wav``) along the cut list says what the
finished video must sound like. ``screen`` marks the places where that does not hold: a cut that runs through a sounding
voice, a voice without a planned word, a word whose sound is gone, a caption with other words than the plan. Only those
places are read by the recogniser (``windows``). Where it misses a word, or stays silent about a voice, it is asked a
second time (``doubts``): the same words from the uncut recording, or that voice alone. This is a reading of its own, as
a recogniser fills a gap with words it hears a few seconds later. ``judge`` reports what both witnesses agree on, and
``repairs`` says where the cut has to go instead (``rushes.moved_cuts`` moves it).

An edit without such a place costs no recogniser at all. Everything here is pure: levels are dBFS per 10 ms
(``trims.envelope``), times are seconds, in edit time unless a name says ``src``.

Invariants:
- A finding needs both witnesses. Tests: tests/test_listen.py::test_a_word_the_recogniser_skips_is_no_finding,
  tests/test_listen.py::test_a_cut_through_the_voice_that_is_still_understood_is_no_finding
- A part without its voice is held against the rest of the video, never against itself.
  Test: tests/test_listen.py::test_a_whole_part_without_its_voice_is_one_finding
- A word the recogniser cannot read in the uncut recording either is never called cut off.
  Test: tests/test_listen.py::test_a_word_not_understood_in_the_recording_either_is_no_finding
"""

from __future__ import annotations

import difflib
import re
from bisect import bisect_left, bisect_right
from collections.abc import Sequence

import numpy as np

from .align import spell_number
from .edges import VOICED_DB, local_floor, onset_back, speech_relative_floor, voice_end
from .moved_cuts import spoken
from .trims import sound_span
from .util import mmss

HOP = 0.01
VOICE_DB = 10.0  # voice is this much over the quiet around it ...
FAINT_DB = 28.0  # ... and at most this far under the speech's own level (its 90th percentile); a full voice: LOUD_DB
LOUD_DB = 20.0
EDGE_S = 0.08  # a word's inner silence (the closed mouth of a "t"): the voice may pause this long at a cut
UNNAMED_S = 0.05  # this much voice past a cut that is of no other word is the rest of the word before it
LONG_WORD = 4  # letters: a recogniser drops shorter ones ("and", "the") as it likes, so their times must cross the cut
EXTRA_S = 0.12  # a voice without a word must sound this long; shorter is a click or a breath
COVER_S = 0.12  # a word may sound this much outside its own times
LOST_S = 0.08  # a word's sound must be gone this long ...
LOST_DB = 18.0  # ... and this far under what it should be
MAX_LAG_S = 0.6  # how far the sound may have slipped and still be found
FAR_LAG_S, FAR_FIT = 5.0, 0.8  # looked for this far when it fits nowhere near, and then it has to fit this well
PART_S = 4.0  # a longer piece is measured in parts: its sound may drift
DRIFT_S = 0.05  # the halves of a part may lie this far apart
VOICE_SHARE = 0.25  # with less voice than this a part would be matched by its breaths
MIN_LAG_PIECE_S = 1.0  # a shorter piece has too little sound to say where it belongs
AROUND_S = 2.0  # sound read on each side of a marked place: a recogniser needs a few words
READ_ALL = 0.7  # when this share of the video has to be read, read it whole
MAX_MOVE_S = 0.6  # a repair moves a cut at most this far
RELEASE_S = 0.04  # and leaves this much after the voice
FASTEST, SLOWEST = 30.0, 6.0  # letters a second of voice: words heard at another pace were not said
ALONE_S = 0.5  # a voice this long can be read on its own
SOUNDS_ALIKE = 0.6  # a caption this close to the spoken words spells them differently (a name), it says nothing else
FEW_WORDS = 3  # a speaker repeats a word or two on purpose ("very, very"); a sentence said twice is longer

FAULTS = ("cut_off", "lost", "twice", "removed")  # what is wrong with the cut; the other kinds are about the captions

Span = tuple[float, float]
Heard = tuple[Span, list[list]]  # a stretch and the words ``[t0, t1, word]`` read in it


_SIGN = "[\u3040-\u30ff\u3400-\u9fff]"  # kana and Chinese characters: written without spaces


def tokens(text: str) -> list[str]:
    """The words of ``text`` as they sound: lower case, no punctuation, numbers in words. Where a script has no spaces
    between words, each character stands for itself."""
    out = []
    for w in re.sub(f"({_SIGN})", r" \1 ", str(text)).split():
        out += [t for t in (re.sub(r"[^\w']", "", x).strip("'") for x in spell_number(w).lower().split()) if t]
    return out


def _i(t: float) -> int:
    return max(0, int(round(t / HOP)))


def _runs(mask: np.ndarray, bridge: float = 0.0) -> list[tuple[int, int]]:
    """``[start, end)`` of every stretch of True, stretches at most ``bridge`` seconds apart joined."""
    edge = np.flatnonzero(np.diff(np.concatenate(([0], mask.astype(np.int8), [0]))))
    out: list[tuple[int, int]] = []
    for a, b in edge.reshape(-1, 2):
        if out and a - out[-1][1] <= bridge / HOP + 1e-6:
            out[-1] = (out[-1][0], int(b))
        else:
            out.append((int(a), int(b)))
    return out


class Sound:
    """The recording's levels (``src``) and the finished video's (``heard``, edit time) along the cut list."""

    def __init__(self, src: np.ndarray, heard: np.ndarray, pieces: Sequence[dict], quiet: Sequence[Span] = ()):
        self.src, self.heard, self.pieces = np.asarray(src, float), np.asarray(heard, float), list(pieces)
        last = max((float(p["out1"]) for p in self.pieces), default=0.0)
        self.heard = np.pad(self.heard, (0, max(0, _i(last) - len(self.heard))), constant_values=-120.0)  # sound that ends early
        self.end = max(len(self.heard) * HOP, last)  # the video may end between two steps
        self.floor = speech_relative_floor(self.src)
        kept = [self.src[_i(p["src0"]) : _i(p["src1"])] for p in self.pieces]
        kept_all = np.concatenate(kept) if kept else self.src
        self.level = float(np.percentile(kept_all, 90)) if len(kept_all) else -20.0
        self.want = np.full(len(self.heard), -120.0)
        for p, x in zip(self.pieces, kept):
            a = _i(p["out0"])
            n = max(0, min(len(x), len(self.want) - a))
            self.want[a : a + n] = x[:n]
        self.quiet = list(quiet)
        self.parts = [q for p in self.pieces for q in _parts(p)]
        self.full = self.want > max(self.level - LOUD_DB, self.floor + VOICE_DB)  # where a full voice must sound
        self._lags: list[float | None] | None = None
        self.usual = 0.0  # how much louder the finished video is than the recording, silent parts left out
        if self.full.any():
            there = self.full & (self.heard > self.heard.max() - 2 * LOUD_DB)
            self.usual = float(np.median((self.heard - self.want)[there if there.any() else self.full]))

    def gain(self, p: dict) -> tuple[float, bool]:
        """How much louder piece ``p`` is in the finished video, and whether its voice is there at all. A piece may be
        levelled on its own; one far under the rest of the video is silent, and is held against the rest."""
        a, b = _i(p["out0"]), min(_i(p["out1"]), len(self.want))
        full = self.full[a:b]
        if not full.any():
            return self.usual, True
        own = float(np.median((self.heard[a:b] - self.want[a:b])[full]))
        return (own, True) if own > self.usual - LOST_DB else (self.usual, False)

    def limit(self, t_src: float) -> float:
        """The level over which there is a voice at ``t_src`` of the recording."""
        return max(local_floor(self.src, t_src, self.floor) + VOICED_DB, self.level - FAINT_DB)

    def runs_through(self, t_src: float) -> bool:
        """The voice sounds on both sides of ``t_src``, so a cut there goes through a word."""
        thr, k, n = self.limit(t_src), _i(t_src), _i(EDGE_S)
        before, after = self.src[max(0, k - n) : k], self.src[k : k + n]
        # 30 ms of voice on each side: less is the end of a sound that is over
        return int((before > thr).sum()) >= 3 and int((after > thr).sum()) >= 3

    def voice_ends(self, t_src: float, side: str, reach: float) -> float | None:
        """Where the voice sounding at ``t_src`` ends (or, for ``side`` "start", begins), over the short silences inside a
        word; None when it runs on for more than ``reach``."""
        env = self.src if side == "end" else self.src[::-1]
        k = _i(t_src) if side == "end" else len(env) - _i(t_src)
        voice = env[k : k + _i(reach) + _i(EDGE_S)] > self.limit(t_src)
        runs = _runs(voice, EDGE_S)
        end = runs[0][1] if runs and runs[0][0] <= _i(EDGE_S) else 0
        if end * HOP > reach:
            return None
        return t_src + end * HOP if side == "end" else max(0.0, t_src - end * HOP)

    def unnamed(self, t_src: float, side: str, others: list[dict]) -> float:
        """Seconds of voice right past a cut at ``t_src`` that lie in none of the words ``others``."""
        a, b = (t_src, t_src + 0.15) if side == "end" else (max(0.0, t_src - 0.15), t_src)
        voice = self.src[_i(a) : _i(b)] > self.limit(t_src)
        for w in others:
            t0, t1 = sound_span(w)  # an "uh" sounds longer than its letters' times say
            voice[max(0, _i(t0 - 0.02) - _i(a)) : max(0, _i(t1 + 0.02) - _i(a))] = False
        return float(voice.sum()) * HOP

    def lag(self, p: dict) -> float | None:
        """How late the sound of piece ``p`` is (s), or None when it cannot be told: too short, or no clear match."""
        a, b = _i(p["out0"]), min(_i(p["out1"]), len(self.want))
        if (b - a) * HOP < MIN_LAG_PIECE_S or not self.gain(p)[1]:  # a silent part would fit the speech beside it
            return None
        if self.full[a:b].mean() < VOICE_SHARE:
            return None
        other = sum(max(0.0, min(y, b * HOP) - max(x, a * HOP)) for x, y in self.quiet)
        if other and (b - a) * HOP - other < 3 * MIN_LAG_PIECE_S:
            return None  # too little of the voice alone beside a sound effect
        near = self._agreed(a, b, _i(MAX_LAG_S), 0.6)
        return self._agreed(a, b, _i(FAR_LAG_S), FAR_FIT) if near is None else near

    def lags(self) -> list[float | None]:
        """``lag`` of every one of ``parts``. One that cannot be told between two late ones is as late as they are,
        and so is one right beside a late one: the sound slipped inside it."""
        if self._lags is None:
            told = [self.lag(p) for p in self.parts]
            self._lags = list(told)
            for i, x in enumerate(told):
                if x is None:
                    before = next((y for y in reversed(told[:i]) if y is not None), 0.0)
                    after = next((y for y in told[i + 1 :] if y is not None), before)
                    beside = [y for y in (*told[max(0, i - 1) : i], *told[i + 1 : i + 2]) if y]
                    self._lags[i] = before if before and after else beside[-1] if beside else None
        return self._lags

    def _agreed(self, a: int, b: int, n: int, least: float) -> float | None:
        half = (a + b) // 2
        whole = self._shift(a, b, n, least)
        if whole is None or (b - a) * HOP < 2 * MIN_LAG_PIECE_S:
            return whole
        parts = [x for x in (self._shift(a, half, n, least), self._shift(half, b, n, least)) if x is not None]
        return whole if all(abs(x - whole) <= DRIFT_S + 1e-6 for x in parts) else None

    def _shift(self, a: int, b: int, n: int, least: float) -> float | None:
        x = np.clip(self.want[a:b], self.level - 40, None)
        x = (x - x.mean()) / (np.linalg.norm(x - x.mean()) + 1e-9)
        lo, hi = max(0, a - n), min(len(self.heard), b + n)
        y = np.pad(self.heard[lo:hi], (lo - (a - n), b + n - hi), constant_values=-120.0)
        y = np.clip(y, np.percentile(y, 90) - 40, None)
        # x against every shift of y: x has no mean, so only the spread of each stretch of y is left to divide by
        one, two = (np.concatenate(([0.0], np.cumsum(v))) for v in (y - y.mean(), (y - y.mean()) ** 2))
        m = b - a
        spread = np.sqrt(np.maximum((two[m:] - two[:-m]) - (one[m:] - one[:-m]) ** 2 / m, 1e-9))
        fit = np.correlate(y, x, "valid") / spread
        k = int(np.argmax(fit))
        best, at, still = float(fit[k]), k - n, float(fit[n])
        if best < least:
            return None
        return at * HOP if best - still > 0.05 else 0.0


def _parts(p: dict) -> list[dict]:
    """Piece ``p`` in even parts of at most ``PART_S`` seconds."""
    a, b = float(p["out0"]), float(p["out1"])
    n = max(1, int(np.ceil((b - a) / PART_S - 1e-6)))
    return [{"out0": a + (b - a) * k / n, "out1": a + (b - a) * (k + 1) / n} for k in range(n)]


def screen(
    sound: Sound, planned: list[dict], captions: list[dict], removed: list[dict], quiet: Sequence[Span] = ()
) -> list[dict]:
    """The places where the sound does not fit the plan: ``{kind, t0, t1, ...}``.

    ``cut``: a cut through a sounding voice (``piece``, ``side``: end or start, ``src``: where in the recording, ``ks``:
    the planned word at it, ``open``: its times are known well enough to read it alone). A word that is whole by
    its own times is not marked when the voice past the cut is of a word that was taken out. A short word needs a
    cut inside its written times.
    ``lost``: the sound of planned words ``ks`` is gone. ``extra``: a voice without a planned word (``src`` span, or None when the recording has none there). ``caption``: a caption (``text``) with other words
    than the plan. ``quiet``: stretches that carry sounds of their own (effects, a sting), never judged by level."""
    ps, found = sound.pieces, []
    over = lambda a, b: any(a < y and x < b for x, y in quiet)  # noqa: E731
    worded = {k for k, w in enumerate(planned) if tokens(w["w"])}  # a sign alone ("%") sounds, but has no letters to ask for
    middle = [(w["t0"] + w["t1"]) / 2 for w in planned]
    order = sorted(range(len(planned)), key=middle.__getitem__)
    middle.sort()
    removed = sorted(removed, key=lambda r: r["t0"])
    starts, ends = [r["t0"] for r in removed], list(np.maximum.accumulate([r["t1"] for r in removed] or [0.0]))
    for i, p in enumerate(ps):
        for side in ("start", "end"):
            other = ps[i - 1] if side == "start" and i else ps[i + 1] if side == "end" and i + 1 < len(ps) else None
            here = float(p["src0"] if side == "start" else p["src1"])
            if other is not None and abs(float(other["src1"] if side == "start" else other["src0"]) - here) < 1e-3:
                continue  # the recording plays on
            if p.get("loud") or not sound.runs_through(here):
                continue
            t = float(p["out0"] if side == "start" else p["out1"])
            mine = sorted(order[bisect_left(middle, p["out0"] - 1e-6) : bisect_right(middle, p["out1"] + 1e-6)])
            near = removed[bisect_left(ends, here - 5) : bisect_right(starts, here + 5)]
            near += [planned[k] | {"t0": planned[k]["src0"], "t1": planned[k]["src1"]} for k in mine if k not in worded]
            mine = [k for k in mine if k in worded]
            if mine:
                k = mine[0] if side == "start" else mine[-1]
                w = planned[k]
                inside = w["src0"] < here - 0.01 if side == "start" else w["src1"] > here + 0.01
                if not inside and len("".join(tokens(w["w"]))) < LONG_WORD:
                    continue
                sure = bool(w.get("aligned"))
                if sure and not inside and sound.unnamed(here, side, near) < UNNAMED_S:
                    continue  # the word is whole: the voice past the cut is of a word that was taken out
                row = {"kind": "cut", "t0": t, "t1": t, "piece": i, "side": side, "src": here, "ks": [k]}
                found.append(row | {"open": sure})
    covered = np.zeros(len(sound.want), bool)
    for w in planned:
        covered[_i(w["t0"] - COVER_S) : _i(w["t1"] + COVER_S)] = True
    said = np.zeros(len(sound.want), bool)
    there = np.ones(len(sound.want), bool)  # what the finished video does not play is no voice too many
    for p, lag in zip(sound.parts, sound.lags(), strict=True):
        a, b = _i(p["out0"]), _i(p["out1"])
        if not lag:
            there[a:b] = sound.heard[a:b] - sound.want[a:b] >= sound.gain(p)[0] - LOST_DB
    for p in ps:
        a = _i(p["out0"])
        x = sound.src[_i(p["src0"]) : _i(p["src1"])]
        n = max(0, min(len(x), len(said) - a))
        thr = max(sound.level - LOUD_DB, sound.floor + VOICE_DB)
        said[a : a + n] = (x[:n] > thr) & there[a : a + n]
        for r in removed[
            bisect_left(ends, p["src0"]) : bisect_right(starts, p["src1"])
        ]:  # a removed word that sounds inside the piece, also right beside a kept one
            lo, hi = max(r["t0"], p["src0"]), min(r["t1"], p["src1"])
            off = float(p["out0"]) - float(p["src0"])
            if hi - lo >= 0.06 and not p.get("loud") and said[_i(lo + off) : _i(hi + off)].sum() * HOP >= 0.06:
                found.append({"kind": "extra", "t0": lo + off, "t1": hi + off, "src": (lo, hi)})
        if p.get("loud"):
            covered[a : a + n] = True
    for a, b in _runs(said & ~covered, 0.15):
        if (said & ~covered)[a:b].sum() * HOP >= EXTRA_S and not over(a * HOP, b * HOP):
            found.append({"kind": "extra", "t0": a * HOP, "t1": b * HOP, "src": _src(ps, a * HOP, b * HOP)})
    for p, lag in zip(sound.parts, sound.lags(), strict=True):
        a, b = _i(p["out0"]), min(_i(p["out1"]), len(sound.want))
        if lag:
            continue  # the sound is elsewhere: that is its own finding
        full = sound.full[a:b]
        if not full.any():
            continue
        diff = sound.heard[a:b] - sound.want[a:b]
        gain, _ = sound.gain(p)
        low = full & (diff < gain - LOST_DB)
        silent: list[tuple[int, int]] = []
        for x, y in _runs(low, 0.03):
            if (y - x) * HOP < LOST_S or over((a + x) * HOP, (a + y) * HOP):
                continue
            if silent and not (full & ~low)[silent[-1][1] : x].any() and not over((a + silent[-1][0]) * HOP, (a + y) * HOP):
                silent[-1] = (silent[-1][0], y)  # nothing was heard between the two: one silence, one finding
            else:
                silent.append((x, y))
        for x, y in silent:
            ks = [k for k, w in enumerate(planned) if w["t0"] < (a + y) * HOP and (a + x) * HOP < w["t1"]]
            if ks:
                found.append({"kind": "lost", "t0": (a + x) * HOP, "t1": (a + y) * HOP, "ks": ks})
        loud = (sound.heard[a:b] > sound.level + gain - LOUD_DB) & (diff > gain + LOST_DB)
        for x, y in _runs(loud, 0.15):
            if loud[x:y].sum() * HOP >= EXTRA_S and not over((a + x) * HOP, (a + y) * HOP):
                found.append({"kind": "extra", "t0": (a + x) * HOP, "t1": (a + y) * HOP, "src": None})
    return sorted(found + _captions(captions, planned), key=lambda f: f["t0"])


def _src(pieces: Sequence[dict], a: float, b: float) -> Span | None:
    p = next((p for p in pieces if p["out0"] - 1e-6 <= a and b <= p["out1"] + HOP), None)
    return None if p is None else (a - p["out0"] + p["src0"], b - p["out0"] + p["src0"])


_NUMBERS = {spell_number(str(n)) for n in (*range(20), *range(20, 100, 10))} | {"hundred", "thousand", "million", "billion"}


def _captions(cues: list[dict], planned: list[dict]) -> list[dict]:
    """The captions with other words than the plan. Left-out words (a filler, a repeat) are the caption's own business."""
    out = []
    starts = [w["t0"] for w in planned]
    for c in cues:
        t0, t1, shown = float(c["t0"]), float(c["t1"]), tokens(c["text"])
        near = [t for w in planned[bisect_left(starts, t0 - 0.6) : bisect_right(starts, t1 + 0.6)] for t in tokens(w["w"])]
        rest = iter(near)
        if all(t in rest for t in shown):  # in this order, with words left out or not
            continue
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, shown, near, autojunk=False).get_opcodes():
            text, spoken = shown[i1:i2], near[j1:j2]
            if op == "replace" and i1 == 0:
                spoken = spoken[-len(text) :]
            elif op == "replace" and i2 == len(shown):
                spoken = spoken[: len(text)]
            if op not in ("replace", "delete") or (_NUMBERS.isdisjoint(text + spoken) and _alike(text, spoken)):
                continue
            out.append({"kind": "caption", "t0": t0, "t1": t1, "text": " ".join(text), "plan": " ".join(spoken)})
    return out


def _alike(a: list[str], b: list[str]) -> bool:
    return difflib.SequenceMatcher(None, "".join(a), "".join(b)).ratio() >= SOUNDS_ALIKE


def slipped(sound: Sound, limit_s: float) -> list[dict]:
    """Where the sound runs more than ``limit_s`` late or early against the picture, by the sound alone (no recogniser
    gives a time this exact): one row for all the pieces from there on that slipped as much."""
    out: list[dict] = []
    last = 0.0
    for p, lag in zip(sound.parts, sound.lags(), strict=True):
        if lag is None:
            continue
        if abs(lag) <= limit_s + 1e-6:
            last = 0.0
        elif abs(lag - last) > max(0.03, limit_s / 2) + 1e-6:  # against what was last named: a slow drift adds up
            t0, t1 = round(p["out0"], 4), round(p["out1"], 4)
            out.append({"kind": "late", "t": t0, "t1": t1, "words": "", "ms": round(lag * 1000)})
            last = lag
    return out


def word_slips(
    found: list[dict], sound: Sound, planned: list[dict], video: list[Heard], limit_s: float
) -> tuple[list[dict], list[dict]]:
    """Recheck apparent silences before reading them alone. A moved word must match in sound and in the reading."""
    moved = {}
    remaining = []
    for f in found:
        if f["kind"] != "lost":
            remaining.append(f)
            continue
        for k in f["ks"]:
            w = planned[k]
            a, b = _i(w["t0"]), _i(w["t1"])
            if k in moved or (b - a) * HOP < LOST_S:
                continue
            lag = sound._shift(a, b, _i(MAX_LAG_S), FAR_FIT)
            if lag is None and not sound.full[max(0, a - 3) : a].any() and not sound.full[b : b + 3].any():
                # A steady sound can be matched only by its edges.
                lag = sound._shift(max(0, a - 3), min(b + 3, len(sound.want)), _i(MAX_LAG_S), FAR_FIT)
            if not lag or any(x < w["t1"] + lag and w["t0"] + lag < y for x, y in sound.quiet):
                continue
            near = [
                h for _, heard in video for h in heard if abs(h[0] - w["t0"] - lag) <= DRIFT_S and tokens(h[2]) == tokens(w["w"])
            ]
            if len(near) == 1:
                moved[k] = lag
        if missing := [k for k in f["ks"] if k not in moved]:
            remaining.append(f | {"ks": missing})
    return remaining, [
        {"kind": "late", "t": planned[k]["t0"], "t1": planned[k]["t1"], "words": planned[k]["w"], "ms": round(lag * 1000)}
        for k, lag in moved.items()
        if abs(lag) > limit_s + 1e-6
    ]


def windows(found: list[dict], sound: Sound) -> list[Span]:
    """What the recogniser reads of the finished video: a stretch around each marked place. The ends lie in the
    quietest moment near them."""
    end = sound.end
    video = _join([(f["t0"] - AROUND_S, f["t1"] + AROUND_S) for f in found], end)
    video = _join([(_quiet(sound.heard, a), _quiet(sound.heard, b)) for a, b in video], end)
    return [(0.0, end)] if sum(b - a for a, b in video) >= READ_ALL * end else video


def doubts(found: list[dict], sound: Sound, planned: list[dict], video: list[Heard]) -> tuple[list[Span], list[Span], list[Span]]:
    """What has to be read again: stretches of the recording around words that may be damaged, and in edit time, each
    alone, words whose sound is gone (a recogniser guesses "gases" after "greenhouse"), words that were heard although the
    cut goes through them, and voices without a word that the first reading said nothing about. Last the same cut words
    in the recording, whole and alone."""
    words, alone, whole = [], [], []
    for f in found:
        if f["kind"] == "lost":
            words += f["ks"]
            t0, t1 = min(f["t0"], planned[f["ks"][0]]["t0"]), max(f["t1"], planned[f["ks"][-1]]["t1"])
            alone.append((max(0.0, t0 - 0.1), t1 + 0.1))
    for span, heard in video:
        ks, hit, _ = _read(planned, span, heard)
        gone = {k for k, h in zip(ks, hit, strict=True) if not h}
        words += [k for f in found if f["kind"] == "cut" for k in f["ks"] if k in gone]
        for f in found:
            if f["kind"] == "cut" and f["open"] and f["ks"][0] in ks and f["ks"][0] not in gone:
                alone.append(_cut_word(f, planned))
                whole.append(_whole_word(f, sound, planned))
    explained = [r for r in judge(found, sound, planned, [], video) if r["kind"] in ("twice", "removed", "unwritten")]
    for f in _merged([f for f in found if f["kind"] == "extra"], planned):
        before = [w for w in planned if w["t0"] < f["t0"]][-1:]
        after = [w for w in planned if w["t0"] >= f["t0"]][:1]
        sure = all(w.get("aligned") for w in before + after)  # else the voice may be one of the planned words
        if (
            sure
            and f["t1"] - f["t0"] >= ALONE_S
            and not any(r["t"] < f["t1"] + 0.3 and f["t0"] - 0.3 < r["t1"] for r in explained)
        ):
            alone.append((max(0.0, f["t0"] - 0.05), f["t1"] + 0.05))
    top = len(sound.src) * HOP
    take = _join([(planned[k]["src0"] - AROUND_S, planned[k]["src1"] + AROUND_S) for k in words], top)
    return _join([(_quiet(sound.src, a), _quiet(sound.src, b)) for a, b in take], top), sorted(set(alone)), sorted(set(whole))


def _cut_word(f: dict, planned: list[dict]) -> Span:
    """What is left of the word at a cut, in edit time."""
    w = planned[f["ks"][0]]
    return (max(0.0, w["t0"] - 0.03), f["t0"]) if f["side"] == "end" else (f["t0"], w["t1"] + 0.03)


def _whole_word(f: dict, sound: Sound, planned: list[dict]) -> Span:
    """The word at a cut as it was recorded: on to where the voice ends."""
    w, at = planned[f["ks"][0]], float(f["src"])
    to = sound.voice_ends(at, f["side"], 0.4)
    if f["side"] == "end":
        return max(0.0, w["src0"] - 0.03), (at + 0.4 if to is None else to) + RELEASE_S
    return max(0.0, (at - 0.4 if to is None else to) - RELEASE_S), w["src1"] + 0.03


def _merged(marks: list[dict], planned: list[dict]) -> list[dict]:
    """Marks of one voice as one: nothing but short pauses between them."""
    out: list[dict] = []
    for m in sorted(marks, key=lambda m: m["t0"]):
        mid = [w for w in planned if out and out[-1]["t1"] <= (w["t0"] + w["t1"]) / 2 <= m["t0"]]
        if out and m["t0"] - out[-1]["t1"] <= 0.6 and not mid and bool(m["src"]) == bool(out[-1]["src"]):
            src = (out[-1]["src"][0], max(m["src"][1], out[-1]["src"][1])) if m["src"] else None
            out[-1] = out[-1] | {"t1": max(m["t1"], out[-1]["t1"]), "src": src}
        else:
            out.append(m)
    return out


def _join(spans: list[Span], end: float) -> list[Span]:
    out: list[Span] = []
    for a, b in sorted((max(0.0, a), min(end, b)) for a, b in spans):
        if out and a <= out[-1][1] + 0.5:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        elif b > a:
            out.append((a, b))
    return out


def _weakest(env: np.ndarray) -> int:
    """The middle of the quietest 30 ms."""
    return int(np.argmin(np.convolve(env, np.ones(3) / 3, "valid"))) + 1 if len(env) >= 3 else 0


def _quiet(env: np.ndarray, t: float, reach: float = 0.8) -> float:
    a, b = _i(t - reach), min(len(env), _i(t + reach))
    if t <= 0 or t >= len(env) * HOP or b - a < 8:
        return max(0.0, t)
    return (a + int(np.argmin(np.convolve(env[a:b], np.ones(7) / 7, "same")[3:-3])) + 3) * HOP


def _lined_up(want: list[dict], got: list[list]) -> tuple[list[bool], list[tuple[int, int, list[list]]]]:
    """Which of the words ``want`` were heard, and the heard words that stand for none: ``(first, last, words)`` between
    positions ``first`` and ``last`` of ``want``."""
    W = [(k, t) for k, w in enumerate(want) for t in tokens(w["w"])]
    G = [(j, t) for j, g in enumerate(got) for t in tokens(g[2])]
    hit = [True] * len(want)
    extra = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [t for _, t in W], [t for _, t in G], autojunk=False).get_opcodes():
        if op == "equal":
            continue
        a, b = "".join(t for _, t in W[i1:i2]), "".join(t for _, t in G[j1:j2])
        if a == b:  # "can not" and "cannot"
            continue
        for k in {k for k, _ in W[i1:i2]}:
            hit[k] = False
        if len(b) > len(a):
            js = sorted({j for j, _ in G[j1:j2]})
            before, after = (W[i1 - 1][0] if i1 else -1), (W[i2][0] if i2 < len(W) else len(want))
            extra.append((before, after, [got[j] for j in js]))
    return hit, extra


def _read(planned: list[dict], span: Span, heard: list[list]) -> tuple[list[int], list[bool], list[tuple]]:
    ks = [k for k, w in enumerate(planned) if span[0] <= (w["t0"] + w["t1"]) / 2 <= span[1]]
    return ks, *_lined_up([planned[k] for k in ks], heard)


def judge(
    found: list[dict],
    sound: Sound,
    planned: list[dict],
    removed: list[dict],
    video: list[Heard],
    take: Sequence[Heard] = (),
    alone: Sequence[Heard] = (),
    whole: Sequence[Heard] = (),
) -> list[dict]:
    """The marked places the recogniser confirms: ``{kind, t, words, src?, piece?, side?}`` with kind ``cut_off``,
    ``lost``, ``twice``, ``removed``, ``unwritten`` (said, but not in the transcript) or ``caption``. ``video``: the
    stretches of the finished video (edit time); ``take``, ``whole`` (recording time) and ``alone``: the second readings (``doubts``)."""
    out: list[dict] = []
    lost: dict[int, tuple[float, float]] = {}  # planned word -> where its sound is gone
    marks = [f for f in found if f["kind"] == "extra"]
    silent = set()
    for span, heard in alone:
        text = [t for h in heard for t in tokens(h[2])]
        inside = {k for f in found if f["kind"] == "lost" and span[0] <= f["t0"] and f["t1"] <= span[1] + HOP for k in f["ks"]}
        silent |= {k for k in inside if not _holds(text, tokens(planned[k]["w"]))}
    for span, heard in video:
        ks, hit, extra = _read(planned, span, heard)
        gone = {k for k, h in zip(ks, hit, strict=True) if not h} | silent
        for f in found:
            if not span[0] - 1e-6 <= (f["t0"] + f["t1"]) / 2 <= span[1] + 1e-6:
                continue
            if f["kind"] in ("cut", "lost"):
                off = [k for k in f["ks"] if k in gone and _in_take(planned, k, take)]
                if (
                    f["kind"] == "cut"
                    and f["open"]
                    and not off
                    and f["ks"][0] in ks
                    and _only_whole(f, sound, planned, alone, whole)
                ):
                    off = f["ks"]
                if f["kind"] == "lost":
                    lost |= {k: (min(f["t0"], lost.get(k, (f["t0"],))[0]), max(f["t1"], lost.get(k, (0, 0))[1])) for k in off}
                elif off:
                    row = {"kind": "cut_off", "t": f["t0"], "t1": f["t1"], "words": " ".join(planned[k]["w"] for k in off)}
                    out.append(row | {x: f[x] for x in ("piece", "side", "src")})
            elif f["kind"] == "caption":
                near = [h for h in heard if f["t0"] - 1.0 <= h[0] <= f["t1"] + 1.0]
                text = [t for h in near for t in tokens(h[2])]
                if _holds(text, f["plan"].split()) and not _holds(text, f["text"].split()):
                    out.append({"kind": "caption", "t": f["t0"], "t1": f["t1"], "words": f["text"], "voice": f["plan"]})
        for before, after, more in extra:
            text = [t for h in more for t in tokens(h[2])]
            # a phrase said twice may line up with either of the two: look for the voice beside both
            near = [before, after]
            for i, step in ((0, -1), (1, 1)):
                same = [near[i] + step * n for n in range(len(text)) if 0 <= near[i] + step * n < len(ks)]
                if _mostly(text, [t for j in sorted(same) for t in tokens(planned[ks[j]]["w"])]):
                    near[i] = same[-1]
            lo = planned[ks[near[0]]]["t0"] if near[0] >= 0 else span[0]
            hi = planned[ks[near[1]]]["t1"] if near[1] < len(ks) else span[1]
            voice = [m for m in marks if m["t0"] < hi and lo < m["t1"]]
            instead = " ".join(planned[ks[i]]["w"] for i in range(before + 1, after))
            row = _extra(text, voice, sound, planned, removed, instead)
            if row:
                out.append(row)
    for k in sorted(lost):  # words one after the other are one silence
        t0, t1 = lost[k]
        before = next((j for j in range(k - 1, -1, -1) if tokens(planned[j]["w"])), -1)  # over a sign between them
        if before in lost:
            out[-1] |= {"t1": max(t1, out[-1]["t1"]), "words": f"{out[-1]['words']} {planned[k]['w']}"}
        else:
            out.append({"kind": "lost", "t": t0, "t1": t1, "words": planned[k]["w"]})
    for span, heard in alone:
        text = [t for h in heard for t in tokens(h[2])]
        voice = [m for m in marks if span[0] <= m["t0"] and m["t1"] <= span[1]]
        length = sum(m["t1"] - m["t0"] for m in voice)
        row = _extra(text, voice, sound, planned, removed, "")
        if row and sum(map(len, text)) >= SLOWEST * length:
            out.append(row)
    return _once(out)


def _once(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in sorted(rows, key=lambda r: r["t"]):
        if not any(r["kind"] == o["kind"] and r["words"] == o["words"] and r["t"] - o["t"] < 1.0 for o in out):
            out.append(r)
    return out


def _holds(text: list[str], part: list[str]) -> bool:
    return any(text[i : i + len(part)] == part for i in range(len(text) - len(part) + 1))


def _in_take(planned: list[dict], k: int, take: Sequence[Heard]) -> bool:
    """The recogniser hears word ``k`` in the uncut recording: with the word before or after it, or alone near its time."""
    w = planned[k]
    for span, heard in take:
        if span[0] <= w["src0"] and w["src1"] <= span[1]:
            near = [t for h in heard if h[1] > w["src0"] - 1.0 and h[0] < w["src1"] + 1.0 for t in tokens(h[2])]
            return _holds(near, tokens(w["w"]))
    return False


def _only_whole(f: dict, sound: Sound, planned: list[dict], alone: Sequence[Heard], whole: Sequence[Heard]) -> bool:
    """The word at a cut is understood on its own in the recording, and not on its own in the finished video."""
    word = tokens(planned[f["ks"][0]]["w"])
    said = [
        [t for h in heard for t in tokens(h[2])]
        for spans, want in ((whole, _whole_word(f, sound, planned)), (alone, _cut_word(f, planned)))
        for span, heard in spans
        if span == want
    ]
    return len(said) == 2 and _holds(said[0], word) and not _holds(said[1], word)


def _extra(
    text: list[str], marks: list[dict], sound: Sound, planned: list[dict], removed: list[dict], instead: str
) -> dict | None:
    """What the extra words ``text`` are, when a voice without a word (``marks``) stands for them. ``instead``: the
    planned words in their place."""
    voiced = sum(m["t1"] - m["t0"] for m in marks)
    if not marks or not text or _alike(tokens(instead), text) or sum(map(len, text)) > FASTEST * voiced:
        return None
    t0, t1 = min(m["t0"] for m in marks), max(m["t1"] for m in marks)
    row = {"t": t0, "t1": t1, "words": " ".join(text)}
    if all(m["src"] for m in marks):
        row["src"] = (min(m["src"][0] for m in marks), max(m["src"][1] for m in marks))
    first = next((k for k, w in enumerate(planned) if w["t0"] + w["t1"] > t0 + t1), len(planned))
    n = len(text) + 1
    beside = [tokens(" ".join(w["w"] for w in part)) for part in (planned[max(0, first - n) : first], planned[first : first + n])]
    lo = max((w["i"] for w in planned[max(0, first - 1) : first]), default=-1)
    hi = next((w["i"] for w in planned[first:] if w["i"] > lo), 1 << 60)
    gone = [t for r in removed if lo < r["i"] < hi for t in tokens(r["w"])]
    if _mostly(text, gone):
        return {"kind": "removed", **row}
    at_cut = any(min(abs(m["t0"] - p["out0"]), abs(m["t1"] - p["out1"])) < 0.3 for m in marks for p in sound.pieces)
    if any(_mostly(text, b) for b in beside) and (len(text) >= FEW_WORDS or at_cut or "src" not in row):
        return {"kind": "twice", **row}
    if len(text) < 2:  # one word only this reading knows: a breath sounds like "in"
        return None
    return {"kind": "unwritten", **row, "shown": instead}


def _mostly(text: list[str], among: list[str]) -> bool:
    if not among:
        return False
    same = sum(b.size for b in difflib.SequenceMatcher(None, text, among, autojunk=False).get_matching_blocks())
    return same >= max(1, 0.5 * len(text))


# ------------------------------------------------------------------------------------------------ repairs


def repairs(rows: list[dict], sound: Sound, planned: list[dict], removed: list[dict]) -> list[dict]:
    """Where the cut goes instead, in recording time: ``{move: [from, to], side}`` for a word cut off, ``{out: [a, b]}``
    for a voice that must not play, with the end and the start of the words that play on either side of it (``between``, None
    where there is none); each with the ``kind``, ``t`` and ``words`` it repairs."""
    out = []
    for r in rows:
        base = {"kind": r["kind"], "t": round(r["t"], 3), "words": r["words"]}
        if r["kind"] == "cut_off":
            at, back = float(r["src"]), r["side"] == "start"
            i = min(planned, key=lambda w: abs((w["src0"] if back else w["src1"]) - at))["i"]
            to = sound.voice_ends(at, r["side"], MAX_MOVE_S)
            if back:
                stop = min(at, max([0.0, *(sound_span(w)[1] for w in removed if w["i"] < i and w["t0"] < at)]))
                stop = max([stop, *(w["src1"] for w in planned if w["i"] < i and w["src1"] <= at)])
            else:
                stop = max(at, min([len(sound.src) * HOP, *(sound_span(w)[0] for w in removed if w["i"] > i and w["t1"] > at)]))
                stop = min([stop, *(w["src0"] for w in planned if w["i"] > i and w["src0"] >= at)])
            if to is not None:
                to = to - RELEASE_S if back else to + RELEASE_S
            if to is None or ((to < stop) if back else (to > stop)):
                # the voice runs on into a word that was taken out: cut where it is weakest right beside that word
                if abs(stop - at) > MAX_MOVE_S:
                    continue
                lo, hi = (stop, min(at, stop + 0.1)) if back else (max(at, stop - 0.1), stop)
                to = lo + _weakest(sound.src[_i(lo) : _i(hi)]) * HOP
            if (at - to if back else to - at) >= HOP / 2:  # the cut goes on to the next whole frame
                out.append(base | {"move": [round(at, 3), round(max(0.0, to), 3)], "side": r["side"]})
        elif r["kind"] in ("removed", "twice") and r.get("src"):
            a, b = r["src"]
            thr = sound.limit(a) - VOICED_DB
            a = max(0.0, onset_back(sound.src, a, thr, max_back=0.3) - RELEASE_S)
            b = voice_end(sound.src, b, thr, max_fwd=0.3) + RELEASE_S
            # the voice goes on in the recording where a cut has already ended it: never into the piece beside it
            a = max(a, min((p["src0"] for p in _playing(sound, r["src"][0])), default=a))
            b = min(b, max((p["src1"] for p in _playing(sound, r["src"][1])), default=b))
            mid = sum(r["src"]) / 2
            before = max((w["src1"] for w in planned if w["src0"] + w["src1"] <= 2 * mid), default=None)
            after = min((w["src0"] for w in planned if w["src0"] + w["src1"] > 2 * mid), default=None)
            lo, hi = _beside(sound, before, after, removed)
            a, b = max(a, lo), min(b, hi)  # never into a kept word
            if b - a >= 0.06:
                out.append(base | {"out": [round(a, 3), round(b, 3)], "between": [before, after]})
    return out


def _beside(sound: Sound, before: float | None, after: float | None, removed: list[dict]) -> Span:
    """The room between two words that play, written until ``before`` and from ``after``: where the voice of the one has
    ended and that of the other has not begun. It may sound on past its written time, up to the words that were taken out in
    between at the most. Without such a word nothing says whose voice runs on, and the written times count."""
    lo, hi = 0.0 if before is None else before, np.inf if after is None else after
    gone = [(t0, t1) for t0, t1 in map(sound_span, (r for r in removed if spoken(r["w"]))) if lo <= (t0 + t1) / 2 <= hi]
    if gone and before is not None:
        end, first = sound.voice_ends(before, "end", MAX_MOVE_S), max(before, min(t0 for t0, _ in gone))
        lo = first if end is None else min(end, first)
    if gone and after is not None:
        start, last = sound.voice_ends(after, "start", MAX_MOVE_S), min(after, max(t1 for _, t1 in gone))
        hi = last if start is None else max(start, last)
    return lo, hi


def _playing(sound: Sound, t_src: float) -> list[dict]:
    """The pieces that play ``t_src`` of the recording."""
    return [p for p in sound.pieces if p["src0"] - HOP <= t_src <= p["src1"] + HOP]


# ------------------------------------------------------------------------------------------------ words


def line(row: dict, offset: float = 0.0, done: bool = False) -> str:
    """A finding in plain words, with its time in the finished video. ``done``: a repair that was made."""
    said_words = str(row["words"]).split()
    words = " ".join(said_words[:8]) + (" ..." if len(said_words) > 8 else "")
    be, can = ("was", "could") if done else ("is", "can")
    ms = row.get("ms", 0)
    subject = f'"{words}"' if words else "the sound"
    said = {
        "cut_off": f'the {"start" if row.get("side") == "start" else "end"} of "{words}" {be} cut off',
        "lost": f'"{words}" cannot be heard',
        "twice": f'"{words}" {be} said twice',
        "removed": f'"{words}" was taken out but {can} still be heard',
        "unwritten": f'the voice says "{words}", '
        + (f'the transcript says "{row["shown"]}"' if row.get("shown") else "but the transcript leaves it out"),
        "caption": f'the caption says "{words}", the voice ' + (f'says "{row["voice"]}"' if row.get("voice") else "does not"),
        "late": f"{subject} is {abs(ms)} ms {'late' if ms > 0 else 'early'}",
    }[row["kind"]]
    if "next_word" in row:
        said = f'the end of "{words}" and the start of "{row["next_word"]}" are cut off'
    said = re.sub(f"(?<={_SIGN}) (?={_SIGN})", "", said)
    if done:
        said += ". Rushes heard it and " + ("moved the cut" if "move" in row else "took it out")
    return f"At {mmss(row['t'] + offset)} {said}."
