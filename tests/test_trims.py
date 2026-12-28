"""W1: word-level fillers, repeats and false starts (rushes.trims) and their place in the cut."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import trims
from rushes.timeline import from_dicts, words_in_pieces

FIXTURE = Path(__file__).parent / "fixtures" / "disfluency" / "nasa-interview-take-a.json"


def words_of(spec):
    """spec: [(text, t0, t1)] -> words with indices."""
    return [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(spec)]


def seq(text: str, t: float = 0.5, dur: float = 0.25, gap: float = 0.08):
    out = []
    for tok in text.split():
        out.append((tok, round(t, 3), round(t + dur, 3)))
        t += dur + gap
    return words_of(out)


def detect(words, **kw):
    opts = {"fillers": True, "repeats": True, "false_starts": True}
    opts.update(kw)
    return trims.detect(words, "en", **opts)


# --- lexicon --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lang", "word", "yes"),
    [
        ("en", "uh,", True),
        ("en", "Ummm...", True),
        ("en", "Hmm", True),
        ("en", "erm", True),
        ("en", "um-", True),
        ("en", "umbrella", False),
        ("en", "like", False),
        ("de", "ähm", True),
        ("fr", "euh", True),
        ("es", "eh", True),
        ("it", "ehm", True),
        ("pt", "hum", True),
        ("nl", "ehm", True),
        ("xx", "uh", True),  # unknown language: the English list
    ],
)
def test_filler_lexicon(lang, word, yes):
    assert trims.is_filler(word, lang) is yes


def test_extra_filler_words():
    assert not trims.is_filler("basically", "en")
    assert trims.is_filler("Basically,", "en", extra=("basically",))


# --- detection ------------------------------------------------------------------------------------------------------


def test_detect_filler_repeat_false_start():
    w = seq("So uh, if you are, if you have a weather station, it's the, it's basically the the same.")
    found = detect(w)
    got = [(t["reason"], " ".join(t["words"])) for t in found]
    assert got == [
        ("filler", "uh,"),
        ("false_start", "if you are,"),
        ("false_start", "it's the,"),
        ("repeat", "the"),
    ]
    assert all(t["w0"] <= t["w1"] for t in found)


def test_no_false_start_without_break():
    w = seq("it's cold and it's wet and at those points at all those places")
    assert detect(w) == []


def test_false_start_needs_short_abandoned_run():
    # one restarted word: at most two abandoned words
    assert detect(seq("we went, to the, we went home")) != []
    assert detect(seq("it's a big one, it's fine")) == []


def test_pause_counts_as_break():
    w = words_of(
        [("if", 0.5, 0.6), ("you", 0.7, 0.8), ("are", 0.85, 1.0), ("if", 1.4, 1.5), ("you", 1.6, 1.7), ("have", 1.8, 2.0)]
    )
    assert [t["reason"] for t in detect(w)] == ["false_start"]


def test_grammatical_doubles_are_not_repeats():
    assert detect(seq("what it is is that I had had enough")) == []


def test_switches_select_kinds():
    w = seq("So uh, the the if you are, if you have")
    assert {t["reason"] for t in detect(w, fillers=False)} == {"repeat", "false_start"}
    assert {t["reason"] for t in detect(w, repeats=False, false_starts=False)} == {"filler"}


def test_run_of_fillers_is_one_trim():
    w = seq("and uh um so")
    found = detect(w)
    assert len(found) == 1 and found[0]["words"] == ["uh", "um"]


# --- anchors and ids (R2 recipe) ------------------------------------------------------------------------------------


def test_anchor_and_id_stable():
    assert trims.ms(1.0005) == 1000  # off-centre edge: a half millisecond never rounds up by float noise
    assert trims.ms(1.0006) == 1001
    a = trims.anchor("main", 3.52, 3.79)
    assert a == "trim:main:3520-3790"
    i = trims.decision_id("main", 3.52, 3.79)
    assert i.startswith("trim:") and len(i) == len("trim:") + 10
    assert i == trims.decision_id("main", 3.5200001, 3.79)
    assert i != trims.decision_id("main", 3.53, 3.79)


def test_veto_by_anchor_and_by_id():
    w = seq("So uh, we um go")
    found = detect(w)
    a0 = trims.anchor("main", found[0]["t0"], found[0]["t1"])
    i1 = trims.decision_id("main", found[1]["t0"], found[1]["t1"])
    trims.annotate(found, "main", keep={a0, i1})
    assert [t["why"] for t in found] == ["veto", "veto"]
    assert all(t["action"] == "keep" for t in found)


# --- refine, subtract ----------------------------------------------------------------------------------------------


def envelope(duration: float, loud: list[tuple[float, float]], hop: float = 0.01) -> np.ndarray:
    n = round(duration / hop)
    env = np.full(n, -60.0)
    for a, b in loud:
        env[round(a / hop) : round(b / hop)] = -20.0
    return env


def test_refine_picks_quiet_frame_outside_words():
    # "that" 0.5-0.8, pause, "uh" 1.1-1.5 (spike at 1.45), pause, "if" 2.0-2.2
    w = words_of([("that", 0.5, 0.8), ("uh", 1.42, 1.48), ("if", 2.0, 2.2)])
    env = envelope(3.0, [(0.5, 0.85), (1.1, 1.5), (2.0, 2.2)])
    t = trims.detect(w, "en", fillers=True, repeats=False, false_starts=False)
    trims.annotate(t, "main")
    trims.refine(t, w, env, 0.01, min_gap=0.12, max_pause=0.75)
    c0, c1 = t[0]["cut0"], t[0]["cut1"]
    assert 0.86 <= c0 <= 1.1  # in the pause before the filler's vowel (not at its CTC spike)
    assert 1.5 <= c1 <= 1.94
    assert c0 >= 0.8 + 0.06 and c1 <= 2.0 - 0.06


def test_refine_keeps_tiny_trim_out():
    w = words_of([("a", 0.5, 0.8), ("uh", 0.85, 0.87), ("b", 0.9, 1.2)])
    env = envelope(2.0, [(0.5, 1.2)])
    t = trims.detect(w, "en", fillers=True, repeats=False, false_starts=False)
    trims.annotate(t, "main")
    trims.refine(t, w, env, 0.01, min_gap=0.12, max_pause=0.75, min_trim=0.12)
    assert t[0]["action"] == "keep" and t[0]["why"] in ("min_trim", "tight")


def test_subtract_splits_and_keeps_sids():
    pieces = [{"src0": 0.0, "src1": 5.0, "sids": [0, 1]}, {"src0": 6.0, "src1": 8.0, "sids": [2]}]
    out = trims.subtract(pieces, [(1.0, 1.5), (4.8, 6.5)])
    assert [(p["src0"], p["src1"]) for p in out] == [(0.0, 1.0), (1.5, 4.8), (6.5, 8.0)]
    assert out[0]["sids"] == [0, 1] and out[2]["sids"] == [2]


def test_score_overlap_precision_recall():
    labels = [{"kind": "filler", "t0": 1.0, "t1": 1.3}, {"kind": "false_start", "t0": 2.0, "t1": 3.0}]
    found = [{"reason": "filler", "t0": 1.2, "t1": 1.25}, {"reason": "filler", "t0": 5.0, "t1": 5.2}]
    s = trims.score(found, labels)
    assert s["filler"] == {"tp": 1, "fp": 1, "fn": 0, "precision": 0.5, "recall": 1.0}
    assert s["false_start"]["recall"] == 0.0
    assert s["all"]["tp"] == 1


def test_fixture_is_times_only():
    d = json.loads(FIXTURE.read_text())
    assert len(d["labels"]) == 13
    assert {x["kind"] for x in d["labels"]} == {"filler", "false_start"}
    assert all(set(x) == {"kind", "t0", "t1"} and x["t0"] < x["t1"] for x in d["labels"])


# --- the cut with trims: properties ---------------------------------------------------------------------------------

TOKENS = ["we", "use", "the", "data", "uh", "um", "and", "it", "turns", "out", "if", "you", "have"]


@st.composite
def takes(draw):
    n = draw(st.integers(4, 40))
    t = draw(st.floats(0.0, 0.6))
    spec = []
    for _ in range(n):
        gap = draw(st.sampled_from([0.02, 0.08, 0.15, 0.3, 0.9]))
        dur = draw(st.floats(0.05, 0.6))
        tok = draw(st.sampled_from(TOKENS))
        if draw(st.booleans()) and spec:
            tok += ","
        t += gap
        spec.append((tok, round(t, 3), round(t + dur, 3)))
        t += dur
    return words_of(spec), round(t + 0.5, 3)


def run_cut(words, duration, fps=30.0, unmatched=None):
    from rushes.stages.cut import drop_slivers, merge_small, place, snap
    from rushes.stages.transcribe import sentences_from_words

    E = {"max_pause": 0.75, "pre_roll": 0.25, "post_roll": 0.32, "min_piece": 0.6, "max_cuts_per_min": 99}
    sents = sentences_from_words(words)
    kept = {s["id"] for s in sents}
    rng = np.random.default_rng(len(words))
    env = np.full(round(duration / 0.01) + 1, -60.0) + rng.uniform(0, 3, round(duration / 0.01) + 1)
    for w in words:
        env[round(w["t0"] / 0.01) : round(w["t1"] / 0.01) + 1] = -20.0
    found = trims.detect(words, "en", fillers=True, repeats=True, false_starts=True)
    trims.annotate(found, "main")
    trims.refine(found, words, env, 0.01, min_gap=0.12, max_pause=0.75)
    pieces, removed = trims.apply(words, kept, sents, E, found, duration, unmatched=unmatched)
    forbidden = [(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"]
    pieces = merge_small(pieces, E, forbidden)
    snap(pieces, fps, duration)
    pieces = drop_slivers(pieces, [w for w in words if w["i"] not in removed], fps, duration, forbidden)
    pieces = place(pieces, fps) if pieces else []
    return found, pieces, removed


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(takes())
def test_property_no_cut_inside_kept_word(take):
    words, duration = take
    found, pieces, removed = run_cut(words, duration)
    for p in pieces:
        for b in (p["src0"], p["src1"]):
            for w in words:
                if w["i"] in removed:
                    continue
                assert not (w["t0"] + 1e-6 < b < w["t1"] - 1e-6), (b, w)
    # every kept word is wholly inside one piece
    for w in words:
        if w["i"] not in removed:
            assert any(p["src0"] - 1e-6 <= w["t0"] and w["t1"] <= p["src1"] + 1e-6 for p in pieces), w
    # every removed word is wholly outside the pieces
    for t in found:
        if t["action"] == "cut":
            assert all(p["src1"] <= t["cut0"] + 1.0 / 30 + 1e-6 or p["src0"] >= t["cut1"] - 1.0 / 30 - 1e-6 for p in pieces)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(takes())
def test_property_output_is_sum_of_pieces(take):
    words, duration = take
    _found, pieces, removed = run_cut(words, duration)
    if not pieces:
        return
    total = sum(p["src1"] - p["src0"] for p in pieces)
    assert abs(pieces[-1]["out1"] - total) < 1e-4
    assert sum(p["f1"] - p["f0"] for p in pieces) == round(pieces[-1]["out1"] * 30.0)
    # captions stay in sync: every kept word maps into the output with its own duration, no removed word does
    kept = [w for w in words if w["i"] not in removed]
    out = words_in_pieces(kept, from_dicts(pieces))  # as captions.output_words does with the EDL's trimmed_words
    assert len(out) == len(kept)
    for (t0, t1, text), w in zip(out, kept):
        assert text == w["w"] and abs((t1 - t0) - (w["t1"] - w["t0"])) < 1e-4


# --- the cut stage: trims.json, vetoes, keys off --------------------------------------------------------------------

SPEECH = [
    ("So", 0.50, 0.70),
    ("the", 0.78, 0.90),
    ("way", 0.95, 1.20),
    ("uh,", 1.85, 1.90),  # CTC-style spike at the end of a 1.45-1.92 vowel
    ("we", 2.30, 2.45),
    ("keep", 2.50, 2.80),
    ("track", 2.85, 3.20),
    ("of", 3.25, 3.35),
    ("it.", 3.40, 3.70),
]
VOWELS = [(0.5, 1.25), (1.45, 1.92), (2.3, 3.75)]


KEYS_OFF = {"cut.fillers": "keep", "cut.repeats": "keep", "cut.false_starts": "keep"}


def make_ctx(tmp_path, timing="aligned", aligned=None, **values):
    import soundfile as sf

    from rushes.pipeline import Ctx
    from rushes.profiles import load

    prof = load("talking-head", hardware="cpu")
    for k, v in {**KEYS_OFF, **values}.items():
        prof.values[k] = v
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(SPEECH)]
    for w, ok in zip(words, aligned or []):
        w["aligned"] = ok
    sents = [{"id": 0, "t0": 0.5, "t1": 3.7, "w0": 0, "w1": len(words) - 1, "text": " ".join(w for w, _a, _b in SPEECH)}]
    ing = {"main": str(tmp_path / "take.mp4"), "duration": 4.5, "fps": 30.0}
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sents}))
    ctx.w("ingest.json").write_text(json.dumps(ing))
    ctx.w("transcribe.json").write_text(json.dumps({"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": timing}))
    rate = 16000
    t = np.arange(int(4.5 * rate)) / rate
    x = 0.002 * np.random.default_rng(0).standard_normal(len(t))
    for a, b in VOWELS:
        m = (t >= a) & (t < b)
        x[m] += 0.3 * np.sin(2 * np.pi * 140 * t[m])
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), rate)
    return ctx


def test_cut_removes_filler_and_writes_trims(tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    edl = build_edl(ctx)
    tr = read_artifact(ctx.w("trims.json"), "trims")
    (item,) = tr["items"]
    assert item["reason"] == "filler" and item["action"] == "cut" and item["anchor"] == "trim:main:1850-1900"
    assert item["why"] == "Cut: filler word"
    assert 1.2 < item["cut0"] <= 1.45 and 1.92 <= item["cut1"] < 2.3  # the whole vowel goes, both words stay whole
    assert not edl["reject"] and len(edl["pieces"]) == 2
    assert edl["runtime"] < 4.5 - 0.4
    assert tr["kinds"] == ["filler"] and tr["removed_s"] > 0.4


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="needs ffmpeg")
def test_cut_plans_intro_frames_from_the_conformed_video_not_an_audio_tail(tmp_path):
    import subprocess

    from rushes.stages.cut import build_edl

    intro = tmp_path / "intro.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=64x36:rate=30:duration=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2.1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(intro),
        ],
        check=True,
    )
    ctx = make_ctx(
        tmp_path,
        **{"intro.place": "after_hook", "render.intro": str(intro), "render.export_timeline": False},
    )
    edl = build_edl(ctx)
    assert edl["intro"]["frames"] == 60


def test_veto_in_edits_keeps_that_filler(tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    cut = build_edl(ctx)
    item = read_artifact(ctx.w("trims.json"), "trims")["items"][0]
    for ref in (item["anchor"], item["id"]):
        (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_trims": [ref]}))
        edl = build_edl(ctx)
        kept = read_artifact(ctx.w("trims.json"), "trims")["items"][0]
        assert kept["action"] == "keep" and kept["why"] == "veto" and "cut0" not in kept
        assert len(edl["pieces"]) == 1 and edl["runtime"] > cut["runtime"] + 0.4


def test_keys_off_edl_unchanged(tmp_path, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.stages import cut as cut_mod

    ctx = make_ctx(tmp_path)  # every kind "keep"
    edl = cut_mod.build_edl(ctx)
    items = read_artifact(ctx.w("trims.json"), "trims")["items"]
    assert [(t["action"], t["why"]) for t in items] == [("keep", "profile")]  # listed for review, not cut
    monkeypatch.setattr(cut_mod, "word_trims", lambda *a, **k: ([], set(), "aligned", []))
    assert cut_mod.build_edl(ctx) == edl  # byte for byte what the cut did before word-level trims


def test_unaligned_words_never_cut_inside_sentences(tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, timing="asr", **{"cut.fillers": "remove"})
    edl = build_edl(ctx)
    item = read_artifact(ctx.w("trims.json"), "trims")["items"][0]
    assert item["action"] == "keep" and item["why"] == "unaligned"
    assert len(edl["pieces"]) == 1


def test_unaligned_trims_warn_with_a_notice_and_the_fix(tmp_path):
    """Findings #34/#37: a filler cut skipped for want of aligned word times is a loud notice, never a silent log. The
    fix comes from transcribe.json ``align`` (what blocked the aligner); without it, the re-run is named."""
    import io

    from rushes.events import Events
    from rushes.stages.cut import build_edl

    def notices(ctx):
        sink = io.StringIO()
        ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
        ctx.events.start_run(ctx.outdir, ["cut"], take="take", profile="t")
        ctx.events.stage_start("cut")
        ctx.stage = "cut"
        build_edl(ctx)
        build_edl(ctx)  # twice in one run: one notice
        evs = [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]
        return [e for e in evs if e["type"] == "notice"]

    ctx = make_ctx(tmp_path / "a", timing="asr", **{"cut.fillers": "remove"})
    (n,) = notices(ctx)
    assert n["kind"] == "warning" and n["stage"] == "cut" and "filler" in n["message"]
    assert "--from transcribe" in n["fix"] and "doctor" in n["fix"]  # a transcript from before the record
    assert "pip" not in n["fix"] and "models fetch" not in n["fix"]  # #37: never name what may not be missing
    ctx = make_ctx(tmp_path / "b", timing="asr", **{"cut.fillers": "remove"})
    rec = {"missing": ["wav2vec2-base-960h-onnx"], "problem": "model not fetched", "fix": "rushes models fetch --core"}
    rec |= {"rerun": True, "level": "warning"}
    tr = {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "asr", "align": rec}
    ctx.w("transcribe.json").write_text(json.dumps(tr))
    (n,) = notices(ctx)
    assert n["fix"].startswith("rushes models fetch --core, then") and n["models"] == rec["missing"]
    assert "pip" not in n["fix"]  # #37: only the model is missing, so only the model is named
    assert "model not fetched" in n["message"]
    ctx = make_ctx(tmp_path / "c", timing="asr", **{"cut.fillers": "remove"})
    ctx.w("transcribe.json").write_text(json.dumps(tr))
    ctx.model_notices.add("rushes models fetch --core")  # analyze's face-model notice: same fix, other subject
    assert len(notices(ctx)) == 1
    ctx = make_ctx(tmp_path / "d", timing="asr", **{"cut.fillers": "remove"})
    rec = {"problem": "no word aligner for language 'de'", "fix": 'set cut.fillers = "keep"'}
    rec |= {"rerun": False, "level": "notice"}
    ctx.w("transcribe.json").write_text(json.dumps({**tr, "align": rec}))
    (n,) = notices(ctx)
    assert n["kind"] == "notice" and n["fix"] == rec["fix"]  # nothing to re-run: the fix as recorded
    assert "models" not in n  # no model is missing


def test_unaligned_notice_also_when_the_recogniser_wrote_no_filler(tmp_path):
    """#75: without alignment the recogniser gets no verbatim prompt and drops fillers (faster-whisper tiny wrote no
    "uh"), so the take shows no trim at all. That is still the unaligned notice, never a silent "nothing to trim"."""
    import io

    from rushes.events import Events
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, timing="asr", **{"cut.fillers": "remove", "transcribe.align": "none"})
    words = [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(x for x in SPEECH if x[0] != "uh,")]
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    sents = [{"id": 0, "t0": 0.5, "t1": 3.7, "w0": 0, "w1": len(words) - 1, "text": " ".join(w["w"] for w in words)}]
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sents}))
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["cut"], take="take", profile="t")
    ctx.events.stage_start("cut")
    ctx.stage = "cut"
    build_edl(ctx)
    evs = [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]
    (n,) = [e for e in evs if e["type"] == "notice"]
    assert "not aligned" in n["message"] and "leaves most fillers out" in n["message"]
    assert 'transcribe.align = "auto"' in n["fix"]
    # aligned word times with no filler found: nothing to say
    ctx = make_ctx(tmp_path / "b", **{"cut.fillers": "remove"})
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sents}))
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["cut"], take="take", profile="t")
    ctx.events.stage_start("cut")
    ctx.stage = "cut"
    build_edl(ctx)
    assert not [json.loads(x) for x in sink.getvalue().splitlines() if x.strip() and json.loads(x)["type"] == "notice"]


def test_unaligned_trims_advice_follows_the_setting_without_a_record(tmp_path):
    """Review: an older cached transcript has no ``align`` record; the advice must fit transcribe.align and the
    language, not always say pip install."""
    import io

    from rushes.events import Events
    from rushes.stages.cut import build_edl

    def notice(**values):
        ctx = make_ctx(tmp_path / str(len(list(tmp_path.iterdir()))), timing="asr", **{"cut.fillers": "remove", **values})
        sink = io.StringIO()
        ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
        ctx.events.start_run(ctx.outdir, ["cut"], take="take", profile="t")
        ctx.events.stage_start("cut")
        ctx.stage = "cut"
        build_edl(ctx)
        (n,) = [e for e in (json.loads(x) for x in sink.getvalue().splitlines() if x.strip()) if e["type"] == "notice"]
        return n

    n = notice(**{"transcribe.align": "none"})
    assert 'transcribe.align = "auto"' in n["fix"] and "pip install" not in n["fix"] and "doctor" in n["fix"]
    n = notice(**{"transcribe.language": "de", "cut.filler_words": ["uh"]})  # German lists no "uh"
    assert n["kind"] == "notice" and 'cut.fillers = "keep"' in n["fix"] and "pip" not in n["fix"]
    n = notice(**{"transcribe.language": "de", "transcribe.align": "none", "cut.filler_words": ["uh"]})
    assert n["kind"] == "notice" and "transcribe.align" not in n["fix"]  # review round 3: the language comes first
    n = notice(**{"transcribe.language": "en"})
    assert n["kind"] == "warning" and "--from transcribe" in n["fix"] and "pip" not in n["fix"]


def test_unaligned_trims_recomputes_incomplete_legacy_record(tmp_path):
    """An old align record does not override the current language, but its model id remains event metadata."""
    import io

    from rushes import align
    from rushes.events import Events
    from rushes.stages.cut import build_edl

    ctx = make_ctx(
        tmp_path,
        timing="asr",
        **{"cut.fillers": "remove", "cut.filler_words": ["uh"], "transcribe.align": "none", "transcribe.language": "de"},
    )
    legacy = {
        "schema": "rushes.transcribe/1",
        "engine": "whisper.cpp",
        "timing": "asr",
        "align": {"problem": "transcribe.align = none", "fix": 'set transcribe.align = "auto"', "model": align.MODEL_ID},
    }
    ctx.w("transcribe.json").write_text(json.dumps(legacy))
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["cut"], take="take", profile="t")
    ctx.events.stage_start("cut")
    ctx.stage = "cut"
    build_edl(ctx)
    (notice,) = [e for e in (json.loads(x) for x in sink.getvalue().splitlines() if x.strip()) if e["type"] == "notice"]
    assert notice["kind"] == "notice" and "transcribe.align" not in notice["fix"]
    assert notice["models"] == [align.MODEL_ID]


def test_sample_take_keys_off_unchanged(sample_take, tmp_path, monkeypatch):
    """The CC0 sample take with the base keys: trims are listed but the EDL is what the cut built before W1."""
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import cut as cut_mod
    from rushes.stages.transcribe import read_sidecar, sentences_from_words

    prof = load("talking-head", hardware="cpu")
    prof.values.update(KEYS_OFF)
    prof.values.update({"cut.max_pause": 0.75, "cut.pre_roll": 0.25, "cut.post_roll": 0.32})  # the pacing of that golden
    ctx = Ctx(take=sample_take, outdir=tmp_path / "run", profile=prof)
    # the words that golden was built from: the sample's own transcript has better times since (#1070)
    words = read_sidecar(Path(__file__).parent / "fixtures" / "sample-take-rough-words.json")
    for i, w in enumerate(words):
        w["i"] = i
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    sents = sentences_from_words(words)
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sents}))
    ctx.w("ingest.json").write_text(json.dumps({"main": "take.mp4", "duration": 49.5, "fps": 30.0}))
    edl = cut_mod.build_edl(ctx)
    golden = json.loads((Path(__file__).parent / "fixtures" / "sample-take-edl-keys-off.json").read_text())
    assert edl == golden  # built by the cut on main before W1 (tests/fixtures/sample-take-edl-keys-off.json)
    monkeypatch.setattr(cut_mod, "word_trims", lambda *a, **k: ([], set(), "sidecar", []))
    assert cut_mod.build_edl(ctx) == edl


def test_output_words_leave_trimmed_words_out():
    from rushes.stages.captions import output_words

    words = words_of([("we", 0.5, 0.7), ("uh", 0.75, 0.8), ("go.", 1.4, 1.7)])
    pieces = [{"src0": 0.3, "src1": 0.9, "out0": 0.0, "out1": 0.6, "f0": 0, "f1": 18}]  # the filler's span sits inside
    assert [w[2] for w in output_words(words, pieces)] == ["We", "uh."]
    assert [w[2] for w in output_words(words, pieces, {1})] == ["We."]


@pytest.mark.slow
def test_demo_take_precision_recall():
    """Score a real run against the hand-labelled demo take. Set RUSHES_DISFLUENCY_WORK to the run's work folder
    (the footage is not in the repository; see the fixture's ``about``)."""
    import os

    work = os.environ.get("RUSHES_DISFLUENCY_WORK")
    if not work:
        pytest.skip("RUSHES_DISFLUENCY_WORK not set")
    labels = json.loads(FIXTURE.read_text())["labels"]
    items = json.loads((Path(work) / "trims.json").read_text())["items"]
    assert len(items) >= len(labels)  # every labelled event is a candidate
    s = trims.score([t for t in items if t["action"] == "cut"], labels)
    assert s["all"]["precision"] >= 0.9 and s["all"]["recall"] >= 0.9, s


def test_review_pack_lists_trims_and_a_pack_id_vetoes(tmp_path):
    """R2's pack lists every trim under its own id/rev rules; the pack id in keep_trims keeps the filler, the id
    stays and the rev changes."""
    from rushes.review_pack import build
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    build_edl(ctx)
    p = build(ctx.outdir, take=tmp_path)
    (e,) = p["trims"]
    assert p["counts"]["trims"] == 1 and "work/trims.json" in p["inputs"]
    assert e["id"] == trims.decision_id("main", 1.85, 1.90) and e["key"] == ["main", 1850, 1900]
    assert e["ref"] == "trim:main:1850-1900" and e["action"] == "cut" and e["reason"] == "filler"
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_trims": [e["id"]]}))
    build_edl(ctx)
    q = build(ctx.outdir, take=tmp_path)
    (f,) = q["trims"]
    assert f["id"] == e["id"] and f["rev"] != e["rev"] and f["action"] == "keep" and f["why"] == "veto"
    assert "Word-level trims" in (ctx.outdir / "work" / "draft" / "review.md").read_text()


# --- fix round 1 ----------------------------------------------------------------------------------------------------


def test_trim_next_to_an_unaligned_word_is_kept(tmp_path):
    """Per-word alignment: a filler next to a word that did not align is never cut, even when the take as a whole says
    ``timing: aligned``; with every word aligned it is cut. (An unaligned filler itself: ``test_outdoor_cuts``.)"""
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    n = len(SPEECH)
    for bad in (2, 4):  # "way", "we"
        ctx = make_ctx(tmp_path / str(bad), aligned=[k != bad for k in range(n)], **{"cut.fillers": "remove"})
        edl = build_edl(ctx)
        item = read_artifact(ctx.w("trims.json"), "trims")["items"][0]
        assert (item["action"], item["why"]) == ("keep", "unaligned"), bad
        assert len(edl["pieces"]) == 1
    ctx = make_ctx(tmp_path / "ok", aligned=[True] * n, **{"cut.fillers": "remove"})
    build_edl(ctx)
    assert read_artifact(ctx.w("trims.json"), "trims")["items"][0]["action"] == "cut"


def test_unmatched_vetoes_are_logged_and_listed(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("rushes.util.QUIET", False)
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    refs = ["trim:main:9000-9100", "trim:0123456789"]
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_trims": refs}))
    build_edl(ctx)
    tr = read_artifact(ctx.w("trims.json"), "trims")
    assert tr["unmatched_vetoes"] == refs
    assert tr["items"][0]["action"] == "cut"
    out = capsys.readouterr()
    assert "keep_trims" in out.err + out.out and refs[0] in out.err + out.out


def test_veto_survives_retimed_words_within_150ms(tmp_path):
    """A veto by pack id still holds after a re-transcription moves the words by up to 150 ms (same words), and keeps
    holding on later runs; an anchor shifted by 120 ms matches on its own."""
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    build_edl(ctx)
    item = read_artifact(ctx.w("trims.json"), "trims")["items"][0]
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_trims": [item["id"]]}))
    build_edl(ctx)
    words = read_artifact(ctx.w("words.json"), "words")
    for w in words:
        w["t0"], w["t1"] = round(w["t0"] + 0.1, 3), round(w["t1"] + 0.1, 3)
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    for _ in range(2):
        build_edl(ctx)
        tr = read_artifact(ctx.w("trims.json"), "trims")
        assert (tr["items"][0]["action"], tr["items"][0]["why"]) == ("keep", "veto")
        assert tr.get("unmatched_vetoes", []) == []
    # an anchor 120 ms off with no earlier trims.json: nothing says which words or kind it named, so no fallback
    ctx.w("trims.json").unlink()
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_trims": ["trim:main:1830-1880"]}))
    build_edl(ctx)  # the filler now sits at 1.95-2.00
    tr = read_artifact(ctx.w("trims.json"), "trims")
    assert tr["items"][0]["action"] == "cut" and tr["unmatched_vetoes"] == ["trim:main:1830-1880"]
    # 200 ms off: not the same trim
    ctx.w("trims.json").unlink()
    (tmp_path / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "keep_trims": ["trim:main:1750-1800"]}))
    build_edl(ctx)
    tr = read_artifact(ctx.w("trims.json"), "trims")
    assert tr["items"][0]["action"] == "cut" and tr["unmatched_vetoes"] == ["trim:main:1750-1800"]


def test_validator_rejects_a_removed_word_half_inside_a_piece():
    from rushes.stages.cut import validate

    words = words_of([("we", 0.5, 0.7), ("uh", 1.0, 1.4), ("go.", 1.8, 2.0)])
    sents = [{"id": 0, "t0": 0.5, "t1": 2.0, "w0": 0, "w1": 2}]
    E = {"max_pause": 0.75, "max_cuts_per_min": 99}
    ok = [{"src0": 0.3, "src1": 0.9}, {"src0": 1.6, "src1": 2.2}]
    assert validate(ok, words, {0}, sents, E, {1})[0] == []
    half = [{"src0": 0.3, "src1": 1.3}, {"src0": 1.6, "src1": 2.2}]  # 0.3 of the 0.4 s word: half, plus two frames
    assert any("removed word" in r for r in validate(half, words, {0}, sents, E, {1})[0])
    edge = [{"src0": 0.3, "src1": 1.2}, {"src0": 1.6, "src1": 2.2}]  # half, but within the frame snap may add: fine
    assert validate(edge, words, {0}, sents, E, {1})[0] == []


def test_trim_joins_count_apart_from_cuts_per_minute():
    from rushes.stages.cut import trim_joins, validate

    # 14 sentences 6 s apart (70 s kept), a trim inside every one: 14 trim joins, 13 joins between sentences
    spec, sents, pieces, removed = [], [], [], set()
    for k in range(14):
        t = 6.0 * k
        base = len(spec)
        spec += [("we", t + 0.5, t + 0.8), ("uh", t + 1.5, t + 1.7), ("go.", t + 2.4, t + 2.7)]
        sents.append({"id": k, "t0": t + 0.5, "t1": t + 2.7, "w0": base, "w1": base + 2})
        removed.add(base + 1)
        pieces += [{"src0": t + 0.3, "src1": t + 1.3}, {"src0": t + 1.9, "src1": t + 5.9}]
    words = words_of(spec)
    E = {"max_pause": 0.75, "max_cuts_per_min": 12}  # 27 joins in 70 s = 23/min; without the trims' 14: 11.1/min
    spans = [(6.0 * k + 1.35, 6.0 * k + 1.85) for k in range(14)]  # each trim's cut0-cut1
    rej, warn = validate(pieces, words, set(range(14)), sents, E, removed, spans)
    assert rej == [] and not any("cuts per minute" in w for w in warn)
    assert trim_joins(pieces, spans) == 14
    assert any("cuts per minute" in w for w in validate(pieces, words, set(range(14)), sents, E, removed)[1])  # uncounted
    E["max_cuts_per_min"] = 10
    assert any("cuts per minute" in w for w in validate(pieces, words, set(range(14)), sents, E, removed, spans)[1])


def test_frame_snap_drops_pause_sliver_from_random_subset_regression():
    from rushes.stages.cut import drop_slivers, snap, validate
    from rushes.stages.transcribe import sentences_from_words

    words = words_of([("we", 0.27 + 0.52 * i, 0.77 + 0.52 * i) for i in range(6)])
    duration = 3.87
    sents = sentences_from_words(words)
    removed = set(range(5))
    pieces = [{"src0": 0.0, "src1": 0.07, "sids": [0]}, {"src0": 2.84, "src1": 3.69, "sids": [0]}]
    snap(pieces, 30.0, duration)
    pieces = drop_slivers(pieces, [words[5]], 30.0, duration, forbidden=[(0.07, 2.84)])
    assert pieces == [{"src0": 2.8333, "src1": 3.7, "sids": [0]}]
    E = {"max_pause": 0.75, "max_cuts_per_min": 99}
    assert validate(pieces, words, {0}, sents, E, removed)[0] == []


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(takes(), st.data())
def test_property_random_kept_subsets_validate(take, data):
    """Any subset of kept sentences, trims on: the validator finds nothing to reject."""
    from rushes.stages.cut import drop_slivers, merge_small, place, snap, validate
    from rushes.stages.transcribe import sentences_from_words

    words, duration = take
    E = {"max_pause": 0.75, "pre_roll": 0.25, "post_roll": 0.32, "min_piece": 0.6, "max_cuts_per_min": 99}
    sents = sentences_from_words(words)
    kept = set(data.draw(st.lists(st.sampled_from([s["id"] for s in sents]), unique=True, min_size=1)))
    sent_of = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
    rng = np.random.default_rng(len(words))
    env = np.full(round(duration / 0.01) + 1, -60.0) + rng.uniform(0, 3, round(duration / 0.01) + 1)
    for w in words:
        env[round(w["t0"] / 0.01) : round(w["t1"] / 0.01) + 1] = -20.0
    found = trims.detect(words, "en", fillers=True, repeats=True, false_starts=True, sent_of=sent_of)
    found = [t for t in found if all(sent_of.get(k) in kept for k in range(t["w0"], t["w1"] + 1))]
    trims.annotate(found, "main")
    trims.refine(found, words, env, 0.01, min_gap=0.12, max_pause=0.75)
    pieces, removed = trims.apply(words, kept, sents, E, found, duration)
    forbidden = [(w["t0"], w["t1"]) for w in words if sent_of.get(w["i"]) not in kept]
    forbidden += [(t["cut0"], t["cut1"]) for t in found if t["action"] == "cut"]
    pieces = merge_small(pieces, E, forbidden)
    snap(pieces, 30.0, duration)
    kept_words = [w for w in words if sent_of.get(w["i"]) in kept and w["i"] not in removed]
    pieces = drop_slivers(pieces, kept_words, 30.0, duration, forbidden)
    if not pieces:
        return
    pieces = place(pieces, 30.0)
    rej, _warn = validate(pieces, words, kept, sents, E, removed)
    assert rej == [], rej


def test_cut_fingerprint_leaves_out_the_review_pack():
    from rushes.cache import fingerprint_modules

    mods = fingerprint_modules("rushes.stages.cut")
    assert "rushes.review_pack" not in mods and "rushes.decision_id" in mods
    # what cut fingerprints beyond the common core every stage has (ingest's set): its own module, the lint it
    # always used, and W1's two leaves; an absolute count breaks whenever main grows the core
    # rushes.templates: cut reads the end card template's hold.min (end_card_hold), so a template change must refingerprint cut
    extra = set(mods) - set(fingerprint_modules("rushes.stages.ingest"))
    assert extra <= {
        "rushes.stages.cut",
        "rushes.lint",
        "rushes.trims",
        "rushes.cut_reasons",  # the sentences the cut writes to trims.json
        "rushes.cut_spans",  # the stretches a person left out of an edit without words, or put in
        "rushes.word_cuts",  # the words a person took out: where the cut lands refingerprints cut
        "rushes.word_over_scene",  # a word that sounds on over a scene cut keeps its end
        "rushes.same_sound",  # whether what sounds after that cut is still the word
        "rushes.split_edits",  # cut.split_edits: where the sound may lead or trail the picture
        "rushes.voice_lead",  # which join is no place for a split
        "rushes.edges",
        "rushes.loud_moments",  # a loud stretch without words stays in: a rule change refingerprints cut
        "rushes.storyboard",  # the approved storyboard decides which words play
        "rushes.storyboard.follow_cut",
        "rushes.storyboard.pins",
        "rushes.voice_activity",  # which sound counts as voice at the edges (a loud, steady background does not)
        "rushes.decision_id",
        "rushes.intro",
        "rushes.cold_open",  # cut.cold_open: a change to the pick must refingerprint cut
        "rushes.templates",
        "rushes.endscreen",  # the end screen's 5-20 s hold limits (end_card_hold)
        "rushes.fonts",  # the faces the end screen measures its text with
        "rushes.highlights",  # cut.engine = highlights: a change to the shot picker must refingerprint cut
        "rushes.on_beat",  # cut.on_beat: how the shots are laid on the beats
        # highlights: how much there is to look at in a shot, by the same measure as the thumbnails (a leaf: no other module)
        *("rushes.thumbs", "rushes.thumbs.context"),
        # cut.on_beat chooses the track by the audio stage's own rule and follows its beats: both sides share the code,
        # so that the music the cut counted on is the music that plays
        "rushes.audio.bedfit",  # where that music rests and ends: the chain plays it by this
        *(f"rushes.audio{m}" for m in ("", ".beats", ".chain", ".dsp", ".library", ".soundpack", ".soundrun", ".soundscape")),
        "rushes.audiolab",
        "rushes.damage",  # damaged source frames (#696): what counts as damage to avoid refingerprints cut
        "rushes.scene_cuts",  # hard cuts at the edges of kept pieces decide picture holds
        "rushes.holds",  # picture holds over another shot in a kept piece (#400): a hold rule change refingerprints cut
        "rushes.pauses",  # which pauses the edit keeps on purpose: a rule change refingerprints cut
        "rushes.single_words",  # which single words are left over from a removed sentence
        "rushes.decisions",  # the work/decisions.json writer the holds are logged with
        "rushes.selector",  # cut.selector = earned-value: a change to the selector must refingerprint cut
        "rushes.direct",
        "rushes.direct.select",
        "rushes.direct.select.model",
        "rushes.direct.select.search",
        "rushes.direct.select.signals",
        "rushes.direct.select.takes",
        "rushes.phrases",
        "rushes.privacy",  # the scan's persisted drops, applied after user keeps
        # cut re-scans partly kept sentences (scan.on_hit = cut, #670): a scanner rule change must refingerprint cut
        "rushes.stages.scan",
        "rushes.detect",
        "rushes.redact",
        "rushes.secrets",
        "rushes.disclosure",
        "rushes.screen_samples",  # the frame decoding scan shares with moves (#387), reached through rushes.stages.scan
        "rushes.patch",  # scan's paint-out of a manual redact box (#483), reached through rushes.stages.scan
    }, extra
    import rushes.decision_id as leaf

    assert "from ." not in Path(leaf.__file__).read_text()  # a leaf: standard library only


def test_pf5_profiles_remove_fillers_and_false_starts():
    from rushes.profiles import load

    for name in ("talking-head", "short-vertical", "screen-tutorial"):
        p = load(name, hardware="cpu")
        assert (p.get("cut.fillers"), p.get("cut.false_starts"), p.get("cut.repeats")) == ("remove", "remove", "remove"), name
    for name in ("base", "podcast-2cam", "vlog", "gameplay"):
        p = load(name, hardware="cpu")
        assert (p.get("cut.fillers"), p.get("cut.false_starts")) == ("keep", "keep"), name


def test_moved_veto_needs_the_same_reason_and_overlapping_words():
    """The fallback re-attaches a veto only to a candidate of the same kind whose words overlap the old ones."""
    w_new = seq("So uh, we go")
    found = detect(w_new)
    (cand,) = found
    old = {"rush": "main", "reason": "filler", "t0": cand["t0"] - 0.1, "t1": cand["t1"] - 0.1, "words": ["uh,"]}
    ref = trims.anchor("main", old["t0"], old["t1"])
    assert trims.annotate(found, "main", keep=[ref], previous=[old]) == []
    assert found[0]["why"] == "veto" and found[0]["vetoed_by"] == ref
    for other in ({**old, "reason": "repeat"}, {**old, "words": ["um,"]}):
        found = detect(w_new)
        assert trims.annotate(found, "main", keep=[ref], previous=[other]) == [ref]
        assert found[0]["action"] == "cut"


def test_validator_slack_scales_with_a_short_removed_word():
    """A 60 ms removed stub may not sit inside a kept piece: the slack is min(two frames, a quarter of the word)."""
    from rushes.stages.cut import validate

    words = words_of([("we", 0.5, 0.7), ("uh", 1.0, 1.06), ("go.", 1.8, 2.0)])
    sents = [{"id": 0, "t0": 0.5, "t1": 2.0, "w0": 0, "w1": 2}]
    E = {"max_pause": 0.75, "max_cuts_per_min": 99}
    inside = [{"src0": 0.3, "src1": 1.05}, {"src0": 1.6, "src1": 2.2}]  # 50 of its 60 ms inside
    assert any("removed word" in r for r in validate(inside, words, {0}, sents, E, {1})[0])
    sliver = [{"src0": 0.3, "src1": 1.01}, {"src0": 1.6, "src1": 2.2}]  # 10 ms: fine
    assert validate(sliver, words, {0}, sents, E, {1})[0] == []


def test_builtin_pf5_default_is_announced(tmp_path, capsys, monkeypatch):
    """A run that gets cut.fillers / cut.false_starts = remove from a built-in profile (no layer of the user's set
    it) logs one line saying so and how to opt out; a user's own setting is silent."""
    from rushes.profiles import load
    from rushes.stages.cut import pf5_notice

    monkeypatch.setattr("rushes.util.QUIET", False)
    pf5_notice(load("talking-head", hardware="cpu"))
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "talking-head" in err and "cut.fillers" in err and "keep" in err
    mine = tmp_path / "my-show.toml"
    mine.write_text('extends = "talking-head"\n[cut]\nfillers = "remove"\nfalse_starts = "remove"\nrepeats = "remove"\n')
    pf5_notice(load(str(mine), hardware="cpu"))
    assert capsys.readouterr().err == ""
    pf5_notice(load("podcast-2cam", hardware="cpu"))  # keeps both: nothing to say
    assert capsys.readouterr().err == ""


def test_trims_json_gives_the_aligned_share(tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    n = len(SPEECH)
    ctx = make_ctx(tmp_path, aligned=[True] * (n - 1) + [False], **{"cut.fillers": "remove"})
    build_edl(ctx)
    assert read_artifact(ctx.w("trims.json"), "trims")["aligned_share"] == round((n - 1) / n, 4)
    ctx2 = make_ctx(tmp_path / "b", timing="sidecar", **{"cut.fillers": "remove"})
    build_edl(ctx2)
    assert "aligned_share" not in read_artifact(ctx2.w("trims.json"), "trims")


def test_the_guard_judges_a_filler_by_its_gap():
    """An aligned filler's letters' times are not its sound; the removal must cover its gap (gap_t0/gap_t1)."""
    w = {"w": "uh", "t0": 1.85, "t1": 1.90, "gap_t0": 1.20, "gap_t1": 2.30}
    assert trims.sound_span(w) == (1.20, 2.30)
    assert not trims.outside_too_much(w, 1.30, 2.25)
    assert trims.outside_too_much(w, 1.80, 1.95)  # covers the letters, not the sound
    assert trims.sound_span({"w": "so", "t0": 0.5, "t1": 0.7}) == (0.5, 0.7)


# --- review: fillers and repeats that survived the 60 s interview -------------------------------------------------


def test_contractions_expand_for_matching():
    assert trims.tokens("we're") == ["we", "are"]
    assert trims.tokens("Can't,") == ["can", "not"]
    assert trims.tokens("it's") == ["it", "is"]
    assert trims.tokens("NASA's") == ["nasa's"]  # a possessive stays one token
    assert trims.tokens("we're", "de") == ["we're"]


def test_restart_with_contraction_and_no_break_is_a_false_start():
    """The reviewed render kept "and we are seeing the impacts of those we're seeing those impacts": no comma, no
    pause, seven abandoned words, and the restart contracted. The repeated content after the restart is the evidence."""
    w = seq("and we are seeing the impacts of those we're seeing those impacts in heat waves")
    found = detect(w)
    assert [(t["reason"], " ".join(t["words"])) for t in found] == [("false_start", "we are seeing the impacts of those")]


# The 60 s interview again, later transcript: the recogniser ended a sentence at "those." although the voice runs
# straight on into "We're" (60 ms apart, voiced throughout). Times are the take's minus 42 s.
RAN_ON = [
    ("and", 0.64, 0.80),
    ("we", 1.40, 1.50),
    ("are", 1.62, 1.70),
    ("seeing", 1.80, 2.20),
    ("the", 2.34, 2.42),
    ("impacts", 2.54, 2.94),
    ("of", 3.02, 3.06),
    ("those.", 3.14, 3.28),
    ("We're", 3.34, 3.48),
    ("seeing", 3.52, 3.80),
    ("those", 3.86, 4.00),
    ("impacts", 4.10, 4.52),
    ("in", 4.90, 4.94),
    ("heat", 5.48, 5.66),
    ("waves.", 5.74, 6.12),
]
RAN_ON_SENTS = {k: 0 if k < 8 else 1 for k in range(len(RAN_ON))}


def _paused(spec, at: int, pause: float):
    return [(w, a + pause, b + pause) if k >= at else (w, a, b) for k, (w, a, b) in enumerate(spec)]


def test_restart_runs_on_through_a_sentence_end_with_no_pause():
    """A sentence end the speaker ran through (no pause of ``BREAK_PAUSE``) is the recogniser's punctuation, not a
    break: the restart is found across it. The cut looks only inside sentences, so it kept this restart while QA,
    which reads the captions without sentences, failed it."""
    found = detect(words_of(RAN_ON), sent_of=RAN_ON_SENTS)
    assert [(t["reason"], " ".join(t["words"])) for t in found] == [("false_start", "and we are seeing the impacts of those.")]


def test_a_paused_sentence_end_still_stops_a_restart():
    """With a real pause at the sentence end, the second sentence is a new one (a restatement), not a restart."""
    w = words_of(_paused(RAN_ON, 8, 0.5))
    assert detect(w, sent_of=RAN_ON_SENTS) == []


def test_parallel_phrases_are_not_restarts():
    assert detect(seq("we're seeing heat waves we're seeing floods and we're seeing fires")) == []
    assert detect(seq("it's cold and it's wet and at those points at all those places")) == []


def test_restart_respects_max_restart_words():
    w = seq("we are seeing the impacts of those big changes we're seeing those impacts")
    assert detect(w, max_restart_words=9) == []  # "big changes" never comes back
    w = seq("we are seeing the impacts of those big changes we're seeing those big changes and their impacts")
    assert detect(w, max_restart_words=8) == []
    assert detect(w, max_restart_words=9)[0]["reason"] == "false_start"


def test_marker_double_before_a_function_word_is_a_repeat():
    """ "and so so these are really large changes": the doubled marker is a stutter; "so-so" stays a word."""
    found = detect(seq("and so so these are really large changes"))
    assert [(t["reason"], t["words"]) for t in found] == [("repeat", ["so"])]
    assert detect(seq("the food was so so")) == []
    assert detect(seq("it was so so good")) == []


def _qa(ctx, caption_words, trims_doc=None):
    """The disfluency gates on ``caption_words`` (the final words_out text, 0.4 s apart)."""
    from pathlib import Path as _P

    from rushes.stages import qa

    ow = [[round(0.4 * k, 3), round(0.4 * k + 0.3, 3), w] for k, w in enumerate(caption_words.split())]
    ctx.w("sentences.json").unlink()  # captions alone: no transcript behind them
    ctx.w("words.json").unlink()
    ctx.w("words_out.json").write_text(json.dumps({"schema": "rushes.words_out/1", "words": ow}))
    edl = {"engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "take.mp4", "source_duration": 1.0, "runtime": 1.0}
    edl["pieces"] = [{"rush": "main", "src0": 0.0, "src1": 1.0, "out0": 0.0, "out1": 1.0, "f0": 0, "f1": 30}]
    edl |= {k: [] for k in ("cut_sentences", "kept_sentences", "chapters", "reject", "warnings")}
    ctx.w("edl.json").write_text(json.dumps({"schema": "rushes.edl/2", **edl}))
    if trims_doc is not None:
        ctx.w("trims.json").write_text(json.dumps({"schema": "rushes.trims/1", **trims_doc}))
    r = qa.QARun(ctx=ctx, Q={}, master=_P("unused.mp4"), probe={})
    qa.disfluency_family(r)
    return r


REVIEWED = (
    "when you compare it to other temperature changes, uh, that the planet has seen. and so so these are really large "
    "changes for the planet and we are seeing the impacts of those we're seeing those impacts in heat waves"
)


def test_disfluency_gates_fail_the_reviewed_captions(tmp_path):
    """The reviewed 60 s render's captions: a filler, a doubled "so" and a false start all survived; QA passed."""
    on = {"cut.fillers": "remove", "cut.false_starts": "remove", "cut.repeats": "remove"}
    r = _qa(make_ctx(tmp_path, **on), REVIEWED)
    assert r.gates == {"captions_no_fillers": False, "edit_no_repeats": False, "edit_no_doubles": False}
    d = r.info["disfluency"]
    assert [x["words"] for x in d["fillers"]] == ["uh,"]
    assert [x["words"] for x in d["false_starts"]] == ["we are seeing the impacts of those"]
    assert [x["words"] for x in d["doubles"]] == ["so"]
    clean = "when you compare it to other temperature changes, that the planet has seen. and so these are really large "
    clean += "changes for the planet and we're seeing those impacts in heat waves"
    r = _qa(make_ctx(tmp_path / "clean", **on), clean)
    assert all(r.gates.values()) and r.gates


def test_disfluency_gates_follow_the_profile_keys(tmp_path):
    r = _qa(make_ctx(tmp_path), REVIEWED)  # every trim key keep: verbatim captions are what the profile asks for
    assert r.gates == {}
    r = _qa(make_ctx(tmp_path / "f", **{"cut.fillers": "remove"}), REVIEWED)
    assert r.gates["captions_no_fillers"] is False
    assert r.gates["edit_no_repeats"] is True  # false starts kept by the profile: no failure for them
    assert r.gates["edit_no_doubles"] is False and "edit_no_doubles" in r.warn_only  # a warning while repeats are kept


def test_disfluency_gates_catch_a_repeated_phrase_case_and_punct_insensitive(tmp_path):
    r = _qa(make_ctx(tmp_path, **{"cut.fillers": "remove"}), "We need to, we need to go now. Um.")
    assert r.gates["edit_no_repeats"] is False and r.gates["captions_no_fillers"] is False
    assert trims.repeated_ngrams(["We", "need", "to,", "we", "need", "to"]) == [
        {"w0": 0, "w1": 2, "words": ["We", "need", "to,"]}
    ]


def _ran_on_ctx(tmp_path, pause: float = 0.0):
    """A take of ``RAN_ON`` in two transcript sentences, voiced from each word's onset to its end (continuous where the
    words touch), false starts removed; ``pause`` seconds of silence added at the sentence end."""
    import soundfile as sf

    spec = _paused(RAN_ON, 8, pause)
    ctx = make_ctx(tmp_path, **{"cut.false_starts": "remove", "cut.fillers": "remove", "cut.repeats": "remove"})
    words = [{"i": i, "w": w, "t0": a, "t1": b, "aligned": True} for i, (w, a, b) in enumerate(spec)]
    sents = [
        {"id": s, "w0": w0, "w1": w1, "t0": spec[w0][1], "t1": spec[w1][2], "text": " ".join(x[0] for x in spec[w0 : w1 + 1])}
        for s, (w0, w1) in enumerate(((0, 7), (8, len(spec) - 1)))
    ]
    dur = spec[-1][2] + 1.0
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sents}))
    ctx.w("ingest.json").write_text(json.dumps({"main": str(tmp_path / "take.mp4"), "duration": dur, "fps": 30.0}))
    rate = 16000
    t = np.arange(int(dur * rate)) / rate
    x = 0.002 * np.random.default_rng(0).standard_normal(len(t))
    for _w, a, b in spec:
        m = (t >= a - 0.02) & (t < b + 0.04)
        x[m] = 0.3 * np.sin(2 * np.pi * 140 * t[m])
    if not pause:  # the take's dip between "those." and "We're": 14 dB down, never silent
        x[(t >= 3.29) & (t < 3.34)] *= 0.2
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), rate)
    return ctx


def _cut_then_qa(ctx):
    from pathlib import Path as _P

    from rushes.artifacts import read_artifact
    from rushes.stages import qa
    from rushes.stages.captions import caption_skip, output_words
    from rushes.stages.cut import build_edl

    edl = build_edl(ctx)
    words = json.loads(ctx.w("words.json").read_text())["words"]
    ow = output_words(words, edl["pieces"], caption_skip(edl))
    ctx.w("words_out.json").write_text(json.dumps({"schema": "rushes.words_out/1", "words": ow}))
    r = qa.QARun(ctx=ctx, Q={}, master=_P("unused.mp4"), probe={})
    qa.disfluency_family(r)
    return edl, read_artifact(ctx.w("trims.json"), "trims")["items"], [w[2] for w in ow], r


def test_cut_removes_a_restart_across_a_sentence_end_it_ran_through(tmp_path):
    """The cut removes the run-on restart cleanly (no reject, every kept word whole) and QA, on the captions, agrees."""
    edl, items, text, r = _cut_then_qa(_ran_on_ctx(tmp_path))
    fs = [t for t in items if t["reason"] == "false_start"]
    assert [(t["w0"], t["w1"], t["action"]) for t in fs] == [(0, 7, "cut")]  # with the "and" that led into it
    # the end lies in the dip between "those." and "We're" (not into its onset)
    assert fs[0]["cut0"] <= 0.80 and 3.28 <= fs[0]["cut1"] <= 3.34
    assert not edl["reject"]
    assert text == ["We're", "seeing", "those", "impacts", "in", "heat", "waves."]
    assert r.gates["edit_no_repeats"] is True, r.info["disfluency"]


def test_restart_says_why_and_links_to_the_words_that_stayed_even_on_an_old_run(tmp_path, capsys, monkeypatch):
    from rushes import review, review_pack
    from rushes.agent.tools import draft_tool
    from rushes.cli import main
    from rushes.stages.cut import build_edl

    ctx = _ran_on_ctx(tmp_path)
    build_edl(ctx)
    why = "Cut: starts the sentence again"
    file = ctx.w("trims.json")
    doc = json.loads(file.read_text())
    assert doc["items"][0]["why"] == why
    (trim,) = draft_tool("rushes_review_pack", ctx, ctx.profile)["trims"]
    assert trim["why"] == why
    assert trim["kept"] == {"text": "We're seeing", "src0": 3.34, "out0": pytest.approx(0.0067)}

    for legacy in ({"why": None}, {}):
        doc["items"][0].pop("why", None)
        doc["items"][0].update(legacy)
        file.write_text(json.dumps(doc))
        p = review_pack.build(ctx.outdir)
        assert p["trims"] == [trim]  # includes the same id and revision for existing feedback
    md = review_pack.markdown(p)
    assert why in md and "“We're seeing” at 0:00.007" in md and "false_start" not in md
    capsys.readouterr()
    assert main(["review-pack", str(ctx.take), "--out", str(ctx.outdir)]) == 0
    cli = capsys.readouterr().out
    assert why in cli and "Kept “We're seeing” at 0:00.007" in cli and "false_start" not in cli

    out = ctx.outdir / "out"
    out.mkdir(exist_ok=True)
    (out / "master.mp4").touch()
    (out / "contact.jpg").touch()
    monkeypatch.setattr(review, "probe", lambda _: {"format": {"duration": 3.5}})
    index = review.build(ctx.outdir)
    assert index["cut_reasons"] == review_pack.cut_lines(p, offset=p["master_offset_s"])
    assert "at 0:00.273" in index["cut_reasons"][0]  # the finished video holds its first picture for eight frames
    assert why in (out / "review/transcript.md").read_text()
    report = (out / "review/review.md").read_text()
    assert why in report and "false_start" not in report


def test_qa_reads_sentences_like_the_cut(tmp_path):
    """After a paused sentence end the second sentence is not a restart for the cut, so QA must not fail it either: it
    reads the transcript's sentences behind the captions, as the cut does."""
    edl, items, text, r = _cut_then_qa(_ran_on_ctx(tmp_path, pause=0.5))
    assert not [t for t in items if t["reason"] == "false_start"]
    assert [w.lower() for w in text[:3]] == ["and", "we", "are"]
    assert r.gates["edit_no_repeats"] is True, r.info["disfluency"]


def test_filler_the_cut_must_keep_leaves_the_captions(tmp_path):
    """A filler with no room to cut (the aligner squeezed it against the next word: why tight) stays in the picture and
    the sound, but never in the captions: the EDL lists it in caption_dropped_words."""
    from rushes.artifacts import read_artifact
    from rushes.stages.captions import caption_skip, output_words
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, **{"cut.fillers": "remove"})
    words = json.loads(ctx.w("words.json").read_text())["words"]
    words[3].update(t0=2.26, t1=2.30)  # "uh," jammed against "we" (2.30): no room between the kept words
    words[2].update(t1=2.20)
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    edl = build_edl(ctx)
    (item,) = read_artifact(ctx.w("trims.json"), "trims")["items"]
    assert (item["action"], item["why"]) == ("keep", "tight")
    assert edl.get("caption_dropped_words") == [3] and not edl.get("trimmed_words")
    text = [w[2] for w in output_words(words, edl["pieces"], caption_skip(edl))]
    assert "uh," not in text and "uh" not in " ".join(text).lower().split()


def test_caption_only_skips_false_starts():
    found = [
        {"reason": "filler", "w0": 1, "w1": 1, "action": "keep", "why": "tight"},
        {"reason": "repeat", "w0": 4, "w1": 4, "action": "keep", "why": "unaligned"},
        {"reason": "false_start", "w0": 6, "w1": 9, "action": "keep", "why": "unaligned"},
        {"reason": "filler", "w0": 12, "w1": 12, "action": "keep", "why": "veto"},
        {"reason": "filler", "w0": 14, "w1": 14, "action": "keep", "why": "profile"},
    ]
    assert trims.caption_only(found) == {1, 4}


def test_vetoed_filler_passes_the_gate(tmp_path):
    """A filler kept on purpose (edits.json keep_trims: trims.json why veto) is allowed in the captions."""
    from pathlib import Path as _P

    from rushes.stages import qa
    from rushes.stages.captions import output_words
    from rushes.stages.cut import build_edl, write_trims

    ctx = make_ctx(tmp_path)  # every trim key keep: the filler stays in the edit
    edl = build_edl(ctx)
    words = json.loads(ctx.w("words.json").read_text())["words"]
    ow = output_words(words, edl["pieces"])
    assert "uh," in [w[2] for w in ow]
    ctx.w("words_out.json").write_text(json.dumps({"schema": "rushes.words_out/1", "words": ow}))
    ctx.profile.values["cut.fillers"] = "remove"
    found = trims.detect(words, "en")
    trims.annotate(found, "main")
    for why, ok in (("veto", True), ("tight", False)):
        found[0]["action"], found[0]["why"] = "keep", why
        write_trims(ctx, found, "aligned")
        r = qa.QARun(ctx=ctx, Q={}, master=_P("unused.mp4"), probe={})
        qa.disfluency_family(r)
        assert r.gates["captions_no_fillers"] is ok, why


@pytest.mark.parametrize("continuous", [False, True])
def test_trim_snap_excludes_both_ends_of_removed_voice(continuous):
    words = words_of([("go", 0.4, 1.01), ("go", 1.05, 1.21), ("go", 1.37, 2.0)])
    env = envelope(3, [(0.4, 2)] if continuous else [(1.03, 1.28)])
    found = [trims._cand(words, "repeat", 1, 1)]
    trims.annotate(found, "main")
    trims.refine(found, words, env, 0.01, fps=30, handle=0.005)
    assert found[0]["cut0"] == pytest.approx(1.0)
    assert found[0]["cut1"] == pytest.approx(1.4 if continuous else 1.3)


def test_continuous_repeat_has_no_samples_in_the_crossfade():
    from rushes.stages.audio import splice_pcm

    words = words_of([("try", 0.2, 1.0), ("the", 1.0, 1.2), ("the", 1.2, 2)])
    found = trims.detect(words)
    trims.annotate(found, "main")
    trims.refine(found, words, envelope(3, [(0.2, 2)]), 0.01, fps=50, handle=0.005)
    pieces = trims.subtract([{"src0": 0, "src1": 2, "sids": [0]}], [(found[0]["cut0"], found[0]["cut1"])])
    removed = np.zeros(2000)
    removed[1000:1200] = 1
    assert not splice_pcm(removed, 1000, pieces, crossfade_ms=10).any()


@pytest.mark.parametrize(
    "opener,drop", [("and", True), ("So,", True), ("uh", True), ("Yes.", False), ("but", False), ("And?", False)]
)
def test_short_piece_before_restart(opener, drop):
    words = words_of(
        [("Done.", 0.2, 1.0), (opener, 2.5, 2.81), ("we", 3, 3.2), ("can,", 3.3, 3.6), ("we", 4, 4.2), ("will.", 4.3, 5)]
    )
    found, pieces, removed = run_cut(words, 5.5)
    assert (1 in removed) == drop
    assert {2, 3} <= removed
    assert len(pieces) == (2 if drop else 3)
    if drop:
        assert found[0]["words"] == [opener]
        if opener == "uh":
            assert found[0]["reason"] == "filler" and found[0]["cut0"] == found[1]["cut0"]
            return
        assert found[0]["reason"] == "false_start"
        assert found[0]["cut0"] == found[1]["cut0"]
        vetoes = [found[0]["id"]]
        again, _, removed = run_cut(words, 5.5, unmatched=vetoes)
        assert not vetoes and again[0]["why"] == "veto" and removed == {2, 3}


def test_short_sentence_opener_without_restart_stays():
    words = words_of([("Done.", 0.2, 1), ("and", 2.5, 2.7), ("continue.", 2.8, 3.5)])
    assert not run_cut(words, 4)[2]


def test_chapter_survives_the_trim_of_its_first_word(tmp_path):
    from rushes.stages.cut import chapters_out

    ctx = make_ctx(tmp_path, **{"plan.min_chapters": 2})
    pieces = [{"src0": 0, "src1": 12, "out0": 0, "out1": 12}, {"src0": 16, "src1": 30, "out0": 12, "out1": 26}]
    sents = [{"id": 0, "t0": 1, "t1": 11}, {"id": 1, "t0": 13, "t1": 29}]
    plan = {"chapters": [{"id": 0, "title": "First"}, {"id": 1, "title": "Second"}]}
    chapters, problems = chapters_out(plan, pieces, sents, {0, 1}, 26, ctx)
    assert not problems and chapters[1]["t"] == 12


def test_connector_between_two_restarts_combines_both_removals():
    starts = [0.02, 0.54, 1.94, 2.46, 2.98, 3.5, 4.02, 4.54]
    words = words_of([(w, t, t + 0.5) for w, t in zip("and we and use we we, use we".split(), starts, strict=True)])
    found, pieces, removed = run_cut(words, 5.54)
    assert removed == set(range(6))
    assert len({(t["cut0"], t["cut1"]) for t in found}) == 1
    assert pieces[0]["src0"] >= words[5]["t1"]


def _doubled_connector_take(prefix):
    """A short opener, then "and so so these are really good": the repeat span "and so" is refused by min_piece."""
    spec = list(prefix) + [
        ("and", 1.30, 1.50),
        ("so", 1.45, 1.70),
        ("so", 1.72, 1.95),
        ("these", 1.95, 2.30),
        ("are", 2.30, 2.45),
        ("really", 2.45, 2.80),
        ("good.", 2.80, 3.20),
    ]
    return words_of(spec), 3.8


def _apply_doubled(words, duration):
    from rushes.stages.transcribe import sentences_from_words

    E = {"max_pause": 0.75, "pre_roll": 0.25, "post_roll": 0.32, "min_piece": 0.6, "max_cuts_per_min": 99}
    sents = sentences_from_words(words)
    env = np.full(round(duration / 0.01) + 1, -60.0)
    for w in words:
        env[round(w["t0"] / 0.01) : round(w["t1"] / 0.01) + 1] = -20.0
    env[round(1.30 / 0.01) : round(3.2 / 0.01) + 1] = -20.0  # the copies run together: no quiet frame between them
    found = trims.detect(words, "en", fillers=False, repeats=True, false_starts=False)
    trims.annotate(found, "main")
    trims.refine(found, words, env, 0.01, min_gap=0.12, max_pause=0.75)
    pieces, removed = trims.apply(words, {s["id"] for s in sents}, sents, E, found, duration)
    return found, pieces, removed


def test_min_piece_repeat_removes_one_copy_not_nothing():
    """The connector span is refused by min_piece: one "so" goes instead of keeping both (#430)."""
    words, duration = _doubled_connector_take([("Okay.", 1.0, 1.1)])
    found, pieces, removed = _apply_doubled(words, duration)
    reps = [t for t in found if t["reason"] == "repeat"]
    assert len(reps) == 1, reps
    t = reps[0]
    assert t["action"] == "cut" and t["moved"] == "min_piece" and t["words"] == ["so"], t
    assert len(removed) == 1 and removed <= {2, 3}
    left = [w["w"] for w in words if w["i"] not in removed]
    assert " ".join(left).count("so so") == 0 and "and so" in " ".join(left)
    for p in pieces:
        assert p["src1"] - p["src0"] >= 0.6 - 1e-9, pieces


def test_min_piece_repeat_with_no_room_to_cut_a_single_word_is_left_alone():
    from rushes.trims import _narrow_repeat

    words, _ = _doubled_connector_take([("Okay.", 1.0, 1.1)])
    for w in words:
        w["aligned"] = False  # no aligned times: nothing to cut at
    t = {"reason": "repeat", "w0": 1, "w1": 2, "words": ["and", "so"], "action": "cut", "moved": "connector"}
    assert not _narrow_repeat(t, words, [{"src0": 1.2, "src1": 1.8, "sids": [0]}], [(1.3, 1.7)], 0, {"min_piece": 0.6})
    assert t["w0"] == 1 and t["w1"] == 2 and t["moved"] == "connector"


def test_min_piece_short_removal_is_marked_and_not_kept_again():
    from rushes.trims import _narrow_repeat

    words, _ = _doubled_connector_take([("Okay.", 1.0, 1.1)])
    t = {"reason": "repeat", "w0": 1, "w1": 2, "words": ["and", "so"], "action": "cut", "moved": "connector"}
    assert _narrow_repeat(t, words, [{"src0": 1.2, "src1": 1.8, "sids": [0]}], [(1.3, 1.7)], 0, {"min_piece": 0.6})
    assert t["moved"] == "min_piece_short" and t["w0"] == t["w1"] and t["words"] == ["so"]


def test_min_piece_narrowed_repeat_next_to_another_trim_shares_the_cut():
    """The narrowed copy ends up touching a filler's removal: both are one removal with the same bounds, so no removed
    word stays inside a kept piece."""
    spec = [
        ("Okay.", 1.0, 1.1),
        ("and", 1.30, 1.50),
        ("so", 1.45, 1.70),
        ("so", 1.72, 1.95),
        ("um", 1.97, 2.15),
        ("these", 2.20, 2.50),
        ("are", 2.52, 2.7),
        ("good.", 2.72, 3.2),
    ]
    words, duration = words_of(spec), 3.8
    from rushes.stages.transcribe import sentences_from_words

    E = {"max_pause": 0.75, "pre_roll": 0.25, "post_roll": 0.32, "min_piece": 0.6, "max_cuts_per_min": 99}
    sents = sentences_from_words(words)
    env = np.full(round(duration / 0.01) + 1, -60.0)
    for w in words:
        env[round(w["t0"] / 0.01) : round(w["t1"] / 0.01) + 1] = -20.0
    env[round(1.30 / 0.01) : round(1.70 / 0.01) + 1] = -20.0
    found = trims.detect(words, "en", fillers=True, repeats=True, false_starts=False)
    trims.annotate(found, "main")
    trims.refine(found, words, env, 0.01, min_gap=0.12, max_pause=0.75)
    pieces, removed = trims.apply(words, {s["id"] for s in sents}, sents, E, found, duration)
    cuts = [t for t in found if t["action"] == "cut"]
    assert len({(t["cut0"], t["cut1"]) for t in cuts}) <= 1 or not any(t.get("moved") == "min_piece" for t in cuts), cuts
    for w in words:
        if w["i"] in removed:
            assert not any(p["src0"] + 1e-6 < w["t1"] and w["t0"] < p["src1"] - 1e-6 for p in pieces), (w, pieces)


def test_min_piece_repeat_is_removed_even_when_every_single_so_leaves_a_short_piece():
    """Real word times of nasa-gavin-60 w88-w98 ("... other direction. And so so these are really large"), min_piece 0.8:
    neither "so" can go without a piece under 0.8 s, and the doubled "so" in the master is worse (#430)."""
    spec = [("in", 35.92, 35.96), ("the", 36.02, 36.1), ("other", 36.18, 36.34), ("direction.", 36.4, 36.82),
            ("And", 37.56, 37.70), ("so", 37.68, 37.78), ("so", 38.0, 38.06), ("these", 38.16, 38.34), ("are", 38.42, 38.48),
            ("really", 39.6, 39.9), ("large", 40.0, 40.4)]  # fmt: skip
    words, duration = words_of(spec), 41.5
    from rushes.stages.transcribe import sentences_from_words

    E = {"max_pause": 0.9, "pre_roll": 0.35, "post_roll": 0.1, "min_piece": 0.8, "max_cuts_per_min": 99}
    sents = sentences_from_words(words)
    env = np.full(round(duration / 0.01) + 1, -60.0)
    for w in words:
        env[round(w["t0"] / 0.01) : round(w["t1"] / 0.01) + 1] = -20.0
    env[round(37.56 / 0.01) : round(37.78 / 0.01) + 1] = -20.0  # and + the first so run together
    found = trims.detect(words, "en", fillers=False, repeats=True, false_starts=False)
    trims.annotate(found, "main")
    trims.refine(found, words, env, 0.01, min_gap=0.12, max_pause=0.75)
    pieces, removed = trims.apply(words, {s["id"] for s in sents}, sents, E, found, duration)
    reps = [t for t in found if t["reason"] == "repeat"]
    assert reps and reps[0]["action"] == "cut", reps
    assert len(removed) >= 1
    left = " ".join(w["w"].lower().strip(".") for w in words if w["i"] not in removed)
    assert "so so" not in left, left
    for w in words:
        if w["i"] in removed:
            assert not any(p["src0"] + 1e-6 < w["t1"] and w["t0"] < p["src1"] - 1e-6 for p in pieces), (w, pieces)


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("Um,", "um"),
        ("  Don't! ", "don't"),
        ("...", ""),
        ("'Don't'", "don't"),
    ],
)
def test_norm_strips_edge_punctuation(word, expected):
    assert trims.norm(word) == expected


def test_removed_slack_respects_the_two_frame_cap():
    assert trims.removed_slack(0.0) == 0.0
    assert trims.removed_slack(0.2) == pytest.approx(0.05)
    assert trims.removed_slack(1.0) == pytest.approx(2 * trims.FRAME_SLACK)

    # Shorter words must not get more slack than longer words.
    durations = (0.0, 0.05, 0.1, 0.2, 0.5, 1.0)
    slacks = [trims.removed_slack(duration) for duration in durations]
    assert slacks == sorted(slacks)


def test_an_abandoned_sentence_takes_the_word_that_led_into_it():
    """NASA 42-45 s: "Uh, and we are seeing the impacts of those. We're seeing those impacts" kept the "and" as a
    0.6 s piece of its own between two jump cuts, and its lone caption failed QA."""
    w = seq("the planet. Uh, and we are seeing the impacts of those. We're seeing those impacts in heat waves.")
    sent_of = {k: 0 if k < 2 else 1 if k < 11 else 2 for k in range(len(w))}
    assert [(t["reason"], " ".join(t["words"])) for t in detect(w, sent_of=sent_of)] == [
        ("filler", "Uh,"),
        ("false_start", "and we are seeing the impacts of those."),
    ]


def test_a_sentence_that_keeps_a_word_keeps_its_opener():
    w = seq("And today we are seeing the impacts of those. We're seeing those impacts in heat waves.")
    sent_of = {k: 0 if k < 9 else 1 for k in range(len(w))}
    assert [" ".join(t["words"]) for t in detect(w, sent_of=sent_of)] == ["we are seeing the impacts of those."]


@pytest.mark.parametrize(
    ("text", "count", "reason", "why", "expected"),
    [
        ("in the, in the late", 2, "repeat", "tight", {0, 1}),
        ("We're still, we're still on", 2, "repeat", "min_piece", {0, 1}),
        ("l’été dernier, l’été dernier ici", 2, "repeat", "unaligned", {0, 1}),
        ("we are still, we're still on", 3, "false_start", "tight", {0, 1, 2}),
        ("and the year before, and the year before that", 4, "false_start", "tight", set()),
        ("we started, we stopped", 2, "false_start", "tight", set()),
        ("very, very", 1, "repeat", "tight", set()),
        ("no, no", 1, "repeat", "unaligned", set()),
        ("many, many", 1, "repeat", "tight", set()),
        ("in the, in the late", 2, "repeat", "veto", set()),
        ("in the, in the late", 2, "repeat", "profile", set()),
    ],
)
def test_caption_restart(text, count, reason, why, expected):
    found = [dict(reason=reason, action="keep", why=why, w0=0, w1=count - 1)]
    words = seq(text)
    assert trims.caption_only(found, words, lang="fr" if text.startswith("l’été") else "en") == expected
    assert not trims.caption_only(found, words, clean_repeats=False)
    assert not trims.caption_only(found, words, protected={0})


@pytest.mark.parametrize("clean", [True, False])
def test_kept_restarts_cover_the_first_attempt(tmp_path, clean):
    from rushes.artifacts import read_artifact
    from rushes.stages.captions import captions
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, timing="asr", **{"cut.repeats": "remove", "captions.clean_repeats": clean, "captions.place": "off"})
    words = read_artifact(ctx.w("words.json"), "words")
    for w, text in zip(words, "We're still, we're still here. It is, is sitting.".split(), strict=True):
        w["w"] = text
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    edl = build_edl(ctx)
    assert edl.get("caption_dropped_words", []) == ([0, 1, 6] if clean else [])
    assert not edl.get("trimmed_words")
    captions(ctx)
    ow = read_artifact(ctx.w("words_out.json"), "words_out")
    assert ow[0][0] == pytest.approx(words[0]["t0"] - edl["pieces"][0]["src0"], abs=1e-6)
    assert len(ow) == (6 if clean else 9)
    if clean:
        for path in [ctx.w("captions.ass"), ctx.o("captions.srt"), ctx.o("captions.vtt")]:
            assert "still," not in path.read_text() and "is," not in path.read_text()
        cues = read_artifact(ctx.w("captions.json"), "captions")["cues"]
        assert cues[0]["t0"] <= ow[0][0] + 1 / 30
        assert all(c["t1"] - c["t0"] >= 0.5 for c in cues)


@pytest.mark.parametrize("copy", [2, 3])
def test_a_double_the_cut_had_no_room_for_is_known_by_either_copy(copy):
    """The cut tries the first "so" of "so, so these are", then the second, and records the last one it tried."""
    w = seq("other direction. so, so these are really large")
    trim = {"reason": "repeat", "action": "keep", "why": "min_piece", "w0": copy, "w1": copy, "words": [w[copy]["w"]]}
    assert trims.leftovers(w)["doubles"], "without a reason on record it stays a finding"
    assert not trims.leftovers(w, allowed=trims.kept_words([trim], w))["doubles"]


def test_a_kept_word_does_not_excuse_its_neighbour():
    w = seq("we went to to the shop and and home")
    assert trims.kept_words([{"reason": "repeat", "w0": 3, "w1": 3}], w) == {2, 3}
    assert trims.kept_words([{"reason": "filler", "w0": 3, "w1": 3}, {"reason": "repeat", "w0": 5, "w1": 5}], w) == {3, 5}


def test_parallel_apples_keep_both_colours():
    assert detect(seq("I love red apples. I love green apples."), sent_of={i: i // 4 for i in range(8)}) == []


@pytest.mark.parametrize("key", [trims.anchor, trims.decision_id])
def test_opener_veto_survives_extension(key):
    found = detect(words_of(RAN_ON), sent_of=RAN_ON_SENTS)
    ref = key("main", RAN_ON[1][1], RAN_ON[7][2])
    assert trims.annotate(found, "main", keep=[ref]) == []
    assert found[0]["action"] == "keep" and found[0]["w0"] == 0


@pytest.mark.parametrize(("clean", "keep", "want"), [(True, [], [0, 1]), (False, [], []), (True, [0], [])])
def test_a_broken_word_leaves_the_captions(tmp_path, clean, keep, want):
    """#693: the cut records it, so captions and qa agree; a sentence the user keeps stays as said."""
    from rushes.artifacts import read_artifact
    from rushes.stages.cut import build_edl

    ctx = make_ctx(tmp_path, timing="asr", **{"captions.clean_repeats": clean})
    words = read_artifact(ctx.w("words.json"), "words")
    for w, text in zip(words, "A fi- it's the fifth one. Here we are.".split(), strict=True):
        w["w"] = text
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    (ctx.take / "edits.json").write_text(json.dumps({"keep": keep}))
    assert build_edl(ctx).get("caption_dropped_words", []) == want
