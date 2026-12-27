"""The large words measured on the finished picture (#1047): contrast behind every word on every frame, faces
and hands.

`contrast_of` compares a word's own ink with what lies round its letters, on the delivered frame: the letters' place is
known from ``work/type.json``, so the background is read between and around them. A word is judged from the frame it is
settled to the frame before it leaves; coming in and going out it is faint on purpose.

Invariants:
- A short last word shortens the fade for all. Test: tests/test_bigtype_check.py::test_fast_speech_shortens_the_fade_for_every_word_in_the_block
- An isolated face is checked on both sides. Test: tests/test_bigtype_check.py::test_an_uncertain_face_gets_another_look
- Every word is measured, one that shows only briefly too. Test: tests/test_bigtype_check.py::test_a_brief_word_is_measured
- A word on a bright patch fails and names its frame. Test: tests/test_bigtype_check.py::test_a_bright_patch_behind_a_word_is_found
- The letters of the next line are not the ground of a word. Test: tests/test_bigtype_check.py::test_the_next_line_is_not_the_ground_of_a_word
- A face under a word fails. Test: tests/test_bigtype_check.py::test_a_face_under_a_word_is_found
- A hand under a word fails, one beside it does not. Test: tests/test_bigtype_check.py::test_a_hand_under_a_word_is_found
- The fade at the end of the video is no fault of its words. Test: tests/test_bigtype_check.py::test_a_word_that_goes_with_the_picture_is_judged_before
- A person who comes under a word between two looks is looked at on that very frame. Test: tests/test_bigtype_check.py::test_every_frame_on_which_something_moves_under_a_word_is_looked_at
- What the letters hide is looked for without them. Test: tests/test_bigtype_check.py::test_the_words_are_taken_out_of_the_picture
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from ..caption_scrim import contrast
from . import draw as D

MIN_CONTRAST = 4.5
TOUCHED = 0.02  # a hand is under a word from this share of the word's box: a fingertip, not a stray speck
TOUCHED_AREA = 0.0004  # or from this share of the frame: a small face wholly under a large word
PHONE_W = 360
PHONE_PX = 10.0  # the smallest word's size on a phone-wide picture: capitals of 7 pixels
LOOK_W = 640  # faces and hands are looked for at this width
MOVED = 6.0  # of 255: the picture round a word changed by more than this since the last look, so it is looked at again


@dataclass
class Glyphs:
    """One word's place on the measured frame: its letters and the ground round them."""

    text: str
    f0: int
    f1: int
    y: slice
    x: slice
    ink: np.ndarray
    ground: np.ndarray
    near: np.ndarray
    group: str
    alpha: np.ndarray


def phone_size(size: tuple[int, int]) -> tuple[int, int]:
    w, h = size
    return (PHONE_W, round(h * PHONE_W / w)) if w > PHONE_W else size


def leave_s(g: dict, fps: float, leave: float = D.LEAVE_S) -> float:
    return min(leave, 0.25 * (g["f1"] - max(w["f"] for w in g["words"])) / fps)


def _mask(word: dict, pair: str, drawn: tuple[int, int], size: tuple[int, int]) -> tuple[int, int, np.ndarray]:
    """Reduce the actual letters just as the picture is reduced, including their fraction of a pixel."""
    w, h = drawn
    sp = D.sprite(D.face(pair, word["level"], word["text"]), word["text"], word["x"] * w, word["y"] * h, word["size"] * h)
    x, y = max(0, sp.x), max(0, sp.y)
    right, bottom = min(w, sp.x + sp.mask.shape[1]), min(h, sp.y + sp.mask.shape[0])
    m = sp.mask[y - sp.y : bottom - sp.y, x - sp.x : right - sp.x]
    if size == drawn:
        return x, y, m
    frame = np.zeros((h, w), np.uint8)
    frame[y:bottom, x:right] = m
    small = cv2.resize(frame, size, interpolation=cv2.INTER_AREA)
    x, y = x * size[0] // w, y * size[1] // h
    return x, y, small[y : math.ceil(bottom * size[1] / h), x : math.ceil(right * size[0] / w)].copy()


def glyphs(
    doc: dict,
    size: tuple[int, int],
    lit: tuple[int, int] | None = None,
    *,
    drawn: tuple[int, int] | None = None,
    total: int | None = None,
) -> list[Glyphs]:
    """Every word's letters on a frame of ``size``. ``lit``: the output frames between the fade the video starts with and
    the one it ends with, where words come and go with the whole picture."""
    fps, (w, h) = float(doc["fps"]), size
    into = max(0, math.ceil(0.8 * float(doc["appear_s"]) * fps) - 1)
    rows = []
    for g in doc["groups"]:
        block, letters = len(rows), np.zeros((h, w), bool)
        leave = 0.0 if total is not None and g["f1"] >= total else leave_s(g, fps, float(doc["leave_s"]))
        out = max(0, math.ceil(leave * fps) - 1)
        for word in g["words"]:
            px = word["size"] * h
            x0, y0, m = _mask(word, doc["fonts"]["pair"], drawn or size, size)
            x1, y1 = x0 + m.shape[1], y0 + m.shape[0]
            near = cv2.dilate(m, np.ones((3, 3), np.uint8)) > 0  # the letters and their soft rim
            around = cv2.dilate(m, np.ones((2 * max(3, round(0.16 * px)) + 1,) * 2, np.uint8)) > 0
            ink = m >= 250 if (m >= 250).sum() >= 6 else m >= max(1, int(m.max()) - 30)
            letters[y0:y1, x0:x1] |= near
            f0, f1 = word["f"] + into, g["f1"] - out
            low, high = lit or (0, g["f1"])
            f0, f1 = max(f0, low), min(f1, high)
            if (
                g["f1"] - out <= word["f"] + into and low <= word["f"] and g["f1"] <= high
            ):  # it shows only for a moment: it is judged on the frame it stands out most
                f0 = max(range(word["f"], g["f1"]), key=lambda f: D.strength(f, word["f"], g["f1"], fps, leave)[0])  # noqa: B023
                f1 = f0 + 1
            if f1 > f0 and ink.any():
                rows.append(
                    Glyphs(word["text"], f0, f1, slice(y0, y1), slice(x0, x1), ink, around & ~near, near, str(g.get("id", "")), m)
                )
        for r in rows[block:]:  # lines stand close: a tall letter of the next one is not the ground of this word
            alone = r.ground & ~letters[r.y, r.x]
            r.ground = alone if alone.any() else r.ground
    return rows


def contrast_of(grey: np.ndarray, g: Glyphs, ink: float | None = None) -> float:
    """Compare the letters with their surroundings. While planning, paint the ink on the shaded picture first."""
    part = grey[g.y, g.x]
    letters = part[g.ink]
    if ink is not None:
        letters = letters + (ink - letters) * (g.alpha[g.ink] / 255)
    return contrast(float(np.median(letters)), float(np.percentile(part[g.ground], 98)))


def lowest(
    frames: Iterable[tuple[int, np.ndarray]],
    words: Sequence[Glyphs],
    each: dict[str, float] | None = None,
    phone: Sequence[Glyphs] = (),
) -> tuple[dict | None, int]:
    """The word and frame with the least contrast over ``frames`` (output frame, grey picture), and how many were read.
    ``each`` takes the least of every block, by its id."""
    worst, n = None, 0
    for f, grey in frames:
        n += 1
        views = [(grey, words)]
        if phone:
            size = phone_size((grey.shape[1], grey.shape[0]))
            views.append((cv2.resize(grey, size, interpolation=cv2.INTER_AREA), phone))
        for picture, group in views:
            for g in group:
                if g.f0 <= f < g.f1:
                    c = contrast_of(picture, g)
                    if each is not None:
                        each[g.group] = min(c, each.get(g.group, c))
                    if worst is None or c < worst["contrast"]:
                        worst = {"contrast": c, "frame": f, "word": g.text, "width": picture.shape[1]}
    if worst:
        worst["contrast"] = round(worst["contrast"], 2)
    return worst, n


def _box(w: dict) -> tuple[float, float, float, float]:
    """The ink of a word's line on the frame: left, top, right, bottom."""
    return w["x"], w["y"] - 0.74 * w["size"], w["x"] + w["width"], w["y"] + 0.05 * w["size"]


def without_words(rgb: np.ndarray, f: int, doc: dict, words: Sequence[Glyphs]) -> np.ndarray:
    """The picture with its large words painted over from round their letters: a hand or a face under them is found as
    if they were not there."""
    into, out = (math.ceil(doc[key] * doc["fps"]) for key in ("appear_s", "leave_s"))
    mask = np.zeros(rgb.shape[:2], np.uint8)
    for g in words:
        if g.f0 - into <= f < g.f1 + out:
            mask[g.y, g.x] |= g.near.astype(np.uint8)
    if not mask.any():
        return rgb
    y, x = np.nonzero(mask)
    part = slice(max(0, y.min() - 8), y.max() + 9), slice(max(0, x.min() - 8), x.max() + 9)
    clean = rgb.copy()
    clean[part] = cv2.inpaint(rgb[part], cv2.dilate(mask[part], np.ones((3, 3), np.uint8)), 3, cv2.INPAINT_TELEA)
    return clean


class Looks:
    """Which frames of the finished picture faces and hands are looked for on. Every frame counts: one that shows the same
    round the words as the last one looked at has the same answer, any other is looked at, and so is every ``step``-th."""

    def __init__(self, groups: Sequence[dict], step: int):
        self.groups, self.step = groups, step
        self.last: np.ndarray | None = None
        self.words: tuple = ()

    def wanted(self, f: int, clean: np.ndarray) -> bool:
        """Whether frame ``f`` (RGB, without its words) is looked at."""
        on = [(k, j, w) for k, g in enumerate(self.groups) for j, w in enumerate(g["words"]) if w["f"] <= f < g["f1"]]
        if not on:
            self.last = None
            return False
        h, w = clean.shape[:2]
        small = cv2.resize(clean, (w // 6, h // 6), interpolation=cv2.INTER_AREA).astype(np.float32)
        around = np.zeros(small.shape[:2], bool)
        for _, _, word in on:
            x0, y0, x1, y1 = _box(word)
            around[
                max(0, int((y0 - 0.02) * h / 6)) : math.ceil((y1 + 0.02) * h / 6),
                max(0, int((x0 - 0.02) * w / 6)) : math.ceil((x1 + 0.02) * w / 6),
            ] = True
        names = tuple(x[:2] for x in on)
        moved = (
            self.last is None or names != self.words or not around.any() or float(np.abs(small - self.last)[around].max()) > MOVED
        )
        if moved or f % self.step == 0:
            self.last, self.words = small, names
            return True
        return False


def on_hands(skin: Iterable[tuple[int, np.ndarray]], groups: Sequence[dict]) -> list[dict]:
    """The words that lie on a hand, an arm or a neck: ``skin`` holds an output frame and its mask each."""
    out = []
    for f, mask in skin:
        h, w = mask.shape
        for g in groups:
            for word in (x for x in g["words"] if x["f"] <= f < g["f1"]):
                x0, y0, x1, y1 = _box(word)
                part = mask[max(0, round(y0 * h)) : max(0, round(y1 * h)), max(0, round(x0 * w)) : max(0, round(x1 * w))]
                if part.size and ((share := float(part.mean())) >= TOUCHED or part.sum() >= TOUCHED_AREA * h * w):
                    out.append(
                        {
                            "frame": f,
                            "word": word["text"],
                            "share": round(share, 4),
                            **({} if share >= TOUCHED else {"small": True}),
                            "group": g.get("id", ""),
                        }
                    )
    return out


def confirmed(faces: list | None, fps: float) -> list | None:
    """Faces seen in the same place on two different frames within half a second."""
    if faces is None:
        return None
    half = 0.5 * fps
    near = lambda a, b: abs(a[0] - b[0]) < min(a[2], b[2]) and abs(a[1] - b[1]) < min(a[3], b[3])  # noqa: E731
    return [(f, b) for f, b in faces if any(g != f and abs(g - f) <= half and near(b, c) for g, c in faces)]


def face_hits(faces: list, groups: Sequence[dict], fps: float, seen: set[int], again: Callable[[int], list | None]) -> list[dict]:
    """Check both neighbours of an isolated hit. A clear overlap counts even if the face was fleeting."""
    by_frame: dict[int, list] = {}
    for f, box in faces:
        by_frame.setdefault(f, []).append((f, box))
    out = []
    half = int(fps / 2)
    for f, box in faces:
        hits = covered([(f, box)], groups, mark_small=True)
        if not hits:
            continue
        nearby = [p for k in range(f - half, f + half + 1) for p in by_frame.get(k, [])]
        if (f, box) not in (confirmed(nearby, fps) or []):
            for k in (f - 1, f + 1):
                if k not in seen and (found := again(k)) is not None:
                    seen.add(k)
                    by_frame[k] = found
                    nearby.extend(found)
            if seen.intersection((f - 1, f + 1)) and (f, box) not in (confirmed(nearby, fps) or []):
                hits = [hit for hit in hits if not hit.get("small")]
        out.extend({k: v for k, v in hit.items() if k != "small"} for hit in hits)
    return out


def lasting(hits: list[dict], fps: float) -> list[dict]:
    """The hits of `on_hands` without the small ones seen on a single look: a speck of a colour like skin. A small face or
    a fingertip that is really there shows on a second look within half a second."""
    again = lambda x: any(y["group"] == x["group"] and 0 < abs(y["frame"] - x["frame"]) <= 0.5 * fps for y in hits)  # noqa: E731
    return [{k: v for k, v in x.items() if k != "small"} for x in hits if not x.get("small") or again(x)]


def covered(faces: Iterable[tuple[int, Sequence[float]]], groups: Sequence[dict], *, mark_small: bool = False) -> list[dict]:
    """The faces (output frame, box) that a word's own box touches."""
    out = []
    for f, b in faces:
        for g in groups:
            for w in g["words"]:
                if not (w["f"] <= f < g["f1"]):
                    continue
                x0, y0, x1, y1 = _box(w)
                dx, dy = min(x1, b[0] + b[2]) - max(x0, b[0]), min(y1, b[1] + b[3]) - max(y0, b[1])
                if dx > 0 and dy > 0:
                    hit = {"frame": f, "word": w["text"], "face": [round(float(v), 3) for v in b[:4]], "group": g.get("id", "")}
                    if mark_small and dx * dy < TOUCHED * (x1 - x0) * (y1 - y0):
                        hit["small"] = True
                    out.append(hit)
    return out


def smallest_on_a_phone(doc: dict, groups: Sequence[dict] | None = None) -> float:
    """The smallest word's font size in pixels when the video is ``PHONE_W`` wide."""
    return min(w["size"] for g in groups or doc["groups"] for w in g["words"]) * PHONE_W * doc["height"] / doc["width"]
