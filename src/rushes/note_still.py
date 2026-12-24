"""A still of the frame a note was drawn on (#601), with its shape drawn on it, for whoever applies the note.

``rushes feedback apply`` lists the notes the phrasebook does not settle for the agent (``for_agent.notes``); a note
with a ``mark`` gets ``still``: ``work/notes/<hash>.png`` in the run, the frame of the version it was drawn on
(``out/master.mp4`` or ``work/draft/draft.mp4``) at its time, the shape in the frame's own fractions.
"""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

from PIL import Image, ImageDraw

from .serve.media import frame_png
from .util import jload, put_in_place

HEIGHT = 540  # px: enough to read the frame, small enough for a prompt
COLOUR = (255, 0, 0)
DIR = "work/notes"
VIDEO = {"master": "out/master.mp4", "draft": "work/draft/draft.mp4"}


def draw(png: bytes, mark: dict) -> bytes:
    """``png`` with ``mark`` (a circle, box or arrow in fractions of the frame) drawn on it, as PNG."""
    im = Image.open(io.BytesIO(png)).convert("RGB")
    w, h = im.size
    d = ImageDraw.Draw(im)
    lw = max(2, round(h / 120))
    x0, y0, x1, y1 = (float(mark[k]) for k in ("x0", "y0", "x1", "y1"))
    p0, p1 = (x0 * (w - 1), y0 * (h - 1)), (x1 * (w - 1), y1 * (h - 1))
    if mark["shape"] == "arrow":
        d.line([p0, p1], fill=COLOUR, width=lw)
        vx, vy = p0[0] - p1[0], p0[1] - p1[1]
        n = max(1e-6, (vx * vx + vy * vy) ** 0.5)
        k = max(6.0, h * 0.04)
        ux, uy = vx / n * k, vy / n * k
        d.polygon(
            [p1, (p1[0] + ux - uy * 0.5, p1[1] + uy + ux * 0.5), (p1[0] + ux + uy * 0.5, p1[1] + uy - ux * 0.5)], fill=COLOUR
        )
    else:
        box = [min(p0[0], p1[0]), min(p0[1], p1[1]), max(p0[0], p1[0]), max(p0[1], p1[1])]
        (d.ellipse if mark["shape"] == "circle" else d.rectangle)(box, outline=COLOUR, width=lw)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def _offset(run: Path) -> float:
    """Seconds the master (or draft) carries in front of the edit (a held lead-in or an intro)."""
    from .timeline import master_offset_s  # noqa: PLC0415

    ep, mj = run / "work" / "edl.json", run / "out" / "master.json"
    if not ep.exists():
        return 0.0
    return master_offset_s(jload(ep), jload(mj) if mj.exists() else None)


def write(run: Path, left: list[dict]) -> list[str]:
    """Write the still of every marked note in ``left`` and name it there (``still``, run-relative). Returns the
    warnings for marks whose picture is not there."""
    warns: list[str] = []
    marked = [n for n in left if n.get("mark")]
    if not marked:
        return warns
    off = _offset(run)
    for n in marked:
        m = n["mark"]
        version = "draft" if m.get("version") == "draft" else "master"
        video = run / VIDEO[version]
        if not video.is_file():
            warns.append(f"note at {float(n['t']):g} s: no {version} video ({VIDEO[version]}), so no still of its mark")
            continue
        key = json.dumps({"t": n["t"], "text": n["text"], "mark": m}, sort_keys=True)
        rel = f"{DIR}/{hashlib.sha256(key.encode()).hexdigest()[:16]}.png"
        dst = run / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            png = draw(frame_png(video, float(n["t"]) + off, HEIGHT), m)
        except Exception as e:  # noqa: BLE001 - a still is help for the agent; the apply itself stands
            warns.append(f"note at {float(n['t']):g} s: no still of its mark ({e})")
            continue
        tmp = dst.with_suffix(".part")
        tmp.write_bytes(png)
        put_in_place(tmp, dst)
        n["still"] = rel
    return warns
