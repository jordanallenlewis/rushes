"""Remote workers: run an engine on another machine's GPU over HTTP (DESIGN 8.6, 8.7; docs/remote-workers.md).

A **remote worker** is ``python -m rushes.worker serve`` on a machine with a better GPU (a desktop with an NVIDIA card,
say), the same Rushes version and the engine's runtime and weights. This module is the client side: when
``RUSHES_REMOTE_URL`` is set, `wrap` puts a ``remote:<backend>`` backend (for example ``remote:cuda``) in front of an
engine's local backends. ``BoundEngine``'s normal fallback does the rest: if the worker is unreachable, busy (its owner
is gaming) or fails on its GPU, the run moves on to the local backends, CPU last, and the fallback is recorded.

The wire protocol mirrors the subprocess protocol (JSON lines, files for bulk data), over HTTP:

    GET    /v1/ping                         -> {"ok": true}                          (no token: a liveness check)
    GET    /v1/health[?partial=1]           -> {"rushes_worker": 3, "rushes_worker_minor": 0, "version", "busy", "machine",
                                                "engines": {id: {version, backends}}, "device_memory_gb": {backend: GB},
                                                "checking" (partial only): [what it still looks up: "engines", "devices", "models"]}
    HEAD   /v1/blobs/<sha256>               -> 200 if the worker has the file (it then keeps it for the next request),
                                                404 if not
    PUT    /v1/blobs/<sha256>?offset=N[&final=1]  body = the next chunk; final checks the sha256
    POST   /v1/run   {"rushes_worker": 3, "rushes_worker_minor": 0, "job", "lease_s", ...}
           -> JSON lines: {"log": "..."}, {"frames": n} (frames done, throttled), {"warning": "..."} (for the
              run's warning events) and {"diagnostics": {...}} (what ran, e.g. inference_batches; for the stage
              record); older clients skip optional lines ...
              then {"ok": true, "job", "res"} or {"ok": false, "error": {kind, message}}
    GET    /v1/jobs/<job>/files/<relpath>   -> a result file
    POST   /v1/jobs/<job>/heartbeat         -> renew its lease
    DELETE /v1/jobs/<job>                   -> cancel a running job, or delete a collected result

Every request but ping carries ``Authorization: Bearer <token>``. Inputs travel once: a file in the request is uploaded
under its sha256 (in chunks, so proxies never hold a whole file) and reused by later ranges. Requests and results are
dataclasses; ``Path`` fields become ``{"$blob": sha, "name"}`` going out and ``{"$file": relpath}`` coming back, and
the client downloads result files into the engine's scratch folder, so the result looks exactly like a local one.

Protocol 3 includes client job ids, renewable leases/cancellation, tiny-matte batching and multiple in-flight matte
requests. An engine may split its work (``remote_split``). ``matte/birefnet`` does: the client makes a lossless
proxy of just the requested range (each frame as the model is given it: squashed to the model's S x S input) and
sends a ``rushes.engines.matte:MatteLowReq``; the worker returns the 16-bit low-resolution alpha, and the client lifts
it onto full-resolution frames or sends the whole rush and low alpha to a worker for `matte_finish/tiles`.
A client and worker with different protocol majors refuse each other up front with a clear error.

The worker must run the same engine **version** (it is part of the cache fingerprint); a mismatch fails the probe.
A selected model also requires an engine's ``model_digests`` entry matching the revision and file digest.
The client sends these with the model ID in ``model_pin``. The worker checks its files and returns the same
fields with the result. An older worker can still run jobs without a selected model.
A remote GPU result counts as the ``gpu`` backend class, like a local GPU result (ADR 0011).

Configuration (environment; the token never goes in a profile):

    RUSHES_REMOTE_URL            http(s)://host:port[/prefix] of the worker (or of a proxy in front of it)
    RUSHES_REMOTE_TOKEN          the shared token, or RUSHES_REMOTE_TOKEN_FILE: a file holding it
    RUSHES_REMOTE_FAMILIES       comma list of families to send (default: every family with a GPU backend)
    RUSHES_REMOTE_PROBE_TIMEOUT  seconds to wait for the worker's health (default 10; raise it if a proxy wakes
                                 the worker's machine first)
    RUSHES_REMOTE_WAKE           a command that wakes the worker's machine and starts the worker (e.g. Wake-on-LAN);
                                 run once when the health check fails, then health is retried until
    RUSHES_REMOTE_WAKE_TIMEOUT   seconds (default 180). A machine that does not come up means local backends.
    RUSHES_REMOTE_TINY_FRAMES    proxy-frame threshold for one-job tiny matte batches (default 48; 0 disables)
    RUSHES_REMOTE_TRUSTED        1 when a worker on a public address is your own machine (see `worker_refusal`)

``hardware.accel = "auto"`` (the default) uses a configured, healthy worker whenever it helps: for a model stage
whose engine the worker advertises with a GPU backend that ranks at least as high as this machine's best one (the
`MODEL_BACKENDS <rushes.hardware.MODEL_BACKENDS>` order, CPU last), that stage goes to the worker first; a worker GPU
that ranks below a local GPU comes after it, before CPU. An engine this machine cannot run at all (its runtime or
weights missing) still counts when the worker offers it (`offers`). A worker that is unreachable or refuses the token
is logged once and the run stays local. ``hardware.accel = "cpu"`` keeps everything local;
``hardware.accel = "cuda"`` (or another model backend) uses the worker only for that backend. The profile can switch the worker off (``hardware.remote = "off"``, which wins over the
environment) or name the families it may run (``hardware.remote_families``, intersected with RUSHES_REMOTE_FAMILIES).

A **busy** worker (``WorkerBusy``: the worker's ``--busy-cmd`` refused the job, or a GPU gate in front of it answered
503/429 with ``Retry-After`` / ``retry_after`` or a ``*busy*`` error) follows ``hardware.remote_busy``
(`BusyPolicy`): ``wait`` (the default) retries with ``X-GPU-Wait: <seconds left>`` and sleeps ``retry_after`` between
tries, for at most ``hardware.remote_wait_max`` seconds per process, then falls back loudly; ``fallback`` falls back at
once, loudly; ``fail`` stops the stage with ``unavailable`` and no fallback. A loud fallback logs a WARNING, emits a
progress event and records a ``remote_busy`` notice (with a CPU time estimate from the DESIGN 13 budgets) in the stage
record, which qa lists. The policy is never part of a stage key: it changes when and where a result is made, not what.

Invariants:
- A later close-up cannot overwrite a downloaded matte. Test: tests/test_best_edge.py::test_worker_closeups_cannot_overwrite_the_whole_picture
- A worker only gets a selected model when all its files match. Test: tests/test_model_worker.py::test_only_workers_with_the_same_files_join
- The fail policy reports a busy worker as unavailable without waiting or falling back. Test: tests/test_remote_busy.py::test_fail_policy_is_unavailable_without_fallback
- A worker whose model did not start is asked again for the same piece before the run leaves it. Test: tests/test_remote_start_retry.py::test_pieces_go_back_to_the_worker_after_a_failed_start
- Several workers get their pieces by earliest finish, and one without the model of a request gets none of it. Test: tests/test_lanes.py::test_a_worker_without_the_model_gets_no_piece_of_it
- Immediate fallback records the backend change and estimated CPU time when a budget is known. Test: tests/test_remote_busy.py::test_fallback_policy_records_notice_and_estimate
"""

from __future__ import annotations

import collections.abc
import contextlib
import contextvars
import copy
import dataclasses
import functools
import hashlib
import http.client
import importlib
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import threading
import time
import types
import typing
import urllib.error
import urllib.parse
import urllib.request
import uuid
import weakref
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .. import filters
from ..contract import RushesError
from ..events import model_ready, tick
from ..secrets import SECRETS
from ..util import log, user_cache_dir
from . import lanes, model_pin
from .ports import (
    ENGINE_BACKENDS,
    ENGINE_ERROR_KINDS,
    Engine,
    EngineCtx,
    EngineError,
    Manifest,
    ProviderCreationError,
)

PROTOCOL = 3  # leases/cancel plus batched/concurrent matte proxy inference are required
PROTOCOL_MINOR = 0
PREFIX = "remote:"
CHUNK_BYTES = 32 << 20
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
TYPE_PREFIXES: tuple[str, ...] = ("rushes.",)  # request/result types a worker may import
BUSY_MODES = ("wait", "fallback", "fail")
RECONNECT_S = 180.0
POLL_S = 60.0  # seconds between tries when a busy answer gives no retry_after
# A job's lease outlives a stalled client (a machine thrashing on memory delayed its heartbeats past a 20 s lease
# and failed a 4K matte 135 s into a piece); the worker allows up to 300 s. Heartbeats stay every 5 s.
LEASE_S = 90.0
HEARTBEAT_S = 5.0
IN_FLIGHT = 2  # matte pieces at the worker at once: one on its GPU while the other's files travel
ENGINE_UPDATE = "The computers use different versions of a part, so update the older copy of Rushes."
MISSING_INPUT = "request refers to a file that was not uploaded"  # the worker's words when a copy is gone
RESENDS = 2  # a job whose files the worker no longer has gets them again this many times
LEASE_RETRIES = 2  # a job whose lease expired while this client still wanted it is re-leased this many times
# A worker whose model did not start (seen on its first jobs after a restart) is asked again for the same piece after
# each of these pauses (seconds); only then does the run leave it.
START_PAUSES_S = (5.0, 15.0, 45.0)
# With several workers, a run stream silent this long counts as a worker gone (a computer that went to sleep sends no
# reset): its piece goes to another worker. A busy, healthy worker sends a line at least every few seconds
# (`rushes.worker.STREAM_HEARTBEAT_S`: progress, log or utilization). With one worker, `run_idle_timeout` applies.
POOL_SILENCE_S = 45.0  # uploads and downloads too
HASH_AT_ONCE = 2 << 30  # the worker checks an upload up to this size well within `POOL_SILENCE_S`, also on a slow disk
_clock = time.monotonic  # the busy-wait clock and sleeper (tests replace them; nothing here sleeps in a test)
_sleep = time.sleep
_wall = time.time  # the kept health answer's ``saved_at`` and its age (tests replace it)
BUSY_MARK_DEFAULT_S = 300.0  # how long a refused job marks the worker busy when the refusal gave no retry_after
BUSY_MARK_MAX_S = 3600.0  # the longest a refusal marks it busy, whatever retry_after said
KNOWN_MAX_AGE_S = 30 * 86400.0  # a kept health answer older than this is ignored (the worker's GPU may have changed)
# Set while a worker does a job for another device, in its thread and in its child processes: work that came from one
# device never goes on to a third, or back to the first.
SERVING: contextvars.ContextVar[bool] = contextvars.ContextVar("rushes_serving", default=False)
SERVING_ENV = "RUSHES_SERVING"
_USERINFO = re.compile(r"(?i)\b(https?://)[^/@\s]*@")
_BEARER = re.compile(r"(?i)(?<![A-Za-z0-9])Bearer\s+[A-Za-z0-9._~+/-]+=*(?![A-Za-z0-9._~+/=-])")
_TOKEN_QUERY = re.compile(
    r"(?i)([?&](?:token|key|api_key|apikey|secret|password|pass|pwd|access_token|auth|sig|signature)=)[^&#\s]+"
)
_SECRET_RES = tuple(re.compile(pattern, re.I if name == "spoken-password" else 0) for name, pattern in SECRETS)


def redact_url(text: str) -> str:
    """``text`` with URL credentials and credential-shaped tokens removed: safe display text for logs and errors."""
    text = _USERINFO.sub(r"\1", str(text))
    text = _TOKEN_QUERY.sub(r"\1[redacted]", text)
    text = _BEARER.sub("Bearer [redacted]", text)
    for secret_re in _SECRET_RES:
        text = secret_re.sub("[redacted]", text)
    return text


# ------------------------------------------------------------------------------------------------- busy
class WorkerDisconnected(EngineError):
    """Transport loss, distinct from a worker that replied unavailable (busy, auth, model, etc.)."""


class WorkerBusy(EngineError):
    """The worker is there but busy (its owner is using the GPU): ``unavailable``, with the worker's ``reason`` and
    ``retry_after`` (seconds, None when it did not say). `BusyPolicy` decides what a run does about it."""

    def __init__(self, reason: str, retry_after: float | None = None, *, own_work: bool = False):
        reason = redact_url(reason)
        super().__init__(
            "unavailable",
            f"remote worker busy: {reason}",
            fix='wait for the worker and re-run, or set hardware.remote_busy = "wait" or "fallback"',
        )
        self.reason = reason
        self.retry_after = retry_after
        # That device's own edit comes first there. Nobody waits for it: two devices that use each other would each wait
        # for the other's edit to end.
        self.own_work = own_work


@dataclass(frozen=True)
class BusyPolicy:
    """``hardware.remote_busy`` and ``hardware.remote_wait_max`` (seconds of waiting per process)."""

    mode: str = "wait"
    wait_max: float = 1800.0


def policy_from(get: Callable[..., Any]) -> BusyPolicy:
    """The busy policy from a profile getter (``ctx.p``); missing keys are the defaults, bad values ``profile_invalid``."""
    mode = get("hardware.remote_busy", "wait") or "wait"
    wait = get("hardware.remote_wait_max", 1800.0)
    wait = 1800.0 if wait is None else wait
    if mode not in BUSY_MODES:
        raise RushesError(
            "profile_invalid",
            f"hardware.remote_busy = {mode!r} is not one of {', '.join(BUSY_MODES)}",
            fix="use wait, fallback or fail",
        )
    if isinstance(wait, bool) or not isinstance(wait, (int, float)) or wait < 0:
        raise RushesError("profile_invalid", f"hardware.remote_wait_max = {wait!r} must be seconds >= 0", fix="e.g. 1800")
    return BusyPolicy(mode=mode, wait_max=float(wait))


def busy_failure(e: WorkerBusy) -> EngineError:
    """``hardware.remote_busy = "fail"``: a clean ``unavailable`` that does not fall back to local backends."""
    err = EngineError(
        "unavailable",
        f"remote worker busy: {e.reason} (hardware.remote_busy = fail)",
        fix='re-run when the worker is free; or set hardware.remote_busy = "wait" (waits up to hardware.remote_wait_max '
        'seconds) or "fallback" (runs on this machine now), or hardware.remote = "off"',
    )
    err.fallback = False
    return err


def cpu_estimate_s(engine_id: str, backend: str, seconds: float | None) -> float | None:
    """Seconds ``engine_id`` would take on ``backend`` for ``seconds`` of video at its DESIGN 13 budget (`budgets.BUDGETS`,
    real-time factor of the backend's class), or None without a budget or a duration. A budget, not a measurement:
    real hardware can be much slower."""
    if seconds is None:
        return None
    from .budgets import BUDGETS  # noqa: PLC0415

    b = backend.removeprefix(PREFIX)
    cls = "cpu" if b == "cpu" else ("dgpu" if b in ("cuda", "directml") else "igpu")
    rtf = (BUDGETS.get(engine_id) or {}).get(cls)
    return round(rtf * seconds, 1) if rtf is not None else None


def _span(req: Any) -> tuple[int | None, float | None]:
    """``(frames, seconds)`` of a request with a frame range (``f0``, ``f1``, ``fps``), else ``(None, None)``."""
    try:
        frames, fps = int(req.f1) - int(req.f0), float(req.fps)
    except (AttributeError, TypeError, ValueError):
        return None, None
    return (frames, frames / fps) if fps > 0 and frames >= 0 else (frames, None)


def _human(s: float) -> str:
    return f"{s:.0f} s" if s < 120 else (f"{s / 60:.1f} min" if s < 7200 else f"{s / 3600:.1f} h")


def busy_notice(engine_id: str, req: Any, from_b: str, to_b: str, e: WorkerBusy, policy: BusyPolicy, waited: float) -> dict:
    """The ``remote_busy`` notice for a stage record (and qa): what happened, why, and what it will cost."""
    frames, secs = _span(req)
    est = cpu_estimate_s(engine_id, to_b, secs)
    how = f"waited {waited:.0f} s (hardware.remote_wait_max)" if policy.mode == "wait" else "hardware.remote_busy = fallback"
    if e.own_work:
        how = "a device's own edit comes first there, so nobody waits for it"
    msg = f"remote worker busy ({e.reason}); {how}; running {engine_id} on {to_b} instead"
    if frames is not None:
        msg += f", {frames} frames"
    if est is not None:
        msg += f", about {_human(est)} at the DESIGN 13 budget (real {to_b} speed can be much slower)"
    return {
        "kind": "remote_busy",
        "policy": policy.mode,
        "engine": engine_id,
        "from": from_b,
        "to": to_b,
        "reason": e.reason,
        "waited_s": round(waited),
        "frames": frames,
        "estimate_s": est,
        "message": msg,
    }


def known_health_dir() -> Path:
    """Where the last health answer of each worker is kept (``<user cache>/remote-health``, one file per URL): while
    the worker is busy it stands in for its health in cache keys, so a busy worker never changes a key."""
    return user_cache_dir() / "remote-health"


def wait_message(e: WorkerBusy, pause: float, left: float) -> str:
    return (
        f"waiting for the remote worker (busy: {e.reason}); retry in {pause:.0f} s, up to {left:.0f} s more "
        "(hardware.remote_wait_max)"
    )


# ------------------------------------------------------------------------------------------------- config
@dataclass(frozen=True)
class RemoteConfig:
    url: str
    token: str = ""
    families: frozenset[str] | None = None
    probe_timeout: float = 10.0
    chunk_bytes: int = CHUNK_BYTES
    run_idle_timeout: float = 900.0  # longest silence while a job runs (the worker sends a line every 15 s)
    lease_s: float = LEASE_S
    heartbeat_s: float = HEARTBEAT_S
    wake_cmd: str = ""
    wake_timeout: float = 180.0
    trusted: bool = False  # RUSHES_REMOTE_TRUSTED: the user says a worker on a public address is their own machine
    pin: str = ""  # a paired worker: the sha256 of its certificate; any other certificate is refused (`rushes.lan`)
    off: frozenset[str] = frozenset()  # a paired worker's devices (backends) the user switched off
    worker_id: str = ""  # its entry in `rushes.workers`


def configs_from_env(env: Mapping[str, str] = os.environ, *, quiet: bool = False) -> list[RemoteConfig]:
    """Every worker this computer may use: the one ``RUSHES_REMOTE_URL`` names first (skipped when its URL is not
    http(s); `doctor_probe` says why), then each paired one (`rushes.workers`). ``RUSHES_REMOTE_FAMILIES`` and the
    probe timeout apply to all of them. ``quiet``: also the paired devices whose owner does not share them now, which no
    run asks (for a list)."""
    out: list[RemoteConfig] = []
    try:
        first = config_from_env(env)
    except ValueError:
        first = None
    if first is not None:
        out.append(first)
    return out + [c for c in paired_configs(env, quiet=quiet) if first is None or c.url != first.url]


def paired_configs(env: Mapping[str, str] = os.environ, *, quiet: bool = False) -> list[RemoteConfig]:
    """The paired workers only (`rushes.workers`), with the families and probe timeout of ``env``; never raises for the
    ``RUSHES_REMOTE_URL`` worker's own settings (its URL, its token file)."""
    from .. import workers  # noqa: PLC0415

    rows = [w for w in workers.entries() if quiet or w.get("sharing") is not False]
    if not rows:
        return []
    out: list[RemoteConfig] = []
    plain = {k: v for k, v in env.items() if not k.startswith(("RUSHES_REMOTE_TOKEN", "RUSHES_REMOTE_WAKE"))}
    try:
        base = config_from_env({**plain, "RUSHES_REMOTE_URL": "https://paired"})
    except ValueError:  # a probe timeout that is not a number: the paired workers keep the default, said once
        if "probe_timeout" not in _SAID_ENV:
            _SAID_ENV.add("probe_timeout")
            log("remote: RUSHES_REMOTE_PROBE_TIMEOUT is not a number of seconds; the paired workers use 10")
        base = config_from_env({**plain, "RUSHES_REMOTE_URL": "https://paired", "RUSHES_REMOTE_PROBE_TIMEOUT": ""})
    assert base is not None
    for w in rows:
        out.append(
            dataclasses.replace(
                base, url=w["url"], token=w["token"], pin=w["pin"], off=frozenset(w["off"]), worker_id=w["id"], trusted=False
            )
        )
    return out


_SAID_ENV: set[str] = set()


def config_from_env(env: Mapping[str, str] = os.environ) -> RemoteConfig | None:
    """The remote worker configured in ``env``, or None. Raises ValueError for a URL that is not http(s)."""
    url = (env.get("RUSHES_REMOTE_URL") or "").strip().rstrip("/")
    if not url:
        return None
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError(redact_url(f"RUSHES_REMOTE_URL must be http:// or https://, not {url!r}"))
    token = env.get("RUSHES_REMOTE_TOKEN") or ""
    tf = env.get("RUSHES_REMOTE_TOKEN_FILE")
    if not token and tf:
        token = Path(tf).read_text(encoding="utf-8").strip()
    fams = env.get("RUSHES_REMOTE_FAMILIES")
    families = frozenset(f.strip() for f in fams.split(",") if f.strip()) if fams else None
    timeout = float(env.get("RUSHES_REMOTE_PROBE_TIMEOUT") or 10.0)
    return RemoteConfig(
        url=url,
        token=token,
        families=families,
        probe_timeout=timeout,
        wake_cmd=(env.get("RUSHES_REMOTE_WAKE") or "").strip(),
        wake_timeout=float(env.get("RUSHES_REMOTE_WAKE_TIMEOUT") or 180.0),
        trusted=(env.get("RUSHES_REMOTE_TRUSTED") or "").strip().lower() in ("1", "true", "yes"),
    )


# Addresses on the user's own network: loopback, private (RFC 1918, IPv6 unique local), link-local and the shared
# address space Tailscale and other overlay VPNs hand out (RFC 6598's /10, which ``is_private`` leaves out).
_OWN_NETS = (ipaddress.ip_network((0x64400000, 10)),)


def own_network(addr: str) -> bool:
    """True when ``addr`` (an IP address) is on the user's own network, not the public internet."""
    ip = ipaddress.ip_address(addr.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_private or ip.is_link_local or any(ip in n for n in _OWN_NETS)


_RESOLVED: dict[str, tuple[float, frozenset[str]]] = {}
RESOLVE_TTL_S = 60.0  # every request is checked; a run makes thousands (upload chunks), so a lookup is reused a while


def _addresses(host: str) -> frozenset[str]:
    """The addresses ``host`` resolves to now (empty when it does not resolve; that answer is not reused)."""
    hit = _RESOLVED.get(host)
    if hit and time.monotonic() - hit[0] < RESOLVE_TTL_S:
        return hit[1]
    try:
        addrs = frozenset(str(a[4][0]) for a in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP))
    except (OSError, UnicodeError):
        return frozenset()
    _RESOLVED[host] = (time.monotonic(), addrs)
    return addrs


def worker_refusal(cfg: RemoteConfig) -> str | None:
    """Why nothing may be sent to ``cfg``'s worker, or None.

    Rush files and proxies go to the worker whole: they can hold scan-dropped sentences and redacted frames. A worker
    on the user's own network (every address its host name resolves to is loopback, private, link-local or overlay
    VPN) is the user's own compute, like a local GPU: not a disclosure. A worker on a public address is one, and no
    scan coverage clears pictures (OCR is only ever sampled), so it is refused unless the user declares it their own
    machine with ``RUSHES_REMOTE_TRUSTED=1``. A host name that does not resolve is not refused here: nothing can reach
    it, and the request fails as unreachable."""
    if cfg.trusted:
        return None
    addrs = _addresses(urllib.parse.urlsplit(cfg.url).hostname or "")
    public = sorted(a for a in addrs if not own_network(a))
    if not public:
        return None
    return (
        f"remote worker {display_url(cfg.url)} is on a public address ({public[0]}): rush media sent there would leave "
        "your network, and no scan coverage clears pictures; set RUSHES_REMOTE_TRUSTED=1 if it is your own machine"
    )


def command_waker(cmd: str) -> Callable[[], None]:
    """The wake hook for ``RUSHES_REMOTE_WAKE``: run the command (its own exit code is only logged)."""

    def wake() -> None:
        import shlex  # noqa: PLC0415
        import subprocess  # noqa: PLC0415

        try:
            argv: str | list[str] = cmd if os.name == "nt" else shlex.split(cmd)  # Windows parses its own command lines
            p = subprocess.run(argv, capture_output=True, timeout=600, encoding="utf-8", errors="replace")  # noqa: S603 - the user's command
            if p.returncode != 0:
                log(redact_url(f"remote: wake command exited {p.returncode}: {(p.stderr or p.stdout).strip()[:200]}"))
        except (OSError, subprocess.TimeoutExpired) as e:
            log(redact_url(f"remote: wake command failed: {e}"))

    return wake


# ------------------------------------------------------------------------------------------------- wire values
# a model name ("small") or a Hugging Face id ("org/name"): no root, drive, "~", backslash or ".." part
_WIRE_NAME = re.compile(r"[A-Za-z0-9][\w-]*(?:\.[\w-]+)*(?:/[A-Za-z0-9][\w-]*(?:\.[\w-]+)*)?")


def type_name(cls: type) -> str:
    return f"{cls.__module__}:{cls.__qualname__}"


def resolve_type(name: str, prefixes: tuple[str, ...]) -> type:
    """A dataclass named ``module:QualName``, imported only from modules under ``prefixes``."""
    mod, _, qual = str(name).partition(":")
    if not qual or not any(mod == p.rstrip(".") or mod.startswith(p) for p in prefixes):
        raise EngineError("bad_input", redact_url(f"type {name!r} is not allowed here (allowed modules: {', '.join(prefixes)})"))
    try:
        obj: Any = importlib.import_module(mod)
        for part in qual.split("."):
            obj = getattr(obj, part)
    except (ImportError, AttributeError) as e:
        raise EngineError("bad_input", redact_url(f"unknown type {name!r}: {e}")) from e
    if not (isinstance(obj, type) and dataclasses.is_dataclass(obj)):
        raise EngineError("bad_input", redact_url(f"type {name!r} is not a dataclass"))
    return obj


def encode_value(v: Any, blobs: dict[str, Path], *, files_root: Path | None = None) -> Any:
    """JSON for a request or result. Paths become ``$blob`` refs (``blobs`` collects sha -> path) or, with
    ``files_root`` (the worker's job folder), ``$file`` refs relative to it (anything outside is a protocol error)."""
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        fields = dataclasses.fields(v)
        out = {
            "$type": type_name(type(v)),
            "fields": {f.name: encode_value(getattr(v, f.name), blobs, files_root=files_root) for f in fields},
        }
        optional = [f.name for f in fields if f.metadata.get("wire_optional") is True]
        if optional:
            out["optional"] = optional
        return out
    if isinstance(v, Path):
        if files_root is not None:
            try:
                rel = v.resolve().relative_to(files_root.resolve())
            except ValueError as e:
                raise EngineError("protocol", redact_url(f"result path {v.name} is outside the job folder")) from e
            if v.is_dir():
                return {"$dir": rel.as_posix(), "files": sorted(p.relative_to(v).as_posix() for p in v.rglob("*") if p.is_file())}
            return {"$file": rel.as_posix()}
        if not v.is_file():
            raise EngineError("bad_input", redact_url(f"input file not found: {v}"))
        sha = sha256_file(v)
        blobs[sha] = v
        return {"$blob": sha, "name": v.name}
    if isinstance(v, dict):
        return {str(k): encode_value(x, blobs, files_root=files_root) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [encode_value(x, blobs, files_root=files_root) for x in v]
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    raise EngineError("bad_input", f"cannot send a {type(v).__name__} to a remote worker")


def _path_fits(hint: Any, value: Any) -> bool:
    """False when ``hint`` wants a Path somewhere and ``value`` holds anything else there (text, a number)."""
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if hint is Path:
        return isinstance(value, Path)
    if origin in (typing.Union, types.UnionType):
        if value is None:
            return type(None) in args
        return any(_path_fits(a, value) for a in args if a is not type(None))
    if origin in (list, tuple, collections.abc.Sequence) and args:
        return not isinstance(value, (str, Path)) and all(_path_fits(args[0], x) for x in value or ())
    if origin in (dict, collections.abc.Mapping) and len(args) == 2:
        return isinstance(value, dict) and all(_path_fits(args[1], x) for x in value.values())
    return True


def _has_path(hint: Any) -> bool:
    return hint is Path or any(_has_path(a) for a in typing.get_args(hint))


def _refuse_wire_paths(cls: type, name: str, values: dict[str, Any]) -> None:
    """A Path field takes only a file that came with the message, never a path written as text: otherwise whoever holds
    the token could name any file (or an ffmpeg address) on the other machine. A text field marked ``wire_name`` (a
    model name the engine would also accept as a folder) refuses a value that is a path."""
    hints = typing.get_type_hints(cls)
    for f in dataclasses.fields(cls):
        if f.name not in values:
            continue
        x = values[f.name]
        if _has_path(hints[f.name]) and not _path_fits(hints[f.name], x):
            raise EngineError("bad_input", redact_url(f"{name}: {f.name} must be a file sent with the request"))
        if hints[f.name] in (int, float) and not isinstance(x, (int, float)):  # it would go into a filter as it is
            raise EngineError("bad_input", redact_url(f"{name}: {f.name} must be a number"))
        if f.metadata.get("wire_name") and x is not None and not _WIRE_NAME.fullmatch(str(x)):
            # unavailable: the client falls back to its own machine, where a model folder does exist
            raise EngineError("unavailable", redact_url(f"{name}: {f.name} must be a name, not a path, on a remote worker"))


def decode_value(
    v: Any, path_for: Callable[[str, Any], Path], prefixes: tuple[str, ...], types: frozenset[str] | None = None
) -> Any:
    """Inverse of `encode_value`: ``path_for(kind, ref)`` turns a ``$blob``/``$file``/``$dir`` ref into a local Path.
    ``types`` (the worker: the engine's request types, as `type_name` writes them) refuses any other before its import."""
    if isinstance(v, dict):
        if "$type" in v:
            if types is not None and v["$type"] not in types:
                raise EngineError("bad_input", redact_url(f"type {v['$type']!r} is not a request of this engine"))
            cls = resolve_type(v["$type"], prefixes)
            fields = v.get("fields") or {}
            names = {f.name for f in dataclasses.fields(cls)}
            unknown = set(fields) - names
            optional = set(v.get("optional") or ())
            unexpected = unknown - optional
            if unexpected:
                raise EngineError("bad_input", redact_url(f"{v['$type']}: unknown fields {', '.join(sorted(unexpected))}"))
            values = {k: decode_value(x, path_for, prefixes, types) for k, x in fields.items() if k in names}
            _refuse_wire_paths(cls, v["$type"], values)
            try:
                return cls(**values)
            except TypeError as e:
                raise EngineError("bad_input", redact_url(f"{v['$type']}: {e}")) from e
        for kind in ("$blob", "$file", "$dir"):
            if kind in v:
                return path_for(kind, v)
        return {k: decode_value(x, path_for, prefixes, types) for k, x in v.items()}
    if isinstance(v, list):
        return [decode_value(x, path_for, prefixes, types) for x in v]
    return v


def safe_relpath(rel: str) -> PurePosixPath:
    """A relative POSIX path with no ``..``, root, drive or backslash. Raises EngineError(protocol)."""
    p = PurePosixPath(str(rel))
    if not rel or "\\" in rel or ":" in rel or p.is_absolute() or any(part in ("..", "") for part in p.parts):
        raise EngineError("protocol", redact_url(f"unsafe path from a remote worker: {rel!r}"))
    return p


_SHA_MEMO: dict[tuple[str, int, int], str] = {}


def sha256_file(p: Path) -> str:
    st = p.stat()
    key = (str(p.resolve()), st.st_size, st.st_mtime_ns)
    if key not in _SHA_MEMO:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
        _SHA_MEMO[key] = h.hexdigest()
    return _SHA_MEMO[key]


# ------------------------------------------------------------------------------------------------- client
class Client:
    """HTTP client for one worker. Network and HTTP failures become ``EngineError("unavailable")`` so the run falls
    back to local backends; a malformed reply is ``protocol``."""

    def __init__(
        self,
        cfg: RemoteConfig,
        wake: Callable[[], None] | None = None,
        *,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        self.cfg = cfg
        self._clock, self._sleep = clock, sleep  # None: the module's _clock / _sleep at call time
        self.waited = 0.0  # seconds this client spent waiting for a busy worker (the per-process budget)
        self.warned = False  # a busy fallback at selection time was already logged loudly
        self._known: dict | None = None
        self.wake = wake if wake is not None else (command_waker(cfg.wake_cmd) if cfg.wake_cmd else None)
        self._woken = False
        self._health: tuple[float, dict] | None = None
        self._down: EngineError | None = None  # the worker did not answer health (after the wake): not asked again
        self._have: set[str] = set()
        self._upload_locks: dict[str, threading.Lock] = {}
        self._upload_lock = threading.Lock()
        self._jobs: dict[object, set[str]] = {}
        self._heartbeat_stops: dict[tuple[object, str], threading.Event] = {}
        # owner event -> why this Rushes cancelled it; weak, so an owner that is gone takes its reason with it
        self._cancel_reasons: weakref.WeakKeyDictionary[threading.Event, str] = weakref.WeakKeyDictionary()
        self._unowned_jobs = object()
        self._unknown_cache_nonce = uuid.uuid4().hex
        self._jobs_lock = threading.Lock()
        self.said_local = False  # a worker that is not used (unreachable, refused) was already logged
        self.said_mismatches: set[str] = set()
        self.blocked_engines: dict[str, str] = {}  # preflight: worker lacks the concrete model this run selected
        self.missing_models: dict[str, list[str]] = {}  # ... and which ones
        self.cold_start: dict[str, Any] = {"attempts": 0, "waited_s": 0.0, "decision": "not_checked"}

    def __getstate__(self) -> dict[str, Any]:
        """A fresh connectionless client for a spawned process (bench rows and injected test workers)."""
        state = dict(self.__dict__)
        state.pop("_upload_lock", None)
        state.pop("_jobs_lock", None)
        state["_upload_locks"] = {}
        state["_jobs"] = {}
        state["_heartbeat_stops"] = {}
        state.pop("_cancel_reasons", None)  # not picklable; rebuilt empty by __setstate__
        state["_unowned_jobs"] = object()
        state["_unknown_cache_nonce"] = uuid.uuid4().hex
        return state

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.__dict__.update(state)
        self._cancel_reasons = weakref.WeakKeyDictionary()
        self._upload_lock = threading.Lock()
        self._jobs_lock = threading.Lock()

    def _req(self, method: str, path: str, body: bytes | None = None, *, timeout: float, auth: bool = True, wait_s: int = 0):  # noqa: ANN202
        headers = {"User-Agent": "rushes-remote/1"}
        t0 = 0.0
        if wait_s > 0:  # a GPU gate in front of the worker may queue the request until the GPU is free
            headers["X-GPU-Wait"] = str(int(wait_s))
            timeout += wait_s
            t0 = self.now()
        if auth and self.cfg.token:
            headers["Authorization"] = f"Bearer {self.cfg.token}"
        if body is not None:
            headers["Content-Type"] = "application/octet-stream"
        if why := worker_refusal(self.cfg):
            raise EngineError("failed", why, fix="use a worker on your own network, or set RUSHES_REMOTE_TRUSTED=1")
        req = urllib.request.Request(self.cfg.url + path, data=body, method=method, headers=headers)
        try:
            return self._open(req, method, path, timeout)
        finally:
            if wait_s > 0:  # time until the answer's headers: what a gate held the request in its queue (no marker
                self.waited += max(0.0, self.now() - t0)  # says it queued; a worker that answers at once costs ~0)

    def _open(self, req: urllib.request.Request, method: str, path: str, timeout: float):  # noqa: ANN202
        from .. import lan  # noqa: PLC0415

        try:
            if self.cfg.pin:  # a paired worker: only the certificate pinned at pairing (rushes.lan)
                return lan.opener(self.cfg.pin).open(req, timeout=timeout)
            return urllib.request.build_opener(lan.NoRedirect()).open(req, timeout=timeout)  # noqa: S310 - as above
        except urllib.error.HTTPError as e:
            raise self._http_error(e, method, path) from e
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            if isinstance(e, lan.CertificateChanged) or isinstance(getattr(e, "reason", None), lan.CertificateChanged):
                raise EngineError(
                    "unavailable",
                    redact_url(f"remote worker {display_url(self.cfg.url)} shows another certificate than the one paired"),
                    fix="if that computer was set up again, remove it in Hardware and pair again; otherwise something "
                    "else answers on its address",
                ) from e
            raise WorkerDisconnected(
                "unavailable",
                redact_url(
                    f"remote worker {self.cfg.url} unreachable ({method} {path.split('?')[0]}): {getattr(e, 'reason', e)}"
                ),
                fix="start the worker (python -m rushes.worker serve) or unset RUSHES_REMOTE_URL",
            ) from e

    def _http_error(self, e: urllib.error.HTTPError, method: str, path: str) -> EngineError:
        try:
            info = json.loads(e.read() or b"{}")
        except (ValueError, OSError, http.client.HTTPException):  # a worker that answers and then resets the connection
            info = {}  # still gives its status code: classify by that rather than crash the run with a raw socket error
        err = info.get("error") if isinstance(info, dict) else None
        msg = (err.get("message") if isinstance(err, dict) else None) or (info.get("message") if isinstance(info, dict) else None)
        msg = msg or (err if isinstance(err, str) else "") or e.reason
        kind = err.get("kind") if isinstance(err, dict) and err.get("kind") in ENGINE_ERROR_KINDS else None
        busy = _busy_from_http(e, info, msg)
        if busy is not None:
            return busy
        if e.code in (401, 403):
            return EngineError(
                "unavailable",
                f"remote worker refused the token ({e.code})",
                fix="set RUSHES_REMOTE_TOKEN (or _FILE) to the worker's token",
            )
        if kind:
            return EngineError(kind, redact_url(f"remote worker: {msg}"))
        if e.code == 404 and method == "HEAD":
            return EngineError("bad_input", "not found")
        error = WorkerDisconnected if e.code in (502, 503, 504) else EngineError
        return error("unavailable", redact_url(f"remote worker {method} {path.split('?')[0]}: HTTP {e.code} {msg}"))

    def now(self) -> float:
        return (self._clock or _clock)()

    def pause(self, s: float) -> None:
        (self._sleep or _sleep)(s)

    def left(self, policy: BusyPolicy) -> float:
        """Seconds of waiting ``policy`` still allows this client (0 unless the mode is ``wait``)."""
        return max(0.0, policy.wait_max - self.waited) if policy.mode == "wait" else 0.0

    def while_busy(
        self,
        fn: Callable[[int], Any],
        policy: BusyPolicy,
        on_wait: Callable[[WorkerBusy, float, float], None],
        on_resume: Callable[[], None] | None = None,
    ) -> Any:
        """``fn(wait_s)`` (one try; ``wait_s`` > 0 asks a gate to queue it that long), retried while the worker is busy
        and the wait budget lasts: between tries, ``on_wait(err, pause, left)`` then a sleep of ``retry_after`` (or
        `POLL_S`; at least 1 s), clamped to the budget left; ``on_resume()`` after each sleep. The last `WorkerBusy` is raised when the budget is spent.
        Time a gate held a request in its queue (``X-GPU-Wait``) is charged to the budget by `_req`."""
        while True:
            left = self.left(policy)
            try:
                return fn(int(left))
            except WorkerBusy as e:
                left = self.left(policy)  # the try itself may have waited in a gate's queue
                if left <= 0 or e.own_work:
                    raise
                pause = min(max(1.0, e.retry_after) if e.retry_after is not None else POLL_S, left)
                on_wait(e, pause, left)
                t0 = self.now()
                self.pause(pause)
                self.waited += max(pause, self.now() - t0)
                if on_resume is not None:
                    on_resume()

    def health_for(
        self,
        policy: BusyPolicy,
        on_wait: Callable[[WorkerBusy, float, float], None],
        on_resume: Callable[[], None] | None = None,
    ) -> dict:
        """`health`, waiting per ``policy`` while a gate in front of the worker answers busy. A busy answer kept from
        earlier in this process is asked again only while the wait budget lasts."""

        def once(wait_s: int) -> dict:
            if isinstance(self._down, WorkerBusy) and wait_s > 0:
                self._down = None  # the budget lasts: ask again
            return self.health(wait_s=wait_s)

        return self.while_busy(once, policy, on_wait, on_resume)

    def wait_for_cold_start(
        self,
        window_s: float,
        on_wait: Callable[[EngineError, float, float], None] | None = None,
    ) -> dict:
        """Retry unavailable health answers with bounded exponential backoff for run preflight.

        A failed ordinary probe is memoized in ``_down`` so cache-key selection does not repeatedly hit a dead
        worker. Preflight deliberately clears only that unavailable answer between tries: a worker that finishes
        cold-starting inside ``window_s`` is selected, while token and protocol failures return immediately.
        ``cold_start`` records the attempts, wait and final decision for the run plan/events.
        """
        window = max(0.0, float(window_s))
        started, attempts, delay = self.now(), 0, 1.0
        tell = on_wait or (lambda e, pause, elapsed: None)
        while True:
            attempts += 1
            if self._down is not None and not isinstance(self._down, WorkerBusy):
                self._down = None
            try:
                answer = self.health(max_age=0.0)
                waited = max(0.0, self.now() - started)
                if still_looking(answer):  # it is on, and does not know its graphics card yet
                    if waited < window:
                        raise EngineError("unavailable", NOT_KNOWN)
                    self.cold_start = {
                        "attempts": attempts,
                        "waited_s": round(waited, 3),
                        "decision": "local",
                        "reason": NOT_KNOWN,
                    }
                    return answer
                self.cold_start = {"attempts": attempts, "waited_s": round(waited, 3), "decision": "remote"}
                return answer
            except EngineError as e:
                elapsed = max(0.0, self.now() - started)
                retryable = e.kind == "unavailable" and not isinstance(e, WorkerBusy) and "token" not in e.fix
                left = max(0.0, window - elapsed)
                if not retryable or left <= 0:
                    self.cold_start = {
                        "attempts": attempts,
                        "waited_s": round(elapsed, 3),
                        "decision": "local",
                        "reason": e.message,
                    }
                    raise
                pause = min(delay, left)
                tell(e, pause, elapsed)
                before = self.now()
                self.pause(pause)
                # Injected clocks used by callers/tests need not advance during a no-op sleeper.
                if self.now() <= before and self._clock is not None:
                    started -= pause
                delay = min(delay * 2.0, 10.0)

    def known(self) -> dict | None:
        """This worker's last health answer kept in `known_health_dir` (from this or an earlier process), or None: no
        file, a file that is not a well-formed answer (corrupt, another protocol), or one older than `KNOWN_MAX_AGE_S`."""
        if self._known is None:
            try:
                doc = json.loads(self._known_file().read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None
            self._known = doc if _known_ok(doc) else None
        if self._known is not None and _wall() - self._known["saved_at"] > KNOWN_MAX_AGE_S:
            self._known = None
        return self._known

    def _known_file(self) -> Path:
        return known_health_dir() / f"{hashlib.sha256(self.cfg.url.encode()).hexdigest()[:16]}.json"

    def _remember(self, h: dict) -> None:
        """Keep ``h`` (engines, versions, machine label, GPU memory; never the token) for `known`: written atomically
        through a private temp file (mode 0600, unique per process and thread, removed on any error)."""
        keep = {
            "rushes_worker": h.get("rushes_worker"),
            "rushes_worker_minor": h.get("rushes_worker_minor", 0),
            "version": h.get("version"),
            "computer": h.get("computer") if isinstance(h.get("computer"), str) else "",
            "components": h.get("components") if isinstance(h.get("components"), list) else [],
            "machine": h.get("machine") if isinstance(h.get("machine"), str) else "",
            "engines": h.get("engines") if isinstance(h.get("engines"), dict) else {},
            "device_memory_gb": h.get("device_memory_gb") if isinstance(h.get("device_memory_gb"), dict) else {},
            "saved_at": float(_wall()),
        }
        self._known = keep
        _write_private(self._known_file(), keep, "the worker's health answer")

    def _busy_file(self) -> Path:
        return self._known_file().with_suffix(".busy")

    def mark_busy(self, e: WorkerBusy) -> None:
        """Keep that the worker refused a job as busy, next to its kept health answer, until now + ``retry_after``
        (`BUSY_MARK_DEFAULT_S` when it gave none, at most `BUSY_MARK_MAX_S`): a gate that refuses only ``/v1/run``
        answers health 200, so without this mark a later run would not know a fallback result still stands."""
        ra = e.retry_after if e.retry_after is not None else BUSY_MARK_DEFAULT_S
        doc = {"until": float(_wall()) + min(max(ra, 0.0), BUSY_MARK_MAX_S), "reason": e.reason[:300]}
        _write_private(self._busy_file(), doc, "that the worker is busy")

    def clear_busy(self) -> None:
        """Drop the busy mark (`mark_busy`): the worker ran a job."""
        try:
            self._busy_file().unlink(missing_ok=True)
        except OSError:
            pass

    def busy_mark(self) -> str:
        """The reason of a busy mark (`mark_busy`) that has not expired; "" when there is none."""
        try:
            doc = json.loads(self._busy_file().read_text(encoding="utf-8"))
            until, reason = float(doc["until"]), doc.get("reason")
        except (OSError, ValueError, TypeError, KeyError):
            return ""
        return (reason if isinstance(reason, str) and reason else "busy") if until > _wall() else ""

    def busy_reason(self) -> str:
        """Why the worker is busy right now ("" when it is free or does not answer): a busy answer to the health check
        (a gate's 503) or a health of 200 whose ``busy`` field names a reason (the worker's ``--busy-cmd``). Asks the
        health once per client; never waits. A job refused as busy (`mark_busy`) counts until its mark expires, since a
        gate that guards only ``/v1/run`` answers health 200 meanwhile."""
        marked = self.busy_mark()
        if marked:
            return marked
        try:
            h = self.health()
        except WorkerBusy as e:
            return e.reason or "busy"
        except EngineError:
            return ""
        b = h.get("busy")
        return (b if isinstance(b, str) and b else "busy") if b else ""

    def health_or_known(self) -> dict:
        """`health`; while the worker is busy, its last known answer (`known`) when there is one. What engine choice
        and cache keys read, so a busy worker keeps its backends, model choice and keys."""
        try:
            return self.health()
        except WorkerBusy:
            k = self.known()
            if k is None:
                raise
            return k

    def health(self, max_age: float = math.inf, *, wait_s: int = 0) -> dict:
        """The worker's health, asked once per client by default (``max_age`` seconds to ask again): engine choice and
        cache keys see one answer for the whole run. When it does not answer and a wake hook is set, wake its machine
        once (per client) and retry until ``wake_timeout``; still nothing is ``unavailable``, and that answer is kept
        too, so a run waits for a worker that is down at most once. A busy worker refuses jobs at run time instead."""
        if self._down is not None:
            raise self._down
        try:
            return self._health_woken(max_age, wait_s)
        except EngineError as e:
            if e.kind == "unavailable":
                self._down = e
            raise

    def _health_woken(self, max_age: float, wait_s: int = 0) -> dict:
        try:
            return self._health_once(max_age, wait_s)
        except EngineError as e:
            if e.kind != "unavailable" or isinstance(e, WorkerBusy) or self.wake is None or self._woken or "token" in e.fix:
                raise  # a busy worker is up: never woken
        self._woken = True
        log(redact_url(f"remote: worker {self.cfg.url} not answering; waking its machine"))
        self.wake()
        deadline = time.monotonic() + self.cfg.wake_timeout
        while True:
            try:
                return self._health_once(max_age, deadline=deadline)
            except EngineError as e:
                if e.kind != "unavailable" or isinstance(e, WorkerBusy) or time.monotonic() >= deadline:
                    raise
            time.sleep(min(3.0, max(0.1, deadline - time.monotonic())))

    def model_health(self) -> dict:
        """Only the model chooser asks the worker to verify its model inventory. Never reuse a saved answer."""
        return self._ask_health(live=True, models=True)

    def live_health(self) -> dict:
        """Ask once for optional meters. Never wake a worker or cache its readings."""
        return self._health_once(0, live=True)

    def _health_once(self, max_age: float, wait_s: int = 0, *, live: bool = False, deadline: float | None = None) -> dict:
        now = time.monotonic()
        if self._health and now - self._health[0] < max_age:
            return self._health[1]
        h = self._ask_health(wait_s, live=live)
        end = now + self.cfg.probe_timeout if deadline is None else deadline
        told = min(end, now + FILTERS_SAID_S)
        while not live and (left := (end if still_looking(h) else told if _filters_unsaid(h) else now) - time.monotonic()) > 0:
            time.sleep(min(LOOK_AGAIN_S, left))
            if time.monotonic() >= end:
                break
            try:
                h = self._ask_health(wait_s)
            except WorkerDisconnected:
                if deadline is None:
                    break  # keep the last reply unless a wake is still in progress
        fresh = not still_looking(h)
        h = self._with_known(h)
        if live:
            return h
        self._health = (now, h)
        if fresh:
            self._remember(h)
        return h

    def _with_known(self, h: dict) -> dict:
        """Use recent engines while the worker checks them. Never borrow names for a new set of devices."""
        k = self.known() if still_looking(h) else None
        if k and k["engines"] and k.get("version") == h.get("version") and 0 <= _wall() - k["saved_at"] <= 5 * 60:
            h.update({n: k.get(n) for n in ("engines", "device_memory_gb", "machine", "components", "saved_at")})
            h["checking"] = [c for c in checking(h) if c != "engines"]
        return h

    def _ask_health(self, wait_s: int = 0, *, live: bool = False, models: bool = False) -> dict:
        path = "/v1/health?partial=1" + ("&live=1" if live else "")
        if models:
            path += "&models=1"
        timeout = min(1.5, self.cfg.probe_timeout) if live and not models else self.cfg.probe_timeout
        with self._req("GET", path, timeout=timeout, wait_s=wait_s) as r:
            try:
                raw = r.read()
            except (OSError, http.client.HTTPException) as e:
                raise WorkerDisconnected(
                    "unavailable",
                    redact_url(f"remote worker connection broke during health check: {type(e).__name__}: {e}"),
                ) from e
            try:
                h = json.loads(raw)
            except ValueError as e:
                raise EngineError("protocol", "remote worker health is not JSON") from e
        if not isinstance(h, dict) or h.get("rushes_worker") != PROTOCOL:
            peer = h.get("rushes_worker") if isinstance(h, dict) else h
            raise EngineError(
                "protocol",
                redact_url(
                    f"remote worker speaks protocol {peer!r}; this Rushes needs protocol {PROTOCOL}: "
                    "update the worker (pip install -U rushes on the worker machine)"
                ),
            )
        return h

    def has_blob(self, sha: str) -> bool:
        if sha in self._have:
            return True
        try:
            with self._req("HEAD", f"/v1/blobs/{sha}", timeout=30):
                self._have.add(sha)
                return True
        except EngineError as e:
            if e.kind == "bad_input":
                return False
            raise

    def forget_blob(self, sha: str) -> None:
        """Stop trusting that the worker has ``sha`` (the next `has_blob` asks it again)."""
        self._have.discard(sha)

    def put_blob(self, sha: str, path: Path, *, silence_s: float = 300.0, check: Callable[[], None] | None = None) -> None:
        """Upload one file in chunks; the worker counts as gone after ``silence_s`` without an answer (longer for the
        last chunk, after which it checks the whole file). ``check`` is called before each chunk and may raise."""
        with self._upload_lock:
            lock = self._upload_locks.setdefault(sha, threading.Lock())
        with lock:  # two pipelined pieces can have the same proxy; only one may advance its chunk offsets
            if sha in self._have:
                return
            size = path.stat().st_size
            off = 0
            with open(path, "rb") as f:
                while True:
                    if check is not None:
                        check()
                    chunk = f.read(self.cfg.chunk_bytes)
                    final = off + len(chunk) >= size
                    limit = max(silence_s, 300.0) if final and size > HASH_AT_ONCE else silence_s
                    q = urllib.parse.urlencode({"offset": off, **({"final": 1} if final else {})})
                    with self._req("PUT", f"/v1/blobs/{sha}?{q}", chunk, timeout=limit) as r:
                        try:
                            r.read()
                        except (OSError, http.client.HTTPException) as e:
                            raise WorkerDisconnected("unavailable", "remote worker disconnected during upload") from e
                    off += len(chunk)
                    if final:
                        break
            self._have.add(sha)

    def run(
        self,
        msg: dict,
        on_log: Callable[[str], None],
        *,
        wait_s: int = 0,
        on_utilization: Callable[[str, dict], None] | None = None,
        cancelled: threading.Event | None = None,
        on_warning: Callable[[str], None] | None = None,
        on_diagnostics: Callable[[dict], None] | None = None,
        idle_timeout: float | None = None,
    ) -> dict:
        """Run one job and read its stream; ``idle_timeout`` (default ``run_idle_timeout``) is the longest silence
        before the worker counts as disconnected."""
        job = str(msg.get("job") or "")
        leased = bool(re.fullmatch(r"[0-9a-f]{32}", job)) and _number(msg.get("lease_s"))
        stop = threading.Event()
        completed = False
        owner = cancelled if cancelled is not None else self._unowned_jobs

        def heartbeat() -> None:
            lease = float(msg["lease_s"])
            interval = min(max(0.1, self.cfg.heartbeat_s), max(0.1, lease / 3))
            failing_since: float | None = None
            warned = False
            while not stop.wait(interval):
                try:
                    self.heartbeat_job(job)
                    failing_since, warned = None, False
                except EngineError as e:  # the POST may still be queued at a gate, or the job may just have completed
                    now = time.monotonic()
                    failing_since = now if failing_since is None else failing_since
                    if not warned and now - failing_since >= lease / 2 and not stop.is_set():
                        warned = True
                        log(
                            redact_url(
                                f"WARNING: remote: no heartbeat accepted for job {job[:8]} for {now - failing_since:.0f} s "
                                f"of its {lease:.0f} s lease ({e.message})"
                            )
                        )

        if leased:
            # Register first, then inspect the shared cancellation event while holding the same lock cancel_all uses.
            # A cancel racing this registration therefore either sees the job or makes this path cancel it itself.
            with self._jobs_lock:
                self._jobs.setdefault(owner, set()).add(job)
                self._heartbeat_stops[(owner, job)] = stop
                cancel_now = cancelled is not None and cancelled.is_set()
            if cancel_now:
                self.cancel_job(job)
                with self._jobs_lock:
                    self._discard_job(owner, job)
                raise self._cancelled_here(cancelled, "the remote job was cancelled before it started")
            threading.Thread(target=heartbeat, daemon=True, name="rushes-remote-heartbeat").start()
        body = json.dumps(msg).encode()
        try:
            if cancelled is not None and cancelled.is_set():
                raise self._cancelled_here(cancelled, "the remote job was cancelled before it started")
            response = self._req("POST", "/v1/run", body, timeout=idle_timeout or self.cfg.run_idle_timeout, wait_s=wait_s)
            with response as r:
                for obj in self._broken_as_unavailable(_lines(r), "the run"):
                    if "ok" not in obj:
                        if isinstance(obj.get("log"), str):
                            text = redact_url(obj["log"])
                            if text == "model ready":
                                model_ready()
                            on_log(text)
                        elif isinstance(obj.get("warning"), str):
                            text = redact_url(obj["warning"])
                            if on_warning is not None:
                                on_warning(text)
                            else:
                                on_log(f"warning: {text}")
                        elif isinstance(obj.get("diagnostics"), dict):
                            if on_diagnostics is not None:
                                on_diagnostics(obj["diagnostics"])
                        elif isinstance(obj.get("frames"), int) and not isinstance(obj["frames"], bool):
                            tick(obj["frames"])  # the worker's progress inside the piece (rushes.events.relay)
                        elif isinstance(obj.get("utilization"), dict) and on_utilization is not None:
                            on_utilization(machine_label(self), obj["utilization"])
                        continue
                    if isinstance(obj.get("utilization"), dict) and on_utilization is not None:
                        on_utilization(machine_label(self), obj["utilization"])
                    if obj["ok"] is True:
                        completed = True
                        self.clear_busy()
                        return obj
                    e = obj.get("error") if isinstance(obj.get("error"), dict) else {}
                    kind = str(e["kind"]) if e.get("kind") in ENGINE_ERROR_KINDS else "protocol"
                    text = str(e.get("message") or "")
                    if kind == "unavailable" and (e.get("busy") or text.startswith("worker busy: ")):
                        ra = e.get("retry_after")
                        pause = float(ra) if _number(ra, zero=True) else None
                        raise WorkerBusy(text.removeprefix("worker busy: "), pause, own_work=e.get("own_work") is True)
                    if cancelled is not None and cancelled.is_set():  # this side asked: not the worker's failure
                        raise self._cancelled_here(cancelled, f"the worker stopped: {text}")
                    if e.get("missing_input") is True or text == MISSING_INPUT:
                        raise MissingInput("unavailable", redact_url(f"remote worker: {text}"))
                    if e.get("lease_expired") is True:
                        raise LeaseExpired("failed", redact_url(f"remote worker: {text}"))
                    failure = ProviderCreationError if e.get("provider_creation_failed") is True else EngineError
                    raise failure(
                        kind,
                        redact_url(f"remote worker: {e.get('message') or 'failed without a message'}"),
                        fix=redact_url(e.get("fix") or ""),
                    )
            raise WorkerDisconnected("unavailable", "remote worker closed the connection before the result")
        finally:
            stop.set()
            if leased:
                with self._jobs_lock:
                    self._discard_job(owner, job)
                if not completed and idle_timeout is not None:  # another worker takes the piece now
                    threading.Thread(target=self.cancel_job, args=(job,), daemon=True, name="rushes-remote-cancel").start()
                elif not completed:
                    self.cancel_job(job)

    def _cancelled_here(self, cancelled: threading.Event | None, detail: str) -> EngineError:
        why = self._cancel_reasons.get(cancelled, "the run was cancelled") if cancelled is not None else "the run was cancelled"
        return EngineError("failed", redact_url(f"cancelled by this Rushes ({why}): {detail}"))

    def _discard_job(self, owner: object, job: str) -> None:
        """Remove one registered job. Caller holds ``_jobs_lock``."""
        jobs = self._jobs.get(owner)
        if jobs is not None:
            jobs.discard(job)
            if not jobs:
                self._jobs.pop(owner, None)
        self._heartbeat_stops.pop((owner, job), None)

    def get_file(self, job: str, rel: str, dst: Path, *, silence_s: float = 300.0) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        q = urllib.parse.quote(rel)
        with self._req("GET", f"/v1/jobs/{job}/files/{q}", timeout=silence_s) as r, open(dst, "wb") as f:
            for chunk in self._broken_as_unavailable(iter(lambda: r.read(1 << 20), b""), "a download"):
                f.write(chunk)
            if getattr(r, "length", None):
                raise WorkerDisconnected("unavailable", "remote worker disconnected during download")

    def _broken_as_unavailable(self, it: Iterator[Any], what: str) -> Iterator[Any]:
        """Report a broken stream as unavailable, keeping local file errors separate."""
        try:
            yield from it
        except (OSError, http.client.HTTPException) as e:
            raise WorkerDisconnected(
                "unavailable", redact_url(f"remote worker connection broke during {what}: {type(e).__name__}: {e}")
            ) from e

    def delete_job(self, job: str) -> None:
        try:
            with self._req("DELETE", f"/v1/jobs/{job}", timeout=30) as r:
                r.read()
        except (EngineError, OSError, http.client.HTTPException):
            pass  # the worker also deletes jobs nobody collected

    def ping(self) -> None:
        """Refresh last_request without probing models or changing the cached health answer."""
        with self._req("GET", "/v1/ping", timeout=3):
            pass

    def heartbeat_job(self, job: str) -> None:
        with self._req("POST", f"/v1/jobs/{job}/heartbeat", b"", timeout=10) as r:
            try:
                r.read()
            except (OSError, http.client.HTTPException) as e:
                raise WorkerDisconnected(
                    "unavailable",
                    redact_url(f"remote worker connection broke during heartbeat: {type(e).__name__}: {e}"),
                ) from e

    def cancel_job(self, job: str) -> None:
        """Best-effort explicit cancel; safe for a job that has already finished or never reached the worker."""
        for attempt in range(2):
            try:
                with self._req("DELETE", f"/v1/jobs/{job}", timeout=10) as r:
                    r.read()
                return
            except (EngineError, OSError, http.client.HTTPException) as e:  # a dead worker resets the connection
                action = "retrying once" if attempt == 0 else "giving up"
                reason = e.message if isinstance(e, EngineError) else f"{type(e).__name__}: {e}"
                log(redact_url(f"remote: cancelling job {job} failed ({reason}); {action}"))

    def cancel_all(self, cancelled: threading.Event | None = None, reason: str = "the run was cancelled") -> None:
        """Cancel one owner's current jobs and atomically close registration for calls sharing ``cancelled``;
        ``reason`` is what their errors say ("cancelled by this Rushes (<reason>)")."""
        owner = cancelled if cancelled is not None else self._unowned_jobs
        with self._jobs_lock:
            if cancelled is not None:
                self._cancel_reasons.setdefault(cancelled, reason)
                cancelled.set()
            jobs = list(self._jobs.get(owner, ()))
            for job in jobs:
                stop = self._heartbeat_stops.get((owner, job))
                if stop is not None:
                    stop.set()
        for job in jobs:
            self.cancel_job(job)


def _write_private(f: Path, doc: dict, what: str) -> None:
    """Write ``doc`` as JSON to ``f`` atomically through a private temp file (mode 0600, unique per process and thread,
    removed on any error). A convenience for keys while the worker is busy: an error is logged, never raised."""
    tmp = f.with_name(f".{f.name}.{uuid.uuid4().hex}.tmp")
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(doc, sort_keys=True))
        os.replace(tmp, f)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        log(redact_url(f"remote: cannot keep {what} ({e})"))


def checking(health: Mapping[str, Any]) -> list[str]:
    """The worker may still be checking its engines, device names or installed models."""
    said = health.get("checking")
    return [c for c in said if c in ("engines", "devices", "models")] if isinstance(said, list) else []


def _filters_unsaid(health: Mapping[str, Any]) -> bool:
    """It has named its engines, skin and blur only on its processor, and still looks at the card: in a moment it says
    whether they only lack the graphics filters. Without that the run would give another reason."""
    if "devices" not in checking(health) or health.get("graphics_filters"):
        return False
    offers = health.get("engines") or {}
    mine = [offers[e].get("backends") or () for e in filters.ENGINES if e in offers]
    return bool(mine) and not any(b != "cpu" for backends in mine for b in backends)


def still_looking(health: Mapping[str, Any]) -> bool:
    """The worker is on, but does not know yet what its graphics card can do."""
    return "engines" in checking(health)


def has_gpu_name(health: Mapping[str, Any]) -> bool:
    parts = health.get("components")
    return isinstance(parts, list) and any(isinstance(p, dict) and p.get("kind") != "CPU" for p in parts)


def _known_ok(doc: Any) -> bool:
    """A kept health answer `Client.known` may use: this protocol, ``engines`` and ``device_memory_gb`` objects, a
    ``machine`` text and a numeric ``saved_at``."""
    return (
        isinstance(doc, dict)
        and doc.get("rushes_worker") == PROTOCOL
        and isinstance(doc.get("rushes_worker_minor", 0), int)
        and not isinstance(doc.get("rushes_worker_minor", 0), bool)
        and doc.get("rushes_worker_minor", 0) >= 0
        and isinstance(doc.get("engines"), dict)
        and isinstance(doc.get("device_memory_gb"), dict)
        and isinstance(doc.get("machine"), str)
        and _number(doc.get("saved_at"), zero=True)
    )


def _number(v: Any, *, zero: bool = False) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and (v >= 0 if zero else v > 0)


def _busy_from_http(e: urllib.error.HTTPError, info: Any, msg: str) -> WorkerBusy | None:
    """A 503/429 that says the worker is busy (a ``Retry-After`` header, a ``retry_after`` field or an error naming
    busy), as `WorkerBusy`; None for any other answer (a gate switched off, a machine that did not wake)."""
    if e.code not in (429, 503):
        return None
    doc = info if isinstance(info, dict) else {}
    ra: float | None = None
    header = (e.headers.get("Retry-After") if e.headers else None) or ""
    if header.strip().isdigit():
        ra = float(header.strip())
    elif _number(doc.get("retry_after"), zero=True):
        ra = float(doc["retry_after"])
    err = doc.get("error")
    tag = err if isinstance(err, str) else (str(err.get("kind") or err.get("message") or "") if isinstance(err, dict) else "")
    named = "busy" in tag.lower()
    if ra is None and not named and not doc.get("busy"):
        return None
    reason = doc.get("reason") if isinstance(doc.get("reason"), str) and doc.get("reason") else (msg or "busy")
    return WorkerBusy(str(reason)[:300], ra)


_CLIENTS: dict[RemoteConfig, Client] = {}


def shared_client(cfg: RemoteConfig) -> Client:
    """The one `Client` of this process for ``cfg`` (one URL, token, timeouts): every selection and cache key of a run
    shares it, so the worker is probed (and woken) at most once per run."""
    c = _CLIENTS.get(cfg)
    if c is None:
        c = _CLIENTS[cfg] = Client(cfg)
    return c


def reset_clients() -> None:
    """Forget every shared client and its health answer (tests; a long-lived process that wants a fresh probe)."""
    _CLIENTS.clear()


def _lines(r: Any) -> Iterator[dict]:
    for raw in r:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError as e:
            raise EngineError("protocol", redact_url(f"remote worker sent a line that is not JSON: {line[:200]!r}")) from e
        if not isinstance(obj, dict):
            raise EngineError("protocol", redact_url(f"remote worker sent a line that is not an object: {line[:200]!r}"))
        yield obj


# ------------------------------------------------------------------------------------------------- the engine
def _gate(
    engine: Engine, accel: str, env: Mapping[str, str], remote: str, families: Sequence[str] | None, decision: dict | None = None
) -> tuple[list[RemoteConfig], str] | None:
    """``(configs, model backend of accel)`` when a configured worker may run ``engine`` at all, else None: the profile
    did not switch it off, a worker is set up (``RUSHES_REMOTE_URL`` or paired, `configs_from_env`), the family is
    allowed (environment and profile), the engine
    is in-process with a GPU backend and ``hardware.accel`` is not ``cpu``. ``remote = "on"`` (the user chose the
    worker): ``hardware.accel`` speaks for this machine only, and the worker offers what it has."""
    if remote == "off" or (decision or {}).get("computer") == "local":
        return None
    m = engine.manifest
    if m.isolation != "inproc" or (families and m.family not in families):
        return None
    if not any(b != "cpu" for b in m.backends):
        return None  # a CPU-only engine gains nothing remotely
    if SERVING.get() or os.environ.get(SERVING_ENV):
        return None  # this is another device's work: it is done here and never sent on
    cfgs = [c for c in configs_from_env(env) if c.families is None or m.family in c.families]
    if computer := (decision or {}).get("computer"):
        cfgs = [c for c in cfgs if (c.worker_id or "env") == computer]
    if not cfgs:
        return None
    from ..hardware import model_backend  # noqa: PLC0415

    acc = "auto" if remote == "on" else model_backend(accel or "auto")
    if acc == "cpu":
        return None
    return cfgs, acc


def offers(
    engine: Engine,
    accel: str,
    env: Mapping[str, str] = os.environ,
    *,
    remote: str = "auto",
    families: Sequence[str] | None = None,
    decision: dict | None = None,
) -> bool:
    """The configured worker advertises a GPU backend for ``engine`` (same id and version) that ``hardware.accel``
    allows (any under ``auto``; only that one when it names a model backend). Engine selection counts such an engine
    as available even when no local backend passes its probe. Never raises and never waits for a busy worker: a busy
    worker answers from its last known health (K2), so a cache key and the run choose the same engine (a refusal at run
    time then goes to the local choice, `BoundEngine.local`). It asks the worker's health once per process, so a
    worker that does not answer may run the wake hook (``RUSHES_REMOTE_WAKE``) once, as engine selection always did."""
    g = _gate(engine, accel, env, remote, families, decision)
    if g is None:
        return False
    cfgs, acc = g
    for cfg in cfgs:
        rb = all_remote_backends(engine, shared_client(cfg), decision)
        if rb if acc not in ENGINE_BACKENDS else [b for b in rb if b == PREFIX + acc]:
            return True
    return False


def engine_matches(manifest: Manifest, info: Mapping[str, Any]) -> bool:
    """Engine versions can be fingerprints of the code, so only an exact match counts."""
    return info.get("version") == manifest.version


def all_remote_backends(engine: Engine, client: Client, decision: dict | None = None) -> tuple[str, ...]:
    """Every ``remote:<b>`` backend the worker offers for this engine (same id and version), GPU only, or ``()``."""
    if engine.manifest.id in client.blocked_engines:
        return ()
    try:
        h = client.health_or_known()
    except EngineError:
        return ()
    m = engine.manifest
    if (why := _rushes_mismatch(client, h)) is not None:
        if "rushes" not in client.said_mismatches:
            client.said_mismatches.add("rushes")
            log(f"remote: {why}")
        return ()
    info = (h.get("engines") or {}).get(m.id) or {}
    if not engine_matches(m, info):
        if info and m.id not in client.said_mismatches:
            client.said_mismatches.add(m.id)
            log(f"remote: {_version_mismatch(m, info, client.cfg)}")
        return ()
    if decision and not model_pin.matches(info, decision):
        return ()
    off = client.cfg.off  # the devices the user switched off on this worker
    tested = (decision or {}).get("backend")
    return tuple(
        PREFIX + b
        for b in info.get("backends") or ()
        if b != "cpu" and b in ENGINE_BACKENDS and b not in off and (not tested or b == tested)
    )


def _rushes_mismatch(client: Client, health: Mapping[str, Any]) -> str | None:
    """Why a paired worker gets no pieces because it runs another Rushes version (docs/how-to/two-computers.md), or
    None. Only a paired worker (``pin``): the one ``RUSHES_REMOTE_URL`` names is compared by engine version only, as
    docs/remote-workers.md says."""
    if not client.cfg.pin:
        return None
    from .. import __version__  # noqa: PLC0415
    from ..workers import update_side  # noqa: PLC0415

    theirs = str(health.get("version") or "")
    side = update_side(theirs, __version__)
    if side is None and theirs:
        return None
    shown = printable(redact_url(theirs or "unknown"), 80)
    return (
        f"the device {display_url(client.cfg.url)} runs Rushes {shown} and this computer {__version__}: update {side or 'both'}"
    )


def _version_mismatch(manifest: Manifest, worker_info: Mapping[str, Any], cfg: RemoteConfig) -> str:
    if cfg.pin:
        return ENGINE_UPDATE
    worker_version = printable(redact_url(str(worker_info.get("version") or "unknown")), 80)
    client_version = printable(redact_url(str(manifest.version)), 80)
    return f"worker {manifest.id} version {worker_version}, client {client_version}: update the worker"


def remote_backends(engine: Engine, client: Client, decision: dict | None = None) -> tuple[str, ...]:
    """``("remote:<b>",)`` for the worker's best GPU backend for this engine (same id and version), or ``()``."""
    return all_remote_backends(engine, client, decision)[:1]


def machine_label(client: Client) -> str:
    """The worker's machine as its health reports it (``machine``, a short text such as the GPU's name); never a
    host name or address. ``"remote worker"`` when the worker does not say."""
    try:
        m = client.health_or_known().get("machine")
    except EngineError:
        return "remote worker"
    return redact_url(m.strip())[:80] if isinstance(m, str) and m.strip() else "remote worker"


def computer_id(client: Client) -> str:
    """The worker's id in `rushes.workers`; ``env`` for the one ``RUSHES_REMOTE_URL`` names."""
    return str(getattr(client.cfg, "worker_id", "") or "env")


def computer_name(client: Client) -> str:
    """What the user calls the worker: the name given here, else the one it reports, else its graphics card or address."""
    from .. import settings, workers  # noqa: PLC0415

    wid = computer_id(client)
    chosen = settings.computer_names().get("env") if wid == "env" else (workers.find(wid) or {}).get("name")
    health = getattr(client, "_known", None) or (client._health[1] if getattr(client, "_health", None) else {})
    try:
        health = health or client.health_or_known()
    except EngineError:
        health = {}
    reported = [health.get(k) for k in ("computer", "machine")]
    found = next((x for x in (chosen, *reported) if isinstance(x, str) and x.strip()), "") or display_url(client.cfg.url)
    return printable(redact_url(found), 60)


class Ledger:
    """What each worker did in one stage, and why one did nothing: ``mesh`` of the stage record, by worker id."""

    def __init__(self, record: Callable[[], dict] | None = None, notice: Callable[..., None] | None = None):
        self._record, self._notice = record, notice
        self._lock = threading.Lock()

    def _row(self, client: Client) -> dict[str, Any] | None:
        if self._record is None:
            return None
        return self._record().setdefault("mesh", {}).setdefault(computer_id(client), {"name": computer_name(client)})

    def joined(self, client: Client, engine: str) -> None:
        with self._lock:
            row = self._row(client)
            if row is not None:
                row.setdefault("engines", {}).setdefault(engine, {"pieces": 0, "frames": 0, "seconds": 0.0})
                row.get("left_out", {}).pop(engine, None)

    def did(self, client: Client, engine: str, frames: float, seconds: float) -> None:
        self.joined(client, engine)
        with self._lock:
            row = self._row(client)
            if row is not None:
                got = row["engines"][engine]
                got["pieces"] += 1
                got["frames"] += int(frames)
                got["seconds"] = round(got["seconds"] + seconds, 1)

    def could(self, client: Client, models: Sequence[str]) -> None:
        """The worker works with a smaller model than its GPU would take, because it lacks ``models``."""
        if self._notice is not None:
            row = model_missing(client, models)
            self._notice(f"{row['why']}, which its graphics card can run. A smaller one is used.", row["fix"], row["models"])

    def idle(self, client: Client, engine: str, why: dict[str, Any], *, say: bool = True) -> None:
        """The worker makes no piece of ``engine`` in this stage. ``why``: `left_out`'s ``code``, ``why`` and ``fix``."""
        with self._lock:
            row = self._row(client)
            if row is None or row.setdefault("left_out", {}).get(engine) == why:
                return
            row["left_out"][engine] = dict(why)
        if say and self._notice is not None:
            self._notice(f"{why['why']}. This step runs without it.", why.get("fix") or "", why.get("models"))


def device_memory_gb(client: Client, backend: str) -> float | None:
    """Total memory in GB of the worker's GPU for ``backend`` as its health reports it; None when the worker does not
    say (an older worker) or does not answer."""
    try:
        mem = (client.health_or_known().get("device_memory_gb") or {}).get(backend)
    except (EngineError, AttributeError):
        return None
    return float(mem) if isinstance(mem, (int, float)) and not isinstance(mem, bool) and mem > 0 else None


def worker_for(
    engine: Engine,
    *,
    remote: str = "auto",
    env: Mapping[str, str] = os.environ,
    client: Client | None = None,
) -> tuple[RemoteEngine, tuple[str, ...], str] | None:
    """``(RemoteEngine, every remote backend it offers, machine label)`` for a configured worker, or None.

    The same gate as `wrap` (``hardware.remote`` not ``off``, ``RUSHES_REMOTE_URL`` set, family allowed, in-process
    engine with a GPU backend) but for every backend, not only the best: what ``rushes bench`` measures. ``client``
    replaces the one built from the environment (tests)."""
    if remote == "off":
        return None
    m = engine.manifest
    if client is None:
        try:
            cfg = config_from_env(env)
        except ValueError:
            return None
        if cfg is None or (cfg.families is not None and m.family not in cfg.families):
            return None
        client = shared_client(cfg)
    if m.isolation != "inproc" or not any(b != "cpu" for b in m.backends):
        return None
    rb = all_remote_backends(engine, client)
    return (RemoteEngine(engine, client), rb, machine_label(client)) if rb else None


@dataclass
class _TinyCall:
    req: Any
    ctx: EngineCtx
    wait_s: int
    timings: Any
    done: threading.Event = dataclasses.field(default_factory=threading.Event)
    result: Any = None
    error: BaseException | None = None


class LeaseExpired(EngineError):
    """The worker ended a job because its lease expired (no heartbeat in time) although this client did not cancel it:
    `RemoteEngine` leases the request again instead of failing the stage."""


class MissingInput(EngineError):
    """The worker no longer has a file this client sent it (its owner removed the copies, or the disk needed the room):
    `RemoteEngine` sends it again. Not the request's fault, so when that does not help the run goes on elsewhere."""


class RemoteEngine:
    """Wraps a local engine: ``remote:<b>`` backends run on the worker, every other backend runs the local engine.

    ``policy`` says what a busy worker means (default ``fallback``: raise at once, as before K2; `select` passes the
    profile's), ``notify`` gets a line for the progress events, ``local`` are the local backends after the remote one
    (the first is where a fallback goes, for the notice and its estimate), ``warn`` gets the worker's warnings."""

    _infer_s = 0.0  # seconds the worker says its model ran for this wrapper's jobs
    _span: tuple[float, float] | None = None  # first upload .. last download of those jobs

    def __init__(
        self,
        inner: Engine,
        client: Client,
        *,
        policy: BusyPolicy | None = None,
        notify: Callable[[str], None] | None = None,
        local: Sequence[str] = (),
        warn: Callable[[str], None] | None = None,
        members: Sequence[Client] = (),
        resume: Callable[[], None] | None = None,
        ledger: Ledger | None = None,
        decision: dict | None = None,
        stop_missing: bool = False,
    ):
        self.pin = model_pin.identity(decision) if decision else None
        self.stop_missing = stop_missing
        self.inner = inner
        self.ledger = ledger or Ledger()
        self.outside: tuple[tuple[Client, dict[str, Any]], ...] = ()  # the workers that take no piece of it, and why
        self.client = client  # the leading worker (`_lead`): its health answers for keys, model choice and labels
        # Every worker that runs this engine's pieces: ``client`` and the ``members`` that offer the same engine with
        # the same output choices (`wrap`), so a piece's key and pixels never depend on which one ran it.
        self.members: list[Client] = [client, *(c for c in members if c is not client)]
        self.policy = policy or BusyPolicy(mode="fallback")
        self.notify = notify or (lambda s: None)
        self.warn = warn or (lambda s: None)
        self.resume = resume or (lambda: None)  # a wait that ``notify`` announced is over
        self._warned: set[str] = set()  # the worker's warnings already passed on: each piece repeats them
        self._batches: set[int] = set()  # inference batch widths the worker actually used (diagnostics only)
        self.local = tuple(local)
        self._tiny_lock = threading.Condition()
        self._tiny_pending: dict[tuple, list[_TinyCall]] = {}
        self._cancelled = threading.Event()
        self._slots = {id(c): threading.BoundedSemaphore(IN_FLIGHT) for c in self.members}
        self._freed = threading.Condition()
        self._out: set[int] = set()  # workers that stopped answering in this run: their pieces went to the others
        self._boards: dict[str, lanes.Board] = {}  # several workers: who makes the next piece, per model
        self._attempts: dict[threading.Event, Client] = {}  # pieces at a pool's workers, each with its own way to stop
        self._ahead: Callable[[], float] = lambda: 0.0
        self.uploaded: Callable[[], None] = lambda: None  # a single worker's inputs are there (`Processors`)
        self._pieces: dict[str, int] = {}
        self._busy_lock = threading.Lock()

    @property
    def lanes(self) -> int:
        """How many workers share this engine's pieces: a stage keeps that many more pieces in flight."""
        return len(self.members)

    def expect(self, ahead: Callable[[], float]) -> None:
        """``ahead()``: frames of this stage that have not come here yet. A slower worker gets a piece only while there is
        enough left for the others (`rushes.engines.lanes`)."""
        self._ahead = ahead
        for board in list(self._boards.values()):
            board.ahead = ahead

    def _work(self, ctx: EngineCtx) -> str:
        """What a learned speed belongs to: the engine and, when it has several, the model."""
        model = ctx.params.get("model") if isinstance(ctx.params, dict) else None
        return f"{self.manifest.id}:{model}" if model else self.manifest.id

    def _board(self, ctx: EngineCtx) -> lanes.Board:
        what, backend = self._work(ctx), ctx.backend[len(PREFIX) :]
        with self._busy_lock:
            board = self._boards.get(what)
            if board is None:
                rows = []
                for c in self.members:
                    cid = computer_id(c)
                    per = lanes.known(cid, what)
                    rows.append(
                        lanes.Lane(
                            str(id(c)),
                            per or lanes.budget(self.manifest.id),
                            places=IN_FLIGHT,
                            measured=per is not None,
                            upload=lanes.known(cid, "upload") or lanes.UPLOAD_BYTES_S,
                            memory=device_memory_gb(c, backend) or 0.0,
                            gone=id(c) in self._out,
                        )
                    )
                board = self._boards[what] = lanes.Board(rows)
                board.ahead = self._ahead
            return board

    def _able(self, ctx: EngineCtx) -> list[Client]:
        """The members that say they have the models of this request (or say nothing of models)."""
        from .ports import required_models  # noqa: PLC0415

        needed = required_models(self.inner, ctx.params, ctx.backend[len(PREFIX) :])
        out = []
        for c in self.members:
            missing = missing_models(self.manifest.id, needed, c)
            if missing:
                self.ledger.idle(c, self.manifest.id, model_missing(c, missing))
            else:
                out.append(c)
        return out or list(self.members)  # none has it: the worker's own error says so

    @contextlib.contextmanager
    def _in_flight(self, ctx: EngineCtx) -> Iterator[Client]:
        """The one worker; a matte waits for one of its `IN_FLIGHT` places, other families take none."""
        if self.manifest.family != "matte":
            yield self.client
            return
        while not self._slots[id(self.client)].acquire(blocking=False):
            self._check_cancelled(ctx)
            with self._freed:
                self._freed.wait(0.2)
        t0 = time.monotonic()
        try:
            self._check_cancelled(ctx)
            yield self.client
        finally:
            self._spanned(t0)
            self._slots[id(self.client)].release()
            with self._freed:
                self._freed.notify_all()

    def _spanned(self, t0: float) -> None:
        with self._busy_lock:
            self._span = (min(t0, self._span[0]) if self._span else t0, time.monotonic())

    def _measured(self, client: Client, seconds: float, frames: int | None) -> None:
        with self._busy_lock:
            label = display_url(client.cfg.url)
            self._pieces[label] = self._pieces.get(label, 0) + 1
        self.ledger.did(client, self.manifest.id, frames or 1, seconds)

    # ---- several workers
    def _pooled(self, req: Any, ctx: EngineCtx, wait_s: int, timings: Any, frames: int | None, recheck: bool) -> Any:
        """One try of a piece on the worker that finishes it earliest (`rushes.engines.lanes`). When it is late there and
        a faster worker has nothing left to do, that one starts it over and the first copy done is kept."""
        blobs: dict[str, Path] = {}
        encode_value(req, blobs)
        able = self._able(ctx)
        send = {str(id(c)): self._bytes_to_send(c, blobs) for c in able}
        board = self._board(ctx)
        piece = board.arrive(frames or 1, send, [str(id(c)) for c in able])
        if (arrived := lanes.ARRIVED.get()) is not None:
            arrived(float(frames or 1))
        try:
            while board.placed(piece) is None:
                self._check_cancelled(ctx)
                with board.changed:
                    board.changed.wait(0.2)
            self._check_cancelled(ctx)
        except BaseException:
            board.leave(piece)
            raise
        t0, over, lock, first = time.monotonic(), threading.Event(), threading.Lock(), threading.Event()
        won: list[Any] = []

        def second() -> None:
            while not over.wait(1.0):
                copy = board.second(piece)
                if copy is None:
                    if piece.copied:
                        return
                    continue
                scratch = ctx.scratch / f"copy-{uuid.uuid4().hex}"
                scratch.mkdir()
                there = self._member(copy)
                ctx.log(f"{computer_name(there)} also makes a piece that is late on {computer_name(client)}")
                try:
                    got = self._attempt(board, copy, req, dataclasses.replace(ctx, scratch=scratch), wait_s, None, False, over)
                except BaseException as e:  # noqa: BLE001 - the first copy is still being made
                    if not over.is_set():
                        ctx.log(f"the second copy of a piece failed ({e})")
                    return
                with lock:
                    if over.is_set():
                        return
                    won.append(got)
                    over.set()
                client.cancel_all(first, "another device finished this piece first")
                return

        client = self._member(piece)
        racer = threading.Thread(target=contextvars.copy_context().run, args=(second,), daemon=True, name="rushes-second-copy")
        racer.start()
        try:
            res = self._attempt(board, piece, req, ctx, wait_s, timings, recheck, first)
            with lock:
                if not won:
                    over.set()
                    return res
        except EngineError as e:
            with lock:
                running = not over.is_set() and piece.copied
            if running:
                racer.join()  # the other copy is all that is left of this piece
                if won and e.kind in ("unavailable", "oom"):
                    (self._full(client, e, ctx) if e.kind == "oom" else self._lose(client, e))
            if not won:
                raise
        finally:
            over.set()
            self._stop_attempts(over, "another device finished this piece first")
            racer.join(timeout=10)
            self._spanned(t0)
        return won[0]

    def _member(self, piece: lanes.Piece) -> Client:
        assert piece.lane is not None
        return next(c for c in self.members if str(id(c)) == piece.lane.key)

    def _attempt(
        self,
        board: lanes.Board,
        piece: lanes.Piece,
        req: Any,
        ctx: EngineCtx,
        wait_s: int,
        timings: Any,
        recheck: bool,
        stop: threading.Event,
    ) -> Any:
        """The piece on the worker of its lane; ``stop`` ends this copy alone."""
        client, t0, done = self._member(piece), time.monotonic(), False
        cold = not piece.lane.measured if piece.lane is not None else False
        if board.elsewhere(piece):
            ctx = dataclasses.replace(ctx, must_fit=True)
        with self._busy_lock:
            self._attempts[stop] = client
        try:
            if recheck:
                client.ping()
            ready = functools.partial(board.ready, piece)
            res = self._transfer(
                client, req, ctx, wait_s, timings, recheck=recheck, stop=stop, sent=ready, loaded=ready if cold else None
            )
            done = True
        except EngineError as e:
            e.at = client  # type: ignore[attr-defined]  # which worker it was: another may have made the piece before
            if e.kind in ("unavailable", "oom") and not stop.is_set() and not self._cancelled.is_set():
                board.lose(str(id(client)))  # before its place is free, so no waiting piece goes there (`_lose` says it)
            raise
        finally:
            with self._busy_lock:
                self._attempts.pop(stop, None)
            learned = board.leave(piece, done=done)
        if learned is not None:
            lanes.learn(computer_id(client), self._work(ctx), learned)
        self._measured(client, time.monotonic() - t0, int(piece.frames))
        return res

    def _stop_attempts(self, stop: threading.Event | None, reason: str) -> None:
        with self._busy_lock:
            found = [(ev, c) for ev, c in self._attempts.items() if stop is None or ev is stop]
        for ev, c in found:
            c.cancel_all(ev, reason)

    @staticmethod
    def _bytes_to_send(client: Client, blobs: Mapping[str, Path]) -> float:
        """Bytes this worker does not hold. A small file is only looked up in what this run sent."""
        total = 0.0
        for sha, path in blobs.items():
            size = path.stat().st_size
            try:
                held = sha in client._have or (size > 2 * CHUNK_BYTES and client.has_blob(sha))
            except EngineError:
                held = False
            total += 0 if held else size
        return total

    def _lose(self, client: Client, e: EngineError) -> bool:
        """``client`` stopped answering (or refuses now): True when another worker is still there to take its pieces,
        said once per worker; False when it was the last one."""
        with self._busy_lock:
            if len(self.members) < 2:
                return False
            first = id(client) not in self._out
            self._out.add(id(client))
            last = len(self._out) >= len(self.members)
            if last:
                self._out.clear()
            boards = list(self._boards.values())
        for board in boards:
            for c in self.members if last else (client,):
                board.lanes[str(id(c))].gone = not last
        if last:
            return False
        if first:
            msg = f"{computer_name(client)} stopped answering ({printable(e.message, 200)}); its pieces go to the other devices"
            log(f"WARNING: {self.manifest.id}: {msg}")
            self.warn(msg)
        return True

    def _full(self, client: Client, e: EngineError, ctx: EngineCtx) -> bool:
        """``client`` has too little GPU memory for this model: it gets no more pieces of it in this step, and keeps its
        other work. True when another device can still make them."""
        board = self._board(ctx)
        with board.changed:
            able = [board.lanes[str(id(c))] for c in self._able(ctx)]
            left = any(not lane.gone for lane in able)
            if not left:
                for lane in able:  # the next model, or the next step of this one, may ask again
                    lane.gone = lane.key in {str(i) for i in self._out}
        name, what = computer_name(client), str(ctx.params.get("model") or self.manifest.id)
        why = f"{name} has too little free graphics memory for {what}"
        row = {"code": "no_memory", "why": why, "fix": f"Close programs that use the graphics card of {name}"}
        self.ledger.idle(client, self.manifest.id, row, say=False)
        if left:
            log(f"{self.manifest.id}: {why} ({printable(e.message, 200)}); its pieces go to the other devices")
            self.warn(f"{why}; its pieces go to the other devices")
        return left

    def _on_diagnostics(self, found: dict) -> None:
        if isinstance(found.get("ran"), dict):
            self._ran = dict(found["ran"])
        seconds = found.get("inference_seconds")
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 <= seconds < math.inf:
            with self._busy_lock:
                self._infer_s += seconds
        batches = found.get("inference_batches")
        if isinstance(batches, list):
            self._batches.update(b for b in batches if isinstance(b, int) and not isinstance(b, bool) and 0 < b <= 32)

    def run_diagnostics(self) -> dict[str, Any]:
        """For the stage's engine record (`BoundEngine.note_engine`): the worker's inference batch widths so far, and the
        share of the time from the first upload to the last download in which its model ran (``worker_gpu_busy``, the
        mean over the workers), and with several workers how many pieces each one made (``worker_pieces``)."""
        out: dict[str, Any] = {"ran": self._ran} if getattr(self, "_ran", None) else {}
        infer, span = self._infer_s, self._span
        wall = span[1] - span[0] if span else 0.0
        lanes = max(1, len(getattr(self, "members", ())))
        if 0 < infer <= wall * lanes:  # one model gate per worker: more is a wrong clock, not a share
            out["worker_gpu_busy"] = round(infer / wall / lanes, 3)
        if lanes > 1 and self._pieces:  # which worker ran how many pieces: never in a key
            out["worker_pieces"] = dict(sorted(self._pieces.items()))
        return {**out, "worker_inference_batches": sorted(self._batches, reverse=True)} if self._batches else out

    def for_frame_batch(self) -> RemoteEngine:
        """Share worker availability and measurements, with a separate cancellation owner for each batch."""
        batch = copy.copy(self)
        batch._cancelled = threading.Event()
        batch._attempts = {}
        return batch

    def cancel_all(self, reason: str = "the run was cancelled") -> None:
        """Stop this wrapper's current and not-yet-posted jobs, including a call still uploading its blobs."""
        for c in self.members:
            c.cancel_all(self._cancelled, reason)
        self._stop_attempts(None, reason)

    @contextlib.contextmanager
    def keep_alive(self) -> Iterator[None]:
        """Keep the worker's idle timer fresh between jobs, even during long local frame processing."""
        stop = threading.Event()

        def ping() -> None:
            while not stop.wait(max(0.1, self.client.cfg.heartbeat_s)) and not self._cancelled.is_set():
                for c in self.members:
                    with contextlib.suppress(EngineError, OSError, http.client.HTTPException):
                        c.ping()

        thread = threading.Thread(target=ping, daemon=True, name="rushes-matte-ping")
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join(timeout=4)

    def _check_cancelled(self, ctx: EngineCtx, stop: threading.Event | None = None) -> None:
        if stop is not None and stop.is_set():
            raise self.client._cancelled_here(stop, "another device finished this piece first")
        if self._cancelled.is_set() or ctx.cancelled():
            raise self.client._cancelled_here(self._cancelled, "the remote job was cancelled before it started")

    def _on_wait(self, e: WorkerBusy, pause: float, left: float) -> None:
        msg = wait_message(e, pause, left)
        log(f"{self.manifest.id}: {msg}")
        self.notify(msg)

    @property
    def manifest(self) -> Manifest:
        return self.inner.manifest

    def probe(self, backend: str) -> bool:
        if not backend.startswith(PREFIX):
            return self.inner.probe(backend)
        try:
            return backend in remote_backends(self.inner, self.client)
        except Exception:  # noqa: BLE001 - a probe never raises
            return False

    def resolve_params(self, params: dict, backend: str) -> tuple[dict, str]:
        """The wrapped engine's resolver. For a ``remote:<b>`` backend it chooses for the worker's GPU: the device
        memory its health reports stands in for this machine's (`hardware.assume_device_memory`), and unknown memory
        is the resolver's own unknown-memory choice. An engine-specific remote resolver may also consume advertised
        capabilities (BiRefNet uses the worker's fp16 converter availability). Thus ``"auto"`` values are concrete
        before the cache key, stage record and request exist; the worker never resolves them on its own."""
        resolve = getattr(self.inner, "resolve_params", None)
        if resolve is None:
            return dict(params), ""
        if not backend.startswith(PREFIX):
            return resolve(params, backend)
        from .. import hardware  # noqa: PLC0415

        b = backend[len(PREFIX) :]
        with hardware.assume_device_memory(b, device_memory_gb(self.client, b)):
            remote_resolve = getattr(self.inner, "remote_resolve_params", None)
            if callable(remote_resolve):
                out, why = remote_resolve(params, b, self.cache_material(backend))
            else:
                out, why = resolve(params, b)
        return out, (f"{machine_label(self.client)}: {why}" if why else "")

    def cache_material(self, backend: str) -> dict[str, Any]:
        """The worker's output-affecting choices, advertised by health and folded into client cache fingerprints."""
        from .ports import engine_cache_material, remote_engine_cache_material  # noqa: PLC0415

        if not backend.startswith(PREFIX):
            return engine_cache_material(self.inner, backend)
        worker_backend = backend[len(PREFIX) :]
        try:
            answer = self.client.health_or_known()
            info = (answer.get("engines") or {}).get(self.manifest.id) or {}
            material = (info.get("cache_material") or {}).get(worker_backend)
            if isinstance(material, dict):
                return material
        except (AttributeError, EngineError):
            # A first-ever busy answer has no worker facts. Use the configured/default choice below: a transient busy
            # state must not change the stage key, and a later known health answer can supply a recorded worker choice.
            pass
        from .. import hardware  # noqa: PLC0415

        with hardware.assume_device_memory(worker_backend, device_memory_gb(self.client, worker_backend)):
            return remote_engine_cache_material(self.inner, worker_backend)

    def request_cache_material(
        self, req: Any, backend: str, params: dict[str, Any], advertised: dict[str, Any]
    ) -> dict[str, Any]:
        """Turn worker settings advertised before a run into request-specific output material."""
        get = getattr(self.inner, "remote_request_cache_material", None)
        if not backend.startswith(PREFIX) or not callable(get):
            return advertised
        return get(req, backend[len(PREFIX) :], params, advertised)

    def run(self, req: Any, ctx: EngineCtx) -> Any:
        if not ctx.backend.startswith(PREFIX):
            return self.inner.run(req, ctx)
        try:
            return self.client.while_busy(lambda w: self._run_remote(req, ctx, w), self.policy, self._on_wait, self.resume)
        except WorkerBusy as e:
            self.client.mark_busy(e)
            if self.policy.mode == "fail":
                raise busy_failure(e) from e
            waited, policy, rid, err = self.client.waited, self.policy, self.manifest.id, e  # `e` ends with the block

            def renotice(engine_id: str, backend: str) -> dict:
                n = busy_notice(engine_id, req, ctx.backend, backend, err, policy, waited)
                return {**n, "engine": rid}

            e.renotice = renotice
            if self.local:
                e.notice = renotice(rid, self.local[0])
                log(f"WARNING: {rid}: {e.notice['message']}")
                self.notify(e.notice["message"])
            else:  # no local backend here: the stage's local engine choice (`BoundEngine.to_local`) says where it went
                e.notice = renotice(rid, "a local engine")
            raise
        except EngineError as e:
            if self.pin and e.kind == "unavailable" and (self.stop_missing or self.policy.mode == "fail"):
                e.fallback = False
            raise

    def _run_remote(self, req: Any, ctx: EngineCtx, wait_s: int) -> Any:
        """Send ``req`` to the worker. An engine with a ``remote_split`` (``matte/birefnet``) sends its own, smaller
        request through it instead (only the proxy and the low-resolution result cross the network)."""
        split = getattr(self.inner, "remote_split", None)
        if callable(split):
            material = self.request_cache_material(req, ctx.backend, ctx.params, self.cache_material(ctx.backend))
            fixed = dataclasses.replace(ctx, cache_material=material)
            wire = fixed
            if self.manifest.id == "matte/birefnet" and "edge" in ctx.params:
                # The client chooses the crops. Existing workers take the same model inputs as always.
                wire = dataclasses.replace(fixed, params={k: v for k, v in ctx.params.items() if k != "edge"})
            return split(req, fixed, lambda r, timings: self._send(r, wire, wait_s, timings))
        return self._send(req, ctx, wait_s, None)

    def _send(self, req: Any, ctx: EngineCtx, wait_s: int, timings: Any) -> Any:
        """``timings`` (a `rushes.engines.matte.Timings` or None) gets the upload and download seconds."""
        matte_types = importlib.import_module("rushes.engines.matte")

        if isinstance(req, matte_types.MatteLowReq):
            try:
                threshold = max(0, int(os.environ.get("RUSHES_REMOTE_TINY_FRAMES") or 48))
            except ValueError:
                threshold = 48
            frames = getattr(timings, "frames", None)
            if isinstance(frames, int) and frames < threshold:
                return self._send_tiny(req, ctx, wait_s, timings)
        return self._send_one(req, ctx, wait_s, timings)

    def _send_tiny(self, req: Any, ctx: EngineCtx, wait_s: int, timings: Any) -> Any:
        """Coalesce concurrently prepared tiny matte proxies into one protocol-3 job and split its result."""
        matte_types = importlib.import_module("rushes.engines.matte")

        call = _TinyCall(req, ctx, wait_s, timings)
        key = (req.width, req.height, float(req.fps), req.batch, ctx.backend, json.dumps(ctx.params, sort_keys=True))
        with self._tiny_lock:
            pending = self._tiny_pending.setdefault(key, [])
            pending.append(call)
            leader = len(pending) == 1
            self._tiny_lock.notify_all()
            if leader:
                deadline = time.monotonic() + 0.05
                while len(pending) < 8 and time.monotonic() < deadline:
                    self._tiny_lock.wait(deadline - time.monotonic())
                group = self._tiny_pending.pop(key)
            else:
                group = []
        if leader:
            try:
                if len(group) == 1:
                    results = [self._send_one(req, ctx, wait_s, timings)]
                else:
                    count = sum(getattr(x.timings, "frames", 0) or 0 for x in group)
                    got = self._send_one(matte_types.MatteLowBatchReq([x.req for x in group]), ctx, wait_s, None, count)
                    if not isinstance(got, matte_types.MatteLowBatchRes) or len(got.results) != len(group):
                        raise EngineError("protocol", "remote worker returned the wrong number of tiny matte results")
                    results = got.results
                for item, result in zip(group, results, strict=True):
                    src = Path(result.alpha)
                    dst = item.ctx.scratch / f"alpha-lo-{uuid.uuid4().hex}.mkv"
                    # The next reply reuses the download name and opens it for writing.
                    shutil.move(src, dst)
                    item.result = dataclasses.replace(result, alpha=dst)
            except BaseException as e:  # every waiter sees the same batch failure
                for item in group:
                    item.error = e
            finally:
                for item in group:
                    item.done.set()
        call.done.wait()
        if call.error is not None:
            raise call.error
        return call.result

    def _send_one(self, req: Any, ctx: EngineCtx, wait_s: int, timings: Any, count: int = 0) -> Any:
        """Retry only the interrupted matte transfer, keeping its prepared proxy and any finished peers."""
        deadline = None
        delay = 1.0
        frames = getattr(timings, "frames", None)
        frames = frames if isinstance(frames, int) and frames > 0 else count or _span(req)[0]
        client = self.client
        starts = 0
        while True:
            try:
                if len(self.members) > 1:
                    return self._pooled(req, ctx, wait_s, timings, frames, deadline is not None)
                with self._in_flight(ctx) as client:
                    if deadline is not None:
                        client.ping()  # short timeout while offline, before attempting another large upload
                    t0 = time.monotonic()
                    res = self._transfer(client, req, ctx, wait_s, timings, recheck=deadline is not None)
                    self._measured(client, time.monotonic() - t0, frames)
                    return res
            except EngineError as e:
                # Several workers: one that stops answering, is busy or refuses gives its piece to the others at once.
                client = getattr(e, "at", client)
                lost = e.kind in ("unavailable", "oom") and not self._cancelled.is_set() and not ctx.cancelled()
                pooled = len(self.members) > 1
                if lost and (self._full(client, e, ctx) if pooled and e.kind == "oom" else self._lose(client, e)):
                    continue
                if lost and isinstance(e, ProviderCreationError) and starts < len(START_PAUSES_S):
                    self._pause_for_start(ctx, e, START_PAUSES_S[starts], starts + 1)
                    starts += 1
                    continue
                if not isinstance(e, WorkerDisconnected) or self.manifest.family != "matte":
                    raise
                now = self.client.now()
                if deadline is None:
                    deadline = now + RECONNECT_S
                    self.notify(f"Matte worker disconnected. Retrying for up to {RECONNECT_S:g} seconds.")
                if now >= deadline:
                    raise
                self._cancelled.wait(min(delay, deadline - now))
                self._check_cancelled(ctx)
                self.resume()
                delay = min(10.0, delay * 2)

    def _pause_for_start(self, ctx: EngineCtx, e: EngineError, pause: float, attempt: int) -> None:
        """Wait ``pause`` seconds before the piece goes to the worker again after its model did not start."""
        msg = (
            f"the worker could not start the model ({printable(e.message)}); trying it again in {pause:g} s "
            f"(try {attempt} of {len(START_PAUSES_S)})"
        )
        log(f"{self.manifest.id}: {msg}")
        self.notify(msg)
        self._cancelled.wait(pause)
        self._check_cancelled(ctx)
        self.resume()

    def _transfer(
        self,
        client: Client,
        req: Any,
        ctx: EngineCtx,
        wait_s: int,
        timings: Any,
        *,
        recheck: bool,
        stop: threading.Event | None = None,
        sent: Callable[[], None] | None = None,
        loaded: Callable[[], None] | None = None,
    ) -> Any:
        """Upload, run and download exactly one wire request (which may itself contain a tiny-piece batch) on ``client``.
        ``stop`` ends this request alone; ``sent`` hears that its inputs are there, ``loaded`` that the model is."""
        owner = stop or self._cancelled
        self._check_cancelled(ctx, stop)
        m = self.manifest
        silence_s = POOL_SILENCE_S if len(self.members) > 1 else 300.0  # another worker can take the piece
        blobs: dict[str, Path] = {}
        wire = encode_value(req, blobs)

        def upload(recheck: bool) -> None:
            """Every input on the worker. ``recheck`` (a re-lease): ask the worker again instead of trusting the memo,
            because it may have evicted a blob once the expired job's links were removed."""
            t0, amount = time.perf_counter(), 0
            for sha, path in blobs.items():
                if recheck:
                    client.forget_blob(sha)
                if not client.has_blob(sha):
                    ctx.log(redact_url(f"uploading {path.name} ({path.stat().st_size / 1e6:.1f} MB) to the remote worker"))
                    client.put_blob(sha, path, silence_s=silence_s, check=functools.partial(self._check_cancelled, ctx, stop))
                    amount += path.stat().st_size
                self._check_cancelled(ctx, stop)
            took = time.perf_counter() - t0
            if timings is not None:
                timings.add("upload", took)
            if amount >= lanes.TIMED_UPLOAD_BYTES and took > 0:
                self._timed_upload(client, amount / took)
            (sent or self.uploaded)()

        upload(recheck)  # a restarted worker may no longer have our inputs
        msg = {
            "rushes_worker": PROTOCOL,
            "rushes_worker_minor": PROTOCOL_MINOR,
            "engine": m.id,
            "version": m.version,
            "backend": ctx.backend[len(PREFIX) :],
            "params": ctx.params,
            "req": wire,
        }
        if self.pin:
            msg["model_pin"] = self.pin
        if ctx.must_fit:
            msg["must_fit"] = True  # an older worker ignores it and starts the job
        self._check_cancelled(ctx, stop)
        run_kw: dict[str, Any] = {"wait_s": wait_s}
        run_kw["cancelled"] = owner
        if ctx.utilization is not None:
            run_kw["on_utilization"] = ctx.utilization

        def on_warning(s: str) -> None:  # the worker's own warning (VRAM pressure): a run warning, not just a log line
            ctx.log(f"remote: warning: {s}")
            self.warn(s)

        def on_worker_warning(s: str) -> None:
            ctx.log(f"remote: warning: {s}")
            with self._busy_lock:
                first = s not in self._warned
                self._warned.add(s)
            if first:
                self.warn(s)

        run_kw["on_warning"] = on_worker_warning
        run_kw["on_diagnostics"] = self._on_diagnostics
        if len(self.members) > 1:  # another worker can take the piece: a silent one is gone sooner
            run_kw["idle_timeout"] = min(POOL_SILENCE_S, client.cfg.run_idle_timeout)

        def on_log(s: str) -> None:
            if loaded is not None and s == "model ready":
                loaded()
            ctx.log(f"remote: {s}")

        attempt = resent = 0
        while True:
            requested_job = uuid.uuid4().hex
            msg |= {"job": requested_job, "lease_s": client.cfg.lease_s}
            try:
                r = client.run(msg, on_log, **run_kw)
                break
            except MissingInput:
                if resent == RESENDS or self._cancelled.is_set() or ctx.cancelled():
                    raise
                resent += 1
                ctx.log("the remote worker no longer has the files of this job; sending them again")
                upload(True)
            except LeaseExpired as e:
                # Both sides are alive (the worker answered, this client still wants the job), but heartbeats were
                # late: lease the same request again under a new job id. Never a fallback to local backends.
                if attempt == LEASE_RETRIES or owner.is_set() or self._cancelled.is_set() or ctx.cancelled():
                    raise
                on_warning(
                    f"{e.message.removeprefix('remote worker: ')}; leasing it again (retry {attempt + 1} of {LEASE_RETRIES})"
                )
                attempt += 1
                upload(True)
        job = str(r.get("job") or "")
        if not re.fullmatch(r"[0-9a-f]{8,64}", job):
            raise EngineError("protocol", "remote worker result without a valid job id")
        if requested_job and job != requested_job:
            raise EngineError("protocol", "remote worker returned a different job id")
        try:
            if self.pin and r.get("model_pin") != self.pin:
                raise EngineError("protocol", "The worker did not confirm that it ran the selected model.")

            def fetch(kind: str, ref: dict) -> Path:
                if kind == "$blob":
                    raise EngineError("protocol", "remote worker result refers to an input blob")
                rel = safe_relpath(ref.get(kind, ""))
                local = ctx.scratch.joinpath(*rel.parts)
                if kind == "$dir":
                    for f in ref.get("files") or []:
                        sub = safe_relpath(f)
                        client.get_file(
                            job, f"{rel.as_posix()}/{sub.as_posix()}", local.joinpath(*sub.parts), silence_s=silence_s
                        )
                    local.mkdir(parents=True, exist_ok=True)
                else:
                    client.get_file(job, rel.as_posix(), local, silence_s=silence_s)
                return local

            t1 = time.perf_counter()
            res = decode_value(r.get("res"), fetch, self.trusted)
            if timings is not None:
                timings.add("download", time.perf_counter() - t1)
            return res
        finally:
            client.delete_job(job)

    def _timed_upload(self, client: Client, rate: float) -> None:
        cid = computer_id(client)
        before = lanes.known(cid, "upload")
        rate = rate if before is None else 0.5 * before + 0.5 * rate
        lanes.learn(cid, "upload", rate)
        for board in list(self._boards.values()):
            board.lanes[str(id(client))].upload = rate

    @property
    def trusted(self) -> tuple[str, ...]:
        """Modules a result type may come from: Rushes itself and the module that defines the wrapped engine."""
        fn = getattr(self.inner, "fn", None)
        mod = getattr(fn, "__module__", None) or type(self.inner).__module__
        return TYPE_PREFIXES + ((mod,) if mod else ())


def wrap(
    engine: Engine,
    backends: tuple[str, ...],
    accel: str,
    env: Mapping[str, str] = os.environ,
    *,
    remote: str = "auto",
    families: Sequence[str] | None = None,
    policy: BusyPolicy | None = None,
    notify: Callable[[str], None] | None = None,
    notices: list[dict] | None = None,
    probe: bool = False,
    warn: Callable[[str], None] | None = None,
    resume: Callable[[], None] | None = None,
    ledger: Ledger | None = None,
    decision: dict | None = None,
    stop_missing: bool = False,
) -> tuple[Engine, tuple[str, ...]]:
    """``(engine, backends)`` with the configured worker's backend first, or unchanged when no worker applies.

    ``remote`` and ``families`` are the profile's ``hardware.remote`` / ``hardware.remote_families``: ``off`` keeps
    every engine local whatever the environment says; a non-empty family list restricts on top of
    ``RUSHES_REMOTE_FAMILIES`` (a family must be in both). ``policy`` (default ``fallback``) applies when the worker's
    health answers busy: wait for it, or keep the engine local with a ``remote_busy`` notice appended to ``notices``
    (logged and sent to ``notify`` once per process), or raise `busy_failure`. ``warn`` gets the worker's own
    warnings during a job (its GPU memory is short, inference slowed down) for the run's warning events.

    ``probe`` (cache keys, `pipeline._engine_fp`): ask the health once, never wait, never fail. A busy worker keeps
    its remote backend in front, from its last known health answer (or as ``remote:<accel or gpu>`` without one), so
    a busy worker never changes a stage key: a cached re-run stays a hit, whatever the policy."""
    m = engine.manifest
    pol = policy or BusyPolicy(mode="fallback")
    named = (decision or {}).get("computer") not in (None, "", "local") and remote != "off"

    def missing(reason: str) -> None:
        if not probe and named and (stop_missing or pol.mode == "fail"):
            error = EngineError("unavailable", reason, fix="Check the selected computer or choose another in Local models.")
            error.fallback = False
            raise error

    g = _gate(engine, accel, env, remote, families, decision)
    if g is None:
        if named and not probe:
            reason = "The selected computer is unavailable for this job."
            missing(reason)
            _unused(m.id, accel, backends, "not_offered", reason, notices, warn)
        return engine, backends
    cfgs, acc = g
    say = notify or (lambda s: None)
    book = ledger or Ledger()
    if len(cfgs) > 1 and (
        pooled := _pool(engine, [shared_client(c) for c in cfgs], backends, acc, probe=probe, decision=decision)
    ):
        primary, rb, others, out = pooled
        if not probe:
            for c, why in out:
                book.idle(c, m.id, why, say=why["code"] != "switched_off")
            for c in (primary, *others):
                book.joined(c, m.id)
            most = _own_model(engine, primary, rb[0])[0] if getattr(engine, "_resolve", None) else math.inf
            for c in others:
                memory, lacks = _own_model(engine, c, rb[0]) if most < math.inf else (0.0, [])
                if lacks and memory > most:
                    book.could(c, lacks)
        rem = RemoteEngine(
            engine,
            primary,
            policy=pol,
            notify=say,
            local=backends,
            warn=warn,
            members=others,
            resume=resume,
            ledger=book,
            decision=decision,
        )
        rem.outside = tuple(out)
        return _front(engine, rem, rb, backends, acc)
    lead, nobody = shared_client(cfgs[0]), ""
    if not probe and len(cfgs) > 1:  # none can: `_unused` below warns about one that is on, the record names them all
        clients = [shared_client(c) for c in cfgs]
        for c in clients:
            book.idle(c, m.id, left_out(engine, c), say=False)
        if left_out(engine, lead)["code"] != "busy":  # a busy one may still be waited for
            lead, nobody = _nobody(engine, clients)
    rem = RemoteEngine(
        engine,
        lead,
        policy=pol,
        notify=say,
        local=backends,
        warn=warn,
        resume=resume,
        ledger=book,
        decision=decision,
        stop_missing=stop_missing and named,
    )
    if probe:
        try:
            rem.client.health()
        except WorkerBusy:
            if not decision and rem.client.known() is None:  # nothing kept: still a GPU backend in the key
                return _front(engine, rem, (PREFIX + (acc if acc in ENGINE_BACKENDS else "gpu"),), backends, acc)
        except EngineError as e:
            _say_local(rem.client, m.id, e, backends)
            return engine, backends
        return _front(engine, rem, remote_backends(engine, rem.client, decision), backends, acc, named)
    try:
        rem.client.health_for(pol, rem._on_wait, rem.resume)
    except WorkerBusy as e:
        if pol.mode == "fail":
            raise busy_failure(e) from e
        to = backends[0] if backends else "a local engine"
        n = busy_notice(m.id, None, PREFIX + (acc if acc in ENGINE_BACKENDS else "gpu"), to, e, pol, rem.client.waited)
        if notices is not None:
            notices.append(n)
        if not rem.client.warned:
            rem.client.warned = True
            log(f"WARNING: {m.id}: {n['message']}")
            say(n["message"])
        return engine, backends
    except EngineError as e:
        book.idle(rem.client, m.id, left_out(engine, rem.client), say=False)
        missing(e.message)
        _say_local(rem.client, m.id, e, backends)  # unreachable or refused: local backends, said once
        _unused(m.id, acc, backends, e.kind, nobody or e.message, notices, warn)
        return engine, backends
    rb = remote_backends(engine, rem.client, decision)
    if not rb:
        if decision and remote_backends(engine, rem.client):
            detail = not_confirmed(rem.client)
            kind, why, nobody = detail["code"], detail["why"], ""
        else:
            kind, why = why_not_offered(engine, rem.client)
            detail = left_out(engine, rem.client)
        missing(why)
        book.idle(rem.client, m.id, detail, say=False)
        _unused(m.id, _worker_gpu(engine, rem.client, acc), backends, kind, nobody or why, notices, warn)
    else:
        book.joined(rem.client, m.id)
    return _front(engine, rem, rb, backends, acc, named)


def _own_model(engine: Engine, client: Client, backend: str) -> tuple[float, list[str]]:
    """The worker's GPU memory, and which files it lacks of the model ``"auto"`` means on that GPU."""
    from .ports import required_models  # noqa: PLC0415

    gpu = backend[len(PREFIX) :]
    try:
        params, _ = RemoteEngine(engine, client).resolve_params(engine.manifest.param_defaults(), backend)
        lacks = missing_models(engine.manifest.id, required_models(engine, params, gpu), client)
    except EngineError:
        lacks = []
    return device_memory_gb(client, gpu) or 0.0, lacks


def _lead(engine: Engine, found: list[tuple[Client, tuple[str, ...]]]) -> list[tuple[Client, tuple[str, ...]]]:
    """``found`` with the worker in front whose GPU decides an engine's ``"auto"`` choices (the model) for the step: the
    one with the most memory that has the model its own GPU would take. The order they were paired in breaks ties only.
    Total memory, never a measured speed: the choice is part of the key and stays the same from run to run."""
    if len(found) < 2 or getattr(engine, "_resolve", None) is None:
        return found

    def rank(row: tuple[Client, tuple[str, ...]]) -> tuple[bool, float]:
        memory, lacks = _own_model(engine, row[0], row[1][0])
        return bool(lacks), -memory

    best = min(found, key=rank)
    return [best, *(row for row in found if row is not best)]


def _pool(
    engine: Engine, clients: Sequence[Client], backends: tuple[str, ...], acc: str, *, probe: bool, decision: dict | None = None
) -> tuple[Client, tuple[str, ...], list[Client], list[tuple[Client, dict[str, Any]]]] | None:
    """Several workers: ``(first, its remote backends, the others, those left out and why)`` of those that can run
    ``engine`` now, or None when none can (then `wrap` asks the first configured one as it always did: its busy policy, its notices).

    A busy worker is not waited for while another one answers; for a key (``probe``) one with a kept health answer
    counts, as with one worker. Another worker joins only with the same best GPU backend and the same output choices
    (`cache_material` without the `PERFORMANCE_MATERIAL` keys) as the leading one (`_lead`): a piece's key and pixels are the same whichever worker
    ran it."""
    from .ports import PERFORMANCE_MATERIAL  # noqa: PLC0415

    found: list[tuple[Client, tuple[str, ...]]] = []
    out: list[tuple[Client, dict[str, Any]]] = []
    for c in clients:
        try:
            c.health()
        except WorkerBusy as e:
            if not probe or c.known() is None:
                out.append((c, left_out(engine, c, e)))
                continue
        except EngineError as e:
            out.append((c, left_out(engine, c, e)))
            continue
        rb = remote_backends(engine, c, decision)
        if decision and not rb and remote_backends(engine, c):
            out.append(
                (
                    c,
                    not_confirmed(c),
                )
            )
            continue
        if rb and _order(rb, backends, acc) is not None:
            found.append((c, rb))
        else:
            out.append((c, left_out(engine, c)))
    if not found:
        return None

    def material(c: Client, b: str) -> dict:
        got = RemoteEngine(engine, c).cache_material(b)
        return {k: v for k, v in got.items() if k not in PERFORMANCE_MATERIAL}

    found = _lead(engine, found)
    (first, rb), others = found[0], []
    want = material(first, rb[0])
    for c, crb in found[1:]:
        if crb[0] == rb[0] and material(c, rb[0]) == want:
            others.append(c)
            continue
        name, lead = computer_name(c), computer_name(first)
        why = f"{name} would make other pictures than {lead} ({crb[0][len(PREFIX) :]} beside {rb[0][len(PREFIX) :]})"
        fix = f"One step never mixes them. To let {name} do it, switch {lead} off for a run"
        out.append((c, {"code": "other_pictures", "why": why, "fix": fix}))
        if c not in _SAID_APART:
            _SAID_APART.add(c)
            log(f"remote: {display_url(c.cfg.url)} is not used for {engine.manifest.id}: it would make other pixels "
                f"({crb[0]} and {printable(json.dumps(material(c, crb[0]), sort_keys=True), 120)}) than "
                f"{display_url(first.cfg.url)}")  # fmt: skip
    return first, rb, others, out


_SAID_APART: weakref.WeakSet[Client] = weakref.WeakSet()


def missing_models(engine_id: str, needed: Sequence[str], client: Client) -> list[str]:
    """The registry models of ``needed`` that the worker says it lacks; [] when it does not say what it has."""
    try:
        has = ((client.health_or_known().get("engines") or {}).get(engine_id) or {}).get("models")
    except (AttributeError, EngineError):
        return []
    return [m for m in needed if m not in has] if isinstance(has, list) else []


def model_missing(client: Client, models: Sequence[str]) -> dict[str, Any]:
    """Why a worker without ``models`` is left out, as `left_out` says it."""
    from ..speech_files import PACKAGES  # noqa: PLC0415

    name, what = computer_name(client), ("the model " if len(models) == 1 else "the models ") + ", ".join(models)
    run = "; ".join(f"rushes models fetch {m}" for m in models)
    fix = f"On {name}, run: {run}"
    if any(m in PACKAGES for m in models):
        fix = f"On {name}, install {what} in Settings under Local models."
    return {
        "code": "model_missing",
        "why": f"{name} does not have {what}",
        "fix": fix,
        "models": list(models),
    }


def _needs_filters(engine_id: str, client: Client, health: Mapping[str, Any]) -> dict[str, Any] | None:
    """`left_out`'s row for a computer that has the graphics card for skin or blur but not PyTorch, else None."""
    how = health.get("graphics_filters")
    if engine_id not in filters.ENGINES or how not in ("app", "pip"):
        return None
    name = computer_name(client)
    fix = f"On {name}, open Rushes, then Hardware, and choose Add graphics filters"
    if how == "pip":
        fix = f"On {name}, run: python -m pip install 'rushes[gpu]'"
    why = f"{name} cannot {filters.ENGINES[engine_id]} yet: it needs the graphics filters"
    return {"code": "filters_missing", "why": why, "fix": fix}


def left_out(engine: Engine, client: Client, error: EngineError | None = None) -> dict[str, Any]:
    """Why ``client`` makes no piece of ``engine``, for people and for the studio: ``code`` (``model_missing``,
    ``switched_off``, ``no_answer``, ``busy``, ``version_mismatch``, ``filters_missing``, ``not_known``, ``not_offered``,
    ``other_pictures``), ``why`` and
    ``fix`` as sentences, and ``models`` when some are missing."""
    name, eid = computer_name(client), engine.manifest.id
    if models := getattr(client, "missing_models", {}).get(eid):
        return model_missing(client, models)
    try:
        health = client.health_or_known()
    except EngineError as e:
        error = error or e
        health = {}
    if isinstance(error, WorkerBusy):
        return {"code": "busy", "why": f"{name} is busy ({printable(error.message, 200)})", "fix": ""}
    if error is not None:
        why = f"{name} does not answer ({printable(redact_url(error.message), 200)})"
        return {"code": "no_answer", "why": why, "fix": f"Wake {name} and check that Rushes shares it"}
    if (why := _rushes_mismatch(client, health)) is not None:
        return {"code": "version_mismatch", "why": f"{name} runs another Rushes version", "fix": why}
    info = (health.get("engines") or {}).get(eid) or {}
    if info and not engine_matches(engine.manifest, info):
        why = _version_mismatch(engine.manifest, info, client.cfg)
        return {"code": "version_mismatch", "why": f"{name} runs another version of {eid}", "fix": why}
    if still_looking(health):
        why = f"{name} does not know yet what its graphics card can do"
        return {"code": "not_known", "why": why, "fix": "Start the run again in a minute"}
    gpus = [b for b in info.get("backends") or () if b != "cpu"]
    if gpus and all(b in client.cfg.off for b in gpus):
        return {"code": "switched_off", "why": f"The graphics card of {name} is switched off", "fix": "Switch it on in Hardware"}
    if lacks := _needs_filters(eid, client, health):
        return lacks
    why = f"{name} cannot run {eid} on a graphics card"
    return {"code": "not_offered", "why": why, "fix": f"On {name}, run: rushes doctor"}


def not_confirmed(client: Client) -> dict:
    """Why a computer that offers the engine is left out: the chosen model is not known to be there, whole."""
    why = f"{computer_name(client)} could not confirm the selected model files"
    return {"code": "model_missing", "why": why, "fix": "Check Local models on that computer."}


def why_not_offered(engine: Engine, client: Client) -> tuple[str, str]:
    """``(kind, reason)`` a reachable worker offers no GPU backend for ``engine``: ``version_mismatch`` (the worker
    runs other engine code, or a paired one another Rushes version: update it), ``blocked`` (preflight: it lacks the model this run selected) or
    ``not_offered`` (it does not advertise the engine, or only on its CPU)."""
    m = engine.manifest
    if m.id in client.blocked_engines:
        return "blocked", printable(redact_url(client.blocked_engines[m.id]), 300)
    try:
        h = client.health_or_known()
    except EngineError as e:
        return e.kind, e.message
    if (why := _rushes_mismatch(client, h)) is not None:
        return "version_mismatch", why
    info = (h.get("engines") or {}).get(m.id) or {}
    if still_looking(h):
        return "not_offered", NOT_KNOWN
    if not info:
        return "not_offered", f"the worker does not offer {m.id}"
    if not engine_matches(m, info):
        return "version_mismatch", _version_mismatch(m, info, client.cfg)
    if lacks := _needs_filters(m.id, client, h):
        return "not_offered", f"{lacks['why']}. {lacks['fix']}"
    return "not_offered", f"the worker offers {m.id} on no GPU backend"


def _nobody(engine: Engine, clients: Sequence[Client]) -> tuple[Client, str]:
    """Of several computers that all cannot run ``engine``: the one the notice is about, and why, those that are on
    first. One that is switched off is never the reason while another one is on."""
    rows = [(c, left_out(engine, c)) for c in clients]
    rows.sort(key=lambda r: ("no_answer", "switched_off").count(r[1]["code"]))
    first = rows[0][1]
    said = [first["why"] + (f". {first['fix']}" if first.get("fix") else ""), *(why["why"] for _, why in rows[1:])]
    return rows[0][0], ". ".join(said)


def _worker_gpu(engine: Engine, client: Client, acc: str) -> str:
    """The worker's GPU backend for ``engine`` as its health names it (whatever the version), else ``acc``."""
    try:
        info = (client.health_or_known().get("engines") or {}).get(engine.manifest.id) or {}
    except EngineError:
        return acc
    gpus = [b for b in info.get("backends") or () if b != "cpu" and b in ENGINE_BACKENDS]
    return acc if acc in ENGINE_BACKENDS or not gpus else gpus[0]


def unused_notice(engine_id: str, from_b: str, to_b: str, kind: str, reason: str) -> dict:
    """The ``remote_unused`` notice for a stage record: a configured worker was not used, why, and where the engine
    runs instead. `BoundEngine.attempt` also records it as a fallback, so a run never moves off the worker quietly."""
    msg = f"remote worker not used for {engine_id} ({reason}); running it on {to_b} instead, which can be far slower"
    return {
        "kind": "remote_unused",
        "engine": engine_id,
        "from": from_b,
        "to": to_b,
        "reason_kind": kind,
        "reason": reason,
        "message": printable(redact_url(msg), 600),
    }


def _unused(
    engine_id: str,
    acc: str,
    backends: tuple[str, ...],
    kind: str,
    reason: str,
    notices: list[dict] | None,
    warn: Callable[[str], None] | None,
) -> None:
    """A configured worker is not used for ``engine_id`` (``kind``/``reason``): a warning event for the run and a
    ``remote_unused`` notice (and so a fallback) in the stage record. Said every time, not once per process: a long
    running ``rushes serve`` must warn in each run, not only the first."""
    to = backends[0] if backends else "a local engine"
    n = unused_notice(engine_id, PREFIX + (acc if acc in ENGINE_BACKENDS else "gpu"), to, kind, reason)
    if notices is not None:
        notices.append(n)
    if warn is not None:
        warn(n["message"])


def _say_local(client: Client, engine_id: str, e: EngineError, backends: tuple[str, ...]) -> None:
    """Log once per worker and process why a configured worker is not used and that the run stays on this machine."""
    if client.said_local:
        return
    client.said_local = True
    where = f"on {backends[0]}" if backends else "on this machine"
    log(redact_url(f"remote: worker not used ({e.message}); {engine_id} and later model stages run locally {where}"))


def _front(
    engine: Engine, rem: RemoteEngine, rb: tuple[str, ...], backends: tuple[str, ...], acc: str, named: bool = False
) -> tuple[Engine, tuple[str, ...]]:
    """The remote backends ``rb`` (only ``remote:<acc>`` when ``hardware.accel`` names a model backend) with the local
    ``backends``, through ``rem``; the plain engine when none is left (`_order`)."""
    order = _order(rb, backends, acc, named)
    return (engine, backends) if order is None else (rem, order)


def _order(rb: tuple[str, ...], backends: tuple[str, ...], acc: str, named: bool = False) -> tuple[str, ...] | None:
    """The remote backends ``rb`` placed among the local ``backends``, or None when no remote backend is left.

    In front when the worker's best backend ranks at least as high as the best local one (`_rank`: the
    ``MODEL_BACKENDS`` order, CPU last); under ``auto`` a worker GPU that ranks below a local GPU goes after the local
    GPU backends, still before CPU. Only ``remote:<acc>`` when ``hardware.accel`` names a model backend."""
    if acc in ENGINE_BACKENDS:
        rb = tuple(b for b in rb if b == PREFIX + acc)
    if not rb:
        return None
    if named or not backends or _rank(rb[0][len(PREFIX) :]) <= _rank(backends[0]):
        return rb + backends
    gpu = tuple(b for b in backends if b != "cpu")
    return gpu + rb + tuple(b for b in backends if b == "cpu")


# ------------------------------------------------------------------------------------------------- rushes doctor
# `rushes doctor`'s socket timeout for the worker's health without --wake-remote: each network step (connect, each
# read) gets this long, so a slow trickling answer can take longer in total.
DOCTOR_PROBE_S = 5.0
LOOK_AGAIN_S = 0.25  # a worker that answers and still looks at its graphics card is asked again after this
FILTERS_SAID_S = 3.0  # the longest it waits to hear whether another computer lacks the graphics filters
NOT_KNOWN = "it answers, and its graphics card is not known yet"
NOT_HTTP = "(not an http(s) URL)"
# control characters, Unicode bidi overrides/isolates and line/paragraph separators
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]+")
_ENGINE_ID = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def printable(text: Any, limit: int = 300) -> str:
    """``text`` with control characters (escape sequences, bells, carriage returns, newlines), Unicode bidi controls and
    line separators replaced by a space,
    stripped and cut to ``limit``: what a worker says may be printed to a terminal."""
    return _CONTROL.sub(" ", str(text)).strip()[:limit]


def _host_port(p: urllib.parse.SplitResult) -> str:
    host = p.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    try:
        port = f":{p.port}" if p.port else ""
    except ValueError:
        port = ""
    return host + port if host else ""


def display_url(url: str) -> str:
    """The worker's address as doctor shows it: scheme, host, port and path; never ``user:password@``, a query or a
    fragment (where a token could hide). Anything that is not an http(s) URL with a host (no scheme, another scheme,
    a token pasted by mistake) is only `NOT_HTTP`: none of it is shown."""
    try:
        p = urllib.parse.urlsplit(str(url).strip())
        hp = _host_port(p) if p.scheme.lower() in ("http", "https") else ""
    except ValueError:
        hp = ""
    return printable(redact_url(f"{p.scheme.lower()}://{hp}{p.path.rstrip('/')}"), 200) if hp else NOT_HTTP


@dataclass
class RemoteStatus:
    """What `rushes doctor` found about the configured worker (`doctor_probe`).

    ``state``: ``none`` (no RUSHES_REMOTE_URL), ``off`` (``hardware.remote = "off"``), ``invalid`` (a bad URL or token
    file), ``public`` (a worker on a public address, not declared the user's own: `worker_refusal`), ``unreachable``,
    ``refused`` (the token), ``protocol`` (not a Rushes worker of this protocol), ``busy`` or
    ``ok``. ``client`` is the client the plan asks (not part of `as_dict`)."""

    state: str
    reason: str = ""
    worker: str = ""
    machine: str = ""
    version: str = ""
    engines: dict = dataclasses.field(default_factory=dict)
    device_memory_gb: dict = dataclasses.field(default_factory=dict)
    mismatches: list[str] = dataclasses.field(default_factory=list)
    checking: bool = False  # it answers, and its graphics card is not known yet
    client: Client | None = None

    def as_dict(self) -> dict:
        return {
            "state": self.state,
            "reason": self.reason,
            "worker": self.worker,
            "machine": self.machine,
            "version": self.version,
            "engines": self.engines,
            "device_memory_gb": self.device_memory_gb,
            "mismatches": self.mismatches,
            "checking": self.checking,
        }


def doctor_probe(env: Mapping[str, str] = os.environ, *, remote: str = "auto", wake: bool = False) -> RemoteStatus:
    """Check the configured worker's health for `rushes doctor`: with at most `DOCTOR_PROBE_S` seconds and no wake
    hook, unless ``wake`` (``--wake-remote``) asks for the configured probe timeout and ``RUSHES_REMOTE_WAKE``. Never
    raises; reasons never carry the token or URL credentials."""
    url = (env.get("RUSHES_REMOTE_URL") or "").strip()
    if not url:
        return RemoteStatus("none")
    shown = display_url(url)
    if remote == "off":
        return RemoteStatus("off", 'hardware.remote = "off" in the profile', worker=shown)
    try:
        cfg = config_from_env(env)
    except ValueError:
        return RemoteStatus("invalid", "RUSHES_REMOTE_URL must start with http:// or https://", worker=shown)
    except OSError as e:
        return RemoteStatus("invalid", redact_url(f"cannot read RUSHES_REMOTE_TOKEN_FILE ({e.strerror or e})"), worker=shown)
    if cfg is None:
        return RemoteStatus("none")
    return doctor_probe_config(cfg, wake=wake)


def doctor_probe_config(cfg: RemoteConfig, *, wake: bool = False, once: bool = False) -> RemoteStatus:
    """`doctor_probe` for one worker's configuration (an environment or a paired one). ``once``: take the first answer,
    also when it is not complete yet, so that a page with several computers is never slow."""
    shown = display_url(cfg.url)
    if why := worker_refusal(cfg):
        return RemoteStatus("public", printable(redact_url(why)), worker=shown)
    if not wake:
        cfg = dataclasses.replace(cfg, probe_timeout=min(cfg.probe_timeout, DOCTOR_PROBE_S), wake_cmd="")
    client = Client(cfg)

    def clean(msg: str) -> str:
        return printable(redact_url(msg))

    try:
        h = client._health_once(0, deadline=0.0) if once else client.health()
    except WorkerBusy as e:
        return RemoteStatus("busy", clean(e.reason or "busy"), worker=shown, client=client)
    except EngineError as e:
        state = "refused" if "token" in e.message else ("protocol" if e.kind == "protocol" else "unreachable")
        return RemoteStatus(state, clean(e.message), worker=shown, client=client)
    m = h.get("machine")
    engines = {}
    for eid, info in (h.get("engines") if isinstance(h.get("engines"), dict) else {}).items():
        if isinstance(eid, str) and _ENGINE_ID.match(eid) and isinstance(info, dict):  # worker text reaches a terminal
            bs = [b for b in info.get("backends") or [] if b in ENGINE_BACKENDS]
            engines[eid] = {"version": printable(redact_url(info.get("version") or ""), 80), "backends": bs}
            if isinstance(info.get("models"), list):
                engines[eid]["models"] = [printable(x, 100) for x in info["models"] if isinstance(x, str)][:100]
    mem = h.get("device_memory_gb") if isinstance(h.get("device_memory_gb"), dict) else {}
    mismatches: list[str] = []
    try:
        if cfg.pin:
            from ..worker import worker_engines  # noqa: PLC0415

            local = {eid: eng.manifest for eid, eng in worker_engines().items()}
        else:
            builtin_ports = importlib.import_module("rushes.engines").builtin_ports
            local = {eng.manifest.id: eng.manifest for port in builtin_ports() for eng in port.engines().values()}
        mismatches = [
            _version_mismatch(local[eid], info, cfg)
            for eid, info in engines.items()
            if eid in local and not engine_matches(local[eid], info)
        ]
    except Exception:  # noqa: BLE001 - compatibility advice must never make doctor itself fail
        pass
    st = RemoteStatus(
        "ok",
        worker=shown,
        machine=printable(redact_url(m), 80) if isinstance(m, str) else "",
        version=printable(redact_url(h.get("version") or ""), 40),
        engines=engines,
        device_memory_gb={b: v for b, v in mem.items() if b in ENGINE_BACKENDS},
        mismatches=mismatches,
        checking=still_looking(h) or ("devices" in checking(h) and not has_gpu_name(h)),
        client=client,
    )
    if st.checking:
        st.reason = NOT_KNOWN
    busy = h.get("busy") or client.busy_mark()
    if busy:
        st.state, st.reason = "busy", clean(busy if isinstance(busy, str) else "busy")
    return st


def plan_backends(
    engine: Engine,
    backends: tuple[str, ...],
    accel: str,
    client: Client,
    env: Mapping[str, str] = os.environ,
    *,
    remote: str = "auto",
    families: Sequence[str] | None = None,
    decision: dict | None = None,
) -> tuple[str, ...]:
    """The backends a run would try for ``engine``, best first, with ``client``'s worker placed as `wrap` places it
    (same gate and ranking): what `rushes doctor` shows. ``backends`` unchanged when the worker does not apply."""
    g = _gate(engine, accel, env, remote, families, decision)
    if g is None:
        return backends
    named = (decision or {}).get("computer")
    if named and named != computer_id(client):
        return backends
    order = _order(all_remote_backends(engine, client, decision), backends, g[1], bool(named))
    return backends if order is None else order


def _rank(backend: str) -> int:
    from ..hardware import MODEL_BACKENDS, model_backend  # noqa: PLC0415

    b = model_backend(backend)
    return MODEL_BACKENDS.index(b) if b in MODEL_BACKENDS else 0  # "gpu" (a busy worker's key placeholder): a GPU
