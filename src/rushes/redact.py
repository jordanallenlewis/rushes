"""Redaction boxes (``work/redact.json``, ``rushes.redact/1``): blur boxes the render applies, in output time.

The scan stage writes them from on-screen OCR hits and from the ``redact`` boxes of ``edits.json``. A box is stored as
normalised ``(x, y, w, h)`` of the *source* frame, with its time window already mapped through the EDL to output
seconds (a hit that spans a cut is split into one box per kept piece). The render blurs it on the source picture, before the picture fit (so pad, crop and the blurred-fill background
carry it), per window: downscale 24x, upscale, Gaussian, before captions, so captions stay the last burned layer.
Shorts apply the same boxes on their own frames. Redaction boxes are not registered in the overlay manifest: captions may sit over
a blurred region (the blur is part of the picture, not a layer captions must avoid).
"""

from __future__ import annotations

from dataclasses import replace
from math import ceil, floor, inf
from typing import TYPE_CHECKING

from .artifacts import read_artifact
from .contract import RushesError
from .holds import split
from .media import source_frame

if TYPE_CHECKING:
    from .pipeline import Ctx
    from .timeline import Piece

DOWN = 24  # the region is shrunk this many times, then scaled back up: detail is gone before the Gaussian
SIGMA = 6.0
MAIN_NAMES = ("main", "primary")


def pad_box(box: dict, pad: float) -> dict:
    """Grow a normalised box by ``pad`` (a share of the frame) on every side, kept inside the frame."""
    x0, y0 = max(0.0, box["x"] - pad), max(0.0, box["y"] - pad)
    x1, y1 = min(1.0, box["x"] + box["w"] + pad), min(1.0, box["y"] + box["h"] + pad)
    return {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}


def touched_frames(t0: float, t1: float, fps: float) -> tuple[int, int]:
    """Every frame ``[a, b)`` that ``[t0, t1)`` touches, never fewer: a frame left out would show what the box hides. The
    margin is the microsecond to which the file rounds times, so a frame's own edge stays on that frame."""
    a = floor((t0 + 1e-6) * fps)
    return a, max(a + 1, ceil((t1 - 1e-6) * fps))


def to_output_windows(
    pieces: list[Piece], s0: float, s1: float, hold_fps: float | None = None, role: str = "main"
) -> list[tuple[float, float]]:
    """Source seconds ``[s0, s1)`` -> output second windows, one per overlapping piece. With hold_fps, include every clone of a
    covered donor in the picture of the rush ``role``, and widen each window to the whole frames it touches, inside its piece.

    An output frame shows the picture of a moment between its start and its end, both included: the conform to the output
    rate takes the nearest source frame, and a piece starts on the nearest frame (``media.source_frame``). So the last
    source frame of a box can be shown one output frame later. One frame more on each side covers every rate and offset."""
    if hold_fps:
        s0, s1 = s0 - 1 / hold_fps, s1 + 1 / hold_fps
    out = []
    for p in pieces:
        a, b = max(s0, p.src0), min(s1, p.src1)
        if b > a:
            lo, hi = p.out0 + (a - p.src0), p.out0 + (b - p.src0)
            if hold_fps and p.held(role):
                for k, donor, n, held in split(0, p.frames, p.held(role)):
                    if held and s0 < p.src0 + (donor + 1) / hold_fps and s1 > p.src0 + donor / hold_fps:
                        lo = min(lo, (p.f0 + k) / hold_fps)
                        hi = max(hi, (p.f0 + k + n) / hold_fps)
            if hold_fps:
                first, last = touched_frames(lo, hi, hold_fps)
                lo, hi = max(first, min(p.f0, p.f1 - 1)) / hold_fps, max(min(last, p.f1), p.f0 + 1) / hold_fps
            out.append((round(lo, 6), round(hi, 6)))
    return out


def with_shown(pieces: list[Piece], offset: float, fps: float) -> list[Piece]:
    """``pieces``, and once more, at the moments it shows, each piece that starts before its recording does: there the
    render reads from the recording's first frame (``media.source_frame``), so its pictures come from later moments than
    its place in the edit says. ``offset``: of that recording (``timeline.video_offset_s``)."""
    out = list(pieces)
    for p in pieces:
        late = source_frame(p.src0, offset, fps) / fps - (p.src0 + offset)
        if p.frames > 0 and late > 0.5 / fps:  # more than the rounding to a whole frame
            out.append(replace(p, src0=p.src0 + late, src1=p.src1 + late))
    return out


def while_held(span: tuple[float, float], still: tuple[float, float], last: float | None, fps: float) -> tuple[float, float]:
    """``span`` (take seconds), reaching on for as long as a picture it touches is held: the recording's first picture
    over all of ``still`` (its sound began first), and its last one from ``last`` on (its picture ends there; None: not
    known). Two frames of rounding on each side."""
    a, b = span
    near = 2 / fps
    if a < still[1] + near and b > still[1] - near:
        a = min(a, still[0])
    if last is not None and a < last + near and b > last - near:
        b = inf
    return a, b


def pixel_box(box: dict, w: int, h: int) -> tuple[int, int, int, int]:
    """Normalised box -> even pixel ``(x, y, w, h)`` kept inside the ``w`` x ``h`` frame (even for 4:2:0 chroma alignment)."""
    fw, fh = w // 2 * 2, h // 2 * 2
    if fw < 2 or fh < 2:
        raise RushesError("internal", f"redaction needs a frame of at least 2x2 pixels, got {w}x{h}")
    x0, y0 = min(int(box["x"] * w) // 2 * 2, fw - 2), min(int(box["y"] * h) // 2 * 2, fh - 2)
    x1, y1 = -(-round((box["x"] + box["w"]) * w) // 2) * 2, -(-round((box["y"] + box["h"]) * h) // 2) * 2
    return x0, y0, max(2, min(x1, fw) - x0), max(2, min(y1, fh) - y0)


def blur_filters(inp: str, out: str, box: dict, w: int, h: int, tag: str, enable: str | None = None) -> list[str]:
    """Filtergraph lines blurring ``box`` of ``[inp]`` (a ``w`` x ``h`` frame) into ``[out]``: crop, downscale 24x,
    upscale, Gaussian, put back (only where ``enable`` holds, when given)."""
    x, y, bw, bh = pixel_box(box, w, h)
    en = f":enable='{enable}'" if enable else ""
    patch = box.get("patch")
    if patch:  # #483: the region's pixels from a clean frame (rushes.patch), laid over it instead of a blur
        return [
            f"movie='{_graph_path(patch['file'])}',format=rgba,scale={bw}:{bh}[{tag}c]",
            f"[{inp}][{tag}c]overlay={x}:{y}:format=auto:eof_action=repeat{en}[{out}]",
        ]
    dw, dh = max(2, round(bw / DOWN)), max(2, round(bh / DOWN))
    return [
        f"[{inp}]split[{tag}a][{tag}b]",
        f"[{tag}b]crop={bw}:{bh}:{x}:{y},scale={dw}:{dh}:flags=area,scale={bw}:{bh}:flags=bicubic,gblur=sigma={SIGMA}[{tag}c]",
        f"[{tag}a][{tag}c]overlay={x}:{y}:format=auto{en}[{out}]",
    ]


def _graph_path(path: str) -> str:
    """A file path quoted for a ``movie=`` source inside a filtergraph (option value in single quotes)."""
    p = str(path)
    if any(c in p for c in "'\n"):
        raise RushesError("internal", f"a patch still path cannot be quoted in a filtergraph: {p!r}")
    return p.replace("\\", "/").replace(":", "\\:")


def frame_size(path) -> tuple[int, int]:
    """The size the boxes are normalised to: the source frame as ffmpeg decodes it, after its automatic rotation (the
    OCR stills and the render's decode are both rotated; ingest's stored width and height are not)."""
    from pathlib import Path  # noqa: PLC0415

    from .engines.face import display_size  # noqa: PLC0415

    return display_size(Path(path))


def load(ctx: Ctx) -> list[dict]:
    """The boxes of ``work/redact.json`` (empty when the file is missing)."""
    f = ctx.w("redact.json")
    return list(read_artifact(f, "redact").get("boxes") or []) if f.exists() else []


def as_windows(boxes: list[dict], sw: int, sh: int) -> list[dict]:
    """Boxes -> pseudo-overlay entries (``redact-NNNN``, ``out0 < out1``) for ``split_windows`` and the compose step.
    Boxes stay in source-frame coordinates: the blur runs on the source picture before the fit, so every fit (pad, crop,
    blur background) carries it. An unknown source size fails closed: nothing is blurred by guessing."""
    if boxes and not (sw > 0 and sh > 0):
        raise RushesError(
            "internal",
            "redaction boxes exist but the source size is unknown; they cannot be placed",
            fix="re-run the ingest stage",
        )
    return [
        {
            "id": f"redact-{i:04d}",
            "kind": "redact",
            "rush": "main" if b.get("rush", "main") in MAIN_NAMES else str(b["rush"]),
            "out0": b["t0"],
            "out1": b["t1"],
            "box": {k: b[k] for k in "xywh"} | ({"patch": b["patch"]} if b.get("patch") else {}),
            "z": -100,
        }
        for i, b in enumerate(boxes)
        if b["t1"] > b["t0"]
    ]


def camera_source(src: dict, boxes: list[dict], at: int, fps: float, size: tuple[int, int]) -> None:
    """Attach camera boxes in file frames, so trimming, splitting or holding a run preserves its blur."""
    offset = src["f0"] - at
    for box in boxes:
        if box.get("rush") != "cam":
            continue
        a, b = touched_frames(box["t0"], box["t1"], fps)
        if a < at + src["frames"] and b > at:
            src.setdefault("blurs", []).append((a + offset, b + offset, box, size))


def camera_filters(src: dict, tag: str) -> str:
    """Insert timed source blurs after trimming and resetting PTS, before any camera crop."""
    graph = ""
    for i, (a, b, box, size) in enumerate(src.get("blurs", ())):
        key = f"{tag}r{i}"
        enable = f"between(n,{a - src['f0']},{b - src['f0'] - 1})"
        lines = blur_filters(key + "in", key + "out", box, *size, key, enable)
        graph += f"null[{key}in];" + ";".join(lines) + f";[{key}out]"
    return graph


def short_graph(boxes: list[dict], inp: str, out: str, sw: int, sh: int, t0: float, t1: float, fps: float) -> list[str]:
    """Blur lines for a clip that shows master output time ``[t0, t1)`` at ``fps``: ``[inp]`` -> ``[out]`` on source
    frames, each box enabled on its own frames (counted from the clip's first frame). ``[]`` when none applies."""
    lines, cur = [], inp
    main = [b for b in boxes if b.get("rush", "main") in MAIN_NAMES]  # this clip shows the main rush only
    hits = [(b, max(0.0, b["t0"] - t0), min(t1, b["t1"]) - t0) for b in main if b["t0"] < t1 and b["t1"] > t0]
    if hits and not (sw > 0 and sh > 0):
        raise RushesError("internal", "redaction boxes exist but the source size is unknown", fix="re-run the ingest stage")
    for k, (b, a, e) in enumerate(hits):
        nxt = out if k == len(hits) - 1 else f"sb{k}"
        f0, f1 = touched_frames(a, e, fps)
        lines += blur_filters(cur, nxt, b, sw, sh, f"sr{k}", f"between(n,{f0},{f1 - 1})")
        cur = nxt
    return lines
