"""The privacy-applied cut and its redaction, for every output built beside the run (compare proxies, previews).

The master goes through the scan stage after the cut: sentences with a secret or personal datum are dropped
(``[scan] on_hit = "cut"``) or stop the run (``fail``), and the blur boxes of ``work/redact.json`` (OCR hits and the
manual ``redact`` boxes of edits.json) are mapped through the final EDL. An output that builds its own EDL must go
through the same step, or a dropped sentence comes back and a redacted region shows. This module is that step:

- ``safe_edl(sub)`` builds the cut in the sub-run ``sub`` and then runs the scan stage on it, exactly as the run
  does, and returns the EDL as the scan left it plus its redaction boxes, mapped through that EDL. ``fail`` stops it
  with the scan's message. Each variant is scanned on its own, so no variant depends on the run's scan being current.
- ``blur_lines`` blurs the boxes of one piece encoded on its own (the piece's output window), widened by one frame on
  each side so a rounding never shows a frame of what the box covers.

tests/test_safe_output.py checks that no other module builds an EDL outside the cut and scan stages.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import redact as redact_mod
from .artifacts import read_artifact
from .contract import RushesError

if TYPE_CHECKING:
    from .pipeline import Ctx
    from .timeline import Piece


def safe_edl(sub: Ctx, what: str = "this cut") -> tuple[dict, list[dict]]:
    """Build the cut in ``sub``, then scan it as the run does. Returns ``(edl, redaction boxes)``."""
    from .pipeline import StageFailed  # noqa: PLC0415
    from .stages.cut import build_edl  # noqa: PLC0415
    from .stages.scan import scan  # noqa: PLC0415

    build_edl(sub)
    try:
        scan(sub)
    except StageFailed as e:
        raise RushesError(
            "usage", f"{what}: {e}", fix=getattr(e, "fix", None) or "see work/scan.json of the run", stage="scan"
        ) from None
    report = read_artifact(sub.w("scan.json"), "scan")
    if report["review"] or "failed" in report["coverage"]["ocr"].values():
        raise RushesError(
            "usage",
            f"{what}: unresolved privacy hits or failed OCR coverage",
            fix="resolve the review hits or restore OCR coverage and re-run the scan",
            stage="scan",
        )
    return read_artifact(sub.w("edl.json"), "edl"), redact_mod.load(sub)


def blur_lines(boxes: list[dict], piece: Piece, sw: int, sh: int, fps: float, inp: str, out: str) -> list[str]:
    """Filtergraph lines ``[inp]`` -> ``[out]`` blurring every box that shows during ``piece`` (encoded alone, so its
    time starts at 0), on the ``sw`` x ``sh`` source frame. ``[]`` when none applies (the caller maps ``inp``)."""
    margin = 1.0 / fps
    hits = [b for b in boxes if b["t0"] < piece.out1 and b["t1"] > piece.out0 and str(b.get("rush") or "main") == piece.rush]
    if hits and not (sw > 0 and sh > 0):
        raise RushesError("internal", "redaction boxes exist but the source size is unknown", fix="re-run the ingest stage")
    lines, cur = [], inp
    for k, b in enumerate(hits):
        a = max(0.0, b["t0"] - piece.out0 - margin)
        e = min(piece.out1, b["t1"]) - piece.out0 + margin
        nxt = out if k == len(hits) - 1 else f"pb{k}"
        lines += redact_mod.blur_filters(cur, nxt, {k2: b[k2] for k2 in "xywh"}, sw, sh, f"pr{k}", f"between(t,{a:.4f},{e:.4f})")
        cur = nxt
    return lines
