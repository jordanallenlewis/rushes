"""picture: the video look, as a declarative filter plan the render stage applies in one pass.

Layout (single / picture-in-picture camera), aspect fit (crop / pad / blurred fill), denoise (ffmpeg hqdn3d), a .cube
LUT (ffmpeg lut3d) and an eq grade. The heavy per-frame work once reserved as ``picture.plugins`` (``bgblur``,
``skin``) is its own stages now (bokeh, skin): listing either in ``picture.plugins`` fails with the key to set.

Invariants:
- Never measure the screen as a camera when a separate camera is configured. Test: tests/test_exposure.py::test_screen_led_main_role_is_never_measured_as_camera
- Keep the take-wide automatic exposure filter for steady lighting. Test: tests/test_exposure_match.py::test_picture_uses_proxy_and_preserves_steady_filter
- A whole-take lift cannot override a decision to protect the face or shirt. Test: tests/test_light_match.py::test_a_room_gain_that_would_clip_red_on_the_face_leaves_the_take_alone
- A cut by time cannot hide detail in a sentence that still plays. Test: tests/test_light_match.py::test_a_print_under_a_sentence_that_stays_keeps_both_shades
- Check the frames that play at the chosen export rate, in each camera's own recording. Test: tests/test_light_match.py::test_the_picture_keeps_only_the_print_that_plays
"""

from __future__ import annotations

import math
import re
import subprocess
from fractions import Fraction
from pathlib import Path

from .. import cut_spans
from ..artifacts import read_artifact, write_artifact
from ..damage import take_spans
from ..exposure import filter_for, measure
from ..exposure_match import clock_span, outdated, plan_match, report_static, step_text
from ..media import fps_rational, probe, video_stream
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


STEPS_SAID = 3  # the longest ones; work/picture.json has them all


def _say_steps(ctx: Ctx, steps: list[dict], fps: float) -> None:
    """Name the light that could not be matched before anything is made from it, and how to do without that part."""
    longest = sorted(steps, key=lambda s: s["src0"] - s["src1"])[:STEPS_SAID]
    for step in sorted(longest, key=lambda s: s["src0"]):
        more = len(steps) - len(longest) if step is longest[0] else 0
        message = step_text(step) + ("." if step.get("protected") else ". Where the two meet in the video, the change shows.")
        message += (
            f" {more} shorter part{'s' if more > 1 else ''} of the recording also differ{'s' if more == 1 else ''}."
            if more
            else ""
        )
        fix = f"to leave that part out: rushes edits leave-out <take> {clock_span(step['src0'], step['src1'], fps)}"
        log(f"WARNING: picture: {message} {fix[0].upper()}{fix[1:]}")
        ctx.events.notice("warning", message, fix=fix)


def _inputs(ctx: Ctx) -> list[Path]:
    paths = [ctx.w("ingest.json"), ctx.w("analysis.json"), ctx.take / "edits.json"]
    if ctx.edits().get("cut_spans"):
        paths.append(ctx.w("edl.json"))
    return paths


def _left_out(ctx: Ctx, fps: float, source: float, offset: float) -> list[list[float]]:
    edits = ctx.edits()
    if not edits.get("cut_spans") or not ctx.w("edl.json").exists():
        return cut_spans.seconds(edits, "cut_spans")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    export, rate = fps_rational(edl["out_fps"]), fps_rational(source)

    def at(t: float) -> int:
        return max(0, round((t + offset) * float(export)))

    # The cut snaps to main frames. Render starts each kept piece on the export grid and uses its stored length.
    cuts = [(at(a / fps), at(b / fps)) for a, b in cut_spans.frames(edits, "cut_spans", fps)]
    kept = []
    for p in edl["pieces"]:
        start = at(p["src0"])
        end = start + p["f1"] - p["f0"] if "f1" in p else at(p["src1"])
        kept.append((start, end))

    def frame(i: int) -> int:
        # FFmpeg shows the last source frame strictly before the next half tick of the export clock.
        return math.ceil((2 * i + 1) * rate / (2 * export)) - 1

    removed = [(frame(a - 1) + 1, frame(b)) for a, b in cut_spans.minus(cuts, kept) if a < b]
    return [[a / float(rate) - offset, b / float(rate) - offset] for a, b in removed if a < b]


@stage(
    "picture",
    reads=["picture", "ingest.cam", "render.width", "render.height", "camoverlay.enabled"],
    inputs=_inputs,
    needs=["work/ingest.json", "work/analysis.json", "work/edl.json"],
    edits=("cut_spans",),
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
        pre.append(f"lut3d=file={_filter_value(lut)}")
    if P["eq"]:
        pre.append(f"eq={P['eq']}")
    exposure: dict[str, dict] = {}
    mode, strength = str(P.get("exposure", "auto")), float(P.get("exposure_strength", 1.0))
    rushes = analysis.get("rushes") or {}
    fps = float(ing.get("fps") or 30)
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
        rows, scenes, most = track.get("light") or [], track.get("scenes") or [], float(P.get("match_max_stops", 0.9))
        source = fps
        if role == "cam" and rows and mode != "off" and ctx.edits().get("cut_spans"):
            try:
                stream = video_stream(probe(path)) or {}
                source = float(Fraction(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or 0))
            except (OSError, subprocess.CalledProcessError, ValueError, ZeroDivisionError):
                source = 0
            if source <= 0:
                warning = "Rushes left the light unchanged because it could not read the camera's frame rate."
                ctx.events.notice("warning", warning)
                exposure[role] = dict(
                    role=role, mode=mode, strength=strength, samples=0, applied=False, stops=0, gain=1, reason=warning
                )
                continue
        left_out = _left_out(ctx, fps, source, offset)

        def plan(how: str, rows=rows, scenes=scenes, most=most, offset=offset, source=source, left_out=left_out) -> dict:  # noqa: ANN001
            return plan_match(rows, how, strength, most, offset, source, scenes, left_out, analysis.get("fps"))

        result = plan(mode)
        record = None
        protected = {s["protected"] for s in result.get("stretches", []) if s.get("protected")}
        if mode == "auto" and not protected and (not result.get("matched") or result.pop("slight", False)):
            # Nothing to match: the take-wide lift, exactly as without matching. It also goes before a match nobody would see.
            good = without_spans(whole, take_spans(track, pad=0.05))
            record = measure(path, good, track, offset, mode, strength)
            if result.get("matched"):
                record, result = (
                    (record, plan("off") | {"steps": result.get("steps") or []}) if record.get("applied") else (None, result)
                )
        if record is not None:
            report_static(result, record)
        else:
            active = bool(result.get("matched"))
            if active:
                reason = result["reference_reason"]
            elif "wall" in protected:
                reason = "unchanged because the two parts show no clear patch of the same wall"
            elif protected:
                reason = "unchanged to protect the face or shirt"
            else:
                reason = "picture.exposure = off" if mode == "off" else "no sustained light change"
            record = dict(
                mode=mode,
                strength=strength,
                samples=result.get("match_samples", 0),
                applied=active,
                stops=0.0,
                gain=1.0,
                reason=reason,
            )
        result.pop("slight", None)
        exposure[role] = record | result | {"role": role}
        _say_steps(ctx, result.get("steps") or [], fps)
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
