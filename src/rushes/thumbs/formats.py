"""The layouts a thumbnail can have, each as a small description, and which of them a recording supports (#652).

A `Format` says what it is, what the picture has to show, how many words it takes and where they stand. How it is drawn is
in `rushes.thumbs.draw`. `supported` looks at the material (what is said, the frames, the edit's own cards) and says for
every format whether it fits and why, in words a person reads in ``thumbnails.json`` and in the studio.

Invariants:
- Every format has a description, a need and a reason for or against. Test: tests/test_thumbs_formats.py::test_every_format_says_what_it_needs_and_why
- Data, a detail or a series number is used only when the video itself has it. Test: tests/test_thumbs_formats.py::test_nothing_is_claimed_that_the_video_does_not_have
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np


@dataclass(frozen=True)
class Format:
    id: str
    name: str  # as the studio shows it
    shows: str  # what it is
    needs: str  # what the footage must have
    words: tuple[int, int]  # least and most words
    place: str  # where the words stand


FORMATS: tuple[Format, ...] = (
    Format("number", "Giant number", "one number as large as half the picture", "a number said or shown in the video", (1, 7), "beside the subject"),
    Format("contrast", "Two words", "two views and two words that oppose each other", "two different views and an opposing pair", (2, 4), "at the top of each half"),
    Format("before_after", "Before and after", "the same place or thing twice, side by side", "two views of the same place or thing", (0, 2), "at the top of each half"),
    Format("detail", "Arrow", "a small thing near, and an arrow to it", "a small detail the video talks about, found in the frame", (1, 4), "in the upper corner away from it"),
    Format("callout", "Sticker", "one surprising fact on a sticker", "a surprising fact in one or two words", (1, 2), "in the free upper corner"),
    Format("statement", "Statement", "a short sentence with one word underlined", "two to four words that say something alone", (2, 4), "beside the subject"),
    Format("chart", "Line of a chart", "a face and one line of a chart", "a face and data the video itself shows", (0, 4), "above the line"),
    Format("cinematic", "Picture alone", "one strong frame without words", "a strong frame", (0, 0), "none"),
    Format("episode", "Episode number", "the number of a series, always in the same corner", "a series number", (0, 4), "the number in the upper left corner"),
    Format("object", "One thing", "one thing, large, with its surroundings turned down", "a frame in which one thing stands out", (0, 3), "beside it"),
    Format("staged", "Staged scene", "a made scene with the real person in it", "a local image model", (0, 3), "near the top"),
)  # fmt: skip
BY_ID = {f.id: f for f in FORMATS}
NAMES = tuple(f.id for f in FORMATS)
CHOICES = ("auto", "off", *NAMES)
STRONG = 0.2  # `offer.GOOD_PICTURE`: a frame that carries a thumbnail alone


@dataclass
class Material:
    """What a recording offers: words with their times, frames, cards and numbers. ``shots``: dicts with ``t``, ``kind``,
    ``focus``, ``strength`` and, for a screen, the ``lines`` that were read; ``people``: the speaker's good frames."""

    title: str = ""
    words: list[dict] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    shots: list[dict] = field(default_factory=list)
    people: list[dict] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    number: str = ""
    pairs: list[tuple[int, int]] = field(default_factory=list)  # shots that show the same place, by index, earlier first
    staged: str | None = None  # why no scene can be made; empty when one can


EPISODE = re.compile(r"(?:\b(?:episode|ep\.?|part|day|lesson|chapter)\s*|#)(\d{1,4})\b", re.I)


def series_number(title: str, given: str = "") -> str:
    """The number of a series, from the profile or written as one in the title ("Episode 12", "#12")."""
    found = EPISODE.search(title)
    return given.strip() or (found.group(1) if found else "")


def chart_values(cues: list[dict]) -> list[float]:
    """The numbers of a chart that the edit itself shows, in order; none when there are fewer than three."""
    for cue in cues:
        params = cue.get("params") or {}
        for name in ("values", "points", "series", "data"):
            rows = params.get(name)
            if isinstance(rows, list):
                found = [row.get("value") if isinstance(row, dict) else row for row in rows]
                if len(found) >= 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in found):
                    return [float(v) for v in found]
    return []


def _gray(rgb: np.ndarray) -> np.ndarray:
    small = cv2.cvtColor(cv2.resize(rgb, (192, 108), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
    return cv2.createCLAHE(3.0, (4, 4)).apply(small)


def same_place(one: np.ndarray, other: np.ndarray) -> float:
    """0 to 1: how much of the lines of one picture lie where the other has them, whatever the light. The same place from the
    same side gives 0.45 and more, another place under 0.3."""
    edges = []
    for picture in (one, other):
        gray = cv2.GaussianBlur(_gray(picture), (0, 0), 1.2).astype(np.float32)
        gx, gy = cv2.Sobel(gray, cv2.CV_32F, 1, 0), cv2.Sobel(gray, cv2.CV_32F, 0, 1)
        size = np.hypot(gx, gy) + 1e-3
        edges.append((gx / size, gy / size, np.clip(size / np.quantile(size, 0.9), 0, 1)))
    (ax, ay, a), (bx, by, b) = edges
    best = 0.0
    for dy in range(-4, 5, 2):
        for dx in range(-6, 7, 2):
            shift = np.float32([[1, 0, dx], [0, 1, dy]])
            mx, my, m = (cv2.warpAffine(v, shift, (192, 108)) for v in (bx, by, b))
            weight = np.sqrt(a * m)
            best = max(best, float((np.abs(ax * mx + ay * my) ** 4 * weight).sum() / max(np.sqrt((a.sum()) * (m.sum())), 1e-6)))
    return best


SAME = 0.55
CHANGED = 14.0  # mean difference (0 to 255) two views of one place need, so that a viewer sees what changed


def looks_changed(one: np.ndarray, other: np.ndarray) -> bool:
    small = [
        cv2.GaussianBlur(cv2.resize(p, (64, 36), interpolation=cv2.INTER_AREA), (0, 0), 1.5).astype(np.float32)
        for p in (one, other)
    ]
    return float(np.abs(small[0] - small[1]).mean()) >= CHANGED


def supported(material: Material, ideas: list[dict]) -> dict[str, dict[str, Any]]:
    """For every format whether this recording supports it, and why: ``{id: {fits, why}}``. ``ideas``: what was found to say."""
    found = {name: [idea for idea in ideas if idea["format"] == name] for name in NAMES}
    out: dict[str, dict[str, Any]] = {}

    def say(name: str, fits: object, why: str) -> None:
        out[name] = {"fits": bool(fits), "why": why}

    def quoted(name: str) -> str:
        return " and ".join(f"“{word}”" for word in found[name][0]["words"]) if found[name] else ""

    say(
        "number",
        found["number"],
        f"the video says {quoted('number')}" if found["number"] else "no number with a meaning is said or shown",
    )
    if len(material.shots) + len(material.people) < 2:
        say("contrast", False, "the video shows only one view")
    else:
        say(
            "contrast",
            found["contrast"],
            f"the video says {quoted('contrast')}" if found["contrast"] else "no opposing pair of words is said",
        )
    pair = bool(material.pairs)
    say(
        "before_after",
        pair and found["before_after"],
        "two views of the same place that look different" if pair else "no place or thing is shown twice and changed",
    )
    say(
        "detail",
        found["detail"],
        f"{quoted('detail')}: said, and found on the screen"
        if found["detail"]
        else "no detail that the video talks about was found in a frame",
    )
    say(
        "callout",
        found["callout"],
        f"a fact in few words: {quoted('callout')}" if found["callout"] else "no fact fits into one or two words",
    )
    say(
        "statement",
        found["statement"],
        f"{quoted('statement')} says something alone"
        if found["statement"]
        else "no line of two to four words says something alone",
    )
    data = len(material.values) >= 3
    say(
        "chart",
        data and material.people,
        "a face, and numbers the video shows"
        if data and material.people
        else "the video shows no data"
        if not data
        else "the video shows no face",
    )
    say(
        "cinematic",
        found["cinematic"],
        "a frame that is strong alone" if found["cinematic"] else "no frame is strong enough alone",
    )
    say(
        "episode",
        bool(material.number),
        f"number {material.number} of a series" if material.number else "no series number in the title or the settings",
    )
    say(
        "object",
        found["object"],
        "a frame in which one thing stands out" if found["object"] else "no frame in which one thing stands out",
    )
    say(
        "staged",
        material.staged == "",
        "a local image model is ready" if material.staged == "" else material.staged or "no local image model",
    )
    return out
