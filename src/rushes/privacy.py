"""Prohibited source intervals: what no output may read.

Prohibited means the sentences the scan drops (``[scan] on_hit = "cut"``) together with the redaction spans (manual
``redact`` boxes of edits.json and blurred OCR hits). The scan persists both in ``work/scan.json`` in source seconds,
with the transcript digest its sentence ids belong to. The cut applies the drops after every user keep, so a keep
cannot bring a dropped sentence back and a cut re-run keeps it out; joins and other readers use ``prohibited_spans``.
"""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING

from .artifacts import read_artifact

if TYPE_CHECKING:
    from .pipeline import Ctx


def transcript_digest(sents: list[dict]) -> str:
    """Digest of the sentences the drop ids refer to (id, times, text)."""
    view = [[s["id"], round(float(s["t0"]), 3), round(float(s["t1"]), 3), s.get("text", "")] for s in sents]
    return hashlib.sha256(json.dumps(view).encode()).hexdigest()[:16]


def _scan(ctx: Ctx) -> dict:
    p = ctx.w("scan.json")
    return read_artifact(p, "scan") if p.exists() else {}


def scan_drops(ctx: Ctx, sents: list[dict]) -> set[int]:
    """The sentence ids the last scan dropped. With a stale transcript (another digest) every sentence overlapping a
    dropped sentence's source time is dropped instead, until the scan runs again on the new transcript."""
    res = _scan(ctx)
    ids = {int(x) for x in res.get("dropped_sentences") or []}
    if not ids or res.get("transcript_digest") == transcript_digest(sents):
        return ids
    spans = [(float(a), float(b)) for a, b, why in res.get("prohibited") or [] if why == "scan"]
    return {s["id"] for s in sents if any(float(s["t0"]) < b and float(s["t1"]) > a for a, b in spans)}


def prohibited_spans(ctx: Ctx) -> list[tuple[float, float]]:
    """Prohibited source intervals (seconds), merged and sorted: scan-dropped sentences and redaction spans."""
    spans = sorted((float(a), float(b)) for a, b, _ in _scan(ctx).get("prohibited") or [] if float(b) > float(a))
    out: list[tuple[float, float]] = []
    for a, b in spans:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out
