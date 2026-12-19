"""The risk-ranked review list (#Q6b): where v2 is most likely wrong; it never changes the edit."""

from __future__ import annotations

import subprocess

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import risks

from .conftest import has_ffmpeg


def _pack(pieces, captions=(), trims=()):
    """pieces: (src0, src1) kept in order; output times follow."""
    cuts, o = [], 0.0
    for i, (a, b) in enumerate(pieces):
        cuts.append({"id": f"cut:{i}", "src0": a, "src1": b, "out0": o, "out1": o + (b - a)})
        o += b - a
    return {"cuts": cuts, "captions": list(captions), "trims": list(trims)}


V1 = _pack([(0, 10), (12, 30), (30, 60)])
V2 = _pack([(0, 10), (12, 20), (25, 30), (30, 60)])  # a note cut 20-25 s of the take


def test_times_map_through_the_take_and_a_cut_time_lands_on_its_seam():
    assert risks.out_to_src(V1, 15.0) == 17.0 and risks.out_to_src(V1, 99.0) is None
    assert risks.src_to_out(V2, 17.0) == 15.0
    assert risks.src_to_out(V2, 22.0) == 18.0  # cut in v2: the seam that replaced it
    assert risks.src_to_out(V2, 11.0) == 10.0  # in the gap v1 already had


def test_signals_weigh_unapplied_notes_new_seams_short_pieces_fast_captions_and_cut_trims():
    notes = [
        {"t": 19.5, "text": "cut this", "status": "applied", "cut": [4]},  # v1 19.5 -> take 21.5 -> v2 seam 18
        {"t": 40.0, "text": "hmm", "status": "not_understood"},
        {"t": 5.0, "text": "bigger captions", "status": "applied", "key": "captions.size"},  # style: no spot
    ]
    v2 = _pack(
        [(0, 10), (12, 20), (25, 25.5), (30, 60)],
        captions=[
            {"id": "caption:a", "t0": 1.0, "t1": 2.0, "text": "x" * 30},
            {"id": "caption:b", "t0": 3, "t1": 5, "text": "ok"},
        ],
        trims=[{"id": "trim:a", "src0": 35.0, "action": "cut"}, {"id": "trim:b", "src0": 36.0, "action": "keep"}],
    )
    got = [(s["kind"], round(s["t"], 2)) for s in risks.signals(v2, notes, V1)]
    assert got == [
        ("fast_caption", 1.0),
        ("note_seam", 18.0),
        ("short_piece", 18.0),
        ("trim", 23.5),
        ("not_understood", 30.5),
    ]


def test_rank_keeps_the_heaviest_non_overlapping_windows_heaviest_first():
    sigs = [
        {"t": 5.0, "kind": "trim", "weight": 0.5},
        {"t": 30.0, "kind": "needs_pick", "weight": 3.0},
        {"t": 31.0, "kind": "note_seam", "weight": 2.0},
        {"t": 58.0, "kind": "short_piece", "weight": 1.5},
    ]
    got = risks.rank(sigs, 60.0, top=5)
    assert [(g["t0"], g["t1"], g["score"]) for g in got] == [(25.0, 35.0, 5.0), (50.0, 60.0, 1.5), (0.0, 10.0, 0.5)]
    assert got[0]["why"][0] == risks.WHY["needs_pick"] and risks.rank([], 60.0) == []


@settings(max_examples=200)
@given(
    st.lists(st.tuples(st.floats(0, 120), st.sampled_from(sorted(risks.WEIGHTS))), max_size=40),
    st.floats(1, 120),
    st.integers(1, 6),
)
def test_rank_windows_fit_never_overlap_and_count_each_signal_once(points, duration, top):
    sigs = sorted(
        ({"t": min(t, duration), "kind": k, "weight": risks.WEIGHTS[k]} for t, k in points), key=lambda s: (s["t"], s["kind"])
    )
    got = risks.rank(sigs, duration, top=top)
    assert len(got) <= top and [g["score"] for g in got] == sorted((g["score"] for g in got), reverse=True)
    for g in got:
        assert 0 <= g["t0"] < g["t1"] <= max(duration, risks.WINDOW_S) + 1e-9 and g["t1"] - g["t0"] <= risks.WINDOW_S + 1e-9
        assert all(g["t0"] <= s["t"] <= g["t1"] for s in g["signals"]) and g["signals"]
    for a in got:
        for b in got:
            assert a is b or a["t1"] <= b["t0"] or b["t1"] <= a["t0"]
    ids = [id(s) for g in got for s in g["signals"]]
    assert len(ids) == len(set(ids))
    if sigs and duration >= risks.WINDOW_S:
        assert got  # a signal always yields a window


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_clips_cut_each_window_out_of_the_proxy(tmp_path):
    src = tmp_path / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=25:duration=12", "-f", "lavfi"]
        + ["-i", "sine=duration=12", "-shortest", "-c:v", "libx264", "-c:a", "aac", str(src)],
        check=True,
    )
    got = risks.clips(src, [{"t0": 1.0, "t1": 4.0}, {"t0": 8.0, "t1": 12.0}], tmp_path / "risks")
    from rushes.media import count_frames

    assert [count_frames(g["clip"]) for g in got] == [75, 100]


def test_a_signal_on_a_shared_window_edge_counts_once():
    sigs = [
        {"t": 5.0, "kind": "needs_pick", "weight": 3.0},
        {"t": 10.0, "kind": "trim", "weight": 0.5},
        {"t": 15.5, "kind": "needs_pick", "weight": 3.0},  # its window is clamped to [10, 20]: it starts on the edge
    ]
    got = risks.rank(sigs, 20.0)
    assert [(g["t0"], g["t1"], g["score"]) for g in got] == [(0.0, 10.0, 3.5), (10.0, 20.0, 3.0)]
