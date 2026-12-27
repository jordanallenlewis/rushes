"""The pairwise thumbnail judge (#117): rules first, a validated model verdict as advice, frames kept local."""

from __future__ import annotations

import json

import numpy as np
import pytest
from PIL import Image

from rushes.disclosure import FRAMES_KEY
from rushes.llm import TierAnswer
from rushes.thumbs import ideas
from rushes.thumbs.judge import CRITERIA, JUDGE_SCHEMA, SCHEMA_ID, build_prompt, compare, judge, judge_errors, measure, promise

from .conftest import has_ffmpeg


def _image(path, level, spread):
    rng = np.random.default_rng(0)
    pixels = np.clip(rng.normal(level, spread, (90, 160, 3)), 0, 255).astype(np.uint8)
    Image.fromarray(pixels).save(path)
    return str(path)


def _card(
    tmp_path,
    name,
    *,
    smile=0.8,
    eyes=1.0,
    level=128,
    spread=60,
    text_px=12.0,
    contrast=6.0,
    saliency=0.5,
    face=0.4,
    total=0.8,
    passes=True,
):
    return {
        "file": _image(tmp_path / f"{name}.jpg", level, spread),
        "text": "12 SAMPLES RETURNED",
        "pass": passes,
        "frame_scores": {"eye_open": eyes, "expression": {"smile": smile, "mouth_open": False}},
        "compositor": {"skin_clipped_fraction": 0.0},
        "score": {
            "total": total,
            "metrics": {"text_px_168": text_px, "text_contrast_168": contrast, "saliency_share": saliency, "face_share": face},
        },
    }


@pytest.fixture
def strong(tmp_path):
    return _card(tmp_path, "strong")


@pytest.fixture
def weak(tmp_path):
    return _card(
        tmp_path, "weak", smile=0.0, eyes=0.7, level=40, spread=10, text_px=5.0, contrast=2.0, saliency=0.2, face=0.15, total=0.5
    )


def test_measure_gives_the_four_criteria(strong):
    values = measure(strong)
    assert set(values) == set(CRITERIA)
    assert all(value is not None and 0 <= value <= 1 for value in values.values())


def test_one_promise(strong, weak):
    title = "A walk along the coast"
    pool = ideas.rank(title, [ideas.Idea("When will the fog lift?", "FOG LIFTS", "object", "The fog lifts.", 1, (0, 4))])
    card = dict(strong, text="FOG LIFTS", take_t=2, gates={"one_subject": True})
    assert promise(card, title, pool)
    assert not promise(card, "The fog lifts", pool)
    assert not promise(dict(card, take_t=10), title, pool)
    assert not promise(dict(card, gates={"one_subject": False}), title, pool)
    assert promise(dict(card, text=""), title, pool)

    concept = {"claim": "The fog lifts", "scene": "a lighthouse emerging from mist"}
    card.update(title=title, staged={"concept": concept})
    assert promise(card, title, pool)
    assert not promise(dict(card, text="ICE MELTS"), title, pool)
    system, data = build_prompt(card, weak)
    assert "one promise" in " ".join(system.split())
    assert all(s in data for s in (title, card["text"], concept["scene"]))


def test_compare_decides_each_criterion(strong, weak):
    verdict = compare(strong, weak)
    assert verdict["winner"] == "A" and not verdict["close"]
    assert verdict["criteria"] == dict.fromkeys(CRITERIA, "A")
    assert compare(weak, strong)["winner"] == "B"


def test_a_close_pair_goes_to_the_feed_total_and_is_flagged(tmp_path):
    a = _card(tmp_path, "a", total=0.6)
    b = _card(tmp_path, "b", total=0.7)
    verdict = compare(a, b)
    assert verdict["close"] and verdict["winner"] == "B"
    record = judge([a, b], {"thumbnails": {"judge": {"provider": "none"}}})
    assert record["best"] == 1 and any("too close" in flag for flag in record["flags"])


def test_rules_pick_the_best_with_no_model(strong, weak, tmp_path):
    middle = _card(tmp_path, "middle", smile=0.4, text_px=9.0, saliency=0.35, total=0.65)
    calls = []
    record = judge([weak, middle, strong], {"thumbnails": {"judge": {"provider": "none"}}}, ask=lambda *a, **k: calls.append(a))
    assert calls == []
    assert record["schema"] == SCHEMA_ID and record["method"] == "rules"
    assert record["best"] == 2
    assert len(record["pairs"]) == 2  # king of the hill: n - 1 comparisons
    assert record["flags"] == []


def test_a_best_that_fails_its_gates_is_flagged(strong, weak):
    strong["pass"] = False
    weak["pass"] = False
    record = judge([weak, strong], {"thumbnails": {"judge": {"provider": "none"}}})
    assert record["best"] == 1
    assert any("fails its gates" in flag for flag in record["flags"])


def _reply(winner, **criteria):
    return {
        "schema": SCHEMA_ID,
        "winner": winner,
        "criteria": {name: criteria.get(name, winner) for name in CRITERIA},
        "reason": "clearer face",
    }


def test_the_model_verdict_is_used_when_valid(strong, weak):
    def ask(cfg, system, user, schema, check, **kwargs):
        assert schema is JUDGE_SCHEMA and kwargs["retries"] == 0
        reply = _reply("B")  # the model prefers the second of the pair
        assert check(reply) == []
        return TierAnswer(reply, "local", "ok", [{"tier": "local", "ok": True}], model="fake")

    record = judge([strong, weak], {"thumbnails": {"judge": {"provider": "auto"}}}, ask=ask)
    assert record["method"] == "local"
    assert record["best"] == 1
    assert record["pairs"][0]["model"]["tier"] == "local"
    assert record["pairs"][0]["rules"]["winner"] == "A"  # the rules' view is still recorded


def test_a_model_cannot_pick_a_failing_candidate(strong, weak):
    weak["pass"] = False
    assert judge_errors(_reply("B"), strong, weak)
    assert judge_errors({**_reply("A"), "extra": 1}, strong, weak)  # strict schema
    assert judge_errors({**_reply("A"), "winner": "C"}, strong, weak)

    def ask(cfg, system, user, schema, check, **kwargs):
        reply = _reply("B")
        return TierAnswer(reply if not check(reply) else None, None, "rejected", [{"tier": "local", "ok": False}])

    record = judge([strong, weak], {"thumbnails": {"judge": {"provider": "auto"}}}, ask=ask)
    assert record["best"] == 0 and record["method"] == "rules"
    assert "model" not in record["pairs"][0]


def test_frames_stay_local_unless_sent_on_purpose(strong, weak):
    seen = []

    def ask(cfg, system, user, schema, check, **kwargs):
        seen.append(user)
        return TierAnswer(None, None, "no tier", [])

    judge([strong, weak], {"thumbnails": {"judge": {"provider": "auto"}}}, ask=ask)
    assert seen and FRAMES_KEY not in seen[0]
    assert FRAMES_KEY not in build_prompt(strong, weak)[1]
    assert FRAMES_KEY in build_prompt(strong, weak, send_frames=True)[1]
    seen.clear()
    judge([strong, weak], {"thumbnails": {"judge": {"provider": "auto", "send_frames": True}}}, ask=ask)
    assert FRAMES_KEY in seen[0]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_stage_records_the_judged_best(ctx_factory, tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.engines.matte import MATTE
    from rushes.engines.matte import fake_engine as fake_matte
    from rushes.pipeline import load_stages, run_stage

    from .test_thumbs import _stage_ctx

    engine = fake_matte("disc", id="matte/fake-judge")
    MATTE.register(engine)
    try:
        ctx = _stage_ctx(ctx_factory, tmp_path, face=True, **{"matte.engine": "matte/fake-judge"})
        assert run_stage(ctx, load_stages()["thumbnails"])
    finally:
        MATTE._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    doc = json.loads(ctx.o("thumbnails.json").read_text())
    verdict = doc["judge"]
    items = doc["items"]
    assert verdict["schema"] == SCHEMA_ID and verdict["method"] == "rules"  # no model tier in tests
    assert len(verdict["pairs"]) == len(items) - 1
    assert [item["judged_best"] for item in items].count(True) == 1
    assert items[verdict["best"]]["judged_best"]
    assert read_artifact(ctx.o("thumbnails.json"), "thumbnails")


def test_flattened_profile_keys_are_read(strong, weak):
    calls = []
    judge([strong, weak], {"thumbnails.judge.provider": "none"}, ask=lambda *a, **k: calls.append(a))
    assert calls == []
