"""The risk-ranked review list: the moments of a draft most likely to be wrong, each with a short proxy clip.

After a batch of notes (``rushes feedback apply --draft``) the creator reviews v2 in one pass: the change report says
what each note did, and this list points at the few moments to look at first. It never changes the edit.

Every signal is a point in v2's output time with a weight (``WEIGHTS``):

- a note that was not applied (needs a pick, blocked by a lock, no target, not understood), where it was written;
- the new seam a "cut this" / "put it back" note made (the patches interact there);
- a kept piece shorter than ``SHORT_PIECE_S`` (a jumpy cut), word-level trims inside kept sentences;
- a caption faster than ``FAST_CPS`` characters per second, any decision marked stale.

Notes are written against the video the creator watched (v1). Their times map to v2 through the take: v1 output time
to source time with v1's pieces, then source time to v2 output time with v2's pieces (a source time that v2 cut
lands on the seam that replaced it). ``rank`` sums the weights inside ``WINDOW_S`` windows and keeps the ``TOP``
heaviest windows that do not overlap; ``clips`` cuts each window out of the proxy.
"""

from __future__ import annotations

import bisect
from pathlib import Path

WINDOW_S = 10.0
TOP = 5
SHORT_PIECE_S = 1.0
FAST_CPS = 20.0
WEIGHTS = {
    "needs_pick": 3.0,
    "blocked": 2.0,
    "no_target": 2.0,
    "not_understood": 1.5,
    "note_seam": 2.0,
    "short_piece": 1.5,
    "stale": 1.5,
    "fast_caption": 1.0,
    "trim": 0.5,
}
WHY = {
    "needs_pick": "a note here needs you to pick what it meant",
    "blocked": "a note here is blocked by a locked profile key",
    "no_target": "a note here found nothing on screen to change",
    "not_understood": "a note here was not understood",
    "note_seam": "a note cut or restored speech here: check the new join",
    "short_piece": "a kept piece under 1 s: the cut may feel jumpy",
    "stale": "a decision here comes from a stage that has not re-run",
    "fast_caption": "a caption faster than 20 characters a second",
    "trim": "words trimmed inside a sentence",
}


def _pieces(pack: dict) -> list[tuple[float, float, float, float]]:
    """(out0, out1, src0, src1) of each kept piece, in output order."""
    rows = [(float(c["out0"]), float(c["out1"]), float(c["src0"]), float(c["src1"])) for c in pack.get("cuts") or []]
    return sorted(r for r in rows if r[1] > r[0])


def out_to_src(pack: dict, t: float) -> float | None:
    """The take time shown at output time ``t`` (None outside every piece)."""
    for o0, o1, s0, s1 in _pieces(pack):
        if o0 <= t < o1:
            return s0 + (t - o0) * (s1 - s0) / (o1 - o0)
    return None


def src_to_out(pack: dict, s: float) -> float | None:
    """The output time of take time ``s``; a take time the edit left out maps to the seam that replaced it."""
    ps = sorted(_pieces(pack), key=lambda r: r[2])
    for o0, o1, s0, s1 in ps:
        if s0 <= s < s1:
            return o0 + (s - s0) * (o1 - o0) / (s1 - s0)
    after = [r for r in ps if r[2] >= s]
    if after:
        return after[0][0]
    return ps[-1][1] if ps else None


def signals(v2: dict, notes: list[dict], v1: dict | None = None) -> list[dict]:
    """Every weighted point of v2 (``{t, kind, weight, id?, text?}``), from its review pack and the batch's notes."""
    out: list[dict] = []
    src = v1 or v2
    for n in notes:
        st = n.get("status")
        s = out_to_src(src, float(n["t"]))
        t = src_to_out(v2, s) if s is not None else None
        if t is None:
            continue
        if st in ("needs_pick", "blocked", "no_target", "not_understood"):
            out.append({"t": t, "kind": st, "text": n.get("text", "")})
        elif st == "applied" and ("cut" in n or "keep" in n):
            out.append({"t": t, "kind": "note_seam", "text": n.get("text", "")})
    for o0, o1, _s0, _s1 in _pieces(v2):
        if o1 - o0 < SHORT_PIECE_S:
            out.append({"t": o0, "kind": "short_piece"})
    for c in v2.get("captions") or []:
        dur = float(c["t1"]) - float(c["t0"])
        if dur > 0 and len(c.get("text") or "") / dur > FAST_CPS:
            out.append({"t": float(c["t0"]), "kind": "fast_caption", "id": c["id"]})
    for tr in v2.get("trims") or []:
        t = src_to_out(v2, float(tr["src0"])) if tr.get("action") == "cut" and tr.get("src0") is not None else None
        if t is not None:
            out.append({"t": t, "kind": "trim", "id": tr["id"]})
    for entries in v2.values():
        if isinstance(entries, list):
            for e in entries:
                if isinstance(e, dict) and e.get("stale"):
                    a = e.get("t0", e.get("out0"))
                    if a is not None:
                        out.append({"t": float(a), "kind": "stale", "id": e.get("id")})
    for s in out:
        s["weight"] = WEIGHTS[s["kind"]]
    return sorted(out, key=lambda s: (s["t"], s["kind"]))


def rank(sigs: list[dict], duration: float, top: int = TOP, window: float = WINDOW_S) -> list[dict]:
    """The ``top`` heaviest non-overlapping ``window``-second windows (each centred on a signal, clamped into the
    video), heaviest first: ``{t0, t1, score, why, signals}``. ``sigs`` sorted by time (as ``signals`` returns them);
    ties go to the earlier window. A signal on the edge two windows share counts in the first only."""
    times = [s["t"] for s in sigs]
    chosen: list[dict] = []
    used: set[int] = set()
    half = window / 2
    while len(chosen) < top:
        best = None
        for s in sigs:
            t0 = min(max(0.0, s["t"] - half), max(0.0, duration - window))
            t1 = min(duration, t0 + window) if duration > 0 else t0 + window
            if any(t0 < c["t1"] and c["t0"] < t1 for c in chosen):
                continue
            lo, hi = bisect.bisect_left(times, t0), bisect.bisect_right(times, t1)
            idx = [i for i in range(lo, hi) if i not in used]
            score = round(sum(sigs[i]["weight"] for i in idx), 3)
            if idx and (best is None or score > best[0]):
                best = (score, t0, t1, idx)
        if best is None:
            break
        score, t0, t1, idx = best
        used |= set(idx)
        kinds = sorted({sigs[i]["kind"] for i in idx}, key=lambda k: -WEIGHTS[k])
        chosen.append(
            {
                "t0": t0,
                "t1": t1,
                "score": score,
                "why": [WHY[k] for k in kinds],
                "signals": [sigs[i] for i in idx],
            }
        )
    return chosen


def clips(video: Path, spots: list[dict], dst: Path) -> list[dict]:
    """Cut each spot out of the proxy ``video`` into ``dst/<n>.mp4`` (fast re-encode, frame-accurate start)."""
    from .contract import RushesError  # noqa: PLC0415
    from .render import ff  # noqa: PLC0415

    dst.mkdir(parents=True, exist_ok=True)
    for old in dst.glob("*.mp4"):
        old.unlink()
    out = []
    for i, s in enumerate(spots, 1):
        f = dst / f"{i}.mp4"
        r = ff.ffmpeg(
            ["ffmpeg", "-y", "-v", "error", "-ss", f"{s['t0']:.3f}", "-i", str(video), "-t", f"{s['t1'] - s['t0']:.3f}"]
            + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-c:a", "aac", "-b:a", "96k", str(f)]
        )
        if r.returncode != 0 or not f.exists():
            raise RushesError("internal", f"review clip {f.name}: ffmpeg failed ({(r.stderr or '').strip()[-300:]})")
        out.append({**s, "clip": str(f)})
    return out
