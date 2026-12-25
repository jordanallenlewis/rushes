"""PF4: caption timing to reading standards (minimum/maximum duration, 2-frame gaps, CPS as merge/split rules)."""

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.render.compose import ass_filter
from rushes.stages.captions import Reading, build_subs, chunk_words, cue_frames, cue_times, flash_frames

from .conftest import has_ffmpeg

R = Reading()


def mk(text, start=0.0, step=0.3, dur=0.25):
    return [[round(start + i * step, 3), round(start + i * step + dur, 3), w] for i, w in enumerate(text.split())]


def text(c):
    return " ".join(x[2] for x in c)


def frames(t, fps=R.fps):
    return round(t * fps)


def test_defaults_follow_reading_standards():
    assert (R.min_s, R.max_s, R.max_cps, R.gap_frames, R.pause_s) == (0.83, 7.0, 17.0, 2, 0.5)


def test_pause_split_is_half_a_second():
    near = mk("Go", dur=0.55) + mk("home.", start=0.9)  # 0.35 s pause: one phrase
    assert len(chunk_words(near, 40, 1)) == 1
    far = mk("Go", dur=0.25) + mk("home.", start=0.9)  # 0.65 s pause: two
    assert len(chunk_words(far, 40, 1)) == 2


def test_flash_cue_extends_into_the_gap():
    ws = [[0.0, 0.05, "Hi."], [3.0, 3.4, "Next"], [3.5, 3.9, "line."]]
    chunks = chunk_words(ws, 32, 1)
    times = cue_times(chunks)
    assert len(chunks) == 2
    t0, t1, flags = times[0]
    assert t1 - t0 >= 0.83 - 1e-3 and not flags


def test_short_sentence_between_close_neighbours_is_no_flash_and_stays_its_own_cue():
    """A one-word sentence with too little room: shown for the minimum duration, the next cue starting a little late
    (within captions.max_late), rather than merged into a neighbouring sentence."""
    ws = mk("This is the first part.", step=0.3) + [[1.75, 1.8, "Yes."]] + mk("Then more.", start=2.4)
    chunks = chunk_words(ws, 32, 1)
    times = cue_times(chunks)
    assert all(t1 - t0 >= 0.83 - 1e-3 for t0, t1, _ in times)
    assert [text(c) for c in chunks] == ["This is the first part.", "Yes.", "Then more."]
    assert all(t0 - c[0][0] <= 0.25 + 1e-3 for (t0, _, _), c in zip(times, chunks))


def test_long_cue_splits_under_max_duration():
    ws = mk("so we waited and waited and then waited more.", step=1.2, dur=1.1)  # slow: 10.7 s of words, < 0.5 s gaps
    chunks = chunk_words(ws, 80, 1)
    assert len(chunks) >= 2
    for t0, t1, _ in cue_times(chunks):
        assert t1 - t0 <= 7.0 + 1e-3


def test_small_gaps_chain_to_two_frames_and_fade_only_at_block_edges():
    ws = mk("First line here.", step=0.3) + mk("Second one now.", start=1.3) + mk("Far away later.", start=8.0)
    chunks = chunk_words(ws, 20, 1)
    times = cue_times(chunks)
    assert len(chunks) == 3
    assert frames(times[1][0]) - frames(times[0][1]) == 2  # chained
    cfg = {
        "captions": {"style": "clean", "max_chars": 20, "lines": 1, "size": 0.05, "position": 0.9, "outline": 0.03},
        "brand": {},
    }
    ev = list(build_subs(chunks, cfg, 640, 360))
    assert "\\fad(80,0)" in ev[0].text  # block start: fade in only
    assert "\\fad(0,80)" in ev[1].text  # block end: fade out only
    assert "\\fad(80,80)" in ev[2].text  # alone: both


def test_a_two_cue_flash_sequence_never_overlaps():
    ws = [[0.0, 0.05, "aaaaaaaaaaaaaaaa"], [0.1, 0.15, "bbbbbbbbbbbbbbbb"], [0.2, 0.25, "cccccccccccccccc."]]
    chunks = chunk_words(ws, 16, 1)
    times = cue_times(chunks)
    for (_, a1, _), (b0, _, _) in zip(times, times[1:]):
        assert frames(b0) - frames(a1) >= 2
    assert all(t1 - t0 >= 0.83 - 1e-3 or "short" in f for t0, t1, f in times)
    assert all(frames(t1) - frames(t0) >= flash_frames(R.fps) for t0, t1, _ in times)  # no flash
    assert [w for c in chunks for w in c] == ws  # every word shown (0.1 s apart: one wrapped cue with time to read)


# ----------------------------------------------------------------------------------------------------- properties
WORD = st.text(alphabet="abcdefghij", min_size=1, max_size=12)


FPS = [23.976, 24.0, 25.0, 29.97, 30.0, 59.94, 60.0]
CLEAN = {"style": "clean", "max_chars": 32, "lines": 1, "size": 0.05, "position": 0.9, "outline": 0.03}


@st.composite
def speech(draw, slow=False, cut=False, min_dur=0.01):
    """Random output-time words; with ``cut`` also random joins between pieces (at gaps between words) and a runtime
    just after the last word, as a jump-cut edit gives them."""
    n = draw(st.integers(1, 40))
    ws, t = [], draw(st.floats(0, 5))
    for i in range(n):
        w = draw(WORD) + ("." if draw(st.integers(0, 6)) == 0 or i == n - 1 else "")
        if slow:  # no faster than the limit: each word alone could stand as a readable cue
            slot = max(R.min_s, (len(w) + 1) / R.max_cps) + R.gap_frames / R.fps + 0.05 + draw(st.floats(0, 1.0))
            dur = draw(st.floats(0.02, 1.0)) * slot * 0.9
        else:
            dur = draw(st.floats(min_dur, 1.5))
            slot = dur + draw(st.floats(0.0, 1.2))
        ws.append([round(t, 3), round(t + dur, 3), w])
        t += slot
    if not cut:
        return ws
    cuts = [round((a[1] + b[0]) / 2, 3) for a, b in zip(ws, ws[1:]) if draw(st.booleans())]
    runtime = round(ws[-1][1] + draw(st.floats(0.05, 0.6)), 3)  # the edit runs at least a frame past its last word
    return ws, cuts, runtime


DENSE_WORDS = ["so", "it", "works", "watch", "this", "click", "here", "then", "save", "now", "okay", "really", "absolutely"]


@st.composite
def dense_speech(draw):
    """Fast talk cut tight: words 0.08-0.25 s, gaps 0-0.05 s, most of them sentence ends, and up to every gap a cut
    (the review's failing shape for the lateness cap)."""
    n = draw(st.integers(2, 50))
    ws, t = [], draw(st.floats(0, 1))
    for _ in range(n):
        w = draw(st.sampled_from(DENSE_WORDS)) + ("." if draw(st.integers(0, 9)) < 7 else "")
        dur = draw(st.floats(0.08, 0.25))
        ws.append([round(t, 3), round(t + dur, 3), w])
        t += dur + draw(st.sampled_from([0.0, 0.02, 0.05]))
    ratio = draw(st.sampled_from([0.0, 0.3, 0.6, 1.0]))
    gaps = [round((a[1] + b[0]) / 2, 3) for a, b in zip(ws, ws[1:])]
    cuts = [c for c in gaps if draw(st.floats(0, 1)) < ratio]
    return ws, cuts, round(ws[-1][1] + draw(st.sampled_from([0.0, 0.05, 0.35])), 3)


def shown(ev_start_ms, ev_end_ms, fps):
    """First and last frame a libass event shows on: ffmpeg's ass filter renders frame k at its time in whole
    milliseconds (truncated), and an event shows while start <= t < end."""
    t = lambda k: math.floor(k * 1000 / fps + 1e-9)  # noqa: E731
    k0 = max(0, math.floor(ev_start_ms * fps / 1000) - 2)
    while t(k0) < ev_start_ms:
        k0 += 1
    k1 = k0
    while t(k1 + 1) < ev_end_ms:
        k1 += 1
    return k0, k1


def rendered(chunks, rules, runtime=None):
    """Each cue's first and last shown frame, read back from the saved ASS text (centiseconds, as libass gets it)."""
    import pysubs2

    subs = build_subs(chunks, {"captions": CLEAN, "brand": {}}, 640, 360, rules=rules, runtime=runtime)
    back = pysubs2.SSAFile.from_string(subs.to_string("ass"))
    return [shown(e.start, e.end, rules.fps) for e in back]


def _check_bounds(ws, chunks, times, rules=R, runtime=None, late_ok=True):
    assert [w for c in chunks for w in c] == ws  # every word once, in order
    for (t0, t1, flags), c in zip(times, chunks):
        assert t1 - t0 <= rules.max_s + 1e-3, (t0, t1, text(c))
        assert t1 - t0 >= rules.min_s - 1e-3 or "short" in flags, (t0, t1, flags, text(c))
        assert t1 > t0
        floor = flash_frames(rules.fps)  # no flashes; an edit shorter than a flash shows its cue for the whole edit
        if runtime is not None:
            floor = min(floor, max(1, math.floor(runtime * rules.fps + 1e-6)))
        assert frames(t1, rules.fps) - frames(t0, rules.fps) >= floor, (t0, t1, flags, runtime)
        cps = len(text(c)) / (t1 - t0)  # from millisecond-rounded times: the flag itself is decided on exact frames
        assert cps <= rules.max_cps * 1.002 or "fast" in flags
        if "fast" in flags:
            assert cps > rules.max_cps * 0.998
        assert t0 - c[0][0] <= rules.max_late_s + 1 / rules.fps + 1e-3, (t0, c[0][0])  # lateness is capped
        if runtime is not None:
            assert t0 < runtime and t1 <= runtime + 1e-3
    for (_, a1, _), (b0, _, _) in zip(times, times[1:]):
        assert frames(b0, rules.fps) - frames(a1, rules.fps) >= rules.gap_frames
    got = rendered(chunks, rules, runtime)  # the same gaps on what libass will show
    for (_, a1), (b0, _) in zip(got, got[1:]):
        assert b0 - a1 - 1 >= rules.gap_frames, (got, rules.fps)


@settings(max_examples=300, deadline=None)
@given(speech(cut=True), st.sampled_from([(32, 1), (18, 2), (42, 1)]), st.sampled_from(FPS), st.sampled_from([0, 2, 3]))
def test_every_cue_within_bounds(e, shape, fps, gap):
    ws, cuts, runtime = e
    rules = Reading(fps=fps, gap_frames=gap)
    chunks = chunk_words(ws, *shape, rules=rules, cuts=cuts, runtime=runtime)
    _check_bounds(ws, chunks, cue_times(chunks, rules, runtime), rules, runtime)


@settings(max_examples=300, deadline=None)
@given(dense_speech(), st.sampled_from([(32, 1), (18, 2)]), st.sampled_from([23.976, 29.97, 60.0, 25.0]))
def test_dense_speech_keeps_every_bound(e, shape, fps):
    """Dense speech with many cuts: the lateness cap, the flash floor and the gaps all hold, and a cue wraps past
    ``lines + 1`` rows only when no split of it can be shown (words a frame or two apart, none fitting together)."""
    from rushes.stages.captions import split_lines

    ws, cuts, runtime = e
    rules = Reading(fps=fps)
    chunks = chunk_words(ws, *shape, rules=rules, cuts=cuts, runtime=runtime)
    _check_bounds(ws, chunks, cue_times(chunks, rules, runtime), rules, runtime)
    late_f = math.floor(rules.max_late_s * fps + 1e-6)
    for (f0, _, _), c in zip(cue_frames(chunks, rules, runtime), chunks):
        assert f0 <= round(c[0][0] * fps) + late_f  # hard, to the frame
    for c in chunks:
        rows = split_lines(c, *shape)
        if len(rows) > shape[1] + 1:  # the last resort: consecutive words too close to show apart
            assert any(round(b[0] * fps) - round(a[0] * fps) < rules.gap_frames + flash_frames(fps) for a, b in zip(c, c[1:]))


@settings(max_examples=200, deadline=None)
@given(speech())
def test_fast_flag_means_the_speech_is_too_fast(ws):
    """A cue is flagged only when no rule could fit it: it starts late (a neighbour needed its minimum), or its own
    window up to the next cue is too short for its characters at the limit."""
    chunks = chunk_words(ws, 32, 1)
    times = cue_times(chunks)
    for i, ((_, _, flags), c) in enumerate(zip(times, chunks)):
        if "fast" not in flags or "late" in flags or "short" in flags:
            continue
        if i + 1 == len(chunks):
            assert len(text(c)) / R.max_cps > R.max_s  # the last cue extends freely: only too long a text is fast
            continue
        window = (frames(chunks[i + 1][0][0]) - R.gap_frames - frames(c[0][0])) / R.fps
        assert len(text(c)) / R.max_cps > min(window, R.max_s) - 1.5 / R.fps


@settings(max_examples=200, deadline=None)
@given(speech(slow=True))
def test_speech_within_the_limit_is_never_flagged(ws):
    chunks = chunk_words(ws, 32, 1)
    times = cue_times(chunks)
    _check_bounds(ws, chunks, times)
    assert not any(f for *_, f in times), [(text(c), t) for c, t in zip(chunks, times) if t[2]]


@settings(max_examples=300, deadline=None)
@given(speech(min_dur=0.12), st.sampled_from([(32, 1), (18, 2), (12, 1), (42, 1)]))
def test_no_line_longer_than_max_chars(ws, shape):
    """Spoken words (at least 0.12 s each). No row is ever longer than max_chars unless it is one word. A cue has more
    than ``lines`` rows only when it is a forced merge: a phrase that starts too soon after the previous one to be shown
    on its own (fewer than gap + flash frames) joins it and wraps onto an extra row instead of flashing."""
    from rushes.stages.captions import fits, split_lines

    max_chars, lines = shape
    g, fl = R.gap_frames, flash_frames(R.fps)
    for c in chunk_words(ws, max_chars, lines):
        rows = split_lines(c, max_chars, lines)
        for row in rows:
            assert (
                len(text(row)) <= max_chars
                or len(row) == 1
                or (lines == 1 and any(0 < w[0] - c[0][0] < (g + fl + 1) / R.fps for w in c[1:]))
            ), (text(row), max_chars)
        if len(rows) > lines:
            assert not fits(c, max_chars, lines)
            assert any(0 < w[0] - c[0][0] < (g + fl + 1) / R.fps for w in c[1:]), text(c)  # a forced merge


def test_a_forced_merge_keeps_one_line():
    from rushes.stages.captions import split_lines

    ws = [[0.0, 0.12, "a."], [0.13, 0.6, "aaaaaaaaa."]]  # the second phrase starts 4 frames after the first
    (c,) = chunk_words(ws, 12, 1, Reading(max_late_s=0))
    assert [text(r) for r in split_lines(c, 12, 1)] == ["a. aaaaaaaaa."]


def test_jump_cut_run_of_single_words_never_drifts_late():
    """One short word per piece (a run of jump cuts): each cue keeps its minimum only as long as the next word allows;
    the cue before gives way (flagged short) instead of pushing every later cue later."""
    ws = [[round(i * 0.3, 3), round(i * 0.3 + 0.15, 3), f"w{i}."] for i in range(30)]
    cuts = [round(i * 0.3 + 0.225, 3) for i in range(29)]
    runtime = round(29 * 0.3 + 0.2, 3)
    chunks = chunk_words(ws, 32, 1, cuts=cuts, runtime=runtime)
    times = cue_times(chunks, R, runtime)
    assert max(t0 - c[0][0] for (t0, _, _), c in zip(times, chunks)) <= R.max_late_s + 1 / R.fps
    assert times[-1][1] <= runtime + 1e-3
    assert any("short" in f for *_, f in times)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("fps", ["24", "30000/1001", "60"])
def test_chained_cues_render_exactly_the_minimum_gap(tmp_path, fps):
    """libass over a black clip at the real rate: count blank frames between chained cues (centisecond ASS times and
    ffmpeg's millisecond frame clock must not eat a frame)."""
    import subprocess
    from fractions import Fraction

    import numpy as np

    f = float(Fraction(fps))
    rules = Reading(fps=f)
    ws = []
    for k in range(12):  # back-to-back phrases with small gaps: every pair chains to exactly 2 frames
        t = 0.2 + k * 1.137
        ws += [[round(t, 3), round(t + 0.4, 3), "Some"], [round(t + 0.45, 3), round(t + 0.9, 3), f"words{k}."]]
    chunks = chunk_words(ws, 32, 1, rules)
    subs = build_subs(chunks, {"captions": CLEAN, "brand": {}}, 320, 180, rules=rules)
    ass = tmp_path / "c.ass"
    subs.save(str(ass))
    n = int(14.5 * f)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=black:s=320x180:r={fps}", "-frames:v", str(n)]
        + ["-vf", ass_filter(ass, None), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    lit = (np.frombuffer(raw, np.uint8).reshape(n, 180, 320) > 40).any(axis=(1, 2))
    runs, k = [], 0
    while k < n:  # lengths of blank runs between lit runs
        if not lit[k] and k > 0 and lit[:k].any():
            j = k
            while j < n and not lit[j]:
                j += 1
            if j < n:
                runs.append(j - k)
            k = j
        else:
            k += 1
    assert len(runs) == len(chunks) - 1 and set(runs) == {2}, runs


# ------------------------------------------------------------------------------------------------------ lint and qa
def test_caption_timing_lint_catches_flash_gap_and_speed():
    from rushes.lint import caption_timing

    ok = [{"t0": 0.0, "t1": 1.5, "text": "A calm line."}, {"t0": 1.6, "t1": 3.0, "text": "Another one."}]
    assert caption_timing(ok, 0.83, 7.0, 17.0, 2 / 30) == []
    flash = [{"t0": 0.0, "t1": 0.05, "text": "Hi."}]
    assert any("0.05" in e and "min" in e for e in caption_timing(flash, 0.83, 7.0, 17.0, 2 / 30))
    long = [{"t0": 0.0, "t1": 9.0, "text": "Slow."}]
    assert caption_timing(long, 0.83, 7.0, 17.0, 2 / 30)
    tight = [{"t0": 0.0, "t1": 1.0, "text": "One."}, {"t0": 1.01, "t1": 2.0, "text": "Two."}]
    assert any("gap" in e for e in caption_timing(tight, 0.83, 7.0, 17.0, 2 / 30))
    fast = [{"t0": 0.0, "t1": 1.0, "text": "x" * 30}]
    assert any("chars/s" in e for e in caption_timing(fast, 0.83, 7.0, 17.0, 2 / 30))
    flagged = [{"t0": 0.0, "t1": 1.0, "text": "x" * 30, "flags": ["fast"]}]
    assert caption_timing(flagged, 0.83, 7.0, 17.0, 2 / 30) == []  # the stage said the speech itself is too fast


def test_qa_fails_a_planted_flash_cue(ctx_factory):
    from rushes.artifacts import write_artifact
    from rushes.stages.qa import caption_timing_gate

    keys = {"captions.min_duration": 0.83, "captions.max_duration": 7.0, "captions.max_cps": 17.0}
    ctx = ctx_factory(**keys, **{"captions.min_gap_frames": 2})
    good = [{"t0": 0.0, "t1": 1.2, "text": "Fine line.", "w0": 0, "w1": 1}]
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 1, "lint": [], "cues": good})
    ok, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert ok and not info["caption_timing"]
    planted = good + [{"t0": 2.0, "t1": 2.05, "text": "Hi.", "w0": 2, "w1": 2}]
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 2, "lint": [], "cues": planted})
    ok, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert ok is False and any("2.00s" in e for e in info["caption_timing"])
    fast = good + [{"t0": 2.0, "t1": 3.0, "text": "x" * 30, "w0": 2, "w1": 2, "flags": ["fast"]}]
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 2, "lint": [], "cues": fast})
    ok, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert ok and info["caption_fast"] == [{"t0": 2.0, "cps": 30.0}]  # flagged fast speech: listed, not failed


def test_caption_timing_lint_catches_late_and_past_the_end():
    from rushes.lint import caption_timing

    late = [{"t0": 2.0, "t1": 3.0, "text": "Late.", "word_t0": 1.0}]
    assert any("late" in e for e in caption_timing(late, 0.83, 7.0, 17.0, 2 / 30, max_late=0.25))
    on_time = [{"t0": 1.1, "t1": 2.0, "text": "Fine.", "word_t0": 1.0}]
    assert caption_timing(on_time, 0.83, 7.0, 17.0, 2 / 30, max_late=0.25) == []
    past = [{"t0": 9.5, "t1": 10.5, "text": "Gone."}]
    assert any("runtime" in e for e in caption_timing(past, 0.83, 7.0, 17.0, 2 / 30, runtime=10.0))
    short_flagged = [{"t0": 0.0, "t1": 0.3, "text": "Hi.", "flags": ["short"]}]
    assert caption_timing(short_flagged, 0.83, 7.0, 17.0, 2 / 30) == []  # gave way to the next cue: listed in qa


def test_qa_fails_late_and_past_runtime_and_reports_fast_share(ctx_factory):
    from rushes.artifacts import write_artifact
    from rushes.stages.qa import caption_fast_notice, caption_timing_gate

    keys = {"captions.min_duration": 0.83, "captions.max_duration": 7.0, "captions.max_cps": 17.0}
    ctx = ctx_factory(**keys, **{"captions.min_gap_frames": 2, "captions.max_late": 0.25})
    good = {"t0": 0.0, "t1": 1.2, "text": "Fine line.", "w0": 0, "w1": 1, "word_t0": 0.0}
    late = {"t0": 2.0, "t1": 3.0, "text": "Late line.", "w0": 2, "w1": 2, "word_t0": 1.0, "flags": ["late"]}
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 2, "lint": [], "cues": [good, late]})
    ok, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert ok is False and any("late" in e for e in info["caption_timing"]) and info["caption_late"]
    past = {"t0": 10.0, "t1": 10.9, "text": "Gone.", "w0": 3, "w1": 3, "word_t0": 10.0}
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 2, "lint": [], "cues": [good, past]})
    ok, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert ok is False and any("runtime" in e for e in info["caption_timing"])
    fast = {"t0": 2.0, "t1": 3.0, "text": "x" * 30, "w0": 2, "w1": 2, "word_t0": 2.0, "flags": ["fast"]}
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 2, "lint": [], "cues": [good, fast]})
    ok, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert ok and info["caption_fast_share"] == 0.5  # fast is a warning, never a failure
    note = caption_fast_notice(info, 17.0)
    assert note.startswith("captions: 1 caption (first at 2.0s) is on screen for less time than it takes to read")
    assert caption_fast_notice({"caption_fast": [], "caption_fast_count": 0}, 17.0) is None
    assert info["caption_rows"] == []


def test_qa_notes_a_cue_wrapped_past_one_extra_row(ctx_factory):
    from rushes.artifacts import write_artifact
    from rushes.stages.qa import caption_rows_notice, caption_timing_gate

    ctx = ctx_factory(**{"captions.lines": 1, "captions.max_cps": 17.0})
    two = {"t0": 0.0, "t1": 1.5, "text": "a.\naaaaaaaaa.", "w0": 0, "w1": 1, "word_t0": 0.0}
    three = {"t0": 2.0, "t1": 4.0, "text": "really.\nabsolutely.\nabsolutely.", "w0": 2, "w1": 4, "word_t0": 2.0}
    write_artifact(ctx.w("captions.json"), "captions", {"chunks": 2, "lint": [], "cues": [two, three]})
    _, info = caption_timing_gate(ctx, 30.0, 10.0)
    assert info["caption_rows"] == [{"t0": 2.0, "rows": 3}]  # lines + 1 = 2 rows is allowed; 3 is noted
    assert caption_rows_notice(info, 1).startswith("caption_rows: 1 caption wrap past 2 rows at 2.0s (3 rows)")
    assert caption_rows_notice({"caption_rows": []}, 1) is None


def test_a_long_silence_across_a_cut_still_ends_the_phrase():
    """A pause across a cut is the editor's and never splits a phrase, except a silence left in the edit longer than
    MERGE_GAP: then the words after it must not show seconds early."""
    from rushes.stages.captions import MERGE_GAP

    ws = [[0, 0.3, "We"], [0.35, 0.6, "went"], [3.6, 3.9, "out"], [3.95, 4.3, "there."]]
    chunks = chunk_words(ws, 32, 1, R, cuts=[2.0], runtime=5)
    assert [text(c) for c in chunks] == ["We went", "out there."]
    (_, _, _), (t0, _, _) = cue_times(chunks, R, 5)
    assert t0 >= 3.6 - 1e-3  # not on screen before its words
    tight = [[0, 0.3, "We"], [0.35, 0.6, "went"], [0.6 + MERGE_GAP - 0.2, 0.6 + MERGE_GAP + 0.1, "out"]]
    assert len(chunk_words(tight, 32, 1, R, cuts=[0.9], runtime=3)) == 1  # under MERGE_GAP across a cut: one phrase


@pytest.mark.parametrize("frames_moved", [-2, -1, 1, 2])
def test_trimming_a_cut_near_the_silence_threshold_regroups_only_there(frames_moved):
    """A cut whose output pause sits within 2 frames of MERGE_GAP: trimming it may split or join the phrase at that cut,
    and nothing else changes: the cues before the cut and after the next sentence end are the same."""
    from rushes.stages.captions import MERGE_GAP

    d = frames_moved / R.fps
    before = [[0.0, 0.3, "So"], [0.35, 0.7, "then."], [1.0, 1.3, "We"], [1.35, 1.6, "went"]]
    gap = MERGE_GAP + 0.01  # just over: split before the trim
    after = [[1.6 + gap, 1.9 + gap, "out"], [1.95 + gap, 2.3 + gap, "there."], [3.4 + gap, 3.8 + gap, "Done."]]
    a = chunk_words(before + after, 32, 1, R, cuts=[1.7], runtime=5.0 + gap)
    moved = [[round(w[0] + d, 6), round(w[1] + d, 6), w[2]] for w in after]
    b = chunk_words(before + moved, 32, 1, R, cuts=[1.7], runtime=5.0 + gap + d)
    assert [text(c) for c in a] == ["So then.", "We went", "out there.", "Done."]
    if gap + d > MERGE_GAP:
        assert [text(c) for c in b] == [text(c) for c in a]
    else:
        assert [text(c) for c in b] == ["So then.", "We went out there.", "Done."]


def test_lint_exempts_the_one_cue_of_an_edit_shorter_than_a_flash():
    from rushes.lint import MIN_FLASH_S, caption_timing

    whole = [{"t0": 0.0, "t1": 0.167, "text": "Hi.", "flags": ["short", "fast"]}]  # a 0.187 s edit at 30 fps: 5 frames
    assert caption_timing(whole, 0.83, 7.0, 17.0, 2 / 30, runtime=0.187) == []
    assert any("flashes" in e for e in caption_timing(whole, 0.83, 7.0, 17.0, 2 / 30, runtime=1.0))
    part = [{"t0": 0.033, "t1": 0.167, "text": "Hi.", "flags": ["short", "fast"]}]  # not the whole edit: still a flash
    assert any("flashes" in e for e in caption_timing(part, 0.83, 7.0, 17.0, 2 / 30, runtime=0.187))
    assert MIN_FLASH_S == 0.25
    rules = Reading(fps=30.0)  # and the stage gives such an edit exactly that one whole cue
    ws = [[0.0, 0.15, "Hi."]]
    chunks = chunk_words(ws, 32, 1, rules=rules, runtime=0.187)
    ((t0, t1, flags),) = cue_times(chunks, rules, 0.187)
    assert caption_timing([{"t0": t0, "t1": t1, "text": "Hi.", "flags": flags}], 0.83, 7.0, 17.0, 2 / 30, runtime=0.187) == []


@settings(max_examples=150, deadline=None)
@given(dense_speech(), st.sampled_from([23.976, 29.97, 30.0, 60.0]))
def test_shorts_dense_speech_wraps_at_most_one_extra_row(e, fps):
    """Shorts (18 chars x 2 rows) on dense speech: a forced merge wraps onto a third row at most, unless its words
    are too close to be shown apart at all; every cue is in bounds, and a cue too short for its text is flagged."""
    from rushes.stages.captions import split_lines

    ws, cuts, runtime = e
    rules = Reading(fps=fps)
    chunks = chunk_words(ws, 18, 2, rules=rules, cuts=cuts, runtime=runtime)
    times = cue_times(chunks, rules, runtime)
    _check_bounds(ws, chunks, times, rules, runtime)
    for c in chunks:
        if len(split_lines(c, 18, 2)) > 3:
            assert any(round(b[0] * fps) - round(a[0] * fps) < rules.gap_frames + flash_frames(fps) for a, b in zip(c, c[1:]))


def test_min_duration_above_max_duration_is_a_profile_error():
    import pytest as _pt

    from rushes.contract import RushesError
    from rushes.stages.captions import reading_rules

    with _pt.raises(RushesError) as e:
        reading_rules({"min_duration": 3.0, "max_duration": 2.0})
    assert e.value.kind == "profile_invalid" and "min_duration" in str(e.value)


def test_cue_records_carry_the_first_word_time():
    from rushes.stages.captions import cue_records

    ws = [[0.5, 0.9, "Hello"], [1.0, 1.4, "there."]]
    recs = cue_records(chunk_words(ws, 32, 1), [0, 1], 32, 1)
    assert recs[0]["word_t0"] == 0.5


def test_a_word_squeezed_between_cuts_never_flashes():
    """Review example (25 fps): words on frames 493, 505 and 508 with cuts between: "here." used to show for 1 frame."""
    rules = Reading(fps=25.0)
    ws = [[493 / 25, 504 / 25, "save."], [505 / 25, 507 / 25, "here."], [508 / 25, 520 / 25, "really."]]
    cuts = [504.5 / 25, 507.5 / 25]
    chunks = chunk_words(ws, 32, 1, rules=rules, cuts=cuts, runtime=22.0)
    for t0, t1, _ in cue_times(chunks, rules, 22.0):
        assert round((t1 - t0) * 25) >= flash_frames(25.0)


def test_spoken_list_breaks_at_each_repeated_opener():
    ws = mk("in red boots", step=0.4) + mk("in blue hats", 1.4, 0.4) + mk("in green coats", 2.8, 0.4)
    chunks = chunk_words(ws, 32, 2, R, runtime=4.2)
    assert [text(c) for c in chunks] == ["in red boots", "in blue hats", "in green coats"]
    times = cue_times(chunks, R, 4.2)
    assert all(c[-1][0] - a <= 1 and not flags for c, (a, _, flags) in zip(chunks, times))
    _check_bounds(ws, chunks, times, R, 4.2)


def test_speech_break_needs_reading_time_on_both_sides():
    ws = mk("Blue sky", step=0.4) + mk("red sun", 1.2, 0.4)
    assert len(chunk_words(ws, 32, 2, R, runtime=2.4)) == 2
    assert len(chunk_words(ws, 32, 2, R, runtime=1.9)) == 1
    assert len(chunk_words(ws, 32, 2, Reading(max_cps=6), runtime=3)) == 1


def test_a_last_cue_one_frame_from_readable_is_decided_in_whole_frames():
    """Found by the randomised cut-trim test (#136): trimming a cut a frame earlier moves every later word, and their
    times are re-rounded to the millisecond. The last word "now" has exactly the 27 frames a cue needs before the edit
    ends (0.9009 s at 29.97 fps); in seconds the shifted take measured 0.9006 s and the cue was no longer split off,
    which regrouped the cue before it, far from the cut. The window is now counted in whole frames."""
    fps = 30000 / 1001
    words = [
        [12.928, 13.39, "then", 24],
        [13.676, 14.273, "okay", 25],
        [14.373, 14.752, "click", 26],
        [14.852, 15.361, "so", 27],
        [15.381, 15.829, "here", 28],
        [16.391, 16.942, "now", 29],
    ]
    d = 1 / fps
    moved = [[round(a - d, 3), round(b - d, 3), t, i] for a, b, t, i in words]
    rules = Reading(fps=fps)
    a = chunk_words(words, 32, 1, rules=rules, runtime=17.292)
    b = chunk_words(moved, 32, 1, rules=rules, runtime=17.292 - d)
    assert [c[0][3] for c in a] == [c[0][3] for c in b] == [24, 29]


# --- #197: a lone word never flashes on its own; caption edges follow B-roll picture changes

# The shape of the NASA example's second sentence (output word times): "right?" ends a sentence, then "We have been"
# before a 0.64 s breath, so "have been" (dangling auxiliaries) moved on and stranded "We" alone for 0.37 s.
STRANDED = [
    [3.159, 3.259, "out,"],
    [4.166, 4.346, "right?"],
    [4.566, 4.666, "We"],
    [4.766, 4.886, "have"],
    [5.006, 5.206, "been"],
    [5.846, 6.306, "juicing"],
    [6.426, 6.506, "the"],
    [6.546, 6.946, "climate,"],
    [7.04, 7.278, "with"],
    [7.578, 7.718, "our"],
    [7.838, 8.098, "fossil"],
    [8.118, 8.318, "fuel"],
    [8.378, 8.878, "emissions,"],
    [9.558, 9.838, "for"],
    [10.518, 10.978, "centuries"],
    [11.098, 11.298, "now."],
]


def test_a_stranded_word_reads_with_its_phrase():
    chunks = chunk_words([list(w) for w in STRANDED], 32, 2, Reading(fps=30000 / 1001), cuts=[7.04], runtime=12.0)
    got = [text(c) for c in chunks]
    assert "We" not in got
    assert "We have been juicing the climate," in got
    assert "with our fossil fuel emissions," in got
    times = cue_times(chunks, Reading(fps=30000 / 1001), 12.0)
    assert all(t1 - t0 >= R.min_s - 1e-3 for (t0, t1, _), c in zip(times, chunks) if len(c) == 1)


def test_a_short_single_word_cue_rebalances_with_its_neighbour():
    from rushes.stages.captions import fit_reading

    a = mk("We", start=0.0, dur=0.1)
    b = mk("have been juicing the climate, with our fossil fuel emissions,", start=0.25, step=0.3)
    out = fit_reading([a, b], 32, 2, R, runtime=6.0)
    assert [text(c) for c in out] == ["We have been juicing the climate,", "with our fossil fuel emissions,"]
    # a cut between the two is a hard edge: no regrouping there (review-pack ids stay put, #136)
    assert len(fit_reading([a, b], 32, 2, R, cuts=[0.2], runtime=6.0)[0]) == 1


def test_lint_rejects_a_stranded_word_even_when_flagged_short():
    from rushes.lint import caption_timing

    cue = lambda t0, t1, txt, fl=(): {"t0": t0, "t1": t1, "text": txt, "word_t0": t0, "flags": list(fl)}  # noqa: E731
    errs = caption_timing([cue(0.0, 0.37, "We", ["short"]), cue(0.5, 3.0, "have been juicing the climate")], 0.83, 7, 17, 0.06)
    assert any("lone word" in e for e in errs)
    ok = caption_timing([cue(0.0, 0.4, "Yes.", ["short"]), cue(0.5, 3.0, "have been juicing the climate")], 0.83, 7, 17, 0.06)
    assert not any("lone word" in e for e in ok)


def test_picture_changes_sit_mid_crossfade():
    from rushes.stages.captions import picture_changes

    spans = [{"out0": 10.0, "out1": 12.0, "fade_in": 0.2, "fade_out": 0.0}, {"out0": 12.0, "out1": 14.0, "fade": 0.4}]
    assert picture_changes(spans) == [10.1, 12.0, 12.2, 13.8]


def test_cue_edges_snap_to_a_nearby_picture_change():
    """The NASA example's list ("in heat waves / in intense rainfall / in sea level rise", one B-roll per item): the
    pictures changed 0.2 s and 0.1 s after the cues, so each phrase showed for a few frames over the previous clip."""
    from rushes.stages.captions import picture_slivers

    fps = 30000 / 1001
    r = Reading(fps=fps)
    ws = (
        mk("in heat waves", 39.392, 0.4, 0.3)
        + mk("in intense rainfall", 40.872, 0.5, 0.4)
        + mk("in sea level rise", 42.592, 0.3, 0.25)
    )
    chunks = chunk_words(ws, 32, 2, r, runtime=45.0)
    assert [text(c) for c in chunks] == ["in heat waves", "in intense rainfall", "in sea level rise"]
    pics = [41.0744, 42.676]
    before = cue_times(chunks, r, 45.0)
    assert {k for k, _, _ in picture_slivers([(a, b) for a, b, _ in before], pics)} == {1, 2}
    after = cue_times(chunks, r, 45.0, pics)
    assert picture_slivers([(a, b) for a, b, _ in after], pics, 0.5 / fps) == []
    assert abs(after[1][0] - 41.0744) < 1 / fps and abs(after[2][0] - 42.676) < 1 / fps
    assert after[1][0] - ws[3][0] <= r.max_late_s + 1 / fps  # still within the lateness cap
    assert after[0][1] <= after[1][0] - r.gap_frames / fps + 1e-3  # the gap before the change is kept


def test_a_cue_spanning_a_change_as_a_phrase_stays():
    from rushes.stages.captions import picture_slivers

    chunks = [mk("this whole phrase runs across the change", 0.0, 0.4, 0.3)]
    plain, aligned = cue_times(chunks, R, 10.0), cue_times(chunks, R, 10.0, [1.5])
    assert plain == aligned and picture_slivers([(a, b) for a, b, _ in aligned], [1.5])


def test_a_cue_ending_just_after_a_change_ends_on_it():
    chunks = [mk("a phrase that ends", 0.0, 0.4, 0.3), mk("Next one.", 5.0)]
    t = cue_times(chunks, R, 10.0, [1.4])
    assert abs(t[0][1] - 1.4) < 1 / R.fps and t[1][0] >= 5.0 - 1e-3


class _QA:
    def __init__(self, broll):
        self.fps, self.info, self.gates, self._broll = 30.0, {}, {}, broll

    def art(self, rel, name, default=None):
        return self._broll if rel == "work/broll.json" else default


def test_qa_caption_picture_gate():
    from rushes.stages.qa import caption_picture_gate

    spans = {"spans": [{"out0": 41.0, "out1": 42.6, "fade": 0.0}]}
    bad = {"cues": [{"t0": 40.8, "t1": 42.5, "text": "in intense\nrainfall"}]}
    r = _QA(spans)
    caption_picture_gate(r, bad)
    assert r.gates["caption_picture"] is False and r.info["caption_picture"][0]["sliver"] == 0.2
    good = {"cues": [{"t0": 41.0, "t1": 42.5, "text": "in intense rainfall"}]}
    r = _QA(spans)  # a person set it there: it is listed, and no fault; one the rules put there still is
    caption_picture_gate(r, {"cues": [bad["cues"][0] | {"flags": ["moved"]}]})
    assert r.gates["caption_picture"] is True and r.info["caption_picture"][0]["sliver"] == 0.2
    r = _QA(spans)
    caption_picture_gate(r, good)
    assert r.gates["caption_picture"] is True and r.info["caption_picture"] == []
    r = _QA({})
    caption_picture_gate(r, good)
    assert "caption_picture" not in r.gates  # no B-roll: nothing to check
