"""`rushes skills list | install` (skills_install): first-party skills by default, vendored ones only when named and
with their LICENSE, never an overwrite without --force."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes import skills_install as si
from rushes.cli import main
from rushes.contract import RushesError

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
