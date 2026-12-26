"""The transitions of an edit for the review pack (rushes#394): how each join looks, with an id a person can answer.

A join is where one picture gives way to the next: a cut inside the recording (``cut``, or ``chapter`` where a chapter
starts on it), the way into and out of a clip over the voice (``broll_in``, ``broll_out``) and of the presenter's full
frame (``layout_in``, ``layout_out``), and the edges of the intro and outro (``bumper``: one answer for all of them,
because the render joins them all alike). What is listed is what the stages drew, read from their own files.

Rejecting one makes it a straight cut, changing one gives it another ``style`` or ``duration_s`` (``rushes.feedback``).

Invariants:

- The id depends on the take time of the join only, never on its style or its place in the list. Test: tests/test_review_transitions.py::test_an_id_survives_another_style
- A join nobody sees (a cut under a clip that fills the frame, a clip that cuts straight to the next one) is not listed. Test: tests/test_review_transitions.py::test_a_hidden_cut_is_not_listed
- Where the intro plays between two pieces there is no cut to answer: the edges of the intro are the ``bumper``. Test: tests/test_review_transitions.py::test_the_place_of_the_intro_is_no_cut
"""

from __future__ import annotations

from .decision_id import ms
from .join_style import apart, chapter_cuts

CLIP_STYLES = ("none", "dissolve", "dip", "whip", "zoom", "slide")
PLAIN_STYLES = ("none", "dissolve")
STYLES: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("cut", "chapter", "layout_in", "layout_out", "bumper"), PLAIN_STYLES),
    **dict.fromkeys(("broll_in", "broll_out"), CLIP_STYLES),
}
LONGEST_S = {"cut": 1.0, "chapter": 1.0, "bumper": 1.0}  # the others: 2 s
KIND = {"layout_in": "layout", "layout_out": "layout"}  # the entry of [transitions] each goes by, where it is not its name


def longest_s(join: str) -> float:
    return LONGEST_S.get(join, 2.0)


def place(e: dict) -> dict:
    """Which join of the edit a transition of the pack is: the fields its entry in ``edits.json`` is found by."""
    where = {"join": "cut" if e["join"] == "chapter" else e["join"], "t": round(float(e["src"]), 3)}
    where |= {k: str(e[k]) for k in ("rush", "insert") if k in e}
    return where | ({"cold_open": True} if e.get("cold_open") else {})


def same_join(x: dict, where: dict) -> bool:
    return ms(float(x["t"])) == ms(float(where["t"])) and all(
        x.get(k) == where.get(k) for k in ("join", "rush", "insert", "cold_open")
    )


def said(e: dict, edits: dict | None) -> dict:
    """``{style, duration_s}`` (what is given of it) that ``edits.json`` says about a transition of the pack."""
    ed = edits or {}
    if e["join"] == "bumper":
        row = (ed.get("profile") or {}).get("transitions.bumper") or {}
    else:
        row = next((x for x in ed.get("transitions") or [] if same_join(x, place(e))), {})
    return {k: row[k] for k in ("style", "duration_s") if k in row}


def not_drawn_yet(rows: list[dict], edits: dict | None, fps: float, drawn: list[dict] | None = None) -> None:
    """Give each transition of the pack that was answered since it was drawn what the answer was (``asked``). ``drawn``: the
    entries the stages had read when they drew: what they made of one, a straight cut where a dissolve would show the speaker
    twice, is how it looks."""
    for e in rows:
        want = said(e, edits)
        if not want or (e["join"] != "bumper" and said(e, {"transitions": drawn or []}) == want):
            continue
        same = want.get("style", e["style"]) == e["style"]
        if same and (e["style"] == "none" or abs(want.get("duration_s", e["duration_s"]) - e["duration_s"]) <= 1 / fps):
            continue
        e["asked"] = {"style": e["style"], **want}


def _row(join: str, key: list, out: float, style: str, secs: float, reason: str, **more: object) -> dict:
    secs = 0.0 if style == "none" else round(float(secs), 3)
    return {"join": join, "key": key, "out": round(float(out), 6), "style": style, "duration_s": secs, "reason": reason, **more}


def cuts(pieces: list[dict], chapters: list[dict], moves: dict | None, fps: float) -> list[dict]:
    """The cuts between two kept pieces."""
    drawn = {int(d["f"]): d for d in (moves or {}).get("dissolves") or []}
    said = {int(c["f"]): c for c in (moves or {}).get("cuts") or []}
    starts = chapter_cuts(pieces, chapters)
    out = []
    for k, p in enumerate(pieces[1:], 1):
        if apart(pieces, k):
            continue
        f, src, rush = int(p["f0"]), float(p["src0"]), str(p.get("rush", "main"))
        c, d = said.get(f) or {}, drawn.get(f)
        why = str(c.get("exempt") or "")
        if d is None and why.startswith("hidden under"):
            continue
        chapter = k in starts
        if why == "chapter start" and not chapter:  # the camera plan holds still for a chapter anywhere in the piece
            why = "a straight cut"
        copy = bool(p.get("cold_open"))
        key = ["cut", rush, ms(src), *(["cold_open"] if copy else [])]
        where = {"rush": rush, "src": round(src, 6), **({"cold_open": True} if copy else {})}
        if d is not None:
            style, secs, why, ref = "dissolve", int(d["frames"]) / fps, str(d["reason"]), str(d["id"])
        else:
            style, secs, ref = "none", 0.0, ""
            why = why or ("the framing changes on this cut" if c else "a straight cut")
        out.append(_row("chapter" if chapter else "cut", key, p["out0"], style, secs, why, **where, ref=ref))
    return out


def clips(spans: list[dict], fps: float, runtime: float) -> list[dict]:
    """Into and out of each clip over the voice."""
    out = []
    for s in spans:
        for side, at in (("in", "out0"), ("out", "out1")):
            edge = int(s["f0"]) <= 0 if side == "in" else int(s["f1"]) >= round(runtime * fps)
            if s.get(f"join_{side}") or edge:
                continue
            secs = float(s.get(f"fade_{side}", s.get("fade") or 0.0) or 0.0)
            style = (s.get("styles") or {}).get(side) or ("dissolve" if secs > 0 else "none")
            why = f"{'into' if side == 'in' else 'out of'} {s['insert']}"
            key = [f"broll_{side}", str(s["insert"]), ms(float(s["src"]))]
            more = {"insert": str(s["insert"]), "src": round(float(s["src"]), 6), "ref": str(s.get("id", ""))}
            out.append(_row(f"broll_{side}", key, s[at], style, secs, why, **more))
    return out


def beats(appearances: list[dict], fps: float, runtime: float) -> list[dict]:
    """Into and out of the presenter's full frame."""
    out = []
    for a in appearances:
        fade, frames = a.get("fade") or [0.0, 0.0], a.get("transition_frames") or [0, 0]
        for n, side in enumerate(("in", "out")):
            if (int(a["f0"]) <= 0) if n == 0 else (int(a["f1"]) >= round(runtime * fps)):
                continue
            secs = float(fade[n]) or int(frames[n]) / fps
            why = "to the presenter" if n == 0 else "back to the screen"
            key = [f"layout_{side}", ms(float(a["src"]))]
            more = {"src": round(float(a["src"]), 6), "ref": str(a.get("id", ""))}
            out.append(
                _row(f"layout_{side}", key, a["out1" if n else "out0"], "dissolve" if secs > 0 else "none", secs, why, **more)
            )
    return out


def bumpers(master: dict | None) -> list[dict]:
    """The edges of the intro and the outro, when the finished video has one."""
    m = master or {}
    if "bumper_transition_s" not in m or int(m.get("bumper_frames") or 0) <= int(m.get("tail_pad_frames") or 0):
        return []
    secs = float(m["bumper_transition_s"] or 0.0)
    why = "between the intro or the outro and the video"
    return [_row("bumper", ["bumper"], 0.0, "dissolve" if secs > 0 else "none", secs, why, src=None, ref="")]


def listed(
    edl: dict, fps: float, moves: dict | None, spans: list[dict] | None, appearances: list[dict] | None, master: dict | None
) -> list[dict]:
    """Every join of the edit a viewer sees, in the order they play."""
    runtime = float(edl.get("runtime") or 0.0)
    rows = cuts(edl["pieces"], edl.get("chapters") or [], moves, fps)
    rows += clips(spans or [], fps, runtime) + beats(appearances or [], fps, runtime)
    return bumpers(master) + sorted(rows, key=lambda r: (r["out"], r["join"]))
