"""The mezzanine (ADR 0006 decision 2): per-piece pictures written by the last enabled pixel-changing stage, read by
the render, and the manifest that says which pieces exist.

The writer (``pipeline.mezzanine_writer``: skin alone, or bokeh when both are on) calls ``write_piece`` for every piece
it changes and ``skip_piece`` for every piece it leaves alone (with a reason), then ``write_manifest``, which writes
``work/mezz.json`` (``rushes.mezz/1``). The render uses ``work/mezz`` only when a writer is enabled, is keyed on the
manifest (not on the folder), reads a skipped piece from the source and fails on a listed piece it cannot find.

**Frame rule.** Every per-piece writer produces **output-rate** frames: exactly ``piece.f1 - piece.f0`` frames at the
EDL's ``out_fps``. Like matte, a writer decodes the rush on the output grid: ``range_cache.piece_range(p, out_fps,
out_fps, offset)`` frames of the rush conformed with ``media.cfr_filter(out_fps)`` (the conform render applies to
source reads), so a 25 fps camera in a 30 fps edit is converted once, at the writer's decode. ``write_piece`` never
converts: a file at the output rate with exactly the piece's frames is linked; any other rate or count is
``gate_failed`` with the numbers. Render can reuse the writer's count only for the same unchanged file in this run.

**Range cache.** ``write_piece`` also stores the piece content-addressed in the range cache (``range/mezz-<writer>/``),
keyed by the material the writer passes (it must cover everything that changes the pixels: rush hash, source range,
engine fingerprint, params, output rate). The runner removes ``work/mezz`` at the end of a run once this run's qa passed
the master and no reframed Short still needs it (``release_after_run``; ``render.keep_mezzanine = false``); a later render that
needs a piece links it back from the cache, so the cleanup never forces the writer to run again. A piece pruned from
the cache meanwhile is an error with the fix (re-run the writer).

**Lifetime.** The mezzanine is read by render, qa (VMAF) and a reframed Short. None of them owns its removal, so no
derived output has to wait for the master: Shorts are built beside the render (docs/explanation/pipeline-order.md).
"""

from __future__ import annotations

import os
import shutil
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING

from .artifacts import read_artifact, write_artifact
from .contract import RushesError
from .media import count_frames, fps_of, fps_rational, probe, video_stream
from .util import link_into_place as _link

if TYPE_CHECKING:
    from .pipeline import Ctx

DIR = "mezz"  # work/mezz/<piece>.mkv
MANIFEST = "mezz.json"  # work/mezz.json


def piece_name(k: int) -> str:
    return f"{k:04d}"


def piece_path(ctx: "Ctx", k: int) -> Path:
    """work/mezz/<piece>.mkv for piece index ``k`` of the EDL: exactly f1 - f0 frames at the output rate."""
    return ctx.w(DIR) / f"{piece_name(k)}.mkv"


def _cache(ctx: "Ctx"):  # noqa: ANN202
    from .range_cache import DEFAULT_MAX_GB, RangeCache, default_root  # noqa: PLC0415

    cap = ctx.p("cache.range_max_gb")
    return RangeCache(default_root(), DEFAULT_MAX_GB if cap is None else float(cap))


def _identity(path: Path) -> tuple[int, ...] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    if not st.st_ino:
        return None
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def verified_count(ctx: "Ctx", path: Path) -> int | None:
    """Only an unchanged file verified by this run's writer can spare render a packet count."""
    verified = ctx._shared.get("mezzanine_counts", {}).get(path)
    if verified and verified[0] == _identity(path):
        return verified[1]
    return None


def write_piece(ctx: "Ctx", k: int, src: Path, frames: int, out_fps: float, material: dict) -> dict:
    """Make ``src`` (the writer's picture for piece ``k``: exactly ``frames`` frames at ``out_fps``) the piece's
    mezzanine and return its manifest entry. Another rate or count is ``gate_failed`` (never a silent conform). The
    file is stored in the range cache under ``material`` + the output rate, frame count and mezzanine codec, and handed
    out as work/mezz/<piece>.mkv."""
    writer = ctx.stage or "mezz"
    dst = piece_path(ctx, k)
    rate = fps_rational(out_fps)
    before = _identity(src)
    vs = video_stream(probe(src)) or {}
    got_rate = fps_rational(fps_of(vs)) if vs else None
    got = count_frames(src) if vs else 0
    if got_rate != rate or got != frames:
        raise RushesError(
            "gate_failed",
            f"{writer} wrote piece {piece_name(k)} with {got} frames at {got_rate} fps; it needs exactly {frames} frames "
            f"at {rate} fps",
            fix=f"the {writer} stage must decode on the output grid: range_cache.piece_range(p, out_fps, out_fps, offset) "
            "with media.cfr_filter(out_fps)",
        )
    stable = before is not None and before == _identity(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    _link(src, dst)
    cache = _cache(ctx)
    key = cache.key(
        "",
        0,
        frames,
        f"mezz/{writer}",
        {**material, "out_rate": str(rate), "codec": str(ctx.p("render.mezzanine", "ffv1") or "ffv1")},
        engine=f"mezz-{writer}",
    )
    scratch = ctx.w("scratch") / f"mezz-{os.getpid()}-{piece_name(k)}.mkv"
    _link(dst, scratch)
    cache.put(key, scratch, meta={"writer": writer, "frames": frames})
    # Publishing hard links changes ctime. Require the counted inode, size and mtime, then include
    # the final ctime in render's check too. A copy across filesystems gets its own count.
    closed = _identity(dst)
    if stable and before and closed and closed[:-1] == before[:-1]:
        ctx._shared.setdefault("mezzanine_counts", {})[dst] = (closed, got)
    return {"file": dst.name, "frames": frames, "cache_key": key}


def skip_piece(frames: int, reason: str) -> dict:
    """Manifest entry for a piece the writer leaves alone (render reads it from the source)."""
    return {"frames": frames, "skipped": reason}


def write_manifest(ctx: "Ctx", out_fps: float, pieces: dict[str, dict]) -> None:
    """``work/mezz.json``: the writer (the running stage), the output rate and every piece's entry; mezzanine files of
    pieces not written by this run are removed."""
    writer = ctx.stage
    if not writer:
        raise RushesError("internal", "the mezzanine manifest is written by the running writer stage (ctx.stage is not set)")
    d = ctx.w(DIR)
    keep = {e["file"] for e in pieces.values() if e.get("file")}
    if d.is_dir():
        for f in d.glob("*.mkv"):
            if f.name not in keep:
                f.unlink()
    r = fps_rational(out_fps)
    write_artifact(ctx.w(MANIFEST), "mezz", {"writer": writer, "rate": f"{r.numerator}/{r.denominator}", "pieces": pieces})


def load_manifest(ctx: "Ctx") -> dict | None:
    f = ctx.w(MANIFEST)
    return read_artifact(f, "mezz") if f.exists() else None


def resolve(ctx: "Ctx", writer: str, pieces: list, out_fps: float) -> dict[int, Path]:
    """Piece index -> mezzanine file for every piece the manifest lists as written; skipped pieces are absent.

    Fails (``stage_failed``, with the fix) when the manifest is missing, was written by another stage or at another rate,
    lacks a piece, or lists a piece that is neither in work/mezz nor in the range cache."""
    fix = f"re-run the {writer} stage: rushes run <take> --from {writer} --force"
    man = load_manifest(ctx)
    if man is None or man.get("writer") != writer:
        got = "no work/mezz.json" if man is None else f"work/mezz.json was written by {man.get('writer')}"
        raise RushesError("stage_failed", f"{writer} writes the mezzanine but {got}", fix=fix)
    r = fps_rational(out_fps)
    if Fraction(str(man.get("rate", "0/1"))) != r:
        raise RushesError("stage_failed", f"work/mezz.json is at {man.get('rate')} fps, the edit at {r}", fix=fix)
    entries = man.get("pieces") or {}
    out: dict[int, Path] = {}
    for k, p in enumerate(pieces):
        if p.frames <= 0:
            continue
        e = entries.get(piece_name(k))
        if e is None:
            raise RushesError("stage_failed", f"work/mezz.json has no entry for piece {piece_name(k)}", fix=fix)
        if e.get("skipped"):
            continue
        path = ctx.w(DIR) / e["file"]
        if not path.exists() and e.get("cache_key"):
            ctx._shared.get("mezzanine_counts", {}).pop(path, None)
            hit = _cache(ctx).get(e["cache_key"])
            if hit is not None:
                try:
                    _link(hit, path)
                except OSError:
                    pass  # pruned between get and link: reported below
        if not path.exists():
            raise RushesError(
                "stage_failed",
                f"mezzanine piece {piece_name(k)} is listed in work/mezz.json but missing from work/mezz and the range cache",
                fix=fix,
            )
        out[k] = path
    return out


def shorts_need_mezzanine(ctx: "Ctx") -> bool:
    """A reframed Short (``shorts.fit = "reframe"``) is built from the mezzanine: keep it for the shorts stage."""
    return ctx.shorts_enabled and ctx.p("shorts.fit", "reframe") == "reframe" and "shorts" not in (ctx.p("stages.skip") or [])


def release_after_run(ctx: "Ctx", states: dict[str, str], ok: bool) -> bool:
    """End of a run (``pipeline._run``): remove ``work/mezz`` only when this run is ok, its ``qa`` stage finished
    (``done``) and its verdict passed, a reframed Short does not still need it (``shorts`` finished in this run, or no
    reframed Short is wanted) and ``render.keep_mezzanine`` is off. A passed ``out/qa.json`` left by an earlier run
    proves nothing about this run's master, so a failed, stopped or ungated run keeps it for the re-render.
    ``states``: this run's stage outcomes (``sched.Outcome.states``); ``ok``: ``Outcome.ok``. Returns whether it was
    removed."""
    if not ok or states.get("qa") != "done":
        return False
    d = ctx.w(DIR)
    if ctx.p("render.keep_mezzanine", False) or not d.is_dir():
        return False
    try:
        passed = read_artifact(ctx.o("qa.json"), "qa").get("pass") is True
    except (OSError, ValueError, RushesError):  # no verdict (a new master), or an unreadable one: keep it
        passed = False
    if not passed or (shorts_need_mezzanine(ctx) and states.get("shorts") != "done"):
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True
