"""The pictures a script asks an image service for: made once, kept in the project beside the recordings.

``picture-0200-a-jar-of-honey-1a2b3c4d.png`` belongs to line 200; its name holds the request, so another request is another
file and one that is there is not made again. It is a file like any other: the storyboard lays it over its line, and a person can
put another one there. Without a service, or when it fails, nothing is made and the storyboard asks for the shot.

Invariants:
- A picture that is there is not asked for again. Test: tests/test_idea_pictures.py::test_a_picture_is_made_once
- Without a service the line says what is missing. Test: tests/test_idea_pictures.py::test_without_a_service_the_shot_is_missing
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from .. import generate
from ..cache import atomic_write
from ..util import vhash

ENDS = "One clear subject in the middle, natural light, real materials, calm and uncluttered. No people, no writing."


def made_file(ln: dict) -> str:
    """The name the made picture of a line has."""
    say = " ".join(str(ln["picture"].get("say") or "").lower().split())
    slug = "-".join(re.findall(r"[a-z0-9]+", say)[:5])[:32]
    return "-".join(x for x in (f"picture-{ln['n']:04d}", slug, vhash([say])[:8]) if x) + ".png"


def make(ctx: Any, doc: dict) -> dict:
    """Make what is missing: ``{made: [file], notices}``."""
    take = Path(ctx.take)
    todo = [ln for ln in doc["lines"] if ln["picture"]["kind"] == "make" and not (take / made_file(ln)).is_file()]
    if not todo:
        return {"made": [], "notices": []}
    size = (int(ctx.p("render.width", 1920)), int(ctx.p("render.height", 1080)))
    ready, reasons = generate.image_ready(ctx.profile, prompted=True)
    if ready is None:
        return {
            "made": [],
            "notices": [f"No image service is set up here ({reasons[0]}), so the storyboard asks for these pictures."],
        }
    made, notices = [], []
    for ln in todo:
        want = " ".join(str(ln["picture"]["say"]).split()).rstrip(".")
        got = generate.image(
            f"{want}. {ENDS}", size, ctx=ctx.profile, cache_dir=take / "_rushes" / ".idea" / "pictures", prompted=True
        )
        if got.path is None or got.provider == "none":
            notices.append(f"“{want}” could not be made ({'; '.join(got.notices)[-200:] or 'no reason given'}).")
            continue
        dst = take / made_file(ln)
        with atomic_write(dst) as tmp:
            shutil.copyfile(got.path, tmp)
        side = got.path.with_name(got.path.name + ".json")
        if side.is_file():
            shutil.copyfile(side, dst.with_name(dst.name + ".json"))
        made.append(dst.name)
    return {"made": made, "notices": notices}
