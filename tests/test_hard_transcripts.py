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
    assert [w for w in kept if w in fits] == fits  # a word that fits is not touched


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
