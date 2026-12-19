"""INV-44: privacy over the media-read graph. No output sample depends on a prohibited source interval (a sentence the
scan dropped, or a redaction span), whatever reads it. One property per read path, closed as each path is fixed:
crossfade handles (join fallback), room-tone donors, export references, redaction on every member, cut engines, intro tail."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import numpy as np
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.artifacts import read_artifact
from rushes.audio.chain import room_tone
from rushes.stages.audio import splice_pcm
from rushes.stages.cut import build_edl

from .test_edges import TAKE, VOICE, _cut_ctx

SR = 48000


@st.composite
def layout(draw):
    """Kept pieces with random gaps (some touching), each gap prohibited or not; the source's total length."""
    n = draw(st.integers(2, 5))
    t, pieces, gaps = 0.05, [], []
    for i in range(n):
        length = draw(st.floats(0.15, 0.6))
        pieces.append({"src0": round(t, 4), "src1": round(t + length, 4)})
        t += length
        if i < n - 1:
            g = draw(st.sampled_from([0.0, 0.004, 0.02, 0.3]))
            if g:
                gaps.append(((round(t, 4), round(t + g, 4)), draw(st.booleans())))
            t += g
    return pieces, [g for g, bad in gaps if bad], t + 0.05


def planted(n: int, prohibited, seed: int) -> tuple[np.ndarray, np.ndarray]:
    """A take of quiet noise, and the same take with something else (loud, or quieter than any donor) in every
    prohibited interval."""
    rng = np.random.default_rng(seed)
    x = (rng.standard_normal(n) * 0.01).astype(np.float32)
    p = x.copy()
    for a, b in prohibited:
        i, j = round(a * SR), round(b * SR)
        p[i:j] = rng.uniform(-1, 1, j - i) * rng.choice([1.0, 1e-4])
    return x, p


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(layout(), st.sampled_from(["crossfade", "roomtone"]), st.integers(0, 2**31 - 1))
def test_joined_audio_never_depends_on_a_prohibited_interval(lay, mode, seed):
    pieces, prohibited, dur = lay
    x, p = planted(round(dur * SR), prohibited, seed)
    y = splice_pcm(x, SR, pieces, mode=mode, prohibited=prohibited)
    assert np.count_nonzero(splice_pcm(p, SR, pieces, mode=mode, prohibited=prohibited) - y) == 0


def test_a_room_tone_donor_inside_a_prohibited_span_is_never_used():
    """The quietest pause of the take sits in the prohibited span, so the donor search would pick it first."""
    x = (np.random.default_rng(3).standard_normal(4 * SR) * 0.01).astype(np.float32)
    quiet, other = x.copy(), x.copy()
    quiet[SR : 2 * SR] *= 0.01
    other[SR : 2 * SR] *= 0.02
    plain = room_tone(quiet, SR, None, seconds=1.0)
    assert not np.array_equal(plain, room_tone(other, SR, None, seconds=1.0))  # today: the donor is the span
    a = room_tone(quiet, SR, None, seconds=1.0, exclude=[(1.0, 2.0)])
    assert np.array_equal(a, room_tone(other, SR, None, seconds=1.0, exclude=[(1.0, 2.0)])) and a.any()


def test_room_tone_with_every_frame_excluded_is_silence():
    x = (np.random.default_rng(4).standard_normal(SR) * 0.01).astype(np.float32)
    assert not room_tone(x, SR, None, seconds=0.5, exclude=[(0.0, 1.0)]).any()


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sets(st.sampled_from([0, 1]), max_size=1), st.booleans())  # both dropped: an empty edit
def test_an_export_never_references_the_media_of_a_restricted_project(drops, redact):
    """Export references: the editable timeline points at the original media, so it exists only when nothing is
    prohibited."""
    box = {"rush": "main", "t0": 2.0, "t1": 3.0, "x": 0, "y": 0, "w": 0.5, "h": 0.5}
    with tempfile.TemporaryDirectory() as d:
        ctx = _cut_ctx(Path(d), TAKE, VOICE, 12.0, edits={"redact": [box]} if redact else {})
        build_edl(ctx, prohibit=drops)
        exported = ctx.o("timeline.otio").exists() or ctx.o("timeline.edl").exists()
        assert exported == (not drops and not redact)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    st.lists(
        st.tuples(st.sampled_from(["main", "cam", "primary", "cam.mkv"]), st.floats(0.0, 2.5), st.floats(0.05, 1.0)),
        min_size=1,
        max_size=5,
    )
)
def test_every_redaction_reaches_the_member_it_names(boxes):
    """Redaction on every member: a box on the camera blurs the camera picture, never only the main one."""
    from rushes.pipeline import Ctx
    from rushes.profiles import Profile
    from rushes.stages.scan import build_redactions

    from .test_redact import make_scan_inputs

    with tempfile.TemporaryDirectory() as d:
        take = Path(d)
        ctx = Ctx(take=take, outdir=take / "run", profile=Profile(name="t", path=take / "t.toml", values={}))
        make_scan_inputs(ctx, src=str(take / "main.mkv"), pieces=((0.0, 3.0),))
        ctx.w("ingest.json").write_text(json.dumps({"main": str(take / "main.mkv"), "cam": str(take / "cam.mkv")}))
        edits = [{"rush": r, "t0": t, "t1": t + n, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2} for r, t, n in boxes]
        (take / "edits.json").write_text(json.dumps({"redact": edits}))
        out = build_redactions(ctx, read_artifact(ctx.w("edl.json"), "edl"), [], True)
        for r, t, n in boxes:  # overlapping boxes of one member merge; each window is still covered on its member
            role = "main" if r in ("main", "primary") else "cam"
            assert any(b["rush"] == role and b["t0"] <= t + 1e-6 and b["t1"] >= min(t + n, 3.0) - 1e-6 for b in out), (r, t, n)
        assert {b["rush"] for b in out} == {"main" if r in ("main", "primary") else "cam" for r, _, _ in boxes}


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(["words", "none"]), st.sets(st.sampled_from([0, 1]), min_size=1, max_size=1))
def test_no_cut_engine_keeps_a_scan_drop(engine, drops):
    """Cut engines: the pass-through engine builds pieces without the word filter and must still leave drops out."""
    with tempfile.TemporaryDirectory() as d:
        ctx = _cut_ctx(Path(d), TAKE, VOICE, 12.0)
        ctx.profile.values["cut.engine"] = engine
        sents = {s["id"]: s for s in json.loads(ctx.w("sentences.json").read_text())["sentences"]}
        edl = build_edl(ctx, prohibit=drops)
        for sid in drops:
            assert not any(p["src0"] < sents[sid]["t1"] and p["src1"] > sents[sid]["t0"] for p in edl["pieces"])


@given(st.integers(0, 5000), st.integers(0, 600), st.lists(st.tuples(st.floats(0, 6), st.floats(0.001, 1)), max_size=4))
def test_the_intro_tail_never_reads_a_prohibited_sample(start, count, spans):
    """Intro tail: the presenter's tail under the sting reads voice[start : start + n] only outside prohibited spans."""
    from rushes.stages.audio import intro_tail_samples

    sr = 1000
    prohibited = [(a, a + n) for a, n in spans]
    n = intro_tail_samples(start, count, sr, prohibited)
    assert 0 <= n <= count
    assert not any(a * sr < start + n and b * sr > start for a, b in prohibited if n)
