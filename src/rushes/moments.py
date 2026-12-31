"""Which moments of a video to look at: chosen by code, the same for the same video, over its whole length.

A reviewer that sees a few evenly spaced pictures misses the weak caption at minute six. So the picker goes to where faults
happen: the opening and the end, both sides of the cuts, every graphic, card and B-roll picture, the longest view in which
nothing changes, the captions that are hardest to read, and what a quick measurement of the picture finds (a flash, a black
picture). The rest of the pictures closes the longest gaps, and ``unseen`` says which seconds nobody looked at.

Invariants:
- The same video and the same limit give the same moments. Test: tests/test_moments.py::test_the_same_video_gives_the_same_moments
- A fault late in a long video is among them. Test: tests/test_moments.py::test_a_fault_late_in_a_long_video_is_looked_at
- Never more pictures than asked for, and what found no room is named. Test: tests/test_moments.py::test_what_found_no_room_is_named
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

NEAR_S = 0.15  # two looks this close, with no cut between them, are one
EDGE_S = 0.12  # beside a cut or a boundary, clear of its own frame
OPENING, ENDING = (0.1, 1.0, 3.0), (3.0, 1.0, 0.1)
LEAST, MOST, EVERY_S = 24, 64, 10.0  # pictures of a short video, of a long one, and one more for every so many seconds
GAPS_SHARE = 0.2  # of the pictures, kept to close the longest gaps
STRIPS, STRIP_FRAMES = 6, 8
GRID = (48, 27)  # the picture the measurement reads
JUMP, BACK, DARK = 24.0, 10.0, 8.0  # mean difference (0-255) of a flash, of the picture after it to the one before; black
FLASH_S = 0.5  # longer than this it is a shot
FAULTS_MOST = 8


def limit(duration: float) -> int:
    """How many pictures a video of this length gets."""
    return min(MOST, LEAST + int(duration / EVERY_S))


def _spread(rows: list) -> list:
    """The same rows, those far apart first: however many are taken, they come from the whole length."""
    order, step = [], len(rows)
    seen: set[int] = set()
    while step >= 1 and len(order) < len(rows):
        for k in range(step // 2, len(rows), step):
            if k not in seen:
                seen.add(k)
                order.append(rows[k])
        step //= 2
    return order + [r for k, r in enumerate(rows) if k not in seen]


def measure(path: Path, fps: float) -> list[dict]:
    """``{t, t1, what}`` of every flash and black picture, read from a tiny grey copy of the video (file time)."""
    w, h = GRID
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-an", "-vf", f"scale={w}:{h},format=gray"]
    done = subprocess.run([*cmd, "-f", "rawvideo", "pipe:1"], capture_output=True, check=True, timeout=180)  # noqa: S603
    raw = np.frombuffer(done.stdout, np.uint8)
    return faults(raw[: raw.size // (w * h) * w * h].reshape(-1, w * h), fps)


def faults(frames: np.ndarray, fps: float) -> list[dict]:
    """What ``measure`` finds in ``frames`` (one row of grey values each)."""
    if len(frames) < 3:
        return []
    f = frames.astype(np.int16)
    step = np.abs(np.diff(f, axis=0)).mean(1)
    most, out, last = max(1, round(FLASH_S * fps)), [], -1
    for i in np.flatnonzero(step > JUMP):  # frame i + 1 is another picture than frame i
        if i <= last:
            continue
        for j in range(i + 2, min(len(f), i + 2 + most)):
            if step[j - 1] > JUMP and np.abs(f[j] - f[i]).mean() < BACK:
                out.append({"t": round((i + 1) / fps, 3), "t1": round(j / fps, 3), "what": "the picture flashes"})
                last = j
                break
    dark = np.concatenate([[False], f.mean(1) < DARK, [False]])
    starts, ends = np.flatnonzero(dark[1:] & ~dark[:-1]), np.flatnonzero(~dark[1:] & dark[:-1])
    for a, b in zip(starts, ends):
        if not any(o["t"] <= a / fps < o["t1"] for o in out):
            out.append({"t": round(a / fps, 3), "t1": round(b / fps, 3), "what": "the picture is black"})
    return sorted(out, key=lambda o: (o["t"], o["what"]))


def longest_view(duration: float, events: Iterable[float]) -> tuple[float, float]:
    """The longest stretch without a cut, a move, or anything that appears or goes."""
    ts = sorted({0.0, duration, *(t for t in events if 0 < t < duration)})
    return max(zip(ts, ts[1:]), key=lambda s: (s[1] - s[0], -s[0]), default=(0.0, duration))


def pick(
    duration: float, cuts: list[float], spans: list[dict], captions: list[dict], *, moves: Iterable[float] = (),
    measured: Iterable[dict] = (), most: int | None = None,
) -> dict:  # fmt: skip
    """``{moments: [{t, why}], strips: [{t, why}], left_out: [{t, why}]}`` in time order. ``spans``: ``{id, kind, t0, t1}`` of
    what lies over the picture; ``captions``: ``{t0, t1, text}``; ``measured``: from ``measure``. All in edit seconds."""
    most = limit(duration) if most is None else most
    cuts = sorted({t for t in cuts if 0 < t < duration})
    spans = sorted((s for s in spans if s["t0"] < duration), key=lambda s: (s["t0"], str(s["id"])))
    measured = list(measured)
    end = max(0.0, duration - 0.04)
    taken: list[dict] = []
    left: list[dict] = []

    def take(rows: Iterable[tuple[float, str]], room: int) -> None:
        for t, why in rows:
            t = round(min(end, max(0.0, t)), 3)
            twin = next(
                (m for m in taken if abs(m["t"] - t) < NEAR_S and not any(min(t, m["t"]) < c <= max(t, m["t"]) for c in cuts)),
                None,
            )
            if twin is not None:
                if why not in twin["why"].split("; "):
                    twin["why"] += f"; {why}"
            elif len(taken) < room:
                taken.append({"t": t, "why": why})
            else:
                left.append({"t": t, "why": why})

    called = lambda s: f"{s['kind']} {s['id']}"  # noqa: E731
    middle = lambda s: (s["t0"] + min(s["t1"], duration)) / 2  # noqa: E731
    view = longest_view(duration, [*cuts, *moves, *(t for s in spans for t in (s["t0"], s["t1"]))])
    pace = lambda c: len(str(c.get("text") or "")) / max(0.1, c["t1"] - c["t0"])  # noqa: E731
    hard = sorted((c for c in captions if c.get("text")), key=lambda c: (-pace(c), c["t0"]))
    wide = sorted((c for c in captions if c.get("text")), key=lambda c: (-len(str(c["text"])), c["t0"]))
    room = most - int(most * GAPS_SHARE)
    take(
        [(t, "the opening") for t in OPENING if t < duration] + [(duration - t, "the end") for t in ENDING if t < duration], room
    )
    take([((m["t"] + m["t1"]) / 2, m["what"]) for m in _spread(measured)[:FAULTS_MOST]], room)
    take([(sum(view) / 2, f"nothing changes for {view[1] - view[0]:.0f} s")], room)
    take([(middle(s), f"{called(s)}, its middle") for s in _spread(spans)], room)
    take([(c["t0"] + 0.6 * (c["t1"] - c["t0"]), "a caption that is gone quickly") for c in hard[:3]], room)
    take([(c["t0"] + 0.6 * (c["t1"] - c["t0"]), "a long caption") for c in wide[:2]], room)
    sides = [((c - EDGE_S, "before a cut"), (c + EDGE_S, "after a cut")) for c in _spread(cuts)]
    ends = [((s["t0"] + EDGE_S, f"{called(s)}, its start"), (s["t1"] - EDGE_S, f"{called(s)}, its end")) for s in _spread(spans)]
    turns = [pair for k in range(max(len(sides), len(ends))) for pair in (*sides[k : k + 1], *ends[k : k + 1])]
    take([one for pair in turns for one in pair], room)
    while len(taken) < most:  # the longest gaps, halved
        ts = sorted({0.0, duration, *(m["t"] for m in taken)})
        a, b = max(zip(ts, ts[1:]), key=lambda s: (round(s[1] - s[0], 3), -s[0]))
        if b - a < 2.0:
            break
        take([((a + b) / 2, "between the others")], most)
    motion = [
        [(m["t"] - 2 * EDGE_S, m["what"]) for m in _spread(measured)],
        [(s["t0"] - EDGE_S, f"{called(s)} appears") for s in _spread([s for s in spans if s["t0"] > EDGE_S])],
        [(c - EDGE_S, "a cut") for c in _spread(cuts)],
        [(t, "the camera moves") for t in _spread(sorted(set(moves)))],
    ]
    strips: list[dict] = []
    for t, why in (kind[k] for k in range(max(map(len, motion))) for kind in motion if k < len(kind)):  # one of each in turn
        t = round(max(0.0, t), 3)
        if len(strips) < STRIPS and all(abs(t - s["t"]) > 2 * EDGE_S for s in strips):
            strips.append({"t": t, "why": why})
    by_time = lambda rows: sorted(rows, key=lambda m: (m["t"], m["why"]))  # noqa: E731
    return {"moments": by_time(taken), "strips": by_time(strips), "left_out": by_time(left)}


def seconds(times: Iterable[tuple[float, float]], duration: float) -> dict[str, Any]:
    """Which whole seconds the looks at ``times`` (from, to) touched and which they did not: ``{seen, unseen, of}``."""
    total = max(1, int(np.ceil(duration)))
    seen = {k for a, b in times for k in range(int(max(0.0, a)), min(total, int(b) + 1))}

    def runs(ks: list[int]) -> list[list[int]]:
        out: list[list[int]] = []
        for k in ks:
            if out and out[-1][1] == k:
                out[-1][1] = k + 1
            else:
                out.append([k, k + 1])
        return out

    return {"seen": runs(sorted(seen)), "unseen": runs([k for k in range(total) if k not in seen]), "of": round(duration, 2)}
