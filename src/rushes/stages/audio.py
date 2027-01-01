"""audio: cut the master audio to the EDL (equal-power crossfades over room tone at every join) and finish the voice to a loudness target.

``audio.chain = "voice"`` (the default in the base profile): the measured voice finish chain in ``rushes.audio.chain``
(numpy/scipy; DESIGN 10.5), gated on loudness, true peak, voice crest, master-limiter share, pause floor and clipping.

``audio.chain = "simple"``: high-pass -> denoise (DeepFilterNet when installed, else ffmpeg afftdn; only when the room tone needs it) ->
optional de-esser -> gentle 2:1 levelling (``level_voice``) -> optional ducked music bed -> peaks fitted under the ceiling
(``fit_peaks``) -> two-pass loudness normalisation, always one linear gain (ffmpeg-normalize when installed, else ffmpeg
loudnorm) -> measured and gated.

Invariants:
- Only a built-in target may back off for the limiter alone. Test: tests/test_audio_chain.py::test_limiter_fallback
- End the opening fade by the measured onset. Test: tests/test_edges.py::test_head_fade_stops_before_an_early_word
- The simple chain gives the whole edit one gain; its limiter takes at most ``LIMIT_MOST`` dB. Test: tests/test_simple_chain_level.py::test_the_voice_keeps_one_gain
- A loud passage kept for its sound never counts as room tone. Test: tests/test_simple_chain_level.py::test_a_loud_passage_cannot_supply_missing_room_tone
- Both stages judge the same words, even when the edit removes them all. Test: tests/test_audio_harshness.py::test_audio_and_qa_follow_the_same_words
- Levelling leaves the voice as bright as it was. Test: tests/test_simple_chain_level.py::test_levelling_leaves_the_voice_as_bright_as_it_was
- Stop the intro tail at the first prohibited sample. Test: tests/test_declared_reads.py::test_the_intro_tail_stops_at_a_prohibited_span
- Changing audio inside a dropped sentence must leave the splice unchanged. Test: tests/test_declared_reads.py::test_a_planted_signal_in_a_dropped_sentence_reaches_no_audio_output
"""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import numpy as np

from .. import join_style as J
from .. import made_facts, privacy
from ..artifacts import read_artifact, write_artifact
from ..audio import bedfit, soundrun
from ..audio import chain as voice_chain
from ..audio import soundscape as ss
from ..audio.chain import room_tone
from ..audio.dsp import TAIL_FADE_S
from ..audiolab import SILENT_FLOOR, dynamics_gates, measure, word_spans
from ..edges import click_spans
from ..failed_checks import check_summary, failed_checks
from ..gatehelp import explain, failure, plain_detail, track_hint
from ..pipeline import Ctx, StageFailed, stage
from ..profiles import BUILTIN
from ..storyboard import follow, pins
from ..timeline import from_dicts, heard_pieces, heard_words, intro_frame_range, loud_spans, output_fps, to_output
from ..util import cut_mark, filter_script_flag, find_deep_filter, log, put_in_place, run, stderr_of, which


def splice_graph(pieces: list[dict], fade_ms: int) -> str:
    """The filter graph that concatenates the kept pieces with a fade at every cut, never longer than a third of a piece."""
    f = fade_ms / 1000
    parts, labels = [], []
    for i, p in enumerate(pieces):
        d = p["src1"] - p["src0"]
        fd = min(f, d / 3)
        parts.append(
            f"[0:a]atrim=start={p['src0']:.4f}:end={p['src1']:.4f},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d={fd:.4f},afade=t=out:st={max(0.0, d - fd):.4f}:d={fd:.4f}[a{i}]"
        )
        labels.append(f"[a{i}]")
    return ";".join(parts) + ";" + "".join(labels) + f"concat=n={len(pieces)}:v=0:a=1[out]"


JOINS = ("crossfade", "roomtone", "fade")
LOUD_FADE_S = 0.4
BED_FILE = "music_bed.wav"  # the music as it plays under this video, when its file could not be used as it is
MORE_BEDS = 2  # generated beds made after one that falls silent


def _bounds(pieces: list[dict], sr: int) -> list[tuple[int, int]]:
    """Each piece's source samples: ``round(src * sr)`` at both ends, so the lengths sum exactly whatever the mode."""
    return [(round(p["src0"] * sr), round(p["src1"] * sr)) for p in pieces]


def _ramp(n: int, up: bool) -> np.ndarray:
    """Linear 0 -> 1 (or 1 -> 0) over ``n`` samples, as ffmpeg's afade."""
    r = (np.arange(n) + 0.5) / max(n, 1)
    return (r if up else 1 - r).astype(np.float32)


def cover_clicks(pause: np.ndarray, sr: int) -> None:
    """Crossfade isolated 5–40 ms transients into neighbouring quiet audio, in place."""
    for start, end, n in click_spans(pause, sr):
        a, b = start - n, end + n
        bed = np.resize(pause[a - n : a], b - a)
        g = np.ones_like(bed)
        g[:n], g[-n:] = _ramp(n, True), _ramp(n, False)
        region = pause[a:b]
        region += (bed - region) * g


def splice_pcm(
    x: np.ndarray,
    sr: int,
    pieces: list[dict],
    *,
    mode: str = "crossfade",
    crossfade_ms: float = 10.0,
    fade_ms: float = 30.0,
    words: list[tuple[float, float]] | None = None,
    first_onset: float | None = None,
    prohibited: list[tuple[float, float]] | None = None,
) -> np.ndarray:
    """The kept pieces of ``x`` (mono, source time) joined end to end; every piece keeps exactly its own sample count,
    so the picture's timing never moves.

    ``crossfade``: at each join between pieces that do not touch in the source, the outgoing piece runs on into its
    handle and the incoming one starts early in its own, overlapping ``crossfade_ms`` around the join with equal-power
    (quarter-sine) gains: the room tone of both sides is uncorrelated, so its power stays constant and the join never
    drops to silence. Handles clamp to the source and to a third of each piece. Pieces that touch are passed through.
    A join whose handle would read a ``prohibited`` source interval (seconds: scan-dropped sentences and redaction
    spans, ``rushes.privacy``) falls back to short in-piece fades, and no room-tone donor comes from one, so no output
    sample comes from it (INV-44).
    ``roomtone``: the v0.1 fades (``fade_ms``) with the take's own room tone (``chain.room_tone``) under each fade at the
    complementary power. ``fade``: the v0.1 fades to and from silence. The opening fade stops by the measured onset
    or the first timed word, whichever comes first. A piece kept for a loud moment (``loud``) may stop while its sound goes
    on: it fades out over ``LOUD_FADE_S`` where the edit then jumps or ends. The closing fade is limited to the available
    pause after the last timed word."""
    x = np.asarray(x, np.float32)
    x = x.mean(1) if x.ndim > 1 else x
    bd = [(max(0, min(a, len(x))), max(0, min(b, len(x)))) for a, b in _bounds(pieces, sr)]
    lens = [b - a for a, b in bd]
    want = [round(p["src1"] * sr) - round(p["src0"] * sr) for p in pieces]
    offs = np.concatenate([[0], np.cumsum(want)]).astype(int)
    if not pieces:
        return np.zeros(0, np.float32)
    pauses = []
    head_room = lens[0] if first_onset is None else max(0, round(first_onset * sr) - bd[0][0])
    tail_room = lens.copy()
    if words:
        for i, (a, b) in enumerate(bd):
            timed = [(t0, t1) for t0, t1 in words if t0 * sr < b and t1 * sr > a]
            if timed and i == 0 and first_onset is not None:
                # Only the opening has a measured speech onset; word times alone can run late and hide a real onset,
                # so later pieces are never click-repaired from them.
                onset = min(min(t0 for t0, _ in timed), first_onset)
                head_room = max(0, round(onset * sr) - a)
                pauses.append((i, 0, head_room))
            end = max((round(t1 * sr) for _, t1 in timed), default=a)
            tail_room[i] = max(0, b - end)
            if i + 1 < len(bd) and b < bd[i + 1][0]:
                start = max(end + round(0.08 * sr), b - round(0.35 * sr))
                if start - a < want[i]:
                    pauses.append((i, start - a, want[i]))
    calm = [min(round(LOUD_FADE_S * sr), n // 3) if p.get("loud") else 0 for p, n in zip(pieces, lens, strict=True)]
    from ..native.audio import pick, splice_samples  # noqa: PLC0415

    fades, crosses = [], []
    rt = None

    def render() -> np.ndarray:
        return pick(
            "splice",
            lambda: splice_samples(x, sr, bd, offs, pauses, fades, rt, crosses),
            lambda: _splice_python(x, sr, bd, offs, pauses, fades, rt, crosses),
        )

    if mode in ("fade", "roomtone"):
        rt = room_tone(x, sr, words, seconds=2.0, exclude=prohibited) if mode == "roomtone" else None
        for i, (L, o) in enumerate(zip(lens, offs[:-1], strict=True)):
            duration = min(round(fade_ms / 1000 * sr), L // 3)
            if duration <= 0:
                continue
            first = min(duration, head_room) if i == 0 else duration
            for up, fd in ((True, first), (False, min(max(duration, calm[i]), tail_room[i]))):
                s0 = o if up else o + L - fd
                inner = (up and i > 0) or (not up and i < len(pieces) - 1)
                fades.append((s0, fd, up, inner))
        return render()
    if mode != "crossfade":
        raise ValueError(f"unknown join mode {mode!r} (one of {', '.join(JOINS)})")
    h = round(crossfade_ms / 2000 * sr)
    banned = [(math.floor(a * sr), math.ceil(b * sr)) for a, b in prohibited or ()]
    for i in range(len(pieces) - 1):
        b0, a1 = bd[i][1], bd[i + 1][0]
        if a1 == b0:
            continue  # contiguous in the source: already continuous
        # where speech runs on to the cut there is no pause to stay in, and a hard cut inside a wave is heard as a click
        hj = min(h, tail_room[i] or h, lens[i] // 3, lens[i + 1] // 3, a1, len(x) - b0)
        j = int(offs[i + 1])
        if any(a < b0 + hj and b > b0 or a < a1 and b > a1 - hj for a, b in banned):
            hj = 0  # a handle would read a prohibited interval: fade inside the pieces instead
        if calm[i]:
            hj = 0
        if hj <= 0:  # no handle on one side (the source's edge): short in-piece fades rather than a butt splice
            fo, fi = min(max(2 * h, calm[i]), tail_room[i], lens[i] // 3), min(2 * h, lens[i + 1] // 3)
            if fo > 0:
                fades.append((j - fo, fo, False, False))
            if fi > 0:
                fades.append((j, fi, True, False))
            continue
        crosses.append((j, b0, a1, hj))
    y = render()
    head = min(2 * h, lens[0] // 3, head_room)
    if head > 0:
        y[:head] *= np.sin((np.arange(head) + 0.5) / head * np.pi / 2) ** 2
    tail = min(max(2 * h, calm[-1]), lens[-1] // 3, tail_room[-1])
    if tail > 0:
        y[len(y) - tail :] *= np.cos((np.arange(tail) + 0.5) / tail * np.pi / 2) ** 2
    return y


def _splice_python(
    x: np.ndarray,
    sr: int,
    bd: list[tuple[int, int]],
    offs: np.ndarray,
    pauses: list[tuple],
    fades: list[tuple],
    rt: np.ndarray | None,
    crosses: list[tuple],
) -> np.ndarray:
    """Assemble the full edit. Fades and crossfades touch disjoint thirds of their pieces."""
    y = np.zeros(int(offs[-1]), np.float32)
    for (a, b), o in zip(bd, offs[:-1], strict=True):
        y[o : o + b - a] = x[a:b]
    for i, start, end in pauses:
        cover_clicks(y[offs[i] + start : offs[i] + end], sr)
    rp = 0
    for s0, fd, up, inner in fades:
        g = _ramp(fd, up)
        y[s0 : s0 + fd] *= g
        if rt is not None and inner and len(rt):
            k = (rp + np.arange(fd)) % len(rt)
            y[s0 : s0 + fd] += rt[k] * np.sqrt(np.clip(1 - g * g, 0, 1))
            rp += fd
    for j, b0, a1, hj in crosses:
        th = (np.arange(2 * hj) + 0.5) / (2 * hj) * (np.pi / 2)
        y[j - hj : j + hj] = x[b0 - hj : b0 + hj] * np.cos(th) + x[a1 - hj : a1 + hj] * np.sin(th)
    return y


def splice(
    src: Path,
    pieces: list[dict],
    fade_ms: int,
    dst: Path,
    *,
    joins: str = "crossfade",
    crossfade_ms: float = 10.0,
    words: list[tuple[float, float]] | None = None,
    first_onset: float | None = None,
    prohibited: list[tuple[float, float]] | None = None,
) -> None:
    """Concatenate the kept pieces of src (``joins``: see ``splice_pcm``), each as long as it is heard (``split``,
    ``rushes.timeline``). Untimed fades use the v0.1 ffmpeg splice."""
    pieces = heard_pieces(pieces)
    tight_head = first_onset is not None and pieces and first_onset - pieces[0]["src0"] < fade_ms / 1000
    if joins == "fade" and not words and not tight_head:
        graph = splice_graph(pieces, fade_ms)
        gf = dst.with_suffix(".filter")
        gf.write_text(graph, encoding="utf-8")
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                src,
                filter_script_flag(),
                gf,
                "-map",
                "[out]",
                "-ar",
                "48000",
                "-ac",
                "1",
                "-c:a",
                "pcm_f32le",
                dst,
            ]
        )
        _insert_timeline_gaps(dst, pieces)
        return
    import soundfile as sf  # noqa: PLC0415

    x, sr = sf.read(str(src), dtype="float32", always_2d=True)
    x = x.mean(1)
    if sr != 48000:
        from scipy import signal  # noqa: PLC0415

        x, sr = signal.resample_poly(x, 48000, sr).astype(np.float32), 48000
    y = splice_pcm(
        x,
        sr,
        pieces,
        mode=joins,
        crossfade_ms=crossfade_ms,
        fade_ms=fade_ms,
        words=words,
        first_onset=first_onset,
        prohibited=prohibited,
    )
    gaps = [max(0, round((float(b["out0"]) - float(a["out1"])) * sr)) for a, b in zip(pieces, pieces[1:])]
    for i, n in reversed([(i, n) for i, n in enumerate(gaps) if n]):
        at = sum(round((float(p["src1"]) - float(p["src0"])) * sr) for p in pieces[: i + 1])
        y = np.concatenate((y[:at], np.zeros(n, np.float32), y[at:]))
    sf.write(str(dst), y, sr, subtype="FLOAT")


def _insert_timeline_gaps(path: Path, pieces: list[dict]) -> None:
    """Insert silence where EDL output pieces are separated."""
    import soundfile as sf  # noqa: PLC0415

    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    gaps = [max(0, round((float(b["out0"]) - float(a["out1"])) * sr)) for a, b in zip(pieces, pieces[1:])]
    for i, n in reversed([(i, n) for i, n in enumerate(gaps) if n]):
        at = sum(round((float(p["src1"]) - float(p["src0"])) * sr) for p in pieces[: i + 1])
        x = np.concatenate((x[:at], np.zeros((n, x.shape[1]), np.float32), x[at:]))
    sf.write(str(path), x, sr, subtype="FLOAT")


def _insert_intro_audio(
    path: Path,
    clip: Path,
    edl: dict,
    fps: float,
    transition_s: float = 0.3,
    presenter: Path | None = None,
    prohibited: list[tuple[float, float]] | None = None,
) -> None:
    """Fill the exact after-hook slot and let the presenter's natural post-word tail finish under the sting."""
    span = intro_frame_range(edl)
    if span is None:
        return
    intro = edl.get("intro") or {}
    from ..media import audio_streams, probe  # noqa: PLC0415
    from ..render.compose import join_audio  # noqa: PLC0415

    a, b = span
    n, total = b - a, round(float(edl["runtime"]) * fps)
    channels = int((audio_streams(probe(path)) or [{}])[0].get("channels") or 1)
    tmp = path.with_name(path.stem + "_intro.wav")
    join_audio([(path, a, 0), (clip, n, 0), (path, total - b, b)], fps, tmp, channels)
    if presenter is not None and presenter.exists() and transition_s > 0 and intro.get("at_take") is not None:
        import soundfile as sf  # noqa: PLC0415

        y, sr = sf.read(str(tmp), dtype="float32", always_2d=True)
        voice, vsr = sf.read(str(presenter), dtype="float32", always_2d=True)
        if vsr != sr:
            from scipy import signal  # noqa: PLC0415

            voice = signal.resample_poly(voice, sr, vsr, axis=0).astype(np.float32)
        start = round(float(intro["at_take"]) * sr)
        slot = round(a * sr / fps)
        count = min(round(float(transition_s) * sr), round(n * sr / fps) // 2, max(0, len(voice) - start), len(y) - slot)
        count = intro_tail_samples(start, count, sr, prohibited or [])  # the tail declares its read: voice[start:+count]
        if count > 0:
            tail = voice[start : start + count]
            if tail.shape[1] != y.shape[1]:
                tail = np.repeat(tail.mean(1, keepdims=True), y.shape[1], axis=1)
            theta = (np.arange(count, dtype=np.float32) + 0.5) / count * np.pi / 2
            y[slot : slot + count] = y[slot : slot + count] * np.sin(theta[:, None]) + tail * np.cos(theta[:, None])
            sf.write(str(tmp), np.clip(y, -1.0, 1.0), sr, subtype="FLOAT")
    put_in_place(tmp, path)


LIMIT_MOST = 3.0  # dB: the most the simple chain's limiter takes off a peak to reach the loudness target
PEAK_MARGIN = 0.2  # dB kept free under the true-peak ceiling by the limiter


def level_voice(path: Path, over: float, words: list[tuple[float, float]]) -> dict:
    """Level the voice in ``path`` in place with the voice chain's own steps: the 2:1 leveller at the working level, lone
    peaks caught ``over`` dB over the loudness, and the treble both lift put back. The threshold follows the take's
    loudness: a fixed one squashes a hot recording and lifts its hiss."""
    import soundfile as sf  # noqa: PLC0415

    x, sr = sf.read(str(path), dtype="float32")
    loud = voice_chain.integrated_loudness(x, sr)
    if loud <= -70:
        return {"skipped": "nothing to level (silence)"}
    bright = voice_chain.speech_hf_ratio(x, sr, words)
    x = (x * voice_chain.undb(voice_chain.WORK_LUFS - loud)).astype(np.float32)
    x, leveler = voice_chain.leveler(x, sr, voice_chain.WORK_LUFS)
    x, peaks = voice_chain.peak_catcher(x, sr, over)
    x, tone = voice_chain.tone_match(x, sr, bright, words=words)
    if tone["shelf_db"]:
        # Cutting treble can lower the overall level more than the peaks. Keep the same headroom.
        x, peaks["after_tone_match"] = voice_chain.peak_catcher(x, sr, over)
    sf.write(str(path), x, sr, subtype="FLOAT")
    return {"leveler": leveler, "peak_catcher": peaks, "tone_match": tone}


def fit_peaks(src: Path, dst: Path, target: float, tp: float, *, cap: bool) -> dict:
    """``src`` centred in stereo as ``dst``, its peaks limited just enough that one linear gain brings it to ``target``
    under the ``tp`` ceiling. Centred first: each channel then sits 3 dB lower and has that much more room.

    ``limited_db`` is the most the limiter takes off. Over ``LIMIT_MOST`` nothing is written and ``fits`` is False, unless
    ``cap``: then the gain stops there, and the mix ends under the target."""
    import soundfile as sf  # noqa: PLC0415

    x, sr = sf.read(str(src), dtype="float32", always_2d=True)
    x = voice_chain.mix_bus(x[:, 0], []) if x.shape[1] == 1 else x
    ceiling, loud = tp - PEAK_MARGIN, voice_chain.integrated_loudness(x, sr)
    peak = float(voice_chain.db(voice_chain.peak_blocks(x, sr).max())) if len(x) else -120.0
    fit = {"fits": True, "limited_db": 0.0}
    if loud > -70 and target - loud + peak > ceiling:
        most = ceiling + LIMIT_MOST - peak
        g = voice_chain.solve_gain(x, sr, target, ceiling, hi=most if cap else None)
        if not cap and g > most:
            return fit | {"fits": False, "limited_db": round(g + peak - ceiling, 1)}
        x, taken = voice_chain.master_limit(x * np.float32(voice_chain.undb(g)), sr, ceiling)
        fit["limited_db"] = round(float(taken.max()), 1)
    sf.write(str(dst), x, sr, subtype="FLOAT")
    return fit


def loudnorm_2pass(src: Path, dst: Path, I: float, TP: float, pre: str = "") -> dict:
    """ffmpeg loudnorm, measured then applied as one gain. Two things would switch it to its dynamic mode, which follows
    the sound: a gain that passes the ceiling (loudnorm can read a take 0.5 LU lower than the meter) and a loudness range
    over ``LRA``. The gain stops at the ceiling, and a wider range is kept."""
    chain = pre + "," if pre else ""
    e = stderr_of(
        ["ffmpeg", "-hide_banner", "-i", src, "-af", f"{chain}loudnorm=I={I}:TP={TP}:LRA=11:print_format=json", "-f", "null", "-"]
    )
    m = json.loads(e[e.rfind("{") : e.rfind("}") + 1])
    I = min(I, round(float(m["input_i"]) - float(m["input_tp"]) + TP - 0.1, 2))
    keep = f"{min(50.0, max(11.0, float(m['input_lra']))):g}"
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            src,
            "-af",
            f"{chain}loudnorm=I={I}:TP={TP}:LRA={keep}:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
            f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,aresample=48000",
            "-c:a",
            "pcm_f32le",
            dst,
        ]
    )
    return m


def _words_out(ctx: Ctx, pieces: list[dict], trimmed: set[int] | frozenset[int] = frozenset()) -> list[tuple[float, float]]:
    return _edit_times(soundrun.transcript(ctx.w("words.json")), {"pieces": pieces, "trimmed_words": trimmed})


def _spoken(source: list[dict], edl: dict) -> list[tuple[float, float]]:
    """The words of the recording (seconds) the joins keep whole: not the ones the cut took out, and a word the cut found
    to end sooner than written (``word_ends``) ends there."""
    gone = set(edl.get("trimmed_words") or [])
    ends = {(a, b): end for p in edl["pieces"] for a, b, end in p.get("word_ends") or []}
    times = [(float(w["t0"]), float(w["t1"])) for k, w in enumerate(source) if w.get("i", k) not in gone]
    return [(a, ends.get((a, b), b)) for a, b in times]


def _edit_times(source: list[dict] | None, edl: dict) -> list[tuple[float, float]]:
    kept = heard_words(source or [], edl["pieces"], set(edl.get("trimmed_words") or []))
    return word_spans([(a, b) for a, b, _ in kept], loud_spans(edl))


_MAX_LAG = 8192  # samples: the most latency a denoiser may add


def _align(ref: Path, out: Path) -> None:
    """Shift ``out`` back by its measured latency against ``ref`` and trim it to ``ref``'s length (in place)."""
    import numpy as np  # noqa: PLC0415
    import soundfile as sf  # noqa: PLC0415

    from ..audiolab import lag_samples  # noqa: PLC0415

    x, sr = sf.read(str(ref), dtype="float32")
    y, sr2 = sf.read(str(out), dtype="float32")
    if sr2 != sr or x.ndim != y.ndim:
        return
    lag = max(0, lag_samples(x, y, sr, max_lag=_MAX_LAG, both=False))
    y = y[lag : lag + len(x)]
    sf.write(str(out), np.pad(y, [(0, len(x) - len(y))] + [(0, 0)] * (y.ndim - 1)), sr, subtype="FLOAT")


def _buses(voice: Path, ctx: Ctx) -> None:
    """The simple chain's buses (declared outputs of the stage): the cleaned voice and a silent FX bus."""
    import soundfile as sf  # noqa: PLC0415

    x, sr = sf.read(str(voice), dtype="float32")
    sf.write(ctx.w("voice_bus.wav"), x, sr, subtype="FLOAT")
    sf.write(ctx.w("fx_bus.wav"), x * 0, sr, subtype="FLOAT")


BUSES = ("voice_bus", "fx_bus", "mix")


def _hint(ctx: Ctx) -> str:
    f = ctx.w("ingest.json")
    return track_hint(read_artifact(f, "ingest") if f.exists() else None)


def check_buses(ctx: Ctx) -> None:
    """Fail at once, plainly, when a bus the stage wrote holds a sample that is not a finite number (before any gate
    reads it as a loudness of NaN)."""
    import soundfile as sf  # noqa: PLC0415

    for b in BUSES:
        f = ctx.w(f"{b}.wav")
        if not f.exists():
            continue
        x, _sr = sf.read(str(f), dtype="float32")
        bad = int((~np.isfinite(x)).sum())
        if bad:
            cause, fix = explain("finite", {"bus": f"{b.replace('_', ' ')} (work/{b}.wav)", "track_hint": _hint(ctx)})
            raise StageFailed(
                f"audio: {cause} ({bad} of {x.size} samples are not a number)",
                kind="gate_failed",
                fix=fix,
                detail=plain_detail("finite"),
                failed_checks=failed_checks(["finite"], {"finite": {"value": bad, "limit": 0}}),
            )


def _gate_failure(ctx: Ctx, failed: list[str], facts: dict, details: str) -> StageFailed:
    msg, fix = failure("audio", failed, {**facts, "track_hint": _hint(ctx)}, details)
    for g in failed:
        ctx.events.gate(g, False)
    keys = ("loudness_tolerance", "max_true_peak", "min_crest", "max_limiter_share", "max_pause_floor")
    checks = failed_checks(failed, {"loudness": facts}, {k: ctx.p(f"qa.{k}") for k in keys}, profile=ctx.profile.name)
    return StageFailed(
        msg, kind="gate_failed", fix=fix + " Details: work/audio.json.", detail=check_summary(checks), failed_checks=checks
    )


def _note_music(ctx: Ctx, sound: dict) -> None:
    """Whether the person's own music was generated, beside each track (`rushes.generated_media` reads it)."""
    own = [a for a in sound.get("assets") or [] if a.get("kind") == "music" and a.get("origin") != "pack"]
    if not own:
        return
    files = {a.id: a.path for a in soundrun.catalogue(ctx)} if any(a["origin"] != "path" for a in own) else {}
    explicit = str(soundrun.settings(ctx)[0].get("music") or "")
    for a in own:
        file = Path(explicit).expanduser() if a["origin"] == "path" else files.get(a["id"])
        a["made"] = made_facts.track(file) if file else made_facts.UNKNOWN


def _builtin_target(ctx: Ctx) -> bool:
    # A numeric override can equal the resolved platform target. It still has to be met.
    source = ctx.profile.source.get("audio.target_lufs", "")
    return Path(source).is_relative_to(BUILTIN.resolve()) or source.startswith("default (loudness_reference_lufs ")


def _voice(ctx: Ctx, A: dict, edit: Path, words: list[tuple[float, float]], edl: dict, *, no_speech: bool) -> None:
    """The measured voice finish chain and its gates (crest on the voice bus; the rest on the finished mix), with the
    soundscape's music and ambience beds (``[sound]``) on the master bus."""
    if not no_speech and A.get("denoise") == "deepfilternet" and not find_deep_filter():
        raise StageFailed(
            "audio denoise deepfilternet: the deep-filter binary is missing (see docs/stages/audio.md)",
            kind="missing_tool",
            fix="rushes tools install deepfilternet or set [audio] denoise to a built-in engine",
            detail="The selected noise removal tool is missing.",
        )
    max_floor = float(ctx.p("qa.max_pause_floor", -55.0))
    max_boom = float(ctx.p("qa.max_boom", -6.0))
    made: dict = {"steps": []}
    if not A.get("music") and str(A.get("music_generate") or "").strip():
        bed = generated_bed(ctx, A, made)
        if bed is not None:  # the chain mixes it as the audio.music bed (looped, ducked under the voice)
            A = {**A, "music": str(bed)}
    start = soundrun.music_start(ctx)
    if A.get("music"):
        track, start = fitted_bed(ctx, A, Path(str(A["music"])).expanduser(), edit, edl, made, words)
        A = {**A, "music": str(track or "")}
    if dip := peak_dip(ctx, edl):
        A = {**A, "peak_dip": dip}
    A = {**A, "music_start_s": start}  # never the profile's own value: -1 there means not set
    beds_fn, sound = soundrun.plan_beds(ctx, A, words, edl)
    _note_music(ctx, sound)
    lim = dict(
        min_crest=float(ctx.p("qa.min_crest", 9.0)),
        max_limiter=float(ctx.p("qa.max_limiter_share", 0.05)),
        max_floor=max_floor,
    )
    tol, tpmax = float(ctx.p("qa.loudness_tolerance", 1.0)), float(ctx.p("qa.max_true_peak", -1.0))
    chain_cfg = {
        **A,
        "sfx": [],
        "max_pause_floor": max_floor,
        "max_boom": max_boom,
        "max_harshness": float(ctx.p("qa.max_harshness", voice_chain.BRIGHT_MAX)),
        "tail_s": held_tail_s(edl),
        "bed_music": soundrun.has_music({"sound": sound}),
        "loud": loud_spans(edl),
        "loudness_tolerance": tol,
        "max_limiter_share": lim["max_limiter"],
    }
    warn_only = set(ctx.p("qa.warn_only") or [])
    requested = target = float(A["target_lufs"])
    while True:
        try:
            rep = voice_chain.finish(
                edit,
                words,
                {**chain_cfg, "target_lufs": target},
                ctx.work,
                beds_fn=beds_fn,
                no_speech=no_speech,
            )
        except voice_chain.NonFiniteAudio as e:
            cause, fix = explain("finite", {"bus": f"voice after the {e.step} step", "track_hint": _hint(ctx)})
            raise StageFailed(
                f"audio: {cause} ({e})",
                kind="gate_failed",
                fix=fix,
                detail=plain_detail("finite"),
                failed_checks=failed_checks(["finite"], {}),
            ) from e
        check_buses(ctx)
        fin = rep["out"]
        floor_src = fin if rep.get("voice_floor_in_master") is None else {**fin, "floor_pause": rep["voice_floor_in_master"]}
        rep["gates"] = {"integrated": abs(fin["I"] - target) <= tol, "true_peak": fin["TP"] <= tpmax}
        if rep.get("nothing_to_level"):
            del rep["gates"]["integrated"]
        if A.get("chain", "simple") == "voice":
            dv = dynamics_gates(rep["voice"], rep["limiter_share"], **lim)
            dm = dynamics_gates(floor_src, None, **lim)
            rep["gates"]["limiter"] = dv["limiter"]
            if not no_speech:  # both judge a voice; without one there is nothing for them to measure
                rep["gates"]["pause_floor"] = dm["pause_floor"]
                if "crest" in dv:
                    rep["gates"]["crest"] = dv["crest"]
                else:
                    rep["crest"] = "not measured (too little speech)"
        rep["gates"]["no_clipping"] = fin["clipped"] == 0
        failed = [k for k, ok in rep["gates"].items() if not ok and k not in warn_only]
        if failed != ["limiter"] or target <= -18 or not _builtin_target(ctx):
            break
        target = max(-18.0, target - 0.5)
        A["target_lufs"] = target  # the local copy used by beds_fn for a mix without speech
    if target != requested:
        rep.update(target_lufs=target, requested_lufs=requested)
        if not failed:
            message = f"I set the sound to {fin['I']:g} LUFS because going louder would flatten too many peaks."
            ctx.events.notice("notice", message)
            log(message)
    rep["sound"] = soundrun.finish_report(ctx, sound, rep["stages"].pop("sound", None))
    if fitted := made.get("music_bed"):
        rep["music_bed"] = fitted
        rep["steps"] += [f"music {fitted['file']}: {s}" for s in [*fitted["steps"], *_unended(fitted)]]
        if own := rep["stages"].get("music"):
            own["file"] = fitted["file"]
            rep["steps"] = [s.replace(BED_FILE, fitted["file"]) for s in rep["steps"]]
    if "generated_music" in made:
        rep["generated_music"] = made["generated_music"]
    elif made["steps"]:
        rep["generated_music"] = {"generated": False, "skipped": made["steps"][0]}
    if tail := rep["stages"].pop("tail", None):  # the mix runs on under the held tail: say whether music carries it
        last = max((d for d in rep["sound"]["decisions"] if d.get("kind") == "music"), key=lambda d: d["t1"], default={})
        music = bool(A.get("music")) or bool(last.get("chosen"))
        rep["tail"] = tail | {"music": music}
    if no_speech:
        rep["pause_floor"] = "not checked (no speech in this edit)"
    elif floor_src.get("floor_pause") is None:
        rep["pause_floor"] = "not measured (too little room tone between words)"
    rep["notes"] = {k: rep[k] for k in ("pause_floor", "crest") if k in rep}
    rep["pass"] = not failed
    _record_versions(rep)
    rep["cut_hash"] = cut_mark(edl)
    write_artifact(ctx.w("audio.json"), "audio", rep)
    v = rep["voice"]
    peaks = _crest_text(v) if not no_speech else "There is no speech in this edit."
    floor = floor_src.get("floor_pause")
    pause = f"Background noise is {floor} dBFS." if floor is not None else "Background noise was not measured."
    log(
        f"Audio went from {rep['in']['I']:.1f} to {fin['I']:.1f} LUFS. The true peak is {fin['TP']:.1f} dBTP. "
        f"{peaks} The limiter was active {rep['limiter_share'] * 100:.2f} % of the time. {pause}"
    )
    if failed:
        facts = {**fin, "target": target, "crest": v.get("crest"), "min_crest": lim["min_crest"]}
        facts.update(crest_med=v.get("crest_med"), limiter_share=rep["limiter_share"], floor_pause=floor_src.get("floor_pause"))
        facts["limiter"] = f"{rep['limiter_share'] * 100:.1f} %"
        details = f"measured I={fin['I']}, TP={fin['TP']}, limiter={rep['limiter_share']}. {peaks} {pause}"
        raise _gate_failure(ctx, failed, facts, details)


def _crest_text(levels: dict) -> str:
    if levels.get("crest") is None:
        return "Voice peaks were not measured. There was too little speech."
    peak = f"Voice peaks are {levels['crest']} dB above average."
    if levels.get("crest_med") is None:
        return f"{peak} No 400 ms window contained continuous speech."
    return f"{peak} The median over 400 ms is {levels['crest_med']} dB."


def held_tail_s(edl: dict) -> float:
    """The held last picture the render puts after the edit (``edl.json`` ``tail_pad_s``, whole output frames): the
    time under the end card that a music bed carries on into and closes in."""
    fps = output_fps(edl)
    return round(max(0.0, float(edl.get("tail_pad_s") or 0.0)) * fps) / fps


def peak_dip(ctx: Ctx, edl: dict) -> dict | None:
    """The music bed's dip before the top-salience moment (``sound.peak_dip_db``, rushes#665): ``{t, db, sid, score,
    reason}`` in output time, or None (off, no salience, or no kept sentence salient enough)."""
    db = float(ctx.p("sound.peak_dip_db", 0.0) or 0.0)
    if db <= 0 or not ctx.w("salience.json").exists() or not ctx.w("sentences.json").exists():
        return None
    sal = read_artifact(ctx.w("salience.json"), "salience").get("sentences")
    m = ss.peak_moment(read_artifact(ctx.w("sentences.json"), "sentences"), sal, edl["pieces"])
    return None if m is None else {**m, "db": db}


def _inputs(ctx: Ctx) -> list[Path]:
    """The cut's files, what is said (the dip before the peak), and the sound library's files the beds may use (hashed:
    a changed track re-runs audio)."""
    files = [ctx.w(f) for f in ("voice.wav", "edl.json", "words.json", "scan.json", "sentences.json", "salience.json")]
    files += [f for f in (ctx.w(soundrun.MUSIC_FILE),) if f.exists()]  # the track the cut was laid on
    files += soundrun.library_files(ctx)
    if ctx.p("intro.place", "after_hook") == "after_hook" and ctx.p("render.intro"):
        files.append(Path(str(ctx.p("render.intro"))).expanduser())
    return files


def _program_version(program: str) -> str:
    from ..hardware import _cmd  # noqa: PLC0415

    if program == "deep-filter":
        program = find_deep_filter() or ""
        if not program:
            return "unknown"
    flag = "-version" if program == "ffmpeg" else "--version"
    lines = _cmd([program, flag], timeout=5).strip().splitlines()
    return lines[0] if lines else "unknown"


def _record_versions(rep: dict) -> None:
    """Keep the versions that produced the mix, even when QA is rerun after an upgrade."""
    for step in [*rep.get("steps", []), str(rep.get("stages", {}).get("denoise", ""))]:
        if step.startswith("denoise:"):
            rep["denoise_version"] = _program_version("deep-filter" if "DeepFilterNet" in step else "ffmpeg")
        if step.startswith("loudness:"):
            rep["loudness_version"] = _program_version("ffmpeg-normalize" if "ffmpeg-normalize" in step else "ffmpeg")


def _key_values(values: dict) -> dict:
    """The generated-bed keys (audio.music_generate*, generate.*) enter the key only when a bed is generated, so a
    profile that does not ask for one keeps its audio key (rushes#259)."""
    values = soundrun.mood_key(values).copy()
    if values.get("audio.denoise") in ("auto", "deepfilternet") and find_deep_filter():
        values["deep-filter"] = _program_version("deep-filter")
    if values.get("audio.chain") == "simple" and which("ffmpeg-normalize"):
        values["ffmpeg-normalize"] = _program_version("ffmpeg-normalize")
    unset = {"audio.music_start_s": -1.0, "audio.music_end": "fade"}
    values = {k: v for k, v in values.items() if k not in unset or v != unset[k]}
    generated = str(values.get("audio.music_generate") or "").strip()
    if generated or values.get("audio.music"):
        values["music bed"] = "measured"  # a bed that falls silent is made good (rushes#1080)
    if values.pop("llm.provider", None) == "none":
        values["generate.no_ai"] = True
    if generated and not values.get("audio.music"):
        return values
    return {k: v for k, v in values.items() if not k.startswith(("generate.", "audio.music_generate"))}


def generated_bed(ctx: Ctx, A: dict, rep: dict) -> Path | None:
    """``audio.music_generate`` (a style: genre, instruments, mood, tempo) as an instrumental bed from the configured
    generation provider (rushes#259), recorded in audio.json ``generated_music``; None (no bed, a notice) when no
    provider can make one, so the mix is then the one it would have been without asking."""
    from .. import generate  # noqa: PLC0415 - only runs that ask for a generated bed load the generation layer

    best, tries = None, []
    for seed in range(1 + MORE_BEDS):  # a bed that falls silent in the middle: another one, before anything is cut
        res = generate.music(str(A["music_generate"]), float(A.get("music_generate_s") or 60.0), ctx=ctx, seed=seed)
        for note in res.notices:
            log(f"audio: generated music bed: {note}")
        if res.path is None:
            break
        y = voice_chain._load_stereo(res.path, soundrun.SR)
        q = bedfit.quiet(y, soundrun.SR, generated=True)
        gone = len(y) / soundrun.SR if q is None else sum(b - a for a, b in q.holes)
        tries.append({"seed": seed, "silent_s": round(gone, 1), "holes": q.holes if q else []})
        if best is None or gone < best[0]:
            best = (gone, res, seed)
        if not gone:
            break
    if best is None:
        rep["steps"].append("no generated music bed: no generation provider could make one")
        return None
    _gone, res, seed = best
    rep["generated_music"] = {"generated": True, "provider": res.provider, "model": res.model, "prompt": res.prompt, "seed": seed}
    if tries[0]["silent_s"]:
        why = "no silent stretch in it" if not best[0] else f"the least silence of {len(tries)}: {best[0]:.0f} s"
        rep["generated_music"] |= {"tries": tries, "chosen_because": why}
        rep["steps"].append(
            f"the generated music fell silent for {tries[0]['silent_s']:.0f} s; made {len(tries)}, took the one with {why}"
        )
        log("audio: " + rep["steps"][-1])
    return res.path


def last_sentence(ctx: Ctx, edl: dict, words: list[tuple[float, float]], length: float) -> float:
    """When the last sentence of the edit starts (s of the video); without speech, its end."""
    rows = read_artifact(ctx.w("sentences.json"), "sentences") if ctx.w("sentences.json").exists() else []
    kept = {int(s) for p in edl["pieces"] for s in p.get("sids") or []}
    at = [to_output(from_dicts(edl["pieces"]), float(s["t0"])) for s in rows if int(s["id"]) in kept]
    got = [t for t in at if t is not None]
    return max(got) if got else max((a for a, _b in words), default=length)


def fitted_bed(
    ctx: Ctx, A: dict, path: Path, edit: Path, edl: dict, rep: dict, words: list[tuple[float, float]]
) -> tuple[Path | None, float]:
    """``(the file that plays, where it starts)`` for a bed of one's own or a generated one, measured and fitted to the video
    (``bedfit.fit``; rep ``music_bed``). No file when a generated bed cannot be used."""
    import soundfile as sf  # noqa: PLC0415

    start, made = soundrun.music_start(ctx), "generated_music" in rep
    out = ctx.w(BED_FILE)
    out.unlink(missing_ok=True)
    if soundrun.on_beat_music(ctx) or not path.exists():  # the cut was laid on this file as it is
        return path, start
    length = float(sf.info(str(edit)).duration) + held_tail_s(edl)
    y = voice_chain._load_stereo(path, soundrun.SR)
    at = last_sentence(ctx, edl, words, length) if A.get("music_end") == "last_sentence" else None
    laid, facts = bedfit.fit(y, soundrun.SR, length, generated=made, start=start, ending_at=at)
    rep["music_bed"] = {"file": path.name, "generated": made} | facts
    for s in [*facts["steps"], *_unended(facts)]:
        log(f"audio: music {path.name}: {s}")
    if why := facts.get("unusable"):
        if not made:
            log(f"audio: WARNING: music {path.name}: {why}")
            return path, start
        rep["generated_music"] = {"generated": False, "skipped": f"the generated music was not used: {why}"}
        rep["steps"].append(rep["generated_music"]["skipped"])
        return None, 0.0
    if laid is None:
        return path, facts["start_s"]
    sf.write(out, laid, soundrun.SR, subtype="FLOAT")
    return out, 0.0


def _unended(facts: dict) -> list[str]:
    why = (facts.get("ending") or {}).get("skipped")
    return [f"its own ending is not used: {why}; it fades out instead"] if why else []


@stage(
    "audio",
    version=9,
    reads=[
        *("audio", "cut.fade_ms", "qa.loudness_tolerance", "qa.max_true_peak"),
        *("qa.min_crest", "qa.max_limiter_share", "qa.max_pause_floor", "qa.max_boom", "qa.max_harshness"),
        "qa.warn_only",
        *("sound.library", "sound.music", "sound.music_mood", "sound.music_sections", "sound.music_under_db"),
        *(
            "sound.music_where",
            "sound.bookend_max_s",
            "sound.music_gap_db",
            "sound.music_start",
            "sound.beat_align",
            "sound.ambience",
            "sound.ambience_db",
            "sound.peak_dip_db",
            "plugins.allow",
        ),
        *("intro.place", "render.intro", *J.reads("bumper")),
        "generate",
        "llm.provider",
    ],
    key_values=lambda ctx, values: _key_values(values) | {"builtin_target": _builtin_target(ctx)},
    inputs=_inputs,
    outputs=["work/mix.wav", "work/audio.json", "work/voice_bus.wav", "work/fx_bus.wav"],
    tool="ffmpeg",
    needs=[
        *(
            f"work/{n}"
            for n in ("voice.wav", "edl.json", "words.json", "scan.json", "sentences.json", "salience.json", "music.json")
        )
    ],
    writes=[
        "work/followed/audio.json",
        "work/df/**",
        "work/denoise/**",
        "work/mix_fit.wav",
        "work/voice_clean.wav",
        "work/voice_edit.wav",
        "work/voice_music.wav",
        f"work/{BED_FILE}",
    ],
)
def audio(ctx: Ctx) -> None:
    """Cut the master audio to the EDL, clean and level the voice, lay the music under it (``_audio``)."""
    _audio(ctx)
    asked = pins.asks(ctx, "audio")
    rep = read_artifact(ctx.w("audio.json"), "audio") if asked else {}
    own = Path(str(soundrun.settings(ctx)[0].get("music") or "")).name
    why = {a["key"]: follow.sound(a, rep, own) for a in asked}
    broken = {a["key"] for a in asked if why[a["key"]] and not own and _gone(ctx, a.get("music"))}
    pins.record(ctx, "audio", asked, why, broken=broken)


def _gone(ctx: Ctx, music: dict | str | None) -> bool:
    """Whether the approved track is no longer among the music there is."""
    track = music.get("track") if isinstance(music, dict) else ""
    names = {track, ss.slug(Path(track or "").stem)}
    return bool(track) and not any({a.id, a.path.name} & names for a in soundrun.catalogue(ctx))


def _audio(ctx: Ctx) -> None:
    """Cut the master audio to the EDL (crossfaded joins, ``audio.joins``), clean and level the voice, normalise to the target loudness."""
    A, S = soundrun.settings(ctx)
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edit = ctx.w("voice_edit.wav")
    joins = str(A.get("joins", "crossfade"))
    source = soundrun.transcript(ctx.w("words.json"))
    src_words = None
    if joins != "fade" and source is not None:
        src_words = _spoken(source, edl)
    splice(
        ctx.w("voice.wav"),
        edl["pieces"],
        int(ctx.p("cut.fade_ms", 30)),
        edit,
        joins=joins,
        crossfade_ms=float(A.get("crossfade_ms", 10.0)),
        words=src_words,
        first_onset=(edl.get("edges") or {}).get("onset"),
        prohibited=privacy.prohibited_spans(ctx),  # joins next to these fade in-piece (INV-44)
    )
    intro_file = str(ctx.p("render.intro") or "")
    if (edl.get("intro") or {}).get("place") == "after_hook" and intro_file:
        _insert_intro_audio(
            edit,
            Path(intro_file).expanduser(),
            edl,
            output_fps(edl),
            J.join_s(ctx.p, "bumper"),
            ctx.w("voice.wav"),
            privacy.prohibited_spans(ctx),
        )
    words = _edit_times(source, edl)
    no_speech = soundrun.no_speech(source, words, edl["pieces"])
    if no_speech or A.get("chain", "simple") == "voice":
        return _voice(ctx, A, edit, words, edl, no_speech=no_speech)
    loud = loud_spans(edl)
    before = measure(edit, words or None, loud)
    rep: dict = {"in": before, "steps": []}
    requested = [f"sound.{k}" for k in ("music", "ambience") if S.get(k, "none") != "none"]
    if requested:
        rep["sound"] = {
            "decisions": [],
            "assets": [],
            "skipped": [f"Skipped {' and '.join(requested)}. Set audio.chain = voice to mix soundscape beds with speech."],
        }
    if ask := soundrun.asked(ctx):
        rep.setdefault("sound", {"decisions": [], "assets": [], "skipped": []})["asked"] = ask
        if "place" in ask:
            rep["sound"]["place"] = "the simple sound chain lays nothing under a voice (audio.chain)"
    cur = edit
    filters = []
    if A["highpass"] > 0:
        filters.append(f"highpass=f={A['highpass']}:poles=2")
    den = A["denoise"]
    floor = before.get("floor_pause")
    if floor is None or floor <= SILENT_FLOOR:
        floor = before.get("floor", -90)
    rel_floor = (floor or -90) - (before["I"] if before["I"] > -70 else -23)  # room tone relative to speech loudness
    need = rel_floor > -45
    if den == "auto":
        den = ("deepfilternet" if find_deep_filter() else "afftdn") if need else "off"
    if den == "deepfilternet":
        if not (program := find_deep_filter()):
            raise StageFailed(
                "audio denoise deepfilternet: the deep-filter binary is missing (see docs/stages/audio.md)",
                kind="missing_tool",
                fix="rushes tools install deepfilternet or set [audio] denoise to a built-in engine",
                detail="The selected noise removal tool is missing.",
            )
        d = ctx.w("df")
        d.mkdir(exist_ok=True)
        run([program, "-o", d, cur], capture_output=True)
        _align(cur, d / cur.name)
        cur = d / cur.name
        rep["steps"].append("denoise: DeepFilterNet")
    elif den == "afftdn":
        filters.append("afftdn=nr=10:nf=-50:tn=1")
        rep["steps"].append("denoise: ffmpeg afftdn")
    if A["deess"]:
        filters.append("deesser=i=0.4")
    rep["steps"] += filters
    voice = ctx.w("voice_clean.wav")
    if filters:
        af = ",".join(filters)
        lagged = den == "afftdn"
        if lagged:  # afftdn delays its output by its window: pad the end so the tail survives, then shift it back
            af = f"apad=pad_len={_MAX_LAG}," + af
        run(["ffmpeg", "-v", "error", "-y", "-i", cur, "-af", af, "-c:a", "pcm_f32le", voice])
        if lagged:
            _align(cur, voice)
    else:
        shutil.copy(cur, voice)
    target, tp = float(A["target_lufs"]), float(A["true_peak"])
    over = min(voice_chain.PEAK_OVER, tp - 0.6 - target + voice_chain.CENTRE_DB)
    if A["compress"]:
        rep["levelling"] = level_voice(voice, over, words)
        rep["steps"].append("levelling 2:1, brightness kept, lone peaks caught")
    mp = Path(A["music"]).expanduser() if A["music"] else None
    if mp is None and str(A.get("music_generate") or "").strip():
        mp = generated_bed(ctx, A, rep)
    start = 0.0
    if mp is not None:
        mp, start = fitted_bed(ctx, A, mp, edit, edl, rep, words)
        rep["steps"] += [f"music {rep['music_bed']['file']}: {s}" for s in rep.get("music_bed", {}).get("steps", [])]
    mixed = lay_music(ctx, A, voice, mp, words, edl, rep, start)
    pre = ctx.w("mix_fit.wav")
    fit = fit_peaks(mixed, pre, target, tp, cap=bool(A["compress"]))
    if not fit["fits"]:
        why = (
            f"one gain to {target:g} LUFS would push the peaks {fit['limited_db']:g} dB into the limiter (at most {LIMIT_MOST:g})"
        )
        rep["levelling"] = level_voice(voice, over, words) | {"why": why}
        rep["steps"].append(f"levelling 2:1, brightness kept, lone peaks caught: {why}")
        mixed = lay_music(ctx, A, voice, mp, words, edl, rep, start)
        fit = fit_peaks(mixed, pre, target, tp, cap=True)
    _buses(voice, ctx)
    check_buses(ctx)
    rep["limiter_max_db"] = fit["limited_db"]
    if fit["limited_db"]:
        rep["steps"].append(f"limiter: at most {fit['limited_db']:g} dB off the peaks")
    if which("ffmpeg-normalize"):
        run(
            [
                "ffmpeg-normalize",
                pre,
                "-nt",
                "ebu",
                "-t",
                str(target),
                "-tp",
                str(tp),
                "-lrt",
                "11",
                "--keep-lra-above-loudness-range-target",  # with the next one: always one gain, never its dynamic mode
                "--auto-lower-loudness-target",
                "-ar",
                "48000",
                "-c:a",
                "pcm_f32le",
                "-o",
                ctx.w("mix.wav"),
                "-f",
            ],
            capture_output=True,
        )
        rep["steps"].append("loudness: ffmpeg-normalize (two-pass EBU R128)")
    else:
        rep["loudnorm"] = loudnorm_2pass(pre, ctx.w("mix.wav"), target, tp)
        rep["steps"].append("loudness: ffmpeg loudnorm two-pass (linear)")
    fin = measure(ctx.w("mix.wav"), words or None, loud)
    rep["steps"].append("stereo, centred (-3 dB per channel, loudness kept)")
    tol, tpmax = float(ctx.p("qa.loudness_tolerance", 1.0)), float(ctx.p("qa.max_true_peak", -1.0))
    rep["out"] = fin
    rep["gates"] = {
        "integrated": abs(fin["I"] - target) <= tol,
        "true_peak": fin["TP"] <= tpmax,
        "no_clipping": fin["clipped"] == 0,
    }
    rep["pass"] = all(rep["gates"].values())
    _record_versions(rep)
    rep["cut_hash"] = cut_mark(edl)
    write_artifact(ctx.w("audio.json"), "audio", rep)
    log(
        f"Audio went from {before['I']:.1f} to {fin['I']:.1f} LUFS. The true peak is {fin['TP']:.1f} dBTP. "
        f"{_crest_text(fin)} The processing steps are listed in work/audio.json."
    )
    if not rep["pass"]:
        failed = [k for k, ok in rep["gates"].items() if not ok]
        raise _gate_failure(ctx, failed, {**fin, "target": target}, f"measured I={fin['I']}, TP={fin['TP']}")


def lay_music(ctx: Ctx, A: dict, voice: Path, mp: Path | None, words: list, edl: dict, rep: dict, start: float = 0.0) -> Path:
    """The voice with the simple chain's music bed under it; the voice itself without one."""
    if mp is None:
        return voice
    import soundfile as sf  # noqa: PLC0415

    if not mp.exists():
        raise StageFailed(f"music bed not found: {mp}", detail="Choose a music file that is still available.")
    mixed = ctx.w("voice_music.wav")
    duck = float(A["music_duck_db"])
    # the bed runs on under the held tail (the end card) and fades out at the master's end, after the last word
    tail = held_tail_s(edl)
    total = float(sf.info(str(voice)).duration) + tail
    last = max((b for _a, b in words), default=total - 1.5)
    f0 = min(max(last, total - TAIL_FADE_S), total - 0.2)
    skip = f"atrim=start={start:.6f},asetpts=PTS-STARTPTS," if start else ""
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            voice,
            "-stream_loop",
            "-1",
            "-i",
            mp,
            "-filter_complex",
            (f"[0:a]apad=pad_dur={tail:.6f},asplit[vs][vm];" if tail > 0 else "[0:a]asplit[vs][vm];")
            + f"[1:a]{skip}aformat=sample_rates=48000:channel_layouts=mono,volume=-{duck}dB[m];[m][vs]sidechaincompress=threshold=0.02:ratio=8:attack=50:release=600,"
            f"afade=t=out:st={f0:.4f}:d={total - f0:.4f}:curve=hsin[md];"
            f"[vm][md]amix=inputs=2:duration=first:normalize=0[out]",
            "-map",
            "[out]",
            "-c:a",
            "pcm_f32le",
            mixed,
        ]
    )
    if "generated_music" not in rep:
        rep["bed_made"] = made_facts.track(mp)  # whether that music was generated (`rushes.generated_media`)
    rep["steps"] = [s for s in rep["steps"] if not s.startswith("music bed ")]
    rep["steps"].append(
        f"music bed {(rep.get('music_bed') or {}).get('file', mp.name)}{' (generated)' if 'generated_music' in rep else ''}, ducked, "
        f"fading out {f0:.2f}-{total:.2f} s under the held tail"
    )
    if tail > 0:
        rep["tail"] = {"s": round(tail, 4), "music": True}
    return mixed


def intro_tail_samples(start: int, count: int, sr: int, prohibited: list[tuple[float, float]]) -> int:
    """How much of the presenter's tail (``count`` samples of the voice from ``start``) the intro may read: it stops
    where a prohibited span (``rushes.privacy``) begins, and is empty when it starts inside one (INV-44)."""
    for a, b in prohibited:
        i, j = math.floor(a * sr), math.ceil(b * sr)
        if i <= start < j:
            return 0
        if start < i < start + count:
            count = i - start
    return count
