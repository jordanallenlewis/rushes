"""Which seconds of a clip to show (#1100): a suggestion, and two others to choose from.

Three things are looked at, the first that knows something decides: what the picture shows, where the local picture model
is installed (``footage_log``); what the library's own captions say at that moment; and how calm the shot is. A stretch
never holds a cut, a black or an empty picture when there is one without.

Invariants:
- A stretch lies inside the clip and is as long as asked where the clip is. Test: tests/test_footage_stretch.py::test_it_lies_in_the_clip
- One steady shot goes before one with a cut in it. Test: tests/test_footage_stretch.py::test_no_cut_inside
- Where the captions say the words, that place is suggested. Test: tests/test_footage_stretch.py::test_the_captions_lead
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from ..contract import RushesError
from ..phrases import is_function, stem
from .net import Stopped
from .work import budget, run

RATE = 2.0  # pictures looked at per second
SIDE = (64, 36)
LOOK_MOST_S = 15 * 60.0
STEP_S = 0.5
CUT = 0.16  # mean change between two pictures, as a share of white
DARK, FLAT = 0.06, 0.03
MOST = 3
WORK_S = 300.0


def pictures(path: Path, seconds: float, stop: Callable[[], bool] | None = None) -> np.ndarray:
    """Small gray pictures of the clip, ``RATE`` a second."""
    w, h = SIDE
    fast = ["-skip_frame", "nokey"] if seconds > 180 else []
    cmd = ["ffmpeg", "-v", "error", "-nostdin", *fast, "-t", f"{LOOK_MOST_S:.0f}", "-i", str(path)]
    cmd += ["-vf", f"fps={RATE},scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    try:
        raw = run(cmd, min(WORK_S, budget(path.stat().st_size)), stop)[1]
    except subprocess.TimeoutExpired:
        raw = b""
    n = len(raw) // (w * h)
    return np.frombuffer(raw[: n * w * h], np.uint8).reshape(n, h, w).astype(np.float32) / 255


def captions(text: str) -> list[tuple[float, float, str]]:
    """``(from, to, words)`` of a WebVTT or SRT file; anything it does not read is left out."""
    clock = r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{3})"
    rows = []
    for block in re.split(r"\r?\n\s*\r?\n", text[: 2 << 20]):
        m = re.search(rf"{clock}\s*-->\s*{clock}[^\n]*\n(.*)", block, re.S)
        if m:
            a, b = (int(m[i] or 0) * 3600 + int(m[i + 1]) * 60 + int(m[i + 2]) + int(m[i + 3]) / 1000 for i in (1, 5))
            rows.append((a, b, re.sub(r"<[^<>]*>", "", m[9])))
    return rows


def _stems(text: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[^\W\d_]{3,}", text.lower()) if not is_function(w)}


def _shown(path: Path, words: str, stop: Callable[[], bool] | None = None) -> list[float]:
    """How well each two seconds of the clip show the words, 0 to 1; [] without the local picture model."""
    from .. import footage_log as F  # noqa: PLC0415

    try:
        score = F._shot_scorer(words)  # noqa: SLF001 - the search over a folder of recordings asks the same model
    except RushesError:
        return []
    import itertools  # noqa: PLC0415

    out: list[float] = []
    frames = F._raw_frames(path, f"fps=1/{F.SHOT_STEP_S}:start_time=0:round=up,scale=224:224,format=rgb24", (224, 224, 3))  # noqa: SLF001
    while batch := list(itertools.islice(frames, F.SHOT_BATCH)):
        if stop is not None and stop():
            raise Stopped
        out += score(batch)
        if len(out) * F.SHOT_STEP_S > LOOK_MOST_S:
            break
    return out


def suggest(
    path: Path, seconds: float, hold: float, words: str, said: list[tuple[float, float, str]] | None = None,
    stop: Callable[[], bool] | None = None,
) -> list[dict[str, Any]]:  # fmt: skip
    """Up to three stretches ``{from, seconds, why}``, the best one first."""
    hold = round(min(hold, seconds), 3)
    whole = [{"from": 0.0, "seconds": hold, "why": "the start of the clip"}]
    if seconds - hold < STEP_S:
        return [{**whole[0], "why": "the whole clip"}]
    look = pictures(path, seconds, stop)
    if len(look) < 3:
        return whole
    level, spread = look.mean((1, 2)), look.std((1, 2))
    change = np.abs(np.diff(look, axis=0)).mean((1, 2))
    empty = (level < DARK) | (spread < FLAT)
    want, shown = _stems(words), _shown(path, words, stop)
    rows = []
    for k in range(int((min(seconds, len(look) / RATE) - hold) / STEP_S) + 1):
        a = k * STEP_S
        b = a + hold
        i, j = int(a * RATE), max(int(a * RATE) + 1, int(np.ceil(b * RATE)))
        inside, bad = change[i : j - 1], float(empty[i:j].mean())
        cuts = int((inside > CUT).sum())
        motion = float(inside.mean()) if inside.size else 0.0
        score = -2.0 * cuts - 3.0 * bad - 4.0 * min(0.25, motion) + min(0.2, float(spread[i:j].mean()))
        score -= 0.3 if a < STEP_S or b > seconds - STEP_S else 0.0  # a fade or a title is often there
        why = "a steady shot" if not cuts and not bad else "the calmest part"
        heard = want & _stems(" ".join(t for x, y, t in said or [] if x < b and y > a))
        if heard:
            score += 1.5 * len(heard) / len(want)
            why = f"“{sorted(heard, key=len)[-1]}” is said there" if len(heard) == 1 else "your words are said there"
            named = [w for w in re.findall(r"[^\W\d_]{3,}", words) if stem(w.lower()) in heard]
            why = f"“{named[0]}” is said there" if named and len(heard) == 1 else why
        if shown and max(shown) > 0.01:
            part = shown[int(a / 2) : max(int(a / 2) + 1, int(np.ceil(b / 2)))]
            if part:
                fits = float(np.mean(part)) / max(shown)
                score += 3.0 * fits
                why = "it shows your words best" if fits > 0.6 else why
        rows.append((score, a, why))
    rows.sort(key=lambda r: (-r[0], r[1]))
    out: list[dict[str, Any]] = []
    for _, a, why in rows:
        if all(abs(a - o["from"]) >= hold for o in out):
            out.append({"from": round(a, 2), "seconds": hold, "why": why})
        if len(out) == MOST:
            break
    return out or whole
