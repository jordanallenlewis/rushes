# Thumbnails

The thumbnails stage picks distinct real frames and mattes each once. When this machine can run a local scene model
and a concept model answers, it then makes **staged scenes** (below): one idea per thumbnail, a generated photographic
scene, the real presenter placed in it, a few large words. Otherwise it keeps the frame-and-plate recipe: it offers
grounded visual inputs to a validated creative tier, assembles deterministic geometry, and renders it with the
built-in compositor. Either way it writes `out/thumbnail_1.jpg`, `out/thumbnail_2.jpg`, and so on, plus
`out/thumbnails.json`, whose top-level `staged` says which path made them and why.

Presenter source frames receive the same measured, take-wide camera exposure curve recorded by the picture stage before matting and composition. Screen and context frames do not, so a presenter does not become darker merely because the shot is used in a thumbnail or cut-out.

## From ideas to a shortlist

Before drawing, Rushes compares at least eight written directions in pairs. Each comparison sees the title, question,
words and layout, with no author or earlier score. `out/thumbnails.json` records the `ideas`, the evidence from the
kept edit and each win count. A silent edit can suggest a revealing detail, a close view or a moment to show without
making a claim. Automatic words must make sense on their own as a question, a claim or a number with its meaning.
“Only 10 degrees” keeps the qualifier and unit. “Other direction” and “higher baseline” need the rest of the sentence.
A pause or a new shot can separate a condition from its result. Rushes checks the sentence before taking
words from a shot, so “we expected it to cost 20 dollars” cannot become “cost 20 dollars”.
Detected scene changes keep those words with their shot even when the edit keeps several shots together.

The seven designs are a large number, two contrasting words, before and after, a marked detail, one object, a staged
scene and a frame without words. `design` identifies the composition and `layout` the renderer. Automatic choices
must differ in both idea and design. The stage keeps explicit series words and checks the resulting pictures too.

Rushes measures the finished pictures at 168 pixels wide, with room for the duration in the lower right.
Before comparisons, `one_promise` checks each rendered version once, even when there is only one candidate.
It uses the visible subject, the final words and the video title. The words must add to the title and fit the
staged scene’s claim or the passage that goes with the chosen shot. A picture can also stand alone.

Rushes tries two rounds of changes before the final selection. It can move type off a face, tighten the crop
or try another idea. Each `rounds` entry names faults, the action taken and any votes. A 448-pixel study gets a cheap
comparison first. A challenger has to pass and win both ways round at delivery quality. When picture sharing is
enabled, the judge gets one side-by-side feed image with the duration on each tile. A split vote leaves the original
in place. The `steps` timings are in seconds. Review includes the two repair rounds.

Only passing pictures reach `out/`. A score below 0.5, a lost subject, covered type or another failed check can leave
fewer pictures, even none. The report gives the reason in `summary` and `missing`. To change one result, see
[Edit one thumbnail](../how-to/titles-and-thumbnails.md#edit-one-thumbnail).

The `frames` list in `out/thumbnails.json` offers up to six ranked moments in recording seconds, inside
kept shots and clear of damaged or private spans. Rushes saves the ranked measurements in
`work/thumbs/picks.json` before applying manual choices. Changing `thumbnail.text` or an individual
`thumbnail.items` entry reuses them. A new recording, cut or privacy decision invalidates them.
Rushes checks a chosen frame for moving cross-fades and checks the eyes and mouth of each face it
finds on the frame, even if it already tracked someone else.

### Blind comparison on six recordings

The revised sets won five comparisons and tied one against `f92ecb489` on the 0.4 branch. One reader saw the
title and both sets side by side at 168 px per picture, with a duration label in the corner. The order of
recordings and the A/B assignments were random. A win required the same preference on a second sheet with
both orders reversed, before revealing the key. The questions were which set read clearly, gave a stranger
a reason to click and offered different promises the recording could keep.

| Recording | Title | Ideas | Kept | Review (s) | Result and deciding detail |
| --- | --- | ---: | ---: | ---: | --- |
| product-bottle | Will this water bottle leak? | 17 | 3 | 1.37 | Win. The lost weight and dry paper show two outcomes. |
| product-lamp | Testing a folding desk lamp | 16 | 3 | 0.88 | Win. The weak point and the folded thickness give the test stakes. |
| screen-sheet | Finding a mistake in my invoice sheet | 16 | 3 | 1.35 | Win. The marked spike draws the eye to the missed payment error. |
| screen-slow-page | Why this web page loads slowly | 16 | 2 | 1.54 | Win. The image size explains the delay. The nearly blank chart was dropped. |
| talk-bridge | Why the footbridge swayed | 16 | 3 | 0.94 | Tie. The damper count won one reading and the earlier view along the crowded deck won the other. |
| vlog-lighthouse | A walk to the lighthouse | 16 | 3 | 1.22 | Win. The closure gives the walk a twist and the padlock reads small. |

Both versions used the six [scripted recordings](../../scripts/taste/made.py), each recording's CPU profile,
the supplied words and one kept piece per view from `speak` (`crc32` of the recording name as seed).
The title above went in `meta.json`. Each version ran the thumbnails stage separately on the same 1280×720
recording with two CPU cores, 36 frame candidates, 360-line picker previews, OCR off and no models.
Review time covers both repair rounds and selection, excluding frame picking and the final ranking.

This was a development comparison. The same reader saw earlier drafts and the styles were distinguishable.
The first reading gave four wins and two losses. It exposed misplaced words and an unhelpful detail mark.
The recordings have synthetic voices and drawn scenes. The comparison measures preference on these examples.
It cannot establish audience click rates or how real presenters will fare.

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
   A thumbnail idea approved in the storyboard is a moment of a recording: that frame is the first candidate, as if it
   was chosen in Review. It is not used, with the reason in Review, when another moment was chosen in Review, when it is
   not a moment of the recording the thumbnails are made from, when something private is there, or when a still is used.
1. `pick_frame_scores` chooses only moments in the edit. The same rule applies when moving to a pause or a nearby
   frame, and to frames chosen in Review or the storyboard. Private spans, damaged frames and pictures replaced by
   holds are excluded, even when the edit keeps their audio. The picker checks the uncropped picture for black blocks
   and compares nearby frames for frozen regions and dissolves. A portrait needs room for the whole head and hair.
   The last pass still rejects blinks, half-closed eyes and cropped heads. An automatic portrait needs measured
   open eyes, a closed mouth or a smile, and a sharp face (`frame_flattering`). If no portrait qualifies, Rushes
   leaves the speaker out. A staged scene can then use the whole frame. On a locked-off camera, two distinct
   expressions can qualify even if the rest of the picture looks the same. A frame shows once:
   when the take has fewer distinct usable frames than requested, the stage writes fewer thumbnails and every card's
   `notices` says so. Only a generated scene may place the same cut-out again. Among frames with open eyes, a squint ranks lower. A smile ranks above every neutral face. Lips parted
   past a narrow gap (teeth showing) count as a grin only with a strong lip-corner lift and the jaw up (`real_smile`), so
   a mid-word open mouth with a hint of a smile is rejected like any open mouth. When no pick shows a smile, every card's
   `notices` says the take offered no engaged expression.
   The portrait order is a weighted sum of named terms (`pick.RANK_TERMS`: lens contact, open eyes, a real smile, a
   relaxed mouth, focus, and penalties for a mouth open mid-word, pursed lips, a turned head, a hand over the face).
   `rushes.thumbs.rank_fit` fits those weights from labelled frames (a `rushes.picker-features/1` cache's good frame
   over its bad ones, plus synthetic pairs), a deterministic pairwise logistic fit pulled towards the hand weights
   that keeps every term's sign, and `tests/test_thumbs_rank_fit.py` regression-tests that both orders get every
   labelled preference right. The live picker still uses the hand weights until a larger labelled set shows the
   fitted ones rank better.
2. Each selected frame goes through the configured matte engine once. The persistent cache stores its refined
   head-and-shoulders alpha and foreground, so creative or compositor work never repeats the matte. Hair gets an
   edge-aware pass on a narrow band only (`matte_head.refine_hair`): the model's soft ramp plus 12 px at 1080 lines,
   above the eye line. There each pixel's colour is unmixed between the local hair colour (from the model's sure
   foreground) and the local background colour (from its sure background), so thin strands keep their partial cover
   instead of a smeared ramp. Where the two colours are too alike (an RGB distance under 0.10), no sure sample is
   near, or a sample is not one colour (it spreads over more than 15 to 35 % of that distance: leaves and sky, a post
   behind the head), the model matte stays. Face, neck, shoulders and clear background are unchanged, and no pixel colour is
   edited.
3. Code prepares frames from the edit's own B-roll, privacy-checked main-source screen crops, and an always-available
   deterministic procedural plate. It rejects real plates that fail the dark-edge/wedge gate. Ranked 16:10 screen crops
   are selected before OCR, preferring a tighter region (fewer, larger elements) unless it holds clearly less structure;
   the panel keeps the screenshot's own tones and colours (only local clarity is added). OCR is evaluated row by row so
   dates, times, prices, and counters are not combined into false phone numbers. Email, phone, address, credential,
   token, and uncertain large-text checks remain fail closed. Frames stay local unless frame sending is explicitly enabled.
4. The creative tier receives the title, a bounded transcript excerpt around the chosen frame, delimited on-screen
   text, frame notes, and earlier candidate headlines. Its JSON must satisfy
   `rushes.thumb-creative/2`; one call proposes six to ten grounded headline/claim/direction options plus a safe generic
   plate topic. Code discards invalid fragments, non-verbatim numerals, topic labels, and conservative word salads, then
   deterministically selects a concrete, unused fact. A number never sits alone on a small support line; it stays on
   the line with its noun. A grounded headline must also be complete (`headline_fragment`): never a bare date or
   number (`1880 TO 2023`, `20TH CENTURY`), never ending on a preposition or auxiliary (`12 SAMPLES FROM`, `2023 WAS`),
   and a dated headline needs both a subject and a claim (`1980S WE WENT` is a stub). A reply whose options are all
   fragments goes back to the writer once with the reasons, before the plain fallback. Concept words obey the same
   check, and when a mixed staged set needs another headline from the transcript, it takes the first phrase that
   passes every option check. Prefer a complete short question from the edit or a concrete result. Leave out
   abstract labels and fractions without a unit. The model does not choose plates or panels.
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

**Headline order.** The edit's own stat and title cards and complete phrases spoken near the chosen moment
supply possible headlines. Each automatic line adds to the title and appears once. With no suitable line, the
picture stands alone. Stat cards also go to the creative tier as evidence.

**No title.** When nobody speaks and `package.title` is empty, the package stage calls the video `Untitled video`. That
name never goes on a cover: without a title, a card or words of your own the cover is a whole frame without words, in
every style, and the stage says how to set a title. The same holds for a title that the privacy check stops.

**Source frames.** Candidate frames are grabbed from the ingest rush (`work/ingest.json` `main`, or the camera rush)
at its own resolution: a 3840x2160 rush gives 3840x2160 subject frames to the matte and compositor; a draft proxy is
never read. `thumbnails.work_height` lowers only the picker's scoring resolution.

**B-roll plates.** `thumbnails.broll_plates = true` (default) offers the strongest frame of up to three B-roll
inserts as background plates; when no generated plate is used, a usable B-roll plate is chosen before screen crops
and the procedural plate, rotating by candidate. `false` leaves B-roll out of the face-led design. The deprecated
`thumbnails.broll_backgrounds` stays ignored with a warning.

When no creative model answers, the first draft uses a local headline and a real frame over a real or procedural
plate. It still has to pass the feed checks. Missing face, landmark, matte, panel, provider or optional OCR support
can lead to a fallback. The item explains what happened.

## Staged scenes

The default for the face-led design when the machine can run it. The method: understand the video, choose ONE idea
with a visual joke or a tension, write a prompt for a bright photographic scene with room for the person and the
words, generate it locally, place the presenter's real cut-out in it with clean edges and matching light, set at most
three large words, check, then rank.

1. **Can it run?** `generate.image_ready` looks for a local image provider that follows the prompt (today
   `local:flux2-klein`, see [generate](../generate.md); a shader backdrop does not count). Local providers are tried
   even while `generate.enabled` is false; `generate.provider = "none"` or `thumbnails.provider_plate = false` turns
   staged scenes off. When none can run, each provider's reason (extra not installed, no 10 GB GPU, weights not
   fetched, with the command) goes into `thumbnails.json` `staged.reason` and the log, and the recipe is used.
2. **Concept.** The concept step of the creative tier ([thumbnail-creative](thumbnail-creative.md#concept-step))
   reads the title, the whole transcript (bounded) and the on-screen text, text only, and returns a few validated
   concepts, best first. No model, or no valid concept: the recipe, and `staged.reason` says so.
3. **Scene.** Code writes each scene prompt from the concept and generates it through `generate.image` with the
   provider's no-real-person, no-text clause, seed = candidate number. A before/after concept generates both panels
   with the same seed. Every generated scene is checked for a face with the face engine; a scene that shows one is never
   used (another seed, then the next concept). Prompt, provider, model and seed are in each card's `staged.scenes`, in
   the file named by `brief` and, as for every generated asset, in `work/decisions.json`.
4. **Placement** ([compositor](thumbnail-compositor.md#staged-scenes)). The candidate frame's real cut-out, never
   generated, reshaped or retouched by a model, stands on the side the concept left free (moved to the other side
   when the scene put its hero there), face 36 % of the frame high, bust running off the bottom edge. The scene's light
   is matched with bounded moves that the face takes less of, and the edge is cleaned.
5. **Words and checks.** At most three words, real type, near the top; then the gates below; then the rank.

The stage compares the written proposals before paying for scenes and attempts one successful scene per layout.
A concept with `person = "none"` and every before/after shows the scene alone. If ideas or scenes run out, the
remaining slots use the local frame-and-plate recipe. Each staged card records its `staged.concept`.
The `creative.attempts` entries include the concept rounds and their rejections.

The staged checks include `text_readable_at_320` (every line at
least `thumbnails.score.min_text_px_320` px x-height and 3:1 contrast at 320 px wide; no words passes),
`face_not_covered` (at most 2 % of the face under the words), `face_not_burnt_out` (at most 0.5 % of face pixels at
252 or above, mean face L* at most 88), `no_cutout_halo` (`thumbnails.max_edge_halo`), `words_within_limit` (at most
three). The feed-size gates below apply too, except that no words is not a failed headline and a scene without a
person is judged as a scene.

**Rank.** Each staged card's `score.study` rates it on what a study of outlier thumbnails found they share:
before/after or a scene first; no words or a few near the top; no logo or stray lettering (an OCR read outside the
thumbnail's own words, with the `ocr` extra); colour rather than black; one large subject. `score.total` is the mean
of the feed-size total and the study total, and `score.rank` orders the candidates by it.

## Footage without a person on camera

A face in the footage is not yet a presenter. The stage uses the edit's own pictures, with no portrait search, when no
face is inside the edit, when the faces there are a weak and rare glimpse (every score under 0.8, in under 5 % of the
samples), or when nobody speaks and faces look at the camera in under 5 % of the samples.

The default (`face`) design is built around a person who is cut out. Without one, and without a `subject_still` that
passes, the stage uses the poster style and the picture fills the thumbnail.

- **Which frames:** up to five a second from every shot of the edit (`max_candidates` in all), taken from the source
  footage, so no burned-in caption shows. In the `band` and `poster` styles, up to 40 portraits join them: a clear face at
  least a tenth of the picture tall. The picker can compare a small sample of outtakes separately. When one is
  substantially stronger, a notice gives its time in the recording. To use it, keep that moment in the edit.
- **One scale:** each frame is scored on the part its cover will show and the headline leaves free: exposure, sharpness
  of the whole and of the subject, colour, and how much of the subject it holds. A strong portrait (sharp, lit, whole
  head, eyes open) adds to the score, also when the person looks past the camera; a soft or hidden face takes away.
  Light is judged on the subject: dark surroundings cost nothing, and white costs only in a picture that is bright all
  over, so a flame, sparks or the sun do not count as overexposed. After the first portrait, a view of something else goes
  before an about equal middling one.
- **What happens there:** a frame counts a little more in a loud moment the cut kept, in the second with the most movement
  of its piece, and at a callout or `cut.include`. It decides between about equal pictures, never for a clearly weaker one.
- **Text burned into the footage** (a counter, a clock, coordinates) is found by its shape, without a text reader
  (`rushes.thumbs.burned`). The picture is shown closer without it when most of the subject stays in view; else it
  loses a quarter of its score. Words of the thumbnail never lie over it: they take the other edge, or the picture
  has none.
- **Words in the picture:** a frame with large readable words (a banner, a slide) keeps half its score, and under a third
  when they are the headline's own. This needs the `ocr` extra.
- **Where the headline goes:** top or bottom, and on a wide `poster` cover also left or right: where it hides least of
  the subject, and off anything that may be a face (a visor, a mask). Over a portrait the letters shrink to fit the free
  edge before they move beside the face.
- **The headline** must be clear to someone who has not seen the video (`phrases.needs_context`). Rushes drops
  unexplained abbreviations, phrases that point back to earlier words and bare numbers. Text you fix yourself
  can appear on every thumbnail.
- **With a model:** it gets the whole transcript, what is measured in the picture (where the eye goes, the colours, the
  loudest moment) and the earlier headlines. Its lines must pass the same test and say something new.
- **Different covers:** one per camera shot first (an edit cuts one camera shot into many pieces), then one per piece, then a
  second view; two crops of one still scene are one picture. A shot far weaker than the best one does not go before
  another view of a better shot, and a picture that looks like a chosen one waits for others. A small subject is shown
  closer when that is the better picture. Never two nearly equal pictures, a dissolve,
  or a blurred, black or washed-out picture.
- **Too few good portraits** in the `band` and `poster` styles: the other covers come from shots that show no face.
- **A drawn background** only when no frame is usable; `notices` says why.
- **Fewer than asked for:** `missing` in `thumbnails.json` has a `{candidate, reason}` for each one, `summary` says it in
  one line ("2 thumbnails: the other picture was too weak"), which the studio shows under the pictures, and the stage
  gives a warning with the reason.

When `band.series_text` or `poster.text` fixes the words, no language model is asked for a headline.

## Fewer rather than a weak one

Before the feed comparison, Rushes can drop a picture far weaker than the best one (`rushes.thumbs.offer`).
This relative check spares a frame or still that a person chose and requires both conditions in the table.

| Thumbnail | Measured by | Not good in itself | Far behind the best |
| --- | --- | --- | --- |
| `band`, `poster` | `strength`: the picture's score before what the edit prefers | under 0.2, where good pictures start | by 0.2 or more |
| face-led, staged | `score.total` | under 2/3, the total of a design that just meets every limit | by 1/3 or more, that design's distance from full marks |

- **Around the limit:** it moves smoothly with the best picture and never rises above "good". Grain, compression or 3 % of
  light change a good picture's strength by about a tenth, so one that close to the limit can fall on either side. When even
  the best picture is weak nothing is left out, because the scores of weak pictures change too much to choose between them.
  A black, blank or blurred frame is never used in any case.
- **A face** makes its own picture stronger and does not count against pictures without one.
- **What takes the place** (`band` and `poster`): the next good frame. If there is none, one other view of the best picture: closer on
  its subject, with every face whole, or with the words elsewhere. It must be a good picture, pass every gate, and change
  more than half of what a viewer sees at 168 px (a colour difference over 20, the limit that `min_subject_contrast` uses).
  New grain changes 0 %, a slightly closer crop under 30 %, another scene 40 to 85 %. Such a view never comes first, and a
  fixed `position` holds for it too.

**Recorded screens** (`band` and `poster`, the pieces that the moves stage found to be a screen): the thumbnail shows one part of the
screen, up to 2.5 times closer (as `screen.max_zoom`), instead of a desktop whose text is one or two pixels tall in a
feed. A face on the screen, such as a camera picture in a corner, is shown whole or not at all, and a picture that a person
fills is treated as a picture of them. The part has the largest words readable and whole beside the headline, and something that stands out. White pages do
not count as overexposed. This needs the `ocr` extra: a part that shows an email, phone number, address or password is
never enlarged, and without a reader the whole screen is shown and `notices` says so.

## Headline-band style

`thumbnails.style = "band"` swaps the face-led design for an editorial headline band, for commentary, news,
reviews, tips lists and recurring series, where the subject's own imagery carries the thumbnail. The default is `face`,
which uses a poster when nobody presents the video. `auto` uses a band when no presenter frame passes the face gates.

- **Frame:** one real frame per candidate, full bleed, cover-cropped to the canvas with a light grade (contrast 1.08,
  saturation 1.12). Presenter picks (only frames that pass `frame_flattering`, a medium close-up framed on the face)
  alternate with the edit's strongest B-roll frames, so the candidates differ in idea. No cut-out, and
  nothing generated for it; a frame of a generated B-roll clip can be used and is then noted as generated.
- **Band:** one black band at 85 % opacity across the full width, 24.5 % of the height, in the upper or lower third.
  `thumbnails.band.position = "auto"` takes the side that covers no detected face and the least detail.
- **Text:** one line of at most six upper-case words in the bundled condensed display face (Anton, OFL), sized to fill
  92 % of the width, no taller than two thirds of the band. No stroke, glow, shadow, arrows or logos. A longer line gives
  a complete phrase out of it, never its first words ("WE BUILT OUR"); with none in it, the picture has no words.
- **Accent:** up to two words (the creative headline's emphasized line, numbers first) in one accent colour: the
  frame's dominant saturated hue, or `thumbnails.band.accent = "#RRGGBB"`, lifted towards white until it reaches 7:1
  on the band. The rest is white.
- **Series:** `thumbnails.band.series_text = "THIS WEEK IN *CODE*"` fixes the headline; asterisks mark accent words.

Band gates: one line, at most two accent words, no face box and no burned-in text under the band, text contrast at least 7:1, and the
headline readable at 168x94 (an OCR round trip when an OCR engine is installed, else at least 9 px glyph height).
A failed gate requires a repair or a new picture. The brief is `rushes.thumb-band/1`.

Words never ship over a face, in this style or the poster's. When the band or the words would cover one, the stage tries,
in this order: the other edge, the words stacked beside the face, the same on the next ranked frames nobody shows, and at
last the picture without words. `notices` says what changed and why.

## Poster style

`thumbnails.style = "poster"` puts one to three big words straight on one real frame, with no band, for footage that
carries the video (an action shot, a landscape, a screen recording). It picks its frames the way the band does and has
three looks (`thumbnails.poster.look`), so channels of different kinds get different thumbnails:

| Look | Grade | Type |
|---|---|---|
| `bold` | contrast 1.1, saturation 1.15, the picture darkened behind the whole block of words, fading out past it | heavy (Anton), white with accent words, on two balanced lines when that makes them clearly bigger |
| `outline` | the same, with a darker shade | the accent words as hollow letters in a bright glowing stroke, the rest solid white |
| `thin` | dimmed to 62 %, a little desaturated, a vignette | light, widely spaced type (Inter regular) under a thin accent rule |

- **Words:** at most `max_words` (default 3), upper case. `thumbnails.poster.text = "OUTSIDE THE *STATION*"` fixes
  the headline (asterisks mark accent words); otherwise the creative headline, else the edit’s own cards or spoken words. A
  longer headline gives a complete phrase around its accent words, or no words.
- **Font:** `thumbnails.poster.font` takes `anton` or `inter` (bundled), a font file relative to the profile, or an
  installed family (looked up with fontconfig's `fc-match`). Empty: the brand font (`brand.toml` `font`) when one is
  set, so the thumbnail and the captions share a face; else the look's own. A font that cannot be found falls back
  to the look's own with a notice on the card.
- **Crop:** `frame` (the whole frame; a face stays in the crop) or `detail`: a close-up on the busiest part of the
  frame (the highest blurred gradient energy: sparks, a tool, a menu), 60 % of its height. When the canvas already cuts
  that much off the frame (an upright cover of wide footage), it does not zoom in further.
- **Number:** `thumbnails.poster.number = "3"` draws a badge with a step or episode number in the accent colour, in
  the left corner away from the words.
- **Accent:** the frame's dominant saturated hue, or `#RRGGBB`, lifted towards white until it reaches 4.5:1 against the
  brightest picture behind the words.

Poster gates: no face box and no burned-in text under the words, text contrast at least 4.5:1, and the headline readable at 168x94 (OCR when
installed, else at least 9 px glyph height). The brief is `rushes.thumb-poster/1`.

## Gates

The retained gates are independent of the deleted layout system:

- face present and eyes open on the selected source frame;
- source time outside every redaction window and fail-closed privacy checks for screen panels;
- smallest headline type legible at 320 px;
- no clipped skin or text, long straight source edges or bright halos around the cut-out (`max_edge_halo`).
  After placement, the final crop must keep each visible head whole and the matte must cover the face without
  gaps. A failed head or edge check sends the slot back to the next ranked frame.
- no unintended subject bleed;
- perceptual distance from earlier candidates.

### Feed-size score

Every face-led and staged candidate is also scored the way a feed shows it (`rushes.thumbs.score`, deterministic, no
model), and each measurement is a gate. `band` and `poster` cards use the gates above and score light, focus and any type at feed size.

| Gate | Measures | Limit key |
| --- | --- | --- |
| `readable_at_168`, `readable_at_320` | Smallest glyph height in tile pixels, WCAG contrast between the glyphs and the two pixels around them, and with Tesseract installed (`ocr` extra) the share of headline words read back from the tile's headline box (at least half) | `min_text_px_168`, `min_text_px_320`, `min_text_contrast`, `ocr` |
| `subject_contrast` | Median CIELAB delta E across the subject outline, subject side against background side (local means) | `min_subject_contrast` |
| `face_share` | Share of the frame height the face covers (not judged without a face) | `min_face_share`, `max_face_share` |
| `saliency_on_focus` | Share of OpenCV spectral-residual saliency on the designed elements: face and focal panel (the object without a face) and headline | `min_saliency_share` |
| `headline_words` | Headline word count | `max_words` |

The keys live under `thumbnails.score`. For a tight face-led crop, set `min_face_share = 0.4` and
`max_face_share = 0.6`. Both limits are inclusive. The default range stays at 30–100% of picture height.
The headline gate accepts one to three words by default. Set `max_words = 4` for the previous rule, which
also permits a fifth word in contextual comparisons. These gates assess the rendered image without changing the crop or text.

Each item's `score` records the measurements, the rules, a `total` (0 to 1:
each measurement counts as its value over 1.5 times its limit, capped at 1) and the candidate's `rank`. The scale is
calibrated on the reference set in `docs/assets/thumbs-target/` (three hand-built targets for the NASA example and three
for the CC0 sample take); a test fails when a deliberately weak candidate scores as high as any reference, and
`python scripts/thumb_rank.py out/thumbnails.json` places a run's candidates among the references.

### Appeal score and distinct concepts

The feed-size `total` also counts an **expression** term when the candidate shows the presenter's measured face
(`score.metrics.expression`, `rushes.thumbs.score.expression_value`): 60 % the picker's smile score, 40 % open eyes,
less 0.3 for a mouth open mid-word, counting fully at 0.9. It is a term in the score, not a gate; a scene, a faceless
take or the reference renders leave it out.

A composed card's `concept_key` records its source frame time, plate or panel (a staged card's scene prompt), headline and
layout side. Gate `distinct_concept`: every candidate differs from each earlier one in at least two of the four
(reordered words count as the same headline). A near duplicate must be repaired or left out.

The run records each candidate's `total`, `rank`, measurements (expression included), gate verdict and whether the
judge chose it in `work/thumbs/decisions.json` under id `thumbnails:scores`.

Not yet done (#304): weight calibration on the reference set plus a public study set, a test that the references
outrank the stage's own outputs on the same takes, concept families as a generation rule, typography presets and fonts, capture help, and text behind the subject.

### Pairwise judge

After ranking, the candidates meet two at a time (`rushes.thumbs.judge`, `rushes.thumb-judge/1`) on the reference
bar's four criteria: `expression` (smile and open eyes from the picker's landmark scores), `light` (the rendered
picture's contrast and level, less any clipped skin), `type` (glyph height, contrast and OCR read-back at 168 px) and
`focal` (saliency on the designed elements and the face's share of the frame). Each is 0 to 1. A criterion goes to the
candidate ahead by more than 0.05, and the pair to the one with more criteria; a tie on criteria goes to the higher
feed-size total and is flagged as too close to call. King of the hill: the current best meets the next candidate, so
`n` candidates need `n - 1` comparisons.

With `thumbnails.judge.provider = "auto"`, each pair is also put to the model tiers (a detected local server first,
then a configured hosted one). The judge gets the title, headlines, gate results and measurements. When pictures
stay local, the judge gets the staged scene description if available. The reply must match a strict schema
(`winner`, one verdict per criterion, a short `reason`). Code refuses a verdict for a
candidate that fails its gates over one that passes; a refused or missing reply leaves the rules' verdict. No picture
goes to any model unless `thumbnails.judge.send_frames = true`, and then the disclosure check still applies. With saved
job choices (`llm.routing`, [models](../models.md#choosing-services-by-job)) `llm.frames` decides instead: the judge job
needs it and then sends the pair at feed size.

`out/thumbnails.json` `judge` records every pair (the rules' verdict and measurements, any model verdict, the
attempts), the `method` that decided, the `best` index and `flags`. Each item's `judged_best` marks the choice. When
the judged best fails its gates or a pair was too close, the flags are added to its `needs_a_look_reasons`.

**Judge bar (#305).** `python scripts/thumb_study_bar.py STUDY/cards.json out/thumbnails.json ...` measures how
often a run's judged best beats a private study set of strong thumbnails with the same layout (`judge.study_bar`,
rules verdicts). The study set is measured locally in the stage's own item shape and is never committed. The script
prints the win rate, writes it with `--record`, and exits 1 under the 40 % bar. Not yet done for #305: relighting, 12
to 20 candidates across four concept families with the top three kept, the measured and recorded rate on both public
benchmark takes, and hero objects.

The compositor's hard gates in this stage are clipped skin, clipped text and vertical source-frame edges. Any hard-gate failure, creative fallback, missing
face/matte, or unavailable requested panel/plate makes `needs_a_look` true with readable reasons.

## Profile keys

| Key | Default | Meaning |
| --- | ---: | --- |
| `thumbnails.count` | `3` | Number of candidates; fewer are written when the take has fewer distinct usable frames or the others are far weaker. |
| `thumbnails.style` | `face` | `face`, `band`, `poster` or `auto`, see above. |
| `thumbnails.width`, `height` | `1280`, `720` | Output canvas. |
| `thumbnails.presenter_source` | `auto` | Prefer a face-bearing camera rush, or explicitly select `main`/`cam`. |
| `thumbnails.subject_still` | `[]` | Approved stills of the presenter, preferred over take frames when they pass the same gates. A still that passes keeps `style = "auto"` on the face-led design; `style = "band"` does not use them. |
| `thumbnails.provider_plate` | `true` | Staged scenes when a local scene model can run; else, with generation enabled, one generated plate per distinct safe topic before real footage. `false` turns both off. |
| `thumbnails.broll_plates` | `true` | Offer the edit's B-roll as background plates of the face-led design. |
| `thumbnails.max_candidates` | `120` | Cheap frame pool considered by the picker. |
| `thumbnails.work_height` | `0` | Work resolution in lines (0 = no limit): frames decoded for picking and the distinctness check are at most this tall; a kept frame is extracted again at full resolution for the cut-out and composite. |
| `thumbnails.min_phash_distance` | `10` | Minimum distance between selected source frames. |
| `thumbnails.min_eye_open` | `0.92` | Relative open-eye floor used by the picker and item gate. |
| `thumbnails.max_pucker`, `max_mouth_open` | `0.15`, `0.08` | Expression limits used by the picker. |
| `thumbnails.min_face_sharpness` | `0.85` | Relative face-sharpness floor. |
| `thumbnails.skin_finish` | `0.18` | Retained for profile compatibility. Thumbnails leave the real face unretouched. |
| `thumbnails.defringe_px` | `40` | Matte-edge cleanup width at 2160 lines. |
| `thumbnails.max_edge_halo` | `3.0` | Most brightness a bright rim around the cut-out may add. |
| `thumbnails.creative.provider` | `auto` | `auto`, `none`, or `cli:codex`. |
| `thumbnails.creative.send_frames` | `false` | Explicit opt-in for model frame input; text-only by default. |
| `thumbnails.creative.timeout_s` | `300` | Creative attempt timeout. |
| `thumbnails.judge.provider` | `auto` | `auto` adds a local-first model verdict to each pair; `none` uses the rules only. |
| `thumbnails.judge.send_frames` | `false` | Explicit opt-in for the judge's model to see the two candidates. |
| `thumbnails.judge.timeout_s` | `120` | Seconds shared by all judge model calls. |
| `thumbnails.score.min_text_px_168`, `min_text_px_320` | `7`, `12` | Smallest headline glyph height in feed-tile pixels. |
| `thumbnails.score.min_text_contrast` | `3` | WCAG contrast between the glyphs and what is right around them. |
| `thumbnails.score.ocr` | `auto` | `auto` reads the headline back with Tesseract when installed; `off` skips it. |
| `thumbnails.score.min_subject_contrast` | `20` | Delta E across the subject outline. |
| `thumbnails.score.min_face_share` | `0.3` | Minimum fraction of picture height covered by the face. |
| `thumbnails.score.max_face_share` | `1.0` | Maximum fraction of picture height covered by the face. |
| `thumbnails.score.min_saliency_share` | `0.35` | Saliency share on face, focal panel or object, and headline. |
| `thumbnails.score.max_words` | `3` | Most headline words. |

Image generation is configured under `[generate]`. The local procedural plate is always available as the final fallback.

Legacy thumbnail layout keys removed with the direct compositor path are accepted for migration, ignored, and reported
once per key as warnings. Other unknown profile keys remain errors.

## Outputs

- `out/thumbnail_N.jpg`: rendered candidates in picker order. The score and the judge do not rename them:
  `rushes publish` sends `thumbnail_1.jpg`. To choose the first one, name its frame in `edits.json`
  ([how-to](../how-to/titles-and-thumbnails.md#choose-the-frame)).
- `work/thumbs/brief_N.json`: full compositor briefs (frame-and-plate recipe).
- `work/thumbs/staged_N.json`: a staged candidate's concept, scenes (prompt, provider, model, seed), side and metrics.
- `out/thumbnails.json` (`rushes.thumbnails/2`): items, creative tier/model/attempts, offered assets, matte evidence,
  compositor metrics, gates, `generated` (whether the picture shows generated media: true, false, or null when nobody can say), `sha256`, the feed-size `score` and `rank`, `needs_a_look` reasons, lane and timings.
