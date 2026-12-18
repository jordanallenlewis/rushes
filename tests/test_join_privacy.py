"""INV-44 for audio joins: a crossfade handle never reads a prohibited interval (a scan-dropped sentence or a
redaction span). Ordinary gaps keep the 10 ms equal-power crossfade."""

from __future__ import annotations

import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.stages.audio import splice_pcm

SR = 48000


def _planted(n: int, gap: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """Quiet room noise, and the same with a loud signal planted in ``gap`` (what must never reach the output)."""
    x = (np.random.default_rng(1).standard_normal(n) * 1e-3).astype(np.float32)
    p = x.copy()
    a, b = round(gap[0] * SR), round(gap[1] * SR)
    p[a:b] = 0.999 * np.sin(2 * np.pi * 1000 * np.arange(b - a) / SR)
    return x, p


PIECES = [{"src0": 0.0, "src1": 1.0}, {"src0": 2.0, "src1": 3.0}]


def test_the_default_crossfade_reads_480_samples_of_an_ordinary_gap():
    """The counterexample: the 10 ms crossfade reads 240 samples past each side of the join."""
    x, p = _planted(3 * SR, (1.0, 2.0))
    leak = splice_pcm(p, SR, PIECES) - splice_pcm(x, SR, PIECES)
    assert np.count_nonzero(leak) == 480 and np.abs(leak).max() > 0.5


def test_a_prohibited_gap_gives_zero_samples_to_the_join():
    x, p = _planted(3 * SR, (1.0, 2.0))
    leak = splice_pcm(p, SR, PIECES, prohibited=[(1.0, 2.0)]) - splice_pcm(x, SR, PIECES, prohibited=[(1.0, 2.0)])
    assert np.count_nonzero(leak) == 0


def test_an_ordinary_gap_is_unchanged_when_another_span_is_prohibited():
    x, _ = _planted(3 * SR, (1.0, 2.0))
    assert np.array_equal(splice_pcm(x, SR, PIECES), splice_pcm(x, SR, PIECES, prohibited=[(2.5, 2.6)]))


def test_the_fallback_is_an_in_piece_fade_not_a_butt_splice():
    x = np.full(3 * SR, 0.5, np.float32)
    y = splice_pcm(x, SR, PIECES, prohibited=[(1.0, 2.0)])
    j = SR  # the join in the output
    assert abs(y[j - 1]) < 0.01 and abs(y[j]) < 0.01 and y[j - 2000] == 0.5 and y[j + 2000] == 0.5


@st.composite
def _layout(draw):
    """Pieces with random gaps (some zero: touching pieces), each gap prohibited or not."""
    n = draw(st.integers(2, 5))
    t, pieces, gaps = 0.05, [], []
    for i in range(n):
        length = draw(st.floats(0.03, 0.4))
        pieces.append({"src0": round(t, 4), "src1": round(t + length, 4)})
        t += length
        if i < n - 1:
            g = draw(st.sampled_from([0.0, 0.002, 0.004, 0.02, 0.2]))
            if g:
                gaps.append(((round(t, 4), round(t + g, 4)), draw(st.booleans())))
            t += g
    return pieces, gaps, t + 0.05


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(_layout(), st.integers(0, 2**31 - 1))
def test_no_output_sample_depends_on_a_prohibited_interval(layout, seed):
    pieces, gaps, dur = layout
    prohibited = [g for g, bad in gaps if bad]
    n = round(dur * SR)
    rng = np.random.default_rng(seed)
    x = (rng.standard_normal(n) * 0.05).astype(np.float32)
    p = x.copy()
    for a, b in prohibited:
        p[round(a * SR) : round(b * SR)] = rng.uniform(-1, 1, round(b * SR) - round(a * SR))
    y = splice_pcm(x, SR, pieces, prohibited=prohibited)
    assert np.count_nonzero(splice_pcm(p, SR, pieces, prohibited=prohibited) - y) == 0
    if not prohibited:  # nothing prohibited: byte-identical to today's joins
        assert np.array_equal(y, splice_pcm(x, SR, pieces))
