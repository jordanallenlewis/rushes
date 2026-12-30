"""The plan of a whole run, made before any heavy work: which computers there are, what every step should take on them,
what runs beside what, and how long it takes until the video is done.

It reads what the runner already decided (`rushes.pipeline.preflight_plan`: the engine and the device of every heavy
step) and what earlier runs measured (`rushes.engines.lanes`), plays the stage graph through once and writes the result
as ``plan`` of ``work/schedule.json``. The plan orders the steps that are ready at the same time (`Executor.rank`): the
one with the longest chain of work behind it first, when that saves something. It is played again when a computer comes
or goes, or a step is far off its estimate. At the end the real times stand beside the planned ones, and the next run
starts from them.

It never picks an engine, a model or a device, so it changes no cache key and no picture; the user's device choices hold
because it only reads them. It names no computer, graphics card or system: every number is a budget, a measurement or
asked from the computer itself.

Invariants:
- A run is planned from any number of computers, and none that is silent holds it up. Test: tests/test_runplan.py::test_silent_computers_cost_one_short_timeout
- Steps are only reordered for a real gain. Test: tests/test_runplan.py::test_the_longest_chain_goes_first_only_when_it_saves_enough
- What a step really took is the next run's estimate. Test: tests/test_runplan.py::test_the_next_run_plans_with_what_this_one_measured
- Planning never fails a run. Test: tests/test_runplan.py::test_a_broken_plan_does_not_stop_the_run
"""

from __future__ import annotations

import copy
import importlib
import json
import math
import os
import platform
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from .engines import lanes
from .engines.budgets import BUDGETS
from .util import log

HERE = lanes.HERE
ANSWER_S = 4.0  # all computers are asked at once; one that has not answered by then is planned as absent
PROBE_BYTES = 4_000_000  # sent once to a computer whose connection was never timed
PROBE_S = 3.0
WATCH_S = 5.0  # how often a running plan looks at the steps, and every `ASK_EVERY` times at the computers
ASK_EVERY = 12
FAR_OFF = 1.5  # a step this many times off its estimate ...
FAR_OFF_S = 20.0  # ... and this many seconds plans the rest again
GAIN, GAIN_S = 1.05, 10.0  # another order must save this much of the run

# Budgets of DESIGN 13 in seconds per second of video at 1080p30: (processor, small or unknown GPU, NVIDIA GPU).
# "source": counted on the recording, "edit": on the finished video, "once": seconds, whatever the length.
STEPS: dict[str, tuple[str, tuple[float, float, float]]] = {
    "ingest": ("source", (0.02, 0.02, 0.02)),
    "analyze": ("source", (0.10, 0.08, 0.05)),
    "transcribe": ("source", (0.25, 0.08, 0.03)),
    "retakes": ("once", (2, 2, 2)),
    "plan": ("once", (2, 2, 2)),
    "cut": ("once", (2, 2, 2)),
    "scan": ("edit", (0.15, 0.10, 0.05)),
    "audio": ("edit", (0.10, 0.10, 0.10)),
    "matte": ("edit", (15.0, 4.0, 1.5)),
    "skin": ("edit", (1.5, 1.5, 1.0)),
    "bokeh": ("edit", (1.5, 1.2, 0.8)),
    "render": ("edit", (1.0, 0.3, 0.2)),
    "qa": ("edit", (0.3, 0.3, 0.3)),
    "thumbnails": ("once", (60, 40, 20)),
    "shorts": ("edit", (0.5, 0.2, 0.15)),
}
OTHER_S = 1.0  # a step without a budget
PIXELS = frozenset({"analyze", "skin", "bokeh", "render", "qa", "shorts"})  # twice the pixels, twice the work
FULL_HD = 1920 * 1080 * 30


@dataclass(frozen=True)
class Footage:
    """What the run is about. ``edit_s`` is the length of the finished video once the cut is made, else the source's."""

    source_s: float = 0.0
    edit_s: float = 0.0
    pixels_s: float = FULL_HD  # width x height x frames per second
    size: int = 0  # bytes of the recordings

    def units(self, step: str) -> float:
        """How much work ``step`` has, in the unit of its budget and of its learned speed."""
        kind = STEPS.get(step, ("once", ()))[0]
        if kind == "once":
            return 1.0
        return max(1.0, self.source_s if kind == "source" else self.edit_s) * (self.pixels_s / FULL_HD if step in PIXELS else 1.0)


@dataclass(frozen=True)
class Step:
    """One stage as planned: seconds, where they come from (``measured``, ``budget``, ``guess``, ``done``) and the
    computers that work on it at the same time."""

    name: str
    seconds: float
    basis: str
    lane: str = "cpu"
    computers: tuple[str, ...] = (HERE,)
    mem_gb: float = 0.0
    what: str = ""  # step, engine and model: what the learned speed belongs to


# ------------------------------------------------------------------------------------------- what there is
def footage(ctx: Any) -> Footage:
    from .media import VIDEO_EXT, fps_of, probe, video_stream  # noqa: PLC0415

    total, pixels, size = 0.0, 0.0, 0
    take = Path(ctx.take)
    for f in sorted(take.iterdir()) if take.is_dir() else ():
        if f.suffix.lower() not in VIDEO_EXT or not f.is_file():
            continue
        try:
            doc = probe(f)
            v = video_stream(doc)
            total += float((doc.get("format") or {}).get("duration") or 0)
            size += f.stat().st_size
            if v is not None:
                pixels = max(pixels, float(v.get("width") or 0) * float(v.get("height") or 0) * fps_of(v))
        except (Exception, SystemExit):  # noqa: BLE001, S112 - ingest names a file it cannot read
            continue
    return Footage(total, _edit_s(ctx) or total, pixels or FULL_HD, size)


def _edit_s(ctx: Any) -> float:
    """The length of the finished video; 0 before the cut."""
    try:
        return float(json.loads(ctx.w("edl.json").read_text(encoding="utf-8"))["runtime"])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def here(ctx: Any) -> dict[str, Any]:
    """This computer now: cores, load, memory in all and free, and its graphics cards."""
    from . import hardware  # noqa: PLC0415

    gpus = []
    for name, found in (ctx.caps.get("gpus") or {}).items():
        backend = {"nvidia": "cuda", "amd": "rocm", "apple": "mps"}.get(name)
        total = hardware.gpu_vram_gb(backend) if backend else None
        free = hardware.gpu_memory_mib(backend) if backend else None
        row = {"kind": name, "name": str((found or {}).get("name") or name) if isinstance(found, dict) else name}
        gpus.append(
            row | {"memory_gb": round(total, 1) if total else None, "free_gb": round(free[0] / 1024, 1) if free else None}
        )
    try:
        load = round(os.getloadavg()[0], 1)
    except (OSError, AttributeError):  # Windows
        load = None
    return {
        "id": HERE,
        "name": "This device",
        "state": "ok",
        "system": platform.system(),
        "cores": os.cpu_count() or 1,
        "threads": ctx.compute_threads(),
        "load": load,
        "memory_gb": round(hardware.total_ram_gb(), 1),
        "free_gb": round(hardware.mem_headroom_bytes() / 1024**3, 1),
        "gpus": gpus,
    }


def paired(*, timed: bool = True, answer_s: float | None = None, models: bool = False) -> list[dict[str, Any]]:
    """Every computer this one may use, all asked at once. One that is silent after `ANSWER_S` is ``unavailable``. With
    ``timed`` a connection nobody measured gets one small upload, bounded by `PROBE_S`."""
    remote = importlib.import_module("rushes.engines.remote")
    try:
        clients = [remote.shared_client(c) for c in remote.configs_from_env()]
    except (OSError, ValueError):
        return []
    rows = [
        {"id": remote.computer_id(c), "name": remote.computer_name(c) if c._health else _name(c), "state": "unavailable"}
        for c in clients
    ]

    def ask(client: Any, row: dict[str, Any]) -> None:
        try:
            health = client.model_health() if models else client.live_health()
        except Exception as e:  # noqa: BLE001 - asleep, busy, another version: each is an answer
            found = {"state": "busy" if isinstance(e, remote.WorkerBusy) else "unavailable", "why": remote.printable(str(e), 200)}
        else:
            found = _offer(health)
            if remote.still_looking(health):
                found["why"] = remote.NOT_KNOWN
            found["name"] = str(health.get("computer") or health.get("machine") or row["name"])
            cid = row["id"]
            if timed and lanes.known(cid, "upload") is None:
                time_upload(client, cid)
            rate = lanes.known(cid, "upload")
            found |= {"upload_mb_s": round((rate or lanes.UPLOAD_BYTES_S) / 1e6, 1), "upload_measured": rate is not None}
        if not row.get("late"):
            row.update(found)

    threads = [
        threading.Thread(target=ask, args=a, daemon=True, name="rushes-inventory") for a in zip(clients, rows, strict=True)
    ]
    for t in threads:
        t.start()
    end = time.monotonic() + (answer_s if answer_s is not None else ANSWER_S + (PROBE_S if timed else 0))
    for t, row in zip(threads, rows, strict=True):
        t.join(max(0.0, end - time.monotonic()))
        if t.is_alive():
            row["late"] = True
    return [{k: v for k, v in r.items() if k != "late"} for r in rows]


def _name(client: Any) -> str:
    remote = importlib.import_module("rushes.engines.remote")
    from . import workers  # noqa: PLC0415

    return str((workers.find(remote.computer_id(client)) or {}).get("name") or remote.display_url(client.cfg.url))


def _offer(health: Mapping[str, Any]) -> dict[str, Any]:
    engines = {
        eid: {"backends": list(info.get("backends") or ()), "models": info.get("models")}
        for eid, info in (health.get("engines") or {}).items()
        if isinstance(info, dict)
    }
    meters = health.get("meters") or {}
    out: dict[str, Any] = {"state": "busy" if health.get("busy") else "ok", "engines": engines}
    if health.get("local_models"):
        from . import model_devices  # noqa: PLC0415

        out["local_models"] = model_devices.offer(health)
    if isinstance(health.get("device_memory_gb"), dict):
        out["gpu_memory_gb"] = health["device_memory_gb"]
    if isinstance(cpu := meters.get("cpu"), dict) and cpu.get("total_mib"):
        out |= {
            "memory_gb": round(cpu["total_mib"] / 1024, 1),
            "free_gb": round((cpu["total_mib"] - cpu.get("used_mib", 0)) / 1024, 1),
        }
    return out


def time_upload(client: Any, computer: str) -> None:
    """Send `PROBE_BYTES` random bytes once and keep the rate. One that takes longer than `PROBE_S` counts as that slow."""
    remote = importlib.import_module("rushes.engines.remote")
    with tempfile.TemporaryDirectory(prefix="rushes-link-") as d:
        f = Path(d) / "probe"
        f.write_bytes(os.urandom(PROBE_BYTES))
        t0 = time.monotonic()
        try:
            client.put_blob(remote.sha256_file(f), f, silence_s=PROBE_S)
        except Exception:  # noqa: BLE001 - a probe never fails a run
            if time.monotonic() - t0 < PROBE_S:
                return
        lanes.learn(computer, "upload", PROBE_BYTES / max(1e-3, time.monotonic() - t0))


# ------------------------------------------------------------------------------------------- how long a step takes
def _kind(backend: str) -> int:
    b = backend.rsplit(":", 1)[-1]
    return 0 if b in ("", "cpu") else 2 if b in ("cuda", "nvenc") else 1


def _budget(step: str, engine: str, backend: str) -> tuple[float, str]:
    kind = _kind(backend)
    if found := BUDGETS.get(engine):
        return found[("cpu", "igpu", "dgpu")[kind]], "budget"
    if step in STEPS:
        return float(STEPS[step][1][kind]), "budget"
    return OTHER_S, "guess"


def estimate(step: str, film: Footage, devices: Mapping[str, str], engine: str = "", model: str = "") -> Step:
    """How long ``step`` takes on ``devices`` together (computer -> backend): what a run with the same ones measured,
    else their speeds added up, each measured where there is a measurement and a budget where not."""
    what = ":".join(["step", step, *(x for x in (engine, model) if x and x != "none")])
    units, who = film.units(step), tuple(devices)
    if (known := lanes.known("+".join(sorted(devices)), what)) is not None:
        return Step(step, known * units, "measured", computers=who, what=what)
    speed: dict[str, float] = {}
    basis = "measured"
    piece = f"{engine}:{model}" if model and model != "none" else engine
    for computer, backend in devices.items():
        found = lanes.known(computer, what)
        if found is None:
            found, how = _budget(step, engine, backend)
            basis = how if basis != "guess" else basis
        speed[computer] = found
    # the pieces of two computers were timed, the whole step of one: the other's follows from it
    timed = {c: s for c in devices if (s := lanes.known(c, piece)) is not None}
    sure = [c for c in timed if lanes.known(c, what) is not None]
    for c in timed:
        if sure and c not in sure:
            speed[c] = speed[sure[0]] * timed[c] / timed[sure[0]]
    seconds = units / sum(1 / max(1e-6, s) for s in speed.values())
    return Step(step, seconds, basis, computers=who, what=what)


def sending(film: Footage, computers: Iterable[str]) -> float:
    """Seconds to send the recordings to the best connected of the other computers that work on a step."""
    away = [c for c in computers if c != HERE]
    return min((film.size / (lanes.known(c, "upload") or lanes.UPLOAD_BYTES_S) for c in away), default=0.0)


# ------------------------------------------------------------------------------------------- the whole run
@dataclass(frozen=True)
class Timetable:
    order: tuple[str, ...]
    start: Mapping[str, float]
    end: Mapping[str, float]

    @property
    def total(self) -> float:
        return max(self.end.values(), default=0.0)


def chain_after(steps: Mapping[str, Step], deps: Mapping[str, Iterable[str]]) -> dict[str, float]:
    """For every step, the seconds of the longest chain that starts with it."""
    later: dict[str, list[str]] = {n: [m for m in steps if n in set(deps.get(m, ()))] for n in steps}
    out: dict[str, float] = {}

    def walk(n: str) -> float:
        if n not in out:
            out[n] = steps[n].seconds + max((walk(m) for m in later[n]), default=0.0)
        return out[n]

    for n in steps:
        walk(n)
    return out


def play(
    steps: Mapping[str, Step],
    deps: Mapping[str, Iterable[str]],
    order: Iterable[str],
    *,
    slots: Callable[[str], int] = lambda lane: 1,
    budget_gb: float = float("inf"),
    serial: bool = False,
    begun: Mapping[str, float] | None = None,
) -> Timetable:
    """Play the graph with the rules of `rushes.sched.Executor` (a lane's places, the shared memory). ``begun``: steps
    already running, with the seconds they have left. How steps slow each other down on one processor is not modelled."""
    names = [n for n in order if n in steps]
    need = {n: set(deps.get(n, ())) & set(names) for n in names}
    if serial:
        need = {n: set(names[:i]) for i, n in enumerate(names)}
    now, start, end = 0.0, {}, {}
    running = {n: s for n, s in (begun or {}).items() if n in steps}
    start.update(dict.fromkeys(running, 0.0))
    while len(end) < len(names):
        for n in names:
            if n in start or not need[n] <= set(end):
                continue
            busy = [steps[r] for r in running if steps[r].seconds > 0]
            fits = sum(b.lane == steps[n].lane for b in busy) < max(1, slots(steps[n].lane))
            room = not busy or sum(b.mem_gb for b in busy) + steps[n].mem_gb <= budget_gb
            if steps[n].seconds <= 0 or (fits and room):
                start[n], running[n] = now, now + steps[n].seconds
        n = min(running, key=lambda r: running[r])
        now = max(now, running.pop(n))
        end[n] = now
    return Timetable(tuple(names), start, end)


def best_order(steps: Mapping[str, Step], deps: Mapping[str, Iterable[str]], names: list[str], **rules: Any) -> Timetable:
    """The timetable of the order the run has, or of the longest chain first when that saves enough (`GAIN`)."""
    plain = play(steps, deps, names, **rules)
    after = chain_after(steps, deps)
    chains = play(steps, deps, sorted(names, key=lambda n: -after[n]), **rules)
    return chains if plain.total > chains.total * GAIN and plain.total - chains.total >= GAIN_S else plain


def longest(steps: Mapping[str, Step], deps: Mapping[str, Iterable[str]], table: Timetable) -> list[str]:
    """The steps that decide when the run ends: from the last one back, each time the one it had to wait for."""
    if not table.end:
        return []
    n = max(table.end, key=lambda m: table.end[m])
    out = [n]
    while table.start[n] > 0:
        before = [m for m in table.end if m not in out and abs(table.end[m] - table.start[n]) < 1e-6 and steps[m].seconds > 0]
        if not before:
            break
        n = max(before, key=lambda m: (m in set(deps.get(n, ())), steps[m].seconds))
        out.append(n)
    return out[::-1]


class RunPlan:
    """The plan of one run, kept up to date while it goes. ``doc`` is what ``work/schedule.json`` holds as ``plan``."""

    def __init__(
        self,
        steps: Mapping[str, Step],
        deps: Mapping[str, Iterable[str]],
        film: Footage,
        computers: list[dict[str, Any]],
        *,
        left_out: Mapping[str, list[dict[str, Any]]] | None = None,
        write: Callable[[dict], None] = lambda doc: None,
        ask: Callable[[], list[dict[str, Any]]] | None = None,
        again: Callable[[], tuple[dict[str, Step], Footage]] | None = None,
        clock: Callable[[], float] = time.time,
        **rules: Any,
    ):
        self.steps, self.deps, self.film, self.computers = dict(steps), deps, film, computers
        self.names, self.rules = list(steps), rules
        self.write, self.ask, self.again, self.clock = write, ask, again, clock
        self.lock, self.stop = threading.RLock(), threading.Event()
        self.began: dict[str, float] = {}
        self.ended: dict[str, float] = {}
        self.told: dict[str, float] = {}  # a running step -> the seconds it was last planned with
        self.t0 = self.at = clock()  # ``at``: when ``table`` was made
        self.first = best_order(self.steps, deps, self.names, **rules)
        self.table = self.first
        self.planned = {n: s.seconds for n, s in self.steps.items()}
        self.doc: dict[str, Any] = {
            "at": round(self.t0, 3),
            "footage": {"source_s": round(film.source_s, 1), "edit_s": round(film.edit_s, 1), "bytes": film.size},
            "devices": computers,
            "expected_s": round(self.first.total, 1),
            "replans": [],
        }
        self.left_out = dict(left_out or {})
        self._fill()

    def rank(self) -> list[str]:
        """The order in which steps that are ready at the same time may start."""
        return list(self.table.order)

    def _fill(self, finished: bool = False) -> None:
        shift = self.at - self.t0
        rows = {}
        for n, s in self.steps.items():
            begin = self.began.get(n)
            start = begin - self.t0 if begin is not None else self.table.start.get(n, 0.0) + shift
            finish = self.ended[n] - self.t0 if n in self.ended else self.table.end.get(n, 0.0) + shift
            rows[n] = {
                "devices": list(s.computers),
                "lane": s.lane,
                "expected_s": round(self.planned[n], 1),
                "basis": s.basis,
                "start_s": round(start, 1),
                "end_s": round(finish, 1),
                "waits_for": sorted(set(self.deps.get(n, ())) & set(self.steps)),
            }
            if n in self.ended and n in self.began:
                rows[n]["actual_s"] = round(self.ended[n] - self.began[n], 1)
            if self.left_out.get(n):
                rows[n]["left_out"] = self.left_out[n]
        together = [
            [a, b]
            for i, a in enumerate(rows)
            for b in list(rows)[i + 1 :]
            if min(rows[a]["end_s"], rows[b]["end_s"]) - max(rows[a]["start_s"], rows[b]["start_s"]) >= 1.0
        ]
        self.doc |= {
            "steps": rows,
            "longest_chain": self._chain([] if finished else longest(self.steps, self.deps, self.table)),
            "together": together,
            "end_s": round(max((r["end_s"] for r in rows.values()), default=0.0), 1),
        }

    def _chain(self, planned: list[str]) -> list[str]:
        """The steps that decide when the run ends: what is still ``planned``, and before it what really happened. A
        forecast is no part of a finished run: which of its steps last would depend on when it was last planned again."""
        if not self.ended:
            return planned
        ahead = [n for n in planned if n not in self.ended]
        past: list[str] = []
        n = self._before(ahead[0], past) if ahead else self._latest(self.ended)
        while n is not None:
            past.append(n)
            n = self._before(n, past)
        return past[::-1] + ahead

    def _latest(self, names: Iterable[str]) -> str | None:
        return max(names, key=lambda m: (self.ended[m], self.names.index(m)), default=None)

    def _before(self, n: str, seen: list[str]) -> str | None:
        """What ``n`` waited for: the step that ended last before it began. That is one it needs, or else (a second or
        more after all of those) one that held its place or the memory. What ``n`` still waits for comes before all that:
        a step it needs that has work left and is later than planned."""
        if n not in self.began:
            still = (set(self.deps.get(n, ())) & set(self.table.end)) - set(self.ended) - set(seen)
            if late := [m for m in still if self.steps[m].seconds > 0]:
                return max(late, key=lambda m: (self.table.end[m], self.names.index(m)))
        at = self.began.get(n, math.inf)
        last = self._latest(m for m, t in self.ended.items() if t <= at and m != n and m not in seen)
        if last is None:
            return None
        # not every step it needs has ended: one that is switched off or cached may still be open, and takes no time
        needed = self._latest(m for m in self.deps.get(n, ()) if m in self.ended and m not in seen and self.ended[m] <= at)
        return needed if needed is not None and self.ended[last] - self.ended[needed] < 1.0 else last

    # ---- while the run goes
    def on_state(self, name: str, state: str) -> None:
        """A step started or ended (`Schedule.update` hears it first)."""
        with self.lock:
            if name not in self.steps:
                return
            now = self.clock()
            if state == "running":
                self.began.setdefault(name, now)
            elif state in ("done", "failed", "cancelled") and name in self.began:
                self.ended[name] = now
                took, meant = now - self.began[name], self.steps[name].seconds
                if name == "cut":
                    self.replan("the cut is made: the length of the video is known")
                elif (
                    state == "done"
                    and abs(took - meant) >= FAR_OFF_S
                    and max(took, meant) >= FAR_OFF * max(1e-6, min(took, meant))
                ):
                    self.replan(f"{name} took {took:.0f} s instead of {meant:.0f} s")
                else:
                    self._fill()
                    self.write(self.doc)

    def replan(self, why: str) -> None:
        """Plan what is not finished again. Finished steps stay as they are, running ones are left alone."""
        with self.lock:
            now = self.clock()
            if self.again is not None:
                steps, self.film = self.again()
                for n, s in steps.items():
                    if n in self.steps and n not in self.began:
                        self.steps[n] = s
                        self.planned[n] = s.seconds
                self.doc["footage"]["edit_s"] = round(self.film.edit_s, 1)
            left = {n: s for n, s in self.steps.items() if n not in self.ended}
            begun = {}
            for n in left:
                if n in self.began:
                    took, meant = now - self.began[n], left[n].seconds
                    begun[n] = meant - took if took < meant else took / 2  # late: half as long again
                    left[n] = replace(left[n], seconds=took + begun[n])
            names = [n for n in self.table.order if n in left]
            self.table, self.at = best_order(left, self.deps, names, begun=begun, **self.rules), now
            self.doc["replans"].append({"at_s": round(now - self.t0, 1), "why": why, "left_s": round(self.table.total, 1)})
            self.doc["replans"] = self.doc["replans"][-50:]
            self._fill()
            self.write(self.doc)

    def look(self) -> None:
        """A running step that is far over its estimate plans the rest again, once per doubling."""
        with self.lock:
            now = self.clock()
            for n, t in self.began.items():
                meant = self.told.get(n, self.steps[n].seconds)
                took = now - t
                if n not in self.ended and took > FAR_OFF * meant and took - meant > FAR_OFF_S:
                    self.told[n] = took
                    self.replan(f"{n} takes longer than planned ({took:.0f} s so far, {meant:.0f} s expected)")

    def look_around(self) -> list[str]:
        """Ask the computers again. The ids that came back; the plan follows who is there."""
        if self.ask is None:
            return []
        rows = self.ask()
        with self.lock:
            before = {c["id"]: c for c in self.computers}
            there = {i for i, c in before.items() if c["state"] != "unavailable"}
            now = {c["id"] for c in rows if c["state"] != "unavailable"} | {HERE}
            names = {c["id"]: c["name"] for c in [*self.computers, *rows]}
            self.computers = [c for c in self.computers if c["id"] == HERE] + rows
            self.doc["devices"] = self.computers
            came, went = sorted(now - there), sorted(there - now)
            if came or went:
                said = [f"{names[i]} joined" for i in came] + [f"{names[i]} left" for i in went]
                self.replan(", ".join(said))
            return came

    def watch(self, joined: Callable[[list[str]], None] = lambda ids: None) -> None:
        """Follow the run in a thread until `finish`."""

        def go() -> None:
            n = 0
            while not self.stop.wait(WATCH_S):
                n += 1
                try:
                    self.look()
                    if n % ASK_EVERY == 0 and (came := self.look_around()):
                        joined(came)
                except Exception as e:  # noqa: BLE001 - the plan is a help, never a reason to stop
                    log(f"schedule: {type(e).__name__}: {e}")
                    return

        threading.Thread(target=go, daemon=True, name="rushes-plan").start()

    def finish(self, really_ran: Iterable[str], *, ok: bool) -> None:
        """Set the real times beside the planned ones and keep them for the next run: only of steps that did all their
        work now (``really_ran``), not of one whose pieces came from the cache."""
        self.stop.set()
        with self.lock:
            now = self.clock()
            for n in really_ran:
                took = self.ended.get(n, 0.0) - self.began.get(n, 0.0)
                if n in self.ended and self.steps[n].what and took >= 1.0:  # less says nothing about the computer
                    per = took / self.film.units(n)
                    who = "+".join(sorted(self.steps[n].computers))
                    before = lanes.known(who, self.steps[n].what)
                    lanes.learn(who, self.steps[n].what, per if before is None else 0.5 * before + 0.5 * per)
            self._fill(finished=ok)
            self.doc |= {"actual_s": round(now - self.t0, 1), "finished": ok}
            self.write(self.doc)


# ------------------------------------------------------------------------------------------- the plan of this run
def _helpers(ctx: Any, name: str, family: str, row: Mapping[str, Any]) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """The computers that work on a planned step (id -> backend), and those left out with `remote.left_out`'s reason."""
    remote = importlib.import_module("rushes.engines.remote")
    backend, clients = str(row.get("backend") or "cpu"), [remote.shared_client(c) for c in remote.configs_from_env()]
    away = backend if backend.startswith(remote.PREFIX) else str(row.get("remote_backend") or "")
    devices = {} if backend.startswith(remote.PREFIX) else {HERE: backend}
    bound = ctx.for_stage(name).engines.select(family, probe=True)
    engine, members = bound.engine, list(getattr(bound.engine, "members", ())) if away else []
    devices |= {remote.computer_id(c): away for c in members}
    out = {remote.computer_id(c): why for c, why in getattr(engine, "outside", ())}
    for c in clients:
        cid = remote.computer_id(c)
        if cid in devices or cid in out:
            continue
        inner = getattr(engine, "inner", engine)
        if remote.remote_backends(inner, c):
            out[cid] = {"code": "not_faster", "why": str(row.get("why") or "another device was chosen for this step"), "fix": ""}
        else:
            out[cid] = remote.left_out(inner, c)
    return devices, [{"id": cid, **why} for cid, why in out.items()]


def steps_of(
    ctx: Any, stages: Mapping[str, Any], names: Iterable[str], done: set[str], plans: Mapping[str, dict], film: Footage
) -> tuple[dict[str, Step], dict[str, list[dict[str, Any]]]]:
    """Every stage of the run as a `Step`, and who is left out of it and why."""
    from .pipeline import placement, stage_enabled  # noqa: PLC0415

    skip, steps, left = ctx.p("stages.skip") or [], {}, {}
    for n in names:
        if n in done or n in skip or not stage_enabled(ctx, stages[n]):
            steps[n] = Step(n, 0.0, "done" if n in done else "off")
            continue
        row = plans.get(n) or {}
        pl = placement(ctx, stages[n])
        lane, devices = pl.lane, {HERE: pl.lane.partition(":")[2] if pl.lane.startswith("gpu:") else "cpu"}
        if row.get("family") and n != "render":
            devices, left[n] = _helpers(ctx, n, row["family"], row)
        elif lane.startswith("remote:"):
            devices = {_id_of(lane): str(row.get("backend") or lane)}
        step = estimate(n, film, devices, str(row.get("engine") or ""), str(row.get("model") or ""))
        seconds = max(step.seconds, sending(film, devices)) if HERE not in devices else step.seconds
        steps[n] = replace(step, seconds=seconds, lane=lane, mem_gb=pl.mem_gb)
    return steps, left


def _id_of(lane: str) -> str:
    remote = importlib.import_module("rushes.engines.remote")
    found = (remote.shared_client(c) for c in remote.configs_from_env())
    return next((remote.computer_id(c) for c in found if lane == f"remote:{remote.machine_label(c)}"), "env")


def may_ask(ctx: Any) -> bool:
    """Whether this run may use other devices at all (as `rushes.pipeline._cold_start_remote`): else none is asked."""
    remote = ctx.p("hardware.remote", "auto") or "auto"
    return remote == "on" or (remote != "off" and ctx.p("hardware.accel", "auto") != "cpu")


class Inventory:
    """`here` and `paired`, asked in a thread while the runner prepares, so planning costs a run next to nothing."""

    def __init__(self, ctx: Any):
        self.rows: list[dict[str, Any]] = []
        away = may_ask(ctx)
        ctx.caps  # noqa: B018 - detected once, before the thread and the engines both ask for it

        def go() -> None:
            try:
                self.rows = [here(ctx)]
                self.rows += paired() if away else []
            except Exception as e:  # noqa: BLE001 - planned without it
                log(f"schedule: this device's hardware could not be read ({type(e).__name__}: {e})")

        self.thread = threading.Thread(target=go, daemon=True, name="rushes-inventory")
        self.thread.start()

    def get(self) -> list[dict[str, Any]]:
        self.thread.join(ANSWER_S + PROBE_S + 5)
        return list(self.rows)


def begin(
    ctx: Any,
    stages: Mapping[str, Any],
    names: list[str],
    deps: Mapping[str, Iterable[str]],
    done: set[str],
    plans: Mapping[str, dict],
    inventory: Inventory,
    write: Callable[[dict], None],
    **rules: Any,
) -> RunPlan | None:
    """The plan of this run, written and said; None (with a line in the log) when it could not be made."""
    try:
        film = footage(ctx)
        steps, left = steps_of(ctx, stages, names, done, plans, film)

        def again() -> tuple[dict[str, Step], Footage]:
            now = replace(film, edit_s=_edit_s(ctx) or film.edit_s)
            return steps_of(ctx, stages, names, done, plans, now)[0], now

        away = may_ask(ctx)
        plan = RunPlan(
            steps,
            deps,
            film,
            inventory.get(),
            left_out=left,
            write=lambda doc: write(copy.deepcopy(doc)),
            ask=(lambda: paired(timed=False)) if away else None,
            again=again,
            **rules,
        )
        plan.write(plan.doc)
    except Exception as e:  # noqa: BLE001 - a plan is a help: the run goes on in the order it always had
        log(f"schedule: this run goes on without one ({type(e).__name__}: {e})")
        return None
    if any(s.seconds >= 1 for s in steps.values()):
        for line in lines(plan.doc):
            log(f"schedule: {line}")
    return plan


def close(ctx: Any, plan: RunPlan, ok: bool) -> None:
    """Real beside planned times, and what every paired device did or why it got nothing. Only a stage that made every
    piece now teaches the next plan."""
    from . import devices, idle  # noqa: PLC0415
    from .pipeline import load_state  # noqa: PLC0415

    try:
        records, saved, fresh, ran = ctx.state.get("stages") or {}, load_state(ctx)["stages"], [], {}
        for n in [n for n in plan.names if n in plan.ended and n in (ctx._shared.get("ran") or ())]:
            ran[n] = rec = saved.get(n, {}) | records.get(n, {})
            took = plan.ended[n] - plan.began.get(n, plan.ended[n])
            cached = (rec.get("range_cache") or {}).get("hits") or took < 0.5 * float(rec.get("secs") or 0)
            if not cached and not rec.get("fallbacks"):
                fresh.append(n)
        if ran:
            plan.doc["mesh"] = idle.computers(ran, devices.paired_names())
            for line in idle.computer_lines(plan.doc["mesh"]):
                log(f"schedule: {line}")
        plan.finish(fresh, ok=ok)
        if ok and plan.doc["actual_s"] >= 1:
            log(f"schedule: {lines(plan.doc)[-1]}")
    except Exception as e:  # noqa: BLE001 - finished work never fails over its times
        plan.stop.set()
        log(f"schedule: {type(e).__name__}: {e}")


def welcome(computers: Iterable[str]) -> None:
    """Computers that were silent at the start answer now: the steps that begin from here on may use them."""
    remote = importlib.import_module("rushes.engines.remote")
    for c in (remote.shared_client(x) for x in remote.configs_from_env()):
        if remote.computer_id(c) in computers and not isinstance(c._down, remote.WorkerBusy):
            c._down = None


# ------------------------------------------------------------------------------------------- in words
def clock_text(seconds: float) -> str:
    s = round(seconds)
    return f"{s // 3600} h {s % 3600 // 60:02d} min" if s >= 3600 else f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


def lines(doc: Mapping[str, Any]) -> list[str]:
    """The plan as text: the computers, the steps that take time, and the total."""
    if not doc.get("steps"):
        return []
    names = {c["id"]: c["name"] for c in doc.get("devices") or []}
    others = len(doc.get("devices") or []) - 1
    out = [f"device mesh: this device and {others} more"] if others > 0 else []
    for c in doc.get("devices") or []:
        gpus = [g["name"] for g in c.get("gpus") or []] or [
            f"{b} {gb:g} GB" for b, gb in (c.get("gpu_memory_gb") or {}).items() if isinstance(gb, (int, float))
        ]
        facts = [
            *gpus,
            f"{c['free_gb']:g} of {c['memory_gb']:g} GB memory free" if c.get("free_gb") and c.get("memory_gb") else "",
        ]
        if c.get("upload_mb_s"):
            facts.append(f"{c['upload_mb_s']:g} MB/s to it" + ("" if c.get("upload_measured") else " (assumed)"))
        state = {"ok": "", "busy": "busy now"}.get(c["state"], "does not answer")
        out.append(f"{c['name']}: " + ", ".join(x for x in (state, *facts) if x))
    for n, s in sorted(doc["steps"].items(), key=lambda kv: kv[1]["start_s"]):
        if s["expected_s"] < 1 and s.get("actual_s", 0) < 1:
            continue
        who = " + ".join(names.get(c, c) for c in s["devices"])
        real = f", took {clock_text(s['actual_s'])}" if "actual_s" in s else ""
        out.append(f"{n:<11} at {clock_text(s['start_s']):<12} {clock_text(s['expected_s'])} ({s['basis']}{real}) on {who}")
        out += [f"{'':<11} without {names.get(x['id'], x['id'])}: {x['why']}" for x in s.get("left_out") or []]
    out += [f"planned again after {clock_text(r['at_s'])}: {r['why']}" for r in doc.get("replans") or []]
    if doc.get("mesh"):
        from .idle import computer_lines  # noqa: PLC0415

        out += computer_lines(doc["mesh"])
    out.append(f"longest chain: {' > '.join(doc.get('longest_chain') or [])}")
    total = f"expected {clock_text(doc['expected_s'])}"
    out.append(total + (f", took {clock_text(doc['actual_s'])}" if "actual_s" in doc else ""))
    return out
