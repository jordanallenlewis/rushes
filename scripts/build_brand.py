#!/usr/bin/env python3
"""Draw every Rushes mark from one shape: the ``r`` of the wordmark.

``docs/assets/brand/rushes-wordmark.svg`` is the source. The mark is its first letter with the same lean, only scaled
and moved. Run it after changing the wordmark; ``--check`` fails when a file no longer matches.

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


def fit(shape: list[Segment], height: float, cx: float, cy: float) -> list[Segment]:
    """The shape scaled to ``height`` with the middle of its box at (cx, cy)."""
    pts = outline(shape)
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    s = height / (y1 - y0)
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    return [(c, [(cx + (x - mx) * s, cy + (y - my) * s) for x, y in p]) for c, p in shape]


def d(shape: list[Segment], digits: int = 1) -> str:
    return "".join(c + " ".join(f"{round(v, digits):g}" for q in p for v in q) for c, p in shape)


def png(shape: list[Segment], size: int, share: float, ink: str, ground: str | None) -> bytes:
    from PIL import Image, ImageDraw

    k = 8
    mask = Image.new("L", (size * k, size * k))
    ImageDraw.Draw(mask).polygon(outline(fit(shape, size * k * share, size * k / 2, size * k / 2)), fill=255)
    mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    img = Image.new("RGBA", (size, size), ground or (0, 0, 0, 0))
    img.paste(Image.new("RGBA", (size, size), ink), (0, 0), mask)
    if not ground:
        img = Image.new("RGBA", (size, size), ink)
        img.putalpha(mask)
    buf = io.BytesIO()
    (img.convert("RGB") if ground else img).save(buf, "PNG", optimize=True)
    return buf.getvalue()


def ico(shape: list[Segment]) -> bytes:
    from PIL import Image

    imgs = [Image.open(io.BytesIO(png(shape, n, 0.8, "#000000", None))) for n in (48, 32, 16)]
    buf = io.BytesIO()
    imgs[0].save(buf, "ICO", sizes=[(48, 48), (32, 32), (16, 16)], append_images=imgs[1:])
    return buf.getvalue()


def texts() -> dict[Path, str]:
    """Every vector file, by path."""
    r = letter_r()
    big, small = d(fit(r, 342, 256, 256)), d(fit(r, 12.8, 8, 8), 2)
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
    for p in (BRAND / "favicon.svg", ROOT / "site/assets/brand/favicon.svg", ROOT / "ui/public/favicon.svg"):
        out[p] = svg(16, "Rushes", f'{style}\n  <path d="{small}"/>')
    # Lockups: only the first path, the mark, is replaced; the lettering stays as drawn.
    for p in (
        BRAND / "rushes-lockup-horizontal.svg",
        BRAND / "rushes-lockup-horizontal-white.svg",
        BRAND / "rushes-lockup-stacked.svg",
        ROOT / "site/assets/brand/rushes-lockup-horizontal-white.svg",
    ):
        out[p] = re.sub(r'(<path [^>]*?\bd=")[^"]+', rf"\g<1>{big}", p.read_text(encoding="utf-8"), count=1)
    logo = ROOT / "ui/src/components/Logo.svelte"
    out[logo] = re.sub(r'(<path fill="currentColor" d=")[^"]+', rf"\g<1>{big}", logo.read_text(encoding="utf-8"))
    return out


def rasters() -> dict[Path, bytes]:
    r = letter_r()
    touch = png(r, 180, 0.5, "#ffffff", "#000000")
    tab = png(r, 32, 0.8, "#000000", None)
    icon = ico(r)
    return {
        BRAND / "apple-touch-icon-180.png": touch,
        ROOT / "site/assets/brand/apple-touch-icon-180.png": touch,
        ROOT / "ui/public/apple-touch-icon-180.png": touch,
        BRAND / "favicon-16.png": png(r, 16, 0.8, "#000000", None),
        BRAND / "favicon-32.png": tab,
        ROOT / "site/assets/brand/favicon-32.png": tab,
        BRAND / "favicon.ico": icon,
        ROOT / "site/assets/brand/favicon.ico": icon,
        ROOT / "ui/public/favicon.ico": icon,
        BRAND / "github-avatar-500.png": png(r, 500, 0.5, "#ffffff", "#000000"),
        BRAND / "icon-512.png": png(r, 512, 0.668, "#000000", "#ffffff"),
        BRAND / "icon-512-dark.png": png(r, 512, 0.668, "#ffffff", "#000000"),
    }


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
