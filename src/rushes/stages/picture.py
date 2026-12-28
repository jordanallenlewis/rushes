"""picture: the video look, as a declarative filter plan the render stage applies in one pass.

Layout (single / picture-in-picture camera), aspect fit (crop / pad / blurred fill), denoise (ffmpeg hqdn3d), a .cube
LUT (ffmpeg lut3d) and an eq grade. The heavy per-frame work once reserved as ``picture.plugins`` (``bgblur``,
``skin``) is its own stages now (bokeh, skin): listing either in ``picture.plugins`` fails with the key to set.

Invariants:
- Never measure the screen as a camera when a separate camera is configured. Test: tests/test_exposure.py::test_screen_led_main_role_is_never_measured_as_camera
- Keep the take-wide automatic exposure filter for steady lighting. Test: tests/test_exposure_match.py::test_picture_uses_proxy_and_preserves_steady_filter
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..artifacts import EQ, read_artifact, write_artifact
from ..damage import take_spans
from ..exposure import filter_for, measure
from ..exposure_match import outdated, plan_match, report_static
from ..pipeline import Ctx, StageFailed, stage
from ..privacy import without_spans
from ..timeline import video_offset_s
from ..util import log

# picture.plugins once reserved these for v0.2; they shipped as their own stages, switched on by these keys.
REPLACED_PLUGINS = {
    "bgblur": "bokeh.enabled = true (with matte.enabled = true)",
    "skin": "skin.enabled = true",
}


def _filter_value(value: object) -> str:
    """``value`` as a filter option inside a filtergraph: ffmpeg parses it twice (the graph, then the option), so it is
    escaped for both (ffmpeg-filters, "Notes on filtergraph escaping"). Quoting alone loses a ``'``, ``:`` or ``\\``."""
    option = re.sub(r"([\\':])", r"\\\1", str(value))
    return re.sub(r"([\\'\[\],;])", r"\\\1", option)


def _lut3d(lut: str) -> str:
    return f"lut3d=file={_filter_value(Path(lut).expanduser())}"


def load_plan(path: Path, profile: Any) -> dict:
    """``work/picture.json`` for a step that hands its filters to ffmpeg. The forms are checked by ``read_artifact``; which
    LUT file is opened comes from the profile, never from the saved plan."""
    plan = read_artifact(path, "picture")
    lut = profile.get("picture.lut") or ""
    own = [_lut3d(lut)] if lut else []
    pre = [g for f in plan.get("pre") or [] for g in (own if f.startswith("lut3d=") else [f])]
    return {**plan, "pre": pre, "cam_pre": [f for f in plan.get("cam_pre") or [] if not f.startswith("lut3d=")]}


def fit_chain(fit: str, w: int, h: int, fill: dict | None = None) -> str:
    """Filtergraph fragment from [in] to [out] that fills a w x h canvas."""
    if fit == "crop":
        return f"[in]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1[out]"
    if fit == "blur" and fill:
        fg = f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,format=yuv420p"
        if fill["mode"] == "solid":
            # Stay in the sampled colour space, including for saturated backgrounds.
            y, u, v = fill["yuv"]
            bg = f"scale=2:2,format=yuv420p,lutyuv=y={y}:u={u}:v={v},scale={w}:{h}"
        else:
            bg = (
                f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                "boxblur=20:2,eq=brightness=-0.10:saturation=0.55"
            )
            # Compute one smoothstep mask at foreground size. alphamerge repeats it for the whole span.
            d = "min(X,W-1-X)" if fill["axis"] == "x" else "min(Y,H-1-Y)"
            # Keep the first chroma pair transparent on 4:2:0 output.
            ramp = max(2, round(w * 0.02) - 1)
            fg += (
                f",split[sharp][mask];[mask]trim=end_frame=1,format=gray,"
                f"geq=lum='st(0,clip(({d}-1)/{ramp},0,1));255*ld(0)*ld(0)*(3-2*ld(0))'[alpha];"
                "[sharp][alpha]alphamerge"
            )
        return f"[in]split[a][b];[a]{bg}[bg];{fg}[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[out]"
    if fit == "blur":
        return (
            f"[in]split[a][b];[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},boxblur=20:2,eq=brightness=-0.06[bg];"
            f"[b]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[out]"
        )
    return f"[in]scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1[out]"


def exposure_roles(ingest: dict, analysis: dict, configured_cam: bool) -> list[str]:
    """Semantic camera roles only: never treat a screen-led profile's main rush as its camera."""
    if ingest.get("cam"):
        return ["cam"]
    faces = ((analysis.get("rushes") or {}).get("main") or {}).get("faces") or []
    return ["main"] if not configured_cam and any(row.get("box") for row in faces) else []


@stage(
    "picture",
    reads=["picture", "ingest.cam", "render.width", "render.height", "camoverlay.enabled"],
    inputs=["work/ingest.json", "work/analysis.json"],
    outputs=["work/picture.json"],
    tool="ffmpeg",
    mem_gb=0.5,
)
def picture(ctx: Ctx) -> None:
    """Plan the look: layout, fit, denoise, LUT and grade, applied by render in a single ffmpeg pass."""
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    P = ctx.profile.section("picture")
    for pl in P.get("plugins") or []:
        if pl in REPLACED_PLUGINS:
            raise StageFailed(
                f"picture.plugins '{pl}' is now its own stage",
                fix=f"remove it from picture.plugins and set {REPLACED_PLUGINS[pl]}",
                detail="The selected picture effect is unavailable.",
            )
        raise StageFailed(
            f"unknown picture plugin '{pl}' (there are none)",
            fix="set picture.plugins = []",
            detail="The selected picture effect is unavailable.",
        )
    layout = P["layout"]
    if layout == "pip" and not ing.get("cam"):
        log("picture: layout pip but no camera file was found; using single")
        layout = "single"
    if layout == "pip" and ctx.p("camoverlay.enabled", False):
        log("picture: the camoverlay stage places the camera; layout pip becomes single")
        layout = "single"
    pre = []
    if P["denoise"] != "off":
        pre.append("hqdn3d=1.5:1.5:6:6" if P["denoise"] == "light" else "hqdn3d=3:3:8:8")
    if P["lut"]:
        lut = Path(P["lut"]).expanduser()
        if not lut.exists():
            raise StageFailed(f"LUT not found: {lut}", detail="Choose a colour filter file that is still available.")
        pre.append(_lut3d(P["lut"]))
    if P["eq"]:
        if not re.fullmatch(EQ, P["eq"]):
            raise StageFailed("picture.eq takes only name=number pairs joined by ':'", detail="Correct the colour setting.")
        pre.append(f"eq={P['eq']}")
    exposure: dict[str, dict] = {}
    mode, strength = str(P.get("exposure", "auto")), float(P.get("exposure_strength", 1.0))
    rushes = analysis.get("rushes") or {}
    whole = [{"src0": 0.0, "src1": float(ing.get("duration") or 0.0)}]
    for role in exposure_roles(ing, analysis, bool(ctx.p("ingest.cam", ""))):
        path, offset = Path(ing[role]), video_offset_s(ing, role)
        track = rushes.get(role) or {}
        if mode != "off" and outdated(track.get("light") or []):
            ctx.events.notice(
                "warning",
                "The light in this recording was measured by an older Rushes, so darker and brighter parts are not evened out.",
                fix="run the project again: that measures the light anew",
            )
        result = plan_match(
            track.get("light") or [],
            mode,
            strength,
            float(P.get("match_max_stops", 0.9)),
            offset,
            float(ing.get("fps") or 30),
            track.get("scenes") or [],
        )
        if mode == "auto" and not result.get("matched"):
            # Nothing to match: the take-wide lift, exactly as without matching.
            good = without_spans(whole, take_spans(track, pad=0.05))
            record = measure(path, good, track, offset, mode, strength)
            report_static(result, record)
        else:
            active = bool(result.get("matched"))
            reason = (
                result["reference_reason"]
                if active
                else ("picture.exposure = off" if mode == "off" else "no sustained light change")
            )
            record = dict(
                mode=mode,
                strength=strength,
                samples=result.get("match_samples", 0),
                applied=active,
                stops=0.0,
                gain=1.0,
                reason=reason,
            )
        exposure[role] = record | result | {"role": role}
    main_exposure = filter_for(exposure.get("main"))
    if main_exposure:
        pre.append(main_exposure)
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    plan = {
        "layout": layout,
        "fit": P["fit"],
        "pre": pre,
        "cam_pre": [f for f in [filter_for(exposure.get("cam"))] if f],
        "exposure": {"mode": mode, "strength": strength, "roles": exposure},
        "width": W,
        "height": H,
        "pip": {
            "corner": P["pip_corner"],
            "size": P["pip_size"],
            "margin": P["pip_margin"],
            "offset": video_offset_s(ing, "cam"),
        }
        if layout == "pip"
        else None,
        "plugins_skipped": P.get("plugins") or [],
    }
    write_artifact(ctx.w("picture.json"), "picture", plan)
    decisions = ", ".join(f"{role} {rec['reason']}" for role, rec in exposure.items()) or "no camera role"
    log(f"picture: {layout}, fit {P['fit']}, filters {pre or 'none'}; exposure: {decisions}")
