"""Fit and regression-test the frame picker's ranking from labelled frames (#118).

The picker ranks frames by ``pick.portrait_rank_score``: a weighted sum of named terms (``pick.RANK_TERMS``: lens
contact, open eyes, a real smile, a relaxed mouth, focus, and the penalties for a mouth open mid-word, pursed lips, a
turned head and a hand over the face). The weights were tuned by eye. This module learns them from labels instead:

- a labelled set is a list of preferences, each "frame A should rank above frame B" (``pairs``), built from a
  picker-feature cache with ``labels`` (``rushes.picker-features/1``: one ``good`` frame and the ``bad`` ones), so every
  good frame is preferred over every bad one and over every unlabelled frame it should beat;
- ``fit`` is a deterministic pairwise logistic regression (RankNet-style, plain gradient descent, no randomness) with
  an L2 pull towards the hand-tuned weights, so a small labelled set only moves the weights it has evidence for, and
  every weight keeps the sign its term was designed with (a penalty never becomes a reward);
- ``accuracy`` is the share of preferences an order gets right, the regression number.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

from .pick import RANK_TERMS, RANK_WEIGHTS, portrait_rank_features, rank_cached_features

Pair = tuple[dict, dict]  # (preferred, other)


def _prepared(rows: list[dict]) -> dict[float, dict]:
    """Rows with the take-relative eye and focus levels the live picker uses, by time."""
    return {float(row["t"]): row for row in rank_cached_features(rows)}


def labelled_pairs(cache: dict[str, Any]) -> list[Pair]:
    """Preferences from a ``rushes.picker-features/1`` cache: its good frame above each bad frame."""
    rows = _prepared(cache["rows"])
    labels = cache.get("labels") or {}
    good = labels.get("good") or {}
    good_rows = [rows[t] for t in [float(good.get("feature_time", good.get("time", -1)))] if t in rows]
    bad_rows = [
        rows[float(item.get("feature_time", item.get("time", -1)))]
        for item in labels.get("bad") or []
        if float(item.get("feature_time", item.get("time", -1))) in rows
    ]
    return [(g, b) for g in good_rows for b in bad_rows]


def accuracy(pairs: Iterable[Pair], weights: tuple[float, ...] = RANK_WEIGHTS) -> float:
    """Share of preferences the weights order correctly (ties count as wrong)."""
    pairs = list(pairs)
    if not pairs:
        return 1.0
    w = np.asarray(weights, np.float64)
    right = sum(
        float(w @ np.asarray(portrait_rank_features(a))) > float(w @ np.asarray(portrait_rank_features(b))) for a, b in pairs
    )
    return right / len(pairs)


def fit(
    pairs: Iterable[Pair],
    prior: tuple[float, ...] = RANK_WEIGHTS,
    *,
    l2: float = 0.05,
    steps: int = 2000,
    rate: float = 0.05,
) -> tuple[float, ...]:
    """Weights that order ``pairs`` (pairwise logistic loss), pulled towards ``prior`` and keeping its signs."""
    pairs = list(pairs)
    base = np.asarray(prior, np.float64)
    if not pairs:
        return tuple(float(v) for v in base)
    diffs = np.asarray(
        [np.asarray(portrait_rank_features(a)) - np.asarray(portrait_rank_features(b)) for a, b in pairs], np.float64
    )
    w = base.copy()
    sign = np.sign(base)
    for _ in range(steps):
        margin = diffs @ w
        grad = -(diffs * (1.0 / (1.0 + np.exp(np.clip(margin, -50, 50))))[:, None]).mean(axis=0)
        grad += l2 * (w - base)
        w -= rate * grad
        w = np.where(sign > 0, np.maximum(w, 0.0), np.where(sign < 0, np.minimum(w, 0.0), w))
    return tuple(round(float(v), 4) for v in w)


def report(paths: Iterable[Path | str]) -> dict[str, Any]:
    """Fit on every labelled cache in ``paths`` and compare with the hand-tuned weights."""
    pairs: list[Pair] = []
    for path in paths:
        pairs += labelled_pairs(json.loads(Path(path).read_text(encoding="utf-8")))
    fitted = fit(pairs)
    return {
        "pairs": len(pairs),
        "terms": list(RANK_TERMS),
        "hand": list(RANK_WEIGHTS),
        "fitted": list(fitted),
        "hand_accuracy": accuracy(pairs),
        "fitted_accuracy": accuracy(pairs, fitted),
    }
