# Thumbnail compositor brief

The thumbnail compositor draws a completed creative brief. It does not pick a frame, create a matte, write a headline, choose a
background, or infer a layout. Those decisions must already be present in a `rushes.thumb-brief/1` JSON document.

Render a brief with:

```bash
python -m rushes.thumbs.compositor brief.json thumbnail.png --sizes 1280,320
```

Paths are relative to the brief. The command writes the full-size image plus `thumbnail_1280.png` and `thumbnail_320.png`.
`render_brief(brief, base_dir=...)` provides the same renderer to Python callers and returns a `RenderResult` containing a PIL RGB
image and quality metrics. Pass `strict=True` to turn hard quality-gate failures into `BriefError` exceptions.

## Brief reference

Unknown keys are errors at every level. Coordinates and sizes are full-resolution pixels unless noted otherwise. RGB colour arrays
use floating-point values from 0 to 1.

- `schema` must be `rushes.thumb-brief/1`.
- `canvas` contains integer `width` and `height`.
- `plate` contains `file`, `flip`, normalized `anchor`, positive `zoom`, `tone`, `saturation`, `contrast`, optional `brightness`,
  `vignette`, optional `vignette_scale`, and `darken_pools`. Each pool has `cx`, `cy`, `rx`, `ry`, and `k`. `crop_inset` is an
  optional normalized left/top/right/bottom crop. `resize_steps` selects `combined` or the two-pass `cover_then_zoom` resize.
- `subject` contains `rgb` and `alpha` files (PNG or NumPy arrays), a `[x,y,width,height]` `crop`, `scale`, horizontal `squeeze`,
  source `head_anchor`, destination `placement`, and `flip`. Alpha data is supplied by the caller; the compositor never runs a
  matting model. Source-frame sides that remain visible after placement are measured by the four-side edge gates below. A
  bottom-touching subject is deliberately placed 2% beyond the canvas.
- `subject.retouch` controls frequency-separation blemish healing, cheek-redness reduction, and optional lower-frame fingertip
  removal. It contains `enabled`, `strength`, and optional `remove_intruders` (default true: skin-coloured blobs entering from the bottom edge well below the chin, such as a fingertip, are healed). The skin zone comes from face landmarks. It excludes eyes, brows, lips, nostrils, and a narrow nose ridge/tip region while retaining the alar sides and adjacent cheeks; beard, hair, and dark pixels remain excluded. With no landmarker or no face nothing is retouched.
- `subject.grade` controls the explicit black point and floor, S-curve, face ellipse, local contrast and warmth,
  skin vibrance, face-local and eye/mouth sharpening, and body/shirt darkening, saturation, curve, and colour
  cast. Ellipse regions contain `cx`, `cy`, `rx`, and `ry` in source-crop coordinates. Optional
  `subject.grade.match_plate: {"strength": 0..1}` is off by default. It applies a bounded delta after the explicit grade: body
  exposure and Lab colour cast move toward the local plate while the face ellipse is excluded from measurement. Gain is clamped
  to 0.8–1.25, Lab shifts are bounded, and an out-of-range purple/magenta face hue rotates at most 60% toward the natural skin
  range. The delta applies to the whole subject and never targets an absolute face brightness; gain is reduced if needed to retain
  the skin-clipping limit.
- `subject.rims` contains `side` (`-1` or `1`), `hot` and `cool` colours, one or two `opacity` values, and optional rim width,
  power, colour bounce, and bounce direction. On the head (everything above the chin line) the rim keeps its brightness but
  loses its hue, so a coloured rim never tints hair or skin purple or blue; clothes keep the coloured light.
- `subject.edge_cleanup` controls optional guided alpha refinement, multilevel foreground colour estimation, cool-edge skin
  recolouring, inner edge-band darkening, plate light wrap, and the contact shadow. Foreground colour estimation needs the `thumbs`
  extra. `edge_px` re-centres the matte's soft ramp on its 0.5 contour, that many pixels wide at the output scale (the assembler
  sets 1.5 px below 1440p, 2 px above): a model matte scaled up to the subject carries a ramp tens of pixels wide that still holds
  the source background, which reads as a pale halo and a pasted-on edge on a new plate.
- `panel` is optional. It contains `file`, pixel `crop`, `tilt` in degrees, `perspective`, destination `x` and `y`, output `width`,
  and a `glow` colour. The compositor applies the reference UI lift, local contrast, saturation, rounded mask, gradient border,
  perspective, shadow, and glow.
- `headline.order` is `behind` or `front` relative to the subject. `tuck: true` is valid only for behind-subject type. Every entry in
  `lines` has `text`, `y`, either `x` or `align`, `max_width`, `start_size`, `style`, `glow`, `extrude`, `depth`, and `stroke`.
  `style` is `white`, `hot`, `cyan`, or an object with custom `top` and `bottom` gradient colours.
- `output_sizes` lists the output widths written by the command-line interface.

The returned metrics include `skin_clipped_fraction` (inner-face pixels with a channel at or above 252),
`subject_match_gain`, `subject_match_cast` (Lab a/b delta), `subject_straight_vertical_edge_px`,
`subject_straight_horizontal_edge_px`, `subject_bottom_gap`, `subject_bottom_contact_fraction`, `text_block_area_fraction`,
`text_block_width_fraction`, `text_block_height_fraction`, `plate_text_contrast`, one `text_visible_fraction` per line,
`text_clipped`, `min_text_height_px_at_320`, `subject_bleeds_off_frame` (the head, everything above the chin line, leaves the
canvas at the top or a side; shoulders running off the bottom are the intended bust framing), and `edge_halo` (mean luma, 0-255, by
which the composite within 6 px outside the subject's contour is brighter than the plate). The vertical-edge metric is the longest run of
full-canvas rows whose placed subject alpha crosses 0.5 at nearly the same x coordinate (within 3 px) along a placed source-frame
side, excluding transitions within 1.5% of either canvas side. A run at least 12% of canvas height is the
`subject_vertical_edge` hard-gate failure. The horizontal equivalent excludes the canvas top and fails at 12% of canvas width.
The bottom gate requires alpha on the final row across at least 90% of the broad lowest part of a bottom-touching subject. Skin
clipping above 0.5% and clipped type are also strict-mode failures. A behind-subject line's visible fraction accounts for the
subject alpha occluding its glyph mask.

## Staged scenes

`rushes.thumbs.staged` composes the staged-scene candidates ([thumbnails](thumbnails.md#staged-scenes)); it does not
use a brief. `compose_scene(scene, person, words, side)` and `compose_before_after(before, after, words)` return the
image, the text, subject and face masks and the metrics; `checks()` returns the staged gates.

- **Scene.** Cover-fitted to the canvas. The side the person takes is the concept's unless the scene's saliency is
  more than 1.35 times higher there than on the other half.
- **Placement.** The real cut-out (frame RGB and matte, never generated or reshaped) is scaled so the face box is
  36 % of the canvas height, its centre 27 % in from the near side, the face top at 27 % (40 % with words above it).
  The bust runs off the bottom edge (lowered when the cut-out would end above it); a soft drop shadow (35 %) falls on
  the scene away from the light.
- **Edge cleanup** (sizes follow the face width): the crown outline is smoothed with a morphological opening, the
  matte ramp tightened, and the colour in an edge band (out to 9 % of the face width) replaced with the colour just
  inside it, its lightness capped there, so a backlit window kept in the matte does not show as a glow.
- **Light.** The key direction comes from the bright end of each side of the scene, the key colour from its brightest
  pixels, the ambient from the scene around the person. Lab a/b move 22 % of the way to the ambient (at most 8), L*
  25 % (at most 10), plus a +/-6 L* shading across the person and a key-side rim; the face takes 45 % of the colour
  and exposure moves and 60 % of the shading, and
  its 99.5th-percentile L* is pulled back under 92 so it never burns out. A light wrap blends 22 % of the blurred scene
  into the outline, not on the face.
- **Texture.** Match the sharpness and grain of the cut-out to the plate outside the face. A person who
  meets the ground inside the picture casts a contact shadow there.
- **Type.** Set at most two lines of Inter Bold (OFL, bundled) with −3.5 % tracking above the person or
  across the top. Compare white and deep navy by the weakest line's contrast at 320 px. If neither reaches
  4.5:1, try a gradual shade behind white letters and keep it only if contrast improves.
- **Before/after.** Two cover-fitted panels with a white seam (0.6 % of the width), the words centred near the top.

Metrics: `face_box`, `light_direction`, `light_match`, `face_clipped_fraction`, `face_lightness`, `edge_halo` (as
above), `face_covered`, `font_size`, `lines`, `pill`, `text_px_at_320`, `text_contrast_320`, `text_box`, `words`.

## Assembler

`rushes.thumbs.assemble` converts a `rushes.thumb-creative/2` document plus a full-resolution frame, its head-and-shoulders
alpha, optional MediaPipe face landmarks, and plate/panel assets into this complete brief. It derives the crop from the matte,
sizes the subject from the detected head, places the eyes on the upper-third line, fits Anton headlines into the opposite column,
and writes crop-relative subject PNGs under the requested work directory. With no landmarks it uses a documented matte-height
fallback and reports that fallback in `AssembleResult.notes`.

Optional panels are fail-closed: `choose_panel_crop` requires OCR, rejects likely personal data or credentials and uncertain large
text, and then selects a sharp, dense 16:10 source region at least 1200 pixels wide, preferring tighter crops (40-75% of the
widest) so the panel shows fewer, larger elements. The compositor keeps the panel's own tones and colours; it adds only
local clarity. A rejected panel is omitted from the brief and
the reason is returned in `notes`. `plate_usable(path)` rejects a plate when a dark corner wedge survives its safe inset.
`plain_brief` provides the deterministic one-title, subject-right, first-plate fallback.

For development comparisons, `python scripts/thumb_compare.py auto.jpg reference.png [--brief brief.json] [--landmarks]` prints
side-by-side type, face, plate-contrast, source-edge, and bottom-contact measurements. It is diagnostic, not a product gate.

## Short example

```json
{
  "schema": "rushes.thumb-brief/1",
  "canvas": {"width": 1280, "height": 720},
  "plate": {
    "file": "plate.png", "flip": false, "anchor": [0.5, 0.5], "zoom": 1,
    "tone": 1, "saturation": 1.15, "contrast": 1.1, "vignette": 0.25, "darken_pools": []
  },
  "subject": {
    "rgb": "person.png", "alpha": "person-alpha.png", "crop": [0, 0, 900, 1080],
    "scale": 0.7, "squeeze": 0.96, "head_anchor": [450, 260], "placement": [900, 250], "flip": false,
    "retouch": {"enabled": true, "strength": 0.8},
    "grade": {
      "black_point": "auto", "s_curve": 0.38, "skin_vibrance": 0.12,
      "face": {"cx": 450, "cy": 260, "rx": 180, "ry": 230},
      "face_local_sharpen": 0.22, "eye_mouth_regions": []
    },
    "rims": {"side": 1, "hot": [1, 0.5, 0.2], "cool": [0.35, 0.8, 1], "opacity": [0.45, 0.3]},
    "edge_cleanup": {"band_darken": 0.08, "contact_shadow": 0.5}
  },
  "headline": {
    "order": "front",
    "lines": [{
      "text": "THE RESULT", "x": 40, "y": 50, "max_width": 680, "start_size": 220,
      "style": "hot", "glow": [1, 0.35, 0.08], "extrude": [0.45, 0.08, 0], "depth": 16, "stroke": 10
    }]
  },
  "output_sizes": [640, 320]
}
```
