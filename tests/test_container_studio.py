"""The studio in the container image is built from copied folders, so every file it imports from elsewhere has to be copied."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMPORT = re.compile(r"""['"]((?:\.\./){3,}[^'"?]+)""")


def outside(folder: Path) -> set[str]:
    """Files outside ui/ that the studio's sources import, as paths from the repository root."""
    found = set()
    for source in folder.rglob("*"):
        if source.suffix in {".svelte", ".ts", ".css"} and not source.name.endswith(".test.ts"):
            for path in IMPORT.findall(source.read_text(encoding="utf-8")):
                target = (source.parent / path).resolve()
                if target.is_relative_to(ROOT) and not target.is_relative_to(ROOT / "ui"):
                    found.add(target.relative_to(ROOT).as_posix())
    return found


def test_the_container_copies_every_file_the_studio_imports_from_outside():
    needed = outside(ROOT / "ui" / "src")
    assert "examples/example-interview/setup.json" in needed  # the search itself works
    stage = (ROOT / "Dockerfile").read_text(encoding="utf-8").split(" AS ui\n")[1].split("\nFROM ")[0]
    copied = re.findall(r"^COPY (?!--)(\S+)/ /src/", stage, re.M)
    allowed = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for path in sorted(needed):
        assert any(path.startswith(folder + "/") for folder in copied), f"the Dockerfile's ui stage does not copy {path}"
        if path.split("/")[0] in allowed:
            assert f"!{path}" in allowed, f".dockerignore leaves out {path}"
