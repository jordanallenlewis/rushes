# thumbnails

**Layer:** derived

## What it does

Makes thumbnail candidates from real frames of the video. Each candidate uses a different template, gets a scorecard
that checks it at feed size, and the candidates are ranked: `out/thumbnail_1.jpg` is the best one. For a screen-main
take with a camera rush, the presenter comes from the camera and the screen remains as dimmed context. No face is
ever generated, restored, relit or upscaled (ADR 0010).

**Concepts follow the take's sources** (`take_sources`, recorded as `sources` on every card). A separate camera rush
means `main` is a screen recording, and a lone `main` without a face track is treated as one: those takes get the
screen concepts (`screen-grid`, `screen-callout`, `reaction-stat`). A lone `main` with a face track is a camera-only
take: there is no screen to show, so it gets face-plus-text concepts only, one per template:

| Template | Screen take | Camera-only take |
|---|---|---|
| `thumbnail/split` | `screen-grid` | `face-headline`: big face on the left, the headline on the right, over the presenter's own room blurred and dimmed |
| `thumbnail/text-behind` | `reaction-stat` | `face-number`: the edit's stat card (else a quantity spoken in the transcript), huge, beside the face over a frame of the edit's B-roll (else the blurred room; `face-keyword` when there is no quantity) |
| `thumbnail/screen-callout` | `screen-callout` | `face-close`: a closer face on the right, the copy in the top-left band, over the blurred room |

Camera-only cards carry no screen context (`context` and `context_t` are `null`, `backdrop` says what is behind the
subject) and skip the screen gates (`screen_context`, `screen_grade`, `callout_clear`). Every card has the
`concept_matches_sources` gate.

**Copy is required, and it comes from the edit first.** Every candidate gets 2--4 words, in this order: the
configured text; the edit's own beats (`rushes.thumbs.beats`): the stat cards and callouts of `graphics` (title plus
the first clause of the subtitle, `+2°F since the 1800s`; a subtitle `colder: the last ice age` also gives the line
that names its reference, `Ice age: ~10°F colder`; a lone number such as `1/5` when the combination is too long), the
title card and end card titles (a leading article dropped to fit), then phrases the captions accent
(`captions.accent_numbers` / `accent_words`), the ones with a number first; then the model tier's lines from
`package`; then transcript phrases and the deterministic angle lines, but only those with a number or a hook word
(`thumbnails.hook_words`). A bare transcript fragment ("Planet has seen") is the very last resort and fails the
`text_not_raw_transcript` gate. **A line must stand on its own** (`rushes.thumbs.beats.stands_alone`): a bare
number, date or era with no claim (`1/5`, `19th century`, `2023 was the year`) and a comparison with no reference
(`~10°F colder`: colder than what?) go after every line that carries its own claim or comparison, and fail the
`text_stands_alone` gate when used. The number slot (`face-number`, `reaction-stat`) takes the first stat-card line.
A lower third (the speaker's name and role) and an end card's credit line are never used, nor any line with a lower-third
word or a `thumbnails.banned_words` word: a thumbnail never names the speaker or an organisation, so it implies no
endorsement. A line that repeats a title word is left out (the thumbnail complements the title); a number may repeat. `text_source` says
which (`configured`, `beat:stat-card`, `beat:callout`, `beat:title-card`, `beat:end-card`, `beat:accent`, `local`,
`hosted`, `transcript`, `rules`). A slot left without any copy fails the stage with the reason and the fix; an empty headline
is never shipped.

**Backgrounds use the edit's own visuals.** When the edit has B-roll (`work/broll.json`), the most colourful, detailed
frame of each insert the edit actually shows (sampled across `clip_f0..clip_f1`) is found, and
`thumbnails.broll_backgrounds` camera-only concepts (default 1: `face-number` first, then `face-close`, then
`face-headline`) put B-roll behind the subject. Line and frame are paired by meaning first: among the strong frames (at least 0.6 of
the edit's best), one whose insert agrees with the line (`+2°F since the 1800s` on a warming map) wins, then the one
the edit shows at (or within 3 s of) the line's beat, then the stronger. A frame never says the opposite of the line
("colder" on a warming map); the B-roll slot's line is chosen to agree with the strongest frame when one does. When
nothing suitable fits a slot's line (every frame contradicts it, or only one much weaker than the edit's best does),
the B-roll moves to the next slot. Up to `thumbnails.broll_backgrounds_max` (default 2) thumbnails show B-roll: a
slot whose room is dim or flat (`thumbnails.dim_room_luma` / `dim_room_detail`) takes an unused frame that fits its
line and beats the room. **No burned-in text:** OCR reads the frame (a timestamp, a legend, a title); it is cropped
at most 1.6x in to leave every word out, and a frame that still shows text gives way to the next one
(`background_no_text`). The frame is cover-fitted, lightly softened and darkened toward the text side. The
others use the presenter's room (blurred and dimmed); the flat brand surface is only for a slot without any frame.

1. **Pick frames** (`rushes.thumbs.pick`). Presenter frames come from the kept pieces only. With
   `thumbnails.presenter_source = "auto"`, a camera rush with an analyzed face is preferred when the main rush is a
   screen recording; `main` and `cam` select a role explicitly, with a safe fallback to main. With a face track from `analyze`,
   each face sample gets an eye-contact score measured against the take's **median** head pose. That handles a camera
   beside the screen, where "looking at the viewer" is the pose the speaker holds most, not yaw 0. The whole kept take
   is searched, with dense samples around word gaps and sentence ends from `work/words.json`. Decoded samples are
   checked for open eyes, mouth aspect ratio (inner-lip gap / mouth width), smile, jaw opening, inner-brow distance and
   brow lowering against the take's neutral baseline. MediaPipe blendshapes (`jawOpen`, `mouthSmile`, `browDown` and
   `browInnerUp`) take priority when present; landmark geometry is the fallback. A blink, MAR above 0.12, `jawOpen`
   above 0.25, or furrowed brow is rejected. Closed-mouth smiles rank first, then confident closed-mouth neutral eye
   contact. If every normal gate leaves nothing, the last resort may relax brow, blink and eye-contact gates across
   the take's bins and pauses, but it still takes the best closed mouth and never returns a mid-syllable frame. The
   recorded audit for every decoded candidate includes MAR, jaw, smile and brow
   measurements. Before any face or expression measurement, every tracked/pause candidate is decoded at no more
   than 320 px wide and ranked by Laplacian sharpness, motion against its neighbours, mean luma and clipped
   highlights/shadows. At most three candidates per analyzed shot and transcript sentence, and
   `thumbnails.max_candidates` overall (default 48), enter the expensive pass. This low-resolution decode uses CUDA
   or VAAPI when the detected hardware and `hardware.accel` allow it, and silently repeats in software when hardware
   decode is unavailable. The reduced frames are then read at 960 px in a sequential decode. If they cannot satisfy
   the unchanged eyes-open, mouth-closed, sharp-face and pose gates, each existing relax step admits another
   cheap-ranked tranche before loosening its recorded limits. Each frame is reduced on arrival to its measurements,
   so memory stays flat; the decoder uses the stage's CPU share, since render and qa can run beside it. Without MediaPipe, YuNet eye openness still applies and unmeasured expression fields are recorded.
   A take with no face gets sharp, well-exposed frames, preferring pauses. When the presenter comes from the camera,
   a sharp, active main-rush frame supplies the screen context independently.
2. **Skip redacted moments.** A frame whose time falls inside a window of `work/redact.json` (on-screen secrets the
   scan stage found) is never a candidate. The windows are mapped from output time back through the cut, and they
   apply to every rush at that moment (deliberately over-excluding). If every frame is excluded, the candidates are text layouts on a plain
   surface, with the reason recorded.
3. **Cut out the subject** (`rushes.thumbs.cutout`). The first-choice still for every slot is carried in one lossless
   multi-frame clip and sent through one matte engine call, so a remote worker starts one job and loads its model
   once. Only later frame retries use single-still calls. The batch prefers the worker's high-resolution matte model
   and otherwise uses its portrait model. Per-thumbnail failures still fall back to text layouts and retain the
   existing degraded-model notice. With
   `matte.enabled = false` the cut-out stays on this
   machine (a remote worker is never asked); with matte on, `hardware.remote*` apply as for the matte stage. The edge
   is decontaminated from an inner-neighbour foreground estimate, pulled in by roughly 1--2 pixels at 4K, and lightly
   feathered so a bright source background does not leave a halo on dark artwork. A subtle thumbnail-only finish
   pulls blotch-scale (8--25 px at 4K) Lab L*/a* deviations 60--70% toward the regional skin mean while retaining the
   high-frequency layer. Eyes, brows, lips, beard and dark high-frequency stubble below the nose are protected. No
   face is generated, restored or relit.
4. **Compose** (`rushes.thumbs.layout`). Rushes computes the geometry: where the frame, the scrim, the callout card,
   every word and the subject go. The template supplies the look. The frame is scaled to cover the canvas and zoomed
   toward the template's face size. A camera presenter is mapped onto the canvas as the large subject while the
   dimmed screen frame stays behind it. Every concept identifies the video's subject: `split` uses a zoomed card/grid
   crop as a blurred, dimmed background; `screen-callout` uses a real salient screen detail with a circle/arrow clear
   of the face; `text-behind` combines a transcript-backed number/stat with supporting screen context. The full face
   stays inside the frame with margin and text/callouts do not overlap its box. **Enlargement:** the whole frame may be
   resampled (plain Lanczos, no model and no
   detail synthesis) up to 1.5x. ADR 0010 forbids generative or AI upscaling, not resampling. When covering the
   canvas would need more than 1.5x and the frame has a face, the candidate becomes a text layout on a plain surface
   with the reason recorded. Text never covers a face. If the template's text box would, the headline moves to the
   largest band clear of the face, and its scrim moves with it.
   `text-behind` tucks the headline behind the speaker (the subject layered over the text): its last line behind
   the crown of the head, or, when the crown has no room (a head near the top of the frame), in a band beside the
   face with its last letters behind the shoulder line. For each place in turn it searches the font size (from the fitted size down to half of it, or 8 % of the height), one or more
   lines, extra zoom toward the face (within 1.5x and the top of `face_range`, giving the head more room), and the
   height. A placement counts only when every letter is at most 30 % hidden, at least one letter is 5 % hidden or
   more (otherwise it is not behind anything), the first letter of every word is untouched, and no glyph lies on the
   face box: crown and shoulders only. The scrim and stroke stay, so the scorecard's OCR and contrast still apply.
   Of the picked frames, text-behind takes the one with the most headroom (the face lowest in the frame). When no
   placement holds, it lays out flat, and `depth_reason` says why.
   `screen-callout` magnifies the most detailed region of the frame that is clear of the speaker. Its crop is
   enlarged through `cutout.upscale` (Lanczos, no model), which refuses any region with a face, or any region when no face detector can run. The card is dropped when nothing is detailed
   enough to call out.
5. **Render** through the `thumbnails` port (`thumbnails.engine`). Each engine draws the candidate and a mask pass
   (each letter in a code colour), which locates every glyph.
6. **Score and research again** (`rushes.thumbs.score`, see below). A failing slot searches the next frame, context,
   screen grade, copy and layout variant, up to `thumbnails.attempts` times. Passing candidates rank first. Only when
   all attempts fail is the best-scoring failure written, with a clear `warning` in `thumbnails.json` and the run log.
   A retry only moves to frames that pass `frame_flattering` and that no other thumbnail shows, so trying another
   line never trades a good face for an unflattering or repeated one.

`out/thumbnails.json` records `timings.pick`, `timings.score`, `timings.cutout` and `timings.render` in seconds, plus
the actual `lane`: `cpu`, or `cpu + remote GPU (cut-out)`. Progress events report the same phase timings; the normal
stage heartbeat continues during a long worker job.

A frame without a face, a missing face or matte engine, or a failed cut-out all give a **text layout** (`layout:
"text"`, `face_reason` says why), never a failure.

## Templates

Built in, under `rushes/data/templates/thumbnail/`:

| Template | Look |
|---|---|
| `thumbnail/split` | The speaker and headline over a dimmed, blurred crop of a salient screen card/grid. |
| `thumbnail/text-behind` | A transcript-backed number/stat and presenter over supporting screen context. |
| `thumbnail/screen-callout` | Headline on top, a magnified card of the busiest region (never a face), the speaker beside it. |

A template is `index.html` plus `params.json`. Its `kind` is `thumbnail`, and its `layout` block gives the face
target, text box, scrim, optional callout and depth. The template loads `fonts.css` (bundled OFL Inter, or the
brand's font), `vars.js` (the scene) and `rushes-thumb.js` (the still runtime that places the elements). The template
lint checks it like a graphics template: no `http(s)` or protocol-relative assets, local references only, fonts
loaded, text and accent contrast against the scrim at least 4.5. Stills have no motion, hold or exit wrapper, so the
motion rules do not apply. The candidate is 1280x720 (`thumbnails.width`/`height`).

## Engines

| Engine | Licence | Note |
|---|---|---|
| `thumbnails/hyperframes-still` | Apache-2.0 | The template HTML rendered by the pinned, telemetry-free HyperFrames (`rushes tools install hyperframes`) as a two-frame PNG sequence: frame 1 the candidate, frame 2 the mask pass. About 3 s a candidate. |
| `thumbnails/pillow` | HPND | The same scene drawn with Pillow (no browser). Always available; the fallback. |

`auto` takes HyperFrames when it is installed, else Pillow. Playwright is not registered as an engine: HyperFrames'
pinned headless Chrome already renders the same HTML offline with page network blocked, so a second browser stack
would add nothing for stills. No generative, restoration, relighting or upscaling model
is registered, and a test checks this.

## Quality gates

Every card records these gates and their measurements under `quality`:

| Gate | Checks | Pass |
|---|---|---|
| `frame_flattering` | The picked frame (`frame_scores`): eyes measured by face landmarks and open, heavy lids included (EAR over the take's 75th-percentile open-eye level), mouth closed or a real smile (MAR not over `thumbnails.max_mouth_open` unless `mouthSmile` >= 0.5 with a wide mouth (MAR <= 0.18) and a nearly closed jaw (`jawOpen` <= 0.12): no teeth mid-word; `mouthPucker`/`mouthFunnel` not over the limit), and the face crop's focus (variance of the Laplacian on the face) against the take's 90th-percentile sharp face. The picker already rejects squints and pursed lips, ranks soft faces (and smeared, motion-blurred ones) below sharp ones and unmeasured eyes below measured ones; the gate catches a fallback. A frame set by hand passes. | `eye_open >= thumbnails.min_eye_open`, `pucker <= thumbnails.max_pucker`, `face_sharpness_rel >= thumbnails.min_face_sharpness` |
| `edge_halo` | A thin ring just inside the cut-out's edge on the finished thumbnail against the subject further in and the background just outside (90th percentile, luma levels). The cut-out pulls a light rim (wall spill, a soft light matte ramp, a rim light) to the subject's colour inside `thumbnails.defringe_px` (at 2160p) and tightens its translucent ramp. | `<= thumbnails.max_edge_halo` |
| `face_detail` | The thumbnail face's focus against the full-resolution source face resampled to the same size; the face is never enlarged (`scale <= 1`) and the frame is the source at its native size (never the master). | `ratio >= thumbnails.min_face_detail` |
| `background_filled` | Camera-only concepts: mean luma and detail (mean gradient at 320 px) of the background around the subject; a brand surface always fails. | `>= thumbnails.min_background_luma`, `>= thumbnails.min_background_detail` |
| `broll_background` | A slot chosen for B-roll shows it. | backdrop kind `broll` |
| `background_no_text` | A B-roll background shows no burned-in text after the crop (OCR). | true |
| `text_stands_alone` | The line is a complete idea: not a bare number, date or era, and no comparison without its reference. | true |
| `broll_background_matches_text` (warn-level, under `warn_gates`) | The B-roll frame does not say the opposite of the line ("colder" on a warming map): the insert's name and trigger phrases against the line's direction words. | true |
| `text_not_raw_transcript` | The copy is not a verbatim transcript run without a number or hook word (the edit's own card lines are exempt). | true |
| `text_from_beats` | While an edit beat is unused, the copy is one. | true |
| `text_no_names` | No lower-third word (the speaker's name or role) and no `thumbnails.banned_words` word. | true |

## Scorecard

Every candidate is scored at full size and at 320 px wide (the feed tile, saved as `out/thumbnail_N_320.jpg`).

| Field | Meaning | Pass |
|---|---|---|
| `ocr_320`, `ocr_168` | Share of the headline's words that RapidOCR (the `ocr` extra; models ship in the wheel, no download) reads from the 320 px tile (and the 168 px phone tile), enlarged 4x so OCR sees the detail a viewer sees. Without RapidOCR, pytesseract with the `tesseract` binary reads instead (`ocr_engine` says which). With no OCR engine both are 0 and the card fails `ocr_unavailable`, with the install hint in `ocr_fix`; an empty headline scores 0 and fails `text_missing`. Neither ever passes on a guess. | 1 |
| `contrast_min` | The worst WCAG contrast of a word's colour against the pixels **behind its glyphs**: the word box minus the glyphs and their anti-aliasing band, at the 80th percentile nearest the text. A light patch behind white letters fails even on a dark frame. | >= `thumbnails.min_contrast` |
| `words` | Words of the headline. | <= `thumbnails.max_words` |
| `face_h` | Face height / thumbnail height; `null` for a text layout. | inside `thumbnails.face_range` |
| `corner_clear` | No word reaches into the bottom-right corner (x >= 78 %, y >= 80 %), where platforms print the duration. | true |
| `greyscale_ok` | Every word keeps contrast >= 3 in the greyscale picture. | true |
| `clutter` | Share of strong-gradient pixels at 320 px. | <= 0.18 |
| `occlusion` | Most hidden letter, and most hidden first letter (text-behind). | <= 0.30, 0 |

`pass` is true when every check passes, and `fails` lists any that do not. `score` ranks the candidates:
2 x `ocr_320` + contrast/12 + face term - 4 x clutter + 1 for a pass.

## Profile keys it reads

`[thumbnails]`, `brand_values`, and the `matte` engine keys (`matte.engine`, `plugins.allow`, `hardware.accel`,
`hardware.remote*`) for the cut-out.

| Key | Default | Meaning |
|---|---|---|
| `thumbnails.count` | `3` | Number of candidates. 0 writes an empty list. |
| `thumbnails.width`, `height` | `1280`, `720` | Candidate size. |
| `thumbnails.text` | `"auto"` | A fixed string, or `auto` (distinct 2--4 word curiosity-gap copy from the best configured text tier, scored against the title for complement, length, concreteness and uniqueness). The tier is asked for at least eight options and repaired once with rejects listed. When no tier is configured, or a configured tier produces no usable set, short transcript phrases are used (recorded as `transcript`, with the model failure in `copy.json` `thumb_source.why`); model copy always wins when there is any. `edits.json` `thumbnail.text` wins. |
| `thumbnails.max_words` | `4` | Maximum words (extra words are dropped; the scorecard checks it). |
| `thumbnails.engine` | `"auto"` | `thumbnails/hyperframes-still`, `thumbnails/pillow`, or `auto`. |
| `thumbnails.templates` | the three built-ins | One template per candidate in turn. |
| `thumbnails.presenter_source` | `"auto"` | Presenter frame role: `auto` uses a face-bearing camera rush when main has no face; `main` or `cam` selects explicitly. |
| `thumbnails.attempts` | `6` | Bounded frame/context/copy/grade searches per slot before a warned best-failure fallback. |
| `thumbnails.skin_finish` | `0.18` | Strength of the subtle texture-preserving, protected-region local skin finish. |
| `thumbnails.face_range` | `[0.40, 0.68]` | Face height share that passes; the full face also needs canvas margin. |
| `thumbnails.min_contrast` | `4.5` | Minimum contrast behind the glyphs. |
| `thumbnails.hook_words` | a short list | Words that let a transcript phrase be copy (with a number, the other way). |
| `thumbnails.banned_words` | `[]` | Never on a thumbnail; lower-third words are always added. |
| `thumbnails.min_eye_open`, `max_pucker`, `max_mouth_open`, `min_face_sharpness` | `0.92`, `0.15`, `0.08`, `0.85` | Flattering-frame limits (`frame_flattering`); relaxed step by step, with a notice, when the take has too few frames at them. |
| `thumbnails.defringe_px`, `max_edge_halo` | `40`, `15` | Cut-out edge defringe band at 2160p and the `edge_halo` limit. |
| `thumbnails.min_face_detail` | `0.8` | `face_detail` limit. |
| `thumbnails.broll_backgrounds` | `1` | Camera-only concepts with a B-roll frame behind the subject (0 = never). |
| `thumbnails.broll_backgrounds_max`, `dim_room_luma`, `dim_room_detail` | `2`, `50`, `1.0` | At most this many B-roll backgrounds; beyond `broll_backgrounds`, only for a slot whose room is dimmer or flatter than these. |
| `thumbnails.min_background_luma`, `min_background_detail` | `30`, `0.3` | `background_filled` limits. |
| `brand_values.font`, `font_dir`, `accent_color` | from the brand file | Font (both engines use the same file) and the accent of the last word. |

`edits.json` `thumbnail.frame` (take seconds) puts that frame first, unless it is redacted.

## Inputs and outputs

- Inputs: `work/edl.json`, `work/ingest.json`, `work/analysis.json`, `work/thumb_text.json`, `work/redact.json`,
  `work/words.json`, `work/graphics.json`, `work/broll.json` (and the insert files it names), `work/captions.json` (all
  optional except the first two), `out/meta.json`, `edits.json`, the templates, runtime and bundled fonts, the brand
  font files (`brand_values.font_dir`), and `work/thumbs_matte.fp`: the fingerprint of the matte engine the cut-out
  uses (id, version, weights, backend class) and the concrete model behind `model = "auto"`, so a new matte engine or
  model re-runs the stage. With no face in the take no cut-out can run, and no matte engine is selected for the key.
- `out/thumbnail_1.jpg`, `out/thumbnail_2.jpg`, ...: the candidates at `thumbnails.width` x `height`, best first,
  with `out/thumbnail_N_320.jpg` (feed) and `out/thumbnail_N_168.jpg` (phone) beside each. A re-run deletes the old
  images and `out/thumbnails.json` together first, so an interrupted run never leaves an index pointing at missing
  files.
- `out/thumbnails.json` (`rushes.thumbnails/2`): one card per candidate, best first. Each card holds the scorecard,
  plus `template`, `layout` (`subject` or `text`), `depth` and `depth_reason`, `engine`, `source_t` (presenter-rush time, `null` without a frame),
  `context_t` (main-rush screen time), `subject_role` (`main` or `cam` for a subject layout),
  `cutout` (engine, coverage, boxes), `face_reason`, `callout`, `word_boxes`, `file`, `feed`, `phone`, `concept`,
  `sources`, `backdrop`, every hands-off `attempt`, and a
  `warning` when all attempts failed.
- `work/thumbs/`: each candidate's canvas files, frames and cut-outs.

`package` points `meta.json` at `out/thumbnail_1.jpg`, and `rushes publish` uploads it. Choosing and A/B testing on
the platform stay with you: look at the candidates and copy your pick over `thumbnail_1.jpg` if you prefer another.

## GPU and hardware

CPU. One matte inference and one face detection per picked frame (about 1-3 s on CPU with MediaPipe), one render per
candidate (about 3 s with HyperFrames, well under 1 s with Pillow), and OCR on 320 px tiles.

## How to drive it

```
rushes run <take> --profile talking-head --only thumbnails
rushes run <take> --profile talking-head --set thumbnails.count=6 --only thumbnails
rushes run <take> --profile talking-head --set thumbnails.text='Home server tour' --only thumbnails
rushes run <take> --profile talking-head --set thumbnails.presenter_source=cam --only thumbnails
rushes run <take> --profile talking-head --set thumbnails.engine=thumbnails/pillow --only thumbnails
rushes tools install hyperframes   # once, for the HTML engine
```

The feed tiles in `out/` serve as the contact sheet.
