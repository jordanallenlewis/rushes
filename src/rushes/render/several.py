"""Make the windows of a long video several at a time (#1027), in the memory that is free.

Each temporary part reads its own stretch of the recording, so the parts do not wait for each other. How many
run at once follows from three things: the step's share of the processor (a window for each of its threads),
the memory the run may use, and the memory that is free right now, asked again before each start. What a window will
take is reckoned from its open files and picture sizes and corrected by what the running ones really take. One window
always runs, however little there is; a window the system stopped for want of memory is made again on its own.

A window longer than its fair part is split first. Every picture in it is made from its own source picture and its place
in the edit, so a split changes none; where a filter remembers earlier pictures (denoising) the window stays whole.

Invariants:
- The same edit gives the same frames, however many windows run at once. Test: tests/test_render_several.py::test_the_same_edit_gives_the_same_frames
- No window starts into memory that is not there. Test: tests/test_render_several.py::test_no_piece_starts_into_memory_that_is_not_there
- Extra decoder threads fit beside all the planned windows. Test: tests/test_render_several.py::test_extra_decoder_threads_do_not_cost_a_window
- Count each part once with one decoder thread first, splitting oversized parts at cuts. Test: tests/test_render_several.py::test_long_parts_share_the_memory_and_keep_needed_splits
- A light part can start while a heavier one waits for memory. Test: tests/test_render_several.py::test_a_waiting_large_piece_does_not_block_a_smaller_one
- Both sides of a dissolve count towards memory. Test: tests/test_render_several.py::test_a_dissolve_opens_both_recordings_on_each_side_of_a_split
- Finished windows are reported in the order of the edit. Test: tests/test_render_several.py::test_progress_and_the_live_picture_go_forward
- A failed window stops the others and its own error is the one reported. Test: tests/test_render_several.py::test_a_failed_piece_stops_the_others
"""

from __future__ import annotations

import contextvars
import re
import threading
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from functools import lru_cache
from heapq import nlargest
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING

from .. import procs
from ..hardware import EncoderChoice, free_memory_bytes, gpu_memory_mib, rss_mb, total_ram_gb
from ..util import ffmpeg_version, log
from .compose import WindowSources, compose_window, prepare_card, read_span
from .windows import Window, limit_runs

if TYPE_CHECKING:
    from ..pipeline import Ctx

MOST = 8  # windows at once: beyond this the disk is what they wait for
SPLIT_S = 5.0  # minimum length when splitting inside a recording between cuts
KEYFRAMES_EACH = 3  # avoid reading from the same keyframe for too many parts
THREADS = 2  # when memory permits, so reading and writing need not wait for each other
PARTS_EACH = 4  # parts per place, so that the last ones end at about the same time
LOOK_S = 0.5  # how often the free memory is asked again while a window waits for it
KEEP_FREE_MB, KEEP_FREE_SHARE = 512.0, 0.05  # left alone for everything else on the computer

# What one ffmpeg takes, measured on H.264 at 180p to 2160p with 1 to 8 files and 1 to 4 threads: the program, then
# pictures held, per output and per open recording (its decoder's own, and per thread). FFmpeg 7.1, which queues more
# pictures between its parts than 6.1 (9 per open recording there).
PROGRAM_MB, OUT_PICTURES, READ_PICTURES, THREAD_PICTURES = 110.0, 108.0, 18.5, 2.2
# FFmpeg 8.1 and 9.1 hold far fewer; 8.0 is like 7.1. The most they took was 93 % of this.
LEANER = (8, 1)
LEANER_TAKES = 60.0, 35.0, 10.0, 2.0
LAYER_PICTURES = 12.0  # an overlay: its decoder and the blend in full colour
CARD_PICTURES, CARD_MB, CARD_SHARE = 24, 150.0, 0.7  # on the graphics card: per open recording, per program; of what is free

# Filters that make a picture from that picture alone.
ALONE = frozenset("colorbalance colorchannelmixer colorlevels curves eq exposure format lut lut3d lutrgb lutyuv".split())


ReadMb = float | Mapping[str, float]  # MB of one picture of a recording; by path, "" for any other file


def _read_mb(read_mb: ReadMb, path: str) -> float:
    return read_mb.get(path, read_mb.get("", 0.0)) if isinstance(read_mb, Mapping) else read_mb


def picture_mb(width: int, height: int, pix_fmt: str) -> float:
    """One decoded picture in MB (10^6 bytes)."""
    samples = 3.0 if "444" in pix_fmt or "rgb" in pix_fmt else 2.0 if "422" in pix_fmt else 1.5
    return width * height * samples * (2 if re.search(r"p?(9|1[0-6])(le|be)$", pix_fmt) else 1) / 1e6


@lru_cache(maxsize=1)
def _takes() -> tuple[float, float, float, float]:
    """The four figures above for the installed ffmpeg. One that does not say its version counts as an older one."""
    version = re.match(r"\s*ffmpeg version n?(\d+)\.(\d+)", ffmpeg_version())
    leaner = version is not None and (int(version[1]), int(version[2])) >= LEANER
    return LEANER_TAKES if leaner else (PROGRAM_MB, OUT_PICTURES, READ_PICTURES, THREAD_PICTURES)


def _recordings(w: Window, sources: WindowSources) -> list[str]:
    """One entry per decoder, including the other side of a dissolve that straddles a window boundary."""
    files = [r.path for r in sources.runs("base", *read_span(w, sources, "base"))]
    if sources.cam and sources.pip:
        files.extend(r.path for r in sources.runs("cam", w.f0, w.f1))
    return files


def window_mb(w: Window, sources: WindowSources, read_mb: ReadMb, threads: int) -> float:
    """The most memory one window is reckoned to take, in MB. ``read_mb``: one picture of the recordings, by
    file where they differ (a 4K camera beside a small screen recording)."""
    S = sources
    files = _recordings(w, S)
    layers = sum(1 for i in w.overlays if i not in S.redact)
    out = picture_mb(S.width, S.height, S.pix_fmt)
    program, per_output, per_file, per_thread = _takes()
    return (
        program
        + per_output * out
        + (per_file + per_thread * threads) * sum(_read_mb(read_mb, f) for f in files)
        + layers * LAYER_PICTURES * S.width * S.height * 4 / 1e6
    )


def _on_the_card(w: Window, sources: WindowSources, read_mb: ReadMb) -> float:
    files = [path for path in _recordings(w, sources) if path in sources.hwdec]
    return CARD_MB + CARD_PICTURES * sum(_read_mb(read_mb, f) for f in files) if files else 0.0


def splittable(sources: WindowSources) -> bool:
    """Whether every filter of the picture plan looks at one picture at a time."""
    return not sources.post and all(_alone(f) for f in [*sources.pre, *sources.cam_pre])


def _alone(chain: str) -> bool:
    name = re.match(r"\s*([a-z0-9_]+)(?:=|$)", chain)
    # A comma inside a quoted LUT expression is an argument separator. Outside it can start another filter.
    options = re.sub(r"'[^']*'", "", chain)
    return name is not None and name[1] in ALONE and not re.search(r"(?:eval|enable)\s*=|[,\[\];']", options)


def split_long(windows: list[Window], fps: float, most: int, *, least: int = 1, edges: tuple[int, ...] = ()) -> list[Window]:
    """Divide long windows evenly, preferring a nearby cut so two decoders need not read from the same keyframe."""
    out = []
    for w in windows:
        k = min(ceil(w.frames / max(1, most)), w.frames // least)
        if k < 2:
            out.append(w)
            continue
        cuts = [w.f0]
        slack = w.frames // (4 * k)  # move at most a quarter of a part either way
        for i in range(1, k):
            aim = w.f0 + w.frames * i // k
            lo, hi = max(cuts[-1] + least, aim - slack), min(w.f1 - (k - i) * least, aim + slack)
            cuts.append(min((e for e in edges if lo <= e <= hi), key=lambda e: abs(e - aim), default=max(lo, aim)))
        cuts.append(w.f1)
        out += [Window(a / fps, b / fps, a, b, w.overlays) for a, b in zip(cuts, cuts[1:])]
    return out


@dataclass(frozen=True)
class Plan:
    """``jobs`` windows at once, each with ``threads`` threads (None: as many as ffmpeg likes, the only window)."""

    windows: list[Window]
    jobs: int = 1
    threads: int | None = None
    read_mb: ReadMb = 0.0
    direct: bool = False  # plain windows go straight to the delivery encoder
    card_box: tuple[str, str] | None = None


def plan(ctx: Ctx, windows: list[Window], sources: WindowSources, read_mb: ReadMb, gap_s: float = 0.0) -> Plan:
    """How this edit's windows are made: split into parts and side by side as the computer allows. ``gap_s``: seconds from
    one keyframe of the recording to the next. Every part decodes from the keyframe before it, so a recording with
    just one keyframe may only be split at existing cuts to save memory."""
    share = max(1, ctx.compute_threads())
    frames = sum(w.frames for w in windows)
    jobs = min(share, MOST)
    budget = ctx.memory_room_gb() * 1000
    available = min(budget, _Room(ctx).unused())
    parts = windows
    if jobs > 1 and splittable(sources):
        least = max(1, ceil(min(frames, max(SPLIT_S, KEYFRAMES_EACH * gap_s) * sources.fps)))
        target = max(least, ceil(frames / (jobs * PARTS_EACH)))
        edges = [at for at, _ in sources.base if at not in sources.dissolves]
        parts = []
        for w in windows:
            if window_mb(w, sources, read_mb, 1) > available:
                # Each side of a cut already opens its own decoder, even with widely spaced keyframes.
                parts.extend(limit_runs([w], edges, sources.fps, 1))
            else:
                parts.append(w)
        parts = split_long(parts, sources.fps, target, least=least, edges=tuple(edges))
    if not parts:
        return Plan(windows)

    costs = sorted((window_mb(w, sources, read_mb, 1) for w in parts), reverse=True)
    places = min(jobs, len(parts))
    # Keep places for when memory frees up, and use any extra places the actual parts fit into now.
    jobs = max(1, min(places, int(budget // costs[0])))
    while jobs < places and sum(costs[: jobs + 1]) <= available:
        jobs += 1
    # Two heavy parts can take turns while lighter parts run beside them.
    if jobs == 1 and places > 1 and sum(costs[-2:]) <= available:
        jobs = 2
    cuda = any(args[:2] == ["-hwaccel", "cuda"] for args, _ in sources.hwdec.values())
    card = float("inf")
    if cuda and (memory := gpu_memory_mib("cuda")):
        card = CARD_SHARE * memory[0] * 1.048576
        costs = nlargest(jobs, (_on_the_card(w, sources, read_mb) for w in parts))
        while jobs > 1 and sum(costs[:jobs]) > card:
            jobs -= 1
    if jobs == 1 and all(
        window_mb(w, sources, read_mb, 1) <= available and (not cuda or _on_the_card(w, sources, read_mb) <= card)
        for w in windows
    ):
        free = all(window_mb(w, sources, read_mb, share + 1) <= available for w in windows)
        return Plan(windows, 1, None if free else 1, read_mb)
    # Spending spare threads on each decoder also spends memory. Keep the windows running side by side first.
    threads = max(1 if jobs == 1 else THREADS, share // jobs)
    while threads > 1 and sum(nlargest(jobs, (window_mb(w, sources, read_mb, threads) for w in parts))) > available:
        threads -= 1
    return Plan(parts, jobs, threads, read_mb)


@dataclass
class _Job:
    group: procs.Group
    need: float  # MB
    alone: bool = False


@dataclass
class _Room:
    """Whether another window may start. ``ratio``: how far the reckoning was from what the windows really took."""

    ctx: Ctx
    ratio: float = 1.0
    running: list[_Job] = field(default_factory=list)

    def claim(self) -> None:
        """Tell the runner what the running windows take: it starts no other step into the same memory."""
        if self.ctx.claim_gb is not None:
            self.ctx.claim_gb(sum(j.need for j in self.running) * self.ratio / 1000)

    def look(self) -> float:
        """MB the running windows have still to take."""
        now = [rss_mb([p.pid for p in j.group.alive()]) for j in self.running]
        self.ratio = max([self.ratio, *(mb / j.need for j, mb in zip(self.running, now))])
        return sum(max(0.0, j.need * self.ratio - mb) for j, mb in zip(self.running, now))

    def fits(self, need: float) -> bool:
        if not self.running:
            return True
        if any(j.alone for j in self.running):
            return False
        ahead = self.look()
        taken = sum(j.need for j in self.running) * self.ratio
        if taken + need * self.ratio > self.ctx.memory_room_gb() * 1000:
            return False
        return self.unused() - ahead >= need * self.ratio

    def unused(self) -> float:
        """MB nothing on the computer uses, less what is left alone."""
        return free_memory_bytes() / 1e6 - max(KEEP_FREE_MB, KEEP_FREE_SHARE * total_ram_gb() * 1000)

    def threads_alone(self, reckon: Callable[[int], float], most: int) -> int:
        """Threads for a window that starts with none beside it. It runs however little memory there is, so with less than
        it is reckoned to take (``reckon(threads)``) it gets fewer: each holds pictures of its own."""
        return next((k for k in range(most, 1, -1) if reckon(k) * self.ratio <= self.limit()), 1)

    def limit(self) -> float:
        """MB a window may take that has none beside it."""
        return min(self.ctx.memory_room_gb() * 1000, self.unused())


class UnverifiedCard(Exception):
    """At least one card could not be prepared separately."""


def compose_all(
    ctx: Ctx, todo: Plan, sources: WindowSources, ass: Path | None, enc: EncoderChoice, folder: Path, span: tuple[float, float]
) -> list[tuple[Path, int]]:
    """Lossless parts as ``(file, frames)`` in edit order. Direct reads still get a live picture and progress."""
    windows = todo.windows
    preview = [todo.direct and not w.overlays for w in windows]
    unverified = threading.Event()
    total = sum(w.frames for w in windows)
    parts = [(folder / f"window_{i:04d}.mkv", w.frames) for i, w in enumerate(windows)]
    tally = [0] * len(windows)  # frames done per window: written by its own thread, summed by any
    now = [0] * len(windows)  # the same as the running attempt counts: one made again starts at 0, the tally does not

    def said(i: int) -> None:  # window i and all before it are done
        if span[0] == span[1]:  # retrying parts already shown
            return
        w, dst = windows[i], parts[i][0]
        middle = w.frames / 2 / sources.fps
        if todo.card_box:
            dst = dst.with_suffix(".preview.mkv")
        ctx.events.frame(
            dst, t=0 if preview[i] or todo.card_box else middle, piece=i, t_out=w.out0 + middle, captioned=ass is not None
        )  # live, throttled
        with ctx.events.in_order():
            done = sum(tally)
            fraction = span[0] + (span[1] - span[0]) * done / max(1, total)
            ctx.events.progress(fraction=fraction, piece=i, pieces=len(windows), frames=done)

    def make(i: int, threads: int | None) -> None:
        def reached(n: float) -> None:
            now[i] = min(int(n), windows[i].frames)
            tally[i] = max(tally[i], now[i])

        def others() -> int:
            return sum(tally) - now[i]

        report = ctx.events.piece(
            piece=i, pieces=len(windows), before=others, frames=windows[i].frames, total=total, span=span, check=reached
        )
        opts = {} if threads is None else {"threads": threads}
        with report:  # its ffmpeg reports frames while it runs (render.ff)
            w = windows[i]
            dst = parts[i][0]
            if todo.card_box:
                if w.overlays and not prepare_card(w, sources, enc, dst, threads or 1):
                    unverified.set()
                dst = dst.with_suffix(".preview.mkv")
            if preview[i] or todo.card_box:
                if ctx.events.active and span[0] != span[1]:
                    f = w.f0 + w.frames // 2
                    one = Window(f / sources.fps, (f + 1) / sources.fps, f, f + 1, w.overlays)
                    compose_window(one, sources, ass, enc, dst, **opts)
            else:
                compose_window(w, sources, ass, enc, dst, **opts)
        tally[i] = windows[i].frames

    if todo.jobs <= 1:
        for i in range(len(windows)):
            make(i, todo.threads)
            said(i)
    else:
        log(f"render: {len(windows)} pieces, up to {todo.jobs} at a time with {todo.threads} thread(s) each")
        _side_by_side(ctx, todo, sources, make, said)
    if unverified.is_set():
        raise UnverifiedCard
    return [part for part, only_preview in zip(parts, preview) if not only_preview]


def _side_by_side(
    ctx: Ctx, todo: Plan, sources: WindowSources, make: Callable[[int, int | None], None], said: Callable[[int], None]
) -> None:
    windows, places = todo.windows, todo.jobs * (todo.threads or 1)
    run = procs.current()  # the run's own programs: an interrupted run stops ours with them
    room = _Room(ctx)
    waiting = deque(range(len(windows)))
    needs = [window_mb(w, sources, todo.read_mb, todo.threads or 1) for w in windows]
    going: dict[Future, tuple[int, _Job]] = {}
    done: set[int] = set()
    again: set[int] = set()
    told = 0
    jobs = todo.jobs
    stop = threading.Event()

    def work(i: int, job: _Job, threads: int) -> None:
        with ctx.stage_worker(job.group):
            if not stop.is_set():
                make(i, threads)

    with ThreadPoolExecutor(jobs, thread_name_prefix="rushes-render-piece") as pool:
        try:
            while waiting or going:
                while waiting and len(going) < jobs:
                    i = waiting[0]
                    alone = i in again
                    left = len(waiting) + len(going)  # the last ones share the threads that would stand idle
                    threads = places // min(todo.jobs, left)
                    if not going:
                        threads = room.threads_alone(lambda k, i=i: window_mb(windows[i], sources, todo.read_mb, k), threads)
                    need = needs[i] if threads == todo.threads else window_mb(windows[i], sources, todo.read_mb, threads)
                    if going and alone:
                        break
                    if going and not room.fits(need):
                        if threads != todo.threads:
                            break
                        i = min(waiting, key=needs.__getitem__)
                        if needs[i] >= need or not room.fits(needs[i]):
                            break
                        need = needs[i]
                    waiting.remove(i)
                    job = _Job(procs.Group(run), need, alone)
                    room.running.append(job)
                    going[pool.submit(contextvars.copy_context().run, work, i, job, threads)] = (i, job)
                room.claim()
                over, _ = wait(going, timeout=LOOK_S, return_when=FIRST_COMPLETED)
                room.look()
                for f in over:
                    i, job = going.pop(f)
                    room.running.remove(job)
                    error = f.exception()
                    if error is None:
                        done.add(i)
                    elif out_of_memory(error) and i not in again and not (run is not None and run.stopped()):
                        log(f"render: piece {i} was stopped for want of memory; it is made again on its own")
                        again.add(i)
                        waiting.appendleft(i)
                        jobs = max(1, jobs // 2)
                    else:
                        raise error
                while told in done:
                    said(told)
                    told += 1
        except BaseException:
            stop.set()
            for _i, job in going.values():
                job.group.cancel()
            raise
        finally:
            room.running.clear()
            room.claim()  # the encode that follows takes no more than the step's own claim


def out_of_memory(error: BaseException) -> bool:
    """The system killed the program (Linux: signal 9), or ffmpeg says it got no memory."""
    code = getattr(error, "returncode", None)
    return code in (-9, 137) or "Cannot allocate memory" in str(error)
