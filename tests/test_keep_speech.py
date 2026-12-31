"""Only a language with tested rules may lose speech automatically."""

import pytest

from rushes import languages, word_cuts
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import Ctx, cache_key, load_stages
from rushes.stages.captions import caption_stream
from rushes.stages.cut import build_edl
from rushes.stages.qa import QARun, disfluency_family
from rushes.stages.retakes import retakes
from rushes.stages.transcribe import sentences_from_words
from rushes.storyboard import board, propose, read

from .conftest import became
from .storyboard_look import profile, row, shot, words_of
from .test_privacy_drops import _scan_cut
from .test_storyboard_bind import cut_of, heard, rows_of

SWIM = "Hoy vamos a nadar. Hoy vamos a correr."


def transcript(folder, lang, text):
    prof = profile(**{"transcribe.language": "auto", "captions.clean_repeats": True, "retakes.cut_fragments": True})
    ctx = Ctx(take=folder, outdir=folder / "run", profile=prof)
    words = words_of([text]) if text else []
    speech = languages.decision("auto", lang or "en", 0.99 if lang else 0.4)
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "timing": "sidecar", **speech})
    write_artifact(ctx.w("words.json"), "words", words)
    write_artifact(ctx.w("sentences.json"), "sentences", sentences_from_words(words, lang=lang))
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": "take.mp4", "duration": 12.0, "fps": 30.0, "width": 640, "height": 360}
    )
    return ctx, words


@pytest.mark.parametrize(
    ("lang", "text"),
    [
        ("es", "Eh, es muy muy fácil. ¿Lo ves?"),
        ("es-MX", SWIM),
        ("hi", "उम्, धीरे धीरे चलो। ठीक है।"),
        ("ar", "آه، هل هذا صحيح؟ نعم، نعم؟"),
        ("ja", "えーと、今日は晴れです。次は？"),
        ("zh", "嗯，看看这个。好不好？"),
        ("id", "hati hati"),
        ("pt", "um um dia"),
        ("", SWIM),  # low confidence English guess
    ],
)
def test_keep_speech(tmp_path, lang, text):
    ctx, words = transcript(tmp_path, lang, text)
    retakes(ctx)
    assert read_artifact(ctx.w("flags.json"), "flags") == {}
    # Stale English flags must not take anything out either.
    write_artifact(ctx.w("flags.json"), "flags", {"0": ["retake"]})
    edl = build_edl(ctx)
    assert edl["runtime"] == 12 and heard(edl, words) == text
    assert not edl.get("trimmed_words") and not edl.get("caption_dropped_words")
    assert not read_artifact(ctx.w("trims.json"), "trims")["items"]
    words[0]["unheard"] = True
    shown, indices, _ = caption_stream(words, edl, [], lang)
    assert indices == list(range(len(words)))
    assert [w[2] for w in shown] == text.split()
    write_artifact(ctx.w("words_out.json"), "words_out", shown)
    run = QARun(ctx, {}, ctx.o("master.mp4"), {})
    disfluency_family(run)
    assert not run.gates


def test_legacy_english_transcript_keeps_the_same_retakes(tmp_path):
    ctx, words = transcript(tmp_path, "en", "Today we will swim. Today we will run.")
    retakes(ctx)
    assert read_artifact(ctx.w("flags.json"), "flags") == {"0": ["retake"]}
    current = ctx.w("flags.json").read_bytes()
    ctx.w("flags.json").unlink()

    # A saved transcript from before language tags, reopened with the new auto default.
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "timing": "sidecar"})
    retakes(ctx)
    assert ctx.w("flags.json").read_bytes() == current
    assert heard(build_edl(ctx), words) == "Today we will run."


def test_manual_and_private(tmp_path):
    ctx, words = transcript(tmp_path, "es", SWIM + " Todo muy muy bien.")
    w = words[-3]
    edit = {"cut": [0], "keep": [1], "cut_words": [word_cuts.name("main", w["t0"], w["t1"])]}
    write_artifact(ctx.take / "edits.json", "edits", edit)
    assert heard(build_edl(ctx), words) == "Hoy vamos a correr. Todo muy bien."
    _scan_cut(ctx, "correr")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    assert edl["scan_dropped"] == [1] and edl["cut_sentences"] == [0, 1]
    assert heard(edl, words) == "Todo muy bien."
    assert edl["trimmed_words"] == [w["i"]]
    assert heard(build_edl(ctx), words) == "Todo muy bien."  # the saved keep still loses to the scan


def test_mixed_board():
    rows = [
        row("a.mp4", "talk", words_of(["Um we we need it."]), [shot(0, 10)], 10, kind="video"),
        row("b.mp4", "talk", words_of([SWIM, "tra- trabajar"]), [shot(0, 10)], 10, kind="video", language="es"),
        row("c.mp4", "talk", words_of(["好不好？"]), [shot(0, 10)], 10, kind="video", language="zh"),
    ]
    rows[0]["edges"] = {"starts": {"0": "in speech"}}
    rows[-1]["edges"] = {"ends": {"0": "in speech"}}
    read.give_roles(rows)
    assert all(r["role"] == "talk" for r in rows)
    prof = profile(**{"cut.target_s": 1.0})
    look = {"files": rows}
    board.number_shots(look)
    units = board.units_of(look, prof)
    doc = board.lay_out(look, units, propose.rules_plan(look, units, prof), prof)
    assert not doc["left_out"]
    assert all(not b["heard"]["trims"] for b in doc["beats"])
    assert " ".join(b["heard"]["text"] for b in doc["beats"]) == f"Um we we need it. {SWIM} tra- trabajar 好不好？"


def test_two_similar_recordings_keep_both_voices():
    rows = [
        row(name, "talk", words_of([SWIM]), [shot(0, 10)], 10, kind="video", language="es") for name in ["uno.mp4", "dos.mp4"]
    ]
    read.give_roles(rows)
    assert all(r["role"] == "talk" for r in rows)


@pytest.mark.parametrize("keep", [[0, 1], [1], [1, 0]])
def test_approved_board(tmp_path, keep):
    lines = ["Eh, es muy muy fácil.", "¿Lo ves?"]
    ctx, edl, said = cut_of(tmp_path, [{"line": i} for i in keep], lines=lines, **{"transcribe.language": "es"})
    assert said == " ".join(lines[i] for i in keep)
    assert all(became(r) == "followed" for r in rows_of(ctx))
    if keep == [0, 1]:
        assert edl["runtime"] == pytest.approx(edl["source_duration"], abs=1 / edl["fps"])


def test_no_silence_fallback(tmp_path):
    ctx, _ = transcript(tmp_path, "", "")
    assert build_edl(ctx)["runtime"] == 12


def test_confirming_the_language_invalidates_retakes(tmp_path):
    ctx, _ = transcript(tmp_path, "", SWIM)
    stage = load_stages()["retakes"]
    first = cache_key(ctx, stage)
    assert cache_key(ctx, stage) == first
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "confirmed": "es"})
    assert cache_key(ctx, stage) != first


@pytest.mark.parametrize("choice,guess", [("es", "es"), ("auto", "es"), ("auto", "en")])
def test_swimming_line_survives_to_the_subtitles(tmp_path, monkeypatch, choice, guess):
    import pysubs2

    from rushes.stages import captions, cut, transcribe

    from .conftest import heard_voice

    ctx, tokens = transcript(tmp_path, "es", SWIM)
    ctx.profile.values.update(
        {
            "transcribe.language": choice,
            "transcribe.align": "none",
            "transcribe.engine": "faster-whisper",
            "captions.place": "off",
        }
    )
    heard_voice(ctx.w("voice.wav"), 12)
    calls = []

    def hear(ctx, wav, *args, language_out, **opts):
        calls.append(transcribe._lang(ctx))
        language_out.update(language=guess, confidence=0.99)
        return [] if opts.get("detect_only") else [w.copy() for w in tokens]

    monkeypatch.setattr(transcribe, "faster_whisper", hear)
    monkeypatch.setattr(transcribe.voice_activity, "speech_spans", lambda wav: [(0.0, 12.0)])
    transcribe.transcribe(ctx)
    assert calls == (["auto", guess] if choice == "auto" else [choice])
    assert languages.confirmed(ctx) == ("es" if guess == "es" else "")
    retakes(ctx)
    cut.cut(ctx)
    captions.captions(ctx)
    assert read_artifact(ctx.w("edl.json"), "edl")["runtime"] == 12
    for extension in ("srt", "vtt"):
        track = pysubs2.load(str(ctx.o(f"captions.{extension}")))
        assert " ".join(" ".join(event.plaintext.split()) for event in track) == SWIM
    run = QARun(ctx, {}, ctx.o("master.mp4"), {})
    disfluency_family(run)
    assert not run.gates
