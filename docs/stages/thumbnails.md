# Thumbnails

The thumbnails stage has one path: pick distinct real frames, matte each once, offer grounded visual inputs to a
validated creative tier, assemble deterministic geometry, and render it with the built-in compositor. It writes
`out/thumbnail_1.jpg`, `out/thumbnail_2.jpg`, and so on, plus `out/thumbnails.json`.

Presenter source frames receive the same measured, take-wide camera exposure curve recorded by the picture stage before matting and composition. Screen and context frames do not, so a presenter does not become darker merely because the shot is used in a thumbnail or cut-out.

## Flow

0. Optional: `thumbnails.subject_still` names one or more approved stills of the presenter (a deliberate thumbnail photo).
   Each is looked up (a relative path is read beside the profile that set it, then in the take folder), must be an image
   at least 540 px on its short edge, and is then scored with the picker's own gates: one face found, eyes to camera and
   open, mouth closed or smiling, lips not pursed, a sharp face, no hand over the face, and room for the whole head.
   Eye openness and face focus are taken against the take's own levels; without a usable take face, absolute levels
   apply. A still that passes is used ahead of the take's frames (one candidate per passing still, the remaining
   candidates from the take) and goes through the same matte, grade and compositor path; the face is the real face and
   is never generated or reshaped. A still that fails is left out. Every still's verdict, hash and reason is in
   `thumbnails.json` under `subject_stills`, and each item's `subject_source` says whether its face is a still or a take
   frame and why.
1. `pick_frame_scores` searches the whole non-redacted presenter take. Before expression ranking, it keeps only frames
   whose source face box leaves room for the whole head and hair plus side margins, and logs the passing count. Only
   when none pass does it retain the best cropped-head frames and mark them `head_cropped`. The stage then offers only the
   picks that pass `frame_flattering` (eyes open, mouth closed or smiling, face sharp; a frame whose face was not measured never
   passes) whenever any does, so a mid-word frame is never chosen over repeating a good one, and flags any card whose frame
   fails it. Picks whose expression was measured are already apart in time and expression; only unmeasured frames also
   need a minimum perceptual-hash distance (a locked-off interview camera makes every frame hash alike). If the take has fewer distinct frames than requested,
   the better frames are reused so every requested slot is filled.
2. Each selected frame goes through the configured matte engine once. The persistent cache stores its refined
   head-and-shoulders alpha and foreground, so creative or compositor work never repeats the matte.
3. Code prepares frames from the edit's own B-roll, privacy-checked main-source screen crops, and an always-available
   deterministic procedural plate. It rejects real plates that fail the dark-edge/wedge gate. Ranked 16:10 screen crops
   are selected before OCR; OCR is evaluated row by row so
   dates, times, prices, and counters are not combined into false phone numbers. Email, phone, address, credential,
   token, and uncertain large-text checks remain fail closed. Frames stay local unless frame sending is explicitly enabled.
4. The creative tier receives the title, a bounded transcript excerpt around the chosen frame, delimited on-screen
   text, frame notes, and earlier candidate headlines. Its JSON must satisfy
   `rushes.thumb-creative/2`; one call proposes six to ten grounded headline/claim/direction options plus a safe generic
   plate topic. Code discards invalid fragments, non-verbatim numerals, topic labels, and conservative word salads, then
   deterministically selects a concrete, unused fact. The model does not choose plates or panels.
   Local text models are tried before configured hosted tiers. Frames are included only when
   `thumbnails.creative.send_frames = true`; the CLI tier is always text-only.
5. With generation and `thumbnails.provider_plate` enabled, the stage generates one plate per distinct validated topic.
   Its exact logged prompt is the generic topic phrase—never a name, frame, or transcript—and is recorded with the plate
   in `thumbnails.json`. Code tries a usable generated plate first, then usable B-roll, then usable screen crops, and the
   procedural plate last. On a screen take, the first privacy-passing panel is the first candidate's hero panel; later
   candidates rotate through other passing panels when available.
6. The assembler turns the selected creative option and real image inputs into `rushes.thumb-brief/1`. Hair top comes
   from the matte and retains at least 3% canvas headroom when present in the source. A source-frame-cut subject edge is
   placed on or beyond the canvas boundary; safe crops may be flipped with a notice. Subject grading requests a restrained
   plate match. The compositor renders that brief directly.
7. The stage saves `work/thumbs/brief_N.json` beside its candidate work and records creative attempts, compositor
   metrics, independent gates and human-readable review reasons in `out/thumbnails.json`.

When no creative model answers, the result is deliberately plain: the video's title and selected real frame over the
procedural plate. It is written successfully and flagged `needs_a_look`. Missing face, landmark, matte, panel, provider,
or optional OCR support also degrades without aborting the stage; the item explains the fallback.

## Gates

The retained gates are independent of the deleted layout system:

- face present and eyes open on the selected source frame;
- source time outside every redaction window and fail-closed privacy checks for screen panels;
- smallest headline type legible at 320 px;
- no clipped skin or clipped text, no long straight source-frame edge inside the canvas, and full bottom contact for a
  bottom-touching subject;
- no unintended subject bleed;
- perceptual distance from earlier candidates.

The compositor's hard gates are clipped skin, clipped text, horizontal or vertical source-frame edges, and bottom contact. Any hard-gate failure, creative fallback, missing
face/matte, or unavailable requested panel/plate makes `needs_a_look` true with readable reasons.

## Profile keys

| Key | Default | Meaning |
| --- | ---: | --- |
| `thumbnails.count` | `3` | Number of candidates; strong frames are reused when fewer distinct frames exist. |
| `thumbnails.width`, `height` | `1280`, `720` | Output canvas. |
| `thumbnails.presenter_source` | `auto` | Prefer a face-bearing camera rush, or explicitly select `main`/`cam`. |
| `thumbnails.subject_still` | `[]` | Approved stills of the presenter, preferred over take frames when they pass the same gates. |
| `thumbnails.provider_plate` | `true` | With generation enabled, try one generated plate per distinct safe topic before real footage. |
| `thumbnails.max_candidates` | `120` | Cheap frame pool considered by the picker. |
| `thumbnails.min_phash_distance` | `10` | Minimum distance between selected source frames. |
| `thumbnails.min_eye_open` | `0.92` | Relative open-eye floor used by the picker and item gate. |
| `thumbnails.max_pucker`, `max_mouth_open` | `0.15`, `0.08` | Expression limits used by the picker. |
| `thumbnails.min_face_sharpness` | `0.85` | Relative face-sharpness floor. |
| `thumbnails.skin_finish` | `0.18` | Faint texture-preserving finish in the existing cut-out path. |
| `thumbnails.defringe_px` | `40` | Matte-edge cleanup width at 2160 lines. |
| `thumbnails.creative.provider` | `auto` | `auto`, `none`, or `cli:codex`. |
| `thumbnails.creative.send_frames` | `false` | Explicit opt-in for model frame input; text-only by default. |
| `thumbnails.creative.timeout_s` | `300` | Creative attempt timeout. |

Image generation is configured under `[generate]`. The local procedural plate is always available as the final fallback.

Legacy thumbnail layout keys removed with the direct compositor path are accepted for migration, ignored, and reported
once per key as warnings. Other unknown profile keys remain errors.

## Outputs

- `out/thumbnail_N.jpg`: rendered candidates in picker order.
- `work/thumbs/brief_N.json`: full compositor briefs.
- `out/thumbnails.json` (`rushes.thumbnails/2`): items, creative tier/model/attempts, offered assets, matte evidence,
  compositor metrics, gates, `needs_a_look` reasons, lane and timings.
