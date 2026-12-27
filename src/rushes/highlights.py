"""The highlights cut engine (``cut.engine = "highlights"``): the best moments of a take by picture and sound.

For footage where the words do not carry the edit (an action recording, a long raw take with only occasional talk, a
workshop clip under machine noise), and for any take that must come down to a set length: ``cut.target_s`` seconds of
the take, in shots of ``cut.shot_min_s`` to ``cut.shot_max_s``, played in source order.

Every step of ``STEP`` seconds gets a score from five signals, each ranked within the take (0..1), so a loud or busy
take is judged against itself:

- picture: analyze's activity (mean luma change per second), the part of the take where something moves;
- loudness: the voice track's level (the sound of the action: sparks, a tool, a crowd);
- onsets: how far the level rises over the second before (a hit, a start, a spark), what a cut on the sound lands on;
- speech: a sentence of the transcript covers the step (a spoken line is a moment too);
- view: how much there is to look at (colour, sharp detail, light: ``thumbs.context.appeal``, as for thumbnails), so a
  composed picture counts when nothing in it moves.

A signal that does not vary over the take (no analysis, digital silence, no transcript) carries no weight; the others
share it. Shots are taken best first: the window with the highest mean score inside one picture scene (it never crosses
a hard cut, except to finish a sentence), never starting or ending inside a spoken sentence (it grows to hold the whole
sentence, up to ``SENTENCE_GROW`` x the longest shot, or gives it up; longer sentences are used, whole, only when the
edit would otherwise stay under half the target), kept at least one longest shot away from the shots already
taken so the edit covers the whole take (unless that costs more than ``SPREAD_SLACK`` of mean score: then the best
window next to one wins), until the target is filled. Moments named in ``cut.include`` are taken first. A take no longer
than the target plus one shortest shot is kept whole.

A long recording is also shown across its length: a step near a chosen shot, near measured against the distance the
shots would have if they were evenly spread, loses up to ``PULL_COST`` (``pull``). That is a soft pull, a part that is
better by more than it still gets several shots, and it grows with how much longer the take is than the edit
(``PULL_FROM`` to ``PULL_FULL`` times): a take a few times the length of its edit is chosen as if there were none.

With small frames of the take (``look``) four more rules hold, each judged on the picture itself:

- variety: a view that is already in the edit counts for less each time it comes back (``REPEAT_COST``), so one camera
  that happens to be busy does not fill the edit while the others are never seen. Two pictures are one view when their
  colours agree block by block, or when their layout does in another light (an exposure that drifts, a sun that rises);
- spoiled pictures: one that is mostly blown out, black, out of focus or covered by something close loses up to
  ``SPOILED_COST``, however much it moves (a glove over the lens, a lamp straight into it);
- detail: a picture with almost nothing in it (smoke, sky, a covered lens) ranks under one that shows something;
- fades: no shot runs across a dissolve of the source, as it never crosses a hard cut.

Where several recordings were joined into one take (``ingest.clips``) the joins are known exactly and are always hard
cuts, whatever the picture detector says: no shot, not even one that finishes a sentence or was asked for by name, runs
from one recording into the next (``joins``). Shots end and start on the scene's own frames, not on the score steps.

``reasons`` says in plain words why each piece of the finished edit is in it.

Pure functions; the cut stage reads the inputs and places the pieces (``rushes.stages.cut``).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

import numpy as np
from scipy.ndimage import maximum_filter1d, median_filter

from .media import NOTHING_DBFS
from .thumbs.context import appeal, frame_stats

STEP = 0.25  # seconds per score step
WEIGHTS = {"picture": 0.45, "loudness": 0.25, "onsets": 0.15, "speech": 0.15, "view": 0.2}
ONSET_BACK_S = 1.0  # an onset is the rise of the level over the mean of this much before it
SPREAD_SLACK = 0.1  # a shot away from the others is taken while its mean score is at most this under the best
SENTENCE_GROW = 3.0  # a shot grows to hold a whole sentence up to this many times cut.shot_max_s

PULL_COST = 0.25  # off the mean score right beside a chosen shot, down to nothing an even spacing away
PULL_FROM, PULL_FULL = 5.0, 20.0  # take over edit length: no pull up to the first, all of it from the second

LOOK_SIZE = (128, 72)  # the small frames ``look`` reads, one per step
VIEW_GRID = (8, 6)  # a view's signature: the mean colour of this many blocks
SAME_VIEW = (0.06, 0.12)  # RMS of two signatures (0..1): one view up to the first, unrelated from the second on
SAME_LAYOUT = (0.95, 0.8)  # correlation of two signatures: one view in another light from the first, unrelated at the second
FLAT_VIEW = 0.03  # a signature that varies less than this has no layout to compare
REPEAT_COST = 0.45  # off the mean score of a shot, per shot of the very same view already in the edit; three times when
# the two would follow each other (one camera cutting to itself is a jump)
BARE_SHARE = 0.3  # less picture detail than this share of the take's median is a bare picture
BARE_COST = 2.0  # off the score of a bare step: chosen only when nothing else is left
SPOILED_COST = 1.0  # off the score of a wholly spoiled step
SPOILED_NEAR_S = 1.0  # s: and of the steps this near it, since a hand over the lens for a moment spoils a shot
BLOWN = (0.2, 0.6)  # share of the picture that is burnt out: spoiled from the first, wholly at the second
BLACK = (0.9, 0.99)  # share that is black
SOFT = (0.25, 0.08)  # sharp detail against the take's median: out of focus or smeared from the first, wholly at the second
COVER_GRID = (16, 9)  # blocks the picture's fine detail is read in, to find something held in front of it
COVERED = (0.15, 0.35)  # share of the blocks that lose the detail they have both before and after
COVER_S = 10.0  # s: before and after are the usual detail of this long on either side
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
    look: dict[str, np.ndarray] | None = None,
) -> dict[str, np.ndarray]:
    """The raw per-step signals (picture, loudness, onsets, speech, view); a missing input gives no entry. ``look``: the
    result of the function of that name."""
    n = max(1, math.ceil(duration / STEP - 1e-9))
    centres = (np.arange(n) + 0.5) * STEP
    out: dict[str, np.ndarray] = {}
    if activity:
        ts = np.array([float(a["t"]) for a in activity])
        vs = np.array([float(a["value"]) for a in activity])
        idx = np.clip(np.searchsorted(ts, centres, side="right") - 1, 0, len(ts) - 1)
        out["picture"] = vs[idx]
    if envelope is not None and len(envelope) and np.max(envelope) > NOTHING_DBFS:  # hiss never ranks shots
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
    if look is not None and len(look["appeal"]):
        out["view"] = look["appeal"][np.minimum(np.arange(n), len(look["appeal"]) - 1)]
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


def _ramp(x: np.ndarray, start: float, full: float) -> np.ndarray:
    """0 up to ``start``, 1 from ``full`` on (either may be the larger)."""
    return np.clip((x - start) / (full - start), 0.0, 1.0)


def _look_at(frames: np.ndarray) -> dict[str, np.ndarray]:
    """The measures of ``look`` that need one frame at a time, for a run of frames."""
    x = np.asarray(frames, dtype=np.float32) / 255.0
    n, h, w, _ = x.shape
    small = x[:, : h // 2 * 2, : w // 2 * 2].reshape(n, h // 2, 2, w // 2, 2, 3).mean(axis=(2, 4))
    gw, gh = VIEW_GRID
    ys, xs = np.linspace(0, h // 2, gh + 1).astype(int), np.linspace(0, w // 2, gw + 1).astype(int)
    view = np.stack(
        [small[:, ys[j] : ys[j + 1], xs[i] : xs[i + 1]].mean(axis=(1, 2)) for j in range(gh) for i in range(gw)], axis=1
    ).reshape(n, -1)
    weights = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
    full, luma = x @ weights, small @ weights
    detail = np.abs(np.diff(luma, axis=1)).mean(axis=(1, 2)) + np.abs(np.diff(luma, axis=2)).mean(axis=(1, 2))
    stats = [frame_stats(f) for f in np.asarray(frames)]
    fine = np.zeros((n, h, w), dtype=np.float32)
    fine[:, 1:-1, 1:-1] = np.abs(
        4 * full[:, 1:-1, 1:-1] - full[:, :-2, 1:-1] - full[:, 2:, 1:-1] - full[:, 1:-1, :-2] - full[:, 1:-1, 2:]
    )
    cw, ch = COVER_GRID
    rows, cols = np.linspace(0, h, ch + 1).astype(int)[:-1], np.linspace(0, w, cw + 1).astype(int)[:-1]
    blocks = np.add.reduceat(np.add.reduceat(fine, rows, axis=1), cols, axis=2).reshape(n, -1)
    return {
        "small": np.round(small * 255).astype(np.uint8).reshape(n, -1),
        "view": view,
        "detail": detail,
        "blocks": blocks,
        "sharp": np.array([s["detail"] for s in stats]),
        "appeal": np.array([appeal(s) for s in stats]),
        "blown": (full > 0.94).mean(axis=(1, 2)),
        "black": (full < 0.04).mean(axis=(1, 2)),
    }


def covered(blocks: np.ndarray) -> np.ndarray:
    """Per step, how much of the picture (0..1) has lost the fine detail it has both before and after: a hand, a cloth or
    a strap close to the lens. A view that simply holds less (a sky, a new shot) has less on one side of it too."""
    k = max(1, round(COVER_S / STEP / 2))
    usual = median_filter(blocks, size=(2 * k + 1, 1), mode="nearest")
    n = len(blocks)
    at = np.arange(n)
    around = np.minimum(usual[np.maximum(0, at - k - 1)], usual[np.minimum(n - 1, at + k + 1)])
    return ((around > 0.35 * float(np.median(blocks))) & (blocks < 0.3 * around)).mean(axis=1)


def look(frames: np.ndarray | Iterable[np.ndarray]) -> dict[str, np.ndarray]:
    """What the engine needs to know about the picture, from one small RGB frame per step (``n x h x w x 3``, 0..255, or
    runs of them one after another, so an hour is never held in full): ``view`` (each step's signature), ``detail`` (mean
    luma gradient), ``appeal`` (how much there is to look at), ``spoiled`` (0..1: blown out, black, out of focus, covered) and
    ``fade`` (the step is inside a dissolve)."""
    runs = [frames[i : i + 256] for i in range(0, len(frames), 256)] if isinstance(frames, np.ndarray) else frames
    parts = [_look_at(r) for r in runs if len(r)]
    if not parts:
        return {k: np.zeros(0) for k in ("view", "detail", "appeal", "spoiled", "fade")}
    got = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    small, detail, hidden = got.pop("small"), got["detail"], covered(got["blocks"])
    n = len(small)
    usual = float(np.median(got["sharp"]))
    soft = _ramp(got["sharp"] / usual, *SOFT) if usual > 0 else np.zeros(n)
    spoiled = np.maximum.reduce([_ramp(got["blown"], *BLOWN), _ramp(got["black"], *BLACK), soft, _ramp(hidden, *COVERED)])
    spoiled = maximum_filter1d(spoiled, 2 * round(SPOILED_NEAR_S / STEP) + 1, mode="nearest")
    fade = np.zeros(n, dtype=bool)
    for span in FADE_SPANS_S:
        k = max(1, round(span / STEP))
        if n <= 2 * k:
            continue
        change, off = np.empty(n - 2 * k), np.empty(n - 2 * k)
        for i in range(0, n - 2 * k, 1024):
            j = min(n - 2 * k, i + 1024)
            a, mid, b = (small[i + s : j + s].astype(np.float32) / 255 for s in (0, k, 2 * k))
            change[i:j] = np.sqrt(((b - a) ** 2).mean(axis=1))
            off[i:j] = np.sqrt(((mid - (a + b) / 2) ** 2).mean(axis=1))
        for i in np.flatnonzero((change >= FADE_CHANGE) & (off <= FADE_MIX * change)):
            fade[i + 1 : i + 2 * k] = True  # the steps strictly between the two clean pictures
    if fade.mean() > FADE_MAX_SHARE:
        fade[:] = False
    return {"view": got["view"], "detail": detail, "appeal": got["appeal"] * (1 - spoiled), "spoiled": spoiled, "fade": fade}


def pull(duration: float, target_s: float) -> float:
    """How much the edit is pulled over the whole recording (0..1), by how much longer the take is than the edit."""
    return float(np.clip(np.log(duration / target_s / PULL_FROM) / np.log(PULL_FULL / PULL_FROM), 0.0, 1.0))


def even_spacing(duration: float, target_s: float, shot_s: tuple[float, float]) -> float:
    """Seconds between the shots of an edit that is spread evenly over the take."""
    return duration / max(2.0, target_s / (sum(shot_s) / 2))


def _per_step(x: np.ndarray, n: int) -> np.ndarray:
    """``x`` for ``n`` score steps (the last steps may have no frame of their own)."""
    return x[np.minimum(np.arange(n), len(x) - 1)]


def worth_showing(score: np.ndarray, picture: dict[str, np.ndarray] | None) -> np.ndarray:
    """The score less what a bare or a spoiled picture costs."""
    worth = np.asarray(score, dtype=float)
    if picture is None or not len(picture["view"]):
        return worth
    detail, spoiled = _per_step(picture["detail"], len(worth)), _per_step(picture["spoiled"], len(worth))
    return worth - BARE_COST * (detail < BARE_SHARE * float(np.median(detail))) - SPOILED_COST * spoiled


class Views:
    """The signatures of a take, to tell where the same view comes back."""

    def __init__(self, picture: dict[str, np.ndarray], n: int):
        self.n, self.view = n, _per_step(picture["view"], n)
        shape = self.view.reshape(n, -1, 3)
        shape = shape - shape.mean(axis=(1, 2), keepdims=True)
        size = np.sqrt((shape**2).mean(axis=(1, 2)))
        self.shape = shape.reshape(n, -1) / (np.maximum(size, FLAT_VIEW)[:, None] * math.sqrt(self.view.shape[1]))

    def like(self, a: float, b: float) -> np.ndarray:
        """Per step, how much its view is one that ``a``..``b`` shows (0..1). A shot may show more than one view (a
        moment the user named): the nearest counts."""
        like, i0 = np.zeros(self.n), min(self.n - 1, int(a / STEP))
        for k in range(i0, min(self.n, max(i0 + 1, math.ceil(b / STEP))), round(1 / STEP)):
            apart = np.sqrt(((self.view - self.view[k]) ** 2).mean(axis=1))
            like = np.maximum(like, _ramp(apart, SAME_VIEW[1], SAME_VIEW[0]))
            like = np.maximum(like, _ramp(self.shape @ self.shape[k], SAME_LAYOUT[1], SAME_LAYOUT[0]))
        return like


SAYS = {
    "picture": "a lot of movement",
    "loudness": "loud sound",
    "onsets": "a sudden sound",
    "speech": "someone speaks",
    "view": "a clear, colourful view",
}
STANDS_OUT = 0.7  # a signal is a reason for a shot from this mean rank on (0.5 is the usual moment of the take)


def reasons(
    pieces: Sequence[dict],
    sig: dict[str, np.ndarray],
    *,
    duration: float,
    target_s: float,
    shot_s: tuple[float, float],
    include: Sequence[Sequence[float]] = (),
    picture: dict[str, np.ndarray] | None = None,
) -> list[str]:
    """Why each piece (``src0``, ``src1``) of the finished edit is in it, in plain words. Read from the piece as it is
    played, so it stays true after the edges were moved (to a beat, off a damaged picture)."""
    if duration <= target_s + shot_s[0]:
        return ["the recording is not longer than the edit, so all of it is kept"] * len(pieces)
    ranks = {k: r for k in WEIGHTS if k in sig and (r := _rank(sig[k])) is not None}
    n = max((len(v) for v in sig.values()), default=1)
    seen = Views(picture, n) if picture is not None and len(picture["view"]) else None
    far = even_spacing(duration, target_s, shot_s) / 2 if pull(duration, target_s) else math.inf
    out = []
    for k, p in enumerate(pieces):
        a, b = float(p["src0"]), float(p["src1"])
        at = slice(min(n - 1, int(a / STEP)), max(int(a / STEP) + 1, math.ceil(b / STEP)))
        others = [(j, float(o["src0"]), float(o["src1"])) for j, o in enumerate(pieces) if j != k]
        why = ["asked for by name"] if any(x < b and a < y for x, y in include) else []
        level = {s: float(np.mean(r[at])) if s != "speech" else float(np.max(sig[s][at])) for s, r in ranks.items()}
        why += [SAYS[s] for s in sorted(level, key=lambda s: -WEIGHTS[s] * level[s]) if level[s] >= STANDS_OUT]
        if others and min(max(x - b, a - y) for _, x, y in others) >= far:
            why.append("shows a part of the recording no other shot is near")
        if not why:
            mean = sum(WEIGHTS[s] * v for s, v in level.items()) / max(1e-9, sum(WEIGHTS[s] for s in level))
            why.append(
                "picture and sound together above the usual" if mean >= 0.5 else "the best of what was left to fill the length"
            )
        if seen is not None:
            like = seen.like(a, b)
            again = [
                j for j, x, y in others if j < k and np.mean(like[int(x / STEP) : max(int(x / STEP) + 1, int(y / STEP))]) >= 0.5
            ]
            if again:
                why.append(f"much the same view as shot {again[0] + 1}")
            if picture is not None and float(np.mean(_per_step(picture["spoiled"], n)[at])) >= 0.5:
                why.append("part of the picture is burnt out, dark, soft or covered")
        out.append("; ".join(why))
    return out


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


def split_at_joins(
    pieces: Sequence[dict], joins: Sequence[float], fps: float, keep: Sequence[tuple[float, float]] = ()
) -> list[dict]:
    """``pieces`` with every one that runs over a join of two recordings cut there. A sliver under ``SHORT_SHOT_S``
    beside a longer part goes unless it contains speech or footage to keep."""
    out: list[dict] = []
    marks = [round(float(j) * fps) / fps for j in joins]
    for p in pieces:
        a, b = float(p["src0"]), float(p["src1"])
        edges = [a, *(m for m in sorted(marks) if a + 0.5 / fps < m < b - 0.5 / fps), b]
        parts = list(zip(edges, edges[1:]))
        longest = max(y - x for x, y in parts)
        out += [
            dict(p, src0=x, src1=y)
            for x, y in parts
            if y - x >= SHORT_SHOT_S or y - x == longest or any(a < y and x < b for a, b in keep)
        ]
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
    seen = Views(picture, n) if picture is not None and len(picture["view"]) else None
    worth = worth_showing(score, picture)
    faded = _per_step(picture["fade"], n) if picture is not None and seen is not None else np.zeros(n, dtype=bool)
    spoiled = _per_step(picture["spoiled"], n) if picture is not None and seen is not None else np.zeros(n)
    clear = spoiled < 0.5
    likeness: list[np.ndarray] = []  # per shot in ``picks``: how much each step's view is the one it shows (0..1)

    def shown(a: float, b: float) -> np.ndarray:
        return seen.like(a, b) if seen is not None else np.zeros(n)

    def repeats() -> np.ndarray:
        """How much of each step's view the edit shows already, and shows right before or after it."""
        out = np.sum(likeness, axis=0) if likeness else np.zeros(n)
        order = sorted(range(len(picks)), key=lambda k: picks[k][0])
        for k, at in enumerate(order):
            before = int(picks[order[k - 1]][1] / STEP) if k else 0
            after = int(picks[order[k + 1]][0] / STEP) if k + 1 < len(order) else n
            out[before:after] += 2 * likeness[at][before:after]
        if clear.any():  # a spoiled picture is no new view: it counts as seen as often as the usual clear one
            out = np.maximum(out, spoiled * float(np.median(out[clear])))
        return out

    likeness += [shown(a, b) for a, b, _ in picks]
    pulled = PULL_COST * pull(duration, target_s)
    even = even_spacing(duration, target_s, (least, shot_max_s))

    def crowded() -> np.ndarray:
        """How near each step is to a chosen shot (1 beside it, 0 an even spacing away)."""
        out = np.zeros(n)
        for a, b, _ in picks if pulled else ():
            out = np.maximum(out, 1 - np.maximum(0.0, np.maximum(a - centres, centres - b)) / even)
        return out

    def best_window(gap: float, want: int) -> tuple[int, int, float] | None:
        closed = barred | faded | shut
        for a, b, _ in picks:
            closed[max(0, int(math.floor((a - gap) / STEP + 1e-9))) : min(n, int(math.ceil((b + gap) / STEP - 1e-9)))] = True
        csum = np.concatenate([[0.0], np.cumsum(worth - REPEAT_COST * repeats() - pulled * crowded())])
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
