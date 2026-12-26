"""captions: output-time words -> readable caption chunks -> styled ASS (burn-in via libass) + SRT/VTT tracks.

Chunking rules (deterministic): phrases split at punctuation and natural pauses (> ``pause_split``, 0.5 s); at most
max_chars per line before forced merges; a chunk avoids ending on a function word (it moves to the next chunk); tiny or function-word-only chunks
join a neighbour.

Reading rules (``Reading``, after chunking): a cue lasts at least ``min_duration`` (0.5 s) and at most
``max_duration`` (7 s); consecutive cues are at least ``min_gap_frames`` (0) frames apart, and smaller gaps (under
``Reading.chain_s``) close to exactly that (chained cues, no fade between them); reading speed is at most ``max_cps``
(28). A chunk too long is split; a chunk whose window cannot hold its minimum or its characters at the limit merges with
a neighbour when the result still fits; the rest extends into the gap. A cue that still reads faster than the limit is
the speech itself outrunning it: it keeps its words and is flagged ``fast`` (``late`` when a neighbour's minimum pushed
its start), never hidden.

The take's edits.json ``captions`` overrides (``{t, text?, hide?}``, `apply_overrides`) then change or hide single cues.

Invariants:
- Spoken highlights can advance only within a pause in the same piece. Test: tests/test_captions_edited_words.py::test_highlight_follows_voice_after_pause_only
- One-line cues stay on one row across highlight changes. Test: tests/test_modern_captions.py::test_one_line
- Preserve words with tied frame starts. Test: tests/test_captions_animate.py::test_word_mode_keeps_words_on_the_same_frame
- Keep repeated words on opposite sides of an edit cut. Test: tests/test_captions_edited_words.py::test_clean_verbatim_keeps_repeat_across_an_edit_cut
- Before cleanup or overrides, captions contain each kept word once in order. Test: tests/test_captions_edited_words.py::test_captions_show_only_the_edited_words_in_order
"""

from __future__ import annotations

import colorsys
import functools
import json
import math
import re
import subprocess
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pysubs2

from .. import caption_scrim as scrim_mod
from .. import edges
from .. import overlays as overlays_mod
from .. import trims as trims_mod
from ..artifacts import read_artifact, schema_id, write_artifact
from ..cache import read_text_shared
from ..caption_band import band_for, emphasis_cfg, resolve, vertical_limit
from ..caption_colour import DRAWN_WIDTH, drawn_part, oklab, rgb_of
from ..captions_place import BOX_PAD, HALO_BLUR, HALO_OUTLINE, cue_box, intersection, place_cues, text_measurer
from ..contract import RushesError
from ..fonts import BOLD, REGULAR
from ..lint import MAX_CPS, MIN_FLASH_S
from ..lint import captions as lint_captions
from ..phrases import is_function
from ..pipeline import Ctx, stage
from ..render.camera import moved_box
from ..render.moves_io import load_segments, moves_input
from ..storyboard import follow, pins
from ..timeline import (
    Piece,
    from_dicts,
    master_offset_s,
    output_fps,
    runs,
    screen_indices,
    to_take,
    video_offset_s,
    words_in_pieces,
)
from ..util import log
from ..vocab import correct, names_in, unique
from .broll import broll_input, load_spans
from .layout import layout_input
from .layout import load as load_layout
from .transcribe import NAME_KEYS, listed_names, names_key, run_names

STOP = set(
    "and the of to my i a an in on at for with but or so that this is was it as from by be are like your our their his her".split()
)
# Words a cue must not end on (prepositions, articles, conjunctions, auxiliaries, pronoun subjects, "to"): the viewer
# reads on to the next cue for the sense. ``STOP`` stays the shorter emphasis list.
DANGLING = frozenset(
    STOP
    | set(
        "about above across after against along among around because before behind below between beyond during except "
        "into near onto over per since than through toward towards under until upon via within without "
        "if when while where which who whom whose what how though although unless whether nor yet "
        "am were been being do does did have has had having can could will would shall should may might must "
        "not he she we you they".split()
    )
)
# Verb particles: a cue never starts on one after an unpunctuated break ("finding | out").
PARTICLES = frozenset("out up off down over away along apart aside around through".split())
EMPHASIS_ACCENT = "#FFD34D"

EMPHASIS_UNITS = {
    "%",
    "percent",
    "percentage",
    "dollar",
    "dollars",
    "second",
    "seconds",
    "minute",
    "minutes",
    "hour",
    "hours",
    "day",
    "days",
    "week",
    "weeks",
    "month",
    "months",
    "year",
    "years",
    "pixel",
    "pixels",
    "frame",
    "frames",
    "times",
    "x",
}
NUMBER_WORDS = set(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion half quarter".split()
)
SUPERLATIVE_WORDS = {
    "best",
    "biggest",
    "fastest",
    "first",
    "greatest",
    "highest",
    "largest",
    "latest",
    "least",
    "lowest",
    "most",
    "newest",
    "only",
    "smallest",
    "strongest",
    "worst",
}
OPINION_PHRASES = (
    ("the", "problem", "is"),
    ("in", "my", "opinion"),
    ("i", "think"),
    ("i", "believe"),
    ("i", "feel"),
    ("i", "love"),
    ("i", "hate"),
)

EMPHASIS_247 = re.compile(r"^24\s*(?:/|\s*-\s*|\s+)\s*7$", re.I)
EMPHASIS_WORD = re.compile(r"^[A-Za-z][A-Za-z']+$")


def _clean_emphasis_token(text: str) -> str:
    """Card text has no recogniser punctuation hanging off either end; punctuation inside a quantity stays."""
    return re.sub(r"^[^\w$£€]+|[^\w%/xX$£€]+$", "", str(text).strip())


def normalise_emphasis_words(words: Sequence[Sequence]) -> list[list]:
    """Canonical words for emphasis selection, retaining each canonical word's source-word span in columns 3/4.

    ASR variants of ``24/7`` become one timed quantity. Other quantities are left alone (``20 agents`` stays two
    words), and dangling punctuation is removed before a cue can be built.
    """
    out: list[list] = []
    i = 0
    while i < len(words):
        w = words[i]
        raw = _clean_emphasis_token(str(w[2]))
        take = 1
        if i + 2 < len(words):
            phrase = " ".join(_clean_emphasis_token(str(x[2])).casefold() for x in words[i : i + 3])
            if phrase == "twenty four seven":
                raw, take = "24/7", 3
        if take == 1 and EMPHASIS_247.fullmatch(raw):
            raw = "24/7"
        elif take == 1 and i + 1 < len(words):
            pair = f"{raw} {_clean_emphasis_token(str(words[i + 1][2]))}"
            if EMPHASIS_247.fullmatch(pair):
                raw, take = "24/7", 2
        end = i + take - 1
        if raw:
            out.append([float(w[0]), float(words[end][1]), raw, i, end])
        i += take
    return out


def valid_emphasis_text(text: str) -> bool:
    """A card must contain a real word or a meaningful quantity, never punctuation or a bare ASR number fragment."""
    toks = [_clean_emphasis_token(t) for t in str(text).split()]
    toks = [t for t in toks if t]
    if toks == ["24/7"]:
        return True
    has_word = any(EMPHASIS_WORD.fullmatch(t) and bare(t) not in STOP for t in toks)
    has_number = any(re.fullmatch(r"[$£€]?\d[\d,.]*(?:[%xX]|(?:st|nd|rd|th))?", t) for t in toks)
    return has_word or (has_number and any(bare(t) in EMPHASIS_UNITS for t in toks))


def _echo_text(ws: list[list]) -> str:
    return " ".join(_clean_emphasis_token(str(w[2])) for w in ws if _clean_emphasis_token(str(w[2]))).upper()


def _emphasis_window(words: list[list], i: int, n: int = 2) -> tuple[int, int]:
    """A two/three-word window containing ``i``, kept inside the transcript."""
    n = min(max(2, n), 3, len(words))
    a = min(max(0, i), max(0, len(words) - n))
    return a, a + n


def exact_emphasis_echo(words: list[list], proposal: str) -> list[list] | None:
    """The exact consecutive 2-3 edited words named by ``proposal``, case-insensitive but punctuation-preserving in
    the returned words. This is the validator for model or review suggestions: it can select speech, never invent it."""
    source = words
    normal = normalise_emphasis_words(words)
    proposal_words = normalise_emphasis_words([[0.0, 0.0, t] for t in str(proposal).split()])
    toks = [str(w[2]) for w in proposal_words]
    if not 1 <= len(toks) <= 3 or (len(toks) == 1 and toks[0] != "24/7"):
        return None
    want = [bare(t) for t in toks]
    for i in range(len(normal) - len(toks) + 1):
        got = [bare(str(w[2])) for w in normal[i : i + len(toks)]]
        if got == want:
            return source[int(normal[i][3]) : int(normal[i + len(toks) - 1][4]) + 1]
    return None


def emphasis_candidates(
    words: list[list],
    topic_terms: Sequence[str] = (),
    salience: Sequence[dict | str] = (),
    dropped: list[dict] | None = None,
) -> list[dict]:
    """Deterministic 2-3-word emphasis candidates from edited output words.

    Priority is quantity, superlative, opinion/problem marker, a salience reason, then a repeated or planned key term.
    Every candidate carries the exact edited word triples used to render it and the one word that receives the accent.
    """
    words = normalise_emphasis_words(words)
    if not words:
        return []
    norms = [bare(str(w[2])) for w in words]
    out: list[dict] = []
    seen: set[tuple[int, int, str]] = set()

    def add(a: int, b: int, rule: str, score: int, accent_i: int, reason: str) -> None:
        a, b = max(0, a), min(len(words), b)
        one_247 = b - a == 1 and str(words[a][2]) == "24/7"
        if not (one_247 or 2 <= b - a <= 3) or not (a <= accent_i < b) or (a, b, rule) in seen:
            return
        seen.add((a, b, rule))
        ws = [list(w[:3]) for w in words[a:b]]
        text = _echo_text(ws)
        if not valid_emphasis_text(text):
            if dropped is not None:
                dropped.append({"text": text, "reason": "not real words or a quantity after normalisation"})
            return
        t0 = float(ws[0][0])
        t1 = min(t0 + 2.8, max(t0 + 1.0, float(ws[-1][1]) + 0.35))
        out.append(
            {
                "i0": int(words[a][3]),
                "i1": int(words[b - 1][4]),
                "t0": t0,
                "t1": t1,
                "text": text,
                "words": ws,
                "accent": str(words[accent_i][2]),
                "accent_i": accent_i - a,
                "rule": rule,
                "score": score,
                "reason": reason,
            }
        )

    # Quantities include their unit. Every other recognised number keeps one neighbouring word.
    for i, word in enumerate(norms):
        raw = str(words[i][2])
        if raw == "24/7":
            add(i, i + 1, "quantity", 105, i, "normalised always-on quantity: 24/7")
            continue
        numeric = bool(re.fullmatch(r"[$£€]?\d[\d,.]*(?:(?:st|nd|rd|th)|[%xX])?", raw.strip(".,!?;:"))) or word in NUMBER_WORDS
        if not numeric:
            continue
        if i + 1 < len(words) and norms[i + 1] in EMPHASIS_UNITS:
            add(i, i + 2, "quantity", 100, i, f"number or quantity with unit: {_echo_text(words[i : i + 2])}")
        elif i + 1 < len(words) and EMPHASIS_WORD.fullmatch(str(words[i + 1][2])) and norms[i + 1] not in STOP:
            add(i, i + 2, "quantity", 95, i, f"number or quantity: {_echo_text(words[i : i + 2])}")
        elif re.fullmatch(r"[$£€]?\d[\d,.]*[%xX]", raw) and i > 0 and norms[i - 1] not in STOP:
            add(i - 1, i + 1, "quantity", 95, i, f"number or quantity: {_echo_text(words[i - 1 : i + 1])}")
        else:
            if dropped is not None:
                dropped.append({"text": _echo_text(words[i : i + 1]), "reason": "bare number is not a usable quantity"})

    for i, word in enumerate(norms):
        if word not in SUPERLATIVE_WORDS and not (len(word) > 4 and word.endswith("est")):
            continue
        if word == "first" and i + 1 < len(words) and norms[i + 1] == "time":
            a, b = i, i + 2
        elif i and norms[i - 1] == "the":
            a, b = i - 1, i + 1
        else:
            a, b = _emphasis_window(words, i)
        add(a, b, "superlative", 85, i, f"superlative: {_echo_text(words[a:b])}")

    for phrase in OPINION_PHRASES:
        n = len(phrase)
        for i in range(len(words) - n + 1):
            if tuple(norms[i : i + n]) != phrase:
                continue
            rule = "problem" if phrase == ("the", "problem", "is") else "opinion"
            accent_i = i + (1 if rule == "problem" else n - 1)
            add(i, i + n, rule, 82 if rule == "problem" else 78, accent_i, f"{rule} marker: {_echo_text(words[i : i + n])}")

    salience_terms: dict[str, str] = {}
    for item in salience or ():
        if isinstance(item, str):
            terms, why = [item], "salience analysis"
        else:
            direct = item.get("term") or item.get("word") or item.get("text") or item.get("phrase")
            terms = ([str(direct)] if direct else []) + [str(cue) for cue in item.get("cues") or [] if cue != "model pick"]
            why = str(item.get("reason") or item.get("why") or "salience analysis")
        for term in terms:
            for term_word in re.findall(r"[A-Za-z0-9']+", term.casefold()):
                salience_terms[term_word] = why
    for i, word in enumerate(norms):
        if word in salience_terms:
            a, b = _emphasis_window(words, i)
            add(a, b, "salience", 72, i, f"salience: {salience_terms[word]}")

    planned = {bare(t) for term in topic_terms for t in str(term).split() if bare(t)}
    freq = Counter(w for w in norms if len(w) > 3 and w not in STOP)
    for i, word in enumerate(norms):
        if word not in planned and freq[word] < 2:
            continue
        a, b = _emphasis_window(words, i)
        source = "plan topic term" if word in planned else f"repeated content term ({freq[word]} times)"
        add(a, b, "key-term", 68 if word in planned else 62, i, f"key term: {source}: {word}")

    return sorted(out, key=lambda c: (-int(c["score"]), float(c["t0"]), int(c["i0"]), str(c["rule"])))


def _blocks_emphasis(o: dict) -> bool:
    owner, kind = str(o.get("owner", "")).lower(), str(o.get("kind", "")).lower()
    return owner in {"graphics", "broll"} or "card" in kind or "broll" in kind or o.get("layer") == "base"


def _layout_overlay(o: dict) -> bool:
    return str(o.get("owner", "")).lower() == "layout" and o.get("layer") == "base"


def select_emphasis(
    candidates: list[dict],
    runtime: float,
    blockers: Sequence[dict] = (),
    *,
    max_per_min: float = 2.0,
    min_gap_s: float = 20.0,
    allow_cards: bool = False,
) -> list[dict]:
    """Score-first deterministic sparse selection, then output order. Graphics cards and B-roll veto a time window
    unless ``allow_cards`` is explicitly enabled. A full-frame layout face beat always vetoes the window."""
    rate = max(0.0, float(max_per_min))
    cap = max(1, int(max(0.0, float(runtime)) * rate / 60.0 + 1e-9)) if candidates and rate > 0 else 0
    if cap == 0:
        return []
    chosen: list[dict] = []
    ranked = sorted(candidates, key=lambda c: (-int(c.get("score", 0)), float(c["t0"]), str(c.get("text", ""))))
    for raw in ranked:
        c = dict(raw)
        c["t0"] = float(c["words"][0][0])  # edited words are the timing authority
        c["t1"] = min(float(runtime), c["t0"] + 2.8, max(c["t0"] + 1.0, float(c["words"][-1][1]) + 0.35))
        if c["t1"] - c["t0"] < 1.0 - 1e-9 or any(abs(c["t0"] - x["t0"]) < min_gap_s for x in chosen):
            continue
        if any(
            _blocks_emphasis(o)
            and (not allow_cards or _layout_overlay(o))
            and float(o.get("out0", 0)) < c["t1"]
            and c["t0"] < float(o.get("out1", 0))
            for o in blockers
        ):
            continue
        chosen.append(c)
        if len(chosen) >= cap:
            break
    return sorted(chosen, key=lambda c: (c["t0"], c["text"]))


def apply_emphasis_vetoes(cards: list[dict], source_words: list[dict], overrides: list[dict]) -> list[dict]:
    """Apply caption review rejects to emphasis cards. A text change is accepted only when it names an exact 2-3 word
    substring of that card; invalid/non-echo text is ignored so a review edit cannot make the card misquote speech."""
    if not overrides:
        return cards
    from ..review_pack import ms  # noqa: PLC0415

    starts = {int(w.get("i", i)): ms(float(w["t0"])) for i, w in enumerate(source_words)}
    by_t = {ms(float(o["t"])): o for o in overrides}
    out = []
    for raw in cards:
        c = dict(raw)
        o = by_t.get(starts.get(c.get("w0")))
        if o and o.get("hide"):
            continue
        if o and o.get("text"):
            echo = exact_emphasis_echo(c["words"], str(o["text"]))
            if echo is not None:
                offset = c["words"].index(echo[0])
                echo = [w[:3] for w in normalise_emphasis_words(echo)]
                c.update(
                    words=[list(w) for w in echo],
                    text=_echo_text(echo),
                    t0=float(echo[0][0]),
                    t1=min(float(echo[0][0]) + 2.8, max(float(echo[0][0]) + 1.0, float(echo[-1][1]) + 0.35)),
                    accent_i=max(0, min(len(echo) - 1, int(c.get("accent_i", 0)) - offset)),
                )
        out.append(c)
    return out


def bare(w: str) -> str:
    return re.sub(r"[^\w']", "", w).lower()


def output_words(words: list[dict], pieces: list[dict], trimmed: set[int] | frozenset[int] = frozenset()) -> list[list]:
    """[[t0, t1, text]] in output time for every word at least half inside kept pieces (timeline.words_in_pieces),
    except possible recogniser insertions (``unheard``) and words a word-level trim removed (the EDL's
    ``trimmed_words``). Canonical words and sentences keep ``unheard`` candidates so they cannot change the cut."""
    kept = [w for k, w in enumerate(words) if not w.get("unheard") and int(w.get("i", k)) not in trimmed]
    return _punctuate(words_in_pieces(kept, from_dicts(pieces)))


def _punctuate(ow: list[list]) -> list[list]:
    """Infer sentence breaks only after accounting for the sound of repeated words."""
    for i, w in enumerate(ow[:-1]):  # a word before a long break (cut tail) closes the sentence
        if ow[i + 1][0] - w[1] > 1.0 and not re.search(r"[.?!,;:…]$", w[2]) and ow[i + 1][2][:1].isupper():
            w[2] += "."
    if ow and not re.search(r"[.?!…]$", ow[-1][2]):
        ow[-1][2] += "."
    for i, w in enumerate(ow):  # sentence-initial capital after a cut
        if (i == 0 or _BARE_END.search(ow[i - 1][2])) and w[2][:1].islower():
            w[2] = w[2][:1].upper() + w[2][1:]
    return ow


def caption_skip(edl: dict) -> set[int]:
    """Word indices the captions leave out: the words a trim removed (``trimmed_words``), the fillers (with
    ``captions.clean_repeats`` also the restarts) the cut had to keep (``caption_dropped_words``: heard, not written) and
    the words of cut sentences in the lead or tail of a piece (``stray_words``)."""
    return {i for key in ("trimmed_words", "caption_dropped_words", "stray_words") for i in edl.get(key) or []}


_PREPOSITIONS = frozenset("of to in on at for with from by about across into over through under during without".split())
_AUXILIARIES = frozenset("am is are was were be been being do does did have has had can could will would should must".split())
_SUBORDINATORS = frozenset("when whenever if as because since while after before although though once until unless where".split())
_SUBJECTS = frozenset("i we you he she it they there this that these those".split())
_DETERMINERS = frozenset("a an the my our your their his her its".split())
_INTRO = frozenset("yes no well so now then first next finally however actually instead meanwhile also look okay right".split())


def _one_phrase(ow: list[list], i: int, original: str) -> bool:
    left, right = bare(ow[i][2]), bare(ow[i + 1][2])
    if not left or left in _INTRO or left in {"sir", "ma'am", "folks", "everyone", "friends"}:
        return False
    # A possible name in direct address, or an item in a parallel list.
    if original[:1].isupper() and left not in _AUXILIARIES and left != "i":
        return False
    if right == "for" and i + 2 < len(ow) and bare(ow[i + 2][2]) in {"i", "we", "you", "he", "she", "it", "they"}:
        return False
    # The words since the last punctuation: "When it rains, | the road floods", "In 2020, | it fell" need their comma.
    start = i
    while start > 0 and not re.search(r"[,;:.?!…]$", ow[start - 1][2]):
        start -= 1
    opens = {bare(ow[k][2]) for k in range(start, min(start + 2, i + 1))}  # "and when it rains" too
    if opens & _SUBORDINATORS or (bare(ow[start][2]) in _PREPOSITIONS and right not in _PREPOSITIONS):
        return False
    after = bare(ow[i + 2][2]) if i + 2 < len(ow) else ""
    if (right == "that" and after in _AUXILIARIES) or (right in _AUXILIARIES and after in _SUBJECTS):
        return False  # a new clause: "in the end, | that was it", "so tell me, | do you"
    if right in _PREPOSITIONS or right in _DETERMINERS:
        for j in range(i - 1, -1, -1):
            token = ow[j]
            if _ends_sentence(token[2]) or token[2].endswith(","):
                break
            if bare(token[2]) == right or (right in _DETERMINERS and bare(token[2]) in _DETERMINERS):
                return False
        return True
    if right in _AUXILIARIES or right == "that":
        return True
    if left in _AUXILIARIES and right.endswith(("ed", "ing", "en")) and right not in {"when", "then"}:
        return True
    return right in {"him", "her", "them", "me", "us", "it"}


_JOINERS = frozenset("and but or nor".split())


def _mid_phrase(ow: list[list], i: int) -> bool:
    """Whether word ``i`` cannot end its phrase before the next shown word, so the comma it carries belonged to the
    filler that is not shown: "We met at, [uh,] Rosie's", "And, [uh,] it was", "and it, [uh,] looked shut"."""
    left, right, after = bare(ow[i][2]), bare(ow[i + 1][2]), str(ow[i + 1][2])
    if right in _ASIDES and any(str(w[2]).endswith(",") for w in ow[i + 1 : i + 4]):
        return False  # "And, of course, it was"
    if left in _JOINERS or left in _NEVER_LAST:
        return True
    start = i
    while start > 0 and not re.search(r"[,;:.?!…]$", ow[start - 1][2]):
        start -= 1
    if left in _SUBJECTS:  # a subject opening its clause, before its verb ("I like it, used cars too" stays)
        first = i == start or bare(ow[i - 1][2]) in _JOINERS | {"so", "because", "that"}
        return first and right not in _CLAUSE_STARTS - _AUXILIARIES
    if left not in _SELDOM_LAST or right in _CLAUSE_STARTS or (after[:1].isupper() and is_function(right)):
        return False
    opens = {bare(w[2]) for w in ow[start : min(start + 2, i)]}
    return not opens & (_SUBORDINATORS | _PREPOSITIONS)


def remove_filler_commas(ow: list[list], src: list[int], words: list[dict], skipped: set[int], items: list[dict]) -> None:
    """Drop a comma only across a gap made entirely of skipped English fillers and inside a likely single phrase.
    Keep uncertain boundaries, including clauses, parallel lists, introductions and possible direct addresses.
    """
    reasons = {k: t["reason"] for t in items for k in range(t["w0"], t["w1"] + 1)}
    by_i = {int(w.get("i", j)): w["w"] for j, w in enumerate(words)}
    fillers = {k for k in skipped if k in by_i and (reasons[k] == "filler" if k in reasons else trims_mod.is_filler(by_i[k]))}
    for i, (a, b) in enumerate(zip(src, src[1:])):
        if b > a + 1 and ow[i][2].endswith(",") and all(k in fillers for k in range(a + 1, b)):
            if not (_mid_phrase(ow, i) or _one_phrase(ow, i, by_i[a])):
                continue
            ow[i][2] = ow[i][2][:-1]


# A phrase never ends on these, so a comma after one is a pause the recogniser wrote down ("the, changes").
_NEVER_LAST = frozenset("a an the my your our their".split())
# These end a phrase only before a new clause ("what we have, and"; "log in, then").
_SELDOM_LAST = _PREPOSITIONS | _AUXILIARIES
_DETERMINERS = frozenset("a an the my your our their his her its".split())
# An aside between two commas opens with one of these ("of course", "for example", "in fact", "you know", "I mean").
_ASIDES = frozenset("of for in as you i say if to by at however indeed perhaps well".split())
_CLAUSE_STARTS = _SUBORDINATORS | _SUBJECTS | _INTRO | _AUXILIARIES | _DETERMINERS | frozenset("and but or nor yet let's".split())


def _pause_comma(ow: list[list], i: int) -> bool:
    """Whether the comma after word ``i`` stands where the sentence cannot have one: after a word that needs the next."""
    left, right = bare(ow[i][2]), bare(ow[i + 1][2])
    if right in _ASIDES and any(str(w[2]).endswith(",") for w in ow[i + 1 : i + 4]):
        return False
    if left in _NEVER_LAST:
        return True
    if left not in _SELDOM_LAST or right in _CLAUSE_STARTS or str(ow[i + 1][2])[:1].isupper():
        return False
    start = i
    while start > 0 and not re.search(r"[,;:.?!…]$", ow[start - 1][2]):
        start -= 1
    opens = {bare(w[2]) for w in ow[start : min(start + 2, i)]}
    return not opens & (_SUBORDINATORS | _PREPOSITIONS)  # "if you can, do it", "to log in, press"


def remove_pause_commas(ow: list[list]) -> None:
    """Drop the commas an English recogniser writes where the speaker only paused: after a word the sentence cannot stop
    on ("the, changes in, aerosols"), and the next one in the same halting phrase ("lots of, weather, monitoring")
    unless the words are a list (an "and" or "or", or one more comma, follows)."""
    last = -9  # the latest word that lost a comma
    for i in range(len(ow) - 1):
        if not str(ow[i][2]).endswith(","):
            continue
        rest = []
        for w in ow[i + 1 : i + 6]:
            rest.append(w)
            if _ends_sentence(w[2]):
                break
        in_list = any(bare(w[2]) in {"and", "or"} or str(w[2]).endswith(",") for w in rest)
        goes_on = bare(ow[i + 1][2]) not in _CLAUSE_STARTS | _PREPOSITIONS and not str(ow[i + 1][2])[:1].isupper()
        if _pause_comma(ow, i) or (i - last <= 2 and goes_on and not in_list):
            ow[i][2] = ow[i][2][:-1]
            last = i


# Names that are also everyday words: a capital on one is never taken for a slip.
_NAME_OR_WORD = frozenset("may march august will mark bill rose grace hope frank jack earth sun moon".split())


def settle_capitals(ow: list[list], starts: Collection[int] = (), names: Sequence[str] = ()) -> None:
    """Lower the capitals an English recogniser leaves inside a sentence, only with evidence that the word is no name: it
    is a function word ("All", "Other"), or the transcript writes it small at least as often as with a capital. A
    capitalised sentence opener (``OPENERS``) that may follow a lost full stop keeps its capital, except after a comma
    or a word no sentence ends on. ``starts`` are the positions where the transcript starts a sentence."""
    if not cased_transcript(ow):
        return
    known = {bare(t) for n in names for t in n.split()} | _NAME_OR_WORD | {"i"}
    text = [str(w[2]) for w in ow]
    capital = {
        i
        for i in range(1, len(ow))
        if i not in starts and re.match(r"[A-Z][a-z'’]*\W*$", text[i]) and re.search(r"[\w,]$", text[i - 1])
    }
    small = Counter(bare(t) for t in text if t[:1].islower())
    large = Counter(bare(text[i]) for i in capital)
    for i in capital:
        b = bare(text[i])
        if b in known or b.startswith("i'") or _restart(ow[i - 1], ow[i]):
            continue
        if b in OPENERS:
            lower = text[i - 1].endswith(",") or bare(text[i - 1]) in _NEVER_LAST | _PREPOSITIONS
        elif is_function(b):
            lower = True
        else:  # "New York": a capital beside another is part of a name
            beside = any(k in capital and not is_function(bare(text[k])) for k in (i - 1, i + 1))
            lower = not beside and small[b] >= large[b]
        if lower:
            ow[i][2] = text[i][0].lower() + text[i][1:]


def source_indices(words: list[dict], pieces: list[dict], trimmed: set[int] | frozenset[int] = frozenset()) -> list[int]:
    """The source word index (``i``) behind each entry of ``output_words`` (the same ``trimmed``): a word's fate does
    not depend on its neighbours, so the kept words in take order line up one to one with the output words (a cold
    open's words come first, then the body's: ``timeline.runs``)."""
    return [
        int(w.get("i", k))
        for ps in runs(from_dicts(pieces))
        for k, w in enumerate(words)
        if not w.get("unheard") and int(w.get("i", k)) not in trimmed and words_in_pieces([w], ps)
    ]


def caption_stream(words: list[dict], edl: dict, items: list[dict]) -> tuple[list[list], list[int], set[float]]:
    """Start the surviving copy at the first audible attempt, before chunking and cue timing.
    Keep the source index of the displayed word. Never reach back across a cut."""
    skipped = caption_skip(edl)
    pieces = edl.get("pieces") or []
    by_i = {int(w.get("i", i)): w for i, w in enumerate(words)}
    ow, src, starts = [], [], set()
    for ps in runs(from_dicts(pieces)):  # a cold open's copy, then the body: each plays the take once
        part = [int(w.get("i", k)) for k, w in enumerate(words) if int(w.get("i", k)) not in skipped and not w.get("unheard")]
        part = [i for i in part if words_in_pieces([by_i[i]], ps)]
        placed, shown = words_in_pieces([by_i[i] for i in part], ps), set(part)
        for k, (token, i) in enumerate(zip(placed, part)):
            again = i - 1 in by_i and i - 1 not in shown and _same_word_again(by_i[i - 1]["w"], token[2])
            if again and not _in_a_name(placed, k):
                token[2] = token[2][:1].lower() + token[2][1:]
        starts |= _cover_restarts(placed, part, ps, by_i, edl, items)
        ow, src = ow + placed, src + part
    return _punctuate(ow), src, starts


def _in_a_name(ow: list[list], k: int) -> bool:
    """Whether word ``k`` stands beside another capital in the same phrase: "Fifth Avenue", "Apollo Eleven" (as in
    ``settle_capitals``). A function word is no such neighbour ("A Fifth", "Fifth I think")."""
    name = lambda j: ow[j][2][:1].isupper() and not is_function(bare(ow[j][2]))  # noqa: E731
    joined = lambda j: bool(re.search(r"\w$", ow[j][2]))  # noqa: E731 - no comma or full stop between j and the next
    return (k + 1 < len(ow) and joined(k) and name(k + 1)) or (k > 0 and joined(k - 1) and name(k - 1))


def _same_word_again(broken: str, word: str) -> bool:
    """``word`` has a capital only because the recogniser started again after a broken-off word that is not shown ("a fi-
    Fifth"). Numbers only: a name may well follow its own small beginning."""
    n = bare(broken)
    return (
        broken[:1].islower()
        and bool(re.search(r"[-‐‑–—]\W*$", broken))
        and bool(re.match(r"[A-Z][a-z]", word))
        and bare(word).startswith(n)
        and bare(word) != n
        and _quantity_word(word)
    )


def _cover_restarts(ow: list[list], src: list[int], ps: list[Piece], by_i: dict[int, dict], edl: dict, items: list[dict]) -> set:
    """Move a displayed word's start (in place) back to the first audible attempt before it -> the starts moved to."""
    starts: set[float] = set()
    dropped = set(edl.get("caption_dropped_words") or [])
    if dropped:
        fillers = {i for t in items if t["reason"] == "filler" for i in range(t["w0"], t["w1"] + 1)}
        for token, i in zip(ow, src):
            j = i
            original = token[0]
            while j - 1 in dropped:
                j -= 1
                if j in fillers or j not in by_i:
                    continue
                earlier = words_in_pieces([by_i[j]], ps)
                if earlier and any(p.out0 <= earlier[0][0] <= token[0] < p.out1 for p in ps):
                    token[0] = earlier[0][0]
            if token[0] < original:
                starts.add(token[0])
    return starts


ONSET_BACK_S = 0.25  # the sound of a word is looked for this far before its first letter


def _highlight_onsets(ow: list[list], pieces: list[Piece], voice: Path) -> None:
    """Advance caption starts to the voice rising out of quiet before the first letter spike."""
    env = trims_mod.envelope_file(voice, edges.HOP)
    # A pause between words can be louder than the room tone at the ends of the take.
    quiet = edges.speech_relative_floor(env) + 12
    for prev, word in zip(ow, ow[1:]):
        t = word[0]
        if t - prev[1] < 0.06 - EPS_T or t >= word[1]:
            continue
        piece = next((p for p in pieces if p.out0 <= t < p.out1), None)
        if piece is None:
            continue
        offset = piece.src0 - piece.out0
        # Leave the previous letter its release and never listen across a cut.
        lo = max(piece.src0, prev[1] + offset + 0.03)
        dip = trims_mod.valley(env, edges.HOP, lo, t + offset, quiet)
        if dip is not None:
            onset = edges.onset_back(env, t + offset, quiet, lo=dip, margin=0, max_back=ONSET_BACK_S)
            word[0] = round(onset - offset, 4)


def sentence_starts(src_idx: Sequence[int], sentences: Sequence[dict]) -> list[int]:
    """Positions in the output words (``src_idx``: their source indices, ``source_indices``) where a transcript sentence
    starts: the first kept word of every sentence after the first kept one."""
    firsts = sorted({int(s["w0"]) for s in sentences if "w0" in s})
    out, j = [], 0
    for k in range(1, len(src_idx)):
        if src_idx[k] <= src_idx[k - 1]:  # the body starts after a cold open's copy
            out.append(k)
            j = 0
            continue
        while j < len(firsts) and firsts[j] <= src_idx[k - 1]:
            j += 1
        if j < len(firsts) and src_idx[k - 1] < firsts[j] <= src_idx[k]:
            out.append(k)
    return out


@dataclass(frozen=True)
class Reading:
    """Caption reading rules (Netflix / BBC subtitle practice). Times in seconds; gaps in frames of ``fps``."""

    min_s: float = 0.83  # shortest cue (5/6 s)
    max_s: float = 7.0  # longest cue
    max_cps: float = MAX_CPS  # reading speed, characters per second (spaces count)
    gap_frames: int = 2  # smallest gap between consecutive cues
    fps: float = 30.0  # output frame rate: cue times snap to its frames
    pause_s: float = 0.5  # a pause longer than this ends a phrase
    hold_s: float = 0.18  # a cue holds this long after its last word when there is room
    chain_s: float = 0.5  # a gap shorter than this closes to gap_frames (back-to-back cues)
    max_late_s: float = 0.25  # a cue never starts more than this after its first word
    restart_frames: frozenset[int] = frozenset()  # the visible copy must cover the first attempt
    moved: tuple[tuple[int, int | None, int | None], ...] = ()  # (cue, first frame, length) set by a person

    def allowed_delay(self, start: int) -> int:
        return 0 if start in self.restart_frames else max(0, math.floor(self.max_late_s * self.fps + 1e-6))


MERGE_GAP = 1.2  # never merge two cues across a pause longer than this (s)
CLEAN_REPEAT_MAX_GAP = 0.3
# never prepositions, so, it, you or my: they can double legitimately
# ("sign in in Chrome", "what makes you you", "my my, look at that")
CLEAN_REPEAT_WORDS = frozenset("a an the and but or i we he she they our your".split())
_TERMINAL = r"(?:[?!]|(?<!\.\.)\.)"  # the last dot of an ellipsis does not end a sentence
_BARE_END = re.compile(_TERMINAL + "$")
_SENTENCE_END = re.compile(
    _TERMINAL + r"""["'\N{RIGHT SINGLE QUOTATION MARK}\N{RIGHT DOUBLE QUOTATION MARK}»›)\]}>」』】〕〉》]*$"""
)
# Output times are stored to the microsecond, but a list of words can be rounded to whole milliseconds again: the time between
# two words then changes by up to 1 ms (#961). Every grouping limit allows for that, always in the same direction, so a
# time that meets a limit exactly (a 0.5 s pause, a 1.2 s gap, half a frame) is decided the same way before and after.
EPS_T = 0.0015
SOFT_PAUSE_S = 0.15  # a breath this long is a weak phrase boundary (below a hard pause, above jitter)


def frame_of(t: float, fps: float) -> int:
    """The output frame nearest ``t``. Half way between two frames it is always the earlier one: ``round`` takes the even
    one, so moving everything by one frame could move a cue by none or by two (#961)."""
    return math.ceil((t - 1e-5) * fps - 0.5)


def _first_near(rows: Sequence[tuple[float, int]], best: float) -> int:
    """The first index in ``(seconds, index)`` rows whose time equals ``best`` to within ``EPS_T``."""
    return next(j for s, j in rows if abs(s - best) <= EPS_T)


def flash_frames(fps: float) -> int:
    return max(1, math.ceil(MIN_FLASH_S * fps - 1e-6))


def _ends_sentence(text: str) -> bool:
    """Whether terminal sentence punctuation is optionally followed only by closing punctuation."""
    return bool(_SENTENCE_END.search(text))


def _has_punctuation(text: str) -> bool:
    """Whether a token contains anything other than letters or digits."""
    return any(not char.isalnum() for char in text)


def resolved_transcript_language(configured: str, transcribe_record: dict) -> str:
    """Configured language, or the recogniser's detected language when configured as ``auto``."""
    lang = (configured or "").split("-")[0].lower()
    if lang != "auto":
        return lang
    return str(transcribe_record.get("language") or "").split("-")[0].lower()


def reading_rules(C: dict, fps: float | None = None) -> Reading:
    """The reading rules from a ``[captions]`` profile section (missing keys keep the defaults) at ``fps``."""
    d = Reading()
    r = Reading(
        min_s=float(C.get("min_duration", d.min_s)),
        max_s=float(C.get("max_duration", d.max_s)),
        max_cps=float(C.get("max_cps", d.max_cps)),
        gap_frames=int(C.get("min_gap_frames", d.gap_frames)),
        fps=float(fps or d.fps),
        pause_s=float(C.get("pause_split", d.pause_s)),
        max_late_s=float(C.get("max_late", d.max_late_s)),
    )
    if r.min_s > r.max_s:
        raise RushesError(
            "profile_invalid",
            f"captions.min_duration ({r.min_s}) is longer than captions.max_duration ({r.max_s})",
            fix="set captions.min_duration at or below captions.max_duration",
        )
    return r


def frame_ms(f: int, fps: float) -> int:
    """The ASS time (ms, a whole centisecond) for an event edge on output frame ``f``. ffmpeg's ``ass`` filter renders
    frame k at its time in whole milliseconds (truncated) and an event shows while start <= t < end; a time 2-12 ms
    before the exact frame time therefore lands frame k on the right side of the edge and frame k-1 on the other, for
    any rate up to 60 fps, through pysubs2's and libass's centisecond rounding."""
    exact = Fraction(f * 1000) / Fraction(fps).limit_denominator(1001000)
    return max(0, (math.floor(exact) - 2) // 10 * 10)


def _txt(c: list[list]) -> str:
    return " ".join(x[2] for x in c)


def _need_f(chars: int, r: Reading) -> int:
    """Frames a cue of ``chars`` characters needs: its minimum duration, or its characters at the reading limit."""
    return max(math.ceil(r.min_s * r.fps - 1e-6), math.ceil(chars / r.max_cps * r.fps - 1e-6))


def _too_long(c: list[list], r: Reading) -> bool:
    return len(c) > 1 and (c[-1][1] + r.hold_s - c[0][0] > r.max_s + EPS_T or len(_txt(c)) / r.max_cps > r.max_s)


def _split_point(c: list[list]) -> int:
    """Where to split an over-long chunk: after punctuation first, then at the widest pause; never after a function
    word unless nothing else is possible."""
    ok = [j for j in range(1, len(c)) if _clean_break(c, j)]
    if not ok:
        return len(c) // 2
    ok = [j for j in ok if re.search(r"[.?!,;:]$", c[j - 1][2])] or ok
    pauses = [(c[j][0] - c[j - 1][1], j) for j in ok]
    return _first_near(pauses, max(pauses)[0])


FRACTION_WORDS = frozenset(
    "half halves third thirds quarter quarters fifth fifths sixth sixths seventh eighth eighths ninth tenth tenths "
    "hundredth thousandth millionth".split()
)


NUMERAL = re.compile(r"[$£€]?\d[\d,.]*(?:st|nd|rd|th|[%xX°])?")  # 10, 2023, 19th, $5, 3x, 12%
SCALE_NAMES = ("fahrenheit", "celsius", "centigrade", "kelvin")  # "degrees | Fahrenheit": the scale belongs to its unit


def _quantity_word(word: str) -> bool:
    """A digit token, a number word or a fraction word ("10", "two", "fifth"): the head of a number phrase."""
    b = bare(word)
    return bool(NUMERAL.fullmatch(str(word).strip(".,!?;:"))) or b in NUMBER_WORDS or b in FRACTION_WORDS


def _break_cost(c: list[list], j: int) -> int:
    """How bad splitting ``c`` before word ``j`` is: 0 clean; 1 leaves a dangling function word at the end of the first
    part or a verb particle at the start of the second; 2 tears a phrase in two: between a number and what it counts or
    scales ("two | degrees", "ten | percent"), before "of" ("a fifth | of an ice age") or before a temperature scale
    ("degrees | Fahrenheit"). A part that ends on punctuation (the speaker paused) is always clean, as is a number
    that ends a part before a clause or phrase opener."""
    last = c[j - 1][2]
    if _ends_sentence(last):
        return 0
    paused = bool(re.search(r"[,;:]$", last))
    nxt = bare(c[j][2])
    if not paused and (nxt in ("of", *SCALE_NAMES) or (_quantity_word(last) and not _opener_rank(c[j]))):
        return 2
    if bare(last) in DANGLING:
        return 1
    return 0 if nxt not in PARTICLES or paused else 1


def _clean_break(c: list[list], j: int) -> bool:
    """Splitting ``c`` before word ``j`` tears nothing (`_break_cost` 0)."""
    return _break_cost(c, j) == 0


def _tier(w: list) -> int:
    """How strong a boundary after word ``w`` is: 3 sentence end, 2 semicolon or colon, 1 comma, 0 none."""
    return 3 if _ends_sentence(w[2]) else 2 if re.search(r"[;:]$", w[2]) else 1 if w[2].endswith(",") else 0


# Capitalised, these open a sentence even without a full stop before them: the recogniser sometimes drops it ("clear
# effects And people"). Function words only, since a name can be capitalised anywhere; never "I".
OPENERS = frozenset(
    (STOP | DANGLING | set("there then now well yes no okay this these those it's that's there's we're they're".split())) - {"i"}
)
# A clause starts at these: an unpunctuated run splits before one ("colder | and so we've") rather than at a breath
# inside the clause ("colder and so we've | already").
CLAUSE_OPENERS = frozenset("and but or so because which while although though whereas yet when where unless until".split())
# A phrase starts at these (a preposition, a subject, a relative "that"): the next best place to split a run without a
# clause opener ("those impacts | in heat waves").
PHRASE_OPENERS = frozenset(
    "about across after against around at before behind between by during for from in into on onto over since through "
    "to toward towards under upon with within without that i we they he she you we're we've they're it's".split()
)


def _opener_rank(w: Sequence) -> int:
    """How good a split before word ``w`` is: 2 a clause opener, 1 a phrase opener, 0 anything else."""
    b = bare(str(w[2]))
    return 2 if b in CLAUSE_OPENERS else 1 if b in PHRASE_OPENERS else 0


def cased_transcript(words: Sequence[Sequence]) -> bool:
    """Whether capitals carry meaning in the words (sentence case): fewer than half of them start upper-case. An
    all-caps or title-case transcript says nothing about sentence starts."""
    alpha = [str(w[2]) for w in words if str(w[2])[:1].isalpha()]
    return bool(alpha) and sum(t[:1].isupper() for t in alpha) < len(alpha) / 2


def opens_sentence(prev: Sequence | None, w: Sequence, cased: bool = True) -> bool:
    """Whether word ``w`` starts a sentence after ``prev``: ``prev`` ends one (. ? !), or (``cased``) ``w`` is a
    capitalised opener (``OPENERS``) the recogniser left without a full stop before it."""
    if prev is None:
        return False
    if _ends_sentence(str(prev[2])):
        return True
    t = str(w[2]).lstrip("\"'([\N{LEFT DOUBLE QUOTATION MARK}\N{LEFT SINGLE QUOTATION MARK}")
    return cased and t[:1].isupper() and not t[1:2].isupper() and bare(t) in OPENERS


def _restart(a: Sequence, b: Sequence) -> bool:
    """``a`` then ``b`` is a restart ("and And people"): the same word again, the second opening the sentence."""
    return bool(bare(str(a[2]))) and bare(str(a[2])) == bare(str(b[2]))


def _wk(w: Sequence) -> tuple:
    """A word's identity inside one chunking pass (output start and text)."""
    return (round(float(w[0]), 6), str(w[2]))


def cue_sentence_breaks(
    chunks: Sequence[Sequence[Sequence]], starts: Collection[tuple] = (), cased: bool | None = None
) -> list[tuple[int, int]]:
    """``(cue, word)`` for every word inside a cue (not its first) that starts a sentence: after a full stop, a
    capitalised opener (``opens_sentence``) or a transcript sentence start (``starts``: ``_wk`` keys). A restart ("and
    And") is not one: the repeat belongs with the sentence it restarts."""
    if cased is None:
        cased = cased_transcript([w for c in chunks for w in c])
    out = []
    for ci, c in enumerate(chunks):
        for j in range(1, len(c)):
            if (opens_sentence(c[j - 1], c[j], cased) or _wk(c[j]) in starts) and not _restart(c[j - 1], c[j]):
                out.append((ci, j))
    return out


def _phrase_split(
    c: list[list],
    fits_one: Callable[[list[list]], bool],
    cut_between: Callable[[list, list], bool] = lambda a, b: False,
) -> list[list[list]]:
    """Split a run of words (no sentence end inside it, no long pause) into cues that each ``fits_one``: at the
    strongest punctuation first (semicolon or colon, then comma), then before a clause opener (``CLAUSE_OPENERS``),
    then a phrase opener (``PHRASE_OPENERS``), then at a breath or an edit cut, then near the middle; never leaving a
    dangling function word before the break or a particle after it when another break exists, and never a tiny leading
    or trailing fragment while a balanced one does.

    A break across a cut (``cut_between``) counts as a breath whatever its length: the pause there is the editor's,
    and trimming the cut by a frame must not move the split elsewhere in the run (review-pack caption ids)."""
    if fits_one(c) or len(c) < 2:
        return [c]
    n = len(" ".join(x[2] for x in c))
    cands = [j for j in range(1, len(c)) if _clean_break(c, j)] or list(range(1, len(c)))

    def size(j: int) -> int:
        return min(len(_txt(c[:j])), len(_txt(c[j:])))

    sized = [j for j in cands if size(j) >= 10] or cands

    def breath(j: int) -> bool:
        return cut_between(c[j - 1], c[j]) or c[j][0] - c[j - 1][1] > SOFT_PAUSE_S + EPS_T

    def key(j: int) -> tuple:
        return (_tier(c[j - 1]), _opener_rank(c[j]), breath(j), -abs(len(_txt(c[:j])) - n / 2))

    j = max(sized, key=key)
    return _phrase_split(c[:j], fits_one, cut_between) + _phrase_split(c[j:], fits_one, cut_between)


def _absorb(
    run: list[list],
    frag: int,
    fits_one: Callable[[list[list]], bool],
    cut_between: Callable[[list, list], bool],
    weak: Callable[[list[list]], bool],
) -> list[list[list]] | None:
    """``run`` (a weak fragment of ``frag`` words joined to its neighbour: at the start when ``frag`` > 0, at the end
    when < 0) re-split into cues by ``_phrase_split``, or None when that leaves the fragment alone again, needs more
    than two cues or strands another weak cue."""
    parts = _phrase_split(run, fits_one, cut_between)
    if len(parts) != 2 or any(weak(p) for p in parts):
        return None
    alone = len(parts[0]) <= frag if frag > 0 else len(parts[-1]) <= -frag
    return None if alone else parts


def fits(c: list[list], max_chars: int, lines: int) -> bool:
    """The chunk lays out in at most ``lines`` rows of at most ``max_chars`` (``split_lines``), or is one word."""
    if len(c) <= 1:
        return True
    rows = split_lines(c, max_chars, lines)
    return len(rows) <= lines and all(len(_txt(row)) <= max_chars for row in rows)


def _readable(part: list[list], until: float | None, r: Reading) -> bool:
    """Round the available duration once. Rounding absolute endpoints separately can gain or lose a
    frame when a trim shifts both words and their timestamps are stored to the millisecond (#732).
    It is taken in whole milliseconds, as the words are: the end of the edit is not rounded with them (#961)."""
    frames = _need_f(len(_txt(part)), r) + r.gap_frames
    return until is None or (round(until - part[0][0], 3) + EPS_T) * r.fps >= frames - 0.5


def _speech_split(c: list[list], r: Reading, end: float | None) -> int | None:
    """Prefer a breath or repeated phrase opener when a cue gives away later words. The last part must
    fit before the next cue's first word or the end of the edit, in seconds."""
    early = c[-1][0] - c[0][0] > 1.0 + EPS_T

    def pause(j: int) -> float:
        return c[j][0] - c[j - 1][1]

    def list_part(j: int) -> bool:
        return bool(_opener_rank(c[j])) and any(bare(w[2]) == bare(c[j][2]) for w in c[:j])

    def rank(j: int) -> tuple:
        return (pause(j) > r.pause_s + EPS_T, list_part(j), _tier(c[j - 1]))

    def lead(j: int) -> float:
        return max(c[j - 1][0] - c[0][0], c[-1][0] - c[j][0])

    # Keep a trailing word attached unless it follows a pause.
    choices = [
        j
        for j in range(1, len(c))
        if ((early and list_part(j)) or pause(j) > r.pause_s + EPS_T)  # never inside a phrase said in one go
        and _clean_break(c, j)
        and (j < len(c) - 1 or pause(j) > SOFT_PAUSE_S + EPS_T)
        and _readable(c[:j], c[j][0], r)
        and _readable(c[j:], end, r)
    ]
    if not choices:
        return None
    top = max(map(rank, choices))
    leads = [(lead(j), j) for j in choices if rank(j) == top]
    return _first_near(leads, min(leads)[0])


def fit_reading(
    chunks: list[list[list]],
    max_chars: int,
    lines: int,
    r: Reading,
    cuts: Sequence[float] = (),
    runtime: float | None = None,
    opens: Collection[tuple] = (),
) -> list[list[list]]:
    """Split chunks longer than ``max_s`` (or needing more than ``max_s`` at ``max_cps``); merge a chunk whose window
    up to the next cue cannot hold ``max(min_s, chars / max_cps)`` with the neighbour across the smaller pause, when the
    merged text still fits the lines, the merged cue fits ``max_s``, the pause is under ``MERGE_GAP`` and the pair is
    not two sentences (a full stop ends the first, or the second starts on a word in ``opens``, ``_wk`` keys): a cue a
    little short of its reading time then reads slightly fast instead of carrying the start of the next sentence.

    ``cuts`` (output times of the joins between pieces) are hard edges: no merge across one, and a window that ends at
    one never asks for a merge (the cue gives way to the next instead, ``cue_times``). Trimming a cut by a frame then
    never regroups captions, so review-pack caption ids stay stable. Decisions use seconds, not frames, for the same
    reason.

    Forced merges, whatever the text length, because the cue could not be shown otherwise (a flash under
    ``MIN_FLASH_S``, or the next cue later than ``max_late_s``):

    - inside a piece, a chunk whose next chunk starts within ``gap_frames + flash_frames`` frames (decided in seconds
      with a frame of margin: a piece shifted by whole frames keeps its grouping);
    - across a cut, or at the end of the edit, only where ``cue_frames`` shows the cue could not be shown: the next one
      would start too late, or a cue would still flash. A cut trimmed by a frame regroups captions only in that
      degenerate case (phrases a few frames apart across the cut), where it must.

    In multi-row mode a forced merge may wrap onto one extra row (``lines + 1``) for that cue only, each row still within ``max_chars``.
    Past that the phrases stay separate cues (the later one starts up to ``max_late_s`` late) or, across a cut, the
    pair is re-split at another word; a cue that then cannot hold its text at ``max_cps`` is flagged ``fast``. Only
    when no split can be shown at all (phrases a frame or two apart) does a cue wrap onto more rows."""
    out: list[list[list]] = []
    todo = list(chunks)
    while todo:
        c = todo.pop(0)
        if _too_long(c, r):
            j = _split_point(c)
            todo[0:0] = [c[:j], c[j:]]
        else:
            out.append(c)
    mid = lambda w: (w[0] + w[1]) / 2  # noqa: E731
    across = lambda a: any(mid(out[a][-1]) < c <= mid(out[a + 1][0]) for c in cuts)  # noqa: E731
    # a cue whose words straddle a cut: its window to the next cue moves when that cut is trimmed, so it never asks
    # for a merge either (it gives way, ``cue_frames``)
    spans = lambda a: any(mid(out[a][0]) < c <= mid(out[a][-1]) for c in cuts)  # noqa: E731
    room = (r.gap_frames + flash_frames(r.fps) + 1) / r.fps
    wrap = 1 if lines == 1 and r.max_late_s == 0 else lines + 1
    i = 0
    while i + 1 < len(out):  # inside a piece: no room for a readable cue and the gap before the next cue
        m = out[i] + out[i + 1]
        free = not across(i) and not spans(i)
        if free and out[i + 1][0][0] - out[i][0][0] < room - EPS_T and fits(m, max_chars, wrap):
            out[i : i + 2] = [m]
            continue
        i += 1

    def free(a: int) -> bool:  # neither cue of the pair a, a + 1 meets a cut
        return not across(a) and not spans(a) and not spans(a + 1)

    def short(i: int) -> bool:
        if i + 1 >= len(out) or across(i) or spans(i):
            return False  # the last cue extends freely; a cue before or over a cut gives way rather than merges
        # Use the same window as _speech_split so a readable split is never undone here.
        return not _readable(out[i], out[i + 1][0][0], r)

    def can_merge(a: int) -> bool:
        m = out[a] + out[a + 1]
        gap_ok = out[a + 1][0][0] - out[a][-1][1] <= MERGE_GAP + EPS_T and not across(a)
        sentence = _ends_sentence(out[a][-1][2]) or _wk(out[a + 1][0]) in opens
        return gap_ok and not sentence and fits(m, max_chars, lines) and not _too_long(m, r)

    i = 0
    while i < len(out):
        if short(i):
            pause = lambda a: out[a + 1][0][0] - out[a][-1][1]  # noqa: E731
            cands = [(pause(a), a) for a in (i - 1, i) if 0 <= a < len(out) - 1 and can_merge(a)]
            if cands:
                a = _first_near(cands, min(cands)[0])
                out[a : a + 2] = [out[a] + out[a + 1]]
                i = max(a - 1, 0)  # the merged cue (and the one before it) are re-checked
                continue
            if parts := _rebalance_short(out, i, max_chars, lines, r, opens, free):
                out[parts[0] : parts[0] + 2] = parts[1]
                i = max(parts[0] - 1, 0)
                continue
        end = out[i + 1][0][0] if i + 1 < len(out) else runtime
        if j := _speech_split(out[i], r, end):
            out[i : i + 1] = [out[i][:j], out[i][j:]]
            continue
        i += 1
    _merge_unshowable(out, r, runtime, max_chars, wrap)  # last: every earlier step can change a cue's length
    return out


def _rebalance_short(
    out: list[list[list]],
    i: int,
    max_chars: int,
    lines: int,
    r: Reading,
    opens: Collection[tuple],
    free: Callable[[int], bool],
) -> tuple[int, list[list[list]]] | None:
    """For a single-word cue ``out[i]`` too short to read that cannot merge whole with a neighbour (the pair does not
    fit the lines): ``(a, parts)``, the pair ``out[a]``, ``out[a + 1]`` re-split at its best phrase break so the word
    reads with the phrase it belongs to (#197), or None. Same rules as a merge: one sentence, no pause over
    ``MERGE_GAP``, and only a pair that is ``free`` (no cut between or inside the two cues: trimming a cut by a frame
    must not regroup captions, #136)."""
    if len(out[i]) != 1:
        return None
    fits_one = lambda c: fits(c, max_chars, lines) and not _too_long(c, r)  # noqa: E731
    one = lambda c: len(c) == 1  # noqa: E731
    for a, frag in ((i, 1), (i - 1, -1)):
        if a < 0 or a + 1 >= len(out) or not free(a):
            continue
        first, second = out[a], out[a + 1]
        if _ends_sentence(first[-1][2]) or _wk(second[0]) in opens or second[0][0] - first[-1][1] > MERGE_GAP + EPS_T:
            continue
        if parts := _absorb(first + second, frag, fits_one, lambda x, y: False, one):
            return a, parts
    return None


def _violation(out: list[list[list]], r: Reading, runtime: float | None) -> int | None:
    """A cue ``cue_frames`` can show only late (more than ``max_late_s`` after its first word) or as a flash: the
    first such cue of the forward pass, else (the runtime walk-back moved cues earlier to end by the runtime) the last
    cue the walk-back squeezed to a flash, where the crowding at the end starts."""
    flash_f = flash_frames(r.fps)
    for k, (f0, f1, _) in enumerate(cue_frames(out, r)):
        start = frame_of(out[k][0][0], r.fps)
        if (k and f0 > start + r.allowed_delay(start)) or f1 - f0 < flash_f:
            return k
    if runtime is None:
        return None
    floor_f = min(flash_f, max(1, math.floor(runtime * r.fps + 1e-6)))
    bad = [k for k, (f0, f1, _) in enumerate(cue_frames(out, r, runtime)) if f1 - f0 < floor_f]
    return bad[-1] if bad else None


def _merge_unshowable(out: list[list[list]], r: Reading, runtime: float | None, max_chars: int, wrap: int) -> None:
    """Fix, in place, each cue ``cue_frames`` can only show late or as a flash (a cue after a cut, a run of fast
    phrases, the end of the edit): merge it into the cue before when that fits ``wrap`` rows, else move the boundary
    between the two to the latest word that can be shown, else (phrases a frame or two apart) merge it whatever the
    rows. Each step merges two cues or moves the first problem later, so the loop ends."""
    for _ in range(4 * len(out) + 8):
        k = _violation(out, r, runtime)
        if k is None or len(out) < 2:
            return
        k = max(k, 1)
        u = out[k - 1] + out[k]
        if fits(u, max_chars, wrap):
            out[k - 1 : k + 1] = [u]
            continue
        for j in range(len(out[k - 1]) - 1, 0, -1):  # the later cue starts a word earlier each time
            a, b = u[:j], u[j:]
            if fits(a, max_chars, wrap) and fits(b, max_chars, wrap):
                trial = out[: k - 1] + [a, b] + out[k + 1 :]
                v = _violation(trial, r, runtime)
                if v is None or v > k:
                    out[:] = trial
                    break
        else:
            out[k - 1 : k + 1] = [u]
    while len(out) > 1 and (k := _violation(out, r, runtime)) is not None:  # bounded above: merge whatever the rows
        k = max(k, 1)
        out[k - 1 : k + 1] = [out[k - 1] + out[k]]


def cue_frames(
    chunks: list[list[list]],
    r: Reading = Reading(),  # noqa: B008
    runtime: float | None = None,
    pictures: Sequence[float] = (),
) -> list[tuple[int, int, list[str]]]:
    """``(f0, f1, flags)`` per chunk in output frames of ``r.fps`` (the cue shows on frames f0 .. f1 - 1).

    - ``f0`` is the first word, or ``gap_frames`` after the previous cue when that one runs long; never more than
      ``max_late_s`` after the first word: past that the previous cue gives way (it ends early, flagged ``short`` when
      that takes it under ``min_s``), so lateness never builds up over a run of short phrases or jump cuts.
    - ``f1`` is the latest of last word + hold, ``f0 + min_s`` and ``f0 + chars / max_cps``, capped ``gap_frames``
      before the next cue's first word and at ``f0 + max_s``; a gap under ``chain_s`` closes to ``gap_frames``.
    - With ``runtime`` (the edit's output length) every cue ends by it and starts before it: cues near the end move
      earlier (never later), keeping their gaps.
    - ``pictures`` (output times where the picture changes: B-roll in and out, ``picture_changes``): a cue never shows
      a sliver over the picture before or after its own (``align_to_pictures``).
    - A cue a person moved (``r.moved``) stands where they put it (``put_cues``).
    - Flags: ``fast`` (the shown reading speed still exceeds ``max_cps``: the speech outruns the limit), ``late`` (starts
      more than a frame after its first word), ``short`` (under ``min_s``: it gave way to the next cue or the end),
      ``moved`` (a person set its time, or it gave way to one they set)."""
    fps, g = r.fps, r.gap_frames
    fr = lambda t: frame_of(t, fps)  # noqa: E731
    min_f, max_f = math.ceil(r.min_s * fps - 1e-6), math.floor(r.max_s * fps + 1e-6)
    chain_f = round(r.chain_s * fps)
    rt = math.floor(runtime * fps + 1e-6) if runtime is not None else None
    flash_f = flash_frames(fps)
    floor_f = min(flash_f, max(1, rt)) if rt is not None else flash_f  # an edit shorter than a flash: the whole edit
    fs: list[list[int]] = []
    for i, c in enumerate(chunks):
        w0 = fr(c[0][0])
        late_f = r.allowed_delay(w0)
        if fs:
            p = fs[-1]
            if p[1] + g > w0 + late_f:  # the previous cue would push this one too late: it gives way
                p[1] = max(p[0] + flash_f, w0 + late_f - g)  # starts are >= g + flash_f apart (fit_reading): the cap holds
            f0 = max(w0, p[1] + g)
        else:
            f0 = w0
        f1 = max(fr(c[-1][1] + r.hold_s), f0 + _need_f(len(_txt(c)), r))
        if i + 1 < len(chunks):
            limit = fr(chunks[i + 1][0][0]) - g
            if limit - f1 < chain_f:  # close a small gap (chain), or stop before the next cue
                f1 = limit
        fs.append([f0, max(min(f1, f0 + max_f), f0 + min_f)])
    if rt is not None:  # end by the runtime: walk back, moving cues earlier and keeping the gaps
        nxt = rt + g
        for p in reversed(fs):
            p[1] = min(p[1], nxt - g)
            p[0] = max(0, min(p[0], p[1] - floor_f))
            p[1] = max(p[1], p[0] + 1)
            nxt = p[0]
    if pictures and r.max_late_s > 0:
        align_to_pictures(fs, [fr(c[0][0]) for c in chunks], [round(t * fps) for t in pictures], r)
    asked = [x for x in r.moved if x[0] < len(chunks)]
    by_hand = put_cues(fs, asked, rt if rt is not None else max([1, *(f1 for _, f1 in fs)]) + round(r.max_s * fps), g, flash_f)
    out = []
    for k, ((f0, f1), c) in enumerate(zip(fs, chunks)):
        chars, w0 = len(_txt(c)), fr(c[0][0])
        flags = (["late"] if f0 > w0 + 1 else []) + (["fast"] if chars * fps / (f1 - f0) > r.max_cps + 1e-9 else [])
        out.append((f0, f1, flags + (["short"] if f1 - f0 < min_f else []) + (["moved"] if k in by_hand else [])))
    return out


def put_cues(
    fs: list[list[int]], asked: Sequence[tuple[int, int | None, int | None]], end: int, gap: int, flash: int
) -> set[int]:
    """Put each ``(cue, first frame, length)`` a person asked for in place. ``fs``: ``[f0, f1]`` frames as the rules gave
    them, changed here; None keeps what the rules gave. All that was ever asked is laid on the rules' own times, so the
    result does not depend on the order it was asked in. A cue stays between its neighbours, which give way down to a
    flash; one that is moved away itself leaves its place free. ``putCues`` in ui/src/lib/captionRules.ts does the same, and
    both run the cases of tests/fixtures/put_cues.json. Returns the cues whose time changed."""
    changed: set[int] = set()
    want = {}
    for k, at, long in sorted(asked):
        f0 = fs[k][0] if at is None else at
        want[k] = (f0, max(flash, fs[k][1] - fs[k][0] if long is None else long))
    # the latest each cue can end, so that all after it still have a flash
    last = [f1 if k not in want else max(f1, sum(want[k])) for k, (_f0, f1) in enumerate(fs)]
    for k in range(len(fs) - 1, -1, -1):
        last[k] = min(last[k], last[k + 1] - flash - gap if k + 1 < len(fs) else end)
    for k, (at, n) in want.items():
        lo = fs[k - 1][0] + flash + gap if k else 0
        hi = last[k + 1] - flash - gap if k + 1 < len(fs) else end
        if hi - lo < flash:
            continue
        f0 = min(max(at, lo), hi - flash)
        f1 = min(f0 + n, hi)
        fs[k][:] = [f0, f1]
        changed.add(k)
        if k and fs[k - 1][1] > f0 - gap:
            fs[k - 1][1] = f0 - gap
            changed.add(k - 1)
        if k + 1 < len(fs) and fs[k + 1][0] < f1 + gap:
            fs[k + 1][0] = f1 + gap
            changed.add(k + 1)
    return changed


def word_steps(said: Sequence[tuple[int, int]], f0: int, f1: int) -> list[tuple[int, int, int]]:
    """``(word, from, to)`` frames of a cue on ``f0 .. f1`` that shows one word at a time (``captions.show = word``);
    ``said``: the first frame and the end of every word. A frame is reserved per word; the last ones share the final frame
    of a cue shorter than that."""
    n = len(said)
    edges = [f0, *(min(max(a, f0), f1) for a, _ in said[1:]), f1]
    for i in range(1, n):
        latest = f1 - (n - i) if n <= f1 - f0 else max(f0, f1 - 1)
        edges[i] = min(max(edges[i], edges[i - 1] + 1), latest)
    return [(i, edges[i], edges[i + 1]) for i in range(n)]


def lit_steps(
    said: Sequence[tuple[int, int]], f0: int, f1: int, moved: bool = False
) -> tuple[list[tuple[int, int, int]], dict[int, int]]:
    """``(word, from, to)`` frames of a cue on ``f0 .. f1`` whose spoken word is lit (word -1: none is), and the words that
    share the light of another. The whole line is on screen from ``f0`` to ``f1`` whatever its words do: a cue a person put
    (``moved``) before its first word is drawn unlit, one put after its words does not run through those that are over.
    ``litSteps`` in ui/src/lib/captionRules.ts does the same (tests/fixtures/player_rules.json)."""
    at = lambda f: min(max(f, f0), f1)  # noqa: E731
    edges = [f0, *(at(a) for a, _ in said[1:]), f1]
    states: list[tuple[int, int, int]] = []
    # Zero-duration tokens from a cut may share an instant. Give that group one frame
    # together so a burst of ties cannot push the following spoken word late.
    tied: dict[int, int] = {}
    cursor = f0
    for i, (a, b) in enumerate(said):
        if i in tied:
            continue
        start = max(cursor, at(a))
        if start >= f1:
            break
        if moved and i + 1 < len(said) and said[i + 1][0] <= f0:
            continue
        j = i + 1
        while j < len(said) and at(said[j][0]) == start and at(said[j][1]) == start and at(b) == start:
            tied[j] = i
            j += 1
        # the light stays on its word until the next one starts, or until the cue goes: it never blinks out
        stop = max(start + 1, edges[j])
        if cursor < start:
            states.append((-1, cursor, start))
        states.append((i, start, stop))
        cursor = stop
    if not states and f1 > f0:
        states.append((-1, f0, f1))
    return states, tied


def cue_times(
    chunks: list[list[list]],
    r: Reading = Reading(),  # noqa: B008
    runtime: float | None = None,
    pictures: Sequence[float] = (),
) -> list[tuple[float, float, list[str]]]:
    """``(t0, t1, flags)`` per chunk in output seconds (millisecond-rounded frame edges of ``cue_frames``)."""
    return [(round(f0 / r.fps, 3), round(f1 / r.fps, 3), fl) for f0, f1, fl in cue_frames(chunks, r, runtime, pictures)]


PICTURE_SLIVER_S = 0.35  # a cue showing this little of its time over another picture is moved off it


def picture_changes(spans: Sequence[dict]) -> list[float]:
    """Output times where the picture changes because of B-roll (``broll.json`` spans): each span's start and end, at
    the middle of its crossfade (``fade_in`` / ``fade_out``, else ``fade``), once per instant."""
    out: set[float] = set()
    for b in spans:
        fade = float(b.get("fade") or 0.0)
        fin, fout = float(b.get("fade_in", fade) or 0.0), float(b.get("fade_out", fade) or 0.0)
        out.add(round(float(b["out0"]) + fin / 2, 4))
        out.add(round(float(b["out1"]) - fout / 2, 4))
    return sorted(out)


def picture_slivers(
    cues: Sequence[tuple[float, float]], pictures: Sequence[float], tol: float = 0.02
) -> list[tuple[int, float, float]]:
    """``(cue, change, sliver)`` for every cue ``(t0, t1)`` that a picture change splits by more than ``tol`` (a frame
    edge rounding: cue times are frame edges in whole milliseconds), ``sliver`` the shorter of its two parts (seconds):
    the time the caption shows over a picture it does not belong to."""
    out = []
    for k, (t0, t1) in enumerate(cues):
        for b in pictures:
            if t0 + tol < b < t1 - tol:
                out.append((k, b, round(min(b - t0, t1 - b), 4)))
    return out


def align_to_pictures(fs: list[list[int]], w0s: Sequence[int], changes: Sequence[int], r: Reading) -> None:
    """Move cue edges (``fs``: ``[f0, f1]`` frames, in place) onto the picture changes they nearly meet, so a caption
    never shows a few frames over the next or the previous picture (a phrase about the next B-roll over the last one).
    A change at most ``PICTURE_SLIVER_S`` after a cue starts delays the cue to the change, when that keeps it within
    ``max_late_s`` of its first word (``w0s``) and leaves it a flash or more; the cue before, when it ran back to back,
    runs on to the change (less the gap). Otherwise a change at most ``PICTURE_SLIVER_S`` before a cue ends ends it
    there, when it keeps a flash or more. A cue that spans a change with more than that on both sides stays: it covers
    both pictures as a phrase. Order and gaps between cues are kept."""
    fps, g = r.fps, r.gap_frames
    sliver = math.floor(PICTURE_SLIVER_S * fps + 1e-6)
    flash_f = flash_frames(fps)
    for b in changes:
        for k, p in enumerate(fs):
            if not p[0] < b < p[1]:
                continue
            head, tail = b - p[0], p[1] - b
            if head <= sliver and b <= w0s[k] + r.allowed_delay(w0s[k]) and tail >= flash_f:
                if k and fs[k - 1][1] >= p[0] - g:  # back to back: the cue before keeps its picture to the change
                    fs[k - 1][1] = max(fs[k - 1][1], b - g)
                p[0] = b
            elif tail <= sliver and head >= flash_f:
                p[1] = b
            break


def picture_tails(
    chunks: list[list[list]],
    r: Reading,
    runtime: float | None,
    pictures: Sequence[float],
    frs: Sequence[Sequence],
) -> dict[int, tuple[int, int]]:
    """``{cue: (f0, f1)}``: the frames after a picture change that ``align_to_pictures`` cut a cue short at while its
    last word was still being said. The caption does not blank there: the same line goes on over the new picture
    (``build_subs`` splits the event at the change) and the last word stays lit to where the cue would have ended
    unaligned, at most ``gap_frames`` before the next cue."""
    if not pictures:
        return {}
    fps, g = r.fps, r.gap_frames
    free = cue_frames(chunks, r, runtime, ())
    changes = {round(t * fps) for t in pictures}
    out: dict[int, tuple[int, int]] = {}
    for k, (c, (_f0, f1, _fl)) in enumerate(zip(chunks, frs)):
        b = f1
        if b not in changes or frame_of(c[-1][1], fps) <= b or "moved" in _fl:
            continue
        end = free[k][1]
        if k + 1 < len(frs):
            end = min(end, frs[k + 1][0] - g)
        if end > b:
            out[k] = (b, end)
    return out


def cue_records(
    chunks: list[list[list]],
    src_idx: list[int],
    max_chars: int,
    lines: int,
    rules: Reading = Reading(),  # noqa: B008
    runtime: float | None = None,
    spans: list[tuple] | None = None,
    accent: dict | None = None,
    pictures: Sequence[float] = (),
    asked: Sequence[tuple[list[list], dict | None]] = (),
) -> list[dict]:
    """One record per cue for ``captions.json``: output ``t0``/``t1``, the shown ``text`` (rows joined by a newline),
    ``word_t0`` (the first word's output start, for qa's lateness check) and ``w0``/``w1``, the first and last source
    word (``words.json`` ``i``), which the review pack anchors on; ``flags`` (``fast``, ``late``, ``short``) when a
    reading rule could not be met. ``spans`` (from ``apply_overrides``) gives each chunk its source words when
    overrides changed the chunks. ``accent`` (the ``[captions]`` keys) adds ``accents``, the cue's words that
    ``captions.accent_numbers`` / ``accent_words`` paint, when there are any. ``asked``: each cue as it was planned and what
    a person asked of it (``apply_overrides``). From it come ``said_t0``, when the first word is said that a new text leaves
    out, ``row``, the ``t`` the change is written under when that is another word's, ``written``, the text somebody wrote for it, ``set``, the start and the length asked for
    (a cue that only gives way to another has none), and ``long``, the length (s) the cue
    would have with room for it, when it shows for another."""
    spans = spans if spans is not None else chunk_spans(chunks, src_idx)
    out = []
    free = cue_times(chunks, replace(rules, moved=()), runtime, pictures) if rules.moved else []
    holds = {k: long / rules.fps for k, _, long in rules.moved if long is not None}
    times = cue_times(chunks, rules, runtime, pictures)
    for k, (c, (t0, t1, flags), (w0, w1)) in enumerate(zip(chunks, times, spans)):
        rows = split_lines(c, int(max_chars), int(lines))
        rec = {
            "t0": t0,
            "t1": t1,
            "text": "\n".join(" ".join(x[2] for x in ln) for ln in rows),
            "word_t0": c[0][0],
            "w0": w0,
            "w1": w1,
        }
        if flags:
            rec["flags"] = flags
        marks = accent_marks([x for ln in rows for x in ln], accent) if accent else set()
        if marks:
            rec["accents"] = sorted(marks)
        if k < len(asked):
            planned, ask = asked[k]
            if planned[0][0] != c[0][0]:
                rec["said_t0"] = planned[0][0]
            if ask:
                rec["row"] = ask["row"]
                if "written" in ask:
                    rec["written"] = ask["written"]
                if by_hand := {n: ask[n] for n in ("shift", "hold") if n in ask}:
                    rec["set"] = by_hand
        if free and abs((long := holds.get(k, free[k][1] - free[k][0])) - (t1 - t0)) > 0.5 / rules.fps:
            rec["long"] = round(long, 3)
        out.append(rec)
    return out


def moved_cues(planned: Sequence[list[list]], asks: Sequence[dict | None], fps: float) -> tuple:
    """``Reading.moved`` for what a person asked of the cues as they were planned: a start counts from the first word that
    was planned, also when a new text leaves that word out; a hidden cue takes no place."""
    out, k = [], 0
    for c, a in zip(planned, asks):
        if a and a.get("hide"):
            continue
        if a and ("shift" in a or "hold" in a):
            at = round((float(c[0][0]) + float(a["shift"])) * fps) if "shift" in a else None
            out.append((k, at, round(float(a["hold"]) * fps) if "hold" in a else None))
        k += 1
    return tuple(out)


def laid_cues(
    planned: Sequence[list[list]],
    spans: Sequence[tuple],
    asks: Sequence[dict | None],
    words: list[dict],
    C: dict,
    placed: list[dict] | None = None,
) -> list[dict]:
    """The cues as they were planned, before what a person asked of them, and what that is: the studio lays a new change on
    the same data by the same rules (ui/src/lib/captionRules.ts). ``src`` / ``to``: the take times of the first and last
    word; ``rows``: how many words stand in each row; ``marks``: the words in the accent colour;
    ``plain``: no word of it is coloured, the picture under it has that colour (``plain_words``)."""
    start = {int(w.get("i", k)): float(w["t0"]) for k, w in enumerate(words)}
    marked = highlight_mode(C) in ("keywords", "both")
    out, k = [], 0
    for c, (w0, w1), a in zip(planned, spans, asks):
        shown = not (a and a.get("hide"))
        wrap = (placed[k].get("wrap") if shown and placed and k < len(placed) else None) or int(C["max_chars"])
        plain = bool(shown and placed and k < len(placed) and placed[k].get("highlight") == "plain")
        k += shown
        rows = [len(r) for r in split_lines(c, wrap, int(C["lines"]))]
        out.append(
            {"src": start.get(w0), "to": start.get(w1), "w": [w0, w1], "words": [list(w[:3]) for w in c]}
            | ({"rows": rows} if len(rows) > 1 else {})
            | ({"wrap": wrap} if wrap != int(C["max_chars"]) else {})
            | ({"marks": sorted(marks)} if marked and (marks := accent_marks(c, C)) else {})
            | ({"plain": True} if plain else {})
            | ({"ask": {n: v for n, v in a.items() if n not in ("row", "written")}} if a else {})
        )
    return out


def left_cues(
    words: list[dict],
    sentences: Sequence[dict],
    shown: set[int],
    edl: dict,
    C: dict,
    rules: Reading,
    lang: str = "en",
    listed: Sequence[str] = (),
    seen: Sequence[str] = (),
    overrides: Sequence[dict] = (),
    narrow: Callable[[str], int | None] = lambda _text: None,
) -> list[dict]:
    """The captions every sentence that is out of the edit would have, for the studio to show when it is brought back
    (#1104): ``{sid, src0, src1, cues}``, the words of the cues in take time. They are made as the edit's own are.
    ``overrides``: what a person set on them before. ``narrow``: how much a line is squeezed to fit (``squeeze``)."""
    by_i = {int(w.get("i", k)): w for k, w in enumerate(words)}
    tidy = "caption_dropped_words" in edl or "trimmed_words" in edl  # the cut takes fillers out, or writes none
    out = []
    for s in sentences:
        if "w0" not in s or any(i in shown for i in range(int(s["w0"]), int(s["w1"]) + 1)):
            continue
        own = [i for i in range(int(s["w0"]), int(s["w1"]) + 1) if i in by_i and not by_i[i].get("unheard")]
        own = [i for i in own if not tidy or not trims_mod.is_filler(by_i[i]["w"], lang)]
        if not own:
            continue
        ow = [[float(by_i[i]["t0"]), float(by_i[i]["t1"]), str(by_i[i]["w"])] for i in own]
        last = ow[-1][2]
        correct(ow, own, listed, seen)
        _punctuate(ow)
        if ow[-1][2] == last + ".":  # it is not the end of the video
            ow[-1][2] = last
        if lang == "en":
            settle_capitals(ow, (), [*listed, *seen])
            remove_pause_commas(ow)
        chunks = chunk_words(ow, int(C["max_chars"]), int(C["lines"]), replace(rules, restart_frames=frozenset(), moved=()))
        spans, asks = chunk_spans(chunks, own), []
        said = [{**by_i[i], "i": i} for i in own]  # its own words: a long recording has thousands of these sentences
        apply_overrides(chunks, own, said, list(overrides), spans=spans, asks=asks)  # set before it went out
        out.append(
            {
                "sid": int(s["id"]),
                "src0": float(s["t0"]),
                "src1": float(s["t1"]),
                "cues": [
                    cue | ({"narrow": n} if (n := narrow(_txt(c))) else {})
                    for cue, c in zip(laid_cues(chunks, spans, asks, said, C), chunks)
                ],
            }
        )
    return out


def chunk_spans(chunks: list[list[list]], src_idx: list[int]) -> list[tuple[int | None, int | None]]:
    """``(w0, w1)`` per chunk: the first and last source word (``words.json`` ``i``) behind it."""
    out, k = [], 0
    for c in chunks:
        out.append((src_idx[k] if k < len(src_idx) else None, src_idx[k + len(c) - 1] if k + len(c) - 1 < len(src_idx) else None))
        k += len(c)
    return out


def clean_caption_chunks(
    chunks: list[list[list]],
    src_idx: list[int],
    words: list[dict],
    *,
    lang: str = "en",
    overrides: list[dict] | None = None,
    cuts: Sequence[float] = (),
    veto: set[int] | frozenset[int] = frozenset(),
) -> tuple[list[list[list]], list[tuple[int | None, int | None]]]:
    """Conservatively collapse English function-word stutters, retaining each cue's original source span.

    The two tokens must be adjacent in the source and in one cue and sentence, punctuation-free, at most 0.3 seconds
    apart and separated by no edit cut. Only :data:`CLEAN_REPEAT_WORDS` may collapse. Other words and languages stay
    verbatim, as does a cue protected by an explicit caption text override.
    """
    spans = chunk_spans(chunks, src_idx)
    from ..review_pack import ms  # noqa: PLC0415

    by_i = {int(w.get("i", k)): w for k, w in enumerate(words)}
    override_starts = {ms(float(o["t"])) for o in overrides or [] if o.get("text") is not None}
    english = (lang or "").split("-")[0].lower() == "en"
    out: list[list[list]] = []
    at = 0
    for chunk, span in zip(chunks, spans):
        indices = src_idx[at : at + len(chunk)]
        at += len(chunk)
        protected = span[0] in by_i and ms(float(by_i[span[0]]["t0"])) in override_starts
        cleaned: list[list] = []
        previous: list | None = None
        previous_i: int | None = None
        for token, source_i in zip(chunk, indices):
            n = trims_mod.norm(token[2])
            repeated = (
                english
                and not protected
                and previous is not None
                and previous_i is not None
                and previous_i not in veto
                and source_i not in veto
                and source_i == previous_i + 1
                and n in CLEAN_REPEAT_WORDS
                and n == trims_mod.norm(previous[2])
                and not (_has_punctuation(previous[2]) or _has_punctuation(token[2]))
                and token[0] - previous[1] <= CLEAN_REPEAT_MAX_GAP + EPS_T
                and not any((previous[0] + previous[1]) / 2 < cut <= (token[0] + token[1]) / 2 for cut in cuts)
            )
            if repeated:
                cleaned[-1] = token
                previous = token
                previous_i = source_i
                continue
            cleaned.append(token)
            if _ends_sentence(token[2]) or not n or _has_punctuation(token[2]):
                previous = None
                previous_i = None
            else:
                previous = token
                previous_i = source_i
        out.append(cleaned)
    return out, spans


def _words_left(toks: list[str], old: list[str]) -> list[int] | None:
    """Which words of ``old`` the text ``toks`` still has, when it only leaves some out."""
    at, k = [], 0
    for tok in toks:
        while k < len(old) and bare(old[k]) != bare(tok):
            k += 1
        if k == len(old):
            return None
        at.append(k)
        k += 1
    return at


def apply_overrides(
    chunks: list[list[list]],
    src_idx: list[int],
    words: list[dict],
    overrides: list[dict],
    legacy_src_idx: list[int] | None = None,
    spans: list[tuple] | None = None,
    legacy_spans: list[tuple] | None = None,
    asks: list[dict | None] | None = None,
    gone: Collection[int] = (),
) -> tuple[list[list[list]], list[tuple]]:
    """edits.json ``captions`` (``{t, text?, hide?}``) applied to the chunks. An override matches the cue whose first
    source word starts at take time ``t`` (to the millisecond, as the review pack's caption ``src``). ``hide`` drops
    the cue; ``text`` replaces its words, so the ASS, SRT/VTT, the lint and the cue list agree. The cue keeps its source span (``w0``/``w1``): its review-pack id
    stays, its rev changes. ``legacy_src_idx`` accepts overrides saved before trimmed words were removed from source
    ranges; the corrected anchor always wins. Words the text only leaves out go, and the others keep their times; with
    another number of words they are spread evenly over the cue's span. An override whose first word is out of the edit goes
    to the cue that shows the rest of its words (``caption_edits.whose``), and its text loses what it says for the source
    words ``gone``. ``asks`` takes, for every chunk given, what is asked of it (``text``, ``hide``, ``shift``, ``hold``, and
    ``row``, the ``t`` it is written under) or None. Returns the chunks and their spans (for ``cue_records``)."""
    spans = spans if spans is not None else chunk_spans(chunks, src_idx)
    if not overrides:
        if asks is not None:
            asks.extend([None] * len(chunks))
        return chunks, spans
    from ..caption_edits import outside, text_left, whose  # noqa: PLC0415
    from ..review_pack import ms  # noqa: PLC0415

    start = {int(w.get("i", k)): ms(float(w["t0"])) for k, w in enumerate(words)}
    by_t = {ms(float(o["t"])): o for o in overrides}
    legacy_spans = (
        legacy_spans
        if legacy_spans is not None
        else chunk_spans(chunks, legacy_src_idx)
        if legacy_src_idx is not None
        else [(None, None)] * len(chunks)
    )
    corrected_t = {start[sp[0]] for sp in spans if sp[0] in start}
    found: list[dict | None] = []
    for sp, old_sp in zip(spans, legacy_spans):
        o = by_t.get(start.get(sp[0])) if sp[0] is not None else None
        old_t = start.get(old_sp[0]) if old_sp[0] is not None else None
        if o is None and old_t not in corrected_t:
            o = by_t.get(old_t)
        found.append(o)
    said = sorted((int(w.get("i", k)), ms(float(w["t0"])), str(w["w"])) for k, w in enumerate(words) if not w.get("unheard"))
    at_word = [start.get(i) for i in src_idx] if len(src_idx) == sum(map(len, chunks)) else []
    out_c, out_s = [], []
    n = 0
    for c, sp, o in zip(chunks, spans, whose(spans, start, overrides, found)):
        here, n = at_word[n : n + len(c)], n + len(c)
        if o is None:
            if asks is not None:
                asks.append(None)
            out_c.append(c)
            out_s.append(sp)
            continue
        text = str(o.get("text") or "")
        if text and o.get("to") is not None:
            own = [(i, w) for i, t, w in said if ms(float(o["t"])) <= t <= ms(float(o["to"]))]
            if out := {k for k, (i, _) in enumerate(own) if i in gone}:
                text = text_left(text, [w for _, w in own], out)
        # words the text was not written for (one put back beside them) are said as they are
        first, last, toks = 0, len(c), text.split()
        if text and here and o.get("to") is not None:
            first, last = outside(here, ms(float(o["t"])), ms(float(o["to"])))
        if first or last < len(c):
            text = " ".join([*(str(w[2]) for w in c[:first]), text, *(str(w[2]) for w in c[last:])])
        if asks is not None:
            asks.append(
                {k: o[k] for k in ("hide", "shift", "hold") if k in o}
                | ({"text": text} if text else {})
                | {"row": float(o["t"])}
                | ({"written": str(o["text"])} if o.get("text") else {})
            )
        if o.get("hide"):
            continue
        if text:
            before, c, after = c[:first], c[first:last], c[last:]
            if len(toks) == len(c):
                c = [[w[0], w[1], tok] for w, tok in zip(c, toks)]
            elif (kept := _words_left(toks, [str(w[2]) for w in c])) is not None:
                c = [[*c[k][:2], tok] for k, tok in zip(kept, toks)]
            else:
                a, b = float(c[0][0]), float(c[-1][1])
                d = (b - a) / len(toks)
                c = [
                    [round(a + i * d, 3), round(a + (i + 1) * d, 3) if i + 1 < len(toks) else b, tok]
                    for i, tok in enumerate(toks)
                ]
            c = [*before, *c, *after]
        out_c.append(c)
        out_s.append(sp)
    return out_c, out_s


def chunk_words(
    words: list[list],
    max_chars: int = 32,
    lines: int = 1,
    rules: Reading = Reading(),  # noqa: B008
    cuts: Sequence[float] = (),
    runtime: float | None = None,
    starts: Collection[int] = (),
) -> list[list[list]]:
    """Readable chunks of output words: phrase rules (no row longer than ``max_chars`` unless it is one word), then the
    reading rules (``fit_reading``; ``cuts`` are the output times of the joins between pieces, ``runtime`` the edit's
    output length).

    A sentence start is a hard break: after a full stop, at a capitalised opener the recogniser left without one
    (``opens_sentence``) and at ``starts`` (indices into ``words`` where the transcript starts a sentence, such as one
    it ended on a long pause the cut has since shortened). No later step joins two sentences into one cue unless the
    cue could not be shown otherwise (``fit_reading``)."""
    txt = lambda c: " ".join(x[2] for x in c)
    # a pause across a cut is the editor's, not the speaker's: it ends a phrase only past MERGE_GAP (a silence left in
    # the edit), so trimming a tight cut by a frame cannot regroup the rest of the sentence (review-pack caption ids)
    cut_between = lambda a, b: any((a[0] + a[1]) / 2 < c <= (b[0] + b[1]) / 2 for c in cuts)  # noqa: E731
    ok = lambda c: fits(c, max_chars, lines)  # noqa: E731
    chunks: list[list[list]] = []
    cur: list[list] = []
    fits_one = lambda c: ok(c) and not _too_long(c, rules)  # noqa: E731
    cased = cased_transcript(words)
    opens = {_wk(words[k]) for k in range(1, len(words)) if k in starts or opens_sentence(words[k - 1], words[k], cased)}
    opener = lambda w: w is not None and _wk(w) in opens  # noqa: E731
    # a dangling word before a sentence start stays put ("effects but | And people"), unless it is a restart ("and
    # And"), which goes with the sentence it restarts
    keep = lambda w, nxt: opener(nxt) and not _restart(w, nxt)  # noqa: E731

    def flush(nxt: list | None) -> None:
        nonlocal cur
        parts = _phrase_split(cur, fits_one, cut_between)
        carry: list[list] = []
        last = parts[-1]
        # a dangling function word at the end of a hard break (sentence end, pause) belongs to the next cue
        while (
            len(last) > 1
            and nxt is not None
            and bare(last[-1][2]) in DANGLING
            and not _ends_sentence(last[-1][2])
            and not keep(last[-1], carry[0] if carry else nxt)
        ):
            carry.insert(0, last.pop())
        chunks.extend(parts)
        cur = carry

    for i, w in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else None
        cur.append(w)
        # hard breaks: a sentence end or a pause. Commas, semicolons and colons are only the preferred places to split
        # a run that does not fit, so a short sentence stays one cue.
        if (
            nxt is None
            or _ends_sentence(w[2])
            or opener(nxt)
            or (nxt[0] - w[1] > (MERGE_GAP if cut_between(w, nxt) else rules.pause_s) + EPS_T)
        ):
            flush(nxt)
    if cur:
        chunks.append(cur)
    weak_chunk = lambda c: all(bare(x[2]) in STOP for x in c) or len(txt(c)) < 9  # noqa: E731
    k = 0
    while k < len(chunks):  # weak chunks ("And", "I have") join a neighbour when it still fits
        c = chunks[k]
        weak = weak_chunk(c)
        joins_next = (
            weak
            and not _ends_sentence(c[-1][2])
            and k + 1 < len(chunks)
            and not opener(chunks[k + 1][0])
            and chunks[k + 1][0][0] - c[-1][1] <= MERGE_GAP + EPS_T
        )
        if joins_next and ok(c + chunks[k + 1]):
            chunks[k + 1] = c + chunks[k + 1]
            chunks.pop(k)
            continue
        joins_prev = weak and k > 0 and not _ends_sentence(chunks[k - 1][-1][2]) and not opener(c[0])
        if joins_prev and ok(chunks[k - 1] + c):
            chunks[k - 1] += c
            chunks.pop(k)
            continue
        # too long to join whole: the pair is re-split at its best phrase break, so the fragment ("We" before "have been
        # juicing the climate, with our fossil fuel emissions,") reads with the words it belongs to instead of flashing
        # alone (#197)
        if joins_next and (parts := _absorb(c + chunks[k + 1], len(c), fits_one, cut_between, weak_chunk)):
            chunks[k : k + 2] = parts
            k += 1
            continue
        if joins_prev and (parts := _absorb(chunks[k - 1] + c, -len(c), fits_one, cut_between, weak_chunk)):
            chunks[k - 1 : k + 1] = parts
            continue
        k += 1
    for k in range(len(chunks) - 1):  # hard rule: never end on a function word
        while (
            len(chunks[k]) > 1
            and bare(chunks[k][-1][2]) in DANGLING
            and not _ends_sentence(chunks[k][-1][2])
            and not keep(chunks[k][-1], chunks[k + 1][0])
        ):
            chunks[k + 1].insert(0, chunks[k].pop())
    chunks = [c for c in chunks if c]
    out = []
    for c in chunks:  # re-split anything that grew past the lines, at the best non-function-word point
        while not ok(c):
            fit = [j for j in range(1, len(c)) if ok(c[:j])]
            good = [j for j in fit if _clean_break(c, j)] or [j for j in fit if bare(c[j - 1][2]) not in DANGLING] or fit or [1]
            j = max(good, key=lambda j: (bool(re.search(r"[,;:]$", c[j - 1][2])), j))
            out.append(c[:j])
            c = c[j:]
        out.append(c)
    out = fit_reading(out, max_chars, lines, rules, cuts, runtime, opens)
    if lines == 1 and rules.max_late_s == 0:
        # A singleton inside a phrase can borrow words from either side. Keep sentence, pause and edit edges.
        i = 0
        while i < len(out):
            if len(out[i]) != 1:
                i += 1
                continue
            options = []
            for k in (i - 1, i):
                if k < 0 or k + 1 >= len(out):
                    continue
                a, b = out[k : k + 2]
                if (
                    _ends_sentence(a[-1][2])
                    or opener(b[0])
                    or cut_between(a[-1], b[0])
                    or b[0][0] - a[-1][1] > rules.pause_s + EPS_T
                ):
                    continue
                pair = a + b
                for j in range(2, len(pair) - 1):
                    left, right = pair[:j], pair[j:]
                    if fits_one(left) and fits_one(right) and _clean_break(pair, j):
                        options.append(((0, abs(len(left) - len(right))), k, [left, right]))
                if not _too_long(pair, rules):
                    options.append(((1, len(_txt(pair))), k, [pair]))
            if options:
                _, k, parts = min(options, key=lambda o: o[0])
                out[k : k + 2] = parts
                i = k + len(parts)
            else:
                i += 1
        _merge_unshowable(out, rules, runtime, max_chars, 1)
    return out


def split_lines(c: list[list], max_chars: int, lines: int) -> list[list[list]]:
    """Rows of a chunk: one, or (``lines`` = 2) the balanced split that keeps both rows within ``max_chars``, never
    ending the first row on a function word when another split fits. Only multi-line mode can add rows for a forced merge."""
    ok = lambda rs: all(len(_txt(r)) <= max_chars or len(r) == 1 for r in rs)  # noqa: E731  (a lone long word is kept)
    rows = _split_rows(c, max_chars, lines)
    if lines == 1 or len(c) < 2 or ok(rows):
        return rows
    for n in range(max(lines, 1) + 1, len(c) + 1):
        wrapped = _balanced_rows(c, n)
        if ok(wrapped):
            return wrapped
    return rows


def _balanced_rows(c: list[list], n: int) -> list[list[list]]:
    """``c`` in ``n`` contiguous rows with the shortest longest row (dynamic programming over the split points)."""
    L = [len(x[2]) for x in c]
    width = lambda i, j: sum(L[i:j]) + (j - i - 1)  # noqa: E731
    best: dict[tuple[int, int], tuple[int, list[int]]] = {}

    def go(i: int, k: int) -> tuple[int, list[int]]:  # rows for c[i:] in k rows
        if (i, k) in best:
            return best[(i, k)]
        if k == 1:
            res = (width(i, len(c)), [])
        else:
            res = min(((max(width(i, j), go(j, k - 1)[0]), [j, *go(j, k - 1)[1]]) for j in range(i + 1, len(c) - k + 2)))
        best[(i, k)] = res
        return res

    cuts = [0, *go(0, n)[1], len(c)]
    return [c[a:b] for a, b in zip(cuts, cuts[1:])]


def _split_rows(c: list[list], max_chars: int, lines: int) -> list[list[list]]:
    if lines < 2 or len(" ".join(x[2] for x in c)) <= max_chars or len(c) < 2:
        return [c]
    best = None
    for k in range(1, len(c)):
        a, b = len(" ".join(x[2] for x in c[:k])), len(" ".join(x[2] for x in c[k:]))
        key = (
            max(a, b) > max_chars,
            _break_cost(c, k),
            _tier(c[k - 1]) == 0,
            max(a, b),
        )
        if best is None or key < best[0]:
            best = (key, k)
    k = best[1] if best else len(c) // 2
    return [c[:k], c[k:]]


def cue_end(chunks: list[list[list]], i: int, rules: Reading = Reading()) -> float:  # noqa: B008
    """The end of cue ``i`` under the reading rules (``cue_times``)."""
    return cue_times(chunks, rules)[i][1]


UNMEASURED_W = 0.75  # a letter's width as a share of the font size when the font cannot be measured


def _color(hexs: str, alpha: int = 0) -> pysubs2.Color:
    h = hexs.lstrip("#")
    return pysubs2.Color(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _caption_family(captions: dict, brand: dict) -> str:
    return str(brand.get("font") or captions.get("font") or "Inter")


def row_width(C: dict, B: dict, text: str, fs: float, *, bold: bool | None = None) -> float:
    """The width in px of ``text`` drawn at ASS font size ``fs`` in the captions' font; when that font cannot be
    measured, a generous width per letter."""
    heavy = bool(C.get("bold", False)) if bold is None else bold
    measure = text_measurer(_caption_family(C, B), heavy, str(B.get("font_dir") or ""))
    return measure(text, fs) if measure else len(text) * fs * UNMEASURED_W


def fitted_size(width: float, room: float, fs: int) -> int:
    """The font size at which text ``width`` px wide at ``fs`` fits ``room``; ``fs`` when it already does."""
    return fs if width <= room else max(1, math.floor(fs * room / width))


def build_emphasis_subs(
    cards: list[dict], ctx_cfg: dict, W: int, H: int, placed: list[dict] | None = None, cx: int | None = None
) -> pysubs2.SSAFile:
    """Opaque-backed lower-third emphasis cards. Bundled OFL Inter Bold is the heavy squared fallback; a configured
    brand font takes precedence. Exactly one word receives the brand accent.
    With ``emphasis_build`` each word starts a new cumulative state at that edited word's start time."""
    C, B = ctx_cfg["captions"], ctx_cfg["brand"]
    subs = pysubs2.SSAFile()
    subs.info.update({"PlayResX": str(W), "PlayResY": str(H), "WrapStyle": "2", "ScaledBorderAndShadow": "yes"})
    fs = max(22, int(round(H * max(0.065, float(C.get("emphasis_size", max(0.065, float(C.get("size", 0.05)) * 1.35)))))))
    st = pysubs2.SSAStyle(
        fontname=_caption_family(C, B),
        fontsize=fs,
        primarycolor=_color(B.get("text_color") or "#FFFFFF"),
        outlinecolor=_color(B.get("outline_color") or "#101010"),
        backcolor=_color("#101010"),
        bold=True,
        borderstyle=3,
        outline=max(4.0, round(fs * 0.20, 1)),
        shadow=0,
        alignment=pysubs2.Alignment.BOTTOM_CENTER,
        marginl=0,
        marginr=0,
        marginv=0,
    )
    subs.styles["Emphasis"] = st
    default_y = float(C.get("emphasis_position", min(float(C.get("position", 0.915)), 0.86)))

    def pos(k: int) -> str:
        baseline = float(placed[k]["baseline"]) if placed else default_y
        x = int(W * float(placed[k].get("cx", 0.5))) if placed and cx is None else W // 2 if cx is None else cx
        scale = float(placed[k].get("scale", 1.0)) if placed else 1.0
        size = "" if scale == 1.0 else f"\\fs{max(1, round(fs * scale))}\\bord{max(1.0, round(st.outline * scale, 1))}"
        return f"{{\\an2\\pos({x},{int(H * baseline)})\\blur{max(1.0, round(fs * 0.045, 1))}{size}}}"

    ass_c = lambda h: f"&H00{h[4:6]}{h[2:4]}{h[0:2]}&"  # noqa: E731  (ASS colours are BGR)
    accent = ass_c((B.get("accent_color") or EMPHASIS_ACCENT).lstrip("#"))
    text = ass_c((B.get("text_color") or "#FFFFFF").lstrip("#"))
    esc = lambda s: str(s).replace("{", "(").replace("}", ")").replace("\\", "/")  # noqa: E731

    def shown(card: dict, n: int) -> str:
        parts = []
        accent_i = max(0, min(len(card["words"]) - 1, int(card.get("accent_i", 0))))
        for i, w in enumerate(card["words"][:n]):
            word = esc(str(w[2]).upper())
            parts.append(f"{{\\1c{accent}}}{word}{{\\1c{text}}}" if i == accent_i else word)
        return " ".join(parts)

    for k, card in enumerate(cards):
        ws = card["words"]
        if not ws:
            continue
        if not C.get("emphasis_build", False):
            subs.append(
                pysubs2.SSAEvent(
                    start=round(float(card["t0"]) * 1000),
                    end=round(float(card["t1"]) * 1000),
                    style="Emphasis",
                    text=pos(k) + "{\\fad(100,100)}" + shown(card, len(ws)),
                )
            )
            continue
        for i, w in enumerate(ws):
            start = float(card["t0"]) if i == 0 else float(w[0])
            end = float(ws[i + 1][0]) if i + 1 < len(ws) else float(card["t1"])
            if end <= start:
                continue
            subs.append(
                pysubs2.SSAEvent(
                    start=round(start * 1000),
                    end=round(end * 1000),
                    style="Emphasis",
                    text=pos(k)
                    + (
                        "{\\fad(100,100)}"
                        if len(ws) == 1
                        else "{\\fad(100,0)}"
                        if i == 0
                        else "{\\fad(0,100)}"
                        if i == len(ws) - 1
                        else ""
                    )
                    + shown(card, i + 1),
                )
            )
    return subs


NUMBER_WORDS = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion "
    "trillion half".split()
)


def _bare(word: str) -> str:
    return re.sub(r"[^\w%°.]+", "", str(word).casefold()).strip(".")


def accent_marks(words: Sequence[Sequence], C: dict) -> set[int]:
    """Indices of the cue's words that ``captions.accent_numbers`` (a word with a digit, or a number word) and
    ``captions.accent_words`` (whole phrases, case-insensitive, matched inside the cue) paint in the accent colour."""
    toks = [_bare(w[2]) for w in words]
    marks: set[int] = set()
    if C.get("accent_numbers", False):
        marks |= {i for i, t in enumerate(toks) if any(ch.isdigit() for ch in t) or t in NUMBER_WORDS}
    for phrase in C.get("accent_words") or []:
        want = [_bare(x) for x in str(phrase).split() if _bare(x)]
        n = len(want)
        for i in range(len(toks) - n + 1):
            if n and toks[i : i + n] == want:
                marks |= set(range(i, i + n))
    return marks


HIGHLIGHTS = ("spoken", "keywords", "both", "none")
ANIMATIONS = ("none", "fade", "pop", "bounce", "rise")


def display_case(chunks: list[list[list]], C: dict) -> list[list[list]]:
    """The burned-in text in ``captions.case`` (upper or lower; the cue files keep the words as spoken)."""
    case = str(C.get("case") or "as_spoken")
    if case not in ("upper", "lower"):
        return chunks
    f = str.upper if case == "upper" else str.lower
    return [[[*w[:2], f(str(w[2])), *w[3:]] for w in c] for c in chunks]


def entrance(C: dict, x: int, y: int, fs: int) -> tuple[str, int]:
    """A caption's entrance (``captions.animate``) drawn at ``\\pos(x, y)`` (bottom centre): (ASS override tags, fade-in
    ms; 0 = the default). fade = a slow 250 ms fade-in; pop = from 80 % scale to full in 120 ms; bounce = from 70 %
    past full (112 %) and back in 220 ms; rise = up from 0.6 font sizes lower over 180 ms while it fades in. The
    baseline it settles on is the placed one. none: no tags (the 80 ms block fades stay)."""
    anim = str(C.get("animate") or "none")
    if anim == "fade":
        return "", 250
    if anim == "pop":
        return "\\fscx80\\fscy80\\t(0,120,\\fscx100\\fscy100)", 0
    if anim == "bounce":
        return "\\fscx70\\fscy70\\t(0,110,\\fscx112\\fscy112)\\t(110,220,\\fscx100\\fscy100)", 0
    if anim == "rise":
        return f"\\move({x},{y + round(0.6 * fs)},{x},{y},0,180)", 180
    return "", 0


def highlight_mode(C: dict) -> str:
    """What the running captions emphasise: ``spoken`` (the active word follows the speech), ``keywords`` (the
    ``accent_numbers`` / ``accent_words`` marks), ``both`` or ``none``. ``captions.highlight`` wins when set; ``auto`` (or an
    older config without it) follows ``captions.style``: highlight -> spoken, clean -> keywords."""
    h = str(C.get("highlight") or "auto")
    if h in HIGHLIGHTS:
        return h
    return "spoken" if C.get("style") == "highlight" else "keywords"


def relative_luminance(hexs: str) -> float:
    h = hexs.lstrip("#")
    return sum(w * scrim_mod._lum(int(h[i : i + 2], 16)) for i, w in zip((0, 2, 4), (0.2126, 0.7152, 0.0722)))


def _oklab(hexs: str) -> tuple[float, float, float]:
    l, a, b = (float(v) for v in oklab(rgb_of(hexs)))
    return l, a, b


def active_colour(brand: dict) -> str:
    """The brand accent, or the nearest lightness of its hue that is bright on the opaque edge (4.5:1) and plainly another
    colour than the text. Not a brightness contrast with the text: next to white that turns every yellow into mustard."""
    accent = brand.get("accent_color") or EMPHASIS_ACCENT
    text, edge = brand.get("text_color") or "#FFFFFF", brand.get("outline_color") or "#101010"
    edge_y, text_lab = relative_luminance(edge), _oklab(text)

    def score(colour: str) -> float:
        """1 = passes both. The weaker of the two shares otherwise."""
        y = relative_luminance(colour)
        contrast = (max(y, edge_y) + 0.05) / (min(y, edge_y) + 0.05)
        return min(1.0, contrast / 4.5, math.dist(_oklab(colour), text_lab) / 0.14)

    if score(accent) >= 1:
        return accent
    hue, light, sat = colorsys.rgb_to_hls(*(int(accent[i : i + 2], 16) / 255 for i in (1, 3, 5)))
    if sat < 0.1:
        hue, light, sat = 0.138, 0.6, 1.0
    options = [
        "#" + "".join(f"{round(c * 255):02X}" for c in colorsys.hls_to_rgb(hue, l / 100, sat))
        for l in sorted(range(101), key=lambda l: abs(l / 100 - light))
    ]
    return max(options, key=score)


def line_colours(C: dict, B: dict) -> tuple[str, str, str]:
    """The colours of a running caption: the spoken word, a keyword, the rest."""
    return active_colour(B), mark_colour(C, B), B.get("text_color") or "#FFFFFF"


def letter_widths(C: dict, B: dict, W: int, H: int) -> dict | None:
    """What a one-row line may take of the picture and how wide each letter is (``squeeze``), for the studio to fit a text
    somebody is still writing: ``{room, each, other}`` in pixels, ``other`` for Chinese, Japanese and Korean. None where a line is not fitted."""
    if int(C["lines"]) != 1 or str(C.get("show") or "cue") == "word":
        return None
    fs = int(round(H * C["size"]))
    measure = text_measurer(_caption_family(C, B), bool(C.get("bold", False)), str(B.get("font_dir") or ""))
    if measure is None:
        return None
    box = float(C.get("box", 0.0) or 0.0)
    outline = round(fs * BOX_PAD, 1) if box > 0 else round(fs * C["outline"], 1)
    # Latin, Greek, Cyrillic, Vietnamese, the marks of typesetting and of money
    known = (range(32, 127), range(161, 592), range(880, 1280), range(7840, 7930), range(8208, 8231), range(8363, 8382))
    letters = [c for part in known for c in map(chr, part) if c.isprintable() and not unicodedata.combining(c)]
    many = 20  # of each, so that the rounding of one does not count
    each = {c: round(measure(c * many, fs) / many, 2) for c in letters}
    room = min(W * (0.8 if H > W else 0.68), W) - 2 * outline
    return {"room": round(room, 2), "each": each, "other": round(measure("\u4e2d" * many, fs) / many, 2)}


def squeeze(width: float, W: int, H: int, x: int, outline: float) -> int | None:
    """How narrow (percent) a one-row line of this width is set to fit the picture; None when it fits. Room is left for
    the vertical platforms' buttons."""
    room = min(W * (0.8 if H > W else 0.68), 2 * min(x, W - x)) - 2 * outline
    return max(1, math.floor(100 * room / width)) if width > room else None


def keyword_tint(active_hex: str) -> str:
    """The default ``captions.keyword_colour`` beside an active word in ``active_hex``: the opposite hue, kept light
    (lightness 0.75-0.85, never white) so it reads on the dark outline and never looks like the active word."""
    h = active_hex.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    r, g, b = colorsys.hls_to_rgb((hue + 0.5) % 1.0, min(max(light, 0.75), 0.85), sat if sat > 0.2 else 0.6)
    return "#" + "".join(f"{round(v * 255):02X}" for v in (r, g, b))


def mark_colour(C: dict, B: dict) -> str:
    """The colour of the marked words (``accent_numbers`` / ``accent_words``). Beside a word that lights up as it is
    spoken they take a second colour, so the spoken one stays the one that stands out."""
    accent = B.get("accent_color") or EMPHASIS_ACCENT
    return str(C.get("keyword_colour") or keyword_tint(accent)) if highlight_mode(C) == "both" else accent


def word_colours(C: dict, B: dict, marked: bool) -> list[str]:
    """The colours, other than the plain text colour, that a caption paints words in; ``marked``: it holds marked words."""
    mode = highlight_mode(C)
    lit = [active_colour(B)] if mode in ("spoken", "both") and str(C.get("show") or "cue") != "word" else []
    return lit + ([mark_colour(C, B)] if marked and mode in ("keywords", "both") else [])


def word_look(C: dict, B: dict, H: int) -> scrim_mod.WordLook:
    """How the coloured words are drawn on a picture ``H`` px high, for `scrim_mod.WordLook.fault`."""
    box = float(C.get("box", 0.0) or 0.0)
    crisp = float(C.get("outline", 0)) * float(C["size"]) * H >= 1 and box <= 0
    return scrim_mod.WordLook(float(C["size"]), B.get("outline_color") or "#101010", crisp, box, B.get("text_color") or "#FFFFFF")


def plain_words(p: dict, colours: list[str], look: scrim_mod.WordLook, activity: Callable | None, limits: tuple) -> dict | None:
    """Why this placed caption keeps the plain text colour for every word: what one of its ``colours`` measured on the
    picture under it (`scrim_mod.WordLook.fault`, ``limits``: busy share and least contrast), or None when all read."""
    frame_at = getattr(activity, "frame_at", None)
    pictures = getattr(frame_at, "colour", None)
    if frame_at is None or pictures is None:
        return None
    for t in scrim_mod.sample_times(float(p["t0"]), float(p["t1"]), getattr(activity, "spans", ())) if colours else ():
        gray, rgb = frame_at(t), pictures(t)
        if gray is None or rgb is None:
            continue
        for colour in colours:
            if fault := look.fault(gray, rgb, p, colour, scrim_mod.scrim_at(p, t), *limits):
                return fault
    return None


def build_subs(
    chunks: list[list[list]],
    ctx_cfg: dict,
    W: int,
    H: int,
    placed: list[dict] | None = None,
    rules: Reading | None = None,
    runtime: float | None = None,
    cx: int | None = None,
    pictures: Sequence[float] = (),
    text_w: float | None = None,
) -> pysubs2.SSAFile:
    """ASS for the chunks. ``placed`` (one dict per chunk from ``captions_place.place_cues``) gives each cue its own
    baseline and style (``halo`` = wide soft dark glow); without it every cue sits at ``captions.position``. Cue times
    follow ``rules`` (default: the ``[captions]`` keys at 30 fps). Static text fades a cue in only at the start of a
    chained block and out only at its end: back-to-back cues cut, they never dip. Event edges sit on output frames
    (``frame_ms``), so the gap libass shows between cues is exactly the frames ``cue_frames`` planned. ``cx`` centres the
    block elsewhere than the middle (a Short keeps it clear of the right-hand platform buttons). ``text_w`` (px) is the
    most a row's letters may take: a cue that is wider even so (one very long word) is drawn in a smaller size."""
    C, B = ctx_cfg["captions"], ctx_cfg["brand"]
    chunks = display_case(chunks, C)
    rules = rules or reading_rules(C)
    frs = cue_frames(chunks, rules, runtime, pictures)
    tails = picture_tails(chunks, rules, runtime, pictures, frs)
    touch = [frs[k + 1][0] - frs[k][1] <= rules.gap_frames for k in range(len(frs) - 1)]
    ms = lambda f: frame_ms(f, rules.fps)  # noqa: E731
    subs = pysubs2.SSAFile()
    subs.info.update({"PlayResX": str(W), "PlayResY": str(H), "WrapStyle": "2", "ScaledBorderAndShadow": "yes"})
    fs = int(round(H * C["size"]))
    box = float(C.get("box", 0.0) or 0.0)  # translucent box opacity (0 = none: the plain outline)
    st = pysubs2.SSAStyle(
        fontname=_caption_family(C, B),
        fontsize=fs,
        primarycolor=_color(B.get("text_color") or "#FFFFFF"),
        outlinecolor=_color(B.get("outline_color") or "#101010"),
        backcolor=_color("#000000", 0x70),  # the drop shadow: half-transparent black
        bold=bool(C.get("bold", False)),  # the whole line: the highlight style stays colour-only (no reflow)
        outline=round(fs * C["outline"], 1),
        shadow=round(fs * float(C.get("shadow", 0.0)), 1),
        alignment=pysubs2.Alignment.BOTTOM_CENTER,
        marginl=0,
        marginr=0,
        marginv=0,
    )
    if box > 0:  # libass BorderStyle 3: the outline colour fills a box around each line; ``outline`` pads it
        st.borderstyle = 3
        st.outlinecolor = _color(B.get("outline_color") or "#101010", round(255 * (1 - min(box, 1.0))))
        st.outline = round(fs * BOX_PAD, 1)
        st.shadow = 0
    subs.styles["Cap"] = st
    halo = st.copy()
    if box <= 0:  # a bright background: a wide soft dark glow (a box already carries its own backdrop)
        halo.outline = round(fs * HALO_OUTLINE, 1)
        halo.shadow = 0
        halo.outlinecolor = _color(B.get("outline_color") or "#101010", 0x50)
    subs.styles["CapHalo"] = halo
    blur = f"\\blur{round(fs * HALO_BLUR, 1)}" if box <= 0 else ""
    measure = text_measurer(st.fontname, st.bold, str(B.get("font_dir") or "")) if C["lines"] == 1 else None

    def at(ci: int, tail: bool = False) -> tuple[str, str]:
        content = chunks[ci]
        if tail and placed and ci + 1 < len(placed):  # the line carries on at the baseline of the picture it moved to
            ci += 1
        p = placed[ci] if placed else None
        y = int(H * (p["baseline"] if p else C["position"]))
        glow = bool(p) and p.get("style") == "halo"
        x = round(W * float(p["cx"])) if p and p.get("cx", 0.5) != 0.5 else (W // 2 if cx is None else cx)
        tags = blur if glow else ""
        if text_w is not None:
            rows = [w[2] for w in content] if word_mode else [_txt(r) for r in split_lines(content, C["max_chars"], C["lines"])]
            size = fitted_size(max(row_width(C, B, r, fs) for r in rows), text_w, fs)
            tags += f"\\fs{size}" if size < fs else ""
        elif measure and not word_mode:
            # Fixed for every state, including pauses.
            if narrow := squeeze(measure(_txt(content), fs), W, H, x, st.outline):
                tags += f"\\fscx{narrow}"
        return f"{{\\an2\\pos({x},{y}){tags}}}", "CapHalo" if glow else "Cap"

    def enter(pos: str, fade_out: int = 0, fade_in: int = 0) -> str:
        """``pos`` with the cue's entrance (``captions.animate``) and its fades (``fade_in`` / ``fade_out`` ms, the
        block fades; an animated fade-in replaces ``fade_in``); rise replaces the fixed position with a move."""
        m = re.match(r"\{\\an2\\pos\((-?\d+),(-?\d+)\)", pos)
        tags, fin = entrance(C, int(m.group(1)), int(m.group(2)), fs) if m else ("", 0)
        if m and "\\move(" in tags:
            pos = pos.replace(m.group(0), "{\\an2", 1)
        fin = fin or fade_in
        fad = f"{{\\fad({fin},{fade_out})}}" if fin or fade_out else ""
        return pos[:-1] + tags + "}" + fad

    word_mode = str(C.get("show") or "cue") == "word"

    ass_c = lambda h: f"&H00{h[4:6]}{h[2:4]}{h[0:2]}&"  # noqa: E731  (ASS colours are BGR)
    mode = highlight_mode(C)
    still = mode in ("keywords", "none")  # the line does not change while it is spoken
    acc_ass, mark_ass, txt_ass = (ass_c(c.lstrip("#")) for c in line_colours(C, B))
    esc = lambda s: s.replace("{", "(").replace("}", ")").replace("\\", "/")
    scrim = lambda k: float((placed[k].get("scrim") or 0.0) if placed and k < len(placed) else 0.0)  # noqa: E731
    whole = lambda k: scrim(k) > 0 and placed[k].get("scrim_t0") is None  # noqa: E731  (a scrim that spans its whole cue)
    scrim_ass = (B.get("outline_color") or "#101010").lstrip("#")
    for ci, c in enumerate(chunks):
        wrap = (placed[ci].get("wrap") if placed else None) or C["max_chars"]  # a cue narrowed beside a B-roll card
        lines = split_lines(c, wrap, C["lines"])
        f0, f1, moved = frs[ci][0], frs[ci][1], "moved" in frs[ci][2]
        # both cues sit on a scrim that runs on over the gap between them: these words stay on it, never an empty plate
        run_on = ci < len(touch) and touch[ci] and whole(ci) and whole(ci + 1)
        if run_on:
            f1 = frs[ci + 1][0]
        pos, sty = at(ci)
        if scrim(ci) > 0:  # behind the text (layer 0): runs on across a back-to-back cue that has one too, never blinks
            on = ci > 0 and touch[ci - 1] and whole(ci - 1)
            x, y, w, h = placed[ci]["box"]
            shape = scrim_mod.rounded_rect(W * x, H * y, W * (x + w), H * (y + h), fs * SCRIM_RADIUS)
            s0, s1, fin_ms, fout_ms = f0, f1, 0 if on else 80, 0 if run_on else 80
            win = placed[ci].get("scrim_t0")
            if win is not None:  # the busy picture is behind only part of the cue: the scrim lives with that part
                s0 = min(f1, max(f0, round(float(win) * rules.fps)))
                s1 = max(s0 + 1, min(f1, round(float(placed[ci]["scrim_t1"]) * rules.fps)))
                lead, tail = placed[ci].get("scrim_fade") or (0.08, 0.08)
                fin_ms, fout_ms = round(1000 * float(lead)), round(1000 * float(tail))
            fad = f"\\fad({fin_ms},{fout_ms})" if still else ""
            alpha = f"&H{round(255 * (1 - scrim(ci))):02X}&"
            subs.append(
                pysubs2.SSAEvent(
                    start=ms(s0),
                    end=ms(s1),
                    style=sty,
                    layer=0,
                    text=f"{{\\an7\\pos(0,0)\\bord0\\shad0\\blur{round(fs * SCRIM_BLUR, 1)}"
                    f"\\1c{ass_c(scrim_ass)}\\1a{alpha}{fad}\\p1}}{shape}",
                )
            )
        plain = bool(placed) and placed[ci].get("highlight") == "plain"  # its colours would melt into the picture (#998)
        lit_ass = txt_ass if plain else acc_ass
        marks = accent_marks([x for ln in lines for x in ln], C) if mode in ("keywords", "both") and not plain else set()
        if still and not word_mode:
            if marks:
                rows, k = [], 0
                for ln in lines:
                    seg = []
                    for x in ln:
                        seg.append(f"{{\\1c{mark_ass}}}{esc(x[2])}{{\\1c{txt_ass}}}" if k in marks else esc(x[2]))
                        k += 1
                    rows.append(" ".join(seg))
                text = "\\N".join(rows)
            else:
                text = "\\N".join(esc(" ".join(x[2] for x in ln)) for ln in lines)
            fin = 0 if ci > 0 and touch[ci - 1] else 80
            fout = 0 if ci in tails or ci < len(touch) and touch[ci] else 80
            subs.append(pysubs2.SSAEvent(start=ms(f0), end=ms(f1), style=sty, layer=1, text=enter(pos, fout, fin) + text))
            if ci in tails:
                tpos, tsty = at(ci, True)
                tout = 0 if ci < len(touch) and touch[ci] else 80
                tfad = f"{{\\fad(0,{tout})}}" if tout else ""
                t0, t1 = tails[ci]
                subs.append(pysubs2.SSAEvent(start=ms(t0), end=ms(t1), style=tsty, layer=1, text=tpos + tfad + text))
            continue
        flat = [w for ln in lines for w in ln]
        change = f1
        if ci in tails:
            f1 = tails[ci][1]
        said = [(frame_of(w[0], rules.fps), frame_of(w[1], rules.fps)) for w in flat]
        states, tied = (word_steps(said, f0, f1), {}) if word_mode else lit_steps(said, f0, f1, moved)
        pending = []
        for i, s0, s1 in states:
            if word_mode:
                one = esc(flat[i][2])
                pending.append(f"{{\\1c{mark_ass}}}{one}" if i in marks else one)
            if s1 <= s0:
                if word_mode and i in marks:
                    pending[-1] += f"{{\\1c{txt_ass}}}"
                continue
            if word_mode:
                text = " ".join(pending)
                pending.clear()
                subs.append(pysubs2.SSAEvent(start=ms(s0), end=ms(s1), style=sty, layer=1, text=enter(pos) + text))
                continue
            parts, k = [], 0
            for ln in lines:
                seg = []
                for x in ln:
                    # colour only, same weight: a bold active word is wider and reflows the centred line (jitter);
                    # a keyword that is also the active word shows the active colour
                    tint = lit_ass if tied.get(k, k) == i else mark_ass if k in marks else None
                    seg.append(f"{{\\1c{tint}}}{esc(x[2])}{{\\1c{txt_ass}}}" if tint else esc(x[2]))
                    k += 1
                # libass rounds each colour run separately. Isolate every space with the unused
                # secondary alpha so the runs (and subpixel positions) stay identical through pauses.
                parts.append(r"{\2a&HFF&} {\2a&H00&}".join(seg))
            text = "\\N".join(parts)
            if s0 < change:
                lead = enter(pos) if s0 == f0 else pos
                subs.append(pysubs2.SSAEvent(start=ms(s0), end=ms(min(s1, change)), style=sty, layer=1, text=lead + text))
            if s1 > change:
                tpos, tsty = at(ci, True)
                subs.append(pysubs2.SSAEvent(start=ms(max(change, s0)), end=ms(s1), style=tsty, layer=1, text=tpos + text))
    return subs


def caption_cfg(ctx: Ctx, W: int, H: int, overrides: dict | None = None) -> dict:
    C = ctx.profile.section("captions") | (overrides or {})
    limit = vertical_limit(list(ctx.profile.platforms.values()), W, H)  # vertical: captions above the platform UI
    if limit is not None:
        C["position"] = min(C["position"], limit)
        C["candidates"] = [min(c, limit) for c in C.get("candidates") or []]  # alternatives stay in the safe zone too
    return {"captions": C, "brand": ctx.profile.section("brand_values")}


SCRIM_RADIUS = 0.35  # the scrim's corner radius, as a share of the font size
SCRIM_BLUR = 0.3  # the scrim's soft edge, as a share of the font size
PROBE_FPS = 2.0  # the busy-UI / brightness probe samples the base picture at this rate
PROBE_WIDTH = 320


def _inputs(ctx: Ctx) -> list[Path]:
    other_overlays = [p for p in overlays_mod.files(ctx) if p.stem != "captions"]  # never key a stage on its own output
    paths = [
        BOLD,
        REGULAR,
        ctx.w("edl.json"),
        ctx.w("words.json"),
        ctx.w("voice.wav"),
        ctx.w("trims.json"),
        ctx.w("sentences.json"),  # a sentence the transcript ends on a pause starts a cue (``chunk_words``)
        ctx.w("transcribe.json"),
        ctx.w("ingest.json"),
        ctx.w("analysis.json"),
        *other_overlays,
    ]
    if ctx.w("screen.json").exists():
        paths.append(ctx.w("screen.json"))
    if _large_words(ctx):
        paths.append(ctx.w("type.json"))
    paths += moves_input(ctx)  # faces move with the camera moves (only when one is placed)
    paths += broll_input(ctx)  # the A-roll face is off screen under a B-roll span (only when one is placed)
    paths += layout_input(ctx)  # inside a face beat the camera face is the face to keep clear of
    paths.append(_caption_edits(ctx))  # caption overrides only: other edits reach captions through the EDL
    try:
        main = json.loads(read_text_shared(ctx.w("ingest.json"))).get("main")
    except (OSError, ValueError):
        main = None
    if ctx.p("captions.mode", "running") == "emphasis":
        paths += [p for p in (ctx.w("plan.json"), ctx.w("salience.json")) if p.exists()]
    return paths + ([Path(main)] if main and Path(main).is_file() else [])


def _large_words(ctx: Ctx) -> list[dict]:
    """The word groups shown as large type (work/type.json), none without it."""
    from ..bigtype.saved import load  # noqa: PLC0415

    return list((load(ctx) or {}).get("groups") or [])


ACCENT_EM = 0.5  # a letter's marks ("Über", "år") reach at most this far above a block of large type, in font sizes (Anton: 0.47)


def _shown_large(own: Sequence[int] | None, group: dict) -> bool:
    """Whether the large type ``group`` shows words of the cue with the source words ``own`` (first, last): the burned line
    steps aside for it (`step_aside`), so the two never stand there together."""
    return own is not None and own[0] <= group["w1"] and group["w0"] <= own[1]


def large_boxes(
    k: int, spans: Sequence, frames: Sequence[Sequence], tails: dict[int, tuple[int, int]], groups: list[dict], gap: int
) -> list[list[float]]:
    """Where large type stands while the line of cue ``k`` shows, its end that runs on over the next picture, or that end of
    the line before, which stands in the place of cue ``k`` (``tails``: `picture_tails`; such an end does not step aside).
    A line may last until the next one starts (``gap``). A box reaches up to the accents on its first line."""
    f0, f1 = frames[k][:2]
    if k + 1 < len(frames) and frames[k + 1][0] - f1 <= gap:
        f1 = frames[k + 1][0]
    ends = [tails[j] for j in (k - 1, k) if j in tails]
    seen = lambda g, x, y: g["f0"] < y and x < g["f1"]  # noqa: E731
    met = [g for g in groups if seen(g, f0, f1) and not _shown_large(spans[k], g) or any(seen(g, a, b) for a, b in ends)]
    marked = lambda text: any(map(unicodedata.combining, unicodedata.normalize("NFD", text)))  # noqa: E731
    out = []
    for g in met:
        x, y, w, h = g["box"]
        marks = [t["size"] for t in g["words"] if t["line"] == 0 and marked(t["text"])]
        up = ACCENT_EM * max(marks, default=0.0)
        out.append([x, y - up, w, h + up])
    return out


def step_aside(
    subs: pysubs2.SSAFile, spans: Sequence, frames: Sequence[Sequence], groups: list[dict], fps: float
) -> list[list[float]]:
    """Take the burned-in line off while its own words stand there as large type (#1047); the caption files keep every
    cue. A line whose words are all shown large goes whole; one that shares a sentence end with it comes back for the
    rest. ``spans``: the first and last source word of every cue, ``frames`` its output frames. Returns the output times
    without a line ([t0, t1] in seconds), for the record and qa."""
    gone: list[list[float]] = []
    for own, (f0, f1, *_) in zip(spans, frames):
        mine = [g for g in groups if _shown_large(own, g)]
        if not mine:
            continue
        start, end = frame_ms(f0, fps), frame_ms(f1, fps)
        events = [e for e in subs.events if start <= (e.start + e.end) / 2 < end]
        start, end = min([start, *(e.start for e in events)]), max([end, *(e.end for e in events)])
        parts = []
        if any(not any(g["w0"] <= w <= g["w1"] for g in mine) for w in range(own[0], own[1] + 1)):
            parts = [(start, end)]
            for g in mine:
                a, b = frame_ms(g["f0"], fps), frame_ms(g["f1"], fps)
                parts = [q for x, y in parts for q in ((x, min(y, a)), (max(x, b), y)) if q[1] - q[0] >= 400]  # less only flashes
        by_word = len({e.start for e in events}) > 1  # one event a word: the line comes back with a word, never inside one
        for e in events:
            part = next(((x, y) for x, y in parts if x <= e.start < y or not by_word and e.start < x < e.end), None)
            if part is None:
                subs.events.remove(e)
            else:
                e.start, e.end = max(e.start, part[0]), min(e.end, part[1])
        at = start
        for x, y in [*parts, (end, end)]:
            if x > at:
                gone.append([at / 1000, x / 1000])
            at = y
    return gone


def _caption_edits(ctx: Ctx) -> Path:
    """``work/edits_captions.json``: the caption overrides of the take's edits.json (``captions``) alone, rewritten
    only when they change, so the captions key follows them and not every other edit (a cut reaches captions through
    the EDL already)."""
    p = ctx.w("edits_captions.json")
    want = {"schema": schema_id("edits_captions"), "captions": ctx.edits().get("captions") or []}
    try:
        same = json.loads(read_text_shared(p)) == want
    except (OSError, ValueError):
        same = False
    if not same:
        write_artifact(p, "edits_captions", want)
    return p


def _span_fades(bspans: list[dict], t0: float, t1: float) -> tuple[float, float]:
    """``(in, out)`` seconds a scrim over ``[t0, t1)`` fades with the B-roll span it follows: the span's own fade where
    the scrim starts or ends with it, else a short fade."""
    lead = tail = 0.08
    for b in bspans:
        if abs(float(b["out0"]) - t0) < 1e-3:
            lead = float(b.get("fade_in", b.get("fade") or 0.0) or 0.0)
        if abs(float(b["out1"]) - t1) < 1e-3:
            tail = float(b.get("fade_out", b.get("fade") or 0.0) or 0.0)
    return lead, tail


def broll_hidden(spans: list[dict], fps: float | None = None) -> list[tuple[float, float]]:
    """Output intervals where a B-roll span hides the A-roll: its opaque part, inside the crossfades (``fade``), since
    the face still shows through a fade. With ``fps`` (and the span's frames): the opaque frames of
    ``rushes.broll.opaque_frames``, the same rule moves and bokeh use."""
    from ..broll import opaque_frames  # noqa: PLC0415

    out = []
    for b in spans:
        if fps and "f0" in b:
            ab = opaque_frames(b, fps)
            if ab:
                out.append((ab[0] / fps, ab[1] / fps))
            continue
        fade = float(b.get("fade") or 0.0)
        a, z = float(b["out0"]) + fade, float(b["out1"]) - fade
        if z > a:
            out.append((a, z))
    return out


def _screen_spans(ctx: Ctx, pieces: list) -> list[tuple[float, float]]:
    if not ctx.w("screen.json").exists():
        return []
    decisions = read_artifact(ctx.w("screen.json"), "screen").get("decisions", [])
    indices = screen_indices(decisions, pieces)
    return [(pieces[i].out0, pieces[i].out1) for i in indices or []]


def face_beats(doc: dict | None) -> list[tuple[float, float]]:
    """Output intervals of the face beats in a layout.json document (the main picture is off screen there)."""
    return [(float(a["out0"]), float(a["out1"])) for a in (doc or {}).get("appearances") or []]


def beat_faces(analysis: dict | None, pieces: list, doc: dict | None) -> list[dict]:
    """The camera's face samples inside the face beats, as the full-frame face shows them (through the layout crop)."""
    beats = face_beats(doc)
    crop, size = (doc or {}).get("crop"), (doc or {}).get("cam_size")
    if not beats or not crop or not size:
        return []
    cx, cy, cw, ch = (float(v) for v in crop)
    sw, sh = (float(v) for v in size)
    out = []
    for s in faces_in_output(analysis, pieces, role="cam")["samples"]:
        if not any(a <= s["t"] < b for a, b in beats):
            continue
        x, y, w, h = s["box"][:4]
        x0, y0 = (x * sw - cx) / cw, (y * sh - cy) / ch
        x1, y1 = ((x + w) * sw - cx) / cw, ((y + h) * sh - cy) / ch
        x0, y0, x1, y1 = (min(1.0, max(0.0, v)) for v in (x0, y0, x1, y1))
        if x1 > x0 and y1 > y0:
            out.append({"t": s["t"], "box": [x0, y0, x1 - x0, y1 - y0]})
    return out


def layout_faces(
    analysis: dict | None,
    pieces: list,
    doc: dict | None,
    *,
    segs: list | None = None,
    hidden: list[tuple[float, float]] | None = None,
) -> dict:
    """Visible output-time faces, replacing the hidden main-rush track with the camera track during layout beats."""
    beats = face_beats(doc)
    faces = faces_in_output(analysis, pieces, segs=segs, hidden=[*(hidden or []), *beats])
    if beats:
        faces["samples"] = sorted(faces["samples"] + beat_faces(analysis, pieces, doc), key=lambda x: x["t"])
    return faces


def visible_faces(ctx: Ctx, pieces: list, bspans: list[dict], fps: float) -> dict | None:
    """The faces of the finished picture in output time: the face track through the cut, the layout and the camera
    moves, without what a B-roll span hides. None when nobody looked for faces (no face track)."""
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else None
    main = ((analysis or {}).get("rushes") or {}).get("main") or {}
    if not main or main.get("face_reason"):
        return None
    return layout_faces(analysis, pieces, load_layout(ctx), segs=load_segments(ctx), hidden=broll_hidden(bspans, fps))


def faces_in_output(
    analysis: dict | None, pieces: list, role: str = "main", segs: list | None = None, hidden: list | None = None
) -> dict:
    """The face track of one rush in output time: ``{"samples": [{"t", "box"}]}`` for the kept pieces (boxes normalised).
    ``segs``: the camera moves of the main picture; each box is where the moved frame shows it (``moved_box``).
    ``hidden``: output intervals ``(out0, out1)`` where the rush is off screen (B-roll spans): no face there (the
    speaker's card over a span is an overlay, avoided as one)."""
    track = (((analysis or {}).get("rushes") or {}).get(role) or {}).get("faces") or []
    out = []
    for p in pieces:
        rate = p.frames / max(1e-9, p.out1 - p.out0)
        for s in track:
            if s.get("box") and p.src0 <= s["t"] < p.src1:
                box = s["box"][:4]
                if segs:
                    box = moved_box(box, segs, p.f0 + int(round((s["t"] - p.src0) * rate)))
                    if box is None:
                        continue
                t = round(p.out0 + s["t"] - p.src0, 4)
                if any(a <= t < b for a, b in hidden or []):
                    continue
                out.append({"t": t, "box": box})
    return {"samples": sorted(out, key=lambda x: x["t"])}


def picture_frames(ctx: Ctx, cues: list[dict], pieces: list, bspans: list[dict], colour: bool = False):  # noqa: ANN202
    """``frame_at(t)`` over the picture under the captions at every ``caption_scrim.sample_times`` of ``cues`` (a
    B-roll span's rendered clip while one shows, else the main rush), or None without any picture. ``colour``: also
    ``frame_at.colour(t)``, the same picture in colour."""
    from ..media import probe, video_stream  # noqa: PLC0415

    rush, to_rush = None, lambda t: None  # noqa: E731
    try:
        ing = read_artifact(ctx.w("ingest.json"), "ingest") if ctx.w("ingest.json").exists() else {}
        if ing.get("main") and video_stream(probe(Path(ing["main"]))) is not None:
            rush, offset = Path(ing["main"]), video_offset_s(ing, "main")
            to_rush = lambda t: None if (tk := to_take(pieces, t)) is None else tk + offset  # noqa: E731
    except (RushesError, OSError, ValueError, KeyError) as e:
        log(f"captions: no base picture probe ({e})")
    windows = [(float(b["out0"]), float(b["out1"])) for b in bspans]
    times = [t for c in cues for t in scrim_mod.sample_times(float(c["t0"]), float(c["t1"]), windows)]
    if rush is None and not any(b.get("clip") for b in bspans):
        return None
    try:
        return scrim_mod.picture_sampler(times, bspans, rush, to_rush, PROBE_FPS, PROBE_WIDTH, colour)
    except (RushesError, OSError, ValueError, KeyError) as e:
        log(f"captions: no picture probe ({e}); placement uses faces and overlays only")
        return None


def _probe(ctx: Ctx, cues: list[dict], pieces: list, bspans: list[dict] | None = None, colour: bool = False):  # noqa: ANN202
    """``activity`` over the picture under the captions (busy detail and brightness behind each cue: the B-roll clip
    while one shows, else the base picture) or None without a picture."""
    bspans = bspans or []
    frame_at = picture_frames(ctx, cues, pieces, bspans, colour)
    if frame_at is None:
        return None
    return scrim_mod.composite_activity(frame_at, [(float(b["out0"]), float(b["out1"])) for b in bspans])


def _read_broll_text(bspans: list[dict], C: dict | None = None) -> tuple[tuple[dict, dict] | None, list[str]]:
    """``((text, small text), names)`` read in the B-roll clips (``broll_text.span_text``), or ``(None, [])`` without a clip
    or an OCR engine. The small text is that in the lower part of each clip, which decides the usual place of the
    captions; the text is all of that and what is read, headlines too, as high up as a caption of the ``[captions]`` keys
    ``C`` can be lifted: the reader finds other lines in another crop. The names are those in the rows that read clearly."""
    from ..broll_text import HEADLINE_H, frame_reader, lowest_unread, span_text, text_rows  # noqa: PLC0415
    from ..screen import ocr_boxes, tesseract_available  # noqa: PLC0415

    if not any(b.get("clip") for b in bspans) or not tesseract_available():
        return None, []
    rows: list[str] = []

    def ocr(img) -> tuple[list[dict], str]:  # noqa: ANN001
        boxes, engine = ocr_boxes(img)
        rows.extend(text_rows(boxes))
        return boxes, engine

    small = span_text(bspans, frame_reader(), ocr)
    more = span_text(bspans, frame_reader(), ocr, lowest_unread(C or {}), HEADLINE_H, ocr_boxes)
    return ({k: [*small[k], *more[k]] for k in small}, small), unique(n for row in rows for n in names_in(row))


def _drawn_in(bspans: list[dict]) -> Callable[[int], Any]:
    """``drawn(k)``: what the ``k``-th B-roll clip draws on its flat ground (`caption_colour.drawn_part`), read once and
    only when asked; None for a clip that is no data clip (a chart, a map: declared so, or full of fine detail)."""
    from ..broll import DATA_DETAIL, detail  # noqa: PLC0415
    from ..broll_text import sample_offsets  # noqa: PLC0415

    @functools.cache
    def drawn(k: int) -> Any:
        s = bspans[k]
        clip = Path(str(s.get("clip") or ""))
        if not s.get("clip") or not clip.is_file():
            return None
        want = {round(t * scrim_mod.CLIP_FPS) for t in sample_offsets(float(s["out1"]) - float(s["out0"]))}
        try:
            got = scrim_mod._decode(clip, scrim_mod.CLIP_FPS, DRAWN_WIDTH, want, "rgb24")
        except (RushesError, OSError, ValueError, subprocess.SubprocessError) as e:
            log(f"captions: {clip.name} could not be read for what it draws ({e})")
            return None
        frames = [got[i] for i in sorted(got)]
        data = s.get("kind") == "data" or s.get("ease") == "smooth"  # rushes.broll.insert_cfg
        if not frames or not (data or detail(np.stack([f @ scrim_mod.LUMA for f in frames])) >= DATA_DETAIL):
            return None
        return drawn_part(frames)

    return drawn


def _lift_for_broll_text(
    placed: list[dict] | None,
    bspans: list[dict],
    ovs: list[dict],
    activity: Callable | None,
    C: dict,
    W: int,
    H: int,
    text: tuple[dict, dict] | None = None,
    top_margin: float = 0.0,
    ctx: Ctx | None = None,
) -> str:
    """Move the cues over a B-roll span whose own text (a year counter, an axis, a legend) sits under them to the first
    clear slot (``rushes.broll_text``; ``text``: what `_read_broll_text` read, when it did already), then re-measure the picture behind the
    moved boxes. ``top_margin``: what a platform draws over the top of the frame (share of its height). ``ctx``: finds
    the face finder that keeps the captions off faces in the clips (``rushes.broll_room``).
    Returns the text probe used: ``"tesseract"``, or ``"none"`` (no OCR engine installed, no B-roll or no placed cues:
    nothing moves)."""
    from ..broll_room import Clips  # noqa: PLC0415
    from ..broll_text import HEADLINE_H, TOP_MARGIN, frame_reader, lift_for_text, span_text  # noqa: PLC0415
    from ..captions_place import _overlay_boxes  # noqa: PLC0415

    if not placed:
        return "none"
    if text is None:
        text, _names = _read_broll_text(bspans, C)
    if text is None:
        return "none"

    def whole(k: int) -> list:  # all the text of a span's clip: read only when the captions find no room low in the frame
        from ..screen import ocr_boxes  # noqa: PLC0415

        return span_text([bspans[k]], frame_reader(), ocr_boxes, 0.0, HEADLINE_H).get(0, [])

    margin = max(TOP_MARGIN, top_margin)
    drawn = _drawn_in(bspans)
    boxes = lambda t0, t1: _overlay_boxes(ovs, t0, t1)  # noqa: E731
    n = lift_for_text(placed, bspans, text[0], boxes, C, W, H, whole, margin, drawn, Clips(ctx, bspans), text[1])
    for p in placed:
        if p.get("lifted") and activity is not None:
            info = activity(float(p["t0"]), float(p["t1"]), p["box"])
            luma = info.get("luma")
            p.update(luma=luma, busy=info.get("busy"))
            p["style"] = "halo" if luma is not None and luma > float(C.get("halo_above", 150)) else "plain"
    if n:
        top = sum(p.get("slot") == "top" for p in placed)
        log(f"captions: {n} cues raised clear of what the B-roll shows" + (f", {top} of them to the top" if top else ""))
    return "tesseract"


def _slot(p: dict, C: dict, unread: Sequence[dict]) -> dict:
    """``slot`` and ``slot_why`` of one placed cue for ``captions.json``: where it sits and why (#433).
    ``unread``: the B-roll spans whose text nothing could read."""
    if p.get("slot"):
        return {"slot": p["slot"], "slot_why": p["slot_why"]}
    if abs(float(p["baseline"]) - float(C["position"])) > 1e-6:
        return {"slot": "moved", "slot_why": "clear of a face, a card or a busy picture"}
    if any(float(p["t0"]) < float(b["out1"]) and float(b["out0"]) < float(p["t1"]) for b in unread):
        return {"slot": "bottom", "slot_why": "the text in the clip was not read"}
    return {"slot": "bottom", "slot_why": "the usual place"}


def _plain_tracks(ctx: Ctx, cues: list[dict], C: dict) -> None:
    """Sparse emphasis cues (or none) as the optional platform subtitle tracks."""
    if not cues:
        ctx.o("captions.srt").unlink(missing_ok=True)
        ctx.o("captions.vtt").unlink(missing_ok=True)
        return
    plain = pysubs2.SSAFile()
    for c in cues:
        plain.append(pysubs2.SSAEvent(start=round(float(c["t0"]) * 1000), end=round(float(c["t1"]) * 1000), text=str(c["text"])))
    for key, name, fmt in (("srt", "captions.srt", None), ("vtt", "captions.vtt", "vtt")):
        p = ctx.o(name)
        if C.get(key, True):
            plain.save(str(p), **({"format_": fmt} if fmt else {}))
        else:
            p.unlink(missing_ok=True)


def _empty_captions(ctx: Ctx, C: dict) -> None:
    subs = pysubs2.SSAFile()
    subs.save(str(ctx.w("captions.ass")))
    _plain_tracks(ctx, [], C)
    write_artifact(
        ctx.w("captions.json"),
        "captions",
        {
            "mode": "off",
            "chunks": 0,
            "lint": [],
            "ends_on_function_word": 0,
            "max_line": 0,
            "cues": [],
            "fast": 0,
            "late": 0,
            "short": 0,
            "placement": {"mode": "off", "lifted": 0, "halo": 0, "no_luma_probe": 0, "warnings": [], "cues": []},
        },
    )
    log("captions: off (captions.mode = off)")


def _salience_reasons(ctx: Ctx) -> list[dict | str]:
    """Terms and cues from the plan stage's salience artifact, with legacy loose-list shapes accepted."""
    p = ctx.w("salience.json")
    if not p.exists():
        return []
    try:
        doc = json.loads(read_text_shared(p))
    except (OSError, ValueError):
        return []
    if isinstance(doc, list):
        return doc
    for key in ("sentences", "reasons", "terms", "items", "salience"):
        if isinstance(doc.get(key), list):
            return doc[key]
    return []


def _emphasis_captions(
    ctx: Ctx,
    C: dict,
    cfg: dict,
    ow: list[list],
    words: list[dict],
    src_idx: list[int],
    runtime: float,
    W: int,
    H: int,
    pieces: list,
    ingest_exists: bool,
) -> None:
    plan = {}
    try:
        plan = read_artifact(ctx.w("plan.json"), "plan")
    except (OSError, ValueError, RushesError):
        pass
    terms = [*(plan.get("keywords") or []), *(str(plan.get("topic") or "").split())]
    lint_dropped: list[dict] = []
    candidates = emphasis_candidates(ow, terms, _salience_reasons(ctx), lint_dropped)
    for c in candidates:
        c["w0"] = src_idx[int(c["i0"])] if int(c["i0"]) < len(src_idx) else None
        c["w1"] = src_idx[int(c["i1"])] if int(c["i1"]) < len(src_idx) else None
    lay = load_layout(ctx)
    blockers = overlays_mod.load(ctx) + [
        {"owner": "layout", "kind": "face", "layer": "base", "out0": out0, "out1": out1} for out0, out1 in face_beats(lay)
    ]
    cards = select_emphasis(
        candidates,
        runtime,
        blockers,
        max_per_min=float(C.get("emphasis_max_per_min", 2.0)),
        min_gap_s=float(C.get("emphasis_min_gap", 20.0)),
        allow_cards=bool(C.get("emphasis_overlays", False)),
    )
    cards = apply_emphasis_vetoes(cards, words, ctx.edits().get("captions") or [])

    box_cfg = emphasis_cfg(C, H)
    brand = cfg["brand"]
    box_cfg["_measure"] = text_measurer(_caption_family(C, brand), True, str(brand.get("font_dir") or ""))
    baseline = float(box_cfg["position"])
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else None
    banded = C.get("place", "band") == "band"  # the card keeps one baseline; the others keep out of its band
    auto = C.get("place", "band") in ("auto", "band")
    activity = _probe(ctx, cards, pieces) if auto and ingest_exists and cards else None
    hidden = broll_hidden(load_spans(ctx))
    segs = load_segments(ctx)
    placed = (
        place_cues(
            cards,
            layout_faces(analysis, pieces, lay, segs=segs, hidden=hidden),
            overlays_mod.floating(blockers),
            activity,
            box_cfg,
            W,
            H,
            screens=_screen_spans(ctx, pieces),
        )
        if auto
        else [
            {**c, "baseline": baseline, "style": "plain", "box": cue_box(c, baseline, box_cfg, W, H), "luma": None} for c in cards
        ]
    )
    # Emphasis is a lower-third card, not a mid-screen annotation over the demonstrated UI.
    for k, p in enumerate(placed if not banded else []):
        p["baseline"] = min(0.86, max(0.68, float(p["baseline"])))
        p["box"] = cue_box(cards[k], p["baseline"], box_cfg, W, H, float(p.get("cx", 0.5)))
        active = [
            (float(o["box"]["x"]), float(o["box"]["y"]), float(o["box"]["w"]), float(o["box"]["h"]))
            for o in blockers
            if o.get("box")
            and float(o.get("out0", 0)) < float(cards[k]["t1"])
            and float(cards[k]["t0"]) < float(o.get("out1", 0))
        ]
        if active and any(intersection(p["box"], b) > 1e-9 for b in active):
            # sideways first (still a lower third), then up the frame: a card never sits under the camera card, a
            # chapter strip or a graphic (overlay_captions)
            base0 = float(p["baseline"])
            tries = [(base0, cx_) for cx_ in (0.68, 0.32, 0.76, 0.24)]
            tries += [(b_, cx_) for b_ in (0.6, 0.5, 0.4, 0.3, 0.2) for cx_ in (float(p.get("cx", 0.5)), 0.5, 0.68, 0.32)]
            for b_, cx_ in tries:
                box = cue_box(cards[k], b_, box_cfg, W, H, cx_)
                if not any(intersection(box, b) > 1e-9 for b in active):
                    p.update(cx=cx_, box=box, baseline=b_)
                    p.pop("warning", None)
                    break
    subs = build_emphasis_subs(cards, cfg, W, H, placed)
    subs.save(str(ctx.w("captions.ass")))

    for k, c in enumerate(cards):
        box = placed[k]["box"]
        if ctx.stage:
            overlays_mod.register(
                ctx,
                f"emphasis-{c.get('w0', 'out')}-{k}",
                "emphasis-caption",
                float(c["t0"]),
                float(c["t1"]),
                box,
                None,
                100,
                style="emphasis",
                layer="caption",
            )

    cues = [
        {
            "t0": round(float(c["t0"]), 3),
            "t1": round(float(c["t1"]), 3),
            "text": str(c["text"]),
            "word_t0": float(c["words"][0][0]),
            "words": [list(w) for w in c["words"]],
            "accent_i": int(c.get("accent_i", 0)),
            "w0": c.get("w0"),
            "w1": c.get("w1"),
            "reason": str(c["reason"]),
        }
        for c in cards
    ]
    _plain_tracks(ctx, cues, C)
    probs = lint_captions(
        [(c["t0"], c["t1"], c["text"]) for c in cues],
        int(C["max_chars"]),
        float(C["max_cps"]),
        int(C["lines"]),
        check_cps=False,
    )
    write_artifact(
        ctx.w("captions.json"),
        "captions",
        {
            "mode": "emphasis",
            "chunks": len(cards),
            "lint": probs,
            "ends_on_function_word": 0,
            "max_line": max((len(str(c["text"])) for c in cues), default=0),
            "cues": cues,
            "fast": 0,
            "late": 0,
            "short": 0,
            "placement": {
                "mode": "emphasis",
                **({"band": band_for(resolve(C, list(ctx.profile.platforms.values()), W, H), W, H).as_dict()} if banded else {}),
                "lifted": sum(1 for p in placed if p["baseline"] != baseline),
                "halo": 0,
                "no_luma_probe": sum(1 for p in placed if p.get("luma") is None),
                "warnings": [p["warning"] for p in placed if p.get("warning")],
                "cues": [
                    {
                        "t0": p["t0"],
                        "t1": p["t1"],
                        "baseline": p["baseline"],
                        "cx": p.get("cx", 0.5),
                        "style": "emphasis",
                        "box": list(p["box"]),
                    }
                    | ({"scale": p["scale"]} if p.get("scale") else {})
                    | ({"warning": p["warning"]} if p.get("warning") else {})
                    for p in placed
                ],
            },
            "emphasis": {
                "candidate_count": len(candidates),
                "selected_count": len(cards),
                "max_per_min": float(C.get("emphasis_max_per_min", 2.0)),
                "min_gap_s": float(C.get("emphasis_min_gap", 20.0)),
                "build": bool(C.get("emphasis_build", False)),
                "lint_dropped": lint_dropped,
            },
        },
    )
    log(f"captions: emphasis, {len(candidates)} candidates, {len(cards)} cards")


@stage(
    "captions",
    pins=["captions"],
    edits=("captions", "keep"),
    version=8,
    key_values=lambda ctx, values: {**names_key(ctx, values), "keep": sorted(ctx.edits().get("keep") or [])},
    reads=[
        *("captions", "transcribe.language", "brand_values", "render.width", "render.height", "platforms", "face"),
        *("transcribe.vocabulary", "lint.proper", "qa.caption_legible_contrast", *NAME_KEYS),
    ],
    inputs=_inputs,
    outputs=["work/words_out.json", "work/captions.ass"],
    needs=[
        *("work/edl.json", "work/words.json", "work/sentences.json", "work/transcribe.json", "work/ingest.json"),
        "work/trims.json",
        "work/voice.wav",
        "work/analysis.json",
        *("work/plan.json", "work/salience.json", "work/moves.json", "work/screen.json", "work/broll.json"),
        *("work/layout.json", "work/overlays/*.json", "work/pins/*.json", "work/type.json"),
    ],
    writes=[
        "work/followed/captions.json",
        "work/captions.json",
        "work/edits_captions.json",
        "out/captions.srt",
        "out/captions.vtt",
    ],
    mem_gb=1.0,  # with the face finder on a B-roll clip
)
def captions(ctx: Ctx) -> None:
    """Output-time words, readable chunks, styled ASS for burn-in (one fixed baseline in the reserved caption band, or
    with ``place = "auto"`` placed clear of faces and overlays), SRT/VTT tracks and a lint report."""
    edl = read_artifact(ctx.w("edl.json"), "edl")
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    trimmed = caption_skip(edl)  # one word source for the text and its source indices
    items = read_artifact(ctx.w("trims.json"), "trims")["items"] if ctx.w("trims.json").exists() else []
    ow, src_idx, starts = caption_stream(words, edl, items)
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    cfg = caption_cfg(ctx, W, H)
    C = cfg["captions"]
    ing_ok = ctx.w("ingest.json").exists()
    ing = read_artifact(ctx.w("ingest.json"), "ingest") if ing_ok else None
    fps = output_fps(edl, ing)
    rules = replace(reading_rules(C, fps), restart_frames=frozenset(frame_of(t, fps) for t in starts))
    pieces = from_dicts(edl["pieces"], fps)
    runtime = float(edl.get("runtime") or (pieces[-1].out1 if pieces else 0.0)) or None
    mode = str(C.get("mode", "running"))
    record = read_artifact(ctx.w("transcribe.json"), "transcribe") if ctx.w("transcribe.json").exists() else {}
    lang = resolved_transcript_language(str(ctx.p("transcribe.language", "en")), record)

    sents = read_artifact(ctx.w("sentences.json"), "sentences") if ctx.w("sentences.json").exists() else []
    bspans = load_spans(ctx)
    # the text in the B-roll is read first: the names in it spell the words the cues are made of
    reads_broll = mode == "running" and bool(ow) and str(C.get("place", "band")) in ("auto", "band")
    broll_text, read_names = _read_broll_text(bspans, C) if reads_broll else (None, [])
    listed, seen = listed_names(ctx), [*run_names(ctx), *names_in(str(edl.get("topic") or "")), *read_names]
    joined = correct(ow, src_idx, listed, seen)
    asked = pins.asks(ctx, "captions")
    for a in asked:
        joined |= follow.spelled(ow, src_idx, a["spelling"], correct)
    pins.record(ctx, "captions", follow.answers(asked, {}, pins.row))
    if lang == "en":
        settle_capitals(ow, sentence_starts(src_idx, sents), [*listed, *seen])
        remove_pause_commas(ow)

    def write_caption_words(display: list[list]) -> None:
        # Chunks share ow's tokens. Change punctuation after grouping and stutter removal, before hand edits.
        if lang == "en" and trimmed:
            remove_filler_commas(ow, src_idx, words, trimmed, items)
        write_artifact(ctx.w("words_out.json"), "words_out", display)

    if mode != "running":
        write_caption_words(ow)
    if mode == "off":
        _empty_captions(ctx, C)
        return
    if mode == "emphasis":
        _emphasis_captions(
            ctx,
            C,
            cfg,
            ow,
            words,
            src_idx,
            float(runtime or 0.0),
            W,
            H,
            pieces,
            ing_ok,
        )
        return
    cut_at = [p.out1 for p in pieces[:-1]]
    chunks = chunk_words(ow, int(C["max_chars"]), int(C["lines"]), rules, cut_at, runtime, sentence_starts(src_idx, sents))
    legacy_src_idx = [i for i in source_indices(words, edl["pieces"]) if i not in joined]
    ov = ctx.edits().get("captions") or []  # edits.json caption overrides (rushes feedback apply writes them)
    spans = chunk_spans(chunks, src_idx)
    legacy_spans = chunk_spans(chunks, legacy_src_idx)
    if C.get("clean_repeats", False):
        veto = {i for t in items if t.get("why") == "veto" for i in range(t["w0"], t["w1"] + 1)}
        keep = {int(sid) for sid in ctx.edits().get("keep") or []}
        veto.update(i for s in sents if s.get("id") in keep for i in range(s["w0"], s["w1"] + 1))
        chunks, spans = clean_caption_chunks(
            chunks,
            src_idx,
            words,
            lang=lang,
            overrides=ov,
            veto=veto,
            cuts=[p.out1 for p in pieces[:-1]],
        )
    write_caption_words([word for chunk in chunks for word in chunk])
    if highlight_mode(C) in ("spoken", "both") and ctx.w("voice.wav").exists():
        _highlight_onsets(ow, pieces, ctx.w("voice.wav"))
    asks: list[dict | None] = []
    planned, planned_spans = chunks, spans
    heard = set(src_idx) | {int(i) for i in edl.get("caption_dropped_words") or []}  # said in the edit, written or not
    chunks, spans = apply_overrides(
        chunks,
        src_idx,
        words,
        ov,
        legacy_src_idx=legacy_src_idx,
        spans=spans,
        legacy_spans=legacy_spans,
        asks=asks,
        gone={int(w.get("i", k)) for k, w in enumerate(words)} - heard,
    )
    rules = replace(rules, moved=moved_cues(planned, asks, fps))
    pictures = picture_changes(bspans)  # a cue never shows a sliver over the B-roll before or after its own
    frs = cue_frames(chunks, rules, runtime, pictures)
    times = cue_times(chunks, rules, runtime, pictures)
    shown = display_case(chunks, C)  # placement measures the text as it is burned in (captions.case)
    cue_list = [
        {
            "t0": times[ci][0],
            "t1": times[ci][1],
            "lines": [" ".join(x[2] for x in ln) for ln in split_lines(c, C["max_chars"], C["lines"])],
        }
        for ci, c in enumerate(shown)
    ]
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else None
    ovs = overlays_mod.floating(overlays_mod.load(ctx))  # a B-roll (base layer) is picture, not a box to avoid
    place = str(C.get("place", "band"))
    auto = place in ("auto", "band")  # band: one fixed baseline, only the style follows the picture
    marked = [bool(accent_marks([x for x in c], C)) for c in shown]
    paints = [word_colours(C, cfg["brand"], m) for m in marked]
    activity = _probe(ctx, cue_list, pieces, bspans, any(paints)) if auto and cue_list else None
    lay = load_layout(ctx)
    pinned = [(float(b["out0"]), float(b["out1"])) for b in bspans]  # the B-roll is the content: captions stay low
    segs = load_segments(ctx)  # the base picture's camera moves: faces sit where the moved frame shows them
    rewrap = lambda ci, m: [" ".join(x[2] for x in ln) for ln in split_lines(shown[ci], m, C["lines"])]  # noqa: E731
    faces = layout_faces(analysis, pieces, lay, segs=segs, hidden=broll_hidden(bspans, fps))
    brand = cfg["brand"]  # boxes follow the text as the style's own font draws it (libass), not a per-character guess
    measure = text_measurer(_caption_family(C, brand), bool(C.get("bold", False)), str(brand.get("font_dir") or ""))
    placing = C | {"_measure": measure} if measure is not None else C
    placed = (
        place_cues(
            cue_list, faces, ovs, activity, placing, W, H, pinned=pinned, rewrap=rewrap, screens=_screen_spans(ctx, pieces)
        )
        if auto
        else None
    )
    groups = _large_words(ctx)
    if groups:
        tails = picture_tails(chunks, rules, runtime, pictures, frs)
        for k, p in enumerate(placed or []):
            p["large"] = large_boxes(k, spans, frs, tails, groups, rules.gap_frames)
    # what the platforms draw over the top of an upright video (stated at 1080x1920)
    buttons = max((float(p.get("safe_top_px") or 0) for p in ctx.profile.platforms.values()), default=0.0) / 1920
    text_probe = _lift_for_broll_text(
        placed, bspans, ovs, activity, placing, W, H, broll_text, top_margin=buttons if H > W else 0.0, ctx=ctx
    )
    unread = [b for b in bspans if b.get("clip")] if text_probe == "none" else []
    mode_, limit_, _op = scrim_mod.scrim_cfg(C)
    for p in placed or []:  # a soft dark box behind a cue over busy detail (B-roll graphics in the band)
        p["scrim"] = scrim_mod.scrim_for(p.get("busy"), C)
        if p["scrim"] and mode_ == "auto" and hasattr(activity, "frame_at"):  # only while the busy picture is behind it
            w0, w1 = scrim_mod.scrim_window(
                activity.frame_at, activity.spans, float(p["t0"]), float(p["t1"]), tuple(p["box"]), limit_
            )
            if (w0, w1) != (float(p["t0"]), float(p["t1"])):
                p["scrim_t0"], p["scrim_t1"] = round(w0, 4), round(w1, 4)
                lead, tail = _span_fades(bspans, w0, w1)
                p["scrim_fade"] = [lead, tail]
    look, limits = (
        word_look(C, cfg["brand"], H),
        (limit_, float(ctx.p("qa.caption_legible_contrast", scrim_mod.LEGIBLE_CONTRAST))),
    )
    for p, colours in zip(placed or [], paints):  # a word in the colour of the picture under it stays plain (#998)
        if fault := plain_words(p, colours, look, activity, limits):
            p["highlight"], p["highlight_why"] = "plain", fault
    if n_plain := sum(p.get("highlight") == "plain" for p in placed or []):
        log(f"captions: {n_plain} cues keep the plain colour, their highlight is too close to the picture under it")
    subs = build_subs(chunks, cfg, W, H, placed, rules, runtime, pictures=pictures)
    aside = step_aside(subs, spans, frs, groups, fps)
    subs.save(str(ctx.w("captions.ass")))
    plain = pysubs2.SSAFile()
    for ci, c in enumerate(chunks):
        plain.append(
            pysubs2.SSAEvent(
                start=frame_ms(frs[ci][0], fps),
                end=frame_ms(frs[ci][1], fps),
                text="\\N".join(" ".join(x[2] for x in ln) for ln in split_lines(c, C["max_chars"], C["lines"])),
            )
        )
    off_ms = round(master_offset_s(edl) * 1000)
    if off_ms:  # the master starts with a held lead-in picture: external cue files are in master time
        plain.shift(ms=off_ms)
    if C["srt"]:
        plain.save(str(ctx.o("captions.srt")))
    if C["vtt"]:
        plain.save(str(ctx.o("captions.vtt")), format_="vtt")
    cues = [
        (times[ci][0], times[ci][1], "\n".join(" ".join(x[2] for x in ln) for ln in split_lines(c, C["max_chars"], C["lines"])))
        for ci, c in enumerate(chunks)
    ]
    # reading speed is a timing rule now (fast cues are flagged in the cue records; qa gate caption_timing)
    # a forced merge (``fit_reading``) may wrap onto extra rows by design: its row count is checked against its own layout
    n_lines = int(C["lines"])
    probs = [
        e
        for cue, c in zip(cues, chunks)
        for e in lint_captions(
            [cue],
            max(int(C["max_chars"]), len(cue[2])) if n_lines == 1 else int(C["max_chars"]),
            float(C["max_cps"]),
            max(n_lines, cue[2].count("\n") + 1) if not fits(c, int(C["max_chars"]), n_lines) else n_lines,
            check_cps=False,
        )
    ]
    fs = int(round(H * C["size"]))

    def narrow(text: str) -> int | None:
        one = measure is not None and int(C["lines"]) == 1 and str(C.get("show") or "cue") != "word"
        said = display_case([[[0, 0, text]]], C)[0][0][2]
        return squeeze(measure(said, fs), W, H, W // 2, subs.styles["Cap"].outline) if one else None

    ends = sum(bare(c[-1][2]) in DANGLING and not _ends_sentence(c[-1][2]) for c in chunks[:-1])
    write_artifact(
        ctx.w("captions.json"),
        "captions",
        {
            "chunks": len(chunks),
            **({"display_words": [w for c in shown for w in c]} if ov else {}),
            **({"aside": aside} if aside else {}),
            "lint": probs,
            "ends_on_function_word": ends,
            "max_line": max((len(ln) for _, _, t in cues for ln in t.split("\n")), default=0),
            "cues": cue_records(
                chunks,
                [],
                int(C["max_chars"]),
                int(C["lines"]),
                rules,
                runtime,
                spans=spans,
                accent=C if highlight_mode(C) in ("keywords", "both") else None,
                pictures=pictures,
                asked=[(c, a) for c, a in zip(planned, asks) if not (a or {}).get("hide")],
            ),
            "lay": {
                "runtime": runtime,
                "restarts": sorted(rules.restart_frames),
                "pictures": list(pictures),
                "cues": laid_cues(planned, planned_spans, asks, words, C, placed),
                "left": left_cues(words, sents, set(src_idx), edl, C, rules, lang, listed, seen, ov, narrow),
                **({"large": [{k: g[k] for k in ("w0", "w1", "f0", "f1")} for g in groups]} if groups else {}),
            },
            "reading": {k: v for k, v in asdict(rules).items() if k not in ("restart_frames", "moved")},
            "fast": sum("fast" in f for *_, f in times),
            "late": sum("late" in f for *_, f in times),
            "short": sum("short" in f for *_, f in times),
            "placement": {
                "mode": place if auto else "off",
                **(
                    {"band": band_for(resolve(C, list(ctx.profile.platforms.values()), W, H), W, H).as_dict()}
                    if place == "band"
                    else {}
                ),
                "lifted": sum(1 for p in placed or [] if p["baseline"] != float(C["position"])),
                "halo": sum(1 for p in placed or [] if p["style"] == "halo"),
                "scrim": sum(1 for p in placed or [] if p.get("scrim")),
                "no_luma_probe": sum(1 for p in placed or [] if p.get("luma") is None),  # halo could not be decided
                "text_probe": text_probe,  # how text inside the B-roll was read (broll_text), or "none"
                "text_lifted": sum(1 for p in placed or [] if p.get("lifted") == "broll_text"),
                "data_lifted": sum(1 for p in placed or [] if p.get("lifted") == "broll_data"),
                "highlight_plain": n_plain,  # cues whose coloured words would have melted into the picture
                "warnings": [p["warning"] for p in placed or [] if p.get("warning")],
                "cues": [
                    {"t0": p["t0"], "t1": p["t1"], "baseline": p["baseline"], "style": p["style"], "box": list(p["box"])}
                    | ({"cx": p["cx"]} if p.get("cx", 0.5) != 0.5 else {})
                    | ({"wrap": p["wrap"]} if p.get("wrap") else {})
                    | ({"over_broll": True} if p.get("pinned") else {})
                    | ({"busy": round(float(p["busy"]), 4)} if p.get("busy") is not None else {})
                    | ({"scrim": p["scrim"]} if p.get("scrim") else {})
                    | ({"lifted": p["lifted"]} if p.get("lifted") else {})
                    | _slot(p, C, unread)
                    | ({"highlight": "plain", "highlight_why": p["highlight_why"]} if p.get("highlight") else {})
                    | ({"text_overlap": p["text_overlap"]} if p.get("text_overlap") is not None else {})
                    | ({"scrim_t0": p["scrim_t0"], "scrim_t1": p["scrim_t1"]} if p.get("scrim_t0") is not None else {})
                    for p in placed or []
                ],
            },
        },
    )
    n_fast = sum("fast" in f for *_, f in times)
    log(f"captions: {len(ow)} words, {len(chunks)} cues, {len(probs)} lint notes, {n_fast} faster than {rules.max_cps:g} chars/s")
