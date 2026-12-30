"""The storyboard as the steps will really make it: asked before anybody approves it (#1326).

``as_made`` takes the proposal with its edits and changes what no step can do and the storyboard alone decides, by the rule
of the step that does it. Each change is said in ``adapted`` as ``{id, what}``, and what is approved is the changed storyboard.
What depends on the finished cut or on the picture (room for a card, a camera move, a dissolve) its step finds out: it is
noted, or asked about (``approve.Gate``). An approval is never compared with what comes out here (``approve.asked_of``).

Invariants:
- Pictures, joins between them, chapters and the texts of cards that come out are placed by the steps. Test: tests/test_as_made.py::test_the_steps_place_every_board
- What is changed is said, and a second look changes nothing. Test: tests/test_as_made.py::test_every_change_is_said_once
- Only a picture right after another one loses its fade. Test: tests/test_as_made.py::test_a_picture_over_the_speaker_keeps_its_fade
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ..contract import RushesError
from ..lint import chapters_that_fit
from . import approve, bind, edits, follow, large_type
from .strategy import clip

# The cut starts and ends a part up to this much beside the storyboard's own times: nothing is left standing on the edge.
SLACK_S = 0.25
APART_S = 1e6  # one part of the recording can play twice: each has a stretch of the clock for itself


def as_made(
    doc: dict, entries: dict[str, Any], said: dict[str, dict], profile: Any, length: Callable[[str], float | None], first: dict,
    take: Path,
) -> dict:  # fmt: skip
    """``doc`` with what cannot be made taken out or changed. ``length``: a file -> its seconds, None when nobody knows;
    ``first``: the first recording (its size and frame rate)."""
    parts = [r for r in edits.resolve(doc, said, entries)["parts"] if r["keep"]]
    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    told: list[dict] = []
    say = lambda p, what: told.append({"id": p["id"], "what": f"Part {p['n']}: {what}"})  # noqa: E731
    ctx = large_type._ctx(profile)  # noqa: SLF001
    fps = float(profile.get("render.fps") or first.get("fps") or 30.0)
    spans = _pictures(parts, beats, length, fps, say)
    _cards(parts, beats, ctx, say)
    more = _title(doc, entries, ctx, told)
    if "chapters" in doc:
        more["chapters"] = _chapters(doc["chapters"], parts, beats, said, ctx, say, told)
    more["laid"] = laid(spans, fps)
    out = {**doc, **more, "beats": [beats[b["id"]] for b in doc["beats"]], "left_out": [beats[b["id"]] for b in doc["left_out"]]}
    if undrawn := _numbers(out, entries, said, profile, first, take, parts, say):
        out["undrawn"] = undrawn
    return out | ({"adapted": [r for k, r in enumerate(told) if r not in told[:k]]} if told else {})


def laid(spans: list[dict], fps: float) -> list[dict]:
    """Where each picture lands on the clock of the video and which stretch of its file plays there."""
    at = lambda s, f: {"at": s["out0"], "end": s["out1"], "from": f, "to": f + s["out1"] - s["out0"]}  # noqa: E731
    return [{"part": s["part"], **{k: edits.r3(v) for k, v in at(s, s["clip_f0"] / fps).items()}} for s in spans]


def _pictures(parts: list[dict], beats: dict[str, dict], length: Callable, fps: float, say: Callable) -> list[dict]:
    """The pictures laid over the parts, by the rule of the step that lays them (``follow.pictures``)."""
    pieces, f = [], 0
    for k, p in enumerate(parts):
        for a, b in p["spans"]:
            pieces.append({"src0": k * APART_S + a, "src1": k * APART_S + b, "f0": f, "f1": f + max(1, round((b - a) * fps))})
            f = pieces[-1]["f1"]
    clock = follow.Clock(pieces, [], fps)
    while True:
        shown = lambda p: beats[p["id"]].get("seen") or {"kind": "speaker"}  # noqa: E731
        seen, asks = [{"id": p["id"], "seen": shown(p), "join": p["join"], "seconds": p["s"]} for p in parts], []
        for k, p in enumerate(parts):
            place = {"words": [], "spans": [[k * APART_S + a, k * APART_S + b] for a, b in p["spans"]]}
            at = {t: k * APART_S + t for s in bind._shown(seen[k]) if (t := (s.get("start") or {}).get("t")) is not None}  # noqa: SLF001
            asks += [{**a, **place, "k": k} for a in bind.pictures_of(seen, k, at)]
        files = {a["show"]["file"] for a in asks}
        frames = {n: math.floor(s * fps) if (s := length(n)) is not None else math.inf for n in files}
        spans, wrong, _ = follow.pictures(asks, clock, frames, [], [], layout="", floor_s=0, spare=SLACK_S)
        lasts = {s["ask"]: edits.r3(min(s["f1"] - s["f0"], s["clip_f1"] - s["clip_f0"]) / fps) for s in spans}
        # one that is long enough only because it runs up to the next one, or whose file ends when the part plays a moment
        # longer (``follow.clip_start`` begins it a little earlier), keeps the length here
        rows = [(a["key"], a["show"]["hold"], lasts.get(a["key"], 0.0), a["show"]["from"], a["show"]["file"]) for a in asks]
        over = [at + min(hold, last + 2 * SLACK_S) - frames[name] / fps for _, hold, last, at, name in rows]
        ends = {r[0] for r, x in zip(rows, over) if r[1] > r[2] + 1e-3 and x > min(r[3], follow.HOLD_SLACK_S) + 1e-3}
        other = {key for key, hold, last, *_ in rows if hold < min(follow.MIN_S + 1 / fps, last - 1e-3)} | ends | wrong.keys()
        if not other:
            break
        for k in sorted({a["k"] for a in asks if a["key"] in other}):
            p, own, done = parts[k], [], set()
            for s, key in zip(bind._shown(seen[k]), [a["key"] for a in asks if a["k"] == k]):  # noqa: SLF001
                stays = key in lasts and key not in done  # the same one twice at one moment is shown once
                if key in wrong:
                    say(p, wrong[key] + (". It shows for as long as it is." if stays else ". It is left out."))
                if stays or key not in wrong:
                    own.append(s | {"hold": lasts[key]} if key in other else s)
                done.add(key)
            beats[p["id"]] = {**beats[p["id"]], "seen": edits.over(edits.filmed(beats[p["id"]]["seen"]), own)}
    last, first = {s["part"]: s for s in spans}, {s["part"]: s for s in reversed(spans)}
    for p, then in zip(parts, parts[1:]):
        a, b = last.get(p["id"]), first.get(then["id"])
        touch = a and b and a.get("join_out") == b["id"]
        why = (
            "one picture follows straight on the other" if touch
            else "no picture comes in or goes out there" if not (a or b) and p["join"] != "dissolve"
            else ""
        )  # fmt: skip
        if p["join"] not in follow.HARD and why:
            say(p, f"the next part starts with a cut, not with a {p['join']}, because {why}.")
            beats[p["id"]] = {**beats[p["id"]], "next": {**beats[p["id"]]["next"], "join": "cut"}}
    return spans


def _cards(parts: list[dict], beats: dict, ctx: Any, say: Callable) -> None:
    """The text of each card by the template that will hold it (``graphics.card_template``)."""
    from ..stages import graphics  # noqa: PLC0415

    for p in parts:
        cards = []
        for c in beats[p["id"]].get("cards") or []:
            try:
                name = graphics.card_template(ctx, c["kind"], c["text"], c.get("sub") or "")["template"]
                spec = graphics.load_spec(graphics.resolve(name, graphics._brand_templates(ctx)))  # noqa: SLF001
            except RushesError:  # the step says what is wrong with the taste's own template
                cards.append(c)
                continue
            new = dict(c)
            for key, param in (("text", "title"), ("sub", "subtitle")):
                most = ((spec.get("params") or {}).get(param) or {}).get("maxLength")
                if most and len(c.get(key) or "") > most:
                    new[key] = clip(c[key], most - 1)
                    say(p, f"the text of the card is too long for it. It says “{new[key]}”.")
            cards.append(new)
        if cards != (beats[p["id"]].get("cards") or []):
            beats[p["id"]] = {**beats[p["id"]], "cards": cards}


def _title(doc: dict, entries: Mapping, ctx: Any, told: list[dict]) -> dict:
    """The title and the thumbnail as the steps for publishing take them."""
    out: dict[str, Any] = {}
    title, most = str(entries.get("title", doc.get("title")) or "").strip(), int(ctx.p("package.title_max", 100))
    if len(title) > most:
        out["short_title"] = clip(title, most - 1)
        told.append({"id": "", "what": f"The title has more than {most} characters. The video is called “{out['short_title']}”."})
    if doc.get("thumbnail") and (int(ctx.p("thumbnails.count", 1)) <= 0 or ctx.p("thumbnails.subject_still")):
        own = "has its own picture for it" if ctx.p("thumbnails.subject_still") else "makes no thumbnails"
        out["thumbnail"] = None
        told.append({"id": "", "what": f"The thumbnail idea is not used, because this taste {own}."})
    return out


def _chapters(
    rows: list[dict], parts: list[dict], beats: dict, said: Mapping, ctx: Any, say: Callable, told: list[dict]
) -> list[dict]:  # fmt: skip
    """The chapters the cut will keep (``lint.chapters_that_fit``): each starts at the first word of its part."""
    titles = {c["beat"]: c["title"] for c in reversed(rows)}
    opening = parts[0]["s"] if parts and beats[parts[0]["id"]].get("again") else 0.0
    own = [{"title": titles[p["id"]], "t": max(p["from"], opening), "part": p} for p in parts if p["id"] in titles]
    for p in [c["part"] for c in own]:
        heard, words = beats[p["id"]]["heard"], said.get(p["id"]) or {}
        if approve.said_in(p, words, heard["trims"]) if words.get("words") else heard["text"]:
            continue
        say(p, f"“{titles[p['id']]}” is no chapter, because nobody speaks in this part.")
        own, rows = [c for c in own if c["part"] is not p], [c for c in rows if c["beat"] != p["id"]]
    if not own:
        return rows
    own[0]["t"] = opening  # the first one starts the video
    gap, least = float(ctx.p("plan.chapter_min_gap", 10)), int(ctx.p("plan.min_chapters", 3))
    got, why = chapters_that_fit(own, sum(p["s"] for p in parts), least, gap + 4 * SLACK_S)
    off = "" if ctx.p("plan.chapters", True) else ", because they are turned off in this taste"
    if off or why:
        what = off or f": it needs at least {least}, each at least {gap:g} seconds long"
        told.append({"id": "", "what": f"The video has no chapters{what}."})
        return []
    kept = {c["part"]["id"] for c in got}
    for p in (c["part"] for c in own if c["part"]["id"] not in kept):
        say(p, f"“{titles[p['id']]}” is no chapter of its own, because it is too close to another one or has the same name.")
        rows = [c for c in rows if c["beat"] != p["id"]]
    return rows


def _numbers(
    doc: dict, entries: Mapping, said: dict, profile: Any, first: dict, take: Path, parts: list[dict], say: Callable
) -> dict[str, str]:  # fmt: skip
    """The data pictures that cannot be drawn on their words (``drawn.scenes_of``), and why."""
    from . import drawn, numbers  # noqa: PLC0415

    beats, why = {b["id"]: b for b in doc["beats"] + doc["left_out"]}, {}
    asked = {k: p for p in parts for k, _ in numbers.of_part(entries, beats[p["id"]])}
    shown = drawn.scenes_of(doc, said, dict(entries), profile, first, take=take, why=why) if asked else []
    for k in sorted(asked.keys() - {s.get("entry") for s in shown}):
        why[k] = why.get(k, "data pictures are switched off in this taste").rstrip(".")
        say(asked[k], f"its numbers are not shown: {why[k]}.")
    return {k: v for k, v in why.items() if k in asked}
