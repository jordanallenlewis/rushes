"""Changes made while a run works (#1050): kept, picked up by that run, or answered with the reason why not.

A run holds the take's ``edits.json`` from its start to its end, so a change cannot be written into it half way. It
waits here instead, for as short as it can: until everything the run is doing would have to be done again because of the
change. Then the run stops, the changes are written, and it goes on with the same command. Every step the change does
not touch is found finished (`rushes.cache`), so the video is never made twice, and a long step that has nothing to do
with the change is never thrown away.

Invariants:
- Preview and pickup use the same choices even after another save. Test: tests/test_serve_pickup.py::test_apply_keeps_the_submitted_choices_when_another_save_arrives
- A paused edit keeps its changes queued. Test: tests/test_serve_pickup.py::test_pickup_rechecks_after_waiting_for_pause
- A run stops for a change only while all it is doing is touched by it. Test: tests/test_serve_pickup.py::test_a_long_step_the_change_does_not_touch_is_finished_first
- Shutdown leaves saved feedback in the project. Test: tests/test_serve_pickup.py::test_shutdown_leaves_feedback_for_reopening_when_supervisor_stalls
- A failed restart frees the worker. Test: tests/test_serve_pickup.py::test_restart_failure_releases_the_worker
- A change whose worker could not start never runs. Test: tests/test_serve_pickup.py::test_failed_thread_start_releases_the_worker
- No change starts after the shutdown deadline. Test: tests/test_serve_pickup.py::test_pickup_does_not_write_after_the_deadline
- During the session a waiting change is applied even when the run fails or is cancelled; a cancelled run stays cancelled. Test: tests/test_serve_pickup.py::test_a_cancelled_run_stays_cancelled_and_the_change_is_kept
- A run that was stopped goes on, also when the video is held at that moment. Test: tests/test_serve_pickup.py::test_a_stopped_run_goes_on_when_the_video_is_free_again
- What could not be applied says why. Test: tests/test_serve_pickup.py::test_a_change_that_cannot_be_applied_says_why
"""

from __future__ import annotations

import contextvars
import threading
import time
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .. import paused
from ..contract import RushesError
from ..util import log
from .runs import Run, Runs

if TYPE_CHECKING:
    from .. import feedback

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

    def count_going(self) -> int:
        with self._lock:
            return len(self._working)

    def view(self, take: str, profile: str) -> list[dict]:
        with self._lock:
            rows = [c for c in self._all.get(take, []) if c["profile"] == profile]
        return [{k: c.get(k) for k in ("id", "kind", "say", "state", "why", "result", "at")} for c in rows]

    def add(self, run: Run, kind: str, say: str, touches: set[str], apply: Callable[[], dict]) -> dict:
        """Take a change for ``run``. ``apply`` writes it and returns its answer (``next``: the edit changed)."""
        context = contextvars.copy_context()  # the person who asked stays its author when a worker applies it
        item: dict[str, Any] = {
            "id": uuid.uuid4().hex[:10], "take": run.take, "profile": run.profile, "kind": kind, "say": say, "at": time.time(),
            "state": "waiting", "why": None, "result": None, "touches": set(touches), "apply": lambda: context.run(apply),
        }  # fmt: skip
        with self._lock:
            rows = self._all.setdefault(run.take, [])
            settled = [c for c in rows if c["state"] != "waiting"]
            for c in settled[:-KEEP]:
                rows.remove(c)
            if run.take not in self._working:
                threading.Thread(target=self._work, args=(run.take, run), name=f"rushes-pickup-{run.take}", daemon=True).start()
                self._working.add(run.take)
            rows.append(item)
        return {k: item[k] for k in ("id", "kind", "say", "state")}

    def _waiting(self, take: str) -> list[dict]:
        with self._lock:
            return [c for c in self._all.get(take, []) if c["state"] == "waiting"]

    def _stops_now(self, run: Run, rows: list[dict]) -> bool:
        going = set(run.going)
        if not going or run.state != "running" or "--force" in run.argv or "--only" in run.argv:
            return False  # what somebody asked to be made again is made again
        return going <= set.union(*(c["touches"] for c in rows))

    def _work(self, take: str, run: Run) -> None:
        try:
            self._drain(take, run)
        except BaseException:
            with self._lock:
                self._working.discard(take)
            raise

    def _drain(self, take: str, run: Run) -> None:
        stopped = False
        while True:
            if self.runs.deadline is not None and time.monotonic() >= self.runs.deadline:
                with self._lock:
                    self._working.discard(take)
                return
            if not run.done.is_set():
                rows = self._waiting(take)
                paused.check(run)
                with run.lock:
                    if self.runs.deadline is None and rows and self._stops_now(run, rows):
                        try:
                            self.runs.cancel(run)
                            stopped = True
                        except RushesError:
                            pass  # it ended by itself
                run.done.wait(LOOK_S)
                continue
            by_hand = run.cancelled and not stopped
            try:
                with self.runs.hold(take):
                    changed = [self._apply(c) for c in self._waiting(take)]
            except RushesError:  # a new run was started in between: it is the one that picks them up
                newer = self.runs.live_for_take(take)
                if newer is None:
                    time.sleep(LOOK_S)
                else:
                    run, stopped = newer, False
                continue
            if stopped or (any(changed) and not by_hand):
                run = self._go_on(run)
            stopped = False
            with self._lock:
                if not any(c["state"] == "waiting" for c in self._all.get(take, [])):
                    self._working.discard(take)
                    return

    def _go_on(self, run: Run) -> Run:
        """The run again, or the one somebody else started meanwhile. The page asks what a change would make again
        while it is typed, which holds the video for a moment: that is waited for."""
        end = time.monotonic() + HELD_S
        while self.runs.deadline is None:
            try:
                return self.runs.start(run.take, run.profile, run.outdir, go_on(run.argv), "--tier" not in run.argv)
            except OSError:
                log("serve: could not restart the edit after a change")
                return run
            except RushesError as e:
                if newer := self.runs.live_for_take(run.take):
                    return newer
                if e.kind != "locked" or time.monotonic() > end:
                    log(f"serve: {run.take} did not go on after a change: {e.message}")
                    return run
            time.sleep(LOOK_S)
        return run

    def _apply(self, c: dict) -> bool:
        if self.runs.deadline is not None and time.monotonic() >= self.runs.deadline:
            return False
        try:
            result = c["apply"]()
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


def peek(ctx: Any, base: Any, graph: dict[str, set[str]], submitted: feedback.Submission) -> tuple[dict, set[str]]:
    """What the submitted decisions would do while a run works, and the steps they touch."""
    from .. import feedback  # noqa: PLC0415

    got = feedback.apply_to_run(ctx, base, dry_run=True, peek=True, submitted=submitted)
    return got, touched(graph, got["rerun_from"])


def graph_of(profile: Any) -> dict[str, set[str]]:
    from ..pipeline import stage_graph  # noqa: PLC0415

    return stage_graph(profile)
