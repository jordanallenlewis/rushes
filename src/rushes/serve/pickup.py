"""Changes made while a run works (#1050): kept, picked up by that run, or answered with the reason why not.

A run holds the take's ``edits.json`` from its start to its end, so a change cannot be written into it half way. It
waits here instead, for as short as it can: until everything the run is doing would have to be done again because of the
change. Then the run stops, the changes are written, and it goes on with the same command. Every step the change does
not touch is found finished (`rushes.cache`), so the video is never made twice, and a long step that has nothing to do
with the change is never thrown away.

Invariants:
- A run stops for a change only while all it is doing is touched by it. Test: tests/test_serve_pickup.py::test_a_long_step_the_change_does_not_touch_is_finished_first
- A waiting change is applied even when the run fails or is cancelled; a cancelled run stays cancelled. Test: tests/test_serve_pickup.py::test_a_cancelled_run_stays_cancelled_and_the_change_is_kept
- A run that was stopped goes on, also when the video is held at that moment. Test: tests/test_serve_pickup.py::test_a_stopped_run_goes_on_when_the_video_is_free_again
- What could not be applied says why. Test: tests/test_serve_pickup.py::test_a_change_that_cannot_be_applied_says_why
- A change is written as the one who made it, so a paired device of somebody else gets no more here than in a request
  (`rushes.hosted`). Test: tests/test_serve_pickup.py::test_a_waiting_change_is_still_the_one_of_who_made_it
- What is made again for somebody else uses no AI service of this device's owner. Test: tests/test_serve_pickup.py::test_a_run_that_goes_on_keeps_whose_it_is
"""

from __future__ import annotations

import contextvars
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from .. import hosted
from ..contract import RushesError
from ..util import log
from .runs import LIVE, Run, Runs

LOOK_S = 0.2
HELD_S = 120  # how long a run that goes on waits for whoever holds the video
KEEP = 20  # settled changes a page can still ask for, per video
FINISHING = frozenset({"render", "qa", "package", "thumbnails", "shorts"})  # what any change to the edit makes again


def touched(graph: dict[str, set[str]], first: str | None) -> set[str]:
    """``first`` and every step that uses what it makes (``pipeline.stage_graph``); what any change makes again when it
    is not known where this one starts."""
    out = {first} if first else set(FINISHING)
    while more := {n for n, deps in graph.items() if n not in out and deps & out}:
        out |= more
    return out


def go_on(argv: list[str]) -> list[str]:
    """The command of a run that goes on after a change: the same one, over all steps and from what is finished."""
    out, skip = [], 0
    for k, a in enumerate(argv):
        if skip:
            skip -= 1
        elif a in ("--force", "--retry-model"):
            continue
        elif a == "--from":
            skip = 1
        elif a == "--only":
            skip = next((n for n, v in enumerate(argv[k + 1 :]) if v.startswith("--")), len(argv) - k - 1)
        else:
            out.append(a)
    return out


class PickUp:
    def __init__(self, runs: Runs) -> None:
        self.runs = runs
        self._all: dict[str, list[dict]] = {}  # take -> its changes, oldest first
        self._working: set[str] = set()
        self._lock = threading.Lock()

    def view(self, take: str, profile: str) -> list[dict]:
        with self._lock:
            rows = [c for c in self._all.get(take, []) if c["profile"] == profile]
        return [{k: c.get(k) for k in ("id", "kind", "say", "state", "why", "result", "at")} for c in rows]

    def add(self, run: Run, kind: str, say: str, touches: set[str], apply: Callable[[], dict]) -> dict:
        """Take a change for ``run``. ``apply`` writes it and returns its answer (``next``: the edit changed). It is written
        later, in another thread, as the one who asks now (``context``)."""
        item: dict[str, Any] = {
            "id": uuid.uuid4().hex[:10], "take": run.take, "profile": run.profile, "kind": kind, "say": say, "at": time.time(),
            "state": "waiting", "why": None, "result": None, "touches": set(touches), "apply": apply,
            "by": hosted.FOR.get(), "hosted": not hosted.off(), "context": contextvars.copy_context(), "taken": False,
        }  # fmt: skip
        with self._lock:
            rows = self._all.setdefault(run.take, [])
            settled = [c for c in rows if c["state"] != "waiting"]
            for c in settled[:-KEEP]:
                rows.remove(c)
            rows.append(item)
            start = run.take not in self._working
            self._working.add(run.take)
        if start:
            threading.Thread(target=self._work, args=(run.take, run), name=f"rushes-pickup-{run.take}", daemon=True).start()
        return {k: item[k] for k in ("id", "kind", "say", "state")}

    def _waiting(self, take: str) -> list[dict]:
        with self._lock:
            return [c for c in self._all.get(take, []) if c["state"] == "waiting"]

    def count(self) -> int:
        """How many changes wait, or are being put into a run that goes on in a moment."""
        with self._lock:
            waiting = [c["take"] for rows in self._all.values() for c in rows if c["state"] == "waiting"]
            return max(len(waiting), len(self._working))

    def guests(self) -> bool:
        """Whether a change of a paired device waits."""
        with self._lock:
            return any(c["by"] and c["state"] == "waiting" for rows in self._all.values() for c in rows)

    def refuse(self, which: Callable[[dict], bool], why: str) -> None:
        """Take back the waiting changes of paired devices that ``which`` picks; one that is being written now is through."""
        with self._lock:
            for c in (c for rows in self._all.values() for c in rows):
                if c["by"] and c["state"] == "waiting" and not c["taken"] and which(c):
                    c.update(state="refused", why=why)

    def _stops_now(self, run: Run, rows: list[dict]) -> bool:
        going = set(run.going)
        if not rows or not going or run.state != "running" or "--force" in run.argv or "--only" in run.argv:
            return False  # what somebody asked to be made again is made again
        return going <= set.union(*(c["touches"] for c in rows))

    def _work(self, take: str, run: Run) -> None:
        try:
            self._follow(take, run)
        except Exception as e:  # noqa: BLE001 - what waits is told so, and nobody waits for this thread
            log(f"serve: the changes of {take} were not picked up ({type(e).__name__}: {e})")
            with self._lock:
                self._working.discard(take)
                for c in self._all.get(take, []):
                    if c["state"] == "waiting":
                        c.update(state="refused", why="It could not be applied. It is still in your list.")

    def _follow(self, take: str, run: Run) -> None:
        while True:
            stopped = False
            while run.state in LIVE and not run.done.is_set():
                rows = self._waiting(take)
                if rows and self._stops_now(run, rows):
                    try:
                        self.runs.cancel(run)
                        stopped = True
                    except RushesError:
                        pass  # it ended by itself
                    break
                run.done.wait(LOOK_S)
            run.done.wait()
            by_hand = run.cancelled and not stopped
            try:
                with self.runs.hold(take):
                    changed = [c for c in self._waiting(take) if self._apply(c)]
            except RushesError:  # a new run was started in between: it is the one that picks them up
                newer = self.runs.live_for_take(take)
                if newer is None:
                    time.sleep(LOOK_S)
                else:
                    run = newer
                continue
            if stopped or (changed and not by_hand):
                run = self._go_on(run, stopped, changed)
            with self._lock:
                if not any(c["state"] == "waiting" for c in self._all.get(take, [])):
                    self._working.discard(take)
                    return

    def _go_on(self, run: Run, stopped: bool, changed: list[dict]) -> Run:
        """The run again, or the one somebody else started meanwhile. The page asks what a change would make again
        while it is typed, which holds the video for a moment: that is waited for. A run that was stopped stays whose it
        was; one that had ended is made for whoever changed something."""
        by = run.by if stopped or any(c["by"] is None for c in changed) else changed[-1]["by"]
        ai = run.hosted and all(c["hosted"] for c in changed)

        def start() -> Run:
            hosted.FOR.set(by)
            with hosted.kept_local(not ai):
                return self.runs.start(run.take, run.profile, run.outdir, go_on(run.argv), "--tier" not in run.argv)

        end = time.monotonic() + HELD_S
        while True:
            try:
                return contextvars.Context().run(start)
            except RushesError as e:
                if newer := self.runs.live_for_take(run.take):
                    return newer
                if e.kind != "locked" or time.monotonic() > end:
                    log(f"serve: {run.take} did not go on after a change: {e.message}")
                    return run
            except OSError as e:  # no space left, too many open files: the change is in the edit, a run can be started again
                log(f"serve: {run.take} did not go on after a change: {e}")
                return run
            time.sleep(LOOK_S)

    def _apply(self, c: dict) -> bool:
        with self._lock:
            if c["state"] != "waiting":  # taken back meanwhile
                return False
            c["taken"] = True
        try:
            result = c["context"].run(c["apply"])
        except RushesError as e:
            c.update(state="refused", why=e.message)
            return False
        except Exception as e:  # noqa: BLE001 - one change that breaks never holds up the others or the run
            log(f"serve: a change was not applied ({type(e).__name__}: {e})")
            c.update(state="refused", why="It could not be applied. It is still in your list.")
            return False
        c["result"] = result
        why = reasons(result)
        c.update(state="applied" if result.get("next") else "refused" if why else "applied", why=why)
        return bool(result.get("next"))


def reasons(result: dict) -> str | None:
    """Why a change, or a part of it, is not in the edit."""
    out = [f"{c['id'].split(':', 1)[0]}: it is no longer the same since you changed it" for c in result.get("conflicts") or []]
    out += [str(u.get("reason")) for u in (result.get("for_agent") or {}).get("unmapped") or [] if u.get("reason")]
    return "; ".join(dict.fromkeys(out)) or None


def peek(ctx: Any, base: Any, graph: dict[str, set[str]], doc: dict | None = None) -> tuple[dict, set[str]]:
    """What the saved decisions would do, read while a run works, and the steps they touch."""
    from .. import feedback  # noqa: PLC0415

    got = feedback.apply_to_run(ctx, base, dry_run=True, peek=True, direction=doc)
    return got, touched(graph, got["rerun_from"])


def graph_of(profile: Any) -> dict[str, set[str]]:
    from ..pipeline import stage_graph  # noqa: PLC0415

    return stage_graph(profile)
