"""Where an end screen puts YouTube's end-screen elements on one edit (#273), on top of the shared slot geometry.

`rushes.endscreen` owns the geometry of YouTube Studio's templates (``slots``, ``free_band``). This module makes the
per-video choices and the hand-off to YouTube Studio:

- ``choose(layout, side, faces, W, H)``: the slots for ``layout`` with the video element on ``side`` (``left`` /
  ``right``; ``auto`` takes the side whose element areas cover the least of the speaker's face, the template's own
  side on a tie). ``2videos+subscribe`` is symmetric, so it has one side.
- ``studio_elements(slots, W, H)``: each element's own rectangle (the slot without its safety margin) as a percentage
  of the frame, in the order YouTube Studio lists them, for the upload checklist (the Data API cannot set them).
- ``checklist(block)``: the lines ``rushes publish`` prints so the creator can place them.

Faces are ``(x, y, w, h)`` boxes normalised to the frame (the analyze face track).
"""

from __future__ import annotations

from .endscreen import LAYOUTS, MAX_S, MIN_S, MIN_VIDEO_S, Slot, free_band, slots

SIDES = ("auto", "left", "right")
MARGIN_H = 0.02  # the slot's safety margin, a share of the frame height (``rushes.endscreen.slots``)


def _native_side(layout: str) -> str:
    """Side of the video element in the template as `rushes.endscreen` draws it (``video+subscribe``: right)."""
    return "right" if layout == "video+subscribe" else "both"


def mirrored(ss: list[Slot], width: int) -> list[Slot]:
    """``ss`` mirrored left to right on a frame ``width`` pixels wide."""
    return [Slot(s.kind, float(width) - s.x - s.w, s.y, s.w, s.h) for s in ss]


def placed(layout: str, side: str, width: int, height: int) -> list[Slot]:
    """The slots of ``layout`` with the video element on ``side`` (``left`` / ``right``)."""
    ss = slots(layout, width, height)
    native = _native_side(layout)
    return mirrored(ss, width) if native in ("left", "right") and side in ("left", "right") and side != native else ss


def face_cover(ss: list[Slot], faces: list[tuple], width: int, height: int) -> float:
    """Share of the face area (summed over ``faces``) that lies under the slots."""
    total = 0.0
    for f in faces:
        fx0, fy0, fx1, fy1 = f[0] * width, f[1] * height, (f[0] + f[2]) * width, (f[1] + f[3]) * height
        for s in ss:
            a0, b0, a1, b1 = s.box()
            total += max(0.0, min(fx1, a1) - max(fx0, a0)) * max(0.0, min(fy1, b1) - max(fy0, b0))
    area = sum(max(0.0, f[2] * width) * max(0.0, f[3] * height) for f in faces)
    return total / area if area > 0 else 0.0


def choose(layout: str, side: str, faces: list[tuple], width: int, height: int) -> tuple[str, list[Slot], float]:
    """``(side used, slots, share of the face under them)`` for ``layout``; ``side = auto`` picks the clearer side."""
    if layout not in LAYOUTS:
        raise ValueError(f"end-screen layout must be one of {LAYOUTS}, got {layout!r}")
    if side not in SIDES:
        raise ValueError(f"end-screen side must be one of {SIDES}, got {side!r}")
    native = _native_side(layout)
    if native == "both":
        ss = placed(layout, native, width, height)
        return native, ss, face_cover(ss, faces, width, height)
    options = [native, "left" if native == "right" else "right"] if side == "auto" else [side]
    best = min(
        ((s, placed(layout, s, width, height)) for s in options),
        key=lambda o: face_cover(o[1], faces, width, height),  # min keeps the first (native) side on a tie
    )
    return best[0], best[1], face_cover(best[1], faces, width, height)


def band(layout: str, width: int, height: int) -> tuple[float, float, float, float]:
    """The sign-off line's area ``(x, y, w, h)`` normalised: the band above every slot (`rushes.endscreen.free_band`;
    mirroring keeps its height, it spans the frame)."""
    x0, y0, x1, y1 = free_band(layout, width, height)
    return (x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height)


def norm(s: Slot, width: int, height: int) -> dict:
    """A slot as ``{kind, x, y, w, h}`` normalised to the frame (6 decimals)."""
    return {
        "kind": s.kind,
        "x": round(s.x / width, 6),
        "y": round(s.y / height, 6),
        "w": round(s.w / width, 6),
        "h": round(s.h / height, 6),
    }


def studio_elements(ss: list[dict], width: int, height: int) -> list[dict]:
    """YouTube Studio elements from normalised slots: the element's own box (the slot less its margin), as
    percentages of the frame (``left``, ``top``, ``width``, ``height``), videos first, left to right."""
    my = MARGIN_H
    mx = MARGIN_H * height / width  # the same margin in pixels, as a share of the frame's width
    return [
        {
            "type": s["kind"],
            "left_pct": round(100 * (s["x"] + mx), 2),
            "top_pct": round(100 * (s["y"] + my), 2),
            "width_pct": round(100 * (s["w"] - 2 * mx), 2),
            "height_pct": round(100 * (s["h"] - 2 * my), 2),
        }
        for s in sorted(ss, key=lambda s: (s["kind"] != "video", s["x"]))
    ]


def checklist(block: dict | None) -> list[str]:
    """Upload-checklist lines for ``out/meta.json`` ``end_screen`` (empty without one)."""
    if not block:
        return []
    lines = [
        f"End screen ({block['layout']}): add these elements in YouTube Studio > Editor > End screen, from "
        f"{block['start_s']:.2f}s to {block['end_s']:.2f}s ({block['duration_s']:.1f}s; the API cannot set them):"
    ]
    for e in block.get("elements") or []:
        what = "Video or playlist" if e["type"] == "video" else "Subscribe"
        lines.append(
            f"  - {what}: left {e['left_pct']}%, top {e['top_pct']}%, width {e['width_pct']}%, height {e['height_pct']}%"
        )
    if block.get("ends_before_video_end_s"):
        lines.append(f"  note: it ends {block['ends_before_video_end_s']:.2f}s before the video does (an outro follows)")
    return lines


__all__ = ["MAX_S", "MIN_S", "MIN_VIDEO_S", "SIDES", "band", "checklist", "choose", "face_cover", "mirrored", "norm"]
