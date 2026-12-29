"""#46: captions follow the edited words: the words that survive the EDL's pieces and its word-level trims, never the
raw transcript. Property: for random takes, EDLs and trims, every caption word is a kept word, in take order, each
kept word is shown once, and every cue's source range (w0..w1) holds exactly its words and no removed word."""

import pysubs2
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.stages.captions import (
    Reading,
    apply_overrides,
    bare,
    chunk_spans,
    chunk_words,
    clean_caption_chunks,
    cue_records,
    cue_times,
    output_words,
    remove_filler_commas,
    resolved_transcript_language,
    source_indices,
)
from rushes.timeline import frame_pieces, from_dicts, words_in_pieces

VOCAB = ["so", "the", "warming", "and", "it", "but", "turns", "out", "that", "if", "you", "look", "um", "data", "is"]


def test_clean_verbatim_only_collapses_eligible_immediate_repeats():
    words = [
        {"i": i, "w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2}
        for i, w in enumerate("And And then um I started, I finished.".split())
    ]
    chunks = [[[w["t0"], w["t1"], w["w"]] for w in words]]
    cleaned, spans = clean_caption_chunks(chunks, list(range(len(words))), words)
    assert [w[2] for w in cleaned[0]] == ["And", "then", "um", "I", "started,", "I", "finished."]
    assert [(w[0], w[1]) for w in cleaned[0]] == [(words[i]["t0"], words[i]["t1"]) for i in (1, 2, 3, 4, 5, 6, 7)]
    assert spans == [(0, 7)]  # edits.json still addresses the original cue
    assert cleaned[0][0][0] == 0.3


def test_clean_verbatim_keeps_a_single_filler_cue():
    words = [{"i": 0, "w": "um", "t0": 0.0, "t1": 0.2}]
    chunks = [[[0.0, 0.2, "Um."]]]
    cleaned, spans = clean_caption_chunks(chunks, [0], words)
    assert cleaned == chunks and spans == [(0, 0)]


def test_clean_verbatim_respects_grammatical_doubles_and_caption_override_text():
    words = [{"i": i, "w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate("had had Go go now".split())]
    chunks = [[[w["t0"], w["t1"], w["w"]] for w in words]]
    overrides = [{"t": 0.0, "text": "Go go exactly as written"}]
    cleaned, spans = clean_caption_chunks(chunks, list(range(5)), words, overrides=overrides)
    changed, changed_spans = apply_overrides(cleaned, list(range(5)), words, overrides, spans=spans)
    assert [w[2] for w in changed[0]] == ["Go", "go", "exactly", "as", "written"]
    assert changed_spans == [(0, 4)]


def _clean_words(texts, times=None, *, chunks=None, cuts=(), lang="en"):
    times = times or [(i * 0.3, i * 0.3 + 0.2) for i in range(len(texts))]
    words = [{"i": i, "w": w, "t0": t0, "t1": t1} for i, (w, (t0, t1)) in enumerate(zip(texts, times))]
    tokens = [[t0, t1, w] for w, (t0, t1) in zip(texts, times)]
    chunks = chunks or [tokens]
    cleaned, _ = clean_caption_chunks(chunks, list(range(len(words))), words, cuts=cuts, lang=lang)
    return cleaned


def test_clean_verbatim_keeps_repeat_after_sentence_end():
    cleaned = _clean_words(["And.", "And", "then", "continue."])
    assert [w[2] for w in cleaned[0]] == ["And.", "And", "then", "continue."]


@pytest.mark.parametrize("ending", ['And."', "And?)", "And!]", "And.’"])
def test_clean_verbatim_keeps_repeat_after_sentence_end_before_closing_punctuation(ending):
    cleaned = _clean_words([ending, "And", "then."])
    assert [w[2] for w in cleaned[0]] == [ending, "And", "then."]


def test_clean_verbatim_keeps_repeat_after_standalone_sentence_punctuation():
    cleaned = _clean_words(["And", ".", "And", "then."])
    assert [w[2] for w in cleaned[0]] == ["And", ".", "And", "then."]


def test_clean_verbatim_collapses_short_repeat_inside_a_sentence():
    cleaned = _clean_words(["Please", "and", "and", "then", "continue."])
    assert [w[2] for w in cleaned[0]] == ["Please", "and", "then", "continue."]


def test_clean_verbatim_keeps_punctuated_filler():
    texts = ["Go", "um.", "Go", "now."]
    words = [{"i": i, "w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(texts)]
    chunks = [[[w["t0"], w["t1"], w["w"]] for w in words]]
    cleaned, _ = clean_caption_chunks(chunks, list(range(len(words))), words)

    assert [w[2] for w in cleaned[0]] == texts


@pytest.mark.parametrize("middle", ['um."', "um?)", "."])
def test_clean_verbatim_keeps_filler_and_repeat_around_sentence_punctuation(middle):
    texts = ["Go", middle, "Go", "now."]
    cleaned = _clean_words(texts)
    assert [w[2] for w in cleaned[0]] == texts


@pytest.mark.parametrize(
    ("texts", "lang"),
    [
        (["Go,", "go!"], "en"),
        (["Go...", "go", "now."], "en"),
        (["And,", "and", "continue."], "en"),
        (["And...", "and", "continue."], "en"),
        (["行く。", "行く", "今。"], "ja"),
        ("People who work work hard.".split(), "en"),
        ("Weil Fliegen fliegen koennen.".split(), "de"),
        ("I had had enough.".split(), "en"),
        ("I know that that works.".split(), "en"),
        ("Sign in in Chrome.".split(), "en"),
        ("Leave it on on Monday.".split(), "en"),
        ("What is that for for this test?".split(), "en"),
        ("It is so so good.".split(), "en"),
        ("What makes you you is your integrity.".split(), "en"),
        ("Oh my my look at that.".split(), "en"),
    ],
)
def test_clean_verbatim_keeps_review_round_5_and_6_words(texts, lang):
    cleaned = _clean_words(texts, lang=lang)
    assert [w[2] for w in cleaned[0]] == texts


@pytest.mark.parametrize("texts", [["and", "and"], ["the", "the"], ["I", "I"]])
def test_clean_verbatim_collapses_closed_list_stutters(texts):
    cleaned = _clean_words(texts)
    assert [w[2] for w in cleaned[0]] == [texts[0]]


def test_resolved_transcript_language_uses_detection_only_for_auto():
    assert resolved_transcript_language("en-US", {"language": "ja"}) == "en"
    assert resolved_transcript_language("de", {"language": "en"}) == "de"
    assert resolved_transcript_language("auto", {"language": "en"}) == "en"
    assert resolved_transcript_language("auto", {"language": "ja"}) == "ja"
    assert resolved_transcript_language("auto", {}) == ""


def test_auto_collapses_only_when_transcribe_detected_english():
    english = resolved_transcript_language("auto", {"language": "en"})
    japanese = resolved_transcript_language("auto", {"language": "ja"})
    assert [w[2] for w in _clean_words(["and", "and"], lang=english)[0]] == ["and"]
    assert [w[2] for w in _clean_words(["and", "and"], lang=japanese)[0]] == ["and", "and"]


def test_clean_verbatim_keeps_non_immediate_repeat_around_a_filler():
    texts = ["and", "um", "and"]
    words = [{"i": i, "w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(texts)]
    chunks = [[[w["t0"], w["t1"], w["w"]] for w in words]]
    cleaned, _ = clean_caption_chunks(chunks, list(range(len(words))), words)

    assert [w[2] for w in cleaned[0]] == ["and", "um", "and"]


def test_clean_verbatim_keeps_punctuated_filler_between_repeated_words():
    texts = ["and", "um,", "and"]
    cleaned = _clean_words(texts)
    assert [w[2] for w in cleaned[0]] == ["and", "um,", "and"]


def test_clean_verbatim_keeps_false_start_between_repeated_words():
    texts = ["Go", "well", "Go"]
    words = [{"i": i, "w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(texts)]
    chunks = [[[w["t0"], w["t1"], w["w"]] for w in words]]
    cleaned, _ = clean_caption_chunks(chunks, list(range(len(words))), words)

    assert [w[2] for w in cleaned[0]] == ["Go", "well", "Go"]


def test_clean_verbatim_keeps_repeat_across_an_edit_cut():
    cleaned = _clean_words(["And", "and", "continue."], cuts=(0.25,))
    assert [w[2] for w in cleaned[0]] == ["And", "and", "continue."]


def test_clean_verbatim_keeps_repeat_after_a_long_pause():
    cleaned = _clean_words(["And", "and", "continue."], times=[(0.0, 0.2), (0.51, 0.7), (0.8, 1.0)])
    assert [w[2] for w in cleaned[0]] == ["And", "and", "continue."]


def test_clean_verbatim_keeps_cue_timing_when_nothing_is_dropped():
    tokens = [[0.0, 0.2, "And"], [0.3, 0.5, "and"], [0.6, 0.8, "later."]]
    chunks = [[tokens[0]], tokens[1:]]
    cleaned = _clean_words([w[2] for w in tokens], times=[(w[0], w[1]) for w in tokens], chunks=chunks)
    assert cleaned == chunks
    assert cue_times(cleaned) == cue_times(chunks)


@pytest.fixture
def caption_take(tmp_path):
    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    take, out = tmp_path / "take", tmp_path / "out"
    take.mkdir()
    profile = load(
        "base",
        hardware="cpu",
        overrides=[
            "transcribe.language=en",
            "captions.place=off",
            "render.width=640",
            "render.height=360",
            "captions.clean_repeats=true",
        ],
    )
    ctx = Ctx(take=take, outdir=out, profile=profile)
    words = [
        {"i": 0, "w": "And", "t0": 0.0, "t1": 0.2},
        {"i": 1, "w": "And", "t0": 0.3, "t1": 0.5},
        {"i": 2, "w": "then", "t0": 0.6, "t1": 0.8},
        {"i": 3, "w": "look.", "t0": 0.9, "t1": 1.2},
    ]
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(
        ctx.w("ingest.json"),
        "ingest",
        {"main": str(take / "missing.mp4"), "duration": 2.0, "width": 640, "height": 360, "fps": 30.0},
    )
    write_artifact(
        ctx.w("edl.json"),
        "edl",
        {
            "engine": "words",
            "fps": 30.0,
            "out_fps": 30.0,
            "source": str(take / "missing.mp4"),
            "pieces": [{"rush": "main", "src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "f0": 0, "f1": 60}],
            "runtime": 2.0,
            "source_duration": 2.0,
            "cut_sentences": [],
            "kept_sentences": [0],
            "chapters": [],
            "reject": [],
            "warnings": [],
        },
    )
    write_artifact(
        ctx.w("trims.json"),
        "trims",
        {
            "timing": "sidecar",
            "kinds": [],
            "items": [
                {
                    "anchor": "trim:main:0-200",
                    "id": "trim:0000000000",
                    "rush": "main",
                    "reason": "repeat",
                    "w0": 0,
                    "w1": 0,
                    "t0": 0.0,
                    "t1": 0.2,
                    "words": ["And"],
                    "action": "keep",
                    "why": "profile",
                }
            ],
        },
    )
    return ctx


def test_highlight_follows_voice_after_pause_only(caption_take):
    import numpy as np
    import soundfile as sf

    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.captions import captions

    ctx = caption_take
    words = [
        {"i": 0, "w": "Wait.", "t0": 0.0, "t1": 0.4},
        {"i": 1, "w": "Go", "t0": 1.2, "t1": 1.5},
        {"i": 2, "w": "now.", "t0": 1.5, "t1": 1.9},
    ]
    write_artifact(ctx.w("words.json"), "words", words)
    originals = [ctx.w(name) for name in ("words.json", "edl.json")]
    before = [p.read_bytes() for p in originals]
    voice = np.zeros(32000)
    voice[:6400] = voice[16000:30400] = 0.1
    sf.write(ctx.w("voice.wav"), voice, 16000)

    captions(ctx)

    events = [e for e in pysubs2.load(str(ctx.w("captions.ass"))) if e.layer == 1]
    assert [e.start for e in events] == pytest.approx([0, 1000, 1500], abs=10)
    assert [p.read_bytes() for p in originals] == before
    assert read_artifact(ctx.w("words_out.json"), "words_out")[1][0] == 1.2


@pytest.mark.parametrize("mode", ["running", "emphasis"])
def test_subtitle_tracks_follow_the_intro(caption_take, mode):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.captions import captions

    ctx = caption_take
    ctx.profile.values["captions.mode"] = mode
    words = read_artifact(ctx.w("words.json"), "words")
    for word, text in zip(words, "We saved 42 percent.".split()):
        word["w"] = text
    write_artifact(ctx.w("words.json"), "words", words)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    for intro in (0, 2):
        write_artifact(ctx.w("edl.json"), "edl", edl | {"master_offset_s": intro})
        captions(ctx)
        tracks = [pysubs2.load(str(ctx.o(f"captions.{ext}"))) for ext in ("srt", "vtt")]
        if not intro:
            times = [(e.start, e.end) for e in tracks[0]]
            assert times
            burned = ctx.w("captions.ass").read_bytes()
        assert ctx.w("captions.ass").read_bytes() == burned
        for track in tracks:
            assert [(e.start, e.end) for e in track] == [(a + intro * 1000, b + intro * 1000) for a, b in times]


def test_caption_stage_uses_clean_text_for_ass_srt_vtt_and_shared_transcript(caption_take):
    import json

    from rushes.artifacts import read_artifact
    from rushes.stages.captions import captions

    ctx = caption_take
    captions(ctx)
    expected = "And then look."
    assert {e.plaintext for e in pysubs2.load(str(ctx.w("captions.ass"))) if e.layer == 1} == {expected}
    assert expected in ctx.o("captions.srt").read_text(encoding="utf-8") and expected in ctx.o("captions.vtt").read_text(
        encoding="utf-8"
    )
    assert [w[2] for w in read_artifact(ctx.w("words_out.json"), "words_out")] == ["And", "then", "look."]
    [cue] = json.loads(ctx.w("captions.json").read_text(encoding="utf-8"))["cues"]
    assert cue["text"] == expected and cue["t0"] == 0.3 and cue["word_t0"] == 0.3


@pytest.mark.parametrize("opens_at", [None, 33], ids=["never", "one_size"])
def test_a_character_without_a_usable_font_never_ends_the_captions(caption_take, monkeypatch, opens_at):
    """The step ended with "invalid pixel size" on a Mac for an emoji, whose font there opens at a few sizes only."""
    from pathlib import Path
    from types import SimpleNamespace

    from PIL import ImageFont

    from rushes import coretext, fonts
    from rushes.artifacts import write_artifact
    from rushes.stages.captions import captions

    real, broken, asked = ImageFont.truetype, Path("broken.ttf"), []

    def truetype(font, size=10, *a, **k):
        if Path(str(font)) != broken:
            return real(font, size, *a, **k)
        asked.append(size)
        if size != opens_at:
            raise OSError("invalid pixel size")
        return SimpleNamespace(getmask=lambda c: b"none" if c == "\U0010ffff" else c.encode())

    ctx = caption_take
    words = [
        {"i": 0, "w": "Well", "t0": 0.0, "t1": 0.4},
        {"i": 1, "w": "done", "t0": 0.4, "t1": 0.8},
        {"i": 2, "w": "🙂.", "t0": 0.8, "t1": 1.2},
    ]
    write_artifact(ctx.w("words.json"), "words", words)
    caches = (fonts.covering_font, fonts.supports, fonts._probe)
    with monkeypatch.context() as m:
        m.setattr(ImageFont, "truetype", truetype)
        m.setattr(fonts, "_candidates", lambda *_a: (broken,))
        m.setattr(coretext, "width", lambda *_a: None)
        for cache in caches:
            cache.cache_clear()
        captions(ctx)
    for cache in caches:
        cache.cache_clear()
    assert asked
    assert any("🙂" in e.plaintext for e in pysubs2.load(str(ctx.w("captions.ass"))))


def test_a_caption_file_that_is_no_longer_wanted_goes_away(caption_take):
    """`rushes publish` uploads the one that is there."""
    from rushes.stages.captions import captions

    captions(caption_take)
    caption_take.profile.values |= {"captions.srt": False, "captions.vtt": False}
    captions(caption_take)
    assert not caption_take.o("captions.srt").exists() and not caption_take.o("captions.vtt").exists()


@settings(max_examples=100, deadline=None)
@given(st.lists(st.sampled_from(["and", "the", "look", "work", "had", "that"]), min_size=1, max_size=40))
def test_only_closed_list_immediate_duplicates_collapse(tokens):
    words = [{"i": i, "w": w, "t0": i * 0.2, "t1": i * 0.2 + 0.1} for i, w in enumerate(tokens)]
    chunks = [[[(i * 0.2), (i * 0.2 + 0.1), w] for i, w in enumerate(tokens)]]
    cleaned, _ = clean_caption_chunks(chunks, list(range(len(words))), words)
    shown = [bare(w[2]) for chunk in cleaned for w in chunk]
    assert shown
    assert all(a != b or a not in {"and", "the"} for a, b in zip(shown, shown[1:]))


@st.composite
def edits(draw):
    n = draw(st.integers(4, 60))
    t, words = 0.3, []
    for i in range(n):
        d = draw(st.sampled_from([0.06, 0.12, 0.2, 0.35, 0.5]))
        w = draw(st.sampled_from(VOCAB)) + draw(st.sampled_from(["", "", "", ",", "."]))
        words.append({"i": i, "w": w, "t0": round(t, 3), "t1": round(t + d, 3)})
        t += d + draw(st.sampled_from([0.0, 0.05, 0.15, 0.4, 0.9, 2.0]))
    # kept spans: runs of words (a cut between runs), each padded into the pause around it, never into a cut word
    kept = [draw(st.booleans()) or i == 0 for i in range(n)]
    spans, k = [], 0
    while k < n:
        if not kept[k]:
            k += 1
            continue
        j = k
        while j + 1 < n and kept[j + 1]:
            j += 1
        lo = words[k - 1]["t1"] + 0.01 if k else 0.0
        hi = words[j + 1]["t0"] - 0.01 if j + 1 < n else words[j]["t1"] + 0.5
        spans.append([max(lo, words[k]["t0"] - 0.1), min(hi, words[j]["t1"] + 0.1)])
        k = j + 1
    # word-level trims inside the kept spans: the removal (cut0..cut1) covers the words, the join closes it
    trimmed = set()
    for i in range(1, n - 1):
        if kept[i] and kept[i - 1] and kept[i + 1] and draw(st.integers(0, 5)) == 0:
            trimmed.add(i)
    cuts = sorted((words[i - 1]["t1"] + 0.005, words[i + 1]["t0"] - 0.005) for i in trimmed)
    parts = []
    for a, b in spans:
        cur = [(a, b)]
        for c0, c1 in cuts:
            cur = [p for x, y in cur for p in ([(x, c0), (c1, y)] if x < c0 and c1 < y else [(x, y)]) if p[1] - p[0] > 1e-3]
        parts += cur
    fps = draw(st.sampled_from([23.976, 25.0, 29.97, 30.0]))
    pieces = [vars(p) for p in frame_pieces(parts, fps)]
    lim = draw(st.sampled_from([(18, 2), (32, 1), (42, 1)]))
    return words, pieces, trimmed, fps, lim


def _kept_indices(words, pieces, trimmed):
    ps = from_dicts(pieces)
    return [w["i"] for w in words if w["i"] not in trimmed and words_in_pieces([w], ps)]


@settings(max_examples=300, deadline=None)
@given(edits())
def test_captions_show_only_the_edited_words_in_order(e):
    words, pieces, trimmed, fps, (max_chars, lines) = e
    ow = output_words(words, pieces, trimmed)
    src = source_indices(words, pieces, trimmed)
    remove_filler_commas(ow, src, words, trimmed, [])
    kept = _kept_indices(words, pieces, trimmed)
    assert src == kept and len(ow) == len(kept)
    ps = from_dicts(pieces, fps)
    rules = Reading(fps=fps)
    runtime = ps[-1].out1
    chunks = chunk_words(ow, max_chars, lines, rules, [p.out1 for p in ps[:-1]], runtime)
    chunks, spans = apply_overrides(chunks, src, words, [])
    shown = [bare(x[2]) for c in chunks for x in c]
    assert shown == [bare(words[i]["w"]) for i in kept]  # every caption word is a kept word, in order, once
    recs = cue_records(chunks, src, max_chars, lines, rules, runtime, spans=spans)
    pos = {i: k for k, i in enumerate(kept)}
    for c, r in zip(chunks, recs):
        assert r["w0"] in pos and r["w1"] in pos  # a cue starts and ends on kept words
        inside = [i for i in kept if r["w0"] <= i <= r["w1"]]
        assert [bare(x[2]) for x in c] == [bare(words[i]["w"]) for i in inside]
        assert len(c) == len(inside)  # no removed word between w0 and w1 is shown (a trim join stays a join)


def test_a_trim_before_a_cue_does_not_shift_its_source_words():
    """captions.json ``w0``/``w1`` (the review pack's caption anchors and the edits.json overrides' key) name the
    cue's own words when a word-level trim removed a word inside a kept piece."""
    words = [
        {"i": 0, "w": "and", "t0": 1.0, "t1": 1.2},
        {"i": 1, "w": "um", "t0": 1.3, "t1": 1.6},
        {"i": 2, "w": "it", "t0": 1.7, "t1": 1.8},
        {"i": 3, "w": "turns", "t0": 1.9, "t1": 2.2},
        {"i": 4, "w": "out.", "t0": 2.3, "t1": 2.6},
        {"i": 5, "w": "Then", "t0": 5.0, "t1": 5.3},
        {"i": 6, "w": "more.", "t0": 5.4, "t1": 5.8},
    ]
    pieces = [vars(p) for p in frame_pieces([(0.9, 1.25), (1.65, 2.7), (4.9, 6.0)], 30.0)]
    src = source_indices(words, pieces, {1})
    assert src == [0, 2, 3, 4, 5, 6]
    ow = output_words(words, pieces, {1})
    recs = cue_records(chunk_words(ow, 32, 1), src, 32, 1)
    assert [(r["text"], r["w0"], r["w1"]) for r in recs] == [("And it turns out.", 0, 4), ("Then more.", 5, 6)]


def test_saved_override_with_the_legacy_shifted_anchor_still_applies():
    """Before trimmed words were removed from source indices, a saved override after a filler trim used the source
    time of an earlier word. Correct anchors win, but that old anchor remains a compatibility fallback."""
    words = [
        {"i": 0, "w": "Start.", "t0": 1.0, "t1": 1.2},
        {"i": 1, "w": "um", "t0": 1.3, "t1": 1.5},
        {"i": 2, "w": "Second", "t0": 3.0, "t1": 3.2},
        {"i": 3, "w": "caption", "t0": 3.3, "t1": 3.6},
        {"i": 4, "w": "here.", "t0": 3.7, "t1": 4.0},
    ]
    pieces = [vars(p) for p in frame_pieces([(0.9, 1.6), (2.9, 4.1)], 30.0)]
    ow = output_words(words, pieces, {1})
    chunks = chunk_words(ow, 12, 1)
    corrected = source_indices(words, pieces, {1})
    legacy = source_indices(words, pieces)
    assert chunk_spans(chunks, corrected)[1][0] == 2
    assert chunk_spans(chunks, legacy)[1][0] == 1
    changed, spans = apply_overrides(
        chunks,
        corrected,
        words,
        [{"t": words[1]["t0"], "text": "Saved legacy text"}],
        legacy_src_idx=legacy,
    )
    recs = cue_records(changed, corrected, 12, 1, spans=spans)
    assert recs[1]["text"].replace("\n", " ") == "Saved legacy text"
    assert (recs[1]["w0"], recs[1]["w1"]) == (2, 3)
    preferred, preferred_spans = apply_overrides(
        chunks,
        corrected,
        words,
        [
            {"t": words[1]["t0"], "text": "Old anchor"},
            {"t": words[2]["t0"], "text": "Correct anchor"},
        ],
        legacy_src_idx=legacy,
    )
    preferred_recs = cue_records(preferred, corrected, 12, 1, spans=preferred_spans)
    assert preferred_recs[1]["text"].replace("\n", " ") == "Correct anchor"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("climate, uh, with our fossil fuel emissions", "Climate with our fossil fuel emissions."),
        ("temperature, uh, over time", "Temperature over time."),
        ("other temperature changes, uh, that the planet has seen", "Other temperature changes that the planet has seen."),
        ("The last ice ages, uh, were only about", "The last ice ages were only about."),
        ("people are being, uh, impacted very directly", "People are being impacted very directly."),
        ("emissions, uh, for centuries now", "Emissions for centuries now."),
        ("We saw, um, the change", "We saw the change."),
        ("my parents, uh, the teachers", "My parents, the teachers."),
        ("We saw, er, erm, the change", "We saw the change."),
        (
            "in heat waves, uh, in intense rainfall, uh, in sea level rise",
            "In heat waves, in intense rainfall, in sea level rise.",
        ),
        ("It changed, uh, but we stayed", "It changed, but we stayed."),
        ("It changed, uh, because we left", "It changed, because we left."),
        ("Well, uh, the planet", "Well, the planet."),
        ("Please, Alex, uh, have a seat", "Please, Alex, have a seat."),
        ("Ages? uh, were they", "Ages? Were they."),
        ("Ages. uh, were they", "Ages. Were they."),
        ("The ages, uh, perhaps", "The ages, perhaps."),
        ("When it rains, uh, the road floods", "When it rains, the road floods."),
        ("And when it rains, uh, the road floods", "And when it rains, the road floods."),
        ("In 2020, uh, the planet warmed", "In 2020, the planet warmed."),
        ("At the end, uh, that was it", "At the end, that was it."),
        ("Tell me, uh, do you see it", "Tell me, do you see it."),
    ],
)
def test_only_phrase_internal_filler_commas_go(source, expected):
    words = [{"w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(source.split())]
    pieces = [vars(p) for p in frame_pieces([(0, 10)], 30)]
    skipped = {i for i, w in enumerate(words) if bare(w["w"]) in {"uh", "um", "er", "erm"}}
    ow = output_words(words, pieces, skipped)
    remove_filler_commas(ow, source_indices(words, pieces, skipped), words, skipped, [])
    assert " ".join(w[2] for w in ow) == expected
    assert " ".join(w["w"] for w in words) == source


@pytest.mark.parametrize(
    ("language", "reason", "skip", "expected"),
    [
        ("en", "filler", [1, 2], "Ages were short."),
        ("en", "false_start", [1, 2], "Ages, were short."),
        ("de", "filler", [1, 2], "ages, were short."),
        ("en", "filler", [], "Ages, you know, were short."),
    ],
)
def test_filler_trim_in_caption_tracks_and_shorts(caption_take, language, reason, skip, expected):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.captions import captions
    from rushes.stages.shorts import _caption_words

    ctx = caption_take
    ctx.profile.values.update({"transcribe.language": language, "captions.clean_repeats": False})
    words = [{"i": i, "w": w, "t0": i * 0.15, "t1": i * 0.15 + 0.14} for i, w in enumerate("ages, you know, were short.".split())]
    write_artifact(ctx.w("words.json"), "words", words)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["trimmed_words"] = skip
    write_artifact(ctx.w("edl.json"), "edl", edl)
    trims = read_artifact(ctx.w("trims.json"), "trims")
    trims["items"][0].update(reason=reason, w0=1, w1=2, words=["you", "know,"], action="cut" if skip else "keep")
    write_artifact(ctx.w("trims.json"), "trims", trims)
    captions(ctx)
    assert {e.plaintext for e in pysubs2.load(str(ctx.w("captions.ass"))) if e.layer == 1} == {expected}
    assert expected in ctx.o("captions.srt").read_text(encoding="utf-8")
    assert expected in ctx.o("captions.vtt").read_text(encoding="utf-8")
    assert " ".join(w[2] for w in _caption_words(ctx, 0, 2)) == expected
    edit = "ages, were SHORT"
    write_artifact(ctx.take / "edits.json", "edits", {"captions": [{"t": 0.0, "text": edit}]})
    captions(ctx)
    assert edit in ctx.o("captions.srt").read_text(encoding="utf-8")


@pytest.mark.parametrize("ending", ["...", "…", "...”"])
@pytest.mark.parametrize("next_word", ["juicing", "Juicing"])
def test_ellipsis_preserves_recogniser_case(ending, next_word):
    from rushes.stages.captions import cue_sentence_breaks

    text = f"We have been{ending} {next_word} the climate."
    words = [{"w": w, "t0": i * 0.3, "t1": i * 0.3 + 0.2} for i, w in enumerate(text.split())]
    ow = output_words(words, [vars(p) for p in frame_pieces([(0, 3)], 30)])
    assert " ".join(w[2] for w in ow) == text
    assert not cue_sentence_breaks([ow])
    assert chunk_words(ow, 42, 1) == [ow]


@given(
    st.lists(
        st.sampled_from(["ages,", "being,", "the", "climate,", "been...", "over", "were", "impacted", "that", "uh,"]), min_size=2
    ),
)
def test_filler_punctuation_preserves_words_and_times(tokens):
    words = [{"w": w, "t0": i, "t1": i + 0.5} for i, w in enumerate(tokens)]
    skipped = {i for i, token in enumerate(tokens) if token == "uh,"}
    pieces = [vars(p) for p in frame_pieces([(0, len(tokens))], 30)]
    ow = output_words(words, pieces, skipped)
    remove_filler_commas(ow, source_indices(words, pieces, skipped), words, skipped, [])
    assert [(a, b, bare(w)) for a, b, w in ow] == [(i, i + 0.5, bare(w)) for i, w in enumerate(tokens) if i not in skipped]


def test_veto_survives_the_second_caption_cleanup(caption_take):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.captions import captions

    ctx = caption_take
    trims = read_artifact(ctx.w("trims.json"), "trims")
    trims["items"][0]["why"] = "veto"
    write_artifact(ctx.w("trims.json"), "trims", trims)
    captions(ctx)
    assert "And And then look." in ctx.o("captions.srt").read_text(encoding="utf-8")


def test_restart_uses_first_attempt_even_after_a_short_cue():
    from rushes.stages.captions import caption_stream

    words = [
        dict(i=i, w=text, t0=i * 0.25, t1=i * 0.25 + 0.2) for i, text in enumerate("It ended. In the, in the morning.".split())
    ]
    pieces = [vars(p) for p in frame_pieces([(0, 3)], 30)]
    ow, idx, starts = caption_stream(words, {"pieces": pieces, "caption_dropped_words": [2, 3]}, [])
    assert starts == {0.5} and idx == [0, 1, 4, 5, 6]
    assert ow[2] == [0.5, 1.2, "In"]
    rules = Reading(restart_frames=frozenset({15}))
    first, second = cue_times(chunk_words(ow, rules=rules), rules, pictures=[0.6])
    assert second[0] == 0.5 and second[1] >= 1.45
    assert first[1] - first[0] >= 0.25 and first[1] < second[0]


def test_sidecar_joins_reach_all_caption_tracks_and_description(caption_take):
    import json

    from rushes.stages.captions import captions
    from rushes.stages.package import package
    from rushes.stages.transcribe import transcribe

    ctx = caption_take
    ctx.profile.values.update({"package.llm": False, "transcribe.language": "fr"})
    raw = [dict(w=w, t0=i * 0.25, t1=i * 0.25 + 0.2) for i, w in enumerate("L’ été dure 2 ,000 jours.".split())]
    (ctx.take / "transcript.json").write_text(json.dumps(raw), encoding="utf-8")
    transcribe(ctx)
    captions(ctx)
    package(ctx)
    assert {e.plaintext for e in pysubs2.load(str(ctx.w("captions.ass"))) if e.layer == 1} == {"L’été dure 2,000 jours."}
    for path in [
        ctx.w("transcript.txt"),
        ctx.o("captions.srt"),
        ctx.o("captions.vtt"),
        ctx.o("description.txt"),
    ]:
        assert "L’été dure 2,000 jours." in path.read_text(encoding="utf-8")


def test_names_capitals_and_pauses_are_settled_in_every_caption_track(caption_take):
    """#693, end to end through the stage: the title's name corrects "ice sat", and qa's sentence check still agrees."""
    from types import SimpleNamespace

    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.captions import captions
    from rushes.stages.qa import caption_sentences_gate

    ctx = caption_take
    ctx.profile.values.update({"package.title": "What ICESat saw", "transcribe.language": "en"})
    said = "we use the, ice sat data on All the ice."
    words = [{"i": i, "w": w, "t0": i * 0.2, "t1": i * 0.2 + 0.15} for i, w in enumerate(said.split())]
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "w0": 0, "w1": 9, "t0": 0.0, "t1": 1.95, "text": said}])
    captions(ctx)
    expected = "We use the ICESat data on all the ice."

    assert " ".join(e.plaintext for e in pysubs2.load(str(ctx.o("captions.srt")))) == expected
    ow = read_artifact(ctx.w("words_out.json"), "words_out")
    assert " ".join(w[2] for w in ow) == expected
    cues = read_artifact(ctx.w("captions.json"), "captions")["cues"]
    assert (cues[0]["w0"], cues[-1]["w1"]) == (0, 9)
    r = SimpleNamespace(
        art=lambda p, kind, d=None: read_artifact(ctx.outdir / p, kind) if (ctx.outdir / p).exists() else d,
        edl=read_artifact(ctx.w("edl.json"), "edl"),
        **{"ctx": ctx, "fps": 30.0, "words_out": ow, "gates": {}, "info": {}},
    )
    caption_sentences_gate(r)
    assert r.gates["caption_sentences"] is True and r.info["caption_sentences"]["cues"] == len(cues)


def test_a_word_left_out_of_a_caption_leaves_the_times_of_the_others():
    words = [{"i": k, "w": w, "t0": k * 0.5, "t1": k * 0.5 + 0.3} for k, w in enumerate(["the", "weather", "is,", "is", "calm."])]
    chunk = [[w["t0"], w["t1"], w["w"]] for w in words]
    (got,), _ = apply_overrides([chunk], [0, 1, 2, 3, 4], words, [{"t": 0.0, "text": "The weather is calm."}])
    assert got == [[0.0, 0.3, "The"], [0.5, 0.8, "weather"], [1.0, 1.3, "is"], [2.0, 2.3, "calm."]]


@pytest.mark.parametrize("lang", ["es", "pt", "hi", "ar", "id", "ru", "ja", "fr", "ko", "tr", "zh", "de", "it", ""])
def test_only_english_can_hide_a_kept_word(caption_take, lang):
    from rushes.artifacts import read_artifact
    from rushes.stages.captions import caption_stream

    words = read_artifact(caption_take.w("words.json"), "words")
    words[0]["unheard"] = True
    words[-1]["w"] = "nadamos"
    edl = read_artifact(caption_take.w("edl.json"), "edl")
    edl["caption_dropped_words"] = [1]
    ow, src, _ = caption_stream(words, edl, [], lang)
    assert src == [0, 1, 2, 3]
    assert [w[2] for w in ow] == [w["w"] for w in words]


@pytest.mark.parametrize("language, cue", [("es", False), ("es", True), ("ar", True), ("ja", True)])
def test_safe_caption_colour(caption_take, monkeypatch, language, cue):
    from rushes import caption_fonts
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.captions import active_colour, captions
    from rushes.stages.qa import caption_alignment_errors, drawn_cues

    ctx = caption_take
    ctx.profile.values.update({"transcribe.language": language, "captions.highlight": "spoken"})
    monkeypatch.setattr(caption_fonts, "prepare", lambda ctx, cfg, *a: cfg)
    text = {"es": "muy muy fácil", "ar": "الساعة 12:34", "ja": "今日は晴れです。"}[language]
    parts = [text] if cue else text.split()
    words = [dict(w=w, t0=i * 0.4, t1=i * 0.4 + 0.39, i=i, cue=cue) for i, w in enumerate(parts)]
    write_artifact(ctx.w("words.json"), "words", words)
    captions(ctx)
    doc = read_artifact(ctx.w("captions.json"), "captions")
    events = pysubs2.load(str(ctx.w("captions.ass")))
    assert not drawn_cues(events, doc["cues"])
    assert doc["cues"][0]["text"] == text
    assert (doc["highlight"] == "none") == cue
    assert not caption_alignment_errors(
        events,
        read_artifact(ctx.w("words_out.json"), "words_out"),
        "" if cue else active_colour(ctx.profile.section("brand_values")),
        True,
    )
    events[-1].end += 60
    assert drawn_cues(events, doc["cues"])


@pytest.mark.parametrize("override", ["auto", "de"])
def test_confirmed_speech_and_metadata_language_are_independent(caption_take, override):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.package import package

    ctx = caption_take
    ctx.profile.values.update({"package.llm": False, "package.language": override, "transcribe.language": "auto"})
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "confirmed": "fr-CA"})
    package(ctx)
    meta = read_artifact(ctx.o("meta.json"), "meta")
    assert meta["captionLanguage"] == meta["snippet"]["defaultAudioLanguage"] == "fr-CA"
    assert meta["snippet"]["defaultLanguage"] == ("fr-CA" if override == "auto" else "de")
