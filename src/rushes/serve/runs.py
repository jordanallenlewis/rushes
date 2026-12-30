"""Run control for ``rushes serve``: each run is ``rushes run ... --json --events fd:N`` in its own process group.

The server reads the event pipe and stdout continuously (a pipe that is not read blocks the run), keeps the last event
and the final envelope, and pauses (SIGSTOP), resumes (SIGCONT) or cancels it (SIGTERM to the run, then SIGKILL to the whole group).
On POSIX the run is a child of its supervisor (`rushes.paused`), which handles signals and group cleanup.
Windows has no process groups: there a run is in a Job Object of its own (`rushes.procs`), and cancelling ends
everything in it.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from .. import paused, procs
from ..cache import INHERITED_LOCK_ENV, RunLock
from ..contract import RushesError
from ..events import TERMINAL
from ..lease import STUDIO_ENV
from .left import TimeLeft

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]
    import msvcrt

KILL_GRACE_S = 5.0
KEEP_ENDED = 50  # ended runs kept for GET /api/runs; older ones are dropped and their logs closed
LIVE = ("running", "paused", "checking")


@dataclass
class Run:
    run_id: str
    take: str
    profile: str
    outdir: Path
    argv: list[str]
    proc: subprocess.Popen | paused.Watch | None = None
    state: str = "running"
    started: float = field(default_factory=time.time)
    ended: float | None = None
    exit_code: int | None = None
    events_run: str | None = None
    last_event: dict | None = None
    going: set = field(default_factory=set)  # the steps it is doing now
    envelope: dict | None = None
    log: Any = None  # the run's stderr: an unnamed temporary file (a pipe nobody reads could stall the run)
    cancelled: bool = False
    done: threading.Event = field(default_factory=threading.Event)
    lock: threading.RLock = field(default_factory=threading.RLock)
    exited: bool = False
    tail: str = ""  # the stderr tail kept when the log is closed (an ended run pruned from the list)
    left: TimeLeft | None = None

    def locked(self, message: str, fix: str) -> RushesError:
        if self.state == "paused":
            message = f"a paused edit (run {self.run_id}) holds this project"
            fix = f"POST /api/runs/{self.run_id}/resume or POST /api/runs/{self.run_id}/cancel"
        return RushesError("locked", message, fix=fix)

    def left_s(self) -> float | None:
        """Seconds until this run ends, as the studio estimates it; None while it cannot tell, and when it is not running."""
        if self.state != "running":
            return None
        if self.left is None:
            self.left = TimeLeft(self.outdir, self.started)
        return self.left.seconds()

    def view(self) -> dict:
        paused.check(self)
        return {
            "run_id": self.run_id,
            "state": self.state,
            "take": self.take,
            "profile": self.profile,
            "outdir": str(self.outdir),
            "argv": self.argv,
            **(
                {"plugin": {"id": self.argv[2], "action": self.argv[1]}}
                if len(self.argv) >= 3 and self.argv[0] == "plugins"
                else {}
            ),
            **(
                {"catalogue": {"id": self.argv[2], "action": self.argv[1], "revision": self.argv[6]}}
                if len(self.argv) >= 7 and self.argv[0] == "updates" and self.argv[5] == "--revision"
                else {}
            ),
            "pid": self.proc.pid if self.proc and not self.exited else None,
            "started": round(self.started, 3),
            "ended": None if self.ended is None else round(self.ended, 3),
            "exit_code": self.exit_code,
            "events_run": self.events_run,
            "last_event": self.last_event,
            "left_s": self.left_s(),
            "envelope": self.envelope,
            "stderr_tail": self.stderr_tail(),
        }

    def stderr_tail(self, n: int = 4000) -> str:
        if self.log is None or self.log.closed:
            return self.tail
        fd = self.log.fileno()
        at = max(0, os.fstat(fd).st_size - n)
        if hasattr(os, "pread"):
            return os.pread(fd, n, at).decode(errors="replace")
        # Windows has no pread, and the run's process writes at this descriptor's position (they share one open file):
        # moving it while the run lives would put the next log line in the wrong place, so the tail waits for the end.
        if not self.done.is_set():
            return ""
        os.lseek(fd, at, os.SEEK_SET)
        return os.read(fd, n).decode(errors="replace")


def _locked(outdir: Path) -> RushesError | None:
    try:
        with RunLock(outdir):
            return None
    except RushesError as e:
        return e


def _lock_held(outdir: Path) -> bool:
    """Whether an existing run lock is owned; an unlocked stale ``.lock`` is not live."""
    try:
        fd = os.open(Path(outdir) / ".lock", os.O_RDWR)
    except OSError:
        return False
    try:
        if fcntl is None and os.fstat(fd).st_size == 0:
            return False
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return True
        if fcntl is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        return False
    finally:
        os.close(fd)


def _handed_on(fd: int) -> tuple[str, Any]:
    """Windows: the ``--events`` target and the startup information with which a new program inherits ``fd`` (and no
    other handle than its own output)."""
    import msvcrt  # noqa: PLC0415

    handle = msvcrt.get_osfhandle(fd)  # type: ignore[attr-defined]
    os.set_handle_inheritable(handle, True)  # type: ignore[attr-defined]
    return f"handle:{handle}", subprocess.STARTUPINFO(lpAttributeList={"handle_list": [handle]})  # type: ignore[attr-defined]


def _key(outdir: Path) -> str:
    """A run folder as the registry compares it (links resolved: the API and the CLI may spell it differently)."""
    return os.path.realpath(outdir)


class Runs:
    """The runs this server accepted.

    Lock order (every path that starts, deletes or rewrites a run folder follows it, so none can slip between
    another's check and its action): first this registry (``_lock``, and the holds it records: ``hold`` for a take,
    ``hold_folders`` for run folders), then the folders' run locks (``RunLock``), several in sorted path order. ``start``
    takes the registry and refuses a held or registered folder. It passes the folder's run lock to the run on POSIX
    and only checks the lock on Windows. The API delete holds the folders in the registry for the whole delete, and the
    CLI delete (``projects.delete``) then takes their run locks."""

    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.deadline: float | None = None  # set once shutdown begins
        self._runs: dict[str, Run] = {}
        self._lock = threading.Lock()
        self._held: dict[str, int] = {}  # takes a server-side writer (feedback apply) holds: no run of them starts
        self._held_dirs: dict[str, int] = {}  # run folders a delete holds (``_key``): no run of them starts
        self.prefix = [sys.executable, "-P", "-m", "rushes"]  # the CLI (tests put a stand-in here)
        self.on_done: Any = None  # called with the run and the step it finished

    def list(self) -> list[Run]:
        with self._lock:
            return sorted(self._runs.values(), key=lambda r: r.started, reverse=True)

    def get(self, run_id: str) -> Run | None:
        return self._runs.get(run_id)

    def live_for(self, outdir: Path) -> Run | None:
        return next((r for r in self.list() if r.outdir == outdir and r.state in LIVE), None)

    def live_for_take(self, take: str) -> Run | None:
        """Newest live run of ``take``, across profiles."""
        return next((r for r in self.list() if r.take == take and r.state in LIVE and not r.exited), None)

    def lock_held(self, profile: str, take: str) -> bool:
        return _lock_held(self.cwd / take / "_rushes" / profile)

    @contextlib.contextmanager
    def hold(self, take: str) -> Iterator[None]:
        """Hold the take for a writer in this server (feedback apply: ``<take>/edits.json`` is shared by every
        profile): ``locked`` when a run this server accepted is live for any profile of the take (registered under
        the same lock as ``start``, so also before its process has taken its locks), and no run of the take starts
        until the block ends."""
        with self._lock:
            mine = next((r for r in self._runs.values() if r.take == take and r.state in LIVE and not r.exited), None)
            if mine:
                raise mine.locked(
                    f"run {mine.run_id} of this server ({take}, {mine.profile}) is using the take's edits.json",
                    fix=f"wait, or POST /api/runs/{mine.run_id}/cancel",
                )
            self._held[take] = self._held.get(take, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                self._held[take] -= 1
                if not self._held[take]:
                    del self._held[take]

    def _live_in(self, outdir: Path) -> Run | None:
        """The live run this server accepted for ``outdir``; the caller holds ``_lock``."""
        k = _key(outdir)
        return next((r for r in self._runs.values() if r.state in LIVE and _key(r.outdir) == k), None)

    @contextlib.contextmanager
    def hold_folders(self, outdirs: list[Path]) -> Iterator[None]:
        """Hold run folders for a delete or restore in this server: ``locked`` when a run this server accepted is live in one
        (registered under the same lock as ``start``, so also before its process runs), and no run of them starts until
        the block ends. Registry first, run locks after (the CLI delete inside the block takes those)."""
        keys = sorted({_key(od) for od in outdirs})
        with self._lock:
            for od in outdirs:
                if mine := self._live_in(od):
                    raise mine.locked(
                        f"{mine.take}/{mine.profile} is running (run {mine.run_id} of this server); it cannot be changed until it stops",
                        fix=f"wait for it, or POST /api/runs/{mine.run_id}/cancel, then try again",
                    )
            for k in keys:
                self._held_dirs[k] = self._held_dirs.get(k, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                for k in keys:
                    self._held_dirs[k] -= 1
                    if not self._held_dirs[k]:
                        del self._held_dirs[k]

    def start(self, take: str, profile: str, outdir: Path, argv: list[str], events: bool = True) -> Run:
        """Start ``rushes <argv> --json --events fd:N``. ``locked`` when this server or any process holds the folder."""
        with self._lock:
            if self.deadline is not None:
                raise RushesError("interrupted", "Studio is closing", fix="start the edit when Studio reopens")
            if mine := self._live_in(outdir):
                raise mine.locked(
                    f"run {mine.run_id} of this server holds {outdir}",
                    fix=f"wait, or POST /api/runs/{mine.run_id}/cancel",
                )
            if take in self._held:
                raise RushesError("locked", f"feedback is being applied to {take}", fix="wait a moment and start the run again")
            if _key(outdir) in self._held_dirs:
                raise RushesError("locked", f"{take}/{profile} is being deleted", fix="wait for the delete, then start a new run")
            # The folder's run lock is taken here and handed to the run's process (POSIX), so from this moment until
            # the run ends no delete or other run can take the folder. Windows cannot hand it on: there it is probed.
            lock: RunLock | None = None
            if os.name == "posix":
                lock = RunLock(outdir).reserve()  # RushesError("locked") when another process holds it
            else:
                err = _locked(outdir)
                if err:
                    raise err
            r_fd = w_fd = None
            try:
                run = Run(uuid.uuid4().hex[:12], take, profile, outdir, list(argv))
                run.log = tempfile.TemporaryFile()  # noqa: SIM115 (lives as long as the run record)
                cmd = [*self.prefix, *argv, "--json"]
                startup = None
                if events:
                    r_fd, w_fd = os.pipe()
                    if os.name == "posix":
                        cmd += ["--events", f"fd:{w_fd}"]
                    else:
                        target, startup = _handed_on(w_fd)
                        cmd += ["--events", target]
                env = {**os.environ, STUDIO_ENV: str(os.getpid())}  # a GPU this studio reserves is open to its runs
                options = dict(cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=run.log, env=env)
                if lock is not None:
                    fd = lock.transfer()
                    env[INHERITED_LOCK_ENV] = str(fd)
                    run.proc = paused.Watch(cmd, lock_fd=fd, pass_fds=(fd, w_fd) if w_fd is not None else (fd,), **options)
                else:
                    flags = procs.start_flags() | subprocess.CREATE_NO_WINDOW
                    run.proc = subprocess.Popen(cmd, startupinfo=startup, creationflags=flags, **options)
                    procs.put_in_job(run.proc)
            except BaseException as exc:
                if lock is not None:
                    lock.disown()
                for fd in (r_fd, w_fd):
                    if fd is not None:
                        os.close(fd)
                if isinstance(exc, OSError):
                    raise RushesError("internal", "the edit could not start", fix="try again") from exc
                raise
            if lock is not None:
                lock.disown()  # the run's process holds the folder now
            if w_fd is not None:
                os.close(w_fd)
            self._runs[run.run_id] = run
            self._prune()
        out: list[bytes] = []
        readers = [threading.Thread(target=lambda: out.append(run.proc.stdout.read()), daemon=True)]
        if r_fd is not None:
            readers.append(threading.Thread(target=self._events, args=(run, r_fd), daemon=True))
        for t in readers:
            t.start()
        threading.Thread(target=self._wait, args=(run, readers, out), daemon=True).start()
        if self.deadline is not None:  # shutdown may have missed a process that was still starting
            with contextlib.suppress(RushesError):
                self.cancel(run, grace_s=2.0)
        return run

    def _prune(self) -> None:
        ended = sorted((r for r in self._runs.values() if r.done.is_set()), key=lambda r: r.started)
        for r in ended[: max(0, len(ended) - KEEP_ENDED)]:
            del self._runs[r.run_id]
            if r.log is not None:
                r.tail = r.stderr_tail()
                r.log.close()

    def _events(self, run: Run, fd: int) -> None:
        unneeded = set()
        with open(fd, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("type") == "run_start":
                    run.events_run = ev.get("run")
                    unneeded = set(ev.get("unneeded") or {})
                if ev.get("type") == "start":
                    run.going = {*run.going, ev.get("stage")}
                elif ev.get("type") in TERMINAL:
                    run.going = run.going - {ev.get("stage")}
                if ev.get("type") == "done" and self.on_done is not None:
                    self.on_done(run, str(ev.get("stage")))
                if ev.get("type") == "done":
                    unneeded.update(ev.get("nothing_to_do") or {})
                if ev.get("stage") not in unneeded:
                    run.last_event = ev
                elif (run.last_event or {}).get("stage") in unneeded:
                    run.last_event = None

    def _wait(self, run: Run, readers: list[threading.Thread], out: list[bytes]) -> None:
        if os.name == "posix":
            helper = run.proc.proc
            try:
                helper.returncode = rc = os.waitstatus_to_exitcode(os.waitpid(helper.pid, 0)[1])
            except ChildProcessError:  # Popen.wait() would report success for an unknown status
                helper.returncode = 1  # mark the helper as reaped and failed
                rc = None
        else:
            rc = run.proc.wait()
        with run.lock:
            run.exited = True
            if os.name == "posix":
                run.proc.close()
            else:
                procs.close_job(run.proc)
        for t in readers:
            t.join(timeout=10)
        try:
            run.envelope = json.loads((out[0] if out else b"").decode() or "null")
        except ValueError:
            run.envelope = None
        with run.lock:
            run.exit_code, run.ended = rc, time.time()
            data = run.envelope.get("data") if isinstance(run.envelope, dict) else None
            waits = isinstance(data, dict) and data.get("waits_for") in ("signoff", "storyboard")
            run.state = "cancelled" if run.cancelled else "done" if rc == 0 else "waiting" if waits else "failed"
            run.done.set()

    def _control(self, run: Run, command: str) -> None:
        try:
            run.proc.control(command)
        except ProcessLookupError:
            raise RushesError("locked", "the edit has ended", fix="start a new run") from None
        except TimeoutError:
            if not command.startswith("cancel"):  # a stop is done as soon as the supervisor goes on
                run.state = "checking"
                raise RushesError("internal", "the edit does not answer", fix="check its status again") from None
        except PermissionError:
            what = command.split()[0]
            raise RushesError("internal", f"could not {what} the edit", fix="try again") from None

    def _need_live(self, run: Run, action: str) -> None:
        if run.state not in LIVE or run.exited or run.cancelled:
            raise RushesError("locked", f"run {run.run_id} already ended ({run.state}); cannot {action}", fix="start a new run")

    def cancel(self, run: Run, grace_s: float = KILL_GRACE_S) -> Run:
        if self.deadline is not None and os.name == "posix":
            # A pause or resume can hold the run lock until Studio exits. Only queue the stop.
            self._need_live(run, "cancel")
            run.cancelled = True
            try:
                run.proc.send(f"cancel {grace_s}")
            except OSError:
                run.cancelled = False  # it was not told: another try must be possible
                raise
            return run
        with run.lock:
            self._need_live(run, "cancel")
            if os.name != "posix":
                procs.terminate_job(run.proc._rushes_job)  # type: ignore[attr-defined]
            else:
                self._control(run, f"cancel {grace_s}")
            run.cancelled = True
            run.state = "cancelled"
        return run

    def pause(self, run: Run) -> Run:
        self._posix("pause")
        with run.lock:
            self._need_live(run, "pause")
            self._control(run, "pause")
            run.state = "paused"
        return run

    def resume(self, run: Run) -> Run:
        self._posix("resume")
        with run.lock:
            self._need_live(run, "resume")
            self._control(run, "resume")
            run.state = "running"
        return run

    @staticmethod
    def _posix(action: str) -> None:
        if not hasattr(signal, "SIGSTOP"):
            raise NotImplementedError(f"{action} needs POSIX signals (SIGSTOP / SIGCONT)")

    def shutdown(self, *others: Callable[[], None]) -> float:
        """Close admission and cancel live runs. The rest of shutdown shares this deadline."""
        if self.deadline is None:
            self.deadline = time.monotonic() + 2 * paused.ANSWER_S

        def stop(r: Run) -> None:
            try:
                self.cancel(r, grace_s=2.0)
            except Exception as e:  # noqa: BLE001 (one run that cannot be cancelled must not keep others alive)
                print(f"rushes serve: could not cancel run {r.run_id}: {e}", file=sys.stderr)

        # A start may still hold the registry lock. It checks the deadline after registering.
        stops = [threading.Thread(target=stop, args=(r,), daemon=True) for r in self._runs.copy().values() if r.state in LIVE]
        stops.extend(threading.Thread(target=fn, daemon=True) for fn in others)
        direct = []
        for t in stops:
            try:
                t.start()
            except RuntimeError:  # the system has no thread left
                direct.append(t)
        for t in direct:
            t.run()  # here instead: a cancel that is not sent leaves its edit running
        for t in stops:
            if t not in direct:
                t.join(max(0, self.deadline - time.monotonic()))
        return self.deadline
