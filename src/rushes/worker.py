"""A remote worker: serve this machine's engines (its GPU) to Rushes on other machines (docs/remote-workers.md).

    python -m rushes.worker serve --token-file TOKEN [--host 127.0.0.1] [--port 8792] [--root DIR]
                                  [--engines matte/birefnet,...] [--allow-ip 192.168.1.10] [--busy-cmd CMD]
                                  [--idle-exit 600] [--max-blob-gb GB] [--max-inflight 2]
                                  [--keep-warm last|none] [--warm-headroom-gb 0.5]

The client side and the wire protocol are in `rushes.engines.remote`. The worker runs Rushes' own in-process engines
(the same code and version as the client, checked per request), with two bounded requests in flight, each in a folder under
``--root``; it never runs plugins. Inputs arrive as sha256-named blobs, copies that go by age and with the free disk
space (`rushes.copies`); results are fetched by the client and the job folder deleted (or removed after an hour).

Safety: every request except ``/v1/ping`` needs the bearer token (compared in constant time); bind to a LAN address,
and allow only the client with ``--allow-ip`` and the host firewall. Request and result types are imported only from
``rushes.*``; result paths must lie inside the job folder; blob names are checked sha256 digests.

``--busy-cmd`` is how the machine's owner keeps the GPU: it runs before every job; a non-zero exit refuses the job as
``unavailable`` (its first output line is the reason), and the client falls back to its own backends. ``--idle-exit``
stops the worker after that many seconds without a request, so a supervisor can start it on demand.

``python -m rushes.worker share`` (``rushes worker share``, Others may use this device in the studio) is the same worker over
TLS for computers paired with a code (`Sharing`, `rushes.lan`, docs/how-to/two-computers.md). It holds its work folder
with a lock and binds its port before it cleans anything; it gives a caller without a token `UNAUTHENTICATED_S` seconds
per request and caps connections in total and per address; removing a pair or switching sharing off cancels that pair's
jobs, closes its connections and starts no new GPU process. Work of a paired device never leaves this one again
(`rushes.engines.remote.SERVING`), and it is refused while this device's own edit runs (`own_edit`): the other device then
does that work itself, at once.

Invariants:
- A paired computer offers work while it checks device names. Test: tests/test_worker_answers.py::test_a_paired_worker_offers_work_before_it_has_a_name
- A pinned request runs only after checking its files again. Test: tests/test_model_worker.py::test_worker_rechecks_files_and_request
- A device's own edit comes first, and a refused device does not wait. Test: tests/test_mesh_work.py::test_the_own_edit_comes_first_and_nobody_waits
- Work that came from another device is never sent on. Test: tests/test_mesh_work.py::test_work_from_another_device_is_never_sent_on
- Kept uploads never fill the owner's disk; which go and when: `rushes.copies`. Test: tests/test_remote.py::test_kept_uploads_leave_room_on_the_disk
- A second start fails and touches nothing. Test: tests/test_lan_sharing.py::test_a_second_start_fails_and_touches_nothing
- A silent caller is cut; a paired upload is not. Test: tests/test_lan_sharing.py::test_a_silent_caller_is_cut_but_a_paired_upload_is_not
- Removing a pair or switching sharing off ends its work. Test: tests/test_lan_sharing.py::test_removing_a_pair_or_switching_sharing_off_ends_its_work
- A pending child load reserves memory before another worker may use it. Test: tests/test_room.py::test_workers_share_pending_reservations
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import hashlib
import hmac
import ipaddress
import json
import multiprocessing
import os
import queue
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import typing
import urllib.parse
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, field, is_dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__, copies, discovery, firewall, lan, mesh, origin, paired_hub, procs
from .cache import replace_shared
from .copies import disk_room as disk_room  # `rushes.readiness` leaves the same room for the owner
from .engines import model_pin
from .engines.ports import PORTS, EngineCtx, EngineError, ProviderCreationError
from .engines.remote import (
    ENGINE_UPDATE,
    MISSING_INPUT,
    PROTOCOL,
    PROTOCOL_MINOR,
    SERVING,
    SERVING_ENV,
    SHA_RE,
    decode_value,
    encode_value,
    engine_matches,
    safe_relpath,
    type_name,
)
from .engines.room import Claim, Gate, reservations
from .engines.room import need_mib as need_mib_of
from .events import relay

STREAM_HEARTBEAT_S = 5.0  # detects a disconnected streaming client promptly even when an engine is quiet
CANCEL_GRACE_S = 10.0  # cooperative child cancellation before a stuck runtime is terminated
CRASH_EXIT_WAIT_S = 15.0  # a child that closed its pipe without a result may take this long to end
STOP_JOIN_S = 5.0  # ... then this long for the terminated child to end, and again after a kill
# The longest an aborted job (cancelled, or its lease expired) stays active: a model call that never looks at its flag
# ends with its child process.
ABORT_MAX_S = CANCEL_GRACE_S + 2 * STOP_JOIN_S
MIN_LEASE_S = 2.0
MAX_LEASE_S = 300.0
MODEL_PATHS = {"/v1/prepare", "/v1/prepare-models", "/v1/model-test", "/v1/model-control", paired_hub.PATH}
MAX_CHUNK = 256 << 20
PIECE_AFTER_S = 5.0  # footage comes in pieces, then the job that needs it: with one of them on its way, nothing is in between
MAX_RUN_BODY = 8 << 20  # a run request is JSON with blob references, never file data: a few KB in practice
JOB_RE = re.compile(r"^[0-9a-f]{32}$")
PAIR_PATHS = ("/v1/pair", "/v1/pair/confirm")  # a shared computer's code exchange (`rushes.lan`): no token yet
HERE_PATH, OFFER_PATH = "/v1/pair/here", "/v1/pair/offer"  # a paired device about its own link (`rushes.mesh`)
OWN_EDIT = "its owner's own edit comes first"
OWN_EDIT_S = 30.0  # a device refused for that asks again after this long
# A shared computer (`Sharing`) answers on the local network, in the studio's own process: a caller that has not shown a
# token gets `UNAUTHENTICATED_S` seconds per request (the TLS handshake included), and connections are capped in total
# and per address. Once a request carries a pair's token it has no time limit, so a long upload or run is never cut.
UNAUTHENTICATED_S = 15.0
MAX_CONNECTIONS = 64
MAX_CONNECTIONS_PER_ADDRESS = 16
RESERVED_CONNECTIONS = 16  # of the total, kept for addresses that have shown a pair's token since sharing started
PROBE_S = 60.0  # how long the answer about engines and devices holds
ANSWER_WAIT_S = 0.5  # how long a health request waits for a look at the devices that has not ended yet
AUTHENTICATED_S = 120.0  # a paired computer may be silent this long inside a request (one that went to sleep is let go)


# Lists of other files (HLS, concat, DASH, XSPF), refused early with a clear message. This is not the guard: ffmpeg also
# finds a list behind a comment or a tag, so every ffmpeg call on a sent file takes `media.MEDIA_INPUT`.
PLAYLIST_HEADS = (b"#extm3u", b"ffconcat", b"<?xml", b"<mpd")


def _rmtree(path: Path, *, attempts: int = 6) -> None:
    """Remove a tree, retrying transient Windows sharing violations with a short bounded backoff."""
    delay = 0.01
    for i in range(attempts):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.2)


class SharedLock:
    """A cross-process lock (a spawn-context ``multiprocessing.Lock``) with the ``locked()`` probe ``threading.Lock`` has."""

    def __init__(self, lock: Any) -> None:
        self._lock = lock

    def acquire(self, block: bool = True, timeout: float | None = None) -> bool:
        return self._lock.acquire(block, timeout)

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        if self._lock.acquire(False):
            self._lock.release()
            return False
        return True

    def __enter__(self) -> SharedLock:
        self._lock.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


class JobControl:
    """A running job's renewable deadline and cooperative cancellation flag."""

    def __init__(self, jid: str, lease_s: float):
        self.jid, self.lease_s = jid, lease_s
        self.deadline = time.monotonic() + lease_s
        self.renewed = time.monotonic()  # the job's start or its last heartbeat, for the lease-expiry reason
        self.event = threading.Event()
        self.reason = ""
        self.lock = threading.Lock()

    def renew(self) -> None:
        with self.lock:
            if not self.event.is_set():
                self.renewed = time.monotonic()
                self.deadline = self.renewed + self.lease_s

    def cancel(self, reason: str) -> None:
        with self.lock:
            if not self.event.is_set():
                self.reason = reason
                self.event.set()

    def expired(self, now: float) -> bool:
        with self.lock:
            return not self.event.is_set() and now >= self.deadline

    def check(self) -> None:
        if self.event.is_set():
            raise EngineError("failed", f"remote job cancelled ({self.reason or 'client request'})")


def _log(msg: str) -> None:
    print(time.strftime("%Y-%m-%dT%H:%M:%S ") + msg, file=sys.stderr, flush=True)


def _gpu_memory() -> str:
    """``used/total MiB`` of the first NVIDIA GPU for the worker log, or ``""`` (no nvidia-smi, or it failed)."""
    from . import hardware  # noqa: PLC0415

    if not shutil.which("nvidia-smi"):
        return ""
    out = hardware._cmd(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"], timeout=5)
    try:
        used, total = (int(float(v)) for v in out.splitlines()[0].split(","))
    except (ValueError, IndexError):
        return ""
    return f"{used}/{total} MiB"


KEEP_WARM = ("last", "none")
WARM_HEADROOM_GB = 0.5  # keep-warm needs this much free GPU memory after a job (RUSHES_WORKER_WARM_HEADROOM_GB)


@dataclass(frozen=True)
class VramPolicy:
    """What the worker keeps on the GPU between jobs (docs/remote-workers.md, "GPU memory between jobs").

    ``keep_warm``: ``"last"`` keeps the last engine's sessions for the next job of the same configuration (a run's next
    piece) while at least ``headroom_mib`` of GPU memory stays free after the job; ``"none"`` releases them after every
    job. Either way at most one configuration is resident: a job for a different one evicts it first, and a job whose
    engine declares more memory (``mem_gb``) than is free releases whatever is cached before it loads."""

    keep_warm: str = "last"
    headroom_mib: int = int(WARM_HEADROOM_GB * 1024)

    def __post_init__(self) -> None:
        if self.keep_warm not in KEEP_WARM:
            raise ValueError(f"keep_warm must be one of {', '.join(KEEP_WARM)}, not {self.keep_warm!r}")
        if self.headroom_mib < 0:
            raise ValueError("the keep-warm headroom cannot be negative")

    @classmethod
    def from_env(cls, keep_warm: str | None = None, headroom_gb: float | None = None) -> VramPolicy:
        """CLI values first, then ``RUSHES_WORKER_KEEP_WARM`` / ``RUSHES_WORKER_WARM_HEADROOM_GB``, then the defaults."""
        mode = (keep_warm or os.environ.get("RUSHES_WORKER_KEEP_WARM") or "last").strip().lower()
        if headroom_gb is None:
            raw = os.environ.get("RUSHES_WORKER_WARM_HEADROOM_GB") or ""
            try:
                headroom_gb = float(raw) if raw.strip() else WARM_HEADROOM_GB
            except ValueError:
                raise ValueError(f"RUSHES_WORKER_WARM_HEADROOM_GB must be a number of GB, not {raw!r}") from None
        return cls(keep_warm=mode, headroom_mib=int(round(headroom_gb * 1024)))


def vram_probe(backend: str) -> dict | None:
    """``{"free_mib", "used_mib", "total_mib", "source"}`` of the GPU ``backend`` runs on, or None (CPU, or no way to
    read it). nvidia-smi first; torch's ``mem_get_info`` when torch is already loaded in this process. Never raises."""
    from . import hardware  # noqa: PLC0415

    try:
        if hardware.model_backend(backend) != "cuda":
            return None
        got, source = hardware.gpu_memory_mib(backend), "nvidia-smi"
        torch = sys.modules.get("torch")
        if got is None and torch is not None and torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            got, source = (int(free) >> 20, int(total) >> 20), "torch"
    except Exception:  # noqa: BLE001 - telemetry never fails a job
        return None
    if got is None:
        return None
    free, total = got
    return {"free_mib": int(free), "used_mib": max(0, int(total) - int(free)), "total_mib": int(total), "source": source}


def _free(sample: dict | None) -> int | None:
    return sample.get("free_mib") if isinstance(sample, dict) else None


def vram_line(report: dict) -> str:
    """One worker-log / client-log line for a job's VRAM report."""

    def fmt(sample: dict | None) -> str:
        return f"{sample['used_mib']}/{sample['total_mib']} MiB used" if sample else "unknown"

    if "before" in report:
        return (
            f"vram: before {fmt(report.get('before'))}; child peak {fmt(report.get('child_peak'))}; "
            f"after exit {fmt(report.get('after_exit'))}"
        )
    parts = [f"before load {fmt(report.get('before_load'))}"]
    if report.get("evicted"):
        parts.append(f"evicted {', '.join(report['evicted'])} -> {fmt(report.get('after_evict'))}")
    parts.append(f"after load {fmt(report.get('after_load'))}")
    if report.get("released"):
        parts.append(f"after release {fmt(report.get('after_release'))}")
    elif report.get("kept_warm"):
        parts.append("kept warm")
    return "vram: " + "; ".join(parts)


class DeviceSessions:
    """One model configuration resident per worker at a time. Jobs whose engine, backend and params match share it
    (a run's pipelined pieces keep overlapping); a job with a different configuration waits until the others finish,
    is told it is queued, and on its turn the previous sessions are released (their CUDA arenas freed) before its own
    are built. So two configurations never hold device memory at once. A job that ends by cancellation or an error
    causes its configuration to be released when the last overlapping user exits (the GPU goes back to its owner).
    When every overlapping job ends normally and the last user exits, ``policy`` decides: kept warm for the next job,
    or released.

    ``hold`` fills ``report`` (when given) with the job's VRAM samples: ``before_load``, ``after_evict`` (when it
    evicted), ``after_load`` (after the job ran, its sessions still resident), ``after_release``, and ``evicted``,
    ``released``, ``kept_warm``."""

    def __init__(self, policy: VramPolicy | None = None, probe: Callable[[str], dict | None] | None = None) -> None:
        self.cv = threading.Condition()
        self.key: tuple | None = None
        self.users = 0
        self.switching = False  # the previous configuration's sessions are being released: nobody enters meanwhile
        self.pending_failure = False
        self.policy = policy or VramPolicy()
        self._probe = probe

    def probe(self, backend: str) -> dict | None:
        try:
            return (self._probe or vram_probe)(backend)
        except Exception:  # noqa: BLE001 - telemetry never fails a job
            return None

    @contextlib.contextmanager
    def hold(  # noqa: ANN206, C901, PLR0912, PLR0915
        self,
        key: tuple,
        control: "JobControl",
        log: Callable[[str], None],
        *,
        backend: str = "",
        need_mib: float = 0.0,
        report: dict | None = None,
        isolated: bool = False,
    ):
        report = {} if report is None else report
        report.update(backend=backend, need_mib=int(need_mib), policy=self.policy.keep_warm, evicted=[])
        before = self.probe(backend)
        with self.cv:
            if self.users and self.key != key:
                log("queued: the worker's GPU is busy with another model configuration")
                t0 = time.monotonic()
                while self.switching or (self.users and self.key != key):
                    self.cv.wait(1.0)
                    control.check()
                log(f"dequeued after {time.monotonic() - t0:.1f} s")
                before = self.probe(backend)  # the other configuration has finished meanwhile
            while self.switching:  # same configuration as the one being switched to: wait for the release to end
                self.cv.wait(1.0)
                control.check()
            free = _free(before)
            short = bool(need_mib) and free is not None and free < need_mib
            old = self.key
            # A different configuration evicts the resident one; nothing tracked but less free memory than the engine
            # declares also releases (caches an earlier job left, the allocator's spare blocks) before it loads.
            switch = not isolated and old != key and (old is not None or short)
            if old != key:
                self.pending_failure = False
            self.switching = switch  # the new key is published, but no job enters until the old sessions are gone
            self.key = key
            self.users += 1
        report["before_load"] = before
        failed = False
        try:
            if switch:
                try:
                    release_sessions()
                    report["evicted"] = [str(old[0])] if old else []
                    report["after_evict"] = self.probe(backend)
                    why = (
                        "for a new configuration"
                        if old is not None
                        else f"before load: {free} MiB free, the engine declares {int(need_mib)} MiB"
                    )
                    _log(f"released model sessions {why}; GPU {_gpu_memory() or 'unknown'}")
                finally:
                    with self.cv:
                        self.switching = False
                        self.cv.notify_all()
            yield
        except Exception:
            failed = True
            raise
        finally:
            report["after_load"] = self.probe(backend)  # in isolation this is sampled after the child job has ended
            report["released"] = report["kept_warm"] = False
            with self.cv:
                self.users -= 1
                self.pending_failure |= failed
                release, why = False, ""
                if isolated and self.users == 0:
                    # The pool reports this only after applying cancellation, error and VRAM-retention policy.
                    # Keeping the key mirrors the configuration still resident in its warm isolated child.
                    kept = bool(report.get("child_reusable"))
                    self.key = key if kept else None
                    self.pending_failure = False
                    report["released"] = not kept
                    report["kept_warm"] = kept
                elif self.users == 0 and self.key is not None:
                    if self.pending_failure:
                        # Cancellation (client request, lease expired, client gone) or an error gives the device back:
                        # the owner's apps get the memory, and a retry builds fresh.
                        release = True
                        why = (
                            f"a cancelled ({getattr(control, 'reason', '') or 'client request'}) job"
                            if control.event.is_set()
                            else "a failed job"
                        )
                    elif self.policy.keep_warm == "none":
                        release, why = True, "the job (keep-warm none)"
                    else:
                        left = _free(report["after_load"])
                        if left is not None and left < self.policy.headroom_mib:
                            release = True
                            why = f"the job: {left} MiB free, under the {self.policy.headroom_mib} MiB keep-warm headroom"
                if release:
                    self.key = None
                    self.pending_failure = False
                    release_sessions()
                    report["released"] = True
                    report["after_release"] = self.probe(backend)
                    _log(f"released model sessions after {why}; GPU {_gpu_memory() or 'unknown'}")
                else:
                    report["kept_warm"] = self.key is not None and self.users == 0
                self.cv.notify_all()


def _empty_torch_cache() -> None:
    """``torch.cuda.empty_cache()`` when torch is already loaded (a plugin engine); never imports it."""
    torch = sys.modules.get("torch")
    try:
        if torch is not None and torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001 - best effort
        pass


def release_sessions() -> None:
    """Drop every cached model session (matte, depth ONNX sessions) and collect, so their device arenas are returned;
    then hand torch's cached blocks back when torch is loaded. The ASR engine builds its model per job and deletes it
    when the job ends (CTranslate2 frees device memory on deletion), so it keeps nothing here."""
    import gc  # noqa: PLC0415

    from .engines import depth, matte  # noqa: PLC0415

    matte.release_models()
    depth.release_models()
    for fn in RELEASE_HOOKS:
        fn()
    gc.collect()
    _empty_torch_cache()


# More callables that drop cached models when the worker releases its sessions (engines outside matte and depth).
RELEASE_HOOKS: list[Callable[[], None]] = []


def processor_jobs() -> int:
    """Pieces this machine's processor works on at once for a client (``RUSHES_WORKER_CPU_JOBS``): one for every eight
    threads, and as many as half of its memory holds at 4 GB each (a 4K piece takes about 3)."""
    from .compute import thread_count  # noqa: PLC0415
    from .hardware import total_ram_gb  # noqa: PLC0415

    try:
        asked = int(os.environ.get("RUSHES_WORKER_CPU_JOBS") or 0)
    except ValueError:
        asked = 0
    return asked if asked > 0 else max(1, min(thread_count(reserve=0) // 8, int(total_ram_gb() / 8), 4))


def worker_engines(engine_ids: Sequence[str] | None = None) -> dict[str, Any]:
    """Build the worker engine registry in this process.

    Spawned GPU workers deliberately do not inherit an engine object: importing the request's module and the core
    ports rebuilds the same registry, without carrying a CUDA runtime or model session across the process boundary.
    """
    from .engines import builtin_ports  # noqa: PLC0415

    builtin_ports()
    if engine_ids is None:
        return {eid: eng for port in PORTS.values() for eid, eng in port.engines().items() if eng.manifest.isolation == "inproc"}
    out: dict[str, Any] = {}
    for eid in engine_ids:
        family = eid.split("/", 1)[0]
        eng = PORTS[family].engines().get(eid) if family in PORTS else None
        if eng is not None and eng.manifest.isolation == "inproc":
            out[eid] = eng
    return out


def request_types(eng: Any) -> frozenset[str]:
    """The wire names of the request types ``eng`` takes: the annotation of its function's ``req``. Empty without one,
    so such an engine takes no typed request from the network."""
    try:
        hint = typing.get_type_hints(eng.fn).get("req")
    except (AttributeError, NameError, TypeError):
        return frozenset()
    return frozenset(type_name(t) for t in (typing.get_args(hint) or (hint,)) if isinstance(t, type) and is_dataclass(t))


def _child_error(eid: str, backend: str, error: BaseException) -> dict[str, Any]:
    if isinstance(error, EngineError):
        out = {"kind": error.kind, "message": error.message}
        if getattr(error, "provider_creation_failed", False):
            out["provider_creation_failed"] = True
        return out
    if isinstance(error, MemoryError) or "outofmemory" in type(error).__name__.lower():
        return {"kind": "oom", "message": f"{eid} ran out of memory on the worker"}
    return {"kind": "failed", "message": f"{eid} on the worker's {backend}: {type(error).__name__}: {error}"}


def _serving() -> None:
    """In a job's own process: whatever it runs stays on this device."""
    if multiprocessing.parent_process() is not None:
        os.environ[SERVING_ENV] = "1"


def _run_engine_child_job(  # noqa: PLR0913
    send: Callable[[tuple[str, Any]], None],
    cancel: Any,
    infer_lock: Any,
    eng: Any,
    eid: str,
    req: Any,
    backend: str,
    params: dict[str, Any],
    scratch: Path,
    threads: int,
) -> bool:
    """Run one command in a child whose engine registry and model-session caches may outlive the command."""
    try:
        from .engines.matte import MatteLowBatchReq, MatteLowBatchRes, MatteLowReq  # noqa: PLC0415

        split = isinstance(req, (MatteLowReq, MatteLowBatchReq))

        def emit(kind: str, value: Any) -> None:
            send((kind, value))

        ctx = EngineCtx(
            backend=backend,
            scratch=scratch,
            params=params,
            log=lambda line: emit("log", str(line)[:500]),
            threads=threads,
            infer_lock=infer_lock if split else None,
            cancelled=cancel.is_set,
            warn=lambda line: emit("warning", str(line)[:500]),
            diagnostics=lambda found: emit("diagnostics", found),
        )
        gate = contextlib.nullcontext() if split else infer_lock
        model_ready = False

        def event(item: dict) -> None:
            nonlocal model_ready
            if not model_ready and "frames" in item:
                emit("log", "model ready")
                model_ready = True
            emit("event", item)

        with gate, relay(event):
            if isinstance(req, MatteLowBatchReq) and not getattr(eng, "remote_batch", False):
                results = []
                for i, item in enumerate(req.requests):
                    if cancel.is_set():
                        raise EngineError("failed", "remote job cancelled")
                    sub = scratch / f"batch-{i}"
                    sub.mkdir()
                    subctx = EngineCtx(
                        backend,
                        sub,
                        params,
                        ctx.log,
                        threads=threads,
                        infer_lock=infer_lock,
                        cancelled=cancel.is_set,
                        warn=ctx.warn,
                        diagnostics=ctx.diagnostics,
                    )
                    results.append(eng.run(item, subctx))
                result = MatteLowBatchRes(results)
            else:
                result = eng.run(req, ctx)
        emit("result", result)
        return True
    except BaseException as error:  # child must turn every ordinary failure into a stable wire error
        with contextlib.suppress(Exception):
            send(("error", _child_error(eid, backend, error)))
        return False


def _run_engine_child_loop(  # noqa: PLR0913
    conn: Any,
    cancel: Any,
    infer_lock: Any,
    engine_ids: Sequence[str] | None,
    eid: str,
    backend: str,
    params: dict[str, Any],
    stderr_path: Path,
    gpu_runtime: bool = False,
) -> None:
    """Spawn target for a warm isolated child: one engine configuration, any number of sequential jobs. With
    ``gpu_runtime`` it loads the GPU runtime first (`preload_gpu_runtime`): a spawned process starts without the one
    its parent loaded."""
    _child_stderr_to_path(stderr_path)
    _serving()
    if gpu_runtime and backend != "cpu":
        preload_gpu_runtime()
    try:
        eng = None
        while True:
            try:
                command = conn.recv()
            except (EOFError, BrokenPipeError, OSError):
                break
            if not command or command[0] == "stop":
                break
            _, req, scratch, threads = command
            conn.send(("started", None))
            if eng is None:
                eng = worker_engines(engine_ids).get(eid)
            if eng is None:
                conn.send(("error", {"kind": "unavailable", "message": f"this worker child could not load {eid}"}))
                continue
            _run_engine_child_job(conn.send, cancel, infer_lock, eng, eid, req, backend, params, scratch, threads)
    except BaseException as error:
        with contextlib.suppress(Exception):
            conn.send(("error", _child_error(eid, backend, error)))
    finally:
        with contextlib.suppress(Exception):
            conn.close()
        with contextlib.suppress(Exception):
            sys.stdout.flush()
            sys.stderr.flush()
        if CHILD_HARD_EXIT:
            os._exit(0)


CHILD_HARD_EXIT = True  # tests that run the child target in-process turn this off


def _child_stderr_to_path(path: Path) -> None:
    if not CHILD_HARD_EXIT:
        return
    with contextlib.suppress(Exception):
        f = open(path, "ab", buffering=0)  # noqa: SIM115, PTH123 - lives as long as the process
        os.dup2(f.fileno(), 2)
        sys.stderr = open(2, "w", buffering=1, closefd=False, encoding="utf-8")  # noqa: SIM115, PTH123


def _pending(conn: Any) -> bool:
    """Whether the child's pipe still holds data; a closed pipe (Windows raises BrokenPipeError) holds none."""
    try:
        return bool(conn.poll())
    except (BrokenPipeError, EOFError, OSError):
        return False


@dataclass
class WarmChild:
    """One isolated process that owns one engine configuration and its model-session caches."""

    process: Any
    conn: Any
    cancel: Any
    key: tuple
    backend: str
    stderr_path: Path
    last_used: float
    busy: bool = False


def busy_from_cmd(cmd: str) -> Callable[[], str]:
    """A busy check that runs ``cmd``: exit 0 = free (""), otherwise busy with the first output line as the reason."""
    argv: str | list[str] = cmd if os.name == "nt" else shlex.split(cmd)  # Windows parses its own command lines

    def check() -> str:
        try:
            p = subprocess.run(argv, capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")  # noqa: S603 - the operator's command
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"busy check failed: {e}"
        if p.returncode == 0:
            return ""
        return (p.stdout.strip().splitlines() or [f"busy (exit {p.returncode})"])[0][:300]

    return check


def own_edit() -> str:
    """Why this device takes no work of others now: a Rushes run of its own holds its graphics chip, or its studio keeps
    it (`rushes.lease`). "" when none does."""
    from . import lease  # noqa: PLC0415

    return OWN_EDIT if lease.busy(lease.LEASE, owner="a paired device") else ""


def _busy(reason: str) -> EngineError:
    e = EngineError("unavailable", f"worker busy: {reason}")
    if reason == OWN_EDIT:
        e.own_work = True  # type: ignore[attr-defined] - sent as a field of its own (`_stream_run`)
    return e


def _missing() -> EngineError:
    """The request names a copy that is not here (any more)."""
    e = EngineError("bad_input", MISSING_INPUT)
    e.missing_input = True  # type: ignore[attr-defined] - sent as a field of its own (`_stream_run`)
    return e


class keep_awake:  # noqa: N801 - used as a context manager
    """Hold a Windows "system required" power request while a job runs, so the machine cannot sleep mid-job.

    ``SetThreadExecutionState`` is per thread: enter and exit in the thread that runs the job. Released on exit, so
    an idle worker never blocks sleep. A no-op elsewhere (Linux/macOS supervisors use their own inhibitors)."""

    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001

    def __enter__(self) -> None:
        self._set(self.ES_CONTINUOUS | self.ES_SYSTEM_REQUIRED)

    def __exit__(self, *exc: object) -> None:
        self._set(self.ES_CONTINUOUS)

    @staticmethod
    def _set(flags: int) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes  # noqa: PLC0415

            ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(flags))  # type: ignore[attr-defined]
        except Exception as e:  # noqa: BLE001
            _log(f"SetThreadExecutionState failed: {e}")


class _Reading:
    """One optional check at a time. A late answer is for the next poll of the same engines only."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.pending: Future[tuple[float, dict, dict]] | None = None

    def get(self, engines: dict, read: Callable[[], dict]) -> dict:
        with self.lock:
            if self.pending is not None and self.pending.done():
                at, offered, data = self.pending.result()
                self.pending = None
                if engines == offered and time.monotonic() - at <= 5:
                    return data
            if self.pending is None:
                result = self.pending = Future()

                def sample() -> None:
                    try:
                        data = read()
                    except Exception as e:  # noqa: BLE001 - a missing reading stays blank
                        _log(f"reading devices: {type(e).__name__}")
                        data = {}
                    result.set_result((time.monotonic(), engines, data))

                threading.Thread(target=sample, daemon=True, name="rushes-reading").start()
            else:
                result = self.pending
        try:
            _, offered, data = result.result(timeout=0.3)
        except TimeoutError:
            return {}
        with self.lock:
            if self.pending is result:
                self.pending = None
        return data if engines == offered else {}


class Worker:
    """The worker's state; `make_server` puts it behind HTTP. ``engines``: ids to offer (None = every in-process engine
    of Rushes' core ports)."""

    def __init__(
        self,
        *,
        token: str,
        root: Path,
        engines: Sequence[str] | None = None,
        busy_check: Callable[[], str] | None = None,
        idle_exit_s: float = 0.0,
        max_blob_gb: float | None = None,
        type_prefixes: tuple[str, ...] = ("rushes.",),
        allow_ips: Sequence[str] = (),
        job_ttl_s: float = 3600.0,
        keep_awake: Callable[[], Any] = keep_awake,
        device_memory: Callable[[str], float | None] | None = None,
        max_inflight: int = 2,
        vram_policy: VramPolicy | None = None,
        vram_probe: Callable[[str], dict | None] | None = None,
        pairing: Any = None,
        lan_only: bool = False,
        clean: bool = True,
        gpu_runtime: bool = False,
    ):
        if len(token) < 16:
            raise ValueError("the worker token must be at least 16 characters")
        self.token = token
        self.root = Path(root)
        # None: a share of the free disk, at most 20 GB (`copies.Store.limit`)
        self.store = copies.Store(self.root, None if max_blob_gb is None else int(max_blob_gb * 1e9), self._running)
        self.blobs, self.jobs = self.store.blobs, self.store.jobs
        for d in (self.blobs, self.jobs):
            d.mkdir(parents=True, exist_ok=True)
        self.engine_ids = list(engines) if engines is not None else None
        self.busy_check = busy_check or (lambda: "")
        self.idle_exit_s = idle_exit_s
        self.type_prefixes = type_prefixes
        self.allow_ips = set(allow_ips)
        self.pairing = pairing  # a shared computer (`rushes.lan.Pairing`): its pairs' tokens are accepted too
        self.lan_only = lan_only  # a shared computer answers only addresses on the user's own network
        self.gpu_runtime = gpu_runtime  # its GPU children load the GPU runtime first (`preload_gpu_runtime`)
        self.owners: dict[str, str] = {}  # job id -> the pair that sent it (a shared computer)
        self.job_ttl_s = job_ttl_s
        self.keep_awake = keep_awake
        self.device_memory = device_memory  # backend -> total GB (None: unknown); default `hardware.gpu_vram_gb`
        self.mp = multiprocessing.get_context("spawn")
        with procs.installed_modules_only():  # the first lock starts a helper process
            lock = self.mp.Lock()
        self.gpu = SharedLock(lock)  # shared by spawned jobs: model calls serialize across child processes
        # Each child holds its own full model session, so two at once could exceed the card: one GPU child at a time
        # unless the operator raises it (a card with room for two sessions).
        self.children = threading.BoundedSemaphore(max(1, int(os.environ.get("RUSHES_WORKER_GPU_CHILDREN", "1") or 1)))
        self.sessions = DeviceSessions(vram_policy, vram_probe)  # one model configuration resident at a time
        try:
            self.child_idle_s = max(0.0, float(os.environ.get("RUSHES_WORKER_CHILD_IDLE_S", "180") or 0))
        except ValueError:
            self.child_idle_s = 180.0
        self.room = Gate(lambda b: _free(self.sessions.probe(b)))
        self._warm_lock = threading.Lock()
        self._warm_children: list[WarmChild] = []
        self._closed = False
        self.inflight = threading.BoundedSemaphore(max(2, int(max_inflight)))
        self.cpu_jobs = processor_jobs()
        self.processor = threading.BoundedSemaphore(self.cpu_jobs)  # jobs for this machine's processor, beside the GPU's
        self.active: dict[str, JobControl] = {}
        from .paired_trial import Trials  # noqa: PLC0415
        from .readiness import Preparation  # noqa: PLC0415
        from .serve.hub_models import HubModels

        self.preparation = Preparation(self)
        self.preparation.audit = _log
        self.active_lock = self.preparation.lock
        self.trials = Trials(self)
        self.model_hub = HubModels(worker=self)
        self.pending_cancel: dict[str, float] = {}
        self._job_started = threading.Event()
        self._machine: str | None = None
        self.blob_lock = threading.Lock()
        self.last_request = time.monotonic()
        self.running = 0
        self.stats = {"runs": 0, "chunks": 0}
        self._pieces, self._piece_at = 0, float("-inf")  # of footage that arrive now, and when the last one had
        self._pins = _Reading()
        self._probe_lock = threading.Lock()
        self._probed: tuple[float, dict] | None = None
        self._whole: dict | None = None  # last completed check, for clients that require a full reply
        self.tidier = copies.Tidier(lambda: self.store, _log)
        if clean:  # a shared computer cleans only once it holds the folder and its port (`Sharing.start`)
            self.clean()
        self.tidier.start()
        threading.Thread(target=self._watch_leases, daemon=True, name="rushes-worker-leases").start()
        threading.Thread(target=self._reap_warm_children, daemon=True, name="rushes-worker-child-reaper").start()
        atexit.register(self.close)

    def clean(self) -> None:
        """Remove the jobs and partial uploads of an earlier run in ``root`` (never collected now), and old copies."""
        for old in self.jobs.iterdir():
            with contextlib.suppress(OSError):
                _rmtree(old)
        for part in self.blobs.glob("*.part"):
            with contextlib.suppress(OSError):  # another program holds it open: it goes later, as an abandoned upload
                part.unlink(missing_ok=True)
        self.tidier.once()

    def _running(self) -> set[str]:
        with self.active_lock:
            return set(self.active)

    def cancel_pair(self, pair_id: str | None, reason: str) -> int:
        """Cancel the jobs one pair sent (every job when ``pair_id`` is None); how many were cancelled."""
        self.trials.stop(pair_id)
        self.model_hub.stop(pair_id)
        self.preparation.cancel(pair_id, keep=pair_id is None)
        with self.active_lock:
            jids = [j for j, owner in self.owners.items() if pair_id is None or owner == pair_id]
            jids += [j for j in self.active if pair_id is None and j not in jids]
        return sum(self.cancel_job(j, reason) for j in jids)

    # ---- engines
    def engines(self) -> dict[str, Any]:
        try:
            return worker_engines(self.engine_ids)
        except Exception as e:  # noqa: BLE001
            _log(f"loading engines: {type(e).__name__}: {e}")
            return {}

    def _probe_engines(self) -> None:
        """Publish the engines first. Keep the previous full answer until the device check ends."""
        with self._probe_lock:
            now = time.monotonic()
            if self._probed is not None and now - self._probed[0] <= PROBE_S:
                return
            from . import filters, hardware  # noqa: PLC0415

            filters.sync()  # added or removed in the studio since this process started
            info = {}
            for eid, eng in self.engines().items():
                info[eid] = {"version": eng.manifest.version, "backends": [b for b in eng.manifest.backends if eng.probe(b)]}
            mem = self._device_memory(sorted({b for e in info.values() for b in e["backends"] if b != "cpu"}))
            from .engines.ports import compiled_material, remote_engine_cache_material  # noqa: PLC0415

            for eid, eng in self.engines().items():
                materials = {}
                for backend in info[eid]["backends"]:
                    with hardware.assume_device_memory(backend, mem.get(backend)):
                        material = {**remote_engine_cache_material(eng, backend), **compiled_material(eng)}
                    if material:
                        materials[backend] = material
                if materials:
                    info[eid]["cache_material"] = materials
            from . import devices  # noqa: PLC0415

            if self._probed is not None:
                self._machine = None
            answer = {"engines": info, "device_memory_gb": mem, "machine": self._machine or "", "checking": ["devices"]}
            self._probed = (time.monotonic(), answer)
            try:
                answer["machine"] = self.machine()
                caps = hardware.detect(probe_encoders=False)
                components = devices.worker_components(list(mem), caps)
                checking = ["devices"] if caps.get("not_known") else []
                if not any(b != "cpu" for eid in filters.ENGINES for b in (info.get(eid) or {}).get("backends", ())):
                    with contextlib.suppress(Exception):  # only a hint
                        answer["graphics_filters"] = filters.lacking(caps.get("gpus", {}))
            except Exception as e:  # noqa: BLE001 - missing hardware details must not prevent work
                _log(f"naming the devices: {type(e).__name__}: {e}")
                components, checking = [], ["devices"]
            answer.update(components=components, checking=checking)
            self._whole = answer

    def health(self, wait_s: float | None = None) -> dict:
        """A shared computer never waits on its graphics check, even on the first request."""
        seen = self._probed
        if wait_s is None and self.pairing is None:
            self._probe_engines()
        elif seen is None or time.monotonic() - seen[0] > PROBE_S:
            if not self._probe_lock.locked():
                threading.Thread(target=self._probe_engines, daemon=True, name="rushes-probe").start()
            end = time.monotonic() + (0 if self.pairing is not None else wait_s or 0)
            while self._probed is seen and time.monotonic() < end:
                time.sleep(0.02)
        from . import workers  # noqa: PLC0415

        current = self._probed
        if wait_s is None and self._whole is not None:
            probed = self._whole
        elif current is not None and time.monotonic() - current[0] <= PROBE_S:
            probed = current[1]
        else:
            probed = {
                "engines": {},
                "device_memory_gb": {},
                "machine": (self._machine or "") if current is None else "",
                "checking": ["engines", "devices"],
            }
        machine, checking = probed["machine"], probed["checking"]
        offered = probed["engines"]
        if self.pairing is not None and offered:
            engines = self._pins.get(offered, lambda: self._models(offered))
            if not engines:
                engines, checking = offered, [*checking, "models"]
        else:
            engines = self._models(offered)
        return {
            "rushes_worker": PROTOCOL,
            "rushes_worker_minor": PROTOCOL_MINOR,
            "version": __version__,
            "busy": self.busy_check() or self.trials.busy() or self.model_hub.busy(),
            "machine": machine,
            "computer": workers.local_name(machine),
            "components": probed.get("components", []),
            "checking": checking,
            "graphics_filters": probed.get("graphics_filters", ""),
            "engines": engines,
            "device_memory_gb": probed["device_memory_gb"],
            "cpu_jobs": self.cpu_jobs,
        }

    def _models(self, offered: dict) -> dict:
        # A model can be installed or removed while the runtime probes are cached. Reuse content
        # checks only for unchanged files. Keep the cached probe untouched during concurrent calls.
        from .engines.ports import manifest_models  # noqa: PLC0415
        from .speech_files import MODEL_REVISIONS

        engines = dict(offered)
        for eid, eng in self.engines().items() if engines else ():
            declared = tuple(MODEL_REVISIONS) if eid == model_pin.ASR else manifest_models(eng.manifest)
            if declared and eid in engines:
                pins = model_pin.installed(eid, declared)
                engines[eid] = dict(engines[eid], models=list(pins), model_digests=pins)
        return engines

    def _device_memory(self, backends: list[str]) -> dict[str, float | None]:
        """Total GPU memory per offered GPU backend (None: unknown), so a client resolves ``model = "auto"`` for this
        machine's GPU, not its own, before the request and its cache key exist."""
        if self.device_memory is None:
            from .hardware import gpu_vram_gb  # noqa: PLC0415

            self.device_memory = gpu_vram_gb
        out: dict[str, float | None] = {}
        for b in backends:
            try:
                gb = self.device_memory(b)
            except Exception:  # noqa: BLE001 - unknown memory is a valid answer
                gb = None
            out[b] = round(float(gb), 2) if isinstance(gb, (int, float)) and gb > 0 else None
        return out

    def machine(self) -> str:
        """The GPU's marketing name for ``rushes bench`` labels (never a host name); empty when it cannot be read."""
        if self._machine is None:
            self._machine = self._read_machine()
        return self._machine

    @staticmethod
    def _read_machine() -> str:
        from . import hardware  # noqa: PLC0415

        name = hardware._cmd(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"]).strip()
        return name.splitlines()[0].strip() if name else ""

    # ---- blobs
    def blob(self, sha: str) -> Path:
        return self.blobs / sha

    @contextlib.contextmanager
    def taking_piece(self) -> Iterator[None]:
        with self.active_lock:
            self._pieces += 1
        try:
            yield
        finally:
            with self.active_lock:
                self._pieces -= 1
                self._piece_at = time.monotonic()

    def receiving(self) -> bool:
        """Footage arrives from another device: a piece now, or one a moment ago with the next one or its job on the way."""
        with self.active_lock:
            return self._pieces > 0 or time.monotonic() - self._piece_at < PIECE_AFTER_S

    def put_chunk(self, sha: str, offset: int, data: bytes, final: bool) -> int:
        with self.blob_lock:
            done = self.blob(sha)
            if self.store.promise(sha):
                return done.stat().st_size
            part = self.blobs / f"{sha}.part"
            have = part.stat().st_size if part.exists() else 0
            if offset != have:
                raise EngineError("bad_input", f"upload offset {offset} but {have} bytes received so far")
            self._room(sha, have + len(data), part)
            with open(part, "ab") as f:
                f.write(data)
            self.stats["chunks"] += 1
            if not final:
                return have + len(data)
            h = hashlib.sha256()
            with open(part, "rb") as f:
                while c := f.read(1 << 20):
                    h.update(c)
            if h.hexdigest() != sha:
                part.unlink(missing_ok=True)
                raise EngineError("bad_input", "uploaded file does not match its sha256")
            with self.store.held():
                replace_shared(part, done)
                self.store.promise(sha)
                self.store.make_room(self.store.limit())
                return done.stat().st_size

    def _job_room(self) -> None:
        """Before a job writes its frames: drop kept uploads where the disk is short, and refuse a job it cannot hold."""
        with self.store.held():
            self.store.make_room(self.store.limit())
            free, keep = disk_room(self.blobs)
        if free < keep // 5:
            raise EngineError("unavailable", f"the disk of this computer is almost full ({free / 1e9:.1f} GB free)")

    def _room(self, sha: str, size: int, part: Path) -> None:
        """Make room for ``sha`` growing to ``size`` bytes: complete and partial copies together stay within the store's
        limit (the ones unused longest go first); otherwise the upload is refused."""
        cap = copies.MAX_BYTES if self.store.max_bytes is None else self.store.max_bytes
        if size > cap:
            part.unlink(missing_ok=True)
            raise EngineError("bad_input", f"file is larger than the worker's blob store (max_blob_gb = {cap / 1e9:g})")
        with self.store.held():
            limit = self.store.limit()
            more = size - (part.stat().st_size if part.exists() else 0)
            if self.store.used() + more <= limit or self.store.make_room(limit - more, for_upload=True) + more <= limit:
                return
            free, keep = disk_room(self.blobs)
        if free - more < keep:
            raise EngineError("unavailable", f"the disk of this computer is almost full ({free / 1e9:.1f} GB free)")
        if limit < cap:
            why = f"this computer keeps at most {copies.size(limit)} of sent files, as its free disk space allows"
            raise EngineError("unavailable", f"{why}: no room for this one now")
        raise EngineError(
            "unavailable", f"worker blob store full: other uploads in progress use it (max_blob_gb = {cap / 1e9:g})"
        )

    def _keep_results(self, out: Path) -> None:
        """Keep a job's result files as blobs too (a hard link each): the client's next request may name one as its
        input, and then nothing is uploaded again. Within the store's limit; a file that does not fit is left out."""
        for p in sorted(q for q in out.rglob("*") if q.is_file()):
            if p.stat().st_size > self.store.limit():
                continue
            h = hashlib.sha256()
            with open(p, "rb") as f:
                while c := f.read(1 << 20):
                    h.update(c)
            self.store.keep(h.hexdigest(), p)

    # ---- jobs
    def _watch_leases(self) -> None:
        while not self._closed or self.active:  # after `close` until the last running job has ended
            if self.active or self.pending_cancel:
                time.sleep(0.1)
            else:  # an idle worker rests until a job starts
                self._job_started.wait(1.0)
                self._job_started.clear()
            now = time.monotonic()
            with self.active_lock:
                controls = list(self.active.values())
                self.pending_cancel = {jid: until for jid, until in self.pending_cancel.items() if until > now}
            for control in controls:
                if control.expired(now):
                    control.cancel(f"lease expired: no heartbeat for {now - control.renewed:.0f} s")

    def _start_job(self, msg: dict) -> JobControl:
        jid = str(msg.get("job") or "")
        if not JOB_RE.match(jid):
            raise EngineError("protocol", "bad client job id")
        raw_lease = msg.get("lease_s")
        if isinstance(raw_lease, bool) or not isinstance(raw_lease, (int, float)):
            raise EngineError("protocol", "bad job lease")
        lease = float(raw_lease)
        if not MIN_LEASE_S <= lease <= MAX_LEASE_S:
            raise EngineError("protocol", f"job lease must be {MIN_LEASE_S:g}..{MAX_LEASE_S:g} seconds")
        control = JobControl(jid, lease)
        with self.active_lock:
            if self._closed:  # the watcher ends with the last job: nobody would end the lease of a new one
                raise EngineError("unavailable", "the worker is stopping")
            if self.model_hub.busy():
                raise EngineError("unavailable", "Installing a local model. Try again shortly.")
            if self.trials.busy():
                raise EngineError("unavailable", "Testing a local model. Try again shortly.")
            if self.preparation.job.get("state") == "downloading":
                raise EngineError("unavailable", "Downloading missing parts. Try again shortly.")
            if jid in self.active:
                raise EngineError("protocol", "job id is already running")
            self.active[jid] = control
            if self.pending_cancel.pop(jid, None) is not None:
                control.cancel("client request")
        self._job_started.set()
        return control

    def _finish_job(self, control: JobControl) -> None:
        with self.active_lock:
            if self.active.get(control.jid) is control:
                self.active.pop(control.jid, None)

    def heartbeat_job(self, jid: str) -> bool:
        with self.active_lock:
            control = self.active.get(jid)
        if control is None:
            return False
        control.renew()
        return True

    def cancel_job(self, jid: str, reason: str = "client request") -> bool:
        """Cancel a live job, or remember an early cancel that raced its run thread; False means result cleanup."""
        with self.active_lock:
            control = self.active.get(jid)
            if control is None and not (self.jobs / jid).exists():
                self.pending_cancel[jid] = time.monotonic() + MAX_LEASE_S
        if control is None:
            return False
        control.cancel(reason)
        return True

    @staticmethod
    def _isolation_enabled(backend: str) -> bool:
        return backend != "cpu" and os.environ.get("RUSHES_WORKER_ISOLATE", "1").strip().lower() not in {
            "0",
            "false",
            "no",
            "off",
        }

    def _isolated_run(self, *args: Any, must_fit: bool = False) -> Any:
        """`_isolated_run_child` once a GPU-child slot is free (waiting jobs stay cancellable)."""
        control: JobControl = args[6]
        while not self.children.acquire(timeout=0.25):
            control.check()
        try:
            with reservations.worker(args[2]) as claim:
                return self._isolated_run_child(*args, must_fit=must_fit, claim=claim)
        finally:
            self.children.release()

    def _warm_key(self, eid: str, backend: str, params: dict[str, Any]) -> tuple:
        return (tuple(self.engine_ids or ()), eid, backend, json.dumps(params, sort_keys=True, default=str))

    def _new_warm_child(self, key: tuple, eid: str, backend: str, params: dict[str, Any]) -> WarmChild:
        if self._closed:  # a queued job after `close` (sharing off, a removed pair) starts no new GPU process
            raise EngineError("unavailable", "the worker is stopping")
        parent, child_conn = self.mp.Pipe(duplex=True)
        cancel = self.mp.Event()
        stderr_path = self.root / f"child-stderr-{time.monotonic_ns()}-{threading.get_ident()}.txt"
        process = self.mp.Process(
            target=_run_engine_child_loop,
            args=(child_conn, cancel, self.gpu, self.engine_ids, eid, backend, params, stderr_path, self.gpu_runtime),
            name=f"rushes-{eid.replace('/', '-')}",
        )
        with procs.installed_modules_only():
            process.start()
        child_conn.close()
        return WarmChild(process, parent, cancel, key, backend, stderr_path, time.monotonic(), busy=True)

    def _stop_warm_child(self, child: WarmChild, *, graceful: bool = True) -> None:
        """Remove and end a child; return only after its process (and therefore its GPU allocations) is gone."""
        with self._warm_lock:
            with contextlib.suppress(ValueError):
                self._warm_children.remove(child)
        process = child.process
        if graceful and process.is_alive():
            with contextlib.suppress(Exception):
                child.conn.send(("stop",))
            process.join(2)
        if process.is_alive():
            process.terminate()
            process.join(STOP_JOIN_S)
        if process.is_alive():
            process.kill()
            process.join(STOP_JOIN_S)
        with contextlib.suppress(Exception):
            child.conn.close()
        with contextlib.suppress(Exception):
            process.close()
        child.stderr_path.unlink(missing_ok=True)
        with self._warm_lock:
            same_key_resident = any(item.key == child.key and item.process.is_alive() for item in self._warm_children)
        with self.sessions.cv:
            if not self.sessions.users and self.sessions.key == child.key[1:] and not same_key_resident:
                self.sessions.key = None
                self.sessions.cv.notify_all()

    def _others_hold_memory(self) -> bool:
        """Another job's process holds GPU memory now. Idle ones are ended first."""
        with self._warm_lock:
            idle = [child for child in self._warm_children if not child.busy]
        for child in idle:
            self._stop_warm_child(child)
        with self._warm_lock:
            return any(child.process.is_alive() for child in self._warm_children)

    def _take_warm_child(
        self, key: tuple, eid: str, backend: str, params: dict[str, Any], admit: Callable[[], str | None] = lambda: None
    ) -> tuple[WarmChild, bool]:
        """A child for the job; ``admit`` is asked before a new one starts, with the idle ones already ended."""
        now = time.monotonic()
        retire: list[WarmChild] = []
        chosen: WarmChild | None = None
        with self._warm_lock:
            for child in list(self._warm_children):
                expired = self.child_idle_s > 0 and now - child.last_used >= self.child_idle_s
                if not child.busy and (not child.process.is_alive() or expired):
                    self._warm_children.remove(child)
                    retire.append(child)
            if self.child_idle_s > 0:
                chosen = next(
                    (child for child in self._warm_children if not child.busy and child.key == key and child.process.is_alive()),
                    None,
                )
            if chosen is not None:
                chosen.busy = True
                chosen.cancel.clear()
            else:
                # A new configuration never overlaps an idle old one: end it and free its device allocations first.
                for child in list(self._warm_children):
                    if not child.busy and child.key != key:
                        self._warm_children.remove(child)
                        retire.append(child)
        for child in retire:
            self._stop_warm_child(child)
        if chosen is not None:
            return chosen, True
        if why := admit():
            raise EngineError("oom", f"{eid}: {why}")
        child = self._new_warm_child(key, eid, backend, params)
        with self._warm_lock:
            closed = self._closed
            if not closed:
                self._warm_children.append(child)
        if closed:  # closed while it started: it never takes the job
            self._stop_warm_child(child, graceful=False)
            raise EngineError("unavailable", "the worker is stopping")
        return child, False

    def _release_warm_child(self, child: WarmChild) -> None:
        with self._warm_lock:
            child.last_used = time.monotonic()
            child.busy = False

    def _repair_infer_lock(self) -> None:
        """Recover the process-shared inference gate when its owning child died while holding it."""
        with self._warm_lock:
            another_running = any(child.busy and child.process.is_alive() for child in self._warm_children)
        if not another_running and self.gpu.locked():
            with contextlib.suppress(ValueError):
                self.gpu.release()

    def _reap_warm_children(self) -> None:
        while not self._closed:
            time.sleep(1.0)
            if self.child_idle_s <= 0:
                continue
            now = time.monotonic()
            with self._warm_lock:
                expired = [
                    child for child in self._warm_children if not child.busy and now - child.last_used >= self.child_idle_s
                ]
                for child in expired:
                    self._warm_children.remove(child)
            for child in expired:
                self._stop_warm_child(child)

    def _isolated_run_child(  # noqa: PLR0913
        self,
        eid: str,
        req: Any,
        backend: str,
        params: dict[str, Any],
        out: Path,
        threads: int,
        control: JobControl,
        emit: Callable[[dict], None],
        job_log: Callable[[object], None],
        job_warn: Callable[[object], None],
        job_diagnostics: Callable[[dict], None],
        vram: dict,
        claim: Claim,
        provider_retry: bool = False,
        must_fit: bool = False,
    ) -> Any:
        """Run one GPU job in a reusable isolated child while watching cancellation and VRAM."""
        key = self._warm_key(eid, backend, params)

        need = need_mib_of(eid, params, backend) or model_pin.allowance_mib(eid, req, backend)

        def admit(warm: bool = False) -> str | None:
            return self.room.admit(
                need,
                backend,
                others=(lambda: False) if warm else self._others_hold_memory,
                must_fit=must_fit and not warm,
                check=control.check,
                log=job_log,
                claim=claim,
            )

        child, reused = self._take_warm_child(key, eid, backend, params, admit)
        if reused:  # The selected child already holds memory. Check competing loads before sending more work.
            try:
                admit(warm=True)
            except BaseException:
                self._release_warm_child(child)
                raise
        claim.pid = child.process.pid
        parent, cancelled, process = child.conn, child.cancel, child.process
        before = self.sessions.probe(backend)
        vram["before"] = before
        vram["child_peak"] = before
        vram["reused"] = reused
        result: Any = None
        error: dict[str, Any] | None = None
        max_frames = 0
        cancel_at: float | None = None
        t_job = time.monotonic()
        stderr_at = child.stderr_path.stat().st_size if child.stderr_path.exists() else 0
        try:
            with contextlib.suppress(BrokenPipeError, OSError):  # it died while idle: the loop below reports its exit
                parent.send(("job", req, out, threads))
            while result is None and error is None and (process.is_alive() or _pending(parent)):
                if control.event.is_set():
                    cancelled.set()
                    cancel_at = cancel_at or time.monotonic()
                    if time.monotonic() - cancel_at >= CANCEL_GRACE_S and process.is_alive():
                        process.terminate()
                sample = self.sessions.probe(backend)
                peak = vram.get("child_peak")
                if sample and (not peak or sample.get("used_mib", -1) > peak.get("used_mib", -1)):
                    vram["child_peak"] = sample
                try:
                    ready = parent.poll(0.05)
                except (BrokenPipeError, EOFError, OSError):  # Windows: the child closed its end; drain what is buffered
                    ready = False
                    if not process.is_alive():
                        break
                    time.sleep(0.05)
                if not ready:
                    continue
                try:
                    kind, value = parent.recv()
                except (EOFError, BrokenPipeError, OSError):
                    break
                if "first_message_s" not in vram:
                    vram["first_message_s"] = round(time.monotonic() - t_job, 2)
                if kind == "log" and "first_batch_s" not in vram and " batch " in str(value):
                    vram["first_batch_s"] = round(time.monotonic() - t_job, 2)
                if kind == "log":
                    job_log(value)
                elif kind == "warning":
                    job_warn(value)
                elif kind == "diagnostics":
                    job_diagnostics(value)
                elif kind == "event":
                    if isinstance(value, dict) and isinstance(value.get("frames"), int):
                        max_frames = max(max_frames, value["frames"])
                    emit(value)
                elif kind == "result":
                    result = value
                elif kind == "error":
                    error = value
        except BaseException:
            self._stop_warm_child(child, graceful=False)
            self._repair_infer_lock()
            vram["child_reusable"] = False
            raise
        if result is None and error is None:
            # The exit code tells a crash from too little memory; a busy machine needs a while. A cancel ends the wait.
            until = time.monotonic() + CRASH_EXIT_WAIT_S
            while process.is_alive() and not control.event.is_set() and time.monotonic() < until:
                process.join(0.2)
        if not process.is_alive():
            process.join()
        exitcode = process.exitcode
        crash_tail = ""
        if result is None:
            with contextlib.suppress(Exception):
                with open(child.stderr_path, "rb") as stderr:
                    stderr.seek(stderr_at)
                    crash_tail = stderr.read().decode(errors="replace").strip()[-600:]
        after_job = self.sessions.probe(backend)
        vram["after_job"] = after_job
        reusable = (
            process.is_alive()
            and (result is not None or error is not None)
            and not control.event.is_set()
            and (error or {}).get("kind") != "oom"
            and not (error or {}).get("provider_creation_failed")
            and self.child_idle_s > 0
            and self.sessions.policy.keep_warm != "none"
            and (_free(after_job) is None or _free(after_job) >= self.sessions.policy.headroom_mib)
        )
        if reusable:
            self._release_warm_child(child)
        else:
            self._stop_warm_child(child, graceful=process.is_alive() and not control.event.is_set())
            if result is None or control.event.is_set():
                self._repair_infer_lock()
        vram["child_reusable"] = reusable
        vram["after_exit"] = self.sessions.probe(backend)
        vram["child_total_s"] = round(time.monotonic() - t_job, 2)
        job_log(
            f"child startup: {'warm child reused' if reused else 'spawned child'}, first message "
            f"{vram.get('first_message_s', '-')} s, first batch {vram.get('first_batch_s', '-')} s, "
            f"job {vram['child_total_s']} s"
        )
        if control.event.is_set():
            raise EngineError("failed", f"remote job cancelled ({control.reason or 'client request'})")
        if error is not None:
            message = error.get("message", f"{eid} child failed")
            if error.get("provider_creation_failed"):
                provider_error = ProviderCreationError(error.get("kind", "unavailable"), message)
                if not provider_retry:
                    control.check()
                    job_log(f"model provider creation failed ({message}); retrying once in a fresh child")
                    job_diagnostics({"provider_retry": {"attempt": 2, "reason": str(message)[:300]}})
                    _rmtree(out)
                    out.mkdir()

                    def retry_emit(value: dict) -> None:
                        frames = value.get("frames") if isinstance(value, dict) else None
                        if not isinstance(frames, int) or frames > max_frames:
                            emit(value)

                    return self._isolated_run_child(
                        eid,
                        req,
                        backend,
                        params,
                        out,
                        threads,
                        control,
                        retry_emit,
                        job_log,
                        job_warn,
                        job_diagnostics,
                        vram,
                        claim=claim,
                        provider_retry=True,
                        must_fit=must_fit,
                    )
                job_log(f"model provider creation failed again ({message})")
                raise provider_error
            raise EngineError(error.get("kind", "failed"), message)
        if result is None:
            code = exitcode
            kind = "oom" if code in (-9, 9, 137, -1073741801, -1073741676, -1073740791) else "failed"
            raise EngineError(
                kind,
                f"{eid} worker child exited with code {code} without a result"
                + (f"; stderr: {crash_tail}" if crash_tail else ""),
            )
        return result

    def run(
        self,
        msg: dict,
        emit: Callable[[dict], None],
        started: Callable[[JobControl], None] | None = None,
    ) -> dict:
        """Run one job; returns the result line. ``emit`` sends log lines while it runs."""
        serving = SERVING.set(True)
        try:
            from . import versions

            with versions.job():
                return self._run(msg, emit, started)
        finally:
            SERVING.reset(serving)

    def _run(self, msg: dict, emit: Callable[[dict], None], started: Callable[[JobControl], None] | None) -> dict:
        if msg.get("rushes_worker") != PROTOCOL:
            raise EngineError(
                "protocol",
                f"client speaks protocol {msg.get('rushes_worker')!r}; this worker needs protocol {PROTOCOL}: "
                "update Rushes on the client machine",
            )
        control = self._start_job(msg)
        job = self.jobs / control.jid
        used: set[str] = set()
        try:
            if started is not None:
                started(control)
            eid, backend = str(msg.get("engine") or ""), str(msg.get("backend") or "")
            eng = self.engines().get(eid)
            if eng is None:
                raise EngineError("unavailable", f"this worker does not offer {eid or 'that engine'}")
            if not engine_matches(eng.manifest, msg):
                if self.pairing:
                    raise EngineError("unavailable", ENGINE_UPDATE)
                raise EngineError(
                    "unavailable",
                    f"worker {eid} version {eng.manifest.version}, client {msg.get('version')}: update the worker",
                )
            if not eng.probe(backend):
                raise EngineError("unavailable", f"{eid}: backend {backend!r} is not available on this worker")
            reason = self.busy_check()
            if reason:
                raise _busy(reason)
            control.check()
            self.store.sweep(self.job_ttl_s)
            if job.exists():
                raise EngineError("protocol", "job folder already exists")
            inputs, out = job / "in", job / "out"
            inputs.mkdir(parents=True)
            out.mkdir()

            def path_for(kind: str, ref: dict) -> Path:
                sha = str(ref.get("$blob") or "")
                if kind != "$blob" or not SHA_RE.match(sha) or not self.store.promise(sha):
                    raise _missing()
                used.add(sha)
                try:
                    return input_file(sha, ref)
                except FileNotFoundError:  # an upload that fitted no other way took its place just now
                    raise _missing() from None

            def input_file(sha: str, ref: dict) -> Path:
                with self.blob(sha).open("rb") as fh:
                    if fh.read(256).lstrip(b"\xef\xbb\xbf \t\r\n").lower().startswith(PLAYLIST_HEADS):
                        raise EngineError("bad_input", "a playlist cannot be sent to a worker: it names other files")
                name = safe_relpath(str(ref.get("name") or "input")).name
                dst = inputs / sha[:12] / name
                dst.parent.mkdir(exist_ok=True)
                if not dst.exists() and not self.store.link(sha, dst):
                    shutil.copy2(self.blob(sha), dst)
                return dst

            req = decode_value(msg.get("req"), path_for, self.type_prefixes, request_types(eng))
            self._job_room()  # the job holds its inputs by now
            raw_params = msg.get("params")
            params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
            self._check_params(eid, eng, params)
            from .compute import thread_count  # noqa: PLC0415
            from .engines.matte import MatteLowBatchReq, MatteLowBatchRes, MatteLowReq  # noqa: PLC0415

            split = isinstance(req, (MatteLowReq, MatteLowBatchReq))
            isolated = self._isolation_enabled(backend)
            on_processor = backend == "cpu" and bool(getattr(eng, "processor", False))

            def job_log(line: object) -> None:
                text = str(line)[:500]
                _log(f"job {control.jid[:8]} {eid}: {text}")
                emit({"log": text})

            def job_warn(line: object) -> None:
                """A warning for the client's run events (protocol 3 minor addition: older clients skip the line)."""
                text = str(line)[:500]
                _log(f"job {control.jid[:8]} {eid}: WARNING: {text}")
                emit({"warning": text})

            def job_diagnostics(found: dict) -> None:
                """What actually ran (the inference batch widths): an optional line older clients skip."""
                emit({"diagnostics": found})

            ctx = EngineCtx(
                backend=backend,
                scratch=out,
                params=params,
                log=job_log,
                threads=max(1, thread_count() // self.cpu_jobs) if on_processor else thread_count(),
                infer_lock=self.gpu if split else None,
                cancelled=control.event.is_set,
                warn=job_warn,
                diagnostics=job_diagnostics,
            )
            session_key = (eid, backend, json.dumps(params, sort_keys=True, default=str))
            need_mib = 0.0 if backend == "cpu" else float(getattr(eng.manifest, "mem_gb", 0.0) or 0.0) * 1024
            must_fit = isolated and (msg.get("must_fit") is True or "model_pin" in msg)
            with self._warm_lock:
                queued = any(child.busy for child in self._warm_children)  # else `admit` reads the memory as it is now
            if "model_pin" in msg:
                need_mib = need_mib_of(eid, params, backend) or model_pin.allowance_mib(eid, req, backend)
            if must_fit and queued and (why := self.room.hopeless(need_mib_of(eid, params, backend) or need_mib, backend)):
                raise EngineError("oom", f"{eid}: {why}")  # said now, not after its turn in the queue
            vram: dict = {}
            hold = self.sessions.hold(
                session_key, control, job_log, backend=backend, need_mib=need_mib, report=vram, isolated=isolated
            )
            slot: contextlib.AbstractContextManager = self.inflight
            if on_processor:  # it loads no model and touches no GPU: it neither waits for the GPU's jobs nor holds them up
                hold, slot = contextlib.nullcontext(), self.processor
            try:
                with slot, self.keep_awake(), hold:
                    control.check()
                    gate = contextlib.nullcontext() if split or isolated or on_processor else self.gpu
                    _log(f"job {control.jid[:8]} {eid} on {backend} starts; GPU {_gpu_memory() or 'unknown'}")
                    with gate:
                        reason = self.busy_check()  # again after this request has reached its bounded execution slot
                        if reason:
                            raise _busy(reason)
                        pin = model_pin.verify(eng, req, params, backend, msg["model_pin"]) if "model_pin" in msg else None
                        if pin and not isolated and (free := _free(self.sessions.probe(backend))) is not None and free < need_mib:
                            raise EngineError("oom", "There is too little free graphics memory for the selected model.")
                        self.stats["runs"] += 1
                        t0 = time.monotonic()
                        try:
                            if isolated:
                                res = self._isolated_run(
                                    eid,
                                    req,
                                    backend,
                                    params,
                                    out,
                                    ctx.threads,
                                    control,
                                    emit,
                                    job_log,
                                    job_warn,
                                    job_diagnostics,
                                    vram,
                                    must_fit=must_fit,
                                )
                            else:
                                with relay(emit):
                                    if isinstance(req, MatteLowBatchReq) and not getattr(eng, "remote_batch", False):
                                        results = []
                                        for i, item in enumerate(req.requests):
                                            control.check()
                                            sub = out / f"batch-{i}"
                                            sub.mkdir()
                                            subctx = EngineCtx(
                                                backend,
                                                sub,
                                                params,
                                                ctx.log,
                                                threads=ctx.threads,
                                                infer_lock=self.gpu,
                                                cancelled=control.event.is_set,
                                                warn=job_warn,
                                                diagnostics=job_diagnostics,
                                            )
                                            results.append(eng.run(item, subctx))
                                        res = MatteLowBatchRes(results)
                                    else:
                                        res = eng.run(req, ctx)
                        except EngineError:
                            raise
                        except MemoryError as e:
                            raise EngineError("oom", f"{eid} ran out of memory on the worker") from e
                        except Exception as e:  # noqa: BLE001 - reported to the client, which decides
                            raise EngineError("failed", f"{eid} on the worker's {backend}: {type(e).__name__}: {e}") from e
                        control.check()
                        job_log(f"{eid} on {backend}: {time.monotonic() - t0:.2f} s; GPU {_gpu_memory() or 'unknown'}")
            finally:
                if "after_load" in vram:  # the job reached the device: say what it held and what is left
                    job_log(vram_line(vram))
                    emit({"diagnostics": {"vram": vram}})
            wire = encode_value(res, {}, files_root=out)
            if getattr(eng, "keep_results", False):
                self._keep_results(out)
            _rmtree(inputs)
            return {"ok": True, "job": control.jid, "res": wire, "vram": vram, "model_pin": pin}
        except BaseException as e:
            with contextlib.suppress(OSError):
                _rmtree(job)
            if control.event.is_set() and isinstance(e, EngineError):  # the engine only saw a flag: say who and why
                raise EngineError("failed", f"worker ended the job: {control.reason or 'client request'}") from e
            raise
        finally:
            with contextlib.suppress(OSError):
                for sha in used:  # the next piece of the same edit needs it: its days count from here
                    self.store.promise(sha)
            self._finish_job(control)

    @staticmethod
    def _check_params(eid: str, eng: Any, params: dict) -> None:
        """The engine's own params schema decides, as `select.check_params` does on the client: an unknown key or a bad
        value is ``bad_input`` before anything runs (an authenticated client is still not trusted with the engine)."""
        import jsonschema  # noqa: PLC0415

        schema = eng.manifest.params_schema or {"type": "object"}
        errs = sorted(jsonschema.Draft202012Validator(schema).iter_errors(params), key=str)
        if errs:
            e = errs[0]
            where = ".".join(str(x) for x in e.absolute_path)
            raise EngineError("bad_input", f"{eid}: params{'.' + where if where else ''}: {e.message}")

    def job_file(self, jid: str, rel: str) -> Path:
        if not JOB_RE.match(jid):
            raise EngineError("bad_input", "bad job id")
        p = (self.jobs / jid / "out").joinpath(*safe_relpath(rel).parts)
        if not p.is_file():
            raise EngineError("bad_input", "no such file")
        return p

    def delete_job(self, jid: str) -> None:
        if JOB_RE.match(jid):
            with contextlib.suppress(OSError):
                _rmtree(self.jobs / jid)

    # ---- lifecycle
    def close(self) -> None:
        """End every isolated child so none can outlive the worker."""
        self.tidier.stop()
        self.trials.stop()
        self.model_hub.stop()
        self.preparation.cancel(keep=True)
        with self._warm_lock:
            if self._closed:
                return
            with self.active_lock:  # so that every job is there before the watcher asks whether one still runs
                self._closed = True
            children = list(self._warm_children)
        for child in children:
            self._stop_warm_child(child, graceful=not child.busy)
        with self.sessions.cv:
            self.sessions.key = None
            self.sessions.cv.notify_all()

    def serve(self, server: ThreadingHTTPServer) -> None:
        """Serve until stopped, or until ``idle_exit_s`` passes without a request (and no job is running)."""
        if self.idle_exit_s > 0:

            def idle() -> None:
                while True:
                    time.sleep(min(5.0, self.idle_exit_s / 3))
                    if self.running == 0 and time.monotonic() - self.last_request > self.idle_exit_s:
                        _log(f"idle for {self.idle_exit_s:g} s; exiting")
                        server.shutdown()
                        return

            threading.Thread(target=idle, daemon=True).start()
        try:
            server.serve_forever()
        finally:
            server.server_close()
            self.close()


def _stream_run(worker: Worker, msg: dict, write: Callable[[dict], None]) -> None:
    """Run one request and stream its objects; ``write`` raises ``OSError`` when the HTTP client disconnects."""
    lines: queue.Queue[dict | None] = queue.Queue()
    result: list[dict] = []
    controls: list[JobControl] = []
    from .utilization import CpuSampler, snapshot  # noqa: PLC0415

    sampler = CpuSampler()
    sampler_enabled = True

    def utilization_sample() -> dict | None:
        nonlocal sampler_enabled
        if not sampler_enabled:
            return None
        try:
            return snapshot(sampler)
        except Exception as e:  # noqa: BLE001 - optional diagnostics never fail a worker job
            sampler_enabled = False
            _log(f"utilization sampling disabled ({type(e).__name__}: {e})")
            return None

    def work() -> None:
        try:
            result.append(worker.run(msg, lines.put, controls.append))
        except EngineError as e:
            err = {"kind": e.kind, "message": e.message, "fix": e.fix}
            if isinstance(e, ProviderCreationError):
                err["provider_creation_failed"] = True  # optional field: the client may ask again after a pause
            if getattr(e, "own_work", False):
                err |= {"busy": True, "own_work": True, "retry_after": OWN_EDIT_S}
            if getattr(e, "missing_input", False):
                err["missing_input"] = True  # optional field: the client sends its files again
            if controls and controls[0].event.is_set() and controls[0].reason.startswith("lease expired"):
                err["lease_expired"] = True  # optional field: the client may re-lease (older clients ignore it)
            result.append({"ok": False, "error": err})
        except Exception as e:  # noqa: BLE001
            result.append({"ok": False, "error": {"kind": "failed", "message": f"{type(e).__name__}: {e}"}})
        finally:
            lines.put(None)

    threading.Thread(target=work, daemon=True).start()
    sampled = time.monotonic()
    try:
        while True:
            # by the clock, not only when the job is silent: silence is mostly the GPU waiting, so a busy one read as idle
            if time.monotonic() - sampled >= STREAM_HEARTBEAT_S and (sample := utilization_sample()) is not None:
                sampled = time.monotonic()
                write({"utilization": sample})
            try:
                item = lines.get(timeout=STREAM_HEARTBEAT_S)
            except queue.Empty:
                sample = utilization_sample()
                sampled = time.monotonic()
                item = {"utilization": sample or {}}
            worker.last_request = time.monotonic()
            if item is None:
                break
            write(item)
        if (sample := utilization_sample()) is not None:
            result[0]["utilization"] = sample
        write(result[0])
    except OSError:
        _log("client went away during a run")
        jid = controls[0].jid if controls else str(msg.get("job") or "")
        if JOB_RE.match(jid):
            worker.cancel_job(jid, "client disconnected")


def make_server(worker: Worker, host: str, port: int, tls: ssl.SSLContext | None = None) -> ThreadingHTTPServer:
    """The worker behind HTTP, or HTTPS with ``tls`` (a shared computer: `rushes.lan.server_context`). The TLS
    handshake happens in the request's own thread, so a client that never finishes it holds up no other."""

    shared = worker.pairing is not None
    sampling = _Reading()

    class Handler(BaseHTTPRequestHandler):
        server_version = "rushes-worker"
        timeout = UNAUTHENTICATED_S if shared else None
        pair_id: str | None = None
        bearer = ""

        def log_message(self, format: str, *args: Any) -> None:
            line = format % args  # a stranger chooses the request line: no control codes on this terminal
            _log(self.client_address[0] + " " + "".join(c if c.isprintable() else ascii(c)[1:-1] for c in line))

        def handle_one_request(self) -> None:
            if shared:  # every request on a kept-alive connection starts unauthenticated again
                self.pair_id = None
                srv.untrust(self.connection)
                with contextlib.suppress(OSError):
                    self.connection.settimeout(UNAUTHENTICATED_S)
            super().handle_one_request()

        def _authenticated(self, pair_id: str | None) -> bool:
            if shared:
                self.pair_id = pair_id
                with contextlib.suppress(OSError):
                    self.connection.settimeout(AUTHENTICATED_S)  # for each read or write, not for the whole request
                srv.trust(self.connection, pair_id)
            return True

        def _json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _err(self, code: int, e: EngineError) -> None:
            self._json(code, {"ok": False, "error": {"kind": e.kind, "message": e.message, "fix": e.fix}})

        def _gate(self) -> bool:
            worker.last_request = time.monotonic()
            if worker.allow_ips and self.client_address[0] not in worker.allow_ips:
                self._json(403, {"ok": False, "error": {"kind": "unavailable", "message": "client not allowed"}})
                return False
            if worker.lan_only and not lan.private(self.client_address[0]):
                self._json(403, {"ok": False, "error": {"kind": "unavailable", "message": "only computers on this network"}})
                return False
            path = urllib.parse.urlsplit(self.path).path
            if path == "/v1/ping" or (worker.pairing is not None and self.command == "POST" and path in PAIR_PATHS):
                return True
            got = self.headers.get("Authorization", "")
            if hmac.compare_digest(got.encode(), f"Bearer {worker.token}".encode()):
                return self._authenticated(None)
            self.bearer = got[7:] if got.startswith("Bearer ") else ""
            if worker.pairing is not None and self.bearer:
                if pid := worker.pairing.check(self.bearer):
                    return self._authenticated(pid)
                if (self.command, path) in (("POST", HERE_PATH), ("DELETE", "/v1/pair")):
                    return True  # the token of a pair that is not finished opens these two, which look at it themselves
            self._no_token()
            return False

        def _no_token(self) -> None:
            """401; with ``paired: false`` when it is sure that the token belongs to no pair here, so that the other
            device can forget it (this device is known there by its certificate)."""
            doc: dict[str, Any] = {"ok": False, "error": {"kind": "unavailable", "message": "bad or missing token"}}
            if worker.pairing is not None and self.bearer and worker.pairing.unknown(self.bearer):
                doc["paired"] = False
            self._json(401, doc)

        def _prepare(self, body: dict | None = None, path: str = "") -> None:
            from .readiness import SAY, Full  # noqa: PLC0415

            if not self.pair_id or not worker.lan_only or not lan.private(self.client_address[0]):
                return self._err(403, EngineError("unavailable", "Pair on this network first."))
            if path == paired_hub.PATH:
                if tls is None or worker._closed or origin.guarded() or worker.pairing.check(self.bearer) != self.pair_id:
                    return self._err(403, EngineError("unavailable", "Review this download on the paired computer."))
                try:
                    data = paired_hub.request(body or {})
                    result = worker.model_hub.paired(self.pair_id, data)
                    progress = paired_hub.reply(data, result)
                except Exception:  # noqa: BLE001 - never forward a loader, account or service error
                    return self._err(400, EngineError("bad_input", "Check this model on the paired computer."))
                return self._json(200, progress)
            try:
                if body is None:
                    return self._json(200, worker.preparation.poll(self.pair_id))
                if path == "/v1/model-test":
                    return self._json(200, worker.trials.answer(self.pair_id, body))
                if path == "/v1/model-control":
                    from .serve.model_work import control_download  # noqa: PLC0415

                    control_download(worker.preparation, body, self.pair_id)
                    return self._json(200, {"ok": True})
                if set(body) != {"ids"}:
                    raise ValueError("Send only model ids.")
                if path == "/v1/prepare-models":
                    worker.preparation.request(body["ids"], self.pair_id, choices=True)
                else:
                    worker.preparation.request(body["ids"], self.pair_id)
                return self._json(200, worker.preparation.report(self.pair_id))
            except TimeoutError as e:
                return self._err(429, EngineError("unavailable", str(e)))
            except Full as e:
                return self._json(400, {"error": {"kind": "bad_input", "message": SAY["full"], "need": e.need}})
            except ValueError as e:
                return self._err(400, EngineError("bad_input", str(e)))

        def _pair(self, path: str) -> None:
            """``/v1/pair``: the client's SPAKE2 message for the worker's answer and proof; ``/v1/pair/confirm``: the
            client's proof for a token (`rushes.lan`). A code is opened only on this computer, never from here."""
            n = int(self.headers.get("Content-Length") or 0) if (self.headers.get("Content-Length") or "0").isdigit() else -1
            if n < 0 or n > 4096:
                self.close_connection = True
                return self._json(413, {"ok": False, "error": {"kind": "bad_input", "message": "request too large"}})
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return self._json(400, {"ok": False, "error": {"kind": "bad_input", "message": "body is not a JSON object"}})
            if path in MODEL_PATHS:
                return self._prepare(body, path)
            try:
                if path == HERE_PATH:
                    return self._json(200, worker.pairing.here(self.bearer, self.client_address[0], body))
                if path == OFFER_PATH:
                    if not self.pair_id:
                        return self._no_token()
                    return self._json(200, worker.pairing.ask(self.pair_id, self.client_address[0], body))
                if path == "/v1/pair":
                    try:
                        msg = bytes.fromhex(str(body.get("msg") or ""))
                    except ValueError:
                        msg = b""
                    return self._json(
                        200, {"ok": True, **worker.pairing.begin(msg, str(body.get("name") or ""), body.get("offer"))}
                    )
                address = self.client_address[0]
                made = worker.pairing.confirm(
                    str(body.get("session") or ""), str(body.get("confirm") or ""), token=body.get("token"), address=address
                )
            except lan.NotPaired:
                return self._no_token()
            except RuntimeError as e:
                return self._json(503, {"ok": False, "error": {"kind": "unavailable", "message": str(e)}})
            except lan.PairingRefused as e:
                return self._json(403, {"ok": False, "error": {"kind": "unavailable", "message": str(e)}})
            except OSError as e:
                why = f"that device could not read or write its pairs ({e.strerror or type(e).__name__})"
                return self._json(503, {"ok": False, "error": {"kind": "unavailable", "message": why}})
            _log(f"paired with {address} ({made['id']})")
            self._json(200, {"ok": True, **made})

        def _route(self) -> tuple[str, dict[str, list[str]]]:
            u = urllib.parse.urlsplit(self.path)
            return u.path, urllib.parse.parse_qs(u.query)

        def do_HEAD(self) -> None:  # noqa: N802
            if not self._gate():
                return
            path, _ = self._route()
            m = re.fullmatch(r"/v1/blobs/([0-9a-f]{64})", path)
            if m and worker.store.promise(m.group(1)):  # the client sends nothing now and counts on it
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if not self._gate():
                return
            path, query = self._route()
            if path == "/v1/ping":
                return self._json(200, {"ok": True})
            if path == "/v1/readiness" and shared:
                return self._prepare()
            if path == "/v1/health":
                partial = query.get("partial") == ["1"]
                health = worker.health(ANSWER_WAIT_S if partial else None)
                if query.get("live") == ["1"]:
                    from .devices import meter_id  # noqa: PLC0415
                    from .utilization import meters  # noqa: PLC0415

                    health["busy"] = health["busy"] or worker.running > 0
                    sample = sampling.get({}, meters)
                    backends = {b for e in health["engines"].values() for b in e.get("backends", [])}
                    health["meters"] = {b: sample.get(meter_id(b), {}) for b in backends | {"cpu"}}
                if query.get("models") == ["1"]:
                    health["local_models"] = worker.preparation.model_reading(health)
                    if health["engines"] and not health["local_models"] and "models" not in health["checking"]:
                        health["checking"] = [*health["checking"], "models"]
                    health["hub_models"] = worker.lan_only and worker.pairing is not None and not origin.guarded()
                if not partial:
                    health.pop("checking", None)
                return self._json(200, health)
            m = re.fullmatch(r"/v1/jobs/([0-9a-f]{32})/files/(.+)", path)
            if not m:
                return self._json(404, {"ok": False, "error": {"kind": "bad_input", "message": "not found"}})
            try:
                f = worker.job_file(m.group(1), urllib.parse.unquote(m.group(2)))
            except EngineError as e:
                return self._err(404, e)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(f.stat().st_size))
            self.end_headers()
            with open(f, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, 1 << 20)

        def do_PUT(self) -> None:  # noqa: N802
            if not self._gate():
                return
            path, q = self._route()
            m = re.fullmatch(r"/v1/blobs/([0-9a-f]{64})", path)
            n = int(self.headers.get("Content-Length") or 0)
            if not m or n > MAX_CHUNK:
                return self._json(400, {"ok": False, "error": {"kind": "bad_input", "message": "bad upload"}})
            try:
                with worker.taking_piece():  # the network is the longest part of it
                    data = self.rfile.read(n)
                    size = worker.put_chunk(m.group(1), int((q.get("offset") or ["0"])[0]), data, bool(q.get("final")))
            except (EngineError, ValueError) as e:
                err = e if isinstance(e, EngineError) else EngineError("bad_input", str(e))
                return self._err(400, err)
            self._json(200, {"ok": True, "size": size})

        def do_DELETE(self) -> None:  # noqa: N802
            if not self._gate():
                return
            path, _ = self._route()
            if path == "/v1/pair" and worker.pairing is not None:  # the other device ends its own pair
                try:
                    return self._json(200, {"ok": True}) if worker.pairing.drop(self.bearer) else self._no_token()
                except OSError:
                    return self._json(503, {"ok": False, "error": {"kind": "unavailable", "message": "try again later"}})
            m = re.fullmatch(r"/v1/jobs/([0-9a-f]{32})", path)
            if m:
                if not worker.cancel_job(m.group(1)):
                    worker.delete_job(m.group(1))
            self._json(200, {"ok": True})

        def do_POST(self) -> None:  # noqa: N802
            if not self._gate():
                return
            path, _ = self._route()
            if (path in PAIR_PATHS or path in MODEL_PATHS or path in (HERE_PATH, OFFER_PATH)) and worker.pairing is not None:
                return self._pair(path)
            heartbeat = re.fullmatch(r"/v1/jobs/([0-9a-f]{32})/heartbeat", path)
            if heartbeat:
                ok = worker.heartbeat_job(heartbeat.group(1))
                return self._json(200 if ok else 404, {"ok": ok})
            if path != "/v1/run":
                return self._json(404, {"ok": False, "error": {"kind": "bad_input", "message": "not found"}})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_RUN_BODY:
                self.close_connection = True  # the body is never read
                return self._json(413, {"ok": False, "error": {"kind": "bad_input", "message": "run request too large"}})
            try:
                msg = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                msg = None
            if not isinstance(msg, dict):
                return self._json(400, {"ok": False, "error": {"kind": "protocol", "message": "body is not a JSON object"}})
            jid = str(msg.get("job") or "")
            if self.pair_id is not None and JOB_RE.match(jid):
                with worker.active_lock:
                    worker.owners[jid] = self.pair_id
                if worker.pairing.check(self.bearer) != self.pair_id:  # removed while this request came in
                    worker.owners.pop(jid, None)
                    return self._json(401, {"ok": False, "error": {"kind": "unavailable", "message": "bad or missing token"}})
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            worker.running += 1
            try:

                def write(item: dict) -> None:
                    self.wfile.write((json.dumps(item) + "\n").encode())
                    self.wfile.flush()

                _stream_run(worker, msg, write)
            finally:
                worker.running -= 1
                if self.pair_id is not None:
                    with worker.active_lock:
                        worker.owners.pop(jid, None)

    srv: ThreadingHTTPServer = (_SharedServer if shared else ThreadingHTTPServer)((host, port), Handler)
    srv.daemon_threads = True
    if tls is not None:
        srv.socket = tls.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    return srv


@dataclass
class _Conn:
    address: str
    until: float | None  # when it is closed unless it shows a token (None: it has)
    pair: str | None = None


class _SharedServer(ThreadingHTTPServer):
    """A shared computer's server. A connection has `UNAUTHENTICATED_S` in all to show a token, however slowly it sends,
    and is closed otherwise. At most `MAX_CONNECTIONS` are open, `MAX_CONNECTIONS_PER_ADDRESS` from one address (more are
    closed at once); the last `RESERVED_CONNECTIONS` are only for addresses a pair has used, so a stranger cannot keep the
    paired computers out. Each connection is tagged with the pair whose token it showed, so removing a pair or switching
    sharing off closes its connections (`close_connections`). IPv6 when the address is one."""

    allow_reuse_address = os.name != "nt"  # on Windows it would let two programs listen on one port

    def __init__(self, addr: tuple[str, int], handler: Any):
        if ":" in addr[0]:
            self.address_family = socket.AF_INET6
        self._conns: dict[Any, _Conn] = {}
        self._known: dict[str, set[str]] = {}  # address -> the pairs seen there
        self._conns_lock = threading.Lock()
        self.reached = False  # another computer has connected: the only proof that this one can be reached
        super().__init__(addr, handler)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def server_close(self) -> None:
        """Close the port for good: a program this process starts at that moment holds a copy of the socket until it runs."""
        with contextlib.suppress(OSError):  # not on every system for a listener: closing is then all there is
            socket.socket.shutdown(self.socket, socket.SHUT_RDWR)  # the port itself: a listener has no encryption to end
        super().server_close()

    def verify_request(self, request: Any, client_address: Any) -> bool:
        ip = str(client_address[0])
        if not self.reached and ip != self.server_address[0] and not ipaddress.ip_address(ip.split("%")[0]).is_loopback:
            self.reached = True
        with self._conns_lock:
            room = MAX_CONNECTIONS - (0 if self._known.get(ip) else RESERVED_CONNECTIONS)
            if len(self._conns) >= room or sum(c.address == ip for c in self._conns.values()) >= MAX_CONNECTIONS_PER_ADDRESS:
                return False
            self._conns[request] = _Conn(ip, time.monotonic() + UNAUTHENTICATED_S)
        return True

    def service_actions(self) -> None:
        """Every half second (`serve_forever`): close the connections that showed no token in time."""
        now = time.monotonic()
        with self._conns_lock:
            late = [c for c, info in self._conns.items() if info.until is not None and info.until < now]
        self._cut(late)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A caller that went away or was cut is one log line, not a stack trace on this computer's screen."""
        if isinstance(e := sys.exc_info()[1], OSError):
            _log(f"{client_address[0]} connection ended ({type(e).__name__})")
        else:
            super().handle_error(request, client_address)

    @staticmethod
    def _cut(conns: list[Any]) -> None:
        """End connections from another thread. The plain socket's ``shutdown``, never `ssl.SSLSocket.shutdown`: that one
        drops the encryption first, and a handler writing at that moment would send footage unencrypted. The other side sees the end at once and nothing more is read from it;
        on Windows a handler that is waiting for data only notices when that side closes, or at its read limit."""
        for c in conns:
            with contextlib.suppress(OSError):
                socket.socket.shutdown(c, socket.SHUT_RDWR)

    def shutdown_request(self, request: Any) -> None:
        with self._conns_lock:
            self._conns.pop(request, None)
        with contextlib.suppress(OSError):
            socket.socket.shutdown(request, socket.SHUT_WR)
        self.close_request(request)

    def trust(self, conn: Any, pair_id: str | None) -> None:
        with self._conns_lock:
            if info := self._conns.get(conn):
                info.until, info.pair = None, pair_id
                if pair_id is not None:
                    self._known.setdefault(info.address, set()).add(pair_id)

    def untrust(self, conn: Any) -> None:
        """The next request on a kept-alive connection must show its token again."""
        with self._conns_lock:
            if (info := self._conns.get(conn)) and info.until is None:
                info.until = time.monotonic() + UNAUTHENTICATED_S

    def pairs_connected(self) -> set[str]:
        with self._conns_lock:
            return {c.pair for c in self._conns.values() if c.pair is not None}

    def close_connections(self, pair_id: str | None = None) -> None:
        """End the connections of one pair (every connection when None): their handlers see the socket closed."""
        with self._conns_lock:
            conns = [c for c, info in self._conns.items() if pair_id is None or info.pair == pair_id]
            for pairs in self._known.values():
                pairs.discard(pair_id or "")
        self._cut(conns)


def share_folder() -> Path:
    """Where a shared computer keeps its certificate and its pairs: ``worker/`` next to the settings."""
    from . import settings  # noqa: PLC0415

    return settings.path().with_name("worker")


def share_pairs(folder: Path | None = None) -> lan.Pairing:
    """The pairs of this computer (to list or remove one), whether sharing runs or not."""
    return lan.Pairing((folder or share_folder()) / "pairs.json", "")


SHARE_ABOUT = (
    "Devices you pair with can send footage here and run Rushes' models on this device. Your own edits come first. "
    "With discovery installed, this network also sees its GPU, memory and Rushes version."
)


def _share_host(host: str | None) -> str:
    """The address a shared computer listens on: this computer's LAN address by default; an IP address on the user's
    own network otherwise. Never every interface (0.0.0.0, ::): that would also listen on a public one."""
    host = host or lan.lan_address()
    if host is None:
        raise RuntimeError("this computer has no address on a private network to share on")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        raise RuntimeError(f"{host} is not an IP address: give this computer's address on your network") from None
    if ip.is_unspecified:
        raise RuntimeError(f"{host} would listen on every network of this computer: give its address on your network")
    if not lan.private(str(ip)):
        raise RuntimeError(f"{host} is not on a private network: Rushes shares only on your own network")
    return str(ip)


@dataclass
class Sharing:
    """This computer shared on the local network (`start`): a worker over TLS that takes pairs (`rushes.lan`) and
    answers only private addresses. A code is opened here only (`show_code`); `pairs` lists the computers paired with
    this one and `remove_pair` removes one, which also cancels that pair's jobs and closes its connections (a pair
    removed by another process, ``rushes worker pairs --remove``, within `WATCH_S`). `stop` does that for every pair,
    starts no new GPU process and closes the listener; the pairs stay until removed.

    The work folder is held with an exclusive lock and the port is bound before anything in it is cleaned, so a second
    start (the studio switch beside ``rushes worker share``) fails with a clear message and touches nothing."""

    worker: Worker
    server: ThreadingHTTPServer
    thread: threading.Thread
    url: str
    pairing: lan.Pairing
    hold: Any = None  # the work folder's lock (`rushes.cache.RunLock`)
    announcement: Any = None
    watching: threading.Event = field(default_factory=threading.Event)

    WATCH_S: typing.ClassVar[float] = 1.0

    @classmethod
    def start(
        cls,
        *,
        host: str | None = None,
        port: int = lan.SHARE_PORT,
        root: Path | None = None,
        folder: Path | None = None,
        announce: bool = True,
        show: Callable[[str], None] = lambda s: None,
        **worker_kw: Any,
    ) -> Sharing:
        """RuntimeError when there is no private address to share on, no way to make a certificate, or another worker
        holds the work folder or the port. The caller looks at the firewall first (`rushes.firewall.check`): listening
        without a rule makes Windows ask about Python. ``announce`` False keeps this computer out of Find computers.
        ``show`` gets what the person at this computer should read: the address, each code, each new pair."""
        import secrets  # noqa: PLC0415

        from .cache import RunLock  # noqa: PLC0415
        from .contract import RushesError  # noqa: PLC0415

        lan.require_pairing()
        host = _share_host(host)
        folder = folder or share_folder()
        pem, fp, note = lan.ensure_cert(folder)
        root = Path(root or copies.share_root())
        hold = RunLock(root)
        try:
            hold.__enter__()
        except RushesError:
            raise RuntimeError(
                f"this computer is already shared (another Rushes worker uses {root}): switch that one off first"
            ) from None
        try:
            pairing = lan.Pairing(folder / "pairs.json", fp)
            worker_kw.setdefault("busy_check", own_edit)
            worker = Worker(
                token=secrets.token_urlsafe(32),  # never shown: a shared computer takes pairs only
                root=root,
                pairing=pairing,
                lan_only=True,
                clean=False,
                gpu_runtime=True,
                **worker_kw,
            )
            try:
                srv = make_server(worker, host, port, lan.server_context(pem))
            except OSError as e:
                worker.close()
                raise RuntimeError(
                    f"cannot listen on {host}:{port} ({e.strerror or e}). Close any other program using port {port}."
                ) from e
            worker.clean()  # this process holds the folder and the port now
        except BaseException:
            hold.__exit__(None, None, None)
            raise
        preload_gpu_runtime()  # as `serve` does: without it sessions can quietly run on the CPU
        if note:
            pairing.forget_all()  # every client pinned the old certificate
            show(note)
        worker.preparation.keep(folder / "parts.json")  # what the owner allowed all paired devices stays
        pairing.on_code = lambda c: show(f"Pairing code: {lan.shown(c)} (for {lan.CODE_S / 60:.0f} minutes)") if c else None
        pairing.on_pair = lambda row: show(
            f"Paired with {row.get('name') or 'a device'} ({row['id']})"
            + (": you may use each other" if row.get("both") and row.get("reached") else ": it may use this device")
        )
        pairing.on_ask = lambda row: show(
            f"{row['name']} at {row['address']} asks that you may use it too. Only when its screen shows {row['number']}: "
            f"type both {row['id']}, or not {row['id']}"
        )
        shown_host = f"[{host}]" if ":" in host else host
        url = f"https://{shown_host}:{srv.server_address[1]}"
        thread = threading.Thread(target=worker.serve, args=(srv,), daemon=True, name="rushes-share")
        thread.start()
        threading.Thread(target=worker._probe_engines, daemon=True, name="rushes-probe").start()  # ready when asked
        sharing = cls(worker, srv, thread, url, pairing, hold)
        threading.Thread(target=sharing._watch, daemon=True, name="rushes-share-pairs").start()
        with contextlib.suppress(OSError):
            pairing.files.listens((host, srv.server_address[1]))
        sharing.announcement = discovery.announce(host, srv.server_address[1]) if announce else None
        show(f"Sharing this device at {url}. {SHARE_ABOUT}")
        return sharing

    @property
    def reached(self) -> bool:
        """Another computer has connected since sharing started: nothing on this computer can test that."""
        return bool(getattr(self.server, "reached", False))

    def show_code(self) -> str:
        """Open a new pairing code (the one before it closes): only the person at this computer does this."""
        return self.pairing.open()

    def pairs(self) -> list[dict[str, Any]]:
        return self.pairing.pairs()

    def jobs(self) -> int:
        """How many jobs of paired computers run or wait here now: closing Rushes would end them."""
        with self.worker.active_lock:
            return len(self.worker.owners)

    def receiving(self) -> bool:
        """Footage of a paired computer arrives, for a job that is not here yet."""
        return self.worker.receiving()

    def remove_pair(self, pair_id: str) -> bool:
        """Remove a pair: its token is refused from now on, its jobs here are cancelled and its connections close. The
        other device forgets it too, at once or when it is reachable (`rushes.mesh`)."""
        removed, told = self.pairing.files.forget(pair=pair_id, tell=True)
        self._end(pair_id, "that computer's pair was removed here")
        if told:
            mesh.send_notices(self.pairing.files, only=told)
        return removed

    def _end(self, pair_id: str | None, reason: str) -> None:
        self.worker.cancel_pair(pair_id, reason)
        self.server.close_connections(pair_id)  # type: ignore[attr-defined]

    def _watch(self) -> None:
        """End the work of a pair that disappeared from the pairs file (removed by another process)."""
        while not self.watching.wait(self.WATCH_S):
            with self.worker.active_lock:
                working = set(self.worker.owners.values())
                if trial := self.worker.trials.owner():
                    working.add(trial)
            working |= self.worker.model_hub.owners()
            job = self.worker.preparation.snapshot()
            if job.get("state") in ("waiting", "downloading", "paused"):
                working.add(job["pair"])
            working |= self.server.pairs_connected()  # type: ignore[attr-defined]
            if gone := working - {p["id"] for p in self.pairing.pairs()}:
                for pid in gone:
                    self._end(pid, "that computer's pair was removed here")

    def stop(self) -> None:
        """Switch sharing off: no new code, no new GPU process, every paired computer's job cancelled and its
        connection closed, then the listener closed and the work folder let go."""
        self.watching.set()
        if self.announcement is not None:
            with contextlib.suppress(Exception):
                self.announcement.close()
            self.announcement = None
        with contextlib.suppress(OSError):
            self.pairing.files.listens(None)
        self.pairing.close()
        self.worker.close()
        self._end(None, "sharing was switched off on that computer")
        self.server.shutdown()
        self.thread.join(timeout=10)
        if self.hold is not None:
            self.hold.__exit__(None, None, None)
            self.hold = None


def _torch_holds_cuda() -> bool:
    """PyTorch is installed and its lib folder has the CUDA files (older Windows builds)."""
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.find_spec("torch")
    return any(next(Path(d, "lib").glob("cublas64_*.dll"), None) for d in (spec and spec.submodule_search_locations) or ())


def preload_gpu_runtime() -> None:
    """Load CUDA/cuDNN from the NVIDIA pip wheels (``onnxruntime-gpu[cuda,cudnn]``) before any session exists.

    Without it onnxruntime lists the CUDA provider but cannot create it when the libraries are not on the system path
    (the usual case on Windows), and sessions quietly run on CPU."""
    import importlib.util  # noqa: PLC0415

    if importlib.util.find_spec("onnxruntime") is None:
        return
    import onnxruntime as ort  # noqa: PLC0415

    if "CUDAExecutionProvider" in ort.get_available_providers() and hasattr(ort, "preload_dlls"):
        try:
            # "" = the NVIDIA wheels. The default looks in PyTorch's lib folder alone once PyTorch is installed, and newer
            # Windows builds of it no longer hold the CUDA files: nothing loads, and matte runs on the CPU.
            ort.preload_dlls(**({} if _torch_holds_cuda() else {"directory": ""}))
        except Exception as e:  # noqa: BLE001 - the provider check at run time reports the real problem
            _log(f"onnxruntime.preload_dlls failed: {type(e).__name__}: {e}")


def _terminal_firewall(host: str, port: int) -> firewall.Answer | None:
    """`firewall.check` for a terminal: says what the system will ask, waits for Enter, then asks. None: do not share.
    Without a person at the terminal nothing is asked, and sharing starts whatever the firewall says."""

    def say(a: firewall.Answer) -> None:
        print("\n".join([a.text, *(f"  {s}" for s in a.steps), *([f"  {a.command}"] if a.command else [])]), flush=True)

    lan.require_pairing()
    answer = firewall.check(host, port)
    if answer.state != "open":
        say(answer)
    if not answer.stops or sys.stdin is None or not sys.stdin.isatty():
        return answer
    while answer.state == "ask":
        if sys.platform == "win32" and not answer.unread:
            print(firewall.scope(port), flush=True)
        try:
            input("Press Enter to continue, or Ctrl+C to stop: ")
        except (KeyboardInterrupt, EOFError):
            return None
        shown = answer
        answer = firewall.allow(host, port, shown.id)
        if answer.stops or (answer.state == "check" and answer.text != shown.text):
            say(answer)
        if answer.id == shown.id:
            break
    if answer.stops:
        print("Nothing is shared. To try again, run this command again.", flush=True)
    return None if answer.stops else answer


def _say_reach(name: str, ok: bool, host: str, port: int) -> None:
    """For a terminal: a paired device gets through to this one now, or no longer, and what to do about it."""
    if ok:
        return print(f"{name} reaches this device now.", flush=True)
    a = firewall.check(host, port)
    print(f"{name} gets no answer from this device. {a.text if a.state != 'open' else NOT_THE_FIREWALL}", flush=True)
    for line in (*a.steps, a.command):
        if line and a.state != "open":
            print(f"  {line}", flush=True)


NOT_THE_FIREWALL = (
    "The system's own firewall lets it in, so check that both are on the same network and that no other security program "
    "here blocks Rushes."
)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rushes.worker", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="serve engines over HTTP")
    s.add_argument("--host", default="127.0.0.1", help="address to bind (a LAN address; never a public one)")
    s.add_argument("--port", type=int, default=8792)
    s.add_argument("--token-file", required=True, help="file holding the shared token (at least 16 characters)")
    s.add_argument("--root", default=None, help="work folder (default: <user cache>/rushes/worker)")
    s.add_argument("--engines", default=None, help="comma list of engine ids to offer (default: all core engines)")
    s.add_argument("--allow-ip", action="append", default=[], help="only this client address (repeatable)")
    s.add_argument("--busy-cmd", default=None, help="command run before each job; non-zero exit = busy, refuse")
    s.add_argument("--idle-exit", type=float, default=0.0, help="exit after this many idle seconds (0 = never)")
    s.add_argument(
        "--max-blob-gb",
        type=float,
        default=None,
        help="copies of input files kept for reuse, the ones unused longest removed first (default: a quarter of the free "
        f"disk space, at most {copies.MAX_BYTES / 1e9:g}); one unused for {copies.KEEP_DAYS} days is removed in any case",
    )
    s.add_argument("--max-inflight", type=int, default=2, help="bounded concurrent requests (minimum and default 2)")
    s.add_argument(
        "--keep-warm",
        choices=KEEP_WARM,
        default=None,
        help="after a job: 'last' keeps that engine's model for the next job when headroom allows, 'none' releases it "
        "(default: RUSHES_WORKER_KEEP_WARM or last)",
    )
    s.add_argument(
        "--warm-headroom-gb",
        type=float,
        default=None,
        help="free GPU memory a kept-warm model must leave after a job, or it is released "
        f"(default: RUSHES_WORKER_WARM_HEADROOM_GB or {WARM_HEADROOM_GB:g})",
    )
    sh = sub.add_parser("share", help="let paired devices on the local network use this one (pair with a code)")
    sh.add_argument("--host", default=None, help="the address to listen on (default: this computer's LAN address)")
    sh.add_argument("--port", type=int, default=lan.SHARE_PORT)
    sh.add_argument("--root", default=None, help="work folder (default: <user cache>/rushes/worker-share)")
    a = ap.parse_args(argv)
    if a.cmd == "share":
        try:
            host = _share_host(a.host)
            answer = _terminal_firewall(host, a.port)
            if answer is None:
                return 1
            sharing = Sharing.start(
                host=host,
                port=a.port,
                root=Path(a.root) if a.root else None,
                announce=answer.announce,
                show=lambda t: print(t, flush=True),
            )
        except (RuntimeError, OSError) as e:
            print(f"rushes worker share: {e}", file=sys.stderr)
            return 1
        try:
            sharing.worker.preparation.notify = lambda line: print(line, flush=True)
            keeper = mesh.Keeper(sharing.pairing.files)
            keeper.on_reach = lambda name, ok: _say_reach(name, ok, host, a.port)
            keeper.start()
            if sharing.worker.preparation.standing():
                print("Paired devices may add missing Rushes parts without asking. Type ask to be asked each time.", flush=True)
            sharing.show_code()
            print("Press Enter for a new pairing code; Ctrl+C stops sharing.", flush=True)
            while sharing.thread.is_alive():
                if sys.stdin is None or not (line := sys.stdin.readline()):  # no terminal: keep sharing, no new codes
                    sharing.thread.join()
                    break
                action, _, key = line.strip().partition(" ")
                if action in ("both", "not"):
                    try:
                        sharing.pairing.answer(key, action == "both")
                    except lan.PairingRefused as e:
                        print(e, flush=True)
                elif action in ("allow", "no", "always", "ask", "stop"):
                    try:
                        if action == "stop":
                            sharing.worker.preparation.stop(key)
                            continue
                        if action == "ask":
                            if key:
                                raise ValueError("Type ask on its own to be asked each time.")
                            sharing.worker.preparation.allow_all(False)
                            print("Rushes will ask each time.", flush=True)
                            continue
                        sharing.worker.preparation.decide(key, action != "no", always=action == "always")
                        if action == "always":
                            print("Paired devices may now add parts without asking.", flush=True)
                    except ValueError as e:
                        print(e, flush=True)
                else:
                    sharing.show_code()
        except KeyboardInterrupt:
            sharing.stop()
            keeper.last_word()
        return 0
    try:
        policy = VramPolicy.from_env(a.keep_warm, a.warm_headroom_gb)
    except ValueError as e:
        ap.error(str(e))
    from .range_cache import user_cache_dir  # noqa: PLC0415

    root = Path(a.root) if a.root else user_cache_dir() / "worker"
    worker = Worker(
        token=Path(a.token_file).read_text(encoding="utf-8").strip(),
        root=root,
        engines=[e.strip() for e in a.engines.split(",") if e.strip()] if a.engines else None,
        busy_check=busy_from_cmd(a.busy_cmd) if a.busy_cmd else None,
        idle_exit_s=a.idle_exit,
        max_blob_gb=a.max_blob_gb,
        allow_ips=a.allow_ip,
        max_inflight=a.max_inflight,
        vram_policy=policy,
        gpu_runtime=True,
    )
    preload_gpu_runtime()
    srv = make_server(worker, a.host, a.port)
    _log(f"rushes worker {__version__} on {a.host}:{a.port}, root {root}, engines {', '.join(worker.engines()) or 'none'}")
    _log(f"keep-warm {policy.keep_warm}, headroom {policy.headroom_mib} MiB")
    worker.serve(srv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
