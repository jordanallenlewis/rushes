"""Pauses between spoken words: what the edit plans to keep, and whether the finished video keeps to it (issue #940).

The cut writes every pause it leaves in on purpose into ``work/edl.json`` ``pauses``, with its length and the reason. The
last check (``pauses`` in ``rushes.stages.qa``) measures the pauses of the finished edit against that list. A pause on the
list may be as long as planned; every other pause has to stay within ``qa.max_pause``.

A pause gets on the list only for a reason, never because it is there:

- ``pace``: within ``cut.max_pause``. ``point``: the beat after a key point, within ``cut.key_pause``.
- ``sound``: an edit cut by sound (``cut.engine`` silence or auto-editor) keeps what can be heard, a tool or a game. The
  pause must hold such sound: a quiet stretch in it that is longer than the cut allows takes it off the list.
- ``picture``: the shots were chosen by the picture (``highlights``). ``whole``: the edit cuts nothing (``none``).
- ``loud``: something much louder than the voice happens in it (``rushes.loud_moments``).
- ``asked``: a person decided that this stretch plays whole. ``opening``: between the line copied to the head and the start.

Invariants:
- A pause nobody planned fails, with its time and the words around it. Test: tests/test_planned_pauses.py::test_a_pause_nobody_planned_fails_with_its_time_and_words
- A pause clearly longer than planned fails. Test: tests/test_planned_pauses.py::test_a_pause_clearly_longer_than_planned_fails
- The noise of an empty room is no reason to keep a pause. Test: tests/test_planned_pauses.py::test_noise_of_the_room_is_no_reason_for_a_pause
"""

from __future__ import annotations

import math
from collections.abc import Collection, Iterable
from pathlib import Path

import numpy as np

from . import trims as trimlib
from .timeline import from_dicts, words_in_pieces

HOP = 0.01
LISTED_S = 0.3  # shorter gaps are the rhythm of speech, not pauses
LONGER_S = 0.15  # a pause this much over its plan is clearly longer (as cut.PAUSE_NOTE for the cut's own limit)
ROOM_DB = 6.0  # sound this far over the quietest tenth of the take is something that happens, not the room
NEAR_VOICE_DB = 15.0  # an even sound this close to the voice is part of the place (a machine, a river), not its silence
AROUND = 3  # words named on each side of a pause

WHY = {
    "pace": "within the longest pause of this style",
    "point": "a beat after an important line",
    "sound": "the sound of the place fills it, with no silence longer than this style allows",
    "picture": "the shot was chosen for its picture",
    "whole": "this edit cuts nothing out",
    "loud": "something much louder than the voice happens in it",
    "asked": "you chose to keep this part whole",
    "opening": "a beat between the opening line and the start",
}


def _net(a: float, b: float, sting: tuple[float, float] | None) -> float:
    """Seconds from ``a`` to ``b`` without the intro sting that plays between them."""
    return b - a - (max(0.0, min(b, sting[1]) - max(a, sting[0])) if sting else 0.0)


def sting_span(edl: dict) -> tuple[float, float] | None:
    """Where an intro inside the edit plays (output time)."""
    intro = edl.get("intro") or {}
    if intro.get("place") != "after_hook":
        return None
    return float(intro["at"]), float(intro["at"]) + float(intro["duration"])


# ------------------------------------------------------------------------------------------------ what the cut plans
def _heard(wav: Path, words: list[dict], silence_db: float) -> np.ndarray:
    """Per 10 ms of the take: is there sound that a cut by sound keeps? Over ``silence_db`` at its peak, as the engine
    measures, and more than the even noise of the room."""
    import soundfile as sf  # noqa: PLC0415

    info = sf.info(str(wav))
    n = max(1, int(round(info.samplerate * HOP)))
    level, peak = [np.zeros(0)], [np.zeros(0)]
    for block in sf.blocks(str(wav), blocksize=n * 6000, dtype="float32", always_2d=True):
        level.append(trimlib.envelope(block, info.samplerate, HOP))
        top = np.abs(block).max(axis=1)
        peak.append(np.concatenate([top, np.zeros(-len(top) % n)]).reshape(-1, n).max(axis=1))
    env, tops = np.concatenate(level), np.concatenate(peak)
    if not len(env):
        return np.zeros(0, bool)
    spoken = [env[int(w["t0"] / HOP) : int(w["t1"] / HOP) + 1] for w in words]
    voice = float(np.median(np.concatenate(spoken))) if any(len(s) for s in spoken) else float(np.max(env))
    room = min(float(np.percentile(env, 10)) + ROOM_DB, voice - NEAR_VOICE_DB)
    return (tops > 10 ** (silence_db / 20)) & (env > room)


def _longest_quiet(pieces: list[dict], t0: float, t1: float, heard: np.ndarray) -> float:
    """The longest stretch without sound between two output times, joins included."""
    parts = [np.ones(1, bool)]
    for p in pieces:
        a, b = max(p["out0"], t0), min(p["out1"], t1)
        if b > a:
            at = p["src0"] - p["out0"]
            parts.append(heard[int((a + at) / HOP) : math.ceil((b + at) / HOP)])
    loud = np.flatnonzero(np.concatenate([*parts, np.ones(1, bool)]))
    return float(np.max(np.diff(loud)) - 1) * HOP


def _shown(pieces: list[dict], t0: float, t1: float, spans: Iterable[tuple[float, float]]) -> float:
    """Seconds of ``t0``..``t1`` (output) that show these stretches of the recording."""
    got = 0.0
    for p in pieces:
        a, b = max(t0, p["out0"]), min(t1, p["out1"])
        if b > a:
            at = p["src0"] - p["out0"]
            inside = sorted((max(a + at, s0), min(b + at, s1)) for s0, s1 in spans if min(b + at, s1) > max(a + at, s0))
            end = -math.inf
            for s0, s1 in inside:  # overlapping stretches count once
                got += max(0.0, s1 - max(s0, end))
                end = max(end, s1)
    return got


def planned(
    ctx,  # noqa: ANN001 - rushes.pipeline.Ctx
    pieces: list[dict],
    words: list[dict],
    sents: list[dict],
    left_out: Collection[int],
    E: dict,
    engine: str,
    *,
    asked: Iterable[tuple[float, float]] = (),
    loud: Iterable[tuple[float, float]] = (),
    sting: tuple[float, float] | None = None,
) -> list[dict]:
    """The pauses of the edit that are there on purpose: ``[{t0, t1, s, kind, why}]`` in output time.

    ``left_out``: words a trim removed. ``E``: the cut's settings (``key_sids`` among them). ``asked``: stretches of the
    recording a person decided to play whole (kept sentences, a wait put back in Review, an approved storyboard).
    ``loud``: the stretches kept for their sound. Around either, the pause may be as long as anywhere else."""
    by_i = {int(w["i"]): w for w in words if not w.get("unheard") and int(w["i"]) not in left_out}
    out = words_in_pieces([{"w": i, "t0": w["t0"], "t1": w["t1"]} for i, w in by_i.items()], from_dicts(pieces))
    sent_of = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
    opening = max((p["out1"] for p in pieces if p.get("cold_open")), default=None)
    spans, moments, keys = list(asked), list(loud), E.get("key_sids") or set()
    most = float(E["max_pause"])
    after_point = max(most, float(E.get("key_pause", most)))
    rolls = float(E["pre_roll"]) + float(E["post_roll"])
    heard: np.ndarray | None = None
    rows = []
    for (_a0, t0, i), (t1, _b1, j) in zip(out, out[1:]):
        s = _net(t0, t1, sting)
        if s < LISTED_S:
            continue
        point = sent_of.get(i) in keys and sent_of.get(j) != sent_of.get(i)
        kind = None
        if s <= most + LONGER_S:
            kind = "pace"
        elif engine == "words" and point and s <= after_point + LONGER_S:
            kind = "point"
        elif any(a - 0.01 <= by_i[i]["t0"] and by_i[j]["t1"] <= b + 0.01 for a, b in spans) or (
            spans and s - _shown(pieces, t0, t1, spans) <= (after_point if point else most) + LONGER_S
        ):
            kind = "asked"
        elif moments and s - _shown(pieces, t0, t1, [*spans, *moments]) <= (after_point if point else most) + LONGER_S:
            kind = "loud"
        elif opening is not None and t0 <= opening <= t1 and s <= E["post_roll"] + E.get("lead_in", 0.0) + LONGER_S:
            kind = "opening"
        elif engine in ("highlights", "none"):
            kind = "picture" if engine == "highlights" else "whole"
        elif engine in ("silence", "auto-editor"):
            if heard is None:
                heard = _heard(ctx.w("voice.wav"), list(by_i.values()), float(ctx.p("cut.silence_db", -35)))
            if _longest_quiet(pieces, t0, t1, heard) <= max(most, rolls) + LONGER_S:
                kind = "sound"
        if kind:
            rows.append({"t0": round(t0, 3), "t1": round(t1, 3), "s": round(s, 3), "kind": kind, "why": WHY[kind]})
    return rows


# ------------------------------------------------------------------------------------------------ what the check finds
def gaps(words: list[list], sting: tuple[float, float] | None = None) -> list[tuple[int, float]]:
    """``(index of the word before, seconds)`` of every gap between the heard words."""
    return [(k, _net(float(a[1]), float(b[0]), sting)) for k, (a, b) in enumerate(zip(words, words[1:]))]


def over(words: list[list], plan: list[dict] | None, limit: float, sting: tuple[float, float] | None = None) -> list[dict]:
    """The pauses of the finished edit that are not as planned: ``[{t, s, limit_s, planned_s, before, after}]``.

    ``words``: ``[[t0, t1, text]]`` in output time. ``limit``: the longest pause that needs no plan (``qa.max_pause``)."""
    rows = []
    for k, s in gaps(words, sting):
        if s <= limit:
            continue
        t0, t1 = float(words[k][1]), float(words[k + 1][0])
        here = [
            float(p["s"])
            for p in plan or []
            if min(t1, float(p["t1"])) - max(t0, float(p["t0"])) >= 0.5 * (float(p["t1"]) - float(p["t0"]))
        ]
        most = max([limit, *(x + LONGER_S for x in here)])
        if s > most + 1e-6:
            rows.append(
                {
                    "t": round(t0, 3),
                    "s": round(s, 2),
                    "limit_s": round(max([limit, *here]), 2),
                    **({"planned_s": round(max(here), 2)} if here else {}),
                    "before": " ".join(str(w[2]) for w in words[max(0, k + 1 - AROUND) : k + 1]),
                    "after": " ".join(str(w[2]) for w in words[k + 1 : k + 1 + AROUND]),
                }
            )
    return rows
