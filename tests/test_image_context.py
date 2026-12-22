"""The container image builds the wheel from the files .dockerignore lets through; pull requests never build it."""

from __future__ import annotations

import fnmatch
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _ignored(path: str, rules: list[str]) -> bool:
    """Whether .dockerignore leaves ``path`` out: a rule matches it or one of its parent folders, the last match wins."""
    out = False
    parents = [path, *(p.as_posix() for p in Path(path).parents if p != Path("."))]
    for rule in rules:
        pat = rule.removeprefix("!").strip("/")
        pats = {pat, pat.removeprefix("**/")}
        if any(fnmatch.fnmatchcase(p, q) for p in parents for q in pats):
            out = not rule.startswith("!")
    return out


def _rules() -> list[str]:
    lines = (REPO / ".dockerignore").read_text().splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]


def test_the_ignore_reader_knows_folders_and_exceptions():
    assert _ignored("docs/a.md", ["docs"]) and _ignored("a/b/__pycache__", ["**/__pycache__"])
    assert not _ignored("docs/a.md", ["docs", "!docs/a.md"]) and not _ignored("src/docs.py", ["docs"])


@pytest.mark.parametrize(
    "source",
    sorted(tomllib.loads((REPO / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]),
)
def test_every_file_the_wheel_must_include_is_in_the_image_build(source):
    assert (REPO / source).exists()
    assert not _ignored(source, _rules()), f"{source} is in the wheel's force-include but .dockerignore leaves it out"
