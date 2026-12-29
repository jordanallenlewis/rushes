"""How a scene looks (#1048): colours, faces, sizes and the camera's push, all from the profile's style."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

FONTS = Path(__file__).resolve().parents[1] / "data" / "fonts"


# The pairs of the large spoken type, by the same names: the words' face and the figures'.
FACES = {
    "clean": ("inter/Inter-500.ttf", "inter/Inter-700.ttf"),
    "poster": ("inter/Inter-500.ttf", "Anton-Regular.ttf"),
}


@dataclass(frozen=True)
class Style:
    palette: dict[str, str] = field(default_factory=dict)
    small: str = str(FONTS / "inter" / "Inter-500.ttf")
    big: str = str(FONTS / "inter" / "Inter-700.ttf")
    number: float = 400.0  # the largest a number gets
    label: float = 92.0
    line: float = 9.0
    tracking: float = -0.02
    push: float = 0.08  # how far the camera goes in over the scene
    wrap: int = 20
    made: str = ""  # the material of made scenes (`rushes.scenes.tableau.LOOKS`), when the style has one
    own: str = ""  # the accent somebody chose, "" for the one that comes with the look
    display: str = ""  # the video's title face for a picture of numbers


def _mix(a: str, b: str, k: float) -> str:
    x, y = ([int(c[i : i + 2], 16) for i in (1, 3, 5)] for c in (a, b))
    return "#" + "".join(f"{round(p + (q - p) * k):02x}" for p, q in zip(x, y))


def palette(paper: str, ink: str, accent: str) -> dict[str, str]:
    return {"paper": paper, "ink": ink, "accent": accent, "soft": _mix(paper, accent, 0.22), "deep": _mix(accent, ink, 0.10)}
