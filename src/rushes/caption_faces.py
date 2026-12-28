"""Captions and faces: how much of the captions' time lies over a face, and which line of the picture stays clear.

Two users share one measure. A direction that names a place ("put the captions at the top") means the nearest line in
that part of the picture that stays clear of faces and of what cannot move aside, for the whole video; `settle` finds
it, or says that there is none and names the nearest place that works. The qa gate ``captions_clear_of_faces``
measures the finished captions with `over_share`.

The measure: every ``STEP`` seconds a caption shows, its box is compared with the face on screen then (the ``analyze``
track in output time, `rushes.stages.captions.visible_faces`). It lies over the face when they share at least
``COVERED`` of the smaller of the two boxes; the chin (the lowest ``1 - FEATURES`` of the face box) does not count,
since captions right under the mouth are normal in an upright close-up. Only the largest face is tracked, and faces
inside B-roll clips are not known.

The limits were set on delivered videos (landscape interviews, walking vlogs, upright close-ups). Captions in their
usual place: 0-3 % of the time in landscape, up to 25-30 % in the tightest upright close-ups. Captions laid on a
forehead or across the eyes: 74-100 %. So over ``WARN_SHARE`` warns and over ``FAIL_SHARE`` fails.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from .captions_place import FACE_PAD, FACE_SLACK

STEP = 0.1  # s between two looks at a caption
FEATURES = 0.85  # the share of the face box, from its top, that must stay visible (forehead to mouth)
COVERED = 0.2  # a caption lies over a face from this share of the smaller of the two boxes
WARN_SHARE = 0.10  # of the captions' time
FAIL_SHARE = 0.60
CLEAR_SHARE = 0.02  # a line is clear when captions touch a padded face for at most this share of their time
BRIEF_SHARE = 0.15  # up to this share of touching, a line still works when none is clear (somebody leans in for a moment)
HEAD = 0.15  # forehead and hair above the tracked box, as a share of its height
SAFE = 0.05  # captions keep this share of the height free at the top and the bottom (title-safe)
AT = {"top": "at", "middle": "in", "bottom": "at"}  # "at the top", "in the middle"
GRID = 0.005  # step between the lines that are tried
PLACES = {"top": (0.0, 1 / 3), "middle": (1 / 3, 2 / 3), "bottom": (2 / 3, 1.0)}  # by the centre of the captions


@dataclass(frozen=True)
class Look:
    """The captions and the face at each look: arrays of one row per look. ``cues`` rows are x0, x1 and the top and
    bottom relative to the baseline; ``faces`` rows are x0, y0, x1, y1 (nan while no face shows)."""

    t: np.ndarray
    cues: np.ndarray
    faces: np.ndarray
    base: np.ndarray

    def shares(self, baseline: float | None = None, *, room: bool = False) -> np.ndarray:
        """Per look, the shared area over the smaller box: with the captions where they are, or their last line at
        ``baseline``. ``room``: against the whole head with some room around it, not only the features."""
        if not len(self.t):
            return np.zeros(0)
        b = self.base if baseline is None else np.full(len(self.t), baseline)
        x0, x1, y0, y1 = self.cues[:, 0], self.cues[:, 1], b + self.cues[:, 2], b + self.cues[:, 3]
        fx0, fy0, fx1, fy1 = self.faces.T
        h = fy1 - fy0
        if room:
            fx0, fx1, fy0, fy1 = fx0 - FACE_PAD, fx1 + FACE_PAD, fy0 - np.maximum(FACE_PAD, HEAD * h), fy1 + FACE_PAD
        else:
            fy1 = fy0 + FEATURES * h
        w = np.minimum(x1, fx1) - np.maximum(x0, fx0)
        d = np.minimum(y1, fy1) - np.maximum(y0, fy0)
        small = np.minimum((x1 - x0) * (y1 - y0), (fx1 - fx0) * (fy1 - fy0))
        out = np.where((w > 0) & (d > 0), w * d / np.maximum(small, 1e-9), 0.0)
        return np.nan_to_num(out)

    def over(self, baseline: float | None = None) -> float:
        """Share of the captions' time over a face (``COVERED`` or more of it)."""
        return float(np.mean(self.shares(baseline) >= COVERED)) if len(self.t) else 0.0

    def touch(self, baseline: float) -> float:
        """Share of the captions' time that touches a face or the room around it at all."""
        return float(np.mean(self.shares(baseline, room=True) > 1e-6)) if len(self.t) else 0.0


def look(cues: list[dict], faces: Sequence[dict]) -> Look:
    """``cues``: ``placement.cues`` of captions.json (``t0``, ``t1``, ``baseline``, ``box``); ``faces``: ``{"t", "box"}``."""
    ft = np.array([float(s["t"]) for s in faces])
    order = np.argsort(ft, kind="stable")
    ft = ft[order]
    t, rows, base, near = [], [], [], []
    for c in cues:
        if not c.get("box") or float(c["t1"]) <= float(c["t0"]):
            continue
        x, y, w, h = (float(v) for v in c["box"][:4])
        b = float(c.get("baseline", y + h))
        n = max(1, round((float(c["t1"]) - float(c["t0"])) / STEP))
        for k in range(n):
            at = float(c["t0"]) + (k + 0.5) * (float(c["t1"]) - float(c["t0"])) / n
            box = [np.nan] * 4
            if len(ft):
                i = int(np.searchsorted(ft, at))
                j = min((j for j in (i - 1, i) if 0 <= j < len(ft)), key=lambda j: abs(ft[j] - at))
                if abs(ft[j] - at) <= FACE_SLACK:
                    fx, fy, fw, fh = (float(v) for v in faces[int(order[j])]["box"][:4])
                    box = [fx, fy, fx + fw, fy + fh]
            t.append(at)
            rows.append([x, x + w, y - b, y + h - b])
            base.append(b)
            near.append(box)
    shape = lambda v: np.array(v, dtype=float).reshape(-1, 4)  # noqa: E731
    return Look(np.array(t), shape(rows), shape(near), np.array(base))


def gate(cues: list[dict], faces: Sequence[dict], *, allowed: bool = False) -> tuple[bool | None, bool, dict]:
    """``captions_clear_of_faces``: ``(ok, warn only, info)``. ``ok`` is False over ``WARN_SHARE`` of the captions'
    time; it only warns up to ``FAIL_SHARE``, or when the person asked for that exact place (``allowed``:
    ``captions.over_faces``). ``(None, ...)`` without captions."""
    k = look(cues, faces)
    if not len(k.t):
        return None, True, {}
    hit = k.shares() >= COVERED
    share = float(np.mean(hit))
    spans: list[list[float]] = []
    for at in k.t[hit]:
        if spans and at - spans[-1][1] <= 3 * STEP:
            spans[-1][1] = float(at)
        else:
            spans.append([float(at), float(at)])
    info = {
        "share": round(share, 4),
        "warn_over": WARN_SHARE,
        "fail_over": FAIL_SHARE,
        "allowed": allowed,
        "face_shown": round(float(np.mean(~np.isnan(k.faces[:, 0]))), 4),
        "over": [{"t0": round(a, 2), "t1": round(b, 2)} for a, b in spans[:50]],
    }
    return share <= WARN_SHARE, allowed or share <= FAIL_SHARE, info


@dataclass(frozen=True)
class Scene:
    """What `settle` needs to know about an edit: its captions, faces and the boxes in the way, each ``(t0, t1, box)``.
    ``fixed`` boxes stay where they are (the camera picture); ``loose`` ones move aside for the captions (cards)."""

    look: Look
    fixed: tuple = ()
    loose: tuple = ()
    lowest: float = 1.0  # the lowest baseline allowed (a vertical platform's buttons)
    checked: bool = True  # False: this edit has no face track, so nobody looked for faces
    place: str = "band"  # captions.place of the edit
    allowed: bool = False  # captions.over_faces of the edit
    missing_model: bool = False

    def lines(self, where: str) -> list[float]:
        """The baselines of a part of the picture, inside the safe margins."""
        if not len(self.look.t):
            return []
        up, down = -float(self.look.cues[:, 2].min()), float(self.look.cues[:, 3].max())
        lo, hi = PLACES[where]
        mid = (down - up) / 2
        a, b = max(SAFE + up, lo - mid), min(1 - SAFE - down, hi - mid, self.lowest)
        return [round(float(v), 4) for v in np.arange(a, b + 1e-9, GRID)] if b >= a else []

    def blocked(self, baseline: float, boxes: tuple) -> bool:
        k = self.look
        for t0, t1, (x, y, w, h) in boxes:
            on = (k.t >= t0) & (k.t < t1)
            c = k.cues[on]
            if len(c) and bool(
                np.any((c[:, 0] < x + w) & (c[:, 1] > x) & (baseline + c[:, 2] < y + h) & (baseline + c[:, 3] > y))
            ):
                return True
        return False

    def best(self, where: str, target: float) -> dict | None:
        """The line of ``where`` to use, nearest to ``target``: clear of faces and of every box, else of faces and the
        fixed boxes, else (``clear`` False) about the one that touches a face least; ``works`` when that is brief. None
        when the fixed boxes fill that part."""
        free = [b for b in self.lines(where) if not self.blocked(b, self.fixed)]
        near = sorted(free, key=lambda b: abs(b - target))
        if target in free or (free and min(free) <= target <= max(free) and not self.blocked(target, self.fixed)):
            near = [target, *(b for b in near if b != target)]
        clear = [b for b in near if self.look.touch(b) <= CLEAR_SHARE and self.look.over(b) == 0]
        if clear:
            line = next((b for b in clear if not self.blocked(b, self.loose)), clear[0])
            return {"line": line, "clear": True, "works": True, "over": 0.0, "touch": self.look.touch(line)}
        if not near:
            return None
        seen = [(b, self.look.over(b), self.look.touch(b)) for b in near]
        most, any_ = min(o for _, o, _ in seen) + 0.02, min(t for _, _, t in seen)
        line, over, touch = next(
            (x for x in seen if x[1] <= most and x[2] <= any_ + 0.05), min(seen, key=lambda x: (round(x[1], 2), x[2]))
        )
        return {"line": line, "clear": False, "works": touch <= BRIEF_SHARE, "over": over, "touch": touch}


def percent(share: float) -> str:
    return f"{max(1, round(100 * share))} %"


def settle(scene: Scene, where: str, targets: dict[str, float], *, exact: bool = False) -> dict[str, Any]:
    """A named place on this edit. ``{"position", "over", "say"}``, with ``say`` to follow "Put the captions at the
    top"; or ``{"refused": why, "offer": [places that work, nearest first]}``. ``targets``: the usual height of each
    place. ``exact`` gives the usual height whatever is there, and ``say`` tells what it covers."""
    target = min(targets[where], scene.lowest)
    look_ = scene.look
    unseen = "" if scene.checked else "; Rushes could not look for faces in this video, so check that nobody is covered"
    if scene.missing_model:
        unseen = ". The face model was missing. Check that nobody is covered"
    if exact:
        over = look_.over(target)
        return {
            "position": target,
            "over": over,
            "say": f", over a face for {percent(over)} of the time they show" if over else unseen,
        }
    found = {p: scene.best(p, min(t, scene.lowest)) for p, t in targets.items()} if len(look_.t) else {}
    got = found.get(where)
    if not found:
        return {"position": target, "over": 0.0, "say": unseen}
    some = {p: f for p, f in found.items() if f}
    usable = [p for p, f in some.items() if f["clear"]] or [p for p, f in some.items() if f["works"]]
    if not usable and some:  # a face fills the picture: the place that covers it least
        usable = [min(some, key=lambda p: (round(some[p]["over"], 2), some[p]["touch"]))]
    if got and (got["works"] or where in usable):
        line = got["line"]
        moved = "higher" if line < target - 0.02 else "lower" if line > target + 0.02 else ""
        say = f", a little {moved} than usual to stay clear of faces and pictures" if moved and got["clear"] else ""
        if not got["clear"]:
            much = percent(got["over"]) if got["over"] else ""
            say = f"; they cover part of a face for {much} of the time they show" if much else "; now and then they touch a face"
            if not got["works"]:
                say += ", and no other place covers less"
        return {"position": line, "over": got["over"], "say": say + unseen}
    offer = sorted((p for p in usable if p != where), key=lambda p: abs(some[p]["line"] - target))
    if got is None:
        why = f"the captions cannot go {AT[where]} the {where} of this video: another picture is there"
    else:
        why = (
            f"{AT[where]} the {where} of this video the captions would cover a face for {percent(max(got['over'], look_.over(target)))} "
            "of the time they show, and no line there stays clear"
        )
    now = float(np.median(look_.base))
    here = next((p for p in offer if now in (some[p]["line"],) or PLACES[p][0] <= now < PLACES[p][1]), None)
    names = [f"the {p}" + (" (where they are now)" if p == here else "") for p in offer]
    if names:
        clean = some[offer[0]]["clear"]
        why += f". The nearest place that {'stays clear' if clean else 'covers less'} is {names[0]}"
        why += f"; {names[1]} works too" if len(names) > 1 else ""
    return {"refused": why, "offer": offer}
