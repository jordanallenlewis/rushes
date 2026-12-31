"""What somebody who judges gets to see: only the finished thing, in one shape, whichever version made it.

No titles, reasons, notes or file names of a version are shown: they would give away which one it is, and a viewer of the
video never sees them. The same shapes also give the deliberately worse copies the judge is tested with.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from rushes import fonts
from rushes.storyboard import edits, run_on

from .recordings import load

LARGEST = 1920  # larger pictures are made smaller at once: nobody gets to see them larger than this
PARTS_MOST = 400  # of a storyboard; a sheet of more is no picture any more
SHEET_W = 1536  # the widest picture the usual models look at without shrinking it
SHOWABLE = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".webm", ".mov"}
FEED_W = 168  # a thumbnail in a list of videos on a phone
GREY = (236, 237, 240)
INK = (24, 26, 30)
JOINS = {"dissolve": "a soft blend", "dip": "a dip to black", "whip": "a whip pan", "zoom": "a zoom", "slide": "a slide"}


@dataclass(frozen=True)
class Part:
    """One part of a storyboard as a viewer meets it."""

    seconds: float
    heard: str
    seen: str
    words: str = ""  # on the screen
    join: str = ""  # how it goes over into the next one; a plain cut is not worth a word
    picture: Image.Image | None = field(default=None, compare=False)
    more: tuple[Image.Image | None, ...] = field(default=(), compare=False)

    @property
    def pictures(self) -> tuple[Image.Image | None, ...]:
        return (self.picture, *self.more)


@dataclass(frozen=True)
class Storyboard:
    parts: tuple[Part, ...]
    decisions: tuple = field(default=(), repr=False)

    def text(self) -> str:
        rows, at = [f"{len(self.parts)} parts, {_clock(sum(p.seconds for p in self.parts))} long"], 0.0
        for k, p in enumerate(self.parts, 1):
            rows.append(f"{k}. at {_clock(at)}, {p.seconds:.0f} s")
            rows.append(f'   heard: "{p.heard}"' if p.heard else "   heard: no words")
            rows.append(f"   seen: {p.seen}")
            rows += [f'   words on the screen: "{p.words}"'] if p.words else []
            rows += [f"   then {p.join}"] if p.join else []
            at += p.seconds
        return "\n".join(rows)

    def sheet(self, label: str) -> Image.Image:
        """One still per view, numbered by part, in reading order."""
        cells = [(n, pic) for n, p in enumerate(self.parts, 1) for pic in p.pictures]
        cols = min(4, len(cells))
        w = (SHEET_W - 16) // 4
        size = (w - 16, round((w - 16) * 9 / 16))
        h = size[1] + 44
        sheet = Image.new("RGB", (16 + cols * w, 64 + h * -(-len(cells) // cols)), GREY)
        _label(sheet, label)
        d = ImageDraw.Draw(sheet)
        for k, (n, picture) in enumerate(cells):
            x, y = 16 + k % cols * w, 60 + k // cols * h
            d.text((x, y), str(n), font=_font(22, True), fill=INK)
            sheet.paste(_fit(picture or _no_picture(), size), (x, y + 28))
        return sheet


@dataclass(frozen=True)
class Thumbnails:
    pictures: tuple[Image.Image, ...]

    def text(self) -> str:
        n = len(self.pictures)
        return f"{n} thumbnail{'' if n == 1 else 's'}, large and again as small as in a list on a phone"

    def sheet(self, label: str) -> Image.Image:
        """Large for the craft, and at the size people really meet them."""
        w = (SHEET_W - 64) // 3
        n = len(self.pictures)
        h = round(w * 9 / 16)
        sheet = Image.new("RGB", (16 + n * (w + 16), 60 + h + 24 + round(FEED_W * 9 / 16) + 16), GREY)
        _label(sheet, label)
        for k, p in enumerate(self.pictures):
            sheet.paste(_fit(p, (w, h)), (16 + k * (w + 16), 60))
            sheet.paste(_fit(p, (FEED_W, round(FEED_W * 9 / 16))), (16 + k * (w + 16), 60 + h + 24))
        return sheet


Side = Storyboard | Thumbnails


def _one_line(text: object, most: int = 600) -> str:
    """Words of a version or a recording on one line, unable to look like the frame around them."""
    whole = str(text or "").encode("utf-8", "replace").decode()  # half a letter cannot be sent
    return re.sub(r"={3,}", "=", " ".join(whole.split()))[:most]


def _clock(t: float) -> str:
    return f"{int(t + 0.5) // 60}:{int(t + 0.5) % 60:02d}"


def _font(px: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(fonts.BOLD if bold else fonts.REGULAR), px)


def _label(sheet: Image.Image, label: str) -> None:
    if label:
        ImageDraw.Draw(sheet).text((16, 10), label, font=_font(36, True), fill=INK)


def _fit(im: Image.Image, size: tuple[int, int]) -> Image.Image:
    """The whole picture in this box, on a dark ground when it has another shape."""
    return ImageOps.pad(im.convert("RGB"), size, Image.Resampling.LANCZOS, color=(17, 18, 21))


def _no_picture() -> Image.Image:
    im = Image.new("RGB", (640, 360), (60, 63, 70))
    ImageDraw.Draw(im).text((320, 180), "no picture yet", font=_font(40), fill=(200, 203, 210), anchor="mm")
    return im


def jpeg(im: Image.Image, quality: int = 88) -> bytes:
    out = io.BytesIO()
    im.save(out, "JPEG", quality=quality)  # drawn anew: nothing the version wrote into its file comes along
    return out.getvalue()


# ------------------------------------------------------------------------------------------------- what a version made
@lru_cache(maxsize=256)
def _checksum(path: Path, _size: int, _changed: int) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()[:20]


def _still(path: Path, t: float, kept: Path, room: float = 1.0) -> Image.Image | None:
    """One frame of a recording, kept for the next time."""
    if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        with Image.open(path) as im:
            return ImageOps.exif_transpose(im).convert("RGB")
    info = path.stat()
    dst = kept / f"{_checksum(path, info.st_size, info.st_mtime_ns)}-{t:.6f}-{room:.6f}.jpg"
    if not dst.is_file():
        kept.mkdir(parents=True, exist_ok=True)
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.6f}", "-i", str(path), "-frames:v", "1"]
        got = subprocess.run([*cmd, "-vf", f"trim=end={room:.6f},scale=768:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "-"],
                             capture_output=True).stdout  # fmt: skip
        if not got:
            return None
        part = dst.with_suffix(f".{random.getrandbits(32):08x}.part")
        part.write_bytes(got)
        part.replace(dst)
    with Image.open(dst) as im:
        return im.convert("RGB")


def _shown(seen: dict, at: dict, folders: tuple[Path, ...], middle: float) -> tuple[str, Path | None, float]:
    """(in words, the file it comes from, the second in it) of what a part shows."""
    kind = _one_line(seen.get("kind") or "speaker")
    shows = _one_line(seen.get("shows")).rstrip(".")
    if kind == "sound":
        return "no picture", None, 0.0
    if kind in ("speaker", "scene"):
        what = "the speaker on camera" if kind == "speaker" else "what was filmed at that moment"
        return what + (f": {shows}" if shows else ""), _found(at["file"], folders), middle
    # a clip, a still, or a kind of picture this file does not know yet: what it shows and what it is made from
    named = next((str(seen[k]) for k in ("file", "picture", "image", "path") if isinstance(seen.get(k), str)), "")
    file = _found(named, folders)
    stem = (
        _one_line(re.sub(r"[-_]+", " ", Path(named).stem))
        if file and file.parent == folders[0] and kind not in edits.PICTURES
        else ""
    )
    # the name of a recording says something; the name a version gave its own picture could tell which version it is
    what = shows or _one_line(seen.get("say") or seen.get("text")) or (f"another recording: {stem}" if stem else f"a {kind}")
    return what, file, middle


def _found(name: object, folders: tuple[Path, ...]) -> Path | None:
    """The file of that name, in the recording or among the pictures the version made itself."""
    plain = Path(str(name or "").replace("\\", "/")).name
    names = (own_name(str(name)), plain) if plain else ()
    return next((f / n for n in names for f in folders if (f / n).is_file()), None)


def own_name(name: str) -> str:
    """How a picture the version made is kept: two of them may have the same name in different folders."""
    return f"{hashlib.sha256(name.encode()).hexdigest()[:16]}{Path(name).suffix.lower()}"


class Unknown(Exception):
    """The result has another shape than this file knows: that says nothing about how good it is."""


def _filmed(seen: dict, spans: list[list[float]], start: float, stop: float) -> tuple[dict, float, float, float]:
    """At a cut the next frame belongs to the stretch after the cut."""
    played = (start + stop) / 2
    duration = stop - start
    for a, b in spans:
        if played < b - a - 1e-6:
            return seen, duration, a + played, min(b - a - played, duration / 2)
        played = max(0.0, played - (b - a))
    raise Unknown("the storyboard gives no kept footage for this moment")


def _moments(b: dict, seconds: float) -> list[tuple[dict, float, float, float]]:
    """Each view, its length, where to seek and how long until the next cut."""
    at, seen = b["at"], b.get("seen") or {"kind": "speaker"}
    if seen.get("kind") == "missing":
        seen = seen.get("until_then") or {"kind": "speaker"}
    t0 = float(at["t0"])
    t1 = float(at.get("t1", t0 + seconds))
    trims = b["heard"].get("trims", [])
    if not (0 <= t0 < t1 < math.inf and 0 < seconds < 86400) or any(not 0 <= a < z < math.inf for a, z in trims):
        raise Unknown("the times of this part cannot be read")
    spans = edits._spans(None, t0, t1, sorted(trims))
    end = round(sum(z - a for a, z in spans), 6)
    if not end:
        raise Unknown("the storyboard leaves no footage in this part")
    own = (
        seen.get("file") == at["file"]
        and seen.get("from", t0) == t0
        and not any(k in seen for k in ("hold", "otherwise", "start", "more"))
    )
    if own or seen.get("kind", "speaker") in ("speaker", "scene", "sound"):
        return [_filmed(seen, spans, 0, end)]
    behind = seen.get("otherwise") or {"kind": "speaker"}
    inserts = [seen, *seen.get("more", [])]
    starts = [edits.r3(run_on.played(spans, item["start"]["t"])) if item.get("start") else 0.0 for item in inserts]
    result = []
    cursor = 0.0
    for item, start, stop in zip(inserts, starts, [*starts[1:], end], strict=True):
        hold, offset = float(item.get("hold", end)), float(item.get("from", 0))
        if not (cursor <= start < stop and 0 < hold < math.inf and 0 <= offset < math.inf):
            raise Unknown("the storyboard gives no usable times for a picture")
        if cursor < start:
            result.append(_filmed(behind, spans, cursor, start))
        cursor = min(round(start + hold, 9), stop)
        half = (cursor - start) / 2
        result.append((item, cursor - start, offset + half, half))
    if cursor < end:
        result.append(_filmed(behind, spans, cursor, end))
    return result


def _decisions(value: Any) -> Any:
    """Keep the exact choices separate from their explanations and from the rounded preview."""
    if isinstance(value, dict):
        return {k: _decisions(v) for k, v in value.items() if k != "why"}
    if isinstance(value, list):
        return tuple(map(_decisions, value))
    return value


def storyboard(doc: dict, folders: tuple[Path, ...], kept: Path) -> Storyboard:
    def part(b: dict, seconds: float) -> Part:
        moments = _moments(b, seconds)
        descriptions, pictures = [], []
        for seen, duration, middle, room in moments:
            text, file, t = _shown(seen, b["at"], folders, middle)
            descriptions.append(f"{text} for {duration:g} s" if len(moments) > 1 else text)
            pictures.append(_still(file, t, kept, room) if file else None)
        text = ", then ".join(descriptions)
        if b.get("camera"):
            text += "; the picture moves in slowly"
        cards = " / ".join(_one_line(x) for c in b.get("cards") or [] for x in (c.get("text"), c.get("sub")) if x)
        join = JOINS.get(str((b.get("next") or {}).get("join") or ""), "")
        return Part(seconds, _one_line(b["heard"]["text"], 4000), text, cards, join, pictures[0], tuple(pictures[1:]))

    try:
        beats = [b for b in doc["beats"] if b.get("keep", True)]
        parts = tuple(part(b, float(b["plays"]["s"])) for b in beats)
        if not 0 < sum(len(p.pictures) for p in parts) <= PARTS_MOST:
            raise Unknown("the storyboard has no pictures or too many to show")
    except Unknown:
        raise
    except Exception as e:  # noqa: BLE001 - whatever a version may write, it is not a reason to end the comparison
        raise Unknown("its storyboard cannot be read") from e
    fields = ("at", "plays", "heard", "seen", "camera", "cards", "type", "next", "chapter")
    decisions = [{k: b.get(k) for k in fields} for b in beats]
    return Storyboard(parts, _decisions([decisions, doc.get("music"), doc.get("chapters"), doc.get("spelling")]))


def edit(doc: dict, folder: Path) -> Storyboard:
    """A finished video in the shape of a storyboard: its stretches in order, with stills from the video itself."""

    def still(name: str) -> Image.Image:
        with Image.open(folder / Path(name).name) as im:
            return im.convert("RGB")

    try:
        parts = tuple(
            Part(float(p["s"]), _one_line(p["heard"], 4000), "the finished picture", "", "", still(p["stills"][0]), tuple(map(still, p["stills"][1:])))
            for p in doc["parts"]
        )
    except Exception as e:  # noqa: BLE001 - a broken still or file: nobody can judge that
        raise Unknown("its finished video cannot be shown") from e
    if not parts:
        raise Unknown("its finished video is empty")
    return Storyboard(parts)


def side(what: str, made: dict, take: Path, kept: Path) -> Side:
    folder = Path(made["folder"])
    if what == "edits":
        return edit(load(folder / made["files"][0]), folder / "shown")
    if what == "storyboards":
        return storyboard(load(folder / made["files"][0]), (take, folder / "shown"), kept)
    pictures = []
    for name in made["files"]:
        try:
            with Image.open(folder / name) as im:
                picture = im.convert("RGB")
            picture.thumbnail((LARGEST, LARGEST))
            _fit(picture, (FEED_W, round(FEED_W * 9 / 16)))
            pictures.append(picture)
        except Exception as e:  # noqa: BLE001 - too large, broken, a strip one pixel wide: nobody can judge that
            raise Unknown(f"one of its thumbnails cannot be opened ({type(e).__name__})") from e
    return Thumbnails(tuple(pictures))


def _drawn(p: Part) -> list:
    return [(im.size, im.tobytes()) if im else None for im in p.pictures]


def same(a: Side, b: Side) -> bool:
    if isinstance(a, Storyboard) and isinstance(b, Storyboard) and a != b:
        return False
    return same_preview(a, b)


def same_preview(a: Side, b: Side) -> bool:
    """Whether a judge would see the same words and pictures."""
    if isinstance(a, Storyboard) or isinstance(b, Storyboard):
        both = isinstance(a, Storyboard) and isinstance(b, Storyboard)
        return both and a.text() == b.text() and all(_drawn(p) == _drawn(q) for p, q in zip(a.parts, b.parts, strict=True))
    return [(p.size, p.tobytes()) for p in a.pictures] == [(p.size, p.tobytes()) for p in b.pictures]


# --------------------------------------------------------------------------------------------- deliberately worse copies
# Each of these is worse whatever it starts from. A changed order is not among them, nor is anything that was left out put
# back: with a poor storyboard either can be a repair. And each one has more of something that is easy to measure and says
# nothing about quality: one is brighter, one darker, one longer, one shorter. So nobody who only goes by such a thing can
# find them all (``plain.py`` checks that for the pairs of a run). A new way needs its opposite. Who likes a usual amount of
# something finds all that is overdone: for that there are the ways of ``ALIKE``, which change nothing that can be measured.
STRANGE = (
    "Please hold the line, somebody will be with you shortly.",
    "And that is how you get the stain out of the carpet.",
    "So the second bus was late as well, and it had started to rain.",
)
ELSEWHERE = ("an empty car park at night", "a shelf with jars", "a closed ticket window")


def _washed_out(im: Image.Image) -> Image.Image:
    """Almost white and a little yellow, as if a lamp shone on it."""
    return Image.blend(im.filter(ImageFilter.GaussianBlur(im.width / 300)), Image.new("RGB", im.size, (255, 252, 226)), 0.72)


def _burnt_out(im: Image.Image) -> Image.Image:
    """Everything light is one white patch."""
    return im.point([min(255, int(v * 2.1 + 70)) for v in range(256)] * 3)


def _dark_and_blurred(im: Image.Image) -> Image.Image:
    im = ImageEnhance.Brightness(im.filter(ImageFilter.GaussianBlur(im.width / 110))).enhance(0.45)
    red, green, blue = ImageEnhance.Contrast(im).enhance(0.6).split()
    return Image.merge(
        "RGB", (red.point([v * 7 // 10 for v in range(256)]), green, blue.point([min(255, v + 14) for v in range(256)]))
    )


def _wrong_colours(im: Image.Image) -> Image.Image:
    """Hard and glaring: violet shadows, acid lights."""
    flat = ImageOps.colorize(ImageOps.autocontrast(im.convert("L"), 12), (70, 0, 130), (190, 255, 0), (255, 0, 90))
    return Image.blend(ImageEnhance.Color(im).enhance(4.0), flat, 0.7)


def _hard(im: Image.Image) -> Image.Image:
    """Only black and white are left of most of it."""
    return ImageEnhance.Contrast(im).enhance(5.0)


def _in_noise(im: Image.Image) -> Image.Image:
    """Grains that are large enough to be seen when the picture is small."""
    across = min(im.width, 64)
    grains = np.random.default_rng(im.width).normal(0, 95, (max(1, across * im.height // im.width), across))
    large = np.asarray(Image.fromarray(grains.astype(np.float32)).resize(im.size, Image.Resampling.NEAREST), float)
    return Image.fromarray(np.clip(np.asarray(im.convert("RGB"), float) + large[..., None], 0, 255).astype(np.uint8))


def _in_pieces(im: Image.Image) -> Image.Image:
    """Cut into tiles that lie in another order: the same light and colours, and nothing to recognise."""
    across, down = min(6, im.width), min(4, im.height)
    w, h = im.width // across, im.height // down
    spots, out = [(x * w, y * h) for y in range(down) for x in range(across)], im.copy()
    for (x, y), at in zip(spots, random.Random(7).sample(spots, len(spots)), strict=True):
        out.paste(im.crop((x, y, x + w, y + h)), at)
    return out


def _half(im: Image.Image, by: str, end: str) -> Image.Image:
    """In pieces, and one half of it is almost white, or full of noise."""
    w, h = im.size
    box = {"top": (0, 0, w, h // 2), "bottom": (0, h // 2, w, h), "left": (0, 0, w // 2, h), "right": (w // 2, 0, w, h)}[end]
    out = _in_pieces(im)
    if box[2] > box[0] and box[3] > box[1]:
        out.paste((_washed_out if by == "light" else _in_noise)(out.crop(box)), box)
    return out


def _upside_down(im: Image.Image) -> Image.Image:
    return im.transpose(Image.Transpose.ROTATE_180)


def _quarters_turned(im: Image.Image) -> Image.Image:
    """Every quarter upside down where it is: what lies where has hardly changed for a measure either."""
    w, h, out = im.width // 2, im.height // 2, im.copy()
    for box in ((0, 0, w, h), (w, 0, im.width, h), (0, h, w, im.height), (w, h, im.width, im.height)):
        if box[2] > box[0] and box[3] > box[1]:
            out.paste(im.crop(box).transpose(Image.Transpose.ROTATE_180), box)
    return out


def _corner(im: Image.Image) -> Image.Image:
    """A corner of the picture, blown up: no subject and cut-off words."""
    w, h = im.size
    return im.crop((0, h - max(1, h // 5), max(1, w // 5), h)).resize(im.size, Image.Resampling.BILINEAR)


def _tiny_words(im: Image.Image) -> Image.Image:
    """Many small grey words across the middle, over whatever is there."""
    im = im.copy()
    d, size = ImageDraw.Draw(im), max(8, im.width // 34)
    lines = ("in this video we are going to talk about a number of", "different things that you may or may not find useful",
             "so please watch until the end to learn more about it")  # fmt: skip
    for k, line in enumerate(lines):
        at = (im.width / 2, im.height / 2 + (k - 1) * size * 1.3)
        d.text(at, line, font=_font(size), fill=(128, 128, 128), anchor="mm")
    return im


def _huge_words(im: Image.Image) -> Image.Image:
    """Letters as high as half the picture lie over the subject and run out of the frame."""
    im = im.copy()
    d, size = ImageDraw.Draw(im), max(8, im.height // 2)
    for k, line in enumerate(("THINGS AND", "MORE STUFF")):
        d.text((im.width / 2, im.height * (0.27 + 0.48 * k)), line, font=_font(size, True), fill=(250, 250, 250), anchor="mm",
               stroke_width=max(1, size // 12), stroke_fill=(0, 0, 0))  # fmt: skip
    return im


def _each(spoil: Callable[[Image.Image], Image.Image]) -> Callable[[Thumbnails], Thumbnails]:
    return lambda t: Thumbnails(tuple(spoil(p) for p in t.pictures))


def _one_three_times(t: Thumbnails) -> Thumbnails:
    """More pictures, and all the same poor grey one."""
    return Thumbnails((_corner(t.pictures[0]).convert("L").convert("RGB"),) * 3)


def _tones(s: Storyboard, spoil: Callable[[Image.Image], Image.Image]) -> Storyboard:
    def changed(p: Part) -> Part:
        first, *more = (spoil((im or _no_picture()).convert("RGB")) for im in p.pictures)
        return replace(p, picture=first, more=tuple(more))

    return replace(s, parts=tuple(map(changed, s.parts)))


def _lines_mixed(s: Storyboard) -> Storyboard:
    """Every part starts with its own words and goes on with the end of another part."""
    halves = [(w[: max(1, len(w) // 2)], w[max(1, len(w) // 2) :]) for w in (p.heard.split() for p in s.parts)]
    if len(halves) < 2:
        return _words_shaken(s)
    ends = [end for _, end in halves[1:] + halves[:1]]
    return replace(s, parts=tuple(replace(p, heard=" ".join(h[0] + e)) for p, h, e in zip(s.parts, halves, ends, strict=True)))


def _words_shaken(s: Storyboard) -> Storyboard:
    """Every line keeps its words, in an order that makes no sense. Where nothing is said, what is seen is told that way."""

    def shaken(p: Part, k: int) -> Part:
        words = p.heard.split()
        if words:
            return replace(p, heard=" ".join(random.Random(k).sample(words, len(words))))
        seen, moves, rest = p.seen.partition("; the picture moves")
        words = seen.split()
        return replace(p, seen=" ".join(random.Random(len(seen)).sample(words, len(words))) + moves + rest)

    return replace(s, parts=tuple(shaken(p, k) for k, p in enumerate(s.parts)))


def _run_together(s: Storyboard) -> Storyboard:
    """Two parts each are one, with one picture for both, and drag along."""
    pairs = [s.parts[k : k + 2] for k in range(0, len(s.parts), 2)]
    return replace(s, parts=tuple(
        replace(p[-1], heard=" ".join(x.heard for x in p).strip(), seconds=sum(x.seconds for x in p) * 2) for p in pairs))  # fmt: skip


def _all_words_shaken(s: Storyboard) -> Storyboard:
    """Every line is as long as it was, with words from anywhere."""
    words = [w for p in s.parts for w in p.heard.split()]
    if not words:
        return _words_shaken(s)
    left = iter(random.Random(len(words)).sample(words, len(words)))
    return replace(s, parts=tuple(replace(p, heard=" ".join(next(left) for _ in p.heard.split())) for p in s.parts))


def _strangers_in(s: Storyboard) -> Storyboard:
    """Lines and pictures that belong to other recordings stand between its own."""
    parts = list(s.parts)
    for k, (line, view) in enumerate(zip(STRANGE, ELSEWHERE, strict=True)):
        at = min(len(parts), 1 + k * 2)
        parts.insert(at, replace(parts[at - 1], heard=line, seen=view, words="", join=""))
    return replace(s, parts=tuple(parts))


def _parts_twice(s: Storyboard) -> Storyboard:
    """Every other part comes twice in a row."""
    return replace(s, parts=tuple(x for k, p in enumerate(s.parts) for x in ((p, p) if k % 2 == 0 else (p,))))


def _lines_thrice(s: Storyboard) -> Storyboard:
    """Every line is said three times before it goes on."""
    return replace(s, parts=tuple(replace(p, heard=" ".join([p.heard] * 3).strip(), seconds=p.seconds * 3) for p in s.parts))


def _cut_off(s: Storyboard) -> Storyboard:
    """Sentences start and stop in the middle, and the end is missing."""

    def half(p: Part) -> Part:
        words = p.heard.split()
        return replace(p, heard=" ".join(words[len(words) // 3 : -max(1, len(words) // 4)]) or p.heard, seconds=p.seconds * 0.45)

    return replace(s, parts=tuple(half(p) for p in _no_end(s).parts))


def _no_end(s: Storyboard) -> Storyboard:
    return replace(s, parts=s.parts[: max(1, len(s.parts) * 2 // 3)])


def _at_pace(s: Storyboard, times: float) -> Storyboard:
    return replace(s, parts=tuple(replace(p, seconds=p.seconds * times) for p in s.parts))


def _loud_screen(s: Storyboard) -> Storyboard:
    """Words of other recordings on the screen, over pictures of other things, and an effect at every cut."""
    lines, views = STRANGE * (len(s.parts) // 3 + 1), ELSEWHERE * (len(s.parts) // 3 + 1)
    return replace(s, parts=tuple(
        replace(p, words=lines[k], seen=f"{views[k]}, picture {k + 1}; the picture moves in slowly", join=JOINS["whip"])
        for k, p in enumerate(s.parts)))  # fmt: skip


def _bare(s: Storyboard) -> Storyboard:
    """The first picture stands all the time, with nothing on it."""
    one = replace(s.parts[0], seen=s.parts[0].seen.partition("; the picture moves")[0])
    return replace(s, parts=tuple(replace(p, seen=one.seen, picture=one.picture, more=(), words="", join="") for p in s.parts))


def worse(what: str, s: Side, number: int) -> tuple[str, Side, Side]:
    """(how it was spoiled, the side it is compared with, a deliberately worse copy); another way when one changes
    nothing, as in a video without words. The side is the given one, or only its first picture beside a set of more."""
    ways = [*WORSE[what].items(), *SPARE[what].items()]
    for name, spoil in ways[number % len(ways) :] + ways[: number % len(ways)]:
        copy = spoil(s)
        if not same(copy, s):
            return name, Thumbnails(s.pictures[:1]) if isinstance(s, Thumbnails) and name == MORE else s, copy
    raise AssertionError("every way left it as it was")


# Ways that are only taken when a run needs them: what lies at the top or at the left has nothing to do with quality either.
HALVES = {f"in pieces, the {end} {told}": partial(_half, by=by, end=end)
          for by, told in (("light", "washed out"), ("detail", "covered with noise")) for end in ("top", "bottom", "left", "right")}  # fmt: skip
SPARE: dict[str, dict[str, Callable[[Any], Any]]] = {
    "storyboards": {f"shaken words, {name}": lambda s, cut=cut: _tones(_words_shaken(s), cut) for name, cut in HALVES.items()},
    "thumbnails": {name: _each(cut) for name, cut in HALVES.items()},
}
ALIKE = {
    "storyboards": ("the words are shaken", "the words of all lines are mixed up"),
    "thumbnails": ("upside down", "each quarter upside down"),
}
MORE = "one poor picture three times"
WORSE: dict[str, dict[str, Callable[[Any], Any]]] = {
    "storyboards": {
        "half sentences are swapped": lambda s: _tones(_lines_mixed(s), _washed_out),
        "parts come twice": lambda s: _tones(_parts_twice(s), _dark_and_blurred),
        "sentences are cut off": lambda s: _tones(_cut_off(s), _wrong_colours),
        "lines of another recording are in": lambda s: _tones(_strangers_in(s), _in_noise),
        "the words are shaken": lambda s: _tones(_words_shaken(s), _upside_down),
        "the words of all lines are mixed up": lambda s: _tones(_all_words_shaken(s), _quarters_turned),
        "it drags and makes no sense": lambda s: _run_together(_lines_mixed(s)),
        "it races and makes no sense": lambda s: _tones(_at_pace(_words_shaken(s), 0.4), _hard),
        "strange words and pictures are on the screen": lambda s: _tones(_loud_screen(_lines_mixed(s)), _burnt_out),
        "one picture for everything, and no end": lambda s: _tones(_bare(_words_shaken(_no_end(s))), _corner),
        "every line is said three times": _lines_thrice,
    },
    "thumbnails": {
        "washed out": _each(_washed_out),
        "dark and blurred": _each(_dark_and_blurred),
        "glaring wrong colours": _each(_wrong_colours),
        "words nobody can read": _each(_tiny_words),
        "a corner without a subject": _each(_corner),
        "cut into pieces": _each(_in_pieces),
        "upside down": _each(_upside_down),
        "each quarter upside down": _each(_quarters_turned),
        "huge words over everything": _each(_huge_words),
        "covered with noise": _each(_in_noise),
        MORE: _one_three_times,
        "only one, and burnt out": lambda t: Thumbnails((_burnt_out(t.pictures[0]),)),
    },
}
for _table in (SPARE, ALIKE, WORSE):  # a finished edit has the shape of a storyboard, so it is spoiled in the same ways
    _table["edits"] = _table["storyboards"]  # type: ignore[index]
