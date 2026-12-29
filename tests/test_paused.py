"""A paused run whose studio is gone: it ends, its project is free, and nothing else is touched (rushes.paused)."""

import contextlib
import os
import signal
import subprocess
import sys
import time
from unittest.mock import MagicMock, Mock

import pytest

from rushes import paused
from rushes.cache import RunLock
from rushes.contract import RushesError

posix = pytest.mark.skipif(os.name != "posix", reason="Windows cannot pause a run")

# A run: holds its folder, has a program of its own in its group, and ends by itself after two minutes.
RUN = r"""
import os, signal, subprocess, sys, time
from pathlib import Path
from rushes.cache import RunLock
here = Path(sys.argv[1])
def fork(*args):
    pid = os.fork()
    if pid == 0:
        time.sleep(30)
        os._exit(0)
    (here / "late.part").write_text(str(pid))
    (here / "late.part").rename(here / "late")
    os._exit(0)
if here.name == "fork":
    signal.signal(signal.SIGTERM, fork)
if here.name == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
with RunLock(here):
    kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    (here / "kid.part").write_text(str(kid.pid))
    (here / "kid.part").rename(here / "kid")
    time.sleep(120)
"""

# A studio: the real run registry, told what to do line by line. "die" is a crash right after a pause began.
STUDIO = r"""
import os, signal, sys
from pathlib import Path
from rushes.serve.runs import Runs
runs, mine = Runs(Path.cwd()), {}
runs.prefix = [sys.executable, sys.argv[1]]
for line in sys.stdin:
    what, _, where = line.strip().partition(" ")
    if what == "start":
        mine[where] = runs.start("take", "talking-head", Path(where), [where], events=False)
        p = mine[where].proc
        print(p.pid, p.proc.pid, flush=True)
        continue
    if what == "die":
        runs.pause(mine[where])
    if what in ("die", "die-before"):
        os.kill(os.getpid(), signal.SIGKILL)
    if what == "close":
        runs.shutdown()
        for r in mine.values():
            r.done.wait(20)
    else:
        getattr(runs, what)(mine[where])
    print("ok", flush=True)
"""


def look(pid):
    """Test observations only. Get the state and start time of a known child."""
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{pid}/stat", "rb") as f:
                fields = f.read().rpartition(b")")[2].split()
        except OSError:
            return None
        return int(fields[2]), fields[0].decode(), fields[19]
    ps = subprocess.run(
        ["ps", "-p", str(pid), "-o", "pgid=", "-o", "state=", "-o", "lstart="],
        capture_output=True,
        text=True,
        check=False,
    )
    row = ps.stdout.split(None, 2)
    return (int(row[0]), row[1][0], row[2]) if len(row) == 3 else None


def stopped(pid):
    return bool((row := look(pid)) and row[1] == "T")


def there(pid):
    row = look(pid)
    return row is not None and row[1] != "Z"


def until(what, secs=20.0):
    end = time.monotonic() + secs
    while not what():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.05)


def free(folder):
    try:
        with RunLock(folder):
            return True
    except RushesError:
        return False


class Studio:
    def __init__(self, tmp_path, name="studio"):
        (tmp_path / "run.py").write_text(RUN)
        (tmp_path / "studio.py").write_text(STUDIO)
        self.base, self.runs, self.known = tmp_path / name, {}, {}
        cmd = [sys.executable, str(tmp_path / "studio.py"), str(tmp_path / "run.py")]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def tell(self, what, answer=True):
        self.proc.stdin.write(what + "\n")
        self.proc.stdin.flush()
        return self.proc.stdout.readline().strip() if answer else None

    def start(self, name="a"):
        """A run that is at work: its folder, its id, and the id of the program it started."""
        folder = self.base / name
        pid, helper = map(int, self.tell(f"start {folder}").split())
        self.known[pid] = helper, look(helper)[2]
        until(lambda: (folder / "kid").exists())
        self.runs[pid] = look(pid)[2]
        return folder, pid, int((folder / "kid").read_text())

    def pause(self, folder, pid):
        assert self.tell(f"pause {folder}") == "ok"
        until(lambda: stopped(pid))

    def crash(self):
        self.proc.kill()
        self.proc.wait()

    def helpers(self):
        """The helpers for the runs of this studio, by the run they watch."""
        return {
            pid: helper
            for pid, (helper, start) in self.known.items()
            if (row := look(helper)) and row[1] != "Z" and row[2] == start
        }


@pytest.fixture
def studio(tmp_path):
    made = []

    def new(name="studio"):
        made.append(Studio(tmp_path, name))
        return made[-1]

    yield new
    for s in made:  # also when the test failed: nothing it started stays
        s.crash()
        for pid, start in s.runs.items():
            if (row := look(pid)) and row[2] == start:
                with contextlib.suppress(ProcessLookupError, PermissionError):  # macOS: only ended programs are left
                    os.killpg(pid, signal.SIGKILL)
                until(lambda p=pid: not there(p))


@posix
def test_a_killed_studio_frees_the_project(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    assert not free(folder) and list(s.helpers()) == [pid]
    s.crash()
    until(lambda: not there(pid) and not there(kid) and not s.helpers())
    assert free(folder)


@posix
def test_one_helper_until_exit(studio):
    s = studio()
    folder, pid, kid = s.start()
    helper = s.helpers()[pid]
    assert os.getsid(pid) == helper and os.getpgid(pid) == pid
    assert (folder / ".lock").read_bytes()[1:] == str(helper).encode()
    s.pause(folder, pid)
    s.pause(folder, pid)
    assert s.tell(f"resume {folder}") == "ok"
    assert s.helpers() == {pid: helper} and there(pid) and not stopped(pid)
    s.pause(folder, pid)
    assert s.tell(f"cancel {folder}") == "ok"
    until(lambda: not there(pid) and not there(kid) and not s.helpers())
    assert free(folder)


@posix
def test_a_run_that_went_on_is_left_to_finish(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    assert s.tell(f"resume {folder}") == "ok"
    s.crash()
    time.sleep(0.5)
    assert there(pid) and there(kid) and not free(folder)


@posix
def test_a_studio_that_closes_ends_its_paused_run(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    assert s.tell("close") == "ok"
    until(lambda: not there(pid) and not there(kid) and not s.helpers())
    assert free(folder)


@posix
def test_only_the_run_of_the_studio_that_is_gone_ends(studio):
    one, two = studio("one"), studio("two")
    gone = [one.start("a"), one.start("b")]
    at_work, other = one.start("c"), two.start("a")
    for folder, pid, _kid in gone:
        one.pause(folder, pid)
    two.pause(*other[:2])
    assert len(one.helpers()) == 3
    one.crash()
    until(lambda: not any(there(p) for _f, pid, kid in gone for p in (pid, kid)) and list(one.helpers()) == [at_work[1]])
    assert all(free(folder) for folder, _pid, _kid in gone)
    assert there(at_work[1]) and not stopped(at_work[1])
    assert stopped(other[1]) and list(two.helpers()) == [other[1]]
    assert two.tell(f"resume {other[0]}") == "ok" and there(other[1])


@posix
@pytest.mark.parametrize("when, ends", [("die", True), ("die-before", False)])
def test_the_studio_goes_away_while_it_pauses(studio, when, ends):
    """Killed right after the run was stopped: it ends. Killed just before: it was never paused and goes on."""
    s = studio()
    folder, pid, _kid = s.start()
    s.tell(f"{when} {folder}", answer=False)
    s.proc.wait(timeout=20)
    if ends:
        until(lambda: not there(pid))
    until(lambda: bool(s.helpers()) is not ends)
    assert there(pid) is not ends and free(folder) is ends


@posix
def test_a_computer_that_sleeps_is_not_a_crash(studio):
    """Asleep, every process stands still and the pipe stays open. Here the studio and the helper are stopped longer
    than any time limit of the helper."""
    s = studio()
    folder, pid, _kid = s.start()
    s.pause(folder, pid)
    helper = s.helpers()[pid]
    for p in (s.proc.pid, helper):
        os.kill(p, signal.SIGSTOP)
    time.sleep(paused.GRACE_S + 1)
    for p in (helper, s.proc.pid):
        os.kill(p, signal.SIGCONT)
    time.sleep(1)
    assert stopped(pid) and s.helpers() == {pid: helper}
    assert s.tell(f"resume {folder}") == "ok" and there(pid) and s.helpers() == {pid: helper}


def test_windows_cannot_pause_so_nothing_changes(tmp_path, monkeypatch):
    from rushes.serve.runs import Run, Runs

    monkeypatch.delattr(signal, "SIGSTOP", raising=False)
    monkeypatch.setattr(paused, "Watch", Mock(side_effect=AssertionError))
    run = Run("r", "take", "talking-head", tmp_path, [])
    with pytest.raises(NotImplementedError):
        Runs(tmp_path).pause(run)
    assert run.view()["state"] == "running"


@posix
def test_pause_before_child_adopts_lock(tmp_path):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    runs.prefix = [sys.executable, "-c", "import time; time.sleep(30)"]
    run = runs.start("take", "p", tmp_path, [], events=False)
    try:
        runs.pause(run)
        until(lambda: stopped(run.proc.pid))
        assert (tmp_path / ".lock").read_bytes()[1:] == str(run.proc.proc.pid).encode()
        with pytest.raises(RushesError, match="cannot tell"), RunLock(tmp_path):
            pass
    finally:
        runs.cancel(run)
        assert run.done.wait(10)


def test_paused_run_refuses_changes_with_a_way_out(tmp_path):
    from rushes.serve.runs import Run, Runs

    runs = Runs(tmp_path)
    runs._runs["r"] = Run("r", "take", "p", tmp_path, [], state="paused")
    for hold in (runs.hold("take"), runs.hold_folders([tmp_path]), contextlib.nullcontext()):
        with pytest.raises(RushesError, match="a paused edit") as err, hold:
            runs.start("take", "p", tmp_path, [])
        assert "/r/resume" in err.value.fix and "/r/cancel" in err.value.fix


@posix
def test_helper_loss_needs_no_second_pause(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    until(lambda: stopped(kid))
    os.kill(s.helpers()[pid], signal.SIGKILL)
    until(lambda: not there(pid) and not there(kid), secs=4)
    s.crash()
    assert free(folder)


@posix
def test_cancel_finishes_after_studio_dies(studio):
    s = studio()
    folder, pid, kid = s.start("stubborn")
    s.pause(folder, pid)
    assert s.tell(f"cancel {folder}") == "ok"
    s.crash()
    until(lambda: not there(pid) and not there(kid) and free(folder), secs=9)


@posix
def test_paused_leader_dies_alone(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    os.kill(pid, signal.SIGKILL)
    until(lambda: not there(kid) and free(folder), secs=4)


@posix
def test_child_born_during_cleanup(studio):
    s = studio()
    folder, pid, _ = s.start("fork")
    s.pause(folder, pid)
    s.crash()
    until(lambda: (folder / "late").exists(), secs=4)
    late = int((folder / "late").read_text())
    until(lambda: not there(late) and free(folder), secs=4)


@posix
def test_adoption_never_blanks_the_holder(tmp_path):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    script = tmp_path / "adopt.py"
    script.write_text("""
import os, signal, sys
from rushes.cache import RunLock
truncate = os.ftruncate
def stop(fd, n):
    truncate(fd, n)
    if n == 1:
        os.kill(os.getpid(), signal.SIGSTOP)
os.ftruncate = stop
with RunLock(sys.argv[1]):
    os.kill(os.getpid(), signal.SIGSTOP)
""")
    runs.prefix = [sys.executable, str(script)]
    run = runs.start("take", "p", tmp_path, [str(tmp_path)], events=False)
    try:
        until(lambda: stopped(run.proc.pid))
        assert (tmp_path / ".lock").read_bytes()[1:] == str(run.proc.proc.pid).encode()
        assert not free(tmp_path)
    finally:
        os.kill(run.proc.pid, signal.SIGCONT)
        if not run.done.wait(1):
            runs.cancel(run, grace_s=0.1)
            assert run.done.wait(5)


@posix
def test_late_disown_never_writes_over_next_owner(tmp_path, monkeypatch):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    script = tmp_path / "release.py"
    script.write_text("""
import pathlib, sys
from rushes.cache import RunLock
with RunLock(sys.argv[1]):
    pass
pathlib.Path("released").touch()
""")
    runs.prefix = [sys.executable, str(script)]
    original = RunLock.disown

    def delayed(lock, *args):
        monkeypatch.setattr(RunLock, "disown", original)
        until(lambda: (tmp_path / "released").exists() and free(tmp_path))
        with RunLock(tmp_path):
            before = lock.path.read_bytes()
            original(lock, *args)
            assert lock.path.read_bytes() == before

    monkeypatch.setattr(RunLock, "disown", delayed)
    run = runs.start("take", "p", tmp_path, [str(tmp_path)], events=False)
    assert run.done.wait(5)


@pytest.mark.parametrize("raw", [b"42", "²".encode(), b"1" * 5000, b"2147483648", b"0", b"-3"])
def test_lock_text_never_identifies_a_process(tmp_path, raw):
    lock = RunLock(tmp_path)
    lock.path.write_bytes(b"\x00" + raw)
    error = lock._refused()
    assert "kill" not in error.fix and "pid" not in error.message
    assert "cannot tell" in error.message


@posix
def test_unrelated_stopped_group_is_never_named(studio, tmp_path):
    s = studio()
    folder, pid, _ = s.start()
    s.pause(folder, pid)
    with RunLock(tmp_path) as lock:
        os.pwrite(lock.transfer(), str(pid).encode(), 1)
        with pytest.raises(RushesError) as exc, RunLock(tmp_path):
            pass
        assert str(pid) not in exc.value.message and "kill" not in exc.value.fix
    assert stopped(pid)


def test_audit_exempts_only_the_helper(tmp_path):
    from .outside import Watch

    watch = Watch(tmp_path)
    watch.begin("test")
    for package in ("rushes", "notrushes"):
        watch._program(["python", "-I", "-S", str(tmp_path / "src" / package / "paused.py")], tmp_path)
        assert bool(watch.undeclared("test")) == (package != "rushes")


def test_windows_lock_never_reads_a_pid(tmp_path, monkeypatch):
    from rushes import cache

    crt = Mock()
    monkeypatch.setattr(cache, "fcntl", None)
    monkeypatch.setattr(cache, "msvcrt", crt, raising=False)
    with RunLock(tmp_path) as lock:
        assert lock.path.read_bytes()[1:] == str(os.getpid()).encode()
        crt.locking.side_effect = [OSError(), None]
        with pytest.raises(RushesError, match="cannot tell"), RunLock(tmp_path):
            pass
    assert [c.args[1] for c in crt.locking.call_args_list] == [crt.LK_NBLCK, crt.LK_NBLCK, crt.LK_UNLCK]


@posix
@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_child_is_never_reaped_before_group_cleanup(monkeypatch, platform):
    import socket

    events = []
    child = Mock(pid=42)
    child.wait.side_effect = lambda: events.append("reaped") or 0
    fake = MagicMock()
    monkeypatch.setattr(paused, "select", fake)
    if platform == "darwin":
        queue = fake.kqueue.return_value = Mock(spec=["control", "fileno", "close"])  # all a kqueue has: no ``with``
        fake.select.return_value = ([queue], [], [])
    else:
        del fake.kqueue
        monkeypatch.setattr(os, "pidfd_open", lambda pid: os.dup(1), raising=False)
        fake.select.side_effect = lambda readers, *args: (readers, [], [])
    monkeypatch.setattr(os, "killpg", lambda *args: events.append("group"))
    server, helper = socket.socketpair()
    with server, helper, os.fdopen(helper.detach(), "r+b", buffering=0) as pipe:
        os.write(server.fileno(), b"pause\n")  # pending as the child exits
        paused._serve(child, pipe)
    assert events == ["group", "reaped"]
    if platform == "darwin":
        queue.close.assert_called()
        fake.kevent.assert_called_once_with(42, filter=fake.KQ_FILTER_PROC, flags=fake.KQ_EV_ADD, fflags=fake.KQ_NOTE_EXIT)


@posix
def test_studio_helper_error_is_private(tmp_path, monkeypatch):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    runs.prefix = [sys.executable, "-c", "import time; time.sleep(60)"]
    monkeypatch.setattr(paused, "Watch", Mock(side_effect=PermissionError("private executable")))
    with pytest.raises(RushesError) as exc:
        runs.start("take", "p", tmp_path, [], events=False)
    assert "private executable" not in exc.value.message and free(tmp_path)


@posix
def test_supervisor_keeps_lock_until_exit(tmp_path):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    script = """
import pathlib, time
from rushes.cache import RunLock
with RunLock("."):
    pass
pathlib.Path("finishing").touch()
time.sleep(60)
"""
    runs.prefix = [sys.executable, "-c", script]
    run = runs.start("take", "p", tmp_path, [], events=False)
    try:
        until(lambda: (tmp_path / "finishing").exists())
        assert not free(tmp_path)
    finally:
        runs.cancel(run)
        assert run.done.wait(5)
    assert free(tmp_path) and run.view()["pid"] is None


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="Linux without pidfds")
def test_no_pidfd_still_reserves_the_group(monkeypatch):
    import socket

    monkeypatch.delattr(os, "pidfd_open", raising=False)
    monkeypatch.delattr(paused.select, "kqueue", raising=False)
    child = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    server, helper = socket.socketpair()
    with server, helper, os.fdopen(helper.detach(), "r+b", buffering=0) as pipe:
        assert paused._serve(child, pipe) == 0
    assert child.returncode == 0


# ------------------------------------------------------------------------------------------- a signal the system refuses
LEADER = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); sys.exit(3)"


@pytest.fixture
def group():
    """A child that leads a group of its own and is not collected; at the end nothing of it stays."""
    made = []

    def new(code):
        made.append(subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, start_new_session=True))
        return made[-1]

    real = os.killpg
    yield new
    for child in made:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            real(child.pid, signal.SIGKILL)
        child.wait()


def has_ended(child):
    with paused._exit(child.pid) as exited:
        assert exited([], 20)


def refuse(monkeypatch, *signals):
    real = os.killpg

    def killpg(pid, sig):
        if not signals or sig in signals:
            raise PermissionError(1, "Operation not permitted")
        real(pid, sig)

    monkeypatch.setattr(os, "killpg", killpg)


@posix
def test_a_refused_signal_is_an_error_while_anything_lives(group, monkeypatch):
    alone, leader, alive = group("raise SystemExit(3)"), group(LEADER), group("import time; time.sleep(60)")
    has_ended(alone)
    has_ended(leader)
    refuse(monkeypatch)
    monkeypatch.setattr(paused, "MAC", True)
    paused._end(alone.pid)  # what macOS says of an ended edit
    for child in (leader, alive):
        with pytest.raises(PermissionError):
            paused._end(child.pid)
    with monkeypatch.context() as m, pytest.raises(PermissionError):  # nobody can say what lives
        m.setattr(paused.subprocess, "run", Mock(side_effect=FileNotFoundError))
        paused._end(alone.pid)
    monkeypatch.setattr(paused, "MAC", False)  # no other system does that
    with pytest.raises(PermissionError):
        paused._end(alone.pid)


@posix
@pytest.mark.parametrize("code", ["raise SystemExit(3)", LEADER], ids=["alone", "with a program of its own"])
def test_the_exit_code_is_collected_when_the_last_signal_is_refused(group, monkeypatch, code):
    import socket

    child = group(code)
    refuse(monkeypatch)
    monkeypatch.setattr(paused, "MAC", True)
    server, helper = socket.socketpair()
    with server, helper, os.fdopen(helper.detach(), "r+b", buffering=0) as pipe:
        if code == LEADER:
            with pytest.raises(PermissionError):
                paused._serve(child, pipe)
        else:
            assert paused._serve(child, pipe) == 3
    assert child.returncode == 3


@posix
def test_a_refused_pause_is_told_at_once_and_the_edit_goes_on(group, monkeypatch):
    import socket
    import threading

    child, codes = group("import time; time.sleep(60)"), []
    refuse(monkeypatch, signal.SIGSTOP)
    monkeypatch.setattr(paused.time, "sleep", Mock(side_effect=AssertionError("it waited")))
    server, helper = socket.socketpair()
    with server, os.fdopen(helper.detach(), "r+b", buffering=0) as pipe:
        t = threading.Thread(target=lambda: codes.append(paused._serve(child, pipe)))
        t.start()
        server.settimeout(20)
        assert server.recv(99) == f"{child.pid}\n".encode()
        server.sendall(b"pause\n")
        assert server.recv(99) == b"refused\n"
        assert not stopped(child.pid) and there(child.pid)
        server.sendall(b"cancel 5\n")
        assert server.recv(99) == b"ok\n"
        t.join(20)
    assert codes == [-signal.SIGTERM]


@posix
@pytest.mark.parametrize("how", ["ends", "cancelled", "cancelled while paused"])
def test_an_ended_edit_keeps_its_exit_code_on_every_system(tmp_path, how):
    """With the real signals: macOS refuses the last one when only the ended edit is left."""
    code = "raise SystemExit(7)" if how == "ends" else "import time; time.sleep(60)"
    log = tmp_path / "log"
    with open(log, "wb") as err:
        watch = paused.Watch([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=err)
    try:
        if how != "ends":
            if how == "cancelled while paused":
                watch.control("pause")
            watch.control("cancel 10")
        assert watch.wait(20) == (7 if how == "ends" else -signal.SIGTERM)
    finally:
        watch.close()
    assert b"Traceback" not in log.read_bytes()


@pytest.mark.skipif(sys.platform != "darwin", reason="what macOS itself answers")
def test_macos_refuses_a_signal_to_a_group_that_has_ended(group):
    child = group("pass")
    has_ended(child)
    until(lambda: not there(child.pid))
    with pytest.raises(PermissionError):
        os.killpg(child.pid, signal.SIGKILL)
    paused._end(child.pid)
    os.kill(child.pid, signal.SIGTERM)  # to the ended process alone it is no error


# ---------------------------------------------------------------------------------- a busy server, a helper that hangs
@posix
def test_a_server_with_very_many_open_files_can_start_an_edit():
    """``select`` takes no descriptor above 1023, and the helper inherits the server's number for its channel."""
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < 1200:
        pytest.skip("this system allows no 1200 open files")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, 1200), hard))
    many = []
    try:
        while not many or many[-1] < 1030:
            many.append(os.open(os.devnull, os.O_RDONLY))
        watch = paused.Watch([sys.executable, "-c", "raise SystemExit(7)"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        assert watch.wait(20) == 7
        watch.close()
    finally:
        for fd in many:
            os.close(fd)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


@posix
def test_a_helper_that_hangs_holds_up_nothing_else(tmp_path, monkeypatch):
    from rushes.serve.runs import Runs

    monkeypatch.setattr(paused, "ANSWER_S", 0.5, raising=False)
    runs = Runs(tmp_path)
    runs.prefix = [sys.executable, "-c", "import time; time.sleep(60)"]
    first, second = (runs.start("take", p, tmp_path / p, [], events=False) for p in ("a", "b"))
    for run in (first, second):
        run.proc.control("resume")
    for hangs, other in ((second, first),):  # shutdown asks the newest first
        os.kill(hangs.proc.proc.pid, signal.SIGSTOP)
        try:
            with pytest.raises(RushesError, match="does not answer"):
                runs.pause(hangs)
            assert hangs.view()["state"] == "checking"
            begun = time.monotonic()
            runs.shutdown()
            assert time.monotonic() - begun < 10 and other.done.wait(10)
            assert not hangs.done.is_set()
        finally:
            os.kill(hangs.proc.proc.pid, signal.SIGCONT)
        assert hangs.done.wait(10) and hangs.state == "cancelled"  # it reads the stop as soon as it goes on


@posix
def test_a_late_answer_shows_up_without_another_command(tmp_path, monkeypatch):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    runs.prefix = [sys.executable, "-c", "import time; time.sleep(60)"]
    run = runs.start("take", "p", tmp_path, [], events=False)
    watch = run.proc
    monkeypatch.setattr(paused, "ANSWER_S", 0.1)
    try:
        for command, expected in (("pause", "paused"), ("resume", "running")):
            os.kill(watch.proc.pid, signal.SIGSTOP)
            until(lambda: stopped(watch.proc.pid))
            with pytest.raises(RushesError, match="does not answer"):
                getattr(runs, command)(run)
            assert run.view()["state"] == "checking"
            os.kill(watch.proc.pid, signal.SIGCONT)
            until(lambda held=command == "pause": stopped(watch.pid) == held)
            until(lambda state=expected: run.view()["state"] == state)
    finally:
        os.kill(watch.proc.pid, signal.SIGCONT)
        runs.shutdown()
        assert run.done.wait(10)


@posix
def test_a_late_answer_is_not_taken_for_the_next_one(tmp_path, monkeypatch):
    monkeypatch.setattr(paused, "ANSWER_S", 0.5, raising=False)
    watch = paused.Watch([sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL)
    try:
        os.kill(watch.proc.pid, signal.SIGSTOP)
        with pytest.raises(TimeoutError):
            watch.control("pause")
        os.kill(watch.proc.pid, signal.SIGCONT)
        monkeypatch.setattr(paused, "ANSWER_S", 20.0)
        watch.control("resume")
        assert not stopped(watch.pid)
        watch.control("pause")
        until(lambda: stopped(watch.pid))  # Linux shows it up to a millisecond after the signal
    finally:
        os.kill(watch.proc.pid, signal.SIGCONT)
        watch.control("cancel 5")
        assert watch.wait(20) == -signal.SIGTERM
        watch.close()


@posix
def test_a_helper_that_never_starts_is_given_up(tmp_path, monkeypatch):
    stub = tmp_path / "stub"
    stub.write_text("#!/bin/sh\nexec sleep 5\n")
    stub.chmod(0o755)
    monkeypatch.setattr(paused, "executable", str(stub))
    monkeypatch.setattr(paused, "START_S", 0.3, raising=False)
    begun = time.monotonic()
    with pytest.raises(OSError, match="could not start"):
        paused.Watch(["true"])
    assert time.monotonic() - begun < 4


@pytest.mark.parametrize("link", ["symlink_to", "hardlink_to"])
@pytest.mark.parametrize("start", ["direct", "studio"])
def test_a_linked_lock_is_never_written_through(tmp_path, start, link):
    from rushes.serve.runs import Runs

    other, folder = tmp_path / "other.txt", tmp_path / "out"
    other.write_text("something of the person")
    folder.mkdir()
    try:
        getattr(folder / ".lock", link)(other)
    except OSError:
        pytest.skip("no links here")
    with pytest.raises(RushesError, match="is not a plain file"):
        if start == "direct":
            RunLock(folder).__enter__()
        else:
            runs = Runs(tmp_path)
            runs.prefix = [sys.executable, "-c", "pass"]
            run = runs.start("take", "p", folder, [], events=False)
            run.done.wait(20)
    assert other.read_text() == "something of the person"


@posix
def test_a_paused_edit_is_ended_when_it_cannot_go_on(group, monkeypatch, tmp_path):
    """SIGKILL needs no resume, and an edit that does not end at SIGTERM is ended by it on every system."""
    import socket
    import threading

    ready, codes = tmp_path / "ready", []
    child = group(f"import signal, time; signal.signal(15, signal.SIG_IGN); open({str(ready)!r}, 'w').close(); time.sleep(60)")
    until(ready.exists)
    refuse(monkeypatch, signal.SIGCONT)
    server, helper = socket.socketpair()
    with server, os.fdopen(helper.detach(), "r+b", buffering=0) as pipe:
        t = threading.Thread(target=lambda: codes.append(paused._serve(child, pipe)))
        t.start()
        server.settimeout(20)
        assert server.recv(99)
        for command in (b"pause\n", b"cancel 0.5\n"):
            server.sendall(command)
            assert server.recv(99) == b"ok\n"
        t.join(20)
    assert codes == [-signal.SIGKILL]


@posix
def test_a_run_whose_helper_somebody_else_collected_ends_too(tmp_path):
    """With SIGCHLD ignored the system collects it at once, and nobody can ask for its exit code."""
    from rushes.serve.runs import Runs

    was = signal.signal(signal.SIGCHLD, signal.SIG_IGN)
    try:
        runs = Runs(tmp_path)
        runs.prefix = [sys.executable, "-c", "raise SystemExit(3)"]
        run = runs.start("take", "p", tmp_path, [], events=False)
        assert run.done.wait(20) and run.ended and free(tmp_path)
        assert run.state == "failed" and run.exit_code is None
        assert run.proc.wait() != 0
        run.proc.stdout.close()
        run.log.close()
    finally:
        signal.signal(signal.SIGCHLD, was)


@pytest.mark.parametrize("answer", ["error", "timeout", "other group", "ended"])
def test_mac_pause_needs_evidence_before_the_deadline(monkeypatch, answer):
    sent, limits = [], []

    def ps(*args, **kwargs):
        limits.append(kwargs.get("timeout"))
        if answer == "error":
            raise subprocess.CalledProcessError(1, "ps")
        if answer == "timeout":
            raise subprocess.TimeoutExpired("ps", 1)
        return Mock(stdout="43 T\n" if answer == "other group" else "42 Z\n")

    monkeypatch.setattr(paused, "MAC", True)
    clock = Mock(monotonic=Mock(side_effect=range(12)))
    monkeypatch.setattr(paused, "time", clock)
    monkeypatch.setattr(paused, "PAUSE_S", 6)
    monkeypatch.setattr(paused, "signal", Mock(SIGSTOP=1, SIGCONT=2))
    monkeypatch.setattr(paused, "os", Mock(killpg=lambda pid, sig: sent.append((pid, sig))))
    monkeypatch.setattr(subprocess, "run", ps)
    with pytest.raises(PermissionError):
        paused._pause(42)
    assert sent[0] == (42, 1) and sent[-1] == (42, 2)
    assert len(limits) > 1 and 0 < limits[-1] < limits[0] <= paused.PAUSE_S


@posix
@pytest.mark.parametrize("lost", ["edit", "program", "always"])
def test_a_pause_that_got_lost_is_sent_again(group, monkeypatch, tmp_path, lost):
    """Measured on macOS: of 100 programs paused 1 to 10 ms after their start, 2 or 3 ran on."""
    beat = "import sys, time; open(sys.argv[1], 'w').close(); time.sleep(60)"
    kid = tmp_path / "kid"
    child = group(
        f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {beat!r}, {str(kid)!r}]); time.sleep(60)"
    )
    until(kid.exists)
    real, sent = os.killpg, []

    def killpg(pid, sig):
        sent.append(sig)
        if sig != signal.SIGSTOP or lost == "always":
            return
        if lost == "program" and len(sent) == 1:
            os.kill(pid, sig)  # only the edit itself stops
        elif len(sent) > 1:
            real(pid, sig)

    monkeypatch.setattr(os, "killpg", killpg)
    monkeypatch.setattr(paused, "MAC", True)
    if lost == "always":
        monkeypatch.setattr(paused, "PAUSE_S", 0.2)
        with pytest.raises(PermissionError):
            paused._pause(child.pid)
        assert sent[-1] == signal.SIGCONT  # what may stand still goes on: the pause was refused
    else:
        paused._pause(child.pid)
        assert paused._states(child.pid, time.monotonic() + 3) == {"T"} and len(sent) >= 2


@posix
def test_an_edit_that_is_paused_as_it_starts_stands_still(tmp_path):
    """With the real signals, at every moment of the start."""
    for n in range(20):
        watch = paused.Watch([sys.executable, "-c", "import time; time.sleep(60)"], stdout=subprocess.DEVNULL)
        try:
            time.sleep(n * 0.001)
            watch.control("pause")
            until(lambda w=watch: stopped(w.pid), secs=1)
        finally:
            watch.control("cancel 5")
            watch.wait(20)
            watch.close()


@posix
@pytest.mark.parametrize("mac", [False, True])
def test_second_pause_sends_no_signal(group, monkeypatch, tmp_path, mac):
    import socket
    import threading

    up = tmp_path / "up"
    child = group(f"import pathlib, time; pathlib.Path({str(up)!r}).touch(); time.sleep(30)")
    until(up.exists)  # macOS can lose a stop for a program that has just started, and the answers of ps are made up here
    monkeypatch.setattr(paused, "MAC", mac)
    monkeypatch.setattr(paused, "PAUSE_S", 0)
    monkeypatch.setattr(paused, "_states", Mock(side_effect=[{"T"}, None]))
    sent = Mock(wraps=os.killpg)
    monkeypatch.setattr(os, "killpg", sent)
    server, helper = socket.socketpair()
    with server, os.fdopen(helper.detach(), "r+b", buffering=0) as pipe:
        worker = threading.Thread(target=paused._serve, args=(child, pipe))
        worker.start()
        server.settimeout(5)
        assert server.recv(99) == f"{child.pid}\n".encode()
        try:
            for _ in range(2):
                os.write(server.fileno(), b"pause\n")
                assert server.recv(99) == b"ok\n"
                until(lambda: stopped(child.pid))
            sent.assert_called_once_with(child.pid, signal.SIGSTOP)
        finally:
            monkeypatch.undo()  # the end is a real one, with the answers of this system
            os.write(server.fileno(), b"cancel 0\n")
            worker.join(5)
        assert not worker.is_alive() and child.returncode is not None


@posix
@pytest.mark.parametrize(
    "wrapper, how",
    [
        (False, "cancel"),
        (True, "cancel"),
        (False, "unbound"),
        (True, "worker"),
        (False, "supervisor"),
        (True, "supervisor"),
        (True, "threaded"),
        (True, "edit"),
    ],
)
def test_pause_reaches_a_command_in_its_own_session(tmp_path, wrapper, how):
    beats = tmp_path / "beats"
    command = """
import os, sys, time
with open(sys.argv[1], 'w') as f:
    while True:
        print(os.getpgrp(), os.getpid(), file=f, flush=True)
        time.sleep(0.1)
"""
    if wrapper:  # its child still has the output pipe
        command = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {command!r}, sys.argv[1]])"
    edit = """
import sys, threading
from rushes import procs
children = procs.Children()
def stage():
    if sys.argv[3] not in ("unbound", "worker"):
        procs.Group(children).bind()
    procs.run_group([sys.executable, '-c', sys.argv[1], sys.argv[2]], timeout=60)
if sys.argv[3] in ("threaded", "worker"):
    children.bind()  # an extra worker does not inherit the calling thread's registry
    worker = threading.Thread(target=stage)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.1)
    finally:
        children.cancel()
else:
    stage()
"""
    watch = paused.Watch([sys.executable, "-c", edit, command, str(beats), how])

    def control(command):
        os.write(watch._channel.fileno(), f"{command}\n".encode())
        assert watch._answer(5) == b"ok\n"

    kid = None
    try:
        until(lambda: beats.exists() and beats.stat().st_size)
        group, kid = map(int, beats.read_text().splitlines()[0].split())
        assert os.getsid(kid) == group
        if wrapper:
            until(lambda: not there(group))
        control("pause")
        assert stopped(kid)
        at = beats.stat().st_size
        time.sleep(0.35)
        assert beats.stat().st_size == at
        control("resume")
        until(lambda: beats.stat().st_size > at)
        control("pause")
        assert stopped(kid)
        if how in ("edit", "supervisor", "threaded"):
            os.kill(watch.pid if how == "edit" else watch.proc.pid, signal.SIGKILL)
        else:
            control("cancel 0")
        watch.wait(10)
        until(lambda: not there(kid), secs=4)
    finally:
        watch.close()
        if kid and there(kid):
            os.killpg(group, signal.SIGKILL)
        watch.wait(10)


@posix
def test_partial_pause_is_undone(tmp_path, monkeypatch):
    sent = []
    monkeypatch.setattr(os, "killpg", lambda group, sig: sent.append((group, sig)))
    monkeypatch.setattr(paused, "_states", lambda group, until: {"S"} if group == 33 else {"T"})
    monkeypatch.setattr(paused, "PAUSE_S", 0.1)
    # 44 is a stale entry. Its number now belongs to a child of another edit.
    rows = b"44 55 44 S\n22 11 22 S\n33 11 33 S\n"
    monkeypatch.setattr(subprocess, "run", Mock(return_value=Mock(stdout=rows)))
    with (tmp_path / "groups").open("w+b", buffering=0) as groups:
        groups.write(b"22\n33\n44\n")
        with pytest.raises(PermissionError):
            paused._pause_edit(11, groups.fileno())
    assert {pid for pid, sig in sent if sig == signal.SIGCONT} == {11, 22, 33}
    assert all(pid != 44 for pid, _ in sent)


@posix
def test_a_refused_repeat_stop_undoes_the_first_stop(group, monkeypatch):
    child = group("import time; time.sleep(60)")
    real = os.killpg
    sent = []

    def signal_group(pid, sig):
        if sig == signal.SIGSTOP and sent:
            raise PermissionError
        real(pid, sig)
        sent.append(sig)

    monkeypatch.setattr(os, "killpg", signal_group)
    monkeypatch.setattr(paused, "_states", lambda *args: None)
    with pytest.raises(PermissionError):
        paused._pause(child.pid)
    assert sent == [signal.SIGSTOP, signal.SIGCONT]


@posix
def test_a_refused_kill_does_not_strand_other_groups(monkeypatch):
    sent = []

    def signal_group(pid, sig):
        sent.append((pid, sig))
        if pid == 33 and sig == signal.SIGKILL:
            raise PermissionError

    monkeypatch.setattr(os, "killpg", signal_group)
    with pytest.raises(PermissionError):
        paused._finish_groups([22, 33])
    assert (22, signal.SIGKILL) in sent and (33, signal.SIGCONT) in sent


@posix
def test_cleanup_forgets_groups_that_disappeared_during_resume(monkeypatch):
    sent = []

    def resume(group, sig):
        if group == 22:
            raise ProcessLookupError
        raise PermissionError

    monkeypatch.setattr(os, "killpg", resume)
    stopped = [22, 33]
    with pytest.raises(PermissionError):
        paused._resume(11, stopped)
    monkeypatch.setattr(os, "killpg", lambda group, sig: sent.append(group))
    paused._finish_groups(stopped)
    assert sent == [33]
