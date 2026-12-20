"""Where things go in a 9:16 Short: the platform safe zones, the caption band and the long-form overlays re-placed.

Long-form overlays (camera card, lower thirds, callouts) are placed for 16:9. A face-centred 9:16 crop would cut most of
them in half or drop them, so the Short lays each one out again instead of cropping or shrinking it:

- **Text cards** (graphics that record ``text_px``): drawn at the master's size in pixels at the Short's width (a 30 px
  line stays 30 px), never below ``min_text_px`` x ``W / 1080``; a card that cannot stay that readable inside the safe
  width, or has no room that big clear of the face, is left out with the reason rather than shown unreadable. They keep
  their side and sit in the free zone nearest their own band (top or bottom half of the master).
- **Full-frame inserts** (B-roll, a screen): fill the width in their own zone, the largest free stretch between the top
  safe zone and the captions that is clear of the face and of what else shows. They never cover the face. A text card
  shown with an insert that has no room beside it sits in a free corner of the insert (``host``) when it covers at
  most ``HOST_MAX`` of it.
- **The presenter cut-out** (camera card) is left out: the Short's own picture already is the presenter, face-centred.
  Without a face track it is re-placed like any other small overlay.
- **Anything else** (a picture, a callout without text): scaled like the picture, capped at ``OVERLAY_MAX_W`` of the safe
  width, in the free zone nearest its own band.

Everything stays clear of the captions, the platform zones and the face, and overlays shown together never overlap (a
card on its own insert excepted).

All in pixels of the Short. Pure functions; the render composites at these boxes.
"""

from __future__ import annotations

CAMERA_MAX_W = 0.45  # share of the Short's width a re-placed camera card may take
OVERLAY_MAX_W = 0.8  # share of the safe width any other re-placed overlay may take
GAP = 16  # px between stacked overlays and above the caption band
DESCENT = 0.3  # of the font size: descenders, outline and shadow reach below the block's bottom
MIN_H = 40  # px: the least a re-placed overlay may be tall
HOST_MAX = 0.45  # share of an insert's area a text card on it may cover
INSERT_MIN_W = 0.5  # share of the width an insert must reach, else it is left out rather than shown as a stamp
REF_W, REF_H = 1080, 1920  # platform safe zones are stated at this size


def safe_box(W: int, H: int, platforms: list[dict], margin: float = 0.05) -> tuple[int, int, int, int]:
    """``(x0, y0, x1, y1)`` in pixels clear of every vertical (9:16) platform's UI: ``safe_bottom_px``,
    ``safe_right_px`` and ``safe_top_px`` (stated at 1080x1920, scaled to ``W x H``), and ``margin`` of the width on
    every side."""
    m = round(margin * W)
    bottom = right = top = 0.0
    for p in platforms:
        if p.get("aspect") != "9:16":
            continue
        bottom = max(bottom, float(p.get("safe_bottom_px") or 0) * H / REF_H)
        right = max(right, float(p.get("safe_right_px") or 0) * W / REF_W)
        top = max(top, float(p.get("safe_top_px") or 0) * H / REF_H)
    return m, max(m, round(top)), W - max(m, round(right)), H - max(m, round(bottom))


def caption_band(safe: tuple[int, int, int, int], W: int, H: int, size: float, lines: int) -> dict:
    """The caption block: ``baseline`` (bottom, a share of H, for ASS ``\\an2``) far enough above the safe box's
    bottom that descenders, outline and shadow stay out of the zone, ``top`` (px, the block's top with a little line
    spacing), ``cx`` (px, the centre of the safe width) and ``max_w`` (px)."""
    x0, y0, x1, y1 = safe
    fs = H * size
    base = y1 - DESCENT * fs
    top = round(base - lines * fs * 1.25)
    return {"baseline": base / H, "top": max(y0, top), "cx": (x0 + x1) // 2, "max_w": x1 - x0, "font_px": round(fs)}


def _up(v: float) -> int:
    return -(-int(v) // 2) * 2


def _down(v: float) -> int:
    return int(v) // 2 * 2


def _even(v: float) -> int:
    return max(2, int(v) // 2 * 2)


def _subtract(segs: list[tuple[float, float]], lo: float, hi: float) -> list[tuple[float, float]]:
    out = []
    for a, b in segs:
        if hi <= a or lo >= b:
            out.append((a, b))
            continue
        if lo > a:
            out.append((a, lo))
        if hi < b:
            out.append((hi, b))
    return out


def place_overlays(
    overlays: list[dict],
    master: tuple[int, int],
    W: int,
    H: int,
    safe: tuple[int, int, int, int],
    band_top: int,
    avoid: tuple[int, int] | None = None,
    min_text_px: float = 30.0,
) -> list[dict]:
    """Each long-form overlay (``box`` normalised to the master, ``out0``/``out1``, ``kind``, ``text_px`` for a text card)
    laid out again in the Short: the input dicts plus ``px`` ``(x, y, w, h)``, in input order. An overlay that has no
    room left, or that could not stay readable, gets ``px`` None and ``skipped`` (why). Text cards also carry
    ``short_text_px`` (their text size in the Short's pixels); a card that sits on its insert has ``host``.

    ``avoid`` is the face's vertical extent ``(top, bottom)`` in px: nothing is placed over it. ``min_text_px`` is held
    at 1080 px of width (a phone's width), so a card's smallest text is at least ``min_text_px x W / 1080``."""
    MW, MH = master
    x0, y0, x1, y1 = safe
    sw = x1 - x0
    floor = min(band_top - GAP, y1)
    text_floor = min_text_px * W / 1080
    placed: dict[int, dict] = {}

    def free(t0: float, t1: float) -> list[tuple[float, float]]:
        """The vertical stretches between the top safe zone and the captions clear of the face and of every overlay that
        shows meanwhile (a hosted card is inside its insert, which is already taken out)."""
        segs = [(float(y0), float(floor))]
        if avoid:
            segs = _subtract(segs, avoid[0] - GAP, avoid[1] + GAP)
        for p in placed.values():
            if p["px"] is None or p.get("host") or not (p["out0"] < t1 and t0 < p["out1"]):
                continue
            _, py, _, ph = p["px"]
            segs = _subtract(segs, py - GAP, py + ph + GAP)
        return [(a, b) for a, b in segs if b - a >= 2]

    def order(segs: list[tuple[float, float]], top: bool) -> list[tuple[float, float]]:
        return sorted(segs, key=lambda s: s[0] if top else -s[1])

    def skip(i: int, o: dict, why: str) -> None:
        placed[i] = {**o, "px": None, "skipped": why}

    def seat(i: int, o: dict, w: float, h: float, top: bool, seg: tuple[float, float], left: bool, **extra) -> None:  # noqa: ANN003
        w, h = min(_even(w), sw // 2 * 2), _even(h)
        # even coordinates, rounded inward: 4:2:0 overlays land on even pixels (an odd y would move up a row)
        x = _up(x0) if left else _down(x1 - w)
        y = _up(seg[0]) if top else _down(seg[1] - h)
        y = min(max(y, _up(y0)), _down(floor - h))
        placed[i] = {**o, "px": (int(x), int(y), int(w), int(h)), **extra}

    def inside_all(hosts: list[dict], xy: tuple[int, int], w: int, h: int) -> bool:
        """Inside every insert that shows while the card does (inserts may follow one another)."""
        return all(_inside((*xy, w, h), p["px"]) for p in hosts)

    def clear(xy: tuple[int, int], w: int, h: int, t0: float, t1: float) -> bool:
        """No other card already sits there meanwhile: two cards can share one insert."""
        x, y = xy
        return not any(
            p["px"]
            and not p.get("insert")
            and p["out0"] < t1
            and t0 < p["out1"]
            and x < p["px"][0] + p["px"][2] + GAP
            and p["px"][0] < x + w + GAP
            and y < p["px"][1] + p["px"][3] + GAP
            and p["px"][1] < y + h + GAP
            for p in placed.values()
        )

    def is_insert(o: dict) -> bool:
        b = o.get("box") or {}
        return o.get("text_px") is None and float(b.get("w", 1)) >= 0.98 and float(b.get("h", 1)) >= 0.98

    work = sorted(
        range(len(overlays)),
        key=lambda i: (not is_insert(overlays[i]), int(overlays[i].get("z", 0) or 0), float(overlays[i].get("out0", 0)), i),
    )
    for i in work:
        o = overlays[i]
        b = o.get("box") or {"x": 0, "y": 0, "w": 1, "h": 1}
        bx, by, bw0, bh0 = (float(b[k]) for k in ("x", "y", "w", "h"))
        t0, t1 = float(o.get("out0", 0)), float(o.get("out1", 0))
        left = bx + bw0 / 2 < 0.5
        top = by + bh0 / 2 < 0.5
        kind = str(o.get("kind"))
        pw, ph_ = bw0 * MW, bh0 * MH  # the card as drawn in the master, px
        if kind == "camera" and avoid:
            skip(i, o, "the presenter is already on screen (the Short's picture is the face-centred crop)")
            continue
        if is_insert(o):  # a full-frame insert: the width in its own zone, never over the face
            segs = free(t0, t1)
            if not segs:
                skip(i, o, "no room for an insert clear of the face and the captions")
                continue
            lo, hi = max(segs, key=lambda s: s[1] - s[0])
            ratio = pw / ph_
            h = min(hi - lo, W / ratio)
            w = h * ratio
            if w < INSERT_MIN_W * W:
                skip(i, o, "the zone clear of the face is too small to show the insert readably")
                continue
            w, h = min(_even(w), W // 2 * 2), _even(h)
            x = (W - w) // 2 // 2 * 2
            y = _up(lo + (hi - lo - h) / 2)
            placed[i] = {**o, "px": (int(x), int(y), int(w), int(h)), "insert": True}
            continue
        if o.get("text_px") is not None:  # a text card: its size in pixels at the Short's width, never below the floor
            tp = float(o["text_px"])
            s = min(W / MH, sw / pw)
            s_min = text_floor / tp
            if s < s_min - 1e-9:
                skip(i, o, f"too wide to stay readable in a {W} px frame (its text would be {tp * s:.0f} px)")
                continue
            for seg in order(free(t0, t1), top):
                s_seg = min(s, (seg[1] - seg[0]) / ph_)
                if s_seg >= s_min - 1e-9:
                    seat(i, o, pw * s_seg, ph_ * s_seg, top, seg, left, short_text_px=tp * s_seg)
                    break
            else:
                hosts = [  # an insert that shows for the card's whole time (it is inside it, so nothing else is under it)
                    p for p in placed.values() if p.get("insert") and p["px"] and p["out0"] <= t0 and t1 <= p["out1"]
                ]
                for h_ in hosts:
                    hx, hy, hw, hh = h_["px"]
                    w, h = _even(pw * s), _even(ph_ * s)
                    if not (w * h <= HOST_MAX * hw * hh and w <= min(hw, sw) - GAP and h <= hh - GAP):
                        continue
                    x = hx + GAP // 2 if left else hx + hw - w - GAP // 2
                    x = min(max(x, x0), x1 - w)  # the insert may reach past the safe width, the card stays inside it
                    corners = [hy + GAP // 2, hy + hh - h - GAP // 2]
                    spots = [(_up(x), _up(y)) for y in (corners if top else corners[::-1])]
                    spot = next((xy for xy in spots if inside_all(hosts, xy, w, h) and clear(xy, w, h, t0, t1)), None)
                    if spot:
                        px = (int(spot[0]), int(spot[1]), int(w), int(h))
                        placed[i] = {**o, "px": px, "host": h_["id"], "short_text_px": tp * s}
                        break
                else:
                    skip(i, o, "no room for it at a readable size clear of the face and the other overlays")
            continue
        # anything else: scaled like the picture, capped, in the free zone nearest its own band
        cap = CAMERA_MAX_W * W if kind == "camera" else OVERLAY_MAX_W * sw
        bw, bh = pw * H / MH, ph_ * H / MH
        f0 = min(1.0, cap / bw, sw / bw)
        for seg in order(free(t0, t1), top):
            f = min(f0, (seg[1] - seg[0]) / bh)
            if bh * f >= MIN_H:
                seat(i, o, bw * f, bh * f, top, seg, left)
                break
        else:
            skip(i, o, "no room in the Short while other overlays show")
    return [placed[i] for i in range(len(overlays))]


def _inside(a: tuple, b: tuple) -> bool:
    return b[0] <= a[0] and b[1] <= a[1] and a[0] + a[2] <= b[0] + b[2] and a[1] + a[3] <= b[1] + b[3]


def layout_gates(
    placed: list[dict], safe: tuple[int, int, int, int], band_top: int, avoid: tuple[int, int] | None
) -> tuple[dict, dict]:
    """The geometric checks a laid-out Short must pass, in the names of qa's overlay gates: ``overlay_captions`` (nothing
    reaches the caption band), ``overlay_face`` (nothing over the face), ``overlay_overlap`` (overlays shown together do
    not overlap, a card on its own insert excepted) and ``overlay_safe`` (inside the safe box; an insert is full-bleed
    sideways by design). Text size is qa's own ``overlay_text_gate`` (the stage runs it on ``short_text_px``)."""
    x0, y0, x1, y1 = safe
    shown = [p for p in placed if p.get("px") is not None]
    caps, face, over, unsafe = [], [], [], []
    for p in shown:
        x, y, w, h = p["px"]
        if y + h > band_top:
            caps.append(p["id"])
        if avoid and y < avoid[1] and y + h > avoid[0]:
            face.append(p["id"])
        if y < y0 or y + h > y1 or (not p.get("insert") and (x < x0 or x + w > x1)):
            unsafe.append(p["id"])
    for i, a in enumerate(shown):
        for b in shown[i + 1 :]:
            if not (a["out0"] < b["out1"] and b["out0"] < a["out1"]):
                continue
            ax, ay, aw, ah = a["px"]
            bx, by, bw, bh = b["px"]
            if (a.get("host") and b.get("insert") and _inside(a["px"], b["px"])) or (
                b.get("host") and a.get("insert") and _inside(b["px"], a["px"])
            ):
                continue  # a card on its insert
            if not (ay + ah <= by or by + bh <= ay or ax + aw <= bx or bx + bw <= ax):
                over.append({"a": a["id"], "b": b["id"]})
    g = {
        "overlay_captions": not caps,
        "overlay_face": not face,
        "overlay_overlap": not over,
        "overlay_safe": not unsafe,
    }
    return g, {"captions": caps, "face": face, "overlaps": over, "unsafe": unsafe}
