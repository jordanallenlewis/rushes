"""What somebody who judges gets to see: only the finished thing, in one shape, whichever version made it.

No titles, reasons, notes or file names of a version are shown: they would give away which one it is, and a viewer of the
video never sees them. The same shapes also give the deliberately worse copies the judge is tested with.
"""

from __future__ import annotations

import hashlib
import io
import random
import re
import subprocess
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from rushes import fonts

from .recordings import load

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


@dataclass(frozen=True)
class Storyboard:
    parts: tuple[Part, ...]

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
        """One still per part, numbered, in reading order."""
        cols = 4 if len(self.parts) > 3 else max(1, len(self.parts))
        w = (SHEET_W - 16) // 4
        cells = [_fit(p.picture or _no_picture(), (w - 16, round((w - 16) * 9 / 16))) for p in self.parts]
        h = cells[0].height + 44
        sheet = Image.new("RGB", (16 + cols * w, 64 + h * -(-len(cells) // cols)), GREY)
        _label(sheet, label)
        d = ImageDraw.Draw(sheet)
        for k, cell in enumerate(cells):
            x, y = 16 + k % cols * w, 60 + k // cols * h
            d.text((x, y), str(k + 1), font=_font(22, True), fill=INK)
            sheet.paste(cell, (x, y + 28))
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
    return re.sub(r"={3,}", "=", " ".join(str(text or "").split()))[:most]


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


def _still(path: Path, t: float, kept: Path) -> Image.Image | None:
    """One frame of a recording, kept for the next time."""
    if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        with Image.open(path) as im:
            return ImageOps.exif_transpose(im).convert("RGB")
    info = path.stat()
    dst = kept / f"{_checksum(path, info.st_size, info.st_mtime_ns)}-{round(t * 100)}.jpg"
    if not dst.is_file():
        kept.mkdir(parents=True, exist_ok=True)
        for at in (t, max(0.0, t - 1.0), 0.0):  # the last moment of a file often has no frame of its own
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1"]
            got = subprocess.run([*cmd, "-vf", "scale=768:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "3", "-"],
                                 capture_output=True).stdout  # fmt: skip
            if got:
                part = dst.with_suffix(f".{random.getrandbits(32):08x}.part")
                part.write_bytes(got)
                part.replace(dst)
                break
        else:
            return None
    with Image.open(dst) as im:
        return im.convert("RGB")


def _shown(seen: dict, at: dict, folders: tuple[Path, ...], seconds: float) -> tuple[str, Path | None, float]:
    """(in words, the file it comes from, the second in it) of what a part shows."""
    kind = _one_line(seen.get("kind") or "speaker")
    shows = _one_line(seen.get("shows")).rstrip(".")
    if kind == "missing":
        until = _shown(seen.get("until_then") or {"kind": "speaker"}, at, folders, seconds)
        return f"a shot that still has to be filmed: {_one_line(seen.get('say')).rstrip('.')}; until then {until[0]}", *until[1:]
    if kind == "sound":
        return "no picture", None, 0.0
    if kind in ("speaker", "scene"):
        what = "the speaker on camera" if kind == "speaker" else "what was filmed at that moment"
        return what + (f": {shows}" if shows else ""), _found(at["file"], folders), float(at["t0"]) + seconds / 2
    # a clip, a still, or a kind of picture this file does not know yet: what it shows and what it is made from
    named = next((str(seen[k]) for k in ("file", "picture", "image", "path") if isinstance(seen.get(k), str)), "")
    stem = re.sub(r"[-_]+", " ", Path(named).stem)
    what = shows or _one_line(seen.get("say") or seen.get("text")) or (f"another recording: {stem}" if stem else f"a {kind}")
    later = [_shown(m, at, folders, seconds)[0] for m in seen.get("more") or [] if isinstance(m, dict)]
    hold = float(seen.get("hold") or seconds)
    return "; then ".join([what, *later]), _found(named, folders), float(seen.get("from") or 0.0) + min(1.0, hold / 2)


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


def storyboard(doc: dict, folders: tuple[Path, ...], kept: Path) -> Storyboard:
    def part(b: dict, seconds: float) -> Part:
        text, file, t = _shown(b.get("seen") or {"kind": "speaker"}, b["at"], folders, seconds)
        if b.get("camera"):
            text += "; the picture moves in slowly"
        cards = " / ".join(_one_line(x) for c in b.get("cards") or [] for x in (c.get("text"), c.get("sub")) if x)
        join = JOINS.get(str((b.get("next") or {}).get("join") or ""), "")
        return Part(seconds, _one_line(b["heard"]["text"], 4000), text, cards, join, _still(file, t, kept) if file else None)

    try:
        parts = tuple(part(b, float(b["plays"]["s"])) for b in doc["beats"])
        if not all(0 <= p.seconds < 86400 for p in parts):
            raise ValueError("a part without a length")
    except (KeyError, TypeError, ValueError, AttributeError, OSError) as e:
        raise Unknown(f"its storyboard has a shape that cannot be read ({type(e).__name__}: {e})") from e
    return Storyboard(parts)


def side(what: str, made: dict, take: Path, kept: Path) -> Side:
    folder = Path(made["folder"])
    if what == "storyboards":
        return storyboard(load(folder / made["files"][0]), (take, folder / "shown"), kept)
    pictures = []
    for name in made["files"]:
        try:
            with Image.open(folder / name) as im:
                pictures.append(im.convert("RGB"))
        except (OSError, ValueError) as e:
            raise Unknown(f"one of its thumbnails cannot be opened ({type(e).__name__})") from e
    return Thumbnails(tuple(pictures))


def _drawn(p: Part) -> tuple | None:
    return (p.picture.size, p.picture.tobytes()) if p.picture else None


def same(a: Side, b: Side) -> bool:
    """Nothing to choose between: the two are the same to somebody who looks."""
    if isinstance(a, Storyboard) or isinstance(b, Storyboard):
        both = isinstance(a, Storyboard) and isinstance(b, Storyboard)
        return both and a == b and all(_drawn(p) == _drawn(q) for p, q in zip(a.parts, b.parts, strict=True))
    return [(p.size, p.tobytes()) for p in a.pictures] == [(p.size, p.tobytes()) for p in b.pictures]


# --------------------------------------------------------------------------------------------- deliberately worse copies
# Each of these is worse whatever it starts from. A changed order is not among them, nor is anything that was left out put
# back: with a poor storyboard either can be a repair.
STRANGE = (
    "Please hold the line, somebody will be with you shortly.",
    "And that is how you get the stain out of the carpet.",
    "So the second bus was late as well, and it had started to rain.",
)


def _lines_mixed(s: Storyboard) -> Storyboard:
    """Every part starts with its own words and goes on with the end of another part."""
    halves = [(w[: max(1, len(w) // 2)], w[max(1, len(w) // 2) :]) for w in (p.heard.split() for p in s.parts)]
    if len(halves) < 2:
        return _cut_off(s)
    ends = [end for _, end in halves[1:] + halves[:1]]
    return replace(s, parts=tuple(replace(p, heard=" ".join(h[0] + e)) for p, h, e in zip(s.parts, halves, ends, strict=True)))


def _strangers_in(s: Storyboard) -> Storyboard:
    """Lines that belong to other recordings stand between its own."""
    parts = list(s.parts)
    for k, line in enumerate(STRANGE):
        at = min(len(parts), 1 + k * 2)
        parts.insert(at, replace(parts[at - 1], heard=line, words="", join=""))
    return replace(s, parts=tuple(parts))


def _said_twice(s: Storyboard) -> Storyboard:
    """Every other part comes twice in a row."""
    return replace(s, parts=tuple(x for k, p in enumerate(s.parts) for x in ((p, p) if k % 2 == 0 else (p,))))


def _cut_off(s: Storyboard) -> Storyboard:
    """Sentences start and stop in the middle, and the end is missing."""

    def half(p: Part) -> Part:
        words = p.heard.split()
        return replace(p, heard=" ".join(words[len(words) // 3 : -max(1, len(words) // 4)]) or p.heard, seconds=p.seconds * 0.45)

    return replace(s, parts=tuple(half(p) for p in s.parts[: max(1, len(s.parts) * 2 // 3)]))


def _dark_and_blurred(t: Thumbnails) -> Thumbnails:
    def spoil(im: Image.Image) -> Image.Image:
        im = im.filter(ImageFilter.GaussianBlur(im.width / 110))
        return ImageEnhance.Contrast(ImageEnhance.Brightness(im).enhance(0.45)).enhance(0.6)

    return Thumbnails(tuple(spoil(p) for p in t.pictures))


def _words_nobody_reads(t: Thumbnails) -> Thumbnails:
    """Many small grey words across the middle, over whatever is there."""

    def spoil(im: Image.Image) -> Image.Image:
        im = im.copy()
        d, size = ImageDraw.Draw(im), max(8, im.width // 34)
        for k, line in enumerate(("in this video we are going to talk about a number of", "different things that you may or may not find useful",
                                  "so please watch until the end to learn more about it")):  # fmt: skip
            d.text(
                (im.width / 2, im.height / 2 + (k - 1) * size * 1.3), line, font=_font(size), fill=(128, 128, 128), anchor="mm"
            )
        return im

    return Thumbnails(tuple(spoil(p) for p in t.pictures))


def _nothing_to_see(t: Thumbnails) -> Thumbnails:
    """A corner of the picture, blown up: no subject and cut-off words."""

    def spoil(im: Image.Image) -> Image.Image:
        w, h = im.size
        return im.crop((0, h - h // 5, w // 5, h)).resize(im.size, Image.Resampling.BILINEAR)

    return Thumbnails(tuple(spoil(p) for p in t.pictures))


def worse(what: str, s: Side, number: int) -> tuple[str, Side]:
    """(how it was spoiled, a deliberately worse copy); another way when one changes nothing, as in a video without words."""
    ways = list(WORSE[what].items())
    for name, spoil in ways[number % len(ways) :] + ways[: number % len(ways)]:
        copy = spoil(s)  # type: ignore[arg-type]
        if not same(copy, s):
            return name, copy
    raise AssertionError("every way left it as it was")


WORSE: dict[str, dict] = {
    "storyboards": {
        "half sentences are swapped": _lines_mixed,
        "parts come twice": _said_twice,
        "sentences are cut off": _cut_off,
        "lines of another recording are in": _strangers_in,
    },
    "thumbnails": {
        "dark and blurred": _dark_and_blurred,
        "words nobody can read": _words_nobody_reads,
        "a corner without a subject": _nothing_to_see,
    },
}
