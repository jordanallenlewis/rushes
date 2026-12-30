# camoverlay

**Layer:** picture (after skin, before captions)

## What it does

Places the camera over the primary rush (the screen recording) in a bottom corner, for screen formats. On in the
`screen-tutorial` taste, off elsewhere. When it is on, `picture.layout = "pip"` becomes `single`: this stage places
the camera instead.

- **Camera**: the take's camera rush (`ingest.cam`). A take without one is skipped with the reason `needs a camera
  rush`: the screen is never drawn over itself. When skin has a retouched camera piece, the rounded, circle or cut-out
  card and its morph read that piece; bokeh is reserved for the full-frame face body and never enters the card.
- **Framing**: one static crop round the median face box over every visible overlay span of the analyze face track (a camera framing, not a tracker,
  so it never wobbles), sized relative to the face: the face is `face_share` (default 50 %) of the height of a 16:9
  rounded frame, 42 % of a circle; the cut-out takes a wide crop from above the head down to the bottom of the picture. Without a face track
  (analyze skipped, no face engine) the whole picture is used.
- **Corner**: with the default `consistent = true`, `corner = "auto"` chooses the duration-weighted calmer bottom
  corner once over the whole take. Each sentence group's two bottom corners are scored on the screen under them (edge density plus 4 x frame
  difference, 4 samples a second, 480 px wide, mapped through `picture.fit`). All groups are scored in one decode of
  the screen, which stops after the last kept piece; a screen that cannot be read is recorded in `score_error` and
  every corner counts as calm. Short-lived screen changes never move or hide the card. Only continuous obstruction
  for at least 20 seconds (or the larger `min_dwell`) may move it, between sentence groups, through a recorded cubic
  eased transition. With `consistent = false`, the legacy per-group yaw, busyness, dwell and `hide_busy` decisions
  remain available. An explicit
  `bottom-left`, `bottom-right`, `top-left` or `top-right` pins the card: busyness neither moves nor hides it. `left`
  and `right` are aliases for the corresponding bottom corner.
- **Size**: the rounded and cut-out overlays are `size` of the frame width across; the circle is 0.7 x that, about the
  same area as the rounded frame.
- **Taste Library**: `rounded` (default; an analytic anti-aliased rounded rectangle with a faint 1.5 px inset ring at 1080p
  and a two-layer soft shadow), `circle`, and `cutout` (the person without the room, from the matte stage's alpha,
  standing on the bottom edge; its shadow is cast from the filled silhouette but fades out inside a real gap between
  arm and body, so the room seen there never turns into a dark patch). Under consistent geometry, one missing visible matte makes the whole take use the
  same rounded fallback rather than changing shape or size between groups. `keep_foreground = "auto"` unions the
  matte stage's cached stationary attached-object mask (for example a desk microphone) into the cut-out alpha. On the
  cut-out's soft edge the camera saw the person mixed with the room behind them (`I = a F + (1 - a) B`), so its
  straight colour would carry the room onto the screen: a bright window through motion-blurred fingertips, a pale rim
  round hair and shoulders. The room behind the edge is filled in from the room visible beside it and taken out, the
  edge colour kept physical and within the luma range of the person nearby, and a subject-side edge sample the matte
  left too translucent for what the camera shows (a dark, blurred hand over a window) is raised toward the least alpha
  that explains it: the bokeh composite's edge physics. That raise is one smooth, monotonic remap of the matte (a
  lift in log-odds, spread over the edge and fading in from alpha 0), so a motion blur keeps its gradient and gains no
  hard step where the raise ends. With [Best edge](matte.md#best-edge), Rushes also samples colours just
  inside the speaker's outline, starting with the nearest solid areas. These colours limit how much of a
  tint the old room can leave on a soft edge. Only the cut-out drawn over the screen or B-roll gets this
  correction. It leaves the opacity unchanged. Opaque and clear samples are never changed. The camera picture is
  otherwise only cropped and scaled; a face is never generated or altered (ADR 0010).
- **Captions**: rounded and circle cards retain the reserved-band lift. A cut-out remains bottom-anchored; centred
  captions that miss it horizontally do not move, and colliding captions use one sideways or narrower layout for the
  continuous cut-out span. Only when the configured size leaves no such lane is the cut-out scaled down, still on the
  bottom edge.
- **Over B-roll** (`screen+cam` spans): the card belongs to its B-roll shot. Where the shot fades in or out, the card
  fades with it (the span's `fade_in` / `fade_out` and curve as the overlay's alpha fade), so it never hangs over the
  dissolve at full opacity; it pops on its own only where the shot cuts to another shot. The overlay names its
  B-roll (`broll`) and qa's `broll_overlays_fade` gate checks the two opacities match on every frame of the fade.
  The card keeps off the clip's own text (#694): with an OCR engine (the `ocr` extra), each span's clip is read where
  a card can sit (`rushes.broll_text`), a corner whose card would cover a legend or a label scores as fully busy, so
  the corner choice takes the side without text, and a span where the chosen corner still covers text gets no card
  (`pieces.<id>.skipped`). `text_probe` in `camoverlay.json` says how the clips were read (`"none"`: not checked).
- **Animation**: every appearance pops in and out over `morph_s` (box styles grow from 92 % and fade; the cut-out rises from
  and sinks below the bottom edge). A deliberate consistent-placement change travels between corners with cubic
  easing and no scale pulse. Screen cuts never resize the camera.
  With `layout.transition = "morph"` the card grows into the full-frame beats that [layout](layout.md) places, and
  shrinks back after them.

Skipped with a reason, never drawn as an empty frame: pieces the camera rush does not cover, and pieces where the face
track shows no face (the screen only, a camera turned away). With the stage on, `picture.layout = "pip"` is off, so a
camera that is skipped is not shown at all: when fewer than half the pieces show it, `work/camoverlay.json` carries a
`warning` and qa lists it under `notices` in `out/qa.json` (a notice, never a failed gate).

**Cost.** Box styles are cheap: the shape, ring and shadow are made once per span and reused while it is fully shown.
The cut-out reads the matte for every frame and recomputes its shadow and its edge every frame (about 0.25 s of CPU a
frame for a 4K cut-out, drawn on up to six threads; on top of the matte stage itself, which is the heavy part: see
[matte](matte.md)).
Clips are not range-cached; they are rendered again whenever the stage re-runs.

## Profile keys it reads

| Key | Default | Meaning |
|---|---|---|
| `camoverlay.enabled` | `false` | Run the stage (`true` in `screen-tutorial`). |
| `camoverlay.consistent` | `true` | Choose one take-wide crop, size and corner; only sustained obstruction may create a recorded eased relocation. |
| `camoverlay.style` | `"rounded"` | `rounded`, `circle` or `cutout` (needs `matte.enabled`). |
| `camoverlay.corner` | `"auto"` | `auto`, an explicit corner, or `left` / `right` (bottom aliases). Explicit values pin placement regardless of busyness. |
| `camoverlay.size` | `0.22` | Overlay width as a share of the frame width. |
| `camoverlay.margin` | `0.025` | Gap to the frame edges as a share of the frame width. |
| `camoverlay.face_share` | `0.5` | Face height as a share of the rounded frame's height. |
| `camoverlay.busy` | `0.05` | Corner score above which the corner under the overlay is busy (range 0..5: edge density + 4 x frame difference). Used only by `auto`. |
| `camoverlay.calm_ratio` | `0.5` | The other corner must score below this share (0..1) of the busy one. Used only by `auto`; it is a ratio, not a pinning control. |
| `camoverlay.min_dwell` | `4.0` | Seconds in a corner before a move (`consistent = true` enforces at least 20 seconds). |
| `camoverlay.hide_busy` | `0.25` | With `consistent = false`, both corners above this duck the overlay out for that group. |
| `camoverlay.morph_s` | `0.35` | Seconds of the pop in and out. |
| `camoverlay.shadow` | `true` | Soft drop shadow. |
| `camoverlay.keep_foreground` | `"auto"` | For cut-outs, keep and temporally clamp a cached static mask of attached foreground objects; `off` leaves the matte unchanged. |
| `render.width`, `render.height` | `1920`, `1080` | The overlay is drawn at the master's size. |
| `picture.fit` | `"pad"` | How the screen sits in the frame (for corner scoring). |

## Writes

- `work/camoverlay/cam-NNNN.mov`: one alpha clip per span (consecutive sentence groups on one corner in one style):
  ProRes 4444 with a 16-bit alpha plane, BT.709 tagged, exactly the span's frames at the output rate, the size of its
  box.
- `work/overlays/camoverlay.json`: each clip registered with `overlays.register` (kind `camera`, `z = 10`, box = the
  overlay plus room for its shadow, in output time). The render composites it in its window; graphics and captions ask
  `overlays.boxes_between` and keep clear of it. Cleared when the stage starts.
- `work/camoverlay.json` (`rushes.camoverlay/1`): per piece (drawn with its style, or skipped with a reason), per
  sentence group (times, corner scores, corner and placement reason), the framing crops, the overlays, and when they apply `warning`
  (camera mostly lost), `score_error` (screen unreadable), deliberate `geometry_changes`, and cut-out
  `alpha_stability`. Its inputs are keyed on `matte.json`, which changes
  whenever the matte stage's alpha files can.

QA adds `overlay_geometry_stable` (one size and position except recorded eased changes), `cutout_bottom_edge` (every
cut-out reaches the registered frame bottom), `cutout_edge_steps` (the drawn cut-out edge adds no hard alpha steps to
its matte; measured on every drawn frame and recorded per overlay as `edge_steps`) and, for a foreground-clamped cut-out, `overlay_alpha_stable`
(static-region frame-to-frame alpha change at most 0.002).

## How to drive it

```
rushes run <take> --taste screen-tutorial
rushes run <take> --taste screen-tutorial --set camoverlay.style=circle --only camoverlay render
rushes run <take> --taste screen-tutorial --set camoverlay.corner=bottom-left --only camoverlay render
rushes run <take> --taste screen-tutorial --set matte.enabled=true --set camoverlay.style=cutout
rushes run <take> --taste screen-tutorial --set camoverlay.consistent=false --set camoverlay.min_dwell=8 --set camoverlay.hide_busy=0.4
```

## Why this way

- ffmpeg composites the clips in the render window pass; the browser is not used for the camera (DESIGN 6, round 2,
  question 8: 4x slower than real time at 4K on CPU).
- The corner choice is deterministic and tested as properties (Hypothesis): consistent mode ignores short salience
  and records every rare eased move; legacy mode never moves within `min_dwell` or mid-sentence.
- The synthetic golden still `tests/golden/camoverlay_rounded.png` guards the look (SSIM >= 0.99).
