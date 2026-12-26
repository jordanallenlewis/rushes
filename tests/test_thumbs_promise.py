"""Words on a thumbnail make sense alone, and words, picture and title are one promise (#1046)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from rushes.artifacts import read_artifact, write_artifact
from rushes.disclosure import FRAMES_KEY
from rushes.llm import TierAnswer
from rushes.thumbs import judge as judge_module
from rushes.thumbs.concept import concept_errors
from rushes.thumbs.creative import CreativeRequest, _option_errors, transcript_headline
from rushes.thumbs.judge import PROMISE_ID, judge, judge_promises
from rushes.thumbs.promise import says_nothing

from .test_thumbs import _stage_ctx, ffmpeg_only


@pytest.mark.parametrize(
    "scrap",
    [
        "other direction",  # the words of #1046
        "higher baseline",
        "Natural variability",  # and of #1073
        "Warmed a fifth",
        "already here",
        "natural changes",
        "the other works",
        "global warming",
        "melting ice",
        "abandoned house",
        "a third",
        "very different",
        "1980s",
        "and then",
        "real frames",
        "climate change",
        "budget cut",
        "heat wave",
        "small changes",
        "two different directions",
        "baseline was higher",
        "cut flowers",
        "because it rained",
        "if it melts",
        "the last 10",
        "work week",
        "tree rings",
        "bus stops",
        "stock prices",
        "rain drops",
        "tax cuts",
        "",
    ],
)
def test_scraps_of_a_sentence_are_refused(scrap):
    assert says_nothing(scrap)
    assert says_nothing(scrap.upper())


@pytest.mark.parametrize(
    "line",
    [
        "only 10 degrees",  # the good one of #1046
        "ONLY 10 DEGREES",
        "12 SAMPLES RETURNED",
        "TWO SAMPLES CRACKED",
        "Why ice melts",
        "Is it too late?",
        "MOON MISSION WORKS",
        "THE ICE IS GONE",
        "RIVERS MOVE",
        "20TH CENTURY CHANGED CLIMATE",
        "NO SNOW LEFT",
        "COAL VS SUN",
        "STOP BURNING COAL",
        "NOBODY SAW IT",
        "THE LAKE VANISHED",
        "RIVER ROSE 2 METERS",
        "PRICES FELL",
        "IT NEVER STOPPED",
        "Without water we die",
        "Germany bans cars",
        "Glaciers retreat",
        "Cut your bills",  # an order may start with any plain verb
        "Use less salt",
        "Lose weight",
        "Protect the bees",
        "Sleep better",
        "3 ways to save",
        "PRICES WENT HIGHER",
        "The oldest bridge",
        "Water falls",
        "The bell rings twice",
    ],
)
def test_words_that_say_something_alone_pass(line):
    assert says_nothing(line) is None


INTERVIEW = CreativeRequest(
    title="Is the climate really changing?",
    transcript_excerpt="So we go in the other direction, from a higher baseline. The last ice age was only 10 degrees colder.",
    onscreen_text=[],
    frame_notes="",
    canvas={"width": 1280, "height": 720},
)


@pytest.mark.parametrize("words, good", [("other direction", False), ("higher baseline", False), ("only 10 degrees", True)])
def test_the_interviews_words_reach_neither_kind_of_thumbnail_as_scraps(words, good):
    """All three are grounded in the talk word for word: that alone was enough before."""
    concept = {
        "idea": "a mammoth enjoys a mild ice age in a deck chair",
        "claim": "the last ice age was only 10 degrees colder",
        "layout": "scene",
        "scene": "a woolly mammoth in a striped deck chair on a bright green lawn, blue sky",
        "before": "",
        "person": "left",
        "words": words,
    }
    option = {
        "lines": [{"text": words.upper()[:14].strip(), "emphasis": True, "color": "hot"}]
        if len(words) <= 14
        else [
            {"text": words.upper().rpartition(" ")[0], "emphasis": True, "color": "hot"},
            {"text": words.upper().rpartition(" ")[2], "emphasis": False, "color": "white"},
        ],
        "claim": "only 10 degrees colder",
        "subject_side": "right",
        "mood": "warm",
    }
    for errors in (concept_errors(concept, INTERVIEW), _option_errors(option, INTERVIEW)):
        assert (not errors) is good, errors
        assert good or any("alone" in error for error in errors)


def test_a_line_from_the_talk_says_something_or_there_is_none():
    line = transcript_headline(INTERVIEW, taken=lambda _text: False)
    assert line is None or says_nothing(" ".join(part["text"] for part in line["lines"])) is None


def test_a_plural_noun_from_the_talk_is_no_claim():
    request = replace(INTERVIEW, transcript_excerpt="We counted the tree rings to find its age.")
    line = transcript_headline(request, taken=lambda _text: False)
    assert not line or " ".join(part["text"] for part in line["lines"]) != "TREE RINGS"


def _card(n: int, text: str, **more) -> dict:  # noqa: ANN003
    plate = {"id": "a", "kind": "broll", "description": f"picture {n}"}
    return {"file": f"thumbnail_{n}.jpg", "text": text, "plates": [plate], "gates": {}, "pass": True, **more}


def test_words_picture_and_title_are_judged_together_once():
    asked = []

    def ask(cfg, system, user, schema, check, **kwargs):  # noqa: ANN001, ANN003, ANN202
        asked.append(user)
        rows = [{"candidate": n, "one_promise": n != 2, "why": "the picture shows a boat"} for n in (1, 2, 3)]
        assert check({"schema": PROMISE_ID, "candidates": rows[:2]}), "a candidate without a verdict"
        reply = {"schema": PROMISE_ID, "candidates": rows}
        assert check(reply) == []
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    cards = [_card(n, text) for n, text in enumerate(("WHY ICE MELTS", "ONLY 10 DEGREES", ""), 1)]
    verdict = judge_promises(cards, "Is the climate changing?", {}, ask=ask)
    assert len(asked) == 1 and FRAMES_KEY not in asked[0]
    for part in ("Is the climate changing?", "WHY ICE MELTS", "ONLY 10 DEGREES", "picture 1", "picture 3"):
        assert part in asked[0]
    assert verdict["method"] == "local" and [row["one_promise"] for row in verdict["candidates"]] == [True, False, True]


@pytest.mark.parametrize("provider", ["none", "auto"])
def test_an_unchecked_promise_is_never_reported_as_a_match(provider):
    def missing(*_args, **_kwargs):
        assert provider == "auto"
        return TierAnswer(None, None, "no reply", [])

    cards = [_card(1, "WHY BUSES STOP"), _card(2, "WHY ICE MELTS")]
    result = judge_promises(cards, "Why ice melts", {"thumbnails.judge.provider": provider}, ask=missing)
    for row in result["candidates"]:
        assert row["one_promise"] is None and "check" in row["why"].lower()


def test_a_card_that_promises_something_else_never_wins():
    good = _card(1, "WHY ICE MELTS", score={"total": 0.4}, gates={"one_promise": True})
    other = _card(2, "ONLY 10 DEGREES", score={"total": 0.9}, gates={"one_promise": False})
    off = {"thumbnails": {"judge": {"provider": "none"}}}
    assert judge([good, other], off)["best"] == 0 and judge([other, good], off)["best"] == 1
    assert judge([other], off)["best"] is None


@ffmpeg_only
def test_the_stage_asks_once_and_says_what_does_not_fit(ctx_factory, tmp_path, monkeypatch):
    calls = []

    def ask(cfg, system, user, schema, **kwargs):  # noqa: ANN001, ANN003, ANN202
        calls.append(kwargs["label"])
        if kwargs["label"] != "thumbnail promise":
            return TierAnswer(None, None, "no tier", [])
        count = user.count('"words":')
        rows = [{"candidate": n, "one_promise": n > 1, "why": "the words are about a boat"} for n in range(1, count + 1)]
        return TierAnswer({"schema": PROMISE_ID, "candidates": rows}, "local", "ok", [])

    monkeypatch.setattr(judge_module, "ask_tiers", ask)
    ctx = _stage_ctx(ctx_factory, tmp_path, face=False, **{"thumbnails.style": "band"})
    write_artifact(ctx.w("words.json"), "words", [])
    from rushes.stages.thumbnails import thumbnails

    thumbnails(ctx)
    cards = read_artifact(ctx.o("thumbnails.json"), "thumbnails")
    assert calls.count("thumbnail promise") == 1
    assert cards[0]["gates"]["one_promise"] is False and not cards[0]["pass"]
    assert any("about a boat" in why for why in cards[0]["needs_a_look_reasons"])
    assert json.loads(ctx.o("thumbnails.json").read_text())["judge"]["promise"]["method"] == "local"


def test_a_title_cut_out_of_the_talk_is_no_headline_on_a_picture_nobody_presents(ctx_factory):
    """The sample take without a model: its rules took "Lands on a word" out of a sentence as the title."""
    from rushes.stages.thumbnails import _title_needs_context

    ctx = ctx_factory()
    ctx.w("copy.json").parent.mkdir(parents=True, exist_ok=True)
    for tier, words, fine in (
        ("rules", "Lands on a word", False),
        ("rules", "Why ice melts", True),
        ("rules", "Down the north face", True),
        ("profile", "Lands on a word", True),
    ):
        write_artifact(ctx.w("copy.json"), "copy", {"title": words, "title_source": {"tier": tier}})
        assert (_title_needs_context(ctx, words) is None) is fine
