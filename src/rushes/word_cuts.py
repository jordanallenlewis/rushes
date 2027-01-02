"""Words a person takes out of the edit, one by one: ``edits.json`` ``cut_words``.

An entry names a word by its place in the recording, ``word:<rush>:<start>-<end>`` in whole milliseconds (its times in
``work/words.json``); a longer stretch names every word whose middle lies in it. ``resolve`` finds the words again after
a new transcription moved them a little (the last ``work/trims.json`` ``hand`` says what the entry named).

What a person takes out comes before everything the cut decided by itself: the approved storyboard, the reasons a
filler stayed in (``trims.NO_ROOM``) and ``cut.max_cuts_per_min``. So it is taken out last (``take_out``), from the
finished pieces, and nothing else in the edit moves.

``place`` puts the two cut points where the removed sound ends and the kept one begins: in the quiet between them,
else where the level falls or the sound changes most. The aligner's times mark letters, not where a sound starts, so
they only say where to look. A word that runs into its neighbour is still taken out, and the result says so
(``join: "close"``); one that has no sound of its own (the recogniser wrote a word twice) only leaves the captions
(``join: "silent"``).

Invariants:
- A cut by hand keeps the words beside it. Test: tests/test_word_cuts.py::test_the_cut_lands_beside_the_word_and_never_in_its_neighbour
- An entry still finds its word after the times moved. Test: tests/test_word_cuts.py::test_an_entry_finds_its_word_when_the_times_move
- A word is taken out or held in, never both; the later choice stays. Test: tests/test_word_cuts.py::test_the_later_choice_wins

Pure functions.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Collection, Iterable, Sequence

import numpy as np

from . import edges
from .decision_id import ms
from .trims import DIP_DB, VETO_SLACK, norm

FIELD = "cut_words"
PATTERN = re.compile(r"^word:([A-Za-z0-9_-]+):(\d+)-(\d+)$")
_TRIM = re.compile(r"^trim:([A-Za-z0-9_-]+):(\d+)-(\d+)$")

WORDS_GONE = "you took all of its words out"  # why a sentence is out of the edit
STEP = 0.005  # s between the places looked at
WIDE = 0.03  # s of sound on each side of a place that say how much it changes there
QUIET_GAP = 0.1  # s of quiet left beside a kept word, where there is that much
BREATH = 0.02  # s before the next word's onset, where the word before the cut has no quiet after it
REST_S = 0.1  # this close to the edge of a piece a word that is out can still be heard a little
SHORTEST_S = 0.12  # a shorter piece plays as a stutter (the cut's validator refuses it)
NEAR_LETTER_S = 0.05  # how far the aligner's time between two touching words can be from where the sound changes
NEAR_S = 3.0  # words further apart than this are not cut as one


def name(rush: str, t0: float, t1: float) -> str:
    return f"word:{rush}:{ms(t0)}-{ms(t1)}"


def parse(ref: str) -> tuple[str, float, float]:
    m = PATTERN.match(str(ref)) or _TRIM.match(str(ref))
    if not m or int(m[2]) > int(m[3]):
        raise ValueError(f"{ref!r} is not a word of the recording (word:<rush>:<start>-<end> in milliseconds)")
    return m[1], int(m[2]) / 1000, int(m[3]) / 1000


def resolve(
    refs: Iterable[str], words: Sequence[dict], previous: Iterable[dict] = (), rush: str = "main"
) -> tuple[dict[str, list[int]], list[str]]:
    """Entry -> indices of the words it names, and the entries that name none. A word counts when its own times are the
    entry's or its middle lies in it; else the nearest one within ``VETO_SLACK`` that says the same as in ``previous``."""
    said = {str(p["ref"]): [norm(w) for w in p.get("words") or []] for p in previous}
    found: dict[str, list[int]] = {}
    lost: list[str] = []
    for ref in dict.fromkeys(map(str, refs)):
        try:
            r, a, b = parse(ref)
        except ValueError:
            lost.append(ref)
            continue
        was = said.get(ref)
        hits = [k for k, w in enumerate(words) if name(rush, w["t0"], w["t1"]) == name(r, a, b)]
        hits = hits or [k for k, w in enumerate(words) if r == rush and a <= (float(w["t0"]) + float(w["t1"])) / 2 <= b]
        if was and [norm(words[k]["w"]) for k in hits] != was:
            n, near = len(was), []
            for k in range(len(words) - n + 1):
                off = max(abs(float(words[k]["t0"]) - a), abs(float(words[k + n - 1]["t1"]) - b))
                if off <= VETO_SLACK + 1e-9 and [norm(w["w"]) for w in words[k : k + n]] == was:
                    near.append((off, k))
            hits = list(range(min(near)[1], min(near)[1] + n)) if near else hits
        elif not hits and r == rush:
            mid = (a + b) / 2
            near = [(abs((float(w["t0"]) + float(w["t1"])) / 2 - mid), k) for k, w in enumerate(words)]
            hits = [min(near)[1]] if near and min(near)[0] <= VETO_SLACK else []
        if hits:
            found[ref] = hits
        else:
            lost.append(ref)
    return found, lost


def edit(edits: dict, out: Collection[str] = (), back: Collection[str] = (), hold: Collection[str] = ()) -> list[dict]:
    """Take the words ``out`` of the edit and put ``back`` others, in place. ``hold``: the automatic cuts (``trim:``) that
    must stay away for a word to be back. A word taken out lets go of what held it in, and the other way round, so the
    later choice is the one that stands. Returns the changes (``path``, ``op``, ``value``)."""

    def meets(ref: str, others: Collection[str]) -> bool:
        try:
            r, a, b = parse(ref)
            return any(r == q and (a < y and x < b or (a, b) == (x, y)) for q, x, y in map(parse, others))
        except ValueError:  # a review pack's id names no place
            return False

    changes = []
    for path, add, gone in ((FIELD, set(out), set(back)), ("keep_trims", set(hold), set(out))):
        old = set(edits.get(path) or [])
        new = {x for x in old if x not in gone and not meets(x, gone)} | add
        if new == old:
            continue
        if new:
            edits[path] = sorted(new)
        else:
            edits.pop(path, None)
        changes += [{"path": path, "op": op, "value": sorted(v)} for op, v in (("remove", old - new), ("add", new - old)) if v]
    return changes


def listed(pieces: Sequence[dict], sids: Callable[[int], int | None], words: Sequence[dict], trimmed: Collection[int],
           trims: Iterable[dict], hand: Iterable[dict], tight: Collection[int] = (), rush: str = "main") -> list[list[dict]]:  # fmt: skip
    """Per piece the words of its sentences as a person reads them, for the review pack: the ones it plays, and at their
    place the ones that are ``out`` (``hand``: taken out by a person, ``trim``: by the cut itself, with the ``trim`` to
    keep away to have it back, ``left``: the approved storyboard or the cut left it out). A word that is out stands with
    the piece before it. ``rest``: a piece ends or starts right beside it, so that a part of its sound can still be heard
    (the aligner marks letters, not sounds); a person can take it out by hand as well. ``tight`` (``run_together``): it runs
    into a word beside it. Words the recogniser gave one and the same time are one row."""
    by_hand = {k: h for h in hand for k in range(h["w0"], h["w1"] + 1)}
    by_trim = {k: t for t in trims if t.get("action") == "cut" and "w0" in t for k in range(t["w0"], t["w1"] + 1)}
    out: list[list[dict]] = [[] for _ in pieces]
    by_sentence: dict[int | None, list[int]] = {}
    for k, p in enumerate(pieces):
        if not p.get("cold_open") and p.get("rush", rush) == rush:
            for sid in p.get("sids") or []:
                by_sentence.setdefault(sid, []).append(k)  # first matching piece wins, even after reordering
    for i, w in enumerate(words):
        sid = sids(i)
        mine = by_sentence.get(sid)
        if not mine or w.get("unheard"):
            continue
        mid = _mid(w)
        plays = next((k for k in mine if pieces[k]["src0"] <= mid < pieces[k]["src1"]), None)
        row = {"ref": name(rush, w["t0"], w["t1"]), "text": str(w["w"]), "src0": round(w["t0"], 3), "src1": round(w["t1"], 3)}
        if i in by_hand:
            row |= {"out": "hand", "entry": by_hand[i]["ref"]}
            if by_hand[i].get("join") in ("close", "silent"):
                row["join"] = by_hand[i]["join"]
        elif plays is None or i in trimmed:
            row |= {"out": "trim", "trim": by_trim[i]["anchor"]} if i in by_trim else {"out": "left", "sid": sid}
        else:
            row["sid"] = sid
            if i in tight:
                row["tight"] = True
        if plays is None:
            before = [k for k in mine if pieces[k]["src0"] <= mid]
            pick = max(before, key=lambda k: pieces[k]["src0"]) if before else min(mine, key=lambda k: pieces[k]["src0"])
            nearest = [abs(d) for k in mine for d in (w["t0"] - pieces[k]["src1"], w["t1"] - pieces[k]["src0"])]
            if row["out"] != "hand" and min(nearest) <= REST_S:
                row["rest"] = True
        else:
            pick = plays
        last = out[pick][-1] if out[pick] else {}
        if last.get("ref") == row["ref"]:  # one time for both: an entry cannot tell them apart, so they go together
            text = f"{last['text']} {row['text']}"
            out[pick][-1] = {**(last if "out" in row and "out" not in last else row), "text": text}
        else:
            out[pick].append(row)
    return out


# ---------------------------------------------------------------------------------------------------- where to cut
def _mel(rate: int, n: int, bands: int = 24, top: float = 8000.0) -> np.ndarray:
    top = min(top, rate / 2)
    at = 700 * (10 ** (np.linspace(2595 * np.log10(1 + 80 / 700), 2595 * np.log10(1 + top / 700), bands + 2) / 2595) - 1)
    f = np.fft.rfftfreq(n, 1 / rate)
    rows = [np.minimum((f - at[k]) / (at[k + 1] - at[k]), (at[k + 2] - f) / (at[k + 2] - at[k + 1])) for k in range(bands)]
    return np.clip(np.array(rows), 0, None)


SYLLABLE_DB = 15.0  # a syllable reaches this close to the loud tenth of the speech; breath and an "f" alone do not


def levels(env: np.ndarray) -> tuple[float, float]:
    """The recording's quiet and the level a spoken syllable reaches (dB), from its envelope."""
    return edges.speech_relative_floor(env), float(np.percentile(env, 90)) - SYLLABLE_DB if len(env) else 0.0


class _Sound:
    """Level (dB) and change of the sound (dB between what is before and after) every ``STEP`` of ``a``..``b``."""

    def __init__(self, y: np.ndarray, rate: int, a: float, b: float):
        a, b = max(0.0, a), min(b, len(y) / rate)
        n, half, pad = int(rate * 0.02), int(rate * 0.005), int(rate * 0.02)
        self.t = np.arange(math.ceil(a / STEP), math.floor(b / STEP) + 1) * STEP
        seg = np.pad(y[int(a * rate) : int(b * rate) + 1].astype(np.float64), pad)
        at = [min(len(seg) - half, max(half, int(t * rate) - int(a * rate) + pad)) for t in self.t]
        self.level = np.array([10 * np.log10(np.mean(seg[i - half : i + half] ** 2) + 1e-18) for i in at])
        size = 1 << (n - 1).bit_length()
        win, mel = np.hanning(n), _mel(rate, size)
        cut = [seg[max(0, i - n // 2) : max(0, i - n // 2) + n] for i in at]
        spec = np.array([np.abs(np.fft.rfft(np.pad(c, (0, n - len(c))) * win, size)) ** 2 for c in cut])
        loud = 10 * np.log10(spec @ mel.T + 1e-6)
        w = round(WIDE / STEP)
        self.change = np.zeros(len(at))
        for k in range(1, len(at)):
            left, right = loud[max(0, k - w) : k].mean(0), loud[k : k + w].mean(0)
            self.change[k] = np.sqrt(np.mean((left - right) ** 2))

    def within(self, a: float, b: float) -> np.ndarray:
        return np.flatnonzero((self.t >= a - 1e-9) & (self.t <= b + 1e-9))

    def peak(self, a: float, b: float) -> tuple[float, float]:
        """Time and level of the loudest place of ``a``..``b``."""
        k = self.within(a, b)
        if not len(k):
            return (a + b) / 2, -180.0
        i = k[int(np.argmax(self.level[k]))]
        return float(self.t[i]), float(self.level[i])


def _boundary(s: _Sound, lo: float, hi: float, peaks: tuple[float, float], quiet: float) -> tuple[float, float, float, bool]:
    """Where one sound ends and the next begins in ``lo``..``hi`` -> the stretch (one instant, or the last quiet stretch
    there), its level, and whether the sound falls away between the two (``peaks``: their loudest levels)."""
    k = s.within(lo, hi)
    if not len(k):
        t = (lo + hi) / 2
        return t, t, 0.0, False
    level = s.level[k]
    low = level <= quiet
    if low.any():
        end = int(np.flatnonzero(low)[-1])
        start = end
        while start > 0 and low[max(0, start - 3) : start].any():  # a frame over the limit does not end a pause
            start -= 1
        return float(s.t[k[start]]), float(s.t[k[end]]), float(level[start : end + 1].min()), True
    i = int(np.argmax(s.change[k] + 0.7 * (min(peaks) - level)))
    near = s.level[max(0, k[i] - 2) : k[i] + 3].min()
    return float(s.t[k[i]]), float(s.t[k[i]]), float(level[i]), bool(near <= min(peaks) - DIP_DB)


SAME_S = 0.1  # s of a word's start that are compared to find it a second time
SAME_VOICE_DB = 4.5  # two vowels further apart than this are not the same (two of the same word: 3 on average, two others: 7)
SAME_DB = 7.0  # the most two starts of the same word differ, over the bands, each at its own level


def _again(w: dict, nxt: dict) -> bool:
    """Whether ``w`` is the word after it, or its broken-off start ("fi- Fifth")."""
    a, b = norm(w["w"]), norm(nxt["w"])
    return bool(a) and (a == b or str(w["w"]).rstrip(",. ").endswith("-") and b.startswith(a))


def _bands(y: np.ndarray, rate: int, t0: float, t1: float) -> np.ndarray:
    """The colour of the sound every 10 ms of ``t0``..``t1``: its bands (dB), each moment at its own level."""
    n = int(rate * 0.02)
    size = 1 << (n - 1).bit_length()
    win, mel, rows = np.hanning(n), _mel(rate, size), []
    for t in np.arange(t0, t1 - 1e-6, 0.01):
        i = max(0, int(t * rate) - n // 2)
        cut = y[i : i + n]
        rows.append(10 * np.log10(np.abs(np.fft.rfft(np.pad(cut, (0, n - len(cut))) * win, size)) ** 2 @ mel.T + 1e-5))
    got = np.array(rows).reshape(len(rows), mel.shape[0])
    return got - got.mean(1, keepdims=True)


def sound_changes_at(y: np.ndarray, rate: int, env: np.ndarray, quiet: float, before: float, at: float, end: float) -> bool:
    """Does the lead into a marked vowel sound different from the vowel itself, as the S in "so" does?
    Compare only sounding frames, at their own level. The vowel can start well before its letters."""
    a = max(0, math.ceil(max(before, at - SAME_S) / edges.HOP))
    m = round(at / edges.HOP)
    b = min(len(env), math.floor(min(end, at + SAME_S) / edges.HOP))
    if not a < m < b:
        return False
    bands = _bands(y, rate, a * edges.HOP, b * edges.HOP)
    left = bands[: m - a][env[a:m] > quiet]
    right = bands[m - a :][env[m:b] > quiet]
    return bool(len(left) and len(right) and np.sqrt(np.mean((left.mean(0) - right.mean(0)) ** 2)) > SAME_DB)


def _said_before(y: np.ndarray, rate: int, a: float, b: float, onset: float) -> float | None:
    """Where in ``a``..``b`` the sound that starts at ``onset`` is heard already, or None."""
    want, there = _bands(y, rate, onset, onset + SAME_S), _bands(y, rate, a, b)
    off = [float(np.sqrt(np.mean((there[k : k + len(want)] - want) ** 2))) for k in range(len(there) - len(want) + 1)]
    return a + 0.01 * int(np.argmin(off)) if off and min(off) <= SAME_DB else None


def _voices_differ(y: np.ndarray, rate: int, p: float, q: float) -> float:
    """How far (dB over the bands) the sound around ``p`` is from the one around ``q``."""
    want = _bands(y, rate, q - 0.02, q + 0.02).mean(0)
    near = [_bands(y, rate, p + d - 0.02, p + d + 0.02).mean(0) for d in np.arange(-4, 5) * 0.01]
    return min(float(np.sqrt(np.mean((x - want) ** 2))) for x in near)


def _sure(w: dict) -> bool:
    return bool(w.get("aligned", True)) or "gap_t0" in w


def by_times(words: Sequence[dict], w0: int, w1: int) -> dict:
    """The cut points without a sound to look at: halfway to the words around it."""
    prev, nxt = (words[k] if 0 <= k < len(words) else None for k in (w0 - 1, w1 + 1))
    a, b = float(words[w0]["t0"]), float(words[w1]["t1"])
    c0 = a if prev is None else (min(a, float(prev["t1"])) + a) / 2
    return {"cut0": c0, "cut1": b if nxt is None else (max(b, float(nxt["t0"])) + b) / 2, "join": "close"}


def place(
    y: np.ndarray,
    rate: int,
    words: Sequence[dict],
    w0: int,
    w1: int,
    floor: float,
    loud: float,
    fps: float = 0.0,
) -> dict | None:
    """The cut points for the words ``w0``..``w1`` between the words before and after them: ``cut0``, ``cut1``
    (seconds of the recording) and ``join`` (``quiet`` or ``close``). ``floor``: the recording's quiet, ``loud``: the level
    a spoken syllable reaches (``levels``). With ``fps`` the first one is put on a frame that leaves out the attack of what
    goes. None when these words have no sound of their own."""
    first, last = words[w0], words[w1]
    prev, nxt = (words[k] if 0 <= k < len(words) else None for k in (w0 - 1, w1 + 1))
    end = len(y) / rate
    span = lambda w: float(w["t1"]) - float(w["t0"])  # noqa: E731
    a = float(prev["t0"]) if prev else max(0.0, float(first["t0"]) - 1.0)
    b = float(nxt["t1"]) if nxt else min(end, float(last["t1"]) + 1.0)
    s = _Sound(y, rate, a - 0.1, b + 0.1)
    quiet = floor + edges.VOICED_DB
    slack0, slack1 = (0.05 if _sure(w) else 0.5 * span(w) for w in (first, last))
    here, top = s.peak(float(first["t0"]) - slack0, float(last["t1"]) + (0.05 if _sure(last) else -slack1))
    began = None
    if not any(_sure(w) for w in words[w0 : w1 + 1]):
        # The recogniser wrote it, nothing in the sound answers to it: no voice between the words around it ...
        p, n = float(prev["t1"]) if prev else a, float(nxt["t0"]) if nxt else b
        if n - p < SHORTEST_S and s.peak(p, max(p, n))[1] <= loud:
            return None
        if prev and nxt and w0 == w1 and _again(first, nxt):  # ... or it wrote the next word twice
            q0, q1, _, falls = _boundary(s, here, n + (0 if _sure(nxt) else 0.5 * span(nxt)), (top, top), quiet)
            began = _said_before(y, rate, float(prev["t0"]), q0, q1 if q1 > q0 else n)
            if began is None or not began - 0.02 <= here <= began + SAME_S + 0.05:
                began = None  # nor is the loudest sound there the one that word is made of
                if _voices_differ(y, rate, here, s.peak(q1, float(nxt["t1"]) + 0.05)[0]) > SAME_VOICE_DB:
                    return None
    near = True
    c0 = c1 = None
    if prev:
        lo = float(prev["t1"]) if _sure(prev) else float(prev["t0"]) + 0.4 * span(prev)
        # letters the aligner did not place can be far off: then the loudest place of what goes is the limit
        hi = max(lo, float(first["t0"]) + 0.04 if _sure(first) else min(here, float(first["t0"]) + slack0))
        if float(first["t0"]) - lo < BREATH and _sure(prev) and _sure(first):  # they touch (as at the end, below)
            lo -= min(NEAR_LETTER_S, 0.4 * span(prev))
        if began is not None:
            lo, hi = began - 0.04, began + 0.03
        q0, q1, _, falls = _boundary(s, lo, hi, (s.peak(float(prev["t0"]), lo)[1], top), quiet)
        c0, near = _before_attack(y, rate, min(q1, q0 + QUIET_GAP), lo, fps), falls
        left_open = q1 - q0 < BREATH
    else:
        c0, left_open = max(0.0, float(first["t0"]) - 0.5), False
    if nxt:
        hi = float(nxt["t0"]) if _sure(nxt) else float(nxt["t0"]) + 0.5 * span(nxt)
        lo = min(hi, float(last["t1"]) if _sure(last) else max(here, float(last["t1"]) - slack1))
        if hi - lo < BREATH and _sure(last) and _sure(nxt):  # they touch: the aligner's one time between them can be off
            lo, hi = lo - min(NEAR_LETTER_S, 0.4 * span(last)), hi + min(NEAR_LETTER_S, 0.4 * span(nxt))
        q0, q1, _, falls = _boundary(s, lo, hi, (top, s.peak(hi, float(nxt["t1"]))[1]), quiet)
        c1, near = max(q0, q1 - (BREATH if left_open else QUIET_GAP)), near and falls
    else:
        c1 = min(end, float(last["t1"]) + 0.5)
    if c1 <= c0:
        return None
    return {"cut0": c0, "cut1": c1, "join": "quiet" if near else "close"}


def run_together(env: np.ndarray, hop: float, words: Sequence[dict], playing: Iterable[int]) -> list[int]:
    """The words of ``playing`` that run into a neighbour: taken out, their cut may be heard (``place`` would most likely
    say ``close``). Read from the level alone, so that a long recording is looked through at once; for a word the aligner
    did not place there is nothing to look between, so it counts as one."""
    quiet = levels(env)[0] + edges.VOICED_DB

    def part(a: float, b: float) -> np.ndarray:
        i = max(0, int(min(a, b) / hop))
        return env[i : max(i + 1, math.ceil(max(a, b) / hop))]

    def close(a: dict, b: dict, before: float, after: float) -> bool:
        gap, tops = part(float(a["t1"]) - before, float(b["t0"]) + after), [part(x["t0"], x["t1"]) for x in (a, b)]
        if not len(gap) or not all(map(len, tops)):
            return False
        low = float(gap.min())
        return low > quiet and low > min(float(t.max()) for t in tops) - DIP_DB

    out = []
    for i in playing:
        w = words[i]
        if (
            not _sure(w)
            or (i > 0 and close(words[i - 1], w, 0.02, 0.03))
            or (i + 1 < len(words) and close(w, words[i + 1], 0.02, 0.02))
        ):
            out.append(i)
    return out


def _before_attack(y: np.ndarray, rate: int, t: float, lo: float, fps: float) -> float:
    """``t`` on a frame of the recording: the nearest one, but not a later one that lets in the attack of the next sound
    (a tick a few milliseconds long, heard on its own once the sound is gone), unless the kept word would lose more."""
    if fps <= 0:
        return t
    near = round(t * fps) / fps
    if near <= t or near - 1 / fps < lo:
        return near

    def rough(a: float, b: float) -> float:
        cut = y[max(0, int(a * rate)) : int(b * rate)]
        return float(np.abs(np.diff(cut, 2)).max()) if len(cut) > 2 else 0.0

    return near - 1 / fps if rough(t - 0.005, near + 0.005) > 3 * rough(t - 0.025, t - 0.005) else near


def on_frames(c0: float, c1: float, fps: float) -> tuple[float, float]:
    """The cut points on the recording's frames, at least one frame apart."""
    a, b = round(c0 * fps), round(c1 * fps)
    return a / fps, max(a + 1, b) / fps


# ------------------------------------------------------------------------------------------------ out of the pieces
def runs(out: Collection[int], playing: Collection[int], words: Sequence[dict]) -> list[tuple[int, int]]:
    """The words of ``out`` as runs of neighbours. Words between them and the next one that plays go with them, where
    they are out too and close by: one cut, not two with a rest of sound between them."""
    got: list[list[int]] = []
    for k in sorted(out):
        a = b = k
        while a - 1 >= 0 and a - 1 not in playing and float(words[k]["t0"]) - float(words[a - 1]["t1"]) <= NEAR_S:
            a -= 1
        while b + 1 < len(words) and b + 1 not in playing and float(words[b + 1]["t0"]) - float(words[k]["t1"]) <= NEAR_S:
            b += 1
        if a > 0 and a - 1 not in playing or b + 1 < len(words) and b + 1 not in playing:
            a = b = k  # a whole passage is out here: only this word's own place counts
        if got and a <= got[-1][1] + 1:
            got[-1][1] = max(got[-1][1], b)
        else:
            got.append([a, b])
    return [(a, b) for a, b in got]


def take_out(
    pieces: list[dict],
    words: Sequence[dict],
    out: Collection[int],
    playing: Collection[int],
    where: Callable[[int, int], dict | None],
    fps: float,
    duration: float,
    by_words: bool = True,
) -> tuple[list[dict], list[dict]]:
    """``pieces`` (playing order) without the words ``out``. ``playing``: the words the pieces played before;
    ``where``: ``place`` for a run of words; ``by_words``: the edit goes by its words, so what is left of a piece without
    one goes too, and a piece that never had one is not touched. Returns the pieces and, per run, its words, its cut points and how it joins."""
    stay = set(playing) - set(out)
    done = []
    for w0, w1 in runs(out, stay, words):
        mine = [k for k in range(w0, w1 + 1) if k in out]
        got = where(w0, w1)
        if got is None:
            done.append({"w0": w0, "w1": w1, "out": mine, "join": "silent"})
            continue
        c0, c1 = on_frames(got["cut0"], got["cut1"], fps)
        new = []
        for p in pieces:
            a, b = float(p["src0"]), float(p["src1"])
            if by_words and not p.get("sids") or c1 <= a + 1e-6 or c0 >= b - 1e-6:
                new.append(p)
                continue
            for x, z in ((a, min(b, c0)), (max(a, c1), b)):
                # what is left without a word that plays was only there for the word that went
                if z - x > 1e-6 and (
                    any(x - 0.03 <= _mid(words[k]) < z + 0.03 for k in stay) if by_words else z - x >= SHORTEST_S - 1e-6
                ):
                    new.append(dict(p, src0=round(x, 4), src1=round(z, 4), sids=list(p.get("sids") or [])))
        pieces = new
        done.append({"w0": w0, "w1": w1, "out": mine, "cut0": c0, "cut1": c1, "join": got["join"]})
    return _long_enough(pieces, fps, duration), done


def _mid(w: dict) -> float:
    return (float(w["t0"]) + float(w["t1"])) / 2


def _long_enough(pieces: list[dict], fps: float, duration: float) -> list[dict]:
    """Pieces under ``SHORTEST_S`` grown to it, half to each side, never into another piece."""
    order = sorted(pieces, key=lambda p: p["src0"])
    for k, p in enumerate(order):
        need = math.ceil((SHORTEST_S - (p["src1"] - p["src0"])) * fps - 1e-3)
        if need <= 0:
            continue
        lo = order[k - 1]["src1"] if k else 0.0
        hi = order[k + 1]["src0"] if k + 1 < len(order) else duration
        left, right = (max(0, math.floor(x * fps + 1e-3)) for x in (p["src0"] - lo, hi - p["src1"]))
        r = min(right, max(need - need // 2, need - left))
        p["src0"] = round(p["src0"] - min(left, need - r) / fps, 4)
        p["src1"] = round(p["src1"] + r / fps, 4)
    return pieces


def off_the_rows(rows: list[dict], order: Callable[[dict], object], out: Collection[int], words: Sequence[dict]) -> list[dict]:
    """The sentences (``rows``: ``w0``..``w1``) that play, in ``order``, without the words of ``out`` that open or close the
    video, and without a row that has nothing else left: the video then starts and ends on a word that plays. Words
    between two that play stay in their row (``take_out``)."""
    rows = sorted((dict(r) for r in rows if set(range(r["w0"], r["w1"] + 1)) - set(out)), key=order)
    if not rows:
        return rows
    head, tail = rows[0], rows[-1]
    old = [(r["w0"], r["w1"]) for r in (head, tail)]
    while head["w0"] in out:
        head["w0"] += 1
    while tail["w1"] in out:
        tail["w1"] -= 1
    for r, was in zip((head, tail), old, strict=True):
        if (r["w0"], r["w1"]) != was:
            ws = words[r["w0"] : r["w1"] + 1]
            r |= {"t0": ws[0]["t0"], "t1": ws[-1]["t1"], "text": " ".join(str(w["w"]) for w in ws)}
    return rows


def heard(words: Sequence[dict], done: Iterable[dict]) -> list[dict]:
    """``words`` as they are heard beside the cuts: a neighbour the recogniser timed into a removed word ends (or starts)
    at the cut."""
    got = list(words)
    for d in done:
        if "cut0" not in d:
            continue
        a, b = d["w0"] - 1, d["w1"] + 1
        if a >= 0 and float(got[a]["t0"]) < d["cut0"] < float(got[a]["t1"]):
            got[a] = {**got[a], "t1": round(d["cut0"], 4)}
        if b < len(got) and float(got[b]["t0"]) < d["cut1"] < float(got[b]["t1"]):
            got[b] = {**got[b], "t0": round(d["cut1"], 4)}
    return got


def note(item: dict, words: Sequence[dict]) -> str | None:
    """What a person has to know about a word they took out, in plain words. None when the cut is in the quiet."""
    said = " ".join(str(words[k]["w"]) for k in item["out"])
    t = float(words[item["out"][0]]["t0"])
    at = f"{int(t // 60)}:{t % 60:05.2f}"
    if item["join"] == "silent":
        return f"“{said}” at {at} has no sound of its own: it leaves the captions, the sound stays as it is"
    if item["join"] == "close":
        return f"“{said}” at {at} runs into the word beside it without a gap: it is cut at the best place, listen to it there"
    return None
