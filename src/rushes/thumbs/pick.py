"""Which real frames become thumbnails (ADR 0010).

``pick_frames(analysis, rush, n, words=None, measure=None) -> list[float]``: up to ``n`` times **in the rush's own
time** (the analysis track is in take time; the rush's ``offset`` is added back), at least ``MIN_GAP_S`` apart.

With a face track (the ``analyze`` stage):

1. **Eye contact, as a normal hard gate.** Iris position inside both eye outlines is used when Face Landmarker provides it.
   Otherwise head yaw/pitch is combined with bilateral eye-region symmetry; pose-only is the last deterministic
   fallback. A camera beside the screen may give the take a small constant yaw, so pose combines absolute frontalness
   with distance from the take's usual lens pose. Only the explicitly recorded closed-mouth last resort may relax it.
2. **Candidates spread over the take:** the take is cut into ``CANDIDATES`` time bins and each bin keeps its best
   sample (look, face size, and a bonus when the moment is a pause between words or just after a sentence end, from
   ``words``, where the mouth is at rest); a candidate within ``GAP_SNAP_S`` of a word gap moves into it.
3. **Eyes open, mouth closed and brow relaxed, relative to the take.** ``measure(t, rgb)`` returns EAR, MAR, iris
   gaze, eye symmetry, smile, cheek raise, jaw opening, and brow geometry/blendshapes. A blink, MAR over the closed-mouth
   limit, ``jawOpen`` over 0.25, or a brow furrow is rejected. Brow furrow combines ``browDown`` with inner-brow
   distance and brow height against the take's neutral baseline. Closed-mouth smiles rank first, then a confident
   closed-mouth neutral with eye contact. Pauses are searched densely because that is where closed mouths occur; an
   open mouth is never rewarded merely because its timestamp falls in a transcript gap. On each decoded frame, EAR
   is the smaller eye aspect ratio of the two eyes (the six-point formula on MediaPipe Face
   Landmarker points 33/160/158/133/153/144 and 362/385/387/263/373/380), MAR the inner-lip gap over the mouth width
   (points 13-14 over 78-308), smile the landmarker's mouthSmile blendshapes. The take's median and MAD of EAR and MAR
   come from a sparse sample of ``SAMPLE`` face frames plus the candidates. A candidate with EAR under ``EAR_REJECT``
   x median is rejected (a blink or a squint), the rest are weighted by ``clip(EAR / median, 0, 1)``; MAR above
   the fixed closed-mouth limit is rejected. Each candidate first moves to the best of ``NUDGE_S`` offsets by this
   weight. The last resort can relax brow and eye contact, but never blink, eye openness or headroom.
   Eyes are also held against the take's **open-eye level** (the 75th percentile of EAR): under ``MIN_EYE_OPEN`` of
   it is a squint and is rejected; ``mouthPucker`` / ``mouthFunnel`` over ``MAX_PUCKER`` (pursed lips mid-word) is
   rejected like an open mouth (``thumbnails.min_eye_open`` / ``max_pucker``). Among the frames that pass, less
   squint ranks higher (``squint_penalty``), so a take filmed against the sun still offers its most open eyes.
4. Ranked by eye-contact squared x expression-energy squared x pause x sharpness x exposure x motion clarity, and by
   the **face's own focus**: the variance of the Laplacian on the face crop (landmark box, else the track's box) over
   the take's sharp-face level (90th percentile). A face under ``MIN_FACE_SHARPNESS`` of it ranks below every sharp
   one, a face smeared along one axis (motion blur) loses a little, and a frame whose eyes were not measured ranks
   below every measured one. ``frame_flattering(record)`` requires measured eyes and mouth for a portrait. The
   first pass keeps expressions apart by a normalised landmark/blendshape embedding as well as ``MIN_GAP_S``; only
   when the take has no three distinct expressions does it fill from the remaining flattering frames. Each pick is
   then refined to the best of the ``REFINE`` source frames on either side by EAR (mouth penalty kept).

``measure`` defaults to the MediaPipe Face Landmarker (``rushes models fetch mediapipe-face-landmarker``, the face
extra); without it, a YuNet fallback (eye openness as the luma contrast of a patch at each eye point, mouth not
measured), relative to the median in the same way; with neither, the expression terms are left out. Without any face
sample the picker falls back to distinct pictures sampled across the edit.
"""

from __future__ import annotations

import functools
import io
import itertools
import math
import os
import subprocess
import time
from collections.abc import Callable, Iterator
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

from ..damage import take_spans
from ..mediapipe_runtime import mediapipe_available, model_option
from ..util import fitting_command, log
from . import burned, integrity, pictures

MIN_GAP_S = 2.0
POSE_FLOOR = 0.06  # pose proxies are 0..1: at least this much spread before a deviation counts
MIN_LOOK = 0.3
CANDIDATES = 24
SAMPLE = 32  # uniformly spaced face frames for take-relative expression scales
SCORE_W = 320  # sharpness is measured at this width
PRESELECT_W = 320  # cheap candidate metrics never decode wider than this
PICTURE_W = 640  # pictures of the edit are judged at this width: enough for a face and for a sign's words
PICTURE_GAIN = 1.3  # an outtake needs 30% more picture strength to warrant a suggestion
PORTRAIT_GAIN = 1.5  # portrait_rank_score points, roughly the gain from a genuine smile
STORY = 0.15  # a named moment of the edit wins between about equal pictures, not over a clearly better one
MEASURE_W = 960  # frames are decoded this wide for the landmarker
EAR_REJECT = 0.75
MOUTH_SPREAD_FLOOR = 0.005  # landmark noise must not make a nearly constant mouth's MAD hypersensitive
MAR_OPEN = 0.12  # inner-lip gap / mouth width: above this is visibly mid-syllable, even in a transcript pause
JAW_OPEN_MAX = 0.25
BROW_FURROW_MAX = 0.35
NUDGE_S = (-0.4, -0.2, 0.0, 0.2, 0.4)  # each candidate also tries these offsets (mouths change within a word)
PAUSE_DENSE_S = (-0.24, -0.12, 0.0, 0.12, 0.24)
PAUSE_BONUS = 1.25
GAP_MIN_S = 0.12  # a pause between words at least this long counts
SENTENCE_TAIL_S = 0.6  # this long after a sentence-ending word counts as a pause
GAP_SNAP_S = 0.5
REFINE = 2  # source frames on either side tried when refining a pick
EXPRESSION_DISTANCE = 0.08  # RMS distance of normalised landmark/blendshape vectors
YAW_FRONTAL = 0.35
PITCH_FRONTAL = 0.5
IRIS_GAZE_MAX = 0.42  # iris-centre displacement in eye-half-widths; beyond this is a definite side-look
EYE_SYMMETRY_MIN = 0.55
# Flattering-frame limits (``thumbnails.min_eye_open`` / ``max_pucker`` / ``min_face_sharpness`` / ``max_mouth_open``
# override them).
MIN_EYE_OPEN = 0.92  # EAR over the take's open-eye level (75th percentile): below this, heavy lids or a squint
MAX_PUCKER = 0.15  # mouthPucker / mouthFunnel blendshape: above this the lips are pursed mid-word
MIN_FACE_SHARPNESS = 0.85  # face-crop Laplacian variance over the take's sharp-face level (90th percentile)
WHOLE_HEAD_STEPS = (
    (0.25, 0.01, 0.02),
    (0.20, 0.0075, 0.015),
    (0.15, 0.005, 0.01),
    (0.10, 0.0, 0.0),
)
MIN_WHOLE_HEAD_FRAMES = 12
MAX_MOUTH_OPEN = 0.08  # MAR (inner-lip gap / mouth width): above this, lips apart and teeth showing, unless a real smile
SMILE_TEETH = 0.5  # mouthSmile at or above this, with a wide mouth (MAR <= SMILE_MAR_MAX), is a smile, not speech
SMILE_MAR_MAX = 0.18  # a smile spreads the lips: wider than ~5.5x the gap; a taller gap is speech
SMILE_GRIN_MAR_MAX = 0.45  # with the jaw measured as nearly closed, a smile with teeth may have a tall lip gap
SMILE_JAW_MAX = 0.12  # and the jaw stays nearly closed (jawOpen); a dropped jaw is mid-word
# Lips parted past SMILE_MAR_MAX (teeth showing) are a grin only with a strong lip-corner lift and a jaw that stays up.
# Speech parts the lips too, with a hint of a smile and the jaw dropping. Public NASA take: grins at 23.4 s (mouthSmile
# 0.76, jawOpen 0.04) and 26.4 s (0.74, 0.07); mid-word at 45.4 s (0.56, 0.05) and 60.8 s (0.51, 0.12).
SMILE_GRIN_LIFT = 0.65  # mouthSmile needed when the lips are parted past SMILE_MAR_MAX
SMILE_GRIN_JAW_MAX = 0.10  # jawOpen allowed when the lips are parted past SMILE_MAR_MAX
SQUINT_FROM = 0.45  # eyeSquint blendshape: open eyes in daylight measure under this
SQUINT_WEIGHT = 5.0  # strongest squint (~0.9) costs about as much as a full smile earns
UNMEASURED = 0.1  # a frame whose eyes were not measured ranks below every measured one
LIMITS = {
    "min_eye_open": MIN_EYE_OPEN,
    "max_pucker": MAX_PUCKER,
    "min_face_sharpness": MIN_FACE_SHARPNESS,
    "max_mouth_open": MAX_MOUTH_OPEN,
}
# When a take cannot give enough frames at the limits, they relax toward these in RELAX_STEPS steps (recorded).
LOOSEST = {"max_pucker": 0.35, "min_face_sharpness": 0.7, "max_mouth_open": MAR_OPEN}
RELAX_STEPS = 3


def relax_steps(limits: dict | None = None) -> list[dict]:
    """The limits to try in order: the configured ones, then evenly toward ``LOOSEST`` (a limit already looser stays)."""
    lim = {**LIMITS, **(limits or {})}
    out = []
    for k in range(RELAX_STEPS + 1):
        f = k / RELAX_STEPS
        step = {}
        for key, v in lim.items():
            loose = LOOSEST.get(key, v)
            target = v + (loose - v) * f
            step[key] = round(max(v, target) if key.startswith("max") else min(v, target), 4)
        if not out or step != out[-1]:
            out.append(step)
    return out


def real_smile(smile: float | None, mar: float | None, jaw: float | None = None) -> bool:
    """Lips apart in a smile (wide mouth, corners up), not mid-word: mouthSmile high, the mouth much wider than its
    gap is tall, and the jaw nearly closed (when measured). Lips parted past ``SMILE_MAR_MAX`` need the stronger
    corner lift ``SMILE_GRIN_LIFT`` and the jaw under ``SMILE_GRIN_JAW_MAX``, so a mid-word open mouth with a slight
    smile is not taken for a grin."""
    if smile is None or mar is None or float(smile) < SMILE_TEETH:
        return False
    if jaw is not None:  # the jaw blendshape tells a grin from speech; a grin shows teeth, so its lip gap is tall
        if float(mar) <= SMILE_MAR_MAX:
            return float(jaw) <= SMILE_JAW_MAX
        return float(mar) <= SMILE_GRIN_MAR_MAX and float(smile) >= SMILE_GRIN_LIFT and float(jaw) <= SMILE_GRIN_JAW_MAX
    return float(mar) <= SMILE_MAR_MAX


# The portrait ranking's terms and their hand-tuned weights (#118: ``thumbs.rank_fit`` fits these from labelled frames
# and regression-tests the order). ``portrait_rank_score`` is their dot product.
RANK_TERMS = ("contact", "eyes", "smile", "relaxed", "sharp", "mouth_open", "pucker", "turned", "hand")
RANK_WEIGHTS = (6.0, 2.0, 2.2, 0.55, 0.35, -1.0, -3.0, -2.0, -6.0)


def portrait_rank_features(row: dict) -> tuple[float, ...]:
    """The value of each ``RANK_TERMS`` term for one measured frame."""
    contact = row.get("eye_contact", 0.0)
    if isinstance(contact, dict):
        contact = contact.get("score", 0.0)
    eye_open = row.get("eye_open", 1.0)
    eyes = float(np.clip(1.0 if eye_open is None else eye_open, 0, 1.1))
    smile, mar, jaw = row.get("smile"), row.get("mar"), row.get("jaw_open")
    grin = real_smile(smile, mar, jaw)
    smile_term = float(np.clip(smile or 0.0, 0, 1)) if grin else 0.0
    mar_value, jaw_value = float(mar or 0.0), float(jaw or 0.0)
    pucker = float(row.get("pucker") or 0.0)
    relaxed = float(np.exp(-5 * mar_value - 5 * jaw_value - 4 * pucker)) if not grin else 0.6
    sharp = float(np.clip(row.get("face_sharpness_rel", 1.0) or 0.0, 0, 1))
    pose = float(row.get("pose", 1.0) or 0.0)
    mouth_penalty = 0.0 if grin else 3.0 * max(0.0, mar_value - MAX_MOUTH_OPEN) + 2.0 * max(0.0, jaw_value - 0.08)
    return (
        float(contact),
        eyes,
        smile_term,
        relaxed,
        sharp,
        mouth_penalty,
        pucker,
        max(0.0, 0.65 - pose),
        float(row.get("hand_occluder") or 0.0),
    )


def squint_penalty(m: dict | None) -> float:
    """What narrowed eyes cost a frame. ``eye_open`` compares a frame with the take's own eyes, so in a take squinted
    through (sun in the face) every frame passes it; the landmarker's squint measure is absolute. A real smile narrows
    the eyes too and costs less."""
    if not m or m.get("squint") is None:
        return 0.0
    weight = SQUINT_WEIGHT * (0.4 if real_smile(m.get("smile"), m.get("mar"), m.get("jaw_open")) else 1.0)
    return weight * max(0.0, float(m["squint"]) - SQUINT_FROM)


def portrait_rank_score(row: dict, weights: tuple[float, ...] | None = None) -> float:
    """Single portrait ranking: lens contact/open eyes, expression, focus, then visible-frame penalties."""
    return float(sum(w * v for w, v in zip(weights or RANK_WEIGHTS, portrait_rank_features(row), strict=True)))


def rank_cached_features(rows: list[dict], weights: tuple[float, ...] | None = None) -> list[dict]:
    """Rank an offline picker-feature cache with the same portrait score used by live picking (``weights``: other
    weights for the same terms, e.g. fitted ones)."""
    ears = [float(row["ear"]) for row in rows if row.get("ear") is not None]
    sharpness = [float(row["face_sharpness"]) for row in rows if row.get("face_sharpness") is not None]
    open_level = float(np.percentile(ears, 75)) if ears else 1.0
    sharp_level = float(np.percentile(sharpness, 90)) if sharpness else 1.0
    ranked = []
    for source in rows:
        row = dict(source)
        row["eye_open"] = None if row.get("ear") is None else float(row["ear"]) / max(open_level, 1e-6)
        row["face_sharpness_rel"] = (
            None if row.get("face_sharpness") is None else float(row["face_sharpness"]) / max(sharp_level, 1e-6)
        )
        row["total"] = round(portrait_rank_score(row, weights), 4)
        ranked.append(row)
    return sorted(ranked, key=lambda row: (-float(row["total"]), float(row["t"])))


LEFT_EYE = (33, 160, 158, 133, 153, 144)
RIGHT_EYE = (362, 385, 387, 263, 373, 380)
LANDMARKER_MODEL = "mediapipe-face-landmarker"

Measure = Callable[[float, np.ndarray], "dict | None"]
_WARNED: set[str] = set()


# ------------------------------------------------------------------------------------------------- frames
def scale_filter(w: int, work_height: int = 0) -> str:
    """The ffmpeg scale to at most ``w`` px wide (never upscaled), and with ``work_height`` (``thumbnails.work_height``,
    0 = no limit) also at most that many lines tall, aspect kept."""
    if work_height <= 0:
        return f"scale='min({w},iw)':-2"
    return f"scale='max(2,min(min({w},iw),trunc({int(work_height)}*iw/ih/2)*2))':-2"


def grab_rgb(src: Path | str, t: float, w: int = MEASURE_W, work_height: int = 0) -> np.ndarray | None:
    """The frame at rush time ``t`` as RGB, ``w`` px wide (never upscaled; at most ``work_height`` tall when set)."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, t):.3f}", "-i", str(src), "-frames:v", "1"]
    cmd += ["-vf", scale_filter(w, work_height), "-f", "image2pipe", "-c:v", "png", "-"]
    raw = subprocess.run(cmd, capture_output=True).stdout
    if not raw:
        return None
    import io  # noqa: PLC0415

    return np.asarray(Image.open(io.BytesIO(raw)).convert("RGB"))


@functools.cache
def _cfr(src: str) -> Fraction | None:
    """The exact constant frame rate of ``src``'s video, or None when it is variable or unknown (then frames are
    grabbed one seek at a time)."""
    from ..media import probe, video_stream  # noqa: PLC0415

    try:
        vs = video_stream(probe(Path(src))) or {}
        r, avg = Fraction(vs.get("r_frame_rate") or "0/1"), Fraction(vs.get("avg_frame_rate") or "0/1")
    except Exception:  # noqa: BLE001 - unreadable: the per-frame path reports it
        return None
    return r if r > 0 and r == avg else None


def frame_index(t: float, fps: Fraction) -> int:
    """The frame ``grab_rgb(src, t)`` returns on a constant-rate rush: the first frame at or after ``t`` as passed to
    ``-ss`` (millisecond precision), counted from the stream start."""
    return math.ceil(Fraction(round(max(0.0, t) * 1000), 1000) * fps)


def _select(indices: list[int]) -> str:
    """An ffmpeg ``select`` expression for these frame numbers, consecutive runs merged."""
    runs: list[list[int]] = []
    for k in sorted(set(indices)):
        if runs and k == runs[-1][1] + 1:
            runs[-1][1] = k
        else:
            runs.append([k, k])
    terms = [f"eq(n\\,{a})" if a == b else f"between(n\\,{a}\\,{b})" for a, b in runs]

    def tree(t: list[str]) -> str:  # balanced: ffmpeg refuses a flat sum of a few hundred terms (parser depth)
        if len(t) == 1:
            return t[0]
        mid = len(t) // 2
        return f"({tree(t[:mid])})+({tree(t[mid:])})"

    return tree(terms)


def _ppm_frames(stream) -> Iterator[np.ndarray]:  # noqa: ANN001 - a binary pipe
    """RGB arrays from a stream of binary PPM (P6, maxval 255) images."""
    while True:
        tokens: list[bytes] = []
        while len(tokens) < 4:
            tok = b""
            while True:
                c = stream.read(1)
                if not c:
                    return
                if c.isspace():
                    if tok:
                        break
                    continue
                tok += c
            tokens.append(tok)
        w, h = int(tokens[1]), int(tokens[2])
        buf = stream.read(w * h * 3)
        if len(buf) < w * h * 3:
            return
        yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)


SEEK_GAP_S = 5.0  # decode on over a shorter gap between wanted frames; a seek decodes up to a keyframe interval (1-5 s)
RUN_FRAMES = 1000  # most frames one decode selects: their numbers are on its command line (32,767 characters on Windows)
READ_AHEAD = 8  # decoded frames waiting while the caller measures the previous ones (~1.5 MB each at 960 px)


def _read_ahead(frames: Iterator[np.ndarray], n: int) -> Iterator[np.ndarray]:
    """``frames`` pulled by a thread up to ``n`` ahead, so the decoder keeps going while the caller works."""
    import queue  # noqa: PLC0415
    import threading  # noqa: PLC0415

    q: queue.Queue = queue.Queue(maxsize=max(1, n))
    end = object()
    stop = threading.Event()

    def put(item: object) -> bool:
        while not stop.is_set():  # the caller may stop reading at any time: never block on a full queue then
            try:
                q.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def pump() -> None:
        try:
            for f in frames:
                if not put(f):
                    return
        except Exception as e:  # noqa: BLE001 - handed to the caller
            put(e)
        put(end)

    th = threading.Thread(target=pump, name="rushes-thumbs-decode", daemon=True)
    th.start()
    try:
        while True:
            item = q.get()
            if item is end:
                return
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        stop.set()


def grab_many(
    src: Path | str,
    times: list[float],
    w: int = MEASURE_W,
    threads: int = 0,
    decode_args: list[str] | None = None,
    work_height: int = 0,
) -> Iterator[tuple[list[float], np.ndarray | None]]:
    """``(times, rgb)`` for every distinct frame behind ``times`` (rush seconds), in frame order: the same pixels as
    ``grab_rgb(src, t, w)`` for each of those times, from **one** sequential decode that keeps only the frames asked
    for (a seek per frame decodes a whole GOP of a 4K rush each time); a list longer than ``RUN_FRAMES`` takes more than
    one. A variable-rate rush, or a decode that ends early, falls back to one ``grab_rgb`` per remaining time.
    ``threads``: the decoder's threads (0 = ffmpeg's own).
    ``work_height``: frames at most this tall as well (0 = no limit)."""
    want = sorted({round(float(t), 3) for t in times})
    if not want:
        return
    fps = _cfr(str(src))
    if fps is None or len(want) == 1:
        for t in want:
            yield [t], grab_rgb(src, t, w, work_height)
        return
    by_index: dict[int, list[float]] = {}
    for t in want:
        by_index.setdefault(frame_index(t, fps), []).append(t)
    order = sorted(by_index)
    # a refinement pass asks for a few frames beside each other: from a seek on, not from the start of the rush
    cuts = [i for i in range(1, len(order)) if order[i] - order[i - 1] > SEEK_GAP_S * fps]
    edges = [0, *cuts, len(order)]
    cuts = [i for a, z in itertools.pairwise(edges) for i in range(a, z, RUN_FRAMES)][1:]
    if order[0] > SEEK_GAP_S * fps or cuts:
        for a, z in itertools.pairwise([0, *cuts, len(order)]):
            yield from _grab_run(src, {k: by_index[k] for k in order[a:z]}, w, threads, decode_args, work_height)
        return
    yield from _grab_run(src, by_index, w, threads, decode_args, work_height)


def _grab_run(
    src: Path | str,
    by_index: dict[int, list[float]],
    w: int,
    threads: int,
    decode_args: list[str] | None,
    work_height: int,
) -> Iterator[tuple[list[float], np.ndarray | None]]:
    """`grab_many` for frames near each other: one decode, from a seek to the first of them. ``-ss`` with a time asked for
    lands on the same frame as in `grab_rgb`, and the others are counted from it."""
    order = sorted(by_index)
    first = order[0]
    seek = ["-ss", f"{max(0.0, by_index[first][0]):.3f}"] if first > 0 else []
    base = first if seek else 0
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        *(["-threads", str(threads)] if threads else []),
        *(decode_args or []),
        *seek,
        "-i",
        str(src),
    ]
    cmd += [
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        f"select='{_select([k - base for k in order])}',{scale_filter(w, work_height)}",
        "-fps_mode",
        "passthrough",
    ]
    cmd += ["-frames:v", str(len(order)), "-f", "image2pipe", "-c:v", "ppm", "-"]
    done = 0
    import tempfile  # noqa: PLC0415

    with (
        fitting_command(cmd) as fitting,
        tempfile.TemporaryFile() as err,
        subprocess.Popen(fitting, stdout=subprocess.PIPE, stderr=err) as proc,
    ):
        assert proc.stdout is not None
        try:
            for rgb in _read_ahead(_ppm_frames(proc.stdout), READ_AHEAD):
                yield by_index[order[done]], rgb
                done += 1
                if done == len(order):
                    break
        finally:
            proc.kill()
        if done < len(order):
            err.seek(0)
            why = err.read().decode(errors="replace").strip()[-300:]
            log(f"thumbnails: one decode read {done} of {len(order)} frames ({why or 'the rush ended'}); seeking the rest")
    if done == 0 and decode_args:
        log("thumbnails: hardware candidate decode unavailable; retrying in software")
        yield from _grab_run(src, by_index, w, threads, [], work_height)
        return
    for k in order[done:]:  # past the decodable end (or the decode failed): what one seek per time gives
        for t in by_index[k]:
            yield [t], grab_rgb(src, t, w, work_height)


def quality(rgb: np.ndarray) -> dict:
    """Laplacian sharpness, exposure and directional motion clarity, plus their combined quality ``q``."""
    im = Image.fromarray(rgb).convert("L")
    w, h = im.size
    g = np.asarray(im.resize((SCORE_W, max(3, round(h * SCORE_W / w))), Image.BOX), np.float32)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    sharp = float(lap.var())
    expo = max(0.05, 1.0 - abs(float(g.mean()) - 120.0) / 120.0)
    gx, gy = float(np.var(np.diff(g, axis=1))), float(np.var(np.diff(g, axis=0)))
    isotropy = min(gx, gy) / max(1e-6, max(gx, gy))
    # A blurred frame loses Laplacian energy; a directional smear also loses detail across one axis. Keep the latter a
    # gentle term because a sharp UI or striped shirt can legitimately be directional.
    motion_clarity = float(np.clip(np.log1p(sharp) / np.log1p(80.0), 0.15, 1.0) * (0.82 + 0.18 * np.sqrt(isotropy)))
    return {
        "sharpness": sharp,
        "exposure": expo,
        "motion_clarity": motion_clarity,
        "q": float(np.log1p(sharp) * expo * motion_clarity),
    }


def _sentence_spans(words: list[dict] | None) -> list[tuple[float, float]]:
    """Transcript sentence spans from punctuation or a 0.6 s inter-word pause."""
    rows = list(words or [])
    if not rows:
        return []
    out: list[tuple[float, float]] = []
    start = float(rows[0].get("t0", 0.0))
    for i, row in enumerate(rows):
        end = float(row.get("t1", row.get("t0", start)))
        token = str(row.get("w") or "")
        gap = float(rows[i + 1].get("t0", end)) - end if i + 1 < len(rows) else float("inf")
        if i + 1 == len(rows) or token.rstrip().endswith((".", "?", "!")) or gap >= 0.6:
            out.append((start, end))
            if i + 1 < len(rows):
                start = float(rows[i + 1].get("t0", end))
    return out


def _group_at(t: float, boundaries: list[float]) -> int:
    return int(np.searchsorted(np.asarray(boundaries, dtype=float), t, side="right"))


def _by_rank(rows: list[dict], ranked: list[dict]) -> list[dict]:
    """``rows`` best cheap score first: the picker's statistics sample the head of the pool, so it must be the best
    frames of the whole take, not the first seconds of it."""
    place = {id(r): i for i, r in enumerate(ranked)}
    return sorted(rows, key=lambda r: place[id(r)])


def select_cheap_candidates(rows: list[dict], max_candidates: int, per_group: int = 3) -> list[dict]:
    """Deterministically keep the strongest cheap rows, capped per shot and sentence and in total."""
    if max_candidates <= 0:
        return []
    ranked = sorted(
        rows,
        key=lambda r: (
            -float(r.get("cheap_score", 0.0)),
            -float(r.get("sharpness", 0.0)),
            float(r.get("motion", 0.0)),
            float(r["t"]),
        ),
    )
    out: list[dict] = []
    shot_counts: dict[int, int] = {}
    sentence_counts: dict[int, int] = {}
    # the cap spreads the pool over the take's shots and sentences; a take with one shot (an interview) or few
    # sentences must still fill the pool, or only ``per_group`` frames would ever be looked at
    shots = {int(r.get("shot", 0)) for r in rows} or {0}
    sentences = {int(r.get("sentence", 0)) for r in rows} or {0}
    shot_cap = max(per_group, -(-max_candidates // len(shots)))
    sentence_cap = max(per_group, -(-max_candidates // len(sentences)))
    # first the sharpest frame of every equal slice of the take, so a brief expression (a smile lasts a second or
    # two) is never outside the pool just because the sharpest frames of the take were elsewhere
    ts = [float(r["t"]) for r in rows]
    if ts and max_candidates > 1 and max(ts) > min(ts):
        lo, width = min(ts), (max(ts) - min(ts)) / max_candidates
        best: dict[int, dict] = {}
        for row in ranked:  # ranked best first: the first row of a slice is its best
            best.setdefault(min(max_candidates - 1, int((float(row["t"]) - lo) / width)), row)
        for _k, row in sorted(best.items()):
            out.append(row)
            shot, sentence = int(row.get("shot", 0)), int(row.get("sentence", 0))
            shot_counts[shot] = shot_counts.get(shot, 0) + 1
            sentence_counts[sentence] = sentence_counts.get(sentence, 0) + 1
        if len(out) >= max_candidates:
            return _by_rank(out, ranked)[:max_candidates]
    for spaced in (True, False):
        for row in ranked:
            if row in out:
                continue
            shot, sentence = int(row.get("shot", 0)), int(row.get("sentence", 0))
            if shot_counts.get(shot, 0) >= shot_cap or sentence_counts.get(sentence, 0) >= sentence_cap:
                continue
            if spaced and any(abs(float(row["t"]) - float(old["t"])) < MIN_GAP_S for old in out):
                continue
            out.append(row)
            shot_counts[shot] = shot_counts.get(shot, 0) + 1
            sentence_counts[sentence] = sentence_counts.get(sentence, 0) + 1
            if len(out) >= max_candidates:
                return _by_rank(out, ranked)
    return _by_rank(out, ranked)


def cheap_preselect(
    rush: Path,
    candidates: list[tuple[float, float]],
    words: list[dict] | None,
    scenes: list[dict],
    max_candidates: int,
    *,
    offset: float = 0.0,
    threads: int = 0,
    decode_args: list[str] | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    work_height: int = 0,
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Low-resolution sharpness, neighbour motion and exposure pre-selection.

    Returns the capped initial pool and the remaining rows in the same deterministic cheap-quality order.  The latter
    is used only when the strict pool cannot satisfy the unchanged face gates.
    """
    by_time: dict[float, float] = {}
    for look, t in candidates:
        key = round(float(t), 3)
        by_time[key] = max(by_time.get(key, 0.0), float(look))
    times = sorted(by_time)
    decoded: dict[float, np.ndarray] = {}
    decode = (
        grab_many(rush, [round(t + offset, 3) for t in times], PRESELECT_W, threads, decode_args, work_height)
        if decode_args
        else grab_many(rush, [round(t + offset, 3) for t in times], PRESELECT_W, threads, work_height=work_height)
    )
    for keys, rgb in decode:
        if rgb is None:
            continue
        for key in keys:
            decoded[round(key - offset, 3)] = rgb
        if on_progress is not None:
            on_progress(0.35 * len(decoded) / max(1, len(times)), f"cheap metrics {len(decoded)} of {len(times)} frames")
    sentence_spans = _sentence_spans(words)
    sentence_bounds = [b for _a, b in sentence_spans[:-1]]
    shot_bounds = sorted(float(x.get("t", 0.0)) for x in scenes or [])
    rows = []
    for i, t in enumerate(times):
        rgb = decoded.get(t)
        if rgb is None:
            continue
        g = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
        lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
        neighbours = [decoded.get(times[j]) for j in (i - 1, i + 1) if 0 <= j < len(times)]
        motion = [
            float(np.mean(np.abs(g - (n.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)))))
            for n in neighbours
            if n is not None and n.shape == rgb.shape
        ]
        motion_v = float(np.mean(motion)) if motion else 0.0
        mean = float(g.mean())
        clipped = float(np.mean((g <= 8) | (g >= 247)))
        exposure = max(0.05, 1.0 - abs(mean - 120.0) / 120.0) * max(0.05, 1.0 - clipped)
        sharpness = float(lap.var())
        rows.append(
            {
                "t": t,
                "look": by_time[t],
                "shot": _group_at(t, shot_bounds),
                "sentence": _group_at(t, sentence_bounds) if sentence_spans else i,
                "sharpness": sharpness,
                "motion": motion_v,
                "luma": mean,
                "clipped": clipped,
                # a frame in a pause ranks ahead of an equally sharp one mid-word, as in the final score; without it
                # equal rows (a still picture) were ordered by encoder noise and the pause could miss the pool
                "cheap_score": np.log1p(sharpness)
                * exposure
                / (1.0 + motion_v / 32.0)
                * (PAUSE_BONUS if pause_at(t, words) else 1.0),
            }
        )
    initial_rows = select_cheap_candidates(rows, max_candidates)
    chosen = {float(r["t"]) for r in initial_rows}
    ranked = sorted(rows, key=lambda r: (-float(r["cheap_score"]), -float(r["sharpness"]), float(r["motion"]), float(r["t"])))
    initial = [(float(r["look"]), float(r["t"])) for r in initial_rows]
    remaining = [(float(r["look"]), float(r["t"])) for r in ranked if float(r["t"]) not in chosen]
    if on_progress is not None:
        on_progress(0.4, f"preselected {len(initial)} of {len(rows)} candidate frames")
    return initial, remaining


def face_sharpness(rgb: np.ndarray, box: list[float] | None) -> dict | None:
    """Focus and motion blur of the face itself: the variance of the Laplacian on the face crop (``box`` = ``[x0, y0,
    x1, y1]`` px, at the decoded size, so values compare within one take) and the crop's gradient isotropy (a smear
    loses detail across one axis). None when the crop is too small to measure."""
    if box is None:
        return None
    H, W = rgb.shape[:2]
    x0, y0, x1, y1 = (int(round(v)) for v in box)
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if x1 - x0 < 12 or y1 - y0 < 12:
        return None
    g = rgb[y0:y1, x0:x1].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    gx, gy = float(np.var(np.diff(g, axis=1))), float(np.var(np.diff(g, axis=0)))
    return {"sharpness": float(lap.var()), "isotropy": min(gx, gy) / max(1e-6, max(gx, gy))}


def hand_occluder(rgb: np.ndarray, box: list[float] | None) -> float:
    """Cheap skin-area cue for a hand entering the chin/neck region from below or either side."""
    import cv2  # noqa: PLC0415

    if not box or len(box) < 4:
        return 0.0
    x0, y0, x1, y1 = (float(value) for value in box[:4])
    width, height = x1 - x0, y1 - y0
    if width <= 1 or height <= 1:
        return 0.0
    H, W = rgb.shape[:2]
    left, right = max(0, round(x0 - width)), min(W, round(x1 + width))
    top, bottom = max(0, round(y0 + 0.50 * height)), min(H, round(y1 + 1.25 * height))
    if right <= left or bottom <= top:
        return 0.0
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    skin = (ycc[..., 1] > 133) & (ycc[..., 1] < 180) & (ycc[..., 2] > 77) & (ycc[..., 2] < 135) & (ycc[..., 0] > 45)
    yy, xx = np.mgrid[:H, :W]
    face = ((xx - (x0 + x1) / 2) / max(width * 0.62, 1)) ** 2 + ((yy - (y0 + y1) / 2) / max(height * 0.62, 1)) ** 2 <= 1
    neck = (xx > x0 + 0.31 * width) & (xx < x1 - 0.31 * width) & (yy >= y1) & (yy < y1 + 0.65 * height)
    region = np.zeros((H, W), bool)
    region[top:bottom, left:right] = True
    candidate = (skin & region & ~face & ~neck).astype(np.uint8)
    candidate = cv2.morphologyEx(candidate, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, _labels, stats, _ = cv2.connectedComponentsWithStats(candidate, connectivity=8)
    area = 0
    for index in range(1, count):
        x, y, w, _h, pixels = stats[index]
        enters = x <= x0 or x + w >= x1 or y <= y1 + 0.25 * height
        if enters and pixels >= 0.008 * width * height:
            area += int(pixels)
    return float(np.clip(area / max(width * height, 1), 0, 1))


def frame_flattering(record: dict | None, limits: dict | None = None) -> tuple[bool, str | None]:
    """The thumbnail gate on a picked frame's record (`pick_frame_scores`): eyes measured and open against the take,
    mouth closed or smiling (not open, not pursed) and the face at least ``min_face_sharpness`` of the take's
    sharp-face level. A manually chosen frame (``edits.json`` thumbnail.frame) has already passed ``clean_frame``. When
    the picker had to relax its limits for this take, the record's own ``limits`` apply (the stage records a notice)."""
    lim = {**LIMITS, **(limits or {}), **((record or {}).get("limits") or {})}
    if not record:
        return False, "no frame"
    expr = record.get("expression") or {}
    eye_open = record.get("eye_open")
    if integrity.blinked(expr) or integrity.blinked(record):
        return False, "eyes narrowed or closed"
    if record.get("manual") and eye_open is None:
        return True, None
    if eye_open is None or record.get("eyes_measured") is False:
        return False, "eyes not measured (no face landmarks on this frame)"
    if eye_open < float(lim["min_eye_open"]):
        return False, f"eyes narrowed: {eye_open:.2f} of the take's open-eye level (min {float(lim['min_eye_open']):.2f})"
    # The eye-only fallback cannot tell a closed mouth from a syllable.
    mar_v = expr.get("mar")
    if expr.get("mouth_open") is None or mar_v is None:
        return False, "mouth not measured"
    if expr.get("mouth_open") or (
        mar_v > float(lim["max_mouth_open"]) and not real_smile(expr.get("smile"), mar_v, expr.get("jaw_open"))
    ):
        return False, f"mouth open mid-word (MAR {mar_v}, max {float(lim['max_mouth_open']):.2f})"
    if expr.get("pass") is False:
        return False, "expression failed the face checks"
    pucker = record.get("pucker")
    if pucker is not None and pucker > float(lim["max_pucker"]):
        return False, f"lips pursed (pucker {pucker:.2f} > {float(lim['max_pucker']):.2f})"
    rel = record.get("face_sharpness_rel")
    if rel is None:
        return False, "face sharpness not measured"
    if rel < float(lim["min_face_sharpness"]):
        return False, f"soft face: {rel:.2f} of the take's sharpest (min {float(lim['min_face_sharpness']):.2f})"
    return True, None


def frame_scores(src: Path | str, times: list[float], w: int = SCORE_W, work_height: int = 0) -> dict[float, dict]:
    """``quality`` of the frame at each rush time (one sequential decode, `grab_many`)."""
    by_key: dict[float, list[float]] = {}
    for t in times:
        by_key.setdefault(round(float(t), 3), []).append(t)
    out = {}
    for keys, rgb in grab_many(src, list(times), w, work_height=work_height):
        if rgb is not None:
            q = quality(rgb)
            for k in keys:
                for t in by_key.get(k, []):
                    out[t] = q
    return {t: out[t] for t in times if t in out}  # in the order asked (ties rank in that order)


# ------------------------------------------------------------------------------------------------- expression
def ear6(p: np.ndarray, idx: tuple[int, ...]) -> float:
    p1, p2, p3, p4, p5, p6 = (p[i] for i in idx)
    den = 2.0 * float(np.linalg.norm(p1 - p4))
    return (float(np.linalg.norm(p2 - p6)) + float(np.linalg.norm(p3 - p5))) / den if den > 1e-6 else 0.0


def expression(points: np.ndarray, blend: dict[str, float] | None = None) -> dict:
    """Eye/mouth geometry, iris gaze, expressive blendshapes and a scale-free landmark embedding."""
    ears = (ear6(points, LEFT_EYE), ear6(points, RIGHT_EYE))
    ear = min(ears)
    width = float(np.linalg.norm(points[78] - points[308]))
    mar = float(np.linalg.norm(points[13] - points[14])) / width if width > 1e-6 else 0.0
    symmetry = min(ears) / max(ears) if max(ears) > 1e-6 else None
    gaze = None
    if len(points) >= 478:
        offsets = []
        for eye, iris in ((LEFT_EYE, range(468, 473)), (RIGHT_EYE, range(473, 478))):
            a, b = points[eye[0]], points[eye[3]]
            half = 0.5 * float(np.linalg.norm(a - b))
            if half <= 1e-6:
                continue
            centre = (a + b + points[eye[1]] + points[eye[2]] + points[eye[4]] + points[eye[5]]) / 6
            ic = points[list(iris)].mean(0)
            offsets.append(float(np.linalg.norm(ic - centre)) / half)
        if len(offsets) == 2:
            gaze = float(np.mean(offsets))
    mouth_mid = (points[13] + points[14]) / 2
    corner_mid = (points[61] + points[291]) / 2
    smile = float(np.clip(((mouth_mid[1] - corner_mid[1]) / max(width, 1e-6) - 0.01) / 0.08, 0.0, 1.0))
    smile_method = "geometry"
    surprise = cheek = jaw_open = brow_raise = brow_down = pucker = squint = blink = None
    if blend:
        if "mouthSmileLeft" in blend or "mouthSmileRight" in blend:
            smile = (blend.get("mouthSmileLeft", 0.0) + blend.get("mouthSmileRight", 0.0)) / 2
            smile_method = "blendshape"
        cheek = (blend.get("cheekSquintLeft", 0.0) + blend.get("cheekSquintRight", 0.0)) / 2
        eye_wide = (blend.get("eyeWideLeft", 0.0) + blend.get("eyeWideRight", 0.0)) / 2
        jaw_open = blend.get("jawOpen", 0.0)
        brow_raise = blend.get("browInnerUp", 0.0)
        brow_down = (blend.get("browDownLeft", 0.0) + blend.get("browDownRight", 0.0)) / 2
        surprise = (eye_wide + jaw_open) / 2  # raised brows alone are not an expressive thumbnail
        pucker = max(blend.get("mouthPucker", 0.0), blend.get("mouthFunnel", 0.0))
        squint = (blend.get("eyeSquintLeft", 0.0) + blend.get("eyeSquintRight", 0.0)) / 2
        blink = max(blend.get("eyeBlinkLeft", 0.0), blend.get("eyeBlinkRight", 0.0))
    centre = (points[33] + points[263]) / 2
    scale = max(1e-6, float(np.linalg.norm(points[33] - points[263])))
    brow_distance = float(np.linalg.norm(points[107] - points[336])) / scale
    brow_height = float(((points[133, 1] - points[107, 1]) + (points[362, 1] - points[336, 1])) / (2 * scale))
    idx = (10, 33, 133, 159, 145, 263, 362, 386, 374, 61, 291, 78, 308, 13, 14, 152)
    embedding = ((points[list(idx)] - centre) / scale).reshape(-1).astype(float).tolist()
    embedding += [float(smile or 0.0), float(cheek or 0.0), float(surprise or 0.0)]
    return {
        "ear": ear,
        "mar": mar,
        "gaze": gaze,
        "eye_symmetry": symmetry,
        "smile": smile,
        "smile_method": smile_method,
        "cheek": cheek,
        "jaw_open": jaw_open,
        "brow_raise": brow_raise,
        "brow_down": brow_down,
        "brow_distance": brow_distance,
        "brow_height": brow_height,
        "surprise": surprise,
        "pucker": pucker,
        "squint": squint,
        "blink": blink,
        "box": [float(v) for v in (*points[:, :2].min(0), *points[:, :2].max(0))],
        "embedding": embedding,
    }


def _landmarker_measure() -> Measure | None:
    if not mediapipe_available():
        return None
    try:
        from ..models import model_path  # noqa: PLC0415

        path = model_path(LANDMARKER_MODEL)
    except Exception:  # noqa: BLE001 - not downloaded
        return None
    import mediapipe as mp  # noqa: PLC0415
    from mediapipe.tasks.python import BaseOptions, vision  # noqa: PLC0415

    opts = vision.FaceLandmarkerOptions(base_options=BaseOptions(**model_option(path)), num_faces=1, output_face_blendshapes=True)
    lm = vision.FaceLandmarker.create_from_options(opts)

    def measure(t: float, rgb: np.ndarray) -> dict | None:
        H, W = rgb.shape[:2]
        r = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
        if not r.face_landmarks:
            return None
        pts = np.array([(q.x * W, q.y * H) for q in r.face_landmarks[0]], np.float32)
        blend = {c.category_name: c.score for c in r.face_blendshapes[0]} if r.face_blendshapes else None
        return expression(pts, blend)

    measure.close = lm.close  # type: ignore[attr-defined]
    measure.name = "mediapipe-face-landmarker"  # type: ignore[attr-defined]
    measure.per_frame = True  # type: ignore[attr-defined]
    return measure


def _yunet_measure() -> Measure | None:
    from ..engines import face as F  # noqa: PLC0415

    if not F._yunet_probe("cpu"):  # noqa: SLF001
        return None
    sess = F._yunet_session(str(F._model(F.YUNET_MODEL)), "cpu")  # noqa: SLF001

    def measure(t: float, rgb: np.ndarray) -> dict | None:
        faces = F.yunet_detect(sess, rgb, 0.6, 0.3)
        if not faces or not faces[0][1]:
            return None
        box, pts = faces[0]
        g = np.asarray(Image.fromarray(rgb).convert("L"), np.float32)
        span = abs(pts["eye_a"][0] - pts["eye_b"][0])
        r = max(2, int(0.18 * span))
        opens = []
        for e in (pts["eye_a"], pts["eye_b"]):
            x, y = int(e[0]), int(e[1])
            patch = g[max(0, y - r) : y + r, max(0, x - r) : x + r]
            if patch.size:
                opens.append(float(np.abs(np.diff(patch, axis=0)).mean()))  # lids and iris: vertical luma steps
        symmetry = min(opens) / max(opens) if len(opens) == 2 and max(opens) > 1e-6 else None
        return {"ear": min(opens) if opens else None, "mar": None, "gaze": None, "eye_symmetry": symmetry, "smile": None}

    measure.name = "yunet-points"  # type: ignore[attr-defined]
    measure.per_frame = True  # type: ignore[attr-defined]
    return measure


def default_measure() -> Measure | None:
    """The MediaPipe Face Landmarker measure, else the YuNet-points fallback, else None."""
    landmarker = _landmarker_measure()
    if landmarker is not None:
        return landmarker
    yunet = _yunet_measure()
    key = "landmarker" if yunet is not None else "expression"
    if key not in _WARNED:
        if yunet is not None:
            log(
                "WARNING: thumbnails: MediaPipe Face Landmarker/model unavailable; eye openness uses YuNet and "
                "smile/surprise/expression-distance scoring is reduced (install rushes[face] and fetch mediapipe-face-landmarker)"
            )
        else:
            log(
                "WARNING: thumbnails: no optional face landmark engine is available; using analyzed pose plus sharpness/exposure "
                "only (install rushes[face] and fetch mediapipe-face-landmarker)"
            )
        _WARNED.add(key)
    return yunet


def _stats(v: list[float]) -> tuple[float, float] | None:
    a = np.array([x for x in v if x is not None], float)
    if not len(a):
        return None
    med = float(np.median(a))
    return med, max(1e-6, 1.4826 * float(np.median(np.abs(a - med))))


def _neutral_stats(v: list[float]) -> tuple[float, float] | None:
    """Upper-middle geometry is the relaxed baseline: furrowing only makes these two brow measures smaller."""
    stats = _stats(v)
    if stats is None:
        return None
    a = np.asarray(v, float)
    return float(np.percentile(a, 65)), max(stats[1], 0.008)


# ------------------------------------------------------------------------------------------------- pauses
def pause_at(t: float, words: list[dict] | None) -> bool:
    """True when take time ``t`` falls in a pause between words or just after a sentence end."""
    if not words:
        return False
    for w in words:
        if float(w["t0"]) <= t <= float(w["t1"]):
            return False
    for a, b in zip(words, words[1:]):
        if float(a["t1"]) <= t <= float(b["t0"]) and float(b["t0"]) - float(a["t1"]) >= GAP_MIN_S:
            return True
    for w in words:
        if str(w.get("w", "")).rstrip().endswith((".", "?", "!")) and float(w["t1"]) <= t <= float(w["t1"]) + SENTENCE_TAIL_S:
            return True
    return t > float(words[-1]["t1"]) or t < float(words[0]["t0"])


def snap_to_pause(t: float, words: list[dict] | None) -> float:
    """The middle of the nearest pause within ``GAP_SNAP_S`` of ``t`` (or ``t``)."""
    if not words or pause_at(t, words):
        return t
    best = None
    for a, b in zip(words, words[1:]):
        g0, g1 = float(a["t1"]), float(b["t0"])
        if g1 - g0 >= GAP_MIN_S:
            mid = (g0 + g1) / 2
            if abs(mid - t) <= GAP_SNAP_S and (best is None or abs(mid - t) < abs(best - t)):
                best = mid
    return round(best, 3) if best is not None else t


def pause_candidates(words: list[dict] | None, t0: float, t1: float) -> list[float]:
    """Dense take-time samples around real word gaps and sentence tails, clipped to the analyzed face span."""
    if not words:
        return []
    centres = []
    for a, b in zip(words, words[1:]):
        g0, g1 = float(a["t1"]), float(b["t0"])
        if g1 - g0 >= GAP_MIN_S:
            centres.append((g0 + g1) / 2)
    centres += [float(w["t1"]) + min(0.18, SENTENCE_TAIL_S / 2) for w in words if str(w.get("w", "")).endswith((".", "?", "!"))]
    return sorted({round(c + d, 3) for c in centres for d in PAUSE_DENSE_S if t0 <= c + d <= t1})


# ------------------------------------------------------------------------------------------------- picking
def _rush_entry(analysis: dict, rush: Path) -> dict:
    rushes = analysis.get("rushes") or {}
    for r in rushes.values():
        if r.get("rush") == Path(rush).name:
            return r
    return rushes.get("main") or {}


def _spread(v: np.ndarray) -> float:
    return max(POSE_FLOOR, 1.4826 * float(np.median(np.abs(v - np.median(v)))))


def look_scores(faces: list[dict]) -> list[float]:
    """Eye contact combining the take's usual lens pose with an absolute near-frontal preference."""
    yaws = np.array([s["yaw"] for s in faces if s.get("yaw") is not None], float)
    pitches = np.array([s["pitch"] for s in faces if s.get("pitch") is not None], float)
    my, sy = (float(np.median(yaws)), _spread(yaws)) if len(yaws) else (0.0, 1.0)
    mp_, sp = (float(np.median(pitches)), _spread(pitches)) if len(pitches) else (0.0, 1.0)
    out = []
    for s in faces:
        dy = 0.0 if s.get("yaw") is None else (s["yaw"] - my) / sy
        dp = 0.0 if s.get("pitch") is None else (s["pitch"] - mp_) / sp
        relative = float(np.exp(-(dy * dy + dp * dp) / 2))
        ay = 0.0 if s.get("yaw") is None else float(s["yaw"]) / YAW_FRONTAL
        ap = 0.0 if s.get("pitch") is None else float(s["pitch"]) / PITCH_FRONTAL
        frontal = float(np.exp(-(ay * ay + ap * ap) / 2))
        out.append(float(np.sqrt(relative * frontal)))
    return out


def whole_head_visible(row: dict, step: int = 0) -> bool:
    """Whether an analysed face box leaves conservative room for hair above and jaw/ears at both source edges."""
    box = row.get("box")
    if not isinstance(box, (list, tuple)) or len(box) < 4:
        return False
    x, y, width, height = (float(value) for value in box[:4])
    top_face_heights, top_margin, side_margin = WHOLE_HEAD_STEPS[step]
    return (
        width > 0
        and height > 0
        and y - top_face_heights * height >= top_margin
        and y + height < 1.0
        and x >= max(0.01, side_margin)
        and x + width <= 1.0 - max(0.01, side_margin)
    )


def whole_head_filter(rows: list[dict], step: int = 0) -> list[dict]:
    """Apply the source-frame headroom and side-margin gate without changing row order."""
    return [row for row in rows if whole_head_visible(row, step)]


@functools.cache
def _src_fps(rush: str) -> float:
    from ..media import fps_of, probe, video_stream  # noqa: PLC0415

    try:
        return float(fps_of(video_stream(probe(Path(rush))) or {})) or 25.0
    except Exception:  # noqa: BLE001
        return 25.0


def eye_contact(m: dict | None, pose: float) -> dict:
    """Hard eye-contact decision and score: iris first, pose plus eye symmetry as the fallback."""
    symmetry = None if not m else m.get("eye_symmetry")
    gaze = None if not m else m.get("gaze")
    if gaze is not None:
        score = float(np.exp(-0.5 * (float(gaze) / 0.26) ** 2) * np.sqrt(max(0.0, pose)))
        return {
            "pass": bool(float(gaze) <= IRIS_GAZE_MAX and pose >= 0.20),
            "score": score,
            "method": "iris-landmarks",
            "iris_offset": round(float(gaze), 4),
            "eye_symmetry": None if symmetry is None else round(float(symmetry), 4),
        }
    sym_ok = symmetry is None or float(symmetry) >= EYE_SYMMETRY_MIN
    sym_score = 0.82 if symmetry is None else float(np.clip(symmetry, 0.0, 1.0))
    return {
        "pass": bool(pose >= MIN_LOOK and sym_ok),
        "score": float(pose * sym_score),
        "method": "pose-eye-symmetry" if symmetry is not None else "pose-only",
        "iris_offset": None,
        "eye_symmetry": None if symmetry is None else round(float(symmetry), 4),
    }


def _brow_state(m: dict, brow: dict[str, tuple[float, float] | None] | None) -> dict:
    """Auditable furrow estimate from blendshapes and deviations below the take's neutral brow geometry."""
    down = m.get("brow_down")
    inner_up = m.get("brow_raise")
    blend_furrow = max(0.0, float(down or 0.0) - 0.35 * float(inner_up or 0.0))
    terms = [blend_furrow]
    for key in ("brow_distance", "brow_height"):
        stats = (brow or {}).get(key)
        value = m.get(key)
        if stats is None or value is None:
            continue
        baseline, spread = stats
        z = (baseline - float(value)) / max(spread, 0.008)
        terms.append(float(np.clip((z - 1.5) / 2.0, 0.0, 1.0)))
    furrow = max(terms)
    return {
        "pass": bool(furrow <= BROW_FURROW_MAX),
        "furrow": round(furrow, 4),
        "down": None if down is None else round(float(down), 4),
        "inner_up": None if inner_up is None else round(float(inner_up), 4),
        "inner_distance": None if m.get("brow_distance") is None else round(float(m["brow_distance"]), 4),
        "height": None if m.get("brow_height") is None else round(float(m["brow_height"]), 4),
    }


def expression_score(
    m: dict | None,
    ear: tuple | None,
    mar: tuple | None,
    brow: dict[str, tuple[float, float] | None] | None = None,
    *,
    between_words: bool = False,
    closed_mouth_fallback: bool = False,
    open_level: float | None = None,
    limits: dict | None = None,
) -> dict:
    """Hard expression gate. Smiles win; the last resort may relax the brow gate. ``open_level``:
    the take's open-eye EAR (75th percentile); an EAR under ``min_eye_open`` of it is a squint and is rejected like a
    blink. Pursed lips (``pucker`` over ``max_pucker``) are rejected like an open mouth."""
    lim = {**LIMITS, **(limits or {})}
    if not m:
        return {
            "pass": True,
            "score": 0.72,
            "energy": 0.0,
            "eyes": None,
            "mar": None,
            "mouth_rel": None,
            "mouth_open": None,
            "smile": None,
            "brow": None,
        }
    eyes = 1.0
    if ear and m.get("ear") is not None:
        r = m["ear"] / ear[0] if ear[0] > 1e-9 else 1.0
        if r < EAR_REJECT:
            return {
                "pass": False,
                "score": 0.0,
                "energy": 0.0,
                "eyes": round(float(r), 4),
                "mar": m.get("mar"),
                "mouth_rel": None,
                "mouth_open": False,
                "smile": m.get("smile"),
                "brow": _brow_state(m, brow),
                "reason": "blink",
            }
        eyes = float(np.clip(r, 0.12 if closed_mouth_fallback else 0.0, 1.0))
    mouth_rel = None
    if mar and m.get("mar") is not None:
        spread = max(mar[1], MOUTH_SPREAD_FLOOR, 0.05 * mar[0])
        rel = (m["mar"] - mar[0]) / spread  # 0 = this speaker's usual mouth, negative = more closed
        mouth_rel = float(rel)
    mar_value = m.get("mar")
    jaw = m.get("jaw_open")
    smiling = real_smile(m.get("smile"), mar_value, m.get("jaw_open"))
    mouth_open = bool(
        (mar_value is not None and float(mar_value) > float(lim["max_mouth_open"]) and not smiling)
        or (jaw is not None and float(jaw) > JAW_OPEN_MAX)
    )
    pucker = m.get("pucker")
    pursed = pucker is not None and float(pucker) > float(lim["max_pucker"])
    blink = m.get("blink")
    eye_open = None
    if open_level and m.get("ear") is not None:
        eye_open = float(m["ear"]) / open_level
    brow_state = _brow_state(m, brow)
    smile = max(
        float(np.clip(m.get("smile") or 0.0, 0.0, 1.0)),
        0.75 * float(np.clip(m.get("cheek") or 0.0, 0.0, 1.0)),
    )
    energy = smile
    common = {
        "energy": round(energy, 4),
        "eyes": round(eyes, 4),
        "mar": None if mar_value is None else round(float(mar_value), 4),
        "mouth_rel": None if mouth_rel is None else round(mouth_rel, 4),
        "mouth_open": mouth_open,
        "jaw_open": None if jaw is None else round(float(jaw), 4),
        "smile": None if m.get("smile") is None else round(float(m["smile"]), 4),
        "smile_method": m.get("smile_method"),
        "brow": brow_state,
        "pause": bool(between_words),
        "pucker": None if pucker is None else round(float(pucker), 4),
        "blink": None if blink is None else round(float(blink), 4),
        "eye_open": None if eye_open is None else round(eye_open, 4),
    }
    if mouth_open:
        return {"pass": False, "score": 0.0, **common, "reason": "open_mouth"}
    if pursed:
        return {"pass": False, "score": 0.0, **common, "reason": "pursed_lips"}
    if integrity.blinked(m):
        return {"pass": False, "score": 0.0, **common, "reason": "blink"}
    if eye_open is not None and eye_open < float(lim["min_eye_open"]):
        return {"pass": False, "score": 0.0, **common, "reason": "squint"}
    if not brow_state["pass"] and not closed_mouth_fallback:
        return {"pass": False, "score": 0.0, **common, "reason": "brow_furrow"}
    # Auditable engagement: open eyes and a moderate-to-high smile lead; a slightly raised brow helps, while a
    # dropped jaw never does. Hard rejects above keep blinks and mid-word mouths out before this ranking term.
    smile_term = float(np.clip(smile / 0.65, 0.0, 1.0))
    brow_term = float(np.clip((float(m.get("brow_raise") or 0.0) + 0.05) / 0.45, 0.0, 1.0))
    blink_term = 1.0 - float(np.clip(float(blink or 0.0) / 0.35, 0.0, 1.0))
    jaw_term = 1.0 - float(np.clip(float(jaw or 0.0) / JAW_OPEN_MAX, 0.0, 1.0))
    engagement = 0.38 * eyes + 0.34 * smile_term + 0.12 * brow_term + 0.10 * blink_term + 0.06 * jaw_term
    rank_energy = 0.80 * smile_term + 0.12 * blink_term + 0.08 * jaw_term
    score = eyes * (0.38 + 1.75 * rank_energy)
    common["breakdown"] = {
        "eyes_open": round(eyes, 4),
        "smile": round(smile_term, 4),
        "brow_raise": round(brow_term, 4),
        "blink_low": round(blink_term, 4),
        "jaw_closed": round(jaw_term, 4),
        "engagement": round(engagement, 4),
        "rank_energy": round(rank_energy, 4),
    }
    if closed_mouth_fallback and not brow_state["pass"]:
        score *= 0.55
    return {"pass": True, "score": float(score), **common, "expression": "smile" if smile >= 0.25 else "neutral"}


def expression_weight(m: dict | None, ear: tuple | None, mar: tuple | None, *, between_words: bool = False) -> float:
    """Compatibility scalar for callers/tests; ``expression_score`` supplies the auditable components."""
    return float(expression_score(m, ear, mar, between_words=between_words)["score"])


def expression_distance(a: dict | None, b: dict | None) -> float | None:
    """RMS landmark/blendshape distance, or a compact metric-vector fallback."""
    if not a or not b:
        return None
    if a.get("embedding") is not None and b.get("embedding") is not None:
        x, y = np.asarray(a["embedding"], float), np.asarray(b["embedding"], float)
        if x.shape == y.shape and x.size:
            return float(np.sqrt(np.mean((x - y) ** 2)))
    pairs = [
        (float(a[k]), float(b[k])) for k in ("ear", "mar", "smile", "surprise") if a.get(k) is not None and b.get(k) is not None
    ]
    return float(np.sqrt(np.mean([(x - y) ** 2 for x, y in pairs]))) if pairs else None


def pick_frames(
    analysis: dict,
    rush: Path,
    n: int,
    words: list[dict] | None = None,
    measure: Measure | None | bool = True,
    limits: dict | None = None,
    max_candidates: int = 48,
    decode_args: list[str] | None = None,
) -> list[float]:
    """Up to ``n`` rush times of eyes-to-camera, eyes-open, energetic sharp real frames (see the module doc).
    ``words``: the take's words (take time) for pause preference; ``measure``: an expression measure, ``True`` for
    `default_measure`, ``None``/``False`` for none."""
    return [
        float(row["t"])
        for row in pick_frame_scores(
            analysis, rush, n, words, measure, limits, max_candidates=max_candidates, decode_args=decode_args
        )
    ]


GLIMPSE_SHARE = 0.05  # of the edit's samples: below it a face is a glimpse, not somebody on camera
SURE_FACE = 0.8  # YuNet's score for a real face; its lookalikes (a glove, a helmet, a bolt pattern) stay below


def presenter_faces(rush: dict, windows: list[tuple[float, float]] | None, spoken: bool | None = None) -> list[dict]:
    """The whole take's face track when a presenter appears in the edit, else nothing.

    A face track alone is no presenter. Without one the pictures come from the edit's best shots (`rushes.thumbs.pictures`)
    instead of a portrait search that such footage cannot pass. Two kinds of track are set aside: a weak and rare glimpse
    (a detail that looks like a face), and, when nobody speaks (``spoken`` False: the take has a transcript and it is
    empty), people who hardly ever turn to the camera."""
    track = rush.get("faces") or []
    boxes = [sample for sample in track if sample.get("box")]
    if not boxes:
        return []
    if windows is not None:
        edit = [sample for sample in track if any(start <= sample["t"] < end for start, end in windows)]
        seen = [sample for sample in edit if sample.get("box")]
        if not seen:
            return []
        limit = GLIMPSE_SHARE * len(edit)
        scores = [sample.get("score") for sample in seen]
        if len(seen) < limit and all(score is not None and score < SURE_FACE for score in scores):
            return []
        if spoken is False and sum(bool(sample.get("frontal", True)) for sample in seen) < limit:
            return []
    # YuNet can briefly lock onto a small, stationary detail. Require all four signs
    # (rare, stationary, small and weak) before discarding an otherwise valid track.
    jitter = (rush.get("face_stats") or {}).get("jitter")
    if (
        rush.get("face_engine") == "face/yunet"
        and len(boxes) < 0.01 * len(track)
        and jitter is not None
        and jitter < 0.002
        and all(s.get("score") is not None and s["score"] < 0.7 and s["box"][3] < 0.12 for s in boxes)
    ):
        return []
    return boxes


def clear(t: float, excluded: list[tuple[float, float]]) -> bool:
    return not any(a - 0.2 <= t <= b + 0.2 for a, b in excluded)


def kept(t: float, windows: list[tuple[float, float]]) -> bool:
    """Keep the middle of very short shots too. Piece ends are exclusive."""
    return any(a <= t < b and min(t - a, b - t) >= min(0.2, (b - a) / 4) for a, b in windows)


def exclusions(rush: dict) -> list[tuple[float, float]]:
    return take_spans(rush) + [(s["t"], s["t"]) for s in rush.get("scenes") or []]


def clean_frame(rush: Path | str, t: float, face: list[float] | None = None) -> bool:
    """Check a hand-picked frame or screen panel that bypassed the automatic search."""
    t = round(t, 3)
    if t < 0 or (face and not whole_head_visible({"box": face}, -1)):
        return False
    frames = {
        at: rgb
        for times, rgb in grab_many(rush, [max(0, t - 0.2), t, t + 0.2], MEASURE_W if face else PRESELECT_W)
        if rgb is not None
        for at in times
    }
    views = {at: integrity.sample(rgb) for at, rgb in frames.items()}
    if t not in views or integrity.broken(views[t], face) or t in integrity.transitions(views):
        return False
    return not face or clear_expression(t, frames[t])


def clear_expression(t: float, rgb: np.ndarray) -> bool:
    """A chosen portrait needs measured eyes and mouth, even without a face track."""
    if not (measure := default_measure()):
        return False
    try:
        m = measure(t, rgb) or {}
        return m.get("ear") is not None and m.get("mar") is not None and expression_score(m, None, None)["pass"]
    finally:
        if close := getattr(measure, "close", None):
            close()


def clear_portraits(t: float, image: Image.Image, faces: list[list[float]]) -> bool:
    """Check faces first found on the full picture, in pixel coordinates."""
    rgb = np.asarray(image.convert("RGB"))
    view = integrity.sample(rgb)
    for face in faces:
        box = [v / d for v, d in zip(face, image.size * 2, strict=True)]
        if not whole_head_visible({"box": box}, -1) or integrity.broken(view, box):
            return False
        if not clear_expression(t, _around(rgb, face)):
            return False
    return True


def pick_frame_scores(
    analysis: dict,
    rush: Path,
    n: int,
    words: list[dict] | None = None,
    measure: Measure | None | bool = True,
    limits: dict | None = None,
    need: int | None = None,
    threads: int = 0,
    on_progress: Callable[[float, str], None] | None = None,
    max_candidates: int = 48,
    decode_args: list[str] | None = None,
    work_height: int = 0,
    windows: list[tuple[float, float]] | None = None,
    moments: list[tuple[float, float]] | None = None,
    excluded: list[tuple[float, float]] | None = None,
    position: str = "auto",
    minimum: int = 10,
    steps_s: dict[str, float] | None = None,
    view: Callable[[np.ndarray, list[list[float]]], tuple[int, int, int, int]] | None = None,
    pictures_only: bool = False,
    height_share: float = 0.47,
    headline: list[str] | None = None,
    screens: list[tuple[float, float]] | None = None,
    unusable: list[dict] | None = None,
    loud: list[tuple[float, float]] | None = None,
    outside: list[float] | None = None,
) -> list[dict]:
    """The same picks as :func:`pick_frames`, with the auditable components used to rank every returned frame.
    ``windows`` (edit shots), ``moments`` (story beats) and ``excluded`` (privacy and holds) are take-time spans.
    ``outside`` receives a clearly stronger outtake's time for a notice only. It never competes for a slot.
    ``position`` locates the headline, ``minimum`` is the perceptual hash distance between views and ``view(rgb, face
    boxes)`` gives the part of a frame that the cover shows (the whole frame by default): a picture is judged on that part.
    ``pictures_only``: no search for a presenter's portrait; the edit's pictures and portraits of whoever is in them
    compete on one scale (`rushes.thumbs.pictures`). ``height_share`` and ``headline``: the room and the words of the headline.
    ``loud``: the take-time spans the cut kept for their sound, only noted. ``screens``: the ones that show a recorded screen. Every picture's ``strength`` is its score before what the
    edit prefers (a story moment, a shot the video shows), and ``scene`` the same without what a portrait adds.
    ``unusable`` receives the best record of each shot without a usable picture.
    ``limits``: ``min_eye_open``, ``max_pucker``, ``min_face_sharpness``, ``max_mouth_open`` (``LIMITS`` by default).
    ``need``: how many picks must meet the limits (default ``n``); when fewer do, the limits relax step by step
    (`relax_steps`) and every record carries the ``limits`` and ``relax_step`` it was chosen under. ``threads``: the
    decoder's threads (0 = ffmpeg's own). ``on_progress(fraction, what)``: called as frames are read and measured.
    ``work_height`` (``thumbnails.work_height``): every frame decoded for scoring is at most this tall (0 = no limit)."""
    if n <= 0 or windows == []:
        return []
    r = _rush_entry(analysis, rush)
    off = float(r.get("offset") or 0.0)
    excluded = [*(excluded or []), *exclusions(r)]
    scenes = [float(scene["t"]) for scene in r.get("scenes") or []]

    def allowed(t: float) -> bool:
        t = round(t + off, 3) - off
        return t + off >= 0 and clear(t, excluded) and (windows is None or kept(t, windows))

    track = list(r.get("faces") or [])
    faces = [] if pictures_only else presenter_faces(r, windows)
    if faces:
        other = []
        if outside is not None and windows:
            other = [
                f
                for f in faces
                if f["t"] + off >= 0
                and clear(f["t"], excluded)
                and pictures.outside_edit(f["t"], windows) > 0.2
                and whole_head_visible(f)
            ]
        faces = [f for f in faces if allowed(f["t"])]
        if not faces:
            return []
        meas = default_measure() if measure is True else (measure or None)
        try:
            picked = _pick_faces(
                faces,
                rush,
                n,
                off,
                words,
                meas,
                {**LIMITS, **(limits or {})},
                need,
                threads,
                on_progress,
                max_candidates,
                list(r.get("scenes") or []),
                decode_args,
                work_height,
                steps_s,
                allowed=allowed,
                other=other,
                outside=outside,
            )
            summary = ", ".join(f"{float(row['t']):.3f}s={float(row['total']):.4f}" for row in picked[:6])
            if summary:
                log(f"thumbnails: picked {summary}")
            return picked
        finally:
            close = getattr(meas, "close", None)
            if close:
                close()
    if windows is None:
        times = [float(s["t"]) for s in [*track, *(r.get("activity") or [])]]
        windows = [(min(times), max(times))] if times else []
    plan = pictures.samples(windows, moments or [], excluded or [], max_candidates, off)
    boxed = [sample for sample in track if sample.get("box") and (sample.get("score") or 0) >= pictures.SURE_FACE]
    if pictures_only:
        for t, shot in pictures.portraits([f for f in boxed if allowed(f["t"])], windows, scenes, off).items():
            plan.setdefault(t, (shot, 0.0))
    plan = {t: value for t, value in plan.items() if allowed(t - off)}
    inside = set(plan)
    if outside is not None:
        # Compare a bounded sample independently, so no outtake can displace a kept view, even by hash.
        def away(t: float) -> bool:
            return t + off >= 0 and clear(t, excluded) and pictures.outside_edit(t, windows) > 0.2

        other = [f for f in boxed if away(f["t"])]
        extra = pictures.portraits(other, windows, scenes, off, budget=pictures.MAX_FAR)
        for s in sorted(r.get("activity") or [], key=lambda s: -float(s.get("value") or 0)):
            if len(extra) >= pictures.MAX_FAR:
                break
            if away(s["t"]):
                extra.setdefault(round(s["t"] + off, 3), -1)
        plan.update({t: (shot, 0.0) for t, shot in extra.items()})
    rows: list[dict] = []
    views = {}
    previews = {}
    written: dict[tuple[bool, int, int], list[tuple[float, list[burned.Box]]]] = {}  # per camera shot: when looked, what is there
    whole: dict[float, np.ndarray] = {}  # two crops of one still scene are no two pictures
    palettes: dict[float, np.ndarray] = {}
    shown: dict[float, bytes] = {}  # each frame, small enough to keep
    cuts = [t + off for t in scenes]
    meas = (default_measure() if measure is True else measure or None) if boxed and pictures_only else None
    hint = _face_hints() if pictures_only else None
    probes = [t for t in integrity.probes(plan) if t >= 0 and clear(t - off, excluded)]
    for ts, rgb in grab_many(rush, [*plan, *probes], PICTURE_W, threads, decode_args, work_height):
        if rgb is None:
            continue
        # Several timestamps can share a decoded frame. A probe must never hide a kept candidate.
        t = min(ts, key=lambda at: (at not in inside, at not in plan))
        views[t] = integrity.sample(rgb)
        if t not in plan:
            continue
        shot, story = plan[t]
        people = _people_at(boxed, t - off, rgb.shape)
        frame_h, frame_w = rgb.shape[:2]
        sure = [face["box"] for face in people if face["box"][3] >= pictures.SMALL_FACE * frame_h]
        face = [v / d for v, d in zip(sure[0], (frame_w, frame_h) * 2, strict=True)] if sure else None
        if integrity.broken(views[t], face) or (face and not whole_head_visible({"box": face}, -1)):
            continue
        looks = (meas(t, _around(rgb, sure[0])) or {}) if meas and sure else None
        if looks and integrity.blinked(looks):
            continue
        crops = {view(rgb, boxes) for boxes in ([], sure)} if view else {(0, 0, frame_w, frame_h)}
        hints = hint(rgb) if hint else []
        screen = any(a <= t - off <= b for a, b in screens or [])
        text = []
        if pictures_only and not screen:  # a counter stays in its place while a camera shot lasts: not read in every frame
            reads = written.setdefault((t in inside, shot, sum(cut <= t for cut in cuts)), [])
            if len(reads) < burned.LOOKS or t - reads[-1][0] >= TEXT_EVERY_S:
                reads.append((t, burned.text_boxes(rgb)))
            text = burned.steady([boxes for _t, boxes in reads[-burned.LOOKS :]])
        if text:  # the same picture closer, without the counter or the clock in its corner
            for x, y, w, h in list(crops):
                where = pictures.subject_map(np.ascontiguousarray(rgb[y : y + h, x : x + w]))
                closer = burned.clear_view((x, y, w, h), text, where)
                if closer and all(burned.within(box, closer) for box in sure):
                    crops.add(closer)
        wide = max(w for _x, _y, w, _h in crops)
        if pictures_only and not screen and not sure:  # a small subject is hard to see in a feed: also closer on it
            for x, y, w, h in list(crops):
                where = pictures.subject_map(np.ascontiguousarray(rgb[y : y + h, x : x + w]))
                closer = pictures.closer_view((x, y, w, h), where)
                if closer:
                    crops.add(closer)
        framings: dict[bool, tuple[dict, np.ndarray]] = {}  # the best wide view and the best close one
        for x, y, w, h in sorted(crops, reverse=True):  # the whole view, and closer on the person
            part = np.ascontiguousarray(rgb[y : y + h, x : x + w])
            inside_part = [{**face, "box": [face["box"][0] - x, face["box"][1] - y, *face["box"][2:]]} for face in people]
            scored, preview = pictures.picture(
                part,
                quality(rgb),
                position,
                inside_part,
                looks,
                height_share,
                [[b[0] - x, b[1] - y, *b[2:]] for b in hints],
                screen,
                burned.inside(text, (x, y, w, h)),
            )
            close = w < 0.8 * wide
            if close not in framings or scored["total"] > framings[close][0]["total"]:
                scored.update(view=[x / frame_w, y / frame_h, w / frame_w, h / frame_h], close=close)
                framings[close] = scored, preview
        whole[t] = np.asarray(Image.fromarray(rgb).resize((24, 14)), np.float32)
        palettes[t] = pictures.palette(rgb)
        packed = io.BytesIO()
        Image.fromarray(rgb).save(packed, "JPEG", quality=95)
        shown[t] = packed.getvalue()
        for scored, _preview in framings.values():
            scored["strength"] = scored["total"]
            scored["total"] *= 1 + STORY * story
        (metrics, previews[t]), *others = sorted(framings.values(), key=lambda framing: -framing[0]["total"])
        rows.append(
            {
                "t": t,
                "shot": shot,
                "camera": sum(cut <= t for cut in cuts),
                "in_edit": t in inside,
                "screen": screen,
                "story": story,
                "loud": any(a <= t - off <= b for a, b in loud or []),
                "transition": False,
                "instead": others[0] if others else None,
                "pose": None,
                "eye_contact": None,
                "expression": None,
                **metrics,
            }
        )
        if on_progress:
            on_progress(len(rows) / len(plan), "scoring pictures")
    if close_measure := getattr(meas, "close", None):
        close_measure()

    bad = integrity.transitions(views)
    rows = [row for row in rows if row["t"] not in bad]

    def words_factor(row: dict) -> float:
        from .assemble import _ocr_rows  # noqa: PLC0415 - the one OCR wrapper; optional engine

        part = Image.open(io.BytesIO(shown[row["t"]])).convert("RGB")
        x, y, w, h = row["view"]
        part = part.crop([round(at * side) for at, side in zip((x, y, x + w, y + h), part.size * 2, strict=True)])
        return pictures.words_in_picture(_ocr_rows(part), part.size, headline or [], bool(row.get("screen")))

    kept_rows = [row for row in rows if row["in_edit"]]
    picked = pictures.distinct(kept_rows, previews, n, minimum, words_factor if pictures_only else None, unusable, whole)
    if outside is not None:
        ours = [palettes[row["t"]] for row in kept_rows]
        alternatives = [
            row
            for row in rows
            if not row["in_edit"]
            and (
                pictures.outside_edit(row["t"] - off, windows) <= pictures.NEAR_EDIT_S
                or pictures.resemblance(palettes[row["t"]], ours) >= pictures.SAME_PLACE
            )
        ]
        best = pictures.distinct(alternatives, previews, 1, minimum, words_factor if pictures_only else None)
        if best and best[0]["strength"] > PICTURE_GAIN * max((row["strength"] for row in picked), default=0):
            outside.append(round(best[0]["t"] - off, 3))
    for row in rows:
        row.pop("instead", None)
    return picked


TEXT_EVERY_S = 2.0  # text burned into the footage is looked for this often once it is known
FACE_HINT = 0.35  # detector score from which words stay off a place


def _face_hints() -> Callable[[np.ndarray], list[list[float]]] | None:
    """The face detector at a low threshold: boxes in pixels of what may be a face (a visor, a mask, a face from the
    side). Too uncertain for a portrait, good enough to keep the headline off it. None when it cannot run here."""
    from ..engines import face as F  # noqa: PLC0415

    try:
        if not F._yunet_probe("cpu"):  # noqa: SLF001
            return None
        session = F._yunet_session(str(F._model(F.YUNET_MODEL)), "cpu")  # noqa: SLF001
    except Exception:  # noqa: BLE001 - an optional engine or model
        return None

    def hints(rgb: np.ndarray) -> list[list[float]]:
        found = F.yunet_detect(session, rgb, FACE_HINT, 0.3)
        return [[float(v) for v in box[:4]] for box, _points in found if box[3] >= 0.08 * rgb.shape[0]]

    return hints


def _around(rgb: np.ndarray, box: list[float]) -> np.ndarray:
    """The face with its head and shoulders: the landmarks miss a small face in a whole frame."""
    x, y, w, h = box
    part = rgb[max(0, int(y - 0.8 * h)) : int(y + 1.8 * h), max(0, int(x - w)) : int(x + 2 * w)]
    return np.ascontiguousarray(part)


def _people_at(boxed: list[dict], t: float, shape: tuple[int, ...]) -> list[dict]:
    """The analysis' face at take time ``t``: its box in the pixels of a frame of ``shape``, and its yaw."""
    near = min(boxed, key=lambda sample: abs(float(sample["t"]) - t), default=None)
    if near is None or abs(float(near["t"]) - t) > 0.15:
        return []
    x, y, w, h = near["box"][:4]
    return [{"box": [x * shape[1], y * shape[0], w * shape[1], h * shape[0]], "yaw": near.get("yaw")}]


def _pick_faces(
    faces: list[dict],
    rush: Path,
    n: int,
    off: float,
    words: list[dict] | None,
    meas: Measure | None,
    limits: dict | None = None,
    need: int | None = None,
    threads: int = 0,
    on_progress: Callable[[float, str], None] | None = None,
    max_candidates: int = 48,
    scenes: list[dict] | None = None,
    decode_args: list[str] | None = None,
    work_height: int = 0,
    steps_s: dict[str, float] | None = None,
    *,
    allowed: Callable[[float], bool],
    other: list[dict],
    outside: list[float] | None,
) -> list[dict]:
    all_faces = faces
    whole_head_faces = whole_head_filter(all_faces)
    log(f"thumbnails: {len(whole_head_faces)} of {len(all_faces)} frames pass the whole-head filter")
    target = min(MIN_WHOLE_HEAD_FRAMES, len(all_faces))
    for step in range(1, len(WHOLE_HEAD_STEPS)):
        if len(whole_head_faces) >= target:
            break
        whole_head_faces = whole_head_filter(all_faces, step)
        log(f"thumbnails: relaxed whole-head filter to step {step} ({len(whole_head_faces)} frames pass)")
    faces = whole_head_faces
    if not faces:
        return []
    steps = relax_steps(limits)
    lim = steps[0]
    looks = look_scores(faces)
    t0, t1 = float(faces[0]["t"]), float(faces[-1]["t"])
    all_cand = [(lk, float(s["t"])) for lk, s in zip(looks, faces)]
    for t in pause_candidates(words, t0, t1):
        if not allowed(t):
            continue
        j = min(range(len(faces)), key=lambda i: abs(float(faces[i]["t"]) - t))
        all_cand.append((looks[j], t))
    started = time.monotonic()
    initial, remaining = cheap_preselect(
        rush,
        all_cand,
        words,
        list(scenes or []),
        max(1, int(max_candidates)),
        offset=off,
        threads=threads,
        decode_args=decode_args,
        on_progress=on_progress,
        work_height=work_height,
    )
    if steps_s is not None:
        steps_s["cheap"] = time.monotonic() - started
    cand = [(lk, t) for lk, t in initial if lk >= MIN_LOOK]
    fallback_cand = list(initial)
    # Every frame the picker looks at is reduced on arrival to what it needs: the measure, the face-crop focus and
    # the frame quality (keyed by take time). Frames come in batches from one sequential decode (`grab_many`); a time
    # no batch covered is grabbed on its own. Nothing keeps the frames themselves (a minute of 960 px frames is GBs).
    measured: dict[float, dict | None] = {}
    views: dict[float, np.ndarray] = {}
    broken: set[float] = set()
    boxes: dict[float, list[float]] = {}
    sharp: dict[float, dict | None] = {}
    qual: dict[float, dict | None] = {}  # None: no frame at that time
    per_frame = bool(getattr(meas, "per_frame", False))  # the measure ignores the time: one call per decoded frame

    def fill(t: float, rgb: np.ndarray | None, memo: dict | None = None) -> None:
        key = round(t, 3)
        if rgb is None:
            measured[key] = sharp[key] = qual[key] = None
            return
        if memo is not None and "m" in memo:
            m = memo["m"]
        else:
            m = meas(t + off, rgb) if meas else None
            if memo is not None:
                memo["m"] = m
        box = (m or {}).get("box")
        height, width = rgb.shape[:2]
        if box:
            x0, y0, x1, y1 = box
            boxes[key] = [x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height]
        else:
            near = min(all_faces if allowed(t) or not other else other, key=lambda f: abs(float(f["t"]) - t))
            boxes[key] = list(near["box"][:4])
        views[key] = integrity.sample(rgb)
        if not whole_head_visible({"box": boxes[key]}, -1) or integrity.broken(views[key], boxes[key]):
            measured[key] = sharp[key] = qual[key] = None
            return
        if m is not None:
            m = {**m, "hand_occluder": hand_occluder(rgb, box)}
        measured[key] = m
        x, y, w, h = boxes[key]
        sharp[key] = face_sharpness(rgb, [x * width, y * height, (x + w) * width, (y + h) * height])
        qual[key] = quality(rgb)

    seen = [0, 0]  # frames read, frames asked for (progress)

    def prefetch(times: list[float]) -> None:
        """Read the frames of these take times that are not known yet, in one decode."""
        by_rush: dict[float, list[float]] = {}
        for t in times:
            if round(t, 3) not in qual:
                by_rush.setdefault(round(t + off, 3), []).append(t)
        if not by_rush:
            return
        batch_started = time.monotonic()
        probes = integrity.probes(by_rush, (round(t + off, 3) for t in views))
        for probe in probes:
            if allowed(probe - off):
                by_rush.setdefault(probe, [])
        seen[1] += len(by_rush)
        for keys, rgb in grab_many(rush, list(by_rush), MEASURE_W, threads, decode_args=decode_args, work_height=work_height):
            seen[0] += len(keys)
            if on_progress is not None:  # the first pass is most of the work; refinement adds a little at the end
                on_progress(min(0.99, seen[0] / max(1, seen[1])), f"measured {seen[0]} of {seen[1]} candidate frames")
            memo: dict | None = {} if per_frame else None
            for k in keys:
                k = round(k, 3)
                if not by_rush.get(k) and rgb is not None:
                    views[round(k - off, 3)] = integrity.sample(rgb)
                for t in by_rush.get(k, []):
                    if round(t, 3) not in qual:
                        fill(t, rgb, memo)
        broken.update(integrity.transitions(views))
        if steps_s is not None:
            steps_s["measure"] = steps_s.get("measure", 0.0) + time.monotonic() - batch_started

    def known(t: float) -> None:
        if round(t, 3) not in qual:
            fill(t, grab_rgb(rush, round(t + off, 3), work_height=work_height))

    def m_at(t: float) -> dict | None:
        known(t)
        return measured[round(t, 3)]

    def face_q(t: float) -> dict | None:
        """Face-crop focus at ``t``: on the landmark box when measured, else on the analysis track's face box."""
        known(t)
        return sharp[round(t, 3)]

    ear = mar = None
    open_level = None
    brow: dict[str, tuple[float, float] | None] | None = None
    # Only kept samples set the baseline for eye openness, mouth and brows. A good outtake cannot change it.
    face_times = sorted(float(row["t"]) for row in faces)
    sample_count = min(SAMPLE, len(face_times))
    sample = [face_times[round(i * (len(face_times) - 1) / max(sample_count - 1, 1))] for i in range(sample_count)]
    # Only the cheap reduced pool reaches the expensive decoder and face/expression measure on the first pass.
    prefetch(sample + [t for _lk, t in fallback_cand])
    baseline_times = sample
    # Normalisation must be independent of the quality preselector: its best
    # frame per time slice is correlated with open eyes and sharp faces.  A
    # uniform face-track sample matches the offline feature population.
    focus = [q["sharpness"] for q in (face_q(t) for t in baseline_times) if q]
    sharp_level = float(np.percentile(focus, 90)) if focus else None
    if meas:
        ms = [m_at(t) for t in baseline_times]
        ears = [m["ear"] for m in ms if m and m.get("ear") is not None]
        ear = _stats(ears)
        open_level = float(np.percentile(ears, 75)) if ears else None
        mar = _stats([m["mar"] for m in ms if m and m.get("mar") is not None])
        brow = {
            key: _neutral_stats([m[key] for m in ms if m and m.get(key) is not None]) for key in ("brow_distance", "brow_height")
        }

    def scored(t: float, lk: float, *, closed_mouth_fallback: bool = False) -> tuple[float, dict, dict | None]:
        if round(t, 3) in broken:
            return 0.0, {}, None
        m = m_at(t)
        if ear and (not m or m.get("ear") is None):
            return 0.0, {}, m
        contact = eye_contact(m, lk)
        pause = pause_at(t, words)
        expr = expression_score(
            m,
            ear,
            mar,
            brow,
            between_words=pause,
            closed_mouth_fallback=closed_mouth_fallback,
            open_level=open_level,
            limits=lim,
        )
        q = qual[round(t, 3)]
        if q is None or (not contact["pass"] and not closed_mouth_fallback) or not expr["pass"]:
            return 0.0, {}, m
        fq = face_q(t)
        rel = fq["sharpness"] / sharp_level if (fq and sharp_level) else None
        contact_score = max(0.12, contact["score"]) if closed_mouth_fallback else contact["score"]
        rank_row = {
            **(m or {}),
            "eye_contact": contact_score,
            "eye_open": expr.get("eye_open"),
            "face_sharpness_rel": rel,
            "pose": lk,
        }
        total = portrait_rank_score(rank_row) + 0.05 * float(np.log1p(max(0.0, q["q"]))) + (0.05 if pause else 0.0)
        total -= squint_penalty(m)
        if rel is not None and rel < float(lim["min_face_sharpness"]):
            total -= 1.5
        if fq is not None:
            total -= 0.15 * (1 - float(np.sqrt(fq["isotropy"])))
        measured_eyes = bool(m) and m.get("ear") is not None
        if meas and not measured_eyes:
            total *= UNMEASURED
        record = {
            "t": round(t + off, 3),
            "box": boxes[round(t, 3)],
            "total": round(float(total), 4),
            "pose": round(float(lk), 4),
            "eye_contact": contact,
            "expression": expr,
            "pause": pause,
            "eyes_measured": measured_eyes,
            "eye_open": expr.get("eye_open"),
            "squint": None if not m or m.get("squint") is None else round(float(m["squint"]), 4),
            "pucker": expr.get("pucker"),
            "hand_occluder": None if not m else round(float(m.get("hand_occluder") or 0.0), 4),
            "face_sharpness": None if fq is None else round(fq["sharpness"], 3),
            "face_sharpness_rel": None if rel is None else round(rel, 4),
            "face_isotropy": None if fq is None else round(fq["isotropy"], 4),
            **{k: round(float(q[k]), 4) for k in ("sharpness", "exposure", "motion_clarity")},
        }
        if closed_mouth_fallback:
            record["expression"]["fallback_closed_mouth"] = True
        return float(total), record, m

    cand0 = list(cand)
    fallback0 = list(fallback_cand)
    want = min(n, need or n)
    for step_i, lim in enumerate(steps):  # noqa: B007 - ``scored`` reads ``lim`` from this scope
        extra = remaining[: step_i * max(1, int(max_candidates))]
        cand = [*cand0, *((lk, t) for lk, t in extra if lk >= MIN_LOOK)]
        fallback_cand = [*fallback0, *extra]
        prefetch([t for _, t in extra])
        if meas and ear:
            cand = list(cand)
        probe_ranked = []
        for lk, t in cand:
            total, _record, measured_at = scored(t, lk)
            smile_hint = float((measured_at or {}).get("smile") or 0.0)
            probe_ranked.append((smile_hint, total, t))
        # Expression nudging is expensive, so probe the strongest reduced-pool
        # rows rather than multiplying every decode by five.  This still finds
        # a brief smile beside a strong neutral frame while keeping CPU work
        # close to the original bounded preselect.
        probe_count = max(24, n * 8)
        probe = {t for _smile, _score, t in sorted(probe_ranked, key=lambda item: (-item[0], -item[1], item[2]))[:probe_count]}
        nudges = {t: [t + d for d in NUDGE_S if t0 <= t + d <= t1 and allowed(t + d)] for t in probe}
        prefetch([u for group in nudges.values() for u in group])
        ranked = []
        for lk, t in cand:
            options = nudges.get(t) or [t]
            nudged = max(options, key=lambda value: (scored(value, lk)[0], -abs(value - t)))
            total, record, measured_at = scored(nudged, lk)
            if total <= 0:
                continue
            ranked.append((total, nudged, measured_at, record, lk))
        ranked.sort(key=lambda x: -x[0])
        if meas and len(ranked) < n:
            already = {round(t, 3) for _, t, _, _, _ in ranked}
            fallback = []
            for lk, t in fallback_cand:
                if round(t, 3) in already:
                    continue
                total, record, measured_at = scored(t, lk, closed_mouth_fallback=True)
                if total > 0:
                    fallback.append((total, t, measured_at, record, lk))
            ranked += sorted(fallback, key=lambda x: -x[0])
        # First keep both time and expression apart. A second pass fills from the remaining flattering frames when the
        # speaker simply did not make enough different expressions. With a measure, a frame whose face was not measured
        # waits for the second pass (it cannot prove a distinct expression, and ranks below every measured frame).
        picks: list[tuple[float, dict, float]] = []
        picked_m: list[dict | None] = []
        proven: list[bool] = []  # this pick's expression was measured apart from every earlier pick
        for _score, t, m, record, lk in ranked:
            if meas and not m:
                continue
            distances = [expression_distance(m, old) for old in picked_m]
            if all(abs(t - old[0]) >= MIN_GAP_S for old in picks) and all(
                d is None or d >= EXPRESSION_DISTANCE for d in distances
            ):
                picks.append((t, record, lk))
                picked_m.append(m)
                proven.append(bool(meas) and bool(m) and all(d is not None for d in distances))
            if len(picks) == n:
                break
        if len(picks) < n:
            for _score, t, m, record, lk in ranked:
                if all(t != old[0] for old in picks) and all(abs(t - old[0]) >= MIN_GAP_S for old in picks):
                    picks.append((t, record, lk))
                    picked_m.append(m)
                    proven.append(False)  # apart in time only: the stage must still see a different picture
                if len(picks) == n:
                    break
        if meas and ear:
            dt = 1.0 / _src_fps(str(rush))
            nearby = {t: [t + k * dt for k in range(-REFINE, REFINE + 1) if allowed(t + k * dt)] for t, _, _ in picks}
            prefetch([u for group in nearby.values() for u in group])
            refined = []
            for t, record, lk in picks:
                opts = nearby[t]
                closed_fallback = bool(record.get("expression", {}).get("fallback_closed_mouth"))
                best = max(opts, key=lambda u: (scored(u, lk, closed_mouth_fallback=closed_fallback)[0], -abs(u - t)))
                total, better, _m = scored(best, lk, closed_mouth_fallback=closed_fallback)
                if total > 0:
                    refined.append((best, better, lk))
            picks = refined
        for i, (_t, record, _lk) in enumerate(picks):
            record["expression_distinct"] = proven[i]
            record["limits"] = dict(lim)
            record["relax_step"] = step_i
        good = sum(frame_flattering(record, lim)[0] for _t, record, _lk in picks)
        if good >= want or (not meas and len(picks) >= want) or step_i == len(steps) - 1:
            break
        log(f"thumbnails: {good} of {want} frames meet the face limits {lim}; relaxing them one step")
    if outside is not None and other:
        # Only a few outtakes are measured, against the kept shots' baseline, after all automatic picks.
        trials = sorted(zip(look_scores(other), other), key=lambda pair: -pair[0])[: pictures.MAX_FAR]
        prefetch([s["t"] for _, s in trials])
        best = max((record["total"] for _, record, _ in picks), default=0)
        for score, record, _ in sorted((scored(s["t"], lk) for lk, s in trials), key=lambda r: -r[0]):
            if score > best + PORTRAIT_GAIN and frame_flattering(record, lim)[0]:
                outside.append(round(record["t"] - off, 3))
                break
    debug_t = os.environ.get("RUSHES_THUMB_DEBUG_T")
    if debug_t:
        try:
            requested = float(debug_t)
            take_t = requested - off
            nearest = min(faces, key=lambda row: abs(float(row["t"]) - take_t))
            nearest_t = float(nearest["t"])
            nearest_lk = looks[faces.index(nearest)]
            target_score, _target_record, target_measure = scored(nearest_t, nearest_lk)
            winner = max((float(record.get("total", 0)), float(record["t"])) for _t, record, _lk in picks)
            contact = eye_contact(target_measure, nearest_lk)
            target_expression = expression_score(
                target_measure,
                ear,
                mar,
                brow,
                between_words=pause_at(nearest_t, words),
                open_level=open_level,
                limits=lim,
            )
            log(
                f"DEBUG: thumbnails: score of nearest frame to {requested:g}s: "
                f"{nearest_t + off:.3f}s={target_score:.4f} "
                f"(contact={float(contact['score']):.4f}, expression={target_expression.get('reason', 'pass')}); "
                f"winner {winner[1]:.3f}s={winner[0]:.4f}"
            )
        except (ValueError, IndexError):
            log(f"DEBUG: thumbnails: score of nearest frame to {debug_t}: unavailable")
    return [record for _t, record, _lk in picks]
