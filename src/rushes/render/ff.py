"""The one place render runs ffmpeg (tests replace ``ffmpeg`` to count encode generations)."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterable
from typing import Any

from .. import ffprogress
from ..source_tags import without_source_tags
from ..util import fitting_command, log

# How long a delivery encode's progress (frames, output time, bytes written) may stand still before it is stopped. The
# longest honest pause is the start of a slow CPU encode at 4K (x264's lookahead, a big filter graph); a stuck encoder
# never moves again (#11: FFmpeg 9.1's native AAC encoder hung at 384k on some audio and ignored SIGTERM).
STALL_S = 300.0
# The native AAC bitrate a stalled delivery encode is retried at: the highest that did not hang in #11.
AAC_RETRY_BITRATE = "320k"
# The delivery's sound encoder. Noise substitution (PNS) is off: the native encoder also uses it in frames with temporal
# noise shaping, whose filter then turns the substituted noise into spikes. Over 60 mixes with drums and room noise that
# peak at 0.83, one came back over full scale at 384k and four at 320k; without it none did, and the error of the encode
# is 4 dB lower at the same size.
AAC = ("-c:a", "aac", "-aac_pns", "0")


def ffmpeg(cmd: Iterable[Any], *, stall_s: float | None = None, **k: Any) -> subprocess.CompletedProcess:
    """Run one ffmpeg command with stdin closed, capturing text output; never raises on a non-zero exit (callers
    decide). Nothing the inputs say about their origin (position, device, owner, chapters) is copied to the output
    (`rushes.source_tags`).

    Inside an open piece (`rushes.events.Events.piece`) it reports its frames while it runs (`rushes.ffprogress`);
    the output files are the same either way. ``stall_s``: stop the command once its progress has not moved for that
    long; the result is then a `rushes.ffprogress.Stalled` with a non-zero exit."""
    args = without_source_tags([str(c) for c in cmd])
    if k:
        if "input" not in k:
            k.setdefault("stdin", subprocess.DEVNULL)
        with fitting_command(args) as fitting:
            return subprocess.run(fitting, capture_output=True, encoding="utf-8", errors="replace", **k)
    return ffprogress.run(args, stall_s=stall_s)


def bits_per_second(rate: str) -> int:
    """An ffmpeg bitrate (``384k``, ``0.32M``, ``320000``) in bits per second; 0 when it cannot be read."""
    s = str(rate).strip()
    scale = {"k": 1_000, "K": 1_000, "M": 1_000_000}.get(s[-1:], 1)
    try:
        return int(float(s[:-1] if scale > 1 else s) * scale)
    except ValueError:
        return 0


def delivery_encode(build: Callable[[str], list[str]], audio_bitrate: str, what: str) -> subprocess.CompletedProcess:
    """Run a delivery encode, ``build(audio_bitrate)`` the ffmpeg command, under the stall watchdog (`STALL_S`).

    A stalled encode with native AAC above `AAC_RETRY_BITRATE` runs once more at that bitrate (some FFmpeg builds'
    AAC encoder hangs on some audio at 384k, #11) and says so in the log. Never raises; a stall that persists comes
    back as a non-zero result whose stderr says ffmpeg made no progress."""
    res = ffmpeg(build(audio_bitrate), stall_s=STALL_S)
    if isinstance(res, ffprogress.Stalled) and bits_per_second(audio_bitrate) > bits_per_second(AAC_RETRY_BITRATE):
        log(
            f"render: {what} made no progress for {res.stall_s:g} s; FFmpeg's AAC encoder can hang at "
            f"{audio_bitrate} on some audio (#11): retrying with AAC at {AAC_RETRY_BITRATE}"
        )
        res = ffmpeg(build(AAC_RETRY_BITRATE), stall_s=STALL_S)
    return res
