"""Speech choices, recognition and cache reuse. No weights or network."""

import pytest

from rushes import languages


def test_no_last_file_wins():
    first = languages.decision("auto", "es", 0.99)
    last = languages.decision("auto", "en", 0.95)
    assert languages.common({"a": first, "b": last}) == ""
    assert languages.common({"a": first, "b": first}) == "es"
    assert languages.common({"a": first, "b": {"silent": True}}) == "es"
    assert not languages.decision("auto", "en", 0.5)["confirmed"]
    assert languages.decision("es-MX", "en", 0.5)["confirmed"] == "es-MX"


def test_detect_then_prompt_both_readers(ctx_factory, monkeypatch):
    from rushes.stages import transcribe as T

    calls = []

    def fake(ctx, wav, prompt=None, *, language_out, context=None, **options):
        lang = T._lang(ctx)
        calls.append((lang, context, T.faster_whisper_model(ctx)))
        language_out.update(language="es", confidence=0.97)
        return [{"w": "¿Cómo?", "t0": 0, "t1": 1}]

    for engine, name in [("faster-whisper", "faster_whisper"), ("whisper.cpp", "whisper_cpp")]:
        monkeypatch.setattr(T, name, fake)
        for language in ("auto", "es-MX"):
            ctx = ctx_factory(**{"transcribe.language": language})
            calls.clear()
            got = T.hear(ctx, ctx.w("dummy.wav"), engine, "none")
            assert calls[-1] == ("es", T.STYLE_PROMPTS["es"], "small")
            assert got["record"]["confirmed"] == ("es" if language == "auto" else language)
            if language == "auto":
                assert len(calls) == 2 and calls[0] == ("auto", None, "small")
                assert got["record"]["confidence"] == 0.97
            else:
                assert len(calls) == 1


def test_english_alignment_after_detection(ctx_factory, monkeypatch):
    from rushes.stages import transcribe as T

    calls = []

    def listen(ctx, wav, prompt=None, *, language_out, **opts):
        language_out.update(language="en", confidence=0.98)
        calls.append((T._lang(ctx), prompt))
        return [{"w": "Um", "t0": 0, "t1": 1}]

    monkeypatch.setattr(T, "faster_whisper", listen)
    monkeypatch.setattr(T, "align_mode", lambda ctx, engine: ("ctc", "ok"))
    monkeypatch.setattr(T, "align_ctc", lambda ctx, wav, words: [dict(w, aligned=True) for w in words])
    for language in ("auto", "en"):
        ctx = ctx_factory(**{"transcribe.language": language, "cut.fillers": "remove"})
        got = T.hear(ctx, ctx.w("dummy.wav"), "faster-whisper", "ctc" if language == "en" else "none")
        assert got["words"][0]["aligned"]
    assert calls == [("auto", None)] + [("en", T.VERBATIM_PROMPTS["en"])] * 2


def test_srt_needs_confirmation_and_manual_choice_wins(ctx_factory):
    from rushes.stages import transcribe as T

    ctx = ctx_factory(**{"transcribe.language": "auto"})
    (ctx.take / "transcript.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHola\n", encoding="utf-8")
    T.transcribe(ctx)
    assert languages.confirmed(ctx) == ""
    ctx.profile.values["transcribe.language"] = "es-MX"
    T.transcribe(ctx)
    assert languages.confirmed(ctx) == "es-MX"


def test_a_spoken_script_is_english_only_with_clear_words():
    assert languages.of_script("Open the settings and pick a plan.") == "en"
    assert languages.of_script("Wir sind in Berlin. Was will man mehr?") == ""
    assert languages.of_script("Abre los ajustes y elige un plan.") == ""
    assert languages.of_script("Открой the settings and go.") == ""
    assert languages.of_script("Settings, plan, done.") == ""


def test_language_explanation_once():
    guessed = languages.decision("auto", "es", 0.94)
    assert languages.describe({"a": guessed, "b": guessed}).startswith("Spanish, heard automatically.")
    uncertain = languages.decision("auto", "es", 0.3)
    line = languages.describe({"a": guessed, "b": uncertain})
    assert line.count("fillers and repeats") == 1
    assert "unclear" in line and line.count("--set transcribe.language=es") == 1
    assert "English" in line and "keeps all takes" in line
    assert not languages.describe({"a": {"silent": True}})


def test_native_stops_and_source_times():
    from rushes import speech_text
    from rushes.stages.transcribe import sentences_from_words

    for lang, parts, expected in [
        ("hi", ["धी", "रे", "चलो।", "ठीक", "है।"], ["धीरे चलो।", "ठीक है।"]),
        ("ar", ["آه،", "هل", "هذا", "صحيح؟", "نعم؟"], ["آه، هل هذا صحيح؟", "نعم؟"]),
        ("ja", ["今日", "は", "晴れ", "です。", "次", "は？"], ["今日は晴れです。", "次は？"]),
        ("zh", ["看", "看", "这个。", "好不好？"], ["看看这个。", "好不好？"]),
        ("es", ["Es", "fácil.", "¿", "Lo", "ves", "?"], ["Es fácil.", "¿Lo ves?"]),
    ]:
        raw = [dict(w=w, t0=i / 4, t1=i / 4 + 0.23, i=i) for i, w in enumerate(parts)]
        if lang == "hi":
            raw[1]["_space"] = False
        words = speech_text.timed(raw, lang)
        assert [(w["t0"], w["t1"]) for w in words] == [(w["t0"], w["t1"]) for w in raw]
        assert [s["text"] for s in sentences_from_words(words, lang=lang)] == expected


def test_cue_times_are_not_word_times(tmp_path):
    from rushes.stages.transcribe import sidecar_words

    sub = tmp_path / "a.srt"
    sub.write_text("1\n00:00:01,500 --> 00:00:03,200\n今日は\n晴れです。\n", encoding="utf-8")
    assert sidecar_words(sub, "ja") == [{"cue": True, "w": "今日は晴れです。", "t0": 1.5, "t1": 3.2}]


def test_subtitle_tags_round_trip_with_intro(ctx_factory):
    import pysubs2

    from rushes.stages.captions import _save_tracks
    from rushes.stages.transcribe import _sidecar, sidecar_words

    ctx = ctx_factory(**{"transcribe.language": "es-MX"})
    subtitles = pysubs2.SSAFile()
    subtitles.append(pysubs2.SSAEvent(start=500, end=2200, text="¿Lo ves?"))
    _save_tracks(ctx, subtitles, {}, 1.25)
    for suffix in ("srt", "vtt"):
        tagged = ctx.o(f"captions.es-MX.{suffix}")
        assert tagged.read_bytes() == ctx.o(f"captions.{suffix}").read_bytes()
        src = ctx.take / f"transcript.es-MX.{suffix}"
        src.write_bytes(tagged.read_bytes())
        assert _sidecar(ctx.take) == src
        assert languages.sidecar(src, "auto")["confirmed"] == "es-MX"
        assert sidecar_words(src, "es-MX") == [dict(w="¿Lo ves?", t0=1.75, t1=3.45, cue=True)]
        src.unlink()
    ctx.profile.values["transcribe.language"] = "pt"
    _save_tracks(ctx, subtitles, {"vtt": False}, 0)
    assert not list(ctx.out.glob("captions.es-MX.*"))
    assert ctx.o("captions.pt.srt").exists() and not ctx.o("captions.pt.vtt").exists()


def test_saved_language_and_new_defaults(tmp_path):
    import json

    from rushes.pipeline import Ctx
    from rushes.profiles import load

    for name in ("base", "voiceover-essay", "talking-head"):
        prof = load(name, hardware="cpu")
        assert prof.get("transcribe.language") == prof.get("package.language") == "auto"
    take = tmp_path / "take"
    run = take / "_rushes" / "talking-head"
    board = run / "work/storyboard"
    board.mkdir(parents=True)
    key = "transcribe.language"
    assert Ctx(take, run, prof).p(key) == "auto"
    (board / "proposal.json").write_text(json.dumps({"made": {"style": {key: "en"}}}))
    assert Ctx(take, board, prof).p(key) == "en"
    (run / "state.json").write_text("[" * 100_000 + "]" * 100_000)
    assert Ctx(take, run, prof).p(key) == "en"  # the storyboard still has a readable choice
    (run / "state.json").write_text(json.dumps({"profile_values": {key: "fr-CA"}}))
    assert Ctx(take, run, prof).p(key) == "fr-CA" and prof.get(key) == "auto"
    for override in ("de", "auto"):
        given = load("talking-head", hardware="cpu", overrides=[f"{key}={override}"])
        assert Ctx(take, run, given).p(key) == override
    (take / "_rushes/languages.json").write_text('{"take.mp4": "es-MX"}')
    ctx = Ctx(take, run, prof)
    assert ctx.p(key) == "auto" and languages.for_file(ctx, "take.mp4").p(key) == "es-MX"


def test_english_sample_bytes(tmp_path):
    """The shipped English timings, and the rough timings from the same take, through both paths."""
    import json
    from pathlib import Path

    from rushes.artifacts import write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import captions, cut, retakes, transcribe

    profile = load("talking-head", hardware="cpu", overrides=["captions.place=off", "llm.provider=none"])
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=profile)
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": "take.mp4", "duration": 51.033333, "width": 640, "height": 360, "fps": 30.0}
    )
    for path in (Path("examples/sample-take/transcript.json"), Path("tests/fixtures/sample-take-rough-words.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        (ctx.take / "transcript.json").write_text(json.dumps({"language": "en", "words": data["words"]}))

        def output(language):
            ctx.profile.values["transcribe.language"] = language
            transcribe.transcribe(ctx)
            retakes.retakes(ctx)
            cut.cut(ctx)
            captions.captions(ctx)
            return {
                file: file.read_bytes()
                for file in (
                    ctx.w("edl.json"),
                    ctx.o("timeline.edl"),
                    ctx.w("captions.ass"),
                    ctx.o("captions.srt"),
                    ctx.o("captions.vtt"),
                    ctx.w("trims.json"),
                    ctx.w("flags.json"),
                )
            }

        assert output("en") == output("auto")


def test_each_labelled_clip_imports_without_a_model(ctx_factory):
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.stages.transcribe import transcribe

    ctx = ctx_factory(**{"transcribe.language": "auto", "transcribe.engine": "sidecar"})
    clips = [{"file": "a.mp4", "t0": 0.0, "t1": 3.0}, {"file": "b.mp4", "t0": 3.0, "t1": 6.0}]
    write_artifact(
        ctx.w("ingest.json"),
        "ingest",
        {"main": "a.mp4", "duration": 6.0, "width": 640, "height": 360, "fps": 30.0, "clips": clips},
    )
    for file, line in [("a.es.srt", "Muy muy bien."), ("b.ja.srt", "今日は晴れです。")]:
        (ctx.take / file).write_text(f"1\n00:00:00,500 --> 00:00:02,500\n{line}\n", encoding="utf-8")
    transcribe(ctx)
    assert not languages.confirmed(ctx)
    words = read_artifact(ctx.w("words.json"), "words")
    assert [(w["w"], w["t0"], w["t1"]) for w in words] == [("Muy muy bien.", 0.5, 2.5), ("今日は晴れです。", 3.5, 5.5)]
    data = read_artifact(ctx.w("transcribe.json"), "transcribe")
    assert [d["confirmed"] for d in data["languages"].values()] == ["es", "ja"]


@pytest.mark.parametrize(
    "detected,phrase", [("en", "Hoy vamos a nadar. Hoy vamos a correr."), ("en", "嗯，看看这个。"), ("", "hello")]
)
def test_uncertain_auto_never_defaults_to_english(ctx_factory, monkeypatch, detected, phrase):
    from rushes.stages import transcribe as T

    ctx = ctx_factory(**{"transcribe.language": "auto"})
    assert not languages.confirmed(ctx)

    def guess(ctx, wav, *args, language_out, **opts):
        language_out.update(language=detected, confidence=0.99)
        return [dict(w=w, t0=i * 0.3, t1=i * 0.3 + 0.25) for i, w in enumerate(phrase.split())]

    monkeypatch.setattr(T, "faster_whisper", guess)
    result = T.hear(ctx, ctx.w("dummy.wav"), "faster-whisper", "none")
    assert not result["record"]["confirmed"] and " ".join(w["w"] for w in result["words"]) == phrase


@pytest.mark.e2e
def test_shipped_take_matches_english_before_auto(sample_run):
    """Digests of the pre-auto edit of the same CC0 take. Windows ends the lines of these files its own way, as before."""
    import hashlib

    before = {
        "captions.srt": "964dbc96b6f50c6bc48826cb0baf210495584b2a366109a6e9e5689d44d647eb",
        "captions.vtt": "f41bd0acd6ee840167fe5e405e871ea4c5b026ea9631170652ebd1d2776862d4",
        "timeline.edl": "2079ede644d55bf50d7e68c59b24b198a8d450e2ff07869775c1441e58e662e7",
    }
    for name, digest in before.items():
        made = (sample_run.out / "out" / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(made).hexdigest() == digest, name


@pytest.mark.parametrize(
    ("language", "here", "allowed", "want"),
    [
        ("en", True, True, "small.en"),  # it hears a doubled word the multilingual model leaves out
        ("en-GB", True, True, "small.en"),
        ("en", False, True, "small"),  # nothing more is downloaded
        ("en", True, False, "small"),  # the profile said so
        ("de", True, True, "small"),
    ],
)
def test_found_english_uses_the_english_model_that_is_here(ctx_factory, monkeypatch, language, here, allowed, want):
    from rushes.engines.asr_model import profile_model

    monkeypatch.setattr("rushes.speech_model.cached", lambda model: here and model == "small.en")
    ctx = ctx_factory(**{"transcribe.language": "auto", "transcribe.english_only": allowed})
    assert profile_model(languages.using(ctx, language).p) == want
    assert profile_model(ctx.p) == "small"
