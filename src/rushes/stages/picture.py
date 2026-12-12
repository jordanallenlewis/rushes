"""picture: the video look, as a declarative filter plan the render stage applies in one pass.

Layout (single / picture-in-picture camera), aspect fit (crop / pad / blurred fill), denoise (ffmpeg hqdn3d), a .cube
LUT (ffmpeg lut3d) and an eq grade. The heavy per-frame work once reserved as ``picture.plugins`` (``bgblur``,
``skin``) is its own stages now (bokeh, skin): listing either in ``picture.plugins`` fails with the key to set.
"""

from __future__ import annotations

from pathlib import Path

from ..artifacts import read_artifact, write_artifact
from ..exposure import filter_for, measure
from ..pipeline import Ctx, StageFailed, stage
from ..timeline import video_offset_s
from ..util import log

# picture.plugins once reserved these for v0.2; they shipped as their own stages, switched on by these keys.
REPLACED_PLUGINS = {
    "bgblur": "bokeh.enabled = true (with matte.enabled = true)",
    "skin": "skin.enabled = true",
}


def fit_chain(fit: str, w: int, h: int) -> str:
    """Filtergraph fragment from [in] to [out] that fills a w x h canvas."""
    if fit == "crop":
        return f"[in]scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1[out]"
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
            )
        raise StageFailed(f"unknown picture plugin '{pl}' (there are none)", fix="set picture.plugins = []")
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
            raise StageFailed(f"LUT not found: {lut}")
        pre.append(f"lut3d=file='{lut}'")
    if P["eq"]:
        pre.append(f"eq={P['eq']}")
    exposure: dict[str, dict] = {}
    mode, strength = str(P.get("exposure", "auto")), float(P.get("exposure_strength", 1.0))
    rushes = analysis.get("rushes") or {}
    # The whole recording, not the kept pieces: changing a cut must not change the look or re-run the picture stages.
    whole = [{"src0": 0.0, "src1": float(ing.get("duration") or 0.0)}]
    # A separate cam file is semantically a camera even without landmarks.  A lone
    # main file needs face evidence and no configured camera sidecar: screen-led
    # profiles reserve that sidecar for the presenter and never grade the screen.
    roles = exposure_roles(ing, analysis, bool(ctx.p("ingest.cam", "")))
    for role in roles:
        exposure[role] = (
            {
                "mode": "off",
                "strength": strength,
                "samples": 0,
                "applied": False,
                "stops": 0.0,
                "gain": 1.0,
                "reason": "picture.exposure = off",
            }
            if mode == "off"
            else measure(Path(ing[role]), whole, rushes.get(role), video_offset_s(ing, role), mode, strength)
        ) | {"role": role}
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
