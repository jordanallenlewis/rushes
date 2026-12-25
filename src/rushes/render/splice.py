"""Make only the seconds of the master that changed again, and copy the rest (#850).

A finished master is a row of stretches that each start with a key frame and need nothing before it. For every stretch
`note` writes down what drew it: the filter graph and the inputs of its windows (the ones `compose_window` runs, so a
new setting is in it by itself), what is in those files, the captions seen in it, the fades. The next render of the same
project works the same out for the edit as it is now. A stretch that says the same is copied out of the old master, packet
by packet; the others are drawn and encoded with the same encoder settings and joined in between. The sound is copied
when the finished mix is the same, else it alone is encoded again.

`again` gives up, and the caller renders everything, whenever something is not certain: other settings, another encoder,
another version of the code or of ffmpeg, a master that was touched, a change over an intro or outro clip, more than
`MOST` of the video changed, or a joined file whose frames do not stand exactly where a whole render puts them.

A stretch is as long as the encoder makes it (250 frames at most with the default one), so a change of two seconds makes
up to two stretches again.

Invariants:
- A changed caption, clip or join makes only its own stretches again, every other frame is copied bit for bit. Test: tests/test_render_splice.py::test_one_change_makes_only_its_seconds_again
- What is made again looks like a whole render. Test: tests/test_render_splice.py::test_the_joined_master_looks_like_a_whole_render
- Anything uncertain renders everything. Test: tests/test_render_splice.py::test_uncertain_means_a_whole_render
"""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import mezzanine
from ..cache import code_fingerprint, hashes_memo, rush_hash
from ..hardware import EncoderChoice
from ..media import conformed_frame_count, fps_rational, probe, video_stream
from ..pipeline import tool_fingerprint
from ..util import log, out, put_in_place, vhash
from . import ff, sound_peaks, watermark
from .compose import STILL_SUFFIXES, compose_window, concat_windows, hold_frame, join_audio, output_pts, window_graph
from .windows import Window, limit_runs, split_range

if TYPE_CHECKING:
    from ..pipeline import Ctx
    from ..stages.render import Scene

NOTE = "master-parts.json"  # work/: what each stretch of the finished master was drawn from
FORMAT = 1
MOST = 0.8  # of the video: past this a whole render is as quick, and gives one unbroken encode
CLIPS = ("clip", "inside")
JOIN_S = 3.0  # about what looking at the old master and joining costs
LEANS = ("libx265",)  # its later key frames are no clean start: a join does not play
CHECK_S = 1.0  # decoded around every join before the file counts


# ---------------------------------------------------------------------------------------------------- the whole master
@dataclass(frozen=True)
class Span:
    """Frames ``[m0, m1)`` of the master: the ``edit`` (from its frame ``e0``), its first picture held before it
    (``first``), its last one held after it (``last``), an intro or outro ``clip``, or an intro ``inside`` the edit."""

    m0: int
    m1: int
    kind: str
    e0: int = 0
    clip: Path | None = None


@dataclass
class Whole:
    """Everything a delivery is made of, known before anything is drawn."""

    scene: Scene
    spans: list[Span]
    frames: int
    fades: list[str]
    mark: Callable[[float], str] | None  # the filter that draws the brand mark, from the time of the first picture on
    mix: Path
    bitrate: str
    colour: Any
    transition: int  # frames an intro or outro is mixed with the edit on each side
    result: dict  # what the render reports, without the encoder
    clips: dict | None = None  # what the overlay clips show, once read
    whole_s: float | None = None  # how long the last whole render took

    @property
    def rate(self) -> Fraction:
        return fps_rational(self.scene.fps)


def _layout(edit: int, lead: int, gap: tuple[int, int] | None, tail: int, clips: dict[str, tuple[Path, int]]) -> list[Span]:
    spans, at = [], 0
    if "intro" in clips and gap is None:
        clip, n = clips["intro"]
        spans.append(Span(0, n, "clip", clip=clip))
        at = n
    elif lead:
        spans.append(Span(0, lead, "first"))
        at = lead
    a, b = gap or (edit, edit)
    spans.append(Span(at, at + a, "edit", 0))
    if gap:
        spans += [Span(at + a, at + b, "inside", clip=clips["intro"][0]), Span(at + b, at + edit, "edit", b)]
    at += edit
    if tail:
        spans.append(Span(at, at + tail, "last"))
        at += tail
    if "outro" in clips:
        clip, n = clips["outro"]
        spans.append(Span(at, at + n, "clip", clip=clip))
    return [s for s in spans if s.m1 > s.m0]


def whole_of(ctx: Ctx, scene: Scene, writer: str | None) -> Whole:
    from .. import join_style as J  # noqa: PLC0415
    from ..stages import render as R  # noqa: PLC0415
    from ..timeline import intro_frame_range  # noqa: PLC0415

    edl, fps, S = scene.edl, scene.fps, scene.sources
    f = float(fps_rational(fps))
    edit = round(float(edl["runtime"]) * f)
    clips = {role: (clip, conformed_frame_count(clip, fps)) for role, clip in R._bumpers(ctx)}
    after_hook = "intro" in clips and (edl.get("intro") or {}).get("place") == "after_hook"
    gap = intro_frame_range(edl) if after_hook else None
    tail = R.tail_pad_frames(edl, fps)
    spans = _layout(edit, R.lead_pad_frames(edl, fps), gap, tail, clips)
    head = spans[0].m1 if spans[0].kind != "edit" else 0
    join_s = J.join_s(ctx.p, "bumper")
    fades = R.edit_fades(edl, f, head, edit, set(clips), after_hook, join_s)
    mark = watermark.from_ctx(ctx)
    skip = [(s.m0 / f, s.m1 / f) for s in spans if s.kind in CLIPS]
    shown = {i for w in windows(scene, 0, edit) for i in w.overlays}
    shown |= {i for w in split_range(edit, edit + tail, fps, scene.overlays) for i in w.overlays}
    mix = R.master_audio(ctx)
    result = {
        "path": "windows",
        "overlay_ids": sorted(shown),
        "mix": f"work/{mix.name}",
        "mezzanine": scene.enc.encoder,
        "mezzanine_writer": writer,
        "mezzanine_pieces": len(scene.mezz),
        "frames": spans[-1].m1,
    }
    return Whole(
        scene=scene,
        spans=spans,
        frames=spans[-1].m1,
        fades=fades,
        mark=partial(watermark.chain, mark, S.width, S.height, skip) if mark else None,
        mix=mix,
        bitrate=str(ctx.p("render.audio_bitrate", "384k")),
        colour=S.col,
        transition=max(1, round(join_s * fps / 2)) if clips and join_s > 0 else 0,
        result=result,
    )


def windows(scene: Scene, f0: int, f1: int) -> list[Window]:
    """The windows of edit frames ``[f0, f1)`` alone, split by nothing outside them."""
    from ..stages import render as R  # noqa: PLC0415

    ws = split_range(f0, f1, scene.fps, [*scene.overlays, *scene.blur])
    ws = R._without_intro_gap(ws, scene.edl.get("intro"), scene.fps)
    return limit_runs(ws, [p.f0 for p in scene.pieces], scene.fps, R.MAX_RUNS)


# --------------------------------------------------------------------------------------------- what a stretch is made of
def _seconds(stamp: str) -> float:
    h, m, s = stamp.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


class Captions:
    """The captions file in parts: what holds for all of it, and each line with the time it is seen."""

    def __init__(self, ass: Path | None):
        self.head, self.lines = [], []
        for line in ass.read_text(encoding="utf-8").splitlines() if ass else []:
            if line.startswith("Dialogue:"):
                _layer, start, end, _rest = line[len("Dialogue:") :].split(",", 3)
                self.lines.append((_seconds(start), _seconds(end), line))
            else:
                self.head.append(line)

    def seen(self, t0: float, t1: float) -> list[str]:
        return [line for a, b, line in self.lines if a <= t1 and b >= t0]


class Made:
    """What the frames of a master are made of, as text that is equal when the frames are."""

    def __init__(self, ctx: Ctx, whole: Whole, clips: dict | None = None):
        self.ctx, self.w, self.memo = ctx, whole, hashes_memo(ctx.outdir)
        self.captions = Captions(whole.scene.ass)
        S = whole.scene.sources
        self.sources = replace(S, fontsdir="fonts" if S.fontsdir else None)
        listed = (mezzanine.load_manifest(ctx) or {}).get("pieces", {}) if whole.scene.mezz else {}
        keys = {str(p): listed.get(mezzanine.piece_name(k), {}).get("cache_key") for k, p in whole.scene.mezz.items()}
        self.known = {p: key for p, key in keys.items() if key}  # these files are named by what is in them
        self.clips = clips if clips is not None else {}  # overlay clip -> [its size and time, what its pictures are]

    def file(self, path: str | Path) -> str:
        path = str(path)
        if path not in self.known:
            self.known[path] = rush_hash(Path(path), self.memo) if Path(path).is_file() else "missing"
        return self.known[path]

    def clip(self, path: str | Path) -> str:
        """The pictures of an overlay clip: a container may carry a new random name each time the same clip is made."""
        path = str(path)
        if path in self.known or Path(path).suffix.lower() in STILL_SUFFIXES or not Path(path).is_file():
            return self.file(path)
        st = Path(path).stat()
        is_, had = [st.st_size, st.st_mtime_ns, st.st_ino], self.clips.get(path)
        if not had or had[0] != is_:
            packets = out(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v:0", "-c", "copy", "-f", "framemd5", "-"])
            self.clips[path] = [is_, vhash([packets, _headers(Path(path))])]
        self.known[path] = self.clips[path][1]
        return self.known[path]

    def everywhere(self) -> str:
        """What holds for every frame: when it changes, everything is made again."""
        ctx, w, S = self.ctx, self.w, self.sources
        fonts = w.scene.sources.fontsdir
        said = [
            FORMAT, code_fingerprint("rushes.stages.render"), tool_fingerprint("ffmpeg"), str(w.rate), S.width, S.height,
            w.scene.enc.cargs, w.scene.enc.pix_fmt, w.colour.args(), w.mark and w.mark(0.0), self.captions.head,
            [self.file(p) for p in sorted(Path(fonts).iterdir()) if p.is_file()] if fonts else None,
        ]  # fmt: skip
        if w.mark and (mark := watermark.from_ctx(ctx)):
            said.append(self.file(mark.image))
        if lut := str(ctx.p("picture.lut", "") or ""):
            said.append(self.file(Path(lut).expanduser()))
        return vhash(said)

    def sound(self) -> str:
        w = self.w
        spans = [[s.kind, s.m1 - s.m0, self.file(s.clip) if s.clip else None] for s in w.spans]
        return vhash([self.file(w.mix), spans, w.bitrate])

    def _window(self, w: Window, captioned: bool) -> list:
        over = {str(self.sources.overlays[i]["clip"]) for i in w.overlays if i not in self.sources.redact}
        inputs, graph = window_graph(w, self.sources, Path("captions.ass") if captioned else None, self.w.scene.enc)
        fps = self.w.scene.fps
        said = self.captions.seen((w.f0 - 1) / fps, (w.f1 + 1) / fps) if captioned else []
        read = [[*i[:-1], (self.clip if i[-1] in over else self.file)(i[-1])] for i in inputs]
        # a hidden area may be painted from a still, which the graph itself opens
        stills = [self.sources.redact[i]["box"].get("patch") for i in w.overlays if i in self.sources.redact]
        return [w.f0, w.f1, read, [self.file(p["file"]) for p in stills if p], graph, said]

    def stretch(self, a: int, b: int) -> str:
        """Master frames ``[a, b)``."""
        w, scene = self.w, self.w.scene
        fps, said = scene.fps, []
        for s in w.spans:
            x, y = max(a, s.m0), min(b, s.m1)
            near = s.kind in CLIPS and max(a, s.m0 - w.transition) < min(b, s.m1 + w.transition)
            if near:
                said.append([s.m0, s.m1, self.file(s.clip or ""), w.transition])
            if y <= x or s.kind in CLIPS:
                continue
            if s.kind == "edit":
                here = s.e0 - s.m0
                said += [self._window(v, scene.ass is not None) for v in windows(scene, x + here, y + here)]
            elif s.kind == "first":
                said.append(["held", s.m0, s.m1, self._window(windows(scene, 0, 1)[0], False)])
            else:
                end = _edit_end(w)
                over = [
                    scene.sources.overlays[i]
                    for v in split_range(end, end + s.m1 - s.m0, fps, scene.overlays)
                    for i in v.overlays
                ]
                said.append(["held", s.m0, s.m1, self._window(windows(scene, end - 1, end)[-1], False)])
                said += [[{k: v for k, v in o.items() if k != "clip"}, self.clip(o["clip"])] for o in over]
        t0, t1 = a / float(w.rate), b / float(w.rate)
        for fade in w.fades:
            m = re.match(r"fade=t=(in|out):st=([\d.]+):d=([\d.]+)", fade)
            if not m or (t0 <= float(m[2]) + float(m[3]) if m[1] == "in" else t1 >= float(m[2])):
                said.append(fade)
        return vhash(said)


def _edit_end(w: Whole) -> int:
    s = [s for s in w.spans if s.kind == "edit"][-1]
    return s.e0 + s.m1 - s.m0


# ---------------------------------------------------------------------------------------------------------- the packets
def _packets(video: Path) -> tuple[list[int], list[bool], Fraction]:
    """Every picture packet in the order it is stored: its time in ticks and whether it is a key frame."""
    raw = json.loads(
        out(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts,flags:stream=time_base", "-of", "json", video])
    )  # fmt: skip
    rows = raw.get("packets") or []
    return [int(p["pts"]) for p in rows], ["K" in p["flags"] for p in rows], Fraction(raw["streams"][0]["time_base"])


def _on_grid(pts: list[int], base: Fraction, rate: Fraction) -> bool:
    """Frame ``n`` is shown at ``n / rate``, for every frame."""
    return all(abs(t - float(n / rate / base)) <= 1 for n, t in enumerate(sorted(pts)))


def stretches(video: Path, rate: Fraction) -> list[tuple[int, int]]:
    """The master in frames ``[a, b)`` that each can be cut out by packets: a key frame first, and nothing stored after
    it is shown before it (an open group of pictures is not cut)."""
    pts, keys, base = _packets(video)
    if not pts or not _on_grid(pts, base, rate):
        return []
    least, cuts = pts[-1], []
    for n in range(len(pts) - 1, -1, -1):
        least = min(least, pts[n])
        if keys[n] and pts[n] == least:
            cuts.append(n)
    cuts.reverse()
    return list(zip(cuts, [*cuts[1:], len(pts)])) if cuts and cuts[0] == 0 else []


def _headers(video: Path) -> str:
    return out(
        [
            *("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_data_hash", "sha256"),
            *("-show_entries", "stream=codec_name,profile,level,width,height,pix_fmt,extradata_hash", "-of", "csv=p=0", video),
        ]
    ).strip()


# ----------------------------------------------------------------------------------------------------- after a render
def _file_id(video: Path, memo: Path) -> str:
    return rush_hash(video, memo)


def note(ctx: Ctx, whole: Whole, info: dict, seconds: float) -> None:
    """Write down what every stretch of the finished master was drawn from, and how long a whole render took
    (``seconds``: this one). Without it the next render makes everything:
    nothing that goes wrong here fails this one."""
    path = ctx.w(NOTE)
    path.unlink(missing_ok=True)
    try:
        master = ctx.o("master.mp4")
        parts = stretches(master, whole.rate)
        if info["frames"] != whole.frames or not parts or parts[-1][1] != whole.frames:
            return
        if (mark := watermark.from_ctx(ctx)) and watermark.moves(mark):
            return  # it plays from the first second on: seconds made alone would show another picture of it
        made = Made(ctx, whole, whole.clips)
        doc = {
            "format": FORMAT,
            "file": _file_id(master, made.memo),
            "everywhere": made.everywhere(),
            "sound": made.sound(),
            "encoder": info["encoder"],
            "layout": [[s.m0, s.m1, s.kind] for s in whole.spans],
            "report": {k: v for k, v in info.items() if k not in ("encoder", "made_again")},
            "parts": [[a, b, made.stretch(a, b)] for a, b in parts],
            "clips": made.clips,
            "rate": str(whole.rate),
            "whole_s": whole.whole_s if "made_again" in info else round(seconds, 1),
        }
        path.write_text(json.dumps(doc), encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - this render is finished and right
        log(f"render: the next change makes the whole video again ({e})")


# ---------------------------------------------------------------------------------------------------- before a render
class _No(Exception):
    """Not certain enough: render everything."""


def again(ctx: Ctx, whole: Whole, choice: EncoderChoice) -> dict | None:
    """Make ``out/master.mp4`` from the one that is there; what the render reports, or None to render everything.
    ``choice``: the encoder a whole render would try first."""
    try:
        return _again(ctx, whole, choice)
    except _No as e:
        if str(e):
            log(f"render: makes the whole video ({e})")
    except Exception as e:  # noqa: BLE001 - whatever it is, a whole render does not need any of this
        log(f"render: could not make only what changed, so it makes the whole video ({e})")
    finally:
        shutil.rmtree(ctx.w("render") / "splice", ignore_errors=True)
    return None


def expected(ctx: Ctx, changes: int | None, lasting: float = 0.0) -> float | None:
    """How long the next render takes, from the last one of the whole video here: its share for ``changes`` changes at
    one moment each that take ``lasting`` seconds together, or all of it (None). None: no whole render was measured."""
    try:
        old = json.loads(ctx.w(NOTE).read_text(encoding="utf-8"))
        whole, parts = float(old["whole_s"]), old["parts"]
        rate = float(Fraction(old.get("rate") or "30"))
        longest, frames = max(b - a for a, b, _ in parts), parts[-1][1]
        if (old.get("encoder") or {}).get("encoder") in LEANS:
            return whole
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None
    share = 1.0 if changes is None else (2 * changes * longest + lasting * rate) / frames  # a moment meets two stretches at most
    return whole if share > MOST else min(whole, whole * share + JOIN_S)


def _again(ctx: Ctx, whole: Whole, choice: EncoderChoice) -> dict:
    master, path = ctx.o("master.mp4"), ctx.w(NOTE)
    if not path.exists() or not master.exists():
        raise _No
    old = json.loads(path.read_text(encoding="utf-8"))
    path.unlink()  # it speaks of a file that is about to go; `note` writes the next one
    made = Made(ctx, whole, old.get("clips"))
    whole.clips, whole.whole_s = made.clips, old.get("whole_s")
    if old.get("format") != FORMAT or old["everywhere"] != made.everywhere():
        raise _No("a setting for every second changed")
    if {k: old["encoder"].get(k) for k in ("encoder", "args")} != {"encoder": choice.encoder, "args": list(choice.cargs)}:
        raise _No("another encoder made the last one")
    if old["file"] != _file_id(master, made.memo):
        raise _No("the finished video was changed by something else")
    if choice.encoder in LEANS:
        raise _No(f"{choice.encoder} lets seconds lean on the ones before them")
    clips = any(s.kind in CLIPS for s in whole.spans)
    if clips and old["layout"] != [[s.m0, s.m1, s.kind] for s in whole.spans]:
        raise _No("the length changed around an intro or outro")
    parts, had = [(a, b) for a, b, _ in old["parts"]], old["parts"][-1][1]
    keep = [b <= whole.frames and made.stretch(a, b) == said for a, b, said in old["parts"]]
    runs = _runs(parts, keep, had, whole.frames)
    todo = [(a, b) for a, b, kept in runs if not kept]
    count = sum(b - a for a, b in todo)
    if count > MOST * whole.frames:
        raise _No(f"{count} of {whole.frames} frames changed")
    for s in whole.spans:
        if s.kind in CLIPS and any(a < s.m1 + whole.transition and s.m0 - whole.transition < b for a, b in todo):
            raise _No("the change meets an intro or outro")
    folder = ctx.w("render") / "splice"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    fresh = {}
    done = 0
    for k, (a, b) in enumerate(todo):
        with ctx.events.piece(piece=k, pieces=len(todo), before=done, frames=b - a, total=max(1, count), span=(0.0, 0.9)):
            fresh[a] = _make(ctx, whole, choice, a, b, folder / f"new_{k:03d}", master)
        done += b - a
        ctx.events.progress(fraction=0.9 * done / count, piece=k, pieces=len(todo), frames=done)
    same_sound = old["sound"] == made.sound() and had == whole.frames
    _join(whole, runs, fresh, master, folder, same_sound)
    ctx.events.progress(fraction=1.0, frames=count, message="joined with the rest")
    rate = float(whole.rate)
    log(
        f"render: made {count / rate:.1f} of {whole.frames / rate:.1f} s again{'' if same_sound else ' and the sound'}; copied the rest"
    )
    ranges = [[round(a / rate, 3), round(b / rate, 3)] for a, b in todo]
    report = _report(whole, old["report"])
    return {**report, "encoder": old["encoder"], "made_again": {"frames": count, "ranges": ranges, "sound": not same_sound}}


def _report(whole: Whole, old: dict) -> dict:
    n = {k: sum(s.m1 - s.m0 for s in whole.spans if s.kind == k) for k in ("first", "last", *CLIPS)}
    out_ = {**old, **whole.result}
    if old.get("path") == "fast" and not whole.result["overlay_ids"] and not (n["first"] or n["last"]):
        return {**old, "mix": whole.result["mix"], "frames": whole.frames}
    out_.setdefault("bumper_frames", 0)
    if not any(n[k] for k in CLIPS):
        out_ |= {
            "bumper_frames": n["first"] + n["last"], "intro_frames": n["first"], "tail_pad_frames": n["last"],
            "timeline_intro_frames": 0, "intro_place": "start", "insert_edges": [],
        }  # fmt: skip
    out_["windows"] = len(windows(whole.scene, 0, _edit_end(whole)))
    return out_


def _runs(parts: list[tuple[int, int]], keep: list[bool], had: int, frames: int) -> list[tuple[int, int, bool]]:
    """Neighbouring stretches with the same fate as one: ``(a, b, kept)`` over ``[0, frames)``."""
    runs: list[tuple[int, int, bool]] = []
    if had < frames:  # longer than it was: the new end is made with the stretch before it, never as a few frames alone
        keep = [*keep[:-1], False]
    for (a, b), kept in zip(parts, keep, strict=True):
        b = min(b, frames) if b < had else frames  # the last one ends where the video ends now
        if a >= frames or b <= a:
            continue
        if runs and runs[-1][2] == kept:
            runs[-1] = (runs[-1][0], b, kept)
        else:
            runs.append((a, b, kept))
    return runs


def _pictures(ctx: Ctx, whole: Whole, a: int, b: int, folder: Path) -> tuple[list[tuple[Path, int]], int]:
    """Lossless parts that hold master frames ``[a, b)``, and how many frames too many come first."""
    from ..stages import render as R  # noqa: PLC0415

    scene, S = whole.scene, whole.scene.sources
    parts: list[tuple[Path, int]] = []
    skip = 0

    def draw(ws: Iterator[Window] | list[Window], ass: Path | None, name: str) -> None:
        for w in ws:
            dst = folder / f"{len(parts):04d}_{name}.mkv"
            compose_window(w, S, ass, scene.enc, dst)
            parts.append((dst, w.frames))
            ctx.events.frame(dst, t=w.frames / 2 / scene.fps, piece=len(parts), t_out=w.out0, captioned=ass is not None)

    for s in whole.spans:
        x, y = max(a, s.m0), min(b, s.m1)
        if y <= x:
            continue
        if s.kind == "edit":
            draw(windows(scene, x - s.m0 + s.e0, y - s.m0 + s.e0), scene.ass, "edit")
        elif s.kind == "first":
            one, dst = folder / "first_one.mkv", folder / "first.mkv"
            compose_window(windows(scene, 0, 1)[0], S, None, scene.enc, one)
            hold_frame(one, dst, y - x, scene.fps, scene.enc, S.col)
            parts.append((dst, y - x))
        elif s.kind == "last":
            end = _edit_end(whole)
            wl = windows(scene, end - 1, end)[-1]
            held, _ids = R._tail_pad(wl, s.m1 - s.m0, S, scene.overlays, scene.enc, folder / "tail_one.mkv", folder / "tail.mkv")
            skip = x - s.m0 if not parts else 0
            parts += held
    return parts, skip


def _make(ctx: Ctx, whole: Whole, choice: EncoderChoice, a: int, b: int, folder: Path, master: Path) -> Path:
    """Master frames ``[a, b)`` drawn and encoded like the old master was."""
    folder.mkdir()
    parts, skip = _pictures(ctx, whole, a, b, folder)
    # parts are in the container of the master, which holds every codec a master can have (.mov holds no AV1)
    listing, dst = folder / "parts.ffconcat", folder / f"new{master.suffix}"
    concat_windows(parts, whole.scene.fps, listing)
    rate, n = whole.rate, b - a
    stamp = f"{rate.numerator}/{rate.denominator}"
    # the clock of the whole video while the mark and the fades are drawn, its own one for the file
    first = f"trim=start_frame={skip}:end_frame={skip + n}," if skip or sum(k for _p, k in parts) != n else ""
    first += output_pts(stamp, a)
    if whole.mark:
        first += f"[wm_in];{whole.mark(a / float(rate))};[wm_out]null"
    vf = ",".join([first, *whole.fades, "setpts=PTS-STARTPTS", "format=yuv420p", *choice.vf_tail])
    cmd = ["ffmpeg", "-v", "error", "-y", *choice.pre, "-f", "concat", "-safe", "0", "-i", str(listing), "-map", "0:v"]
    cmd += ["-vf", vf, *choice.cargs, *whole.colour.args(), "-r", stamp, "-frames:v", str(n), "-an"]
    r = ff.ffmpeg([*cmd, "-video_track_timescale", str(_timescale(master)), str(dst)], stall_s=ff.STALL_S)
    if r.returncode != 0:
        raise _No(f"the encoder failed: {r.stderr[-300:]}")
    got = stretches(dst, rate)
    if not got or got[-1][1] != n or _headers(dst) != _headers(master):
        raise _No("the new seconds do not fit into the old video")
    for p, _n in parts:
        p.unlink(missing_ok=True)
    return dst


def _timescale(video: Path) -> int:
    base = Fraction((video_stream(probe(video)) or {})["time_base"])
    return base.denominator // base.numerator


def _join(
    whole: Whole, runs: list[tuple[int, int, bool]], fresh: dict[int, Path], master: Path, folder: Path, same_sound: bool
) -> None:
    rate, scale = whole.rate, str(_timescale(master))
    cuts = sorted({x for a, b, _ in runs for x in (a, b)} - {0})
    cut = [
        *("ffmpeg", "-v", "error", "-y", "-i", str(master), "-map", "0:v:0", "-c", "copy", "-f", "segment"),
        *("-segment_frames", ",".join(map(str, cuts)), "-reset_timestamps", "1", "-segment_format", master.suffix[1:]),
        *("-segment_format_options", f"video_track_timescale={scale}", str(folder / f"old_%04d{master.suffix}")),
    ]
    _run(ff.ffmpeg, cut, "cutting the old video")
    old = dict(zip([0, *cuts], sorted(folder.glob(f"old_*{master.suffix}"))))
    listing = folder / "joined.ffconcat"
    concat_windows([(old[a] if kept else fresh[a], b - a) for a, b, kept in runs], float(rate), listing)
    new = master.with_name(master.stem + ".part" + master.suffix)
    seconds = whole.frames / float(rate)
    head = ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing)]
    tail = ["-video_track_timescale", scale, "-movflags", "+faststart", str(new)]
    try:
        if same_sound:
            _run(ff.ffmpeg, [*head, "-i", str(master), "-map", "0:v", "-map", "1:a", "-c", "copy", *tail], "joining")
        else:
            sound = _sound(whole, folder)

            def build(bitrate: str) -> list[str]:
                aud = ["-af", "apad", *ff.AAC, "-b:a", bitrate, "-ar", "48000", "-ac", "2", "-t", f"{seconds:.6f}"]
                return [*head, "-i", str(sound), "-map", "0:v", "-map", "1:a", "-c:v", "copy", *aud, *tail]

            _run(lambda _cmd: ff.delivery_encode(build, whole.bitrate, "the sound"), [], "joining with the new sound")
            sound_peaks.hold(new, sound, seconds, whole.bitrate)
        pts, _keys, base = _packets(new)
        if len(pts) != whole.frames or not _on_grid(pts, base, rate):
            raise _No("the joined video is not frame-exact")
        for a, _b, _kept in runs[1:]:
            at = max(0.0, a / float(rate) - CHECK_S / 2)
            look = [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                f"{at:.3f}",
                "-t",
                str(CHECK_S),
                "-i",
                str(new),
                "-map",
                "0:v",
                "-f",
                "null",
                "-",
            ]
            if _run(ff.ffmpeg, look, "looking at a join").stderr.strip():
                raise _No("a join does not play")
        put_in_place(new, master)
    finally:
        new.unlink(missing_ok=True)


def _run(run: Callable, cmd: list[str], what: str) -> Any:
    r = run(cmd)
    if r.returncode != 0:
        raise _No(f"{what} failed: {r.stderr[-300:]}")
    return r


def _sound(whole: Whole, folder: Path) -> Path:
    """The sound of the whole master as the window path joins it."""
    from ..media import audio_streams  # noqa: PLC0415
    from ..stages import render as R  # noqa: PLC0415

    fps, edit = whole.scene.fps, _edit_end(whole)
    segments: list[tuple] = []
    placed = False
    for s in whole.spans:
        n = s.m1 - s.m0
        if s.kind == "first":
            segments.append((None, n))
        elif s.kind == "clip":
            segments.append((s.clip, n))
        elif s.kind == "last":
            if R.mix_covers_tail(whole.mix, fps, edit, n):
                segments[-1] = (whole.mix, edit + n)
            else:
                segments.append((None, n))
        elif not placed:  # the edit, with a clip inside it: the mix holds that already
            segments.append((whole.mix, edit))
            placed = True
    sound = whole.mix
    if len(whole.spans) > 1:
        sound = folder / "sound.wav"
        join_audio(segments, fps, sound, int((audio_streams(probe(whole.mix)) or [{}])[0].get("channels") or 1))
    return R.fill_tail(sound, folder / "tail.wav")
