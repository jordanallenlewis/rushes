"""Every name a module takes from another module of Rushes exists there, also in the imports inside functions, which fail only
once somebody presses the button (0.4.7.1: the check results of a video with a storyboard)."""

from __future__ import annotations

import ast
from functools import cache
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


@cache
def _file(module: str) -> Path | None:
    base = SRC.joinpath(*module.split("."))
    return next((p for p in (base / "__init__.py", base.with_suffix(".py")) if p.is_file()), None)


@cache
def _names(module: str) -> set[str] | None:
    """What a module defines at its top level; nothing when it makes names as it goes."""
    names: set[str] = set()
    todo = list(ast.parse((_file(module) or Path()).read_text(encoding="utf-8")).body)
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == "__getattr__":
                return None
            names.add(node.name)
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any(a.name == "*" for a in node.names):
                return None
            names |= {a.asname or a.name.split(".")[0] for a in node.names}
        names |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        todo += [n for n in ast.iter_child_nodes(node) if isinstance(n, (ast.stmt, ast.ExceptHandler, ast.match_case))]
    return names


def missing(path: Path, package: list[str], tree: ast.AST) -> list[str]:
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        base = package[: len(package) - node.level + 1] if node.level else []
        module = ".".join([*base, *([node.module] if node.module else [])])
        if module.split(".")[0] != "rushes":
            continue
        if _file(module) is None:
            if not SRC.joinpath(*module.split(".")).is_dir():
                out.append(f"{path.name}:{node.lineno}: no module {module}")
            continue
        names = _names(module)
        out += [
            f"{path.name}:{node.lineno}: {module} has no {a.name}"
            for a in node.names
            if names is not None
            and a.name != "*"
            and a.name not in names
            and _file(f"{module}.{a.name}") is None
            and not SRC.joinpath(*module.split("."), a.name).is_dir()
        ]
    return out


def test_every_import_between_the_modules_names_something_that_is_there():
    files = sorted((SRC / "rushes").rglob("*.py"))
    assert len(files) > 100
    bad = []
    for p in files:
        package = list(p.relative_to(SRC).parent.parts)
        bad += missing(p, package, ast.parse(p.read_text(encoding="utf-8")))
    assert bad == []


def test_a_wrong_name_inside_a_function_is_found():
    tree = ast.parse("def f():\n    from ..profiles import load, profile_dirs\n")
    assert missing(Path("app.py"), ["rushes", "serve"], tree) == ["app.py:2: rushes.profiles has no profile_dirs"]


def test_the_studio_asks_for_the_steps_instead_of_expecting_them():
    """``REGISTRY`` is empty until ``load_stages`` ran, and a studio that was just started has run nothing."""
    used = [p.name for p in (SRC / "rushes/serve").rglob("*.py") if "REGISTRY" in p.read_text(encoding="utf-8")]
    assert used == []
