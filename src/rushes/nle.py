"""The layered timeline (rushes#414): every decision of a finished run on its own track, for finishing in an NLE.

``build`` reads a run folder's records (no render, no model) into one frame-exact model in master time:

- ``V1 cut``: the kept pieces of the source (``work/edl.json``), plus a joined intro; the camera moves
  (``work/moves.json``) ride on these clips as scale/centre keyframes (``keyframes``).
- ``V2 B-roll``, ``V3 inserts`` (camera picture-in-picture, layouts), ``V4 graphics`` (graphics, cards, chapter strip):
  the rendered overlay clips each stage registered (``work/overlays/*.json``) at their frames, box and alpha fades.
  Overlapping clips of one family spill onto a second track of that family (``V2 B-roll 2``).
- ``Captions``: the cues of ``out/captions.srt`` (master time) as text clips, the same file as a sidecar.
- ``A1 voice``: the processed voice (``work/voice_bus.wav``), else the source audio of the cut.
- ``A2 music``: each music run of ``work/audio.json`` with its fades (looped beds as back-to-back clips), or the
  explicit ``audio.music`` bed.
- ``A3 SFX``: each placed sound of ``work/sfx.json`` at its frame, with its gain.

Writers: ``otio_json`` (OpenTimelineIO's own JSON, written directly so no dependency is needed: OpenTimelineIO,
Resolve and Kdenlive read it) and ``xmeml`` (Final Cut Pro 7 XML, version 5, written from the public format
description: Premiere Pro and Resolve import it; keyframed Basic Motion for moves, Opacity and Audio Levels keyframes
for fades) and ``fcpxml`` (FCPXML 1.9 for Final Cut Pro, from Apple's public format description: the cut as the
primary storyline, every other track a lane of connected clips, captions as caption elements). ``export_zip`` packs
the requested timelines with every media file under ``media/`` (relative paths) and the caption
sidecar. What each format keeps is listed in docs/how-to/nle-export.md.

Invariants:
- The available media and source offsets survive the handoff. Test: tests/test_nle_handoff.py::test_holds_dissolves_markers_titles_links_and_handles
- Delayed picture holds the last recorded frame without moving sound. Test: tests/test_nle_handoff.py::test_delayed_picture_holds_the_last_recorded_frame
- A picture hold continues the fade. Test: tests/test_nle_handoff.py::test_fade_continues_across_the_picture_hold
- A shot has one reason marker at its start even when held. Test: tests/test_nle_handoff.py::test_shot_reason_stays_at_the_start_even_when_held
- A move maps a source point to the same pixel as the render. Test: tests/test_nle_handoff.py::test_rates_and_vertical_camera_math
- Music gain follows the mix across speech and overlapping sections. Test: tests/test_nle_handoff.py::test_music_levels_follow_the_speech_in_all_writers
- Both Resolve files use the same portable media. Test: tests/test_nle_handoff.py::test_caption_alpha_and_portable_resolve_archive
- Delivery holds, bumpers and overlapping beds retain master frames across formats. Test: tests/test_nle_export.py::test_finished_master_round_trip
- Intro and outro fit inside the canvas at their own aspect ratio. Test: tests/test_nle_handoff.py::test_bumpers_fit_even_when_the_main_picture_is_cropped
- A removed word gets a marker at the sound join in master time. Test: tests/test_nle_handoff.py::test_word_cuts_at_the_join_in_all_writers
- A word removed by hand gets one marker, including at either end. Test: tests/test_nle_handoff.py::test_manual_word_cut_has_one_marker
- Restored footage keeps word markers at the sound joins. Test: tests/test_nle_handoff.py::test_word_markers_follow_the_joins_with_restored_spans
- An uncertain word cut gets a warning instead of a marker. Test: tests/test_nle_handoff.py::test_repeated_word_join_warns_without_guessing
- Offline media keep relative relink targets. Test: tests/test_nle_export.py::test_missing_media_stays_relative
- Every clip sits at the frame the plan gives it (master time), and a re-read gives the plan's clip counts back. Test: tests/test_nle_export.py::test_otio_round_trip_matches_the_plan
- In FCPXML every connected clip sits at its plan frame through its parent's local time, on a frame boundary. Test: tests/test_nle_export.py::test_fcp_zip_fcpxml_round_trip_with_relative_media
- A recording's location, device and time data never goes into the zip. Test: tests/test_source_tags.py::test_the_recordings_in_an_nle_zip_are_cleaned_without_a_new_encode
- A restricted project (a scan drop, a redaction) is never exported: the files point at the original media. Test: tests/test_nle_export.py::test_a_restricted_project_is_not_exported
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING, Callable
from xml.sax.saxutils import escape

from .artifacts import read_artifact
from .contract import RushesError
from .footage import owed
from .media import fps_rational, picture_end, probe, probe_media, source_frame
from .nle_limits import FORMATS, guide
from .source_tags import carries_source_tags, clean_copy
from .timeline import edited_words, from_dicts, heard, master_chapters, master_offset_s, output_fps, runs, video_offset_s
from .util import put_in_place

if TYPE_CHECKING:
    from .pipeline import Ctx

LAYERED = "timeline-layered.otio"  # out/: written by the render with render.export_timeline = "layered"
# overlay owner -> (track order, family name); unknown owners are graphics
FAMILIES = {"broll": (2, "B-roll"), "camoverlay": (3, "inserts"), "layout": (3, "inserts")}
GRAPHICS = (4, "graphics")


@dataclass(frozen=True)
class Marker:
    frame: int
    text: str
    chapter: bool = False


@dataclass
class Clip:
    name: str
    media: str | None  # file path; None: a text clip (caption)
    start: int  # record frame, master time
    frames: int
    src_in: int = 0  # first frame used of the media
    meta: dict = field(default_factory=dict)
    fade_in: int = 0  # frames
    fade_out: int = 0
    gain_db: float = 0.0
    keyframes: list[tuple[int, float, float, float]] = field(default_factory=list)  # (clip frame, scale, cx, cy)
    box: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)  # x, y, w, h of the frame

    speed: float = 1.0
    volume: list[tuple[int, float]] = field(default_factory=list)  # local frame, absolute dB before fades
    dissolve: int = 0  # frames on each side of the incoming cut
    available: int = 0  # full source length, including unused frames
    fit: float = 1.0  # scale from native pixels to canvas
    extent: tuple[float, float] = (1.0, 1.0)  # fitted dimensions in canvas units
    fade_span: tuple[int, int] | None = None  # master frames of the edit for picture fades

    @property
    def end(self) -> int:
        return self.start + self.frames


@dataclass
class Track:
    name: str
    kind: str  # video, audio, caption
    clips: list[Clip] = field(default_factory=list)
    enabled: bool = True


@dataclass
class Layered:
    fps: float
    width: int
    height: int
    tracks: list[Track]
    captions: Path | None = None  # the SRT sidecar
    notes: list[str] = field(default_factory=list)

    markers: list[Marker] = field(default_factory=list)
    lengths: dict[str, int] = field(default_factory=dict)
    sample_rate: int = 48000
    caption_picture: Path | None = None

    @property
    def frames(self) -> int:
        return max((c.end for t in self.tracks for c in t.clips), default=0)

    def media(self) -> list[str]:
        return list(dict.fromkeys(c.media for t in self.tracks for c in t.clips if c.media))


def _read(ctx: Ctx, name: str, schema: str | None = None) -> dict:
    p = ctx.w(name)
    if not p.exists():
        return {}
    return read_artifact(p, schema or name.removesuffix(".json")) or {}


def _lanes(clips: list[Clip], order: int, family: str, kind: str = "video") -> list[Track]:
    """Clips of one family on as few tracks as hold them without overlap (first fit, in start order)."""
    tracks: list[Track] = []
    for c in sorted(clips, key=lambda c: (c.start, c.name)):
        lane = next((t for t in tracks if t.clips[-1].end <= c.start), None)
        if lane is None:
            n = len(tracks) + 1
            lane = Track(f"{'A' if kind == 'audio' else 'V'}{order} {family}{'' if n == 1 else f' {n}'}", kind)
            tracks.append(lane)
        lane.clips.append(c)
    return tracks


def _picture_ends(ing: dict, fps: float, notes: list[str]) -> dict[str, int]:
    ends = {}
    for role in ("main", "cam"):
        if not (path := ing.get(role)):
            continue
        end = (ing.get("picture_end") or {}).get(role)
        if end is None and video_offset_s(ing, role) <= 0 and ing.get("duration"):
            continue
        if end is None:
            try:
                end = picture_end(probe_media(path), path)
            except (OSError, ValueError, subprocess.CalledProcessError):
                pass
        if end and (frames := round(end * fps)) > 0:
            ends[path] = frames
        else:
            notes.append(f"Rushes could not check the last frame of {Path(path).name}, so it left the picture cuts unchanged.")
    return ends


def _hold_tail(clips: list[Clip], ends: dict[str, int]) -> list[Clip]:
    out = []
    for c in clips:
        if not c.media or not (end := ends.get(c.media)):
            out.append(c)
            continue
        c.available = end
        left = end - c.src_in
        if left > 0 and round(c.frames * c.speed) <= left:
            out.append(c)
            continue
        moving = math.floor(left / c.speed) if left > 0 else 0
        if moving:
            out.append(replace(c, frames=moving))
        out.append(
            replace(
                c,
                start=c.start + moving,
                frames=c.frames - moving,
                src_in=end - 1,
                speed=0,
                keyframes=[],
                meta=c.meta | {"hold": "picture"},
            )
        )
    return out


def _cut(ctx: Ctx, edl: dict, ing: dict, fps: float, off: int, ends: dict[str, int]) -> list[Clip]:
    from .holds import split  # noqa: PLC0415

    out = []
    for i, p in enumerate(from_dicts(edl["pieces"], fps)):
        src = str(ing.get(p.rush) or ing["main"])
        meta = {"piece": i, "rush": p.rush, "src0": p.src0, "src1": p.src1} | ({"copy": True} if p.copy else {})
        row = edl["pieces"][i]
        meta.update({k: row[k] for k in ("reason", "split", "loud") if k in row})
        meta["link"] = f"piece-{i}"
        speed = float(row.get("speed", 1))
        start = source_frame(p.src0, video_offset_s(ing, p.rush), fps)
        for k, frame, count, frozen in split(start, p.frames, p.held(p.rush)):
            source = start + round((frame - start) * speed)
            out.append(
                Clip(
                    Path(src).name,
                    src,
                    off + p.f0 + k,
                    count,
                    source,
                    meta | ({"hold": "picture"} if frozen else {}),
                    speed=0 if frozen else speed,
                )
            )
    out = _hold_tail(out, ends)
    intro, intro_file = edl.get("intro") or {}, str(ctx.p("render.intro") or "")
    if intro_file and intro.get("place") == "after_hook":
        f = str(Path(intro_file).expanduser())
        out.append(Clip(Path(f).name, f, off + int(intro["at_frame"]), int(intro["frames"]), 0, {"intro": "after_hook"}))
    elif intro_file and off:  # an intro joined in front: the master offset is its length
        f = str(Path(intro_file).expanduser())
        out.append(Clip(Path(f).name, f, 0, off, 0, {"intro": "start"}))
    return sorted(out, key=lambda c: c.start)


def _moves(ctx: Ctx, cut: list[Clip], off: int) -> int:
    """Sample each camera move onto the V1 clips it spans as (clip frame, scale, centre x, centre y) keyframes."""
    from .render.moves_io import load_segments  # noqa: PLC0415
    from .stages.render import load_framing  # noqa: PLC0415

    segs = load_segments(ctx)
    framing = load_framing(ctx)
    if segs or framing:
        from .render.camera import sample  # noqa: PLC0415

        total = max(c.end for c in cut) - off
        scale, x, y = sample(segs, total)
        if not ctx.o("master.json").exists():  # the unrendered plan still has its requested centres
            for seg in segs:
                for f in range(max(0, seg.f0), min(total, seg.f1)):
                    scale[f], x[f], y[f] = seg.at(f)
        active = {f for seg in segs for f in range(seg.f0 - 1, seg.f1 + 1)}
        # The render moves the fitted canvas aside for type after zooming the source.
        aside = {}
        if framing:
            from .bigtype.place import WHOLE, View, between, glide  # noqa: PLC0415

            for g in framing:
                active.update(range(g.f0 - 1, g.f1 + 1))
                for f in range(g.f0, g.f1):
                    aside[f] = between(WHOLE, View(g.x, g.y, g.s), glide(f, g.scene0, g.scene1, g.lead, g.tail))
        for c in cut:
            if "piece" in c.meta:
                for f in range(c.start - off, c.end - off):
                    if f in active:
                        zoom, cx, cy = scale[f], x[f], y[f]
                        if v := aside.get(f):
                            cx += (v.x + 0.5 / v.s - 0.5) / (zoom * c.extent[0])
                            cy += (v.y + 0.5 / v.s - 0.5) / (zoom * c.extent[1])
                            zoom *= v.s
                        c.keyframes.append((f + off - c.start, zoom, cx, cy))
    return len(segs)


def _words(row: dict) -> str:
    params = row.get("params") or row
    return "\n".join(
        str(params[k])
        for k in ("title", "subtitle", "text", "name", "label", "quote", "byline", "body")
        if isinstance(params.get(k), str) and params[k]
    )


def _overlay_details(ctx: Ctx) -> dict:
    details = {}
    for file, key in (("graphics", "cues"), ("broll", "spans"), ("cards", "cards"), ("layout", "appearances")):
        for row in _read(ctx, file + ".json").get(key) or []:
            info = {k: row[k] for k in ("reason", "speed", "overrun", "clip_f0", "transition") if k in row}
            if file in ("graphics", "cards") and (text := _words(row)):
                info["text"] = text
            details[row.get("overlay") or row.get("id")] = info
    for group in _read(ctx, "type.json").get("groups") or []:
        info = details.setdefault(group.get("scene"), {})
        line = " ".join(w["text"] for w in group["words"])
        info["text"] = (info.get("text", "") + "\n" + line).strip()
    return details


def _overlays(ctx: Ctx, fps: float, off: int) -> list[Track]:
    from . import overlays as overlays_mod  # noqa: PLC0415

    details = _overlay_details(ctx)
    layers = []
    for o in overlays_mod.composited(overlays_mod.load(ctx)):
        if not o.get("clip"):
            o = o | {"clip": str(ctx.w("missing") / (Path(o["id"]).name + ".mov"))}
        path = Path(o["clip"])
        # An older manifest can point into a run folder that was moved.
        if not path.is_file() and "work" in path.parts:
            suffix = path.parts[len(path.parts) - path.parts[::-1].index("work") :]
            if ".." not in suffix and (here := ctx.work.joinpath(*suffix)).is_file():
                path = here
        f0, f1 = round(float(o["out0"]) * fps), round(float(o["out1"]) * fps)
        fade = o.get("fade") or {}
        b = o.get("box") or {}
        meta = {k: o[k] for k in ("id", "kind", "owner", "z", "reason", "style", "layer") if o.get(k) is not None}
        meta.update(details.get(o["id"], {}))
        if text := _words(o):
            meta["text"] = text
        if fade.get("ease"):
            meta["ease"] = fade["ease"]
        clip = Clip(
            path.name,
            str(path),
            off + f0,
            f1 - f0,
            0,
            meta,
            fade_in=round(float(fade.get("in", 0)) * fps),
            fade_out=round(float(fade.get("out", 0)) * fps),
            box=(float(b.get("x", 0)), float(b.get("y", 0)), float(b.get("w", 1)), float(b.get("h", 1))),
        )
        if clip.frames > 0:
            layers.append(clip)
    # Preserve the compositor's stacking order even when two clips start in reverse order.
    tracks: list[Track] = []
    for c in sorted(layers, key=lambda c: (c.meta.get("z", 0), c.meta["id"])):
        order, family = FAMILIES.get(c.meta.get("owner"), GRAPHICS)
        prefix = f"V{order} {family}"
        last = max((i for i, t in enumerate(tracks) if any(x.start < c.end and c.start < x.end for x in t.clips)), default=-1)
        lane = next((t for t in tracks[last + 1 :] if t.name.startswith(prefix)), None)
        if lane is None:
            n = sum(t.name.startswith(prefix) for t in tracks) + 1
            lane = Track(prefix if n == 1 else f"{prefix} {n}", "video")
            tracks.append(lane)
        lane.clips.append(c)
        lane.clips.sort(key=lambda x: x.start)
    return tracks


def _captions(ctx: Ctx, fps: float, off: int) -> tuple[Track | None, Path | None]:
    srt = ctx.o("captions.srt")
    if not srt.exists():
        cues = _read(ctx, "captions.json").get("cues") or []
        clips = [
            Clip(
                f"caption {i}",
                None,
                off + round(q["t0"] * fps),
                round(q["t1"] * fps) - round(q["t0"] * fps),
                meta={"text": q["text"]},
            )
            for i, q in enumerate(cues, 1)
            if q.get("text")
        ]
        return (Track("Captions", "caption", clips) if clips else None), None
    import pysubs2  # noqa: PLC0415

    t = Track("Captions", "caption")
    for i, ev in enumerate(pysubs2.load(str(srt))):
        f0, f1 = round(ev.start / 1000 * fps), round(ev.end / 1000 * fps)
        if f1 > f0:
            t.clips.append(Clip(f"caption {i + 1}", None, f0, f1 - f0, 0, {"text": ev.plaintext}))
    return t, srt


def _audio_frames(path: Path, fps: float) -> int | None:
    try:
        import soundfile as sf  # noqa: PLC0415

        info = sf.info(str(path))
    except Exception:  # noqa: BLE001 - an unreadable file is placed once, not looped
        return None
    return max(1, int(info.frames * fps // info.samplerate))


def _looped(name: str, path: Path, start: int, frames: int, fps: float, meta: dict, skip_s: float = 0.0) -> list[Clip]:
    """A bed of ``frames`` from a file that may be shorter: back-to-back clips of the file, as the mix loops it. The first
    one starts ``skip_s`` into the file."""
    n = _audio_frames(path, fps)
    skip = round(skip_s * fps) % n if n else 0
    n = n or frames
    out, at = [], 0
    while at < frames:
        k = min(n - skip, frames - at)
        out.append(Clip(name, str(path), start + at, k, skip, meta | {"loop": len(out)} if len(out) else dict(meta)))
        at, skip = at + k, 0
    return out


def _music(ctx: Ctx, edl: dict, fps: float, off: int, assets: dict) -> list[Clip]:
    aj = _read(ctx, "audio.json")
    stages = aj.get("stages") or {}
    runtime = round((float(edl["runtime"]) + float((stages.get("tail") or {}).get("s", 0))) * fps)
    sound = aj.get("sound") or {}
    own = stages.get("music") or {}
    levels = (sound.get("levels") or {}).get("music") or {}
    explicit = ctx.p("audio.music") and not (sound.get("asked") or {}).get("music")
    if own or explicit:
        path = Path(str(ctx.p("audio.music") or own.get("file"))).expanduser()
        if aj.get("music_bed") and ctx.w("music_bed.wav").is_file():
            path = ctx.w("music_bed.wav")
        elif aj.get("generated_music"):
            path = next(ctx.w("generate").rglob(path.name), path)
        skip = 0 if path == ctx.w("music_bed.wav") else (aj.get("music_bed") or {}).get("start_s", 0)
        if not own:
            # The simple mix uses a compressor on top of this fixed level.
            own = {"gain_db": -float(ctx.p("audio.music_duck_db", 18))}
        run = {"track": str(path), "t0": 0, "t1": runtime / fps, "start_s": skip, **own}
        fades = []
        if fade := own.get("fade_out"):
            fades.append({"kind": "out", "t0": fade[0], "t1": fade[1]})
        levels = own | {"runs": [run], "fades": fades}
    fades = levels.get("fades") or []
    files = {a["id"]: Path(a["file"]).name for a in sound.get("assets") or [] if a.get("file")}
    out = []
    for r in levels.get("runs") or []:
        if not r.get("track"):
            continue
        a = assets.get(str(r["track"]))
        path = (
            Path(r["track"])
            if own or explicit
            else a.path
            if a
            else ctx.w("missing") / files.get(r["track"], Path(r["track"]).name)
        )
        f0, f1 = round(float(r["t0"]) * fps), round(float(r["t1"]) * fps)
        skip = float(r.get("start_s") or 0)
        if r.get("bpm") and "beat_at" in r:
            skip = (r["beat0"] - (r["beat_at"] - r["t0"])) % (60 / r["bpm"])
        meta = {"bed": "audio.music"} if own or explicit else {"track": r["track"]}
        clips = _looped(path.name, path, off + f0, f1 - f0, fps, meta, skip)
        if not clips:
            continue
        for c in clips:
            c.gain_db = float(r.get("gain_db") or 0.0)
        for fd in fades:  # a run starts where its fade (or crossfade) in starts and ends where its fade out ends
            g0, g1 = round(float(fd["t0"]) * fps), round(float(fd["t1"]) * fps)
            if fd["kind"] in ("in", "crossfade") and abs(g0 - f0) <= 1:
                if g0 == 0 and fd["kind"] == "in":
                    clips[0].meta["head_fade"] = True
                clips[0].fade_in = min(clips[0].frames, max(clips[0].fade_in, g1 - f0))
            if (fd["kind"] == "crossfade" and abs(g1 - f1) <= 1) or (fd["kind"] == "out" and f0 < g0 < f1):
                if g1 == runtime and fd["kind"] == "out":
                    clips[-1].meta["tail_fade"] = True
                clips[-1].fade_out = min(clips[-1].frames, max(clips[-1].fade_out, f1 - g0))
        out += clips
    if out and (levels.get("duck_db") or levels.get("dip")):
        _duck(ctx, edl, out, levels, off, fps, bool(own or explicit))
    return out


def _duck(ctx: Ctx, edl: dict, clips: list[Clip], levels: dict, off: int, fps: float, own: bool) -> None:
    """Sample the mixer's control blocks at picture frames, continuously through loops and overlaps."""
    import numpy as np  # noqa: PLC0415
    import soundfile as sf  # noqa: PLC0415

    from .audio import chain, dsp, soundrun  # noqa: PLC0415
    from .audio import soundscape as ss

    source = soundrun.transcript(ctx.w("words.json"))
    words = [(a, b) for a, b, _ in edited_words(source or [], edl["pieces"], set(edl.get("trimmed_words") or []))]
    if not words and source is None and ctx.w("words_out.json").exists():
        words = [(w["t0"], w["t1"]) for w in _read(ctx, "words_out.json")]
    n = max(c.end for c in clips) - off
    sr = 48000
    if not words and source != [] and ctx.w("voice_bus.wav").is_file():
        voice, sr = sf.read(ctx.w("voice_bus.wav"), dtype="float32", always_2d=True)
        act = chain.speech_activity(voice.mean(axis=1), sr, None)
    else:
        # Only the length is used when speech times are known.
        act = chain.speech_activity(np.broadcast_to(0, (max(1, round(n * sr / fps)),)), sr, words)
    attack = float(ctx.p("audio.duck_attack", 0.05))
    release = float(ctx.p("audio.duck_release", 0.5))
    hold = float(levels.get("duck_hold", ctx.p("audio.duck_hold", 1.2)))
    pad = chain.SPEECH_PAD if words or not own else 0
    blocks = round(max(0, hold - 2 * pad) / dsp.STEP_S) - 1
    duck = float(levels.get("duck_db", 0))
    if own:
        env = dsp.ballistics(np.where(chain.hold_gaps(act, blocks), -duck, 0), dsp.STEP_S, attack, release)
    else:
        env = ss.duck_env(act, duck, attack, release, blocks)
    times = np.arange(n + 1) / fps
    db = np.interp(times, (np.arange(len(env)) + 0.5) * dsp.STEP_S, env)
    if dip := levels.get("dip"):
        down = (times - dip["t"] + ss.DIP_S + ss.DIP_FADE) / ss.DIP_FADE
        up = (dip["t"] + ss.DIP_RELEASE - times) / ss.DIP_RELEASE
        db -= dip["db"] * np.clip(np.minimum(down, up), 0, 1)
    for c in clips:
        a = c.start - off
        values = np.round(db[a : a + c.frames + 1] + c.gain_db, 3)
        c.volume = [(i, float(v)) for i, v in enumerate(values) if i in (0, c.frames) or values[i - 1] != v or v != values[i + 1]]


def _sfx(ctx: Ctx, fps: float, off: int, assets: dict) -> list[Clip]:
    doc = _read(ctx, "sfx.json")
    if not doc or "sfx" in (ctx.p("stages.skip") or []):
        return []
    files = {str(a.get("id")): str(a.get("file")) for a in doc.get("assets") or []}
    out = []
    for e in doc.get("events") or []:
        a = assets.get(str(e["asset"]))
        path: Path | None = a.path if a is not None else None
        if e.get("file"):  # a sound of a family, made for this place
            path = ctx.w("sfx") / str(e["file"])
        if path is None and files.get(str(e["asset"])):
            path = (
                next(iter(sorted(ctx.w("generate").rglob(files[str(e["asset"])]))), None) if ctx.w("generate").is_dir() else None
            )
        if not path:
            path = ctx.w("missing") / Path(files.get(str(e["asset"])) or str(e["asset"])).name
        span = e.get("span") or [float(e["t"]), float(e["t"]) + 0.5]
        f0, f1 = round(float(span[0]) * fps), round(float(span[1]) * fps)
        meta = {k: e[k] for k in ("id", "kind", "ref", "asset", "t") if e.get(k) is not None}
        if e.get("reason"):
            meta["reason"] = e["reason"]
        src_in = max(0, -f0)
        c = Clip(str(e["asset"]), str(path) if path else None, off + max(0, f0), f1 - max(0, f0), src_in, meta)
        c.gain_db = float(e.get("gain_db") or 0.0)
        if c.frames > 0:
            out.append(c)
    return out


def _word_markers(trims: dict, edl: dict, tl: Layered, off: int) -> list[Marker]:
    cuts = {(row["rush"], row["w0"], row["w1"]): row for row in trims.get("items", []) if row["action"] == "cut"}
    for row in trims.get("hand", []):
        if row.get("join") != "silent":
            cuts["main", row["w0"], row["w1"]] = row
    if not cuts:
        return []
    pieces = [heard(p) for p in from_dicts(edl["pieces"], tl.fps) if not p.copy]
    gaps = [(a.src1, b.src0, b.out0) for run in runs(pieces) for a, b in zip(run, run[1:]) if a.src1 < b.src0]
    marks = []
    skipped = False
    removed = set(edl.get("trimmed_words", []))
    edges = edl.get("edges") or {}
    for row in cuts.values():
        start, end = row.get("cut0", row["t0"]), row.get("cut1", row["t1"])
        frames = {round(at * tl.fps) for left, right, at in gaps if max(left, start) < min(right, end)}
        if "ref" in row and "cut0" not in row:
            if not removed.issuperset(range(row["w0"], row["w1"] + 1)):
                skipped = True
                continue
            # Quiet footage can play before the first word or after the last.
            if pieces and start < pieces[0].src0 and end <= edges.get("first_word_t0", pieces[0].src0):
                frames.add(pieces[0].f0)
            if pieces and end > pieces[-1].src1 and start >= edges.get("last_word_t1", pieces[-1].src1):
                frames.add(pieces[-1].f1 - 1)
        else:
            if pieces and abs(pieces[0].src0 - end) * tl.fps < 0.5:
                frames.add(pieces[0].f0)
            if pieces and abs(pieces[-1].src1 - start) * tl.fps < 0.5:
                frames.add(pieces[-1].f1 - 1)
        if len(frames) != 1:
            skipped = True
            continue
        reason = row.get("reason", "by hand").replace("_", " ")
        marks.append(Marker(off + frames.pop(), f"Removed “{' '.join(row['words'])}” ({reason})"))
    if skipped:
        tl.notes.append("Rushes left out markers for word cuts it could not place in the edit.")
    return marks


def _markers(ctx: Ctx, edl: dict, master: dict | None, tl: Layered, off: int) -> list[Marker]:
    tracks, fps = tl.tracks, tl.fps
    marks = [Marker(round(q["t"] * fps), q["title"], True) for q in master_chapters(edl, master)]
    marks.extend(_word_markers(_read(ctx, "trims.json"), edl, tl, off))
    starts = {}
    for track in tracks:
        for c in track.clips:
            if "piece" in c.meta:
                if c.meta["piece"] in starts:
                    continue
                starts[c.meta["piece"]] = c.start - off
            if reason := c.meta.get("reason"):
                marks.append(Marker(c.start, str(reason)))
    moves = _read(ctx, "moves.json")
    rows = [
        *moves.get("moves", []),
        *moves.get("cuts", []),
        *(_read(ctx, "audio.json").get("sound") or {}).get("decisions", []),
        *moves.get("dissolves", []),
        *edl.get("joins", []),
        *_read(ctx, "decisions.json").get("decisions", []),
        edl.get("intro") or {},
    ]
    for row in rows:
        if reason := row.get("reason"):
            frame = row.get("f0", row.get("f", row.get("at_frame")))
            if frame is None and "piece" in row:
                frame = starts.get(row["piece"])
            if frame is None:
                frame = round(float(row.get("out0", row.get("t", row.get("t0", 0))) or 0) * fps)
            marks.append(Marker(off + frame, str(reason)))
    for sid, why in (edl.get("cut_reasons") or {}).items():
        marks.append(Marker(off, f"Sentence {sid} removed. {why}"))
    return sorted(dict.fromkeys(marks), key=lambda m: m.frame)


def _insert_sources(ctx: Ctx, ing: dict, fps: float, off: int, width: int, height: int) -> list[Track]:
    """Offer the original insert alongside its rendered layout. Keep its window, slow motion and last-frame hold."""
    clips = []
    doc = _read(ctx, "broll.json")
    for span in doc.get("spans") or []:
        asset = (ing.get("broll") or {}).get(span["insert"]) or {}
        if not asset.get("file") or not asset.get("duration"):
            continue
        path = asset["file"]
        full = round(asset["duration"] * fps)
        end = min(full, span.get("clip_f1") or full)
        src = span.get("clip_f0") or 0
        speed = float(span.get("speed") or 1)
        at, stop = off + span["f0"], off + span["f1"]
        if at >= stop or speed <= 0 or src >= end:
            continue
        w, h = asset.get("width") or width, asset.get("height") or height
        fit = min(width / w, height / h)
        meta = {"insert": span["insert"], "id": span["id"]}
        overlap = 0
        while at < stop:
            count = min(stop - at, max(1, round((end - src) / speed)))
            c = Clip(
                Path(path).name,
                path,
                at,
                count,
                src,
                meta,
                speed=speed,
                available=full,
                fit=fit,
                extent=(w * fit / width, h * fit / height),
            )
            if at == off + span["f0"]:
                c.fade_in = round(span.get("fade_in", 0) * fps)
            else:
                c.fade_in = overlap
            clips.append(c)
            at += count
            if at == stop:
                break
            if span.get("overrun") != "loop":
                clips.append(
                    Clip(c.name, path, at, stop - at, max(0, end - 1), meta, speed=0, available=full, fit=fit, extent=c.extent)
                )
                break
            overlap = min(count - 1, end // 3, max(1, round(doc.get("transition_s", 0) * fps)))
            at -= max(0, overlap)
            src = 0
        clips[-1].fade_out = round(span.get("fade_out", 0) * fps)
    lanes = _lanes(clips, 2, "original inserts")
    for track in lanes:
        track.enabled = False
    return lanes


def _picture(
    ctx: Ctx, edl: dict, ing: dict, master: dict, cut: list[Clip], fps: float, off: int, W: int, H: int, ends: dict[str, int]
) -> list[Track]:
    from .holds import split  # noqa: PLC0415
    from .render.moves_io import load_dissolves  # noqa: PLC0415

    plan = _read(ctx, "picture.json")
    sw, sh = ing.get("width", W), ing.get("height", H)
    fit = max if plan.get("fit") == "crop" else min
    joins = {off + f: n for f, n in load_dissolves(ctx).items()}
    joins.update({e["frame"]: e["transition_frames"] // 2 for e in master.get("insert_edges", []) if not e.get("hard")})
    end = off + round(edl["runtime"] * fps)
    fade_in = round(min(edl.get("fade_in_s", 0), edl["runtime"] / 2) * fps)
    fade_out = round(min(edl.get("fade_out_s", 0), edl["runtime"] / 2) * fps)
    if master.get("bumper_transition_s") and cut:
        if cut[0].meta.get("intro") == "start":
            fade_in = 0
        if cut[-1].meta.get("outro"):
            fade_out = 0
    for i, c in enumerate(cut):
        if i and c.start == cut[i - 1].end:
            c.dissolve = min(joins.get(c.start, 0), c.frames, cut[i - 1].frames)
        if "piece" in c.meta:
            c.fit = fit(W / sw, H / sh)
            c.extent = (sw * c.fit / W, sh * c.fit / H)
            if c.start < off + fade_in:
                c.fade_in = fade_in
            if c.end > end - fade_out:
                c.fade_out = fade_out
            if c.fade_in or c.fade_out:
                c.fade_span = (off, end)
    tracks = [Track("V1 cut", "video", cut)]
    pip = plan.get("pip")
    if pip and ing.get("cam"):
        path = ing["cam"]
        cw, ch = sw, sh
        try:
            stream = next(v for v in probe(path)["streams"] if v["codec_type"] == "video")
            cw, ch = stream["width"], stream["height"]
        except (OSError, ValueError, StopIteration, subprocess.CalledProcessError):
            pass
        w = int(W * pip["size"]) // 2 * 2
        h = round(w * ch / cw / 2) * 2
        margin = int(W * pip["margin"])
        x = W - w - margin if pip["corner"].endswith("right") else margin
        y = margin if pip["corner"].startswith("top") else H - h - margin
        camera = Track("V3 camera", "video")
        for p in from_dicts(edl["pieces"], fps):
            start = source_frame(p.src0, pip["offset"], fps)
            for k, frame, count, frozen in split(start, p.frames, p.cam_hold):
                camera.clips.append(
                    Clip(
                        Path(path).name,
                        path,
                        off + p.f0 + k,
                        count,
                        frame,
                        {"kind": "camera"},
                        box=(x / W, y / H, w / W, h / H),
                        fit=w / cw,
                        speed=0 if frozen else 1,
                    )
                )
        camera.clips = _hold_tail(camera.clips, ends)
        tracks.append(camera)
    overlays = _overlays(ctx, fps, off)
    for t in overlays:
        for c in t.clips:
            x, y, w, h = c.box
            c.box = (
                round(x * W) // 2 * 2 / W,
                round(y * H) // 2 * 2 / H,
                max(2, round(w * W / 2) * 2) / W,
                max(2, round(h * H / 2) * 2) / H,
            )
    tracks += _insert_sources(ctx, ing, fps, off, W, H)
    tracks += overlays
    groups = _read(ctx, "type.json").get("groups") or []
    scenes = {g["scene"] for g in groups}
    titles = [
        Clip(c.meta["text"], None, c.start, c.frames, meta={"text": c.meta["text"]}, box=c.box)
        for t in overlays
        for c in t.clips
        if c.meta.get("text") and c.meta.get("id") not in scenes
    ]
    shown = {c.meta["id"] for t in overlays for c in t.clips}
    for g in groups:
        if g["scene"] in shown:
            line = " ".join(w["text"] for w in g["words"])
            titles.append(Clip(line, None, off + g["f0"], g["f1"] - g["f0"], meta={"text": line}, box=tuple(g["box"])))
    for t in _lanes(titles, 6, "titles", "title"):
        t.enabled = False
        tracks.append(t)
    return tracks


def build(ctx: Ctx, *, bake_moves: bool = False) -> Layered:
    """The run's decisions as tracks, every clip at its master-time frame."""
    from .engines.face import display_size  # noqa: PLC0415

    edl, ing = _read(ctx, "edl.json"), _read(ctx, "ingest.json")
    master = read_artifact(ctx.o("master.json"), "master") if ctx.o("master.json").exists() else None
    fps = float(fps_rational(output_fps(edl, ing)))
    off = round(master_offset_s(edl, master) * fps)
    W = int((master or {}).get("width") or ctx.p("render.width") or 1920)
    H = int((master or {}).get("height") or ctx.p("render.height") or 1080)
    notes = []
    ends = _picture_ends(ing, fps, notes)
    cut = _cut(ctx, edl, ing, fps, off, ends)
    runtime = round(float(edl["runtime"]) * fps)
    if master and master.get("frames"):
        # The renderer holds a composited picture. Reuse exactly those frames, without its mixed audio.
        picture = str(ctx.o("master.mp4"))
        if off and not any(c.start == 0 for c in cut):
            cut.insert(0, Clip("Lead hold", picture, 0, off, 0, {"hold": "lead"}))
        at = off + runtime
        tail = int(master.get("tail_pad_frames", 0))
        if tail:
            cut.append(Clip("Tail hold", picture, at, tail, at, {"hold": "tail"}))
            at += tail
        outro = ctx.p("render.outro")
        if outro and master["frames"] > at:
            path = Path(outro).expanduser()
            cut.append(Clip(path.name, str(path), at, master["frames"] - at, 0, {"outro": True}))
    if ctx.p("render.watermark", False):
        notes.append("The watermark appears only in the finished video and has no separate layer.")
    for c in cut:
        if c.media and (c.meta.get("intro") or c.meta.get("outro")):
            try:
                w, h = display_size(Path(c.media))
            except (OSError, ValueError, RushesError, subprocess.CalledProcessError):
                w = h = 0
            if w > 0 and h > 0:
                c.fit = min(W / w, H / h)
                c.extent = (w * c.fit / W, h * c.fit / H)
            else:
                notes.append(f"Rushes could not read the picture size of {c.name}, so it left the scale unchanged.")
    tracks = _picture(ctx, edl, ing, master or {}, cut, fps, off, W, H, ends)
    n = _moves(ctx, cut, off)
    if bake_moves and master and n and ctx.o("master.mp4").is_file():
        # OTIO has no standard transform keys. These master slices include all layers, so start disabled.
        baked = []
        for move in _read(ctx, "moves.json")["moves"]:
            start = off + int(move["f0"])
            frames = int(move["f1"]) - int(move["f0"])
            baked.append(Clip(move["kind"], str(ctx.o("master.mp4")), start, frames, start, {"id": move["id"]}))
        for lane in _lanes(baked, 5, "baked moves"):
            lane.enabled = False
            tracks.append(lane)
    cap, srt = _captions(ctx, fps, off)
    if cap is not None:
        tracks.append(cap)
    alpha = None
    if cap and cap.clips and ctx.w("captions.ass").is_file():
        alpha = ctx.w("caption-picture.mov")
        tracks.append(Track("V7 caption picture", "video", [Clip("Caption picture", str(alpha), off, runtime)], False))
    elif cap:
        notes.append("The caption design file captions.ass is missing. Only the caption text is available.")
    if master and master.get("frame_range"):
        notes.append("This render covers only part of the edit. Render the whole video before comparing the tracks.")
    if master and master.get("frames"):
        reference = Clip("Finished video", str(ctx.o("master.mp4")), 0, master["frames"], meta={"link": "master"})
        tracks.append(Track("V8 finished video", "video", [reference], False))
    else:
        notes.append("There is no finished video to compare. The opening and ending may be incomplete.")
    voice = ctx.w("voice_bus.wav")
    raw = []
    # Ingest's voice.wav also covers a separate microphone and a selected recording channel.
    src = str(ctx.w("voice.wav") if ctx.w("voice.wav").is_file() else ing.get("audio_file") or ing["main"])
    for i, p in enumerate(from_dicts(edl["pieces"], fps)):
        a, b = round(p.sound0 * fps), round(p.sound1 * fps)
        raw.append(
            Clip(
                Path(src).name,
                src,
                off + p.f0 + a,
                p.frames - a + b,
                max(0, round(p.src0 * fps) + a),
                {"piece": i, "link": f"piece-{i}"},
                speed=float(edl["pieces"][i].get("speed", 1)),
            )
        )
    dialogue = []
    for c in cut:
        if c.meta.get("intro") or c.meta.get("outro"):
            c.meta["link"] = f"bumper-{c.start}"
            if not voice.exists() or c.meta.get("intro") != "after_hook":
                dialogue.append(Clip(c.name, c.media, c.start, c.frames, c.src_in, dict(c.meta)))
    if voice.exists():
        dialogue.append(Clip(voice.name, str(voice), off, runtime, 0, {"bus": "voice"}))
    else:
        notes.append("The processed voice file voice_bus.wav is missing. The original sound is on the voice track.")
        dialogue.extend(raw)
    tracks.append(Track("A1 voice", "audio", sorted(dialogue, key=lambda c: c.start)))
    assets = {}
    if _read(ctx, "audio.json") or _read(ctx, "sfx.json"):
        from .audio import soundrun  # noqa: PLC0415

        assets = {a.id: a for a in soundrun.catalogue(ctx)}
    music = _music(ctx, edl, fps, off, assets)
    if music:
        tracks += _lanes(music, 2, "music", "audio")
    sfx = _sfx(ctx, fps, off, assets)
    for i, effect in enumerate(sfx, 1):
        tracks.append(Track("A3 SFX" if i == 1 else f"A3 SFX {i}", "audio", [effect]))
    if voice.exists():
        tracks.append(Track("A4 untreated voice", "audio", raw, False))
    if master and master.get("frames"):
        mix = Clip("Finished mix", str(ctx.o("master.mp4")), 0, master["frames"], meta={"link": "master"})
        tracks.append(Track("A5 finished mix", "audio", [mix], False))
    tl = Layered(fps, W, H, tracks, srt, notes, caption_picture=alpha)
    tl.markers = _markers(ctx, edl, master, tl, off)
    if master and master.get("frames"):
        for t in tracks:
            t.clips = [c for c in t.clips if c.start < master["frames"]]
            for c in t.clips:
                c.frames = min(c.frames, master["frames"] - c.start)
    for t in tracks:
        for c in t.clips:
            if c.media:
                used = c.src_in + max(1, round(c.frames * c.speed))
                tl.lengths[c.media] = max(tl.lengths.get(c.media, 0), used, c.available)
    for path in (ing["main"], ing.get("audio_file"), str(ctx.w("voice.wav"))):
        if path in tl.lengths and path not in ends and ing.get("duration"):
            tl.lengths[path] = max(tl.lengths[path], round(ing["duration"] * fps))
    return tl


# ------------------------------------------------------------------------------------------------ OpenTimelineIO JSON
def _rt(v: int, fps: float) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(fps), "value": float(v)}


def _tr(a: int, n: int, fps: float) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(a, fps), "duration": _rt(n, fps)}


def _item(schema: str, name: str, rng: dict, meta: dict) -> dict:
    return {
        "OTIO_SCHEMA": schema,
        "metadata": meta,
        "name": name,
        "source_range": rng,
        "effects": [],
        "markers": [],
        "enabled": True,
    }


def _ref(c: Clip, url: str | None, tl: Layered) -> dict:
    if c.media is None:
        return {
            "OTIO_SCHEMA": "GeneratorReference.1",
            "metadata": {},
            "name": c.name,
            "available_range": None,
            "available_image_bounds": None,
            "generator_kind": "rushes.caption" if c.name.startswith("caption ") else "rushes.title",
            "parameters": {"text": c.meta.get("text", "")},
        }
    if url is None:
        return {
            "OTIO_SCHEMA": "MissingReference.1",
            "metadata": {},
            "name": c.name,
            "available_range": None,
            "available_image_bounds": None,
        }
    return {
        "OTIO_SCHEMA": "ExternalReference.1",
        "metadata": {},
        "name": Path(url).name,
        "available_range": _tr(0, tl.lengths.get(c.media, c.src_in + c.frames), tl.fps),
        "available_image_bounds": None,
        "target_url": url,
    }


def otio_json(tl: Layered, urls: dict[str, str] | None = None) -> str:
    """The timeline as OpenTimelineIO JSON (Timeline.1). ``urls``: media path -> what to write (relative paths in a
    zip); default the path itself. Rushes data rides in each clip's ``metadata["rushes"]``."""
    urls = urls or {}
    kinds = {"video": "Video", "audio": "Audio", "caption": "Video", "title": "Video"}
    tracks = []
    for t in tl.tracks:
        items, at = [], 0
        for c in t.clips:
            if c.start > at:
                items.append(_item("Gap.1", "", _tr(0, c.start - at, tl.fps), {}))
            r = {"frame": c.start} | c.meta
            if c.dissolve:
                items.append(
                    {
                        "OTIO_SCHEMA": "Transition.1",
                        "name": "Cross dissolve",
                        "transition_type": "SMPTE_Dissolve",
                        "in_offset": _rt(c.dissolve, tl.fps),
                        "out_offset": _rt(c.dissolve, tl.fps),
                        "metadata": {},
                    }
                )
            if c.volume:
                r["volume_keyframes"] = [{"frame": f, "gain_db": db} for f, db in c.volume]
            if c.fit != 1:
                r["fit_scale"] = c.fit
            if c.fade_in or c.fade_out:
                fade_in, fade_out = c.fade_in, c.fade_out
                if c.fade_span:
                    head, tail = c.fade_span
                    fade_in = min(c.frames, max(0, head + fade_in - c.start))
                    fade_out = min(c.frames, max(0, c.end - (tail - fade_out)))
                    r["opacity_keyframes"] = [{"frame": f, "opacity": v} for f, v in _levels(c, False)]
                r |= {"fade_in_frames": fade_in, "fade_out_frames": fade_out}
            if c.gain_db:
                r["gain_db"] = round(c.gain_db, 2)
            if c.keyframes:
                r["keyframes"] = [{"frame": f, "scale": s, "center": [x, y]} for f, s, x, y in c.keyframes]
            if c.box != (0.0, 0.0, 1.0, 1.0):
                r["box"] = dict(zip("xywh", c.box, strict=True))
            clip = _item("Clip.2", c.name, _tr(c.src_in, c.frames, tl.fps), {"rushes": r})
            clip["media_references"] = {"DEFAULT_MEDIA": _ref(c, urls.get(c.media, c.media) if c.media else None, tl)}
            clip["active_media_reference_key"] = "DEFAULT_MEDIA"
            if c.speed != 1:
                effect = "FreezeFrame" if c.speed == 0 else "LinearTimeWarp"
                clip["effects"].append(
                    {"OTIO_SCHEMA": effect + ".1", "effect_name": effect, "time_scalar": c.speed, "metadata": {}, "name": effect}
                )
            items.append(clip)
            at = c.end
        tr = _item("Track.1", t.name, None, {"rushes": {"family": t.kind}})
        tr["children"], tr["kind"] = items, kinds[t.kind]
        tr["enabled"] = t.enabled
        tracks.append(tr)
    stack = _item("Stack.1", "tracks", None, {})
    stack["children"] = tracks
    stack["markers"] = [
        {
            "OTIO_SCHEMA": "Marker.2",
            "name": m.text,
            "color": "BLUE" if m.chapter else "YELLOW",
            "marked_range": _tr(m.frame, 1, tl.fps),
            "metadata": {"rushes": {"chapter": m.chapter}},
        }
        for m in tl.markers
    ]
    doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "metadata": {
            "rushes": {
                "width": tl.width,
                "height": tl.height,
                "fps": tl.fps,
                "sample_rate": tl.sample_rate,
                "channels": 2,
                "notes": tl.notes,
            }
        },
        "name": "rushes edit",
        "global_start_time": None,
        "tracks": stack,
    }
    return json.dumps(doc, indent=2) + "\n"


# ---------------------------------------------------------------------------------------- Final Cut Pro 7 XML (xmeml)
def _rate(fps: float) -> str:
    r = fps_rational(fps)
    ntsc = r.denominator == 1001
    tb = round(float(r * Fraction(1001, 1000))) if ntsc else round(float(r))
    return f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"


def _param(pid: str, name: str, lo: float, hi: float, value: str, keys: list[tuple[int, str]]) -> str:
    k = "".join(f"<keyframe><when>{w}</when><value>{v}</value></keyframe>" for w, v in keys)
    return (
        f"<parameter><parameterid>{pid}</parameterid><name>{name}</name><valuemin>{lo:g}</valuemin>"
        f"<valuemax>{hi:g}</valuemax><value>{value}</value>{k}</parameter>"
    )


def _effect(name: str, eid: str, cat: str, etype: str, media: str, params: str) -> str:
    return (
        f"<filter><effect><name>{name}</name><effectid>{eid}</effectid><effectcategory>{cat}</effectcategory>"
        f"<effecttype>{etype}</effecttype><mediatype>{media}</mediatype>{params}</effect></filter>"
    )


def _point(x: float, y: float) -> str:
    return f"<horiz>{x:.5f}</horiz><vert>{y:.5f}</vert>"


def _transform(c: Clip):
    """Shift the fitted picture so the sampled centre lands on the canvas centre."""
    for f, s, x, y in c.keyframes:
        yield c.src_in + f, s * c.fit, (0.5 - x) * s * c.extent[0], (0.5 - y) * s * c.extent[1]


def _motion(c: Clip) -> str:
    """Basic Motion: scale in percent, centre with (0, 0) the frame centre and +-0.5 its edges. A move zooms by
    ``s`` about the source point (cx, cy), which lands in the frame centre: the picture shifts by (0.5 - c) * s."""
    if c.keyframes:
        keys = list(_transform(c))
        sk = [(f, f"{s * 100:.5f}") for f, s, x, y in keys]
        ck = [(f, _point(x, y)) for f, s, x, y in keys]
        return _effect(
            "Basic Motion",
            "basic",
            "motion",
            "motion",
            "video",
            _param("scale", "Scale", 0, 1000, sk[0][1], sk) + _param("center", "Center", -100, 100, ck[0][1], ck),
        )
    if c.fit != 1 or c.box != (0.0, 0.0, 1.0, 1.0):  # an overlay rendered at its box size, shown at 100 % where the box is
        x, y, w, h = c.box
        return _effect(
            "Basic Motion",
            "basic",
            "motion",
            "motion",
            "video",
            _param("scale", "Scale", 0, 1000, f"{c.fit * 100:g}", [])
            + _param("center", "Center", -100, 100, _point(x + w / 2 - 0.5, y + h / 2 - 0.5), []),
        )
    return ""


def _levels(c: Clip, audio: bool) -> list[tuple[int, float]]:
    """Combine gain and fades once. Sample the equal-power crossfade and eased opacity ramps."""
    volume = dict(c.volume)
    frames = set(volume)
    head, tail = c.fade_span or (c.start, c.end)
    head, tail = head - c.start, tail - c.start
    for start, length in ((head, c.fade_in), (tail - c.fade_out, c.fade_out)):
        if length:
            frames.update(range(max(0, start), min(c.frames, start + length) + 1))
    result = []
    db = c.gain_db
    for f in sorted(frames):
        if not 0 <= f <= c.frames:
            continue
        db = volume.get(f, db)
        gain = 10 ** (db / 20) if audio else 1
        for at, length, curve in ((f - head, c.fade_in, "head_fade"), (tail - f, c.fade_out, "tail_fade")):
            if length and at < length:
                x = at / length
                if audio:
                    x = math.sin(x * math.pi / 2) ** (2 if c.meta.get(curve) else 1)
                elif c.meta.get("ease") == "smooth":
                    x = x * x * (3 - 2 * x)
                gain *= x
        result.append((f, gain))
    return result


def _fades(c: Clip, audio: bool) -> str:
    if not (c.fade_in or c.fade_out or c.volume or (audio and c.gain_db)):
        return ""
    full = 10 ** (c.gain_db / 20) if audio else 100.0
    keys = [(c.src_in + f, v if audio else v * 100) for f, v in _levels(c, audio)]
    fmt = (lambda v: f"{v:.5f}") if audio else (lambda v: f"{v:g}")
    kv = [(w, fmt(v)) for w, v in keys]
    if audio:
        return _effect(
            "Audio Levels",
            "audiolevels",
            "audiolevels",
            "audiolevels",
            "audio",
            _param("level", "Level", 0, 3.98109, fmt(full), kv),
        )
    return _effect("Opacity", "opacity", "motion", "motion", "video", _param("opacity", "opacity", 0, 100, "100", kv))


def xmeml(tl: Layered, urls: dict[str, str] | None = None) -> str:
    """The timeline as Final Cut Pro 7 XML (xmeml version 5). Captions are not a track here: Premiere and Resolve
    import the SRT sidecar. ``urls``: media path -> the ``pathurl`` written (relative in a zip)."""
    urls = urls or {}
    rate = _rate(tl.fps)
    files: dict[str, str] = {}
    groups: dict[str, list[str]] = {}
    ids = {}
    uses: dict[str, set[str]] = {}
    for kind in ("video", "audio"):
        for index, t in enumerate([t for t in tl.tracks if t.kind == kind or (kind == "video" and t.kind == "title")], 1):
            for j, c in enumerate(t.clips, 1):
                if c.media:
                    uses.setdefault(c.media, set()).add(kind)
                cid = ids[id(c)] = f"clipitem-{len(ids) + 1}"
                if link := c.meta.get("link"):
                    groups.setdefault(link, []).append(
                        f"<link><linkclipref>{cid}</linkclipref><mediatype>{kind}</mediatype>"
                        f"<trackindex>{index}</trackindex><clipindex>{j}</clipindex></link>"
                    )

    def item(c: Clip, audio: bool, enabled: str) -> str:
        src = c.media or ""
        fid = files.get(src)
        duration = tl.lengths.get(src, c.src_in + c.frames)
        if fid is None:
            fid = files[src] = f"file-{len(files) + 1}"
            url = urls.get(src) or Path(src).resolve().as_uri()
            streams = "<video/>" if "video" in uses[src] else ""
            if "audio" in uses[src]:
                ch, sr = _channels(src)
                streams += f"<audio><samplecharacteristics><samplerate>{sr}</samplerate></samplecharacteristics><channelcount>{ch}</channelcount></audio>"
            fdef = (
                f'<file id="{fid}"><name>{escape(Path(src).name)}</name><pathurl>{escape(url)}</pathurl>{rate}'
                f"<duration>{duration}</duration><media>{streams}</media></file>"
            )
        else:
            fdef = f'<file id="{fid}"/>'
        meta = escape(json.dumps(c.meta, sort_keys=True))
        filters = ("" if audio else _motion(c)) + _fades(c, audio)
        if c.speed != 1:
            mapping = [(c.src_in, str(c.src_in)), (c.src_in + c.frames, str(c.src_in + round(c.frames * c.speed)))]
            filters += _effect(
                "Time Remap",
                "timeremap",
                "time",
                "motion",
                "audio" if audio else "video",
                _param("speed", "Speed", -10000, 10000, f"{c.speed * 100:g}", [])
                + _param("graphdict", "graphdict", 0, duration, str(c.src_in), mapping),
            )
        links = "".join(groups.get(c.meta.get("link"), []))
        source = "<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>" if audio else ""
        transition = ""
        if c.dissolve:
            transition = (
                f"<transitionitem><start>{c.start - c.dissolve}</start><end>{c.start + c.dissolve}</end>"
                f"<alignment>center</alignment>{rate}<effect><name>Cross Dissolve</name><effectid>Cross Dissolve</effectid>"
                "<effecttype>transition</effecttype><mediatype>video</mediatype></effect></transitionitem>"
            )
        return (
            transition + f'<clipitem id="{ids[id(c)]}"><name>{escape(c.name)}</name><enabled>{enabled}</enabled>'
            f"<duration>{duration}</duration>{rate}<start>{c.start}</start><end>{c.end}</end><in>{c.src_in}</in><out>{c.src_in + c.frames}</out>"
            f"{fdef}{source}{filters}{links}<comments><mastercomment1>{meta}</mastercomment1></comments></clipitem>"
        )

    def track(t: Track) -> str:
        enabled = "TRUE" if t.enabled else "FALSE"
        clips = "".join(item(c, t.kind == "audio", enabled) for c in t.clips if c.media)
        if t.kind == "title":
            clips = "".join(
                f"<generatoritem><name>{escape(c.name)}</name><enabled>FALSE</enabled>{rate}"
                f"<start>{c.start}</start><end>{c.end}</end><in>0</in><out>{c.frames}</out>"
                "<effect><name>Text</name><effectid>Text</effectid><effecttype>generator</effecttype><mediatype>video</mediatype>"
                f"<parameter><parameterid>str</parameterid><name>Text</name><value>{escape(c.meta['text'])}</value></parameter>"
                f"</effect>{_motion(c)}</generatoritem>"
                for c in t.clips
            )
        return f"<track><name>{escape(t.name)}</name><enabled>{enabled}</enabled>{clips}</track>"

    video = "".join(track(t) for t in tl.tracks if t.kind in ("video", "title"))
    audio = (
        f"<numOutputChannels>2</numOutputChannels><format><samplecharacteristics><depth>24</depth><samplerate>{tl.sample_rate}</samplerate>"
        "</samplecharacteristics></format>"
    ) + "".join(track(t) for t in tl.tracks if t.kind == "audio")
    markers = "".join(
        f"<marker><name>{escape(m.text)}</name><in>{m.frame}</in><out>-1</out>"
        + ("<chapter/>" if m.chapter else "")
        + "</marker>"
        for m in tl.markers
    )
    fmt = (
        f"<format><samplecharacteristics>{rate}<width>{tl.width}</width><height>{tl.height}</height>"
        f"<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5">'
        f'<sequence id="sequence-1"><name>rushes edit</name><duration>{tl.frames}</duration>{rate}'
        f"<media><video>{fmt}{video}</video><audio>{audio}</audio></media>{markers}</sequence></xmeml>\n"
    )


# ------------------------------------------------------------------------------------------------- Final Cut Pro (FCPXML)
AUDIO_ROLES = {"A4": "dialogue", "A1": "dialogue", "A2": "music", "A3": "effects"}  # FCP's built-in roles, by track number


def _attr(v: object) -> str:
    return escape(str(v), {'"': "&quot;"})


def _channels(path: str) -> tuple[int, int]:
    """(channels, sample rate) of an audio file, else stereo 48 kHz (a video's audio: FCP reads it on import)."""
    try:
        import soundfile as sf  # noqa: PLC0415

        info = sf.info(path)
    except Exception:  # noqa: BLE001 - not an audio file soundfile reads
        return 2, 48000
    return int(info.channels), int(info.samplerate)


def fcpxml(tl: Layered, urls: dict[str, str] | None = None, lang: str = "en") -> str:
    """The timeline as FCPXML 1.9 (Final Cut Pro 10.5 and later; Resolve imports it too), written from Apple's public
    format description. ``V1 cut`` is the primary storyline (gaps where it has none); every other track is a lane of
    clips connected to it (video lanes 1, 2, ..., captions above them, audio lanes -1, -2, ...), each clip's offset in
    its parent's local time. Moves are ``adjust-transform`` keyframes (position in percent of the frame height, y up),
    alpha fades ``adjust-blend`` keyframes, gain and fades ``adjust-volume``; captions are ``caption`` elements
    (``lang``), and every clip's Rushes data and track name (``timeline_track``) is its ``note``. ``urls``: media path -> the ``src``."""
    urls = urls or {}
    r = fps_rational(tl.fps)

    def tm(n: int) -> str:
        v = Fraction(n) / r
        return f"{v.numerator}s" if v.denominator == 1 else f"{v.numerator}/{v.denominator}s"

    def pos(dx: float, dy: float) -> str:  # dx, dy: fractions of the frame, y down -> FCP's percent of height, y up
        return f"{dx * tl.width / tl.height * 100:.4f} {-dy * 100:.4f}"

    # Source and sequence dimensions can differ. The transform already includes the fit.
    formats = {(tl.width, tl.height): "r1"}
    uses: dict[str, dict] = {}
    for t in tl.tracks:
        for c in t.clips:
            if c.media:
                u = uses.setdefault(c.media, {"id": f"r{len(uses) + 2}", "frames": 0, "video": False, "audio": False})
                u["frames"] = max(u["frames"], tl.lengths.get(c.media, c.src_in + c.frames))
                u["video" if t.kind == "video" else "audio"] = True
                u["audio"] |= t.name.startswith(("V1", "V8"))
                if t.kind == "video":
                    w, h = c.box[2:] if c.box != (0.0, 0.0, 1.0, 1.0) else c.extent
                    size = round(w * tl.width / c.fit), round(h * tl.height / c.fit)
                    u["format"] = formats.setdefault(size, f"fmt{len(formats)}")
    res = [f'<format id="{key}" frameDuration="{tm(1)}" width="{w}" height="{h}"/>' for (w, h), key in formats.items()]
    if any(c.dissolve for c in tl.tracks[0].clips):
        res.append('<effect id="dissolve" name="Cross Dissolve" uid="FxPlug:4731E73A-8DAC-4113-9A30-57610B38EC10"/>')
    if any(t.kind == "title" for t in tl.tracks):
        res.append(
            '<effect id="title" name="Basic Title" uid=".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"/>'
        )
    for m, u in uses.items():
        url = urls.get(m) or Path(m).resolve().as_uri()
        a = f' hasVideo="1" format="{u["format"]}"' if u["video"] else ""
        if u["audio"]:
            ch, sr = _channels(m)
            a += f' hasAudio="1" audioSources="1" audioChannels="{ch}" audioRate="{sr}"'
        res.append(
            f'<asset id="{u["id"]}" name="{_attr(Path(m).name)}" start="0s" duration="{tm(u["frames"])}"{a}>'
            f'<media-rep kind="original-media" src="{_attr(url)}"/></asset>'
        )

    def note(t: Track, c: Clip) -> str:
        return f"<note>{escape(json.dumps(c.meta | {'timeline_track': t.name}, sort_keys=True))}</note>"

    def transform(c: Clip) -> str:
        if c.keyframes:  # a move zooms by s about (cx, cy), which lands in the frame centre: shift (0.5 - c) * s
            sk = "".join(f'<keyframe time="{tm(f)}" value="{s:.7f} {s:.7f}"/>' for f, s, x, y in _transform(c))
            pk = "".join(f'<keyframe time="{tm(f)}" value="{pos(x, y)}"/>' for f, s, x, y in _transform(c))
            return (
                f'<adjust-transform><param name="position"><keyframeAnimation>{pk}</keyframeAnimation></param>'
                f'<param name="scale"><keyframeAnimation>{sk}</keyframeAnimation></param></adjust-transform>'
            )
        if c.fit != 1 or c.box != (0.0, 0.0, 1.0, 1.0):  # rendered at the box's size: shown at 100 % with its centre on the box
            x, y, w, h = c.box
            return f'<adjust-transform position="{pos(x + w / 2 - 0.5, y + h / 2 - 0.5)}" scale="{c.fit:.7f} {c.fit:.7f}"/>'
        return ""

    def blend(c: Clip) -> str:
        if not (c.fade_in or c.fade_out):
            return ""
        keys = _levels(c, False)
        k = "".join(f'<keyframe time="{tm(c.src_in + f)}" value="{v}"/>' for f, v in keys)
        return f'<adjust-blend amount="1"><param name="amount"><keyframeAnimation>{k}</keyframeAnimation></param></adjust-blend>'

    def volume(c: Clip) -> str:
        if c.volume:
            keys = "".join(
                f'<keyframe time="{tm(c.src_in + f)}" value="{20 * math.log10(max(g, 1e-5)):.4f}dB"/>'
                for f, g in _levels(c, True)
            )
            return (
                f'<adjust-volume amount="{c.gain_db:g}dB"><param name="amount"><keyframeAnimation>{keys}'
                "</keyframeAnimation></param></adjust-volume>"
            )
        if not (c.fade_in or c.fade_out or c.gain_db):
            return ""
        fades = (f'<fadeIn type="easeIn" duration="{tm(c.fade_in)}"/>' if c.fade_in else "") + (
            f'<fadeOut type="easeIn" duration="{tm(c.fade_out)}"/>' if c.fade_out else ""
        )
        param = f'<param name="amount">{fades}</param>' if fades else ""
        return f'<adjust-volume amount="{round(c.gain_db, 2):g}dB">{param}</adjust-volume>'

    conform = '<adjust-conform type="none"/>'

    def clip(t: Track, c: Clip, offset: int, lane: int | None, inner: str = "") -> str:
        audio = t.kind == "audio"
        timing = ""
        if c.speed != 1:
            end = c.src_in + round(c.frames * c.speed)
            timing = (
                f'<timeMap><timept time="{tm(c.src_in)}" value="{tm(c.src_in)}" interp="linear"/>'
                f'<timept time="{tm(c.src_in + c.frames)}" value="{tm(end)}" interp="linear"/></timeMap>'
            )
        a = f' lane="{lane}"' if lane is not None else ""
        if not t.enabled:
            a += ' enabled="0"'
        a += f' audioRole="{AUDIO_ROLES.get(t.name.split()[0], "effects")}"' if audio else ""
        return (
            f'<asset-clip ref="{uses[c.media]["id"]}"{a} offset="{tm(offset)}" name="{_attr(c.name)}" '
            f'start="{tm(c.src_in)}" duration="{tm(c.frames)}" srcEnable="{"audio" if audio else "video"}">'
            f"{note(t, c)}{timing}{'' if audio else conform + transform(c) + blend(c)}{volume(c) if audio else ''}{inner}</asset-clip>"
        )

    def caption(t: Track, c: Clip, offset: int, lane: int, i: int) -> str:
        return (
            f'<caption lane="{lane}" offset="{tm(offset)}" name="{_attr(c.name)}" start="{tm(0)}" '
            f'duration="{tm(c.frames)}" role="SRT?captionFormat=SRT.{_attr(lang)}"><text>'
            f'<text-style ref="ts{i}">{escape(str(c.meta.get("text", "")))}</text-style></text>'
            f'<text-style-def id="ts{i}"><text-style font="Helvetica" fontSize="13" fontColor="1 1 1 1"/>'
            f"</text-style-def>{note(t, c)}</caption>"
        )

    # the primary storyline: V1's clips, gaps between them and to the end; (offset, frames, start, clip or None)
    v1 = tl.tracks[0]
    spine: list[tuple[int, int, int, Clip | None]] = []
    at = 0
    for c in [*v1.clips, None]:
        end = tl.frames if c is None else c.start
        if end > at:
            spine.append((at, end - at, at, None))  # a gap's local time is the record time
        if c is not None:
            spine.append((c.start, c.frames, c.src_in, c))
            at = c.end
    inner: list[list[str]] = [[] for _ in spine]
    video = [t for t in tl.tracks[1:] if t.kind != "audio"]
    lanes = {t.name: i + 1 for i, t in enumerate(video)}
    lanes |= {t.name: -(i + 1) for i, t in enumerate(t for t in tl.tracks if t.kind == "audio")}
    anchors = {}
    for i, (_, _, _, parent) in enumerate(spine):
        if parent and (link := parent.meta.get("link")):
            anchors.setdefault(link, i)
    n = 0
    for t in tl.tracks[1:]:
        for c in t.clips:
            if c.media is None and t.kind not in ("caption", "title"):
                continue
            k = next((i for i, s in enumerate(spine) if s[0] <= c.start < s[0] + s[1]), len(spine) - 1)
            k = anchors.get(c.meta.get("link"), k)
            p0, _pn, pstart, _pc = spine[k]
            local = pstart + c.start - p0
            n += 1
            if t.kind == "title":
                inner[k].append(
                    f'<title ref="title" enabled="0" lane="{lanes[t.name]}" offset="{tm(local)}" '
                    f'duration="{tm(c.frames)}" name="{_attr(c.name)}">'
                    f'<text><text-style ref="ts{n}">{escape(c.meta["text"])}</text-style></text>'
                    f'<text-style-def id="ts{n}"><text-style font="Helvetica" fontSize="48"/></text-style-def>'
                    f"{note(t, c)}{transform(c)}</title>"
                )
            else:
                inner[k].append(
                    caption(t, c, local, lanes[t.name], n) if t.kind == "caption" else clip(t, c, local, lanes[t.name])
                )
    for m in tl.markers:
        for k, (p0, pn, pstart, _) in enumerate(spine):
            if p0 <= m.frame < p0 + pn:
                tag = "chapter-marker" if m.chapter else "marker"
                inner[k].append(f'<{tag} start="{tm(pstart + m.frame - p0)}" duration="{tm(1)}" value="{_attr(m.text)}"/>')
                break
    items = []
    for (p0, pn, pstart, c), kids in zip(spine, inner, strict=True):
        if c is None:
            items.append(f'<gap name="Gap" offset="{tm(p0)}" start="{tm(pstart)}" duration="{tm(pn)}">{"".join(kids)}</gap>')
        else:
            if c.dissolve:
                items.append(
                    f'<transition name="Cross Dissolve" offset="{tm(p0 - c.dissolve)}" duration="{tm(2 * c.dissolve)}">'
                    '<filter-video ref="dissolve"/></transition>'
                )
            items.append(clip(v1, c, p0, None, "".join(kids)))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.9">'
        f'<resources>{"".join(res)}</resources><library><event name="rushes"><project name="rushes edit">'
        f'<sequence format="r1" duration="{tm(tl.frames)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" '
        f'audioRate="{tl.sample_rate / 1000:g}k"><spine>{"".join(items)}</spine></sequence></project></event></library></fcpxml>\n'
    )


# ------------------------------------------------------------------------------------------------------------- files
def restricted(ctx: Ctx) -> str | None:
    """Why no editable timeline may be written (it references the original media), or None."""
    from . import privacy  # noqa: PLC0415

    return privacy.restricted(ctx)


def _relative(media: str, base: Path) -> str | None:
    """``media`` relative to ``base``; None on another Windows drive, which has no relative path (kept absolute)."""
    try:
        return Path(os.path.relpath(media, base)).as_posix()
    except ValueError:
        return None


def write_layered(ctx: Ctx) -> Path | None:
    """``out/timeline-layered.otio`` with the media where they are, when ``render.export_timeline = "layered"`` (the
    render calls this once the master is made); None, and an earlier file removed, otherwise or when restricted."""
    dst = ctx.o(LAYERED)
    if ctx.p("render.export_timeline", True) != "layered" or restricted(ctx):
        dst.unlink(missing_ok=True)
        return None
    tl = build(ctx, bake_moves=True)
    if tl.caption_picture:
        _render_captions(ctx, tl, tl.caption_picture)
    dst.write_text(otio_json(tl, {m: r for m in tl.media() if (r := _relative(m, dst.parent))}), encoding="utf-8")
    return dst


def _tagged(media: str) -> bool:
    """Does this file carry what a camera or phone wrote into it? A file ffprobe cannot read is no recording."""
    try:
        return carries_source_tags(probe(media))
    except (subprocess.CalledProcessError, ValueError):
        return False


def _render_captions(ctx: Ctx, tl: Layered, path: Path) -> None:
    """Render the original libass events on transparent black, in edit time."""
    from .render.compose import ass_filter  # noqa: PLC0415
    from .stages.render import burn_fontsdir  # noqa: PLC0415

    count = next(c.frames for t in tl.tracks for c in t.clips if c.media == str(tl.caption_picture))
    with tempfile.TemporaryDirectory() as folder:
        fonts = burn_fontsdir(ctx, Path(folder) / "fonts")
        graph = ass_filter(ctx.w("captions.ass"), fonts) + ":alpha=1"
        src = f"color=black@0:s={tl.width}x{tl.height}:r={fps_rational(tl.fps)},format=rgba"
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            src,
            "-vf",
            graph,
            "-frames:v",
            str(count),
            "-an",
            "-c:v",
            "qtrle",
            "-pix_fmt",
            "argb",
            str(path),
        ]
        if subprocess.run(cmd, capture_output=True).returncode:
            raise RushesError(
                "usage", "Could not make the caption picture.", fix="Check captions.ass and the fonts, then try again."
            )


def _targets(tl: Layered) -> dict[str, str]:
    """Short, unambiguous relative paths, also on case-insensitive and Windows volumes."""
    urls = {}
    taken = set()
    for media in tl.media():
        path = Path(media)
        stem = unicodedata.normalize("NFKD", path.stem).encode("ascii", "ignore").decode()
        stem = re.sub(r"[^a-zA-Z0-9_.-]+", "-", stem).strip(".-")[:70] or "clip"
        if re.fullmatch(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])", stem.split(".")[0]):
            stem = "_" + stem
        ext = path.suffix if re.fullmatch(r"\.[a-zA-Z0-9]{1,12}", path.suffix) else ""
        name = stem + ext
        i = 1
        while name.casefold() in taken:
            i += 1
            name = f"{stem}-{i}{ext}"
        taken.add(name.casefold())
        urls[media] = f"media/{name}"
    return urls


def run_context(take: Path, run: Path, profile) -> Ctx:
    """Use the settings the finished run actually used, including its overrides."""
    from .pipeline import Ctx  # noqa: PLC0415
    from .util import jload  # noqa: PLC0415

    state = run / "state.json"
    if state.is_file() and (values := jload(state).get("profile_values")):
        profile.values.update(values)
        return Ctx(take=take, outdir=run, profile=profile, apply_take_profile=False)
    return Ctx(take=take, outdir=run, profile=profile)


def _check_paths(ctx: Ctx, tl: Layered, root: Path | None) -> None:
    if root:
        from .audio.soundpack import pack_dir  # noqa: PLC0415

        for path in [*map(Path, tl.media()), ctx.w("captions.ass"), ctx.o("captions.srt")]:
            if path.is_file() and not any(path.resolve().is_relative_to(p.resolve()) for p in (root, pack_dir())):
                raise RushesError(
                    "usage",
                    f"{path.name} is outside the project folder.",
                    fix="Move it into the project and run the edit again, or export from the command line.",
                )


def preflight(ctx: Ctx, fmt: str, *, root: Path | None = None) -> dict:
    result = guide(fmt) | {"missing": [], "blocked": None}
    if restricted(ctx):
        result["blocked"] = (
            "This project hides part of the recording. The zip would include the original. Save the finished video instead."
        )
    elif not ctx.w("edl.json").exists() or not ctx.w("ingest.json").exists():
        result["blocked"] = "The edit is missing. Run the project again before exporting."
    else:
        tl = build(ctx)
        _check_paths(ctx, tl, root)
        result["missing"] = [Path(m).name for m in tl.media() if Path(m) != tl.caption_picture and not Path(m).is_file()]
        result["limits"].extend(tl.notes)
    return result


def export_zip(
    ctx: Ctx, fmt: str, dst: Path, *, progress: Callable[[int, int], None] | None = None, root: Path | None = None
) -> dict:
    """Pack one copy of each recording, cleaning source tags before adding any recording."""
    from . import privacy  # noqa: PLC0415
    from .pipeline import run_lock  # noqa: PLC0415

    with run_lock(ctx.outdir):
        if why := restricted(ctx):
            raise RushesError(
                "usage",
                f"This project is restricted ({why}). The zip would include the original recording.",
                fix=privacy.EXPORT_FIX,
            )
        dst.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dst.parent, prefix=".timeline-") as tmp:
            part = Path(tmp) / "project.zip"
            result = _pack(ctx, fmt, part, progress, root)
            if restricted(ctx):
                raise RushesError("usage", "This project is restricted.", fix=privacy.EXPORT_FIX)
            put_in_place(part, dst)
            return result | {"file": str(dst), "size": dst.stat().st_size}


def _pack(ctx: Ctx, fmt: str, part: Path, progress: Callable[[int, int], None] | None, root: Path | None) -> dict:
    tl = build(ctx, bake_moves=fmt in ("resolve", "kdenlive"))
    _check_paths(ctx, tl, root)
    urls = _targets(tl)
    missing, withheld = [], []
    shown = owed.of_run(ctx.outdir, ctx.p)
    owed.refuse_unknown(shown)
    credits = owed.block(shown, 1 << 30)
    files = {}
    if FORMATS[fmt] == "fcpxml":
        lang = str(ctx.p("transcribe.language", "en") or "en").split("-")[0].lower()
        files["timeline.fcpxml"] = fcpxml(tl, urls, "en" if lang == "auto" else lang)
    if fmt == "premiere":
        files["timeline.xml"] = xmeml(tl, urls)
    if fmt in ("resolve", "kdenlive"):
        files["timeline.otio"] = otio_json(tl, urls)
    info = guide(fmt)
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for name, data in files.items():
            z.writestr(name, data)
        if credits:
            z.writestr("credits.txt", credits + "\n")
        if tl.captions:
            z.write(tl.captions, "captions.srt")
        elif cap := next((t for t in tl.tracks if t.kind == "caption"), None):
            import pysubs2  # noqa: PLC0415

            subs = pysubs2.SSAFile()
            for c in cap.clips:
                subs.append(
                    pysubs2.SSAEvent(start=round(c.start * 1000 / tl.fps), end=round(c.end * 1000 / tl.fps), text=c.meta["text"])
                )
            z.writestr("captions.srt", subs.to_string("srt"))
        for i, (m, rel) in enumerate(urls.items()):
            if progress:
                progress(i, len(urls))
            path = Path(m)
            if path == tl.caption_picture:
                path = part.parent / "captions.mov"
                _render_captions(ctx, tl, path)
            elif not path.is_file():
                missing.append(m)
                continue
            if not _tagged(str(path)):
                z.write(path, rel, compress_type=zipfile.ZIP_STORED)
                continue
            clean = part.parent / f"recording{path.suffix}"
            try:
                if clean_copy(path, clean):
                    z.write(clean, rel, compress_type=zipfile.ZIP_STORED)
                else:
                    withheld.append(m)
            finally:
                clean.unlink(missing_ok=True)
        if progress:
            progress(len(urls), len(urls))
        lines = [info["editor"], *info["steps"], "", *info["limits"], *tl.notes]
        lines.extend(f"Relink {Path(m).name} at {urls[m]}" for m in missing + withheld)
        z.writestr("README.txt", "\n".join(lines) + "\n")
    return info | {
        "format": fmt,
        "timeline": "timeline.otio" if fmt == "resolve" else next(iter(files)),  # historical machine-readable result
        "open_first": next(iter(files)),
        "timelines": list(files),
        "tracks": {t.name: len(t.clips) for t in tl.tracks},
        "frames": tl.frames,
        "fps": tl.fps,
        "media": len(urls) - len(missing) - len(withheld),
        "missing": missing,
        "withheld": withheld,
        "captions": any(t.kind == "caption" for t in tl.tracks),
        "credits": credits,
        "notes": tl.notes,
    }
