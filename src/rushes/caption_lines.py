"""Caption layout for languages without phrasing rules.

Use UAX #14 for line boundaries and UAX #29 for indivisible clusters. Only
source times can start another cue. A long untimed phrase gets more rows.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache

from uniseg.graphemecluster import grapheme_clusters
from uniseg.linebreak import line_break_boundaries

from .speech_text import CLOSING, OPENING, STOP, join

Fits = Callable[[str], bool]


def rows(text: str, fits: Fits) -> list[str]:
    """Greedy fitting with the actual shaped width, including kerning and joins."""
    if fits(text):
        return [text]
    legal = set(line_break_boundaries(text))
    out = []
    start = pos = last = 0
    for cluster in grapheme_clusters(text):
        end = pos + len(cluster)
        if pos > start and not fits(text[start:end].rstrip()):
            cut = last if last > start else pos
            # An emergency wrap must not put closing punctuation on its own.
            while cut > start and (text[cut] in CLOSING or text[cut - 1] in OPENING):
                cut = max((n for n in legal if start < n < cut), default=start)
            if cut > start:
                out.append(text[start:cut].rstrip())
                start = cut
        pos = end
        if pos in legal:
            last = pos
    if text[start:].strip():
        out.append(text[start:].rstrip())
    return out


@lru_cache(maxsize=4096)
def length(text: str) -> int:
    return sum(1 for _ in grapheme_clusters(text))


def groups(ow: list[list], source: list[dict], lang: str, fits: Fits, lines: int, pause: float, duration: float) -> list:
    """Group at native sentence ends, pauses or the last legal boundary that fits."""
    out = []
    start = 0
    for i in range(1, len(ow)):
        prev, word = source[i - 1], source[i]
        span = source[start : i + 1]
        text = join(span, lang)
        before = len(text) - len(word["w"])
        if (
            prev.get("cue")
            or word.get("cue")
            or (
                (
                    STOP.search(prev["w"])
                    or ow[i][0] - ow[i - 1][1] > pause
                    or ow[i][1] - ow[start][0] > duration
                    or len(rows(text, fits)) > lines
                )
                and before in line_break_boundaries(text)
            )
        ):
            if ow[i][0] > ow[start][0]:
                out.append(ow[start:i])
                start = i
    if ow:
        out.append(ow[start:])
    return out


class Cue(list):
    """Keep the original timed tokens separate from their visible rows."""

    def __init__(self, words: list[list], source: list[dict], lang: str, fits: Fits):
        super().__init__(words)
        self.text = join(source, lang)
        self.lines = rows(self.text, fits)
        self.timed = not any(w.get("cue") or w.get("placed") == "spread" for w in source)
        self.rows = []
        i = 0
        for line in self.lines:
            j = i
            while j < len(words) and len(" ".join(w[2] for w in words[i:j])) < len(line):
                j += 1
            if " ".join(w[2] for w in words[i:j]) != line:
                self.timed = False
            self.rows.append(words[i:j])
            i = j
        if not self.timed or i != len(words):
            self.timed = False
            self.rows = [[[words[0][0], words[-1][1], line]] for line in self.lines]


def can_highlight(cue: Cue, lang: str, fps: float) -> bool:
    """Colour only separate, timed words with distinct visible onsets."""
    from .stages.captions import frame_of

    return bool(
        lang
        and lang not in ("ar", "hi")
        and cue.timed
        and all(w[1] > w[0] for w in cue)
        and all(frame_of(a[0], fps) < frame_of(b[0], fps) for a, b in zip(cue, cue[1:]))
    )
