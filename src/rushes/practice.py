"""Editing practice a program can check on a finished video. Each function is pure: records and frames in, ``(ok, facts)``
out, with ``ok`` None when there is nothing to judge. The qa family ``practice_family`` and ``master_speech_family``
(``rushes.stages.qa``) read the run and report every finding as a warning, never a failure.

- ``starts_soon``: someone speaks, or something moves, within ``START_S`` of the first frame.
- ``zoom_across_cut``: no zoom runs on through a cut the viewer can see.
- ``graphics_on_word``: a graphic enters at most ``GRAPHIC_LEAD_S`` before the word it belongs to.
- ``end_screen_captions``: no caption where the end screen puts its video and its subscribe button.
- ``words_audible``: every word the finished voice says alone is still heard in the mix.

Invariants:
- A silent, still opening is reported. Test: tests/test_practice.py::test_a_dead_opening_is_reported
- A cut the viewer cannot see is no cut for a zoom. Test: tests/test_practice.py::test_a_zoom_over_a_hidden_cut_is_allowed
- A word the recogniser misses in the voice alone is never blamed on the mix. Test: tests/test_practice.py::test_a_word_missed_in_the_voice_alone_is_not_hidden
- A stretch the recogniser skipped is read again before a word is blamed on the mix. Test: tests/test_practice.py::test_a_skipped_stretch_is_not_hidden
- Every check only warns. Test: tests/test_practice.py::test_the_checks_only_warn
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from typing import Any

import numpy as np

from .render.camera import Seg, transform_at
from .speech_check import token

START_S = 1.0
ACTION_GAP_S = 0.2  # frames this far apart are compared
ACTION_LEVEL = 15  # gray levels a pixel changes by; camera noise on a small averaged frame stays under it
ACTION_SHARE = 0.02  # share of the picture that changes when something happens

ZOOM_RATE = 5e-5  # scale per frame under which the picture stands still (the end of an eased move)
SAME_ZOOM = 0.01  # a bigger scale step at the cut is a new framing, not one zoom running on

GRAPHIC_LEAD_S = 0.5
WORD_WINDOW_S = 5.0  # a card's own number is looked for this long after the card enters
SPOKEN_KINDS = frozenset({"stat-card", "quote-card", "link-card", "phrase-card", "callout"})

AROUND_S = 1.5  # sound read on each side of a word that seems hidden
MOST_STRETCHES = 12  # read again at most; the rest is reported as not checked


def picture_action(frames: np.ndarray, fps: float) -> float:
    """The largest share of the picture that changes within ``ACTION_GAP_S`` (``frames``: small gray frames)."""
    gap = max(1, round(ACTION_GAP_S * fps))
    if len(frames) <= gap:
        return 0.0
    small = frames.astype(np.int16)
    return float((np.abs(small[gap:] - small[:-gap]) > ACTION_LEVEL).mean(axis=(1, 2)).max())


def speaks_soon(first_word: float | None) -> bool:
    return first_word is not None and first_word <= START_S + 1e-6


def starts_soon(first_word: float | None, action: float | None) -> tuple[bool, dict]:
    """``first_word``: when the first word starts (master time, None without speech). ``action``: `picture_action` of
    the first ``START_S`` seconds (None: not measured, a voice opens the video)."""
    ok = speaks_soon(first_word) or (action or 0.0) >= ACTION_SHARE
    word = None if first_word is None else round(first_word, 3)
    return ok, {"time": 0.0, "first_word_s": word, "action": None if action is None else round(action, 4), "limit_s": START_S}


def _is_cut(a: dict, b: dict, fps: float) -> bool:
    """Whether the source jumps between two neighbouring pieces."""
    return a.get("rush", "main") != b.get("rush", "main") or abs(float(b["src0"]) - float(a["src1"])) > 0.5 / fps


def zoom_across_cut(
    pieces: list[dict], segs: list[Seg], cuts: list[dict], hidden: set[int], fps: float
) -> tuple[bool | None, dict]:
    """``cuts``: the records of ``work/moves.json``, whose ``exempt`` says why a cut is not seen (the face does not
    jump, or B-roll covers it). ``hidden``: more cut frames nobody sees."""
    if not segs or len(pieces) < 2:
        return None, {}
    unseen = {int(c["f"]) for c in cuts if str(c.get("exempt") or "").startswith(("no visible jump", "hidden under"))} | hidden
    found, passed = [], 0
    for a, b in zip(pieces, pieces[1:]):
        f = round(float(b["out0"]) * fps)
        if f < 2 or not _is_cut(a, b, fps):
            continue
        s = [transform_at(segs, k)[0] for k in (f - 2, f - 1, f, f + 1)]
        before, after = s[1] - s[0], s[3] - s[2]
        if min(abs(before), abs(after)) < ZOOM_RATE or before * after < 0 or abs(s[2] - s[1]) > SAME_ZOOM:
            continue
        if f in unseen:
            passed += 1
        else:
            found.append({"t": round(f / fps, 3), "scale": round(s[2], 4)})
    return not found, {"cuts": found[:50], "count": len(found), "over_unseen_cuts": passed}


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)))


def own_word(cue: dict, anchored: float | None, words: list) -> float | None:
    """When the word a graphic belongs to is said (edit time): the number its title shows when that number is said near
    it, else the phrase or sentence it is tied to (``anchored``)."""
    want = _numbers(str((cue.get("params") or {}).get("title") or ""))
    at = float(cue["out0"])
    if want:
        near = [
            float(w[0]) for w in words if at - WORD_WINDOW_S <= float(w[0]) <= at + WORD_WINDOW_S and want & _numbers(str(w[2]))
        ]
        if near:
            return min(near)
    return anchored


def graphics_on_word(cues: list[tuple[dict, float | None]], words: list) -> tuple[bool | None, dict]:
    """``cues``: each graphic with the time of the phrase or sentence it is tied to. Titles, chapters, name labels and
    end cards belong to no word."""
    early, looked = [], 0
    for cue, anchored in cues:
        if cue.get("kind") not in SPOKEN_KINDS or (said := own_word(cue, anchored, words)) is None:
            continue
        looked += 1
        lead = said - float(cue["out0"])
        if lead > GRAPHIC_LEAD_S + 1e-6:
            early.append(
                {"id": cue.get("id"), "t": round(float(cue["out0"]), 3), "word_s": round(said, 3), "lead_s": round(lead, 3)}
            )
    return (None, {}) if not looked else (not early, {"early": early[:50], "checked": looked, "limit_s": GRAPHIC_LEAD_S})


def _touch(a: tuple, b: tuple) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def end_screen_captions(captions: list[dict], areas: list[dict], window: tuple[float, float]) -> tuple[bool | None, dict]:
    """``areas``: where the end screen puts its elements (``{kind, x, y, w, h}`` of the frame). ``window``: when it
    shows, edit time."""
    if not areas or window[1] <= window[0]:
        return None, {}
    hits = []
    for c in captions:
        if not c.get("box") or float(c["t0"]) >= window[1] or float(c["t1"]) <= window[0]:
            continue
        box = tuple(float(v) for v in c["box"])
        under = [a["kind"] for a in areas if _touch(box, (a["x"], a["y"], a["w"], a["h"]))]
        if under:
            hits.append({"t": round(max(float(c["t0"]), window[0]), 3), "areas": sorted(set(under))})
    return not hits, {"window_s": [round(window[0], 3), round(window[1], 3)], "hits": hits[:50]}


def unheard(planned: list[dict], heard: list[list]) -> set[int]:
    """Positions of the planned words that are not among the heard ones, in order."""
    want, got = [token(p["w"]) for p in planned], [token(h[2]) for h in heard if token(h[2])]
    blocks = difflib.SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()
    return set(range(len(want))) - {b.a + k for b in blocks for k in range(b.size)}


def covering(word: dict, sounds: list[dict]) -> str | None:
    """The sound that plays over a word: an effect before a music bed (``sounds``: ``{t0, t1, kind, name}``)."""
    over = [s for s in sounds if s["t0"] < float(word["t1"]) and float(word["t0"]) < s["t1"]]
    hit = min(over, key=lambda s: s["kind"] != "effect", default=None)
    return hit and f"{hit['kind']} {hit['name']}".strip()


def _stretches(words: list[dict]) -> list[tuple[float, float]]:
    """``words`` (in order) as a few short stretches with ``AROUND_S`` of sound on each side."""
    out: list[tuple[float, float]] = []
    for w in words:
        a, b = max(0.0, float(w["t0"]) - AROUND_S), float(w["t1"]) + AROUND_S
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def words_audible(
    planned: list[dict], missing: set[int], sounds: list[dict], read: Callable[[str, tuple[float, float]], list[list] | None]
) -> tuple[bool | None, dict[str, Any]]:
    """``missing``: the planned words not heard in the finished mix (`unheard`). ``read(which, stretch)`` transcribes a
    stretch of the ``mix`` or of the ``voice`` alone, without music and effects (None: cannot be read).

    One reading of a whole video is no proof: a recogniser can skip many seconds. So the stretch around each missing
    word under a sound is read again, from both. A word is hidden when the mix still lacks it and the voice alone says
    it: a word the recogniser misses there too is not the mix's fault."""
    suspects = {k: by for k in sorted(missing) if (by := covering(planned[k], sounds))}
    info: dict[str, Any] = {"hidden": [], "suspects": len(suspects)}
    spans = _stretches([planned[k] for k in suspects])
    if len(spans) > MOST_STRETCHES:
        info["not_checked_from_s"] = round(spans[MOST_STRETCHES][0], 3)
    for span in spans[:MOST_STRETCHES]:
        inside = [k for k, p in enumerate(planned) if span[0] <= float(p["t0"]) and float(p["t1"]) <= span[1]]
        mix, voice = read("mix", span), read("voice", span)
        if mix is None or voice is None:
            return None, {"suspects": len(suspects), "note": "the voice without music and effects could not be read"}
        part = [planned[k] for k in inside]
        hidden = unheard(part, mix) - unheard(part, voice)
        info["hidden"] += [
            {"t": round(float(planned[k]["t0"]), 3), "word": planned[k]["w"], "by": suspects[k]}
            for n, k in enumerate(inside)
            if n in hidden and k in suspects
        ]
    return not info["hidden"], info
