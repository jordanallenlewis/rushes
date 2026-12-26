"""``rushes style sting``: a short branded intro or outro drawn from brand.toml, to use as ``render.intro`` / ``render.outro``.

The brand's logo, its name in the brand font and an accent rule under it arrive one after another (power4.out: an
opacity rise and a short upward travel) on the brand's card colour, then hold, so the clip never ends mid-motion and
the render's sting dissolve (``render.bumper_transition_s``) joins it cleanly. Drawn with Pillow and encoded with
FFmpeg (H.264, BT.709, a silent stereo track so the render can join its audio like any bumper's); no model, no network,
the same brand always gives the same frames.

Colours: the surface is ``card_color`` (its alpha ignored; else ``outline_color``, else a neutral dark); the name is
``text_color`` when it reads at 4.5:1 on the surface, else white or near-black, whichever reads better; the rule is
``accent_color`` when it reads at 3:1 (a non-text mark), else the name's colour. A brand with neither a logo nor a
name has nothing to show and is refused.

Invariants:
- Open on the bare surface and hold the settled brand at the end. Test: tests/test_sting.py::test_the_sting_settles_on_the_brand_and_is_a_usable_bumper
- Refuse a brand with neither a logo nor a name. Test: tests/test_sting.py::test_a_brand_with_nothing_to_show_is_refused
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .cache import discard
from .contract import RushesError
from .ffpipe import Pipe
from .fonts import BOLD
from .made_facts import Facts, look, mark, safely
from .templates.lint import MIN_CONTRAST, surface_contrast
from .util import pipe_ended, put_in_place

SURFACE = "#111419"  # without a card or outline colour
ARRIVE_S = 0.7  # each element's arrival (power4.out)
STAGGER_S = 0.08  # between elements
TRAVEL = 0.04  # upward travel of an arriving element, as a share of the frame height
MARK_CONTRAST = 3.0  # WCAG non-text contrast for the accent rule


def _hex(c: str) -> str:
    return "#" + str(c).lstrip("#")[:6]


def _rgb(c: str) -> tuple[int, int, int]:
    h = _hex(c)[1:]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def colours(brand: dict) -> tuple[str, str, str]:
    """(surface, name colour, rule colour) for ``brand``, each readable on the surface (see the module doc)."""
    surface = _hex(brand.get("card_color") or brand.get("outline_color") or SURFACE)
    text = _hex(brand.get("text_color") or "#FFFFFF")
    if (surface_contrast(text, surface) or 0) < MIN_CONTRAST:
        text = max(("#FFFFFF", "#101010"), key=lambda c: surface_contrast(c, surface) or 0)
    accent = _hex(brand["accent_color"]) if brand.get("accent_color") else text
    if (surface_contrast(accent, surface) or 0) < MARK_CONTRAST:
        accent = text
    return surface, text, accent


def _font(brand: dict, size: int) -> ImageFont.FreeTypeFont:
    from .captions_place import font_file  # noqa: PLC0415

    family = str(brand.get("font") or "")
    path = (font_file(family, True, str(brand.get("font_dir") or "")) if family else None) or str(BOLD)
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.truetype(str(BOLD), size)


def _layers(brand: dict, W: int, H: int) -> list[tuple[Image.Image, int, int]]:
    """The elements, top to bottom, each an RGBA image with its settled top-left corner."""
    _surface, text, accent = colours(brand)
    items: list[Image.Image] = []
    logo = str(brand.get("logo") or "")
    if logo:
        if not Path(logo).is_file():
            raise RushesError("usage", f"brand logo not found: {logo}", fix="fix logo in the brand file")
        im = Image.open(logo).convert("RGBA")
        k = min(0.5 * W / im.width, 0.32 * H / im.height)
        items.append(im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.Resampling.LANCZOS))
    name = str(brand.get("name") or "").strip()
    if name:
        size = round(0.075 * H)
        font = _font(brand, size)
        while size > 8 and font.getlength(name) > 0.85 * W:
            size -= 1
            font = _font(brand, size)
        x0, y0, x1, y1 = font.getbbox(name)
        im = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((-x0, -y0), name, font=font, fill=_rgb(text))
        items.append(im)
        rule = Image.new("RGBA", (max(4, round(min(x1 - x0, 0.3 * W))), max(2, round(0.008 * H))), (*_rgb(accent), 255))
        items.append(rule)
    if not items:
        raise RushesError(
            "usage", "the brand has neither a logo nor a name: nothing to put in a sting", fix="set logo or name in brand.toml"
        )
    gaps = [round(0.04 * H) if i == 0 else round(0.025 * H) for i in range(len(items) - 1)]
    y = (H - sum(im.height for im in items) - sum(gaps)) // 2
    out = []
    for i, im in enumerate(items):
        out.append((im, (W - im.width) // 2, y))
        y += im.height + (gaps[i] if i < len(gaps) else 0)
    return out


def _frame(bg: Image.Image, layers: list, t: float, H: int, arrive: float, stagger: float) -> Image.Image:
    f = bg.copy()
    for i, (im, x, y) in enumerate(layers):
        u = min(1.0, max(0.0, (t - i * stagger) / arrive))
        p = 1 - (1 - u) ** 4  # power4.out
        if p <= 0:
            continue
        el = im if p >= 1 else im.copy()
        if p < 1:
            el.putalpha(im.getchannel("A").point(lambda v, p=p: round(v * p)))
        f.alpha_composite(el, (x, y + round((1 - p) * TRAVEL * H)))
    return f


def render(brand: dict, out: Path, *, width: int, height: int, fps: float = 30.0, seconds: float = 2.5) -> dict:
    """Draw the sting for ``brand`` (``brand_values``) into ``out`` (an .mp4): ``width`` x ``height`` (rounded down to
    even), ``fps``, ``seconds`` long. Returns ``{path, frames, seconds, width, height}``."""
    W, H = int(width) // 2 * 2, int(height) // 2 * 2
    n = max(1, round(float(seconds) * float(fps)))
    layers = _layers(brand, W, H)
    surface = colours(brand)[0]
    bg = Image.new("RGBA", (W, H), (*_rgb(surface), 255))
    # the arrivals take at most 45 % of a short sting, so it always holds the settled brand
    arrive = min(ARRIVE_S, 0.45 * n / fps)
    stagger = min(STAGGER_S, arrive / 4)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part" + out.suffix)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", f"{fps}", "-i", "-"]
    cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a"]
    cmd += ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-crf", "16"]
    cmd += ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    cmd += ["-c:a", "aac", "-b:a", "128k", "-frames:v", str(n), "-t", f"{n / fps:.6f}", "-movflags", "+faststart"]
    logo = str(brand.get("logo") or "")  # one that was generated is known again in the video that opens with it
    cmd += [*mark(safely(lambda: look(logo)) if logo else Facts()), str(tmp)]
    enc = Pipe(cmd, stdin=True)  # stderr to a file: it can never fill a pipe and stall the stream
    assert enc.stdin is not None
    try:
        for k in range(n):
            enc.stdin.write(_frame(bg, layers, k / fps, H, arrive, stagger).convert("RGB").tobytes())
    except BaseException as e:
        if not (isinstance(e, OSError) and pipe_ended(e)):  # it ended early: its own words say why
            enc.abort()
            discard(tmp)
            raise
    code, err = enc.finish()
    if code != 0:
        tmp.unlink(missing_ok=True)
        raise RushesError(
            "stage_failed", f"sting encode failed: {err[-800:]}", fix="check that ffmpeg is installed (rushes doctor)"
        )
    put_in_place(tmp, out)
    return {"path": str(out), "frames": n, "seconds": round(n / fps, 6), "width": W, "height": H}
