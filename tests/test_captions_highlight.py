"""#410: captions.highlight = spoken | keywords | both. The active word changes on its onset frame (through the ASS
centisecond round trip), holds through a pause, never makes a zero-length event; ``both`` adds the keyword marks in a
second colour without reflowing the line; ``auto`` keeps every existing profile's output byte-identical."""

import math
import re
import tomllib
from fractions import Fraction

import pysubs2
import pytest

from rushes import profiles as P
from rushes.stages.captions import build_subs, highlight_mode, keyword_tint, reading_rules

BRAND = {"accent_color": "#FFD400", "text_color": "#FFFFFF"}
ACTIVE = "&H0000D4FF&"  # #FFD400 in ASS (BGR)


def _cap(**kw) -> dict:
    base = tomllib.loads((P.BUILTIN / "base.toml").read_text())["captions"]
    return base | {"place": "off", "max_chars": 80, "lines": 1} | kw


def _ass(chunks, cap: dict, fps: float = 30.0, brand: dict | None = None) -> pysubs2.SSAFile:
    subs = build_subs(chunks, {"captions": cap, "brand": BRAND if brand is None else brand}, 1920, 1080,
                      rules=reading_rules(cap, fps))  # fmt: skip
    return pysubs2.SSAFile.from_string(subs.to_string("ass"))  # what libass reads: centisecond times


def _shown_frame(ms: int, fps: float) -> int:
    """The first output frame an event starting at ``ms`` shows on: ffmpeg's ass filter renders frame j at
    floor(j * 1000 / fps) ms and shows an event while start <= t."""
    rate = Fraction(fps).limit_denominator(1001000)
    j = max(0, math.ceil(Fraction(ms) * rate / 1000) - 1)
    while math.floor(Fraction(j * 1000) / rate) < ms:
        j += 1
    return j


def _active(ev: pysubs2.SSAEvent) -> str | None:
    m = re.search(r"\{\\1c" + re.escape(ACTIVE) + r"\}([^{]+)", ev.text)
    return m.group(1) if m else None


def _said(spec: list[tuple[float, str]]) -> list[list]:
    return [[t, t + 0.25, w] for t, w in spec]


@pytest.mark.parametrize("fps", [24000 / 1001, 30000 / 1001, 30.0, 60.0])
def test_active_word_starts_on_its_onset_frame(fps):
    words = _said([(0.0, "one"), (0.517, "two"), (1.049, "three"), (1.734, "four"), (2.2683, "five"), (3.0101, "six")])
    subs = _ass([words], _cap(highlight="spoken"), fps)
    by_word = {_active(ev): ev for ev in subs}
    for t, _t1, w in words[1:]:  # the first word starts with the cue (lead-in rules), the rest on their onsets
        assert abs(_shown_frame(by_word[w].start, fps) - round(t * fps)) <= 1, (fps, w)
        assert _shown_frame(by_word[w].start, fps) == round(t * fps), (fps, w)  # exact, through the cs rounding


def test_last_word_holds_through_a_pause_without_flicker():
    words = _said([(0.0, "before"), (0.4, "the"), (2.6, "pause")])
    subs = _ass([words], _cap(highlight="spoken"))
    evs = [ev for ev in subs if ev.layer == 1]
    assert [_active(ev) for ev in evs] == ["before", "the", "pause"]
    assert all(a.end == b.start for a, b in zip(evs, evs[1:]))  # back to back: never a frame with no active word
    assert evs[1].end - evs[1].start > 2000  # "the" stays lit through the 2 s pause
    assert evs[-1].end > evs[-1].start


def test_words_inside_one_frame_make_no_zero_length_events():
    words = [[0.0, 0.2, "a"], [0.5, 0.505, "b"], [0.505, 0.51, "c"], [0.511, 0.9, "d"]]
    for fps in (30000 / 1001, 60.0):
        evs = [ev for ev in _ass([words], _cap(highlight="spoken"), fps) if ev.layer == 1]
        assert evs and all(ev.end > ev.start for ev in evs)
        assert all(a.end == b.start for a, b in zip(evs, evs[1:]))


def test_both_marks_keywords_in_a_second_colour_and_the_active_word_wins():
    words = _said([(0.0, "Sea"), (0.5, "level"), (1.0, "rose"), (1.5, "fast.")])
    cap = _cap(highlight="both", accent_words=["sea level"])
    evs = [ev for ev in _ass([words], cap) if ev.layer == 1]
    tint = keyword_tint("#FFD400").lstrip("#")
    kw = f"&H00{tint[4:6]}{tint[2:4]}{tint[0:2]}&"
    assert kw != ACTIVE and [_active(ev) for ev in evs] == ["Sea", "level", "rose", "fast."]
    assert f"{{\\1c{kw}}}level" in evs[0].text and f"{{\\1c{kw}}}Sea" in evs[1].text  # the other keyword: tint
    assert f"{{\\1c{kw}}}Sea" in evs[2].text and f"{{\\1c{kw}}}level" in evs[2].text
    assert "rose" not in re.findall(r"\}([^{ ]+)", evs[3].text.split("rose")[0])  # plain word stays plain
    for ev in evs:  # colour only: no weight or scale change, so the centred line never reflows
        assert not re.search(r"\\(b|fscx|fscy|fs)\d", ev.text)
    own = [ev for ev in _ass([words], cap | {"keyword_colour": "#00FF00"}) if ev.layer == 1]
    assert "{\\1c&H0000FF00&}level" in own[0].text


def test_keyword_tint_is_light_and_unlike_the_accent():
    for acc in ("#FFD34D", "#FFD400", "#5965F2", "#FFFFFF"):
        t = keyword_tint(acc)
        assert t != acc.upper() and re.fullmatch(r"#[0-9A-F]{6}", t)
        assert sum(int(t[i : i + 2], 16) for i in (1, 3, 5)) / 3 > 140  # reads on the dark outline


@pytest.mark.parametrize(("style", "mode"), [("highlight", "spoken"), ("clean", "keywords")])
def test_style_maps_onto_highlight_and_auto_is_byte_identical(style, mode):
    words = _said([(0.0, "about"), (0.5, "10"), (1.0, "degrees")])
    old = {k: v for k, v in _cap(style=style, accent_numbers=True).items() if k not in ("highlight", "keyword_colour")}
    assert highlight_mode(old) == mode and highlight_mode(old | {"highlight": "auto"}) == mode
    legacy = build_subs([words], {"captions": old, "brand": BRAND}, 1920, 1080).to_string("ass")
    auto = build_subs([words], {"captions": _cap(style=style, accent_numbers=True), "brand": BRAND}, 1920, 1080)
    assert auto.to_string("ass") == legacy  # the defaults (highlight = auto) change nothing
    other = "clean" if style == "highlight" else "highlight"
    explicit = build_subs([words], {"captions": old | {"style": other, "highlight": mode}, "brand": BRAND}, 1920, 1080)
    assert explicit.to_string("ass") == legacy  # an explicit highlight wins over the style
    assert highlight_mode(old | {"highlight": "both"}) == "both"


def test_a_short_obeys_an_explicit_highlight():
    from rushes.stages.shorts import short_highlight

    class Ctx:
        def __init__(self, h):
            self.h = h

        def p(self, key, default=None):
            return self.h if key == "captions.highlight" else default

    every = ("auto", "keywords", "spoken", "both", "none")
    assert [short_highlight(Ctx(h)) for h in every] == list(every)
    words = _said([(0.0, "about"), (0.5, "10"), (1.0, "degrees")])
    # the Short's own settings: the vertical style, with the profile's choice of what to emphasise
    lines = {h: [ev.text for ev in _ass([words], _cap(style="highlight", highlight=h, accent_numbers=True))] for h in every}
    assert len(lines["auto"]) == len(lines["spoken"]) == 3  # word by word, as before
    assert len(lines["keywords"]) == 1 and ACTIVE in lines["keywords"][0]  # one still line, only the number coloured
    assert len(lines["none"]) == 1 and "\\1c" not in lines["none"][0]
