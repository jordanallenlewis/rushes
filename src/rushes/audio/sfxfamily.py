"""Sound effects that belong together (#1056): ``sound.sfx_family``.

A family has one sound per kind of moment (its *role*): ``contact`` (a click), ``answer`` (a soft pop), ``sweep`` (a large
movement) and ``grow`` (one thing turns into another). ``events`` gives every moment a role and a weight, ``arrange`` decides
which ones sound, when and how loud, ``mix`` plays them, and ``check`` measures the rules on the finished mix. The sounds
are made here for the place they go to: a sweep is as long as its pause allows and ends before the next word.
"""

from __future__ import annotations

import zlib
from collections import Counter, defaultdict

import numpy as np
from scipy import signal

from .dsp import db, momentary, undb
from .soundpack import AUTHOR, LICENCE

ROLES = ("contact", "answer", "sweep", "grow")
SAY = {"contact": "a click", "answer": "a soft pop", "sweep": "a sweep", "grow": "a growing texture"}
# contact and answer: the tone (Hz); sweep and grow: where the band starts and arrives (Hz); air: how much noise is in the hits
FAMILIES: dict[str, dict] = {
    "soft": {"contact": 1300.0, "answer": 520.0, "sweep": (160.0, 900.0), "grow": (240.0, 1100.0), "air": 0.1},
    "clean": {"contact": 2100.0, "answer": 760.0, "sweep": (220.0, 1700.0), "grow": (380.0, 2100.0), "air": 0.2},
    "deep": {"contact": 820.0, "answer": 320.0, "sweep": (90.0, 520.0), "grow": (130.0, 700.0), "air": 0.05},
}
HITS = ("contact", "answer")
RANGE_DB = 10.0  # dB between the smallest moment and the main one
LEAD = (4, 8)  # frames a sweep starts before it peaks
HIT_OFF, SWEEP_OFF = 1, 2  # frames a hit, a sweep may peak away from its picture
MERGE = 3  # frames: changes closer than this are one sound
QUIET = 4  # frames of quiet before an important small sound
IMPORTANT = 0.6  # weight from which a small sound is important
HUSH_DB = 12.0  # dB the music goes down for that quiet
AFTER_MAIN_S = 1.0  # s without a new sound after the main message
GUARD_S = 0.05  # s from every word
TAIL_S = {"contact": 0.03, "answer": 0.09, "sweep": 0.25, "grow": 0.16}
TAIL_MIN_S = 0.015  # a sweep into a word ends this fast
VARY = ((0.0, 0.0), (0.25, -0.8), (-0.25, 0.4), (0.12, -0.4))  # (semitones, dB) of the repeats of one sound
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
CARD = {"link-card": "contact", "phrase-card": "answer"}  # every other card is a movement


# ------------------------------------------------------------------------------------------------ the moments
def graphic(cue: dict) -> tuple[str, float]:
    """A card's role and weight: the larger it is, the more it matters; a new chapter matters whatever its size."""
    box = cue.get("box") or {}
    area = float(box.get("w", 1)) * float(box.get("h", 1))
    kind = str(cue.get("kind"))
    least = 0.5 if kind in ("chapter-card", "title-card") else 0.1
    return CARD.get(kind, "sweep"), round(float(np.clip((area - 0.05) / 0.55, least, 1.0)), 2)


def scene_events(scenes: list[dict], fps: float) -> list[dict]:
    """Every change of the drawn scenes. A run of three or more like changes is a list: its steps rise."""
    out = []
    for sc in scenes:
        changes = [c for c in sc.get("changes") or [] if c["do"] in SCENE]
        for i, c in enumerate(changes):
            role, weight = ("sweep", 0.8) if i == 0 else SCENE[c["do"]]  # the first covers the whole frame
            e = {
                "kind": "scene",
                "t": c["f"] / fps,
                "ref": f"{sc['id']}:{c['do']}:{c.get('of') or i}",
                "role": role,
                "weight": weight,
            }
            same = [k for k in range(1, len(changes)) if changes[k]["do"] == c["do"]]
            if i in same and len(same) >= 3 and same == list(range(same[0], same[-1] + 1)) and role == "contact":
                e["step"], e["list"] = i - same[0], f"{sc['id']}:{c['do']}"
            out.append(e)
    return out


def type_events(groups: list[dict], fps: float) -> list[dict]:
    """The large spoken words: one answer for each group that appears, a movement where a scene of them begins."""
    seen: set[str] = set()
    out = []
    for g in groups:
        new = str(g.get("scene")) not in seen
        seen.add(str(g.get("scene")))
        role, weight = ("sweep", 0.7) if new else ("answer", 0.5)
        out.append({"kind": "type", "t": g["f0"] / fps, "ref": str(g["id"]), "role": role, "weight": weight})
    return out


# ------------------------------------------------------------------------------------------------ which, when, how loud
def _room(peak: float, words: list[tuple[float, float]], end: float) -> tuple[float, float] | None:
    """The pause around ``peak``, ``GUARD_S`` away from the words."""
    if any(a - GUARD_S < peak < b + GUARD_S for a, b in words):
        return None
    lo = max((b + GUARD_S for _a, b in words if b + GUARD_S <= peak), default=0.0)
    return lo, min((a - GUARD_S for a, _b in words if a - GUARD_S >= peak), default=end)


def place(e: dict, words: list[tuple[float, float]], fps: float, end: float) -> dict | None:
    """The event with its peak ``t``, its start and end: on the frame it belongs to, or as near as its role may lie and the
    words leave room. None without room."""
    hit = e["role"] in HITS
    off = HIT_OFF if hit else SWEEP_OFF
    f = round(e["at"] * fps)
    lead = 0.003 * fps if hit else LEAD[0] + round((LEAD[1] - LEAD[0]) * e["weight"])
    least = lead if hit else LEAD[0]
    want = TAIL_S[e["role"]]
    for d in sorted(range(-off, off + 1), key=lambda d: (abs(d), d)):
        peak = (f + d) / fps
        room = _room(peak, words, end)
        if room is None or peak - least / fps < room[0] - 1e-6:
            continue
        tail = min(want, room[1] - peak)
        if tail < (want if hit else TAIL_MIN_S) - 1e-6:
            continue
        before = min(lead / fps, peak - room[0])
        if not hit:
            before = int(before * fps + 1e-6) / fps  # whole frames
        return {
            **e,
            "t": peak,
            "frame": f + d,
            "lead_s": before,
            "tail_s": tail,
            "span": [peak - before, peak + tail],
            "room": room,
        }
    return None


def arrange(
    events: list[dict],
    words: list[tuple[float, float]],
    fps: float,
    end: float,
    cap: int,
    gap: float,
    main: tuple[float, float] | None,
) -> tuple[list[dict], list[dict]]:
    """``(sounds in time order, left out with the reason)``. Each event has ``t`` (its picture), ``role`` and ``weight``;
    ``main``: when the main message is said."""
    out: list[dict] = []
    left: list[dict] = []

    def leave(e: dict, why: str) -> None:
        left.append({k: v for k, v in e.items() if k != "room"} | {"reason": why})

    ready = [{**e, "at": e["t"]} for e in events]
    if main and (near := [e for e in ready if main[0] - 0.5 <= e["at"] <= main[1] + 0.2]):  # one sound marks it
        top = min(near, key=lambda e: (-e["weight"], e["at"]))
        top["weight"], top["main"] = 1.0, True
    # changes that come together are one sound: the one that matters most
    together: list[list[dict]] = []
    for e in sorted(ready, key=lambda e: e["at"]):
        if together and round(e["at"] * fps) - round(together[-1][0]["at"] * fps) < MERGE:
            together[-1].append(e)
        else:
            together.append([e])
    one = []
    for group in together:
        best = max(group, key=lambda e: (e["weight"], e["role"] not in HITS))
        one.append(best)
        for e in group:
            if e is not best:
                leave(e, f"one sound with {best['ref'] or best['kind']}, less than {MERGE} frames away")
    fit = []
    for e in one:
        if main and main[1] + 0.2 < e["at"] < main[1] + 0.2 + AFTER_MAIN_S:
            leave(e, f"kept quiet for {AFTER_MAIN_S:g} s after the main message")
        elif (p := place(e, words, fps, end)) is None:
            leave(e, "no room between the words")
        else:
            fit.append(p)
    for e in sorted(fit, key=lambda e: (-e["weight"], e["t"])):
        listed = [k for k in out if "step" in e and k.get("list") == e.get("list")]  # the steps of one list are one event
        others = [k for k in out if k not in listed]
        once = [k["t"] for k in others if not k.get("more")] + [e["t"]]
        if any(abs(k["t"] - e["t"]) < gap for k in others):
            leave(e, f"within {gap:g} s of a sound that matters more")
        elif listed:
            out.append({**e, "more": True})
        elif any(sum(1 for t in once if s <= t < s + 60) > cap for s in once if s <= e["t"] < s + 60):
            leave(e, f"over the cap of {cap} per 60 s")
        else:
            out.append(e)
    out.sort(key=lambda e: e["t"])
    n: Counter[str] = Counter()
    for k, e in enumerate(out):
        semis, louder = VARY[n[e["role"]] % len(VARY)]
        n[e["role"]] += 1
        e["semis"] = float(min(e["step"], STEPS_MOST)) if "step" in e else semis
        e["vary_db"] = louder
        if e["role"] in HITS and e["weight"] >= IMPORTANT:
            quiet0 = e["span"][0] - QUIET / fps
            clear = quiet0 >= e["room"][0] - 1e-6 and (k == 0 or out[k - 1]["span"][1] <= quiet0 + 1e-6)
            if clear:
                e["quiet"] = [quiet0, e["span"][0]]
            else:
                e["weight"], e["softer"] = IMPORTANT - 0.1, "no quiet before it: played as a small one"
        e.pop("room")
        e.pop("more", None)
    return out, sorted(left, key=lambda e: e["t"])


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
        f = fam[role] * k
        if role == "contact":
            y = np.sin(2 * np.pi * f * t) * np.exp(-t / 0.006) + 0.3 * np.sin(2 * np.pi * 2.76 * f * t) * np.exp(-t / 0.002)
        else:
            y = np.sin(2 * np.pi * f * (t + 0.006 * (1 - np.exp(-t / 0.012)))) * np.exp(-t / 0.022)
        y = y + fam["air"] * np.random.default_rng(seed).standard_normal(n) * np.exp(-t / 0.002)
        env = np.minimum(1.0, t / 0.002)
    else:
        lo, hi = fam[role]
        y = _even_noise(n, sr, lo * k, hi * k, a, seed)
        if role == "grow":  # grains that come closer together, over a tone that rises with them
            t = np.arange(n) / sr
            rate = 14 + 30 * np.clip(t / max(lead_s, 1e-6), 0, 1)
            y = y * (0.55 + 0.45 * np.sin(2 * np.pi * np.cumsum(rate) / sr)) + 0.5 * np.sin(
                2 * np.pi * np.cumsum(lo * k * (1 + t / max(lead_s, 1e-6))) / sr
            )
        up = np.sin(np.pi / 2 * (np.arange(a) + 1) / a) ** 2
        env = np.concatenate([up, np.cos(np.pi / 2 * np.arange(b) / b) ** 2])
    y = y * env
    fade = min(n, round(0.004 * sr))
    y[n - fade :] *= np.linspace(1, 0, fade)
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


def hushed(x: np.ndarray, sr: int, hushes: list[list[float]], at: float = 0.0) -> np.ndarray:
    """``x`` (which starts at ``at`` s) with the music down in each ``[from, to]``: two frames or so down, straight back up."""
    if not hushes:
        return x
    t = at + np.arange(len(x)) / sr
    down = np.zeros(len(x))
    for a, b in hushes:
        down = np.maximum(down, np.interp(t, [a - 0.05, a, b, b + 0.08], [0, 1, 1, 0]))
    g = undb(-HUSH_DB * down).astype(np.float32)
    return x * (g[:, None] if x.ndim > 1 else g)


def level(e: dict, under_db: float) -> float:
    """How far the sound lies under the voice (dB)."""
    return under_db + RANGE_DB * (1 - e["weight"]) - e["vary_db"]


def mix(
    base: np.ndarray, sr: int, sounds: list[dict], family: str, ref_m: float, under_db: float
) -> tuple[np.ndarray, list[dict], list]:
    """``(the mix with the sounds, their records, where the music goes down)``. ``ref_m``: the voice's loudness."""
    hushes = []
    for e in sounds:
        if "quiet" in e:
            a, b = (round(v * sr) for v in e["quiet"])
            if db(np.sqrt(np.mean(base[a:b].astype(np.float64) ** 2))) > ref_m - 35:  # else it is quiet as it is
                hushes.append([round(v, 4) for v in e["quiet"]])
    out = hushed(base, sr, hushes).copy()
    recs = []
    for e in sounds:
        y, peak = sound(family, e["role"], sr, e["lead_s"], e["tail_s"], e["semis"])
        loud = float(momentary(np.pad(y, (0, max(0, round(0.4 * sr) - len(y)))), sr).max())
        g = ref_m - level(e, under_db) - loud
        i = round(e["t"] * sr) - peak
        lo, hi = max(0, i), min(len(out), i + len(y))
        out[lo:hi] += (y[lo - i : hi - i] * np.float32(undb(g) * np.sqrt(0.5)))[:, None]  # both sides alike
        recs.append({**e, "asset": f"{family}-{e['role']}", "gain_db": round(g, 2), "M_max": round(loud + g, 1)})
    return out, recs, hushes


# ------------------------------------------------------------------------------------------------ the finished mix
def _centroid(y: np.ndarray, sr: int) -> float:
    p = np.abs(np.fft.rfft(y * np.hanning(len(y)), 1 << 15)) ** 2
    f = np.fft.rfftfreq(1 << 15, 1 / sr)
    on = (f > 60) & (f < 12000)
    return float(np.exp(np.sum(p[on] * np.log(f[on])) / max(1e-20, p[on].sum())))


def _tone(y: np.ndarray, sr: int) -> float:
    p = np.abs(np.fft.rfft(y, 1 << 17))
    f = np.fft.rfftfreq(1 << 17, 1 / sr)
    p[f < 100] = 0
    return float(f[int(p.argmax())])


def check(done: np.ndarray, base: np.ndarray, sr: int, doc: dict, words: list, fps: float) -> tuple[dict[str, bool], dict]:
    """The rules measured on the finished mix: ``done`` less ``base`` (the mix before the sounds) is what was added.
    Returns ``(rule -> kept, numbers)``."""
    n = min(len(done), len(base))
    under = hushed(base[:n], sr, doc.get("hushes") or [])
    fx = done[:n].astype(np.float64) - under
    mono = fx.mean(1)
    rows = []
    by_role: dict[str, list[dict]] = defaultdict(list)
    w = max(1, round(0.01 * sr))
    for e in doc["events"]:
        a, b = max(0, round(e["span"][0] * sr) - w), min(n, round(e["span"][1] * sr) + w)
        y = mono[a:b]
        env = np.sqrt(np.convolve(y**2, np.ones(w) / w, mode="same"))
        top = int(env.argmax())
        heard = np.flatnonzero(env > env.max() * 0.03)  # 30 dB under its peak
        peak, start = (a + top) / sr, (a + int(heard[0])) / sr
        loud = float(momentary(np.pad(fx[a:b], ((0, max(0, round(0.4 * sr) - (b - a))), (0, 0))), sr).max())
        sides = [float(np.sqrt(np.mean(fx[a:b, c] ** 2))) for c in range(fx.shape[1])]
        both = float(np.sqrt(np.mean(y**2)))
        row = {
            "id": e["id"],
            "role": e["role"],
            "weight": e["weight"],
            "peak_off_frames": round((peak - e["at"]) * fps, 2),
            "early_frames": round((peak - start) * fps, 1),
            "level_lufs": round(loud, 1),
            "side_db": round(float(abs(db(sides[0]) - db(sides[-1]))), 2),
            "mono_db": round(float(db(both) - db(max(sides))), 2),
            "semis": e["semis"],
            "vary_db": e["vary_db"],
            "pitch_hz": round(_tone(y, sr) if e["role"] in HITS else _centroid(y, sr), 1),
        }
        if "quiet" in e:
            q = [round(v * sr) for v in e["quiet"]]
            still = float(db(np.sqrt(np.mean(done[q[0] : q[1]].astype(np.float64) ** 2))))
            was = float(db(np.sqrt(np.mean(base[q[0] : q[1]].astype(np.float64) ** 2))))
            # the frames before are quieter than the sound itself
            row |= {"quiet_db": round(still, 1), "quiet_was_db": round(was, 1), "peak_db": round(float(db(env.max())), 1)}
        rows.append(row)
        by_role[e["role"]].append(row)
    talk = np.zeros(n, bool)
    for word in words:
        talk[max(0, round(float(word[0]) * sr)) : round(float(word[1]) * sr)] = True
    in_words = (
        float(db(np.sqrt(np.mean(mono[talk] ** 2)))) - float(db(np.sqrt(np.mean(under[:n].mean(1)[talk] ** 2))))
        if talk.any()
        else -120.0
    )
    spread, order, rises, repeats = 0.0, 0.0, [], 0
    for rs in by_role.values():
        plain = [12 * np.log2(r["pitch_hz"]) - r["semis"] for r in rs]
        spread = max(spread, float(max(plain) - min(plain)) if rs[0]["role"] in HITS else 0.0)
        for x in rs:
            for y_ in rs:
                want = RANGE_DB * (x["weight"] - y_["weight"]) + x["vary_db"] - y_["vary_db"]
                order = max(order, abs(x["level_lufs"] - y_["level_lufs"] - want))
        for r0, r1, r2 in zip(rs, rs[1:], rs[2:], strict=False):
            repeats += all(
                abs(r["pitch_hz"] / r0["pitch_hz"] - 1) < 0.003 and abs(r["level_lufs"] - r0["level_lufs"]) < 0.2
                for r in (r1, r2)
            )
    steps = [(e, r) for e, r in zip(doc["events"], rows, strict=True) if "step" in e]
    for (e0, r0), (e1, r1) in zip(steps, steps[1:], strict=False):
        if e1["step"] > e0["step"]:
            rises.append(round(12 * float(np.log2(r1["pitch_hz"] / r0["pitch_hz"])) - (e1["semis"] - e0["semis"]), 2))
    times = [e["t"] for e in doc["events"]]
    nearest = min((round((b - a) * fps) for a, b in zip(times, times[1:], strict=False)), default=None)
    main = doc.get("main")
    after = [
        r["id"]
        for e, r in zip(doc["events"], rows, strict=True)
        if main and main[1] + 0.2 < e["at"] < main[1] + 0.2 + AFTER_MAIN_S
    ]
    hits = [r for r in rows if r["role"] in HITS]
    sweeps = [r for r in rows if r["role"] not in HITS]
    kept = {
        "same_moment_same_sound": spread <= 0.5,
        "loudness_follows_weight": order <= 2.0,
        "on_their_frame": all(abs(r["peak_off_frames"]) <= HIT_OFF + 0.5 for r in hits)
        and all(
            abs(r["peak_off_frames"]) <= SWEEP_OFF + 0.5 and LEAD[0] - 1 <= r["early_frames"] <= LEAD[1] + 0.5 for r in sweeps
        ),
        "steps_rise": all(abs(v) <= 0.3 for v in rises),
        "repeats_vary": repeats == 0,
        "changes_are_one_sound": nearest is None or nearest >= MERGE,
        "quiet_before": all(r["quiet_db"] <= r["peak_db"] - 6 or r["quiet_db"] <= -50 for r in rows if "quiet_db" in r),
        "quiet_after_main": not after,
        "under_the_voice": in_words <= -12,
        "works_in_mono": all(r["side_db"] <= 1 and r["mono_db"] >= -1 for r in rows),
    }
    numbers = {
        "sounds": len(rows),
        "in_words_db": round(in_words, 1),
        "pitch_spread_semitones": round(spread, 2),
        "level_error_db": round(order, 1),
        "closest_frames": nearest,
        "step_errors_semitones": rises,
        "rows": rows,
        "broken": [k for k, ok in kept.items() if not ok],
    }
    return kept, numbers
