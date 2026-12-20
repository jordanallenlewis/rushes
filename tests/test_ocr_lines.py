"""OCR lines that are read together (#474): only a line that wraps onto the next is joined with it, so two table
cells side by side never make one false hit, and a hit that does cross a wrap gets the box of the lines it is on."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from PIL import Image

from rushes.pipeline import StageFailed
from rushes.stages import scan as scan_mod

from .test_redact import ff, make_scan_inputs

W, H = 1280, 720
ARGS = (True, True, None)  # secrets, pii, words


def quad(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0 * W, y0 * H], [x1 * W, y0 * H], [x1 * W, y1 * H], [x0 * W, y1 * H]]


class LinesOCR:
    def __init__(self, lines: list[tuple[str, list]]):
        self.lines = lines

    def __call__(self, path: str):
        return SimpleNamespace(txts=[t for t, _ in self.lines], boxes=[b for _, b in self.lines])


@pytest.fixture
def frame(tmp_path):
    f = tmp_path / "f.png"
    Image.new("RGB", (W, H)).save(f)
    return f


# a table: a row ID beside a date, two rows (read row by row, cell by cell, as RapidOCR orders them)
TABLE = [
    ("104213", quad(0.05, 0.20, 0.15, 0.24)),
    ("2024-03-15", quad(0.30, 0.20, 0.45, 0.24)),
    ("104214", quad(0.05, 0.26, 0.15, 0.30)),
    ("2024-03-16", quad(0.30, 0.26, 0.45, 0.30)),
]


def test_table_cells_side_by_side_are_not_one_phone_number(frame):
    assert any(h["rule"] == "phone" for h in scan_mod.scan_text("104213 2024-03-15"))  # what the old join read
    hits = scan_mod._ocr_hits(LinesOCR(TABLE), frame, 1.0, "main", ARGS, (0.0, 2.0))
    assert hits == []


def test_a_number_wrapped_onto_the_next_line_is_found_and_boxed(frame):
    lines = [("call me on +1 415", quad(0.10, 0.50, 0.40, 0.54)), ("555 0199 tomorrow", quad(0.10, 0.55, 0.35, 0.59))]
    hits = scan_mod._ocr_hits(LinesOCR(lines), frame, 1.0, "main", ARGS, (0.0, 2.0))
    assert [h["rule"] for h in hits] == ["phone"]
    box = hits[0]["box"]  # the union of the two lines: what the render blurs
    assert box["x"] == pytest.approx(0.10) and box["y"] == pytest.approx(0.50)
    assert box["x"] + box["w"] == pytest.approx(0.40) and box["y"] + box["h"] == pytest.approx(0.59)
    assert hits[0]["span"] == [0.0, 2.0]


def test_lines_without_boxes_are_still_read_together(frame):
    """No geometry, no way to tell a wrap from a neighbour: every line is joined, as before (never a missed hit)."""
    eng = lambda _p: SimpleNamespace(txts=["call me on +1 415", "555 0199"], boxes=None)  # noqa: E731
    hits = scan_mod._ocr_hits(eng, frame, 1.0, "main", ARGS, (0.0, 2.0))
    assert [h["rule"] for h in hits] == ["phone"] and "box" not in hits[0]


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="needs ffmpeg")
def test_a_table_on_screen_does_not_fail_the_run(ctx_factory, monkeypatch, tmp_path):
    """The reported case: on_hit = "fail", PII on, a table of row IDs and dates on screen."""
    ctx = ctx_factory(**{"scan.ocr": True, "scan.pii": True, "scan.redact": True, "scan.on_hit": "fail"})
    src = tmp_path / "main.mkv"
    ff("-f", "lavfi", "-i", "color=c=gray:s=640x360:r=30:d=3", "-c:v", "ffv1", src)
    make_scan_inputs(ctx, src=str(src))
    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: LinesOCR(TABLE))
    scan_mod.scan(ctx)  # no StageFailed
    wrapped = [("+1 415", quad(0.10, 0.50, 0.40, 0.54)), ("555 0199", quad(0.10, 0.55, 0.35, 0.59))]
    monkeypatch.setattr(scan_mod, "_ocr_engine", lambda: LinesOCR(wrapped))
    scan_mod.scan(ctx)  # a real number across a wrap is boxed, so blurred rather than a failure
    ctx.profile.values["scan.redact"] = False
    with pytest.raises(StageFailed):
        scan_mod.scan(ctx)


def test_the_master_reread_reads_lines_the_same_way(frame):
    """QA's privacy_reocr reads the master with the same rule: the table passes, a wrapped number is still read."""
    from rushes.stages.qa import reocr_hits

    assert reocr_hits(LinesOCR(TABLE), [(0.0, frame)], ARGS, set()) == []
    wrapped = [("+1 415", quad(0.10, 0.50, 0.40, 0.54)), ("555 0199", quad(0.10, 0.55, 0.35, 0.59))]
    assert [h["rule"] for h in reocr_hits(LinesOCR(wrapped), [(0.0, frame)], ARGS, set())] == ["phone"]
