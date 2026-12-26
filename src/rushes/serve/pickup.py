"""Changes made while a run works (#1050): kept, picked up by that run, or answered with the reason why not.

A run holds the take's ``edits.json`` from its start to its end, so a change cannot be written into it half way. It
waits here instead, for as short as it can: until everything the run is doing would have to be done again because of the
change. Then the run stops, the changes are written, and it goes on with the same command. Every step the change does
not touch is found finished (`rushes.cache`), so the video is never made twice, and a long step that has nothing to do
with the change is never thrown away.

Invariants:
- A run stops for a change only while all it is doing is touched by it. Test: tests/test_serve_pickup.py::test_a_long_step_the_change_does_not_touch_is_finished_first
- A waiting change is applied even when the run fails or is cancelled; a cancelled run stays cancelled. Test: tests/test_serve_pickup.py::test_a_cancelled_run_stays_cancelled_and_the_change_is_kept
- A message has its place from the moment it is sent, also while it is still being read. Test: tests/test_pickup_runs.py::test_a_message_that_was_read_while_the_run_stopped_is_in_the_video
- What was written while no run looked is made by a new one, whichever run it was sent to; only a run a person stopped stays stopped. Test: tests/test_pickup_runs.py::test_a_change_sent_to_a_run_that_has_ended_is_in_the_video
- Nobody else writes the edit while the changes that waited are written. Test: tests/test_pickup_runs.py::test_a_question_of_the_page_never_refuses_a_change
- A run that was stopped goes on, also when the video is held at that moment. Test: tests/test_serve_pickup.py::test_a_stopped_run_goes_on_when_the_video_is_free_again
- A change asked for in words is told to the page as soon as it is read, before the run has it. Test: tests/test_serve_pickup.py::test_a_message_is_on_the_picture_before_the_run_has_it
- At most one Apply of a video waits, the last: it holds all the person's choices, so what was taken back is not made. Test: tests/test_serve_pickup.py::test_a_card_that_is_kept_again_before_the_run_has_it_stays
- Every choice has its turn where it was made: before the messages that were sent while the feedback file held it, after the others. So whatever was asked for last is what the edit has. Test: tests/test_pickup_choices.py::test_the_edit_has_what_the_person_chose_last
- Only what is in the edit is told as done. Test: tests/test_serve_pickup.py::test_a_changed_plan_never_loses_a_change_that_is_told_as_done
- What is saved after Apply was pressed waits for the next one. Test: tests/test_serve_pickup.py::test_what_is_saved_after_apply_waits_for_the_next_apply
- What could not be applied says why. Test: tests/test_serve_pickup.py::test_a_change_that_cannot_be_applied_says_why
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..contract import RushesError
from ..util import log
from .runs import LIVE, Run, Runs

LOOK_S = 0.2
HELD_S = 120  # how long a run that goes on waits for whoever holds the video
BROKEN = "It could not be applied. It is still in your list."
PASS_S = 60  # how long an Apply waits for the changes that are being written just then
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


class Writing(Exception):
    """The changes that waited are being written: what an Apply was read against is not true any more."""


def _told(item: dict) -> dict:
    return {k: item[k] for k in ("id", "kind", "say", "state", "changes")}


class PickUp:
    def __init__(self, runs: Runs) -> None:
        self.runs = runs
        self._all: dict[str, list[dict]] = {}  # take -> its changes, oldest first
        self._working: set[str] = set()
        self._writing: set[str] = set()  # the takes whose changes are being written
        self._passes: dict[str, int] = {}  # take -> how often its changes were written
        self._run: dict[str, Run] = {}  # take -> the run its changes wait for
        self._lock = threading.Condition()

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
        held: set[str] | None = None,
        there: Callable[[], set[str]] | None = None,
    ) -> dict:
        """Take a change for ``run``. ``apply`` writes it and returns its answer (``next`` or ``undone``: the edit changed). ``changes``:
        what a message was read as (``directions.parse``), for the page to show at once. ``held``: what the feedback file asked
        for when it was sent (``feedback.choices``); a choice that leaves the file is taken out of it (``seen``). ``there``
        reads that now, so that no save falls between the two."""
        with self._lock:
            if there is not None and held is not None:
                held |= there()
            return self._add(run, kind, say, touches, changes, held=held, apply=apply)

    def run_of(self, outdir: Path) -> Run | None:
        """The run whose changes are not all written: it is stopping, or goes on in a moment. What is asked for meanwhile
        waits behind them."""
        with self._lock:
            return next((r for t, r in self._run.items() if t in self._working and r.outdir == outdir), None)

    def passes(self, take: str) -> int:
        """How often changes of the take were written: what was read before the last time is not true any more."""
        with self._lock:
            return self._passes.get(take, 0)

    def send(
        self, run: Run, say: str, touches: set[str], apply: Callable[[Any], dict], sent: Any, changes: bool, passes: int = 0
    ) -> dict | None:
        """Take an Apply (``sent``: ``feedback.as_sent``) in place of the one that waits. ``changes``: the edit as it is now
        does not have it all; one that has can still go back on a message that waits. None when there is nothing to do.
        ``Writing`` when changes were written since ``sent`` was read (``passes``: the count before it), or are just now."""
        from .. import feedback  # noqa: PLC0415

        with self._lock:
            if run.take in self._writing or self._passes.get(run.take, 0) != passes:
                raise Writing
            rows = self._all.setdefault(run.take, [])
            for c in [c for c in rows if c["state"] == "waiting" and c["sent"] and c["profile"] == run.profile]:
                if c["sent"].at > sent.at:  # pressed after this one, and read faster
                    return _told(c)
                rows.remove(c)
                sent = sent._replace(meant=sent.meant | c["sent"].meant)  # a note means what it meant when it was sent first
            said, turns = [c for c in rows if c["state"] == "waiting" and c["held"] is not None], {}
            rest = feedback.choices(sent.doc)
            self._seen(run.take, rest)
            for c in said:
                turns[c["id"]], rest = frozenset(rest & c["held"]), rest - c["held"]
            after = bool(said and rest)
            if not changes and not after:
                return None
            touches = touches.union(*(c["touches"] for c in said)) if after else touches
            return self._add(run, "review", say, touches, None, apply=apply, sent=sent, turns=turns, rest=frozenset(rest))

    def _add(self, run: Run, kind: str, say: str, touches: set[str], changes: list[dict] | None, **more: Any) -> dict:
        item: dict[str, Any] = {
            "id": uuid.uuid4().hex[:10], "take": run.take, "run": run, "profile": run.profile, "kind": kind, "say": say, "at": time.time(),
            "state": "waiting", "why": None, "result": None, "touches": set(touches), "changes": changes or [],
            "held": None, "sent": None, "turns": {}, **more,
        }  # fmt: skip
        rows = self._all.setdefault(run.take, [])
        settled = [c for c in rows if c["state"] != "waiting"]
        for c in settled[:-KEEP]:
            rows.remove(c)
        rows.append(item)
        if run.take not in self._working:
            self._working.add(run.take)
            self._run[run.take] = run
            threading.Thread(target=self._work, args=(run.take, run), name=f"rushes-pickup-{run.take}", daemon=True).start()
        return _told(item)

    def _seen(self, take: str, now: set[str]) -> None:
        for c in self._all.get(take, []):
            if c["state"] == "waiting" and c["held"] is not None:
                c["held"] &= now

    def seen(self, take: str, now: set[str]) -> None:
        """The feedback file as it is saved (``feedback.choices``): what left it and comes back later is chosen anew."""
        with self._lock:
            self._seen(take, now)

    def written(self, take: str) -> None:
        """Wait until no changes of the take are being written."""
        with self._lock:
            if not self._lock.wait_for(lambda: take not in self._writing, PASS_S):
                raise RushesError("locked", "earlier changes are still being written", fix="press Apply again in a moment")

    def writing(self, take: str) -> bool:
        with self._lock:
            return take in self._writing

    def learn(self, take: str, item: str, changes: list[dict], touches: set[str]) -> dict | None:
        """A message as it was read: what it changes, and the steps that makes again."""
        with self._lock:
            for c in self._all.get(take, []):
                if c["id"] == item:
                    if c["state"] == "waiting":
                        c.update(changes=changes, touches=set(touches))
                    return _told(c)
        return None

    def forget(self, take: str, item: str) -> None:
        """A message that was refused while it was read: it never waited."""
        with self._lock:
            self._all[take] = [c for c in self._all.get(take, []) if c["id"] != item]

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
            while run.state in LIVE and not run.done.is_set():
                rows = self._waiting(take)
                if rows and self._stops_now(run, rows):
                    try:
                        self.runs.cancel(run, goes_on=True)
                    except RushesError:
                        pass  # it ended by itself
                    break
                run.done.wait(LOOK_S)
            run.done.wait()
            end = time.monotonic() + PASS_S
            while self._busy(run, take) and time.monotonic() < end:
                time.sleep(LOOK_S)  # somebody else is in the folder for a moment: nothing is refused for that
            try:
                with self.runs.hold(take):
                    changed = self._write(take)
            except RushesError:  # a new run was started in between: it is the one that picks them up
                newer = self.runs.live_for_take(take)
                if newer is None:
                    time.sleep(LOOK_S)
                else:
                    run = self._run[take] = newer
                continue
            for last in self._to_make(take, changed):
                run = self._run[take] = self._go_on(last)
            with self._lock:
                if not any(c["state"] == "waiting" for c in self._all.get(take, [])):
                    self._working.discard(take)
                    del self._run[take]
                    return

    def _busy(self, run: Run, take: str) -> bool:
        """Whether somebody else has the folder, who is no run of this server (that one picks the changes up itself)."""
        return self.runs.live_for_take(take) is None and self.runs.lock_held(run.profile, take)

    def _to_make(self, take: str, changed: list[Run]) -> list[Run]:
        """The runs that go on now: each one that was stopped for a change, and the last one of every video that ``changed``.
        Others can have come and gone since the change was sent. What a person stopped stays stopped."""
        last = self.runs.last_of(take)
        want = {r.outdir for r in changed}
        return [r for r in last if r.goes_on or r.outdir in want and not r.cancelled]

    def _write(self, take: str) -> list[Run]:
        """Everything that waits, and the runs whose edit it changed. In the order it was asked for: each message, before it what the Apply that waits holds from
        before that message, and the rest of the Apply where it was sent."""
        with self._lock:
            rows = [c for c in self._all.get(take, []) if c["state"] == "waiting"]
            self._writing.add(take)
        try:
            self.runs.alone(take, PASS_S)
            changed = []
            for c in rows:
                for a in rows:
                    if part := a["turns"].get(c["id"]):
                        self._part(a, part, anew=c["id"] != next(iter(a["turns"])))
                had = set(c["held"] or ())
                if self._apply(c):
                    changed.append(c["run"])
                if wrote := (c["held"] or set()) - had:  # that is older than the messages after it
                    with self._lock:
                        for later in self._all[take]:
                            if later["state"] == "waiting" and later["held"] is not None:
                                later["held"] |= wrote
            return changed
        finally:
            with self._lock:
                self._writing.discard(take)
                self._passes[take] = self._passes.get(take, 0) + 1
                self._lock.notify_all()

    def _part(self, c: dict, now: frozenset[str], anew: bool) -> None:
        """One turn of an Apply (``anew``: chosen after a message that is done). What stops it stops only this turn."""
        got = c.setdefault("got", {"before": frozenset(), "done": [], "lost": frozenset(), "why": []})
        try:
            got["done"].append(c["apply"](c["sent"]._replace(now=now, before=got["before"], anew=anew)))
        except RushesError as e:
            got["why"].append(e.message)
            got["lost"] |= now
        except Exception as e:  # noqa: BLE001 - as in ``_apply``
            log(f"serve: a change was not applied ({type(e).__name__}: {e})")
            got["why"].append(BROKEN)
            got["lost"] |= now
        got["before"] |= now

    def _finish(self, c: dict) -> bool:
        from .. import feedback  # noqa: PLC0415

        if c["rest"] or not any(c["turns"].values()):
            self._part(c, c["rest"], anew=bool(c["turns"]))
        got = c["got"]
        failed, doc = feedback.ids_of(c["sent"].doc, got["lost"]), c["sent"].doc
        if got["done"]:  # a later turn can have made all of it
            whole = {feedback.entry_fp(d) for d in doc["decisions"]}
            failed -= {r["id"] for r in got["done"][-1]["applied"] if r["entry"] in whole}
            here = [d for d in doc["decisions"] if d["id"] not in failed]
            if got["lost"] <= feedback.choices({"decisions": here}):
                got["why"] = []
        result = feedback.together(got["done"], failed) if got["done"] else None
        # the page takes off its list what was sent, and nothing that was changed since
        told = {"sent": {k: doc[k] for k in ("decisions", "profile") if doc.get(k)}}
        return self._settle(c, result and result | told, got["why"])

    def _go_on(self, run: Run) -> Run:
        """The run again, or the one somebody else started meanwhile. The page asks what a change would make again
        while it is typed, which holds the video for a moment: that is waited for."""
        end = time.monotonic() + HELD_S
        while not run.cancelled or run.goes_on:  # else somebody stopped it while it waited
            try:
                new = self.runs.start(run.take, run.profile, run.outdir, go_on(run.argv), "--tier" not in run.argv)
                with run.lock:
                    stopped, run.goes_on = run.cancelled and not run.goes_on, False
                if stopped:  # by somebody, in the moment it started
                    self.runs.cancel(new)
                return new
            except RushesError as e:
                if newer := self.runs.live_for(run.outdir):
                    return newer
                if e.kind != "locked" or time.monotonic() > end:
                    log(f"serve: {run.take} did not go on after a change: {e.message}")
                    return run
            except Exception as e:  # noqa: BLE001 - a full disk for one: what is asked for next must not wait for this for ever
                log(f"serve: {run.take} did not go on after a change ({type(e).__name__}: {e})")
                return run
            time.sleep(LOOK_S)
        return run

    def _apply(self, c: dict) -> bool:
        if c["sent"]:
            return self._finish(c)
        try:
            result = c["apply"]()
        except RushesError as e:
            return self._settle(c, None, [e.message])
        except Exception as e:  # noqa: BLE001 - one change that breaks never holds up the others or the run
            log(f"serve: a change was not applied ({type(e).__name__}: {e})")
            return self._settle(c, None, [BROKEN])
        return self._settle(c, result, [])

    def _settle(self, c: dict, result: dict | None, why: list[str]) -> bool:
        c["result"] = result
        said = "; ".join(dict.fromkeys([*why, *([r] if result and (r := reasons(result)) else [])])) or None
        changed = bool(result and (result.get("next") or result.get("undone")))
        c.update(state="refused" if said and not changed else "applied", why=said)
        return changed


def reasons(result: dict) -> str | None:
    """Why a change, or a part of it, is not in the edit."""
    out = [f"{c['id'].split(':', 1)[0]}: it is no longer the same since you changed it" for c in result.get("conflicts") or []]
    out += [str(u.get("reason")) for u in (result.get("for_agent") or {}).get("unmapped") or [] if u.get("reason")]
    out += [str(n["why"]) for n in result.get("notes") or [] if n.get("gone")]
    out += [w.split("; ")[0] for w in result.get("warnings") or [] if " is locked in the profile" in w]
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
