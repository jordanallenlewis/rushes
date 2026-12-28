"""A paused run whose studio is gone: it ends, its project is free, and nothing else is touched (rushes.paused)."""

import contextlib
import os
import signal
import subprocess
import sys
import time
from unittest.mock import Mock, call

import pytest

from rushes import paused
from rushes.agent import procs
from rushes.cache import RunLock
from rushes.contract import RushesError

posix = pytest.mark.skipif(os.name != "posix", reason="Windows cannot pause a run")

# A run: holds its folder, has a program of its own in its group, and ends by itself after two minutes.
RUN = r"""
import subprocess, sys, time
from pathlib import Path
from rushes.cache import RunLock
here = Path(sys.argv[1])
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
from rushes import paused
from rushes.serve.runs import Runs
runs, mine = Runs(Path.cwd()), {}
runs.prefix = [sys.executable, sys.argv[1]]
for line in sys.stdin:
    what, _, where = line.strip().partition(" ")
    if what == "start":
        mine[where] = runs.start("take", "talking-head", Path(where), [where], events=False)
        print(mine[where].proc.pid, flush=True)
        continue
    if what == "die":
        runs._signal = (lambda real: lambda run, sig, **k: (real(run, sig, **k), os.kill(os.getpid(), signal.SIGKILL)))(runs._signal)
        runs.pause(mine[where])
    if what == "die-before":
        runs._signal = lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL)
        runs.pause(mine[where])
    if what == "close":
        runs.shutdown()
        for r in mine.values():
            r.done.wait(20)
    else:
        getattr(runs, what)(mine[where])
    print("ok", flush=True)
"""


def there(pid):
    row = paused.look(pid)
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
        self.base, self.runs = tmp_path / name, {}
        cmd = [sys.executable, str(tmp_path / "studio.py"), str(tmp_path / "run.py")]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def tell(self, what, answer=True):
        self.proc.stdin.write(what + "\n")
        self.proc.stdin.flush()
        return self.proc.stdout.readline().strip() if answer else None

    def start(self, name="a"):
        """A run that is at work: its folder, its id, and the id of the program it started."""
        folder = self.base / name
        pid = int(self.tell(f"start {folder}"))
        until(lambda: (folder / "kid").exists())
        self.runs[pid] = folder
        return folder, pid, int((folder / "kid").read_text())

    def pause(self, folder, pid):
        assert self.tell(f"pause {folder}") == "ok"
        until(lambda: paused.stopped(pid))

    def crash(self):
        self.proc.kill()
        self.proc.wait()

    def helpers(self):
        """The helpers for the runs of this studio, by the run they watch."""
        out = subprocess.run(["ps", "-A", "-ww", "-o", "pid=", "-o", "args="], capture_output=True, text=True, check=True).stdout
        found = {}
        for line in out.splitlines():
            helper, _, rest = line.strip().partition(" ")
            _, there_is, after = rest.partition("paused.py ")
            if there_is and after.split()[0].isdigit() and int(after.split()[0]) in self.runs:
                found[int(after.split()[0])] = int(helper)
        return found


@pytest.fixture
def studio(tmp_path):
    made = []

    def new(name="studio"):
        made.append(Studio(tmp_path, name))
        return made[-1]

    yield new
    for s in made:  # also when the test failed: nothing it started stays
        for pid in [*s.helpers().values(), s.proc.pid]:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        for pid in s.runs:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(pid, signal.SIGKILL)
        s.proc.wait()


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
def test_no_helper_is_left(studio):
    s = studio()
    folder, pid, kid = s.start()
    assert not s.helpers()
    s.pause(folder, pid)
    s.pause(folder, pid)  # twice is still one helper
    helper = s.helpers()[pid]
    assert os.getsid(helper) == helper
    os.kill(helper, signal.SIGKILL)
    until(lambda: not there(helper))
    s.pause(folder, pid)
    assert len(s.helpers()) == 1 and s.helpers()[pid] != helper
    assert s.tell(f"resume {folder}") == "ok"
    assert not s.helpers() and there(pid) and not paused.stopped(pid)
    s.pause(folder, pid)
    assert s.tell(f"cancel {folder}") == "ok" and not s.helpers()
    until(lambda: not there(pid) and not there(kid))
    folder, pid, _kid = s.start("b")
    s.pause(folder, pid)
    os.killpg(pid, signal.SIGKILL)  # the paused run is ended from outside
    until(lambda: not there(pid) and not s.helpers())
    assert free(folder)


@posix
def test_a_run_that_went_on_is_left_to_finish(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    assert s.tell(f"resume {folder}") == "ok"
    s.crash()
    time.sleep(paused.SOON_S + 1)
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
    assert len(one.helpers()) == 2
    one.crash()
    until(lambda: not any(there(p) for _f, pid, kid in gone for p in (pid, kid)) and not one.helpers())
    assert all(free(folder) for folder, _pid, _kid in gone)
    assert there(at_work[1]) and not paused.stopped(at_work[1])
    assert paused.stopped(other[1]) and list(two.helpers()) == [other[1]]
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
    until(lambda: not s.helpers())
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
    time.sleep(paused.GRACE_S + paused.SOON_S + 1)
    for p in (helper, s.proc.pid):
        os.kill(p, signal.SIGCONT)
    time.sleep(1)
    assert paused.stopped(pid) and s.helpers() == {pid: helper}
    assert s.tell(f"resume {folder}") == "ok" and there(pid) and not s.helpers()


@posix
def test_another_process_with_the_same_id_is_not_touched(studio):
    s = studio()
    folder, pid, kid = s.start()
    s.pause(folder, pid)
    paused.end(pid, "started at another time")
    assert paused.stopped(pid) and there(kid)


@posix
def test_the_refusal_says_that_a_paused_edit_holds_the_project(studio):
    """What no helper covers: it was killed as well."""
    s = studio()
    folder, pid, _kid = s.start()
    with pytest.raises(RushesError, match="another rushes run"), RunLock(folder):
        pass
    s.pause(folder, pid)
    os.kill(s.helpers()[pid], signal.SIGKILL)
    s.crash()
    with pytest.raises(RushesError, match="a paused edit") as e, RunLock(folder):
        pass
    assert e.value.kind == "locked" and f"kill -9 -- -{pid}" in e.value.fix
    os.killpg(pid, signal.SIGKILL)  # as the fix says
    until(lambda: free(folder))


def test_windows_cannot_pause_so_nothing_changes(tmp_path, monkeypatch):
    from rushes.serve.runs import Run, Runs

    monkeypatch.delattr(signal, "SIGSTOP", raising=False)
    monkeypatch.setattr(paused, "os", Mock())
    paused.os.name = "nt"
    monkeypatch.setattr(paused, "look", lambda pid: pytest.fail("Windows has no stopped state"))
    assert not procs.hold(Mock(), True)
    run = Run("r", "take", "talking-head", tmp_path, [])
    with pytest.raises(NotImplementedError):
        Runs(tmp_path).pause(run)
    assert run.watch is None and run.state == "running" and paused.stopped(os.getpid()) is False


@posix
@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("group, state, expected", [(10, "T", True), (20, "T", False), (10, "S", False)])
def test_pause_during_vfork(monkeypatch, platform, group, state, expected):
    """The leader waits in D for a child. Only a stopped member of its own group confirms a pause."""
    monkeypatch.setattr(paused, "sys", Mock(platform=platform))
    monkeypatch.setattr(paused, "os", Mock())
    paused.os.name = "posix"
    paused.os.read.return_value = b""
    paused.os.listdir.return_value = ["10", "11"]
    rows = {10: (10, "D", "start"), 11: (group, state, "child")}
    monkeypatch.setattr(paused, "_proc", rows.get)
    ps = f" 10 10 D+ start\n 11 {group} {state}+ child\n"

    def run(cmd, **kwargs):
        return Mock(stdout=ps.splitlines()[1] if cmd[1:3] == ["-p", "11"] else ps)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(paused, "SOON_S", 0)
    monkeypatch.setattr(paused, "GRACE_S", 0)

    detected = paused.stopped(10)
    paused.main(["10", "start"])
    assert (detected, paused.os.kill.called) == (expected, expected)
    if expected:
        assert paused.os.kill.call_args_list == [
            call(10, signal.SIGTERM),
            call(10, signal.SIGCONT),
            call(11, signal.SIGCONT),
            call(10, signal.SIGKILL),
            call(11, signal.SIGKILL),
        ]


@posix
def test_helper_waits_for_stop_and_checks_start_time(monkeypatch):
    monkeypatch.setattr(paused, "os", Mock())
    paused.os.read.return_value = b""
    monkeypatch.setattr(paused, "end", Mock())
    monkeypatch.setattr(paused, "look", Mock(side_effect=[(10, "S", "old"), (10, "T", "old")]))
    paused.main(["10", "old"])
    paused.end.assert_called_once_with(10, "old")
    monkeypatch.setattr(paused, "look", lambda pid: (10, "T", "new"))
    paused.main(["10", "old"])
    paused.end.assert_called_once()
    paused._send(10, "old", signal.SIGTERM)
    paused.os.kill.assert_not_called()


@posix
def test_slow_helper_is_killed_before_pause(tmp_path, monkeypatch):
    script = tmp_path / "slow.py"
    script.write_text("import time; time.sleep(1); print('r', flush=True)")
    monkeypatch.setattr(paused, "__file__", str(script))
    monkeypatch.setattr(paused, "START_S", 0.1, raising=False)
    watch = paused.Watch.__new__(paused.Watch)
    with pytest.raises(OSError, match="did not start"):
        watch.__init__(os.getpid())
    assert watch.proc.returncode == -signal.SIGKILL


@posix
def test_script_lock_advises_ending_only_the_edit(tmp_path, monkeypatch):
    lock = RunLock(tmp_path)
    monkeypatch.setattr(lock, "_holder", lambda: "42")
    monkeypatch.setattr(paused, "look", lambda pid: (20, "T", "start"))
    monkeypatch.setattr(os, "getpgid", lambda pid: 20)
    fix = lock._refused().fix
    assert "kill -9 -- 42" in fix and "rushes_job" in fix


@posix
def test_pause_before_child_adopts_lock(tmp_path):
    from rushes.serve.runs import Runs

    runs = Runs(tmp_path)
    runs.prefix = [sys.executable, "-c", "import time; time.sleep(30)"]
    run = runs.start("take", "p", tmp_path, [], events=False)
    try:
        runs.pause(run)
        until(lambda: paused.stopped(run.proc.pid))
        with pytest.raises(RushesError, match="a paused edit"), RunLock(tmp_path):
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
