"""Choose pages from the words and turn each one into a checked scene score."""

from __future__ import annotations

import json
import math
import time
from collections.abc import Sequence
from pathlib import Path

from .. import build, check, say, write
from ..make import BY_HAND, Made, Refused
from ..plan import Scene
from ..style import Style
from . import document, layout
from .blocks import Drawing
from .page import pictures

Words = Sequence[say.Word]
REASONS = {
    "flow": "one thing leads to another",
    "device": "the speaker closes a laptop",
    "split": "the speaker divides a group",
    "row": "the speaker counts a few things",
    "counter": "the speaker gives a number",
    "list": "the speaker gives steps in order",
    "grid": "the speaker names a group of things",
    "type": "the speaker says what to type",
    "check": "the speaker gives a checklist",
    "bars": "the speaker gives a percentage",
}
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth")


def sentence(words: Words) -> list[dict]:
    tokens = [say.bare(w.text) for w in words]
    if tokens and tokens[0] == "checklist":
        marks = [1, *[i + 1 for i, w in enumerate(words[1:-1], 1) if w.text.endswith((",", ";"))], len(words)]
        items = [(a + int(tokens[a] == "and"), b - 1) for a, b in zip(marks, marks[1:]) if a < len(tokens)]
        if 2 <= len(items) <= 6 and all(0 <= b - a <= 5 for a, b in items):
            return [{"do": "check", "word": a, "label": [a, b]} for a, b in items]
    seen = say.found(words)
    steps = []
    for a in seen:
        if isinstance(a, say.Share) and a.label and a.whole * a.times <= 24 and a.icon in ("person", "user"):
            kind, label = "split", a.label
        elif isinstance(a, say.Amount) and not a.below and a.size > 0:
            label = a.label
            if a.format["after"] == "%" and a.value <= 100:
                label = say.subject(words, a) or a.label
                if not label and a.i1 + 1 < len(words) and tokens[a.i1 + 1] in ("complete", "done", "finished", "full"):
                    label = (a.i1 + 1, a.i1 + 1)
                if not label:
                    continue
                kind = "bars"
            elif not label:
                continue
            elif a.size == int(a.size) and 2 <= a.size <= 12 and not (a.format["before"] or a.format["after"]) and a.icon:
                kind = "row"
            elif a.size >= 2 or a.format["before"]:
                kind = "counter"
            else:
                continue
        else:
            continue
        steps.append({"do": kind, "word": a.i1, "number": [a.i0, a.i1], "label": list(label)})
    if steps:
        return steps[:4]
    if "laptop" in tokens:
        i = tokens.index("laptop")
        j = next((k for k in range(i + 1, len(tokens)) if tokens[k] in ("close", "closed", "closes", "shut", "shuts")), None)
        if j is not None and not set(tokens[i:j]) & {"never", "not", "doesn't"}:
            return [{"word": i, "do": "device", "state": "open"}, {"word": j, "do": "device", "state": "closed"}]
    for i, token in enumerate(tokens[:-1]):
        if token in ("becomes", "became", "produces", "creates", "yields") and i and not set(tokens[:i]) & {"never", "not"}:
            start = max([0, *[k + 1 for k, t in enumerate(tokens[:i]) if t in ("a", "the", "an", "how", "and")]])
            end = i + 1 + int(tokens[i + 1] in ("a", "the", "an"))
            if 1 <= i - start <= 4 and 1 <= len(words) - end <= 5:
                return [
                    {"word": start, "do": "flow", "label": [start, i - 1]},
                    {"word": end, "do": "flow", "label": [end, len(words) - 1]},
                ]
        if token in ("type", "write", "enter") and words[i + 1].text.startswith(('"', "“")) and len(words) - i <= 16:
            return [{"word": i + 1, "do": "type", "label": [i + 1, len(words) - 1]}]
    things = [t for t in seen if isinstance(t, say.Thing) and t.noun]
    if 3 <= len(things) <= 6 and ("and" in tokens or "or" in tokens):
        if all(b.i - a.j <= 3 for a, b in zip(things, things[1:])):
            return [{"word": t.i, "do": "grid", "label": [t.i, t.j]} for t in things]
    return []


def candidates(words: Words, cfg: dict | None = None) -> list[Scene]:
    cfg = cfg or {}
    ends = [i for i, w in enumerate(words) if say.stops(w.text) or i + 1 == len(words)]
    result = []
    for k, (i, j) in enumerate(zip([0, *[a + 1 for a in ends]], ends)):
        if words[j].t1 - words[i].t0 > 47 or j - i >= 200:
            continue
        part = words[i : j + 1]
        tokens = [say.bare(w.text) for w in part]
        if cfg.get("chapter_page") and tokens[0] in ("chapter", "section", "part") and 2 <= len(part) <= 8:
            title = {"page": {"layout": "chapter"}, "steps": [{"word": 0, "do": "heading", "label": [0, len(part) - 1]}]}
            result.append(
                Scene(words[i].t0, max(words[i].t0 + 1.2, words[j].t1 + 0.45), i, j, title, 6, "the speaker starts a chapter")
            )
            continue
        if cfg.get("screen") and set(tokens) & {"click", "scroll", "select", "drag", "cursor", "menu", "button"}:
            demo = {"page": {"layout": "screen"}, "steps": [{"word": 0, "do": "screen"}]}
            result.append(
                Scene(words[i].t0, max(words[i].t0 + 1.2, words[j].t1), i, j, demo, 5, "the speaker shows a step on screen")
            )
            continue
        steps = sentence(part)
        if say.bare(words[i].text) == "first":
            marks = [0]
            for p in range(i + 1, min(len(words), i + 80)):
                if say.bare(words[p].text) == ORDINALS[len(marks)]:
                    marks.append(p - i)
                    if len(marks) == 6:
                        break
                if say.stops(words[p].text) and (p + 1 == len(words) or say.bare(words[p + 1].text) not in ORDINALS):
                    break
            if len(marks) >= 2:
                j = next(a for a in ends[k:] if a >= i + marks[-1])
                part = words[i : j + 1]
                if all(1 < b - a <= 10 for a, b in zip(marks, [*marks[1:], len(part)])):
                    steps = [{"do": "list", "word": a, "label": [a + 1, b - 1]} for a, b in zip(marks, [*marks[1:], len(part)])]
        if not steps:
            continue
        data = {"page": {}, "steps": steps}
        if document.problems(data, part):
            continue
        start = part[steps[0]["word"]].t0
        end = max(words[j].t1, part[steps[-1]["word"]].t0 + 0.85)
        if end - start <= 47:
            result.append(Scene(start, end, i, j, data, len(steps) + 0.2 * (end - start), REASONS[steps[0]["do"]]))
    return result


def choose(words: Words, cfg: dict, busy: Sequence[tuple[float, float]], most: int, apart: float) -> list[Scene]:
    available = [s for s in candidates(words, cfg) if not any(s.t0 - 0.8 < b and a < s.t1 + 0.8 for a, b in busy)]
    chosen: list[Scene] = []
    end = words[-1].t1 if words else 0
    longest = cfg.get("max_camera_s", 50.0)
    while available and len(chosen) < most:

        def rank(s: Scene) -> tuple:
            left = max([0.0, *[o.t1 for o in chosen if o.t1 <= s.t0]])
            right = min([end, *[o.t0 for o in chosen if o.t0 >= s.t1]])
            excess = max(0, right - left - longest)
            saved = excess - max(0, s.t0 - left - longest) - max(0, right - s.t1 - longest)
            return (saved, s.worth, -s.t0)

        best = max(available, key=rank)
        chosen.append(best)
        gap = max(apart, 1.6)
        available = [s for s in available if s.t0 >= best.t1 + gap or s.t1 + gap <= best.t0]
    return sorted(chosen, key=lambda s: s.t0)


def improve(cfg: dict, words: Words, data: dict) -> tuple[dict, dict]:
    from ...llm import TierBudget, ask_tiers  # noqa: PLC0415

    system = (
        "Choose the clearest drawing for these words. Reply with a JSON page and steps. Use only label and number "
        "pairs pointing into the numbered words, inclusive. Set word to the first label word or the last number word. "
        "Repeat a block name in of to add cells, list items or change a heading. Only show a flow for a stated process. "
        "Never supply pictures, text or running heads."
    )
    prompt = " ".join(f"{i}:{w.text}" for i, w in enumerate(words)) + "\n" + json.dumps(data)
    got = ask_tiers(
        cfg,
        system,
        prompt,
        document.SCHEMA,
        lambda d: document.problems(d, words),
        label="scenes",
        budget=TierBudget(3, time.monotonic() + write.SECONDS),
    )
    if got.data is None or document.problems(got.data, words):
        return data, {"by": "rules", "why": got.why}
    if got.data["page"].get("layout", "panel") not in ("panel", "full") or any(s["do"] == "screen" for s in got.data["steps"]):
        return data, {"by": "rules", "why": "keep the drawing with the words"}
    return got.data, {"by": "model", "why": got.why, **got.choice()}


def folio(scenes: Sequence[Scene], index: int) -> str:
    chapters = [i for i, s in enumerate(scenes) if s.doc.get("page", {}).get("layout") == "chapter"]
    if index in chapters:
        return f"({chapters.index(index) + 1:02} / {len(chapters):02})"
    return f"({index + 1:02})"


def make(
    s: Scene,
    words: Words,
    fps: float,
    total: float,
    style: Style,
    size: tuple[int, int],
    settings: dict,
    track: dict,
    pieces: Sequence,
    source: tuple[int, int],
    number: str,
    text_px: float = 30,
    cfg: dict | None = None,
    take: Path | None = None,
) -> Made:
    part = words[s.i0 : s.i1 + 1]
    hand = s.why == BY_HAND
    f0, f1 = layout.span(s.t0, s.t1, fps, total)
    mode = s.doc["page"].get("layout", "panel")
    if mode == "chapter":
        f0, f1 = math.ceil(s.t0 * fps), min(round(total * fps), math.ceil(max(s.t0 + 1.2, s.t1) * fps))
    if mode == "screen":
        f0, f1 = max(0, math.ceil((s.t0 - 0.8) * fps)), min(round(total * fps), math.ceil((s.t1 + 0.8) * fps))
    if f1 - f0 < fps:
        raise Refused("a page needs at least a second")
    on = [math.ceil(w.t0 * fps) - f0 for w in part]
    voice = build.Say(on, [math.ceil(w.t1 * fps) - f0 for w in part], [w.text for w in part])
    faces = layout.follow(track, pieces, fps, f0, f1)

    def draw(data: dict, writer: dict) -> Made:
        doc = document.read(data, part, hand)
        page = {**settings, **data["page"]}
        layout_name = page.get("layout", "panel")
        first = on[doc["steps"][0]["word"]]
        page["changes"] = [(on[step["word"]], step["do"]) for step in doc["steps"] if step["do"] in document.SWITCH]
        if first < 0 or first > 0.8 * fps + 1:
            raise Refused("the drawing needs to start with the page")
        timeline = layout.timeline(size, source, faces, page, fps, first, math.ceil(s.t1 * fps) - f0)
        obj = Drawing(doc, voice, fps, style, timeline)
        if layout_name == "chapter":
            obj.heads(number, "", "")
            for x, y in ((0.04, 0.5), (0.96, 0.5), (0.5, 0.04), (0.5, 0.96)):
                x, y = x * obj.w, y * obj.h
                obj.path([x - 11, y, x + 11, y], 0)
                obj.path([x, y - 11, x, y + 11], 0)
        elif layout_name != "screen":
            previous = [w.text.strip(",.!?") for w in words[: s.i0] if w.t1 <= f0 / fps]
            subject = " ".join(previous[-3:])
            topic = " ".join(previous[:3]) if len(previous) > 6 else ""
            obj.heads(page.get("subject", subject[:32]), number, page.get("topic", topic[:32]))
        score = obj.draw(text_px, math.ceil(s.t1 * fps) - f0 if mode in ("panel", "full") else None)
        pictures(score, take)
        return Made(f0, f1, data, score, writer, check.smallest(score))

    fallback = {"by": "hand" if hand else "rules", "why": s.why}
    if cfg is not None and not hand and mode == "panel":
        try:
            doc, writer = improve(cfg, part, s.doc)
            return draw(doc, writer)
        except Exception as exc:  # noqa: BLE001
            fallback["why"] = str(exc)[:200]
    return draw(s.doc, fallback)
