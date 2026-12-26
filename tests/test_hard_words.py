"""What people say into a recorder and what recognisers write of it: one word, only a filler, two people at once, words
without a length."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes.artifacts import read_artifact
from rushes.stages.captions import caption_skip, output_words
from rushes.stages.cut import build_edl
from rushes.stages.transcribe import in_order

from .test_captions import _hl_cfg
from .test_edges import _cut_ctx


def _written(ctx, edl) -> list[str]:
    return [w[2] for w in output_words(read_artifact(ctx.w("words.json"), "words"), edl["pieces"], caption_skip(edl))]


@pytest.mark.parametrize("word", ["Um.", "So", "and"])
def test_a_recording_with_one_filler_is_cut_by_its_sound(tmp_path, word):
    ctx = _cut_ctx(tmp_path, [(word, 1.0, 1.5)], [(1.0, 1.5), (4.0, 9.0)], 10.0)
    ctx.w("flags.json").write_text('{"schema": "rushes.flags/1", "flags": {"0": ["filler"]}}')
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and any("only fillers are said" in w for w in edl["warnings"])
    kept = [(p["src0"], p["src1"]) for p in edl["pieces"]]
    assert any(a <= 4.1 and b >= 8.9 for a, b in kept)  # the sound that is no word stays


def test_a_filler_somebody_cut_does_not_come_back(tmp_path):
    from rushes.pipeline import StageFailed

    ctx = _cut_ctx(tmp_path, [("Hello.", 1.0, 1.5)], [(1.0, 1.5)], 10.0, edits={"cut": [0]})
    with pytest.raises(StageFailed, match="edit is empty"):
        build_edl(ctx)


def test_an_edit_cut_by_its_sound_writes_no_filler(tmp_path):
    ctx = _cut_ctx(tmp_path, [("We", 1.0, 1.4), ("um,", 1.5, 1.9), ("start.", 2.0, 2.6)], [(1.0, 2.6)], 5.0)
    ctx.profile.values["cut.engine"] = "silence"
    edl = build_edl(ctx)
    assert edl["engine"] == "silence" and _written(ctx, edl) == ["We", "start."]
    ctx.profile.values["cut.fillers"] = "keep"
    assert _written(ctx, build_edl(ctx)) == ["We", "um,", "start."]


def _judged(tmp_path, engine: str, said: str):
    """The checks on fillers and repeats for a finished edit whose captions say ``said``."""
    from .test_trims import _qa

    ctx = _cut_ctx(tmp_path, [("We", 1.0, 1.4)], [(1.0, 1.4)], 5.0)
    ctx.profile.values |= {"cut.fillers": "remove", "cut.repeats": "remove", "cut.false_starts": "remove"}
    return _qa(ctx, said, engine=engine)


def test_repeats_in_an_edit_cut_by_its_sound_are_a_warning(tmp_path):
    said = "we need to go we need to go home home now."
    for engine, warns in (("words", False), ("silence", True)):
        r = _judged(tmp_path / engine, engine, said)
        assert r.gates["edit_no_repeats"] is False and r.gates["edit_no_doubles"] is False
        assert ({"edit_no_repeats", "edit_no_doubles"} <= r.warn_only) is warns


def test_a_written_filler_fails_whatever_cut_the_edit(tmp_path):
    for engine in ("words", "silence"):
        r = _judged(tmp_path / engine, engine, "we um start now.")
        assert r.gates["captions_no_fillers"] is False and "captions_no_fillers" not in r.warn_only


@pytest.mark.parametrize(
    ("said", "written"),
    [
        ("Well,", "Well."),
        ("Now:", "Now."),
        ("Why?", "Why?"),
        ("Yes", "Yes."),
        ('"Yes."', '"Yes."'),
        ("(yes.)", "(yes.)"),
        ("\u4f60\u597d\u3002", "\u4f60\u597d\u3002"),
        ("\u0634\u0643\u0631\u0627\u061f", "\u0634\u0643\u0631\u0627\u061f"),
        ("\u0634\u0643\u0631\u0627\u060c", "\u0634\u0643\u0631\u0627."),
    ],
)
def test_the_last_caption_ends_on_one_mark(said, written):
    piece = {"src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "sids": [0]}
    assert [w[2] for w in output_words([{"w": said, "t0": 0.5, "t1": 1.0, "i": 0}], [piece])] == [written]


@pytest.mark.parametrize(
    "spec",
    [
        [("One", 0.0, 0.0), ("day", 0.9, 1.3), ("later.", 1.3, 1.9)],  # a first word the recogniser gave no time of its own
        [("Absolutely", 0.0, 1.8), ("yes", 0.54, 0.6), ("so.", 3.04, 3.3)],  # somebody says yes during a long word
    ],
)
def test_the_first_and_the_longer_word_play_whole(tmp_path, spec):
    words = in_order([{"w": w, "t0": a, "t1": b} for w, a, b in spec])
    ctx = _cut_ctx(tmp_path, [(w["w"], w["t0"], w["t1"]) for w in words], [(a, max(b, a + 0.05)) for _, a, b in spec], 5.0)
    pieces = build_edl(ctx)["pieces"]
    for _, a, b in spec:
        assert any(p["src0"] <= a + 0.04 and b <= p["src1"] + 0.04 for p in pieces), (a, b, pieces)


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_words_that_overlap_or_have_no_length_are_kept_whole(tmp_path_factory, data):
    """Two people at once, or a recogniser that gives a word no time of its own: every kept word plays in one piece."""
    n = data.draw(st.integers(1, 12))
    t, spec = 0.0, []
    for k in range(n):
        t = max(0.0, t + data.draw(st.sampled_from([0.0, 0.1, 0.3, 0.9, 2.5])))
        long = data.draw(st.sampled_from([0.0, 0.02, 0.2, 0.5, 1.8]))
        spec.append((f"word{k}" + data.draw(st.sampled_from(["", "", "."])), round(t, 2), round(t + long, 2)))
        t += long * data.draw(st.sampled_from([1.0, 1.0, 0.3]))  # sometimes the next word starts inside this one
    end = max(b for _, _, b in spec) + 1.5
    tmp: Path = tmp_path_factory.mktemp("words")
    voiced = [(a, max(b, a + 0.05)) for _, a, b in spec]
    spec = [(w["w"], w["t0"], w["t1"]) for w in in_order([{"w": w, "t0": a, "t1": b} for w, a, b in spec])]
    edl = build_edl(_cut_ctx(tmp, spec, voiced, end))  # the cut refuses an edit that plays part of a word
    assert not edl["reject"]


def test_a_removed_filler_right_before_the_first_word_does_not_come_back(tmp_path):
    """The trim ends a few milliseconds inside the first word; the beat before that word then reached back over it."""
    from rushes import edges

    ctx = _cut_ctx(tmp_path, [("Uh,", 1.0, 1.27), ("hello.", 1.27, 1.9)], [(0.6, 1.9)], 5.0)
    words = read_artifact(ctx.w("words.json"), "words")
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    from rushes.voice_activity import voice_envelope

    env = voice_envelope(ctx.w("voice.wav"))
    pieces = [{"src0": 1.3, "src1": 2.0, "sids": [0]}]
    edges.fit_edges(
        pieces, words, {0}, sents, env, edges.speech_relative_floor(env), duration=5.0, scene_starts=[], lead_in=0.25,
        tail=0.7, post_roll=0.45, forbidden=[(0.97, 1.3)],
    )  # fmt: skip
    assert pieces[0]["src0"] == pytest.approx(1.27)


def test_a_film_in_another_order_still_starts_before_its_first_word(tmp_path):
    """There the pieces themselves may not be grown into, the first one too: that took the beat before its word away."""
    from rushes import edges
    from rushes.voice_activity import voice_envelope

    ctx = _cut_ctx(tmp_path, [("Hello.", 1.0, 1.6), ("Bye.", 3.0, 3.6)], [(1.0, 1.6), (3.0, 3.6)], 5.0)
    words, sents = (read_artifact(ctx.w(f"{k}.json"), k) for k in ("words", "sentences"))
    env = voice_envelope(ctx.w("voice.wav"))
    pieces = [{"src0": 2.9, "src1": 3.7, "sids": [1]}, {"src0": 0.9, "src1": 1.7, "sids": [0]}]
    edges.fit_edges(
        pieces, words, {0, 1}, sents, env, edges.speech_relative_floor(env), duration=5.0, scene_starts=[], lead_in=0.25,
        tail=0.7, post_roll=0.45, forbidden=[(p["src0"], p["src1"]) for p in pieces],
    )  # fmt: skip
    assert pieces[0]["src0"] == pytest.approx(2.75, abs=0.03)


def _ends(tail: list[float], word_t1: float) -> bool:
    """Whether the final check takes a finished sentence for whole when the recording ends on ``tail`` (dB, 10 ms each)."""
    import numpy as np

    from rushes import edges

    env = np.concatenate([np.full(100, -60.0), np.full(200, -20.0), np.array(tail)])
    end = len(env) * edges.HOP
    edl = {
        "pieces": [{"src0": 0.6, "src1": end}],
        "source_duration": end,
        "edges": {"last_word_t1": word_t1, "sentence_end": True, "unaccounted_s": 0.0, "onset": 1.0},
    }
    _, info = edges.edges_gate(edl, env, min_tail_s=0.3, master_s=end + 0.4, last_word_out_s=word_t1 - 0.6)
    return info["end"]["source_end_ok"]


@pytest.mark.parametrize(
    ("tail", "whole"),
    [
        ([-60.0] * 9, True),  # stop pressed right after the last word: its voice is over
        ([-35.0, -50.0, *[-58.0] * 7, -120.0], True),
        ([-20.0] * 9, False),  # still speaking
        ([-60.0] * 8, True),
        ([-60.0] * 7, False),
        ([-60.0] * 3, False),  # too little to tell a finished word from the pause inside one
        ([-120.0] * 9, False),  # cut off in the word, and padded with nothing
    ],
)
def test_a_recording_that_stops_right_after_a_finished_sentence_is_whole(tail, whole):
    assert _ends(tail, 3.0) is whole


def _caption_strip(tmp_path, words: list[str], lit: int, name: str):
    """The caption line of ``words`` as it is drawn, 90 px high, with word ``lit`` in the colour of the spoken one."""
    import subprocess

    import numpy as np

    from rushes.render.compose import ass_filter
    from rushes.stages.captions import build_subs

    row = [[k * 0.5, k * 0.5 + 0.5, w] for k, w in enumerate(words)]
    subs = build_subs([row], _hl_cfg(max_chars=40, size=0.08), 640, 360)
    subs.save(str(tmp_path / name))
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=640x360:r=25:d=4", "-ss", str(lit * 0.5 + 0.25)]
    cmd += ["-vf", ass_filter(tmp_path / name, None), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8).reshape(360, 640, 3).astype(int)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize(
    ("words", "first_is"),
    [
        (["\u0645\u0631\u062d\u0628\u0627", "\u0628\u0643\u0645", "\u0641\u064a", "\u0647\u0630\u0627"], "right"),  # Arabic
        (["\u05e9\u05dc\u05d5\u05dd", "\u05dc\u05db\u05d5\u05dc\u05dd", "\u05d4\u05d9\u05d5\u05dd."], "right"),  # Hebrew
        (["Welcome", "to", "this", "take."], "left"),
        (["Gr\u00f6\u00dfe", "\u4f60\u597d", "\u041f\u0440\u0438\u0432\u0435\u0442"], "left"),
    ],
)
def test_captions_are_read_in_the_direction_of_their_language(tmp_path, words, first_is):
    import numpy as np

    picture = _caption_strip(tmp_path, words, 0, "line.ass")
    lit = np.where((picture[..., 0] - picture[..., 2] > 80).any(axis=0))[0]  # the spoken word is yellow
    ink = np.where((picture.max(axis=2) > 80).any(axis=0))[0]
    assert lit.size and ink.size
    assert (lit.mean() > ink.mean()) == (first_is == "right")
    assert abs(lit.min() - ink.min() if first_is == "left" else lit.max() - ink.max()) <= 4  # px: the soft edge of a letter


@pytest.mark.parametrize(
    ("words", "encoding"), [(["\u0645\u0631\u062d\u0628\u0627", "\u0628\u0643\u0645"], -1), (["Hello", "there"], 1)]
)
def test_the_large_captions_are_read_in_that_direction_too(words, encoding):
    from rushes.stages.captions import build_emphasis_subs

    from .test_emphasis_captions import _cfg

    card = {"t0": 0.0, "t1": 1.0, "words": [[0.5 * k, 0.5 * k + 0.5, w] for k, w in enumerate(words)]}
    assert build_emphasis_subs([card], _cfg(), 1920, 1080).styles["Emphasis"].encoding == encoding


def test_a_caption_file_without_such_text_is_what_it_was(tmp_path):
    _caption_strip(tmp_path, ["Welcome", "to", "this."], 0, "line.ass")
    assert ",10,10,10,-1" not in (tmp_path / "line.ass").read_text() and "0,0,0,-1\n" not in (tmp_path / "line.ass").read_text()


@pytest.mark.parametrize("fps", [15.0, 18.4358, 23.976, 24.0, 25.0, 30.0, 60.0])
@pytest.mark.parametrize("starts", [2.0, 2.02, 2.05, 2.07])
def test_the_end_of_the_edit_never_reaches_into_the_next_removed_sentence(tmp_path, fps, starts):
    """The end was rounded up to a whole picture, into the first sound of what the person cut."""
    import json

    ctx = _cut_ctx(tmp_path, [("Hello", 0.5, 0.9), ("there.", 0.9, 1.4), ("Not", starts, 2.7), ("this.", 2.7, 3.2)],
                   [(0.5, 1.4), (starts, 3.2)], 6.0, edits={"cut": [1]})  # fmt: skip
    ing = json.loads(ctx.w("ingest.json").read_text())
    ctx.w("ingest.json").write_text(json.dumps(ing | {"fps": fps}))
    edl = build_edl(ctx)
    assert edl["pieces"][-1]["src1"] <= starts and not edl.get("stray_words")
    assert edl["edges"]["tail_s"] >= 0.45


def test_sentences_end_in_every_script():
    from rushes.stages.transcribe import sentences_from_words

    said = ["\u4f60\u597d\u3002", "\u4e16\u754c\uff01", "\u0634\u0643\u0631\u0627\u061f", "\u0917\u092f\u093e\u0964", "Yes."]
    words = [{"w": w, "t0": k * 0.5, "t1": k * 0.5 + 0.4, "i": k} for k, w in enumerate(said)]
    assert [s["text"] for s in sentences_from_words(words)] == said


@pytest.mark.parametrize("fps", [24.0, 30.0, 60.0])
def test_a_cut_without_a_beat_still_leaves_the_quiet_the_check_asks_for(tmp_path, fps):
    """``cut.lead_in = 0``: the film started 0.1 s before its first word, and the final check wants 0.15 s of quiet."""
    import json

    from rushes import edges

    ctx = _cut_ctx(tmp_path, [("Hello", 0.5, 0.9), ("there.", 0.9, 1.4)], [(0.5, 1.4)], 4.0)
    ing = json.loads(ctx.w("ingest.json").read_text())
    ctx.w("ingest.json").write_text(json.dumps(ing | {"fps": fps}))
    ctx.profile.values["cut.lead_in"] = 0.0
    edl = build_edl(ctx)
    assert edl["edges"]["onset"] - edl["pieces"][0]["src0"] >= edges.BUS_HEAD_S - 1e-6


def test_a_film_that_starts_right_behind_removed_speech_gets_no_more_held_picture_than_asked_for(tmp_path):
    """``cut.lead_in = 0`` and 0.04 s of quiet in front of the first word: the longer quiet is only taken where it was
    recorded, and nobody asked for a held picture in its place."""
    from rushes import edges

    ctx = _cut_ctx(tmp_path, [("Not", 0.5, 0.9), ("this.", 0.9, 1.4), ("Hello", 1.44, 1.9), ("there.", 1.9, 2.4)],
                   [(0.5, 1.4), (1.44, 2.4)], 5.0, edits={"cut": [0]})  # fmt: skip
    ctx.profile.values["cut.lead_in"] = 0.0
    edl = build_edl(ctx)
    asked = float(ctx.p("qa.min_lead_s", edges.MIN_START_LEAD))
    assert edl["pieces"][0]["src0"] > 0 and edl["edges"]["lead_s"] < asked
    assert edl["lead_pad_s"] <= max(0.0, asked - edl["edges"]["lead_s"]) + 1 / 30 + 1e-6
