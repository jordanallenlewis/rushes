"""Windows refuses to replace or remove a file that anything still has open. The program goes through the helpers that wait
for that (rushes.cache, rushes.folders, rushes.util); this reads its source, so that a new place cannot forget them."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import rushes

SOURCE = Path(rushes.__file__).parent

# Where a file is moved without waiting, and why that is right.
MOVES = {
    "cache.py": "the helpers themselves",
    "folders.py": "the helpers themselves",
    "util.py": "put_in_place, which waits and swaps",
    "cards.py": "sockets, and a capture that only Linux makes",
    "cards_resolver.py": "for the capture that only Linux makes",
    "cards_supervisor.py": "for the capture that only Linux makes",
    "models.py": "a download that goes on where it stopped: what arrived is kept",
}


def _files() -> Iterator[tuple[str, ast.Module]]:
    for f in sorted(SOURCE.rglob("*.py")):
        name = f.relative_to(SOURCE).as_posix()
        if not name.startswith("vendor/"):
            yield name, ast.parse(f.read_text(encoding="utf-8"))


def _blocks(tree: ast.AST) -> Iterator[list[ast.stmt]]:
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            if isinstance(block := getattr(node, field, None), list):
                yield block


def moves(tree: ast.Module) -> list[int]:
    """Lines that rename or replace a file by themselves. With a folder's descriptor (``src_dir_fd``) it is not Windows."""
    found = []
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
        given = {k.arg for k in call.keywords}
        if ast.unparse(call.func) in ("os.replace", "os.rename", "shutil.move"):
            found += [] if "src_dir_fd" in given else [call.lineno]
        elif call.func.attr in ("replace", "rename") and len(call.args) == 1 and not given:  # Path's; text takes two
            found.append(call.lineno)
    return found


def bare_removals(tree: ast.Module) -> list[int]:
    """Lines that remove a file right after its program was ended: the program may hold it for a moment, and the refusal
    would then stand in the place of the error that is to be told."""
    found = []
    for block in _blocks(tree):
        ended = False
        for s in block:
            text = ast.unparse(s) if isinstance(s, ast.Expr) else ""
            if ended and ".unlink(" in text:
                found.append(s.lineno)
            ended = ended or text.endswith((".abort()", ".kill()"))
    return found


def one_name_for_a_closed_pipe(tree: ast.Module) -> list[int]:
    """Lines that catch only ``BrokenPipeError``: Windows calls a pipe whose reader has ended an invalid argument too."""
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.ExceptHandler) and n.type is not None and ast.unparse(n.type) == "BrokenPipeError"
    ]


def hopeful_folders(tree: ast.Module) -> list[int]:
    """Lines that make a folder anew after a removal that may have left it there without a word."""
    found = []
    for block in _blocks(tree):
        for s, after in zip(block, block[1:]):
            if isinstance(s, ast.Expr) and isinstance(s.value, ast.Call) and ast.unparse(s.value.func) == "shutil.rmtree":
                quiet = any(k.arg == "ignore_errors" for k in s.value.keywords)
                made = ast.unparse(after)
                if quiet and made.startswith(f"{ast.unparse(s.value.args[0])}.mkdir(") and "exist_ok=True" not in made:
                    found.append(after.lineno)
    return found


def test_a_file_is_moved_by_the_helpers_that_wait():
    found = {name: lines for name, tree in _files() if (lines := moves(tree))}
    assert set(found) <= set(MOVES), "use rushes.cache.replace_shared or rushes.util.put_in_place"


def test_what_an_ended_program_wrote_is_removed_with_patience():
    assert not {name: lines for name, tree in _files() if (lines := bare_removals(tree))}, "use rushes.cache.discard"


def test_a_pipe_whose_reader_has_ended_is_known_by_both_names():
    found = {name: lines for name, tree in _files() if (lines := one_name_for_a_closed_pipe(tree))}
    assert not found, "use rushes.util.pipe_ended"


def test_a_folder_that_could_not_go_is_no_surprise():
    found = {name: lines for name, tree in _files() if (lines := hopeful_folders(tree))}
    assert not found, "use rushes.folders.remove_folder, or exist_ok where old files do no harm"


def test_the_reader_of_the_source_sees_what_it_looks_for():
    bad = ast.parse(
        "import os, shutil\ndef f(a, b, p, d):\n    os.replace(a, b)\n    a.rename(b)\n    'x'.replace('a', 'b')\n"
        "    os.rename(a, b, src_dir_fd=1, dst_dir_fd=1)\n"
        "    try:\n        pass\n    except BaseException:\n        p.abort()\n        a.unlink(missing_ok=True)\n        raise\n"
        "    shutil.rmtree(d, ignore_errors=True)\n    d.mkdir(parents=True)\n"
        "    try:\n        p.write(a)\n    except BrokenPipeError:\n        pass\n"
    )
    assert (moves(bad), bare_removals(bad), hopeful_folders(bad)) == ([3, 4], [11], [14])
    assert one_name_for_a_closed_pipe(bad) == [17]
