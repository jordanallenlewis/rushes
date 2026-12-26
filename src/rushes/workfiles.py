"""The working files a project no longer needs: what runs that were stopped left behind, and matte ranges of older settings.

Two folders below a run folder grew without end (#636):

- ``work/scratch/`` holds files a step is just making. Each is named after the process that makes it, and it is a leftover
  once that process is gone. They go at the start of the next run.
- ``work/ranges/`` holds what the range engines (matte, depth) handed out, one file per piece and settings. The step that
  asked for them has long put its result elsewhere; they save the next run a look into the shared cache. A list beside
  them (``used.json``) says which ones each step's last finished run asked for. Those stay; of the rest the oldest go
  until the folder is within ``cache.take_ranges_max_gb``. One that is wanted again comes from the shared cache or is made
  again.

``rushes cache info <take>`` shows both and ``rushes cache gc <take>`` clears them. What goes is named before it goes.

`lack_of_space` reckons what a run will write before it starts, so a full disk is no surprise three hours in.

Invariants:
- Leftovers of a process that is gone are removed, those of a living one stay. Test: tests/test_workfiles.py::test_leftovers_of_a_dead_process_go_and_those_of_a_living_one_stay
- What the current settings use is never removed. Test: tests/test_workfiles.py::test_older_ranges_go_first_and_what_the_settings_use_stays
- A folder another run holds is not touched, and nothing outside the two folders is. Test: tests/test_workfiles.py::test_a_project_another_run_holds_is_not_touched
- What goes is said before it goes. Test: tests/test_workfiles.py::test_what_goes_is_said_before_it_goes
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import stat
import threading
import time
from collections.abc import Generator, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .cache import RunLock, atomic_write
from .contract import RushesError
from .util import _pid_alive, log

if TYPE_CHECKING:
    from .pipeline import Ctx

SCRATCH, RANGES, USED = "scratch", "ranges", "used.json"
DEFAULT_RANGES_GB = 5.0
NAMELESS_S = 3600.0  # a scratch file that names no process (older versions) is a leftover when untouched for this long
# Only names Rushes itself makes: foreground-<pid>-0003.mkv, skin-<pid>-..., an engine's folder of any family, a plugin's
# too, matte-birefnet-pid<pid>-ab12cd34, .<range>.mkv.<pid>.tmp, .mezz-<pid>-0003.mkv.<pid>.tmp
_OWNER = re.compile(
    r"^\w+-.+-pid(\d{1,9})-\w{8}$"
    r"|^(?:foreground|matte-refine|skin|bokeh|mezz|spokentype-look|spokentype-people)-(\d{1,9})(?:-[\w.-]+)?\.mkv$"
    r"|^\.(?:[0-9a-f]{32}(?:\.\w+)?|(?:skin|bokeh|mezz)-\d{1,9}-[\w.-]+\.mkv)\.(\d{1,9})\.tmp$"
)
# and those of older versions, without a number: the folder matte-birefnet-ab12cd34 of a family they had, one fixed file
_KINDS = "asr|audiotag|bokeh|cards|depth|encode|face|frames|graphics|matte|matte_finish|qa_alpha|skin"
_NAMELESS = re.compile(rf"^(?:ff-progress|(?:{_KINDS})-[\w.-]+)-\w{{8}}$")
_NAMELESS_FILE = "spokentype-look.mkv"
_RANGE = re.compile(r"^[0-9a-f]{32}(?:\.\w+)?$")
RANGE_STEPS = ("matte", "bokeh", "spokentype")  # the steps that ask a range engine
NOTHING = {"now": [], "before": []}
_lock = threading.Lock()


@dataclass(frozen=True)
class Item:
    """One file or folder that may go, ``bytes`` as they would come free (a file the shared cache still holds: 0)."""

    path: Path
    bytes: int
    used: float  # when it was last written or linked


# ------------------------------------------------------------------------------------------------------- what is there
def _plain(outdir: Path, name: str) -> Path | None:
    """``<outdir>/work/<name>`` when it is a real folder there: a link could lead anywhere, so it is left alone. None too
    for a folder no run has worked in (no ``state.json``): ``--out`` may name any folder."""
    d = Path(outdir)
    if not (d / "state.json").is_file():
        return None
    for part in ("work", name):
        d = d / part
        try:
            if not stat.S_ISDIR(os.lstat(d).st_mode) or os.path.realpath(d) != os.path.join(os.path.realpath(d.parent), part):
                return None
        except OSError:
            return None
    return d


def _entries(d: Path) -> list[Path]:
    try:
        with os.scandir(d) as found:
            return sorted(Path(e.path) for e in found)
    except OSError:
        return []


def _files(p: Path) -> Iterator[tuple[tuple[int, int], os.stat_result]]:
    """Every file of ``p`` with what identifies it on the disk, links not followed."""
    stack = [str(p)]
    while stack:
        at = stack.pop()
        try:
            st = os.lstat(at)
            if stat.S_ISDIR(st.st_mode):
                with os.scandir(at) as found:
                    stack += [e.path for e in found]
            yield (st.st_dev, st.st_ino), st
        except OSError:
            continue


def _items(paths: Iterable[Path]) -> list[Item]:
    """What removing ``paths`` frees. A file with another name elsewhere (the shared cache, a finished matte) frees
    nothing; one named twice among ``paths`` is counted once, with the last of its names."""
    seen: dict[tuple[int, int], int] = {}
    out = []
    for p in paths:
        size, used = 0, 0.0
        for key, st in _files(p):
            used = max(used, st.st_mtime, st.st_ctime)
            if stat.S_ISREG(st.st_mode):
                seen[key] = seen.get(key, 0) + 1
                size += st.st_size if seen[key] >= st.st_nlink else 0
        out.append(Item(p, size, used))
    return out


# --------------------------------------------------------------------------------------------------------- the scratch
def _started(pid: int) -> float | None:
    """When the process with this number started (Linux; None elsewhere)."""
    try:
        ticks = int(Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rpartition(")")[2].split()[19])
        boot = next(
            int(x.split()[1]) for x in Path("/proc/stat").read_text(encoding="utf-8").splitlines() if x.startswith("btime")
        )
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration, AttributeError):
        return None


def _left_over(item: Item, now: float) -> bool:
    m = _OWNER.search(item.path.name)
    if m is None:  # a folder an older version made, or nothing of ours
        known = item.path.is_dir() if _NAMELESS.match(item.path.name) else item.path.name == _NAMELESS_FILE
        return known and now - item.used > NAMELESS_S
    pid = int(next(g for g in m.groups() if g))
    if not _pid_alive(pid):
        return True
    began = _started(pid)  # the number may belong to a newer program by now (in a container it often does)
    return began is not None and item.used < began - 2.0


def leftovers(outdir: Path) -> list[Item]:
    """The files in ``work/scratch`` whose process is gone, and half-written ones of such a process in ``work/ranges``."""
    now = time.time()
    found = []
    if (d := _plain(outdir, SCRATCH)) is not None:
        found += [i for i in _items(_entries(d)) if _left_over(i, now)]
    if (d := _plain(outdir, RANGES)) is not None:
        half = [p for sub in _entries(d) if not sub.is_symlink() and sub.is_dir() for p in _entries(sub) if p.name[0] == "."]
        found += [i for i in _items(half) if _left_over(i, now)]
    return found


# ---------------------------------------------------------------------------------------------------------- the ranges
@contextlib.contextmanager
def _keeping() -> Generator[None, None, None]:
    """The list is the runner's own, never something the step that happens to run reads or writes."""
    from .pipeline import as_runner  # noqa: PLC0415

    with _lock, as_runner():
        yield


def _read_used(d: Path) -> dict[str, dict[str, list[str]]]:
    try:
        doc = json.loads((d / USED).read_text(encoding="utf-8"))
        return {
            str(s): {k: [str(x) for x in v.get(k) or []] for k in ("now", "before")}
            for s, v in doc["steps"].items()
            if isinstance(v, dict)
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _write_used(d: Path, steps: dict[str, dict[str, list[str]]]) -> None:
    with contextlib.suppress(OSError):  # the list only saves work: without it nothing is known to be in use
        with atomic_write(d / USED) as tmp:
            tmp.write_text(json.dumps({"schema": "rushes.ranges_used/1", "steps": steps}), encoding="utf-8")


def step_begins(outdir: Path, step: str) -> None:
    """``step`` runs again: until it is done, what it used so far stays in use as well."""
    d = Path(outdir) / "work" / RANGES
    with _keeping():
        steps = _read_used(d) if d.is_dir() else {}
        if step in steps:
            old = steps[step]
            steps[step] = {"now": [], "before": sorted({*old["before"], *old["now"]})}
            _write_used(d, steps)


def _switched_off(outdir: Path, skipped: Iterable[str]) -> None:
    """Steps the settings leave out never run, so they never say that they use nothing."""
    d = Path(outdir) / "work" / RANGES
    with _lock:
        steps = _read_used(d) if d.is_dir() else {}
        if gone := {s: {"now": [], "before": []} for s in skipped if s in RANGE_STEPS and steps.get(s) != NOTHING}:
            _write_used(d, steps | gone)


def step_done(outdir: Path, step: str) -> None:
    """``step`` finished: what it used in this run is what the current settings use. A step that asked for nothing is
    listed too: one that is missing from the list ran in an older version (`_unlisted_since`)."""
    d = Path(outdir) / "work" / RANGES
    with _keeping():
        steps = _read_used(d)
        mine = steps.get(step)
        if (mine is None and step in RANGE_STEPS) or (mine and mine["before"]):
            steps[step] = {"now": mine["now"] if mine else [], "before": []}
            with contextlib.suppress(OSError):
                d.mkdir(parents=True, exist_ok=True)
            _write_used(d, steps)


def range_used(outdir: Path, step: str | None, name: str) -> None:
    """``step`` was handed ``work/ranges/<name>``."""
    d = Path(outdir) / "work" / RANGES
    with _keeping():
        steps = _read_used(d)
        mine = steps.setdefault(step or "", {"now": [], "before": []})
        if name not in mine["now"]:
            mine["now"].append(name)
            _write_used(d, steps)


def _unlisted_since(outdir: Path, listed: Iterable[str]) -> float:
    """Older versions kept no list. Every range a step is handed is linked anew, so what such a step uses is as young as
    its last finished run: ranges from that moment on stay. The time from which they do (all of them when it cannot be
    told, none when every step is listed or has never run)."""
    try:
        done = json.loads((Path(outdir) / "state.json").read_text(encoding="utf-8"))["stages"]
        rows = [done[s] for s in RANGE_STEPS if s in done and s not in listed and done[s].get("status") != "skipped"]
        if rows and os.name == "nt":  # a link changes no time there
            return -math.inf
        if any(r["status"] != "done" for r in rows):
            return -math.inf
        return min((datetime.fromisoformat(r["at"]).timestamp() - float(r["secs"]) - 5 for r in rows), default=math.inf)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return -math.inf


def old_ranges(outdir: Path, max_gb: float) -> list[Item]:
    """The ranges the current settings do not use, oldest first, as many as must go for the folder to be within
    ``max_gb``. What is in use counts towards the limit and never goes."""
    d = _plain(outdir, RANGES)
    if d is None:
        return []
    steps = _read_used(d)
    keep = {n for step in steps.values() for names in step.values() for n in names}
    since = _unlisted_since(outdir, steps)
    found = [p for sub in _entries(d) if not sub.is_symlink() and sub.is_dir() for p in _entries(sub) if _RANGE.match(p.name)]
    total = sum(_size(p) for p in found)
    free = _items(p for p in found if p.relative_to(d).as_posix() not in keep)
    free = sorted((i for i in free if i.used < since), key=lambda i: i.used)
    out = []
    for item in free:
        if max_gb > 0 and total <= max_gb * 1e9:
            break
        total -= _size(item.path)
        out.append(item)
    return out


def _size(p: Path) -> int:
    return sum(st.st_size for _, st in _files(p) if stat.S_ISREG(st.st_mode))


# ------------------------------------------------------------------------------------------------------- what may go
def usage(outdir: Path) -> dict[str, dict[str, int]]:
    """Files and bytes of the two folders, and how much of them the next ``gc`` would clear. Only reads."""
    out = {}
    going = {SCRATCH: leftovers(outdir), RANGES: old_ranges(outdir, 0)}
    for name, items in going.items():
        d = _plain(outdir, name)
        there = [] if d is None else _entries(d)
        if name == RANGES:
            there = [p for sub in there if sub.is_dir() and not sub.is_symlink() for p in _entries(sub)]
        out[name] = {"entries": len(there), "bytes": sum(map(_size, there)), "unused": len(items)}
        out[name]["frees"] = sum(i.bytes for i in items)
    return out


def _gb(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e8 else f"{n / 1e6:.1f} MB"


def _say(items: list[Item], outdir: Path, what: str) -> None:
    names = [i.path.relative_to(Path(outdir) / "work").as_posix() for i in items]
    log(f"cleaning up {len(items)} {what} ({_gb(sum(i.bytes for i in items))} come free): {', '.join(names)}")


def _remove(items: list[Item]) -> int:
    freed = 0
    for i in items:
        try:
            if stat.S_ISDIR(os.lstat(i.path).st_mode):
                shutil.rmtree(i.path)
            else:
                i.path.unlink()
            freed += i.bytes
        except OSError as e:  # still open somewhere (Windows): it goes the next time
            log(f"{i.path.name} could not be removed yet ({type(e).__name__})")
    return freed


def clear(outdir: Path, max_gb: float) -> dict[str, int]:
    """Remove the leftovers and the old ranges beyond ``max_gb`` of a run folder whose lock the caller holds."""
    left, old = leftovers(outdir), old_ranges(outdir, max_gb)
    if left:
        _say(left, outdir, "working file(s) of runs that were stopped")
    if old:
        _say(old, outdir, "matte or depth range(s) of older settings")
    return {"removed": len(left) + len(old), "freed_bytes": _remove(left) + _remove(old)}


def before_run(ctx: Ctx) -> None:
    """At the start of a run (which holds the folder's lock). Never a reason to stop it."""
    try:
        limit = ctx.p("cache.take_ranges_max_gb")
        _switched_off(ctx.outdir, ctx.p("stages.skip") or [])
        clear(ctx.outdir, DEFAULT_RANGES_GB if limit is None else float(limit))
    except Exception as e:  # noqa: BLE001 - tidying up never fails a run
        log(f"WARNING: older working files were not cleaned up ({type(e).__name__}: {e})")


def run_folders(take: Path, out: Path | None = None) -> list[tuple[Path, Path]]:
    """``(folder, project)`` for every place a take's runs work in: each project below ``_rushes/`` (or ``out``) and the
    draft inside it. A run holds the lock of the project."""
    from .projects import list_projects  # noqa: PLC0415

    tops = [Path(out)] if out else [Path(r["outdir"]) for r in list_projects(take, sizes=False)]
    return [
        (d, top)
        for top in tops
        if (top / "state.json").is_file()
        for d in (top, _plain(top, "draft"))
        if d is not None and (d / "work").is_dir()
    ]


def gc(folders: list[tuple[Path, Path]], max_gb: float = 0.0, *, dry_run: bool = False) -> list[dict[str, Any]]:
    """`clear` for each of a take's run folders; one that a run holds is left alone (``locked``)."""
    rows = []
    for d, project in folders:
        row: dict[str, Any] = {"outdir": str(d)}
        try:
            with RunLock(project):
                if dry_run:
                    items = [*leftovers(d), *old_ranges(d, max_gb)]
                    row |= {"removed": 0, "freed_bytes": 0, "would_remove": [str(i.path) for i in items]}
                    row["would_free_bytes"] = sum(i.bytes for i in items)
                else:
                    row |= clear(d, max_gb)
        except RushesError as e:
            if e.kind != "locked":
                raise
            row |= {"removed": 0, "freed_bytes": 0, "locked": True}
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------------------------------- room for the run
# Bytes per pixel of what a run writes without loss (FFV1 of camera pictures; a matte is mostly one flat area). The
# render's own share is measured by every run (``out/master.json`` ``parts_bytes``) and used from then on.
LOSSLESS_BPP, MATTE_BPP, MASTER_BPP = 0.3, 0.03, 0.02
SOUND_COPIES, SOUND_BPS = 5, 48000 * 4 * 2  # voice, mix and the like, 32-bit stereo


def reckon(ctx: Ctx, todo: Iterable[str], *, edit_s: float, pixels_s: float) -> dict[str, float]:
    """The bytes the steps ``todo`` will write for ``edit_s`` seconds of finished video from a recording with
    ``pixels_s`` pixels a second."""
    from .pipeline import mezzanine_writer  # noqa: PLC0415

    todo, off = set(todo), set(ctx.p("stages.skip") or [])
    fps = min(60.0, max(1.0, _number(ctx, "edl.json", "out_fps") or _number(ctx, "ingest.json", "fps") or 30.0))
    out_px = float(ctx.p("render.width", 1920)) * float(ctx.p("render.height", 1080)) * fps * edit_s
    src_px = pixels_s * edit_s
    lossless = _measured(ctx) or LOSSLESS_BPP
    need = {}
    if "audio" in todo - off:
        need["sound"] = SOUND_COPIES * SOUND_BPS * edit_s
    if "matte" in todo - off and ctx.p("matte.enabled", False):
        need["matte"] = 2 * MATTE_BPP * src_px
    writers = [s for s in ("skin", "bokeh") if s in todo - off and ctx.p(f"{s}.enabled", False)]
    if mezzanine_writer(ctx) and writers:
        need["pieces"] = len(writers) * lossless * src_px
    if "render" in todo - off:
        need["render"] = lossless * out_px
        need["video"] = MASTER_BPP * out_px
    return need


def _number(ctx: Ctx, name: str, key: str) -> float | None:
    try:
        return float(json.loads(ctx.w(name).read_text(encoding="utf-8"))[key])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _measured(ctx: Ctx) -> float | None:
    """Bytes per pixel of the window parts the last render of this project wrote."""
    try:
        doc = json.loads(ctx.o("master.json").read_text(encoding="utf-8"))
        return float(doc["parts_bytes"]) / (doc["frames"] * doc["width"] * doc["height"]) or None
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return None


def lack_of_space(ctx: Ctx, todo: list[str]) -> str | None:
    """What to tell the user when the steps ``todo`` are likely to need more space than the disk of the run folder has
    free; None when they fit, or when it cannot be told."""
    try:
        from .runplan import footage  # noqa: PLC0415

        if not {"audio", "matte", "skin", "bokeh", "render"} & set(todo):
            return None
        film = footage(ctx)  # before the cut its length is that of all recordings together: a second camera is no longer film
        edit_s = min(film.edit_s, _number(ctx, "ingest.json", "duration") or film.edit_s)
        need = sum(reckon(ctx, todo, edit_s=edit_s, pixels_s=film.pixels_s).values())
        free = shutil.disk_usage(ctx.outdir).free
        parts = _plain(ctx.outdir, "render")
        free += _size(parts) if parts is not None else 0  # a stopped render's parts: the next one starts by removing them
        if need <= free:
            return None
        return (
            f"This run is likely to need about {_gb(need)} of working space, and {_gb(free)} are free on its disk. "
            "It may stop before the video is done."
        )
    except Exception as e:  # noqa: BLE001 - a help, never a reason to stop
        log(f"the space this run needs could not be reckoned ({type(e).__name__}: {e})")
        return None
