"""Where the beats of a track are, one by one (rushes#222): a list of beat times, not a tempo and an offset.

A recording made by people drifts, and a tempo that is right to a tenth of a beat per minute is a whole beat out after a
few minutes, so nothing here lays a constant grid over a track that has beats to hear. ``track`` follows them:

1. The onset strength of the track (spectral flux, 10 ms steps).
2. The tempo: the licence file's ``bpm`` (or the tag table's) when there is one, taken as the truth about which pulse
   is the beat; else the strongest pulse, tested against the onsets: doubled when the points half way between its beats
   are struck too (an autocorrelation likes half the tempo of fast music), and half as fast again when its thirds are.
3. The local period through the track, window by window, never far from its neighbour's.
4. Dynamic programming (Ellis 2007) for the beat times that hit the onsets at that period.
5. Each beat moved to the attack it is next to, at 1 ms, unless that breaks the pulse of the beats around it.
   Where the music has stopped or not begun (a ringing last chord, a noisy intro) the pulse next to it runs on.
6. The bar: the licence file's ``beat0`` (the first downbeat) when a tracked beat is there, else the phase in four whose
   beats are struck hardest, the low end counting most.

``confidence`` says how much of that is there to hear. Under ``MIN_CONF`` the track has no reliable beat: speech, wind,
a pad. Plain numpy and scipy, deterministic, CPU only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d

FR = 100  # onset frames per second
RATE = 24000  # Hz: the onset analysis runs on this
WIN = 1024  # samples of it per spectrum
LOW_HZ = 160.0  # the kick and the bass: what marks a bar
PER_BAR = 4
TEMPO = (60.0, 200.0)  # bpm looked for without a licence file
TEMPO_CENTRE = 120.0  # a mild preference, an octave wide
DOUBLE_AT = 0.5  # strength half way between the beats against on them, above which a tempo up to DOUBLE_BPM is doubled
DOUBLE_BPM = 90.0
DOUBLE_FAST_AT = 0.75  # and one above it (its double is a rare tempo, its eighth notes are not)
THIRDS_AT = 0.6  # both thirds of the step this strong and its middle weak: two steps found are three beats
LOCAL_S = 8.0  # s: the window the local period is read in
LOCAL_HOP_S = 2.0
LOCAL_STEP = 0.03  # the local period moves at most this share from one window to the next
LOCAL_RANGE = 0.12  # and stays this close to the track's own tempo
TIGHT = 300.0  # how much an uneven step costs against the onsets it could hit
SNAP_S = 0.035  # s: an attack this near is the beat's own
EVEN_S = 0.012  # s: and is believed when it sits this close to the pulse around it
MIN_CONF = 0.5
MIN_BEATS = 8


@dataclass
class Beats:
    """``times``: every beat of the track (s). ``down``: which of them start a bar."""

    times: np.ndarray
    down: np.ndarray
    confidence: float
    source: str  # licence file (its tempo, the track's own beats) / tracker
    facts: dict = field(default_factory=dict)
    heard: tuple[float, float] = (0.0, float("inf"))  # the first and last beat something is struck on

    @property
    def period(self) -> float:
        return float(np.median(np.diff(self.times)))

    @property
    def bpm(self) -> float:
        steps = max(1, len(self.times) - 1)
        return round(60.0 * steps / float(self.times[-1] - self.times[0]), 2)

    @property
    def reliable(self) -> bool:
        return self.confidence >= MIN_CONF

    def drift(self) -> dict:
        """How far the beats leave the constant grid that fits them best: ``worst_ms``, and the tempo's own range over
        16-beat stretches (``bpm_range``)."""
        i = np.arange(len(self.times))
        off = self.times - np.polyval(np.polyfit(i, self.times, 1), i)
        k = min(16, len(self.times) - 1)
        local = 60.0 * k / (self.times[k:] - self.times[:-k])
        return {
            "worst_ms": round(float(np.abs(off).max()) * 1000, 1),
            "bpm_range": [round(float(local.min()), 2), round(float(local.max()), 2)],
        }


def _mono(y: np.ndarray, sr: int) -> np.ndarray:
    x = y.mean(1) if y.ndim > 1 else y
    if sr != RATE:
        g = np.gcd(int(sr), RATE)
        x = signal.resample_poly(np.asarray(x, np.float32), RATE // g, int(sr) // g)
    return np.asarray(x, np.float32)


def onset_strength(x: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """``(all bands, low end, how much sound there is on average)``: onset strength per 10 ms of ``x`` (mono at ``RATE``),
    frame ``k`` at ``k / FR`` s, and the scale to judge it by.
    Read in blocks, so a long mix costs no more memory than a short one."""
    hop = RATE // FR
    n = len(x) // hop + 1
    pad = np.concatenate([np.zeros(WIN // 2, np.float32), x, np.zeros(WIN, np.float32)])
    win = np.hanning(WIN).astype(np.float32)
    low = int(np.ceil(LOW_HZ * WIN / RATE)) + 1
    full, bass = np.zeros(n), np.zeros(n)
    prev, size = None, 0.0
    for a in range(0, n, 2048):
        k = np.arange(a, min(n, a + 2048))
        frames = np.lib.stride_tricks.sliding_window_view(pad, WIN)[k * hop] * win
        mag = np.log1p(100 * np.abs(np.fft.rfft(frames, axis=1)) / (WIN / 8)).astype(np.float32)
        rise = np.maximum(0.0, np.diff(np.vstack([prev if prev is not None else mag[:1], mag]), axis=0))
        full[k], bass[k] = rise.sum(1), rise[:, :low].sum(1)
        prev, size = mag[-1:], size + float(mag.sum())
    out = []
    for f in (full, bass):
        f = np.maximum(0.0, f - np.convolve(f, np.ones(41) / 41, mode="same"))
        out.append(f)
    return out[0], out[1], size / n


def _autocorr(f: np.ndarray, lags: int) -> np.ndarray:
    """Normalised autocorrelation of ``f`` (mean removed) at lags ``0..lags``."""
    f = f - f.mean()
    n = 1 << int(np.ceil(np.log2(2 * len(f) + 1)))
    spec = np.fft.rfft(f, n)
    ac = np.fft.irfft(spec * np.conj(spec), n)[: lags + 1]
    ac = ac / np.maximum(1, len(f) - np.arange(lags + 1)) * len(f)
    return ac / ac[0] if ac[0] > 0 else np.zeros(lags + 1)


def _windows(flux: np.ndarray, lags: int) -> tuple[np.ndarray, np.ndarray]:
    """``(centre frame, autocorrelation)`` per window of the track."""
    w, h = int(LOCAL_S * FR), int(LOCAL_HOP_S * FR)
    starts = list(range(0, max(1, len(flux) - w + 1), h))
    acs = np.array([_autocorr(flux[a : a + w], lags) for a in starts])
    return np.array(starts) + min(w, len(flux)) / 2, acs


def _peak(ac: np.ndarray, lo: float, hi: float) -> tuple[float, float]:
    """``(lag, height)`` of the highest point of ``ac`` between two lags, to a fraction of a frame."""
    a, b = max(1, int(np.floor(lo))), min(len(ac) - 2, int(np.ceil(hi)))
    j = a + int(np.argmax(ac[a : b + 1]))
    p, q, r = ac[j - 1], ac[j], ac[j + 1]
    bend = p - 2 * q + r
    d = float(np.clip(0.5 * (p - r) / bend, -0.5, 0.5)) if bend < 0 else 0.0
    return float(np.clip(j + d, lo, hi)), float(q)


def _tempo(acs: np.ndarray) -> float:
    """The strongest pulse of the track, as a lag in frames, with a mild preference for ordinary tempos. The lag's
    double and its neighbours count too: a drifting or swung pulse spreads its peak."""
    ac = acs.mean(0)
    lags = np.arange(int(FR * 60 / TEMPO[1]), int(FR * 60 / TEMPO[0]) + 1)
    smooth = np.convolve(ac, [0.25, 0.5, 0.25], mode="same")
    prior = np.exp(-0.5 * (np.log2(60 * FR / lags / TEMPO_CENTRE)) ** 2)
    k = int(np.argmax((smooth[lags] + 0.5 * smooth[np.minimum(2 * lags, len(ac) - 1)]) * prior))
    return _peak(ac, lags[k] - 1.5, lags[k] + 1.5)[0]


def _local_period(centres: np.ndarray, acs: np.ndarray, period: float, frames: int) -> tuple[np.ndarray, np.ndarray]:
    """``(period per frame, pulse clarity per window)``: followed outwards from the window that states it best."""
    lo, hi = period * (1 - LOCAL_RANGE), period * (1 + LOCAL_RANGE)
    own = [_peak(a, lo, hi) for a in acs]
    best = int(np.argmax([h for _, h in own]))
    out = np.full(len(acs), period)
    clear = np.zeros(len(acs))
    out[best], clear[best] = own[best]
    for order in (range(best + 1, len(acs)), range(best - 1, -1, -1)):
        last = out[best]
        for i in order:
            p, h = _peak(acs[i], max(lo, last * (1 - LOCAL_STEP)), min(hi, last * (1 + LOCAL_STEP)))
            if h > 0.1:
                last = p
            out[i], clear[i] = last, h
    return np.interp(np.arange(frames), centres, out), clear


def _follow(flux: np.ndarray, period: np.ndarray) -> np.ndarray:
    """Beat frames by dynamic programming: the chain of frames about one local period apart that hits the most onset."""
    n = len(flux)
    s = flux / (np.sqrt(np.mean(flux**2)) + 1e-9)
    s = np.convolve(np.minimum(s, 4.0), [0.25, 0.5, 0.25], mode="same")  # one crash is no reason to leave the pulse
    score, back = s.copy(), np.full(n, -1)
    for i in range(n):
        p = period[i]
        a, b = i - int(round(1.5 * p)), i - max(1, int(round(0.67 * p)))
        if b < 0:
            continue
        j = np.arange(max(0, a), b + 1)
        v = score[j] - TIGHT * np.log((i - j) / p) ** 2
        k = int(np.argmax(v))
        if v[k] > 0:
            score[i], back[i] = s[i] + v[k], j[k]
    end = n - 1 - int(np.argmax(score[::-1][: max(1, int(period[-1]))])) if n else 0
    out = [end]
    while back[out[-1]] >= 0:
        out.append(int(back[out[-1]]))
    return np.array(out[::-1])


def attacks(x: np.ndarray, times: np.ndarray, reach: float = SNAP_S) -> tuple[np.ndarray, np.ndarray]:
    """``(time, strength)`` of the sharpest attack within ``reach`` of each of ``times``, at 1 ms: where the level of the
    next 6 ms rises most over the 12 ms before. Strength 0: nothing starts there."""
    hop = RATE // 1000
    n = len(x) // hop
    power = np.mean(x[: n * hop].reshape(n, hop).astype(np.float64) ** 2, 1) + 1e-9
    c = np.concatenate([[0.0], np.cumsum(power)])

    def level(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        a, b = np.clip(a, 0, n), np.clip(b, 0, n)
        return (c[b] - c[a]) / np.maximum(1, b - a) + 1e-9

    i = np.arange(n)
    rise = np.log10(level(i, i + 6) / level(i - 12, i))
    w = int(reach * 1000)
    at, how = np.array(times, float), np.zeros(len(times))
    for k, t in enumerate(times):
        a, b = max(0, round(t * 1000) - w), min(n, round(t * 1000) + w + 1)
        if b > a:
            j = a + int(np.argmax(rise[a:b]))
            at[k], how[k] = j / 1000, max(0.0, float(rise[j]))
    return at, how


def _settle(x: np.ndarray, times: np.ndarray) -> np.ndarray:
    """Each beat on its own attack where that keeps the pulse, else on the pulse of its neighbours."""
    at, how = attacks(x, times)
    good = how > 0.15  # 1.5 dB
    out = times.copy()
    idx = np.arange(len(times))
    for i in idx:
        near = np.abs(idx - i) <= 6
        use = near & good
        if use.sum() < 4:
            continue
        j, t = idx[use] - i, at[use]
        fit = np.polyfit(j, t, 1)
        for _ in range(3):  # off-beat attacks and ghost notes do not bend the line
            r = np.abs(t - np.polyval(fit, j))
            keep = r <= max(0.004, 1.5 * float(np.median(r)))
            if keep.sum() < 4:
                break
            fit = np.polyfit(j[keep], t[keep], 1)
        pulse = float(fit[1])
        out[i] = at[i] if good[i] and abs(at[i] - pulse) <= EVEN_S else pulse
    return out


def _at(flux: np.ndarray, times: np.ndarray) -> np.ndarray:
    """The onset strength within 30 ms of each time."""
    near = maximum_filter1d(flux, 7)
    return near[np.clip(np.round(times * FR).astype(int), 0, len(flux) - 1)]


def _run_on(flux: np.ndarray, times: np.ndarray, end: float) -> tuple[np.ndarray, tuple[float, float]]:
    """``times`` with the stretches before the first and after the last beats that are struck laid out at the pulse next
    to them (the tracker only guesses there), up to ``end``; and the first and last struck beat."""
    hit = _at(flux, times) >= 0.25 * float(np.median(_at(flux, times)))
    full = np.convolve(hit, np.ones(8), mode="valid") >= 6  # eight beats in a row with six struck
    if not full.any() or len(times) < 24:
        inside = times[(times >= 0) & (times < end)]
        return inside, (float(inside[0]), float(inside[-1])) if len(inside) else (0.0, 0.0)
    a, b = int(np.argmax(full)), len(full) - 1 - int(np.argmax(full[::-1])) + 7
    while not hit[a]:
        a += 1
    while not hit[b]:
        b -= 1
    mid = times[a : b + 1]
    k = min(16, len(mid) - 1)
    before, after = (mid[k] - mid[0]) / k, (mid[-1] - mid[-1 - k]) / k
    head = mid[0] - before * np.arange(int(mid[0] / before + 0.02), 0, -1)
    tail = mid[-1] + after * np.arange(1, max(0, int((end - mid[-1]) / after)) + 1)
    out = np.concatenate([np.maximum(head, 0.0), mid, tail])
    return out[out < end], (float(mid[0]), float(mid[-1]))


def track(y: np.ndarray, sr: int, bpm: float | None = None, beat0: float | None = None) -> Beats | None:
    """The beats of ``y``; None when it is too short or silent. ``bpm`` / ``beat0``: the licence file's tempo and first
    downbeat, when it has them. A caller asks ``reliable`` before it uses the list."""
    x = _mono(y, sr)
    if len(x) < 4 * RATE or not np.any(np.abs(x) > 1e-5):
        return None
    flux, bass, size = onset_strength(x)
    if flux.max() <= 0:
        return None
    centres, acs = _windows(flux, int(FR * 60 / TEMPO[0]) * 2 + 4)
    doubled = False
    period = FR * 60.0 / bpm if bpm else _tempo(acs)

    def beats(period: float) -> tuple[np.ndarray, np.ndarray]:
        local, clear = _local_period(centres, acs, period, len(flux))
        return _follow(flux, local) / FR, clear

    times, clear = beats(period)
    if len(times) < MIN_BEATS:
        return None
    if not bpm:

        def between(share: float) -> float:
            """How hard the points this share into each step are struck, against the beats themselves."""
            at = times[:-1] + share * np.diff(times)
            return float(np.mean(_at(flux, at)) / (np.mean(_at(flux, times)) + 1e-9))

        found = 60 * FR / period
        if found * 1.5 <= TEMPO[1] and min(between(1 / 3), between(2 / 3)) >= THIRDS_AT > 1.5 * between(0.5):
            period /= 1.5
            times, clear = beats(period)
        elif found * 2 <= TEMPO[1] and between(0.5) >= (DOUBLE_AT if found <= DOUBLE_BPM else DOUBLE_FAST_AT):
            period, doubled = period / 2, True
            times, clear = beats(period)
    times = _settle(x, times)
    times = times[np.concatenate([[True], np.diff(times) > 0.1])]
    times, heard = _run_on(flux, times, len(x) / RATE)
    if len(times) < MIN_BEATS:
        return None

    # how much of it there is to hear: a pulse in every stretch, onsets on the beats and fewer between them, even steps
    steps = np.diff(times)
    even = float(np.mean(np.abs(steps / signal.medfilt(steps, 5 if len(steps) >= 5 else 1) - 1) <= 0.06))
    grid = np.linspace(0, 1, 9)[:-1]
    level = [float(np.mean(_at(flux, times[:-1] + g * steps))) for g in grid]
    stands = (level[0] - float(np.median(level[1:]))) / (level[0] + 1e-9)
    pulse = float(np.median(clear))
    rise = level[0] / (size + 1e-9)  # drums, plucks and keys: 0.18 and up; a pad, a drone, room air: under 0.04
    confidence = float(np.clip(min((pulse - 0.05) / 0.25, stands / 0.4, (even - 0.6) / 0.3, (rise - 0.03) / 0.1), 0, 1))

    # the bar
    phase, how = _phase(_at(flux, times), _at(bass, times))
    facts = {"pulse": round(pulse, 3), "stands_out": round(stands, 3), "even": round(even, 3), "rise": round(rise, 3)}
    facts |= {"bar_confidence": how}
    if beat0 is not None and bpm:
        k = int(np.argmin(np.abs(times - beat0)))
        ahead = (times[k] - beat0) / float(np.median(steps))
        if beat0 < times[0]:  # the first downbeat came before the first beat that was found
            phase, facts["bar_from"] = int(np.round((beat0 - times[0]) / float(np.median(steps)))) % PER_BAR, "licence file"
        elif abs(ahead) <= 0.25:
            phase, facts["bar_from"] = k % PER_BAR, "licence file"
        else:
            facts["beat0_off_ms"] = round(-ahead * float(np.median(steps)) * 1000)
    facts |= {"doubled": doubled}
    down = np.arange(len(times)) % PER_BAR == phase
    return Beats(times, down, round(confidence, 3), "licence file" if bpm else "tracker", facts, heard)


def _phase(full: np.ndarray, bass: np.ndarray) -> tuple[int, float]:
    """``(the beat in four that starts the bar, confidence)``."""
    s = full / (full.mean() + 1e-9) + 2 * bass / (bass.mean() + 1e-9)
    sums = np.array([float(s[i::PER_BAR].mean()) if len(s[i::PER_BAR]) else 0.0 for i in range(PER_BAR)])
    order = np.argsort(-sums, kind="stable")
    return int(order[0]), round(float((sums[order[0]] - sums[order[1]]) / (sums[order[0]] + 1e-9)), 3)


# ------------------------------------------------------------------------------------------------ where the music starts
ENERGY_S = 8.0  # s: a section is as loud as this much of it
ENERGY_NEAR_DB = 1.5  # dB: the first downbeat whose section is this near the loudest one
OPEN_DB = 3.0  # dB: and its first bar is no quieter than this under the section
QUIET_DB = 6.0  # dB under the track's loudest section: a quiet part


def energetic_start(y: np.ndarray, sr: int, beats: Beats, need_s: float) -> tuple[float, str]:
    """``(downbeat to start on, why)``: the first downbeat that opens a section about as loud as the track gets, with
    ``need_s`` seconds of track left after it when the track is long enough. When only quiet sections leave that much,
    the latest of them, so the loud part comes as soon as it can."""
    x = np.asarray(y, np.float32)
    x = x.mean(1) if x.ndim > 1 else x
    dur = min(len(x) / sr, beats.heard[1] + beats.period)  # not the ringing end
    downs = beats.times[beats.down] if beats.down.any() else beats.times[:1]
    c = np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])

    def loud(t: float, span: float = ENERGY_S) -> float:
        a, b = round(t * sr), min(len(x), round((t + span) * sr))
        return 10 * np.log10((c[b] - c[a]) / max(1, b - a) + 1e-12) if b - a > min(1.0, span / 2) * sr else -120.0

    levels = np.array([loud(t) for t in downs])
    fits = downs + need_s <= dur
    if not fits.any():
        fits = downs == downs[0] if dur < need_s and levels[0] >= levels.max() - QUIET_DB else levels > -120.0
    top, best = float(levels.max()), float(levels[fits].max())
    if best < top - QUIET_DB:
        t = float(downs[fits][-1])
        return t, "the latest bar that leaves enough music: its loud part comes later"
    near = fits & (levels >= best - ENERGY_NEAR_DB)
    opens = near & (np.array([loud(t, PER_BAR * beats.period) for t in downs]) >= best - OPEN_DB)
    t = float(downs[opens if opens.any() else near][0])
    return t, "the start of the track" if t == downs[
        0
    ] else f"the first bar of a loud section ({levels.max() - levels[0]:.0f} dB over the opening)"


def on_lane(beats: Beats, cycle_s: float, start_s: float, length_s: float) -> tuple[np.ndarray, np.ndarray]:
    """``(times, starts a bar)`` of the beats heard when the track plays from ``start_s`` for ``length_s`` seconds, looping
    every ``cycle_s``; from the start of the edit. A loop that does not close on a beat gives one short or long step;
    a beat closer than half a step to the one before it is left out."""
    keep = beats.times < cycle_s - 1e-6
    t, d = beats.times[keep], beats.down[keep]
    loops = range(int(np.ceil((start_s + length_s) / cycle_s)) + 1)
    at = np.concatenate([t + k * cycle_s for k in loops]) - start_s
    down = np.concatenate([d for _ in loops])
    ok = (at >= -1e-6) & (at <= length_s)
    at, down = at[ok], down[ok]
    if len(at):
        gap = np.concatenate([[np.inf], np.diff(at)])
        ok = gap > 0.5 * beats.period
        at, down = at[ok], down[ok]
    return np.maximum(at, 0.0), down


def nearest(times: Sequence[float] | np.ndarray, t: float) -> float:
    """The time in ``times`` nearest to ``t``."""
    a = np.asarray(times, float)
    return float(a[int(np.argmin(np.abs(a - t)))])


# ------------------------------------------------------------------------------------------------ in the finished sound
HEAR_SR = 8000  # Hz: enough of the music to line it up to a fraction of a millisecond
HEAR_S = 10.0  # s: one measurement per this much of the video
HEAR_LAG_S = 0.25  # s: looked for this far either side
HEAR_PEAK = 10.0  # how far a match stands out: other music stays under 7, the track is over 17 with noise 6 dB over it

HEAR_AGREE_MS = 5.0


def heard_lags(track: np.ndarray, sr: int, cycle_s: float, start_s: float, sound: np.ndarray, sound_sr: int) -> list[dict]:
    """How late (ms; negative: early) the music of a finished ``sound`` runs against ``track`` playing from ``start_s``
    in loops of ``cycle_s``: ``{t, lag_ms, peak}`` per stretch of the video. A whitened cross-correlation of the two
    waveforms, so a voice on top, the bed's level and its compression do not matter. ``lag_ms`` is None where the track is
    not heard there."""

    def mono(y: np.ndarray, rate: int) -> np.ndarray:
        x = np.asarray(y.mean(1) if y.ndim > 1 else y, np.float32)
        g = np.gcd(int(rate), HEAR_SR)
        return signal.resample_poly(x, HEAR_SR // g, int(rate) // g) if rate != HEAR_SR else x

    got, one = mono(sound, sound_sr), mono(track, sr)
    at = np.arange(len(got)) / HEAR_SR + start_s
    ref = np.interp(at % cycle_s, np.arange(len(one)) / HEAR_SR, one)
    size = min(len(got), int(HEAR_S * HEAR_SR))
    if size < HEAR_SR:
        return []
    starts = sorted({*range(0, len(got) - size + 1, size), len(got) - size})
    n, reach, up = 1 << int(np.ceil(np.log2(2 * size))), int(HEAR_LAG_S * HEAR_SR), 8
    win = np.hanning(size)
    out = []
    for a in starts:
        x, y = np.fft.rfft(got[a : a + size] * win, n), np.fft.rfft(ref[a : a + size] * win, n)
        cross = x * np.conj(y)
        floor = 1e-3 * float(np.abs(cross).max()) + 1e-20
        cc = np.fft.irfft(cross / (np.abs(cross) + floor), n * up)
        near = np.concatenate([cc[-reach * up :], cc[: reach * up + 1]])
        k = int(np.argmax(near))
        peak = float(near[k] / (np.sqrt(np.mean(near**2)) + 1e-20))
        lag = (k - reach * up) / (HEAR_SR * up) * 1000
        out.append(
            {"t": round((a + size / 2) / HEAR_SR, 2), "lag_ms": round(lag, 2) if peak >= HEAR_PEAK else None}
            | {"peak": round(peak, 1)}
        )
    # a bed plays on without a gap, so its stretches agree; hits that only sound alike line up somewhere else each time
    if lags := [v["lag_ms"] for v in out if v["lag_ms"] is not None]:
        middle = float(np.median(lags))
        for v in out:
            if v["lag_ms"] is not None and abs(v["lag_ms"] - middle) > HEAR_AGREE_MS:
                v["lag_ms"] = None
    return out
