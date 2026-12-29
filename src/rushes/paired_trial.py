"""Ask a paired computer to check an installed model against its own bundled sample.

One short-lived request per worker. Retrying a lost answer uses the same ID. The
pair sends neither a recording nor a download instruction. Only numbers and a
settings digest come back, so the studio supplies every word it shows.
"""

from __future__ import annotations

import contextlib
import http.client
import os
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from . import hardware, model_advice, model_choices, model_devices, model_tests, origin, workers
from .contract import RushesError
from .engines import remote
from .model_choices import Model

_START = {"id", "job", "model", "revision", "backend", "timed"}
_FIELDS = {"seconds", "load", "ram", "graphics"}
_LEASE = 15
_POLL = 0.5
_RETRY = (0, 0.25, 0.75)
_UNAVAILABLE = "Check that the paired computer is sharing this model and that its files are up to date."
_BUSY = "The paired computer is busy. Try again when it is free."
_FAILED = "The model could not finish the sample on the paired computer."
_CANCELLED = "The sample was cancelled."
_TIMEOUT = "The sample reached its one-minute time limit. Try a smaller model."


def _available(m: Model, d: dict, backend: str, version: str) -> bool:
    return (
        bool(m.family)
        and backend in hardware.MODEL_BACKENDS
        and backend != "cpu"
        and backend in d.get("engines", {}).get(m.engine, ())
        and d.get("versions", {}).get(m.engine) == version
        and model_advice.fits(m, d, backend)
    )


def _workload(job: str) -> str:
    if job == "speech":
        return "Rushes tested 10 seconds of English speech."
    if job == "audiotag":
        return "Rushes tested 10 seconds of sound at 16,000 samples per second."
    from .sample_picture import SIZE, _label, depth  # noqa: PLC0415

    if job == "depth":
        return _label(depth.WINDOW, depth.model_size(SIZE, 280), 30)
    return _label({"matte": 2, "thumbnail": 1}[job], SIZE, 30)


def _valid(result: dict, timed: bool) -> bool:
    # An untimed check has the same measurements except for the absent speed.
    return model_tests.valid(result) if timed else result.get("seconds") is None and model_tests.valid(result | {"seconds": 1})


@dataclass
class _Trial:
    pair: str
    request: dict
    last: float = field(default_factory=time.monotonic)
    cancel: threading.Event = field(default_factory=threading.Event)
    reply: dict = field(default_factory=lambda: {"state": "testing"})


class Trials:
    """The receiver. Share the worker's admission lock with edits and installation."""

    def __init__(self, worker: Any):
        self.worker = worker
        self.lock = worker.active_lock
        self.current: _Trial | None = None
        self.recent: deque[_Trial] = deque(maxlen=16)

    def owner(self) -> str | None:
        """The sharing watcher checks this periodically, even after a connection disappears."""
        with self.lock:
            if self.current and time.monotonic() - self.current.last > _LEASE:
                self.current.cancel.set()
            return self.current.pair if self.current else None

    def busy(self) -> bool:
        return self.owner() is not None

    def stop(self, pair_id: str | None = None) -> None:
        with self.lock:
            if self.current and (pair_id is None or pair_id == self.current.pair):
                self.current.cancel.set()

    def _shared(self, pair: str) -> bool:
        w = self.worker
        return (
            bool(pair and w.lan_only and w.pairing)
            and not w._closed
            and not origin.guarded()
            and any(p["id"] == pair for p in w.pairing.pairs())
        )

    def answer(self, pair_id: str, body: dict) -> dict:
        key = body.get("id") if isinstance(body, dict) else None
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key) or not self._shared(pair_id):
            raise ValueError(_UNAVAILABLE)
        control = set(body) == {"id", "action"} and body["action"] in ("poll", "cancel")
        if not control and (set(body) != _START or type(body["timed"]) is not bool):
            raise ValueError(_UNAVAILABLE)
        with self.lock:
            known = next((t for t in self.recent if t.request["id"] == key), None)
            if known:
                if known.pair != pair_id or (not control and body != known.request):
                    raise ValueError(_UNAVAILABLE)
                if body.get("action") == "cancel" or time.monotonic() - known.last > _LEASE:
                    known.cancel.set()
                known.last = time.monotonic()
                return {"id": key, "state": "cancelled"} if known.cancel.is_set() else {"id": key, **known.reply}
            if control or body["backend"] == "cpu" or body["backend"] not in hardware.MODEL_BACKENDS:
                raise ValueError(_UNAVAILABLE)
            wanted = body["job"], body["model"], body["revision"]
            m = next((m for m in model_choices.catalogue() if m.family and (m.job, m.model, m.revision) == wanted), None)
            if not m or self.worker._closed:
                raise ValueError(_UNAVAILABLE)
            hub = getattr(self.worker, "model_hub", None)
            if (
                self.current
                or self.worker.active
                or self.worker.running
                or self.worker.preparation.downloading()
                or (hub and hub.busy())
            ):
                raise ValueError(_BUSY)
            task = _Trial(pair_id, body.copy())
            self.current = task
            self.recent.append(task)
            threading.Thread(target=self._check, args=(task, m), daemon=True).start()
            return {"id": key, "state": "testing"}

    def _check(self, task: _Trial, m: Model) -> None:
        backend, timed = task.request["backend"], task.request["timed"]
        reply = {"state": "unavailable"}
        try:
            engine = self.worker.engines().get(m.engine)
            if not engine or backend not in engine.manifest.backends or not engine.probe(backend):
                return
            d = model_devices.worker_reading({m.engine: {"backends": [backend]}})
            # A download or its approval may have taken minutes. Only this fresh,
            # local inventory can tell us which files are usable now.
            if (
                not _available(m, d, backend, engine.manifest.version)
                or d.get("installed", {}).get(m.model) != m.revision
                or abs(time.time() - d.get("at", 0)) > model_advice.STALE
                or not self._shared(task.pair)
            ):
                return
            if self.worker.busy_check() or task.cancel.is_set():
                reply = {"state": "busy"}
                return
            with self.worker.keep_awake():
                result = model_tests.check(m, d, backend, timed=timed, cancel=task.cancel)
            if not _valid(result, timed):
                raise ValueError
            reply = dict(
                state="done",
                fingerprint=model_tests.fingerprint(m, d | {"id": "local"}, backend),
                result={k: result[k] for k in _FIELDS},
            )
        except RushesError as e:
            reply = {"state": "busy" if e.kind == "locked" else "timeout" if e.message == _TIMEOUT else "failed"}
        except Exception:  # noqa: BLE001 - loader messages and paths stay on this computer
            reply = {"state": "failed"}
        finally:
            with self.lock:
                task.reply = reply
                self.current = None


def _post(wid: str, backend: str, body: dict) -> dict:
    entry = workers.find(wid)
    if (
        not entry
        or entry.get("sharing") is False
        or backend in entry.get("off", ())
        or not entry.get("token")
        or not entry.get("pin")
        or not entry["url"].startswith("https://")
    ):
        raise workers.PairError(_UNAVAILABLE)
    url = workers._checked(entry["url"])[0]
    return workers._post(url, "/v1/model-test", body, entry["pin"], entry["token"], timeout=2)


def run(m: Model, d: dict, backend: str, *, timed: bool, cancel: threading.Event) -> dict:
    """Run on a live, enabled pair. A lost start reply can safely be requested again."""
    from .worker import worker_engines  # noqa: PLC0415

    engine = worker_engines([m.engine]).get(m.engine)
    if (
        origin.guarded()
        or remote.SERVING.get()
        or os.getenv(remote.SERVING_ENV)
        or not d.get("paired")
        or not d.get("online")
        or not d.get("version")
        or workers.update_side(d["version"])
        or m not in model_choices.catalogue()
        or not engine
        or backend not in engine.manifest.backends
        or not _available(m, d, backend, engine.manifest.version)
    ):
        raise RushesError("engine_unavailable", _UNAVAILABLE)
    key = secrets.token_hex(16)
    body = dict(id=key, job=m.job, model=m.model, revision=m.revision, backend=backend, timed=timed)
    expect = model_tests.fingerprint(m, d | {"id": "local"}, backend)
    deadline = time.monotonic() + 75
    active = False
    try:
        while time.monotonic() < deadline:
            for pause in _RETRY:
                if cancel.wait(pause):
                    raise RushesError("interrupted", _CANCELLED)
                try:
                    reply = _post(d["id"], backend, body)
                    active = True
                    break
                except workers.NoAnswer:
                    active = True  # the worker may already have accepted the request
                    continue
            else:
                raise RushesError("engine_unavailable", "The paired computer stopped answering. Reconnect and try again.")
            if cancel.is_set():
                raise RushesError("interrupted", _CANCELLED)
            if reply.get("id") != key:
                raise ValueError
            state = reply.get("state")
            if state == "testing":
                body = dict(id=key, action="poll")
                cancel.wait(_POLL)
                continue
            active = False
            if state != "done":
                message = {"unavailable": _UNAVAILABLE, "busy": _BUSY, "cancelled": _CANCELLED, "timeout": _TIMEOUT}
                kind = {"cancelled": "interrupted", "busy": "locked", "unavailable": "engine_unavailable"}
                raise RushesError(kind.get(state, "stage_failed"), message.get(state, _FAILED))
            numbers = reply.get("result")
            if reply.get("fingerprint") != expect or not isinstance(numbers, dict) or set(numbers) != _FIELDS:
                raise ValueError
            result = dict(numbers, workload=_workload(m.job))
            if not _valid(result, timed):
                raise ValueError
            return result
        raise RushesError("stage_failed", _TIMEOUT)
    except (workers.PairError, OSError, http.client.HTTPException, KeyError, TypeError, ValueError):
        raise RushesError("engine_unavailable", _UNAVAILABLE) from None
    finally:
        if active:
            with contextlib.suppress(workers.PairError, OSError, http.client.HTTPException, ValueError):
                _post(d["id"], backend, dict(id=key, action="cancel"))
