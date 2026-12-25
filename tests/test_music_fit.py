"""Music that falls silent is made good before it is used (#1080), and one's own track starts where it is asked to, or so
that its own ending closes the video (#1089)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import generate, nle
from rushes.artifacts import read_artifact, write_artifact
from rushes.audio import bedfit
from rushes.stages.audio import _key_values
from rushes.stages.qa import music_gaps

from .conftest import has_ffmpeg
from .test_audio_chain import SR, _stage_ctx, speechlike
from .test_end_card_music import _run_audio

BEAT = 0.5  # s: 120 bpm


def tune(dur: float, silent: list[tuple[float, float]] = (), last: float | None = None) -> np.ndarray:
    """A drum on every beat (a lower one on each bar) over a chord. ``last``: a loud last hit there, which rings out."""
    n = round(dur * SR)
    t = np.arange(n) / SR
    y = 0.08 * (np.sin(2 * np.pi * 220 * t) + np.sin(2 * np.pi * 277.2 * t))
    d = np.arange(round(0.2 * SR)) / SR
    for k in range(int(dur / BEAT)):
        i = round(k * BEAT * SR)
        hit = (0.6 if k % 4 == 0 else 0.35) * np.sin(2 * np.pi * (60 if k % 4 == 0 else 180) * d) * np.exp(-d * 25)
        y[i : i + len(d)] += hit[: n - i]
    if last is not None:
        i = round(last * SR)
        y[i - round(0.4 * SR) : i] *= 0.1
        ring = np.arange(n - i) / SR
        y[i:] = (0.7 * np.sin(2 * np.pi * 110 * ring) + 0.3 * np.sin(2 * np.pi * 220 * ring)) * np.exp(-ring * 1.2)
    for a, b in silent:
        y[round(a * SR) : round(b * SR)] *= 1e-4
    return np.stack([y, y], 1).astype(np.float32)


def level(y: np.ndarray, a: float, b: float) -> float:
    return float(10 * np.log10(np.mean(y[round(a * SR) : round(b * SR)].astype(np.float64) ** 2) + 1e-20))


HOLED = [(40.0, 65.0), (100.0, 120.0)]


def test_a_bed_with_a_hole_and_a_silent_end_has_music_in_every_window():
    y = tune(120.0, HOLED)
    q = bedfit.quiet(y, SR, generated=True)
    assert q.end == pytest.approx(100.0, abs=0.4) and len(q.holes) == 1
    laid, facts = bedfit.fit(y, SR, 150.0, generated=True)
    assert len(laid) == round(150 * SR) and facts["silent"] == []
    loud = level(y, 5, 35)
    assert all(level(laid, t, t + 5) > loud - 3 for t in range(0, 150, 5))
    assert facts["repeats_at"] and len(facts["steps"]) == 3
    # the drum goes on in time over every join, and no join clicks
    env = np.abs(laid[:, 0])
    on = [round((k * BEAT + 0.002) * SR) for k in range(int(150 / BEAT) - 1)]
    assert np.mean([env[i : i + 480].max() > 0.2 for i in on]) > 0.97
    assert np.abs(np.diff(laid[:, 0])).max() <= np.abs(np.diff(y[:, 0])).max() * 1.05


def test_a_good_file_is_played_as_it_is():
    laid, facts = bedfit.fit(tune(40.0), SR, 30.0)
    assert laid is None and facts["steps"] == [] and facts["silent"] == [] and facts["start_s"] == 0
    laid, facts = bedfit.fit(tune(8.0), SR, 30.0, start=3.0)  # a loop of one's own
    assert laid is None and facts["start_s"] == 3.0 and facts["end_s"] is None


def test_a_soft_passage_somebody_wrote_is_not_a_hole():
    y = tune(60.0)
    y[20 * SR : 30 * SR] *= 10 ** (-30 / 20)
    assert bedfit.quiet(y, SR).holes == [] and bedfit.quiet(y, SR, generated=True).holes


def test_silence_alone_is_never_a_bed():
    laid, facts = bedfit.fit(np.zeros((30 * SR, 2), np.float32), SR, 20.0, generated=True)
    assert laid is None and facts["unusable"] == "it is silent"
    assert "less than" in bedfit.fit(tune(30.0, [(6.0, 30.0)]), SR, 20.0, generated=True)[1]["unusable"]


def test_the_last_hit_falls_just_before_the_last_sentence_and_the_music_starts_on_a_beat():
    y = tune(64.0, [(62.5, 64.0)], last=58.0)
    assert bedfit.last_hit(y, SR, bedfit.quiet(y, SR)) == pytest.approx(58.0, abs=0.02)
    laid, facts = bedfit.fit(y, SR, 30.0, ending_at=26.3)
    e = facts["ending"]
    assert e["of"] == "last hit" and 26.3 - BEAT - 0.05 <= e["film_s"] <= 26.35
    assert facts["start_s"] % BEAT == pytest.approx(0, abs=0.03) or facts["start_s"] % BEAT == pytest.approx(BEAT, abs=0.03)
    k = round(e["film_s"] * SR)  # and it is there in the sound
    assert level(laid, e["film_s"], e["film_s"] + 0.2) > level(laid, e["film_s"] - 0.3, e["film_s"] - 0.05) + 12
    assert len(laid) == 30 * SR and np.abs(laid[k : k + SR]).max() > 0.5


def test_music_too_short_for_its_ending_says_so_and_fades():
    laid, facts = bedfit.fit(tune(20.0, last=17.0), SR, 40.0, ending_at=36.0)
    assert laid is None and "19.0 s too short" in facts["ending"]["skipped"]


def test_music_without_a_last_hit_ends_with_the_video():
    y = tune(50.0) * 0 + 0.2 * np.sin(2 * np.pi * 220 * np.arange(50 * SR) / SR)[:, None].astype(np.float32)
    y[40 * SR :] *= np.linspace(1, 0, 10 * SR)[:, None] ** 2
    laid, facts = bedfit.fit(y, SR, 20.0, ending_at=15.0)
    assert facts["ending"]["of"] == "end" and facts["ending"]["film_s"] == pytest.approx(20.0, abs=0.1) and len(laid) == 20 * SR


def test_qa_names_music_that_disappears_but_not_what_was_planned():
    bed = {"music_bed": {"silent": [[90.0, 100.0], [100.2, 120.0]]}}
    assert music_gaps(bed) == [[90.0, 120.0]]
    assert music_gaps({"music_bed": {"silent": [], "over_s": 50.0}, "stages": {"music_silent": [[50.0, 60.0]]}}) == []
    none = {"kind": "music", "chosen": None, "t0": 20.0, "t1": 80.0}
    assert music_gaps({"sound": {"decisions": [none]}, "stages": {"music_silent": [[20.0, 80.0]]}}) == []
    assert music_gaps({"stages": {"music_silent": [[20.0, 80.0]]}}) == [[20.0, 80.0]]


def test_only_a_run_with_such_a_bed_gets_another_key():
    plain = {"audio.music": "", "audio.music_generate": "", "audio.music_start_s": -1.0, "audio.music_end": "fade"}
    assert _key_values(plain) == {"audio.music": ""}
    assert _key_values(plain | {"audio.music": "a.wav"}) == {"audio.music": "a.wav", "music bed": "measured"}
    assert _key_values(plain | {"audio.music": "a.wav", "audio.music_start_s": 0.0})["audio.music_start_s"] == 0.0


def test_the_model_is_offered_a_place_in_the_track_only_when_there_is_one():
    from rushes.feedback import model_keys

    keys = {"audio.music_start_s", "audio.music_end"}
    assert not keys & set(model_keys({})) and keys <= set(model_keys({"audio.music": "a.wav"}))


def test_an_editor_gets_the_track_from_where_it_starts(tmp_path):
    clips = nle._looped("a", _bed(tmp_path, "a.wav", tune(10.0)), 5, 600, 30.0, {}, 4.0)
    assert [(c.start, c.frames, c.src_in) for c in clips] == [(5, 180, 120), (185, 300, 0), (485, 120, 0)]


def _bed(tmp_path, name, y):
    p = tmp_path / name
    sf.write(p, y, SR, subtype="FLOAT")
    return p


def _made(monkeypatch, files):
    asked = []

    def music(style, seconds, *, ctx, seed):
        asked.append(seed)
        return SimpleNamespace(path=files[min(seed, len(files) - 1)], notices=[], provider="test", model="m", prompt=style)

    monkeypatch.setattr(generate, "music", music)
    return asked


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("chain", ["voice", "simple"])
def test_a_generated_bed_that_falls_silent_is_made_again_then_repaired(ctx_factory, tmp_path, monkeypatch, chain):
    x, words = speechlike(24.0, seed=2, room_db=-75.0, level=0.1)
    values = {"audio.chain": chain, "audio.music_generate": "calm", "audio.music_generate_s": 30.0}
    bad = _bed(tmp_path, "bad.wav", tune(30.0, [(8.0, 18.0), (26.0, 30.0)]))
    worse = _bed(tmp_path, "worse.wav", tune(30.0, [(8.0, 20.0)]))
    good = _bed(tmp_path, "good.wav", tune(30.0))

    asked = _made(monkeypatch, [bad, good])
    rep = _run_audio(_stage_ctx(ctx_factory, x, words, **values))
    assert asked == [0, 1] and rep["generated_music"]["seed"] == 1 and rep["music_bed"]["steps"] == []
    assert [t["silent_s"] > 0 for t in rep["generated_music"]["tries"]] == [True, False]

    asked = _made(monkeypatch, [worse, bad, worse])
    ctx = _stage_ctx(ctx_factory, x, words, **values)
    rep = _run_audio(ctx)
    assert asked == [0, 1, 2] and rep["generated_music"]["seed"] == 1
    assert rep["music_bed"]["file"] == "bad.wav" and rep["music_bed"]["silent"] == [] and rep["music_bed"]["cut"]
    assert any("cut out" in s for s in rep["steps"]) and not any("music_bed.wav" in str(s) for s in rep["steps"])
    assert music_gaps(rep) == []
    bed, _ = sf.read(ctx.w("music_bed.wav"), always_2d=True)
    assert min(level(bed, t, t + 5) for t in range(0, 20, 5)) > -30


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_profile_puts_the_ending_on_the_last_sentence(ctx_factory, tmp_path):
    x, words = speechlike(24.0, seed=2, room_db=-75.0, level=0.1)
    mine = _bed(tmp_path, "mine.wav", tune(64.0, last=58.0))
    ctx = _stage_ctx(
        ctx_factory, x, words, **{"audio.chain": "voice", "audio.music": str(mine), "audio.music_end": "last_sentence"}
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    sid = edl["pieces"][0]["sids"][0]
    at = [w[0] for w in words if w[0] > 15][0]
    row = {"id": sid, "text": "The end.", "t0": at, "t1": words[-1][1], "w0": 0, "w1": len(words) - 1}
    write_artifact(ctx.w("sentences.json"), "sentences", [row])
    rep = _run_audio(ctx)
    e = rep["music_bed"]["ending"]
    assert e["asked_s"] == pytest.approx(at, abs=0.01) and at - BEAT - 0.05 <= e["film_s"] <= at + 0.05
    assert rep["stages"]["music"]["file"] == "mine.wav"

    ctx = _stage_ctx(ctx_factory, x, words, **{"audio.chain": "voice", "audio.music": str(mine), "audio.music_start_s": 7.5})
    rep = _run_audio(ctx)
    assert rep["music_bed"]["start_s"] == 7.5 == rep["stages"]["music"]["start_s"] and not ctx.w("music_bed.wav").exists()

    ctx = _stage_ctx(ctx_factory, x, words, **{"audio.chain": "voice", "audio.music": str(mine), "audio.music_start_s": -1.0})
    assert _run_audio(ctx)["stages"]["music"].get("start_s", 0.0) == 0.0  # not set: from its beginning
