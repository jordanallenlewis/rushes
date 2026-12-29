"""The child processes of one run's stage threads, so an interrupted run can stop them (ADR 0020).

Ctrl-C (or SIGTERM) reaches only the main thread; the stages run in their own threads and start ffmpeg, plugins and
other programs wherever they need them. A run binds its stage and placement threads to a ``Children`` registry; every
``subprocess.Popen`` started from a bound thread (``subprocess.run`` included) is recorded there. ``cancel()`` refuses
new processes from those threads and kills every recorded one that is still running (its whole process group when it
leads one, as plugins do), so the stage threads end promptly and can be joined before the run lock is released.

``subprocess.Popen`` is replaced once, process-wide, by a subclass that records itself for bound threads. In a supervised
edit, it also reports separate groups from every thread so Pause reaches commands started outside a stage.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Generator, Iterator
from typing import Any

_local = threading.local()
_install_lock = threading.Lock()
_BasePopen = subprocess.Popen
# Private to a supervised edit. The supervisor takes the same lock before stopping the edit, so it
# cannot catch a new session between its start and its entry in the run's list of children.
_starting = threading.Lock()  # lockf separates processes, not threads
_groups = None
if os.name == "posix" and "RUSHES_GROUPS_FD" in os.environ:
    _groups = int(os.environ.pop("RUSHES_GROUPS_FD"))
    os.set_inheritable(_groups, False)
    # Losing the supervisor wakes the paused edit with SIGHUP and SIGCONT. Let the edit's
    # interruption handlers clean up separate sessions, which receive neither signal.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGHUP, signal.default_int_handler)


class Children:
    """The processes one run's threads started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started: list[subprocess.Popen] = []
        self.cancelled = False

    def bind(self) -> None:
        """Record the processes the calling thread starts from now on (a stage or placement thread)."""
        install()
        _local.children = self

    def _add(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self.started.append(proc)
            late = self.cancelled
        if late:  # started while the run was being cancelled: it goes at once
            _kill(proc)

    def cancel(self) -> None:
        """Refuse new processes from bound threads and kill every recorded one still running."""
        with self._lock:
            self.cancelled = True
            procs = list(self.started)
        for p in procs:
            _kill(p)

    def stopped(self) -> bool:
        """No new process may start from a bound thread."""
        return self.cancelled

    def alive(self) -> list[subprocess.Popen]:
        """The recorded processes nobody has seen end yet."""
        with self._lock:
            return [p for p in self.started if p.returncode is None]


class Group(Children):
    """The processes of one part of a stage's work that runs beside others: they can be stopped alone, and they go with
    the run (``of``: its registry, None outside one)."""

    def __init__(self, of: Children | None) -> None:
        super().__init__()
        self.of = of

    def _add(self, proc: subprocess.Popen) -> None:
        super()._add(proc)
        if self.of is not None:
            self.of._add(proc)

    def stopped(self) -> bool:
        return self.cancelled or (self.of is not None and self.of.stopped())


_alone_lock = threading.Lock()
_alone = 0


@contextlib.contextmanager
def installed_modules_only() -> Iterator[None]:
    """For starting a ``multiprocessing`` child: like ``-P``, it takes no module from the folder it starts in, which may be
    the folder of somebody's videos."""
    global _alone
    with _alone_lock:
        _alone += 1
        if _alone == 1:
            installed_modules_only.before = os.environ.get("PYTHONSAFEPATH")  # type: ignore[attr-defined]
            os.environ["PYTHONSAFEPATH"] = "1"
    try:
        yield
    finally:
        with _alone_lock:
            _alone -= 1
            if _alone == 0:
                before = installed_modules_only.before  # type: ignore[attr-defined]
                os.environ.pop("PYTHONSAFEPATH") if before is None else os.environ.update(PYTHONSAFEPATH=before)


def current() -> Children | None:
    """The registry the calling thread is bound to: what a stage hands on to the threads it starts."""
    return getattr(_local, "children", None)


def unbind() -> None:
    _local.children = None


def _kill(proc: subprocess.Popen) -> None:
    job = getattr(proc, "_rushes_job", None)
    if job is not None:  # Windows: the plugin's Job Object, with everything it started
        terminate_job(job)
        return
    # A wrapper can have exited while its stopped command still holds a pipe. Polling would
    # reap the wrapper and release its number. Keep Popen from reaping it during the signal.
    lock = getattr(proc, "_waitpid_lock", None)
    if getattr(proc, "_rushes_group", False) and lock and lock.acquire(blocking=False):
        try:
            if proc.returncode is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
            return
        finally:
            lock.release()
    if proc.poll() is not None:
        return
    try:
        if os.name == "posix" and os.getpgid(proc.pid) == proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)  # a group leader (a plugin): it and what it started
        else:
            proc.kill()
    except OSError:
        pass


class _TrackedPopen(_BasePopen):  # type: ignore[misc, valid-type]
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        reg: Children | None = getattr(_local, "children", None)
        if reg is not None and reg.stopped():
            raise OSError("the run was cancelled: no new process starts")
        separate = kwargs.get("start_new_session") or kwargs.get("process_group") == 0
        if _groups is not None and separate:
            with self._starting_group(_groups, reg):
                super().__init__(*args, **kwargs)
                self._rushes_group = True
        else:
            super().__init__(*args, **kwargs)
            if reg is not None:
                reg._add(self)

    @contextlib.contextmanager
    def _starting_group(self, fd: int, reg: Children | None) -> Generator[None, None, None]:
        """Register a separate group with the supervisor before it can pause us."""
        import fcntl  # noqa: PLC0415

        with _starting:
            fcntl.lockf(fd, fcntl.LOCK_EX)
            try:
                yield
                if reg is not None:
                    reg._add(self)
                try:
                    os.write(fd, f"{self.pid}\n".encode())
                except OSError:
                    _kill(self)
                    raise
            finally:
                fcntl.lockf(fd, fcntl.LOCK_UN)


def install() -> None:
    """Replace ``subprocess.Popen`` with the recording subclass (once; idempotent)."""
    with _install_lock:
        if subprocess.Popen is not _TrackedPopen:
            subprocess.Popen = _TrackedPopen  # type: ignore[misc]


if _groups is not None:  # a supervised edit can start a command before the first stage binds
    install()


# ------------------------------------------------------------------------------------------------ Windows Job Objects
# Windows has no process groups to kill: a plugin is created suspended (``start_flags``), put in its own Job Object
# with KILL_ON_JOB_CLOSE, and only then resumed, so nothing it starts can escape the job. Terminating the job (or
# closing its last handle: ``close_job`` after the plugin was waited for, or this process ending) ends the plugin and
# every process it started. If the job cannot be set up the plugin never runs.
WINDOWS = os.name == "nt"
_CREATE_SUSPENDED = 0x4
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JobObjectExtendedLimitInformation = 9
_JobObjectBasicProcessIdList = 3
_SYNCHRONIZE = 0x00100000
_ENDED_S = 5.0  # how long to wait for the processes of a terminated job


def start_flags() -> int:
    """``creationflags`` for a plugin's Popen: suspended on Windows (``put_in_job`` resumes it), 0 elsewhere."""
    return _CREATE_SUSPENDED if WINDOWS else 0


def put_in_job(proc: subprocess.Popen, *, limits: tuple[int, int] | None = None) -> None:
    """Windows: put the suspended ``proc`` in a new kill-on-close Job Object (``proc._rushes_job``) and resume it.
    Optional limits apply to the whole job (processes, bytes). On any failure the process is killed (it never ran)
    and OSError is raised. A no-op elsewhere."""
    if not WINDOWS:
        return
    api = _api()
    job = api.create_job(*limits) if limits else api.create_job()
    if not job:
        proc.kill()
        raise OSError("cannot create a Job Object for the plugin")
    handle = int(proc._handle)  # type: ignore[attr-defined]
    if not api.assign(job, handle):
        proc.kill()
        api.close(job)
        raise OSError("cannot put the plugin in its Job Object")
    proc._rushes_job = job  # type: ignore[attr-defined]
    if not api.resume(handle):
        api.terminate(job)
        close_job(proc)
        raise OSError("cannot resume the plugin")


def close_job(proc: subprocess.Popen) -> None:
    """Release the plugin's Job Object handle (once; anything still in the job ends with it)."""
    job = getattr(proc, "_rushes_job", None)
    if job is not None:
        proc._rushes_job = None  # type: ignore[attr-defined]
        _api().close(job)


def terminate_job(job: Any) -> None:
    """End every process in a Job Object (Windows), and wait until they have ended: until then their files are in use."""
    try:
        _api().terminate(job)
    except (OSError, AttributeError):
        pass


class _Win:
    """The kernel32 / ntdll calls, with explicit handle types (never truncated to a C int)."""

    def __init__(self) -> None:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        self.ct, self.wt = ctypes, wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.restype = wintypes.BOOL
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.restype = wintypes.BOOL
        k.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.QueryInformationJobObject.restype = wintypes.BOOL
        k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.WaitForSingleObject.restype = wintypes.DWORD
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        nt = ctypes.WinDLL("ntdll")  # type: ignore[attr-defined]
        nt.NtResumeProcess.restype = ctypes.c_long
        nt.NtResumeProcess.argtypes = [wintypes.HANDLE]
        self.k, self.nt = k, nt

    def create_job(self, processes: int = 0, memory: int = 0) -> Any:
        ct, wt = self.ct, self.wt

        class Basic(ct.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ct.c_int64), ("PerJobUserTimeLimit", ct.c_int64),
                        ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ct.c_size_t),
                        ("MaximumWorkingSetSize", ct.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                        ("Affinity", ct.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]  # fmt: skip

        class Extended(ct.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ct.c_uint64 * 6),
                        ("ProcessMemoryLimit", ct.c_size_t), ("JobMemoryLimit", ct.c_size_t),
                        ("PeakProcessMemoryUsed", ct.c_size_t), ("PeakJobMemoryUsed", ct.c_size_t)]  # fmt: skip

        job = self.k.CreateJobObjectW(None, None)
        if not job:
            return None
        info = Extended()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if processes and memory:
            info.BasicLimitInformation.LimitFlags |= 0x8 | 0x200  # ACTIVE_PROCESS and JOB_MEMORY
            info.BasicLimitInformation.ActiveProcessLimit = processes
            info.JobMemoryLimit = memory
        if not self.k.SetInformationJobObject(job, _JobObjectExtendedLimitInformation, ct.byref(info), ct.sizeof(info)):
            self.k.CloseHandle(job)
            return None
        return job

    def assign(self, job: Any, handle: int) -> bool:
        return bool(self.k.AssignProcessToJobObject(job, handle))

    def resume(self, handle: int) -> bool:
        return self.nt.NtResumeProcess(handle) >= 0  # an NTSTATUS: negative is failure

    def members(self, job: Any) -> list[int]:
        """The ids of the processes in the job."""
        ct, wt = self.ct, self.wt

        class Ids(ct.Structure):
            _fields_ = [("assigned", wt.DWORD), ("listed", wt.DWORD), ("ids", ct.c_size_t * 512)]

        found = Ids()
        # a job with more than fit is no error here: those that fit are listed
        self.k.QueryInformationJobObject(job, _JobObjectBasicProcessIdList, ct.byref(found), ct.sizeof(found), None)
        return list(found.ids[: found.listed])

    def terminate(self, job: Any) -> None:
        handles = [h for pid in self.members(job) if (h := self.k.OpenProcess(_SYNCHRONIZE, False, pid))]
        self.k.TerminateJobObject(job, 137)
        end = time.monotonic() + _ENDED_S
        for h in handles:
            self.k.WaitForSingleObject(h, max(0, int(1000 * (end - time.monotonic()))))
            self.k.CloseHandle(h)

    def close(self, job: Any) -> None:
        self.k.CloseHandle(job)


_WIN: _Win | None = None


def _api() -> _Win:
    global _WIN
    if _WIN is None:
        _WIN = _Win()
    return _WIN


_DRAIN_S = 5.0  # after a timeout kill: how long to wait for the pipes to close before giving up on the output


def program_for_text(name: str) -> str | None:
    """The full path of the program ``name`` when it can safely be handed a text as an argument, else None (also when
    there is none). Windows runs a batch file (``.cmd``, ``.bat``) through its command interpreter, which reads ``&``
    and ``>`` in the text as commands of their own."""
    path = shutil.which(name)
    if path and WINDOWS and path.lower().endswith((".cmd", ".bat")):
        return None
    return path


def run_group(command: list[str], *, timeout: float, input_text: str | None = None, **kwargs: Any) -> subprocess.CompletedProcess:
    """Run a command-line tool with a bounded lifetime. Stdin is closed unless given text.
    The tool leads its own process group (on Windows: its own kill-on-close Job Object), and on a timeout (or any exit) the whole group is killed, so a
    wrapper's native child (a ``.cmd`` shim's node.exe) never outlives the call. After a timeout kill the output is
    drained for at most ``_DRAIN_S`` seconds.

    Raises ``subprocess.TimeoutExpired`` like ``subprocess.run``. Output is captured as text.
    """
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    if WINDOWS:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | start_flags()
    proc = subprocess.Popen(
        command,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        start_new_session=os.name == "posix",
        **_pipes(kwargs),
    )
    put_in_job(proc)  # Windows: resumed only once it is in its job; raises OSError (and kills it) when that fails
    try:
        out, err = proc.communicate(input=input_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            proc.communicate(timeout=_DRAIN_S)
        except subprocess.TimeoutExpired:
            pass  # something outside the group still holds a pipe: give up on its output
        raise
    except BaseException:
        _kill_group(proc)
        raise
    finally:
        _kill_group(proc)  # grandchildren the tool left behind
        close_job(proc)
    return subprocess.CompletedProcess(command, proc.returncode, out, err)


def _pipes(kwargs: dict[str, Any]) -> dict[str, Any]:
    out = dict(kwargs)
    if out.pop("capture_output", False):
        out["stdout"] = subprocess.PIPE
        out["stderr"] = subprocess.PIPE
    out.pop("check", None)
    return out


def _kill_group(proc: subprocess.Popen) -> None:
    if os.name != "posix":
        job = getattr(proc, "_rushes_job", None)
        if job is not None:  # the whole tree: a .cmd shim and the program it started
            terminate_job(job)
        elif proc.poll() is None:
            proc.kill()
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        pass
