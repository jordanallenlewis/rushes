"""Prohibited source intervals: what no output may read.

Prohibited means the sentences the scan drops (``[scan] on_hit = "cut"``) together with the redaction spans (manual
``redact`` boxes of edits.json and blurred OCR hits). The scan persists both in ``work/scan.json`` in source seconds,
with the transcript digest its sentence ids belong to. The cut applies the drops after every user keep, so a keep
cannot bring a dropped sentence back and a cut re-run keeps it out; joins and other readers use ``prohibited_spans``.

Disclosure (INV-54): transcript text sent to a hosted model, or to any model endpoint off loopback, is a disclosure.
``refusal`` runs the local text detectors over the whole transcript first (local discovery, a coverage record) and
refuses while the transcript is unchecked, holds a secret or personal datum, or the take has prohibited spans. The
pipeline binds each stage to its run (``bound``) so ``rushes.llm`` checks before any outbound request. A model on
loopback under the user's control is not a disclosure.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
from collections.abc import Iterator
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


EXPORTS = ("timeline.otio", "timeline.edl")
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


DETECTOR = "rushes.scan.text/1"  # the built-in patterns, gitleaks when installed, and scan.words
_COVERAGE: dict[tuple, dict] = {}  # (transcript file, mtime, policy) -> its coverage record
_RUN: contextvars.ContextVar[Ctx | None] = contextvars.ContextVar("rushes_privacy_run", default=None)


@contextlib.contextmanager
def bound(ctx: Ctx) -> Iterator[None]:
    """Disclosure checks in this block are made against ``ctx``'s run (the pipeline wraps every stage in it)."""
    token = _RUN.set(ctx)
    try:
        yield
    finally:
        _RUN.reset(token)


def current() -> Ctx | None:
    return _RUN.get()


def policy_revision(ctx: Ctx) -> str:
    """Digest of the scan settings the detectors ran with."""
    keys = ("scan.secrets", "scan.pii", "scan.words")
    return hashlib.sha256(json.dumps([ctx.p(k) for k in keys], default=str).encode()).hexdigest()[:16]


def transcript_coverage(ctx: Ctx) -> dict:
    """Local discovery over every sentence's text, as a coverage record: source (transcript digest), member, modality,
    interval, detector and version, policy revision, state (``complete``, or ``failed`` without a transcript) and the
    hits as ``(sentence id, rule)`` (never the matched text). Secrets and personal data are always looked for here,
    whatever ``scan.secrets`` / ``scan.pii`` say: a disclosure check does not follow the edit's choices."""
    from .detect import gitleaks, scan_text  # noqa: PLC0415

    p = ctx.w("sentences.json")
    rec = {"member": "main", "modality": "transcript", "detector": DETECTOR, "policy": policy_revision(ctx)}
    if not p.exists():
        return rec | {"source": None, "interval": None, "state": "failed", "hits": []}
    key = (str(p), p.stat().st_mtime_ns, rec["policy"])
    if key in _COVERAGE:  # the same transcript and settings: discovery already ran in this process
        return dict(_COVERAGE[key])
    sents = read_artifact(p, "sentences")
    hits: list[list] = []
    for s in sents:
        found = scan_text(s.get("text", ""), True, True, ctx.p("scan.words"))
        hits += [[int(s["id"]), rule] for rule in sorted({h["rule"] for h in found})]
    hits += [[None, rule] for rule in sorted({h["rule"] for h in gitleaks("\n".join(s.get("text", "") for s in sents))})]
    span = [min(float(s["t0"]) for s in sents), max(float(s["t1"]) for s in sents)] if sents else [0.0, 0.0]
    _COVERAGE[key] = rec | {"source": transcript_digest(sents), "interval": span, "state": "complete", "hits": hits}
    return dict(_COVERAGE[key])


def refusal(target: str = "api_model", ctx: Ctx | None = None) -> str | None:
    """Why ``target`` may not receive this run's transcript (None: it may). Outside a bound run (a command the user
    runs by hand on text they chose) there is nothing to check."""
    ctx = ctx or current()
    if ctx is None:
        return None
    rec = transcript_coverage(ctx)
    if rec["state"] != "complete":
        return f"the transcript is unchecked (no work/sentences.json yet), so nothing may go to the {target}"
    if rec["hits"]:
        what = ", ".join(
            f"sentence {sid} ({rule})" if sid is not None else f"the transcript ({rule})" for sid, rule in rec["hits"][:5]
        )
        return f"local discovery found secrets or personal data in {what}"
    if prohibited_spans(ctx):
        return "the take has prohibited spans (a scan drop or a redaction, work/scan.json)"
    return None
