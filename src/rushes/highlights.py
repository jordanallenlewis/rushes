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

Where several recordings were joined into one take (``ingest.clips``) the joins are known exactly and are always hard
cuts, whatever the picture detector says: no shot, not even one that finishes a sentence or was asked for by name, runs
from one recording into the next (``joins``). Shots end and start on the scene's own frames, not on the score steps.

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
SHORT_SHOT_S = 1.0  # no two cuts are closer than this unless cut.shot_min_s asks for shorter shots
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


def steps_between(flags: np.ndarray) -> list[tuple[float, float]]:
    """The stretches of the take (s) whose score steps are flagged."""
    edges = np.flatnonzero(np.diff(np.concatenate([[False], np.asarray(flags, bool), [False]]).astype(int)))
    return [(a * STEP, b * STEP) for a, b in zip(edges[::2], edges[1::2])]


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


def scene_spans(
    duration: float, scenes: Sequence[float] = (), joins: Sequence[float] = (), fps: float | None = None
) -> list[tuple[float, float]]:
    """The stretches of the take a shot may lie in, one per scene, in source order: from its first whole frame to its
    last (``fps``; plain seconds without it). A join of two recordings keeps one more frame clear on either side: the
    container's times may place it a frame off. A detected cut at a join is the join."""
    joins = sorted(float(t) for t in joins if 0 < t < duration)
    near = 2.0 / fps if fps else 0.05
    cuts = [(float(t), False) for t in scenes if 0 < t < duration and all(abs(t - j) > near for j in joins)]
    marks = sorted(set(cuts) | {(j, True) for j in joins})
    out: list[tuple[float, float]] = []
    start = 0.0
    for t, join in marks:
        margin = 1 if join else 0
        frame = round(t * fps) if fps else 0
        a, b = (max(0, frame - margin) / fps, (frame + margin) / fps) if fps else (t, t)
        if a > start:
            out.append((start, a))
        start = max(start, b)
    if duration > start:
        out.append((start, duration))
    return out


def split_at_joins(pieces: Sequence[dict], joins: Sequence[float], fps: float) -> list[dict]:
    """``pieces`` with every one that runs over a join of two recordings cut there. A sliver under ``SHORT_SHOT_S``
    beside a longer part of the same piece goes: a flash of the other recording."""
    out: list[dict] = []
    marks = [round(float(j) * fps) / fps for j in joins]
    for p in pieces:
        a, b = float(p["src0"]), float(p["src1"])
        edges = [a, *(m for m in sorted(marks) if a + 0.5 / fps < m < b - 0.5 / fps), b]
        parts = list(zip(edges, edges[1:]))
        longest = max(y - x for x, y in parts)
        out += [dict(p, src0=x, src1=y) for x, y in parts if y - x >= SHORT_SHOT_S or y - x == longest]
    return out


def sentence_parts(sentences: Sequence[dict], joins: Sequence[float]) -> list[dict]:
    """The sentences with one that runs over a join cut there: two recordings, two stretches of speech."""
    out = []
    for s in sentences:
        edges = [float(s["t0"]), *(j for j in sorted(joins) if float(s["t0"]) < j < float(s["t1"])), float(s["t1"])]
        out += [{"t0": a, "t1": b} for a, b in zip(edges, edges[1:])]
    return out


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
    joins: Sequence[float] = (),
    blocked: Sequence[tuple[float, float]] = (),
    fps: float | None = None,
) -> list[dict]:
    """The chosen shots in source order: ``{"src0", "src1", "sids", "score"}`` (``score``: the shot's mean step score).
    ``include``: ``[start, end]`` moments that are always in the edit, as given (a sentence at their edges is finished);
    they count towards the target and the rest is chosen around them. ``picture``: ``look``'s result (variety, detail,
    fades); without it the score alone decides. ``joins``: where one recording ends and the next starts (module
    docstring). ``blocked``: stretches no shot may touch (damaged pictures, speech that must not be heard). ``fps``: the
    source's frame rate; the edges of a shot at a scene's edge are then whole frames.

    No shot is shorter than ``shot_min_s`` while a scene holds a longer one; a montage whose scenes are all shorter
    gives shots of at least ``SHORT_SHOT_S`` (or ``shot_min_s``, when that is less), and only under that whole scenes."""
    shot_max_s = max(shot_max_s, shot_min_s)
    sents = sorted(sentences, key=lambda s: float(s["t0"]))
    edges = sentence_parts(sents, joins)

    def sids(a: float, b: float) -> list[int]:
        return [int(s["id"]) for s in sents if a - 0.01 <= float(s["t0"]) and float(s["t1"]) <= b + 0.01]

    if duration <= target_s + shot_min_s:
        whole = [0.0, *(t for t in sorted(joins) if 0 < t < duration), duration]
        value = round(float(np.mean(score)), 4)
        return [{"src0": a, "src1": b, "sids": sids(a, b), "score": value} for a, b in zip(whole, whole[1:])]
    n = len(score)

    def mean_score(a: float, b: float) -> float:
        return float(np.mean(score[int(a / STEP) : max(int(a / STEP) + 1, math.ceil(b / STEP))]))

    spans, recordings = scene_spans(duration, scenes, joins, fps), scene_spans(duration, (), joins, fps)
    centres = (np.arange(n) + 0.5) * STEP
    scene_of = np.clip(np.searchsorted([a for a, _ in spans], centres, side="right") - 1, 0, len(spans) - 1)
    shut = np.zeros(n, dtype=bool)
    for a, b in blocked:
        shut[max(0, int(a / STEP + 1e-9)) : max(0, math.ceil(b / STEP - 1e-9))] = True
    # A shot lies on whole score steps, except at the edges of its scene. ``least`` is the shortest shot in seconds and
    # ``lmin`` the fewest steps that can hold it, so a window of ``lmin`` steps is grown to ``least`` inside its scene.
    least = float(shot_min_s)
    lmax, lmin = max(1, int(shot_max_s / STEP + 1e-9)), max(1, int(least / STEP + 1e-9))
    picks: list[tuple[float, float, float]] = []
    barred = np.zeros(n, dtype=bool)  # steps whose windows cannot be a shot without splitting a sentence
    grow = SENTENCE_GROW * shot_max_s
    for a, b in sorted((max(0.0, float(a)), min(duration, float(b))) for a, b in include):
        if b - a <= 0:
            continue
        a, b = _sentence_edges(a, b, edges, math.inf, duration)
        if picks and a < picks[-1][1]:
            a, b = picks[-1][0], max(b, picks.pop()[1])
        picks.append((a, b, mean_score(a, b)))
    if joins:
        named = split_at_joins([{"src0": a, "src1": b} for a, b, _ in picks], joins, fps or 1000.0)
        picks = [(p["src0"], p["src1"], mean_score(p["src0"], p["src1"])) for p in named]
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
        closed = barred | faded | shut
        for a, b, _ in picks:
            closed[max(0, int(math.floor((a - gap) / STEP + 1e-9))) : min(n, int(math.ceil((b + gap) / STEP - 1e-9)))] = True
        csum = np.concatenate([[0.0], np.cumsum(worth - REPEAT_COST * repeats())])
        bad = np.concatenate([[0], np.cumsum(closed)])
        for win in range(min(want, n), lmin - 1, -1):
            means = (csum[win:] - csum[:-win]) / win
            ok = ((bad[win:] - bad[:-win]) == 0) & (scene_of[: n - win + 1] == scene_of[win - 1 :])
            if ok.any():
                i = int(np.argmax(np.where(ok, means, -np.inf)))
                return i, win, float(means[i])
        return None

    def fit(i: int, win: int) -> tuple[float, float]:
        """The window of ``win`` steps from ``i`` on its scene's own frames, at least ``least`` long where there is room."""
        lo, hi = spans[scene_of[i]]
        a, b = max(lo, i * STEP), min(hi, (i + win) * STEP)
        # a neighbour, a dissolve or a blocked stretch bounds it as the scene does
        others = [(x, y) for x, y, _ in picks]
        for k in np.flatnonzero(faded | shut):
            others.append((k * STEP, (k + 1) * STEP))
        lo = max([lo, *(y for _, y in others if y <= a + 1e-9)])
        hi = min([hi, *(x for x, _ in others if x >= b - 1e-9)])
        if b - a < least:
            b = min(hi, a + least)
            a = max(lo, b - least)
        return a, b

    while total < target_s - 1e-6:
        want = min(lmax, max(math.ceil(least / STEP - 1e-9), round((target_s - total) / STEP), lmin))
        free = best_window(0.0, want)
        if free is None:
            if total < target_s / 2 and not math.isinf(grow) and barred.any():
                grow, barred[:] = math.inf, False  # take long sentences whole
                continue
            if not picks and least > STEP:
                # A montage may have no scene as long as the requested minimum.
                least = SHORT_SHOT_S if least > SHORT_SHOT_S else STEP
                lmin, barred[:] = max(1, int(least / STEP + 1e-9)), False
                continue
            break
        spread = best_window(shot_max_s, want)  # a shot away from the others covers more of the take
        i, win, mean = spread if spread is not None and spread[2] >= free[2] - SPREAD_SLACK else free
        a, b = _sentence_edges(*fit(i, win), edges, grow, duration)
        if joins:  # a sentence grows up to a join, never over it
            r0, r1 = max(recordings, key=lambda r: min(b, r[1]) - max(a, r[0]))
            a, b = max(a, r0), min(b, r1)
        if (
            b - a < least - 1e-6
            or (faded | shut)[int(a / STEP + 1e-9) : math.ceil(b / STEP - 1e-9)].any()
            or any(a < pb and pa < b for pa, pb, _ in picks)
        ):
            barred[i + win // 2] = True  # the sentence rule left nothing usable here: look elsewhere, never split it
            continue
        picks.append((a, b, mean_score(a, b)))
        likeness.append(shown(a, b))
        total += b - a
    picks.sort()
    return [{"src0": round(a, 4), "src1": round(b, 4), "sids": sids(a, b), "score": round(m, 4)} for a, b, m in picks]
