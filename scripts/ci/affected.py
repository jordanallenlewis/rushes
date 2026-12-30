#!/usr/bin/env python3
"""What a pull request can leave out of CI, because nothing it changes can reach it (stdlib only).

    python3 scripts/ci/affected.py tests      # the Python tests: a file list or all units
    python3 scripts/ci/affected.py ui         # the browser studio's jobs: run=true or run=false
    python3 scripts/ci/affected.py installer  # the desktop core's tests and the Windows installer
    python3 scripts/ci/affected.py newest     # the suite with every dependency's newest release: only=all, or only=rest

The answer goes to $GITHUB_OUTPUT, the reason to the log and the job's summary.

- ``ui``: the job checks out UI_INPUTS and nothing else, on every run. A file it does not list is not there, so no
  change to it can matter; a test that starts to need one fails until the file is listed here and in ci.yml.
- ``tests``: build the reverse import graph from this checkout, including test helpers. No stored map can go stale.
  Include every test that can reach a changed module and every changed test. For OUTSIDE add tests/outside.py's READERS.
  Every run of the suite watches what each test opens, lists and looks up, and fails a test that reads OUTSIDE from a
  file that is not a reader.

- ``installer``: the engine and the studio are one closed file in the installer (rushes-*.whl). What is tested there is
  that it is put in place, updated and removed; that this commit's engine starts and shows its studio is the job `app`,
  which every change to them runs.
- ``newest``: the rest is every test outside the unit tier: the real transcriptions, the edits, the smoke
  tests and the budgets. The units are left
  out, and only while the choice of releases (pyproject.toml, uv.lock) is what it was. This one is a judgement, not a
  proof: a unit test that fails with a newer release and this very change is found on main or at night.

Everything runs on main, by hand, at night, and whenever this is in doubt: no merge commit to compare, no changed file,
git fails. A pull request that runs the full tier of ci.yml (the label ``full-ci``) leaves out nothing there.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# A name that ends in / is a folder, any other an exact file.
UI_INPUTS = (
    ".gitattributes",  # how git writes the others: it reads it from the commit, also where it is not checked out
    ".github/",
    "desktop/",
    "docs/assets/thumbs-target/nasa-2-degrees/plate.jpg",
    "docs/assets/thumbs-target/nasa-2-degrees/subject-alpha.png",
    "docs/assets/thumbs-target/nasa-2-degrees/subject.jpg",
    "docs/assets/thumbs-target/nasa-ice-age/plate.jpg",
    "docs/design/GLOSSARY.md",
    "examples/example-interview/setup.json",
    "examples/example-interview/setup.mp4",
    "examples/sample-take/",
    "scripts/ci/",
    "scripts/licence_check_js.mjs",
    "src/rushes/pipeline.py",
    "src/rushes/data/fonts/AbrilFatface-Regular.ttf",
    "src/rushes/data/fonts/Anton-Regular.ttf",
    "src/rushes/data/fonts/instrument-serif/InstrumentSerif-Regular.ttf",
    "src/rushes/data/plugin-samples/",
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


def decide(part: str, files: list[str] | None, env: dict[str, str], root: Path = ROOT) -> tuple[str, str]:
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
    for path in files:
        if not within(path, OUTSIDE) and not (path.startswith(("src/rushes/", "tests/")) and path.endswith(".py")):
            return everything, f"unknown or shared input {path!r}"
        if Path(path).name == "conftest.py":
            return everything, "shared pytest configuration changed"
    chosen, why = test_plan(files, root)
    # Only simple, space-free relative paths may cross into workflow outputs.
    if any(not re.fullmatch(r"tests/[\w./-]+\.py", p, re.ASCII) for p in chosen):
        return everything, "unusable test paths"
    return ("files=" + " ".join(chosen) if chosen else everything), why


def module(path: str) -> str:
    return path.removeprefix("src/").removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def dependencies(path: str, source: str) -> set[str]:
    """Include nested imports, package initializers, literal dynamic imports and Rushes' runtime entry points."""
    package = module(path) if path.endswith("/__init__.py") else module(path).rpartition(".")[0]
    deps = {package}
    # The CLI and subprocesses may run modules by name. Keep these edges for tests and their helpers.
    is_test = path.startswith("tests/")
    for node in ast.walk(ast.parse(source, path)):
        if isinstance(node, ast.Import):
            deps.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            deps.add(base)
            deps.update(f"{base}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # Registry entries, monkeypatch targets and commands run in another interpreter.
            if node.value.startswith(("rushes.", "tests.")):
                deps.add(node.value)
            if is_test and (node.value == "rushes" or "rushes " in node.value):
                deps.add("rushes.cli")
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "import_module" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                deps.add(importlib.util.resolve_name(arg.value, package))
    # The outside watcher names src only to classify paths opened by other tests.
    if (
        is_test
        and path != "tests/outside.py"
        and any(x in source for x in ("src/rushes", '"src"', "'src'", "import_module(", "walk_packages("))
    ):
        deps.add("*source*")  # checks that inspect the package on disk
    return deps


def select(files: list[str], graph: dict[str, set[str]], readers: set[str]) -> tuple[list[str], str]:
    """Empty selection means run all. Never cap the reverse transitive closure."""
    tests = {p for p in graph if p.startswith("tests/") and (Path(p).name.startswith("test_") or p.endswith("_test.py"))}
    selected = set()
    modules = {module(p): p for p in graph}
    if len(modules) != len(graph):
        return [], "ambiguous module names"
    reverse = defaultdict(set)
    for path, deps in graph.items():
        for name in deps:
            if name == "*source*":
                reverse[name].add(path)
            while name:
                if name in modules:
                    reverse[modules[name]].add(path)
                name = name.rpartition(".")[0]
        # The pipeline loads stages by name, including when called through the CLI.
        if path.startswith("src/rushes/stages/"):
            reverse[path].add("src/rushes/pipeline.py")

    def importers(path):
        seen = set()
        todo = [path]
        while todo:
            here = todo.pop()
            if here not in seen:
                seen.add(here)
                todo.extend(reverse[here])
        # Pytest runs conftest for every file below it, including its autouse fixtures.
        reached = tests & seen
        for helper in seen:
            if helper.endswith("/conftest.py"):
                reached.update(t for t in tests if t.startswith(helper.removesuffix("conftest.py")))
        return reached

    for path in files:
        if within(path, OUTSIDE):
            if not readers or not readers <= tests:
                return [], "the outside reader list is missing or stale"
            selected.update(readers)
            continue
        if path not in tests and not (path.startswith("src/rushes/") and path in graph):
            return [], f"unknown, removed or shared input {path!r}"
        reached = importers(path)
        if not reached:
            return [], f"no known tests for {path!r}"
        selected.update(reached)
    if any(p.startswith("src/") for p in files):
        # Include users of test helpers that inspect the source tree too.
        selected.update(importers("*source*"))
    # This check reads source and the test definitions cited in its invariant blocks.
    if any(p in graph for p in files):
        selected.update(tests & {"tests/test_invariants_documented.py"})
    if not selected:
        return [], "no usable test list"
    if selected == tests:
        return [], "the change reaches all tests through shared imports or fixtures"
    return sorted(selected), f"changed tests, transitive importers and file readers ({len(selected)}/{len(tests)} files)"


def import_graph(root: Path) -> dict[str, set[str]]:
    graph = {}
    for folder in ("src/rushes", "tests"):
        for path in sorted((root / folder).rglob("*.py")):
            name = path.relative_to(root).as_posix()
            graph[name] = dependencies(name, path.read_text(encoding="utf-8-sig"))
    return graph


def test_plan(files: list[str], root: Path) -> tuple[list[str], str]:
    try:
        from tests.outside import READERS

        if all(within(p, OUTSIDE) for p in files):
            if READERS and all((root / p).is_file() for p in READERS):
                return sorted(READERS), "only documented outside inputs changed, running all their readers"
            return [], "the outside reader list is missing or stale"
        return select(files, import_graph(root), set(READERS))
    except (OSError, UnicodeError, ImportError, SyntaxError, ValueError, RecursionError) as exc:
        return [], f"cannot build the import graph: {exc!r}"


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("tests", *JOBS):
        sys.exit(__doc__)
    sys.path.insert(0, str(ROOT))
    line, why = decide(argv[0], changed(), dict(os.environ))
    if argv[0] == "tests":
        # A single runner fits the outside readers. Larger closures keep the time-balanced split.
        chosen = line.removeprefix("files=").split() if line.startswith("files=") else []
        slices = 1 if chosen and len(chosen) <= 120 else 3
        line += f"\nslices={slices}"
    why = why.encode("ascii", "backslashreplace").decode()  # a file name can hold what this computer cannot print
    print(f"{line}: {why}")
    for name, text in (("GITHUB_OUTPUT", line), ("GITHUB_STEP_SUMMARY", f"{argv[0]}: {why}")):
        if os.environ.get(name):
            with open(os.environ[name], "a", encoding="utf-8") as f:
                f.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
