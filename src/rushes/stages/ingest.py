"""ingest: find the media in the take folder, probe it, extract the master audio and sync any extra files.

Invariants:
- Automatic track selection prefers the raw edit microphone over the mix. Test: tests/test_ingest_tracks.py::test_auto_prefers_the_raw_edit_mic_track_over_the_mix
- Record an explicit picture delay without looking up a probe model. Test: tests/test_ingest_tracks.py::test_picture_delay_override_wins_and_is_recorded_without_a_probe
- Clips of different formats are joined on the first clip's size, rate and sound, each on whole frames. Test: tests/test_script_takes.py::test_clips_of_different_formats_are_conformed_to_the_first
- Two sound channels that cancel each other out are never mixed: one of them is the voice. Test: tests/test_hard_sound.py::test_a_microphone_with_one_channel_upside_down_is_heard
- A burst louder than a recording can be, out of a damaged packet, is silenced. Test: tests/test_hard_sound.py::test_a_burst_that_no_recording_can_hold_is_silenced
- A recording with very few pictures a second is edited at a whole multiple of its rate. Test: tests/test_hard_pictures.py::test_a_very_slow_recording_is_cut_and_shown_at_a_smooth_rate
- Record where each picture ends and warn when the sound runs past it (the render holds the last frame). Test: tests/test_render_timing.py::test_last_picture_held_while_the_sound_runs_past_the_video
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from numbers import Real
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve

from .. import media
from ..artifacts import write_artifact
from ..cache import atomic_write
from ..contract import RushesError, name_error
from ..media import (
    AUDIO_EXT,
    SLOWEST_FPS,
    VIDEO_EXT,
    audio_streams,
    check_moves,
    check_whole,
    detect_vfr,
    edit_fps,
    format_duration,
    fps_of,
    holds_nothing,
    mono_args,
    one_side,
    play_rate,
    probe,
    video_stream,
)
from ..pipeline import Ctx, StageFailed, stage
from ..util import log, run

# auto track choice: words in a stream's title (or handler name) that mark the voice to edit, strongest first, and words
# that mark a track that is not the voice (a finished mix, the desktop, a game, music)
# (powers of two: a stronger word outranks every weaker one together; one avoided word outweighs them all)
TRACK_PREFER: tuple[tuple[str, int], ...] = (("edit", 8), ("raw", 4), ("mic", 2), ("voice", 1))
TRACK_AVOID: tuple[str, ...] = ("mix", "desktop", "game", "music")
AVOID_SCORE = -16
_GENERIC_HANDLERS = {"soundhandler", "sound handler", "core media audio"}


def _has(word: str, label: str) -> bool:
    return re.search(r"(?<![a-z])" + word, label) is not None


def track_label(stream: dict) -> str:
    """A stream's title, else its handler name (MP4/MOV), else ''; generic handler names (``SoundHandler``) count as ''."""
    tags = {k.lower(): str(v) for k, v in (stream.get("tags") or {}).items()}
    title = tags.get("title", "").strip()
    if title:
        return title
    h = tags.get("handler_name", "").strip()
    return "" if h.lower() in _GENERIC_HANDLERS else h


def track_score(label: str) -> tuple[int, list[str]]:
    """The auto score of a track label and the words that made it."""
    low = label.lower()
    got = [(w, v) for w, v in TRACK_PREFER if _has(w, low)] + [(w, AVOID_SCORE) for w in TRACK_AVOID if _has(w, low)]
    return sum(v for _w, v in got), [f"{w} {v:+d}" for w, v in got]


@dataclass
class TrackChoice:
    """Which audio stream of a file is the voice, and why (``ingest.audio_track``)."""

    index: int  # audio stream number (0 = the file's first audio stream; ffmpeg ``0:a:<index>``)
    title: str
    mode: str  # auto | index | title
    reason: str
    candidates: list[dict] = field(default_factory=list)  # [{index, title, score, words}]

    def record(self, file: Path) -> dict:
        from ..decision_id import decision_key  # noqa: PLC0415

        return {
            "file": file.name,
            "index": self.index,
            "title": self.title,
            "mode": self.mode,
            "reason": self.reason,
            "candidates": self.candidates,
            "decision_id": decision_key("track", ["audio", file.name]),
            "override_key": "ingest.audio_track",
        }


def choose_audio_track(streams: list[dict], setting: object) -> TrackChoice:
    """The voice stream among ``streams`` (ffprobe audio streams, in order) for ``ingest.audio_track``:

    ``"auto"`` scores each stream's title (else handler name): edit +8, raw +4, mic +2, voice +1, and -16 for each of
    mix, desktop, game, music; the best positive score wins (ties: the earlier stream), else stream 0. A number (or a number
    written as text) is the stream index; other text picks the first stream whose title contains it (case-insensitive).
    An index past the last stream, or text no title contains, is a usage error that lists the streams."""
    from ..pipeline import StageFailed  # noqa: PLC0415

    labels = [track_label(s) for s in streams]
    cands = []
    for i, lab in enumerate(labels):
        sc, words = track_score(lab)
        cands.append({"index": i, "title": lab, "score": sc, "words": words})
    listing = ", ".join(f"{c['index']}: {c['title'] or '(untitled)'}" for c in cands)
    raw = str(setting).strip() if setting is not None else "auto"
    if isinstance(setting, bool):
        raw = "auto"
    if raw.lower() in ("", "auto"):
        best = max(cands, key=lambda c: (c["score"], -c["index"])) if cands else None
        if best is None or best["score"] <= 0:
            return TrackChoice(
                0, labels[0] if labels else "", "auto", "no stream title marks a voice track: the first stream", cands
            )
        why = f"its title '{best['title']}' marks the voice to edit ({', '.join(best['words'])}; best of {len(cands)})"
        return TrackChoice(best["index"], best["title"], "auto", why, cands)
    if isinstance(setting, int) or re.fullmatch(r"\d+", raw):
        i = int(raw)
        if i >= len(streams):
            raise StageFailed(
                f"ingest.audio_track = {i}, but the file has {len(streams)} audio stream(s) ({listing})",
                kind="usage",
                fix=f"set ingest.audio_track to auto, a number from 0 to {len(streams) - 1}, or part of a stream title",
                detail="Choose an available audio track or use automatic selection.",
            )
        return TrackChoice(i, labels[i], "index", f"ingest.audio_track = {i}", cands)
    for c in cands:
        if raw.lower() in c["title"].lower():
            return TrackChoice(c["index"], c["title"], "title", f"its title contains '{raw}' (ingest.audio_track)", cands)
    raise StageFailed(
        f"ingest.audio_track = '{raw}': no audio stream title contains it ({listing})",
        kind="usage",
        fix="set ingest.audio_track to auto, a stream number, or part of one of the titles listed",
        detail="Choose an available audio track or use automatic selection.",
    )


def media_files(take: Path) -> list[Path]:
    return sorted(p for p in take.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT | AUDIO_EXT)


def pick(files: list[Path], pattern: str, exclude: set[Path]) -> Path | None:
    c = [f for f in files if f not in exclude and fnmatch.fnmatch(f.name.lower(), pattern.lower())]
    return max(c, key=lambda f: f.stat().st_size) if c else None


def _outside(files: list[Path], take: Path) -> list[Path]:
    """Agent sessions (RUSHES_AGENT_GUARD=1): media whose resolved path leaves the take folder (a symlink out)."""
    if os.environ.get("RUSHES_AGENT_GUARD") != "1":
        return []
    root = take.resolve()
    return [f for f in files if not f.resolve().is_relative_to(root)]


def _inputs(ctx: Ctx) -> list[Path]:
    files = media_files(ctx.take)
    bad = set(_outside(files, ctx.take))
    inputs = [f for f in files if f not in bad]  # never hash a file the stage will refuse
    videos = [f for f in inputs if f.suffix.lower() in VIDEO_EXT]
    inputs += sorted({f for f in broll_files(ctx, videos).values() if f is not None and f not in inputs})  # library clips
    # A model fetched after an earlier no-model ingest must change the stage key and trigger measurement.
    try:
        from ..models import model_path  # noqa: PLC0415
        from ..sync_probe import LANDMARKER_MODEL  # noqa: PLC0415

        inputs.append(model_path(LANDMARKER_MODEL))
    except (OSError, ValueError, RushesError):
        pass
    return inputs


def xcorr_offset(a: np.ndarray, b: np.ndarray, sr: int, max_lag_s: float = 10.0) -> tuple[float, float]:
    """Offset (s) such that b(t) ~ a(t - offset), plus a peak/background confidence. Clap-free sync. One of two recorders
    can have its sound upside down (a cable does it): then their match is the deepest valley, which counts where it is
    clearly deeper than the highest peak is high."""
    a = (a - a.mean()) / (a.std() + 1e-9)
    b = (b - b.mean()) / (b.std() + 1e-9)
    c = fftconvolve(b, a[::-1], mode="full")
    lags = np.arange(-len(a) + 1, len(b))
    win = np.abs(lags) <= max_lag_s * sr
    k, low = int(np.argmax(np.where(win, c, -np.inf))), int(np.argmin(np.where(win, c, np.inf)))
    if -c[low] > 1.2 * c[k]:
        c, k = -c, low
    bg = np.sort(np.abs(c[win]))
    conf = float(c[k] / (bg[max(0, len(bg) - 200)] + 1e-9))
    return float(lags[k] / sr), conf


def _load8k(p: Path, seconds: int = 180) -> np.ndarray:
    x, sr = sf.read(p, dtype="float32", frames=48000 * seconds, always_2d=True)
    x = x.mean(1)
    step = sr // 8000 if sr % 8000 == 0 else 1
    return x[::step]


def library_videos(ctx: Ctx) -> list[Path]:
    """The videos of ``broll.library`` (one folder, not searched recursively; relative to the take folder), or none
    when it is unset or missing. The folder holds B-roll shared by many takes, so a take need not carry a copy."""
    lib = str(ctx.p("broll.library", "") or "").strip()
    if not lib:
        return []
    root = (ctx.take / Path(lib).expanduser()).resolve()
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT)


def broll_files(ctx: Ctx, videos: list[Path]) -> dict[str, Path | None]:
    """Insert name -> its B-roll file (the largest video matching the insert's ``file`` glob), when broll is on.
    The take's own videos come first; an insert with no match in the take is looked up in ``broll.library``."""
    if not ctx.p("broll.enabled", True):
        return {}
    out: dict[str, Path | None] = {}
    lib: list[Path] | None = None
    for name, ins in sorted((ctx.p("broll.inserts") or {}).items()):
        pat = str((ins or {}).get("file") or "")
        hit = pick(videos, pat, set()) if pat else None
        if hit is None and pat:
            lib = library_videos(ctx) if lib is None else lib
            hit = pick(lib, pat, set())
        out[name] = hit
    return out


def _wants_generation(values: dict) -> bool:
    inserts = values.get("broll.inserts") or {}
    return bool(values.get("broll.enabled", True)) and any(str((i or {}).get("generate") or "").strip() for i in inserts.values())


def _storyboard_waits(ctx: Ctx | None) -> bool:
    """No clip is generated before the storyboard is approved; the next run after that makes it."""
    gate = ctx._shared.get("storyboard") if ctx is not None else None  # None: only the profile is looked at
    return gate is not None and gate.closed


def _key_values(ctx: Ctx, values: dict) -> dict:
    """broll keys enter ingest's key only when broll places something: off, or no inserts, keeps the old key. The
    generate keys enter it only when an insert asks for a generated clip (rushes#259)."""
    if not values.get("ingest.clips"):  # one recording: the key a take had before ingest.clips existed
        values = {k: v for k, v in values.items() if k != "ingest.clips"}
    if 0 < float(values.get("render.fps") or 0) < SLOWEST_FPS:  # a very slow recording then stays as slow as it is
        values = {**values, "ingest.slow": True}
    if not _wants_generation(values):
        values = {k: v for k, v in values.items() if not k.startswith("generate.") and k != "render.fps"}
    elif _storyboard_waits(ctx):
        values = {**values, "generate.waits": True}
    if not values.get("broll.enabled", True) or not values.get("broll.inserts"):
        return {k: v for k, v in values.items() if not k.startswith("broll.")}
    if not values.get("broll.library"):  # no library: the key a take had before broll.library existed
        return {k: v for k, v in values.items() if k != "broll.library"}
    return values


# Generated B-roll lives in ingest's own footprint (declared in ``writes``), so a take-store save keeps the clip with
# the ingest.json that names it and a restore into another profile's run folder brings it along (rushes#259).
GENERATED_DIR = "generate/broll"


def fit_rate(clip: Path, video_fps: float) -> tuple[Path, dict | None]:
    """A generated clip that plays evenly in a video at ``video_fps``: its pictures at ``media.play_rate``, copied, not
    encoded again. Returns the file and what was done, or the clip and None when its rate fits (#1082)."""
    made = fps_of(video_stream(probe(clip)) or {})
    rate = play_rate(made, video_fps)
    if made <= 0 or rate == made:
        return clip, None
    out = clip.with_name(f"{clip.stem}-{rate:.3f}fps.mp4")
    if not out.is_file():
        k = f"{made / rate:.9f}"
        scale = f"setts=pts=PTS*{k}:dts=DTS*{k}:duration=DURATION*{k}"  # the last picture's length too
        with atomic_write(out) as temp:
            run(
                ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", clip, "-map", "0:v:0", "-c", "copy", "-bsf:v", scale]
                + ["-f", "mp4", temp]
            )
    return out, {"made_fps": round(made, 3), "plays_fps": round(rate, 3), "speed": round(rate / made, 3)}


def generate_insert(
    ctx: Ctx, name: str, ins: dict, size: tuple[int, int], video_fps: float = 0.0
) -> tuple[Path | None, dict | None]:
    """An insert's clip generated from its ``generate`` prompt (rushes#259), when no file matched: (file, provenance)
    or (None, None) with the reason logged as an ingest warning; the run then goes on without that insert. The
    provenance ``asset`` is the clip's path relative to the work folder, which is how later stages find it."""
    prompt = str((ins or {}).get("generate") or "").strip()
    if not prompt:
        return None, None
    from .. import generate  # noqa: PLC0415 - only runs that ask for generated media load the generation layer

    seconds = float((ins or {}).get("generate_s") or 5.0)
    if str((ins or {}).get("generate_as") or "clip") == "still":
        return _generated_still(ctx, name, prompt, size, seconds)
    res = generate.video_clip(prompt, size, seconds, ctx=ctx, cache_dir=ctx.work / GENERATED_DIR, video_fps=video_fps)
    for note in res.notices:
        log(f"ingest: broll {name}: {note}")
    if res.path is None:
        return None, None
    clip, rate = fit_rate(res.path, video_fps)
    if rate:
        log(
            f"ingest: broll {name}: made at {rate['made_fps']:g} pictures per second, plays at {rate['plays_fps']:g} "
            f"({rate['speed']:g} times as fast), so that no move stutters in this video"
        )
    asset = clip.resolve().relative_to(ctx.work.resolve()).as_posix()
    made = {"provider": res.provider, "model": res.model, "version": res.version, "prompt": res.prompt, "asset": asset}
    return clip, made | ({"rate": rate} if rate else {})


def _generated_still(ctx: Ctx, name: str, prompt: str, size: tuple[int, int], seconds: float) -> tuple[Path | None, dict | None]:
    """A B-roll still for a spoken idea that has no footage (``generate_as = "still"``, rushes#86): an image from the
    first image provider that draws the prompt, held ``seconds`` as an H.264 clip beside it. The deterministic plate
    is no illustration of the idea, so with only that the insert is left out like a clip no provider could make."""
    from .. import generate  # noqa: PLC0415

    res = generate.image(prompt, size, ctx=ctx, cache_dir=ctx.work / GENERATED_DIR, prompted=True)
    for note in res.notices:
        log(f"ingest: broll {name}: {note}")
    provider = generate.get(res.provider)
    if res.path is None or provider is None or provider.kind == generate.ProviderKind.NONE or not provider.follows_prompt:
        log(f"ingest: broll {name}: no image provider that draws the prompt could make the still")
        return None, None
    clip = res.path.with_name(f"{res.path.stem}-{seconds:g}s.mp4")
    if not clip.is_file():
        fps = 25
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-loop", "1", "-framerate", str(fps), "-i", str(res.path)]
        cmd += ["-frames:v", str(max(1, round(seconds * fps))), "-c:v", "libx264", "-tune", "stillimage", "-crf", "16"]
        cmd += ["-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
        cmd += ["-metadata", "comment=rushes.generate: picture"]  # known again where somebody copies it (`made_facts`)
        try:
            with atomic_write(clip) as temp:
                subprocess.run(
                    [*cmd, "-f", "mp4", str(temp)], capture_output=True, text=True, check=True, encoding="utf-8", errors="replace"
                )
        except (OSError, subprocess.CalledProcessError) as e:  # a generator never fails a run: the insert is left out
            log(
                f"ingest: broll {name}: could not encode the generated still: {str(getattr(e, 'stderr', '') or e).strip()[-300:]}"
            )
            return None, None
    work = ctx.work.resolve()
    made = {"provider": res.provider, "model": res.model, "version": res.version, "prompt": res.prompt, "capability": "image"}
    return clip, made | {
        "asset": clip.resolve().relative_to(work).as_posix(),
        "image": res.path.resolve().relative_to(work).as_posix(),
    }


def broll_info(f: Path) -> dict:
    """A B-roll file as the broll stage needs it: duration, rate, frames, size, audio (always muted)."""
    pr = probe(f)
    vs = video_stream(pr) or {}
    fps = fps_of(vs) if vs else 0.0
    dur = float(pr.get("format", {}).get("duration") or 0.0)
    has_audio = bool(audio_streams(pr))
    return {
        "file": str(f),
        "duration": dur,
        "fps": fps,
        "frames": int(vs.get("nb_frames") or 0) or round(dur * fps),
        "width": vs.get("width"),
        "height": vs.get("height"),
        "has_audio": has_audio,
        "muted": has_audio,  # the A-roll's audio is the master throughout; a B-roll's own sound is never mixed
    }


def _no_delay(reason: str, measurement: dict | None = None) -> dict:
    rec = {"video_delay_ms": 0, "source": "none", "reason": reason}
    if measurement is not None:
        rec["measurement"] = measurement
    return rec


def delay_record(
    setting: object,
    rush: Path,
    fps: float,
    landmarker: Path | None,
    model_reason: str | None = None,
    *,
    role: str = "main",
    voice: Path | None = None,
) -> dict:
    """Resolve one ``rushes.<role>.video_delay_ms`` setting into its ingest record.

    A numeric override wins without probing. ``auto`` is deliberately conservative: MediaPipe jawOpen, six bounded
    12-second windows, at least four strong windows, no more than two frames of lag spread, then a whole-rush-frame
    correction relative to ``NATURAL_LEAD_MS``. The mouth-motion fallback is diagnostic only and is never auto-applied.
    A reading not applied but agreeing across most windows becomes ``advice`` (``sync_probe.suggested_delay_ms``): the
    setting to try, logged and kept in the record; qa's ``lip_sync`` judges only what the render adds (#425).
    ``voice``: the sound that belongs to the picture, where the file's own is not in step (joined clips).
    """
    if isinstance(setting, Real) and not isinstance(setting, bool):
        return {"video_delay_ms": float(setting), "source": "override", "reason": "profile override"}
    if str(setting or "auto").lower() != "auto":
        raise StageFailed(
            f"video delay for {rush.name} must be a number or 'auto', got {setting!r}",
            kind="usage",
            fix="set rushes.main.video_delay_ms or rushes.cam.video_delay_ms to auto or a number",
            detail="Set the video delay to a number or choose automatic timing.",
        )
    if landmarker is None:
        return _no_delay(model_reason or "face-landmarker model is missing; automatic lip-sync measurement skipped")

    from ..sync_probe import measure, measurement_summary, suggested_delay_ms, video_delay_ms  # noqa: PLC0415

    try:
        result = measure(rush, voice, start=1.0, windows=6, window=12.0, landmarker=landmarker, allow_fallback=False)
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        return _no_delay(f"face-landmarker probe unavailable: {e}")
    summary = measurement_summary(result)
    delay = video_delay_ms(result, fps)
    if delay is None and (advice := suggested_delay_ms(summary, fps)) is not None:
        rec = _no_delay(f"only {int(result.get('used') or 0)} strong windows (need 4) to apply it", summary)
        return rec | {"advice": f"rushes.{role}.video_delay_ms = {advice}"}
    if delay is None:
        face = max((float(row.get("face") or 0.0) for row in result.get("windows") or []), default=0.0)
        if not result.get("windows"):
            reason = "no 12-second face window fits in the rush"
        elif face < 0.5:
            reason = "no face in enough probe frames"
        elif int(result.get("used") or 0) < 4:
            reason = f"only {int(result.get('used') or 0)} strong windows (need 4)"
        else:
            reason = f"lag spread {result.get('spread_frames')} frames is over the 2-frame limit"
        return _no_delay(reason, summary)
    if delay == 0:
        return _no_delay("measured correction is less than one rush frame", summary)
    return {"video_delay_ms": delay, "source": "measured", "measurement": summary}


def video_delays(ctx: Ctx, main: Path, cam: Path | None, main_fps: float) -> dict[str, dict]:
    """Per-presenter-rush delay records. A separate cam is the presenter; otherwise main is probed for a talking head."""
    from ..sync_probe import LANDMARKER_MODEL  # noqa: PLC0415

    roles = {"main": main} | ({"cam": cam} if cam is not None else {})
    settings = {role: ctx.p(f"rushes.{role}.video_delay_ms", "auto") for role in roles}
    auto_roles = [
        role
        for role, setting in settings.items()
        if str(setting or "auto").lower() == "auto" and not (role == "main" and cam is not None)
    ]
    landmarker = None
    model_reason = None
    if auto_roles:
        try:
            from ..models import model_path  # noqa: PLC0415

            landmarker = model_path(LANDMARKER_MODEL)
        except RushesError as e:
            model_reason = f"{e.message}; {e.fix}"

    records: dict[str, dict] = {}
    for role, rush in roles.items():
        setting = settings[role]
        if role == "main" and cam is not None and str(setting or "auto").lower() == "auto":
            rec = _no_delay("separate camera is the presenter rush; main was not probed")
        else:
            if role == "main":
                fps = main_fps
            else:
                stream = video_stream(probe(rush)) or {}
                fps = fps_of(stream) if stream else main_fps
            voice = ctx.w("voice.wav") if rush.parent == ctx.w(CLIPS_DIR) else None
            rec = delay_record(setting, rush, fps, landmarker, model_reason, role=role, voice=voice)
        records[role] = rec
        detail = f" ({rec['reason']})" if rec.get("reason") else ""
        log(f"ingest: {role} picture delay {float(rec['video_delay_ms']):+g} ms [{rec['source']}]{detail}")
        if rec.get("advice"):
            m = rec.get("measurement") or {}
            log(
                f"ingest: {role} mouth/voice lag reads {m.get('lag_ms')} ms in {m.get('strong_windows')} of "
                f"{m.get('windows')} windows (an in-sync face reads about {m.get('natural_lead_ms')} ms); if the lips "
                f"look off in the source too, try {rec['advice']}"
            )
    return records


CLIPS_DIR = "clips"  # work/clips: several recordings joined into the main one (ingest.clips)


def clip_files(ctx: Ctx, videos: list[Path]) -> list[Path]:
    """The videos ``ingest.clips`` matches, in name order with numbers by value (line2 before line10)."""
    pattern = str(ctx.p("ingest.clips") or "").lower()
    got = [v for v in videos if pattern and fnmatch.fnmatch(v.name.lower(), pattern)]
    return sorted(
        got, key=lambda v: ([(not x.isdigit(), int(x) if x.isdigit() else 0, x) for x in re.split(r"(\d+)", v.name.lower())])
    )


def _format_of(pr: dict) -> dict:
    """What must be equal for files to be joined without encoding them again."""
    v = video_stream(pr) or {}
    out = {
        k: v.get(k)
        for k in ("codec_name", "profile", "width", "height", "pix_fmt", "r_frame_rate", "color_space", "color_transfer")
    }
    out["rotation"] = (v.get("tags") or {}).get("rotate") or [d.get("rotation") for d in v.get("side_data_list") or []]
    out["audio"] = [(a.get("codec_name"), a.get("sample_rate"), a.get("channels")) for a in audio_streams(pr)]
    return out


HDR_TRANSFERS = ("arib-std-b67", "smpte2084")  # HLG and PQ


def _shown_size(v: dict) -> tuple[int, int]:
    """A video stream's size as it is shown: width and height swapped when it is stored a quarter turn round."""
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    turn = (v.get("tags") or {}).get("rotate") or next((d.get("rotation") for d in v.get("side_data_list") or []), 0)
    return (h, w) if round(float(turn or 0)) % 180 else (w, h)


def _layout(a: dict) -> str:
    """An audio stream's channel layout as ``aformat`` names it."""
    n = int(a.get("channels") or 1)
    return str(a.get("channel_layout") or {1: "mono", 2: "stereo"}.get(n, f"{n}c"))


def short_names(clips: list[Path]) -> tuple[str, list[str]]:
    """The folder to run ffmpeg in and the clips' names from there: hundreds of full paths do not fit in one Windows
    command line. ``./`` keeps ffmpeg from reading a name such as ``take:2.mp4`` as an address."""
    full = [os.path.abspath(c) for c in clips]
    try:
        where = os.path.commonpath([os.path.dirname(c) for c in full])
    except ValueError:  # on different drives
        return os.getcwd(), full
    return where, [f"./{Path(os.path.relpath(c, where)).as_posix()}" for c in full]


def conform_clips(clips: list[Path], probes: list[dict], dst: Path, asked: float = 0.0) -> list[float]:
    """Encode ``clips`` one after the other into ``dst`` (lossless FFV1 and float PCM in Matroska) on the first clip's
    picture: its shown size (others scaled to fit and padded black), its frame rate (constant), pixel format and
    colour; every sound at 48 kHz in the first clip's channel layouts, a clip without sound as silence. Each clip lasts
    its own duration rounded to whole frames (its last frame held, its sound padded or cut to that length), so clips
    meet on frame boundaries and sound and picture stay in step. Returns each clip's length in seconds."""
    from ..hardware import mezzanine_encoder, mezzanine_pix_fmt  # noqa: PLC0415
    from ..media import cfr_filter, edit_fps, fps_rational, output_colour  # noqa: PLC0415

    v0 = video_stream(probes[0]) or {}
    w, h = _shown_size(v0)
    rate = fps_rational(edit_fps(v0, asked))
    colour = output_colour(v0)
    enc = mezzanine_encoder("ffv1", mezzanine_pix_fmt(v0.get("pix_fmt")))
    tracks = max(len(audio_streams(pr)) for pr in probes)
    voice = next((audio_streams(pr) for pr in probes if audio_streams(pr)), [])
    most = next(c for c, pr in zip(clips, probes) if len(audio_streams(pr)) == tracks)
    for c, pr in zip(clips, probes):
        if (n := len(audio_streams(pr))) not in (0, tracks):
            raise StageFailed(
                f"ingest.clips: {c.name} has {n} audio track(s) but {most.name} has {tracks}, so they cannot be paired",
                kind="bad_input",
                fix="export every clip with the same audio tracks",
                detail="Record or export all clips with the same audio tracks.",
            )
    hdr = [(video_stream(pr) or {}).get("color_transfer") in HDR_TRANSFERS for pr in probes]
    if any(hdr) and not all(hdr):  # nothing here tone-maps, and a clip read on the wrong curve looks washed out or crushed
        a, b = clips[hdr.index(True)], clips[hdr.index(False)]
        raise StageFailed(
            f"ingest.clips: {a.name} is HDR and {b.name} is not, so they cannot be joined in one picture",
            kind="bad_input",
            fix="export every clip in standard dynamic range (BT.709), or every clip in HDR",
            detail="Record or export all clips either in HDR or in standard dynamic range.",
        )
    graph, legs, lengths = [], [], []
    for i, (c, pr) in enumerate(zip(clips, probes)):
        frames = max(1, round(format_duration(pr, c) * rate))
        d = float(frames / rate)
        lengths.append(d)
        graph.append(
            f"[{i}:v:0]{cfr_filter(float(rate))}:start_time=0,scale={w}:{h}:force_original_aspect_ratio=decrease:"
            f"out_color_matrix={colour.matrix},pad={w}:{h}:-1:-1,setsar=1,format={enc.pix_fmt},"
            f"tpad=stop_mode=clone:stop_duration={d},trim=end_frame={frames},setpts=PTS-STARTPTS[v{i}]"
        )
        legs.append(f"[v{i}]")
        for j in range(tracks):
            lay = _layout(voice[j])
            k = one_side(c, j) if audio_streams(pr) else None
            side = f"pan=stereo|c0=c{k}|c1=c{k}," if k is not None else ""
            src = f"[{i}:a:{j}]{side}" if audio_streams(pr) else f"anullsrc=r=48000:cl={lay}[s{i}_{j}];[s{i}_{j}]"
            clock = media.sound_holes(c, j, pr) if audio_streams(pr) else media.Clock()
            to = ""
            if clock.holes or (clock.drift and not clock.odd):
                to = f":async={1000 if clock.drift and not clock.odd else 1}:min_hard_comp={media.HOLE_S}:first_pts=0"
            elif clock.late:
                to = f",adelay={round(clock.late * 48000)}S:all=1"
            graph.append(
                f"{src}aresample=48000{to},aformat=sample_rates=48000:channel_layouts={lay},apad,"
                f"atrim=end_sample={round(d * 48000)},asetpts=N/SR/TB[a{i}_{j}]"
            )
            legs.append(f"[a{i}_{j}]")
    outs = "".join(f"[a{j}]" for j in range(tracks))
    graph.append(f"{''.join(legs)}concat=n={len(clips)}:v=1:a={tracks}[v]{outs}")
    titles = [x for j, a in enumerate(voice) if (t := track_label(a)) for x in (f"-metadata:s:a:{j}", f"title={t}")]
    where, names = short_names(clips)
    cmd = ["ffmpeg", "-v", "error", "-y", *[x for n in names for x in ("-i", n)], "-filter_complex", ";".join(graph)]
    cmd += ["-map", "[v]", *[x for j in range(tracks) for x in ("-map", f"[a{j}]")], *enc.cargs, *colour.args()]
    run([*cmd, *(["-c:a", "pcm_f32le", *titles] if tracks else []), dst.absolute()], cwd=where)
    return lengths


def _listed(clip: Path, k: int, folder: Path) -> str:
    """How ``clip`` stands in ffmpeg's list of files, inside single quotes. The list ends a name at a line break, whatever
    is around it, so a clip with one in its path goes in under a link without."""
    path = clip.resolve()
    if any(c in str(path) for c in "\r\n"):
        link = folder / f"clip-{k}{clip.suffix.lower()}"
        link.unlink(missing_ok=True)
        link.symlink_to(path)
        path = Path(link.name)  # beside the list: the folder's own path can hold a line break too
    return str(path).replace("'", "'\\''")


def join_clips(ctx: Ctx, clips: list[Path]) -> tuple[Path, list[dict]]:
    """``clips`` one after the other in one file, and where each lies in it (``{file, t0, t1}``). Clips of one format
    are joined with their streams copied; when any differs (size, frame rate, codecs, sound format, no sound) they are
    conformed to the first clip and encoded losslessly instead (``conform_clips``)."""
    probes = [probe(c) for c in clips]
    first = _format_of(probes[0])
    differ = {}
    for c, pr in zip(clips[1:], probes[1:]):
        if bad := [k for k, v in _format_of(pr).items() if v != first[k]]:
            differ[c.name] = bad
    # one clip with a channel upside down among others that are right: no single choice of a side fits the joined sound
    sides = [[one_side(c, j) for j in range(len(audio_streams(pr)))] for c, pr in zip(clips, probes)]
    if len({tuple(k is not None for k in s) for s in sides}) > 1:
        for c, s in zip(clips, sides):
            if any(k is not None for k in s):
                differ.setdefault(c.name, []).append("sound channels that cancel each other out")
    out_dir = ctx.w(CLIPS_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    if differ:
        why = "; ".join(f"{n}: {', '.join(bad)}" for n, bad in differ.items())
        log(f"ingest: clips differ from {clips[0].name} ({why}); conforming them to it")
        dst = out_dir / "joined.mkv"
        lengths = conform_clips(clips, probes, dst, float(ctx.p("render.fps", 0) or 0))
        return dst, clip_spans(clips, lengths)
    listing, dst = out_dir / "clips.txt", out_dir / f"joined{clips[0].suffix.lower()}"
    if "mpegts" in str(probes[0]["format"].get("format_name")):  # ffmpeg reads the picture of such a file by a clock of its own
        dst = dst.with_suffix(".mkv")
    listing.write_text("".join(f"file '{_listed(c, k, out_dir)}'\n" for k, c in enumerate(clips)), encoding="utf-8")
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            listing,
            "-map",
            "0:v:0",
            "-map",
            "0:a?",
            "-c",
            "copy",
            *_sound_for(dst, probes[0]),
            dst,
        ]
    )
    return dst, clip_spans(clips, [format_duration(pr, c) for c, pr in zip(clips, probes)])


def _sound_for(dst: Path, pr: dict) -> list[str]:
    """What the sound of a Blu-ray or camcorder file needs to fit into ``dst``; nothing for any other."""
    odd = any(str(a.get("codec_name")) in ("pcm_bluray", "pcm_dvd") for a in audio_streams(pr))
    return ["-c:a", "pcm_s24le"] if odd and dst.suffix == ".mkv" else []


LATE_PICTURE_S = 0.03  # less than a picture


def on_one_clock(ctx: Ctx, f: Path) -> Path:
    """``f``, or a copy of its streams in Matroska where ffmpeg could not read the picture at the right time: a camcorder's
    file (MPEG-TS) whose picture starts after its sound, for ffmpeg counts a stream it reads alone from its own start; and a
    file whose recorder was switched off before it wrote how long it is. Nothing is encoded again."""
    pr = probe(f)
    vs, fmt = video_stream(pr) or {}, pr.get("format") or {}
    late = float(vs.get("start_time") or 0.0) - float(fmt.get("start_time") or 0.0)
    format_duration(pr, f)  # an error where nothing in the file has a time
    if fmt.get("duration") and not ("mpegts" in str(fmt.get("format_name")) and late > LATE_PICTURE_S):
        return f
    dst = ctx.w(CLIPS_DIR) / f"{f.stem}-{f.suffix[1:]}.mkv"
    dst.parent.mkdir(parents=True, exist_ok=True)
    log(f"ingest: {f.name} is copied to {CLIPS_DIR}/{dst.name}, without encoding it again, so that its times can be read")
    copy = ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", *_sound_for(dst, pr), "-f", "matroska"]
    with atomic_write(dst) as temp:
        run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", f, *copy, temp])
    return dst


def clip_spans(clips: list[Path], lengths: list[float]) -> list[dict]:
    """Where each clip lies in the joined file (``{file, t0, t1}``, seconds), given each clip's length in it."""
    spans, t = [], 0.0
    for c, d in zip(clips, lengths):
        spans.append({"file": c.name, "t0": round(t, 6), "t1": round(t + d, 6)})
        t += d
    log(f"ingest: joined {len(clips)} clips ({', '.join(c.name for c in clips)})")
    return spans


def _check_files(files: list[Path]) -> None:
    """Every file the edit is made of has a name that can be used, opens, and is there to its end."""
    for f in files:
        if bad_name := name_error(f):
            raise bad_name
    with ThreadPoolExecutor(4) as pool:
        for _ in pool.map(lambda f: check_whole(f, probe(f)), files):
            pass


def choose_rushes(ctx: Ctx, files: list[Path]) -> tuple[Path, Path | None, dict[str, Path | None]]:
    """``(main, cam, brolls)`` of the take's media ``files``: the main rush, the camera rush (or None) and the B-roll
    inserts' files. Raises ``StageFailed`` when the take has no usable main rush. The render size (``rushes.canvas``)
    reads the same main rush, so it is chosen here only."""
    videos = [f for f in files if f.suffix.lower() in VIDEO_EXT]
    if not videos:
        raise StageFailed(
            f"no video files in {ctx.take} (looked for {', '.join(sorted(VIDEO_EXT))})",
            fix="put the take's video file in the take folder",
            detail="Add a video file to the project folder.",
        )
    brolls = broll_files(ctx, videos)
    inserts = {f for f in brolls.values() if f is not None}
    videos = [v for v in videos if v not in inserts]  # a B-roll is never the main or the camera rush
    if not videos:
        raise StageFailed(
            f"every video in {ctx.take} is a B-roll insert ({', '.join(sorted(f.name for f in inserts))})",
            fix="add the A-roll (the take with the voice) or narrow the broll.inserts file globs",
            detail="Choose a main recording to go with the other clips.",
        )
    if clips := clip_files(ctx, videos):  # joined by ingest; until then the first one stands for them (its size)
        return clips[0], None, brolls
    cam_pat, main_pat = ctx.p("ingest.cam"), ctx.p("ingest.main")
    cam = pick(videos, cam_pat, set()) if cam_pat else None
    main = pick(videos, main_pat, {cam} if cam else set()) if main_pat else None
    if main is None:
        rest = [v for v in videos if v != cam]
        if not rest:
            if ctx.p("ingest.cam_as_main_when_alone", False):
                # Opt-in for formats where the camera may be either a presenter rush or the whole A-roll.
                main, cam = cam, None
            else:
                raise StageFailed(
                    "only a camera file matched; set [ingest] main", detail="Choose a main recording to go with the other clips."
                )
        else:
            # An OBS-style program*.* file is the finished composite (camera already in it): it is the base only when
            # nothing else is left, so a cam + screen + program take puts the screen under the camera, not the camera twice.
            raw = [v for v in rest if not v.name.lower().startswith("program")]
            main = max(raw or rest, key=lambda f: f.stat().st_size)
    if cam == main:
        cam = None
    return main, cam, brolls


def _voice_track(ctx: Ctx, info: dict, src_audio: Path, src_streams: list[dict], clips: list[Path] | None = None) -> None:
    """``work/voice.wav``: the chosen audio stream of ``src_audio`` as mono 48 kHz, recorded in ``info``.
    ``clips``: the recordings it was joined from."""
    choice = choose_audio_track(src_streams, ctx.p("ingest.audio_track", "auto"))
    track = choice.index
    info["audio_track"] = choice.record(Path(src_audio))
    log(f"ingest: audio track {track} of {src_audio.name} ('{choice.title or 'untitled'}'): {choice.reason}")
    if len(src_streams) > 1:  # agent mind: the GUI shows the choice; ingest.audio_track overrides it
        ev = ctx.events
        crit = [
            "title words: "
            + ", ".join(f"{w} {v:+d}" for w, v in TRACK_PREFER)
            + ", "
            + ", ".join(f"{w} {AVOID_SCORE}" for w in TRACK_AVOID)
        ]
        cands = [{"index": c["index"], "title": c["title"]} for c in choice.candidates]
        scores = [c["score"] for c in choice.candidates]
        ev.considering(f"track: which audio stream of {src_audio.name} is the voice", cands, crit, scores)
        ev.decided(
            f"track: audio stream {track} ('{choice.title or 'untitled'}') is the voice",
            choice.reason,
            chosen={"index": track, "title": choice.title},
            decision_id=info["audio_track"]["decision_id"],
            candidates=cands,
            criteria=crit,
            scores=scores,
            rejected=[c for c in cands if c["index"] != track],
            confidence=1.0 if choice.mode != "auto" else (0.9 if max(scores) > 0 else 0.4),
        )
    if (k := one_side(src_audio, track)) is not None:
        side = ("left", "right")[k]
        msg = (
            f"the two sound channels of {src_audio.name} cancel each other out (one is upside down): only the {side} one is used"
        )
        info["warnings"].append(msg)
        log("ingest: WARNING: " + msg)

    def tell(msg: str) -> None:
        info["warnings"].append(msg)
        log("ingest: WARNING: " + msg)
        ctx.events.notice("warning", msg)

    def enough_left(away: float) -> None:
        if away <= max(2.0, (length := sf.info(ctx.w("voice.wav")).duration) * MOST_LOST):
            return
        raise StageFailed(
            f"the sound of {src_audio.name} is damaged: {away:.0f} of {length:.0f} s cannot be read",
            kind="bad_input",
            fix="copy the file from the card or the camera again, or give a separate sound recording in ingest.audio",
            detail="Too much of the sound is damaged. Copy the recording again.",
        )

    voice = ctx.w("voice.wav")
    if clips:  # each clip's own sound at its own time: joined, it comes earlier or later with every clip
        parts = [(c, float(at["t0"]), float(at["t1"])) for c, at in zip(clips, info["clips"])]
        clock, said, lost = _one_after_another(voice, parts, track)
    else:
        clock, said, lost = _sound_of(src_audio, track, src_streams, voice)
    if said:
        log("ingest: " + said.splitlines()[0][:200])
    gone = sum(s for _, s in clock.holes)
    at = ", ".join(f"{t:.1f}" for t, _ in clock.holes[:5]) + (" and later" if len(clock.holes) > 5 else "")
    if said and clock.holes:
        enough_left(gone)
        tell(f"{gone:.1f} s of the sound of {src_audio.name} cannot be read (damaged at {at} s): silent there")
    elif gone >= TOLD_S:
        tell(f"{gone:.1f} s of the sound of {src_audio.name} are missing (at {at} s): silent there")
    if clock.late >= TOLD_S:
        log(f"ingest: the sound of {src_audio.name} starts {clock.late:.2f} s after the file: silent until then")
    if clock.odd:
        tell(f"the sound of {src_audio.name} may not fit its picture: the two differ by {abs(clock.drift):.1f} s at the end")
    elif clock.drift:
        log(f"ingest: the sound of {src_audio.name} is {clock.drift:+.2f} s off its clock at the end: stretched to fit")
    if not lost:
        return
    where = ", ".join(f"from {a:.1f} to {b:.1f} s" for a, b in lost[:5]) + (" and later" if len(lost) > 5 else "")
    enough_left((gone if said else 0.0) + sum(b - a for a, b in lost))
    tell(f"the sound of {src_audio.name} is damaged {where} (louder than any recording can be): silenced there")


def _sound_of(src: Path, track: int, streams: list[dict], wav: Path) -> tuple[media.Clock, str, list[tuple[float, float]]]:
    """Write an audio stream of ``src`` as the voice (one channel, on the file's clock) to ``wav``: its clock, what the
    decoder said of errors, and where a burst out of a damaged packet was silenced."""
    mono = mono_args(src, track)
    clock, said = media.sound_on_clock(src, track, mono, [(wav, media.VOICE)])
    if str(streams[track].get("codec_name")) in EXACT_SOUND:
        return clock, said, []

    def again(start: float, seconds: float) -> Iterator[np.ndarray]:
        """The same sound from ``start`` on, in blocks, by a decoder that has not seen what comes before."""
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.6f}", "-t", f"{seconds:.6f}", "-i", str(src)]
        cmd += ["-map", f"0:a:{track}", *media.on_clock(mono), "-ar", "48000", "-f", "f32le", "-"]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            assert proc.stdout is not None
            while data := proc.stdout.read(4 << 20):
                yield np.frombuffer(data[: len(data) // 4 * 4], np.float32)

    return clock, said, silence_bursts(wav, again)


def _one_after_another(
    wav: Path, clips: list[tuple[Path, float, float]], track: int
) -> tuple[media.Clock, str, list[tuple[float, float]]]:
    """`_sound_of` of clips that are joined, each ``(file, from, to)`` at its own time and exactly as long as there."""
    whole, said, lost, part = media.Clock(), [], [], wav.with_name(f".{wav.stem}.part.wav")
    step = 1 << 20
    try:
        with sf.SoundFile(wav, "w", 48000, 1, "FLOAT") as out:
            for src, start, end in clips:
                if streams := audio_streams(probe(src)):
                    clock, told, bangs = _sound_of(src, track, streams, part)
                    whole.holes += [(start + t, s) for t, s in clock.holes if s >= TOLD_S]
                    lost += [(start + a, start + b) for a, b in bangs]
                    said += [told] if told else []
                    if clock.odd and abs(clock.drift) > abs(whole.drift):
                        whole.odd, whole.drift = True, clock.drift
                    with sf.SoundFile(part) as f:
                        while (left := round(end * 48000) - out.tell()) > 0 and len(
                            block := f.read(min(left, step), dtype="float32")
                        ):
                            out.write(block)
                while (left := round(end * 48000) - out.tell()) > 0:  # a clip without sound, or with less than its picture
                    out.write(np.zeros(min(left, step), np.float32))
    finally:
        part.unlink(missing_ok=True)
    return whole, "\n".join(said), lost


# Codecs that give back the very numbers a recorder wrote, which may lie over full scale: loud there is no damage.
EXACT_SOUND = ("pcm_f32le", "pcm_f32be", "pcm_f64le", "pcm_f64be", "wavpack")
TOLD_S = 0.1  # less than this missing nobody hears
BURST = 4.0  # times full scale: hard-clipped noise at full scale comes out of a lossy codec at up to 3.4
BURST_PAD_S = 0.05  # silenced on each side: a damaged packet spoils the one next to it as well
PROBE_S = 0.25  # a confused decoder is loud within its first few packets
MOST_LOST = 0.25  # more of the sound than this lost: no film


def _bursts(x: np.ndarray, start: int, stop: int, apart: int) -> list[list[int]]:
    """Where samples of ``x`` are over `BURST` or no number at all, as ``[first, last + 1]``; places less than ``apart``
    samples from each other are one."""
    found: list[list[int]] = []
    for a in range(start, stop, 1 << 20):
        k = a + np.flatnonzero(~(np.abs(x[a : min(stop, a + (1 << 20))]) <= BURST))
        for place in np.split(k, np.flatnonzero(np.diff(k) > apart) + 1) if len(k) else []:
            if found and place[0] - found[-1][1] < apart:
                found[-1][1] = int(place[-1]) + 1
            else:
                found.append([int(place[0]), int(place[-1]) + 1])
    return found


def silence_bursts(wav: Path, again: Callable[[float, float], Iterable[np.ndarray]]) -> list[tuple[float, float]]:
    """Silence what a decoder made out of damaged packets in ``wav`` and return the places in seconds; one bang would set
    the loudness of the whole edit. A decoder can stay confused to the end of the file although only a moment is
    damaged: such a roar is replaced by ``again(start, seconds)``, from the first place on where that reads well."""
    with sf.SoundFile(wav) as f:
        rate, total, subtype = f.samplerate, f.frames, f.subtype
        if not any((~(np.abs(block) <= BURST)).any() for block in f.blocks(blocksize=1 << 20, dtype="float32")):
            return []
    raw, clean = wav.with_name(f".{wav.stem}.raw"), wav.with_name(f".{wav.stem}.clean.wav")
    pad, step, spans = round(BURST_PAD_S * rate), round(0.1 * rate), []

    def reads_well(at: int) -> bool:
        blocks = list(again(at / rate, PROBE_S))
        got = np.concatenate(blocks) if blocks else np.empty(0, np.float32)
        return len(got) >= min(round(PROBE_S * rate), total - at) // 2 and not _bursts(got, 0, len(got), 1)

    x = None
    try:
        with open(raw, "wb") as f:  # really written: a full disk is an error here, and would kill the program in a mapping
            for a in range(0, 4 * total, 4 << 20):
                f.write(bytes(min(4 << 20, 4 * total - a)))
        x = np.memmap(raw, np.float32, "r+", shape=(total,))
        with sf.SoundFile(wav) as f:
            at = 0
            for block in f.blocks(blocksize=1 << 20, dtype="float32"):
                x[at : at + len(block)] = block
                at += len(block)
        todo = _bursts(x, 0, total, 5 * step)
        while todo:
            first, last = todo.pop(0)
            a, b = max(0, first - pad), min(total, last + pad)
            if last - first > 5 * step:  # no bang but a roar
                bad, good, far = first, None, step
                while good is None and first + far < last:  # look further and further ahead ...
                    if reads_well(first + far):
                        good = first + far
                    else:
                        bad, far = first + far, 2 * far
                while good is not None and good - bad > step:  # ... then back to where it starts
                    mid = (bad + good) // 2
                    bad, good = (bad, mid) if reads_well(mid) else (mid, good)
                if good is not None:
                    x[good:b] = 0
                    at = good
                    for block in again(good / rate, (b - good) / rate):
                        block = block[: b - at]
                        x[at : at + len(block)] = block
                        at += len(block)
                    todo = _bursts(x, good, b, 5 * step) + todo
                    b = good
            x[a:b] = 0
            if spans and a <= spans[-1][1]:
                spans[-1][1] = max(b, spans[-1][1])
            else:
                spans.append([a, b])
        with sf.SoundFile(clean, "w", rate, 1, subtype) as out:
            for a in range(0, total, 1 << 20):
                out.write(x[a : a + (1 << 20)])
        os.replace(clean, wav)
    finally:
        x = None  # Windows deletes no file that is still mapped
        raw.unlink(missing_ok=True)
        clean.unlink(missing_ok=True)
    return [(a / rate, b / rate) for a, b in spans]


@stage(
    "ingest",
    reads=["ingest", "rushes", "broll.enabled", "broll.inserts", "broll.library", "generate", "render.fps"],
    inputs=_inputs,
    outputs=["work/ingest.json", "work/voice.wav"],
    tool="ffmpeg",
    key_values=_key_values,
    needs=[],
    writes=["work/cam_audio.wav", "work/main_audio.wav", f"work/{GENERATED_DIR}/**", f"work/{CLIPS_DIR}/**"],
    share=True,
)
def ingest(ctx: Ctx) -> None:
    """Find the take's files, probe them, extract the master audio (48 kHz mono) and sync extra files by cross-correlation."""
    files = media_files(ctx.take)
    bad = _outside(files, ctx.take)
    if bad:
        raise StageFailed(
            f"agent session: {', '.join(f.name for f in bad)} in {ctx.take} resolves to a file outside the take folder",
            kind="usage",
            fix="copy the media into the take folder instead of linking to it, or run the take yourself without the agent",
            detail="Copy the linked recordings into the project folder.",
        )
    main, cam, brolls = choose_rushes(ctx, files)
    inserts = {f for f in brolls.values() if f is not None}
    clips = clip_files(ctx, [f for f in files if f.suffix.lower() in VIDEO_EXT and f not in inserts])
    aud_pat = ctx.p("ingest.audio")
    ext_audio = pick([f for f in files if f not in inserts], aud_pat, {main, cam}) if aud_pat else None
    _check_files([f for f in dict.fromkeys([main, cam, ext_audio, *sorted(inserts), *clips]) if f is not None])
    spans: list[dict] = []
    if clips and (ctx.p("ingest.cam") or ctx.p("ingest.audio")):
        raise StageFailed(
            "ingest.clips cannot be used with a separate camera or audio file (ingest.cam, ingest.audio)",
            kind="usage",
            fix="leave ingest.cam and ingest.audio empty, or record each clip with its own sound",
            detail="Use either several clips or a separate camera or sound recording.",
        )
    if len(clips) > 1:
        main, spans = join_clips(ctx, clips)
    copied, own = {}, main
    if cam and (copy := on_one_clock(ctx, cam)) != cam:
        copied[copy.name], cam = cam.name, copy
    if not spans and (main := on_one_clock(ctx, main)) != own:
        clips, spans = [own], [{"file": own.name, "t0": 0.0, "t1": round(format_duration(probe(main), main), 6)}]
        copied[main.name] = own.name
    pr = probe(main)
    vs = video_stream(pr)
    if vs is None:
        raise StageFailed(f"{main.name} has no video stream", detail="Check that the main recording plays and shows a picture.")
    for f in (main, cam):
        if f is not None:
            check_moves(f, probe(f))
    aud = audio_streams(pr)
    info = {
        "main": str(main),
        "cam": str(cam) if cam else None,
        "audio_file": str(ext_audio) if ext_audio else None,
        "duration": format_duration(pr, main),
        "width": vs.get("width"),
        "height": vs.get("height"),
        "fps": edit_fps(vs, float(ctx.p("render.fps", 0) or 0)),
        "codec": vs.get("codec_name"),
        "rotation": int((vs.get("tags") or {}).get("rotate", 0) or 0),
        "audio_streams": len(aud),
        "offsets": {},
        "warnings": [],
    }
    if spans:
        info["clips"] = spans
    if copied:
        info["copied"] = copied  # copy -> the person's own file: every other place names that one
    if brolls:
        info["broll"] = {}
        inserts_cfg = ctx.p("broll.inserts") or {}
        for name, f in brolls.items():
            made = None
            if f is None and not _storyboard_waits(ctx):
                size, rate = (int(info["width"]), int(info["height"])), float(ctx.p("render.fps") or info["fps"])
                f, made = generate_insert(ctx, name, inserts_cfg.get(name) or {}, size, rate)
            if f is None:
                wanted = str((inserts_cfg.get(name) or {}).get("generate") or "").strip()
                msg = (
                    f"broll insert {name!r}: no clip could be generated (see the generate notices above); it is left out"
                    if wanted
                    else f"broll insert {name!r}: no video matches its file glob; it is left out"
                )
                info["warnings"].append(msg)
                log("ingest: WARNING: " + msg)
                continue
            info["broll"][name] = broll_info(f)
            if made:
                info["broll"][name]["generated"] = made
            b = info["broll"][name]
            log(
                f"ingest: broll {name}={f.name} {b['width']}x{b['height']}@{b['fps']:.2f} {b['duration']:.1f}s"
                + (" (its audio is muted)" if b["has_audio"] else " (no audio)")
            )
    # Variable frame rate (phone footage): recorded here; the conform to CFR at the average rate (info["fps"]) happens
    # at the first decode that needs frames (media.cfr_filter), and every piece's frame maths uses that rate.
    vfr, ev = detect_vfr(main, vs)
    info["vfr"] = vfr
    info["frame_rate_probe"] = ev
    if vfr:
        msg = (
            f"{main.name} has a variable frame rate (container {ev['r_frame_rate']} fps, average {ev['avg_frame_rate']} fps,"
            f" frame duration spread {ev['duration_spread']:.0%}); conformed to constant {info['fps']:.3f} fps"
        )
        info["warnings"].append(msg)
        log("ingest: WARNING: " + msg)
    if (own := fps_of(vs)) != info["fps"]:
        msg = (
            f"{main.name} shows only {own:.3g} pictures a second; the video runs at {info['fps']:.3g}, each picture shown longer"
        )
        info["warnings"].append(msg)
        log("ingest: WARNING: " + msg)
    if ext_audio and not audio_streams(probe(ext_audio)):
        raise StageFailed(f"{ext_audio.name} has no audio stream", detail="Choose a file with an audio track.")
    if ext_audio or aud:
        _voice_track(
            ctx,
            info,
            ext_audio or main,
            audio_streams(probe(ext_audio)) if ext_audio else aud,
            clips if spans and not ext_audio else None,
        )
    else:  # no sound track at all: silence as long as the picture, so the take is edited like a silent one
        message = f"{main.name} has no sound track: it is edited as a silent video."
        log(f"ingest: {message} (a separate recording: set [ingest] audio)")
        ctx.events.notice("notice", message, fix="to use a separate sound recording, set [ingest] audio")
        silence = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", f"{info['duration']:.6f}"]
        run(["ffmpeg", "-v", "error", "-y", *silence, "-c:a", "pcm_f32le", ctx.w("voice.wav")])
    log(
        f"ingest: main={main.name} {info['width']}x{info['height']}@{info['fps']:.2f} {info['duration']:.1f}s"
        + (f" cam={cam.name}" if cam else "")
        + (f" audio={ext_audio.name}" if ext_audio else "")
    )
    # sync: every extra file is placed on the master audio's clock (file_t = master_t + offset)
    extras = {"cam": cam} | ({"main": main} if ext_audio else {})
    if ctx.p("ingest.sync") == "xcorr":
        ref = _load8k(ctx.w("voice.wav"))
        silent = holds_nothing(ctx.w("voice.wav"))
        for role, f in extras.items():
            if f is None:
                continue
            if not audio_streams(probe(f)):
                info["offsets"][role] = 0.0
                log(f"ingest: {role} has no audio; offset 0 assumed")
                continue
            tmp = ctx.w(f"{role}_audio.wav")
            media.sound_on_clock(f, 0, mono_args(f), [(tmp, ("-ar", "8000", "-t", "180", "-c:a", "pcm_f32le"))])
            if silent or holds_nothing(tmp):  # nothing to line up: a peak in silence or hiss is a random offset
                info["offsets"][role] = 0.0
                log(f"ingest: {role} or the main sound is silent; offset 0 assumed")
                continue
            off, conf = xcorr_offset(ref, _load8k(tmp), 8000)
            info["offsets"][role] = round(off, 4)
            info["offsets"][role + "_confidence"] = round(conf, 2)
            log(f"ingest: {role} offset {off:+.3f}s (confidence {conf:.1f})" + ("  WARNING: weak peak" if conf < 1.5 else ""))
    else:
        info["offsets"] = {k: 0.0 for k, f in extras.items() if f}
    info["video_delays"] = video_delays(ctx, main, cam, float(info["fps"]))
    for message in hold_short_pictures(info, {"main": (pr, main)} | ({"cam": (probe(cam), cam)} if cam else {})):
        ctx.events.notice("warning", message)
    write_artifact(ctx.w("ingest.json"), "ingest", info)


SEEN_S = 0.5  # a shorter freeze at the very end is no news: most recorders stop sound and picture a few frames apart


def hold_short_pictures(info: dict, probes: dict[str, tuple[dict, Path]]) -> list[str]:
    """Record where each picture rush's video ends (``picture_end``, rush seconds). A picture that stops before the
    take's sound does (a final line spoken after the last video frame) has its last frame held to the take's end by
    every picture read (``timeline.video_tail_clone_frames``); say so, so the freeze is never a surprise. Returns what is
    worth telling the user while the run goes on: a freeze of ``SEEN_S`` or longer."""
    from ..media import picture_end  # noqa: PLC0415
    from ..timeline import video_offset_s  # noqa: PLC0415

    ends = {role: end for role, (pr, path) in probes.items() if (end := picture_end(pr, path)) is not None}
    if not ends:
        return []
    info["picture_end"] = ends
    told = []
    for role, end in ends.items():
        gap = float(info["duration"]) + video_offset_s(info, role) - end
        if gap > 1.0 / float(info["fps"]):
            msg = (
                f"the {role} picture ends {gap:.2f}s before the take's sound; "
                "a kept line there shows the last picture held (a freeze frame) until the sound ends"
            )
            info["warnings"].append(msg)
            log("ingest: WARNING: " + msg)
            told += [msg] if gap >= SEEN_S else []
    return told
