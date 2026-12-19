"""scan: secrets and personal data in what the edit keeps, before any picture work.

Built-in patterns cover common key/token formats, private keys, spoken passwords, e-mail addresses, phone numbers and
card numbers (Luhn-checked). gitleaks (MIT) adds its rule set when installed. OCR of kept frames (RapidOCR, Apache-2.0)
is opt-in via [scan] ocr and the rushes[ocr] extra. With [scan] redact (default) a secret or personal datum found on
screen is blurred by the render instead of failing the run: the stage writes ``work/redact.json`` (output time, see
``rushes.redact``) from the OCR hits and from the ``redact`` boxes of ``edits.json``.
"""

from __future__ import annotations

import re
import subprocess

from .. import privacy
from .. import redact as redact_mod
from ..artifacts import read_artifact, write_artifact
from ..pipeline import TAKE_EDITS, Ctx, StageFailed, stage
from ..privacy import transcript_digest
from ..secrets import SECRETS
from ..timeline import from_dicts, video_offset_s
from ..util import log, run, which

PII = [
    ("email", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ("phone", r"(?<!\d)(\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"),
    ("card-number", r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
]


def luhn(digits: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", digits)]
    if len(d) < 13:
        return False
    s = sum(d[-1::-2]) + sum(sum(divmod(2 * x, 10)) for x in d[-2::-2])
    return s % 10 == 0


def scan_text(text: str, secrets: bool = True, pii: bool = True, words: list[str] | None = None) -> list[dict]:
    hits = []
    for kind, pats in (("secret", SECRETS if secrets else []), ("pii", PII if pii else [])):
        for name, p in pats:
            for m in re.finditer(p, text, re.I if name == "spoken-password" else 0):
                if name == "card-number" and not luhn(m.group(0)):
                    continue
                hits.append({"kind": kind, "rule": name, "match": m.group(0)})
    for p in words or []:
        for m in re.finditer(p, text, re.I):
            hits.append({"kind": "word", "rule": p, "match": m.group(0)})
    return hits


def gitleaks(text: str) -> list[dict]:
    if not which("gitleaks"):
        return []
    r = subprocess.run(
        ["gitleaks", "stdin", "--no-banner", "--report-format", "json", "--report-path", "-", "--exit-code", "0"],
        input=text,
        capture_output=True,
        text=True,
    )
    try:
        import json  # noqa: PLC0415

        return [
            {"kind": "secret", "rule": f"gitleaks:{f.get('RuleID')}", "match": f.get("Secret", "")[:8] + "..."}
            for f in json.loads(r.stdout or "[]")
        ]
    except ValueError:
        return []


# One frame every 3 s of kept footage. A hit stands until the neighbouring samples (one step either side): text that
# appears or goes away between two samples is then still covered. Finding the exact onset by bisection would cost
# several OCR passes per edge; the conservative window costs nothing but some extra blur.
OCR_STEP = 3.0
OCR_WIDTH = 1280


def _ocr_engine():
    """The OCR engine (RapidOCR), or None when the extra is not installed. Tests replace this."""
    try:
        from rapidocr import RapidOCR  # noqa: PLC0415
    except ImportError:
        return None
    return RapidOCR()


def _norm_box(quad, w: float, h: float) -> dict | None:
    """A 4-point OCR polygon in pixels -> normalised ``{x, y, w, h}`` of the frame."""
    try:
        xs, ys = [float(p[0]) for p in quad], [float(p[1]) for p in quad]
    except (TypeError, IndexError, ValueError):
        return None
    x0, y0, x1, y1 = max(0.0, min(xs) / w), max(0.0, min(ys) / h), min(1.0, max(xs) / w), min(1.0, max(ys) / h)
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0} if x1 > x0 and y1 > y0 else None


def _image_size(path) -> tuple[int, int]:
    from PIL import Image  # noqa: PLC0415

    with Image.open(path) as im:
        return im.size


def members(ctx: Ctx, edl: dict) -> list[tuple[str, str, float]]:
    """Every picture rush of the take as ``(role, file, video offset)``: the main rush, and the camera when there is
    one (its picture-in-picture shows the same Take time)."""
    f_ing = ctx.w("ingest.json")
    ing = read_artifact(f_ing, "ingest") if f_ing.exists() else {}
    # a run folder without an ingest record (edl.json alone) has no delay to apply
    out = [("main", str(edl["source"]), video_offset_s(ing, "main") if ing else 0.0)]
    if ing.get("cam"):
        out.append(("cam", str(ing["cam"]), video_offset_s(ing, "cam")))
    return out


def ocr_frames(ctx: Ctx, edl: dict) -> tuple[list[dict], dict[str, str]]:
    """OCR hits on every member, and the OCR coverage per member: ``sampled`` (a frame every OCR_STEP of kept
    footage), or ``failed`` when no OCR engine is installed (never read as "nothing found")."""
    rushes = members(ctx, edl)
    eng = _ocr_engine()
    if eng is None:
        log('scan: [scan] ocr is on but rapidocr is not installed (pip install "rushes[ocr]"); OCR coverage failed')
        return [], {role: "failed" for role, _, _ in rushes}
    d = ctx.w("scan_frames")
    d.mkdir(exist_ok=True)
    scan_args = (bool(ctx.p("scan.secrets")), bool(ctx.p("scan.pii")), ctx.p("scan.words"))
    hits = []
    for role, src, video_offset in rushes:  # the frame shown at Take time t is the rush's VIDEO time t + offset
        tag = "" if role == "main" else f"{role}-"
        for i, p in enumerate(edl["pieces"]):
            t = p["src0"] + 0.5
            while t < p["src1"]:
                f = d / f"{tag}f{i:04d}_{t:.1f}.png"
                run(
                    ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, t + video_offset):.2f}", "-i", src, "-frames:v", "1"]
                    + ["-vf", f"scale={OCR_WIDTH}:-2", f]
                )
                hits += _ocr_hits(eng, f, t, role, scan_args)
                t += OCR_STEP
    return hits, {role: "sampled" for role, _, _ in rushes}


def _ocr_hits(eng, f, t: float, role: str, scan_args: tuple) -> list[dict]:
    res = eng(str(f))
    txts = list(getattr(res, "txts", None) or [])
    boxes = list(getattr(res, "boxes", None) if getattr(res, "boxes", None) is not None else [])
    w, h = _image_size(f)
    found: set[tuple[str, str]] = set()
    hits = []
    for k, line in enumerate(txts):  # per line: the hit gets the line's box (what the render blurs)
        box = _norm_box(boxes[k], w, h) if k < len(boxes) else None
        for hit in scan_text(line, *scan_args):
            found.add((hit["rule"], hit["match"]))
            hits.append(
                dict(hit, source="ocr", rush=role, src_t=round(t, 2), span=[round(t - OCR_STEP, 2), round(t + OCR_STEP, 2)])
            )
            if box:
                hits[-1]["box"] = box
    for hit in scan_text(" ".join(txts), *scan_args):  # patterns that cross lines: no box, so not blurrable
        if (hit["rule"], hit["match"]) not in found:
            hits.append(dict(hit, source="ocr", rush=role, src_t=round(t, 2)))
    return hits


MASKED = "[masked]"  # a fixed placeholder: neither the text nor its length is kept


def _role(rush: str, roles: list[tuple[str, str, float]]) -> str | None:
    """The member a manual box names (a role, or the rush's file name), or None when it names none of them."""
    from pathlib import Path  # noqa: PLC0415

    if rush in redact_mod.MAIN_NAMES:
        return "main"
    return next((role for role, src, _ in roles if rush == role or Path(rush).name == Path(src).name), None)


def _bad_manual_box(r) -> str | None:
    """What is wrong with a manual redact entry, or None."""
    if not isinstance(r, dict):
        return "must be an object"
    for k in ("rush", "t0", "t1", "x", "y", "w", "h"):
        if k not in r:
            return f"missing {k!r}"
    try:
        t0, t1, x, y, w, h = (float(r[k]) for k in ("t0", "t1", "x", "y", "w", "h"))
    except (TypeError, ValueError):
        return "t0, t1, x, y, w and h must be numbers"
    if not t1 > t0 >= 0:
        return "t1 must be after t0 (both >= 0)"
    if not (w > 0 and h > 0 and 0 <= x and 0 <= y and x + w <= 1 + 1e-9 and y + h <= 1 + 1e-9):
        return "the box (x, y, w, h) must lie inside the frame, w and h > 0"
    return None


def build_redactions(ctx: Ctx, edl: dict, hits: list[dict], blur_hits: bool) -> list[dict]:
    """Boxes for ``work/redact.json``: manual ``redact`` boxes of edits.json plus (when ``blur_hits``) the boxed OCR
    hits, padded by ``scan.redact_pad``; times mapped through the EDL to output seconds, split per kept piece."""
    pieces = from_dicts(edl["pieces"], float(edl.get("out_fps") or edl.get("fps") or 30.0))
    pad = float(ctx.p("scan.redact_pad", 0.01))
    boxes: list[dict] = []

    roles = members(ctx, edl)

    def add(span, box, rush="main", **extra):
        for a, b in redact_mod.to_output_windows(pieces, float(span[0]), float(span[1])):
            boxes.append({"rush": rush, "t0": a, "t1": b, **box, **extra})

    for i, r in enumerate(ctx.edits().get("redact") or []):
        bad = _bad_manual_box(r)
        if bad:
            raise StageFailed(
                f"edits.json redact[{i}]: {bad}",
                fix='each redact entry is {"rush": "main", "t0": s, "t1": s, "x": 0..1, "y": 0..1, "w": 0..1, "h": 0..1} '
                "with t1 after t0 and the box inside the frame",
            )
        role = _role(str(r["rush"]), roles)
        if role is None:
            raise StageFailed(
                f"edits.json redact[{i}]: rush {r['rush']!r} is not a picture rush of this take",
                fix=f"name one of: {', '.join(role for role, _, _ in roles)}",
            )
        add((r["t0"], r["t1"]), {k: float(r[k]) for k in "xywh"}, role, origin="edits")
    if blur_hits:
        for h in hits:
            if h.get("box") and h.get("span"):
                add(
                    h["span"],
                    redact_mod.pad_box(h["box"], pad),
                    h.get("rush", "main"),
                    origin="ocr",
                    rule=h["rule"],
                    kind=h["kind"],
                )
    return boxes


def _rebuild(ctx: Ctx, edl: dict, drop: set[int]) -> bool:
    """Rewrite the EDL when the scan's drops differ from the ones the cut applied (``edl.json`` scan_dropped)."""
    if drop == set(edl.get("scan_dropped") or []):
        return False
    from .cut import build_edl  # noqa: PLC0415

    log(f"scan: cutting sentences {sorted(drop)} (policy cut)" if drop else "scan: no sentence to cut any more")
    build_edl(ctx, prohibit=drop)
    return True


def _refuse_exports(ctx: Ctx) -> None:
    """A restricted project keeps no editable-timeline export (it references the original media)."""
    why = privacy.restricted(ctx)
    if why and privacy.remove_exports(ctx):
        log(f"scan: removed the editable-timeline export: the project is restricted ({why}); {privacy.EXPORT_FIX}")


def _prohibited(ctx: Ctx, sents: list[dict], drop: set[int], redacted: list[dict]) -> dict:
    """What ``rushes.privacy`` reads: the dropped sentence ids with their transcript digest, and every prohibited
    source span ``[t0, t1, why]`` (why: ``scan`` for a dropped sentence, ``redact`` for a redaction)."""
    spans = [[float(s["t0"]), float(s["t1"]), "scan"] for s in sents if s["id"] in drop]
    for r in ctx.edits().get("redact") or []:
        if isinstance(r, dict) and {"t0", "t1"} <= set(r):
            spans.append([float(r["t0"]), float(r["t1"]), "redact"])
    spans += [[float(h["span"][0]), float(h["span"][1]), "redact"] for h in redacted]
    return {"dropped_sentences": sorted(drop), "transcript_digest": transcript_digest(sents), "prohibited": spans}


@stage(
    "scan",
    reads=["scan"],
    # ingest.json: OCR samples the main rush at its picture offset, so a changed video delay re-runs the scan
    inputs=["work/edl.json", "work/sentences.json", "work/ingest.json", TAKE_EDITS],
    outputs=["work/scan.json", "work/redact.json"],
    tool="ffmpeg",
    writes=[
        "work/edl.json",
        "work/scan_frames/**",
        "out/timeline.otio",
        "out/timeline.edl",
    ],  # scan drops kept sentences that show a secret: it rewrites the EDL
)
def scan(ctx: Ctx) -> None:
    """Secrets and personal data in the kept transcript (and optionally on screen, via OCR), before any picture work."""
    edl = read_artifact(ctx.w("edl.json"), "edl")
    all_sents = read_artifact(ctx.w("sentences.json"), "sentences")
    if not ctx.p("scan.enabled", True):
        res = {"enabled": False, "hits": [], "review": [], "redacted": []}
        write_artifact(ctx.w("scan.json"), "scan", dict(res, **_prohibited(ctx, all_sents, set(), [])))
        _rebuild(ctx, edl, set())
        edl = read_artifact(ctx.w("edl.json"), "edl")
        write_artifact(ctx.w("redact.json"), "redact", {"boxes": build_redactions(ctx, edl, [], False)})
        _refuse_exports(ctx)
        return
    sents = {s["id"]: s for s in all_sents}
    policy = ctx.p("scan.on_hit", "fail")
    found_in: dict[int, list[dict]] = {}
    for sid, s in sents.items():  # every sentence, not only the kept ones: a later keep must not bring a hit back
        found = scan_text(s["text"], bool(ctx.p("scan.secrets")), bool(ctx.p("scan.pii")), ctx.p("scan.words"))
        if ctx.p("scan.secrets"):
            found += gitleaks(s["text"])
        if found:
            found_in[sid] = found
    drop = set(found_in) if policy == "cut" else set()
    # The EDL is rebuilt FIRST, so the hits are those of the final edit: a sentence an earlier "cut" kept out comes
    # back when the policy changes (or a drop is lifted), and it must then be flagged like any other.
    # The drops go to scan.json before the rebuild: the rebuilt cut reads them (its exports check the restriction).
    pending = {"enabled": True, "policy": policy, "hits": [], "review": [], "redacted": []}
    write_artifact(ctx.w("scan.json"), "scan", dict(pending, **_prohibited(ctx, all_sents, drop, [])))
    if _rebuild(ctx, edl, drop):
        edl = read_artifact(ctx.w("edl.json"), "edl")
    kept = set(edl["kept_sentences"])
    hits = [dict(h, sentence=sid, src_t=sents[sid]["t0"]) for sid in sorted(found_in) if sid in kept for h in found_in[sid]]
    ocr_cov = {role: "off" for role, _, _ in members(ctx, edl)}
    if ctx.p("scan.ocr"):
        ocr_hits, ocr_cov = ocr_frames(ctx, edl)  # on the final pieces too
        hits += ocr_hits
    blur = bool(ctx.p("scan.redact", True))
    redacted = [h for h in hits if blur and h.get("source") == "ocr" and h.get("box") and h.get("span")]
    review = [h for h in hits if h not in redacted and ("sentence" not in h or policy != "cut")]
    safe = [  # a blurred hit never keeps its text in the artifacts: the rule and what it was, masked
        {
            "kind": h["kind"],
            "rule": h["rule"],
            "masked": MASKED,
            "src_t": h["src_t"],
            "source": "ocr",
            "rush": h.get("rush", "main"),
        }
        for h in redacted
    ]
    boxes_from = hits
    hits = [h if h not in redacted else dict(safe[redacted.index(h)], blurred=True) for h in hits]
    res = {"enabled": True, "policy": policy, "hits": hits, "review": review if policy != "warn" else [], "redacted": safe}
    res.update(_prohibited(ctx, all_sents, drop, redacted))
    res["coverage"] = {"transcript": "complete", "ocr": ocr_cov}  # every sentence's text; OCR per member
    write_artifact(ctx.w("scan.json"), "scan", res)
    boxes = build_redactions(ctx, edl, boxes_from, blur)
    write_artifact(ctx.w("redact.json"), "redact", {"boxes": boxes})
    _refuse_exports(ctx)
    for h in hits:
        log(
            f"scan: {h['kind']} {h['rule']} at {h.get('src_t', '?')}s"
            + (f" (sentence {h['sentence']})" if "sentence" in h else "")
        )
    if review and policy == "fail":
        raise StageFailed(
            f"{len(review)} secret/personal-data hit(s) in the kept edit. Add the sentence ids to edits.json "
            f'{{"cut": [...]}} in the take folder (or set [scan] on_hit = "cut"), then re-run. Details: work/scan.json',
            fix='add the flagged sentence ids to edits.json {"cut": [...]} in the take folder, or set [scan] on_hit = "cut", then re-run',
        )
    log(f"scan: {len(hits)} hit(s), policy {policy}, {len(boxes)} redaction box(es)")
