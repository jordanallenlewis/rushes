"""Spoken-phrase cards (#298): the key phrase of each section, said back on screen as the speaker says it.

Rules only, deterministic. A section is the stretch between two chapters of the edit (``edl.json`` ``chapters``; the
whole video without them). Its kept sentences are tried by salience (``work/salience.json``, highest first, earlier
first on a tie; in time order without it). The phrase is the best transcript span of 1-``MAX_WORDS`` words of the
sentence (`rushes.phrases.pick_phrase`, the picker behind rules titles, scored against the whole transcript), no
longer than the template's title allows: copy is shortened by choosing a shorter span, never wrapped or cut.

Timing, on the output frame grid: each word's onset is the frame of its spoken start. A word that starts at most two
frames after the onset of the group before it joins that group, so groups arrive at least 3 frames
apart and every word shows within 2 frames of being said. The card holds until the last word ends (and the last
group has settled), then leaves over the template's exit.

Invariants:
- Every group's onset is within 2 frames of each of its words' spoken start. Test: tests/test_graphics_phrase.py::test_group_onsets_follow_the_spoken_words
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

from .broll import norm
from .phrases import Phrase, pick_phrase, tokens

MAX_WORDS = 5
MIN_WORDS = 1
GROUP_FRAMES = 3  # word groups arrive at least this many frames apart


def sections(chapters: Sequence[dict], runtime: float, start: float = 0.0) -> list[tuple[float, float]]:
    """``(t0, t1)`` output-time sections: from ``start`` to each chapter after it, the last to ``runtime``."""
    cuts = sorted({float(c["t"]) for c in chapters if start + 1e-6 < float(c["t"]) < runtime - 1e-6})
    edges = [start, *cuts, runtime]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b > a]


def group_frames(frames: Sequence[float], gap: int = GROUP_FRAMES) -> list[int]:
    """The onset frame of each word: its own, unless it comes at most ``gap - 1`` frames after its group's onset."""
    out: list[int] = []
    for f in frames:
        if out and f - out[-1] <= gap - 1 + 1e-9:
            out.append(out[-1])
        else:
            out.append(max(round(f), out[-1] + gap) if out else round(f))
    return out


def locate(words: Sequence[Sequence[Any]], phrase: Sequence[str]) -> list[int] | None:
    """Indexes into ``words`` (``[t0, t1, text]``) of the words that say ``phrase`` (one token each, compared by
    `rushes.broll.norm`), the first run; None when the phrase is not said word for word."""
    want = [norm(t) for t in phrase]
    have = [norm(w[2]) for w in words]
    n = len(want)
    for i in range(len(have) - n + 1):
        if have[i : i + n] == want:
            return list(range(i, i + n))
    return None


def display(word: str) -> str:
    """A spoken word as the card shows it: its edge punctuation dropped, inner punctuation kept ("0.3", "B-roll")."""
    return re.sub(r"^[^\w$£€+-]+|[^\w%]+$", "", str(word).strip())


def candidate(text: str, max_chars: int, tf: Any) -> Phrase | None:
    """The best phrase of one sentence for a card (see the module doc), or None."""
    if not tokens(text):
        return None
    return pick_phrase([text], min_words=2, max_words=MAX_WORDS, max_chars=max_chars, tf=tf) or pick_phrase(
        [text], min_words=MIN_WORDS, max_words=1, max_chars=max_chars, tf=tf
    )


def timing(
    words: Sequence[Sequence[Any]], fps: float, arrive_s: float, exit_s: float, min_s: float = 0.0
) -> tuple[int, list[int], int]:
    """``(f0, onsets, f1)``: the card's first frame, each word's onset in frames from ``f0`` and its end frame (the
    last word's end, or the last group settled, plus the exit; at least ``min_s`` after ``f0``, the time to read it)."""
    starts = group_frames([float(w[0]) * fps for w in words])
    f0 = starts[0]
    settle = max(round(float(words[-1][1]) * fps), starts[-1] + math.ceil(arrive_s * fps - 1e-6))
    return f0, [s - f0 for s in starts], max(settle + max(1, round(exit_s * fps)), f0 + math.ceil(min_s * fps - 1e-6))
