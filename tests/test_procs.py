"""`procs.run_group` ends a wrapper and the program it started together, on every OS."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import procs

from .programs import expires_once_written


def test_a_timeout_kills_a_shim_and_its_child_and_returns(tmp_path, monkeypatch):
    """On Windows an npm program is a .cmd shim: cmd.exe starts node.exe, which holds the output pipe. A timeout must
    end both, and must not wait for the child to let go of the pipe."""
    started, survived = tmp_path / "started", tmp_path / "survived"
    child = tmp_path / "child.py"
    child.write_text(
        "import pathlib, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text('x')\n"
        "time.sleep(20)\n"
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
    expires_once_written(monkeypatch, 3.0, started)
    # the drain ends when the pipe closes and never gives up first: a child left alive holds it until it has written
    monkeypatch.setattr(procs, "_DRAIN_S", 60.0)
    with pytest.raises(subprocess.TimeoutExpired):
        procs.run_group([str(shim)], timeout=3.0)
    assert started.exists(), "the child never started: the test proves nothing"
    assert not survived.exists(), "the shim's child outlived the timeout"


def test_a_program_that_is_started_paused_is_let_go():
    """On Windows ``start_flags`` starts a program suspended: without ``put_in_job`` it never runs (the quick look at a style)."""
    from rushes import procs

    for f in Path(procs.__file__).parent.rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert text.count("start_flags()") == text.count("put_in_job("), f.name
