"""Caption scrim behind cues over busy pictures (B-roll graphics in the band) and the qa gates on caption legibility
and sentence-bounded cues."""

from __future__ import annotations

import json

import numpy as np
import pytest

from rushes import caption_scrim as cs
from rushes.captions_place import cue_box, place_cues
from rushes.stages.captions import Reading, build_subs, chunk_words, cue_records

W, H = 1920, 1080
BASE = {
    "place": "band",
    "mode": "running",
    "style": "clean",
    "position": 0.915,
    "candidates": [0.82, 0.7, 0.16],
    "size": 0.05,
    "lines": 2,
    "max_chars": 32,
    "bold": True,
    "outline": 0.05,
    "shadow": 0.06,
    "box": 0.0,
    "busy": 0.06,
    "halo_above": 150,
    "max_cps": 17.0,
    "min_duration": 0.83,
    "max_duration": 7.0,
    "min_gap_frames": 2,
    "pause_split": 0.5,
    "max_late": 0.25,
}
CFG = {"captions": BASE, "brand": {}}


def chart_frame(w=320, h=180, seed=0):
    """A dark data-visualisation frame with a white timeline axis, tick labels and a year counter in the bottom band."""
    rng = np.random.default_rng(seed)
    g = np.full((h, w), 20, np.uint8)
    g[: h * 3 // 4] = rng.integers(60, 200, (h * 3 // 4, w), dtype=np.uint8) // 40 * 40  # blocky map colours
    y = int(h * 0.88)
    g[y : y + 2, w // 8 : w * 7 // 8] = 235  # the timeline axis
    for x in range(w // 8, w * 7 // 8, 9):  # tick labels: little white glyph blocks
        g[y + 4 : y + 9, x : x + 2] = 230
        g[y + 4 : y + 9, x + 4 : x + 6] = 230
    g[int(h * 0.82) : int(h * 0.86), w // 2 : w // 2 + 24 : 3] = 240  # the year counter
    return g


def speaker_frame(w=320, h=180):
    """A soft talking-head band: a smooth gradient with gentle noise."""
    rng = np.random.default_rng(1)
    g = np.tile(np.linspace(40, 110, w), (h, 1)) + rng.normal(0, 2, (h, w))
    return np.clip(g, 0, 255).astype(np.uint8)


BOX = cue_box({"lines": ["temperature changes over", "the last century"]}, 0.915, BASE, W, H)


# ------------------------------------------------------------------------------------------------ measures
def test_a_chart_in_the_band_is_busy_and_illegible_without_a_scrim():
    reg = cs.crop(chart_frame(), BOX)
    raw = cs.legibility(reg, 0.0)
    assert raw["busy"] > cs.SCRIM_BUSY
    assert cs.illegible(raw, cs.SCRIM_BUSY, cs.LEGIBLE_CONTRAST)
    assert not cs.illegible(cs.legibility(reg, cs.SCRIM_OPACITY), cs.SCRIM_BUSY, cs.LEGIBLE_CONTRAST)


def test_a_speaker_band_is_calm_and_legible():
    leg = cs.legibility(cs.crop(speaker_frame(), BOX), 0.0)
    assert leg["busy"] < cs.SCRIM_BUSY
    assert not cs.illegible(leg, cs.SCRIM_BUSY, cs.LEGIBLE_CONTRAST)


def test_scrim_modes():
    assert cs.scrim_for(0.3, {}) == 0.0
    assert cs.scrim_for(0.3, {"scrim": "auto"}) == cs.SCRIM_OPACITY
    assert cs.scrim_for(0.05, {}) == 0.0
    assert cs.scrim_for(None, {}) == 0.0  # not measured: nothing to react to
    assert cs.scrim_for(0.0, {"scrim": "always", "scrim_opacity": 0.4}) == 0.4
    assert cs.scrim_for(0.9, {"scrim": "off"}) == 0.0
    assert cs.scrim_for(0.1, {"scrim": "auto", "scrim_busy": 0.08}) == cs.SCRIM_OPACITY


def test_a_cue_over_broll_is_sampled_at_its_start_middle_and_end():
    assert cs.sample_times(1.0, 3.0, []) == [2.0]
    assert cs.sample_times(1.0, 3.0, [(2.5, 9.0)]) == [1.2, 2.0, 2.8]


def test_composite_activity_reads_the_broll_under_the_cue():
    frame_at = lambda t: chart_frame() if t >= 5.0 else speaker_frame()  # noqa: E731
    act = cs.composite_activity(frame_at, [(5.0, 9.0)])
    assert act(1.0, 2.0, BOX)["busy"] < cs.SCRIM_BUSY
    assert act(5.5, 7.0, BOX)["busy"] > cs.SCRIM_BUSY
    assert act(4.0, 5.6, BOX)["busy"] > cs.SCRIM_BUSY  # the B-roll starts inside the cue: its end sample sees it


# ------------------------------------------------------------------------------------------------ captions stage
def test_band_placement_records_busy_and_the_scrim_follows_it():
    cues = [{"t0": 0.0, "t1": 1.5, "text": "a calm cue"}, {"t0": 5.5, "t1": 7.0, "text": "a cue over the chart"}]
    act = cs.composite_activity(lambda t: chart_frame() if t >= 5.0 else speaker_frame(), [(5.0, 9.0)])
    placed = place_cues(cues, None, [], act, BASE, W, H)
    assert {p["baseline"] for p in placed} == {0.915}  # the baseline never moves
    assert [cs.scrim_for(p["busy"], BASE | {"scrim": "auto"}) > 0 for p in placed] == [False, True]


def _words(text, start=0.0, step=0.3):
    return [[round(start + i * step, 3), round(start + i * step + 0.25, 3), w] for i, w in enumerate(text.split())]


def test_build_subs_draws_a_rounded_scrim_behind_a_scrim_cue_only():
    ws = _words("The first cue sits on the speaker.") + _words("The second sits on a chart.", start=4.0)
    chunks = chunk_words(ws, 32, 2)
    assert len(chunks) == 2
    rules = Reading()
    recs = cue_records(chunks, [], 32, 2, rules)
    placed = [
        {"baseline": 0.915, "box": cue_box({"text": r["text"]}, 0.915, BASE, W, H), "style": "plain", "scrim": s}
        for r, s in zip(recs, (0.0, 0.55))
    ]
    subs = build_subs(chunks, CFG, W, H, placed, rules)
    shapes = [e for e in subs.events if "\\p1" in e.text]
    assert len(shapes) == 1
    sh = shapes[0]
    assert sh.layer == 0 and all(e.layer == 1 for e in subs.events if e is not sh)
    assert "\\1a&H73&" in sh.text and " b " in sh.text  # 55 % opaque, rounded corners (bezier)
    text_ev = [e for e in subs.events if e is not sh and "second" in e.text]
    assert sh.start == text_ev[0].start and sh.end == text_ev[-1].end


def test_back_to_back_scrim_cues_never_blink_between_them():
    ws = _words("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen", step=0.35)
    chunks = chunk_words(ws, 16, 1)
    assert len(chunks) >= 3
    rules = Reading()
    recs = cue_records(chunks, [], 16, 1, rules)
    placed = [
        {"baseline": 0.915, "box": cue_box({"text": r["text"]}, 0.915, BASE, W, H), "style": "plain", "scrim": 0.55} for r in recs
    ]
    subs = build_subs(chunks, CFG, W, H, placed, rules)
    shapes = sorted((e for e in subs.events if "\\p1" in e.text), key=lambda e: e.start)
    assert len(shapes) == len(chunks)
    for a, b in zip(shapes, shapes[1:]):
        if b.start - a.end < 200:  # back-to-back cues
            assert a.end == b.start


@pytest.mark.parametrize(
    "look", [{}, {"highlight": "spoken"}, {"highlight": "both", "accent_words": ["two"]}, {"show": "word"}], ids=str
)
def test_a_caption_plate_is_never_empty_between_back_to_back_cues(look):
    """#542: the scrim runs on over the gap between two chained cues, so the outgoing words stay on it too."""
    ws = _words("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen", step=0.35)
    chunks = chunk_words(ws, 16, 1)
    rules = Reading()
    recs = cue_records(chunks, [], 16, 1, rules)
    assert any(b["t0"] > a["t1"] for a, b in zip(recs, recs[1:]))  # the cue files keep their gap

    def subs(scrim):
        box = lambda r: cue_box({"text": r["text"]}, 0.915, BASE, W, H)  # noqa: E731
        placed = [{"baseline": 0.915, "box": box(r), "style": "plain", "scrim": scrim} for r in recs]
        return build_subs(chunks, {"captions": BASE | look, "brand": {}}, W, H, placed, rules).events

    events = subs(0.55)
    text = sorted((e.start, e.end) for e in events if "\\p1" not in e.text)
    assert len(text) >= len(chunks) >= 3
    for plate in (e for e in events if "\\p1" in e.text):
        at = plate.start
        for a, b in text:
            if a <= at < b:
                at = b
        assert at >= plate.end, f"empty plate at {at} ms of {plate.start}-{plate.end}"
    assert all(a[1] <= b[0] for a, b in zip(text, text[1:]))  # never two cues at once
    bare_text = sorted((e.start, e.end) for e in subs(0.0))
    assert any(b[0] > a[1] for a, b in zip(bare_text, bare_text[1:]))  # without a plate the gap stays


# ------------------------------------------------------------------------------------------------ qa gates
def _cue(t0, t1, scrim=0.0):
    return {"t0": t0, "t1": t1, "baseline": 0.915, "box": list(BOX), "style": "plain"} | ({"scrim": scrim} if scrim else {})


def test_legibility_gate_fails_a_cue_on_burned_in_broll_graphics_without_a_scrim():
    from rushes.stages.qa import caption_legibility_check

    frame_at = lambda t: chart_frame() if t >= 5.0 else speaker_frame()  # noqa: E731
    cues = [_cue(0.0, 2.0), _cue(5.5, 7.5)]
    ok, info = caption_legibility_check(cues, frame_at, [(5.0, 9.0)], cs.SCRIM_BUSY, cs.LEGIBLE_CONTRAST)
    assert ok is False and [b["t0"] for b in info["illegible"]] == [5.5]
    cues[1]["scrim"] = cs.SCRIM_OPACITY
    ok, info = caption_legibility_check(cues, frame_at, [(5.0, 9.0)], cs.SCRIM_BUSY, cs.LEGIBLE_CONTRAST)
    assert ok is True and info["illegible"] == []


def test_legibility_gate_is_absent_without_a_picture():
    from rushes.stages.qa import caption_legibility_check

    ok, info = caption_legibility_check([_cue(0.0, 1.0)], lambda t: None, [], 0.12, 3.0)
    assert ok is None and "note" in info


def _cues(chunks):
    return [{"t0": c[0][0], "t1": c[-1][1], "word_t0": c[0][0], "text": " ".join(w[2] for w in c)} for c in chunks]


def test_sentences_gate_fails_a_cue_that_runs_into_the_next_sentence():
    """The reviewed defects: a full stop inside a cue, and a capitalised opener the recogniser left without one."""
    from rushes.stages.qa import caption_sentences_check

    ws = _words("the valley has seen. The old rivers were only about ten metres deep") + _words(
        "with clear results And people moved away.", start=5.0
    )
    bad = [ws[:9], ws[9:13], ws[13:17], ws[17:]]  # "... seen. The old rivers were" / ... / "results And people moved"
    ok, info = caption_sentences_check(_cues(bad), ws)
    assert ok is False
    assert [b["at"] for b in info["crossing"]] == ["The", "And"]
    good = chunk_words(ws, 32, 2)
    assert caption_sentences_check(_cues(good), ws)[0] is True


def test_sentences_gate_uses_the_transcript_sentence_starts():
    from rushes.stages.captions import _wk
    from rushes.stages.qa import caption_sentences_check

    ws = _words("these are large changes for the planet and we are seeing them")
    k = [w[2] for w in ws].index("planet") + 1
    one = _cues([ws[: k + 3], ws[k + 3 :]])
    assert caption_sentences_check(one, ws)[0] is True  # nothing in the words says a sentence starts there
    assert caption_sentences_check(one, ws, {_wk(ws[k])})[0] is False
    assert caption_sentences_check(_cues(chunk_words(ws, 32, 2, starts=[k])), ws, {_wk(ws[k])})[0] is True


def test_sentences_gate_allows_names_I_restarts_and_overrides():
    from rushes.stages.qa import caption_sentences_check

    ws = _words("so then I told Maria and And she agreed.")
    assert caption_sentences_check(_cues([ws]), ws)[0] is True
    cue = _cues([ws])[0] | {"text": "An editor's own words. Two sentences."}
    ok, info = caption_sentences_check([cue], ws)
    assert ok is True and info["cues"] == 0


def test_sample_run_passes_both_gates(sample_run):
    from .conftest import has_ffmpeg

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    qa = json.loads((sample_run.out / "out" / "qa.json").read_text())
    assert qa["gates"].get("caption_sentences") is True
    assert qa["gates"].get("caption_legibility", True) is True


def test_a_caption_after_a_clip_is_not_measured_as_one_over_it():
    # caption times are whole milliseconds: the clip that ends at 12.033333 is over at 12.033
    from rushes.caption_scrim import sample_times

    assert sample_times(12.033, 13.033, [(10.0, 12.033333)]) == [12.533]
    assert len(sample_times(12.0, 13.0, [(10.0, 12.033333)])) == 3
