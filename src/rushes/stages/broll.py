"""broll: short B-roll clips over the A-roll picture where their phrases are spoken (docs/stages/broll.md).

Runs right after ``picture``: it needs the cut (the output timeline), the transcript (the phrases) and the picture fit,
and every later picture stage reads its spans (``work/broll.json``): moves places no camera move under a span, bokeh
skips pieces a span covers whole, camoverlay draws the speaker (the A-roll itself) in its card over ``screen+cam``
spans. Placement is ``rushes.broll.plan`` (pure, deterministic; every span an R2 decision ``broll:<hash>``; review
vetoes from edits.json ``broll`` come off last, so other ids never move).

Per span it writes ``work/broll/span-NNNN.mkv``: exactly the span's frames at the output rate, the insert's clip
from its playback position (``restart`` or ``continue``), past its end held on the last frame (``hold``) or looped with
a crossfade (``loop``), fitted to the master frame with ``picture.fit``, lossless FFV1. Each clip is registered as a
base-layer overlay (``layer = "base"``: full frame, under the camera card, graphics and captions; captions and qa do
not treat it as a floating box) with a ``broll.transition_s`` crossfade in and out, or, with ``transitions.style =
"material"``, a matched seam chosen from the frames (``rushes.picture.transitions``) baked into the clip's alpha. The voice is the A-roll's audio
throughout; a B-roll's own sound is never mixed.

Invariants:
- Reading, preparation and drawing share one retry per showing. Test: tests/test_broll_retry.py::test_still_preparation_shares_the_picture_retry
- Only a failed, approved picture gets one retry. Test: tests/test_broll_retry.py::test_retry_only_the_failed_picture
- An unmatched material side cuts without an overlay fade. Test: tests/test_broll_stage.py::test_unmatched_material_cuts_without_fading
- Disabled B-roll contributes no overlay or downstream cache input. Test: tests/test_broll_stage.py::test_broll_off_keeps_every_key_and_writes_no_overlay
- A review veto removes the matching insert and records why. Test: tests/test_broll_stage.py::test_review_pack_lists_the_span_and_a_reject_vetoes_exactly_it
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterable, Iterator
from functools import partial
from pathlib import Path

from .. import broll as B
from .. import broll_focus as F
from .. import join_style as J
from .. import made_facts as G
from .. import overlays, pages, sdr
from .. import voice_lead as VL
from ..artifacts import read_artifact, schema_id, write_artifact
from ..cache import read_text_shared
from ..caption_band import KEYS as BAND_KEYS
from ..caption_band import reserved
from ..footage import owed, sources
from ..hardware import mezzanine_encoder
from ..media import (
    cfr_filter,
    count_frames,
    even_rates,
    format_duration,
    fps_of,
    fps_rational,
    output_colour,
    probe,
    video_stream,
)
from ..picture import transitions as T
from ..pipeline import Ctx, StageFailed, stage
from ..render import ff
from ..render.camera import Seg, move_filter, sample, zoom_box
from ..storyboard import follow, pins
from ..timeline import from_dicts, output_fps
from ..util import filter_script_flag, log, put_in_place, run
from .picture import fit_chain

DIR = "broll"
Z = 5  # the base layer's top: under the camera card (10), graphics and captions
JOIN_S = 0.2  # an approved join where the profile itself cuts
FILL_TOLERANCE = 0.002  # a clip's shape this close to the frame's fills it
MEASURE_W = 320  # an insert's window is measured (black bars, motion) at this width


def broll_edits(ctx: Ctx) -> list[Path]:
    """``[work/edits_broll.json]``: the take's B-roll vetoes (edits.json ``broll``) alone, rewritten only when they
    change, so the broll key follows them and no other edit; nothing (and no file) without a veto."""
    p = ctx.w("edits_broll.json")
    vetoes = ctx.edits().get("broll") or []
    if not vetoes:
        p.unlink(missing_ok=True)
        return []
    want = {"schema": schema_id("edits_broll"), "broll": vetoes}
    try:
        same = json.loads(read_text_shared(p)) == want
    except (OSError, ValueError):
        same = False
    if not same:
        write_artifact(p, "edits_broll", want)
    return [p]


def insert_files(ctx: Ctx, ing: dict) -> dict[str, dict]:
    """ingest.json's B-roll records with ``file`` pointing into this run folder. A generated clip (rushes#259) is
    found by its ``generated.asset`` below the work folder, never by the absolute path ingest wrote: a take-store
    restore brings the clip into this run folder, and the path ingest recorded belongs to the run that made it."""
    out = {}
    for name, rec in (ing.get("broll") or {}).items():
        asset = str((rec.get("generated") or {}).get("asset") or "")
        if asset:
            work = ctx.work.resolve()
            f = (work / asset).resolve()
            if not f.is_relative_to(work):
                raise StageFailed(
                    f"broll insert {name!r}: generated asset {asset!r} is outside the work folder",
                    detail="Choose a clip saved in this project.",
                )
            rec = {**rec, "file": str(f)}
        out[name] = rec
    return out


def _inputs(ctx: Ctx) -> list[Path]:
    paths = [ctx.w(n) for n in ("ingest.json", "edl.json", "words.json", "sentences.json")]
    if VL.split(ctx.p):
        paths.append(ctx.w("voice.wav"))  # where the voice really starts
    try:
        ing = json.loads(read_text_shared(ctx.w("ingest.json")))
    except (OSError, ValueError):
        ing = {}
    try:
        recs = insert_files(ctx, ing)
    except StageFailed:
        recs = {}
    files = [Path(b["file"]) for b in recs.values() if Path(b.get("file", "")).is_file()]
    sidecars = [f for f in (F.sidecar(c) for c in files) if f is not None]  # focus tracks (rushes.broll_focus)
    shown = [p for p in board_files(ctx).values() if p is not None]
    files += shown + [f for p in shown if (f := p.with_name(p.name + ".json")).is_file() and pages.shot_of(p) is not None]
    sidecars += [n for f in files for n in owed.notes_of(f)]  # where a found picture is from (rushes.footage)
    return paths + files + sidecars + broll_edits(ctx)


def board_files(ctx: Ctx) -> dict[str, Path | None]:
    """The files the approved storyboard shows, from the take's own folder, its found footage
    (``rushes.footage``) or the profile's shared folder; None: not there."""
    from .ingest import library_videos  # noqa: PLC0415

    names = {a["show"]["file"] for a in pins.asks(ctx, "broll") if a["key"] != "only"}
    if not names:
        return {}
    shared = {p.name: p for p in [*library_videos(ctx), *sources.files(ctx.take)]}
    return {n: own if (own := ctx.take / n).is_file() else shared.get(n) or pages.file_of(ctx.take, n) for n in sorted(names)}


def _made(path: Path | str, ctx: Ctx) -> str:
    """Whether an insert's file was generated, for work/broll.json (`rushes.made_facts`)."""
    return G.word(G.safely(lambda: G.look(path, ctx.take)))


def _board_found(ctx: Ctx, wanted: list[dict], making: pins.Making) -> tuple[dict[str, dict], dict[str, str]]:
    """The files of the approved pictures, and why one of them cannot be read. A still will hold for one second: it is
    converted only when its first showing is drawn."""

    def read(name: str, path: Path) -> dict:
        source = {"file": str(path), "made": _made(path, ctx)}
        if name in stills:
            return source | {"duration": 1.0, "still": True, "page": pages.shot_of(path)}
        pr = probe(path)
        if not (stream := video_stream(pr)):
            raise pins.Impossible(f"{name} has no picture")
        return source | {"duration": format_duration(pr, path), "fps": fps_of(stream)}

    out, unread = {}, {}
    stills = {a["show"]["file"] for a in wanted if a["show"].get("still")}
    first = {a["show"]["file"]: a["key"] for a in reversed(wanted)}
    for name, path in board_files(ctx).items():
        if path is not None:
            try:
                out[name] = making(first[name], partial(read, name, path), f"FFmpeg could not read {name}")
            except pins.Impossible as exc:
                unread[name] = str(exc)
    return out, unread


def _prepare_still(path: Path, clip: Path, fps: float, page: bool) -> None:
    size = "1280:-2" if page else "trunc(iw/2)*2:trunc(ih/2)*2"
    r = ff.ffmpeg(
        ["ffmpeg", "-v", "error", "-y", "-nostdin", "-loop", "1", "-framerate", f"{fps_rational(fps)}", "-t", "1", "-i", str(path)]
        + ["-vf", f"scale={size}", "-c:v", "ffv1", "-pix_fmt", "yuv420p", str(clip)]
    )  # fmt: skip
    if r.returncode or not video_stream(probe(clip)):
        raise StageFailed(f"broll: cannot open {path.name}")


def load_spans(ctx) -> list[dict]:  # noqa: ANN001
    """The placed spans of work/broll.json (empty without the file or when nothing was placed)."""
    f = ctx.w("broll.json")
    if not f.exists():
        return []
    return list(read_artifact(f, "broll").get("spans") or [])


def broll_input(ctx) -> list[Path]:  # noqa: ANN001
    """``[work/broll.json]`` for a stage that follows the spans, only when one is placed: B-roll off (or nothing
    placed) leaves that stage's key as it was."""
    try:
        return [ctx.w("broll.json")] if load_spans(ctx) else []
    except Exception:  # noqa: BLE001 - a broken artifact is reported when the stage reads it
        return [ctx.w("broll.json")]


def _write_plan(ctx: Ctx, doc: dict, suggestions: list[dict]) -> None:
    if suggestions:
        doc["suggestions"] = suggestions
        for idea in suggestions:
            action = f"look for footage of {idea['query']!r}" if idea["kind"] == "search" else "consider a crop change"
            log(f"broll: no insert from {idea['out0']:.1f} to {idea['out1']:.1f} s, {action} at {idea['at']:.1f} s")
    write_artifact(ctx.w("broll.json"), "broll", doc)


def _plan(*args, **kwargs) -> B.Plan:
    from ..native.broll import plan  # noqa: PLC0415
    from ..native.exact import pick  # noqa: PLC0415

    return pick("broll_plan", lambda: plan(*args, **kwargs), lambda: B.plan(*args, **kwargs), strict=True)


def _pictures_python(jobs: list, fps: float, out: tuple, band: tuple | None, cfg: dict) -> list:
    results = []
    for shot, entries, sp, count, src, box, how in jobs:
        page = pages.plan(shot, int(sp["f1"]) - int(sp["f0"]), fps, out, band) if shot else None
        focus = None
        if entries:
            content = F.content_box(src, box, how, out)
            focus = F.plan(entries, sp, count, fps, content, band, cfg, src, box, how, out)
        results.append((page, focus))
    return results


def _pictures(jobs: list, fps: float, out: tuple, band: tuple | None, cfg: dict) -> list:
    from ..native.broll_picture import pictures  # noqa: PLC0415
    from ..native.exact import pick  # noqa: PLC0415

    args = jobs, fps, out, band, cfg
    return pick("broll_pictures", lambda: pictures(*args), lambda: _pictures_python(*args), strict=True)


def _empty(ctx: Ctx, reason: str) -> None:
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    suggestions = []
    if ctx.p("broll.enabled", True) and ctx.w("edl.json").exists():
        edl = read_artifact(ctx.w("edl.json"), "edl")
        fps = output_fps(edl)
        words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
        suggestions = _plan(words, [], from_dicts(edl["pieces"], fps), [], float(edl["runtime"]), fps, {}).suggestions
    _write_plan(ctx, {"reason": reason, "spans": [], "dropped": []}, suggestions)
    log(f"broll: {reason}")


def _crop(box: list | None) -> str:
    if not box:
        return ""
    x, y, w, h = box
    return f"crop=w=floor(iw*{w:.4f}/2)*2:h=floor(ih*{h:.4f}/2)*2:x=floor(iw*{x:.4f}):y=floor(ih*{y:.4f}),"


def clip_filter(
    sp: dict, clip_frames: int, fps: float, fit: str, W: int, H: int, colour_tag: str, xfade_s: float
) -> tuple[list, str]:
    """(inputs, filtergraph to ``[v]``) for one span: ``sp["f1"] - sp["f0"]`` frames of the clip conformed to ``fps``
    from frame ``sp["clip_f0"]``; past its end held (``hold``), slowed by ``sp["speed"]`` then held (``slow``) or looped
    with a ``xfade_s`` crossfade (``loop``)."""
    n = int(sp["f1"]) - int(sp["f0"])
    s0 = int(sp.get("clip_f0") or 0)
    src = str(sp["file"])
    plain = sdr.then(src)  # an HDR or 10-bit clip in ordinary colours
    L = max(1, min(int(clip_frames), int(sp.get("clip_f1") or clip_frames)))  # the window's end (a spoken year)
    g: list[str] = []
    if sp.get("overrun") == "loop" and s0 + n > L:
        c = max(1, min(round(xfade_s * fps), L // 3))
        # copy 0 plays [s0, L), every later copy [0, L); each joins the one before with a c-frame crossfade
        lens, need = [L - s0], n
        while sum(lens) - c * (len(lens) - 1) < need:
            lens.append(L)
        inputs = [["-i", src] for _ in lens]
        for k, ln in enumerate(lens):
            a = s0 if k == 0 else 0
            g.append(
                f"[{k}:v]{cfr_filter(fps)},trim=start_pts={a}:end_pts={a + ln},setpts=PTS-STARTPTS,{cfr_filter(fps)}{plain},format=yuv420p[s{k}]"
            )
        cur, at = "s0", lens[0]
        for k in range(1, len(lens)):
            g.append(f"[{cur}][s{k}]xfade=transition=fade:duration={c / fps:.6f}:offset={(at - c) / fps:.6f}[x{k}]")
            cur, at = f"x{k}", at + lens[k] - c
        g.append(f"[{cur}]trim=start_pts=0:end_pts={n},setpts=PTS-STARTPTS,{colour_tag}[in]")
    elif float(sp.get("speed") or 1.0) < 1.0:
        # slowed: the window [s0, L) stretched by 1 / speed, resampled to the output rate, then held
        sp_ = float(sp["speed"])
        inputs = [["-i", src]]
        g.append(
            f"[0:v]{cfr_filter(fps)},trim=start_pts={s0}:end_pts={L},setpts=(PTS-STARTPTS)/{sp_:.6f},{cfr_filter(fps)},"
            f"tpad=stop_mode=clone:stop={n + 2},trim=end_pts={n},setpts=PTS-STARTPTS{plain},{colour_tag}[in]"
        )
    else:
        inputs = [["-i", src]]
        pad = max(0, s0 + n - L) + 2
        g.append(
            f"[0:v]{cfr_filter(fps)},trim=end_pts={L},tpad=stop_mode=clone:stop={pad},"
            f"trim=start_pts={s0}:end_pts={s0 + n},setpts=PTS-STARTPTS{plain},{colour_tag}[in]"
        )
    pic = sp.get("picture") or {}
    how = {"cover": "crop", "blur": "blur"}.get(pic.get("fit") or "", fit)
    chain = fit_chain(how, W, H, pic.get("fill")).replace("[out]", "[fit]")
    if pic.get("fit") and pic.get("box"):
        chain = chain.replace("[in]", "[in]" + _crop(pic["box"]), 1)
    g.append(chain)
    push = pic.get("push")
    focus = (pic.get("focus") or {}).get("moves")
    if focus:  # the focus push: eased moves onto the boxes that matter (rushes.broll_focus), same renderer
        mv = move_filter(F.segments(focus), 0, n)
    else:
        mv = move_filter([Seg(0, n, float(push[0]), float(push[1]))], 0, n) if push else ""  # eased, centred, sub-pixel
    scr = pic.get("screen") or {}
    entry = F.screen_entry(str(scr.get("mode") or "flat"), n, fps, W, H, float(scr.get("max_tilt_deg") or 0.0), "mv", "se")
    if entry:
        g.append(f"[fit]{mv or 'null'}[mv]")
        g.append(entry)
        g.append("[se]format=yuv420p[v]")
    else:
        g.append(f"[fit]{mv + ',' if mv else ''}format=yuv420p[v]")
    return inputs, ";".join(g)


def window_frames(sp: dict, clip_frames: int, fps: float, width: int = MEASURE_W):  # noqa: ANN201
    """The part of the clip span ``sp`` shows (its window, before any hold or loop) as small gray frames (n, h, w),
    and the clip's frame size."""
    import numpy as np  # noqa: PLC0415

    s0 = int(sp.get("clip_f0") or 0)
    L = max(1, min(int(clip_frames), int(sp.get("clip_f1") or clip_frames)))
    n = int(sp["f1"]) - int(sp["f0"])
    e = max(s0 + 1, min(L, s0 + max(1, round(n * float(sp.get("speed") or 1.0)))))
    v = video_stream(probe(str(sp["file"]))) or {}
    sw, sh = int(v.get("width") or 16), int(v.get("height") or 9)
    h = max(2, round(sh * width / max(1, sw) / 2) * 2)
    # Start the window's clock at zero and pass every frame on once: in a clip with sound FFmpeg otherwise repeats the
    # first frame for the whole part before the window, and a moving picture looks still.
    vf = f"{cfr_filter(fps)},trim=start_frame={s0}:end_frame={e},setpts=PTS-STARTPTS,scale={width}:{h}:flags=area,format=gray"
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(sp["file"]), "-vf", vf, "-fps_mode", "passthrough"]
    raw = run([*cmd, "-f", "rawvideo", "-"], capture_output=True).stdout
    k = len(raw) // (width * h)
    return np.frombuffer(raw[: k * width * h], np.uint8).reshape(k, h, width), (sw, sh)


def sample_frames(
    path: str, duration: float, n: int = 6, width: int = B.DETAIL_W, *, border: bool = False, box: list | None = None
):  # noqa: ANN201
    """``n`` gray frames spread evenly over a clip (at ``(k + 0.5) / n`` of it), ``width`` px wide: what ``B.detail``
    measures. For border analysis sample the cropped picture in planar YUV instead."""
    import numpy as np  # noqa: PLC0415

    out = []
    fmt = "yuv444p" if border else "gray"
    vf = f"{_crop(box)}scale={width}:-2:flags=area,format={fmt}"
    for k in range(n):
        t = max(0.0, float(duration)) * (k + 0.5) / n
        raw = run(
            ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(path), "-frames:v", "1", "-vf", vf]
            + ["-f", "rawvideo", "-"],
            capture_output=True,
        ).stdout
        h = len(raw) // width // (3 if border else 1)
        if border and h >= 2:
            out.append(np.frombuffer(raw, np.uint8).reshape(3, h, width))
        elif h >= 2:
            out.append(np.frombuffer(raw[: h * width], np.uint8).reshape(h, width))
    if not out:
        return np.zeros((0, 2, 2), np.uint8)
    h = min(f.shape[-2] for f in out)
    return np.stack([f[..., :h, :] for f in out])


def render_clip(
    sp: dict, clip_frames: int, fps: float, fit: str, size: tuple[int, int], colour, xfade_s: float, dst: Path
) -> None:  # noqa: ANN001
    """Write one span's clip: exactly its frames, lossless FFV1 at the master size and colour."""
    W, H = size
    n = int(sp["f1"]) - int(sp["f0"])
    inputs, graph = clip_filter(
        sp, clip_frames, fps, fit, W, H, colour.setparams() if sdr.filters(sp["file"]) else colour.tag(), xfade_s
    )
    enc = mezzanine_encoder("ffv1", "yuv420p")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part" + dst.suffix)
    gf = dst.with_suffix(".filter")
    gf.write_text(graph, encoding="utf-8")
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin"]
    for i in inputs:
        cmd += i
    cmd += [filter_script_flag(), str(gf), "-map", "[v]", "-an", *enc.cargs, *colour.args()]
    cmd += ["-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-frames:v", str(n), str(tmp)]
    r = ff.ffmpeg(cmd)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"broll: span {sp['id']} clip failed:\n{r.stderr[-1500:]}",
            detail="Check that the extra clip plays all the way through.",
        )
    got = count_frames(tmp)
    if got != n:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"broll: span {sp['id']} clip has {got} frames, the span needs {n}",
            kind="gate_failed",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    put_in_place(tmp, dst)
    gf.unlink(missing_ok=True)


def page_clip(picture: Path, sp: dict, fps: float, size: tuple[int, int], colour, dst: Path) -> None:  # noqa: ANN001
    """The clip of a page (``rushes.pages.frames``), drawn at the video's size from a picture that is larger."""
    n = int(sp["f1"]) - int(sp["f0"])
    enc = mezzanine_encoder("ffv1", "yuv420p")
    tmp, errors = dst.with_name(dst.stem + ".part" + dst.suffix), dst.with_suffix(".log")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}"]
    cmd += ["-r", str(fps_rational(fps)), "-i", "-", "-vf", f"scale=out_color_matrix={colour.matrix}:out_range=tv,{colour.tag()}"]
    cmd += [*enc.cargs, *colour.args(), "-pix_fmt", "yuv420p", "-frames:v", str(n), str(tmp)]
    with open(errors, "wb") as err, subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=err) as proc:  # noqa: S603
        try:
            for frame in pages.frames(picture, sp["picture"], n, size):
                proc.stdin.write(frame)  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except BrokenPipeError:
            pass  # ffmpeg stopped: its own words say why
        except BaseException:
            proc.kill()
            raise
    said = errors.read_text(encoding="utf-8", errors="replace")[-1500:]
    errors.unlink(missing_ok=True)
    if proc.returncode or count_frames(tmp) != n:
        tmp.unlink(missing_ok=True)
        raise StageFailed(f"broll: the page {sp['insert']} could not be drawn:\n{said}", detail="Show the page again.")
    put_in_place(tmp, dst)


def aroll_frame(path: str, t: float, fit: str, size: tuple[int, int]):  # noqa: ANN201
    """The A-roll picture at take time ``t``, fitted like the master (``picture.fit``), as a small RGB frame for
    finding its key region (``T.ANALYSIS_W`` wide); None when it cannot be read."""
    import numpy as np  # noqa: PLC0415

    w = T.ANALYSIS_W
    h = max(2, round(size[1] * w / size[0] / 2) * 2)
    graph = "[0:v]null[in];" + fit_chain(fit, w, h) + ";[out]format=rgb24[v]"
    raw = run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-frames:v", "1"]
        + ["-filter_complex", graph, "-map", "[v]", "-f", "rawvideo", "-"],
        capture_output=True,
        check=False,
    ).stdout
    if len(raw) < w * h * 3:
        return None
    return np.frombuffer(raw[: w * h * 3], np.uint8).reshape(h, w, 3)


def clip_rgb(clip: Path, f0: int, count: int, size: tuple[int, int], colour):  # noqa: ANN001, ANN201
    """Frames ``[f0, f0 + count)`` of a span clip as full-size RGB (``(count, H, W, 3)`` uint8)."""
    import numpy as np  # noqa: PLC0415

    W, H = size
    vf = f"trim=start_frame={f0}:end_frame={f0 + count},scale=in_color_matrix={colour.matrix}:in_range=tv,format=rgb24"
    raw = run(
        ["ffmpeg", "-v", "error", "-nostdin", "-i", str(clip), "-vf", vf, "-f", "rawvideo", "-"], capture_output=True
    ).stdout
    k = len(raw) // (W * H * 3)
    if k != count:
        raise StageFailed(
            f"broll: {clip.name}: read {k} of {count} seam frames",
            kind="internal",
            detail="Check that the extra clip plays all the way through.",
        )
    return np.frombuffer(raw, np.uint8).reshape(count, H, W, 3)


def bake_seams(clip: Path, n: int, fps: float, rate: str, colour, head: Iterable, tail: Iterable) -> None:  # noqa: ANN001
    """Rewrite span clip ``clip`` (``n`` frames) with its matched seams baked in as alpha (lossless FFV1 yuva420p):
    ``head`` replaces its first frames, ``tail`` its last, each a sequence of ``(rgb, alpha)`` uint8 frames."""
    import cv2  # type: ignore[import-not-found]  # noqa: PLC0415

    work = clip.with_name(clip.stem + ".seams")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    inputs = ["-i", str(clip)]
    g, labels = [], []
    to_yuva = f"scale=out_color_matrix={colour.matrix}:out_range=tv,format=yuva420p,setsar=1,setpts=PTS-STARTPTS"
    counts = {"head": 0, "tail": 0}
    for name, frames in (("head", head), ("tail", tail)):
        for k, (rgb, alpha) in enumerate(frames):
            counts[name] += 1
            bgra = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGRA)
            bgra[..., 3] = alpha
            # never cv2.imwrite: on Windows it writes nothing, and says nothing, under a folder such as "José"
            png = cv2.imencode(".png", bgra, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1]
            (work / f"{name}-{k:03d}.png").write_bytes(png.tobytes())
    k_in = 1
    if counts["head"]:
        inputs += ["-framerate", rate, "-start_number", "0", "-i", str(work / "head-%03d.png")]
        g.append(f"[{k_in}:v]{to_yuva}[h]")
        labels.append("[h]")
        k_in += 1
    g.append(
        f"[0:v]{cfr_filter(fps)},trim=start_frame={counts['head']}:end_frame={n - counts['tail']},format=yuva420p,setsar=1,"
        "setpts=PTS-STARTPTS[m]"
    )
    labels.append("[m]")
    if counts["tail"]:
        inputs += ["-framerate", rate, "-start_number", "0", "-i", str(work / "tail-%03d.png")]
        g.append(f"[{k_in}:v]{to_yuva}[t]")
        labels.append("[t]")
    g.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0,{cfr_filter(fps)}[v]")
    enc = mezzanine_encoder("ffv1", "yuva420p")
    tmp = clip.with_name(clip.stem + ".part" + clip.suffix)
    cmd = ["ffmpeg", "-v", "error", "-y", "-nostdin", *inputs, "-filter_complex", ";".join(g), "-map", "[v]", "-an"]
    cmd += [*enc.cargs, *colour.args(), "-pix_fmt", "yuva420p", "-fps_mode", "passthrough", "-frames:v", str(n), str(tmp)]
    r = ff.ffmpeg(cmd)
    shutil.rmtree(work, ignore_errors=True)
    if r.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"broll: {clip.name} seams failed:\n{r.stderr[-1500:]}", detail="Check that the extra clip plays all the way through."
        )
    got = count_frames(tmp)
    if got != n:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"broll: {clip.name} with seams has {got} frames, the span needs {n}",
            kind="gate_failed",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    put_in_place(tmp, clip)


def _focus_box(entries: list[dict], clip_s: float, src, crop, how: str, size, state) -> tuple | None:  # noqa: ANN001
    """The focus box (``rushes.broll_focus`` track entries: clip pixels, each held until the next) that shows at clip
    second ``clip_s``, as it lands in the output frame: fitted (``F.to_frame``), then moved by ``state`` (``(scale,
    cx, cy)``, the clip's push or focus move on that frame) and clipped to the frame. None without one (or for a
    whole-picture entry, ``w`` or ``h`` 0)."""
    rows = [e for e in entries if float(e["t"]) <= clip_s + 1e-6]
    if not rows or min(rows[-1]["box"][2:4]) <= 0:
        return None
    x, y, w, h = zoom_box(F.to_frame(rows[-1]["box"], src, crop, how, size), *state)
    x0, y0, x1, y1 = max(0.0, x), max(0.0, y), min(1.0, x + w), min(1.0, y + h)
    return (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None


def _region(frame, box):  # noqa: ANN001, ANN202
    """The key region of an output-sized frame: its focus box when it has one, else the salient region."""
    return T.focus_region(frame, box) if box else T.salient_region(frame)


def effect_frames(dst: Path, n: int, side: str, style: str, count: int, size: tuple[int, int], colour) -> Iterator:  # noqa: ANN001
    """Read in small batches so long house effects need only a few full-resolution frames in memory."""
    first = 0 if side == "in" else n - count
    for start in range(0, count, 8):
        batch = clip_rgb(dst, first + start, min(8, count - start), size, colour)
        for j, frame in enumerate(batch, start):
            u = j / count if side == "in" else 1 - (j + 1) / count
            yield T.house_layer(frame, u, style)


def matched_seams(
    ctx: Ctx,
    sp: dict,
    dst: Path,
    fps: float,
    size: tuple[int, int],
    fit: str,
    colour,
    ing: dict,
    pieces,
    src: tuple[int, int],
    cap: int,
    entries: list[dict],
    clip_frames: int,
    styles: dict[str, str],
    layers: dict[str, Iterable],
) -> dict:  # noqa: ANN001
    """``transitions.style = "material"``: prepare a matched seam into span ``sp``'s clip on each side that fades to the
    A-roll and whose frames match (``transitions.min_match``). Returns ``{"in": seam, "out": seam}`` for the sides
    that got one (``frames`` long, with its score and regions); a side without a match cuts. ``cap``: the
    most frames a seam may take (a data visual keeps its read time). ``entries``: the insert's focus track
    (``rushes.broll_focus.track``: its profile ``focus`` box, else its ``.focus.json``); the A-roll's comes from the
    main rush's ``.focus.json``. A span with a 3D screen entry (``broll.screen``) keeps that entry on its way in."""
    from ..timeline import to_take  # noqa: PLC0415

    n = int(sp["f1"]) - int(sp["f0"])
    m = min(T.seam_frames(int(ctx.p("transitions.match_frames", 12) or 12), n), int(cap))
    if m < T.MIN_FRAMES:
        return {}
    min_match = float(ctx.p("transitions.min_match", 0.45))
    main = str(ing["main"])
    pic = sp.get("picture") or {}
    how = {"cover": "crop", "blur": "blur"}.get(pic.get("fit") or "", fit)
    crop = pic.get("box") if pic.get("fit") else None
    moves = (pic.get("focus") or {}).get("moves")
    push = pic.get("push")
    segs = F.segments(moves) if moves else ([Seg(0, n, float(push[0]), float(push[1]))] if push else [])
    sc, cx, cy = sample(segs, n)  # the clip's own move on every frame (the whole picture without one)
    try:
        a_entries = F.track(None, main)[0]
    except ValueError as e:
        log(f"broll: the main rush's focus track is not used: {e}")
        a_entries = []
    mv = video_stream(probe(main)) or {}
    a_src = (int(mv.get("width") or size[0]), int(mv.get("height") or size[1]))
    sides = {}
    for side in ("in", "out"):
        if styles[side] != "material" or sp.get(f"join_{side}") or (side == "in" and pic.get("screen")):
            continue
        t_out = float(sp["out0"]) - 1 / fps if side == "in" else float(sp["out1"])
        t_take = to_take(pieces, max(0.0, t_out))
        a = aroll_frame(main, t_take, fit, size) if t_take is not None else None
        if a is None:
            continue
        first = 0 if side == "in" else n - m
        bs = clip_rgb(dst, first, m, size, colour)
        k = 0 if side == "in" else n - 1  # the insert's frame at rest next to the seam
        clip_s = F.clip_frame_at(sp, k, clip_frames) / fps
        rb = _region(bs[0] if side == "in" else bs[-1], _focus_box(entries, clip_s, src, crop, how, size, (sc[k], cx[k], cy[k])))
        ra = _region(a, _focus_box(a_entries, float(t_take), a_src, None, fit, size, (1.0, 0.5, 0.5)))
        seam = T.choose(ra, rb, min_match)
        if seam is None:
            log(f"broll: {sp['id']} seam {side}: no match above transitions.min_match {min_match:g}; hard cut")
            continue
        frames = []
        for j in range(m):
            u = j / m if side == "in" else 1.0 - (j + 1) / m
            frames.append(T.layer(bs[j], u, seam))
        layers[side] = frames
        sides[side] = seam.as_dict() | {"frames": m}
        log(f"broll: {sp['id']} seam {side}: matched ({seam.a.source} -> {seam.b.source}, score {seam.score:.2f}, {m} frames)")
    return sides


@stage(
    "broll",
    edits=("broll",),
    version=6,
    reads=["broll", "transitions", "render.width", "render.height", "picture.fit", *VL.READS, *BAND_KEYS],
    inputs=_inputs,
    outputs=["work/broll.json"],
    tool="ffmpeg",
    needs=["work/ingest.json", "work/edl.json", "work/words.json", "work/sentences.json"],
    writes=["work/followed/broll.json", "work/broll/**", "work/overlays/broll.json", "work/edits_broll.json"],
)
def broll(ctx: Ctx) -> None:
    """B-roll inserts: spans where their phrases are spoken, a fitted clip per span, laid over the A-roll picture."""
    asked = pins.asks(ctx, "broll")
    wanted = [a for a in asked if a["key"] != "only"]
    wrong: dict[str, str] = {}
    broken: set[str] = set()
    pins.record(ctx, "broll", asked, wrong, _broll(ctx, wanted, bool(asked), wrong, broken), broken=broken)


def _broll(ctx: Ctx, wanted: list[dict], board: bool, wrong: dict[str, str], broken: set[str]) -> set[str]:
    """The spans of the approved storyboard (``wanted``, when there is a ``board``) or of the profile's phrases, drawn and
    registered. Returns the asks that are shown; ``wrong`` gets why one cannot be, ``broken`` those a file or a tool is the
    reason for."""
    if not board and not ctx.p("broll.enabled", True):
        _empty(ctx, "broll.enabled = false")
        return set()
    inserts = ctx.p("broll.inserts") or {}
    if board and not wanted:
        _empty(ctx, "the approved storyboard shows no extra picture")
        return set()
    if not board and not inserts:
        _empty(ctx, "no inserts in broll.inserts")
        return set()
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl, ing)
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    making = pins.Making(ctx)
    unread: dict[str, str] = {}
    if board:
        found, unread = _board_found(ctx, wanted, making)
        mine = lambda s: B.insert_for(
            ctx.p("broll.inserts") if ctx.p("broll.enabled", True) else {}, s["file"], s.get("word", ""), s.get("insert", "")
        )  # noqa: E731
        shown = {a["show"]["file"]: a["show"] for a in reversed(wanted)}  # of one file its first showing
        # what the profile says about its own clip stays; where, how long and which part is the storyboard's
        inserts = {n: {"kind": "footage", **(mine(shown[n]) or {}), "min_read_s": 0.0, "repeat": True} for n in found}
    else:
        found = insert_files(ctx, ing)
    usable = {k: (B.generated_insert(v) if found[k].get("generated") else v) for k, v in inserts.items() if k in found}
    for k in sorted(set(inserts) - set(usable)):
        log(f"broll: insert {k!r} has no file in the take (ingest found none); left out")
    if not usable and not board:
        _empty(ctx, "no insert has a file in the take (see ingest.json warnings)")
        return set()
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    sents = read_artifact(ctx.w("sentences.json"), "sentences") if ctx.w("sentences.json").exists() else []
    vetoes = (read_artifact(ctx.w("edits_broll.json"), "edits_broll") if ctx.w("edits_broll.json").exists() else {}).get("broll")
    clip_frames = {k: round(float(found[k]["duration"]) * fps) for k in usable}
    cfg = {
        k: ctx.p(f"broll.{k}") for k in ("max_per_min", "min_gap_s", "lead_s", "merge_gap_s", "join_guard_s", "min_on_screen_s")
    }
    pieces = from_dicts(edl["pieces"], fps)
    xfade = float(ctx.p("broll.transition_s", 0.2) or 0.0)  # an overrun loop's crossfade inside the clip
    x_in, x_out = J.join_s(ctx.p, "broll_in"), J.join_s(ctx.p, "broll_out")  # the joins to the A-roll (rushes#394)
    # what each insert's picture holds to read: a dense chart or map is a data visual whatever its declared kind
    dense = {k: B.detail(sample_frames(found[k]["file"], float(found[k]["duration"]))) for k in usable if not board}
    reads = {k: B.read_time(d) for k, d in dense.items()}
    for k in sorted(dense):
        log(
            f"broll: insert {k!r} picture detail {dense[k]:.3f}"
            + (f": a data visual, read time {reads[k]:g} s" if reads[k] else "")
        )
    own_look: dict[str, dict] = {}  # span -> what the profile says about this picture of the storyboard
    if board:
        p = B.Plan()
        clock = follow.Clock(edl["pieces"], words, fps)
        p.spans, cannot, _ = follow.pictures(
            wanted, clock, clip_frames, vetoes or [], clock.gaps(),
            layout=B.INSERT_DEFAULTS["layout"], floor_s=float(cfg["min_on_screen_s"] or B.DEFAULTS["min_on_screen_s"]),
            settings=mine,
        )  # fmt: skip
        asked = {a["key"]: a["show"] for a in wanted}
        away = {a["key"] for a in wanted} - {sp["ask"] for sp in p.spans}
        wrong |= {k: unread[show["file"]] for k, show in asked.items() if show["file"] in unread and k in cannot.keys() | away}
        wrong |= {k: why for k, why in cannot.items() if k not in wrong}
        broken |= {k for k in wrong if asked[k]["file"] in unread or asked[k]["file"] not in found}
        if broken:  # nothing is drawn until the file is back
            p.spans = []
        for sp in p.spans:  # two pictures of one file can come from two inserts
            own_look[sp["id"]] = mine(asked[sp["ask"]]) or {}
        p.considered = [
            B._record(f"B-roll {x['insert']} at {x['out0']:.2f} s", {"insert": x["insert"]}, x["reason"], x["id"], x)
            for x in p.spans
        ]
    p = (
        p
        if board
        else _plan(
            words,
            sents,
            pieces,
            edl.get("chapters") or [],
            float(edl["runtime"]),
            fps,
            usable,
            cfg,
            [v for v in vetoes or [] if "ask" not in v],
            clip_frames,
            reads,
            x_in,
            details=dense,
            clip_ids={k: str(Path(found[k]["file"]).resolve()) for k in usable},  # two inserts of one file are one clip
            voice_lead=VL.overlay_lead(ctx.p, fps),
            xfade_out=x_out,
            split=VL.split(ctx.p),
            late=VL.late_voice(ctx.w("voice.wav")) if VL.split(ctx.p) else VL.written,
            straight=set(ctx.p("cut.straight_joins") or ()),
        )
    )
    for k, c in enumerate(p.considered):  # agent mind: one considering + decided pair per span (placed or not)
        ctx.events.considering(c["subject"], c["candidates"], c["criteria"], c["scores"])
        ctx.events.decided(
            c["subject"],
            c["reason"],
            chosen=c["chosen"],
            decision_id=c["decision_id"],
            rejected=c["rejected"],
            confidence=c["confidence"],
        )
        ctx.events.progress(piece=k, pieces=len(p.considered))
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    fit = str(ctx.p("picture.fit") or "pad")
    colour = output_colour(video_stream(probe(ing["main"])))
    out_dir = ctx.w(DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    style = str(ctx.p("transitions.style", "dissolve") or "dissolve")
    house = {side: (ctx.p(f"transitions.broll_{side}") or {}).get("style", style) for side in ("in", "out")}
    look = {
        "fit": str(ctx.p("broll.fit", "auto") or "auto"),
        "push_in": float(ctx.p("broll.push_in", B.PUSH_IN)),
        "static_motion": float(ctx.p("broll.static_motion", B.STATIC_MOTION)),
    }
    focus_cfg = {k: ctx.p(f"broll.{k}") for k in ("focus_fill", "focus_max_scale", "focus_speed")}
    band = reserved(ctx, "broll")
    band_box = band.box if band is not None else None
    looks = {sp["id"]: own_look.get(sp["id"], usable[sp["insert"]]) for sp in p.spans}
    # insert -> where the picture moves in; with a storyboard span -> that
    tracks = {}
    for t, k, focus in (
        [(sp["id"], sp["insert"], looks[sp["id"]].get("focus")) for sp in p.spans]
        if board
        else [(k, k, usable[k].get("focus")) for k in sorted(usable)]
    ):
        try:
            tracks[t] = F.track(focus, found[k]["file"])
        except ValueError as e:
            raise StageFailed(
                f"broll insert {k!r}: {e}",
                fix="fix the focus box (broll.inserts.<name>.focus) or the clip's .focus.json",
                detail="Check the area selected to stay in view in the extra clip.",
            ) from None
        if tracks[t][1]:
            log(f"broll: insert {k!r} focus track from {tracks[t][1]} ({len(tracks[t][0])} box(es))")
    screen_default = str(ctx.p("broll.screen", "flat") or "flat")
    max_tilt = float(ctx.p("broll.screen_max_tilt_deg", F.MAX_TILT_DEG))
    fills: dict[tuple, dict] = {}
    placed = {sp["insert"] for sp in p.spans}  # a file the person put in may be a generated one too
    made = {k: v.get("made") or _made(v["file"], ctx) for k, v in found.items() if k in placed and not v.get("generated")}

    def available(sp: dict) -> None:
        if board:
            if not Path(found[sp["insert"]]["file"]).is_file():
                raise pins.Impossible(f"{sp['insert']} is missing")
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                raise pins.Impossible(f"FFmpeg is unavailable for {sp['insert']}")

    def measure(n: int, sp: dict) -> tuple:
        item = found[sp["insert"]]
        if board:
            available(sp)
            if item.get("still"):
                clip = out_dir / f"still-{n:02d}.mkv"
                _prepare_still(Path(item["file"]), clip, fps, bool(item["page"]))
                item |= {"file": str(clip), "still": False}
            if sp["insert"] not in dense:
                dense[sp["insert"]] = B.detail(sample_frames(item["file"], float(item["duration"])))
                reads[sp["insert"]] = B.read_time(dense[sp["insert"]])
        sp["file"] = item["file"]
        if found[sp["insert"]].get("generated"):  # provenance: this span shows generated media (rushes#259)
            sp["generated"] = found[sp["insert"]]["generated"]
        else:
            sp["made"] = made[sp["insert"]]
        frames, src_size = window_frames(sp, clip_frames[sp["insert"]], fps)
        dur = (int(sp["f1"]) - int(sp["f0"])) / fps
        sp["picture"] = B.picture_plan(B.bar_shares(frames), B.motion(frames, fps), dur, src_size, (W, H), look)
        pic = sp["picture"]
        own = float(found[sp["insert"]].get("fps") or 0.0)
        if not pic["still"] and not even_rates(own, fps):  # qa says it plainly
            sp["uneven_fps"] = round(own, 3)
        box = pic["box"]
        shot = found[sp["insert"]].get("page")
        if shot:  # a page moves to the part somebody chose (rushes.pages)
            # Keep invalid selections in the approved picture's error and retry path.
            rows = F.usable_rows(band_box)
            if (rows[1] - rows[0]) * H < 1:
                raise pages.PageError("The captions leave no room for the page.", "")
            pages.crop_box(shot["area"], shot["width"], shot["height"])
            pic |= {"fit": None, "box": None, "push": None}
            box = None
        sw, sh = src_size
        if box:
            sw, sh = int(sw * box[2] / 2) * 2, int(sh * box[3] / 2) * 2
        ratio = (sw * H) / (sh * W)
        # a draft rounds its size to even pixels: that difference (under FILL_TOLERANCE) is no gap to fill
        if not shot and abs(ratio - 1) > FILL_TOLERANCE and look["fit"] != "contain":
            if not pic["fit"]:
                pic["fit"] = "cover" if look["fit"] == "cover" or (look["fit"] == "auto" and fit == "crop") else "blur"
            if pic["fit"] == "blur":
                axis = "x" if ratio < 1 else "y"
                key = (sp["insert"], tuple(box or ()), axis)  # spans of one insert can crop and fit differently
                if key not in fills:
                    samples = sample_frames(
                        sp["file"], float(found[sp["insert"]]["duration"]), width=MEASURE_W, border=True, box=box
                    )
                    fills[key] = B.side_fill(samples, axis, cropped=bool(box))
                    fills[key]["share"] = round((1 - min(ratio, 1 / ratio)) / 2, 4)
                pic["fill"] = fills[key]
        entries, _ = tracks[sp["id"] if board else sp["insert"]]
        how = {"cover": "crop", "blur": "blur"}.get(pic.get("fit") or "", fit)
        return shot, entries, sp, clip_frames[sp["insert"]], src_size, box, how

    def draw(n: int, sp: dict, job: tuple | None, planned: tuple) -> None:
        if job is None:
            job = measure(n, sp)
        else:
            available(sp)
        shot, entries, _, _, src_size, _, _ = job
        pic = sp["picture"]
        page, foc = planned
        if page:
            pic |= page
        if foc is not None:
            source = tracks[sp["id"] if board else sp["insert"]][1]
            pic["focus"] = foc | {"source": source}
            if foc["moves"]:
                pic["push"] = None
            for row in foc["left_out"]:
                log(f"broll: {sp['id']} focus box at clip {row['t']} s left out: {row['reason']}")
        mode = str(looks[sp["id"]].get("screen") or screen_default)
        if mode != "flat" and not shot:
            pic["screen"] = {
                "mode": mode,
                "max_tilt_deg": max_tilt,
                "frames": F.entry_frames(mode, fps, int(sp["f1"]) - int(sp["f0"])),
            }
        dst = out_dir / f"span-{n:04d}.mkv"
        if shot:
            page_clip(ctx.take / pages.FOLDER / sp["insert"], sp, fps, (W, H), colour, dst)
        else:
            render_clip(sp, clip_frames[sp["insert"]], fps, fit, (W, H), colour, xfade, dst)
        dur = (int(sp["f1"]) - int(sp["f0"])) / fps
        own, styles = sp.get("transition_s"), follow.styles(sp, house)
        want_in, want_out = (x_in, x_out) if own is None else (float(own), float(own))
        if sp.get("joins") and own is None:  # approved: it has a length whatever the profile joins with
            want_in, want_out = want_in or JOIN_S, want_out or JOIN_S
        fade_in = 0.0 if styles["in"] in ("none", "cut") else min(want_in, dur / 3)
        fade_out = 0.0 if styles["out"] in ("none", "cut") else min(want_out, dur / 3)
        fade = max(fade_in, fade_out)
        fin = 0.0 if sp.get("join_in") else fade_in  # a butt join with another span cuts shot to shot: no fade to A-roll
        fout = 0.0 if sp.get("join_out") else fade_out
        ease = sp.get("ease") or "linear"
        seams = {}
        layers: dict[str, Iterable] = {}
        n_frames = int(sp["f1"]) - int(sp["f0"])
        for side, seconds in (("in", fin), ("out", fout)):
            count = round(seconds * fps)
            if styles[side] in J.BROLL_EFFECTS and count:
                layers[side] = effect_frames(dst, n_frames, side, styles[side], count, (W, H), colour)
        if "material" in styles.values():
            cap = int(sp["f1"]) - int(sp["f0"])
            if sp.get("read_s"):  # a seam may run longer than the fade only by the slack over the read time
                plain = opaque_s({**sp, "fade": fade, "fade_in": fin, "fade_out": fout}, fps)
                cap = round(fade * fps) + max(0, int((plain - float(sp["read_s"])) * fps / 2))
            seams = matched_seams(
                ctx,
                sp,
                dst,
                fps,
                (W, H),
                fit,
                colour,
                ing,
                pieces,
                src_size,
                cap,
                entries,
                clip_frames[sp["insert"]],
                styles,
                layers,
            )
            if styles["in"] == "material" and "in" not in seams and not pic.get("screen"):
                fin = 0.0
            if styles["out"] == "material" and "out" not in seams:
                fout = 0.0
            fade = max(fin, fout)
        if layers:
            bake_seams(dst, n_frames, fps, str(fps_rational(fps)), colour, layers.get("in", []), layers.get("out", []))
        # a matched side carries its own alpha in the clip: no overlay fade there, but its frames still count as a
        # transition (not opaque) for read time, moves, bokeh and captions
        ofin = 0.0 if "in" in layers else fin
        ofout = 0.0 if "out" in layers else fout
        fin = seams["in"]["frames"] / fps if "in" in seams else fin
        fout = seams["out"]["frames"] / fps if "out" in seams else fout
        oid = f"broll-{n:04d}"
        overlays.register(
            ctx, oid, "broll", sp["out0"], sp["out1"], (0.0, 0.0, 1.0, 1.0), dst, Z, layer="base", fade=(ofin, ofout), ease=ease
        )
        sp |= {
            "clip": str(dst),
            "overlay": oid,
            "fade": round(max(fade, fin, fout), 6),
            "fade_in": round(fin, 6),
            "fade_out": round(fout, 6),
        }
        if sp.get("joins"):
            sp["joins"] = {
                "in": "cut" if sp.get("join_in") or not fin else styles["in"],
                "out": "cut" if sp.get("join_out") or not fout else styles["out"],
            }
        if seams:
            sp["seams"] = seams
        if sp.get("read_s"):
            sp["opaque_s"] = opaque_s(sp, fps)
        end = min(clip_frames[sp["insert"]], int(sp.get("clip_f1") or clip_frames[sp["insert"]]))
        shown = round((end - int(sp["clip_f0"])) / float(sp.get("speed") or 1.0))
        sp["overrun_frames"] = max(0, int(sp["f1"]) - int(sp["f0"]) - shown)
        log(
            f"broll: {sp['id']} {sp['insert']} {sp['out0']:.2f}-{sp['out1']:.2f} s ({sp['layout']}, clip from frame "
            f"{sp['clip_f0']}{', ' + sp['overrun'] + ' ' + str(sp['overrun_frames']) + ' frames' if sp['overrun_frames'] else ''}): {sp['reason']}"
        )

    # Keep only measurements between phases. A failure still leaves the already possible prefix,
    # and preparation and drawing still share a single retry for each approved item.
    batch = any(found[sp["insert"]].get("page") or tracks[sp["id"] if board else sp["insert"]][0] for sp in p.spans)
    jobs: list[tuple | None] = []
    if batch:
        for n, sp in enumerate(p.spans):
            try:
                jobs.append(
                    making(
                        sp.get("ask"), partial(measure, n, sp), f"FFmpeg could not make a clip from {sp['insert']}", sp["out0"]
                    )
                )
            except pins.Impossible as exc:
                wrong[sp["ask"]] = str(exc)
                broken.add(sp["ask"])
                break
        plans = _pictures(jobs, fps, (W, H), band_box, focus_cfg) if jobs else []
    else:
        jobs = [None] * len(p.spans)
        plans = [(None, None)] * len(jobs)
    for n, (job, planned) in enumerate(zip(jobs, plans, strict=True)):
        sp = p.spans[n]
        try:
            making(
                sp.get("ask"), partial(draw, n, sp, job, planned), f"FFmpeg could not make a clip from {sp['insert']}", sp["out0"]
            )
        except pins.Impossible as exc:
            wrong[sp["ask"]] = str(exc)
            broken.add(sp["ask"])
            break
    p.spans = [s for s in p.spans if s.get("clip")]
    doc = {
        "reason": None if p.spans else "no phrase of any insert placed a span",
        "fps": fps,
        "transition_s": xfade,
        "min_on_screen_s": float(cfg["min_on_screen_s"] if cfg["min_on_screen_s"] is not None else B.DEFAULTS["min_on_screen_s"]),
        "focus_min_phone_px": float(ctx.p("broll.focus_min_phone_px", F.FOCUS_MIN_PHONE_PX)),
        "inserts": {
            k: B.insert_cfg(v, reads[k])
            | {"file": found[k]["file"], "frames": clip_frames[k], "detail": dense[k]}
            | ({"generated": found[k]["generated"]} if found[k].get("generated") else {})
            for k, v in usable.items()
            if k in dense
        },
        "spans": p.spans,
        "dropped": p.dropped,
    }
    files = board_files(ctx) if board else {k: Path(v["file"]) for k, v in found.items() if not v.get("generated")}
    shown = {s["insert"]: files.get(s["insert"]) for s in p.spans}
    # where the pictures of others are from, also the ones inside a reel: the credit and the final check read it
    doc |= owed.noted(shown, frozenset({ctx.outdir.resolve()}))
    _write_plan(ctx, doc, p.suggestions)
    log(f"broll: {len(p.spans)} span(s), {len(p.dropped)} candidate(s) dropped")
    for w in p.warnings:
        log(f"broll: WARNING: {w}")
    return {span["ask"] for span in p.spans if span.get("ask")}


def opaque_s(sp: dict, fps: float) -> float:
    """Seconds span ``sp`` is fully visible as rendered (``B.opaque_frames``, its own fade in and out)."""
    one = {**sp, "fade": float(sp.get("fade_in", sp.get("fade") or 0.0))}
    a = B.opaque_frames(one, fps)
    two = {**sp, "fade": float(sp.get("fade_out", sp.get("fade") or 0.0))}
    b = B.opaque_frames(two, fps)
    if not a or not b:
        return 0.0
    return round(max(0, min(a[1], b[1]) - max(a[0], b[0])) / fps, 3)


def broll_gates(doc: dict) -> tuple[dict, dict]:
    """qa's gates on work/broll.json: ``broll_no_flash``, no A-roll run under `FLASH_S` between two B-roll spans (nor a
    butt join that fades to the A-roll), which flashes the speaker between two shots; ``broll_readable``, every data
    visual fully visible (fades not counted) for at least its read time; ``broll_min_on_screen``, every span on screen
    for at least its floor (``broll.min_on_screen_s``, or the span's own recorded floor; a montage shot, which cuts
    straight to the next picture, has none), with every insert's duration
    in ``info.broll_insert_durations``. A broll.json written before the floor existed is not judged on it.
    ``broll_focus_legible``: every focus box a span settles on is at least ``broll.focus_min_phone_px`` wide on a
    390 px phone (``rushes.broll_focus``; ``info.broll_focus``, ``info.broll_focus_small``). ``broll_seams``: every
    matched seam (``transitions.style = "material"``) within ``T.MIN_FRAMES``..``T.MAX_FRAMES`` frames, leaving its
    span an opaque middle."""
    spans = doc.get("spans") or []
    fps = float(doc.get("fps") or 30.0)
    gates: dict = {}
    info: dict = {}
    if spans and doc.get("min_on_screen_s") is not None:
        base = float(doc["min_on_screen_s"])
        rows = []
        for s in spans:
            floor = 0.0 if base <= 0 or s.get("montage") else float(s.get("min_on_screen_s") or base)
            secs = round((int(s["f1"]) - int(s["f0"])) / fps, 3)
            rows.append({"id": s.get("id"), "insert": s.get("insert"), "seconds": secs, "min_on_screen_s": round(floor, 3)})
        info["broll_insert_durations"] = rows
        short = [r for r in rows if r["seconds"] < r["min_on_screen_s"] - 1.5 / fps]
        gates["broll_min_on_screen"] = not short
        if short:
            info["broll_too_short"] = short
    short = [
        {"id": s.get("id"), "read_s": s["read_s"], "opaque_s": opaque_s(s, fps)}
        for s in spans
        if s.get("read_s") and opaque_s(s, fps) < float(s["read_s"]) - 1.5 / fps
    ]
    if any(s.get("read_s") for s in spans):
        gates["broll_readable"] = not short
        if short:
            info["broll_unreadable"] = short
    if any(((s.get("picture") or {}).get("focus") or {}).get("settled") for s in spans):
        min_px = float(doc.get("focus_min_phone_px", F.FOCUS_MIN_PHONE_PX))
        small = F.illegible(spans, min_px)
        gates["broll_focus_legible"] = not small
        info["broll_focus"] = [
            {"id": s.get("id"), "insert": s.get("insert"), "settled": s["picture"]["focus"]["settled"]}
            for s in spans
            if ((s.get("picture") or {}).get("focus") or {}).get("settled")
        ]
        if small:
            info["broll_focus_small"] = small
    seams = [(s, side, v) for s in spans for side, v in sorted((s.get("seams") or {}).items())]
    if seams:  # matched seams (transitions.style = "material"): within their frame range, an opaque middle left
        bad = []
        for s, side, v in seams:
            frames = int(v.get("frames") or 0)
            both = sum(int(x.get("frames") or 0) for x in (s.get("seams") or {}).values())
            if not T.MIN_FRAMES <= frames <= T.MAX_FRAMES or both >= int(s["f1"]) - int(s["f0"]):
                bad.append({"id": s.get("id"), "side": side, "frames": frames, "span_frames": int(s["f1"]) - int(s["f0"])})
        gates["broll_seams"] = not bad
        info["broll_seams"] = len(seams)
        if bad:
            info["broll_bad_seams"] = bad
    if len(spans) >= 2:
        bad = B.flashes(spans, fps)
        gates["broll_no_flash"] = not bad
        if bad:
            info["broll_flashes"] = bad
    return gates, info


def seam_range(span: dict, side: str) -> range:
    """Half-open range of edit frames occupied by a matched seam."""
    count = int(span["seams"][side].get("frames") or 0)
    start = int(span["f0"]) if side == "in" else int(span["f1"]) - count
    return range(start, start + count)


def seam_speech_check(spans: list[dict], words: list, fps: float, tol: float = 1e-3) -> tuple[bool | None, dict]:
    """``broll_seams_clear_of_words``: no matched seam (``transitions.style = "material"``) starts its way in (the
    span's first frame) or finishes its way out (its end) inside a spoken word (``words``: ``(start, end, text)`` in
    edit time). The seam is picture only and moves under continuing speech: with a word every half second, only its edges
    can keep clear of them. The audio cut is never moved. ``(None, {})`` without matched seams."""
    edges = [(s, side) for s in spans for side in sorted(s.get("seams") or {})]
    if not edges:
        return None, {}
    hits = []
    for s, side in edges:
        t = int(s["f0"] if side == "in" else s["f1"]) / float(fps)
        w = next((w for w in words if float(w[0]) + tol < t < float(w[1]) - tol), None)
        if w is not None:
            hits.append({"id": s.get("id"), "side": side, "t": round(t, 3), "word": str(w[2]) if len(w) > 2 else ""})
    return not hits, {"seams": len(edges), "in_word": hits}
