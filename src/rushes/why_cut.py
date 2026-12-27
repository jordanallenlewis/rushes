"""Why something is cut, in one plain sentence: the only place with these words (#1107).

``CUT`` has the sentence of every kind of cut, ``KEPT`` of every reason why a filler, a repeat or a false start stayed in
although the cut looks for them. The review pack puts the finished sentence on each of its entries (``says``), and Review, the
agent panel, History, ``rushes review``, the command line and the MCP answers print that and no words of their own. A step
that writes a new kind down needs its sentence here first.

A reason that an older version, a plugin or a person wrote down in words reads as it stands; one that this version words
differently now is found by its old words (``WAS``). A program's word that is not in the table is never shown.

Invariants:
- Every kind the code can write has a sentence. Test: tests/test_why_cut.py::test_every_kind_the_code_can_produce_has_a_sentence
- No sentence shows a program's word. Test: tests/test_why_cut.py::test_no_sentence_shows_a_program_word
- Every place says the same. Test: tests/test_why_cut.py::test_every_place_says_the_same_sentence
"""

from __future__ import annotations

import re
from collections.abc import Iterable

START = "Cut: "
STAYED = "Kept: "

# Strongest first: what a person decided, what the recording forces, what was said, what is left over.
CUT: dict[str, str] = {
    "edits.json": "you took it out",
    "hand": "you took it out",
    "words_gone": "you took all of its words out",
    "agent": "the agent took it out",
    "storyboard": "the approved storyboard leaves it out",
    "scan": "something private was found in it",
    "damaged": "the picture is damaged here",
    "cut_off": "the recording stops in the middle of it",
    "retake": "says it again later",
    "other_take": "another take of it was chosen",
    "false_start": "starts the sentence again",
    "broken_word": "breaks off in the middle of a word",
    "repeat": "says it twice",
    "fragment": "a sentence that is not finished",
    "editor": "talks about the recording, not to the viewer",
    "aside_to_editor": "talks about the recording, not to the viewer",
    "tangent": "leads away from the topic",
    "filler": "filler word",
    "opener": "a small word left alone in front of a cut",
    "leftover_end": "one word left over from the end of a sentence that is cut",
    "leftover_echo": "repeats the last word of a sentence that is cut",
    "leftover_try": "a first try of a sentence that is cut",
    "leftover_lean": "a small word left over from a sentence that is cut",
    "no_clean_cut": "there was no clean place to cut around it",
    "no_voice": "no voice can be heard here",
    "unclear": "somebody speaks here, but the words were not understood",
    "length": "keeps the video short",
    "not_chosen": "other moments had more to see or hear",
    "partly": "only a part of it is in the video",
    "loud_around": "something much louder than the voice happens here, but the words around it are left out",
    "loud_rest": "the rest of the loud moment",
    "loud_black": "the picture is black while the loud moment goes on",
    "empty": "a black or empty picture",
    "short": "over before anyone can see what it is",
    "unusable": "nothing in it can be used",
    "quiet": "quieter than this style keeps",
    # what the storyboard leaves out for the story
    "other_moment": "another moment of the same shot is in",
    "sequence": "left out of this sequence",
    "wanted_length": "left out for the length you chose",
    "asked_out": "you asked to leave this out",
    "clearer": "the video is clearer without it",
    "better_start": "the video starts better on the line after it",
    "better_end": "the ending is stronger one line earlier",
    "no_start": "there is no pause before it, so the video cannot start there",
    "no_end": "there is no pause after it, so the end would sound cut off",
    "pause": "nobody speaks here",
    "unknown": "no reason was written down",
}
MANY = {"filler": "filler words"}  # the same for more than one word

KEPT: dict[str, str] = {
    "veto": "you asked to keep it",
    "approved": "the approved storyboard plays it",
    "profile": "your style keeps words like this",
    "parallel_list": "it is a list, not a repeat",
    "tight": "there is no room for a clean cut beside the next word",
    "unaligned": "its exact place in the sound is not known, so a cut could clip a word",
    "min_trim": "it is too short to be worth a cut",
    "min_piece": "a cut would leave a piece too short to watch",
}

# What older versions wrote down in words -> the kind.
WAS: dict[str, str] = {
    "left over from a removed sentence: it is the end of that sentence, and alone between two cuts it sounds like a stutter": "leftover_end",
    "left over from a removed sentence: it repeats the end of that sentence, and alone between two cuts it sounds like a stutter": "leftover_echo",
    "left over from a removed sentence: it is a first try of that sentence, and alone between two cuts it sounds like a stutter": "leftover_try",
    "left over from a removed sentence: it says nothing without it, and alone between two cuts it sounds like a stutter": "leftover_lean",
    "not usable": "unusable",
    "false-start": "false_start",
    "breaks off": "fragment",
    "said again, better, right after": "retake",
    "talk about the recording itself": "editor",
    "no words in it": "filler",
}
_RANK = {code: n for n, code in enumerate(CUT)}
_KIND = {**{says: code for code, says in reversed(CUT.items())}, **WAS}
INTERNAL = re.compile(r"^not wholly inside|\w_|_\w|\w\.(?:json|toml|py)\b")


def kind(reason: str) -> str:
    """The kind of a reason as it was written down: its code, or the words of this or an older version."""
    reason = str(reason).strip()
    return reason if reason in CUT else _KIND.get(reason, reason)


def clause(reason: str, words: int = 1) -> str:
    """Why, without the start: "starts the sentence again". ``words``: how many are cut."""
    code = kind(reason)
    if code in CUT:
        return MANY.get(code, CUT[code]) if words > 1 else CUT[code]
    # words somebody wrote stand as they are; a word of the program that has no sentence is not shown
    plain = " " in code and not INTERNAL.search(code)
    return code.rstrip(" .") if plain else CUT["unknown"]


def cut(reasons: Iterable[str], words: int = 1) -> str:
    """The sentence of one cut, the strongest reason first: "Cut: starts the sentence again"."""
    codes = sorted(dict.fromkeys(kind(r) for r in reasons), key=lambda c: _RANK.get(c, len(_RANK)))
    if len(codes) > 1:
        codes = [c for c in codes if c != "unknown"]
    return START + "; ".join(dict.fromkeys(clause(c, words) for c in codes or ["unknown"]))


def kept(why: str | None) -> str:
    """The sentence of something the cut looked at and left in."""
    return STAYED + KEPT.get(str(why), CUT["unknown"])


def trim(t: dict) -> str:
    """The sentence of a filler, a repeat or a false start (an item of ``work/trims.json``), cut or left in. One that an
    older version wrote has no reason of its own: its kind says it."""
    if t.get("action") != "cut":
        return kept(t.get("why"))
    words = t.get("words")
    n = len(words if isinstance(words, list) else str(t.get("text") or "").split())
    return cut([t.get("why") or t.get("reason") or "unknown"], n)


def trim_kind(t: dict) -> str:
    """The kind to write down for a trim that is cut."""
    return "opener" if t.get("explanation") else "broken_word" if t.get("broken") else str(t["reason"])


def clock(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def line(entry: dict, offset: float = 0.0) -> str:
    """The sentence of an entry of the review pack for a text without links: why, and the words that stayed with the time
    they are said. ``offset``: what the finished video plays before the edit (``master_offset_s``)."""
    stays = entry.get("stays")
    more = f" (what stays: “{stays['text']}” at {clock(float(stays['out0']) + offset)})" if stays else ""
    return f"{entry['says']}{more}"
