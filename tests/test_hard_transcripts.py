"""Transcripts from other programs, put beside a recording: other encodings, other shapes, times that do not fit it."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf
from hypothesis import given
from hypothesis import strategies as st

from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages import transcribe as T

SECONDS = 12.0


def _ctx(tmp_path, name: str, content: bytes | str) -> Ctx:
    take = tmp_path / "take"
    take.mkdir()
    (take / name).write_bytes(content.encode() if isinstance(content, str) else content)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.stage = "transcribe"
    sf.write(ctx.w("voice.wav"), np.zeros(int(SECONDS * 8000), np.float32), 8000, subtype="FLOAT")
    return ctx


def _words(tmp_path, name: str, content: bytes | str) -> list[dict]:
    ctx = _ctx(tmp_path, name, content)
    T.transcribe(ctx)
    return read_artifact(ctx.w("words.json"), "words")


def _json(*rows: tuple[str, float, float]) -> str:
    return json.dumps({"words": [{"w": w, "t0": a, "t1": b} for w, a, b in rows]})


times = st.floats(-30, 60) | st.sampled_from([float("nan"), float("inf"), -float("inf"), 0.0, SECONDS])


@given(rows=st.lists(st.tuples(st.text(max_size=8), times, times), max_size=12))
def test_every_word_that_is_kept_lies_inside_the_recording(rows):
    words = [{"w": w, "t0": a, "t1": b} for w, a, b in rows]
    kept = T.within(words, SECONDS)
    assert all(0 <= w["t0"] <= w["t1"] <= SECONDS for w in kept)
    fits = [w for w in words if 0 <= w["t0"] < w["t1"] <= SECONDS]
    same = {id(w) for w in fits}  # the entry itself: another one can hold the same word and times
    assert [w for w in kept if id(w) in same] == fits  # a word that fits is not touched


def test_subtitles_of_a_longer_version_keep_the_words_that_fit(tmp_path):
    words = _words(
        tmp_path, "transcript.json", _json(("Hello", -0.4, 0.5), ("there.", 1, 1.5), ("Bye", 11.8, 12.6), ("now.", 40, 41))
    )
    assert [(w["w"], w["t0"], w["t1"]) for w in words] == [("Hello", 0.0, 0.5), ("there.", 1, 1.5), ("Bye", 11.8, 12.0)]
    assert [w["i"] for w in words] == [0, 1, 2]


def test_subtitles_of_another_recording_are_refused(tmp_path):
    with pytest.raises(RushesError) as e:
        _words(tmp_path, "transcript.json", _json(("Hello", 60, 61), ("there.", 61, 62)))
    assert e.value.kind == "bad_input" and "transcript.json" in e.value.message and "12.0 s" in e.value.message


SRT = "1\r\n00:00:01,000 --> 00:00:02,000\r\nGrößer è più\r\n"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_subtitles_open_in_every_encoding_that_says_what_it_is(tmp_path, encoding):
    assert [w["w"] for w in _words(tmp_path, "transcript.srt", SRT.encode(encoding))] == ["Größer", "è", "più"]


@pytest.mark.parametrize(
    ("line", "at"),
    [
        ("-00:00:01,000 --> 00:00:01,000", 0.0),  # shifted to an earlier start
        ("7 00:00:01,000 --> 00:00:02,000", 1.0),  # the number on the same line
        ("00:01.000 --> 00:02.000 align:start position:0%", 1.0),
        ("1:00:01,5 --> 1:00:02,5", None),
    ],
)
def test_subtitle_times_as_programs_write_them(tmp_path, line, at):
    side = tmp_path / "transcript.srt"
    side.write_text(f"1\n{line}\nHello\n")
    words = T.within(T.read_sidecar(side), SECONDS)
    assert [w["t0"] for w in words] == ([at] if at is not None else [])


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("transcript.json", "{not json"),
        ("transcript.json", ""),
        ("transcript.json", '"Hello there."'),
        ("transcript.json", '{"text": "Hello there."}'),
        ("transcript.json", '{"words": [{"word": "Hello", "start": 0.1, "end": 0.4}]}'),
        ("transcript.json", '{"words": ["Hello"]}'),
        ("transcript.json", '{"words": [{"w": "Hello", "t0": null, "t1": 1}]}'),
        ("transcript.srt", "Größer".encode("latin-1")),
        ("transcript.srt", "1\n00:00:0x,000 --> 00:00:02,000\nHello\n"),
        ("transcript.srt", "1\n00:00:01.000.5 --> 00:00:02,000\nHello\n"),
        ("transcript.srt", "Hello there, no times at all."),
    ],
)
def test_a_transcript_that_cannot_be_read_is_named_in_plain_words(tmp_path, name, content):
    with pytest.raises(RushesError) as e:
        _words(tmp_path, name, content)
    assert e.value.kind == "bad_input" and name in e.value.message and e.value.fix


def test_an_empty_word_list_still_means_nobody_speaks(tmp_path):
    assert _words(tmp_path, "transcript.json", '{"words": []}') == []


def _spread(text: str, a: float, b: float) -> list[dict]:
    ws = text.split()
    step = (b - a) / len(ws)
    return [{"w": w, "t0": round(a + k * step, 3), "t1": round(a + (k + 1) * step, 3)} for k, w in enumerate(ws)]


ECHOED = "And, um, we use the data, and, um, we use the data, and we use"


@pytest.mark.parametrize("really_said", [False, True])
def test_the_recogniser_giving_back_its_own_primer_is_heard_again(really_said):
    """Two seconds of "um" became three times "we use the data", words of the text Rushes primes the recogniser with."""
    from rushes.transcript_fit import repair

    before, after = _spread("Long silences are tightened.", 0.5, 2.5), _spread("Thanks for watching.", 7.0, 8.5)
    words = [*before, *_spread(ECHOED, 3.5, 5.5), *after]
    asked = []

    def decode(a: float, b: float) -> list[dict]:
        asked.append((a, b))
        inside = [w for w in [*before, *after] if a <= w["t0"] and w["t1"] <= b]
        heard = _spread(ECHOED, 3.5, 5.5) if really_said else [{"w": "Um.", "t0": 3.6, "t1": 5.2}]
        return sorted([*inside, *heard], key=lambda w: w["t0"])

    out, issues = repair(words, [(0.5, 2.5), (3.5, 5.5), (7.0, 8.5)], 9.0, decode, T.VERBATIM_PROMPTS["en"])
    assert len(asked) == 1 and asked[0][0] <= 3.5 and asked[0][1] >= 5.5
    text = " ".join(w["w"] for w in out)
    assert text == f"Long silences are tightened. {ECHOED if really_said else 'Um.'} Thanks for watching."
    assert issues == []  # nothing to check by hand either way


@pytest.mark.parametrize(
    "said",
    ["We use the new data today.", "It is the same.", "Um, so, uh, and, um, it's fine.", "We use it, and the data is good."],
)
def test_ordinary_sentences_are_no_echo(said):
    from rushes.transcript_fit import echoes

    assert echoes(_spread(said, 0, 3), T.VERBATIM_PROMPTS["en"]) == []


def test_an_entry_over_a_whole_song_leaves_the_words_inside_it_alone():
    song = {"w": "[MUSIC]", "t0": 0.0, "t1": 10.0}
    said = _spread("Welcome to this short sample take.", 0.5, 3.0)
    out = T.in_order([song, *said])
    assert out[1:] == said and out[0]["t1"] == said[0]["t0"]


def test_an_arrow_in_the_text_is_no_time(tmp_path):
    side = tmp_path / "transcript.srt"
    side.write_text("1\n00:00:01, 000 --> 00:00:02,000\nPress\n\nFile --> Export\n\n2\n00:00:03,000 --> 00:00:04,000\nBye\n")
    assert [(w["w"], w["t0"]) for w in T.read_sidecar(side)] == [("Press", 1.0), ("Bye", 3.0)]


def test_sentences_that_sound_like_the_primer_take_no_try_from_lost_speech():
    from rushes.transcript_fit import repair

    line = "Every day we use the data here."
    words = [w for k in range(5) for w in _spread(line, 10.0 + 40 * k, 12.2 + 40 * k)]
    speech = [(10.0 + 40 * k, 12.2 + 40 * k) for k in range(5)] + [(200.0, 204.0)]

    def decode(a: float, b: float) -> list[dict]:
        lost = _spread("This was lost before now.", 200.0, 204.0)
        return [w for w in [*words, *lost] if a <= w["t0"] and w["t1"] <= b]

    out, issues = repair(words, speech, 207.0, decode, T.VERBATIM_PROMPTS["en"])
    assert "lost" in [w["w"] for w in out] and not [p for p in issues if p.missing]


@pytest.mark.parametrize(("second", "kept", "told"), [([], False, False), (None, True, True)])
def test_an_echo_over_noise_goes_and_one_nobody_could_check_is_told(second, kept, told):
    """[]: the second look hears nothing, and neither does the speech detector. None: the second look failed."""
    from rushes.transcript_fit import repair

    before = _spread("Long silences are tightened.", 0.5, 2.5)
    out, issues = repair([*before, *_spread(ECHOED, 10, 14)], [(0.5, 2.5)], 20.0, lambda a, b: second, T.VERBATIM_PROMPTS["en"])
    assert (len(out) > len(before)) is kept and any("primed" in p.reason for p in issues) is told
