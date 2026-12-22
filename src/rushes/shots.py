"""A narration-led shot list: each script sentence mapped to the proof on screen, and the timeline it drives (rushes#541).

This is the deterministic core of the ``shots`` proposal: the shot-map format, the speech-led timing, the shot
timeline and its checks. Pure: sentences and a shot map in, a plan and problems out; no frames are read.

Shot map (``{"sentences": {"<sentence id>": [shot, ...]}, "keep_out": [[x, y, w, h], ...]}``), one or more shots per
sentence, in order:

- a recording shot ``{"id"?, "rush", "t", "region": [x, y, w, h], "highlight": [[x, y, w, h], ...], "mode": "hold" |
  "play", "word"?}``: the view ``region`` of recording ``rush`` (its pixels) at second ``t``, held as a still or played
  on from ``t``; ``word`` (the index of a word in the sentence) starts the shot there, else the sentence's own start or
  the even share after the shot before it; highlights fade in on that word;
- a card ``{"id"?, "card": {"kicker", "title", "sub"}}`` when no recording shows the fact;
- a callback ``{"ref": "<shot id>"}`` (a recap line showing an earlier proof shot again).

Timing (``retime``): the take follows the speech, not the recordings. Sentences keep their spoken length and the pause
between two is clamped to ``[gap_min, gap_max]``; a shot lasts until the next shot starts.

Joins (``timeline``): two shots in a row of one still (same ``rush`` and ``t``, both ``hold``) are one continuous
object, a camera ``move`` from the first view to the next; every other change is a ``dissolve`` of ``DISSOLVE_S``.

Checks (``check``): every sentence has a shot; a callback names an earlier shot; a shot's highlight lies inside its
view; no view overlaps a keep-out region; with a caption band, every highlight lies above it on the output frame.

Invariants:
- The timeline covers the speech without gaps or overlaps, in sentence order. Test: tests/test_shots.py::test_timeline_follows_the_speech
- Shots of one still join as a move, any other change dissolves. Test: tests/test_shots.py::test_same_still_is_a_move_other_cuts_dissolve
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DISSOLVE_S = 0.25  # a cut between two different pictures
GAP_MIN_S = 0.15  # the shortest pause kept between two sentences
GAP_MAX_S = 0.6  # and the longest
MODES = ("hold", "play")


@dataclass
class Shot:
    sentence: str
    index: int
    kind: str  # "rec", "card" or "ref"
    id: str | None = None
    rush: str | None = None
    t: float | None = None
    region: tuple[float, float, float, float] | None = None
    highlight: list[tuple[float, float, float, float]] = field(default_factory=list)
    mode: str = "hold"
    word: int | None = None
    card: dict[str, str] | None = None
    ref: str | None = None


def _box(value: Any, what: str) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"{what} must be [x, y, w, h]")
    x, y, w, h = (float(v) for v in value)
    if w <= 0 or h <= 0:
        raise ValueError(f"{what} must have a positive width and height")
    return x, y, w, h


def parse(doc: dict[str, Any]) -> list[Shot]:
    """The shots of a shot map, in sentence-map order. Raises ValueError naming the sentence and shot."""
    out: list[Shot] = []
    for sid, shots in (doc.get("sentences") or {}).items():
        if not isinstance(shots, list) or not shots:
            raise ValueError(f"sentence {sid}: needs a list of one or more shots")
        for k, raw in enumerate(shots):
            where = f"sentence {sid} shot {k}"
            if not isinstance(raw, dict):
                raise ValueError(f"{where}: a shot is a table")
            word = raw.get("word")
            common = {
                "sentence": str(sid),
                "index": k,
                "id": str(raw["id"]) if raw.get("id") is not None else None,
                "word": int(word) if word is not None else None,
            }
            if "ref" in raw:
                out.append(Shot(kind="ref", ref=str(raw["ref"]), **common))
            elif "card" in raw:
                card = raw["card"]
                if not isinstance(card, dict) or not str(card.get("title") or "").strip():
                    raise ValueError(f"{where}: a card needs a title")
                out.append(Shot(kind="card", card={k2: str(card.get(k2) or "") for k2 in ("kicker", "title", "sub")}, **common))
            else:
                if not raw.get("rush") or raw.get("t") is None:
                    raise ValueError(f"{where}: a recording shot needs rush and t (or use card or ref)")
                mode = str(raw.get("mode") or "hold")
                if mode not in MODES:
                    raise ValueError(f"{where}: mode must be hold or play")
                out.append(
                    Shot(
                        kind="rec",
                        rush=str(raw["rush"]),
                        t=float(raw["t"]),
                        region=_box(raw.get("region"), f"{where}: region"),
                        highlight=[_box(h, f"{where}: highlight") for h in raw.get("highlight") or []],
                        mode=mode,
                        **common,
                    )
                )
    ids = [s.id for s in out if s.id is not None]
    if len(ids) != len(set(ids)):
        raise ValueError("shot ids must be unique")
    return out


def retime(sentences: list[dict[str, Any]], gap_min: float = GAP_MIN_S, gap_max: float = GAP_MAX_S) -> list[dict[str, Any]]:
    """Each sentence's place on the speech-led timeline: ``{id, t0, t1, src_t0, offset}`` (output seconds, and the
    shift ``offset`` that maps its source time to output time). Sentence lengths are kept; pauses are clamped."""
    out: list[dict[str, Any]] = []
    cursor = 0.0
    previous_end: float | None = None
    for s in sentences:
        t0, t1 = float(s["t0"]), float(s["t1"])
        if previous_end is not None:
            cursor += min(max(t0 - previous_end, gap_min), gap_max)
        out.append(
            {"id": str(s["id"]), "t0": round(cursor, 6), "t1": round(cursor + t1 - t0, 6), "src_t0": t0, "offset": cursor - t0}
        )
        cursor += t1 - t0
        previous_end = t1
    return out


def _resolve(shots: list[Shot]) -> list[Shot]:
    by_id: dict[str, Shot] = {}
    out = []
    for s in shots:
        if s.kind == "ref":
            target = by_id.get(s.ref or "")
            if target is None:
                raise ValueError(f"sentence {s.sentence} shot {s.index}: callback {s.ref!r} names no earlier shot")
            s = Shot(**{**target.__dict__, "sentence": s.sentence, "index": s.index, "id": s.id, "word": s.word})
        if s.id is not None:
            by_id[s.id] = s
        out.append(s)
    return out


def timeline(
    sentences: list[dict[str, Any]],
    words: list[dict[str, Any]],
    shots: list[Shot],
    *,
    gap_min: float = GAP_MIN_S,
    gap_max: float = GAP_MAX_S,
) -> list[dict[str, Any]]:
    """The shot timeline on the speech: ``{sentence, t0, t1, shot, join, highlight_at}`` in output seconds. ``words``:
    the take's words (``i``, ``t0``) so a shot's ``word`` (counted from the sentence's first word) places it."""
    timed = {r["id"]: r for r in retime(sentences, gap_min, gap_max)}
    order = [str(s["id"]) for s in sentences]
    first_word = {str(s["id"]): int(s.get("w0", 0)) for s in sentences}
    at = {int(w["i"]): float(w["t0"]) for w in words if "i" in w}
    rank = {sid: n for n, sid in enumerate(order)}
    resolved = _resolve(sorted(shots, key=lambda s: (rank.get(s.sentence, len(rank)), s.index)))
    per: dict[str, list[Shot]] = {}
    for s in resolved:
        per.setdefault(s.sentence, []).append(s)
    segments: list[dict[str, Any]] = []
    for n, sid in enumerate(order):
        span = timed[sid]
        # a sentence's pictures run from its start to the next sentence's start (the pause belongs to it)
        end = timed[order[n + 1]]["t0"] if n + 1 < len(order) else span["t1"]
        mine = per.get(sid) or []
        starts = []
        for k, s in enumerate(mine):
            if k == 0:
                starts.append(span["t0"])
            elif s.word is not None and first_word[sid] + s.word in at:
                starts.append(max(starts[-1], at[first_word[sid] + s.word] + span["offset"]))
            else:
                starts.append(starts[-1] + (end - starts[-1]) / (len(mine) - k + 1))
        for k, s in enumerate(mine):
            t1 = starts[k + 1] if k + 1 < len(mine) else end
            word_t = at.get(first_word[sid] + s.word) if s.word is not None else None
            highlight_at = max(starts[k], word_t + span["offset"]) if word_t is not None else starts[k]
            segments.append(
                {
                    "sentence": sid,
                    "t0": round(starts[k], 6),
                    "t1": round(t1, 6),
                    "shot": s,
                    "highlight_at": round(highlight_at, 6),
                }
            )
    for k, seg in enumerate(segments):
        prev = segments[k - 1]["shot"] if k else None
        cur = seg["shot"]
        same_still = (
            prev is not None
            and prev.kind == cur.kind == "rec"
            and prev.mode == cur.mode == "hold"
            and prev.rush == cur.rush
            and prev.t == cur.t
        )
        seg["join"] = None if prev is None else ("move" if same_still else "dissolve")
        seg["join_s"] = 0.0 if seg["join"] in (None, "move") else DISSOLVE_S
    return segments


def _inside(inner: tuple[float, float, float, float], outer: tuple[float, float, float, float]) -> bool:
    return (
        inner[0] >= outer[0]
        and inner[1] >= outer[1]
        and inner[0] + inner[2] <= outer[0] + outer[2]
        and inner[1] + inner[3] <= outer[1] + outer[3]
    )


def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def check(
    sentences: list[dict[str, Any]],
    doc: dict[str, Any],
    *,
    output_h: int | None = None,
    band_top: float | None = None,
) -> list[dict[str, Any]]:
    """Problems with a shot map: ``{check, sentence, shot?, detail}``. Empty: every sentence is proved. ``band_top``
    (output pixels, frame ``output_h`` tall): the caption band's top edge, which highlights must stay above."""
    problems: list[dict[str, Any]] = []
    try:
        shots = parse(doc)
    except ValueError as e:
        return [{"check": "format", "sentence": None, "detail": str(e)}]
    have = {s.sentence for s in shots}
    for s in sentences:
        if str(s["id"]) not in have:
            problems.append({"check": "unproved", "sentence": str(s["id"]), "detail": f"no shot for: {s.get('text', '')}"})
    order = {str(s["id"]): n for n, s in enumerate(sentences)}
    shots = sorted(shots, key=lambda s: (order.get(s.sentence, len(order)), s.index))
    try:
        resolved = _resolve(shots)
    except ValueError as e:
        return [*problems, {"check": "callback", "sentence": None, "detail": str(e)}]
    keep_out = [_box(b, "keep_out") for b in doc.get("keep_out") or []]
    for s in resolved:
        if s.kind != "rec" or s.region is None:
            continue
        where = {"sentence": s.sentence, "shot": s.index}
        for h in s.highlight:
            if not _inside(h, s.region):
                problems.append(
                    {"check": "highlight_outside", **where, "detail": f"highlight {list(h)} is not inside view {list(s.region)}"}
                )
            elif band_top is not None and output_h:
                bottom = (h[1] + h[3] - s.region[1]) * output_h / s.region[3]
                if bottom > band_top:
                    problems.append(
                        {
                            "check": "under_captions",
                            **where,
                            "detail": f"highlight ends {bottom:.0f} px down, the caption band starts at {band_top:.0f}",
                        }
                    )
        for box in keep_out:
            if _overlaps(s.region, box):
                problems.append({"check": "keep_out", **where, "detail": f"view {list(s.region)} overlaps keep-out {list(box)}"})
    return problems
