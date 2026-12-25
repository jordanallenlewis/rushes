"""Style match: how close a finished edit came to the measurable targets of its profile (``style.targets``).

A house style is partly taste and partly numbers: how often the edit cuts, how long a piece runs, how often the camera
punches in, how much of the runtime is B-roll, how many words a caption holds. ``style.targets`` pins those numbers
down; ``rushes style-match`` measures them on a run and scores each one, so a person (or the agent driving Rushes) can
see which part of the style the edit missed and which profile key moves it.

Everything is measured from the review pack (``rushes review-pack``): the edit's decisions with their output times. The
score is deterministic: the same pack and targets give the same numbers, whatever model made the decisions.

Per target: the error is ``|measured - value|``. Within ``tolerance`` the target scores 1; past it the score falls in a
straight line to 0 at three tolerances out. The run's score is the weighted mean of its targets' scores, 0-100. A
target whose metric could not be measured (the pack lacks the input it needs) is listed with ``measured: null`` and
left out of the mean.
"""

from __future__ import annotations

import statistics
from typing import Any

# metric -> (what it measures, the profile keys that move it)
METRICS: dict[str, tuple[str, tuple[str, ...]]] = {
    "runtime_s": ("output runtime in seconds", ("cut.max_pause", "cut.min_piece", "retakes.enabled")),
    "cuts_per_min": (
        "joins between kept pieces per minute of output",
        ("cut.max_cuts_per_min", "cut.max_pause", "cut.min_piece", "cut.min_gap"),
    ),
    "mean_piece_s": ("mean length of a kept piece in output seconds", ("cut.min_piece", "cut.max_pause", "cut.min_gap")),
    "zooms_per_min": (
        "camera moves (push-in, punch-in, Ken Burns) per minute",
        ("moves.max_per_min", "moves.min_gap_s", "moves.style", "moves.min_salience"),
    ),
    "broll_per_min": ("B-roll spans per minute", ("broll.max_per_min", "broll.min_gap_s", "broll.inserts")),
    "broll_share": ("share of the runtime under B-roll, 0-1", ("broll.max_per_min", "broll.inserts")),
    "graphics_per_min": ("graphics cards (titles, lower thirds, callouts, chapter cards) per minute", ("graphics.min_gap",)),
    "sfx_per_min": ("sound effects per minute", ("sound.sfx", "sound.sfx_max_per_min", "sound.sfx_on")),
    "music_share": (
        "share of the runtime with music under it, 0-1",
        ("sound.music", "sound.music_where", "audio.music", "audio.music_generate"),
    ),
    "caption_words_per_cue": ("mean words in one caption cue", ("captions.max_chars", "captions.lines", "captions.mode")),
    "median_piece_s": ("median length of a kept piece in output seconds", ("cut.min_piece", "cut.max_pause")),
    "lower_thirds_per_min": ("lower thirds per minute", ("graphics.lower_third",)),
    "chapters_per_10min": ("chapters per 10 minutes of output", ("plan.chapter_every",)),
    "face_share": ("share of the runtime in face beats (the speaker full frame over a screen recording), 0-1", ("layout.share",)),
    "trim_share": (
        "word-level trims cut (fillers, repeats, false starts) per minute",
        ("cut.fillers", "cut.repeats", "cut.false_starts"),
    ),
    "caption_chars_per_line": ("mean characters in one caption line", ("captions.max_chars",)),
}
ZOOM_KINDS = frozenset({"push-in", "punch-in", "ken-burns"})
FALLOFF = 3.0  # a target scores 0 at this many tolerances past its value
DEFAULT_TOLERANCE = 0.15  # share of the target value when a target gives no tolerance
MIN_TOLERANCE = 1e-6


def _span(e: dict) -> float:
    a, b = e.get("out0"), e.get("out1")
    if a is None or b is None:
        return 0.0
    return max(0.0, float(b) - float(a))


def _runtime(pack: dict) -> float:
    rt = pack.get("runtime")
    if rt:
        return float(rt)
    ends = [float(e["out1"]) for e in pack.get("cuts") or [] if e.get("out1") is not None]
    return max(ends, default=0.0)


def _fresh(entries: list[dict]) -> bool:
    """A stale stage output cannot establish counts or coverage for the current cut."""
    return not any(e.get("stale") for e in entries)


def measure(pack: dict) -> dict[str, float | None]:
    """Every metric of ``METRICS`` measured on a review pack; ``None`` when the pack lacks what it needs (no runtime, no
    kept piece, no caption cue, or ``work/graphics.json`` listed under the pack's ``missing``). Moves, B-roll, SFX
    and music a run did not make count as none. Stale sections are unmeasured."""
    runtime = _runtime(pack)
    missing = " ".join(str(m) for m in pack.get("missing") or [])
    out: dict[str, float | None] = dict.fromkeys(METRICS)
    if runtime <= 0:
        return out
    per_min = 60.0 / runtime
    cuts = [e for e in pack.get("cuts") or [] if e.get("out0") is not None]
    out["runtime_s"] = round(runtime, 3)
    if cuts:
        out["cuts_per_min"] = round((len(cuts) - 1) * per_min, 3)
        out["mean_piece_s"] = round(sum(_span(e) for e in cuts) / len(cuts), 3)
        out["median_piece_s"] = round(statistics.median(_span(e) for e in cuts), 3)
    chapters = pack.get("chapters") or []  # from the EDL, which every pack has: none is a count
    if _fresh(chapters):
        out["chapters_per_10min"] = round(len(chapters) * per_min * 10, 3)
    layout = [e for e in pack.get("layout") or [] if e.get("kind", "face") == "face"]
    if layout and _fresh(layout):  # no beats: the pack cannot tell "no face beats" from "no layout stage"
        out["face_share"] = round(min(1.0, sum(_span(e) for e in layout) / runtime), 4)
    trims = pack.get("trims") or []
    if (trims or any(str(i).endswith("trims.json") for i in pack.get("inputs") or [])) and _fresh(trims):
        out["trim_share"] = round(sum(1 for e in trims if e.get("action") == "cut") * per_min, 3)
    moves = pack.get("moves") or []
    if _fresh(moves):
        zooms = [e for e in moves if e.get("kind") in ZOOM_KINDS]
        out["zooms_per_min"] = round(len(zooms) * per_min, 3)
    broll = pack.get("broll") or []
    if _fresh(broll):
        out["broll_per_min"] = round(len(broll) * per_min, 3)
        out["broll_share"] = round(min(1.0, sum(_span(e) for e in broll) / runtime), 4)
    graphics = pack.get("graphics") or []
    if "work/graphics.json" not in missing and _fresh(graphics):
        out["graphics_per_min"] = round(len(graphics) * per_min, 3)
        out["lower_thirds_per_min"] = round(sum(1 for e in graphics if e.get("kind") == "lower_third") * per_min, 3)
    sound = pack.get("sound") or []
    sfx = [e for e in sound if e.get("kind") == "sfx"]
    if _fresh(sfx):
        out["sfx_per_min"] = round(len(sfx) * per_min, 3)
    music = [e for e in sound if e.get("kind") == "music"]
    if _fresh(music):
        duration = sum(_span(e) for e in music if e.get("choice") not in (None, "", "none"))
        out["music_share"] = round(min(1.0, duration / runtime), 4)
    captions = pack.get("captions") or []
    cues = [e for e in captions if e.get("text")]
    if cues and _fresh(captions):
        words = [len(str(e["text"]).split()) for e in cues]
        out["caption_words_per_cue"] = round(sum(words) / len(words), 3)
        rows = [len(ln.strip()) for e in cues for ln in str(e["text"]).split("\n") if ln.strip()]
        out["caption_chars_per_line"] = round(sum(rows) / len(rows), 3) if rows else None
    return out


def target_score(measured: float, value: float, tolerance: float) -> float:
    """1 within ``tolerance`` of ``value``, falling in a straight line to 0 at ``FALLOFF`` tolerances out."""
    tol = max(tolerance, MIN_TOLERANCE)
    err = abs(measured - value)
    if err <= tol:
        return 1.0
    return max(0.0, 1.0 - (err - tol) / ((FALLOFF - 1.0) * tol))


def _tolerance(t: dict) -> float:
    if t.get("tolerance") is not None:
        return float(t["tolerance"])
    return abs(float(t["value"])) * DEFAULT_TOLERANCE


def score(pack: dict, targets: dict[str, dict] | None) -> dict[str, Any]:
    """Score a review pack against ``style.targets``. Returns ``{"score", "targets", "measured", "unmeasured"}``:
    ``score`` 0-100 (``None`` with no measurable target), ``targets`` one row per target (metric, value, tolerance,
    weight, measured, error, score, direction: ``"lower"`` / ``"higher"`` when the edit should move that way, and the
    profile keys that move it), ``measured`` every metric, ``unmeasured`` the targets that could not be measured."""
    measured = measure(pack)
    rows, unmeasured = [], []
    total = weight_sum = 0.0
    for name, t in sorted((targets or {}).items()):
        if name not in METRICS:
            raise ValueError(f"style.targets: unknown metric {name!r}; known: {', '.join(METRICS)}")
        value, tol, weight = float(t["value"]), _tolerance(t), float(t.get("weight", 1.0))
        m = measured[name]
        row: dict[str, Any] = {
            "metric": name,
            "what": METRICS[name][0],
            "value": value,
            "tolerance": round(tol, 6),
            "weight": weight,
            "measured": m,
            "error": None,
            "score": None,
            "direction": None,
            "keys": list(METRICS[name][1]),
        }
        if m is None:
            unmeasured.append(name)
        else:
            s = target_score(m, value, tol)
            row["error"] = round(m - value, 4)
            row["score"] = round(s, 4)
            if abs(m - value) > tol:
                row["direction"] = "lower" if m > value else "higher"
            total += s * weight
            weight_sum += weight
        rows.append(row)
    overall = round(100.0 * total / weight_sum, 1) if weight_sum > 0 else None
    return {"score": overall, "targets": rows, "measured": measured, "unmeasured": unmeasured}


STABLE_POINTS = 5.0  # two runs of one take are stable when their scores are at most this many points apart


def stability(a: dict, b: dict, tolerance: float = STABLE_POINTS) -> dict[str, Any]:
    """Run-to-run stability of two scored runs of the same take (``score`` results): ``{scores, delta, tolerance,
    stable, metrics}``, ``metrics`` the measured difference per metric both runs measured. ``stable`` is None when
    either run has no score."""
    sa, sb = a.get("score"), b.get("score")
    delta = None if sa is None or sb is None else round(abs(sa - sb), 1)
    ma, mb = a.get("measured") or {}, b.get("measured") or {}
    metrics = {k: round(mb[k] - ma[k], 4) for k in METRICS if ma.get(k) is not None and mb.get(k) is not None}
    return {
        "scores": [sa, sb],
        "delta": delta,
        "tolerance": tolerance,
        "stable": None if delta is None else delta <= tolerance,
        "metrics": metrics,
    }


def text_report(result: dict) -> str:
    """A table for a person: score, then each target with what to change when it is off."""
    rows = result["targets"]
    if not rows:
        return "no style.targets are set, so there is nothing to score against (see docs/how-to/house-style.md)"
    head = "style match: " + ("n/a (nothing measurable)" if result["score"] is None else f"{result['score']:g}/100")
    lines = [head]
    for r in rows:
        if r["measured"] is None:
            lines.append(f"  {r['metric']}: target {r['value']:g}, not measured (the run has no input for it)")
            continue
        status = "ok" if r["direction"] is None else f"too {'high' if r['direction'] == 'lower' else 'low'}"
        line = f"  {r['metric']}: {r['measured']:g} (target {r['value']:g} +/- {r['tolerance']:g}) {status}"
        if r["direction"]:
            line += f"; adjust {', '.join(r['keys'])}"
        lines.append(line)
    if st := result.get("stability"):
        if st["stable"] is None:
            lines.append("stability: n/a (a run has no score)")
        else:
            verdict = "stable" if st["stable"] else "not stable"
            lines.append(
                f"stability: {st['scores'][0]:g} vs {st['scores'][1]:g}, {st['delta']:g} points apart ({verdict}, within {st['tolerance']:g})"
            )
    return "\n".join(lines)
