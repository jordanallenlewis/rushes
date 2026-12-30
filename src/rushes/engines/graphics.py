"""The ``graphics`` port: a template and its parameters in, an alpha overlay clip out (DESIGN 8.6, 10.13, ADR 0008).

``GraphicsReq(template, params, duration, fps, width, height)`` -> ``GraphicsRes(clip, frames)``. ``clip`` is a
ProRes 4444 ``.mov`` with alpha (``yuva444p10le`` / ``yuva444p12le``) of ``width x height`` (the overlay box in
pixels) holding exactly ``frames = round(duration * fps)`` frames at ``fps``: the graphics stage snaps every cue to the
output frame grid, so the render's PTS shift lands frame 0 on the cue's first output frame.

``params`` are the template's text parameters plus reserved keys the stage fills: ``scale`` (frame height / 1080,
the unit the templates are drawn in), ``colors`` (``accent`` from the brand), ``font_family`` and ``font_dir`` (the
brand's font, else the bundled OFL Inter).

Engines: ``graphics/hyperframes`` (the default; the pinned, telemetry-free install from `rushes.tools`, rendered out
of process in headless Chrome; Apache-2.0) and ``fake_engine()`` (numpy rectangles on the same motion schedule, for
tests; not registered: tests call ``GRAPHICS.register``). A missing Node or install is ``unavailable`` with the fix
``rushes tools install hyperframes``; ``rushes run`` never installs or downloads anything. The page renders without the
user's secrets and without a network (`rushes.closed`); ``GraphicsRes.network`` says how that was done.

Invariants:
- Pad a one-frame shortfall with transparency and reject a three-frame shortfall. Test: tests/test_graphics.py::test_conform_pads_short_render_with_transparent_frame_and_fails_beyond
- Keep managed settings and render history out of the installation. Test: tests/test_plugin_install.py::test_private_browser_runtime
- The desktop browser stays in the managed job until it ends. Test: tests/test_plugin_launcher.py::test_browser_children
- Run the installed HyperFrames renderer with telemetry disabled. Test: tests/test_graphics.py::test_hyperframes_env_disables_telemetry
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .. import closed, tools
from ..ffpipe import Pipe
from ..fonts import BOLD, REGULAR
from ..media import count_frames, fps_rational, probe, video_stream
from ..templates import ENGINE_FILES, FONTS_DIR, RUNTIME_DIR, fill_params, load_spec
from ..templates.lint import MIN_CONTRAST, surface_contrast
from ..util import put_in_place
from .ports import EngineCtx, EngineError, FnEngine, Manifest, Port

FONT_FALLBACK = "Inter"
BUNDLED_FONTS = ((REGULAR, 400), (BOLD, 700))
FONT_SUFFIXES = {".woff2": "woff2", ".woff": "woff", ".ttf": "truetype", ".otf": "opentype"}
RESERVED = ("scale", "colors", "font_family", "font_dir")


@dataclass(frozen=True)
class GraphicsReq:
    template: Path
    params: dict = field(hash=False)
    duration: float
    fps: float
    width: int
    height: int
    assets: dict[str, Path] = field(default_factory=dict, hash=False)
    start_settled: bool = False
    end_settled: bool = False  # the clip is the last picture of the video: it holds to its final frame, never exits
    typography: dict | None = field(default=None, hash=False)


@dataclass(frozen=True)
class GraphicsRes:
    clip: Path
    frames: int
    network: str = ""  # how the page was kept off the network: `closed.NAMESPACE` or `closed.SETTINGS`; "" draws no page
    network_why: str = ""  # with `closed.SETTINGS`: why there was no namespace


GRAPHICS: Port[GraphicsReq, GraphicsRes] = Port("graphics", result=GraphicsRes)

# Engines that draw only some template kinds register them here (engine id -> kinds). An engine absent from the map
# draws every kind. The graphics stage renders any other kind with the built-in renderer instead of failing the run.
SUPPORTED_KINDS: dict[str, frozenset[str]] = {}


def expected_frames(duration: float, fps: float) -> int:
    return max(1, round(duration * fps))


def fps_arg(fps: float) -> str:
    r = fps_rational(fps)
    return str(r.numerator) if r.denominator == 1 else f"{r.numerator}/{r.denominator}"


# ------------------------------------------------------------------------------------------------- the project folder
def _font_css(params: dict, dst: Path) -> str:
    """fonts.css: the brand's font files (``font_dir``, family ``font_family``) first, the bundled OFL Inter last."""
    (dst / "fonts").mkdir(parents=True, exist_ok=True)
    rules, family = [], params.get("font_family") or ""
    fd = Path(params["font_dir"]) if params.get("font_dir") else None
    if family and fd and fd.is_dir():
        for f in sorted(p for p in fd.iterdir() if p.suffix.lower() in FONT_SUFFIXES):
            shutil.copyfile(f, dst / "fonts" / f.name)
            weight = 700 if re.search(r"bold|black|heavy|700|800|900", f.stem, re.I) else 400
            style = "italic" if re.search(r"italic|oblique", f.stem, re.I) else "normal"
            fmt = FONT_SUFFIXES[f.suffix.lower()]
            rules.append(
                f'@font-face {{ font-family: "{_css_str(family)}"; src: url("fonts/{_css_str(f.name)}") format("{fmt}"); '
                f"font-weight: {weight}; font-style: {style}; }}"
            )
    brand = bool(rules)
    fallback = "Rushes Inter" if family.casefold() == "inter" else FONT_FALLBACK
    for path, weight in BUNDLED_FONTS:
        name = "rushes-" + path.name
        shutil.copyfile(path, dst / "fonts" / name)
        rules.append(
            f'@font-face {{ font-family: "{fallback}"; src: url("fonts/{name}") format("truetype"); font-weight: {weight}; }}'
        )
    shutil.copyfile(FONTS_DIR / "OFL-inter.txt", dst / "fonts" / "OFL-inter.txt")
    stack = (f'"{_css_str(family)}", ' if brand else "") + f'"{fallback}", sans-serif'
    return (
        "\n".join(rules) + f"\n:root {{ --font: {stack}; --s: 1; --text: #ffffff; --surface: #15181de6; --accent: #d9dde3; }}\n"
    )


def _css_str(s: str) -> str:
    return re.sub(r'["\\\n\r]', "", str(s))


SCRIM_S = 0.4


def closing_surface(text: str, surface: str) -> str:
    """Use the surface RGB at 88% over even a white frame. Fall back when the brand only works opaque."""
    color = surface[:7] + "e0"
    if (surface_contrast(text, color) or 0) >= MIN_CONTRAST:
        return color
    return "#0f1216e0"


def prepare_project(req: GraphicsReq, dst: Path) -> dict[str, Any]:
    """Copy the template to ``dst`` with the engine files (fonts.css, vars.js, rushes-motion.js), the root sized to the
    clip and timed to the cue. Returns the variables the page reads (``window.RUSHES_VARS``)."""
    spec = load_spec(req.template)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(req.template, dst)
    for name, source in req.assets.items():
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts or len(rel.parts) != 1:
            raise EngineError("bad_input", f"graphics asset name must be one local filename, got {name!r}")
        src = Path(source)
        if not src.is_file():
            raise EngineError("bad_input", f"graphics asset is missing: {src}")
        shutil.copyfile(src, dst / rel)
    text = fill_params(spec, {k: v for k, v in req.params.items() if k not in RESERVED})
    colors = {**(spec.get("colors") or {}), **(req.params.get("colors") or {})}
    if spec.get("name") == "end-card/clean" or (spec.get("name") == "end-screen/clean" and text.get("scrim")):
        colors["surface"] = closing_surface(colors["text"], colors["surface"])
        text["scrim"] = SCRIM_S
    vars_ = {
        **text,
        **({"typography": req.typography} if req.typography is not None else {}),
        "duration": float(req.duration),
        "fps": float(req.fps),
        "scale": float(req.params.get("scale") or req.height / max(1.0, float((spec.get("box") or {}).get("h", 0.2)) * 1080)),
        "colors": colors,
        "motion": spec.get("motion") or {},
        "startSettled": req.start_settled,
        "endSettled": req.end_settled,
    }
    (dst / "fonts.css").write_text(_font_css(req.params, dst), encoding="utf-8")
    js = json.dumps(vars_, ensure_ascii=True).replace("</", "<\\/")
    (dst / "vars.js").write_text(f"window.RUSHES_VARS = {js};\n", encoding="utf-8")
    shutil.copyfile(RUNTIME_DIR / "rushes-motion.js", dst / "rushes-motion.js")
    html = (dst / "index.html").read_text(encoding="utf-8")
    m = re.search(r"<[^>]*\bdata-composition-id\s*=[^>]*>", html)
    if not m:
        raise EngineError("bad_input", f"{req.template}: no composition root", fix="run the template lint")
    root = m.group(0)
    for attr, val in (("data-width", req.width), ("data-height", req.height), ("data-duration", f"{req.duration:.6f}")):
        root = re.sub(rf'{attr}\s*=\s*"[^"]*"', f'{attr}="{val}"', root)
    (dst / "index.html").write_text(html[: m.start()] + root + html[m.end() :], encoding="utf-8")
    assert all((dst / f).is_file() for f in ENGINE_FILES)
    return vars_


# ------------------------------------------------------------------------------------------------- clip checks
# Every pass after the engine's own render writes this: FFV1 with alpha, lossless, in the same .mov. A card is then
# encoded lossily once (the engine's ProRes 4444), never again for a pad, a backdrop or a trim (#386).
# Intra only (``-g 1``) like the mezzanine, so a later cut or seek stays frame exact. ffmpeg decodes ProRes 4444 to
# 12 bits, so the pixel format keeps every bit the engine wrote.
LOSSLESS = ["-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "4", "-slicecrc", "1", "-pix_fmt", "yuva444p12le"]
MAX_PAD = 1  # a render may come up at most this many frames short; the gap is filled with transparent frames


def conform(clip: Path, n: int, fps: float) -> int:
    """Make ``clip`` hold exactly ``n`` frames: extra frames are dropped (stream copy; ProRes is intra-only). A clip
    at most ``MAX_PAD`` frames short is padded with fully transparent frames (never a clone of a visible card),
    losslessly (``LOSSLESS``); a shorter one is an engine failure reported as ``gate_failed``. Returns the count
    before conforming."""
    have = count_frames(clip)
    if have == n:
        return have
    if have < n - MAX_PAD:
        raise EngineError(
            "failed",
            f"{clip.name}: the render made {have} frames, the cue needs {n}",
            fix="report the engine bug; a short render is never stretched",
            envelope_kind="gate_failed",
        )
    tmp = clip.with_name(clip.stem + ".conform" + clip.suffix)
    if have > n:
        cmd = ["-i", str(clip), "-map", "0:v:0", "-frames:v", str(n), "-c", "copy"]
    else:
        pad = f"format=yuva444p12le,tpad=stop_mode=add:stop={n - have}:color=black@0"
        cmd = ["-i", str(clip), "-map", "0:v:0", "-vf", pad, "-frames:v", str(n), *LOSSLESS]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *cmd, str(tmp)],
        check=True,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    put_in_place(tmp, clip)
    return have


def check_clip(clip: Path, n: int) -> str:
    """The clip's pixel format; EngineError unless it has an alpha channel and exactly ``n`` frames."""
    vs = video_stream(probe(clip)) or {}
    pix = str(vs.get("pix_fmt") or "")
    if not re.match(r"^(yuva|rgba|bgra|argb|abgr|gbrap|ya)", pix):
        raise EngineError("failed", f"{clip.name}: pixel format {pix or 'unknown'} has no alpha channel")
    got = count_frames(clip)
    if got != n:
        raise EngineError("failed", f"{clip.name}: {got} frames, expected {n}")
    return pix


# ------------------------------------------------------------------------------------------------- hyperframes
def hyperframes_command(d: Path, node: str, project: Path, out: Path, fps: float) -> list[str]:
    """The render command line: the pinned install's own binary, a local render to ProRes 4444 with alpha."""
    cmd = [node, str(tools.hyperframes_bin(d)), "render", str(project), "--format", "mov", "--fps", fps_arg(fps)]
    cmd += ["--output", str(out), "--workers", "1", "--quiet", "--no-browser-gpu", "--no-best-effort"]
    bad = [a for a in cmd if "@latest" in a or a in tools.FORBIDDEN]
    if bad:
        raise EngineError("failed", f"refusing an unpinned or uploading HyperFrames command: {bad}")
    return cmd


def _hf_probe(backend: str) -> bool:
    return backend == "cpu" and bool(tools.hyperframes_status()["ok"])


def _render_hyperframes(req: GraphicsReq, ctx: EngineCtx, *, managed_dir: Path | None = None) -> GraphicsRes:
    st = tools.hyperframes_status(managed_dir, recorded_node=True) if managed_dir else tools.hyperframes_status()
    if not st["ok"]:
        raise EngineError("unavailable", f"HyperFrames: {st['reason']}", fix="rushes tools install hyperframes")
    d = Path(st["dir"])
    n = expected_frames(req.duration, req.fps)
    project = ctx.scratch / "project"
    prepare_project(req, project)
    out = ctx.scratch / "clip.mov"
    cmd = hyperframes_command(d, str(st["node"]), project, out, req.fps)
    try:
        with closed.closed_proxy() as port, closed.closed_command(cmd) as shut:
            runtime = ctx.scratch / "runtime" if managed_dir else None
            env = tools.hyperframes_env(d, runtime=runtime, node=st["node"]) | closed.node_env(port)
            if managed_dir and tools._platform() in tools.HYPERFRAMES_BUILDS:
                env["RUSHES_RENDER_JOB"] = "1"
            limit = 120 + 30 * req.duration
            # Node writes UTF-8 whatever the system's code page is
            r = subprocess.run(
                shut.command,
                cwd=str(project),
                env=env,
                timeout=limit,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                capture_output=True,
                encoding="utf-8",
                errors="replace",
            )
            network, why = shut.network, shut.why
    except subprocess.TimeoutExpired as e:
        raise EngineError("failed", f"HyperFrames render timed out after {e.timeout:.0f} s") from e
    if r.returncode != 0 or not out.is_file():
        tail = (r.stderr or r.stdout or "").strip()[-1200:]
        raise EngineError("failed", f"HyperFrames render failed (exit {r.returncode}): {tail}")
    have = conform(out, n, req.fps)
    if have != n:
        ctx.log(f"conformed {have} -> {n} frames")
    check_clip(out, n)
    return GraphicsRes(out, n, network, why)


hyperframes: FnEngine = GRAPHICS.engine(
    "graphics/hyperframes",
    licence="Apache-2.0",
    backends=("cpu",),
    params={},
    mem_gb=1.0,
    version=f"hyperframes-{tools.HYPERFRAMES_PIN}+chrome-{tools.CHROME_PIN}+motion3",
)(_render_hyperframes)
hyperframes.prober(_hf_probe)


# ------------------------------------------------------------------------------------------------- fake
def schedule(spec: dict, weights: list[str], fps: float) -> list[tuple[float, float]]:
    """``(start, duration)`` of each part's arrival, as ``rushes-motion.js`` computes it."""
    m = spec.get("motion") or {}
    arrive, ws = m.get("arrive") or {}, m.get("weights") or {}
    delay, out = float(arrive.get("delay", 0.0)), []
    for w in weights:
        dur = float((ws.get(w) or ws.get("normal") or {"duration": 0.15})["duration"])
        out.append((delay, dur))
    return out


def fake_engine(id: str = "graphics/fake") -> FnEngine:  # noqa: A002
    """A weightless engine for tests: one opaque grey card with text-like detail that arrives, holds and exits on the
    template's own motion schedule (binary opacity, power4 eases, travel in px at ``scale``)."""

    def run(req: GraphicsReq, ctx: EngineCtx) -> GraphicsRes:
        spec = load_spec(req.template)
        m = spec.get("motion") or {}
        n = expected_frames(req.duration, req.fps)
        W, H = int(req.width), int(req.height)
        scale = float(req.params.get("scale") or 1.0)
        heavy = (m.get("weights") or {}).get("heavy") or {"travel": 0.065, "duration": 0.18}
        travel = float(heavy["travel"]) * 1080 * scale
        ((start, dur),) = schedule(spec, ["heavy"], req.fps)
        if req.start_settled:
            start = -dur
        exit_d = float((m.get("exit") or {}).get("duration", 0.3))
        exit_at = float("inf") if req.end_settled else req.duration - exit_d
        out = ctx.scratch / "clip.mov"
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}"]
        cmd += ["-r", fps_arg(req.fps), "-i", "-", "-frames:v", str(n), "-c:v", "prores_ks", "-profile:v", "4444"]
        cmd += ["-pix_fmt", "yuva444p10le", str(out)]
        y0, y1 = H // 4, H - H // 4
        p = Pipe(cmd, stdin=True)  # stderr to a file: it can never fill a pipe and stall the stream
        try:
            assert p.stdin is not None
            for i in range(n):
                t = i / req.fps
                frame = np.zeros((H, W, 4), np.uint8)
                if t >= start:
                    if t >= exit_at:
                        q = min(1.0, (t - exit_at) / exit_d)
                        dy = -travel * q**4
                    else:
                        e = min(1.0, (t - start) / dur)
                        dy = travel * (1 - e) ** 4
                    a, b = int(round(y0 + dy)), int(round(y1 + dy))
                    a, b = max(0, a), min(H, b)
                    if b > a:
                        frame[a:b, W // 16 : W - W // 16] = (160, 160, 160, 255)
                        bar_h = max(1, H // 32)
                        for yy, x1 in ((a + (b - a) // 3, W * 3 // 4), (a + (b - a) * 2 // 3, W * 5 // 8)):
                            frame[max(a, yy) : min(b, yy + bar_h), W // 4 : x1] = (238, 238, 238, 255)
                p.stdin.write(frame.tobytes())
        except BaseException:
            p.abort()
            raise
        code, err = p.finish()
        if code != 0:
            raise EngineError("failed", f"fake graphics encode failed: {err[-400:]}")
        check_clip(out, n)
        return GraphicsRes(out, n)

    m = Manifest(
        id=id,
        family="graphics",
        version="2",
        licence="MIT",
        isolation="inproc",
        backends=("cpu",),
        params_schema={"type": "object", "additionalProperties": False, "properties": {}},
        mem_gb=0.1,
    )
    return FnEngine(m, run)
