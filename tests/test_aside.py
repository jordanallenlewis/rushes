"""The speaker moved aside in the render (#1047): the filter and the plan show the same rectangle."""

from __future__ import annotations

import math
import re

import pytest

from rushes.bigtype import place as P
from rushes.render.aside import Framing, framing_filter


def corners(filt: str, n: int, w: int, h: int) -> list[float]:
    out = []
    for k in range(4):
        for axis in "xy":
            e = re.search(rf"[=:]{axis}{k}='([^']*)'", filt).group(1).replace("if(", "iff(")
            env = {"iff": lambda c, a, b: a if c else b, "between": lambda x, a, b: a <= x <= b, "cos": math.cos, "PI": math.pi,
                   "clip": lambda x, a, b: min(b, max(a, x)), "min": min, "W": w, "H": h, "inn": n}  # fmt: skip
            out.append(eval(re.sub(r"\bin\b", "inn", e), {"__builtins__": {}}, env))  # noqa: S307
    return out


def test_the_filter_follows_the_plan():
    v, v2 = P.View(-0.1, 0.02, 1.3), P.View(-0.12, 0.0, 1.2)
    rows = [Framing(100, 160, 100, 240, 16, 15, v.x, v.y, v.s), Framing(160, 240, 100, 240, 16, 15, v2.x, v2.y, v2.s)]
    at = 90
    filt = framing_filter(rows, at, 200)
    for f in (100, 105, 116, 159, 160, 200, 230, 239):
        now = P.between(P.WHOLE, v if f < 160 else v2, P.glide(f, 100, 240, 16, 15))
        x0, y0, x1, y1 = now.x * 1920, now.y * 1080, (now.x + 1 / now.s) * 1920, (now.y + 1 / now.s) * 1080
        assert corners(filt, f - at, 1920, 1080) == pytest.approx([x0, y0, x1, y0, x0, y1, x1, y1], abs=0.01)
    assert "enable='between(n,10,69)+between(n,70,149)'" in filt


def test_no_framing_no_filter():
    assert framing_filter([], 0, 100) == ""
    assert framing_filter([Framing(100, 160, 100, 160, 0, 0, 0.1, 0, 1.2)], 0, 100) == ""
