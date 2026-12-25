"""Move the cuts the last check heard a fault at (``rushes.listen.repairs``, ``work/qa-heal.json`` ``speech``). Apart from the
listening itself, so a change there does not cut every edit again.

Invariants:
- A repair never plays sound that must not play. Test: tests/test_listen.py::test_a_repair_stays_out_of_forbidden_sound
- It never takes out what a person put back. Test: tests/test_word_cuts.py::test_a_repair_never_takes_out_what_a_person_put_back
- Nor a word a person took out. Test: tests/test_word_cuts.py::test_a_repaired_cut_never_brings_back_a_word_taken_out_by_hand
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import numpy as np

Span = tuple[float, float]


def timed(made: list[dict], pieces: list[dict]) -> list[dict]:
    """The repairs that were made, each with the time ``t`` it has in the edit as it is now."""
    out = []
    for fix in made:
        at = fix["move"][1] if "move" in fix else fix["out"][0]
        edge = "src0" if fix.get("side") == "start" else "src1"
        p = min(pieces, key=lambda p: abs(p[edge] - at))  # noqa: B023 - the cut itself, not a cold open that plays the place too
        out.append(fix | {"t": round(float(p["out0"]) + min(max(at, p["src0"]), p["src1"]) - float(p["src0"]), 3)})
    return out


def apply(
    pieces: list[dict],
    fixes: list[dict],
    fps: float,
    avoid: Sequence[Span],
    ok: Callable[[list[dict]], bool],
    hold: Sequence[Span] = (),
) -> tuple[list[dict], list[dict]]:
    """``pieces`` (playing order) with the cuts moved, on whole frames, and the fixes that were made. A fix whose cut is
    no longer there, that would play a stretch of ``avoid``, take out some of ``hold``, or that the cut's own rules refuse
    (``ok``) is left out."""
    made = []
    for fix in fixes:
        new = [dict(p) for p in pieces]
        if "move" in fix:
            here, to = fix["move"]
            key = "src0" if fix["side"] == "start" else "src1"
            i = next((i for i, p in enumerate(new) if abs(float(p[key]) - here) <= 1.5 / fps), None)
            if i is None:
                continue
            to = (np.floor if key == "src0" else np.ceil)(to * fps - 1e-6) / fps
            for p in new[:i] + new[i + 1 :]:  # up to the next kept part, never into it
                if key == "src1" and here - 1e-6 <= p["src0"] < to:
                    to = p["src0"]
                elif key == "src0" and to < p["src1"] <= here + 1e-6:
                    to = p["src1"]
            lo, hi = sorted((float(new[i][key]), float(to)))
            if any(a < hi and lo < b for a, b in avoid):
                continue
            new[i][key] = round(float(to), 4)
        else:
            a, b = np.ceil(fix["out"][0] * fps - 1e-6) / fps, np.floor(fix["out"][1] * fps + 1e-6) / fps
            i = next((i for i, p in enumerate(new) if p["src0"] < b and a < p["src1"]), None)
            if i is None or b <= a or any(s0 < b - 0.5 / fps and a + 0.5 / fps < s1 for s0, s1 in hold):
                continue
            p = new[i]
            parts = [p | {"src1": round(float(a), 4)}, p | {"src0": round(float(b), 4)}]
            new[i : i + 1] = [q for q in parts if q["src1"] - q["src0"] >= 0.12]
        if new != pieces and new and ok(new):
            pieces = new
            made.append(fix)
    return pieces, made
