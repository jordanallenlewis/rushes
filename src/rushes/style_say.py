"""A setting as one plain sentence with its number: "Captions 64 px high instead of 80".

What a person is asked, or reads in the list of their rules, is a sentence and never a key with two values in quotes.
``says`` makes it from the key, the new value and the value it replaces. Shares of the frame become pixels of a video
at the size the style makes, seconds and decibels carry their unit, on and off become what is seen or heard. A key without a sentence of its
own is named by its label (``style_notes.label``).

Invariants:

- The number a person set is in the sentence, and two different values never read the same. Test: tests/test_style_say.py::test_two_values_never_read_the_same
- Every key that a correction or a note can change has words, never its key. Test: tests/test_style_say.py::test_no_sentence_shows_a_key
"""

from __future__ import annotations

import re
from typing import Any

from .join_style import CUT_S, FALLBACK, cut_join, join_s

SECONDS = ("strip_duration", "max_pause", "key_pause", "loud_max_s", "min_piece", "hold", "lead_in", "tail", "pre_roll",
           "post_roll", "key_post", "min_gap")  # fmt: skip
# 0 means "as moves.style has it" (schema text): what that is, per style. Test: tests/test_style_say.py::test_presets_are_the_planners
PRESETS = {
    "moves.max_per_min": {"subtle": 8, "energetic": 10},
    "moves.min_gap_s": {"subtle": 6, "energetic": 4},
    "moves.min_salience": {"subtle": 0.5, "energetic": 0.4},
    "moves.idle_s": {"subtle": 8, "energetic": 6},
}
MOVES_PRESET = PRESETS["moves.max_per_min"]
SFX_PRESET = {"subtle": 4, "energetic": 8}  # rushes.schema: what sound.sfx_max_per_min = 0 stands for, by sound.sfx
NO_LIMIT = {"broll.max_per_min": "Extra clips as often as they fit"}  # a 0 that is no limit at all


def preset(key: str, v: Any, prof: Any) -> Any:
    """What a 0 stands for in this style, or None when the value says it itself."""
    if v != 0 or isinstance(v, bool) or prof is None:
        return None
    if key == "sound.sfx_max_per_min":
        return SFX_PRESET.get(str(prof.get("sound.sfx")))
    if key not in PRESETS:
        return None
    return PRESETS[key].get(str(prof.get("moves.style")))


JOINS = {
    "cut": "At cuts", "chapter": "At the start of a chapter", "broll_in": "Into extra clips", "broll_out": "Out of extra clips",
    "layout": "Between you and your screen", "bumper": "At the edges of the intro and outro",
}  # fmt: skip
JOIN_WORDS = {
    "dissolve": "dissolve",
    "dip": "dip to black",
    "whip": "whip",
    "zoom": "zoom",
    "slide": "slide",
    "material": "matched blend",
}
# key -> the sentence around the number
NUMBERS = {
    "captions.size": "Captions {} high",
    "captions.position": "Captions {} from the bottom edge",
    "captions.lines": "Captions of at most {} lines",
    "captions.max_chars": "At most {} letters in a caption line",
    "cut.max_pause": "Pauses of at most {}",
    "cut.key_pause": "A pause of {} before an important sentence",
    "cut.min_piece": "No piece shorter than {}",
    "cut.max_cuts_per_min": "At most {} cuts a minute",
    "cut.lead_in": "{} before the first word",
    "cut.tail": "{} after the last word",
    "moves.max_per_min": "At most {} camera moves a minute",
    "moves.min_gap_s": "At least {} between two camera moves",
    "sound.music_under_db": "Music {} under the voice",
    "sound.sfx_max_per_min": "At most {} sound effects a minute",
    "broll.max_per_min": "At most {} extra clips a minute",
    "broll.transition_s": "Extra clips fade in and out over {}",
    "graphics.hold": "Cards stay for {}",
    "graphics.min_gap": "At least {} between two cards",
    "plan.chapter_every": "A chapter about every {}",
    "audio.target_lufs": "The voice at {}",
    "shorts.count": "{} shorts from each video",
    "thumbnails.count": "{} thumbnails for each video",
}
# key -> what each value means
CHOICES: dict[str, dict[Any, str]] = {
    "captions.bold": {True: "Bold captions", False: "Captions that are not bold"},
    "captions.mode": {"off": "No captions", "running": "Captions all the way through", "emphasis": "Captions only where you stress something"},
    "captions.style": {"clean": "Plain captions", "highlight": "Captions with coloured words"},
    "captions.highlight": {
        "none": "No coloured words in the captions", "spoken": "The word being said is coloured", "keywords": "Key words are coloured",
        "both": "The word being said and the key words are coloured", "auto": "Coloured words as the caption style has them",
    },
    "cut.fillers": {"remove": "Filler sounds are cut", "keep": "Filler sounds stay in"},
    "cut.repeats": {"remove": "Repeated words are cut", "keep": "Repeated words stay in"},
    "cut.false_starts": {"remove": "False starts are cut", "keep": "False starts stay in"},
    "moves.style": {"off": "No camera moves", "subtle": "Gentle camera moves", "energetic": "Lively camera moves"},
    "moves.flow": {True: "The camera keeps moving slowly", False: "The camera stays still between its moves"},
    "moves.cover_screen_cuts": {True: "Cuts on your screen are blended", False: "Cuts on your screen are straight"},
    "sound.music": {"auto": "Music", "none": "No music"},
    "sound.ambience": {
        "auto": "Room sound under the voice", "none": "No room sound", "roomtone": "The sound of your own room under the voice",
        "pack": "Room sound from the sound pack",
    },
    "sound.sfx": {"off": "No sound effects", "subtle": "Quiet sound effects", "energetic": "Strong sound effects"},
    "broll.enabled": {True: "Extra clips over the voice", False: "No extra clips over the voice"},
    "graphics.enabled": {True: "Cards on the picture", False: "No cards on the picture"},
    "graphics.chapter_cards": {True: "A card at the start of each chapter", False: "No card at the start of a chapter"},
    "graphics.link_cards": {True: "A card when you name a link", False: "No card when you name a link"},
    "graphics.subscribe": {True: "A subscribe animation", False: "No subscribe animation"},
    "camoverlay.enabled": {True: "Your camera in a corner of the screen", False: "No camera over the screen"},
    "layout.enabled": {True: "Changes between you and your screen", False: "No changes between you and your screen"},
    "plan.chapters": {True: "Chapters", False: "No chapters"},
    "retakes.enabled": {True: "Repeated takes are left out", False: "Repeated takes stay in"},
    "bokeh.enabled": {True: "A blurred background", False: "The background as filmed"},
    "skin.enabled": {True: "Evened skin", False: "Skin as filmed"},
    "transitions.style": {"dissolve": "Extra clips fade in", "cut": "Extra clips cut in", "material": "Extra clips blend in by shape"},
}  # fmt: skip


def _bound(key: str) -> float | None:
    from .feedback import _bounds  # noqa: PLC0415

    return _bounds(key)[1]


def _whole(key: str) -> bool:
    from .schema import SPEC  # noqa: PLC0415

    sec, _, name = key.partition(".")
    kind = (SPEC.get(sec, {}).get(name) or (None,))[0]
    return kind == "integer"


_ONE = re.compile(r"\b1 (line|letter|cut|camera move|sound effect|extra clip|short|thumbnail)s\b")


def value(key: str, v: Any, *, height: int | None = None, exact: bool = False) -> str:
    """A value with its unit: on / off, pixels of a ``height`` px high video (else a percentage), seconds, decibels."""
    from .style_notes import label  # noqa: PLC0415

    if isinstance(v, bool):
        return "on" if v else "off"
    if isinstance(v, (list, tuple)):
        return ", ".join(str(x) for x in v) or "none"
    if isinstance(v, dict):
        return ", ".join(f"{str(k).replace('_', ' ')} {x}" for k, x in v.items()) or "not set"
    if not isinstance(v, (int, float)):
        return str(v).replace("_", " ").replace("-", " ") if v not in (None, "") else "not set"
    if height and key in ("captions.size", "captions.position"):
        px = (float(v) if key == "captions.size" else 1 - float(v)) * height
        return f"{round(px, 1 if exact else None):g} px"
    name, top = key.rpartition(".")[2], _bound(key)
    if key in ("moves.max_per_min", "sound.sfx_max_per_min") and v == 0:
        return "as the style sets it"
    text = f"{round(float(v), 3):g}"
    if name.endswith("_db") or "(dB)" in label(key):
        return f"{text} dB"
    if name.endswith("_ms"):
        return f"{text} ms"
    if name.endswith("_s") or name in SECONDS or key == "plan.chapter_every":
        return f"{text} s"
    if name == "target_lufs":
        return f"{text} LUFS"
    if name == "true_peak":
        return f"{text} dB"
    if name == "size" or (not _whole(key) and top is not None and 0 < top <= 1.5 and v >= 0):
        share = float(v) * 100
        return f"{round(share, 0 if share >= 10 and not exact else 1):g} %"
    return text


def name(key: str) -> str:
    """The key in plain words, without a unit the value already says."""
    from .style_notes import label  # noqa: PLC0415

    text = label(key)
    for unit in (" (s)", " (dB)", " (share of the frame)"):
        text = text.removesuffix(unit)
    return text


def join_words(key: str, v: Any, prof: Any = None) -> str:
    """How one kind of transition looks: "a straight cut", "a 0.3 s dissolve"."""
    kind, given = key.partition(".")[2], v if isinstance(v, dict) else {}
    look = lambda k, d=None: given if k == key else (prof.get(k, d) if prof is not None else d)  # noqa: E731
    style, secs = given.get("style"), given.get("duration_s")
    if kind in ("cut", "chapter"):
        if (said := cut_join(look, kind)) is None:
            return "what suits the picture"
        style, secs = said
    else:
        style = style or (str(look("transitions.style", "dissolve")) if kind.startswith("broll") else "dissolve")
        secs = join_s(look, kind) if kind in FALLBACK else secs or CUT_S
    if style in ("none", "cut") or not secs:
        return "a straight cut"
    return f"a {round(float(secs), 2):g} s {JOIN_WORDS.get(style, style)}"


def _phrase(key: str, v: Any, prof: Any, height: int | None, exact: bool) -> tuple[str, str]:
    """``(what comes before, the value)`` of a setting: together they say it whole."""
    if key.startswith("transitions.") and key != "transitions.style" and key.partition(".")[2] in JOINS:
        return f"{JOINS[key.partition('.')[2]]}: ", join_words(key, v, prof)
    choice = CHOICES.get(key, {}).get(v) if isinstance(v, (str, bool)) else None
    if choice:
        return "", choice
    if (stands := preset(key, v, prof)) is not None:
        v = stands
    if key in NO_LIMIT and v == 0:
        return "", "no limit"
    if key == "captions.position" and not height and isinstance(v, (int, float)):
        v = 1 - float(v)  # the sentence counts from the bottom edge
    return "", value(key, v, height=height, exact=exact)


_UNITS = (" px", " s", " dB", " ms", " %", " LUFS")


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:] if text[1:2] != text[1:2].upper() or text[1:2] == " " else text


def lines(prof: Any) -> int | None:
    """The height of the videos of a style, in pixels: one number for a rule wherever it is read, also when one
    recording is smaller than the style's video."""
    given = prof.get("render.height") if prof is not None else None
    return int(given) if isinstance(given, (int, float)) and given > 0 else None


def says(key: str, now: Any, was: Any = None, *, prof: Any = None, height: int | None = None) -> str:
    """One sentence: what the setting does with ``now``, and instead of what when ``was`` is given. ``height``: of the
    video in pixels (else the profile's, else shares of the frame)."""
    height = height or lines(prof)
    exact = False
    lead, text = _phrase(key, now, prof, height, exact)
    old = _phrase(key, was, prof, height, exact)[1] if was is not None else None
    if old == text and now != was:
        text, old = _phrase(key, now, prof, height, True)[1], _phrase(key, was, prof, height, True)[1]
    chosen = isinstance(now, (str, bool)) and now in CHOICES.get(key, {})
    around = NUMBERS.get(key)
    if lead:
        whole = lead + text
    elif chosen:
        whole = text
    elif around and isinstance(now, (int, float)) and not isinstance(now, bool):
        whole = _ONE.sub(r"1 \1", around.format(text))
        if key == "captions.lines" and now == 1:
            whole = "Captions of one line"
        if key == "shorts.count" and now == 0:
            whole = "No shorts"
        if now == 0 and key in NO_LIMIT:
            whole = NO_LIMIT[key]
        elif text == "as the style sets it":
            whole = f"{name(key)}: {text}"
    else:
        whole = f"{name(key)}: {text}"
    if old is not None and old != text:
        for unit in _UNITS:  # the first number said it
            if text.endswith(unit) and old.endswith(unit):
                old = old.removesuffix(unit)
        worded = isinstance(was, (str, bool)) and was in CHOICES.get(key, {})
        whole += f" instead of {_lower(old) if worded else old}"
    return whole[:1].upper() + whole[1:]
