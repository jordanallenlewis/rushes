"""Screen-recording inserts: a focus push that makes the UI that matters read on a phone, and a small 3D entry.

A B-roll insert can carry a **focus track**: where in the clip the viewer should look, as boxes in clip pixels. It
comes from the insert's ``focus = [x, y, w, h]`` in the profile (one box for the whole clip) or from a sidecar file
next to the clip, ``<clip stem>.focus.json`` (or ``<clip file>.focus.json``): a list of ``{t, x, y, w, h}`` (``t`` in
clip seconds; each box holds until the next one; ``w = 0`` or ``h = 0`` asks for the whole picture). The profile's box
wins over a sidecar.

``plan`` turns the boxes the span shows into camera moves for the moves stage's renderer (``rushes.render.camera``:
sub-pixel ``perspective`` crop, the same path as the still push-in). Each box is pushed in on until it fills
``broll.focus_fill`` of the frame on its binding axis (at most ``broll.focus_max_scale``), centred in the part of the
frame above the caption band, so the box never sits under the captions. The crop never leaves the clip's picture (no
pad or blur fill comes into view). Every move eases in and out (it starts and ends at rest) and is slow enough that
neither the pan nor the zoom passes ``broll.focus_speed`` (frame widths, or natural-log scale, per second) on any
frame. A box that cannot be reached at rest before the span ends is left out with a reason.

qa's ``broll_focus_legible`` gate reads the settled states: a focus box narrower than ``broll.focus_min_phone_px`` on
a ``PHONE_W`` (390) pixel wide phone fails, and so does one left under the caption band.

``screen_entry`` is the optional 3D entry of an insert (``broll.screen`` or the insert's ``screen``): ``tilt``, the
recording plane rotated up to ``broll.screen_max_tilt_deg`` about its vertical axis, eased flat; ``fan``, the window's
top strip (its chrome) and the content as two planes apart in depth that settle into one. Both play over a soft
backdrop (the picture itself, blurred and dimmed), so no black corner shows, and only for the entry's frames: every
later frame is the flat picture, untouched. ``flat`` (the default) adds nothing.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from . import display_times
from .cache import read_text_shared
from .media import cfr_filter
from .render.camera import IDENTITY, Seg, clamp_centre, ease, sample, zoom_box

PHONE_W = 390  # px: the width a 16:9 master plays at on a phone held upright
FOCUS_FILL = 0.7  # broll.focus_fill default
FOCUS_MAX_SCALE = 3.0  # broll.focus_max_scale default
FOCUS_SPEED = 0.8  # broll.focus_speed default: frame widths (pan) or ln-scale (zoom) per second, peak
FOCUS_MIN_PHONE_PX = 180  # broll.focus_min_phone_px default: about half the phone's width
MIN_MOVE_S = 0.5  # a focus move never takes less than this
BAND_GAP = 0.012  # clearance kept between a focus box and the caption band (as caption_band.GAP)
SCREENS = ("flat", "tilt", "fan")
MAX_TILT_DEG = 8.0  # broll.screen_max_tilt_deg default (the issue's ceiling is 12)
ENTRY_S = 0.6  # a tilt entry eases flat over this long
FAN_FRAMES = (12, 20)  # a fan settles over 12-20 frames (about 0.55 s)
FAN_CHROME = 0.08  # the top share of the picture that is the window chrome plane
TILT_DEPTH = 2.0  # camera distance in frame widths for the tilt's perspective
ENTRY_SCALE = 0.9  # the plane starts this size over its backdrop and grows to the full frame
PAD = 2  # transparent px around a plane, so the perspective resampler fills outside it with nothing


# ------------------------------------------------------------------------------------------------ the focus track


def sidecar(clip: str | Path) -> Path | None:
    """The focus sidecar of a clip, when there is one: ``<stem>.focus.json``, else ``<name>.focus.json``."""
    p = Path(display_times.original(clip))
    for f in (p.with_suffix(".focus.json"), p.with_name(p.name + ".focus.json")):
        if f.is_file():
            return f
    return None


def _box(v, where: str) -> list[float]:  # noqa: ANN001
    try:
        b = [float(x) for x in v]
    except (TypeError, ValueError):
        raise ValueError(f"{where}: a focus box is [x, y, w, h] in clip pixels, got {v!r}") from None
    if len(b) != 4 or min(b) < 0 or not all(math.isfinite(x) for x in b):
        raise ValueError(f"{where}: a focus box is four numbers >= 0 [x, y, w, h] in clip pixels, got {v!r}")
    return b


def track(static, clip: str | Path) -> tuple[list[dict], str | None]:  # noqa: ANN001
    """``([{t, box}], source)`` for an insert: its profile ``focus`` box from clip second 0, else its sidecar's
    entries sorted by ``t``, else ``([], None)``. Raises ``ValueError`` naming the file or key on a malformed box."""
    if static:
        return [{"t": 0.0, "box": _box(static, "broll.inserts.<name>.focus")}], "profile"
    f = sidecar(clip)
    if f is None:
        return [], None
    try:
        raw = json.loads(read_text_shared(f))
    except (OSError, ValueError) as e:
        raise ValueError(f"{f.name}: not readable JSON ({e})") from None
    rows = raw.get("focus") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        raise ValueError(f'{f.name}: expected a list of {{t, x, y, w, h}} (or {{"focus": [...]}})')
    out = []
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or "t" not in r:
            raise ValueError(f"{f.name}: entry {i} needs t, x, y, w, h")
        t = float(r["t"])
        if t < 0 or not math.isfinite(t):
            raise ValueError(f"{f.name}: entry {i} has t {r['t']!r} (clip seconds, >= 0)")
        out.append({"t": t, "box": _box([r.get(k) for k in "xywh"], f"{f.name} entry {i}")})
    return sorted(out, key=lambda e: e["t"]), f.name


# ------------------------------------------------------------------------------------------------ clip -> master frame


def content_box(src: tuple[int, int], crop: list | None, fit: str, out: tuple[int, int]) -> tuple[float, ...]:
    """Where the clip's picture lands in the master frame, normalised ``(x, y, w, h)``, after the broll crop to its
    picture (``crop``, normalised to the clip) and the fit (``crop`` fills and cuts, any other fit lays it inside)."""
    cx, cy, cw, ch = crop or (0.0, 0.0, 1.0, 1.0)
    pw, ph = max(1.0, src[0] * cw), max(1.0, src[1] * ch)
    W, H = out
    k = max(W / pw, H / ph) if fit == "crop" else min(W / pw, H / ph)
    w, h = pw * k / W, ph * k / H
    return ((1 - w) / 2, (1 - h) / 2, w, h)


def to_frame(box_px: list[float], src: tuple[int, int], crop: list | None, fit: str, out: tuple[int, int]) -> list[float]:
    """A focus box in clip pixels as a box normalised to the master frame (before any move)."""
    cx, cy, cw, ch = crop or (0.0, 0.0, 1.0, 1.0)
    ex, ey, ew, eh = content_box(src, crop, fit, out)
    x, y, w, h = box_px
    u0, v0 = (x / src[0] - cx) / cw, (y / src[1] - cy) / ch  # 0..1 over the cropped picture
    return [ex + u0 * ew, ey + v0 * eh, w / src[0] / cw * ew, h / src[1] / ch * eh]


def clip_frame_at(sp: dict, k: int, clip_frames: int) -> float:
    """The clip frame (at the output rate) that output frame ``k`` of span ``sp`` shows, as the broll clip filter
    plays it: from ``clip_f0``, slowed by ``speed``, held on the window's last frame, or looped."""
    s0 = int(sp.get("clip_f0") or 0)
    L = max(1, min(int(clip_frames), int(sp.get("clip_f1") or clip_frames)))
    c = s0 + k * float(sp.get("speed") or 1.0)
    if sp.get("overrun") == "loop" and c >= L:
        return float((c - s0) % L if s0 else c % L)
    return float(min(c, L - 1))


# ------------------------------------------------------------------------------------------------ the push


def usable_rows(band: tuple[float, float, float, float] | None) -> tuple[float, float]:
    """The rows ``(top, bottom)``, normalised, a focus box may sit in: the frame clear of the caption band."""
    if band is None:
        return 0.0, 1.0
    _, by, _, bh = band
    above, below = (0.0, by - BAND_GAP), (by + bh + BAND_GAP, 1.0)
    return above if above[1] - above[0] >= below[1] - below[0] else below


def _place(box: list[float], s: float, content: tuple[float, ...], rows: tuple[float, float]) -> tuple[float, float, float]:
    """``(s, cx, cy)`` for scale ``s``: the box's centre at the middle of the usable rows, the crop kept inside the
    clip's picture (centred on it on an axis where the picture is narrower than the crop) and the frame."""
    bx, by, bw, bh = box
    w = 1.0 / s
    want = ((bx + bw / 2) - 0.5 * w, (by + bh / 2) - (rows[0] + rows[1]) / 2 * w)
    xy = []
    for v, lo, size in ((want[0], content[0], content[2]), (want[1], content[1], content[3])):
        a, b = max(0.0, lo), min(1.0, lo + size)
        v = min(b - w, max(a, v)) if b - a >= w else (a + b) / 2 - w / 2
        xy.append(min(1.0 - w, max(0.0, v)))
    c = clamp_centre((xy[0] + w / 2, xy[1] + w / 2), s)
    return s, c[0], c[1]


def shown_box(box: list[float], state: tuple[float, float, float]) -> list[float]:
    """The box as the frame shows it under ``state`` (``(s, cx, cy)``), clipped to the frame."""
    x, y, w, h = zoom_box(box, *state)
    x0, y0, x1, y1 = max(0.0, x), max(0.0, y), min(1.0, x + w), min(1.0, y + h)
    return [round(x0, 4), round(y0, 4), round(max(0.0, x1 - x0), 4), round(max(0.0, y1 - y0), 4)]


def clear_of_rows(box: list[float], state: tuple[float, float, float], rows: tuple[float, float]) -> bool:
    _, y, _, h = zoom_box(box, *state)
    return y >= rows[0] - 1e-6 and y + h <= rows[1] + 1e-6


def target(
    box: list[float], content: tuple[float, ...], rows: tuple[float, float], fill: float, max_scale: float
) -> tuple[tuple[float, float, float], bool]:
    """The settled state for one box: the scale that makes it fill ``fill`` of the frame on its binding axis (the
    usable rows on the vertical one), at least 1 and at most ``max_scale``, placed by ``_place``; when the clip's edge
    keeps the box from the middle of the rows and it would sit in the caption band, the push goes on (while it still
    fits the rows) until it clears. Returns the state and whether the box ends clear of the band."""
    bx, by, bw, bh = box
    room = rows[1] - rows[0]
    s = max(1.0, min(max_scale, fill / max(bw, 1e-6), fill * room / max(bh, 1e-6)))
    st = _place(box, s, content, rows)
    while not clear_of_rows(box, st, rows):
        s2 = s * 1.02
        if s2 > max_scale or bh * s2 > room or bw * s2 > 1.0:
            return st, False
        s = s2
        st = _place(box, s, content, rows)
    return st, True


def _peak(seg: Seg, fps: float) -> float:
    """The fastest frame-to-frame change of ``seg`` as rendered: pan in frame widths per second (the crop centre's
    step times the scale) or zoom in natural-log scale per second, whichever is larger."""
    n = seg.f1
    sc, cx, cy = sample([seg], n)
    best = 0.0
    for f in range(max(seg.f0 + 1, 1), n):
        pan = math.hypot(cx[f] - cx[f - 1], cy[f] - cy[f - 1]) * max(sc[f], sc[f - 1])
        zoom = abs(math.log(sc[f] / sc[f - 1]))
        best = max(best, pan, zoom)
    return best * fps


def _move(a: tuple, b: tuple, f0: int, fps: float, speed: float) -> Seg:
    """An ease-in-out move from state ``a`` to ``b`` starting at ``f0``, long enough to stay under ``speed``."""
    frames = max(2, math.ceil(MIN_MOVE_S * fps))
    while True:
        seg = Seg(f0, f0 + frames, a[0], b[0], (a[1], a[2]), (b[1], b[2]), "ease-in-out")
        peak = _peak(seg, fps)
        if peak <= speed * 1.0001:
            return seg
        frames = max(frames + 1, math.ceil(frames * peak / speed))


def _mix(a: tuple, b: tuple, u: float) -> tuple[float, float, float]:
    """Part way (``u``) from state ``a`` to ``b``: the scale in log space, the centre by the crop-width share (as
    ``Seg.at`` moves it), so the in-between crop stays inside both."""
    s = math.exp(math.log(a[0]) + (math.log(b[0]) - math.log(a[0])) * u)
    d = 1 / a[0] - 1 / b[0]
    v = u if abs(d) < 1e-12 else (1 / a[0] - 1 / s) / d
    return s, a[1] + (b[1] - a[1]) * v, a[2] + (b[2] - a[2]) * v


def _same(a: tuple, b: tuple) -> bool:
    return abs(a[0] - b[0]) < 2e-3 and abs(a[1] - b[1]) < 1e-3 and abs(a[2] - b[2]) < 1e-3


def plan(
    entries: list[dict],
    sp: dict,
    clip_frames: int,
    fps: float,
    content: tuple[float, ...],
    band: tuple[float, float, float, float] | None,
    cfg: dict,
    src: tuple[int, int],
    crop: list | None,
    fit: str,
    out: tuple[int, int],
) -> dict | None:
    """The focus moves of one span (``rushes.render.camera`` move dicts, frames relative to the span) and what each
    box settles at, or None when the span shows no box. ``entries``: ``track``'s ``[{t, box}]`` (clip pixels)."""
    if not entries:
        return None
    n = int(sp["f1"]) - int(sp["f0"])
    fill = float(cfg.get("focus_fill") or FOCUS_FILL)
    max_scale = float(cfg.get("focus_max_scale") or FOCUS_MAX_SCALE)
    speed = float(cfg.get("focus_speed") or FOCUS_SPEED)
    rows = usable_rows(band)
    # which box is active on each output frame (the last entry at or before the clip time it shows)
    times = [e["t"] for e in entries]
    targets: list[tuple[int, int | None]] = []
    for k in range(n):
        t = clip_frame_at(sp, k, clip_frames) / fps
        i = max((j for j, tj in enumerate(times) if tj <= t + 1e-6), default=None)
        if not targets or targets[-1][1] != i:
            targets.append((k, i))
    moves: list[dict] = []
    settled: list[dict] = []
    left_out: list[dict] = []
    cur, at = IDENTITY, 0

    def hold(until: int) -> None:
        if until > at and cur[0] > 1.0 + 1e-9:
            moves.append(_as_move(Seg(at, until, cur[0], cur[0], cur[1:], cur[1:], "linear")))

    for k, i in targets:
        box_px = entries[i]["box"] if i is not None else None
        whole = box_px is None or box_px[2] <= 0 or box_px[3] <= 0
        box = None if whole else to_frame(box_px, src, crop, fit, out)
        want, clear = (IDENTITY, True) if box is None else target(box, content, rows, fill, max_scale)
        start = max(k, at)
        row = {"t": None if i is None else entries[i]["t"], "frame": k}
        if _same(cur, want):
            if box is not None:
                settled.append(_settled(row, box, cur, rows, clear, start))
            continue
        if start >= n - 1:
            left_out.append(row | {"reason": "the span ends before this box shows"})
            continue
        seg = _move(cur, want, start, fps, speed)
        if seg.f1 > n:
            if moves or i is None:
                left_out.append(row | {"reason": "the move cannot finish at rest before the span ends"})
                continue
            # the first push: go as far toward the box as the span allows, at the speed limit, ending at rest
            lo, hi = 0.0, 1.0
            for _ in range(20):
                mid = (lo + hi) / 2
                if _move(cur, _mix(cur, want, mid), start, fps, speed).f1 <= n:
                    lo = mid
                else:
                    hi = mid
            want = _mix(cur, want, lo)
            seg = _move(cur, want, start, fps, speed)
            row["partial"] = round(lo, 3)
            clear = clear_of_rows(box, want, rows)
            if lo < 1e-3:
                left_out.append(row | {"reason": "the span is too short for any push"})
                continue
        hold(start)
        moves.append(_as_move(seg))
        cur, at = want, seg.f1
        if box is not None:
            settled.append(_settled(row, box, cur, rows, clear, at))
    hold(n)
    if not settled and not moves:
        return {"moves": [], "settled": [], "left_out": left_out}
    return {
        "moves": moves,
        "settled": settled,
        "left_out": left_out,
        "fill": fill,
        "rows": [round(rows[0], 4), round(rows[1], 4)],
        "speed": speed,
    }


def _as_move(g: Seg) -> dict:
    r = lambda v: round(float(v), 6)  # noqa: E731
    return {
        "f0": g.f0,
        "f1": g.f1,
        "scale0": r(g.s0),
        "scale1": r(g.s1),
        "centre": [[r(g.c0[0]), r(g.c0[1])], [r(g.c1[0]), r(g.c1[1])]],
        "ease": g.ease,
    }


def _settled(row: dict, box: list[float], state: tuple, rows: tuple, clear: bool, at: int) -> dict:
    shown = shown_box(box, state)
    return row | {
        "at": at,
        "scale": round(state[0], 4),
        "box": shown,
        "phone_px": round(shown[2] * PHONE_W, 1),
        "clear_of_band": bool(clear and clear_of_rows(box, state, rows)),
    }


def illegible(spans: list[dict], min_px: float) -> list[dict]:
    """qa ``broll_focus_legible``: the settled focus boxes narrower than ``min_px`` on a ``PHONE_W`` wide phone, or
    left under the caption band (the clip's edge kept the push from lifting them clear)."""
    bad = []
    for s in spans:
        for row in ((s.get("picture") or {}).get("focus") or {}).get("settled") or []:
            small = float(row.get("phone_px") or 0.0) < min_px
            if small or not row.get("clear_of_band", True):
                bad.append(
                    {
                        "id": s.get("id"),
                        "insert": s.get("insert"),
                        "t": row.get("t"),
                        "phone_px": row.get("phone_px"),
                        "clear_of_band": bool(row.get("clear_of_band", True)),
                    }
                )
    return bad


# ------------------------------------------------------------------------------------------------ the 3D entry


def entry_frames(mode: str, fps: float, n: int) -> int:
    """How many frames a ``mode`` entry takes (never more than a third of the span; 0 for ``flat``)."""
    if mode == "tilt":
        k = round(ENTRY_S * fps)
    elif mode == "fan":
        k = min(FAN_FRAMES[1], max(FAN_FRAMES[0], round(0.55 * fps)))
    else:
        return 0
    return max(0, min(k, n // 3))


def tilt_corners(u: float, max_deg: float, w: float = 1.0, h: float = 1.0) -> list[tuple[float, float]]:
    """Where the plane's corners (top-left, top-right, bottom-left, bottom-right) land at entry progress ``u``
    (0..1) on a ``w`` x ``h`` canvas: rotated about the vertical centre line by ``max_deg`` eased to 0, seen from
    ``TILT_DEPTH`` frame widths, and grown from ``ENTRY_SCALE`` to full size. At ``u = 1`` (or 0 degrees and full
    size) the corners are the canvas corners."""
    e = ease("ease-in-out", u)
    th = math.radians(max_deg) * (1 - e)
    k = 1 - (1 - ENTRY_SCALE) * (1 - e)
    out = []
    for x, y in ((0, 0), (1, 0), (0, 1), (1, 1)):
        X, Z = (x - 0.5) * math.cos(th), (x - 0.5) * math.sin(th)
        p = TILT_DEPTH / (TILT_DEPTH + Z)
        out.append((w * (0.5 + k * X * p), h * (0.5 + k * (y - 0.5) * p)))
    return out


def _num(v: float) -> str:
    return f"{float(v):.9g}"


def _tilt_exprs(frames: int, max_deg: float, w: int, h: int) -> str:
    """perspective options (destination sense) that place the canvas corners as ``tilt_corners`` per frame."""
    u = f"clip((in-1)/{max(1, frames - 1)},0,1)"
    e = f"(0.5-0.5*cos(PI*{u}))"
    th = f"({_num(math.radians(max_deg))}*(1-{e}))"
    k = f"(1-{_num(1 - ENTRY_SCALE)}*(1-{e}))"
    parts = []
    for i, (x, y) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        p = f"({_num(TILT_DEPTH)}/({_num(TILT_DEPTH)}+{_num(x - 0.5)}*sin({th})))"
        parts.append(f"x{i}='{w}*(0.5+{k}*{_num(x - 0.5)}*cos({th})*{p})'")
        parts.append(f"y{i}='{h}*(0.5+{k}*{_num(y - 0.5)}*{p})'")
    return ":".join(parts)


def _plane_exprs(frames: int, k0: float, dy0: float, w: int, h: int) -> str:
    """perspective options (destination sense) that scale the canvas about its centre from ``k0`` to 1 and shift it
    by ``dy0`` of its height to 0, eased."""
    u = f"clip((in-1)/{max(1, frames - 1)},0,1)"
    e = f"(0.5-0.5*cos(PI*{u}))"
    k = f"(1-{_num(1 - k0)}*(1-{e}))"
    dy = f"({_num(dy0)}*(1-{e}))"
    parts = []
    for i, (x, y) in enumerate(((0, 0), (1, 0), (0, 1), (1, 1))):
        parts.append(f"x{i}='{w}*(0.5+{k}*{_num(x - 0.5)})'")
        parts.append(f"y{i}='{h}*(0.5+{k}*{_num(y - 0.5)}+{dy})'")
    return ":".join(parts)


def screen_entry(mode: str, n: int, fps: float, W: int, H: int, max_deg: float, src: str, dst: str) -> str:
    """Filtergraph from ``[src]`` to ``[dst]`` for a ``mode`` entry over the first frames of an ``n``-frame span, or
    ``""`` for none (``flat``, a 0-degree tilt, or a span too short): the graph is then exactly as without it.
    Only the entry frames are composited; the rest pass through untouched and are joined back frame-exactly."""
    E = entry_frames(mode, fps, n)
    if E < 2 or (mode == "tilt" and max_deg <= 0):
        return ""
    cw, ch = W + 2 * PAD, H + 2 * PAD
    plane = f"format=yuva420p,pad={cw}:{ch}:{PAD}:{PAD}:color=black@0"
    back = f"crop={W}:{H}:{PAD}:{PAD}"
    g = [
        f"[{src}]split[se_a][se_b]",
        f"[se_a]trim=end_frame={E},setpts=PTS-STARTPTS,split[se_p][se_q]",
        f"[se_b]trim=start_frame={E},setpts=PTS-STARTPTS[se_rest]",
        "[se_q]boxblur=20:2,eq=brightness=-0.08[se_bg]",
    ]
    persp = ":interpolation=cubic:sense=destination:eval=frame"
    if mode == "tilt":
        g.append(f"[se_p]{plane},perspective={_tilt_exprs(E, max_deg, cw, ch)}{persp},{back}[se_fg]")
        g.append("[se_bg][se_fg]overlay=0:0:format=auto,format=yuv420p[se_in]")
    else:  # fan: the content plane deeper, the chrome strip in front and lifted; both settle into the flat picture
        hc = max(2, round(H * FAN_CHROME / 2) * 2)
        g.append("[se_p]split[se_c][se_t]")
        g.append(
            f"[se_c]crop={W}:{H - hc}:0:{hc},format=yuva420p,pad={cw}:{ch}:{PAD}:{PAD + hc}:color=black@0,"
            f"perspective={_plane_exprs(E, ENTRY_SCALE, 0.0, cw, ch)}{persp},{back}[se_body]"
        )
        g.append(
            f"[se_t]crop={W}:{hc}:0:0,format=yuva420p,pad={cw}:{ch}:{PAD}:{PAD}:color=black@0,"
            f"perspective={_plane_exprs(E, 0.96, -0.04, cw, ch)}{persp},{back}[se_top]"
        )
        g.append("[se_bg][se_body]overlay=0:0:format=auto[se_m];[se_m][se_top]overlay=0:0:format=auto,format=yuv420p[se_in]")
    g.append(f"[se_in][se_rest]concat=n=2:v=1:a=0,{cfr_filter(fps)}[{dst}]")  # one frame per output frame again
    return ";".join(g)


def segments(moves: list[dict]) -> list[Seg]:
    """The renderer's segments of ``plan``'s moves."""
    return [
        Seg(
            int(m["f0"]),
            int(m["f1"]),
            float(m["scale0"]),
            float(m["scale1"]),
            tuple(m["centre"][0]),
            tuple(m["centre"][1]),
            m["ease"],
        )
        for m in moves
    ]
