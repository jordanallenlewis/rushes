"""Prohibited source intervals: what no output may read.

Prohibited means the sentences the scan drops (``[scan] on_hit = "cut"``) together with the redaction spans (manual
``redact`` boxes of edits.json and blurred OCR hits). The scan persists both in ``work/scan.json`` in source seconds,
with the transcript digest its sentence ids belong to. The cut applies the drops after every user keep, so a keep
cannot bring a dropped sentence back and a cut re-run keeps it out; joins and other readers use ``prohibited_spans``.

What may leave the machine is decided in ``rushes.disclosure``; this module only holds the take's prohibited spans, so
the stages that read them (cut, audio, thumbnails) do not carry the text detectors in their code fingerprint.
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


EXPORTS = (  # rushes.nle: the layered timeline and the NLE zips (rushes export) reference or carry the media too
    "timeline.otio",
    "timeline.edl",
    "timeline-layered.otio",
    *(f"timeline-{fmt}.zip" for fmt in ("premiere", "resolve", "fcp", "kdenlive")),
)
EXPORT_FIX = (
    "an editable timeline points at the original media, which still holds what was dropped or blurred; "
    "export the rendered master instead, or remove the redaction and the scan hit and re-run the cut"
)


def restricted(ctx: Ctx, drops: set[int] | frozenset[int] = frozenset()) -> str | None:
    """Why the project is restricted (no export may reference its original media), or None: a sentence the scan
    dropped, a redaction box in edits.json, or a prohibited span in work/scan.json."""
    if drops:
        return f"the scan dropped sentence{'s' if len(drops) > 1 else ''} {', '.join(map(str, sorted(drops)))}"
    if ctx.edits().get("redact"):
        return "edits.json has redaction boxes"
    if prohibited_spans(ctx):
        return "work/scan.json lists prohibited spans"
    return None


def remove_exports(ctx: Ctx) -> list[str]:
    """Delete the editable-timeline exports; the names removed."""
    gone = [n for n in EXPORTS if ctx.o(n).exists()]
    for n in gone:
        ctx.o(n).unlink()
    return gone


def without_spans(pieces: list[dict], spans: list[tuple[float, float]]) -> list[dict]:
    """``pieces`` (source ``src0``/``src1``) with every span cut out: a piece over a span splits around it. For
    producers that build pieces without the word filter (the silence, auto-editor and pass-through cut engines)."""
    out = []
    for p in pieces:
        parts = [(float(p["src0"]), float(p["src1"]))]
        for a, b in spans:
            parts = [q for s0, s1 in parts for q in ((s0, min(s1, a)), (max(s0, b), s1)) if q[1] > q[0]]
        out += [dict(p, src0=s0, src1=s1) for s0, s1 in parts]
    return out
