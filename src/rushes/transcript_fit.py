"""Compare the timed transcript with unpadded Silero speech in take time."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

Span = tuple[float, float]
MAX_RETRIES = 4
WINDOW_S = 25.0
ECHO_WORDS = 4  # so many words of the primer in its own order
ECHO = "the recogniser repeats the text it was primed with"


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


def _token(w: dict) -> str:
    return "".join(c for c in w["w"].casefold() if c.isalnum())


def echoes(words: list[dict], primer: str) -> list[Problem]:
    """Where the recogniser gives back the text it was primed with (``primer``) instead of what is said: at least
    ``ECHO_WORDS`` words in the primer's own order, with every word around them that the primer holds too. It does that
    over a hesitation, a breath or noise. A speaker can say such words: the look at the place without a primer decides."""
    said = [t for part in primer.split() if (t := _token({"w": part}))]
    if len(said) < ECHO_WORDS:
        return []
    known, runs = set(said), {tuple(said[k : k + ECHO_WORDS]) for k in range(len(said) - ECHO_WORDS + 1)}
    # the primer is full of hesitations, which come and go: the same words without them count as well
    fluent = [t for t in said if len(t) > 2 or t in ("we", "it", "is")]
    runs |= {tuple(fluent[k : k + ECHO_WORDS]) for k in range(len(fluent) - ECHO_WORDS + 1)}
    rows = [(k, t) for k, w in enumerate(words) if (t := _token(w))]
    found, k = [], 0
    while k < len(rows):
        end = k
        while end < len(rows) and rows[end][1] in known:
            end += 1
        got = [t for _, t in rows[k:end]]
        plain = [t for t in got if len(t) > 2 or t in ("we", "it", "is")]
        if any(tuple(ts[j : j + ECHO_WORDS]) in runs for ts in (got, plain) for j in range(len(ts))):
            a, b = words[rows[k][0]]["t0"], words[rows[end - 1][0]]["t1"]
            found.append(Problem(a, b, ECHO, max(b - a, 0.15)))
        k = max(end, k + 1)
    return found


def problems(words: list[dict], speech: list[Span], primer: str = "") -> list[Problem]:
    """Count only voiced time inside each gap. A single short word can be a perfectly good 'a' or 'I'."""
    found = echoes(words, primer)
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
            found.append(Problem(gaps[0][0], gaps[-1][1], reason, missing, missing=True))
        if i == len(heard):
            break
        a, b = heard[i]["t0"], heard[i]["t1"]
        if b - a >= 2:
            found.append(Problem(a, b, "one word lasts unusually long", b - a))
        if i >= 2 and b - heard[i - 2]["t0"] <= 0.15:
            found.append(Problem(heard[i - 2]["t0"], b, "several words are squeezed together", 0.15))
        cursor = max(cursor, b)
    return sorted(found, key=lambda p: p.start)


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
    for a, b in spans:
        while a < b and len(result) < MAX_RETRIES:
            end = min(a + WINDOW_S, b)
            if end < b:
                end = max((t for t in breaks if end - 4 < t <= end), default=end)
            result.append((a, end))
            a = end
    return result


def _apart(p: Problem, speech: list[Span]) -> bool:
    return sum(max(0.0, min(b, p.end) - max(a, p.start)) for a, b in speech) < 0.2


def _keeps_neighbours(words: list[dict], new: list[dict], issues: list[Problem], a: float, b: float) -> bool:
    """Reliable words must still occur in order, allowing punctuation changes and insertions."""
    retry = (_token(w) for w in new if not w.get("unheard"))
    for w in words:
        if w.get("unheard") or w["t0"] < a or w["t1"] > b:
            continue
        if any(not p.missing and p.start < w["t1"] and w["t0"] < p.end for p in issues):
            continue
        if (text := _token(w)) and text not in retry:
            return False
    return True


def repair(
    words: list[dict], speech: list[Span], duration: float, decode: Callable[[float, float], list[dict] | None], primer: str = ""
) -> tuple[list[dict], list[Problem]]:
    """One attempt per suspect region. Compare both versions on the same audio, retaining ties. ``primer``: the text the
    recogniser was given before ``words``; ``decode`` listens without it, so words it finds again were said. It returns None when it
    could not listen. Echoes have their own number of tries: they never take one from speech without words."""
    issues = problems(words, speech, primer)
    if not issues:
        return words, []
    first = windows(words, speech, [p for p in issues if p.reason != ECHO], duration)
    said_again: list[Span] = []
    for a, b in first + windows(words, speech, [p for p in issues if p.reason == ECHO], duration):
        # Never split a word at a splice or silently lose the rest of a boundary word.
        a = min((w["t0"] for w in words if w["t0"] < a < w["t1"]), default=a)
        b = max((w["t1"] for w in words if w["t0"] < b < w["t1"]), default=b)
        if b - a > WINDOW_S + 1e-6 or b <= a:
            continue
        new = decode(a, b)
        if new is None:
            continue
        if new:
            said_again.append((a, b))
        elif speech and any(p.reason == ECHO and _apart(p, speech) and a <= p.start and p.end <= b for p in issues):
            # nothing is heard without the primer, and the speech detector hears nobody there either
            gone = [p for p in issues if p.reason == ECHO and _apart(p, speech) and a <= p.start and p.end <= b]
            words = [w for w in words if not any(p.start <= w["t0"] and w["t1"] <= p.end for p in gone)]
            issues = problems(words, speech, primer)
        if not new or any(not a <= w["t0"] <= w["t1"] <= b for w in new):
            continue
        if any(x["t0"] > y["t0"] for x, y in zip(new, new[1:])):
            continue
        if not _keeps_neighbours(words, new, issues, a, b):
            continue
        candidate = [w for w in words if w["t1"] <= a and w["t0"] < a] + new + [w for w in words if w["t0"] >= b and w["t1"] > b]
        remaining = problems(candidate, speech, primer)
        # Never trade a timing glitch for lost speech, or reward one long word for filling a hole.
        if sum(p.seconds for p in remaining if p.missing) > sum(p.seconds for p in issues if p.missing):
            continue
        if sum(p.seconds for p in remaining if not p.missing) > sum(p.seconds for p in issues if not p.missing):
            continue
        if sum(p.seconds for p in remaining) < sum(p.seconds for p in issues):
            words, issues = candidate, remaining
    return words, [p for p in issues if p.reason != ECHO or not any(a <= p.start and p.end <= b for a, b in said_again)]
