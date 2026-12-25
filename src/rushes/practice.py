"""Editing practice a program can check on a finished video. Each function is pure: records and frames in, ``(ok, facts)``
out, with ``ok`` None when there is nothing to judge. The qa family ``practice_family`` and ``master_speech_family``
(``rushes.stages.qa``) read the run and report every finding as a warning, never a failure.

- ``starts_soon``: someone speaks, or something moves, within ``START_S`` of the first frame.
- ``graphics_on_word``: a graphic enters at most ``GRAPHIC_LEAD_S`` before the word it belongs to.
- ``end_screen_captions``: no caption where the end screen puts its video and its subscribe button.
- ``opens_on_content``: the first sentence is no greeting.
- ``ends_on_thought``: the last sentence is no goodbye.
- ``effects_vary``: no sound effect plays more than ``SAME_EFFECT`` times in a row.
- ``words_audible``: every word the finished voice says alone is still heard in the mix.

Invariants:
- A silent, still opening is reported. Test: tests/test_practice.py::test_a_dead_opening_is_reported
- A word the recogniser misses in the voice alone is never blamed on the mix. Test: tests/test_practice.py::test_a_word_missed_in_the_voice_alone_is_not_hidden
- A stretch the recogniser skipped is read again before a word is blamed on the mix. Test: tests/test_practice.py::test_a_skipped_stretch_is_not_hidden
- A greeting inside a sentence about something is no greeting. Test: tests/test_practice.py::test_only_a_real_greeting_or_goodbye_counts
- Every check only warns. Test: tests/test_practice.py::test_the_checks_only_warn
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from typing import Any

import numpy as np

from .speech_check import token

START_S = 1.0
ACTION_GAP_S = 0.2  # frames this far apart are compared
ACTION_LEVEL = 15  # gray levels a pixel changes by; camera noise on a small averaged frame stays under it
ACTION_SHARE = 0.02  # share of the picture that changes when something happens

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


SAME_EFFECT = 3
_SENTENCE_END = re.compile(r"[.!?…]['\")\]»”]*$")
# How people greet and leave, in the languages Rushes has word rules for. A sentence counts only when it holds nothing
# else: one of the words at its heart and, around it, only what goes with a greeting.
_GREET = re.compile(
    r"\b(?:hi|hello|hey|welcome|good (?:morning|evening|afternoon)|what'?s up|hallo|hi|willkommen|servus"
    r"|guten (?:tag|morgen|abend)|bonjour|salut|bienvenue|hola|bienvenid[oa]s|buenos días|ciao|benvenut[io]|buongiorno|olá"
    r"|bem-vind[oa]s|bom dia|hoi|welkom|goedemorgen)\b"
)
_WITH_A_GREETING = frozenset(
    "and to my our the this another a back again there you all everyone everybody guys friends folks people youtube internet "
    "channel show video vlog podcast episode today it's me i'm here so what what's is going on well okay um uh "
    "und zu zurück zusammen leute freunde alle ihr meinem unserem kanal video heute herzlich "
    "et à tous sur ma chaîne et a todos amigos mi canal al de nuevo e tutti ragazzi sul mio canale "
    "e pessoal gente ao meu no en op mijn kanaal allemaal vrienden bij".split()
)
_LEAVE = re.compile(
    r"\b(?:(?:good ?)?bye|see (?:you|ya)|take care|next time|(?:thanks|thank you)(?: (?:so|very) much| again| all| everyone| guys)*"
    r" for (?:watching|listening|tuning in|being here)|subscribe|tschüss|auf wiedersehen|bis (?:bald|dann|zum nächsten mal)"
    r"|danke fürs zuschauen|au revoir|à bientôt|merci d'avoir regardé|adiós|hasta (?:luego|pronto|la próxima)"
    r"|gracias por ver|ciao|arrivederci|alla prossima|grazie per aver guardato|tchau|até (?:logo|a próxima)|obrigad[oa] por assistir"
    r"|tot (?:ziens|de volgende keer)|bedankt voor het kijken)\b"
)
_WITH_A_GOODBYE = frozenset(
    "and so then okay well until in the next one video episode week time soon later there you all everyone everybody guys "
    "friends folks thanks thank much very again for watching listening tuning being here please don't forget to like comment "
    "share subscribe hit ring press smash the bell button notification notifications icon down below channel my our this have a good great nice day one i'll i will we we'll hope bye now "
    "und dann vielen dank euch allen leute macht's gut et à tous la prochaine merci y muchas gracias a todos el vídeo video "
    "e grazie a tutti il pessoal obrigado o allemaal dank jullie wel en".split()
)


def _plain(sentence: str) -> str:
    return " ".join(re.sub(r"[^\w' -]+", " ", sentence.casefold().replace("’", "'")).split())


def _only(sentence: str, heart: re.Pattern[str], around: frozenset[str]) -> bool:
    said = _plain(sentence)
    rest, found = heart.subn(" ", said)
    return bool(found) and all(word in around for word in rest.split())


def _sentences(words: list) -> list[tuple[float, str]]:
    """The words of the edit (``[t0, t1, word]``) as sentences, each with the time it starts."""
    out: list[tuple[float, str]] = []
    part: list = []
    for k, w in enumerate(words):
        part.append(w)
        if _SENTENCE_END.search(str(w[2])) or k == len(words) - 1:
            out.append((float(part[0][0]), " ".join(str(x[2]).strip() for x in part)))
            part = []
    return out


def opens_on_content(words: list) -> tuple[bool | None, dict]:
    if not (said := _sentences(words)):
        return None, {}
    t, first = said[0]
    ok = not _only(first, _GREET, _WITH_A_GREETING)
    return ok, {"time": round(t, 3), "said": "" if ok else first[:120]}


# "I will see you." says what someone will do; "see you" and "I'll see you in the next one" are goodbyes.
_ABOUT_SEEING = re.compile(r"(?:i|we)(?:(?:'ll| will)? see (?:you|ya)| (?:can|could) see (?:you|ya)(?: \w+)*)")


def ends_on_thought(words: list) -> tuple[bool | None, dict]:
    if len(said := _sentences(words)) < 2:
        return None, {}
    t, last = said[-1]
    ok = not _only(last, _LEAVE, _WITH_A_GOODBYE) or bool(_ABOUT_SEEING.fullmatch(_plain(last)))
    return ok, {"time": round(t, 3), "said": "" if ok else last[-120:]}


def effects_vary(events: list[dict]) -> tuple[bool | None, dict]:
    """``events``: the effects in the video. One sound made anew each time still counts as the same (``whoosh-soft@…``)."""
    rows = [(float(e["t"]), str(e["asset"]).split("@")[0]) for e in events if e.get("asset")]
    if not rows:
        return None, {}
    longest: list = []
    run: list = []
    for row in sorted(rows):
        run = [*run, row] if run and run[-1][1] == row[1] else [row]
        longest = max(longest, run, key=len)
    return len(longest) <= SAME_EFFECT, {
        "in_a_row": len(longest),
        "limit": SAME_EFFECT,
        "sound": longest[0][1],
        "t": longest[0][0],
    }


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
