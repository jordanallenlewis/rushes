"""A still from the synthetic sample, with draft framing, background blur and captions.
Only the bundled media and font are read. Profile paths, plugins and model choices never run here.
"""

from __future__ import annotations

import io
import math
import time
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from .. import profile_builder, profiles
from ..contract import RushesError
from ..look import sketch
from . import media, spec


@lru_cache(maxsize=1)
def _frame() -> bytes:
    return media.frame_png(spec.example_source() / "take.mp4", 1.8, 360)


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
    after = sketch.words(after, profile.get)
    frames = {}
    for view, frame in (("before", before), ("after", after)):
        buf = io.BytesIO()
        frame.save(buf, format="PNG")
        frames[view] = buf.getvalue()
    return round(time.monotonic() - start, 3), frames
