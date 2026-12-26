"""Compare the timed transcript with unpadded Silero speech in take time."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .trims import is_filler

Span = tuple[float, float]
MAX_RETRIES = 4  # and one for every minute of a longer recording: a hole late in it is as bad as an early one
WINDOW_S = 25.0


def speech_spans(wav: Path) -> list[Span]:
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps  # noqa: PLC0415
    except ImportError:  # whisper.cpp and remote-only installs need no local faster-whisper
        return []
    import soundfile as sf  # noqa: PLC0415

    samples, rate = sf.read(wav, dtype="float32")
    opts = VadOptions(min_silence_duration_ms=250, speech_pad_ms=0)
    return [(s["start"] / rate, s["end"] / rate) for s in get_speech_timestamps(samples, opts, sampling_rate=rate)]


@dataclass(frozen=True)
class Problem:
    start: float
    end: float
    reason: str
    seconds: float
    missing: bool = False


def problems(words: list[dict], speech: list[Span]) -> list[Problem]:
    """Count only voiced time inside each gap. A single short word can be a perfectly good 'a' or 'I'."""
    found = []
    cursor = 0.0
    j = 0
    heard = [w for w in words if not w.get("unheard")]
    for i in range(len(heard) + 1):
        end = heard[i]["t0"] if i < len(heard) else float("inf")
        gaps = []
        while j < len(speech) and speech[j][0] < end:
            a, b = speech[j]
            if min(end, b) > max(cursor, a):
                gaps.append((max(cursor, a), min(end, b)))
            if b > end:
                break
            j += 1
        missing = sum(b - a for a, b in gaps)
        if missing >= 0.9:
            reason = "speech continues after the last word" if i == len(heard) and heard else "speech has no matching words"
            long = [g for g in gaps if g[1] - g[0] >= 0.1] or gaps  # the last breath of a word is not where the hole starts
            found.append(Problem(long[0][0], long[-1][1], reason, missing, missing=True))
        if i == len(heard):
            break
        a, b = heard[i]["t0"], heard[i]["t1"]
        if b - a >= 2:
            found.append(Problem(a, b, "one word lasts unusually long", b - a))
        if i >= 2 and b - heard[i - 2]["t0"] <= 0.15:
            found.append(Problem(heard[i - 2]["t0"], b, "several words are squeezed together", 0.15))
        cursor = max(cursor, b)
    return found


def windows(words: list[dict], speech: list[Span], issues: list[Problem], duration: float) -> list[Span]:
    """Prefer nearby breaks shared by speech and words. Keep each retry inside one Whisper window."""
    occupied = sorted(speech + [(w["t0"], w["t1"]) for w in words])
    breaks = [0.0]
    last = 0.0
    for a, b in occupied:
        if a - last >= 0.25:
            breaks.append((a + last) / 2)
        last = max(last, b)
    if duration - last > 0.8:
        breaks.append(last + 0.4)
    breaks.append(duration)
    spans: list[Span] = []
    for issue in issues:
        left = breaks[max(0, bisect_left(breaks, issue.start) - 1)]
        right = breaks[min(len(breaks) - 1, bisect_right(breaks, issue.end))]
        a = left if issue.start - left <= 3 else issue.start - 0.4
        b = right if right - issue.end <= 3 else issue.end + 0.4
        # Re-decode nearby failures together: alignment may have moved a word across the intervening pause.
        if spans and a <= spans[-1][1] + 3:
            left, right = spans.pop()
            a, b = left, max(b, right)
        spans.append((a, b))
    result = []
    most = max(MAX_RETRIES, math.ceil(duration / 60))
    for a, b in spans:
        while a < b and len(result) < most:
            end = min(a + WINDOW_S, b)
            if end < b:
                end = max((t for t in breaks if end - 4 < t <= end), default=end)
            result.append((a, end))
            a = end
    return result


def _token(w: dict) -> str:
    return "".join(c for c in w["w"].casefold() if c.isalnum())


def _keeps_neighbours(
    words: list[dict], new: list[dict], issues: list[Problem], a: float, b: float, fillers: bool = True
) -> bool:
    """Reliable words must still occur in order, allowing punctuation changes and insertions. ``fillers`` off: an "uh"
    may go, which a recogniser that was not asked for them leaves out."""

    retry = (_token(w) for w in new if not w.get("unheard"))
    for w in words:
        if w.get("unheard") or w["t0"] < a or w["t1"] > b or (not fillers and is_filler(w["w"])):
            continue
        if any(not p.missing and p.start < w["t1"] and w["t0"] < p.end for p in issues):
            continue
        if (text := _token(w)) and text not in retry:
            return False
    return True


def _tokens(words: list[dict]) -> list[str]:
    return [_token(w) for w in words]


def with_edges(words: list[dict], new: list[dict], a: float, b: float, lead: list[dict], trail: list[dict]) -> list[dict]:
    """``new`` with the first and last words of the stretch that the retry heard too, but timed just outside it: without
    them it would seem to have lost them. They keep the times they had, where those fit; else they get the retry's, and so
    do the words after them that both heard."""
    old = [w for w in words if a <= w["t0"] and w["t1"] <= b]
    before, after = [w for w in words if w["t1"] <= a and w["t0"] < a], [w for w in words if w["t0"] >= b]
    if not new:
        return new
    for n in range(min(3, len(old), len(lead)), 0, -1):
        said = _tokens(old[:n])
        if any(said) and said == _tokens(lead[-n:]) and said not in (_tokens(new[:n]), _tokens(before[-n:])):
            if old[n - 1]["t1"] <= new[0]["t0"] + 0.1:
                start = old[n - 1]["t1"]
                new = [*old[:n], *({**w, "t0": max(w["t0"], start), "t1": max(w["t1"], start)} for w in new)]
            else:
                more = _agree(before[::-1], lead[:-n][::-1])
                new = [*lead[len(lead) - n - more :], *new]
            old = old[n:]
            break
    for n in range(min(3, len(old), len(trail)), 0, -1):
        said = _tokens(old[-n:])
        if any(said) and said == _tokens(trail[:n]) and said not in (_tokens(new[-n:]), _tokens(after[:n])):
            if old[-n]["t0"] >= new[-1]["t1"] - 0.1:
                stop = old[-n]["t0"]
                new = [*({**w, "t0": min(w["t0"], stop), "t1": min(w["t1"], stop)} for w in new), *old[-n:]]
            else:
                new = [*new, *trail[: n + _agree(after, trail[n:])]]
            break
    return new


def _agree(xs: list[dict], ys: list[dict]) -> int:
    """How many words from the start on are the same in both."""
    return next((k for k, (x, y) in enumerate(zip(xs, ys)) if _token(x) != _token(y)), min(len(xs), len(ys)))


BESIDE_S = 3.0
ECHO_S = 0.5  # a word this close to the edge of a stretch can be the word beyond it, heard a little later or earlier


def without_echo(words: list[dict], new: list[dict], a: float, b: float, lead: list[dict], trail: list[dict]) -> list[dict]:
    """``new``, the words a retry heard from ``a`` to ``b``, without those that are the ones before or after that stretch
    in ``words`` once more: a retry times a word at the edge a little off, and it would stand there twice. ``lead`` and
    ``trail``: what the retry heard outside the stretch; a word it heard there as well was said twice."""

    def echo(near: list[dict], own: list[dict], beyond: list[dict]) -> int:
        """How many of ``own`` repeat ``near``; all three lists start at the edge and go away from it."""
        for n in range(min(3, len(near), len(own)), 0, -1):
            said = [_token(w) for w in reversed(near[:n])]
            if any(said) and said == [_token(w) for w in own[:n]]:
                twice = said == [_token(w) for w in reversed(beyond[:n])]
                apart = max(near[0]["t0"], own[0]["t0"]) - min(near[0]["t1"], own[0]["t1"])
                return 0 if twice or apart > ECHO_S else n
        return 0

    before = [w for w in words if w["t1"] <= a and w["t0"] < a]
    after = [w for w in words if w["t0"] >= b]
    new = new[echo(before[:-4:-1], new, lead[::-1]) :]
    return new[: len(new) - echo(after[:3], new[::-1], trail)]


def _missing(issues: list[Problem]) -> list[Problem]:
    """Where words are missing, with the impossible times right beside it: a word is stretched over those it lost."""
    holes = [p for p in issues if p.missing]
    return [p for p in issues if any(p.start < h.end + BESIDE_S and h.start < p.end + BESIDE_S for h in holes)]


def repair(
    words: list[dict],
    speech: list[Span],
    duration: float,
    decode: Callable[[float, float], list[dict]],
    timing: bool = True,
) -> tuple[list[dict], list[Problem]]:
    """One attempt per suspect region. Compare both versions on the same audio, retaining ties. ``timing`` off: only
    where words are missing or right beside it, not where only times are impossible."""
    issues = problems(words, speech)
    if not issues:
        return words, []
    for a, b in windows(words, speech, issues if timing else _missing(issues), duration):
        # Never split a word at a splice or silently lose the rest of a boundary word.
        a = min((w["t0"] for w in words if w["t0"] < a < w["t1"]), default=a)
        b = max((w["t1"] for w in words if w["t0"] < b < w["t1"]), default=b)
        if b - a > WINDOW_S + 1e-6 or b <= a:
            continue
        new = decode(a, b)
        if not new or any(w["t0"] > w["t1"] for w in new):
            continue
        # A retry can agree with words beyond the stretch: they are heard anew with it, none of them split.
        a, b = min(a, new[0]["t0"]), max(b, *(w["t1"] for w in new))
        a = min((w["t0"] for w in words if w["t0"] < a < w["t1"]), default=a)
        b = max((w["t1"] for w in words if w["t0"] < b < w["t1"]), default=b)
        if any(x["t0"] > y["t0"] for x, y in zip(new, new[1:])):
            continue
        candidate = [w for w in words if w["t1"] <= a and w["t0"] < a] + new + [w for w in words if w["t0"] >= b and w["t1"] > b]
        remaining = problems(candidate, speech)
        # Never trade a timing glitch for lost speech, or reward one long word for filling a hole.
        lost, was_lost = (sum(p.seconds for p in ps if p.missing) for ps in (remaining, issues))
        # Whole lines that were missed are worth an "uh"; a better time for one word is not.
        if lost > was_lost or not _keeps_neighbours(words, new, issues, a, b, fillers=lost >= was_lost):
            continue
        if sum(p.seconds for p in remaining if not p.missing) > sum(p.seconds for p in issues if not p.missing):
            continue
        if sum(p.seconds for p in remaining) < sum(p.seconds for p in issues):
            words, issues = candidate, remaining
    return words, issues
