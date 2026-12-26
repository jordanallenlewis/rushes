"""Build the drawing data of explainer scenes (#1048) in ``src/rushes/data/scenes``: ``icons.json`` and ``world.json``, and
for the maps of made scenes ``coast.json`` and ``relief.png``.

    node -e "import('./package/dist/index.mjs').then(m=>console.log(JSON.stringify(m.icons.map(i=>[i.name,i.categories,i.tags]))))" > names.json
    uv run --with fonttools --with scipy python scripts/scene_data.py <folder>

``<folder>`` holds ``package/`` (the npm package ``@phosphor-icons/core`` 2.1.1, MIT), its ``names.json`` and, from
Natural Earth 5.1.2 (public domain), ``ne_110m_admin_0_countries.geojson``, ``ne_50m_admin_0_countries.geojson`` and
``ne_10m_populated_places_simple.geojson``. ``etopo.nc`` is every fifth point of NOAA's ETOPO1 (public domain):
https://coastwatch.pfeg.noaa.gov/erddap/griddap/etopo180.nc?altitude[(-90):5:(90)][(-180):5:(180)]
Curves become short straight lines on a 1024 grid, so the renderer and the storyboard's player need no path parser.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from fontTools.pens.basePen import BasePen
from fontTools.svgLib.path import parse_path

OUT = Path(__file__).resolve().parents[1] / "src" / "rushes" / "data" / "scenes"
GRID = 4  # 256 units -> 1024
# Signs of a user interface, not things a speaker names. Logos belong to their owners and stay out.
NOT_THINGS = {"arrows", "brands"}
NO = re.compile(
    r"(^|-)(slash|x|minus|plus|check|simple|circle|square|dots?|dashed|align|text|file|folder|letter|number|gender|selection|flip|"
    r"bracket|brackets|superset|subset|member|git|toggle|equals|greater|less|skip|fast|rewind|play|pause|stop|eject|record|"
    r"repeat|shuffle|sort|list|link|cursor|caret|corners|intersect|exclude|unite|union|subtract|columns|rows|grid|sidebar|"
    r"sliders|faders|spinner|dice|text|user|smiley|speaker|cell|wifi|bluetooth|network|battery|hand|device|chat|phone|"
    r"currency|calendar|clock|shield|seal|lock|warning|cloud|music|microphone|map|image|pencil|star|trademark|copyright|"
    r"copyleft|standard|high|four|three|picture|projector|screencast|webcam|monitor|frame|hash|asterisk|sigma|option|command|"
    r"control|tilde|divide|not|math|function|infinity|percent|plusminus|approximate|notches|tabs|textbox|cards|radio|queue|"
    r"placeholder|line|bounding|resize|swap|empty|export|download|upload|sign|share|power|scan|crop|lasso|perspective|"
    r"gradient|shapes|circles|diamonds|squares|triangle|rectangle|octagon|pentagon|hexagon|polygon|parallelogram|sphere|"
    r"trend|chart|logo|finn|alien|lego|ny|wave|waveform|info|question|exclamation|prohibit|checks|checkerboard|at|key-return|backspace|paragraph|"
    r"radical|vignette|layout|kanban|strategy|terminal|code|binary|path|bezier|angle|quotes|subtitles|closed|translate|tray)(-|$)"
)
KEEP = set(
    "hand hand-coins handshake star star-half user users users-three users-four calendar clock shield lock lock-key cloud cloud-rain "
    "cloud-snow cloud-lightning cloud-sun music-notes microphone microphone-stage map-trifold image pencil warning phone "
    "phone-call chat chats-circle device-mobile device-tablet monitor battery-full battery-low folder file file-text link wifi-high "
    "network radio radio-button key play play-circle record dice-five cell-tower cube sphere person person-simple-run "
    "person-simple-walk person-simple-bike person-simple-swim person-simple-ski smiley smiley-sad speaker-high chart-bar "
    "chart-line-up chart-pie-slice question question-mark download upload cards webcam projector-screen device-mobile-camera "
    "crown-simple tree-structure video-camera hard-drive hard-drives waves tray terminal-window seal-check bookmark stack "
    "percent hands-praying hands-clapping traffic-sign road-horizon image-square file-video calendar-check currency-dollar "
    "gender-female gender-male star-four chart-line-down".split()
)


class Flat(BasePen):
    """Straight lines within ``tol`` units of the curves."""

    def __init__(self, tol: float = 0.35) -> None:
        super().__init__(None)
        self.polys: list[list[tuple[float, float]]] = []
        self.tol = tol

    def _moveTo(self, p):  # noqa: ANN001, N802
        self.polys.append([p])

    def _lineTo(self, p):  # noqa: ANN001, N802
        self.polys[-1].append(p)

    def _curveToOne(self, a, b, c):  # noqa: ANN001, N802
        p = self._getCurrentPoint()
        bend = max(
            abs(p[0] - 2 * a[0] + b[0]) + abs(p[1] - 2 * a[1] + b[1]), abs(a[0] - 2 * b[0] + c[0]) + abs(a[1] - 2 * b[1] + c[1])
        )
        n = max(1, min(24, round((0.75 * bend / self.tol) ** 0.5)))
        for k in range(1, n + 1):
            t, u = k / n, 1 - k / n
            self.polys[-1].append(tuple(u**3 * p[i] + 3 * u * u * t * a[i] + 3 * u * t * t * b[i] + t**3 * c[i] for i in (0, 1)))


def polys(d: str) -> list[list[int]]:
    pen = Flat()
    parse_path(d, pen)
    out = []
    for poly in pen.polys:
        pts = [(round(x * GRID), round(y * GRID)) for x, y in poly]
        pts = [p for k, p in enumerate(pts) if p != pts[k - 1]]
        if len(pts) >= 3:
            out.append([v for p in pts for v in p])
    return out


def icons(src: Path) -> dict:
    out = {}
    for name, cats, tags in json.loads((src / "names.json").read_text()):
        if NOT_THINGS & set(cats) or (NO.search(name) and name not in KEEP):
            continue
        tint, line = [], []
        for weight, into in (("duotone", tint), ("light", line)):  # the light lines: large drawings want fine ones
            svg = (src / "package/assets" / weight / f"{name}-{weight}.svg").read_text()
            for tag in re.findall(r"<path[^>]*>", svg):
                if weight == "light" or "opacity" in tag:
                    into.extend(polys(re.search(r'\sd="([^"]+)"', tag).group(1)))  # type: ignore[union-attr]
        words = sorted({t for t in tags if re.fullmatch(r"[a-z][a-z -]*", t)})
        out[name] = {"tags": words, "tint": tint, "line": line}
    return out


def _ring(ring: list, tol: float) -> list[int]:
    """Douglas-Peucker in tenths of a degree."""

    def keep(a: int, b: int) -> list[int]:
        (x0, y0), (x1, y1) = ring[a][:2], ring[b][:2]
        size = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        best, at = tol, None
        for k in range(a + 1, b):
            x, y = ring[k][:2]
            far = abs((x1 - x0) * (y0 - y) - (x0 - x) * (y1 - y0)) / size if size else ((x - x0) ** 2 + (y - y0) ** 2) ** 0.5
            if far > best:
                best, at = far, k
        return [a] if at is None else keep(a, at) + keep(at, b)

    idx = keep(0, len(ring) - 1)
    return [v for k in idx for v in (round(ring[k][0] * 10), round(ring[k][1] * 10))]


# Countries that are also people's given names: the land is drawn, but the word alone never opens a map.
GIVEN_NAMES = {"JOR", "TCD", "GEO"}


def world(src: Path) -> dict:
    lands, south = [], []
    for f in json.loads((src / "ne_110m_admin_0_countries.geojson").read_text())["features"]:
        p, g = f["properties"], f["geometry"]
        parts = [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]
        rings = [r for part in parts for r in (_ring(x, 0.12) for x in part) if len(r) >= 6]
        names = sorted({p[k] for k in ("NAME", "NAME_LONG", "NAME_EN", "ADMIN") if p.get(k)})
        if p["CONTINENT"] == "Antarctica":  # a flat map draws it as wide as the world: only a globe shows it
            south = rings
            continue
        if p["ADM0_A3"] in GIVEN_NAMES:
            names = [p["ADM0_A3"]]
        lands.append(
            {"names": names, "at": [round(p["LABEL_X"], 1), round(p["LABEL_Y"], 1)], "in": p["CONTINENT"], "rings": rings}
        )
    cities: dict[str, list] = {}
    places = json.loads((src / "ne_10m_populated_places_simple.geojson").read_text())["features"]
    for p in sorted((f["properties"] for f in places), key=lambda p: -p["pop_max"]):
        if p["pop_max"] >= 150_000 or p["adm0cap"] or p["worldcity"]:
            cities.setdefault(p["nameascii"], [round(p["longitude"], 1), round(p["latitude"], 1)])
    return {"lands": lands, "south": south, "cities": dict(sorted(cities.items()))}


def coast(src: Path) -> dict:
    """The countries as finely as a map that fills the picture shows them, in hundredths of a degree: a first point and
    the steps from each to the next."""
    lands = []
    for f in json.loads((src / "ne_50m_admin_0_countries.geojson").read_text())["features"]:
        p, g = f["properties"], f["geometry"]
        rings = []
        for part in [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"]:
            for ring in part:
                pts = [(round(x * 100), round(y * 100)) for x, y, *_ in ring]
                pts = [q for k, q in enumerate(pts) if k == 0 or q != pts[k - 1]]
                if len(pts) >= 4:
                    rings.append([*pts[0], *(b - a for one, two in zip(pts, pts[1:]) for a, b in zip(one, two))])
        names = sorted({p[k] for k in ("NAME", "NAME_LONG", "NAME_EN", "ADMIN") if p.get(k)})
        lands.append({"names": [p["ADM0_A3"]] if p["ADM0_A3"] in GIVEN_NAMES else names, "rings": rings})
    return {"lands": lands}


def relief(src: Path) -> bytes:
    """How high the land is, on quarter degrees from 90 north and 180 west: 255 times the root of its share of 8,000 m."""
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    from scipy.io import netcdf_file  # noqa: PLC0415

    z = np.array(netcdf_file(str(src / "etopo.nc"), "r", mmap=False).variables["altitude"][:], np.float32)[::-1]
    z = cv2.resize(np.clip(z[:-1, :-1], 0, 8000), (1440, 720), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".png", np.round(np.sqrt(z / 8000) * 255).astype(np.uint8), [cv2.IMWRITE_PNG_COMPRESSION, 9])[1].tobytes()


if __name__ == "__main__":
    src = Path(sys.argv[1])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, doc in (("icons", icons(src)), ("world", world(src)), ("coast", coast(src))):
        rows = doc.items() if name == "icons" else None
        if rows:
            text = "{\n" + ",\n".join(f"{json.dumps(k)}:{json.dumps(v, separators=(',', ':'))}" for k, v in rows) + "\n}\n"
        else:
            text = json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n"
        (OUT / f"{name}.json").write_text(text, encoding="utf-8")
        print(name, len(rows or doc["lands"]), len(text))
    (OUT / "relief.png").write_bytes(relief(src))
