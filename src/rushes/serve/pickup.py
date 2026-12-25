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
- A change asked for in words is told to the page as soon as it is read, before the run has it. Test: tests/test_serve_pickup.py::test_a_message_is_on_the_picture_before_the_run_has_it
- A change is applied as it was when it was sent: a message about the same thing that waits before it neither replaces it nor is lost to it. Test: tests/test_serve_pickup.py::test_a_message_and_a_change_by_hand_to_one_caption_are_both_in_the_edit
- What is saved after Apply was pressed waits for the next one. Test: tests/test_serve_pickup.py::test_what_is_saved_after_apply_waits_for_the_next_apply
- What could not be applied says why. Test: tests/test_serve_pickup.py::test_a_change_that_cannot_be_applied_says_why
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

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
        return [{k: c.get(k) for k in ("id", "kind", "say", "state", "why", "result", "at", "changes")} for c in rows]

    def add(
        self,
        run: Run,
        kind: str,
        say: str,
        touches: set[str],
        apply: Callable[[], dict],
        changes: list[dict] | None = None,
        file: dict | None = None,
    ) -> dict:
        """Take a change for ``run``. ``apply`` writes it and returns its answer (``next``: the edit changed). ``changes``:
        what a message was read as (``directions.parse``), for the page to show at once. ``file``: the feedback file it was
        sent with."""
        item: dict[str, Any] = {
            "id": uuid.uuid4().hex[:10], "take": run.take, "profile": run.profile, "kind": kind, "say": say, "at": time.time(),
            "state": "waiting", "why": None, "result": None, "touches": set(touches), "apply": apply, "changes": changes or [], "file": file,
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
        return {k: item[k] for k in ("id", "kind", "say", "state", "changes")}

    def last_sent(self, take: str, profile: str) -> dict | None:
        """The newest Apply that still waits."""
        with self._lock:
            rows = [c for c in self._all.get(take, []) if c["state"] == "waiting" and c["profile"] == profile and c["file"]]
        return rows[-1] if rows else None

    def learn(self, take: str, item: str, changes: list[dict], touches: set[str]) -> None:
        """A message that took longer to read: what it changes, and the steps that makes again."""
        with self._lock:
            for c in self._all.get(take, []):
                if c["id"] == item and c["state"] == "waiting":
                    c.update(changes=changes, touches=set(touches))

    def _waiting(self, take: str) -> list[dict]:
        with self._lock:
            return [c for c in self._all.get(take, []) if c["state"] == "waiting"]

    def _stops_now(self, run: Run, rows: list[dict]) -> bool:
        going = set(run.going)
        if not going or run.state != "running" or "--force" in run.argv or "--only" in run.argv:
            return False  # what somebody asked to be made again is made again
        return going <= set.union(*(c["touches"] for c in rows))

    def _work(self, take: str, run: Run) -> None:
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
                    changed = [self._apply(c) for c in self._waiting(take)]
            except RushesError:  # a new run was started in between: it is the one that picks them up
                newer = self.runs.live_for_take(take)
                if newer is None:
                    time.sleep(LOOK_S)
                else:
                    run = newer
                continue
            if stopped or (any(changed) and not by_hand):
                run = self._go_on(run)
            with self._lock:
                if not any(c["state"] == "waiting" for c in self._all.get(take, [])):
                    self._working.discard(take)
                    return

    def _go_on(self, run: Run) -> Run:
        """The run again, or the one somebody else started meanwhile. The page asks what a change would make again
        while it is typed, which holds the video for a moment: that is waited for."""
        end = time.monotonic() + HELD_S
        while True:
            try:
                return self.runs.start(run.take, run.profile, run.outdir, go_on(run.argv), "--tier" not in run.argv)
            except RushesError as e:
                if newer := self.runs.live_for_take(run.take):
                    return newer
                if e.kind != "locked" or time.monotonic() > end:
                    log(f"serve: {run.take} did not go on after a change: {e.message}")
                    return run
            time.sleep(LOOK_S)

    def _apply(self, c: dict) -> bool:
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


def peek(
    ctx: Any, base: Any, graph: dict[str, set[str]], doc: dict | None = None, sent: tuple | None = None
) -> tuple[dict, set[str]]:
    """What the saved decisions would do (``sent``: as they were sent; ``doc``: these instead), read while a run works, and
    the steps they touch."""
    from .. import feedback  # noqa: PLC0415

    got = feedback.apply_to_run(ctx, base, dry_run=True, peek=True, direction=doc, sent=sent)
    return got, touched(graph, got["rerun_from"])


def graph_of(profile: Any) -> dict[str, set[str]]:
    from ..pipeline import stage_graph  # noqa: PLC0415

    return stage_graph(profile)
