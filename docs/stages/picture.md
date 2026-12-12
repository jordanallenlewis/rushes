# picture

**Layer:** picture

## What it does

Plans the look of the video: single camera or picture-in-picture, how a source with another aspect ratio fills the canvas, optional denoise, measured exposure, a LUT and a simple grade. It measures at most seven frames spread evenly over the whole recording of each camera (so changing a cut never changes the look), then writes a filter plan that `render` applies in the same single ffmpeg pass as the cut and captions. Screen recordings are never measured or corrected.

Automatic exposure uses the face track's face-and-subject area when it exists, otherwise a robust centre subject area. It takes percentiles in each frame and then their median across frames, so an odd frame cannot set the look. A low face value alone is not a reason to lift: both the subject distribution and unused scene highlight range must agree. A dark-skinned subject in a scene that already spans the tonal range, and a deliberately low-key scene with bright highlights, are left unchanged.

One constant luma curve is chosen for the whole take and role. It fixes black and white, lifts midtones, rolls smoothly into the unused highlight range, changes no chroma, and is capped at 1.2 stops. The dead band leaves an already exposed camera byte-identical. The same recorded curve feeds the base render, camera picture-in-picture, full-screen presenter appearances, rounded and cut-out camera overlays, bokeh composites, and thumbnail presenter frames. `work/picture.json` records the samples, percentiles, gain and plain-language reason.

## v0.1 status

**Simple.** Layout, fit, denoise, LUT and eq are implemented. Background blur and skin evening are their own stages
now: [bokeh](bokeh.md) (`bokeh.enabled = true`, with the subject matte of [matte](matte.md)) and [skin](skin.md)
(`skin.enabled = true`). Planned: auto-zoom for screen recordings, driven by a cursor and click log.

`[picture] plugins` is reserved and should stay empty. The names it once reserved, `bgblur` and `skin`, fail the stage
with the key to set instead (`bokeh.enabled` or `skin.enabled`); any other name fails too.

## Why this tool

FFmpeg filters are deterministic, fast and need nothing else installed: `hqdn3d` for denoise, `lut3d` for a `.cube` LUT, `eq` for a small grade, `scale`, `crop`, `pad`, `boxblur` and `overlay` for fit and picture-in-picture.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| BiRefNet (ONNX, matte stage) | MIT code and weights | Soft person matte, see [matte](matte.md). Always an explicit model. |
| MediaPipe | Apache-2.0 | Roadmap: face and person mask. |
| SAM 3 | Meta custom licence (commercial use allowed with a prohibited-use list) | Plugin only. |
| MatAnyone 2 | S-Lab 1.0, non-commercial | Plugin only (`plugins/rushes-matanyone2`, opt in with `plugins.allow`). Never a default. |
| Video Depth Anything | Apache-2.0 (Small); Base and Large CC-BY-NC | Roadmap option for portrait blur. Small only in core. |
| colour-science and OpenColorIO | BSD-3-Clause | Generate a `.cube` LUT, applied with ffmpeg. |
| Gyroflow | GPL-3.0 | Plugin only (stabilization with gyro data). |
| VidStab (libvidstab) | GPL-2+ | Used only inside a GPL ffmpeg build, as a separate process. |

## Profile keys it reads

`[picture]`, `ingest.cam`, `render.width`, `render.height`, `camoverlay.enabled`.

| Key | Default | Meaning |
|---|---|---|
| `picture.layout` | `"single"` | `single` is the main video. `pip` puts the camera file over it in a corner (falls back to `single` with no camera). |
| `picture.pip_corner` | `"bottom-right"` | Corner for the camera: `bottom-right`, `bottom-left`, `top-right`, `top-left`. |
| `picture.pip_size` | `0.22` | Camera width as a share of the frame width. |
| `picture.pip_margin` | `0.025` | Gap to the frame edges as a share of the frame width. |
| `picture.fit` | `"pad"` | `crop` fills the frame, `pad` adds black bars, `blur` fills the bars with a blurred copy. |
| `picture.denoise` | `"off"` | `off`, `light` or `medium` (ffmpeg `hqdn3d`). |
| `picture.lut` | `""` | Path to a `.cube` LUT applied to the main video. The stage fails if the file is missing. |
| `picture.eq` | `""` | Extra ffmpeg `eq` arguments, for example `contrast=1.03:saturation=1.05`. |
| `picture.exposure` | `"auto"` | `auto` measures camera footage and applies one conservative take-wide curve; `off` gives the previous output exactly. |
| `picture.exposure_strength` | `1.0` | Share of the automatic lift, 0 to 1; the full lift is capped at 1.2 stops. |
| `picture.plugins` | `[]` | Reserved, keep empty: `bgblur` and `skin` are now `bokeh.enabled` and `skin.enabled`. |
| `render.width`, `render.height` | `1920`, `1080` | Canvas size. |

## Inputs and outputs

- Inputs: `work/ingest.json` and `work/analysis.json` (camera roles, recording length and face track).
- `work/picture.json`: layout, fit, filter lists, exposure measurements and reasons by role, canvas size, picture-in-picture geometry and camera offset (`plugins_skipped` is always empty).

## GPU and hardware

CPU in v0.1: everything is an ffmpeg software filter. The hardware table lists ONNX (cuda, rocm, directml, metal, openvino, cpu) and PyTorch (cuda, rocm, metal, cpu) backends for this stage, for the roadmap matting models. Those models will run through ONNX Runtime where possible, with CPU as the fallback.

## How to drive it

```
rushes run <take> --profile screen-tutorial --only picture
rushes run <take> --profile talking-head --set picture.denoise=light --set picture.eq=contrast=1.03 --only picture render
rushes run <take> --profile vlog --set picture.lut=./looks/warm.cube --only picture render
rushes run <take> --profile screen-tutorial --set picture.pip_corner=top-left --set picture.pip_size=0.18
```

## How to update the tool

Registry ids: `ffmpeg`, `colour-science-ffmpeg-lut3d`, `birefnet`, `mediapipe`, `skin-retouch` (roadmap, built into Rushes), `sam-3` and `matanyone-2` and `gyroflow` (plugins).

```
rushes deps check birefnet mediapipe
rushes deps bump birefnet
```
