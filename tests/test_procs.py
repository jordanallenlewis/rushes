"""`procs.run_group` ends a wrapper and the program it started together, on every OS."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import Mock

import pytest

from rushes import procs


def test_a_timeout_kills_a_shim_and_its_child_and_returns(tmp_path):
    """On Windows an npm program is a .cmd shim: cmd.exe starts node.exe, which holds the output pipe. A timeout must
    end both, and must not wait for the child to let go of the pipe."""
    started, survived = tmp_path / "started", tmp_path / "survived"
    child = tmp_path / "child.py"
    child.write_text(
        "import pathlib, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text('x')\n"
        "time.sleep(5)\n"
        "pathlib.Path(sys.argv[2]).write_text('x')\n"
    )
    args = f'"{sys.executable}" "{child}" "{started}" "{survived}"'
    if os.name == "nt":
        shim = tmp_path / "agent.cmd"
        shim.write_text(f"@echo off\r\n{args}\r\n")
    else:
        shim = tmp_path / "agent"
        shim.write_text(f"#!/bin/sh\n{args}\n")
        shim.chmod(0o755)
    timeout = 3.0
    t = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run_group([str(shim)], timeout=timeout)
    elapsed = time.monotonic() - t
    assert started.exists(), "the child never started: the test proves nothing"
    assert elapsed < timeout + procs._DRAIN_S - 2  # the pipe closed because the child died, not because the drain gave up
    time.sleep(4)
    assert not survived.exists(), "the shim's child outlived the timeout"


def test_a_program_that_is_started_paused_is_let_go():
    """On Windows ``start_flags`` starts a program suspended: without ``put_in_job`` it never runs (the quick look at a style)."""
    from rushes import procs

    for f in Path(procs.__file__).parent.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert text.count("start_flags()") == text.count("put_in_job("), f.name


# ------------------------------------------------------------------------------------------------ signals to a group
posix_only = pytest.mark.skipif(os.name != "posix", reason="Windows has job objects, no process groups")


def _refuse(*_a):
    raise PermissionError(1, "Operation not permitted")


@pytest.mark.skipif(not hasattr(os, "waitid"), reason="needs waitid")
def test_not_our_child_does_not_mean_it_exited(monkeypatch):
    monkeypatch.setattr(os, "waitid", Mock(side_effect=ChildProcessError))
    assert not procs.ended(Mock(pid=123, returncode=None), 0)


@posix_only
@pytest.mark.parametrize("waitid", [True, False], ids=["waitid", "no waitid"])  # a Mac has it from Python 3.13 on
def test_not_permitted_means_gone_only_when_the_leader_has_ended(monkeypatch, waitid):
    """macOS answers "not permitted" for a group of ended processes. From a living one it is a refusal, and is told."""
    if not waitid:
        monkeypatch.delattr(os, "waitid", raising=False)
    elif not hasattr(os, "waitid"):
        pytest.skip("macOS has os.waitid from Python 3.13 on")
    monkeypatch.setattr(os, "killpg", _refuse)
    over = subprocess.Popen([sys.executable, "-c", ""], start_new_session=True)
    lives = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        assert procs.ended(over, 30)
        assert over.returncode is None or not waitid, "its number stays its own until its owner collects it"
        procs.signal_group(over, signal.SIGKILL)
        with pytest.raises(PermissionError):
            procs.signal_group(lives, signal.SIGKILL)
        assert lives.poll() is None and over.wait(30) == 0
        procs.signal_group(over, signal.SIGKILL)
    finally:
        lives.kill()
        lives.wait()


@posix_only
@pytest.mark.parametrize("name", ["SIGTERM", "SIGKILL"])
def test_ending_a_run_that_has_just_ended_is_no_refusal(monkeypatch, name):
    monkeypatch.setattr(os, "killpg", _refuse)
    procs.signal_group(Mock(pid=123, returncode=0), getattr(signal, name))


@posix_only
@pytest.mark.parametrize("name", ["SIGSTOP", "SIGCONT"])
def test_a_refused_pause_is_told_even_when_the_run_has_ended(monkeypatch, name):
    monkeypatch.setattr(os, "killpg", _refuse)
    with pytest.raises(PermissionError):
        procs.signal_group(Mock(pid=123, returncode=0), getattr(signal, name))


@posix_only
def test_a_group_ends_and_one_that_is_gone_is_no_error(monkeypatch):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    procs.signal_group(p, signal.SIGKILL)
    assert procs.ended(p, 30)
    if p.returncode is None:  # waitid left the leader unreaped
        procs.signal_group(p, signal.SIGKILL)
    assert p.wait(30) == -signal.SIGKILL
    monkeypatch.setattr(os, "killpg", Mock(side_effect=ProcessLookupError))
    procs.signal_group(p, signal.SIGKILL)
