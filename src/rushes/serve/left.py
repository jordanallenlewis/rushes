"""How long a run still takes, from its event file and the stage times of the run before it in the same folder.

The rule is ``runEta`` in ``ui/src/lib/runModel.ts``, for the tray icon of the desktop app. The studio's pages say more
(``ui/src/lib/pace.ts``): they also estimate a step that has not said yet how long it takes. ``tests/test_serve_left.py`` checks both on one case. It reads the file and not the run's event
pipe, because a run on Windows has no pipe.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from ..events import TERMINAL, WORK_FILE
from ..util import jload


def _number(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


class TimeLeft:
    """Follows one run's events. Each call reads only what was written since the last one."""

    def __init__(self, outdir: Path, started: float):
        self.outdir = outdir
        self.started = started
        self._at = 0  # how much of the file has been read
        self._reset()

    def _reset(self) -> None:
        self._run: str | None = None
        self._order: list[str] = []
        self._deps: dict[str, list[str]] | None = None
        self._state: dict[str, str] = {}  # stage -> "running" or "done"; a stage without one waits
        self._eta: dict[str, tuple[float, float]] = {}  # stage -> (seconds left, when it said so)
        self._before: dict[str, float] = {}

    def seconds(self, now: float | None = None) -> float | None:
        """Seconds left, or None as long as one unfinished stage has no estimate."""
        try:
            self._read()
            return self._estimate(time.time() if now is None else now)
        except (OSError, TypeError, ValueError, AttributeError, KeyError, RecursionError):
            return None  # no file yet, or one being replaced: no estimate, never a failed listing

    def _read(self) -> None:
        with open(self.outdir / "work" / WORK_FILE, "rb") as f:
            if f.seek(0, 2) < self._at:  # a new run started the file again
                self._at = 0
                self._reset()
            f.seek(self._at)
            text = f.read()
        whole = text[: text.rfind(b"\n") + 1]  # the last line may still be being written
        self._at += len(whole)
        for line in whole.splitlines():
            try:
                self._take(json.loads(line))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue  # one damaged line is skipped, as the studio does

    def _take(self, ev: dict) -> None:
        kind, name = ev.get("type"), ev.get("stage")
        if kind == "run_start":
            self._reset()
            if ev["t"] < self.started - 1:  # the run before this one, still in the file
                return
            self._run = ev["run"]
            self._order = list(ev["stages"])
            self._deps = ev.get("deps") if ev.get("mode") == "dag" else None
            stages = jload(self.outdir / "state.json").get("stages", {}) if (self.outdir / "state.json").is_file() else {}
            self._before = {n: s for n, r in stages.items() if (s := _number(r.get("secs"))) is not None}
        elif self._run is None or ev.get("run") != self._run or name not in self._order:
            return
        elif kind == "start":
            self._state[name] = "running"
        elif kind in TERMINAL:
            self._state[name] = "done"
        elif kind == "progress" and (eta := _number(ev.get("eta_s"))) is not None:
            self._eta[name] = (eta, ev["t"])

    def _stage(self, name: str, now: float) -> float | None:
        if self._state.get(name) == "running":
            eta, said = self._eta.get(name, (None, 0.0))
            return None if eta is None else max(0.0, eta - max(0.0, now - said))
        return self._before.get(name)

    def _estimate(self, now: float) -> float | None:
        if self._run is None:
            return None
        waits = [n for n in self._order if self._state.get(n) != "done"]
        todo = {n: s for n in waits if (s := self._stage(n, now)) is not None}
        if len(todo) < len(set(waits)):
            return None
        if self._deps is None:
            return round(sum(todo.values()), 1)
        deps = self._deps
        ends: dict[str, float] = {}

        def end(name: str) -> float:  # a cycle ends in RecursionError: no estimate
            if name not in todo:
                return 0.0
            if name not in ends:
                ends[name] = max((end(d) for d in deps.get(name) or []), default=0.0) + todo[name]
            return ends[name]

        return round(max((end(n) for n in todo), default=0.0), 1)
