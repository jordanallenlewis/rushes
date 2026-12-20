"""The highlights cut engine (``cut.engine = "highlights"``): the best moments of a take by picture and sound.

For footage where the words do not carry the edit (an action recording, a long raw take with only occasional talk, a
workshop clip under machine noise), and for any take that must come down to a set length: ``cut.target_s`` seconds of
the take, in shots of ``cut.shot_min_s`` to ``cut.shot_max_s``, played in source order.

Every step of ``STEP`` seconds gets a score from four signals, each ranked within the take (0..1), so a loud or busy
take is judged against itself:

- picture: analyze's activity (mean luma change per second), the part of the take where something moves;
- loudness: the voice track's level (the sound of the action: sparks, a tool, a crowd);
- onsets: how far the level rises over the second before (a hit, a start, a spark), what a cut on the sound lands on;
- speech: a sentence of the transcript covers the step (a spoken line is a moment too).

A signal that does not vary over the take (no analysis, digital silence, no transcript) carries no weight; the others
share it. Shots are taken best first: the window with the highest mean score inside one picture scene (it never crosses
a hard cut, except to finish a sentence), never starting or ending inside a spoken sentence (it grows to hold the whole
sentence, up to ``SENTENCE_GROW`` x the longest shot, or gives it up; longer sentences are used, whole, only when the
edit would otherwise stay under half the target), kept at least one longest shot away from the shots already
taken so the edit covers the whole take (unless that costs more than ``SPREAD_SLACK`` of mean score: then the best
window next to one wins), until the target is filled. Moments named in ``cut.include`` are taken first. A take no longer than the target plus one shortest shot is kept whole.

With small frames of the take (``look``) three more rules hold, each judged on the picture itself:

- variety: a view that is already in the edit counts for less each time it comes back (``REPEAT_COST``), so one camera
  that happens to be busy does not fill the edit while the others are never seen;
- detail: a picture with almost nothing in it (smoke, sky, a covered lens) ranks under one that shows something;
- fades: no shot runs across a dissolve of the source, as it never crosses a hard cut.

Pure functions; the cut stage reads the inputs and places the pieces (``rushes.stages.cut``).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

STEP = 0.25  # seconds per score step
WEIGHTS = {"picture": 0.45, "loudness": 0.25, "onsets": 0.15, "speech": 0.15}
ONSET_BACK_S = 1.0  # an onset is the rise of the level over the mean of this much before it
SPREAD_SLACK = 0.1  # a shot away from the others is taken while its mean score is at most this under the best
SENTENCE_GROW = 3.0  # a shot grows to hold a whole sentence up to this many times cut.shot_max_s

LOOK_SIZE = (64, 36)  # the small frames ``look`` reads, one per step
VIEW_GRID = (8, 6)  # a view's signature: the mean colour of this many blocks
SAME_VIEW = (0.06, 0.12)  # RMS of two signatures (0..1): one view up to the first, unrelated from the second on
REPEAT_COST = 0.45  # off the mean score of a shot, per shot of the very same view already in the edit; twice that when
# the two would follow each other (one camera cutting to itself is a jump)
BARE_SHARE = 0.3  # less picture detail than this share of the take's median is a bare picture
BARE_COST = 2.0  # off the score of a bare step: chosen only when nothing else is left
FADE_SPANS_S = (0.5, 0.75, 1.0)  # half lengths a dissolve is looked for at
FADE_CHANGE = 0.08  # the picture before and after a dissolve differ by at least this
FADE_MIX = 0.3  # and the frame between them is their average to within this share of that difference (a hard cut: 0.5)
FADE_MAX_SHARE = 0.25  # more "dissolves" than this much of the take is a moving camera, not an edited film


def _rank(x: np.ndarray) -> np.ndarray | None:
    """Each value's rank within ``x`` as 0..1 (ties share their mean rank); None when ``x`` does not vary."""
    if len(x) == 0 or float(np.max(x) - np.min(x)) < 1e-9:
        return None
    order = np.argsort(x, kind="stable")
    ranks = np.empty(len(x), dtype=float)
    ranks[order] = np.arange(len(x), dtype=float)
    vals, inv = np.unique(x, return_inverse=True)
    mean_rank = np.bincount(inv, weights=ranks) / np.bincount(inv)
    return mean_rank[inv] / max(1, len(x) - 1) if len(vals) > 1 else None


def signals(
    duration: float,
    *,
    activity: Sequence[dict] = (),
    envelope: np.ndarray | None = None,
    hop: float = 0.01,
    sentences: Sequence[dict] = (),
) -> dict[str, np.ndarray]:
    """The raw per-step signals (picture, loudness, onsets, speech); a missing input gives no entry."""
    n = max(1, math.ceil(duration / STEP - 1e-9))
    centres = (np.arange(n) + 0.5) * STEP
    out: dict[str, np.ndarray] = {}
    if activity:
        ts = np.array([float(a["t"]) for a in activity])
        vs = np.array([float(a["value"]) for a in activity])
        idx = np.clip(np.searchsorted(ts, centres, side="right") - 1, 0, len(ts) - 1)
        out["picture"] = vs[idx]
    if envelope is not None and len(envelope):
        env = np.maximum(np.asarray(envelope, dtype=float), -120.0)
        per = max(1, int(round(STEP / hop)))
        m = math.ceil(len(env) / per)
        padded = np.concatenate([env, np.full(m * per - len(env), env[-1])]).reshape(m, per).mean(axis=1)
        loud = np.concatenate([padded, np.full(max(0, n - m), padded[-1])])[:n]
        out["loudness"] = loud
        back = max(1, int(round(ONSET_BACK_S / STEP)))
        prior = np.array([loud[max(0, i - back) : i].mean() if i else loud[0] for i in range(n)])
        out["onsets"] = np.maximum(0.0, loud - prior)
    if sentences:
        speech = np.zeros(n)
        for s in sentences:
            speech[(centres >= float(s["t0"])) & (centres < float(s["t1"]))] = 1.0
        out["speech"] = speech
    return out


def scores(sig: dict[str, np.ndarray], weights: dict[str, float] | None = None) -> tuple[np.ndarray, dict[str, float]]:
    """The weighted score per step and the weights actually used (signals without variation drop out)."""
    weights = weights or WEIGHTS
    n = max((len(v) for v in sig.values()), default=1)
    total = np.zeros(n)
    used: dict[str, float] = {}
    for name, w in weights.items():
        r = _rank(sig[name]) if name in sig else None
        if r is None:
            continue
        total += w * r
        used[name] = w
    s = sum(used.values())
    if s:
        total /= s
        used = {k: round(v / s, 4) for k, v in used.items()}
    return total, used


def look(frames: np.ndarray) -> dict[str, np.ndarray]:
    """What ``choose`` needs to know about the picture, from one small RGB frame per step (``n x h x w x 3``, 0..255):
    ``view`` (each step's signature), ``detail`` (mean luma gradient) and ``fade`` (the step is inside a dissolve)."""
    x = np.asarray(frames, dtype=np.float32) / 255.0
    n, h, w, _ = x.shape
    gw, gh = VIEW_GRID
    ys, xs = np.linspace(0, h, gh + 1).astype(int), np.linspace(0, w, gw + 1).astype(int)
    view = np.stack(
        [x[:, ys[j] : ys[j + 1], xs[i] : xs[i + 1]].mean(axis=(1, 2)) for j in range(gh) for i in range(gw)], axis=1
    ).reshape(n, -1)
    luma = x @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    detail = np.abs(np.diff(luma, axis=1)).mean(axis=(1, 2)) + np.abs(np.diff(luma, axis=2)).mean(axis=(1, 2))
    small = x.reshape(n, -1)
    fade = np.zeros(n, dtype=bool)
    for span in FADE_SPANS_S:
        k = max(1, round(span / STEP))
        if n <= 2 * k:
            continue
        a, mid, b = small[: n - 2 * k], small[k : n - k], small[2 * k :]
        change = np.sqrt(((b - a) ** 2).mean(axis=1))
        off = np.sqrt(((mid - (a + b) / 2) ** 2).mean(axis=1))
        for i in np.flatnonzero((change >= FADE_CHANGE) & (off <= FADE_MIX * change)):
            fade[i + 1 : i + 2 * k] = True  # the steps strictly between the two clean pictures
    if fade.mean() > FADE_MAX_SHARE:
        fade[:] = False
    return {"view": view, "detail": detail, "fade": fade}


def _sentence_edges(a: float, b: float, sentences: Sequence[dict], limit: float, duration: float) -> tuple[float, float]:
    """Move [a, b) so no sentence is split: grow over a sentence it cuts while the shot stays under ``limit``, else
    give the sentence up (the edge moves out of it)."""
    for s in sentences:
        t0, t1 = float(s["t0"]), float(s["t1"])
        if t0 < a < t1:  # starts inside
            a = t0 if b - t0 <= limit else t1
        if t0 < b < t1:  # ends inside
            b = t1 if t1 - a <= limit else t0
    return max(0.0, a), min(duration, b)


def choose(
    duration: float,
    score: np.ndarray,
    *,
    target_s: float,
    shot_min_s: float,
    shot_max_s: float,
    scenes: Sequence[float] = (),
    sentences: Sequence[dict] = (),
    include: Sequence[Sequence[float]] = (),
    picture: dict[str, np.ndarray] | None = None,
) -> list[dict]:
    """The chosen shots in source order: ``{"src0", "src1", "sids", "score"}`` (``score``: the shot's mean step score).
    ``include``: ``[start, end]`` moments that are always in the edit, as given (a sentence at their edges is finished);
    they count towards the target and the rest is chosen around them. ``picture``: ``look``'s result (variety, detail,
    fades); without it the score alone decides."""
    shot_max_s = max(shot_max_s, shot_min_s)
    sents = sorted(sentences, key=lambda s: float(s["t0"]))

    def sids(a: float, b: float) -> list[int]:
        return [int(s["id"]) for s in sents if a - 0.01 <= float(s["t0"]) and float(s["t1"]) <= b + 0.01]

    if duration <= target_s + shot_min_s:
        return [{"src0": 0.0, "src1": duration, "sids": sids(0.0, duration), "score": round(float(np.mean(score)), 4)}]
    n = len(score)
    cuts = sorted({int(round(t / STEP)) for t in scenes if 0 < t < duration})
    scene_of = np.zeros(n, dtype=int)
    for c in cuts:
        scene_of[min(c, n) :] += 1
    lmax, lmin = max(1, round(shot_max_s / STEP)), max(1, round(shot_min_s / STEP))
    picks: list[tuple[float, float, float]] = []
    barred = np.zeros(n, dtype=bool)  # steps whose windows cannot be a shot without splitting a sentence
    grow = SENTENCE_GROW * shot_max_s
    for a, b in sorted((max(0.0, float(a)), min(duration, float(b))) for a, b in include):
        if b - a <= 0:
            continue
        a, b = _sentence_edges(a, b, sents, math.inf, duration)
        if picks and a < picks[-1][1]:
            a, b = picks[-1][0], max(b, picks.pop()[1])
        picks.append((a, b, float(np.mean(score[int(a / STEP) : max(int(a / STEP) + 1, math.ceil(b / STEP))]))))
    total = sum(b - a for a, b, _ in picks)
    worth = np.asarray(score, dtype=float)
    view = None
    if picture is not None and len(picture["view"]):
        at = np.minimum(np.arange(n), len(picture["view"]) - 1)  # the last steps may have no frame of their own
        view, detail = picture["view"][at], picture["detail"][at]
        worth = worth - BARE_COST * (detail < BARE_SHARE * float(np.median(detail)))
        faded = picture["fade"][at]
    else:
        faded = np.zeros(n, dtype=bool)
    likeness: list[np.ndarray] = []  # per shot in ``picks``: how much each step's view is the one it shows (0..1)

    def shown(a: float, b: float) -> np.ndarray:
        if view is None:
            return np.zeros(n)
        i0 = min(n - 1, int(a / STEP))
        apart = np.full(n, np.inf)  # a shot may show more than one view (a moment the user named): the nearest counts
        for v in view[i0 : max(i0 + 1, math.ceil(b / STEP)) : round(1 / STEP)]:
            apart = np.minimum(apart, np.sqrt(((view - v) ** 2).mean(axis=1)))
        return np.clip((SAME_VIEW[1] - apart) / (SAME_VIEW[1] - SAME_VIEW[0]), 0.0, 1.0)

    def repeats() -> np.ndarray:
        """How much of each step's view the edit shows already, and shows right before or after it."""
        out = np.sum(likeness, axis=0) if likeness else np.zeros(n)
        order = sorted(range(len(picks)), key=lambda k: picks[k][0])
        for k, at in enumerate(order):
            before = int(picks[order[k - 1]][1] / STEP) if k else 0
            after = int(picks[order[k + 1]][0] / STEP) if k + 1 < len(order) else n
            out[before:after] += likeness[at][before:after]
        return out

    likeness += [shown(a, b) for a, b, _ in picks]

    def best_window(gap: float, want: int) -> tuple[int, int, float] | None:
        blocked = barred | faded
        for a, b, _ in picks:
            blocked[max(0, int(math.floor((a - gap) / STEP + 1e-9))) : min(n, int(math.ceil((b + gap) / STEP - 1e-9)))] = True
        csum = np.concatenate([[0.0], np.cumsum(worth - REPEAT_COST * repeats())])
        bad = np.concatenate([[0], np.cumsum(blocked)])
        for win in range(min(want, n), lmin - 1, -1):
            means = (csum[win:] - csum[:-win]) / win
            ok = ((bad[win:] - bad[:-win]) == 0) & (scene_of[: n - win + 1] == scene_of[win - 1 :])
            if ok.any():
                i = int(np.argmax(np.where(ok, means, -np.inf)))
                return i, win, float(means[i])
        return None

    while total < target_s - 1e-6:
        want = min(lmax, max(lmin, round((target_s - total) / STEP)))
        free = best_window(0.0, want)
        if free is None:
            if total < target_s / 2 and not math.isinf(grow) and barred.any():
                grow, barred[:] = math.inf, False  # take long sentences whole
                continue
            if not picks and lmin > 1:
                # A montage may have no scene as long as the requested minimum.
                lmin, barred[:] = 1, False
                continue
            break
        spread = best_window(shot_max_s, want)  # a shot away from the others covers more of the take
        i, win, mean = spread if spread is not None and spread[2] >= free[2] - SPREAD_SLACK else free
        end = min(duration, (i + win) * STEP)
        a, b = _sentence_edges(i * STEP, end, sents, grow, duration)
        if (
            b <= a
            or b - a < min(shot_min_s, end - i * STEP) - STEP
            or faded[int(a / STEP) : math.ceil(b / STEP)].any()
            or any(a < pb and pa < b for pa, pb, _ in picks)
        ):
            barred[i + win // 2] = True  # the sentence rule left nothing usable here: look elsewhere, never split it
            continue
        picks.append((a, b, float(np.mean(score[int(a / STEP) : max(int(a / STEP) + 1, math.ceil(b / STEP))]))))
        likeness.append(shown(a, b))
        total += b - a
    picks.sort()
    return [{"src0": round(a, 4), "src1": round(b, 4), "sids": sids(a, b), "score": round(m, 4)} for a, b, m in picks]
