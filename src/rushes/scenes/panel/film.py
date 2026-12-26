"""Read the same source frames as presenter appearances, including held frames and redactions."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import numpy as np

from ... import redact
from ...artifacts import read_artifact
from ...engines.face import display_size
from ...exposure_match import grade
from ...media import output_colour, probe, video_stream
from ...picture.camoverlay import _decode
from ...pipeline import Ctx
from ...timeline import load_pieces, video_tail_clone_frames
from .. import make as M
from .. import say
from ..plan import Scene
from ..style import Style
from . import plan
from .page import Film


def frames(ctx: Ctx, role: str, made: M.Made, ing: dict) -> Iterator[np.ndarray]:
    from ...stages.layout import cam_sources  # noqa: PLC0415

    fps = made.score["fps"]
    placed = load_pieces(ctx, role)
    path, off = placed[0][1:]
    size = display_size(path)
    col = output_colour(video_stream(probe(path)))
    picture = read_artifact(ctx.w("picture.json"), "picture") if ctx.w("picture.json").exists() else {}
    exposure = grade(picture, role)
    boxes = [
        {**b, "rush": "cam"}
        for b in redact.load(ctx)
        if b.get("rush", "main") in (redact.MAIN_NAMES if role == "main" else ("cam",))
    ]
    runs = cam_sources(
        placed, made.f0, made.f1, fps, path, off, col, tail_clone=video_tail_clone_frames(ing, role, fps), boxes=boxes
    )
    for run in runs:
        yield from _decode({**run, "exposure": exposure}, (0, 0, *size), size, fps, "rgb24")


def prepare(
    ctx: Ctx,
    s: Scene,
    words: Sequence[say.Word],
    fps: float,
    total: float,
    style: Style,
    size: tuple[int, int],
    scenes: Sequence[Scene],
    index: int,
    cfg: dict | None,
) -> tuple[M.Made, Iterator[np.ndarray]]:
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    role = "cam" if ing.get("cam") else "main"
    source = display_size(ing[role])
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    track = analysis.get("rushes", {}).get(role, {})
    pieces = [p for p, _, _ in load_pieces(ctx, role)]
    made = plan.make(
        s,
        words,
        fps,
        total,
        style,
        size,
        ctx.profile.section("scenes"),
        track,
        pieces,
        source,
        plan.folio(scenes, index),
        float(ctx.p("qa.min_text_px", 30)),
        cfg,
        ctx.take,
    )
    film = Film(made.score)
    camera = frames(ctx, role, made, ing)
    if any("screen" in v for v in film.timeline["frames"]):
        if role != "cam":
            raise ValueError("a screen stage needs a screen recording and a camera")
        screens = frames(ctx, "main", made, ing)
        return made, (film.frame(f, cam, screen) for f, (cam, screen) in enumerate(zip(camera, screens, strict=True)))
    return made, (film.frame(f, cam) for f, cam in enumerate(camera))
