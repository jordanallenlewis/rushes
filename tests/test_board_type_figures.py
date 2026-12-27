"""The shade of the large words in the sketch is drawn by the page: the figures it must give come from here (#1047)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes.bigtype import place as P

FIGURES = Path(__file__).parent / "data" / "large-type-shade.json"


@pytest.mark.parametrize("case", json.loads(FIGURES.read_text(encoding="utf-8")), ids=lambda c: c["name"])
def test_the_page_and_the_render_shade_alike(case):
    w, h = case["size"]
    view, tall = P.View(*case["view"]), h > w
    if case["face"]:
        beside = P.slope(w, h, case["face"], case["side"], tall, view, False)
        past = P.border(w, h, case["face"], view)
    else:
        beside, past = P.wash(w, h, case["box"], tall), None
    for x, y, a, b in case["at"]:
        i, j = int(x * w), int(y * h)
        assert float(beside[j, i]) == pytest.approx(a, abs=2e-3)
        assert (float(past[j, i]) if past is not None else 0.0) == pytest.approx(b, abs=2e-3)
