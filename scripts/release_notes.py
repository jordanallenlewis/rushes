#!/usr/bin/env python3
"""Release helpers for .github/workflows/release.yml (stdlib only, so the release job needs no install).

  release_notes.py version v0.3.0-rc.1        -> 0.3.0rc1   (git tag -> PEP 440 version)
  release_notes.py notes v0.3.0-rc.1 [FILE]   -> that version's CHANGELOG.md section body, for the GitHub Release
  release_notes.py check v0.5.0 [FILE]        -> exit 1 when the version breaks the release rules (ADR 0030)

Tags are SemVer-style: vX.Y.Z, or vX.Y.Z-rc.N / -beta.N / -alpha.N for pre-releases, which map to the PEP 440
versions X.Y.ZrcN / bN / aN that pyproject.toml and the CHANGELOG headings (``## [X.Y.ZrcN] - YYYY-MM-DD``) use.
Exits 1 with a message when the tag does not parse or the section is missing or empty."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import date
from pathlib import Path

_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(?:-(alpha|beta|rc)\.(\d+)|\.(\d+))?$")
_PRE = {"alpha": "a", "beta": "b", "rc": "rc"}


def tag_to_version(tag: str) -> str:
    """``v0.3.0-rc.1`` -> ``0.3.0rc1``; ``v1.2.3`` -> ``1.2.3``. ValueError for anything else."""
    m = _TAG.match(tag.strip())
    if not m:
        raise ValueError(f"tag {tag!r} is not vX.Y.Z, vX.Y.Z.N or vX.Y.Z-(alpha|beta|rc).N")
    major, minor, patch, pre, n, small = m.groups()
    base = f"{int(major)}.{int(minor)}.{int(patch)}"
    return base + (f"{_PRE[pre]}{int(n)}" if pre else f".{int(small)}" if small else "")


def is_prerelease(version: str) -> bool:
    return bool(re.search(r"(a|b|rc)\d+$", version))


def changelog_section(text: str, version: str) -> str:
    """The body of the ``## [version]`` section (up to the next ``## `` heading), stripped. ValueError if absent/empty."""
    head = re.compile(rf"^## \[{re.escape(version)}\](?:\s|$)", re.M)
    m = head.search(text)
    if not m:
        raise ValueError(f"CHANGELOG has no '## [{version}]' section")
    start = text.find("\n", m.end() - 1)
    start = len(text) if start < 0 else start + 1
    nxt = re.compile(r"^## ", re.M).search(text, start)
    body = text[start : nxt.start() if nxt else len(text)].strip()
    if not body:
        raise ValueError(f"CHANGELOG section '## [{version}]' is empty")
    return body


def _final(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in version.split("."))


def release_problems(text: str, version: str, candidates: list[date]) -> list[str]:
    """What keeps ``version`` from being published (ADR 0030). ``candidates``: the days its release candidates came out."""
    if is_prerelease(version):
        return []
    if version.count(".") != 2:
        return [f"{version} has four numbers. Semantic Versioning has three"]
    body = changelog_section(text, version)
    days = {v: date.fromisoformat(d) for v, d in re.findall(r"^## \[(\d+(?:\.\d+)+)\] - (\d{4}-\d\d-\d\d)\s*$", text, re.M)}
    if version not in days:
        return [f"the heading of {version} has no date"]
    day = days.pop(version)
    before = [v for v in days if _final(v) < _final(version)]
    sections = set(re.findall(r"^### (.+?)\s*$", body, re.M))
    problems = []
    if _final(version)[2]:
        if extra := sorted(sections & {"Added", "Changed", "Deprecated", "Removed"}):
            problems.append(f"{version} is for fixes only, but lists {', '.join(extra)}: make it a feature release")
        last = max((days[v] for v in before), default=None)
        if last and (day - last).days < 7 and not re.search(r"^Urgent fix: \S", body, re.M):
            problems.append(
                f"the last version is {(day - last).days} days old: collect fixes for a week, or say 'Urgent fix: <reason>'"
            )
        return problems
    last = max((days[v] for v in before if not _final(v)[2]), default=None)
    if last and (day - last).days < 21 and "Security" not in sections:
        problems.append(f"the last feature release is {(day - last).days} days old: wait until it is 21")
    if not any((day - c).days >= 3 for c in candidates):
        problems.append(f"no release candidate of {version} has been out for three days")
    return problems


def _candidates(version: str) -> list[date]:
    git = ["git", "for-each-ref", "--format=%(creatordate:short)", f"refs/tags/v{version}-rc.*"]
    return [date.fromisoformat(d) for d in subprocess.run(git, capture_output=True, text=True, check=True).stdout.split()]


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 2 and argv[0] == "version":
            print(tag_to_version(argv[1]))
            return 0
        if len(argv) in (2, 3) and argv[0] == "notes":
            path = Path(argv[2] if len(argv) == 3 else "CHANGELOG.md")
            print(changelog_section(path.read_text(encoding="utf-8"), tag_to_version(argv[1])))
            return 0
        if len(argv) in (2, 3) and argv[0] == "check":
            path, version = Path(argv[2] if len(argv) == 3 else "CHANGELOG.md"), tag_to_version(argv[1])
            problems = release_problems(path.read_text(encoding="utf-8"), version, _candidates(version))
            for problem in problems:
                print(f"release_notes: {problem} (docs/design/adr/0030-versions-and-releases.md)", file=sys.stderr)
            return 1 if problems else 0
    except (ValueError, OSError, subprocess.CalledProcessError) as e:
        print(f"release_notes: {e}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
