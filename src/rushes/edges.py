"""edges: how an edit begins and ends, and where its pauses stay (PACE, findings 52 and 53).

Everything here reads the voice's level envelope (``rushes.trims.envelope_file``, 10 ms frames) and the word times,
never a model. Its callers take a loud, steady background out of that envelope first (``rushes.voice_activity``):

* ``onset_back`` / ``voice_end``: where the voice really starts and stops. Whisper's word times can be a second late
  (and a number such as "2023" was never aligned), so the first word's own time is not trusted: the start walks back
  along the envelope to the first frame of the voiced run. The end walks forward to the last voiced frame.
* ``edge_fragments``: a sentence that is cut off by the edge of the source (the recording stops, or begins, with the
  voice still going) is a fragment. The cut drops it and says so (an EDL warning); ``edits.json`` ``keep`` overrides.
* ``fit_edges``: the lead-in beat (``cut.lead_in``) and the tail beat (``cut.tail``) around the first and last word, never
  before the scene start the analyze stage found (a black card ends there), never into speech the cut removes.
* ``KeyPoints``: which sentences end on a key point, so the cut keeps a longer pause after them (``cut.key_pause``).
  Per-sentence salience from the plan stage is read when there is one; the rules fallback (a question, a colon, a pause
  before a stressed word) stands behind the same interface.
* ``edges_gate``: the qa gate ``edges_clean`` on the finished edit.
* ``unclean_words``: which words of a recording the video could not start or end on. It plans each as the cut does
  (``fit_edges``) and asks ``edges_gate``, so the storyboard and the final check judge the sound by one rule. The check
  also lets every approved ending pass, and sees a picture cut right at the first word, which the storyboard cannot.

Floors and thresholds are relative: the voice's own quiet level (10th percentile of the envelope, never below -70 dBFS)
plus a margin, so a quiet room and a noisy one are judged alike.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterator
from typing import Any, Callable, Protocol

import numpy as np

HOP = 0.01  # envelope frame (s)
DIGITAL_SILENCE = -90.0  # frames under this are digital silence (a black card), not a quiet room
FLOOR_MIN = -70.0  # the quiet level is never taken lower than this (digital silence reads -180)
VOICED_DB = 6.0  # voiced = floor + this
FRAGMENT_DB = 10.0  # a fragment's voice is still this far over the floor at the source edge
EDGE_TOL = 0.15  # a word this close to the source's first/last instant touches it
MAX_BACK = 1.0  # the longest walk back to an onset; a longer voiced run is noise, not a word
NO_LENGTH_S = 0.03  # a word this short is one instant: the aligner found no length for it
SHORTEST_S = 0.15  # no piece is made shorter (the validator refuses under 0.12 s, and the frames take some of it)
DIP_FRAMES = 3  # a dip this short (30 ms) inside a word does not end the voiced run
SENTENCE_END = re.compile(r"[.?!][\"')]*$")
MIN_START_LEAD = 0.1  # gate: the first piece starts at least this long before the onset
MIN_SOURCE_END = 0.15  # gate: the last kept word ends at least this long before the source end
BUS_HEAD_S = 0.15
BUS_TAIL_S = 0.1
SENTENCE_GAP = 0.4  # quiet after a word's voice this long is a sentence pause
RUN_ON_S = 0.2  # the voice that follows a sentence's last word within this long (no real pause) runs on: it is not an ending
RELEASE_S = 0.08  # a sound this short after a stop's closure is the release of a final d, t, k or p, not the next word
FOLLOW_GAP = 0.07  # the tail stops this long before voice that follows the last word (a 24 fps frame snap stays clear)


def _eye_open(sample: dict) -> bool | None:
    """The eye state recorded by an optional richer face engine.

    ``analyze`` deliberately accepts a few common engine spellings so edge selection does not depend on one landmark
    implementation.  A track without an eye signal is not guessed from the face box.
    """
    if "blink" in sample and sample["blink"] is not None:
        return not bool(sample["blink"])
    for key in ("eyes_open", "eye_open", "eye_openness"):
        if sample.get(key) is not None:
            value = sample[key]
            return bool(value) if isinstance(value, bool) else float(value) >= 0.45
    if sample.get("ear") is not None:
        return float(sample["ear"]) >= 0.18
    return None


def _settled(sample: dict) -> bool:
    """Whether a face sample is a deliberate-looking still frame rather than a moving transition."""
    if sample.get("settled") is not None:
        return bool(sample["settled"])
    if sample.get("motion") is not None:
        return float(sample["motion"]) <= 0.04
    return True


def click_spans(pause: np.ndarray, sr: int) -> Iterator[tuple[int, int, int]]:
    """Yield isolated 5–40 ms bursts as (start, exclusive end, fade length) in samples."""
    n = max(1, round(sr * 0.005))
    blocks = pause[: len(pause) // n * n].reshape(-1, n)
    if len(blocks) < 6:
        return
    power = np.mean(blocks**2, axis=1)
    hot = np.flatnonzero(power > max(1e-6, 32 * float(np.median(power))))
    for burst in np.split(hot, np.flatnonzero(np.diff(hot) > 1) + 1):
        if not 0 < len(burst) <= 8 or burst[0] < 2 or burst[-1] + 2 >= len(blocks):
            continue
        a, b = burst[0] - 1, burst[-1] + 2
        if power[a - 1] > 1e-5 or power[b] > 1e-5:
            continue
        yield int(burst[0]) * n, (int(burst[-1]) + 1) * n, n


def clean_inpoint(
    start: float, onset: float, min_lead_s: float, face_samples: list[dict] | None
) -> tuple[float, str | None, bool]:
    """Choose an eyes-open, settled first frame without crossing the minimum speech lead.

    Returns ``(inpoint, reason, needs_fade)``.  No face in the window leaves the source edge alone; face samples with
    no usable clean frame request a short fade from black so a blink or motion frame is not presented as a hard cut.
    """
    limit = onset - min_lead_s
    rows = [
        s for s in (face_samples or []) if s.get("box") is not None and start - 1e-6 <= float(s.get("t", -1e9)) <= limit + 1e-6
    ]
    if not rows:
        return start, None, False
    signalled = [s for s in rows if _eye_open(s) is not None]
    clean = [s for s in signalled if _eye_open(s) and _settled(s)]
    if clean:
        chosen = min(clean, key=lambda s: float(s["t"]))
        at = max(start, min(limit, float(chosen["t"])))
        return at, "eyes-open settled face sample", False
    return start, "no eyes-open settled face sample", True


def floor_db(env: np.ndarray) -> float:
    """The voice's own quiet level: the 10th percentile of the envelope, or 25 dB under its median for a take that is
    voiced nearly throughout (the 10th percentile within 10 dB of a median over -45 dBFS), never below ``FLOOR_MIN``."""
    if len(env) == 0:
        return FLOOR_MIN
    x = np.asarray(env, dtype=float)
    live = x[x > DIGITAL_SILENCE]  # a black card's digital silence says nothing about the room's noise floor
    x = np.maximum(live if len(live) >= len(x) // 10 else x, FLOOR_MIN)
    p10, med = float(np.percentile(x, 10)), float(np.median(x))
    return max(FLOOR_MIN, p10 if med - p10 >= 10.0 or med <= -45.0 else med - 25.0)


SPEECH_BELOW_DB = 30.0  # room tone this far under the speech's own level (90th percentile) is never voice


def speech_relative_floor(env: np.ndarray) -> float:
    """`floor_db`, raised when it sits so far under the speech that ordinary room tone would read as voice: a voice track
    that is gated to near silence in places has a 10th percentile 10 dB below its room tone, which then counted as sound
    and made a clean lead-in 'voiced at the first frame'. The voiced threshold is then at least 24 dB under the speech."""
    floor = floor_db(env)
    if len(env) == 0:
        return floor
    return max(floor, float(np.percentile(env, 90)) - SPEECH_BELOW_DB)


LOCAL_S = 1.5  # s each side of an instant that say how loud the background is there
LOCAL_BELOW_DB = 16.0  # the background there is never put closer than this to the speech before it: voiced = 10 dB under


def local_floor(env: np.ndarray, t: float, floor: float, hop: float = HOP) -> float:
    """The background's level around ``t``: the 10th percentile of the ``LOCAL_S`` on each side, never under the take's
    own ``floor`` and never within ``LOCAL_BELOW_DB`` of the speech before ``t`` (its 90th percentile). One floor for a
    whole walk reads the noise of its louder street as voice."""
    a, m, b = (max(0, min(len(env), int(round(x / hop)))) for x in (t - LOCAL_S, t + 0.05, t + LOCAL_S))
    if m <= a:
        return floor
    return max(floor, min(float(np.percentile(env[a:b], 10)), float(np.percentile(env[a:m], 90)) - LOCAL_BELOW_DB))


def _i(t: float, n: int, hop: float = HOP) -> int:
    return max(0, min(n - 1, int(round(t / hop))))


def onset_back(
    env: np.ndarray,
    t: float,
    floor: float,
    lo: float = 0.0,
    margin: float = VOICED_DB,
    max_back: float = MAX_BACK,
    hop: float = HOP,
) -> float:
    """The start of the voiced run that ``t`` lies in (or just before): walk back while the level stays over
    ``floor + margin`` (dips of 30 ms do not end it), never before ``lo``. ``t`` itself when no voice is near it, or when
    the run reaches back more than ``max_back`` (room noise, not a word)."""
    n = len(env)
    if n == 0:
        return t
    thr = floor + margin
    i = _i(t, n, hop)
    if not np.any(env[max(0, i - 1) : i + 3] > thr):
        return t
    lo_i = max(0, int(round(lo / hop)))
    j, k, gap = i, i, 0
    while k > lo_i:
        k -= 1
        if (i - k) * hop > max_back:
            return t
        if env[k] > thr:
            j, gap = k, 0
        else:
            gap += 1
            if gap > DIP_FRAMES:
                break
    return max(lo, round(j * hop, 4)) if j < i else t


def voice_end(
    env: np.ndarray,
    t: float,
    floor: float,
    hi: float | None = None,
    margin: float = VOICED_DB,
    max_fwd: float = 0.5,
    hop: float = HOP,
) -> float:
    """Where the voice that is sounding at word end ``t`` stops: the first frame from just before ``t`` that starts 30 ms
    under ``floor + margin``, at most ``max_fwd`` later (the cap when the voice runs on) and never past ``hi``."""
    n = len(env)
    top = hi if hi is not None else n * hop
    if n == 0:
        return min(t, top)
    thr = floor + margin
    k = _i(t - 0.03, n, hop)
    end_k = min(n, int(round((t + max_fwd) / hop)))
    if k < end_k:
        quiet = np.append(env[k : end_k + DIP_FRAMES - 1] <= thr, [True] * DIP_FRAMES)  # past the recording all is quiet
        still = np.all([quiet[i : i + end_k - k] for i in range(DIP_FRAMES)], axis=0)
        if len(first := np.flatnonzero(still)):
            return min(round((k + int(first[0])) * hop, 4), top)
    return min(round(end_k * hop, 4), top)


def pause_follows(
    env: np.ndarray, t: float, floor: float, min_pause: float = RUN_ON_S, margin: float = VOICED_DB, hop: float = HOP
) -> bool:
    """Is the voice after the word ending at ``t`` quiet for ``min_pause`` or more before it sounds again? A recogniser's
    full stop does not make a pause: speech that follows within ``min_pause`` of the voice's end runs on (the cut would
    stop inside it). The release of a final stop ("end.", "it.") belongs to its word. Quiet to the end of the recording, or an
    empty envelope, counts as a pause. Quiet is judged against the background around ``t`` (``local_floor``): street
    noise in a pause is not the voice running on."""
    if len(env) == 0:
        return True
    floor = local_floor(env, t, floor, hop)
    ve = voice_end(env, t, floor, margin=margin, hop=hop)
    nxt = onset_after(env, ve, floor, within=min_pause, margin=margin, hop=hop)
    if nxt is None or nxt - ve >= min_pause - 1e-6:
        return True
    end = voice_end(env, nxt + DIP_FRAMES * hop, floor, margin=margin, hop=hop)
    if end - nxt > RELEASE_S + 1e-6:
        return False
    after = onset_after(env, end, floor, within=min_pause, margin=margin, hop=hop)
    return after is None or after - end >= min_pause - 1e-6


def onset_after(
    env: np.ndarray, t: float, floor: float, within: float = 3.0, margin: float = VOICED_DB, hop: float = HOP
) -> float | None:
    """The first voiced frame at or after ``t`` (None when there is none within ``within`` s)."""
    n = len(env)
    thr = floor + margin
    for k in range(_i(t, n, hop), min(n, int(round((t + within) / hop)))):
        if env[k] > thr:
            return round(k * hop, 4)
    return None


# ------------------------------------------------------------------------------------------------ fragments


def edge_fragments(
    words: list[dict],
    sents: list[dict],
    env: np.ndarray,
    duration: float,
    floor: float,
    hop: float = HOP,
    tol: float = EDGE_TOL,
    margin: float = FRAGMENT_DB,
) -> dict[str, int | None]:
    """The sentences the source's own edges may cut off: ``end`` = the last sentence when its last word ends within ``tol``
    of the source end with the voice still ``margin`` dB over the floor (dropped: the recording stopped mid-sentence);
    ``start`` = the first sentence when the voice already sounds at the very first frame, whatever time the recogniser
    gave its first word. That one is indeterminate (a whole "Hello there." that begins at 0.00 looks the same as a word
    cut in half), so it is never dropped: the cut flags it and ``edges_clean`` fails until ``keep`` says it is whole.
    Never the only sentence."""
    out: dict[str, int | None] = {"start": None, "end": None}
    if not sents or not len(env):
        return out
    thr = floor + margin
    if len(sents) >= 2:  # never the only sentence
        last = words[sents[-1]["w1"]]
        end = min(last["t1"], duration)  # a recogniser can end the last word after the recording does
        a, b = _i(end - 0.1, len(env), hop), _i(end, len(env), hop) + 1
        if duration - last["t1"] <= tol and float(np.mean(env[a:b])) > thr:
            out["end"] = sents[-1]["id"]
    if bool(np.all(env[:3] > thr)):  # a short voiced onset counts: the first 30 ms, not an average over 100 ms
        # voice from the first frame with no silence or ramp before it: a capital letter from the recogniser proves nothing
        # (a recording can begin mid-word), so the start is open until ``keep`` says the first sentence is whole
        out["start"] = sents[0]["id"]
    return out


def full_stop(word: str) -> bool:
    """A sentence ends complete on . ? ! (not an ellipsis: the recogniser writes "..." where the voice just stops)."""
    w = word.rstrip().rstrip("\"')]”’")
    return w.endswith((".", "?", "!")) and not w.endswith(("...", "…"))


DANGLING = frozenset(
    "a an the and but or so if of in on at to for with from by as than that which who whose is are was were be been "
    "because while when where we i he she they my our your his its into onto about over under".split()
)  # a sentence that stops on one of these has not finished its thought, whatever the punctuation or pause after it
SOURCE_END_S = 0.5  # the recording stops this soon after a sentence's last word: it may have been cut off


def pitch_track(y: np.ndarray, rate: int, t0: float, t1: float, win: float = 0.04, hop_s: float = 0.02) -> list[float]:
    """Fundamental frequency (Hz) of the voiced frames of ``y`` between ``t0`` and ``t1`` (autocorrelation, 60-400 Hz,
    a frame counts when its peak is at least 0.3 of the energy). A helper for the ending's fall, not a pitch tracker."""
    out: list[float] = []
    n, step = int(win * rate), int(hop_s * rate)
    lo, hi = int(rate / 400), int(rate / 60)
    a, b = max(0, int(t0 * rate)), min(len(y), int(t1 * rate))
    for k in range(a, b - n, step):
        x = y[k : k + n].astype(np.float64)
        x = x - x.mean()
        e = float(np.dot(x, x))
        if e < 1e-9:
            continue
        ac = np.correlate(x, x, "full")[n - 1 :]
        lag = lo + int(np.argmax(ac[lo:hi]))
        if ac[lag] / e >= 0.3:
            out.append(rate / lag)
    return out


def pitch_falls(y: np.ndarray, rate: int, t0: float, t1: float) -> bool | None:
    """Does the pitch fall over the last word (``t0``..``t1``)? The median of its last third against the median of
    the rest: lower by 3 % or more is a fall. ``None`` = not enough voiced frames to say (never a reason to call the
    sentence unfinished)."""
    f = pitch_track(y, rate, t0, t1)
    if len(f) < 6:
        return None
    k = len(f) // 3
    return float(np.median(f[-k:])) <= 0.97 * float(np.median(f[:-k]))


def sentence_complete(
    sents: list[dict],
    k: int,
    words: list[dict],
    end_t: float | None = None,
    min_gap: float = 0.4,
    falls: bool | None = None,
) -> bool:
    """Did the sentence ``sents[k]`` end its thought? No when its last word is a dangling one ("in", "of", "the" ...,
    even with a full stop after it), when the recording stops within ``SOURCE_END_S`` of it (``end_t``), or when ``falls``
    (the pitch over its last word, ``pitch_falls``) is ``False`` for a statement that runs straight on (a real pause
    after it is stronger evidence than a one-word pitch track). "that" is the exception among the dangling words: with a
    full stop and a real pause after it, it points back ("keeping track of that.") and ends the sentence. Otherwise terminal punctuation (not an
    ellipsis) says yes; the recogniser often leaves the full stop out, so without one it counts as ended when a pause of
    ``min_gap`` or more follows (or, as the recording's last words, ``end_t`` lies that far after it)."""
    w = words[sents[k]["w1"]]
    txt = w["w"].rstrip().rstrip("\"')]")
    bare = txt.rstrip(".?!,;:-\u2026").lower()
    nxt = words[sents[k]["w1"] + 1] if sents[k]["w1"] + 1 < len(words) else None
    paused = (nxt["t0"] - w["t1"] >= min_gap) if nxt is not None else (end_t is not None and end_t - w["t1"] >= SOURCE_END_S)
    if (bare in DANGLING and not (bare == "that" and full_stop(w["w"]) and paused)) or txt.endswith(
        ("...", "\u2026", ",", ";", ":", "-")
    ):
        return False
    if nxt is None and end_t is not None and end_t - w["t1"] < SOURCE_END_S:  # the source stops right after it: on its own
        if not full_stop(w["w"]) or falls is False:  # that proves nothing, but with another sign it means cut off
            return False
    if falls is False and not txt.endswith("?") and not paused:  # a flat voice that runs straight on has not finished
        return False
    if full_stop(w["w"]):
        return True
    if nxt is not None:
        return nxt["t0"] - w["t1"] >= min_gap
    return end_t is not None and end_t - w["t1"] >= SOURCE_END_S


def incomplete_ending(
    sents: list[dict],
    words: list[dict],
    *,
    within: float,
    keep: set[int] | frozenset[int] = frozenset(),
    cut: set[int] | frozenset[int] = frozenset(),
    end_t: float | None = None,
    falls: Callable[[dict], bool | None] | None = None,
    pause: Callable[[dict], bool] | None = None,
    room: float = 0.0,
) -> list[int]:
    """Ids of the trailing kept sentences to drop so the edit ends on a complete sentence (``sentence_complete``: terminal
    punctuation, or a finished thought followed by a pause). When the last kept sentence is incomplete and an earlier
    complete one ends within ``within`` seconds of the last word, everything after it goes. With none in reach (or
    ``within`` 0, or a trailing sentence named in ``keep``) nothing changes and ``edges_clean`` judges the ending.
    ``pause(word)`` (``pause_follows`` on the voice): a sentence whose last word the voice runs straight on from (the
    recogniser put a full stop where the speaker drew no breath) is not an ending, whatever its punctuation. With no such
    pause in reach the text alone decides, but never for a sentence that ends within ``room`` seconds of ``end_t``:
    ``edges_clean`` has to refuse it."""
    live = [s for s in sents if s["id"] not in cut]
    if within <= 0 or not live:
        return []
    pos = {s["id"]: k for k, s in enumerate(sents)}
    done = [sentence_complete(sents, pos[s["id"]], words, end_t) for s in live]
    if done[-1] and falls is not None:  # the last sentence must also end on a falling pitch
        done[-1] = sentence_complete(sents, pos[live[-1]["id"]], words, end_t, falls=falls(words[live[-1]["w1"]]))
    if pause is not None:  # a full stop with the voice running straight on is no ending
        done = [d and pause(words[s["w1"]]) for d, s in zip(done, live, strict=True)]
    if end_t is not None and room > 0:
        done = [d and end_t - words[s["w1"]]["t1"] >= room for d, s in zip(done, live, strict=True)]
    if done[-1]:
        return []
    end_t1 = words[live[-1]["w1"]]["t1"]
    for k in range(len(live) - 2, -1, -1):
        if done[k]:
            if end_t1 - words[live[k]["w1"]]["t1"] > within:
                return []
            tail = [s["id"] for s in live[k + 1 :]]
            return [] if any(i in keep for i in tail) else tail
    if pause is not None:  # no ending with a real pause in reach: fall back to the text's own (the voice may run on)
        return incomplete_ending(sents, words, within=within, keep=keep, cut=cut, end_t=end_t, falls=falls, room=MIN_SOURCE_END)
    return []


def split_open_tail(
    sents: list[dict], words: list[dict], end_t: float, tol: float = EDGE_TOL, min_gap: float = 0.5, min_left: int = 3
) -> list[dict]:
    """A recording that stops mid-sentence leaves a last "sentence" that runs on from the last complete thought (the
    recogniser punctuates little). When the last sentence reaches the source end, split it at its last pause of
    ``min_gap`` or more that leaves ``min_left`` words before it: the first part is a sentence, the rest the fragment."""
    if not sents or end_t - words[sents[-1]["w1"]]["t1"] > tol:
        return sents
    s = sents[-1]
    for k in range(s["w1"], s["w0"] + min_left - 1, -1):  # k = first word of the right part
        if words[k]["t0"] - words[k - 1]["t1"] >= min_gap:
            left = {**s, "w1": k - 1, "t1": words[k - 1]["t1"], "text": " ".join(w["w"] for w in words[s["w0"] : k])}
            right = {
                **s,
                "id": s["id"] + 1,
                "w0": k,
                "t0": words[k]["t0"],
                "text": " ".join(w["w"] for w in words[k : s["w1"] + 1]),
            }
            return [*sents[:-1], left, right]
    return sents


ABS_SILENT_DB = -80.0  # nobody speaks under this: a black card's digital silence, not a quiet voice or a noisy room


def unaligned_sentences(words: list[dict], sents: list[dict]) -> list[dict]:
    return [s for s in sents if (ws := words[s["w0"] : s["w1"] + 1]) and not any(w.get("aligned", True) for w in ws)]


def absolutely_silent(sents: list[dict], ids: set[int], env: np.ndarray, hop: float = HOP) -> set[int]:
    """The sentences among ``ids`` with no sound at all under them (at most 2 % of their frames over ``ABS_SILENT_DB``):
    the only ones a failed validation may drop without losing audio."""
    out = set()
    for s in sents:
        a, b = _i(s["t0"], len(env), hop), _i(s["t1"], len(env), hop) + 1
        if s["id"] in ids and len(env) and b > a and float(np.mean(env[a:b] > ABS_SILENT_DB)) <= 0.02:
            out.add(s["id"])
    return out


def silent_sentences(
    words: list[dict], sents: list[dict], env: np.ndarray, floor: float, hop: float = HOP, max_voiced: float = 0.2
) -> tuple[list[int], list[int]]:
    """``(drop, review)``: sentences whose words are all unaligned (the aligner found no letters there) and whose span is
    silent. ``drop`` = silent in absolute terms (at most 2 % of the frames over ``ABS_SILENT_DB``: a recogniser's
    hallucination over a black card), safe to remove. ``review`` = only quiet next to the floor (the voice envelope over
    floor + 6 dB for at most ``max_voiced`` of the span): could be quiet real speech the aligner failed on (an accent, a
    noisy room), so it is a warning for the reviewer, never a drop."""
    drop: list[int] = []
    review: list[int] = []
    if not len(env):
        return drop, review
    thr = floor + VOICED_DB
    for s in unaligned_sentences(words, sents):
        a, b = _i(s["t0"], len(env), hop), _i(s["t1"], len(env), hop) + 1
        if b <= a:
            continue
        if float(np.mean(env[a:b] > ABS_SILENT_DB)) <= 0.02:
            drop.append(s["id"])
        elif float(np.mean(env[a:b] > thr)) <= max_voiced:
            review.append(s["id"])
    return drop, review


# ------------------------------------------------------------------------------------------------ key points


class KeyPoints(Protocol):
    """Which sentences end on a key point (the cut keeps a longer pause after them)."""

    def key_sentences(self, sents: list[dict], words: list[dict], env: np.ndarray, floor: float) -> set[int]: ...


class RulesKeyPoints:
    """The rules fallback while the plan stage has no per-sentence salience: a sentence that asks (``?``) or introduces
    (``:``), and one whose next sentence opens with a stressed word after a pause (the next sentence's first 0.3 s peaks at
    least ``stress_db`` over the speech's median level)."""

    def __init__(self, stress_db: float = 6.0, min_gap: float = 0.5, hop: float = HOP):
        self.stress_db, self.min_gap, self.hop = stress_db, min_gap, hop

    def key_sentences(self, sents: list[dict], words: list[dict], env: np.ndarray, floor: float) -> set[int]:
        keys: set[int] = set()
        if not len(env):
            return keys
        voiced = env[env > floor + VOICED_DB]
        med = float(np.median(voiced)) if len(voiced) else None
        for s, nxt in zip(sents, sents[1:]):
            if s["text"].rstrip().endswith(("?", ":")):
                keys.add(s["id"])
                continue
            w, w2 = words[s["w1"]], words[nxt["w0"]]
            if med is None or w2["t0"] - w["t1"] < self.min_gap:
                continue
            a, b = _i(w2["t0"], len(env), self.hop), _i(w2["t0"] + 0.3, len(env), self.hop) + 1
            if float(np.max(env[a:b])) >= med + self.stress_db:
                keys.add(s["id"])
        return keys


class SalienceKeyPoints:
    """Per-sentence salience from ``work/plan.json`` (``salience``: ``[{id, score}]`` or ``{id: score}``)."""

    def __init__(self, scores: dict[int, float], threshold: float = 0.5):
        self.scores, self.threshold = scores, threshold

    def key_sentences(self, sents: list[dict], words: list[dict], env: np.ndarray, floor: float) -> set[int]:
        return {i for i, v in self.scores.items() if v >= self.threshold}


def key_points(plan: dict | None) -> KeyPoints:
    """The plan's salience when it has one, else the rules."""
    sal = (plan or {}).get("salience")
    if sal:
        items = sal.items() if isinstance(sal, dict) else ((x["id"], x.get("score", 0.0)) for x in sal)
        return SalienceKeyPoints({int(k): float(v) for k, v in items})
    return RulesKeyPoints()


# ------------------------------------------------------------------------------------------------ the edges of the edit


SCENE_END_GUARD = 0.004  # an end on a scene cut stops this far before it: the frame snap (ends round up) stays out of it


def next_scene(scene_starts: list[float], t: float) -> float | None:
    """Where a piece whose last word ends at source time ``t`` must end at the latest: just before the first scene
    start (a hard picture cut in the source) after ``t``, or None when no cut follows."""
    c = min((float(x) for x in scene_starts if float(x) > t + 1e-6), default=None)
    return None if c is None else max(t, c - SCENE_END_GUARD)


OVERSHOOT_S = 0.08  # a word "ends" on a picture cut inside it when its measured voice has stopped this soon after it


def overshoot_cut(scene_starts: list[float], word: dict, env: np.ndarray, floor: float, hop: float = HOP) -> float | None:
    """Where a piece whose last word is ``word`` ends when a hard picture cut lies inside that word's aligned span
    but its voice has already stopped (within ``OVERSHOOT_S`` of the cut, measured on the envelope): just before the
    cut. The recogniser's word end overshoots the cut, and running on to it would show the next shot (often a card or
    another take). None when no cut lies in the word, or the voice really runs on past it (``rushes.holds`` then holds
    the picture over the rest)."""
    t0, t1 = float(word["t0"]), float(word["t1"])
    c = min((float(x) for x in scene_starts if t0 < float(x) <= t1 + 1e-6), default=None)
    if c is None or voice_end(env, c, floor, hop=hop) > c + OVERSHOOT_S:
        return None
    return max(t0, c - SCENE_END_GUARD)


def after_filler(env: np.ndarray, start: float, onset: float, w: dict, floor: float, fps: float, hop: float = HOP) -> float:
    """Where a lead from ``start`` to the kept word's ``onset`` is clear of the cut filler ``w`` before that word: the end
    of the last sound in it, up to the next frame. An aligned filler only knows the gap it sits in (``gap_t0``/``gap_t1``),
    so its sound can come after its letters. ``start`` when the word is no such filler, nothing sounds there, or the sound
    runs into the onset. Not rounded: the frame snap that follows would step back a frame."""
    if "gap_t1" not in w:
        return start
    a, b = math.ceil(max(start, float(w["gap_t0"])) / hop - 1e-6), math.floor(onset / hop + 1e-6)
    hot = np.flatnonzero(env[a:b] > floor + VOICED_DB)
    if not len(hot) or a + int(hot[-1]) >= b - 1:
        return start
    clear = (a + int(hot[-1]) + 1) * hop
    return math.ceil(clear * fps - 1e-6) / fps if fps > 0 else clear


def fit_edges(
    pieces: list[dict],
    words: list[dict],
    kept: set[int],
    sents: list[dict],
    env: np.ndarray,
    floor: float,
    *,
    duration: float,
    scene_starts: list[float],
    lead_in: float,
    tail: float,
    post_roll: float,
    forbidden: list[tuple[float, float]],
    min_lead_s: float = MIN_START_LEAD,
    face_samples: list[dict] | None = None,
    voice: tuple[np.ndarray, int] | None = None,
    fps: float = 0.0,
    hop: float = HOP,
    by_hand: Collection[int] = (),
) -> dict:
    """Give the first piece its lead-in beat and the last its tail beat (in place), measured from the envelope:

    * start: ``max(room, onset - lead_in)`` where ``onset`` walks back from the first kept word along the envelope and
      ``room`` is the latest of the scene start, the end of speech the cut removes and t = 0. A piece whose first word
      lies in a later scene never starts before that scene (a black card ends there).
    * end: the last piece runs to ``voice_end + max(post_roll, tail)``, held back by the source end, cut speech,
      voice the transcript has no words for (``voice_follows``: the cut holds the last picture for the rest of the beat)
      and the next scene start after the last word (``scene_end``: the next shot, often another exposure or grade,
      never shows for the last frames; the cut holds the last picture for the rest of the beat). No piece ends in the
      scene after the one its last word is in.

    ``by_hand``: the words a person took out; the waits between them go too. Over something loud nobody can tell where the
    last word's voice ends: it ends where they begin, so that none of them is heard.

    Returns the facts the EDL records under ``edges`` (``onset``, ``lead_s``, ``tail_s``, ``scene_start``,
    ``last_word_t1``, ``sentence_end``, ...)."""
    sent_of = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
    kw = [w for w in words if sent_of.get(w["i"]) in kept]
    if not pieces or not kw:
        return {}
    # a word of next to no length right where the piece starts is its first word all the same
    begins = lambda w, p: w["t1"] > p["src0"] or w["t0"] >= p["src0"] - NO_LENGTH_S  # noqa: E731
    ends = lambda w, p: w["t0"] < p["src1"] or w["t1"] <= p["src1"] + 1e-6  # noqa: E731  and one right where it ends its last
    for p in pieces:  # never start in a scene before the one the piece's first word is in, nor end in the next one
        first = next((w for w in kw if begins(w, p)), None)
        if first is not None:
            c = max((x for x in scene_starts if x <= first["t0"] + 0.01), default=0.0)
            if p["src0"] < c < p["src1"]:
                p["src0"] = c
        last = next((w for w in reversed(kw) if ends(w, p)), None)
        if last is not None:
            c = overshoot_cut(scene_starts, last, env, floor, hop) or next_scene(scene_starts, last["t1"])
            if c is not None and p["src0"] < c < p["src1"]:
                p["src1"] = c  # the pause after its last word crosses a picture cut: the next shot never flashes in
    p0, pn = pieces[0], pieces[-1]
    # what a person took out goes with the waits in it: words of no length would cover nothing of their line
    hand: set[tuple[float, float]] = set()
    line: list[dict] = []
    for w in [*words, None]:
        if w is not None and w["i"] in by_hand:
            line.append(w)
        elif line:
            hand.add((min(x["t0"] for x in line), max(x["t1"] for x in line)))
            line = []
    forbidden = [*forbidden, *sorted(hand)]
    w0 = next((w for w in kw if begins(w, p0)), kw[0])
    scene = max((x for x in scene_starts if x <= w0["t0"] + 0.01), default=0.0)
    # cut speech before the first word ends where its voice does (its word time can run early), but never later than
    # the first word itself (a trim's cut ends right at the next word)
    lo = max(
        [scene, 0.0]
        + [
            voice_end(env, b, floor, hi=w0["t0"], hop=hop) + 0.03
            for a, b in forbidden
            if b <= w0["t0"] + NO_LENGTH_S or (a < w0["t0"] and (a, b) in hand)
        ]
    )
    lo = min(lo, w0["t0"])
    onset = onset_back(env, w0["t0"], floor, lo=lo, hop=hop)
    p0["src0"] = max(lo, onset - max(lead_in, min_lead_s))
    if w0["i"] > 0 and sent_of.get(words[w0["i"] - 1]["i"]) not in kept:  # the sound of a cut filler before the first word
        clear = after_filler(env, p0["src0"], onset, words[w0["i"] - 1], floor, fps, hop)
        if p0["src0"] < clear <= onset - max(min_lead_s, BUS_HEAD_S):
            p0["src0"] = clear
    if voice is not None and fps > 0:
        samples, sr = voice
        # Include the frame snap and enough preceding room tone to recognise a click right at the cut.
        frame_start = math.floor(p0["src0"] * fps + 1e-6) / fps
        offset = max(0, round((frame_start - 0.01) * sr))
        for _, end, _ in click_spans(samples[offset : round(onset * sr)], sr):
            after = math.ceil((offset + end) * fps / sr) / fps
            if p0["src0"] < after <= onset - max(min_lead_s, BUS_HEAD_S):
                p0["src0"] = after
    clean_start, clean_reason, needs_fade = clean_inpoint(p0["src0"], onset, min_lead_s, face_samples)
    p0["src0"] = clean_start
    # the word that sounds last: where word times overlap, one before it can go on longer
    wl = max((w for w in kw if ends(w, pn)), key=lambda w: (w["t1"], w["i"]), default=kw[-1])
    ve = voice_end(env, wl["t1"], floor, hi=duration, hop=hop)
    nx = next((w for w in words[wl["i"] + 1 :] if sent_of.get(w["i"]) not in kept), None)
    if nx is not None and nx["t0"] - wl["t1"] < 0.15 and nx["t0"] < ve:
        ve = max(wl["t1"], nx["t0"] - 0.02)  # speech the cut removes runs straight on: the last word's voice ends where it began
    hx = next((w for w in words[wl["i"] + 1 :] if w["i"] in by_hand), None)  # also behind a word the cut took itself
    if hx is not None and hx["t0"] < ve:
        ve = max(wl["t1"], hx["t0"] - 0.02)
    # cut speech after the last word starts where the voice does (its word time can run late): walk back to it, but
    # never into the voice that ends the last word (a time that overlaps the last word starts with its end)
    later = [max(a, wl["t1"]) for a, b in forbidden if a >= wl["t1"] - 1e-6 or (b > wl["t1"] and (a, b) in hand)]
    nxt_cut = [onset_back(env, a, floor, lo=ve, hop=hop) for a in later]
    if any(a <= ve for a in nxt_cut) and (sounds := onset_after(env, ve + hop, floor, hop=hop)) is not None:
        # a cut word timed before the last word's voice is over, with quiet after that voice: it starts at the next sound
        nxt_cut = [max(a, sounds) if a <= ve else a for a in nxt_cut]
    # voice after the edit that no speech the cut removes accounts for: the recogniser missed it (the edit may end
    # mid-sentence). Cut words are accounted for from where their voice really starts to a little after their end.
    covered = [(onset_back(env, a, floor, lo=ve, hop=hop) - 0.05, b + 0.3) for a, b in forbidden if a >= wl["t1"] - 1e-6]
    after = np.arange(_i(ve + 0.05, len(env), hop), len(env))
    after = after[env[after] > floor + VOICED_DB]
    for c0, c1 in covered:
        after = after[(after * hop < c0) | (after * hop > c1)]
    live = after.tolist()
    # unless it is the next sentence: a last word that ends its thought (a full stop, no dangling word) and a sentence
    # pause before that voice (a clip of a longer talk stops inside a sentence the recogniser has no words for). How much
    # of it the source holds says nothing about the edit; the edit ends before it (``next_voice``) and the gate checks that
    next_voice = None
    bare = wl["w"].rstrip().rstrip("\"')]\u201d\u2019").rstrip(".?!").lower()
    if live and full_stop(wl["w"]) and bare not in DANGLING and live[0] * hop - ve >= SENTENCE_GAP:
        next_voice = onset_back(env, live[0] * hop, floor, lo=ve + SENTENCE_GAP / 2, hop=hop)
        live = [k for k in live if k * hop < next_voice]
    unaccounted = round(len(live) * hop, 3)
    # the edit never ends on that voice either (a clip of a longer talk ends on the next word's first sound, the gate
    # hears it in the last 0.1 s): while the last BUS_TAIL_S before the end holds 30 ms or more of it, the end moves
    # back before that run of voice, far enough that the frame snap (the end rounds up) stays out of it, never into
    # the last word. The render holds the last picture, silent, for the rest of the beat (``voice_follows``).
    over = overshoot_cut(scene_starts, wl, env, floor, hop)  # a cut inside the last word, its voice already over
    scene_end = over or next_scene(scene_starts, wl["t1"])  # the tail beat stays in the last word's shot (a hard picture
    # cut after it is another shot, often another exposure or grade; the render holds the last frame for the rest)
    word_end = wl["t1"] if over is None else over
    clear = 0.03 if fps <= 0 or fps > 29 else 1 / fps  # the end rounds up to a frame: never into the next voice
    hi = min([duration] + [max(ve, a - clear) for a in nxt_cut] + ([max(word_end, scene_end)] if scene_end is not None else []))
    end = min(hi, max(pn["src1"], ve + max(post_roll, tail)))
    lv, voice_follows = set(live), False
    if next_voice is not None and end > next_voice - FOLLOW_GAP:  # stop before the next sentence; a silent hold pads
        end, voice_follows = max(ve, next_voice - FOLLOW_GAP), True
    while end > ve:
        heard = [k for k in range(_i(end - BUS_TAIL_S, len(env), hop), _i(end, len(env), hop) + 1) if k in lv]
        if len(heard) < 3:
            break
        end, voice_follows = max(ve, onset_back(env, heard[0] * hop, floor, lo=ve, hop=hop) - FOLLOW_GAP), True
    pn["src1"] = float(end)
    for k in {0, len(pieces) - 1}:  # a line whose words have no length, right beside one that is out, still needs some room
        p = pieces[k]
        if by_hand and p["src1"] - p["src0"] < SHORTEST_S:
            after = pieces[k + 1]["src0"] if k + 1 < len(pieces) else duration
            before = pieces[k - 1]["src1"] if k else 0.0
            if k < len(pieces) - 1:  # the join after it is placed by what follows
                p["src0"] = min(p["src0"], max(before, p["src1"] - SHORTEST_S))
            p["src1"] = max(p["src1"], min(after, p["src0"] + SHORTEST_S))
            p["src0"] = min(p["src0"], max(before, p["src1"] - SHORTEST_S))
    nxt = words[wl["i"] + 1] if wl["i"] + 1 < len(words) else None
    text = next((s["text"] for s in sents if s["id"] == sent_of[wl["i"]]), "")
    run_on = not pause_follows(env, wl["t1"], floor, hop=hop)  # the voice runs straight on from the last word
    info = {
        "onset": round(onset, 4),
        "scene_start": round(scene, 4),
        "scene_end": None if scene_end is None else round(scene_end, 4),
        "scene_follows": scene_end is not None and float(end) >= scene_end - 1e-6,  # the tail stops on that cut
        "first_word_t0": w0["t0"],
        "voice_end": round(ve, 4),
        "last_word_t1": wl["t1"],
        "unaccounted_s": unaccounted,
        "voice_follows": voice_follows,
        "next_voice": None if next_voice is None else round(float(next_voice), 4),
        "inpoint_clean": not needs_fade,
        "inpoint_reason": clean_reason,
        "needs_fade_in": needs_fade,
        # a sentence end: terminal punctuation, a pause before the next word, or (no next word) quiet to the source's end
        "run_on": run_on,
        "sentence_end": bool(
            (
                SENTENCE_END.search(text.rstrip())
                or (nxt is not None and nxt["t0"] - wl["t1"] >= 0.4)
                or (nxt is None and duration - wl["t1"] >= 0.5 and unaccounted < 0.3)
            )
            and not run_on
        ),
    }
    return edge_report(pieces, info, duration)


def silent_words(piece: dict, info: dict, words: list[dict], env: np.ndarray, floor: float, hop: float = HOP) -> set[int]:
    """Words after the edit's last one that the recogniser timed inside the last piece's tail while nothing sounds there
    (it starts a word early, before its sound). They are not in the edit: no caption shows them and none counts as its
    last word. Empty when there is any voice in the tail."""
    a, b = _i(info["voice_end"] + hop, len(env), hop), _i(piece["src1"], len(env), hop)
    if bool(np.any(env[a:b] > floor + VOICED_DB)):
        return set()
    return {w["i"] for w in words if info["last_word_t1"] - 1e-6 <= w["t0"] < piece["src1"]}


def edge_report(pieces: list[dict], info: dict, duration: float) -> dict:
    """The final lead-in and tail (after the frame snap): ``lead_s`` (first piece start to the onset), ``tail_s`` (last word
    to the end of the last piece), ``source_end_s`` (last word to the source end). Full milliseconds: 0.2996 s is not 0.3,
    so the picture is held for the rest and the gate, which does not round, finds the whole beat."""
    if not info or not pieces:
        return info
    whole = lambda s: math.floor(s * 1000 + 1e-3) / 1000  # noqa: E731
    return {
        **info,
        "lead_s": whole(max(0.0, info["onset"] - pieces[0]["src0"])),
        "tail_s": whole(pieces[-1]["src1"] - info["last_word_t1"]),
        "source_end_s": round(duration - info["last_word_t1"], 3),
    }


# ------------------------------------------------------------------------------------------------ the gate


def bus_threshold(bus: np.ndarray) -> float:
    """Voice activity on the finished voice (``voice_bus.wav``): over the floor + 6 dB and within 16 dB of the speech's own
    median level (the chain lifts the room noise a long way, so the floor alone would call a decaying room tone voice)."""
    floor = floor_db(bus)
    voiced = bus[bus > floor + VOICED_DB]
    return max(floor + VOICED_DB, float(np.median(voiced)) - 16.0 if len(voiced) else floor + VOICED_DB)


FAINT_DB = 16.0  # sound this far under the first word's own level is the room, not a word (`bus_threshold` uses the same)


def faint_before(env: np.ndarray, src0: float, onset: float, thr: float, *, quiet_s: float, hop: float = HOP) -> bool:
    """Is what sounds at ``src0`` only the room, before the first word the cut found at ``onset``? It is when it stays
    ``FAINT_DB`` under that word and the last ``quiet_s`` before the word are quiet. A clipped word is as loud as speech."""
    a, b = _i(src0, len(env), hop), _i(onset, len(env), hop)
    quiet = max(1, int(round(quiet_s / hop)))
    if b - a <= quiet:
        return False
    word = float(np.max(env[b : b + 30]))
    return bool(np.all(env[b - quiet : b] <= thr) and np.max(env[a : b - quiet]) <= word - FAINT_DB)


def edges_gate(
    edl: dict,
    env: np.ndarray,
    *,
    min_tail_s: float,
    master_s: float,
    last_word_out_s: float,
    bus_env: np.ndarray | None = None,
    black_ok: bool | None = None,
    lead_pad_s: float = 0.0,
    hold_ok: bool | None = None,
    tail_pad_s: float = 0.0,
    tail_hold_ok: bool | None = None,
    min_lead_s: float = MIN_START_LEAD,
    floor: float | None = None,
    bus_thr: float | None = None,
    hop: float = HOP,
) -> tuple[bool, dict]:
    """The qa gate ``edges_clean`` on the finished edit; ``env`` is the source voice's envelope, ``bus_env`` the finished
    voice's (``work/voice_bus.wav``). Start: the first piece starts at least ``min_lead_s`` before the voice onset (faint
    room sound before the onset the cut found is no onset when the finished voice starts quiet: `faint_before`), at or
    after the scene start, the first 0.15 s of the voice are quiet, no black frames in the first 0.2 s. End: the last kept
    word is a sentence end at least ``MIN_SOURCE_END`` before the source end, the level drops under floor + 6 dB within the
    tail, the master runs at least ``min_tail_s`` past the word, the last 0.1 s of the voice are quiet. A fragment the user
    kept (``edits.json`` ``keep``; ``edges.override``) is reported, not failed; nor is a side where the edit starts or ends
    on a stretch without words (``edges.start_free``, ``end_free``: a loud moment, or one put in in Review). ``lead_pad_s``: the render holds the first
    picture, silent, that long in front of the edit: it counts to the lead and to the quiet head before the voice bus.
    ``tail_pad_s``: the same at the end, after the last word (the speech runs straight on in the source, so the tail
    beat is a held last picture over silence; ``master_s`` already includes it). ``floor`` and ``bus_thr``: the levels of
    the whole take, when ``env`` and ``bus_env`` are only a stretch of it."""
    e = edl.get("edges") or {}
    pieces = edl["pieces"]
    floor = speech_relative_floor(env) if floor is None else floor
    thr = floor + VOICED_DB
    override = bool(e.get("override"))
    src0, src1 = float(pieces[0]["src0"]), float(pieces[-1]["src1"])
    index = _i(src0, len(env), hop)
    voiced_at_start = bool(np.any(env[index : index + 3] > thr))
    bus_ok = None
    if bus_env is not None and len(bus_env):
        bus_thr = bus_threshold(bus_env) if bus_thr is None else bus_thr
        head = int(round((BUS_HEAD_S - lead_pad_s) / hop))  # the silent held picture is the first part of the quiet head
        bus_ok = head <= 0 or bool(np.max(bus_env[:head]) <= bus_thr)
    found = e.get("onset")
    faint = bool(
        voiced_at_start
        and bus_ok
        and found is not None
        and faint_before(env, src0, float(found), thr, quiet_s=min_lead_s, hop=hop)
    )
    if faint:
        lead = float(found) - src0
    elif voiced_at_start:
        onset = onset_back(env, src0, floor, lo=0.0, hop=hop)
        lead = onset - src0
    else:
        onset = onset_after(env, src0, floor, hop=hop)
        lead = float("inf") if onset is None else onset - src0
    start = {
        "lead_s": None if lead == float("inf") else round(lead + lead_pad_s, 3),
        # A held picture buys time but cannot put back the beginning of a word.
        "whole_ok": faint or (lead >= -1e-6 and not (index > 0 and bool(np.all(env[index - 1 : index + 1] > thr)))),
        "lead_ok": lead + lead_pad_s >= min_lead_s - 1e-6,
        "scene_ok": src0 >= float(e.get("scene_start", 0.0)) - 1e-3,
    }
    if faint:
        start["room_sound"] = True
    if bus_ok is not None:
        start["bus_ok"] = bus_ok
    if black_ok is not None:
        start["black_ok"] = bool(black_ok)
    # voice already sounding at the source's first frame: only an explicit keep says the first word is whole (the held
    # lead-in picture gives breathing room, it cannot prove a word complete)
    if hold_ok is not None:  # the held frames the render really joined (master.json), not the planned lead_pad_s
        start["hold_ok"] = bool(hold_ok)
    # voice at the very first frame is uncertain (a whole word looks the same as a cut one): never a failure, a notice
    # ... and no edit can put quiet before it: the voice at the head of the bus is the recording's own beginning
    if start.get("bus_ok") is False and e.get("start_open") and src0 == 0:
        start["bus_ok"], start["bus_open"] = True, True
    start["unconfirmed_open"] = bool(e.get("start_open")) and not e.get("start_keep")
    start["ok"] = all(v for k, v in start.items() if k.endswith("_ok"))
    t1 = float(e.get("last_word_t1", src1))
    a, b = _i(t1, len(env), hop), _i(src1, len(env), hop) + 1
    if e.get("start_free"):  # it opens on a stretch without words that belongs there: no first word can be cut into
        start |= {k: True for k in start if k in ("whole_ok", "lead_ok", "scene_ok", "bus_ok", "ok")}
        start["ok"] = start.get("hold_ok", True) and start.get("black_ok", True)
    override = override or bool(e.get("end_free"))  # the same at the end: its sound is no voice after the last word
    end = {
        "tail_s": round(master_s - last_word_out_s, 3),
        "tail_ok": master_s - last_word_out_s >= min_tail_s - 1e-6 or override,
        "source_end_ok": float(edl.get("source_duration", 0.0)) - t1 >= MIN_SOURCE_END - 1e-6 or override,
        "sentence_ok": bool(e.get("sentence_end", True)) or override,
        "complete_ok": (
            float(e.get("unaccounted_s", 0.0)) < 0.3 and (e.get("next_voice") is None or src1 <= float(e["next_voice"]))
        )
        or override,
        "quiet_ok": bool(len(env) == 0 or np.any(env[a:b] <= thr)) or override or tail_pad_s >= BUS_TAIL_S,
    }
    if tail_hold_ok is not None:
        end["hold_ok"] = tail_hold_ok
    if bus_env is not None and len(bus_env):
        rest = int(round((BUS_TAIL_S - tail_pad_s) / hop))
        end["bus_ok"] = rest <= 0 or bool(np.max(bus_env[-rest:]) <= bus_thr) or override
    end["ok"] = all(v for k, v in end.items() if k.endswith("_ok"))
    return bool(start["ok"] and end["ok"]), {"start": start, "end": end, "override": override}


# ------------------------------------------------------------------------------------------------ before anything is cut

NEAR_S = 4.0  # the sound this far around a word decides whether the video can start or end on it
RUNS_ON, UNFINISHED, SOURCE_ENDS = "runs_on", "unfinished", "source_ends"  # why it cannot


def room_of(p: Callable[..., Any]) -> dict:
    """What the profile (``p(key, default)``) asks of the edges, as the cut reads it, for ``unclean_words``."""
    num = lambda key, default: float(p(key, default))  # noqa: E731
    least, tail = num("qa.min_lead_s", MIN_START_LEAD), num("qa.min_tail_s", 0.3)
    return {
        "min_lead": least,
        "lead_in": max(num("cut.lead_in", 0.0), least),
        "min_tail": tail,
        "tail": max(num("cut.tail", 0.0), tail),
        "post_roll": num("cut.post_roll", 0.0),
        # the render may hold the first and the last picture for a beat the recording has no room for
        "hold": bool(p("cut.lead_pad", True)) or not p("review.signoff", False),
    }


def _judged(
    words: list[dict], k: int, side: str, env: np.ndarray, floor: float, bus_thr: float, duration: float, room: dict, fps: float
) -> dict:
    """The facts of ``edges_gate`` for a video that starts (``side`` "start") or ends on word ``k``: the piece is planned
    by ``fit_edges``, everything on the other side of the word is cut. The recording stands in for the finished voice."""
    w = words[k]
    a = max(0, int((w["t0"] - NEAR_S) / HOP) // 2 * 2)  # even, so that half frames round here as in the whole recording
    # what comes long after the first word says nothing about the start
    b = min(len(env), int((w["t1"] + (NEAR_S if side == "end" else MAX_BACK)) / HOP) + 1)
    at, part = a * HOP, env[a:b]
    end = min(duration - at, len(part) * HOP) if b < len(env) else duration - at
    first, last = k, k
    while first and words[first - 1]["t1"] > at:
        first -= 1
    while last + 1 < len(words) and words[last + 1]["t0"] < at + end:
        last += 1
    near = [{**x, "i": i, "t0": x["t0"] - at, "t1": x["t1"] - at} for i, x in enumerate(words[first : last + 1])]
    n = k - first
    cuts = [(0, n - 1), (n, len(near) - 1)] if side == "start" else [(0, n), (n + 1, len(near) - 1)]
    sents = [{"id": i, "w0": x, "w1": y, "text": near[y]["w"]} for i, (x, y) in enumerate(cuts) if x <= y]
    kept = {1} if side == "start" and n else {0}
    if side == "start" and not n:
        sents = [{**sents[0], "id": 0}]
    me = near[n]
    piece = (
        {"src0": max(0.0, me["t0"] - room["lead_in"]), "src1": me["t1"] + HOP}
        if side == "start"
        else {"src0": me["t0"], "src1": me["t1"] + HOP}
    )
    gone = near[:n] if side == "start" else near[n + 1 :]
    info = fit_edges(
        [piece], near, kept, sents, part, floor, duration=end, scene_starts=[], lead_in=room["lead_in"], tail=room["tail"],
        post_roll=room["post_roll"], forbidden=[(x["t0"], x["t1"]) for x in gone], min_lead_s=room["min_lead"], fps=fps,
    )  # fmt: skip
    if fps > 0:  # the frame snap of the cut: a start rounds down, an end rounds up
        piece["src0"] = round(max(0.0, math.floor((piece["src0"] + at) * fps + 1e-6) / fps - at), 4)
        piece["src1"] = round(min(end, math.ceil((piece["src1"] + at) * fps - 1e-6) / fps - at), 4)
    info = edge_report([piece], info, end)
    info["start_open"] = a == 0 and bool(np.all(env[:3] > floor + FRAGMENT_DB))
    rate = fps if fps > 0 else 1000.0
    held = lambda s: math.ceil(s * rate - 1e-6) / rate if room["hold"] and s > 1e-6 else 0.0  # noqa: E731  whole frames, as in the cut
    lead_in = room["lead_in"]
    if a == 0 and piece["src0"] == 0 and not info["start_open"]:
        lead_in = max(lead_in, BUS_HEAD_S)  # no earlier sound to take: the cut holds the picture a little longer
    lead = held(lead_in - info["lead_s"])
    short = info["tail_s"] < room["min_tail"] or (
        (info["voice_follows"] or info["scene_follows"]) and info["tail_s"] < room["tail"]
    )
    tail = held(room["tail"] - info["tail_s"]) if short else 0.0
    _, facts = edges_gate(
        {"pieces": [piece], "edges": info, "source_duration": end},
        part,
        min_tail_s=room["min_tail"],
        master_s=piece["src1"] + tail,
        last_word_out_s=me["t1"],
        bus_env=part[_i(piece["src0"], len(part)) : int(piece["src1"] / HOP + 1e-6)],
        lead_pad_s=lead,
        tail_pad_s=tail,
        min_lead_s=room["min_lead"],
        floor=floor,
        bus_thr=bus_thr,
    )
    return {**facts[side], "run_on": info["run_on"]}


def unclean_words(words: list[dict], env: np.ndarray, duration: float, room: dict, fps: float = 0.0) -> dict[str, dict[int, str]]:
    """``{"starts": {word: why}, "ends": {word: why}}``: the words with no clean start or end by the rule of
    ``edges_clean`` (an approved ending passes there all the same). ``why``: the voice runs straight on (``RUNS_ON``), the sentence is not over (``UNFINISHED``) or
    the recording stops there (``SOURCE_ENDS``). ``env`` is the voice's envelope, ``room`` comes from ``room_of``."""
    out: dict[str, dict[int, str]] = {"starts": {}, "ends": {}}
    if not len(env):
        return out
    floor, bus_thr = speech_relative_floor(env), bus_threshold(env)
    for k in range(len(words)):
        if not _judged(words, k, "start", env, floor, bus_thr, duration, room, fps)["ok"]:
            out["starts"][k] = RUNS_ON
        end = _judged(words, k, "end", env, floor, bus_thr, duration, room, fps)
        if not end["ok"]:
            if not end["source_end_ok"]:
                out["ends"][k] = SOURCE_ENDS
            else:
                out["ends"][k] = UNFINISHED if not end["run_on"] and not end["sentence_ok"] else RUNS_ON
    return out
