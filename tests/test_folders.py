"""Whole folders put in place on Windows: a rename refused because something has a file in the folder open is waited
out for a bounded time, and two processes that make the same folder at once end up with one whole folder."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from rushes import folders, history, projects, range_cache
from rushes.audio import soundpack

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    """The helper's own clock and sleep: a wait costs a test no time."""

    def __init__(self):
        self.now = 0.0

    def sleep(self, s: float) -> None:
        self.now += s


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(folders, "_on_windows", lambda: True)
    monkeypatch.setattr(folders, "_sleep", c.sleep)
    monkeypatch.setattr(folders, "_clock", lambda: c.now)
    return c


@pytest.fixture
def refuse(monkeypatch):
    """``refuse(times, name)``: the next ``times`` renames to a folder called ``name`` are refused, as Windows does."""

    def arm(times: float, name: str) -> dict:
        real, calls = os.rename, {"n": 0}

        def rename(src, dst, **k):
            if os.path.basename(dst) != name:
                return real(src, dst, **k)
            calls["n"] += 1
            if calls["n"] <= times:
                raise PermissionError(13, "Access is denied", str(src))
            return real(src, dst, **k)

        monkeypatch.setattr(os, "rename", rename)
        return calls

    return arm


def folder(p: Path, text: str = "new") -> Path:
    p.mkdir(parents=True)
    (p / "a.txt").write_text(text)
    return p


def test_a_refused_move_is_tried_again(tmp_path, clock, refuse):
    calls = refuse(3, "final")
    folders.move_folder(folder(tmp_path / "tmp"), tmp_path / "final")
    assert calls["n"] == 4 and [p.name for p in tmp_path.iterdir()] == ["final"]


def test_the_wait_is_bounded_and_says_what_to_close(tmp_path, clock, refuse):
    refuse(float("inf"), "final")
    src = folder(tmp_path / "tmp")
    with pytest.raises(folders.FolderInUse) as err:
        folders.move_folder(src, tmp_path / "final", seconds=5)
    assert 5 <= clock.now < 7 and isinstance(err.value, PermissionError)
    said = str(err.value)
    assert str(src) in said and "File Explorer" in said and "try again" in said
    assert (src / "a.txt").read_text() == "new" and not (tmp_path / "final").exists()


def test_other_systems_do_not_wait(tmp_path, clock, refuse, monkeypatch):
    monkeypatch.setattr(folders, "_on_windows", lambda: False)
    calls = refuse(1, "final")
    with pytest.raises(PermissionError, match="Access is denied"):
        folders.move_folder(folder(tmp_path / "tmp"), tmp_path / "final")
    assert calls["n"] == 1 and clock.now == 0


def test_a_folder_already_there_is_never_waited_for(tmp_path, clock):
    src, dst = folder(tmp_path / "tmp"), folder(tmp_path / "final", "old")
    with pytest.raises(OSError):
        folders.move_folder(src, dst)
    assert clock.now == 0 and (dst / "a.txt").read_text() == "old" and (src / "a.txt").exists()


HOLD = "import sys\nf = open(sys.argv[1], 'rb')\nprint('open', flush=True)\nsys.stdin.read()"


def hold(f: Path) -> subprocess.Popen:
    """A program that has ``f`` open until its input is closed."""
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(f)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "open"
    return p


def test_the_command_line_says_it_without_a_traceback(tmp_path, clock, refuse, monkeypatch, capsys):
    """The studio answers through the same mapping (`rushes.cli.call`)."""
    from rushes import cli

    folder(tmp_path / "_rushes" / "a" / "out")
    monkeypatch.setattr(projects, "_free_id", lambda trash, base: "gone")
    refuse(float("inf"), "gone")
    env, rc = cli.call(["project", "delete", str(tmp_path), "-p", "a"])
    out = capsys.readouterr()
    assert rc == 5 and env["error"]["kind"] == "locked" and "File Explorer" in env["error"]["fix"]
    assert "still in use" in env["error"]["message"] and "Traceback" not in out.err + out.out
    assert (tmp_path / "_rushes" / "a" / "out" / "a.txt").is_file()


def test_another_process_reading_a_file_of_the_folder(tmp_path):
    """The real thing, nothing faked: Windows refuses the rename until the reader closes the file."""
    src = folder(tmp_path / "tmp")
    reader = hold(src / "a.txt")
    try:
        if sys.platform == "win32":
            with pytest.raises(PermissionError) as refused:
                os.replace(src, tmp_path / "final")
            assert refused.value.winerror == 5  # the message of the report
            with pytest.raises(folders.FolderInUse):
                folders.move_folder(src, tmp_path / "final", seconds=0.1)
        folders.move_folder(src, tmp_path / "final", again=reader.stdin.close)  # it lets go once a move was refused
        assert (tmp_path / "final" / "a.txt").read_text() == "new" and not src.exists()
        assert reader.stdin.closed == (sys.platform == "win32")  # nobody else refuses, or waits for the reader
    finally:
        reader.stdin.close()
        reader.wait()
        reader.stdout.close()


def test_replace_folder_swaps_whole_folders(tmp_path):
    src, dst = folder(tmp_path / "tmp"), folder(tmp_path / "final", "old")
    (dst / "left.txt").write_text("old")
    folders.replace_folder(src, dst)
    assert [p.name for p in tmp_path.iterdir()] == ["final"] and [p.name for p in dst.iterdir()] == ["a.txt"]


def test_replace_folder_puts_the_old_one_back(tmp_path, clock, monkeypatch):
    src, dst = folder(tmp_path / "tmp"), folder(tmp_path / "final", "old")
    real = os.rename

    def rename(a, b):
        if Path(a) == src:
            raise PermissionError(13, "Access is denied")
        return real(a, b)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(folders.FolderInUse):
        folders.replace_folder(src, dst, seconds=1)
    assert (dst / "a.txt").read_text() == "old" and sorted(p.name for p in tmp_path.iterdir()) == ["final", "tmp"]


def test_make_folder_leaves_nothing_of_a_failed_build(tmp_path):
    dest = tmp_path / "pack"

    def broken(d: Path) -> None:
        (d / "a.txt").write_text("half")
        raise RuntimeError("stopped")

    with pytest.raises(RuntimeError):
        folders.make_folder(dest, lambda d: (d / "a.txt").exists(), broken)
    assert [p.name for p in tmp_path.iterdir()] == [".pack.lock"]
    folders.make_folder(dest, lambda d: (d / "a.txt").exists(), lambda d: (d / "a.txt").write_text("whole"))
    assert (dest / "a.txt").read_text() == "whole"


def test_make_folder_replaces_half_a_folder_and_clears_what_a_killed_process_left(tmp_path):
    dest = tmp_path / "pack"
    dest.mkdir()
    (dest / "stray.txt").write_text("half")
    folder(tmp_path / ".pack.0123456789abcdef0123456789abcdef.new")
    folders.make_folder(dest, lambda d: (d / "a.txt").exists(), lambda d: (d / "a.txt").write_text("whole"))
    assert sorted(p.name for p in tmp_path.iterdir()) == [".pack.lock", "pack"]
    assert [p.name for p in dest.iterdir()] == ["a.txt"]


def test_threads_of_one_process_make_a_folder_once(tmp_path):
    built, got, start = [], [], threading.Barrier(4)

    def build(d: Path) -> None:
        built.append(d)
        time.sleep(0.05)
        (d / "a.txt").write_text("x")

    def work() -> None:
        start.wait()
        got.append(folders.make_folder(tmp_path / "pack", lambda d: (d / "a.txt").exists(), build))

    threads = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(built) == 1 and got == [tmp_path / "pack"] * 4


PACK = """
import sys, time
from pathlib import Path
import numpy as np
from rushes.audio import soundpack as sp
root, me = Path(sys.argv[1]), sys.argv[2]
def render(rid):
    with open(root / "rendered.txt", "a") as f:
        f.write(rid + "\\n")
    return np.zeros(4800, np.float32)
sp.render = render
for i in range(int(sys.argv[3])):
    r = root / str(i)
    r.mkdir(exist_ok=True)
    (r / f"ready-{me}").touch()
    while len(list(r.glob("ready-*"))) < 2:
        time.sleep(0.001)
    d = sp.materialise(r)
    for rid in sp.RECIPES:
        assert (d / f"{rid}.flac").stat().st_size and (d / f"{rid}.licence.json").stat().st_size
"""


def test_two_processes_make_the_sound_pack_at_once(tmp_path):
    """The second waits for the first and uses its folder: no failure, no half folder, nothing made twice."""
    rounds = 15
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    both = [
        subprocess.Popen([sys.executable, "-c", PACK, str(tmp_path), me, str(rounds)], env=env, stderr=subprocess.PIPE, text=True)
        for me in "ab"
    ]
    errors = [p.communicate(timeout=120)[1] for p in both]
    assert [p.returncode for p in both] == [0, 0], errors
    assert len((tmp_path / "rendered.txt").read_text().split()) == rounds * len(soundpack.RECIPES)
    for i in range(rounds):
        assert sorted(p.name for p in (tmp_path / str(i)).iterdir()) == [".pack-1.lock", "pack-1", "ready-a", "ready-b"]


# ------------------------------------------------------------------------------- every place that moves a whole folder
def test_the_sound_pack_waits(tmp_path, clock, refuse, monkeypatch):
    monkeypatch.setattr(soundpack, "render", lambda rid: np.zeros(480, np.float32))
    calls = refuse(2, "pack-1")
    d = soundpack.materialise(tmp_path)
    assert calls["n"] == 3 and all((d / f"{rid}.flac").is_file() for rid in soundpack.RECIPES)


def test_a_kept_version_waits(tmp_path, clock, refuse):
    folder(tmp_path / "run" / "out")
    calls = refuse(2, "1")
    assert history.keep(tmp_path / "run", tmp_path, 1) == "versions/1" and calls["n"] == 3
    assert (tmp_path / "run" / "versions" / "1" / "out" / "a.txt").read_text() == "new"


def test_a_cached_folder_waits_and_is_replaced_whole(tmp_path, clock, refuse):
    cache = range_cache.RangeCache(tmp_path / "cache", 1.0)
    key = f"engine/{'0' * 32}"
    first = cache.put(key, folder(tmp_path / "one", "one"))
    calls = refuse(2, first.name)
    second = cache.put(key, folder(tmp_path / "two", "two"))
    assert second == first and calls["n"] == 3 and (second / "a.txt").read_text() == "two"
    assert not [p for p in second.parent.iterdir() if p.name.startswith(".")]


@pytest.mark.skipif(os.name == "posix", reason="there the delete holds the run lock itself")
def test_a_run_that_starts_while_a_delete_waits_keeps_its_folder(tmp_path, clock, refuse, monkeypatch):
    """Windows cannot hold the run lock over a rename, so each new try looks again whether a run has the folder now."""
    from rushes.contract import RushesError

    folder(tmp_path / "_rushes" / "a" / "out")
    monkeypatch.setattr(projects, "_free_id", lambda trash, base: "gone")
    calls = refuse(1, "gone")  # the second try would succeed
    monkeypatch.setattr(projects, "_live", lambda od: calls["n"] > 0)
    with pytest.raises(RushesError, match="is running") as err:
        projects.delete(tmp_path, ["a"])
    assert err.value.kind == "locked" and calls["n"] == 1
    assert (tmp_path / "_rushes" / "a" / "out" / "a.txt").is_file()


def test_making_room_never_stops_for_a_file_in_use(tmp_path, monkeypatch):
    """A reader's open file (Windows refuses to remove it) is left for the next time; everything else goes."""
    cache = range_cache.RangeCache(tmp_path / "cache", 1.0)
    kept, gone = (cache.put(f"engine/{c * 32}", folder(tmp_path / c, c) / "a.txt") for c in "ab")
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name.startswith("a" * 32):
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(self, missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    cache.gc(max_gb=0)
    assert kept.exists() and not gone.exists() and cache.info()["entries"] == 1


def test_deleting_and_restoring_a_project_wait(tmp_path, clock, refuse):
    folder(tmp_path / "_rushes" / "a" / "out")
    real = projects._free_id
    tid = real(tmp_path / "_rushes" / projects.TRASH_DIR, f"a~{projects._stamp(0.0)}")
    gone = refuse(2, tid)
    projects.delete(tmp_path, ["a"], now=0.0)
    assert gone["n"] == 3 and not (tmp_path / "_rushes" / "a").exists()
    back = refuse(2, "a")
    projects.restore(tmp_path, tid)
    assert back["n"] == 3 and (tmp_path / "_rushes" / "a" / "out" / "a.txt").is_file()


def test_a_stored_stage_waits(clock, refuse, ctx_factory):
    from rushes import stage_store

    ctx = ctx_factory()
    f = ctx.w("analyze") / "a.txt"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x")
    calls = refuse(2, "k1")
    assert stage_store.save(ctx, "analyze", "k1", [f.relative_to(ctx.outdir).as_posix()], {}) and calls["n"] == 3


def test_the_ffmpeg_download_waits_and_runs_without_rushes(tmp_path, monkeypatch):
    """The app runs the script on a first start, before Rushes is installed, with the helper's file beside it."""
    import importlib.util
    import json
    import shutil

    sys.path.insert(0, str(ROOT / "scripts"))
    import desktop_stage  # noqa: PLC0415

    here = tmp_path / "engine"
    here.mkdir()
    for f in desktop_stage.FFMPEG:
        shutil.copy2(f, here / f.name)
    spec = importlib.util.spec_from_file_location("shipped_get_ffmpeg", here / "get_ffmpeg.py")
    gf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gf)
    assert gf.FOLDERS == here / "folders.py" and json.loads(gf.PINS.read_text(encoding="utf-8"))
    alone = subprocess.run(
        [sys.executable, "-I", "-S", str(here / "get_ffmpeg.py"), "--help"], capture_output=True, text=True, timeout=60
    )
    assert alone.returncode == 0, alone.stderr

    monkeypatch.setattr(gf, "download", lambda url, sha, to: to.write_bytes(b""))
    monkeypatch.setattr(gf, "unpack", lambda archive, programs, to: (to / "ffmpeg").write_text("new"))
    monkeypatch.setattr(gf.subprocess, "run", lambda *a, **k: None)
    now = [0.0]
    monkeypatch.setattr(gf.folders, "_on_windows", lambda: True)
    monkeypatch.setattr(gf.folders, "_clock", lambda: now[0])
    monkeypatch.setattr(gf.folders, "_sleep", lambda s: now.__setitem__(0, now[0] + s))
    real, calls = os.rename, []

    def rename(src, dst):
        if Path(src).name == "programs":
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError(13, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(os, "rename", rename)
    to = folder(tmp_path / "app" / "ffmpeg", "old")
    gf.install([{"url": "x", "sha256": "x", "programs": ["ffmpeg"]}], to)
    assert len(calls) == 3 and [p.name for p in to.iterdir()] == ["ffmpeg"]
    assert [p.name for p in to.parent.iterdir()] == ["ffmpeg"]


def test_a_refused_lumen_install_keeps_the_one_there(tmp_path, clock, monkeypatch):
    import io
    import tarfile

    from rushes import tools
    from rushes.contract import RushesError
    from rushes.generate import lumen

    dest = folder(tmp_path / "lumen", "old")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        info = tarfile.TarInfo("top/a.txt")
        info.size = 3
        t.addfile(info, io.BytesIO(b"new"))
    monkeypatch.setattr(lumen, "install_dir", lambda: dest)
    monkeypatch.setattr(lumen.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(buf.getvalue()))
    monkeypatch.setattr(tools, "shell_digest", lambda d: lumen.TREE_DIGEST)
    real = os.rename

    def rename(src, dst):
        if Path(src).name == "top":
            raise PermissionError(13, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(os, "rename", rename)
    with pytest.raises(RushesError, match="File Explorer"):
        lumen.install(force=True)
    assert (dest / "a.txt").read_text() == "old" and [p.name for p in tmp_path.iterdir()] == ["lumen"]


def test_no_folder_is_renamed_past_the_helper():
    """The modules that put whole folders in place do it through ``rushes.folders``."""
    import re

    bare = re.compile(r"(os\.(rename|replace)\((od|dst|src|dest|top|tmp), |\b(tmp|studio)\.(rename|replace)\((d|dest)\))")
    for name in ("history", "projects", "stage_store", "tools", "generate/lumen", "audio/soundpack"):
        text = (ROOT / "src" / "rushes" / f"{name}.py").read_text(encoding="utf-8")
        assert not bare.search(text), name
