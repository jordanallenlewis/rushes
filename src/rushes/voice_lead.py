"""The voice leads or trails a picture change (``cut.voice_lead_frames``): a J-cut or an L-cut.

A picture that is not the speaker (B-roll, a full-frame card, the screen or the camera in a layout switch) changes a
few frames after the next words start (a positive number: the voice leads), or a few frames before the last words end
(a negative one: the voice finishes over the new picture). Only the picture moves: the cut of the voice, between words,
stays as it is, and so does lip sync.

``switch`` places the change; the stages that place pictures record it as ``{f, lead, onset, prev_end}`` (the change's
output frame, the set number, and the output seconds the next words start and the last words end). ``measure_voice`` and
``measure_picture`` find both in the finished file, for qa's ``voice_lead``.

Invariants:
- A change is the set number of frames from the voice. Test: tests/test_voice_lead.py::test_broll_starts_the_set_frames_after_the_voice
- A voice that does not lead, or is clipped, fails. Test: tests/test_voice_lead.py::test_no_lead_a_clipped_voice_or_too_much_fails
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from pathlib import Path

import numpy as np
import soundfile as sf

from .decision_id import decision_key

MAX_FRAMES = 12  # the most the key takes: further apart the sound and the picture read as a mistake
LIMIT_FRAMES = MAX_FRAMES + 3  # the most qa takes: word times and an eased fade are a few frames off
MIN_PAUSE_S = 0.1  # a shorter silence between two words cannot be told from the words in the output
QUIET_S = 0.06  # this much quiet ends a stretch of voice
REACH_S = 1.0  # how far from its place the voice is looked for when no other word is near
# what ``cut.split_edits`` gives (the joins of the edit themselves: ``rushes.split_edits``)
MODES = ("off", "subtle", "strong")
READS = ("cut.voice_lead_frames", "cut.split_edits", "cut.straight_joins")  # what a step that lays pictures over the edit reads
SAME_S = {"subtle": 4 / 30, "strong": 7 / 30}  # between two views of the speaker: 4 and 7 frames at 30 fps
AWAY_S = {"subtle": 6 / 30, "strong": 10 / 30}  # to another picture and back
HOP_S = 0.01
LATE_MOST_S = 0.8  # a voice that starts later than this after its word is written is another one's
BEFORE, AFTER = 10, 15  # frames looked at around a change
MIN_STEP = 2.0  # a change whose biggest step (mean luma, 0..255) over the footage's own is smaller cannot be measured


def frames(mode: str, fps: float, *, away: bool = False) -> int:
    """The offset of a mode in output frames."""
    return 0 if mode not in SAME_S else round((AWAY_S if away else SAME_S)[mode] * fps)


def overlay_lead(p: Callable, fps: float) -> int:
    """How many frames the voice leads a picture laid over the edit: ``cut.voice_lead_frames`` where it is set, else what
    ``cut.split_edits`` gives. ``p``: a profile lookup."""
    own = int(p("cut.voice_lead_frames", 0) or 0)
    return own or frames(str(p("cut.split_edits", "off")), fps, away=True)


def overlay_row(key: list, reason: str) -> dict:
    """What a step records of a lead it made because of ``cut.split_edits``: its id, to take it back, and why."""
    return {"id": decision_key("split", key), "key": key, "reason": reason}


def split(p: Callable) -> bool:
    """Whether the lead comes from ``cut.split_edits`` and not from the key of its own."""
    return not int(p("cut.voice_lead_frames", 0) or 0) and str(p("cut.split_edits", "off")) != "off"


def written(t: float) -> float:
    """``late_voice`` where nobody listens: the voice starts where the word is written."""
    return 0.0


def late_voice(voice: Path) -> Callable[[float], float]:
    """How many seconds after a word's written start (take time) its voice is heard. After a pause a transcript can have a
    word half a second early, and the picture would then come before the voice."""
    from . import edges  # noqa: PLC0415

    if not voice.is_file():
        return written
    with sf.SoundFile(str(voice)) as f:
        n, hop = max(1, round(f.samplerate * HOP_S)), HOP_S
        level = [
            np.sqrt(np.square(b.mean(axis=1)[: len(b) // n * n].reshape(-1, n), dtype=np.float64).mean(axis=1) + 1e-12)
            for b in f.blocks(n * 6000, dtype="float32", always_2d=True)
        ]
    env = 20 * np.log10(np.concatenate([*level, [1e-6]]))
    loud = env > edges.speech_relative_floor(env) + edges.VOICED_DB

    def late(t: float) -> float:
        k = max(0, round(t / hop))
        if loud[max(0, k - 3) : k + 3].any():
            return 0.0
        heard = np.flatnonzero(loud[k : k + round(LATE_MOST_S / hop)])
        return float(heard[0] * hop) if len(heard) else 0.0

    return late


def switch(prev_end: float | None, onset: float, lead: int, fps: float) -> int | None:
    """The output frame a picture changes on: ``lead`` frames after ``onset``, or ``-lead`` before ``prev_end``.
    None when the key is off, or there are no words before to finish."""
    if lead > 0:
        return round(onset * fps) + lead
    if lead < 0 and prev_end is not None:
        return max(0, round(prev_end * fps) + lead)
    return None


def record(f: int, lead: int, onset: float | None, prev_end: float | None) -> dict:
    return {
        "f": int(f),
        "lead": int(lead),
        "onset": None if onset is None else round(float(onset), 6),
        "prev_end": None if prev_end is None else round(float(prev_end), 6),
    }


def measure_voice(env: np.ndarray, thr: float, change: dict, fps: float, offset: float = 0.0, hop: float = 0.01) -> float | None:
    """Where the voice really starts (a lead) or stops (a trail) around ``change``, in seconds of the file: the edge
    nearest to its place in the plan, in the pause the plan saw there. ``env``: the file's level per ``hop``; ``thr``: the level of
    voice; ``offset``: where the edit starts in the file. None when no edge is there (the words run on, or music
    fills the pause)."""
    lead, onset, end = int(change["lead"]), change.get("onset"), change.get("prev_end")
    if onset is not None and end is not None and onset - end < MIN_PAUSE_S:
        return None
    want = float(onset if lead > 0 else end) + offset
    at = float(change["f"]) / fps + offset
    if lead > 0:
        lo = want - REACH_S if end is None else float(end) + offset - MIN_PAUSE_S
        hi = max(want, at) + REACH_S / 2
    else:
        lo = min(want, at) - REACH_S / 2
        hi = want + REACH_S if onset is None else float(onset) + offset
    loud = np.asarray(env) > thr
    q = max(1, round(QUIET_S / hop))
    edges = []
    for k in range(max(0, round(lo / hop)), min(len(loud), round(hi / hop) + 1)):
        if lead > 0 and loud[k] and not loud[max(0, k - q) : k].any():
            edges.append(k * hop)
        elif lead < 0 and k > 0 and loud[k - 1] and not loud[k : k + q].any():
            edges.append(k * hop)
    return min(edges, key=lambda t: abs(t - want)) if edges else None


def measure_picture(frames: np.ndarray, first: int, others: Collection[int] = ()) -> int | None:
    """The frame a picture starts to change on, from gray ``frames`` (n, h, w) of the file that begin at frame
    ``first``, a little before it; None when nothing in them stands out from the footage's own motion. ``others``: frames where the
    picture changes for another reason (a join of the edit under it)."""
    if len(frames) < 3:
        return None
    steps = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2))
    base = float(np.median(steps[: max(1, BEFORE - 2)]))
    rest = steps.copy()
    for f in others:
        if 0 <= f - first - 1 < len(steps):
            rest[f - first - 1] = min(rest[f - first - 1], base)
    if float(rest.max()) - base >= MIN_STEP:  # else the picture changes on that join itself, and that is what counts
        steps = rest
    peak = float(steps.max())
    if peak - base < MIN_STEP:
        return None
    return first + 1 + int(np.flatnonzero(steps >= base + 0.25 * (peak - base))[0])
