"""moves: camera moves on the base picture (DESIGN 10.10b) and jump-cut cover (PF1), planned after the cut.

Reads the EDL, the transcript, the analyze face track of the main rush, the picture plan (fit) and the source size;
plans slow push-ins, punch-ins at jump cuts and Ken Burns on screen pieces (``rushes.picture.moves``), only where
what is said (``work/salience.json``) and how (pause, loudness, pitch: ``rushes.picture.prosody``) call for one, plus
the flow on the other face pieces (``moves.flow``, ``moves.idle_s``: slow eased push-ins, drifts, pull-outs), under
``moves.style`` (``subtle`` / ``energetic`` / ``off``), ``moves.max_per_min``, ``moves.min_gap_s``,
``moves.min_salience``, ``moves.max_upscale`` and ``moves.over_headroom``; writes ``work/moves.json`` (``rushes.moves/1``). The render stage applies the moves to the
base layer only, before the overlays (``rushes.render.camera``); camoverlay, graphics and captions never zoom.

Every move is an R2 decision (``move:<hash>``) with a reason, listed in the review pack, and reported as a
``considering`` / ``decided`` event pair (the agent mind). qa runs ``moves_gates`` (jitter, softness, jump-cut
framing, the scale step per cut) and ``notices`` (effective upscale, planning warnings) on the artifact.

Invariants:
- Classify and frame screen pieces in one pass. Test: tests/test_scan_one_pass.py::test_auto_classification_and_framing_share_a_pass
- Reuse scan frames and OCR by source time across edits. Test: tests/test_scan_one_pass.py::test_moves_reuses_scan_samples_after_a_recut
- Turning moves off leaves both moves and cuts empty and emits no decisions. Test: tests/test_moves_stage.py::test_off_writes_no_moves_and_no_decisions
- Include the voice track in stage inputs whenever it exists. Test: tests/test_moves_stage.py::test_the_voice_track_is_a_moves_input_so_a_new_track_re_plans
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from bisect import bisect_left
from collections.abc import Callable, Iterator
from math import ceil
from pathlib import Path

import numpy as np
from PIL import Image

from .. import join_style as J
from ..artifacts import read_artifact, schema_id, write_artifact
from ..decision_id import assign_ids, ms, rev_of
from ..picture import moves as M
from ..pipeline import Ctx, stage
from ..render.camera import clamp_centre
from ..render.moves_io import load_segments, moves_input  # noqa: F401 (re-exported)
from ..screen import (
    MIN_FILL,
    content_fill,
    cut_text,
    main_role,
    median_chrome_bounds,
    ocr_boxes,
    score_salient_region,
    screen_evidence,
    select_readable_region,
    smooth_reframes,
    snap_view,
)
from ..screen_samples import PROXY_FILTER, SCREEN_SAMPLE_W, clock, decode_frames, seek_time
from ..storyboard import follow, pins
from ..timeline import output_fps, video_offset_s
from ..util import fhash, jload, jsonable, log, run

HEADROOM_SIZE = "moves.headroom_size"  # set by the draft tier only: the master's frame, so the draft plans its moves
LEGIBLE_PX = 18.0  # on-screen text lines shorter than this (output pixels) keep Ken Burns inside the headroom
INPUTS = ["ingest", "edl", "analysis", "words", "sentences", "flags", "picture", "scan", "salience"]
SCREEN_SAMPLES = 18
SCREEN_CHROME_SAMPLES = 7
SCREEN_REFLOW_S = 4.0
SCREEN_TRANSITION_S = 0.8
SCREEN_TEXT_SHARE = 0.012
HIGH_DPI = (3840, 2160)  # a screen source at least this large may upscale a little past the zoom cap (screen.max_upscale)
MAX_SCREEN_ZOOM = 4.0  # the largest screen zoom at all (screen.max_zoom's own limit)


def _read(ctx: Ctx, name: str):  # noqa: ANN202
    f = ctx.w(f"{name}.json")
    return read_artifact(f, name) if f.exists() else None


def legible_cap(line_px: float | None, head: float, kb: float) -> float | None:
    """The largest legible Ken Burns scale from the OCR line height in output pixels (None: no OCR lines known)."""
    if line_px is None:
        return None
    if line_px < LEGIBLE_PX:
        return max(1.0, min(head, kb))  # small text: lossless only
    return kb


def _line_px(scan: dict | None, src_h: int, head: float) -> float | None:
    hs = sorted(float(h["box"]["h"]) for h in (scan or {}).get("hits") or [] if h.get("source") == "ocr" and h.get("box"))
    if not hs or not src_h:
        return None
    return hs[len(hs) // 2] * src_h / max(1e-9, head)


def master_size(ctx: Ctx) -> tuple[int, int]:
    """The frame the moves are planned for: the master's, also in the draft tier (which renders smaller and sets
    ``moves.headroom_size``), so a draft shows exactly the moves the master will have."""
    hs = ctx.p(HEADROOM_SIZE)
    if hs:
        return int(hs[0]), int(hs[1])
    return int(ctx.p("render.width")), int(ctx.p("render.height"))


def decoded_size(ing: dict) -> tuple[int, int]:
    """The main rush as the render decodes it, after its rotation (phone footage): ffmpeg's own display size when the
    file is there (it also reads a display matrix), else ingest's size swapped for a quarter turn."""
    from pathlib import Path  # noqa: PLC0415

    main = Path(str(ing.get("main") or ""))
    if ing.get("main") and main.is_file():
        try:
            from ..redact import frame_size  # noqa: PLC0415

            w, h = frame_size(main)
            if w and h:
                return int(w), int(h)
        except Exception as e:  # noqa: BLE001 - the stored size and rotation below are the fallback
            log(f"moves: no display size for {main.name} ({type(e).__name__}); using ingest's size and rotation")
    w, h = int(ing.get("width") or 0), int(ing.get("height") or 0)
    return (h, w) if int(ing.get("rotation") or 0) % 180 == 90 else (w, h)


def moves_gates(doc: dict) -> tuple[dict, dict]:
    """qa's picture-layer gates on work/moves.json (nothing to check when the style is off)."""
    if doc.get("style") == "off" and not doc.get("moves"):
        return {}, {}
    return M.gates(doc)


def notices(doc: dict) -> list[str]:
    return M.notices(doc) if doc.get("style") != "off" or doc.get("moves") else []


def move_edits(ctx: Ctx) -> list:
    """``[work/edits_moves.json]``: the take's move vetoes (edits.json ``moves``, written by ``rushes feedback apply``
    for a rejected ``move:`` id) alone, rewritten only when they change, so the moves key follows them and no other
    edit; nothing (and no file) without a veto."""
    import json  # noqa: PLC0415

    p = ctx.w("edits_moves.json")
    vetoes = ctx.edits().get("moves") or []
    if not vetoes:
        p.unlink(missing_ok=True)
        return []
    want = {"schema": schema_id("edits_moves"), "moves": vetoes}
    try:
        same = json.loads(p.read_text()) == want
    except (OSError, ValueError):
        same = False
    if not same:
        write_artifact(p, "edits_moves", want)
    return [p]


def _covered(ctx: Ctx) -> list:
    """``[a, b, id, fade_frames]`` for B-roll, source-card and face-beat ranges that hide the moving A-roll.

    B-roll and layout ranges are already reduced to their frame-exact opaque intervals; source cards carry their fade
    length so ``rushes.picture.moves.opaque_ranges`` can remove the translucent edges.
    """
    import math  # noqa: PLC0415

    from ..broll import opaque_frames as broll_opaque_frames  # noqa: PLC0415
    from .broll import load_spans  # noqa: PLC0415
    from .cards import opaque_frames as card_opaque_frames  # noqa: PLC0415
    from .layout import face_spans  # noqa: PLC0415

    edl = _read(ctx, "edl") or {}
    fps = output_fps(edl, _read(ctx, "ingest"))
    card = bool(ctx.p("camoverlay.enabled", False))  # a screen+cam span shows the A-roll in a presenter card: it hides nothing
    out = [
        [*ab, str(s["id"]), 0]
        for s in load_spans(ctx)
        if not (card and s.get("layout") == "screen+cam") and (ab := broll_opaque_frames(s, fps))
    ]
    out.extend(card_opaque_frames(ctx))
    for f in face_spans(ctx):
        f0, f1 = int(f["f0"]), int(f["f1"])
        n_in, n_out = (int(x) for x in f.get("transition_frames") or [0, 0])
        fin, fout = (float(x) for x in f.get("fade") or [0.0, 0.0])
        a0 = f0 + n_in if fin <= 0 else max(f0, math.ceil((float(f["out0"]) + fin) * fps - 1e-4) + 2)
        b0 = f1 - n_out if fout <= 0 else min(f1, math.floor((float(f["out1"]) - fout) * fps + 1e-4) + 1)
        if b0 > a0:
            out.append([a0, b0, str(f["id"]), 0])
    return sorted(out)


def _cards(ctx: Ctx) -> list:
    """``[f0, f1, id]`` of every ``screen+cam`` B-roll span whose presenter card camoverlay draws from the A-roll (a take
    without a camera rush): the card shows the A-roll's own cuts, which camoverlay dissolves where moves covered them."""
    from .broll import load_spans  # noqa: PLC0415

    if not ctx.p("camoverlay.enabled", False) or (_read(ctx, "ingest") or {}).get("cam"):
        return []
    return [[int(s["f0"]), int(s["f1"]), str(s["id"])] for s in load_spans(ctx) if s.get("layout") == "screen+cam"]


def _voice_16k(path):  # noqa: ANN001, ANN202
    """The voice track as mono float32 at 16 kHz, read in blocks (a long take at 48 kHz is never held as float64)."""
    import numpy as np  # noqa: PLC0415
    import soundfile as sf  # noqa: PLC0415
    from scipy.signal import resample_poly  # noqa: PLC0415

    info = sf.info(str(path))
    up, down = 16000, int(info.samplerate)
    g = np.gcd(up, down)
    parts = []
    for b in sf.blocks(str(path), blocksize=down * 30, dtype="float32", always_2d=True):
        m = b.mean(axis=1)
        parts.append(resample_poly(m, up // g, down // g).astype("float32") if down != up else m)
    return np.concatenate(parts) if parts else np.zeros(0, "float32")


def delivery(ctx: Ctx, sentences: list[dict], words: list[dict]) -> dict[int, dict]:
    """How each sentence is said (pause before, loudness peak, pitch peak) from the voice track, cheap and on the CPU:
    the cut stage's own RMS envelope and a short autocorrelation pitch estimate. Nothing without a voice track."""

    from .. import trims  # noqa: PLC0415
    from ..picture import prosody  # noqa: PLC0415

    env = pitch = None
    voice = ctx.w("voice.wav")  # always from ingest's voice track (never a derived copy that could go stale)
    try:
        if voice.exists():
            env = trims.envelope_file(voice, 0.01)
            pitch = prosody.pitch_track(_voice_16k(voice), 16000)
    except Exception as e:  # noqa: BLE001 - delivery only tips borderline sentences; what is said still drives the moves
        log(f"moves: no delivery cues ({type(e).__name__}: {e}); using what is said and the pauses only")
        env = pitch = None
    return prosody.sentence_prosody(sentences, words, env, pitch)


def _inputs(ctx: Ctx) -> list:
    # move_edits writes work/edits_moves.json while the key is computed (as captions does with edits_captions.json)
    from .broll import broll_input  # noqa: PLC0415
    from .cards import cards_input  # noqa: PLC0415
    from .layout import layout_input  # noqa: PLC0415

    voice = [ctx.w("voice.wav")] if ctx.w("voice.wav").exists() else []  # the delivery cues read the voice track
    source = []  # the main rush: screen reframing reads it, and so does the pose at every join (join_motion)
    ing = _read(ctx, "ingest") or {}
    p = Path(str(ing.get("main") or ""))
    if p.is_file():
        source = [p]
    return (
        [ctx.w(f"{n}.json") for n in INPUTS]
        + [ctx.w("scan_frames/main.json")]
        + voice
        + move_edits(ctx)
        + broll_input(ctx)
        + cards_input(ctx)
        + layout_input(ctx)
        + source
    )


def _screen_frames(
    path: Path, times: list[float], size: tuple[int, int], d: Path | None = None, proxy: bool = False
) -> Iterator[Image.Image | None]:
    """Screen samples: the frame ``ffmpeg -ss <t> -i path`` reads at each of ``times`` (file seconds), at the rush's
    own size for classification or an area-scaled proxy (``proxy``, `SCREEN_SAMPLE_W` wide) for framing, in RGB, in
    order, all from ONE ffmpeg pass over the rush (`rushes.screen_samples.decode_frames`, #387; it replaced one ffmpeg per
    frame); None where none was read. Each frame is loaded as it is
    consumed and its file removed, so a long take never holds every full-size frame in memory. ``d``: the folder for
    the decoded files (default: a temporary one)."""
    if not times:
        return
    w, h = size
    if not w or not h or not Path(path).is_file():
        yield from (None for _ in times)
        return
    vf = "format=rgb24"
    if proxy:
        w, h = min(SCREEN_SAMPLE_W, w), max(2, round(h * min(SCREEN_SAMPLE_W, w) / w / 2) * 2)
        vf = f"scale={w}:{h}:flags=area,format=rgb24"
    own = d is None
    d = Path(tempfile.mkdtemp(prefix="rushes-moves-")) if d is None else d
    d.mkdir(parents=True, exist_ok=True)
    try:
        for f in d.glob("moves*.png"):  # left by a stopped run: the decode counts its files
            f.unlink(missing_ok=True)
        seeks = [max(0.0, t) for t in times]
        got = decode_frames(str(path), {"moves": (set(seeks), vf)}, d, clock(str(path)))["moves"]
        last = {got[t][1]: k for k, t in enumerate(seeks) if t in got}  # samples may share a frame: remove it after the last
        for k, t in enumerate(seeks):
            img = None
            if t in got:
                f = got[t][1]
                with Image.open(f) as im:
                    img = im.convert("RGB") if im.size == (w, h) else None
                if last[f] == k:
                    f.unlink(missing_ok=True)
            yield img
    finally:
        for f in (*d.glob("moves*.png"), d / "select.txt", d / "select.log"):
            f.unlink(missing_ok=True)
        if own:
            shutil.rmtree(d, ignore_errors=True)


POSE_W = 160  # the frames either side of a join are compared this wide, in gray (#695)


def join_motion(
    ing: dict, pieces: list[dict], fps: float, src: tuple[int, int], skip: set[int], d: Path | None = None
) -> dict[int, float]:
    """``{piece k: pose distance at the cut into k}`` (``rushes.picture.moves.pose_distance``) for every join of two
    main-rush pieces, the screen pieces ``skip`` aside: the last frame before the cut against the first after it, so
    the planner never dissolves across a moved body and covers a big pose jump. A frame that cannot be read leaves
    its join unmeasured. Every join's frames come from one decode (``d``: the folder for it, `_screen_frames`)."""
    path = Path(str(ing.get("main") or ""))
    if not path.is_file():
        return {}
    off = video_offset_s(ing, "main")

    def gray(img: Image.Image | None):  # noqa: ANN202
        if img is None:
            return None
        h = max(2, round(img.height * POSE_W / img.width / 2) * 2)
        return np.asarray(img.convert("L").resize((POSE_W, h), Image.Resampling.BOX))

    joins = [
        k
        for k in range(1, len(pieces))
        if not {k - 1, k} & skip and all(str(q.get("rush", "main")) == "main" for q in pieces[k - 1 : k + 1])
    ]
    times = []
    for k in joins:  # the last frame before the cut, the first after it: every join from one decode
        a, b = pieces[k - 1], pieces[k]
        times += [max(float(a["src0"]), float(a["src1"]) - 1 / fps) + off, float(b["src0"]) + off]
    frames = iter(_screen_frames(path, times, src, d, proxy=True))
    out: dict[int, float] = {}
    for k in joins:
        fa, fb = gray(next(frames)), gray(next(frames))
        d = M.pose_distance(fa, fb) if fa is not None and fb is not None else None
        if d is not None:
            out[k] = d
    return out


REGION_FPS = 4.0  # region events (#412): each piece is sampled this often, in gray, REGION_W wide
REGION_W = 160
REGION_SHARE = (0.002, 0.2)  # a frame change over this share range is a local event (more is a pan, a cut or a fade)


def _gray_frames(path: Path, t0: float, dur: float, fps: float, width: int, src: tuple[int, int]) -> list[np.ndarray]:
    """Small gray frames of ``path`` from ``t0`` (seconds, file time) for ``dur`` seconds at ``fps``: one ffmpeg run."""
    h = max(2, round(src[1] * width / max(1, src[0]) / 2) * 2)
    vf = f"fps={fps:g},scale={width}:{h}:flags=area,format=gray"
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t0):.6f}", "-t", f"{dur:.6f}", "-i", path, "-map", "0:v:0", "-an"]
    try:
        raw = run([*cmd, "-vf", vf, "-f", "rawvideo", "-"], capture_output=True).stdout
    except Exception as e:  # noqa: BLE001 - a piece that cannot be read has no region events
        log(f"moves: no region events at {t0:.2f}s ({type(e).__name__})")
        return []
    n = len(raw) // (width * h)
    return list(np.frombuffer(raw[: n * width * h], np.uint8).reshape(n, h, width))


def region_events(ing: dict, pieces: list[dict], skip: set[int], src: tuple[int, int]) -> list[dict]:
    """On-screen events for region punch-ins (#412), deterministic: per piece (``skip`` aside), the frames
    ``REGION_FPS`` apart whose change is local (``REGION_SHARE`` of the picture moves by more than
    ``rushes.picture.moves.POSE_STEP``); the largest moved area's box, merged over consecutive changed frames into one
    event ``{t0, t1, box, strength, reason}`` (Take time, source-normalised box, strength 0..1)."""
    from scipy import ndimage as ndi  # noqa: PLC0415

    path = Path(str(ing.get("main") or ""))
    if not path.is_file() or not src[0] or not src[1]:
        return []
    off = video_offset_s(ing, "main")
    out: list[dict] = []
    for k, p in enumerate(pieces):
        a, b = float(p["src0"]), float(p["src1"])
        if k in skip or str(p.get("rush", "main")) != "main" or b - a < 1.0:
            continue
        frames = _gray_frames(path, a + off, b - a, REGION_FPS, REGION_W, src)
        run_: list[tuple[float, list[float], float]] = []
        for j in range(1, len(frames) + 1):
            hit = None
            if j < len(frames):
                moved = np.abs(frames[j].astype(np.int16) - frames[j - 1].astype(np.int16)) > M.POSE_STEP
                share = float(moved.mean())
                if REGION_SHARE[0] <= share <= REGION_SHARE[1]:
                    labels, n = ndi.label(ndi.binary_dilation(moved, iterations=2))
                    sizes = ndi.sum(moved, labels, range(1, n + 1))
                    best = moved & (labels == int(np.argmax(sizes)) + 1)  # the moved pixels, not the dilated join
                    sl = ndi.find_objects(best.astype(np.int32))[0]
                    hh, ww = moved.shape
                    box = [sl[1].start / ww, sl[0].start / hh, (sl[1].stop - sl[1].start) / ww, (sl[0].stop - sl[0].start) / hh]
                    hit = (a + j / REGION_FPS, box, share)
            if hit is not None:
                run_.append(hit)
                continue
            if run_:  # the run of changed frames ends: one event over their union box
                x0 = min(r[1][0] for r in run_)
                y0 = min(r[1][1] for r in run_)
                x1 = max(r[1][0] + r[1][2] for r in run_)
                y1 = max(r[1][1] + r[1][3] for r in run_)
                out.append(
                    {"t0": round(run_[0][0] - 1 / REGION_FPS, 3), "t1": round(run_[-1][0], 3),
                     "box": [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)],
                     "strength": round(min(1.0, max(r[2] for r in run_) / 0.05), 3), "reason": "the on-screen action"}
                )  # fmt: skip
                run_ = []
    return out


def _candidate_points(pieces: list[dict], screen_pieces: set[int], *, possible: bool = False) -> list[dict]:
    """Share the target budget by duration, reserving one per screen even on edits with over 18 cuts."""
    durations = {k: float(p["out1"]) - float(p["out0"]) for k, p in enumerate(pieces) if k in screen_pieces}
    counts = {k: 1 for k, duration in durations.items() if duration > 0}
    first = {k: min(1.0, durations[k] / 2) for k in counts}
    capacity = {k: max(1, ceil((durations[k] - first[k] - 0.1) / SCREEN_REFLOW_S)) for k in counts}
    # Webster apportionment rounds proportional shares to the nearest target, capped by the reflow grid.
    for _ in range(SCREEN_SAMPLES - len(counts)):
        available = [k for k in counts if counts[k] < capacity[k]]
        if not available:
            break
        k = max(available, key=lambda k: durations[k] / (counts[k] + 0.5))
        counts[k] += 1

    points = []
    for k, count in counts.items():
        p = pieces[k]
        # Before auto classification the budget depends on which other pieces prove to be screens.
        # Select the union of possible grids, then only load and OCR the winning grid.
        counts_for_piece = range(count, min(capacity[k], SCREEN_SAMPLES) + 1) if possible else [count]
        indices = {i for n in counts_for_piece for i in np.linspace(0, capacity[k] - 1, n).round()}
        for index in sorted(indices):
            dt = first[k] + float(index) * SCREEN_REFLOW_S
            points.append(
                {
                    "piece": k,
                    "out": float(p["out0"]) + dt,
                    "src": float(p["src0"]) + dt,
                    "f": int(p["f0"]) + round(dt * (int(p["f1"]) - int(p["f0"])) / durations[k]),
                }
            )
    return points


def _overlay_box(ctx: Ctx, *, legacy: bool = False) -> list[float] | None:
    if not bool(ctx.p("camoverlay.enabled", False)):
        return None
    size, margin = float(ctx.p("camoverlay.size", 0.22)), float(ctx.p("camoverlay.margin", 0.025))
    style = str(ctx.p("camoverlay.style", "rounded"))
    corner = str(ctx.p("camoverlay.corner", "auto"))
    left = corner in ("left", "bottom-left")
    if legacy:
        return [margin if left else 1 - margin - size, 1 - margin - size, size, size]
    aspect = float(ctx.p("render.width", 1920)) / max(1.0, float(ctx.p("render.height", 1080)))
    height = size * aspect if style in ("circle", "cutout") else size * aspect / (16 / 9)
    height = min(1.0, height)
    # Auto placement is usually bottom-right; reserving that box also feeds the same calmer-corner bias to camoverlay.
    return [margin if left else 1 - margin - size, 1 - height if style == "cutout" else 1 - margin - height, size, height]


def _view(size: tuple[int, int], zoom: float, centre) -> list[int]:  # noqa: ANN001
    """The crop ``[x, y, w, h]`` (``size`` pixels) a screen framing of ``zoom`` around ``centre`` shows."""
    z = max(1.0, float(zoom))
    w, h = size[0] / z, size[1] / z
    return [round(float(centre[0]) * size[0] - w / 2), round(float(centre[1]) * size[1] - h / 2), round(w), round(h)]


def _terms(words: list[dict], t: float) -> list[str]:
    return [str(w.get("w") or "") for w in words if float(w.get("t0", -99)) <= t + 3 and float(w.get("t1", 99)) >= t - 3]


def _screen_move(
    piece: dict, k: int, f0: int, f1: int, s0: float, s1: float, c0, c1, ease: str, head: float, score: float
) -> dict:  # noqa: ANN001, PLR0913
    fps = (int(piece["f1"]) - int(piece["f0"])) / max(1e-9, float(piece["out1"]) - float(piece["out0"]))
    out0 = float(piece["out0"]) + (f0 - int(piece["f0"])) / fps
    out1 = float(piece["out0"]) + (f1 - int(piece["f0"])) / fps
    src0 = float(piece["src0"]) + (f0 - int(piece["f0"])) / fps
    move = {
        "kind": "screen-reframe",
        "piece": k,
        "out0": round(out0, 6),
        "out1": round(out1, 6),
        "f0": int(f0),
        "f1": int(f1),
        "scale0": round(float(s0), 6),
        "scale1": round(float(s1), 6),
        "centre": [[round(float(v), 6) for v in c0], [round(float(v), 6) for v in c1]],
        "ease": ease,
        "reason": "screen reframe: chrome-free readable UI, following changed/cursor/text salience",
        "score": round(float(score), 3),
        "upscale": round(max(s0, s1) / max(1e-9, head), 6),
        "rush": str(piece.get("rush", "main")),
        "src0": round(src0, 6),
        "key": ["screen-reframe", str(piece.get("rush", "main")), ms(src0)],
        "_ord": [int(f0)],
    }
    move["rev"] = rev_of([move["scale0"], move["scale1"], move["ease"], f1 - f0, move["centre"]])
    return move


def _moves_for_targets(
    pieces: list[dict], targets: list[dict], head: float, fps: float, shown: list[dict] | None = None
) -> list[dict]:
    """Static holds joined by short eased pans; every screen frame has exactly one absolute transform. ``shown`` (when
    given) gets, per move, the target it holds or pans to. A target vetoed in review (``review`` starting "vetoed")
    holds no move of its own: its frames show the source as recorded."""
    out = []
    tags: list[dict] = []

    def add(m: dict, t: dict, hold: bool) -> None:
        if hold and str(t.get("review", "")).startswith("vetoed"):
            return
        if t.get("review"):
            m["reason"] += f"; {t['review']}"
            m["rev"] = rev_of([m["scale0"], m["scale1"], m["ease"], m["f1"] - m["f0"], m["centre"]])
        if hold and t.get("fill") is not None:
            m["fill"] = t["fill"]  # the share of the held view that holds content (#484: qa notices a sparse long hold)
        out.append(m)
        tags.append(t)

    for k in sorted({int(t["piece"]) for t in targets}):
        p = pieces[k]
        pts = sorted((t for t in targets if int(t["piece"]) == k), key=lambda t: t["f"])
        if not pts:
            continue
        if all(abs(float(t["zoom"]) - 1.0) < 1e-6 and max(abs(float(t["centre"][i]) - 0.5) for i in (0, 1)) < 1e-6 for t in pts):
            continue
        cur_f, cur = int(p["f0"]), pts[0]
        for nxt in pts[1:]:
            transition = max(2, min(round(SCREEN_TRANSITION_S * fps), (int(nxt["f"]) - cur_f) // 2))
            a, b = max(cur_f, int(nxt["f"]) - transition // 2), min(int(p["f1"]), int(nxt["f"]) + transition // 2)
            if a > cur_f:
                c = cur["centre"]
                add(_screen_move(p, k, cur_f, a, cur["zoom"], cur["zoom"], c, c, "hold", head, cur["score"]), cur, True)
            if b > a:
                m = _screen_move(
                    p, k, a, b, cur["zoom"], nxt["zoom"], cur["centre"], nxt["centre"], "ease-in-out", head, nxt["score"]
                )
                add(m, nxt, False)
            cur_f, cur = b, nxt
        if int(p["f1"]) > cur_f:
            c = cur["centre"]
            add(_screen_move(p, k, cur_f, int(p["f1"]), cur["zoom"], cur["zoom"], c, c, "hold", head, cur["score"]), cur, True)
    assign_ids(out, lambda _m: "move")
    for m in out:
        m.pop("_ord", None)
    if shown is not None:
        shown[:] = tags
    return out


def _review_targets(targets: list[dict], moves: list[dict], shown: list[dict], edits: list[dict], max_zoom: float) -> list[dict]:
    """Apply edits.json ``moves`` review decisions on ``screen-reframe`` moves (#469) to the targets they show, in place:
    a veto leaves that target's view out (the source as recorded), a framing gives it the reviewer's scale (1 to
    ``max_zoom``) and centre (the crop kept inside the picture). Returns one record per vetoed view."""
    reviewed = [v for v in edits if v.get("kind") == "screen-reframe"]
    vetoed = []
    for m, t in zip(moves, shown):
        v = next((v for v in reviewed if abs(float(v["t"]) - float(m["src0"])) < M.VETO_TOL), None)
        if v is None or t.get("review"):
            continue
        if v.get("hide"):
            why = f"vetoed in review ({m['id']})"
            vetoed.append({"piece": int(t["piece"]), "out_t": round(float(t["out"]), 3), "zoom": round(float(t["zoom"]), 4),
                           "centre": [round(float(c), 4) for c in t["centre"]], "reason": why})  # fmt: skip
            t.update(zoom=1.0, centre=[0.5, 0.5], review=why)
        elif "centre" in v or "scale" in v:
            s = min(max(1.0, float(v.get("scale", t["zoom"]))), max(1.0, max_zoom))
            c = clamp_centre(tuple(float(x) for x in v.get("centre", t["centre"])), s)
            t.update(zoom=round(s, 6), centre=[round(c[0], 6), round(c[1], 6)], review="framed in review")
            t.pop("fill", None)  # measured on the planned view, not the reviewer's
            t.pop("cut_text", None)
    return vetoed


def _classification_times(p: dict) -> tuple[float, float]:
    t = float(p["src0"]) + min(1.0, (float(p["src1"]) - float(p["src0"])) / 2)
    return t, min(0.2, (float(p["src1"]) - t) / 2)


def _screen_batch(ctx: Ctx, path: Path, src: tuple[int, int], native: set[float], proxies: set[float], directory: Path):
    """Prepare a reader for native classification and proxy framing, plus the OCR evidence by frame PTS."""
    empty = (lambda *_: None), {}, {}
    if not (native or proxies) or not path.is_file() or not all(src):
        return empty
    index = ctx.w("scan_frames/main.json")
    try:
        cached = jload(index) if index.is_file() else {}
        records = (
            {float(t): row for t, row in cached["frames"].items()} if cached and cached.get("source") == fhash([path]) else {}
        )
    except (OSError, ValueError, KeyError, TypeError):
        records = {}
    try:
        timing = clock(str(path))
        times = sorted(records)
        shared = {}
        for seek in proxies:
            at = seek_time(seek, *timing)
            k = bisect_left(times, at)
            if k < len(times):
                pts = times[k]
                start, name, _ = records[pts]
                f = index.parent / Path(name).name
                # Scan seeks half a frame early. Only reuse if this seek must land on the same frame.
                if seek_time(start, *timing) <= at and f.is_file() and f.stat().st_size:
                    shared[seek] = pts, f
        # Explicit scale keeps ffmpeg from converting to RGB upstream of the split.
        groups = {"native": (native, "scale=iw:ih,format=rgb24"), "proxy": (proxies - shared.keys(), PROXY_FILTER)}
        frames = decode_frames(str(path), groups, directory, timing)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"moves: screen sampling failed ({type(exc).__name__})")
        return empty
    frames["proxy"].update(shared)

    def read(_path, t, _size, proxy=False):
        sample = frames["proxy" if proxy else "native"].get(t)
        if sample is None:
            return None
        try:
            with Image.open(sample[1]) as im:
                return im.convert("RGB")
        except OSError:
            log(f"moves: screen sample at {t:.2f}s unreadable, skipped")
            return None

    return read, {t: pts for t, (pts, _) in frames["proxy"].items()}, {t: row[2] for t, row in records.items()}


def classify_pieces(
    path: Path,
    offset: float,
    src: tuple[int, int],
    pieces: list[dict],
    role: str,
    d: Path | None = None,
    read: Callable | None = None,
) -> list[tuple[dict, Image.Image | None]]:
    """Per piece, the source decision and the first sampled frame for reuse by the reframer (only when it is already
    proxy-sized: full-size frames are never kept). The two frames each piece is measured on come from one decode of
    the rush for all pieces: ``read`` when the caller already holds them (`_screen_batch`), else `_screen_frames`
    (#387)."""
    if role != "auto":
        return [({"source": role, "reason": "explicit", "measures": {}}, None) for _ in pieces]
    when: list[tuple[float, float] | None] = []
    for p in pieces:
        ok = float(p["src1"]) > float(p["src0"]) and path.is_file()
        when.append(_classification_times(p) if ok else None)
    times = [x for q in when if q for x in (q[0] + offset, q[0] + q[1] + offset)]
    frames = (read(path, x, src) for x in times) if read else iter(_screen_frames(path, times, src, d))
    out: list[tuple[dict, Image.Image | None]] = []
    for q in when:
        first, second = (next(frames), next(frames)) if q else (None, None)
        evidence = screen_evidence(first, second) if first is not None and second is not None else {}
        if q is None or not evidence:
            out.append(({"source": "camera", "reason": "insufficient samples", "measures": {}}, None))
            continue
        source = "screen" if evidence["screen"] else "camera"
        keep = first if first.width <= SCREEN_SAMPLE_W and first.height % 2 == 0 else None  # a full-size frame is not
        out.append(({"source": source, "reason": "measured", "measures": evidence, "src_t": q[0], "interval_s": q[1]}, keep))
    return out


def screen_plan(
    ctx: Ctx,
    ing: dict,
    edl: dict,
    analysis: dict,
    words: list[dict],
    head: float,
    src: tuple[int, int],
    fps: float,
    *,
    edits: list[dict] | None = None,
) -> tuple[dict, list[dict], set[int]]:
    """Analyze the screen rush once and return its artifact body, absolute moves, and screen piece indices. ``edits``:
    the edits.json ``moves`` review decisions; those on ``screen-reframe`` moves veto or re-frame them (#469)."""
    mode = str(ctx.p("screen.reframe", "auto"))
    base = {
        "enabled": mode != "off",
        "reframe": mode,
        "crop_chrome": bool(ctx.p("screen.crop_chrome", True)),
        "max_zoom": float(ctx.p("screen.max_zoom", 2.5)),
        "source_size": list(src),
        "content_rect": [0, 0, src[0], src[1]],
        "samples": [],
        "segments": [],
        "decisions": [],
        "warnings": [],
        "rejected": [],  # screen views refused at planning time, with the reason (#468: a flat crop)
    }

    path = Path(str(ing.get("main") or ""))
    off = video_offset_s(ing, "main")
    role = main_role(ing, ctx.p("picture.layout", "single"), ctx.p("screen.source", "auto"))
    first_frames = {}
    screen_pieces = set()
    pieces = edl.get("pieces") or []
    native, proxies = set(), set()
    if mode != "off" and role != "camera" and path.is_file():
        if role == "auto":
            for p in pieces:
                t, dt = _classification_times(p)
                native.update((t + off, t + dt + off))
        points = _candidate_points(pieces, set(range(len(pieces))), possible=role == "auto" and len(pieces) > 1)
        proxies = {q["src"] + off for q in points}
    with tempfile.TemporaryDirectory() as tmp:
        decode, timestamps, scan_lines = _screen_batch(ctx, path, src, native, proxies, Path(tmp))
        classified = classify_pieces(path, off, src, pieces, role, read=decode) if mode != "off" else []
        for k, p in enumerate(pieces):
            span = {"piece": k, "f0": p["f0"], "f1": p["f1"], "src0": p["src0"], "src1": p["src1"]}
            if mode == "off":
                base["decisions"].append({**span, "source": role, "reason": "disabled", "measures": {}})
                continue
            decision, first = classified[k]
            decision.update(span)
            base["decisions"].append(decision)
            if decision["source"] != "screen":
                continue
            screen_pieces.add(k)
            if first is not None:
                first_frames[k] = first

        if not screen_pieces or not path.is_file():
            return jsonable(base), [], screen_pieces
        valid = []
        for q in _candidate_points(pieces, screen_pieces):
            frame = first_frames.pop(q["piece"], None)
            if frame is None:
                frame = decode(path, q["src"] + off, src, True)
            if frame is not None:
                valid.append((q, frame))
    sampled = {q["piece"] for q, _ in valid}
    for k in sorted(screen_pieces - sampled):
        base["warnings"].append(f"screen analysis could not decode piece {k}")
    if not valid:
        return jsonable(base), [], screen_pieces

    # Empty scan results are cache hits too. Only ask Tesseract about frames scan did not read.
    boxes, engines = [], []
    results = {}
    for q, frame in valid:
        seek = q["src"] + off
        pts = timestamps.get(seek, seek)
        if pts not in results:
            if src[0] >= 1280 and pts in scan_lines:
                words_at_frame = [
                    {"text": text, "box": [round(box[key] * scale) for key, scale in zip("xywh", frame.size * 2, strict=True)]}
                    for text, box in scan_lines[pts]
                ]
                results[pts] = words_at_frame, "rapidocr"
            else:
                results[pts] = ocr_boxes(frame) if src[0] >= 1280 else ([], "heuristic")
        b, engine = results[pts]
        boxes.append(b)
        engines.append(engine)
    # One recording-wide vote, including the single-frame fallback for a short recording.
    indices = np.linspace(0, len(valid) - 1, min(SCREEN_CHROME_SAMPLES, len(valid))).round().astype(int)
    detected = median_chrome_bounds([valid[i][1] for i in indices], [boxes[i] for i in indices])
    pw, ph = valid[0][1].size
    proxy_rect = detected["content"] if base["crop_chrome"] else [0, 0, pw, ph]
    sx, sy = src[0] / pw, src[1] / ph
    base["content_rect"] = [
        round(proxy_rect[0] * sx),
        round(proxy_rect[1] * sy),
        round(proxy_rect[2] * sx),
        round(proxy_rect[3] * sy),
    ]
    for k in sampled:
        base["decisions"][k]["content_rect"] = base["content_rect"]
    base["chrome"] = {**detected, "content": base["content_rect"]}
    used = set(engines) - {"heuristic"}
    base["ocr_engine"] = "mixed" if len(used) > 1 else next(iter(used), "heuristic")
    chrome_scale = max(pw / max(1, proxy_rect[2]), ph / max(1, proxy_rect[3]))
    quality_cap = max(1.0, base["max_zoom"] * min(1.0, src[0] / 3840, src[1] / 2160))
    if src[0] >= HIGH_DPI[0] and src[1] >= HIGH_DPI[1]:  # #485: a small capped upscale past it on high-DPI sources
        quality_cap = max(quality_cap, min(MAX_SCREEN_ZOOM, head * float(ctx.p("screen.max_upscale", 1.3))))
    max_zoom = max(chrome_scale, quality_cap)
    base["zoom_cap"] = round(max_zoom, 6)
    planned = []
    prev_gray = None
    held_by_piece: dict[int, dict] = {}
    overlay_box = _overlay_box(ctx)
    for (q, frame), b in zip(valid, boxes):
        heights = sorted(float(x["box"][3]) for x in b if not x["box"][1] < proxy_rect[1])
        line = heights[len(heights) // 2] if heights else None
        readable = SCREEN_TEXT_SHARE / max(1e-9, line / ph) if line else (1.6 if src[0] >= 3000 else 1.0)
        desired = min(max_zoom, max(chrome_scale, readable, 1.6 if src[0] >= 3000 else 1.0))
        gray = np.asarray(frame.convert("L"), np.float32)
        changed = None if prev_gray is None else np.clip(np.abs(gray - prev_gray) / 48.0, 0, 1)
        prev_gray = gray
        terms = _terms(words, q["src"])
        picked = select_readable_region(
            frame,
            proxy_rect,
            desired,
            max_zoom,
            output_size=(max(2, round(src[0] / head)), max(2, round(src[1] / head))),
            boxes=b,
            terms=terms,
            changed=changed,
            overlay_box=overlay_box,
            initial_overlay_box=_overlay_box(ctx, legacy=True),
            aspect=src[0] / max(1, src[1]),
        )
        zoom = min(max_zoom, max(chrome_scale, float(picked["zoom"])))
        centre = clamp_centre(tuple(picked["centre"]), zoom)
        region = picked["region"]
        fill = content_fill(frame, _view(frame.size, zoom, centre))
        if fill < MIN_FILL:  # empty canvas (#468): the content rect, else the whole frame, never a blank crop
            wide = clamp_centre(
                ((proxy_rect[0] + proxy_rect[2] / 2) / pw, (proxy_rect[1] + proxy_rect[3] / 2) / ph), chrome_scale
            )
            alt = next(
                (
                    (z, c)
                    for z, c in ((chrome_scale, wide), (1.0, (0.5, 0.5)))
                    if content_fill(frame, _view(frame.size, z, c)) >= MIN_FILL
                ),
                (1.0, (0.5, 0.5)),
            )
            base["rejected"].append(
                {
                    "piece": int(q["piece"]),
                    "out_t": round(q["out"], 3),
                    "zoom": round(zoom, 4),
                    "centre": [round(v, 4) for v in centre],
                    "fill": fill,
                    "reason": f"flat crop: {fill:.1%} of the view holds content (under {MIN_FILL:.0%}); "
                    f"{'the content rect' if alt[0] > 1.0 else 'the whole frame'} instead",
                }
            )
            zoom, centre = alt[0], clamp_centre(alt[1], alt[0])
            region = _view(frame.size, zoom, centre)
            fill = content_fill(frame, region)
        # no crop edge through a line of text (#484): the view moves a little until its edges lie in empty gutters
        view = _view(frame.size, zoom, centre)
        inside = proxy_rect[0] <= view[0] and proxy_rect[1] <= view[1]
        inside = (
            inside and view[0] + view[2] <= proxy_rect[0] + proxy_rect[2] and view[1] + view[3] <= proxy_rect[1] + proxy_rect[3]
        )
        snapped = snap_view(frame, view, proxy_rect if inside else None)
        if snapped != view:
            centre = clamp_centre(((snapped[0] + snapped[2] / 2) / pw, (snapped[1] + snapped[3] / 2) / ph), zoom)
            region, fill = snapped, content_fill(frame, snapped)
        edge = cut_text(frame, _view(frame.size, zoom, centre))
        prior = held_by_piece.get(int(q["piece"]))
        held_score = None
        if prior is not None:
            held_score = score_salient_region(
                frame,
                prior["region"],
                boxes=b,
                terms=terms,
                changed=changed,
                overlay_box=overlay_box,
                nested=float(prior["zoom"]) > float(prior["start_zoom"]) + 0.01,
            )
        content_changed = bool(changed is not None and float(np.mean(changed >= 0.5)) >= 0.25)
        row = {**q, "t": q["out"], "zoom": zoom, "centre": list(centre), "score": picked["score"], "line_px": picked["line_px"], "ocr_words": picked["ocr_words"], "text_height_share": picked["text_height_share"], "text_height_method": picked["text_height_method"], "readability_limited": picked["readability_limited"], "region": region, "start_zoom": desired, "content_changed": content_changed, "fill": fill, "cut_text": edge}  # fmt: skip
        if held_score is not None:
            row["held_score"] = held_score
            # the held view went blank on this frame (#468): it must give way, whatever the scores say
            row["held_flat"] = content_fill(frame, _view(frame.size, float(prior["zoom"]), prior["centre"])) < MIN_FILL
        planned.append(row)
        if prior is None:
            held_by_piece[int(q["piece"])] = row
        else:
            same = (
                abs(float(row["zoom"]) - float(prior["zoom"])) <= 0.01
                and max(abs(float(a) - float(b)) for a, b in zip(row["centre"], prior["centre"])) <= 0.01
            )
            improvement = float(row["score"]) - float(held_score)
            clearly_better = improvement >= max(1.0, abs(float(held_score)) * 0.08)
            if not same and (clearly_better or content_changed or row.get("held_flat")):
                held_by_piece[int(q["piece"])] = row
        if picked["warning"] and picked["warning"] not in base["warnings"]:
            base["warnings"].append(picked["warning"])
    planned = [
        q
        for k in sorted(sampled)
        for q in smooth_reframes([x for x in planned if x["piece"] == k], min_interval_s=SCREEN_REFLOW_S, max_zoom=max_zoom)
    ]
    shown: list[dict] = []
    moves = _moves_for_targets(edl["pieces"], planned, head, fps, shown)
    if any(v.get("kind") == "screen-reframe" for v in edits or []):  # review decisions on the screen reframes (#469)
        base["rejected"] += _review_targets(planned, moves, shown, edits or [], max_zoom)
        moves = _moves_for_targets(edl["pieces"], planned, head, fps)
    base["samples"] = [
        {
            "src_t": round(q["src"], 3),
            "out_t": round(q["out"], 3),
            "piece": q["piece"],
            "ocr_words": q["ocr_words"],
            "line_px": q["line_px"],
            "text_height_share": q["text_height_share"],
            "text_height_method": q["text_height_method"],
            **{k: q[k] for k in ("fill", "cut_text") if q.get(k) is not None},
        }
        for q in planned
    ]
    base["segments"] = [
        {
            "f0": m["f0"],
            "f1": m["f1"],
            "piece": m["piece"],
            "zoom0": m["scale0"],
            "zoom1": m["scale1"],
            "centre": m["centre"],
            "ease": m["ease"],
        }
        for m in moves
    ]
    # region picking, chrome bounds and OCR answer in numpy scalars: plain Python values in the artifact and the moves
    return jsonable(base), jsonable(moves), screen_pieces


@stage(
    "moves",
    pins=["moves"],
    edits=["moves"],
    reads=[
        "moves",
        "screen",
        "render.width",
        "render.height",
        "picture.layout",
        "camoverlay.enabled",
        "camoverlay.corner",
        "camoverlay.style",
        "camoverlay.size",
        "camoverlay.margin",
        *J.reads("layout"),
    ],
    inputs=_inputs,
    outputs=["work/moves.json", "work/screen.json"],
    needs=["work/scan_frames/**", *(f"work/{n}.json" for n in (*INPUTS, "broll", "cards", "layout")), "work/voice.wav"],
    writes=["work/followed/moves.json", "work/edits_moves.json", "work/moves_frames/**"],
    version=7,
    tool="ffmpeg",
)
def moves(ctx: Ctx) -> None:
    """Plan camera moves on the base picture: push-ins, punch-ins at jump cuts, Ken Burns (applied by render)."""
    style = str(ctx.p("moves.style", "subtle"))
    ing, edl = _read(ctx, "ingest"), _read(ctx, "edl")
    fps = output_fps(edl, ing)
    W, H = master_size(ctx)
    pic = _read(ctx, "picture") or {}
    src = decoded_size(ing)
    head = M.headroom(src, (W, H), str(pic.get("fit", "pad")))
    cfg = {
        "style": style,
        "max_per_min": float(ctx.p("moves.max_per_min", 0) or 0),
        "flow": bool(ctx.p("moves.flow", True)),
        "idle_s": float(ctx.p("moves.idle_s", 0) or 0),
        "min_cut_step": float(ctx.p("moves.min_cut_step", 0.12) or 0),
        "max_upscale": float(ctx.p("moves.max_upscale", 0) or 0),
        "min_gap_s": float(ctx.p("moves.min_gap_s", 0) or 0) or None,  # 0 = the style's
        "min_salience": float(ctx.p("moves.min_salience", 0) or 0) or None,
        "over_headroom": str(ctx.p("moves.over_headroom", "cap")),
        "headroom": head,
        "vetoes": (_read(ctx, "edits_moves") or {}).get("moves") or [],
        "covered": _covered(ctx),
        "cards": _cards(ctx),
    }
    if style != "off":
        kb = M.STYLES[style].kb
        cfg["text_cap"] = legible_cap(_line_px(_read(ctx, "scan"), src[1], head), head, kb)
    an = _read(ctx, "analysis") or {}
    main = (an.get("rushes") or {}).get("main") or {}
    faces = main.get("faces") if main.get("face_engine") else None
    cfg["cover_screen_cuts"] = bool(ctx.p("moves.cover_screen_cuts", True))
    cfg["transition_s"] = J.join_s(ctx.p, "layout")
    words, sentences = _read(ctx, "words") or [], _read(ctx, "sentences") or []
    screen_doc, screen_moves, screen_pieces = screen_plan(ctx, ing, edl, an, words, head, src, fps, edits=cfg["vetoes"])
    cfg["screen_main"] = bool(screen_pieces)
    cfg["screen_pieces"] = sorted(screen_pieces)
    if style != "off" and M.STYLES[style].region > 1.0:  # region punch-ins on what happens on screen (#412)
        cfg["source_size"] = list(src)
        faced = {k for k, p in enumerate(edl["pieces"]) if faces and M._face(faces, float(p["src0"]), float(p["src1"]))[0]}
        cfg["region_events"] = region_events(ing, edl["pieces"], set(screen_pieces) | faced, src)  # no face, no screen
    if faces is not None:  # the body across each face cut picks cut, dissolve or punch-in (#695)
        cfg["join_motion"] = join_motion(ing, edl["pieces"], fps, src, set(screen_pieces), ctx.w("moves_frames"))
    sal = _read(ctx, "salience")
    pro = (
        delivery(ctx, sentences, words)
        if style != "off" and faces is not None and (sal is not None or M.STYLES[style].region > 1)
        else None
    )
    asked = pins.asks(ctx, "moves")
    clock = follow.Clock(edl["pieces"], words, fps)
    if asked:
        cfg["asked_push"] = follow.pushes([a for a in asked if a["key"].endswith("/camera")], clock)
        cfg["asked_dissolve"] = follow.dissolves([a for a in asked if a["key"].endswith("/join")], clock)
        cfg["asked_frames"] = max(M.DISSOLVE_FRAMES, round((J.join_s(ctx.p, "layout") or 0.25) * fps))
    plan = M.plan(
        edl["pieces"],
        words,
        faces,
        fps,
        cfg,
        chapters=edl.get("chapters") or [],
        flags=_read(ctx, "flags") or {},
        sentences=sentences,
        cut_sids=edl.get("cut_sentences") or [],
        salience=(sal or {}).get("sentences") if sal is not None else None,
        prosody=pro,
    )
    if screen_moves:
        transformed = {m["piece"] for m in screen_moves}
        plan.moves = [
            m for m in plan.moves if not (int(m.get("piece", -1)) in transformed and m.get("kind") in ("ken-burns", "cut-cover"))
        ] + screen_moves
        plan.moves.sort(key=lambda m: (int(m["f0"]), int(m["f1"]), str(m["kind"])))
        # The screen path itself covers a cut when its framing changes there. A held salient view is an intentional
        # exemption; a dissolve planned by the existing cut-cover path remains authoritative.
        segs = M.segments(plan.moves)
        sc, _cx, _cy = M.sample(segs, int(plan.frames)) if plan.frames else ([], [], [])
        dissolved = {int(d["f"]) for d in plan.dissolves if not d.get("soften")}  # a soft cut covers nothing itself
        for cut in plan.cuts:
            f = int(cut["f"])
            if not cut.get("screen") or f in dissolved:
                continue
            if sc and 0 < f < len(sc) and abs(sc[f] - sc[f - 1]) >= M.MIN_STEP - 1e-9:
                cut["exempt"] = None
                cut["coverage"] = "screen-reframe"
            else:
                cut["exempt"] = "screen reframe holds the salient region across this cut"
                cut.pop("coverage", None)
    plan.warnings.extend(screen_doc.get("warnings") or [])
    for r in screen_doc.get("rejected") or []:  # refused screen views (a flat crop, a review veto) are decisions too
        plan.considered.append(M._skip(edl["pieces"][int(r["piece"])], "screen-reframe", f"{r['reason']} at {r['out_t']:.2f} s"))
    for k, c in enumerate(plan.considered):  # agent mind: one considering + decided pair per choice
        ctx.events.considering(c["subject"], c["candidates"], c["criteria"], c["scores"])
        ctx.events.decided(
            c["subject"],
            c["reason"],
            chosen=c["chosen"],
            decision_id=c["decision_id"],
            rejected=c["rejected"],
            confidence=c["confidence"],
        )
        ctx.events.progress(piece=k, pieces=len(plan.considered))
    doc = plan.doc()
    doc["screen_max_zoom"] = float(screen_doc["max_zoom"])
    write_artifact(ctx.w("screen.json"), "screen", screen_doc)
    write_artifact(ctx.w("moves.json"), "moves", doc)
    pins.record(ctx, "moves", follow.answers(asked, plan.odd, pins.row))
    kinds = {}
    for m in plan.moves:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    log(
        f"moves ({style}): {len(plan.moves)} move(s) {kinds or ''}, headroom {head:.2f}x, "
        f"{sum(c['exempt'] is None for c in plan.cuts)}/{len(plan.cuts)} jump cuts covered"
        + (f"; {'; '.join(plan.warnings)}" if plan.warnings else "")
    )
