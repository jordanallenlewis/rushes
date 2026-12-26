"""A sheet of paper and its running heads in the scene score."""

from __future__ import annotations

import base64
import subprocess
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from ...picture.camoverlay import _rrect, _shadow
from .. import build, check, draw, shapes
from ..numbers.base import missing
from ..style import FONTS, Style


def fixed(v: float) -> list:
    return [[0, v, "lin"]]


class Page(build.Stage):
    def __init__(self, doc: dict, say: build.Say, fps: float, style: Style, timeline: dict):
        size = timeline["size"]
        super().__init__(doc, say, len(timeline["frames"]), fps, replace(style, push=0, tracking=-0.03), size)
        self.timeline = timeline
        self.pixels = timeline["frames"][0]["paper"][2:]
        scale = self.w / size[0]
        self.w, self.h = (v * scale for v in self.pixels)
        self.area = 0.1 * self.w, 0.12 * self.h, 0.9 * self.w, 0.88 * self.h
        if check.contrast(self.palette["ink"], self.palette["paper"]) < check.CONTRAST:
            raise ValueError("the ink needs more contrast with the paper")

    def heads(self, subject: str, number: str, topic: str) -> None:
        size = 0.015 * self.h
        face = str(FONTS / "JetBrainsMono.woff2")
        try:
            if missing(face, subject + number + topic):
                face = self.style.small
        except OSError:
            face = self.style.small
        cell = 0.68
        for text, right, bottom in [(subject, False, False), (number, True, False), (topic, True, True)]:
            if not text:
                continue
            if len(text) * cell * size > 0.42 * self.w:
                raise ValueError("the running head is too long for the page")
            polys = []
            for i, ch in enumerate(text):
                if ch.isspace():
                    continue
                shift = i * cell + (cell - shapes.advance(face, ch)) / 2
                for ring in shapes.glyph(face, ch):
                    polys.append([v + shift if k % 2 == 0 else v for k, v in enumerate(ring)])
            name = self.new("head")
            self.shapes[name] = [["ink", polys]]
            x = 0.973 * self.w - len(text) * cell * size if right else 0.027 * self.w
            y = 0.97 * self.h if bottom else 0.027 * self.h + size
            self.add({"id": name, "kind": "shape", "shape": name, "x": fixed(x), "y": fixed(y), "s": fixed(size)})

    def finish(self) -> dict:
        return super().finish() | {"panel": self.timeline}


def place(out: np.ndarray, img: np.ndarray, box: tuple[int, ...]) -> None:
    x, y, w, h = box
    if w <= 0 or h <= 0:
        return
    if (w, h) != (img.shape[1], img.shape[0]):
        img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    a, b = max(0, x), max(0, y)
    c, d = min(out.shape[1], x + w), min(out.shape[0], y + h)
    if c > a and d > b:
        out[b:d, a:c] = img[b - y : d - y, a - x : c - x]


class Film:
    def __init__(self, score: dict):
        self.timeline = score["panel"]
        self.images = []
        for pic in self.timeline.get("pictures", ()):
            image = cv2.imdecode(np.frombuffer(base64.b64decode(pic["png"]), np.uint8), cv2.IMREAD_COLOR)
            self.images.append((pic, np.ascontiguousarray(image[:, :, ::-1])))
        self.painter = draw.Painter(score, *self.timeline["frames"][0]["paper"][2:])

        self.masks: dict = {}
        self.cloud = cv2.resize(
            np.random.default_rng(0).normal(0, 2, (8, 16)).astype(np.float32), (320, 180), interpolation=cv2.INTER_CUBIC
        )

    def card(self, out: np.ndarray, img: np.ndarray, box: tuple, radius: float, level: float) -> None:
        x, y, w, h = box
        if not level:
            place(out, img, box)
            return
        W, H = self.timeline["size"]
        key = (box, radius)
        if key not in self.masks:
            alpha = _rrect(w, h, radius)
            cast = np.zeros((H, W), np.float32)
            place(cast, alpha, box)
            small = cv2.resize(cast, (480, round(H * 480 / W)), interpolation=cv2.INTER_AREA)
            shade = _shadow(small, 480)
            if len(self.masks) > 2:
                self.masks.clear()
            self.masks[key] = (alpha, shade)
        alpha, shade = self.masks[key]
        out[:] = out * (1 - level * cv2.resize(shade, (W, H), interpolation=cv2.INTER_LINEAR)[:, :, None])
        a, b = max(0, x), max(0, y)
        c, d = min(W, x + w), min(H, y + h)
        if c > a and d > b:
            area = np.s_[b - y : d - y, a - x : c - x]
            k = alpha[area][..., None]
            out[b:d, a:c] = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)[area] * k + out[b:d, a:c] * (1 - k)

    def frame(self, f: int, cam: np.ndarray, screen: np.ndarray | None = None) -> np.ndarray:
        view = self.timeline["frames"][f]
        w, h = self.timeline["size"]
        out = np.empty((h, w, 3), np.uint8)
        x, y, cw, ch = view["crop"]
        out[:] = self.painter.palette["paper"]
        level = view.get("stage", 0.0)
        if level:
            if screen is None:
                raise ValueError("a screen stage needs a screen recording and a camera")
            cloud = self.cloud[:, int(f / 4) % 40 :][:, :280]
            out[:] = np.clip(out + cv2.resize(cloud, (w, h), interpolation=cv2.INTER_LINEAR)[..., None] * level, 0, 255)
            rect = view["screen"]
            sw, sh = rect[2:]
            k = min(sw / screen.shape[1], sh / screen.shape[0])
            iw, ih = round(screen.shape[1] * k), round(screen.shape[0] * k)
            surface = np.zeros((sh, sw, 3), np.uint8)
            place(surface, screen, ((sw - iw) // 2, (sh - ih) // 2, iw, ih))
            self.card(out, surface, rect, sw * 0.01, level)
        self.card(out, cam[y : y + ch, x : x + cw], view["camera"], w * 0.022 * level, level)
        if view.get("chapter"):
            bottom = view["paper"][1]
            n = min(bottom, round(h * 0.04))
            if n:
                out[bottom - n : bottom] = out[bottom - n : bottom] * np.linspace(1, 0.76, n)[:, None, None]
        if view["paper"][1] <= -view["paper"][3]:
            return out
        paper = self.painter.frame(f)
        for pic, img in self.images:
            if pic["f"] <= f < pic.get("end", len(self.timeline["frames"])):
                place(paper, img, tuple(round(c * paper.shape[1] / self.painter.score["w"]) for c in pic["box"]))
        place(out, paper, view["paper"])
        return out


def pictures(score: dict, take: Path | None) -> None:
    """A photo or the opening frame of a local clip, shared with the storyboard."""
    for pic in score["panel"].get("pictures", ()):
        if not take:
            raise ValueError("the picture needs a project folder")
        path = take / "pictures" / pic["file"]
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
            raise ValueError("put the picture in the project's pictures folder")
        result = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file",
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                "scale=960:960:force_original_aspect_ratio=decrease",
                "-f",
                "image2pipe",
                "-c:v",
                "png",
                "-",
            ],
            capture_output=True,
            timeout=10,
            check=True,
        )
        data = result.stdout
        if not data:
            raise ValueError("the picture cannot be read")
        pic["png"] = base64.b64encode(data).decode()
        im = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        l, t, w, h = pic["box"]
        k = min(w / im.shape[1], h / im.shape[0])
        iw, ih = im.shape[1] * k, im.shape[0] * k
        pic["box"] = [l + (w - iw) / 2, t + (h - ih) / 2, iw, ih]
