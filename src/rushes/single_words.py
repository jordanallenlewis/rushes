"""A single word that would play alone between two cuts (issue #939): is it said on purpose, or left over?

The length of the piece does not tell. "Yes." is half a second and an answer; "store." is as long and the end of a
sentence that was removed, and sounds like a stutter. So the words decide, in every language, and a doubt keeps the word:

- it goes when it finishes a removed sentence that broke off before it, when it repeats the end or tries the start of the
  removed sentence next to it, or when it is an article, a preposition or "and", which say nothing alone;
- it stays when it is an answer, follows a question, or is a sentence of its own.

Nothing here touches a sentence that ``edits.json`` ``keep`` names, or an edit whose takes a script chose.
``hold_min_piece`` then gives a short piece more of the pauses around it, so that ``cut.min_piece`` holds.

Invariants:
- An answer or a beat of its own stays. Test: tests/test_single_words.py::test_an_answer_or_a_beat_of_its_own_stays
- The reason is written, and edits.json keep brings the word back. Test: tests/test_single_words.py::test_the_reason_is_written_and_the_person_can_put_the_word_back
- Removed speech never comes back because a piece grew. Test: tests/test_single_words.py::test_no_removed_speech_comes_back_because_a_piece_grew
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection

import numpy as np

from . import edges as edgelib
from .trims import HEAD, TAIL, norm

_END = re.compile(r"[.?!…。！？][\"'”’»)]*$")
_ASKS = re.compile(r"[?？][\"'”’»)]*$")
_CALLS = re.compile(r"[?!？！][\"'”’»)]*$")
# Answers of one word. All languages at once: a word too many here only keeps a word in the edit.
ANSWERS = frozenset(
    """yes yeah yep yup no nope okay ok right exactly true sure never always maybe absolutely definitely correct wow thanks
    ja nein doch genau stimmt klar richtig nie immer vielleicht oui non si exactement jamais toujours voilà sí claro exacto
    nunca siempre sì esatto certo mai sempre forse sim não exato claro nee precies nooit altijd tak nie dokładnie da nej
    はい いいえ""".split()
)
# Words that say nothing alone: articles, prepositions, "and". Only where they cannot also be an answer.
LEAN = {
    "en": "a an the of to with from for at by into and my your our their its",
    "de": "der den dem ein eine einen einem und von zu mit für",
    "fr": "le la les un une des du de et à au aux",
    "es": "el la los las un una de del y al con",
    "it": "il lo la gli un una di del della e con",
    "pt": "o os as um uma de do da e com",
    "nl": "de het een van en met te",
}


def _joined(a: dict | None, b: dict | None, cut: Collection[int], limit: float) -> bool:
    """Whether two neighbouring sentences play on without a cut between them."""
    return a is not None and b is not None and not {a["id"], b["id"]} & set(cut) and b["t0"] - a["t1"] <= limit


def _why(w: dict, prev: dict | None, nxt: dict | None, words: list[dict], lang: str) -> str | None:
    """Why the lone word ``w`` is a leftover of the removed sentences beside it (``prev``, ``nxt``), or None."""
    said = norm(w["w"])
    if not said or said in ANSWERS or _CALLS.search(w["w"]):
        return None
    if prev is not None:
        last = words[prev["w1"]]
        if _ASKS.search(last["w"]):
            return None
        runs_on = w["w"].lstrip("\"'“‘«(")[:1].islower() or w["t0"] - last["t1"] < edgelib.SENTENCE_GAP
        if not _END.search(last["w"]) and runs_on:
            return "it is the end of that sentence"
        if prev["w1"] > prev["w0"] and norm(last["w"]) == said:
            return "it repeats the end of that sentence"
    if nxt is not None and nxt["w1"] > nxt["w0"] and norm(words[nxt["w0"]]["w"]) == said:
        return "it is a first try of that sentence"
    if said in LEAN.get(lang.split("-")[0].lower(), "").split():
        return "it says nothing without it"
    return None


def leftovers(words: list[dict], sents: list[dict], cut: Collection[int], E: dict, lang: str) -> dict[int, str]:
    """Sentence id -> reason, for every kept sentence of one word that stands between two cuts and is left over from a
    removed sentence beside it. Empty when nothing else would be left in the edit."""
    limit = max(float(E["max_pause"]), float(E.get("key_pause", 0.0)))
    out = {}
    for k, s in enumerate(sents):
        if s["id"] in cut or s["w0"] != s["w1"]:
            continue
        prev, nxt = sents[k - 1] if k else None, sents[k + 1] if k + 1 < len(sents) else None
        if _joined(prev, s, cut, limit) or _joined(s, nxt, cut, limit):
            continue
        beside = [x if x is not None and x["id"] in cut else None for x in (prev, nxt)]
        if any(beside) and (why := _why(words[s["w0"]], *beside, words, lang)):
            out[s["id"]] = f"left over from a removed sentence: {why}, and alone between two cuts it sounds like a stutter"
    return out if any(s["id"] not in cut and s["id"] not in out for s in sents) else {}


def reasons(
    words: list[dict], sents: list[dict], cut: Collection[int], keep: Collection[int], E: dict, lang: str, *, script: bool
) -> dict[int, str]:
    """``leftovers`` without what a person decided: sentences they kept, and the takes of a script."""
    return {} if script else {sid: why for sid, why in leftovers(words, sents, cut, E, lang).items() if sid not in keep}


def note(sid: int, quoted: str, why: str) -> str:
    return f"dropped sentence {sid} ({quoted}): {why}; keep it with edits.json keep: [{sid}]"


# ------------------------------------------------------------------------------------------------ cut.min_piece
def hold_min_piece(
    pieces: list[dict],
    words: list[dict],
    heard: Collection[int],
    env: np.ndarray,
    fps: float,
    min_piece: float,
    scenes: Collection[float] = (),
    only: Collection[int] | None = None,
) -> None:
    """Move the cuts around a piece shorter than ``min_piece`` outwards, in place: it takes more of the pause beside it and
    its neighbour as much less, so the pause that is heard stays as long as it was.

    Only where one pause and nothing else lies between the two (``heard``: the words that play), never over a picture
    cut, and never so far that the neighbour loses the end or the start of a word or falls under ``min_piece`` itself. ``only``: the
    places in ``pieces`` to look at (None: all)."""
    floor = edgelib.speech_relative_floor(env)
    play = [w for w in words if w["i"] in heard]

    def room(p: dict, q: dict, grow: dict) -> int:
        """Frames the cut between neighbours ``p`` and ``q`` can move away from ``grow``."""
        last = next((w for w in reversed(play) if p["src0"] <= w["t0"] < p["src1"]), None)
        first = next((w for w in play if q["src0"] - 0.03 <= w["t0"] < q["src1"]), None)
        if last is None or first is None or first["i"] != last["i"] + 1 or q["src0"] <= p["src1"]:
            return 0
        other = q if grow is p else p
        spare = other["src1"] - other["src0"] - min_piece
        if grow is p:
            free = edgelib.onset_back(env, first["t0"], floor, lo=q["src0"]) - HEAD - q["src0"]
            shot = min((s - p["src1"] for s in scenes if s > p["src1"]), default=free)
        else:
            free = p["src1"] - max(last["t1"] + TAIL, edgelib.voice_end(env, last["t1"], floor, hi=p["src1"], max_fwd=0.16))
            shot = min((q["src0"] - s for s in scenes if s <= q["src0"]), default=free)
        return max(0, math.floor(min(spare, free, shot) * fps + 1e-6))

    for k, p in enumerate(pieces):
        if only is not None and k not in only:
            continue
        need = math.ceil((min_piece - (p["src1"] - p["src0"])) * fps - 1e-3)
        if need <= 0:
            continue
        before = room(pieces[k - 1], p, p) if k else 0
        after = room(p, pieces[k + 1], p) if k + 1 < len(pieces) else 0
        left = min(before, need // 2)
        right = min(after, need - left)
        left = min(before, need - right)
        if left:
            pieces[k - 1]["src1"] = round(pieces[k - 1]["src1"] - left / fps, 4)
            p["src0"] = round(p["src0"] - left / fps, 4)
        if right:
            p["src1"] = round(p["src1"] + right / fps, 4)
            pieces[k + 1]["src0"] = round(pieces[k + 1]["src0"] + right / fps, 4)
