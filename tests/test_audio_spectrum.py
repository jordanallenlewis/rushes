"""The three speech ratios share one spectrum per measurement, with two distinct HF references."""

import numpy as np
import pytest
import soundfile as sf
from scipy import signal

from rushes import audiolab as lab


def test_one_spectrum_per_measurement(tmp_path, monkeypatch):
    sr = 48000
    t = np.arange(sr) / sr
    x = np.column_stack([np.sin(2 * np.pi * hz * t) for hz in (87, 7200)]).astype(np.float32)
    words = [(0.1, 0.4), (0.6, 0.9)]
    path = tmp_path / "voice.wav"
    sf.write(path, x, sr, subtype="FLOAT")
    sp = lab.speech_samples(x, sr, words)
    expected = {
        "hf_ratio": lab.hf_ratio(sp, sr),
        "lowmid_ratio": lab.band_ratio(sp, sr, *lab.LOWMID),
        "sub150_ratio": lab.band_ratio(sp, sr, None, lab.BOOM_CUT),
    }
    tone = lab.band_ratio(sp, sr, lab.HF_CUT, None, ref_lo=lab.BOOM_CUT)
    assert tone != expected["hf_ratio"]
    bands = lab.band_balance(sp, sr)
    welch = signal.welch
    calls = []

    def counted(samples, *args, **kwargs):
        calls.append(samples.dtype)
        return welch(samples, *args, **kwargs)

    monkeypatch.setattr(signal, "welch", counted)
    monkeypatch.setattr(lab, "r128", lambda path: dict.fromkeys(["I", "LRA", "TP", "M_max"], 0.0))
    measured = lab.measure(path, words)
    assert {key: measured[key] for key in expected} == expected
    assert measured["bands"] == bands
    assert calls == [np.float32, np.float64]
    assert lab.tone_ratios(x, sr, words) == expected | {"hf_ratio": tone}
    assert calls == [np.float32, np.float64, np.float64]


@pytest.mark.parametrize("n", [0, 4095, 48000])
def test_no_ratios_without_speech(n):
    assert lab.tone_ratios(np.zeros(n, np.float32), 48000) == dict.fromkeys(["hf_ratio", "lowmid_ratio", "sub150_ratio"])
