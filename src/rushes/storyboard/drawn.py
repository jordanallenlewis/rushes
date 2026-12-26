"""The drawn scenes (#1048) of a storyboard, for its player: the parts' words in output time go through the same planner,
drawing and checks as the ``scenes`` stage, so a scene can be watched before anything is rendered.

Invariants:
- A scene follows its words when parts are cut or moved. Test: tests/test_scenes_storyboard.py::test_a_scene_follows_its_words
- No scene, and no trouble, where the style asks for none. Test: tests/test_scenes_storyboard.py::test_none_unless_asked_for
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from ..scenes import make as M
from ..scenes import plan
from ..scenes import say as Y
from ..util import log
from . import scripted
from .board import spell
from .edits import resolve

FLOOR = 0.80  # the player's captions stand below this share of the height (upright: TALL_FLOOR)
TALL_FLOOR = 0.65


def scenes_of(
    doc: dict, said: dict[str, dict], entries: dict[str, Any], profile: Any, first: dict, captions: bool, films: Any = None,
    take: Any = None,
) -> list[dict]:  # fmt: skip
    """``[{part, at, dur, score, film?}]``: each scene, ``at`` seconds into the part it starts in. ``films`` (`films`) is
    shown every scene and gives the film of the ones with made pictures: ``{key, at, dur}``. ``take``: the project's
    folder, whose script (`scripted`) may say what is drawn."""
    rows = [v for k, v in sorted(entries.items()) if k.startswith("scenes/")]
    on = bool(profile.get("scenes.enabled", False)) if profile is not None else False
    if profile is None or "scenes" in (profile.get("stages.skip") or []) or not (on or any("scene" in r for r in rows)):
        return []
    written = scripted.of(take) if on and take is not None else None
    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    parts = [p for p in resolve(doc, said, entries)["parts"] if p["keep"]]
    words, took, files = _spoken(doc, said, parts)
    if written and (starts := scripted.starts(take)):
        took = [t + starts.get(f, 0.0) for t, f in zip(took, files)]
    elif len({beats[p["id"]]["at"]["file"] for p in parts}) > 1:
        rows = []  # written in the time of the whole take, which the parts of several recordings do not have
    size = (int(first.get("width") or 1920), int(first.get("height") or 1080))
    tall, fps = size[1] > size[0], float(first.get("fps") or 30.0)
    look = json.dumps([profile.section("scenes"), profile.get("brand_values.accent_color") or ""], sort_keys=True)
    floor = (TALL_FLOOR if tall else FLOOR) if captions else None
    out: list[dict] = []
    busy = _busy(beats, parts)
    end = max((p["from"] + p["s"] for p in parts), default=0.0)

    def score_of(s: plan.Scene) -> dict | None:
        now = tuple((round(w.t0 - s.t0, 3), round(w.t1 - s.t0, 3), w.text) for w in words[s.i0 : s.i1 + 1])
        return _score(json.dumps(s.doc, sort_keys=True), now, round(min(s.t1, end) - s.t0, 3), look, size, fps, floor)

    try:
        lines = []
        if written:
            lines = scripted.scenes(
                written, words, files, end, busy, lambda s: score_of(s) is not None, [p["from"] for p in parts]
            )
        found, _ = M.plans(
            words, took, rows, busy, on and not written, int(profile.get("scenes.most", 3)),
            float(profile.get("scenes.apart_s", 20.0)), lines,
        )  # fmt: skip
    except Exception as e:  # noqa: BLE001 - the storyboard is worth more than its scenes
        log(f"storyboard: no drawn scenes ({type(e).__name__}: {e})")
        return []
    for s in found:
        part = next((p for p in reversed(parts) if p["from"] <= s.t0 + 1e-6), None)
        if part is None:
            continue
        now = tuple((round(w.t0 - s.t0, 3), round(w.t1 - s.t0, 3), w.text) for w in words[s.i0 : s.i1 + 1])
        score = score_of(s)
        if score is None:
            continue
        at = round(s.t0 - part["from"], 3)
        row = {"part": part["id"], "at": at, "dur": round(score["frames"] / fps, 3), "score": score}
        if films is not None:
            last = min([end, *(t for t in [*(b for b, _ in busy), *(o.t0 for o in found)] if t > s.t0 + 0.1)])
            mine = [Y.Word(a, b, t) for a, b, t in now]
            if film := films.of(s.doc, mine, size, t1=round(s.t1 - s.t0, 3), last=round(last - s.t0, 3), fps=fps, floor=floor):
                row["film"] = {"key": film["key"], "at": round(at + film["at"], 3), "dur": round(film["dur"], 3)}
        out.append(row)
    return out


@lru_cache(maxsize=64)
def _score(doc: str, now: tuple, end: float, look: str, size: tuple[int, int], fps: float, floor: float | None) -> dict | None:
    """The score of one scene that starts at 0, kept while its words stay as they are."""
    words = [Y.Word(a, b, t) for a, b, t in now]
    scene = plan.Scene(0.0, end, 0, len(words) - 1, json.loads(doc), 0.0, "")
    cfg, accent = json.loads(look)
    try:
        score = M.make(scene, words, fps, end, M.style_of(cfg, accent), size, floor).score
    except Exception as e:  # noqa: BLE001 - left out here as in the video
        log(f"storyboard: a drawn scene was left out ({e})")
        return None
    return plain(score)


def plain(score: dict) -> dict:
    """The score as the page gets it: without what the drawing keeps beside it."""

    def clean(x: Any) -> Any:
        if isinstance(x, dict):
            return {k: clean(v) for k, v in x.items() if not k.startswith("_")}
        if isinstance(x, (list, tuple)):
            return [clean(v) for v in x]
        return round(x, 4) if isinstance(x, float) else x.item() if hasattr(x, "item") else x

    return clean(score)


def _spoken(doc: dict, said: dict[str, dict], parts: Sequence[dict]) -> tuple[list[Y.Word], list[float], list[str]]:
    """The words in the time of the video, when each was said in its recording, and which recording that is."""
    spelling = {s["heard"]: s["write"] for s in doc.get("spelling", [])}
    file_of = {b["id"]: b["at"]["file"] for b in [*doc["beats"], *doc["left_out"]]}
    words, took, files = [], [], []
    for p in parts:
        clock = p["from"]
        for a, b in p["spans"]:
            for text, t0, t1 in (said.get(p["id"]) or {}).get("words", []):
                if a <= (t0 + t1) / 2 < b:
                    x = clock + max(t0, a) - a
                    words.append(Y.Word(x, max(x + 0.02, clock + min(t1, b) - a), spell(text, spelling)))
                    took.append(float(t0))
                    files.append(file_of[p["id"]])
            clock += b - a
    return words, took, files


def _busy(beats: dict[str, dict], parts: Sequence[dict]) -> list[tuple[float, float]]:
    """Where a part shows a clip or a card of its own."""
    out = []
    for p in parts:
        b = beats[p["id"]]
        seen = b.get("seen") or {}
        if seen.get("kind") in ("clip", "still", "screen", "missing") and (
            seen.get("file") != b["at"]["file"] or seen.get("more")
        ):
            out.append((p["from"], p["from"] + p["s"]))
        elif b.get("cards"):
            whole = any(c["kind"] == "end-card" for c in b["cards"])
            out.append((p["from"], p["from"] + (p["s"] if whole else min(p["s"], 3.5))))
    return out
