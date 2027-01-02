"""Whole-take path and presenter decisions. The independent gates always use the Python sampler."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import numpy as np

from . import library, text
from .exact import _listed

if TYPE_CHECKING:
    from ..picture.moves import Framing


def presenter_corners(groups, scores, cfg, face_track=None, source_spans=None) -> list[dict] | None:
    from ..picture.camoverlay import SIDES

    if library() is None or not _listed(groups) or str(cfg.get("corner", "auto")) != "auto":
        return None
    if cfg.get("consistent") or not face_track or not face_track.get("faces"):
        return None
    try:
        faces = face_track["faces"]
        if not _listed(faces) or len(faces) > 1000000 or len(groups) > 100000:
            return None
        samples = np.asarray([(s["t"], s["yaw"]) for s in faces if s.get("box") is not None and s.get("yaw") is not None], float)
        hide, dwell = float(cfg["hide_busy"]), float(cfg["min_dwell"])
        doc = [float(cfg["busy"]), float(cfg["calm_ratio"]), hide, dwell]
        for i, g in enumerate(groups):
            a, b = float(g["t0"]), float(g["t1"])
            spans = source_spans[i] if source_spans is not None else [(a, b)]
            if not _listed(spans):
                return None
            doc.append([a, b, float(scores["right"][i]), float(scores["left"][i]), *spans])
        data = json.dumps(doc, allow_nan=False).encode()
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, OverflowError):
        return None
    result = text("presenter_corners", data, 256 + 80 * len(groups), samples=samples)
    if result is None:
        return None
    rows = json.loads(result)
    if len(rows) != len(groups):
        return None
    out = []
    for idx, why, action, v, dt in rows:
        side, other = SIDES[idx], SIDES[1 - idx]
        value, elapsed = float(v), float(dt)
        if why == 4:
            side, reason = "hidden", f"both sides are busier than hide_busy ({hide:g})"
        else:
            wanted = other if action == 3 else side
            if why == 1:
                reason = f"no usable face yaw in this group; preserves {side}"
            elif why == 2:
                reason = f"group face yaw {value:+.2f} looks {wanted}"
            else:
                pose = f"group face yaw {value:+.2f} is frontal"
                reason = f"{pose}; screen busyness {'chooses' if why == 3 else 'keeps'} {wanted}"
            if action == 1:
                reason += f"; starts on the {side}"
            elif action == 2:
                reason += f"; moves {other} to {side} after {elapsed:g} s dwell"
            elif action == 3:
                reason += f"; holds {side} until min_dwell ({elapsed:g} < {dwell:g} s)"
        out.append(dict(corner=side, reason=reason))
    return out


_EASE = ("hold", "linear", "ease-in-out", "ease-in", "ease-out")
_KINDS = ("push-in", "pull-out", "drift", "punch-in", "cut-cover")


def _proposal(path: Framing, trace: bool) -> bytes:
    from ..picture import moves as M

    jolts = set(path.cfg.get("_jolts") or ())
    skip, into = path.repairs(path.moves) if jolts else (set(), {})
    if path.screens:
        skip = set()  # The library can see which reviewed moves survive the first pass.
    shots = []
    for k, (p, i) in enumerate(zip(path.pieces, path.info, strict=True)):
        f = int(p["f0"])
        prev = path.info[k - 1]
        face = bool(k and prev["kind"] == i["kind"] == "face")
        pair = 1 if face else 2 if prev["kind"] == i["kind"] == "screen" else 0
        match = face and k in path.twice
        row = [
            f,
            int(p["f1"]),
            float(p["out0"]),
            float(p["out1"]),
            pair,
            M.hidden_cut(path.opaque, f) is not None,
            f in jolts,
            f in skip,
            into.get(k, -1.0),
            k in path.twice and bool(M._moved(path.info, k)),
            bool(i.get("after")),
            match,
            k in (path.cfg.get("asked_view") or {}),
        ]
        if face:
            row.extend((*prev["edge1"], *i["edge0"]))
        shots.append(row)
    curves = []
    for m in path.moves:
        kind = _KINDS.index(m["kind"]) if m["kind"] in _KINDS else len(_KINDS)
        reviewed = bool(m.get("reviewed"))
        pinned = bool(jolts and reviewed and "scale" in M.move_edit(path.framings, m.get("ask"), m["kind"], m["src0"]))
        a, b = m["centre"]
        base = [m["f0"], m["f1"], m["scale0"], *a, m["scale1"], *b, _EASE.index(m["ease"])]
        row = [
            m["piece"],
            kind,
            bool(m.get("close")),
            bool(m.get("closer")),
            reviewed,
            pinned,
            float(m["out0"]),
            float(m["out1"]),
            base,
        ]
        if m.get("path"):
            pts = m["path"]
            if len(pts) < 2:
                raise ValueError("missing end of path")
            base[2:8] = [*pts[0][1:4], *pts[-1][1:4]]
            row.extend([g.f0, g.f1, g.s0, *g.c0, g.s1, *g.c1, 1] for g in M.segments([m]))
        curves.append(row)
    cards = [[a, b] for a, b, key in path.opaque if key.startswith("card:")]
    screens = [
        [m["piece"], [m["f0"], m["f1"], m["scale0"], *m["centre"][0], m["scale1"], *m["centre"][1], _EASE.index(m["ease"])]]
        for m in path.screens
    ]
    return json.dumps(
        [path.minimum, path.clear, path.rate, bool(jolts), trace, shots, curves, cards, screens], allow_nan=False
    ).encode()


def _revision(m: dict) -> None:
    from ..review_pack import rev_of

    m["rev"] = rev_of([m["scale0"], m["scale1"], m["ease"], m["f1"] - m["f0"], m["centre"], m.get("path")])


def _apply(path: Framing, events, weak, repairs, cuts) -> tuple:
    from ..picture import moves as M
    from ..review_pack import assign_ids, ms

    moves = [dict(m) for m in path.moves]
    dropped, notes = set(), []
    for k, code, i, step, *data in events[1:]:
        p = path.pieces[k]
        why = f"a {step * 100:.0f}% step at the cut reads as an accident, not a new shot"
        if code == 0:
            dropped.add(i)
            notes.append(M._skip(p, moves[i]["kind"], why))
        elif code <= 3:
            m = moves[i]
            f, s, x, y = data
            if code < 3:
                reason = M._short({**m, "f0": f}) if code == 1 else "no room for a slow zoom: a clean cut instead"
                notes.append(M._skip(p, m["kind"], f"{why}, but {reason}"))
                continue
            if m["f0"] != f:
                m["f0"], m["out0"] = f, M._out_at(p, f)
            m["scale0"], m["centre"] = M._round(s), [[M._round(x), M._round(y)], m["centre"][1]]
            if abs(m["scale1"] - m["scale0"]) > 1e-9:
                m["kind"] = "push-in" if m["scale1"] > m["scale0"] else "pull-out"
            m["upscale"] = M._round(max(m["scale0"], m["scale1"]) / path.head)
            m["reason"] += f"; starts at the framing before the cut ({why})"
            _revision(m)
        else:
            end, s, x, y, t, u, v = data
            kind = _KINDS[i]
            reason = (
                f"hold the framing before the cut ({why})" if code == 4 else f"slow {kind} back to the piece's framing ({why})"
            )
            gap = M._move(
                kind,
                k,
                p,
                int(p["f0"]),
                end,
                s,
                t,
                (x, y),
                (u, v),
                "hold" if code == 4 else "ease-out",
                reason,
                M.FLOW_SCORE,
                path.head,
            )
            M._move_anchor(gap, p, path.fps, ms)
            gap["_ord"] = [gap["f0"]]
            _revision(gap)
            assign_ids([gap], lambda _: "move")
            gap.pop("_ord", None)
            moves.append(gap)

    def ordered():
        active = [(i, m) for i, m in enumerate(moves) if i not in dropped]
        if path.minimum > 0:
            active.sort(key=lambda pair: pair[1]["f0"])
        return active

    active = ordered()
    unclear = {
        int(m["piece"]): M.NO_CLEAR_STEP for _, m in active if m.get("close") and (m["f0"] in weak[1:] or m["f1"] in weak[1:])
    }
    changes = {j: row for j, *row in repairs[1:]}
    renamed = []
    for j, m in active:
        if j not in changes:
            continue
        kind, ease, *values = changes[j]
        a, x, y, b, u, v = map(float, values)
        old = m["kind"]
        m.pop("path", None)
        m.update(
            scale0=a,
            scale1=b,
            centre=[[x, y], [u, v]],
            kind=_KINDS[kind],
            ease=_EASE[ease],
            upscale=M._round(max(a, b) / path.head),
        )
        m["reason"] += "; less close here, so that the picture does not jump at the cut"
        _revision(m)
        if old != m["kind"]:
            M._move_anchor(m, path.pieces[m["piece"]], path.fps, ms)
            renamed.append((old, m["kind"], m["src0"]))
    result = [m for _, m in active]
    if renamed:
        for j, m in enumerate(result):
            m["_ord"] = [m["f0"], j]
        assign_ids([m for m in result if m["kind"] not in M.COVER_KINDS], lambda _: "move")
    steps = [0.0]
    clean, screen = [], []
    choices = [(0.0, 0, 0)]
    for p, (step, keep, delta, morph, soft, changed) in zip(path.pieces[1:], cuts[1:], strict=True):
        steps.append(float(step))
        choices.append((float(delta), morph, soft))
        if keep:
            clean.append(int(p["f0"]))
        if changed:
            screen.append(int(p["f0"]))
    return result, notes, unclear, renamed, steps, clean, choices, screen


def camera_path(path: Framing, *, trace: bool = False) -> tuple | None:
    """Request one path. Tests can additionally ask for the sampled geometry of every frame."""
    if library() is None or not path.supported() or (trace and path.frames > 100000):
        return None
    try:
        data = _proposal(path, trace)
    except (ValueError, IndexError, TypeError, KeyError, OverflowError):
        return None
    room = 256 + 400 * (len(path.moves) + len(path.pieces)) + (80 * path.frames if trace else 0)
    if (reply := text("camera_path", data, room)) is None:
        return None
    events, weak, repairs, cuts, geometry = json.loads(reply)
    result = _apply(path, events, weak, repairs, cuts)
    if trace:
        return result, tuple([float(x) for x in geometry[k::3]] for k in (1, 2, 3))
    return result
