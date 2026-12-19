"""The mark and the wordmark's first letter are one shape."""

import runpy
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/build_brand.py"


def test_every_mark_is_the_wordmarks_r():
    brand = runpy.run_path(str(SCRIPT))
    assert brand["main"](["--check"]) == 0


def test_the_mark_is_only_scaled_and_moved():
    brand = runpy.run_path(str(SCRIPT))
    r = brand["letter_r"]()
    a, b = brand["outline"](r), brand["outline"](brand["fit"](r, 342, 256, 256))
    scales = {round((q[0] - b[0][0]) / (p[0] - a[0][0]), 6) for p, q in zip(a, b, strict=True) if abs(p[0] - a[0][0]) > 1}
    assert len(scales) == 1
