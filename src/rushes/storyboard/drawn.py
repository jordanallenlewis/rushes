"""The drawn scenes (#1048) of a storyboard, for its player: the parts' words in output time go through the same planner,
drawing and checks as the ``scenes`` stage, so a scene can be watched before anything is rendered.

A picture of numbers is drawn at the size of the film, above the strip of its captions and with its smallest text: what plays
here is what the build draws, and what the build would leave out is refused here with the same reason.

Invariants:
- The player gets every digit of a counter. Test: tests/test_numbers_preview.py::test_the_player_gets_the_exact_record_for_each_year
- The storyboard and the build draw, or refuse, the same picture of numbers. Test: tests/test_numbers_preview.py::test_the_storyboard_and_the_build_agree
- A scene follows its words when parts are cut or moved. Test: tests/test_scenes_storyboard.py::test_a_scene_follows_its_words
- No scene, and no trouble, where the style asks for none. Test: tests/test_scenes_storyboard.py::test_none_unless_asked_for
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..caption_band import band_of
from ..profiles import Profile, with_take_values
from ..scenes import make as M
from ..scenes import numbers, plan
from ..scenes import say as Y
from ..trims import is_filler
from ..util import log
from .board import spell
from .edits import resolve

FLOOR = 0.80  # a sketch of another shape than the film: its captions stand below this share of the height (upright: TALL_FLOOR)
TALL_FLOOR = 0.65
APART_S = 1e6


def visible_captions(profile: Profile, entries: dict) -> Profile | None:
    """The effective style for captions in the picture, or None when they are hidden."""
    keys = ("captions.mode", "captions.burn")
    values = {k: entries[f"profile/{k}"] for k in keys if f"profile/{k}" in entries}
    profile = with_take_values(profile, values, "edits.json")
    if (
        not profile.get("captions.burn", True)
        or profile.get("captions.mode") == "off"
        or "captions" in (profile.get("stages.skip") or [])
    ):
        return None
    return profile


def scenes_of(
    doc: dict, said: dict[str, dict], entries: dict[str, Any], profile: Any, first: dict, films: Any = None,
    take: Path | None = None, why: dict[str, str] | None = None,
) -> list[dict]:  # fmt: skip
    """``[{part, at, dur, score, film?, entry?}]``: each scene, ``at`` seconds into the part it starts in. ``films`` (`films`)
    is shown every scene and gives the film of the ones with made pictures: ``{key, at, dur}``. ``take``: where the tables of
    data pictures are; ``why`` gets the reason of each that cannot be drawn, by its entry."""
    why = {} if why is None else why
    rows = [{**v, "entry": k} for k, v in sorted(entries.items()) if k.startswith("scenes/")]
    on = bool(profile.get("scenes.enabled", False)) if profile is not None else False
    if profile is None or "scenes" in (profile.get("stages.skip") or []) or not (on or any("scene" in r for r in rows)):
        return []
    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    parts = [p for p in resolve(doc, said, entries)["parts"] if p["keep"]]
    words, took = _spoken(doc, said, parts)
    files = list(dict.fromkeys(beats[p["id"]]["at"]["file"] for p in parts))
    if len(files) > 1:
        # a row in the time of the whole take cannot be found here; one that names its recording can, on a clock on
        # which the recordings lie behind one another
        rows = [numbers.clock(r, APART_S * files.index(r["file"])) for r in rows if r.get("file") in files]
        took = [t + APART_S * files.index(f) for t, f in took]
    else:
        rows = [r for r in rows if r.get("file") in (None, *files)]
        took = [t for t, _ in took]
    size = (int(first.get("width") or 1920), int(first.get("height") or 1080))
    tall, fps = size[1] > size[0], float(first.get("fps") or 30.0)
    look = json.dumps(
        [profile.section("scenes"), profile.get("brand_values.accent_color") or "", M.chart_brand(profile)], sort_keys=True
    )
    film = (int(profile.get("render.width") or size[0]), int(profile.get("render.height") or size[1]))
    captions = visible_captions(profile, entries)
    band = band_of(captions, *film) if captions is not None else None
    strip, text_px = band.y if band else None, float(profile.get("qa.min_text_px") or 30.0)
    rate = float(profile.get("render.fps") or fps)
    alike = abs(film[0] / film[1] - size[0] / size[1]) < 0.01
    floor = strip if alike else (TALL_FLOOR if tall else FLOOR) if captions is not None else None
    out: list[dict] = []
    busy = _busy(beats, parts)
    try:
        found, left = M.plans(
            words, took, rows, busy, on, int(profile.get("scenes.most", 3)), float(profile.get("scenes.apart_s", 20.0)), take
        )  # fmt: skip
        why |= {r["entry"]: r["why"] for r in left if r.get("entry")}
    except Exception as e:  # noqa: BLE001 - the storyboard is worth more than its scenes
        log(f"storyboard: no drawn scenes ({type(e).__name__}: {e})")
        return []
    end = max((p["from"] + p["s"] for p in parts), default=0.0)
    for s in found:
        part = next((p for p in reversed(parts) if p["from"] <= s.t0 + 1e-6), None)
        if part is None:
            continue
        now = tuple((round(w.t0 - s.t0, 3), round(w.t1 - s.t0, 3), w.text) for w in words[s.i0 : s.i1 + 1])
        data = s.doc.get("data")
        frame = (size, floor) if data is None else (film, strip)
        score = _score(
            json.dumps(s.doc, sort_keys=True),
            now,
            round(min(s.t1, end) - s.t0, 3),
            look,
            *frame,
            text_px,
            fps if data is None else rate,
            *_table(take, data),
        )
        if isinstance(score, str):
            if s.entry:
                why[s.entry] = score
            continue
        at = round(s.t0 - part["from"], 3)
        row = {"part": part["id"], "at": at, "dur": round(score["frames"] / score["fps"], 3), "score": score}
        if data is not None:
            row["entry"] = s.entry
        elif films is not None:
            last = min([end, *(t for t in [*(b for b, _ in busy), *(o.t0 for o in found)] if t > s.t0 + 0.1)])
            mine = [Y.Word(a, b, t) for a, b, t in now]
            if got := films.of(
                s.doc, mine, size, t1=round(s.t1 - s.t0, 3), last=round(last - s.t0, 3), fps=fps, floor=floor, text_px=text_px
            ):  # fmt: skip
                row["film"] = {"key": got["key"], "at": round(at + got["at"], 3), "dur": round(got["dur"], 3)}
        out.append(row)
    return out


@lru_cache(maxsize=64)
def _score(
    doc: str, now: tuple, end: float, look: str, size: tuple[int, int], floor: float | None, text_px: float, fps: float,
    take: str = "", stamp: str = "",
) -> dict | str:  # fmt: skip
    """The score of one scene that starts at 0, or why there is none; kept while its words and its table (``stamp``) stay
    as they are."""
    words = [Y.Word(a, b, t) for a, b, t in now]
    scene = plan.Scene(0.0, end, 0, len(words) - 1, json.loads(doc), 0.0, "")
    cfg, accent, chart = json.loads(look)
    try:
        style = M.style_of(cfg, accent, chart if numbers.is_one(scene.doc) else None)
        score = M.make(scene, words, fps, end, style, size, floor, text_px, take=Path(take) if take else None).score
    except Exception as e:  # noqa: BLE001 - left out here as in the video
        log(f"storyboard: a drawn scene was left out ({e})")
        return str(e)[:400] or type(e).__name__
    return plain(score)


def _table(take: Path | None, data: dict | None) -> tuple[str, str]:
    """Where a data picture's table is and which one it is now."""
    if take is None or data is None:
        return "", ""
    try:
        return str(take), numbers.read(take, data).sha256
    except (numbers.T.BadTable, OSError):
        return str(take), ""


def plain(score: dict) -> dict:
    """The score as the page gets it: without what the drawing keeps beside it."""

    def clean(x: Any, exact: bool = False) -> Any:
        if isinstance(x, dict):
            return {k: clean(v, k == "value") for k, v in x.items() if not k.startswith("_")}
        if isinstance(x, (list, tuple)):
            return [clean(v, exact) for v in x]
        return round(x, 4) if isinstance(x, float) and not exact else x.item() if hasattr(x, "item") else x

    return clean(score)


def _spoken(doc: dict, said: dict[str, dict], parts: Sequence[dict]) -> tuple[list[Y.Word], list[tuple[float, str]]]:
    """The words in output time, and when each was said in which recording."""
    file = {b["id"]: b["at"]["file"] for b in [*doc["beats"], *doc["left_out"]]}
    spelling = {s["heard"]: s["write"] for s in doc.get("spelling", [])}
    words, took = [], []
    for p in parts:
        clock = p["from"]
        for a, b in p["spans"]:
            for text, t0, t1 in (said.get(p["id"]) or {}).get("words", []):
                if a <= (t0 + t1) / 2 < b and not is_filler(Y.bare(str(text))):  # no scene stands on an "um", as in the build
                    x = clock + max(t0, a) - a
                    words.append(Y.Word(x, max(x + 0.02, clock + min(t1, b) - a), spell(text, spelling)))
                    took.append((float(t0), file[p["id"]]))
            clock += b - a
    return words, took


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
