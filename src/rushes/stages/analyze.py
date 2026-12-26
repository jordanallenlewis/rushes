"""analyze: per rush with picture, a face track and screen activity, shared by later stages (DESIGN 10.2).

One decode of each rush makes a low-rate proxy (``[analyze] fps`` frames per second, at most ``width`` px wide); the
``face`` port runs on it, and the same proxy at half width gives screen activity (mean absolute luma difference between
samples, 0..1) per second and hard cuts (refined to the source frame; where ``ingest.clips`` joined recordings, the
known joins as well, whatever the picture says). The same decode writes every source frame as a
tiny grey picture, on which ``rushes.damage`` finds black and banded frames: they are listed under ``damaged`` and left
out of the activity, the cuts and the light samples. Everything is in **Take time**
(rush time minus the rush's sync offset from ingest).

The face track follows the largest face per sample, median-filtered over about one second that never crosses a scene
cut: a sample counts as having a face when most of its window does (one missed detection inside a run is bridged, one
isolated hit is dropped); the window's boxes are gated to one face (two people seen in turn are never averaged) and
its box, score, yaw and pitch are their per-value medians. With ``face.engine = "auto"`` and no face engine available
(the ``face`` extra or its model missing) the rush gets an empty track and ``face_reason`` says why and how to fix it;
an engine named explicitly that cannot run fails the stage with that fix.

Writes ``work/analysis.json`` (``rushes.analysis/1``). Informational: no gates; ``face_stats`` and ``frontal`` give
coverage numbers. Consumers: plan (face share), matte (skip pieces without a face), camoverlay (framing, corners),
captions (placement), thumbnails (frame picking), shorts (reframe).

Invariants:
- Face tracking must not smooth across a scene cut. Test: tests/test_analyze.py::test_track_window_stops_at_scene_cuts
- Damaged source frames are no scenes, no activity and no light samples. Test: tests/test_damage.py::test_analyze_records_black_and_banded_frames
- The expected sample count follows ffmpeg's clock in rational arithmetic, at every frame rate. Test: tests/test_analyze.py::test_every_length_and_start_passes_the_sample_count_check
- Reject a proxy that contains too few samples even if encoding succeeded. Test: tests/test_analyze.py::test_proxy_validation_rejects_successful_truncated_output
- A damaged place inside a recording costs its own pictures, never the edit. Test: tests/test_hard_pictures.py::test_a_recording_with_a_damaged_place_inside_is_used
"""

from __future__ import annotations

import json
import os  # noqa: F401 - compatibility for callers/tests that patch analyze.os.cpu_count
import re
import shutil
import subprocess
import threading
from collections.abc import Collection, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from fractions import Fraction
from pathlib import Path
from typing import Callable

import numpy as np

from .. import damage, ffprogress
from ..artifacts import read_artifact, write_artifact
from ..cache import code_fingerprint, hashes_memo, read_text_shared, rush_hash
from ..contract import RushesError
from ..engines.face import FaceReq, decode, display_size, missing_models, proxy_size, unavailable_reason
from ..events import relay
from ..exposure_match import samples
from ..hardware import max_memory_gb, workers_for
from ..media import cfr_filter, detect_vfr, edit_fps, fps_of, fps_rational, probe, video_stream
from ..models import degraded
from ..pipeline import Ctx, StageFailed, stage, tool_fingerprint
from ..timeline import video_offset_s
from ..util import jsave, log, run, vhash

ROLES = ("main", "cam")
# Frontal: nose within this share of the half eye span from the eyes' midpoint, and the pitch proxy within its bound.
YAW_FRONTAL = 0.35
PITCH_FRONTAL = 0.5
# Hard cut: the luma difference between two samples is at least SCENE_MIN (0..1) and SCENE_RATIO times the median
# difference of the samples around it (so steady motion such as scrolling is not a cut).
SCENE_MIN = 0.08
SCENE_RATIO = 3.0
SCENE_CONTEXT = 5  # samples on each side for that median
# Two boxes in one track window are the same face when their centres are within GATE x the larger box side.
GATE = 0.5
ANALYZE_JOB_MEMORY_GB = 2.0  # one source decoder plus its scaled frames and FFmpeg buffers
FFMPEG_THREADS = 1  # concurrency is controlled at stage level, not multiplied inside each FFmpeg process
ROLE_CACHE = "analyze-roles"
DECODE_TAIL_GRACE_S = 0.25  # do not restart a peer that is completing on the same progress-poll interval


class _RestartDecode(Exception):
    pass


def _inputs(ctx: Ctx) -> list[Path]:
    f = ctx.w("ingest.json")
    paths = [f]
    try:
        ing = json.loads(read_text_shared(f))
    except (OSError, ValueError):
        return paths
    return paths + [Path(ing[r]) for r in ROLES if ing.get(r) and Path(ing[r]).is_file()]


# ------------------------------------------------------------------------------------------------- face track
def _window(fps: float) -> int:
    return max(1, int(round(fps))) | 1  # odd, about one second


def _centre(b) -> np.ndarray:  # noqa: ANN001
    return np.array([b[0] + b[2] / 2, b[1] + b[3] / 2])


def same_face(a, b) -> bool:  # noqa: ANN001
    """Two boxes are the same face when their centres are closer than half the larger box side."""
    return float(np.linalg.norm(_centre(a) - _centre(b))) <= GATE * max(a[2], a[3], b[2], b[3])


def _scene_bounds(n: int, cuts: list[int]) -> list[tuple[int, int]]:
    """Per sample: [start, end) of the scene it belongs to (a cut index starts a new scene)."""
    edges = [0, *sorted(c for c in set(cuts) if 0 < c < n), n]
    out: list[tuple[int, int]] = []
    for a, b in zip(edges, edges[1:]):
        out += [(a, b)] * (b - a)
    return out


def build_track(rows: list[dict], fps: float, cuts: list[int] | None = None) -> list[dict]:
    """Median-filtered track of the largest face: one entry per sample, ``box`` None where there is no face.

    The window (about one second) never crosses a scene cut. A sample has a face when most of its window does. The
    window's boxes are gated to one face before the median: the anchor is the box that the most other boxes in the
    window agree with (`same_face`), ties to the one nearest in time, so two people seen in turn are never averaged.
    """
    k = _window(fps) // 2
    prim = []
    for r in rows:
        b = r["boxes"][0] if r.get("boxes") else None
        prim.append(None if b is None else (b, r.get("yaw"), r.get("pitch")))
    bounds = _scene_bounds(len(rows), cuts or [])
    out = []
    for i, r in enumerate(rows):
        lo, hi = bounds[i]
        idx = range(max(lo, i - k), min(hi, i + k + 1))
        hits = [(j, prim[j]) for j in idx if prim[j] is not None]
        n = int(r.get("n", len(r.get("boxes") or [])))
        if 2 * len(hits) <= len(idx):
            out.append({"t": r["t"], "box": None, "score": None, "yaw": None, "pitch": None, "frontal": False, "n": n})
            continue
        support = [sum(same_face(h[0], o[0]) for _, o in hits) for _, h in hits]
        best = max(range(len(hits)), key=lambda q: (support[q], -abs(hits[q][0] - i)))
        anchor = hits[best][1][0]
        hits = [(j, h) for j, h in hits if same_face(anchor, h[0])]
        box = np.median(np.array([h[0][:4] for _, h in hits], float), axis=0)
        score = float(np.median([h[0][4] for _, h in hits]))
        yaws = [h[1] for _, h in hits if h[1] is not None]
        pitches = [h[2] for _, h in hits if h[2] is not None]
        yaw = round(float(np.median(yaws)), 4) if yaws else None
        pitch = round(float(np.median(pitches)), 4) if pitches else None
        frontal = yaw is not None and pitch is not None and abs(yaw) <= YAW_FRONTAL and abs(pitch) <= PITCH_FRONTAL
        out.append(
            {
                "t": r["t"],
                "box": [round(float(v), 5) for v in box],
                "score": round(score, 4),
                "yaw": yaw,
                "pitch": pitch,
                "frontal": bool(frontal),
                "n": n,
            }
        )
    return out


def face_stats(rows: list[dict], track: list[dict]) -> dict:
    """Coverage: raw detection share, track share, median box and how much the track's centre moves per sample."""
    n = len(track)
    have = [s for s in track if s["box"]]
    med = [round(float(v), 5) for v in np.median(np.array([s["box"] for s in have]), axis=0)] if have else None
    moves = [
        float(np.linalg.norm(_centre(b["box"]) - _centre(a["box"]))) for a, b in zip(track, track[1:]) if a["box"] and b["box"]
    ]
    return {
        "samples": n,
        "found": round(sum(bool(r["boxes"]) for r in rows) / n, 4) if n else 0.0,
        "present": round(len(have) / n, 4) if n else 0.0,
        "median_box": med,
        "jitter": round(float(np.median(moves)), 5) if moves else None,
    }


def read_rows(path: Path) -> list[dict]:
    """Stream the engine's JSONL, keeping only what the track needs (the largest face, its pose, the face count)."""
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                b = r.get("boxes") or []
                rows.append({"t": r["t"], "boxes": b[:1], "yaw": r.get("yaw"), "pitch": r.get("pitch"), "n": len(b)})
    return rows


# ------------------------------------------------------------------------------------------------- activity
def frame_diffs(frames, skip: frozenset[int] | set[int] = frozenset()) -> np.ndarray:  # noqa: ANN001
    """Mean absolute luma difference to the previous frame, 0..1 (0 for the first frame). ``skip``: indices of damaged
    frames; they read 0 and the next frame is compared with the one before them."""
    out, prev = [], None
    for i, g in enumerate(frames):
        if i in skip:
            out.append(0.0)
            continue
        f = g.astype(np.int16)
        out.append(0.0 if prev is None else float(np.abs(f - prev).mean()) / 255.0)
        prev = f
    return np.array(out, float)


def activity_per_second(diffs: np.ndarray, fps: float) -> list[float]:
    """Mean sample difference within each whole second of the rush (a sample's difference belongs to its own time)."""
    if not len(diffs):
        return []
    secs = (np.arange(len(diffs)) / fps).astype(int)
    n = int(secs[-1]) + 1
    tot = np.bincount(secs, weights=diffs, minlength=n)
    cnt = np.bincount(secs, minlength=n)
    return [round(float(v), 5) for v in np.divide(tot, np.maximum(cnt, 1))]


def cut_samples(diffs: np.ndarray) -> list[int]:
    """Sample indices that start a new scene (hard cuts)."""
    cuts = []
    for i in range(1, len(diffs)):
        ctxv = np.concatenate([diffs[max(1, i - SCENE_CONTEXT) : i], diffs[i + 1 : i + 1 + SCENE_CONTEXT]])
        base = float(np.median(ctxv)) if len(ctxv) else 0.0
        if diffs[i] >= SCENE_MIN and diffs[i] >= SCENE_RATIO * base:
            cuts.append(i)
    return cuts


def join_samples(joins: Sequence[float], fps: float, first: int, n: int) -> dict[int, float]:
    """``{sample index: time}`` of the first sample each joined recording gives (``ingest.clips``): the fps filter rounds
    a picture's time to its grid, so the recording that starts at ``t`` first shows in sample ``near(t * fps)``."""
    return {k: t for t in joins if 0 < (k := damage.near(Fraction(t) * fps_rational(fps)) - first) < n}


def with_joins(cuts: list[int], joins: Collection[int]) -> list[int]:
    """The detected cuts and the known joins of the take, in order; a detected cut beside a join is that join."""
    return sorted({c for c in cuts if not any(abs(c - j) <= 1 for j in joins)} | set(joins))


def _thread_caps(threads: int | tuple[int, int, int]) -> tuple[int, int, int]:
    if isinstance(threads, tuple):
        return tuple(max(1, int(n)) for n in threads)
    n = max(1, int(threads))
    return n, n, n


def _ffmpeg(
    cmd: list, *, slots: threading.Semaphore | None = None, threads: int | tuple[int, int, int] = FFMPEG_THREADS
) -> bytes:
    if slots is not None:
        slots.acquire()
    try:
        dec, filt, enc = _thread_caps(threads)
        body = [*map(str, cmd[:-1]), "-threads", str(enc), str(cmd[-1])]
        return run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-threads",
                str(dec),
                "-filter_threads",
                str(filt),
                *body,
            ],
            capture_output=True,
        ).stdout
    except subprocess.CalledProcessError as e:
        err = (e.stderr or b"").decode(errors="replace").strip()[-400:]
        raise StageFailed(
            f"ffmpeg failed in analyze: {err}",
            fix="check that the rush plays; re-run ingest",
            detail="Check that the main recording plays and shows a picture.",
        ) from e
    finally:
        if slots is not None:
            slots.release()


STORED_AHEAD_S = 20.0  # ffprobe ends at the first picture behind the end; one shown seconds later can be stored before others


def picture_before(rush: Path, t: float) -> float:
    """When the picture on screen at ``t`` came up, in a file whose pictures come at uneven times. Both count from the
    file's start. It is found however long it stood still."""
    zero, first = float((probe(rush).get("format") or {}).get("start_time") or 0.0), 0.0
    for back in (0.0, 10.0, 100.0, t):  # ffprobe goes to the nearest key frame, which can lie behind ``t``
        part = f"{zero + max(0.0, t - back):.6f}%{zero + t + STORED_AHEAD_S:.6f}"
        cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", part]
        cmd += ["-show_entries", "packet=pts_time", "-of", "csv=p=0", str(rush)]
        said = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False).stdout
        times = [float(x) - zero for x in (ln.strip().strip(",") for ln in said.splitlines()) if re.fullmatch(r"-?[\d.]+", x)]
        if there := [x for x in times if x <= t + 1e-6]:
            return max(there)
        first = max(0.0, min(times, default=0.0))
    return first


def cut_span(i: int, fps: float) -> tuple[float, float]:
    """The source times a cut between samples ``i - 1`` and ``i`` can lie in. The proxy's ``fps`` filter rounds to the
    nearest sample, so sample ``k`` holds a source frame from anywhere in ``[(k - 0.5) / fps, (k + 0.5) / fps)``: the
    change lies between the earliest frame sample ``i - 1`` can hold and the latest sample ``i`` can. The plain
    ``[(i - 1) / fps, i / fps]`` misses a cut in the last half sample, and the refine then picks a frame of the old shot
    (the next shot's frames enter the pieces that end, or start, on that cut)."""
    return max(0.0, (i - 1.5) / fps), (i + 0.5) / fps


def refine_cut(
    rush: Path,
    t0: float,
    t1: float,
    src_fps: float,
    size: tuple[int, int],
    slots: threading.Semaphore | None = None,
    threads: int | tuple[int, int, int] = FFMPEG_THREADS,
    even: bool = True,
) -> tuple[int, float]:
    """The source frame where the picture changes most between sample times ``t0`` and ``t1``: (frame index, diff).

    Times count from the rush's first frame (ffmpeg's input seek adds the stream start). Decodes only that stretch (an
    accurate input seek to one frame before ``t0``) at 160 px, grey. ``size`` is the rush's display size. ``even`` False:
    the file's own frames do not lie on the grid of ``src_fps`` (a rate that varies, or a very slow one), so they are put
    on it as every later step does, from the picture that is on screen at ``t0``."""
    f0 = max(0, int(np.floor(t0 * src_fps)) - 1)
    f1 = int(np.ceil(t1 * src_fps)) + 1
    w, h = proxy_size(size, 160)
    vf = f"scale={w}:{h}:flags=area,format=gray"
    if even:
        ss = max(0.0, (f0 - 0.25) / src_fps)
    else:
        up = max(0, int(np.floor(picture_before(rush, f0 / src_fps) * src_fps)))
        ss = max(0.0, up / src_fps - 1e-4)
        # a slide can stand for an hour: only the frames around the cut leave the filter
        vf = f"{cfr_filter(src_fps)}:start_time=0,trim=start_frame={f0 - up},setpts=PTS-STARTPTS,{vf}"
    cmd = ["-ss", f"{ss:.6f}", "-i", rush, "-map", "0:v:0", "-an", "-vf", vf, "-frames:v", f1 - f0 + 1, "-f", "rawvideo", "-"]
    raw = _ffmpeg(cmd, slots=slots, threads=threads)
    n = len(raw) // (w * h)
    if n < 2:
        return int(round(t1 * src_fps)), 0.0
    d = frame_diffs(np.frombuffer(raw[: n * w * h], np.uint8).reshape(n, h, w))
    k = int(np.argmax(d[1:])) + 1
    return f0 + k, float(d[k])


# ------------------------------------------------------------------------------------------------- the stage
def _select_face(ctx: Ctx):  # noqa: ANN202
    """(bound engine, None) or (None, reason).

    Under ``face.engine = "auto"`` a machine without any face engine gets a recorded reason, not a failure. An engine
    named explicitly that cannot run fails the stage with the fix; profile errors always fail."""
    try:
        return ctx.engines.select("face"), None
    except RushesError as e:
        if e.kind not in ("engine_unavailable", "unavailable", "missing_tool"):
            raise
        choice = ctx.p("face.engine", "auto") or "auto"
        if choice != "auto":
            e.fix = unavailable_reason(choice) or e.fix
            raise
        return None, unavailable_reason()


def decoders(accel: str, rotated: bool = False, pix_fmt: str | None = "yuv420p", color_range: str | None = None) -> list[str]:
    """The analysis proxy always uses the software decoder.

    Hardware decoders and scalers do not promise the same rounding, range conversion, or corrupt-frame behaviour.
    Analysis decisions sit close to face and cut thresholds, so one explicit CPU path is part of their identity.
    The arguments stay visible here because they document that accel, rotation, depth and range do not alter it.
    """
    del accel, rotated, pix_fmt, color_range
    return ["cpu"]


def proxy_args(
    rush: Path,
    out: Path,
    fps: float,
    size: tuple[int, int],
    dec: str,
    threads: int | tuple[int, int, int] = FFMPEG_THREADS,
    src_fps: float | None = None,
    past_errors: bool = False,
) -> list[str]:
    """The deterministic software proxy command with explicit full-range normalization and area scaling. ``past_errors``:
    go on behind a place in the file that does not decode, as every player does.

    With ``src_fps`` the same decode also writes every source frame, tiny and grey, to `grey_file` (`rushes.damage`)."""
    if dec != "cpu":
        raise ValueError(f"analysis decoder must be cpu, got {dec}")
    w, h = size
    r = fps_rational(fps)
    dec_threads, filter_threads, encode_threads = _thread_caps(threads)
    rate = f"fps={r.numerator}/{r.denominator}"
    vf = f"{rate},scale={w}:{h}:in_range=auto:out_range=full:flags=area,format=yuvj420p"
    head = [
        "ffmpeg",
        "-v",
        "error",
        *([] if past_errors else ["-xerror"]),
        "-nostdin",
        "-y",
        "-threads",
        str(dec_threads),
        "-i",
        str(rush),
        "-map",
        "0:v:0",
        "-an",
        "-filter_threads",
        str(filter_threads),
        "-vf",
        vf,
    ]
    args = [*head, "-c:v", "mjpeg", "-q:v", "2", "-threads", str(encode_threads), str(out)]
    if src_fps is None:
        return args
    tiny = f"{cfr_filter(src_fps)},scale={damage.WIDTH}:{damage.HEIGHT}:in_range=auto:out_range=full:flags=area,format=gray"
    grey = ["-map", "0:v:0", "-an", "-filter_threads", str(filter_threads), "-vf", tiny, "-fps_mode", "passthrough"]
    return [*args, *grey, "-f", "rawvideo", str(grey_file(out))]


def grey_file(proxy: Path) -> Path:
    """Every source frame as `damage.WIDTH` x `damage.HEIGHT` grey bytes (about 0.6 GB for an hour at 30 fps), beside the
    proxy while the stage runs."""
    return proxy.with_suffix(".gray")


def validate_proxy(path: Path, *, expected_samples: int | range, fps: float) -> None:
    """Reject a successful FFmpeg run that omitted samples or produced a broken sample timeline. ``expected_samples``: the
    count, or every count a whole decode can give (`sample_range`)."""
    allowed = expected_samples if isinstance(expected_samples, range) else range(expected_samples, expected_samples + 1)
    try:
        r = run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "packet=pts_time",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        pts = [float(line.strip().strip(",")) for line in r.stdout.splitlines() if line.strip().strip(",")]
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        raise StageFailed(
            f"ffmpeg produced an invalid analyze proxy ({e})",
            fix="check that the rush plays; re-run ingest",
            detail="Check that the main recording plays and shows a picture.",
        ) from e
    if len(pts) not in allowed:
        wanted = " or ".join(map(str, allowed))
        raise StageFailed(
            f"ffmpeg produced {len(pts)} analyze samples; expected {wanted}",
            fix="check the rush for corrupt frames; re-run ingest",
            detail="Check that the main recording plays and shows a picture.",
        )
    step = 1.0 / fps
    start = pts[0] if pts else 0.0
    tolerance = max(0.002, step / 50)
    if any(abs((t - start) - i * step) > tolerance for i, t in enumerate(pts)):
        raise StageFailed(
            "ffmpeg produced irregular analyze sample timestamps",
            fix="check that the rush plays; re-run ingest",
            detail="Check that the main recording plays and shows a picture.",
        )


def _proxy(
    ctx: Ctx,
    rush: Path,
    role: str,
    fps: float,
    size: tuple[int, int],
    tried: list[str],
    slots: threading.Semaphore,
    threads: int | tuple[int, int, int] = FFMPEG_THREADS,
    cancel: threading.Event | None = None,
    src_fps: float | None = None,
) -> Path:
    """One decode of the rush: ``fps`` samples at ``size``, MJPEG 4:2:0 at high quality (about 50-100 kB a sample at
    960 px, so a one-hour rush needs 1-2 GB in the run folder while the stage runs; removed after). The decoder used
    is appended to ``tried``. An error in the file ends the first decode, so a short read is never taken for the whole
    recording; the second one goes on behind it, and its pictures must still cover the recording."""
    out = ctx.w("analyze") / f"{role}.mkv"
    out.parent.mkdir(parents=True, exist_ok=True)
    failure: StageFailed | None = None
    for dec, past in ((d, p) for p in (False, True) for d in decoders("cpu")):
        with slots:
            r = ffprogress.run(
                proxy_args(rush, out, fps, size, dec, threads, src_fps, past),
                text=True,
                scratch=ctx.w("scratch"),
                cancel=cancel,
            )
        wrote = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
        if not wrote and cancel is not None and cancel.is_set():
            out.unlink(missing_ok=True)
            grey_file(out).unlink(missing_ok=True)
            raise _RestartDecode
        said = (r.stderr or "").strip()
        try:
            if not wrote:
                raise StageFailed(
                    f"ffmpeg failed in analyze: {dec}: {said[-300:]}",
                    fix="check that the rush plays; re-run ingest",
                    detail="Check that the main recording plays and shows a picture.",
                )
            validate_proxy(out, expected_samples=sample_range(rush, fps), fps=fps)
        except StageFailed as e:
            failure = failure or e  # what the strict read said
            continue
        if past:
            msg = f"{rush.name} is damaged inside: some of its pictures could not be read. The rest is used."
            log(f"analyze: WARNING: {msg}")
            ctx.events.notice("warning", msg, fix="copy the recording again from the camera if the original is whole")
        tried.append(dec)
        return out
    assert failure is not None
    raise StageFailed(
        f"the picture of {rush.name} cannot be read to its end ({failure.message})",
        kind="bad_input",
        fix="copy the file again from the camera, the card or the computer it came from, then run again",
        detail="Check that the main recording plays and shows a picture.",
    ) from failure


class _Progress:
    """The stage's progress over all rushes: proxy samples decoded plus face samples scanned, with a message naming
    the rush and step (``main: face 1200/2787``). Fed by `rushes.events.relay` from each rush's thread."""

    def __init__(self, ctx: Ctx, plan: dict[str, tuple[int, bool]]):
        self.ctx, self.plan = ctx, plan
        self.stage = ctx.events.open_stage  # made in the stage's thread; the rush threads report for it (dag runs)
        self.total = max(1, sum(n * (2 if face else 1) for n, face in plan.values()))
        self.done: dict[tuple[str, str], int] = {}
        self.lock = threading.Lock()

    def step(self, role: str, what: str):  # noqa: ANN201
        n = self.plan[role][0]

        def send(msg: dict) -> None:
            with self.lock:
                key = (role, what)
                self.done[key] = max(self.done.get(key, 0), min(n, int(msg.get("frames") or 0)))
                done = sum(self.done.values())
            self.ctx.events.progress(
                fraction=done / self.total,
                frames=done,
                message=f"{role}: {what} {self.done[key]}/{n}",
                stage=self.stage,
            )

        return relay(send)

    def finish(self, role: str, what: str) -> None:
        with self.lock:
            n = self.plan[role][0]
            self.done[(role, what)] = n
            done = sum(self.done.values())
        self.ctx.events.progress(
            fraction=done / self.total, frames=done, message=f"{role}: {what} {n}/{n}", force=True, stage=self.stage
        )


def analysis_workers(ctx: Ctx) -> int:
    """One memory/CPU-derived cap shared by proxy decoding and every cut-refinement subprocess."""
    budget = max_memory_gb(float(ctx.p("hardware.max_memory_gb", 0) or 0))
    cpus = ctx.compute_threads()
    configured = max(0, int(ctx.p("analyze.workers", 0) or 0))
    # A live job owns one coordinator plus FFmpeg decoder, filter and encoder pools.
    return min(configured or cpus, workers_for(ANALYZE_JOB_MEMORY_GB, budget, cpus), max(1, cpus // 4))


def role_key(
    *,
    source_hash: str,
    offset: float,
    settings: dict,
    engine_fp: str | None,
    engine_params: dict,
    ffmpeg_fp: str | None,
    code_fp: str,
    decoder: str,
) -> str:
    """Exact identity of one independently reusable analysis role."""
    return vhash(
        {
            "source": source_hash,
            "offset": offset,
            "settings": settings,
            "face_engine": engine_fp,
            "face_params": engine_params,
            "ffmpeg": ffmpeg_fp,
            "code": code_fp,
            "decoder": decoder,
        }
    )


def _role_key(ctx: Ctx, rush: Path, offset: float, bound, screen: bool = False, joins: Sequence[float] = ()) -> str:  # noqa: ANN001
    return role_key(
        source_hash=f"{rush.name}:{rush_hash(rush, hashes_memo(ctx.outdir))}",
        offset=offset,
        settings={"fps": float(ctx.p("analyze.fps")), "width": int(ctx.p("analyze.width")), "screen": screen}
        | ({"joins": list(joins)} if joins else {}),
        engine_fp=bound.fingerprint() if bound is not None else None,
        engine_params=bound.params(ctx, record=False) if bound is not None else {},
        ffmpeg_fp=tool_fingerprint("ffmpeg"),
        code_fp=code_fingerprint(__name__),
        decoder="cpu",
    )


def _checkpoint(ctx: Ctx, role: str) -> Path:
    return ctx.w(ROLE_CACHE) / f"{role}.json"


def _load_checkpoint(ctx: Ctx, role: str, key: str) -> dict | None:
    try:
        doc = json.loads(read_text_shared(_checkpoint(ctx, role)))
    except (OSError, ValueError):
        return None
    result = doc.get("result")
    return result if doc.get("key") == key and isinstance(result, dict) else None


def _save_checkpoint(ctx: Ctx, role: str, key: str, result: dict) -> None:
    jsave(_checkpoint(ctx, role), {"key": key, "result": result})


def _decode_rush(
    ctx: Ctx,
    rush: Path,
    role: str,
    prog: _Progress,
    slots: threading.Semaphore,
    ffmpeg_threads: int | tuple[int, int, int] = FFMPEG_THREADS,
    cancel: threading.Event | None = None,
) -> dict:
    fps, width = float(ctx.p("analyze.fps")), int(ctx.p("analyze.width"))
    vs = video_stream(probe(rush))
    if vs is None:
        raise StageFailed(f"{rush.name} has no video stream", detail="Check that the main recording plays and shows a picture.")
    disp = display_size(rush)
    size = proxy_size(disp, width)
    src_fps = edit_fps(
        vs, float(read_artifact(ctx.w("ingest.json"), "ingest")["fps"])
    )  # slow only where a slow film is asked for
    used: list[str] = []
    with prog.step(role, "decode"):
        proxy = _proxy(ctx, rush, role, fps, size, used, slots, ffmpeg_threads, cancel, src_fps)
    prog.finish(role, "decode")
    return {
        "rush": rush,
        "proxy": proxy,
        "src_fps": src_fps,
        "even": src_fps == fps_of(vs) and not detect_vfr(rush, vs)[0],
        "disp": disp,
        "size": size,
        "decoder": used[0],
    }


def proxy_threads(cpu_share: int, live_decodes: int) -> tuple[int, int, int]:
    """Decoder, filter and encoder caps for one proxy among the decodes that are live in this wave.

    The three FFmpeg pools share one lease: the encoder keeps FFMPEG_THREADS, the scaler a quarter of the rest and the
    decoder what remains, so their sum stays within the per-decode share (a share under 3 still gets one thread each).
    """
    per_decode = max(1, int(cpu_share) // max(1, int(live_decodes)))
    rest = max(2, per_decode - FFMPEG_THREADS)
    filt = max(1, rest // 4)
    return max(1, rest - filt), filt, FFMPEG_THREADS


def _decode_roles(
    roles: list[str],
    cpu_share: int,
    max_jobs: int,
    decode: Callable[[str, tuple[int, int, int], threading.Event], dict],
) -> dict[str, dict]:
    """Decode roles concurrently, restarting a real unfinished tail with the CPU released by completed peers."""
    remaining = list(roles)
    prepared: dict[str, dict] = {}
    while remaining:
        live = min(max(1, max_jobs), len(remaining))
        wave = remaining[:live]
        caps = proxy_threads(cpu_share, live)
        cancel = {role: threading.Event() for role in wave}
        with ThreadPoolExecutor(max_workers=live) as pool:
            futures = {pool.submit(decode, role, caps, cancel[role]): role for role in wave}
            done, unfinished = wait(futures, return_when=FIRST_COMPLETED)
            error: BaseException | None = None
            for future in done:
                try:
                    prepared[futures[future]] = future.result()
                except BaseException as exc:  # preserve the original decode failure after stopping its peers
                    error = exc
                    break
            if error is None and unfinished:
                near_done, unfinished = wait(unfinished, timeout=DECODE_TAIL_GRACE_S)
                for future in near_done:
                    try:
                        prepared[futures[future]] = future.result()
                    except BaseException as exc:
                        error = exc
                        break
            for future in unfinished:
                cancel[futures[future]].set()
            for future in unfinished:
                try:
                    result = future.result()
                except _RestartDecode:
                    pass
                except BaseException as exc:
                    error = error or exc
                else:
                    prepared[futures[future]] = result
            if error is not None:
                raise error
        remaining = [role for role in remaining if role not in prepared]
    return prepared


def picture_start(rush: Path) -> Fraction:
    """Seconds from the file's own zero to its first picture, exactly. ffmpeg's clock starts at the file's first stream, so
    a picture that starts after the sound begins part-way into a sample grid."""
    pr = probe(rush)
    vs = video_stream(pr) or {}
    if vs.get("start_pts") is None or not vs.get("time_base"):
        return Fraction(0)
    zero = (pr.get("format") or {}).get("start_time") or 0
    return max(Fraction(0), int(vs["start_pts"]) * Fraction(vs["time_base"]) - Fraction(str(zero)))


def damaged_spans(rush: Path, grey: Path, src_fps: float, offset: float, camera: bool) -> list[dict]:
    """The rush's damaged stretches: source frames (at ``fps``, counted from the file's zero) and Take time."""
    size = damage.HEIGHT * damage.WIDTH
    n = grey.stat().st_size // size
    if not n:
        return []
    frames = np.memmap(grey, np.uint8, "r", shape=(n, damage.HEIGHT, damage.WIDTH))
    rate = fps_rational(src_fps)
    first = damage.near(picture_start(rush) * rate)
    out = []
    for s in damage.detect(frames, src_fps, camera):
        a, b = first + s["frame"], first + s["frame"] + s["frames"]
        t0, t1 = (round(float(k / rate) - offset, 6) for k in (a, b))
        out.append({"t0": t0, "t1": t1, "frame": a, "frames": b - a, "fps": src_fps, "kinds": s["kinds"]})
    return out


def last_picture(rush: Path, zero: Fraction, end: Fraction) -> Fraction | None:
    """When the last picture that is shown ends, on ffmpeg's clock, from the packets of the file's last seconds; None when
    they do not say. ``end``: where the container says the picture ends."""
    part = f"{max(0.0, float(zero + end) - 3.0):.3f}%"
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", part]
    cmd += ["-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(rush)]
    ends = []
    for line in run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False).stdout.splitlines():
        at, _, lasts = line.strip().strip(",").partition(",")
        try:
            ends.append(Fraction(at) + (Fraction(lasts) if lasts not in ("", "N/A") else 0) - zero)
        except ValueError:
            continue
    return max(ends, default=None)


def sample_range(rush: Path, fps: float) -> range:
    """The sample counts a whole decode can give, in exact arithmetic (a float is a sample off now and then, #428).

    The fps filter rounds the first picture's time and the end of the last one to its grid, so the count depends on
    where the picture starts on ffmpeg's clock and not only on how long it lasts. How long the last frame lasts is the
    container's guess (milliseconds in Matroska, the next sample's in MP4), so the end may lie one source frame either
    way: a second count is allowed only where that crosses a sample. Where the frame rate varies, the length an MP4
    gives can lack the last pictures (it adds up decode times, and they are shown later), so the last ones are asked too.
    """
    pr = probe(rush)
    vs = video_stream(pr) or {}
    fmt = pr.get("format") or {}
    start, rate = picture_start(rush), fps_rational(fps)
    own = Fraction(str(vs.get("start_time") or 0))
    tagged = str((vs.get("tags") or {}).get("DURATION") or "").split(":")
    if vs.get("duration_ts") and vs.get("time_base"):
        end = start + int(vs["duration_ts"]) * Fraction(vs["time_base"])
    elif vs.get("duration") not in (None, "N/A"):
        end = start + Fraction(str(vs["duration"]))
    elif len(tagged) == 3:  # Matroska: when the stream ends, not how long it is
        hours, minutes, seconds = map(Fraction, tagged)
        end = start + hours * 3600 + minutes * 60 + seconds - max(Fraction(0), own)
    else:
        end = Fraction(str(fmt.get("duration") or 0))
    source = fps_of(vs) if vs.get("avg_frame_rate") or vs.get("r_frame_rate") else 0
    frame = 1 / fps_rational(source) if source else Fraction(0)
    shown = last_picture(rush, Fraction(str(fmt.get("start_time") or 0)), end)
    latest = max(end + frame, shown) if shown is not None else end + frame
    counts = [damage.near(max(start, t) * rate) - damage.near(start * rate) for t in (end - frame, latest)]
    return range(max(1, counts[0]), max(1, counts[1]) + 1)


def _sample_count(rush: Path, fps: float) -> int:
    """The likeliest sample count (progress is counted against it)."""
    counts = sample_range(rush, fps)
    return counts[len(counts) // 2]


def analyze_rush(
    ctx: Ctx,
    prepared: dict,
    role: str,
    offset: float,
    bound,
    reason: str | None,
    prog: _Progress,
    refine_pool: ThreadPoolExecutor,
    slots: threading.Semaphore,
    ffmpeg_threads: int | tuple[int, int, int] = FFMPEG_THREADS,
    screen: bool = False,
    joins: Sequence[float] = (),
) -> dict:  # noqa: ANN001
    fps, width = float(ctx.p("analyze.fps")), int(ctx.p("analyze.width"))
    rush, proxy = prepared["rush"], prepared["proxy"]
    src_fps, disp, size = prepared["src_fps"], prepared["disp"], prepared["size"]
    try:
        rows: list[dict] = []
        if bound is not None:
            with prog.step(role, "face"):
                res = bound.run(FaceReq(rush=proxy, fps=fps, width=width), ctx)
            prog.finish(role, "face")
            try:
                rows = read_rows(Path(res.path))
            finally:
                scratch = Path(res.path).parent
                if scratch.parent == ctx.work / "scratch":
                    shutil.rmtree(scratch, ignore_errors=True)
        # a screen recording, or a picture nobody can call a camera's, gets the cautious test only
        camera = not screen and (role == "cam" or any(r["boxes"] for r in rows))
        spans = damaged_spans(rush, grey_file(proxy), src_fps, offset, camera)
        first = damage.near(picture_start(rush) * fps_rational(fps))
        ranges = damage.frame_ranges({"damaged": spans}, fps)
        bad = {k - first for a, b in ranges for k in range(a, b)}
        rows = [r | {"boxes": []} if i in bad else r for i, r in enumerate(rows)]
        diffs = frame_diffs(decode(proxy, fps, max(2, width // 2), "gray"), bad)
        known = join_samples(joins, fps, first, len(diffs))
        cuts = with_joins(cut_samples(diffs), known)
        track = build_track(rows, fps, cuts)
        for s in track:
            s["t"] = round(s["t"] - offset, 4)
        light = (
            samples(decode(proxy, min(fps, 5), 160), track, min(fps, 5), offset)
            if role == "cam" or (role == "main" and any(r.get("box") for r in track))
            else []
        )
        reach = 0.5 / min(fps, 5)
        light = [s for s in light if not damage.hits(damage.take_spans({"damaged": spans}), s[0] - reach, s[0] + reach)]
    finally:
        proxy.unlink(missing_ok=True)
        grey_file(proxy).unlink(missing_ok=True)
    stats = face_stats(rows, track)
    fr = [s for s in track if s["box"]]
    seen = [i for i in cuts if i not in known]
    refined = dict(
        zip(
            seen,
            refine_pool.map(
                lambda i: refine_cut(rush, *cut_span(i, fps), src_fps, disp, slots, ffmpeg_threads, prepared["even"]), seen
            ),
        )
    )
    # two recordings joined into one take: the cut is known, however alike the pictures are
    refined |= {i: (damage.near(Fraction(t) * fps_rational(src_fps)), 0.0) for i, t in known.items()}
    scenes = []
    for i in cuts:
        frame, score = refined[i]
        # the new view starts where the damage between the two samples ends
        frame = next((s["frame"] + s["frames"] for s in spans if s["frame"] <= frame <= s["frame"] + s["frames"]), frame)
        scenes.append({"t": round(frame / src_fps - offset, 4), "frame": frame, "score": round(max(score, float(diffs[i])), 4)})
    act = activity_per_second(diffs, fps)
    return {
        "rush": rush.name,
        "offset": offset,
        "samples": len(diffs),
        "size": list(size),
        "face_engine": bound.manifest.id if bound is not None else None,
        "face_reason": reason,
        "faces": track,
        "light": light,
        "face_stats": stats,
        "frontal": {
            "share": round(sum(s["frontal"] for s in fr) / len(track), 4) if track else 0.0,
            "of_faces": round(sum(s["frontal"] for s in fr) / len(fr), 4) if fr else 0.0,
            "yaw_max": YAW_FRONTAL,
            "pitch_max": PITCH_FRONTAL,
        },
        "activity": [{"t": round(s - offset, 4), "value": v} for s, v in enumerate(act)],
        "scenes": scenes,
        "damaged": spans,
    }


@stage(
    "analyze",
    reads=[
        "analyze",
        "face",
        "plugins.allow",
        "hardware.accel",
        "hardware.max_memory_gb",
        "hardware.remote",
        "hardware.remote_families",
        "models.auto_fetch_core",
    ],
    inputs=_inputs,
    outputs=["work/analysis.json"],
    tool="ffmpeg",
    engine="face",
    needs=["work/ingest.json"],
    writes=["work/analyze/**", f"work/{ROLE_CACHE}/**"],
    share=True,
    cpu_cost=4,
)
def analyze(ctx: Ctx) -> None:
    """Face track (face port) and screen activity per rush with picture, on a low-rate proxy."""
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    bound, reason = _select_face(ctx)
    if reason and (ctx.p("face.engine", "auto") or "auto") == "auto":
        need = missing_models()
        if need and degraded(ctx, need, "analyze: no face engine, face tracks stay empty"):
            bound, reason = _select_face(ctx)  # models.auto_fetch_core fetched them
    if reason:
        log(f"analyze: no face engine ({reason}); face tracks stay empty")
        ctx.state.setdefault("stages", {}).setdefault("analyze", {})["face_reason"] = reason
    roles = [r for r in ROLES if ing.get(r)]
    fps = float(ctx.p("analyze.fps"))
    plan = {r: (_sample_count(Path(ing[r]), fps), bound is not None) for r in roles}
    prog = _Progress(ctx, plan)
    jobs = analysis_workers(ctx)
    from ..compute import split  # noqa: PLC0415 - resource sizing is outside the stage fingerprint

    cpu_share = ctx.compute_threads()
    per_job = max(1, cpu_share // jobs)
    _, *ffmpeg_threads = split((1, 1, 1, 1), total=per_job)
    ffmpeg_threads = tuple(ffmpeg_threads)
    slots = threading.BoundedSemaphore(jobs)
    offsets = {role: video_offset_s(ing, role) for role in roles}
    screen = {role: role == "main" and bool(ing.get("cam")) for role in roles}  # a separate camera: main is the screen
    joins = {role: [float(c["t0"]) for c in (ing.get("clips") or [])[1:]] if role == "main" else [] for role in roles}
    keys = {role: _role_key(ctx, Path(ing[role]), offsets[role], bound, screen[role], joins[role]) for role in roles}
    results: dict[str, dict] = {}
    pending = []
    for role in roles:
        hit = _load_checkpoint(ctx, role, keys[role])
        if hit is None:
            pending.append(role)
            continue
        results[role] = hit
        prog.finish(role, "decode")
        if bound is not None:
            bound.params(ctx)  # restore resolved parameter and engine provenance for a checkpoint-only stage run
            bound.note_engine(ctx, bound.backend)
            prog.finish(role, "face")

    def decode_role(role: str, threads: tuple[int, int, int], cancel: threading.Event) -> dict:
        return _decode_rush(ctx, Path(ing[role]), role, prog, slots, threads, cancel)

    prepared: dict[str, dict] = {}
    if pending:
        prepared = _decode_roles(pending, cpu_share, jobs, decode_role)

    rec = ctx.state.setdefault("stages", {}).setdefault("analyze", {})
    decode_state = rec.setdefault("decode", {})
    for role in roles:
        decode_state[role] = prepared[role]["decoder"] if role in prepared else "cpu"

    with ThreadPoolExecutor(max_workers=jobs) as refine_pool:
        for role in roles:  # stable order: shared face sessions and fallback state are coordinator-thread only
            if role in results:
                continue
            offset = offsets[role]
            result = analyze_rush(
                ctx, prepared[role], role, offset, bound, reason, prog, refine_pool, slots, ffmpeg_threads, screen[role],
                joins[role],
            )  # fmt: skip
            results[role] = result
            final_key = _role_key(ctx, Path(ing[role]), offset, bound, screen[role], joins[role])
            _save_checkpoint(ctx, role, final_key, result)
    out: dict[str, dict] = {}
    for role in roles:
        r = results[role]
        out[role] = r
        st = r["face_stats"]
        log(
            f"analyze: {role} {r['samples']} samples, face {st['present']:.0%} (raw {st['found']:.0%}),"
            f" frontal {r['frontal']['share']:.0%}, {len(r['scenes'])} cut(s)"
        )
        for s in r["damaged"]:
            log(f"analyze: {role} {s['frames']} damaged frame(s) ({', '.join(s['kinds'])}) at {s['t0']:.2f}-{s['t1']:.2f}s")
    shutil.rmtree(ctx.w("analyze"), ignore_errors=True)
    doc = {"fps": float(ctx.p("analyze.fps")), "width": int(ctx.p("analyze.width")), "rushes": out}
    write_artifact(ctx.w("analysis.json"), "analysis", doc)
