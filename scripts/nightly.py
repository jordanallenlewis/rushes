#!/usr/bin/env python3
"""Helpers for .github/workflows/nightly.yml (stdlib only, so the workflow needs no install).

  nightly.py version [YYYYMMDD] [--sha S]   the nightly's PEP 440 version, from the version in pyproject.toml
  nightly.py patch VERSION            write VERSION into pyproject.toml and src/rushes/__init__.py (build jobs only; never committed)
  nightly.py ci-green < check-runs    exit 0 when every required CI job has a successful run (one check-run JSON object per line on stdin)
  nightly.py legs [--macos]           the test jobs (JSON for the workflow's matrix): every system x Python x part of the suite;
                                      macOS apart, because only two of its machines may be taken at once
  nightly.py notes --version V --sha S --date D --repo O/R [--since-tag T]   the release notes (markdown) on stdout
  nightly.py prune [--days N] [--today YYYYMMDD]   container versions (one JSON object per line on stdin) to delete: their ids

The version is a PEP 440 development release of the NEXT version, the dev number being the build date:
  0.3.0rc1 -> 0.3.0rc2.dev20261211   (a pre-release: the next pre-release, so it sorts after the rc it follows)
  0.3.0    -> 0.4.0.dev20261211      (a final release: the next minor)
It is never published to PyPI. Exits 1 with a message when an input does not parse."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED_CI = ("lint", "test (3.11)", "test (3.13)", "ui", "secrets", "workflow-lint")
# The whole suite in parts that run side by side (tests/sharding.py balances them). One job took 45 minutes on Linux and an
# hour on macOS and Windows, longer than its limit, so it never told whether the suite passes there (#101).
PARTS = {"ubuntu-latest": 3, "macos-latest": 3, "windows-latest": 8}
PYTHONS = ("3.11", "3.13")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?$")
_DATED_TAG = re.compile(r"^nightly-(\d{8})$")


def next_dev_version(current: str, date: str) -> str:
    """The nightly version after ``current`` (a release or pre-release version, no dev/post parts)."""
    m = _VERSION.match(current.strip())
    if not m:
        raise ValueError(f"cannot derive a nightly version from {current!r}")
    if not re.fullmatch(r"\d{8}", date):
        raise ValueError(f"date {date!r} is not YYYYMMDD")
    major, minor, patch, pre, n = m.groups()
    if pre:
        return f"{major}.{minor}.{patch}{pre}{int(n) + 1}.dev{date}"
    return f"{major}.{int(minor) + 1}.0.dev{date}"


def current_version(root: Path = ROOT, sha: str | None = None) -> str:
    """The static version in pyproject.toml (as of commit ``sha`` when given, else the working tree)."""
    if sha:
        text = subprocess.run(
            ["git", "show", f"{sha}:pyproject.toml"], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
        ).stdout
    else:
        text = (root / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, re.M)
    if not m:
        raise ValueError("pyproject.toml has no static version")
    return m.group(1)


def patch_version(version: str, root: Path = ROOT) -> None:
    """Replace the version in pyproject.toml and src/rushes/__init__.py. Fails unless both are found exactly once."""
    targets = [
        (root / "pyproject.toml", re.compile(r'^(version\s*=\s*")[^"]+(")', re.M)),
        (root / "src" / "rushes" / "__init__.py", re.compile(r'^(__version__\s*=\s*")[^"]+(")', re.M)),
    ]
    for path, pat in targets:
        text = path.read_text(encoding="utf-8")
        new, n = pat.subn(lambda m: m.group(1) + version + m.group(2), text)
        if n != 1:
            raise ValueError(f"{path.name}: expected one version line, found {n}")
        path.write_text(new, encoding="utf-8")


def legs(macos: bool) -> list[dict[str, str]]:
    """One test job per system, Python and part: those of macOS, or all others. All must pass before anything is published."""
    return [
        {"os": system, "python": python, "part": f"{part}/{parts}"}
        for system, parts in PARTS.items()
        if system.startswith("macos") == macos
        for python in PYTHONS
        for part in range(1, parts + 1)
    ]


def ci_green(check_runs: list[dict], required: tuple[str, ...] = REQUIRED_CI) -> tuple[bool, list[str]]:
    """(ok, problems): each required job's latest run must be completed and successful."""
    latest: dict[str, dict] = {}
    for r in check_runs:
        name = r.get("name", "")
        if name in required and (name not in latest or (r.get("id") or 0) > (latest[name].get("id") or 0)):
            latest[name] = r
    problems = []
    for name in required:
        r = latest.get(name)
        if r is None:
            problems.append(f"{name}: no run")
        elif r.get("status") != "completed" or r.get("conclusion") != "success":
            problems.append(f"{name}: {r.get('status')}/{r.get('conclusion')}")
    return not problems, problems


def notes(version: str, sha: str, date: str, repo: str, since_tag: str | None, commits: list[tuple[str, str]]) -> str:
    owner = repo.split("/")[0]
    lines = [
        f"Nightly build of Rushes `{version}`, built {date[:4]}-{date[4:6]}-{date[6:]} from "
        f"[`{sha[:12]}`](https://github.com/{repo}/commit/{sha}).",
        "",
        "**Unstable: built from `main` every night; use a release for real work.** "
        "This is not on PyPI; the files below and the container image are the only places it is published.",
        "",
        "## Install",
        "",
        "```bash",
        f"pipx install https://github.com/{repo}/releases/download/nightly/rushes-{version}-py3-none-any.whl",
        f"docker pull ghcr.io/{owner}/rushes:nightly            # or :nightly-{date}",
        "```",
        "",
        f"Check the download against `SHA256SUMS`, and its build provenance with "
        f"`gh attestation verify <file> --repo {repo}`. Details: "
        f"[docs/how-to/nightly.md](https://github.com/{repo}/blob/{sha}/docs/how-to/nightly.md).",
        "",
        f"## Changes since {since_tag}" if since_tag else "## Recent changes",
        "",
    ]
    if commits:
        lines += [f"- {subject} ([`{h[:7]}`](https://github.com/{repo}/commit/{h}))" for h, subject in commits]
    else:
        lines.append("- none")
    return "\n".join(lines) + "\n"


def git_commits(sha: str, since_tag: str | None, limit: int = 200) -> list[tuple[str, str]]:
    """(hash, subject) of the commits in ``since_tag..sha``, newest first; the last ``limit`` when there is no tag."""
    rng = f"{since_tag}..{sha}" if since_tag else sha
    out = subprocess.run(
        ["git", "log", "--no-merges", f"--max-count={limit}", "--format=%H%x09%s", rng],
        cwd=ROOT, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
    ).stdout
    return [tuple(line.split("\t", 1)) for line in out.splitlines() if "\t" in line]  # type: ignore[misc]


def last_release_tag(sha: str) -> str | None:
    r = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v*", sha],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return r.stdout.strip() or None if r.returncode == 0 else None


def prune_ids(versions: list[dict], today: str, days: int = 30) -> list[int]:
    """Ids of the container versions whose tags are all dated nightlies (nightly-YYYYMMDD) older than ``days``.
    Anything with another tag (nightly, a release) or no tag (a platform manifest) is kept."""
    cutoff = dt.datetime.strptime(today, "%Y%m%d").date() - dt.timedelta(days=days)
    ids = []
    for v in versions:
        tags = (v.get("metadata") or {}).get("container", {}).get("tags") or []
        dates = [_DATED_TAG.match(t) for t in tags]
        if not tags or not all(dates):
            continue
        if all(dt.datetime.strptime(m.group(1), "%Y%m%d").date() < cutoff for m in dates):
            ids.append(int(v["id"]))
    return ids


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("version")
    p.add_argument("date", nargs="?", default=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d"))
    p.add_argument("--sha", help="read the version as of this commit (default: the working tree)")
    p = sub.add_parser("patch")
    p.add_argument("version")
    sub.add_parser("ci-green")
    p = sub.add_parser("legs")
    p.add_argument("--macos", action="store_true")
    p = sub.add_parser("notes")
    for a in ("version", "sha", "date", "repo"):
        p.add_argument(f"--{a}", required=True)
    p.add_argument("--since-tag")
    p = sub.add_parser("prune")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--today", default=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d"))
    a = ap.parse_args(argv)
    try:
        if a.cmd == "version":
            print(next_dev_version(current_version(sha=a.sha), a.date))
        elif a.cmd == "patch":
            patch_version(a.version)
        elif a.cmd == "legs":
            print(json.dumps(legs(a.macos)))
        elif a.cmd == "ci-green":
            runs = [json.loads(line) for line in sys.stdin if line.strip()]
            ok, problems = ci_green(runs)
            for line in problems:
                print(line)
            return 0 if ok else 1
        elif a.cmd == "notes":
            tag = a.since_tag or last_release_tag(a.sha)
            sys.stdout.write(notes(a.version, a.sha, a.date, a.repo, tag, git_commits(a.sha, tag)))
        elif a.cmd == "prune":
            versions = [json.loads(line) for line in sys.stdin if line.strip()]
            for i in prune_ids(versions, a.today, a.days):
                print(i)
    except (ValueError, subprocess.CalledProcessError) as e:
        print(f"nightly.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
