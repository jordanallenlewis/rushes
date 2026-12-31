#!/usr/bin/env python3
"""Draw every Rushes mark and icon.

``docs/assets/brand/rushes-wordmark.svg`` is the source. The mark is its first letter with the same lean, only scaled
and moved. The icons of Rushes itself are the ``r`` with its ring (``rushes-ring.svg``, and ``rushes-ring-small.svg``
for 48 px and less), those of Rushes Cloud the plain ``r`` in the cloud (``rushes-cloud-mark.svg``). Run this script after changing one of them. ``--check`` fails when a file no longer matches.

    uv run python scripts/build_brand.py [--check]
"""

from __future__ import annotations

import argparse
import io
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "docs/assets/brand"
Point = tuple[float, float]
Segment = tuple[str, list[Point]]

# Optical centre. The r carries its weight up and to the left, so centred by its box it looks off centre in a tile,
# circle or square. Where it sits alone in one (icons, favicons, avatar), the point put at the tile's centre lies
# OPTICAL of the way from the middle of its box to its centre of weight, judged by eye. On the 512 mark that is
# (245.4, 232.7): box centre (256, 256), centre of weight (238.4, 217.2). Lockups beside text keep the box centre.
OPTICAL = 0.6


def letter_r() -> list[Segment]:
    """The wordmark's ``r`` in its own coordinates, with the lean applied."""
    svg = (BRAND / "rushes-wordmark.svg").read_text(encoding="utf-8")
    skew = re.search(r"skewX\((-?[\d.]+)\)", svg)
    path = re.search(r'<path d="([^"]+)"', svg)
    if not skew or not path:
        raise SystemExit("build_brand: no leaning r in rushes-wordmark.svg")
    lean = math.tan(math.radians(float(skew[1])))
    tokens = re.findall(r"[A-Za-z]|-?\d+(?:\.\d+)?", path[1])
    out: list[Segment] = []
    x = y = 0.0
    cmd, i = "", 0
    while i < len(tokens):
        if tokens[i].isalpha():
            cmd, i = tokens[i], i + 1
            if cmd == "Z":
                out.append(("Z", []))
                continue
        size = {"M": 2, "L": 2, "C": 6, "H": 1, "V": 1}[cmd]
        n = [float(t) for t in tokens[i : i + size]]
        i += size
        if cmd == "H":
            pts = [(n[0], y)]
        elif cmd == "V":
            pts = [(x, n[0])]
        else:
            pts = list(zip(n[::2], n[1::2], strict=True))
        x, y = pts[-1]
        out.append(({"M": "M", "C": "C"}.get(cmd, "L"), [(px + lean * py, py) for px, py in pts]))
    return out


def drawing(name: str) -> list[list[Segment]]:
    """The figures of a file whose one path has only absolute M, L, C and Z."""
    path = re.search(r' d="([^"]+)"', (BRAND / name).read_text(encoding="utf-8"))
    if not path:
        raise SystemExit(f"build_brand: no path in {name}")
    figures: list[list[Segment]] = []
    for cmd, numbers in re.findall(r"([MLCZ])([^MLCZ]*)", path[1]):
        n = [float(t) for t in re.findall(r"-?\d+(?:\.\d+)?", numbers)]
        if cmd == "M":
            figures.append([])
        figures[-1].append((cmd, list(zip(n[::2], n[1::2], strict=True))))
    return figures


def across(figures: list[list[Segment]], width: float, cx: float, cy: float) -> list[Segment]:
    """The figures scaled to ``width`` with the middle of their common box at (cx, cy)."""
    pts = [p for f in figures for p in outline(f)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    s, mx, my = width / (max(xs) - min(xs)), (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return [(c, [(cx + (x - mx) * s, cy + (y - my) * s) for x, y in p]) for f in figures for c, p in f]


def outline(shape: list[Segment], steps: int = 48) -> list[Point]:
    """The shape as one polygon."""
    pts: list[Point] = []
    for cmd, p in shape:
        if cmd == "C":
            a, (b, c, d) = pts[-1], p
            for k in range(1, steps + 1):
                t = k / steps
                w = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3)
                pts.append(tuple(sum(m * q[j] for m, q in zip(w, (a, b, c, d), strict=True)) for j in (0, 1)))  # type: ignore[arg-type]
        else:
            pts += p
    return pts


def box(pts: list[Point]) -> tuple[float, float, float]:
    """The middle of the polygon's box, and the box's height."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(ys) - min(ys)


def weight(pts: list[Point]) -> Point:
    """The polygon's centre of weight (its centroid)."""
    a = x = y = 0.0
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
        k = x0 * y1 - x1 * y0
        a, x, y = a + k, x + (x0 + x1) * k, y + (y0 + y1) * k
    return x / (3 * a), y / (3 * a)


def optical(pts: list[Point]) -> Point:
    """Where the polygon looks centred: OPTICAL of the way from the middle of its box to its centre of weight."""
    mx, my, _ = box(pts)
    wx, wy = weight(pts)
    return mx + OPTICAL * (wx - mx), my + OPTICAL * (wy - my)


def fit(shape: list[Segment], height: float, cx: float, cy: float, centre: str = "box") -> list[Segment]:
    """The shape scaled to ``height`` with the middle of its box (or, with ``centre="optical"``, the point where it
    looks centred) at (cx, cy)."""
    pts = outline(shape)
    mx, my, h = box(pts)
    if centre == "optical":
        mx, my = optical(pts)
    s = height / h
    return [(c, [(cx + (x - mx) * s, cy + (y - my) * s) for x, y in p]) for c, p in shape]


def d(shape: list[Segment], digits: int = 1) -> str:
    return "".join(c + " ".join(f"{round(v, digits):g}" for q in p for v in q) for c, p in shape)


def png(figures: list[list[Segment]], size: int, share: float, ink: str, ground: str | None) -> bytes:
    """The drawing alone in a square tile, ``share`` of its width, in the middle. The parts of a figure that lie in
    another one are holes."""
    from PIL import Image, ImageChops, ImageDraw

    k = 8
    mask = Image.new("1", (size * k, size * k))
    shape = across(figures, size * k * share, size * k / 2, size * k / 2)
    starts = [i for i, (c, _) in enumerate(shape) if c == "M"] + [len(shape)]
    for i, j in zip(starts, starts[1:], strict=False):
        one = Image.new("1", mask.size)
        ImageDraw.Draw(one).polygon(outline(shape[i:j]), fill=1)
        mask = ImageChops.logical_xor(mask, one)
    mask = mask.convert("L").resize((size, size), Image.Resampling.LANCZOS)
    img = Image.new("RGBA", (size, size), ground or (0, 0, 0, 0))
    img.paste(Image.new("RGBA", (size, size), ink), (0, 0), mask)
    if not ground:
        img = Image.new("RGBA", (size, size), ink)
        img.putalpha(mask)
    buf = io.BytesIO()
    (img.convert("RGB") if ground else img).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def mac_icon(figures: list[list[Segment]]) -> str:
    """The app icon for a Mac, which draws an icon as it is: a tile of 824 on 1024 with Apple's corner, not a full
    square. A hairline keeps the dark tile's edge on a dark desktop."""

    def tile(inset: float) -> str:
        a, b = 100 + inset, 924 - inset
        r = 185.4 - inset
        corners = []
        # one corner, measured from it: along the edge that comes in, then along the one that goes out
        for x, y, ix, iy, ox, oy in ((b, a, -1, 0, 0, 1), (b, b, 0, -1, -1, 0), (a, b, 1, 0, 0, -1), (a, a, 0, 1, 1, 0)):

            def p(i: float, o: float) -> str:
                return f"{x + (ix * i + ox * o) * r:.1f} {y + (iy * i + oy * o) * r:.1f}"  # noqa: B023 (used at once)

            corners.append(
                f"{p(1.52866, 0)}C{p(1.08849, 0)} {p(0.86841, 0)} {p(0.63149, 0.07491)}"
                f"C{p(0.37282, 0.16906)} {p(0.16906, 0.37282)} {p(0.07491, 0.63149)}"
                f"C{p(0, 0.86841)} {p(0, 1.08849)} {p(0, 1.52866)}"
            )
        return "M" + "L".join(corners) + "Z"

    mark = d(across(figures, 824 * 0.72, 512, 512))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024" role="img" '
        f'aria-label="Rushes">\n  <path fill="#0b0b0c" d="{tile(0)}"/>\n'
        f'  <path fill="none" stroke="#ffffff" stroke-opacity=".16" stroke-width="6" d="{tile(3)}"/>\n'
        f'  <path fill="#ffffff" d="{mark}"/>\n</svg>\n'
    )


def ico(figures: list[list[Segment]]) -> bytes:
    from PIL import Image

    imgs = [Image.open(io.BytesIO(png(figures, n, TAB, "#000000", None))) for n in (48, 32, 16)]
    buf = io.BytesIO()
    imgs[0].save(buf, "ICO", sizes=[(48, 48), (32, 32), (16, 16)], append_images=imgs[1:])
    return buf.getvalue()


# Share of the tile's width the drawing fills. The browser-tab sizes keep less clear space.
TAB = 0.93
RING, SMALL, CLOUD = "rushes-ring.svg", "rushes-ring-small.svg", "rushes-cloud-mark.svg"
ICONS = {  # file: (drawing, size, share, ink, ground)
    "apple-touch-icon-180.png": (RING, 180, 0.7, "#ffffff", "#000000"),
    "icon-512.png": (RING, 512, 0.74, "#000000", "#ffffff"),
    "icon-512-dark.png": (RING, 512, 0.74, "#ffffff", "#000000"),
    "favicon-16.png": (SMALL, 16, TAB, "#000000", None),
    "favicon-32.png": (SMALL, 32, TAB, "#000000", None),
    "cloud-apple-touch-icon-180.png": (CLOUD, 180, 0.72, "#ffffff", "#000000"),
    "cloud-icon-512-dark.png": (CLOUD, 512, 0.74, "#ffffff", "#000000"),
    "cloud-favicon-32.png": (CLOUD, 32, TAB, "#000000", None),
}


def texts() -> dict[Path, str]:
    """Every vector file, by path."""
    r = letter_r()
    big, small = d(fit(r, 342, 256, 256)), d(fit(r, 12.8, 8, 8), 2)
    ring, tight = drawing(RING), drawing(SMALL)
    out: dict[Path, str] = {}

    def svg(size: int, label: str, body: str) -> str:
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
            f'role="img" aria-label="{label}">\n  {body}\n</svg>\n'
        )

    out[BRAND / "rushes-mark.svg"] = svg(512, "Rushes mark", f'<path fill="#000000" d="{big}"/>')
    white = svg(512, "Rushes mark in white", f'<path fill="#ffffff" d="{big}"/>')
    out[BRAND / "rushes-mark-white.svg"] = out[ROOT / "site/assets/brand/rushes-mark-white.svg"] = white
    out[BRAND / "rushes-mark-16.svg"] = svg(16, "Rushes mark for 16 pixels", f'<path fill="#000000" d="{small}"/>')
    style = "<style>path{fill:#000000}@media (prefers-color-scheme:dark){path{fill:#ffffff}}</style>"
    tab = d(across(tight, 16 * TAB, 8, 8), 2)
    for p in (BRAND / "favicon.svg", ROOT / "site/assets/brand/favicon.svg", ROOT / "ui/public/favicon.svg"):
        out[p] = svg(16, "Rushes", f'{style}\n  <path d="{tab}"/>')
    cloud = d(across(drawing(CLOUD), 16 * TAB, 8, 8), 2)
    out[BRAND / "cloud-favicon.svg"] = svg(16, "Rushes Cloud", f'{style}\n  <path fill-rule="evenodd" d="{cloud}"/>')
    for name in ("rushes-ring", "rushes-cloud-mark"):
        black = (BRAND / f"{name}.svg").read_text(encoding="utf-8")
        out[BRAND / f"{name}-white.svg"] = black.replace('fill="#000000"', 'fill="#ffffff"')
    out[BRAND / "icon-mac.svg"] = mac_icon(ring)
    word = (BRAND / "rushes-wordmark.svg").read_text(encoding="utf-8")
    white = word.replace('fill="#000000"', 'fill="#ffffff"')
    out[BRAND / "rushes-wordmark-white.svg"] = out[ROOT / "site/assets/brand/rushes-wordmark-white.svg"] = white
    letters = re.search(r'<g fill="#000000"(.*)</g>', word, re.S)
    if not letters:
        raise SystemExit("build_brand: no lettering in rushes-wordmark.svg")
    name = ROOT / "ui/src/components/Wordmark.svelte"
    drawn = f'<g fill="currentColor"{letters[1]}</g>'
    out[name] = re.sub(r"<g .*</g>", lambda _: drawn, name.read_text(encoding="utf-8"), flags=re.S)
    logo = ROOT / "ui/src/components/Logo.svelte"
    out[logo] = re.sub(r'(<path fill="currentColor" d=")[^"]+', rf"\g<1>{d(across(tight, 484, 256, 256))}", logo.read_text(encoding="utf-8"))
    return out


def rasters() -> dict[Path, bytes]:
    out = {BRAND / name: png(drawing(file), *spec) for name, (file, *spec) in ICONS.items()}
    for p in (ROOT / "site/assets/brand/apple-touch-icon-180.png", ROOT / "ui/public/apple-touch-icon-180.png"):
        out[p] = out[BRAND / "apple-touch-icon-180.png"]
    out[ROOT / "site/assets/brand/favicon-32.png"] = out[BRAND / "favicon-32.png"]
    icon = ico(drawing(SMALL))
    for p in (BRAND / "favicon.ico", ROOT / "site/assets/brand/favicon.ico", ROOT / "ui/public/favicon.ico"):
        out[p] = icon
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="fail if a vector file does not match the wordmark")
    args = ap.parse_args(argv)
    want = texts()
    if args.check:
        bad = [str(p.relative_to(ROOT)) for p, t in want.items() if p.read_text(encoding="utf-8") != t]
        if bad:
            print("build_brand: not drawn from the wordmark's r: " + ", ".join(bad), file=sys.stderr)
        return 1 if bad else 0
    for p, t in want.items():
        p.write_text(t, encoding="utf-8")
    for p, b in rasters().items():
        p.write_bytes(b)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
