"""Real junctions, symlinks, a drive root and a network path, on Windows itself."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from rushes import cache, projects
from rushes.contract import RushesError

from .test_saved_work import _cli, _take

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)
import _winapi  # noqa: E402


def _junction(target, link):
    _winapi.CreateJunction(str(target), str(link))


@pytest.fixture
def mine(tmp_path):
    d = tmp_path / "mine"
    d.mkdir()
    (d / "keep.txt").write_text("x")
    return d


def test_junctions_and_links_go_and_targets_stay(tmp_path, mine):
    run = tmp_path / "take/_rushes/p"
    (run / "work").mkdir(parents=True)
    (run / "own").mkdir()
    _junction(mine, run / "out")
    _junction(mine, run / "work/draft")
    _junction(run / "own", run / "inside")
    os.symlink(mine, run / "dirlink", True)
    os.symlink(mine / "keep.txt", run / "work/a.json")
    os.symlink(tmp_path / "nowhere", run / "work/dangling.json")
    cache.remove_links_out(run)
    assert sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if "inside/" not in p.relative_to(run).as_posix()) == [
        "inside",
        "own",
        "work",
    ]
    assert (mine / "keep.txt").read_text() == "x"


def test_a_rushes_folder_that_is_a_junction_is_refused(tmp_path, mine):
    (tmp_path / "take").mkdir()
    _junction(mine, tmp_path / "take/_rushes")
    with pytest.raises(RushesError, match="link"):
        cache.remove_links_out(tmp_path / "take/_rushes")


def test_private_stays_private_behind_a_junction(tmp_path, mine):
    (mine / "project.json").write_text('{"private": true}')
    own = tmp_path / "take/_rushes"
    own.mkdir(parents=True)
    _junction(mine, own / "p")
    assert projects.is_private(own / "p", tmp_path / "take")
    cache.remove_links_out(own)
    assert not os.path.lexists(own / "p") and projects.is_private(own / "p", tmp_path / "take")


@pytest.fixture
def drive(tmp_path):
    d = tmp_path / "root"
    d.mkdir()
    letter = next(c for c in "XYWVUTS" if not os.path.exists(c + ":\\")) + ":"
    subprocess.run(["subst", letter, str(d)], check=True)
    yield Path(letter + "\\")
    subprocess.run(["subst", letter, "/D"], check=True)


def test_a_take_on_a_drive_root(drive, mine):
    (drive / "_rushes/p/work").mkdir(parents=True)
    _junction(mine, drive / "_rushes/p/out")
    (drive / "_rushes/p/work/x.json").write_text("{}")
    with cache.RunLock(drive / "_rushes/p"):
        pass
    assert (
        not os.path.lexists(drive / "_rushes/p/out")
        and (drive / "_rushes/p/work/x.json").exists()
        and (mine / "keep.txt").exists()
    )


def test_a_link_to_another_drive_goes(drive, tmp_path):
    (drive / "keep.txt").write_text("x")
    run = tmp_path / "take/_rushes/p"
    run.mkdir(parents=True)
    os.symlink(drive, run / "out", True)
    cache.remove_links_out(run)
    assert not os.path.lexists(run / "out") and (drive / "keep.txt").exists()


def test_a_take_on_a_network_path(tmp_path, mine):
    unc = Path(r"\\localhost\C$") / tmp_path.relative_to(tmp_path.anchor)
    if not unc.is_dir():
        pytest.skip("no admin share")
    (unc / "take/_rushes/p").mkdir(parents=True)
    _junction(mine, tmp_path / "take/_rushes/p/out")
    cache.remove_links_out(unc / "take/_rushes")
    assert not os.path.lexists(tmp_path / "take/_rushes/p/out") and (mine / "keep.txt").exists()


@pytest.mark.parametrize(
    "words", [["review-pack"], ["review"], ["style-match"], ["draft"], ["look"], ["version", "list"]], ids=" ".join
)
def test_commands_do_not_write_through_junctions(sample_run, mine, words):
    _, take, run = _take(sample_run)
    for rel in ("work/draft", "out/review", "work/look", "out/nle", "../look", "../log"):
        p = Path(os.path.abspath(run / rel))
        shutil.rmtree(p, ignore_errors=True)
        _junction(mine, p)
    r = _cli(*words, take, "--profile", "talking-head")
    assert [p.name for p in mine.rglob("*")] == ["keep.txt"], r.stderr[-500:]
