"""Drawn scenes (#1048): while something is explained, a picture of it is drawn, each thing growing out of the last.

The words of the finished cut are read by rule (`rushes.scenes.plan`): the few stretches that name things, numbers or
places get a scene, the rest none. A connected agent may write or change a scene in ``edits.json`` (``scenes``), a model
may improve the rules' one (``scenes.llm``); every document passes the same check. A scene covers the whole frame, so it
never meets a card or a clip (`busy`), and its drawing stays above the captions' strip.

A scene that cannot be drawn, breaks a rule (`rushes.scenes.check`) or takes too long is left out, with the reason in
work/scenes.json: the edit goes on.

Invariants:
- Off, nothing is drawn and no later stage sees a difference. Test: tests/test_scenes_stage.py::test_off_changes_nothing
- A broken or slow scene is left out with its reason. Test: tests/test_scenes_stage.py::test_a_broken_scene_never_stops_the_edit
- A scene never lies over a card, a graphic or a clip. Test: tests/test_scenes_stage.py::test_scenes_keep_clear_of_other_pictures
"""

from __future__ import annotations

import shutil
import time
from collections import deque
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .. import overlays
from ..artifacts import read_artifact, write_artifact
from ..caption_band import KEYS as BAND_KEYS
from ..caption_band import reserved
from ..ffpipe import Pipe
from ..llm import local_endpoint
from ..media import count_frames, fps_rational
from ..pipeline import Ctx, stage
from ..scenes import make as M
from ..scenes import say as Y
from ..timeline import output_fps
from ..util import log, put_in_place

DIR = "scenes"
Z = 40  # over the camera card and the chapter label: the scene has the whole frame
BY_HAND = "by hand"
FRAME_S = 2.0  # a scene may take this long a frame, and START_S more
START_S = 60.0
_PRIOR_OVERLAY_OWNERS = frozenset({"broll", "cards", "camoverlay", "graphics", "chapterstrip"})
_FILLING = frozenset({"broll", "cards", "graphics"})


class TooSlow(Exception):
    pass


def spoken(ctx: Ctx) -> tuple[list[Y.Word], list[float]]:
    """The words of the finished cut in output time, and when each was said in the take."""
    from ..trims import is_filler  # noqa: PLC0415
    from .captions import caption_stream  # noqa: PLC0415

    edl = read_artifact(ctx.w("edl.json"), "edl")
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    items = read_artifact(ctx.w("trims.json"), "trims")["items"] if ctx.w("trims.json").exists() else []
    took = {int(w.get("i", k)): float(w["t0"]) for k, w in enumerate(words)}
    out, src, _ = caption_stream(words, edl, items)
    rows = [(Y.Word(float(a), float(b), str(t)), took[int(i)]) for (a, b, t), i in zip(out, src) if not is_filler(Y.bare(str(t)))]
    return [w for w, _ in rows], [t for _, t in rows]


def busy(ctx: Ctx) -> list[tuple[float, float]]:
    """Where a card, a graphic or a clip over the voice already has the picture."""
    return [(float(o["out0"]), float(o["out1"])) for o in overlays.load(ctx, owners=_FILLING) if o.get("kind") != "credit"]


def _inputs(ctx: Ctx) -> list[Path]:
    edits = [ctx.take / "edits.json"]
    if not (ctx.p("scenes.enabled", False) or ctx.edits().get("scenes")):
        return edits
    there = [ctx.w(f"{n}.json") for n in ("edl", "words", "trims", "ingest")]
    return edits + [p for p in there if p.exists()] + [f for f in overlays.files(ctx) if f.stem in _PRIOR_OVERLAY_OWNERS]


def _key_values(ctx: Ctx, values: dict) -> dict:
    """The model joins the key only where it is asked."""
    if not (values.get("scenes.enabled") and values.get("scenes.llm")):
        return {k: v for k, v in values.items() if not k.startswith("llm")}
    return {**values, "llm.local_endpoint": local_endpoint(ctx.profile.section("llm"))}


def _record(
    ctx: Ctx, reason: str | None, scenes: list[dict] | None = None, skipped: list[dict] | None = None, **more: Any
) -> None:
    write_artifact(ctx.w("scenes.json"), "scenes", {"reason": reason, "scenes": scenes or [], "skipped": skipped or [], **more})


@stage(
    "scenes",
    edits=("scenes",),
    reads=["scenes", "llm", "brand_values", "render.width", "render.height", "qa.min_text_px", *BAND_KEYS],
    inputs=_inputs,
    outputs=["work/scenes.json"],
    needs=["work/edl.json", "work/words.json", "work/trims.json", "work/ingest.json",
           *(f"work/overlays/{o}.json" for o in sorted(_PRIOR_OVERLAY_OWNERS))],
    writes=[f"work/{DIR}/**", "work/overlays/scenes.json"],
    key_values=_key_values,
    tool="ffmpeg",
    mem_gb=2.0,
    cpu_cost=4,
)  # fmt: skip
def scenes(ctx: Ctx) -> None:
    """Pictures drawn for the words while something is explained, each growing out of the last."""
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    overlays.clear(ctx, "scenes")
    on, rows = bool(ctx.p("scenes.enabled", False)), list(ctx.edits().get("scenes") or [])
    if not on and not any("scene" in r for r in rows):
        _record(ctx, "scenes.enabled = false")
        return
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl, read_artifact(ctx.w("ingest.json"), "ingest") if ctx.w("ingest.json").exists() else None)
    size = (int(ctx.p("render.width")), int(ctx.p("render.height")))
    words, took = spoken(ctx)
    style = M.style_of(ctx.p("scenes") or {}, str(ctx.p("brand_values.accent_color") or ""))
    cfg = {**ctx.profile.section("llm"), "job": "ideas"} if on and ctx.p("scenes.llm") else None
    plans, skipped = M.plans(words, took, rows, busy(ctx), on, int(ctx.p("scenes.most", 3)), float(ctx.p("scenes.apart_s", 20.0)))
    total = float(edl["runtime"])
    band = reserved(ctx)
    done: list[dict] = []
    for n, s in enumerate(plans):
        part = words[s.i0 : s.i1 + 1]
        about = {"t": round(took[s.i0], 3), "text": " ".join(w.text for w in part)[:200]}
        clip = ctx.w(DIR) / f"scene-{n:02d}.mkv"
        try:
            made = M.make(s, words, fps, total, style, size, band.y if band else None, float(ctx.p("qa.min_text_px", 30.0)), cfg)
            ctx.w(DIR).mkdir(parents=True, exist_ok=True)
            _draw(ctx, made.score, clip, size, fps, (n, len(plans)))
        except Exception as e:  # noqa: BLE001 - one scene never costs the edit
            clip.unlink(missing_ok=True)
            skipped.append(about | {"why": str(e)[:400] or type(e).__name__})
            log(f"WARNING: scenes: left out the scene at {s.t0:.1f} s: {str(e)[:200] or type(e).__name__}")
            ctx.events.notice("warning", "One drawn scene was left out.", fix="Its reason is in work/scenes.json.")
            continue
        id_ = f"scene-{n:02d}"
        overlays.register(
            ctx, id_, "drawn-scene", made.f0 / fps, made.f1 / fps, (0.0, 0.0, 1.0, 1.0), clip, Z, layer="base",
            reason=BY_HAND if s.why == BY_HAND else s.why, text_px=round(made.text_px * size[1] / 1080, 1),
        )  # fmt: skip
        done.append(
            about
            | {
                "id": id_, "f0": made.f0, "f1": made.f1, "words": len(part), "scene": made.doc, "why": s.why, "worth": s.worth,
                "writer": made.writer, "clip": f"work/{DIR}/{clip.name}",
                "changes": [{"f": made.f0 + max(0, x["f"]), "word": part[x["word"]].text, "do": x["do"], "of": x["of"]} for x in made.score["facts"]],
            }
        )  # fmt: skip
        ctx.events.decided(f"scene at {s.t0:.1f} s", s.why, chosen=id_)
    reason = None if done else "no stretch of the words names enough to draw" if not skipped else "no scene could be drawn"
    _record(ctx, reason, done, skipped, fps=fps, width=size[0], height=size[1], palette=style.palette)
    log(f"scenes: {len(done)} drawn, {len(skipped)} left out")


def _draw(ctx: Ctx, score: dict, clip: Path, size: tuple[int, int], fps: float, at: tuple[int, int]) -> None:
    """The scene's clip: exactly its frames, lossless, drawn on a few threads and written in order."""
    from ..scenes import draw  # noqa: PLC0415

    r, n = fps_rational(fps), int(score["frames"])
    tmp = clip.with_name(clip.stem + ".part.mkv")
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-", "-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "16"]
    cmd += ["-pix_fmt", "bgr0", str(tmp)]
    painter = draw.Painter(score, *size)
    until = time.monotonic() + START_S + FRAME_S * n
    threads = max(1, min(6, ctx.compute_threads()))
    proc = Pipe(cmd, stdin=True)
    try:
        with ThreadPoolExecutor(threads) as pool:
            waiting: deque = deque()
            for f in range(n):
                waiting.append(pool.submit(painter.frame, f))
                if len(waiting) > threads:
                    proc.stdin.write(waiting.popleft().result().tobytes())  # type: ignore[union-attr]
                if time.monotonic() > until:
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise TooSlow(f"it took longer than {START_S + FRAME_S * n:.0f} s to draw")
                if f % 15 == 0:
                    ctx.events.progress(fraction=(at[0] + f / n) / max(1, at[1]))
            while waiting:
                proc.stdin.write(waiting.popleft().result().tobytes())  # type: ignore[union-attr]
    except BaseException:
        proc.abort()
        tmp.unlink(missing_ok=True)
        raise
    code, err = proc.finish()
    if code != 0 or count_frames(tmp) != n:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"its clip could not be written: {err[-300:]}")
    put_in_place(tmp, clip)


def load(ctx: Ctx) -> Sequence[dict]:
    """The scenes of work/scenes.json."""
    f = ctx.w("scenes.json")
    return read_artifact(f, "scenes")["scenes"] if f.exists() else []
