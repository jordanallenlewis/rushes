"""A setting as one plain sentence with its number (rushes.style_say)."""

from __future__ import annotations

import re

import pytest

from rushes import style_say as S
from rushes.profiles import known_keys, load
from rushes.setkeys import SAFE_SET_KEYS


@pytest.fixture(scope="module")
def prof():  # noqa: ANN201
    return load("talking-head")


@pytest.mark.parametrize(
    ("key", "now", "was", "said"),
    [
        ("captions.size", 64 / 1080, 80 / 1080, "Captions 64 px high instead of 80"),
        ("captions.position", 0.7, 0.879, "Captions 324 px from the bottom edge instead of 131"),
        ("captions.lines", 1, 2, "Captions of one line instead of 2"),
        ("cut.max_pause", 0.4, 0.9, "Pauses of at most 0.4 s instead of 0.9"),
        ("moves.max_per_min", 4, 0, "At most 4 camera moves a minute instead of 8"),
        ("moves.style", "off", "subtle", "No camera moves instead of gentle camera moves"),
        ("sound.music", "none", "auto", "No music instead of music"),
        ("sound.music", "calm-piano", "auto", "Music: calm piano instead of music"),
        ("sound.music_under_db", 18.0, 12.0, "Music 18 dB under the voice instead of 12"),
        ("graphics.hold", 2.5, 4, "Cards stay for 2.5 s instead of 4"),
        ("captions.bold", True, False, "Bold captions instead of captions that are not bold"),
        ("bokeh.strength", 0.5, 0.8, "Background blur strength: 50 % instead of 80"),
        ("captions.halo_above", 140, 150, "Captions: halo above: 140 instead of 150"),
        ("transitions.cut", {"style": "none"}, {}, "At cuts: a straight cut instead of what suits the picture"),
        ("transitions.broll_in", {"style": "whip", "duration_s": 0.3}, {}, "Into extra clips: a 0.3 s whip instead of a 0.2 s dissolve"),
        ("transitions.bumper", {"style": "none"}, {}, "At the edges of the intro and outro: a straight cut instead of a 0.3 s dissolve"),
    ],
)  # fmt: skip
def test_one_sentence_with_its_number(prof, key, now, was, said) -> None:  # noqa: ANN001
    got = S.says(key, now, was, prof=prof)
    if key == "bokeh.strength":  # its label is the phrasebook's to choose
        assert got.endswith(": 50 % instead of 80") or got.endswith(": 0.5 instead of 0.8")
        return
    assert got == said


def test_presets_are_the_planners() -> None:
    from rushes.picture.moves import STYLES

    for key, per in S.PRESETS.items():
        assert per == {style: getattr(STYLES[style], key.partition(".")[2]) for style in per}, key


def test_the_sound_presets_are_the_planners() -> None:
    from rushes.audio import soundscape

    assert {k: v["cap"] for k, v in soundscape.SFX_STYLES.items() if k in S.SFX_PRESET} == S.SFX_PRESET


def test_pixels_are_those_of_the_video(prof) -> None:  # noqa: ANN001
    assert S.says("captions.size", 0.05, prof=prof, height=2160) == "Captions 108 px high"
    assert S.says("captions.size", 0.05) == "Captions 5 % high"


def test_two_values_never_read_the_same(prof) -> None:  # noqa: ANN001
    for key, a, b in (("captions.size", 0.0600, 0.0603), ("captions.position", 0.8700, 0.8703), ("bokeh.strength", 0.501, 0.504)):
        now, _, was = S.says(key, a, b, prof=prof).partition(" instead of ")
        assert was and was not in now, (key, now, was)


def test_every_choice_exists_and_every_enum_value_has_words() -> None:
    from rushes.schema import SPEC

    for key, words in S.CHOICES.items():
        sec, _, name = key.partition(".")
        kind, _text, extra = SPEC[sec][name]
        if "enum" in extra:
            assert set(words) == set(extra["enum"]), key
        elif kind == "boolean":
            assert set(words) == {True, False}, key
    assert set(S.NUMBERS) <= known_keys()
    assert {f"transitions.{k}" for k in S.JOINS} <= known_keys()


def test_no_sentence_shows_a_key(prof) -> None:  # noqa: ANN001
    for key in sorted(SAFE_SET_KEYS & known_keys()):
        got = S.says(key, prof.get(key), prof=prof)
        assert got and key not in got and not re.search(r"[a-z]_[a-z]|[{}\"]", got), (key, got)


def test_whole_numbers_keep_their_unit_and_one_is_one(prof) -> None:  # noqa: ANN001
    assert S.says("captions.size", 1, prof=prof) == "Captions 1080 px high"  # a whole number out of a JSON body
    for key in S.NUMBERS:
        assert not re.search(
            r"\b1 (sound |camera |extra )?(lines|letters|cuts|moves|effects|clips|shorts|thumbnails)\b", S.says(key, 1, prof=prof)
        ), key


def test_a_label_names_its_unit_in_brackets() -> None:
    from rushes.style_notes import label
    from rushes.style_rules import settable

    raw = {k: label(k) for k in load("base").values if settable(k)}
    assert not {k: v for k, v in raw.items() if re.search(r" (s|db|ms)$", v)}


def test_a_zero_that_is_no_limit_does_not_read_as_none(prof) -> None:  # noqa: ANN001
    assert S.says("broll.max_per_min", 0.0, 2.0, prof=prof) == "Extra clips as often as they fit instead of 2"
    assert S.says("broll.max_per_min", 2.0, 0.0, prof=prof) == "At most 2 extra clips a minute instead of no limit"
    stands = {"subtle": 4, "energetic": 8}.get(str(prof.get("sound.sfx")))
    assert stands is None or S.says("sound.sfx_max_per_min", 0, prof=prof) == f"At most {stands} sound effects a minute"
