"""A studio's pending model checks. Only an explicit choice that passes may replace a preference."""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field

from .. import model_choices, model_tests, readiness, workers
from ..contract import RushesError
from ..model_choices import Model

POLL_S = 1
RECONNECT_S = 30


def control_download(parts: readiness.Preparation, body: dict, pair: str = "") -> None:
    """A control belongs to one request. A late click cannot stop someone else's installation."""
    with parts.lock:
        job = parts.snapshot()
        if (
            set(body) != {"key", "control"}
            or not job.get("choices")
            or job.get("pair") != pair
            or job["key"] != body["key"]
            or job["state"] not in readiness.ACTIVE
            or body["control"] not in ("pause", "resume", "cancel")
        ):
            raise ValueError("Check the download again.")
        if body["control"] == "cancel":
            parts.cancel(pair)
        else:
            parts.pause(body["control"] == "pause", pair=pair)


def _control(parts: readiness.Preparation, wid: str, key: str, control: str) -> None:
    body = dict(control=control, key=key)
    if wid == "local":
        control_download(parts, body)
        return
    peer = workers.find(wid)
    if not peer or not peer.get("pin") or not peer.get("token"):
        raise ValueError
    try:
        reply = workers._post(workers._checked(peer["url"])[0], "/v1/model-control", body, peer["pin"], peer["token"])
        if reply.get("ok") is not True:
            raise ValueError
    except workers.PairError:
        raise RushesError("locked", "Could not reach the other computer.", fix="Check the connection and try again.") from None


@dataclass
class Task:
    model: Model
    device: dict
    backend: str
    intent: str
    cancel: threading.Event = field(default_factory=threading.Event)
    key: str = field(default_factory=lambda: secrets.token_hex(8))
    state: str = "queued"
    message: str = "Waiting to start."
    download: str = ""
    done: int = 0
    manual: bool = False
    active: bool = True
    setup: bool = False

    def view(self) -> dict:
        return dict(
            id=self.key,
            job=self.model.job,
            model=self.model.model,
            revision=self.model.revision,
            download=self.download,
            extra=(
                0
                if self.device["installed"].get(self.model.model) == self.model.revision
                else self.device.get("remaining", {}).get(self.model.model, self.model.size)
            ),
            computer=self.device["id"],
            where=self.device["name"],
            name=self.model.name,
            intent=self.intent,
            active=self.active,
            state=self.state,
            message=self.message,
            done=self.done,
            size=self.model.size,
            manual=self.manual,
            setup=self.setup,
        )


class Work:
    def __init__(self, parts: readiness.Preparation | None = None) -> None:
        self.parts = parts
        self.lock = threading.Lock()
        self.tasks: dict[str, Task] = {}

    def view(self) -> list[dict]:
        with self.lock:
            return [t.view() for t in self.tasks.values()]

    def stop(self) -> None:
        with self.lock:
            for t in self.tasks.values():
                t.cancel.set()
        if self.parts:
            with self.parts.lock:
                if self.parts.job.get("choices"):
                    self.parts.cancel(keep=True)

    def control(self, action: dict) -> None:
        with self.lock:
            t = next((t for t in self.tasks.values() if t.key == action.get("id") and t.active), None)
            if not t or set(action) != {"control", "id"}:
                raise ValueError
            command = action["control"]
            key = t.download
            if not key:
                if command != "cancel":
                    raise ValueError
                t.cancel.set()
                return
        if self.parts is None:
            raise ValueError
        _control(self.parts, t.device["id"], key, command)
        if command == "cancel":
            with self.lock:
                for other in self.tasks.values():
                    if other.download == key and other.device["id"] == t.device["id"]:
                        other.cancel.set()

    def start(self, action: dict, advice: dict, devices: list[dict]) -> list[dict]:
        intent, picks = action.get("intent"), action.get("picks")
        if (
            set(action) != {"intent", "picks"}
            or intent not in ("use", "measure", "install", "setup")
            or not isinstance(picks, list)
            or not 1 <= len(picks) <= (len(model_choices.JOBS) if intent in ("install", "setup") else 1)
        ):
            raise ValueError
        choices = model_choices.catalogue()
        tasks = {}
        groups: dict[str, list[Task]] = {}
        disk: dict[str, dict[str, int]] = {}
        for pick in picks:
            if (
                not isinstance(pick, dict)
                or set(pick) != {"job", "model", "computer", "revision"} | ({"extra", "use"} if intent == "setup" else set())
                or not all(isinstance(pick[k], str) for k in ("job", "model", "computer", "revision"))
                or intent == "setup"
                and (type(pick["extra"]) is not int or type(pick["use"]) is not bool)
            ):
                raise ValueError
            job, mid, wid = pick["job"], pick["model"], pick["computer"]
            row = next((r for r in advice["rows"] if r["job"] == job and r["enabled"]), None)
            option = (
                next(
                    (
                        o
                        for o in row["options"]
                        if o["computer"] == wid and o["model"] == mid and o["revision"] == pick["revision"]
                    ),
                    None,
                )
                if row
                else None
            )
            if not option or job in tasks or not option["can_try"] or (intent == "measure" and not option["installed"]):
                raise RushesError("usage", "This model is unavailable.", fix="Check the local models again.")
            m = next(m for m in choices if m.job == job and m.model == mid)
            d = next(d for d in devices if d["id"] == wid)
            disk.setdefault(wid, {})[m.revision] = option["disk"]
            short = sum(disk[wid].values()) - (d["disk"] - d.get("edit_bytes", 0))
            if short > 0:
                raise RushesError("locked", str(readiness.Full(short)), fix="You can also skip a job.")
            action_for_job = intent
            if intent == "setup":
                # A partial file vanished or the target changed after the summary was shown.
                if option["extra"] > pick["extra"]:
                    raise RushesError("usage", "The download size changed.", fix="Review the new size and try again.")
                action_for_job = "use" if pick["use"] else "install"
            tasks[job] = Task(m, d, option["backend"], action_for_job, setup=intent == "setup")
            groups.setdefault(wid, []).append(tasks[job])
        with self.lock:
            if any(t.active for t in self.tasks.values()):
                raise RushesError("locked", "A model test is running.", fix="Wait for it to finish or cancel it.")
            self.tasks = tasks
            starting = [t.view() for t in tasks.values()]
            for group in groups.values():
                threading.Thread(target=self._group, args=(group,), daemon=True).start()
            return starting

    def _download(self, tasks: list[Task]) -> str:
        """Ask once per computer. Poll an accepted job by key, even after a brief disconnection."""
        if self.parts is None:
            raise ValueError
        wid = tasks[0].device["id"]
        ids = list(dict.fromkeys(readiness.choice_id(t.model) for t in tasks))
        report = readiness.check(wid, self.parts, ids, choices=True)
        job = report.get("job", {})
        key = job.get("key")
        if not key:
            return report.get("message") or "Check the missing models and try again."
        last = time.monotonic()
        while True:
            if job.get("key") != key:
                return "This request ended. Check the models again."
            state = job["state"]
            if state == "done":
                return ""
            if state not in readiness.ACTIVE:
                if state == "failed" and job.get("message") == readiness.SAY["failed"]:
                    # A later package may have failed. Fully received packages still get their own
                    # offline check, which independently verifies the published bytes before loading.
                    with self.lock:
                        for t in tasks:
                            t.done = job.get("files", {}).get(readiness.choice_id(t.model), 0)
                return job.get("message") or "The installation stopped."
            text = job.get("message") or "Downloading and checking the files."
            if state == "waiting":
                text = "Waiting for the owner to choose Allow or Not now in Hardware."
            if job.get("manual"):
                text = "The download is paused."
            with self.lock:
                for t in tasks:
                    t.download = key
                    t.state, t.message, t.manual = state, text, bool(job.get("manual"))
                    t.done = job.get("files", {}).get(readiness.choice_id(t.model), 0)
            if all(t.cancel.is_set() for t in tasks):
                return "The installation stopped."
            time.sleep(POLL_S if wid != "local" else min(POLL_S, 0.25))
            if wid == "local":
                job = self.parts.snapshot()
                continue
            report = readiness.check(wid, self.parts)
            if report.get("message") and time.monotonic() - last < RECONNECT_S:
                job = dict(job, message="The connection was lost. Rushes is checking again.", state="paused", manual=False)
                continue
            last = time.monotonic()
            job = report.get("job", {})

    def _group(self, tasks: list[Task]) -> None:
        missing = [t for t in tasks if t.device["installed"].get(t.model.model) != t.model.revision]
        if missing:
            try:
                error = self._download(missing)
            except Exception as exc:  # noqa: BLE001 - never send a peer's reply or paths to the page
                error = (
                    str(exc)
                    if isinstance(exc, readiness.Full) or str(exc) in readiness.SAY.values()
                    else "The installation stopped. Check the computer and try again."
                )
            with self.lock:
                for t in missing:
                    t.download = ""
                    if error and not (error == readiness.SAY["failed"] and t.done == t.model.size):
                        t.active = False
                        t.state = "cancelled" if t.cancel.is_set() else "failed"
                        t.message = error
                    else:
                        t.done = t.model.size
                        t.state, t.message = "queued", "Waiting for the sample test."
        for t in tasks:
            if t.active:
                self._run(t)

    def _run(self, t: Task) -> None:
        state, message = "failed", "The test failed. Try again or choose a smaller model."
        try:
            timed = t.intent == "measure"
            with self.lock:
                if t.cancel.is_set():
                    raise InterruptedError
                t.state, t.message = "testing", "Trying the built-in sample…"
            if t.device["id"] == "local":
                result = model_tests.check(t.model, t.device, t.backend, timed=timed, cancel=t.cancel)
            else:
                from .. import paired_trial  # noqa: PLC0415

                result = paired_trial.run(t.model, t.device, t.backend, timed=timed, cancel=t.cancel)
            with self.lock:
                if t.cancel.is_set():
                    raise InterruptedError
                if timed:
                    model_tests.record(t.model, t.device, t.backend, result)
                    message = "The speed test finished."
                elif t.intent == "use":
                    model_choices.save(t.model.job, t.model, t.device["id"])
                    message = "The test passed. Your choice is saved."
                else:
                    model_tests.remember(t.model, t.device, t.backend)
                    message = "The model is installed and passed its test."
                t.active, t.state, t.message = False, "passed", message
                return
        except RushesError as exc:
            message = f"{exc.message} {exc.fix}".strip()
        except Exception:  # noqa: BLE001 - a background test must finish without exposing loader errors or paths
            pass
        with self.lock:
            if t.cancel.is_set():
                state, message = "cancelled", "The test was cancelled. Your choice is unchanged."
            t.active, t.state, t.message = False, state, message
