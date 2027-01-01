"""Picture holds: kept speech that runs on over another shot in the source (#400).

A source can cut away while the presenter is still talking: a stylised glitch transition into a title card, or a card
that starts a frame or two before the last word's voice has died away. The cut keeps the words, so the piece's source
range crosses a hard picture cut (``analysis.json`` ``scenes``) into a shot that is not the presenter's. Without
a hold every per-piece stage (matte, skin, bokeh) would work on that foreign picture, and the master would show it.

`foreign_spans` splits a piece's source range at the scene cuts inside it and marks a stretch **foreign** when

- it is a transition: a whole analysed second inside it changes as much as a hard cut on every sample
  (``activity`` at or above `TRANSITION_ACTIVITY`, the analyze stage's ``SCENE_MIN``), or
- the presenter is gone: fewer than half of its face-track samples in the piece hold a face, or no sample of the whole
  shot does (`SURE_SAMPLES` at least; a sample so close before the cut that it may show the next shot does not count),

while another stretch of the same piece shows the presenter (a piece with no presenter anywhere, such as a screen recording,
never holds, nor does one of more than `SCREEN_S` with less than `OWN_S` of the presenter before or after it; two angles of the
presenter are both "own" shots and never hold).

At each end of the piece, `_edge_cuts` also checks individual pictures for a hard cut and a short still card.
The cut stage stores each foreign stretch as a hold (``edl.json`` piece ``hold``: ``[k0, k1]`` frame offsets inside the
piece) and logs it in ``work/decisions.json``. Every picture reader (render window path, fast path, Shorts) shows the
last frame before the stretch in its place (the first frame after it when the stretch opens the piece), so the
voice carries on over a still of the presenter and no frame of the other shot reaches the picture. The matte and bokeh
stages work on the same still (`donors`, #992): the other shot reaches neither the cut-out nor the blur. B-roll placed over
the span still covers it as before. qa ``scene_cut_in_piece`` fails a piece that crosses into a foreign stretch
without a hold.

Damaged source frames (``rushes.damage``, #696) inside a piece are held the same way, with a presenter or without.
The cut keeps longer damage out of the pieces, so these are normally a few frames. A separate camera file has damage of its
own: those stretches are the piece's ``cam_hold`` (`hold_camera`, #705), and whatever shows the camera (the corner picture,
the cards, the full-frame beats, a Short) shows the last good camera frame there, while the main picture runs on.
"""

from __future__ import annotations

import math
import subprocess
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TypeVar

import numpy as np

from .compute import thread_count
from .damage import piece_offsets
from .media import source_frame
from .picture_cache import PictureCache
from .scene_cuts import cut_samples, frame_diffs, grey_filter, grey_frames
from .util import log

T = TypeVar("T")
Pictures = Callable[[int, int], np.ndarray]  # the grey pictures of frames [start, end)

TRANSITION_ACTIVITY = 0.08  # mean luma change per sample over a whole second: a hard cut on every sample (SCENE_MIN)
FACE_SHARE = 0.5  # a stretch shows the presenter when at least this share of its face samples has a face
# a presenter seen for less than this (one to three frames) is a sliver of a neighbouring shot, not the piece's own shot
OWN_S = 0.05
EARLY_S = 0.1  # a face sample shows a frame up to this much later: so close before a cut it may be the next shot's
SURE_SAMPLES = 3  # samples without a face, and none with one, that make a shot foreign whatever the vote says
VOTE_EDGE_S = 0.02  # the vote leaves a scene cut this close to a piece edge out
SCREEN_S = 1.0  # a longer stretch without the presenter, after a sliver of them, is a piece of the screen, not a slip
SCENE_S = 6e-4  # how far a stored time can be off: analysis.json rounds to 0.1 ms, some recordings to whole milliseconds
EDGE_READERS = 8  # short decodes at once around the edges, each with one thread
EDGE_S = 0.001  # a scene cut this close to a piece edge is the edge itself; `piece_holds` says whether a frame shows it


def interior_cuts(src0: float, src1: float, scenes: Iterable[float]) -> list[float]:
    """Scene starts strictly inside ``[src0, src1)`` (not on its edges)."""
    return sorted(float(s) for s in scenes if src0 + EDGE_S < float(s) < src1 - EDGE_S)


def foreign_spans(
    src0: float,
    src1: float,
    scenes: Iterable[float],
    faces: Sequence[dict],
    activity: Sequence[dict] = (),
    shown: tuple[float, float] | None = None,
    cards: Sequence[tuple[float, float]] = (),
    sampled: Sequence[float] | None = None,
) -> list[tuple[float, float, str]]:
    """``(a, b, reason)`` source stretches of ``[src0, src1)`` that show another shot; empty without a face track.
    ``shown``: the wider stretch the piece's frames are read from (`shown_span`).

    The samples inside the piece vote (`_voted`). To that come the shots that surely have no face (`_sure`), which the vote
    misses where a sample just before a cut shows the next shot already, or where the piece has a single frame of a shot."""
    scenes = sorted(float(s) for s in scenes)
    if not faces:
        return []
    # A cut between samples cannot give a neighbouring sample a vote in the unseen shot.
    voted = _voted(src0, src1, scenes if sampled is None else sampled, faces, activity)
    lo, hi = (src0, src1) if shown is None else (min(src0, shown[0]), max(src1, shown[1]))
    bounds = [lo, *interior_cuts(lo, hi, scenes), hi]
    spans: list[tuple[float, float, str]] = []
    own = 0.0  # seconds of the piece that show a shot with the presenter
    for a, b in zip(bounds, bounds[1:]):
        a0, b1 = max(a, src0), min(b, src1)
        why = next((w for x, y, w in voted if min(y, b1) - max(x, a0) > 0.5 * (b1 - a0) > 0), None)
        sure = _sure(a, b, scenes, faces)
        if why is None and not any(sure) and (len(sure) >= SURE_SAMPLES or any(x <= a and b <= y for x, y in cards)):
            spans.append((a, b, "no presenter"))
        elif why is None and (voted or any(sure)):  # the vote found the presenter there, or a sure sample does
            own += max(0.0, b1 - a0)
    if own < OWN_S:  # nothing of the presenter to hold
        long = len(bounds) == 3 and sum(b - a for a, b, _w in voted) > SCREEN_S
        return [] if long and own > 0 else _reaching(voted, src0, src1, lo, hi, scenes)
    return sorted([*_reaching(voted, src0, src1, lo, hi, scenes), *spans])


def _sure(a: float, b: float, scenes: Sequence[float], faces: Sequence[dict]) -> list[bool]:
    """Face or not, for each sample that surely lies in the shot around ``[a, b)``, inside the piece or not."""
    since = max((s for s in scenes if s <= a + EDGE_S), default=-math.inf)
    until = min((s for s in scenes if s >= b - EDGE_S), default=math.inf)
    return [bool(s.get("box")) for s in faces if since <= float(s["t"]) <= until - EARLY_S]


def _reaching(
    voted: list[tuple[float, float, str]], src0: float, src1: float, lo: float, hi: float, scenes: Sequence[float]
) -> list[tuple[float, float, str]]:
    """A voted stretch at the edge of the piece, as far as the frames are read, if the shot goes on there."""
    first = max((s for s in scenes if lo < s < src0), default=lo)
    last = min((s for s in scenes if src1 < s < hi), default=hi)
    return [(first if a == src0 else a, last if b == src1 else b, why) for a, b, why in voted]


def _voted(
    src0: float, src1: float, scenes: Sequence[float], faces: Sequence[dict], activity: Sequence[dict]
) -> list[tuple[float, float, str]]:
    """The foreign stretches by the samples inside the piece; none when no stretch shows the presenter."""
    cuts = [s for s in scenes if src0 + VOTE_EDGE_S < s < src1 - VOTE_EDGE_S]
    if not cuts:
        return []
    bounds = [src0, *cuts, src1]
    kinds: list[str | None] = []
    for a, b in zip(bounds, bounds[1:]):
        busy = [float(x["value"]) for x in activity if a <= float(x["t"]) and float(x["t"]) + 1.0 <= b]
        if busy and min(busy) >= TRANSITION_ACTIVITY:  # one busy second is just the cut itself
            kinds.append("transition")
            continue
        inside = [s for s in faces if a <= float(s["t"]) < b]
        if not inside:  # shorter than a sample: the last sample before the cut that ends it (or the first after
            # the cut that starts it, for the piece's last stretch) decides; a sample across the cut shows the other shot
            before = [s for s in faces if float(s["t"]) < b]
            after = [s for s in faces if float(s["t"]) >= a]
            if b < src1 and before:
                inside = [max(before, key=lambda s: float(s["t"]))]
            elif after:
                inside = [min(after, key=lambda s: float(s["t"]))]
            else:
                inside = [min(faces, key=lambda s: abs(float(s["t"]) - (a + b) / 2))]
        share = sum(1 for s in inside if s.get("box")) / len(inside)
        kinds.append(None if share >= FACE_SHARE else "no presenter")
    if all(k is not None for k in kinds):
        return []  # nothing of the presenter to hold
    return [(a, b, k) for (a, b), k in zip(zip(bounds, bounds[1:]), kinds) if k is not None]


def shown_span(src0: float, frames: int, fps: float, offset: float = 0.0) -> tuple[float, float]:
    """The source stretch the ``frames`` frames of a piece are read from: the render starts at the frame nearest to the
    piece's start, and the decoder shows a picture from the output frame nearest to its time. So a cut less than half a
    frame outside the piece can still be seen in it. A little wider than that: `piece_holds` counts the frames."""
    first, more = source_frame(src0, offset, fps), EDGE_S + SCENE_S
    return (first - 0.5) / fps - offset - more, (first + frames - 0.5) / fps - offset + more


def piece_holds(
    src0: float, frames: int, fps: float, spans: Iterable[tuple[float, float, str]], offset: float = 0.0
) -> list[list[int]]:
    """Foreign source stretches -> merged ``[k0, k1)`` frame offsets inside a piece of ``frames`` frames, counted as the
    render reads them: from the rush frame nearest to the piece's start (``offset``: rush time minus Take time).

    The decoder's rate filter rounds a half up (`rushes.damage.near`; a 60 fps recording has one at every other frame of a
    30 fps edit). Stored times are rounded, so a half within that error counts as inside the stretch."""

    def at(t: float, slack: float) -> int:
        return math.floor((t + offset + slack) * fps + 0.5) - first

    first = source_frame(src0, offset, fps)
    spans = list(spans)
    hold: list[list[int]] = []
    for slack in (SCENE_S, 0.0):  # the error alone never takes the piece's only own frame, or there is no still to hold
        out: list[list[int]] = []
        for a, b, _why in spans:
            k0 = 0 if a <= src0 else min(frames, max(0, at(a, -slack)))
            k1 = min(frames, max(0, at(b, slack)))
            if k1 > k0:
                out.append([k0, k1])
        hold = _merged(out, frames)
        if hold or not out:
            break
    return hold


def _merged(runs: Iterable[Sequence[int]], frames: int) -> list[list[int]]:
    out: list[list[int]] = []
    for k0, k1 in sorted(runs):
        if out and k0 <= out[-1][1]:
            out[-1][1] = max(out[-1][1], k1)
        else:
            out.append([k0, k1])
    if out and out[0][0] == 0 and out[0][1] >= frames:
        return []  # the whole piece: nothing of its own to hold
    return out


def split(start: int, frames: int, hold: Sequence[Sequence[int]]) -> list[tuple[int, int, int, bool]]:
    """``(offset, first frame, frames, held)`` runs of a piece read from frame ``start``: its own frames as they are,
    each held stretch as one frame repeated (the last frame before it, or the first after it when it opens the piece)."""
    out: list[tuple[int, int, int, bool]] = []
    k = 0
    for k0, k1 in sorted((int(a), int(b)) for a, b in hold):
        k0, k1 = max(k, k0), min(frames, k1)
        if k1 <= k0:
            continue
        if k0 > k:
            out.append((k, start + k, k0 - k, False))
        still = k0 - 1 if k0 > 0 else k1
        out.append((k0, start + still, k1 - k0, True))
        k = k1
    if k < frames:
        out.append((k, start + k, frames - k, False))
    return out


def donors(frames: int, hold: Sequence[Sequence[int]]) -> list[int]:
    """For each frame of a piece, the frame of the piece the picture shows there (`split`): itself, or the still of the
    held stretch it lies in. What is computed from the picture (the cut-out, depth, blur) must come from that frame."""
    return [a if held else a + j for _k, a, n, held in split(0, frames, hold) for j in range(n)]


def shown(items: Iterable[T], order: Sequence[int]) -> Iterator[T]:
    """``items[k]`` for each ``k`` of ``order`` (never falling, as `donors` gives it), reading each item once."""
    source = iter(items)
    at = -1
    last: list[T] = []
    try:
        for k in order:
            while at < k:
                try:
                    last = [next(source)]
                except StopIteration:
                    return
                at += 1
            yield last[0]
    finally:
        close = getattr(source, "close", None)
        if callable(close):
            close()


def mark_holds(
    pieces: list[dict],
    fps: float,
    scenes: Iterable[float],
    faces: Sequence[dict],
    activity: Sequence[dict] = (),
    damaged: Sequence[tuple[int, int]] = (),
    offset: float = 0.0,
    rush: Path | None = None,
    work: Path | None = None,
) -> list[dict]:
    """Set ``hold`` on each placed EDL piece (``f0``/``f1`` at ``fps``) that crosses into a foreign stretch, and return
    one decision per held piece (for ``work/decisions.json``): its index, source stretches, frames and reasons.

    A piece kept for a loud moment (``loud``) has no speech to hold a picture under: every shot in it is the moment's.
    ``damaged``: frame ranges of the rush at ``fps`` that no picture may show; ``offset``: rush time minus Take time."""
    scenes = sorted(float(s) for s in scenes)
    decisions: list[dict] = []
    near = _edge_pictures(rush, pieces, fps, offset, faces, work)
    for i, p in enumerate(pieces):
        p.pop("hold", None)
        over = p.pop("over", None)  # the end of a word over a scene cut (``rushes.word_over_scene``): always held
        frames = int(p["f1"]) - int(p["f0"])
        _, spans = _foreign(p, frames, fps, scenes, faces, activity, offset, near)
        if over:
            spans += [(float(over[0]), float(over[1]), "the next shot, while a word ends")]
        bad = _damaged_offsets(p, fps, damaged, offset)
        hold = _merged([*piece_holds(float(p["src0"]), frames, fps, spans, offset), *bad], frames)
        if not hold:
            continue
        spans += [(float(p["src0"]) + k0 / fps, float(p["src0"]) + k1 / fps, "damaged frames") for k0, k1 in bad]
        p["hold"] = hold
        decisions.append(
            {
                "piece": i,
                "spans": [[round(a, 4), round(b, 4)] for a, b, _ in spans],
                "reasons": sorted({why for _a, _b, why in spans}),
                "hold": hold,
                "frames": sum(b - a for a, b in hold),
            }
        )
    return decisions


def _looks_at_edges(p: dict, faces: Sequence[dict]) -> bool:
    return not p.get("loud") and p.get("rush", "main") == "main" and any(s.get("box") for s in faces)


def _edge_pictures(
    rush: Path | None, pieces: Sequence[dict], fps: float, offset: float, faces: Sequence[dict], work: Path | None = None
) -> Pictures | None:
    """Read the pictures around every edge at once: each needs its own short decode, and one after another they took most
    of the cut stage. An edge that cannot be read raises where its piece is judged."""
    if rush is None:
        return None
    reach = int(fps / 2)
    asked = {}
    for p in pieces:
        if _looks_at_edges(p, faces):
            first = source_frame(float(p["src0"]), offset, fps)
            for edge in (first, first + int(p["f1"]) - int(p["f0"])):
                asked[max(0, edge - reach), edge + reach] = None
    if not asked:
        return None
    cache = PictureCache(work, rush)
    cached, missing = {}, {}
    for start, end in asked:
        key = cache.key("edge", start, end, fps, grey_filter(start, end, fps))
        raw = cache.read(key, (end - start) * 90 * 160)
        if raw and len(raw) % (90 * 160) == 0:
            cached[start, end] = np.frombuffer(raw, np.uint8).reshape(-1, 90, 160)
        else:
            missing[start, end] = key
    if not missing:
        return lambda start, end: cached[start, end]
    with ThreadPoolExecutor(min(EDGE_READERS, len(missing), thread_count()), thread_name_prefix="rushes-edges") as pool:
        found = {at: pool.submit(grey_frames, rush, *at, fps) for at in missing}
    cache.save((missing[at], f.result().tobytes()) for at, f in found.items() if f.exception() is None)
    return lambda start, end: cached[start, end] if (start, end) in cached else found[start, end].result()


def _edge_cuts(
    read: Pictures, first: int, end: int, fps: float, offset: float, faces: Sequence[dict]
) -> tuple[list[float], list[tuple[float, float]]]:
    """Look half a second either side of each edge on the render grid. Also note still cards too short to sample."""
    reach = int(fps / 2)
    cuts, cards = [], []
    for edge in (first, end):
        start = max(0, edge - reach)
        pictures = read(start, edge + reach)
        diffs = frame_diffs(pictures)
        changes = cut_samples(diffs)
        if not changes:
            continue
        cuts.extend((start + k) / fps - offset for k in changes)
        bounds = [0, *changes, len(pictures)]
        for a, b in zip(bounds, bounds[1:]):
            if b - a < 2 or np.max(diffs[a + 1 : b]) > 0.02:
                continue
            left, right = (start + a) / fps - offset, (start + b) / fps - offset
            sure = _sure(left, right, (left, right), faces)
            # Two empty samples and a still picture agree. A shorter card needs a flat field behind the lettering.
            grey = pictures[a]
            if not any(sure) and (len(sure) >= 2 or np.mean(np.abs(grey - np.median(grey)) < 6) >= 0.6):
                cards.append((left - 1 / fps, right + 1 / fps))
    return cuts, cards


def _foreign(
    p: dict,
    frames: int,
    fps: float,
    scenes: list[float],
    faces: Sequence[dict],
    activity: Sequence[dict],
    offset: float,
    read: Pictures | None,
) -> tuple[list[float], list[tuple[float, float, str]]]:
    """Use the same frame boundaries in the edit and its final check."""
    if not _looks_at_edges(p, faces):
        return scenes, []
    src0, src1 = float(p["src0"]), float(p["src1"])
    sampled = scenes
    exact, cards = [], []
    if read is not None:
        first = source_frame(src0, offset, fps)
        try:
            exact, cards = _edge_cuts(read, first, first + frames, fps, offset, faces)
        except (OSError, subprocess.CalledProcessError):
            log("The picture near the cut could not be read, so the existing shot times were kept.")
        else:
            sampled = [next((t for t in exact if abs(t - s) <= 0.5 / fps + SCENE_S), s) for s in scenes]
            scenes = sorted(set(exact).union(sampled))
    shown = shown_span(src0, frames, fps, offset)
    spans = foreign_spans(src0, src1, scenes, faces, activity, shown, cards, sampled)
    if not spans and interior_cuts(src0, src1, exact):
        bounds = [src0, *interior_cuts(src0, src1, scenes), src1]
        if any(not any(_sure(a, b, scenes, faces)) for a, b in zip(bounds, bounds[1:])):
            log("It was unclear which shot showed the speaker, so the pictures were left unchanged.")
    return scenes, spans


def _damaged_offsets(p: dict, fps: float, damaged: Sequence[tuple[int, int]], offset: float) -> list[list[int]]:
    first = source_frame(p["src0"], offset, fps)
    return piece_offsets(damaged, first, int(p["f1"]) - int(p["f0"]))


def hold_camera(pieces: list[dict], fps: float, damaged: Sequence[tuple[int, int]], offset: float = 0.0) -> list[dict]:
    """Set ``cam_hold`` on each placed EDL piece in which the separate camera file has damaged frames, and return one
    decision per piece, as `mark_holds`. ``damaged``, ``offset``: of the camera file."""
    decisions = []
    for i, p in enumerate(pieces):
        p.pop("cam_hold", None)
        hold = _merged(_damaged_offsets(p, fps, damaged, offset), int(p["f1"]) - int(p["f0"]))
        if not hold:
            continue
        p["cam_hold"] = hold
        spans = [[round(float(p["src0"]) + k / fps, 4) for k in run] for run in hold]
        decisions.append(
            {"piece": i, "spans": spans, "reasons": ["damaged frames"], "hold": hold, "frames": sum(b - a for a, b in hold)}
        )
    return decisions


def held_sources(src: dict, hold: Sequence[Sequence[int]], at: int, frames: int) -> list[dict]:
    """``src`` (``f0``, ``frames``, and ``alpha_f0`` with a cut-out), which reads a piece of ``frames`` frames from its
    frame ``at`` on, as one source per run: its own frames, and each stretch of ``hold`` as a still (``hold``). The still
    comes from the frames ``src`` reads, where the cut-out has a matching one, unless none of them is good."""
    n = int(src["frames"])
    inside = _clipped(hold, at, n)
    if not inside:
        return [src]
    if inside == [[0, n]]:
        first = next(a for k, a, m, _held in split(0, frames, hold) if k <= at < k + m)
        return [{**src, "f0": int(src["f0"]) + first - at, "hold": True}]
    out = []
    for _k, a, m, held in split(0, n, inside):
        run = {**src, "f0": int(src["f0"]) + a, "frames": m} | ({"hold": True} if held else {})
        if "alpha_f0" in src:
            run["alpha_f0"] = int(src["alpha_f0"]) + a
        if out:
            run.pop("dissolve", None)  # only the first run joins the source before it
        out.append(run)
    return out


def _clipped(hold: Sequence[Sequence[int]], at: int, n: int) -> list[list[int]]:
    parts = ([max(0, int(a) - at), min(n, int(b) - at)] for a, b in hold)
    return [[a, b] for a, b in parts if b > a]


def unheld_crossings(
    pieces: list[dict],
    fps: float,
    scenes: Iterable[float],
    faces: Sequence[dict],
    activity: Sequence[dict] = (),
    damaged: Sequence[tuple[int, int]] = (),
    offset: float = 0.0,
    key: str = "hold",
    visible: Sequence[tuple[int, int]] | None = None,
    rush: Path | None = None,
    work: Path | None = None,
) -> list[dict]:
    """QA: pieces whose source range crosses a scene cut into a foreign stretch, or holds damaged frames, that no hold
    covers. ``key``: where the pieces keep the holds of this file (``cam_hold`` for a separate camera).
    Limit the check to the output frame ranges in ``visible`` when given."""
    scenes = sorted(float(s) for s in scenes)
    out: list[dict] = []
    near = _edge_pictures(rush, pieces, fps, offset, faces, work)
    for i, p in enumerate(pieces):
        frames = int(p["f1"]) - int(p["f0"])
        starts, spans = _foreign(p, frames, fps, scenes, faces, activity, offset, near)
        want = piece_holds(float(p["src0"]), frames, fps, spans, offset)
        want += _damaged_offsets(p, fps, damaged, offset)
        have = [(int(a), int(b)) for a, b in p.get(key) or ()]
        loose = {k for k0, k1 in want for k in range(k0, k1) if not any(a <= k < b for a, b in have)}
        if loose and visible is not None:
            loose = {k for k in loose if any(a <= p["f0"] + k < b for a, b in visible)}
        if loose:
            a, b = shown_span(float(p["src0"]), frames, fps, offset)
            cuts = interior_cuts(min(a, float(p["src0"])), max(b, float(p["src1"])), starts)
            out.append({"piece": i, "cuts": [round(c, 3) for c in cuts], "frames": len(loose)})
    return out


def local_motion(frames: Iterable[np.ndarray], boxes: Iterable[Sequence[float]] = ()) -> bool:
    """Look for repeated motion in one 20 px block of a 960x540 grey freeze candidate.

    Average 5x5 cells before differencing to suppress grain. Compare each block to the frame's noise floor,
    and require two successive changes in the same block so a single compression step cannot clear a hold.
    Mask the union of burned cue boxes throughout, including where a cue disappears.
    """
    visible = np.ones((108, 192), bool)
    for x, y, w, h in boxes:
        visible[max(0, int(y * 108) - 1) : int((y + h) * 108) + 2, max(0, int(x * 192) - 1) : int((x + w) * 192) + 2] = False
    previous = active = None
    for frame in frames:
        cells = frame.reshape(108, 5, 192, 5).mean(axis=(1, 3), dtype=np.float32)
        if previous is not None:
            change = (np.abs(cells - previous) * visible).reshape(27, 4, 48, 4).mean(axis=(1, 3))
            moving = change > max(4.0, 3 * float(np.median(change)))
            if active is not None and np.any(active & moving):
                return True
            active = moving
        previous = cells
    return False


def frozen_speech_runs(
    freezes: Iterable[tuple[float, float]],
    words: Iterable[Sequence[float]],
    exempt: Iterable[tuple[float, float]],
    min_s: float,
    within: Iterable[tuple[float, float]] | None = None,
) -> list[tuple[float, float]]:
    """QA (#690): ``(start, end)`` stretches of the master where the picture stands still while a word is spoken.

    ``freezes`` are the detector's still runs, ``words`` the spoken ``(t0, t1, ...)`` spans on the same clock, ``exempt``
    the stretches the edit asked to stand still (B-roll, the end card, the held tail). A still run counts when, outside
    the exempt stretches, at least ``min_s`` of it lies under a word; ``0`` switches the check off. A hold the cut stage
    made over a corrupt source stretch (above) is such a run: the voice carries on over a frozen presenter.

    ``within`` (when given) keeps only the parts of each still run inside those stretches: the camera picture. A screen
    recording that holds still while someone talks is normal, so the check looks only where a camera fills the frame.
    """
    if min_s <= 0:
        return []
    spoken = sorted((float(w[0]), float(w[1])) for w in words)
    cover = sorted((float(a), float(b)) for a, b in exempt)
    out: list[tuple[float, float]] = []
    # Adjacent camera pieces show one continuous camera picture. A cut between them must
    # not split a freeze into two runs below the threshold. Preserve actual screen gaps.
    keep: list[tuple[float, float]] = []
    for a, b in sorted((float(a), float(b)) for a, b in (() if within is None else within)):
        if keep and a <= keep[-1][1]:
            keep[-1] = (keep[-1][0], max(keep[-1][1], b))
        else:
            keep.append((a, b))
    for f0, f1 in freezes:
        pieces = [(float(f0), float(f1))]
        if within is not None:  # only the camera picture counts
            pieces = [(max(p0, a), min(p1, b)) for p0, p1 in pieces for a, b in keep if min(p1, b) > max(p0, a)]
        for a, b in cover:  # take the exempt stretches out of the still run
            pieces = [q for p0, p1 in pieces for q in ((p0, min(p1, a)), (max(p0, b), p1)) if q[1] > q[0]]
        for p0, p1 in pieces:
            under = sum(max(0.0, min(p1, w1) - max(p0, w0)) for w0, w1 in spoken)
            if under >= min_s:
                out.append((round(p0, 3), round(p1, 3)))
    return out
