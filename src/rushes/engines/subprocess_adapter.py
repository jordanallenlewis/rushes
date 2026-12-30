"""The subprocess adapter: an engine in any language, out of process, speaking JSON lines on stdio (DESIGN 8.6).

One request line per process: Rushes writes ``{"rushes_engine": 1, "op": ...}``, closes stdin and reads lines until
the result (``{"ok": ...}``); ``{"progress": x}`` lines before it go to the log. Bulk data travels as files in the
per-job scratch folder (``req.out_dir``). The plugin gets a scrubbed environment: PATH, HOME, locale, GPU variables,
the variables Windows needs to start a program (``SYSTEMROOT``, ``TEMP``, ...), its own ``RUSHES_ENGINE_<NAME>_*``
settings and the names passed in ``env_allow``. A line that is not a JSON object, or an exit without a result, is a
``protocol`` error.

A port may prepare a request before it goes out (``Port(prepare=...)``): the matte port seeds an engine that declares
``first_frame_mask`` with a first-frame subject mask (`rushes.engines.matte.seed_request`).

When the engine's port declares a typed result (``Port(result=MatteRes)``), ``res`` is turned into it: every field
must be present (or have a default), and a ``Path`` field must name a file inside the job's scratch folder.

For a reviewed adapter, ``expected`` is the complete manifest shipped by Rushes. All three operations then use a
private home, closed networking and resource limits. This is for reviewed code only, not a general native sandbox.

Invariants:
- Classify malformed manifest and run responses as protocol errors. Test: tests/test_engines.py::test_subprocess_protocol_garbage_is_protocol_error
- Pass PATH to plugins while excluding unlisted environment variables. Test: tests/test_engines.py::test_subprocess_env_is_scrubbed
- Refuse a managed program unless its whole manifest agrees. Test: tests/test_plugin_launcher.py::test_mismatched_manifest
- A managed plugin grant never runs a program found on PATH. Test: tests/test_plugin_selection.py::test_no_path_substitute
- Stop the job and its children on cancellation. Test: tests/test_plugin_launcher.py::test_cancel_stops_children
- Managed plugins start without a console. Test: tests/test_plugin_launcher.py::test_windows_hides_adapter_and_film
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import importlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import typing
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import jsonschema

from .. import hardware, procs, util
from ..util import log
from .ports import ENGINE_ERROR_KINDS, PORTS, EngineCtx, EngineError, Manifest, port, validate_manifest_fields

# Only the reviewed graphics adapters use this network policy. The graphics stage keys it directly.
closed = importlib.import_module("rushes.closed")

PROTOCOL = 1
DEFAULT_IDLE_TIMEOUT_S = 600.0
MAX_MESSAGE = 1024 * 1024
POSIX = os.name == "posix"
ENV_KEEP = {"PATH", "HOME", "LANG", "LANGUAGE", "TZ", "TMPDIR", "LD_LIBRARY_PATH", "VK_ICD_FILENAMES"}
# What a program needs to start on Windows (no secrets): the system folders, temp, the user profile folders, PATHEXT,
# USERNAME (getpass.getuser() falls back to the POSIX-only pwd module without it; PyTorch calls it on import).
ENV_KEEP_WINDOWS = {
    "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMDATA",
    "PATHEXT", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "USERNAME",
    "NODEFAULTCURRENTDIRECTORYINEXEPATH",
}  # fmt: skip
ENV_PREFIXES = ("LC_", "CUDA_", "NVIDIA_", "HIP_", "ROCR_", "HSA_", "GPU_")
SIGN_IN = ("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")  # a driver prefix does not let through a sign-in that shares it


def scrubbed_env(extra: Sequence[str] = (), prefixes: Sequence[str] = ()) -> dict[str, str]:
    """The plugin's environment: ``ENV_KEEP`` (plus ``ENV_KEEP_WINDOWS`` on Windows), GPU and locale prefixes,
    ``extra`` names and names starting with ``prefixes``. A sign-in arrives only when ``extra`` or ``prefixes`` ask for it."""
    keep = ENV_KEEP | set(extra) | (ENV_KEEP_WINDOWS if os.name == "nt" else set())

    def wanted(k: str) -> bool:
        if k.upper() in keep or k in keep or (prefixes and k.startswith(tuple(prefixes))):
            return True
        return k.startswith(ENV_PREFIXES) and not k.upper().endswith(SIGN_IN)

    return {k: v for k, v in os.environ.items() if wanted(k)}


def settings_prefix(exe: str | Path) -> str:
    """``RUSHES_ENGINE_<NAME>_``: the environment variables an installed plugin may read (``rushes-engine-matanyone2``
    -> ``RUSHES_ENGINE_MATANYONE2_``), so its settings reach it through the scrubbed environment."""
    name = Path(exe).stem.removeprefix("rushes-engine-")
    return "RUSHES_ENGINE_" + "".join(c if c.isalnum() else "_" for c in name).upper() + "_"


def _jsonable(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        obj = dataclasses.asdict(obj)
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, Path):
        return str(obj.resolve())
    return obj


@dataclasses.dataclass(frozen=True)
class JobLimits:
    """Managed jobs only. The deadline is absolute even while a program reports progress."""

    seconds: float = 1800
    bytes: int = 4 * 1024**3
    memory: int = 4 * 1024**3
    processes: int = 64


def _over_budget(proc: subprocess.Popen, limits: JobLimits, folders: list[Path]) -> str:
    """Sample the group on POSIX. Windows sets process and memory limits on the job before it starts."""
    if POSIX:
        if sys.platform.startswith("linux"):
            pids = []
            for name in os.listdir("/proc"):
                if name.isdigit():
                    with contextlib.suppress(OSError):
                        if os.getpgid(int(name)) == proc.pid:
                            pids.append(int(name))
        else:
            groups = subprocess.check_output(["ps", "-axo", "pid=,pgid="], text=True, encoding="utf-8", timeout=2)
            pids = [int(pid) for pid, group in (line.split() for line in groups.splitlines()) if int(group) == proc.pid]
        if len(pids) > limits.processes:
            return "too many processes"
        if hardware.rss_mb(pids) * 1e6 > limits.memory:
            return "memory limit exceeded"
    return _output_limit(folders, limits.bytes)


def _output_limit(folders: list[Path], remaining: int) -> str:
    for folder in folders:
        for directory, _, names in os.walk(folder):
            for name in names:
                with contextlib.suppress(FileNotFoundError):  # renderer removed a temporary file
                    remaining -= (Path(directory) / name).lstat().st_size
                    if remaining < 0:
                        return "output limit exceeded"
    return ""


def _managed_env(home: str, port: int) -> dict[str, str]:
    # The intersection omits Python/Node search paths, credentials and plugin-specific settings.
    env = closed.page_env(scrubbed_env()) | closed.node_env(port)
    for name in ("HOME", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA"):
        env[name] = home
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    return env


class SubprocessEngine:
    """An out-of-process engine. ``timeout`` bounds manifest and probe. A run must print a progress or result
    line every ``idle_timeout_s`` seconds (default 600). Reviewed programs also have an absolute deadline."""

    def __init__(
        self,
        cmd: Sequence[str | Path],
        *,
        env_allow: Sequence[str] = (),
        env_prefixes: Sequence[str] = (),
        timeout: float = 60.0,
        expected: Manifest | None = None,
        request_type: type | None = None,
        limits: JobLimits = JobLimits(),
    ):
        self.cmd = [str(c) for c in cmd]
        if expected is not None:
            expected.check()
            if not Path(self.cmd[0]).is_absolute() or expected.isolation != "subprocess":
                raise ValueError("a managed plugin requires a fixed program and subprocess isolation")
            if not isinstance(request_type, type) or not dataclasses.is_dataclass(request_type):
                raise ValueError("a managed plugin requires a typed request")
        self.expected = expected
        self.request_type = request_type
        self.limits = limits
        self.env_allow = tuple(env_allow)
        self.env_prefixes = tuple(env_prefixes)
        self.timeout = timeout
        self.idle_timeout_s = DEFAULT_IDLE_TIMEOUT_S
        self._manifest: Manifest | None = None

    @property
    def name(self) -> str:
        return self.expected.id if self.expected is not None else Path(self.cmd[-1]).name

    @property
    def manifest(self) -> Manifest:
        return self._load_manifest()

    def _load_manifest(self, cancelled: Callable[[], bool] | None = None) -> Manifest:
        if self._manifest is None:
            r = self._call({"op": "manifest"}, timeout=self.timeout, cancelled=cancelled)
            m = r.get("manifest")
            if not isinstance(m, dict):
                raise EngineError("protocol", f"{self.name}: manifest reply without a manifest object")
            if self.expected is not None:
                # Compare the wire form, including adapter-specific fields. In Python True == 1.
                if json.dumps(m, sort_keys=True) != json.dumps(_jsonable(self.expected), sort_keys=True):
                    raise EngineError("protocol", f"{self.name}: manifest differs from the reviewed version")
                self._manifest = self.expected
                return self._manifest
            raw: dict[str, Any] = {"params_schema": {"type": "object", "properties": {}}, **m, "isolation": "subprocess"}
            try:
                validate_manifest_fields(raw)
                idle = raw.get("idle_timeout_s", DEFAULT_IDLE_TIMEOUT_S)
                if not isinstance(idle, (int, float)) or isinstance(idle, bool) or idle <= 0:
                    raise ValueError("idle_timeout_s must be a positive number")
            except ValueError as e:
                raise EngineError("protocol", f"{self.name}: bad manifest: {e}") from e
            self.idle_timeout_s = float(idle)
            self._manifest = Manifest(
                id=raw["id"],
                family=raw["family"],
                version=raw["version"],
                licence=raw["licence"],
                isolation="subprocess",
                backends=tuple(raw["backends"]),
                params_schema=raw["params_schema"],
                weights=tuple(raw.get("weights") or ()),
                unit="range" if raw.get("unit") == "range" else "whole",
                overlap_s=float(raw.get("overlap_s", 0.0)),
                mem_gb=float(raw.get("mem_gb", 1.0)),
                terms=str(raw.get("terms") or ""),
                first_frame_mask=bool(raw.get("first_frame_mask", False)),
            )
        return self._manifest

    def probe(self, backend: str) -> bool:
        try:
            if backend not in self.manifest.backends:
                return False
            return self._call({"op": "probe", "backend": backend}, timeout=self.timeout).get("available") is True
        except Exception:  # noqa: BLE001 - a probe never raises
            return False

    def run(self, req: Any, ctx: EngineCtx) -> Any:
        if ctx.cancelled():
            raise EngineError("failed", f"{self.name}: cancelled")
        if self.expected is not None:
            if type(req) is not self.request_type or ctx.backend not in self.expected.backends:
                raise EngineError("bad_input", f"{self.name}: unexpected request type or backend")
            if not jsonschema.Draft202012Validator(self.expected.params_schema).is_valid(ctx.params):
                raise EngineError("bad_input", f"{self.name}: invalid engine parameters")
            if _result_type(self.expected.family) is None:
                raise EngineError("protocol", f"{self.name}: no result contract for this family")
        ctx.scratch.mkdir(parents=True, exist_ok=True)
        m = self._load_manifest(ctx.cancelled)  # loads idle_timeout_s
        _result_type(m.family)  # imports the core ports in a fresh process
        prepare = PORTS[m.family].prepare if m.family in PORTS else None
        if prepare is not None:
            req = prepare(req, ctx, m)
        idle = self.idle_timeout_s
        payload = {**_jsonable(req), "out_dir": str(ctx.scratch.resolve())}
        msg = {"op": "run", "req": payload, "backend": ctx.backend, "params": _jsonable(ctx.params)}
        r = self._call(
            msg, timeout=idle, on_progress=lambda p: ctx.log(f"progress {p}"), timeout_kind="failed", cancelled=ctx.cancelled
        )
        if "res" not in r:
            raise EngineError("protocol", f"{self.name}: result without res")
        return typed_result(self.manifest.family, r["res"], ctx.scratch, self.name)

    def _call(
        self,
        msg: dict,
        *,
        timeout: float,
        on_progress: Callable[[Any], None] | None = None,
        timeout_kind: str = "unavailable",
        cancelled: Callable[[], bool] | None = None,
    ) -> dict:
        """One request in, lines out until the result. ``timeout`` is the longest silence allowed on stdout."""
        name = self.name
        if cancelled and cancelled():
            raise EngineError("failed", f"{name}: cancelled")
        managed = self.expected is not None
        try:
            request = json.dumps({"rushes_engine": PROTOCOL, **msg}, allow_nan=not managed) + "\n"
        except (ValueError, TypeError) as exc:
            raise EngineError("bad_input", f"{name}: invalid JSON request") from exc
        if managed and len(request) > MAX_MESSAGE:
            raise EngineError("bad_input", f"{name}: request too large")
        with contextlib.ExitStack() as stack:
            err = stack.enter_context(tempfile.TemporaryFile())
            command = self.cmd
            env = scrubbed_env(self.env_allow, self.env_prefixes)
            home = None
            folders = []
            if managed:
                home = stack.enter_context(tempfile.TemporaryDirectory(prefix="rushes-job-"))
                folders = [Path(home)]
                if msg["op"] == "run":
                    folders.append(Path(msg["req"]["out_dir"]))
                env = _managed_env(home, stack.enter_context(closed.closed_proxy()))
                command = stack.enter_context(closed.closed_command(command)).command

            def tail() -> str:
                err.seek(max(0, os.fstat(err.fileno()).st_size - 500))
                t = err.read(500).decode(errors="replace").strip()
                return f"; stderr: {t}" if t else ""

            try:
                with _LIVE_LOCK:  # started and registered as one step: kill_live never misses a plugin
                    proc = subprocess.Popen(  # noqa: S603 - the command comes from an opted-in plugin
                        _launch(command),
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=err,
                        env=env,
                        cwd=home,
                        encoding="utf-8",
                        errors="replace",
                        start_new_session=POSIX,
                        creationflags=procs.start_flags() | (getattr(subprocess, "CREATE_NO_WINDOW", 0) if managed else 0),
                    )
                    try:
                        limits = (self.limits.processes, self.limits.memory) if managed else None
                        procs.put_in_job(proc, limits=limits)  # Windows: the plugin and what it starts go together
                    except OSError:
                        proc.wait()
                        raise
                    _LIVE.add(proc)
            except OSError as e:
                raise EngineError("unavailable", f"{name}: cannot start: {e}") from e
            start = last = time.monotonic()
            stopped = ""
            done = threading.Event()

            def watchdog() -> None:
                nonlocal stopped
                while not done.wait(min(0.2, timeout / 4)):
                    now = time.monotonic()
                    if cancelled and cancelled():
                        stopped = "cancelled"
                    elif now - last > timeout:
                        stopped = f"no output for {timeout:g} s"
                    elif managed and now - start > (self.limits.seconds if msg["op"] == "run" else timeout):
                        stopped = "time limit exceeded"
                    elif managed:
                        try:
                            stopped = _over_budget(proc, self.limits, folders)
                            if os.fstat(err.fileno()).st_size > MAX_MESSAGE:
                                stopped = "too much diagnostic output"
                        except (OSError, ValueError, subprocess.SubprocessError):
                            stopped = "could not check resource limits"
                    if stopped:
                        _kill(proc)
                        return

            watcher = threading.Thread(target=watchdog, daemon=True)
            watcher.start()
            result: dict | None = None
            try:
                assert proc.stdin and proc.stdout
                try:
                    proc.stdin.write(request)
                    proc.stdin.close()
                except BrokenPipeError as e:
                    raise EngineError("protocol", f"{name}: closed stdin before reading the request{tail()}") from e
                remaining = MAX_MESSAGE
                while line := proc.stdout.readline(remaining + 1 if managed else -1):
                    last = time.monotonic()
                    if managed:
                        remaining -= len(line)
                        if remaining < 0 or result is not None:
                            raise EngineError("protocol", f"{name}: excessive or unexpected output")
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except (ValueError, RecursionError):
                        obj = None
                    if not isinstance(obj, dict):
                        raise EngineError("protocol", f"{name}: not a JSON object on stdout: {line[:200]!r}{tail()}")
                    if "ok" not in obj:
                        if managed:
                            progress = obj.get("progress")
                            if set(obj) != {"progress"} or type(progress) not in (float, int) or not 0 <= progress <= 1:
                                raise EngineError("protocol", f"{name}: expected progress or one result")
                        if "progress" in obj and on_progress:
                            on_progress(obj["progress"])
                        continue
                    result = obj
                    if not managed:
                        break
            finally:
                done.set()
                watcher.join()
                _kill(proc)
                proc.wait()
                if proc.stdout:
                    proc.stdout.close()
                procs.close_job(proc)  # Windows: release the job handle (anything left in it ends too)
                with _LIVE_LOCK:
                    _LIVE.discard(proc)
            if stopped == "cancelled" or (cancelled and cancelled()):
                raise EngineError("failed", f"{name}: cancelled")
            if managed and not stopped:
                stopped = _output_limit(folders, self.limits.bytes)
                if os.fstat(err.fileno()).st_size > MAX_MESSAGE:
                    stopped = "too much diagnostic output"
            if stopped:
                raise EngineError(timeout_kind, f"{name}: {stopped} during {msg['op']}; killed{tail()}")
            if result is None:
                raise EngineError("protocol", f"{name}: exited ({proc.returncode}) without a result{tail()}")
            if result.get("ok") is True:
                if managed and set(result) != {"ok", {"run": "res", "manifest": "manifest", "probe": "available"}[msg["op"]]}:
                    raise EngineError("protocol", f"{name}: unexpected result fields")
                return result
            e = result.get("error")
            e = e if isinstance(e, dict) else {"message": str(e) if e is not None else ""}
            kind = str(e.get("kind"))
            if kind not in ENGINE_ERROR_KINDS:
                kind = "protocol"
            raise EngineError(kind, f"{name}: {e.get('message') or 'failed without a message'}{tail()}")


def _result_type(family: str) -> type | None:
    if family not in PORTS:  # a spawned process (rushes bench) may not have imported the core ports yet
        from . import builtin_ports  # noqa: PLC0415

        builtin_ports()
    p = PORTS.get(family)
    if p is not None and p.core and p.result is None:
        # No process should finish a costly draw only to hand a dictionary to a typed stage (#1206).
        raise EngineError("protocol", f"{family} has no typed result contract")
    return p.result if p is not None else None


def typed_result(family: str, res: Any, scratch: Path, name: str = "plugin") -> Any:
    """``res`` as the family's typed result (``Port.result``), or unchanged when the family has none.

    Missing fields without a default, unknown fields and a ``Path`` outside ``scratch`` are ``protocol`` errors: a
    plugin can only hand back files it wrote in its own job folder."""
    rt = _result_type(family)
    if rt is None:
        return res
    if not isinstance(res, dict):
        raise EngineError("protocol", f"{name}: res must be an object for the {family} family")
    hints = typing.get_type_hints(rt)
    fields = {f.name: f for f in dataclasses.fields(rt)}
    extra = sorted(set(res) - set(fields))
    if extra:
        raise EngineError("protocol", f"{name}: unknown result field(s) {', '.join(extra)} for {rt.__name__}")
    root = Path(scratch).resolve()
    kw: dict[str, Any] = {}
    for k, f in fields.items():
        if k not in res:
            if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                raise EngineError("protocol", f"{name}: result lacks {k!r} ({rt.__name__})")
            continue
        v = res[k]
        if Path in (hints.get(k), *typing.get_args(hints.get(k))) and (v is not None or hints.get(k) is Path):
            try:  # an absolute path stays as it is; none at all is the folder, no file
                p = root / v
                inside = (
                    p.is_relative_to(root)
                    and ".." not in p.parts
                    and p.is_file()
                    and p.stat().st_nlink == 1
                    and p.resolve() == p
                    and not p.is_symlink()
                )
            except (OSError, ValueError, TypeError, RuntimeError):  # no name a file can have
                inside = False
            if not inside:
                raise EngineError("protocol", f"{name}: result {k} must be a file in the job folder, got {v!r}")
            v = p
        elif hints.get(k) is int and not (isinstance(v, int) and not isinstance(v, bool)):
            raise EngineError("protocol", f"{name}: result {k} must be an integer, got {v!r}")
        elif hints.get(k) is str and v is None and f.default is not dataclasses.MISSING:
            continue  # nothing to say: the default stands
        elif hints.get(k) is str and not isinstance(v, str):
            raise EngineError("protocol", f"{name}: result {k} must be text, got {v!r}")
        kw[k] = v
    return rt(**kw)


# Plugins run in their own session (so `_kill` can take their whole group), which puts them outside the caller's
# process group: a signal to that group, or the caller's death, does not reach them on its own. Two guards close it:
# on Linux each plugin is started through a launcher that arms PR_SET_PDEATHSIG(SIGKILL), so it dies when the thread that started it dies (even by
# SIGKILL), and `kill_live()` lets a caller's signal handler (rushes.agent.child) take down every live plugin group.
_LIVE: set[subprocess.Popen] = set()
_LIVE_LOCK = threading.Lock()


# The death signal is armed by a small exec launcher, not a preexec_fn: plugins start from stage threads (ADR 0020),
# and Python code between fork and exec can deadlock in a threaded process. The launcher (the same interpreter, -I -S:
# no site, no user paths) arms PR_SET_PDEATHSIG(SIGKILL), re-checks that its parent is still the one that started it,
# and execs the plugin, which keeps the signal (it is not set-uid).
_LAUNCHER = (
    "import ctypes,os,sys\n"
    "ctypes.CDLL(None,use_errno=True).prctl(1,9,0,0,0)\n"
    "os.getppid()==int(sys.argv[1]) or os._exit(137)\n"
    "os.execv(sys.argv[2],sys.argv[2:])\n"
)


def _launch(cmd: list[str]) -> list[str]:
    """``cmd`` behind the death-signal launcher on Linux (as is elsewhere). The program is resolved here, so a missing
    one is an OSError at start (``unavailable``), not a launcher exit."""
    exe = cmd[0] if os.sep in cmd[0] else (shutil.which(cmd[0]) or cmd[0])
    if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
        raise FileNotFoundError(f"no such program: {cmd[0]}")
    if not sys.platform.startswith("linux"):
        return [exe, *cmd[1:]]
    return [sys.executable, "-I", "-S", "-c", _LAUNCHER, str(os.getpid()), exe, *cmd[1:]]


def kill_live() -> None:
    """SIGKILL every live plugin's process group (for a signal handler about to exit, or an interrupted run)."""
    with _LIVE_LOCK:
        live = list(_LIVE)
    for proc in live:
        _kill(proc)


def _kill(proc: subprocess.Popen) -> None:
    """Kill the plugin and anything it started. On POSIX the whole process group goes, even after the plugin itself
    exited (called before ``wait()``, so the group id cannot have been reused)."""
    job = getattr(proc, "_rushes_job", None)
    try:
        if POSIX:
            os.killpg(proc.pid, signal.SIGKILL)
        elif job is not None:  # Windows: the Job Object, grandchildren included
            procs.terminate_job(job)
        elif proc.poll() is None:
            proc.kill()
    except OSError:
        pass


def terms_marker(m: Manifest) -> Path:
    """Rushes' own record that it showed ``m``'s terms on this machine (a new text shows again)."""
    digest = hashlib.sha256(m.terms.encode()).hexdigest()[:12]
    return util.user_cache_dir() / "plugins" / f"{m.id.replace('/', '-')}.terms-shown-{digest}"


def announce(m: Manifest, via: str) -> None:
    """The licence banner of a loaded plugin, one log line every time; the first time a plugin with terms (a
    non-commercial licence, say) is loaded on this machine, Rushes also prints the terms on stderr itself, even when
    quiet: the plugin's own stderr is captured, so a notice there would never be seen. The marker is written even
    when stderr goes nowhere (a service, a redirected job): the terms are also in the log banner, in qa.json and in
    every bench result, so they are recorded wherever the output goes."""
    log(f"licence: {m.id} {m.version} ({m.licence}), opted in via {via}" + (f": {m.terms}" if m.terms else ""))
    if not m.terms:
        return
    marker = terms_marker(m)
    if marker.exists():
        return
    name = m.id.split("/")[-1]
    print(
        f"\nrushes: {m.id} {m.version} is licensed {m.licence}, not under Rushes' licence. Its terms:\n  {m.terms}\n"
        f"  Full text: rushes-engine-{name} --licence. Shown once on this machine ({marker}).\n",
        file=sys.stderr,
        flush=True,
    )
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(m.terms + "\n", encoding="utf-8")
    except OSError:
        pass  # a read-only cache: the terms show again next time


def discover(allow: set[str], *, path: str | None = None, via: str | None = "plugins.allow") -> list[SubprocessEngine]:
    """Register opted-in plugins found on PATH as ``rushes-engine-<name>`` (``<name>`` = the id after the family).

    Only ids in ``plugins.allow`` are looked up, so no executable runs unless a profile opted in to it. Each plugin
    found is announced (`announce`: its licence banner, and its terms the first time on this machine) as opted in via
    ``via``; ``via=None`` loads it silently (a worker process of a command that already announced it).
    """
    # Discovery excludes managed names. The graphics renderer imports the catalogue
    # directly for its fingerprint, independently of unrelated engine selection.
    managed = importlib.import_module("..plugin_catalogue", __package__).JOBS

    found = []
    for eid in sorted(allow):
        family = eid.split("/")[0]
        if (family == "graphics" and eid.removeprefix("graphics/") in managed) or eid in port(family).engines():
            continue
        exe = shutil.which(f"rushes-engine-{eid.split('/')[-1]}", path=path)
        if not exe:
            continue
        eng = SubprocessEngine([exe], env_prefixes=(settings_prefix(exe),))
        try:
            if eng.manifest.id != eid:
                continue
            port(eng.manifest.family).register(eng)
        except EngineError:
            continue
        if via is not None:
            announce(eng.manifest, via)
        found.append(eng)
    return found
