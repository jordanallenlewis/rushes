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
one of them with every media file under ``media/`` (relative paths) and the caption
sidecar. What each format keeps is listed in docs/how-to/nle-export.md.

Invariants:
- Delivery holds, bumpers and overlapping beds retain master frames across formats. Test: tests/test_nle_export.py::test_finished_master_round_trip
- Offline media keep relative relink targets. Test: tests/test_nle_export.py::test_missing_media_stays_relative
- Every clip sits at the frame the plan gives it (master time), and a re-read gives the plan's clip counts back. Test: tests/test_nle_export.py::test_otio_round_trip_matches_the_plan
- In FCPXML every connected clip sits at its plan frame through its parent's local time, on a frame boundary. Test: tests/test_nle_export.py::test_fcp_zip_fcpxml_round_trip_with_relative_media
- A recording's location, device and time data never goes into the zip. Test: tests/test_source_tags.py::test_the_recordings_in_an_nle_zip_are_cleaned_without_a_new_encode
- A restricted project (a scan drop, a redaction) is never exported: the files point at the original media. Test: tests/test_nle_export.py::test_a_restricted_project_is_not_exported
"""

from __future__ import annotations

import json
import os
import subprocess
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape

from . import languages
from .artifacts import read_artifact
from .contract import RushesError
from .footage import owed
from .media import fps_rational, probe
from .source_tags import carries_source_tags, clean_copy
from .timeline import from_dicts, master_offset_s, output_fps
from .util import put_in_place

if TYPE_CHECKING:
    from .pipeline import Ctx

LAYERED = "timeline-layered.otio"  # out/: written by the render with render.export_timeline = "layered"
FORMATS = {"premiere": "xmeml", "resolve": "otio", "fcp": "fcpxml", "kdenlive": "otio"}  # privacy.EXPORTS: their zips
# overlay owner -> (track order, family name); unknown owners are graphics
FAMILIES = {"broll": (2, "B-roll"), "camoverlay": (3, "inserts"), "layout": (3, "inserts")}
GRAPHICS = (4, "graphics")
KEY_STEP = 4  # frames between sampled move keyframes: NLEs interpolate linearly, the moves ease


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
            lane = Track(f"{'V' if kind == 'video' else 'A'}{order} {family}{'' if n == 1 else f' {n}'}", kind)
            tracks.append(lane)
        lane.clips.append(c)
    return tracks


def _cut(ctx: Ctx, edl: dict, ing: dict, fps: float, off: int) -> list[Clip]:
    out = []
    for i, p in enumerate(from_dicts(edl["pieces"], fps)):
        src = str(ing.get(p.rush) or ing["main"])
        meta = {"piece": i, "rush": p.rush, "src0": p.src0, "src1": p.src1} | ({"copy": True} if p.copy else {})
        out.append(Clip(Path(src).name, src, off + p.f0, p.frames, round(p.src0 * fps), meta))
    intro, intro_file = edl.get("intro") or {}, str(ctx.p("render.intro") or "")
    if intro_file and intro.get("place") == "after_hook":
        f = str(Path(intro_file).expanduser())
        out.append(Clip(Path(f).name, f, off + int(intro["at_frame"]), int(intro["frames"]), 0, {"intro": "after_hook"}))
    elif intro_file and off:  # an intro joined in front: the master offset is its length
        f = str(Path(intro_file).expanduser())
        out.append(Clip(Path(f).name, f, 0, off, 0, {"intro": "start"}))
    return sorted(out, key=lambda c: c.start)


def _moves(ctx: Ctx, cut: list[Clip], off: int, *, batch: bool = False) -> int:
    """Sample each camera move onto the V1 clips it spans as (clip frame, scale, centre x, centre y) keyframes."""
    from .render.moves_io import load_segments  # noqa: PLC0415

    segs = load_segments(ctx)
    if batch and segs:
        from .native.exact import pick
        from .native.render import nle_keys

        keys = pick("nle_keys", lambda: nle_keys(cut, segs, off, KEY_STEP), lambda: _keyframes(cut, segs, off), strict=True)
    else:
        keys = _keyframes(cut, segs, off)
    for c, row in zip(cut, keys, strict=True):
        c.keyframes[:] = row
    return len(segs)


def _keyframes(cut: list[Clip], segs: list, off: int) -> list:
    out = [list(c.keyframes) for c in cut]

    def key(f: int, value: tuple[float, float, float]) -> None:
        for i, c in enumerate(cut):
            if c.start <= off + f < c.end and "piece" in c.meta:
                out[i].append((off + f - c.start, *(round(v, 5) for v in value)))
                break

    for s in segs:
        for f in sorted({*range(s.f0, s.f1, KEY_STEP), s.f1 - 1}):
            key(f, s.at(f))
        for f in (s.f0 - 1, s.f1):  # outside a move the picture is at rest: NLEs would hold the last keyframe
            if f >= 0 and not any(o.f0 <= f < o.f1 for o in segs):
                key(f, (1.0, 0.5, 0.5))
    return [sorted(row) for row in out]


def _overlays(ctx: Ctx, fps: float, off: int) -> list[Track]:
    from . import overlays as overlays_mod  # noqa: PLC0415

    fam: dict[tuple[int, str], list[Clip]] = {}
    for o in overlays_mod.composited(overlays_mod.load(ctx)):
        if not o.get("clip"):
            continue
        f0, f1 = round(float(o["out0"]) * fps), round(float(o["out1"]) * fps)
        fade = o.get("fade") or {}
        b = o.get("box") or {}
        meta = {k: o[k] for k in ("id", "kind", "owner", "z", "reason", "style", "layer") if o.get(k) is not None}
        clip = Clip(
            Path(o["clip"]).name,
            str(o["clip"]),
            off + f0,
            f1 - f0,
            0,
            meta,
            fade_in=round(float(fade.get("in", 0)) * fps),
            fade_out=round(float(fade.get("out", 0)) * fps),
            box=(float(b.get("x", 0)), float(b.get("y", 0)), float(b.get("w", 1)), float(b.get("h", 1))),
        )
        fam.setdefault(FAMILIES.get(str(o.get("owner")), GRAPHICS), []).append(clip)
    return [t for key in sorted(fam) for t in _lanes(fam[key], *key)]


def _captions(ctx: Ctx, fps: float) -> tuple[Track | None, Path | None]:
    srt = ctx.o("captions.srt")
    if not srt.exists():
        return None, None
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
    runtime = round(float(edl.get("runtime") or 0) * fps)
    decided = ((aj.get("sound") or {}).get("asked") or {}).get("music")  # for this one video, instead of the profile's
    if ctx.p("audio.music") and not decided:
        p = Path(str(ctx.p("audio.music"))).expanduser()
        laid = ctx.w("music_bed.wav")
        if aj.get("music_bed") and laid.exists():  # cut or moved to fit this video: that sound, not the file
            return _looped(p.name, laid, off, runtime, fps, {"bed": "audio.music"})
        skip = float((aj.get("music_bed") or {}).get("start_s") or 0.0)
        return _looped(p.name, p, off, runtime, fps, {"bed": "audio.music"}, skip)
    levels = ((aj.get("sound") or {}).get("levels") or {}).get("music") or {}
    fades = levels.get("fades") or []
    out = []
    for r in levels.get("runs") or []:
        a = assets.get(str(r.get("track")))
        if a is None:
            continue
        f0, f1 = round(float(r["t0"]) * fps), round(float(r["t1"]) * fps)
        clips = _looped(a.path.name, a.path, off + f0, f1 - f0, fps, {"track": a.id})
        for c in clips:
            c.gain_db = float(r.get("gain_db") or 0.0)
        for fd in fades:  # a run starts where its fade (or crossfade) in starts and ends where its fade out ends
            g0, g1 = round(float(fd["t0"]) * fps), round(float(fd["t1"]) * fps)
            if fd["kind"] in ("in", "crossfade") and abs(g0 - f0) <= 1:
                clips[0].fade_in = min(clips[0].frames, max(clips[0].fade_in, g1 - f0))
            if (fd["kind"] == "crossfade" and abs(g1 - f1) <= 1) or (fd["kind"] == "out" and f0 < g0 < f1):
                clips[-1].fade_out = min(clips[-1].frames, max(clips[-1].fade_out, f1 - g0))
        out += clips
    return out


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


def build(ctx: Ctx, *, bake_moves: bool = False, _batch: bool = False) -> Layered:
    """The run's decisions as tracks, every clip at its master-time frame."""
    edl, ing = _read(ctx, "edl.json"), _read(ctx, "ingest.json")
    master = read_artifact(ctx.o("master.json"), "master") if ctx.o("master.json").exists() else None
    fps = float(fps_rational(output_fps(edl, ing)))
    off = round(master_offset_s(edl, master) * fps)
    W = int((master or {}).get("width") or ctx.p("render.width") or 1920)
    H = int((master or {}).get("height") or ctx.p("render.height") or 1080)
    cut = _cut(ctx, edl, ing, fps, off)
    heard_at = {i: (round(p.sound0 * fps), round(p.sound1 * fps)) for i, p in enumerate(from_dicts(edl["pieces"], fps))}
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
    notes = []
    if n := _moves(ctx, cut, off, batch=_batch):
        notes.append(f"{n} camera move(s) as scale/centre keyframes on V1")
    tracks = [Track("V1 cut", "video", cut), *_overlays(ctx, fps, off)]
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
    cap, srt = _captions(ctx, fps)
    if cap is not None:
        tracks.append(cap)
    voice = ctx.w("voice_bus.wav")
    bus = voice.exists()
    dialogue = [
        Clip(c.name, c.media, c.start + a, c.frames - a + b, c.src_in + a, dict(c.meta))
        for c in cut
        for a, b in [heard_at.get(c.meta.get("piece"), (0, 0))]  # where a join is split the sound changes beside the picture
        if "hold" not in c.meta and (not bus or c.meta.get("intro") == "start" or c.meta.get("outro"))
    ]
    if bus:
        dialogue.append(Clip(voice.name, str(voice), off, runtime, 0, {"bus": "voice"}))
    tracks.append(Track("A1 voice", "audio", sorted(dialogue, key=lambda c: c.start)))
    assets = {}
    if _read(ctx, "audio.json") or _read(ctx, "sfx.json"):
        from .audio import soundrun  # noqa: PLC0415

        assets = {a.id: a for a in soundrun.catalogue(ctx)}
    music = _music(ctx, edl, fps, off, assets)
    if music:
        tracks += _lanes(music, 2, "music", "audio")
    sfx = _sfx(ctx, fps, off, assets)
    if sfx:
        tracks += _lanes(sfx, 3, "SFX", "audio")
    return Layered(fps, W, H, tracks, srt, notes)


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


def _ref(c: Clip, url: str | None) -> dict:
    if c.media is None:
        return {
            "OTIO_SCHEMA": "GeneratorReference.1",
            "metadata": {},
            "name": c.name,
            "available_range": None,
            "available_image_bounds": None,
            "generator_kind": "rushes.caption",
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
        "available_range": None,
        "available_image_bounds": None,
        "target_url": url,
    }


def otio_json(tl: Layered, urls: dict[str, str] | None = None) -> str:
    """The timeline as OpenTimelineIO JSON (Timeline.1). ``urls``: media path -> what to write (relative paths in a
    zip); default the path itself. Rushes data rides in each clip's ``metadata["rushes"]``."""
    urls = urls or {}
    kinds = {"video": "Video", "audio": "Audio", "caption": "Video"}
    tracks = []
    for t in tl.tracks:
        items, at = [], 0
        for c in t.clips:
            if c.start > at:
                items.append(_item("Gap.1", "", _tr(0, c.start - at, tl.fps), {}))
            r = {"frame": c.start} | c.meta
            if c.fade_in or c.fade_out:
                r |= {"fade_in_frames": c.fade_in, "fade_out_frames": c.fade_out}
            if c.gain_db:
                r["gain_db"] = round(c.gain_db, 2)
            if c.keyframes:
                r["keyframes"] = [{"frame": f, "scale": s, "center": [x, y]} for f, s, x, y in c.keyframes]
            if c.box != (0.0, 0.0, 1.0, 1.0):
                r["box"] = dict(zip("xywh", c.box, strict=True))
            clip = _item("Clip.2", c.name, _tr(c.src_in, c.frames, tl.fps), {"rushes": r})
            clip["media_references"] = {"DEFAULT_MEDIA": _ref(c, urls.get(c.media, c.media) if c.media else None)}
            clip["active_media_reference_key"] = "DEFAULT_MEDIA"
            items.append(clip)
            at = c.end
        tr = _item("Track.1", t.name, None, {"rushes": {"family": t.kind}})
        tr["children"], tr["kind"] = items, kinds[t.kind]
        tr["enabled"] = t.enabled
        tracks.append(tr)
    stack = _item("Stack.1", "tracks", None, {})
    stack["children"] = tracks
    doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "metadata": {"rushes": {"width": tl.width, "height": tl.height, "fps": tl.fps, "notes": tl.notes}},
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


def _motion(c: Clip) -> str:
    """Basic Motion: scale in percent, centre with (0, 0) the frame centre and +-0.5 its edges. A move zooms by
    ``s`` about the source point (cx, cy), which lands in the frame centre: the picture shifts by (0.5 - c) * s."""
    if c.keyframes:
        sk = [(f, f"{s * 100:.3f}") for f, s, _x, _y in c.keyframes]
        ck = [(f, _point((0.5 - x) * s, (0.5 - y) * s)) for f, s, x, y in c.keyframes]
        f0, s0, x0, y0 = c.keyframes[0]
        return _effect(
            "Basic Motion",
            "basic",
            "motion",
            "motion",
            "video",
            _param("scale", "Scale", 0, 1000, f"{s0 * 100:.3f}", sk)
            + _param("center", "Center", -100, 100, _point((0.5 - x0) * s0, (0.5 - y0) * s0), ck),
        )
    if c.box != (0.0, 0.0, 1.0, 1.0):  # an overlay rendered at its box size, shown at 100 % where the box is
        x, y, w, h = c.box
        return _effect(
            "Basic Motion",
            "basic",
            "motion",
            "motion",
            "video",
            _param("scale", "Scale", 0, 1000, "100", [])
            + _param("center", "Center", -100, 100, _point(x + w / 2 - 0.5, y + h / 2 - 0.5), []),
        )
    return ""


def _fades(c: Clip, audio: bool) -> str:
    if not (c.fade_in or c.fade_out or (audio and c.gain_db)):
        return ""
    full = 10 ** (c.gain_db / 20) if audio else 100.0
    keys = []
    if c.fade_in:
        keys += [(0, 0.0), (c.fade_in, full)]
    if c.fade_out:
        keys += [(c.frames - c.fade_out, full), (c.frames, 0.0)]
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
    n = 0

    def item(c: Clip, audio: bool) -> str:
        nonlocal n
        n += 1
        src = c.media or ""
        fid = files.get(src)
        if fid is None:
            fid = files[src] = f"file-{len(files) + 1}"
            url = urls.get(src) or Path(src).resolve().as_uri().replace("file:///", "file://localhost/")
            fdef = (
                f'<file id="{fid}"><name>{escape(Path(src).name)}</name><pathurl>{escape(url)}</pathurl>{rate}'
                f"<media>{'<audio/>' if audio else '<video/>'}</media></file>"
            )
        else:
            fdef = f'<file id="{fid}"/>'
        meta = escape(json.dumps(c.meta, sort_keys=True))
        return (
            f'<clipitem id="clipitem-{n}"><name>{escape(c.name)}</name><enabled>TRUE</enabled>{rate}'
            f"<start>{c.start}</start><end>{c.end}</end><in>{c.src_in}</in><out>{c.src_in + c.frames}</out>"
            f"{fdef}{'' if audio else _motion(c)}{_fades(c, audio)}<comments><mastercomment1>{meta}</mastercomment1>"
            f"</comments></clipitem>"
        )

    def track(t: Track, audio: bool) -> str:
        return f"<track><name>{escape(t.name)}</name>" + "".join(item(c, audio) for c in t.clips if c.media) + "</track>"

    video = "".join(track(t, False) for t in tl.tracks if t.kind == "video")
    audio = "".join(track(t, True) for t in tl.tracks if t.kind == "audio")
    fmt = (
        f"<format><samplecharacteristics>{rate}<width>{tl.width}</width><height>{tl.height}</height>"
        f"<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5">'
        f'<sequence id="sequence-1"><name>rushes edit</name><duration>{tl.frames}</duration>{rate}'
        f"<media><video>{fmt}{video}</video><audio>{audio}</audio></media></sequence></xmeml>\n"
    )


# ------------------------------------------------------------------------------------------------- Final Cut Pro (FCPXML)
AUDIO_ROLES = {"A1": "dialogue", "A2": "music", "A3": "effects"}  # FCP's built-in roles, by track number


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

    # assets: one per media file, as long as the furthest frame any clip uses of it
    uses: dict[str, dict] = {}
    for t in tl.tracks:
        for c in t.clips:
            if c.media:
                u = uses.setdefault(c.media, {"id": f"r{len(uses) + 2}", "frames": 0, "video": False, "audio": False})
                u["frames"] = max(u["frames"], c.src_in + c.frames)
                u["video" if t.kind == "video" else "audio"] = True
                u["audio"] |= t.name.startswith("V1")  # the camera file carries the voice A1 may take from it
    res = [f'<format id="r1" frameDuration="{tm(1)}" width="{tl.width}" height="{tl.height}"/>']
    for m, u in uses.items():
        url = urls.get(m) or Path(m).resolve().as_uri()
        a = ' hasVideo="1" format="r1"' if u["video"] else ""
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
            sk = "".join(f'<keyframe time="{tm(c.src_in + f)}" value="{s:.5f} {s:.5f}"/>' for f, s, _x, _y in c.keyframes)
            pk = "".join(
                f'<keyframe time="{tm(c.src_in + f)}" value="{pos((0.5 - x) * s, (0.5 - y) * s)}"/>' for f, s, x, y in c.keyframes
            )
            return (
                f'<adjust-transform><param name="position"><keyframeAnimation>{pk}</keyframeAnimation></param>'
                f'<param name="scale"><keyframeAnimation>{sk}</keyframeAnimation></param></adjust-transform>'
            )
        if c.box != (0.0, 0.0, 1.0, 1.0):  # rendered at the box's size: shown at 100 % with its centre on the box
            x, y, w, h = c.box
            return f'<adjust-transform position="{pos(x + w / 2 - 0.5, y + h / 2 - 0.5)}" scale="1 1"/>'
        return ""

    def blend(c: Clip) -> str:
        if not (c.fade_in or c.fade_out):
            return ""
        keys = ([(0, 0), (c.fade_in, 1)] if c.fade_in else []) + (
            [(c.frames - c.fade_out, 1), (c.frames, 0)] if c.fade_out else []
        )
        k = "".join(f'<keyframe time="{tm(c.src_in + f)}" value="{v}"/>' for f, v in keys)
        return f'<adjust-blend amount="1"><param name="amount"><keyframeAnimation>{k}</keyframeAnimation></param></adjust-blend>'

    def volume(c: Clip) -> str:
        if not (c.fade_in or c.fade_out or c.gain_db):
            return ""
        fades = (f'<fadeIn type="easeIn" duration="{tm(c.fade_in)}"/>' if c.fade_in else "") + (
            f'<fadeOut type="easeIn" duration="{tm(c.fade_out)}"/>' if c.fade_out else ""
        )
        param = f'<param name="amount">{fades}</param>' if fades else ""
        return f'<adjust-volume amount="{round(c.gain_db, 2):g}dB">{param}</adjust-volume>'

    def clip(t: Track, c: Clip, offset: int, lane: int | None, inner: str = "") -> str:
        audio = t.kind == "audio"
        a = f' lane="{lane}"' if lane is not None else ""
        a += f' audioRole="{AUDIO_ROLES.get(t.name.split()[0], "effects")}"' if audio else ""
        return (
            f'<asset-clip ref="{uses[c.media]["id"]}"{a} offset="{tm(offset)}" name="{_attr(c.name)}" '
            f'start="{tm(c.src_in)}" duration="{tm(c.frames)}" srcEnable="{"audio" if audio else "video"}">'
            f"{note(t, c)}{'' if audio else transform(c) + blend(c)}{volume(c) if audio else ''}{inner}</asset-clip>"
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
    video = [t for t in tl.tracks[1:] if t.kind == "video"]
    lanes = {t.name: i + 1 for i, t in enumerate(video)}
    lanes |= {t.name: len(video) + 1 for t in tl.tracks if t.kind == "caption"}
    lanes |= {t.name: -(i + 1) for i, t in enumerate(t for t in tl.tracks if t.kind == "audio")}
    n = 0
    for t in tl.tracks[1:]:
        for c in t.clips:
            if c.media is None and t.kind != "caption":
                continue
            k = next((i for i, s in enumerate(spine) if s[0] <= c.start < s[0] + s[1]), len(spine) - 1)
            p0, _pn, pstart, _pc = spine[k]
            local = pstart + c.start - p0
            n += 1
            inner[k].append(caption(t, c, local, lanes[t.name], n) if t.kind == "caption" else clip(t, c, local, lanes[t.name]))
    items = []
    for (p0, pn, pstart, c), kids in zip(spine, inner, strict=True):
        if c is None:
            items.append(f'<gap name="Gap" offset="{tm(p0)}" start="{tm(pstart)}" duration="{tm(pn)}">{"".join(kids)}</gap>')
        else:
            items.append(clip(v1, c, p0, None, "".join(kids)))
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.9">'
        f'<resources>{"".join(res)}</resources><library><event name="rushes"><project name="rushes edit">'
        f'<sequence format="r1" duration="{tm(tl.frames)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" '
        f'audioRate="48k"><spine>{"".join(items)}</spine></sequence></project></event></library></fcpxml>\n'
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
    tl = build(ctx, bake_moves=True, _batch=True)
    dst.write_text(otio_json(tl, {m: r for m in tl.media() if (r := _relative(m, dst.parent))}), encoding="utf-8")
    return dst


def _tagged(media: str) -> bool:
    """Does this file carry what a camera or phone wrote into it? A file ffprobe cannot read is no recording."""
    try:
        return carries_source_tags(probe(media))
    except (subprocess.CalledProcessError, ValueError):
        return False


def export_zip(
    ctx: Ctx,
    fmt: str,
    dst: Path,
    *,
    source: Callable[[Path], Path] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict:
    """A zip for ``fmt`` (``FORMATS``): the timeline, every media file under ``media/`` (relative paths, stored, not
    recompressed) and ``captions.srt``. A recording goes in as a stream copy without its location, device and time data
    (`rushes.source_tags`), or not at all. The credits that pictures of others ask for go along as ``credits.txt``.
    The studio supplies a private path for each source so the zip reads the file it checked. Returns what went in."""
    kind = FORMATS[fmt]
    if why := restricted(ctx):
        from . import privacy  # noqa: PLC0415

        raise RushesError("usage", f"no editable-timeline export: the project is restricted ({why})", fix=privacy.EXPORT_FIX)
    tl = build(ctx, bake_moves=kind == "otio", _batch=True)
    urls, names, missing, withheld = {}, set(), [], []
    files = {}
    for m in tl.media():
        p = Path(m)
        files[m] = source(p) if source else p
        if not files[m].is_file():
            missing.append(m)
        name = p.name
        i = 1
        while name.casefold() in names:
            i += 1
            name = f"{p.stem}-{i}{p.suffix}"
        names.add(name.casefold())
        urls[m] = f"media/{name}"
    if kind == "fcpxml":
        text, timeline = fcpxml(tl, urls, languages.confirmed(ctx) or "und"), "timeline.fcpxml"
    elif kind == "xmeml":
        text, timeline = xmeml(tl, urls), "timeline.xml"
    else:
        text, timeline = otio_json(tl, urls), "timeline.otio"
    shown = owed.of_run(ctx.outdir, ctx.p)
    owed.refuse_unknown(shown)
    credits = owed.block(shown, 1 << 30)
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        z.writestr(timeline, text)
        if credits:
            z.writestr("credits.txt", credits + "\n")
        if tl.captions is not None:
            z.write(source(tl.captions) if source else tl.captions, "captions.srt")
        for i, (m, rel) in enumerate(urls.items()):
            if progress:
                progress(i, len(urls))
            if m in missing:
                continue
            if not _tagged(str(files[m])):
                z.write(files[m], rel, compress_type=zipfile.ZIP_STORED)
                continue
            clean = dst.with_name(f".{dst.stem}.media{Path(m).suffix}")  # one recording at a time: they are large
            try:
                if clean_copy(files[m], clean):
                    z.write(clean, rel, compress_type=zipfile.ZIP_STORED)
                else:
                    withheld.append(m)
            finally:
                clean.unlink(missing_ok=True)
    put_in_place(part, dst)
    return {
        "file": str(dst),
        "format": fmt,
        "timeline": timeline,
        "tracks": {t.name: len(t.clips) for t in tl.tracks},
        "frames": tl.frames,
        "fps": tl.fps,
        "media": len(urls) - len(missing) - len(withheld),
        "missing": missing,
        "withheld": withheld,
        "captions": tl.captions is not None,
        "credits": credits,
        "notes": tl.notes,
    }
