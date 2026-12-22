"""A still from the synthetic sample, with draft framing, background blur and captions.
Only the bundled media and font are read. Profile paths, plugins and model choices never run here.
"""

from __future__ import annotations

import io
import math
import re
import time
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .. import profile_builder, profiles
from ..contract import RushesError
from . import media, spec


@lru_cache(maxsize=1)
def _frame() -> bytes:
    return media.frame_png(spec.example_source() / "take.mp4", 1.8, 360)


def _caption(image: Image.Image, profile: profiles.Profile) -> None:
    if not profile.get("captions.burn") or profile.get("captions.mode") == "off":
        return
    draw = ImageDraw.Draw(image)
    size = max(10, min(60, int(image.height * profile.get("captions.size"))))
    font = ImageFont.load_default(size=size)
    words = ["sample"] if profile.get("captions.show") == "word" else "Welcome to this short sample take.".split()
    case = profile.get("captions.case")
    words = [w.upper() if case == "upper" else w.lower() if case == "lower" else w for w in words]
    x = (image.width - draw.textlength(" ".join(words), font=font)) / 2
    y = image.height * profile.get("captions.position")
    accent = str(profile.get("brand_values.accent_color", ""))
    if not re.fullmatch("#[a-fA-F0-9]{6}", accent):
        accent = "#f2c14e"
    for word in words:
        active = profile.get("captions.style") == "highlight" and word.lower() == "sample"
        colour = accent if active else "white"
        draw.text((x, y), word, fill=colour, font=font, anchor="lm", stroke_width=2, stroke_fill="black")
        x += draw.textlength(word + " ", font=font)


def render(body: dict, paths: list[str]) -> tuple[float, dict]:
    start = time.monotonic()
    if "profile" in body:
        profile = profiles.load(body["profile"], paths)
    else:
        try:
            profile, _, _ = profile_builder.draft_profile(body["answers"], body.get("set"))
        except profile_builder.ProfileBuilderError as e:
            raise RushesError("usage", str(e), fix="check the profile answers and reviewed keys") from e

    # The gold square is the moving subject in scripts/make_sample_take.py.
    x, y = int(280 + 200 * math.sin(1.8 / 3)), int(140 + 60 * math.cos(1.8 / 2))
    box = (x, y, x + 80, y + 80)
    if (spec.example_source() / "take.mp4").is_file():
        before = Image.open(io.BytesIO(_frame())).convert("RGB")
    else:  # a wheel has no sample media
        before = Image.new("RGB", (640, 360), "#1d2b3a")
        draw = ImageDraw.Draw(before)
        for i in range(0, 640, 40):
            draw.line((i, 0, i, 360), fill="#3a425a")
        draw.rectangle(box, fill="#f2c14e")
    after = before.copy()
    if profile.get("bokeh.enabled"):
        after = before.filter(ImageFilter.GaussianBlur(10 * profile.get("bokeh.strength")))
        after.paste(before.crop(box), box)
    inset = {"subtle": 12, "energetic": 32}.get(profile.get("moves.style"), 0)
    if inset:
        after = after.crop((inset * 16 // 9, inset, 640 - inset * 16 // 9, 360 - inset)).resize(before.size)
    _caption(after, profile)
    frames = {}
    for view, frame in (("before", before), ("after", after)):
        buf = io.BytesIO()
        frame.save(buf, format="PNG")
        frames[view] = buf.getvalue()
    return round(time.monotonic() - start, 3), frames
