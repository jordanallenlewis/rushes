"""The sound of a recording at the times its own time stamps say, sample by sample (#1145).

A decoder hands the samples over back to back. Where a recorder lost some (a full buffer, a break in the line, a start later
than the picture's), everything behind the hole comes too early. FFmpeg's filter for this (``aresample=async``) goes by each
stamp alone: it lets holes under a tenth of a second add up, and set finer it cuts holes into good sound, because many
recorders stamp unevenly (some milliseconds early, then late; three packets with one stamp). Here a step counts only when it
lasts: a clear jump that the packets after it agree with, or a small one when the middle of the stamps around it has moved.

Invariants:
- Holes that follow each other closely, or lie near an end, are filled where they are. Test: tests/test_sound_clock.py::test_close_holes_and_holes_at_an_end_stay_where_they_are
- A hole that lasts is filled, however small the ones before it were. Test: tests/test_sound_clock.py::test_only_steps_that_last_are_corrected
- Uneven stamps change no sample. Test: tests/test_sound_clock.py::test_uneven_stamps_leave_good_sound_alone
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import IO

import numpy as np

AROUND_S = 0.6  # how much sound on each side says where it really is, away from clear jumps
JUMP_S = (0.03, 0.08)  # a jump of this size counts at once, when the packets after it agree: the first for a recorder
# with even stamps, up to the second the more uneven they are
BACK_S = 0.5  # a jump that is undone within this time was a wrong stamp, not a hole
LASTS_S = 0.04  # a lasting error from this on is corrected: well under what can be seen, over what stamps are rounded by
_FRAME = re.compile(rb"pts_time: ?(\S+) .*?rate: ?(\d+) .*?nb_samples: ?(\d+)")


def quiet_env() -> dict[str, str]:
    """For the FFmpeg whose words are read: without colour codes in them."""
    return {k: v for k, v in os.environ.items() if k != "AV_LOG_FORCE_COLOR"} | {"AV_LOG_FORCE_NOCOLOR": "1"}


def frames(said: bytes) -> tuple[np.ndarray, np.ndarray]:
    """From what the ``ashowinfo`` filter printed: when each stretch of sound starts back to back (s, from 0), and how much
    later than that its time stamp has it (s)."""
    at, late, t, last = [], [], 0.0, 0.0
    for stamp, rate, many in _FRAME.findall(said):
        try:
            last = float(stamp) - t
        except ValueError:  # no stamp of its own: it goes on where the one before it ended
            pass
        at.append(t)
        late.append(last)
        t += int(many) / max(1, int(rate))
    return np.array(at), np.array(late)


def _jumps(at: np.ndarray, late: np.ndarray, lasts_s: float) -> list[int]:
    """Where a clear hole (or overlap) is, by the stamps before and after it. Some packets stamped late, and then right
    again, are none."""
    apart = np.abs(np.diff(late))
    jump = float(np.clip(6 * np.median(apart), *JUMP_S)) if len(apart) else JUMP_S[1]
    cuts: list[int] = []
    begin, before = 0, 0.0
    for i in np.flatnonzero(apart >= jump / 2) + 1:
        i = int(i)
        was = float(np.median(late[max(begin, i - 9) : i]))
        now = float(np.median(late[i : i + 3]))
        if abs(late[i] - was) >= jump and abs(now - was) >= jump:
            if cuts and abs(now - before) < lasts_s and at[i] - at[cuts[-1]] < BACK_S:
                cuts.pop()
            else:
                cuts.append(i)
                before = was
            begin = i
    return cuts


def steps(at: np.ndarray, late: np.ndarray, lasts_s: float = LASTS_S) -> list[tuple[float, float]]:
    """``[(second of the back-to-back sound, how much later it belongs from there on)]``, the first one at 0."""
    if not len(at):
        return [(0.0, 0.0)]
    cuts = [0, *_jumps(at, late, lasts_s), len(late)]
    around = max(5, round(AROUND_S / max(1e-3, float(np.median(np.diff(at))) if len(at) > 1 else 1.0)))
    out: list[tuple[float, float]] = []
    for a, b in zip(cuts, cuts[1:]):
        out += _slow_steps(at[a:b], late[a:b], around, lasts_s, out[-1][1] if out else None)
    return [(0.0, out[0][1]), *out[1:]]


def _slow_steps(at: np.ndarray, late: np.ndarray, around: int, lasts_s: float, before: float | None) -> list[tuple[float, float]]:
    """The same for a stretch without a clear jump: small holes that add up, and a clock that runs away. ``before``: how
    late the stretch in front of it is; one that is as late as that is no step."""
    n = len(late)
    # at both ends only the packets that are there count: one stamp repeated would say too much
    wide = np.lib.stride_tricks.sliding_window_view(np.pad(late, around, constant_values=np.nan), 2 * around + 1)
    middle = np.concatenate([np.nanmedian(wide[k : k + 4096], axis=1) for k in range(0, n, 4096)])
    now = float(middle[0])
    out = [(float(at[0]), now)]
    if before is not None and abs(now - before) < lasts_s:
        now, out = before, []
    for k in np.flatnonzero(np.abs(np.diff(middle, prepend=middle[0])) > 0):  # it is followed where it moves
        if abs(middle[k] - now) >= lasts_s:
            now = float(middle[k])
            out.append((float(at[k]), now))
    return out


def laid(sound: np.ndarray, rate: int, plan: list[tuple[float, float]], start: float, n: int) -> np.ndarray:
    """``n`` samples from second ``start`` on of ``sound`` (back to back) put where ``plan`` (`steps`) has it."""
    out = np.zeros(n, sound.dtype)
    for (t, by), (t1, _by) in zip(plan, [*plan[1:], (len(sound) / rate, 0.0)]):
        part = sound[round(t * rate) : round(t1 * rate)]
        k = round((t + by - start) * rate)
        a, b = max(0, k), min(n, k + len(part))
        if b > a:
            out[a:b] = part[a - k : b - k]
    return out


def put_in_step(wav: Path, said: IO[bytes]) -> list[tuple[float, float]]:
    """Move the parts of ``wav`` (decoded back to back) to the times FFmpeg said they have (``said``: its messages, with
    those of ``ashowinfo``). Returns the plan; a file that is in step already is left as it is."""
    import soundfile as sf  # noqa: PLC0415

    from .cache import atomic_write  # noqa: PLC0415

    said.seek(0)
    plan = steps(*frames(said.read()))
    with sf.SoundFile(wav) as f:
        if len(plan) == 1 and abs(plan[0][1]) < 0.5 / f.samplerate:
            return plan
        rate, block = f.samplerate, 1 << 20
        with (
            atomic_write(wav) as tmp,
            sf.SoundFile(tmp, "w", rate, f.channels, subtype=f.subtype, format="WAV") as out,
        ):
            at = 0  # samples written
            for (t, by), (t1, _by) in zip(plan, [*plan[1:], (f.frames / rate, 0.0)]):
                a, b = round(t * rate), min(f.frames, round(t1 * rate))
                place = round((t + by) * rate)
                a += max(0, at - place)  # it runs into what is written already: that much of it is left out
                for left in range(max(0, place - at), 0, -block):
                    out.write(np.zeros(min(left, block), np.float32))
                at = max(at, place)
                f.seek(min(a, f.frames))
                while a < b and len(got := f.read(min(b - a, block), dtype="float32")):
                    out.write(got)
                    a, at = a + len(got), at + len(got)
    return plan


def messages() -> IO[bytes]:
    return tempfile.TemporaryFile()
