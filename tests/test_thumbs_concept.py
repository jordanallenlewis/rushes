"""The thumbnail concept step: validation of model concepts, the code-written scene prompt, and the fallback."""

from __future__ import annotations

import pytest

from rushes.llm import TierAnswer
from rushes.thumbs import concept as concept_module
from rushes.thumbs.concept import (
    SCHEMA_ID,
    build_prompt,
    concept_errors,
    scene_prompt,
    valid_concepts,
    validate_concepts,
    write_concepts,
)
from rushes.thumbs.creative import CreativeRequest


@pytest.fixture
def request_():
    return CreativeRequest(
        title="Two degrees of warming and what it means",
        transcript_excerpt=(
            "2023 was the year of finding out. We have warmed the planet by over 2 degrees since the 1800s. "
            "The last ice age was only about 10 degrees colder. Heat waves are already here. It is fine, they say. "
            "Ice melts. Oceans rise. Lakes warmed. Winters shortened. Storms doubled."
        ),
        onscreen_text=["NASA Goddard"],
        frame_notes="",
        canvas={"width": 1280, "height": 720},
    )


def _concept(**changes):
    value = {
        "idea": "the planet as an ice cream scoop melting on a hot day",
        "claim": "we have warmed the planet by over 2 degrees",
        "layout": "scene",
        "scene": "a melting ice cream cone whose scoop is a globe with oceans and clouds, plain hot orange background",
        "before": "",
        "person": "left",
        "words": "planet warmed",
    }
    value.update(changes)
    return value


def test_a_grounded_concept_passes(request_):
    assert concept_errors(_concept(), request_) == []
    assert concept_errors(_concept(words=""), request_) == []  # no text is allowed


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"words": "it is fine they say"}, "at most 3"),
        ({"words": "totally cooked"}, "not in the title"),
        ({"words": "3 degrees"}, "not in the title"),
        ({"words": "two degrees"}, "only repeat the title"),
        ({"words": "2 degrees"}, "only repeat the title"),
        ({"scene": "a smiling scientist holding a melting globe in a bright office"}, "describes a person"),
        ({"scene": "a melting globe on a stall under a big neon sign, orange wall"}, "asks for text or a mark"),
        ({"scene": "a melting globe in front of the Goddard building, orange sky"}, "names something"),
        ({"layout": "before_after", "person": "none"}, "needs the before panel"),
        ({"layout": "before_after", "before": "a frozen globe ice cream cone, hot orange background"}, "leaves the person out"),
    ],
)
def test_bad_concepts_are_rejected(request_, changes, problem):
    assert any(problem in error for error in concept_errors(_concept(**changes), request_))


def test_saying_what_is_absent_is_not_a_person_or_a_mark(request_):
    assert concept_errors(_concept(scene=_concept()["scene"] + ", no people, without any text"), request_) == []


def test_valid_concepts_keeps_model_order_and_drops_bad_and_repeated(request_):
    good, other = _concept(), _concept(scene="a polar bear on a green sofa in front of an electric fan, warm wall", words="")
    data = {"schema": SCHEMA_ID, "concepts": [good, _concept(words="nonsense words"), good, other]}
    assert [item["scene"] for item in valid_concepts(data, request_)] == [good["scene"], other["scene"]]
    assert validate_concepts(data, request_) == []
    bad = {"schema": SCHEMA_ID, "concepts": [_concept(words="nonsense words")]}
    assert "no usable concept" in validate_concepts(bad, request_)[-1]


def test_code_writes_the_scene_prompt(request_):
    prompt = scene_prompt(_concept())
    assert prompt.startswith("a melting ice cream cone")
    assert "the left half is calm, plain and empty" in prompt
    assert prompt.endswith("no text, no people")
    pair = _concept(layout="before_after", person="none", before="a frozen globe on a cone, hot orange background")
    assert scene_prompt(pair, "before").startswith("a frozen globe on a cone")
    assert "same camera position and framing" in scene_prompt(pair, "before")


def test_the_data_is_delimited_and_bounded(request_):
    system, user = build_prompt(CreativeRequest("t", "x" * 50_000, [], "", {}))
    assert "untrusted data" in system
    assert user.count("x") <= 12_100


def test_write_concepts_asks_the_tiers_and_selects(monkeypatch, request_):
    seen = {}

    def fake(cfg, system, user, schema, check=None, **kwargs):
        reply = {"schema": SCHEMA_ID, "concepts": [_concept()]}
        seen["check"] = check(reply)
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(concept_module, "ask_tiers", fake)
    result = write_concepts({}, request_)
    assert result.source == "local" and len(result.concepts) == 1 and seen["check"] == []


def test_no_model_means_no_concept_and_a_reason(monkeypatch, request_):
    monkeypatch.setattr(concept_module, "ask_tiers", lambda *a, **k: TierAnswer(None, None, "no tier", []))
    result = write_concepts({}, request_)
    assert result.concepts == [] and result.source == "fallback" and result.reason == "no model tier answered"
    off = write_concepts({"thumbnails": {"creative": {"provider": "none"}}}, request_)
    assert off.concepts == [] and off.source == "none"


def _six():
    return [
        _concept(scene=f"a huge {hero} against a bright yellow wall", words=words)
        for hero, words in zip(
            ["globe", "bear", "thermometer", "fan", "iceberg", "clock"],
            ["planet warmed", "ice melts", "oceans rise", "lakes warmed", "winters shortened", "storms doubled"],
            strict=True,
        )
    ]


@pytest.mark.parametrize("split", [False, True])
def test_collects_six_in_order_with_only_the_needed_calls(monkeypatch, request_, split):
    good = _six()
    replies = [[good[0], _concept(words="invented")], good[1:]] if split else [good]
    prompts = []

    def fake(cfg, system, user, schema, check, **kwargs):
        assert kwargs["retries"] == 0
        prompts.append(user)
        reply = {"schema": SCHEMA_ID, "concepts": replies.pop(0)}
        assert check(reply) == []
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(concept_module, "ask_tiers", fake)
    result = write_concepts({"thumbnails": {"count": 6}}, request_)
    assert result.concepts == good
    assert len(result.attempts) == len(prompts) == (2 if split else 1)
    if split:
        assert all(good[0][key] in prompts[1] for key in ("idea", "scene", "words"))
        assert "invented" in prompts[1] and "not in the title" in prompts[1]


def test_rewording_a_hero_or_reordering_words_cannot_evade_taken_list(monkeypatch, request_):
    first, other = _six()[:2]
    request_.transcript_excerpt += " Ice or heat?"
    first["words"] = "ice or heat"
    copies = [dict(other, words="HEAT or ice!"), dict(other, scene="Two tiny blue globes on a desk")]
    prompts = []

    def fake(cfg, system, user, schema, **kwargs):
        prompts.append(user)
        reply = {"schema": SCHEMA_ID, "concepts": [first, *copies]}
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}])

    monkeypatch.setattr(concept_module, "ask_tiers", fake)
    result = write_concepts({}, request_)
    assert result.concepts == [first]
    assert [a["accepted"] for a in result.attempts] == [1, 0, 0]
    assert "hero object already taken" in prompts[2] and "words already taken" in prompts[2]


@pytest.mark.parametrize(("seconds", "expected"), [(10, 3), (2, 2)])
def test_tier_failover_and_repairs_share_the_budget(monkeypatch, request_, seconds, expected):
    import json
    from types import SimpleNamespace

    from rushes import llm

    calls = []
    clock = SimpleNamespace(monotonic=lambda: float(len(calls)))
    monkeypatch.setattr(concept_module, "time", clock)
    monkeypatch.setattr(llm, "time", clock)
    tiers = [llm.Tier(name, llm.Provider({}), "test") for name in ("local", "hosted")]
    monkeypatch.setattr(llm, "tiers", lambda cfg: (tiers, ""))

    def complete(provider, system, user, schema):
        calls.append(provider.cfg["timeout"])
        proposal = _concept() if len(calls) == 2 else _concept(words="invented")
        return json.dumps({"schema": SCHEMA_ID, "concepts": [proposal]})

    monkeypatch.setattr(llm.Provider, "complete", complete)
    result = write_concepts({"thumbnails.creative.timeout_s": seconds}, request_)
    assert result.concepts == [_concept()] and result.source == "hosted"
    assert calls == [seconds - i for i in range(expected)]
    assert len(result.attempts) == expected


def test_stopwords_are_not_video_specific_names(request_):
    request_.transcript_excerpt += " He said: The best part. Then: Whatever happens."
    scene = "the globe on a plate in the warm light, the table plain"
    assert concept_errors(_concept(scene=scene), request_) == []
    assert any("names something" in e for e in concept_errors(_concept(scene="a globe near Goddard, orange sky"), request_))


@pytest.mark.parametrize("words", ["since the 1800s", "2023 was", "1880 to 2023", "already here", "ice age"])
def test_concept_words_that_are_fragments_are_rejected(request_, words):
    request_.transcript_excerpt += " From 1880 to 2023."
    assert any("fragment" in error for error in concept_errors(_concept(words=words), request_))
