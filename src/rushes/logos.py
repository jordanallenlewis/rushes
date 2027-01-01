"""A logo the user supplies, beside the speaker when its name is first said (#566, ``graphics.logos``).

The profile names each logo, its file and the other ways to say it; Rushes brings none. Every file needs a note beside it
that says why it may be shown: ``<name>.licence.json`` (``licence``, ``source`` and, unless it is free for everybody,
``terms``: the same note as for sounds) or ``<name>.licence.txt`` in your own words. A logo without one is not shown,
and the run says so.

Invariants:
- Each logo shows once, at its first mention. Test: tests/test_logos.py::test_two_products_show_each_logo_once_clear_of_face_and_captions
- A name of one word needs its capital letter: "a lantern" does not show the logo of Lantern. Test: tests/test_logos.py::test_a_name_of_one_word_needs_its_capital_letter
- Without a registered logo nothing is drawn and nothing is recorded. Test: tests/test_logos.py::test_nothing_registered_nothing_shown
- A file without a licence note is never shown. Test: tests/test_logos.py::test_a_logo_without_a_note_is_not_shown_and_the_run_says_so
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import unicodedata
from pathlib import Path
from typing import Any

from PIL import Image

from .audio.soundscape import licence_problem
from .cache import read_text_shared
from .engines.graphics import LOSSLESS
from .pages import upright

KIND = "logo-card"
EXTENSIONS = (".png", ".webp", ".jpg", ".jpeg")
AREA = 0.24  # a card's height and width, as one number, in short sides of the frame
SHAPES = (0.8, 3.2)  # the plate is never narrower or longer than this
PAD = 0.16  # ground around the logo, in heights of the plate
ENTER_S, LEAVE_S = 0.3, 0.22
MIN_S = 1.2
SHORT = {"dr", "mr", "mrs", "ms", "st", "prof", "no", "vs", "jr", "sr"}  # their full stop ends no sentence
LIGHT, DARK = (246, 246, 244), (22, 24, 28)  # the plate: the one the logo stands out from
MIDDLE = (122, 126, 132)
GAP = 0.02  # to the face, in widths of the frame
PIXELS = 60_000_000


def folder(cfg_dir: str, profile_dir: Path) -> Path:
    path = Path(str(cfg_dir or "")).expanduser()
    return path if path.is_absolute() else Path(profile_dir) / path


def note_of(logo: Path) -> tuple[dict | None, str]:
    """The licence note of a logo and what is wrong with it ("" when it may be shown)."""
    doc, text = logo.with_name(logo.stem + ".licence.json"), logo.with_name(logo.stem + ".licence.txt")
    try:
        if doc.is_file():
            meta = json.loads(read_text_shared(doc))
            if not isinstance(meta, dict):
                return None, f"{doc.name} is not a licence note"
            why = licence_problem(meta)
            return meta, f"{doc.name}: {why}" if why else ""
        if text.is_file():
            said = " ".join(read_text_shared(text).split())
            return ({"licence": said[:400]}, "") if said else (None, f"{text.name} is empty")
    except (OSError, ValueError):
        return None, f"the licence note of {logo.name} cannot be read"
    return None, f"{logo.name} has no licence note"


def registered(cfg: dict[str, dict] | None, home: Path) -> list[dict]:
    """Every logo of the profile: ``{name, phrases, path, note, problem}``."""
    out = []
    for name, raw in (cfg or {}).items():
        file = Path(str((raw or {}).get("file") or "")).expanduser()
        path = file if file.is_absolute() else home / file
        note, problem = None, ""
        if path.suffix.lower() not in EXTENSIONS:
            problem = f"{path.name or 'the logo'} is not a PNG, WebP or JPEG picture"
        elif not path.is_file():
            problem = f"{path.name} is not there"
        else:
            note, problem = note_of(path)
        phrases = [str(p) for p in [name, *((raw or {}).get("aliases") or [])] if str(p).strip()]
        out.append({"name": str(name), "phrases": phrases, "path": path, "note": note, "problem": problem})
    return out


def files(cfg: dict[str, dict] | None, home: Path) -> list[Path]:
    """What the cards depend on: the pictures and their notes that are there."""
    rows = [r["path"] for r in registered(cfg, home)]
    rows += [p.with_name(p.stem + end) for p in rows for end in (".licence.json", ".licence.txt")]
    return [p for p in dict.fromkeys(rows) if p.is_file()]


def _spelled(text: str) -> list[str]:
    """The words of a text as they are written; what belongs to a name stays with it: "C++", "C#", ".NET"."""
    text = unicodedata.normalize("NFKC", text).replace("’", "'")
    return [re.sub(r"'[sS]$", "", t) for t in re.findall(r"(?:(?<!\S)\.)?[^\W_]+(?:'[^\W_]+)?[+#]*", text)]


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in _spelled(text)]


def _big(word: str) -> bool:
    return any(c.isupper() for c in word)


def _needs_capital(phrase: str) -> bool:
    """Whether only its capital letter tells this name from an ordinary word: "Lantern", not "Tern Desk", "C++" or one written small."""
    words = _spelled(phrase)
    return len(words) == 1 and words[0].replace("'", "").isalpha() and _big(words[0])


def mentions(
    words: list[list], logos: list[dict], missed: dict[str, str] | None = None, *, _matches: dict | None = None
) -> dict[str, list[tuple[float, str]]]:
    """Name -> every ``(output time, the words)`` it is said at, in order. ``words``: ``[[t0, t1, text]]`` of the edit. Where
    one name begins or holds another ("Tern", "Tern Desk"), the longer one is meant. A name does not run over the end of a
    sentence, unless it has a full stop of its own. A name of one word is meant only with its capital letter; one that begins
    a sentence says nothing where the same word is also said small."""
    said: list[tuple[str, float, bool]] = []
    big: list[bool] = []
    for w in words:
        spelled = _spelled(str(w[2]))
        own = [t.lower() for t in spelled]
        big += [_big(t) for t in spelled]
        ends = bool(re.search(r"[.?!][\"')”’]*$", str(w[2])))
        ends = ends and not (own and own[-1] in SHORT)
        said += [(t, float(w[0]), ends and k == len(own) - 1) for k, t in enumerate(own)]
    tokens, hits = [t for t, _, _ in said], []
    small = {t for t, b in zip(tokens, big) if not b}

    for logo in logos:
        for phrase in logo["phrases"]:
            if want := _tokens(phrase):
                n = len(want)
                hits += [
                    (k, k + n, logo["name"], phrase)
                    for k in (range(len(tokens) - n + 1) if _matches is None else _matches[phrase])
                    if tokens[k : k + n] == want
                    and (re.search(r"[.?!]", phrase) or not any(end for _, _, end in said[k : k + n - 1]))
                ]
    out: dict[str, list[tuple[float, str]]] = {logo["name"]: [] for logo in logos}
    for a, b, name, phrase in sorted(hits, key=lambda h: (h[0], h[0] - h[1])):
        longer = next((p for x, y, other, p in hits if x <= a and b <= y and y - x > b - a and other != name), None)
        if longer:
            if missed is not None:
                missed[name] = f"its name is part of “{longer}”"
        elif _needs_capital(phrase) and (not big[a] or (tokens[a] in small and (a == 0 or said[a - 1][2]))):
            if missed is not None:
                missed.setdefault(name, "its name could be an ordinary word here")
        else:
            out[name].append((said[a][1], phrase))
    return out


# ------------------------------------------------------------------------------------------------------- the card
def _open(path: Path) -> Image.Image:
    with Image.open(path) as im:
        if im.width * im.height > PIXELS:
            raise ValueError("it is too large")
        logo = upright(im)
    box = logo.getchannel("A").getbbox()
    if box is None:
        raise ValueError("it is empty")
    return logo.crop(box)


def card(path: Path, W: int, H: int) -> Image.Image:
    """The logo as it is, never recoloured or cut, on a plate it stands out from. Its own opaque ground is the plate."""
    logo = _open(path)
    opaque = min(logo.getchannel("A").tobytes()) > 250
    if opaque:
        ground, pad = logo.getpixel((0, 0))[:3], 0.0
        corners = [logo.getpixel((x, y))[:3] for x in (0, logo.width - 1) for y in (0, logo.height - 1)]
        if max(max(abs(a - b) for a, b in zip(c, ground)) for c in corners) < 12:
            pad = PAD / 2
    else:
        ground, pad = _plate(logo), PAD
    shape = min(SHAPES[1], max(SHAPES[0], (logo.width / logo.height + 2 * pad) / (1 + 2 * pad)))
    side = AREA * min(W, H)
    h = side / math.sqrt(shape)
    if (w := h * shape) > 0.42 * W:
        w, h = 0.42 * W, 0.42 * W / shape
    w, h = max(2, round(w / 2) * 2), max(2, round(h / 2) * 2)
    k = min((w - 2 * pad * h) / logo.width, (h - 2 * pad * h) / logo.height)
    size = max(1, round(logo.width * k)), max(1, round(logo.height * k))
    plate = Image.new("RGBA", (w, h), (*ground, 255))
    mark = logo.resize(size, Image.Resampling.LANCZOS)
    plate.alpha_composite(mark, ((w - size[0]) // 2, (h - size[1]) // 2))
    plate.putalpha(_round(w, h, round(h * 0.12)))
    return plate


def _plate(logo: Image.Image) -> tuple[int, int, int]:
    """The ground every part of the logo stands out from: light, dark, or between the two for a logo with both."""
    import numpy as np  # noqa: PLC0415

    px = np.asarray(logo.resize((64, 64)), np.float32)
    tone, there = px[..., :3] @ np.array([0.21, 0.72, 0.07], np.float32), px[..., 3]
    lost = lambda g: float(there[np.abs(tone - g[1]) < 45].sum() / max(1.0, there.sum()))  # noqa: E731
    return min((LIGHT, DARK, MIDDLE), key=lambda g: (round(lost(g), 1), g is MIDDLE))


def _round(w: int, h: int, r: int) -> Image.Image:
    from PIL import ImageDraw  # noqa: PLC0415

    mask = Image.new("L", (w * 4, h * 4))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), r * 4, fill=255)
    return mask.resize((w, h), Image.Resampling.BOX)


def beside(
    faces: list[tuple], w: float, h: float, edges: tuple[float, float, float, float]
) -> list[tuple[float, float, float, float]]:
    """Where a card of this size may go, best first: next to the face at its height, on the side with more room; then the
    edges and corners of the frame. All in shares of the frame, inside its margins."""
    mx, my, right_edge, bottom = edges
    if w > right_edge - mx or h > bottom - my:
        return []
    out = []
    if faces:
        x0, y0 = min(f[0] for f in faces), min(f[1] for f in faces)
        x1, y1 = max(f[0] + f[2] for f in faces), max(f[1] + f[3] for f in faces)
        y = min(bottom - h, max(my, (y0 + y1) / 2 - h / 2))
        left = (max(mx, min((x0 - w) / 2, x0 - 3 * GAP - w)), y, w, h)
        right = (min(right_edge - w, max((x1 + 1 - w) / 2, x1 + 3 * GAP)), y, w, h)
        out += [left, right] if x0 - mx > right_edge - x1 else [right, left]
        out += [(x, my, w, h) for x, *_ in out]
    for y in (my, (my + bottom - h) / 2, bottom - h):
        out += [(right_edge - w, y, w, h), (mx, y, w, h)]
    return out


def clip(plate: Image.Image, frames: int, fps: float, rate: str, out: Path) -> None:
    """The card coming in, standing and leaving, as a lossless clip with alpha of exactly ``frames`` frames."""
    enter, leave = max(1, round(ENTER_S * fps)), max(1, round(LEAVE_S * fps))
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{plate.width}x{plate.height}", "-r", rate]
    still = plate.tobytes()
    errors = out.with_suffix(".log")
    with (
        open(errors, "wb") as err,
        subprocess.Popen([*cmd, "-i", "-", *LOSSLESS, str(out)], stdin=subprocess.PIPE, stderr=err) as proc,
    ):  # noqa: S603
        try:
            for k in range(frames):
                inn, off = min(1.0, (k + 1) / enter), min(1.0, (frames - k) / leave)
                a = 1 - (1 - inn) ** 3
                b = 1 - (1 - off) ** 3
                proc.stdin.write(still if a >= 1 and b >= 1 else _at(plate, 0.9 + 0.1 * a if a < 1 else 0.96 + 0.04 * b, a * b))  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except BrokenPipeError:
            pass  # ffmpeg stopped: its own words say why
    said = errors.read_text(encoding="utf-8", errors="replace")[-300:]
    errors.unlink(missing_ok=True)
    if proc.returncode:
        raise RuntimeError(f"the logo could not be drawn: {said}")


def _at(plate: Image.Image, scale: float, alpha: float) -> bytes:
    w, h = plate.size
    dx, dy = w * (1 - 1 / scale) / 2, h * (1 - 1 / scale) / 2
    out = plate.transform((w, h), Image.Transform.AFFINE, (1 / scale, 0, dx, 0, 1 / scale, dy), Image.Resampling.BICUBIC, fillcolor=(0, 0, 0, 0))  # fmt: skip
    out.putalpha(out.getchannel("A").point(lambda v: round(v * alpha)))
    return out.tobytes()


def record(shown: list[dict], skipped: list[dict]) -> dict[str, Any]:
    return {"shown": shown, "skipped": skipped}
