"""Drawn scenes (#1048): while something is explained, a picture of it is drawn, each thing growing out of the last.

The words of the finished cut are read by rule (`rushes.scenes.plan`): the few stretches that name things, numbers or
places get a scene, the rest none. A connected agent may write or change a scene in ``edits.json`` (``scenes``), a model
may improve the rules' one (``scenes.llm``); every document passes the same check. A scene covers the whole frame, so it
never meets a card or a clip (`busy`), and its drawing stays above the captions' strip.

With an image service (``[generate]``) the scene's things are made as pictures in one material (``scenes.style``) and
stand on one stage (`rushes.scenes.tableau`). Where that is not possible, the whole scene is drawn with icons and
work/scenes.json says why (``style_why``); every made picture is named there (``pictures``).

A scene that cannot be drawn, breaks a rule (`rushes.scenes.check`) or takes too long is left out, with the reason in
work/scenes.json: the edit goes on.

Invariants:
- Every approved table gets a drawing or a named failure. Test: tests/test_storyboard_enforcement.py::test_approved_table_must_be_drawn
- Off, nothing is drawn and no later stage sees a difference. Test: tests/test_scenes_stage.py::test_off_changes_nothing
- A broken or slow scene is left out with its reason. Test: tests/test_scenes_stage.py::test_a_broken_scene_never_stops_the_edit
- A scene without its pictures is drawn with icons, and says why. Test: tests/test_scenes_made.py::test_without_a_service_icons_are_drawn_and_it_says_so
- A scene never lies over a card, a graphic or a clip. Test: tests/test_scenes_stage.py::test_scenes_keep_clear_of_other_pictures
"""

from __future__ import annotations

import shutil
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import overlays
from ..artifacts import read_artifact, write_artifact
from ..cache import discard
from ..caption_band import KEYS as BAND_KEYS
from ..caption_band import reserved
from ..ffpipe import Pipe
from ..llm import local_endpoint
from ..media import count_frames, fps_rational
from ..pipeline import Ctx, stage
from ..scenes import make as M
from ..scenes import numbers
from ..scenes import say as Y
from ..storyboard import follow, pins
from ..timeline import output_fps
from ..util import log, put_in_place

if TYPE_CHECKING:
    import numpy as np

    from ..scenes import plan, tableau

DIR = "scenes"
Z = 40  # over the camera card and the chapter label: the scene has the whole frame
BY_HAND = "by hand"
ICONS = "icons"  # of scenes.style; every other one is a material of `rushes.scenes.tableau`
NUMBERS = "numbers"  # a picture of a table (`rushes.scenes.numbers`)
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


def in_take_time(ctx: Ctx, rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """The rows on the clock of the take: one that names its recording is written on that one's. And those that name one
    this video is not made of."""
    from ..storyboard.bind import places  # noqa: PLC0415

    out, left = [], []
    if not any("file" in r for r in rows):
        return rows, left
    add = places(read_artifact(ctx.w("ingest.json"), "ingest"))
    for r in rows:
        if "file" in r and r["file"] not in add:
            left.append({"t": r["t"], "text": "", "why": f"{r['file']} is not one of the recordings this video is cut from"})
        else:
            out.append(numbers.clock(r, add[r["file"]]) if "file" in r and not r.get("entry") else r)
    return out, left


def busy(ctx: Ctx) -> list[tuple[float, float]]:
    """Where a card, a graphic or a clip over the voice already has the picture."""
    return [(float(o["out0"]), float(o["out1"])) for o in overlays.load(ctx, owners=_FILLING) if o.get("kind") != "credit"]


def _rows(ctx: Ctx) -> list[dict]:
    rows = ctx.edits().get("scenes") or []
    if not pins.path(ctx.work, "scenes").is_file():
        return rows
    # Frozen data pictures replace the storyboard entries in edits.json. Other drawn scenes are independent.
    other = [r for r in rows if not numbers.is_one(r.get("scene"))]
    return other + [dict(a["request"], entry=a["key"], front=bool(a.get("front"))) for a in pins.asks(ctx, "scenes")]


def _inputs(ctx: Ctx) -> list[Path]:
    edits = [ctx.take / "edits.json"]
    if not (ctx.p("scenes.enabled", False) or _rows(ctx)):
        return edits
    there = [ctx.w(f"{n}.json") for n in ("edl", "words", "trims", "ingest")]
    for row in _rows(ctx):
        if numbers.is_one(row.get("scene")):
            there.append(ctx.take / numbers.T.FOLDER / str(row["scene"]["data"]["file"]))
    return edits + [p for p in there if p.is_file()] + [f for f in overlays.files(ctx) if f.stem in _PRIOR_OVERLAY_OWNERS]


def _key_values(ctx: Ctx, values: dict) -> dict:
    """The model and the image service join the key only where they are asked."""
    if any(numbers.is_one(r.get("scene")) for r in _rows(ctx)):
        # Choosing paper explicitly changes the chart even though the inherited setting also reads "paper".
        values = {**values, "chart_brand": M.chart_brand(ctx.profile)}
    if values.get("scenes.style") == ICONS or not (values.get("scenes.enabled") or _rows(ctx)):
        values = {k: v for k, v in values.items() if not k.startswith("generate")}
    if not (values.get("scenes.enabled") and values.get("scenes.llm")):
        return {k: v for k, v in values.items() if not k.startswith("llm")}
    return {**values, "llm.local_endpoint": local_endpoint(ctx.profile.section("llm"))}


def _record(
    ctx: Ctx, reason: str | None, scenes: list[dict] | None = None, skipped: list[dict] | None = None, **more: Any
) -> None:
    write_artifact(ctx.w("scenes.json"), "scenes", {"reason": reason, "scenes": scenes or [], "skipped": skipped or [], **more})


@stage(
    "scenes",
    version=4,  # 4: lit bars fill the available height above captions
    edits=("scenes",),
    reads=["scenes", "llm", "generate", "brand_values", "render.width", "render.height", "qa.min_text_px", *BAND_KEYS],
    inputs=_inputs,
    outputs=["work/scenes.json"],
    needs=["work/edl.json", "work/words.json", "work/trims.json", "work/ingest.json",
           *(f"work/overlays/{o}.json" for o in sorted(_PRIOR_OVERLAY_OWNERS))],
    writes=[f"work/{DIR}/**", "work/overlays/scenes.json","work/followed/scenes.json"],
    key_values=_key_values,
    tool="ffmpeg",
    mem_gb=3.0,
    cpu_cost=4,
)  # fmt: skip
def scenes(ctx: Ctx) -> None:
    """Pictures drawn for the words while something is explained, each growing out of the last."""
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    overlays.clear(ctx, "scenes")
    on, rows = bool(ctx.p("scenes.enabled", False)), _rows(ctx)
    asked = pins.asks(ctx, "scenes")
    pins.record(ctx, "scenes", [])
    if not on and not any("scene" in r for r in rows):
        _record(ctx, "scenes.enabled = false")
        return
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl, read_artifact(ctx.w("ingest.json"), "ingest") if ctx.w("ingest.json").exists() else None)
    size = (int(ctx.p("render.width")), int(ctx.p("render.height")))
    words, took = spoken(ctx)
    settings, accent = ctx.profile.section("scenes"), str(ctx.p("brand_values.accent_color") or "")
    style = M.style_of(settings, accent)
    brand = M.chart_brand(ctx.profile) if any(numbers.is_one(r.get("scene")) for r in rows) else None
    chart = M.style_of(settings, accent, brand) if brand is not None else style
    cfg = {**ctx.profile.section("llm"), "job": "ideas"} if on and ctx.p("scenes.llm") else None
    clock = follow.Clock(edl["pieces"], read_artifact(ctx.w("words.json"), "words"), fps)
    out = {a["key"] for a in asked if clock.out(a)}
    rows, skipped = in_take_time(ctx, [r for r in rows if r.get("entry") not in out])
    for row in rows:
        if row.get("entry"):
            row["opening_end"] = max((p["f1"] / fps for p in edl["pieces"] if p.get("cold_open")), default=0)
    most, apart = int(ctx.p("scenes.most", 3)), float(ctx.p("scenes.apart_s", 20.0))
    plans, left = M.plans(words, took, rows, busy(ctx), on, most, apart, ctx.take)
    skipped += [{"ask" if k == "entry" else k: v for k, v in r.items() if k != "entry" or v} for r in left]
    total = float(edl["runtime"])
    band = reserved(ctx)
    from ..scenes import draw  # noqa: PLC0415

    look = None
    if style.made:
        from ..scenes.tableau import look_of  # noqa: PLC0415

        look = look_of(style)
    taken = sorted([t for t, _ in busy(ctx)] + [s.t0 for s in plans])
    done: list[dict] = []
    making = pins.Making(ctx)

    def laid(s: plan.Scene) -> M.Made:
        chosen, floor, least = (
            chart if numbers.is_one(s.doc) else style,
            band.y if band else None,
            float(ctx.p("qa.min_text_px", 30.0)),
        )
        return M.make(s, words, fps, total, chosen, size, floor, least, cfg, ctx.take)

    def refused(s: plan.Scene) -> str:
        """Why the picture cannot be made by its own rules, "" when it can. Anything else that goes wrong is a fault."""
        try:
            laid(s)
        except M.Refused as e:
            return str(e)
        return ""

    broken = {r["entry"] for r in rows if r.get("entry") and numbers.is_one(r.get("scene")) and not _readable(ctx, r)}
    for s in [s for s in plans if s.entry]:  # laying one out takes no time: all that were approved, before the first is drawn
        try:
            why = making(s.entry, partial(refused, s), "The data picture could not be laid out", s.t0)
        except Exception as e:  # noqa: BLE001 - said below, as for one that cannot be drawn
            why = str(e)[:400] or type(e).__name__
            broken.add(s.entry)
        if why:
            skipped.append({"t": round(took[s.i0], 3), "text": "", "ask": s.entry, "why": why})
            plans.remove(s)
    if broken:  # nothing more is drawn until the file is back
        plans = []

    def attempt(n: int, s: plan.Scene, part: Sequence[Y.Word], clip: Path) -> tuple:
        """Draw one scene from nothing."""
        made = laid(s)
        ctx.w(DIR).mkdir(parents=True, exist_ok=True)
        f0, f1, facts, text_px, more = made.f0, made.f1, made.score["facts"], made.text_px, {"style": ICONS}
        if "data" in made.doc:
            table = numbers.read(ctx.take, made.doc["data"])
            more = {"style": NUMBERS, "table": {"file": f"{numbers.T.FOLDER}/{table.name}", "sha256": table.sha256}}
        elif look is not None:
            try:
                last = min([total, *(t for t in taken if t > s.t0 + 0.1)])
                film, more = _film(ctx, made.doc, s, part, last, fps, look, size, band.y if band else None)
                _draw(ctx, (film.film.frame, film.f1 - film.f0), clip, size, fps, (n, len(plans)), most=3)
                f0, f1, facts, text_px = film.f0, film.f1, film.facts, film.text_px
            except Exception as e:  # noqa: BLE001 - the whole scene with icons, never a mix
                more = {"style": ICONS, "style_why": str(e)[:400] or type(e).__name__}
                log(f"scenes: the scene at {s.t0:.1f} s is drawn with icons: {more['style_why'][:300]}")
        if more["style"] in (ICONS, NUMBERS):
            _draw(ctx, (draw.Painter(made.score, *size).frame, f1 - f0), clip, size, fps, (n, len(plans)))
            if icons_why := more.get("style_why"):  # said once the icons are there
                from ..scenes.tableau.pictures import SOURCED  # noqa: PLC0415

                ctx.events.notice(
                    "notice", f"A scene is drawn with icons, not with made pictures: {icons_why[:200]}", video_t=round(f0 / fps, 3),
                    fix='Nothing to do: its source is on the picture. scenes.style = "icons" draws every scene so.' if icons_why == SOURCED
                    else 'Set up an image service (docs/generate.md), or scenes.style = "icons" to keep the icons.',
                )  # fmt: skip
        return made, f0, f1, facts, text_px, more

    for n, s in enumerate(plans):
        part = words[s.i0 : s.i1 + 1]
        about = {"t": round(took[s.i0], 3), "text": " ".join(w.text for w in part)[:200]}
        if s.entry:
            about["ask"] = s.entry
        clip = ctx.w(DIR) / f"scene-{n:02d}.mkv"

        try:
            made, f0, f1, facts, text_px, more = making(
                s.entry, partial(attempt, n, s, part, clip), "The data picture could not be drawn", s.t0
            )
        except Exception as e:  # noqa: BLE001 - one scene never costs the edit
            clip.unlink(missing_ok=True)
            skipped.append(about | {"why": str(e)[:400] or type(e).__name__})
            log(f"WARNING: scenes: left out the scene at {s.t0:.1f} s: {str(e)[:200] or type(e).__name__}")
            ctx.events.notice(
                "warning", "One drawn scene was left out.", fix="Its reason is in work/scenes.json.", video_t=round(s.t0, 3)
            )
            if s.entry:
                broken.add(s.entry)
                break
            continue
        id_ = f"scene-{n:02d}"
        overlays.register(
            ctx, id_, "drawn-scene", f0 / fps, f1 / fps, (0.0, 0.0, 1.0, 1.0), clip, Z, layer="base",
            reason=BY_HAND if s.why == BY_HAND else s.why, text_px=round(text_px * size[1] / 1080, 1),
        )  # fmt: skip
        done.append(
            about
            | more
            | {
                "id": id_, "f0": f0, "f1": f1, "words": len(part), "scene": made.doc, "why": s.why, "worth": s.worth,
                "writer": made.writer, "clip": f"work/{DIR}/{clip.name}",
                "changes": [{"f": f0 + max(0, round(x["f"])), "word": part[x["word"]].text, "do": x["do"], "of": x["of"]} for x in facts],
            }
        )  # fmt: skip
        ctx.events.decided(f"scene at {s.t0:.1f} s", s.why, chosen=id_)
    reason = None if done else "no stretch of the words names enough to draw" if not skipped else "no scene could be drawn"
    used = chart if done and all(d["style"] == NUMBERS for d in done) else style
    _record(ctx, reason, done, skipped, fps=fps, width=size[0], height=size[1], palette=used.palette)
    pins.record(
        ctx, "scenes", asked, {s["ask"]: s["why"] for s in skipped if s.get("ask")}, {s.get("ask") for s in done}, broken=broken
    )
    log(f"scenes: {len(done)} drawn, {len(skipped)} left out")


def _readable(ctx: Ctx, row: dict) -> bool:
    try:
        return bool(numbers.read(ctx.take, row["scene"]["data"]))
    except (OSError, ValueError):
        return False


def _film(
    ctx: Ctx, doc: dict, s: plan.Scene, part: Sequence[Y.Word], last: float, fps: float, look: tableau.Look, size: tuple[int, int],
    floor: float | None,
) -> tuple[tableau.Made, dict]:  # fmt: skip
    """The scene with made pictures, and what work/scenes.json says of them."""
    from ..scenes import tableau  # noqa: PLC0415
    from ..scenes.tableau import pictures as P  # noqa: PLC0415

    root, needs = P.folder(ctx.take), tableau.wanted(doc, part, size, look)
    got = P.make(ctx, root, needs, look, P.said_for(part))
    film = tableau.make(doc, part, s.t1, last, fps, look, size, root, needs, got, floor, float(ctx.p("qa.min_text_px", 30.0)))
    rows = [{**asdict(p), "generated": not p.drawn, "file": "" if p.drawn else f"_rushes/{P.FOLDER}/{p.file}"} for p in got]
    return film, {"style": look.name, "pictures": rows}


def _draw(
    ctx: Ctx, film: tuple[Callable[[int], np.ndarray], int], clip: Path, size: tuple[int, int], fps: float, at: tuple[int, int],
    most: int = 6,
) -> None:  # fmt: skip
    """The scene's clip: exactly the frames of ``film`` (what paints one, how many), lossless, drawn on up to ``most``
    threads and written in order."""
    frame, n = film
    r = fps_rational(fps)
    tmp = clip.with_name(clip.stem + ".part.mkv")
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-", "-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "16"]
    cmd += ["-pix_fmt", "bgr0", str(tmp)]
    until = time.monotonic() + START_S + FRAME_S * n
    threads = max(1, min(most, ctx.compute_threads()))
    proc = Pipe(cmd, stdin=True)
    try:
        with ThreadPoolExecutor(threads) as pool:
            waiting: deque = deque()
            for f in range(n):
                waiting.append(pool.submit(frame, f))
                if len(waiting) > threads:
                    proc.stdin.write(waiting.popleft().result().tobytes())  # type: ignore[union-attr]
                if time.monotonic() > until:
                    pool.shutdown(wait=False, cancel_futures=True)
                    raise TooSlow(f"it took longer than {START_S + FRAME_S * n:.0f} s to draw")
                if f % 15 == 0:
                    ctx.events.progress(fraction=(at[0] + f / n) / max(1, at[1]))
            while waiting:
                proc.stdin.write(waiting.popleft().result().tobytes())  # type: ignore[union-attr]
        code, err = proc.finish()
        if code != 0 or count_frames(tmp) != n:
            raise RuntimeError(f"its clip could not be written: {err[-300:]}")
    except BaseException:
        proc.abort()
        discard(tmp)
        raise
    put_in_place(tmp, clip)


def load(ctx: Ctx) -> Sequence[dict]:
    """The scenes of work/scenes.json."""
    f = ctx.w("scenes.json")
    return read_artifact(f, "scenes")["scenes"] if f.exists() else []
