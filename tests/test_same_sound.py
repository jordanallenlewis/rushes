"""Whether the sound after a cut in a recording is still the word before it: a made voice with pitch and vowels, and the
sounds a next shot starts with."""

import numpy as np
import pytest

from rushes.same_sound import goes_on
from rushes.trims import envelope

VOWELS = {"a": (700, 1200, 2600), "e": (500, 1800, 2500), "o": (450, 850, 2400)}
CUT = 1.0


def voice(seconds, rate, hz=120.0, vowel="a", fall=0.0):
    """A sung vowel: a pulse train through three resonances, its pitch falling by ``fall`` Hz over a second."""
    t = np.arange(round(seconds * rate)) / rate
    phase = 2 * np.pi * (hz * t - fall * t * t / 2)
    out = np.zeros(len(t))
    for n in range(1, int(rate / 2.2 / hz)):
        f = n * hz
        out += sum(1 / (1 + ((f - c) / 90) ** 2) for c in VOWELS[vowel]) / n**0.3 * np.sin(n * phase)
    return out / np.sqrt(np.mean(out**2))


def other(kind, seconds, rate):
    rng, n = np.random.default_rng(4), round(seconds * rate)
    t, white = np.arange(n) / rate, rng.standard_normal(n)
    smooth = np.convolve(white, np.ones(max(1, rate // 1500)) / 3, "same")
    x = {
        "hiss": lambda: white,
        "whoosh": lambda: smooth * np.minimum(1, t / 0.05) * np.exp(-(((t - 0.15) / 0.2) ** 2)),
        "applause": lambda: white * (1 + 3 * (rng.random(n // 200 + 1).repeat(200)[:n] > 0.8)),
        "chord": lambda: sum(np.sin(2 * np.pi * f * t) for f in (523, 659, 784)),
        "another voice": lambda: voice(seconds, rate, hz=210, vowel="e"),
    }[kind]()
    return x / np.sqrt(np.mean(x**2))


def take(after, rate, before=CUT, level=0.1):
    """The word up to ``before``, then ``after``; the quiet of the room everywhere."""
    x = 0.0004 * np.random.default_rng(1).standard_normal(round(3 * rate))
    word = level * voice(before - 0.2, rate, fall=20)
    x[round(0.2 * rate) : round(0.2 * rate) + len(word)] += word
    at = round(before * rate)
    x[at : at + len(after)] += after
    return x.astype(np.float32), envelope(x, rate, 0.01)


def asked(x, env, rate, stop, spoken=CUT - 0.02, cut=CUT):
    return goes_on(lambda a, b: (x[int(a * rate) : int(b * rate)], rate), env, spoken, cut, stop)


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
@pytest.mark.parametrize("early", [0.0, 0.03, 0.12], ids=["on the cut", "just before", "well before"])
@pytest.mark.parametrize("db", [-12, 0, 6])
@pytest.mark.parametrize("kind", ["hiss", "whoosh", "applause", "chord", "another voice"])
def test_another_sound_on_the_cut_is_not_the_word(kind, db, early, rate):
    x, env = take(0.1 * 10 ** (db / 20) * other(kind, 0.5, rate), rate, before=CUT - early)
    assert not asked(x, env, rate, CUT + 0.45, spoken=CUT - early - 0.02)


@pytest.mark.parametrize("rate", [16000, 44100, 48000])
@pytest.mark.parametrize("spoken", [CUT - 0.1, CUT, CUT + 0.1])
def test_a_voice_that_runs_on_is_the_word(spoken, rate):
    """Also where it dies away, and where it goes on to another vowel at the same pitch."""
    x, env = take(np.zeros(1), rate, before=1.25)
    assert asked(x, env, rate, 1.25, spoken)
    t = np.arange(round(0.3 * rate)) / rate
    x, env = take(0.1 * voice(0.3, rate, hz=104, fall=20) * np.exp(-t / 0.12), rate)
    assert asked(x, env, rate, 1.28, spoken)
    x, env = take(0.1 * voice(0.25, rate, hz=108, vowel="o"), rate)
    assert asked(x, env, rate, 1.25, spoken)


@pytest.mark.parametrize("stop", [CUT, CUT + 0.03, 3.0])
def test_quiet_and_the_ends_of_the_recording_are_no_word(stop):
    silent = np.zeros(48000, np.float32)
    assert goes_on(lambda a, b: (silent[int(a * 16000) : int(b * 16000)], 16000), np.full(300, -180.0), 0.0, 0.0, stop) in (
        True,
        False,
    )
    x, env = take(np.zeros(1), 16000, before=0.6)
    assert not asked(x, env, 16000, stop, spoken=0.6)


def test_the_words_of_the_sample_take_go_on_and_a_noise_does_not():
    """The sample take's own voice, cut in the middle of the last sound of its sentences, as recorded and with applause."""
    import json
    import subprocess
    from pathlib import Path

    from rushes import edges
    from rushes.word_over_scene import _loud_until

    from .conftest import has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    take, rate = Path(__file__).parents[1] / "examples/sample-take", 16000
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(take / "take.mp4"), "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"],
        capture_output=True,
        check=True,
    )
    y, words = np.frombuffer(raw.stdout, np.float32), json.loads((take / "transcript.json").read_text())["words"]
    env = envelope(y, rate, 0.01)
    floor, kept, noisy = edges.speech_relative_floor(env), [], []
    for w, after in zip(words, words[1:]):
        end = edges.voice_end(env, w["t1"], floor, hi=after["t0"])
        if after["t0"] - w["t1"] < 0.5 or end - w["t0"] < 0.2:  # the cut has to be inside the word
            continue
        cut = end - 0.15
        kept.append(goes_on(lambda a, b: (y[int(a * rate) : int(b * rate)], rate), env, cut - 0.02, cut, end))
        z = y.copy()
        at = round(cut * rate)
        z[at : at + 6400] = 0.1 * other("applause", 0.4, rate)[: len(z[at : at + 6400])]
        level = envelope(z, rate, 0.01)
        stop = _loud_until(level, {"t1": cut - 0.02}, cut, floor, cut + 1)
        noisy.append(goes_on(lambda a, b, z=z: (z[int(a * rate) : int(b * rate)], rate), level, cut - 0.02, cut, stop))
    assert len(kept) >= 8 and sum(noisy) == 0
    assert sum(kept) >= len(kept) / 3, "not sure of every one: those end on the cut"
