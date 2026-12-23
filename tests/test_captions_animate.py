"""captions.animate, captions.case and captions.show: how a burned-in caption enters, its letter case, and one word at
a time. The defaults leave the output byte-identical; the cue files always keep the words as spoken."""

import tomllib

import pysubs2
import pytest

from rushes import profiles as P
from rushes.stages.captions import build_subs, display_case, entrance, reading_rules

BRAND = {"accent_color": "#FFD400", "text_color": "#FFFFFF"}
CHUNKS = [[[0.0, 0.4, "Sparks"], [0.45, 0.9, "fly"], [0.95, 1.5, "here."]], [[2.0, 2.5, "Then"], [2.6, 3.2, "cool."]]]


def _cap(**kw) -> dict:
    base = tomllib.loads((P.BUILTIN / "base.toml").read_text())["captions"]
    return base | {"place": "off", "max_chars": 80, "lines": 1} | kw


def _ass(cap: dict) -> pysubs2.SSAFile:
    subs = build_subs(CHUNKS, {"captions": cap, "brand": BRAND}, 1920, 1080, rules=reading_rules(cap, 30.0))
    return pysubs2.SSAFile.from_string(subs.to_string("ass"))


def test_the_defaults_are_byte_identical_to_no_keys():
    plain = {k: v for k, v in _cap().items() if k not in ("animate", "case", "show")}
    assert _ass(_cap()).to_string("ass") == _ass(plain).to_string("ass")


@pytest.mark.parametrize("style", ["clean", "highlight"])
@pytest.mark.parametrize(
    ("anim", "tag"), [("pop", "\\fscx80"), ("bounce", "\\fscx112"), ("rise", "\\move("), ("fade", "\\fad(250,")]
)
def test_each_cue_enters_once_with_its_animation(style, anim, tag):
    events = _ass(_cap(style=style, animate=anim)).events
    entering = [e for e in events if tag in e.text]
    assert len(entering) == len(CHUNKS)  # once per cue: the active word's colour steps do not re-animate
    starts = [min(e.start for e in events), min(e.start for e in events if "Then" in e.text)]
    assert sorted(e.start for e in entering) == starts  # at each cue's first frame


def test_rise_settles_on_the_placed_baseline():
    cap = _cap(animate="rise")
    e = next(e for e in _ass(cap).events if "\\move(" in e.text)
    y = int(1080 * cap["position"])
    assert f",{y},0,180)" in e.text and "\\pos(" not in e.text


def test_upper_case_burns_in_but_the_cue_files_keep_the_words():
    chunks = display_case(CHUNKS, {"case": "upper"})
    assert [w[2] for w in chunks[0]] == ["SPARKS", "FLY", "HERE."]
    assert CHUNKS[0][0][2] == "Sparks"  # a copy: the SRT and VTT are written from the originals
    assert "SPARKS FLY HERE." in _ass(_cap(case="upper")).events[0].plaintext
    assert display_case(CHUNKS, {"case": "as_spoken"}) is CHUNKS


def test_show_word_puts_one_spoken_word_on_screen_at_a_time():
    events = _ass(_cap(show="word", animate="pop")).events
    texts = [e.text.split("}")[-1] for e in events]
    assert texts == ["Sparks", "fly", "here.", "Then", "cool."]
    assert all("\\fscx80" in e.text for e in events)  # every word pops in
    assert all(a.end <= b.start for a, b in zip(events, events[1:]))


def test_show_word_keeps_a_keyword_in_its_accent_colour():
    events = _ass(_cap(show="word", highlight="keywords", accent_words=["fly"])).events
    fly = next(e for e in events if e.text.endswith("fly"))
    assert "\\1c&H0000D4FF&" in fly.text


def test_entrance_without_an_animation_is_empty():
    assert entrance({"animate": "none"}, 960, 980, 54) == ("", 0)


def test_word_mode_keeps_words_on_the_same_frame():
    cap = _cap(show="word")
    chunks = [[[0, 0.01, "Do"], [0.01, 0.02, "not"], [0.02, 1, "go"]]]
    events = build_subs(chunks, {"captions": cap, "brand": BRAND}, 1920, 1080).events
    assert [e.plaintext for e in events] == ["Do", "not", "go"]
    assert all(e.start < e.end for e in events)
    assert all(a.end <= b.start for a, b in zip(events, events[1:]))


def test_word_mode_merges_when_only_one_frame_fits():
    chunks = [[[0, 0.01, "Do"], [0.01, 0.02, "not"], [0.02, 0.03, "go"]]]
    subs = build_subs(chunks, {"captions": _cap(show="word"), "brand": BRAND}, 1920, 1080, runtime=1 / 30)
    assert [e.plaintext for e in subs.events] == ["Do not go"]
