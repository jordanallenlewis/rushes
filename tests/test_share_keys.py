"""The three classes of profile keys (rushes.share, #824): every key is in exactly one, with a reason, and every shared
number has its own minimum and maximum."""

import re
import tomllib

import pytest

from rushes import profiles as P
from rushes import schema, share

LEAVES = dict(share.schema_leaves())


def test_every_schema_key_is_in_exactly_one_class_with_a_reason():
    unclassified = [k for k in LEAVES if share.rule_of(k) is None]
    assert not unclassified, f"add these to one class in rushes/share.py: {unclassified}"
    for key, rule in share.RULES.items():
        assert rule.cls in ("shared", "local", "never") and len(rule.why) > 10, key
        above = [key.rsplit(".", n)[0] for n in range(1, key.count(".") + 1)]
        assert not any(a in share.RULES for a in above), f"{key} is classified twice: by itself and by a key above it"
        assert any(leaf == key or leaf.startswith(key + ".") for leaf in LEAVES), f"{key} is not a profile key"


def test_every_section_and_key_of_the_schema_is_covered():
    """The same from schema.SPEC itself, not from this module's own walk of the JSON schema."""
    for sec, keys in schema.SPEC.items():
        for key in keys:
            full = f"{sec}.{key}"
            assert share.rule_of(full) or any(k.startswith(full + ".") for k in share.RULES), full
    for key in schema.TOP:
        assert share.rule_of(key), key


def test_a_new_key_without_a_class_is_found(monkeypatch):
    monkeypatch.setitem(schema.SPEC["cut"], "brand_new", ("number", "A new setting.", {"minimum": 0}))
    assert [k for k, _n in share.schema_leaves() if share.rule_of(k) is None] == ["cut.brand_new"]


def test_a_key_cannot_be_put_in_two_classes():
    with pytest.raises(ValueError, match="cut.engine"):
        share._classify("never", "cut", "a second class for the same key", "engine")


def _numbers(node: dict) -> list[dict]:
    """The parts of a schema node that take a free number (a fixed list of numbers is a choice)."""
    if "enum" in node or "const" in node:
        return []
    kinds = node.get("type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    found = [node] if {"number", "integer"} & set(kinds) else []
    return found + [n for sub in [node.get("items"), *node.get("anyOf", [])] if sub for n in _numbers(sub)]


def test_every_shared_number_has_its_own_limits_inside_the_schemas():
    checked = 0
    for key, node in LEAVES.items():
        rule = share.rule_of(key)
        if rule.cls != "shared" or not (parts := _numbers(node)):
            continue
        checked += 1
        assert rule.lo is not None and rule.hi is not None and rule.lo < rule.hi, f"{key} needs a minimum and a maximum"
        for part in parts:
            assert rule.lo >= part.get("minimum", rule.lo) and rule.hi <= part.get("maximum", rule.hi), key
    assert checked > 120


def test_shared_text_is_a_fixed_choice_a_colour_or_has_its_own_check():
    colours = {"^#[0-9a-fA-F]{6}$", "^(#[0-9A-Fa-f]{6})?$", "^(auto|#[0-9a-fA-F]{6})$", "^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$"}
    for key, node in LEAVES.items():
        rule = share.rule_of(key)
        parts = [node, node.get("items") or {}, *node.get("anyOf", [])]
        for part in parts:
            kinds = part.get("type")
            if rule.cls != "shared" or "string" not in (kinds if isinstance(kinds, list) else [kinds]) or "enum" in part:
                continue
            assert rule.check or part.get("pattern") in colours | {"^platform$"}, f"{key} takes free text without a check"


def test_nothing_that_runs_connects_or_names_a_file_is_shared():
    for key, node in LEAVES.items():
        rule = share.rule_of(key)
        if any(k.startswith("x-rushes-") for k in node) or key.endswith("_env"):
            assert rule.cls != "shared", key
        if rule.cls == "shared":
            words = re.findall(r"[a-z]+", str(node.get("description", "")).lower())
            assert not node.get("description", "").startswith(("Path", "Glob", "Folder")), key
            assert "regexes" not in words, key


@pytest.mark.parametrize(
    ("key", "cls"),
    [
        ("cut.max_pause", "shared"), ("cut.fillers", "shared"), ("cut.false_starts", "shared"), ("moves.flow", "shared"),
        ("captions.keyword_colour", "shared"), ("thumbnails.style", "shared"), ("shorts.enabled", "shared"),
        ("brand_values.font", "shared"), ("graphics.lower_third.template", "shared"), ("style.targets.*.value", "shared"),
        ("cut.selector", "local"), ("cut.target_s", "local"), ("cut.filler_words", "local"), ("retakes.editor_phrases", "local"),
        ("picture.lut", "local"), ("skin.device", "local"), ("audio.eq", "local"), ("sound.sfx_source", "local"),
        ("graphics.lower_third.title", "local"), ("render.intro", "local"), ("qa.max_pause", "local"), ("package.tags", "local"),
        ("retakes.llm", "never"), ("plan.llm", "never"), ("package.llm", "never"), ("cards.sources", "never"),
        ("picture.plugins", "never"), ("audio.music_generate", "never"), ("scan.enabled", "never"), ("plugins.allow", "never"),
        ("brand_values.links", "never"), ("locks", "never"), ("llm.api_key_env", "never"), ("publish.privacy", "never"),
    ],
)  # fmt: skip
def test_the_classes_of_the_design(key, cls):
    assert share.rule_of(key).cls == cls


def test_built_in_values_are_inside_the_limits():
    """Otherwise "keep it as it was made" could hold a value the file may not."""
    for f in sorted(P.BUILTIN.glob("*.toml")):
        sifted = share._sift(P.load(f"builtin:{f.stem}").tree())
        assert [str(p) for p in sifted.problems] == [], f.stem


def test_a_shared_style_cannot_switch_off_a_check():
    for section in ("scan", "qa", "review", "lint", "stages"):
        assert all(share.rule_of(f"{section}.{k}").cls != "shared" for k in schema.SPEC[section])


def test_a_style_can_only_make_the_picture_checks_stricter():
    """The two broll keys that are also gate limits: their own limits start at the built-in value."""
    base = tomllib.loads((P.BUILTIN / "base.toml").read_text())["broll"]
    assert share.rule_of("broll.max_static_s").hi == base["max_static_s"]
    assert share.rule_of("broll.focus_min_phone_px").lo == base["focus_min_phone_px"]
    assert share.rule_of("broll.static_motion").lo == base["static_motion"]
