"""Thumbnail direction: distinct real frames, one matte each, validated creative briefs, and one compositor.

Invariants:
- Use only kept, cleared transcript words and check headlines before rendering. Test: tests/test_thumbs.py::test_only_cleared_headline_sources
- Thumbnail exclusion windows cover scan-prohibited intervals. Test: tests/test_declared_reads.py::test_thumbnail_candidates_never_come_from_a_scan_drop
- An automatic portrait needs measured open eyes and a clear expression, even for the last slot. Test: tests/test_thumbs.py::test_flattering_first_never_offers_an_unmeasured_or_mid_word_frame
- Words that would cover a face get another edge, place or frame, else no words. Test: tests/test_thumbs_layouts.py::test_words_over_the_face_move_or_go
- No picture is written twice; every card says when the take has fewer than asked for. Test: tests/test_thumbs_pictures.py::test_a_still_take_gives_one_card_and_says_so
- A stronger outtake gets a notice only. Test: tests/test_thumbs_without_face.py::test_a_strong_outtake_is_only_a_suggestion_and_never_from_an_excluded_span
- Only intact frames the edit shows may reach a thumbnail. Test: tests/test_thumbs_integrity.py::test_kept_pictures
- A broken cut-out gives its slot to the next ranked frame. Test: tests/test_thumbs_integrity.py::test_retry_head
- Automatic candidates must clear the feed checks. The person can pin a frame. Test: tests/test_thumbs_fewer.py::test_a_weak_picture_is_left_out_and_the_result_says_so
- Footage nobody presents fills the thumbnail in every style, and a line of words is on one thumbnail only. Test: tests/test_thumbs_burned.py::test_footage_nobody_presents_fills_three_different_covers_without_a_model
- Words never lie over text burned into the footage. Test: tests/test_thumbs_burned.py::test_words_that_would_lie_over_burned_in_text_are_left_out
- A drawn background only when no frame is usable; each missing thumbnail has its reason. Test: tests/test_thumbs_without_face.py::test_footage_with_no_usable_frame_says_why_it_got_a_drawn_cover
- Changing the words reuses the measured frames, including for the single headline. Test: tests/test_thumbs_rounds.py::test_headline_reuses_measurements
- The frame chooser offers only strong, kept moments clear of exclusions. Test: tests/test_thumbs_rounds.py::test_frame_choices
"""

from __future__ import annotations

import contextvars
import hashlib
import itertools
import json
import re
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance

from .. import decisions, gatehelp, made_facts, privacy, redact
from ..artifacts import read_artifact, write_artifact
from ..cache import read_text_shared
from ..contract import RushesError
from ..damage import hits, take_spans
from ..detect import scan_text
from ..engines.ports import BoundEngine
from ..exposure_match import grade, source_filter
from ..generate import image as generate_image
from ..generate import image_ready
from ..hardware import decoder_args, max_memory_gb
from ..llm import TierBudget
from ..models import degraded
from ..phrases import NEUTRAL_TITLE, needs_context
from ..pipeline import REGISTRY, TAKE_EDITS, Ctx, StageFailed, cache_key, stage
from ..screen import main_role
from ..storyboard import pins
from ..thumbs import assemble as assemble_module
from ..thumbs import burned, ideas, integrity, offer, pick, rounds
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
from ..thumbs.compositor import render_brief
from ..thumbs.concept import scene_prompt, word_key, write_concepts
from ..thumbs.context import broll_frames
from ..thumbs.creative import CreativeRequest, CreativeResult, plain_creative, transcript_headline, write_creative
from ..thumbs.cutout import cached_cutouts, cutout_lane, detect_faces, picture_map, picture_workers
from ..thumbs.judge import judge as judge_candidates
from ..thumbs.pick import (
    EXPRESSION_DISTANCE,
    LIMITS,
    MIN_GAP_S,
    default_measure,
    expression_distance,
    frame_flattering,
    pick_frame_scores,
    pick_frames,
    presenter_faces,
    quality,
)
from ..thumbs.pictures import FULL_FACE, PLACES, SMALL_FACE, alike
from ..thumbs.pictures import phash as _phash
from ..thumbs.score import Layout, expression_value, layout_from_render, rank, study
from ..thumbs.score import score as score_candidate
from ..thumbs.screen_part import screen_part
from ..timeline import from_dicts, output_fps, screen_indices, video_offset_s
from ..util import jsave, log, run, vhash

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
    return needs_context(title)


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


def _holds(edl: dict, role: str) -> list[tuple[float, float]]:
    """A hold keeps the sound but replaces these source pictures with another frame."""
    fps = output_fps(edl)
    return [
        (piece["src0"] + first / fps, piece["src0"] + end / fps)
        for piece in edl["pieces"]
        for first, end in piece.get("cam_hold" if role == "cam" else "hold") or []
    ]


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


def _screen_pieces(ctx: Ctx, edl: dict, ingest: dict, at: float | None = None) -> list[dict]:
    """Reuse moves decisions. Standalone thumbnail runs can predate the moves artifact."""
    from .moves import classify_pieces, decoded_size  # noqa: PLC0415

    screen = read_artifact(ctx.w("screen.json"), "screen") if ctx.w("screen.json").exists() else {}
    if "decisions" in screen:
        indices = screen_indices(screen["decisions"], from_dicts(edl["pieces"]))
        if indices is not None:
            return [edl["pieces"][i] for i in indices]
    role = main_role(ingest, ctx.p("picture.layout", "single"), ctx.p("screen.source", "auto"))
    path, offset, size = Path(ingest["main"]), video_offset_s(ingest, "main"), decoded_size(ingest)
    pieces = [p for p in edl["pieces"] if at is None or p["src0"] <= at <= p["src1"]]
    found = classify_pieces(path, offset, size, pieces, role)  # one decode for every piece
    return [p for p, (decision, _) in zip(pieces, found, strict=True) if decision["source"] == "screen"]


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
    run([*cmd, str(dst)])
    return dst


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
    """Keep ranked shots and verified portraits. No usable portrait means no speaker."""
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
    rows: list[dict], rush: Path, work: Path, count: int, minimum: int, exposure: str | dict = "", work_height: int = 0
) -> list[dict]:
    """Check distinctness on a small preview. Extract only the winners at full resolution."""
    selected: list[dict] = []
    for row in flattering_first(rows):
        at = float(row["t"])
        if "shot" not in row and any(abs(at - old["t"]) < 0.45 for old in selected):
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
        if len(selected) >= count:
            break
    return selected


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
    masks: dict[str, np.ndarray] | None = None,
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
        "whole_head": masks is None or integrity.whole_head(masks),
        "face_not_covered": masks is None
        or "text" not in masks
        or bool(
            np.count_nonzero((masks["text"] > 0.5) & (masks["face"] > 0.5))
            <= staged_module.LIMITS["max_face_covered"] * np.count_nonzero(masks["face"] > 0.5)
        ),
        "subject_horizontal_edge": masks is None
        or float(metrics.get("subject_straight_horizontal_edge_px", 0)) < masks["subject"].shape[1] * 0.12,
        "subject_vertical_edge": float(metrics.get("subject_straight_vertical_edge_px", 0)) < canvas_height * 0.12,
        "subject_not_bleeding": not bool(metrics["subject_bleeds_off_frame"]),
        "distinct_candidate": duplicate_distance is None or duplicate_distance >= minimum_distance,
        "edge_halo": float(metrics.get("edge_halo", 0.0)) <= max_edge_halo,
    }


def _subject_stills(
    ctx: Ctx, work: Path, rush: Path, faces: list[dict], offset: float, limits: dict[str, float]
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
        baseline = subject_still.take_baseline(rush, faces, offset, measure)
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


def design_options(ctx: Ctx, style: str) -> dict:
    options = table(ctx.profile.section("thumbnails"), style) if style in ("band", "poster") else {}
    if style == "poster":
        from ..thumbs.poster import resolve_font  # noqa: PLC0415

        options["font"], _ = resolve_font(
            str(options.get("font") or ctx.p("brand_values.font", "") or ""),
            ctx.profile.path.parent,
            str(options.get("look") or "bold"),
        )
    return options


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
) -> tuple[list[dict], list[dict]]:
    """Up to ``count`` real frames for band thumbnails, presenter and footage alternating (presenter first) so the
    candidates differ in idea: flattering presenter picks at least ``MIN_GAP_S`` apart, then the edit's strongest
    B-roll frames that pass the plate gate, kept apart by perceptual hash. When those are too few, ``more(count)`` gives
    ranked frames of the edit's other shots. ``prepare(item)`` measures a frame (``item["worth"]``): one far weaker than the
    best gives its place to the next, and is returned in the second list."""
    spare = count + SPARE_FRAMES if count > 1 else count
    presenter: list[dict] = []
    for row in flattering_first(rows):
        at = float(row["t"])
        if "shot" in row or all(abs(at - old["t"]) >= MIN_GAP_S for old in presenter):
            presenter.append({"t": at, "row": row, "kind": "presenter"})
        if len(presenter) >= spare:
            break
    footage: list[dict] = []
    hashes: list[int] = []
    for position, row in enumerate(broll, 1):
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
        for index in range(max(len(presenter), len(footage))):
            yield from (items[index] for items in (presenter, footage) if index < len(items))
        if more is not None and len(picked) < count:
            yield from ({"t": float(row["t"]), "row": row, "kind": "presenter"} for row in more(count - len(picked)))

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
NO_MODEL = "the headline comes from the edit’s own cards or spoken words"
NO_LINE = "This picture has no words because no unused line clearly fits it."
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
    pool: list[dict],
) -> tuple[list[dict], float, list[str]]:
    """The headline-band style (`rushes.thumbs.band`): one real frame per candidate, one band, one line; or, with
    ``style = "poster"``, the same frames with one to three big words straight on the picture (`rushes.thumbs.poster`).
    ``position`` and ``words_share``: where the headline may go and how far it reaches. ``pictures``: nobody presents the
    video, so a line must be clear without them; ``title_works``: whether the title is such a line. Returns the cards, the seconds spent
    drawing, and what was wrong with each picture left out as too weak."""
    from ..thumbs.band import MAX_WORDS as BAND_WORDS  # noqa: PLC0415
    from ..thumbs.band import headline_words, render_band  # noqa: PLC0415
    from ..thumbs.cutout import detect_faces  # noqa: PLC0415
    from ..thumbs.poster import render_poster, resolve_font  # noqa: PLC0415

    settings = ctx.profile.section("thumbnails")
    band = table(settings, "band")
    poster = table(settings, "poster")
    if style == "poster":  # the poster's fixed text plays the series text's part
        band = {"series_text": str(poster.get("text") or "")}
        look = str(poster.get("look") or "bold")
        brand_font = str(ctx.p("brand_values.font", "") or "")
        font_path, font_note = resolve_font(str(poster.get("font") or brand_font), ctx.profile.path.parent, look)
    face_track = [sample for sample in presenter.get("faces") or [] if sample.get("box")]
    minimum = int(settings.get("min_phash_distance", 10))
    places = {"auto": ("bottom", "top"), "wide": PLACES, "side": ("left", "right")}.get(position, (position,))
    closeup = style == "poster" and str(poster.get("crop") or "frame") == "detail"
    found_faces: dict[Path, list[list[float]]] = {}
    unclear_faces: set[Path] = set()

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
        if item["kind"] == "presenter":
            track = _face_at(face_track, float(item["t"]) - offset)
            if not faces and track:
                faces = [[track[0] * image.width, track[1] * image.height, track[2] * image.width, track[3] * image.height]]
            if faces and not track and not item["row"].get("screen") and not pick.clear_portraits(item["t"], image, faces):
                unclear_faces.add(item["path"])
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
    frames, left_out = _band_frames(rows, rush, exposure, broll, work, count, minimum, more, prepare)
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
    render_seconds = 0.0
    cards: list[dict] = []
    prior_headlines: list[str] = []
    prior_directions: list[dict[str, Any]] = []

    def render(item: dict, line_words: list[str], accent: set[int], layout: str = "own", ocr: bool = True) -> Any:
        made = draw(item, line_words, accent, layout, ocr)
        made.gates["whole_head"] = integrity.whole_crop(made.metrics["crop"], found_faces[item["path"]])
        if item["path"] in unclear_faces:
            made.gates["eyes_open"] = False
        return made

    def draw(item: dict, line_words: list[str], accent: set[int], layout: str, ocr: bool) -> Any:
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
                design=ideas.layout(" ".join(line_words)) if not fixed_text else "",
                max_words=max(max_words, len(line_words)),  # already a phrase that fits, or the user's own words
                box=box,
                text_boxes=text_of(item, image) if line_words else None,
                ocr=ocr,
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
        for row in spare[:SPARE_FRAMES]:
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
        into the footage. ``given``: the user's own words; others never cost a card its picture for such a text."""
        item: dict = frames[index - 1]
        first = render(item, line_words, accent)
        if all(first.gates.values()):
            return item, first, None
        failed = ", ".join(name.replace("_", " ") for name, ok in first.gates.items() if not ok)
        face = not first.gates[face_gate]
        writing = not first.gates["clear_of_burned_in_text"]
        covers = face or writing
        clear = None if covers or not first.gates["whole_head"] else (item, first, None)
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
        # Honour a chosen frame only while its head is intact.
        own = first.gates["whole_head"] and ((item.get("row") or {}).get("manual") or (writing and not face and not given))
        for other in [item] if own else itertools.chain([item], swaps, spare_frames()):
            for layout in layouts:
                if other is item and layout == "own":
                    continue
                trial = render(other, line_words, accent, layout)
                if layout == "beside" and trial.metrics["position"] not in ("left", "right"):
                    continue  # no room beside this face
                if not trial.gates.get(face_gate, trial.gates.get("clear_of_faces", True)):
                    continue
                if not trial.gates["clear_of_burned_in_text"] or not trial.gates["whole_head"]:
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
        if not face:
            return item, render(item, [], set()), WORDS_OVER_WRITING
        return item, render(item, [], set()), "no words: on every frame tried they would cover the face"

    def words_for(index: int, item: dict) -> tuple[list[str], set[int], Any, str]:
        """The headline of a card: its words, the accent words, who wrote it, and the fixed text when there is one."""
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
        series = fixed_text or str(band.get("series_text") or "")
        # A fixed headline leaves a model nothing to write, and a local one can take minutes to answer.
        creative = CreativeResult(None, "fixed") if series else write_creative(cfg, request)
        if series or (creative.brief and creative.source != "fallback"):
            lines = list((creative.brief or {}).get("lines") or [])
            line_words, accent = headline_words(lines, series, title, max_words)
        else:
            choices = ideas.choices(pool, item["t"] - offset if item.get("t") is not None else None, prior_headlines)
            line_words = choices[0]["words"].split() if choices else []
            accent = {i for i, w in enumerate(line_words) if ideas.NUMBER.search(w)}
        if not series and ideas.layout(" ".join(line_words)) == "contrast":
            accent = {len(line_words) - 1}
        if not _cleared(ctx, " ".join(line_words)):
            creative = CreativeResult(None, "fallback", flags=["headline blocked by scan"])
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
        output = work / f"thumbnail_{index}.jpg"
        output.parent.mkdir(parents=True, exist_ok=True)
        result.image.save(output, quality=94, subsampling=0)
        brief_file = work / f"brief_{index}.json"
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
        if item["kind"] == "procedural":
            reasons.append("no real frame: a drawn background was used")
        image = Image.open(item["path"])
        cards.append(
            {
                "_photo": rounds.Photo(
                    item["path"],
                    faces_of(item, image),
                    text_of(item, image),
                    result.metrics["crop"],
                    bool((item.get("row") or {}).get("screen")),
                ),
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
                ],
                "compositor": result.metrics,
                "gate_results": result.metrics,
                "gates": result.gates,
                "pass": all(result.gates.values()),
                "needs_a_look": bool(reasons),
                "needs_a_look_reasons": reasons,
                "frame_scores": {**(item.get("worth") or {}), **(item.get("row") or {})},
            }
        )
    return cards, render_seconds, said_weak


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
    pool: list[dict],
    fixed_text: str = "",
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
    # Compare the grounded proposals with the other written directions, without tier, author or generation order.
    available = {}
    options = [ideas.Idea(**{k: v for k, v in i.items() if k != "wins"}) for i in pool]
    for position, concept in enumerate(concepts.concepts):
        claim = word_key(concept["claim"])
        if (
            not claim
            or not _cleared(ctx, concept["claim"] + " " + concept["idea"])
            or not any(
                claim <= word_key(passage) and not ideas.QUALIFIED.search(passage)
                for passage in [*request.onscreen_text, *re.split(r"[.?!]", request.transcript_excerpt)]
            )
        ):
            problems.append("no kept passage supports the claim")
            continue
        line = concept["words"]
        if line and not (word_key(line) <= claim and ideas.adds(line, title) and _cleared(ctx, line)):
            line = ""
        idea = ideas.Idea(concept["idea"], line, concept["layout"], concept["claim"])
        if idea.question not in available:
            available[idea.question] = (position, {**concept, "words": line})
            options.append(idea)
    pool[:] = ideas.rank(title, options)
    # One scene costs a single generation. Keep it possible even under a one-image budget.
    for direction in sorted(pool, key=lambda i: i["layout"] == "before_after"):
        if direction["question"] not in available:
            continue
        position, concept = available[direction["question"]]
        if any(c["layout"] == concept["layout"] for c in cards):
            continue
        index = len(cards)
        if index >= count:
            break
        if fixed_text:
            concept = {**concept, "words": fixed_text}
        if not _cleared(ctx, concept["words"]):
            concept = {**concept, "words": ""}
        # Don't reserve half the generated picture for a portrait we can't use.
        if concept["person"] != "none" and not frame_flattering(candidates[index].get("score"))[0]:
            concept = {**concept, "person": "none"}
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
                cards.append(_staged_card(ctx, candidates[index], size, work, index, concept, scenes, creative, problems))
                problems = []
                break
    if len(cards) < count:
        why = "no usable scene: " + "; ".join(dict.fromkeys(problems)) if problems else "too few distinct concepts"
        return cards or None, f"staged scenes by {ready}. {why}" if cards else why
    tiers = ", ".join(dict.fromkeys(card["creative"]["tier"] for card in cards))
    return cards, f"staged scenes by {ready}, concepts from {tiers}"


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
    output: Path | None = None,
    variation: int = 0,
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
    if concept["person"] != "none" and frame_flattering(candidate.get("score"))[0]:
        if cutout is not None and not candidate.get("cutout_reason") and (cutout[1] or {}).get("face"):
            rgba = np.asarray(Image.open(cutout[0]).convert("RGBA"))
            person = staged_module.Person(rgba[..., :3], rgba[..., 3].astype(np.float32) / 255, tuple(cutout[1]["face"]))
        else:
            notices.append("no cut-out of the presenter for this concept: the scene stands alone")

    def panel(which: str) -> Image.Image:
        with Image.open(scenes[which]["file"]) as source:
            image = source.convert("RGB")
        if variation == 1:
            x, y = round(image.width * 0.06), round(image.height * 0.06)
            return image.crop((x, y, image.width - x, image.height - y))
        if variation == 2:
            return ImageEnhance.Contrast(image).enhance(1.12)
        return image

    if "before" in scenes:
        composite = staged_module.compose_before_after(panel("before"), panel("scene"), concept["words"], size)
    else:
        side = concept["person"] if person is not None else "none"
        if person is not None and side == "none":
            side = "left"
        composite = staged_module.compose_scene(panel("scene"), person, concept["words"], side, size)
    output = output or work / f"thumbnail_{index + 1}.jpg"
    output.parent.mkdir(parents=True, exist_ok=True)
    composite.image.save(output, quality=94, subsampling=0)
    gates = staged_module.checks(composite, limits)
    layout = Layout(
        composite.words,
        composite.metrics.get("text_px_at_320"),
        composite.masks.get("text"),
        composite.masks.get("subject"),
        composite.masks.get("face"),
    )
    shown = person is not None and "before" not in scenes  # the presenter's real face is in the picture
    feed = score_candidate(
        composite.image, layout, score_limits, expression=expression_value(candidate.get("score")) if shown else None
    )
    if not composite.words:  # no words is a choice here, not a failed headline
        for gate in ("readable_at_168", "readable_at_320", "headline_words"):
            feed["gates"][gate] = True
    if "subject" not in composite.masks:  # the scene is the subject: study() judges it (one large subject)
        for gate in ("subject_contrast", "saliency_on_focus"):
            feed["gates"].pop(gate, None)
    outlier = study(composite.image, layout=composite.layout, words=composite.words, text=composite.masks.get("text"))
    feed["study"] = outlier
    feed["total"] = (
        round((float(feed["total"]) + float(outlier["total"])) / 2, 4) if composite.words or shown else outlier["total"]
    )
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
    record["variation"] = variation
    record_file = output.with_suffix(".json")
    record_file.write_text(json.dumps(record, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    photo = candidate.get("_photo") or _photo(candidate["path"], candidate.get("t"), candidate["score"].get("box"))
    if shown:
        photo.matte = str(cutout[0])
    return {
        "_photo": photo,
        "frame_scores": candidate["score"] if shown else {},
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
        "concept_key": {
            "frame": candidate.get("t") if person is not None else None,
            "plate": " | ".join(record["scenes"][panel]["prompt"] for panel in scenes),
            "headline": composite.words,
            "side": composite.side,
        },
    }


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


def _judged(
    cards: list[dict],
    cfg: dict,
    timings: dict[str, float],
    pictures: bool = False,
    budget: TierBudget | None = None,
    title: str = "",
) -> dict:
    """The pairwise judge's verdict (#117): mark the judged best card and flag it when it needs a look. Its wall-clock
    time counts as scoring in ``timings``, never in the verdict: the artifact holds results, which repeat run to run.
    ``pictures``: they come best first, and two that are equally good are no fault."""
    started = time.monotonic()
    verdict = judge_candidates([{**c, "title": title} for c in cards], cfg, budget=budget)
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


def _photo(path: Path, at: float | None, track: list | None = None, *, preview: bool = False) -> rounds.Photo:
    with Image.open(path) as image:
        boxes = detect_faces(image) or ([track] if track else [])
        faces = [[x * image.width, y * image.height, w * image.width, h * image.height] for x, y, w, h, *_ in boxes]
        writing = [] if preview else burned.text_boxes(np.asarray(image.convert("RGB")))
        return rounds.Photo(path, faces, writing, source_t=at)


def cached_choice(path: Path, key: str, at: float) -> rounds.Photo | None:
    """A previously checked manual frame, including its face and writing boxes."""
    info = path.with_suffix(".json")
    if not path.is_file() or path.is_symlink() or info.is_symlink():
        return None
    try:
        prior = json.loads(info.read_text())
        if prior["key"] == key and prior["at"] == at:
            prior["photo"]["path"] = path
            return rounds.Photo(**prior["photo"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def chosen_photo(
    ctx: Ctx,
    at: float,
    path: Path,
    edl: dict,
    ingest: dict,
    role: str,
    presenter: dict,
    redacted: list[tuple[float, float]],
    height: int,
    exposure: str | dict = "",
    *,
    preview: bool = False,
) -> rounds.Photo | None:
    """A frame chosen in Studio. Check the chosen picture even if the face track missed the presenter."""
    if not usable(at, edl["pieces"], redacted + _holds(edl, role) + pick.exclusions(presenter)):
        return None
    source_t = at + float(presenter.get("offset") or 0)
    track = _face_at(presenter.get("faces") or [], at)
    if not pick.clean_frame(ingest[role], source_t, track):
        return None
    _grab(ingest[role], source_t, path, exposure, height)
    if not path.exists():
        return None
    screen = role == "main" and any(p["src0"] <= at <= p["src1"] for p in _screen_pieces(ctx, edl, ingest, at))
    if screen:
        with Image.open(path) as image:
            lines = ocr_lines(image)
        if lines is None or any(is_private(line) or not _cleared(ctx, line) for line, *_ in lines):
            return None
    photo = _photo(path, source_t, track, preview=preview)
    if photo.faces:
        with Image.open(path) as image:
            if not pick.clear_portraits(source_t, image, photo.faces):
                return None
    return replace(photo, screen=screen)


def _automatic_key(ctx: Ctx) -> str:
    """The stage inputs apart from thumbnail overrides. A new recording or privacy change invalidates every slot."""

    def inputs(c: Ctx) -> list[Path]:
        ingest = read_artifact(c.w("ingest.json"), "ingest")
        recordings = [Path(ingest[role]) for role in ("main", "cam") if ingest.get(role)]
        return [p for p in _inputs(c) if p != c.take / "edits.json"] + recordings

    return vhash([cache_key(ctx, replace(REGISTRY["thumbnails"], inputs=inputs)), ctx.edits().get("redact") or []])


def _measured(
    path: Path,
    key: str,
    analysis: dict,
    rush: Path,
    count: int,
    *,
    unusable: list[dict],
    outside: list[float] | None = None,
    **options: Any,
) -> list[dict]:
    """Keep the ranked shortlist and the reasons for empty shots, before inserting any manual pick."""
    try:
        data = json.loads(path.read_text())
        if data["key"] == key and all(isinstance(row.get("t"), (int, float)) for row in data["rows"]):
            unusable.extend(data["unusable"])
            if outside is not None:
                outside.extend(data.get("outside") or [])
            return data["rows"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    lost: list[dict] = []
    rows = pick_frame_scores(analysis, rush, count, unusable=lost, outside=outside, **options)
    presenter = next(iter(analysis["rushes"].values()))
    offset = float(presenter.get("offset") or 0)
    excluded = options["excluded"] + pick.exclusions(presenter)
    rows = [
        row
        for row in flattering_first(rows)
        if row.get("in_edit", True)
        and not row.get("transition")
        and not row.get("head_cropped")
        and pick.kept(row["t"] - offset, options["windows"])
        and pick.clear(row["t"] - offset, excluded)
        and not integrity.blinked(row.get("expression") or {})
        and not integrity.blinked(row)
    ]
    # An alternate crop can still contain the picker's array of pixels. It is never used for a rejected shot.
    for row in lost:
        row.pop("instead", None)
    jsave(path, {"key": key, "rows": rows, "unusable": lost, "outside": outside})
    unusable.extend(lost)
    return rows


def _frame_choices(rows: list[dict], offset: float, pieces: list[dict], redacted: list, presenter: dict) -> list[float]:
    """The picker's best frames in recording (take) seconds, with the same margins as a manual choice."""
    damaged = take_spans(presenter, pad=0.2)
    choices = []
    for row, weak in zip(rows, offer.weak_rows(rows), strict=True):
        at = round(float(row["t"]) - offset, 3)
        if weak or row.get("manual") or row.get("transition") or row.get("head_cropped"):
            continue
        if "shot" not in row and not frame_flattering(row)[0]:
            continue
        if at not in choices and usable(at, pieces, redacted) and not hits(damaged, at, at):
            choices.append(at)
            if len(choices) == SPARE_FRAMES:
                break
    return choices


def _automatic(work: Path, key: str, editing: bool) -> dict | None:
    """An edit or its undo can reuse the approved originals without re-picking or re-generating their peers."""
    try:
        data = json.loads((work / "originals.json").read_text())
        if data["key"] != key or not (editing or (work / "edited").exists()):
            return None
        marker = work / "edited"
        if marker.is_file():
            previous = json.loads(marker.read_text() or "{}")
            if previous.get("key") == key:
                data["accepted"] = previous["items"]
        for card in data["cards"]:
            photo = card["_photo"]
            scene_files = [panel["file"] for panel in card.get("staged", {}).get("scenes", {}).values()]
            if photo.get("matte"):
                scene_files.append(photo["matte"])
            for file in (photo["path"], card["file"], card["brief"], *scene_files):
                if not Path(file).resolve().is_relative_to(work.resolve()) or not Path(file).is_file():
                    return None
            card["_photo"] = rounds.Photo(**{**photo, "path": Path(photo["path"])})
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def restager(ctx: Ctx, *, root: Path | None = None) -> Callable:
    """Reuse the saved composition for both the full-size check in Studio and the finished thumbnail."""
    settings = ctx.profile.section("thumbnails")
    width, height = int(settings["width"]), int(settings["height"])
    work = ctx.w(DIR)

    def asset(path: Path) -> Path:
        if root is not None and not path.resolve().is_relative_to(root):
            raise ValueError("A picture for this thumbnail is missing.")
        return path

    def restage(base: dict, text: str, size: tuple[int, int], output: Path, variation: int) -> dict:
        photo = base["_photo"]
        if "staged" not in base:
            # Test the lighting change on a small proxy first. Only the winning change needs another composite.
            brief = json.loads(asset(Path(base["brief"])).read_text())
            plate = brief["plate"]
            if variation == 1 and not base["pass"]:
                for line in brief["headline"]["lines"]:
                    line["style"] = "white"
            elif variation == 1:
                plate["contrast"] = min(1.35, plate["contrast"] * 1.12)
            elif variation == 2:
                plate["tone"] *= 0.88
            else:
                side = "right" if brief["headline"]["lines"][0].get("x", 0) < width / 2 else "left"
                brief["headline"], _ = assemble_module._headline(
                    [{"text": w, "emphasis": i == 0} for i, w in enumerate(text.upper().split())],
                    side,
                    size,
                    panel="panel" in brief,
                )
            if size != (width, height):
                with Image.open(asset(Path(base["file"]))) as original:
                    small = original.resize(size)
                image = (
                    ImageEnhance.Contrast(small).enhance(1.12) if variation == 1 else ImageEnhance.Brightness(small).enhance(0.88)
                )
                image.save(output, quality=94, subsampling=0)
                return {**base, "file": str(output), "gates": dict(base["gates"]), "score": deepcopy(base["score"])}
            folder = work / f"candidate-{photo.index}"
            for field in (plate["file"], brief["subject"]["rgb"], brief["subject"]["alpha"]):
                asset(folder / field)
            if panel := brief.get("panel"):
                asset(folder / panel["file"])
            rendered = render_brief(brief, base_dir=folder)
            face = base["layout"] == "subject"
            scored = score_candidate(
                rendered.image,
                layout_from_render(brief, rendered, face_present=face),
                table(settings, "score") or None,
                expression=expression_value(base["frame_scores"]) if face else None,
            )
            gates = _gate_results(
                rendered.metrics,
                base["frame_scores"],
                face,
                False,
                None,
                0,
                height,
                float(settings.get("max_edge_halo", MAX_EDGE_HALO)),
                rendered.masks if face else None,
            )
            if not face:
                gates.pop("eyes_open")
                gates.pop("face_present")
            rendered.image.save(output, quality=94, subsampling=0)
            jsave(output.with_suffix(".json"), brief)
            return {
                **base,
                "file": str(output),
                "brief": str(output.with_suffix(".json")),
                "score": scored,
                "text": text,
                "gates": {**base["gates"], **gates, **scored["gates"]},
                "compositor": rendered.metrics,
                "gate_results": rendered.metrics,
            }
        direction = base["staged"]
        for panel in direction["scenes"].values():
            asset(Path(panel["file"]))
        if photo.matte:
            asset(Path(photo.matte))
        candidate = {
            "_photo": photo,
            "t": photo.source_t,
            "score": base["frame_scores"],
            "cutout": (photo.matte, base["cutout"]) if photo.matte else None,
        }
        card = _staged_card(
            ctx,
            candidate,
            size,
            work,
            0,
            {**direction["concept"], "words": text},
            direction["scenes"],
            base["creative"],
            base["notices"],
            output=output,
            variation=variation,
        )
        return {**base, **card}

    return restage


@stage(
    "thumbnails",
    edits=("thumbnail", "redact?"),
    version=24,
    mem_gb=4.0,
    reads=[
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
        "matte.enabled",
        "matte.engine",
        "matte.params",
        "plugins.allow",
        "hardware.accel",
        "hardware.max_memory_gb",
        "hardware.remote",
        "hardware.remote_families",
        "models.auto_fetch_core",
    ],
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
    """Write distinct compositor-directed candidates and their complete briefs."""
    ctx.events.set_lane("cpu")
    settings = ctx.profile.section("thumbnails")
    count = int(settings["count"])
    work = ctx.w(DIR)
    work.mkdir(parents=True, exist_ok=True)
    edit = ctx.edits().get("thumbnail") or {}
    changes = edit.get("items") or {}
    measurements = _automatic_key(ctx) if count else ""
    key = vhash([measurements, {k: v for k, v in edit.items() if k != "items"}])
    saved = _automatic(work, key, bool(changes)) if count else None
    if not saved:
        for stale in work.glob("candidate-*"):
            if stale.is_dir():
                shutil.rmtree(stale, ignore_errors=True)
        ctx.o("thumbnails.json").unlink(missing_ok=True)
        (work / "originals.json").unlink(missing_ok=True)
        for old in ctx.o("thumbnails.json").parent.glob("thumbnail_*.jpg"):
            old.unlink()
    asked = next(iter(pins.asks(ctx, "thumbnails")), None)

    def follow(why_not: str, **more) -> None:  # noqa: ANN003
        rows = [pins.row(asked, "not_possible" if why_not else "followed", why_not, **more)] if asked else []
        pins.record(ctx, "thumbnails", rows)

    if count <= 0:
        follow("this profile makes no thumbnails (thumbnails.count)")
        write_artifact(
            ctx.o("thumbnails.json"),
            "thumbnails",
            {"items": [], "lane": "cpu", "timings": {key: 0.0 for key in ("pick", "score", "cutout", "render")}},
        )
        return

    started = time.monotonic()
    width, height = int(settings["width"]), int(settings["height"])
    edl = read_artifact(ctx.w("edl.json"), "edl")
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    raw_analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    redacted = redaction_windows(ctx, edl["pieces"])
    role = presenter_role(ctx, ingest, raw_analysis)
    excluded = redacted + _holds(edl, role)
    analysis = candidate_analysis(ctx, edl, ingest, excluded, role, whole_take=True)
    presenter = analysis["rushes"][role]
    windows = [(p["src0"], p["src1"]) for p in edl["pieces"]]
    # No transcript at all says nothing about speech; an empty one says that nobody talks.
    spoken = bool(read_artifact(ctx.w("words.json"), "words")) if ctx.w("words.json").exists() else None
    faceless = not presenter_faces(presenter, windows, spoken)
    style_setting = str(settings.get("style", "face") or "face")
    title = _safe_title(ctx, _title(ctx))
    graphics = read_artifact(ctx.w("graphics.json"), "graphics") if ctx.w("graphics.json").exists() else {}
    fixed_text = (edit.get("text") or "").strip()
    fixed_text = fixed_text if _cleared(ctx, fixed_text) else ""
    graphics = {
        **graphics,
        "cues": [cue for cue in graphics.get("cues") or [] if _cleared(ctx, " ".join(_onscreen_text({"cues": [cue]})))],
    }
    texts = fallback_headlines(list(graphics.get("cues") or []), title)
    fallback_texts = [row for row in texts if row[0] and _cleared(ctx, " ".join(row[0]))]
    if style_setting not in ("band", "poster") and not fallback_texts and not (fixed_text and _cleared(ctx, fixed_text)):
        # The face design is built around words. Without any, a whole frame is the better picture.
        log("INFO: thumbnails: the video has no title and no words on screen: whole frames without words")
        style_setting = "poster"
    offset = float(presenter.get("offset") or 0.0)
    rush = Path(ingest[role])
    plan = read_artifact(ctx.w("picture.json"), "picture") if ctx.w("picture.json").exists() else {}
    exposure = grade(plan, role)
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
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
    if style_setting in ("band", "poster"):  # a full-bleed real frame: no place for a cut-out still
        if ctx.p("thumbnails.subject_still", []):
            log(f"WARNING: thumbnails: thumbnails.subject_still is not used by the {style_setting} style")
    elif not saved:
        report(0.0, "checking the supplied subject stills")
        face_samples = [sample for sample in presenter.get("faces") or [] if sample.get("box") and not faceless]
        still_candidates, still_records = _subject_stills(ctx, work, rush, face_samples, offset, limits)
    still_candidates = still_candidates[:count]
    if faceless and style_setting == "face" and not still_candidates and not (saved and saved["style"] == "face"):
        # That design cuts a person out. Without one, a whole frame on a drawn background would stand lost on it.
        log("INFO: thumbnails: nobody presents this video: whole pictures of the footage")
        style_setting = "poster"
    # Without a presenter, people in the footage are pictures like any other: the best of all go on the covers.
    pictures_only = style_setting != "face" and (faceless or (spoken is False and style_setting in ("band", "poster")))
    if faceless and not pictures_only:
        presenter["faces"] = []
    frames_wanted = count - len(still_candidates)

    report(0.0, "picking candidate frames")
    steps_s = dict.fromkeys(("cheap", "measure", "matte", "finish", "compose"), 0.0)
    planning = time.monotonic()
    cuts = sorted({float(scene["t"]) for scene in presenter.get("scenes") or []})
    shots = []
    for start, end in windows:
        edges = [start, *(t for t in cuts if start < t < end), end]
        shots.extend(itertools.pairwise(edges))
    pool = ideas.propose(
        title,
        headline_words,
        graphics.get("cues") or [],
        shots,
        lambda text: _cleared(ctx, text),
        int(table(settings, "score").get("max_words", 3)),
    )
    steps_s["ideas"] = time.monotonic() - planning
    cfg = ctx.profile.tree()

    def frame(at: float) -> rounds.Photo | None:
        path = work / f"chosen-{at:.6f}.png"
        if cached := cached_choice(path, measurements, at):
            return cached
        path.with_suffix(".json").unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        photo = chosen_photo(ctx, at, path, edl, ingest, role, presenter, redacted, work_height, exposure)
        if photo:
            jsave(path.with_suffix(".json"), {"key": measurements, "at": at, "photo": {**vars(photo), "path": str(path)}})
        return photo

    restage = restager(ctx)
    frame_notes: list[str] = []

    def finish(cards: list[dict], weak: list[str], timings: dict, lane: str, **more: Any) -> None:
        stamp = time.monotonic()
        budget = TierBudget(10 * count, stamp + float(table(settings, "judge").get("timeout_s", 120)))
        options = design_options(ctx, style)
        fixed = bool(fixed_text or options.get("series_text") or options.get("text"))
        if saved:
            history, rejected = saved["history"], saved["rejected"]
        else:
            for card in cards:
                card["take_t"] = None if card["source_t"] is None else round(card["source_t"] - offset, 3)
            history, rejected = rounds.review(
                cards,
                pool,
                title,
                cfg,
                work,
                (width, height),
                steps_s,
                fixed=fixed,
                options=options,
                budget=budget,
                restage=restage,
            )
            if "staged" in more and more["staged"]["used"] and not any(c.get("staged") for c in cards):
                more["staged"] = {"used": False, "reason": "The staged pictures lost the feed comparison."}
            for index, card in enumerate(cards, 1):
                card["slot"] = index
                card["notices"].extend(frame_notes)
                card["take_t"] = None if card["source_t"] is None else round(card["source_t"] - offset, 3)
            originals = [{**c, "_photo": {**vars(c["_photo"]), "path": str(c["_photo"].path)}} for c in cards]
            jsave(
                work / "originals.json",
                dict(
                    key=key,
                    measurements=measurements,
                    pool=pool,
                    style=style,
                    cards=originals,
                    weak=weak,
                    history=history,
                    rejected=rejected,
                    more=more,
                ),
            )
        marker = work / "edited"
        previous = (saved or {}).get("accepted", {})
        accepted = {}
        for index, card in enumerate(cards, 1):
            slot = str(index)
            change = changes.get(slot)
            prior = previous.get(slot)
            attempts = [change] if change else []
            # Only retry an edit of this same original. Never bring back fields the person cleared.
            if change and prior and prior != change and prior.keys() <= change.keys():
                attempts.append(prior)
            reason = ""
            for attempt in attempts:
                try:
                    card = rounds.redraw(
                        card,
                        attempt,
                        pool,
                        (width, height),
                        table(settings, "score"),
                        options,
                        work,
                        frame,
                        lambda line: _cleared(ctx, line),
                        restage,
                    )
                except ValueError as exc:
                    reason = reason or str(exc)
                else:
                    cards[index - 1] = card
                    accepted[slot] = attempt
                    break
            if reason:
                note = f"Thumbnail {index} kept its original picture ({reason.rstrip('.').lower()})."
                card["notices"].append(note)
                ctx.events.notice("warning", note, stage="thumbnails")
            card.pop("_photo")
            out = ctx.o(f"thumbnail_{index}.jpg")
            out.parent.mkdir(parents=True, exist_ok=True)
            if not out.exists() or out.read_bytes() != Path(card["file"]).read_bytes():
                shutil.copyfile(card["file"], out)
            card["file"] = str(out)
        if changes:
            jsave(marker, {"key": key, "items": accepted})
        else:
            marker.unlink(missing_ok=True)
        for card, position in zip(cards, rank([c["score"] for c in cards]), strict=True):
            card["score"]["rank"] = position
        steps_s["review"] = time.monotonic() - stamp
        timings["score"] += steps_s["review"]
        stamp = time.monotonic()
        verdict = _judged(cards, cfg, timings, pictures_only, budget, title)
        steps_s["judge"] = time.monotonic() - stamp
        _record_scores(ctx, cards, verdict)
        why = FEW_PICTURES if pictures_only else FEW_PORTRAITS
        if rejected:
            why = "the other pictures did not pass the checks (" + "; ".join(dict.fromkeys(rejected)) + ")"
        fewer = _missing(ctx, cards, count, why, weak)
        write_artifact(
            ctx.o("thumbnails.json"),
            "thumbnails",
            {
                "items": _noted(ctx, ingest, cards),
                "lane": lane,
                "timings": timings,
                "steps": steps_s,
                "judge": verdict,
                "ideas": pool,
                "rounds": history,
                **more,
                **fewer,
            },
        )

    if saved:
        style = saved["style"]
        pool = saved["pool"]
        finish(saved["cards"], saved["weak"], dict.fromkeys(("pick", "score", "cutout", "render"), 0.0), "cpu", **saved["more"])
        return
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
    # Measure against the series and title. Personal words are fitted when composing, so the same shortlist
    # is obtained whether they were supplied on the first run or changed later.
    cover_words, words_share = _cover_words(ctx, style_setting, "", title, (width, height))
    creative_off = "none" in (table(settings, "creative").get("provider"), ctx.p("llm.provider", "auto"))
    if pictures_only and creative_off and not title_works and len(fallback_texts) <= 1:
        words_share = 0.0  # no words will come: all of the picture counts

    def view(rgb: np.ndarray, faces: list[list[float]]) -> tuple[int, int, int, int]:
        detail = style_setting == "poster" and table(settings, "poster").get("crop") == "detail"
        return _cover_view(rgb, (width, height), detail, faces)

    unusable: list[dict] = []  # shots whose best picture is black, washed out or blurred
    # Pictures come from the main recording: which of its pieces show a screen decides how they are framed and judged.
    screens = (
        [(p["src0"], p["src1"]) for p in _screen_pieces(ctx, edl, ingest)] if role == "main" and style_setting != "face" else []
    )
    pick_key = vhash([measurements, frames_wanted, pictures_only])
    outside: list[float] = []
    rows = (
        []
        if frames_wanted <= 0
        else _measured(
            work / "picks.json",
            pick_key,
            analysis,
            rush,
            max(frames_wanted * 8, 24),
            words=words,
            limits=limits,
            need=frames_wanted,
            steps_s=steps_s,
            threads=threads,
            on_progress=lambda fraction, message: report(PICK_SHARE * fraction, message),
            max_candidates=int(settings.get("max_candidates", 120)),
            decode_args=decoder_args(str(ctx.p("hardware.accel", "auto")), ctx.caps),
            work_height=work_height,
            windows=windows,
            excluded=excluded,
            outside=outside,
            moments=moments,
            loud=loud,
            position=position,
            minimum=int(settings.get("min_phash_distance", 10)),
            view=view,
            pictures_only=pictures_only,
            height_share=words_share,
            headline=cover_words,
            screens=screens,
            unusable=unusable,
        )
    )
    choices = _frame_choices(rows, offset, edl["pieces"], excluded, presenter)
    if outside:
        outtake = (
            f"A stronger frame at {outside[0]:g} s in the recording is outside the edit. "
            "It was left out. Keep that moment in the edit to use it."
        )
        ctx.events.notice("notice", outtake, stage="thumbnails")
        frame_notes.append(outtake)

    def valid_frame(at: float) -> bool:
        return usable(at, edl["pieces"], excluded + pick.exclusions(presenter)) and pick.clean_frame(
            rush, at + offset, _face_at(presenter.get("faces") or [], at)
        )

    manual = edit.get("frame")
    if manual is not None and not valid_frame(float(manual)):
        skipped = "The chosen frame is not a clear, kept moment. Picking another frame."
        ctx.events.notice("warning", skipped, stage="thumbnails")
        frame_notes.append(skipped)
        manual = None
    if asked:
        idea = asked["at"]
        own = {rush.name, *(c["file"] for c in (ingest.get("clips") or []) if role == "main")}  # joined from clips
        if manual is not None:
            why_not = "you chose another moment in Review"
        elif idea is None or asked["file"] not in own:
            why_not = f"thumbnails are made from {rush.name}, and the idea is a moment of {asked['file']}"
        elif any(start <= float(idea) <= end for start, end in redacted):
            why_not = "something private is said or shown at that moment"
        elif still_candidates:
            why_not = "the profile gives its own picture (thumbnails.subject_still)"
        elif not valid_frame(float(idea)):
            why_not = "that moment is not a clear frame inside a kept shot"
        else:
            why_not, manual = "", float(idea)
        follow(why_not, **({} if why_not else {"source_t": round(float(idea) + offset, 3)}))
    if manual is not None and frames_wanted > 0:
        rows.insert(0, {"t": float(manual) + offset, "manual": True, "limits": limits})
    # A supplied still that passed is a flattering face, so auto keeps the face-led design.
    style = "face" if still_candidates else thumbnail_style(style_setting, rows, bool(presenter.get("faces")) and not faceless)

    def more(wanted: int) -> list[dict]:
        """The edit's best frames of shots that show no face: beside too few portraits, never a bad portrait."""
        seen = [float(sample["t"]) for sample in presenter.get("faces") or [] if sample.get("box")]
        shots = [(a, b) for a, b in windows if not any(a - FACE_NEAR_S <= t <= b + FACE_NEAR_S for t in seen)]
        if pictures_only or faceless or not shots:
            return []
        extra = _measured(
            work / "other-picks.json",
            vhash([pick_key, wanted]),
            {"rushes": {role: {**presenter, "faces": []}}},
            rush,
            wanted,
            threads=threads,
            max_candidates=int(settings.get("max_candidates", 120)),
            decode_args=decoder_args(str(ctx.p("hardware.accel", "auto")), ctx.caps),
            work_height=work_height,
            windows=shots,
            excluded=excluded,
            moments=moments,
            loud=loud,
            position=position,
            minimum=int(settings.get("min_phash_distance", 10)),
            view=view,
            pictures_only=True,
            height_share=words_share,
            headline=cover_words,
            screens=screens,
            unusable=unusable,
        )
        choices.extend(t for t in _frame_choices(extra, offset, edl["pieces"], excluded, presenter) if t not in choices)
        return extra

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
            fixed_text=fixed_text,
            more=more,
            why_few=FEW_PICTURES if pictures_only else FEW_PORTRAITS,
            position="auto" if position == "side" and style == "band" else position,
            words_share=_cover_words(ctx, style_setting, fixed_text, title, (width, height))[1] if fixed_text else words_share,
            unusable=unusable,
            pictures=pictures_only,
            pool=pool,
        )
        timings = {
            "pick": band_started - pick_started + (time.monotonic() - band_started - render_seconds),
            "score": 0.0,
            "cutout": 0.0,
            "render": render_seconds,
        }
        if pictures_only and manual is None:
            _readable_first(cards)
        steps_s["compose"] = render_seconds
        finish(cards, weak, timings, "cpu", frames=choices[:SPARE_FRAMES])
        return
    marks = offer.weak_rows(rows)
    faint = [row for row, no in zip(rows, marks, strict=True) if no] + (unusable if rows else [])
    rows = [row for row, no in zip(rows, marks, strict=True) if not no]
    candidates = [
        *still_candidates,
        *(
            _distinct_frames(rows, rush, work, frames_wanted, int(settings.get("min_phash_distance", 10)), exposure, work_height)
            if rows
            else []
        ),
    ]
    distinct_count = len(candidates)
    if len(candidates) < count:
        log(f"WARNING: thumbnails: only {len(candidates)} distinct usable frame(s) for {count} requested candidates")
        if distinct_count:  # a generated scene makes a new picture around the same cut-out; a real frame shows once
            candidates.extend(
                {
                    **candidates[index % distinct_count],
                    "score": dict(candidates[index % distinct_count]["score"]),
                    "repeated_frame": True,
                }
                for index in range(count - distinct_count)
            )
    pick_seconds = time.monotonic() - pick_started
    neutral_note = expression_note(candidates)
    if neutral_note:
        log(f"INFO: thumbnails: {neutral_note}")
    report(PICK_SHARE, f"picked {distinct_count} distinct candidate frames")

    # Screen panels must come from confirmed pieces, even when a mixed take also has a presenter.
    screens = _screen_pieces(ctx, edl, ingest)
    main_excluded = redacted + _holds(edl, "main")
    context_analysis = candidate_analysis(ctx, {"pieces": screens}, ingest, main_excluded, "main")
    main_track = context_analysis["rushes"]["main"]
    context_times = context_frames(context_analysis, Path(ingest["main"]), max(3, count), words=words) if screens else []
    context_times = [
        t
        for t in context_times
        if usable(t - float(main_track.get("offset") or 0), screens, main_excluded + pick.exclusions(main_track))
        and pick.clean_frame(ingest["main"], t)
    ]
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
        if (face_track or still_candidates) and candidates
        else (None, presenter.get("face_reason") or "no face")
    )
    matte_params = _thumbnail_matte_params(ctx, matte) if matte is not None else {}
    cutout_seconds = 0.0
    lanes = ["cpu"]

    if not candidates:
        procedural = _procedural_plate(ctx, title, (width, height), work, 0)
        candidates = [{"t": None, "path": procedural, "phash": _phash(Image.open(procedural)), "score": {"limits": limits}}]
        candidates.extend(
            {**candidates[0], "score": dict(candidates[0]["score"]), "repeated_frame": True} for _ in range(count - 1)
        )

    def prepare_subjects(batch: list[dict]) -> int:
        nonlocal cutout_seconds
        subjects: list[dict] = []
        boxes: list[list[float] | None] = []
        pixels = width * height
        for candidate in batch:
            with Image.open(candidate["path"]) as source:
                pixels = max(pixels, source.width * source.height)
            candidate["cutout"] = None
            candidate["cutout_reason"] = matte_reason
            candidate["face_present"] = False
            if matte is None or (candidate["t"] is None and not candidate.get("subject_still")):
                continue
            if candidate.get("subject_still"):
                face_box = list(candidate["face_box"])  # measured on the still itself (x, y, w, h px)
                candidate["face_present"] = True
            else:
                face = candidate["score"].get("box") or _face_at(face_track, float(candidate["t"]) - offset)
                if face is None:
                    candidate["cutout_reason"] = "no face near the picked frame"
                    continue
                candidate["face_present"] = True
                image = Image.open(candidate["path"])
                face_box = [face[0] * image.width, face[1] * image.height, face[2] * image.width, face[3] * image.height]
            subjects.append(candidate)
            boxes.append(face_box)
        budget = min(4.0, max_memory_gb(ctx.p("hardware.max_memory_gb", 0)))
        workers = picture_workers(threads, budget, pixels)
        if subjects and matte is not None:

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
                    # Keep the real face. Match the lighting to the background during assembly.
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
                for candidate, result in zip(subjects, results, strict=True):
                    candidate["cutout"] = result
                    info = result[1]
                    candidate["cutout_reason"] = info.get("reason")
                    if info["cache"] == "miss":
                        lane = cutout_lane(str(info.get("backend") or ""))
                        if lane and lane not in lanes:
                            lanes.append(lane)
            except (RushesError, OSError, ValueError) as error:
                for candidate in subjects:
                    candidate["cutout_reason"] = str(getattr(error, "message", error))
            cutout_seconds += time.monotonic() - cut_started
        ctx.events.set_lane(" + ".join(lanes))
        return workers

    workers = prepare_subjects(candidates)

    def spare_frames() -> Iterator[dict]:
        """Pay for another full-size picture and matte only after a failed composition."""
        shown = {candidate["t"] for candidate in candidates}
        unused = (row for row in flattering_first(rows) if row["t"] not in shown)
        for row in itertools.islice(unused, SPARE_FRAMES):
            spare = _distinct_frames([row], rush, work, 1, 0, exposure, work_height)
            prepare_subjects(spare)
            yield spare[0]

    spares = spare_frames()

    def replacement(card: dict) -> dict | None:
        if not rounds.damaged_head(card):
            return None
        if card["source_t"] is not None:
            at = round(card["source_t"] - offset, 3)
            if at in choices:
                choices.remove(at)
        return next(spares, None)

    retry_note = "Another frame was used because the first picture lost part of the head or had a rough edge."

    report(PICK_SHARE, "staging scenes")
    staged_started = time.monotonic()
    attempts: list[dict] = []
    staged_cards, staged_why = _staged_thumbnails(
        ctx,
        candidates=candidates[:count],
        title=title,
        words=headline_words,
        graphics=graphics,
        size=(width, height),
        work=work,
        count=count,
        attempts=attempts,
        pool=pool,
        fixed_text=fixed_text,
    )
    staged_record = {"used": bool(staged_cards), "reason": staged_why}
    log(f"INFO: thumbnails: {staged_why}")
    cards = list(staged_cards or [])
    for index, card in enumerate(cards):
        while spare := replacement(card):
            scene = card["staged"]
            card = _staged_card(
                ctx, spare, (width, height), work, index, scene["concept"], scene["scenes"], card["creative"], [retry_note]
            )
            cards[index] = card
    prior_headlines = [card["text"] for card in cards if card["text"]]
    prior_directions = [{"headline": headline} for headline in prior_headlines]
    provider_cache: dict[str, Any] = {}
    output_hashes = [_phash(Image.open(card["file"])) for card in cards] if len(cards) < count else []
    # Provider prompts, repeated frames and staged fallbacks depend on the preceding direction.
    fresh: list[dict] = []
    for candidate in candidates[len(cards) : count]:  # beside the scenes, each real frame makes one thumbnail
        if not any(candidate["path"] == row["path"] for row in fresh):
            fresh.append(candidate)
    slots = list(enumerate(fresh, len(cards) + 1))
    few_note = None
    if len(cards) + len(slots) < count and candidates[0]["t"] is not None:
        few_note = too_few_frames(distinct_count, count)
        log(f"WARNING: thumbnails: {few_note}")
    independent = workers > 1 and len(slots) > 1 and not staged_cards and ctx.p("thumbnails.creative.provider") == "none"
    compose_intervals: list[tuple[float, float]] = []
    score_intervals: list[tuple[float, float]] = []

    planned = list(prior_headlines)
    lines_by_slot = {}
    for index, candidate in slots:
        fresh_lines = ideas.choices(pool, candidate["t"] - offset if candidate.get("t") is not None else None, planned)
        if fresh_lines:
            lines_by_slot[index] = fresh_lines[0]["words"]
            planned.append(lines_by_slot[index])

    def direct(slot: tuple[int, dict], headlines: list[str], directions: list[dict]) -> SimpleNamespace:
        """What a slot is offered and what the model wrote for it, after the ``headlines`` and ``directions`` before it."""
        index, candidate = slot
        candidate_work = work / f"candidate-{index}"
        candidate_work.mkdir(parents=True, exist_ok=True)
        plates, panels, offered_plates, offered_panels, asset_notes = _offered_assets(
            ctx, title, (width, height), candidate_work, index, broll, context_paths, panel_choices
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
            choice = lines_by_slot.get(index, fixed_text or title)
            creative_brief = plain_creative(replace(request, title=choice))
        else:
            creative_brief = dict(creative.brief)
        if fixed_text:
            creative_brief["lines"] = [{"text": fixed_text, "emphasis": True, "color": "white"}]
        elif staged_cards:
            used = [word_key(text) for text in headlines]
            if word_key(" ".join(line["text"] for line in creative_brief["lines"])) in used:
                # another complete phrase from the transcript, never a raw three-word chunk (#115)
                fresh = transcript_headline(request, taken=lambda text: word_key(text) in used)
                creative_brief = fresh or creative_brief
        headline = " ".join(str(line.get("text") or "") for line in creative_brief.get("lines") or []).strip()
        if not _cleared(ctx, headline):
            creative = CreativeResult(None, "fallback", flags=["headline blocked by scan"])
            headline = lines_by_slot.get(index, fixed_text or title)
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

    plans: dict[int, SimpleNamespace] = {}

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
        plans[index] = told
        plates, panels, asset_notes = told.plates, told.panels, told.asset_notes
        offered_plates, creative_brief, topic = told.offered_plates, told.creative_brief, told.topic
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
        if provider_id is not None:
            plate_id = provider_id
        elif real_plate_ids:
            plate_id = real_plate_ids[(index - 1) % len(real_plate_ids)]
        else:
            plate_id = "procedural"
        panel_ids = list(panels)
        panel_id = panel_ids[(index - 1) % len(panel_ids)] if panel_ids else None
        creative_brief["plate"] = _temperature_plate(plates, plate_id, creative_brief["lines"])
        creative_brief["panel"] = panel_id
        return compose_plate(index, candidate)

    def compose_plate(index: int, candidate: dict) -> tuple[dict, int, tuple[float, float], tuple[float, float]]:
        # Reuse the direction, headline and plates when replacing a damaged cut-out.
        told = plans[index]
        candidate_work, plates, panels, asset_notes = told.candidate_work, told.plates, told.panels, told.asset_notes
        offered_plates, offered_panels, creative = told.offered_plates, told.offered_panels, told.creative
        creative_brief, headline = told.creative_brief, told.headline
        cutout_info = None
        has_matte = candidate["cutout"] is not None and not candidate["cutout_reason"]
        if has_matte:
            cutout_path, cutout_info = candidate["cutout"]
            rgba = np.asarray(Image.open(cutout_path).convert("RGBA"), np.uint8)
            frame_rgb, alpha = rgba[..., :3], rgba[..., 3].astype(np.float32) / 255.0
        else:
            original = np.asarray(Image.open(candidate["path"]).convert("RGB"), np.uint8)
            frame_rgb, alpha = original, _plain_alpha(original)
        compose_started = time.monotonic()
        inputs = AssembleInputs(
            frame_rgb=frame_rgb,
            alpha=alpha,
            landmarks=detect_landmarks(frame_rgb) if has_matte else None,
            plates=plates,
            panels=panels,
            canvas=(width, height),
            workdir=candidate_work,
        )
        fallback_used = creative.source == "fallback"
        plate_shown = str(creative_brief.get("plate"))
        try:
            assembled = assemble(creative_brief, inputs)
        except (ValueError, OSError) as error:
            fallback_used = True
            plate_shown = next(iter(plates))  # as ``plain_brief`` picks
            asset_notes.append(f"creative assembly fell back: {error}")
            headline = fixed_text or lines_by_slot.get(index, headline)
            assembled = plain_brief(headline, inputs)
        rendered = render_brief(assembled.brief, base_dir=candidate_work, strict=False)
        composed = time.monotonic()
        brief_file = work / f"brief_{index}.json"
        brief_file.write_text(json.dumps(assembled.brief, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        output = work / f"thumbnail_{index}.jpg"
        output.parent.mkdir(parents=True, exist_ok=True)
        rendered.image.save(output, quality=94, subsampling=0)
        output_hash = _phash(rendered.image)
        duplicate_distance = None  # decided in slot order, after rendering
        picked_redacted = candidate["t"] is not None and any(
            start <= float(candidate["t"]) - offset <= end for start, end in redacted
        )
        gates = _gate_results(
            rendered.metrics,
            candidate["score"],
            bool(candidate["face_present"]),
            picked_redacted,
            duplicate_distance,
            int(settings.get("min_phash_distance", 10)),
            height,
            float(settings.get("max_edge_halo", MAX_EDGE_HALO)),
            rendered.masks if has_matte else None,
        )
        if has_matte and "source crops the hair" in assembled.notes:
            gates["whole_head"] = False
        if "shot" in candidate["score"] or not has_matte:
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
        hard_failures = [
            name
            for name in ("skin_not_clipped", "subject_vertical_edge", "subject_horizontal_edge", "whole_head", "text_not_clipped")
            if not gates[name]
        ]
        reasons: list[str] = []
        if fallback_used:
            reasons.append("the creative tier used the honest plain fallback")
        reasons.extend(f"compositor hard gate failed: {name.replace('_', ' ')}" for name in hard_failures)
        if not candidate["face_present"]:
            reasons.append("no face was detected for the chosen frame")
        elif candidate["t"] is not None:
            flattering, why = frame_flattering(candidate["score"])
            if not flattering:
                reasons.append(f"unflattering frame: {why}")
        if not has_matte:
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
        card = {
            "_photo": replace(_photo(candidate["path"], candidate.get("t"), candidate["score"].get("box")), index=index),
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
                    [*([neutral_note] if neutral_note else []), *([few_note] if few_note else []), *asset_notes, *assembled.notes]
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
            card, value, compose_span, score_span = next(rendered_slots) if rendered_slots else plate_card((index, candidate))
            while spare := replacement(card):
                compose_intervals.append(compose_span)
                score_intervals.append(score_span)
                card, value, compose_span, score_span = compose_plate(index, spare)
                card["notices"].append(retry_note)
            if not independent and (headline := card["concept_key"]["headline"]):
                prior_headlines.append(headline)
                prior_directions.append(direction(headline, plans[index].creative_brief))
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
            staged_record["reason"] += f". The other layout failed ({error})."
            continue
        cards.append(card)
        report(PICK_SHARE + (1 - PICK_SHARE) * (index / max(1, len(candidates[:count]))), f"thumbnail {index}: written")

    if faceless and not still_candidates and manual is None:
        _readable_first(cards)

    def own(card: dict) -> bool:
        """A supplied still or the person's own frame."""
        at = card.get("source_t")
        chosen = manual is not None and at is not None and abs(float(at) - float(manual) - offset) < 0.001
        return chosen or (card.get("subject_source") or {}).get("kind") == "still"

    weak = [*_leave_out_weak(cards, own), *(_said_weak({"t": row["t"], "worth": row}) for row in faint)]
    _distinct_concepts(cards)
    if staged_cards:
        lanes.append("gpu (scene)")
    lane = " + ".join(lanes)
    ctx.events.set_lane(lane)
    steps_s["compose"] = _elapsed(compose_intervals)
    score_seconds = _elapsed(score_intervals)
    render_seconds = time.monotonic() - staged_started - score_seconds
    timings = {"pick": pick_seconds, "score": score_seconds, "cutout": cutout_seconds, "render": render_seconds}
    log("thumbnails: " + ", ".join(f"{k} {v:.2f}s" for k, v in {**timings, **steps_s}.items()))
    finish(cards, weak, timings, lane, frames=choices, subject_stills=still_records, staged=staged_record)
    _check_scene(ctx)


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
