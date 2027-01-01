"""``rushes montage``: a wall of outputs that multiplies on the beat and can resolve into a mark (an opener or closer).

The wall is built only from files the user or a run supplied (``montage.source``): a folder of clips and stills, or
``runs``, the outputs of the take's earlier runs (``<take>/_rushes/*/out``: master, Shorts, thumbnails, cards). Every
file used is listed with its hash in the clip's manifest (``<clip>.json``); a file whose real path leaves the supplied
folder (a symlink out of it) is refused.

Plan (``plan``): the grid multiplies 1, 4, 16, 64, ... tiles (a side of 1, 2, 4, 8, ...) up to ``montage.max_tiles``;
each step lasts whole beats of the beat grid when one is given (``bpm``, ``beat0``), else ``STEP_S``. Cells keep the
frame's aspect and each tile is cut from the middle of a real frame of its source, scaled at its native aspect (one
scale for both axes, never stretched). Which source and which frame of a clip goes in which cell comes from a
``random.Random(seed)``: one seed always gives the same wall. A cell that touches a protected box (the one-line read, a
face) is cut back to its largest part clear of it, or stays empty when under ``MIN_CELL_SHARE`` of it is left; a tilted
wall is cleared again over those boxes. With ``montage.tilt`` the last wall tips back like a floor over ``TILT_FRAMES``
frames. With ``montage.resolve_to`` (an SVG or PNG mask, its empty margin left out) the wall flattens and resolves into
the mark: the cells the mask covers most keep their tiles, as many as make the mark's ink area, every other cell fades
out, and the mark holds still for ``HOLD_S``. Without a mask the last wall holds.

Gates (``gates``), written to the manifest: ``montage_read_clear`` (no tile in any step touches a protected box),
``montage_sources_supplied`` (every tile's file is in the manifest and inside the supplied inputs),
``montage_mark_coverage`` (the lit cells' area is the mask's ink area within ``COVERAGE_TOL``), ``montage_mark_shape``
(the lit cells hold at least ``SHAPE_MIN`` of the mask's ink: the area alone says nothing about the shape) and
``montage_hold_still`` (the final hold has no picture change).

Invariants:
- One seed gives the same layout. Test: tests/test_montage.py::test_the_layout_is_deterministic_for_a_seed
- A tile is never stretched. Test: tests/test_montage.py::test_tiles_are_cut_from_the_frame_at_its_native_aspect
- Each step shows the planned number of tiles. Test: tests/test_montage.py::test_each_step_has_the_planned_tile_count
- The mark's lit area is the mask's within 2 %. Test: tests/test_montage.py::test_the_mark_covers_the_mask_within_two_percent
- The lit cells follow the mask's shape. Test: tests/test_montage.py::test_a_wall_too_coarse_for_the_mark_fails_the_shape_gate
- Touching tiles show different files. Test: tests/test_montage.py::test_touching_tiles_show_different_files
- The final hold never changes. Test: tests/test_montage.py::test_the_clip_ends_on_a_still_hold_of_the_mark
- No tile over a protected box. Test: tests/test_montage.py::test_no_tile_touches_the_protected_read
- The credits of the outputs it is built from go along. Test: tests/test_credit_everywhere.py::test_every_way_out_names_whom_it_owes
- Only supplied files, each listed. Test: tests/test_montage.py::test_a_file_from_outside_the_supplied_folder_is_refused
"""

from __future__ import annotations

import hashlib
import math
import random
import subprocess
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

from . import made_facts, sdr
from .contract import RushesError
from .ffpipe import Pipe
from .footage import owed
from .util import put_in_place, restore_replaced

STILLS = {".png", ".jpg", ".jpeg", ".webp"}
CLIPS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
STEP_S = 0.5  # a wall step without a beat grid
MIN_STEP_S = 0.4  # a beat step is whole beats, at least this long
TILT_FRAMES = 24  # the floor tilt eases in over this many frames (20-30)
RESOLVE_FRAMES = 18  # unused cells fade and the wall flattens
HOLD_S = 1.25  # the resolved mark (or the last wall) holds still (1.0-1.5 s)
COVERAGE_TOL = 0.02
SHAPE_MIN = 0.92  # share of the mask's ink the lit cells hold: under it the wall is too coarse to read as the mark
MIN_CELL_SHARE = 0.5  # a cell cut back clear of a protected box keeps its tile while this much of it is left
GUTTER = 0.06  # empty margin round each tile, a share of the cell's short side
FRAMES_PER_CLIP = 4  # distinct frames taken from one clip
BACKGROUND = (12, 14, 18)
Box = tuple[float, float, float, float]  # normalised x, y, w, h


@dataclass
class Tile:
    cell: tuple[int, int]  # (column, row)
    box: Box  # the cell, normalised
    source: str  # path of the file (as listed in the manifest)
    at: float  # second of a clip the frame is cut from (0 for a still)


@dataclass
class Step:
    side: int  # side x side cells
    f0: int  # first frame
    frames: int
    tiles: list[Tile] = field(default_factory=list)


@dataclass
class Plan:
    width: int
    height: int
    fps: float
    seed: int
    steps: list[Step]
    protect: list[Box]
    tilt_frames: int
    resolve_frames: int
    hold_frames: int
    mark: list[tuple[int, int]] | None  # cells kept by the mask, or None without one
    coverage: dict | None  # {ink, lit, error}
    sources: list[dict]  # {path, kind, sha256}
    roots: list[str]

    @property
    def frames(self) -> int:
        last = self.steps[-1]
        return last.f0 + last.frames + self.resolve_frames + self.hold_frames

    @property
    def hold_start(self) -> int:
        return self.frames - self.hold_frames

    def as_dict(self) -> dict:
        return {
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "seed": self.seed,
            "frames": self.frames,
            "hold": {"f0": self.hold_start, "frames": self.hold_frames},
            "tilt_frames": self.tilt_frames,
            "resolve_frames": self.resolve_frames,
            "protect": [list(b) for b in self.protect],
            "steps": [
                {
                    "side": s.side,
                    "f0": s.f0,
                    "frames": s.frames,
                    "tiles": [
                        {"cell": list(t.cell), "box": [round(v, 6) for v in t.box], "source": t.source, "at": t.at}
                        for t in s.tiles
                    ],
                }
                for s in self.steps
            ],
            "mark": [list(c) for c in self.mark] if self.mark is not None else None,
            "coverage": self.coverage,
            "sources": self.sources,
            "roots": self.roots,
        }


# ------------------------------------------------------------------------------------------------ sources


def _media(folder: Path, skip: set[Path]) -> list[Path]:
    out = []
    for p in sorted(folder.rglob("*")):
        if p.suffix.lower() in STILLS | CLIPS and p.is_file() and p.resolve() not in skip and not p.name.startswith("."):
            out.append(p)
    return out


def collect(source: str, take: Path | None, *, skip: list[Path] = ()) -> tuple[list[Path], list[Path]]:
    """(files, roots) for ``montage.source``: a folder (relative to ``take`` when given), or ``runs``: the outputs of the
    take's earlier runs. ``skip`` leaves out files (the clip being written). Refuses an empty source."""
    skipped = {Path(p).resolve() for p in skip}
    src = str(source or "").strip()
    if not src:
        raise RushesError(
            "usage", "montage.source is empty: nothing to build a wall from", fix="set montage.source to a folder or runs"
        )
    if src == "runs":
        if take is None:
            raise RushesError("usage", "montage.source = runs needs the take folder", fix="pass the take folder")
        roots = sorted(d for d in (Path(take) / "_rushes").glob("*/out") if d.is_dir())
    else:
        root = Path(src).expanduser()
        if not root.is_absolute() and take is not None:
            root = Path(take) / root
        if not root.is_dir():
            raise RushesError("usage", f"montage source folder not found: {root}", fix="fix montage.source")
        roots = [root]
    files = [p for r in roots for p in _media(r, skipped)]
    if not files:
        raise RushesError(
            "usage", f"no clips or stills in the montage source ({src})", fix="add clips or stills, or run the take first"
        )
    return files, roots


def _inside(path: Path, roots: list[Path]) -> bool:
    real = Path(path).resolve()
    return any(real.is_relative_to(Path(r).resolve()) for r in roots)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _duration(path: Path) -> float:
    from .media import probe_media  # noqa: PLC0415 - a list that only looks like a clip reads other files

    try:
        return float(probe_media(path).get("format", {}).get("duration") or 0.0)
    except Exception:  # noqa: BLE001 - an unreadable clip is refused below
        return 0.0


# ------------------------------------------------------------------------------------------------ plan


def sides(max_tiles: int) -> list[int]:
    """The grid sides of the wall's steps: 1, 2, 4, ... while side x side fits ``max_tiles``."""
    out, s = [1], 2
    while s * s <= int(max_tiles):
        out.append(s)
        s *= 2
    return out


def step_frames(n_steps: int, fps: float, bpm: float | None, beat0: float) -> list[int]:
    """First frame of each step and the end, on the beat grid when there is one (each step whole beats)."""
    if bpm and bpm > 0:
        beat = 60.0 / float(bpm)
        per = max(1, math.ceil(MIN_STEP_S / beat - 1e-9))
        lead = float(beat0) % beat if beat0 else 0.0
        times = [0.0] + [lead + (k + 1) * per * beat for k in range(n_steps)]
    else:
        times = [k * STEP_S for k in range(n_steps + 1)]
    return [round(t * fps) for t in times]


def _clear(box: Box, protect: list[Box]) -> Box | None:
    """``box``, or its largest part above, below, left or right of each protected box it touches; None when that part
    is under ``MIN_CELL_SHARE`` of the cell."""
    x, y, w, h = box
    for p in protect:
        if not _hits((x, y, w, h), p):
            continue
        px0, py0, px1, py1 = p[0], p[1], p[0] + p[2], p[1] + p[3]
        parts = [(x, y, w, py0 - y), (x, py1, w, y + h - py1), (x, y, px0 - x, h), (px1, y, x + w - px1, h)]
        x, y, w, h = max(parts, key=lambda b: max(0.0, b[2]) * max(0.0, b[3]))
        if w <= 0 or h <= 0:
            return None
    if w * h < MIN_CELL_SHARE * box[2] * box[3] - 1e-12:
        return None
    return (x, y, w, h)


def _cells(side: int, protect: list[Box]) -> list[tuple[tuple[int, int], Box]]:
    """The cells of a ``side`` grid that show a tile, each as the box its tile fits in (clear of ``protect``)."""
    out = []
    for r in range(side):
        for c in range(side):
            box = _clear((c / side, r / side, 1 / side, 1 / side), protect)
            if box is not None:
                out.append(((c, r), box))
    return out


def _deal(cells: list[tuple[int, int]], pool: list[tuple[str, float]], rng: random.Random) -> list[tuple[str, float]]:
    """The (source, second) of each cell, in reading order: the least used picture whose file is not already in a
    touching cell (left, above, both upper diagonals), ties by ``rng``. A fixed cycle would line up with the grid and
    show as stripes. With too few files for that, the fewest touching repeats win."""
    used = dict.fromkeys(pool, 0)
    at: dict[tuple[int, int], str] = {}
    out = []
    for c, r in cells:
        near = [at.get(n) for n in ((c - 1, r), (c, r - 1), (c - 1, r - 1), (c + 1, r - 1))]
        pick = min(pool, key=lambda q: (near[:2].count(q[0]), near[2:].count(q[0]), used[q], rng.random()))
        used[pick] += 1
        at[(c, r)] = pick[0]
        out.append(pick)
    return out


def _hits(a: Box, b: Box) -> bool:
    return min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > 1e-9 and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > 1e-9


def mask_alpha(mask: Path, width: int, height: int) -> np.ndarray:
    """The mask as ink 0..1 at ``width`` x ``height``: a PNG's alpha (its luminance, dark = ink, when it is opaque), an
    SVG rasterised by FFmpeg (librsvg)."""
    mask = Path(mask)
    if not mask.is_file():
        raise RushesError("usage", f"montage mask not found: {mask}", fix="fix montage.resolve_to")
    if mask.suffix.lower() == ".svg":
        with tempfile.TemporaryDirectory() as d:
            png = Path(d) / "mask.png"
            cmd = [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-i",
                str(mask),
                "-vf",
                f"scale={width}:{height}:force_original_aspect_ratio=decrease",
            ]
            cmd += ["-frames:v", "1", "-pix_fmt", "rgba", str(png)]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, encoding="utf-8", errors="replace")
            if res.returncode != 0 or not png.exists():
                raise RushesError(
                    "usage",
                    f"cannot rasterise the SVG mask {mask.name}: {res.stderr.strip()[-300:]}",
                    fix="use an FFmpeg built with librsvg, or a PNG mask",
                )
            im = Image.open(png).convert("RGBA")
            im.load()
    else:
        im = Image.open(mask).convert("RGBA")
    a = np.asarray(im.getchannel("A"), np.float32) / 255
    if a.min() > 0.99:  # an opaque mask: dark is ink
        a = 1 - np.asarray(im.convert("L"), np.float32) / 255
    return a


def _mark_cells(
    alpha: np.ndarray, side: int, aspect: float, free: list[tuple[int, int]], protect: list[Box]
) -> tuple[list[tuple[int, int]], dict]:
    """The cells of a ``side`` grid the mark keeps: the mask is fitted (contained, centred, a margin round it, its own
    aspect in a frame ``aspect`` wide per unit of height) clear of a protected band at the top or bottom, each free
    cell's ink share is measured, and the cells with the most ink are kept, as many as make the mask's ink area (ties:
    reading order)."""
    share, total = _ink(alpha, side, aspect, protect)
    order = sorted(free, key=lambda c: (-share[c[1], c[0]], c[1], c[0]))
    keep = sorted(order[: min(max(1, round(total)), len(order))], key=lambda c: (c[1], c[0]))
    return keep, _coverage(share, total, keep)


def _ink(alpha: np.ndarray, side: int, aspect: float, protect: list[Box]) -> tuple[np.ndarray, float]:
    """Measure mask coverage before choosing any cells."""
    G = 1024  # measuring raster of the normalised frame: a cell is G / side square
    y0, y1 = 0.0, 1.0
    for p in protect:
        if p[2] >= 0.5:  # a band across the frame
            if p[1] + p[3] / 2 > 0.5:
                y1 = min(y1, p[1])
            else:
                y0 = max(y0, p[1] + p[3])
    margin = 0.08
    bx0, bx1 = margin, 1 - margin
    by0, by1 = y0 + margin * (y1 - y0), y1 - margin * (y1 - y0)
    rows, cols = np.nonzero(alpha > 1 / 255)  # the mark is its ink: an SVG's or PNG's empty margin is left out
    if rows.size:
        alpha = alpha[rows.min() : rows.max() + 1, cols.min() : cols.max() + 1]
    ah, aw = alpha.shape
    scale = min((bx1 - bx0) * aspect / aw, (by1 - by0) / ah)  # frame heights per mask pixel
    w_n, h_n = aw * scale / aspect, ah * scale
    pw, ph = max(1, round(w_n * G)), max(1, round(h_n * G))
    ox, oy = round(((bx0 + bx1) / 2 - w_n / 2) * G), round(((by0 + by1) / 2 - h_n / 2) * G)
    small = Image.fromarray((np.clip(alpha, 0, 1) * 255).astype(np.uint8)).resize((pw, ph), Image.Resampling.BOX)
    ink = np.zeros((G, G), np.float32)
    ink[oy : oy + ph, ox : ox + pw] = (np.asarray(small, np.float32) / 255)[: G - oy, : G - ox]
    cell = G // side
    share = ink[: cell * side, : cell * side].reshape(side, cell, side, cell).mean(axis=(1, 3))  # [row, col]
    total = float(ink.sum()) / (cell * cell)  # the mask's ink, in cells
    return share, total


def _coverage(share: np.ndarray, total: float, keep: list[tuple[int, int]]) -> dict:
    err = abs(len(keep) - total) / total if total > 0 else 1.0
    inside = float(sum(share[r, c] for c, r in keep)) / total if total > 0 else 0.0
    return {"ink_cells": round(total, 4), "lit_cells": len(keep), "error": round(err, 6), "ink_inside": round(inside, 6)}


def _layout_python(
    pool: list[tuple[str, float]],
    rng: random.Random,
    max_tiles: int,
    fps: float,
    bpm: float | None,
    beat0: float,
    protect: list[Box],
    tilt_frames: int,
    alpha: np.ndarray | None,
    aspect: float,
) -> tuple:
    ss = sides(max_tiles)
    bounds = step_frames(len(ss), fps, bpm, beat0)
    steps = []
    for i, side in enumerate(ss):
        cells = _cells(side, protect)
        tiles = [Tile(c, b, *pick) for (c, b), pick in zip(cells, _deal([c for c, _ in cells], pool, rng))]
        steps.append(Step(side, bounds[i], bounds[i + 1] - bounds[i], tiles))
    if tilt_frames and steps[-1].frames < tilt_frames:  # the floor tilt plays out on the last wall
        steps[-1].frames = tilt_frames
    mark = coverage = None
    if alpha is not None:
        last = steps[-1]
        mark, coverage = _mark_cells(alpha, last.side, aspect, [t.cell for t in last.tiles], protect)
    return steps, mark, coverage


def plan(
    files: list[Path],
    roots: list[Path],
    *,
    width: int,
    height: int,
    fps: float = 30.0,
    seed: int = 0,
    max_tiles: int = 64,
    tilt: bool = False,
    mask: Path | None = None,
    protect: list[Box] = (),
    bpm: float | None = None,
    beat0: float = 0.0,
) -> Plan:
    """The montage's plan: steps, tiles, the mark's cells and the source manifest (see the module doc)."""
    W, H = int(width) // 2 * 2, int(height) // 2 * 2
    protect = [tuple(float(v) for v in b) for b in protect]
    sources = []
    for p in files:
        if not _inside(p, roots):
            raise RushesError(
                "usage",
                f"montage source {p} is outside the supplied inputs (its real path is {Path(p).resolve()})",
                fix="copy the file into the montage source folder instead of linking to it",
            )
        kind = "clip" if p.suffix.lower() in CLIPS else "still"
        sources.append({"path": str(p), "kind": kind, "sha256": _sha256(p)})
    rng = random.Random(int(seed))
    times: dict[str, list[float]] = {}
    for s in sources:
        if s["kind"] == "clip":
            d = _duration(Path(s["path"]))
            if d <= 0:
                raise RushesError("usage", f"montage clip has no readable picture: {s['path']}", fix="remove it from the source")
            times[s["path"]] = sorted(round(d * rng.uniform(0.15, 0.85), 3) for _ in range(FRAMES_PER_CLIP))
        else:
            times[s["path"]] = [0.0]
    pool = [(s["path"], t) for s in sources for t in times[s["path"]]]
    tilt_frames = TILT_FRAMES if tilt else 0
    alpha = mask_alpha(Path(mask), 1024, 1024) if mask is not None else None
    args = (pool, rng, max_tiles, fps, bpm, beat0, protect, tilt_frames, alpha, W / H if alpha is not None else 1.0)
    from .native.exact import pick  # noqa: PLC0415
    from .native.highlights import layout  # noqa: PLC0415

    steps, mark, coverage = pick("montage_plan", lambda: layout(*args), lambda: _layout_python(*args), strict=True)
    return Plan(
        W,
        H,
        float(fps),
        int(seed),
        steps,
        protect,
        tilt_frames,
        RESOLVE_FRAMES if mask is not None or tilt_frames else 0,
        max(1, round(HOLD_S * fps)),
        mark,
        coverage,
        sources,
        [str(r) for r in roots],
    )


# ------------------------------------------------------------------------------------------------ pictures


@lru_cache(maxsize=512)
def _frame_of(path: str, at: float, w: int, h: int) -> Image.Image:
    """A ``w`` x ``h`` tile cut from the middle of the source's frame at ``at`` s, scaled at its own aspect to cover it."""
    if Path(path).suffix.lower() in CLIPS:
        cmd = [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{at:.3f}",
            "-i",
            path,
            "-vf",
            f"null{sdr.then(path)}",
            "-frames:v",
            "1",
            "-f",
            "image2pipe",
            "-vcodec",
            "png",
            "-",
        ]
        raw = subprocess.run(cmd, capture_output=True, check=False).stdout
        if not raw:
            raise RushesError("stage_failed", f"montage: cannot read a frame of {path} at {at:.2f} s", fix="check the clip plays")
        import io  # noqa: PLC0415

        im = Image.open(io.BytesIO(raw)).convert("RGB")
    else:
        im = Image.open(path).convert("RGB")
    k = max(w / im.width, h / im.height)  # one scale for both axes: the picture keeps its aspect, never stretched
    sw, sh = max(w, round(im.width * k)), max(h, round(im.height * k))
    x0, y0 = (sw - w) // 2, (sh - h) // 2  # the tile is cut from the middle of the scaled frame
    return im.resize((sw, sh), Image.Resampling.LANCZOS).crop((x0, y0, x0 + w, y0 + h))


def _canvas(plan: Plan, step: Step, only: set[tuple[int, int]] | None = None) -> Image.Image:
    W, H = plan.width, plan.height
    im = Image.new("RGB", (W, H), BACKGROUND)
    cw, ch = W / step.side, H / step.side
    g = max(1, round(GUTTER * min(cw, ch))) if step.side > 1 else 0
    for t in step.tiles:
        if only is not None and t.cell not in only:
            continue
        bx, by, bw_n, bh_n = t.box  # the cell, or its part clear of a protected box: never a pixel outside it
        x0, y0 = math.ceil(bx * W - 1e-6), math.ceil(by * H - 1e-6)
        x1, y1 = math.floor((bx + bw_n) * W + 1e-6), math.floor((by + bh_n) * H + 1e-6)
        bw, bh = x1 - x0 - 2 * g, y1 - y0 - 2 * g
        pic = _frame_of(t.source, t.at, max(1, bw), max(1, bh))
        im.paste(pic, (x0 + g, y0 + g))
    return im


def _perspective(im: Image.Image, p: float) -> Image.Image:
    """``im`` tipped back like a floor by ``p`` (0 flat, 1 full): the top edge recedes (narrower, lower)."""
    if p <= 0:
        return im
    W, H = im.size
    inset, drop = 0.16 * W * p, 0.12 * H * p
    dst = [(inset, drop), (W - inset, drop), (W, H), (0, H)]
    src = [(0, 0), (W, 0), (W, H), (0, H)]
    A, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        A += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        b += [u, v]
    coeffs = np.linalg.solve(np.array(A, float), np.array(b, float))
    return im.transform((W, H), Image.Transform.PERSPECTIVE, tuple(coeffs), Image.Resampling.BICUBIC, fillcolor=BACKGROUND)


def _ease(u: float) -> float:
    u = min(1.0, max(0.0, u))
    return 1 - (1 - u) ** 3


def _guarded(plan: Plan, im: Image.Image, tilt: float) -> Image.Image:
    """A tilted wall moves its tiles: the protected boxes are cleared again after the tilt (a flat wall never enters
    them: its tiles fit inside cells clear of them)."""
    if tilt <= 0 or not plan.protect:
        return im
    W, H = plan.width, plan.height
    for x, y, w, h in plan.protect:
        box = (math.floor(x * W), math.floor(y * H), math.ceil((x + w) * W), math.ceil((y + h) * H))
        im.paste(BACKGROUND, box)
    return im


def frames(plan: Plan):  # noqa: ANN201 - a generator of PIL images
    """Every frame of the montage, in order."""
    for i, s in enumerate(plan.steps):
        canvas = _canvas(plan, s)
        last = i == len(plan.steps) - 1
        for k in range(s.frames):
            p = _ease((k + 1) / plan.tilt_frames) if last and plan.tilt_frames else 0.0
            yield _guarded(plan, _perspective(canvas, p), p)
    last = plan.steps[-1]
    full = _canvas(plan, last)
    kept = _canvas(plan, last, set(plan.mark)) if plan.mark is not None else full
    tilt0 = 1.0 if plan.tilt_frames else 0.0
    for k in range(plan.resolve_frames):
        u = _ease((k + 1) / plan.resolve_frames)
        p = tilt0 * (1 - u)
        yield _guarded(plan, _perspective(Image.blend(full, kept, u), p), p)
    still = kept
    for _ in range(plan.hold_frames):
        yield still


def contact_sheet(plan: Plan, out: Path, width: int = 480) -> Path:
    """One picture of each wall step's last frame and the resolved mark, side by side in rows of three."""
    picks = [s.f0 + s.frames - 1 for s in plan.steps] + [plan.frames - 1]
    got = {}
    for n, im in enumerate(frames(plan)):
        if n in picks:
            got[n] = im.resize((width, round(width * plan.height / plan.width)), Image.Resampling.LANCZOS)
    h = round(width * plan.height / plan.width)
    cols = min(3, len(picks))
    rows = math.ceil(len(picks) / cols)
    pad = 8
    sheet = Image.new("RGB", (cols * width + (cols + 1) * pad, rows * h + (rows + 1) * pad), (255, 255, 255))
    for j, n in enumerate(picks):
        sheet.paste(got[n], (pad + (j % cols) * (width + pad), pad + (j // cols) * (h + pad)))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


# ------------------------------------------------------------------------------------------------ gates


def hold_hashes(clip: Path, start: int) -> list[str]:
    """MD5 of each decoded frame of ``clip`` from frame ``start`` on (the delivered hold, as a player shows it)."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(clip),
        "-map",
        "0:v",
        "-vf",
        f"select=gte(n\\,{int(start)})",
        "-fps_mode",
        "passthrough",
    ]
    res = subprocess.run(
        [*cmd, "-f", "framemd5", "-"], capture_output=True, text=True, check=False, encoding="utf-8", errors="replace"
    )
    return [ln.rsplit(",", 1)[-1].strip() for ln in res.stdout.splitlines() if ln and not ln.startswith("#")]


def gates(plan: Plan, held: list[str] | None = None) -> dict:
    """``{gate: bool}`` plus ``info`` for the plan (and, given the decoded hold's frame hashes, the still hold)."""
    over = [
        {"step": i, "cell": list(t.cell)}
        for i, s in enumerate(plan.steps)
        for t in s.tiles
        if any(_hits(t.box, p) for p in plan.protect)
    ]
    listed = {s["path"] for s in plan.sources}
    roots = [Path(r) for r in plan.roots]
    stray = sorted(
        {t.source for s in plan.steps for t in s.tiles if t.source not in listed or not _inside(Path(t.source), roots)}
    )
    res: dict = {"montage_read_clear": not over, "montage_sources_supplied": not stray}
    info: dict = {"montage_read_clear": over, "montage_sources_supplied": stray}
    if plan.coverage is not None:
        res["montage_mark_coverage"] = plan.coverage["error"] <= COVERAGE_TOL
        info["montage_mark_coverage"] = plan.coverage
        res["montage_mark_shape"] = plan.coverage["ink_inside"] >= SHAPE_MIN
        info["montage_mark_shape"] = {"ink_inside": plan.coverage["ink_inside"], "min": SHAPE_MIN}
    if held is not None:
        changes = sum(1 for a, b in zip(held, held[1:]) if a != b)
        res["montage_hold_still"] = len(held) == plan.hold_frames and changes == 0
        info["montage_hold_still"] = {"frames": len(held), "planned": plan.hold_frames, "changes": changes}
    return res | {"info": info}


# ------------------------------------------------------------------------------------------------ render


def _yuv420(im: Image.Image) -> bytes:
    """``im`` as planar BT.709 limited-range 4:2:0 (chroma the mean of each 2 x 2 block): the encoder's exact input."""
    a = np.asarray(im, np.float32) / 255
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    sub = a.reshape(a.shape[0] // 2, 2, a.shape[1] // 2, 2, 3).mean(axis=(1, 3))
    ys = 0.2126 * sub[..., 0] + 0.7152 * sub[..., 1] + 0.0722 * sub[..., 2]
    cb, cr = (sub[..., 2] - ys) / 1.8556, (sub[..., 0] - ys) / 1.5748
    planes = [16 + 219 * y, 128 + 224 * cb, 128 + 224 * cr]
    return b"".join(np.clip(np.rint(p), 0, 255).astype(np.uint8).tobytes() for p in planes)


def _encode(plan: Plan, pictures, n: int, out: Path, tags: Sequence[str] = ()) -> None:  # noqa: ANN001 - an iterable of yuv420p frames (bytes)
    """H.264 of ``n`` yuv420p ``pictures`` into ``out``, with a silent stereo track. Coding is causal (no B-frames, no
    lookahead, no scene-cut keyframes): each frame's bits depend only on the frames before it, so two encodes that share
    their first frames code them alike."""
    W, H, fps = plan.width, plan.height, plan.fps
    # the input carries the output's colour tags: an untagged input would be converted to them, and the frames x264
    # gets would no longer be the bytes given
    colour = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}", "-r", f"{fps}"]
    cmd += [*colour, "-i", "-", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a"]
    cmd += ["-c:v", "libx264", "-crf", "16", "-bf", "0", "-x264-params", "rc-lookahead=0:sync-lookahead=0:mbtree=0:scenecut=0"]
    cmd += ["-pix_fmt", "yuv420p", *colour]
    cmd += [
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-frames:v",
        str(n),
        "-t",
        f"{n / fps:.6f}",
        "-movflags",
        "+faststart",
        *tags,
        str(out),
    ]
    enc = Pipe(cmd, stdin=True)
    assert enc.stdin is not None
    try:
        for k, pic in enumerate(pictures):
            if k >= n:
                break
            enc.stdin.write(pic)
    except BrokenPipeError:
        pass
    except BaseException:
        enc.abort()
        out.unlink(missing_ok=True)
        raise
    code, err = enc.finish()
    if code != 0:
        out.unlink(missing_ok=True)
        raise RushesError(
            "stage_failed", f"montage encode failed: {err[-800:]}", fix="check that ffmpeg is installed (rushes doctor)"
        )


def _decoded_frame(clip: Path, k: int) -> bytes:
    """Frame ``k`` of ``clip`` as the decoder gives it (yuv420p)."""
    cmd = ["ffmpeg", "-v", "error", "-i", str(clip), "-map", "0:v", "-vf", f"select=eq(n\\,{int(k)})", "-fps_mode", "passthrough"]
    cmd += ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"]
    return subprocess.run(cmd, capture_output=True, check=False).stdout


def sources_shown(files: Iterable[str | Path]) -> owed.Shown:
    """The pictures of others in the files of the wall: a found file itself, or what an output of a run shows."""
    out: owed.Shown = {}
    for f in map(Path, files):
        owed.join(out, owed.of_file(f))
    return out


def render(plan: Plan, out: Path) -> dict:
    """Encode the montage into ``out`` (.mp4, H.264 BT.709, a silent stereo track like any bumper) and write the
    manifest beside it (``out`` with ``.json``): the plan, every source file with its hash, and the gate results.

    The hold has no picture change at all: a still fed to a lossy encoder is refined frame after frame (a faint creep).
    So the clip is coded up to the hold's first frame, that frame is decoded as the encoder rebuilt it, and the final
    encode gets this rebuilt picture for the rest of the hold: it matches its reference exactly, so every block of
    those frames is a copy of it."""
    n, h, fps = plan.frames, plan.hold_start, plan.fps
    out = Path(out)
    tmp = owed.new_name(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    shown = sources_shown(dict.fromkeys(t.source for s in plan.steps for t in s.tiles))
    owed.refuse_unknown(shown)
    restore_replaced(out.parent, below=False)
    with tempfile.TemporaryDirectory(dir=out.parent) as d:
        head = Path(d) / "head.mp4"
        _encode(plan, (_yuv420(im) for im in frames(plan)), h + 1, head)
        rebuilt = _decoded_frame(head, h)
    if len(rebuilt) != plan.width * plan.height * 3 // 2:
        raise RushesError("stage_failed", "montage: cannot decode the hold's first frame", fix="check ffmpeg (rushes doctor)")

    def pictures():  # noqa: ANN202
        for k, im in enumerate(frames(plan)):
            yield _yuv420(im) if k <= h else rebuilt

    made = made_facts.of_files(sorted({Path(t.source) for s in plan.steps for t in s.tiles}))
    try:
        _encode(plan, pictures(), n, tmp, made_facts.mark(made))  # known again without its manifest
        result = gates(plan, hold_hashes(tmp, plan.hold_start))
        data = {"clip": str(out), "frames": n, "seconds": round(n / fps, 6)} | plan.as_dict() | {"gates": result}
        data["generated"] = made.record(tmp)
        data |= {"sources_shown": shown} if shown else {}  # a video that opens with this clip reads them here
        with owed.goes_along(out, shown, data) as said:
            put_in_place(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        "path": str(out),
        "manifest": str(out.with_suffix(".json")),
        "frames": n,
        "seconds": round(n / fps, 6),
        "steps": [len(s.tiles) for s in plan.steps],
        "gates": {k: v for k, v in result.items() if k != "info"},
        **({"credits_file": str(owed.beside(out))} if said else {}),
    }
