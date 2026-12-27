"""Hold the peaks of a finished video's sound: a lossy encode adds a little to them, and now and then a lot.

The mix is limited to ``audio.true_peak``; what a viewer hears is the AAC made from it. `hold` decodes that sound and
compares its true peak with the mix's. Where the encode went more than `ALLOWED_DB` over the mix's loudest peak, the mix
is turned down for those few hundredths of a second only (so the loudness stays) and the sound is encoded again; the
picture is copied, not encoded again.

Invariants:
- An encode that raised a peak is made again with that moment turned down, and the picture stays bit for bit. Test: tests/test_sound_peaks.py::test_a_raised_peak_is_turned_down_and_the_picture_stays
- A sound that kept its peaks is left alone. Test: tests/test_sound_peaks.py::test_a_sound_that_kept_its_peaks_is_left_alone
"""

from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

from ..audio.dsp import peak_blocks
from ..media import sound_reason
from ..util import log
from . import ff

ALLOWED_DB = 0.4  # over the mix's own peak; the profiles keep 0.5 dB between audio.true_peak and qa.max_true_peak
QUIET = 0.5  # (-6 dBFS) a peak under this is never judged: nothing there can distort
ROUNDS = 3  # encodes made again at most
STEP_S, HOLD_S, RAMP_S = 0.01, 0.03, 0.02  # peaks are read per 10 ms; a dip covers 30 ms each side (an AAC frame is 21)
_CHUNK_S = 60


def _peaks(wav: Path, n: int) -> np.ndarray:
    """The true peak of every `STEP_S` of the first ``n`` samples, read in pieces (a long film never sits in memory)."""
    import soundfile as sf  # noqa: PLC0415

    with sf.SoundFile(wav) as f:
        step = round(f.samplerate * STEP_S)
        blocks = f.blocks(step * round(_CHUNK_S / STEP_S), frames=min(n, len(f)), dtype="float32", always_2d=True)
        got = [peak_blocks(b, f.samplerate, step) for b in blocks]
    return np.concatenate(got) if got else np.zeros(0, np.float32)


def _dips(over: np.ndarray, gains: np.ndarray, n: int, sr: int, start: int = 0) -> np.ndarray:
    """A gain for ``n`` samples from ``start``: ``gains`` round the blocks ``over``, 1 elsewhere, with straight ramps
    between."""
    step, hold, ramp = (round(sr * s) for s in (STEP_S, HOLD_S, RAMP_S))
    g = np.ones(n, np.float32)
    shape = np.concatenate([np.linspace(0, 1, ramp), np.ones(step + 2 * hold), np.linspace(1, 0, ramp)]).astype(np.float32)
    for k, gain in zip(over, gains, strict=True):
        at = int(k) * step - hold - ramp - start
        a, b = max(0, at), min(n, at + len(shape))
        if b > a:
            g[a:b] = np.minimum(g[a:b], 1 - (1 - gain) * shape[a - at : b - at])
    return g


def _turned_down(src: Path, dst: Path, over: np.ndarray, gains: np.ndarray, n: int) -> None:
    """The first ``n`` samples of ``src`` (silence where it is shorter) with the dips of `_dips`, block by block."""
    import soundfile as sf  # noqa: PLC0415

    with (
        sound_reason(dst),
        sf.SoundFile(src) as f,
        sf.SoundFile(dst, "w", f.samplerate, f.channels, "FLOAT", format="RF64") as out,
    ):
        for at in range(0, n, size := f.samplerate * _CHUNK_S):
            m = min(size, n - at)
            x = f.read(m, dtype="float32", always_2d=True, fill_value=0.0)
            out.write(x * _dips(over, gains, m, f.samplerate, at)[:, None])


def hold(video: Path, mix: Path, seconds: float, bitrate: str) -> bool:
    """Make ``video``'s sound again from ``mix`` where the encode raised a peak (see the module); True when it did.
    A sound that cannot be read is left as it is: qa judges the finished file either way."""
    import soundfile as sf  # noqa: PLC0415

    try:
        info = sf.info(mix)
    except (OSError, sf.LibsndfileError):
        return False
    n = round(seconds * info.samplerate)
    own = _peaks(mix, n)
    aim = float(own.max()) if own.size else 0.0
    limit = max(QUIET, aim * 10 ** (ALLOWED_DB / 20))
    d = video.with_name(video.stem + ".sound")  # beside the film: declared by render and shorts, and too big for a RAM /tmp
    shutil.rmtree(d, ignore_errors=True)  # a stopped run's
    d.mkdir()
    try:

        def heard(film: Path) -> np.ndarray:
            wav = d / "heard.wav"
            cmd = ["ffmpeg", "-v", "error", "-y", "-i", film, "-map", "0:a:0", "-ar", info.samplerate, "-c:a", "pcm_f32le"]
            if ff.ffmpeg([*cmd, "-rf64", "auto", wav]).returncode != 0 or not wav.exists():
                return np.zeros(0, np.float32)
            return _peaks(wav, n)

        got = heard(video)
        first = best = float(got.max()) if got.size else 0.0
        if best <= limit:
            return False
        made, source = None, mix
        for k in range(ROUNDS):
            over = np.flatnonzero(got > limit)
            quieter, out = d / f"mix{k}.wav", d / f"{k}{video.suffix}"
            _turned_down(source, quieter, over, aim / got[over], n)
            if source != mix:
                source.unlink()
            source = quieter

            copy = [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(video),
                "-i",
                str(quieter),
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-c:v",
                "copy",
            ]

            def build(rate: str, copy: list[str] = copy, out: Path = out) -> list[str]:
                return [*copy, *ff.AAC, "-b:a", rate, "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)]

            if ff.delivery_encode(build, bitrate, "the sound").returncode != 0:
                break
            got = heard(out)
            if not got.size:
                break
            if (peak := float(got.max())) < best:
                best, made = peak, out
            if peak <= limit:
                break
        db = lambda v: f"{20 * np.log10(v):+.1f} dBTP"  # noqa: E731
        if made is None:
            log(f"WARNING: render: the sound's encode raised a peak from {db(aim)} to {db(first)}, and a second one did not help")
            return False
        made.replace(video)
        log(f"render: the sound's encode raised a peak from {db(aim)} to {db(first)}; made again with it turned down: {db(best)}")
        return True
    finally:
        shutil.rmtree(d, ignore_errors=True)
