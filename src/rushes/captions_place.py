"""Caption placement (DESIGN 10.14).

``captions.place = "band"`` (the default): every cue stays on the one fixed baseline (``captions.position``). Other
elements keep out of the reserved band except a bottom-anchored camera cut-out: each actual caption box is checked
against it, and only a colliding continuous cut-out span gets one stable sideways or narrower caption layout. The
baseline never changes and captions do not jump from word to word. Only the style follows the picture (the halo below).

``captions.place = "auto"`` (the older rule): per cue, the first baseline whose box is clear of faces, overlays and
busy UI. All times are output time and all boxes are normalised ``(x, y, w, h)`` of the frame. Candidates are the default
baseline (``captions.position``) then ``captions.candidates``. A candidate is *clear* when its box misses every face
sample and every registered overlay (``rushes.overlays``) active during the cue. Among clear candidates the first one
not sitting on busy UI wins (the busy rule is for screen content: it is skipped while a face is on screen); if every
clear candidate is busy the first clear one is used, because overlays and faces matter more than a busy backdrop. With
no clear candidate the least-overlapping one is chosen and the cue carries a ``warning`` for qa. A bright background
behind the glyphs (mean luma above ``captions.halo_above``) selects the ``halo`` style (soft dark glow, never a box).

``activity(t0, t1, box)`` returns ``{"busy": edge share 0..1, "luma": mean luma 0..255 or None}`` for the region of
the base picture; ``None`` means no picture information (no busy or halo decisions).
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable
from functools import lru_cache
from itertools import groupby
from pathlib import Path

import numpy as np

from .fonts import BOLD, REGULAR, covering_font, supports

CHAR_W = 0.58  # average glyph advance as a share of the font size (a wide sans)
WIDTH_MARGIN = 1.08  # safety margin on the estimated text width (real glyph advances vary by font)
BOLD_W = 1.03  # Inter Bold / Regular advance on running text
LINE_H = 1.2  # line pitch as a share of the font size
DESCENT = 0.22  # below the baseline, as a share of the font size (Inter: 0.20)
HALO_OUTLINE = 0.2  # bright-background glow outline, as a share of the font size
HALO_BLUR = 0.15  # bright-background glow blur, as a share of the font size
BOX_PAD = 0.22  # libass BorderStyle 3 padding, as a share of the font size
FACE_PAD = 0.01  # a face box is grown by this much of the frame on every side
FACE_SLACK = 0.25  # a face sample counts for a cue within this many seconds of it
EPS = 1e-9
SEAM_S = 0.01  # caption times are whole milliseconds, clip times are not: less than this is no time together (a frame is more, up to 100 fps)
SIDE = 0.05  # a cue shifted sideways keeps this much of the frame width clear at the edge
GAP = 0.01  # and this much between it and the overlay it steps around
NARROW = (0.8, 0.65, 0.5)  # a pinned cue that cannot step aside rewraps at these shares of its longest row
CUTOUT_NARROW = (*NARROW, 0.4, 0.3, 0.25)  # vertical cut-outs can require narrower, taller caption rows
CUTOUT_SCALE = (0.95, 0.9, 0.85, 0.8, 0.75, 0.7)  # a one-line cue that cannot rewrap (emphasis) is set this much smaller
TEXT_SIDE = 0.55  # a measured box's clearance left and right of the ink, as a share of the font size (about the top and bottom)
EDGE_STRONG = 32  # gradient magnitude (0..255) that counts as an edge pixel in the busy-UI measure

Box = tuple[float, float, float, float]


def together(t0: float, t1: float, a: float, b: float) -> bool:
    """Whether a caption ``[t0, t1)`` and a clip ``[a, b)`` show together: longer than the rounding of their times. The one
    rule wherever a caption is held against a B-roll clip's time; an overlay's box counts from its exact times, as in qa."""
    return min(t1, b) - max(t0, a) > SEAM_S


def _lines(cue: dict) -> list[str]:
    if cue.get("lines"):
        return [str(x) for x in cue["lines"]]
    return str(cue.get("text", "")).split("\n")


@lru_cache(maxsize=64)
def font_file(family: str, bold: bool, fontsdir: str = "") -> str | None:
    """The font file libass draws ``family`` with: a file of the brand's ``fontsdir`` whose family and weight match,
    else the one fontconfig picks (the system lookup libass itself falls back on). None when neither is found."""
    from PIL import ImageFont  # noqa: PLC0415

    if fontsdir and Path(fontsdir).is_dir():
        for f in sorted(Path(fontsdir).iterdir()):
            if f.suffix.lower() not in {".ttf", ".otf", ".ttc"}:
                continue
            try:
                fam, style = ImageFont.truetype(str(f), 20).getname()
            except OSError:
                continue
            if fam.casefold() == family.casefold() and ("bold" in style.casefold()) == bold:
                return str(f)
    if family.casefold() == "inter":
        return str(BOLD if bold else REGULAR)
    if shutil.which("fc-match"):
        try:
            out = subprocess.run(
                ["fc-match", "-f", "%{file}", f"{family}:{'bold' if bold else 'regular'}"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                encoding="utf-8",
                errors="replace",
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return None
        if out and Path(out).is_file():
            return out
    return None


def text_measurer(family: str, bold: bool, fontsdir: str = "") -> Callable[[str, float], float] | None:
    """``measure(text, size_px) -> width in px`` of ``text`` as libass draws it at ASS ``Fontsize`` ``size_px`` in the
    font that renders it (`font_file`), or None when that font cannot be found (the estimate in `cue_box` stays).

    An ASS font size is the height of the font's cell (ascent plus descent), not its em, so a glyph is drawn
    ``size_px * em / (ascent + descent)`` large."""
    path = font_file(family, bold, fontsdir)
    if path is None:
        return None
    from PIL import ImageFont  # noqa: PLC0415

    primary = Path(path)

    @lru_cache(maxsize=16)
    def cell(face: Path) -> float:
        return max(1, sum(ImageFont.truetype(str(face), 1000).getmetrics())) / 1000

    try:
        cell(primary)
    except OSError:
        return None

    @lru_cache(maxsize=64)
    def font(face: Path, eighths: int) -> ImageFont.FreeTypeFont:
        return ImageFont.truetype(str(face), eighths / 8)

    def advance(face: Path, text: str, size: float) -> float:
        return float(font(face, max(8, round(8 * size / cell(face)))).getlength(text))

    def measure(text: str, size_px: float) -> float:
        if primary not in (REGULAR, BOLD) or text.isascii():
            return advance(primary, text, size_px)
        # libass keeps Inter on covered characters and switches faces for missing glyphs.
        width = 0.0
        for covered, chars in groupby(text, lambda c: supports(primary, c)):
            run = "".join(chars)
            width += advance(primary if covered else covering_font(primary, run), run, size_px)
        return width

    return measure


def cue_box(cue: dict, baseline: float, cfg: dict, W: int, H: int, cx: float = 0.5) -> Box:
    """Rendered box of ``cue`` with its last baseline at ``baseline`` (share of frame height), centred on ``cx`` (share
    of the frame width; the middle by default). It includes the largest outline, shadow, blur, halo or box padding that
    the configured ASS styles can draw.

    The width is the text's measured width when ``cfg["_measure"]`` is set (`text_measurer`: the font that renders it),
    with ``TEXT_SIDE`` clearance each side; otherwise an estimate from the character count, wide enough for any text."""
    fs = float(cfg["size"])  # share of H
    lines = _lines(cue)
    measure = cfg.get("_measure")
    side = 0.0
    if measure is not None and lines:
        w = min(0.98, max(measure(x, round(fs * H)) for x in lines) / W)
        side = TEXT_SIDE
    else:
        cw = CHAR_W * (BOLD_W if cfg.get("bold") else 1.0)
        w = min(0.98, max(len(x) for x in lines) * fs * cw * WIDTH_MARGIN * H / W) if lines else 0.0
    top = baseline - (len(lines) - 1) * fs * LINE_H - fs
    bottom = baseline + fs * DESCENT
    if float(cfg.get("box", 0.0) or 0.0) > 0:
        effect = BOX_PAD
    else:
        plain = max(float(cfg.get("outline", 0.0)), float(cfg.get("shadow", 0.0)))
        effect = max(plain, HALO_OUTLINE + HALO_BLUR) if float(cfg.get("halo_above", 255)) < 255 else plain
    py, px = fs * effect, fs * max(effect, side) * H / W
    x0, x1 = max(0.0, cx - w / 2 - px), min(1.0, cx + w / 2 + px)
    y0, y1 = max(0.0, top - py), min(1.0, bottom + py)
    return (round(x0, 6), round(y0, 6), round(x1 - x0, 6), round(y1 - y0, 6))


def intersection(a: Box, b: Box) -> float:
    return max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def _face_boxes(faces: dict | None, t0: float, t1: float) -> list[Box]:
    out = []
    for s in (faces or {}).get("samples") or []:
        b = s.get("box")
        if b and t0 - FACE_SLACK <= float(s["t"]) <= t1 + FACE_SLACK:
            x, y, w, h = (float(v) for v in b[:4])
            x0, y0 = max(0.0, x - FACE_PAD), max(0.0, y - FACE_PAD)
            out.append((x0, y0, min(1.0, x + w + FACE_PAD) - x0, min(1.0, y + h + FACE_PAD) - y0))
    return out


def _overlay_boxes(overlays: list[dict], t0: float, t1: float) -> list[Box]:
    return [
        (o["box"]["x"], o["box"]["y"], o["box"]["w"], o["box"]["h"])
        for o in overlays
        if o.get("box") and float(o["out0"]) < t1 and t0 < float(o["out1"])
    ]


def _shifts(box: Box, hits: list[Box]) -> list[float]:
    """Centres that move ``box`` sideways clear of each box in ``hits`` (left or right of it), inside the side
    margins, nearest the middle first."""
    w = box[2]
    xs = set()
    for b in hits:
        xs.add(round(b[0] - GAP - w / 2, 6))
        xs.add(round(b[0] + b[2] + GAP + w / 2, 6))
    return sorted((x for x in xs if x - w / 2 >= SIDE - EPS and x + w / 2 <= 1 - SIDE + EPS), key=lambda x: abs(x - 0.5))


def _pinned(c: dict, ci: int, base: float, ov_boxes: list[Box], face_boxes: list[Box], cfg, W, H, rewrap) -> dict:  # noqa: ANN001
    """A cue over a B-roll span: the bottom baseline only (the picture is the content). Centred if clear, else stepped
    sideways, else rewrapped narrower (``rewrap``) and centred or stepped. Clear of overlays and of the A-roll face
    still showing through a crossfade first; failing that, clear of overlays alone (a qa gate, so it ranks above the
    face; with a warning); else centred with a warning."""
    t0, t1 = float(c["t0"]), float(c["t1"])
    layouts = [(None, c)]
    if rewrap is not None:
        longest = max((len(x) for x in _lines(c)), default=0)
        for f in NARROW:
            m = max(1, int(longest * f))
            lines = rewrap(ci, m)
            if len(lines) <= max(1, int(cfg.get("lines", 1))) + 1:
                layouts.append((m, {**c, "lines": list(lines)}))
    for blockers, note in ((ov_boxes + face_boxes, None), (ov_boxes, "the face")):
        if note and not face_boxes:
            break
        hit = lambda box: sum(intersection(box, b) for b in blockers)  # noqa: E731,B023
        for m, cc in layouts:
            box = cue_box(cc, base, cfg, W, H)
            xs = [0.5] + (_shifts(box, [b for b in blockers if intersection(box, b) > EPS]) if hit(box) > EPS else [])
            for x in xs:
                bx = cue_box(cc, base, cfg, W, H, x)
                if hit(bx) <= EPS:
                    d = {"baseline": base, "box": bx, "cx": x}
                    if m is not None:
                        d |= {"wrap": m, "lines": cc["lines"]}
                    if note:
                        d["warning"] = (
                            f"no clear caption position at {t0:.2f}-{t1:.2f} s over a B-roll span: clear of the "
                            "overlays, over the face showing through the crossfade"
                        )
                    return d
    box = cue_box(c, base, cfg, W, H)
    area = max(box[2] * box[3], EPS)
    ov = sum(intersection(box, b) for b in ov_boxes)
    return {
        "baseline": base,
        "box": box,
        "cx": 0.5,
        "warning": f"no clear caption position at {t0:.2f}-{t1:.2f} s over a B-roll span: kept at the bottom, "
        f"{ov / area:.0%} of the caption box over an overlay",
    }


def _banded(c: dict, overlays: list[dict], activity: Callable | None, cfg: dict, W: int, H: int) -> dict:
    """``place = "band"``: the cue on the fixed baseline, centred, whatever is behind it. Only its style follows the
    picture (the halo on a bright background). An overlay inside its box is reported (``warning``; qa gate
    ``caption_band`` fails it), never avoided: the overlay's owner keeps clear of the band (``rushes.caption_band``)."""
    t0, t1 = float(c["t0"]), float(c["t1"])
    base = float(cfg["position"])
    box = cue_box(c, base, cfg, W, H)
    info = activity(t0, t1, box) if activity is not None else {}
    luma = info.get("luma")
    d = dict(c) | {
        "baseline": base,
        "cx": 0.5,
        "box": box,
        "luma": luma,
        "busy": info.get("busy"),
        "style": "halo" if luma is not None and luma > float(cfg.get("halo_above", 255)) else "plain",
    }
    if any(intersection(box, b) > EPS for b in _overlay_boxes(overlays, t0, t1)):
        d["warning"] = f"an overlay enters the caption band at {t0:.2f}-{t1:.2f} s: the caption stays, the overlay must move"
    return d


def _is_cutout(o: dict) -> bool:
    return o.get("kind") == "camera" and o.get("style") == "cutout" and o.get("box")


def _banded_cutouts(
    cues: list[dict], overlays: list[dict], activity: Callable | None, cfg: dict, W: int, H: int, rewrap
) -> list[dict]:  # noqa: ANN001
    """Band placement with one horizontal layout per continuous cut-out span.

    Centred cues that miss the corner silhouette's registered box are untouched. If any cue in a span hits it, all
    cues in that span use the nearest common centre; only when no centre works are they rewrapped to a common width, or, without ``rewrap`` (a one-line emphasis card),
    set smaller by one common ``scale``.
    """
    out = [_banded(c, overlays, activity, cfg, W, H) for c in cues]
    cutouts = sorted((o for o in overlays if _is_cutout(o)), key=lambda o: (float(o["out0"]), float(o["out1"])))
    segments: list[list[dict]] = []
    for o in cutouts:
        if segments and float(o["out0"]) <= max(float(x["out1"]) for x in segments[-1]) + EPS:
            segments[-1].append(o)
        else:
            segments.append([o])
    configured_lines = max(1, int(cfg.get("lines", 1)))
    max_lines = configured_lines * 2 + 1
    for segment in segments:
        t0, t1 = min(float(o["out0"]) for o in segment), max(float(o["out1"]) for o in segment)
        indices = [i for i, c in enumerate(cues) if float(c["t0"]) < t1 and t0 < float(c["t1"])]
        if not indices:
            continue

        def blockers(i: int, active: list[dict] = segment) -> list[Box]:
            c = cues[i]
            return [
                (
                    (o.get("content") or o["box"])["x"],
                    (o.get("content") or o["box"])["y"],
                    (o.get("content") or o["box"])["w"],
                    (o.get("content") or o["box"])["h"],
                )
                for o in active
                if float(o["out0"]) < float(c["t1"]) and float(c["t0"]) < float(o["out1"])
            ]

        if all(not any(intersection(out[i]["box"], b) > EPS for b in blockers(i)) for i in indices):
            continue
        longest = max((max((len(x) for x in _lines(cues[i])), default=1) for i in indices), default=1)
        tries: list[tuple[int | None, float]] = [(None, 1.0)]
        if rewrap is not None:
            tries += [(m, 1.0) for m in dict.fromkeys(max(1, int(longest * f)) for f in CUTOUT_NARROW)]
        else:
            tries += [(None, f) for f in CUTOUT_SCALE]
        chosen = None
        for wrap, scale in tries:
            sized = cfg if scale == 1.0 else {**cfg, "size": float(cfg["size"]) * scale}
            layouts = {}
            valid = True
            for i in indices:
                lines = list(_lines(cues[i])) if wrap is None else list(rewrap(i, wrap))
                if len(lines) > max_lines:
                    valid = False
                    break
                cc = {**cues[i], "lines": lines}
                layouts[i] = (cc, cue_box(cc, float(cfg["position"]), sized, W, H))
            if not valid:
                continue
            centres = {0.5}
            for i, (_cc, box) in layouts.items():
                centres.update(_shifts(box, [b for b in blockers(i) if intersection(box, b) > EPS]))
            for cx in sorted(centres, key=lambda x: abs(x - 0.5)):
                boxes = {i: cue_box(cc, float(cfg["position"]), sized, W, H, cx) for i, (cc, _box) in layouts.items()}
                if all(not any(intersection(boxes[i], b) > EPS for b in blockers(i)) for i in indices):
                    chosen = wrap, scale, cx, layouts, boxes
                    break
            if chosen:
                break
        if chosen is None:
            for i in indices:
                out[i]["warning"] = (
                    f"no horizontal caption lane beside the bottom-anchored cut-out at {t0:.2f}-{t1:.2f} s; "
                    "reduce camoverlay.size"
                )
            continue
        wrap, scale, cx, layouts, boxes = chosen
        for i in indices:
            out[i]["cx"], out[i]["box"] = cx, boxes[i]
            out[i].pop("warning", None)
            if wrap is not None:
                out[i]["wrap"], out[i]["lines"] = wrap, layouts[i][0]["lines"]
            if scale != 1.0:
                out[i]["scale"] = scale
            info = activity(float(cues[i]["t0"]), float(cues[i]["t1"]), boxes[i]) if activity is not None else {}
            luma = info.get("luma")
            out[i].update(
                {
                    "luma": luma,
                    "busy": info.get("busy"),
                    "style": "halo" if luma is not None and luma > float(cfg.get("halo_above", 255)) else "plain",
                }
            )
            remaining = [o for o in overlays if not _is_cutout(o)]
            if any(
                intersection(boxes[i], b) > EPS for b in _overlay_boxes(remaining, float(cues[i]["t0"]), float(cues[i]["t1"]))
            ):
                out[i]["warning"] = (
                    f"an overlay enters the caption band at {float(cues[i]['t0']):.2f}-{float(cues[i]['t1']):.2f} s"
                )
    return out


def place_cues(
    cues: list[dict],
    faces: dict | None,
    overlays: list[dict],
    activity: Callable | None,
    cfg: dict,
    W: int,
    H: int,
    pinned: list[tuple[float, float]] | None = None,
    rewrap: Callable[[int, int], list[str]] | None = None,
    screens: list[tuple[float, float]] | None = None,
) -> list[dict]:
    """Copies of ``cues`` (``t0``, ``t1``, ``text`` or ``lines``) with ``baseline`` (share of H), ``cx`` (centre, share
    of W), ``style`` (``plain`` or ``halo``), ``box`` and, when nothing was clear, ``warning``. ``place = "band"`` (the
    default) keeps every cue on ``position`` and only picks its style (`_banded`); ``place = "off"`` keeps the fixed
    position too; ``place = "auto"`` moves each cue as described in the module docstring.

    ``pinned``: output intervals (B-roll spans) where the picture is the content: a cue touching one keeps the
    default (bottom) baseline and steps sideways around overlays, or rewraps narrower via ``rewrap(cue index,
    max_chars) -> lines`` (then ``wrap`` and ``lines`` are set), never moving up over the visual."""
    default = float(cfg["position"])
    cands = [default] + [float(c) for c in cfg.get("candidates") or [] if float(c) != default]
    if str(cfg.get("place", "band")) == "band":
        return _banded_cutouts(cues, overlays, activity, cfg, W, H, rewrap)
    auto = str(cfg.get("place", "band")) == "auto"
    busy_max, halo_above = float(cfg.get("busy", 0.06)), float(cfg.get("halo_above", 255))
    out = []
    for ci, c in enumerate(cues):
        t0, t1 = float(c["t0"]), float(c["t1"])
        ov_boxes, face_boxes = _overlay_boxes(overlays, t0, t1), _face_boxes(faces, t0, t1)
        if auto and any(together(t0, t1, a, b) for a, b in pinned or []):
            p = _pinned(c, ci, default, ov_boxes, face_boxes, cfg, W, H, rewrap)
            info = activity(t0, t1, p["box"]) if activity is not None else {}
            luma = info.get("luma")
            d = dict(c) | p
            style = "halo" if luma is not None and luma > halo_above else "plain"
            d |= {"luma": luma, "busy": info.get("busy"), "style": style, "pinned": True}
            out.append(d)
            continue
        check_ui = not face_boxes and (screens is None or any(a < t1 and t0 < b for a, b in screens))
        rows = []
        for base in cands if auto else cands[:1]:
            box = cue_box(c, base, cfg, W, H)
            area = max(box[2] * box[3], EPS)
            ov_hit = sum(intersection(box, b) for b in ov_boxes) / area
            face_hit = sum(intersection(box, b) for b in face_boxes) / area
            info = activity(t0, t1, box) if activity is not None else {}
            busy = float(info.get("busy") or 0.0)
            rows.append((base, box, ov_hit + face_hit, busy, info.get("luma"), ov_hit, face_hit))
        warning = None
        if not auto:
            pick = rows[0]
        else:
            clear = [r for r in rows if r[2] <= EPS]
            calm = [r for r in clear if not check_ui or r[3] <= busy_max]
            if calm:
                pick = calm[0]
            elif clear:
                pick = clear[0]
            else:
                # an overlay hit (a qa gate: overlay_captions) ranks strictly above a face hit; then least face
                # overlap, then the calmer picture; ties keep candidate order
                pick = min(rows, key=lambda r: (r[5] > EPS, r[5], r[6], r[3]))
                what = "an overlay" if pick[5] > EPS else "the face"
                warning = (
                    f"no clear caption position at {t0:.2f}-{t1:.2f} s: least overlap {pick[2]:.0%} of the caption box ({what})"
                )
        base, box, hit, busy, luma = pick[:5]
        d = dict(c)
        d.update(
            {
                "baseline": base,
                "cx": 0.5,
                "box": box,
                "luma": luma,
                "busy": busy if activity is not None else None,
                "style": "halo" if luma is not None and luma > halo_above else "plain",
            }
        )
        if warning:
            d["warning"] = warning
        out.append(d)
    return out


# ------------------------------------------------------------------------------------------------ picture probe
def region_stats(gray: np.ndarray, box: Box) -> dict:
    """``busy`` (share of strong-edge pixels, the busy-UI measure) and ``luma`` (mean, 0..255) of a box in a gray frame."""
    h, w = gray.shape
    x0, x1 = int(box[0] * w), max(int(box[0] * w) + 1, int(np.ceil((box[0] + box[2]) * w)))
    y0, y1 = int(box[1] * h), max(int(box[1] * h) + 1, int(np.ceil((box[1] + box[3]) * h)))
    reg = gray[y0:y1, x0:x1].astype(np.int16)
    if reg.size == 0:
        return {"busy": 0.0, "luma": None}
    gx = np.abs(np.diff(reg, axis=1))[:-1] if reg.shape[0] > 1 and reg.shape[1] > 1 else np.zeros((1, 1))
    gy = np.abs(np.diff(reg, axis=0))[:, :-1] if reg.shape[0] > 1 and reg.shape[1] > 1 else np.zeros((1, 1))
    busy = float(((gx + gy) > EDGE_STRONG).mean())
    return {"busy": busy, "luma": float(reg.mean())}


def frame_activity(frames: dict[int, np.ndarray], fps: float, to_frame: Callable[[float], float | None]) -> Callable:
    """An ``activity`` callable over pre-decoded gray frames ``{sample index: frame}`` sampled at ``fps`` from the rush;
    ``to_frame(t_out)`` gives the rush time of an output instant (None when cut). The frame at the cue's middle is used."""

    def activity(t0: float, t1: float, box: Box) -> dict:
        t = to_frame((t0 + t1) / 2)
        if t is None:
            return {}
        i = int(round(t * fps))
        g = frames.get(i)
        if g is None and frames:
            g = frames[min(frames, key=lambda k: abs(k - i))]
        return region_stats(g, box) if g is not None else {}

    return activity
