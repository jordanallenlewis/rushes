"""An engine folder of the desktop app says that something runs from it (`rushes.engine_use`)."""

import subprocess
import sys
import time

import pytest

from rushes import engine_use

HOLD = "import sys, time, pathlib; from rushes import engine_use; print(engine_use.hold(pathlib.Path(sys.argv[1])), flush=True); time.sleep(60)"


def holder(folder):
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(folder)], stdout=subprocess.PIPE, text=True)
    return p, p.stdout.readline().strip()


@pytest.mark.skipif(sys.platform == "win32", reason="the app's side of the lock is flock here")
def test_two_processes_hold_it_until_the_last_one_ends(tmp_path):
    import fcntl

    def free():
        with open(tmp_path / engine_use.IN_USE, "r+b") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # as the app asks (File::try_lock)
            except OSError:
                return False
            return True

    (tmp_path / engine_use.MARKER).write_text("aa")
    one, said = holder(tmp_path)
    two, said_too = holder(tmp_path)
    try:
        assert said == said_too == "True"
        assert not free()
        one.kill()
        one.wait()
        assert not free()
    finally:
        for p in (one, two):
            p.kill()
            p.wait()
            p.stdout.close()
    for _ in range(50):
        if free():
            break
        time.sleep(0.05)
    assert free()


def test_an_ordinary_installation_writes_nothing(tmp_path):
    assert engine_use.hold(tmp_path) is False
    assert list(tmp_path.iterdir()) == []


def test_every_command_holds_it(monkeypatch):
    from rushes import cli

    held = []
    monkeypatch.setattr(engine_use, "hold", lambda: held.append(1))
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert held == [1]
