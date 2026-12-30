"""Legacy producers that read media outside the word filter (the silence, auto-editor and pass-through cut engines,
the intro tail, thumbnail candidates) never read a prohibited interval: a signal planted in a sentence the scan
dropped reaches no output."""

from __future__ import annotations

import json

import numpy as np
import pytest

from rushes import privacy
from rushes.stages.audio import intro_tail_samples
from rushes.stages.cut import build_edl
from rushes.stages.thumbnails import redaction_windows

from .conftest import has_ffmpeg
from .test_edges import TAKE, VOICE, _cut_ctx

DROP = (5.0, 6.9)  # sentence 1 of TAKE, "Here is the second point."


def _overlaps(pieces, span) -> bool:
    return any(p["src0"] < span[1] and p["src1"] > span[0] for p in pieces)


@pytest.mark.parametrize("engine", ["none", pytest.param("silence", marks=pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg"))])
def test_a_non_word_engine_never_keeps_a_scan_drop(tmp_path, engine):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.profile.values["cut.engine"] = engine
    edl = build_edl(ctx, prohibit={1})
    assert not _overlaps(edl["pieces"], DROP) and 1 not in edl["kept_sentences"]


def test_the_intro_tail_stops_at_a_prohibited_span():
    sr = 1000
    assert intro_tail_samples(2000, 300, sr, []) == 300
    assert intro_tail_samples(2000, 300, sr, [(2.1, 3.0)]) == 100  # stops where the dropped sentence starts
    assert intro_tail_samples(2000, 300, sr, [(1.5, 2.05)]) == 0  # starts inside one: no tail at all


def test_thumbnail_candidates_never_come_from_a_scan_drop(tmp_path):
    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    ctx.w("scan.json").write_text(json.dumps({"enabled": True, "hits": [], "review": [], "prohibited": [[*DROP, "scan"]]}))
    edl = build_edl(ctx)
    assert any(a <= DROP[0] and b >= DROP[1] for a, b in redaction_windows(ctx, edl["pieces"], {}))


def test_a_planted_signal_in_a_dropped_sentence_reaches_no_audio_output(tmp_path):
    """End to end through the cut and the splice: the master's voice never holds the planted tone."""
    import soundfile as sf

    from rushes.stages.audio import splice_pcm

    ctx = _cut_ctx(tmp_path, TAKE, VOICE, 12.0)
    x, sr = sf.read(ctx.w("voice.wav"), dtype="float32")
    planted = x.copy()
    planted[round(DROP[0] * sr) : round(DROP[1] * sr)] += np.float32(0.5)
    edl = build_edl(ctx, prohibit={1})
    spans = [DROP]
    a = splice_pcm(x, sr, edl["pieces"], prohibited=spans)
    b = splice_pcm(planted, sr, edl["pieces"], prohibited=spans)
    assert np.count_nonzero(a - b) == 0
    assert privacy  # the module the producers declare their reads through
