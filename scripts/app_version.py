#!/usr/bin/env python3
"""The one version number of Rushes, in every file that has to repeat it (stdlib only).

  app_version.py check         exit 1 and name every file that differs from pyproject.toml
  app_version.py set 0.4.0rc1  write it everywhere (then `uv lock`)

pyproject.toml has the number. The Python package, the studio and the desktop app are one product built from one commit
(docs/desktop.md, "Always in sync"), so they never have numbers of their own. Cargo and npm write a pre-release the
SemVer way: 0.4.0rc1 is 0.4.0-rc.1 there.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_PYTHON = re.compile(r"(\d+\.\d+\.\d+)(?:(a|b|rc)(\d+))?")
_SEMVER = {"a": "alpha", "b": "beta", "rc": "rc"}


def semver(version: str) -> str:
    m = _PYTHON.fullmatch(version)
    if not m:
        raise ValueError(f"{version!r} is not X.Y.Z, X.Y.ZaN, X.Y.ZbN or X.Y.ZrcN")
    base, kind, n = m.groups()
    return f"{base}-{_SEMVER[kind]}.{n}" if kind else base


def python_version(sem: str) -> str:
    base, _, pre = sem.partition("-")
    if not pre:
        return base
    word, _, n = pre.partition(".")
    short = {v: k for k, v in _SEMVER.items()}
    if word not in short:
        raise ValueError(f"{sem!r} is not a version of Rushes")
    return f"{base}{short[word]}{n}"


# Each place: file, the pattern whose group 2 is the number, how many times it occurs, and how it is written there.
_CARGO = r'(?ms)(^\[workspace\.package\]$.*?^version = ")([^"]+)(")'
_NPM = r'(?m)(\A\{\n  "name": "[^"]+",\n(?:  "private": true,\n)?  "version": ")([^"]+)(")'
_LOCK_ROOT = r'(?ms)("packages": \{\n    "": \{\n      "name": "[^"]+",\n      "version": ")([^"]+)(")'
_CARGO_LOCK = r'(?m)(^name = "rushes-desktop(?:-core)?"\nversion = ")([^"]+)(")'
Place = tuple[str, str, Callable[[str], str]]
PLACES: list[Place] = [
    ("pyproject.toml", r'(?ms)(^\[project\]$.*?^version = ")([^"]+)(")', str),
    ("src/rushes/__init__.py", r'(?m)(^__version__ = ")([^"]+)(")', str),
    ("CITATION.cff", r"(?m)(^version: )(\S+)($)", str),
    ("ui/package.json", _NPM, semver),
    ("ui/package-lock.json", _NPM, semver),
    ("ui/package-lock.json", _LOCK_ROOT, semver),
    ("desktop/Cargo.toml", _CARGO, semver),
    ("desktop/package.json", _NPM, semver),
    ("desktop/package-lock.json", _NPM, semver),
    ("desktop/package-lock.json", _LOCK_ROOT, semver),
    ("desktop/Cargo.lock", _CARGO_LOCK, semver),
]
OPTIONAL = {"desktop/Cargo.lock"}  # written by the first cargo build


def _find(text: str, pattern: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(2) if m else None


def read_cargo(text: str) -> str:
    version = _find(text, _CARGO)
    if version is None:
        raise ValueError("desktop/Cargo.toml has no [workspace.package] version")
    return version


def differing(root: Path = ROOT) -> list[str]:
    """A line for each place that does not say what pyproject.toml says."""
    version = _find((root / "pyproject.toml").read_text(encoding="utf-8"), PLACES[0][1])
    if version is None:
        return ["pyproject.toml: no version"]
    out = []
    for name, pattern, written in PLACES:
        if name in OPTIONAL and not (root / name).is_file():
            continue
        found = {m[1] for m in re.findall(pattern, (root / name).read_text(encoding="utf-8"))}
        if found != {written(version)}:
            out.append(f"{name}: {', '.join(sorted(found)) or 'no version'}, not {written(version)}")
    return out


def write(version: str, root: Path = ROOT) -> None:
    semver(version)  # refuses anything else before a file is touched
    for name, pattern, written in PLACES:
        path = root / name
        if name in OPTIONAL and not path.is_file():
            continue
        new, n = re.subn(pattern, rf"\g<1>{written(version)}\g<3>", path.read_text(encoding="utf-8"))
        if not n:
            raise ValueError(f"{name}: no version to replace")
        path.write_text(new, encoding="utf-8")


def main(argv: list[str]) -> int:
    try:
        if argv == ["check"]:
            for line in (bad := differing()):
                print(line, file=sys.stderr)
            return 1 if bad else 0
        if len(argv) == 2 and argv[0] == "set":
            write(argv[1])
            print(f"{argv[1]} in {len({p[0] for p in PLACES})} files; now run `uv lock`")
            return 0
    except (ValueError, OSError) as e:
        print(f"app_version: {e}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
