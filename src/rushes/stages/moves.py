"""moves: camera moves on the base picture (DESIGN 10.10b) and jump-cut cover (PF1), planned after the cut.

Reads the EDL, the transcript, the analyze face track of the main rush, the picture plan (fit) and the source size;
plans slow push-ins and punch-ins at jump cuts (``rushes.picture.moves``), only where
what is said (``work/salience.json``) and how (pause, loudness, pitch: ``rushes.picture.prosody``) call for one, plus
the flow on the other face pieces (``moves.flow``, ``moves.idle_s``: slow eased push-ins, drifts, pull-outs), under
``moves.style`` (``subtle`` / ``energetic`` / ``off``), ``moves.max_per_min``, ``moves.min_gap_s``,
``moves.min_salience``, ``moves.close_up`` (a held closer framing on a key point), ``moves.max_upscale`` and ``moves.over_headroom``; writes ``work/moves.json`` (``rushes.moves/1``). The render stage applies the moves to the
base layer only, before the overlays (``rushes.render.camera``); camoverlay, graphics and captions never zoom.

Every move is an R2 decision (``move:<hash>``) with a reason, listed in the review pack, and reported as a
``considering`` / ``decided`` event pair (the agent mind). qa runs ``moves_gates`` (jitter, softness, jump-cut
framing, the scale step per cut) and ``notices`` (effective upscale, planning warnings) on the artifact.

A screen recording stays whole and still. ``screen_plan`` goes closer only when the text being worked on is too small
to read, or when the person asks (``screen.reframe = "follow"``, a framing in edits.json), and says why.

Invariants:
- Preserve each piece's sampling phase and exclusions in shared activity reads. Test: tests/test_moves_activity.py::test_activity_matches_individual_reads
- A screen with readable text gets no move at all, on any kind of screen. Test: tests/test_still_screen.py::test_a_readable_screen_stays_whole_and_still
- Small text gets one held close-up, large enough to be worth it. Test: tests/test_still_screen.py::test_small_text_gets_a_close_up_that_stays
- Classify and frame screen pieces in one pass. Test: tests/test_scan_one_pass.py::test_auto_classification_and_framing_share_a_pass
- Reuse scan frames and OCR by source time across edits. Test: tests/test_scan_one_pass.py::test_moves_reuses_scan_samples_after_a_recut
- Turning moves off leaves both moves and cuts empty and emits no decisions. Test: tests/test_moves_stage.py::test_off_writes_no_moves_and_no_decisions
- Include the voice track in stage inputs whenever it exists. Test: tests/test_moves_stage.py::test_the_voice_track_is_a_moves_input_so_a_new_track_re_plans
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from bisect import bisect_left
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from pathlib import Path

import numpy as np
from PIL import Image

from .. import join_style as J
from ..artifacts import read_artifact, schema_id, write_artifact
from ..cache import read_text_shared
from ..decision_id import assign_ids, ms, rev_of
from ..picture import moves as M
from ..pipeline import Ctx, stage
from ..render.camera import clamp_centre
from ..render.moves_io import load_segments, moves_input  # noqa: F401 (re-exported)
from ..screen import (
    CLEAR_LETTERS,
    MIN_CLOSE,
    MIN_FILL,
    SMALL_LETTERS,
    aim,
    calm_views,
    content_fill,
    crop_window,
    cut_text,
    main_role,
    median_chrome_bounds,
    ocr_boxes,
    screen_evidence,
    select_readable_region,
    snap_view,
    text_lines,
    text_subject,
    working_text,
)
from ..screen_samples import PROXY_FILTER, SCREEN_SAMPLE_W, clock, decode_frames, seek_time
from ..storyboard import follow, pins
from ..timeline import output_fps, video_offset_s
from ..util import fhash, jload, jsonable, log, run

HEADROOM_SIZE = "moves.headroom_size"  # set by the draft tier only: the master's frame, so the draft plans its moves
INPUTS = ["ingest", "edl", "analysis", "words", "sentences", "flags", "picture", "salience"]
SCREEN_SAMPLES = 18
SCREEN_CHROME_SAMPLES = 7
SCREEN_REFLOW_S = 4.0
SCREEN_TRANSITION_S = 1.2  # a close-up eases in and out over this long
HIGH_DPI = (3840, 2160)  # a screen source at least this large may upscale a little past the zoom cap (screen.max_upscale)
MAX_SCREEN_ZOOM = 4.0  # the largest screen zoom at all (screen.max_zoom's own limit)


def _read(ctx: Ctx, name: str):  # noqa: ANN202
    f = ctx.w(f"{name}.json")
    return read_artifact(f, name) if f.exists() else None


def master_size(ctx: Ctx) -> tuple[int, int]:
    """The frame the moves are planned for: the master's, also in the draft tier (which renders smaller and sets
    ``moves.headroom_size``), so a draft shows exactly the moves the master will have."""
    hs = ctx.p(HEADROOM_SIZE)
    if hs:
        return int(hs[0]), int(hs[1])
    return int(ctx.p("render.width", 1920)), int(ctx.p("render.height", 1080))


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
        same = json.loads(read_text_shared(p)) == want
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
    path: Path, times: list[float], size: tuple[int, int], d: Path | None = None, proxy: bool = False, near: bool = False
) -> Iterator[Image.Image | None]:
    """Screen samples: the frame ``ffmpeg -ss <t> -i path`` reads at each of ``times`` (file seconds), at the rush's
    own size for classification or an area-scaled proxy (``proxy``, `SCREEN_SAMPLE_W` wide) for framing, in RGB, in
    order, all from ONE ffmpeg pass over the rush (`rushes.screen_samples.decode_frames`, #387; it replaced one ffmpeg per
    frame); None where none was read. Each frame is loaded as it is
    consumed and its file removed, so a long take never holds every full-size frame in memory. ``d``: the folder for
    the decoded files (default: a temporary one). ``near``: the times lie close together (``decode_frames``)."""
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
        got = decode_frames(str(path), {"moves": (set(seeks), vf)}, d, clock(str(path)), near=near)["moves"]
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
BLEND_SIDE = M.MORPH_FRAMES // 2  # so many frames on each side of a cut are mixed by the longest dissolve the plan makes


def _join_times(ing: dict, a: dict, b: dict, fps: float, side: int) -> tuple[list[float], list[float]]:
    """Where to read up to ``side`` output frames on each side of the cut from piece ``a`` to ``b``, nearest the cut first
    (file seconds). The render shows the recording's frame that is on at a time, and a read takes the first frame at or after
    its time: so ask one frame of the recording earlier, less a hair for the rounded times. Else a video made at another rate
    than its recording reads the frame behind the cut."""
    off, back = video_offset_s(ing, "main"), 1 / float(ing.get("fps") or fps) - 0.002
    na, nb = (max(1, min(side, round((float(p["src1"]) - float(p["src0"])) * fps))) for p in (a, b))
    before = [max(float(a["src0"]), float(a["src1"]) - (i + 1) / fps) + off - back for i in range(na)]
    return before, [float(b["src0"]) + i / fps + off - back for i in range(nb)]


def _shown(frames: list[Image.Image | None]) -> list[Image.Image]:
    """The frames that could be read; none where the one next to the cut could not."""
    return [x for x in frames if x is not None] if frames and frames[0] is not None else []


def join_pairs(
    ing: dict, pieces: list[dict], fps: float, src: tuple[int, int], joins: list[int], side: int, d: Path | None = None
) -> Iterator[tuple[int, list[Image.Image], list[Image.Image]]]:
    """``(k, frames before, frames after)`` per join of ``joins``: up to ``side`` frames of the main rush on each side of the
    cut into piece ``k``, nearest the cut first, as the render reads them. All from one decode of the rush."""
    path = Path(str(ing.get("main") or ""))
    if not path.is_file() or not joins:
        return
    times = [_join_times(ing, pieces[k - 1], pieces[k], fps, side) for k in joins]
    frames = iter(_screen_frames(path, [t for both in times for part in both for t in part], src, d, proxy=True))
    for k, both in zip(joins, times):
        before, after = ([next(frames) for _ in part] for part in both)
        yield k, _shown(before), _shown(after)


def join_windows(
    ing: dict, pieces: list[dict], fps: float, src: tuple[int, int], k: int, side: int
) -> tuple[list[Image.Image], list[Image.Image]]:
    """``join_pairs`` for one join, by seeking to it: the same frames, for a few joins of a long recording."""
    path, times = Path(str(ing.get("main") or "")), _join_times(ing, pieces[k - 1], pieces[k], fps, side)
    try:
        before, after = (_shown(list(_screen_frames(path, part, src, proxy=True, near=True))) for part in times)
    except Exception as e:  # noqa: BLE001 - a join that cannot be read is not judged, and the check says so
        log(f"moves: no frames at {times[0][0]:.2f}s ({type(e).__name__})")
        return [], []
    return before, after


def _small(img: Image.Image, mode: str) -> np.ndarray:
    h = max(2, round(img.height * POSE_W / img.width / 2) * 2)
    return np.asarray(img.convert(mode).resize((POSE_W, h), Image.Resampling.BOX))


def join_motion(
    ing: dict,
    pieces: list[dict],
    fps: float,
    src: tuple[int, int],
    screens: set[int],
    d: Path | None = None,
    hands: dict[int, float] | None = None,
    side: int = BLEND_SIDE,
    faces: list[dict] | None = None,
) -> dict[int, float]:
    """``{piece k: change at the cut into k}`` (``rushes.picture.moves.pose_distance``, ``screen_distance`` between two
    screens) for every join of two main-rush pieces of the same kind (both or neither in ``screens``): the last frame
    before the cut against the first after it, so the planner never dissolves across a moved body, covers a big pose
    jump and leaves a screen's invisible cut alone. A frame that cannot be read leaves its join unmeasured. ``hands``
    is filled with ``hand_distance`` over the ``side`` frames each side of a join that is no screen, so that hands which
    move while a dissolve runs count too (#1000); ``faces``: the rush's face track, whose mouth does not. Every join's frames come from one decode (``d``: the folder for it, `_screen_frames`)."""
    joins = [
        k
        for k in range(1, len(pieces))
        if (k - 1 in screens) == (k in screens) and all(str(q.get("rush", "main")) == "main" for q in pieces[k - 1 : k + 1])
    ]
    out: dict[int, float] = {}
    for k, before, after in join_pairs(ing, pieces, fps, src, joins, side if hands is not None else 1, d):
        if not before or not after:
            continue
        distance = M.screen_distance if k in screens else M.pose_distance
        got = distance(_small(before[0], "L"), _small(after[0], "L"))
        if got is not None:
            out[k] = got
        if hands is not None and k not in screens:
            worst = M.hand_distance(*([_small(x, "RGB") for x in side] for side in (before, after)), _faces_at(faces, pieces, k))
            if worst is not None:
                hands[k] = worst
    return out


def _faces_at(track: list[dict] | None, pieces: list[dict], k: int) -> list[list[float]]:
    """The face boxes just before and just after the cut into piece ``k``."""
    at = (float(pieces[k - 1]["src1"]), float(pieces[k]["src0"]))
    near = [s for t in at for s in track or [] if abs(float(s["t"]) - t) <= M.SOFT_EDGE_S and s.get("box")]
    return [list(s["box"]) for s in near]


def blend_check(
    ing: dict, pieces: list[dict], fps: float, src: tuple[int, int], dissolves: list[dict], faces: list[dict],
    screens: Collection[int] = (),
) -> list[dict]:  # fmt: skip
    """The dissolves between two views of the speaker (``M.person_on_both_sides``) whose hands, arms or body are not in the
    same place in the frames they mix: ``{f, out, hands, pose}``, or ``{f, unread}`` where the frames cannot be read,
    measured in the recording and not taken from the plan (qa ``moves_soft_pose``). ``faces``: the rush's face track;
    ``screens``: the pieces that show a screen."""
    if not Path(str(ing.get("main") or "")).is_file():
        return []

    def look(d: dict) -> dict | None:
        k = int(d["piece"])
        before, after = join_windows(ing, pieces, fps, src, k, max(1, int(d.get("frames") or 2) // 2))
        if not before or not after:
            return {"f": int(d["f"]), "unread": True}
        hands = M.hand_distance(*([_small(x, "RGB") for x in part] for part in (before, after)), _faces_at(faces, pieces, k))
        pose = M.pose_distance(_small(before[0], "L"), _small(after[0], "L"))
        if (hands or 0.0) < M.HAND_MATCH and (pose or 0.0) <= M.POSE_MATCH:
            return None
        return {"f": int(d["f"]), "out": d.get("out0"), "hands": hands, "pose": pose}

    mine = [
        d
        for d in dissolves
        if 0 < int(d.get("piece") or 0) < len(pieces) and M.person_on_both_sides(pieces, faces, int(d["piece"]), screens)
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted((b for b in pool.map(look, mine) if b), key=lambda b: b["f"])


REGION_FPS = 4.0  # region events (#412): each piece is sampled this often, in gray, REGION_W wide
REGION_W = 160
REGION_SHARE = (0.002, 0.2)  # a frame change over this share range is a local event (more is a pan, a cut or a fade)


def _gray_filter(fps: float, width: int, src: tuple[int, int]) -> tuple[str, int]:
    h = max(2, round(src[1] * width / max(1, src[0]) / 2) * 2)
    return f"fps={fps:g},scale={width}:{h}:flags=area,format=gray", h


def _gray_frames(path: Path, t0: float, dur: float, fps: float, width: int, src: tuple[int, int]) -> list[np.ndarray]:
    """Small gray frames of ``path`` from ``t0`` (seconds, file time) for ``dur`` seconds at ``fps``: one ffmpeg run."""
    vf, h = _gray_filter(fps, width, src)
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t0):.6f}", "-t", f"{dur:.6f}", "-i", path, "-map", "0:v:0", "-an"]
    try:
        raw = run([*cmd, "-vf", vf, "-f", "rawvideo", "-"], capture_output=True).stdout
    except Exception as e:  # noqa: BLE001 - a piece that cannot be read has no region events
        log(f"moves: no region events at {t0:.2f}s ({type(e).__name__})")
        return []
    n = len(raw) // (width * h)
    return list(np.frombuffer(raw[: n * width * h], np.uint8).reshape(n, h, width))


def _gray_batch(path: Path, windows: list[tuple[float, float]], src: tuple[int, int]) -> list[list[np.ndarray]]:
    """One decode, with a separate file clock, trim and fps filter per piece. Windows are (file start, duration)."""
    vf, h = _gray_filter(REGION_FPS, REGION_W, src)
    first = min(t for t, _ in windows)
    end = max(t + d for t, d in windows)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{first:.6f}", "-t", f"{end - first + 0.25:.6f}", "-i", path]
    graph = [f"[0:v:0]split={len(windows)}" + "".join(f"[i{k}]" for k in range(len(windows)))]
    # Each output can have a different number of samples, including at the end of a recording.
    with tempfile.TemporaryDirectory() as tmp:
        files = [Path(tmp) / f"{k}.gray" for k in range(len(windows))]
        outputs = []
        for k, (t, dur) in enumerate(windows):
            # An input seek rounds to stream ticks. Rounding the difference can move the 4 Hz phase by a tick.
            clock = f"setpts=PTS+round({first:.6f}/TB)-round({t:.6f}/TB)"
            graph.append(f"[i{k}]{clock},trim=start=0:duration={dur:.6f},{vf}[o{k}]")
            outputs += ["-map", f"[o{k}]", "-an", "-threads", "1", "-f", "rawvideo", files[k]]
        run([*cmd, "-filter_complex_threads", "2", "-filter_complex", ";".join(graph), *outputs], capture_output=True)
        return [list(np.frombuffer(p.read_bytes(), np.uint8).reshape(-1, h, REGION_W)) for p in files]


def _region_reads(path: Path, windows: list[tuple[float, float]], src: tuple[int, int]) -> Iterator[list[np.ndarray]]:
    """Group nearby requests in edit order. Bound the number of filter branches and the temporary gray data."""
    pos = 0
    while pos < len(windows):
        first, dur = windows[pos]
        end = first + dur
        stop = pos + 1
        while stop < min(len(windows), pos + 8):
            t, d = windows[stop]
            if t < first or t > end + 1.0 or dur + d > 60.0:
                break
            end, dur = max(end, t + d), dur + d
            stop += 1
        group = windows[pos:stop]
        pos = stop
        if len(group) > 1:
            try:
                yield from _gray_batch(path, group, src)
                continue
            except Exception:  # noqa: BLE001 - retry each piece so one bad read cannot suppress its neighbours
                pass
        for start, duration in group:
            yield _gray_frames(path, start, duration, REGION_FPS, REGION_W, src)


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
    eligible = []
    for k, p in enumerate(pieces):
        a, b = float(p["src0"]), float(p["src1"])
        if k in skip or str(p.get("rush", "main")) != "main" or b - a < 1.0:
            continue
        eligible.append((a, b - a))
    windows = [(max(0.0, a + off), dur) for a, dur in eligible]
    out: list[dict] = []
    for (a, _), frames in zip(eligible, _region_reads(path, windows, src), strict=True):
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


def _screen_move(piece: dict, k: int, f0: int, f1: int, a: dict, b: dict, ease: str, head: float) -> dict:
    """One ``screen-reframe`` record from the view ``a`` to the view ``b`` (``{zoom, centre, reason, score}``)."""
    fps = (int(piece["f1"]) - int(piece["f0"])) / max(1e-9, float(piece["out1"]) - float(piece["out0"]))
    s0, s1 = float(a["zoom"]), float(b["zoom"])
    src0 = float(piece["src0"]) + (f0 - int(piece["f0"])) / fps
    move = {
        "kind": "screen-reframe",
        "piece": k,
        "out0": round(float(piece["out0"]) + (f0 - int(piece["f0"])) / fps, 6),
        "out1": round(float(piece["out0"]) + (f1 - int(piece["f0"])) / fps, 6),
        "f0": int(f0),
        "f1": int(f1),
        "scale0": round(s0, 6),
        "scale1": round(s1, 6),
        "centre": [[round(float(v), 6) for v in a["centre"]], [round(float(v), 6) for v in b["centre"]]],
        "ease": ease,
        "reason": str(b.get("reason") or "back to the whole screen"),
        "score": round(float(b.get("score", 0.0)), 3),
        "upscale": round(max(s0, s1) / max(1e-9, head), 6),
        "rush": str(piece.get("rush", "main")),
        "src0": round(src0, 6),
        "key": ["screen-reframe", str(piece.get("rush", "main")), ms(src0)],
        "_ord": [int(f0)],
    }
    move["rev"] = rev_of([move["scale0"], move["scale1"], move["ease"], f1 - f0, move["centre"]])
    return move


def _is_whole(t: dict) -> bool:
    return abs(float(t["zoom"]) - 1.0) < 1e-6 and max(abs(float(v) - 0.5) for v in t["centre"]) < 1e-6


def _same_view(a: dict, b: dict) -> bool:
    return a["zoom"] == b["zoom"] and list(a["centre"]) == list(b["centre"])


def _moves_for_targets(
    pieces: list[dict], targets: list[dict], head: float, fps: float, shown: list[dict] | None = None
) -> list[dict]:
    """Static holds joined by eased moves, from the views ``targets`` (``{piece, f, zoom, centre}``, each held from
    its frame ``f`` on). The whole screen needs no move: the picture stays as recorded. A view that changes at a cut
    between two screen pieces eases in after the cut when the piece has room, so the cut itself never jumps. ``shown``
    (when given) gets, per move, the target it holds or eases to."""
    out: list[dict] = []
    tags: list[dict] = []

    def add(m: dict, t: dict, hold: bool) -> None:
        if t.get("review"):
            m["reason"] += f"; {t['review']}"
            m["rev"] = rev_of([m["scale0"], m["scale1"], m["ease"], m["f1"] - m["f0"], m["centre"]])
        if hold and t.get("fill") is not None:
            m["fill"] = t["fill"]  # the share of the held view that holds content (#484: qa notices a sparse long hold)
        out.append(m)
        tags.append(t)

    ease_n = max(2, round(SCREEN_TRANSITION_S * fps))
    before: dict | None = None  # the view the piece before ends on, when it is a screen too
    for k, p in enumerate(pieces):
        pts = sorted((t for t in targets if int(t["piece"]) == k), key=lambda t: t["f"])
        if not pts:
            before = None
            continue
        f0, f1 = int(p["f0"]), int(p["f1"])
        cur_f, cur = f0, pts[0]
        rest = [(int(t["f"]), t) for t in pts[1:]]
        if (
            before is not None
            and not (before.get("review") or cur.get("review"))  # a review choice changes its own view, no other move
            and not _same_view(before, cur)
            and f1 - f0 >= 2 * ease_n
        ):
            rest.insert(0, (f0 + ease_n // 2, cur))
            cur = before
        for f, nxt in rest:
            if _same_view(cur, nxt):
                continue
            n = max(2, min(ease_n, 2 * (f - cur_f), 2 * (f1 - f)))
            a = max(cur_f, f - n // 2)
            b = min(f1, a + n)
            if a > cur_f and not _is_whole(cur):
                add(_screen_move(p, k, cur_f, a, cur, cur, "hold", head), cur, True)
            if b > a:
                add(_screen_move(p, k, a, b, cur, nxt, "ease-in-out", head), nxt, False)
            cur_f, cur = b, nxt
        if f1 > cur_f and not _is_whole(cur):
            add(_screen_move(p, k, cur_f, f1, cur, cur, "hold", head), cur, True)
        before = cur
    assign_ids(out, lambda _m: "move")
    for m in out:
        m.pop("_ord", None)
    if shown is not None:
        shown[:] = tags
    return out


def _review_targets(
    pieces: list[dict], targets: list[dict], moves: list[dict], shown: list[dict], edits: list[dict], max_zoom: float
) -> list[dict]:
    """Apply edits.json ``moves`` review decisions on ``screen-reframe`` moves (#469) to the targets they show, in place:
    a veto leaves that target's view out (the source as recorded), a framing gives it the reviewer's scale (1 to
    ``max_zoom``) and centre (the crop kept inside the picture). A framing at a moment that has no move, on a screen
    that stays whole, is a close-up the reviewer asks for: it is held from there to the next view or the piece's end.
    Returns one record per vetoed view."""
    reviewed = [v for v in edits if v.get("kind") == "screen-reframe"]
    vetoed = []
    max_zoom = max(1.0, max_zoom)

    def frame(t: dict, v: dict) -> None:
        s = min(max(1.0, float(v.get("scale", t["zoom"]))), max_zoom)
        c = clamp_centre(tuple(float(x) for x in v.get("centre", t["centre"])), s)
        t.update(zoom=round(s, 6), centre=[round(c[0], 6), round(c[1], 6)], review="framed in review")
        for key in ("fill", "cut_text"):  # measured on the planned view, not the reviewer's
            t.pop(key, None)

    def held(t: dict) -> list[dict]:
        """``t`` and the samples after it in its piece that keep the same view: one move shows them all."""
        rest = sorted((o for o in targets if o["piece"] == t["piece"] and o["f"] > t["f"]), key=lambda o: o["f"])
        same = [t]
        for o in rest:
            if not _same_view(t, o):
                break
            same.append(o)
        return same

    framings = [v for v in reviewed if not v.get("hide") and ("centre" in v or "scale" in v)]
    asked = [v for v in framings if not any(abs(float(v["t"]) - float(m["src0"])) < M.VETO_TOL for m in moves)]
    for m, t in zip(moves, shown):
        v = next((v for v in reviewed if abs(float(v["t"]) - float(m["src0"])) < M.VETO_TOL), None)
        if v is None or t.get("review"):
            continue
        if v.get("hide"):
            why = f"vetoed in review ({m['id']})"
            vetoed.append({"piece": int(t["piece"]), "out_t": round(float(t["out"]), 3), "zoom": round(float(t["zoom"]), 4),
                           "centre": [round(float(c), 4) for c in t["centre"]], "reason": why})  # fmt: skip
            for o in held(t):
                o.update(zoom=1.0, centre=[0.5, 0.5], review=why)
        elif v in framings:
            for o in held(t):
                frame(o, v)
    for v in asked:
        k = next((k for k, p in enumerate(pieces) if float(p["src0"]) - M.VETO_TOL <= float(v["t"]) < float(p["src1"])), None)
        views = sorted((t for t in targets if t["piece"] == k), key=lambda t: t["f"])
        if not views:  # not a screen piece
            continue
        p = pieces[int(k)]
        per_s = (int(p["f1"]) - int(p["f0"])) / max(1e-9, float(p["src1"]) - float(p["src0"]))
        f = int(p["f0"]) + max(0, round((float(v["t"]) - float(p["src0"])) * per_s))
        t = next((t for t in views if t["f"] == f), None)
        if t is None:
            t = {**[t for t in views if t["f"] <= f][-1], "f": f, "out": float(p["out0"]) + float(v["t"]) - float(p["src0"])}
            targets.append(t)
        t["reason"] = "closer because the edit asks for it"
        frame(t, v)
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


def _scan_words(lines: list, size: tuple[int, int]) -> list[dict]:
    """The lines the privacy scan read on a frame, as boxes in ``size`` pixels."""
    scales = list(zip("xywh", size * 2, strict=True))
    return [{"text": text, "box": [round(box[key] * scale) for key, scale in scales]} for text, box in lines]


def _spoken_boxes(boxes: list[dict], terms: list[str], size: tuple[int, int]) -> list[list[float]]:
    """The normalised boxes of the words read on the screen that are being said around now."""
    said = {re.sub(r"\W+", "", t).casefold() for t in terms}
    said = {t for t in said if len(t) >= 5}  # "the", "then", "file" are said about anything
    out = []
    for word in boxes:
        read = {re.sub(r"\W+", "", t).casefold() for t in str(word.get("text") or "").split()}  # a word or a whole line
        if read & said:
            x, y, w, h = (float(v) for v in word["box"])
            out.append([x / size[0], y / size[1], w / size[0], h / size[1]])
    return out


def _close_view(
    ctx: Ctx, frame: Image.Image, content: list[int], zoom: float, max_zoom: float, boxes: list[dict], terms: list[str],
    changed: np.ndarray | None, src: tuple[int, int], head: float,
) -> dict:  # fmt: skip
    """The best close-up of one sample at ``zoom`` or a little more, its edges moved off lines of text (#484)."""
    picked = select_readable_region(
        frame,
        content,
        zoom,
        max_zoom,
        output_size=(max(2, round(src[0] / head)), max(2, round(src[1] / head))),
        boxes=boxes,
        terms=terms,
        changed=changed,
        overlay_box=_overlay_box(ctx),
        initial_overlay_box=_overlay_box(ctx, legacy=True),
        aspect=src[0] / max(1, src[1]),
    )
    pw, ph = frame.size
    zoom = min(max_zoom, max(1.0, float(picked["zoom"])))
    centre = clamp_centre(tuple(picked["centre"]), zoom)
    view = _view(frame.size, zoom, centre)
    x, y, w, h = content
    inside = x <= view[0] and y <= view[1] and view[0] + view[2] <= x + w and view[1] + view[3] <= y + h
    snapped = snap_view(frame, view, content if inside else None)
    if snapped != view:
        centre = clamp_centre(((snapped[0] + snapped[2] / 2) / pw, (snapped[1] + snapped[3] / 2) / ph), zoom)
        view = snapped
    keep = ("score", "line_px", "text_height_share", "text_height_method", "warning")
    return {
        **{k: picked[k] for k in keep},
        "zoom": round(zoom, 6),
        "centre": [round(float(v), 6) for v in centre],
        "fill": content_fill(frame, view),
        "cut_text": cut_text(frame, view),
    }


def _settle(pieces: list[dict], rows: list[dict]) -> list[dict]:
    """The samples with their final views (``rushes.screen.calm_views``), settled over each run of neighbouring screen
    pieces, so two moments of one screen never get two almost equal views. Each row holds from its frame ``f`` on."""
    out: list[dict] = []
    stretch: list[dict] = []
    for i, row in enumerate(rows):
        p = pieces[row["piece"]]
        first = i == 0 or rows[i - 1]["piece"] != row["piece"]
        last = i + 1 == len(rows) or rows[i + 1]["piece"] != row["piece"]
        row["t0"] = float(p["out0"]) if first else float(row["out"])
        row["t1"] = float(p["out1"]) if last else float(rows[i + 1]["out"])
        row["f"] = int(p["f0"]) if first else int(row["f"])
        if stretch and row["piece"] - stretch[-1]["piece"] > 1:  # the camera is on in between
            out += calm_views(stretch, min_hold_s=SCREEN_REFLOW_S)
            stretch = []
        stretch.append(row)
    return out + calm_views(stretch, min_hold_s=SCREEN_REFLOW_S)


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
    asked: set[int] = frozenset(),
) -> tuple[dict, list[dict], set[int]]:
    """Analyze the screen rush once and return its artifact body, absolute moves, and screen piece indices. ``edits``:
    the edits.json ``moves`` review decisions; those on ``screen-reframe`` moves veto or re-frame them (#469). ``asked``: pieces the approved
    storyboard moves in on, which get no close-up of their own."""
    mode = str(ctx.p("screen.reframe", "auto"))
    base = {
        "enabled": mode != "off",
        "reframe": mode,
        "crop_chrome": ctx.p("screen.crop_chrome", "auto"),
        "max_zoom": float(ctx.p("screen.max_zoom", 2.5)),
        "source_size": list(src),
        "content_rect": [0, 0, src[0], src[1]],
        "samples": [],
        "segments": [],
        "decisions": [],
        "warnings": [],
        "framing": [],  # the views in order, each with its reason in plain words
        "rejected": [],  # screen views refused at planning time, with the reason (#468: a flat crop)
    }

    path = Path(str(ing.get("main") or ""))
    off = video_offset_s(ing, "main")
    role = main_role(ing, ctx.p("picture.layout", "single"), ctx.p("screen.source", "auto"))
    quality_cap = max(1.0, base["max_zoom"] * min(1.0, src[0] / 3840, src[1] / 2160))
    if src[0] >= HIGH_DPI[0] and src[1] >= HIGH_DPI[1]:  # #485: a small capped upscale past it on high-DPI sources
        quality_cap = max(quality_cap, min(MAX_SCREEN_ZOOM, head * float(ctx.p("screen.max_upscale", 1.3))))
    follow = mode == "follow"
    measure = not follow and quality_cap >= MIN_CLOSE - 1e-9  # the text is read at full size when a close-up could help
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
        if measure:
            native |= proxies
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
                full = decode(path, q["src"] + off, src) if measure else None
                valid.append((q | {"lines": text_lines(full) if full else [], "size": full.size if full else (1, 1)}, frame))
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
                results[pts] = _scan_words(scan_lines[pts], frame.size), "rapidocr"
            else:
                results[pts] = ocr_boxes(frame) if src[0] >= 1280 else ([], "heuristic")
        b, engine = results[pts]
        boxes.append(b)
        engines.append(engine)
    # One recording-wide vote, including the single-frame fallback for a short recording.
    indices = np.linspace(0, len(valid) - 1, min(SCREEN_CHROME_SAMPLES, len(valid))).round().astype(int)
    votes = []
    for i in indices:  # bars do not come and go: a scan reading from a few seconds away names them as well
        near = min(scan_lines, key=lambda t: abs(t - valid[i][0]["src"] - off), default=None)
        if boxes[i] or near is None or abs(near - valid[i][0]["src"] - off) > SCREEN_REFLOW_S:
            votes.append(boxes[i])
        else:
            votes.append(_scan_words(scan_lines[near], valid[i][1].size))
    detected = median_chrome_bounds([valid[i][1] for i in indices], votes)
    pw, ph = valid[0][1].size
    proxy_rect = detected["content"] if base["crop_chrome"] is not False else [0, 0, pw, ph]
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
    aspect = src[0] / max(1, src[1])
    window, why_crop = crop_window([valid[i][1] for i in indices], detected, base["crop_chrome"], aspect)
    base["chrome_crop"] = {"crop": window is not None, "reason": why_crop}
    # The view everything starts from and returns to: the whole screen, or the whole screen without its browser bars.
    rest = {"zoom": 1.0, "centre": [0.5, 0.5], "close": False, "subject": None}
    if window:
        zoom = max(1.0, pw / window[2], ph / window[3])
        rest["zoom"] = round(zoom, 6)
        rest["centre"] = list(clamp_centre(((window[0] + window[2] / 2) / pw, (window[1] + window[3] / 2) / ph), zoom))
    max_zoom = max(rest["zoom"], quality_cap)
    base["zoom_cap"] = round(max_zoom, 6)
    # No close-up is worth it when the recording has too few pixels for one; asked for by name, it goes as far as it can.
    room = max_zoom >= rest["zoom"] * (1.05 if follow else MIN_CLOSE) - 1e-9
    W, H = master_size(ctx)
    shown_h = (src[1] / head) / max(1.0, min(H, W * 9 / 16))  # the picture's height against a full 16:9 view of it
    planned = []
    prev_gray = None
    for (q, frame), b in zip(valid, boxes):
        gray = np.asarray(frame.convert("L"), np.float32)
        changed = None if prev_gray is None else np.clip(np.abs(gray - prev_gray) / 48.0, 0, 1)
        prev_gray = gray
        terms = _terms(words, q["src"])
        lines, size = q.pop("lines"), q.pop("size")
        text = working_text(lines, size, changed=changed, spoken=_spoken_boxes(b, terms, frame.size))
        share = text["letter_share"]
        px = None if share is None else share * shown_h * rest["zoom"] * 1080  # small letters, on a 1080p picture
        small = px is not None and px < SMALL_LETTERS * 1080
        row = {**q, **rest, "ocr_words": len(b), "letter_share": share, "located": text["located"]}
        if window:
            row["fill"] = content_fill(frame, _view(frame.size, rest["zoom"], rest["centre"]))
        if not room:
            row["why"] = "the recording has no spare pixels for a useful close-up"
        elif px is None:
            row["why"] = "no small text was found on it"
        else:
            row["why"] = f"its text is large enough to read (small letters {px:.0f} px high on a 1080p picture)"
        if q["piece"] in asked:
            row["why"] = "the approved storyboard moves in here"
        elif room and (small or follow):
            least = rest["zoom"] * MIN_CLOSE
            wish = rest["zoom"] * CLEAR_LETTERS * 1080 / px if small and px else least
            view = _close_view(ctx, frame, proxy_rect, min(max_zoom, max(least, wish)), max_zoom, b, terms, changed, src, head)
            if view["warning"] and view["warning"] not in base["warnings"]:
                base["warnings"].append(view["warning"])
            if view["fill"] < MIN_FILL:  # empty canvas (#468): never a blank close-up
                base["rejected"].append(
                    {
                        "piece": int(q["piece"]),
                        "out_t": round(q["out"], 3),
                        "zoom": round(view["zoom"], 4),
                        "centre": [round(v, 4) for v in view["centre"]],
                        "fill": view["fill"],
                        "reason": f"flat crop: {view['fill']:.1%} of the view holds content (under {MIN_FILL:.0%}); "
                        "the whole screen instead",
                    }
                )
            elif view["zoom"] >= least - 1e-6 or follow:
                subject = text_subject(text["lines"], size, view["zoom"])
                centre = aim(view["zoom"], view["centre"], subject)
                if centre != list(view["centre"]):
                    view |= {"centre": centre, "fill": content_fill(frame, _view(frame.size, view["zoom"], centre))}
                what = "the text being worked on" if text["located"] else "the text on the screen"
                why = f"{what} is too small to read at normal size (small letters {px or 0:.0f} px high on a 1080p picture)"
                row |= view | {"close": True, "subject": subject, "why": why if small else "screen.reframe = follow asks"}
        planned.append(row)
    planned = _settle(edl["pieces"], planned)
    for t in planned:
        if t["close"]:
            t["reason"] = f"closer ({t['zoom']:.2f}x) because {t['why']}"
        else:
            t["reason"] = why_crop if window else "back to the whole screen"
    shown: list[dict] = []
    moves = _moves_for_targets(edl["pieces"], planned, head, fps, shown)
    if any(v.get("kind") == "screen-reframe" for v in edits or []):  # review decisions on the screen reframes (#469)
        base["rejected"] += _review_targets(edl["pieces"], planned, moves, shown, edits or [], max_zoom)
        moves = _moves_for_targets(edl["pieces"], planned, head, fps)
    planned.sort(key=lambda t: (t["piece"], t["f"]))
    for t in planned:
        view = [round(float(t["zoom"]), 4), [round(float(v), 4) for v in t["centre"]]]
        if base["framing"] and [base["framing"][-1]["zoom"], base["framing"][-1]["centre"]] == view:
            continue
        close = bool(t["close"] or (t.get("review") and not _is_whole(t)))
        why = t["reason"] if close or window else f"the whole screen stays in view and still: {t['why']}"
        base["framing"].append(
            {
                "piece": int(t["piece"]),
                "f": int(t["f"]),
                "view": "close" if close else "whole",
                "zoom": view[0],
                "centre": view[1],
                "reason": why + (f"; {t['review']}" if t.get("review") else ""),
            }
        )
    base["samples"] = [
        {
            "src_t": round(q["src"], 3),
            "out_t": round(q["out"], 3),
            "piece": q["piece"],
            **{k: q.get(k) for k in ("ocr_words", "letter_share", "located", "line_px")},
            **{k: q[k] for k in ("text_height_share", "text_height_method", "fill", "cut_text") if q.get(k) is not None},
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


def _framing_decision(view: dict, moves: list[dict], pieces: list[dict]) -> dict:
    """The agent-mind record of one view of the screen: the whole screen, or a close-up with its move's decision id."""
    p = pieces[int(view["piece"])]
    at = next((m for m in moves if m["piece"] == view["piece"] and m["f1"] > view["f"]), None) if view["zoom"] > 1 else None
    other = {"kind": "screen-reframe"} if view["view"] == "whole" else {"kind": "whole screen"}
    return {
        "subject": f"screen view at {float(p['out0']):.2f} s",
        "candidates": [
            {"scale": 1.0, "score": float(view["view"] == "whole")},
            {"scale": MIN_CLOSE, "score": float(view["view"] == "close")},
        ],
        "criteria": ["the size of the text being worked on", "what the person asked for", "spare pixels in the recording"],
        "scores": [float(view["view"] == "whole"), float(view["view"] == "close")],
        "chosen": {"kind": view["view"], "scale0": view["zoom"], "scale1": view["zoom"]},
        "reason": view["reason"],
        "rejected": [other],
        "confidence": 1.0,
        "decision_id": at["id"] if at else None,
    }


@stage(
    "moves",
    edits=("moves",),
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
    version=9,
    tool="ffmpeg",
)
def moves(ctx: Ctx) -> None:
    """Plan camera moves on the base picture: push-ins, punch-ins at jump cuts, screen close-ups (applied by render)."""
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
        "close_up": float(ctx.p("moves.close_up", 1.0) or 1.0),
        "max_upscale": float(ctx.p("moves.max_upscale", 0) or 0),
        "min_gap_s": float(ctx.p("moves.min_gap_s", 0) or 0) or None,  # 0 = the style's
        "min_salience": float(ctx.p("moves.min_salience", 0) or 0) or None,
        "over_headroom": str(ctx.p("moves.over_headroom", "cap")),
        "headroom": head,
        "vetoes": (_read(ctx, "edits_moves") or {}).get("moves") or [],
        "covered": _covered(ctx),
        "cards": _cards(ctx),
    }
    an = _read(ctx, "analysis") or {}
    main = (an.get("rushes") or {}).get("main") or {}
    faces = main.get("faces") if main.get("face_engine") else None
    cfg["cover_screen_cuts"] = bool(ctx.p("moves.cover_screen_cuts", True))
    cfg["transition_s"] = J.join_s(ctx.p, "layout")
    words, sentences = _read(ctx, "words") or [], _read(ctx, "sentences") or []
    asked = pins.asks(ctx, "moves")
    clock = follow.Clock(edl["pieces"], words, fps)
    if asked:
        cfg["asked_push"] = follow.pushes([a for a in asked if a["key"].endswith("/camera")], clock)
        cfg["asked_still"] = follow.stills([a for a in asked if a["key"].endswith("/still")], clock)
        cfg["asked_dissolve"] = follow.dissolves([a for a in asked if a["key"].endswith("/join")], clock)
        cfg["vetoes"] = M.name_edits(
            cfg["vetoes"], {"push-in": cfg["asked_push"], "dissolve": cfg["asked_dissolve"]}, edl["pieces"]
        )
        cfg["asked_frames"] = max(M.DISSOLVE_FRAMES, round((J.join_s(ctx.p, "layout") or 0.25) * fps))
    screen_doc, screen_moves, screen_pieces = screen_plan(ctx, ing, edl, an, words, head, src, fps, edits=cfg["vetoes"],
                                                         asked=set((cfg.get("asked_push") or {}).values()) if style != "off" else set())  # fmt: skip
    for k in sorted(set((cfg.get("asked_push") or {}).values()) & screen_pieces) if style != "off" else []:
        held = [m for m in screen_moves if m["piece"] == k]  # the screen without its browser bars, where they are cut off
        cfg.setdefault("asked_view", {})[k] = (float(held[-1]["scale1"]), held[-1]["centre"][-1]) if held else (1.0, (0.5, 0.5))
    cfg["screen_main"] = bool(screen_pieces)
    cfg["screen_pieces"] = sorted(screen_pieces)
    if style != "off" and M.STYLES[style].region > 1.0:  # region punch-ins on what happens on screen (#412)
        cfg["source_size"] = list(src)
        faced = {k for k, p in enumerate(edl["pieces"]) if faces and M._face(faces, float(p["src0"]), float(p["src1"]))[0]}
        cfg["region_events"] = region_events(ing, edl["pieces"], set(screen_pieces) | faced, src)  # no face, no screen
    if faces is not None or screen_pieces:  # what moves at each cut picks cut, dissolve or punch-in (#695)
        cfg["join_hands"] = {}
        side = max(BLEND_SIDE, int(cfg.get("asked_frames") or 0) // 2)
        cfg["join_motion"] = join_motion(
            ing, edl["pieces"], fps, src, set(screen_pieces), ctx.w("moves_frames"), cfg["join_hands"], side, faces
        )
    sal = _read(ctx, "salience")
    pro = (
        delivery(ctx, sentences, words)
        if style != "off" and faces is not None and (sal is not None or M.STYLES[style].region > 1)
        else None
    )
    plan = M.plan(
        edl["pieces"],
        words,
        faces,
        fps,
        cfg
        | {"screen_views": [[int(m["f0"]), int(m["f1"]), int(m["piece"])] for m in screen_moves]},  # qa measures no step there
        chapters=edl.get("chapters") or [],
        flags=_read(ctx, "flags") or {},
        sentences=sentences,
        cut_sids=edl.get("cut_sentences") or [],
        salience=(sal or {}).get("sentences") if sal is not None else None,
        prosody=pro,
        _compiled=True,
        screen_moves=screen_moves,
    )
    pushed = {m["piece"] for m in plan.moves if m["piece"] in (cfg.get("asked_view") or {})}
    screen_moves = [m for m in screen_moves if m["piece"] not in pushed]
    screen_doc["segments"] = [g for g in screen_doc["segments"] if g["piece"] not in pushed]
    if screen_moves:
        plan.moves += screen_moves
        plan.moves.sort(key=lambda m: (int(m["f0"]), int(m["f1"]), str(m["kind"])))
    plan.warnings.extend(screen_doc.get("warnings") or [])
    for r in screen_doc.get("rejected") or []:  # refused screen views (a flat crop, a review veto) are decisions too
        plan.considered.append(M._skip(edl["pieces"][int(r["piece"])], "screen-reframe", f"{r['reason']} at {r['out_t']:.2f} s"))
    for v in screen_doc.get("framing") or []:  # why the screen is shown the way it is, in plain words
        plan.considered.append(_framing_decision(v, screen_moves, edl["pieces"]))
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
    pins.record(ctx, "moves", asked, plan.odd)
    kinds = {}
    for m in plan.moves:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    log(
        f"moves ({style}): {len(plan.moves)} move(s) {kinds or ''}, headroom {head:.2f}x, "
        f"{sum(c['exempt'] is None for c in plan.cuts)}/{len(plan.cuts)} jump cuts covered"
        + (f"; {'; '.join(plan.warnings)}" if plan.warnings else "")
    )
