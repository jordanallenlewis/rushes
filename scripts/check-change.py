#!/usr/bin/env python3
"""Choose fast tests for a Rushes change using the current checkout's imports and file references."""

from __future__ import annotations

import argparse
import ast
import gc
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = "src/rushes/"
EXCLUDED = ["e2e", "smoke", "budget"]
FAST = " and ".join(f"not {marker}" for marker in EXCLUDED)
DATA_MODULES = {
    "components/registry.yaml": "rushes.deps",
    "src/rushes/data/schema/event.schema.json": "rushes.events",
}
DIRECT_LIMIT = 16
INDIRECT_LIMIT = 5

# Runtime registration, generated tables and directory-wide checks have no literal import edge.
# Prefixes end in /, all other inputs are exact paths.
CONTRACTS = {
    (
        "src/rushes/stages/",
        "src/rushes/pipeline.py",
        "src/rushes/cache.py",
        "src/rushes/schema.py",
        "src/rushes/profiles.py",
        "src/rushes/data/profiles/",
    ): {
        "tests/test_cache.py": "stage cache keys",
        "tests/test_stage_graph.py": "declared stage dependencies",
        "tests/test_signoff.py": "sign-off key cascade",
        "tests/test_contract.py": "CLI contract and stage fingerprints",
    },
    ("src/rushes/stages/render.py", "src/rushes/stages/shorts.py", "src/rushes/pipeline.py"): {
        "tests/test_fixwave.py": "declared encoder reads",
    },
    ("src/rushes/schema.py", "src/rushes/profiles.py", "src/rushes/data/profiles/"): {
        "tests/test_profiles.py": "profile schema and reference sync",
        "tests/test_ui_mock_keys.py": "UI keys and profile questions",
    },
    ("src/rushes/data/schema/artifacts/",): {"tests/test_artifacts.py": "artifact schemas"},
    ("src/rushes/cli.py", "src/rushes/contract.py"): {"tests/test_contract.py": "CLI contract"},
    ("src/rushes/stages/audio.py", "src/rushes/stages/cut.py", "src/rushes/stages/thumbnails.py", "src/rushes/privacy.py"): {
        "tests/test_declared_reads.py": "prohibited media reads",
    },
    ("skills/",): {"tests/test_deps.py": "vendored skill registry"},
}


def changed_files(root, base):
    def git(*args):
        data = subprocess.check_output(["git", *args], cwd=root)
        return {os.fsdecode(name) for name in data.split(b"\0") if name}

    # Include both sides of renames and compare the working tree directly (index included).
    return git("diff", "--name-only", "--no-renames", "--merge-base", "-z", base, "--") | git(
        "ls-files", "--others", "--exclude-standard", "-z"
    )


def module(path):
    return path.removeprefix("src/").removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def imports(tree, path, modules):
    """Visit statement suites (including lazy imports), skipping large expression trees."""
    package = path.removeprefix("src/").split("/")[:-1]
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            parts = package[: len(package) - node.level + 1] if node.level else []
            if node.module:
                parts.append(node.module)
            parent = ".".join(parts)
            for alias in node.names:
                child = parent + "." + alias.name
                yield child if child in modules else parent
        else:
            stack.extend(
                child for child in ast.iter_child_nodes(node) if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case))
            )


def slow_module(tree):
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            return any(isinstance(n, ast.Attribute) and n.attr in EXCLUDED for n in ast.walk(node.value))
    return False


def index(root, changed):
    files = {file.relative_to(root).as_posix(): file for folder in (SRC, "tests") for file in (root / folder).rglob("*.py")}
    modules = {module(path) for path in files} | changed  # include deleted modules
    reverse = defaultdict(Counter)
    tests = {}
    counts = Counter()
    for path, file in files.items():
        source = file.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, path)
        name = module(path)
        for dep in imports(tree, path, modules):
            reverse[dep][name] += 1
            if dep.startswith("rushes"):
                counts[name] += 1
        if path.startswith("tests/") and file.name.startswith("test_") and not slow_module(tree):
            tests[name] = (path, source)
    return reverse, tests, counts


def references(paths, tests, reverse):
    """Match filenames, Path / 'parts', scripts imported by stem, and directory scans."""
    for path in sorted(paths):
        file = Path(path)
        if path.endswith(".py") and path.startswith((SRC, "tests/")):
            if module(path) in tests:
                yield path, "changed test"
            continue
        # Distinguish generated artifacts from their schema files with the same basename.
        schema = path.startswith(SRC + "data/schema/artifacts/")
        filename = re.compile(r"(?<![\w.-])" + re.escape(file.name) + r"(?![\w.-])")
        for name, (test, source) in tests.items():
            # Bare document names also occur in unrelated fixtures. Look for a repository read.
            if file.parent == Path(".") and file.suffix == ".md":
                if file.name in source and any(
                    file.name in line and ("ROOT" in line or ".read_" in line or "open(" in line) for line in source.splitlines()
                ):
                    yield test, f"reads {file.name}"
                continue
            if path.startswith("scripts/") and (
                name in reverse[file.stem] or name in reverse[module(path)] or f'"{file.stem}"' in source
            ):
                yield test, f"loads {file.stem}"
            elif path in source or (file.name in source and filename.search(source) and (not schema or "SCHEMA_DIR" in source)):
                yield test, f"mentions {file.name}"
            elif (
                path.startswith((".github/workflows/", "docs/components/"))
                and f'"{file.parent.name}"' in source
                and ('").glob(' in source or ".iterdir(" in source)
            ):
                yield test, f"checks {file.parent.name}"


def select(root, paths):
    changed = {module(p) for p in paths if p.endswith(".py") and p.startswith((SRC, "tests/"))}
    changed.update(DATA_MODULES[p] for p in paths if p in DATA_MODULES)
    scripts = {module(p) for p in paths if p.startswith("scripts/") and p.endswith(".py")}
    reverse, tests, counts = index(root, changed | scripts)
    available = {test for test, _ in tests.values()}
    pinned = dict(references(paths, tests, reverse))
    for triggers, guards in CONTRACTS.items():
        if any(p.startswith(t) if t.endswith("/") else p == t for t in triggers for p in paths):
            pinned.update({test: why for test, why in guards.items() if test in available})

    chosen, omitted = importers(changed, reverse, tests, counts, pinned)
    chosen.update(sorted(pinned.items()))
    full = any(p == SRC + "pipeline.py" or p.startswith((SRC + "stages/", SRC + "render/")) for p in paths)
    return {"tests": chosen, "omitted": omitted, "excluded": EXCLUDED, "full_ci": full}


def importers(changed, reverse, tests, counts, pinned):
    # Multi-source BFS. Keep all shortest predecessors so a focused import beats a ubiquitous one.
    distance = dict.fromkeys(changed, 0)
    via = defaultdict(set)
    queue = deque(sorted(changed))
    while queue:
        dep = queue.popleft()
        depth = distance[dep] + 1
        for user in reverse[dep]:
            if user not in distance:
                distance[user] = depth
                queue.append(user)
            if distance[user] == depth:
                via[user].add(dep)

    ranked = []
    for name, (test, _) in tests.items():
        if name not in via or test in pinned:
            continue
        # Prefer matching test names and repeated imports, discounted by how widely a module is used.
        stem = Path(test).stem.removeprefix("test_")
        scores = {}
        for dep in sorted(via[name]):
            leaf = dep.split(".")[-1]
            match = stem in (leaf, "_".join(dep.split(".")[-2:])) or stem.startswith(leaf + "_")
            scores[dep] = (match, (reverse[dep][name] / len(reverse[dep])) ** 0.5)
        dep = max(scores, key=scores.get)
        score = sum(s for _, s in scores.values()) / max(1, counts[name]) ** 0.5
        ranked.append((distance[name], not scores[dep][0], -score, test, dep))
    chosen = {}
    omitted = {"direct": 0, "indirect": 0}
    # Give broader changes three more direct slots per module, up to 40 in total.
    remaining = {"direct": DIRECT_LIMIT + min(24, max(0, len(changed) - 1) * 3), "indirect": INDIRECT_LIMIT}
    for depth, _, _, test, dep in sorted(ranked):
        kind = "direct" if depth == 1 else "indirect"
        if remaining[kind]:
            chosen[test] = f"imports {dep}" if depth == 1 else f"via {dep} ({depth} hops)"
            remaining[kind] -= 1
        else:
            omitted[kind] += 1
    return chosen, omitted


def explicit_path(arg):
    # Allow both caller-relative and repository-relative paths, even for deleted files.
    path = Path(arg).resolve()
    if not path.is_relative_to(ROOT) or (not path.exists() and ((ROOT / arg).exists() or not path.parent.exists())):
        path = (ROOT / arg).resolve()
    return path.relative_to(ROOT).as_posix()


def pytest_args(extra):
    # pytest applies only the last -m. Keep the fast tier when narrowing by marker.
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-m")
    args, rest = parser.parse_known_args(extra)
    return ["-m", f"{FAST} and ({args.m})" if args.m else FAST, *rest]


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, epilog="Pass pytest arguments after --.")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--list", action="store_true", help="only show the selection")
    parser.add_argument("--json", action="store_true", help="write JSON to stdout and pytest output to stderr")
    parser.add_argument("paths", nargs="*", help="explicit paths instead of Git changes")
    split = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_intermixed_args(argv[:split])
    try:
        paths = {explicit_path(arg) for arg in args.paths} if args.paths else changed_files(ROOT, args.base)
        result = select(ROOT, paths)
    except (OSError, ValueError, SyntaxError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))

    tests = result["tests"]
    if args.json:
        print(json.dumps(result), flush=True)
    else:
        for test, reason in tests.items():
            print(f"{test}  {reason}")
        print(f"Selected {len(tests)} test {'file' if len(tests) == 1 else 'files'}", flush=True)
    status = 0
    if tests and not args.list:
        cmd = [sys.executable, "-m", "pytest", *tests, *pytest_args(argv[split + 1 :])]
        status = subprocess.run(cmd, cwd=ROOT, stdout=sys.stderr if args.json else None).returncode
    if not args.json:
        for kind, count in result["omitted"].items():
            if count:
                print(f"{count} more import it {kind}ly: CI runs them")
        print("Excluded e2e, smoke and budget tests.")
        if result["full_ci"]:
            print("Request the full-ci label before review.")
    return status


if __name__ == "__main__":
    # Each file's AST is acyclic and released as we go. Avoid tracing it during this short-lived scan.
    gc.disable()
    sys.exit(main(sys.argv[1:]))
