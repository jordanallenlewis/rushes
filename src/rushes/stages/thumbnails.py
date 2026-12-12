"""thumbnails: real frames, real cut-outs, HTML templates, a feed-size scorecard (DESIGN 10.17, ADR 0010).

1. **Pick** (`rushes.thumbs.pick`): flattering, distinct expressions across the whole presenter rush, scored for
   eye contact, open eyes, a resting mouth, sharpness, exposure, motion clarity and transcript pauses. Redacted
   moments are never candidates.
2. **Cut out** (`rushes.thumbs.cutout`): the subject of each picked frame through the ``matte`` port on one still,
   when the frame has a face and a matte engine can run; otherwise the candidate is a text layout (the reason is
   recorded).
3. **Compose** (`rushes.thumbs.layout`) three different concepts that match the take's sources (`take_sources`).
   With a screen rush: real screen context (a dimmed card/grid, a 2--3x chrome-free detail with a marker, and a
   transcript-backed reaction/stat). A camera-only take has no screen to show, so it gets face-plus-text concepts only:
   a big face beside the headline, a number (or keyword) beside the face, and a close face under the copy. Text is
   depth-layered with the real cut-out, whose full face stays inside the canvas with margin. Every candidate has copy
   (model tier, else the transcript); a slot without any copy fails the stage with the reason.
4. **Gate** (`rushes.thumbs.score`) face size, chrome, unique copy, OCR at 320/168 px, local contrast and pHash
   distance; a failing concept retries the next frame/crop/copy and records every attempt in ``thumbnails.json``.
   Faces are never generated or restored.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import numpy as np
from PIL import Image

from .. import redact
from ..artifacts import read_artifact, write_artifact
from ..contract import RushesError
from ..engines.ports import BoundEngine
from ..engines.thumbnail_render import ThumbReq, font_file
from ..hardware import decoder_args
from ..models import degraded
from ..pipeline import TAKE_EDITS, Ctx, stage
from ..templates import BUILTIN_DIR, FONTS_DIR, load_spec, resolve
from ..templates.lint import lint_template
from ..thumbs.beats import HOOK_WORDS, contradicts, edit_beats, never_words, polarity, raw_transcript, stands_alone, tokens
from ..thumbs.context import (
    broll_at,
    broll_backdrop,
    broll_frames,
    broll_words,
    camera_backdrop,
    salient_crop,
    screen_backdrop,
    tesseract_available,
)
from ..thumbs.cutout import cutout, cutouts
from ..thumbs.layout import build, decode_words, occlusion, public_words
from ..thumbs.pick import LIMITS, frame_flattering, pick_frame_scores, pick_frames
from ..thumbs.score import (
    FEED_W,
    background_stats,
    edge_halo,
    face_detail,
    hash_distance,
    layout_distance,
    layout_signature,
    perceptual_hash,
    plain,
    scorecard,
)
from ..timeline import video_offset_s
from ..util import log, run
from .package import rules_thumb_text, thumb_line_source

DIR = "thumbs"
PICK_SHARE = 0.4  # of the stage's progress: picking the frames; the rest is the slots' attempts
FACE_NEAR_S = 0.6  # a pick uses the face track sample at most this far away
NUMBER = re.compile(r"^(?:[$€£]?\d[\d,.]*(?:%|x)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)$", re.I)


SCREEN_CONCEPTS = ("screen-grid", "screen-callout", "reaction-stat")
CAMERA_CONCEPTS = ("face-headline", "face-number", "face-keyword", "face-close")
STAT_CONCEPTS = ("reaction-stat", "face-number")  # the headline starts with a quantity spoken in the transcript
# A camera-only take turns each template's screen concept into a face-plus-text one; its layout changes on top of the
# template's own (``None`` removes a key). face-number becomes face-keyword when the transcript has no quantity.
BROLL_PREFERENCE = ("face-number", "face-keyword", "face-close", "face-headline")  # which slots take a B-roll frame first
EXEMPT_BEATS = ("beat:stat-card", "beat:callout", "beat:title-card", "beat:end-card")  # the edit's own written lines
CAMERA_FOR = {"screen-grid": "face-headline", "reaction-stat": "face-number", "screen-callout": "face-close"}
CAMERA_LAYOUT: dict[str, dict] = {
    "face-headline": {},
    "face-number": {},
    "face-keyword": {},
    "face-close": {
        "face": {"cx": 0.64, "cy": 0.58, "h": 0.64},
        "text": {"x": 0.04, "y": 0.06, "w": 0.42, "h": 0.44, "max_size": 0.17, "lines": 2, "align": "left", "valign": "top"},
        "panel": {"side": "left", "from": 0.3, "to": 0.56},
        "marker": None,
        "callout": None,
    },
}

MATTE_FP = "thumbs_matte.fp"  # the cut-out's matte engine fingerprint, as a key input (see `_matte_fp_file`)


def _cutout_matte(ctx: Ctx) -> BoundEngine:
    """Best configured matte engine for a portrait still, including a configured remote BiRefNet worker."""
    return ctx.engines.select("matte", remote=None)


def _worker_models(matte: BoundEngine) -> set[str]:
    """Registry model ids the selected worker advertises for this matte engine (empty for local/older workers)."""
    client = getattr(matte.engine, "client", None)
    if client is None:
        return set()
    try:
        info = (client.health_or_known().get("engines") or {}).get(matte.manifest.id) or {}
    except (AttributeError, RushesError):
        return set()
    return {str(x) for x in info.get("models") or []}


def _quality_matte_model(matte: BoundEngine, backend: str) -> str | None:
    """Best BiRefNet still model: HR when the worker advertises it, portrait everywhere else."""
    if matte.manifest.id != "matte/birefnet":
        return None
    if backend.startswith("remote:") and "birefnet-hr-matting" in _worker_models(matte):
        return "hr-matting"
    return "portrait"


def _thumbnail_matte_params(ctx: Ctx, matte: BoundEngine) -> dict[str, dict]:
    """Resolved engine params per backend, upgraded from video-auto to the quality still model."""
    out = {}
    for backend in matte.backends:
        params = matte.params(ctx, backend)
        model = _quality_matte_model(matte, backend)
        out[backend] = {**params, **({"model": model} if model else {})}
    if matte.local is not None:
        for backend in matte.local.backends:
            params = matte.local.params(ctx, backend)
            model = _quality_matte_model(matte.local, backend)
            out[backend] = {**params, **({"model": model} if model else {})}
    return out


def _cutout_missing(ctx: Ctx, matte: BoundEngine, model: str | None = None) -> str | None:
    """The model id the cut-out's local BiRefNet run needs and does not have (a download fixes it), else None."""
    if matte.manifest.id != "matte/birefnet":
        return None
    from ..engines.matte_birefnet import missing_model  # noqa: PLC0415

    local = next((b for b in matte.backends if not b.startswith("remote:")), "cpu")
    chosen = model or str(matte.params(ctx, local, record=False).get("model") or "auto")
    return missing_model(chosen, local)


def _cutout_engine(ctx: Ctx) -> tuple[BoundEngine | None, str | None]:
    """``(matte engine, None)`` for the cut-out, or ``(None, reason)``. A configured worker that offers the engine
    goes first (`_cutout_matte`). When the work stays here and BiRefNet's model is missing, `models.degraded` fetches
    it (``models.auto_fetch_core``) or warns once with the fix and a ``notice`` event, and the cut-out is skipped."""
    try:
        matte = _cutout_matte(ctx)
    except RushesError as e:
        return None, f"no matte engine: {e.message}"
    if matte.backend.startswith("remote:"):
        return matte, None
    mid = _cutout_missing(ctx, matte, _quality_matte_model(matte, matte.backend))
    if mid and not degraded(ctx, [mid], "thumbnails: no subject cut-out (text layouts only)"):
        return None, f"model {mid} is not downloaded"
    return matte, None


def _cutout_unused(ctx: Ctx) -> str | None:
    """Why no cut-out can run for this take (no face in the selected presenter rush's analysis track), else None. Read
    leniently: an analysis that cannot be read counts as possibly having a face."""
    f = ctx.w("analysis.json")
    try:
        rushes = json.loads(f.read_text()).get("rushes") or {}
    except (OSError, ValueError, AttributeError):
        return None if f.exists() else "no analysis"
    source = str(ctx.p("thumbnails.presenter_source", "auto") or "auto")
    roles = ("cam", "main") if source in ("auto", "cam") else ("main",)
    return (
        None
        if any(s.get("box") for role in roles for s in (rushes.get(role) or {}).get("faces") or [] if isinstance(s, dict))
        else "no face in the take"
    )


def _matte_fp_file(ctx: Ctx) -> Path:
    """``work/thumbs_matte.fp`` (one text line, not an artifact): the fingerprint of the matte engine the cut-out
    would use (id, version, weights, backend class) and the params its resolver changed (the concrete model behind
    ``"auto"``). The stage key holds one engine family's fingerprint (``thumbnails``); the cut-out is a second engine,
    so its fingerprint enters the key as this small input file, rewritten only when it changes. When no cut-out can
    run (no face in the take) no matte engine is selected at all."""
    why = _cutout_unused(ctx)
    if why:
        body = f"matte unused: {why}\n"
    else:
        try:
            bound = _cutout_matte(ctx)
            params = (
                _thumbnail_matte_params(ctx, bound) if hasattr(bound, "backends") else {"resolved": bound.resolved_changes(ctx)}
            )
            body = f"matte {bound.fingerprint()} {json.dumps(params, sort_keys=True)}\n"
        except RushesError as e:
            body = f"matte unavailable:{e.kind}\n"
    f = ctx.w(MATTE_FP)
    if not f.is_file() or f.read_text() != body:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
    return f


def _inputs(ctx: Ctx) -> list[Path]:
    names = ("edl", "ingest", "analysis", "thumb_text", "redact", "words")
    tpl = sorted(p for p in (BUILTIN_DIR / "thumbnail").rglob("*") if p.is_file())
    tpl += sorted(p for p in (BUILTIN_DIR / "_runtime").iterdir() if p.is_file())
    tpl += sorted(p for p in FONTS_DIR.iterdir() if p.is_file())
    fd = ctx.p("brand_values.font_dir")
    tpl += sorted(p for p in Path(fd).iterdir() if p.is_file()) if fd and Path(fd).is_dir() else []
    extra = [_matte_fp_file(ctx)] if int(ctx.p("thumbnails.count", 0) or 0) > 0 else []
    optional = [ctx.w(n) for n in ("copy.json", "graphics.json", "broll.json", "captions.json") if ctx.w(n).is_file()]
    return (
        [ctx.w(f"{n}.json") for n in names]
        + optional
        + [ctx.o("meta.json"), ctx.take / TAKE_EDITS.removeprefix("<take>/")]
        + tpl
        + extra
    )


# ------------------------------------------------------------------------------------------------- which times
def _out_windows_to_src(pieces: list[dict], t0: float, t1: float) -> list[tuple[float, float]]:
    """Output seconds [t0, t1) -> source (take) second windows, through the EDL pieces."""
    out, at = [], 0.0
    for p in pieces:
        o0 = float(p.get("out0", at))
        o1 = float(p.get("out1", o0 + p["src1"] - p["src0"]))
        at = o1
        a, b = max(t0, o0), min(t1, o1)
        if b > a:
            out.append((p["src0"] + a - o0, p["src0"] + b - o0))
    return out


def redaction_windows(ctx: Ctx, pieces: list[dict]) -> list[tuple[float, float]]:
    """Take-time windows that show something redacted: the boxes of ``work/redact.json`` (``rushes.redact/1``, output
    seconds, `rushes.redact.load`; none when the file is missing) mapped back through the EDL pieces.

    Deliberately over-excludes: a box carries the rush it was found on, but the window is applied to every rush's
    frames at that time (a secret on the screen recording also keeps the camera frame of that moment out)."""
    out: list[tuple[float, float]] = []
    for b in redact.load(ctx):
        out += _out_windows_to_src(pieces, float(b["t0"]), float(b["t1"]))
    return out


def usable(t: float, pieces: list[dict], redacted: list[tuple[float, float]], margin: float = 0.2) -> bool:
    kept = any(p["src0"] + margin <= t <= p["src1"] - margin for p in pieces)
    return kept and not any(a - margin <= t <= b + margin for a, b in redacted)


def candidate_analysis(
    ctx: Ctx,
    edl: dict,
    ing: dict,
    redacted: list[tuple[float, float]],
    role: str = "main",
    *,
    whole_take: bool = False,
) -> dict:
    """One rush's analysis; presenter portraits use the whole take, screen context stays in kept footage."""
    ana = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    main = dict(((ana.get("rushes") or {}).get(role)) or {})
    off = video_offset_s(ing, role) if ing.get(role) else float(main.get("offset", 0.0) or 0.0)
    pieces = edl["pieces"]
    if not main:
        grid = [{"t": round(t, 3), "value": 0.0} for p in pieces for t in np.arange(p["src0"] + 0.5, p["src1"], 1.0)]
        main = {"rush": Path(ing[role]).name, "offset": off, "faces": [], "activity": grid, "face_reason": "no analysis"}
    if whole_take:
        main["faces"] = [s for s in main.get("faces") or [] if not any(a - 0.2 <= float(s["t"]) <= b + 0.2 for a, b in redacted)]
        main["activity"] = [
            a for a in main.get("activity") or [] if not any(x - 0.2 <= float(a["t"]) <= y + 0.2 for x, y in redacted)
        ]
    else:
        main["faces"] = [s for s in main.get("faces") or [] if usable(float(s["t"]), pieces, redacted)]
        main["activity"] = [a for a in main.get("activity") or [] if usable(float(a["t"]), pieces, redacted)]
    return {"fps": ana.get("fps", 1.0), "rushes": {role: main}}


def presenter_role(ctx: Ctx, ing: dict, ana: dict) -> str:
    """The rush that supplies the cut-out. Auto prefers the dedicated camera whenever it has a face track."""
    source = str(ctx.p("thumbnails.presenter_source", "auto") or "auto")
    cam = (ana.get("rushes") or {}).get("cam") or {}
    cam_ok = bool(ing.get("cam")) and any(s.get("box") for s in cam.get("faces") or [])
    return "cam" if cam_ok and source in ("auto", "cam") else "main"


def take_sources(ing: dict, ana: dict) -> dict:
    """What the take was filmed with, which decides the concepts: ``{"screen": bool, "reason": str}``. A separate
    camera rush means ``main`` is a screen recording; a lone ``main`` with a face track is a camera (no screen to show);
    a lone ``main`` without one is treated as a screen recording."""
    if ing.get("cam"):
        return {"screen": True, "reason": "a screen rush (main) beside the camera rush"}
    main = (ana.get("rushes") or {}).get("main") or {}
    if any(isinstance(s, dict) and s.get("box") for s in main.get("faces") or []):
        return {"screen": False, "reason": "one camera rush with a face track and no screen rush: face-plus-text concepts"}
    return {"screen": True, "reason": "one rush without a face track: treated as a screen recording"}


def slot_concept(spec: dict, i: int, screen: bool, has_stat: bool) -> tuple[str, dict]:
    """The concept of slot ``i`` and the template spec it renders with (camera-only takes get the face layouts)."""
    base = str(spec.get("concept") or SCREEN_CONCEPTS[i % 3])
    if screen:
        return base, spec
    concept = CAMERA_FOR.get(base) or ("face-headline", "face-number", "face-close")[i % 3]
    if concept == "face-number" and not has_stat:
        concept = "face-keyword"
    layout = dict(spec.get("layout") or {})
    for k, v in CAMERA_LAYOUT[concept].items():
        if v is None:
            layout.pop(k, None)
        else:
            layout[k] = v
    return concept, {**spec, "concept": concept, "layout": layout}


def concept_layout_ok(concept: str, fb: list[float] | None, tb: list[float]) -> bool:
    """The rendered composition reads as its concept (face/text signature: centre x, centre y, w, h as shares)."""
    if not fb:
        return False
    return bool(
        (concept in ("screen-grid", "face-headline") and fb[0] < 0.50 and tb[0] > 0.60)
        or (concept == "screen-callout" and fb[0] > 0.62 and tb[0] < 0.62)
        or (concept in ("reaction-stat", "face-number", "face-keyword") and fb[0] > 0.58 and tb[0] < 0.52)
        or (concept == "face-close" and fb[0] > 0.52 and tb[0] < 0.50 and tb[1] < 0.45)
    )


def context_frames(analysis: dict, rush: Path, n: int, words: list[dict] | None = None) -> list[float]:
    """Salient screen times: highest analyzed activity first, spaced out; quality picker as the static-screen fallback."""
    main = (analysis.get("rushes") or {}).get("main") or {}
    off = float(main.get("offset") or 0.0)
    ranked = sorted(main.get("activity") or [], key=lambda a: (-float(a.get("value") or 0.0), float(a["t"])))
    picks: list[float] = []
    for a in ranked:
        t = round(float(a["t"]) + off, 3)
        if all(abs(t - old) >= 2.0 for old in picks):
            picks.append(t)
        if len(picks) >= n:
            break
    return picks or pick_frames(analysis, rush, n, words=words)


def subject_on_frame(subject: Image.Image, face: list[float], size: tuple[int, int]) -> tuple[Image.Image, list[float]]:
    """Put a camera cut-out and its face box on a screen-sized transparent canvas, preserving the camera aspect."""
    sw, sh = subject.size
    W, H = size
    scale = max(W / sw, H / sh)
    nw, nh = max(1, round(sw * scale)), max(1, round(sh * scale))
    ox, oy = (W - nw) // 2, (H - nh) // 2
    resized = subject.convert("RGBA").resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    canvas.alpha_composite(resized, (ox, oy))
    box = [face[0] * scale + ox, face[1] * scale + oy, face[2] * scale, face[3] * scale]
    return canvas, box


def _face_at(track: list[dict], take_t: float) -> list[float] | None:
    near = [s for s in track if s.get("box") and abs(float(s["t"]) - take_t) <= FACE_NEAR_S]
    return min(near, key=lambda s: abs(float(s["t"]) - take_t))["box"] if near else None


def _title(ctx: Ctx) -> str:
    meta = read_artifact(ctx.o("meta.json"), "meta") if ctx.o("meta.json").exists() else {}
    return str((meta.get("snippet") or {}).get("title") or "")


def _text_options(
    ctx: Ctx, T: dict, title: str, beats: list[dict] | None = None, never: set[str] | None = None
) -> tuple[list[dict], str | None]:
    """Distinct 2--4 word proposals, best first: configured copy (one use), the edit's beats (`rushes.thumbs.beats`:
    stat cards, callouts, title and end card, accented phrases), the model tier's lines, then transcript phrases, and
    of those only ones with a number or a hook word (``thumbnails.hook_words``). Raw transcript fragments are kept only
    as the very last resort (the ``text_not_raw_transcript`` gate then fails, with the reason)."""
    configured = None
    ed = (ctx.edits().get("thumbnail") or {}) if (ctx.take / "edits.json").exists() else {}
    if ed.get("text"):
        configured = str(ed["text"])
    elif str(T["text"]) not in ("", "auto"):
        configured = str(T["text"])
    proposed = read_artifact(ctx.w("thumb_text.json"), "thumb_text") if ctx.w("thumb_text.json").exists() else []
    copy = read_artifact(ctx.w("copy.json"), "copy") if ctx.w("copy.json").exists() else {}
    llm_configured = bool((copy.get("thumb_source") or {}).get("llm_configured"))
    sources = {str(row.get("text") or "").lower(): str(row.get("source") or "rules") for row in copy.get("thumb_scores") or []}
    raw = [
        {"text": text, "source": sources.get(str(text).lower(), str((copy.get("thumb_source") or {}).get("tier") or "rules"))}
        for text in proposed
    ]
    title_words = {w.lower() for w in re.findall(r"[\w'-]+", title)} - {"a", "the", "i", "my", "to", "of"}
    out: list[dict] = []

    def add(text: str, source: str) -> None:
        clean = " ".join(str(text).split()[: int(T["max_words"])])
        if not 2 <= len(clean.split()) <= int(T["max_words"]):
            return
        words = re.findall(r"[\w$€£%.'-]+", clean)
        if {w.lower() for w in words if not re.search(r"\d", w)} & title_words and clean != configured:
            return  # a word of the title repeated (a number may repeat: "+2°F since the 1800s" under "2 Degrees")
        if clean.lower() not in {x["text"].lower() for x in out}:
            out.append({"text": clean, "source": source})

    never = set(never or ())
    hooks = list(T.get("hook_words") or HOOK_WORDS)
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    if configured:
        add(configured, "configured")
    for row in beats or []:
        add(row["text"], row["source"])
    model = [r for r in raw if r["source"] not in ("configured",) and r["source"] in ("local", "hosted")]
    for row in model:
        add(row["text"], row["source"])
    spoken_rows = [r for r in raw if r["source"] not in ("configured", "local", "hosted")]
    # No model copy and no beat survived: short phrases from the transcript, then the deterministic angle lines.
    if not any(x["source"] in ("local", "hosted") for x in out):
        if llm_configured and not beats:
            log("WARNING: thumbnails: the configured model tier left no usable thumbnail copy; using transcript phrases")
        spoken = " ".join(str(w.get("w") or "").strip() for w in words)
        sentences = [x for x in re.split(r"(?<=[.!?])\s+", spoken) if x.strip()]
        spoken_rows += [
            {"text": t, "source": thumb_line_source(t)} for t in rules_thumb_text(sentences, int(T["max_words"]), title)
        ]
    fragments = []
    for row in spoken_rows:  # a transcript line only with a number or a hook word; a bare fragment is the last resort
        if raw_transcript(row["text"], words, hooks):
            fragments.append(row)
        elif len(out) < 8:
            add(row["text"], row["source"])
    for row in fragments[:6]:  # last in line: only a slot that has nothing else uses one (and fails the copy gate)
        add(row["text"], row["source"])
    out = [x for x in out if x["source"] == "configured" or not set(tokens(x["text"])) & never] or out
    # a complete idea first: a bare number/era or a comparison with no reference only when nothing else is left
    out.sort(key=lambda x: x["source"] != "configured" and not stands_alone(x["text"])[0])
    return out, (" ".join(configured.split()[: int(T["max_words"])]) if configured else None)


def quantity_text(words: list[dict], title: str, max_words: int = 4) -> tuple[str | None, dict | None]:
    """A 2--4 word phrase beginning with a quantity actually spoken in the transcript."""
    title_words = {w.lower() for w in re.findall(r"[\w$€£%.,'-]+", title)}
    for i, row in enumerate(words):
        token = str(row.get("w") or "").strip("!?;:")
        bare = token.rstrip(".")
        if not NUMBER.match(bare) or bare.lower() in title_words:
            continue
        phrase = [bare]
        for nxt in words[i + 1 : i + max_words]:
            word = str(nxt.get("w") or "").strip()
            clean = word.strip(".,!?;:")
            if clean:
                phrase.append(clean)
            if word.endswith((".", "?", "!")) or len(phrase) >= max_words:
                break
        if len(phrase) >= 2:
            text = " ".join(phrase[:max_words])
            return text, {"word": str(row.get("w") or ""), "t0": row.get("t0"), "t1": row.get("t1")}
    return None, None


def brand_background(size: tuple[int, int], accent: str | None, variant: int = 0) -> Image.Image:
    """Clean dark surface with a restrained brand-colour glow; no source desktop is visible."""
    W, H = size
    h = (accent or "#5965f2").lstrip("#")
    color = np.array([int(h[i : i + 2], 16) for i in (0, 2, 4)], np.float32)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    cx = (0.82 if variant % 2 == 0 else 0.18) * W
    cy = (0.22 if variant % 3 == 0 else 0.78) * H
    glow = np.exp(-(((xx - cx) / max(1, 0.55 * W)) ** 2 + ((yy - cy) / max(1, 0.75 * H)) ** 2))
    base = np.array([9, 12, 20], np.float32)
    arr = base + glow[..., None] * (0.20 * color + 5) + (yy / max(1, H - 1))[..., None] * 5
    return Image.fromarray(np.clip(np.rint(arr), 0, 255).astype(np.uint8), "RGB")


def readable_accent(accent: str | None) -> str:
    """Lift a brand accent enough to remain legible on the dark surface while preserving its hue."""
    h = str(accent or "#5965f2").lstrip("#")
    if len(h) != 6:
        h = "5965f2"
    color = np.array([int(h[i : i + 2], 16) for i in (0, 2, 4)], np.float32)
    lifted = np.rint(color * 0.38 + 255 * 0.62).astype(int)
    return "#" + "".join(f"{v:02x}" for v in lifted)


def assign_frames(specs: list[dict], picks: list[float], track: list[dict], off: float) -> list[float | None]:
    """The frame (rush time) of each candidate. Text-behind templates (``layout.depth = behind``) take the pick with
    the most headroom (the highest face-box top in the frame, so the crown has room for the tucked words); the others
    take the remaining picks in rank order. Picks are reused only when there are fewer picks than candidates."""
    if not picks:
        return [None] * len(specs)

    def headroom(t: float) -> float:
        box = _face_at(track, t - off)
        return float(box[1]) if box else -1.0

    out: list[float | None] = [None] * len(specs)
    free = list(picks)
    for i, sp in enumerate(specs):
        if (sp.get("layout") or {}).get("depth") == "behind":
            pool = free or list(picks)
            best = max(pool, key=headroom)
            out[i] = best
            if best in free:
                free.remove(best)
    for i in range(len(specs)):
        if out[i] is None:
            out[i] = free.pop(0) if free else picks[i % len(picks)]
    return out


def _dim_room(img: Image.Image, T: dict) -> bool:
    """The presenter's room behind the subject is dim or flat (``thumbnails.dim_room_luma`` / ``dim_room_detail``)."""
    st = background_stats(np.asarray(img.convert("RGB")))
    return st["luma"] < float(T.get("dim_room_luma", 50.0)) or st["detail"] < float(T.get("dim_room_detail", 1.0))


def _beats_room(row: dict, room: Image.Image) -> bool:
    """A B-roll frame is a better background than the room: brighter or as bright, and more detailed."""
    st = background_stats(np.asarray(room.convert("RGB")))
    return float(row.get("luma") or 0.0) >= 0.8 * st["luma"] and float(row.get("detail") or 0.0) > st["detail"]


BROLL_STRONG = 0.6  # a non-matching line keeps the B-roll only with a frame at least this good, relative to the best


def _broll_for_line(
    record: dict,
    broll: dict,
    ingest: dict,
    rows: list[dict],
    k: int,
    *,
    strong_only: bool = False,
    exclude: set[str] | frozenset[str] = frozenset(),
) -> dict | None:
    """The B-roll frame behind a line, by meaning first: among the strong frames (at least ``BROLL_STRONG`` of the
    edit's best) that do not contradict the line, one that agrees with it ("+2°F since the 1800s" on a warming map)
    wins, then the one the edit shows at the line's beat, then the stronger; ``k`` rotates through that order (a
    retry). Without a strong fit, the best fitting frame, or None with ``strong_only`` (a later slot could take the
    B-roll instead) or when every frame contradicts the line. ``exclude``: inserts already behind another thumbnail."""
    text = str(record.get("text") or "")
    top = max((float(r["score"]) for r in rows), default=0.0)  # strong is relative to the edit's best frame
    rows = [r for r in rows if r["insert"] not in exclude]
    fits = [r for r in rows if not contradicts(text, broll_words(broll, r["insert"]))]
    if not fits:
        return None
    at = broll_at(broll, ingest, record.get("t")) if str(record.get("source") or "").startswith("beat:") else None
    strong = [r for r in fits if float(r["score"]) >= BROLL_STRONG * top]
    if not strong:
        return None if strong_only else fits[k % len(fits)]
    line = polarity(text)
    strong.sort(
        key=lambda r: (
            not (line != 0 and polarity(broll_words(broll, r["insert"])) == line),
            not (at is not None and at["insert"] == r["insert"]),
            -float(r["score"]),
        )
    )
    return strong[k % len(strong)]


def _grab(src: str, t: float, dst: Path) -> Path:
    run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", src, "-frames:v", "1", str(dst)])
    return dst


# ------------------------------------------------------------------------------------------------- the stage
@stage(
    "thumbnails",
    reads=[
        "thumbnails",
        "brand_values",
        "matte.enabled",  # the cut-out's engine: not matte.refine, which the cut-out never uses
        "matte.engine",
        "matte.params",
        "plugins.allow",
        "hardware.accel",
        "hardware.remote",
        "hardware.remote_families",
        "models.auto_fetch_core",
    ],
    inputs=_inputs,
    outputs=["out/thumbnails.json"],
    tool="ffmpeg",
    engine="thumbnails",
    needs=[
        *(f"work/{n}.json" for n in ("edl", "ingest", "analysis", "thumb_text", "redact", "words")),
        "work/copy.json",  # package's scores and tier for each line (same producer as thumb_text)
        "work/graphics.json",  # the edit's stat cards, callouts, title and end card: the first source of copy
        "work/broll.json",  # the edit's B-roll: a frame of it goes behind the subject
        "work/captions.json",  # the captions' accented numbers and words
        "out/meta.json",
    ],
    writes=["work/thumbs/**", f"work/{MATTE_FP}", "out/thumbnail_*.jpg"],
)
def thumbnails(ctx: Ctx) -> None:
    """Three distinct professional concepts, regenerated through the next frame/crop/copy option until their gates pass."""
    T = ctx.profile.section("thumbnails")
    n, attempts = int(T["count"]), int(T.get("attempts", 6))
    work = ctx.w(DIR)
    shutil.rmtree(work, ignore_errors=True)
    # the index goes with its images: an interrupted or failed re-run never leaves a thumbnails.json pointing at
    # images it already deleted
    ctx.o("thumbnails.json").unlink(missing_ok=True)
    for old in ctx.o("thumbnails.json").parent.glob("thumbnail_*.jpg"):
        old.unlink()
    if n <= 0:
        write_artifact(
            ctx.o("thumbnails.json"),
            "thumbnails",
            {"items": [], "lane": "cpu", "timings": {k: 0.0 for k in ("pick", "score", "cutout", "render")}},
        )
        return
    work.mkdir(parents=True)
    W, H = int(T["width"]), int(T["height"])
    edl, ing = read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("ingest.json"), "ingest")
    redacted = redaction_windows(ctx, edl["pieces"])
    raw_ana = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    role = presenter_role(ctx, ing, raw_ana)
    sources = take_sources(ing, raw_ana)
    log(f"thumbnails: {sources['reason']}")
    ana = candidate_analysis(ctx, edl, ing, redacted, role, whole_take=role == "cam")
    presenter = ana["rushes"][role]
    off = float(presenter.get("offset") or 0.0)
    rush = Path(ing[role])
    context_ana = candidate_analysis(ctx, edl, ing, redacted, "main")
    context_rush = Path(ing["main"])
    transcript = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    pool_n = max(n, n * attempts)
    limits = {k: float(T.get(k, v)) for k, v in LIMITS.items()}
    threads = ctx.compute_threads()  # its share of the run: render and qa may be running beside it
    t_start = time.monotonic()
    pick_phase_s: float | None = None

    def report(fraction: float, what: str) -> None:
        """Stage progress (picking is the first ``PICK_SHARE``, then each slot's attempts), with an estimate."""
        fraction = min(1.0, max(0.0, fraction))
        spent = time.monotonic() - t_start
        eta = spent * (1 - fraction) / fraction if fraction > 0.02 else None
        ctx.events.progress(fraction=fraction, eta_s=None if eta is None else round(eta, 1), message=what)

    report(0.0, "picking frames")

    def pick_progress(fraction: float, what: str) -> None:
        nonlocal pick_phase_s
        if what.startswith("preselected ") and pick_phase_s is None:
            pick_phase_s = time.monotonic() - t_start
        report(PICK_SHARE * fraction, what)

    pick_rows = pick_frame_scores(
        ana,
        rush,
        pool_n,
        words=transcript,
        limits=limits,
        need=n,
        threads=threads,
        on_progress=pick_progress,
        max_candidates=int(T.get("max_candidates", 48)),
        decode_args=decoder_args(str(ctx.p("hardware.accel", "auto")), ctx.caps),
    )
    picked_at = time.monotonic()
    pick_phase_s = pick_phase_s if pick_phase_s is not None else picked_at - t_start
    score_s = max(0.0, picked_at - t_start - pick_phase_s)
    report(PICK_SHARE, f"score {score_s:.2f}s; frames picked")
    relaxed = max((int(r.get("relax_step") or 0) for r in pick_rows), default=0)
    if relaxed:
        used = (pick_rows[0].get("limits") or {}) if pick_rows else {}
        msg = f"thumbnails: the take has too few frames at the face limits; relaxed {relaxed} step(s) to {used}"
        log(f"WARNING: {msg}")
        ctx.events.notice(
            "notice",
            msg,
            fix="record a take with more relaxed, eyes-open pauses, or set edits.json thumbnail.frame by hand",
        )
    picks = [float(row["t"]) for row in pick_rows]
    pick_scores = {round(float(row["t"]), 3): row for row in pick_rows}
    backgrounds = context_frames(context_ana, context_rush, pool_n, words=transcript)
    ed = (ctx.edits().get("thumbnail") or {}) if (ctx.take / "edits.json").exists() else {}
    if ed.get("frame") is not None and not any(a <= float(ed["frame"]) <= b for a, b in redacted):
        manual = float(ed["frame"]) + off
        picks = [manual, *[p for p in picks if abs(p - manual) > 0.5]][:pool_n]
        pick_scores.setdefault(round(manual, 3), {"t": round(manual, 3), "manual": True})
    no_frame_reason = None
    if not picks:
        no_frame_reason = "every presenter frame is inside a redaction window" if redacted else "no usable presenter frame"
        log(f"WARNING: thumbnails: {no_frame_reason}; face gates will fail")
    title = _title(ctx)
    graphics = read_artifact(ctx.w("graphics.json"), "graphics") if ctx.w("graphics.json").exists() else {}
    captions_rec = read_artifact(ctx.w("captions.json"), "captions") if ctx.w("captions.json").exists() else {}
    never = never_words(graphics, list(T.get("banned_words") or []))
    hooks = list(T.get("hook_words") or HOOK_WORDS)
    beats = edit_beats(graphics, captions_rec, max_words=int(T["max_words"]), title=title, banned=sorted(never))
    texts, configured = _text_options(ctx, T, title, beats, never)
    copy_record = read_artifact(ctx.w("copy.json"), "copy") if ctx.w("copy.json").exists() else {}
    stat_beat = next((b for b in beats if b["number"] and b["source"] in EXEMPT_BEATS), None)
    if stat_beat is not None:  # the edit's own stat card is the number slot's line
        stat_text, stat_source = stat_beat["text"], {"beat": stat_beat["cue"], "t": stat_beat["t"], "source": stat_beat["source"]}
    else:
        stat_text, stat_source = quantity_text(transcript, title, int(T["max_words"]))
    broll_rec = read_artifact(ctx.w("broll.json"), "broll") if ctx.w("broll.json").exists() else {}
    broll_rows = broll_frames(broll_rec, ing) if int(T.get("broll_backgrounds", 1) or 0) > 0 else []
    if (broll_rec.get("spans") or []) and not broll_rows:
        log("WARNING: thumbnails: the edit has B-roll but no insert file could be read; no B-roll background")
    B = ctx.profile.section("brand_values")
    family, fdir = str(B.get("font") or ""), str(B.get("font_dir") or "")
    font = font_file(family, fdir)
    brand_accent = B.get("accent_color") or "#5965f2"
    accent = readable_accent(brand_accent)
    main_size = (max(1, int(ing.get("width") or W)), max(1, int(ing.get("height") or H)))
    names = list(T["templates"])
    if not names:
        raise RushesError("profile_invalid", "thumbnails.templates is empty", fix='e.g. ["thumbnail/split"]')
    tdirs = []
    for name in names:
        d = resolve(name)
        errs = lint_template(d)
        if errs:
            raise RushesError("stage_failed", f"template {name} fails the lint: {errs[0]}", fix="fix the template")
        tdirs.append((name, d, load_spec(d)))
    engine = ctx.engines.select("thumbnails")
    face_track = [s for s in presenter.get("faces") or [] if s.get("box")]
    matte, matte_reason = (None, None)
    matte_params: dict[str, dict] = {}
    if face_track and picks:
        matte, matte_reason = _cutout_engine(ctx)
        if matte is not None:
            matte_params = _thumbnail_matte_params(ctx, matte)
    base_reason = presenter.get("face_reason") or ("no face in the whole camera take" if not face_track else None)
    if not tesseract_available():
        log("WARNING: thumbnails: pytesseract/Tesseract unavailable; screen chrome and text density use geometry heuristics")
    if stat_text is None:
        log(
            "WARNING: thumbnails: transcript has no usable quantity; the reaction-stat concept uses a non-numeric fallback and fails stat_grounded"
        )
    cuts: dict[float, tuple[Path, dict] | None] = {}
    cutout_s = 0.0
    chosen_hashes: list[str] = []
    chosen_signatures: list[dict] = []
    chosen_texts: set[str] = set()
    configured_used = 0
    cards = []
    zooms = [float(v) for v in T.get("context_zoom", [2.0, 3.0])]
    min_hash = int(T.get("min_phash_distance", 10))
    llm_active = any(x["source"] in ("local", "hosted") for x in texts)  # model copy exists: it must be used
    lead = str(stat_text or "").split()[:1]
    stat_usable = bool(lead) and (
        stat_beat is not None
        or not llm_active
        or any(x["text"].split()[:1] == lead and x["source"] in ("local", "hosted") for x in texts)
    )
    # which camera-only slots get a frame of the edit's B-roll behind the subject (``thumbnails.broll_backgrounds``)
    slot_concepts = [slot_concept(tdirs[i % len(tdirs)][2], i, sources["screen"], stat_usable)[0] for i in range(n)]
    broll_slots: dict[int, int] = {}
    if broll_rows and not sources["screen"]:
        order = sorted(range(n), key=lambda i: (BROLL_PREFERENCE.index(slot_concepts[i]), i))
        if stat_beat is not None and len(order) > 1:  # the number slot's line is known now: if no strong B-roll frame
            num = [i for i in order if slot_concepts[i] in ("face-number", "reaction-stat")]  # suits it, the B-roll
            unsuited = [i for i in num if _broll_for_line(stat_beat, broll_rec, ing, broll_rows, 0, strong_only=True) is None]
            if unsuited:  # goes behind another slot's line first
                order = [i for i in order if i not in unsuited] + unsuited
                log(f"thumbnails: no strong B-roll frame suits {stat_beat['text']!r}; another slot shows it")
        for k, i in enumerate(order[: int(T.get("broll_backgrounds", 1) or 0)]):
            broll_slots[i] = k
    # The first frame for every slot is independent of rendering. Matte them as one ordered clip so a remote worker
    # starts one job and loads the model once; attempts after the first retain the single-still retry path.
    if matte is not None and picks and face_track:
        first_times = list(dict.fromkeys(picks[i % len(picks)] for i in range(n)))
        first_paths: list[Path] = []
        first_boxes: list[list[float] | None] = []
        batch_times: list[float] = []
        for t in first_times:
            fpath = _grab(str(rush), t, work / f"{role}_{t:.3f}.png")
            fw, fh = Image.open(fpath).size
            box = _face_at(face_track, t - off)
            if box is not None:
                first_paths.append(fpath)
                first_boxes.append([box[0] * fw, box[1] * fh, box[2] * fw, box[3] * fh])
                batch_times.append(t)
        if first_paths:
            cut_t0 = time.monotonic()
            try:
                got_batch = cutouts(
                    first_paths,
                    matte,
                    face_boxes=first_boxes,
                    skin_strength=float(T.get("skin_finish", 0.18)),
                    accent=brand_accent,
                    engine_params=matte_params,
                    defringe_px=float(T.get("defringe_px", 40.0)),
                    threads=threads,
                )
                cuts.update(zip(batch_times, got_batch, strict=True))
            except RushesError as e:
                log(f"thumbnails: first-choice cut-out batch failed: {e.message}; retries use one still")
                mid = _cutout_missing(ctx, matte, _quality_matte_model(matte, matte.backend))
                if mid:
                    degraded(ctx, [mid], "thumbnails: no professional subject cut-out")
            cutout_s += time.monotonic() - cut_t0
        remote_cutout = any(got and str(got[1].get("backend") or "").startswith("remote:") for got in cuts.values())
        if remote_cutout:
            ctx.events.set_lane("cpu + remote GPU (cut-out)")
        report(PICK_SHARE, f"cutout {cutout_s:.2f}s ({len(cuts)} first choices)")
    render_started = time.monotonic()
    cutout_before_render = cutout_s
    beat_texts = {x["text"].lower() for x in texts if x["source"].startswith("beat:")}
    for i in range(n):
        name, tdir, spec = tdirs[i % len(tdirs)]
        concept, spec = slot_concept(spec, i, sources["screen"], stat_usable)
        on_screen = concept in SCREEN_CONCEPTS

        def unused(rows: list[dict]) -> list[dict]:
            return [x for x in rows if " ".join(re.findall(r"[\w$€£%'-]+", x["text"].lower())) not in chosen_texts]

        eligible = [x for x in texts if x["source"] != "configured" or (i == 0 and configured_used == 0)]
        pool = list(eligible)
        number = stat_text.split()[0].lower() if stat_text else None
        if concept not in STAT_CONCEPTS and stat_text:
            pool = [x for x in pool if x["text"].lower() != stat_text.lower()]
            if stat_usable:  # keep the lines that start with the spoken quantity for the stat slot, while others remain
                rest = [x for x in pool if x["text"].lower().split()[:1] != [number]]
                pool = rest if unused(rest) else pool
        if concept in STAT_CONCEPTS and stat_text:
            model_stats = unused([x for x in pool if x["text"].split() and x["text"].split()[0].lower() == number])
            if stat_beat is not None:
                stat_record = next((x for x in texts if x["text"].lower() == stat_text.lower()), None) or stat_beat
                pool = [stat_record, *[x for x in pool if x["text"].lower() != stat_text.lower()]]
            elif llm_active:
                stat_record = None
                pool = model_stats or pool
            else:
                matched = next((x for x in texts if x["text"].lower() == stat_text.lower()), None)
                stat_record = matched or {"text": stat_text, "source": "transcript"}
                pool = [stat_record, *[x for x in pool if x["text"].lower() != stat_text.lower()]]
        else:
            stat_record = None
        pool = unused(pool) or unused(eligible)  # never empty while any unused copy remains
        if i in broll_slots and stat_record is None and broll_rows:  # the B-roll slot: a line that agrees with the
            target = polarity(broll_words(broll_rec, broll_rows[0]["insert"]))  # strongest frame, then one that
            if target:  # does not contradict it, then the rest (each kept in its own order)
                pool.sort(key=lambda x: 0 if polarity(x["text"]) == target else (2 if polarity(x["text"]) == -target else 1))
        beats_left = [x for x in pool if x["source"].startswith("beat:")]
        if not pool and stat_record is None:
            why = str((copy_record.get("thumb_source") or {}).get("why") or "no copy.json")
            raise RushesError(
                "stage_failed",
                f"no thumbnail copy for slot {i + 1} ({concept}): every option is empty, repeats the title or is already "
                f"used (package: {why}); a thumbnail without text is never shipped",
                fix="set thumbnails.text (or edits.json thumbnail.text), or re-run package with a working llm tier",
            )
        # frames for this slot's attempts: its own pick first, then flattering frames no other thumbnail shows, so a
        # retry for the copy never trades a good face for an unflattering or repeated one
        taken = {round(float(c["source_t"]), 3) for c in cards if c.get("source_t") is not None}
        own = [picks[(i + k * max(1, n)) % len(picks)] for k in range(len(picks))] if picks else []
        good = [u for u in dict.fromkeys(own) if frame_flattering(pick_scores.get(round(u, 3)), limits)[0]]
        frame_order = [u for u in good if round(u, 3) not in taken] or good or own
        history, best = [], None
        for attempt in range(max(1, attempts)):
            report(PICK_SHARE + (1 - PICK_SHARE) * (i + attempt / max(1, attempts)) / n, f"thumbnail {i + 1} of {n}")
            t = frame_order[attempt % len(frame_order)] if frame_order else None
            frame_score = pick_scores.get(round(t, 3)) if t is not None else None
            context_t = backgrounds[(i + attempt) % len(backgrounds)] if backgrounds else None
            text_record = stat_record if stat_record is not None else pool[attempt % len(pool)]
            if not str(text_record["text"]).strip():
                raise RushesError("stage_failed", f"thumbnails: slot {i + 1} got empty copy from {text_record['source']}")
            text, text_source = text_record["text"], text_record["source"]
            cdir = work / f"cand_{i + 1}" / f"attempt_{attempt + 1}"
            frame_img = subject = face_px = cut_info = context_info = focus = None
            reason = no_frame_reason or base_reason
            subject_frame = None
            if t is not None:
                fpath = _grab(str(rush), t, work / f"{role}_{t:.3f}.png")
                subject_frame = Image.open(fpath).convert("RGB")
                fw, fh = subject_frame.size
                box = _face_at(face_track, t - off)
                if box is not None:
                    face_px = [box[0] * fw, box[1] * fh, box[2] * fw, box[3] * fh]
                    if matte is None:
                        reason = matte_reason or "no matte engine"
                    else:
                        if t not in cuts:
                            retry_t0 = time.monotonic()
                            try:
                                cuts[t] = cutout(
                                    fpath,
                                    matte,
                                    face_box=face_px,
                                    skin_strength=float(T.get("skin_finish", 0.18)),
                                    accent=brand_accent,
                                    engine_params=matte_params,
                                    defringe_px=float(T.get("defringe_px", 40.0)),
                                    threads=threads,
                                )
                            except RushesError as e:
                                cuts[t] = None
                                log(f"thumbnails: cut-out at {t:.2f} s failed: {e.message}")
                                mid = _cutout_missing(ctx, matte, _quality_matte_model(matte, matte.backend))
                                if mid:
                                    degraded(ctx, [mid], "thumbnails: no professional subject cut-out")
                            finally:
                                cutout_s += time.monotonic() - retry_t0
                        got = cuts[t]
                        if got is None or got[1].get("reason"):
                            reason = (got[1].get("reason") if got else None) or "the cut-out failed"
                        else:
                            subject = Image.open(got[0]).convert("RGBA")
                            cut_info = {k: v for k, v in got[1].items() if k != "file"} | {"file": str(got[0])}
                            face_px = got[1].get("face") or face_px
                            reason = None
                elif not reason:
                    reason = "no face at this frame"
            backdrop_info = None
            if not on_screen:  # camera-only: the edit's B-roll, else the presenter's room, else a clean brand surface
                context_t = None
                broll_row = None
                side = "right" if concept == "face-headline" else "left"
                used = {
                    str((c.get("backdrop") or {}).get("insert"))
                    for c in cards
                    if (c.get("backdrop") or {}).get("kind") == "broll"
                }
                if i in broll_slots:
                    later = [j for j in range(i + 1, n) if j not in broll_slots]
                    broll_row = _broll_for_line(
                        text_record,
                        broll_rec,
                        ing,
                        broll_rows,
                        broll_slots[i] + attempt,
                        strong_only=bool(later),
                        exclude=used,
                    )
                    if broll_row is None:  # no B-roll suits this line (all contradict it, or only weak ones fit)
                        if later:
                            broll_slots[later[0]] = broll_slots.pop(i)
                            log(f"thumbnails: slot {i + 1}: no B-roll fits {text!r}; slot {later[0] + 1} shows it")
                room = None
                if broll_row is None and subject_frame is not None:
                    variant = {"face-headline": 0, "face-close": 1}.get(concept, 2)
                    room = camera_backdrop(subject_frame, variant=variant)
                    reserved = len([j for j in broll_slots if j > i])  # B-roll slots still to come
                    extra = len(used) + reserved < int(T.get("broll_backgrounds_max", 2) or 0) and broll_rows
                    if extra and _dim_room(room[0], T):  # a dim, flat room ranks below a B-roll frame that fits the line
                        keep = {r["insert"] for r in [r for r in broll_rows if r["insert"] not in used][:reserved]}
                        broll_row = _broll_for_line(  # the strongest unused frames stay for the B-roll slots to come
                            text_record, broll_rec, ing, broll_rows, attempt, exclude=used | keep
                        )
                        if broll_row is not None and not _beats_room(broll_row, room[0]):
                            broll_row = None
                        if broll_row is not None:
                            log(f"thumbnails: slot {i + 1}: the room is dim; B-roll {broll_row['insert']} instead")
                tried: set[str] = set(used)
                while broll_row is not None:  # a frame with burned-in text that no crop leaves out: the next one
                    try:
                        frame_img, backdrop_info = broll_backdrop(broll_row, main_size, side)
                    except (OSError, ValueError) as e:
                        log(f"thumbnails: B-roll frame {broll_row['insert']} at {broll_row['t']} s unreadable: {e}")
                        backdrop_info = None
                    if backdrop_info is not None and not backdrop_info.get("text_left"):
                        break
                    if backdrop_info is not None:
                        log(f"thumbnails: B-roll {broll_row['insert']} keeps burned-in text {backdrop_info['text_left']}")
                    tried.add(broll_row["insert"])
                    backdrop_info = None
                    broll_row = _broll_for_line(text_record, broll_rec, ing, broll_rows, 0, exclude=tried)
                if backdrop_info is None and room is None and subject_frame is not None:
                    variant = {"face-headline": 0, "face-close": 1}.get(concept, 2)
                    room = camera_backdrop(subject_frame, variant=variant)
                if backdrop_info is None and room is not None:
                    frame_img, backdrop_info = room
                    frame_img = frame_img.resize(main_size, Image.LANCZOS)
                elif backdrop_info is None:
                    frame_img = brand_background(main_size, brand_accent, i + attempt)
                    backdrop_info = {"kind": "brand", "variant": i + attempt}
            elif context_t is not None:
                bg_path = _grab(str(context_rush), context_t, work / f"main_{context_t:.3f}.png")
                source = Image.open(bg_path).convert("RGB")
                lo, hi = min(zooms), max(zooms)
                zoom = lo + (hi - lo) * (attempt % max(1, attempts)) / max(1, attempts - 1)
                frame_img, context_info = salient_crop(
                    source,
                    zoom=zoom,
                    aspect=W / H,
                    grade_variant=attempt % 3,
                    focus_max_x=0.58 if concept == "screen-callout" else None,
                )
                if concept != "screen-callout":
                    frame_img, backdrop_info = screen_backdrop(frame_img, stat=concept == "reaction-stat")
                    context_info["backdrop"] = backdrop_info
                frame_img = frame_img.resize(main_size, Image.LANCZOS)
                focus = context_info["focus"] if concept == "screen-callout" else None
            else:
                frame_img = brand_background(main_size, brand_accent, i + attempt)
            if subject is not None and face_px is not None and subject.size != frame_img.size:
                subject, face_px = subject_on_frame(subject, face_px, frame_img.size)
            scene, assets = build(
                spec,
                frame_img,
                subject,
                face_px,
                text,
                cdir,
                W,
                H,
                font=font,
                accent=accent,
                face_max=float(T["face_range"][1]),
                focus=focus,
            )
            if scene["reasons"].get("layout"):
                reason = scene["reasons"]["layout"]
            report(PICK_SHARE + (1 - PICK_SHARE) * (i + (attempt + 0.5) / max(1, attempts)) / n, f"thumbnail {i + 1}: render")
            res = engine.run(ThumbReq(tdir, scene, assets, W, H, family, fdir), ctx)
            rendered_words = decode_words(res.mask, scene)
            png = cdir / "thumb.png"
            shutil.copyfile(res.png, png)
            shutil.rmtree(Path(res.png).parent, ignore_errors=True)
            spec_s = {
                "text": text,
                "max_words": T["max_words"],
                "min_contrast": T["min_contrast"],
                "face_range": T["face_range"],
                "face_box": scene["face_box"],
                "require_face": True,
                "shoulder_crop": concept in ("reaction-stat", "face-number", "face-keyword"),
            }
            card = scorecard(png, rendered_words, spec_s)
            sub_a = np.asarray(Image.open(assets["subject.png"]))[..., 3] / 255.0 if scene.get("subject") else None
            occ = occlusion(rendered_words, sub_a) if scene["depth"] == "behind" else scene["occlusion"]
            if occ["max_letter_hidden"] > 0.25 or occ["max_word_height_hidden"] > 0.25 or occ["first_letter_hidden"] > 0:
                card["fails"].append("occlusion")
            phash, phash_engine = perceptual_hash(png)
            distances = [hash_distance(phash, old) for old in chosen_hashes]
            signature = layout_signature(scene["face_box"], scene["text_box"], W, H)
            signature_distances = [layout_distance(signature, old) for old in chosen_signatures]
            normalized = " ".join(re.findall(r"[\w$€£%'-]+", text.lower()))
            title_words = set(re.findall(r"[\w$€£%'-]+", title.lower())) - {"a", "the", "i", "my", "to", "of"}
            text_words = {w for w in normalized.split() if not re.search(r"\d", w)}  # a number may repeat the title's
            fb = signature["face"]
            tb = signature["text"]
            concept_layout = concept_layout_ok(concept, fb, tb)
            configured_ok = text_source != "configured" or configured_used == 0
            tier_ok = not llm_active or text_source in ("local", "hosted", "configured") or text_source.startswith("beat:")
            grade = (context_info or {}).get("grade") or {}
            gates = {
                "face_present": scene["layout"] == "subject" and scene["face_box"] is not None,
                "face_size": card["face_h"] is not None
                and float(T["face_range"][0]) <= card["face_h"] <= float(T["face_range"][1]),
                "head_margin": bool((card.get("head_margin") or {}).get("pass")),
                "depth_layered": scene["depth"] == "flat"
                or (
                    0.05 <= occ["max_letter_hidden"] <= 0.25
                    and occ["max_word_height_hidden"] <= 0.25
                    and occ["first_letter_hidden"] == 0.0
                ),
                "no_os_chrome": context_info is None or not context_info["chrome_present"],
                **(
                    {
                        "screen_context": context_info is not None and 2.0 <= context_info["zoom"] <= 3.0,
                        "screen_grade": bool(grade.get("bright") and grade.get("high_contrast")),
                        "callout_clear": concept != "screen-callout" or scene.get("marker") is not None,
                    }
                    if on_screen
                    else {}
                ),
                "concept_matches_sources": on_screen == sources["screen"],
                "text_2_to_4_words": 2 <= len(text.split()) <= int(T["max_words"]),  # "~10°F" is one word
                "text_unique": bool(normalized) and normalized not in chosen_texts,
                "configured_text_once": configured_ok,
                "text_from_llm_tier": tier_ok,
                "complements_title": not bool(text_words & title_words),
                "ocr_320": card["ocr_320"] == 1.0,
                "ocr_168": card["ocr_168"] == 1.0,
                "text_contrast": (card["contrast_min"] or 0.0) >= float(T["min_contrast"]),
                "distinct_pattern": (not distances or min(distances) >= min_hash)
                and (not signature_distances or min(signature_distances) >= 0.18),
                "concept_layout": concept_layout,
                "stat_grounded": concept not in STAT_CONCEPTS
                or (
                    stat_source is not None
                    and bool(text.split())
                    and text.split()[0].lower() == str(stat_text or "").split()[0].lower()
                ),
            }
            # picture and copy quality (each gate records its measurement in ``quality`` on the card)
            has_subject = scene["layout"] == "subject" and sub_a is not None
            rendered = np.asarray(Image.open(png).convert("RGB"))
            flattering, flattering_why = frame_flattering(frame_score, limits) if has_subject else (True, None)
            gates["frame_flattering"] = flattering
            halo = edge_halo(rendered, sub_a) if has_subject else None
            gates["edge_halo"] = halo is None or halo["p90"] <= float(T.get("max_edge_halo", 15.0))
            detail = None
            if has_subject and cut_info and cut_info.get("face") and scene["face_box"] and subject_frame is not None:
                detail = face_detail(rendered, scene["face_box"], np.asarray(subject_frame), cut_info["face"])
                if detail is not None:
                    native = list(subject_frame.size) == list(cut_info.get("source_size") or subject_frame.size)
                    if role == "main" and ing.get("width") and ing.get("height"):
                        native = native and list(subject_frame.size) == [int(ing["width"]), int(ing["height"])]
                    detail["native_source"] = native
            gates["face_detail"] = detail is None or (
                (detail["ratio"] or 0.0) >= float(T.get("min_face_detail", 0.8))
                and detail["scale"] <= 1.0 + 1e-3
                and detail["native_source"]
            )
            bg_stats = None
            if not on_screen and assets.get("bg.png"):
                bg_stats = background_stats(np.asarray(Image.open(assets["bg.png"]).convert("RGB")), sub_a)
            kind = (backdrop_info or {}).get("kind")
            gates["background_filled"] = bg_stats is None or (
                kind != "brand"
                and bg_stats["luma"] >= float(T.get("min_background_luma", 30.0))
                and bg_stats["detail"] >= float(T.get("min_background_detail", 0.3))
            )
            gates["broll_background"] = i not in broll_slots or kind == "broll"
            # no burned-in text (a timestamp, a legend) left in a B-roll background after the crop
            gates["background_no_text"] = kind != "broll" or not (backdrop_info or {}).get("text_left")
            # warn-level: a B-roll frame never says the opposite of the line in front of it
            broll_match = kind != "broll" or not contradicts(
                text, broll_words(broll_rec, (backdrop_info or {}).get("insert") or "")
            )
            card["warn_gates"] = {"broll_background_matches_text": broll_match}
            gates["text_not_raw_transcript"] = (
                text_source in EXEMPT_BEATS or text_source == "configured" or not raw_transcript(text, transcript, hooks)
            )
            gates["text_from_beats"] = (
                not beats_left or text_source.startswith("beat:") or text_source == "configured" or text.lower() in beat_texts
            )
            gates["text_no_names"] = text_source == "configured" or not (set(tokens(text)) & never)
            alone, alone_why = stands_alone(text)
            gates["text_stands_alone"] = text_source == "configured" or alone
            card["quality"] = {
                "frame": flattering_why,
                "edge_halo": halo,
                "face_detail": detail,
                "background": bg_stats,
                "text": alone_why,
            }
            extra_fails = [k for k, ok in gates.items() if not ok]
            card["fails"] = list(dict.fromkeys([*card["fails"], *extra_fails]))
            card["pass"] = not card["fails"]
            card.update(
                template=name,
                concept=concept,
                layout=scene["layout"],
                depth=scene["depth"],
                depth_reason=scene["reasons"].get("depth"),
                occlusion=occ,
                engine=engine.manifest.id,
                text=text,
                text_source=text_source,
                source_t=round(t, 3) if t is not None else None,
                context_t=round(context_t, 3) if context_t is not None else None,
                subject_role=role if scene["layout"] == "subject" else None,
                cutout=cut_info,
                face_reason=reason if scene["layout"] == "text" else None,
                context=context_info,
                backdrop=backdrop_info if not on_screen else (context_info or {}).get("backdrop"),
                sources=sources,
                frame_scores=frame_score,
                marker=scene.get("marker"),
                stat_source=stat_source if concept in STAT_CONCEPTS else None,
                gates=gates,
                perceptual_hash=phash,
                perceptual_hash_engine=phash_engine,
                perceptual_hash_distances=distances,
                layout_signature=signature,
                layout_signature_distances=signature_distances,
                word_boxes=public_words(rendered_words),
                _png=str(png),
            )
            history.append(
                {
                    "attempt": attempt + 1,
                    "source_t": card["source_t"],
                    "context_t": card["context_t"],
                    "text": text,
                    "text_source": text_source,
                    "frame_scores": frame_score,
                    "gates": gates,
                    "fails": card["fails"],
                    "score": card["score"],
                }
            )
            # The edit's authored/grounded beats stay ahead when two attempts pass the same number of gates; tiny OCR
            # score noise from a different but equally valid frame must not replace them with generic rules copy.
            quality = (sum(gates.values()), text_source.startswith("beat:"), card["score"])
            if best is None or quality > best[0]:
                best = (quality, card)
            if card["pass"]:
                best = (quality, card)
                break
        assert best is not None
        chosen = best[1]
        chosen["attempts"] = history
        chosen["regenerated"] = len(history) - 1
        if not all((chosen.get("warn_gates") or {}).values()):
            warned = [k for k, ok in chosen["warn_gates"].items() if not ok]
            log(f"WARNING: thumbnails: slot {i + 1}: {', '.join(warned)} (warn-level)")
            ctx.events.notice("warning", f"thumbnails: slot {i + 1}: {', '.join(warned)}", fix="set thumbnails.broll_backgrounds")
        if not chosen["pass"]:
            failed = ", ".join(chosen["fails"])
            chosen["warning"] = f"all {len(history)} hands-off attempts failed; shipping the best-scoring option ({failed})"
            log(f"WARNING: thumbnails: slot {i + 1}: {chosen['warning']}")
        cards.append(chosen)
        chosen_hashes.append(chosen["perceptual_hash"])
        chosen_signatures.append(chosen["layout_signature"])
        chosen_texts.add(" ".join(re.findall(r"[\w$€£%'-]+", chosen["text"].lower())))
        if chosen["text_source"] == "configured":
            configured_used += 1
    cards.sort(key=lambda c: (c["pass"], c["score"]), reverse=True)
    for k, c in enumerate(cards, 1):
        dst = ctx.o(f"thumbnail_{k}.jpg")
        im = Image.open(c.pop("_png")).convert("RGB")
        im.save(dst, quality=92)
        feed = ctx.o(f"thumbnail_{k}_320.jpg")
        phone = ctx.o(f"thumbnail_{k}_168.jpg")
        im.resize((FEED_W, round(H * FEED_W / W)), Image.LANCZOS).save(feed, quality=92)
        im.resize((168, round(H * 168 / W)), Image.LANCZOS).save(phone, quality=92)
        c["file"], c["feed"], c["phone"] = str(dst), str(feed), str(phone)
        ctx.events.preview(dst)
    render_s = max(0.0, time.monotonic() - render_started - max(0.0, cutout_s - cutout_before_render))
    timings = {
        "pick": round(pick_phase_s, 3),
        "score": round(score_s, 3),
        "cutout": round(cutout_s, 3),
        "render": round(render_s, 3),
    }
    lane = (
        "cpu + remote GPU (cut-out)"
        if any((c.get("cutout") or {}).get("backend", "").startswith("remote:") for c in cards)
        else "cpu"
    )
    ctx.events.set_lane(lane)
    report(1.0, "timings " + ", ".join(f"{k} {v:.2f}s" for k, v in timings.items()))
    write_artifact(ctx.o("thumbnails.json"), "thumbnails", {"items": plain(cards), "lane": lane, "timings": timings})
    passed = sum(c["pass"] for c in cards)
    log(
        f"thumbnails: {len(cards)} distinct concepts ({passed} pass), engine {engine.manifest.id}, {sum(c['regenerated'] for c in cards)} regeneration(s)"
    )
