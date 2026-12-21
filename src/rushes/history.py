"""What each turn made (#42): ``<run>/history.json`` (``rushes.history/1``), one entry per run that changed the
outputs, with a short past-tense summary and a card per output (the main cut, each vertical cut, the thumbnails).

``record`` runs after a run that ended well (``rushes run``). It compares the outputs with the last turn's (each file's
size and modification time); unchanged outputs make no turn. A card's duration and size are read from what the stages
wrote (``out/master.json`` runtime and size, ``out/shorts.json`` length and crop, the thumbnail image's own header),
never estimated; the aspect is that size reduced. A turn names its run (the event stream's run id), the stages that
ran (``done`` events that were not cache hits) and the review-pack decision ids the feedback applied since the last
turn (``feedback_log.json``), so a card links back to why it changed.

Invariants:

- A summary is at most two sentences, in the past tense, built from the record (never a model's words).
- ``record`` never fails a run: an output it cannot read is left off its card's figures, not raised.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

FILE = "history.json"
MAX_TURNS = 500


def _aspect(w: int | None, h: int | None) -> str | None:
    if not w or not h:
        return None
    g = math.gcd(int(w), int(h))
    return f"{int(w) // g}:{int(h) // g}"


def _jload(p: Path) -> Any:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _image_size(p: Path) -> tuple[int | None, int | None]:
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(p) as im:  # reads the header only
            return im.size
    except Exception:  # noqa: BLE001 - a card without a size, never a failed run
        return None, None


def _stamp(p: Path) -> list[int] | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return [st.st_size, st.st_mtime_ns]


def outputs(run: Path) -> list[dict]:
    """A card per output in ``<run>/out``: ``{kind, label, path, duration_s, width, height, aspect, stamp}``."""
    out = Path(run) / "out"
    cards: list[dict] = []
    master = out / "master.mp4"
    if master.is_file():
        m = _jload(out / "master.json") or {}
        w, h = m.get("width"), m.get("height")
        dur = m.get("runtime")
        cards.append({"kind": "main", "label": "Main cut", "path": "out/master.mp4", "duration_s": dur, "width": w, "height": h})
    shorts = _jload(out / "shorts.json") or {}
    for i, s in enumerate(shorts.get("items") or [] if isinstance(shorts, dict) else []):
        f = out / str(s.get("file") or "")
        if not s.get("file") or not f.is_file() or f.parent != out:
            continue
        size = (s.get("crop") or {}).get("size") or [None, None]
        w, h = (size + [None, None])[:2] if isinstance(size, list) else (None, None)
        dur = s.get("dur") if s.get("dur") is not None else (s["t1"] - s["t0"] if "t0" in s and "t1" in s else None)
        cards.append(
            {
                "kind": "vertical",
                "label": f"Vertical cut {i + 1}",
                "path": f"out/{f.name}",
                "duration_s": dur,
                "width": w,
                "height": h,
            }
        )
    thumbs = sorted(out.glob("thumbnail_*.*"), key=lambda p: (len(p.name), p.name)) if out.is_dir() else []
    for i, f in enumerate(p for p in thumbs if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")):
        w, h = _image_size(f)
        cards.append(
            {
                "kind": "thumbnail",
                "label": f"Thumbnail {i + 1}",
                "path": f"out/{f.name}",
                "duration_s": None,
                "width": w,
                "height": h,
            }
        )
    for c in cards:
        if isinstance(c["duration_s"], (int, float)):
            c["duration_s"] = round(float(c["duration_s"]), 3)
        else:
            c["duration_s"] = None
        c["aspect"] = _aspect(c["width"], c["height"])
        c["stamp"] = _stamp(Path(run) / c["path"])
    return cards


def _events(run: Path) -> tuple[str | None, list[str]]:
    """The run id of ``work/events.ndjson`` and the stages that ran in it (done, not a cache hit), in order."""
    run_id, ran = None, []
    try:
        lines = (Path(run) / "work" / "events.ndjson").read_text().splitlines()
    except OSError:
        return None, []
    for line in lines:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "run_start":
            run_id, ran = ev.get("run"), []
        elif ev.get("type") == "done" and ev.get("cache") == "miss" and ev.get("stage"):
            ran.append(ev["stage"])
    return run_id, ran


def _counted(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def summary(turn: dict, first: bool) -> str:
    """At most two sentences, past tense: what was applied and re-made, then what came out."""
    ran, decisions = turn["stages"], turn["decisions"]
    if first:
        one = "Made the first version."
    elif decisions:
        one = (
            f"Applied {_counted(len(decisions), 'change', 'changes')} and re-ran from {ran[0]}."
            if ran
            else (f"Applied {_counted(len(decisions), 'change', 'changes')}.")
        )
    else:
        one = f"Re-ran from {ran[0]}." if ran else "Updated the outputs."
    kinds = [c["kind"] for c in turn["outputs"]]
    parts = []
    if "main" in kinds:
        main = next(c for c in turn["outputs"] if c["kind"] == "main")
        parts.append("the main cut" + (f" ({_dur(main['duration_s'])})" if main["duration_s"] is not None else ""))
    if kinds.count("vertical"):
        parts.append(_counted(kinds.count("vertical"), "vertical cut", "vertical cuts"))
    if kinds.count("thumbnail"):
        parts.append(_counted(kinds.count("thumbnail"), "thumbnail", "thumbnails"))
    if not parts:
        return one
    listed = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return f"{one} Rendered {listed}."


def _dur(s: float) -> str:
    m, sec = divmod(round(s), 60)
    return f"{m}:{sec:02d}"


def load(run: Path) -> dict:
    from .artifacts import read_artifact  # noqa: PLC0415

    p = Path(run) / FILE
    if not p.is_file():
        return {"schema": "rushes.history/1", "turns": []}
    return read_artifact(p, "history")


def record(run: Path) -> dict | None:
    """Append the turn the last run made, when its outputs differ from the last turn's. Returns it, else None."""
    from .artifacts import read_artifact, write_artifact  # noqa: PLC0415
    from .util import now  # noqa: PLC0415

    run = Path(run)
    cards = outputs(run)
    if not cards:
        return None
    doc = load(run)
    turns = list(doc["turns"])
    last = turns[-1] if turns else None
    if last and [(c["path"], c["stamp"]) for c in last["outputs"]] == [(c["path"], c["stamp"]) for c in cards]:
        return None
    run_id, ran = _events(run)
    lp = run / "feedback_log.json"
    try:
        applied = read_artifact(lp, "feedback_log").get("applied") or [] if lp.is_file() else []
    except Exception:  # noqa: BLE001 - a broken log leaves the decisions off, never fails the run
        applied = []
    since = int(last.get("log_n", 0)) if last else 0
    decisions = list(dict.fromkeys(str(a["id"]) for a in applied[since:] if ":" in str(a.get("id", ""))))
    turn = {"n": (last["n"] + 1) if last else 1, "run": run_id, "at": now(), "stages": ran, "decisions": decisions}
    turn |= {"outputs": cards, "log_n": len(applied)}
    turn["summary"] = summary(turn, first=last is None)
    write_artifact(run / FILE, "history", {"turns": [*turns, turn][-MAX_TURNS:]})
    return turn
