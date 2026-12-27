# picture

**Layer:** picture

## What it does

The picture plan controls layout, fit, denoise, LUT, grade and camera exposure. Render applies exposure after the grade and before moves and fit. The same plan follows the camera into presenter clips, cards, Shorts and thumbnail frames. Screens and inserts keep their own look.

### Matching light

With `picture.exposure = "auto"`, Rushes matches sustained lighting changes within each camera setup. Rushes plans the whole recording, so moving an edit point keeps the same look. When you leave out a stretch by time (`cut_spans`), Rushes checks the reference light again. It checks which pictures will play at the export frame rate, using each camera’s own frame rate and start time. If a sentence stays, Rushes still checks the pictures that go with it. If Rushes cannot read the second camera’s frame rate for a time cut, it leaves that camera’s light unchanged and tells you why. A return to the same view shares its reference. Different angles, moving shots and uncertain views keep their own light. A take with nothing to match gets the whole-take lift instead: one constant curve from at most seven frames, capped at 1.2 stops, and none when the scene already spans the tonal range. A match under a fifth of a stop gives way to that lift. Rushes skips the whole-take lift if it left a stretch unchanged to protect a face or shirt or because it could not find the same wall in both parts. Choose `"match"` to skip it.

**For a deliberate lighting change**, such as switching off the lights during a scene, set `picture.exposure = "off"` to disable both matching and the whole-take lift. Rushes cannot infer intent within a fixed view. To keep matching but bound the exposure change, lower `picture.match_max_stops` from its default of 0.9.

Analyze reads up to five 160-pixel-wide frames per second from its existing proxy. It saves five pictures spread across each stretch of steady light, or all of them if there are fewer. For longer stretches it saves more to keep the gap between checks within two seconds. Run analyze again if an older analysis lacks those pictures or the separate window measurements. Rushes looks for at least two seconds of similar background structure in small grayscale thumbnails, removing mean and contrast and giving less weight to the lower frame. A missing face uses the nearest known box in that setup, even across a long gap. A setup without a box uses background measurements. A backdrop with nothing on it cannot tell one place from another: its light is compared, but never matched. A lone main rush requires face evidence.

Each setup uses the look covering the most recorded seconds in that view. A sustained alternative with over five percentage points less clipping takes precedence if it lasts at least half as long, so a short dark opening never dims a long good part. A window that is white in one part and not in the other does not say which of them is the good one; if nothing else is lost, the darker part must last clearly longer than half as long (from 5/9). A face that has lost its detail on a quarter or more was exposed too high. How bright skin or a shirt is plays no part. A white wall beside dark clothes and dark skin can still pass for a window, and a shirt that is blown out in the longer part still speaks for a darker part that lasts at least half as long. What you left out of the recording (`cut_spans` in `edits.json`, written by `rushes edits leave-out`) is no measure for the rest. An exposure jump of 0.6 seconds or more that moves the subject and the room together and then comes back counts too, so a piece does not flare up mid-sentence. A median filter rejects flashes. The correction holds between changes and interpolates across ramps, using refined scene boundaries for abrupt changes. The curve keeps sub-white luma below white and limits the lift at or below code 32 to five levels in 8-bit video. Chroma shifts by at most five levels per channel.

The highlights in the recording limit how far Rushes lifts the light. A window that is white in the reference may turn white again. When the subject, the room and the highlights all dim by the same factor, as in an opening faded by a programme, Rushes can restore light and colour together with one gain. The same goes the other way round when the darker part is longer. Rushes uses a curve when it gives a closer match or the levels are too close together to tell the gain.

**Another person.** If the person changes and the room stays the same, Rushes leaves the light alone. A different person may be in the chair, or a lamp may have changed the light on them alone. When the room changes too, its darker and brighter walls can tell how much the light changed. Rushes tries the correction on the saved pictures and checks every pixel in the face and clothing area. Even a small button or a print that appears in just one of those pictures counts. If a facial feature moves a little, Rushes lines up the two faces only when the light and shade show one clear match. If the correction would lose detail, turn a colour white or take part of the same face further from the reference, Rushes tries the earlier exposure curve. If that fails the same check, it keeps the recorded light. The choice holds for the whole stretch, so a brief reflection cannot cause a flash. Rushes tells you which part it protected and when. The check can miss detail between samples or too small to see at this size.

**Windows and white.** Rushes leaves window pixels out of the wall in both parts, including a window with just one colour at its limit. It compares each wall pixel with the same spot in the reference picture, so a patch of shade, whiteboard or strip of trim is compared with itself. If the two parts have no clear wall in common, Rushes leaves the light alone and says why. Rushes measures each separate bright area that loses detail, including each pane of a divided window. A change in a window alone can trigger a warning without changing the light on the rest of the picture. Only a place that is at the top of the range in all three colours is white: a cream wall, a pale blue board and the folds of a curtain are bright, and keep their detail and colour. A window that is white in the reference does not hold the lift back. Light that a lift brings over the end of the range takes exactly as much colour with it as in a camera, softly: a window that is white in the reference comes back white and not cyan, and a sky or a mint window that has a colour there keeps it.

When the darker part is the longer one, the bright part comes down to it, but what is blown out stays white. It comes down only where the darker part has no white of its own and shows all of those places at one level (within 13); a wall and a window that are both blown out are not told apart, so both stay white and the difference is named.

On made footage (a window, a wall, a grey card, skin, a shirt; exposures up to a stop and a sixth under, and three grades) a darker part that is made brighter ends up within 6 of 255 of the other part, in every channel of each of them, with light, mid and dark skin and with blue, pale blue and white shirts. Black clothes can end up 10 off, and black in a part two stops under 12. A bright part that comes down is less exact, because what was close to the end of the range has lost something for good: at two thirds of a stop over, a grey card or a wall can stay 15 off, and at a full stop over a card 21 and a wall 35. A white shirt stays white or close to it, up to 75 brighter than beside a long part that is one stop darker, and more beyond that. The same shirt can make a darker part lead that lasts half as long (see above), with the same result. A warning can name a shirt as the reason a stretch kept its light.

`tests/test_light_against_main.py` compares the delivered colours with the earlier light matching, surface by surface. It measures both the distance from the good exposure and the difference between the two parts. It checks 200 rooms for flashes and larger visible steps left without a warning, then checks them again with shaded faces, buttons and prints two to six pixels wide, boards, trim and coloured windows. The test allows more room for surfaces that have already lost detail. Where only the light on the person changed, Rushes leaves the whole picture as recorded.

**A step that stays.** What matching cannot even out in the room, in a window or in the light on a person is named in this step, before the video is made: the time in the recording and what differs. The limits are 13 levels for the room or a window, 18 for the person and 6 for a tint, measured against the part that leads its view and between colours as a screen shows them. A fade from or to black is no step; a long rise out of black that ends in a cut to other light is not always told from one. The longest three are said, in the app and in the terminal; all of them are in `work/picture.json` (`steps`). A window is named also when it is the only thing that changed. A plain backdrop that is brighter or darker is named too, with the note that this light was not matched, if the person before it changed by about the same factor, however dark the face or the clothes are; so is a person whose own light alone changed there. Another wall behind the same person is no step. To do without such a part: `rushes edits leave-out <take> 0:00-0:14` (one undo takes it back). The times it gives fall on whole frames. Rushes stops reporting the part you removed and still checks any part that plays under a sentence you kept. A change of clothes alone does not count as a step. Rushes also checks for a tint left on the face or shirt after matching. With `picture.exposure = "off"`, a strength below 1 or no stops allowed, nothing is reported: that is a choice. A window that turns darker than the wall can make a view look like another one; then its light is neither matched nor named.

**Time.** Only the stretches that are corrected go through these filters (at most six in one graph; with more of them, short gaps go along), and a curve without a tint needs none of them. These timings exclude the extra colour limit for a face or shirt that lost detail in the reference. On a 4-core processor at 1080p each corrected frame takes 3 to 4 ms longer than with the curves alone, 5 ms in 10 bit. With x264 at `medium` a whole 8-bit job with a third corrected takes the same time within what can be measured (1 %). With all of it corrected those milliseconds are 3 to 4 % of a frame, and single runs came out between 6 % less and 10 % more. A 10-bit one with a third corrected takes 6 to 14 % more processor time. That is over the goal of 5 %. So is a very fast encoder (x264 `ultrafast`, which stands in for a graphics card here; no card was measured): about 10 % when a third of an 8-bit video is corrected and 22 % when all of it is, and in 10 bit 27 % and 70 %. A long ramp needs a correction for every step of its light and takes about a fifth more. `scripts/bench_light.py` measures it.

Light is matched only within a view the camera holds still. A handheld or walking shot keeps the light it was recorded in, so sun and shade pass as they were.

In `work/picture.json`, each camera role records references and reasons under `setups`. Each stretch gives its setup number (zero for uncertain views) and take times. Start and end values give stops, gamma, U, V, the even gain and the white point (the light that becomes white; plans from before it have five values). The before and after values summarize proxy measurements before and after applying the planned curve. They exclude other grades, compositing and delivery compression.

[QA](qa.md) combines the plan with the light samples in `work/analysis.json` and the final edit. It compares subject brightness only at cuts within one known setup. During a freeze, both QA and render use the held source frame. Source-range caches hold ungraded pixels. The renderer selects the correction by the original frame even when a window starts partway through a processed piece.

## Status

**Simple.** Layout, fit, denoise, LUT, eq and exposure matching are implemented. Background blur and skin evening are their own stages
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
| MediaPipe | Apache-2.0 | Face and person masks, in the [matte](matte.md) stage. |
| SAM 3 | Meta custom licence (commercial use allowed with a prohibited-use list) | Plugin only. |
| MatAnyone 2 | S-Lab 1.0, non-commercial | Plugin only (`plugins/rushes-matanyone2`, opt in with `plugins.allow`). Never a default. |
| Video Depth Anything | Apache-2.0 (Small); Base and Large CC-BY-NC | Depth for background blur, in the [bokeh](bokeh.md) stage. Small only in core. |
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
| `picture.exposure` | `"auto"` | Use `auto` for automatic matching and take-wide lift, `match` for matching only or `off` to disable both. |
| `picture.exposure_strength` | `1.0` | Strength of the camera correction from 0 to 1. |
| `picture.match_max_stops` | `0.9` | Limit on the exposure adjustment in stops when matching. |
| `picture.plugins` | `[]` | Reserved, keep empty: `bgblur` and `skin` are now `bokeh.enabled` and `skin.enabled`. |
| `render.width`, `render.height` | `1920`, `1080` | Canvas size. |

## Inputs and outputs

- Rushes reads `work/ingest.json`, `work/analysis.json` and the time cuts in `edits.json`. For time cuts it also reads `work/edl.json` to see which pictures still play.
- `work/picture.json`: layout, fit, filter lists, exposure measurements and reasons by role, canvas size, picture-in-picture geometry and camera offset (`plugins_skipped` is always empty).

## GPU and hardware

CPU: everything here is an ffmpeg software filter. The models that use a GPU run in their own stages: [matte](matte.md), [skin](skin.md) and [bokeh](bokeh.md).

## How to drive it

```
rushes run <take> --profile screen-tutorial --only picture
rushes run <take> --profile talking-head --set picture.denoise=light --set picture.eq=contrast=1.03 --only picture render
rushes run <take> --profile vlog --set picture.lut=./looks/warm.cube --only picture render
rushes run <take> --profile screen-tutorial --set picture.pip_corner=top-left --set picture.pip_size=0.18
```

## How to update the tool

Registry ids: `ffmpeg`, `colour-science-ffmpeg-lut3d`, `birefnet`, `mediapipe`, `skin-retouch` (built into Rushes, see [skin](skin.md)), `sam-3` and `matanyone-2` and `gyroflow` (plugins).

```
rushes deps check birefnet mediapipe
rushes deps bump birefnet
```
