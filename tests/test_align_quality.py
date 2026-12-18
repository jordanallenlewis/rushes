"""Alignment quality on synthetic log-probabilities: word-separator frames, a restart across a chunk end, an
unalignable stretch inside a chunk, the recogniser-time fallback and the ``align_coverage`` qa gate."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from rushes import align

FS = 0.02


def emissions(T: int, spikes: dict[int, tuple[int, float]], seps: tuple[int, ...] = ()) -> np.ndarray:
    """Log-probs: blank everywhere; ``spikes`` {frame: (token, blank score)} a letter there (the lower the blank score
    the surer the letter); ``seps`` frames where the model is sure of the word separator ``|`` (blank far below, as on the NASA take)."""
    lg = np.full((T, len(align.VOCAB)), -8.0)
    lg[:, align.BLANK] = 0.0
    for f in seps:
        lg[f, :] = -10.0
        lg[f, align._IDX["|"]] = 0.0
        lg[f, align.BLANK] = -15.0
    for f, (tok, blank) in spikes.items():
        lg[f, :] = -8.0
        lg[f, tok] = 0.0
        lg[f, align.BLANK] = blank
    return align.log_softmax(lg)


def plant(words_at: list[tuple[str, float]], blank: float = -8.0, step: int = 2) -> dict[int, tuple[int, float]]:
    spikes = {}
    for w, t in words_at:
        f = round(t / FS)
        for k, tok in enumerate(align.tokens_of(w)):
            spikes[f + step * k] = (tok, blank)
    return spikes


def test_separator_frames_do_not_pull_a_fillers_letters_and_squeeze_it():
    """NASA 24.98 s: the model is sure of ``|`` (blank at -15) right after "changes"; the trellis only let a blank
    stay on a frame, so "uh" and the T of "that" sat on those three frames and the filler got 40 ms against a 680 ms
    "that". A separator is no letter: the filler's gap now reaches the real start of "that"."""
    spikes = plant([("changes", 0.4)])
    spikes |= {60: (align._IDX["A"], -8.0), 64: (align._IDX["E"], -8.0)}  # the "uh" as the model hears it
    spikes |= plant([("that", 1.6)], blank=-4.0)  # "that" is sure, but its blank is not as far below as a separator's
    lp = emissions(120, spikes, seps=(34, 35, 36))
    asr = [{"w": "changes", "t0": 0.4, "t1": 0.76}, {"w": "uh,", "t0": 0.72, "t1": 1.5}, {"w": "that", "t0": 1.5, "t1": 1.66}]
    out, n = align.align_words(np.zeros(16000 * 3, dtype=np.float32), asr, lambda x: lp)
    assert n == 3
    assert out[2]["t0"] == pytest.approx(1.6, abs=0.021)
    assert out[2]["t1"] - out[2]["t0"] < 0.2
    assert out[1]["t0"] >= 1.0  # the filler's letters sit on its own sound, not on the separator after "changes"
    assert out[1]["gap_t1"] - out[1]["gap_t0"] >= 0.6


def restart_take():
    """Chunk 1 (forced: monkeypatched) ends on "we are seeing the impacts", said softly; right after it the speaker
    restarts louder: "of those we're seeing those impacts in heat waves". The window of chunk 1 reaches 2.5 s into the
    restart."""
    lead = [(["one", "two", "three", "four"][k % 4], 1.0 + 0.6 * k) for k in range(30)]  # 1.0 .. 18.4 s
    first = [("and", 19.4), ("we", 20.0), ("are", 20.3), ("seeing", 20.6), ("the", 21.0), ("impacts", 21.3)]
    restart = [("of", 22.0), ("those", 22.3), ("we're", 22.8), ("seeing", 23.2), ("those", 23.6), ("impacts", 24.0)]
    tail = [("in", 24.8), ("heat", 25.1), ("waves", 25.5)] + [
        (["five", "six", "seven"][k % 3], 26.2 + 0.6 * k) for k in range(12)
    ]
    truth = lead + first + restart + tail
    spikes = plant(lead) | plant(first, blank=-0.6) | plant(restart) | plant(tail)
    lp = emissions(round(36 / FS), spikes)
    asr = [{"w": w, "t0": t + 0.1, "t1": t + 0.3} for w, t in truth]
    return truth, asr, lp, len(lead) + len(first)


def test_a_restart_just_after_a_chunk_end_does_not_steal_its_last_words(monkeypatch):
    """NASA 42-47 s: a chunk's last words have no right context, so the Viterbi put "we are seeing the impacts" on the
    restart after it; the next chunk had to start after that, failed, and the rest of the take was spread evenly.
    The chunk's tail is now aligned again with the next chunk's words: every word lands on its own audio."""
    truth, asr, lp, cut = restart_take()
    monkeypatch.setattr(align, "_chunks", lambda words: [(0, cut), (cut, len(words))])
    out, n = align.align_words(np.zeros(16000 * 36, dtype=np.float32), asr, lambda x: lp)
    assert n == len(truth)
    assert max(abs(w["t0"] - t) for w, (_, t) in zip(out, truth)) <= 0.021


def test_an_unalignable_stretch_does_not_lose_the_rest_of_its_chunk(monkeypatch):
    """A third of one long chunk is something the transcript does not hold (the chunk fails its score). The chunk is
    split and the halves tried again: the words around the bad stretch align; the bad words keep recogniser times."""
    words = ["one", "two", "three", "four", "five", "six"]
    truth = [(words[k % 6], 1.0 + 0.7 * k) for k in range(30)]
    bad = set(range(10, 20))
    spikes = plant([("zebra" if k in bad else w, t) for k, (w, t) in enumerate(truth)])
    lp = emissions(round(24 / FS), spikes)
    asr = [{"w": w, "t0": t + 0.1, "t1": t + 0.4} for w, t in truth]
    monkeypatch.setattr(align, "_chunks", lambda ws: [(0, len(ws))])
    out, _n = align.align_words(np.zeros(16000 * 24, dtype=np.float32), asr, lambda x: lp)
    good = [k for k in range(30) if all(abs(k - j) > 2 for j in bad)]
    assert all(out[k]["aligned"] for k in good)
    assert not any(out[k]["aligned"] for k in range(12, 18))
    assert all(out[k]["t0"] == pytest.approx(asr[k]["t0"]) for k in range(12, 18))
    assert all(x["t1"] <= y["t0"] + 1e-9 for x, y in zip(out, out[1:]))


def _run(asr: list[tuple[float, float]], before: tuple[float, float], after: tuple[float, float]):
    out = [{"w": "go", "t0": before[0], "t1": before[1], "asr_t0": before[0], "asr_t1": before[1], "aligned": True}]
    out += [{"w": "word", "t0": a, "t1": b, "asr_t0": a, "asr_t1": b, "aligned": False} for a, b in asr]
    out += [{"w": "now", "t0": after[0], "t1": after[1], "asr_t0": after[0], "asr_t1": after[1], "aligned": True}]
    done = [True] + [False] * len(asr) + [True]
    align._place_unaligned(out, done)
    return out[1:-1]


def test_an_unaligned_run_pushed_by_its_neighbour_keeps_recogniser_durations_not_an_even_spread():
    """The aligned word before the run ends after the run's recogniser times (it ran late): clamped, every word of
    the run collapsed and the run was spread evenly to the next aligned word. Now the run keeps its recogniser
    durations and gaps, pushed just past the late word."""
    asr = [(1.0, 1.2), (1.2, 1.5), (1.5, 1.7), (1.7, 2.4), (2.4, 3.0)]
    run = _run(asr, (0.2, 2.0), (6.0, 6.3))
    assert [round(w["t1"] - w["t0"], 3) for w in run] == [0.2, 0.3, 0.2, 0.7, 0.6]
    assert run[0]["t0"] == pytest.approx(2.0)
    assert all(w["placed"] == "shifted" for w in run)


def test_an_unaligned_run_in_its_room_keeps_its_recogniser_times():
    run = _run([(1.0, 1.2), (1.3, 1.6)], (0.2, 0.8), (2.0, 2.3))
    assert [(w["t0"], w["t1"]) for w in run] == [(1.0, 1.2), (1.3, 1.6)]
    assert all(w["placed"] == "asr" for w in run)


def test_an_unaligned_run_with_too_little_room_is_scaled_in_proportion():
    run = _run([(1.0, 1.4), (1.4, 2.2)], (0.2, 1.0), (1.6, 1.9))  # 1.2 s of words, 0.6 s of room
    assert run[0]["t0"] == pytest.approx(1.0) and run[1]["t1"] == pytest.approx(1.6)
    assert run[1]["t1"] - run[1]["t0"] == pytest.approx(2 * (run[0]["t1"] - run[0]["t0"]))
    assert all(w["placed"] == "shifted" for w in run)


def test_quality_counts_coverage_and_even_spread_seconds():
    aligned = [{"w": "go", "t0": 0.0, "t1": 0.5, "aligned": True}] * 8
    q = align.quality(aligned + [{"w": "x", "t0": 1.0, "t1": 1.5, "aligned": False, "placed": "asr"}] * 2)
    assert q["coverage"] == pytest.approx(0.8) and q["spread_s"] == 0.0 and q["unaligned_s"] == pytest.approx(1.0)
    # a words.json written before ``placed`` existed: a run of 3+ unaligned words of one length is an even spread
    legacy = aligned + [{"w": "x", "t0": 2.0 + 0.4 * k, "t1": 2.4 + 0.4 * k, "aligned": False} for k in range(5)]
    assert align.quality(legacy)["spread_s"] == pytest.approx(2.0)
    varied = aligned + [{"w": "x", "t0": 2.0 + 0.4 * k, "t1": 2.1 + 0.45 * k, "aligned": False} for k in range(5)]
    assert align.quality(varied)["spread_s"] == 0.0


def _qa_run(ctx_factory, words: list[dict], timing: str = "aligned", **Q):
    from rushes.artifacts import write_artifact
    from rushes.stages import qa

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "faster-whisper", "timing": timing})
    r = qa.QARun(ctx=ctx, Q=Q, master=Path("unused.mp4"), probe={})
    qa.align_family(r)
    return r


def _words(n_aligned: int, n_spread: int = 0, n_asr: int = 0) -> list[dict]:
    out = [{"w": "go", "t0": 0.5 * k, "t1": 0.5 * k + 0.3, "aligned": True} for k in range(n_aligned)]
    t = 0.5 * n_aligned
    out += [{"w": "x", "t0": t + 0.4 * k, "t1": t + 0.4 * k + 0.4, "aligned": False, "placed": "spread"} for k in range(n_spread)]
    t += 0.4 * n_spread
    out += [{"w": "y", "t0": t + 0.5 * k, "t1": t + 0.5 * k + 0.2, "aligned": False, "placed": "asr"} for k in range(n_asr)]
    return [dict(w, i=i) for i, w in enumerate(out)]


def test_align_coverage_gate(ctx_factory):
    r = _qa_run(ctx_factory, _words(95, n_asr=5))
    assert r.gates["align_coverage"] is True and r.info["alignment"]["coverage"] == pytest.approx(0.95)
    r = _qa_run(ctx_factory, _words(70, n_asr=30))  # low coverage on recogniser times: a warning
    assert r.gates["align_coverage"] is False and "align_coverage" in r.warn_only
    r = _qa_run(ctx_factory, _words(90, n_spread=10))  # 4 s spread evenly: a failure
    assert r.gates["align_coverage"] is False and "align_coverage" not in r.warn_only
    r = _qa_run(ctx_factory, _words(90, n_spread=10), max_align_spread=5.0, min_align_coverage=0.5)
    assert r.gates["align_coverage"] is True
    assert "align_coverage" not in _qa_run(ctx_factory, _words(10, n_spread=10), timing="asr").gates


def test_align_coverage_fails_the_reviewed_nasa_words():
    """The reviewed render's words.json shape: 107 of 151 aligned, the last 42 words spread 0.376 s apart."""
    words = [{"w": "go", "t0": 0.3 * k, "t1": 0.3 * k + 0.2, "aligned": True} for k in range(107)]
    step = (62.32 - 46.52) / 42
    words += [{"w": "x", "t0": 46.52 + step * k, "t1": 46.52 + step * (k + 1), "aligned": False} for k in range(42)]
    q = align.quality(words)
    assert q["coverage"] < 0.75 and q["spread_s"] > 15
