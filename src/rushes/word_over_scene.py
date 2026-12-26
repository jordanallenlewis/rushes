"""A word that sounds on over a cut in the recording keeps its end (#995).

A recording that is itself edited can cut to another picture while the last word before it still sounds. A piece never
shows the next shot, so it ends on that cut, and the end of the word was lost. Here the sound of such a word runs on
under the next picture, where the quiet before the next word leaves room for it (``split`` on the piece after the join,
``rushes.timeline``). Where it does not (the last piece, a sting or a copied opening after it, words right at the start of the
next piece) the piece itself runs on to the end of the word, and the render holds the last picture of the shot over it.
A noise that starts on the cut is not the word (``rushes.same_sound``): where that is not sure, the piece ends on the cut.

Invariants:
- A kept part never ends inside a word that surely still sounds, also on a scene cut. Test: tests/test_word_over_scene.py::test_no_kept_part_ends_inside_a_word_that_still_sounds
- A noise that starts on a cut in the recording stays out. Test: tests/test_word_over_scene.py::test_a_noise_on_the_cut_is_no_end_of_the_word
- No sound of a word the cut removes, and none the privacy scan dropped, comes in. Test: tests/test_word_over_scene.py::test_removed_and_private_speech_stays_out
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections.abc import Callable, Iterable
from itertools import accumulate

import numpy as np

from . import edges
from .same_sound import Sound, goes_on
from .timeline import heard_pieces, sound_shift

LEAST_S = 0.02  # less than this over the cut is not heard as missing
MOST_S = 0.6  # the end of one word; a sound that goes on for longer belongs to something else
DIP_DB = 6.0  # where a longer sound falls this far under the word, the word is over
SHUT_S, LETTER_S = 0.09, 0.16  # the longest quiet before a last letter, and the longest such letter
AIR_S = 0.03  # kept after the word's sound, for the fade
TOLD_S = 0.06  # a shorter rest after a cut cannot be told from another sound, nor heard as one: it stays the word's
WRITTEN_S = 0.06  # a word written to end this long after a cut goes on there, whatever its sound does
INSIDE_S = 0.03  # a piece that ends further than this before the written end of its word ends inside it (``cut.validate``)
CLEAR_S = 0.05  # the word's sound ends at least this long before the next word starts


def sounds_until(
    env: np.ndarray, word: dict, end: float, floor: float, hi: float, sound: Sound | None = None, cuts: Iterable[float] = ()
) -> tuple[float, float]:  # fmt: skip
    """Where the sound of ``word``, still heard at ``end``, stops (``end`` when it is over there), and how far it may be
    followed: ``hi``, or less where another sound starts.
    ``env``: the voice's level per ``edges.HOP``; ``floor``: its quiet level. ``sound``: the recording itself (None: go by
    the level alone): where what is heard after one of the ``cuts`` in it may well be another sound that starts there, the
    word is over on that cut, or where it is written to end if that is clearly later."""
    stop, written = _loud_until(env, word, end, floor, hi), float(word["t1"])
    if stop - end > LEAST_S and stop < written:
        stop = _last_letter(env, stop, written, edges.local_floor(env, min(written, end), floor), min(hi, end + MOST_S))
    for c in sorted(cuts) if sound is not None else ():
        if stop - max(end, c) > TOLD_S and not goes_on(sound, env, written, c, stop):
            if written - c < WRITTEN_S:
                return max(end, min(stop, c)), min(hi, max(end, c))
            return max(end, min(stop, written)), min(hi, max(end, written + AIR_S))
    return stop, hi


def _last_letter(env: np.ndarray, stop: float, written: float, floor: float, hi: float) -> float:
    """Where a word is over that is written to go on after its sound stops at ``stop``: a mouth is shut for a moment before
    a last t, k or p, which is short itself. After a longer quiet, or when it goes on for longer, it is another sound."""
    onset = edges.onset_after(env, stop, floor, within=SHUT_S)
    if onset is not None and onset < written:
        over = edges.voice_end(env, onset + edges.DIP_FRAMES * edges.HOP, floor, hi=hi)
        stop = over if over - onset <= LETTER_S else stop
    a, b = round(stop / edges.HOP), round(written / edges.HOP)
    quiet = 0 < written - stop <= LETTER_S and written <= hi and bool(np.all(env[a:b] <= floor + edges.VOICED_DB))
    return written if quiet else stop


def _loud_until(env: np.ndarray, word: dict, end: float, floor: float, hi: float) -> float:
    hop = edges.HOP
    floor = edges.local_floor(env, min(float(word["t1"]), end), floor)
    # it has to sound without a break from the word's last letters to ``end``: what starts later is no part of it
    if edges.voice_end(env, min(float(word["t1"]), end), floor, max_fwd=MOST_S + 1.0) <= end + LEAST_S:
        return end
    top = min(end + MOST_S, hi, len(env) * hop)
    stop = edges.voice_end(env, end, floor, hi=top, max_fwd=MOST_S)
    if stop < top - hop / 2 or top <= end:
        return max(end, stop)
    a, b = round(end / hop), max(round(end / hop) + 1, round(top / hop))  # it runs into something: end in the deepest dip
    k = a + int(np.argmin(env[a:b]))
    here = float(np.max(env[max(0, a - 3) : a + 1], initial=-180.0))
    return k * hop if here - float(env[min(k, len(env) - 1)]) >= DIP_DB else (top if hi <= end + MOST_S else end)


def mend(
    pieces: list[dict],
    words: list[dict],
    playing: Callable[[dict], bool],
    env: np.ndarray,
    floor: float,
    scenes: Iterable[float],
    fps: float,
    out_fps: float,
    duration: float,
    keep_out: Iterable[tuple[float, float]] = (),
    *,
    final: bool,
    apart: Iterable[int] = (),
    sound: Sound | None = None,
) -> list[dict]:
    """Give every word its end that sounds on over a scene cut its piece ends on. ``pieces`` are changed in place;
    returns ``{piece, word, said, t, over_s, frames, how, why}`` per word (``said``: when it is written), ``how``: ``under`` (its sound runs on under the next
    picture) or ``held`` (the piece runs on with a held picture).

    ``final`` False: the pieces are not in their last places yet, so only what needs a longer piece is done. True: the rest,
    on placed pieces, without changing any length. ``playing``: whether the edit plays a word; ``keep_out``: stretches (take
    seconds) nobody may hear; ``apart``: the pieces something is put behind later (an intro clip), so that no sound of theirs
    can run on under the next one; ``sound``: the recording's own, to tell the word from a noise that starts on the cut."""
    cuts, done = sorted(float(s) for s in scenes), []
    keep_out, apart, starts = list(keep_out), set(apart), word_starts(words)
    for k, p in enumerate(pieces):
        end = float(p["src1"])
        if p.get("loud"):
            continue
        word = said(words, starts, p, playing, last=True) if _near_a_cut(end, cuts, fps) else None
        if word is None:
            continue
        hi = _limit(words, starts, word, end, duration, keep_out)
        stop, hi = sounds_until(env, word, end, floor, hi, sound, [c for c in cuts if c >= end - 1 / fps - 1e-6])
        if stop - end <= LEAST_S or not _over_a_cut(end, stop, cuts, fps):
            continue
        n = _frames(stop, end, hi, out_fps)
        if not n:
            continue
        q = pieces[k + 1] if k + 1 < len(pieces) else None
        if q is not None and 0 <= float(q["src0"]) - end <= 0.5 / fps:
            continue  # the next piece goes on in the same sound
        row = {"piece": k, "word": str(word["w"]), "t": round(end, 3), "over_s": round(stop - end, 3), "frames": n,
               "said": [round(float(word["t0"]), 3), round(float(word["t1"]), 3)]}  # fmt: skip
        if (
            q is not None
            and k not in apart
            and _together(p, q, final)
            and n <= _quiet_frames(q, words, starts, playing, env, floor, out_fps)
        ):
            if not final:
                continue
            q["split"] = {
                "kind": "L", "frames": n, "s": sound_shift(n, out_fps), "cause": "word",
                "reason": f"'{word['w']}' sounds on for {stop - end:.2f} s over a cut in the recording: its sound runs on under "
                          "the next picture",
            }  # fmt: skip
            _ends(p, word, stop)
            done.append(row | {"how": "under", "why": q["split"]["reason"]})
            continue
        if final:
            continue
        frames = _frames(stop, end, hi, fps)
        new = round(min(end + frames / fps, max(end, _room(pieces, k, duration))), 4)
        if new <= end or new < float(word["t1"]) - INSIDE_S:  # no room for all of it: better on the cut than inside the word
            continue
        p["src1"], p["over"] = new, [min((c for c in cuts if c >= end - 1 / fps - 1e-6), default=end), new]
        _ends(p, word, stop)
        why = f"'{word['w']}' sounds on for {stop - end:.2f} s over a cut in the recording: the last picture is held until it is over"
        done.append(row | {"frames": round((new - end) * out_fps), "how": "held", "why": why})
    return done


def lost(
    pieces: list[dict],
    words: list[dict],
    playing: Callable[[dict], bool],
    env: np.ndarray,
    floor: float,
    scenes: Iterable[float],
    fps: float,
    duration: float,
    keep_out: Iterable[tuple[float, float]] = (),
    out_fps: float | None = None,
    sound: Sound | None = None,
) -> list[dict]:
    """The words of a finished edit that a cut in the recording takes the end of, ``{word, t, out, missing_s}``: what the
    last check goes by (qa ``word_endings``). ``pieces``: the EDL's rows. What a new cut could not give back is no fault of the
    edit: less than one frame of room before what must stay out, or before a piece that plays that moment itself. A word
    that ``mend`` gave its end is measured from where ``mend`` did, so that both come to the same end."""
    cuts, out, keep_out, starts = sorted(float(s) for s in scenes), [], list(keep_out), word_starts(words)
    for k, (p, h) in enumerate(zip(pieces, heard_pieces(pieces))):
        if p.get("loud"):
            continue
        end, q = float(h["src1"]), pieces[k + 1] if k + 1 < len(pieces) else {}
        if q and 0 <= float(q["src0"]) - float(p["src1"]) <= 0.5 / fps:
            continue
        if _held_past_a_cut(p, cuts):
            continue  # ``mend`` gave the word its end, or the last picture of the shot stands still there anyway
        at = float(p["src1"]) if (q.get("split") or {}).get("cause") == "word" else end
        word = said(words, starts, p, playing, last=True) if _near_a_cut(at, cuts, fps) else None
        if word is None:
            continue
        hi = _limit(words, starts, word, at, duration, keep_out)
        stop, hi = sounds_until(env, word, at, floor, hi, sound, [c for c in cuts if c >= at - 1 / fps - 1e-6])
        if stop - end <= LEAST_S or not _over_a_cut(at, stop, cuts, fps):
            continue
        rates, room = (
            {fps, out_fps or fps},
            min(hi, _room(pieces, k, duration)),
        )  # a held picture counts in the one, sound in the other
        whole = min(at + _frames(stop, at, room, rate) / rate for rate in rates)
        if whole - end > 0.9 / min(rates) and whole >= float(word["t1"]) - INSIDE_S + 0.002:  # the stored times are rounded
            row = {"word": str(word["w"]), "t": round(end, 3), "missing_s": round(stop - end, 3)}
            out.append(row | ({"out": round(float(h["out1"]), 3)} if "out1" in h else {}))
    return out


def _held_past_a_cut(p: dict, cuts: list[float]) -> bool:
    """Whether piece ``p`` ends on a held picture that covers what the recording shows after a cut."""
    rows = p.get("hold") or []
    held = bool(rows) and "f1" in p and int(rows[-1][1]) == int(p["f1"]) - int(p["f0"])
    return held and any(float(p["src1"]) - MOST_S - 2 * AIR_S <= c < float(p["src1"]) for c in cuts)


def _over_a_cut(end: float, stop: float, cuts: list[float], fps: float) -> bool:
    """Whether the recording cuts to another picture where the piece ends, or before the word is over."""
    return any(end - 1 / fps - 1e-6 <= c <= stop for c in cuts)


def _near_a_cut(end: float, cuts: list[float], fps: float) -> bool:
    """``_over_a_cut`` for the longest end a word can have: spares the other pieces the look at their sound."""
    return _over_a_cut(end, end + MOST_S, cuts, fps)


def word_starts(words: list[dict]) -> list[float]:
    """Where the words start, for ``said``."""
    return list(accumulate((float(w["t0"]) for w in words), max))  # in order also where two overlap


def said(words: list[dict], starts: list[float], p: dict, playing: Callable[[dict], bool], *, last: bool) -> dict | None:
    """The first or the last word piece ``p`` plays. ``starts``: ``word_starts(words)``."""
    a, b = bisect_left(starts, float(p["src0"]) - 0.03), bisect_left(starts, float(p["src1"]))
    return next((words[i] for i in (range(b - 1, a - 1, -1) if last else range(a, b)) if playing(words[i])), None)


def _room(pieces: list[dict], k: int, duration: float) -> float:
    """How far piece ``k`` may run on in the recording: up to the next moment another piece plays."""
    end = float(pieces[k]["src1"])
    return min([duration, *(a for i, o in enumerate(pieces) if i != k and (a := float(o["src0"])) >= end - 1e-6)])


def _limit(
    words: list[dict], starts: list[float], word: dict, end: float, duration: float, keep_out: list[tuple[float, float]]
) -> float:
    """How far the sound of ``word`` may be followed: up to the next word, and never into what nobody may hear. The next
    word can be written to start before this one ends, and an "uh" can sound anywhere in the gap it was found in."""
    first = bisect_left(starts, float(word["t0"]) - 1e-6)
    after = next((words[i] for i in range(first, len(words)) if words[i]["i"] > word["i"]), None)
    hi = duration if after is None else max(end, min(float(after["t0"]), float(after.get("gap_t0", after["t0"]))) - 0.01)
    return min([hi, *(max(end, float(a)) for a, b in keep_out if float(b) > end)])


def _frames(stop: float, end: float, hi: float, fps: float) -> int:
    """Whole frames from ``end`` that hold the word up to ``stop`` with a little air, and nothing from ``hi`` on."""
    n = math.ceil((stop + AIR_S - end) * fps - 1e-6)
    return max(0, min(n, math.floor((hi - end) * fps + 1e-6)))


def _ends(p: dict, word: dict, stop: float) -> None:
    """The word ends where it is heard to end, for the captions and every later step."""
    span = [word["t0"], word["t1"]]
    rows = p.get("word_ends") or []
    rest = [r for r in rows if list(r[:2]) != span]
    if len(rest) < len(rows) or stop > float(word["t1"]):
        p["word_ends"] = [*rest, [*span, round(stop, 3)]]


def _together(p: dict, q: dict, final: bool) -> bool:
    """Whether the two pieces play right after each other: no sting between them, no copied opening before its body."""
    if bool(p.get("cold_open")) != bool(q.get("cold_open")) or q.get("loud"):
        return False
    return not final or ("f1" in p and int(p["f1"]) == int(q["f0"]))


def _quiet_frames(
    q: dict,
    words: list[dict],
    starts: list[float],
    playing: Callable[[dict], bool],
    env: np.ndarray,
    floor: float,
    out_fps: float,
) -> int:
    """How many output frames of piece ``q`` play before its first word may be heard."""
    first = said(words, starts, q, playing, last=False)
    if first is None:
        return 0
    onset = edges.onset_back(env, float(first["t0"]), floor, lo=float(q["src0"]))
    return max(0, math.floor((min(onset, float(first["t0"])) - CLEAR_S - float(q["src0"])) * out_fps + 1e-6))
