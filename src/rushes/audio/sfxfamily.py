"""Sound effects that belong together (#1056): ``sound.sfx_family``.

A family has one sound per kind of moment (its *role*): ``contact`` (a click), ``answer`` (a soft pop), ``sweep`` (a large
movement) and ``grow`` (one thing turns into another). Every moment has a role, a weight and the frame it lands on;
``arrange`` decides which ones sound and when, ``mix`` plays them, and ``check`` measures the rules on the finished mix.
The sounds are made here for the place they go to: a sweep is as long as the words leave room.

A sound goes into a pause where there is one. Where somebody speaks all the time it lies under the words: ``VOICE_DB`` below
each of them, and never on the first frames of a stressed one.
"""

from __future__ import annotations

import math
import zlib
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Sequence
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

from .dsp import db, momentary, undb
from .soundpack import AUTHOR, LICENCE

VERSION = 3  # of the rules and the sounds: another one plays the sounds again
ROLES = ("contact", "answer", "sweep", "grow")
SAY = {"contact": "a click", "answer": "a soft pop", "sweep": "a sweep", "grow": "a growing texture"}
# contact and answer: the tone (Hz); sweep and grow: where the band starts and arrives (Hz); air: how much noise is in the hits
FAMILIES: dict[str, dict] = {
    "soft": {"contact": 1300.0, "answer": 520.0, "sweep": (160.0, 900.0), "grow": (240.0, 1100.0), "air": 0.1},
    "clean": {"contact": 2100.0, "answer": 760.0, "sweep": (220.0, 1700.0), "grow": (380.0, 2100.0), "air": 0.2},
    "deep": {"contact": 820.0, "answer": 320.0, "sweep": (90.0, 520.0), "grow": (130.0, 700.0), "air": 0.05},
}
HITS = ("contact", "answer")
RANGE_DB = 11.0  # dB between the smallest moment and the main one
SMALL_SWEEP = 0.1  # a layout change or the smallest card
LEAD = (4, 8)  # frames a sweep starts before it peaks
HIT_OFF, SWEEP_OFF = 1, 2  # frames a hit, a sweep may peak away from its picture
MERGE = 3  # frames: changes closer than this are one sound
QUIET = 4  # frames of quiet before an important small sound
IMPORTANT = 0.6  # weight from which a small sound is important
HUSH_DB = (12.0, 20.0)  # dB the music goes down for that quiet, and at most where that is not enough
STILL_DB = 6.0  # dB: that quiet lies this far under the loudest moment of the sound
DOWN_S, UP_S = 0.05, 0.08  # s on its way down, and back up
MEET_S = 0.03  # s: a sound and a word are compared over at least this
AFTER_MAIN_S = (0.6, 1.5)  # s without a new sound after the main message: before an important change, before any other
VOICE_DB = 12.5  # dB: every sound lies at least this far under the voice
UNDER_DB = 13.0  # dB: and this far under each word it meets (the check asks for 12)
EASE_MOST = 8.0  # dB: a sound that had to give way by more is left out
PEAK_DB = -5.0  # dBFS on each side: a sound alone stays clear of the last limiter
STRESS = (2, 0.06)  # frames, s: the beginning of a stressed word, which no sound touches, is at least this long
STRESS_LONG_S = 0.1  # s: a shorter word ("a", "is") carries no stress, however loud
NEAR = 5  # words on each side a word is compared with
GUARD_S = 0.05  # s from the words around a pause
TAIL_S = {"contact": 0.03, "answer": 0.09, "sweep": 0.25, "grow": 0.16}
TAIL_MIN_S = 0.015  # a sweep into a word ends this fast
SWELL = 1.6  # how sharply a sweep comes to its peak
STARTS = 0.06  # of its peak: a sweep is heard from its first frame on
VARY = ((0.0, 0.0), (0.25, -0.5), (-0.25, 0.3), (0.12, -0.25))  # (semitones, dB) of the repeats of one sound
STEPS_MOST = 12  # semitones a list climbs at most

SCENE = {  # what a drawn scene does -> role, weight
    "fresh": ("sweep", 0.5),
    "map": ("sweep", 0.5),
    "become": ("grow", 0.6),
    "flow": ("grow", 0.5),
    "count": ("answer", 0.7),
    "share": ("answer", 0.7),
    "number": ("answer", 0.7),
    "show": ("contact", 0.3),
    "beside": ("contact", 0.3),
    "place": ("contact", 0.3),
    "bar": ("contact", 0.3),
}
MOMENT = {
    "transition": ("sweep", 0.0),  # the camera picture comes in: a small change of the layout
    "punch-in": ("contact", 0.2),
    "push-in": ("sweep", 0.2),
    "ken-burns": ("sweep", 0.0),
    "punchline": ("answer", 0.4),
    "laughter": ("answer", 0.4),
    "impact": ("contact", 1.0),
    "hit": ("contact", 0.6),
    "fail": ("sweep", 0.6),
    "win": ("answer", 0.8),
    "reveal": ("sweep", 1.0),
    "scene-change": ("sweep", 0.4),
}
SLOW_S = 0.8  # s: a camera move that takes longer is a slow one
PAUSE_ONLY = ("punchline", "laughter")  # these belong in the pause after the line
CARD = {"link-card": "contact", "phrase-card": "answer"}  # every other card is a movement


# ------------------------------------------------------------------------------------------------ the moments
def graphic(cue: dict) -> tuple[str, float]:
    """A card's role and weight: the larger it is, the more it matters; a new chapter matters whatever its size."""
    box = cue.get("box") or {}
    area = float(box.get("w", 1)) * float(box.get("h", 1))
    kind = str(cue.get("kind"))
    least = 0.5 if kind in ("chapter-card", "title-card") else 0.1
    return CARD.get(kind, "sweep"), round(float(np.clip((area - 0.05) / 0.55, least, 1.0)), 2)


def _lists(changes: list[dict]) -> dict[int, tuple[int, int]]:
    """``{change: (step, the change its list starts with)}``: three or more like changes in a row are a list or a counter.
    Things that stand *beside* the first one count it too."""
    out = {}
    i = 0
    while i < len(changes):
        j = i
        while j < len(changes) and changes[j]["do"] == changes[i]["do"]:
            j += 1
        start = i - (changes[i]["do"] == "beside" and i > 0 and changes[i - 1]["do"] in ("show", "fresh"))
        if j - start >= 3 and SCENE[changes[i]["do"]][0] in HITS:
            out |= {k: (k - start, start) for k in range(i, j)}
        i = j
    return out


def scene_events(scenes: list[dict], fps: float) -> list[dict]:
    """The start of every drawn scene, which covers the whole frame at once, and each change in it. The steps of a list rise."""
    out = []
    for sc in scenes:
        changes = [c for c in sc.get("changes") or [] if c["do"] in SCENE]
        if not changes:
            continue
        f0 = int(sc.get("f0", changes[0]["f"]))
        opens = {"kind": "scene", "t": f0 / fps, "ref": f"{sc['id']}:opens", "role": "sweep", "weight": 0.8}
        out.append(opens | {"clip": str(sc.get("clip") or ""), "opens": True})
        lists = _lists(changes)
        for i, c in enumerate(changes):
            role, weight = SCENE[c["do"]]
            after = min((x["f"] for x in changes if x["f"] > c["f"]), default=None)
            e = {
                "kind": "scene",
                "t": c["f"] / fps,
                "ref": f"{sc['id']}:{c['do']}:{c.get('of') or i}",
                "role": role,
                "weight": weight,
                "clip": str(sc.get("clip") or ""),
                "first": c["f"] - f0,
                "clear": None if after is None else after - c["f"],
            }
            if i in lists:
                e["step"], e["list"] = lists[i][0], f"{sc['id']}:{lists[i][1]}"
            out.append(e)
    return out


def type_events(groups: list[dict], scenes: list[dict], fps: float) -> list[dict]:
    """The large spoken words: a movement where a scene of them opens, and one answer for each group that appears. The
    picture goes over at once at a cut, else in ``lead`` frames."""
    out = []
    for sc in scenes:
        e = {"kind": "type", "t": sc["f0"] / fps, "ref": f"{sc['id']}:opens", "role": "sweep", "weight": 0.7}
        out.append(e | {"lands": (sc["f0"] + round(0.8 * int(sc.get("lead") or 0))) / fps})
    return out + [{"kind": "type", "t": g["f0"] / fps, "ref": str(g["id"]), "role": "answer", "weight": 0.5} for g in groups]


def zoomed(move: dict, fps: float) -> int:
    """How many frames after its first a camera move is there: a hold at once, a quick zoom when it has zoomed in. A slow
    one never arrives in one place: its sound marks where it starts."""
    path = move.get("path") or []
    scale = [abs(float(p[1]) - float(path[0][1])) for p in path]
    if len(scale) > 1 and max(scale) > 0:
        there = next(k for k, v in enumerate(scale) if v >= 0.9 * max(scale))
    elif move.get("ease") not in (None, "hold"):
        there = round(0.8 * (int(move.get("f1", 0)) - int(move.get("f0", 0))))
    else:
        return 0
    return there if there <= SLOW_S * fps else 0


# ------------------------------------------------------------------------------------------------ which, when, how loud
def stressed(words: Sequence[Sequence[Any]], sound: Any, sr: int) -> list[bool]:
    """Which words are stressed: long enough to carry it, and at their loudest at least as loud as most words around them.
    ``sound``: the voice, by samples."""
    return _stress(words, _tops_python(words, sound, sr))


def _tops_python(words: Sequence[Sequence[Any]], sound: Any, sr: int) -> np.ndarray:
    w = max(1, round(0.02 * sr))
    tops = np.empty(len(words))
    for i, (a, b, *_) in enumerate(words):
        y = _mono(sound[max(0, round(a * sr)) : max(0, round(b * sr))])
        k = len(y) // w
        tops[i] = (y[: k * w].reshape(k, w) ** 2).mean(1).max() if k else -1.0
    return tops


def _stress(words: Sequence[Sequence[Any]], power: np.ndarray) -> list[bool]:
    tops = [float(db(np.sqrt(x))) if x != -1.0 else -120.0 for x in power]
    loud = [t > -119 and t >= median(tops[max(0, i - NEAR) : i + NEAR + 1]) for i, t in enumerate(tops)]
    return [on and float(b) - float(a) >= STRESS_LONG_S - 1e-6 for on, (a, b, *_) in zip(loud, words, strict=True)]


def beginning(fps: float) -> float:
    """How long the beginning of a stressed word is (s): whole frames."""
    return max(STRESS[0], math.ceil(STRESS[1] * fps - 1e-6)) / fps


def _room(peak: float, taken: list[tuple[float, float]], end: float) -> tuple[float, float] | None:
    """What is free around ``peak`` between the ``taken`` spans; None inside one."""
    if any(a < peak < b for a, b in taken):
        return None
    return max((b for _a, b in taken if b <= peak), default=0.0), min((a for a, _b in taken if a >= peak), default=end)


def place(
    e: dict, words: Sequence[Sequence[Any]], fps: float, end: float, silence: tuple[float, float] | None = None
) -> dict | None:
    """The event with its peak ``t``, its start and end: on the frame it belongs to, or as near as its role may lie and the
    words leave room. A pause comes first; else the sound lies ``under`` the words, off the beginning of the stressed ones.
    None without room. ``words``: ``(start, end, stressed)``; one that does not say counts as stressed;
    ``silence``: nothing sounds there."""
    hit = e["role"] in HITS
    off = HIT_OFF if hit else SWEEP_OFF
    f = round(e["at"] * fps)
    lead = 0.003 * fps if hit else LEAD[0] + round((LEAD[1] - LEAD[0]) * e["weight"])
    least = lead if hit else LEAD[0]
    want = TAIL_S[e["role"]]
    onsets = [float(a) for a, _b, *more in words if not more or more[0]]
    pauses = [(a - GUARD_S, b + GUARD_S) for a, b, *_ in words]
    starts = [(a - 1 / fps, a + beginning(fps)) for a in onsets]
    for under, taken in ((False, pauses), (True, starts)):
        if under and e["kind"] in PAUSE_ONLY:
            break
        taken = taken if silence is None else [*taken, silence]
        for d in sorted(range(-off, off + 1), key=lambda d: (abs(d), d)):
            peak = (f + d) / fps
            room = _room(peak, taken, end)
            if room is None or peak - least / fps < room[0] - 1e-6:
                continue
            tail = min(want, room[1] - peak)
            if tail < (want if hit else TAIL_MIN_S) - 1e-6:
                continue
            before = min(lead / fps, peak - room[0])
            if not hit:
                before = int(before * fps + 1e-6) / fps  # whole frames
            span = [peak - before, peak + tail]
            got = {**e, "t": peak, "frame": f + d, "lead_s": before, "tail_s": tail, "span": span, "room": room}
            if under:
                got["under"] = [[float(a), float(b)] for a, b, *_ in words if a < span[1] and b > span[0]]
            if near := [round(a, 4) for a in onsets if span[0] - 1 < a < span[1] + 1]:
                got["stressed"] = near
            return got
    return None


def _touch(a: dict, b: dict) -> bool:
    return abs(a["frame"] - b["frame"]) < MERGE or (a["span"][0] < b["span"][1] and b["span"][0] < a["span"][1])


def _prepare(events: list[dict], fps: float, main: tuple[float, float] | None) -> list[dict]:
    ready = [{**e, "at": round(e.get("lands", e["t"]) * fps) / fps} for e in events]  # the picture has whole frames
    for e in ready:
        e.pop("lands", None)
    if main and (near := [e for e in ready if main[0] - 0.5 <= e["at"] <= main[1] + 0.2]):  # one sound marks it
        top = min(near, key=lambda e: (-e["weight"], e["at"]))
        top["weight"], top["main"] = 1.0, True
    return ready


def arrange(
    events: list[dict],
    words: Sequence[Sequence[Any]],
    fps: float,
    end: float,
    cap: int,
    gap: float,
    main: tuple[float, float] | None,
    mute: set[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    """``(sounds in time order, left out with the reason)``. Each event has ``t`` (its picture), ``role`` and ``weight``, and
    ``lands`` where its picture arrives later than it starts; ``main``: when the main message is said."""
    out: list[dict] = []
    left: list[dict] = []

    def leave(e: dict, why: str) -> None:
        left.append({k: v for k, v in e.items() if k != "room"} | {"reason": why})

    def together(e: dict, kept: dict) -> None:
        leave(e, f"one sound with {kept['ref'] or kept['kind']}, less than {MERGE} frames away")

    ready = _prepare(events, fps, main)
    # changes that come together are one sound: the one that matters most
    groups: list[list[dict]] = []
    for e in sorted(ready, key=lambda e: e["at"]):
        if groups and round(e["at"] * fps) - round(groups[-1][-1]["at"] * fps) < MERGE:
            groups[-1].append(e)
        else:
            groups.append([e])
    # On an ordered transcript only nearby words can affect a placement or its quiet.
    # Keep every word for out-of-order starts or nested spans.
    starts = [w[0] for w in words]
    ends = [w[1] for w in words]
    ordered = starts == sorted(starts) and ends == sorted(ends) and all(a <= b for a, b, *_ in words)
    stressed_words = [i for i, w in enumerate(words) if len(w) == 2 or w[2]]
    reach = 1 + max(TAIL_S.values()) + GUARD_S + (SWEEP_OFF + LEAD[1] + QUIET + 1) / fps
    fit = []
    for group in groups:
        best = max(group, key=lambda e: (e["weight"], e["role"] not in HITS))
        for e in group:
            if e is not best:
                together(e, best)
        quiet = AFTER_MAIN_S[0] if best["weight"] >= IMPORTANT else AFTER_MAIN_S[1]
        near_words = words
        if ordered:
            at = best["at"]
            lo, hi = bisect_left(ends, at - reach), bisect_right(starts, at + reach)
            # Keep a neighbour on either side for _room's default at each edge of the edit.
            i, j = bisect_left(stressed_words, lo), bisect_left(stressed_words, hi)
            lo = stressed_words[i - 1] if i else max(0, lo - 1)
            hi = stressed_words[j] + 1 if j < len(stressed_words) else hi + 1
            near_words = words[lo:hi]
        p = place(best, near_words, fps, end)
        if p and main and not best.get("main") and p["t"] > main[1]:
            p = place(best, near_words, fps, end, (main[1] - 0.1, main[1] + quiet))
            if p is None:
                leave(best, f"kept quiet for {quiet:g} s after the main message")
        elif p is None:
            leave(best, "no pause after it" if best["kind"] in PAUSE_ONLY else "no room off the beginning of the stressed words")
        if p:
            fit.append(p)
    times: list[float] = []
    for e in sorted(fit, key=lambda e: (-e["weight"], e["t"])):
        listed = [k for k in out if "step" in e and k.get("list") == e.get("list")]  # the steps of one list are one event
        others = [k for k in out if k not in listed]
        t = e["t"]
        if any(abs(k["t"] - e["t"]) < gap for k in others):
            leave(e, f"within {gap:g} s of a sound that matters more")
        elif close := next((k for k in out if _touch(k, e)), None):
            leave(e, f"it would run into {close['ref'] or close['kind']}")
        elif listed:
            out.append({**e, "more": True})
        else:
            i = bisect_left(times, t)
            times.insert(i, t)
            first = bisect_right(times, t, key=lambda s: s + 60)
            if any(bisect_left(times, s + 60) - bisect_left(times, s) > cap for s in times[first : i + 1]):
                times.pop(i)
                leave(e, f"over the cap of {cap} per 60 s")
            else:
                out.append(e)
    if mute:  # Reserve the place, but count only audible steps and repeats.
        for e in out:
            if e["id"] in mute:
                leave(e, "muted in review")
        out = [e for e in out if e["id"] not in mute]
    out.sort(key=lambda e: e["t"])
    return _variations(out, fps), sorted(left, key=lambda e: e["t"])


def _variations(out: list[dict], fps: float) -> list[dict]:
    """Apply the repeat pattern and list steps only to sounds that will be heard."""
    n: Counter[str] = Counter()
    heard: Counter[Any] = Counter()
    for k, e in enumerate(out):
        semis, louder = VARY[n[e["role"]] % len(VARY)]
        n[e["role"]] += 1
        if "step" in e:  # a semitone from each step that is heard to the next one that is
            e["step"] = heard[e.get("list")]
            heard[e.get("list")] += 1
        e["semis"] = float(min(e["step"], STEPS_MOST)) if "step" in e else semis
        e["vary_db"] = louder
        if e["role"] in HITS and e["weight"] >= IMPORTANT:
            quiet0 = e["span"][0] - QUIET / fps
            clear = "under" not in e and quiet0 >= e["room"][0] - 1e-6 and (k == 0 or out[k - 1]["span"][1] <= quiet0 + 1e-6)
            if clear:
                e["quiet"] = [quiet0, e["span"][0]]
            else:
                e["weight"], e["softer"] = IMPORTANT - 0.1, "no quiet before it: played as a small one"
        e.pop("room")
        e.pop("more", None)
    return _level_lists(out)


# ------------------------------------------------------------------------------------------------ the sounds
def _even_noise(n: int, sr: int, lo: float, hi: float, lead: int, seed: int) -> np.ndarray:
    """Noise through a band that glides from ``lo`` to ``hi`` until ``lead`` and stays, equally loud throughout."""
    pad = 2048
    rng = np.random.default_rng(seed)
    _, times, z = signal.stft(rng.standard_normal(n + 2 * pad), sr, nperseg=512)
    f = np.fft.rfftfreq(512, 1 / sr)
    pos = np.clip((times * sr - pad) / max(1, lead), 0, 1)
    centre = lo * (hi / lo) ** pos
    mask = np.exp(-0.5 * (np.log2(np.maximum(f[:, None], 20) / centre[None, :]) / 0.6) ** 2)
    _, y = signal.istft(z * mask, sr, nperseg=512)
    y = y[pad : pad + n]
    w = max(1, round(0.01 * sr))
    level = np.sqrt(np.convolve(np.pad(y**2, w, mode="reflect"), np.ones(2 * w + 1) / (2 * w + 1), mode="valid"))
    return y / np.maximum(level, 1e-9)


def sound(family: str, role: str, sr: int, lead_s: float, tail_s: float, semis: float = 0.0) -> tuple[np.ndarray, int]:
    """``(the sound, the sample it peaks on)``."""
    fam, k = FAMILIES[family], 2 ** (semis / 12)
    a, b = max(1, round(lead_s * sr)), max(1, round(tail_s * sr))
    n = a + b
    seed = zlib.crc32(f"{family}/{role}".encode())  # the same grain each time the sound comes back
    if role in HITS:
        t = np.arange(n) / sr
        f, u = fam[role], t * k  # a step up is the same sound played faster, so its pitch is exact
        if role == "contact":
            y = np.sin(2 * np.pi * f * u) * np.exp(-u / 0.006) + 0.3 * np.sin(2 * np.pi * 2.76 * f * u) * np.exp(-u / 0.002)
        else:
            y = np.sin(2 * np.pi * f * (u + 0.006 * (1 - np.exp(-u / 0.012)))) * np.exp(-u / 0.022)
        y = y + fam["air"] * np.random.default_rng(seed).standard_normal(n) * np.exp(-t / 0.002)
        env = np.minimum(1.0, t / 0.002)
    else:
        lo, hi = fam[role]
        y = _even_noise(n, sr, lo * k, hi * k, a, seed)
        if role == "grow":  # grains that come closer together, over a tone that rises with them
            t = np.arange(n) / sr
            rate = 14 + 30 * np.clip(t / max(lead_s, 1e-6), 0, 1)
            beat = np.cumsum(rate) / sr
            y = y * (0.7 + 0.3 * np.cos(2 * np.pi * (beat - beat[min(a, n - 1)]))) + 0.5 * np.sin(
                2 * np.pi * np.cumsum(lo * k * (1 + t / max(lead_s, 1e-6))) / sr
            )
        # it swells into its peak and falls away from it: a round top would have its loudest moment anywhere near it
        env = np.concatenate([STARTS + (1 - STARTS) * ((np.arange(a) + 1) / a) ** SWELL, (1 - np.arange(b) / b) ** SWELL])
    y = y * env
    if role not in HITS:  # chance in the noise must not put its loudest moment elsewhere: it follows the curve
        w = max(1, round(0.01 * sr))
        now, curve = (np.sqrt(np.convolve(x**2, np.ones(w) / w, mode="same")) for x in (y, env))
        top = min(a, n - 1)
        follow = now[top] * curve / max(curve[top], 1e-9) / np.maximum(now, 1e-9)
        y = y * (follow if role == "sweep" else np.minimum(1.0, follow))  # the grains of a texture may dip under it
        for bump in (0.0, 0.1, 0.2, 0.35, 0.5, 0.75):  # and the landing is marked, as little as it takes
            z = y * (1 + bump * np.exp(-(((np.arange(n) - top) / (0.006 * sr)) ** 2)))
            loudest = int(np.argmax(np.convolve(z**2, np.ones(w) / w, mode="same")))
            if abs(loudest - top) <= 0.004 * sr:
                break
        y = z
    fade = min(n, round(0.004 * sr))
    y[n - fade :] *= np.linspace(1, 0, fade)
    if role not in HITS:
        y[:fade] *= np.linspace(0, 1, fade)
    return (y / max(1e-9, np.abs(y).max()) * 0.7).astype(np.float32), a if role not in HITS else round(0.003 * sr)


def record(family: str, role: str) -> dict:
    """The provenance of one sound of a family (work/sfx.json ``assets``)."""
    return {
        "id": f"{family}-{role}",
        "kind": "sfx",
        "origin": "family",
        "licence": LICENCE,
        "source": f"procedural: rushes.audio.sfxfamily, {family}-{role}",
        "author": AUTHOR,
        "title": f"{SAY[role]} of the {family} family",
        "licensed": True,
    }


def hushed(x: np.ndarray, sr: int, hushes: list[list[float]], at: float = 0.0, keep: np.ndarray | None = None) -> np.ndarray:
    """``x`` (which starts at ``at`` s) with the music down in each ``[from, to, dB]``: two frames or so down, straight back up.
    ``keep``: the part of ``x`` that stays, on each side: the voice with the tone of its room."""
    out = x
    runs: list[list[list[float]]] = []
    for h in sorted(hushes):  # those that touch are one curve
        if runs and h[0] - DOWN_S < max(q[1] for q in runs[-1]) + UP_S:
            runs[-1].append(h)
        else:
            runs.append([h])
    for run in runs:
        i = max(0, round((run[0][0] - DOWN_S - at) * sr))
        j = min(len(x), round((max(q[1] for q in run) + UP_S - at) * sr) + 1)
        if j <= i:
            continue
        t = at + np.arange(i, j) / sr
        down = np.max(
            [
                np.interp(t, [h[0] - DOWN_S, h[0], h[1], h[1] + UP_S], [0, 1, 1, 0]) * (h[2] if len(h) > 2 else HUSH_DB[0])
                for h in run
            ],
            axis=0,
        )
        g = undb(-down).astype(np.float32)
        stay = np.zeros(j - i, np.float32)
        if keep is not None and len(part := keep[i:j]):  # the voice may end before the music does
            stay[: len(part)] = _mono(part)
        if x.ndim > 1:
            g, stay = g[:, None], stay[:, None]
        if out is x:
            out = x.copy()
        out[i:j] = stay + (x[i:j] - stay) * g
    return out


def _mono(y: np.ndarray) -> np.ndarray:
    if isinstance(y, np.ndarray) and y.ndim == 2 and y.shape[1] == 2:
        return np.add(y[:, 0], y[:, 1], dtype=np.float64) * 0.5
    return np.asarray(y, np.float64).mean(1) if np.ndim(y) > 1 else np.asarray(y, np.float64)


def voice_gain(base: np.ndarray, voice: np.ndarray, words: Sequence[Sequence[Any]], sr: int) -> float | None:
    """How loud the voice bus is in the mix, on each side; None when the mix is not that bus with something under it."""
    vv = bv = bb = 0.0
    for a, b, *_ in words:
        v = np.asarray(voice[max(0, round(a * sr)) : max(0, round(b * sr))], np.float64)
        y = _mono(base[max(0, round(a * sr)) : max(0, round(b * sr))])
        n = min(len(v), len(y))
        vv, bv, bb = vv + float(v[:n] @ v[:n]), bv + float(v[:n] @ y[:n]), bb + float(y[:n] @ y[:n])
    if not math.isfinite(vv + bv + bb) or vv <= 0 or bb <= 0 or bv <= 0 or 1 - bv * bv / (vv * bb) > 0.1:
        return None
    return bv / vv


def level(e: dict, under_db: float) -> float:
    """How far the sound lies under the voice (dB)."""
    return max(under_db, VOICE_DB) + RANGE_DB * (1 - e["weight"]) - e["vary_db"]


def against(fx: np.ndarray, base: np.ndarray, sr: int) -> float:
    """How far a sound lies over (+) or under (-) what is said at the same time (dB): all of it, or the band speech is
    understood by, whichever is worse."""
    both = np.stack([np.asarray(fx, np.float64), np.asarray(base, np.float64)])
    if len(fx) < 32 or not (both[0] ** 2).mean() > 1e-12:
        return -120.0
    band = signal.sosfilt(signal.butter(4, [300, 3400], btype="bandpass", fs=sr, output="sos"), both)
    return max(float(db(np.sqrt((x[0] ** 2).mean())) - db(np.sqrt((x[1] ** 2).mean()))) for x in (both, band))


def _meets(span: Sequence[float], word: Sequence[Any], sr: int, end: int) -> slice | None:
    """The samples a sound shares with a word; a very short meeting is measured over ``MEET_S``."""
    a, b = max(span[0], float(word[0])), min(span[1], float(word[1]))
    if b <= a:
        return None
    more = max(0.0, MEET_S - (b - a)) / 2
    return slice(max(0, round((a - more) * sr)), min(end, round((b + more) * sr)))


def _envelope(y: np.ndarray, sr: int) -> np.ndarray:
    w = max(1, round(0.01 * sr))
    return np.sqrt(np.convolve(np.asarray(y, np.float64) ** 2, np.ones(w) / w, mode="same"))


def _still(
    base: np.ndarray, keep: np.ndarray | None, sr: int, quiet: Sequence[float], peak_db: float, ref_m: float
) -> float | None:
    """How far the music goes down (dB) for the ``quiet`` before a sound that peaks at ``peak_db``: 0 where it is quiet as it
    is, None where even the most is not enough."""
    a, b = (round(v * sr) for v in quiet[:2])
    whole = np.asarray(base[a:b], np.float64)
    stay = np.zeros((len(whole), 1))
    if keep is not None:
        part = _mono(keep[a:b])  # the voice may end before the music does
        stay[: len(part), 0] = part
    music = whole - stay
    if not len(whole):
        return 0.0
    if db(np.sqrt(np.mean(music**2))) <= ref_m - 35 and db(np.sqrt(np.mean(whole**2))) <= peak_db - STILL_DB - 1:
        return 0.0
    for down in np.arange(HUSH_DB[0], HUSH_DB[1] + 0.1, 2.0):
        if db(np.sqrt(np.mean((stay + music * undb(-down)) ** 2))) <= max(peak_db - STILL_DB - 1, -51):
            return float(down)
    return None


def _small(e: dict) -> dict:
    """The important sound ``e`` as a small one: it has no quiet before it."""
    kept = {k: v for k, v in e.items() if k != "quiet"}
    return kept | {"weight": min(e["weight"], IMPORTANT - 0.1), "softer": "no quiet before it: played as a small one"}


def _level_lists(sounds: list[dict]) -> list[dict]:
    """Where one step of a list is played as a small sound, they all are."""
    small = {e["list"] for e in sounds if "softer" in e and "list" in e}
    return [_small(e) if e.get("list") in small and "softer" not in e else e for e in sounds]


def _give_way(sounds: list[dict], needs: list[float]) -> list[float]:
    """Lower repeats together to preserve their relative levels. A small sweep cannot turn down a reveal."""
    reveal = any(e["role"] == "sweep" and e["weight"] == 1 for e in sounds)
    most: dict[str, float] = defaultdict(float)
    for e, need in zip(sounds, needs, strict=True):
        if reveal and e["role"] == "sweep" and e["weight"] <= SMALL_SWEEP:
            continue
        most[e["role"]] = max(most[e["role"]], need)
    return [max(need, most[e["role"]]) for e, need in zip(sounds, needs, strict=True)]


def _outside_range(sounds: list[dict], levels: list[float]) -> dict[int, float]:
    """Small sweeps outside 8–12 dB below a main sweep, with the worst gap for each."""
    main = [v for e, v in zip(sounds, levels, strict=True) if e["role"] == "sweep" and e["weight"] == 1]
    if not main:
        return {}
    low, high = min(main), max(main)
    missed = {}
    for i, e in enumerate(sounds):
        if e["role"] == "sweep" and e["weight"] <= SMALL_SWEEP:
            gap = max((low - levels[i], high - levels[i]), key=lambda v: abs(v - 10))
            if not 8 - 1e-6 <= gap <= 12 + 1e-6:
                missed[i] = gap
    return missed


def mix(
    base: np.ndarray, sr: int, sounds: list[dict], family: str, ref_m: float, under_db: float, keep: np.ndarray | None = None
) -> tuple[np.ndarray, list[dict], list, list[dict]]:
    """``(the mix with the sounds, their records, where the music goes down, left out with the reason)``. ``ref_m``: the
    voice's loudness; ``keep``: the voice's part of ``base`` on each side, which does not go down with the music."""
    made, left = [], []
    rendered = {}
    for e in sounds:
        met = [at for word in e.get("under", []) if (at := _meets(e["span"], word, sr, len(base))) is not None]
        if met and (keep is None or any(at.stop > len(keep) for at in met)):
            left.append({**e, "reason": "The voice alone could not be measured here, so the sound was left out."})
            continue
        key = e["role"], e["lead_s"], e["tail_s"], e["semis"]
        if key not in rendered:
            y, peak = sound(family, e["role"], sr, e["lead_s"], e["tail_s"], e["semis"])
            loud = float(momentary(np.pad(y, (0, max(0, round(0.4 * sr) - len(y)))), sr).max())
            rendered[key] = y, peak, loud
        y, peak, loud = rendered[key]
        i = round(e["t"] * sr) - peak
        lo, hi = max(0, i), min(len(base), i + len(y))
        one = (y[lo - i : hi - i] * np.sqrt(0.5)).astype(np.float32)
        worst = -120.0  # against the words it meets, at the level it has here
        for at in met:
            part = np.zeros(at.stop - at.start, np.float32)
            k0, k1 = max(lo, at.start), min(hi, at.stop)
            if k1 > k0:
                part[k0 - at.start : k1 - at.start] = one[k0 - lo : k1 - lo]
            worst = max(worst, against(part, _mono(keep[at]), sr))
        if worst + UNDER_DB + ref_m - level(e, under_db) - loud > EASE_MOST:
            left.append({**e, "reason": "the words over it are too quiet"})
        else:
            top = float(db(np.abs(one).max())) if len(one) else -120.0
            made.append((e, lo, hi, one, loud, max(worst + UNDER_DB, top - PEAK_DB), float(db(_envelope(one, sr).max()))))
    played = [m[0] for m in made]
    while True:  # the levels first; then whether the quiet before an important sound is quiet enough for the level it has
        played = _level_lists(played)
        plan = [ref_m - level(e, under_db) - m[4] for e, m in zip(played, made, strict=True)]
        eases = _give_way(played, [g + m[5] for g, m in zip(plan, made, strict=True)])
        downs = [
            _still(base, keep, sr, e["quiet"], m[6] + g - ease, ref_m) if "quiet" in e else 0.0
            for e, m, g, ease in zip(played, made, plan, eases, strict=True)
        ]
        if None not in downs:
            break
        played = [_small(e) if down is None else e for e, down in zip(played, downs, strict=True)]
    levels = [m[4] + g - ease for m, g, ease in zip(made, plan, eases, strict=True)]
    missed = _outside_range(played, levels)
    hushes = [[*(round(v, 4) for v in e["quiet"]), round(down, 1)] for e, down in zip(played, downs, strict=True) if down]
    out = hushed(base, sr, hushes, keep=keep)
    if out is base:
        out = base.copy()
    recs = []
    for i, (e, m, g, ease) in enumerate(zip(played, made, plan, eases, strict=True)):
        if i in missed:
            left.append({**e, "reason": f"The gap would be {missed[i]:.1f} dB, outside the 8 to 12 dB range."})
            continue
        rec = {**e, "asset": f"{family}-{e['role']}", "gain_db": round(g - ease, 2), "M_max": round(levels[i], 1)}
        recs.append(rec | ({"eased_db": round(ease, 2)} if ease > 0 else {}))
        _, lo, hi, one, *_ = m
        out[lo:hi] += (one * np.float32(undb(g - ease)))[:, None]  # both sides alike
    return out, recs, hushes, left


def compose(
    events: list[dict],
    words: Sequence[Sequence[Any]],
    fps: float,
    cap: int,
    gap: float,
    main: tuple[float, float] | None,
    base: np.ndarray,
    sr: int,
    family: str,
    ref_m: float,
    under_db: float,
    keep: np.ndarray | None = None,
    mute: set[str] | None = None,
    *,
    compiled: bool = False,
) -> tuple[np.ndarray, list[dict], list, list[dict]]:
    """`arrange` and `mix`: where a sound has to be left out because the words over it are too quiet, the others are arranged
    again, so its place goes to the next moment and a list climbs without a gap."""
    quiet: list[dict] = []
    while True:
        gone = {e["id"] for e in quiet}
        live = [e for e in events if e["id"] not in gone]
        args = live, words, fps, len(base) / sr, cap, gap, main, mute
        if compiled and len(live) >= 8:
            from ..native.exact import pick
            from ..native.music import sfx_arrange

            sounds, left = pick(
                "sfx_arrange", lambda args=args: sfx_arrange(*args), lambda args=args: arrange(*args), strict=True
            )
        else:
            sounds, left = arrange(*args)
        out, recs, hushes, more = mix(base, sr, sounds, family, ref_m, under_db, keep)
        if not more:
            return out, recs, hushes, sorted([*left, *quiet], key=lambda e: e["t"])
        quiet += more


# ------------------------------------------------------------------------------------------------ the finished mix
class File:
    """A sound file by samples, ``file[a:b]``, so a long film is never in memory whole. ``gain``: the voice bus as it is in
    the mix."""

    def __init__(self, path: Path, gain: float | None = None):
        self.path, self.gain = path, gain
        info = sf.info(str(path))
        self.frames, self.rate = info.frames, info.samplerate

    def __len__(self) -> int:
        return self.frames

    def __getitem__(self, at: slice) -> np.ndarray:
        a, b = max(0, at.start or 0), min(self.frames, self.frames if at.stop is None else at.stop)
        x = sf.read(str(self.path), start=min(a, self.frames), frames=max(0, b - a), dtype="float32", always_2d=True)[0]
        return x if self.gain is None else x.mean(1) * np.float32(self.gain)


def _centroid(y: np.ndarray, sr: int) -> float:
    p = np.abs(np.fft.rfft(y * np.hanning(len(y)), 1 << 15)) ** 2
    f = np.fft.rfftfreq(1 << 15, 1 / sr)
    on = (f > 60) & (f < 12000)
    return float(np.exp(np.sum(p[on] * np.log(f[on])) / max(1e-20, p[on].sum())))


def _tone(y: np.ndarray, sr: int, role: str) -> float:
    """The pitch of a hit in ``y`` (Hz): the one at which a hit of any family fits it best. The strongest line of the
    spectrum is not enough: a quiet pop under a loud word lies in the trace the limiter leaves."""
    n = round((0.003 + TAIL_S[role]) * sr)
    size = 1 << math.ceil(math.log2(len(y) + n))
    heard = np.fft.rfft(y, size)

    def fits(family: str, semis: float) -> float:
        one, _ = sound(family, role, sr, 0.003, TAIL_S[role], semis)
        return float(np.fft.irfft(heard * np.conj(np.fft.rfft(one, size)), size).max() / np.sqrt(np.sum(one**2)))

    best = max(((f, float(k)) for f in FAMILIES for k in np.arange(-2, STEPS_MOST + 2.5, 0.5)), key=lambda c: fits(*c))
    fine = max(np.arange(best[1] - 0.5, best[1] + 0.51, 0.05), key=lambda k: fits(best[0], float(k)))
    return FAMILIES[best[0]][role] * 2 ** (float(fine) / 12)


def _match(y: np.ndarray, sr: int, e: dict, family: str) -> tuple[bool, float, int, int]:
    """``(whether y holds the sound of this family for this kind of moment more than any other family's or kind's, how loud
    that sound is in it on both sides, the samples it is heard from and peaks at)``. Matched against the sound itself: the last limiter moves a loud voice a little,
    and that trace is no part of a quiet sound."""
    size = 1 << math.ceil(math.log2(2 * len(y) + 1))
    heard = np.fft.rfft(y, size)

    def fits(name: str, role: str) -> tuple[float, np.ndarray, int]:
        hit = role in HITS
        tail = TAIL_S[role] if hit else max(TAIL_MIN_S, e["tail_s"])
        one, _ = sound(name, role, sr, 0.003 if hit else max(e["lead_s"], 0.02), tail, e["semis"])
        fit = np.fft.irfft(heard * np.conj(np.fft.rfft(one, size)), size)
        at = int(np.argmax(fit))
        return float(fit[at] / np.sqrt(np.sum(one**2))), one, at if at < len(y) else at - size

    got = {(f, r): fits(f, r) for f in FAMILIES for r in ROLES}
    much, one, at = got[family, e["role"]]
    env = _envelope(one, sr)
    first = at + int(np.flatnonzero(env > env.max() * 0.03)[0])
    alone = float(momentary(np.pad(one, (0, max(0, round(0.4 * sr) - len(one)))), sr).max())
    gain = much / float(np.sqrt(np.sum(one**2)))
    return max(got, key=lambda c: got[c][0]) == (family, e["role"]), alone + float(db(gain)) + 3.01, first, at + int(env.argmax())


def _over_bed(fx: np.ndarray, bed: np.ndarray, sr: int, top: int) -> float:
    """How far a sound stands out from what plays with it (dB), at its loudest and where its own energy lies."""
    w = round(0.03 * sr)
    a = max(0, min(top - w // 2, len(fx) - w))
    p, q = (np.abs(np.fft.rfft(x[a : a + w] * np.hanning(len(x[a : a + w])))) ** 2 for x in (fx, bed))
    own = p > p.max() / 10
    return float(10 * np.log10(max(1e-20, p[own].sum()) / max(1e-20, q[own].sum())))


def _less_limiter(fx: np.ndarray, under: np.ndarray, sr: int) -> np.ndarray:
    """What was added without the trace of the last limiter: it only turns down what plays, so the part of ``fx`` that is
    ``under`` turned over, a little at a time and on both sides alike, is its work."""
    w = max(1, round(0.004 * sr))
    k = len(fx) // w
    if k < 2:
        return fx
    a, b = (np.asarray(x[: k * w], np.float64).reshape(k, -1) for x in (fx, under))
    down = np.clip((a * b).sum(1) / np.maximum((b * b).sum(1), 1e-12), -0.7, 0.0)
    return fx - under * np.interp(np.arange(len(fx)), (np.arange(k) + 0.5) * w, down)[:, None]


def check(
    done: Any, base: Any, sr: int, doc: dict, words: Sequence[Sequence[Any]], fps: float, voice: Any = None
) -> tuple[dict[str, bool], dict]:
    """The rules measured on the finished mix: ``done`` less ``base`` (the mix before the sounds) is what was added.
    ``voice``: the voice's part of ``base`` on each side. All three by samples, an array or a `File`; only what lies
    around the sounds is read. Returns ``(rule -> kept, numbers)``."""
    n = min(len(done), len(base))
    hushes = doc.get("hushes") or []

    def pieces(a: int, b: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """What was added on ``[a, b)`` without the trace of the limiter, what it was added to, and all of the difference."""
        under = hushed(np.asarray(base[a:b]), sr, hushes, a / sr, None if voice is None else voice[a:b])
        change = np.asarray(done[a:b]).astype(np.float64) - under
        return _less_limiter(change, under, sr), under, change

    def loudness(y: np.ndarray) -> float:
        return float(db(np.sqrt(np.mean(np.asarray(y, np.float64) ** 2))))

    rows, stressed_db, touched, other, rough = [], [], 0, False, False
    missing_voice = False
    in_words = None
    levels = []
    by_role: dict[str, list[dict]] = defaultdict(list)
    w = max(1, round(0.01 * sr))
    spans = [e["span"] for e in doc["events"]]
    for k, e in enumerate(doc["events"]):
        a, b = max(0, round(e["span"][0] * sr) - w), min(n, round(e["span"][1] * sr) + w)
        if k:  # no further than half way to the next one
            a = max(a, round((spans[k - 1][1] + e["span"][0]) / 2 * sr))
        if k + 1 < len(spans):
            b = min(b, round((e["span"][1] + spans[k + 1][0]) / 2 * sr))
        fx, under, change = pieces(a, b)
        y, bed = fx.mean(1), under.mean(1)
        env = _envelope(y, sr)
        top = int(env.argmax())
        heard = np.flatnonzero(env > env.max() * 0.03)  # 30 dB under its peak
        peak, start = (a + top) / sr, (a + int(heard[0])) / sr if heard.size else a / sr
        loud = added = float(momentary(np.pad(fx, ((0, max(0, round(0.4 * sr) - len(fx))), (0, 0))), sr).max())
        if doc.get("family"):
            same, loud, first, most = _match(change.mean(1), sr, e, str(doc["family"]))  # sees past that trace itself
            other |= not same
            if e["role"] not in HITS:  # the trace of the last limiter just before it is not its beginning
                rough |= not LEAD[0] - 1.5 <= (peak - start) * fps <= LEAD[1] + 1.5
                start, peak = (a + first) / sr, (a + most) / sr
        sides = [float(np.sqrt(np.mean(fx[:, c] ** 2))) for c in range(fx.shape[1])]
        both = float(np.sqrt(np.mean(y**2)))
        levels.append(loud)
        row = {
            "id": e["id"],
            "role": e["role"],
            "weight": e["weight"],
            "at": round(e["at"], 4),
            "peak_off_frames": round((peak - e["at"]) * fps, 2),
            "early_frames": round((peak - start) * fps, 1),
            "level_lufs": round(loud, 1),
            "over_bed_db": round(_over_bed(y, bed, sr, top), 1),
            "side_db": round(float(abs(db(sides[0]) - db(sides[-1]))), 2),
            "mono_db": round(float(db(both) - db(max(sides))), 2),
            "semis": e["semis"],
            "vary_db": e["vary_db"],
            "eased_db": e.get("eased_db", 0.0),
            "pitch_hz": round(_tone(change.mean(1), sr, e["role"]) if e["role"] in HITS else _centroid(y, sr), 1),
        }
        if doc.get("ref_m") is not None:
            row["under_voice_db"] = round(doc["ref_m"] - loud, 1)
            row["all_under_voice_db"] = round(doc["ref_m"] - added, 1)  # whatever was added there
        met = [at for word in words if (at := _meets(e["span"], word, sr, n)) is not None]
        if met and (voice is None or any(at.stop > len(voice) for at in met)):
            missing_voice = True
            row["reason"] = "The voice alone could not be measured here."
        elif met:
            worst = max(against(pieces(at.start, at.stop)[2].mean(1), _mono(voice[at]), sr) for at in met)
            row["in_words_db"] = round(worst, 2)
            in_words = worst if in_words is None else max(in_words, worst)
        for t in e.get("stressed") or []:
            touched += e["span"][0] < t + beginning(fps) - 1e-3 and e["span"][1] > t + 1e-3
            start_word, end_word = round(t * sr), min(n, round((t + beginning(fps)) * sr))
            first = pieces(start_word, end_word)[0]
            if len(first):
                over = loudness(first.mean(1))
                if over < -70:
                    stressed_db.append(-120.0)
                elif voice is None or end_word > len(voice):
                    missing_voice = True
                    row["reason"] = "The voice alone could not be measured here."
                else:
                    stressed_db.append(over - loudness(voice[start_word:end_word]))
        if "quiet" in e:
            q = [round(v * sr) for v in e["quiet"]]
            # the frames before are quieter than the sound itself, but the room is still there
            still = loudness(done[q[0] : q[1]])
            row |= {"quiet_db": round(still, 1), "quiet_was_db": round(loudness(base[q[0] : q[1]]), 1)}
            row["peak_db"] = round(float(db(env.max())), 1)
            row["quiet_frames"] = round((e["quiet"][1] - e["quiet"][0]) * fps, 1)
            if voice is not None and len(room := voice[q[0] : q[1]]):  # the voice may end before the music does
                row["room_db"] = round(loudness(room), 1)
        rows.append(row | {"start": round(start, 3), "peak": round(peak, 3)})
        by_role[e["role"]].append(rows[-1])
    spread, order, softer, rises, repeats = 0.0, 0.0, 0.0, [], 0
    for rs in by_role.values():
        plain = [12 * np.log2(r["pitch_hz"]) - r["semis"] for r in rs]
        spread = max(spread, float(max(plain) - min(plain)) if rs[0]["role"] in HITS else 0.0)
        # against its weight every sound of a role is equally loud: the extremes are the largest difference. Under a loud
        # word the last limiter may take a little more from a sound: softer there is no fault, louder is one
        same = [r["level_lufs"] - RANGE_DB * r["weight"] for r in rs]
        clear = [v for v, r in zip(same, rs, strict=True) if "in_words_db" not in r]
        usual = float(np.median(clear or same))
        order = max(order, max(same) - usual, max(clear) - min(clear) if clear else 0.0)
        softer = max(softer, usual - min(same))
        for r0, r1, r2 in zip(rs, rs[1:], rs[2:], strict=False):
            repeats += all(
                abs(r["pitch_hz"] / r0["pitch_hz"] - 1) < 0.003 and abs(r["level_lufs"] - r0["level_lufs"]) < 0.2
                for r in (r1, r2)
            )
    lists: dict[Any, list[tuple[dict, dict]]] = defaultdict(list)
    for e, r in zip(doc["events"], rows, strict=True):
        if "step" in e:
            lists[e.get("list")].append((e, r))
    for steps in lists.values():
        for (e0, r0), (e1, r1) in zip(steps, steps[1:], strict=False):
            up = 12 * math.log2(r1["pitch_hz"] / r0["pitch_hz"])
            rises.append(round(up - (min(e1["step"], STEPS_MOST) - min(e0["step"], STEPS_MOST)), 2))
    times = [e["t"] for e in doc["events"]]
    nearest = min((round((b - a) * fps) for a, b in zip(times, times[1:], strict=False)), default=None)
    main = doc.get("main")
    early = [
        AFTER_MAIN_S[0 if e["weight"] >= IMPORTANT or "softer" in e else 1] - (r["start"] - main[1])
        for e, r in zip(doc["events"], rows, strict=True)
        if main and not e.get("main") and e["t"] > main[1] + 1e-6
    ]
    after = [
        round(r["start"] - main[1], 2)
        for e, r in zip(doc["events"], rows, strict=True)
        if main and not e.get("main") and e["t"] > main[1] + 1e-6
    ]
    heard_all = all(r["level_lufs"] >= e.get("M_max", -200) - 4 for e, r in zip(doc["events"], rows, strict=True))
    hits = [r for r in rows if r["role"] in HITS]
    sweeps = [r for r in rows if r["role"] not in HITS]
    quiet = [r for r in rows if "quiet_db" in r]
    near = 0.01 * fps  # the peak is measured over 10 ms, and so is the start
    missed = _outside_range(rows, levels)
    kept = {
        "same_moment_same_sound": spread <= 0.5 and not other,
        "loudness_follows_weight": not missed and order <= 2.0 and softer <= 4.0 and heard_all,
        "on_their_frame": not rough
        and all(abs(r["peak_off_frames"]) <= HIT_OFF + near for r in hits)
        and all(
            abs(r["peak_off_frames"]) <= SWEEP_OFF + near and LEAD[0] - 2 * near <= r["early_frames"] <= LEAD[1] + 2 * near
            for r in sweeps
        ),
        "steps_rise": all(abs(v) <= 0.3 for v in rises),
        "repeats_vary": repeats == 0,
        "changes_are_one_sound": nearest is None or nearest >= MERGE,
        "quiet_before": all(
            r["quiet_frames"] >= QUIET - 0.1 and (r["quiet_db"] <= r["peak_db"] - STILL_DB or r["quiet_db"] <= -50) for r in quiet
        ),
        "room_tone_stays": all(r["quiet_db"] >= r["room_db"] - 1.5 for r in quiet if "room_db" in r),
        "quiet_after_main": not any(v > 0.02 for v in early),
        "under_the_voice": not missing_voice
        and (in_words is None or in_words <= -12)
        and all(r.get("all_under_voice_db", 12) >= 12 for r in rows),
        # the limiter may move a loud word a little (about -20 dB): that is no sound on it
        "off_stressed_words": not touched and all(v <= -18 for v in stressed_db),
        "works_in_mono": all(r["side_db"] <= 1 and r["mono_db"] >= -1 for r in rows),
    }
    measured = {  # a rule without anything to measure is kept, and said to be so
        "same_moment_same_sound": bool(doc.get("family")) or any(len(r) > 1 for r in by_role.values()),
        "loudness_follows_weight": any(len(r) > 1 for r in by_role.values()),
        "steps_rise": bool(rises),
        "repeats_vary": any(len(r) > 2 for r in by_role.values()),
        "changes_are_one_sound": nearest is not None,
        "quiet_before": bool(quiet),
        "room_tone_stays": any("room_db" in r for r in quiet),
        "quiet_after_main": bool(after),
        "off_stressed_words": bool(stressed_db),
    }
    # as it is heard, with the small variations and what a sound gave way to the words
    apart = {
        role: round(max(rs, key=lambda r: r["weight"])["level_lufs"] - min(rs, key=lambda r: r["weight"])["level_lufs"], 1)
        for role, rs in by_role.items()
        if len({r["weight"] for r in rs}) > 1
    }
    if missed:
        apart["sweep"] = round(max(missed.values(), key=lambda v: abs(v - 10)), 1)
    numbers = {
        "sounds": len(rows),
        "nothing_to_measure": [k for k, yes in measured.items() if not yes],
        "main_over_small_db": apart,
        "played_small": sum("softer" in e for e in doc["events"]),
        "in_words_db": round(in_words, 2) if in_words is not None else None,
        "on_stressed_db": round(max(stressed_db), 1) if stressed_db else None,
        "pitch_spread_semitones": round(spread, 2),
        "level_error_db": round(order, 1),
        "softer_under_words_db": round(softer, 1),
        "closest_frames": nearest,
        "step_errors_semitones": rises,
        "quiet_after_main_s": min(after, default=None),
        "rows": rows,
        "broken": [k for k, ok in kept.items() if not ok],
    }
    return kept, numbers
