"""Rules of the skills that a program can check are checks, and the list of them is true."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from rushes import skill_guides, skill_rules
from rushes.gatehelp import GATE_HELP


def _plain(text: str) -> str:
    return " ".join(text.split())


@pytest.mark.parametrize("rule", skill_rules.RULES, ids=lambda r: r.plain)
def test_each_rule_is_in_its_skill_and_has_its_check(rule):
    text = skill_guides.house() if rule.skill == skill_rules.HOUSE else skill_guides.short_form(rule.skill)[0]
    assert _plain(rule.says) in _plain(text)
    assert bool(rule.gate) != bool(rule.code)
    if rule.gate:
        assert rule.gate in GATE_HELP
        source = Path(skill_guides.__file__).with_name("stages") / "qa.py"
        assert f'"{rule.gate}"' in source.read_text(encoding="utf-8") + (source.parents[1] / "picture/moves.py").read_text(
            "utf-8"
        )
    else:
        module, name = rule.code.split(":")
        assert hasattr(importlib.import_module(module), name)
    file, test = rule.broken_by.split("::")
    assert callable(getattr(importlib.import_module(f"tests.{file}"), test))


def test_every_skill_of_a_job_has_a_checked_rule_or_a_reason():
    """Research that became a rule is held to it. These are advice on what to say, which no program can measure."""
    judged = {"hook-writing", "script-structure", "retention-editing", "motion-doctrine", "captions-overlay"}
    assigned = {name for names in skill_guides.JOBS.values() for name in names}
    assert assigned == judged | {r.skill for r in skill_rules.RULES} - {skill_rules.HOUSE}


def test_the_page_lists_them():
    assert Path("docs/reference/editing-rules.md").read_text(encoding="utf-8") == skill_rules.markdown()


@pytest.mark.parametrize(
    "ease",
    [
        "ease: 'bounce.out'",
        'ease: "elastic.out(1, 0.3)"',
        "ease: 'back.out(1.7)'",
        "ease: 'back'",
        "ease: Back.easeOut",
        "ease: Elastic.easeInOut.config(1, 0.3)",
        "ease: `back.out(1.7)`",
        "ease: 'easeOutBounce'",
    ],
)
def test_a_card_that_bounces_is_refused(tmp_path, ease):
    import shutil

    from rushes.templates import BUILTIN_DIR
    from rushes.templates.lint import lint_template

    card = tmp_path / "clean"
    shutil.copytree(BUILTIN_DIR / "stat-card" / "clean", card)
    page = card / "index.html"
    page.write_text(page.read_text(encoding="utf-8") + '<i class="back"></i>', encoding="utf-8")
    assert lint_template(card) == []  # a name is no ease
    page.write_text(page.read_text(encoding="utf-8") + f"<script>gsap.to('.a', {{x: 1, {ease}}})</script>", encoding="utf-8")
    assert any("bounce" in problem for problem in lint_template(card))
    page.write_text(
        page.read_text(encoding="utf-8") + "<style>.a{transition-timing-function:cubic-bezier(.34,1.56,.64,1)}</style>"
    )
    assert sum("bounce" in problem for problem in lint_template(card)) >= 1


def test_a_fourth_hashtag_is_left_out():
    from rushes.stages.package import describe

    text = describe("{lead}\n{hashtags}", "Bread.", [], {}, "", ["#a", "#b", "#c", "#d"])
    assert "#c" in text and "#d" not in text


def test_a_long_title_loses_to_a_short_one():
    from rushes.stages.package import score_title

    short, long = (
        "Why this loaf rose overnight in a cold kitchen",
        "Why this loaf rose overnight in a cold kitchen " + "and more " * 4,
    )
    assert 40 <= len(short) <= 70 < len(long) <= 100
    assert score_title(short, [], 100)[0] > score_title(long, [], 100)[0]


def test_the_checks_are_connected(ctx_factory, monkeypatch):
    """The three checks of how a video opens, ends and sounds are part of the final check, not only functions."""
    from rushes.stages import qa

    from .test_practice import STILL, _qa

    monkeypatch.setattr(qa, "gray_frames", lambda *_a: STILL)
    r = _qa(ctx_factory, first=0.2, master={"mix": "work/mix_sfx.wav"})
    r._arts["speech"] = r._arts["work/words_out.json"] = [[0.2, 0.4, "Hello"], [0.4, 0.6, "everyone."], [1.0, 1.4, "Goodbye."]]
    r._arts["work/sfx.json"] = {"mix": "work/mix_sfx.wav", "events": [{"t": t, "asset": "click"} for t in range(4)]}
    qa.practice_family(r)
    names = ("opens_on_content", "ends_on_thought", "effects_vary")
    assert [r.gates[n] for n in names] == [False] * 3 and set(names) <= r.warn_only


def test_a_sound_family_may_repeat_its_sound(ctx_factory, monkeypatch):
    """A family has one sound for each kind of moment and varies its repeats itself; its own check looks at them."""
    from rushes.stages import qa

    from .test_practice import STILL, _qa

    monkeypatch.setattr(qa, "gray_frames", lambda *_a: STILL)
    r = _qa(ctx_factory, first=0.2, master={"mix": "work/mix_sfx.wav"})
    events = [{"t": t, "asset": "soft-contact"} for t in range(6)]
    r._arts["work/sfx.json"] = {"mix": "work/mix_sfx.wav", "family": "soft", "events": events}
    qa.practice_family(r)
    assert "effects_vary" not in r.gates
