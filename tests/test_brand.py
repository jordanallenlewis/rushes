"""The mark and the wordmark's first letter are one shape."""

import re
import runpy
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts/build_brand.py"


def test_every_mark_is_the_wordmarks_r():
    brand = runpy.run_path(str(SCRIPT))
    assert brand["main"](["--check"]) == 0


def test_the_mark_is_only_scaled_and_moved():
    brand = runpy.run_path(str(SCRIPT))
    r = brand["letter_r"]()
    a, b = brand["outline"](r), brand["outline"](brand["fit"](r, 342, 256, 256))
    scales = {round((q[0] - b[0][0]) / (p[0] - a[0][0]), 6) for p, q in zip(a, b, strict=True) if abs(p[0] - a[0][0]) > 1}
    assert len(scales) == 1


def test_the_cloud_mark_cuts_the_same_r_out_of_a_cloud():
    brand = runpy.run_path(str(SCRIPT))
    mark = re.search(r' d="([^"]+)"', (ROOT / "docs/assets/brand/rushes-mark.svg").read_text())[1]
    for name in ("rushes-cloud-mark.svg", "rushes-cloud-mark-white.svg", "rushes-cloud-mark-16.svg"):
        svg = (ROOT / "docs/assets/brand" / name).read_text()
        assert 'fill-rule="evenodd"' in svg
        cloud, r = re.search(r' d="([^"]+)"', svg)[1].split("ZM", 1)
        assert cloud.count("A") == 3
        a = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", mark)]
        b = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", r)]
        assert len(a) == len(b)
        xs = {round((b[i] - b[0]) / (a[i] - a[0]), 2) for i in range(0, len(a), 2) if abs(a[i] - a[0]) > 20}
        assert len(xs) == 1, name  # one scale: the r is only scaled and moved
        xmin, xmax = min(b[::2]), max(b[::2])
        assert 100 < xmin and xmax < 412, name  # the r sits inside the cloud
    assert brand["CLOUD"]["mark"] != brand["CLOUD"]["16"]


def test_the_optical_centre_is_the_documented_point():
    brand = runpy.run_path(str(SCRIPT))
    pts = brand["outline"](brand["fit"](brand["letter_r"](), 342, 256, 256))
    assert [round(v, 1) for v in brand["optical"](pts)] == [245.4, 232.7]
    readme = (ROOT / "docs/assets/brand/README.md").read_text()
    assert "(245.4, 232.7)" in readme and "60 %" in readme


def test_icons_keep_clear_space_after_the_optical_shift():
    brand = runpy.run_path(str(SCRIPT))
    r = brand["letter_r"]()
    for name, (size, share, _ink, _ground) in brand["ICONS"].items():
        pts = brand["outline"](brand["fit"](r, size * share, size / 2, size / 2, "optical"))
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        margin = min(min(xs), min(ys), size - max(xs), size - max(ys))
        need = size * share / 4 if share < brand["TAB"] else 0.5  # browser-tab sizes keep less, but stay inside
        assert margin >= need, f"{name}: {margin:.2f} px from the edge, needs {need:.2f}"
