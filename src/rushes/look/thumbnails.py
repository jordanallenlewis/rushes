"""Learn a thumbnail style from examples: what 1 to 12 pictures have in common, as settings of the ``poster`` thumbnails.

`read_picture` measures one picture (words by the shape of their letters, a person by the face engine, light and colours),
`propose` says what most of them share, in plain words with how many of them show it, and `save` writes it into a new or an
existing profile. The rows have the shape of `rushes.look.propose`, so the same answers and the same page serve both.

Only numbers are kept: no picture, face, logo, file name or word of an example. What the words say is never read.

Invariants:
- What too few of the examples share is asked and never written unanswered. Test: tests/test_look_thumbnails.py::test_what_the_examples_do_not_share_is_asked
- Every choice of every row is a valid setting. Test: tests/test_look_thumbnails.py::test_every_choice_is_a_valid_setting
- Neither the reading nor the profile holds anything of an example but numbers. Test: tests/test_look_thumbnails.py::test_nothing_of_an_example_is_kept
- Examples that differ give settings that differ, and the settings give thumbnails that read like the examples.
  Test: tests/test_look_thumbnails.py::test_a_thumbnail_made_in_a_style_reads_like_its_examples
"""

from __future__ import annotations

import io
import json
import subprocess
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

from .. import profiles
from ..contract import RushesError
from ..profile_edit import toml_value
from ..thumbs import manner as M
from ..thumbs.band import contrast_ratio, parse_hex
from . import letters as L
from .propose import FACES, _c, chosen, named
from .read import SURE, _around, _faded, apart, clusters, hexed, mean_colour, rgb_of

SCHEMA = "rushes.look-thumbnails/1"
MOST = 12  # pictures
SIDE = 1280  # every picture is read at this width
SMALLEST = 320  # px, the longer side: under that small words are a few pixels tall
MAX_BYTES = 32 << 20
MAX_PIXELS = 50_000_000
LONGEST = 3.0  # the longer side, times the shorter one: no thumbnail is longer, and a sliver read at SIDE would fill the memory
PICTURES = (".jpg", ".jpeg", ".png", ".webp")
FORMATS = ("JPEG", "PNG", "WEBP")
BIG = 1.5  # letters are looked for up to 1.5 times as large as in a video
HEADLINE = 0.45  # rows this share of the largest row's height and more belong to the headline
CAP = 0.04  # and are at least this tall, share of the picture's height
FLAT = 10.0  # levels a drawn letter's inside differs from the one colour, or the one slope of colours, of its row
FEW = 5  # letters: shapes in a picture seldom make a row of so many
FLAT_FEW = 6.0  # and what a shorter row may differ, times how far the picture was enlarged
CRISP = 1.8  # px, the edge of a letter in a sharp picture; a soft copy may differ more, as far as its edges are wider
SOFTEST = 4.0  # times
NEARLY = 0.45  # of the way between two levels: a picture this close to the set's level counts
STRIPS = 8  # lines read once more on their own
MOST_WORDS = 6  # thumbnails.poster.max_words
MIN_CONTRAST = 4.5  # as in `rushes.thumbs.poster`, which moves the words to another colour below it
CLOSE = 0.3  # a face this share of the picture's height is a close view
KEY = "thumbnails.poster."
STYLE = "thumbnails.style"  # KEY's settings are read only when this is "poster"
FONT = {"plain": "inter-regular", "bold": "inter", "narrow": "anton", "serif": "instrument-serif", "heavy-serif": "abril-fatface"}
NOT_READ = [
    "What the words say, and who is in the picture",
    "Arrows, circles, stickers, logos and frames drawn on the picture",
    "Several pictures put together, such as before and after",
]
PLACES = {
    "top": "At the top",
    "bottom": "At the bottom",
    "left": "On the left",
    "right": "On the right",
    "top-left": "At the top left",
    "top-right": "At the top right",
    "bottom-left": "At the bottom left",
    "bottom-right": "At the bottom right",
    "middle": "In the middle",
}


# ------------------------------------------------------------------------------------------------------- one picture
@dataclass(frozen=True)
class Picture:
    """An example at the width it is read at."""

    rgb: np.ndarray
    enlarged: float = 1.0  # how many times its own width that is, 1 for a larger one
    there: np.ndarray | None = None  # where a transparent picture has something; None: everywhere


def is_picture(file: Path) -> bool:
    """Whether a file holds a picture of a kind that is read, whatever its name ends in."""
    try:
        with Image.open(file, formats=FORMATS):
            return True
    except Image.DecompressionBombError:
        return True  # `open_picture` says that it is too large
    except (OSError, ValueError, SyntaxError):
        return False


def _filled(im: Image.Image) -> tuple[Image.Image, np.ndarray]:
    """An RGBA picture on the ground that it stands out from most, so that black words are not lost on black, and
    where it has something."""
    rgba = np.asarray(im, np.uint8)
    there = rgba[..., 3] >= 128
    ground = 0
    if not there.all() and there.any():
        rim = there & (cv2.dilate((~there).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)
        light = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2GRAY).astype(np.float32)

        def clear(g: int) -> tuple[float, float]:  # white words with a black edge need a ground that is neither
            whole, edge = (float(np.percentile(np.abs(light[on] - g), 10)) for on in (there, rim))
            return min(whole, edge), edge

        ground = max((0, 255, 128), key=clear)
    under = Image.new("RGBA", im.size, (ground, ground, ground, 255))
    return Image.alpha_composite(under, Image.fromarray(rgba)).convert("RGB"), there


def open_picture(data: bytes | Path) -> Picture:
    """An example, ready to be read; of an animated one the first picture. Nothing is written."""
    wrong = "this is not a picture Rushes can read"
    if isinstance(data, Path) and (not data.is_file() or data.stat().st_size > MAX_BYTES):
        raise RushesError("usage", f"{wrong}: {data.name}", fix="give a JPEG, PNG or WebP file of up to 32 MB")
    there = None
    try:
        with Image.open(io.BytesIO(data) if isinstance(data, bytes) else data, formats=FORMATS) as im:
            if im.width * im.height > MAX_PIXELS:
                raise RushesError("usage", "the picture is too large", fix="give a copy of up to 50 megapixels")
            if max(im.size) < SMALLEST:
                raise RushesError(
                    "usage",
                    "the picture is too small to be read",
                    fix=f"give one whose longer side has at least {SMALLEST} pixels",
                )
            if max(im.size) > LONGEST * min(im.size):  # before anything is decoded or scaled
                raise RushesError(
                    "usage",
                    f"the picture is too long and thin for a thumbnail ({im.width}x{im.height})",
                    fix=f"give one whose longer side is at most {LONGEST:g} times the shorter one",
                )
            im.load()
            try:
                ImageOps.exif_transpose(im, in_place=True)  # a copy of 50 megapixels is 200 MB
            except Exception:  # noqa: BLE001, S110 - a damaged note about the camera: the picture itself is whole
                pass
            if im.mode.startswith("I"):  # 16 bits of grey: Pillow would cut them off at white
                im = Image.fromarray((np.asarray(im) >> 8).clip(0, 255).astype(np.uint8))
            clear = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
            enlarged = max(1.0, SIDE / im.width)
            size = SIDE, max(1, round(im.height * SIDE / im.width))
            mode = "RGBA" if clear else "RGB"
            im = (im if im.mode == mode else im.convert(mode)).resize(size, Image.Resampling.LANCZOS)
            if clear:
                im, there = _filled(im)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise RushesError("usage", wrong, fix="give a JPEG, PNG or WebP file") from e
    return Picture(np.asarray(im, np.uint8), enlarged, None if there is None or there.all() else there)


def of_video(video: Path) -> Path | bytes | None:
    """The thumbnail that lies with a video: a picture of its name beside it, or the cover picture inside the file."""
    for name in (video.stem, f"{video.stem}-thumbnail", f"{video.stem}-thumb", f"{video.stem}.thumbnail"):
        for ext in PICTURES:
            if (p := video.with_name(name + ext)).is_file():
                return p
    ask = ["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=index:stream_disposition=attached_pic"]
    try:
        out = subprocess.run([*ask, "-of", "json", str(video)], capture_output=True, timeout=60, check=False).stdout
        covers = [s["index"] for s in json.loads(out or b"{}").get("streams", []) if s.get("disposition", {}).get("attached_pic")]
        if covers:
            take = ["ffmpeg", "-v", "error", "-i", str(video), "-map", f"0:{covers[0]}", "-frames:v", "1"]
            made = subprocess.run([*take, "-c:v", "png", "-f", "image2pipe", "-"], capture_output=True, timeout=60, check=False)
            return made.stdout or None
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None
    return None


def _rows(rgb: np.ndarray, side: int) -> list[L.Row]:
    """The rows of letters, also of lines set so close that the next line lies where a video shows the picture: each such line
    is read once more in a strip of its own, with the strip's rims carried on."""
    height = rgb.shape[0]
    out = L.rows(rgb, side=side)
    strips: list[tuple[float, float]] = []
    for light in (True, False):
        for found in L._letters(rgb, light, side):
            for line in L._lines([c for c in found if c.h >= CAP * height]):
                y0, y1 = float(np.median([c.y for c in line])), float(np.median([c.y + c.h for c in line]))
                if (
                    len(line) >= L.LEAST
                    and L._level(line)
                    and not any(abs(y0 - a) + abs(y1 - b) < 0.3 * (y1 - y0) for a, b in strips)
                ):
                    strips.append((y0, y1))
    for y0, y1 in strips[:STRIPS]:
        tall = y1 - y0
        if any(abs(r.base - y1) < 0.3 * tall and r.cap > 0.6 * tall for r in out):
            continue
        a, b, pad = max(0, round(y0 - 0.09 * tall)), min(height, round(y1 + 0.09 * tall)), round(1.8 * tall)
        strip = cv2.copyMakeBorder(rgb[a:b], pad, pad, 0, 0, cv2.BORDER_REPLICATE)
        out += [L.moved(r, pad - a) for r in L.rows(strip, side=side) if abs(r.base + a - pad - y1) < 0.2 * tall]
    return out


def _rings(rgb: np.ndarray, r: L.Row) -> dict:
    """`rushes.look.read._around`, also for letters that nearly touch the picture's side."""
    pad = round(1.3 * r.cap) + 1
    beside = L.Row([replace(c, x=c.x + pad) for c in r.letters], r.light, r.same)
    return _around(cv2.copyMakeBorder(rgb, 0, 0, pad, pad, cv2.BORDER_REPLICATE), beside)


def _drawn(rgb: np.ndarray, r: L.Row, enlarged: float) -> bool:
    """Whether its shapes are filled as letters are, with one flat colour or one slope of colours for the whole row; hands,
    leaves and shadows are not. A small copy smears its letters: what is allowed grows with it, and only the middle of the
    strokes is looked at."""
    soft = float(np.clip(r.cap / L.solid(rgb, r)[1] / CRISP, 1.0, SOFTEST))
    inks, heights = [], []
    for c in r.letters:
        deep = cv2.distanceTransform(np.pad(c.mask, 1).astype(np.uint8), cv2.DIST_L2, 3)[1:-1, 1:-1]
        core = deep >= min(1.0 + soft, 0.6 * float(np.max(deep)))
        if core.sum() > 8:
            inks.append(rgb[c.y : c.y + c.h, c.x : c.x + c.w][core].astype(np.float32))
            heights.append(np.nonzero(core)[0] + c.y)
    if not inks:
        return True
    ink, at = np.concatenate(inks), np.concatenate(heights)
    level = (at - at.min()) * 12 // (int(at.max() - at.min()) + 1)
    off = np.zeros(len(ink), np.float32)
    for i in range(12):
        if (here := level == i).any():
            off[here] = np.abs(ink[here] - np.median(ink[here], axis=0)).max(axis=1)
    ends = np.cumsum([len(i) for i in inks])[:-1]
    spread = float(np.median([float(part.mean()) for part in np.split(off, ends)]))
    return spread <= (FLAT * soft if len(r.letters) >= FEW else FLAT_FEW * min(enlarged, SOFTEST))


def _alone(rgb: np.ndarray, r: L.Row) -> L.Row | None:
    """The row without shapes of the picture that joined it: of another height or colour, or outside the box it stands in."""
    left = [c for c, ok in zip(r.letters, L._good(r)) if ok]
    # a lower shape that stands under a letter is a gap beside it; slanted letters, which reach over each other, are equally tall
    both = lambda a, b: min(a.x + a.w, b.x + b.w) - max(a.x, b.x)  # noqa: E731
    left = [c for c in left if not any(c.h < 0.95 * o.h and o.h * o.w > c.h * c.w and both(o, c) > 0.4 * c.w for o in left)]
    if len(left) < L.LEAST:
        return None
    groups = [g for g in clusters([c.rgb for c in left]) if len(g) >= 2]
    left = [left[i] for i in sorted({i for g in groups for i in g})]
    if len(left) < L.LEAST:
        return None
    row = L.Row(left, r.light)
    under = _rings(rgb, row)["under"]
    if len(under) == len(left):
        same = clusters([u[0] for u in under])[0]
        flat = [i for i in same if under[i][2] < 24]
        if len(flat) >= max(L.LEAST, 0.6 * len(left)):
            row = L.Row([left[i] for i in sorted(same)], r.light)
    return row


def _gaps(rgb: np.ndarray, r: L.Row, main: L.Row) -> bool:
    """Whether a row is the edge between the letters of a line, not its letters: right beside it lies the main row's colour,
    and its own is the one round the main row."""
    if r.light == main.light:
        return False
    mine, other = _rings(rgb, r), _rings(rgb, main)
    beside = lambda a, b: any(apart(c, b["ink"]) < 20 for c in a["rings"][: max(3, len(a["rings"]) // 4)])  # noqa: E731
    return beside(mine, other) and beside(other, mine)


def _letters_there(rgb: np.ndarray, gaps: L.Row, light: bool, enlarged: float) -> L.Row | None:
    """The letters of a line whose gaps, or whose letters and edges in one, were taken for the row."""
    side = round(BIG * min(rgb.shape[:2]))
    rows = [r for some in L._letters(rgb, light, side) for r in L._rows_of(rgb, some, light, L.LEAST) if L._over(r, gaps)]
    rows = [r for r in (_alone(rgb, r) for r in rows) if r and L.share(r) >= 0.8 and _drawn(rgb, r, enlarged)]
    return max(rows, key=L.worth, default=None)


def _headline(rgb: np.ndarray, enlarged: float = 1.0) -> list[L.Row]:
    """The rows of the large words. Small print, a clock and shapes that only look like letters are left out."""
    height, side = rgb.shape[0], min(rgb.shape[:2])
    found = [r for r in _rows(rgb, round(BIG * side)) if r.cap >= CAP * height and L.share(r) >= 0.6]
    found = [r for r in (_alone(rgb, r) for r in found) if r and L.share(r) >= 0.8]
    # shapes far apart, each a word of its own, are no writing
    good = [
        L.worth(r) >= (1.3 if r.cap >= 0.09 * height else 3.0) and 2 * r.words <= len(r.letters) and _drawn(rgb, r, enlarged)
        for r in found
    ]
    doubtful = [r for r, ok in zip(found, good) if not ok]
    found = [r for r, ok in zip(found, good) if ok]
    # the holes in large letters stand in a row as well
    holes = lambda r, o: (
        r.light != o.light
        and r.cap < 0.75 * o.cap
        and o.base - 1.2 * o.cap < r.base < o.base + 0.1 * o.cap
        and o.x0 <= r.x0
        and r.x1 <= o.x1
    )  # noqa: E731, E501
    found = [r for r in found if not any(holes(r, o) for o in found)]
    if not found:
        return []
    main = max(found, key=lambda r: L.worth(r) * r.cap)
    ink = lambda r: mean_colour([c.rgb for c in r.letters])  # noqa: E731
    found = [x for r in found if (x := r if not _gaps(rgb, r, main) else _letters_there(rgb, r, main.light, enlarged))]
    for m in doubtful:  # the gaps of another line, or its letters cut out with the edge round them: they are in there
        if not any(L._over(m, r) for r in found) and (apart(ink(m), ink(main)) < 20 or _gaps(rgb, m, main)):
            found += [r for r in [_letters_there(rgb, m, main.light, enlarged)] if r]
    lines: list[L.Row] = []
    for r in sorted(found, key=L.worth, reverse=True):  # a line that was found twice, or in part once more, is one line
        if not any(L._over(r, o) for o in lines):
            lines.append(r)
    found = sorted(lines, key=lambda r: r.base)

    def near(r: L.Row) -> bool:
        beside = min(r.x1, main.x1) < max(r.x0, main.x0) and apart(ink(r), ink(main)) > 30 and L.worth(r) < 2.5
        return abs(r.base - main.base) <= 5 * main.cap and not beside

    return [r for r in found if HEADLINE * main.cap <= r.cap <= main.cap / HEADLINE and near(r)]


def _tall(r: L.Row) -> float:
    """The height of a row's capitals, also where a capital only begins the line and nearly all letters are small."""
    high = [v for v in r.rises if 1.12 * r.cap < v < 1.65 * r.cap]
    return float(np.median(high)) if high else r.cap


def _case(rows: list[L.Row]) -> str:
    """``upper`` when no row has letters of small height, else ``as_written``; '' with too few letters."""
    got = [sum(0.5 < v / _tall(r) < 0.9 for v in r.rises) / len(r.rises) for r in rows if len(r.letters) >= 3]
    n = sum(len(r.letters) for r in rows)
    return "" if n < 5 or not got else "upper" if float(np.mean(got)) < 0.15 else "as_written"


def _face_of_letters(gray: np.ndarray, rows: list[L.Row]) -> str:
    s = L.mean([x for r in rows if (x := L.shape(gray, r))])
    if s is None:
        return ""
    if s.serif > 0.05:
        return "heavy-serif" if s.pen >= 0.2 else "serif"
    return "narrow" if s.pen >= 0.15 and s.wide <= 0.56 else "bold" if s.pen >= 0.15 else "plain"


def _box(rgb: np.ndarray, r: L.Row, rows: list[L.Row]) -> tuple | None:
    """The colour of a box behind a row: the same all round the letters, and another one above or below, where no other of the
    ``rows`` stands."""
    height, width = rgb.shape[:2]
    tall = _tall(r)
    y0, y1 = max(0, round(r.base - 1.06 * tall)), min(height, round(r.base + 0.06 * tall))
    x0, x1 = max(0, round(r.x0 - 0.06 * tall)), min(width, round(r.x1 + 0.06 * tall))
    on = np.zeros((y1 - y0, x1 - x0), np.uint8)
    for c in r.letters:
        a, b = c.y - y0, c.x - x0
        part = on[max(0, a) : max(0, a + c.h), max(0, b) : max(0, b + c.w)]
        part |= c.mask[max(0, -a) :, max(0, -b) :][: part.shape[0], : part.shape[1]].astype(np.uint8)
    reach = 2 * max(1, round(0.05 * tall)) + 1
    free = rgb[y0:y1, x0:x1][cv2.dilate(on, np.ones((reach, reach), np.uint8)) == 0].astype(np.float32)
    if len(free) < 50:
        return None
    colour = np.median(free, axis=0)
    if float((np.abs(free - colour).max(axis=1) <= 22).mean()) < 0.85:
        return None
    # a wide edge fills the gaps of narrow letters too, but it ends right at them: a box goes on over or under the line
    rims = rgb[max(0, round(y0 - 0.1 * tall)) : max(0, round(y0 - 0.05 * tall)), x0:x1], rgb[round(y1 + 0.05 * tall) : round(y1 + 0.1 * tall), x0:x1]  # fmt: skip
    if not any(float((np.abs(rim - colour).max(axis=2) <= 30).mean()) > 0.7 for rim in rims if rim.size):
        return None
    mine = (float(colour[0]), float(colour[1]), float(colour[2]))
    step = max(6, round(0.1 * tall))
    for upwards, a, b in ((True, y0 - 0.8 * tall, y0), (False, y1, y1 + 0.8 * tall)):
        there = rgb[max(0, round(a)) : max(0, round(b)), x0:x1]
        if len(there) <= 0.5 * tall or any(o is not r and a < o.base and o.base - _tall(o) < b for o in rows):
            continue
        lines = np.median(there, axis=1)
        far = np.median(there[: -round(0.45 * tall)] if upwards else there[round(0.45 * tall) :], axis=(0, 1))
        # a box ends at once, a shade fades away
        most = float(np.abs(lines[step:] - lines[:-step]).max(axis=1).max())
        other = apart((float(far[0]), float(far[1]), float(far[2])), mine) > 14
        if other and most >= 0.6 * float(np.abs(far - colour).max()):
            return mine
    return None


def _behind(rgb: np.ndarray, rows: list[L.Row]) -> tuple[str, tuple | None, bool]:
    """(what lifts the words off the picture, the colour of that box or edge, whether a box is as wide as the picture)."""
    votes: Counter[str] = Counter()
    plates, edges, wide = [], [], 0
    for r in rows:
        if plate := _box(rgb, r, rows):
            votes["box"] += 1
            plates.append(plate)
            y0, y1 = max(0, round(r.base - r.cap)), min(rgb.shape[0], round(r.base))
            ends = np.concatenate([rgb[y0:y1, 2:14].reshape(-1, 3), rgb[y0:y1, -14:-2].reshape(-1, 3)]).astype(np.float32)
            wide += float((np.abs(ends - np.asarray(plate)).max(axis=1) < 24).mean()) > 0.9
            continue
        # an edge: right at the letters black, white or one steady colour, and the picture further away
        p = _rings(rgb, r)
        rings, ink = p["rings"], p["ink"]
        near, far = rings[: max(3, len(rings) // 4)], rings[len(rings) // 2 :]
        if near and far:
            beyond = mean_colour(far)
            edge = max(near, key=lambda c: apart(c, ink))
            plain = (max(edge) < 70 or min(edge) > 190) and apart(edge, ink) > 60
            if not plain:  # a colour stays the same for a while, and is no mixture of the letter and the picture
                steady = [
                    a for a, b in zip(near, near[1:]) if apart(a, b) < 6 and apart(a, ink) > 40 and not _faded(a, ink, beyond)
                ]
                edge = steady[0] if steady else beyond
            stands = apart(edge, beyond) > 22
            votes["stroke" if stands else "shade"] += 1
            edges += [edge] if stands else []
    if not votes:
        return "", None, False
    top = votes.most_common(1)[0][0]
    colours = {"box": plates, "stroke": edges}.get(top)
    return top, mean_colour(colours) if colours else None, wide * 2 > len(plates) > 0


def _place(box: tuple[float, float, float, float]) -> str:
    """Where a block of words stands: a side only when it leaves the other one free."""
    x0, y0, x1, y1 = box
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    side = "left" if x < 0.42 and x1 < 0.7 else "right" if x > 0.58 and x0 > 0.3 else ""
    over, under = y0, 1 - y1  # a tall block belongs to the edge it is much closer to
    level = "top" if y < 0.4 or (y < 0.45 and over < 0.5 * under) else "bottom" if y > 0.6 or (y > 0.55 and under < 0.5 * over) else ""  # fmt: skip
    return "-".join(p for p in (level, side) if p) or "middle"


def _ground(rgb: np.ndarray, off: np.ndarray) -> str:
    """What the picture behind words and person is: one plain colour, soft, or a scene."""
    small = cv2.resize(rgb, (480, round(480 * rgb.shape[0] / rgb.shape[1])), interpolation=cv2.INTER_AREA)
    free = cv2.resize(off.astype(np.uint8), small.shape[1::-1], interpolation=cv2.INTER_NEAREST) == 0
    if free.mean() < 0.2:
        return ""
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    steep = cv2.magnitude(cv2.Sobel(gray, cv2.CV_32F, 1, 0, scale=0.125), cv2.Sobel(gray, cv2.CV_32F, 0, 1, scale=0.125))[free]
    return "plain" if float((steep > 2).mean()) < 0.08 else "soft" if float((steep > 8).mean()) < 0.02 else "scene"


def read_picture(picture: Picture | np.ndarray, faces: Callable[[Image.Image], list | None] | None = None) -> dict:
    """The numbers of one example. ``faces``: the face engine, for tests."""
    from ..thumbs.cutout import detect_faces  # noqa: PLC0415

    of = picture if isinstance(picture, Picture) else Picture(picture)
    rgb = of.rgb
    height, width = rgb.shape[:2]
    rows = _headline(rgb, of.enlarged)
    out: dict[str, Any] = {"aspect": round(width / height, 3), "words": sum(r.words for r in rows)}
    # in a small picture words can be missed, and a few shapes be taken for some: that is no evidence
    out["clear"] = of.enlarged <= 1 or sum(len(r.letters) for r in rows) >= FEW
    off = np.zeros((height, width), bool)
    if rows:
        tops, feet = [r.base - _tall(r) for r in rows], [r.base for r in rows]
        box = (min(r.x0 for r in rows) / width, min(tops) / height, max(r.x1 for r in rows) / width, max(feet) / height)
        for r in rows:
            pad = round(0.35 * r.cap)
            off[max(0, round(r.base - r.cap) - pad) : round(r.base) + pad, max(0, r.x0 - pad) : r.x1 + pad] = True
        inks = [c.rgb for r in rows for c in r.letters]
        groups = clusters(inks)
        ink = mean_colour([inks[i] for i in groups[0]])
        second = next((mean_colour([inks[i] for i in g]) for g in groups[1:] if len(g) >= max(3, 0.15 * len(inks))), None)
        second = second if second and apart(second, ink) > 30 else None
        behind, plate, wide = _behind(rgb, rows)
        if wide:
            y0, y1 = max(0, round((box[1] - 0.05) * height)), round((box[3] + 0.05) * height)
            off[y0:y1] = True
        out |= {
            "place": _place(box),
            "letters": round(max(map(_tall, rows)) / height, 3),
            "case": _case(rows),
            "face": _face_of_letters(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), rows),
            "ink": hexed(ink),
            "second": hexed(second) if second else "",
            "behind": behind,
            "plate": hexed(plate) if plate and behind == "box" else "",
            "edge": hexed(plate) if plate and behind == "stroke" else "",
            "band": wide,
        }
    if of.there is not None:  # what was filled in is nobody's light
        off |= ~of.there
    if of.there is None or (~off).mean() >= 0.2:
        light, full, warm = M.measured(rgb, ~off)
        out |= {"light": round(light, 1), "colours": round(full, 1), "warmth": round(warm, 1)}
    seen = (faces or detect_faces)(Image.fromarray(rgb))
    out["people"] = None if seen is None else len([f for f in seen if f[3] >= 0.08 and (len(f) < 5 or f[4] >= 0.6)])
    if out["people"]:
        x, y, w, h = max(seen or [], key=lambda f: f[3])[:4]
        out |= {"person": "left" if x + w / 2 < 0.42 else "right" if x + w / 2 > 0.58 else "middle", "face_height": round(h, 3)}
        a, b = round((x - 0.7 * w) * width), round((x + 1.7 * w) * width)
        off[max(0, round((y - 0.4 * h) * height)) :, max(0, a) : max(0, b)] = True
    out["ground"] = _ground(rgb, off)
    return out


def read(pictures: list[Picture]) -> dict:
    """The reading of a set: ``{schema, pictures: [numbers]}``."""
    enough(len(pictures))
    return {"schema": SCHEMA, "pictures": [read_picture(p) for p in pictures]}


def enough(n: int) -> None:
    if not 1 <= n <= MOST:
        raise RushesError(
            "usage", f"a thumbnail style is read from 1 to {MOST} pictures, not {n}", fix="choose the most typical ones"
        )


# ------------------------------------------------------------------------------------------------- what they share
def _shared(pictures: list[dict], name: str) -> tuple[Any, float, int, int]:
    """(what most of them have, how sure, how many have it, how many could be read)."""
    values = [p[name] for p in pictures if p.get(name) not in (None, "")]
    if not values:
        return None, 0.0, 0, len(pictures)
    top, n = Counter(values).most_common(1)[0]
    few = {1: 0.8, 2: 0.9}.get(len(values), 1.0)
    return top, n / len(values) * few * min(1.0, 0.5 + len(values) / len(pictures)), n, len(pictures)


def _level(pictures: list[dict], name: str) -> tuple[str, float, int, int]:
    """The level of the set, from its middle picture, and how many are there or nearly there."""
    table = {"light": M.LIGHT, "colours": M.COLOURS, "warmth": M.WARMTH}[name]
    values = [p[name] for p in pictures if name in p]
    top = M.level(float(np.median(values)), table)
    low, high = (t[0] for t in table.values())
    slack = NEARLY * (high - low)
    fits = {list(table)[0]: lambda v: v <= low + slack, list(table)[1]: lambda v: v >= high - slack}
    n = sum(fits.get(top, lambda v: low - slack <= v <= high + slack)(v) for v in values)
    share = n / len(values)
    if any(v <= low for v in values) and any(v >= high for v in values):  # dark and bright ones, say: no manner of the set
        share = min(share, 0.5)
    return top, share * {1: 0.8, 2: 0.9}.get(len(values), 1.0), n, len(values)


def _colour(pictures: list[dict], name: str) -> tuple[str, float, int, int]:
    """The colour that most of the pictures that have one share."""
    values = [rgb_of(p[name]) for p in pictures if p.get(name)]
    if not values:
        return "", 0.0, 0, len(pictures)
    first = clusters(values)[0]
    few = {1: 0.8, 2: 0.9}.get(len(values), 1.0)
    return hexed(mean_colour([values[i] for i in first])), len(first) / len(values) * few, len(first), len(pictures)


def propose(reading: dict) -> dict:
    """``{rows, cannot, not_read, summary, pictures}``: the rows `rushes.look.propose.chosen` takes answers for."""
    every = reading["pictures"]
    worded = [p for p in every if p["words"]]
    rows: list[dict] = []
    cannot: list[dict] = []

    def on(n: int, of: int, what: str = "") -> str:
        where = "the one picture" if of == 1 else f"{n} of {of}"
        return f"{what} on {where}".strip()

    def add(
        id: str, part: str, title: str, says: str, sure: float, seen: str, pick: str, choices: list[dict], **more: Any
    ) -> None:  # noqa: PLR0913
        ask = sure < SURE
        says = f"Perhaps: {says[0].lower()}{says[1:]}" if ask else says
        rows.append(
            {"id": id, "part": part, "title": title, "says": says, "sure": round(sure, 2), "ask": ask, "at": [], "seen": seen}
            | {"guess": pick, "pick": None if ask else pick, "choices": choices}
            | more
        )

    def key(id: str, label: str, **keys: Any) -> dict:
        return _c(id, label, **{(KEY + k).replace(".", "__"): v for k, v in keys.items()})

    few = {1: 0.8, 2: 0.9}.get(len(every), 1.0)
    has = len(worded) * 2 > len(every)
    if has:
        counts = sorted(p["words"] for p in worded)
        real = max(1, round(float(np.percentile(counts, 75))))
        most = min(MOST_WORDS, real)
        near = sum(abs(c - float(np.median(counts))) <= 1 for c in counts) / len(counts)
        fewest = min(counts[0], real)
        word = f"{real}" if fewest == real else f"{fewest} to {real}"
        says = f"{word} large word{'' if real == 1 else 's'} on the picture."
        sure = sum(p["clear"] for p in worded) / len(every) * few * (0.7 + 0.3 * near)
        pick, seen = "same", on(len(worded), len(every), "words")
    else:
        most, says, pick = 3, "No large words.", "none"
        sure = sum(p["clear"] for p in every if not p["words"]) / len(every) * few
        seen = on(len(every) - len(worded), len(every), "none")
        if not all(p["clear"] for p in every):
            cannot.append({"part": "words", "what": "Being sure that a small picture has no words",
                           "instead": f"Give it at least {SIDE} pixels wide, if you have it."})  # fmt: skip
    add("words", "Words", "How many words", says, sure, seen, pick, [
        {"id": "same", "label": f"Up to {most}", "keys": {"thumbnails.style": "poster", KEY + "max_words": most}},
        {"id": "none", "label": "No words", "keys": {"thumbnails.style": "poster", KEY + "max_words": 0}},
    ])  # fmt: skip
    if has and real > MOST_WORDS:
        what, instead = f"{real} words on one picture", f"Rushes writes at most {MOST_WORDS}."
        cannot.append({"part": "words", "what": what, "instead": instead})
    band = False
    if has:
        band = _words(worded, len(every), add, key, on, cannot)
    _picture(every, add, key, on, cannot)
    if any(p["people"] is None for p in every):
        cannot.append(
            {
                "part": None,
                "what": "Looking for people",
                "instead": "No face reader is installed here (`rushes models fetch --core`).",
            }
        )
    doc = {"rows": rows, "cannot": cannot, "not_read": NOT_READ, "pictures": len(every), "band": band}
    return doc | {"summary": summary(doc)}


def _words(worded: list[dict], n_all: int, add: Any, key: Any, on: Any, cannot: list[dict]) -> bool:
    place, sure, n, of = _shared(worded, "place")
    if sure < SURE:  # they may still agree on the height or the side alone
        for part in (("top", "bottom"), ("left", "right")):
            half = [dict(p, place=next((x for x in part if x in p["place"].split("-")), "")) for p in worded]
            other = _shared(half, "place")
            if other[0] and other[2] / len(worded) >= SURE:
                place, sure, n, of = other[0], other[2] / len(worded) * {1: 0.8, 2: 0.9}.get(len(worded), 1.0), other[2], of
                break
    pick = "auto" if place == "middle" else place
    if place == "middle":
        cannot.append(
            {
                "part": "place",
                "what": "Words in the middle of the picture",
                "instead": "They go to the edge where they hide least.",
            }
        )
    add("place", "Words", "Where they stand", f"{PLACES[place]}.", sure, on(n, of), pick, [
        key("auto", "Where they hide least", position="auto"),
        *(key(p, label[label.index("the ") + 4 :].capitalize(), position=p) for p, label in PLACES.items() if p != "middle"),
    ])  # fmt: skip

    face, sure, n, of = _shared(worded, "face")
    if face is not None:
        add("letters", "Words", "Letters", f"{FACES[face][3].split(':')[0]}.", sure, on(n, of), face, [
            key(k, FACES[k][3], font=f, look="bold") for k, f in FONT.items()
        ])  # fmt: skip
    tall = [p["letters"] for p in worded]
    mid = float(np.median(tall))
    alike = sum(abs(t - mid) <= 0.35 * mid for t in tall)
    size = round(min(0.4, max(0.1, mid)), 2)
    add("size", "Words", "Size of the letters", f"{'Very large' if mid >= 0.2 else 'Large' if mid >= 0.13 else 'Rather small'}: {round(100 * mid)} % of the picture's height.",
        alike / len(tall) * {1: 0.8, 2: 0.9}.get(len(tall), 1.0), on(alike, len(tall), "about the same"), "same", [
        key("same", "As in the examples", letters=size),
        key("smaller", "Smaller", letters=round(max(0.1, size * 0.75), 2)),
        key("larger", "Larger", letters=round(min(0.4, size * 1.3), 2)),
    ])  # fmt: skip
    if mid < 0.095:
        cannot.append(
            {
                "part": "size",
                "what": "Letters this small",
                "instead": "They are set at 10 % of the height, so that a phone shows them.",
            }
        )
    case, sure, n, of = _shared(worded, "case")
    if case is not None:
        add("case", "Words", "Capitals", "Everything is in capitals." if case == "upper" else "Capitals and small letters.", sure, on(n, of), case, [
            key("upper", "ALL CAPITALS", case="upper"), key("as_written", "As in the title", case="as_written"),
        ])  # fmt: skip
    ink, sure, n, of = _colour(worded, "ink")
    add("ink", "Colours", "Colour of the words", f"{named(ink).capitalize()}.", sure, on(n, of), "same", [
        key("same", ink, text_color=ink), key("white", "White", text_color="#ffffff"),
    ], custom="colour", sets=[KEY + "text_color"])  # fmt: skip

    behind, sure, n, of = _shared(worded, "behind")
    plate = _colour(worded, "plate")[0]
    edge = _colour([p for p in worded if p.get("edge")], "edge")[0]
    says = {"box": f"The words stand on {named(plate)}." if plate else "", "stroke": f"The letters have an edge round them, {named(edge)}." if edge else "",
            "shade": "The words stand straight on the picture.", None: ""}[behind]  # fmt: skip
    if behind is not None:
        add("behind", "Colours", "What lifts them off the picture", says, sure, on(n, of), behind, [
            key("shade", "A soft shade", behind="shade"), key("stroke", "An edge round the letters", behind="stroke"),
            key("box", "A box", behind="box", **({"accent": plate} if plate else {})),
        ])  # fmt: skip
    drawn = M.Manner(text_color=ink).edge
    if behind == "stroke" and edge and apart(rgb_of(edge), drawn) > 40:
        cannot.append({"part": "behind", "what": f"An edge in {named(edge)}", "instead": f"The edge is drawn {named(hexed(drawn)).split(' (')[0]}."})  # fmt: skip
    band = sum(p["band"] for p in worded) * 2 > len(worded)
    if band:
        cannot.append({"part": "behind", "what": "A band over the whole width", "instead": "The box is as wide as the words."})
    if behind != "box":  # there the accent is the box
        marked = [p for p in worded if p["second"]]
        share = len(marked) / len(worded)
        lone = {1: 0.8, 2: 0.9}.get(len(worded), 1.0)
        second, same, _, _ = _colour(marked, "second") if marked else ("", 0.0, 0, 0)
        if share >= 0.5:
            pick, says = "same", f"Some words are {named(second)}."
            sure, seen = (share * lone if same >= 0.6 else 0.5), on(len(marked), len(worded), "a second colour")
        else:
            pick, says = "none", "All words have one colour."
            sure, seen = (1 - share) * lone, on(len(worded) - len(marked), len(worded), "one colour")
        add("accent", "Colours", "Second colour", says, sure, seen, pick, [
            key("same", second or "#ffd34d", accent=second or "#ffd34d"), key("auto", "From the picture", accent="auto"),
            key("none", "None", accent=ink),
        ], colour=second or "#ffd34d", custom="colour", sets=[KEY + "accent"])  # fmt: skip
    elif any(p["second"] for p in worded):
        cannot.append(
            {
                "part": "accent",
                "what": "A second colour for some words on a box",
                "instead": "Every word on a box has one colour.",
            }
        )
    return band


def _picture(every: list[dict], add: Any, key: Any, on: Any, cannot: list[dict]) -> None:
    known = [p for p in every if p["people"] is not None]
    if known:
        people = [p for p in known if p["people"]]
        lone = {1: 0.8, 2: 0.9}.get(len(known), 1.0)
        if len(people) * 2 > len(known):
            close = [p for p in people if p["face_height"] >= CLOSE]
            pick = "face" if len(close) * 2 > len(people) else "frame"
            n = len(close) if pick == "face" else len(people) - len(close)
            side, _, m, _ = _shared(people, "person")
            crowd = sum(p["people"] == 1 for p in people)
            who = "One person" if crowd * 2 > len(people) else "Several people"
            stands = (
                {"left": " on the left", "right": " on the right", "middle": " in the middle"}[side]
                if m / len(people) >= SURE
                else ""
            )
            says = f"{who}{stands}, {'close up' if pick == 'face' else 'seen from further away'}."
            sure = len(people) / len(known) * n / len(people) * lone
            add("person", "Picture", "The person", says, sure, on(len(people), len(known), "a face"), pick, [
                key("face", "Close up, away from the words", crop="face"), key("frame", "As filmed", crop="frame"),
            ])  # fmt: skip
        else:
            n = len(known) - len(people)
            add("person", "Picture", "The person", "Nobody looks out of the picture.", n / len(known) * lone, on(n, len(known), "no face"), "frame", [
                key("frame", "As filmed", crop="frame"), key("detail", "A close-up of the busiest part", crop="detail"),
                key("face", "Close up on a person, if there is one", crop="face"),
            ])  # fmt: skip
    words = {
        "light": ("Light", {"dark": "Dark pictures.", "bright": "Bright pictures.", "as_shot": "Neither dark nor bright."}, ("Dark", "Bright")),
        "colours": ("Strength of the colours", {"muted": "Quiet colours.", "vivid": "Strong colours.", "as_shot": "Colours of a usual strength."}, ("Muted", "Vivid")),
        "warmth": ("Warmth", {"cool": "Cool, towards blue.", "warm": "Warm, towards orange.", "as_shot": "Neither warm nor cool."}, ("Cool", "Warm")),
    }  # fmt: skip
    for id, (title, says, labels) in words.items():
        if not any(id in p for p in every):  # transparent ones have no light of their own
            continue
        top, sure, n, of = _level(every, id)
        low, high, _ = says
        add(id, "Picture", title, says[top], sure, on(n, of), top, [
            key("as_shot", "As filmed", **{id: "as_shot"}), key(low, labels[0], **{id: low}), key(high, labels[1], **{id: high}),
        ])  # fmt: skip
    ground, _, n, of = _shared(every, "ground")
    if ground in ("plain", "soft") and n * 2 > of:
        what = "A plain background" if ground == "plain" else "A soft, blurred background"
        cannot.append(
            {
                "part": None,
                "what": f"{what} ({on(n, of).removeprefix('on ')})",
                "instead": "The picture behind stays as you filmed it.",
            }
        )


def summary(doc: dict) -> str:
    """The style in a few plain sentences, then what is asked."""
    said = [x["says"] for x in doc["rows"] if not x["ask"] and x["pick"] != "as_shot"]
    asks = [x["title"].lower() for x in doc["rows"] if x["ask"]]
    return " ".join(said) + (f" Not sure about: {', '.join(asks)}." if asks else "")


# ------------------------------------------------------------------------------------------------------- the profile
WHENCE = "read from example thumbnails"


def _belong(doc: dict, answers: dict[str, Any], keys: dict[str, Any], ends_as: Callable[[str], Any]) -> set[str]:
    """Make the settings fit each other once every answer is in, in place: the second colour and the colour of a box depend on
    the colour of the words and on what lifts them. ``ends_as``: what a key will be in the profile, locks and all. Returns
    the keys that were set here."""
    was = dict(keys)
    if not keys:
        return set()
    keys[STYLE] = "poster"
    picks = {x["id"]: answers.get(x["id"], x["pick"]) for x in doc["rows"]}
    ink, accent, behind = KEY + "text_color", KEY + "accent", KEY + "behind"
    text = str(ends_as(ink) or "#ffffff").lower()
    ours = behind in keys and ends_as(behind) == keys[behind]
    if not {ink, accent, behind} & keys.keys():  # examples without words say nothing about their colours
        return {k for k in keys if keys[k] != was.get(k)}
    if ends_as(behind) == "box":
        # "none" speaks of the words, the box needs a colour of its own; and what is to be left is left
        if picks.get("accent") in ("none", "leave"):
            keys.pop(accent, None)
        box = str(ends_as(accent) if accent in keys or not ours else "").lower()
        # words and box both as the examples have them: the painter keeps the box and moves the words
        measured = "accent" not in picks and "ink" not in answers and ink in keys and ends_as(ink) == keys[ink]
        named_by_person = str(answers.get("accent", "none")) not in ("none", "same")  # a colour, "auto" or "leave"
        known = parse_hex(box)
        clash = known is not None and contrast_ratio(known, M.Manner(text_color=text).ink) < MIN_CONTRAST
        if not named_by_person and (not box or (clash and not measured)):
            keys[accent] = hexed(M.ground_for(M.Manner(text_color=text).ink))
    elif picks.get("accent") == "none" or ("accent" not in picks and behind in keys):  # every word in the one colour
        keys[accent] = text
    return {k for k in keys if keys[k] != was.get(k)}


def proposed(doc: dict, answers: dict[str, Any] | None, prof: Any) -> tuple[list[dict], list[dict], list[str]]:
    """What the answers make of a profile: the settings as proposal rows (`rushes.profile_proposal`), the rows a lock of the
    profile keeps from changing, and the ids of the questions still open. The preview and `save` both come from here."""
    from .. import profile_proposal  # noqa: PLC0415

    keys, own, left = chosen(doc, answers)
    said = {o["id"] for o in own}

    def ends_as(k: str) -> Any:
        free = k in keys and profile_proposal.locked(prof, [{"key": k}])[0]
        return keys[k] if free else prof.get(k)

    whose = {k: x for x in doc["rows"] for c in x["choices"] for k in c["keys"]}
    whose |= {k: x for x in doc["rows"] if x["id"] in said for k in x.get("sets", [])}
    fitted = _belong(doc, dict(answers or {}), keys, ends_as)
    rows = []
    for k, v in keys.items():
        x = whose[k]
        why = "your answer" if x["id"] in said else f"{WHENCE}, {x['seen']}, {round(100 * x['sure'])} % sure"
        if k in fitted:
            why = "the settings under thumbnails.poster need it" if k == STYLE else "goes with the other colours"
        rows.append({"key": k, "current": prof.get(k), "proposed": v, "why": why, "row": x["id"], "title": x["title"]})
    rows, held = profile_proposal.locked(prof, rows)
    held = [r for r in held if r["proposed"] != r["current"]]
    if held and not any(r["key"].startswith(KEY) for r in rows):  # all of the style is locked: another kind alone is none of it
        rows = [r for r in rows if r["key"] != STYLE]
    held = [r | {"title": "Kind of thumbnail"} if r["key"] == STYLE else r for r in held]
    return rows, held, left


def shows(rows: list[dict], prof: Any) -> bool:
    """Whether the thumbnails of the profile are of the kind that these settings change; what is locked can keep them from it."""
    return next((r["proposed"] for r in rows if r["key"] == STYLE), prof.get(STYLE)) == "poster"


def save(  # noqa: PLR0913
    reading: dict,
    *,
    name: str = "",
    into: str = "",
    extends: str = "talking-head",
    answers: dict[str, Any] | None = None,
    directory: Path | None = None,
    paths: list[str] | None = None,
) -> dict:
    """Write the style into a new profile ``name`` or into the existing own profile ``into``:
    ``{name, path, open, settings, kept, locked, locked_titles, shows}``. ``kept``: settings that were so already; ``locked``: settings
    a lock of the profile holds back, and what the rows call them; ``shows``: `shows`."""
    from .. import profile_proposal  # noqa: PLC0415
    from ..profile_builder import ProfileBuilderError, ProfileExistsError, profile_slug, publish_text, user_profiles_dir  # noqa: PLC0415

    if bool(name) == bool(into):
        raise RushesError("usage", "say where the style goes", fix="name a new profile, or one of your own that takes it")
    doc = propose(reading)
    if into:
        prof = profiles.load(into, paths)
        profile_proposal.target(prof)
        rows, held, left = proposed(doc, answers, prof)
        seen = shows(rows, prof)
        fresh = [r for r in rows if r["proposed"] != r["current"]]
        path = profile_proposal.write(prof, fresh, provenance="{why}", reason="the style of example thumbnails")
        slug = prof.name
    else:
        try:
            slug = profile_slug(name)
        except ProfileBuilderError as e:
            raise RushesError("usage", str(e), fix="give a name such as my-look") from e
        if (profiles.BUILTIN / f"{slug}.toml").exists():
            raise RushesError("locked", f"{slug} is a built-in profile", fix="choose another name")
        folder = (directory or user_profiles_dir()).expanduser()
        search = [*(paths or []), str(folder)]
        base = profiles.load(extends, search)
        rows, held, left = proposed(doc, answers, base)
        seen = shows(rows, base)
        fresh = rows  # also what the base has today: a later change there is not a change of this style
        try:
            path = publish_text(_text(slug, extends, base, rows), slug, directory=folder, search=paths)
        except ProfileExistsError as e:
            raise RushesError("locked", f"you have a profile {slug} already", fix="save into it, or choose another name") from e
        except ProfileBuilderError as e:
            raise RushesError("usage", str(e), fix="choose another folder") from e
    return {
        "name": slug, "path": str(path), "open": left, "settings": {r["key"]: r["proposed"] for r in fresh},
        "kept": [r["key"] for r in rows if r not in fresh], "locked": [r["key"] for r in held],
        "locked_titles": list(dict.fromkeys(r["title"] for r in held)), "shows": seen,
    }  # fmt: skip


def _text(name: str, extends: str, base: Any, rows: list[dict]) -> str:
    if errs := profiles.value_errors(base, {r["key"]: r["proposed"] for r in rows}):
        raise RushesError("usage", "the style does not fit the settings: " + "; ".join(errs[:3]), fix="choose another answer")
    ref = f"builtin:{extends}" if (profiles.BUILTIN / f"{extends}.toml").is_file() else extends
    lines = [
        f"# {name}: thumbnails in the style of examples, as settings. Change any line; docs/how-to/thumbnail-style.md says how it was read.",
        'description = "Thumbnails in the style of examples"',
        f"extends = {toml_value(ref)}",
        'changelog = ["made from example thumbnails"]',
    ]
    tables: dict[str, list[str]] = {}
    for r in sorted(rows, key=lambda r: r["key"]):
        table, _, last = r["key"].rpartition(".")
        tables.setdefault(table, []).append(f"{last} = {toml_value(r['proposed'])}")
    tables["provenance"] = [f"{json.dumps(r['key'])} = {toml_value(r['why'])}" for r in sorted(rows, key=lambda r: r["key"])]
    for table, body in tables.items():
        lines += ["", f"[{table}]", *body]
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------- a picture of it
def sketch(
    still: Image.Image, get: Callable[[str], Any], words: str = "YOUR *TITLE* HERE", folder: Path | None = None
) -> Image.Image:
    """A still of the person's own recording as a thumbnail with the settings ``get`` gives. ``folder``: the profile's, where a
    font file of its own lies."""
    from ..thumbs.band import headline_words  # noqa: PLC0415
    from ..thumbs.cutout import detect_faces  # noqa: PLC0415
    from ..thumbs.poster import render_poster, resolve_font  # noqa: PLC0415

    names = ("look", "max_words", "font", "position", "accent", "crop", "number", *M.Manner.__dataclass_fields__)
    poster = {k: get(KEY + k) for k in names}
    m = M.Manner.of(poster)
    most = 3 if poster["max_words"] is None else int(poster["max_words"])
    fixed = str(get(KEY + "text") or "").strip()
    if fixed:  # the profile's own line is written also in a style without words
        words, most = fixed, max(1, most)
    line, accent = headline_words([], words, "", max(1, most)) if most else ([], set())
    line = M.as_written(line, [(words if fixed else words.title()).replace("*", "")]) if m.case != "upper" else line
    look = str(poster["look"] or "bold")
    font = resolve_font(str(poster["font"] or get("brand_values.font") or ""), folder, look)[0]  # as the thumbnails stage does
    faces = [
        [f[0] * still.width, f[1] * still.height, f[2] * still.width, f[3] * still.height] for f in detect_faces(still) or []
    ]
    size = int(get("thumbnails.width") or 1280), int(get("thumbnails.height") or 720)
    k = min(1.0, 1280 / max(size))
    canvas = round(size[0] * k), round(size[1] * k)
    return render_poster(
        np.asarray(still.convert("RGB"), np.uint8), canvas, line, accent, faces=faces, look=look,
        position=str(poster["position"] or "auto"), accent=str(poster["accent"] or "auto"),
        font=font, number=str(poster["number"] or ""),
        crop=str(poster["crop"] or "frame"), max_words=max(most, len(line), 1), ocr=False, manner=m,
    ).image  # fmt: skip
