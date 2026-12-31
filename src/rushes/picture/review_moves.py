"""What a person's change in Review (``moves`` of edits.json) means for a camera move that was planned.

The planner (``moves``) and the check on the finished file both read it here, so the steps after the moves do not depend on
the planner: a change to how moves are chosen does not make captions or graphics again.

Invariants:
- No step after the moves imports the planner. Test: tests/test_moves_consumers.py::test_stages_after_the_moves_do_not_key_on_the_planner
"""

from __future__ import annotations

import math

from ..decision_id import reviewed
from ..render.camera import clamp_centre

VETO_TOL = 0.0015  # a veto's take time (3 decimals in edits.json) matches the move starting within this


def _round(x: float) -> float:
    return round(float(x), 6)


def move_edit(edits: list[dict], ask: str | None, kind: str, anchor: float) -> dict:
    """What Review says about this move (``name_edits``). An approved move that was taken out is gone in every piece of it."""
    mine = [v for v in edits if v.get("ask") == ask and v["kind"] == kind]
    return next((v for v in mine if (ask and v.get("hide")) or abs(v["t"] - anchor) < VETO_TOL), {})


def name_edits(edits: list[dict], spots: dict[str, dict[str, int | None]], pieces: list[dict]) -> list[dict]:
    """``edits`` with the approved move each older one is about: it says only a kind and a moment. ``spots``: kind -> approved
    key -> the piece it is on."""
    items = {key: (kind, pieces[k]) for kind, keys in spots.items() for key, k in keys.items() if k is not None}
    inside = lambda e, x: e["kind"] == x[0] and x[1]["src0"] - VETO_TOL < e["t"] < x[1]["src1"]  # noqa: E731
    said = reviewed(edits, items, inside)
    old = {id(e): key for key, e in said.items() if "ask" not in e}
    return [e | {"ask": old[id(e)]} if id(e) in old else e for e in edits]


def shows_push(m: dict, edits: list[dict]) -> bool:
    """A push stops at its starting crop when Review would otherwise make it move out."""
    if m["scale1"] > m["scale0"] + 1e-6:
        return True
    edit = move_edit(edits, m["ask"], "push-in", m["src0"])
    return 1 < edit.get("scale", math.inf) <= m["scale0"] == m["scale1"]


def scale_cap(head: float, max_up: float, mode: str) -> float:
    """Round down to the precision of the saved framing."""
    return math.floor(head * max_up * 1e6) / 1e6 if mode == "cap" else math.inf


def reframe(m: dict, fr: dict, cap: float, head: float) -> None:
    """A reviewer's framing (edits.json moves ``centre`` / ``scale``) on a planned move, in place: a punch-in holds the
    new scale and centre, a push-in ends on them (its start stays as planned). The scale is kept within
    1..``cap`` (the headroom cap the plan used) and the centre is clamped so the crop stays inside the picture."""
    m["reviewed"] = True
    m.pop("path", None)  # an explicit sampled path would override the reviewed scale and centre in the renderer
    s1 = min(max(1.0, float(fr.get("scale", m["scale1"]))), max(1.0, cap))
    c1 = fr.get("centre", m["centre"][1])
    c1 = clamp_centre((float(c1[0]), float(c1[1])), s1)
    if m["kind"] == "punch-in":
        m["scale0"] = m["scale1"] = _round(s1)
        m["centre"] = [[_round(c1[0]), _round(c1[1])], [_round(c1[0]), _round(c1[1])]]
    else:
        m["scale1"] = _round(max(s1, float(m["scale0"])))
        c0 = clamp_centre((float(m["centre"][0][0]), float(m["centre"][0][1])), float(m["scale0"]))
        m["centre"] = [[_round(c0[0]), _round(c0[1])], [_round(c1[0]), _round(c1[1])]]
    m["upscale"] = _round(max(float(m["scale0"]), float(m["scale1"])) / head)
    m["reason"] = f"{m['reason']}; framed in review"
