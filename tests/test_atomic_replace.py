"""Atomic JSON state files on Windows: the writer retries a replace refused while a reader has the target open, and
readers retry an open refused while a writer replaces the file (the "Fresh install" state.json failure)."""

from __future__ import annotations

import json
import os

import pytest

from rushes import cache


def _flaky_replace(fails: int):
    real = os.replace
    calls = {"n": 0}

    def replace(src, dst):
        calls["n"] += 1
        if calls["n"] <= fails:
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    return replace, calls


def test_windows_retries_until_the_reader_lets_go(tmp_path, monkeypatch):
    replace, calls = _flaky_replace(3)
    monkeypatch.setattr(cache.sys, "platform", "win32")
    monkeypatch.setattr(cache.os, "replace", replace)
    monkeypatch.setattr(cache.time, "sleep", lambda s: None)
    target = tmp_path / "state.json"
    target.write_text("old")
    with cache.atomic_write(target) as tmp:
        tmp.write_text("new")
    assert target.read_text() == "new" and calls["n"] == 4
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_windows_gives_up_and_cleans_up(tmp_path, monkeypatch):
    replace, calls = _flaky_replace(100)
    monkeypatch.setattr(cache.sys, "platform", "win32")
    monkeypatch.setattr(cache.os, "replace", replace)
    monkeypatch.setattr(cache.time, "sleep", lambda s: None)
    target = tmp_path / "state.json"
    target.write_text("old")
    with pytest.raises(PermissionError), cache.atomic_write(target) as tmp:
        tmp.write_text("new")
    assert target.read_text() == "old" and calls["n"] == 12
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_other_platforms_do_not_retry(tmp_path, monkeypatch):
    replace, calls = _flaky_replace(1)
    monkeypatch.setattr(cache.sys, "platform", "linux")
    monkeypatch.setattr(cache.os, "replace", replace)
    target = tmp_path / "state.json"
    with pytest.raises(PermissionError), cache.atomic_write(target) as tmp:
        tmp.write_text("new")
    assert calls["n"] == 1


def _flaky_read(monkeypatch, target, fails: int):
    """Path.read_text that raises the Windows mid-replace sharing violation for ``target`` ``fails`` times."""
    real = cache.Path.read_text
    calls = {"n": 0}

    def read_text(self, *a, **k):
        if self == target:
            calls["n"] += 1
            if calls["n"] <= fails:
                raise PermissionError(13, "Permission denied", str(self))
        return real(self, *a, **k)

    monkeypatch.setattr(cache.Path, "read_text", read_text)
    return calls


def test_windows_reader_retries_while_the_writer_replaces(tmp_path, monkeypatch):
    from rushes.util import jload

    monkeypatch.setattr(cache.sys, "platform", "win32")
    monkeypatch.setattr(cache.time, "sleep", lambda s: None)
    target = tmp_path / "state.json"
    target.write_text('{"stages": {}}')
    calls = _flaky_read(monkeypatch, target, 3)
    assert jload(target) == {"stages": {}} and calls["n"] == 4


def test_windows_reader_gives_up_after_the_bound_with_a_clear_error(tmp_path, monkeypatch):
    from rushes.util import jload

    sleeps: list[float] = []
    monkeypatch.setattr(cache.sys, "platform", "win32")
    monkeypatch.setattr(cache.time, "sleep", sleeps.append)
    target = tmp_path / "state.json"
    target.write_text("{}")
    calls = _flaky_read(monkeypatch, target, 100)
    with pytest.raises(PermissionError, match=r"cannot read .*state\.json: still locked .* after 12 tries") as err:
        jload(target)
    assert calls["n"] == cache.SHARING_ATTEMPTS == 12 and err.value.filename == str(target)
    assert len(sleeps) == 11 and sum(sleeps) < 3  # bounded: about 2 s in all, never a hang


def test_other_platforms_do_not_retry_a_read(tmp_path, monkeypatch):
    from rushes.util import jload

    monkeypatch.setattr(cache.sys, "platform", "linux")
    target = tmp_path / "state.json"
    target.write_text("{}")
    calls = _flaky_read(monkeypatch, target, 1)
    with pytest.raises(PermissionError, match="Permission denied"):
        jload(target)
    assert calls["n"] == 1


def test_load_state_reads_under_the_state_lock(tmp_path, monkeypatch):
    """Stage threads read state.json while siblings replace it (pipeline._run_stage): the read takes STATE_LOCK, so in
    one process a read never overlaps a replace."""
    import threading

    from rushes import pipeline, util

    seen = []
    real = util.jload

    def jload(p):
        probe = []  # another thread cannot take the lock while this read runs
        t = threading.Thread(target=lambda: probe.append(pipeline.STATE_LOCK.acquire(blocking=False)))
        t.start()
        t.join()
        seen.append(not probe[0])
        return real(p)

    monkeypatch.setattr(pipeline, "jload", jload)

    class _Prof:
        name, values = "talking-head", {}

    ctx = type("C", (), {"outdir": tmp_path, "take": tmp_path, "profile": _Prof()})()
    (tmp_path / "state.json").write_text(json.dumps({"schema": pipeline.STATE_SCHEMA, "stages": {}}))
    assert pipeline.load_state(ctx)["stages"] == {} and seen == [True]
