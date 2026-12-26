"""The music bed carries on under the end card and closes with a fade, never a stop or a silent card (#269)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes.artifacts import read_artifact, write_artifact
from rushes.audio.dsp import TAIL_FADE_S, close_out
from rushes.stages.qa import END_CARD_BED_DB, end_card_music_check, music_at_end

from .conftest import has_ffmpeg
from .test_audio_chain import SR, _stage_ctx, speechlike

TAIL = 3.0  # s of held last picture after the edit (edl.json tail_pad_s), the end card's room


def _rms_db(y: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(np.asarray(y, np.float64) ** 2) + 1e-20))


def _bed_file(tmp_path):
    """A plain music-like bed (two tones and a little noise), 4 s: shorter than the edit, so it loops."""
    t = np.arange(4 * SR) / SR
    rng = np.random.default_rng(3)
    y = 0.2 * np.sin(2 * np.pi * 220 * t) + 0.1 * np.sin(2 * np.pi * 330 * t) + 0.02 * rng.standard_normal(len(t))
    p = tmp_path / "bed.wav"
    sf.write(p, np.stack([y, y], 1).astype(np.float32), SR, subtype="FLOAT")
    return p


def _with_tail(ctx, tail: float = TAIL) -> None:
    edl = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", edl | {"tail_pad_s": tail, "end_card_at": edl["runtime"] + 0.7})


def _run_audio(ctx) -> dict:
    from rushes.pipeline import load_stages, run_stage

    assert run_stage(ctx, load_stages()["audio"])
    return read_artifact(ctx.w("audio.json"), "audio")


def _tail_levels(ctx, dur: float) -> tuple[int, float, float, float]:
    """The mix's length in samples, its level over the last speech, over the first second of the tail and over its
    last 50 ms."""
    m, _ = sf.read(ctx.w("mix.wav"), dtype="float32", always_2d=True)
    m = m.mean(1)
    tail = m[round((dur + 0.2) * SR) : round((dur + 1.0) * SR)]
    return len(m), _rms_db(m[: round(dur * SR)]), _rms_db(tail), _rms_db(m[-round(0.05 * SR) :])


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("chain", ["voice", "simple"])
def test_the_music_bed_runs_on_under_the_held_tail_and_fades_out(ctx_factory, tmp_path, chain):
    """With a music bed and a held tail (the end card's room), the mix covers the tail: the bed plays under the card
    and fades to silence at the master's end. Before #269 the mix stopped with the edit and the card was silent."""
    x, words = speechlike(12.0, seed=2, room_db=-75.0, level=0.1)
    bed = _bed_file(tmp_path)
    Path(f"{bed}.json").write_text('{"generated": true, "capability": "music"}')
    ctx = _stage_ctx(ctx_factory, x, words, **{"audio.chain": chain, "audio.music": str(bed)})
    _with_tail(ctx)
    rep = _run_audio(ctx)
    n, speech, tail, last = _tail_levels(ctx, 12.0)
    assert abs(n - round((12.0 + TAIL) * SR)) <= SR // 30  # the edit plus the held tail, within a frame
    assert tail > speech - 30.0  # the bed is there under the card, not room air
    assert last < tail - 30.0  # and it faded out, not stopped
    assert rep["tail"] == {"s": TAIL, "music": True}
    noted = rep["bed_made"] if chain == "simple" else next(a["made"] for a in rep["sound"]["assets"] if a["kind"] == "music")
    assert noted == "music"  # it was generated: the upload details ask about it (#1063)
    v, _ = sf.read(ctx.w("voice_bus.wav") if chain == "voice" else ctx.w("voice_clean.wav"), dtype="float32")
    assert len(v) == len(x)  # the voice's own bus stays the edit's length (its gates measure the speech only)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_without_a_bed_the_mix_ends_with_the_edit(ctx_factory):
    """No music, no ambience: the mix is the edit's length as before; the render fills the hold with room air."""
    x, words = speechlike(12.0, seed=2, room_db=-75.0, level=0.1)
    ctx = _stage_ctx(ctx_factory, x, words, **{"audio.chain": "voice"})
    _with_tail(ctx)
    rep = _run_audio(ctx)
    m, _ = sf.read(ctx.w("mix.wav"), dtype="float32")
    assert len(m) == len(x) and "tail" not in rep


def test_soundscape_beds_are_made_over_the_held_tail(tmp_path):
    """The soundscape's beds (``beds_fn``) get the voice bus padded by the tail, so they are made to the master's end."""
    from rushes.audio.chain import finish

    x, words = speechlike(6.0, seed=7, room_db=-75.0, level=0.1)
    sf.write(tmp_path / "voice.wav", x, SR, subtype="FLOAT")
    seen = []

    def beds_fn(vbus, sr, w):  # noqa: ANN001
        seen.append(len(vbus))
        return [np.full((len(vbus), 2), 0.01, np.float32)], {}

    finish(tmp_path / "voice.wav", words, {"tail_s": 2.0}, tmp_path, beds_fn=beds_fn)
    assert seen == [len(x) + 2 * SR]
    assert len(sf.read(tmp_path / "mix.wav")[0]) == len(x) + 2 * SR
    assert len(sf.read(tmp_path / "voice_bus.wav")[0]) == len(x)


def test_close_out_fades_after_the_last_word_to_silence():
    bed = np.ones((10 * SR, 2), np.float32)
    t0, t1 = close_out(bed, SR, [(1.0, 8.5)])
    assert (t0, t1) == (8.5, 10.0)  # a short tail: the fade starts at the last word's end, never over it
    assert bed[round(8.49 * SR)].min() == 1.0 and bed[-1].max() < 1e-5
    bed = np.ones(20 * SR, np.float32)
    t0, _ = close_out(bed, SR, [(1.0, 5.0)])
    assert t0 == 20.0 - TAIL_FADE_S and bed[round(16.9 * SR)] == 1.0


def _env(card_db: float, close_db: float, hop: float = 0.01) -> tuple[np.ndarray, tuple[float, float], list]:
    """A master's envelope: speech at -20 dBFS to 10 s, the card 10.7-13.7 s at ``card_db``, its last 50 ms at
    ``close_db``."""
    env = np.full(round(13.7 / hop), -70.0)
    env[: round(10.0 / hop)] = -20.0
    env[round(10.7 / hop) :] = card_db
    env[-5:] = close_db
    return env, (10.7, 13.7), [(0.5, 3.0), (3.5, 10.0)]


def test_the_gate_passes_a_bed_under_the_card_that_fades_out():
    ok, info = end_card_music_check(*_env(-38.0, -75.0))
    assert ok and not info["silent"] and not info["abrupt"]


def test_the_gate_fails_a_silent_end_card():
    env, card, words = _env(-60.0, -75.0)  # room air only: the music stopped with the speech
    ok, info = end_card_music_check(env, card, words)
    assert not ok and info["silent"] and info["card_dbfs"] < info["speech_dbfs"] - END_CARD_BED_DB


def test_the_gate_fails_a_bed_that_stops_abruptly():
    ok, info = end_card_music_check(*_env(-38.0, -38.0))
    assert not ok and info["abrupt"]


def test_the_gate_applies_only_when_the_music_plays_at_the_end():
    outro_none = {"sound": {"decisions": [
        {"kind": "music", "t1": 20.0, "chosen": "pack-calm"},
        {"kind": "music", "t1": 60.0, "chosen": None},
    ]}}  # fmt: skip
    assert not music_at_end(outro_none)
    assert music_at_end({"sound": {"decisions": [{"kind": "music", "t1": 60.0, "chosen": "pack-calm"}]}})
    assert music_at_end({"steps": ["music bed bed.wav, ducked"]})
    assert not music_at_end({"tail": {"s": 3.0, "music": False}, "steps": ["music bed x"]})
    assert not music_at_end({})


def test_the_render_takes_the_hold_from_a_mix_that_covers_it(tmp_path):
    from rushes.stages.render import mix_covers_tail

    p = tmp_path / "mix.wav"
    sf.write(p, np.zeros((round(13.0 * SR), 2), np.float32), SR)
    assert mix_covers_tail(p, 30.0, 300, 90)  # 10 s edit + 3 s hold
    sf.write(p, np.zeros((round(10.0 * SR), 2), np.float32), SR)
    assert not mix_covers_tail(p, 30.0, 300, 90)
