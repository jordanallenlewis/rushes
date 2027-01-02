#!/usr/bin/env python3
"""The one version number of Rushes, in every file that has to repeat it (stdlib only).

  app_version.py check         exit 1 and name every file that differs from pyproject.toml
  app_version.py set 0.4.0rc1  write it everywhere (then `uv lock`)

pyproject.toml has the number. The Python package, the studio and the desktop app are one product built from one commit
(docs/desktop.md, "Always in sync"), so they never have numbers of their own. Cargo and npm write a pre-release the
SemVer way: 0.4.0rc1 is 0.4.0-rc.1 there. The Windows installer needs three plain numbers (msi_version below).

A small release between two others has a fourth number: 0.4.7.1. Cargo and npm have no room for one, so there it is
0.4.8-0.1: after 0.4.7, before 0.4.8 and everything that leads up to it. People only ever read 0.4.7.1.

A nightly (scripts/nightly.py) comes before the version it leads to and after the one before that, in both spellings:
0.5.0.dev20270102 is 0.5.0-0.dev.20270102, and 0.5.0rc2.dev20270102 is 0.5.0-rc.1.dev.20270102. Only the nightly's own
build has such a number.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_PYTHON = re.compile(r"(\d+\.\d+\.\d+)(?:(a|b|rc|\.)(\d+))?")
_NIGHTLY = re.compile(r"(\d+\.\d+\.\d+)(?:(a|b|rc)([1-9]\d*))?\.dev(\d{8})")
_SEMVER = {"a": "alpha", "b": "beta", "rc": "rc"}


def _patch(base: str, by: int) -> str:
    major, minor, patch = (int(n) for n in base.split("."))
    if patch + by < 0:
        raise ValueError(f"there is no version before {base}")
    return f"{major}.{minor}.{patch + by}"


def shown(version: str) -> str:
    """As people read it, in the list of installed programs."""
    return version if version.count(".") == 3 else semver(version)


def semver(version: str) -> str:
    if night := _NIGHTLY.fullmatch(version):
        base, kind, n, day = night.groups()
        return f"{base}-{_SEMVER[kind]}.{int(n) - 1}.dev.{day}" if kind else f"{base}-0.dev.{day}"
    m = _PYTHON.fullmatch(version)
    if not m:
        raise ValueError(f"{version!r} is not X.Y.Z, X.Y.Z.N, X.Y.ZaN, X.Y.ZbN or X.Y.ZrcN")
    base, kind, n = m.groups()
    if kind == ".":
        return f"{_patch(base, 1)}-0.{int(n)}"
    return f"{base}-{_SEMVER[kind]}.{n}" if kind else base


def python_version(sem: str) -> str:
    base, _, pre = sem.partition("-")
    pre, _, day = pre.partition(".dev.")
    if day and pre == "0":
        return f"{base}.dev{day}"
    if day:
        word, _, n = pre.partition(".")
        return f"{python_version(f'{base}-{word}.{int(n) + 1}')}.dev{day}"
    if not pre:
        return base
    word, _, n = pre.partition(".")
    if word == "0" and n.isdigit():
        return f"{_patch(base, -1)}.{n}"
    short = {v: k for k, v in _SEMVER.items()}
    if word not in short:
        raise ValueError(f"{sem!r} is not a version of Rushes")
    return f"{base}{short[word]}{n}"


# Windows Installer compares three numbers and knows no word like beta. The third one is Z * 1000 plus this, so a
# version is always larger than the ones before it: 0.4.0-beta.1 is 0.4.301, 0.4.0 is 0.4.999, 0.4.1-beta.1 is 0.4.1301.
# 0.4.0.1 comes after 0.4.0: 0.4.1001, below the first alpha of 0.4.1.
_MSI = {"a": 100, "b": 300, "rc": 600}


def msi_version(version: str) -> str:
    """A nightly has no room for its date: 1 to 99 below the first alpha, which starts again after 99 days, or the number of
    the pre-release before it. The app tells the installer that any order is fine (update.rs)."""
    if night := _NIGHTLY.fullmatch(version):
        base, kind, n, day = night.groups()
        if kind and int(n) > 1:
            return msi_version(f"{base}{kind}{int(n) - 1}")
        major, minor, patch = msi_version(base).split(".")
        days = date(int(day[:4]), int(day[4:6]), int(day[6:])).toordinal()
        return f"{major}.{minor}.{int(patch) - 999 + (_MSI[kind] if kind else days % 99 + 1)}"
    m = _PYTHON.fullmatch(version)
    if not m:
        raise ValueError(f"{version!r} is not X.Y.Z, X.Y.Z.N, X.Y.ZaN, X.Y.ZbN or X.Y.ZrcN")
    major, minor, patch = (int(n) for n in m[1].split("."))
    most = {".": 99, "a": 199}.get(m[2], 299)
    if m[2] and not 1 <= int(m[3]) <= most:
        raise ValueError(f"{version!r}: Windows Installer has room for {m[2]}1 to {m[2]}{most}")
    if major > 255 or minor > 255 or patch > 64:
        raise ValueError(f"{version!r}: Windows Installer has room for 255.255.64")
    if m[2] == ".":
        return f"{major}.{minor}.{(patch + 1) * 1000 + int(m[3])}"
    return f"{major}.{minor}.{patch * 1000 + (_MSI[m[2]] + int(m[3]) if m[2] else 999)}"


# Each place: file, the pattern whose group 2 is the number, how many times it occurs, and how it is written there.
_CARGO = r'(?ms)(^\[workspace\.package\]$.*?^version = ")([^"]+)(")'
_NPM = r'(?m)(\A\{\n  "name": "[^"]+",\n(?:  "private": true,\n)?  "version": ")([^"]+)(")'
_LOCK_ROOT = r'(?ms)("packages": \{\n    "": \{\n      "name": "[^"]+",\n      "version": ")([^"]+)(")'
_CARGO_LOCK = r'(?m)(^name = "rushes-(?:desktop(?:-core)?|setup)"\nversion = ")([^"]+)(")'
_MSI_NUMBER = r'("wix": \{\s*"version": ")([^"]+)(")'
_MSI_NAME = r'(<Property Id="RUSHES_VERSION" Value=")([^"]+)(")'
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
    ("desktop/src-tauri/tauri.conf.json", _MSI_NUMBER, msi_version),
    ("desktop/src-tauri/windows/setup.wxs", _MSI_NAME, shown),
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
    semver(version), msi_version(version)  # refuse anything else before a file is touched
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
