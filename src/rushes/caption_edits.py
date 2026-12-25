"""Which caption a person's change belongs to, and what of it is left when words of the caption went out of the edit.

A change is written down with the take times of the first and the last word of its caption (``edits.json`` ``captions``
``t`` and ``to``). The caption that starts on ``t`` has it. When that word is not in the edit any more, the caption that
shows the most of the others has it. A text a person wrote loses only the words that went out, and a word that comes back
beside the ones it was written for is said as it is.

Invariants:
- A time a person set survives when the first word goes. Test: tests/test_review_times.py::test_a_caption_keeps_its_time_and_its_words_when_the_first_one_goes_out
- A word put back beside a corrected text is in the caption. Test: tests/test_review_times.py::test_a_word_put_back_beside_a_corrected_text_is_in_the_caption
- The player pairs the words of a text the same way (``pairWords`` in ui/src/lib/captionRules.ts). Test: tests/test_player_rules.py::test_the_player_runs_the_same_cases

Pure functions.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from .decision_id import ms


def plain(word: str) -> str:
    return re.sub(r"[^\w']", "", word).lower()


def pair_words(new: Sequence[str], old: Sequence[str]) -> list[int | None]:
    """The word of ``old`` each word of ``new`` stands for: the same words in order (the longest such run), and between two
    of them, where as many words were written as were there, one for one. None: a word that was added."""
    a, b = [plain(w) for w in new], [plain(w) for w in old]
    long = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(b) - 1, -1, -1):
            long[i][j] = long[i + 1][j + 1] + 1 if a[i] == b[j] else max(long[i + 1][j], long[i][j + 1])
    out: list[int | None] = [None] * len(a)
    i = j = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            out[i] = j
            i, j = i + 1, j + 1
        elif long[i + 1][j] >= long[i][j + 1]:
            i += 1
        else:
            j += 1
    at, last = -1, -1
    for k, m in [*((k, m) for k, m in enumerate(out) if m is not None), (len(a), len(b))]:
        if k - at == m - last:
            for n in range(at + 1, k):
                out[n] = last + n - at
        at, last = k, m
    return out


def text_left(text: str, old: Sequence[str], gone: Collection[int]) -> str:
    """``text`` without what it says for the words ``gone`` (places in ``old``)."""
    said = text.split()
    pairs = pair_words(said, old)
    keep = []
    for k, word in enumerate(said):
        if (m := pairs[k]) is not None:
            if m not in gone:
                keep.append(word)
            continue
        before = next((p for p in reversed(pairs[:k]) if p is not None), -1)
        after = next((p for p in pairs[k + 1 :] if p is not None), len(old))
        there = range(before + 1, after)  # what the added words were written for
        if not there or any(n not in gone for n in there):
            keep.append(word)
    return " ".join(keep)


def outside(at: Sequence[int | None], a: int, b: int) -> tuple[int, int]:
    """Where in a caption the words lie that a text for ``a`` to ``b`` was written for: the place of the first one and the
    place after the last one, for the take times (ms) ``at`` of its words. All of it when that is not known."""
    inside = [k for k, t in enumerate(at) if t is not None and a <= t <= b]
    return (inside[0], inside[-1] + 1) if inside else (0, len(at))


def whose(spans: Sequence[tuple], start: dict[int, int], overrides: list[dict], found: list[dict | None]) -> list[dict | None]:
    """``found`` (the override of each caption that starts on its ``t``) with the ones whose first word is out of the edit:
    each goes to the caption without one of its own that shows the most words between ``t`` and ``to``, the first of them;
    one that hides goes to every caption that lies all in there. ``start``: the take time (ms) of every source word."""
    out = list(found)
    used = {id(o) for o in found if o is not None}
    for o in overrides:
        if id(o) in used or o.get("to") is None or ms(float(o["t"])) in {start.get(sp[0]) for sp in spans if sp[0] is not None}:
            continue
        a, b = ms(float(o["t"])), ms(float(o["to"]))
        share = []
        for k, (w0, w1) in enumerate(spans):
            own = [start[i] for i in range(w0, w1 + 1) if i in start] if w0 is not None and w1 is not None else []
            inside = sum(a <= t <= b for t in own)
            whole = bool(own) and inside == len(own)
            share.append(0 if out[k] is not None or (o.get("hide") and not whole) else inside)
        most = max(share, default=0)
        if not most:
            continue
        first = spans[share.index(most)][0]  # a line the video opens on is said twice: both show it
        for k, n in enumerate(share):
            if n and (o.get("hide") or spans[k][0] == first):
                out[k] = o
    return out
