"""The edit as it plays before it is rendered (#1050): the plan of the finished video, in output frames, for the studio.

Every number here comes from the file and the function the render itself uses (the pieces and their source frames, the
moves, the picture fit, the overlays, ``captions.ass``), so the picture in the browser and the finished film follow one
plan. What a browser cannot draw is listed in ``stand_ins`` and says so on the page. Until the steps that place the
captions have run, the captions step is run early on what is there (``work/early``, never the run's own files).

The pictures are the light copies the storyboard makes (``storyboard.read``); those the edit needs first are made first.

Invariants:
- A piece starts on the frame the render reads, and holds its frames where the render holds them. Test: tests/test_live_plan.py::test_pieces_are_the_frames_the_render_reads
- A layer from an older cut is never shown: it is "coming" until its step ran on this cut. Test: tests/test_live_plan.py::test_an_old_layer_is_not_shown_on_a_new_cut
- Nothing here writes a file the run reads. Test: tests/test_live_plan.py::test_the_early_captions_leave_the_run_alone
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import exposure_match, holds, overlays
from ..artifacts import read_artifact
from ..bigtype.saved import is_on
from ..compute import affinity_cpus
from ..contract import RushesError
from ..decision_id import rev_of
from ..media import fps_rational, probe, video_stream
from ..pipeline import Ctx, load_state, mezzanine_writer, run_file_fp
from ..render.moves_io import load_dissolves, load_segments
from ..review_pack import stale_against_edl
from ..source_tags import DROP
from ..storyboard import read
from ..timeline import from_dicts, intro_frame_range, output_fps, video_offset_s
from ..util import log

EARLY = "early"  # work/early/<cut>: the captions step run before the slow picture steps, for the player only
DONE = "done"
CLIP = "clip.json"  # marks a light copy folder of an overlay or a finished piece, which nobody else uses
CLIP_KEEP_S = 7 * 86400
CLIP_SIDE = 1280
SILENT = 1e-4  # peak of a bus nothing was put on
RAMP = 17  # grey steps the colour of the plan is read on
PATCH = 16
COLOURS = ((180, 90, 90), (90, 160, 90), (90, 100, 180), (190, 150, 110))
STILL = "picture.png"  # beside the copy of a see-through clip: one picture of it
STILLS = {".png", ".jpg", ".jpeg", ".webp"}


# ------------------------------------------------------------------------------------------------------- light copies
TRIES = 3  # so often a copy that was stopped is made again


class Copies:
    """Makes the light copies a plan asks for, one at a time in the order the edit plays them. A newer plan of the same
    video takes the place of the older one, so a changed edit never waits for pictures it no longer shows."""

    def __init__(self) -> None:
        self._wanted: dict[str, list[tuple[Path, Callable[[], Any]]]] = {}
        self._failed: set[Path] = set()
        self._stopped: Counter[Path] = Counter()  # somebody ended ffmpeg: worth another try, not for ever
        self._lock = threading.Lock()
        self._going = False

    def want(self, spot: str, jobs: list[tuple[Path, Callable[[], Any]]]) -> None:
        with self._lock:
            self._wanted[spot] = [j for j in jobs if j[0] not in self._failed]
            if self._going or not any(self._wanted.values()):
                return
            self._going = True
        threading.Thread(target=self._work, name="rushes-light-copies", daemon=True).start()

    def failed(self, dst: Path) -> bool:
        return dst in self._failed

    def _work(self) -> None:
        while True:
            with self._lock:
                spot = next((s for s, jobs in self._wanted.items() if jobs), None)
                if spot is None:
                    self._going = False
                    self._wanted.clear()
                    return
                dst, job = self._wanted[spot].pop(0)
            if dst.is_file():
                continue
            try:
                job()
            except read.Stopped as e:
                log(f"live edit: {dst.name}: {e}")
                self._stopped[dst] += 1
                if self._stopped[dst] >= TRIES:
                    self._failed.add(dst)
            except Exception as e:  # noqa: BLE001 - one picture that cannot be made never stops the others
                log(f"live edit: {dst.name} could not be made ({type(e).__name__}: {e})")
                self._failed.add(dst)


def _threads() -> int:
    return max(2, len(affinity_cpus()) // 2)


def clip_key(path: Path) -> str:
    st = path.stat()
    return hashlib.sha256(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20] + f"-r{read.RECIPE}"


def clip_copy(src: Path, folder: Path, side: int) -> dict:
    """What the browser plays of an overlay clip or a finished piece: ``{file, alpha}`` (made by ``make_clip``)."""
    vs = video_stream(probe(src)) or {}
    alpha = re.match(r"yuva|rgba|bgra|argb|abgr|gbrap|ya", str(vs.get("pix_fmt", ""))) is not None
    return {
        "file": folder / "light" / ("000.webm" if alpha else "000.mp4"), "alpha": alpha, "side": side,
        "still": folder / STILL if alpha else None,
    }  # fmt: skip


def make_still(src: Path, what: dict) -> None:
    """The middle of a see-through clip as one picture, for a browser that does not play one (Safari has no alpha in VP9)."""
    from ..cache import atomic_write  # noqa: PLC0415

    side, dst = what["side"], what["still"]
    fit = f"scale='min({side},iw)':'min({side},ih)':force_original_aspect_ratio=decrease"
    dst.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(dst) as tmp:
        for at in (float(probe(src).get("format", {}).get("duration") or 0) / 2, 0.0):  # a clip whose length is wrong: its start
            cmd = [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-ss",
                f"{at:.3f}",
                "-i",
                str(src),
                "-map",
                "0:v:0",
                "-frames:v",
                "1",
            ]
            r = read.in_the_background([*cmd, "-vf", f"{fit},format=rgba", "-c:v", "png", "-f", "image2pipe", str(tmp)])
            if not r.returncode and tmp.is_file() and tmp.stat().st_size:
                return
        raise OSError(r.stderr.decode(errors="replace")[-200:])


def make_clip(src: Path, what: dict) -> None:
    from ..cache import atomic_write  # noqa: PLC0415

    dst: Path = what["file"]
    dst.parent.mkdir(parents=True, exist_ok=True)
    (dst.parent.parent / CLIP).write_text(json.dumps({"of": src.name}), encoding="utf-8")
    side = what["side"]
    fit = f"scale='min({side},iw)':'min({side},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    if what["alpha"]:
        enc = ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "26", "-deadline", "realtime", "-cpu-used", "8", "-row-mt", "1"]
        enc += ["-auto-alt-ref", "0", "-pix_fmt", "yuva420p", "-g", "15", "-f", "webm"]
    else:
        enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p", "-g", "15", "-bf", "0"]
        enc += ["-movflags", "+faststart", "-f", "mp4"]
    with atomic_write(dst) as tmp:
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(src), "-map", "0:v:0", "-an", "-vf", fit]
        r = read.in_the_background([*cmd, "-threads", str(_threads()), *enc, *DROP, str(tmp)])
        if read.was_stopped(r.returncode):
            raise read.Stopped("it was stopped")
        if r.returncode or not tmp.is_file() or not tmp.stat().st_size:
            raise OSError(r.stderr.decode(errors="replace")[-200:])


def make_beats(bus: Path, dst: Path) -> None:
    """The beats of the music under the edit, in seconds of the edit: what a dragged edge holds on to. Read from the
    music-and-effects bus the mix is made of; none when nothing steady is heard."""
    import soundfile as sf  # noqa: PLC0415

    from ..audio import beats  # noqa: PLC0415
    from ..cache import atomic_write  # noqa: PLC0415

    y, sr = sf.read(bus, dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    got = beats.track(y, sr) if abs(y).max(initial=0) > SILENT else None
    dst.parent.mkdir(parents=True, exist_ok=True)
    (dst.parent / CLIP).write_text(json.dumps({"of": bus.name}), encoding="utf-8")
    with atomic_write(dst) as tmp:
        tmp.write_text(json.dumps([round(float(t), 3) for t in got.times] if got and got.reliable else []), encoding="utf-8")


def _tidy(look: Path, used: set[str]) -> None:
    """Copies of overlay clips and finished pieces that no plan has used for a week go."""
    for mark in look.glob(f"*/{CLIP}"):
        try:
            if mark.parent.name in used:
                os.utime(mark)
            elif time.time() - mark.stat().st_mtime > CLIP_KEEP_S:
                shutil.rmtree(mark.parent, ignore_errors=True)
        except OSError:
            continue


# -------------------------------------------------------------------------------------------------------- the picture
def _once(spans: list[tuple]) -> dict:
    """Coloured stretches of a whole recording with each colour written once: a long one whose light changes slowly has
    thousands of stretches and a few dozen colours."""
    colours: list[dict] = []
    seen: dict[str, int] = {}
    rows = []
    for a, b, colour in spans:
        key = json.dumps(colour or {})
        if key not in seen:
            seen[key] = len(colours)
            colours.append(colour or {})
        rows.append([a, b, seen[key]])
    return {"colours": colours, "spans": rows}


def grade(chain: str) -> dict | None:
    """The plan's colour as a browser applies it: a curve per channel read on a grey ramp, and how much of the colour is
    left, read on four patches. None: the chain could not be read (the page then says that the colour is missing)."""
    return grades(chain, ("",))[0] if chain else {}


@lru_cache(maxsize=64)
def grades(pre: str, looks: tuple[str, ...]) -> list[dict | None]:
    """``grade`` of ``pre`` followed by each of ``looks`` (one filter that can be switched by the frame, or nothing). Many
    are read in one go, a frame each: a recording whose light changes slowly has hundreds."""
    parts: list[list[str]] = [[]]
    for look in looks:
        if parts[-1] and sum(map(len, parts[-1])) + len(look) > 12_000:  # a command line has a limit
            parts.append([])
        parts[-1].append(look)
    with ThreadPoolExecutor(min(len(parts), 4)) as pool:
        return [got for part in pool.map(lambda part: _read_grades(pre, part), parts) for got in part]


def _read_grades(pre: str, looks: list[str]) -> list[dict | None]:
    import numpy as np  # noqa: PLC0415

    greys = [(round(255 * k / (RAMP - 1)),) * 3 for k in range(RAMP)]
    patches = [*greys, *COLOURS]
    row = np.repeat(np.array(patches, np.uint8), PATCH, axis=0)
    frame = np.repeat(row[None], PATCH, axis=0)
    size = f"{len(patches) * PATCH}x{PATCH}"
    chain = [
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv",
        pre,
        *(f"{look}:enable='eq(n,{k})'" for k, look in enumerate(looks) if look),
        "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
    ]
    cmd = ["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-i", "-"]
    cmd += ["-vf", ",".join(x for x in chain if x), "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    try:
        r = subprocess.run(cmd, input=frame.tobytes() * len(looks), capture_output=True, check=False, timeout=60)
        if r.returncode or len(r.stdout) != frame.size * len(looks):
            raise OSError(r.stderr.decode(errors="replace")[-200:])
    except (OSError, subprocess.SubprocessError) as e:
        log(f"live edit: the colour of the plan could not be read ({e})")
        return [None] * len(looks)
    grid = np.linspace(0, 1, RAMP)
    plain = np.array(COLOURS, float) / 255
    spread = lambda a: float((a.max(axis=1) - a.min(axis=1)).sum())  # noqa: E731
    out: list[dict | None] = []
    for got in np.frombuffer(r.stdout, np.uint8).reshape(-1, *frame.shape)[:, PATCH // 2]:
        seen = got[PATCH // 2 :: PATCH].astype(float) / 255
        curves = [[round(float(v), 4) for v in seen[:RAMP, c]] for c in range(3)]
        curved = np.stack([np.interp(plain[:, c], grid, seen[:RAMP, c]) for c in range(3)], axis=1)
        left = spread(seen[RAMP:]) / max(1e-3, spread(curved))
        out.append({"curves": curves, "colour": round(min(3.0, max(0.0, left)), 3)})
    return out


def _chain(pre: list[str]) -> str:
    """The picture plan's filters without those that look at more than one pixel (noise, sharpness): a flat patch shows
    nothing of them, and some need a real picture."""
    return ",".join(f for f in pre if not re.match(r"(hqdn3d|nlmeans|unsharp|cas|bm3d|deband|atadenoise|vaguedenoiser)\b", f))


# ----------------------------------------------------------------------------------------------------------- captions
def _alpha(v: str) -> float:
    return round(1 - int(v, 16) / 255, 4)


def _ass_colour(v: str) -> str:
    v = v.strip("&H").zfill(6)[-6:]
    return f"#{v[4:6]}{v[2:4]}{v[0:2]}"


TAG = re.compile(
    r"\\(pos|move|fad|t|an|blur|fscx|fscy|fs|bord|shad|1c|2c|3c|4c|1a|2a|3a|4a|c|b|i|p|r|alpha)(\((?:[^()]|\([^()]*\))*\)|[^\\]*)"
)


def _tags(block: str) -> dict:
    """The tags of one override block that captions use, in the units the page draws with."""
    out: dict[str, Any] = {}
    for name, raw in TAG.findall(block):
        v = raw.strip()
        inner = v[1:-1] if v.startswith("(") else v
        if name in ("pos", "move", "fad"):
            out[name] = [float(x) for x in inner.split(",")]
        elif name == "t":
            parts = inner.split(",")
            head = [p for p in parts if "\\" not in p]
            to = _tags(",".join(parts[len(head) :]))
            nums = [float(x) for x in head if x.strip()]
            out.setdefault("t", []).append(
                {"ms": nums[:2] if len(nums) >= 2 else None, "accel": nums[2] if len(nums) > 2 else 1, **{"to": to}}
            )
        elif name in ("1c", "c"):
            out["fill"] = _ass_colour(v) if v else None
        elif name == "3c":
            out["line"] = _ass_colour(v) if v else None
        elif name in ("1a", "2a", "3a", "alpha"):
            out[{"1a": "fill_a", "2a": "wait_a", "3a": "line_a", "alpha": "all_a"}[name]] = _alpha(v.strip("&H") or "0")
        elif name in ("an", "p", "blur", "fs", "fscx", "fscy", "bord", "shad", "b"):
            out[name] = float(v or 0)
    return out


@lru_cache(maxsize=32)
def font_metrics(path: str) -> list[float]:
    """``[em, ascent, descent]`` in font units as libass sizes a line: its ``Fontsize`` is ascent plus descent, not the em."""
    data = Path(path).read_bytes()
    try:
        at = struct.unpack(">I", data[12:16])[0] if data[:4] == b"ttcf" else 0
        count = struct.unpack(">H", data[at + 4 : at + 6])[0]
        table = {}
        for n in range(count):
            tag, _, where, _ = struct.unpack(">4sIII", data[at + 12 + 16 * n : at + 28 + 16 * n])
            table[tag.decode("latin-1")] = where
        em = struct.unpack(">H", data[table["head"] + 18 : table["head"] + 20])[0]
        up, down = struct.unpack(">HH", data[table["OS/2"] + 74 : table["OS/2"] + 78])
        if not up + down:
            up, down = struct.unpack(">hh", data[table["hhea"] + 4 : table["hhea"] + 8])
            down = -down
        return [float(em), float(up), float(down)]
    except (KeyError, struct.error):
        return [1.0, 0.8, 0.2]


def captions(path: Path, fonts: Callable[[str, bool], str], metrics: Callable[[str], list[float]]) -> dict:
    """``captions.ass`` as drawing instructions: ``{w, h, styles, events}``. Times are the file's own; the page shows an
    event on the frames whose time lies in ``[t0, t1)``, as libass does."""
    import pysubs2  # noqa: PLC0415

    subs = pysubs2.load(str(path))
    styles = {}
    for name, st in subs.styles.items():
        used = any(e.style == name for e in subs.events)
        if not used:
            continue
        hexed = lambda c: f"#{c.r:02x}{c.g:02x}{c.b:02x}"  # noqa: E731
        font = fonts(st.fontname, bool(st.bold))
        styles[name] = {
            "font": font, "metrics": metrics(font), "size": st.fontsize, "bold": bool(st.bold),
            "fill": hexed(st.primarycolor), "fill_a": round(1 - st.primarycolor.a / 255, 4),
            "line": hexed(st.outlinecolor), "line_a": round(1 - st.outlinecolor.a / 255, 4),
            "bord": st.outline, "an": int(st.alignment), "spacing": st.spacing,
        }  # fmt: skip
    events = []
    for e in subs.events:
        if e.is_comment or e.end <= e.start:
            continue
        spans: list[dict] = []
        for block, text in re.findall(r"(?:\{([^}]*)\})?([^{]*)", e.text):
            if not block and not text:
                continue
            spans.append({"text": text, **({"tags": _tags(block)} if block else {})})
        events.append({"t0": e.start / 1000, "t1": e.end / 1000, "layer": e.layer, "style": e.style, "spans": spans})
    info = subs.info
    return {"w": int(info.get("PlayResX", 0)), "h": int(info.get("PlayResY", 0)), "styles": styles, "events": events}


def caption_lay(path: Path, cfg: dict, fps: float) -> dict | None:
    """What the captions were laid out from (``captions.json`` ``lay``) with the rules and the look of a line: the page
    lays a change on it as the step will (ui/src/lib/captionRules.ts). None for captions made before that was kept."""
    from ..stages.captions import entrance, flash_frames, highlight_mode, letter_widths, line_colours  # noqa: PLC0415

    try:
        doc = read_artifact(path, "captions")
    except (OSError, RushesError):
        return None
    if "lay" not in doc or "reading" not in doc:
        return None
    C = cfg["captions"]
    lit, mark, text = line_colours(C, cfg["brand"])
    mode = highlight_mode(C)
    tags, fade = entrance(C, 0, 0, round(cfg["H"] * float(C["size"])))
    into = _tags(tags)
    rise = into.pop("move", [0, 0])[1]
    look = {
        "place": str(C.get("place", "band")), "wide": letter_widths(C, cfg["brand"], cfg["W"], cfg["H"]),
        "enter": {"fade": fade, "tags": into, "rise": rise},
        "max_chars": int(C["max_chars"]), "lines": int(C["lines"]), "case": str(C.get("case") or "as_spoken"),
        "word": str(C.get("show") or "cue") == "word", "still": mode in ("keywords", "none"),
        "lit": lit if mode in ("spoken", "both") else None, "mark": mark if mode in ("keywords", "both") else None, "text": text,
    }  # fmt: skip
    return doc["lay"] | {"rules": doc["reading"] | {"flash": flash_frames(fps)}, "look": look}


def _as_recorded(run: Path, state: dict, stage: str) -> bool:
    """Whether what a step read is still what it was when it ran."""
    had = ((state.get("stages") or {}).get(stage) or {}).get("inputs") or {}
    files = state.get("files") or {}
    return all((run / rel).is_file() and run_file_fp(run, files, run / rel, stage) == fp for rel, fp in had.items())


class EarlyCtx(Ctx):
    """The captions step on a folder of its own: nothing it writes is the run's."""

    @property
    def out(self) -> Path:
        self.outdir.mkdir(parents=True, exist_ok=True)
        return self.outdir


def early_folder(run: Path, stamp: str) -> Path:
    return run / "work" / EARLY / hashlib.sha256(stamp.encode()).hexdigest()[:16]


def early(ctx: Ctx, folder: Path) -> None:
    """Fill ``folder``: its ``work/captions.ass`` shows the captions of this cut before the captions step had its turn,
    and its overlays hold a plain card for every graphic. ``DONE`` is there when it is ready, or cannot be made."""
    from ..draft import place_placeholders  # noqa: PLC0415
    from ..stages import captions as step  # noqa: PLC0415

    older = sorted((p for p in folder.parent.glob("*") if p != folder), key=lambda p: p.stat().st_mtime_ns)
    for p in [folder, *older[:-1]]:  # the last one may be on its way to a page
        shutil.rmtree(p, ignore_errors=True)
    (folder / "work").mkdir(parents=True)
    for name in (*(p.name for p in (ctx.outdir / "work").glob("*.json")), "voice.wav"):
        src = ctx.outdir / "work" / name
        if name.startswith(("captions", "words_out", "graphics", "edits_captions")) or not src.is_file():
            continue
        shutil.copyfile(src, folder / "work" / name) if name.endswith(".json") else os.symlink(src, folder / "work" / name)
    if (ctx.outdir / "work/pins").is_dir():
        shutil.copytree(ctx.outdir / "work/pins", folder / "work/pins")
    ectx = EarlyCtx(take=ctx.take, outdir=folder, profile=ctx.profile)
    try:
        size = (int(ctx.p("render.width")), int(ctx.p("render.height")))
        try:
            place_placeholders(ectx, size)
        except Exception as e:  # noqa: BLE001 - the captions matter more than the cards
            log(f"live edit: no early cards ({type(e).__name__}: {e})")
        ectx.stage = "captions"
        step.captions(ectx)
    except Exception as e:  # noqa: BLE001 - the captions then come with their own step
        log(f"live edit: no early captions ({type(e).__name__}: {e})")
        (folder / "work/captions.ass").unlink(missing_ok=True)
    (folder / DONE).touch()


# ------------------------------------------------------------------------------------------------------------ the plan
def _stamp(run: Path, names: tuple[str, ...]) -> str:
    out = []
    for n in names:
        try:
            st = (run / n).stat()
            out.append((n, st.st_mtime_ns, st.st_size))
        except OSError:
            out.append((n, 0, 0))
    return rev_of([list(x) for x in out])


class Plans:
    """The live edits this studio shows: builds a plan, and has the light copies made that it needs."""

    def __init__(self) -> None:
        self.copies = Copies()
        self.letters = Copies()  # the early captions, beside the pictures: a long edit has minutes of them to lay out
        self.voices = Copies()  # and the voice: the whole recording's sound is read once, the first picture is not kept for it
        self.fonts: dict[str, Path] = {}  # the address of a font -> the file libass draws with
        self._lock = threading.Lock()

    def font(self, family: str, bold: bool, folder: str) -> str:
        from ..captions_place import font_file  # noqa: PLC0415

        got = font_file(family, bold, folder)
        if got is None:
            return ""
        key = hashlib.sha256(got.encode()).hexdigest()[:20]
        self.fonts[key] = Path(got)
        return key

    def metrics(self, key: str) -> list[float]:
        return font_metrics(str(self.fonts[key])) if key in self.fonts else [1.0, 0.8, 0.2]

    def prepare(self, take: Path, run: Path) -> None:
        """Start on the light copies as soon as the recording is known, so the picture is there when the plan is."""
        try:
            ing = read_artifact(run / "work/ingest.json", "ingest")
            row, voice = _row(Path(ing["main"]), take), _voice(ing, take)
        except (OSError, KeyError, ValueError, RushesError):
            return
        jobs = _jobs(row, read.pieces_of(row)) if row["kind"] == "video" else []
        if voice["file"] is not None and not voice["file"].is_file():
            self.voices.want(str(run), [(voice["file"], lambda: read.voice_files(voice["row"], quiet=True))])
        self.copies.want(f"{run}|plan", jobs)  # the plan takes its place, with what the edit shows first

    def build(self, ctx: Ctx) -> dict:
        """The answer of ``GET /live``. ``{"state": "none"}`` while there is no cut."""
        with self._lock:  # one at a time: the early captions of a cut are made once
            return self._build(ctx)

    def _build(self, ctx: Ctx) -> dict:  # noqa: PLR0915
        from ..stages.captions import caption_cfg  # noqa: PLC0415

        run, take = Path(ctx.outdir), Path(ctx.take)
        work = run / "work"
        try:
            edl = read_artifact(work / "edl.json", "edl")
            ing = read_artifact(work / "ingest.json", "ingest")
        except (OSError, RushesError):
            return {"state": "none"}
        state = load_state(ctx)
        done = {n for n, s in (state.get("stages") or {}).items() if s.get("status") in ("done", "skipped")}

        def fresh(rel: str) -> bool:
            return (run / rel).is_file() and not stale_against_edl(run, rel, state)[0]

        def step(name: str, rel: str) -> bool:
            """Whether a step has made its part for this cut."""
            return name in done and fresh(rel)

        fps = output_fps(edl, ing)
        rate = fps_rational(fps)
        f = float(rate)
        cut = from_dicts(edl["pieces"], fps)
        off = video_offset_s(ing, "main")
        frames = round(float(edl["runtime"]) * f)
        looks: dict[str, bool] = {}  # layer -> it is the edit's own, not a stand-in or missing
        stand_ins: list[dict] = []

        # -- the picture plan: the frame, the fit and the colour
        # the step does not read the cut: what it made before the last change of the cut is still the edit's own, for the
        # same recording and the same shape of picture
        made = "picture" in done and (work / "picture.json").is_file()
        looks["colour"] = made and _as_recorded(run, state, "picture")
        plan = read_artifact(work / "picture.json", "picture") if looks["colour"] else {}
        wanted = int(ctx.p("render.width")) / int(ctx.p("render.height"))
        if plan.get("width") and abs(int(plan["width"]) / int(plan["height"]) / wanted - 1) > 0.02:
            looks["colour"], plan = False, {}
        width, height = int(plan.get("width") or ctx.p("render.width")), int(plan.get("height") or ctx.p("render.height"))
        pre = _chain(list(plan.get("pre") or []))
        colour = grade(pre)

        lit = exposure_match.timeline(plan, "main", cut, fps) if plan else []
        whole = round((float(ing["duration"]) + max(0.0, off)) * f)
        around = exposure_match.recording(plan, "main", whole, fps) if plan else []
        looks_of = {p: exposure_match.filters([(0, 1, p)], 0, 1).lstrip(",") for *_, p in (*lit, *around)}
        colours = dict(zip(looks_of, grades(pre, tuple(looks_of.values())))) if looks_of else {}
        shades, scenes = ([(a, b, colours[p]) for a, b, p in spans] for spans in (lit, around))
        if colour is None or (made and not looks["colour"]):  # they were made for other files or another format: not used
            stand_ins.append({"id": "colour", "say": "The colours are the recording's own here.", "ready": False})

        # -- the pieces, from the recording or, once it is there, from the finished picture
        sources: dict[str, dict] = {}
        jobs: list[tuple[Path, Callable[[], Any]]] = []
        used: set[str] = set()
        row = _row(Path(ing["main"]), take)
        sources["main"] = _source(row)
        writer = mezzanine_writer(ctx)
        finished = self._finished(ctx, writer, cut, fps, take) if writer and step(writer, "work/mezz.json") else {}
        wants_picture = [n for n in ("matte", "skin", "bokeh") if ctx.p(f"{n}.enabled", False)]
        pieces, order, late = [], [], []
        for k, p in enumerate(cut):
            if p.frames <= 0:
                continue
            start = max(0, round((p.src0 + off) * f))
            piece = {
                "at": p.f0, "frames": p.frames, "start": start, "src0": p.src0, "src1": p.src1,
                "runs": [[k0, a, n, held] for k0, a, n, held in holds.split(start, p.frames, p.hold)],
            }  # fmt: skip
            if p.sound0 or p.sound1:
                piece |= {"sound0": round(p.sound0 * f), "sound1": round(p.sound1 * f)}
            order.append((start / f, (start + p.frames) / f))
            clip = finished.get(k)
            if clip:
                used.add(clip["key"])
                if clip["file"].is_file():
                    sources[f"piece{k}"] = {"key": clip["key"], "files": [clip["file"].name], "chunk": 1e6, "fps": f}
                    piece |= {"finished": f"piece{k}"}
                else:
                    late.append(clip)
            pieces.append(piece)
        jobs += _jobs(row, _in_order(read.pieces_of(row), order))
        blurred = bool(wants_picture) and not (writer and step(writer, "work/mezz.json") and not late)
        says = {
            "matte": "The clean cut-out of the person comes with the finished picture.",
            "skin": "The skin retouch comes with the finished picture.",
            "bokeh": "The background blur comes with the finished picture.",
        }
        if late or not (blurred and step("render", "out/master.mp4")):  # the film is done without it: nothing is to come
            stand_ins += [{"id": n, "say": says[n], "ready": not blurred} for n in wants_picture]

        # -- camera
        looks["camera"] = step("moves", "work/moves.json")
        moves = [
            {"f0": s.f0, "f1": s.f1, "s0": s.s0, "s1": s.s1, "c0": list(s.c0), "c1": list(s.c1), "ease": s.ease}
            for s in (load_segments(ctx) if looks["camera"] else [])
        ]
        dissolves = [[a, n] for a, n in sorted(load_dissolves(ctx).items())] if looks["camera"] else []
        camera = read_artifact(work / "moves.json", "moves").get("lay") if looks["camera"] else None

        # -- the speaker beside the large words
        framing: list[dict] = []
        if is_on(ctx.profile) and "spokentype" not in (ctx.p("stages.skip") or []):
            if step("spokentype", "work/type.json"):
                from ..stages.render import load_framing  # noqa: PLC0415

                framing = [vars(g) for g in load_framing(ctx)]
            else:
                stand_ins.append({"id": "large", "say": "The large words come once they are drawn.", "ready": False})

        # -- captions: the step's own, else the same step run early
        burn = bool(ctx.p("captions.burn", True)) and str(ctx.p("captions.mode", "running")) != "off"
        looks["captions"] = step("captions", "work/captions.ass")
        ass: Path | None = work / "captions.ass" if looks["captions"] else None
        lettering = 0  # they are being made
        cards = work
        if not looks["captions"] or not step("graphics", "work/graphics.json"):
            names = (
                "work/edl.json",
                "work/words.json",
                "work/moves.json",
                "work/screen.json",
                "work/broll.json",
                "work/layout.json",
            )
            folder = early_folder(run, _stamp(run, (*names, "work/voice.wav", "../../edits.json")))
            if (folder / DONE).is_file():
                cards = folder / "work"
                ass = ass or cards / "captions.ass"
            else:  # the picture and the voice play meanwhile
                self.letters.want(str(run), [(folder / DONE, functools.partial(early, ctx, folder))])
                lettering = 1
                if burn and ass is None:
                    stand_ins.append({"id": "captions", "say": "The captions come in a moment.", "ready": False})
        letters = None
        if burn and ass is not None and ass.is_file():
            brand = str(ctx.p("brand_values.font_dir") or "")
            letters = captions(ass, lambda family, bold: self.font(family, bold, brand), self.metrics)
            if lay := caption_lay(ass.with_name("captions.json"), caption_cfg(ctx, width, height) | {"W": width, "H": height}, f):
                letters["lay"] = lay | ({"large_on": True} if is_on(ctx.profile) else {})

        # -- everything laid over the picture
        layers = []
        shown = [o for o in overlays.composited(overlays.load(ctx)) if fresh(f"work/overlays/{o['owner']}.json")]
        plain: list[dict] = []
        if cards is not work and overlays.live(ctx, "graphics") and not step("graphics", "work/graphics.json"):
            own = cards / "overlays/graphics.json"
            plain = list(read_artifact(own, "overlays").get("overlays") or []) if own.is_file() else []
        if plain:
            stand_ins.append({"id": "graphics", "say": "The cards show their words only until they are drawn.", "ready": False})
        for o in sorted([*shown, *plain], key=lambda o: (int(o.get("z", 0) or 0), str(o["id"]))):
            clip = Path(str(o.get("clip") or ""))
            if not o.get("clip") or not clip.is_file():
                continue
            box = o.get("box") or {"x": 0, "y": 0, "w": 1, "h": 1}
            item = {
                "id": o["id"], "owner": o["owner"], "kind": o.get("kind"), "out0": o["out0"], "out1": o["out1"],
                "box": [box["x"], box["y"], box["w"], box["h"]], "z": int(o.get("z", 0) or 0), "base": o.get("layer") == "base",
                "fade": o.get("fade"), "plate": o.get("plate"), "plain": o in plain,
            }  # fmt: skip
            key = clip_key(clip)
            used.add(key)
            folder = take / "_rushes" / read.LOOK_DIR / key
            if clip.suffix.lower() in STILLS:
                dst = folder / f"picture{clip.suffix.lower()}"
                if not dst.is_file():
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / CLIP).write_text(json.dumps({"of": clip.name}), encoding="utf-8")
                    shutil.copyfile(clip, dst)
                item |= {"still": dst.name, "key": key}
            else:
                side = max(320, round(CLIP_SIDE * max(box["w"], box["h"] * height / width)))
                what = clip_copy(clip, folder, side)
                item |= {"key": key, "file": what["file"].name, "ready": what["file"].is_file()}
                if what["still"] is not None:  # for a browser that shows a see-through clip on black, or not at all
                    item |= {"clear": what["still"].name if what["still"].is_file() else ""}
                    if not item["clear"]:
                        jobs.append((what["still"], lambda c=clip, w=what: make_still(c, w)))
                if not item["ready"]:
                    jobs.insert(min(1, len(jobs)), (what["file"], lambda c=clip, w=what: make_clip(c, w)))
            layers.append(item)
        for c in late:
            jobs.append((c["file"], lambda c=c: make_clip(c["src"], c)))
        looks["graphics"] = step("graphics", "work/graphics.json")
        drawn = overlays.live(ctx, "scenes") or bool(ctx.edits().get("scenes"))
        if drawn and "scenes" not in (ctx.p("stages.skip") or []) and not step("scenes", "work/scenes.json"):
            stand_ins.append({"id": "scenes", "say": "The drawn scenes come once they are drawn.", "ready": False})
        looks["pictures"] = (
            step("broll", "work/broll.json") and step("cards", "work/cards.json") and step("layout", "work/layout.json")
        )
        looks["cam"] = not ing.get("cam") or step("camoverlay", "work/camoverlay.json")
        if not looks["cam"]:
            stand_ins.append({"id": "cam", "say": "The camera picture is added when it is cut out.", "ready": False})

        # -- sound: the mix once it is there, else the voice as it was recorded
        looks["film"] = step("render", "out/master.mp4")
        looks["sound"] = step("audio", "work/audio.json") and (work / "mix.wav").is_file()
        sound = "mix"
        if looks["sound"] and fresh("work/sfx.json") and (work / "mix_sfx.wav").is_file():
            sound = "mix_sfx"
        voice = _voice(ing, take)
        spoken = voice["file"] is None or voice["file"].is_file()
        speaking = 0 if spoken or self.voices.failed(voice["file"]) else 1  # it is being made
        if not spoken:
            self.voices.want(str(run), [(voice["file"], lambda: read.voice_files(voice["row"], quiet=True))])
        if not looks["sound"]:
            say = "You hear the recorded voice until the mix is ready." if voice["key"] else "The mix is on its way."
            if not spoken:
                say = (
                    "The voice is being copied for the preview." if speaking else "The voice could not be copied for the preview."
                )
            stand_ins.append({"id": "sound", "say": say, "ready": False})

        beats: list[float] = []
        if looks["sound"] and (bus := work / "fx_bus.wav").is_file():
            used.add(key := clip_key(bus))
            heard = take / "_rushes" / read.LOOK_DIR / key / "beats.json"
            if heard.is_file():
                beats = json.loads(heard.read_text(encoding="utf-8"))
            else:
                jobs.append((heard, lambda: make_beats(bus, heard)))

        spot = f"{run}|plan"
        missing = [j for j in jobs if not j[0].is_file()]
        self.copies.want(spot, missing)
        _tidy(take / "_rushes" / read.LOOK_DIR, used)
        sources["main"] = _source(row)
        intro = intro_frame_range(edl)
        pip = None
        if plan.get("pip") and ing.get("cam"):
            seen = _row(Path(ing["cam"]), take)
            sources["cam"] = _source(seen)
            pip = {k: plan["pip"].get(k) for k in ("corner", "size", "margin")} | {
                "offset": float(plan["pip"].get("offset", 0.0))
            }
            pip["aspect"] = seen["width"] / max(1, seen["height"])
            self.copies.want(f"{run}|cam", [j for j in _jobs(seen, _in_order(read.pieces_of(seen), order)) if not j[0].is_file()])
        if str(plan.get("fit", "")).startswith("blur"):
            stand_ins.append(
                {"id": "sides", "say": "The soft sides beside the picture come with the finished picture.", "ready": False}
            )
        doc = {
            "state": "ready", "width": width, "height": height, "fps": [rate.numerator, rate.denominator], "frames": frames,
            "fit": plan.get("fit", "crop" if not plan else "pad"), "source_size": [row.get("width"), row.get("height")],
            "sources": sources, "pieces": pieces, "colour": colour or {}, "shades": [[a, b, c or {}] for a, b, c in shades],
            "scenes": _once(scenes),
            "moves": moves, "camera": camera, "framing": framing, "dissolves": dissolves, "layers": layers, "captions": letters,
            "sound": {
                "mix": f"{sound}.wav" if looks["sound"] else None, "voice": voice["key"] if spoken else None, "offset": voice["offset"],
                "stamp": _stamp(run, (f"work/{sound}.wav",)),
            },
            "fade_in": float(edl.get("fade_in_s") or 0), "fade_out": float(edl.get("fade_out_s") or 0),
            "intro": list(intro) if intro else None, "pip": pip, "beats": beats,
            "stamps": {
                "cut": _stamp(run, ("work/edl.json",)), "moves": _stamp(run, ("work/moves.json",)),
                "captions": _stamp(run, ("work/captions.ass",)), "graphics": _stamp(run, ("work/graphics.json",)),
                "broll": _stamp(run, ("work/broll.json",)), "camoverlay": _stamp(run, ("work/camoverlay.json",)),
                "audio": _stamp(run, ("work/audio.json",)), "cards": _stamp(run, ("work/cards.json",)), "scenes": _stamp(run, ("work/scenes.json",)),
                "layout": _stamp(run, ("work/layout.json",)),
            },
            "ready": looks, "stand_ins": stand_ins,
            "making": lettering + speaking + len([j for j in missing if not self.copies.failed(j[0])]),
        }  # fmt: skip
        return doc | {"rev": rev_of(doc)}

    @staticmethod
    def _finished(ctx: Ctx, writer: str, cut: list, fps: float, take: Path) -> dict[int, dict]:
        """The pieces the picture steps have finished (cut-out, skin, blur), as light copies made from their files."""
        from .. import mezzanine  # noqa: PLC0415

        try:
            files = mezzanine.resolve(ctx, writer, cut, fps)
        except (RushesError, OSError):
            return {}
        out = {}
        for k, src in files.items():
            key = clip_key(src)
            folder = take / "_rushes" / read.LOOK_DIR / key
            out[k] = {"key": key, "src": src, "file": folder / "light/000.mp4", "alpha": False, "side": read.COPY_SIDE}
        return out


def _row(path: Path, take: Path) -> dict:
    rushes = take / "_rushes"
    return read.look_at_file(path, take, rushes / "hashes.json", rushes / read.LOOK_DIR)


def _source(row: dict) -> dict:
    """The light copies of a recording: which of them are there."""
    light = Path(row["dir"]) / "light"
    files = [f"{k:03d}.mp4" if (light / f"{k:03d}.json").is_file() else None for k, _, _ in read.pieces_of(row)]
    return {"key": Path(row["dir"]).name, "files": files, "chunk": read.PIECE_S, "fps": read.copy_fps(row["fps"])}


def _voice(ing: dict, take: Path) -> dict:
    """The recording the voice comes from, and where Take time 0 is in it."""
    path = Path(ing.get("audio_file") or ing["main"])
    role = "audio" if ing.get("audio_file") else "main"
    row = _row(path, take)
    if not row.get("sound"):
        return {"key": None, "file": None, "offset": 0.0, "row": row}
    offset = float((ing.get("offsets") or {}).get(role, 0.0) or 0.0)
    return {"key": Path(row["dir"]).name, "file": read.voice_target(row), "offset": offset, "row": row}


def _jobs(row: dict, pieces: list, hurry: bool = True) -> list[tuple[Path, Callable[[], Any]]]:
    """``hurry``: somebody waits for the picture, so the first one goes before other work."""
    light = Path(row["dir"]) / "light"

    def make(piece: tuple[int, float, float]) -> dict:
        first = hurry and not any(light.glob("*.json"))  # nothing plays yet: this one gets the whole processor
        return read.light_copy(row, piece, len(affinity_cpus()) if first else _threads(), first)

    return [(light / f"{p[0]:03d}.json", functools.partial(make, p)) for p in pieces]


def _in_order(pieces: list, spans: list[tuple[float, float]]) -> list:
    """The light copy files in the order the edit first shows them; what it never shows comes last (a cut pulled open
    needs it)."""
    first = {}
    for n, (a, b) in enumerate(spans):
        for p in pieces:
            if a < p[2] and p[1] < b:
                first.setdefault(p[0], (n, p[1]))
    return sorted(pieces, key=lambda p: first.get(p[0], (math.inf, p[1])))
