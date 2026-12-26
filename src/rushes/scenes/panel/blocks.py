"""The blocks of a page. Reserve a place for every block before drawing its first step."""

from __future__ import annotations

import math
from collections.abc import Sequence

from .. import build, check, shapes
from ..numbers.base import missing
from ..style import _mix
from .page import Page, fixed

Box = build.Box


def move(f: float, d: float, a: float, b: float, ease: str = "out") -> list:
    return [[f, a, "lin"], [f + d, b, ease]]


def cells(area: Box, n: int, cols: int, gap: float) -> list[Box]:
    x, y, r, b = area
    rows = math.ceil(n / cols)
    w, h = (r - x + gap) / cols, (b - y + gap) / rows
    result = []
    for i in range(n):
        row, col = divmod(i, cols)
        left = x + w * (col + (cols - min(n - row * cols, cols)) / 2)
        top = y + h * row
        result.append((left, top, left + w - gap, top + h - gap))
    return result


class Drawing(Page):
    def path(self, p: list[float], f: int, width: float = 1.5, arrow: bool = False, d: float = 0.58, colour: str = "ink") -> dict:
        return self.add(
            {
                "kind": "line",
                "id": self.new("line"),
                "points": p,
                "a": fixed(0),
                "b": move(f, self.fr(d), 0, 1),
                "head": fixed(1.7 if arrow else 0),
                "width": width,
                "colour": colour,
                "on": [f, self.frames],
            }
        )

    def border(self, x: float, y: float, w: float, h: float, f: int) -> dict:
        return self.path([x, y, x + w, y, x + w, y + h, x, y + h, x, y], f)

    def mark(self, icon: str, x: float, y: float, size: float, f: int, off: bool = False) -> dict:
        name = self.new(icon)
        self.shapes[name] = [["off" if off else "ink", shapes.pictogram(icon)[-1][1]]]
        d = self.fr(0.2)
        return self.add(
            {
                "kind": "shape",
                "shape": name,
                "id": name,
                "x": fixed(x),
                "y": fixed(y),
                "s": move(f, d, 0.94 * size, size),
                "on": [f, self.frames],
                "mix": [["paper", move(f, d, 1, 0)]],
            }
        )

    def words(self, step: dict, box: Box, size: float, f: int, left: bool = False, typed: bool = False) -> None:
        x, y, r, b = box
        words = step["words"]
        if not words:
            return
        text = " ".join(w for w, _ in words)
        face = self.style.big if step.get("do") == "heading" else self.style.small
        if missing(face, text):
            raise ValueError("this font cannot show all the letters")
        space = shapes.advance(face, " ")
        widths = [shapes.advances(face, w, self.style.tracking)[-1] for w, _ in words]
        size = min(size, (r - x) / max(widths))
        while size >= self.minimum:
            lines = [[]]
            used = [0.0]
            for i, wide in enumerate(widths):
                if used[-1] and (used[-1] + wide + space) * size > r - x:
                    lines.append([])
                    used.append(0.0)
                used[-1] += wide + (space if lines[-1] else 0)
                lines[-1].append(i)
            if len(lines) * size * 1.26 <= b - y:
                break
            size -= 1
        else:
            raise ValueError(f"there is too little room to read {text!r}")
        baseline = (y + b) / 2 + size * (0.34 - 0.63 * (len(lines) - 1))
        cursor = []
        for line, length in zip(lines, used):
            at = x if left else (x + r - size * length) / 2
            for i in line:
                word, k = words[i]
                start = max(f, self.say.on[k])
                if i and words[i - 1][1] == k:
                    start += min(round(i * 0.06 * self.fps), round(0.22 * self.fps))
                name = self.new("word")
                self.shapes[name] = [["ink", shapes.text(face, word, self.style.tracking)[0]]]
                node = self.add(
                    {
                        "kind": "shape",
                        "id": name,
                        "shape": name,
                        "_text": word,
                        "_word": k,
                        "x": fixed(at),
                        "y": fixed(baseline),
                        "s": fixed(size),
                        "on": [start, self.frames],
                    }
                )
                if typed:
                    dur = max(1, self.say.off[k] - start)
                    node["cover"] = [fixed(-0.15), move(start, dur, 0, widths[i] + 0.04, "lin"), -1.2, 0.4]
                    cursor.append((start, dur, at, baseline, widths[i] * size))
                else:
                    node["y"] = move(start, self.fr(0.35), baseline + 1.28 * size, baseline)
                    node["clip"] = [fixed(0), fixed(0), fixed(self.w), fixed(baseline + 0.26 * size)]
                at += (widths[i] + space) * size
            baseline += 1.26 * size
        for i, (start, dur, at, base, wide) in enumerate(cursor):
            end = cursor[i + 1][0] if i + 1 < len(cursor) else self.frames
            if end <= start:
                continue
            name = self.new("cursor")
            self.shapes[name] = [["ink", [[0, -0.8, 0.045, -0.8, 0.045, 0.16, 0, 0.16]]]]
            self.add(
                {
                    "kind": "shape",
                    "id": name,
                    "shape": name,
                    "on": [start, end],
                    "x": move(start, dur, at + 3, at + wide + 3, "lin"),
                    "y": fixed(base),
                    "s": fixed(size),
                }
            )

    def vanish(self, nodes: Sequence[dict], f: int) -> int:
        end = f + int(self.fr(0.15))
        for n in nodes:
            n.setdefault("mix", []).append(["paper", move(f, end - f, 0, 1)])
            n["on"][1] = min(n["on"][1], end)
        return end

    def block(self, steps: list[dict], box: Box) -> None:
        x, y, r, b = box
        w, h = r - x, b - y
        cx, cy = (x + r) / 2, (y + b) / 2
        kind = steps[0]["do"]
        n = len(steps)
        start = steps[0]["f"]
        if kind in ("heading", "type"):
            old = []
            for s in steps:
                f = self.vanish(old, s["f"]) if old else s["f"]
                at = len(self.nodes)
                if kind == "type":
                    depth = min(h, 0.46 * self.h)
                    self.border(x, cy - depth / 2, w, depth, f)
                    self.words(s, (x + 0.06 * w, cy - depth * 0.42, r - 0.06 * w, cy + depth * 0.42), 56, f, True, True)
                else:
                    self.words(s, box, 68, f)
                old = self.nodes[at:]
        elif kind in ("check", "list", "bars"):
            row = min(h / n, 110 if kind != "bars" else 150)
            wide = min(w, 840)
            l = cx - wide / 2
            top = cy - n * row / 2
            if kind != "bars":
                self.path([l, top, l + wide, top], start)
            for i, s in enumerate(steps):
                f = s["f"]
                mid = top + row * (i + 0.5)
                if kind == "bars":
                    a = s["amount"]
                    if row < 85:
                        raise ValueError("the bars need more room")
                    self.words(s, (l, mid - row * 0.45, l + wide - 145, mid + 5), 42, f, True)
                    self.words(
                        {"words": [(self.reading(a.value, a.format), s["word"])]},
                        (l + wide - 145, mid - row * 0.45, l + wide, mid + 5),
                        42,
                        f,
                    )
                    self.border(l, mid + 15, wide, 15, f)
                    if a.value:
                        self.path(
                            [l + 5, mid + 22.5, l + 5 + (wide - 10) * a.value / 100, mid + 22.5], f, 10, d=0.65, colour="accent"
                        )
                    continue
                self.path([l, mid + row / 2, l + wide, mid + row / 2], f)
                self.words(s, (l + 78, mid - 0.41 * row, l + wide - 10, mid + 0.41 * row), 44, f, True)
                if kind == "check":
                    self.border(l + 14, mid - 16, 32, 32, f)
                    tick = max(f, self.say.on[s["words"][-1][1]])
                    self.path([l + 20, mid, l + 28, mid + 8, l + 41, mid - 8], tick, 3, d=0.23, colour="accent")
                else:
                    self.words({"words": [(str(i + 1), s["word"])]}, (l, mid - row / 2, l + 64, mid + row / 2), 40, f)
        elif kind in ("grid", "flow", "frame"):
            self.tiles(steps, box)
        elif kind == "device":
            self.device(steps, box)
        else:
            for s, cell in zip(steps, cells(box, n, 1, 30)):
                self.figure(s, cell)

    def tiles(self, steps: list[dict], box: Box) -> None:
        x, y, r, b = box
        n = len(steps)
        kind = steps[0]["do"]
        start = steps[0]["f"]
        if kind == "grid":
            cols = 2 if n <= 4 else 4
            if n > cols**2:
                raise ValueError("a grid holds up to sixteen labels")
            tiles = cells(box, cols**2, cols, 0)
            self.border(x, y, r - x, b - y, start)
            for i in range(1, cols):
                a = x + (r - x) * i / cols
                c = y + (b - y) * i / cols
                self.path([a, y, a, b], start)
                self.path([x, c, r, c], start)
        else:
            if n > 6:
                raise ValueError("use up to six frames")
            cols = min(n, 3 if n != 4 else 2)
            tiles = cells(box, n, cols, 70)
            if kind == "flow" and n > cols:
                tiles[cols:] = [(a, tiles[-1][1], b, tiles[-1][3]) for a, _, b, _ in reversed(tiles[:cols])][: n - cols]
        prev = None
        for s, (l, t, u, v) in zip(steps, tiles):
            f = s["f"]
            cx, cy = (l + u) / 2, (t + v) / 2
            w, h = u - l, v - t
            if kind != "grid":
                h = min(h, w * 0.92 if kind == "flow" else w * 0.78, 470)
                t, v = cy - h / 2, cy + h / 2
                self.border(l, t, w, h, f)
                if prev and kind == "flow":
                    px, py, pr, pb = prev
                    if py < t - 10:
                        self.path([(px + pr) / 2, pb + 9, (px + pr) / 2, t - 10], f, arrow=True)
                    else:
                        self.path([pr + 9 if l > pr else px - 9, cy, l - 9 if l > pr else u + 9, cy], f, arrow=True)
                prev = l, t, u, v
            icon = s.get("icon")
            if "file" in s:
                self.timeline.setdefault("pictures", []).append(
                    {"file": s["file"], "f": f, "box": [l + 0.04 * w, t + 0.05 * h, 0.92 * w, 0.64 * h]}
                )
            elif icon:
                self.mark(icon, cx, t + h * 0.36, min(w * 0.52, h * 0.38), max(f, self.say.on[s.get("icon_word", s["word"])]))
            label_y = t + h * (0.71 if "file" in s else 0.61 if icon else 0.08)
            self.words(s, (l + 0.045 * w, label_y, u - 0.045 * w, v - h * 0.05), 42, f)

    def figure(self, s: dict, box: Box) -> None:
        x, y, r, b = box
        f = s["f"]
        w, h = r - x, b - y
        cx, cy = (x + r) / 2, (y + b) / 2
        a = s["amount"]
        tail = min(110, h * 0.3) if s["words"] else 0
        cy -= tail / 2
        if s["do"] == "counter":
            node = self.make_number(build.Pic("count", "icon"), a.value, a.format, f)
            size = min(260, (h - tail) * 0.72, 0.94 * w / node["_wide"])
            node.update(x=fixed(cx), y=fixed(cy + size * 0.35), s=fixed(size), align=0.5)
            self.run(node, f, a.value, f + self.fr(0.68))
            bottom = cy + 0.56 * size
        else:
            split = s["do"] == "split"
            count = a.whole * a.times if split else int(a.size)
            active = a.part * a.times if split else count
            gap = 0.06 * w if split else 0
            pitch = min((w - gap) / count, 0.64 * (h - tail), 165.0)
            for i in range(count):
                px = cx + (i + 0.5 - count / 2) * pitch + (-gap / 2 if i < active else gap / 2)
                self.mark(
                    s.get("icon") or ("person" if split else a.icon or "file"),
                    px,
                    cy,
                    pitch * 0.8,
                    f + round(self.fr(0.22) * i / count),
                    i >= active,
                )
            bottom = cy + 0.52 * pitch
        if tail:
            self.words(s, (x, bottom, r, min(b, bottom + tail)), 44, f)

    def device(self, steps: list[dict], box: Box) -> None:
        x, y, r, b = box
        cx, cy = (x + r) / 2, (y + b) / 2
        w = min(0.82 * (r - x), (b - y) * 1.25, 790.0)
        h = w * 0.59
        base = cy + h * 0.48
        l = cx - w / 2
        start = steps[0]["f"]
        self.path([l - 0.055 * w, base + 6, cx + 0.555 * w, base + 6], start, 12)
        lid = self.border(l, base - h, w, h, start)
        icons = [
            self.mark(icon, cx + (i - 1) * w * 0.26, cy, h * 0.28, start) for i, icon in enumerate(("file", "video", "image"))
        ]
        for s in steps:
            f = s["f"]
            closed = s["state"] == "closed"
            top = base - (h * 0.04 if closed else h)
            lid.setdefault("moves", []).append(
                {"at": f, "dur": self.fr(0.5), "p": [l, top, l + w, top, l + w, base, l, base, l, top]}
            )
            for node in icons:
                if len(node["mix"]) == 1:
                    node["mix"].append(["off", fixed(0)])
                self.key(node["mix"][1][1], f, int(closed), "out", self.fr(0.25))
                self.key(node["y"], f, cy - (0.16 * h if closed else 0), "out", self.fr(0.3))
                if closed:
                    for dx in (-0.018, 0.018):
                        px = node["x"][0][1] + h * dx
                        pause = self.path([px, cy + 0.10 * h, px, cy + 0.19 * h], f, h * 0.021, d=0.2)
                        pause["on"][1] = next((q["f"] for q in steps if q["f"] > f), self.frames)

    def draw(self, minimum: float = 30, leave: int | None = None) -> dict:
        self.minimum = max(38 if not self.tall else 32, minimum)
        self.palette["off"] = _mix(self.palette["paper"], self.palette["ink"], 0.24)
        groups: dict[str, list[dict]] = {}

        def draw_group() -> None:
            n = len(groups)
            if not n:
                return
            x, y, r, b = self.area
            blocks = list(groups.values())
            if n > 1 and (head := next((g for g in blocks if g[0]["do"] == "heading"), None)):
                self.block(head, (x, y, r, y + 0.19 * (b - y)))
                y += 0.25 * (b - y)
                blocks.remove(head)
            n = len(blocks)
            boxes = cells((x, y, r, b), n, 1 if n <= 2 else 2, 50)
            for steps, box in zip(blocks, boxes):
                self.block(steps, box)

        begin = len(self.nodes)
        ready = 0
        for step in self.doc["steps"]:
            i, kind, key = step["word"], step["do"], step["of"]
            f = max(self.say.on[i], ready)
            self.facts.append({"word": i, "do": kind, "of": key, "f": f})
            if kind in ("full", "panel", "screen"):
                continue
            if kind == "clear":
                draw_group()
                ready = self.vanish(self.nodes[begin:], f)
                for picture in self.timeline.get("pictures", []):
                    picture.setdefault("end", f)
                groups.clear()
                begin = len(self.nodes)
            else:
                groups.setdefault(key, []).append({**step, "f": f})
        draw_group()
        if leave is not None and leave < self.frames:
            self.vanish(self.nodes[begin:], leave)
            for pic in self.timeline.get("pictures", []):
                pic.setdefault("end", leave)
        result = self.finish()
        self.verify(result)
        return result

    def verify(self, score: dict) -> None:
        for node in self.nodes:
            if "_word" in node and node["on"][0] < self.say.on[node["_word"]]:
                raise ValueError("a word would appear too soon")
            if node["on"][0] >= node["on"][1]:
                raise ValueError("the page ends before a step can be read")
        for f in range(self.frames):
            boxes = check.boxes(score, f)
            texts = []
            for n, op, rect in boxes:
                if n["kind"] == "number":
                    offset = op["line"][-1][1] * op["s"] * op["align"]
                    rect = (rect[0] - offset, rect[1], rect[2] - offset, rect[3])
                elif "_text" not in n:
                    continue
                if op["s"] < self.minimum or min(rect[0], rect[1], self.w - rect[2], self.h - rect[3]) < 1:
                    raise ValueError("a label would be too small or outside the page")
                if any(shapes.meet(rect, t) for t in texts):
                    raise ValueError("two labels would overlap")
                texts.append(rect)
            for n, op, rect in boxes:
                if n["kind"] == "line" and any(shapes.meet(rect, t) and check._runs_through(op["points"], t) for t in texts):
                    raise ValueError("a line would run through a word")
