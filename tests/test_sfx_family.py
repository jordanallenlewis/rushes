"""Sound effects that belong together (rushes#1056, ``sound.sfx_family``): one sound for each kind of moment, louder for
what matters more, on its frame, off the words, with planned quiet; every rule measured on the finished mix."""

from __future__ import annotations

import json
from collections import Counter

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from rushes.artifacts import read_artifact, write_artifact
from rushes.audio import landing
from rushes.audio import sfxfamily as fam
from rushes.audio.chain import master_limit
from rushes.audio.dsp import momentary
from rushes.pipeline import load_stages, run_stage
from rushes.schema import SPEC

from .test_sfx_content import _talk
from .test_sound_stage import SR, _sfx_ctx

FPS = 30.0


def ev(t, role="contact", weight=0.5, **more):
    return {
        "kind": "graphic",
        "t": t,
        "ref": f"e{t}",
        "id": f"sfx:{round(t * 1000):010x}",
        "role": role,
        "weight": weight,
        **more,
    }


def voiced(n, seed=0):
    """Noise with its energy where a voice has it, 1.0 RMS."""
    y = signal.sosfilt(
        signal.butter(2, [150, 1800], btype="bandpass", fs=SR, output="sos"), np.random.default_rng(seed).standard_normal(n)
    )
    return (y / np.sqrt(np.mean(y**2))).astype(np.float32)


def arrange(events, words=(), cap=99, gap=0.5, main=None, end=60.0):
    return fam.arrange(events, list(words), FPS, end, cap, gap, main)


def finished(events, words=(), main=None, family="soft", bed=0.02, end=60.0, **kw):
    """The sounds on a steady bed, as the stage records them, with the measured rules."""
    base = (np.random.default_rng(0).standard_normal((round(end * SR), 2)) * bed).astype(np.float32)
    sounds, _ = arrange(events, words, main=main, end=end, **kw)
    out, recs, hushes, _ = fam.mix(base, SR, sounds, family, -14.0, 11.0)
    doc = {"events": recs, "hushes": hushes, "main": main, "ref_m": -14.0, "family": family}
    return base, out, doc, *fam.check(out, base, SR, doc, list(words), FPS)


# ------------------------------------------------------------------------------------------------ the rules
def test_the_schema_offers_every_family():
    assert SPEC["sound"]["sfx_family"][2]["enum"] == ["off", *fam.FAMILIES]


@pytest.mark.parametrize("family", fam.FAMILIES)
def test_every_rule_holds_on_the_finished_mix(family):
    events = [ev(2.0 + 3 * i, role, w) for i, (role, w) in enumerate([(r, w) for w in (0.0, 0.5, 1.0) for r in fam.ROLES])]
    *_, kept, info = finished(events, family=family)
    assert all(kept.values()), info
    assert info["sounds"] == 12


def test_the_same_sweep_is_8_to_12_db_louder_for_the_main_reveal():
    _, out, doc, kept, _ = finished([ev(5.0, "sweep", 0.0), ev(15.0, "sweep", 1.0)], bed=0.0)
    small, big = (momentary(out[round((t - 1) * SR) : round((t + 1) * SR)], SR).max() for t in (5.0, 15.0))
    louder = big - small - (doc["events"][1]["vary_db"] - doc["events"][0]["vary_db"])
    assert 8 <= louder <= 12
    assert kept["loudness_follows_weight"]


def test_the_range_holds_as_it_is_heard_for_every_repeat():
    for small in (0.0, 0.1):
        for n in range(4):  # whatever variation the two get
            events = [ev(4.0 + 2 * i, "sweep", 0.5) for i in range(n)] + [ev(20.0, "sweep", small), ev(24.0, "sweep", 1.0)]
            _, _, _, _, info = finished(events, bed=0.0)
            assert 8 <= info["main_over_small_db"]["sweep"] <= 12, (small, n)


def test_a_quiet_word_cannot_make_the_gap_between_sweeps_too_wide():
    voice = voiced(5 * SR) * 0.024
    base = np.repeat(voice[:, None], 2, 1)
    events = [ev(1.5, "sweep", 0.0), ev(3.5, "sweep", 1.0)]
    words = [(1.0, 1.9, False)]
    out, recs, _, left = fam.compose(events, words, FPS, 9, 0.5, None, base, SR, "soft", -14.0, 11.0, voice)
    assert [e["id"] for e in recs] == [events[1]["id"]]
    assert left[0]["id"] == events[0]["id"] and "dB" in left[0]["reason"]
    assert np.array_equal(out[: 2 * SR], base[: 2 * SR])


@pytest.mark.parametrize("change", [-2.0, 4.0])
def test_the_check_uses_the_heard_gap_for_every_small_sweep(change):
    base, out, doc, *_ = finished([ev(1, "sweep", 0), ev(2, "sweep", 0), ev(3, "sweep", 1)], bed=0, end=4)
    small = doc["events"][1]
    a, b = (round(t * SR) for t in small["span"])
    out[a:b] *= 10 ** (change / 20)
    small["M_max"] += change
    small["eased_db"] = max(-change, 0)
    doc["events"][2]["eased_db"] = max(change, 0)
    kept, info = fam.check(out, base, SR, doc, [], FPS)
    assert not kept["loudness_follows_weight"], info
    assert not 8 <= info["main_over_small_db"]["sweep"] <= 12


@pytest.mark.parametrize("role", ["sweep", "grow"])
def test_a_sweep_of_another_family_is_found(role):
    base, out, doc, kept, _ = finished([ev(5.0, role), ev(9.0, role), ev(13.0, role)], bed=0.001)
    assert kept["same_moment_same_sound"]
    e = doc["events"][1]
    y, peak = fam.sound("deep", role, SR, e["lead_s"], e["tail_s"], e["semis"])
    a = round(e["t"] * SR) - peak
    out[a - SR : a + SR] = base[a - SR : a + SR]
    out[a : a + len(y)] += (y * 0.05)[:, None]
    assert not fam.check(out, base, SR, doc, [], FPS)[0]["same_moment_same_sound"]


@pytest.mark.parametrize("weight", [0.0, 0.5, 1.0])
def test_a_sweep_is_heard_4_to_8_frames_early(weight):
    *_, info = finished([ev(5.0, "sweep", weight), ev(9.0, "grow", weight)], bed=0.0)
    assert all(3.9 <= r["early_frames"] <= 8.1 for r in info["rows"]), info["rows"]


def test_a_hit_is_on_its_frame_and_a_sweep_arrives_with_it():
    _, _, doc, _, info = finished([ev(5.0), ev(10.0, "answer"), ev(15.0, "sweep", 0.0), ev(20.0, "grow", 1.0)], bed=0.0)
    hit1, hit2, sweep, grow = info["rows"]
    assert abs(hit1["peak_off_frames"]) <= 1 and abs(hit2["peak_off_frames"]) <= 1
    for row in (sweep, grow):
        assert abs(row["peak_off_frames"]) <= 2
    assert [round(e["lead_s"] * FPS) for e in doc["events"][2:]] == [4, 8]


def test_a_sound_takes_a_pause_first_and_never_the_beginning_of_a_stressed_word():
    words = [(4.0, 5.02, True), (5.6, 7.0, True), (7.1, 9.0, False), (9.05, 9.3, True)]
    kept, left = arrange([ev(5.0667), ev(5.6), ev(6.3), ev(7.05), ev(9.0667)], words)
    assert [(round(e["t"] * FPS), len(e.get("under", []))) for e in kept] == [(153, 0), (189, 1), (212, 0)]
    # 153: one frame later, 0.05 s after the word; 189: under the word, past its beginning; 212: beside the unstressed one
    assert Counter(e["reason"] for e in left) == {"no room off the beginning of the stressed words": 2}
    for e in kept:
        a, b = e["span"]
        assert not any(s and a < t0 + fam.beginning(FPS) - 1e-6 and b > t0 for t0, _t1, s in words)
    # a punchline belongs in the pause after the line, or nowhere
    kept, left = arrange([ev(6.3, "answer") | {"kind": "punchline"}], words)
    assert not kept and left[0]["reason"] == "no pause after it"


def test_a_sound_under_words_is_12_db_below_each_of_them():
    base = np.zeros((round(12 * SR), 2), np.float32)
    words = [(1.0, 1.4, True), (1.45, 1.9, False), (3.0, 3.6, True), (5.0, 5.6, True)]
    for (a, b, _), loud in zip(words, (0.2, 0.06, 0.2, 0.0004), strict=True):  # the second is quieter, the last a breath
        base[round(a * SR) : round(b * SR)] = (voiced(round(b * SR) - round(a * SR)) * loud)[:, None]
    sounds, _ = fam.arrange([ev(1.5, "sweep", 0.5), ev(3.3, "answer"), ev(5.3, "answer")], words, FPS, 12.0, 9, 0.5, None)
    assert all(e["under"] for e in sounds) and len(sounds) == 3
    out, recs, hushes, left = fam.mix(base, SR, sounds, "soft", -14.0, 11.0, base[:, 0])
    assert [e["reason"] for e in left] == ["the words over it are too quiet"] and recs[0]["eased_db"] > 1
    kept, info = fam.check(out, base, SR, {"events": recs, "hushes": hushes, "ref_m": -14.0}, words, FPS, base[:, 0])
    assert kept["under_the_voice"] and kept["off_stressed_words"] and kept["loudness_follows_weight"], info
    assert -14 <= info["rows"][0]["in_words_db"] <= -12 and info["rows"][1]["in_words_db"] <= -12
    louder = base + (out - base) * 1.6  # 4 dB more is heard over the quiet word
    assert not fam.check(louder, base, SR, {"events": recs, "hushes": []}, words, FPS, base[:, 0])[0]["under_the_voice"]


def test_music_cannot_hide_a_quiet_word_from_the_mixer_or_the_check():
    words = [(1.0, 1.9, False)]
    voice = voiced(3 * SR) * 0.024
    base = np.repeat((voice + 0.08 * voiced(len(voice), 44))[:, None], 2, 1)
    sounds, _ = arrange([ev(1.5, "sweep", 0.0)], words)
    out, recs, _, _ = fam.mix(base, SR, sounds, "soft", -14.0, 11.0, voice)
    (e,) = recs
    a, b = (round(t * SR) for t in e["span"])
    fx = out - base
    assert fam.against(fx[a:b, 0], voice[a:b], SR) <= -12
    doc = {"events": recs, "family": "soft", "ref_m": -14.0}
    kept, info = fam.check(base + 10 ** (1.1 / 20) * fx, base, SR, doc, words, FPS, voice)
    assert not kept["under_the_voice"] and info["in_words_db"] > -12
    for missing in (None, voice[:SR]):
        kept, info = fam.check(out, base, SR, doc, words, FPS, missing)
        assert not kept["under_the_voice"] and "voice" in info["rows"][0]["reason"]


def test_the_place_of_a_sound_nobody_would_hear_goes_to_the_next():
    base = np.zeros((round(12 * SR), 2), np.float32)
    words = [(1.0, 1.6, True), (3.0, 3.6, True)]
    for (a, b, _), loud in zip(words, (0.0004, 0.2), strict=True):
        base[round(a * SR) : round(b * SR)] = (voiced(round(b * SR) - round(a * SR)) * loud)[:, None]
    events = [ev(1.3, "answer", 0.5), ev(3.3, "answer", 0.4)]
    out, recs, _, left = fam.compose(events, words, FPS, 1, 1.5, None, base, SR, "soft", -14.0, 11.0, base[:, 0])
    assert [e["ref"] for e in recs] == ["e3.3"] and np.any(out != base)
    assert [e["reason"] for e in left] == ["the words over it are too quiet"]


def test_stressed_words_are_the_loud_ones():
    x = np.zeros(round(5 * SR), np.float32)
    words = [(0.5 * i, 0.5 * i + 0.4) for i in range(10)]
    for i, (a, b) in enumerate(words):
        x[round(a * SR) : round(b * SR)] = 0.3 if i in (0, 3, 6, 9) else 0.03
    x[round(1.1 * SR) : round(1.12 * SR)] = 0.3  # the peak counts, not the length
    assert [i for i, s in enumerate(fam.stressed(words, x, SR)) if x[round(words[i][0] * SR) + 1] > 0.1 and s] == [0, 3, 6, 9]
    assert fam.stressed([(1.0, 1.0), (4.98, 6.0)], x * 0, SR) == [False, False]


def _drawn(*steps, f0=30):
    return [{"id": "s1", "f0": f0, "changes": [{"f": f, "word": "x", "do": d, "of": "o"} for f, d in steps]}]


def test_ordered_steps_rise_by_a_semitone():
    events = [
        {**e, "id": e["ref"], "ref": f"{e['ref']}{i}"}
        for i, e in enumerate(fam.scene_events(_drawn((60, "show"), *((150 + 60 * i, "bar") for i in range(4))), FPS))
    ]
    assert [e.get("step") for e in events] == [None, None, 0, 1, 2, 3]
    *_, kept, info = finished(events, cap=3, gap=0.9, bed=0.0)  # a list counts once
    pitch = [r["pitch_hz"] for r in info["rows"][2:]]
    assert len(pitch) == 4 and kept["steps_rise"]
    assert np.allclose(12 * np.log2(np.array(pitch[1:]) / pitch[:-1]), 1.0, atol=0.3)


def test_a_step_nobody_hears_leaves_no_gap_in_the_climb():
    steps = [ev(2.0 + i, "contact", 0.3) | {"step": i, "list": "l"} for i in range(5)]
    sounds, left = arrange(steps, [(2.98, 3.5, True)])  # the second one falls on the beginning of a word
    assert len(left) == 1 and [e["semis"] for e in sounds] == [0, 1, 2, 3]


@pytest.mark.parametrize(
    ("steps", "rise"),
    [
        (((30, "bar"), (90, "bar"), (150, "bar")), [0, 1, 2]),  # a chart whose first bar opens the scene
        (((30, "show"), (90, "beside"), (150, "beside")), [None, 1, 2]),  # three things side by side
        (((30, "show"), (90, "count"), (150, "count"), (210, "count")), [None, 0, 1, 2]),  # a counter
        (((30, "show"), (90, "beside"), (150, "count")), [None, None, None]),
        (((30, "show"), (90, "become"), (150, "become"), (210, "become")), [None] * 4),  # changes, not a list
    ],
)
def test_lists_and_counters_are_found(steps, rise):
    scene, *changes = fam.scene_events(_drawn(*steps), FPS)
    assert (scene["t"], scene["role"], scene["weight"]) == (1.0, "sweep", 0.8)  # the picture is there at once
    assert [e.get("step") for e in changes] == rise


def test_two_lists_are_told_apart():
    a = _drawn((30, "show"), *((90 + 30 * i, "bar") for i in range(3)))
    b = [{**_drawn((330, "show"), *((390 + 30 * i, "bar") for i in range(3)), f0=330)[0], "id": "s2"}]
    events = [{**e, "id": f"{e['ref']}{i}"} for i, e in enumerate(fam.scene_events(a + b, FPS))]
    *_, kept, info = finished(events, gap=0.5, bed=0.0)
    assert kept["steps_rise"] and len(info["step_errors_semitones"]) == 4  # not from the end of one to the start of the next


def test_changes_that_follow_each_other_closely_are_one_sound():
    sounds, left = arrange([ev(2.0 + i * 2 / FPS, "contact", 0.3 + 0.1 * i) for i in range(4)], gap=0.0)
    assert len(sounds) == 1 and len(left) == 3  # each less than 3 frames after the one before
    steps = [ev(2.0 + i * 3 / FPS, "contact", 0.3) | {"step": i, "list": "l"} for i in range(4)]
    words = [(1.0, 2.0 + 3 / FPS - 0.0501, True), (2.0 + 4 / FPS + 0.19, 3.0, True)]
    sounds, _ = arrange(steps, words)
    f = [e["frame"] for e in sounds]
    assert f and all(b - a >= fam.MERGE for a, b in zip(f, f[1:], strict=False))


@pytest.mark.parametrize("heavier", [0, 1])
def test_thirty_ms_between_sounds_even_in_a_list(heavier):
    # A click starts 3 ms before its frame and ends 30 ms after it. Three frames apart can still be too close.
    events = [ev(1 + i * 0.06, weight=0.2 if i != heavier else 0.5, step=i, list="l") for i in range(2)]
    sounds, left = fam.arrange(events, [], 50, 3, 10, 0.5, None)
    assert [s["id"] for s in sounds] == [events[heavier]["id"]]
    assert sounds[0]["step"] == 0 and "run into" in left[0]["reason"]


def test_thirty_ms_of_space_is_enough():
    # The pop ends 90 ms after its frame. The sweep starts four frames (80 ms) before its own.
    sounds, left = fam.arrange([ev(1, "answer"), ev(1.2, "sweep", 0.1)], [], 50, 3, 10, 0, None)
    assert len(sounds) == 2 and not left
    assert sounds[1]["span"][0] - sounds[0]["span"][1] == pytest.approx(0.03)
    base = np.zeros((3 * SR, 2), np.float32)
    out, recs, hushes, _ = fam.mix(base, SR, sounds, "soft", -14.0, 11.0)
    doc = {"events": recs, "hushes": hushes, "ref_m": -14.0, "family": "soft"}
    assert fam.check(out, base, SR, doc, [], 50)[0]["changes_are_one_sound"]
    recs[1]["span"][0] -= 0.001
    assert not fam.check(out, base, SR, doc, [], 50)[0]["changes_are_one_sound"]


def test_repeats_vary_and_changes_that_come_together_are_one_sound():
    sounds, left = arrange([ev(2.0 + 2 * i) for i in range(6)] + [ev(2.0 + 1 / FPS, "sweep", 0.9)])
    assert len(sounds) == 6 and sounds[0]["role"] == "sweep" and "one sound with" in left[0]["reason"]
    same = [(e["semis"], e["vary_db"]) for e in sounds if e["role"] == "contact"]
    assert all(len({a, b, c}) > 1 for a, b, c in zip(same, same[1:], same[2:], strict=False))


def test_an_important_small_sound_has_quiet_before_it():
    base, out, doc, kept, info = finished([ev(5.0, "contact", 1.0), ev(9.0, "contact", 0.2)], bed=0.05)
    a, b = doc["events"][0]["quiet"]
    assert round((b - a) * FPS) >= 4 and "quiet" not in doc["events"][1]
    level = [20 * np.log10(np.sqrt(np.mean(x[round(a * SR) : round(b * SR)] ** 2))) for x in (base, out)]
    assert 11 <= level[0] - level[1] <= 13 and kept["quiet_before"]
    assert info["rows"][0]["quiet_frames"] == 4
    # no room for it: a word ends right before
    sounds, _ = arrange([ev(5.0, "contact", 1.0)], [(4.0, 4.93)])
    assert sounds[0]["weight"] < fam.IMPORTANT and "quiet" not in sounds[0]


def test_a_quiet_that_cannot_be_had_makes_the_sound_a_small_one():
    n = round(10 * SR)
    base = np.repeat(voiced(n)[:, None], 2, 1) * 0.01
    hit = slice(round(4.9 * SR), round(4.95 * SR))
    words = [(1.0, 2.0, True)]
    for loud, small in ((0.03, False), (0.1, False), (2.5, True)):  # a drum right before it, louder and louder
        x = base.copy()
        x[hit] *= loud / 0.01
        out, recs, hushes, _ = fam.compose([ev(5.0, "contact", 1.0)], words, FPS, 9, 0.5, None, x, SR, "soft", -14.0, 11.0)
        assert ("softer" in recs[0]) is small and bool(hushes) is not small, loud
        doc = {"events": recs, "hushes": hushes, "ref_m": -14.0, "family": "soft"}
        kept, info = fam.check(out, x, SR, doc, words, FPS)
        assert all(kept.values()) and info["played_small"] == small, info


def test_a_list_does_not_fade_while_it_climbs():
    base = np.zeros((round(6 * SR), 2), np.float32)
    words = [(1.0, 1.4, False), (2.0, 2.4, False), (3.0, 3.4, False)]
    for (a, b, _), loud in zip(words, (0.3, 0.2, 0.15), strict=True):  # each word quieter than the one before
        base[round(a * SR) : round(b * SR)] = (voiced(round(b * SR) - round(a * SR)) * loud)[:, None]
    steps = [ev(1.2 + i, "answer", 0.5) | {"step": i, "list": "l"} for i in range(3)]
    out, recs, _, _ = fam.compose(steps, words, FPS, 9, 0.5, None, base, SR, "soft", -14.0, 11.0, base[:, 0])
    assert len(recs) == 3 and recs[2]["eased_db"] > 0
    assert max(e["M_max"] for e in recs) - min(e["M_max"] for e in recs) <= 1.0  # no more than the small variation
    doc = {"events": recs, "hushes": [], "ref_m": -14.0, "family": "soft"}
    kept, info = fam.check(out, base, SR, doc, words, FPS, base[:, 0])
    assert all(kept.values()), info


def test_the_main_sound_stays_and_stays_the_biggest():
    base = np.zeros((round(6 * SR), 2), np.float32)
    words = [(1.0, 1.9, False), (3.0, 3.9, False)]
    for (a, b, _), loud in zip(words, (0.09, 0.3), strict=True):  # the main one lies under a quiet word
        base[round(a * SR) : round(b * SR)] = (voiced(round(b * SR) - round(a * SR)) * loud)[:, None]
    events = [ev(1.5, "sweep", 1.0), ev(3.5, "sweep", 0.0)]
    out, recs, _, left = fam.compose(events, words, FPS, 9, 0.5, None, base, SR, "soft", -14.0, 11.0, base[:, 0])
    assert not left and recs[0]["eased_db"] > 3  # more than a small one would forgive without following it
    doc = {"events": recs, "hushes": [], "ref_m": -14.0, "family": "soft"}
    kept, info = fam.check(out, base, SR, doc, words, FPS, base[:, 0])
    assert all(kept.values()) and 8 <= info["main_over_small_db"]["sweep"] <= 12, info


def test_the_quiet_is_judged_at_the_level_a_counter_ends_up_with():
    n = round(12 * SR)
    base = np.repeat(voiced(n)[:, None], 2, 1) * np.float32(0.07)
    words = [(7.0, 7.5, False)]
    base[7 * SR : round(7.5 * SR)] = (voiced(SR // 2, 5) * 0.12)[:, None]
    steps = [ev(4.0 + i, "answer", 0.7) | {"step": i, "list": "l"} for i in range(3)] + [
        ev(7.2, "answer", 0.7) | {"step": 3, "list": "l"}
    ]
    out, recs, hushes, _ = fam.compose(steps, words, FPS, 9, 0.5, None, base, SR, "soft", -14.0, 16.0, base[:, 0])
    assert len(recs) == 4 and len({e["weight"] for e in recs}) == 1  # one of them has no quiet: all are small ones
    doc = {"events": recs, "hushes": hushes, "ref_m": -14.0, "family": "soft"}
    kept, info = fam.check(out, base, SR, doc, words, FPS, base[:, 0])
    assert all(kept.values()), info


def test_quiet_sounds_over_loud_music_are_measured_whole():
    """Music as loud as a voice, alike on both sides, and small low sounds: what runs against the music by chance is still
    the sound."""
    music = np.repeat(voiced(round(12 * SR), 8)[:, None], 2, 1) * np.float32(0.17)
    events = [ev(round((1.0 + 0.7 * i) * FPS) / FPS, role, 0.3) for i, role in enumerate(["contact", "answer"] * 7)]
    out, recs, hushes, _ = fam.compose(events, [], FPS, 99, 0.6, None, music, SR, "deep", -14.0, 16.0)
    kept, info = fam.check(out, music, SR, {"events": recs, "hushes": hushes, "ref_m": -14.0, "family": "deep"}, [], FPS)
    assert len(recs) == 14 and all(kept.values()), info
    assert max(abs(e["M_max"] - r["level_lufs"]) for e, r in zip(recs, info["rows"], strict=True)) < 0.2


def test_the_check_hears_whatever_was_added():
    base, out, doc, kept, _ = finished([ev(5.0, "sweep")], bed=0.001)
    assert all(kept.values())
    tone = np.sin(2 * np.pi * 4000 * np.arange(round(0.4 * SR)) / SR) * 0.2
    a = round(4.8 * SR)
    out[a : a + len(tone)] += tone[:, None].astype(np.float32)
    assert not fam.check(out, base, SR, doc, [], FPS)[0]["under_the_voice"]


@pytest.mark.parametrize("rate", [44_100, 48_000])
@pytest.mark.parametrize("fps", [24.0, 25.0, 60.0])
def test_the_smallest_texture_is_on_time_at_every_rate(rate, fps):
    base = (np.random.default_rng(0).standard_normal((8 * rate, 2)) * 1e-4).astype(np.float32)
    for family in fam.FAMILIES:
        out, recs, _, _ = fam.compose(
            [ev(2.0, "grow", 0.0), ev(5.0, "grow", 0.0)], [], fps, 9, 0.5, None, base, rate, family, -14.0, 11.0
        )
        kept, info = fam.check(out, base, rate, {"events": recs, "hushes": [], "ref_m": -14.0, "family": family}, [], fps)
        assert all(kept.values()), (family, info)


def test_the_check_misses_a_sound_that_is_not_there():
    base, _, doc, kept, _ = finished([ev(5.0, "sweep")], bed=0.001)
    assert all(kept.values()) and not fam.check(base, base, SR, doc, [], FPS)[0]["loudness_follows_weight"]


def test_a_sound_after_the_voice_has_ended_and_a_silent_video(ctx_factory):
    base, _, _, _, _ = finished([ev(5.0, "contact", 1.0)], bed=0.05)
    keep = np.zeros(3 * SR, np.float32)
    out, recs, hushes, _ = fam.compose([ev(5.0, "contact", 1.0)], [], FPS, 9, 0.5, None, base, SR, "soft", -14.0, 11.0, keep)
    kept, info = fam.check(out, base, SR, {"events": recs, "hushes": hushes, "ref_m": -14.0}, [], FPS, keep)
    assert all(kept.values()), info
    ctx = _sfx_ctx(ctx_factory, events_at=(5.0,), **{"sound.sfx": "subtle", "sound.sfx_family": "soft"})
    sf.write(str(ctx.w("mix.wav")), np.zeros((40 * SR, 2), np.float32), SR, subtype="FLOAT")
    ctx.w("audio.json").unlink()
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    assert doc["events"] == [] and doc["skipped"][0]["reason"] == "the video is silent there"


def test_the_quiet_takes_the_music_down_and_leaves_the_room():
    n = round(10 * SR)
    rng = np.random.default_rng(2)
    room, music = rng.standard_normal(n) * 0.001, rng.standard_normal((n, 2)) * 0.05
    voice = room.copy()
    voice[SR : 2 * SR] += rng.standard_normal(SR) * 0.6
    base = (music + 0.5 * voice[:, None]).astype(np.float32)
    words = [(1.0, 2.0, True)]
    gain = fam.voice_gain(base, voice, words, SR)
    assert gain == pytest.approx(0.5, abs=0.01)
    assert fam.voice_gain(music, voice, words, SR) is None  # another sound than the voice: nothing is taken apart
    keep = (voice * gain).astype(np.float32)
    sounds, _ = arrange([ev(5.0, "contact", 1.0)], words, end=10.0)
    out, recs, hushes, _ = fam.mix(base, SR, sounds, "soft", -14.0, 11.0, keep)
    a, b = (round(v * SR) for v in recs[0]["quiet"])
    assert np.allclose(
        out[a + 9 : b - 9], keep[a + 9 : b - 9, None] + (base - keep[:, None])[a + 9 : b - 9] / 10 ** (12 / 20), atol=1e-5
    )
    doc = {"events": recs, "hushes": hushes, "ref_m": -14.0}
    kept, info = fam.check(out, base, SR, doc, words, FPS, keep)
    assert all(kept.values()), info
    dead = out.copy()
    dead[a:b] = 0
    assert not fam.check(dead, base, SR, doc, words, FPS, keep)[0]["room_tone_stays"]


def test_nothing_new_sounds_right_after_the_main_message():
    main = (10.0, 12.0)
    sounds, left = arrange([ev(9.8, "sweep", 0.3), ev(12.6, "sweep", 1.0), ev(14.0)], [(10.1, 12.0)], main=main)
    assert [round(e["at"], 1) for e in sounds] == [9.8, 14.0]
    assert sounds[0]["main"] and sounds[0]["weight"] == 1.0  # and it is marked by the loudest sound
    assert "after the main message" in left[0]["reason"]
    # an important change may come 0.6 s after it, any other 1.5 s
    for at, weight, heard in ((12.8, 0.9, True), (13.4, 0.3, False), (13.7, 0.3, True)):
        sounds, _ = arrange([ev(9.8, "sweep"), ev(at, "sweep", weight)], [(10.1, 12.0)], main=main)
        assert (len(sounds) == 2) is heard, at


@pytest.mark.parametrize("role", fam.HITS)
def test_the_check_rejects_a_list_that_repeats_the_first_step(role):
    steps = [ev(1 + i, role, 0.3, step=i, list="items") for i in range(3)]
    base, out, doc, *_ = finished(steps, bed=0, end=4)
    for i in (2, 3):
        out[i * SR - SR // 2 : i * SR + SR // 2] = out[SR // 2 : 3 * SR // 2]
    kept, info = fam.check(out, base, SR, doc, [], FPS)
    assert not kept["steps_rise"] and info["step_errors_semitones"] == [-1, -1]
    for e in doc["events"]:
        e["semis"] = 0
    kept, _ = fam.check(out, base, SR, doc, [], FPS)
    assert not kept["steps_rise"] and not kept["repeats_vary"]


def test_the_check_sees_each_broken_rule():
    base, out, doc, *_ = finished([ev(5.0, "contact", 1.0), ev(9.0, "contact", 0.2), ev(13.0, "contact", 0.2)], bed=0.0005)

    def broken(done, words=(), **changed):
        return fam.check(done, base, SR, doc | changed, list(words), FPS)[1]["broken"]

    assert broken(out) == []
    other, _ = fam.sound("deep", "contact", SR, 0.003, 0.03)
    swapped = base.copy()
    i = round(5.0 * SR)
    swapped[i : i + len(other)] += (other * 0.05)[:, None]
    assert "same_moment_same_sound" in broken(swapped, events=doc["events"][:1])
    late = [e | {"at": e["at"] - 0.1} for e in doc["events"]]
    assert broken(out, events=late) == ["on_their_frame"]
    one = out.copy()
    one[:, 1] = base[:, 1]
    assert "works_in_mono" in broken(one)
    assert "under_the_voice" in broken(out, words=[(4.98, 5.03)])
    flat = [e | {"weight": 0.2} for e in doc["events"]]
    assert "loudness_follows_weight" in broken(out, events=flat)
    assert "quiet_after_main" in broken(out, main=[7.0, 8.6])
    loud = out.copy()
    a, b = (round(v * SR) for v in doc["events"][0]["quiet"])
    loud[a:b] += 0.5
    assert "quiet_before" in broken(loud)
    assert "off_stressed_words" in broken(out, events=[e | {"stressed": [e["span"][0]]} for e in doc["events"]])


@pytest.mark.parametrize("seed", [*range(8), 332, 3001, 3009, 3036, 3012])
def test_whatever_it_makes_of_an_edit_passes_its_own_check(seed):
    """Unlike speech, music, frame rates and moments, through the final limiter. The check stops a video, so it may only
    find what is wrong."""
    r = np.random.default_rng(seed)
    fps, end = float(r.choice([23.976, 25, 29.97, 30, 50, 60])), 15.0
    voice, words, t = np.zeros(round(end * SR), np.float32), [], float(r.uniform(0, 1))
    while t < end - 1.5:
        a, b = round(t, 3), round(t + float(r.uniform(0.04, 0.6)), 3)
        k = slice(round(a * SR), round(b * SR))
        voice[k] += voiced(k.stop - k.start, len(words)) * np.float32(10 ** (r.uniform(-30, -14) / 20))
        words.append((a, b))
        t = b + float(r.uniform(0.3, 2) if r.random() < 0.15 else r.uniform(0, 0.08))
    voice += (r.standard_normal(len(voice)) * 10 ** (r.uniform(-75, -50) / 20)).astype(np.float32)  # the room
    music = np.stack([voiced(len(voice), 91), voiced(len(voice), 92)], 1) * np.float32(10 ** (r.uniform(-60, -15) / 20))
    source = voice * np.float32(10 ** (r.uniform(-3, 9) / 20))
    base = master_limit(source[:, None] + music, SR, -1.5)[0]
    events = [
        ev(round(float(r.uniform(0, end - 0.5)) * fps) / fps, str(r.choice(fam.ROLES)), round(float(r.random()), 2))
        | {"kind": str(r.choice(["graphic", "punchline"])), "ref": f"e{i}", "id": f"e{i}"}
        for i in range(12)
    ]
    f0, step, role = round(float(r.uniform(1, 10)) * fps), int(r.integers(1, 20)), str(r.choice(fam.HITS))
    events += [ev((f0 + i * step) / fps, role, 0.3) | {"ref": f"l{i}", "id": f"l{i}", "step": i, "list": "l"} for i in range(9)]
    main = (5.0, 7.0) if r.random() < 0.6 else None
    marked = [(*w, s) for w, s in zip(words, fam.stressed(words, base, SR), strict=True)]
    gain = fam.voice_gain(base, voice, words, SR)
    keep = source if gain is None else voice * np.float32(gain)
    ref = float(np.percentile(momentary(base, SR), 95))
    cap, gap = [(6, 1.0), (12, 0.6)][seed % 2]
    out, recs, hushes, left = fam.compose(
        events, marked, fps, cap, gap, main, base, SR, list(fam.FAMILIES)[seed % 3], ref, 11.0, keep
    )
    assert len(recs) + len(left) == len(events) and recs  # nothing is lost without a reason
    done = master_limit(out, SR, -1.5)[0]
    kept, info = fam.check(
        done,
        base,
        SR,
        {"events": recs, "hushes": hushes, "main": main, "ref_m": ref, "family": list(fam.FAMILIES)[seed % 3]},
        words,
        fps,
        keep,
    )
    assert all(kept.values()), info


# ------------------------------------------------------------------------------------------------ in a run
def test_without_a_family_nothing_changes(ctx_factory):
    stage = load_stages()["sfx"]

    def run(**over):
        ctx = _sfx_ctx(ctx_factory, events_at=(5.0, 15.0), **({"sound.sfx": "subtle", "sound.sfx_max_per_min": 2} | over))
        assert run_stage(ctx, stage)
        return ctx.w("sfx.json").read_bytes(), sf.read(str(ctx.w("mix_sfx.wav")))[0].tobytes()

    assert run() == run(**{"sound.sfx_family": "off"})
    values = {k: ctx_factory().p(k) for k in stage.reads}
    assert "sound.sfx_family" in values and "sound.sfx_family" not in stage.key_values(ctx_factory(), values)
    assert not {"scenes.json", "type.json"} & {f.name for f in stage.inputs(ctx_factory())}
    ctx = _sfx_ctx(ctx_factory, **{"sound.sfx": "off", "sound.sfx_family": "soft"})
    assert run_stage(ctx, stage)
    assert read_artifact(ctx.w("sfx.json"), "sfx")["mix"] == "work/mix.wav" and not ctx.w("mix_sfx.wav").exists()


def _family_run(ctx_factory, **over):
    values = {
        "sound.sfx": "subtle",
        "sound.sfx_family": "soft",
        "sound.sfx_density": "lively",
        "sound.sfx_on": ["graphics", "jokes", "scenes", "type"],
    }
    ctx = _sfx_ctx(ctx_factory, events_at=(5.0, 10.0, 25.0), **(values | over))
    _talk(ctx)
    scene = {
        "id": "s1",
        "t": 28.0,
        "text": "a b c",
        "f0": 840,
        "f1": 1000,
        "words": 3,
        "scene": {},
        "why": "",
        "worth": 1.0,
        "writer": {},
        "clip": "",
    }
    changes = [{"f": 840, "word": "a", "do": "show", "of": "a"}, {"f": 900, "word": "b", "do": "become", "of": "b"}]
    write_artifact(ctx.w("scenes.json"), "scenes", {"reason": None, "scenes": [scene | {"changes": changes}], "skipped": []})
    assert run_stage(ctx, load_stages()["sfx"])
    return ctx, read_artifact(ctx.w("sfx.json"), "sfx")


def test_a_run_gives_one_family_that_passes_its_checks(ctx_factory):
    from rushes.stages.qa import QARun, sfx_clear_of_speech_gate, sfx_family_gate

    ctx, doc = _family_run(ctx_factory)
    assert {e["kind"] for e in doc["events"]} >= {"graphic", "punchline", "scene"}
    assert all(e["asset"] == f"soft-{e['role']}" for e in doc["events"])
    assert {a["licence"] for a in doc["assets"]} == {"CC0-1.0"} and all(a["licensed"] for a in doc["assets"])
    r = QARun(ctx, {}, ctx.w("master.mp4"), {})
    sfx_family_gate(r)
    sfx_clear_of_speech_gate(r)
    assert r.gates["sfx_family"], r.info["sfx_family"]["broken"]
    assert r.gates["sfx_clear_of_speech"]
    json.dumps(r.info["sfx_family"])


@pytest.mark.parametrize("rate", [SR, 44100, None])
def test_a_family_needs_the_voice_alone_even_without_a_music_dip(ctx_factory, rate):
    from rushes.stages.qa import QARun, sfx_clear_of_speech_gate, sfx_family_gate

    ctx = _sfx_ctx(ctx_factory, events_at=(3.0,), **{"sound.sfx": "energetic", "sound.sfx_family": "soft"})
    voice = voiced(5 * SR) * 0.2
    voice[2 * SR :] *= 0.15
    base = np.repeat((voice + 0.05 * voiced(len(voice), 44))[:, None], 2, 1)
    sf.write(ctx.w("mix.wav"), base, SR, subtype="FLOAT")
    if rate:
        sf.write(ctx.w("voice_bus.wav"), 2 * voice, rate, subtype="FLOAT")
    words = [{"w": "first", "t0": 0.1, "t1": 2.0}, {"w": "second", "t0": 2.9, "t1": 3.4}]
    write_artifact(ctx.w("words.json"), "words", words)
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    if rate != SR:
        assert doc["mix"] == "work/mix.wav" and "voice" in doc["skipped"][0]["reason"]
        return
    assert not doc["hushes"] and doc["voice_gain"] == pytest.approx(0.5, abs=0.01)
    out = sf.read(ctx.w("mix_sfx.wav"), dtype="float32")[0]
    for factor, passes in [(1, True), (2, False)]:
        sf.write(ctx.w("mix_sfx.wav"), base + factor * (out - base), SR, subtype="FLOAT")
        r = QARun(ctx, {}, ctx.w("master.mp4"), {})
        sfx_family_gate(r)
        sfx_clear_of_speech_gate(r)
        assert r.gates["sfx_family"] is passes, r.info
        assert r.gates["sfx_speech_band"] is passes, r.info


@pytest.mark.parametrize("loud", [0.5, 1.0, 2.0])  # the last one is pressed hard against the ceiling
def test_a_run_puts_sounds_under_the_words_and_passes(ctx_factory, loud):
    """Somebody speaks all the time, as in most videos: the moments still get their sound."""
    from rushes.stages.qa import QARun, sfx_clear_of_speech_gate, sfx_family_gate

    over = {"sound.sfx": "subtle", "sound.sfx_family": "soft", "sound.sfx_density": "energetic"}
    ctx = _sfx_ctx(ctx_factory, events_at=(3.0, 8.0, 13.0, 23.0), **over)
    mix = sf.read(str(ctx.w("mix.wav")), dtype="float32")[0]
    words = []
    for i in range(110):  # 0.3 s words 0.06 s apart, every third one loud
        a = 0.36 * i
        words.append({"w": f"w{i}", "t0": round(a, 3), "t1": round(a + 0.3, 3)})
        k = slice(round(a * SR), round((a + 0.3) * SR))
        mix[k] += (voiced(k.stop - k.start, i) * (0.25 if i % 3 == 0 else 0.12))[:, None]
    mix = master_limit(mix * loud, SR, -1.5)[0]  # as the audio step hands it over
    sf.write(str(ctx.w("mix.wav")), mix, SR, subtype="FLOAT")
    sf.write(ctx.w("voice_bus.wav"), mix.mean(1), SR, subtype="FLOAT")
    write_artifact(ctx.w("words.json"), "words", words)
    assert run_stage(ctx, load_stages()["sfx"])
    doc = read_artifact(ctx.w("sfx.json"), "sfx")
    assert len(doc["events"]) >= 3 and all(e["under"] for e in doc["events"])
    r = QARun(ctx, {}, ctx.w("master.mp4"), {})
    sfx_family_gate(r)
    sfx_clear_of_speech_gate(r)
    assert r.gates == {"sfx_family": True, "sfx_clear_of_speech": True, "sfx_speech_band": True}, r.info
    assert r.info["sfx_family"]["in_words_db"] <= -12 and r.info["sfx_family"]["on_stressed_db"] <= -18


def _card_clip(path, fps, frames, start, move):
    """A white card that starts to move at ``start`` and stands ``move`` frames later."""
    import subprocess

    w, h = 320, 180
    raw = np.zeros((frames, h, w, 4), np.uint8)
    for f in range(start, frames):
        u = min(1.0, (f - start) / move)
        y = 20 + round(80 * (1 - u))
        raw[f, y : y + 60, 60:260] = 255
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-"]
    subprocess.run([*cmd, "-c:v", "ffv1", "-pix_fmt", "bgra", str(path)], input=raw.tobytes(), check=True)


@pytest.mark.parametrize("fps", [25, 30, 60])
def test_the_frame_a_movement_arrives_is_measured(tmp_path, fps):
    clip = tmp_path / "card.mkv"
    _card_clip(clip, fps, 2 * fps, 0, 10)
    assert abs(landing.frames(clip, fps) - 10) <= 1
    _card_clip(clip, fps, 2 * fps, 12, 6)
    assert abs(landing.frames(clip, fps, first=11) - 7) <= 1
    assert landing.frames(clip, fps, first=11, room=4) <= 3  # the next change comes first
    assert landing.frames(tmp_path / "gone.mkv", fps) == round(0.12 * fps)
    (tmp_path / "broken.mkv").write_bytes(b"x")
    assert landing.frames(tmp_path / "broken.mkv", fps) == round(0.12 * fps)
    assert landing.arrives(np.zeros((20, 9, 16, 4), np.float32)) == 0  # settled from the start
    slow = np.arange(20)[:, None, None, None] * np.ones((1, 9, 16, 4), np.float32)  # a slow push all the way
    main = np.clip(np.arange(20) - 2, 0, 5)[:, None, None, None] * 30.0
    label = (np.arange(20) >= 14)[:, None, None, None] * 25.0  # written later: not what lands
    assert landing.arrives(slow + main + label) == 7
    for shade in (20.0, 200.0):  # a hard cut, then a detail, on a dark card and on a light one
        card = np.full((20, 90, 160, 4), shade, np.float32)
        card[14:, 40:46, 30:60] = 235
        assert landing.arrives(card) == 0
    card = np.zeros((25, 90, 160, 4), np.float32)
    for f in range(25):  # a large card that is opaque from the first frame and slides in
        card[f, 10 + 2 * max(0, 10 - f) :, 20:140] = 230
    assert landing.arrives(card) == 10


def test_a_picture_that_changes_at_once_has_landed(tmp_path):
    clip = tmp_path / "scene.mkv"
    _card_clip(clip, 30, 60, 12, 1)
    assert landing.frames(clip, 30, first=12) <= 1


def test_a_sweep_arrives_when_the_drawn_card_does(ctx_factory):
    ctx = _sfx_ctx(ctx_factory, events_at=(5.0,), **{"sound.sfx": "subtle", "sound.sfx_family": "soft"})
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    ctx.w("graphics").mkdir()
    clip = ctx.w("graphics/card.mkv")
    _card_clip(clip, 30, 60, 0, 9)
    doc["cues"][0]["clip"] = str(clip)
    write_artifact(ctx.w("graphics.json"), "graphics", doc)
    stage = load_stages()["sfx"]
    assert clip in stage.inputs(ctx)  # another drawing: the sounds are placed again
    assert run_stage(ctx, stage)
    (e,) = read_artifact(ctx.w("sfx.json"), "sfx")["events"]
    assert abs(e["t"] - (5.0 + 9 / 30)) <= 1.5 / 30 and e["key"][2] == 5000  # its name stays that of the card's start
    # a card the render fades in stands when the fade is over
    card = {"id": doc["cues"][0]["id"], "fade": {"in": 0.6, "out": 0.0, "ease": "smooth"}}
    ctx.w("overlays").mkdir(exist_ok=True)
    ctx.w("overlays/graphics.json").write_text(json.dumps({"overlays": [card]}), encoding="utf-8")
    assert run_stage(ctx, stage)
    (e,) = read_artifact(ctx.w("sfx.json"), "sfx")["events"]
    assert abs(e["t"] - (5.0 + 0.8 * 0.6)) <= 1.5 / 30


def test_a_camera_move_is_heard_when_it_is_there():
    def move(**m):
        return fam.zoomed({"f0": 0, "f1": 90, **m}, 30.0)

    assert move(ease="hold") == 0
    assert move(ease="ease-in-out") == 0  # a slow push: its start
    assert move(ease="ease-in-out", f1=20) == 16
    path = [[f, 1 + 0.4 * min(1, f / 12), 0.5, 0.5] for f in range(60)]
    assert move(path=path, ease="linear") == 11


def test_a_scene_of_large_words_is_heard_where_the_picture_changes():
    groups = [{"id": "type:0", "f0": 256, "scene": "s"}, {"id": "type:7", "f0": 313, "scene": "s"}]
    opens, *words = fam.type_events(groups, [{"id": "s", "f0": 245, "f1": 400, "lead": 0}], FPS)
    assert opens["role"] == "sweep" and round(opens["lands"] * FPS) == 245  # at a cut the picture is there at once
    assert [(e["role"], round(e["t"] * FPS)) for e in words] == [("answer", 256), ("answer", 313)]
    glides = fam.type_events(groups, [{"id": "s", "f0": 246, "f1": 400, "lead": 10}], FPS)[0]
    assert glides["lands"] * FPS == pytest.approx(254)


def test_every_sound_is_a_file_for_the_timeline_export(ctx_factory):
    from rushes.nle import _sfx

    ctx, doc = _family_run(ctx_factory)
    clips = _sfx(ctx, FPS, 0, {})
    assert len(clips) == len(doc["events"])
    assert all(c.media and sf.info(c.media).duration > 0.02 for c in clips)


def test_a_larger_card_and_a_new_chapter_matter_more():
    def weight(kind, w, h):
        return fam.graphic({"kind": kind, "box": {"w": w, "h": h}})[1]

    assert weight("stat-card", 0.3, 0.24) < weight("chapter-card", 0.3, 0.24) < weight("end-card", 1, 1) == 1.0
