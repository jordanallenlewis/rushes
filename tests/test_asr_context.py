"""ASR context and flags (DESIGN P0.8: OSS-01, 02, 10, 11): the primer and the vocabulary reach every recogniser window,
hallucinations in long pauses are checked, and whisper-cli carries its prompt and uses the stage's CPU share."""

from __future__ import annotations

import inspect
import json
import sys
import types

import numpy as np
import pytest
import soundfile as sf

from rushes.engines.asr import ASR, HALLUCINATION_SILENCE_S, AsrReq
from rushes.engines.ports import EngineCtx
from rushes.engines.remote import encode_value
from rushes.stages import transcribe as tr

from .conftest import heard_voice

PRIMER = tr.VERBATIM_PROMPTS["en"]


@pytest.mark.parametrize("bad", [(0,), (0, 1), (3,)], ids=["one", "consecutive", "last"])
@pytest.mark.parametrize("engine", ["sidecar", "faster-whisper"])
def test_repair_word_ends_before_grouping(ctx_factory, monkeypatch, capsys, bad, engine):
    from rushes import shorts_choice
    from rushes.artifacts import read_artifact

    monkeypatch.setattr("rushes.util.QUIET", False)
    ctx = ctx_factory(**{"transcribe.engine": engine, "transcribe.align": "none"})
    starts = [0.1, 0.2, 1.1, 1.6]
    words = [
        {"w": text, "t0": start, "t1": start + (-0.05 if i in bad else 0.2)}
        for i, (text, start) in enumerate(zip("We can go now.".split(), starts))
    ]
    heard_voice(ctx.w("voice.wav"), 1.7)
    if engine == "sidecar":
        (ctx.take / "transcript.json").write_text(json.dumps(words))
    else:
        monkeypatch.setattr(tr, "run", lambda *a, **kw: None)
        monkeypatch.setattr(tr, "faster_whisper", lambda *a, **kw: words)
    tr.transcribe(ctx)
    edl = {"pieces": [{"src0": 0, "src1": 1.7, "out0": 0, "out1": 1.7}]}
    assert len(shorts_choice.edited_words(ctx.work, edl)) == 4
    fixed = read_artifact(ctx.w("words.json"), "words")
    assert [w["t0"] for w in fixed] == starts
    assert [w["t1"] for w in fixed] == pytest.approx([0.2 if 0 in bad else 0.3, 0.4, 1.3, 1.7 if 3 in bad else 1.8])
    assert read_artifact(ctx.w("sentences.json"), "sentences")[-1]["t1"] == fixed[-1]["t1"]
    assert f"Repaired {len(bad)} word" in capsys.readouterr().err


@pytest.mark.parametrize("end", ["NaN", "bad", None, 1.0])
def test_unusable_word_time_names_the_first_word(ctx_factory, monkeypatch, end):
    ctx = ctx_factory(**{"transcribe.engine": "sidecar"})
    monkeypatch.setattr(tr, "align_mode", lambda *args: ("ctc", "ok"))
    monkeypatch.setattr(tr, "align_ctc", lambda *args: pytest.fail("started alignment with unusable times"))
    heard_voice(ctx.w("voice.wav"), 1.1)
    words = [{"w": "Wait", "t0": 1.2, "t1": end}, {"w": "here.", "t0": 2.0, "t1": "Infinity"}]
    (ctx.take / "transcript.json").write_text(json.dumps(words))
    with pytest.raises(tr.StageFailed, match=r"Wait.*1\.2"):
        tr.transcribe(ctx)
    assert not ctx.w("words.json").exists() and not ctx.w("sentences.json").exists()


def test_repair_without_a_measured_word_length(ctx_factory):
    from rushes.artifacts import read_artifact

    ctx = ctx_factory(**{"transcribe.engine": "sidecar"})
    words = [{"w": "Go", "t0": 0.2, "t1": 0.2}, {"w": "now.", "t0": 0.5, "t1": 0.4}]
    (ctx.take / "transcript.json").write_text(json.dumps(words))
    tr.transcribe(ctx)
    point, last = read_artifact(ctx.w("words.json"), "words")
    assert point["t0"] == point["t1"] == 0.2
    assert 0.5 < last["t1"] <= 1.0


def _capture(monkeypatch, tmp_path):
    wav = tmp_path / "voice16.wav"
    sf.write(wav, np.zeros(1600, np.float32), 16000, subtype="PCM_16")
    seen: dict = {}

    class WhisperModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio, **kw):
            seen.update(kw)
            return iter([]), types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel, __version__="1.2"))
    run = ASR.engines()["asr/faster-whisper"].fn
    return wav, seen, lambda req: run(req, EngineCtx("cpu", tmp_path, {}, lambda m: None))


def test_context_goes_to_every_window_as_hotwords(monkeypatch, tmp_path):
    """faster-whisper 1.2.1 with condition_on_previous_text off resets the prompt after each 30 s window, so the
    initial prompt alone primes only the first; hotwords are in every window's prompt."""
    wav, seen, run = _capture(monkeypatch, tmp_path)
    ctx_text = tr.asr_context(PRIMER, ["Siobhan Nguyen", "GISTEMP"])
    run(AsrReq(wav, "tiny", "en", PRIMER, ctx_text))
    assert seen["hotwords"] == ctx_text and seen["initial_prompt"] is None  # the primer is in the hotwords already
    assert seen["hallucination_silence_threshold"] == HALLUCINATION_SILENCE_S == 2.0
    assert seen["word_timestamps"] is True and seen["vad_filter"] is False and seen["condition_on_previous_text"] is False


def test_without_context_the_old_request_is_unchanged(monkeypatch, tmp_path):
    wav, seen, run = _capture(monkeypatch, tmp_path)
    run(AsrReq(wav, "tiny", "en", PRIMER))
    assert seen["initial_prompt"] == PRIMER and seen["hotwords"] is None


def test_the_installed_faster_whisper_takes_these_arguments():
    fw = pytest.importorskip("faster_whisper")
    params = inspect.signature(fw.WhisperModel.transcribe).parameters
    assert {"hotwords", "hallucination_silence_threshold", "initial_prompt", "condition_on_previous_text"} <= set(params)
    # the upstream behaviour this relies on: hotwords are added to the prompt of every window (get_prompt)
    src = inspect.getsource(fw.WhisperModel.get_prompt)
    assert "hotwords" in src and "previous_tokens" in src


def test_hotwords_are_optional_on_the_wire(tmp_path):
    """A worker on an older build ignores the field instead of refusing the job."""
    wav = tmp_path / "a.wav"
    wav.write_bytes(b"x")
    doc = encode_value(AsrReq(wav, "tiny", "en", "p", "p, X."), {})
    assert doc["fields"]["hotwords"] == "p, X." and "hotwords" in doc["optional"]


def test_vocabulary_pack_dedupes_caps_and_keeps_order(ctx_factory):
    vocab = ["Siobhan Nguyen", "GISTEMP", "  gistemp ", "Ollama"]
    ctx = ctx_factory(**{"transcribe.vocabulary": vocab, "lint.proper": {"rushes": "Rushes", "ollama": "Ollama"}})
    assert tr.asr_vocabulary(ctx) == (["Siobhan Nguyen", "GISTEMP", "Ollama", "Rushes"], 0)
    many = ctx_factory(**{"transcribe.vocabulary": [f"Term{i}" for i in range(tr.VOCAB_MAX + 5)]})
    terms, dropped = tr.asr_vocabulary(many)
    assert len(terms) == tr.VOCAB_MAX and dropped == 5 and terms[0] == "Term0"
    assert tr.asr_vocabulary(ctx_factory()) == ([], 0)


def test_context_text():
    assert tr.asr_context(None, []) is None
    assert tr.asr_context(PRIMER, []) == PRIMER
    assert tr.asr_context(None, ["A", "B c"]) == "A, B c."
    assert tr.asr_context(PRIMER, ["A"]) == PRIMER + " A."


def _stage_context(ctx, monkeypatch, tmp_path):
    """The text every recogniser window of the transcribe stage is given: the first pass, then a second look."""
    heard_voice(ctx.w("voice.wav"))
    sf.write(ctx.w("voice16.wav"), np.zeros(16000, np.float32), 16000)
    seen = []

    def recognise(_ctx, _wav, _prompt=None, *, context=None, **_k):
        seen.append(context)
        return [{"w": "Hi.", "t0": 0.1, "t1": 0.3}]

    def second_look(words, _speech, _duration, decode, timing):
        decode(0.0, 0.5)
        return words, []

    monkeypatch.setattr(tr, "asr_engine", lambda _ctx: "faster-whisper")
    monkeypatch.setattr(tr, "faster_whisper", recognise)
    monkeypatch.setattr(tr, "run", lambda *a, **k: None)
    monkeypatch.setattr("rushes.transcript_fit.repair", second_look)
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda _wav: [])
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda _wav: [(0.0, 0.5)])
    tr.transcribe(ctx)
    return seen, json.loads(ctx.w("transcribe.json").read_text())


def test_every_window_is_asked_for_written_sentences(ctx_factory, monkeypatch, tmp_path):
    """Whisper picks a style per 30 s window: without a text to follow, one window came back without capitals and full
    stops and the next with them, so the first half of a take was one endless sentence."""
    ctx = ctx_factory(**{"transcribe.language": "en-US", "transcribe.vocabulary": ["GISTEMP"]})
    seen, record = _stage_context(ctx, monkeypatch, tmp_path)
    assert seen == [tr.STYLE_PROMPTS["en"] + " GISTEMP."] * 2
    assert record["verbatim"] is False  # a style, not the fillers


def test_the_verbatim_primer_sets_the_style_itself(ctx_factory, monkeypatch, tmp_path):
    ctx = ctx_factory(**{"transcribe.language": "en", "transcribe.verbatim": "on"})
    seen, record = _stage_context(ctx, monkeypatch, tmp_path)
    assert seen == [PRIMER, tr.STYLE_PROMPTS["en"]]  # the second look is never asked for fillers
    assert record["verbatim"] is True


def test_style_prompts_show_capitals_and_marks_and_never_steer_the_language(ctx_factory):
    assert set(tr.STYLE_PROMPTS) == set(tr.VERBATIM_PROMPTS)
    for text in tr.STYLE_PROMPTS.values():
        assert text[0].isupper() and text.endswith(".") and text.count(".") >= 2 and "," in text
    assert tr.style_prompt(ctx_factory(**{"transcribe.language": "auto"})) is None
    assert tr.style_prompt(ctx_factory(**{"transcribe.language": "ja"})) is None


def test_whisper_cli_carries_the_context_and_uses_the_stage_share(ctx_factory, monkeypatch, tmp_path):
    model = tmp_path / "ggml-small.bin"
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "/bin/true")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    ctx = ctx_factory(**{"transcribe.language": "en"})
    calls = []

    def fake_run(argv, **_k):
        calls.append([str(a) for a in argv])
        ctx.w("whisper.json").parent.mkdir(parents=True, exist_ok=True)
        ctx.w("whisper.json").write_text(json.dumps({"transcription": []}))

    monkeypatch.setattr(tr, "run", fake_run)
    from rushes import compute

    with compute.share(3):
        tr.whisper_cpp(ctx, tmp_path / "v.wav", PRIMER, context=tr.asr_context(PRIMER, ["GISTEMP"]))
    argv = calls[0]
    assert argv[argv.index("--prompt") + 1] == PRIMER + " GISTEMP." and "--carry-initial-prompt" in argv
    assert argv[argv.index("-t") + 1] == "3"
    with compute.share(16):
        tr.whisper_cpp(ctx, tmp_path / "v.wav")
    assert calls[-1][calls[-1].index("-t") + 1] == str(tr.WHISPER_CPP_THREADS_MAX)  # ggml spin-waits when oversubscribed
    calls.pop()
    assert "-mc" not in argv  # whisper.cpp v1.9.6: a zero text context drops the carried prompt as well
    tr.whisper_cpp(ctx, tmp_path / "v.wav")
    assert "--prompt" not in calls[1] and "--carry-initial-prompt" not in calls[1]


@pytest.mark.parametrize(
    ("name", "preset"),
    [
        ("ggml-small.en.bin", "small.en"),
        ("ggml-large-v3-turbo.bin", "large.v3.turbo"),
        ("ggml-large-v3-turbo-q5_0.bin", "large.v3.turbo"),
        ("ggml-medium.en-q5_0.bin", "medium.en"),
        ("ggml-base.bin", "base"),
        ("my-finetune.bin", None),
    ],
)
def test_dtw_preset_from_the_model_file(name, preset):
    assert tr.dtw_preset(f"/models/{name}") == preset


def test_whisper_cli_dtw_times_replace_the_heuristic(ctx_factory, monkeypatch, tmp_path):
    """-dtw needs -nfa (v1.9.6 drops DTW when flash attention is on, its default); word starts come from t_dtw."""
    model = tmp_path / "ggml-small.en.bin"
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "/bin/true")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    ctx = ctx_factory(**{"transcribe.language": "en"})
    tok = lambda text, a, b, dtw: {"text": text, "offsets": {"from": a, "to": b}, "t_dtw": dtw}  # noqa: E731
    doc = {"transcription": [{"tokens": [tok(" Hello", 0, 900, 42), tok(" wor", 900, 1400, 95), tok("ld", 1400, 1800, 99),
                                         tok(" again", 1800, 2000, -1)]}]}  # fmt: skip
    calls = []

    def fake_run(argv, **_k):
        calls.append([str(a) for a in argv])
        ctx.w("whisper.json").parent.mkdir(parents=True, exist_ok=True)
        ctx.w("whisper.json").write_text(json.dumps(doc))

    monkeypatch.setattr(tr, "run", fake_run)
    words = tr.whisper_cpp(ctx, tmp_path / "v.wav", dtw=True)
    argv = calls[0]
    assert argv[argv.index("-dtw") + 1] == "small.en" and "-nfa" in argv
    assert [(w["w"], w["t0"], w["t1"]) for w in words] == [("Hello", 0.42, 0.9), ("world", 0.95, 1.8), ("again", 1.8, 2.0)]
    heuristic = tr.whisper_cpp(ctx, tmp_path / "v.wav")  # aligned later by CTC: no DTW, no flash-attention cost
    assert "-dtw" not in calls[1] and "-nfa" not in calls[1] and heuristic[0]["t0"] == 0.0


def test_whisper_cli_dtw_words_of_several_tokens_stay_ordered(ctx_factory, monkeypatch, tmp_path):
    """Real small.en output on the NASA take: " 20" + "23" had heuristic offsets 0-7 s but DTW 10.26 s; the word must
    end after it starts and before the next word starts."""
    model = tmp_path / "ggml-small.en.bin"
    model.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "/bin/true")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    ctx = ctx_factory(**{"transcribe.language": "en"})
    tok = lambda text, a, b, dtw: {"text": text, "offsets": {"from": a, "to": b}, "t_dtw": dtw}  # noqa: E731
    doc = {"transcription": [{"tokens": [tok(" 20", 0, 3500, 1026), tok("23", 3500, 7000, 1086),
                                         tok(" was", 12040, 12060, 1204), tok(" hot", 12060, 14000, 1230)]}]}  # fmt: skip

    def fake_run(argv, **_k):
        ctx.w("whisper.json").parent.mkdir(parents=True, exist_ok=True)
        ctx.w("whisper.json").write_text(json.dumps(doc))

    monkeypatch.setattr(tr, "run", fake_run)
    words = tr.whisper_cpp(ctx, tmp_path / "v.wav", dtw=True)
    assert [(w["w"], w["t0"]) for w in words] == [("2023", 10.26), ("was", 12.04), ("hot", 12.3)]
    assert words[0]["t1"] == pytest.approx(10.88) and words[1]["t1"] == pytest.approx(12.06)
    assert all(a["t0"] < a["t1"] <= b["t0"] for a, b in zip(words, words[1:]))


def test_token_boundaries_reach_alignment_and_transcript(monkeypatch, tmp_path, ctx_factory):
    from rushes.artifacts import read_artifact

    wav, _, run = _capture(monkeypatch, tmp_path)
    parts = [" Some", "thing", " long", "-term", " costs", " 2", ",000.", " Next", " -option"]

    def decode(*args, **kwargs):
        words = [types.SimpleNamespace(word=w, start=i, end=i + 1) for i, w in enumerate(parts)]
        return iter([types.SimpleNamespace(words=words)]), types.SimpleNamespace(language="en")

    monkeypatch.setattr(sys.modules["faster_whisper"].WhisperModel, "transcribe", decode)
    result = run(AsrReq(wav, "tiny", "en"))
    assert result.version == "1.2"
    ctx = ctx_factory(**{"transcribe.engine": "faster-whisper", "transcribe.language": "en"})
    monkeypatch.setattr(tr, "run", lambda *a, **kw: None)

    def recognise(*args, language_out, **kw):
        language_out["version"] = result.version
        return result.words

    monkeypatch.setattr(tr, "faster_whisper", recognise)
    monkeypatch.setattr(tr, "align_mode", lambda *a: ("ctc", "test"))

    def align(ctx, path, words):
        assert [w["w"] for w in words] == ["Something", "long-term", "costs", "2,000.", "Next", "-option"]
        assert words[3] == {"w": "2,000.", "t0": 5, "t1": 7}
        return [dict(w, aligned=True, asr_t0=w["t0"], asr_t1=w["t1"]) for w in words]

    monkeypatch.setattr(tr, "align_ctc", align)
    heard_voice(ctx.w("voice.wav"))
    tr.transcribe(ctx)
    record = read_artifact(ctx.w("transcribe.json"), "transcribe")
    assert record["version"] == "1.2" and record["alignment"]["version"].startswith("wav2vec2-base-960h-onnx@")
    words = read_artifact(ctx.w("words.json"), "words")
    assert [w["i"] for w in words] == list(range(6))
    assert [(s["w0"], s["w1"], s["text"]) for s in read_artifact(ctx.w("sentences.json"), "sentences")] == [
        (0, 3, "Something long-term costs 2,000."),
        (4, 5, "Next -option"),
    ]
    assert "Something long-term costs 2,000." in ctx.w("transcript.txt").read_text()


def test_markerless_continuations_and_number_consumers():
    from rushes.align import spell_number
    from rushes.stages.captions import accent_marks
    from rushes.stages.graphics import _phrase_times

    parts = "D .C., long -term 2 ,000 100 ,000 years l’ été c ’est l 'heure a - b 3 -5".split()
    words = tr.join_words([dict(w=w, i=i, t0=i, t1=i + 1) for i, w in enumerate(parts)])
    assert [w["w"] for w in words] == [
        "D.C.,",
        "long-term",
        "2,000",
        "100,000",
        "years",
        "l’été",
        "c’est",
        "l'heure",
        "a",
        "-",
        "b",
        "3",
        "-5",
    ]
    ow = [[w["t0"], w["t1"], w["w"]] for w in words]
    assert _phrase_times(ow, "long-term 2,000") == [2]
    assert _phrase_times(ow, "100,000 years") == _phrase_times(ow, "100000 years") == [6]
    assert _phrase_times(ow, "100") == []
    assert accent_marks(ow[:5], {"accent_numbers": True}) == {2, 3}
    assert spell_number("100,000") == "one hundred thousand"


def test_joined_alignment_is_conservative():
    first = dict(w="long", i=0, t0=0, t1=1, asr_t0=0.1, asr_t1=1, aligned=True, gap_t0=0, gap_t1=1)
    last = dict(w="-term", i=1, t0=1, t1=2, asr_t0=1, asr_t1=2.2, aligned=False, placed="asr")
    assert tr.join_words([first, last]) == [
        dict(w="long-term", i=0, t0=0, t1=2, asr_t0=0.1, asr_t1=2.2, aligned=False, placed="asr")
    ]


def test_equal_dtw_starts_keep_word_order(ctx_factory, monkeypatch, tmp_path):
    ctx = ctx_factory()
    model = tmp_path / "ggml-small.bin"
    model.touch()
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    monkeypatch.setenv("RUSHES_WHISPER_BIN", "whisper-cli")
    monkeypatch.setattr(tr, "run", lambda *a, **kw: None)
    tokens = [{"text": " " + w, "offsets": {"from": 0, "to": 500}, "t_dtw": t} for w, t in zip(["do", "not", "go"], [42, 42, -1])]
    ctx.work.mkdir(parents=True, exist_ok=True)
    ctx.w("whisper.json").write_text(json.dumps({"transcription": [{"tokens": tokens}]}))
    words = tr.whisper_cpp(ctx, tmp_path / "v.wav", dtw=True)
    assert [w["w"] for w in words] == ["do", "not", "go"]
    assert all(w["t0"] < w["t1"] for w in words)
    assert all(a["t1"] <= b["t0"] for a, b in zip(words, words[1:]))


def test_whisper_model_override_changes_key(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"transcribe.engine": "whisper.cpp", "transcribe.align": "off"})
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", "ggml-small.bin")
    first = tr._key_values(ctx, {})
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", "ggml-medium.bin")
    assert tr._key_values(ctx, {}) != first


@pytest.mark.parametrize("ext", ["srt", "vtt"])
def test_sidecar_preserves_option_spacing(tmp_path, ext):
    side = tmp_path / f"transcript.{ext}"
    side.write_text("00:00:00.000 --> 00:00:01.000\nls -l\n")
    assert [w["w"] for w in tr.join_words(tr.read_sidecar(side))] == ["ls", "-l"]


def test_names_the_run_shows_reach_the_recogniser(ctx_factory):
    """#693: the title and the cards name missions and instruments; only those names are in the cache key."""
    from rushes.pipeline import REGISTRY

    st = REGISTRY["transcribe"]
    shown = {"package.title": "What ICESat saw", "graphics.callouts": {"air": {"title": "AIRS", "hold": 3.0}}}
    ctx = ctx_factory(**{"transcribe.vocabulary": ["Voyager"], **shown})
    assert tr.asr_vocabulary(ctx) == (["Voyager", "ICESat", "AIRS"], 0)
    values = {"transcribe": {}, **shown}
    assert st.key_values(ctx, values) == {"transcribe": {}, "transcribe.names": ["ICESat", "AIRS"]}
    assert st.key_values(ctx_factory(), {"transcribe": {}, "package.title": ""}) == {"transcribe": {}}


def test_the_five_split_tokens_join_into_written_words():
    """#369: the pairs faster-whisper splits, with and without its own word boundaries."""
    want = ["long-term", "post-docs", "2,000", "20,000", "100,000"]
    pairs = ["long -term", "post -docs", "2 ,000", "20 ,000", "100 ,000"]
    raw = [dict(w=w, t0=i, t1=i + 1) for i, w in enumerate(" ".join(pairs).split())]
    out = tr.join_words(raw)
    assert [w["w"] for w in out] == want
    assert [(w["t0"], w["t1"]) for w in out] == [(i, i + 2) for i in range(0, 10, 2)]
    spaced = tr.join_words([dict(w, _space=i % 2 == 0) for i, w in enumerate(raw)])
    assert [w["w"] for w in spaced] == want


def test_worker_version_survives_the_wire():
    from rushes.engines.asr import AsrRes
    from rushes.engines.remote import decode_value

    doc = encode_value(AsrRes([], version="1.2"), {})
    assert "version" in doc["optional"]
    assert decode_value(doc, None, ("rushes.",)).version == "1.2"
    del doc["fields"]["version"]
    assert not decode_value(doc, None, ("rushes.",)).version
