"""The final check of pauses measures the video against what the edit planned (issue #940). Made-up sound and words only."""

from __future__ import annotations

import json

import numpy as np
import pytest

from rushes import pauses
from rushes.failed_checks import failed_checks
from rushes.gatehelp import explain
from rushes.stages import qa
from rushes.stages.cut import build_edl

from .test_edges import _cut_ctx

RATE = 16000


def _sound(ctx, duration, parts, floor=0.0005):
    """voice.wav: a quiet room and ``parts`` [(t0, t1, level)], each a tone that swells and fades ten times a second."""
    import soundfile as sf

    t = np.arange(int(duration * RATE)) / RATE
    x = floor * np.random.default_rng(0).standard_normal(len(t))
    for a, b, level in parts:
        m = (t >= a) & (t < b)
        x[m] += level * np.sin(2 * np.pi * 180 * t[m]) * (0.5 + 0.5 * np.sin(2 * np.pi * 10 * t[m]))
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), RATE)


def _take(tmp_path, spec, duration, *, sound=(), floor=0.0005, edits=None, **settings):
    """A take with the words of ``spec`` spoken and ``sound`` between them."""
    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _w, a, b in spec], duration, edits=edits)
    ctx.profile.values.update(settings)
    _sound(ctx, duration, [(a, b, 0.3) for _w, a, b in spec] + list(sound), floor)
    return ctx


def _check(ctx, edl, **q):
    """The real gate on the edit the cut made."""
    r = qa.QARun(ctx, {"max_pause": 1.2, **q}, ctx.w("master.mp4"), {})
    r._arts["work/edl.json"] = edl
    r._arts["work/captions.json"] = {"mode": "off"}
    qa.pauses_gate(r)
    return r


LINES = [("First", 1.0, 1.4), ("line.", 1.5, 2.0), ("Second", 7.0, 7.4), ("line.", 7.5, 8.0)]
ASKED = [("Why", 1.0, 1.4), ("bother?", 1.5, 2.0), ("Because", 3.6, 4.0), ("it", 4.1, 4.3), ("works.", 4.4, 5.0)]
SILENCE = {"cut.engine": "silence", "cut.max_pause": 1.5, "cut.silence_db": -40.0}
TOOL = [(2.0, 7.0, 0.05)]


# ------------------------------------------------------------------------------------------------ what must still fail
def test_a_pause_nobody_planned_fails_with_its_time_and_words(tmp_path):
    """An edit list that holds five seconds of silence the cut never planned."""
    ctx = _take(tmp_path, LINES, 9.0)
    edl = build_edl(ctx)
    bad = edl | {"pieces": [dict(edl["pieces"][0], src0=0.5, src1=8.5, out0=0.0, out1=8.0, f0=0, f1=240)]}
    r = _check(ctx, bad)
    assert r.gates["pauses"] is False
    (row,) = r.info["pauses"]["over"]
    assert row["t"] == pytest.approx(1.5) and row["s"] == pytest.approx(5.0)
    assert (row["before"], row["after"]) == ("First line.", "Second line.")


def test_a_pause_clearly_longer_than_planned_fails():
    words = [[0.0, 1.0, "One."], [4.0, 5.0, "Two."]]
    plan = [{"t0": 1.0, "t1": 3.0, "s": 2.0, "kind": "sound", "why": "x"}]
    (row,) = pauses.over(words, plan, 1.2)
    assert row["s"] == 3.0 and row["planned_s"] == 2.0
    assert not pauses.over([[0.0, 1.0, "One."], [3.1, 5.0, "Two."]], plan, 1.2)  # nobody hears a tenth of a second


def test_a_plan_for_one_place_excuses_no_other_place():
    words = [[0.0, 1.0, "One."], [3.0, 4.0, "Two."], [6.0, 7.0, "Three."]]
    plan = [{"t0": 1.0, "t1": 3.0, "s": 2.0, "kind": "sound", "why": "x"}]
    assert [r["t"] for r in pauses.over(words, plan, 1.2)] == [4.0]


def test_an_edit_list_without_a_plan_keeps_the_old_limit():
    words = [[0.0, 1.0, "One."], [2.3, 3.0, "Two."]]
    assert pauses.over(words, None, 1.2) and not pauses.over(words, None, 1.4)


def test_silence_that_the_sound_engine_should_have_cut_fails(tmp_path):
    """The gap between the words is quiet from end to end, and it stayed in the edit all the same."""
    ctx = _take(tmp_path, LINES, 9.0, **SILENCE)
    edl = build_edl(ctx)
    whole = [dict(edl["pieces"][0], src0=0.5, src1=8.5, out0=0.0, out1=8.0, f0=0, f1=240)]
    words = json.loads(ctx.w("words.json").read_text())["words"]
    plan = pauses.planned(ctx, whole, words, [], set(), {"max_pause": 1.5, "pre_roll": 0.35, "post_roll": 0.45}, "silence")
    assert not [p for p in plan if p["s"] > 1.65]
    assert _check(ctx, edl | {"pieces": whole, "pauses": plan}).gates["pauses"] is False


def test_noise_of_the_room_is_no_reason_for_a_pause(tmp_path):
    """The room is louder than cut.silence_db, so the engine finds no silence and leaves five empty seconds in."""
    ctx = _take(tmp_path, LINES, 9.0, floor=0.01, **SILENCE)
    edl = build_edl(ctx)
    assert len(edl["pieces"]) == 1
    assert _check(ctx, edl).gates["pauses"] is False


def test_a_sound_in_half_of_a_pause_does_not_excuse_the_silent_half(tmp_path):
    ctx = _take(tmp_path, LINES, 9.0, sound=[(2.0, 3.0, 0.05)], floor=0.01, **SILENCE)
    assert _check(ctx, build_edl(ctx)).gates["pauses"] is False


def test_the_beat_after_a_point_is_no_licence_inside_a_sentence(tmp_path):
    """cut.key_pause 1.9 is for the end of a point. A pause of that length in the middle of a sentence was not planned."""
    spec = [("We", 1.0, 1.4), ("build", 3.0, 3.4), ("it.", 3.5, 4.0)]
    ctx = _take(tmp_path, spec, 6.0, **{"cut.key_pause": 1.9})
    edl = build_edl(ctx)
    whole = [dict(edl["pieces"][0], src0=0.5, src1=5.0, out0=0.0, out1=4.5, f0=0, f1=135)]
    words, sents = (json.loads(ctx.w(f"{n}.json").read_text())[n] for n in ("words", "sentences"))
    E = {"max_pause": 0.9, "pre_roll": 0.35, "post_roll": 0.45, "key_pause": 1.9, "key_sids": {0}}
    assert not pauses.planned(ctx, whole, words, sents, set(), E, "words")


# ------------------------------------------------------------------------------------------------ what is kept on purpose
def test_the_beat_after_a_point_passes(tmp_path):
    ctx = _take(tmp_path, ASKED, 6.0, **{"cut.key_pause": 1.7})
    edl = build_edl(ctx)
    (row,) = [p for p in edl["pauses"] if p["s"] > 1.2]
    assert row["kind"] == "point" and row["s"] == pytest.approx(1.6, abs=0.01)
    r = _check(ctx, edl)
    assert r.gates["pauses"] is True and r.info["long_pauses"] == [] and r.info["pauses"]["planned"] == 1


def test_a_slow_style_passes(tmp_path):
    spec = [("We", 1.0, 1.4), ("breathe", 1.5, 2.0), ("slowly", 3.8, 4.3), ("now.", 4.4, 5.0)]
    ctx = _take(tmp_path, spec, 6.0, **{"cut.max_pause": 1.9, "cut.post_roll": 0.9})
    edl = build_edl(ctx)
    assert [p["kind"] for p in edl["pauses"] if p["s"] > 1.2] == ["pace"]
    assert _check(ctx, edl).gates["pauses"] is True


def test_the_sound_of_the_place_passes_and_says_why(tmp_path):
    """A tool runs for five seconds between two lines: gameplay and made-by-hand cut by sound."""
    ctx = _take(tmp_path, LINES, 9.0, sound=TOOL, **SILENCE)
    edl = build_edl(ctx)
    (row,) = [p for p in edl["pauses"] if p["s"] > 1.65]
    assert row["kind"] == "sound" and "sound" in row["why"]
    assert _check(ctx, edl).gates["pauses"] is True


def test_a_loud_even_sound_is_the_place_and_not_its_silence(tmp_path):
    """A machine that never stops, nearly as loud as the voice."""
    ctx = _take(tmp_path, LINES, 9.0, floor=0.08, **SILENCE)
    assert _check(ctx, build_edl(ctx)).gates["pauses"] is True


def test_an_edit_that_cuts_nothing_plans_its_pauses(tmp_path):
    ctx = _take(tmp_path, LINES, 9.0, **{"cut.engine": "none"})
    edl = build_edl(ctx)
    assert "whole" in {p["kind"] for p in edl["pauses"]}
    assert _check(ctx, edl).gates["pauses"] is True


def test_a_picture_led_edit_plans_its_stretches_without_words(tmp_path):
    ctx = _take(tmp_path, LINES, 9.0)
    pieces = [dict(src0=0.5, src1=8.5, out0=0.0, out1=8.0, f0=0, f1=240, sids=[])]
    words = json.loads(ctx.w("words.json").read_text())["words"]
    E = {"max_pause": 0.9, "pre_roll": 0.35, "post_roll": 0.45}
    (row,) = pauses.planned(ctx, pieces, words, [], set(), E, "highlights")
    assert row["kind"] == "picture" and row["s"] == pytest.approx(5.0)


def test_a_sentence_a_person_kept_plays_whole(tmp_path):
    """Hands-on: ``keep`` brings the whole sentence into an edit cut by sound, with the silence in it."""
    spec = [("One", 1.0, 1.4), ("word", 1.5, 2.0), ("then", 5.0, 5.4), ("more.", 5.5, 6.0)]
    ctx = _take(tmp_path, spec, 8.0, edits={"keep": [0]}, **SILENCE)
    edl = build_edl(ctx)
    assert [p["kind"] for p in edl["pauses"] if p["s"] > 1.65] == ["asked"]
    assert _check(ctx, edl).gates["pauses"] is True


def test_the_beat_between_the_opening_line_and_the_start_passes(tmp_path):
    """cold_open copies a line to the head; the video then begins with its own lead-in, long in a calm style."""
    spec = [
        ("Welcome", 3.0, 3.4), ("to", 3.5, 3.6), ("the", 3.7, 3.8), ("workshop", 3.9, 4.4), ("today.", 4.5, 5.0),
        ("This", 6.0, 6.3), ("changes", 6.4, 6.9), ("everything", 7.0, 7.6), ("we", 7.7, 7.8), ("know.", 7.9, 8.4),
        ("Thank", 9.4, 9.8), ("you.", 9.9, 10.3),
    ]  # fmt: skip
    ctx = _take(tmp_path, spec, 13.0, edits={"cold_open": 1}, **{"cut.lead_in": 1.5, "cut.post_roll": 0.9, "cut.max_pause": 1.0})
    edl = build_edl(ctx)
    assert edl.get("cold_open"), edl["warnings"]
    assert "opening" in {p["kind"] for p in edl["pauses"]}
    assert _check(ctx, edl).gates["pauses"] is True


def test_a_take_without_words_has_no_pauses(tmp_path):
    ctx = _take(tmp_path, [("x", 1.0, 1.1)], 6.0, sound=[(1.0, 5.0, 0.1)], **SILENCE)
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": []}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": []}))
    edl = build_edl(ctx)
    assert "pauses" not in edl
    assert _check(ctx, edl).gates["pauses"] is True


def test_the_sting_after_the_hook_is_no_pause():
    words = [[0.0, 1.0, "One."], [6.0, 7.0, "Two."]]
    assert not pauses.over(words, None, 1.2, sting=(1.2, 5.6))
    assert pauses.over(words, None, 1.2, sting=(1.2, 3.0))[0]["s"] == pytest.approx(3.2)


@pytest.mark.parametrize("limit", [0.35, 0.45, 0.8, 0.9, 1.1, 1.5, 1.9])
@pytest.mark.parametrize("pause", [0.5, 1.0, 1.6, 4.0])
def test_every_pace_passes_its_own_edit(tmp_path, limit, pause):
    """Whatever the pace, what the words engine made of a pause passes the check, with the check's limit at its lowest."""
    spec = [("We", 1.0, 1.4), ("build", 1.5, 2.0), ("it", 2.0 + pause, 2.4 + pause), ("here.", 2.5 + pause, 3.0 + pause)]
    ctx = _take(tmp_path, spec, 5.0 + pause, **{"cut.max_pause": limit, "cut.key_pause": limit})
    assert _check(ctx, build_edl(ctx), max_pause=0.3).gates["pauses"] is True


# ------------------------------------------------------------------------------------------------ what a person reads
def test_the_failed_check_names_the_place():
    info = {
        "long_pauses": [5.0],
        "pauses": {"over": [{"t": 1.5, "s": 5.0, "limit_s": 1.2, "before": "First line.", "after": "Second"}]},
    }
    (check,) = failed_checks(["pauses"], info, {"max_pause": 1.2}, offset=0.5)
    assert check["time"] == 2.0 and "0:02" in check["sentence"]
    assert (check["value"], check["limit"]) == (5.0, 1.2)
    assert "First line." in check["fix"] and "Second" in check["fix"]


def test_the_help_reads_without_a_measurement():
    cause, fix = explain("pauses", {})
    assert "unmeasured" not in cause + fix
