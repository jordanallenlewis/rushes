"""Move the cuts the last check heard a fault at (``rushes.listen.repairs``, ``work/qa-heal.json`` ``speech``). Apart from the
listening itself, so a change there does not cut every edit again.

Invariants:
- A repair never plays sound that must not play. Test: tests/test_listen.py::test_a_repair_stays_out_of_forbidden_sound
- It never takes out what a person put back. Test: tests/test_word_cuts.py::test_a_repair_never_takes_out_what_a_person_put_back
- Nor any sound of a word that plays again, whichever way it came back (from an older file without ``between``: voice up
  to ``REACH_S`` past the word, without a longer silence than ``PAUSE_S``).
  Test: tests/test_word_cuts.py::test_an_old_repair_never_cuts_into_a_sentence_that_is_put_back
- Nor a word a person took out. Test: tests/test_word_cuts.py::test_a_repaired_cut_never_brings_back_a_word_taken_out_by_hand
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Sequence

import numpy as np

from .edges import VOICED_DB

Span = tuple[float, float]

REACH_S = 0.6  # a word may sound this much past its written times ...
PAUSE_S = 0.08  # ... with a silence this long in it (the closed mouth of a "t")


_SAID = "%‰٪&@#§°+=×÷±−√∞≈"  # signs that are read out


def standing(fixes: list[dict], words: list[dict], playing: set[int], env: np.ndarray | None, floor: float) -> list[dict]:
    """``fixes`` without the ones whose stretch belongs to a word that plays again. What was heard there was judged without
    that word, so it says nothing any more: the check listens to the finished video again and asks anew if it has to.

    A word is written shorter than it sounds, so all of the room up to the words beside it counts as its own. ``playing``:
    the words of the edit as it is now; an entry without a sound of its own (a dash, an ``unheard`` word) is none.
    ``between``: the end and the start of the words that played on either side of the stretch when it was heard; what plays
    inside that room came back since. A fix without it (an older file) stands unless it takes some of the voice
    running on from a playing word (``env``: levels per 10 ms, ``floor``)."""
    words = [w for w in words if not w.get("unheard") and spoken(w["w"])]
    playing = {k for k, w in enumerate(words) if w["i"] in playing}
    out = []
    for fix in fixes:
        if "out" in fix:
            a, b = fix["out"]
            lo, hi = fix.get("between") or (None, None)
            lo, hi = 0.0 if lo is None else lo, np.inf if hi is None else hi
            if "between" in fix:
                back = [k for k in playing if lo < (words[k]["t0"] + words[k]["t1"]) / 2 < hi]
                own = [_room(words, k) for k in back]
            else:
                near = [k for k in playing if words[k]["t0"] - REACH_S < b and a < words[k]["t1"] + REACH_S]
                own = [_voice(words, k, env, floor) for k in near] if env is not None else []
            if any(x < b - 1e-3 and a + 1e-3 < y for x, y in own):
                continue
        out.append(fix)
    return out


def spoken(entry: str) -> bool:
    """Whether an entry of the transcript has a sound of its own: a letter, a digit or a sign that is said ("%", "€", "&",
    "+", also in their wide forms and "℃"); not a dash, a dot, a music note or a mark of who speaks (">>"). The one rule for
    it, also for what the last check listens for."""
    text = unicodedata.normalize("NFKC", str(entry))
    return any(c.isalnum() or c in _SAID or unicodedata.category(c) == "Sc" for c in text)


def _room(words: list[dict], k: int) -> Span:
    """From the end of the word before word ``k`` to the start of the word after it."""
    w = words[k]
    before = min(words[k - 1]["t1"], w["t0"]) if k else 0.0
    return before, max(words[k + 1]["t0"], w["t1"]) if k + 1 < len(words) else np.inf


def _voice(words: list[dict], k: int, env: np.ndarray, floor: float) -> Span:
    """Where the voice of word ``k`` begins and ends: on from its written times while it sounds, inside its ``_room``."""

    def on(t: float, step: int) -> float:
        i = last = int(round(t * 100))
        while 0 <= i < len(env) and abs(i - last) <= PAUSE_S * 100 and abs(i / 100 - t) < REACH_S:
            if env[i] > floor + VOICED_DB:
                last = i + (step > 0)
            i += step
        return last / 100

    a, b = _room(words, k)
    w = words[k]
    return max(a, min(w["t0"], on(w["t0"], -1))), min(b, max(w["t1"], on(w["t1"], 1)))


def timed(made: list[dict], pieces: list[dict]) -> list[dict]:
    """The repairs that were made, each with the time ``t`` it has in the edit as it is now."""
    out = []
    for fix in made:
        at = fix["move"][1] if "move" in fix else fix["out"][0]
        edge = "src0" if fix.get("side") == "start" else "src1"
        p = min(pieces, key=lambda p: abs(p[edge] - at))  # noqa: B023 - the cut itself, not a cold open that plays the place too
        out.append(fix | {"t": round(float(p["out0"]) + min(max(at, p["src0"]), p["src1"]) - float(p["src0"]), 3)})
    return out


def apply(
    pieces: list[dict],
    fixes: list[dict],
    fps: float,
    avoid: Sequence[Span],
    ok: Callable[[list[dict]], bool],
    hold: Sequence[Span] = (),
    scenes: Sequence[float] = (),
) -> tuple[list[dict], list[dict]]:
    """``pieces`` (playing order) with the cuts moved, on whole frames, and the fixes that were made. A fix whose cut is
    no longer there, that would play a stretch of ``avoid``, take out some of ``hold``, or that the cut's own rules refuse
    (``ok``) is left out. A piece that now runs over one of the recording's own cuts (``scenes``) says so (``over``), and its
    picture is held there (``rushes.holds``)."""
    made = []
    for fix in fixes:
        new = [dict(p) for p in pieces]
        if "move" in fix:
            here, to = fix["move"]
            key = "src0" if fix["side"] == "start" else "src1"
            i = next((i for i, p in enumerate(new) if abs(float(p[key]) - here) <= 1.5 / fps), None)
            if i is None:
                continue
            to = (np.floor if key == "src0" else np.ceil)(to * fps - 1e-6) / fps
            for p in new[:i] + new[i + 1 :]:  # up to the next kept part, never into it
                if key == "src1" and here - 1e-6 <= p["src0"] < to:
                    to = p["src0"]
                elif key == "src0" and to < p["src1"] <= here + 1e-6:
                    to = p["src1"]
            lo, hi = sorted((float(new[i][key]), float(to)))
            if any(a < hi and lo < b for a, b in avoid):
                continue
            if crossed := [c for c in scenes if lo - 1 / fps - 1e-6 <= c < hi and (key == "src1" or c > lo)]:
                new[i]["over"] = [min(crossed), hi] if key == "src1" else [lo, max(crossed)]
            new[i][key] = round(float(to), 4)
        else:
            a, b = np.ceil(fix["out"][0] * fps - 1e-6) / fps, np.floor(fix["out"][1] * fps + 1e-6) / fps
            least = 0.5 / fps
            if b <= a or any(s0 < b - least and a + least < s1 for s0, s1 in hold):
                continue
            # the word may sound on both sides of a cut: every piece that plays some of the stretch is trimmed
            cut = [p["src0"] < b - least and a + least < p["src1"] for p in new]
            if not any(cut):
                continue
            new = [
                q
                for p, hit in zip(new, cut, strict=True)
                for q in ([p | {"src1": round(float(a), 4)}, p | {"src0": round(float(b), 4)}] if hit else [p])
                if not hit or q["src1"] - q["src0"] >= 0.12
            ]
        if new != pieces and new and ok(new):
            pieces = new
            made.append(fix)
    return pieces, made
