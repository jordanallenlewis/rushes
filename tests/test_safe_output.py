"""Every EDL an output is built from goes through the scan, like the master's (rushes.safe_output)."""

from __future__ import annotations

import ast
from pathlib import Path

import rushes
from rushes.safe_output import blur_lines
from rushes.timeline import Piece

SRC = Path(rushes.__file__).parent
ALLOWED = {"stages/cut.py", "stages/scan.py", "safe_output.py"}


def test_only_the_cut_the_scan_and_safe_output_build_an_edl():
    """A derived output (compare proxies, previews, exports) that builds its own EDL skips the scan's drops and
    redaction. Build it with rushes.safe_output.safe_edl instead."""
    bad = []
    for f in SRC.rglob("*.py"):
        rel = f.relative_to(SRC).as_posix()
        if rel in ALLOWED:
            continue
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"), str(f))):
            name = None
            if isinstance(node, ast.Call):
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            elif isinstance(node, ast.ImportFrom):
                name = "build_edl" if any(a.name == "build_edl" for a in node.names) else None
            if name == "build_edl":
                bad.append(f"{rel}:{node.lineno}")
    assert not bad, f"build the EDL with rushes.safe_output.safe_edl: {bad}"


def test_blur_lines_cover_the_box_in_piece_time_with_a_frame_of_margin():
    p = Piece("main", 10.0, 20.0, 5.0, 15.0, 150, 450)
    box = {"rush": "main", "t0": 7.0, "t1": 9.0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}
    lines = blur_lines([box, {**box, "t0": 20.0, "t1": 21.0}, {**box, "rush": "cam"}], p, 320, 180, 25.0, "0:v", "o")
    assert len(lines) == 3 and "between(t,1.9600,4.0400)" in lines[-1] and lines[-1].endswith("[o]")
    assert blur_lines([{**box, "t0": 0.0, "t1": 5.0}], p, 320, 180, 25.0, "0:v", "o") == []  # ends where the piece starts
