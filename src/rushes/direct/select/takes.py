"""Take groups, lite: takes of one line found by the retakes stage's opening-overlap rule (restarts chain). The
selector keeps at most one take, chosen by value, instead of always the last one."""

from __future__ import annotations

from collections.abc import Sequence

from ...util import norm_words, restarts
from .model import TakeGroup, Unit


def take_groups(sentences: Sequence[dict], min_shared: int = 3) -> list[tuple[int, ...]]:
    """Sentence ids that are takes of one line, each group in source order (``sentences.json`` rows)."""
    words = [norm_words(s["text"]) for s in sentences]
    parent = list(range(len(sentences)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(sentences)):
        for j in (i + 1, i + 2):
            if j < len(sentences) and restarts(words[i], words[j], min_shared):
                parent[root(j)] = root(i)
                break
    groups: dict[int, list[int]] = {}
    for i in range(len(sentences)):
        groups.setdefault(root(i), []).append(int(sentences[i]["id"]))
    return [tuple(g) for g in groups.values() if len(g) > 1]


def take_group(units: Sequence[Unit], sentence_ids: Sequence[int]) -> TakeGroup:
    """One take per sentence: the units of that sentence."""
    takes = tuple(tuple(u.id for u in units if u.sentence == s) for s in sentence_ids)
    return TakeGroup(tuple(t for t in takes if t))
