"""#1064: a broken-off word the recogniser wrote but nobody said never reaches the captions; a real false start stays, or
is cut, as the style asks. From the sound and the recogniser's words to the captions."""

from __future__ import annotations

import json

import numpy as np
import pytest

from rushes import align
from rushes.stages.captions import _same_word_again, caption_stream
from rushes.stages.transcribe import sentences_from_words

from .conftest import has_ffmpeg

FS = align.HOP / align.RATE
SAID = "we now know that this is about a fifth of an ice age and it goes on".split()


def recording(
    start: str = "",
    *,
    letters: bool = True,
    broken_s: float = 0.0,
    pause_s: float = 0.0,
    held_s: float = 0.0,
    sure: bool = True,
    joined: bool = False,
    noise: float = 0.001,
    late: float = 0.0,
):
    """(samples, letter probabilities, seconds of each word): ``SAID`` read out, a tone under every word and its letters
    40 ms apart. ``start`` is a real false start before "fifth", ``broken_s`` long (``letters``: the model hears it);
    ``pause_s`` a silence there. ``held_s``: the "a" before it goes on for that long (``sure``: its letter is heard).
    ``late``: every sound sets in that long after the edge of a frame. ``joined``: the false start follows it without a gap, in a sound of its own."""
    t, spikes, at, tones = 0.6, {}, [], []

    def say(word: str, seconds: float | None = None, heard: bool = True, pitch: float = 140) -> None:
        nonlocal t
        toks = align.tokens_of(word)
        f = round(t / FS)
        if heard:
            spikes.update({f + 2 * k: tok for k, tok in enumerate(toks)})
        end = t + (seconds if seconds is not None else 2 * FS * len(toks))
        at.append((round(t, 3), round(end, 3)))
        tones.append((t, end, pitch))
        t = end + 0.04

    for word in SAID:
        if word == "fifth":
            t += pause_s
            if start:
                t -= 0.04 if joined else 0
                say(start, broken_s, letters, 900 if joined else 140)
        if word == "a" and SAID[len(at) + 1] == "fifth":
            say(word, 0.04 + held_s, sure)
        else:
            say(word)
    n = round((t + 1.0) / FS)
    lp = np.full((n, len(align.VOCAB)), -8.0)
    lp[:, align.BLANK] = 0.0
    for f, tok in spikes.items():
        lp[f, align.BLANK], lp[f, tok] = -8.0, 0.0
    x = noise * np.random.default_rng(0).standard_normal(n * align.HOP)
    s = np.arange(len(x)) / align.RATE - late
    for a, b, pitch in tones:
        x += np.where((s >= a) & (s < b), 0.3 * np.sin(2 * np.pi * pitch * s), 0)
    return x.astype(np.float32), align.log_softmax(lp), at


def heard_by_recogniser(at: list, real: bool) -> list[dict]:
    """The recogniser's words: "a fi- Fifth", with a place of its own for "fi-" whether it was said or not."""
    k = SAID.index("fifth")
    said = [*SAID[:k], "fi-", "Fifth", *SAID[k + 1 : -1], "on."]
    times = at if real else [*at[:k], (at[k][0], at[k][0] + 0.02), *at[k:]]
    return [{"w": w, "t0": t0, "t1": t1} for w, (t0, t1) in zip(said, times, strict=True)]


def captions(tmp_path, x, words, **values):
    """Cut the aligned words with a style -> (caption text, the trims, the edit)."""
    import soundfile as sf

    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.cut import build_edl

    prof = load("talking-head", hardware="cpu")
    prof.values.update({"cut.min_trim": 0.05, "captions.clean_repeats": False} | values)
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    words = [dict(w, i=i) for i, w in enumerate(words)]
    docs = {
        "words": {"schema": "rushes.words/1", "words": words},
        "sentences": {"schema": "rushes.sentences/1", "sentences": sentences_from_words(words)},
        "ingest": {"main": str(tmp_path / "take.mp4"), "duration": len(x) / align.RATE, "fps": 30.0},
        "transcribe": {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "aligned"},
    }
    for name, doc in docs.items():
        ctx.w(f"{name}.json").write_text(json.dumps(doc))
    sf.write(ctx.w("voice.wav"), x, align.RATE)
    edl = build_edl(ctx)
    items = read_artifact(ctx.w("trims.json"), "trims")["items"]
    return " ".join(w[2] for w in caption_stream(words, edl, items)[0]), items, edl


CLEAN = "We now know that this is about a fifth of an ice age and it goes on."


@pytest.mark.parametrize("asked", ["keep", "remove"])
@pytest.mark.parametrize("pause", [0.0, 0.5])
def test_a_false_start_nobody_made_is_not_written(tmp_path, asked, pause):
    x, lp, at = recording(pause_s=pause)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=False), lambda _x: lp)
    k = SAID.index("fifth")
    assert words[k]["unheard"] and [w["w"] for w in words if w.get("unheard")] == ["fi-"]
    assert all(w["aligned"] for w in words if not w.get("unheard"))  # it takes no word's place in the sound
    assert words[k + 1]["t0"] == pytest.approx(at[k][0], abs=0.021)
    assert words[k - 1]["t1"] <= words[k]["t0"] <= words[k]["t1"] <= words[k + 1]["t0"]
    text, items, edl = captions(tmp_path, x, words, **{"cut.false_starts": asked})
    assert text == CLEAN
    assert not items and not edl.get("trimmed_words")  # nothing to cut, and no note about a word nobody said


@pytest.mark.parametrize("held", [0.06, 0.1, 0.14, 0.3, 0.8])
@pytest.mark.parametrize("sure", [True, False], ids=["heard", "guessed"])
def test_a_word_that_is_held_makes_no_room_for_a_false_start(tmp_path, held, sure):
    """ "aaa fifth": the long vowel is the "a" itself. It counted as room, and "a fi- Fifth" came back from 0.10 s on."""
    x, lp, at = recording(held_s=held, sure=sure)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=False), lambda _x: lp)
    assert [w["w"] for w in words if w.get("unheard")] == ["fi-"]
    assert captions(tmp_path, x, words, **{"cut.false_starts": "keep"})[0] == CLEAN


@pytest.mark.parametrize("held", [0.0, 0.1, 0.3])
@pytest.mark.parametrize("joined", [False, True], ids=["apart", "joined"])
def test_a_mumbled_start_after_a_held_word_stays(held, joined):
    x, lp, at = recording("fi", letters=False, broken_s=0.18, held_s=held, joined=joined)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=True), lambda _x: lp)
    assert not any(w.get("unheard") for w in words)


@pytest.mark.parametrize(
    ("broken_s", "sure", "stays"),
    [(0.06, True, False), (0.14, True, True), (0.12, False, False), (0.24, False, True)],
    ids=["under", "over", "under-guessed", "over-guessed"],
)
def test_how_much_sound_a_broken_off_word_needs(broken_s, sure, stays):
    """Both sides of ``FRAGMENT_ROOM_S`` (0.12 s of voice, with the word before not heard surely 0.24 s)."""
    x, lp, at = recording("fi", letters=False, broken_s=broken_s, sure=sure)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=True), lambda _x: lp)
    assert any(w.get("unheard") for w in words) is not stays


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("after", ["raw", "word"])
def test_a_real_voice_that_holds_a_word_is_heard_as_one_sound(tmp_path, after):
    """The "a" of the sample take, ten times as long: its sound ends before the next word begins."""
    import subprocess
    from pathlib import Path

    import soundfile as sf

    take = Path(__file__).parent.parent / "examples" / "sample-take"

    def sound(start: float, seconds: float) -> np.ndarray:
        out, part = tmp_path / "part.wav", f"atrim={start}:{start + seconds},asetpts=PTS-STARTPTS"
        cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(take / "take.mp4"), "-vn", "-af", part, "-ac", "1", "-ar", "16000"]
        subprocess.run([*cmd, str(out)], check=True)
        return sf.read(out)[0]

    doc = json.loads((take / "transcript.json").read_text(encoding="utf-8"))
    words = doc.get("words", doc)
    k = next(i for i, w in enumerate(words) if w["w"] == "a" and words[i + 1]["w"].startswith(after))
    t0, t1 = words[k]["t0"], words[k]["t1"]
    held = np.tile(sound(t0, t1 - t0), 10)
    x = np.concatenate([held, sound(t1, 0.4)])
    start, end = round(0.45 * len(held) / align.HOP), len(held) / align.HOP
    timbre = align._timbre(x[start * align.HOP :])
    goes_on = (words[k + 1]["t0"] - t1) * 16000 / align.HOP  # the voice still holds it a moment after its letters
    assert end - 1 <= align._held(timbre, np.ones(len(timbre), bool), 0) + start <= end + goes_on


@pytest.mark.parametrize("sure", [True, False], ids=["heard", "guessed"])
@pytest.mark.parametrize("held", [0.0, -0.01, -0.02])
@pytest.mark.parametrize("joined", [False, True], ids=["apart", "joined"])
def test_a_long_mumbled_start_is_not_taken_for_a_short_word_before_it(held, joined, sure):
    """A clipped "a" ends within two frames of its letter: what sounds then is the false start, however long."""
    for broken_s in (0.3, 0.6):
        x, lp, at = recording("fi", letters=False, broken_s=broken_s, held_s=held, joined=joined, sure=sure)
        words, _n = align.align_words(x, heard_by_recogniser(at, real=True), lambda _x, lp=lp: lp)
        assert not any(w.get("unheard") for w in words)


@pytest.mark.parametrize("sure", [True, False], ids=["heard", "guessed"])
@pytest.mark.parametrize("late", [0.004, 0.008, 0.012, 0.016])
def test_where_in_a_frame_a_sound_sets_in_decides_nothing(late, sure):
    for held in (0.14, 0.3, 0.8):
        x, lp, at = recording(held_s=held, sure=sure, late=late)
        words, _n = align.align_words(x, heard_by_recogniser(at, real=False), lambda _x, lp=lp: lp)
        assert [w["w"] for w in words if w.get("unheard")] == ["fi-"], held
    x, lp, at = recording("fi", letters=False, broken_s=0.3, held_s=-0.01, joined=True, sure=sure, late=late)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=True), lambda _x: lp)
    assert not any(w.get("unheard") for w in words)


def test_a_sound_is_measured_without_the_one_after_it():
    s = np.arange(10 * align.HOP) / align.RATE
    x = np.where(s < 5 * align.HOP / align.RATE, np.sin(2 * np.pi * 150 * s), np.sin(2 * np.pi * 2000 * s))
    timbre = align._timbre(x)
    away = np.sqrt(((timbre - timbre[0]) ** 2).mean(axis=1))
    assert away[:5].max() < 1 and away[5:].min() > align.HELD_DB
    assert align._held(timbre, np.ones(10, bool), 0) == align._held(timbre, np.ones(10, bool), 3) == 5


def test_a_fragment_in_the_very_sound_of_the_word_before_stays():
    """ "a ab- ...": the long "a" may be both, so all of it counts."""
    x, lp, at = recording(held_s=0.3)
    said = heard_by_recogniser(at, real=False)
    k = SAID.index("fifth")
    out, _n = align.align_words(x, [*said[:k], said[k] | {"w": "ab-"}, *said[k + 1 :]], lambda _x: lp)
    assert not any(w.get("unheard") for w in out)


@pytest.mark.parametrize(
    "word", ["of—", "six—", "a—", "I—", "of–", "of--", "he—,", "of-", "a-", "I-", "six-", "big-", "ten-", "new-"]
)
def test_a_short_word_before_a_break_is_no_fragment(tmp_path, word):
    """ "this is of— big fifth": the dash is the recogniser's mark for a break after a whole word, and 0.08 s of voice
    without a letter is how a short word sounds that was swallowed. It is a word somebody said."""
    x, lp, at = recording("of", letters=False, broken_s=0.08)
    said = heard_by_recogniser(at, real=True)
    k = SAID.index("fifth")
    out, _n = align.align_words(x, [*said[:k], said[k] | {"w": word}, *said[k + 1 :]], lambda _x: lp)
    assert not any(w.get("unheard") for w in out)
    assert f"about a {word} Fifth" in captions(tmp_path, x, out, **{"cut.false_starts": "keep"})[0]


def test_a_whole_word_that_begins_the_next_one_can_be_a_fragment():
    """ "in- into": the start of the next word, so nobody has to have said it."""
    words = [{"w": w} for w in ["we", "in-", "into", "in-", "in-", "in-", "it"]]
    assert [align._fragment(words, k) for k in range(len(words))] == [False, True, False, False, False, False, False]


@pytest.mark.parametrize("first", ["w-", "th-"])
def test_an_unsaid_start_does_not_open_the_video_with_its_silence(tmp_path, first):
    """At the start of a sentence it stands against the word that was said, not at the far end of the pause before it."""
    x, lp, at = recording()
    quiet = 0.001 * np.random.default_rng(1).standard_normal(5 * align.RATE).astype(np.float32)
    none = np.full((round(5 / FS), len(align.VOCAB)), -8.0)
    none[:, align.BLANK] = 0.0
    x, lp = np.concatenate([quiet, x]), np.concatenate([align.log_softmax(none), lp])
    said = [*SAID[:-1], "on."]
    words = [{"w": w, "t0": a + 5, "t1": b + 5} for w, (a, b) in zip(said, at, strict=True)]
    broken = {"w": first, "t0": words[0]["t0"], "t1": words[0]["t0"] + 0.02}
    plain, _n = align.align_words(x, words, lambda _x: lp)
    out, _n = align.align_words(x, [broken, *words], lambda _x: lp)
    assert out[0]["unheard"] and out[1]["t0"] - out[0]["t0"] <= 0.021
    want = captions(tmp_path / "a", x, plain)[2]
    got = captions(tmp_path / "b", x, out)[2]
    assert len(got["pieces"]) == len(want["pieces"]) == 1
    assert got["runtime"] == pytest.approx(want["runtime"], abs=0.05)


@pytest.mark.parametrize("letters", [True, False], ids=["heard", "mumbled"])
def test_a_real_false_start_stays_when_the_style_keeps_it(tmp_path, letters):
    """Also one the letter model heard nothing of: it took its time in the sound."""
    x, lp, at = recording("fi", letters=letters, broken_s=0.24)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=True), lambda _x: lp)
    assert not any(w.get("unheard") for w in words)
    text, _items, _edl = captions(tmp_path, x, words, **{"cut.false_starts": "keep"})
    assert "about a fi- Fifth of an" in text


def test_a_real_false_start_is_cut_when_the_style_asks(tmp_path):
    x, lp, at = recording("fi", broken_s=0.24)
    words, _n = align.align_words(x, heard_by_recogniser(at, real=True), lambda _x: lp)
    text, items, edl = captions(tmp_path, x, words, **{"cut.false_starts": "remove"})
    (item,) = items
    assert item["reason"] == "false_start" and item["words"] == ["fi-"] and item["action"] == "cut"
    assert edl["trimmed_words"] == [SAID.index("fifth")]
    assert text == CLEAN


def test_several_broken_words_are_judged_together_and_alone():
    x, lp, at = recording("fi", broken_s=0.24)
    k = SAID.index("fifth")
    words = heard_by_recogniser(at, real=True)
    extra = {"w": "fi-", "t0": words[k + 1]["t0"], "t1": words[k + 1]["t0"] + 0.02}
    out, _n = align.align_words(x, [*words[: k + 1], extra, *words[k + 1 :]], lambda _x: lp)
    assert [bool(w.get("unheard")) for w in out[k : k + 3]].count(True) == 1  # said once, written twice
    x, lp, at = recording()
    words = heard_by_recogniser(at, real=False)
    out, _n = align.align_words(x, [*words[: k + 1], dict(words[k]), *words[k + 1 :]], lambda _x: lp)
    assert [w["w"] for w in out if w.get("unheard")] == ["fi-", "fi-"]
    assert all(a["t1"] <= b["t0"] + 1e-9 for a, b in zip(out, out[1:]))


def test_a_word_of_its_own_beside_the_broken_one_keeps_it():
    """Heard as "have | he | been": the letters of "he" were nobody's, also when "have" took its last letter from them."""
    said = ["we", "have", "b-", "been", "here"]
    heard = "..W.E.|.H.A.V..|.H.E..|.B.E.E.N.|.H.E.R.E.."
    lp = np.full((len(heard), len(align.VOCAB)), -8.0)
    for f, c in enumerate(heard):
        lp[f, align.BLANK if c == "." else align.VOCAB.index(c)] = 0.0
    lp = align.log_softmax(lp)
    words = [{"w": w} for w in said]
    quiet = np.zeros(len(heard), dtype=bool)
    assert not align._never_said(lp, words, [0, 1, 2, 3, 4], quiet)
    alone = align.log_softmax(np.delete(lp, range(16, 23), axis=0))  # without that "he" nothing speaks for "b-"
    assert align._never_said(alone, words, [0, 1, 2, 3, 4], quiet[7:]) == [2]


def test_a_first_and_a_last_word_and_a_hyphen_that_was_said():
    x, lp, at = recording()
    words = [{"w": w, "t0": a, "t1": b} for w, (a, b) in zip(SAID, at, strict=True)]
    first = {"w": "w-", "t0": at[0][0], "t1": at[0][0] + 0.02}
    last = {"w": "o-", "t0": at[-1][1], "t1": at[-1][1] + 0.02}
    out, _n = align.align_words(x, [first, *words, last], lambda _x: lp)
    assert [w["w"] for w in out if w.get("unheard")] == ["w-", "o-"]
    said = [dict(w, w="ice-") if w["w"] == "ice" else w for w in words]  # "ice- age": a written form, fully heard
    out, _n = align.align_words(x, said, lambda _x: lp)
    assert not any(w.get("unheard") for w in out)


def test_only_a_number_loses_the_capital_of_the_new_start():
    assert _same_word_again("fi-", "Fifth") and _same_word_again("tw-", "Twenty,")
    assert not _same_word_again("wash-", "Washington")  # a name keeps its capital
    assert not _same_word_again("Fi-", "Fifth") and not _same_word_again("fi-", "FIFTH")
    assert not _same_word_again("a", "Fifth") and not _same_word_again("si-", "Fifth")


@pytest.mark.parametrize(
    ("before", "broken", "after", "shown"),
    [
        ("down", "fi-", "Fifth Avenue", "Down Fifth Avenue"),
        ("on", "fi-", "Fifth and Broadway", "On Fifth and Broadway"),
        ("He said:", "tw-", "Two people", "He said: Two people"),
        ("a", "fi-", "Fifth and a half", "A fifth and a half"),
        ("the", "se-", "Seven Eleven", "The Seven Eleven"),
        ("on Apollo", "ele-", "Eleven they", "On Apollo Eleven they"),
        ("a", "fi-", "Fifth of an ice age", "A fifth of an ice age"),
        ("A", "fi-", "Fifth of it", "A fifth of it"),
        ("a", "fi-", "Fifth I think", "A fifth I think"),
        ("a", "fi-", "Fifth. The rest", "A fifth. The rest"),
        ("a", "fi-", "Fifth, Rome said", "A fifth, Rome said"),
    ],
)
def test_a_name_that_begins_or_ends_with_a_number_keeps_its_capital(before, broken, after, shown):
    said = f"{before} {broken} {after}".split()
    words = [{"i": i, "w": w, "t0": i * 0.5, "t1": i * 0.5 + 0.4} for i, w in enumerate(said)]
    words[len(before.split())]["unheard"] = True
    end = len(said) * 0.5
    edl = {
        "fps": 30.0,
        "pieces": [{"rush": "main", "src0": 0.0, "src1": end, "out0": 0.0, "out1": end, "f0": 0, "f1": 15 * len(said)}],
    }
    assert " ".join(w[2] for w in caption_stream(words, edl, [])[0]).rstrip(".") == shown


@pytest.mark.slow
@pytest.mark.skipif(align.readiness() is not None, reason="needs the word aligner (rushes[align]) and its model")
def test_the_letter_model_itself_tells_a_written_stumble_from_a_said_one(tmp_path):
    """The real model on the sample take: the same words with a stumble that is only written, and with one in the sound."""
    import subprocess
    from pathlib import Path

    import soundfile as sf

    from rushes.models import model_path

    take = Path(__file__).parent.parent / "examples" / "sample-take"
    wav = tmp_path / "voice.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(take / "take.mp4"), "-t", "14", "-ac", "1", "-ar", "16000", str(wav)],
        check=True,
    )
    x, _rate = sf.read(wav, dtype="float32")
    doc = json.loads((take / "transcript.json").read_text(encoding="utf-8"))
    words = [{k: w[k] for k in ("w", "t0", "t1")} for w in doc.get("words", doc) if w["t1"] < 13.5]
    emit = align.onnx_emitter(model_path(align.MODEL_ID))
    plain, _n = align.align_words(x, words, emit)
    k = next(i for i, w in enumerate(plain) if i > 3 and len(w["w"].strip(".,")) >= 6 and w["aligned"])
    word, start = plain[k]["w"].lower(), plain[k]["t0"]
    broken = {"w": word[:3] + "-", "t0": start, "t1": start + 0.02}
    out, _n = align.align_words(x, [*words[:k], broken, *words[k:]], emit)
    assert out[k]["unheard"]
    cut = round((start - 0.06) * 16000)
    piece = x[cut : cut + round(0.3 * 16000)] * np.minimum(1, np.linspace(6, 0, round(0.3 * 16000)))
    later = [dict(w, t0=w["t0"] + 0.3, t1=w["t1"] + 0.3) for w in words[k:]]
    stumble = np.concatenate([x[:cut], piece, x[cut:]]).astype(np.float32)
    out, _n = align.align_words(stumble, [*words[:k], broken | {"t1": start + 0.3}, *later], emit)
    assert not out[k].get("unheard")
