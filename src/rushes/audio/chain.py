"""The voice finish chain (``audio.chain = "voice"``): measured, deterministic, every threshold relative to the take.

Voice bus   pre-gain to a -23 LUFS working level (so every threshold below means the same on a quiet and a hot take)
            -> high-pass (``audio.highpass`` Hz, 3rd-order Butterworth, 18 dB/oct) -> de-plosive (the band under 150 Hz
            only, when it bursts 6 dB over its own 95th percentile) -> denoise only when the pause floor at the working
            level is above -62 dBFS (DeepFilterNet when installed, else ffmpeg afftdn; reduction capped 4-12 dB, scaled
            to the excess) -> breaths, mouth clicks and mic bumps in the word gaps lowered by at most
            ``audio.breaths_db`` (0: off, the default) -> downward expander (2:1, at most -8 dB, threshold 12 dB over the measured room tone) ->
            static EQ (``audio.eq`` bells, flat by default) -> de-esser (band found from the take's own sibilants,
            acting 6 dB under loud speech or where the band dominates the voice, 3:1, at most -8 dB) -> optional AIR
            shelf above 10 kHz -> slow VAD-gated speech leveller toward ``audio.level_lra`` -> compressor (RMS 2:1 at
            the working level, 20/300 ms)
            -> tone match (a high shelf only when the voice came out brighter than its source)
            -> peak catcher (look-ahead limiter 16 dB over the levelled loudness, or less when the true peak needs it)
            -> boom match and brightness match (a shelf only when the voice would miss the final check) -> linear gain to the target.
Music bed   (``audio.music``) set ``music_duck_db - duck_db`` under the voice and ducked ``duck_db`` while the voice speaks
            (speech activity from the words, else from the voice level; pauses under ``duck_hold`` s held ducked),
            ``duck_attack`` / ``duck_release`` ballistics; with ``peak_dip`` (``sound.peak_dip_db``) it dips before
            the top-salience moment (``soundscape.peak_dip``). Stereo: the bed keeps its image.
            Where speech is sparse and the mix would miss a gate, the bed is lifted between the lines (``music_carry``).
SFX bus     each event measured alone (max momentary loudness) and placed ``under_db`` under the voice's 95th-percentile
            momentary loudness.
Master      stereo bus (voice and SFX centred at -3 dB per channel, beds as they are) -> linear gain re-solved with the limiter in the loop until the integrated loudness is within 0.05 LU ->
            linked look-ahead true-peak limiter at ``audio.true_peak`` (4x oversampled, 5 ms / 80 ms), a safety that should
            rarely act (the share of time it does is gated).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf
from scipy import signal
from scipy.ndimage import minimum_filter1d

from ..audiolab import (
    BOOM_CUT,
    BOOM_SOURCE_RISE,
    HF_CUT,
    LOWMID,
    band_ratio,
    frames,
    lag_samples,
    limiter_share,
    measure,
    near_words,
    pause_mask,
    sparse_speech,
    speech_dynamics,
    speech_hf_ratio,
    speech_level_series,
    speech_phrases,
    speech_samples,
    tone_ratios,
    word_samples,
)
from ..media import NOTHING_DBFS
from ..util import find_deep_filter, log
from . import bedfit, wav
from .dsp import (
    STEP_S,
    ballistics,
    band,
    close_out,
    close_start,
    ctrl,
    db,
    highshelf_sos,
    integrated_loudness,
    limit,
    lowshelf_sos,
    momentary,
    peak_blocks,
    peaking_sos,
    rms_env_db,
    step_of,
    to_samples,
    undb,
)
from .soundscape import duck_env, peak_dip

WORK_LUFS = -23.0  # internal working level of the voice bus
DENOISE_ABOVE = -62.0  # denoise only when the pause floor at the working level is above this (dBFS)
PEAK_OVER = 16.0  # peak catcher ceiling over the levelled loudness (dB), capped by the true-peak room: transients only
PEAK_CHASE = 9.0  # dB: the peak catcher never lowers its ceiling further than this while it searches
SFX_UNDER = 14.0  # default SFX placement under the voice's 95th-percentile momentary loudness (dB)
SOLVE_TOL = 0.05  # LU
_MAX_LAG = 8192  # samples: the most latency an external denoiser may add
DENOISE_MAX = 12.0  # dB: the most denoise may take (DESIGN 10.5)
EXPANDER_MAX = 8.0  # dB: the most the expander may take (DESIGN 10.5)
LEVEL_LOSS = 2.0  # dB: loudness the leveler and peak catcher typically take, made up by the later linear gain
FLOOR_MARGIN = 1.0  # dB: aim this far under the pause-floor gate
CENTRE = float(np.sqrt(0.5))  # the mono voice centred in the stereo master: -3 dB per channel, loudness unchanged
BED_HEADROOM = 1.0  # dB: with soundscape beds, the most master gain over what the voice alone needs
NO_SPEECH_RAISE = 20.0  # dB: with music and no speech, the most the footage's own sound is raised (its noise is not a voice)
MUSIC_GONE_DB = 32.0  # dB under its loud parts, beside the duck: music nobody hears
CARRY_CLOSE = 0.15  # of the film: the longest closing fade while the music carries the level (at least 0.5 s)
CARRY_PEAK = 3.0  # LU: the loudest moments of the music between lines end at most this far over the target
CARRY_MIN = 0.1  # dB: less lift than this is none
CARRY_HEADROOM = (BED_HEADROOM, 0.5, 0.0)  # dB: the master gain allowed over the voice's own target, tried in turn
SPEECH_PAD = 0.1  # s: speech activity is the words widened by this on each side
CENTRE_DB = 3.01  # dB: how much lower each channel's level (and peak) sits than the mono voice's
BELL_LOW = 160.0  # Hz: the warmth bell's lowest centre, above qa's boom band (under 150 Hz)
BOOM_RISE = 0.2  # dB: local warmth limit only; boom_match checks the voice after dynamics
BOOM_MATCH_MAX = 3.0  # dB: maximum corrective low shelf
BOOM_SAFETY = 0.05  # dB: measurement headroom under the QA boom limits
BOOM_MAX = -6.0  # dB: default qa.max_boom, overridden internally when the profile changes it
BOOM_F0 = 110.0  # Hz: only a voice well below a normal male pitch is inherently at risk from the chest bell
BOOM_LOWMID = -3.0  # dB relative to the whole: the 150-400 Hz band already holds at least half the voice energy
GUARDED_BELL_MAX = 1.5  # dB: initial easing for a voice that meets either boom-risk test
SIB_LOW = 4500.0  # Hz: the de-esser band never reaches under this (the presence band stays whole)
DEESS_REL = -3.0  # dB: the de-esser also acts where its band comes within this of the broadband level (an "s")
TONE_TOL = 0.5  # dB: tone match leaves the voice alone while it is at most this much brighter than the source
TONE_MAX = 4.0  # dB: the most the tone-match shelf may take
BRIGHT_MAX = 1.0  # dB: default qa.max_harshness, overridden internally when the profile changes it
BRIGHT_SAFETY = 0.1  # dB: the last brightness match ends this far under that limit
AIR_HZ = 10000.0  # Hz: the optional AIR shelf starts above presence
SPEECH_LEVEL_MAX_DB = 6.0  # dB: gain-riding range in either direction
SPEECH_LEVEL_MAX_SLOPE = 3.0  # dB/s: slow enough not to ride syllables or pump room tone
SPEECH_LEVEL_ATTACK = 0.6  # s: toward more gain change
SPEECH_LEVEL_RELEASE = 1.5  # s: back toward unity

DEFAULTS: dict = {
    "target_lufs": -16.0,
    "true_peak": -1.5,
    "highpass": 70.0,
    "denoise": "auto",
    "deplosive": True,
    "expander": True,
    "breaths_db": 0.0,
    "eq": [],
    "deesser": True,
    "level_lra": 0.0,
    "air_db": 0.0,
    "tone_match": True,
    "warmth": True,
    "warmth_guard": True,
    "warmth_shelf_db": 2.0,
    "warmth_mud_cut": True,
    "warmth_saturation": 0.0,
    "warmth_parallel": 0.0,
    "compress": True,
    "music": "",
    "music_duck_db": 18.0,
    "duck_db": 12.0,
    "duck_attack": 0.05,
    "duck_release": 0.5,
    "duck_hold": 1.2,
    "sfx": [],
    "tail_s": 0.0,
}

Words = list[tuple[float, float]]
NONFINITE_MAX = 1e-3  # share of samples: at most this many stray NaN/Inf are zeroed (with a warning); more fails


class NonFiniteAudio(RuntimeError):
    """A step of the voice chain produced (or the input held) more NaN/Inf samples than ``NONFINITE_MAX``."""

    def __init__(self, step: str, bad: int, n: int):
        self.step, self.bad, self.n = step, bad, n
        super().__init__(f"{step}: {bad} of {n} samples are not finite numbers (NaN/Inf)")


def _finite(x: np.ndarray, step: str, S: dict) -> np.ndarray:
    """``x`` with every sample finite: a few stray NaN/Inf (at most ``NONFINITE_MAX`` of the samples) become 0, logged
    and recorded under ``stages.nonfinite``; more raise ``NonFiniteAudio`` (the step is broken: never pass it on)."""
    ok = np.isfinite(x)
    if ok.all():
        return x
    bad = int((~ok).sum())
    if bad > max(1, int(len(x) * NONFINITE_MAX)):
        raise NonFiniteAudio(step, bad, len(x))
    S.setdefault("nonfinite", []).append({"step": step, "samples": bad})
    log(f"audio: WARNING: {step}: {bad} non-finite sample(s) set to 0")
    return np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def _gain_curve(x: np.ndarray, g_db: np.ndarray, step: int) -> np.ndarray:
    """Python reference for control-rate gain applied to a mono signal."""
    return (x * undb(to_samples(g_db, len(x), step))).astype(np.float32)


def _split_gain(x: np.ndarray, band: np.ndarray, samples: np.ndarray) -> np.ndarray:
    from ..native.audio import pick, split  # noqa: PLC0415

    gain = undb(samples)
    return pick("split", lambda: split(x, band, gain), lambda: (x - (1 - gain) * band).astype(np.float32))


def _levels(env: np.ndarray, step: int) -> np.ndarray:
    from ..native.audio import blocks, pick  # noqa: PLC0415

    return pick("blocks", lambda: blocks(env, step), lambda: ctrl(env, step))


def _envelope(req: np.ndarray, attack: float, release: float, n: int, step: int) -> np.ndarray:
    from ..native.audio import pick, smooth  # noqa: PLC0415

    return pick(
        "envelope",
        lambda: smooth(req, STEP_S, attack, release, n, step),
        lambda: to_samples(ballistics(req, STEP_S, attack, release), n, step),
    )


def pause_floor(x: np.ndarray, sr: int, words: Words | None) -> float:
    """Room tone: 10th percentile of 50 ms frames at least 120 ms from any word (quietest 10 % of live frames without
    words), dBFS; -90 when there is too little of it to measure."""
    fr, n = frames(x, sr)
    if len(fr) == 0:
        return -90.0
    rms = np.sqrt((fr.astype(np.float64) ** 2).mean(1)) + 1e-12
    pm = (pause_mask(len(rms), n, sr, words) if words else np.ones(len(rms), bool)) & (rms > 1e-5)
    if pm.sum() <= 4:
        return -90.0
    return float(np.percentile(20 * np.log10(rms[pm]), 10))


def room_tone(
    x: np.ndarray,
    sr: int,
    words: Words | None,
    seconds: float,
    frame_ms: int = 50,
    quiet_pct: float = 30.0,
    seed: int | None = None,
    info: dict | None = None,
    exclude: list[tuple[float, float]] | None = None,
    *,
    compiled: bool = False,
) -> np.ndarray:
    """``seconds`` of the take's own room tone: its quietest pause frames (``frame_ms``, at least 120 ms from any word;
    the quietest live frames of the take without words), at or under the ``quiet_pct`` percentile of the pause level,
    joined in time order by 50 % sine-window overlap-add (constant power for noise, no hole between grains) and looped.

    A seam of its own: the audio stage fills joins with it (``audio.joins = "roomtone"``); an ambience bed can use it.
    ``seed``: the grains in a seeded random order (never the same twice in a row) instead of time order, so a long
    bed from a small pool has no fixed cycle. ``info`` gets ``grains`` and ``unique_s`` (the pool size).
    ``exclude``: source spans (seconds) no grain may touch, the prohibited intervals of ``rushes.privacy`` (INV-44);
    with nothing else left the result is silence."""
    x = x.mean(1) if x.ndim > 1 else x
    out_n = max(0, round(seconds * sr))
    fr, n = frames(x, sr, frame_ms)
    if out_n == 0 or len(fr) == 0:
        return np.zeros(out_n, np.float32)
    rms = np.empty(len(fr))
    chunk = max(1, 262144 // n)
    for i in range(0, len(fr), chunk):
        rms[i : i + chunk] = np.square(fr[i : i + chunk], dtype=np.float64).mean(1)
    rms = np.sqrt(rms) + 1e-12
    live = rms > 1e-5
    for a, b in exclude or ():  # a frame overlapping a prohibited span is never a donor
        live[max(0, int(np.floor(a * sr / n))) : max(0, int(np.ceil(b * sr / n)))] = False
    pm = (pause_mask(len(rms), n, sr, words) if words else np.ones(len(rms), bool)) & live
    if pm.sum() < 4:  # too few pauses: the quietest live frames instead
        pm = live
    if not pm.any():
        return np.zeros(out_n, np.float32)
    pick = pm & (rms <= np.percentile(rms[pm], quiet_pct if words else 10.0) + 1e-12)
    idx = np.flatnonzero(pick)
    if info is not None:
        info |= {"grains": int(len(idx)), "unique_s": round(len(idx) * frame_ms / 1000, 3)}
    hop = n // 2
    w = np.sin(np.pi * (np.arange(n) + 0.5) / n).astype(np.float32)  # sine window: w^2 sums to 1 at 50 % overlap
    grains = -(-(out_n + n) // hop) + 1
    if seed is not None and len(idx) > 1:
        rng = np.random.default_rng(seed)
        step = rng.integers(1, len(idx), grains)  # a non-zero jump: never the same grain twice in a row
        order = idx[np.cumsum(step) % len(idx)]
    else:
        order = idx[np.arange(grains) % len(idx)]
    if compiled and fr.dtype == np.float32:
        from ..native.exact import pick_arrays
        from ..native.music import bed_grains

        return pick_arrays("bed_grains", lambda: bed_grains(fr, order, w, out_n), lambda: _grains_python(fr, order, w, out_n))
    return _grains_python(fr, order, w, out_n)


def _grains_python(fr: np.ndarray, order: np.ndarray, w: np.ndarray, out_n: int) -> np.ndarray:
    n, hop = len(w), len(w) // 2
    y = np.zeros(len(order) * hop + n, np.float32)
    for g, row in enumerate(order):
        y[g * hop : g * hop + n] += fr[row] * w
    return y[hop : hop + out_n]  # skip the first half-grain (its fade-in)


# ---- voice bus stages -------------------------------------------------------------------------------------------------


def highpass(x: np.ndarray, sr: int, hz: float) -> np.ndarray:
    return signal.sosfilt(signal.butter(3, hz, "highpass", fs=sr, output="sos"), x).astype(np.float32)


def speech_region(n: int, sr: int, words: Words | None) -> np.ndarray | None:
    """The samples near a word when speech is sparse (``audiolab.sparse_speech``), else None: the whole track, as for
    every ordinary recording. The steps that take "loud speech" as a percentile read it from this region: over a whole
    track that is mostly silence, that percentile is silence and every word looks like a burst."""
    if not sparse_speech(words, n / sr):
        return None
    near = near_words(np.arange(n) / sr, words or [])
    return near if near.any() else None


def _of(x: np.ndarray, where: np.ndarray | None) -> np.ndarray:
    return x if where is None else x[where]


def _deplosive_python(le: np.ndarray, threshold: float, step: int, max_db: float) -> tuple[np.ndarray, np.ndarray]:
    o = ctrl(le - threshold, step)
    g = ballistics(-np.clip(o * 3, 0, max_db), STEP_S, 0.002, 0.08)
    return g, to_samples(g, len(le), step)


def deplosive(
    x: np.ndarray,
    sr: int,
    cutoff: float = 150.0,
    over: float = 6.0,
    max_db: float = 10.0,
    where: np.ndarray | None = None,
) -> tuple[np.ndarray, dict]:
    """Dip the band under ``cutoff`` when it bursts ``over`` dB above its own 95th percentile (a "p"/"b" pop).

    The reference is the band's own level, never the broadband one: the voice's fundamental lives in this band.
    ``where``: the samples it is read from (``speech_region``).
    """
    step = step_of(sr)
    lf = band(x, sr, None, cutoff)
    le = rms_env_db(lf, round(0.005 * sr))
    from ..native.audio import curve, pick  # noqa: PLC0415

    threshold = np.percentile(_of(le, where)[:: round(0.005 * sr)], 95) + over

    g, samples = pick(
        "deplosive",
        lambda: curve("split", le, step, STEP_S, 0.002, 0.08, (3, max_db, threshold)),
        lambda: _deplosive_python(le, threshold, step, max_db),
    )
    y = _split_gain(x, lf, samples)
    return y, {"events_ms": int((g < -1).sum() * STEP_S * 1000), "max_db": round(float(abs(g.min())), 1)}


def denoise(x: np.ndarray, sr: int, floor: float, engine: str, work: Path, cap: float | None = None) -> tuple[np.ndarray, str]:
    """Reduce steady noise by ``cap`` dB (default: as much as the measured room tone is over -62 dBFS + 8), 4-12 dB:
    DeepFilterNet, else ffmpeg afftdn."""
    cap = float(np.clip(floor - (DENOISE_ABOVE - 8) if cap is None else cap, 4, DENOISE_MAX))
    d = work / "denoise"
    d.mkdir(parents=True, exist_ok=True)
    src = d / "pre.wav"
    # room for the filter's latency at the end; reflected, not silent (DeepFilterNet returns NaN on digital silence)
    pad = min(_MAX_LAG, len(x) - 1)
    wav.write(src, np.pad(x, (0, pad), mode="reflect"), sr)
    if engine == "deepfilternet":
        program = find_deep_filter()
        if not program:
            raise FileNotFoundError("run rushes tools install deepfilternet")
        (d / "df").mkdir(exist_ok=True)
        subprocess.run(
            [program, "-D", "-a", f"{cap:.0f}", "-o", str(d / "df"), str(src)],
            capture_output=True,
            check=True,
        )
        y, _ = wav.read(d / "df" / src.name)
        desc = f"denoise: DeepFilterNet, at most {cap:.0f} dB"
    else:
        nf = float(np.clip(floor + 6, -80, -20))  # afftdn's floor sits ~6 dB over the 50 ms frame RMS: full nr then
        out = d / "afftdn.wav"
        af = f"afftdn=nr={cap:.0f}:nf={nf:.0f}"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", af, *wav.FLOAT_WAV, str(out)], check=True)
        y, _ = wav.read(out, expected=len(x) + pad)
        desc = f"denoise: ffmpeg {af}"
    y = y.mean(1) if y.ndim > 1 else y
    shutil.rmtree(d, ignore_errors=True)
    bad = int((~np.isfinite(y)).sum())
    if bad > len(y) // 1000:
        raise RuntimeError(f"denoise ({engine}) returned {bad} non-finite samples")
    y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)
    lag = latency(x, y, sr)  # afftdn delays its output by its window (25 ms at 48 kHz): put it back on the words
    y = y[lag : lag + len(x)]
    return np.pad(y, (0, max(0, len(x) - len(y)))).astype(np.float32), desc


def latency(x: np.ndarray, y: np.ndarray, sr: int, max_s: float = 30.0) -> int:
    """Samples (0 .. _MAX_LAG) by which ``y`` lags ``x``, by cross-correlation over their first ``max_s`` seconds."""
    return max(0, lag_samples(x, y, sr, max_lag=_MAX_LAG, max_s=max_s, both=False))


def _expander_python(
    level: np.ndarray, step: int, thr: float, ratio: float, range_db: float, k: int, hold: float, close_s: float, open_s: float
) -> tuple[np.ndarray, np.ndarray]:
    lc = ctrl(level, step)
    lc = np.maximum.reduce([np.concatenate([lc[i:], np.full(i, lc[-1])]) for i in range(k + 1)])  # look-ahead
    idx = np.arange(len(lc))
    last = np.maximum.accumulate(np.where(lc >= thr, idx, -(10**9)))
    held = (idx - last) <= round(hold / STEP_S)
    g = np.where(held, 0.0, np.maximum(-range_db, (lc - thr) * (ratio - 1)))
    g = np.minimum(ballistics(g, STEP_S, close_s, open_s), 0.0)
    return g, to_samples(g, len(level), step)


def expander(
    x: np.ndarray,
    sr: int,
    words: Words | None = None,
    floor: float | None = None,
    ratio: float = 2.0,
    range_db: float = 8.0,
    hold: float = 0.05,
    open_s: float = 0.003,
    close_s: float = 0.06,
    look: float = 0.006,
) -> tuple[np.ndarray, dict]:
    """Downward expander: below a threshold 12 dB over the room tone, kept between the take's loudness - 30 and - 18
    (so a noisy take never has its quiet speech expanded), the level drops ``ratio``:1, at most ``range_db``. Opens
    ``look`` s early, holds ``hold`` s after the voice, closes over ``close_s``: pauses get quieter without a gate's
    chop; breaths and word tails stay."""
    step = step_of(sr)
    floor = pause_floor(x, sr, words) if floor is None else floor
    i = integrated_loudness(x, sr)
    thr = float(np.clip(floor + 12, i - 30, i - 18))
    from ..native.audio import curve, pick  # noqa: PLC0415

    level = rms_env_db(x, round(0.01 * sr))
    k = max(1, round(look / STEP_S))

    params = (thr, ratio - 1, range_db, k, round(hold / STEP_S))
    g, samples = pick(
        "expander",
        lambda: curve("expander", level, step, STEP_S, close_s, open_s, params),
        lambda: _expander_python(level, step, thr, ratio, range_db, k, hold, close_s, open_s),
    )
    return (x * undb(samples)).astype(np.float32), {
        "threshold_dbfs": round(thr, 1),
        "floor_dbfs": round(floor, 1),
        "max_db": round(float(-g.min()), 2),
        "pct_time_below_-3db": round(float((g < -3).mean() * 100), 1),
    }


BREATH_OVER = 10.0  # dB over room tone: a gap sound this loud is a breath, a mouth click or a mic bump
BREATH_LEAVE = 3.0  # dB: lowered to this far over room tone at most (never to silence: the speech still breathes)
BREATH_GUARD = 0.04  # s: the gain never changes closer to a word than this (word onsets stay as they are)
BREATH_FADE = 0.01  # s: fade into and out of each lowered sound
BREATH_MERGE = 0.04  # s: sounds closer than this are one
CLICK_MAX_S = 0.03  # s: a sound this short (over the threshold, 10 ms RMS) is a click
BUMP_HZ = 200.0  # Hz: a sound with more than half its energy under this is a mic bump
TONAL_SHARE = 0.2  # a longer sound with this share of its 100 Hz-10 kHz power in one spectral bin is tonal (a hum, a
# voiced "mm", a tone): not a breath, left as it is


def tonal(x: np.ndarray, sr: int) -> bool:
    """``x`` has a strong spectral line: the largest share of its 100 Hz-10 kHz Welch power (1024 points) in one bin
    is at least ``TONAL_SHARE`` (a Hann-windowed tone puts about half there, breath noise a few per cent)."""
    f, p = signal.welch(x.astype(np.float64), sr, nperseg=min(1024, len(x)))
    p = p[(f >= 100) & (f <= 10000)]
    return bool(p.size) and float(p.max()) >= TONAL_SHARE * (float(p.sum()) or 1e-30)


def _breaths_python(events: list[tuple], atts: list[float], f: int, n: int, step: int) -> tuple[np.ndarray, np.ndarray]:
    g = np.zeros(-(-n // step))
    for (lo, s, e, hi), att in zip(events, atts, strict=True):
        i = np.arange(lo, hi)
        shape = np.clip(np.minimum.reduce([i - (s - f), (e - 1 + f) - i, i - lo, hi - 1 - i]) / f, 0.0, 1.0)
        g[lo:hi] = np.minimum(g[lo:hi], -att * shape)
    return g, to_samples(g, n, step)


def breaths(x: np.ndarray, sr: int, words: Words | None, floor: float, cap_db: float) -> tuple[np.ndarray, dict]:
    """Breaths, mouth clicks and mic bumps in the word gaps lowered, not cut (rushes#565): every run of the 10 ms RMS
    more than ``BREATH_OVER`` dB over the room tone ``floor``, at least ``BREATH_GUARD`` s from any word, comes down to
    ``BREATH_LEAVE`` dB over the room tone, by at most ``cap_db``, with ``BREATH_FADE`` s fades inside the gap. Words
    (and the guard around them) are never touched, so word onsets and speech loudness stay. A tonal sound longer than a
    click (``tonal``: a hum, a voiced sound the words missed, a tone) is not a breath and is left as it is. Without
    word timings nothing is touched (a gap cannot be told from speech)."""
    if not words:
        return x, {"skipped": "no word timings"}
    step = step_of(sr)
    lc = _levels(rms_env_db(x, round(0.01 * sr)), step)
    low = band(x, sr, None, BUMP_HZ)
    thr = floor + BREATH_OVER
    events = []
    f = max(1, round(BREATH_FADE / STEP_S))
    merge = round(BREATH_MERGE / STEP_S)
    count = {"breath": 0, "click": 0, "bump": 0, "tonal": 0}
    atts: list[float] = []
    edges, end = [], 0.0
    for a, b in sorted((float(a), float(b)) for a, b in words):
        edges.append((end, a))
        end = max(end, b)
    edges.append((end, len(x) / sr))
    for ga, gb in edges:
        lo, hi = round((ga + BREATH_GUARD) / STEP_S), min(len(lc), round((gb - BREATH_GUARD) / STEP_S))
        if hi - lo <= 2 * f:
            continue
        over = np.flatnonzero(lc[lo:hi] > thr)
        if not len(over):
            continue
        cut = np.flatnonzero(np.diff(over) > merge)
        for s, e in zip(over[np.r_[0, cut + 1]] + lo, over[np.r_[cut, len(over) - 1]] + lo + 1):
            att = float(min(cap_db, lc[s:e].max() - floor - BREATH_LEAVE))
            i0, i1 = s * step, min(len(x), e * step)
            energy = float(np.sum(x[i0:i1].astype(np.float64) ** 2)) or 1e-24
            if float(np.sum(low[i0:i1].astype(np.float64) ** 2)) > 0.5 * energy:
                kind = "bump"
            elif (e - s) * STEP_S <= CLICK_MAX_S:
                kind = "click"
            elif tonal(x[i0:i1], sr):
                count["tonal"] += 1
                continue
            else:
                kind = "breath"
            count[kind] += 1
            atts.append(att)
            events.append((lo, s, e, hi))
    rep = {
        "cap_db": float(cap_db),
        "threshold_dbfs": round(thr, 1),
        "events": len(atts),
        "breaths": count["breath"],
        "clicks": count["click"],
        "bumps": count["bump"],
        "tonal_left": count["tonal"],
        "removed_db": round(sum(atts), 1),
        "max_db": round(max(atts, default=0.0), 2),
    }
    if not atts:
        return x, rep
    from ..native.audio import breath_curve, pick  # noqa: PLC0415

    _, samples = pick(
        "breaths", lambda: breath_curve(events, atts, f, len(x), step), lambda: _breaths_python(events, atts, f, len(x), step)
    )
    return (x * undb(samples)).astype(np.float32), rep


def eq(x: np.ndarray, sr: int, bells: list) -> np.ndarray:
    """Static EQ: peaking bells ``[hz, q, gain_db]``."""
    for f, q, g in bells:
        x = signal.sosfilt(peaking_sos(float(f), float(q), float(g), sr), x)
    return np.asarray(x, np.float32)


def sibilance_band(x: np.ndarray, sr: int) -> tuple[float, float]:
    """The take's own sibilance band: spectral centroid (3-12 kHz) of its most sibilant speech frames, +-0.43 octave."""
    nyq = 0.45 * sr
    fr, n = frames(x, sr, 20)
    hi = band(x, sr, 4000, None if nyq <= 4000 else nyq)
    fh, _ = frames(hi.astype(np.float32), sr, 20)
    e_all = (fr.astype(np.float64) ** 2).mean(1) + 1e-24
    e_hi = (fh.astype(np.float64) ** 2).mean(1) + 1e-24
    live = 10 * np.log10(e_all) > np.percentile(10 * np.log10(e_all), 95) - 30
    c = 6500.0
    if live.sum() >= 4:
        r = np.where(live, e_hi / e_all, -1)
        top = np.argsort(r)[-max(2, int(live.sum() * 0.05)) :]
        f, p = signal.welch(fr[top].ravel(), sr, nperseg=min(1024, n * len(top)))
        sel = (f >= 3000) & (f <= min(12000, nyq))
        if p[sel].sum() > 0:
            c = float((f[sel] * p[sel]).sum() / p[sel].sum())
    c = float(np.clip(c, 4500, 8000))
    return round(max(SIB_LOW, c / 1.35)), round(min(c * 1.35, nyq))


def _deesser_python(
    hb: np.ndarray, broad: np.ndarray, ref: float, over: float, rel: float, ratio: float, max_db: float, step: int
) -> tuple[np.ndarray, np.ndarray]:
    o = np.maximum(hb - (ref - over), hb - (broad + rel))
    o = ctrl(np.where(hb > ref - 40, o, 0.0), step)
    g = ballistics(-np.clip(o * (1 - 1 / ratio), 0, max_db), STEP_S, 0.001, 0.06)
    return g, to_samples(g, len(hb), step)


def deesser(
    x: np.ndarray,
    sr: int,
    band_hz: tuple[float, float] | None = None,
    over: float = 6.0,
    ratio: float = 3.0,
    max_db: float = 8.0,
    rel: float = DEESS_REL,
    where: np.ndarray | None = None,
) -> tuple[np.ndarray, dict]:
    """Split-band de-esser: only the sibilance band is turned down, the rest passes untouched (``x - (1 - g) * band``).

    It acts where the band exceeds loud speech (90th percentile RMS) - ``over`` dB, or comes within ``rel`` dB of the
    broadband level at that moment (the band dominating the voice: an "s", however quiet the take), ``ratio``:1 on the
    excess, at most ``max_db``; never on the band's own noise (40 dB under loud speech). ``where``: the samples loud
    speech and the band are read from (``speech_region``)."""
    step = step_of(sr)
    lo, hi = band_hz or sibilance_band(_of(x, where), sr)
    hf = band(x, sr, lo, hi)
    w = round(0.01 * sr)
    ref = np.percentile(_of(rms_env_db(x, w), where)[::w], 90)
    hb = rms_env_db(hf, round(0.005 * sr))
    from ..native.audio import curve, pick  # noqa: PLC0415

    broad = rms_env_db(x, round(0.005 * sr))

    params = (1 - 1 / ratio, max_db, ref - over, rel, ref - 40)
    g, samples = pick(
        "deesser",
        lambda: curve("split", hb, step, STEP_S, 0.001, 0.06, params, broad),
        lambda: _deesser_python(hb, broad, ref, over, rel, ratio, max_db, step),
    )
    y = _split_gain(x, hf, samples)
    return y, {
        "band": [int(lo), int(hi)],
        "ms_active": int((g < -1).sum() * STEP_S * 1000),
        "max_db": round(float(-g.min()), 1),
    }


def air_shelf(x: np.ndarray, sr: int, gain_db: float, hz: float = AIR_HZ) -> tuple[np.ndarray, dict]:
    """A gentle high shelf for air above 10 kHz, after de-essing; the 2-5 kHz presence band stays flat."""
    if gain_db <= 0:
        return x, {"hz": float(hz), "db": 0.0}
    y = signal.sosfilt(highshelf_sos(float(hz), float(gain_db), sr), x).astype(np.float32)
    return y, {"hz": float(hz), "db": float(gain_db)}


def _phrase_mask(n: int, sr: int, words: Words) -> np.ndarray:
    """Sample-rate speech phrases: nearby word spans share one continuous gain ride."""
    active = np.zeros(n, bool)
    for a, b in speech_phrases(words):
        active[max(0, round(a * sr)) : min(n, max(round(b * sr), round(a * sr) + 1))] = True
    return active


def _rate_limited_gain(target: np.ndarray, step_s: float) -> np.ndarray:
    """Slow attack/release smoothing followed by an exact dB/s slew bound."""
    out = np.zeros(len(target), np.float64)
    state = 0.0
    max_step = SPEECH_LEVEL_MAX_SLOPE * step_s
    for i, want in enumerate(target.tolist()):
        tau = SPEECH_LEVEL_ATTACK if abs(want) > abs(state) else SPEECH_LEVEL_RELEASE
        smooth = np.exp(-step_s / tau) * state + (1 - np.exp(-step_s / tau)) * want
        state += float(np.clip(smooth - state, -max_step, max_step))
        out[i] = state
    return out


def _speech_gain_python(
    target: np.ndarray, times: np.ndarray, active: np.ndarray, sr: int, control_s: float, max_db: float
) -> np.ndarray:
    control = _rate_limited_gain(target, control_s)
    duration = len(active) / sr
    inside = times < duration
    gain = np.interp(
        np.arange(len(active)) / sr,
        np.concatenate(([0.0], times[inside], [duration])),
        np.concatenate(([0.0], control[inside], [0.0])),
    )

    # Anchor every phrase to 0 dB at both edges. The distance cap has exactly the same slope as the slew limiter, and
    # gain is identically zero outside confirmed timed phrases.
    edges = np.flatnonzero(np.diff(np.concatenate([[False], active, [False]]).astype(np.int8)))
    gain[~active] = 0.0
    for a, b in edges.reshape(-1, 2):
        distance = np.minimum(np.arange(b - a), np.arange(b - a)[::-1]) / sr
        cap = SPEECH_LEVEL_MAX_SLOPE * distance
        gain[a:b] = np.sign(gain[a:b]) * np.minimum(np.abs(gain[a:b]), cap)
    return np.clip(gain, -float(max_db), float(max_db))


def speech_leveller(
    x: np.ndarray,
    sr: int,
    words: Words | None,
    target_lra: float,
    max_db: float = SPEECH_LEVEL_MAX_DB,
) -> tuple[np.ndarray, dict]:
    """Slow, VAD-gated gain riding toward a speech-only LRA target.

    The detector uses three seconds of K-weighted active speech and ignores long pauses. It only reduces excess LRA
    (an already-even voice is not expanded), caps the ride at ``+-max_db``, and moves at no more than 3 dB/s. Words up
    to 0.5 seconds apart form a phrase with one continuous ride; gain returns to unity inside each phrase edge and
    samples outside confirmed timed phrases are copied exactly. Without word timings, levelling is skipped.
    """
    if not words:
        return x.astype(np.float32, copy=True), {
            "target_lra": float(target_lra),
            "before_lra": 0.0,
            "after_lra": 0.0,
            "gain_min_db": 0.0,
            "gain_max_db": 0.0,
            "max_slope_db_s": 0.0,
            "attack_s": SPEECH_LEVEL_ATTACK,
            "release_s": SPEECH_LEVEL_RELEASE,
            "skipped": "no word timings; speech not confirmed",
        }
    before = speech_dynamics(x, sr, words)
    lra = float(before["voice_lra"])
    base_info = {
        "target_lra": float(target_lra),
        "before_lra": lra,
        "gain_min_db": 0.0,
        "gain_max_db": 0.0,
        "max_slope_db_s": 0.0,
        "attack_s": SPEECH_LEVEL_ATTACK,
        "release_s": SPEECH_LEVEL_RELEASE,
    }
    if target_lra <= 0 or lra <= target_lra or not len(x):
        return x.astype(np.float32, copy=True), base_info | {"after_lra": lra}

    centres, level = speech_level_series(x, sr, words)
    if not len(level):
        return x.astype(np.float32, copy=True), base_info | {"after_lra": lra}
    strength = 1.0 - float(target_lra) / lra
    desired = np.clip((np.median(level) - level) * strength, -float(max_db), float(max_db))

    control_s = 0.01
    count = max(1, -(-len(x) // max(1, round(control_s * sr))))
    times = (np.arange(count) + 0.5) * control_s
    target = np.interp(times, centres, desired, left=0.0, right=0.0)
    active = _phrase_mask(len(x), sr, words)
    control_active = active[np.minimum((times * sr).astype(int), len(active) - 1)]
    target[~control_active] = 0.0
    from ..native.audio import pick, ride  # noqa: PLC0415

    gain = pick(
        "ride",
        lambda: ride(
            target, times, active, sr, control_s, SPEECH_LEVEL_ATTACK, SPEECH_LEVEL_RELEASE, SPEECH_LEVEL_MAX_SLOPE, max_db
        ),
        lambda: _speech_gain_python(target, times, active, sr, control_s, max_db),
    )
    y = x.astype(np.float32, copy=True)
    y[active] *= np.asarray(undb(gain[active]), dtype=np.float32)
    one_ms = max(1, round(0.001 * sr))
    sampled = gain[::one_ms]
    slope = float(np.max(np.abs(np.diff(sampled))) / (one_ms / sr)) if len(sampled) > 1 else 0.0
    after = speech_dynamics(y, sr, words)
    info = base_info | {
        "after_lra": float(after["voice_lra"]),
        "gain_min_db": round(float(gain.min()), 2),
        "gain_max_db": round(float(gain.max()), 2),
        "max_slope_db_s": round(slope, 3),
    }
    return y, info


def voice_f0(x: np.ndarray, sr: int, frame_s: float = 0.04, fmin: float = 70.0, fmax: float = 400.0) -> float | None:
    """The voice's median fundamental (Hz): normalised autocorrelation of each loud frame (within 25 dB of the loudest
    10 %), its first peak between ``fmin`` and ``fmax`` taken when it is at least 0.5 (voiced), parabolic-interpolated.
    None when fewer than 5 frames are voiced (noise, silence, no voice)."""
    hop = round(sr / 8000)  # pitch needs no more than 8 kHz
    y = signal.resample_poly(x.astype(np.float64), 1, hop) if hop > 1 else x.astype(np.float64)
    fs = sr / hop
    n = round(frame_s * fs)
    m = len(y) // n
    if m < 5:
        return None
    fr = y[: m * n].reshape(m, n)
    fr = fr - fr.mean(1, keepdims=True)
    e = (fr**2).mean(1)
    if not (e > 0).any():
        return None
    edb = 10 * np.log10(e + 1e-24)
    loud = edb > np.percentile(edb, 90) - 25
    lo, hi = int(fs / fmax), min(n - 2, int(fs / fmin) + 1)
    f0s = []
    win = np.hanning(n)
    for f in fr[loud]:
        f = f * win
        spec = np.fft.rfft(f, 2 * n)
        ac = np.fft.irfft(np.abs(spec) ** 2)[:n]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0] / np.maximum(1 - np.arange(n) / n, 0.25)  # unbias the window's taper
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] < 0.5 or k <= lo or k >= hi - 1:
            continue
        a, b, c = ac[k - 1], ac[k], ac[k + 1]
        d = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
        f0s.append(fs / (k + d))
    return round(float(np.median(f0s)), 1) if len(f0s) >= 5 else None


def warmth(
    x: np.ndarray,
    sr: int,
    shelf_db: float = 2.0,
    mud_cut: bool = True,
    ref: np.ndarray | None = None,
    f0: float | None = None,
    mud_max: float = 4.0,
    guard: bool = True,
    max_boom: float = BOOM_MAX,
    words: Words | None = None,
) -> tuple[np.ndarray, dict]:
    """Body without boom or mud (on by default: ``audio.warmth``): a broad bell (Q 0.8) of ``shelf_db`` on the chest,
    centred at 1.25 x the voice's median f0 (``voice_f0``; 160-200 Hz; 160 with ``bell_reason`` recorded when there is
    no measurable pitch). With ``guard``, every tentative bell is measured. A voice is guarded when its pitch is under
    110 Hz, its 150-400 Hz share is already above -3 dB, its source or tentative output exceeds ``max_boom``, or the
    tentative output rises over 1 dB above the source under 150 Hz. The guarded bell is reduced until the finished
    sub-150 Hz share is safely inside either QA limit: the absolute cap or the source-relative allowance. Its local
    contribution also stays under 0.2 dB, reserving room for the later dynamics stages. Then, with ``mud_cut``, a
    bell at 300 Hz takes back any 150-400 Hz energy (relative to the whole band, speech frames) that sits more than 1 dB
    over the source ``ref`` (or over the input when no ``ref``), at most ``mud_max`` dB. The high-pass already removed
    the rumble under it."""
    f0 = voice_f0(word_samples(x, sr, words), sr) if f0 is None else f0
    hz = float(np.clip(1.25 * f0, BELL_LOW, 200.0)) if f0 else BELL_LOW
    y = signal.sosfilt(peaking_sos(hz, 0.8, float(shelf_db), sr), x).astype(np.float32) if shelf_db else x
    reasons = []
    if not f0:  # no pitch to centre on (too few voiced frames): the middle of the chest range, and say so
        reasons.append(f"no measurable pitch (fewer than 5 voiced frames): the default centre, {BELL_LOW:g} Hz")
    speech = speech_samples(x, sr, words)
    original = speech if ref is None else speech_samples(ref, sr, words)
    lowmid = band_ratio(speech, sr, *LOWMID)
    low_voice = f0 is not None and f0 < BOOM_F0
    body_heavy = lowmid is not None and lowmid > BOOM_LOWMID
    input_boom = band_ratio(speech, sr, 0.0, BOOM_CUT) if guard and shelf_db else None
    source_boom_ratio = band_ratio(original, sr, 0.0, BOOM_CUT) if input_boom is not None else None
    b1 = band_ratio(speech_samples(y, sr, words), sr, 0.0, BOOM_CUT) if input_boom is not None else None
    source_rise = b1 - source_boom_ratio if source_boom_ratio is not None and b1 is not None else None
    source_boom = source_boom_ratio is not None and source_boom_ratio > max_boom
    output_boom = b1 is not None and b1 > max_boom - BOOM_SAFETY
    excess_rise = source_rise is not None and source_rise > BOOM_SOURCE_RISE - BOOM_SAFETY
    at_risk = low_voice or body_heavy or source_boom or output_boom or excess_rise
    if guard and shelf_db and at_risk:
        eased = min(float(shelf_db), GUARDED_BELL_MAX) if low_voice or body_heavy or source_boom else float(shelf_db)

        def bell_at(gain: float) -> tuple[np.ndarray, float | None]:
            candidate = x if gain == 0 else signal.sosfilt(peaking_sos(hz, 0.8, gain, sr), x).astype(np.float32)
            boom = band_ratio(speech_samples(candidate, sr, words), sr, 0.0, BOOM_CUT)
            return candidate, boom

        def boom_safe(boom: float) -> bool:
            qa_safe = boom <= max_boom - BOOM_SAFETY or (
                source_boom_ratio is not None and boom - source_boom_ratio <= BOOM_SOURCE_RISE - BOOM_SAFETY
            )
            local_safe = input_boom is not None and boom - input_boom <= BOOM_RISE - BOOM_SAFETY
            return qa_safe and local_safe

        candidate, candidate_boom = bell_at(eased)
        candidate_ok = candidate_boom is not None and boom_safe(candidate_boom)
        if candidate_boom is not None and not candidate_ok:
            lo, hi = 0.0, eased
            for _ in range(12):
                mid = (lo + hi) / 2
                _candidate, mid_boom = bell_at(mid)
                if mid_boom is not None and boom_safe(mid_boom):
                    lo = mid
                else:
                    hi = mid
            eased = np.floor(lo * 100) / 100
            candidate, candidate_boom = bell_at(eased)
        eased = float(eased)
        if eased < float(shelf_db):
            risks = []
            if low_voice:
                risks.append(f"f0 {f0:g} Hz is below {BOOM_F0:g} Hz")
            if body_heavy:
                risks.append(f"150-400 Hz share is {lowmid:g} dB")
            if source_boom:
                risks.append(f"source share under 150 Hz is {source_boom_ratio:g} dB, over the {max_boom:g} dB cap")
            elif output_boom:
                risks.append(f"the tentative bell put the share under 150 Hz at {b1:g} dB, over the {max_boom:g} dB cap")
            if excess_rise:
                risks.append(f"the tentative chain lifted the share under 150 Hz by {source_rise:.1f} dB")
            reasons.append(f"bell eased from {float(shelf_db):g} to {eased:g} dB: " + "; ".join(risks))
            shelf_db = eased
            y = candidate
    info: dict = {"f0_hz": f0, "bell_hz": round(hz, 1), "bell_db": float(shelf_db), "mud_db": 0.0}
    if reasons:
        info["bell_reason"] = "; ".join(reasons)
    if mud_cut:
        base = band_ratio(original, sr, *LOWMID)
        cut = 0.0
        for _ in range(3):
            now = band_ratio(speech_samples(y, sr, words), sr, *LOWMID)
            if base is None or now is None or now - base <= 1.0 or cut >= mud_max:
                break
            cut = float(min(mud_max, cut + (now - base - 0.5) * 1.6))
            y = signal.sosfilt(
                peaking_sos(300.0, 1.0, -cut, sr),
                x if not shelf_db else signal.sosfilt(peaking_sos(hz, 0.8, float(shelf_db), sr), x),
            ).astype(np.float32)
        info["mud_db"] = round(-cut, 2)
    return y, info


def saturate(x: np.ndarray, sr: int, amount: float, over: int = 4) -> np.ndarray:
    """Light tube-style saturation, ``amount`` 0-1: an asymmetric tanh curve (even and odd harmonics) run at ``over`` x
    the sample rate and filtered back down, so the new harmonics above Nyquist never fold back (no aliasing). The drive
    is set from the signal's own peak so the effect is the same on a quiet and a hot take; ``amount`` is the wet share.
    Level-neutral at low levels (unit slope at 0) and never louder than the input's peak."""
    if amount <= 0 or not len(x):
        return x
    pk = float(np.abs(x).max())
    if pk <= 0:
        return x
    up = signal.resample_poly(x.astype(np.float64), over, 1)
    k = 1.2 / pk  # the peak drives tanh to about 0.83: gentle
    b = 0.15  # asymmetry: a little 2nd harmonic
    w = (np.tanh(k * up + b) - np.tanh(b)) / (k * (1 - np.tanh(b) ** 2))
    y = signal.resample_poly(w, 1, over)[: len(x)]
    out = (1 - amount) * x + amount * y
    m = float(np.abs(out).max())
    return (out * (pk / m if m > pk else 1.0)).astype(np.float32)


def parallel_compress(
    x: np.ndarray,
    sr: int,
    mix: float,
    ratio: float = 4.0,
    threshold_below: float = 20.0,
    where: np.ndarray | None = None,
) -> tuple[np.ndarray, dict]:
    """New York compression: a fast 4:1 copy (5 ms look-ahead, 120 ms release, threshold ``threshold_below`` dB under loud speech)
    mixed under the dry voice at ``mix`` (0-1). The quiet detail comes up, the peaks stay; the later linear gain sets
    the level again."""
    if mix <= 0:
        return x, {"mix": 0.0}
    step = step_of(sr)
    env = rms_env_db(x, round(0.005 * sr))
    lvl = _levels(env, step)
    thr = float(np.percentile(lvl if where is None else env[where], 95)) - threshold_below
    req = minimum_filter1d(np.minimum(0.0, (lvl - thr) * (1 / ratio - 1)), 11, mode="nearest")  # 5 ms look-ahead
    wet = (x * undb(_envelope(req, 0.001, 0.12, len(x), step))).astype(np.float32)
    # matched to the dry loudness before mixing, so mix is a share, not a level change
    wet = wet * np.float32(np.sqrt((x.astype(np.float64) ** 2).mean() / max((wet.astype(np.float64) ** 2).mean(), 1e-24)))
    return ((x + mix * wet) / (1 + mix)).astype(np.float32), {"mix": float(mix), "threshold_dbfs": round(thr, 1)}


def tone_match(
    x: np.ndarray, sr: int, ref: float | None, tol: float = TONE_TOL, cap: float = TONE_MAX, *, words: Words | None = None
) -> tuple[np.ndarray, dict]:
    """Put the voice's brightness back to its source's: when the speech's energy above 5 kHz relative to the whole band
    (``audiolab.hf_ratio``) is more than ``tol`` dB over the source's ``ref``, a high shelf at 5 kHz takes the excess
    (re-measured, at most ``cap`` dB). Leveling and peak catching lift consonants against vowels; this never boosts."""
    now = speech_hf_ratio(x, sr, words)
    info: dict = {"source_hf_ratio": ref, "before_hf_ratio": now, "shelf_db": 0.0}
    if ref is None or now is None or now - ref <= tol:
        info["after_hf_ratio"] = now
        return x, info
    y, cut = x, 0.0
    for _ in range(4):
        cut = float(np.clip(cut + (now - ref) * 1.3, 0.0, cap))  # the shelf reaches a little under 5 kHz: undershoots
        y = signal.sosfilt(highshelf_sos(HF_CUT * 0.8, -cut, sr), x).astype(np.float32)
        now = speech_hf_ratio(y, sr, words)
        if now is None or now - ref <= tol / 2 or cut >= cap:
            break
    info |= {"shelf_db": round(-cut, 2), "after_hf_ratio": now}
    return y, info


def bright_match(
    x: np.ndarray,
    sr: int,
    ref: float | None,
    over: float,
    limit: float = BRIGHT_MAX,
    cap: float = TONE_MAX,
    *,
    words: Words | None = None,
) -> tuple[np.ndarray, dict]:
    """The brightness check of qa (``harshness``), asked after the last step that changes the tone. Catching peaks lowers the
    vowels under them, and in a clip of a few words that alone can make the voice more than 1 dB brighter than its source
    ``ref`` (its ``tone_ratios`` ``hf_ratio``, as qa reads it). Above ``limit``, try a high shelf of up to ``cap`` dB.
    Keep it only if the voice is less bright after catching peaks again."""
    before = tone_ratios(x, sr, words).get("hf_ratio")
    info: dict = {"source_hf_ratio": ref, "before_hf_ratio": before, "after_hf_ratio": before, "shelf_db": 0.0}
    if ref is None or before is None:
        return x, info
    info["limit_db"] = limit
    if round(before - ref, 2) <= limit or cap <= 0:
        return x, info
    y, now, cut, goal, effect = x, before, 0.0, ref + limit - BRIGHT_SAFETY, 1.0
    for _ in range(8):  # always from the same voice: one shelf in the end, never one on top of another
        cut = float(min(cap, cut + max(0.05, (now - goal) / effect)))
        y = signal.sosfilt(highshelf_sos(HF_CUT * 0.8, -cut, sr), x).astype(np.float32)
        y, catcher = peak_catcher(y, sr, over, tolerance=0.05)
        now = tone_ratios(y, sr, words)["hf_ratio"]
        if now is None or now <= goal + BRIGHT_SAFETY / 2 or cut >= cap:
            break
        effect = float(np.clip((before - now) / cut, 0.75, 1.0))  # dB of brightness per dB of shelf, for the next guess
    if now is None or now >= before:
        return x, info
    return y, info | {"shelf_db": round(-cut, 2), "after_hf_ratio": now, "peak_catcher": catcher}


def boom_match(
    x: np.ndarray, sr: int, ref: np.ndarray, max_boom: float = BOOM_MAX, words: Words | None = None
) -> tuple[np.ndarray, dict]:
    """Check the same words as QA. Find the smallest single shelf cut reaching twice BOOM_SAFETY
    below the limit, or leave the samples alone if unreachable.
    """
    source = tone_ratios(ref, sr, words)["sub150_ratio"]
    before = tone_ratios(x, sr, words)["sub150_ratio"]
    info: dict = {"source_sub150_ratio": source, "before_sub150_ratio": before, "after_sub150_ratio": before, "shelf_db": 0.0}
    if words:
        info["timed"] = True
    if source is None or before is None:
        return x, info
    limit = info["limit_db"] = max(max_boom, round(source + BOOM_SOURCE_RISE, 2))
    if before <= limit:
        return x, info

    # Search in hundredths of a dB so the audit records the exact cut. Always filter the original.
    target = round(limit - 2 * BOOM_SAFETY, 10)
    lo, hi = 1, round(100 * BOOM_MATCH_MAX)
    while True:
        cut = (lo + hi) // 2
        y = signal.sosfilt(lowshelf_sos(BOOM_CUT, -cut / 100, sr), x).astype(np.float32)
        after = tone_ratios(y, sr, words)["sub150_ratio"]
        qualifies = after is not None and after <= target
        if lo == hi:
            if not qualifies:
                return x, info | {"unreachable": True}
            return y, info | {"shelf_db": -cut / 100, "after_sub150_ratio": after}
        if qualifies:
            hi = cut
        else:
            lo = cut + 1


def _leveler_python(
    level: np.ndarray, step: int, threshold: float, ratio: float, knee: float, attack: float, release: float
) -> tuple[np.ndarray, np.ndarray]:
    lvl = ctrl(level, step)
    o = lvl - threshold
    k = (1 / ratio - 1) * np.where(o >= knee / 2, o, np.where(o > -knee / 2, (o + knee / 2) ** 2 / (2 * knee), 0.0))
    g = ballistics(k, STEP_S, attack, release)
    return g, to_samples(g, len(level), step)


def leveler(
    x: np.ndarray,
    sr: int,
    threshold: float,
    ratio: float = 2.0,
    attack: float = 0.02,
    release: float = 0.3,
    knee: float = 2.8,
) -> tuple[np.ndarray, dict]:
    """RMS compressor, ``ratio``:1 over ``threshold`` dBFS (20 ms RMS detector, soft knee, ``attack`` / ``release``):
    evens the level from phrase to phrase. No makeup gain; the linear gain to the target comes later."""
    step = step_of(sr)
    from ..native.audio import curve, pick  # noqa: PLC0415

    level = rms_env_db(x, round(0.02 * sr))

    params = (threshold, 1 / ratio - 1, knee)
    g, samples = pick(
        "leveler",
        lambda: curve("leveler", level, step, STEP_S, attack, release, params),
        lambda: _leveler_python(level, step, threshold, ratio, knee, attack, release),
    )
    return (x * undb(samples)).astype(np.float32), {
        "mean_db": round(float(-g.mean()), 2),
        "p95_db": round(float(-np.percentile(g, 5)), 2),
    }


def peak_catcher(x: np.ndarray, sr: int, over: float = PEAK_OVER, *, tolerance: float = 0.3) -> tuple[np.ndarray, dict]:
    """Look-ahead limiter so peaks end at most ``over`` dB above the loudness that is left: consonant transients only.

    Limiting lowers the loudness a little, so the ceiling is re-solved (a few secant steps) until peak-to-loudness is
    within ``tolerance`` dB of ``over``. Linear makeup preserves this peak-to-loudness ratio."""
    i_in = integrated_loudness(x, sr)
    pk = peak_blocks(x, sr, processing=True)

    def run(c: float) -> tuple[np.ndarray, np.ndarray, float]:
        y, gr = limit(x, sr, c, attack=0.003, release=0.025, peaks=pk)
        return y, gr, c - integrated_loudness(y, sr)

    c0 = i_in + over
    y, gr, p0 = run(c0)
    c1 = c0 + (over - p0)
    lowest = c0 - PEAK_CHASE  # one short word: its loudness falls as fast as its peak, so no ceiling gets there
    for _ in range(4):
        if abs(p0 - over) <= tolerance or c1 >= c0 + 6 or c1 < lowest:
            break
        y1, gr1, p1 = run(c1)
        y, gr = y1, gr1
        slope = float(np.clip((p1 - p0) / (c1 - c0), 0.1, 1.0)) if c1 != c0 else 1.0
        c0, p0, c1 = c1, p1, c1 + (over - p1) / slope
    act = gr[gr > 0.05]
    return y, {
        "ceiling_dbfs": round(c0, 1),
        "over_db": round(p0, 2),
        "pct_active": round(float((gr > 0.5).mean() * 100), 2),
        "gr_max_db": round(float(gr.max()) if gr.size else 0.0, 2),
        "gr_p99_db": round(float(np.percentile(act, 99)) if act.size else 0.0, 2),
    }


# ---- master -----------------------------------------------------------------------------------------------------------


def master_limit(
    x: np.ndarray, sr: int, tp: float, peaks: np.ndarray | None = None, *, trial: np.float32 | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """The master safety limiter: 4x-oversampled look-ahead at ``tp`` - 0.1 dBTP, 5 ms attack, 80 ms release."""
    return limit(x, sr, tp - 0.1, attack=0.005, release=0.08, peaks=peaks, trial=trial)


def solve_gain(mix: np.ndarray, sr: int, target: float, tp: float, hi: float | None = None) -> float:
    """The linear gain (dB) that, followed by ``master_limit(.., tp)``, puts the integrated loudness on ``target``.

    Solved with the limiter in the loop (secant steps), so limiting never leaves the master short of the target.
    ``hi``: the most gain allowed (the closest gain at or under it when the target needs more).
    """
    i0 = integrated_loudness(mix, sr)
    if i0 <= -70:
        return 0.0
    pk = peak_blocks(mix, sr, processing=True)

    def out(g: float) -> float:
        factor = np.float32(undb(g))
        if mix.dtype == np.float32 and mix.shape[1:] in ((), (1,), (2,)):
            y, _ = master_limit(mix, sr, tp, peaks=pk * factor, trial=factor)
        else:
            y, _ = master_limit(mix * factor, sr, tp, peaks=pk * factor)
        return integrated_loudness(y, sr)

    lim = float("inf") if hi is None else float(hi)
    g0 = min(target - i0, lim)
    o0 = out(g0)
    if abs(o0 - target) <= SOLVE_TOL:
        return g0
    best = (abs(o0 - target), g0)
    g1 = min(lim, g0 + (target - o0))
    for _ in range(16):
        if g1 == g0:
            break
        o1 = out(g1)
        best = min(best, (abs(o1 - target), g1))
        if abs(o1 - target) <= SOLVE_TOL:
            break
        slope = float(np.clip((o1 - o0) / (g1 - g0), 0.05, 1.0)) if g1 != g0 else 1.0
        g0, o0, g1 = g1, o1, min(lim, g1 + float(np.clip((target - o1) / slope, -12.0, 12.0)))
        if g1 == g0 or g1 > target - i0 + 40:  # the limiter cannot get there (dense transients): give up, keep the closest
            break
    return float(best[1])


# ---- music bed and SFX bus --------------------------------------------------------------------------------------------


def speech_activity(x: np.ndarray, sr: int, words: Words | None, pad: float = SPEECH_PAD) -> np.ndarray:
    """Per control block: words widened by ``pad``, empty for confirmed no speech. Only None uses the level fallback."""
    step = step_of(sr)
    nb = -(-len(x) // step)
    if words is not None:
        act = np.zeros(nb, bool)
        if words:
            # Search the original block centres, including both ends even at a floating-point tie.
            # The block containing each edge is the only one whose centre needs testing.
            edges = np.array([(a - pad, b + pad) for a, b in words])
            edges[np.isnan(edges).any(axis=1)] = 0
            blocks = np.clip(edges / STEP_S, 0, nb).astype(np.intp)
            t = (blocks + 0.5) * STEP_S
            starts = blocks[:, 0] + (t[:, 0] < edges[:, 0])
            stops = blocks[:, 1] + (t[:, 1] <= edges[:, 1])
            for i, j in zip(starts, stops, strict=True):
                act[i:j] = True
        return act
    lv = ctrl(rms_env_db(x, round(0.05 * sr)), step)
    return lv > np.percentile(lv, 95) - 30


def hold_gaps(act: np.ndarray, max_gap: int) -> np.ndarray:
    """Fill every inactive run of at most ``max_gap`` blocks that has activity on both sides (a hold): the duck stays
    down through a breath or a short pause and releases only in a real gap. Edges are never filled."""
    act = np.asarray(act, bool)
    if max_gap <= 0 or not act.any():
        return act.copy()
    out = act.copy()
    on = np.flatnonzero(act)
    gaps = np.diff(on) - 1
    for i in np.flatnonzero((gaps > 0) & (gaps <= max_gap)):
        out[on[i] + 1 : on[i + 1]] = True
    return out


def _load(path: Path, sr: int) -> np.ndarray:
    # music and effects come from anywhere: recorders and old programs write a wrong size in the header, and they play
    y, r = sf.read(str(path), dtype="float32", always_2d=True)
    if r != sr:
        y = signal.resample_poly(y, sr, r, axis=0).astype(np.float32)
    return y


def _load_mono(path: Path, sr: int) -> np.ndarray:
    return _load(path, sr).mean(1)


def _load_stereo(path: Path, sr: int) -> np.ndarray:
    """``(n, 2)``: a stereo file as it is, a mono one on both channels, more channels folded to their mean."""
    y = _load(path, sr)
    if y.shape[1] == 2:
        return y
    m = y.mean(1)
    return np.stack([m, m], 1)


def music_bed(
    path: Path,
    voice: np.ndarray,
    sr: int,
    act: np.ndarray,
    C: dict,
    pad: float = 0.0,
    words: Words | None = None,
    ref: float | None = None,
) -> tuple[np.ndarray, dict]:
    """The bed (stereo, ``(n, 2)``) looped to the voice's length, ``music_duck_db - duck_db`` under the voice, ducked
    ``duck_db`` while it speaks. Pauses shorter than ``duck_hold`` s keep it ducked (``hold_gaps``) before the
    ``duck_attack`` / ``duck_release`` ballistics, so it never swells in a breath. ``pad``: how far ``act`` was widened
    on each side of the words (``speech_activity``), so ``duck_hold`` measures the real pause between words. The bed
    fades out at its end, after the last word (``close_out``), never stopping mid-phrase. ``ref``: the loudness to sit
    under instead of the voice's (an edit without speech has no voice to measure)."""
    y = _load_stereo(path, sr)
    start = round(float(C.get("music_start_s") or 0.0) * sr) % max(1, len(y))  # where in the track the music starts
    y = np.tile(y, (-(-(len(voice) + start) // max(1, len(y))), 1))[start : start + len(voice)]
    duck = float(C["duck_db"])
    want = (integrated_loudness(voice, sr) if ref is None else ref) - (float(C["music_duck_db"]) - duck)
    g0 = want - integrated_loudness(y, sr)
    hold = float(C.get("duck_hold", 0.0))
    held = hold_gaps(act, round(max(0.0, hold - 2 * pad) / STEP_S) - 1)
    from ..native.audio import pick, scale  # noqa: PLC0415

    env = _envelope(np.where(held, -duck, 0.0), float(C["duck_attack"]), float(C["duck_release"]), len(y), step_of(sr))
    g = undb(env)
    factor = np.float32(undb(g0))
    bed = pick("bed", lambda: scale(y, g, factor), lambda: (y * factor * g[:, None]).astype(np.float32))
    fade = close_out(bed, sr, list(words or []))
    return bed, {
        "file": Path(path).name,
        "fade_out": [fade[0], round(fade[1], 4)],
        **({"start_s": round(start / sr, 4)} if start else {}),
        "gain_db": round(g0, 2),
        "duck_db": duck,
        "duck_hold": hold,
        "ducked_pct": round(float(held.mean() * 100), 1),
    }


def music_carry(
    vbus: np.ndarray, beds: list[np.ndarray], fx: np.ndarray, music: list[int], sr: int, words: Words, C: dict
) -> tuple[list[np.ndarray], dict]:
    """The music beds lifted between the lines, just enough that the mix reaches the target with the voice at its own.

    Loudness is integrated over the whole film (BS.1770), so where speech is sparse the music between the lines counts
    as much as the lines. Left at its usual distance under the voice it pulls the film under the target, and raising the
    master instead would push the voice into the limiter. The lift follows the duck (``duck_env``: same hold, attack and
    release, down before a line starts), so the music under a line stays exactly where it was, and it stops where the
    music between the lines is as loud as the voice (its loudest moments ``CARRY_PEAK`` over it).
    In a film shorter than 20 s the closing fade is shortened (``CARRY_CLOSE``): it would take half the music away.
    Returns the beds and the record."""
    act = speech_activity(vbus, sr, words)
    hold = round(max(0.0, float(C["duck_hold"]) - 2 * SPEECH_PAD) / STEP_S) - 1
    gap = 1.0 + duck_env(act, 1.0, float(C["duck_attack"]), float(C["duck_release"]), hold)  # 0 under speech, 1 between
    step, target = step_of(sr), float(C["target_lufs"])
    gap_s = to_samples(gap, len(vbus), step)
    runtime = len(vbus) / sr
    old, new = close_start(runtime, words), runtime - max(0.5, CARRY_CLOSE * runtime)
    if new > old:  # both fades are the same curve to silence at the end: their ratio replaces one by the other
        t = np.maximum(runtime - (np.arange(len(vbus)) + 0.5) / sr, 1e-9)  # s to the end
        ratio = np.sin(np.minimum(t / (runtime - new), 1) * np.pi / 2) / np.sin(np.minimum(t / (runtime - old), 1) * np.pi / 2)
        ratio = np.asarray(ratio**2, np.float32)[:, None]
        beds = [b * ratio[: len(b)] if i in music else b for i, b in enumerate(beds)]
    between = np.sum([beds[i] for i in music], axis=0)[gap_s > 0.9]
    info: dict = {"lift_db": 0.0, "gap_share": round(float((gap > 0.9).mean()), 3)}
    level = integrated_loudness(between, sr)
    if level <= -70:
        return beds, info | {"skipped": "no music between the lines"}
    loud = momentary(between, sr)
    top = float(np.percentile(loud, 95)) if loud.size else level
    most = max(0.0, min(target - level, target + CARRY_PEAK - top))

    def lifted(lift: float) -> list[np.ndarray]:
        g = np.asarray(undb(lift * gap_s), np.float32)[:, None]
        return [b * g[: len(b)] if i in music else b for i, b in enumerate(beds)]

    def short(lift: float) -> float:
        return target - integrated_loudness(mix_bus(vbus, lifted(lift), fx), sr)

    lo, hi = 0.0, most
    if short(hi) < 0:
        while hi - lo > CARRY_MIN / 2:
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if short(mid) <= 0 else (mid, hi)
    if hi < CARRY_MIN:
        return beds, info
    return lifted(hi), info | {"lift_db": round(hi, 2), "most_db": round(most, 2), "gap_lufs": round(level + hi, 1)}


def dip_bed(bed: np.ndarray, sr: int, dip: dict) -> tuple[np.ndarray, dict]:
    """``bed`` dipped ``dip["db"]`` before the moment at ``dip["t"]`` (``soundscape.peak_dip``), with its measurement
    and the moment's other facts (``sid``, ``score``, ``reason``) for the report."""
    out, info = peak_dip(bed, sr, float(dip["t"]), float(dip["db"]))
    return out, {**{k: v for k, v in dip.items() if k not in ("t", "db")}, **info}


def _mix_python(voice: np.ndarray, beds: list[np.ndarray], fx: np.ndarray | None = None) -> np.ndarray:
    mid = voice.astype(np.float32) if fx is None else (voice + fx).astype(np.float32)
    stereo = np.repeat((mid * np.float32(CENTRE))[:, None], 2, 1)
    for bed in beds:
        stereo += bed[: len(stereo)]
    return stereo


def mix_bus(voice: np.ndarray, beds: list[np.ndarray], fx: np.ndarray | None = None) -> np.ndarray:
    """The stereo master bus ``(n, 2)``: the mono voice (and the mono SFX bus) centred at -3 dB per channel, plus any
    number of stereo beds ``(n, 2)`` as they are."""
    from ..native.audio import mix, pick  # noqa: PLC0415

    bed = beds[0][: len(voice)] if beds else None
    if bed is not None and bed.dtype != np.float32:
        return _mix_python(voice, beds, fx)

    def compiled() -> np.ndarray | None:
        stereo = mix(voice, fx, bed, CENTRE)
        if stereo is not None:
            for b in beds[1:]:
                stereo += b[: len(stereo)]
        return stereo

    return pick("mix", compiled, lambda: _mix_python(voice, beds, fx))


def sfx_bus(events: list[dict], n: int, sr: int, ref_m: float) -> tuple[np.ndarray, list[dict]]:
    """Each event measured alone (max momentary loudness) and placed ``under_db`` under ``ref_m``."""
    fx = np.zeros(n, np.float32)
    placed = []
    for e in events:
        y = _load_mono(Path(e["path"]), sr)
        mm = momentary(np.pad(y, (0, max(0, round(0.4 * sr) - len(y)))), sr)
        mx = float(mm.max()) if mm.size else -70.0
        under = float(e.get("under_db", SFX_UNDER))
        g = ref_m - under - mx
        i = round(float(e["t"]) * sr)
        k = min(len(y), n - i)
        if k > 0 and i >= 0:
            fx[i : i + k] += y[:k] * np.float32(undb(g))
        placed.append({**e, "M_max": round(mx, 1), "gain_db": round(g, 2), "placed_M_max": round(mx + g, 1)})
    return fx, placed


# ---- the chain --------------------------------------------------------------------------------------------------------


BedsFn = Callable[[np.ndarray, int, Words | None], tuple[list[np.ndarray], dict]]


def _static_eq(x: np.ndarray, sr: int, C: dict, S: dict, steps: list[str]) -> np.ndarray:
    if C["eq"]:
        x = _finite(eq(x, sr, C["eq"]), "eq", S)
        steps.append("eq " + ", ".join(f"{f:g} Hz Q{q:g} {g:+g} dB" for f, q, g in C["eq"]))
    return x


def _process_voice(
    x: np.ndarray, x_in: np.ndarray, sr: int, words: Words, C: dict, work: Path, rep: dict
) -> tuple[np.ndarray, float, dict]:
    """Voice-only processing and the pause-floor plan used to explain a missed gate."""
    target, tp = float(C["target_lufs"]), float(C["true_peak"])
    S, steps, warn = rep["stages"], rep["steps"], rep["warnings"]
    tone_ref = rep["in"].get("hf_ratio")
    where = speech_region(len(x), sr, words)
    if where is not None:
        S["sparse_speech"] = {"region_pct": round(float(where.mean()) * 100, 1)}
        steps.append("sparse speech: voice levels are read near the words")
    if C["deplosive"]:
        x, S["deplosive"] = deplosive(x, sr, where=where)
        x = _finite(x, "de-plosive", S)
        steps.append("de-plosive < 150 Hz")
    talk = words and [*words, *(C.get("loud") or [])]  # a loud moment without words is no room tone either
    floor = floor0 = pause_floor(x, sr, talk)
    S["floor_at_work"] = round(floor, 1)
    # gate-aware: how far the room tone must come down so that, after the gain to the target, it ends under the gate
    max_floor = float(C.get("max_pause_floor", -55.0))
    makeup = target - WORK_LUFS + (LEVEL_LOSS if C["compress"] else 0.0) - CENTRE_DB  # per channel, centred
    need = floor + makeup - max_floor + FLOOR_MARGIN if words else 0.0
    den = str(C["denoise"])
    if den == "auto":
        den = ("deepfilternet" if find_deep_filter() else "afftdn") if floor > DENOISE_ABOVE or need > 0 else "off"
    plan = {"floor_at_work": round(floor, 1), "needed_db": round(max(need, 0.0), 1), "gate_dbfs": max_floor}
    if den != "off":
        cap = float(np.clip(max(need, floor - (DENOISE_ABOVE - 8)), 4, DENOISE_MAX))
        x, desc = denoise(x, sr, floor, den, work, cap)
        x = _finite(x, "denoise", S)
        S["denoise"] = desc
        steps.append(desc)
        floor = pause_floor(x, sr, talk)
        plan["denoise_db"] = round(floor0 - floor, 1)
    else:
        S["denoise"] = f"skipped (room tone {floor:.1f} dBFS at the working level)"
        plan["denoise_db"] = 0.0
    plan["expander_max_db"] = EXPANDER_MAX if C["expander"] else 0.0
    S["floor_plan"] = plan
    if float(C.get("breaths_db") or 0.0) > 0:
        x, S["breaths"] = breaths(x, sr, words, floor, float(C["breaths_db"]))
        x = _finite(x, "breaths", S)
        b = S["breaths"]
        steps.append(
            f"breaths, clicks and bumps: skipped ({b['skipped']})"
            if "skipped" in b
            else f"breaths, clicks and bumps: {b['breaths']} / {b['clicks']} / {b['bumps']} lowered, "
            f"{b['removed_db']:g} dB in all, at most {b['cap_db']:g} dB each"
        )
    if C["expander"]:
        x, S["expander"] = expander(x, sr, words, floor, range_db=EXPANDER_MAX)
        x = _finite(x, "expander", S)
        steps.append(f"expander 2:1 under {S['expander']['threshold_dbfs']} dBFS, at most -8 dB")
    x = _static_eq(x, sr, C, S, steps)
    if C.get("warmth"):
        x, w = warmth(
            x,
            sr,
            float(C["warmth_shelf_db"]),
            bool(C["warmth_mud_cut"]),
            ref=x_in,
            guard=bool(C["warmth_guard"]),
            max_boom=float(C.get("max_boom", BOOM_MAX)),
            words=words,
        )
        x = _finite(x, "warmth", S)
        sat, par = float(C["warmth_saturation"]), float(C["warmth_parallel"])
        if sat > 0:
            x = _finite(saturate(x, sr, sat), "saturation", S)
        x, w["parallel"] = parallel_compress(x, sr, par, where=where)
        x = _finite(x, "parallel compression", S)
        S["warmth"] = w | {"saturation": sat}
        steps.append(
            f"warmth: bell {w['bell_db']:+g} dB at {w['bell_hz']:g} Hz (f0 {w['f0_hz']} Hz), mud {w['mud_db']:+g} dB"
            + (f", saturation {sat:g}" if sat > 0 else "")
            + (f", parallel {par:g}" if par > 0 else "")
        )
    if C["deesser"]:
        x, S["deesser"] = deesser(x, sr, where=where)
        x = _finite(x, "de-esser", S)
        steps.append(f"de-esser {S['deesser']['band'][0]}-{S['deesser']['band'][1]} Hz")
    air_db = float(C.get("air_db", 0.0))
    if air_db > 0:
        x, S["air"] = air_shelf(x, sr, air_db)
        x = _finite(x, "air shelf", S)
        # Tone matching still corrects accidental brightness, but treats this explicit top-octave lift as intentional.
        air_ref, _ = air_shelf(x_in, sr, air_db)
        tone_ref = speech_hf_ratio(air_ref, sr, words)
        steps.append(f"air shelf {air_db:+g} dB at {AIR_HZ / 1000:g} kHz")
    level_lra = float(C.get("level_lra", 0.0))
    if level_lra > 0:
        x, S["speech_leveller"] = speech_leveller(x, sr, words, level_lra)
        x = _finite(x, "speech leveller", S)
        if reason := S["speech_leveller"].get("skipped"):
            message = f"speech leveller skipped: {reason}"
            steps.append(message)
            warn.append(message)
            log("audio: WARNING: " + message)
        else:
            steps.append(
                f"speech leveller to {level_lra:g} LU LRA, {S['speech_leveller']['gain_min_db']:+g} to "
                f"{S['speech_leveller']['gain_max_db']:+g} dB"
            )
    if C["compress"]:
        x, S["leveler"] = leveler(x, sr, WORK_LUFS)
        x = _finite(x, "leveler", S)
        steps.append(f"compressor RMS 2:1 at {WORK_LUFS:.0f} dBFS")
    if C.get("tone_match", True):
        x, S["tone_match"] = tone_match(x, sr, tone_ref, words=words)
        x = _finite(x, "tone match", S)
        if S["tone_match"]["shelf_db"]:
            steps.append(f"tone match: high shelf {S['tone_match']['shelf_db']:+.1f} dB at {HF_CUT * 0.8 / 1000:g} kHz")
    over = min(PEAK_OVER, tp - 0.6 - target + CENTRE_DB)  # centred: under the ceiling
    x, S["peak_catcher"] = peak_catcher(x, sr, over)
    x = _finite(x, "peak catcher", S)
    steps.append(f"peak catcher at {S['peak_catcher']['ceiling_dbfs']} dBFS")

    # A shelf can raise peaks after loudness makeup. Catch them again after every cut, then
    # check the resulting boom share. Allow one retry if catching transients raised it too far.
    max_boom = float(C.get("max_boom", BOOM_MAX))
    x, match = boom_match(x, sr, x_in, max_boom, words)
    boom = S["boom_match"] = match | {"rounds": []}
    while match["shelf_db"]:
        x = _finite(x, "boom match", S)
        # Keep the same ceiling but solve more closely. The usual 0.3 dB tolerance can leave
        # a measurable peak increase after makeup on transient-heavy takes.
        x, catcher = peak_catcher(x, sr, over, tolerance=0.05)
        x = _finite(x, "peak catcher", S)
        after = tone_ratios(x, sr, words)["sub150_ratio"]
        boom["rounds"].append(match | {"peak_catcher": catcher, "post_peak_sub150_ratio": after})
        boom["shelf_db"] = round(sum(r["shelf_db"] for r in boom["rounds"]), 2)
        boom["after_sub150_ratio"] = after
        steps.append(f"boom match: low shelf {match['shelf_db']:+.2f} dB at {BOOM_CUT:g} Hz, peaks caught again")
        if after is None or after <= match["limit_db"]:
            break
        if len(boom["rounds"]) == 2:
            boom["round_limit_reached"] = True
            message = f"boom match: still over the limit after two rounds ({after:g} dB, limit {match['limit_db']:g} dB)"
            warn.append(message)
            steps.append(f"WARNING: {message}")
            log("audio: WARNING: " + message)
            break
        x, match = boom_match(x, sr, x_in, max_boom, words)

    if match.get("unreachable"):
        boom["unreachable"] = True
        message = (
            f"boom match: target unreachable with a {BOOM_MATCH_MAX:g} dB cut "
            f"({match['before_sub150_ratio']:g} dB, limit {match['limit_db']:g} dB), shelf skipped"
        )
        warn.append(message)
        steps.append(f"WARNING: {message}")
        log("audio: WARNING: " + message)

    if C.get("tone_match", True):  # last: every step above moves the balance of treble and bass
        limit = float(C.get("max_harshness", BRIGHT_MAX))
        room = TONE_MAX + S["tone_match"]["shelf_db"]  # one budget for both shelves
        source = tone_ratios(x_in, sr, words).get("hf_ratio")  # QA compares with the recording before the AIR shelf.
        y, bright = bright_match(x, sr, source, over, limit, room, words=words)
        S["bright_match"] = bright
        if bright["shelf_db"]:
            y = _finite(y, "brightness match", S)
            y, match = boom_match(y, sr, x_in, max_boom, words)  # less treble is a larger share of bass
            if match["shelf_db"]:
                y, catcher = peak_catcher(_finite(y, "boom match", S), sr, over, tolerance=0.05)
                y = _finite(y, "peak catcher", S)
                after = tone_ratios(y, sr, words)
                if after["hf_ratio"] is None or after["hf_ratio"] >= bright["before_hf_ratio"]:
                    bright.update(shelf_db=0.0, after_hf_ratio=bright["before_hf_ratio"])
                    bright.pop("peak_catcher")
                else:
                    bass = after["sub150_ratio"]
                    boom["rounds"].append(match | {"peak_catcher": catcher, "post_peak_sub150_ratio": bass})
                    boom["shelf_db"] = round(sum(r["shelf_db"] for r in boom["rounds"]), 2)
                    boom["after_sub150_ratio"], bright["after_hf_ratio"] = bass, after["hf_ratio"]
            if bright["shelf_db"]:
                x = y
                steps.append(
                    f"brightness match: high shelf {bright['shelf_db']:+.2f} dB at {HF_CUT * 0.8 / 1000:g} kHz, peaks caught again"
                )
                if match["shelf_db"]:
                    steps.append(f"boom match: low shelf {match['shelf_db']:+.2f} dB at {BOOM_CUT:g} Hz, peaks caught again")
        after = bright["after_hf_ratio"]
        if source is not None and after is not None and round(after - source, 2) > limit:
            bright["limit_reached"] = True
            message = f"brightness match: still {after - source:.2f} dB brighter than the recording (limit {limit:g} dB)"
            warn.append(message)
            steps.append(f"WARNING: {message}")
            log("audio: WARNING: " + message)

    return x, floor0, plan


def finish(voice: Path, words: Words, cfg: dict, work: Path, beds_fn: BedsFn | None = None, *, no_speech: bool = False) -> dict:
    """Run the voice finish chain on ``voice`` (mono or mixed down) and write ``work/mix.wav``.

    Only ``no_speech`` confirms an edit without words. Otherwise empty ``words`` use level-based ducking.
    ``cfg`` holds ``[audio]``
    keys (``DEFAULTS`` fill the rest) plus ``sfx``: ``[{path, t, under_db}]``. ``beds_fn(voice_bus, sr, words)``
    returns more stereo beds for the master bus (the soundscape's music and ambience) and their report (``sound``);
    with beds on, the pause floor is the voice's own (``voice_floor_in_master``), not the bed's. Also writes
    ``voice_bus.wav`` and ``fx_bus.wav``. Returns every stage's measurements; gates are the caller's.
    """
    C = {**DEFAULTS, **cfg}
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    words = list(words or [])
    x, sr = wav.read(voice, always_2d=True)
    x = x.mean(1)
    S: dict = {}
    steps: list[str] = []
    warn: list[str] = []
    x = _finite(x, "input", S)
    x_in = x
    activity_words = words if words or no_speech else None
    rep: dict = {
        "chain": "voice",
        "in": measure(voice, activity_words, C.get("loud")),
        "stages": S,
        "steps": steps,
        "warnings": warn,
    }
    target, tp = float(C["target_lufs"]), float(C["true_peak"])

    # Float input over full scale (a hot OBS track keeps its overs in float): scaled to peak 1.0 before anything else.
    # A pre-scale, not a declip: the flat tops of real clipping are not rebuilt; the pre-gain below sets the level.
    pk = float(np.abs(x).max()) if len(x) else 0.0
    clipped = int(rep["in"].get("clipped") or 0)
    if pk > 1.0:
        x = (x / pk).astype(np.float32)
        S["input_prescale_db"] = round(-20 * np.log10(pk), 2)
        steps.append(f"pre-scale {S['input_prescale_db']:+.2f} dB (input peaks over full scale)")
    if clipped:
        warn.append(
            f"the input voice is clipped: {clipped} sample(s) at or over full scale (peak {20 * np.log10(max(pk, 1e-12)):+.1f}"
            " dBFS); the chain cannot rebuild clipped peaks. A raw microphone track (ingest.audio_track) is usually not"
            " clipped."
        )
        log("audio: WARNING: " + warn[-1])

    nothing = no_speech and pk <= float(undb(NOTHING_DBFS))  # silence or faint hiss is never raised to the target
    i0 = integrated_loudness(x, sr)
    g0 = WORK_LUFS - i0 if i0 > -70 and not nothing else 0.0
    x = _finite((x * undb(g0)).astype(np.float32), "pre-gain", S)
    S["pregain_db"] = round(g0, 2)
    steps.append(f"pre-gain {g0:+.2f} dB to {WORK_LUFS:.0f} LUFS")
    if float(C["highpass"]) > 0:
        x = _finite(highpass(x, sr, float(C["highpass"])), "high-pass", S)
        steps.append(f"high-pass {float(C['highpass']):g} Hz, 18 dB/oct")
    if no_speech:
        rep["no_speech"] = True
        S["denoise"] = "skipped (no speech in this edit)"
        steps.append("voice processing skipped (no speech in this edit)")
        x = _static_eq(x, sr, C, S, steps)
    else:
        x, floor0, plan = _process_voice(x, x_in, sr, words, C, work, rep)

    gv = 0.0 if nothing else target - integrated_loudness(x, sr)
    music_only = no_speech and bool(C["music"] or C.get("bed_music"))
    sparse = bool(S.get("sparse_speech"))
    if sparse:  # a word or two in a long film can be too short to reach the target without the limiter
        top = tp - 0.6 + CENTRE_DB  # the peak room every voice is given (``_process_voice``)
        gv = min(gv, top - float(db(peak_blocks(x, sr, processing=True).max())))
    if music_only and not nothing:  # the music carries the film: faint noise on the footage is not brought up like a voice
        gv = min(gv, NO_SPEECH_RAISE - g0) if i0 > -70 else 0.0
    vbus = _finite((x * undb(gv)).astype(np.float32), "voice bus", S)
    wav.write(work / "voice_bus.wav", vbus, sr)
    vm = momentary(vbus, sr)
    vm95 = float(np.percentile(vm[vm > -70], 95)) if (vm > -70).any() else target
    if music_only:
        vm95 = max(vm95, target)  # sounds are placed against the finished film's level
    S["voice_bus"] = {"gain_db": round(gv, 2), "M_p95": round(vm95, 1)}
    # The master runs on past the edit (the held last picture under the end card, ``tail_s``): with a bed, the master
    # bus covers it too, so the music carries under the end card and closes there (``close_out``); without one the
    # mix stays the edit's length and the render fills the hold with room air.
    tail_n = round(max(0.0, float(C.get("tail_s") or 0.0)) * sr) if (C["music"] or beds_fn is not None) else 0
    if tail_n:
        vbus = np.concatenate([vbus, np.zeros(tail_n, np.float32)])
        S["tail"] = {"s": round(tail_n / sr, 4)}
        steps.append(f"master runs {tail_n / sr:.2f} s past the edit (the held tail): the beds carry under it")
    beds = []
    music: list[int] = []  # which beds are music (the others are room ambience)
    if C["music"]:
        act = speech_activity(vbus, sr, activity_words)
        music.append(len(beds))
        bed, S["music"] = music_bed(
            Path(C["music"]).expanduser(),
            vbus,
            sr,
            act,
            C,
            pad=SPEECH_PAD if words else 0.0,
            words=words,
            ref=target if no_speech else None,
        )
        if dip := C.get("peak_dip"):  # the dip before the top-salience moment (rushes#665)
            bed, S["music"]["dip"] = dip_bed(bed, sr, dip)
        beds.append(bed)
        steps.append(
            f"music bed {S['music']['file']} (stereo), ducked {S['music']['duck_db']:g} dB under speech, "
            f"held through pauses under {S['music']['duck_hold']:g} s"
        )
    if beds_fn is not None:
        extra, S["sound"] = beds_fn(vbus, sr, activity_words)
        if "music" in S["sound"]:  # the music bed comes first (``soundrun.plan_beds``)
            music.append(len(beds))
        beds += [b for b in extra if b is not None]
        for b in extra:
            if b is not None:
                steps.append(f"soundscape bed ({b.shape[1]} ch)")
    fx, S["fx"] = sfx_bus(list(C["sfx"] or []), len(vbus), sr, vm95)
    wav.write(work / "fx_bus.wav", fx, sr)
    mix = mix_bus(vbus, beds, fx)
    steps.append("stereo master bus, voice centred")
    if S["fx"]:
        steps.append(f"sfx bus: {len(S['fx'])} event(s)")

    hi = None
    if (
        beds and not music_only
    ):  # the master gets at most BED_HEADROOM dB more than the voice alone needs: the limiter never chases the
        # gap blocks the beds lift over the loudness gate's relative threshold
        hi = solve_gain(mix_bus(vbus, [], fx), sr, target, tp) + BED_HEADROOM
    if sparse and not no_speech:  # the voice bus is as loud as its peaks allow already: never chase the target into the limiter
        hi = BED_HEADROOM if hi is None else min(hi, BED_HEADROOM)

    if nothing and not music:  # no voice and no music: there is no loudness to reach
        hi, rep["nothing_to_level"] = 0.0, True

    def master(mix: np.ndarray, hi: float | None) -> tuple[float, np.ndarray, np.ndarray, float]:
        gm = solve_gain(mix, sr, target, tp, hi=hi)
        pre = mix * np.float32(undb(gm))
        y, gr = master_limit(_finite(pre, "master gain", S), sr, tp)
        y = _finite(y, "master limiter", S)
        return gm, y, gr, limiter_share(pre, y, sr)

    max_off, max_share = float(C.get("loudness_tolerance", 1.0)), float(C.get("max_limiter_share", 0.05))

    def misses(y: np.ndarray, share: float) -> bool:  # rounded as the gate reads it
        return round(abs(integrated_loudness(y, sr) - target), 1) > max_off or share >= max_share

    gm, y, gr, share = master(mix, hi)
    # Only a mix that would miss a gate is touched: every recording that passes keeps the samples it had.
    if words and music and misses(y, share):
        beds, S["music_carry"] = music_carry(vbus, beds, fx, music, sr, words, C)
        if lift := S["music_carry"]["lift_db"]:
            mix = mix_bus(vbus, beds, fx)
            for cap in CARRY_HEADROOM:  # the voice bus is at the target: a dense voice gets less gain, not more limiter
                got = master(mix, cap)
                if cap == CARRY_HEADROOM[0] or not misses(got[1], got[3]):
                    hi, (gm, y, gr, share) = cap, got
                if not misses(got[1], got[3]):
                    break
            steps.append(f"sparse speech: music lifted {lift:.1f} dB between the lines, unchanged under them")
    if music and (
        gone := bedfit.silent_parts(np.sum([beds[i] for i in music], axis=0), sr, MUSIC_GONE_DB + max(0.0, float(C["duck_db"])))
    ):
        S["music_silent"] = gone  # heard in the finished mix, not read from the file's length (rushes#1080)
    capped = round(hi, 2) if hi is not None and gm >= hi - 1e-6 else None
    wav.write(work / "mix.wav", y, sr)
    S["master"] = {"gain_db": round(gm, 2), "limiter_share": round(share, 4), "limiter_max_db": round(float(gr.max()), 2)}
    if capped is not None:
        S["master"]["capped_at_db"] = capped
    steps.append(f"master gain {gm:+.2f} dB, true-peak limiter at {tp - 0.1:g} dBTP")
    rep["limiter_share"] = round(share, 4)
    rep["voice"] = measure(work / "voice_bus.wav", activity_words, C.get("loud"))
    rep["out"] = measure(work / "mix.wav", activity_words, C.get("loud"))
    rep["beds"] = len(beds)
    fo = rep["out"].get("floor_pause")
    if beds and rep["voice"].get("floor_pause") is not None:  # the beds fill the pauses by design: gate the voice
        fo = round(rep["voice"]["floor_pause"] + gm - CENTRE_DB, 1)
        rep["voice_floor_in_master"] = fo
    max_floor = float(C.get("max_pause_floor", -55.0))
    # Report what the gate would need and what the chain could give.
    if not no_speech and fo is not None and fo > max_floor:
        total = floor0 + gv + gm - CENTRE_DB - max_floor  # room tone at the working level, brought to the output level
        can = plan["denoise_db"] + plan["expander_max_db"]
        rep["pause_floor"] = (
            f"unreachable (needs {total:.1f} dB, chain max {can:.1f} dB: denoise took {plan['denoise_db']:.1f} of "
            f"{DENOISE_MAX:.0f} dB, expander at most {plan['expander_max_db']:.0f} dB in pauses): the room tone sits too "
            "close under the speech; record in a quieter room or closer to the mic, install deep-filter, or raise "
            "qa.max_pause_floor"
        )
    return rep
