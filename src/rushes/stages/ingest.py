"""ingest: find the media in the take folder, probe it, extract the master audio and sync any extra files.

Invariants:
- Automatic track selection prefers the raw edit microphone over the mix. Test: tests/test_ingest_tracks.py::test_auto_prefers_the_raw_edit_mic_track_over_the_mix
- A saved selection sets clip order and each clip's own microphone. Test: tests/test_sources.py::test_join_uses_each_recordings_microphone
- Record an explicit picture delay without looking up a probe model. Test: tests/test_ingest_tracks.py::test_picture_delay_override_wins_and_is_recorded_without_a_probe
- A recording in HDR or in more than 8 bits is converted once, here, to ordinary colours. Test: tests/test_sdr.py::test_a_recording_becomes_ordinary_once
- Every joined clip is heard on its own clock, however short its sound is. Test: tests/test_hard_recordings.py::test_forty_clips_with_short_sound_do_not_drift
- Clips of different formats are joined on the first clip's size, rate and sound, each on whole frames. Test: tests/test_script_takes.py::test_clips_of_different_formats_are_conformed_to_the_first
- Copy only matching stream clocks and check the joined picture and each sound track against the planned length. Test: tests/test_ingest_joins.py::test_join_keeps_picture_and_sound_on_time
- Close and check the joined voice against the clip boundaries before replacing it. Test: tests/test_long_wav.py::test_short_join_keeps_the_previous_voice
- Sound is read on the clock its picture is read on: silence where it starts late. Test: tests/test_hard_recordings.py::test_sound_that_starts_late_stays_with_the_picture
- A recording no later step reads right (cut off, interlaced, stretched pixels) gets a plain copy, here. Test: tests/test_hard_recordings.py::test_an_interlaced_stretched_recording_gets_a_plain_copy
- Record where each picture ends and warn when the sound runs past it (the render holds the last frame). Test: tests/test_render_timing.py::test_last_picture_held_while_the_sound_runs_past_the_video
"""

from __future__ import annotations

import fnmatch
import os
import re
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from numbers import Real
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve

from .. import sdr, sources
from ..artifacts import write_artifact
from ..audio import wav
from ..cache import atomic_write
from ..contract import RushesError
from ..media import (
    AUDIO_EXT,
    ON_FILE_CLOCK,
    VIDEO_EXT,
    audio_streams,
    check_sound_length,
    detect_vfr,
    fps_of,
    holds_nothing,
    one_picture,
    open_recording,
    output_colour,
    picture_end,
    play_rate,
    probe_media,
    real_duration,
    stream_durations,
    video_stream,
    voice_filter,
)
from ..pipeline import Ctx, StageFailed, stage
from ..util import input_time_base, log, run, vhash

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


def _files(take: Path) -> tuple[list[Path], sources.Selection | None]:
    if saved := sources.read(take):
        return saved.files(), saved
    return sorted(p for p in take.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT | AUDIO_EXT), None


def media_files(take: Path) -> list[Path]:
    return _files(take)[0]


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
    try:
        files, saved = _files(ctx.take)
    except RushesError:
        return []  # No usable inputs. Let the stage report why the selection cannot be read.
    bad = set(_outside(files, ctx.take))
    inputs = [f for f in files if f not in bad]  # never hash a file the stage will refuse
    videos = saved.files("broll") if saved else [f for f in inputs if f.suffix.lower() in VIDEO_EXT]
    if saved:
        inputs.append(ctx.take / sources.FILE)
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
    """Offset (s) such that b(t) ~ a(t - offset), plus a peak/background confidence. Clap-free sync."""
    a = (a - a.mean()) / (a.std() + 1e-9)
    b = (b - b.mean()) / (b.std() + 1e-9)
    c = fftconvolve(b, a[::-1], mode="full")
    # The eligible lags are contiguous. Keep argmax's first tie and select only the one background rank we use.
    centre = len(a) - 1
    limit = max_lag_s * sr
    if not limit >= 0:
        raise IndexError("empty correlation window")
    radius = int(min(len(c), limit))
    window = c[max(0, centre - radius) : centre + radius + 1]
    k = int(np.argmax(window))
    bg = np.abs(window)
    rank = max(0, len(bg) - 200)
    bg.partition(rank)
    conf = float(window[k] / (bg[rank] + 1e-9))
    return float((k - min(centre, radius)) / sr), conf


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
    if values.pop("llm.provider", None) == "none":
        values["generate.no_ai"] = True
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
    made = fps_of(video_stream(probe_media(clip)) or {})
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
    pr = open_recording(f)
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
    sound: dict | None = None,
) -> dict:
    """Resolve one ``rushes.<role>.video_delay_ms`` setting into its ingest record.

    A numeric override wins without probing. ``auto`` is deliberately conservative: MediaPipe jawOpen, six bounded
    12-second windows, at least four strong windows, no more than two frames of lag spread, then a whole-rush-frame
    correction relative to ``NATURAL_LEAD_MS``. The mouth-motion fallback is diagnostic only and is never auto-applied.
    A reading not applied but agreeing across most windows becomes ``advice`` (``sync_probe.suggested_delay_ms``): the
    setting to try, logged and kept in the record; qa's ``lip_sync`` judges only what the render adds (#425).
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
        result = measure(
            rush, start=1.0, windows=6, window=12.0, landmarker=landmarker, allow_fallback=False, ingest=True, **(sound or {})
        )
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


def video_delays(ctx: Ctx, main: Path, cam: Path | None, main_fps: float, info: dict | None = None) -> dict[str, dict]:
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
                stream = video_stream(open_recording(rush)) or {}
                fps = fps_of(stream) if stream else main_fps
            sound = sources.sync_audio(info or {}, role, ctx.w("voice.wav"))
            rec = delay_record(setting, rush, fps, landmarker, model_reason, role=role, sound=sound)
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


CLIPS_DIR = "clips"  # work/clips: several recordings joined into the main one (ingest.clips), plain copies
COPY_AGAIN = "copy it again from the camera if the whole recording is still there"
MIN_TAKE_S = 0.5  # a shorter recording gives the cut nothing to work with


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
    audio = audio_streams(pr)
    out["audio"] = [(a.get("codec_name"), a.get("sample_rate"), a.get("channels")) for a in audio]
    # The concat demuxer reads each stream in the first clip's units at that index, even at the same frame rate.
    streams = [v, *audio]
    out["stream order"] = [s.get("index") for s in streams]
    out["time base"] = [s.get("time_base") for s in streams]
    out["start time"] = [s.get("start_time") for s in streams]
    return out


def pixel_shape(v: dict) -> Fraction:
    """How wide one stored pixel is shown for its height: 1 for almost every recording, 4/3 for HDV, 64/45 for wide DV."""
    try:
        w, h = map(int, str(v.get("sample_aspect_ratio") or "1:1").split(":"))
        shape = Fraction(w, h)
    except (ValueError, ZeroDivisionError):
        return Fraction(1)
    return shape if 0.98 > shape > 0.2 or 1.02 < shape < 5 else Fraction(1)  # a hair off, or nonsense: square


def interlaced(v: dict) -> bool:
    return v.get("field_order") in ("tt", "bb", "tb", "bt")


def plain_filters(v: dict) -> list[str]:
    """The filters that make whole frames of square pixels in ordinary colours; none when the pictures are that already.
    ``deint=interlaced`` leaves the frames alone that are whole in an interlaced file."""
    fields = ["bwdif=mode=send_frame:parity=auto:deint=interlaced"] if interlaced(v) else []
    colours = [chain] if (chain := sdr.chain(v)) else []
    square = ["scale='trunc(iw*sar/2+0.5)*2':'trunc(ih/2+0.5)*2':flags=lanczos,setsar=1"] if pixel_shape(v) != 1 else []
    odd = int(v.get("width") or 0) % 2 or int(v.get("height") or 0) % 2
    even = ["crop='trunc(iw/2)*2':'trunc(ih/2)*2':0:0"] if odd and (fields or colours) and not square else []  # for H.264
    return fields + colours + square + even


def told(v: dict, pr: dict, seconds: float, cut_off: bool) -> list[str]:
    """What is done to a recording and why, each to go on behind its name; empty when it is read as it is."""
    whys = []
    if cut_off and (pr.get("format") or {}).get("duration"):
        whys.append(f"was cut off: the first {seconds:.1f} s can be used")
    elif cut_off:  # a browser writes no length, and neither does a recorder that crashed
        whys.append(f"does not say how long it is: all {seconds:.1f} s that are there are used")
    whys += ["is interlaced: each pair of fields became one whole frame"] if interlaced(v) else []
    whys += ["has stretched pixels: they were made square"] if pixel_shape(v) != 1 else []
    if sdr.curve(v):
        whys.append("was recorded in HDR: it was brought to ordinary colours, which look right on every screen")
    elif not sdr.ordinary(v):
        whys.append("has colours in more than 8 bits: they were brought to the ordinary 8 bits")
    return whys


def tell(ctx: Ctx, name: str, whys: list[str]) -> str:
    """Say it in the log, and in the studio when a part of the recording is missing. The sentence, for ``warnings``."""
    said = f"{name} {' and '.join(whys)}"
    log("ingest: WARNING: " + said)
    if any(w.startswith("was cut off") for w in whys):
        ctx.events.notice("warning", f"{name} is not complete: only its first part could be read.", fix=COPY_AGAIN)
    return said


# Near-lossless, with a keyframe a second or two apart: every later step starts reading somewhere in the middle.
PLAIN_ENCODE = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-g", "60", "-pix_fmt", "yuv420p")


def plain_copy(ctx: Ctx, src: Path, pr: dict, role: str) -> tuple[Path, dict, list[str]]:
    """``(file, probe, what was done)``: ``src`` itself, or a copy every later step reads right, in ``work/clips``. A recording
    that was cut off is remuxed where possible. Picture filters require a new H.264 encode with float PCM audio."""
    vs = sdr.described(video_stream(pr) or {}, src)
    seconds, cut_off = real_duration(pr, src)
    filters = plain_filters(vs)
    whys = told(vs, pr, seconds, cut_off)
    if not whys:
        return src, pr, []
    stat = src.stat()
    made = vhash([str(src.resolve()), stat.st_size, stat.st_mtime_ns, filters, PLAIN_ENCODE, ON_FILE_CLOCK, seconds, sdr.RECIPE])
    dst = ctx.w(CLIPS_DIR) / f"{role}-{made[:12]}{'.mov' if filters else '.mkv'}"
    if not dst.is_file():
        for old in dst.parent.glob(f"{role}-*"):  # of another recording or an older Rushes
            old.unlink(missing_ok=True)
        long = " (a long recording in 4K can take longer than it plays)" if filters and seconds > 60 else ""
        log(f"ingest: making a plain copy of {src.name}{long}")
        tracks = audio_streams(pr)
        if filters:
            tag = [] if not sdr.ordinary(vs) else [output_colour(vs).tag()]
            colour = output_colour(vs) if tag else sdr.ORDINARY
            picture = ["-vf", ",".join([*tag, *filters]), "-fps_mode", "passthrough", *input_time_base()]
            picture += [*PLAIN_ENCODE, *colour.args()]
            sound = ["-af", ON_FILE_CLOCK, "-c:a", "pcm_f32le"] if tracks else []
            sound += [
                x for j, a in enumerate(tracks) if (t := track_label(a)) for x in (f"-metadata:s:a:{j}", f"handler_name={t}")
            ]
            read, kind = "+genpts", "mov"
        else:
            raw = any(str(a.get("codec_name")).startswith("pcm") for a in tracks)  # not every kind of it fits in Matroska
            read = "+genpts+discardcorrupt"  # the last packet is mostly half there: no decoder reads it
            picture, sound, kind = ["-c:v", "copy"], ["-c:a", "flac" if raw else "copy"], "matroska"
        with atomic_write(dst) as tmp:
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-fflags", read, "-i", src, "-map", "0:v:0", "-map", "0:a?"]
            run([*cmd, *picture, *sound, "-f", kind, tmp])
    return dst, open_recording(dst), whys


def _shown_size(v: dict) -> tuple[int, int]:
    """A video stream's size as it is shown: its pixels made square, width and height swapped when it is stored a
    quarter turn round."""
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    if (shape := pixel_shape(v)) != 1:
        w, h = int(w * shape / 2 + Fraction(1, 2)) * 2, int(h / 2 + 0.5) * 2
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


def conform_clips(clips: list[Path], probes: list[dict], dst: Path) -> list[float]:
    """Encode ``clips`` one after the other into ``dst`` (lossless FFV1, or `PLAIN_ENCODE` when one of them is brought to
    ordinary colours, and float PCM in Matroska) on the first clip's
    picture: its shown size (others scaled to fit and padded black), its frame rate (constant), pixel format and
    colour; every sound at 48 kHz in the first clip's channel layouts, a clip without sound as silence. Each clip lasts
    its own duration rounded to whole frames (its last frame held, its sound padded or cut to that length), so clips
    meet on frame boundaries and sound and picture stay in step. Returns each clip's length in seconds."""
    from ..hardware import mezzanine_encoder  # noqa: PLC0415
    from ..media import cfr_filter, fps_rational  # noqa: PLC0415

    seen = [sdr.described(video_stream(pr) or {}, c) for c, pr in zip(clips, probes)]
    v0 = seen[0]
    w, h = _shown_size(v0)
    rate = fps_rational(fps_of(v0))
    if not all(sdr.ordinary(v) for v in seen):
        w, h = w // 2 * 2, h // 2 * 2  # for H.264
    colour = output_colour(v0) if sdr.ordinary(v0) else sdr.ORDINARY
    # clips that are made plain are as large as a camera makes them: without loss they would fill a disk
    lossless = mezzanine_encoder("ffv1", "yuv420p").cargs if all(sdr.ordinary(v) for v in seen) else PLAIN_ENCODE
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
    graph, legs, lengths = [], [], []
    for i, (c, pr) in enumerate(zip(clips, probes)):
        frames = max(1, round(real_duration(pr, c)[0] * rate))
        d = float(frames / rate)
        lengths.append(d)
        graph.append(
            f"[{i}:v:0]{''.join(f'{x},' for x in plain_filters(seen[i]))}{cfr_filter(float(rate))}:start_time=0,"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:"
            f"out_color_matrix={colour.matrix}:out_range=tv,pad={w}:{h}:-1:-1,setsar=1,format=yuv420p,"
            f"tpad=stop_mode=clone:stop_duration={d},trim=end_frame={frames},setpts=PTS-STARTPTS[v{i}]"
        )
        legs.append(f"[v{i}]")
        for j in range(tracks):
            lay = _layout(voice[j])
            src = f"[{i}:a:{j}]" if audio_streams(pr) else f"anullsrc=r=48000:cl={lay}[s{i}_{j}];[s{i}_{j}]"
            graph.append(
                f"{src}{ON_FILE_CLOCK},aresample=48000,aformat=sample_rates=48000:channel_layouts={lay},apad,"
                f"atrim=end_sample={round(d * 48000)},asetpts=N/SR/TB[a{i}_{j}]"
            )
            legs.append(f"[a{i}_{j}]")
    outs = "".join(f"[a{j}]" for j in range(tracks))
    graph.append(f"{''.join(legs)}concat=n={len(clips)}:v=1:a={tracks}[v]{outs}")
    titles = [x for j, a in enumerate(voice) if (t := track_label(a)) for x in (f"-metadata:s:a:{j}", f"title={t}")]
    where, names = short_names(clips)
    cmd = ["ffmpeg", "-v", "error", "-y", *[x for n in names for x in ("-i", n)], "-filter_complex", ";".join(graph)]
    cmd += ["-map", "[v]", *[x for j in range(tracks) for x in ("-map", f"[a{j}]")], *lossless, *colour.args()]
    run([*cmd, *(["-c:a", "pcm_f32le", *titles] if tracks else []), dst.absolute()], cwd=where)
    return lengths


def _join_problem(dst: Path, probes: list[dict], seconds: float) -> str | None:
    """Check the file FFmpeg wrote against the plan, even when its frame count and total duration look right."""
    pr = open_recording(dst)
    picture, sound = video_stream(pr), audio_streams(pr)
    if not picture:
        return "the joined file has no picture"
    if len(sound) != max(len(audio_streams(p)) for p in probes):
        return "the joined file has the wrong number of sound tracks"
    frame = 1 / fps_of(video_stream(probes[0]) or {})
    lengths = stream_durations(pr, dst, seconds, frame)
    for i, stream in enumerate([picture, *sound]):
        name = f"sound track {i}" if i else "picture"
        if (actual := lengths.get(stream["index"])) is None:
            return f"could not check the length of the joined {name}"
        tolerance = frame
        if i:
            # Matroska rounds packet start and duration to milliseconds. A copied AAC track can
            # include one encoder priming packet at the start of the file.
            tolerance = 2 * float(Fraction(stream["time_base"]))
            if stream.get("codec_name") == "aac":
                tolerance += 1024 / int(stream["sample_rate"])
        if abs(actual - seconds) > tolerance:
            return f"the joined {name} lasts {actual:.3f} s, expected {seconds:.3f} s"
    return None


def join_clips(ctx: Ctx, clips: list[Path], probes: list[dict] | None = None) -> tuple[Path, list[dict]]:
    """``clips`` one after the other in one file, and where each lies in it (``{file, t0, t1}``). Clips of one format
    are joined with their streams copied; when any differs (size, timing, codecs, sound format, no sound) or has to be
    made plain (`plain_filters`) they are conformed to the first clip and encoded instead (``conform_clips``)."""
    probes = probes or [open_recording(c) for c in clips]
    first = _format_of(probes[0])
    differ = {}
    if None in first["time base"] or None in first["start time"]:
        differ[clips[0].name] = ["unknown timing"]
    for c, pr in zip(clips[1:], probes[1:]):
        if bad := [k for k, v in _format_of(pr).items() if v != first[k]]:
            differ[c.name] = bad
    differ |= {c.name: ["not plain to read"] for c, pr in zip(clips, probes) if plain_filters(video_stream(pr) or {})}
    lengths = [real_duration(pr, c) for c, pr in zip(clips, probes)]
    differ |= {c.name: ["cut off"] for c, (_s, cut_off) in zip(clips, lengths) if cut_off}  # no end to join the next to
    out_dir = ctx.w(CLIPS_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    if differ:
        why = "; ".join(f"{n}: {', '.join(bad)}" for n, bad in differ.items())
    else:
        dst = out_dir / f"joined{clips[0].suffix.lower()}"
        durations = [seconds for seconds, _ in lengths]
        _copy_clips(clips, durations, dst)
        why = _join_problem(dst, probes, sum(durations))
        if not why:
            return dst, clip_spans(clips, durations)
        dst.unlink()
    log(f"ingest: fitting all clips to {clips[0].name} ({why})")
    dst = out_dir / "joined.mkv"
    durations = conform_clips(clips, probes, dst)
    if problem := _join_problem(dst, probes, sum(durations)):
        raise StageFailed(problem, kind="bad_input", fix="check that each clip plays to the end and export it again")
    return dst, clip_spans(clips, durations)


def _copy_clips(clips: list[Path], durations: list[float], dst: Path) -> None:
    listing = dst.with_name("clips.txt")
    with listing.open("w", encoding="utf-8") as f:
        for c, seconds in zip(clips, durations):
            name = str(c.resolve()).replace("'", "'\\''")
            f.write(f"file '{name}'\nduration {seconds:.6f}\n")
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
            dst,
        ]
    )


def clip_spans(clips: list[Path], lengths: list[float]) -> list[dict]:
    """Where each clip lies in the joined file (``{file, t0, t1}``, seconds), given each clip's length in it."""
    spans, t = [], 0.0
    for c, d in zip(clips, lengths):
        spans.append({"file": c.name, "t0": round(t, 6), "t1": round(t + d, 6)})
        t += d
    log(f"ingest: joined {len(clips)} clips ({', '.join(c.name for c in clips)})")
    return spans


def _selected_rushes(ctx: Ctx, saved: sources.Selection) -> tuple[Path, Path | None, dict[str, Path | None]]:
    return saved.files("main")[0], saved.one("cam"), broll_files(ctx, saved.files("broll"))


def choose_rushes(ctx: Ctx, files: list[Path]) -> tuple[Path, Path | None, dict[str, Path | None]]:
    """``(main, cam, brolls)`` of the take's media ``files``: the main rush, the camera rush (or None) and the B-roll
    inserts' files. Raises ``StageFailed`` when the take has no usable main rush. The render size (``rushes.canvas``)
    reads the same main rush, so it is chosen here only."""
    if saved := sources.read(ctx.take):
        return _selected_rushes(ctx, saved)
    videos = [f for f in files if f.suffix.lower() in VIDEO_EXT]
    if not videos:
        raise StageFailed(
            f"no video files in the take folder (looked for {', '.join(sorted(VIDEO_EXT))})",
            fix="put the take's video file in the take folder",
            detail="Add a video file to the project folder.",
        )
    brolls = broll_files(ctx, videos)
    inserts = {f for f in brolls.values() if f is not None}
    videos = [v for v in videos if v not in inserts]  # a B-roll is never the main or the camera rush
    if not videos:
        raise StageFailed(
            f"every video in the take folder is a B-roll insert ({', '.join(sorted(f.name for f in inserts))})",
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


def _track(ctx: Ctx, name: str, src_streams: list[dict], selected: int | None) -> dict:
    choice = choose_audio_track(src_streams, selected if selected is not None else ctx.p("ingest.audio_track", "auto"))
    track = choice.index
    if selected is not None:
        choice.reason = f"saved voice track for {name}"
    record = choice.record(Path(name))
    if selected is not None:
        record.pop("override_key")
    log(f"ingest: audio track {track} of {name} ('{choice.title or 'untitled'}'): {choice.reason}")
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
        ev.considering(f"track: which audio stream of {name} is the voice", cands, crit, scores)
        ev.decided(
            f"track: audio stream {track} ('{choice.title or 'untitled'}') is the voice",
            choice.reason,
            chosen={"index": track, "title": choice.title},
            decision_id=record["decision_id"],
            candidates=cands,
            criteria=crit,
            scores=scores,
            rejected=[c for c in cands if c["index"] != track],
            confidence=1.0 if choice.mode != "auto" else (0.9 if max(scores) > 0 else 0.4),
        )
    return record


def _voice_track(
    ctx: Ctx,
    info: dict,
    src_audio: Path,
    src_streams: list[dict],
    *,
    name: str | None = None,
    clips: list[Path] | None = None,
    probes: dict[Path, dict] | None = None,
) -> None:
    """Write the voice on each original file's clock. Only automatic folder discovery uses one choice for a join."""
    name = name or src_audio.name
    selected = {r["file"]: r["audio_track"] for r in info.get("sources", [])}
    if not clips or not selected:
        info["audio_track"] = _track(ctx, name, src_streams, selected.get(name))
    if not clips:
        _sound_of(src_audio, info["audio_track"]["index"], ctx.w("voice.wav"))
        return
    # each clip on its own clock, for exactly as long as the joined file plays it: the sound of a clip is mostly some
    # milliseconds shorter or longer than its picture, and joined back to back those add up (#1145)
    lengths = [round(float(c["t1"]) * 48000) - round(float(c["t0"]) * 48000) for c in info["clips"]]
    with wav.writer(ctx.w("voice.wav"), 48000, 1, sum(lengths)) as voice:
        one = ctx.w(CLIPS_DIR) / "voice.wav"
        for path, length in zip(clips, lengths, strict=True):
            heard = 0
            streams = audio_streams(probes[path] if probes else open_recording(path))
            track = selected[path.name] if selected else info["audio_track"]["index"]
            if selected and track is not None:
                _track(ctx, path.name, streams, track)
            if track is not None and len(streams) > track:
                heard = min(length, _sound_of(path, track, one))
                for block in sf.blocks(one, frames=heard, blocksize=1 << 20, dtype="float32"):
                    voice.write(block)
            # Pad a short track, never a short read. The writer checks the total.
            for n in range(length - heard, 0, -(1 << 20)):
                voice.write(np.zeros(min(n, 1 << 20), np.float32))
        one.unlink(missing_ok=True)


def _sound_of(path: Path, track: int, dst: Path) -> int:
    """Write one audio stream on the storyboard clock and return its frame count."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", path, "-map", f"0:a:{track}", "-af", voice_filter()]
    run([*cmd, "-ac", "1", "-ar", "48000", *wav.FLOAT_WAV, dst], capture_output=True)
    return wav.check(dst)


@stage(
    "ingest",
    version=2,
    reads=["ingest", "rushes", "broll.enabled", "broll.inserts", "broll.library", "generate", "llm.provider", "render.fps"],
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
    files, saved = _files(ctx.take)
    bad = _outside(files, ctx.take)
    if bad:
        raise StageFailed(
            f"agent session: {', '.join(f.name for f in bad)} resolves to a file outside the take folder",
            kind="usage",
            fix="copy the media into the take folder instead of linking to it, or run the take yourself without the agent",
            detail="Copy the linked recordings into the project folder.",
        )
    if saved:
        main, cam, brolls = _selected_rushes(ctx, saved)
        clips, ext_audio = saved.files("main"), saved.one("audio")
    else:
        main, cam, brolls = choose_rushes(ctx, files)
        inserts = {f for f in brolls.values() if f is not None}
        clips = clip_files(ctx, [f for f in files if f.suffix.lower() in VIDEO_EXT and f not in inserts])
        if clips and (ctx.p("ingest.cam") or ctx.p("ingest.audio")):
            raise StageFailed(
                "ingest.clips cannot be used with a separate camera or audio file (ingest.cam, ingest.audio)",
                kind="usage",
                fix="leave ingest.cam and ingest.audio empty, or record each clip with its own sound",
                detail="Use either several clips or a separate camera or sound recording.",
            )
        aud_pat = ctx.p("ingest.audio")
        ext_audio = pick([f for f in files if f not in inserts], aud_pat, {main, cam}) if aud_pat else None
    original = saved.probes() if saved else {}
    spans: list[dict] = []
    if len(clips) > 1:
        main, spans = join_clips(ctx, clips, [original[c] for c in clips] if saved else None)
    pr = original.get(main) or open_recording(main)
    if video_stream(pr) is None:
        raise StageFailed(
            f"{main.name} has no picture, only sound",
            kind="bad_input",
            fix="put the video file in the take folder; a sound recording beside it is named with ingest.audio",
            detail="Check that the main recording plays and shows a picture.",
        )
    if one_picture(main):
        raise StageFailed(
            f"{main.name} has only one picture: there is nothing to edit",
            kind="bad_input",
            fix="use a recording that moves",
            detail="The recording is a single picture.",
        )
    probes = {"main": pr} | ({"cam": original.get(cam) or open_recording(cam)} if cam else {})
    picks = {"main": main} | ({"cam": cam} if cam else {})
    originals: dict[str, str] = {}
    notes: list[str] = []
    for role in [] if spans else list(probes):  # joined clips are plain already
        src = picks[role]
        picks[role], probes[role], why = plain_copy(ctx, src, probes[role], role)
        if why:
            originals[role] = src.name
            notes.append(tell(ctx, src.name, why))
    name, own = main.name, main
    main, cam, pr = picks["main"], picks.get("cam"), probes["main"]
    vs, aud = video_stream(pr) or {}, audio_streams(pr)
    seconds = real_duration(pr, main)[0]
    if seconds < MIN_TAKE_S:
        raise StageFailed(
            f"{name} is only {seconds:.2f} s long: there is nothing to edit",
            kind="bad_input",
            fix=f"use a recording of at least {MIN_TAKE_S:g} s",
            detail="The recording is too short to edit.",
        )
    info: dict = {
        "main": str(main),
        "cam": str(cam) if cam else None,
        "audio_file": str(ext_audio) if ext_audio else None,
        "duration": seconds,
        "width": vs.get("width"),
        "height": vs.get("height"),
        "fps": fps_of(vs),
        "codec": vs.get("codec_name"),
        "rotation": int((vs.get("tags") or {}).get("rotate", 0) or 0),
        "audio_streams": len(aud),
        "offsets": {},
        "warnings": notes,
    }
    if saved:
        info["sources"] = saved.rows
    if originals:
        info["originals"] = originals
    for c in clips if len(clips) > 1 else []:
        clip_pr = original.get(c) or open_recording(c)
        if why := told(video_stream(clip_pr) or {}, clip_pr, *real_duration(clip_pr, c)):
            notes.append(tell(ctx, c.name, why))
    if "main" in originals:  # who looks for the recording behind the edit finds it as it finds the clips of a joined one
        clips, spans = [own], [{"file": name, "t0": 0.0, "t1": round(seconds, 6)}]
    if spans:
        info["clips"] = spans
        info["clip_files"] = [str(c) for c in clips]  # where each lies: its source file is beside it (rushes.footage)
    if brolls:
        info["broll"] = {}
        inserts_cfg = ctx.p("broll.inserts") or {}
        for insert_name, f in brolls.items():
            made = None
            if f is None and not _storyboard_waits(ctx):
                size, rate = (int(info["width"]), int(info["height"])), float(ctx.p("render.fps") or info["fps"])
                f, made = generate_insert(ctx, insert_name, inserts_cfg.get(insert_name) or {}, size, rate)
            if f is None:
                wanted = str((inserts_cfg.get(insert_name) or {}).get("generate") or "").strip()
                msg = (
                    f"broll insert {insert_name!r}: no clip could be generated (see the generate notices above); it is left out"
                    if wanted
                    else f"broll insert {insert_name!r}: no video matches its file glob; it is left out"
                )
                info["warnings"].append(msg)
                log("ingest: WARNING: " + msg)
                continue
            info["broll"][insert_name] = broll_info(f)
            if made:
                info["broll"][insert_name]["generated"] = made
            b = info["broll"][insert_name]
            log(
                f"ingest: broll {insert_name}={f.name} {b['width']}x{b['height']}@{b['fps']:.2f} {b['duration']:.1f}s"
                + (" (its audio is muted)" if b["has_audio"] else " (no audio)")
            )
    # Variable frame rate (phone footage): recorded here; the conform to CFR at the average rate (info["fps"]) happens
    # at the first decode that needs frames (media.cfr_filter), and every piece's frame maths uses that rate.
    vfr, ev = detect_vfr(main, vs)
    info["vfr"] = vfr
    info["frame_rate_probe"] = ev
    if vfr:
        msg = (
            f"{name} has a variable frame rate (container {ev['r_frame_rate']} fps, average {ev['avg_frame_rate']} fps,"
            f" frame duration spread {ev['duration_spread']:.0%}); conformed to constant {info['fps']:.3f} fps"
        )
        info["warnings"].append(msg)
        log("ingest: WARNING: " + msg)
    streams = aud
    if ext_audio:
        external = original.get(ext_audio) or open_recording(ext_audio)
        streams = audio_streams(external)
        if not streams:
            raise StageFailed(f"{ext_audio.name} has no audio stream", detail="Choose a file with an audio track.")
        check_sound_length(real_duration(external, ext_audio)[0], picture_end(pr, main) or seconds, ext_audio)
    if streams:
        _voice_track(
            ctx,
            info,
            ext_audio or own,
            streams,
            name=None if ext_audio else name,
            clips=clips if len(clips) > 1 else None,
            probes=original,
        )
    else:  # no sound track at all: silence as long as the picture, so the take is edited like a silent one
        message = f"{name} has no sound track: it is edited as a silent video."
        log(f"ingest: {message} (a separate recording: set [ingest] audio)")
        ctx.events.notice("notice", message, fix="to use a separate sound recording, set [ingest] audio")
        duration = f"{info['duration']:.6f}"
        silence = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", duration]
        run(["ffmpeg", "-v", "error", "-y", *silence, *wav.FLOAT_WAV, ctx.w("voice.wav")])
        wav.check(ctx.w("voice.wav"), round(float(duration) * 48000))
    log(
        f"ingest: main={name} {info['width']}x{info['height']}@{info['fps']:.2f} {info['duration']:.1f}s"
        + (f" cam={originals.get('cam', cam.name)}" if cam else "")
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
            if not audio_streams(open_recording(f)):
                info["offsets"][role] = 0.0
                log(f"ingest: {role} has no audio; offset 0 assumed")
                continue
            tmp = ctx.w(f"{role}_audio.wav")
            track = sources.sync_audio(info, role, ctx.w("voice.wav")).get("audio_track", 0)
            run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    f,
                    "-map",
                    f"0:a:{track}",
                    "-af",
                    ON_FILE_CLOCK,
                    "-ac",
                    "1",
                    "-ar",
                    "8000",
                    "-t",
                    "180",
                    "-c:a",
                    "pcm_f32le",
                    tmp,
                ]
            )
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
    info["video_delays"] = video_delays(ctx, main, cam, float(info["fps"]), info)
    for message in hold_short_pictures(info, {role: (p, Path(str(info[role]))) for role, p in probes.items()}):
        ctx.events.notice("warning", message)
    write_artifact(ctx.w("ingest.json"), "ingest", info)


SEEN_S = 0.5  # a shorter freeze at the very end is no news: most recorders stop sound and picture a few frames apart


def hold_short_pictures(info: dict, probes: dict[str, tuple[dict, Path]]) -> list[str]:
    """Record where each picture rush's video ends (``picture_end``, rush seconds). A picture that stops before the
    take's sound does (a final line spoken after the last video frame) has its last frame held to the take's end by
    every picture read (``timeline.video_tail_clone_frames``); say so, so the freeze is never a surprise. Returns what is
    worth telling the user while the run goes on: a freeze of ``SEEN_S`` or longer."""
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
