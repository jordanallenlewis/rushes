"""``graphics/cinetic``: an optional renderer for motion-graphic cards built on Cinetic Studio's type tools (#271).

[Cinetic](https://github.com/Leonxlnx/cinetic) (MIT, by Leonxlnx) is a motion-design toolkit for coding agents. Rushes
can install the reviewed scripts or use a personal copy. Only the drawing process imports the Python
tools (``kinetic.py`` + ``lettering.py``: HarfBuzz-shaped, optically centred lines whose word groups arrive in their
final slots) from that install at run time. Without it (or without ``skia-python`` / ``uharfbuzz``, the ``cinetic``
extra) the engine is ``unavailable`` with the fix below, and the graphics stage falls back to the built-in renderer.

Each card is a :class:`Brief` (eyebrow, title, subtitle, palette, duration, optional beat times) rendered by
:func:`render_brief` to a ProRes 4444 clip with alpha. Templates map onto briefs, so the same renderer serves the
graphics stage today and a release profile's openers and feature cards later. Plain end cards centre the closing
lines over a full-frame scrim. Only an explicit slot layout reserves the YouTube sign-off band.

The clean cards use one reading line, one accent stroke and a short focus shift. The full-frame waves
title holds the opening words steady while the final word can roll into another.

Invariants:
- A personal install runs in a separate process, including font checks. Test: tests/test_graphics_cinetic_kinds.py::test_personal_font_check_runs_in_a_child
- Restore straight colour from premultiplied pixels without changing alpha. Test: tests/test_graphics_cinetic.py::test_unpremultiply_restores_straight_alpha
- A waves title rolls only the supplied final words. Test: tests/test_graphics_cinetic.py::test_waves_title
- Leave timing unchanged when no beat falls within the snap window. Test: tests/test_graphics_cinetic.py::test_snap_and_onsets_follow_the_beat_only_when_close
"""

from __future__ import annotations

import importlib
import importlib.util
import math
import os
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import IO, Any

import numpy as np

from .. import endscreen
from ..ffpipe import Pipe
from ..fonts import MEDIUM, REGULAR, covering_font
from ..templates import load_spec, text_px
from ..util import user_data_dir
from .graphics import (
    GRAPHICS,
    SCRIM_S,
    SUPPORTED_KINDS,
    GraphicsReq,
    GraphicsRes,
    check_clip,
    closing_surface,
    expected_frames,
    fps_arg,
)
from .ports import EngineCtx, EngineError, FnEngine

# Module seam: tests patch this name, never importlib.util.find_spec itself (a global patch breaks coverage's tracer).
_find_spec = importlib.util.find_spec

ENV_DIR = "RUSHES_CINETIC_DIR"
UPSTREAM = "https://github.com/Leonxlnx/cinetic"
FIX = (
    "install Cinetic Studio from its upstream (npx skills add Leonxlnx/cinetic --skill cinetic-studio, or copy "
    f"skills/cinetic-studio from {UPSTREAM}), install the extra (uv pip install 'rushes[cinetic]'), "
    f"and set {ENV_DIR} if it is not in a standard skills folder"
)
NEEDED = ("kinetic.py", "lettering.py")
PY_MODULES = ("skia", "uharfbuzz")
# Rushes' own graphics palette (docs/assets/brand/README.md): zinc ink, light and mid grey; emphasis by weight, not hue.
DEFAULT_PALETTE = ("#ededef", "#a9a9b2", "#6b6b75")


# ------------------------------------------------------------------------------------------------- finding Cinetic
def candidate_dirs() -> list[Path]:
    """Where Cinetic Studio's ``scripts`` folder may be: ``$RUSHES_CINETIC_DIR`` first, then the private install and skill folders."""
    out: list[Path] = []
    env = os.environ.get(ENV_DIR)
    if env:
        p = Path(env).expanduser()
        out += [p, p / "scripts"]
    out.append(user_data_dir() / "cinetic-studio" / "scripts")
    home = Path.home()
    for root in (".claude/skills", ".agents/skills", ".codex/skills", ".config/agents/skills"):
        out.append(home / root / "cinetic-studio" / "scripts")
    return out


def cinetic_status() -> dict[str, Any]:
    """``{ok, reason, dir, fix}``: whether Cinetic Studio's Python tools can be loaded on this machine."""
    st: dict[str, Any] = {"ok": False, "reason": "", "dir": None, "fix": FIX}
    found = next((d for d in candidate_dirs() if all((d / f).is_file() for f in NEEDED)), None)
    if found is None:
        st["reason"] = "Cinetic Studio is not installed (no cinetic-studio/scripts with kinetic.py and lettering.py)"
        return st
    from ..plugin_preferences import preference

    if preference("graphics/cinetic")["disconnected"]:
        st["reason"] = "Your personal copy is disconnected. Reconnect it in Settings, Plugins."
        return st
    st["dir"] = str(found)
    missing = [m for m in PY_MODULES if _find_spec(m) is None]
    if missing:
        st["reason"] = f"the cinetic extra is missing ({', '.join(missing)})"
        return st
    st["ok"] = True
    return st


_LOADED: dict[str, Any] = {}


def load_cinetic(d: str) -> Any:
    """Import Cinetic's ``kinetic`` module (and its ``lettering``) from the user's install, once per folder."""
    if d in _LOADED:
        return _LOADED[d]
    # Load both files by path: sys.path stays untouched, so nothing else in the user's folder can shadow a module.
    # kinetic.py's own `import lettering` then finds the lettering loaded here.
    try:
        for name in ("lettering", "kinetic"):
            sys.modules.pop(name, None)
            spec = importlib.util.spec_from_file_location(name, Path(d) / f"{name}.py")
            if spec is None or spec.loader is None:
                raise ImportError(f"no {name}.py")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
        kinetic = sys.modules["kinetic"]
    except Exception as e:  # noqa: BLE001 - any import failure of a third-party install is "unavailable"
        for name in ("lettering", "kinetic"):
            sys.modules.pop(name, None)
        raise EngineError("unavailable", f"Cinetic Studio could not be loaded from {d}: {e}", fix=FIX) from e
    _LOADED[d] = kinetic
    return kinetic


# ------------------------------------------------------------------------------------------------- the brief
@dataclass(frozen=True)
class Brief:
    """What one card says and how it looks. Times are seconds from the clip's first frame."""

    kind: str
    title: str
    eyebrow: str = ""
    subtitle: str = ""
    duration: float = 4.0
    palette: tuple[str, ...] = DEFAULT_PALETTE
    text_color: str = "#ffffff"
    surface: str = "#0a0c14e6"
    beats: tuple[float, ...] = ()
    exit_s: float = 0.3
    endscreen_layout: str = ""  # set: a full-frame end screen with these YouTube slots kept clear
    font: str = ""
    start_settled: bool = False  # the clip opens the video: drawn in full from frame 0
    end_settled: bool = False  # the clip is the video's last picture: it holds, never exits
    extra: dict = field(default_factory=dict, hash=False)
    min_px: float = 0.0


TEXT_KEYS = {
    "lower-third": ("", "title", "subtitle"),
    "chapter-card": ("eyebrow", "title", ""),
    "link-card": ("", "label", "url"),
    "end-card": ("", "title", "subtitle"),
    "title-card": ("", "title", "subtitle"),
    "stat-card": ("", "title", "subtitle"),
}

# The template kinds this engine draws (the rest, e.g. the subscribe click, go to the built-in renderer in the stage).
KINDS = frozenset(TEXT_KEYS)


def brief_from_request(req: GraphicsReq, params: dict) -> Brief:
    """Map a graphics-stage request (template + params) onto a brief."""
    spec = load_spec(req.template)
    kind = str(spec.get("kind") or req.template.parent.name)
    if kind not in KINDS:
        raise EngineError(
            "bad_input", f"{kind}: the Cinetic renderer does not draw this card kind", fix="use the built-in renderer"
        )
    keys = TEXT_KEYS[kind]
    text = {k: str(req.params.get(k) or "") for k in keys if k}
    eyebrow, title, sub = (text.get(k, "") if k else "" for k in keys)
    if not title.strip():
        raise EngineError("bad_input", f"{kind}: the card has no title text")
    colors = {**(spec.get("colors") or {}), **(req.params.get("colors") or {})}
    waves = spec.get("name") == "title-card/waves"
    alternates = tuple(req.params[k] for k in ("next_word", "last_word") if req.params.get(k))
    palette = tuple(params.get("palette") or ()) or (
        (str(colors["accent"]),) if waves or (req.params.get("colors") or {}).get("accent") else DEFAULT_PALETTE
    )
    layout = ""
    if (
        kind == "end-card"
        and not req.params.get("scrim")
        and abs(req.width / max(1, req.height) - 16 / 9) < 0.02
        and req.width >= 640
    ):
        layout = str(params.get("endscreen_layout") or "")
    beats = tuple(float(b) for b in (req.params.get("beats") or ()) if 0 <= float(b) <= req.duration)
    scale = float(req.params.get("scale") or req.height / max(1.0, float((spec.get("box") or {}).get("h", 0.2)) * 1080))
    return Brief(
        kind=kind,
        title=title.strip(),
        eyebrow=eyebrow.strip(),
        subtitle=sub.strip(),
        duration=float(req.duration),
        palette=palette,
        text_color=str(colors.get("text") or "#ffffff"),
        surface=str(colors.get("surface") or "#0a0c14e6"),
        beats=beats,
        exit_s=float((spec.get("motion") or {}).get("exit", {}).get("duration", 0.3)),
        endscreen_layout=layout,
        font=find_font(req.params),
        extra={"waves": alternates} if waves else {},
        min_px=text_px(req.template, scale) or 0.0,
        start_settled=bool(req.start_settled),
        end_settled=bool(req.end_settled),
    )


# ------------------------------------------------------------------------------------------------- plan (no Cinetic)
def hex_rgba(h: str) -> tuple[int, int, int, int]:
    s = h.lstrip("#")
    if len(s) not in (6, 8) or any(c not in "0123456789abcdefABCDEF" for c in s):
        raise EngineError("bad_input", f"not a #RRGGBB(AA) colour: {h!r}")
    v = [int(s[i : i + 2], 16) for i in range(0, len(s), 2)]
    return (v[0], v[1], v[2], v[3] if len(v) == 4 else 255)


def snap(t: float, beats: tuple[float, ...], fps: float, window_frames: int = 4) -> float:
    """``t`` moved onto the nearest beat when one is within ``window_frames``; else ``t``."""
    if not beats:
        return t
    b = min(beats, key=lambda x: abs(x - t))
    return b if abs(b - t) <= window_frames / fps else t


def onsets(n_words: int, fps: float, beats: tuple[float, ...] = (), start: float = 0.1, step_frames: float = 3.5) -> list[float]:
    """Word-group arrival times in seconds: the first one snapped to a beat if one is close, then every few frames."""
    t0 = snap(start, beats, fps)
    return [t0 + i * step_frames / fps for i in range(n_words)]


def ease_in4(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x**4


def ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


@dataclass(frozen=True)
class Layout:
    panel: tuple[float, float, float, float] | None  # x, y, w, h; None = no panel (end screen)
    title_y: float  # centre of the title line, fraction of the box height
    second_y: float  # centre of the subtitle / eyebrow line
    title_px: float  # target ink size in px (em)
    second_px: float
    stroke_y: float  # fraction of the box height
    band: tuple[float, float, float, float]  # where the text may sit: x0, y0, x1, y1 in px


def plan(b: Brief, w: int, h: int) -> Layout:
    """Where everything sits in a ``w x h`` box; text never enters an end-screen slot."""
    if b.endscreen_layout:
        band = endscreen.free_band(b.endscreen_layout, w, h)
        bh = band[3] - band[1]
        ty = (band[1] + bh * (0.40 if b.subtitle else 0.55)) / h
        return Layout(None, ty, (band[1] + bh * 0.80) / h, min(0.075 * h, 0.42 * bh), 0.032 * h, ty + 0.06, band)
    two = bool(b.subtitle or b.eyebrow)
    pad = 0.06 * min(w, h)
    panel = (pad * 0.5, pad * 0.5, w - pad, h - pad)
    if b.kind == "end-card":
        unit = min(w, h)
        gap = 0.045 * unit / h if two else 0.0
        return Layout(None, 0.5 - gap, 0.5 + gap, 0.082 * unit, 0.038 * unit, 0, (0.04 * w, 0.35 * h, 0.96 * w, 0.65 * h))
    if b.kind == "stat-card":
        return Layout(panel, 0.39 if two else 0.5, 0.77, 0.46 * h, 0.14 * h, 0, (pad, pad, w - pad, h - pad))
    if b.eyebrow:
        return Layout(panel, 0.58, 0.32, 0.26 * h, 0.12 * h, 0.80, (pad, pad, w - pad, h - pad))
    if two:
        return Layout(panel, 0.40, 0.72, 0.24 * h, 0.13 * h, 0.57, (pad, pad, w - pad, h - pad))
    return Layout(panel, 0.48, 0.0, 0.30 * h, 0.0, 0.72, (pad, pad, w - pad, h - pad))


def find_font(params: dict) -> str:
    """A TrueType/OpenType file for Cinetic's shaper: the brand's font folder first, then bundled Inter Medium."""
    fd = Path(params["font_dir"]) if params.get("font_dir") else None
    if fd and fd.is_dir():
        files = sorted(p for p in fd.iterdir() if p.suffix.lower() in (".ttf", ".otf"))
        regular = [p for p in files if not any(k in p.stem.lower() for k in ("bold", "black", "italic", "light", "thin"))]
        if regular or files:
            return str((regular or files)[0])
    return str(MEDIUM)


def check_face(scripts: Path, font: Path) -> str:
    """Run inside the adapter process. The caller supplies only the chosen typeface."""
    try:
        load_cinetic(str(scripts)).lt.shape(str(font), "Aa").width(100.0)
    except ValueError as exc:
        return str(exc)
    return ""


def _probe_face(root: Path, font: Path, *, personal: bool) -> str:
    # By name: the title cards share this module, and the plugin's own code re-keys no card (its version is in the engine's key).
    program = importlib.import_module("..plugin_render", __package__).program

    engine = program("graphics/cinetic", root, personal=personal)
    try:
        # Require the same adapter handshake as drawing, with a probe that can explain a refusal.
        if "cpu" in engine.manifest.backends:
            engine._call({"op": "probe", "backend": "cpu", "font": str(font.resolve())}, timeout=engine.timeout)
    except EngineError as exc:
        if exc.kind == "bad_input":
            return exc.message.removeprefix("graphics/cinetic: ")
        if exc.kind != "unavailable":
            raise
        # Drawing reports a broken install with its fix.
    return ""


def face_problem(params: dict, *, managed: bool = False) -> str:
    """Why Cinetic cannot draw with this brand's font ("" = it can). Its lettering takes sans faces only, so a serif
    brand gets its cards from the built-in renderer rather than in another typeface."""
    font = Path(find_font(params))
    if managed:
        from .. import plugin_install, plugin_inventory  # noqa: PLC0415

        eid = "graphics/cinetic"
        with plugin_install.use(eid):
            if not plugin_inventory.status(eid)["ready"]:
                return ""
            return _probe_face(plugin_inventory.managed_dir(eid), font, personal=False)
    st = cinetic_status()
    if not st["ok"] or not st["dir"]:
        return ""
    return _probe_face(Path(st["dir"]), font, personal=True)


# ------------------------------------------------------------------------------------------------- drawing (Cinetic)
def _fit(kinetic: Any, font: str, text: str, px: float, w: int, h: int, cy: float, band, min_px: float = 0.0) -> Any:
    font = str(covering_font(Path(font), text))
    lt = kinetic.lt
    width_at = lt.shape(font, text).width(100.0)
    room = (band[2] - band[0]) * 0.94
    # Keep the minimum advertised to overlay_text_size. Like HTML cards, elide an overlong label.
    if min_px and width_at * min_px > room * 100:
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if lt.shape(font, text[:mid].rstrip() + "…").width(min_px) <= room:
                lo = mid
            else:
                hi = mid - 1
        text = text[:lo].rstrip() + "…"
        width_at = lt.shape(font, text).width(100.0)
    px = max(8.0, min_px, min(px, room * 100.0 / max(1e-6, width_at)))
    for _ in range(12):
        # Shape directly, not through kinetic.title: that refuses heavy and narrow faces, and the brand's face is its
        # owner's choice. Its refusal also read as "does not fit" at every size.
        run = lt.shape(font, text).place(px, w * 0.5, h * cy, align=0.5, center_ink=True)
        if run.fits((w * 0.02, h * 0.02, w * 0.98, h * 0.98)):
            return kinetic.Phrase(run)
        if px <= min_px:
            break
        px = max(min_px, px * 0.9)
    raise EngineError("bad_input", f"{text!r} does not fit a {w}x{h} card", fix="shorten the text")


def _argb(rgba: tuple[int, int, int, int], alpha: float = 1.0) -> int:
    r, g, b, a = rgba
    return (int(a * max(0.0, min(1.0, alpha))) << 24) | (r << 16) | (g << 8) | b


@contextmanager
def _encoder(out: Path, W: int, H: int, n: int, fps: float) -> Generator[IO[bytes], None, None]:
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}"]
    cmd += ["-r", fps_arg(fps), "-i", "-", "-frames:v", str(n), "-c:v", "prores_ks", "-profile:v", "4444"]
    cmd += ["-pix_fmt", "yuva444p10le", str(out)]
    p = Pipe(cmd, stdin=True)
    try:
        assert p.stdin is not None
        yield p.stdin
    except BaseException:
        p.abort()
        raise
    code, err = p.finish()
    if code != 0:
        raise EngineError("failed", f"cinetic graphics encode failed: {err[-400:]}")


def render_brief(b: Brief, width: int, height: int, fps: float, out: Path, kinetic: Any) -> int:
    """Render ``b`` to ``out`` (ProRes 4444 with alpha). Returns the frame count."""
    sk = importlib.import_module("skia")  # the optional wheel lives in the renderer process

    if not b.font:
        raise EngineError(
            "bad_input", "no TrueType/OpenType font for the Cinetic renderer", fix="set brand.font_dir to a folder with a .ttf"
        )
    W, H = int(width), int(height)
    n = expected_frames(b.duration, fps)
    if "waves" in b.extra:
        from .cinetic_waves import frames

        with _encoder(out, W, H, n, fps) as sink:
            for frame in frames(b, W, H, n, kinetic, sk):
                sink.write(frame.tobytes())
        return n
    lay = plan(b, W, H)
    closing = b.kind == "end-card" and not b.endscreen_layout
    title = _fit(kinetic, b.font, b.title, lay.title_px, W, H, lay.title_y, lay.band)
    second_text = b.subtitle or b.eyebrow
    second_font = str(REGULAR) if b.font == str(MEDIUM) else b.font
    second = (
        _fit(kinetic, second_font, second_text, lay.second_px, W, H, lay.second_y, lay.band, b.min_px) if second_text else None
    )
    if closing:
        # Bring the two lines in together once the picture has receded, even for a long credit.
        start = -1.0 if b.start_settled else SCRIM_S
        t_on = [start] * len(title.parts)
        s_on = [start] * len(second.parts) if second else []
    else:
        t_on = onsets(len(title.parts), fps, b.beats, start=-1.0 if b.start_settled else 0.1)
        s_on = onsets(len(second.parts), fps, (), start=t_on[-1] + 2 / fps, step_frames=2.0) if second else []
    t_open = -1.0 if b.start_settled else 0.0
    text = hex_rgba(b.text_color)
    surface = hex_rgba(closing_surface(b.text_color, b.surface) if closing else b.surface)
    accents = [hex_rgba(c) for c in b.palette] or [text]
    ink = [r.box for r in title.read(10.0, [0.0] * len(title.parts), half=1.0)]
    x0, x1, ink_bottom = min(i[0] for i in ink), max(i[2] for i in ink), max(i[3] for i in ink)
    dy = 0.0
    if second and (closing or b.kind == "stat-card"):
        ink.extend(r.box for r in second.read(10.0, [0.0] * len(second.parts), half=1.0))
    if closing:
        dy = (H - min(i[1] for i in ink) - max(i[3] for i in ink)) / 2
    panel = lay.panel
    if b.kind == "stat-card":
        # Pad the settled ink, keeping the panel fixed while the words arrive and leave.
        pad = H * 0.12
        left = max(0.0, min(i[0] for i in ink) - pad)
        top = max(0.0, min(i[1] for i in ink) - pad)
        right = min(W, max(i[2] for i in ink) + pad)
        bottom = min(H, max(i[3] for i in ink) + pad)
        panel = (left, top, right - left, bottom - top)
    stroke_h = max(2.0, (0.005 * H) if lay.panel is None else (0.025 * H))
    half = 2.4 / fps
    exit_at = math.inf if b.end_settled else b.duration - b.exit_s
    with _encoder(out, W, H, n, fps) as sink:
        for i in range(n):
            t = i / fps
            arr = np.zeros((H, W, 4), np.uint8)
            surf = sk.Surface(arr, colorType=sk.kRGBA_8888_ColorType, alphaType=sk.kPremul_AlphaType)
            leave = ease_in4((t - exit_at) / max(1e-6, b.exit_s)) if t >= exit_at else 0.0
            with surf as c:
                fade = 1.0 - leave
                if closing:
                    c.clear(_argb(surface, ease_out((t - t_open) / SCRIM_S) * fade))
                c.translate(0, dy + 0.05 * H * leave)
                if panel is not None:
                    a = ease_out((t - t_open) / (6 / fps))
                    px, py, pw, ph = panel
                    paint = sk.Paint(AntiAlias=True, Color=_argb(surface, a * fade))
                    c.drawRRect(
                        sk.RRect.MakeRectXY(sk.Rect.MakeXYWH(px, py + (1 - a) * 0.04 * H, pw, ph), 0.08 * ph, 0.08 * ph), paint
                    )
                for r in title.read(t, t_on, half=half, offset=(0.0, 0.03 * H)):
                    r.draw(c, _argb(text, fade), start_color=_argb(text, 0.0), blur=0.012 * H)
                if second is not None:
                    col = accents[0] if b.eyebrow else text
                    for r in second.read(t, s_on, half=half, offset=(0.0, 0.02 * H)):
                        r.draw(c, _argb(col, fade if closing else 0.82 * fade), start_color=_argb(col, 0.0), blur=0.008 * H)
                # The accent: one stroke that opens from the centre under the title, coloured across the palette.
                g = ease_out((t - t_on[-1]) / (10 / fps))
                if g > 0 and lay.stroke_y:
                    cx = (x0 + x1) / 2
                    half_w = (x1 - x0) / 2 * g
                    y = ink_bottom + 0.045 * (H if lay.panel is not None else 0.4 * H)
                    cols = [_argb(a_, fade) for a_ in accents] if len(accents) > 1 else [_argb(accents[0], fade)] * 2
                    shader = sk.GradientShader.MakeLinear([(cx - half_w, y), (cx + half_w, y)], cols)
                    paint = sk.Paint(AntiAlias=True, Shader=shader)
                    rect = sk.Rect.MakeXYWH(cx - half_w, y - stroke_h / 2, 2 * half_w, stroke_h)
                    c.drawRRect(sk.RRect.MakeRectXY(rect, stroke_h / 2, stroke_h / 2), paint)
            sink.write(unpremultiply(arr).tobytes())
    return n


def unpremultiply(arr: np.ndarray) -> np.ndarray:
    """Skia draws premultiplied RGBA; ffmpeg's ``rgba`` input is straight alpha."""
    a = arr[..., 3:4].astype(np.uint16)
    rgb = np.where(a > 0, np.minimum(255, (arr[..., :3].astype(np.uint16) * 255 + a // 2) // np.maximum(a, 1)), 0)
    return np.concatenate([rgb.astype(np.uint8), arr[..., 3:4]], axis=-1)


# ------------------------------------------------------------------------------------------------- the engine
PARAMS = {
    "palette": {
        "type": "array",
        "items": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$"},
        "default": [],
        "description": "Accent colours for the card's stroke, left to right; empty: the brand accent, else the Rushes default palette.",
    },
    "endscreen_layout": {
        "type": "string",
        "enum": list(endscreen.LAYOUTS),
        "description": "YouTube end-screen elements an end card given the whole frame keeps clear (#273).",
    },
}


def _personal(req: GraphicsReq, ctx: EngineCtx) -> GraphicsRes:
    """Compatibility entry for existing profiles. The host only finds the personal installation."""
    plugin_render = importlib.import_module("..plugin_render", __package__)

    st = cinetic_status()
    if not st["ok"]:
        raise EngineError("unavailable", f"Cinetic: {st['reason']}", fix=FIX)
    if folder := req.params.get("font_dir"):
        req = replace(req, params={**req.params, "font_dir": str(Path(folder).resolve())})
    engine = plugin_render.program("graphics/cinetic", Path(st["dir"]), personal=True)
    result = engine.run(req, ctx)
    plugin_render.check_output(req, result)
    return result


def _render(req: GraphicsReq, ctx: EngineCtx, *, scripts: Path) -> GraphicsRes:
    """Draw in the plugin process. Never fall through to a different copy after the host selected one."""
    kinetic = load_cinetic(str(scripts))
    params = dict(ctx.params or {})
    b = brief_from_request(req, params)
    out = ctx.scratch / "clip.mov"
    n = render_brief(b, req.width, req.height, req.fps, out, kinetic)
    if n != expected_frames(req.duration, req.fps):
        raise EngineError("failed", f"cinetic render made {n} frames, the cue needs {expected_frames(req.duration, req.fps)}")
    check_clip(out, n)
    return GraphicsRes(out, n)


def _probe(backend: str) -> bool:
    return backend == "cpu" and bool(cinetic_status()["ok"])


cinetic: FnEngine = GRAPHICS.engine(
    "graphics/cinetic",
    licence="Apache-2.0",  # this adapter; Cinetic itself (MIT) is installed by the user from its upstream
    backends=("cpu",),
    params=PARAMS,
    mem_gb=0.5,
    preferred=True,  # `auto` draws with Cinetic wherever it is installed, else with the built-in renderer
)(_personal)
cinetic.prober(_probe)
SUPPORTED_KINDS["graphics/cinetic"] = KINDS

__all__ = [
    "Brief",
    "FIX",
    "Layout",
    "brief_from_request",
    "cinetic_status",
    "face_problem",
    "load_cinetic",
    "onsets",
    "plan",
    "render_brief",
    "snap",
]
