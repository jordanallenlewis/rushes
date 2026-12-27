"""Keep pipeline rules and their test references discoverable in the source."""

import ast
import re
import sys
from pathlib import Path

from rushes.pipeline import load_stages

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "rushes"
REFERENCE = re.compile(r'Test:[ \t]+([^\s"]+::[^\s"]+)')  # closing quotes are not part of the name


def test_invariant_references_exist():
    parsed = {}
    for source in SOURCE.rglob("*.py"):
        for ref in REFERENCE.findall(source.read_text(encoding="utf-8")):
            path, *names = ref.split("::")
            target = ROOT / path
            message = f"{source.relative_to(ROOT)} references {ref}"
            assert target.is_file(), message
            if target not in parsed:
                parsed[target] = ast.parse(target.read_text(encoding="utf-8"), filename=path)
            body = parsed[target].body
            if len(names) == 2:
                cls = next((n for n in body if isinstance(n, ast.ClassDef) and n.name == names[0]), None)
                assert cls is not None, message
                body = cls.body
            assert len(names) in (1, 2) and any(
                isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == names[-1] for n in body
            ), message


def test_registered_stages_document_invariants():
    for stage in load_stages().values():
        doc = sys.modules[stage.module].__doc__ or ""
        block = doc.partition("\nInvariants:\n")[2]
        assert block.startswith("- ") and REFERENCE.search(block), stage.module
