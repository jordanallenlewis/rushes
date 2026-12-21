"""Learned frame ranking (#118): the picker's weights are fitted and regression-tested on labelled frames."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes.thumbs.pick import RANK_TERMS, RANK_WEIGHTS, portrait_rank_features, portrait_rank_score
from rushes.thumbs.rank_fit import accuracy, fit, labelled_pairs, report

NASA = Path(__file__).parent / "data" / "nasa_picker_features.json"


def _row(t, **values):
    base = {"t": t, "pose": 0.95, "eye_contact": 0.9, "eye_open": 1.0, "smile": 0.0, "mar": 0.05, "jaw_open": 0.02}
    base["face_sharpness_rel"] = 1.0
    return {**base, **values}


# Synthetic labelled pairs (preferred, other), one per failure the picker must rank down.
SYNTHETIC = [
    (_row(1, smile=0.8, mar=0.3, jaw_open=0.03), _row(2)),  # a real grin over a neutral face
    (_row(3), _row(4, mar=0.35, jaw_open=0.2)),  # closed mouth over mid-word
    (_row(5), _row(6, eye_contact=0.3)),  # to the lens over off-lens
    (_row(7), _row(8, hand_occluder=0.7)),  # a clear face over a hand
    (_row(9), _row(10, pose=0.3)),  # facing over turned away
    (_row(11), _row(12, pucker=0.4)),  # relaxed lips over pursed
    (_row(13), _row(14, eye_open=0.4)),  # open eyes over a blink
]


def test_the_score_is_the_weighted_sum_of_named_terms():
    row = _row(0, smile=0.6, mar=0.2, pucker=0.1, hand_occluder=0.2)
    features = portrait_rank_features(row)
    assert len(features) == len(RANK_TERMS) == len(RANK_WEIGHTS)
    assert portrait_rank_score(row) == pytest.approx(sum(w * v for w, v in zip(RANK_WEIGHTS, features, strict=True)))


def test_nasa_labels_give_good_over_bad_pairs():
    pairs = labelled_pairs(json.loads(NASA.read_text()))
    assert len(pairs) == 2
    assert all(good["t"] == pytest.approx(23.4) for good, _ in pairs)


def test_the_hand_order_passes_the_labelled_regression_set():
    pairs = labelled_pairs(json.loads(NASA.read_text())) + SYNTHETIC
    assert accuracy(pairs) == 1.0


def test_the_fit_keeps_every_labelled_preference_and_every_sign():
    pairs = labelled_pairs(json.loads(NASA.read_text())) + SYNTHETIC
    fitted = fit(pairs)
    assert accuracy(pairs, fitted) == 1.0
    assert all((w >= 0) == (h >= 0) for w, h in zip(fitted, RANK_WEIGHTS, strict=True))
    assert fit(pairs) == fitted  # deterministic


def test_the_fit_learns_from_labels_not_from_the_prior():
    # a channel that prefers a closed-mouth, neutral face over a grin: the labels flip the hand order
    flipped = [(_row(2 * i), _row(2 * i + 1, smile=0.8, mar=0.3, jaw_open=0.03, eye_contact=0.89)) for i in range(6)]
    assert accuracy(flipped) == 0.0
    fitted = fit(flipped, steps=4000, rate=0.2)
    assert accuracy(flipped, fitted) == 1.0
    assert fitted[RANK_TERMS.index("smile")] < RANK_WEIGHTS[RANK_TERMS.index("smile")]


def test_report_compares_hand_and_fitted_weights():
    result = report([NASA])
    assert result["pairs"] == 2 and result["terms"] == list(RANK_TERMS)
    assert result["hand_accuracy"] == 1.0 and result["fitted_accuracy"] == 1.0
