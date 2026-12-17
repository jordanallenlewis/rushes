"""qa reports every jump cut a viewer still sees (#195)."""

from __future__ import annotations

from rushes.picture import moves as M


def _doc(cuts, moves=None, dissolves=None):  # noqa: ANN001
    return {"style": "subtle", "frames": 300, "fps": 30.0, "moves": moves or [], "cuts": cuts, "dissolves": dissolves or []}


def _punch(f0, f1, s):  # noqa: ANN001
    return {
        "kind": "punch-in",
        "piece": 1,
        "f0": f0,
        "f1": f1,
        "scale0": s,
        "scale1": s,
        "centre": [[0.5, 0.5], [0.5, 0.5]],
        "ease": "hold",
    }


def test_exempt_visible_jumps_and_small_punches_are_reported_covered_ones_are_not():
    cuts = [
        {"f": 30, "out": 1.0, "exempt": "chapter start", "jump_px": 15.3},  # seen: a chapter start covers nothing
        {"f": 60, "out": 2.0, "exempt": "clean cut to avoid mixing displaced faces", "jump_px": 20.0},
        {"f": 90, "out": 3.0, "exempt": None, "jump_px": 19.0, "coverage": "framing-change"},  # a 4 % punch
        {"f": 120, "out": 4.0, "exempt": "no visible jump (the face moves 3 px at 1080p)", "jump_px": 3.0},
        {"f": 150, "out": 5.0, "exempt": "hidden under a B-roll span (broll:x)", "jump_px": 30.0},
        {"f": 180, "out": 6.0, "exempt": None, "jump_px": 25.0, "cover": "dissolve"},
        {"f": 210, "out": 7.0, "exempt": None, "jump_px": 25.0, "coverage": "framing-change"},  # a 15 % punch
    ]
    moves = [_punch(90, 120, 1.04), _punch(210, 240, 1.15)]
    doc = _doc(cuts, moves, dissolves=[{"f": 180, "frames": 2}])
    got = {u["f"]: u for u in M.uncovered_jumps(doc)}
    assert sorted(got) == [30, 60, 90]
    assert got[30]["why"] == "chapter start" and "accident" in got[90]["why"] and got[90]["step"] == 0.04
    notes = M.notices(doc)
    assert sum("visible jump cut" in n for n in notes) == 3
    assert M.gates(doc)[1]["moves"]["uncovered_jumps"] == M.uncovered_jumps(doc)
