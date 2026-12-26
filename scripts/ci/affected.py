#!/usr/bin/env python3
"""What a pull request can leave out of CI, because nothing it changes can reach it (stdlib only).

    python3 scripts/ci/affected.py tests      # the Python tests: only=all, or only=readers
    python3 scripts/ci/affected.py ui         # the browser studio's jobs: run=true or run=false
    python3 scripts/ci/affected.py installer  # the desktop core's tests and the Windows installer
    python3 scripts/ci/affected.py newest     # the suite with every dependency's newest release: only=all, or only=rest

The answer goes to $GITHUB_OUTPUT, the reason to the log and the job's summary. ``tests`` and ``ui`` are held up by something
that fails when it stops being true, not by a list somebody has to remember:

- ``ui``: the job checks out UI_INPUTS and nothing else, on every run. A file it does not list is not there, so no
  change to it can matter; a test that starts to need one fails until the file is listed here and in ci.yml.
- ``tests``: a change that touches only OUTSIDE starts the test files of tests/outside.py (READERS), which read there.
  Every run of the suite watches what each test opens, lists and looks up, and fails a test that reads OUTSIDE from a
  file that is not a reader.

- ``installer``: the engine and the studio are one closed file in the installer (rushes-*.whl). What is tested there is
  that it is put in place, updated and removed; that this commit's engine starts and shows its studio is the job `app`,
  which every change to them runs.
- ``newest``: the rest is every test ci.yml does not run on a pull request: the real transcriptions, the edits, the smoke
  tests and the budgets. Only the unit tests, which ci.yml runs on the same commit with the locked releases, are left
  out, and only while the choice of releases (pyproject.toml, uv.lock) is what it was. This one is a judgement, not a
  proof: a unit test that fails with a newer release and this very change is found on main or at night.

Everything runs on main, by hand, at night, and whenever this is in doubt: no merge commit to compare, no changed file,
git fails. A pull request that runs the full tier of ci.yml (the label ``full-ci``) leaves out nothing there.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# A name that ends in / is a folder, any other an exact file.
UI_INPUTS = (
    ".gitattributes",  # how git writes the others: it reads it from the commit, also where it is not checked out
    ".github/",
    "desktop/",
    "docs/assets/thumbs-target/nasa-ice-age/plate.jpg",
    "docs/design/GLOSSARY.md",
    "examples/sample-take/",
    "scripts/ci/",
    "scripts/licence_check_js.mjs",
    "src/rushes/pipeline.py",
    "src/rushes/data/schema/profile.schema.json",
    "src/rushes/data/schema/artifacts/edit_log.json",
    "tests/data/",
    "tests/fixtures/",
    "ui/",
)
INSTALLER_INPUTS = (
    ".gitattributes",
    ".gitignore",  # the wheel leaves out what it names
    ".github/",
    "LICENSE",
    "desktop/",
    "docs/assets/brand/",
    "hatch_build.py",
    "pyproject.toml",
    "scripts/",
    "src/rushes/data/fonts/inter/",
    "src/rushes/folders.py",
    "uv.lock",
)
NEWEST_INPUTS = (".github/", "pyproject.toml", "scripts/ci/", "uv.lock")
JOBS = {
    "ui": (UI_INPUTS, "the studio's job"),
    "installer": (INSTALLER_INPUTS, "the installer"),
    "newest": (NEWEST_INPUTS, "the choice of dependencies"),
}
OUTSIDE = (
    "changelog.d/",
    "desktop/",
    "docs/",
    "site/",
    "ui/",
    "AGENTS.md",
    "CHANGELOG.md",
    "CITATION.cff",
    "CLAUDE.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "GOVERNANCE.md",
    "README.md",
    "ROADMAP.md",
    "SECURITY.md",
    "SUPPORT.md",
    "TRADEMARKS.md",
    "llms.txt",
)


def within(path: str, places: Iterable[str]) -> bool:
    """``path`` (from the repository's root, with /) is one of ``places`` or in one of their folders."""
    return any(path.startswith(p) if p.endswith("/") else path == p for p in places)


def changed(root: Path = ROOT) -> list[str] | None:
    """The files of this pull request: the merge commit GitHub made of it against the tip of the branch it goes to (its
    first parent). A renamed file counts under both names. None: there is no such commit to ask."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args], capture_output=True, check=True, encoding="utf-8", errors="surrogateescape"
        ).stdout

    try:
        git("rev-parse", "--verify", "--quiet", "HEAD^2")  # a merge commit
        return [
            f
            for f in git("diff", "--name-only", "--no-renames", "--ignore-submodules=none", "-z", "HEAD^1", "HEAD").split("\0")
            if f
        ]
    except (OSError, subprocess.CalledProcessError):
        return None


def decide(part: str, files: list[str] | None, env: dict[str, str]) -> tuple[str, str]:
    """``(output line, reason)`` for ``part``."""
    everything = "only=all" if part in ("tests", "newest") else "run=true"
    if env.get("GITHUB_EVENT_NAME") != "pull_request":
        return everything, "everything runs outside a pull request"
    if env.get("FULL_CI") == "true":
        return everything, "everything runs in the full tier"
    if not files:
        return everything, "the changed files are not known: everything runs"
    if part in JOBS:
        places, name = JOBS[part]
        hit = next((f for f in files if within(f, places)), None)
        less = "only=rest" if part == "newest" else "run=false"
        return (everything, f"{hit} is an input of {name}") if hit else (less, f"no input of {name} changed")
    hit = next((f for f in files if not within(f, OUTSIDE)), None)
    if hit:
        return everything, f"any test may read {hit}"
    return "only=readers", "only files changed that the tests in tests/outside.py read"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("tests", *JOBS):
        sys.exit(__doc__)
    line, why = decide(argv[0], changed(), dict(os.environ))
    why = why.encode("ascii", "backslashreplace").decode()  # a file name can hold what this computer cannot print
    print(f"{line}: {why}")
    for name, text in (("GITHUB_OUTPUT", line), ("GITHUB_STEP_SUMMARY", f"{argv[0]}: {why}")):
        if os.environ.get(name):
            with open(os.environ[name], "a", encoding="utf-8") as f:
                f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
