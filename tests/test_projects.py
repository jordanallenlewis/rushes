"""Projects (#256, #257): display names from the video's title, manual rename, delete to the trash, restore, purge."""

import json
import os
import time
from pathlib import Path

import pytest

from rushes import projects
from rushes.cache import RunLock
from rushes.cli import call
from rushes.contract import RushesError


def make_take(tmp_path: Path, profiles=("talking-head",), title: str | None = None) -> Path:
    take = tmp_path / "my-take"
    take.mkdir()
    (take / "take.mp4").write_bytes(b"source footage" * 100)
    (take / "edits.json").write_text("{}")
    for prof in profiles:
        od = take / "_rushes" / prof
        (od / "work").mkdir(parents=True)
        (od / "out").mkdir()
        (od / "work" / "big.bin").write_bytes(b"\0" * 5000)
        (od / "out" / "master.mp4").write_bytes(b"\0" * 1000)
        if title:
            (od / "out" / "meta.json").write_text(json.dumps({"snippet": {"title": title}}))
    return take


def set_title(od: Path, title: str) -> None:
    (od / "out" / "meta.json").write_text(json.dumps({"schema": "rushes.meta/1", "snippet": {"title": title}}))


# ------------------------------------------------------------------------------------------------ #256 names


def test_name_follows_the_video_title_and_manual_rename_sticks(tmp_path):
    take = make_take(tmp_path)
    od = take / "_rushes" / "talking-head"
    assert projects.display_name(take.name, od) == {"name": "my-take", "source": "take", "title": None, "untitled": True}
    set_title(od, "How I run AI agents at home")  # the package stage picked the title
    n = projects.display_name(take.name, od)
    assert n["name"] == "How I run AI agents at home" and n["source"] == "title" and not n["untitled"]
    set_title(od, "Running agents on one small box")  # another title variant ends up in the video
    assert projects.display_name(take.name, od)["name"] == "Running agents on one small box"
    d = projects.rename(take, "talking-head", "  Demo\tfor   the team ")
    assert d["name"] == "Demo for the team" and d["source"] == "manual"
    set_title(od, "A later automatic title")  # a re-run of package: the manual name still wins
    n = projects.display_name(take.name, od)
    assert n["name"] == "Demo for the team" and n["title"] == "A later automatic title"
    projects.rename(take, "talking-head", None)  # cleared: back to the video's title
    assert projects.display_name(take.name, od)["name"] == "A later automatic title"


def test_rename_refuses_bad_names_and_unknown_projects(tmp_path):
    take = make_take(tmp_path)
    for bad in ("", "   ", "x" * (projects.NAME_MAX + 1), 7):
        with pytest.raises(RushesError):
            projects.rename(take, "talking-head", bad)
    for prof in ("nope", "../x", ".trash"):
        with pytest.raises(RushesError) as e:
            projects.rename(take, prof, "A name")
        assert e.value.kind == "usage"


def test_unreadable_meta_falls_back_to_the_take(tmp_path):
    take = make_take(tmp_path)
    od = take / "_rushes" / "talking-head"
    (od / "out" / "meta.json").write_text("{not json")
    assert projects.display_name(take.name, od)["source"] == "take"
    (od / "out" / "meta.json").write_text(json.dumps({"snippet": {"title": "  "}}))
    assert projects.display_name(take.name, od)["untitled"] is True


# ------------------------------------------------------------------------------------------------ #257 delete


def test_delete_moves_to_trash_frees_disk_and_never_touches_the_source(tmp_path):
    take = make_take(tmp_path, profiles=("talking-head", "screencast"), title="Video title")
    src = (take / "take.mp4").read_bytes()
    od = take / "_rushes" / "talking-head"
    os.symlink(take / "take.mp4", od / "work" / "link-to-source.mp4")  # removed as a link, never followed
    os.link(take / "take.mp4", od / "work" / "hardlink-to-source.mp4")  # shared with the footage: frees nothing
    dry = projects.delete(take, ["talking-head"], dry_run=True)
    assert 6000 < dry["bytes"] < 6200 and od.is_dir()  # the run's files and small JSON; the hard-linked footage not counted
    d = projects.delete(take, ["talking-head"], now=1000.0)
    row = d["projects"][0]
    assert row["name"] == "Video title" and row["bytes"] == dry["bytes"] and row["expires"] == 1000.0 + 7 * 86400
    assert not od.exists() and (take / "_rushes" / "screencast").is_dir()
    assert (take / "take.mp4").read_bytes() == src and (take / "edits.json").is_file()
    assert [e["trash_id"] for e in projects.trash_list(take)] == [row["trash_id"]]
    assert [r["profile"] for r in projects.list_projects(take)] == ["screencast"]  # the trash is not a project
    projects.purge(take, now=1000.0 + 8 * 86400)  # past the undo window
    assert projects.trash_list(take) == [] and (take / "take.mp4").read_bytes() == src


def test_restore_within_the_window_and_refused_when_the_folder_is_back(tmp_path):
    take = make_take(tmp_path, title="Keep me")
    projects.rename(take, "talking-head", "Manual name")
    tid = projects.delete(take, ["talking-head"])["projects"][0]["trash_id"]
    projects.purge(take)  # inside the window: kept
    r = projects.restore(take, tid)
    assert r["name"] == "Manual name" and (take / "_rushes" / "talking-head" / "out" / "master.mp4").is_file()
    assert not (take / "_rushes" / "talking-head" / projects.TRASH_FILE).exists()
    tid = projects.delete(take, ["talking-head"])["projects"][0]["trash_id"]
    (take / "_rushes" / "talking-head").mkdir()  # a new run made the folder again
    with pytest.raises(RushesError) as e:
        projects.restore(take, tid)
    assert e.value.kind == "locked"
    with pytest.raises(RushesError):
        projects.restore(take, "../../etc~20260101T000000")


def test_a_running_project_cannot_be_deleted(tmp_path):
    take = make_take(tmp_path, profiles=("talking-head", "screencast"))
    with RunLock(take / "_rushes" / "talking-head"):
        with pytest.raises(RushesError) as e:
            projects.delete(take, ["screencast", "talking-head"])
        assert e.value.kind == "locked"
    assert (take / "_rushes" / "screencast").is_dir()  # all or nothing: the idle one was not moved either


def test_permanent_delete_and_two_deletes_in_one_second(tmp_path):
    take = make_take(tmp_path)
    a = projects.delete(take, ["talking-head"], now=5.0)["projects"][0]["trash_id"]
    (take / "_rushes" / "talking-head" / "out").mkdir(parents=True)
    b = projects.delete(take, ["talking-head"], now=5.0)["projects"][0]["trash_id"]
    assert a != b and len(projects.trash_list(take)) == 2
    (take / "_rushes" / "talking-head").mkdir()
    d = projects.delete(take, ["talking-head"], permanent=True)
    assert d["projects"][0]["trash_id"] is None and not (take / "_rushes" / "talking-head").exists()
    assert projects.purge(take, days=0)["bytes"] > 0 and not (take / "_rushes" / ".trash").exists()


@pytest.mark.skipif(os.name != "posix", reason="the run lock is held through the move on POSIX")
def test_a_run_that_starts_after_the_check_is_never_deleted_permanently(tmp_path, monkeypatch):
    """Review F1: a run that takes the lock right after the delete looked must keep its folder, the delete refused."""
    take = make_take(tmp_path)
    od = take / "_rushes" / "talking-head"
    started = []

    def run_starts_after_the_check(folder):  # the old probe: free when looked at, then a run takes the lock
        lock = RunLock(folder)
        lock.__enter__()
        started.append(lock)
        return False

    monkeypatch.setattr(projects, "_live", run_starts_after_the_check, raising=False)
    real = projects.RunLock

    class LateRun(real):  # the same race, if the delete takes the lock itself: the run got there first
        def __enter__(self):
            if not started:
                run_starts_after_the_check(self.path.parent)
            return super().__enter__()

    monkeypatch.setattr(projects, "RunLock", LateRun)
    try:
        with pytest.raises(RushesError) as e:
            projects.delete(take, ["talking-head"], permanent=True)
        assert e.value.kind == "locked"
        assert (od / "out" / "master.mp4").is_file()  # the running project's files are all there
    finally:
        for lock in started:
            lock.__exit__(None, None, None)


def test_a_failed_move_puts_back_the_projects_already_moved(tmp_path, monkeypatch):
    """Review F2: a delete of several projects is all or nothing even when a later move fails."""
    take = make_take(tmp_path, profiles=("a", "b"))
    real, calls = os.rename, []

    def flaky(src, dst):
        calls.append((src, dst))
        if len(calls) == 2:
            raise OSError("simulated second rename failure")
        return real(src, dst)

    monkeypatch.setattr(projects.os, "rename", flaky)
    for permanent in (False, True):
        calls.clear()
        with pytest.raises(OSError):
            projects.delete(take, ["a", "b"], permanent=permanent, now=0.0)
        assert (take / "_rushes" / "a" / "out" / "master.mp4").is_file() and (take / "_rushes" / "b").is_dir()
        assert projects.trash_list(take) == []
        trash = take / "_rushes" / projects.TRASH_DIR
        assert not trash.exists() or not any(trash.iterdir())


def test_an_interrupted_permanent_delete_is_cleaned_by_purge(tmp_path):
    take = make_take(tmp_path)
    left = take / "_rushes" / projects.TRASH_DIR / ".deleting-talking-head~20260101T000000"
    (left / "work").mkdir(parents=True)
    assert projects.trash_list(take) == []  # never listed or restorable
    projects.purge(take)
    assert not (take / "_rushes" / projects.TRASH_DIR).exists()


def test_a_linked_run_folder_is_refused(tmp_path):
    take = make_take(tmp_path, profiles=())
    other = tmp_path / "elsewhere"
    other.mkdir()
    (take / "_rushes").mkdir()
    os.symlink(other, take / "_rushes" / "talking-head")
    with pytest.raises(RushesError):
        projects.delete(take, ["talking-head"], permanent=True)
    assert other.is_dir()


# ------------------------------------------------------------------------------------------------ CLI


def test_cli_project_commands(tmp_path):
    take = make_take(tmp_path, profiles=("talking-head", "screencast"), title="A title")
    env, rc = call(["project", "list", str(take)])
    assert rc == 0 and {r["name"] for r in env["data"]["projects"]} == {"A title"}
    env, rc = call(["project", "rename", str(take), "-p", "screencast", "--name", "Mine"])
    assert rc == 0 and env["command"] == "project rename" and env["data"]["source"] == "manual"
    env, rc = call(["project", "rename", str(take), "-p", "screencast"])
    assert rc == 2 and env["error"]["kind"] == "usage"
    env, rc = call(["project", "delete", str(take), "--all", "--dry-run"])
    assert rc == 0 and env["data"]["bytes"] > 12000 and (take / "_rushes" / "screencast").is_dir()
    env, rc = call(["project", "delete", str(take), "-p", "screencast"])
    tid = env["data"]["projects"][0]["trash_id"]
    env, rc = call(["project", "trash", str(tmp_path)])  # a folder of takes
    assert [e["trash_id"] for e in env["data"]["trash"]] == [tid]
    env, rc = call(["project", "restore", str(take), "--id", tid])
    assert rc == 0 and env["data"]["name"] == "Mine"
    with RunLock(take / "_rushes" / "talking-head"):
        env, rc = call(["project", "delete", str(take), "-p", "talking-head"])
    assert rc == 5 and env["error"]["kind"] == "locked"
    call(["project", "delete", str(take), "--all"])
    env, rc = call(["project", "trash", str(take), "--empty", "--days", "0"])
    assert rc == 0 and len(env["data"]["removed"]) == 2 and (take / "take.mp4").is_file()


def test_trash_entry_without_a_record_is_dated_by_its_id_not_its_old_folder_time(tmp_path):
    """Review F2 (round 3): a folder last changed long ago is not past its undo window the moment it is trashed."""
    take = make_take(tmp_path)
    tid = projects.delete(take, ["talking-head"])["projects"][0]["trash_id"]
    entry = take / "_rushes" / ".trash" / tid
    (entry / projects.TRASH_FILE).unlink()
    old = time.time() - 30 * 86400
    os.utime(entry, (old, old))
    (e,) = projects.trash_list(take)
    assert not e["expired"] and e["profile"] == "talking-head"
    assert not projects.purge(take)["removed"] and entry.is_dir()
    (e,) = projects.trash_list(take, now=time.time() + 8 * 86400)  # its id dates it: gone after the window
    assert e["expired"]
    assert projects.purge(take, now=time.time() + 8 * 86400)["removed"]


@pytest.mark.parametrize("fail_on", [1, 2])
def test_a_failed_trash_record_puts_every_project_back(tmp_path, monkeypatch, fail_on):
    """Review F2 (round 3): the trash record is written under the run locks; a failure there (disk full) rolls the
    whole delete back, so no project sits in the trash dated by its folder's old time."""
    from rushes import util

    take = make_take(tmp_path, profiles=("a", "b"))
    for prof in ("a", "b"):
        od = take / "_rushes" / prof
        (od / ".lock").write_text("")  # a lock file left by an earlier run
        os.utime(od, (1_000_000_000, 1_000_000_000))
    real, calls = util.jsave, []

    def disk_full(p, d):
        calls.append(p)
        if len(calls) == fail_on:
            raise OSError("disk full")
        return real(p, d)

    monkeypatch.setattr(util, "jsave", disk_full)
    with pytest.raises(OSError, match="disk full"):
        projects.delete(take, ["a", "b"], now=2_000_000_000)
    for prof in ("a", "b"):
        od = take / "_rushes" / prof
        assert (od / "out" / "master.mp4").is_file() and not (od / projects.TRASH_FILE).exists()
    assert projects.trash_list(take, now=2_000_000_001) == []
    assert projects.purge(take, now=2_000_000_001)["removed"] == []
    with RunLock(take / "_rushes" / "a"), RunLock(take / "_rushes" / "b"):  # every lock was released
        pass


def test_an_interrupt_during_a_delete_also_rolls_back(tmp_path, monkeypatch):
    take = make_take(tmp_path, profiles=("a", "b"))
    real, calls = os.rename, []

    def interrupted(src, dst):
        calls.append(src)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(src, dst)

    monkeypatch.setattr(projects.os, "rename", interrupted)
    with pytest.raises(KeyboardInterrupt):
        projects.delete(take, ["a", "b"])
    monkeypatch.setattr(projects.os, "rename", real)
    assert (take / "_rushes" / "a" / "out" / "master.mp4").is_file() and (take / "_rushes" / "b").is_dir()
    assert projects.trash_list(take) == []


def test_run_locks_taken_in_sorted_order(tmp_path, monkeypatch):
    take = make_take(tmp_path, profiles=("a", "b", "c"))
    order = []
    real = projects.RunLock

    class Recorded(real):
        def __enter__(self):
            order.append(self.path.parent.name)
            return super().__enter__()

    monkeypatch.setattr(projects, "RunLock", Recorded)
    projects.delete(take, ["c", "a", "b"], dry_run=True)
    assert order == ["a", "b", "c"]


@pytest.mark.skipif(os.name != "posix", reason="the lock is handed on with pass_fds (POSIX)")
def test_a_transferred_run_lock_is_adopted_by_the_child_without_a_gap(tmp_path):
    import subprocess
    import sys

    from rushes.cache import INHERITED_LOCK_ENV

    od = tmp_path / "run"
    go = tmp_path / "go"
    child = (
        "import os, sys, time\n"
        "from rushes.cache import RunLock, INHERITED_LOCK_ENV\n"
        "with RunLock(sys.argv[1]):\n"
        "    assert INHERITED_LOCK_ENV not in os.environ\n"
        "    print('adopted', flush=True)\n"
        "    while not os.path.exists(sys.argv[2]): time.sleep(0.02)\n"
    )
    lock = RunLock(od)
    lock.__enter__()
    fd = lock.transfer()
    p = subprocess.Popen(
        [sys.executable, "-c", child, str(od), str(go)],
        pass_fds=(fd,),
        env={**os.environ, INHERITED_LOCK_ENV: str(fd)},
        stdout=subprocess.PIPE,
        text=True,
    )
    lock.disown()
    try:
        with pytest.raises(RushesError):  # the parent let go of its copy, the folder stays locked
            with RunLock(od):
                pass
        assert p.stdout.readline().strip() == "adopted"
        with pytest.raises(RushesError):
            with RunLock(od):
                pass
    finally:
        go.write_text("")
        assert p.wait(20) == 0
    with RunLock(od):  # freed when the child let go
        pass
