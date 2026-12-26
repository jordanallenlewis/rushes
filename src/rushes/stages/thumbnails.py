"""Thumbnail direction: distinct real frames, one matte each, validated creative briefs, and one compositor.

Invariants:
- Use only kept, cleared transcript words and check headlines before rendering. Test: tests/test_thumbs.py::test_only_cleared_headline_sources
- Thumbnail exclusion windows cover scan-prohibited intervals. Test: tests/test_declared_reads.py::test_thumbnail_candidates_never_come_from_a_scan_drop
- Keep only flattering candidates if any qualify, otherwise preserve the original order. Test: tests/test_thumbs.py::test_flattering_first_never_offers_an_unmeasured_or_mid_word_frame
- Words that would cover a face get another edge, place or frame, else no words. Test: tests/test_thumbs_layouts.py::test_words_over_the_face_move_or_go
- No picture is written twice; every card says when the take has fewer than asked for. Test: tests/test_thumbs_pictures.py::test_a_still_take_gives_one_card_and_says_so
- Without a presenter, portraits and other pictures of the edit compete on one scale, outside every exclusion window. Test: tests/test_thumbs_without_face.py::test_a_strong_portrait_beside_the_edit_is_told_never_picked_and_never_from_an_excluded_span
- A thumbnail far weaker than the best is left out, never the person's own choice, and one is always made. Test: tests/test_thumbs_fewer.py::test_a_weak_picture_is_left_out_and_the_result_says_so
- Footage nobody presents fills the thumbnail in every style, and a line of words is on one thumbnail only. Test: tests/test_thumbs_burned.py::test_footage_nobody_presents_fills_three_different_covers_without_a_model
- Words never lie over text burned into the footage. Test: tests/test_thumbs_burned.py::test_words_that_would_lie_over_burned_in_text_are_left_out
- A frame comes from a moment the edit keeps and is a clean picture; a much better one outside is only offered. Test: tests/test_thumbs_clean.py::test_the_stage_never_uses_a_broken_frame_or_one_outside_the_edit
- A finished thumbnail whose head is cut, or has a halo, gives way to the next best frame. Test: tests/test_thumbs_clean.py::test_a_card_whose_head_is_cut_takes_the_next_best_frame
- A speaker needs open eyes and a clear expression, else a picture without the speaker. Test: tests/test_thumbs_clean.py::test_no_speaker_rather_than_one_with_half_closed_eyes
- A change to one thumbnail makes only that one again and measures no frame. Test: tests/test_thumbs_change.py::test_new_words_on_the_second_leave_the_others_and_measure_nothing
- A drawn background only when no frame is usable; each missing thumbnail has its reason. Test: tests/test_thumbs_without_face.py::test_footage_with_no_usable_frame_says_why_it_got_a_drawn_cover
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .. import decisions, gatehelp, made_facts, media, privacy, redact
from ..artifacts import read_artifact, write_artifact
from ..cache import code_fingerprint, read_text_shared
from ..contract import RushesError
from ..damage import hits, take_spans
from ..detect import scan_text
from ..engines.ports import BoundEngine
from ..exposure_match import grade, source_filter
from ..generate import image as generate_image
from ..generate import image_ready
from ..hardware import decoder_args, max_memory_gb
from ..models import degraded
from ..phrases import NEUTRAL_TITLE, needs_context
from ..pipeline import TAKE_EDITS, Ctx, StageFailed, stage
from ..screen import main_role
from ..storyboard import pins
from ..thumbs import assemble as assemble_module
from ..thumbs import burned, design_set, formats, offer
from ..thumbs import own as typed
from ..thumbs import staged as staged_module
from ..thumbs import still as subject_still
from ..thumbs.assemble import (
    AssembleInputs,
    assemble,
    choose_panel_crop,
    detect_landmarks,
    is_private,
    ocr_lines,
    plain_brief,
)
from ..thumbs.band import card_texts, fallback_headlines
from ..thumbs.clean import frame_fault, head_fault
from ..thumbs.compositor import placed_box, render_brief
from ..thumbs.concept import scene_prompt, word_key, write_concepts
from ..thumbs.context import broll_frames
from ..thumbs.creative import CreativeRequest, CreativeResult, plain_creative, transcript_headline, write_creative
from ..thumbs.cutout import cached_cutouts, cutout_lane, detect_faces, picture_map, picture_workers
from ..thumbs.draw import subject_box
from ..thumbs.judge import judge as judge_candidates
from ..thumbs.judge import judge_promises, sees_faults, sees_pictures, which_is_better
from ..thumbs.keep import (
    SET,
    Measured,
    claim,
    digest,
    drop,
    file_id,
    key_of,
    load_set,
    places,
    put_back,
    put_shown_back,
    save_set,
    shown,
    shown_last,
    still_stands,
)
from ..thumbs.pick import (
    EXPRESSION_DISTANCE,
    LIMITS,
    MIN_GAP_S,
    default_measure,
    expression_distance,
    frame_flattering,
    inside_edit,
    measured_with,
    pick_frame_scores,
    pick_frames,
    presenter_faces,
    quality,
)
from ..thumbs.pictures import FULL_FACE, PLACES, SMALL_FACE, alike
from ..thumbs.pictures import phash as _phash
from ..thumbs.promise import nobody_does_it, says_nothing
from ..thumbs.rounds import FAULTS
from ..thumbs.score import Layout, expression_value, layout_from_render, rank, study
from ..thumbs.score import score as score_candidate
from ..thumbs.screen_part import screen_part
from ..timeline import from_dicts, screen_indices, video_offset_s
from ..util import log, run

DIR = "thumbs"
PICK_SHARE = 0.35
FACE_NEAR_S = 0.6
MATTE_FP = "thumbs_matte.fp"
MIN_TEXT_HEIGHT_320 = 12.0


def _cutout_matte(ctx: Ctx) -> BoundEngine:
    return ctx.engines.select("matte", remote=None)


def _worker_models(matte: BoundEngine) -> set[str]:
    client = getattr(matte.engine, "client", None)
    if client is None:
        return set()
    try:
        info = (client.health_or_known().get("engines") or {}).get(matte.manifest.id) or {}
    except (AttributeError, RushesError):
        return set()
    return {str(x) for x in info.get("models") or []}


def _quality_matte_model(matte: BoundEngine, backend: str) -> str | None:
    if matte.manifest.id != "matte/birefnet":
        return None
    if backend.startswith("remote:") and "birefnet-hr-matting" in _worker_models(matte):
        return "hr-matting"
    return "portrait"


def _thumbnail_matte_params(ctx: Ctx, matte: BoundEngine) -> dict[str, dict]:
    out = {}
    for bound in (matte, matte.local):
        if bound is None:
            continue
        for backend in bound.backends:
            params = bound.params(ctx, backend)
            model = _quality_matte_model(bound, backend)
            out[backend] = {**params, **({"model": model} if model else {})}
    return out


def _cutout_missing(ctx: Ctx, matte: BoundEngine, model: str | None = None) -> str | None:
    if matte.manifest.id != "matte/birefnet":
        return None
    from ..engines.matte_birefnet import missing_model  # noqa: PLC0415

    local = next((backend for backend in matte.backends if not backend.startswith("remote:")), "cpu")
    chosen = model or str(matte.params(ctx, local, record=False).get("model") or "auto")
    return missing_model(chosen, local)


def _cutout_engine(ctx: Ctx) -> tuple[BoundEngine | None, str | None]:
    try:
        matte = _cutout_matte(ctx)
    except RushesError as error:
        return None, f"no matte engine: {error.message}"
    if matte.backend.startswith("remote:"):
        return matte, None
    model = _cutout_missing(ctx, matte, _quality_matte_model(matte, matte.backend))
    if model and not degraded(ctx, [model], "thumbnails: no subject cut-out"):
        return None, f"model {model} is not downloaded"
    return matte, None


def _cutout_unused(ctx: Ctx) -> str | None:
    path = ctx.w("analysis.json")
    try:
        rushes = json.loads(read_text_shared(path)).get("rushes") or {}
    except (OSError, ValueError, AttributeError):
        return None if path.exists() else "no analysis"
    source = str(ctx.p("thumbnails.presenter_source", "auto") or "auto")
    roles = ("cam", "main") if source in ("auto", "cam") else ("main",)
    return (
        None
        if any(sample.get("box") for role in roles for sample in (rushes.get(role) or {}).get("faces") or [])
        else "no face in the take"
    )


def _matte_fp_file(ctx: Ctx) -> Path:
    path = ctx.w(MATTE_FP)
    why = _cutout_unused(ctx)
    if why:
        body = f"matte unused: {why}\n"
    else:
        try:
            bound = _cutout_matte(ctx)
            params = _thumbnail_matte_params(ctx, bound)
            body = json.dumps({"fingerprint": bound.fingerprint(), "params": params}, sort_keys=True) + "\n"
        except RushesError as error:
            body = f"matte unavailable: {error.message}\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or read_text_shared(path) != body:
        path.write_text(body, encoding="utf-8")
    return path


def _still_bases(ctx: Ctx) -> list[Path]:
    """Where a relative ``thumbnails.subject_still`` path is looked up: beside the profile that set it, then the take."""
    where = Path(str(ctx.profile.source.get("thumbnails.subject_still") or ""))
    bases = [where.parent] if where.is_file() else []
    return [*bases, ctx.take]


def _still_files(ctx: Ctx) -> list[Path]:
    return [path for _written, path in subject_still.resolve(ctx.p("thumbnails.subject_still", []), _still_bases(ctx)) if path]


def _key_values(ctx: Ctx, values: dict) -> dict:
    if ctx.p("thumbnails.count", 0) and not _safe_title(ctx, _title(ctx)):
        values = {**values, "title": "none: no words"}  # such covers once carried a stand-in; no others are made again
    elif ctx.p("thumbnails.count", 0) and (why := _title_needs_context(ctx, _title(ctx))):
        values = {**values, "title_works": why}
    if not ctx.p("thumbnails.count", 0) or ctx.p("thumbnails.style") in ("band", "poster"):
        return values
    if ctx.p("thumbnails.provider_plate", True):
        provider, _ = image_ready(ctx, local_only=True, prompted=True)
        ready = ctx._shared.get("tool_ready", {}).get("a local scene model")
        return {**values, "scene_provider": provider, "scene_ready": ready}
    return values


def _inputs(ctx: Ctx) -> list[Path]:
    names = ("edl", "ingest", "analysis", "picture", "redact", "scan", "words")
    optional = [ctx.w(name) for name in ("graphics.json", "broll.json", "screen.json") if ctx.w(name).is_file()]
    extra = [_matte_fp_file(ctx)] if int(ctx.p("thumbnails.count", 0) or 0) > 0 else []
    return (
        [ctx.w(f"{name}.json") for name in names]
        + optional
        + [ctx.o("meta.json"), ctx.take / TAKE_EDITS.removeprefix("<take>/")]
        + extra
        + _still_files(ctx)
    )


def _out_windows_to_src(pieces: list[dict], t0: float, t1: float) -> list[tuple[float, float]]:
    out, at = [], 0.0
    for piece in pieces:
        out0 = float(piece.get("out0", at))
        out1 = float(piece.get("out1", out0 + piece["src1"] - piece["src0"]))
        at = out1
        start, end = max(t0, out0), min(t1, out1)
        if end > start:
            out.append((piece["src0"] + start - out0, piece["src0"] + end - out0))
    return out


def _title_needs_context(ctx: Ctx, title: str) -> str | None:
    """Why the title is no headline for a picture that nobody presents. A title that a person or the storyboard gave always
    is one; one taken from the talk, from a folder's name or written by a model only when a stranger understands it."""
    copy = read_artifact(ctx.w("copy.json"), "copy") if ctx.w("copy.json").exists() else {}
    source = copy.get("title_source") or {}
    if not title or source.get("tier", "profile") in ("profile", "storyboard"):
        return None
    return needs_context(title) or nobody_does_it(title)


PEAK_OVER = 2.0  # times the usual movement of the edit's pictures


def _peaks(pieces: list[dict], rush: dict) -> list[tuple[float, float]]:
    """Take-time spans where the most happens: the loud moments the cut kept, and in each piece the second with the most
    movement when that is far over the usual. A camera cut is a change of picture, not movement."""
    spans = [(float(p["src0"]), float(p["src1"])) for p in pieces if p.get("loud")]
    cuts = [float(scene["t"]) for scene in rush.get("scenes") or []]
    moves = [
        (float(a["value"] or 0.0), float(a["t"]))
        for a in rush.get("activity") or []
        if not any(abs(float(a["t"]) - cut) <= 1.0 for cut in cuts)
    ]
    inside = [[m for m in moves if p["src0"] <= m[1] <= p["src1"]] for p in pieces]
    usual = float(np.median([value for part in inside for value, _t in part] or [0.0]))
    for part in inside:
        if part and (most := max(part))[0] > max(PEAK_OVER * usual, 0.01):
            spans.append((most[1] - 0.5, most[1] + 0.5))
    return spans


def redaction_windows(ctx: Ctx, pieces: list[dict]) -> list[tuple[float, float]]:
    """Source spans no candidate may come from: the blurred moments, and every prohibited span (a sentence the scan
    dropped, a redaction), which the whole-take search would otherwise reach (INV-44)."""
    out: list[tuple[float, float]] = list(privacy.prohibited_spans(ctx))
    for box in redact.load(ctx):
        out += _out_windows_to_src(pieces, float(box["t0"]), float(box["t1"]))
    return out


def usable(t: float, pieces: list[dict], redacted: list[tuple[float, float]], margin: float = 0.2) -> bool:
    return any(piece["src0"] + margin <= t <= piece["src1"] - margin for piece in pieces) and not any(
        start - margin <= t <= end + margin for start, end in redacted
    )


def candidate_analysis(
    ctx: Ctx,
    edl: dict,
    ingest: dict,
    redacted: list[tuple[float, float]],
    role: str = "main",
    *,
    whole_take: bool = False,
) -> dict:
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    rush = dict(((analysis.get("rushes") or {}).get(role)) or {})
    offset = video_offset_s(ingest, role) if ingest.get(role) else float(rush.get("offset", 0.0) or 0.0)
    pieces = edl["pieces"]
    if not rush:
        activity = [
            {"t": round(t, 3), "value": 0.0} for piece in pieces for t in np.arange(piece["src0"] + 0.5, piece["src1"], 1.0)
        ]
        rush = {
            "rush": Path(ingest[role]).name,
            "offset": offset,
            "faces": [],
            "activity": activity,
            "face_reason": "no analysis",
        }
    allowed = (
        (lambda t: not any(start - 0.2 <= t <= end + 0.2 for start, end in redacted))
        if whole_take
        else (lambda t: usable(t, pieces, redacted))
    )
    bad = take_spans(rush, pad=0.2)  # damaged source frames make no picture
    for key in ("faces", "activity"):
        rush[key] = [s for s in rush.get(key) or [] if allowed(float(s["t"])) and not hits(bad, float(s["t"]), float(s["t"]))]
    return {"fps": analysis.get("fps", 1.0), "rushes": {role: rush}}


def presenter_role(ctx: Ctx, ingest: dict, analysis: dict) -> str:
    source = str(ctx.p("thumbnails.presenter_source", "auto") or "auto")
    camera = (analysis.get("rushes") or {}).get("cam") or {}
    camera_ok = bool(ingest.get("cam")) and any(sample.get("box") for sample in camera.get("faces") or [])
    return "cam" if camera_ok and source in ("auto", "cam") else "main"


def _screen_pieces(ctx: Ctx, edl: dict, ingest: dict) -> list[dict]:
    """Reuse moves decisions. Standalone thumbnail runs can predate the moves artifact."""
    from .moves import classify_pieces, decoded_size  # noqa: PLC0415

    screen = read_artifact(ctx.w("screen.json"), "screen") if ctx.w("screen.json").exists() else {}
    if "decisions" in screen:
        indices = screen_indices(screen["decisions"], from_dicts(edl["pieces"]))
        if indices is not None:
            return [edl["pieces"][i] for i in indices]
    role = main_role(ingest, ctx.p("picture.layout", "single"), ctx.p("screen.source", "auto"))
    path, offset, size = Path(ingest["main"]), video_offset_s(ingest, "main"), decoded_size(ingest)
    found = classify_pieces(path, offset, size, edl["pieces"], role)  # one decode for every piece
    return [p for p, (decision, _) in zip(edl["pieces"], found, strict=True) if decision["source"] == "screen"]


def context_frames(analysis: dict, rush: Path, count: int, words: list[dict] | None = None) -> list[float]:
    main = (analysis.get("rushes") or {}).get("main") or {}
    offset = float(main.get("offset") or 0.0)
    ranked = sorted(main.get("activity") or [], key=lambda row: (-float(row.get("value") or 0.0), float(row["t"])))
    picks: list[float] = []
    for row in ranked:
        value = round(float(row["t"]) + offset, 3)
        if all(abs(value - previous) >= 2.0 for previous in picks):
            picks.append(value)
        if len(picks) >= count:
            break
    return picks or pick_frames(analysis, rush, count, words=words)


def _face_at(track: list[dict], take_t: float) -> list[float] | None:
    near = [sample for sample in track if sample.get("box") and abs(float(sample["t"]) - take_t) <= FACE_NEAR_S]
    return min(near, key=lambda sample: abs(float(sample["t"]) - take_t))["box"] if near else None


def _title(ctx: Ctx) -> str:
    """The title of the video, or "" when it has none: the package stage's stand-in for a missing title is a name for a
    list of videos, never the words of a cover."""
    meta = read_artifact(ctx.o("meta.json"), "meta") if ctx.o("meta.json").exists() else {}
    title = str((meta.get("snippet") or {}).get("title") or "")
    return "" if title == NEUTRAL_TITLE else title


def _grab(src: str, at: float, dst: Path, exposure: str | dict = "", work_height: int = 0) -> Path:
    """The frame at ``at`` as a PNG; with ``work_height`` at most that many lines tall (aspect kept)."""
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{max(0.0, at):.3f}", "-i", src, "-frames:v", "1"]
    exposure = source_filter(exposure, at)
    filters = [f"scale=out_range=tv,setparams=range=tv,{exposure}"] if exposure else []
    if work_height > 0:
        filters.append(f"scale=-2:'min({int(work_height)},ih)'")
    if filters:
        cmd += ["-vf", ",".join(filters)]
    dst.unlink(missing_ok=True)  # ffmpeg writes nothing past the end: an older picture must not stand in for it
    run([*cmd, str(dst)])
    if not dst.is_file():
        raise RushesError(
            "stage_failed", f"{Path(src).name} has no picture at {max(0.0, at):.2f} s", fix="choose an earlier moment"
        )
    return dst


LAST_PICTURE_S = 1.0  # a recording's last picture may stand this long before its end


def _last_shown(src: Path, at: float, work: Path) -> float:
    """``at``, or the last moment before it that has a picture: sound often runs on a little longer."""
    for back in (0.0, 0.04, 0.1, 0.2, 0.5, LAST_PICTURE_S):
        with contextlib.suppress(RushesError):
            _grab(str(src), at - back, work / "last.png", work_height=90)
            return round(at - back, 3)
    return at


MAX_EDGE_HALO = 3.0  # mean luma lift (0-255) of a ring just outside the cut-out over the plate; thumbnails.max_edge_halo


def _hash_distance(left: int, right: int) -> int:
    return (left ^ right).bit_count()


def _expressions_distinct(row: dict, other: dict) -> bool:
    """The two picked frames show measurably different expressions, so a whole-frame hash (which cannot tell two
    expressions of one locked-off camera apart) need not also differ. True when the picker measured both apart in its
    first pass (``expression_distinct``; its fill pass keeps frames apart only in time), or when their expression
    records are at least `EXPRESSION_DISTANCE` apart. Merely having a measured face proves nothing."""
    if row.get("expression_distinct") and other.get("expression_distinct"):
        return True
    distance = expression_distance(row.get("expression"), other.get("expression"))
    return distance is not None and distance >= EXPRESSION_DISTANCE


def flattering_first(rows: list[dict]) -> list[dict]:
    """The picked rows a thumbnail may use, best first: when any frame passes `frame_flattering` (eyes open, mouth
    closed or smiling, face sharp; a manual pick always passes), only those; an unflattering frame (mid-word, eyes
    narrowed, face not measured) is never chosen over repeating a flattering one. With no flattering frame at all (no
    face measure), every row stays, in the picker's order, and the stage flags each card."""
    good = [row for row in rows if frame_flattering(row)[0]]
    return good or list(rows)


def speaker_rows(rows: list[dict]) -> list[dict]:
    """The rows a thumbnail may show the speaker on. Where the eyes were measured, only frames with open eyes and a clear
    expression (`frame_flattering`), even when that leaves none: the thumbnail then goes without the speaker. Where
    nothing could be measured on any frame, all of them stay, and the stage flags each card."""
    if not any(row.get("eye_open") is not None for row in rows):
        return list(rows)
    return [row for row in rows if "shot" in row or frame_flattering(row)[0]]


def expression_note(candidates: list[dict]) -> str | None:
    """Say when no picked frame shows an engaged expression. The picker ranks a smile (closed-mouth, or a grin that
    passes `real_smile`) above every neutral face, so when every measured pick is neutral the take had no usable smile
    and the cards say so instead of passing a flat face off as the best the take offers."""
    labels = [((row.get("score") or {}).get("expression") or {}).get("expression") for row in candidates]
    measured = [label for label in labels if label]
    if not measured or "smile" in measured:
        return None
    return "no engaged expression: no smiling frame passed the flattering checks, so every pick is a neutral face"


def _distinct_frames(
    rows: list[dict],
    rush: Path,
    work: Path,
    count: int,
    minimum: int,
    exposure: str | dict = "",
    work_height: int = 0,
    fault: Callable[[dict], str | None] = lambda _row: None,
    beside: list[dict] | None = None,
) -> list[dict]:
    """Check distinctness on a small preview. Extract only the winners at full resolution. ``fault(row)`` says why a frame
    is no clean picture. ``beside``: frames chosen before, which the new ones must differ from too."""
    before = [old for old in beside or [] if old.get("t") is not None]
    selected: list[dict] = list(before)
    for row in flattering_first(rows):
        at = float(row["t"])
        if "shot" not in row and any(abs(at - old["t"]) < 0.45 for old in selected):
            continue
        if fault(row):
            continue
        path = work / f"candidate-{len(selected) + 1}-{at:.3f}.png"
        value = None
        if minimum > 0 and "shot" not in row:
            _grab(str(rush), at, path, exposure, min(work_height or 180, 180))
            value = _phash(Image.open(path))
            if any(
                old["phash"] is not None and _hash_distance(value, old["phash"]) < minimum
                for old in selected
                if not _expressions_distinct(row, old["score"])
            ):
                path.unlink(missing_ok=True)
                continue
        _grab(str(rush), at, path, exposure)
        selected.append({"t": at, "path": path, "phash": value, "score": row})
        if len(selected) >= count + len(before):
            break
    return selected[len(before) :]


def _rough_colour(path: Path) -> str:
    rgb = np.asarray(Image.open(path).convert("RGB").resize((1, 1)), np.uint8)[0, 0]
    names = ("red", "green", "blue")
    if int(rgb.max()) - int(rgb.min()) < 24:
        return "dark neutral" if rgb.mean() < 100 else "light neutral"
    return f"mostly {names[int(np.argmax(rgb))]}"


def _plate_temperature(path: Path) -> int:
    """Vote by hue on a small grid, ignoring shadows and near-neutral pixels."""
    with Image.open(path) as image:
        hue, saturation, value = np.asarray(image.convert("RGB").resize((64, 64)).convert("HSV")).transpose(2, 0, 1)
    vivid = (saturation >= 55) & (value >= 45)
    warm = np.count_nonzero(vivid & ((hue <= 43) | (hue >= 244)))
    cool = np.count_nonzero(vivid & (hue >= 115) & (hue <= 180))
    if abs(warm - cool) < hue.size * 0.08:
        return 0
    return 1 if warm > cool else -1


def _temperature_plate(plates: dict[str, dict], preferred: str, lines: list[dict]) -> str:
    words = {word for line in lines for word in line["text"].upper().split()}
    cold = words.intersection({"COLD", "COLDER", "COLDEST", "COOL", "COOLER", "COOLED", "COOLING", "FREEZING", "FROZEN"})
    hot = words.intersection({"HOT", "HOTTER", "HOTTEST", "HEAT", "HEATED", "WARM", "WARMER", "WARMED", "WARMING"})
    if bool(cold) == bool(hot) or len(plates) == 1:
        return preferred
    wanted = -1 if cold else 1
    if _plate_temperature(plates[preferred]["path"]) != -wanted:
        return preferred
    # Prefer matching footage, then neutral footage, over a conflicting image.
    neutral = None
    for key, plate in plates.items():
        if key == preferred:
            continue
        temperature = _plate_temperature(plate["path"])
        if temperature == wanted:
            return key
        if temperature == 0 and neutral is None:
            neutral = key
    return neutral or preferred


def _plate_description(kind: str, path: Path, what: str) -> str:
    return f"{kind}, {_rough_colour(path)}, {what}"


def _cleared(ctx: Ctx, text: str) -> bool:
    return not scan_text(text, ctx.p("scan.secrets", True), ctx.p("scan.pii", True), ctx.p("scan.words"))


def _headline_words(
    ctx: Ctx, words: list[dict], windows: list[tuple[float, float]], redacted: list[tuple[float, float]]
) -> list[dict]:
    """A word must fit entirely inside a kept piece and touch no prohibited interval."""
    kept = []
    for word in words:
        start, end = float(word["t0"]), float(word["t1"])
        if not any(a <= start < end <= b for a, b in windows):
            continue
        if any(start < b and end > a for a, b in redacted):
            continue
        kept.append(word)
    # Cuts can join previously separate words into a sensitive phrase.
    return kept if _cleared(ctx, " ".join(str(w["w"]) for w in kept)) else []


def _safe_title(ctx: Ctx, title: str) -> str:
    """The title, or "" when the scan stops it: no other words take its place."""
    return title if _cleared(ctx, title) else ""


def _transcript_excerpt(words: list[dict], at: float, limit: int = 2400, whole: bool = False) -> str:
    """What is said around the frame; ``whole``: from the start, for a picture that alone does not tell the topic."""
    nearby = [str(row.get("w") or "") for row in words if whole or at - 12 <= float(row.get("t0") or 0) <= at + 12]
    return " ".join(nearby)[:limit]


def _onscreen_text(graphics: dict) -> list[str]:
    out = []
    for cue in graphics.get("cues") or []:
        params = cue.get("params") or {}
        text = " | ".join(str(params.get(key) or "").strip() for key in ("title", "subtitle", "text", "value") if params.get(key))
        if text:
            out.append(text[:500])
    return out[:20]


def _picture_notes(row: dict) -> list[str]:
    """What the measurements know of a picture that no model looks at, in words."""
    x, y = row.get("subject_at") or (0.5, 0.5)
    where = ("top " if y < 0.36 else "bottom " if y > 0.64 else "") + ("left" if x < 0.4 else "right" if x > 0.6 else "middle")
    return [
        "a whole picture of the footage, nobody presents it" if not row.get("portrait") else "a person in the footage",
        f"what draws the eye is at the {where}",
        "colours: " + ", ".join(row.get("tones") or ["muted"]),
        *(["the loudest moment of the video"] if row.get("loud") else []),
    ]


def _frame_notes(row: dict, earlier: list[str], pictures: bool = False) -> str:
    expression = row.get("expression") or {}
    parts = [
        f"picked at {float(row.get('t') or 0):.2f}s",
        f"eye openness {row.get('eye_open')}",
        f"smile {expression.get('smile')}",
    ]
    if "shot" in row:
        parts = [parts[0], f"headline room on the {row['headline_position']}"]
        parts += _picture_notes(row) if pictures else []
    if earlier:
        parts.append("earlier candidate headlines (choose different wording, plate, or side): " + "; ".join(earlier))
    return "; ".join(parts)


def _plain_alpha(frame: np.ndarray) -> np.ndarray:
    height, width = frame.shape[:2]
    mask = Image.new("L", (width, height), 0)
    margin = max(2, round(min(width, height) * 0.025))
    ImageDraw.Draw(mask).rounded_rectangle(
        (margin, margin, width - margin, height - margin), radius=max(8, height // 24), fill=255
    )
    return np.asarray(mask, np.float32) / 255.0


def _creative_record(result: Any) -> dict[str, Any]:
    successful = next((attempt for attempt in reversed(result.attempts) if attempt.get("ok")), {})
    return {
        "tier": result.source,
        "model": successful.get("model"),
        "attempts": result.attempts,
        "flags": result.flags,
    }


def _provider_enabled(ctx: Ctx) -> bool:
    settings = ctx.profile.section("generate")
    return (
        bool(ctx.p("thumbnails.provider_plate", True))
        and bool(settings.get("enabled"))
        and str(settings.get("provider") or "auto") != "none"
    )


def _plate_usable(path: Path, *, footage: bool) -> tuple[bool, str]:
    gate = getattr(assemble_module, "plate_usable", None)
    if not callable(gate):
        return True, "plate edge gate unavailable"
    try:
        result = gate(path, footage=footage)
    except (AttributeError, OSError, TypeError, ValueError) as error:
        return False, str(error)
    if isinstance(result, tuple) and len(result) >= 2:
        return bool(result[0]), str(result[1])
    return bool(result), "plate edge gate"


def _procedural_plate(ctx: Ctx, title: str, size: tuple[int, int], work: Path, index: int) -> Path:
    result = generate_image(
        f"abstract background plate for {title}",
        size,
        ctx={"generate": {"enabled": False}, "brand_values.accent_color": ctx.p("brand_values.accent_color", "#5965f2")},
        seed=index,
        cache_dir=work / "generated",
    )
    if result.path is None:
        raise RushesError("stage_failed", "the deterministic thumbnail plate could not be written")
    return result.path


def _offered_assets(
    ctx: Ctx,
    title: str,
    size: tuple[int, int],
    work: Path,
    index: int,
    broll: list[dict],
    context: list[Path],
    panel_choices: dict[Path, Any],
    unclean: Callable[[str, float], str | None] = frame_fault,
) -> tuple[dict[str, dict[str, Any]], dict[str, Path], list[dict], list[dict], list[str]]:
    notes: list[str] = []
    plates: dict[str, dict[str, Any]] = {}
    panels: dict[str, Path] = {}
    offered_plates: list[dict] = []
    offered_panels: list[dict] = []

    procedural = _procedural_plate(ctx, title, size, work, index)
    plates["procedural"] = {"path": procedural, "kind": "procedural"}
    offered_plates.append(
        {
            "id": "procedural",
            "kind": "procedural",
            "description": _plate_description("procedural plate", procedural, "abstract local background"),
        }
    )

    for position, row in enumerate(broll[:3], 1):
        if unclean(str(row["file"]), float(row["t"])):
            notes.append(f"broll-{position}: skipped, the frame is no clean picture")
            continue
        path = _grab(str(row["file"]), float(row["t"]), work / f"broll-{index}-{position}.png")
        asset_id = f"broll-{position}"
        usable_plate, reason = _plate_usable(path, footage=True)
        if not usable_plate:
            notes.append(f"{asset_id}: skipped unusable plate: {reason}")
            path.unlink(missing_ok=True)
            continue
        plates[asset_id] = {"path": path, "kind": "broll", "generated": row.get("generated")}
        offered_plates.append(
            {
                "id": asset_id,
                "kind": "broll",
                "description": _plate_description("edit B-roll", path, "a frame already used by the edit"),
            }
        )

    for position, path in enumerate(context[:3], 1):
        asset_id = f"screen-{position}"
        choice = panel_choices[path]
        if choice.crop is None:
            notes.append(f"{asset_id}: {choice.reason}")
            continue
        cropped_path = work / f"screen-{index}-{position}-panel-crop.png"
        Image.open(path).convert("RGB").crop(choice.crop).save(cropped_path)
        usable_plate, reason = _plate_usable(cropped_path, footage=True)
        if usable_plate:
            plates[asset_id] = {"path": cropped_path, "kind": "screen"}
            offered_plates.append(
                {
                    "id": asset_id,
                    "kind": "screen",
                    "description": _plate_description(
                        "screen panel crop", cropped_path, "privacy-checked content from the video's own screen recording"
                    ),
                }
            )
        else:
            notes.append(f"{asset_id}: skipped unusable plate: {reason}")
        panel_id = f"panel-{position}"
        panels[panel_id] = path
        offered_panels.append(
            {
                "id": panel_id,
                "description": _plate_description("screen panel", cropped_path, "privacy-checked main-source detail"),
            }
        )

    return plates, panels, offered_plates, offered_panels, notes


def _provider_plate(
    ctx: Ctx,
    topic: str,
    size: tuple[int, int],
    work: Path,
    cache: dict[str, Any],
) -> Any:
    if topic not in cache:
        log(f"INFO: thumbnails: plate prompt: {topic}")
        cache[topic] = generate_image(topic, size, ctx=ctx, seed=0, cache_dir=work / "generated-provider")
    return cache[topic]


def _gate_results(
    metrics: dict[str, Any],
    row: dict,
    face: bool,
    redacted: bool,
    duplicate_distance: int | None,
    minimum_distance: int,
    canvas_height: int,
    max_edge_halo: float = MAX_EDGE_HALO,
) -> dict[str, bool]:
    eye = row.get("eye_open")
    return {
        "face_present": face,
        "eyes_open": eye is not None
        and float(eye) >= float((row.get("limits") or {}).get("min_eye_open", LIMITS["min_eye_open"])),
        "redaction_privacy": not redacted,
        "legible_at_320": float(metrics["min_text_height_px_at_320"]) >= MIN_TEXT_HEIGHT_320,
        "skin_not_clipped": float(metrics["skin_clipped_fraction"]) <= 0.005,
        "text_not_clipped": not bool(metrics["text_clipped"]),
        "subject_vertical_edge": float(metrics.get("subject_straight_vertical_edge_px", 0)) < canvas_height * 0.12,
        "subject_not_bleeding": not bool(metrics["subject_bleeds_off_frame"]),
        "distinct_candidate": duplicate_distance is None or duplicate_distance >= minimum_distance,
        "edge_halo": float(metrics.get("edge_halo", 0.0)) <= max_edge_halo,
    }


def _subject_stills(
    ctx: Ctx, work: Path, rush: Path, faces: list[dict], offset: float, limits: dict[str, float], measured: Measured
) -> tuple[list[dict], list[dict]]:
    """Score every ``thumbnails.subject_still`` with the picker's gates: ``(candidates that passed, records of all)``.
    A record names the still as written, its hash, the verdict and the reason, and is kept in ``thumbnails.json``."""
    written_paths = subject_still.resolve(ctx.p("thumbnails.subject_still", []), _still_bases(ctx))
    if not written_paths:
        return [], []
    records: list[dict] = []
    todo: list[tuple[dict, Path]] = []
    for position, (written, path) in enumerate(written_paths, 1):
        record: dict[str, Any] = {"path": written, "accepted": False, "reason": None}
        records.append(record)
        if path is None:
            record["reason"] = "file not found (a relative path is read beside the profile, then in the take folder)"
            continue
        ok, why = subject_still.validate(path)
        record["sha256"] = subject_still.sha256_of(path)
        if not ok:
            record["reason"] = why
            continue
        todo.append((record, subject_still.working_copy(path, work / f"still-{position}.png")))
    for record in records:
        if record["reason"]:
            log(f"WARNING: thumbnails: subject still {record['path']} not used: {record['reason']}")
    if not todo:
        return [], records
    measure = default_measure()
    try:
        baseline = measured.ask(
            "levels",
            key_of(file_id(rush), faces, offset, measured_with()),
            lambda: subject_still.take_baseline(rush, faces, offset, measure),
        )
        candidates: list[dict] = []
        for record, copy in todo:
            verdict = subject_still.score(copy, measure, baseline, limits)
            record["accepted"] = bool(verdict["pass"])
            record["reason"] = verdict["reason"]
            record["scores"] = {k: v for k, v in verdict.items() if k not in ("pass", "reason", "limits")}
            if not verdict["pass"]:
                log(f"WARNING: thumbnails: subject still {record['path']} not used: {verdict['reason']}")
                continue
            image = Image.open(copy)
            candidates.append(
                {
                    "t": None,
                    "path": copy,
                    "phash": _phash(image),
                    "score": {**verdict, "total": verdict.get("total", 0.0)},
                    "subject_still": record,
                    "face_box": verdict["face_box_px"],
                }
            )
        return candidates, records
    finally:
        close = getattr(measure, "close", None)
        if close:
            close()


def _subject_source(candidate: dict, still_records: list[dict], role: str) -> dict[str, Any]:
    """Where the card's face came from and why: the supplied still (it passed every gate and is preferred) or a take
    frame (with the reason each supplied still was passed over, when there are any)."""
    still = candidate.get("subject_still")
    if still:
        return {
            "kind": "still",
            "path": still["path"],
            "sha256": still.get("sha256"),
            "reason": "supplied still: it passed every subject check, so it is preferred over a take frame",
        }
    source: dict[str, Any] = {"kind": "frame", "role": role, "source_t": candidate["t"]}
    if candidate["t"] is None:
        source["reason"] = "no usable face frame in the take"
    elif still_records:
        source["reason"] = "take frame: " + (
            "no supplied still passed the subject checks"
            if not any(record["accepted"] for record in still_records)
            else "every still that passed already has its own candidate"
        )
        source["stills_passed_over"] = [
            {"path": record["path"], "reason": record["reason"]} for record in still_records if not record["accepted"]
        ]
    else:
        source["reason"] = "best take frame"
    return source


def table(settings: dict, name: str) -> dict:
    """The ``[thumbnails.<name>]`` table out of ``ctx.profile.section("thumbnails")``: a profile file loads it
    flattened (``band.series_text``), a value set as a whole (``--set``, an API caller) is a dict; both merge, the
    flattened keys winning."""
    out = dict(settings.get(name) or {}) if isinstance(settings.get(name), dict) else {}
    prefix = name + "."
    out.update({key[len(prefix) :]: value for key, value in settings.items() if key.startswith(prefix)})
    return out


def thumbnail_style(setting: str, rows: list[dict], has_face: bool) -> str:
    """``face``, ``band`` or ``poster``: ``auto`` takes the headline band when the take has no presenter frame that
    passes the face gates (no face, or none flattering), else the face-led design."""
    if setting in ("face", "band", "poster"):
        return setting
    flattering = has_face and any(frame_flattering(row)[0] for row in rows)
    return "face" if flattering else "band"


def _band_frames(
    rows: list[dict],
    rush: Path,
    exposure: str | dict,
    broll: list[dict],
    work: Path,
    count: int,
    minimum: int,
    more: Callable[[int], list[dict]] | None = None,
    prepare: Callable[[dict], None] = lambda _item: None,
    fault: Callable[[dict], str | None] = lambda _row: None,
    unclean: Callable[[str, float], str | None] = frame_fault,
) -> tuple[list[dict], list[dict]]:
    """Up to ``count`` real frames for band thumbnails, presenter and footage alternating (presenter first) so the
    candidates differ in idea: flattering presenter picks at least ``MIN_GAP_S`` apart, then the edit's strongest
    B-roll frames that pass the plate gate, kept apart by perceptual hash. When those are too few, ``more(count)`` gives
    ranked frames of the edit's other shots. ``prepare(item)`` measures a frame (``item["worth"]``): one far weaker than the
    best gives its place to the next, and is returned in the second list. ``fault(row)`` says why a frame is no clean picture."""
    spare = count + SPARE_FRAMES if count > 1 else count
    flattering = [row for row in rows if frame_flattering(row)[0]]
    if any("shot" in row for row in rows):  # pictures have no measured expression: beside the person's own frame they stay
        flattering = [row for row in rows if row.get("manual") or "shot" in row]

    def presenter() -> Iterator[dict]:
        shown: list[float] = []
        for row in flattering or ([] if any(row.get("eye_open") is not None for row in rows) else rows):
            at = float(row["t"])
            if ("shot" in row or all(abs(at - old) >= MIN_GAP_S for old in shown)) and not fault(row):
                shown.append(at)
                yield {"t": at, "row": row, "kind": "presenter"}

    footage: list[dict] = []
    hashes: list[int] = []
    for position, row in enumerate(broll, 1):
        if unclean(str(row["file"]), float(row["t"])):
            continue
        path = _grab(str(row["file"]), float(row["t"]), work / f"band-broll-{position}.png")
        usable_frame, _reason = _plate_usable(path, footage=True)
        value = _phash(Image.open(path))
        if not usable_frame or any(_hash_distance(value, old) < minimum for old in hashes):
            path.unlink(missing_ok=True)
            continue
        hashes.append(value)
        made = row.get("generated")
        footage.append({"t": None, "path": path, "kind": "broll", "insert": row.get("insert"), "generated": made})
    picked: list[dict] = []
    left_out: list[dict] = []

    def pool() -> Iterator[dict]:
        for pair in itertools.zip_longest(presenter(), footage):
            yield from (item for item in pair if item is not None)
        if more is not None and len(picked) < count:
            rest = (row for row in more(count - len(picked)) if not fault(row))
            yield from ({"t": float(row["t"]), "row": row, "kind": "presenter"} for row in rest)

    own = None  # the person's own frame: a picture nearly the same as it is no second choice
    for tried, item in enumerate(itertools.islice(pool(), spare), 1):
        if item["kind"] == "presenter":
            item["path"] = _grab(str(rush), item["t"], work / f"band-{tried}-{item['t']:.3f}.png", exposure)
            if own is not None and "shot" in item["row"] and alike(own, _preview(item["path"]), minimum):
                continue
            if item["row"].get("manual"):
                own = _preview(item["path"])
        prepare(item)
        picked.append(item)
        marks = offer.weak_rows([x.get("worth") or {} for x in picked], [x["worth"] for x in left_out])
        left_out += [x for x, weak in zip(picked, marks, strict=True) if weak]
        picked = [x for x, weak in zip(picked, marks, strict=True) if not weak]
        if len(picked) >= count:
            break
    return picked, left_out


def _preview(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB").resize((24, 14)), np.float32)


OTHER_VIEWS = 8  # views of the best picture drawn to find one that looks different, strongest first
SPARE_FRAMES = 6  # other ranked frames tried for a picture whose words fit nowhere on the first one


def too_few_frames(have: int, count: int) -> str:
    """Said on every card when a take has fewer usable pictures than thumbnails asked for."""
    return f"only {have} distinct usable frame{'' if have == 1 else 's'} for {count} thumbnails: no picture is repeated"


STRONG_PORTRAIT = 0.3  # of `pictures.picture`: worth keeping when only the words need another place
WORDS_OVER_WRITING = "no words: they would lie over text that is burned into the footage"
NO_TITLE = "the video has no title, so its cover has no words: set package.title"
NO_MODEL = "no creative model answered: the headline comes from the edit's own cards or title"
NO_LINE = "no words: no line is clear to someone who has not seen the video, or another thumbnail has it"
NOT_IN_EDIT = "you chose this frame from the recording: it is not in the finished edit"
OWN_FAULT = "the frame you chose is no clean picture"
PRIVATE_MOMENT = "something private is said or shown at the moment you chose: another frame is used"
OUTSIDE = "a much better picture of the recording is not in the video: choose it if you want it"
WITHOUT_SPEAKER = "no speaker: no other frame shows open eyes and a clear expression"
FEW_PICTURES = "the rest of the edit is nearly the same picture, blurred, or too dark or bright"
FEW_PORTRAITS = "no other frame has a sharp face with open eyes, and no shot without a face gives a usable picture"


SCREEN_UNREAD = "the whole screen is shown: no text reader is installed to check a closer part for private words (ocr extra)"
SCREEN_PRIVATE = "the screen shows text that looks private: check it before you publish"


def _missing(ctx: Ctx, cards: list[dict], count: int, why: str, weak: list[str] | None = None) -> dict:
    """What the artifact says about fewer thumbnails than asked for: ``missing`` (one plain reason each) and ``summary`` (the
    result in one line, which the studio shows; empty when none is missing). ``weak``: what was wrong with each picture
    that was left out as too weak. Also the stage's notice."""
    wanted = range(len(cards) + 1, count + 1)
    reasons = [f"left out, too weak beside the best one: {what}" for what in weak or []][: len(wanted)]
    if weak:
        why = offer.too_weak(len(wanted))
    reasons += [f"no picture left for it: {why}"] * (len(wanted) - len(reasons))
    if wanted:
        ctx.events.notice("warning", f"thumbnails: {len(cards)} of {count} made: {why}", stage="thumbnails")
    return {
        "missing": [{"candidate": index, "reason": reason} for index, reason in zip(wanted, reasons, strict=True)],
        "summary": offer.made(len(cards), count, why),
    }


def _outside(ctx: Ctx, row: dict | None, rush: Path, offset: float, exposure: str | dict) -> dict:
    """What the artifact says about a much better frame that the edit left out (``outside``): its moment, a small picture
    and why it was not used. The person decides."""
    if row is None:
        return {}
    at = float(row["t"])
    picture = ctx.w(DIR) / "outside.jpg"
    _grab(str(rush), at, picture, exposure, 360)
    log(f"INFO: thumbnails: {OUTSIDE} (at {at - offset:.1f} s)")
    ctx.events.notice("notice", f"thumbnails: {OUTSIDE}", stage="thumbnails")
    where = picture.relative_to(ctx.outdir).as_posix()
    return {"outside": {"t": round(at - offset, 3), "picture": where, "why": OUTSIDE}}


OFFERED = 9  # good frames to choose from in the studio


def _offered_frames(
    ctx: Ctx, rows: list[dict], fault: Callable[[dict], str | None], rush: Path, offset: float, exposure: str | dict
) -> list[dict]:
    """The good frames a person can choose from, best first, each with a small picture (``frames`` in the artifact)."""
    folder = ctx.w(DIR) / "frames"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    offered: list[dict] = []
    for row in rows:
        at = float(row["t"])
        if len(offered) == OFFERED:
            break
        if fault(row):
            continue
        picture = _grab(str(rush), at, folder / f"{round(at * 1000)}.jpg", exposure, 270)
        offered.append({"t": round(at - offset, 3), "picture": picture.relative_to(ctx.outdir).as_posix()})
    return offered


def _said_weak(item: dict) -> str:
    """A picture that was left out: where it is and its main fault."""
    where = f"the insert {item['insert']}" if item.get("insert") else f"the picture at {float(item['t'] or 0):.1f} s"
    return f"{where}, {offer.fault(item['worth'])}"


def _leave_out_weak(cards: list[dict], own: Callable[[dict], bool]) -> list[str]:
    """Drop the composed designs far weaker than the best one, and close the gap in the file names. What was wrong with
    each: the measured limits it misses."""
    marks = offer.weak(
        [(card.get("score") or {}).get("total") for card in cards], [own(card) for card in cards], limit=offer.design_limit
    )
    if not any(marks):
        return []
    said = []
    kept = []
    for card, weak in zip(cards, marks, strict=True):
        path = Path(card["file"])
        if weak:
            failed = [name.replace("_", " ") for name, ok in card["score"]["gates"].items() if not ok]
            said.append("it misses " + ", ".join(failed) if failed else "its measurements are far lower")
            path.unlink(missing_ok=True)
            continue
        kept.append(card)
        place = path.with_name(f"thumbnail_{len(kept)}{path.suffix}")
        if place != path:
            path.replace(place)
            card["file"] = str(place)
    cards[:] = kept
    return said


def _cover_words(ctx: Ctx, style: str, text: str, title: str, canvas: tuple[int, int]) -> tuple[list[str], float]:
    """The words the covers will probably carry (the fixed headline, else the title) and how far they reach into the
    picture from the edge they sit at, so a frame is chosen with room for them."""
    from ..thumbs.band import BAND_HEIGHT, BAND_INSET, headline_words  # noqa: PLC0415
    from ..thumbs.poster import LOOKS, resolve_font, words_reach  # noqa: PLC0415

    poster = table(ctx.profile.section("thumbnails"), "poster")
    if style != "poster":
        series = text or str(table(ctx.profile.section("thumbnails"), "band").get("series_text") or "")
        return (series or title).replace("*", "").split(), BAND_INSET + BAND_HEIGHT + 0.03
    fixed = text or str(poster.get("text") or "")
    if not fixed:
        return title.split(), 0.47
    most = max(1, int(poster.get("max_words") or 3))
    look = str(poster.get("look") or "bold")
    look = look if look in LOOKS else "bold"
    words, _accent = headline_words([], fixed, title, most)
    font, _note = resolve_font(str(poster.get("font") or ctx.p("brand_values.font", "") or ""), ctx.profile.path.parent, look)
    return words, words_reach(words, font, canvas, look, max(most, len(words)))


def _cover_view(
    rgb: np.ndarray, canvas: tuple[int, int], detail: bool, faces: list[list[float]] | None = None
) -> tuple[int, int, int, int]:
    """The part of a frame that its cover shows. ``faces``: boxes in the frame's pixels."""
    from ..thumbs.band import cover_crop  # noqa: PLC0415
    from ..thumbs.poster import detail_crop  # noqa: PLC0415

    return detail_crop(rgb, canvas, faces or []) if detail else cover_crop(rgb.shape[1], rgb.shape[0], canvas, faces or [])


def _band_thumbnails(
    ctx: Ctx,
    *,
    rows: list[dict],
    rush: Path,
    exposure: str | dict,
    presenter: dict,
    offset: float,
    words: list[dict],
    graphics: dict,
    broll: list[dict],
    title: str,
    canvas: tuple[int, int],
    work: Path,
    count: int,
    fixed_text: str = "",
    style: str = "band",
    more: Callable[[int], list[dict]] | None = None,
    why_few: str = "",
    position: str = "auto",
    words_share: float = 0.47,
    unusable: list[dict] | None = None,
    pictures: bool = False,
    title_works: bool = True,
    fault: Callable[[dict], str | None] = lambda _row: None,
    unclean: Callable[[str, float], str | None] = frame_fault,
    given: dict | None = None,
    number: int = 1,
    line: tuple[list[str], set[int]] | None = None,
) -> tuple[list[dict], float, list[str]]:
    """The headline-band style (`rushes.thumbs.band`): one real frame per candidate, one band, one line; or, with
    ``style = "poster"``, the same frames with one to three big words straight on the picture (`rushes.thumbs.poster`).
    ``position`` and ``words_share``: where the headline may go and how far it reaches. ``pictures``: nobody presents the
    video, so a line must be clear without them; ``title_works``: whether the title is such a line. Returns the cards, the seconds spent
    drawing, and what was wrong with each picture left out as too weak. ``fixed_text``: the words a person typed, which are drawn as
    they are, in full, on every thumbnail. ``given``: only this frame, as thumbnail ``number``, with ``fixed_text``, else the
    words and accents of ``line``."""
    from ..thumbs.band import MAX_WORDS as BAND_WORDS  # noqa: PLC0415
    from ..thumbs.band import headline_words, render_band  # noqa: PLC0415
    from ..thumbs.cutout import detect_faces  # noqa: PLC0415
    from ..thumbs.poster import render_poster  # noqa: PLC0415

    settings = ctx.profile.section("thumbnails")
    band = table(settings, "band")
    poster = table(settings, "poster")
    if style == "poster":  # the poster's fixed text plays the series text's part
        band = {"series_text": str(poster.get("text") or "")}
        look = str(poster.get("look") or "bold")
        font_path, font_note = _poster_font(ctx, poster)
    face_track = [sample for sample in presenter.get("faces") or [] if sample.get("box")]
    minimum = int(settings.get("min_phash_distance", 10))
    places = {"auto": ("bottom", "top"), "wide": PLACES, "side": ("left", "right")}.get(position, (position,))
    closeup = style == "poster" and str(poster.get("crop") or "frame") == "detail"
    found_faces: dict[Path, list[list[float]]] = {}

    def faces_of(item: dict, image: Image.Image) -> list[list[float]]:
        """The faces on a frame, in its pixels."""
        if item["path"] in found_faces:
            return found_faces[item["path"]]
        detected = detect_faces(image)
        if "shot" in (item.get("row") or {}):
            detected = [box for box in detected or [] if len(box) < 5 or box[4] >= 0.7]
        faces = [
            [box[0] * image.width, box[1] * image.height, box[2] * image.width, box[3] * image.height] for box in detected or []
        ]
        if item["kind"] == "presenter" and not faces and (track := _face_at(face_track, float(item["t"]) - offset)):
            faces = [[track[0] * image.width, track[1] * image.height, track[2] * image.width, track[3] * image.height]]
        found_faces[item["path"]] = faces
        return faces

    found_text: dict[Path, list] = {}

    def text_of(item: dict, image: Image.Image) -> list:
        """The text burned into a picture of the edit, in its pixels. On a recorded screen text is the subject."""
        row = item.get("row") or {}
        if "shot" not in row or row.get("screen"):
            return []
        if item["path"] not in found_text:
            found_text[item["path"]] = burned.text_boxes(np.asarray(image, np.uint8))
        return found_text[item["path"]]

    def prepare(item: dict) -> None:
        """Measure a frame on the one scale of pictures, and show the best part of a recorded screen."""
        row = item.get("row") or {}
        if row.get("screen") or "strength" not in row:
            image = Image.open(item["path"]).convert("RGB")
            rgb = np.asarray(image, np.uint8)
            faces = faces_of(item, image)
            tallest = max((face[3] for face in faces), default=0) / image.height
            subject = max((tallest - SMALL_FACE) / (FULL_FACE - SMALL_FACE), row.get("portrait") or 0)
            if row.get("screen") and subject > 0.5:  # more a person than a screen: judged and framed as a picture of them
                item["row"] = row = {k: v for k, v in row.items() if k not in ("screen", "strength", "scene")}
        if row.get("screen"):
            lines = ocr_lines(image)
            parts = screen_part(rgb, lines, canvas, places, quality, height_share=words_share, private=is_private, faces=faces)
            if lines is None:
                item["note"] = SCREEN_UNREAD
            elif not parts:
                item["private"] = SCREEN_PRIVATE
            if parts:
                item["row"] = row = {**row, **parts[0]}
                item["parts"] = parts[1:]
        if "strength" not in row:
            shown = _cover_view(rgb, canvas, closeup, faces)
            row = {**offer.measure(rgb, shown, position, faces, quality, height_share=words_share), "manual": row.get("manual")}
        item["worth"] = row

    # a screen is judged on the part that shows, which takes reading it: not here
    faint = offer.weak_rows([{} if row.get("screen") else row for row in rows], rows)
    faint_rows = [row for row, weak in zip(rows, faint, strict=True) if weak]
    rows = [row for row, weak in zip(rows, faint, strict=True) if not weak]
    if given is not None:
        if "worth" not in given:
            prepare(given)
        frames, left_out = [given], []
    else:
        frames, left_out = _band_frames(rows, rush, exposure, broll, work, count, minimum, more, prepare, fault, unclean)
    if frames:  # without any, a drawn background and its own reason
        left_out += [{"t": row["t"], "worth": row} for row in [*faint_rows, *(unusable or [])]]
    notes: list[str] = []
    if style == "poster" and font_note:
        notes.append(font_note)
    if not frames:
        notes.append(f"no usable real frame ({why_few}): a drawn background was used")
        plate = _procedural_plate(ctx, title, canvas, work, 0)
        frames = [{"t": None, "path": plate, "kind": "procedural"}]
    if len(frames) < count and frames[0]["kind"] != "procedural" and not left_out:
        notes.append(too_few_frames(len(frames), count))
        log(f"WARNING: thumbnails: {notes[-1]}")
    cfg = ctx.profile.tree()
    max_words = max(1, int(poster.get("max_words") or 3)) if style == "poster" else BAND_WORDS
    cues = [
        cue
        for cue in graphics.get("cues") or []
        if not pictures or not any(needs_context(text) for text in card_texts([cue], "title-card"))
    ]
    fallbacks = fallback_headlines(cues, title if title_works else "", max_words)
    render_seconds = 0.0
    cards: list[dict] = []
    prior_headlines: list[str] = []
    prior_directions: list[dict[str, Any]] = []

    def render(item: dict, line_words: list[str], accent: set[int], layout: str = "own", ocr: bool = True) -> Any:
        """The style's ``own`` layout; ``auto``: at the freer edge; ``edge``: at the other edge; ``beside``: the words stacked next to the face."""
        beside = layout == "beside"
        image = Image.open(item["path"]).convert("RGB")
        picture = item.get("row") or {}
        # The place that hides least of the subject. A presenter's own frame has none: there the face decides.
        position = picture.get("headline_position")
        if position in ("left", "right") and style != "poster":
            position = None
        if layout == "edge":
            position = "bottom" if position == "top" else "top"
        faces = faces_of(item, image)
        shows = picture.get("view")
        box = shows and (
            round(shows[0] * image.width),
            round(shows[1] * image.height),
            round(shows[2] * image.width),
            round(shows[3] * image.height),
        )
        if style == "poster" or beside:
            return render_poster(
                np.asarray(image, np.uint8),
                canvas,
                line_words,
                accent,
                faces=faces,
                look=look if style == "poster" else "bold",
                position="side" if beside else "auto" if layout == "auto" else str(position or poster.get("position") or "auto"),
                accent=str((poster if style == "poster" else band).get("accent") or "auto"),
                font=font_path if style == "poster" else None,
                number=str(poster.get("number") or "") if style == "poster" else "",
                crop=str(poster.get("crop") or "frame") if style == "poster" else "frame",
                max_words=max(max_words, len(line_words)),  # already a phrase that fits, or the user's own words
                box=box,
                text_boxes=text_of(item, image) if line_words else None,
                ocr=ocr,
                exact=bool(fixed_text),
            )
        return render_band(
            np.asarray(image, np.uint8),
            canvas,
            line_words,
            accent,
            faces=faces,
            position="auto" if layout == "auto" else str(position or band.get("position") or "auto"),
            accent=str(band.get("accent") or "auto"),
            box=box,
            text_boxes=text_of(item, image) if line_words else None,
            ocr=ocr,
            exact=bool(fixed_text),
        )

    grabbed: dict[float, dict] = {}

    def spare_frames() -> Iterator[dict]:
        """The ranked frames no candidate shows, best first, at most ``SPARE_FRAMES`` of them."""
        shown = [float(f["t"]) for f in frames if f["t"] is not None]
        spare = [
            r
            for r in flattering_first(rows)
            if all(abs(float(r["t"]) - t) >= (0.001 if "shot" in r else MIN_GAP_S) for t in shown)
        ]
        spare = list(itertools.islice((r for r in spare if not fault(r)), SPARE_FRAMES))
        for row in spare:
            at = round(float(row["t"]), 3)
            if at not in grabbed:
                path = _grab(str(rush), row["t"], work / f"alternate-{at:.3f}.png", exposure)
                grabbed[at] = {"row": row, "kind": "presenter", "t": row["t"], "path": path}
                prepare(grabbed[at])
            if not offer.weak_rows([grabbed[at]["worth"]], [f.get("worth") or {} for f in frames])[0]:
                yield grabbed[at]

    face_gate = "clear_of_faces" if style == "poster" else "band_clear_of_faces"
    fixed_side = str((poster if style == "poster" else band).get("position") or "auto") != "auto"

    def passing(index: int, line_words: list[str], accent: set[int], given: bool) -> tuple[dict, Any, str | None]:
        """The frame, its picture and what had to change: the style's layout, the other edge, the words beside the face,
        the same on another frame, at last the picture without words. Words never ship over a face or over text burned
        into the footage, unless a person typed them for this thumbnail: those stay, and the failed gate says what they
        cover. ``given``: the user's own words; others never cost a card its picture for such a text."""
        item = frames[index - 1]
        first = render(item, line_words, accent)
        if all(first.gates.values()):
            return item, first, None
        failed = ", ".join(name.replace("_", " ") for name, ok in first.gates.items() if not ok)
        face = not first.gates[face_gate]
        writing = not first.gates["clear_of_burned_in_text"]
        covers = face or writing
        clear = None if covers else (item, first, None)
        # the first card may take another candidate's better picture; the others only frames nobody shows
        swaps = (
            [f for f in frames[index:] if f["kind"] == "presenter"] if index == 1 and "shot" in (item.get("row") or {}) else []
        )
        placed = bool((item.get("row") or {}).get("headline_position"))
        layouts = ["own", *(["auto"] if fixed_side or placed else []), "beside"] if covers else ["own"]
        if writing and not fixed_side:
            layouts.insert(1, "edge")
        portrait = ((item.get("row") or {}).get("portrait") or 0) >= STRONG_PORTRAIT and "shot" in item["row"]
        if portrait and not covers and not fixed_side:  # words hard to read there: its other edge before another picture
            layouts = ["own", "edge"]
        # the person's own frame is never exchanged for another
        own = (item.get("row") or {}).get("manual") or (writing and not face and not given)
        for other in [item] if own else itertools.chain([item], swaps, spare_frames()):
            for layout in layouts:
                if other is item and layout == "own":
                    continue
                trial = render(other, line_words, accent, layout)
                if layout == "beside" and trial.metrics["position"] not in ("left", "right"):
                    continue  # no room beside this face
                if not trial.gates.get(face_gate, trial.gates.get("clear_of_faces", True)):
                    continue
                if not trial.gates["clear_of_burned_in_text"]:
                    continue
                aside = trial.metrics["position"] if "position" in trial.metrics else None
                moved = "the words went beside the face" if aside in ("left", "right") else "the words moved to the other edge"
                how = "" if layout == "own" and aside not in ("left", "right") else moved
                how = ", ".join(x for x in ("" if other is item else "another frame was used", how) if x)
                found = other, trial, f"{how}: the first layout failed ({failed})"
                if all(trial.gates.values()):
                    frames[:] = [other if f is item else item if f is other else f for f in frames]
                    return found
                clear = clear or found
        if clear:
            frames[:] = [clear[0] if f is item else item if f is clear[0] else f for f in frames]
            return clear
        if fixed_text:
            return item, first, None
        if not face:
            return item, render(item, [], set()), WORDS_OVER_WRITING
        return item, render(item, [], set()), "no words: on every frame tried they would cover the face"

    def words_for(index: int, item: dict) -> tuple[list[str], set[int], Any, str]:
        """The headline of a card: its words, the accent words, who wrote it, and the fixed text when there is one."""
        if fixed_text:
            return fixed_text.split(), set(), CreativeResult(None, "fixed"), fixed_text
        if given is not None:
            words_now, marks = line or ([], set())
            return words_now, marks, CreativeResult(None, "fixed"), " ".join(words_now)
        request = CreativeRequest(
            title=title,
            transcript_excerpt=_transcript_excerpt(words, float(item["t"] or 0.0), whole=pictures),
            onscreen_text=_onscreen_text(graphics),
            frame_notes=_frame_notes(item.get("row") or {}, [text for text in prior_headlines if text], pictures),
            canvas={"width": canvas[0], "height": canvas[1]},
            send_frames=False,
            frames=[],
            earlier_candidates=[d for d in prior_directions if d["headline"]],
            person=not pictures,
        )
        series = str(band.get("series_text") or "")
        # A fixed headline leaves a model nothing to write, and a local one can take minutes to answer.
        creative = CreativeResult(None, "fixed") if series else write_creative(cfg, request)
        if series or (creative.brief and creative.source != "fallback"):
            lines = list((creative.brief or {}).get("lines") or [])
            line_words, accent = headline_words(lines, series, title, max_words)
            said = [word for line in lines for word in str(line.get("text") or "").split()]
            if not series and len(line_words) < len(said) and says_nothing(" ".join(line_words)):
                line_words, accent = [], set()  # a good line that had to be shortened to a scrap
        elif pictures and index > len(fallbacks):  # each line once: the other pictures stand alone
            line_words, accent = [], set()
        else:
            line_words, accent = fallbacks[(index - 1) % len(fallbacks)]
        used = [word_key(text) for text in prior_headlines]
        if not series and line_words and word_key(" ".join(line_words)) in used:
            fresh = transcript_headline(request, taken=lambda text: word_key(text) in used)  # noqa: B023 - used at once
            line_words, accent = [], set()
            if fresh and len(" ".join(line["text"] for line in fresh["lines"]).split()) <= max_words:
                line_words, accent = headline_words(fresh["lines"], "", title, max_words)
        if not _cleared(ctx, " ".join(line_words)):
            creative = CreativeResult(None, "fallback", flags=["headline blocked by scan"])
            line_words, accent = [], set()
        if lacks := typed.letters_missing(" ".join(line_words), font_path if style == "poster" else typed.ANTON):
            notes.append(f"no words: no font on this computer has {' '.join(lacks[:8])}")
            line_words, accent = [], set()
        return line_words, accent, creative, series

    def another_view(line_words: list[str], accent: set[int]) -> tuple[dict, Any, str] | None:
        """The best picture once more, for the place of a weak one: another part of it or the words elsewhere, when that is
        strong, passes every gate and looks really different from every card."""
        shown = [frame for frame in frames if (frame.get("worth") or {}).get("strength") is not None]
        if not shown or not line_words:
            return None
        base = max(shown, key=lambda frame: frame["worth"]["strength"])
        row = base.get("row") or {}
        image = Image.open(base["path"]).convert("RGB")
        rgb = np.asarray(image, np.uint8)
        faces = faces_of(base, image)
        view = [v * size for v, size in zip(base["worth"]["view"], (*image.size, *image.size), strict=True)]
        now = tuple(round(v) for v in view)
        spots = tuple(place for place in places if style == "poster" or place in ("top", "bottom"))
        if row.get("screen"):  # only parts that were read: a closer one could enlarge private words
            tries = list(base.get("parts") or [])
            tried_views = [(now, place) for place in spots] if base["worth"].get("headline_position") else []
        else:
            tries = []
            tried_views = offer.other_views(rgb, now, _cover_view(rgb, canvas, False, []), faces, spots, closer=not closeup)
        for box, place in tried_views:
            seen = offer.measure(
                rgb, box, place, faces, quality, height_share=words_share, screen=bool(row.get("screen"))
            )  # fmt: skip
            tries.append(seen)
        weak = offer.weak_rows(tries, [frame["worth"] for frame in shown])
        strong = sorted((t for t, no in zip(tries, weak, strict=True) if not no), key=lambda t: -t["strength"])[:OTHER_VIEWS]
        drawn = []
        for record in strong:
            item = {
                **base,
                "row": {**row, "view": record["view"], "headline_position": record["headline_position"], "other_view": True},
            }
            item["worth"] = record
            made = render(item, line_words, accent, ocr=False)
            apart = min(offer.difference(made.image, old) for old in pictures_made)
            if apart > offer.MOSTLY and all(made.gates.values()):
                drawn.append((apart * record["strength"], item))
        for _rank, item in sorted(drawn, key=lambda pair: -pair[0]):
            made = render(item, line_words, accent)
            if all(made.gates.values()):
                return item, made, "another view of the best picture: the next picture was too weak"
        return None

    prints: set[str] = set()
    pictures_made: list[Image.Image] = []
    said_weak = [_said_weak(item) for item in left_out]
    # one more view of the best picture at most: a third look at one frame is no further choice
    for index in range(1, len(frames) + 1 + (len(frames) < count and bool(left_out))):
        item = frames[index - 1] if index <= len(frames) else frames[0]
        line_words, accent, creative, series = words_for(index, item)
        render_started = time.monotonic()
        if index <= len(frames):
            item, result, changed = passing(index, line_words, accent, bool(series))
        elif other := another_view(line_words, accent):
            item, result, changed = other
        else:
            render_seconds += time.monotonic() - render_started
            break
        pictures_made.append(result.image)
        line_words = list(result.brief["text"]["words"])
        render_seconds += time.monotonic() - render_started
        name = number + index - 1
        output = ctx.o(f"thumbnail_{name}.jpg")
        output.parent.mkdir(parents=True, exist_ok=True)
        result.image.save(output, quality=94, subsampling=0)
        brief_file = work / f"brief_{name}.json"
        brief_file.write_text(
            json.dumps({**result.brief, "frame": str(item["path"])}, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        headline = " ".join(line_words)
        prior_headlines.append(headline)
        prior_directions.append({"headline": headline, "plate": item["kind"], "subject_side": None, "mood": None})
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        if digest in prints:  # a still picture: two times, one image
            output.unlink()
            notes.append(too_few_frames(len(cards), count))
            for card in cards:
                card["notices"].append(notes[-1])
            log(f"WARNING: thumbnails: {notes[-1]}")
            break
        prints.add(digest)
        reasons = [
            help_.sentence if (help_ := gatehelp.lookup(name)) else name.replace("_", " ")
            for name, ok in result.gates.items()
            if not ok
        ]
        untitled = not title and not line_words and not changed
        if untitled and not pictures:  # a picture that nobody presents is complete without words: only a notice
            reasons.append(NO_TITLE)
        elif creative.source == "fallback" and not series and line_words and not pictures:  # there the line is clear alone
            reasons.append(NO_MODEL)
        if changed and changed.startswith("no words"):
            reasons.append(changed)
        if item.get("private"):
            reasons.append(item["private"])
        if own_fault := (item.get("row") or {}).get("fault"):
            reasons.append(own_fault)
        if item["kind"] == "procedural":
            reasons.append("no real frame: a drawn background was used")
        cards.append(
            {
                "file": str(output),
                "brief": str(brief_file),
                "source_t": item["t"],
                "generated": item.get("generated", False),
                "subject_role": None,
                "layout": style,
                "text": headline,
                "creative": _creative_record(creative),
                "cutout": None,
                "face_reason": None,
                "plates": [
                    {
                        "id": item["kind"],
                        "kind": item["kind"],
                        "description": _plate_description(item["kind"], Path(item["path"]), "the full-bleed frame"),
                    }
                ],
                "panels": [],
                "notices": [
                    *notes,
                    *([changed] if changed else []),
                    *([NO_TITLE] if untitled and pictures else []),
                    *([NO_MODEL] if pictures and creative.source == "fallback" and not series and line_words else []),
                    *([NO_LINE] if title and not line_words and not changed else []),
                    *([item["note"]] if item.get("note") else []),
                    *([] if (item.get("row") or {}).get("in_edit", True) else [NOT_IN_EDIT]),
                ],
                "compositor": result.metrics,
                "gate_results": result.metrics,
                "gates": result.gates,
                "pass": all(result.gates.values()),
                "needs_a_look": bool(reasons),
                "needs_a_look_reasons": reasons,
                "frame_scores": {**(item.get("worth") or {}), **(item.get("row") or {})},
                RECIPE: {
                    "item": item,
                    "line": [line_words, list(result.brief["text"].get("accent_words", []))],
                    "typed": fixed_text,
                },
            }
        )
    return cards, render_seconds, said_weak


def _line(recipe: dict) -> tuple[list[str], set[int]] | None:
    """The words of a finished cover and which of them are marked, for the same words on another picture."""
    return (list(recipe["line"][0]), set(recipe["line"][1])) if "line" in recipe else None


RECIPE = "recipe"  # of a card while it is made: what another version of it needs. Kept with the set, never in the artifact
NO_FACE_CHECK = "no face detector to check the generated scene (install it with `rushes models fetch --core`)"
SCENE_TRIES = 2  # seeds tried per concept before the next concept (a scene with a face in it is never used)


def _staged_request(title: str, words: list[dict], graphics: dict, size: tuple[int, int]) -> CreativeRequest:
    transcript = " ".join(str(row.get("w") or "") for row in words)
    return CreativeRequest(title, transcript, _onscreen_text(graphics), "", {"width": size[0], "height": size[1]})


def _scene(ctx: Ctx, prompt: str, size: tuple[int, int], seed: int, work: Path) -> tuple[Any, str | None]:
    """One generated scene and, when it cannot be used, why: no local model drew it, it shows a face (nobody is
    generated), or no face detector could look at it."""
    made = generate_image(prompt, size, ctx=ctx, seed=seed, cache_dir=work / "scenes", local_only=True, prompted=True)
    if made.path is None or made.provider == "none":
        return made, "; ".join(made.notices) or "no local image model drew the scene"
    faces = detect_faces(Image.open(made.path))
    if faces is None:
        return made, NO_FACE_CHECK
    if faces:
        return made, "the generated scene shows a face"
    return made, None


def _staged_thumbnails(
    ctx: Ctx,
    *,
    candidates: list[dict],
    title: str,
    words: list[dict],
    graphics: dict,
    size: tuple[int, int],
    work: Path,
    count: int,
    attempts: list[dict],
    fixed_text: str = "",
    next_frame: Callable[[dict], dict | None] = lambda _gone: None,
) -> tuple[list[dict] | None, str]:
    """The default when this machine can run it: concept, generated scene, the real presenter placed in it, a few
    words, checks, then rank. ``(None, why)`` when it cannot, so the stage keeps the frame-and-plate recipe."""
    if not bool(ctx.p("thumbnails.provider_plate", True)):
        return None, "thumbnails.provider_plate is false"
    ready, why = image_ready(ctx, local_only=True, prompted=True)
    if ready is None:
        return None, "no scene generator: " + "; ".join(why)
    request = _staged_request(title, words, graphics, size)
    concepts = write_concepts(ctx.profile.tree(), request)
    attempts.extend(concepts.attempts)
    if not concepts.concepts:
        return None, f"no concept: {concepts.reason}"
    cards: list[dict] = []
    problems: list[str] = []
    for position, concept in enumerate(concepts.concepts):
        index = len(cards)
        if index >= count:
            break
        if fixed_text:
            concept = {**concept, "words": fixed_text}
        if not _cleared(ctx, concept["words"]):
            concept = {**concept, "words": ""}
        panels = ("before", "scene") if concept["layout"] == "before_after" else ("scene",)
        for attempt in range(SCENE_TRIES):
            seed = index + 1 + 100 * attempt
            scenes = {}
            for panel in panels:
                prompt = scene_prompt(concept, panel)
                result, problem = _scene(ctx, prompt, size, seed, work)
                if problem:
                    problems.append(problem)
                    if result.provider == "none" or problem == NO_FACE_CHECK:
                        return cards or None, f"the scene generator failed: {problem}"
                    break
                scenes[panel] = {
                    "file": str(result.path),
                    "provider": result.provider,
                    "model": result.model,
                    "version": result.version,
                    "seed": result.seed,
                    "prompt": prompt,
                    "generated": True,
                }
            if len(scenes) == len(panels):
                origin = concepts.origins[position] if concepts.origins else {"tier": concepts.source, "model": None}
                creative = {**origin, "attempts": attempts, "flags": []}
                frame, why_not = candidates[index], list(problems)
                card = _staged_card(ctx, frame, size, work, index, concept, scenes, creative, why_not)
                while broken := _broken(card):
                    # the next best frame, and at last the scene without the speaker
                    frame = next_frame(frame) or {**frame, "cutout": None}
                    why_not = [*why_not, f"{_instead(frame)}: {broken}"]
                    card = _staged_card(ctx, frame, size, work, index, concept, scenes, creative, why_not)
                cards.append(card)
                problems = []
                break
    if len(cards) < count:
        why = "no usable scene: " + "; ".join(dict.fromkeys(problems)) if problems else "too few distinct concepts"
        return cards or None, why
    tiers = ", ".join(dict.fromkeys(card["creative"]["tier"] for card in cards))
    return cards, f"staged scenes by {ready}, concepts from {tiers}"


def _broken(card: dict) -> str | None:
    """Why a finished card with a cut-out person must not be shown: its head is not whole, or its edge is not clean."""
    if not card.get("cutout"):
        return None
    if card["compositor"].get("head_fault"):
        return str(card["compositor"]["head_fault"])
    failed = [name for name in ("edge_halo", "no_cutout_halo", "subject_vertical_edge") if card["gates"].get(name) is False]
    return "the edge of the cut-out is not clean" if failed else None


def _instead(candidate: dict) -> str:
    return "the next best frame was used" if candidate.get("cutout") else "the picture goes without a cut-out"


def _staged_card(
    ctx: Ctx,
    candidate: dict,
    size: tuple[int, int],
    work: Path,
    index: int,
    concept: dict,
    scenes: dict,
    creative: dict,
    problems: list[str],
    *,
    repeat: bool = False,
) -> dict:
    """Compose and check a card using already face-checked scene files."""
    settings = ctx.profile.section("thumbnails")
    score_limits = table(settings, "score")
    limits = {
        **staged_module.LIMITS,
        **{key: float(score_limits[key]) for key in ("min_text_px_320", "min_text_contrast") if key in score_limits},
        "max_edge_halo": float(settings.get("max_edge_halo", MAX_EDGE_HALO)),
    }
    cutout = candidate.get("cutout")
    person = None
    notices = list(dict.fromkeys(problems))
    if repeat or concept["person"] != "none":
        if cutout is not None and not candidate.get("cutout_reason") and (cutout[1] or {}).get("face"):
            rgba = np.asarray(Image.open(cutout[0]).convert("RGBA"))
            person = staged_module.Person(rgba[..., :3], rgba[..., 3].astype(np.float32) / 255, tuple(cutout[1]["face"]))
        else:
            notices.append("no cut-out of the presenter for this concept: the scene stands alone")
    if repeat and person is not None and concept["person"] == "none":
        notices.append("placed the presenter on the main scene for this repeat")
        scenes = {"scene": scenes["scene"]}
    if "before" in scenes:
        composite = staged_module.compose_before_after(
            Image.open(scenes["before"]["file"]), Image.open(scenes["scene"]["file"]), concept["words"], size
        )
    else:
        side = concept["person"] if person is not None else "none"
        if person is not None and side == "none":
            side = "left"
        composite = staged_module.compose_scene(Image.open(scenes["scene"]["file"]), person, concept["words"], side, size)
    output = ctx.o(f"thumbnail_{index + 1}.jpg")
    output.parent.mkdir(parents=True, exist_ok=True)
    composite.image.save(output, quality=94, subsampling=0)
    gates = staged_module.checks(composite, limits)
    if person is not None and "before" not in scenes:
        x, y, w, h = composite.metrics["face_box"]
        composite.metrics["head_fault"] = head_fault(composite.masks["subject"], [x, y, w, h])
        gates["head_whole"] = composite.metrics["head_fault"] is None
    layout = Layout(
        composite.words,
        composite.metrics.get("text_px_at_320"),
        composite.masks.get("text"),
        composite.masks.get("subject"),
        composite.masks.get("face"),
    )
    shown = person is not None and "before" not in scenes  # the presenter's real face is in the picture
    # no words is a choice here, not a failed headline
    looks = expression_value(candidate.get("score")) if shown else None
    feed = score_candidate(composite.image, layout, score_limits, expression=looks, wordless=not composite.words)
    if "subject" not in composite.masks:  # the scene is the subject: study() judges it (one large subject)
        for gate in ("subject_contrast", "saliency_on_focus"):
            feed["gates"].pop(gate, None)
    outlier = study(composite.image, layout=composite.layout, words=composite.words, text=composite.masks.get("text"))
    feed["study"] = outlier
    # a scene alone without words has nothing that is measured at feed size: what is left of its score is the study
    measured = bool(composite.words) or "subject" in composite.masks
    feed["total"] = round((float(feed["total"]) + float(outlier["total"])) / 2, 4) if measured else outlier["total"]
    gates.update(feed["gates"])
    reasons = [staged_module.REASONS[name] for name, ok in gates.items() if not ok and name in staged_module.REASONS]
    reasons += [f"feed-size gate failed: {name.replace('_', ' ')}" for name, ok in feed["gates"].items() if not ok]
    record = {
        "concept": concept,
        "creative": creative,
        "scenes": scenes,
        "side": composite.side,
        "metrics": {key: value for key, value in composite.metrics.items()},
        "notes": composite.notes,
    }
    record_file = work / f"staged_{index + 1}.json"
    record_file.write_text(json.dumps(record, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return {
        "file": str(output),
        "brief": str(record_file),
        "source_t": candidate.get("t") if person is not None else None,
        "generated": True,
        "subject_role": None,
        "layout": composite.layout,
        "text": composite.words,
        "creative": creative,
        "cutout": cutout[1] if person is not None and cutout else None,
        "face_reason": None if person is not None else "no person in this concept",
        "plates": [
            {
                "id": panel,
                "kind": "generated-scene",
                "description": record["scenes"][panel]["prompt"],
                "prompt": record["scenes"][panel]["prompt"],
            }
            for panel in scenes
        ],
        "panels": [],
        "notices": list(dict.fromkeys([*notices, *composite.notes])),
        "compositor": record["metrics"],
        "gate_results": record["metrics"],
        "gates": gates,
        "pass": all(gates.values()),
        "needs_a_look": bool(reasons),
        "needs_a_look_reasons": list(dict.fromkeys(reasons)),
        "score": feed,
        "staged": {"concept": concept, "scenes": record["scenes"], "side": composite.side},
        RECIPE: {"candidate": candidate, "scenes": scenes, "repeat": repeat},
        "concept_key": {
            "frame": candidate.get("t") if person is not None else None,
            "plate": " | ".join(record["scenes"][panel]["prompt"] for panel in scenes),
            "headline": composite.words,
            "side": composite.side,
        },
    }


def _number_briefs(cards: list[dict], work: Path) -> None:
    """Give each brief the number of its thumbnail. A set that was put in order, or lost a weak one, had the brief of one
    thumbnail under the number of another, and a change to that one wrote over it."""
    briefs = [(Path(card["brief"]).name.partition("_")[0], Path(card["brief"]).read_bytes()) for card in cards]
    for kind in ("brief", "staged"):
        for old in work.glob(f"{kind}_*.json"):
            drop(old)
    for number, (card, (kind, content)) in enumerate(zip(cards, briefs, strict=True), 1):
        path = work / f"{kind}_{number}.json"
        path.write_bytes(content)
        card["brief"] = str(path)


def _readable_first(cards: list[dict]) -> None:
    """Promote a rendered card that passes the style's headline gates, keeping output names in order. Another view that took
    a weak picture's place never leads."""

    def readable(card: dict) -> bool:
        return not (card.get("frame_scores") or {}).get("other_view") and all(
            ok for name, ok in card["gates"].items() if name.startswith(("legible_", "readable_", "text_", "headline_"))
        )

    for index, card in enumerate(cards):
        if readable(card):
            if index:
                first = cards[0]
                a, b = Path(first["file"]), Path(card["file"])
                data = a.read_bytes()
                a.write_bytes(b.read_bytes())
                b.write_bytes(data)
                first["file"], card["file"] = card["file"], first["file"]
                cards[0], cards[index] = card, first
            break


CONCEPT_FIELDS = ("frame", "plate", "headline", "side")
MIN_CONCEPT_DIFFERENCES = 2


def concept_differences(a: dict, b: dict) -> int:
    """In how many of frame, plate or panel, headline and layout side two candidates differ (#304)."""
    count = 0
    for field in CONCEPT_FIELDS:
        left, right = a.get(field), b.get(field)
        if field == "headline":
            left, right = word_key(str(left or "")), word_key(str(right or ""))
        count += left != right
    return count


def _distinct_concepts(cards: list[dict]) -> None:
    """Gate ``distinct_concept``: every candidate differs from each earlier one in at least two concept fields."""
    for index, card in enumerate(cards):
        key = card.get("concept_key")
        if key is None:
            continue
        close = [
            position
            for position, other in enumerate(cards[:index], 1)
            if other.get("concept_key") is not None and concept_differences(key, other["concept_key"]) < MIN_CONCEPT_DIFFERENCES
        ]
        card["gates"]["distinct_concept"] = not close
        if close:
            card["pass"] = False
            card["needs_a_look"] = True
            card["needs_a_look_reasons"] = list(
                dict.fromkeys(
                    [
                        *card["needs_a_look_reasons"],
                        f"too close to candidate {close[0]}: differs in fewer than two of frame, plate, headline, side",
                    ]
                )
            )


def _record_scores(ctx: Ctx, cards: list[dict], verdict: dict) -> None:
    """Each candidate's scores in ``work/thumbs/decisions.json`` (``rushes.decisions/1``), for review (#304). The run's
    shared ``work/decisions.json`` is not this stage's to write: thumbnails runs beside other stages (ADR 0020) and
    writes only its own footprint."""
    decisions.record(
        ctx.w("thumbs"),
        {
            "id": "thumbnails:scores",
            "stage": "thumbnails",
            "kind": "thumbnail_scores",
            "reason": "feed-size score, its expression term, rank and the pairwise judge's choice",
            "candidates": [
                {
                    "file": Path(card["file"]).name,
                    "total": (card.get("score") or {}).get("total"),
                    "rank": (card.get("score") or {}).get("rank"),
                    "metrics": (card.get("score") or {}).get("metrics"),
                    "judged_best": card.get("judged_best", False),
                    "pass": card.get("pass"),
                }
                for card in cards
            ],
            "judge": {"method": verdict.get("method"), "best": verdict.get("best"), "flags": verdict.get("flags")},
        },
    )


def _promised(cards: list[dict], title: str, cfg: dict) -> dict:
    """Words, picture and title of every card, judged together once (#1046): gate ``one_promise``."""
    verdict = judge_promises(cards, title, cfg)
    for card, row in zip(cards, verdict["candidates"], strict=True):
        card["gates"]["one_promise"] = row["one_promise"]
        if not row["one_promise"]:
            card["pass"] = False
            card["needs_a_look"] = True
            said = f"words, picture and title do not promise the same: {row['why']}"
            card["needs_a_look_reasons"] = list(dict.fromkeys([*card["needs_a_look_reasons"], said]))
    return verdict


def _judged(cards: list[dict], cfg: dict, timings: dict[str, float], title: str, pictures: bool = False) -> dict:
    """The pairwise judge's verdict (#117): mark the judged best card and flag it when it needs a look. Its wall-clock
    time counts as scoring in ``timings``, never in the verdict: the artifact holds results, which repeat run to run.
    ``pictures``: they come best first, and two that are equally good are no fault."""
    started = time.monotonic()
    promise = _promised(cards, title, cfg)
    verdict = {**judge_candidates(cards, cfg), "promise": promise}
    timings["score"] = timings.get("score", 0.0) + time.monotonic() - started
    for index, card in enumerate(cards):
        card["judged_best"] = index == verdict["best"]
    flags = [flag for flag in verdict["flags"] if not (pictures and flag.endswith("too close to call"))]
    if verdict["best"] is not None and flags:
        best = cards[verdict["best"]]
        best["needs_a_look"] = True
        best["needs_a_look_reasons"] = list(dict.fromkeys([*best.get("needs_a_look_reasons", []), *flags]))
    return verdict


def _elapsed(intervals: list[tuple[float, float]]) -> float:
    """Wall time spent in a step, counting overlapping slots once."""
    total = end = 0.0
    for start, stop in sorted(intervals):
        total += max(0.0, stop - max(start, end))
        end = max(end, stop)
    return total


READS = [
    "thumbnails",
    "qa.warn_only",
    "scan.secrets",
    "scan.pii",
    "scan.words",
    "cut.include",
    "graphics.callouts",
    "screen.source",
    "picture.layout",
    "generate",
    "llm",
    "brand_values",
    "skin.enabled",
    "skin.strength",
    "matte.enabled",
    "matte.engine",
    "matte.params",
    "plugins.allow",
    "hardware.accel",
    "hardware.max_memory_gb",
    "hardware.remote",
    "hardware.remote_families",
    "models.auto_fetch_core",
]
FREE_SPACE = "free some disk space and run again"
VERSION = 22


@stage(
    "thumbnails",
    edits=("thumbnail", "redact?"),
    version=VERSION,
    mem_gb=4.0,
    reads=READS,
    inputs=_inputs,
    key_values=_key_values,
    outputs=["out/thumbnails.json"],
    tool="ffmpeg",
    needs=[
        *(f"work/{name}.json" for name in ("edl", "ingest", "analysis", "picture", "redact", "scan", "words")),
        "work/screen.json",
        "work/graphics.json",
        "work/broll.json",
        "work/copy.json",
        "out/meta.json",
    ],
    writes=["work/followed/thumbnails.json", "work/thumbs/**", f"work/{MATTE_FP}", "out/thumbnail_*.jpg"],
)
def thumbnails(ctx: Ctx) -> None:
    """The set of thumbnails, and on top of it what a person changed on one of them."""
    ctx.events.set_lane("cpu")
    count = int(ctx.p("thumbnails.count"))
    work = ctx.w(DIR)
    work.mkdir(parents=True, exist_ok=True)
    asked = next(iter(pins.asks(ctx, "thumbnails")), None)
    if count <= 0:
        _clear(ctx, work)
        why_not = "this profile makes no thumbnails (thumbnails.count)"
        pins.record(ctx, "thumbnails", [pins.row(asked, "not_possible", why_not)] if asked else [])
        write_artifact(
            ctx.o("thumbnails.json"),
            "thumbnails",
            {"items": [], "lane": "cpu", "timings": {key: 0.0 for key in ("pick", "score", "cutout", "render")}},
        )
        return
    edit = ctx.edits().get("thumbnail") or {}
    changes = edit.get("candidates") or []
    edit, said = _possible(ctx, edit)
    for why in said:
        log(f"WARNING: thumbnails: {why}")
    key, machine = _set_key(ctx, edit, asked)
    kept = None if "thumbnails" in ctx._shared.get("forced", ()) else load_set(work, key)
    if kept is None or not still_stands(work, key, kept["machines"], machine, changes):
        shown_last(work, key)  # also when this run is stopped
        before = _finished_before(ctx, work, key, edit, bool(changes)) if kept is None else {}
        _clear(ctx, work)
        doc, parts = _make(ctx, edit, asked)
        _take_over(ctx, work, doc, parts, before)
        try:
            save_set(work, ctx.outdir, key, machine, doc, parts)
        except OSError as error:
            raise RushesError(
                "stage_failed", f"the thumbnails could not be kept: {error.strerror or error}", fix=FREE_SPACE
            ) from error
        drop(work / "before")
        kept = load_set(work, key)
        still_stands(work, key, [machine], machine, changes)
    if kept is None:
        raise RushesError("stage_failed", "the thumbnails could not be kept", fix=FREE_SPACE)
    for card in kept["doc"]["items"]:  # the project may have been copied or renamed since
        card.update(_placed(ctx, work, card))
    doc = _with_changes(ctx, work, key, kept, changes)
    for card in doc["items"]:
        _say(card, said)
    put_shown_back(work, ctx.outdir, key, doc)
    for old in ctx.o("thumbnails.json").parent.glob("thumbnail_*.jpg"):  # of a set that had more
        if old.name not in {Path(card["file"]).name for card in doc["items"]}:
            drop(old)
    mine = [Path(card[name]) for card in doc["items"] for name in ("file", "brief")]
    claim(work, key, [*mine, *(ctx.outdir / name for name in shown(doc))])
    write_artifact(ctx.o("thumbnails.json"), "thumbnails", doc)
    if "staged" in kept["doc"]:
        _check_scene(ctx)


def _clear(ctx: Ctx, work: Path) -> None:
    for stale in work.glob("candidate-*"):
        if stale.is_dir():
            drop(stale)
    for old in [ctx.o("thumbnails.json"), *ctx.o("thumbnails.json").parent.glob("thumbnail_*.jpg")]:
        drop(old)


# Of the values the stage reads: what this computer can do now, and which programs and models help. Another worker or
# model is no reason to make the thumbnails again that nobody changed.
MACHINE = (
    "scene_",
    "hardware.",
    "llm.",
    "generate.",
    "matte.engine",
    "matte.params",
    "plugins.",
    "models.",
    "thumbnails.creative.",
)


def _as_json(path: Path) -> bytes:
    """A pattern for a path as JSON writes it between the quotes: other letters than English ones as they are, or by number."""
    forms = dict.fromkeys(
        json.dumps(str(path), ensure_ascii=ascii_only)[1:-1].encode(errors="replace") for ascii_only in (False, True)
    )
    return b"(?:" + b"|".join(map(re.escape, forms)) + b")"


def _project_folders(ctx: Ctx, main: Path, files: list[bytes]) -> list[tuple[Path, bytes]]:
    """The folder of this project, now and before it was copied or renamed, and what stands for it. A step that was not
    done again still names the earlier one in its ``files``: it is where the recording was, or what stands before the run's
    own folder, or it was noted by an earlier run (`places`). The run's folder lies in the project and needs no name of its
    own; only one that was put somewhere else does."""
    found = [ctx.take]
    # the recording may lie in a folder of the project: the outermost one, as another file of its name may lie further in
    inside = [parent for parent in main.parents if (ctx.take / main.relative_to(parent)).is_file()]
    beside = [] if main.is_relative_to(ctx.take) or inside else [main.parent]  # a guess, for this run only
    found += [] if main.is_relative_to(ctx.take) else inside[-1:]
    if not ctx.outdir.is_relative_to(ctx.take):
        return [*((folder, b"<project>") for folder in [*found, *beside]), (ctx.outdir, b"<run>")]
    run, sep = _as_json(ctx.outdir.relative_to(ctx.take)), _as_json(Path(os.sep))
    named = re.compile(rb'"((?:[^"\\]|\\.)*?)' + sep + run + sep + rb'((?:[^"\\]|\\.)*)"')
    for before, name in {match for data in files for match in named.findall(data)}:
        folder, file = (Path(json.loads(b'"' + part + b'"')) for part in (before, name))
        here, there = ctx.outdir / file, folder / ctx.outdir.relative_to(ctx.take) / file
        # else it is of another project
        if folder.is_absolute() and here.exists() and (not there.exists() or file_id(here) == file_id(there)):
            found.append(folder)
    every = {*places(ctx.w(DIR), found), *beside}  # one may lie in the other: the longer name first
    return [(folder, b"<project>") for folder in sorted(every, key=lambda folder: (-len(str(folder)), str(folder)))]


def _set_key(ctx: Ctx, edit: dict, asked: dict | None) -> tuple[str, str]:
    """What the set stands for: everything the person controls, but the changes to one thumbnail. Beside it the state of
    this machine and of the program, which no change of theirs touches."""
    values = _key_values(ctx, ctx.profile.subset(READS))
    edits, matte = ctx.take / TAKE_EDITS.removeprefix("<take>/"), ctx.w(MATTE_FP)
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    read = {path: path.read_bytes() if path.is_file() else None for path in _inputs(ctx)}
    folders = _project_folders(ctx, Path(ingest["main"]), [data for data in read.values() if data])
    # never a longer name that starts the same
    named = [(re.compile(_as_json(folder) + rb'(?=[/\\"])'), name) for folder, name in folders]

    def content(data: bytes) -> str:
        """The file without the name of this project's folder: a renamed or copied project is the same one."""
        for place, name in named:
            data = place.sub(name, data)
        return hashlib.sha256(data).hexdigest()

    files = {path: None if data is None else content(data) for path, data in read.items()}
    footage = [file_id(ingest[role]) for role in ("main", "cam") if ingest.get(role)]
    of_machine = {name: values.pop(name) for name in sorted(values) if name.startswith(MACHINE)}
    machine = [code_fingerprint(__name__), files.pop(matte, None), of_machine]
    inputs = [[path.name, content] for path, content in files.items() if path != edits]
    whole = {name: edit.get(name) for name in ("text", "frame")}
    return digest(VERSION, values, inputs, footage, whole, asked), digest(machine)


def first_font(ctx: Ctx) -> Path:
    """The font the thumbnails of this profile are set in, before another one steps in for a letter it lacks."""
    if ctx.p("thumbnails.style") != "poster":
        return typed.ANTON
    return _poster_font(ctx, table(ctx.profile.section("thumbnails"), "poster"))[0]


def _poster_font(ctx: Ctx, poster: dict) -> tuple[Path, str | None]:
    from ..thumbs.poster import LOOKS, resolve_font  # noqa: PLC0415

    look = str(poster.get("look") or "bold")
    name = str(poster.get("font") or ctx.p("brand_values.font", "") or "")
    return resolve_font(name, ctx.profile.path.parent, look if look in LOOKS else "bold")


def words_fault(ctx: Ctx, text: str) -> str | None:
    """Why these words of a person cannot go on a thumbnail of this video."""
    scan = {name: ctx.p(f"scan.{key}", True) for name, key in (("secrets", "secrets"), ("pii", "pii"))}
    return typed.words_fault(text, first_font(ctx), **scan, words=ctx.p("scan.words"))


def moment_fault(ctx: Ctx, at: float) -> str | None:
    """Why the moment ``at`` (seconds of the take) has no picture for a thumbnail of this video."""
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    role = presenter_role(ctx, ingest, analysis)
    offset = float(candidate_analysis(ctx, {"pieces": []}, ingest, [], role)["rushes"][role].get("offset") or 0.0)
    try:
        found = media.probe(ingest[role])
        length = media.picture_end(found) or media.format_duration(found, ingest[role])
    except (OSError, ValueError, RushesError, subprocess.SubprocessError):  # it cannot be read here: the step says so
        return None
    if why := typed.moment_fault(at, max(0.0, -offset), length - offset):
        return why
    if ctx.w("edl.json").exists():
        private = redaction_windows(ctx, read_artifact(ctx.w("edl.json"), "edl")["pieces"])
        if any(a <= at <= b for a, b in private):
            return PRIVATE_MOMENT
    return None


NO_PICTURE = "this thumbnail is a made scene and shows no picture of the recording: change its words, or choose another one"


NO_LAYOUT = "this thumbnail was made in a fixed style: its layout and its idea cannot be changed"


def shows_no_frame(card: dict | None) -> bool:
    """Whether a thumbnail is a generated scene that was thought of without the speaker: no frame can be put into it."""
    concept = ((card or {}).get("staged") or {}).get("concept") or {}
    return concept.get("person") == "none" and (card or {}).get("source_t") is None


def _possible(ctx: Ctx, change: dict, card: dict | None = None) -> tuple[dict, list[str]]:
    """The words and the frame of ``change`` that can be used, and why the others cannot."""
    text, at = typed.clean(change.get("text")), change.get("frame")
    faults = [words_fault(ctx, text) if str(change.get("text") or "").strip() else None, None, None]
    if at is not None:
        faults[1] = moment_fault(ctx, float(at)) or (NO_PICTURE if shows_no_frame(card) else None)
    use = {} if not text or faults[0] else {"text": text}
    use |= {} if at is None or faults[1] else {"frame": float(at)}
    if change.get("format") or change.get("idea"):
        faults[2] = None if (card or {}).get("design") else NO_LAYOUT
        use |= {name: change[name] for name in ("format", "idea") if change.get(name) and not faults[2]}
    return use, [why for why in faults if why]


def _say(card: dict, reasons: list[str]) -> None:
    if reasons:
        card["needs_a_look"] = True
        card["needs_a_look_reasons"] = list(dict.fromkeys([*card["needs_a_look_reasons"], *reasons]))


def _placed(ctx: Ctx, work: Path, card: dict) -> dict[str, str]:
    """Where the two files of a thumbnail lie in this project."""
    return {"file": str(ctx.o(Path(card["file"]).name)), "brief": str(work / Path(card["brief"]).name)}


def _finished_before(ctx: Ctx, work: Path, key: str, edit: dict, single: bool) -> dict[int, tuple[dict, bytes, bytes]]:
    """The finished thumbnails, with their files, of a project whose kept set is damaged, or that has none because an older
    version made it: the ones that nobody changed must not be made again because of a change to another one. None when they
    are of an earlier recording or edit, or when a person asks something else of all of them now: without a set only a
    change to ``single`` ones speaks for the others, and only when they are what the settings ask for. They are copied to
    ``before`` first, so a stop while the set is made loses none."""
    sets, here, safe = work / SET, ctx.o("thumbnails.json"), work / "before"
    if "thumbnails" in ctx._shared.get("forced", ()) or "frame" in edit:
        return {}
    if not (sets / key).exists() and (not single or any(path.suffix != ".part" for path in sets.glob("*"))):
        return {}  # sets are kept, and none for this: something else is asked now
    folder = safe if (safe / "whole").is_file() and (safe / "whole").read_text(encoding="utf-8") == key else here.parent
    listed = folder / "thumbnails.json"
    ours = (ctx.take / TAKE_EDITS.removeprefix("<take>/"), ctx.w(MATTE_FP))
    if not listed.is_file():
        return {}
    since = listed.stat().st_mtime_ns
    if any(p.is_file() and p.stat().st_mtime_ns > since for p in [*_inputs(ctx), ctx.w("ingest.json")] if p not in ours):
        return {}
    found = {}
    try:
        cards = [{**card, **_placed(ctx, work, card)} for card in read_artifact(listed, "thumbnails")]
        style, size = ctx.p("thumbnails.style"), (int(ctx.p("thumbnails.width")), int(ctx.p("thumbnails.height")))
        if len(cards) > int(ctx.p("thumbnails.count")):
            return {}
        if style in ("band", "poster") and any(card["layout"] != style for card in cards):
            return {}
        for number, card in enumerate(cards, 1):
            files = [folder / Path(card[name]).name if folder == safe else Path(card[name]) for name in ("file", "brief")]
            with Image.open(files[0]) as picture:
                if picture.size != size:
                    return {}
                picture.load()
            if card.get("own") or not edit.get("text") or card.get("text") == edit["text"]:
                found[number] = card, files[0].read_bytes(), files[1].read_bytes()
        if folder != safe:
            drop(safe)
            safe.mkdir(parents=True, exist_ok=True)
            for path in [listed, *(Path(card[name]) for card in cards for name in ("file", "brief"))]:
                shutil.copy2(path, safe / path.name)
            (safe / "whole").write_text(key, encoding="utf-8")
    except (RushesError, OSError, KeyError, TypeError, ValueError, SyntaxError):
        return {}
    return found


def _take_over(ctx: Ctx, work: Path, doc: dict, parts: dict, before: dict[int, tuple[dict, bytes, bytes]]) -> None:
    """Put the thumbnails that were there before into the new set. What was made for their place stays beside them: a
    change to one is made from it, with the frame and the words the thumbnail had."""
    cards, recipes = doc["items"], parts["recipes"]
    made = len(cards)
    for number, (card, picture, brief) in before.items():
        if number > made + 1 and len(cards) < number - 1:
            break
        place = (number - 1) % made
        if card.get("own"):  # changed by a person: it stays for as long as that change stays
            if number <= made:
                files = [work / "before" / Path(card[name]).name for name in ("file", "brief")]
                recipes[place] = {**recipes[place], "changed": {"card": card, "files": files}}
            continue
        stands = recipes[place].get("card") or cards[place]
        recipe = {**recipes[place], "card": stands, "old_text": card.get("text") or ""}
        if card.get("source_t") is not None and not shows_no_frame(stands):
            recipe["source_t"] = card["source_t"]
        output, note = ctx.o(f"thumbnail_{number}.jpg"), work / f"{Path(card['brief']).name.partition('_')[0]}_{number}.json"
        output.write_bytes(picture)
        note.write_bytes(brief)
        card = {**card, "file": str(output), "brief": str(note)}
        if number <= len(cards):
            cards[number - 1], recipes[number - 1] = card, recipe
        else:
            cards.append(card)
            recipes.append(recipe)
    if len(cards) > made:  # there were more before: nothing is missing
        doc["missing"] = [row for row in doc.get("missing") or [] if row["candidate"] > len(cards)]
        doc["summary"] = doc.get("summary", "") if doc["missing"] else ""


def _still_changed(ctx: Ctx, changed: dict | None, use: dict, work: Path, number: int) -> dict | None:
    """The thumbnail with this very change as it was made before the set was lost, put back; None when there is none."""
    if not changed or not use:
        return None
    card = {**changed["card"], **_placed(ctx, work, changed["card"])}
    own, at = card["own"], card.get("take_t")
    words = ("text" in own) == ("text" in use) and use.get("text", card["text"]) == card["text"]
    if any(name in own or name in use for name in ("format", "idea")):  # cheap to make again
        return None
    picture = ("frame" in own) == ("frame" in use) and ("frame" not in use or abs(use["frame"] - (at or 0)) < 0.002)
    if not words or not picture:
        return None
    brief = work / f"{Path(card['brief']).name.partition('_')[0]}_{number}.json"
    for kept, place in zip(changed["files"], (Path(card["file"]), brief), strict=True):
        shutil.copyfile(kept, place)
    return {**card, "brief": str(brief)}


def _with_changes(ctx: Ctx, work: Path, key: str, kept: dict, changes: list[dict]) -> dict:
    """The set with the words and the frame a person gave to single thumbnails. All others are the kept files."""
    doc, cards = kept["doc"], kept["doc"]["items"]
    wanted: dict[int, dict] = {}
    for change in changes:
        wanted.setdefault(int(change["candidate"]), {}).update(change)
    redone = False
    for number, (card, recipe) in enumerate(zip(cards, kept["recipes"], strict=True), 1):
        base = recipe.get("card") or card  # one that was here before the set: what stands in the set for it
        use, said = _possible(ctx, wanted.get(number, {}), base)
        made = _still_changed(ctx, recipe.get("changed"), use, work, number)
        if use and made is None:
            only = SimpleNamespace(
                number=number, card=base, recipe=recipe, at=use.get("frame"), rows=kept["rows"],
                format=use.get("format"), idea=use.get("idea"), ideas=kept.get("ideas") or [],
                shown=[row["idea"] for place, row in enumerate(kept["recipes"], 1) if place != number and "idea" in row],
            )  # fmt: skip
            try:
                made = _make(ctx, {"text": use.get("text") or recipe.get("old_text", "")}, None, only)[0]["items"][0]
            except (RushesError, OSError, ValueError, subprocess.SubprocessError) as error:
                said.append(f"your change could not be made: {getattr(error, 'message', error)}")
        for why in said:
            log(f"WARNING: thumbnails: thumbnail {number}: {why}")
        if made is None:
            put_back(work, key, card)
            _say(card, said)
            continue
        made["own"] = [name for name in ("text", "frame", "format", "idea") if name in use]
        made["gates"]["one_promise"] = True  # a person chose it
        if made.get("score"):  # beside thumbnails without one it has no place among them
            made["score"].setdefault("rank", 1)
        _say(made, said)
        cards[number - 1] = made
        redone = True
    for number in wanted.keys() - set(range(1, len(cards) + 1)):
        log(f"WARNING: thumbnails: edits.json changes thumbnail {number}, and there are {len(cards)}")
    if redone:
        if all(card.get("score") for card in cards):
            for card, position in zip(cards, rank([card["score"] for card in cards]), strict=True):
                card["score"]["rank"] = position
        # the rules alone: a model would take minutes for a word
        verdict = judge_candidates(cards, {"thumbnails": {"judge": {"provider": "none"}}})
        doc["judge"] = {**verdict, "promise": doc["judge"].get("promise") or {}}
        for index, card in enumerate(cards):
            card["judged_best"] = index == verdict["best"]
    return doc


def _own_lines(text: str) -> list[dict]:
    """The words a person gave, on up to four lines: a long line would be set too small to read."""
    words = text.split()
    lines = min(len(words), 4, max(1, -(-len(text) // 14)))
    cuts = ([0, *inner, len(words)] for inner in itertools.combinations(range(1, len(words)), lines - 1))
    splits = [[" ".join(words[a:b]) for a, b in itertools.pairwise(cut)] for cut in cuts]
    parts = min(splits, key=lambda split: max(map(len, split)))
    biggest = max(range(len(parts)), key=lambda at: (any(c.isdigit() for c in parts[at]), len(parts[at])))
    return [{"text": part, "emphasis": at == biggest, "color": "white"} for at, part in enumerate(parts)]


def _make(ctx: Ctx, edit: dict, asked: dict | None, only: SimpleNamespace | None = None) -> tuple[dict, dict]:
    """The thumbnails and their complete briefs: the document, and what a change to one of them needs later. ``only``: one
    thumbnail again, with other words or another frame, from its ``recipe``: nothing is searched and no model is asked."""
    settings = ctx.profile.section("thumbnails")
    count = 1 if only else int(settings["count"])
    work = ctx.w(DIR)
    measured = Measured(work)

    def follow(why_not: str, **more) -> None:  # noqa: ANN003
        rows = [pins.row(asked, "not_possible" if why_not else "followed", why_not, **more)] if asked else []
        if only is None:
            pins.record(ctx, "thumbnails", rows)

    started = time.monotonic()
    width, height = int(settings["width"]), int(settings["height"])
    edl = read_artifact(ctx.w("edl.json"), "edl")
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    raw_analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    redacted = redaction_windows(ctx, edl["pieces"])
    role = presenter_role(ctx, ingest, raw_analysis)
    analysis = candidate_analysis(ctx, edl, ingest, redacted, role, whole_take=True)
    presenter = analysis["rushes"][role]
    windows = [(p["src0"], p["src1"]) for p in edl["pieces"]]
    # No transcript at all says nothing about speech; an empty one says that nobody talks.
    spoken = bool(read_artifact(ctx.w("words.json"), "words")) if ctx.w("words.json").exists() else None
    faceless = not presenter_faces(presenter, windows, spoken)
    style_setting = str(settings.get("style") or "auto")
    designed = "design" in only.recipe if only else _designed(settings)
    title = _safe_title(ctx, _title(ctx))
    graphics = read_artifact(ctx.w("graphics.json"), "graphics") if ctx.w("graphics.json").exists() else {}
    fixed_text = (edit.get("text") or "").strip()
    texts = fallback_headlines(list(graphics.get("cues") or []), title)
    fallback_texts = [row for row in texts if row[0] and _cleared(ctx, " ".join(row[0]))]
    if (
        not designed
        and style_setting not in ("band", "poster")
        and not fallback_texts
        and not (fixed_text and _cleared(ctx, fixed_text))
    ):
        # The face design is built around words. Without any, a whole frame is the better picture.
        log("INFO: thumbnails: the video has no title and no words on screen: whole frames without words")
        style_setting = "band"
    offset = float(presenter.get("offset") or 0.0)
    rush = Path(ingest[role])
    if only is not None:
        style_setting = only.card["layout"] if only.card["layout"] in ("band", "poster") else "face"
    plan = read_artifact(ctx.w("picture.json"), "picture") if ctx.w("picture.json").exists() else {}
    exposure = grade(plan, role)
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    face_samples = [sample for sample in presenter.get("faces") or [] if sample.get("box")]
    clean_key = key_of(file_id(rush), offset, face_samples)
    faults: dict[str, str | None] = dict(measured.known("clean", clean_key) or {})

    def unclean(src: str, t: float) -> str | None:
        """`frame_fault` of a clip or a screen, kept like the ones of the recording."""
        name = f"{file_id(src)}@{t:.3f}"
        if name not in faults:
            faults[name] = frame_fault(src, t)
        return faults[name]

    def fault(row: dict) -> str | None:
        """Why a frame of the recording is no clean picture. The person's own choice is used all the same, and says so."""
        at = f"{float(row['t']):.3f}"
        if at not in faults:
            faults[at] = frame_fault(rush, float(at), _face_at(face_samples, float(at) - offset))
            if faults[at]:
                log(f"INFO: thumbnails: the frame at {at} s is not used: {faults[at]}")
        if row.get("manual"):
            if faults[at]:
                row["fault"] = f"{OWN_FAULT}: {faults[at]}"
            return None
        return faults[at]

    headline_words = _headline_words(ctx, words, windows, redacted)
    broll_doc = read_artifact(ctx.w("broll.json"), "broll") if ctx.w("broll.json").exists() else {}
    limits = {key: float(settings.get(key, value)) for key, value in LIMITS.items()}
    threads = ctx.compute_threads()
    work_height = max(0, int(settings.get("work_height", 0) or 0))

    def report(fraction: float, message: str) -> None:
        fraction = min(1.0, max(0.0, fraction))
        spent = time.monotonic() - started
        eta = spent * (1 - fraction) / fraction if fraction > 0.02 else None
        ctx.events.progress(fraction=fraction, eta_s=None if eta is None else round(eta, 1), message=message)

    still_candidates: list[dict] = []
    still_records: list[dict] = []
    if only is not None:
        pass  # its recipe has the still or the frame
    elif style_setting in ("band", "poster"):  # a full-bleed real frame: no place for a cut-out still
        if ctx.p("thumbnails.subject_still", []):
            log(f"WARNING: thumbnails: thumbnails.subject_still is not used by the {style_setting} style")
    else:
        report(0.0, "checking the supplied subject stills")
        still_candidates, still_records = _subject_stills(
            ctx, work, rush, [] if faceless else face_samples, offset, limits, measured
        )
    still_candidates = still_candidates[:count]
    if designed:
        style_setting = "face"  # the search for the speaker and for pictures with room beside the subject
    elif faceless and style_setting == "face" and not still_candidates and only is None:
        # That design cuts a person out. Without one, a whole frame on a drawn background would stand lost on it.
        log("INFO: thumbnails: nobody presents this video: whole pictures of the footage")
        style_setting = "band"
    # Without a presenter, people in the footage are pictures like any other: the best of all go on the covers.
    pictures_only = (
        designed
        and faceless
        or style_setting != "face"
        and (faceless or (spoken is False and style_setting in ("band", "poster")))
    )
    if faceless and not pictures_only:
        presenter["faces"] = []
    frames_wanted = count - len(still_candidates)

    report(0.0, "picking candidate frames")
    steps_s = dict.fromkeys(("cheap", "measure", "matte", "finish", "compose"), 0.0)
    pick_started = time.monotonic()
    moments = list(ctx.p("cut.include", []) or [])
    for callout in (ctx.p("graphics.callouts") or {}).values():
        if callout and callout.get("at") is not None:
            moments.append((float(callout["at"]), float(callout["at"])))
    # Saved edits also carry the recording-time anchors of their callouts.
    for cue in graphics.get("cues") or []:
        at = (cue.get("anchor") or {}).get("t")
        if at is not None and (cue.get("reason") or "").startswith("callout ") and " at " in cue["reason"]:
            moments.append((float(at), float(at)))
    moments += _peaks(edl["pieces"], presenter)
    loud = [(float(p["src0"]), float(p["src1"])) for p in edl["pieces"] if p.get("loud")]
    position = table(settings, "poster" if style_setting == "poster" else "band").get("position") or "auto"
    if style_setting == "face":
        position = "side"
    elif style_setting == "poster" and position == "auto" and width >= 1.5 * height:
        position = "wide"  # room for the words beside the subject too

    title_works = not pictures_only or not _title_needs_context(ctx, title)
    # The words a person gives later never change which frames are good: the search is not done again for them.
    cover_words, words_share = _cover_words(ctx, style_setting, "", title, (width, height))
    creative_off = "none" in (table(settings, "creative").get("provider"), ctx.p("llm.provider", "auto"))
    if pictures_only and creative_off and not title_works and len(fallback_texts) <= 1:
        words_share = 0.0  # no words will come: all of the picture counts

    def view(rgb: np.ndarray, faces: list[list[float]]) -> tuple[int, int, int, int]:
        return _cover_view(rgb, (width, height), detail, faces)

    outside: list[dict] = []  # a much better frame of the recording that the edit left out
    unusable: list[dict] = []  # shots whose best picture is black, washed out or blurred
    # Pictures come from the main recording: which of its pieces show a screen decides how they are framed and judged.
    wants_screens = role == "main" and (designed or style_setting != "face") and only is None
    screens = [(p["src0"], p["src1"]) for p in _screen_pieces(ctx, edl, ingest)] if wants_screens else []
    detail = style_setting == "poster" and table(settings, "poster").get("crop") == "detail"
    minimum_distance = int(settings.get("min_phash_distance", 10))

    def search(track: dict, spans: list[tuple[float, float]], many: int, pictures: bool, **how: Any) -> list[dict]:
        """The picker's best frames in ``spans``, measured once: the answer is kept for as long as nothing it depends on
        changes."""
        pool = int(settings.get("max_candidates", 120))
        # fmt: off
        key = key_of(
            file_id(rush), track, spans, many, pictures, how, pool, words, redacted, moments, loud, limits, position, screens,
            minimum_distance, work_height, words_share, cover_words, (width, height), detail, measured_with(),
        )
        # fmt: on

        def look() -> dict:
            lost: list[dict] = []
            better: list[dict] = []
            found = pick_frame_scores(
                {"rushes": {role: track}},
                rush,
                many,
                threads=threads,
                max_candidates=pool,
                decode_args=decoder_args(str(ctx.p("hardware.accel", "auto")), ctx.caps),
                work_height=work_height,
                windows=spans,
                excluded=redacted,
                moments=moments,
                loud=loud,
                position=position,
                minimum=minimum_distance,
                view=view,
                pictures_only=pictures,
                height_share=words_share,
                headline=cover_words,
                screens=screens,
                unusable=lost,
                outside=better,
                **({"words": words, "limits": limits, "steps_s": steps_s, "on_progress": told, **how} if how else {}),
            )
            return {"rows": found, "unusable": lost, "outside": better}

        def told(fraction: float, message: str) -> None:
            report(PICK_SHARE * fraction, message)

        got = measured.ask("frames", key, look)
        unusable.extend(got["unusable"])
        if how:
            outside.extend(got["outside"])
        return list(got["rows"])

    rows = (
        []
        if only or frames_wanted <= 0
        else search(presenter, windows, max(frames_wanted * 8, 24), pictures_only, need=frames_wanted)
    )
    rows = [row for row in rows if inside_edit(float(row["t"]) - offset, windows, redacted)]
    speaker_shown = speaker_rows(rows)
    no_speaker = len(speaker_shown) < len(rows)
    rows = speaker_shown
    manual = edit.get("frame")
    if asked:
        idea = asked["at"]
        own = {rush.name, *(c["file"] for c in (ingest.get("clips") or []) if role == "main")}  # joined from clips
        if manual is not None:
            why_not = "you chose another moment in Review"
        elif idea is None or asked["file"] not in own:
            why_not = f"thumbnails are made from {rush.name}, and the idea is a moment of {asked['file']}"
        elif any(start <= float(idea) <= end for start, end in redacted):
            why_not = "something private is said or shown at that moment"
        elif gone := moment_fault(ctx, float(idea)):
            why_not = gone
        elif still_candidates:
            why_not = "the profile gives its own picture (thumbnails.subject_still)"
        elif dirty := fault({"t": float(idea) + offset}):
            why_not = f"that moment is no clean picture: {dirty}"
        else:
            why_not, manual = "", float(idea)
        follow(why_not, **({} if why_not else {"source_t": round(float(idea) + offset, 3)}))
    if manual is not None and frames_wanted > 0 and not any(start <= float(manual) <= end for start, end in redacted):
        kept = any(start <= float(manual) <= end for start, end in windows)
        at = float(manual) + offset
        rows.insert(0, {"t": _last_shown(rush, at, work), "manual": True, "limits": limits, "in_edit": kept})
        fault(rows[0])
    better = _outside(ctx, next((row for row in outside if not fault(row)), None), rush, offset, exposure)
    # A supplied still that passed is a flattering face, so auto keeps the face-led design.
    style = (
        style_setting
        if only
        else "face"
        if still_candidates
        else thumbnail_style(style_setting, rows, bool(presenter.get("faces")) and not faceless)
    )

    def more(wanted: int) -> list[dict]:
        """The edit's best frames of shots that show no face: beside too few portraits, never a bad portrait."""
        seen = [float(sample["t"]) for sample in presenter.get("faces") or [] if sample.get("box")]
        shots = [(a, b) for a, b in windows if not any(a - FACE_NEAR_S <= t <= b + FACE_NEAR_S for t in seen)]
        if pictures_only or faceless or not shots:
            return []
        return search({**presenter, "faces": []}, shots, wanted, True)

    def finish(document: dict, offered: list[dict]) -> tuple[dict, dict]:
        """The document, and beside it what a later change to one thumbnail needs."""
        if only is None:
            document["frames"] = _offered_frames(ctx, offered, fault, rush, offset, exposure)
            _number_briefs(document["items"], work)
        measured.keep("clean", clean_key, faults)
        recipes = [card.pop(RECIPE, {}) for card in _noted(ctx, ingest, document["items"])]
        for card in document["items"]:
            at = card.get("source_t")
            card["take_t"] = None if at is None else round(float(at) - offset, 3)
        ideas = next((recipe["shots"].pop("ideas", []) for recipe in recipes if "shots" in recipe), [])
        return document, {"recipes": recipes, "rows": offered, "ideas": ideas}

    if designed:
        lent = SimpleNamespace(
            rows=rows, stills=still_candidates, manual=manual, more=more, search=search, faceless=faceless, windows=windows,
            presenter=presenter, rush=rush, exposure=exposure, offset=offset, role=role, words=headline_words, title=title,
            graphics=graphics, broll=broll_frames(broll_doc, ingest), size=(width, height), work=work, count=count, fault=fault,
            unclean=unclean, screens=screens, text=fixed_text, report=report, steps_s=steps_s, threads=threads, settings=settings,
            limits=limits, no_speaker=no_speaker, private=redacted, ingest=ingest, pick_s=time.monotonic() - pick_started, few=FEW_PICTURES if faceless else FEW_PORTRAITS,
        )  # fmt: skip
        document, offered = _designs(ctx, lent, better, still_records, only)
        return finish(document, offered)

    chosen: dict = {}  # the frame of the one thumbnail that is made again
    if only is not None:
        chosen = dict(only.recipe.get("item") or only.recipe["candidate"])
        source = only.recipe.get("source_t") if only.at is None else float(only.at) + offset
        if source is not None:
            at = _last_shown(rush, round(float(source), 3), work)
            known = next((row for row in only.rows if abs(float(row["t"]) - at) < 0.02), {})
            in_edit = any(start <= at - offset <= end for start, end in windows)
            row = {"limits": limits, "in_edit": in_edit, **known, "t": at, "manual": True}
            fault(row)
            path = _grab(str(rush), at, work / f"own-{only.number}-{at:.3f}.png", exposure, 0)
            banded = "item" in only.recipe
            chosen = {"t": at, "path": path, **({"kind": "presenter", "row": row} if banded else {"phash": None, "score": row})}
        chosen["path"] = Path(chosen["path"])

    if style in ("band", "poster"):
        report(PICK_SHARE, f"picked frames for the {'headline band' if style == 'band' else 'poster'}")
        band_started = time.monotonic()
        cards, render_seconds, weak = _band_thumbnails(
            ctx,
            rows=rows,
            rush=rush,
            exposure=exposure,
            presenter=presenter,
            offset=offset,
            words=headline_words,
            graphics=graphics,
            broll=broll_frames(broll_doc, ingest),
            title=title,
            canvas=(width, height),
            work=work,
            count=count,
            style=style,
            fixed_text=fixed_text or (only.recipe["typed"] if only else ""),
            more=more,
            why_few=FEW_PICTURES if pictures_only else FEW_PORTRAITS,
            position="auto" if position == "side" and style == "band" else position,
            words_share=words_share,
            unusable=unusable,
            pictures=pictures_only,
            title_works=title_works,
            fault=fault,
            unclean=unclean,
            **({"given": chosen, "number": only.number, "line": _line(only.recipe)} if only else {}),
        )
        if only is not None:
            return finish({"items": cards}, [])
        fewer = _missing(ctx, cards, count, FEW_PICTURES if pictures_only else FEW_PORTRAITS, weak)
        timings = {
            "pick": band_started - pick_started + (time.monotonic() - band_started - render_seconds),
            "score": 0.0,
            "cutout": 0.0,
            "render": render_seconds,
        }
        if pictures_only and manual is None:
            _readable_first(cards)
        verdict = _judged(cards, ctx.profile.tree(), timings, title, pictures_only)
        return finish({"items": cards, "lane": "cpu", "timings": timings, "judge": verdict, **better, **fewer}, rows)
    if no_speaker and len(rows) < frames_wanted:  # pictures of the edit without anybody, never a bad portrait
        rows += more(frames_wanted - len(rows))
    marks = offer.weak_rows(rows)
    faint = [row for row, no in zip(rows, marks, strict=True) if no] + (unusable if rows else [])
    rows = [row for row, no in zip(rows, marks, strict=True) if not no]

    def distinct_frames(among: list[dict], many: int, beside: list[dict] | None = None) -> list[dict]:
        return _distinct_frames(
            among, rush, work, many, minimum_distance, exposure, work_height, fault=fault, beside=beside
        )  # fmt: skip

    candidates = [chosen] if only else [*still_candidates, *(distinct_frames(rows, frames_wanted) if rows else [])]
    distinct_count = len(candidates)
    if len(candidates) < count:
        log(f"WARNING: thumbnails: only {len(candidates)} distinct usable frame(s) for {count} requested candidates")
    pick_seconds = time.monotonic() - pick_started
    neutral_note = expression_note(candidates)
    if neutral_note:
        log(f"INFO: thumbnails: {neutral_note}")
    report(PICK_SHARE, f"picked {distinct_count} distinct candidate frames")

    # Screen panels must come from confirmed pieces, even when a mixed take also has a presenter.
    screens = [] if only else _screen_pieces(ctx, edl, ingest)
    context_analysis = candidate_analysis(ctx, {"pieces": screens}, ingest, redacted, "main")
    main_track = context_analysis["rushes"]["main"]
    context_times = context_frames(context_analysis, Path(ingest["main"]), max(3, count), words=words) if screens else []
    context_times = [t for t in context_times if usable(t - float(main_track.get("offset") or 0), screens, redacted)]
    context_times = [t for t in context_times if not unclean(ingest["main"], t)]
    context_paths = [
        _grab(str(ingest["main"]), at, work / f"context-{position}-{at:.3f}.png") for position, at in enumerate(context_times, 1)
    ]
    panel_choices = {path: choose_panel_crop(path) for path in context_paths}
    for path, choice in panel_choices.items():
        if choice.crop is None:
            log(f"INFO: thumbnails: skipped screen panel {path.name}: {choice.reason}")
    broll = broll_frames(broll_doc, ingest) if bool(ctx.p("thumbnails.broll_plates", True)) else []
    face_track = [sample for sample in presenter.get("faces") or [] if sample.get("box")]
    matte, matte_reason = (
        _cutout_engine(ctx)
        if (face_track or still_candidates or chosen.get("subject_still")) and candidates
        else (None, presenter.get("face_reason") or "no face")
    )
    matte_params = _thumbnail_matte_params(ctx, matte) if matte is not None else {}
    cutout_seconds = 0.0
    lanes = ["cpu"]

    no_frame = not candidates
    if no_frame:
        procedural = _procedural_plate(ctx, title, (width, height), work, 0)
        candidates = [{"t": None, "path": procedural, "phash": _phash(Image.open(procedural)), "score": {"limits": limits}}]
        candidates.extend(
            {**candidates[0], "score": dict(candidates[0]["score"]), "repeated_frame": True} for _ in range(count - 1)
        )

    budget = min(4.0, max_memory_gb(ctx.p("hardware.max_memory_gb", 0)))
    workers = 1

    def cut_out(those: list[dict]) -> None:
        """The person of each candidate as a cut-out. One whose head is not whole is none, and the candidate says why."""
        nonlocal workers, cutout_seconds
        subjects: list[dict] = []
        boxes: list[list[float]] = []
        pixels = width * height
        for candidate in those:
            with Image.open(candidate["path"]) as source:
                pixels = max(pixels, source.width * source.height)
            candidate["cutout"] = None
            candidate["cutout_reason"] = matte_reason
            candidate["face_present"] = False
            if matte is None or (candidate["t"] is None and not candidate.get("subject_still")):
                continue
            if candidate.get("subject_still"):
                face_box = list(candidate["face_box"])  # measured on the still itself (x, y, w, h px)
            else:
                face = _face_at(face_track, float(candidate["t"]) - offset)
                if face is None or "shot" in candidate["score"]:
                    candidate["cutout_reason"] = "no face near the picked frame"
                    continue
                image = Image.open(candidate["path"])
                face_box = [face[0] * image.width, face[1] * image.height, face[2] * image.width, face[3] * image.height]
            candidate["face_present"] = True
            candidate["face_box"] = face_box
            subjects.append(candidate)
            boxes.append(face_box)
        workers = picture_workers(threads, budget, pixels)
        if not subjects or matte is None:
            return

        def announce(backend: str) -> None:
            lane = cutout_lane(backend)
            ctx.events.set_lane(" + ".join([*lanes, lane] if lane else lanes))
            ctx.events.device(backend, matte.manifest.id)
            report(PICK_SHARE, f"cutting out thumbnail subjects on {backend}")

        cut_started = time.monotonic()
        try:
            results = cached_cutouts(
                [row["path"] for row in subjects],
                matte,
                work / "matte-cache",
                face_boxes=boxes,
                # The compositor owns thumbnail retouch so the profile setting
                # is applied once, after assembly has established the face zone.
                skin_strength=0.0,
                accent=ctx.p("brand_values.accent_color", "#5965f2"),
                engine_params=matte_params,
                defringe_px=float(settings.get("defringe_px", 40.0)),
                threads=threads,
                head_crop=True,
                workers=workers,
                on_backend=announce,
                steps_s=steps_s,
            )
            for candidate, box, result in zip(subjects, boxes, results, strict=True):
                candidate["cutout"] = result
                info = result[1]
                candidate["cutout_reason"] = info.get("reason")
                if candidate["cutout_reason"] is None:
                    with Image.open(result[0]) as made:
                        alpha = np.asarray(made.getchannel("A"), np.float32) / 255
                    if broken := head_fault(alpha, box):
                        candidate.update(cutout=None, cutout_reason=broken, broken=broken)
                if info["cache"] == "miss":
                    lane = cutout_lane(str(info.get("backend") or ""))
                    if lane and lane not in lanes:
                        lanes.append(lane)
        except (RushesError, OSError, ValueError) as error:
            for candidate in subjects:
                candidate["cutout_reason"] = str(getattr(error, "message", error))
        cutout_seconds += time.monotonic() - cut_started

    tried = {round(float(row["t"]), 3) for row in candidates if row["t"] is not None}

    def next_frame(gone: dict) -> dict | None:
        """The next best frame of the speaker in the place of ``gone``, cut out: one that no thumbnail tried yet. None when no
        whole one is left."""
        others = [row for row in candidates[:distinct_count] if row["t"] != gone["t"]]
        while len(tried) < count + SPARE_FRAMES:
            left = [row for row in rows if "shot" not in row and round(float(row["t"]), 3) not in tried]
            found = distinct_frames(left, 1, beside=others)
            if not found:
                return None
            tried.add(round(float(found[0]["t"]), 3))
            cut_out(found)
            if found[0]["cutout"]:
                return found[0]
        return None

    if (
        only is None or only.at is not None or only.recipe.get("source_t") is not None
    ):  # with other words only, the thumbnail keeps the cut-out it has
        cut_out(candidates)
    for position, candidate in enumerate(candidates[:distinct_count]):
        if not candidate.get("broken") or candidate["score"].get("manual") or candidate.get("subject_still"):
            continue
        if other := next_frame(candidate):
            other["instead"] = f"{_instead(other)}: {candidate['broken']}"
            candidates[position] = other
    if distinct_count and not no_frame:  # a generated scene makes a new picture around the same cut-out; a real frame shows once
        candidates.extend(
            {
                **candidates[index % distinct_count],
                "score": dict(candidates[index % distinct_count]["score"]),
                "repeated_frame": True,
            }
            for index in range(count - distinct_count)
        )
    ctx.events.set_lane(" + ".join(lanes))

    if only is not None and (staged := only.card.get("staged")):
        concept = {**staged["concept"], **({"words": fixed_text} if fixed_text else {})}

        def scene_again(frame: dict, why: list[str]) -> dict:
            place = only.number - 1
            return _staged_card(
                ctx, frame, (width, height), work, place, concept, only.recipe["scenes"], only.card["creative"], why,
                repeat=only.recipe.get("repeat", False),
            )  # fmt: skip

        card = scene_again(chosen, [])
        if broken := _broken(card):
            card = scene_again({**chosen, "cutout": None}, [f"the picture goes without a cut-out: {broken}"])
        card["staged"]["scenes"] = staged["scenes"]
        return finish({"items": [card]}, [])

    report(PICK_SHARE, "staging scenes")
    staged_started = time.monotonic()
    attempts: list[dict] = []
    staged_cards, staged_why = (
        (None, only.recipe["why"])
        if only
        else _staged_thumbnails(
            ctx,
            candidates=candidates[:count],
            title=title,
            words=headline_words,
            graphics=graphics,
            size=(width, height),
            work=work,
            count=count,
            attempts=attempts,
            fixed_text=fixed_text,
            next_frame=next_frame,
        )
    )
    staged_record = {"used": bool(staged_cards), "reason": staged_why}
    log(f"INFO: thumbnails: {staged_why}")
    cards = list(staged_cards or [])
    prior_headlines = [card["text"] for card in cards if card["text"]]
    prior_directions = [{"headline": headline} for headline in prior_headlines]
    provider_cache: dict[str, Any] = {}
    output_hashes = [_phash(Image.open(card["file"])) for card in cards] if len(cards) < count else []
    cfg = ctx.profile.tree()

    # Provider prompts, repeated frames and staged fallbacks depend on the preceding direction.
    fresh: list[dict] = []
    for candidate in candidates[len(cards) : count]:  # beside the scenes, each real frame makes one thumbnail
        if not any(candidate["path"] == row["path"] for row in fresh):
            fresh.append(candidate)
    slots = [(only.number, chosen)] if only else list(enumerate(fresh, len(cards) + 1))
    few_note = None
    if len(cards) + len(slots) < count and candidates[0]["t"] is not None:
        few_note = too_few_frames(distinct_count, count)
        log(f"WARNING: thumbnails: {few_note}")
    independent = workers > 1 and len(slots) > 1 and not staged_cards and ctx.p("thumbnails.creative.provider") == "none"
    compose_intervals: list[tuple[float, float]] = []
    score_intervals: list[tuple[float, float]] = []

    def direct(slot: tuple[int, dict], headlines: list[str], directions: list[dict]) -> SimpleNamespace:
        """What a slot is offered and what the model wrote for it, after the ``headlines`` and ``directions`` before it."""
        index, candidate = slot
        if only is not None:
            candidate_work = work / f"own-{index}"
            candidate_work.mkdir(parents=True, exist_ok=True)
            was = only.recipe
            creative_brief = dict(was["direction"])
            if fixed_text:
                creative_brief["lines"] = _own_lines(fixed_text)
            headline = " ".join(line["text"] for line in creative_brief["lines"])
            if not _cleared(ctx, headline):
                headline = title or " ".join(fallback_texts[0][0])
                creative_brief["lines"] = _own_lines(headline)
            return SimpleNamespace(
                candidate_work=candidate_work,
                plates={key: dict(plate) for key, plate in was["plates"].items()},
                panels=dict(was["panels"]),
                offered_plates=[row for row in only.card["plates"] if row["id"] in was["plates"]],
                offered_panels=[row for row in only.card["panels"] if row["id"] in was["panels"]],
                asset_notes=[],
                after=directions,
                creative=CreativeResult(None, "fixed"),
                creative_brief=creative_brief,
                headline=headline,
                topic=None,
            )
        candidate_work = work / f"candidate-{index}"
        candidate_work.mkdir(parents=True, exist_ok=True)
        plates, panels, offered_plates, offered_panels, asset_notes = _offered_assets(
            ctx, title, (width, height), candidate_work, index, broll, context_paths, panel_choices, unclean
        )
        send_frames = not staged_cards and bool(ctx.p("thumbnails.creative.send_frames", False))
        request = CreativeRequest(
            title=title,
            transcript_excerpt=_transcript_excerpt(headline_words, float(candidate["t"] or 0.0)),
            onscreen_text=_onscreen_text(graphics),
            frame_notes=_frame_notes(candidate["score"], headlines),
            canvas={"width": width, "height": height},
            send_frames=send_frames,
            frames=[Path(candidate["path"]).read_bytes()] if send_frames else [],
            earlier_candidates=directions,
            frame_repeated=bool(candidate.get("repeated_frame")),
            stat_cards=card_texts(list(graphics.get("cues") or []), "stat-card"),
        )
        # Mixed sets use the local recipe without another provider call or frame disclosure.
        creative = CreativeResult(None, "fallback") if staged_cards else write_creative(cfg, request)
        if creative.brief is None or creative.source == "fallback":
            # the band's order (#303): the edit's stat card, then its title card, then the title
            words = fallback_texts[(index - 1) % len(fallback_texts)][0]
            creative_brief = plain_creative(replace(request, title=" ".join(words)))
        else:
            creative_brief = dict(creative.brief)
        if fixed_text:
            creative_brief["lines"] = _own_lines(fixed_text)
        elif staged_cards:
            used = [word_key(text) for text in headlines]
            if word_key(" ".join(line["text"] for line in creative_brief["lines"])) in used:
                # another complete phrase from the transcript, never a raw three-word chunk (#115)
                fresh = transcript_headline(request, taken=lambda text: word_key(text) in used)
                creative_brief = fresh or creative_brief
        headline = " ".join(str(line.get("text") or "") for line in creative_brief.get("lines") or []).strip()
        if not _cleared(ctx, headline):
            creative = CreativeResult(None, "fallback", flags=["headline blocked by scan"])
            headline = title or " ".join(fallback_texts[0][0])
            creative_brief = plain_creative(request)
            creative_brief["lines"] = [{"text": headline, "emphasis": True, "color": "white"}]
        if (side := candidate["score"].get("headline_position")) in ("left", "right"):
            creative_brief["subject_side"] = "left" if side == "right" else "right"
        topic = creative_brief.get("plate_topic")
        topic = topic if _provider_enabled(ctx) and isinstance(topic, str) and topic else None
        return SimpleNamespace(
            candidate_work=candidate_work,
            plates=plates,
            panels=panels,
            offered_plates=offered_plates,
            offered_panels=offered_panels,
            asset_notes=asset_notes,
            after=directions,
            creative=creative,
            creative_brief=creative_brief,
            headline=headline,
            topic=topic,
        )

    def direction(headline: str, brief: dict) -> dict:
        return {"headline": headline, "subject_side": brief.get("subject_side"), "mood": brief.get("mood")}

    piped = not independent and not staged_cards and len(slots) > 1
    ahead: dict[int, tuple[Future, Future]] = {index: (Future(), Future()) for index, _ in slots}
    stop_ahead = threading.Event()

    def write_ahead() -> None:
        """Every slot's words in order, each after the ones before it, while earlier slots are drawn and composed."""
        headlines, directions = list(prior_headlines), list(prior_directions)
        for index, candidate in slots:
            if stop_ahead.is_set():
                ahead[index][0].cancel()
                continue
            try:
                told = direct((index, candidate), list(headlines), list(directions))
            except BaseException as error:  # noqa: BLE001 - raised where the slot is made
                # the slots before it are still finished; none after it is made, so each carries the same reason
                for later in range(index, max(ahead) + 1):
                    if later in ahead:
                        ahead[later][0].set_exception(error)
                return
            ahead[index][0].set_result(told)
            if told.headline:
                headlines.append(told.headline)
                directions.append(direction(told.headline, told.creative_brief))

    def draw_ahead() -> None:
        for told, drawn in ahead.values():
            try:
                topic = told.result().topic
                if stop_ahead.is_set():
                    drawn.cancel()
                    continue
                drawn.set_result(topic and _provider_plate(ctx, topic, (width, height), work, provider_cache))
            except BaseException as error:  # noqa: BLE001 - raised where the slot is made
                drawn.set_exception(error)

    helpers: list[threading.Thread] = []

    def drop_ahead() -> None:
        """Make nothing more ahead, and wait for what is being made: two pictures are never drawn at once."""
        stop_ahead.set()
        while helpers:
            helpers.pop().join()

    def plate_card(slot: tuple[int, dict]) -> tuple[dict, int, tuple[float, float], tuple[float, float]]:
        index, candidate = slot
        if not independent:
            report(
                PICK_SHARE + (1 - PICK_SHARE) * ((index - 1) / max(1, len(candidates[:count]))), f"thumbnail {index}: directing"
            )
        told, drawn = (ahead[index][0].result(), None) if helpers else (None, None)
        if told is not None and told.after == prior_directions:
            drawn = ahead[index][1].result()
        else:  # not written ahead, or an earlier slot kept other words: what was made ahead does not fit any more
            drop_ahead()
            told = direct(slot, list(prior_headlines), list(prior_directions))
        candidate_work, plates, panels, asset_notes = told.candidate_work, told.plates, told.panels, told.asset_notes
        offered_plates, offered_panels, creative = told.offered_plates, told.offered_panels, told.creative
        creative_brief, headline, topic = told.creative_brief, told.headline, told.topic
        cutout_info = None
        has_matte = candidate["cutout"] is not None and not candidate["cutout_reason"]
        if has_matte:
            cutout_path, cutout_info = candidate["cutout"]
            rgba = np.asarray(Image.open(cutout_path).convert("RGBA"), np.uint8)
            frame_rgb, alpha = rgba[..., :3], rgba[..., 3].astype(np.float32) / 255.0
        else:
            original = np.asarray(Image.open(candidate["path"]).convert("RGB"), np.uint8)
            frame_rgb, alpha = original, _plain_alpha(original)
        provider_id = None
        if topic:
            generated = drawn or _provider_plate(ctx, topic, (width, height), work, provider_cache)
            asset_notes.extend(generated.notices)
            if generated.path is not None and generated.provider != "none":
                usable_plate, reason = _plate_usable(generated.path, footage=False)
                if usable_plate:
                    provider_id = "provider"
                    plates[provider_id] = {"path": generated.path, "kind": "provider", "prompt": topic, "generated": True}
                    offered_plates.insert(
                        0,
                        {
                            "id": provider_id,
                            "kind": "provider",
                            "description": _plate_description(
                                "generated provider plate", generated.path, "generic-topic background with no supplied frames"
                            ),
                            "prompt": topic,
                        },
                    )
                else:
                    asset_notes.append(f"provider plate skipped as unusable: {reason}")
            else:
                asset_notes.append("provider plate unavailable; real footage or a drawn background was used")

        real_plate_ids = [asset_id for asset_id, asset in plates.items() if str(asset.get("kind")) in {"broll", "screen"}]
        if only is not None:
            plate_id = str(creative_brief["plate"])
        elif provider_id is not None:
            plate_id = provider_id
        elif real_plate_ids:
            plate_id = real_plate_ids[(index - 1) % len(real_plate_ids)]
        else:
            plate_id = "procedural"
        panel_ids = list(panels)
        panel_id = panel_ids[(index - 1) % len(panel_ids)] if panel_ids else None
        # words that a person changes keep the background of their thumbnail
        creative_brief["plate"] = plate_id if only else _temperature_plate(plates, plate_id, creative_brief["lines"])
        creative_brief["panel"] = creative_brief.get("panel") if only else panel_id
        if candidate["score"].get("head_cropped"):
            creative_brief["head_cropped"] = True
        compose_started = time.monotonic()
        inputs = AssembleInputs(
            frame_rgb=frame_rgb,
            alpha=alpha,
            landmarks=detect_landmarks(frame_rgb) if has_matte else None,
            plates=plates,
            panels=panels,
            canvas=(width, height),
            workdir=candidate_work,
            skin_enabled=bool(ctx.p("skin.enabled", False)),
            skin_strength=float(ctx.p("skin.strength", 0.0)),
            face_box=candidate.get("face_box") if has_matte else None,
        )
        fallback_used = creative.source == "fallback"
        plate_shown = str(creative_brief.get("plate"))
        try:
            assembled = assemble(creative_brief, inputs)
        except (ValueError, OSError) as error:
            fallback_used = True
            plate_shown = next(iter(plates))  # as ``plain_brief`` picks
            asset_notes.append(f"creative assembly fell back: {error}")
            headline = headline if fixed_text or not title else title
            assembled = plain_brief(headline, inputs)
        rendered = render_brief(assembled.brief, base_dir=candidate_work, strict=False)
        composed = time.monotonic()
        brief_file = work / f"brief_{index}.json"
        brief_file.write_text(json.dumps(assembled.brief, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        output = ctx.o(f"thumbnail_{index}.jpg")
        output.parent.mkdir(parents=True, exist_ok=True)
        rendered.image.save(output, quality=94, subsampling=0)
        output_hash = _phash(rendered.image)
        duplicate_distance = None  # decided in slot order, after rendering
        picked_redacted = candidate["t"] is not None and any(start <= float(candidate["t"]) <= end for start, end in redacted)
        gates = _gate_results(
            rendered.metrics,
            candidate["score"],
            bool(candidate["face_present"]),
            picked_redacted,
            duplicate_distance,
            int(settings.get("min_phash_distance", 10)),
            height,
            float(settings.get("max_edge_halo", MAX_EDGE_HALO)),
        )
        if "shot" in candidate["score"]:
            gates.pop("eyes_open")
            gates.pop("face_present")
        scored_at = time.monotonic()
        feed_score = score_candidate(
            rendered.image,
            layout_from_render(assembled.brief, rendered, face_present=bool(candidate["face_present"]) and has_matte),
            table(settings, "score") or None,
            expression=expression_value(candidate["score"]) if candidate["face_present"] else None,
        )
        scored = time.monotonic()
        gates.update(feed_score["gates"])
        if has_matte:
            face_x, face_y, *face_size = candidate["face_box"]
            rendered.metrics["head_fault"] = head_fault(
                rendered.masks["subject"],
                placed_box(assembled.brief["subject"], [face_x - assembled.crop[0], face_y - assembled.crop[1], *face_size]),
            )
            gates["head_whole"] = rendered.metrics["head_fault"] is None
        hard_failures = [name for name in ("skin_not_clipped", "subject_vertical_edge", "text_not_clipped") if not gates[name]]
        reasons: list[str] = []
        if fallback_used:
            reasons.append("the creative tier used the honest plain fallback")
        reasons.extend(f"compositor hard gate failed: {name.replace('_', ' ')}" for name in hard_failures)
        if not candidate["face_present"] and "shot" not in candidate["score"]:
            reasons.append("no face was detected for the chosen frame")
        elif candidate["t"] is not None:
            flattering, why = frame_flattering(candidate["score"])
            if not flattering:
                reasons.append(f"unflattering frame: {why}")
        if candidate["score"].get("fault"):
            reasons.append(candidate["score"]["fault"])
        if rendered.metrics.get("head_fault"):
            reasons.append(rendered.metrics["head_fault"])
        if not has_matte and "shot" not in candidate["score"]:
            reasons.append(f"no subject matte: {candidate['cutout_reason'] or 'matte unavailable'}")
        if str(creative_brief.get("plate")) not in plates:
            reasons.append("the requested plate was unavailable; a drawn background was used")
        if creative_brief.get("panel") is not None and "panel" not in assembled.assets:
            reasons.append("the requested panel was unavailable or failed its privacy check")
        if not gates["edge_halo"]:
            reasons.append(f"a bright halo rims the cut-out (edge_halo {float(rendered.metrics['edge_halo']):.1f})")
        if "source edge visible: needs a look" in assembled.notes:
            reasons.append("source edge visible: needs a look")
        reasons.extend(note for note in asset_notes if note.startswith("provider plate unavailable"))
        if headline and not independent:
            prior_headlines.append(headline)
            prior_directions.append(direction(headline, creative_brief))
        card = {
            "file": str(output),
            "brief": str(brief_file),
            "source_t": candidate["t"],
            "generated": (plates.get(plate_shown) or {}).get("generated", False),  # its background; the rest: `_noted`
            "subject_role": role if candidate["t"] is not None else None,
            "subject_source": _subject_source(candidate, still_records, role),
            "layout": "subject" if has_matte else "plain",
            "text": headline or title,
            "creative": _creative_record(creative),
            "cutout": cutout_info,
            "face_reason": candidate["cutout_reason"],
            "plates": [
                {
                    "id": item["id"],
                    "kind": item["kind"],
                    "description": item["description"],
                    **({"prompt": item["prompt"]} if item.get("prompt") else {}),
                }
                for item in offered_plates
            ],
            "panels": offered_panels,
            "notices": list(
                dict.fromkeys(
                    [
                        *([candidate["instead"]] if candidate.get("instead") else []),
                        *([] if candidate["score"].get("in_edit", True) else [NOT_IN_EDIT]),
                        *([WITHOUT_SPEAKER] if no_speaker and "shot" in candidate["score"] else []),
                        *([neutral_note] if neutral_note else []),
                        *([few_note] if few_note else []),
                        *asset_notes,
                        *assembled.notes,
                    ]
                )
            ),
            "compositor": rendered.metrics,
            "gate_results": {**rendered.metrics, "duplicate_distance": duplicate_distance},
            "gates": gates,
            "pass": all(gates.values()),
            "needs_a_look": bool(reasons),
            "needs_a_look_reasons": list(dict.fromkeys(reasons)),
            "frame_scores": candidate["score"],
            "score": feed_score,
            "concept_key": {
                "frame": candidate["t"],
                "plate": " + ".join(str(part) for part in (creative_brief.get("plate"), creative_brief.get("panel")) if part),
                "headline": headline,
                "side": creative_brief.get("subject_side"),
            },
        }
        card[RECIPE] = {
            "candidate": candidate,
            "direction": creative_brief,
            "plates": {key: plates[key] for key in [str(creative_brief["plate"])] if key in plates},
            "panels": {key: panels[key] for key in [creative_brief["panel"]] if key in panels},
            "why": staged_why,
        }
        card["notices"].append(f"frame-and-plate: {staged_why}")
        card["creative"]["attempts"] = [*attempts, *creative.attempts]
        return card, output_hash, (compose_started, composed), (scored_at, scored)

    rendered_slots = iter(picture_map(plate_card, slots, workers)) if independent else None
    for work_ahead in (write_ahead, draw_ahead) if piped else ():
        target = contextvars.copy_context().run
        helpers.append(threading.Thread(target=target, args=(work_ahead,), name="rushes-thumbs-ahead", daemon=True))
        helpers[-1].start()
    for index, candidate in slots:
        try:
            earlier = list(prior_headlines), list(prior_directions)
            card, value, compose_span, score_span = next(rendered_slots) if rendered_slots else plate_card((index, candidate))
            while broken := _broken(card):  # looked at again when it is finished: never a cut head or a halo
                compose_intervals.append(compose_span)
                score_intervals.append(score_span)
                kept_choice = candidate["score"].get("manual") or candidate.get("subject_still")
                other = None if kept_choice else next_frame(candidate)
                candidate = other or {**candidate, "cutout": None, "cutout_reason": broken}
                candidate["instead"] = f"{_instead(candidate)}: {broken}"
                prior_headlines[:], prior_directions[:] = earlier
                card, value, compose_span, score_span = plate_card((index, candidate))
            compose_intervals.append(compose_span)
            score_intervals.append(score_span)
            distance = min((_hash_distance(value, old) for old in output_hashes), default=None)
            output_hashes.append(value)
            card["gate_results"]["duplicate_distance"] = distance
            card["gates"]["distinct_candidate"] = distance is None or distance >= int(settings.get("min_phash_distance", 10))
            card["pass"] = all(card["gates"].values())
        except (RushesError, OSError, ValueError, RuntimeError) as error:
            if not staged_cards:
                drop_ahead()
                raise
            best = max(staged_cards, key=lambda item: item["score"]["total"])
            staged = best["staged"]
            reason = f"{staged_why}; frame-and-plate failed: {error}; repeated the best staged concept"
            # Prefer an unused presenter frame, then any usable frame different from the original.
            used_times = {item["source_t"] for item in cards}
            alternatives = [
                row
                for row in [candidate, *candidates]
                if row.get("cutout")
                and not row.get("cutout_reason")
                and row["cutout"][1].get("face")
                and row["t"] != best["source_t"]
            ]
            presenter_frame = min(alternatives, key=lambda row: row["t"] in used_times, default=candidate)
            card = _staged_card(
                ctx,
                presenter_frame,
                (width, height),
                work,
                index - 1,
                staged["concept"],
                staged["scenes"],
                best["creative"],
                [reason],
                repeat=True,
            )
            if card["source_t"] == best["source_t"]:
                card["notices"].append("no different presenter frame available")
        cards.append(card)
        report(PICK_SHARE + (1 - PICK_SHARE) * (index / max(1, len(candidates[:count]))), f"thumbnail {index}: written")

    if only is not None:
        return finish({"items": cards}, [])
    if faceless and not still_candidates and manual is None:
        _readable_first(cards)

    def own(card: dict) -> bool:
        """A supplied still or the person's own frame."""
        at = card.get("source_t")
        chosen = manual is not None and at is not None and abs(float(at) - float(manual) - offset) < 0.001
        return chosen or (card.get("subject_source") or {}).get("kind") == "still"

    weak = [*_leave_out_weak(cards, own), *(_said_weak({"t": row["t"], "worth": row}) for row in faint)]
    _distinct_concepts(cards)
    for card, position in zip(cards, rank([card["score"] for card in cards]), strict=True):
        card["score"]["rank"] = position
    judge_timing = {"score": 0.0}
    verdict = _judged(cards, cfg, judge_timing, title)
    _record_scores(ctx, cards, verdict)
    if staged_cards:
        lanes.append("gpu (scene)")
    lane = " + ".join(lanes)
    ctx.events.set_lane(lane)
    steps_s["compose"] = _elapsed(compose_intervals)
    score_seconds = _elapsed(score_intervals) + judge_timing["score"]
    render_seconds = time.monotonic() - staged_started - score_seconds
    timings = {"pick": pick_seconds, "score": score_seconds, "cutout": cutout_seconds, "render": render_seconds}
    log("thumbnails: " + ", ".join(f"{k} {v:.2f}s" for k, v in {**timings, **steps_s}.items()))
    return finish(
        {
            "items": cards,
            "lane": lane,
            "timings": timings,
            "steps": steps_s,
            "subject_stills": still_records,
            "staged": staged_record,
            "judge": verdict,
            **better,
            **_missing(ctx, cards, count, FEW_PICTURES if faceless else FEW_PORTRAITS, weak),
        },
        rows,
    )


def _designed(settings: dict) -> bool:
    """Whether the thumbnails are designed from ideas and layouts (`rushes.thumbs.design_set`): what ``auto`` does. A style
    that a person named keeps its own look, and ``formats = "off"`` turns the layouts off."""
    return str(settings.get("style") or "auto") == "auto" and settings.get("formats", "auto") != "off"


SHOTS = 8  # pictures of the edit that ideas can be drawn on
NEW_ON_SCREEN = 0.012  # share of a recorded screen that must have changed for it to be another picture
SAME_VIEW = 0.80  # of `formats.same_place`: two frames of one camera shot, not a place before and after
PRIVATE_SHOT = "a recorded screen is not used: it shows text that looks private"


def _span(at: float, scenes: list[float], end: float) -> tuple[float, float]:
    """The camera shot a moment lies in."""
    return max([t for t in scenes if t <= at + 1e-3], default=0.0), min([t for t in scenes if t > at + 1e-3], default=end)


def _without_text(path: Path, boxes: list, out: Path) -> bool:
    """Cut the edge with a burned-in clock or counter off a frame. False when that text is not at an edge."""
    with Image.open(path) as source:
        image = source.convert("RGB")
    w, h = image.size
    x0, y0, x1, y1 = 0.0, 0.0, float(w), float(h)
    for bx, by, bw, bh in boxes:
        ways = {"top": by + bh, "bottom": h - by, "left": bx + bw, "right": w - bx}
        side = min(ways, key=lambda name: ways[name] / (h if name in ("top", "bottom") else w))
        if ways[side] > 0.2 * (h if side in ("top", "bottom") else w):
            return False
        if side == "top":
            y0 = max(y0, by + bh)
        elif side == "bottom":
            y1 = min(y1, by)
        elif side == "left":
            x0 = max(x0, bx + bw)
        else:
            x1 = min(x1, bx)
    image.crop((round(x0), round(y0), round(x1), round(y1))).save(out)
    return True


def _look_again(shot: dict, work: Path) -> dict | None:
    """What a frame of the edit shows, measured on the frame itself: faces, text that is burned in or on a screen, and the
    thing that stands out. None when it cannot be used."""
    path = Path(shot["path"])
    with Image.open(path) as source:
        image = source.convert("RGB")
    rgb = np.asarray(image, np.uint8)
    if shot.get("kind") == "screen":
        lines = ocr_lines(image)
        if lines is None:  # nobody read it: it is only shown whole
            return {**shot, "focus": [0.0, 0.0, 1.0, 1.0], "lines": [], "note": SCREEN_UNREAD}
        area = image.width * image.height
        hidden = [
            box for text, sure, box in lines
            if box and (is_private(text) or sure < 0.55 and (box[2] - box[0]) * (box[3] - box[1]) >= 0.01 * area)
        ]  # fmt: skip
        if hidden or any(is_private(text) for text, _sure, _box in lines):
            return None
        rows = [
            (text, sure, [box[0] / image.width, box[1] / image.height, (box[2] - box[0]) / image.width, (box[3] - box[1]) / image.height])
            for text, sure, box in lines
            if box and sure >= 0.7
        ]  # fmt: skip
        tallest = max(rows, key=lambda row: row[2][3], default=None)
        return {**shot, "lines": rows, "focus": tallest[2] if tallest else [0.1, 0.1, 0.6, 0.6]}
    boxes = burned.text_boxes(rgb)
    if boxes and shot.get("again"):  # a clock changes: a look a little earlier and later finds all of its digits
        for more in shot["again"]():
            boxes += burned.text_boxes(more)
        boxes = [(x - 0.4 * h, y - 0.5 * h, w + 0.8 * h, 2 * h) for x, y, w, h in boxes]
    if boxes:
        clean = work / f"{path.stem}-clean.png"
        if not _without_text(path, boxes, clean):
            shot = {**shot, "strength": 0.6 * float(shot.get("strength") or 0)}
        else:
            shot, path = {**shot, "path": clean}, clean
            with Image.open(path) as source:
                rgb = np.asarray(source.convert("RGB"), np.uint8)
    faces = [box for box in detect_faces(Image.fromarray(rgb)) or [] if len(box) < 5 or box[4] >= 0.7]
    if faces and max(face[3] for face in faces) >= 0.14:
        biggest = max(faces, key=lambda face: face[3])
        return {**shot, "kind": "person", "face": [float(v) for v in biggest[:4]], "lines": []}
    focus = subject_box(rgb)
    size = focus[2] * focus[3]
    lab = cv2.cvtColor(cv2.resize(rgb, (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    shot = {**shot, "warm": round(float(lab[..., 1:].sum(axis=2).mean()), 1), "light": round(float(lab[..., 0].mean()), 1)}
    return {**shot, "kind": "thing", "focus": list(focus), "one_thing": 0.06 <= size <= 0.42 and focus[2] < 0.72, "lines": []}


def _cutter(ctx: Ctx, work: Path, settings: dict, threads: int, steps_s: dict[str, float]) -> Callable[[dict], Path | None]:
    """Cuts the person out of a frame. The small matte steps in when the large one is not here: the person stays in their own
    picture, so its softer edge does not show. None when neither can, or when a head is not whole."""
    matte: BoundEngine | None = None
    tried = False

    def engine() -> BoundEngine | None:
        nonlocal matte, tried
        if not tried:
            tried = True
            matte, why = _cutout_engine(ctx)
            if matte is None:
                with contextlib.suppress(RushesError):
                    matte = ctx.engines.select("matte", remote="off", choice="matte/mediapipe")
                log(f"INFO: thumbnails: {why}" + ("; the small matte is used" if matte else ""))
        return matte

    def cut(shot: dict) -> Path | None:
        bound = engine()
        if bound is None or not shot.get("face"):
            return None
        with Image.open(shot["path"]) as image:
            w, h = image.size
        box = [shot["face"][0] * w, shot["face"][1] * h, shot["face"][2] * w, shot["face"][3] * h]
        try:
            ((path, info),) = cached_cutouts(
                [Path(shot["path"])], bound, work / "matte-cache", face_boxes=[box], skin_strength=0.0,
                accent=ctx.p("brand_values.accent_color", "#5965f2"), engine_params=_thumbnail_matte_params(ctx, bound),
                defringe_px=float(settings.get("defringe_px", 40.0)), threads=threads, head_crop=True, workers=1, steps_s=steps_s,
            )  # fmt: skip
        except (RushesError, OSError, ValueError) as error:
            log(f"INFO: thumbnails: no cut-out: {getattr(error, 'message', error)}")
            return None
        if info.get("reason"):
            return None
        with Image.open(path) as made:
            alpha = np.asarray(made.getchannel("A"), np.float32) / 255
        if broken := head_fault(alpha, box):
            log(f"INFO: thumbnails: no cut-out: {broken}")
            return None
        return path

    return cut


def _design_card(ctx: Ctx, card: design_set.Card, number: int, work: Path, facts: dict) -> dict:
    """One designed thumbnail as the artifact holds it, written to its files."""
    design, idea, seen = card.design, card.idea, card.look
    output, brief = ctx.o(f"thumbnail_{number}.jpg"), work / f"brief_{number}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    card.drawn.image.save(output, quality=94, subsampling=0)
    brief.write_text(
        json.dumps({"schema": "rushes.thumb-design/1", "idea": idea, "design": design}, indent=2, sort_keys=True, default=str)
        + "\n",
        encoding="utf-8",
    )
    spec = formats.BY_ID[idea["format"]]
    drawn = card.drawn
    size = drawn.image.size
    face = subject = None
    if drawn.face is not None:
        face = np.zeros((size[1], size[0]), np.float32)
        x0, y0, x1, y1 = (round(v) for v in drawn.face)
        face[max(0, y0) : max(0, y1), max(0, x0) : max(0, x1)] = 1
    elif drawn.subject is not None:
        subject = np.zeros((size[1], size[0]), np.float32)
        x0, y0, x1, y1 = (round(v) for v in drawn.subject)
        subject[max(0, y0) : max(0, y1), max(0, x0) : max(0, x1)] = 1
    heights = [box[3] - box[1] for box in drawn.metrics.get("ink") or []]
    limits = {
        **table(ctx.profile.section("thumbnails"), "score"),
        "max_words": max(1, spec.words[1], len(drawn.words.split()) if design.get("exact") else 0),
    }
    main = design["pictures"][0]
    looks = expression_value(facts.get("scores", {}).get(str(main.get("t")))) if main["kind"] == "person" else None
    feed = score_candidate(
        drawn.image,
        Layout(
            drawn.words, max(heights) * 320 / size[0] if heights else None, drawn.text if drawn.lines else None, subject, face
        ),
        limits,
        expression=looks,
        wordless=not drawn.lines,
    )
    serious = {name: name not in seen.faults for name, (_said, hard) in FAULTS.items() if hard}
    gates = {name: feed["gates"][name] for name in ("readable_at_168", "readable_at_320", "headline_words")} | serious
    feed["total"] = round(float(np.clip(seen.score, 0, 1)), 4)
    feed["gates"] = gates
    reasons = [f"look at it: {FAULTS[name][0]}" for name in seen.serious]
    if not gates["readable_at_168"] or not gates["readable_at_320"]:
        reasons.append("the words are hard to read in a list of videos")
    shown = facts["shots"].get(str(main.get("t")), {})
    if shown.get("fault"):
        reasons.append(shown["fault"])
    notices = [text for text in (shown.get("note"), None if shown.get("in_edit", True) else NOT_IN_EDIT) if text]
    return {
        "file": str(output),
        "brief": str(brief),
        "source_t": None if main.get("t") is None else round(float(main["t"]) + facts["offset"], 3),
        "generated": _generated_in(ctx, design["pictures"], facts),
        "subject_role": facts["role"] if main["kind"] == "person" else None,
        "layout": idea["format"],
        "text": " ".join(drawn.words.split()),
        "creative": {"tier": idea.get("by") or "rules", "model": facts.get("model") if idea.get("by") == "model" else None, "attempts": facts.get("attempts") or [], "flags": []},
        "cutout": {"file": main["cutout"]} if main.get("cutout") else None,
        "face_reason": None,
        "plates": [{"id": f"picture-{i}", "kind": p["kind"], "description": _plate_description(p["kind"], Path(p["path"]), "a frame of the recording")} for i, p in enumerate(design["pictures"], 1)],
        "panels": [],
        "notices": notices,
        "compositor": drawn.metrics,
        "gate_results": {**drawn.metrics, "marks": seen.marks},
        "gates": gates,
        "pass": all(gates.values()),
        "needs_a_look": bool(reasons),
        "needs_a_look_reasons": list(dict.fromkeys(reasons)),
        "frame_scores": facts.get("scores", {}).get(str(main.get("t"))) or {},
        "score": feed,
        "design": {
            "format": idea["format"],
            "name": spec.name,
            "idea": idea.get("id"),
            "promise": idea["promise"],
            "why": _why_format(idea, facts),
            "side": design.get("side"),
            "faults": seen.said(),
        },
        RECIPE: {"design": design, "idea": idea, "shots": facts["material"]},
    }  # fmt: skip


def _generated_in(ctx: Ctx, pictures: list[dict], facts: dict) -> bool | None:
    """Whether a generated picture shows in a design: an insert of the edit by its own note, a second frame by the recording
    it comes from. The first frame is looked up for every kind of thumbnail (`_noted`)."""
    inserts = {str(shot.get("path")): shot.get("generated") for shot in facts["material"]["shots"] if shot.get("t") is None}
    parts: list[bool | None] = []
    for place, picture in enumerate(pictures):
        if picture.get("t") is None:
            parts.append(inserts.get(str(picture.get("path"))))
        elif place:
            at = float(picture["t"]) + facts["offset"]
            parts.append(made_facts.safely(lambda at=at: made_facts.pictures_of(facts["ingest"], ctx.take, at)).generated)
    return True if True in parts else None if None in parts else False


def _gather(ctx: Ctx, lent: SimpleNamespace) -> tuple[formats.Material, list[str]]:
    """What the recording offers for ideas: what is said, the edit's own cards, the speaker's good frames and the best
    frames of its other shots. Times are take time."""
    notes: list[str] = [WITHOUT_SPEAKER] if lent.no_speaker and not lent.rows and not lent.stills else []
    scenes = [float(scene["t"]) for scene in lent.presenter.get("scenes") or []]
    end = max((b for _a, b in lent.windows), default=0.0)
    track = [sample for sample in lent.presenter.get("faces") or [] if sample.get("box")]

    def usable(row: dict) -> dict | None:
        """The same for a shot nobody needs: none where the picture ends before the sound, or is damaged."""
        try:
            return frame(row, "shot")
        except RushesError as error:
            log(f"INFO: thumbnails: a picture is left out: {error.message}")
            return None

    def frame(row: dict, name: str) -> dict:
        """A frame of the recording as a shot, with its file."""
        at = float(row["t"])
        path = _grab(str(lent.rush), at, lent.work / f"{name}-{at:.3f}.png", lent.exposure)
        t = round(at - lent.offset, 3)

        def again() -> list[np.ndarray]:
            found = []
            for k, away in enumerate((-0.4, 0.4)):
                with (
                    contextlib.suppress(RushesError),
                    Image.open(_grab(str(lent.rush), at + away, lent.work / f"look-{k}.png")) as image,
                ):
                    found.append(np.asarray(image.convert("RGB"), np.uint8))
            return found

        shot = {"t": t, "path": path, "span": _span(t, scenes, end), "manual": bool(row.get("manual")), "again": again}
        return {
            **shot,
            "in_edit": row.get("in_edit", True),
            "fault": row.get("fault"),
            "strength": row.get("strength"),
            "scores": row,
        }

    def speaker(row: dict) -> dict | None:
        box = _face_at(track, float(row["t"]) - lent.offset)
        return (
            None
            if box is None
            else {**frame(row, "speaker"), "kind": "person", "face": [float(v) for v in box[:4]], "strength": 0.6, "again": None}
        )

    people: list[dict] = []
    for still in lent.stills:
        with Image.open(still["path"]) as image:
            x, y, w, h = still["face_box"]
            face = [x / image.width, y / image.height, w / image.width, h / image.height]
        people.append(
            {
                "t": None,
                "still": str(still["path"]),
                "path": still["path"],
                "kind": "person",
                "face": face,
                "strength": 0.7,
                "scores": still["score"],
                "in_edit": True,
            }
        )
    good = (
        [row for row in flattering_first(lent.rows) if "shot" not in row and not row.get("manual")] if not lent.faceless else []
    )
    for row in good:
        if len(people) >= max(4, lent.count + 1):
            break
        if any(p["t"] is not None and abs(float(row["t"]) - lent.offset - p["t"]) < 0.45 for p in people) or lent.fault(row):
            continue
        if found := speaker(row):
            people.append(found)
    shots: list[dict] = []
    previews: list[np.ndarray] = []

    def is_screen(t: float) -> bool:
        return any(a <= t <= b for a, b in lent.screens)

    def add(shot: dict) -> None:
        """Take a shot when it shows something that no other one shows."""
        with Image.open(shot["path"]) as image:
            small = np.asarray(image.convert("RGB").resize((192, 108), Image.Resampling.BOX), np.uint8)
        for other, old in zip(shots, previews, strict=True):
            if shot["kind"] == "screen" == other["kind"]:
                if float((np.abs(small.astype(int) - old).max(axis=2) > 24).mean()) < NEW_ON_SCREEN:
                    return
            elif formats.same_place(small, old) > SAME_VIEW and not formats.looks_changed(small, old):
                return
        found = _look_again(shot, lent.work)
        shot.pop("again", None)
        if found is None:
            notes.append(PRIVATE_SHOT)
            return
        found.pop("again", None)
        shots.append(found)
        previews.append(small)

    # a recorded screen changes without a cut: it is looked at evenly, and only what is new on it counts
    lengths = [(a, b) for a, b in lent.screens if b - a >= 1.0]
    total = sum(b - a for a, b in lengths)
    for k in range(SHOTS if total else 0):
        at = total * (k + 0.5) / SHOTS
        for a, b in lengths:
            if at < b - a:
                row = {"t": a + at + lent.offset, "strength": 0.3}
                if not any(x <= a + at <= y for x, y in lent.private) and not lent.fault(row) and (shot := usable(row)):
                    add({**shot, "kind": "screen"})
                break
            at -= b - a
    if lent.faceless:
        rows = [row for row in lent.rows if "shot" in row and not row.get("manual")]
    else:  # the parts of the edit between two cuts that show no face
        parts = [(max(a, x), min(b, y)) for a, b in lent.windows for x, y in itertools.pairwise([0.0, *scenes, max(end, 1e9)])]
        seen = [float(sample["t"]) for sample in track]
        parts = [(a, b) for a, b in parts if b - a >= 0.8 and not any(a + 0.3 < t < b - 0.3 for t in seen)]
        rows = lent.search({**lent.presenter, "faces": []}, parts, 3 * SHOTS, True) if parts else lent.more(3 * SHOTS)
    spans: dict[tuple, int] = {}
    for row in rows:
        if len(shots) >= SHOTS + 2:
            break
        t = float(row["t"]) - lent.offset
        span = _span(t, scenes, end)
        if is_screen(t) or spans.get(span, 0) >= 2 or lent.fault(row):
            continue
        if (shot := usable(row)) is not None:
            spans[span] = spans.get(span, 0) + 1
            add({**shot, "kind": "thing"})
    # a camera shot whose pictures are all weak alone can still be the "before" of another one
    seen = [float(sample["t"]) for sample in track]
    for a, b in [(max(a, x), min(b, y)) for a, b in lent.windows for x, y in itertools.pairwise([0.0, *scenes, max(end, 1e9)])]:
        middle = (a + b) / 2
        row = {"t": middle + lent.offset, "strength": 0.05}
        if b - a < 0.8 or is_screen(middle) or any(a <= shot["t"] <= b for shot in shots if shot["t"] is not None):
            continue
        if len(shots) >= SHOTS + 4 or any(a + 0.3 < t < b - 0.3 for t in seen) or lent.fault(row):
            continue
        if any(x <= middle <= y for x, y in lent.private):
            continue
        if (shot := usable(row)) is not None:
            add({**shot, "kind": "thing"})
    for row in lent.broll[:3]:
        if lent.unclean(str(row["file"]), float(row["t"])) or len(shots) >= SHOTS + 4:
            continue
        path = _grab(str(row["file"]), float(row["t"]), lent.work / f"insert-{len(shots)}.png")
        add(
            {
                "t": None,
                "file": str(row["file"]),
                "path": path,
                "kind": "thing",
                "strength": 0.35,
                "in_edit": True,
                "scores": {},
                "generated": row.get("generated"),
            }
        )
    for shot in shots:
        shot["strength"] = float(shot.get("strength") or 0.0)
    pairs = []
    for a in range(len(shots)):
        for b in range(len(shots)):
            one, other = shots[a], shots[b]
            if one["t"] is None or other["t"] is None or one["t"] >= other["t"] or "screen" in (one["kind"], other["kind"]):
                continue
            if formats.same_place(previews[a], previews[b]) >= formats.SAME and formats.looks_changed(previews[a], previews[b]):
                pairs.append((a, b))
    cues = list(lent.graphics.get("cues") or [])
    cards = [text for kind in ("stat-card", "title-card") for text in card_texts(cues, kind) if text and _cleared(ctx, text)]
    number = formats.series_number(lent.title, str(table(lent.settings, "poster").get("number") or ""))
    material = formats.Material(
        lent.title,
        lent.words,
        cards,
        shots,
        people,
        formats.chart_values(cues),
        number,
        pairs,
        "it is offered beside these when a local image model is ready",
    )
    return material, list(dict.fromkeys(notes))


def _eyes(ctx: Ctx, cfg: dict) -> tuple[Any, Any]:
    """The two questions for a model that can see, or nothing: pictures leave this computer only when the setting for it is
    on (``thumbnails.judge.send_frames``), or when the service a person chose for this job may see them."""
    if not sees_pictures(cfg):
        return None, None

    def better(new: Any, old: Any, swapped: bool) -> str | None:
        a, b = (old, new) if swapped else (new, old)
        return which_is_better(a.drawn.image, b.drawn.image, a.drawn.words, b.drawn.words, cfg)

    return better, lambda cards: sees_faults([card.drawn.image for card in cards], cfg)


def _designs(
    ctx: Ctx, lent: SimpleNamespace, better: dict, still_records: list[dict], only: SimpleNamespace | None
) -> tuple[dict, list[dict]]:
    """The thumbnails designed from ideas (`rushes.thumbs.design_set`), or ``only`` one of them again."""
    started, work, cfg = time.monotonic(), lent.work, ctx.profile.tree()
    cut = _cutter(ctx, work, lent.settings, lent.threads, lent.steps_s)
    offset = lent.offset

    def grab(shot: dict) -> Path:
        path = Path(shot["path"]) if shot.get("path") else None
        if path is None or not path.is_file():
            path = _grab(str(lent.rush), float(shot["t"]) + offset, work / f"again-{float(shot['t']):.3f}.png", lent.exposure)
        shot["path"] = path
        return path

    notes: list[str] = []
    if only is None:
        material, notes = _gather(ctx, lent)
    else:
        material = formats.Material(**{**only.recipe["shots"], "words": lent.words})

    def chosen_frame(at: float, source_t: float | None = None) -> dict:
        """The frame a person chose, as a shot."""
        src = source_t if source_t is not None else _last_shown(lent.rush, at + offset, work)
        row = {"t": src, "manual": True}
        lent.fault(row)
        path = _grab(str(lent.rush), src, work / f"own-{src:.3f}.png", lent.exposure)
        t = round(src - offset, 3)
        track = [sample for sample in lent.presenter.get("faces") or [] if sample.get("box")]
        in_edit = any(a <= t <= b for a, b in lent.windows)
        shot = {
            "t": t,
            "path": path,
            "manual": True,
            "in_edit": in_edit,
            "fault": row.get("fault"),
            "strength": 0.5,
            "scores": {},
        }
        face = None if lent.faceless else _face_at(track, t)
        if face is not None:
            return {**shot, "kind": "person", "face": [float(v) for v in face[:4]]}
        found = _look_again({**shot, "kind": "screen" if any(a <= t <= b for a, b in lent.screens) else "thing"}, work)
        return found or {**shot, "kind": "whole", "focus": [0.1, 0.1, 0.8, 0.8], "fault": SCREEN_PRIVATE}

    eyes, seen_faults = _eyes(ctx, cfg) if only is None else (None, None)
    shop = design_set.Workshop(
        material=material, grab=grab, cut=cut, cleared=lambda text: _cleared(ctx, text), size=lent.size, words=lent.text,
        eyes=eyes, seen_faults=seen_faults, told=lambda f, what: lent.report(PICK_SHARE + (1 - PICK_SHARE) * f, what),
    )  # fmt: skip
    plain = {
        name: getattr(material, name) for name in ("title", "cards", "shots", "people", "values", "number", "pairs", "staged")
    }
    # a frame of the recording can be taken again at any time: only the files that cannot are kept with the set
    lasting = lambda shot: shot.get("t") is None or str(shot.get("path") or "").endswith("-clean.png")  # noqa: E731
    for name in ("shots", "people"):
        plain[name] = [shot if lasting(shot) else {k: v for k, v in shot.items() if k != "path"} for shot in plain[name]]
    shots = {str(shot["t"]): shot for shot in [*material.shots, *material.people]}
    facts: dict[str, Any] = {"offset": offset, "role": lent.role, "shots": shots, "material": plain, "ingest": lent.ingest}
    facts["scores"] = {name: shot.get("scores") or {} for name, shot in shots.items()}

    if only is not None:
        change = {name: value for name, value in {"text": lent.text, "format": only.format, "idea": only.idea}.items() if value}
        old = only.recipe.get("source_t")  # a thumbnail that an earlier version made keeps its moment
        if only.at is not None:
            change["shot"] = chosen_frame(float(only.at))
        elif old is not None:
            change["shot"] = chosen_frame(float(old) - offset, float(old))
        ideas = only.ideas
        facts["fits"] = formats.supported(material, ideas)
        card, said = design_set.remake(shop, only.recipe, change, ideas, only.shown)
        if card is None:
            raise RushesError("stage_failed", "; ".join(said) or "this change cannot be made")
        if "shot" in change:
            shots[str(change["shot"]["t"])] = change["shot"]
        made = _design_card(ctx, card, only.number, work, facts)
        _say(made, said)
        return {"items": [made]}, []

    if not (material.shots or material.people or lent.manual is not None):
        return _no_frame(ctx, lent, better, still_records, notes), []
    if lent.manual is not None:
        shop.first = chosen_frame(float(lent.manual), next((float(row["t"]) for row in lent.rows if row.get("manual")), None))
        shots[str(shop.first["t"])] = shop.first
    result = design_set.make_set(shop, cfg, lent.count, lent.settings.get("formats", "auto"))
    facts |= {"fits": result["formats"], "attempts": result["attempts"]}
    facts["model"] = next((a.get("model") for a in reversed(result["attempts"]) if a.get("ok")), None)
    cards = [_design_card(ctx, card, number, work, facts) for number, card in enumerate(result["cards"], 1)]
    scene = _made_scene(ctx, lent, material, cards, shop, facts)
    if notes:
        for card in cards:
            card["notices"] += notes
    if result["unfit"]:  # a person named them
        names = ", ".join(f"“{formats.BY_ID[name].name}”" for name in result["unfit"])
        for card in cards:
            card["notices"].append(f"this recording does not support the layout {names}: other layouts take its place")
    if result["few_formats"]:
        fitting = sum(row["fits"] for row in result["formats"].values())
        for card in cards:
            card["notices"].append(
                f"this recording supports {fitting} layout{'' if fitting == 1 else 's'}: the others are the same one with another picture"
            )
    for card, position in zip(cards, rank([card["score"] for card in cards]), strict=True):
        card["score"]["rank"] = position
    spent = {"score": 0.0}
    verdict = _judged(cards, cfg, spent, lent.title, True)
    _record_scores(ctx, cards, verdict)
    steps = {"pick": round(lent.pick_s, 3), **result["steps"], "judge": round(spent["score"], 3)}
    log("thumbnails: " + ", ".join(f"{name} {value:.1f} s" for name, value in steps.items()))
    weak = [
        f"{formats.BY_ID[row['idea_format']].name.lower()}: {row['why']}" if row.get("idea_format") else row["why"]
        for row in result["left_out"]
    ]
    timings = {
        "pick": lent.pick_s,
        "score": spent["score"],
        "cutout": lent.steps_s["matte"] + lent.steps_s["finish"],
        "render": time.monotonic() - started - spent["score"],
    }
    keep = ("id", "format", "words", "promise", "quote", "at", "by", "wins")
    document = {
        "items": cards,
        "lane": "cpu",
        "timings": timings,
        "steps": steps,
        "subject_stills": still_records,
        "judge": verdict,
        "ideas": [{name: idea.get(name) for name in keep} for idea in result["ideas"]],
        "formats": result["formats"],
        "layouts": design_set.layouts_for(material, result["ideas"]),
        "rounds": result["rounds"],
        **scene,
        **better,
        **_missing(ctx, cards, lent.count, lent.few if not weak else "", weak),
    }
    facts["material"]["ideas"] = result["ideas"]
    return document, [row for row in lent.rows if "shot" not in row or lent.faceless]


def _made_scene(
    ctx: Ctx,
    lent: SimpleNamespace,
    material: formats.Material,
    cards: list[dict],
    shop: design_set.Workshop,
    facts: dict,
) -> dict:
    """The staged layout, when a local image model can draw it: one made scene with the real person in it. It takes an empty
    place, or the place of the weakest thumbnail when it wins against it; a person's own words, frame and layouts stay. Returns what the artifact says about it."""
    chosen = design_set.wanted_formats(lent.settings.get("formats", "auto"))
    ready, why = image_ready(ctx, local_only=True, prompted=True)
    if not bool(ctx.p("thumbnails.provider_plate", True)) or chosen or lent.text or lent.manual is not None or ready is None:
        reason = "a made scene was not asked for" if ready else "no scene generator: " + "; ".join(why)
        facts["fits"]["staged"] = {"fits": False, "why": reason}
        return {"staged": {"used": False, "reason": reason, **({"compared": True} if ready else {})}}
    person = next((shot for shot in material.people if shot.get("face") and shot.get("path")), None)
    candidate: dict[str, Any] = {
        "t": None,
        "path": None,
        "cutout": None,
        "cutout_reason": "nobody presents the video",
        "score": {},
    }
    if person is not None and (made := design_set.cut_out(shop, person)) is not None:
        with Image.open(person["path"]) as image:
            w, h = image.size
        box = [person["face"][0] * w, person["face"][1] * h, person["face"][2] * w, person["face"][3] * h]
        at = None if person["t"] is None else float(person["t"]) + lent.offset
        candidate |= {
            "t": at,
            "path": person["path"],
            "cutout": (made, {"face": box}),
            "cutout_reason": None,
            "score": person.get("scores") or {},
        }
    attempts: list[dict] = []
    files = {card["file"]: Path(card["file"]).read_bytes() for card in cards}
    briefs = {card["brief"]: Path(card["brief"]).read_bytes() for card in cards}
    staged, reason = _staged_thumbnails(
        ctx, candidates=[candidate], title=lent.title, words=lent.words, graphics=lent.graphics, size=lent.size, work=lent.work,
        count=1, attempts=attempts,
    )  # fmt: skip
    if not staged:
        for name, content in (files | briefs).items():
            Path(name).write_bytes(content)
        facts["fits"]["staged"] = {"fits": False, "why": reason}
        return {"staged": {"used": False, "reason": reason}}
    card = staged[0]
    with Image.open(card["file"]) as image:
        picture = image.convert("RGB")
    seen = design_set.silent(picture)
    drawn, note = Path(card["file"]).read_bytes(), Path(card["brief"]).read_bytes()
    for name, content in (files | briefs).items():
        Path(name).write_bytes(content)
    weakest = min(range(len(cards)), key=lambda k: cards[k]["score"]["total"])
    room = len(cards) < lent.count
    wins = card["pass"] and not seen.serious and (room or seen.score > cards[weakest]["score"]["total"])
    facts["fits"]["staged"] = {"fits": True, "why": reason}
    if not wins:
        return {"staged": {"used": False, "compared": True, "reason": "a frame of the video won against the made scene"}}
    number = len(cards) + 1 if room else weakest + 1
    output, brief = ctx.o(f"thumbnail_{number}.jpg"), lent.work / f"staged_{number}.json"
    output.write_bytes(drawn)
    brief.write_bytes(note)
    card |= {"file": str(output), "brief": str(brief)}
    if room:
        cards.append(card)
    else:
        cards[weakest] = card
    return {"staged": {"used": True, "compared": True, "reason": reason}}


def _no_frame(ctx: Ctx, lent: SimpleNamespace, better: dict, still_records: list[dict], notes: list[str]) -> dict:
    """The cover when no frame can be used: a drawn background with the title, and the reason."""
    cards, seconds, weak = _band_thumbnails(
        ctx, rows=[], rush=lent.rush, exposure=lent.exposure, presenter=lent.presenter, offset=lent.offset, words=lent.words,
        graphics=lent.graphics, broll=[], title=lent.title, canvas=lent.size, work=lent.work, count=lent.count, fixed_text=lent.text,
        why_few=lent.few, pictures=True,
    )  # fmt: skip
    for card in cards:
        card["notices"] += notes
    timings = {"pick": lent.pick_s, "score": 0.0, "cutout": 0.0, "render": seconds}
    verdict = _judged(cards, ctx.profile.tree(), timings, lent.title, True)
    fewer = _missing(ctx, cards, lent.count, lent.few, weak)
    return {
        "items": cards,
        "lane": "cpu",
        "timings": timings,
        "subject_stills": still_records,
        "judge": verdict,
        **better,
        **fewer,
    }


def _why_format(idea: dict, facts: dict) -> str:
    """Why a thumbnail has its layout, in one sentence."""
    if idea.get("by") == "person":
        return "you chose the words or the layout"
    said = f"the video says “{idea['quote']}”" if idea.get("quote") else facts["fits"].get(idea["format"], {}).get("why", "")
    return f"{formats.BY_ID[idea['format']].name}: {said}"


def _noted(ctx: Ctx, ingest: dict, cards: list[dict]) -> list[dict]:
    """The cards with ``generated`` for everything their picture shows (True, False, or None when nobody can say) and the
    hash of the file it was said of (`rushes.generated_media`)."""
    stills = dict(subject_still.resolve(ctx.p("thumbnails.subject_still", []), _still_bases(ctx)))
    for card in cards:
        parts = [card["generated"]]
        source = card.get("subject_source") or {}
        used = str((card.get("concept_key") or {}).get("plate") or "")
        at = card.get("source_t")
        screen = not card.get("staged") and ("screen-" in used or "panel-" in used)
        if at is not None or screen:
            frames = lambda at=None if screen else float(at): made_facts.pictures_of(ingest, ctx.take, at)  # noqa: E731
            parts.append(made_facts.safely(frames).generated)
        if source.get("kind") == "still":
            path = stills.get(source["path"]) or source["path"]
            parts.append(made_facts.safely(lambda path=path: made_facts.look(path)).generated)
        card["generated"] = True if True in parts else None if None in parts else False
        card["sha256"] = made_facts.sha256_of(Path(card["file"]))
    return cards


def _check_scene(ctx: Ctx) -> None:
    """Thumbnails run concurrently with master QA. Check their own finished artifact here."""
    from .. import toolreport  # noqa: PLC0415

    ready = ctx._shared.get("tool_ready")
    if not ready or not ready["a local scene model"][0]:
        return
    row = toolreport.thumbnail_row(ctx.outdir, ctx.p, ready)
    if row["status"] == "fallback":
        message = f"first_choice: {row['best']}: {toolreport.line(row)}"
        fix = "check the scene generator and re-run thumbnails"
        ctx.events.notice("warning", message, fix=fix)
        if "first_choice" not in (ctx.p("qa.warn_only") or []):
            raise StageFailed(message, kind="gate_failed", fix=fix)
