"""`rushes skills list | install` (skills_install): first-party skills by default, vendored ones only when named and
with their LICENSE, never an overwrite without --force."""

from __future__ import annotations

import itertools
import json
import multiprocessing
import os
import shutil
from pathlib import Path

import pytest

from rushes import folders
from rushes import skills_install as si
from rushes.cli import main
from rushes.contract import RushesError

from .in_use import in_use
from .programs import set_home

BUNDLED = Path(__file__).resolve().parents[1] / "skills"


def _skill(d: Path, name: str, desc: str = "Use it when testing.") -> None:
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n")


@pytest.fixture
def root(tmp_path) -> Path:
    r = tmp_path / "skills"
    _skill(r / "ours", "ours", "Our own skill.")
    _skill(r / "kit" / "theirs-a", "theirs-a")
    _skill(r / "kit" / "theirs-b", "theirs-b")
    (r / "kit" / "LICENSE").write_text("MIT")
    (r / "kit" / "UPSTREAM.md").write_text("# Upstream")
    (r / "README.md").write_text("not a skill")
    return r


def test_discover_tells_ours_from_vendored(root):
    got = [(s.name, s.vendored_from, s.description) for s in si.discover(root)]
    assert got == [
        ("ours", None, "Our own skill."),
        ("theirs-a", "kit", "Use it when testing."),
        ("theirs-b", "kit", "Use it when testing."),
    ]


def test_the_bundled_skills_list_ours_first():
    skills = si.discover(BUNDLED)
    ours = [s.name for s in skills if s.vendored_from is None]
    assert {"rushes", "talking-head"} <= set(ours) and skills[0].vendored_from is None
    assert all(s.description for s in skills)
    assert {"title-craft", "hyperframes"} <= {s.name for s in skills if s.vendored_from}


def test_install_defaults_to_first_party_only(root, tmp_path):
    out = si.install([], dest=str(tmp_path / "d"), root=root)
    assert [r["name"] for r in out["installed"]] == ["ours"]
    assert (tmp_path / "d" / "ours" / "SKILL.md").exists() and not (tmp_path / "d" / "theirs-a").exists()


def test_a_named_vendored_skill_comes_with_its_licence(root, tmp_path):
    out = si.install(["theirs-a"], dest=str(tmp_path / "d"), root=root)
    assert out["installed"][0]["licence"] == ["LICENSE", "UPSTREAM.md"]
    assert (tmp_path / "d" / "theirs-a" / "LICENSE").read_text() == "MIT"
    assert not (tmp_path / "d" / "theirs-b").exists()
    whole = si.install(["kit"], dest=str(tmp_path / "e"), root=root)  # a set's name installs all of it
    assert [r["name"] for r in whole["installed"]] == ["theirs-a", "theirs-b"]


def test_a_clash_copies_nothing_without_force(root, tmp_path):
    d = tmp_path / "d"
    (d / "ours").mkdir(parents=True)
    (d / "ours" / "mine.txt").write_text("keep")
    with pytest.raises(RushesError) as e:
        si.install(["ours", "theirs-a"], dest=str(d), root=root)
    assert e.value.kind == "bad_input" and str(d / "ours") in e.value.message
    assert (d / "ours" / "mine.txt").exists() and not (d / "theirs-a").exists()  # nothing copied at all
    out = si.install(["ours"], dest=str(d), root=root, force=True)
    assert out["installed"][0]["replaced"] and not (d / "ours" / "mine.txt").exists()


def test_a_link_is_a_clash_and_is_replaced_not_followed(root, tmp_path):
    d, elsewhere = tmp_path / "d", tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "mine.txt").write_text("keep")
    d.mkdir()
    (d / "ours").symlink_to(elsewhere)
    (d / "theirs-a").symlink_to(tmp_path / "gone")  # a broken link is still in the way
    with pytest.raises(RushesError, match="theirs-a"):
        si.install(["ours", "theirs-a"], dest=str(d), root=root)
    si.install(["ours", "theirs-a"], dest=str(d), root=root, force=True)
    assert (elsewhere / "mine.txt").exists() and not (d / "ours").is_symlink() and (d / "ours" / "SKILL.md").exists()


def test_dry_run_copies_nothing(root, tmp_path):
    out = si.install(["ours"], dest=str(tmp_path / "d"), root=root, dry_run=True)
    assert out["dry_run"] and out["installed"][0]["to"] == str(tmp_path / "d" / "ours")
    assert not (tmp_path / "d").exists()


def test_each_agent_has_a_default_folder(monkeypatch, tmp_path):
    set_home(monkeypatch, tmp_path)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # the home folder on Windows
    assert si.destination("claude") == tmp_path / ".claude" / "skills"
    assert si.destination("codex", str(tmp_path / "x")) == tmp_path / "x"  # --dest wins
    assert set(si.AGENT_DIRS) == {"claude", "codex", "cursor", "gemini"}
    with pytest.raises(RushesError):
        si.destination("nope")


def test_an_unknown_name_is_a_usage_error(root):
    with pytest.raises(RushesError, match="no bundled skill"):
        si.select(si.discover(root), ["nope"])


def test_the_packaged_copy_wins(tmp_path):
    pkg = tmp_path / "site-packages" / "rushes"
    _skill(pkg / "data" / "skills" / "rushes", "rushes")
    assert si.skills_root(pkg_dir=pkg) == pkg / "data" / "skills"


def test_the_wheel_ships_the_skills_where_they_are_looked_for():
    import tomllib

    doc = tomllib.loads((BUNDLED.parent / "pyproject.toml").read_text())
    assert doc["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]["skills"] == "rushes/data/skills"


def test_cli_list_and_install(tmp_path, capsys):
    assert main(["skills", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)["data"]["skills"]
    ours = next(r for r in rows if r["name"] == "rushes")
    assert ours == {"name": "rushes", "description": ours["description"], "vendored": None} and rows[0]["vendored"] is None
    dest = tmp_path / "d"
    assert main(["skills", "install", "rushes", "--dest", str(dest), "--dry-run"]) == 0
    assert "would install rushes" in capsys.readouterr().out and not dest.exists()
    assert main(["skills", "install", "rushes", "--dest", str(dest)]) == 0
    assert (dest / "rushes" / "SKILL.md").exists()
    capsys.readouterr()
    assert main(["skills", "install", "rushes", "--dest", str(dest), "--json"]) == 2  # a clash
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "bad_input"


# ---------------------------------------------------------------------------------------- an install that is interrupted
def _big(root: Path) -> Path:
    for i in range(6):
        (root / "ours" / f"guide-{i}.md").write_text(f"new {i}")
    return root / "ours"


def _files(d: Path) -> dict[str, str]:
    return {f.name: f.read_text() for f in d.rglob("*") if f.is_file()}


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError(28, "No space left on device")])
@pytest.mark.parametrize("old", [False, True])
def test_an_interrupted_copy_leaves_no_half_skill(root, tmp_path, monkeypatch, error, old):
    """The copy went straight into its place: what was there of it looked like an installed skill (#955)."""
    _big(root)
    d = tmp_path / "d"
    if old:
        (d / "ours").mkdir(parents=True)
        (d / "ours" / "SKILL.md").write_text("the older one")
    real, copied = shutil.copy2, []

    def cut_short(src, dst, **k):  # noqa: ANN001, ANN202
        if len(copied) == 3:
            raise error
        copied.append(src)
        return real(src, dst, **k)

    with monkeypatch.context() as mp, pytest.raises((KeyboardInterrupt, OSError)):
        mp.setattr(shutil, "copy2", cut_short)
        mp.setattr(shutil, "copytree", _copytree_with(cut_short))
        si.install(["ours"], dest=str(d), root=root, force=old)
    assert len(copied) == 3
    if old:
        assert _files(d / "ours") == {"SKILL.md": "the older one"}
    else:
        assert not (d / "ours").exists()
    assert not list(d.glob("*/SKILL.md")) or old
    assert not [f for f in d.iterdir() if f.is_dir() and f.name != "ours"], "nothing of the copy stays"
    si.install(["ours"], dest=str(d), root=root, force=old)
    assert _files(d / "ours") == _files(root / "ours")


def _copytree_with(copy):  # noqa: ANN001, ANN202
    """`shutil.copytree` copies with the ``copy2`` it was defined with, so the test hands it another one."""
    real = shutil.copytree
    return lambda src, dst, **k: real(src, dst, copy_function=copy, **k)


def _install_and_die(root: Path, dest: Path) -> None:
    """The computer goes off, or somebody ends the program, after three files."""
    copied = []

    def copy(src, dst, **_k):  # noqa: ANN001, ANN202
        if len(copied) == 3:
            os._exit(9)
        copied.append(shutil.copyfile(src, dst))

    shutil.copytree = _copytree_with(copy)
    si.install(["ours"], dest=str(dest), root=root)


def test_an_install_whose_program_was_killed_leaves_no_skill_and_the_next_one_works(root, tmp_path):
    _big(root)
    d = tmp_path / "d"
    p = multiprocessing.get_context("spawn").Process(target=_install_and_die, args=(root, d))
    p.start()
    p.join()
    assert p.exitcode == 9
    left = [f for f in d.iterdir() if f.is_dir()]
    assert len(left) == 1 and left[0].name != "ours"
    assert not (left[0] / "SKILL.md").exists(), "an agent would take the half copy for a skill"
    si.install(["ours"], dest=str(d), root=root)  # no --force: nothing is there
    assert _files(d / "ours") == _files(root / "ours")
    assert [f.name for f in d.iterdir()] == ["ours"], "no lock and no temporary folder in the agent's folder"


def test_a_skill_in_use_stays_whole_and_the_reason_is_said(root, tmp_path, monkeypatch):
    d = tmp_path / "d"
    si.install(["ours"], dest=str(d), root=root)
    _big(root)
    with in_use(d / "ours" / "SKILL.md"):  # a moment, as a virus scanner does
        si.install(["ours"], dest=str(d), root=root, force=True)
    assert _files(d / "ours") == _files(root / "ours")
    before = _files(d / "ours")
    (root / "ours" / "guide-0.md").write_text("newer")
    monkeypatch.setattr(folders, "_clock", itertools.count(0, 10).__next__)  # the wait is over at the third look
    with in_use(d / "ours" / "guide-1.md", stays=True), pytest.raises(folders.FolderInUse, match="close the programs"):
        si.install(["ours"], dest=str(d), root=root, force=True)
    assert _files(d / "ours") == before


@pytest.mark.parametrize("dangling", [False, True])
def test_a_link_and_a_file_in_its_place_are_replaced_never_followed(root, tmp_path, dangling):
    d, mine = tmp_path / "d", tmp_path / "mine"
    d.mkdir()
    if not dangling:
        mine.mkdir()
        (mine / "keep.txt").write_text("keep")
    (d / "ours").symlink_to(mine, target_is_directory=True)
    (d / "theirs-a").write_text("a file")
    si.install(["ours", "theirs-a"], dest=str(d), root=root, force=True)
    assert not (d / "ours").is_symlink() and (d / "ours" / "SKILL.md").is_file() and (d / "theirs-a" / "SKILL.md").is_file()
    assert dangling or _files(mine) == {"keep.txt": "keep"}
    assert sorted(f.name for f in d.iterdir()) == ["ours", "theirs-a"]


@pytest.mark.skipif(os.name == "nt", reason="a folder's mode stops nobody there")
def test_a_skill_from_a_read_only_package_is_installed(root, tmp_path):
    """The copy takes over the folder's mode; root may write all the same, so the test looks at the mode."""
    refs = _big(root) / "refs"
    refs.mkdir()
    (refs / "a.md").write_text("a")
    for p, mode in ((refs / "a.md", 0o444), (refs, 0o555), (root / "ours", 0o555)):
        p.chmod(mode)
    try:
        si.install(["ours"], dest=str(tmp_path / "d"), root=root)
    finally:
        for p in (root / "ours", refs):
            p.chmod(0o755)
    new = tmp_path / "d" / "ours"
    assert all(p.stat().st_mode & 0o700 == 0o700 for p in (new, new / "refs")), "the next install could not replace it"
    assert (new / "refs" / "a.md").stat().st_mode & 0o200


def test_an_install_needs_no_cache_folder(root, tmp_path, monkeypatch):
    (tmp_path / "a-file").write_text("")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "a-file" / "cache"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "a-file"))
    si.install(["ours"], dest=str(tmp_path / "d"), root=root)
    assert (tmp_path / "d" / "ours" / "SKILL.md").is_file()


@pytest.mark.parametrize("replaced", [False, True])
def test_a_replacement_that_was_killed_is_put_right_by_the_next_install(root, tmp_path, replaced):
    """Killed between the two renames the older skill has no name of its own; killed after them it is there twice."""
    d = tmp_path / "d"
    si.install(["ours"], dest=str(d), root=root)
    (d / "ours").rename(d / f".ours.{'0' * 32}.old")
    if replaced:
        si.install(["ours"], dest=str(tmp_path / "other"), root=root)
        (tmp_path / "other" / "ours").rename(d / "ours")
    neighbour = d / f".ours.2.{'0' * 32}.old"  # of a skill called "ours.2"
    neighbour.mkdir()
    _big(root)
    si.install(["ours"], dest=str(d), root=root, force=replaced)  # not in the way: the older one was to be replaced
    assert _files(d / "ours") == _files(root / "ours")
    assert sorted(f.name for f in d.iterdir()) == sorted([neighbour.name, "ours"])
