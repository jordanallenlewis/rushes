"""Word-level trims keep the kept words' own sound whole (review of the NASA example, issue #63).

A kept word's decay or a final stop's burst can stay a little over the voiced level, and the next kept word's sound
can start well before its aligned letter onset. The cut points sit in the quiet valley between the kept word and the
removed sound, never inside either kept word."""

from __future__ import annotations

import numpy as np

from rushes import trims

HOP = 0.01


def words_of(spec):
    return [{"i": i, "w": w, "t0": a, "t1": b, "aligned": True} for i, (w, a, b) in enumerate(spec)]


def env_of(duration: float, parts: list[tuple[float, float, float]]) -> np.ndarray:
    """-60 dB room, then each (t0, t1, level) painted on; speech is -20 dB."""
    env = np.full(round(duration / HOP), -60.0)
    for a, b, db in parts:
        env[round(a / HOP) : round(b / HOP)] = db
    return env


def refine(words, env, reason="filler", w=1):
    found = [trims._cand(words, reason, w, w)]
    trims.annotate(found, "main")
    trims.refine(found, words, env, HOP, fps=30, handle=0.005, protect_release=True, max_pause=0.9, min_gap=0.2)
    return found[0]


def test_a_final_stops_burst_stays_with_its_word():
    # "climate" ends at 0.58; its closure 0.58-0.62, then the /t/ burst 0.62-0.70; "uh" 1.12-1.50; "with" 1.70
    words = words_of([("climate,", 0.2, 0.58), ("uh,", 1.3, 1.38), ("with", 1.7, 1.9)])
    env = env_of(3, [(0.2, 0.58, -20), (0.62, 0.70, -38), (1.12, 1.5, -25), (1.7, 1.9, -20)])
    t = refine(words, env)
    assert t["action"] == "cut"
    assert t["cut0"] >= 0.70  # was 0.67: the cut went through the burst and clipped the word's last consonant
    assert t["cut1"] <= 1.7


def test_a_decay_over_the_voiced_level_does_not_make_the_filler_tight():
    # "emissions" decays at -38 dB to 1.17, a quiet frame at 1.18, a low run-up, then "uh" (aligned late at 1.40)
    words = words_of([("emissions,", 0.5, 1.0), ("uh,", 1.40, 1.46), ("for", 1.75, 2.0)])
    env = env_of(3, [(0.5, 1.0, -20), (1.0, 1.18, -38), (1.19, 1.26, -42), (1.26, 1.55, -28), (1.75, 2.0, -20)])
    t = refine(words, env)
    assert t["action"] == "cut", t.get("why")  # was "tight": the decay joined the filler's voiced run
    assert 1.15 <= t["cut0"] <= 1.2
    assert 1.55 <= t["cut1"] <= 1.75


def test_the_next_words_onset_before_its_aligned_time_is_kept():
    # "uh" 1.20-1.50, one quiet frame at 1.55, then "over" sounds from 1.56 although aligned at 1.68
    words = words_of([("temperature,", 0.3, 0.9), ("uh,", 1.3, 1.38), ("over", 1.68, 1.9)])
    env = env_of(3, [(0.3, 0.9, -20), (1.2, 1.55, -26), (1.55, 1.56, -46), (1.56, 1.9, -20)])
    env[121:155] = -26
    t = refine(words, env)
    assert t["action"] == "cut"
    assert t["cut1"] <= 1.57  # was 1.70: the cut took the first 140 ms of "over"


def test_a_glued_repeat_goes_with_its_connector():
    # "direction. and so, so these": "and so" runs together, a valley before "and" and between the two copies
    spec = [("direction.", 0.2, 0.8), ("and", 1.3, 1.4), ("so", 1.42, 1.52), ("so", 1.80, 1.88), ("these", 2.0, 2.3)]
    words = words_of(spec)
    env = env_of(3, [(0.2, 0.8, -20), (1.25, 1.6, -20), (1.62, 1.66, -40), (1.78, 2.3, -20)])
    found = trims.detect(words, "en", fillers=False, repeats=True, false_starts=False)
    trims.annotate(found, "main")
    anchor = found[0]["anchor"]
    trims.refine(found, words, env, HOP, fps=30, handle=0.005, protect_release=True, max_pause=0.9, min_gap=0.2)
    t = found[0]
    assert t["action"] == "cut" and t["moved"] == "connector"
    assert (t["w0"], t["w1"]) == (1, 2) and t["words"] == ["and", "so"]
    assert t["anchor"] == anchor  # a veto still names it
    assert 0.8 <= t["cut0"] <= 1.25 and 1.66 <= t["cut1"] <= 1.78


def test_a_dropped_hesitation_suffix_ends_before_its_sound():
    from rushes.stages.cut import protect_joins

    # "first [uh-]and so" before a cut: the suffix sounds from 1.30 although "and" is aligned at 1.50
    spec = [("first", 0.5, 1.0), ("and", 1.5, 1.6), ("so", 1.62, 1.7), ("discard", 2.0, 2.2), ("Next", 3.0, 3.5)]
    words = [dict(i=i, w=w, t0=a, t1=b) for i, (w, a, b) in enumerate(spec)]
    env = env_of(4, [(0.5, 1.0, -20), (1.3, 1.7, -25), (3.0, 3.5, -20)])
    pieces = [dict(src0=0, src1=1.9), dict(src0=3, src1=4)]
    removed: set[int] = set()
    sid = {w["i"]: int(w["t0"] >= 3) for w in words}
    protect_joins(pieces, words, {0, 1}, sid, removed, set(), env, 30, 0.15)
    assert removed == {1, 2}
    assert pieces[0]["src1"] <= 1.3  # was 1.5: 0.2 s of the dropped suffix's sound stayed at the end of the piece
