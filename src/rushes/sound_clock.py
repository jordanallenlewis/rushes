"""The sound of a recording at the times its own time stamps say, sample by sample (#1145).

A decoder hands the samples over back to back. Where a recorder lost some (a full buffer, a break in the line, a start later
than the picture's), everything behind the hole comes too early. FFmpeg's filter for this (``aresample=async``) goes by each
stamp alone: it lets holes under a tenth of a second add up, and set finer it cuts holes into good sound, because many
recorders stamp unevenly (some milliseconds early, then late; three packets with one stamp). Here a step counts only when it
lasts: when the middle of the stamps around it has moved. The price: a hole in the first or last half second of a file, or
two holes nearer than that to each other, are put in the right length at a place that can be half a second off.

Invariants:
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

AROUND = 30  # packets on each side that say where the sound really is: about a second in all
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


def steps(at: np.ndarray, late: np.ndarray, lasts_s: float = LASTS_S) -> list[tuple[float, float]]:
    """``[(second of the back-to-back sound, how much later it belongs from there on)]``, the first one at 0."""
    if not len(at):
        return [(0.0, 0.0)]
    n = len(late)
    # at both ends only the packets that are there count: one stamp repeated would say too much
    wide = np.lib.stride_tricks.sliding_window_view(np.pad(late, AROUND, constant_values=np.nan), 2 * AROUND + 1)
    middle = np.concatenate([np.nanmedian(wide[k : k + 4096], axis=1) for k in range(0, n, 4096)])
    out, now = [(0.0, float(middle[0]))], float(middle[0])
    k = 1
    while k < n:
        if abs(middle[k] - now) >= lasts_s:
            a, b = max(1, k - AROUND), min(n, k + AROUND + 1)
            jumps = np.abs(np.diff(late[a - 1 : b]))
            j = a + int(np.argmax(jumps))  # where it happened; nowhere in particular when a clock only runs away
            j = max(j, 1 + int(np.searchsorted(at, out[-1][0])))
            settled = min(n - 1, max(j, k) + AROUND)
            now = float(middle[settled]) if abs(middle[settled] - now) >= lasts_s else float(middle[k])
            out.append((float(at[min(j, n - 1)]), now))
            k = settled
        k += 1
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
