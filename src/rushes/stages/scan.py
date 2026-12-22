"""scan: secrets and personal data in what the edit keeps, before any picture work.

Built-in patterns cover common key/token formats, private keys, spoken passwords, e-mail addresses, phone numbers and
card numbers (Luhn-checked). gitleaks (MIT) adds its rule set when installed. OCR of kept frames (RapidOCR, Apache-2.0)
is opt-in via [scan] ocr and the rushes[ocr] extra. With [scan] redact (default) a secret or personal datum found on
screen is blurred by the render instead of failing the run: the stage writes ``work/redact.json`` (output time, see
``rushes.redact``) from the OCR hits and from the ``redact`` boxes of ``edits.json``.

Invariants:
- Sample the first and last frames of each kept piece for OCR. Test: tests/test_ocr_sampling.py::test_text_at_a_piece_edge_is_always_read
- Cover text visible for at least one sampling interval with OCR hit windows. Test: tests/test_ocr_sampling.py::test_text_on_longer_than_a_step_is_always_read
- Decode all OCR samples of a rush in one ffmpeg pass, the frame a seek to each would read. Test: tests/test_scan_one_pass.py::test_one_ffmpeg_pass_per_rush_reads_the_same_frames
- Join OCR lines only where text wraps; a hit across a wrap gets the lines' box. Test: tests/test_ocr_lines.py::test_table_cells_side_by_side_are_not_one_phone_number
"""

from __future__ import annotations

import bisect
import json
import re
import shutil
import subprocess
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from .. import disclosure, privacy
from .. import redact as redact_mod
from ..artifacts import read_artifact, write_artifact
from ..contract import RushesError
from ..detect import PII, gitleaks, luhn, scan_text  # noqa: F401 - the text detectors, re-exported
from ..media import fps_of, probe, video_stream
from ..pipeline import TAKE_EDITS, Ctx, StageFailed, stage
from ..privacy import transcript_digest
from ..timeline import from_dicts, video_offset_s
from ..util import log, mmss, stderr_of

# OCR samples of each kept piece (`sample_times`): its first and last frame, a frame every ``[scan] ocr_step`` seconds
# (default 3), and a frame after every picture change (a scroll, pan, zoom or cut-away: `scene_times`). A hit stands
# until the neighbouring samples, which did not see the text (`hit_windows`): text that appears or goes away between
# two samples is then still covered. Finding the exact onset by bisection would cost several OCR passes per edge.
OCR_STEP = 3.0
SCENE_THRESHOLD = 0.04  # ffmpeg scene score that counts as a picture change (screen scrolls score about 0.05-0.3)
SCENE_GAP = 1.0  # at most one scene sample per second: a moving camera must not turn into OCR on every frame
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


def sample_times(src0: float, src1: float, step: float, frame: float, scenes: Iterable[float] = ()) -> list[float]:
    """When to OCR a kept piece ``[src0, src1)``: its first frame, every ``step`` s, its last frame, and each scene
    change inside it. Sorted; samples closer than half a frame are one."""
    last = max(src0, src1 - frame)
    ts = {src0}
    t = src0 + step
    while t < last:
        ts.add(t)
        t += step
    ts |= {x for x in scenes if src0 <= x < last}
    out: list[float] = []
    for t in sorted(ts):
        if not out or t - out[-1] >= frame / 2:
            out.append(t)
    if last - out[-1] < frame / 2:  # the piece's own edges are always the exact samples
        out[-1] = last if len(out) > 1 else out[-1]
    if out[-1] != last:
        out.append(last)
    return out


def hit_windows(samples: list[float], step: float) -> list[tuple[float, float, float]]:
    """``(t, from, to)`` per sample: a hit at ``t`` stands from the previous sample to the next one (one ``step``
    beyond the first and the last), so text seen at ``t`` and not at its neighbours is covered wherever it was."""
    return [
        (t, samples[k - 1] if k else t - step, samples[k + 1] if k + 1 < len(samples) else t + step)
        for k, t in enumerate(samples)
    ]


def scene_times(src: str, t0: float, t1: float, offset: float, threshold: float) -> list[float]:
    """Take times in ``[t0, t1)`` where the rush's picture changes (ffmpeg's scene score over ``threshold``, on a
    small proxy), at most one per `SCENE_GAP`."""
    if threshold <= 0 or t1 <= t0:
        return []
    a = max(0.0, t0 + offset)
    err = stderr_of(
        ["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{a:.3f}", "-t", f"{t1 + offset - a:.3f}", "-i", src, "-an"]
        + ["-vf", f"scale=160:-2,select='gt(scene,{threshold:g})',showinfo", "-f", "null", "-"]
    )
    out: list[float] = []
    for m in re.finditer(r"pts_time:\s*([0-9.]+)", err):
        t = a + float(m.group(1)) - offset
        if t0 <= t < t1 and (not out or t - out[-1] >= SCENE_GAP):
            out.append(t)
    return out


def ocr_settings(ctx: Ctx) -> tuple[float, float]:
    """``(step, scene threshold)`` from ``[scan] ocr_step`` and ``ocr_scene``."""
    return float(ctx.p("scan.ocr_step", OCR_STEP) or OCR_STEP), float(ctx.p("scan.ocr_scene", SCENE_THRESHOLD) or 0.0)


def ocr_frames(ctx: Ctx, edl: dict) -> tuple[list[dict], dict[str, str]]:
    """OCR hits on every member, and the OCR coverage per member: ``sampled`` (`sample_times` of every kept piece),
    or ``failed`` when the engine or a requested frame is missing (never read as "nothing found")."""
    rushes = members(ctx, edl)
    eng = _ocr_engine()
    if eng is None:
        log('scan: [scan] ocr is on but rapidocr is not installed (pip install "rushes[ocr]"); OCR coverage failed')
        return [], {role: "failed" for role, _, _ in rushes}
    d = ctx.w("scan_frames")
    d.mkdir(exist_ok=True)
    scan_args = (bool(ctx.p("scan.secrets")), bool(ctx.p("scan.pii")), ctx.p("scan.words"))
    step, scene = ocr_settings(ctx)
    main_frame = 1.0 / float(edl.get("fps") or edl.get("out_fps") or 30.0)
    hits = []
    coverage = {role: "sampled" for role, _, _ in rushes}
    for role, src, video_offset in rushes:  # the frame shown at Take time t is the rush's VIDEO time t + offset
        tag = "" if role == "main" else f"{role}-"
        frame = main_frame if role == "main" else 1.0 / fps_of(video_stream(probe(src)) or {})
        samples = []  # (frame file, take time, window, seek)
        for i, p in enumerate(edl["pieces"]):
            s0, s1 = float(p["src0"]), float(p["src1"])
            ts = sample_times(s0, s1, step, frame, scene_times(src, s0, s1, video_offset, scene))
            for t, lo, hi in hit_windows(ts, step):
                f = d / f"{tag}f{i:04d}_{t:.3f}.png"
                f.unlink(missing_ok=True)
                # The first frame at or after the seek, halfway between frame timestamps so rounding a frame boundary
                # up cannot skip the intended frame.
                samples.append((f, t, (lo, hi), max(0.0, t + video_offset - frame / 2)))
        decode_frames(src, [(s[3], s[0]) for s in samples], d)
        for f, t, window, _seek in samples:
            if not f.is_file() or not f.stat().st_size:
                coverage[role] = "failed"
                continue
            hits += _ocr_hits(eng, f, t, role, scan_args, window)
    return hits, coverage


def _first_at_or_after(times: list[float]) -> str:
    """A ``select`` expression true on the first frame at or after each of the sorted frame ``times``: a balanced
    ``if`` tree, so each frame costs a few comparisons however many samples there are. Other frames are dropped."""
    if len(times) == 1:
        a = f"{times[0]:.9f}"
        return f"gte(t,{a})*if(isnan(prev_t),1,lt(prev_t,{a}))"
    mid = len(times) // 2
    return f"if(lt(t,{times[mid]:.9f}),{_first_at_or_after(times[:mid])},{_first_at_or_after(times[mid:])})"


def _seek_time(seek: float, start_us: int, tb: tuple[int, int]) -> float:
    """The earliest frame time ``ffmpeg -ss <seek> -i`` keeps: the seek in microseconds plus the file's start time,
    rounded to the nearest tick of the stream's time base (as its accurate seek trims), less a hair for float error."""
    num, den = tb
    us = round(float(f"{max(0.0, seek):.6f}") * 1_000_000) + start_us
    ticks = (2 * us * den + num * 1_000_000) // (2 * num * 1_000_000)  # round half up, like av_rescale_q
    return ticks * num / den - 1e-7


def decode_frames(src: str, wanted: list[tuple[float, Path]], d: Path, vf: str = "", who: str = "scan") -> None:
    """Every ``(video seconds, png)`` in ``wanted`` written with the frame ``ffmpeg -ss <seconds> -i src -frames:v 1``
    reads, through the filters ``vf`` (default: scaled to `OCR_WIDTH`), in ONE ffmpeg pass over the rush (#387): a
    ``select`` keeps only the sampled frames, ``showinfo`` tells their times. A time past the last frame writes nothing
    (the caller records the coverage as failed). ``who``: the stage, for the log."""
    from ..util import filter_script_flag  # noqa: PLC0415

    if not wanted:
        return
    vf = vf or f"scale={OCR_WIDTH}:-2"
    info = probe(src)
    num, den = (int(x) for x in str((video_stream(info) or {}).get("time_base") or "1/1000000").split("/"))
    start_us = round(float((info.get("format") or {}).get("start_time") or 0.0) * 1_000_000)
    at = [_seek_time(s, start_us, (num, den)) for s, _ in wanted]
    gf, err, tmp = d / "select.txt", d / "select.log", d / "pass"
    gf.write_text(f"[0:v:0]select='{_first_at_or_after(sorted(set(at)))}',{vf},showinfo[v]")
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    first = min(s for s, _ in wanted)  # decoding starts at the earliest sample; -copyts keeps the file's own times
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "info", "-copyts", "-ss", f"{max(0.0, first):.6f}", "-i", src]
    cmd += [filter_script_flag(), str(gf), "-map", "[v]", "-an", "-fps_mode", "passthrough"]
    cmd += ["-start_number", "0", str(tmp / "%06d.png")]
    try:
        with err.open("wb") as log_f:
            code = subprocess.run([str(c) for c in cmd], stdout=subprocess.DEVNULL, stderr=log_f).returncode
        n = len(list(tmp.glob("*.png")))
        # exact times from the integer pts in the link's time base (pts_time is printed to 6 significant digits)
        text = err.read_text("utf-8", "replace")
        link = re.search(r"showinfo.*? config in time_base:\s*(\d+)/(\d+)", text)
        ln, ld = (int(link.group(1)), int(link.group(2))) if link else (num, den)
        times = [int(m.group(1)) * ln / ld for m in re.finditer(r"showinfo.*? n:\s*\d+ pts:\s*(-?\d+)", text)]
        if code or len(times) != n:
            log(f"{who}: one-pass decode of {Path(src).name} failed (ffmpeg exit {code}); its samples are missing")
            return
        for a, (_s, f) in zip(at, wanted, strict=True):
            k = bisect.bisect_left(times, a)
            if k < n:
                shutil.copyfile(tmp / f"{k:06d}.png", f)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        gf.unlink(missing_ok=True)
        err.unlink(missing_ok=True)


def _wraps(a: dict, b: dict) -> bool:
    """Line box ``b`` continues line box ``a`` (wrapped text): it starts below ``a``, at most a line height under it,
    and overlaps it across. A cell beside ``a`` (a table row) or a column further over is not a continuation."""
    line = max(a["h"], b["h"])
    below = b["y"] >= a["y"] + a["h"] / 2 and b["y"] - (a["y"] + a["h"]) <= line
    return below and min(a["x"] + a["w"], b["x"] + b["w"]) > max(a["x"], b["x"])


def _union(boxes: list[dict]) -> dict:
    x0, y0 = min(b["x"] for b in boxes), min(b["y"] for b in boxes)
    x1, y1 = max(b["x"] + b["w"] for b in boxes), max(b["y"] + b["h"] for b in boxes)
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def wrapped_runs(txts: list[str], boxes: list[dict | None]) -> list[list[int]]:
    """Runs of consecutive lines read as one text, for patterns that cross a line: lines that wrap onto each other.
    Without a box for every line nothing tells a wrap from a neighbour, so all lines are one run (as before)."""
    if len(boxes) < len(txts) or any(b is None for b in boxes):
        return [list(range(len(txts)))] if len(txts) > 1 else []
    runs, cur = [], [0]
    for k in range(1, len(txts)):
        if _wraps(boxes[k - 1], boxes[k]):
            cur.append(k)
        else:
            runs.append(cur)
            cur = [k]
    runs.append(cur)
    return [r for r in runs if len(r) > 1]


def ocr_lines(res, f) -> tuple[list[str], list[dict | None]]:
    """An OCR result's line texts and their normalised boxes (fewer boxes than lines when the engine gave none)."""
    txts = list(getattr(res, "txts", None) or [])
    quads = list(getattr(res, "boxes", None) if getattr(res, "boxes", None) is not None else [])
    if not quads:
        return txts, []
    w, h = _image_size(f)
    return txts, [_norm_box(q, w, h) for q in quads[: len(txts)]]


def _ocr_hits(eng, f, t: float, role: str, scan_args: tuple, window: tuple[float, float]) -> list[dict]:
    txts, boxes = ocr_lines(eng(str(f)), f)
    span = [round(window[0], 3), round(window[1], 3)]
    found: set[tuple[str, str]] = set()
    hits = []
    for k, line in enumerate(txts):  # per line: the hit gets the line's box (what the render blurs)
        box = boxes[k] if k < len(boxes) else None
        for hit in scan_text(line, *scan_args):
            found.add((hit["rule"], hit["match"]))
            hits.append(dict(hit, source="ocr", rush=role, src_t=round(t, 3), span=span))
            if box:
                hits[-1]["box"] = box
    for run_ in wrapped_runs(txts, boxes):  # patterns that cross a wrapped line
        text, starts = "", []
        for k in run_:
            starts.append(len(text) + (1 if text else 0))
            text = f"{text} {txts[k]}" if text else txts[k]
        for hit in scan_text(text, *scan_args):
            if (hit["rule"], hit["match"]) in found:
                continue
            found.add((hit["rule"], hit["match"]))
            hits.append(dict(hit, source="ocr", rush=role, src_t=round(t, 3)))
            at = text.find(hit["match"])
            on = [k for k, s in zip(run_, starts, strict=True) if s < at + len(hit["match"]) and s + len(txts[k]) > at]
            if at >= 0 and len(boxes) >= len(txts) and all(boxes[k] for k in on):  # boxed: blurrable like a line hit
                hits[-1].update(span=span, box=_union([boxes[k] for k in on]))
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
    if "patch" in r and not isinstance(r["patch"], bool):
        return "patch must be true or false"
    return None


def _patch(ctx: Ctx, r: dict, src: str, offset: float) -> dict:
    """``{"patch": {file, src_t, reason}}`` for a manual box that asks to paint its region out from a clean frame
    (#483, ``rushes.patch``), or ``{"patch_refused": why}`` when it cannot be done without a seam (the box is blurred)."""
    from .. import patch as patch_mod  # noqa: PLC0415

    box = {k: float(r[k]) for k in "xywh"}
    size = redact_mod.frame_size(src)
    w = min(480, size[0]) // 2 * 2
    h = max(2, round(size[1] * w / max(1, size[0]) / 2) * 2)

    def gray_at(t: float):  # noqa: ANN202
        try:
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t + offset):.6f}", "-i", src, "-map", "0:v:0", "-frames:v", "1",
                 "-vf", f"scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"],
                capture_output=True, check=True,
            ).stdout  # fmt: skip
        except (OSError, subprocess.CalledProcessError):
            return None
        return np.frombuffer(raw, np.uint8).reshape(h, w) if len(raw) == w * h else None

    t0, t1 = float(r["t0"]), float(r["t1"])
    got = patch_mod.find_clean(gray_at, box, t0, t1, 0.0, t1 + patch_mod.REACH_S)
    if not got["ok"]:
        log(f"scan: patch at {t0:.2f}-{t1:.2f} s refused ({got['reason']}); the box is blurred instead")
        return {"patch_refused": got["reason"]}
    dst = patch_mod.patch_file(ctx.work, src, got["src_t"], box, size)
    if not dst.is_file():
        patch_mod.extract(src, got["src_t"] + offset, box, size, dst)
    return {"patch": {"file": str(dst), "src_t": got["src_t"], "reason": got["reason"]}}


def build_redactions(ctx: Ctx, edl: dict, hits: list[dict], blur_hits: bool) -> list[dict]:
    """Boxes for ``work/redact.json``: manual ``redact`` boxes of edits.json plus (when ``blur_hits``) the boxed OCR
    hits, padded by ``scan.redact_pad``; times mapped through the EDL to output seconds, split per kept piece."""
    fps = float(edl.get("out_fps") or edl.get("fps") or 30.0)
    pieces = from_dicts(edl["pieces"], fps)
    pad = float(ctx.p("scan.redact_pad", 0.01))
    boxes: list[dict] = []

    roles = members(ctx, edl)

    def add(span, box, rush="main", **extra):
        hold_fps = fps if rush in redact_mod.MAIN_NAMES else None
        for a, b in redact_mod.to_output_windows(pieces, float(span[0]), float(span[1]), hold_fps):
            boxes.append({"rush": rush, "t0": a, "t1": b, **box, **extra})

    for i, r in enumerate(ctx.edits().get("redact") or []):
        bad = _bad_manual_box(r)
        if bad:
            raise StageFailed(
                f"edits.json redact[{i}]: {bad}",
                fix='each redact entry is {"rush": "main", "t0": s, "t1": s, "x": 0..1, "y": 0..1, "w": 0..1, "h": 0..1} '
                "with t1 after t0 and the box inside the frame",
                detail="Check the area and time selected for hiding private information.",
            )
        role = _role(str(r["rush"]), roles)
        if role is None:
            raise StageFailed(
                f"edits.json redact[{i}]: rush {r['rush']!r} is not a picture rush of this take",
                fix=f"name one of: {', '.join(role for role, _, _ in roles)}",
                detail="Choose a recording in this project for the area to hide.",
            )
        src, off = next((f, o) for name, f, o in roles if name == role)
        extra = _patch(ctx, r, src, off) if r.get("patch") else {}
        add((r["t0"], r["t1"]), {k: float(r[k]) for k in "xywh"}, role, origin="edits", **extra)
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
    return _merge(boxes)


def _merge(boxes: list[dict]) -> list[dict]:
    """One box per run of overlapping windows of the same box: denser OCR samples read the same text many times."""
    out: list[dict] = []
    last: dict[str, dict] = {}
    for b in sorted(boxes, key=lambda b: (b["t0"], b["t1"])):
        key = json.dumps({k: v for k, v in b.items() if k not in ("t0", "t1")}, sort_keys=True)  # a patch is a dict
        prev = last.get(key)
        if prev is not None and b["t0"] <= prev["t1"]:
            prev["t1"] = max(prev["t1"], b["t1"])
            continue
        last[key] = dict(b)
        out.append(last[key])
    return out


def _rebuild(ctx: Ctx, edl: dict, drop: set[int]) -> bool:
    """Rewrite the EDL when the scan's drops differ from the ones the cut applied (``edl.json`` scan_dropped)."""
    if drop == set(edl.get("scan_dropped") or []):
        return False
    from .cut import build_edl  # noqa: PLC0415

    log(f"scan: cutting sentences {sorted(drop)} (policy cut)" if drop else "scan: no sentence to cut any more")
    build_edl(ctx, prohibit=drop)
    return True


def _ocr_detector(ctx: Ctx) -> str:
    """The OCR engine and its version, and the sampling step: part of every OCR coverage record."""
    from importlib.metadata import PackageNotFoundError, version  # noqa: PLC0415

    try:
        step, scene = ocr_settings(ctx)
        changes = f", scene changes over {scene:g}" if scene > 0 else ""
        return f"rapidocr {version('rapidocr')}, first and last frame, a frame every {step:g} s{changes}"
    except PackageNotFoundError:
        return "rapidocr absent"


def _records(ctx: Ctx, edl: dict, ocr_cov: dict[str, str]) -> list[dict]:
    """Coverage records (INV-54): source digest, member, modality, interval, detector and version, policy revision,
    state. The transcript's comes from ``rushes.privacy``; each picture rush gets one for OCR (``off`` / ``sampled``
    / ``failed``) over the kept pieces it was sampled on."""
    from ..cache import hashes_memo, rush_hash  # noqa: PLC0415

    tr = {k: v for k, v in disclosure.transcript_coverage(ctx).items() if k != "hits"}
    spans = [[float(p["src0"]), float(p["src1"])] for p in edl["pieces"]]
    out = [tr]
    for role, src, _ in members(ctx, edl):
        state = ocr_cov.get(role, "off")
        digest = rush_hash(Path(src), hashes_memo(ctx.outdir)) if Path(src).exists() else None
        out.append(
            {"source": digest, "member": role, "modality": "ocr", "interval": spans, "detector": _ocr_detector(ctx),
             "policy": disclosure.policy_revision(ctx), "state": state}
        )  # fmt: skip
    return out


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


def transcript_hits(ctx: Ctx, sentences: list[dict]) -> dict[int, list[dict]]:
    """Scan every sentence so a later keep cannot silently restore a hit."""
    found_in: dict[int, list[dict]] = {}
    for s in sentences:
        found = scan_text(s["text"], bool(ctx.p("scan.secrets")), bool(ctx.p("scan.pii")), ctx.p("scan.words"))
        if ctx.p("scan.secrets"):
            found += gitleaks(s["text"])
        if found:
            found_in[s["id"]] = found
    return found_in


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
        "work/patches/**",  # the clean-frame stills of patch boxes (#483)
        "out/timeline.otio",
        "out/timeline.edl",
    ],  # scan drops kept sentences that show a secret: it rewrites the EDL
)
def scan(ctx: Ctx) -> None:
    """Secrets and personal data in the kept transcript (and optionally on screen, via OCR), before any picture work."""
    try:
        _scan(ctx)
    except RushesError:
        # Even the edits schema can fail before the restrictions have been read.
        privacy.remove_exports(ctx)
        raise


def _scan(ctx: Ctx) -> None:
    edl = read_artifact(ctx.w("edl.json"), "edl")
    all_sents = read_artifact(ctx.w("sentences.json"), "sentences")
    if not ctx.p("scan.enabled", True):
        off = {role: "off" for role, _, _ in members(ctx, edl)}
        res = {"enabled": False, "hits": [], "review": [], "redacted": []}
        res["coverage"] = {"transcript": "off", "ocr": off, "records": _records(ctx, edl, off)}
        write_artifact(ctx.w("scan.json"), "scan", dict(res, **_prohibited(ctx, all_sents, set(), [])))
        _refuse_exports(ctx)
        _rebuild(ctx, edl, set())
        edl = read_artifact(ctx.w("edl.json"), "edl")
        write_artifact(ctx.w("redact.json"), "redact", {"boxes": build_redactions(ctx, edl, [], False)})
        return
    sents = {s["id"]: s for s in all_sents}
    policy = ctx.p("scan.on_hit", "fail")
    found_in = transcript_hits(ctx, all_sents)
    drop = set(found_in) if policy == "cut" else set()
    # The EDL is rebuilt FIRST, so the hits are those of the final edit: a sentence an earlier "cut" kept out comes
    # back when the policy changes (or a drop is lifted), and it must then be flagged like any other.
    # The drops go to scan.json before the rebuild: the rebuilt cut reads them (its exports check the restriction).
    pending = {"enabled": True, "policy": policy, "hits": [], "review": [], "redacted": []}
    write_artifact(ctx.w("scan.json"), "scan", dict(pending, **_prohibited(ctx, all_sents, drop, [])))
    _refuse_exports(ctx)
    if _rebuild(ctx, edl, drop):
        edl = read_artifact(ctx.w("edl.json"), "edl")
    # Older edits can omit partially kept sentences from kept_sentences. Check the final source intervals.
    kept = {sid for sid in found_in if any(sents[sid]["t0"] < p["src1"] and sents[sid]["t1"] > p["src0"] for p in edl["pieces"])}
    hits = [dict(h, sentence=sid, src_t=sents[sid]["t0"]) for sid in sorted(kept) for h in found_in[sid]]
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
            "rule": "custom word" if h["kind"] == "word" else h["rule"],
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
    res["coverage"] = {"transcript": "complete", "ocr": ocr_cov, "records": _records(ctx, edl, ocr_cov)}
    write_artifact(ctx.w("scan.json"), "scan", res)
    _refuse_exports(ctx)
    boxes = build_redactions(ctx, edl, boxes_from, blur)
    write_artifact(ctx.w("redact.json"), "redact", {"boxes": boxes})
    for h in hits:
        log(
            f"scan: {h['kind']} {h['rule']} at {h.get('src_t', '?')}s"
            + (f" (sentence {h['sentence']})" if "sentence" in h else "")
        )
    if review and policy == "fail":
        raise StageFailed(
            f"{len(review)} secret/personal-data hit(s) in the kept edit. Add the sentence ids to edits.json "
            f'{{"cut": [...]}} in the take folder (or set [scan] on_hit = "cut"), then re-run. Details: work/scan.json',
            title="The edit may include private information",
            detail=f"Check the recording at {mmss(review[0]['src_t'])} before continuing.",
            fix='add the flagged sentence ids to edits.json {"cut": [...]} in the take folder, or set [scan] on_hit = "cut", then re-run',
        )
    log(f"scan: {len(hits)} hit(s), policy {policy}, {len(boxes)} redaction box(es)")
