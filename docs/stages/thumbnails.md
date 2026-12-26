# Thumbnails

By default (`thumbnails.style = "auto"`) every thumbnail is **designed**: Rushes writes down what the video could promise,
compares those ideas blind, draws the best ones in layouts that differ from each other, looks at them as a list of videos
shows them, and improves them over several rounds. What does not pass the bar is not shown. The pictures are real frames of
the recording. It writes `out/thumbnail_1.jpg`, `out/thumbnail_2.jpg` and so on, and `out/thumbnails.json`, which says why
each one looks as it does.

`thumbnails.style = "face"`, `"band"` and `"poster"` keep their own fixed look, described further down, and so does
`thumbnails.formats = "off"` (the headline band without a presenter, else the face-led design).

## Designed thumbnails

**1. Ideas in words** (`rushes.thumbs.ideas`). An idea is one promise: a few words, a layout, and the sentence of the video it
rests on. The rules read what is said and the edit's own cards and find numbers with their meaning, opposing words, short
claims, orders and denials. A frame that is strong alone is an idea too. When a language model may be asked
(`thumbnails.creative`, `llm`), it adds up to 12 more. Code checks all of them the same way: every word is said in the video,
written on a card or part of the title, a number stands as it was said, somebody who has seen neither the video nor its title
understands the words, and they do not repeat the title. The words also keep what the sentence says
(`rushes.thumbs.meaning`): when "not", "almost", "less than", "if" or a like word falls away, when it was a question or somebody
else's claim, or when the next sentence takes it back, the line is not used. Then every idea meets every other one. That comparison sees the
words, the layout and how good the picture is, in a random order, and never who wrote the idea. `ideas` in
`thumbnails.json` has all of them, best first. A recording that says and shows little gives fewer than eight, and the log
says so. On an upright picture the words go across, above or below the face.

**2. Layouts** (`rushes.thumbs.formats`). A layout is a small description: what it is, what the footage must have, how many
words it takes and where they stand.

| `thumbnails.formats` | What it is | Needs |
| --- | --- | --- |
| `number` | one number as large as half the picture | a number said or shown in the video |
| `contrast` | two views and two opposing words | two different views and an opposing pair |
| `before_after` | the same place or thing twice, side by side | two views of it that look different |
| `detail` | a small thing near, and an arrow to it | a word that is said and stands on the recorded screen |
| `callout` | one surprising fact on a sticker | a fact in one or two words |
| `statement` | a short sentence, one word underlined | two to four words that say something alone |
| `chart` | a face and one line of a chart | a face and at least three numbers on one of the edit's cards |
| `cinematic` | one strong frame without words | a strong frame |
| `episode` | the number of a series, always in the same corner | a number in the title ("Episode 12", "#12") or `thumbnails.poster.number` |
| `object` | one thing, large, its surroundings turned down | a frame in which one thing stands out |

With `auto` there is one more when a local image model is ready ([staged scenes](#staged-scenes)): a made scene with the real
person in it. It takes the place of the weakest thumbnail only when it wins against it (`staged` in `thumbnails.json`).

`auto` picks layouts that fit and differ. A list such as `["number", "statement"]` names them, in that order. `formats` in
`thumbnails.json` says for every layout whether the recording supports it and why, and each thumbnail's `design.why` says why
it has the one it has. When fewer layouts fit than thumbnails are asked for, the others are the same layout with another
picture, and `notices` says so. When you name layouts that this recording does not support, others take their place and the
notice names them.

**3. Pictures.** Frames come from the edit, under the rules of [Only clean pictures of the edit](#only-clean-pictures-of-the-edit).
Words that are said while something is shown stand on that picture. On a recorded screen the line that shows what is said is
brought near; that needs the `ocr` extra, a screen with text that looks private is not used, and without a reader a screen is
only shown whole. A clock or a counter that is burned into the edge of the footage is cut off.

**4. People stay in their own picture.** The frame is cut so that the speaker stands large on one side. With a cut-out, what is
behind them goes softly out of focus and is turned down for the words; the person is not touched. When they stand in the
middle, the soft wall behind them is continued, so that they can move aside. A round may also put them before another picture
of the video: then their light, colour and grain are moved towards it, the edge is cleaned, and they throw a shadow. No pixel
of a face is ever made or reshaped. The frame has open eyes and a clear expression (`frame_flattering`). Without the large
cut-out model the small one steps in, which is enough here.

**5. Type** (`rushes.thumbs.lettering`). Few words, as large as they fit, broken by sense: no line ends on "the" or "of", and a
number stays with what it counts. Lines align by their ink and keep the same margin on every side. White or a near-black in the
picture's own hue, whichever changes the picture less, and one accent that is in the picture (blue for ice, never orange). No
glow, outline or box. Nothing stands in the corner where the length of the video is shown.

**6. Rounds** (`rushes.thumbs.rounds`). Each thumbnail is measured at 168 pixels wide, and its letters at 120, beside the
others. The faults are named: the words are too small, they do not stand out, what lies behind them is restless, they lie on the
subject, the picture is grey or flat, it looks like another one. For each fault some changes are tried (another side, size,
ground or picture), and a change stays only when it wins a comparison that does not know which picture is new. A thumbnail that
keeps a serious fault starts again from the next idea. After at most four rounds the bar decides. `rounds` in
`thumbnails.json` has what was seen, tried and kept.

**7. Fewer rather than a weak one.** `missing` and `summary` say when fewer than `thumbnails.count` passed, and why. One is always
made; when even that one has a fault, it says which.

**Cheap first.** Ideas are words, drafts are small and need no cut-out. Only people on chosen thumbnails are cut out, and only
what is kept is drawn at full size. `steps` in `thumbnails.json` has the seconds of each step: `pick`, `ideas`, `drafts`,
`cutout`, `rounds`, `finish` and `judge`.

**What leaves the computer.** Pictures: nothing, unless `thumbnails.judge.send_frames` is on or the service you chose for
judging may see them. Then a model that sees them may add a verdict and name faults; it can never let a serious fault win. Text
goes only to the language model you set up.

`scripts/thumb_blind.py` puts two runs of the same recordings beside each other in a random order, for a comparison by eye.

## The older face-led design

`thumbnails.style = "face"`, and what `formats = "off"` uses when somebody presents the video.

The thumbnails stage picks distinct real frames and mattes each once. When this machine can run a local scene model
and a concept model answers, it then makes **staged scenes** (below): one idea per thumbnail, a generated photographic
scene, the real presenter placed in it, a few large words. Otherwise it keeps the frame-and-plate recipe: it offers
grounded visual inputs to a validated creative tier, assembles deterministic geometry, and renders it with the
built-in compositor. Either way it writes `out/thumbnail_1.jpg`, `out/thumbnail_2.jpg`, and so on, plus
`out/thumbnails.json`, whose top-level `staged` says which path made them and why.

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
   A thumbnail idea approved in the storyboard is a moment of a recording: that frame is the first candidate, as if it
   was chosen in Review. It is not used, with the reason in Review, when another moment was chosen in Review, when it is
   not a moment of the recording the thumbnails are made from, when something private is there, or when a still is used.
1. `pick_frame_scores` searches the moments the edit keeps, never a redaction or a sentence the scan dropped (any prohibited span in `work/scan.json`). Before expression ranking, it keeps only frames
   whose source face box leaves room for the whole head and hair plus side margins, and logs the passing count. Only
   when none pass does it retain the best cropped-head frames and mark them `head_cropped`. The stage then offers only the
   picks that pass `frame_flattering` (eyes open, mouth closed or smiling, face sharp; a frame whose face was not measured never
   passes) whenever any does, so a mid-word frame is never used just to fill a slot, and flags any card whose frame
   fails it. Eyes are never judged more loosely when a take has few good frames, and half-closed lids (the blink measure)
   are refused whatever the take's own level is. When eyes could be measured and no frame has open eyes and a clear
   expression, the thumbnail goes without the speaker: another picture of the edit. Picks whose expression was measured are already apart in time and expression; only unmeasured frames also
   need a minimum perceptual-hash distance (a locked-off interview camera makes every frame hash alike). A frame shows once:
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
   passes every option check rather than a raw chunk. The model does not choose plates or panels.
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

**Headline order.** Both styles take the same deterministic order (`band.fallback_headlines`): the edit's own stat
card (its number and line from `work/graphics.json`), then its title card, then the video title. With the creative
tier, a grounded option whose words all come from a stat card ranks first among unused options; the stat-card text
also goes to the tier as on-screen grounding. When no creative model answers, candidate `N` takes entry `N` of that
order (wrapping; without a person on camera each line once), set in reading order, so a take with a stat card gets its first headline from it and a take
without one falls back to its title card or title.

**Words that say something.** Words from a model or from the talk must make sense to somebody who has seen neither the
video nor its title (`rushes.thumbs.promise.says_nothing`): a question (`WHY ICE MELTS`), a claim in which something happens
(`MISSION WORKS`), an order (`CUT YOUR BILLS`), or a number with its meaning (`ONLY 10 DEGREES`). Words cut out of a sentence
(`OTHER DIRECTION`, `HIGHER BASELINE`, `TWO DIFFERENT DIRECTIONS`) are refused with the reason; the writer tries again, and without a good line there are no words. The
rules know common English verbs and refuse in doubt. The video's title, the edit's own cards and words a person wrote are
not judged by this rule.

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

When no creative model answers, the result is deliberately plain: the first headline of that order and the selected
real frame over a real or procedural plate. It is written successfully and flagged `needs_a_look`. Missing face, landmark, matte, panel, provider,
or optional OCR support also degrades without aborting the stage; the item explains the fallback.

## Only clean pictures of the edit

- **From the edit.** Every frame lies in a piece of the edit, 0.2 s off its edges; the small steps the picker takes around a
  good frame stay inside too. When the rest of the recording has a much better frame (for a portrait about a real smile
  over a neutral face, for a picture a score 1.3 times as high), it is not used: `outside` in
  `thumbnails.json` has its moment `t`, a small `picture` and `why`, and the studio offers it.
- **Clean** (`rushes.thumbs.clean`). Each frame is held against the 1.2 seconds before and after it and refused when it is
  two pictures at once (a cross-fade, a wipe, blocks that froze), the middle of an effect between two steady scenes, has
  black blocks or full-width edges that neither side has, or shows a face cut into strips. A frame that gives reason for
  doubt is held against the 4 seconds on each side too: a broken picture can stand still for a second, and a cross-fade
  can take five. That finds black blocks, also at the start and the end of the recording, empty rows and a grid of wrong
  blocks. Two shots of the same speaker look alike, so there a frame is also refused for how it is made: one share of both
  pictures in many places (a cross-fade), pieces of both (a wipe), a part that came in from the edge (a slide), a bar of one
  colour across the picture, or less contrast than both sides (a white flash, a dip to black). A speaker who moves before
  a still camera makes none of these, nor does a title or a panel that stands, less light, or somebody who passes. What
  can still pass between two such shots: a cross-fade or a wipe between two moments of the same camera position while the
  speaker moves, any cross-fade, wipe, slide or bar when the speaker is small before a plain wall (most of both pictures
  is the same then), a slide of more than a second, a picture that slides off a still
  one, blinds, a blurred zoom or swing, and any effect between two moving cameras. A glitch that stands still and only shifts the colours, has nothing but strips, or leaves a plain area empty, can still pass. A frame beside a cut, a moving camera, somebody who walks past, a cut to another picture and back, and a dark scene pass. A frame that a person chose is used all the same and says what is wrong with it.
- **Looked at again when finished.** The cut-out needs the whole head in one part, with no straight cut, before it is used
  and again on the finished thumbnail (`head_whole`), and its edge must be free of a halo. If not, the next best frame
  takes its place; when none is left the picture goes without a cut-out. `notices` says so.

## Change one thumbnail

In Outputs each thumbnail has its idea, its layout, its words and its picture: choose another idea (`ideas` in
`thumbnails.json`) or another layout that fits this video (`layouts`), type other words, choose one of the good frames
(`frames`, best first) or any other moment of the recording. The change is saved at once, is one step in the
history, and only the thumbnails are made again. In `edits.json`:

```json
{"thumbnail": {"candidates": [{"candidate": 2, "text": "WHY ICE MELTS"}, {"candidate": 3, "frame": 41.2, "format": "statement"}]}}
```

`format` is a layout and `idea` the `id` of an idea; another idea brings its own words and layout. Words you type stay in the
layout when it can carry them (for two opposing words write `HOT / COLD`), else the thumbnail becomes a statement. Layout and
idea belong to designed thumbnails; the fixed styles have neither.

`candidate` counts from 1, `frame` is a moment of the recording in seconds. The older single form still works:
`thumbnail.text` goes on every thumbnail and `thumbnail.frame` is the picture of the first; `candidates` go over it.

- **The others stay as they are**, byte for byte, also after a stopped run or an undo. The set that Rushes made is kept in
  `work/thumbs/set/<key>` with a copy of every picture it was made of (the last five sets are kept); a change is made on
  top of it with the same background, cut-out and place, no model is asked, and taking the change back brings the first
  picture back. A worker, a model or a scene generator that comes or goes in between, or a recording that was copied,
  makes nothing again; only a run without such a change does. Words for all thumbnails that are taken back bring the
  earlier set back. A project folder that was copied or renamed keeps its set, with b-roll too, when the folder of the run lies in it. A project from before the sets were kept takes its finished
  thumbnails over at its first change.
- **Your words are drawn as you typed them**: your capitals, every letter and sign, all of them, in every style. Long words
  go on more lines or are set smaller. When the font of the style lacks a letter, the whole text takes the bundled Inter
  (Latin, Greek, Cyrillic) or a font on this computer. They stay even when they cover a face or text in the footage, and
  the thumbnail says that they do.
- **What cannot be done is refused before it is saved**, with the reason: more than 80 letters, a letter that no font here
  has, words that look private (`scan`), a moment that is not in the recording or shows something private, a thumbnail that
  does not exist, another frame for a made scene that shows no picture of the recording. When `edits.json` is written by hand, the thumbnail stays as it was and its `needs_a_look_reasons` say
  why.
- **Nothing is measured again.** Which frames were found, their measurements and which are clean are kept in
  `work/thumbs/measured` for as long as the recording, the cut and the search settings are the same. Words that a person
  gives never change which frames are good.
- A thumbnail that was changed has `own` (`text`, `frame`).
- `rushes run --only thumbnails --force` makes a new set, with new words from the model.

## Staged scenes

Part of the face-led design (`thumbnails.style = "face"`), used when the machine can run it. The method: understand the video, choose ONE idea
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
   `work/thumbs/staged_N.json` and, as for every generated asset, in `work/decisions.json`.
4. **Placement** ([compositor](thumbnail-compositor.md#staged-scenes)). The candidate frame's real cut-out, never
   generated, reshaped or retouched by a model, stands on the side the concept left free (moved to the other side
   when the scene put its hero there), face 36 % of the frame high, bust running off the bottom edge. The scene's light
   is matched with bounded moves that the face takes less of, and the edge is cleaned.
5. **Words and checks.** At most three words, real type, near the top; then the gates below; then the rank.

Each accepted concept is used once, in proposal order. A concept with `person = "none"` and every before/after
is the scene alone. If ideas or generated scenes run out, completed cards stay. The remaining slots use the local
frame-and-plate recipe without another provider call. If that fails too, Rushes reuses the highest-scoring completed
scene with the next presenter frame when available. All cards are ranked together.

Each staged card records its `staged.concept`. A plate card has no staged concept. The card's `notices` explain
plate fills and last-resort repeats, and `creative.attempts` includes the concept rounds and their rejections.

Staged gates (each a `gates` entry; a failure makes the card `needs_a_look`): `text_readable_at_320` (every line at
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
passes, the stage uses the headline-band style: the picture fills the thumbnail, never a frame on a drawn background.

- **Which frames:** up to five a second from every shot of the edit (`max_candidates` in all), taken from the source
  footage, so no burned-in caption shows. In the `band` and `poster` styles, up to 40 portraits join them: a clear face at
  least a tenth of the picture tall, never from a span the scan or a redaction excludes. Portraits from outside the edit
  (more than 30 s away only when their colours match the edit's own pictures) are only compared, for `outside`.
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
- **The headline** must be clear to someone who has not seen the video (`phrases.needs_context`): a title that a person gave
  always is; one taken from the talk or written by a model is left out with an unexplained abbreviation, a word that
  points back ("this", "they"), an opening of talk ("so", "roger") or little else than a number. Each line is on one thumbnail
  only, and the others are pictures without words, which is no fault. Text you fix yourself is on all of them.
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

A thumbnail far weaker than the best one is left out (`rushes.thumbs.offer`). At least one is always made, and the frame or
still that a person chose is never left out, never exchanged for another frame and comes first. It takes two things at
once to be left out:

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
reviews, tips lists and recurring series, where the subject's own imagery carries the thumbnail. With `face` it is
used when nobody presents the video.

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
- **Series:** `thumbnails.band.series_text = "THIS WEEK IN *CODE*"` fixes the headline, with all of its words; asterisks mark
  accent words. Words of your own for a video ([above](#change-one-thumbnail)) keep your capitals, and go on two lines when
  that makes them clearly bigger.

Band gates: one line, at most two accent words, no face box and no burned-in text under the band, text contrast at least 7:1, and the
headline readable at 168x94 (an OCR round trip when an OCR engine is installed, else at least 9 px glyph height).
A failed gate makes the card `needs_a_look`. The brief is `rushes.thumb-band/1`.

Words that Rushes chose, or that the profile gives, never ship over a face, in this style or the poster's. When the band or the words would cover one, the stage tries,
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
  the headline, with all of its words (asterisks mark accent words); otherwise the creative headline, else the edit's own
  cards or title. A longer one of those gives a complete phrase around its accent words, or no words.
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
- the whole head in the picture (`head_whole`, see above);
- no clipped skin or clipped text, no long straight vertical source-frame edge inside the canvas, and no bright halo
  around the cut-out (`max_edge_halo`);
- no unintended subject bleed;
- perceptual distance from earlier candidates.

### Feed-size score

Every face-led and staged candidate is also scored the way a feed shows it (`rushes.thumbs.score`, deterministic, no
model), and each measurement is a gate. `band` and `poster` cards have their own gates above and no `score`:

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

Each card's `concept_key` records its source frame time, plate or panel (a staged card's scene prompt), headline and
layout side. Gate `distinct_concept`: every candidate differs from each earlier one in at least two of the four
(reordered words count as the same headline). A candidate that does not fails the gate and needs a look, naming the
candidate it is too close to.

A face-led or staged run records each candidate's `total`, `rank`, measurements (expression included), gate verdict and whether the
judge chose it in `work/thumbs/decisions.json` under id `thumbnails:scores`.

Not yet done (#304): weight calibration on the reference set plus a public study set, a test that the references
outrank the stage's own outputs on the same takes, concept families as a generation rule, typography presets and fonts, capture help, and text behind the subject.

### One promise

When all candidates are drawn, one model call sees the title, and for each candidate its words and what its picture
shows, and says whether the three are one promise (`rushes.thumb-promise/1`, in `judge.promise`). It uses the settings of the
pairwise judge below: `provider = "none"` skips it, and pictures are sent only with `send_frames`. A candidate that is refused
fails the gate `one_promise`, needs a look with the reason, and never beats one that passed. Without a model nothing is
refused here: the words passed the rules when they were written.

### Pairwise judge

After ranking, the candidates meet two at a time (`rushes.thumbs.judge`, `rushes.thumb-judge/1`) on the reference
bar's four criteria: `expression` (smile and open eyes from the picker's landmark scores), `light` (the rendered
picture's contrast and level, less any clipped skin), `type` (glyph height, contrast and OCR read-back at 168 px) and
`focal` (saliency on the designed elements and the face's share of the frame). Each is 0 to 1. A criterion goes to the
candidate ahead by more than 0.05, and the pair to the one with more criteria; a tie on criteria goes to the higher
feed-size total and is flagged as too close to call. King of the hill: the current best meets the next candidate, so
`n` candidates need `n - 1` comparisons.

With `thumbnails.judge.provider = "auto"`, each pair is also put to the model tiers (a detected local server first,
then a configured hosted one) as text: the two headlines, whether each passes its gates, and the measurements. The
reply must match a strict schema (`winner`, one verdict per criterion, a short `reason`). Code refuses a verdict for a
candidate that fails its gates over one that passes; a refused or missing reply leaves the rules' verdict. No picture
goes to any model unless `thumbnails.judge.send_frames = true`, and then the disclosure check still applies. With saved
job choices (`llm.routing`, [models](../models.md#choosing-services-by-job)) `llm.frames` decides instead: the judge job
needs it and then sends both pictures.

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
| `thumbnails.style` | `auto` | `auto` designs them from ideas; `face`, `band` and `poster` keep a fixed look, see above. |
| `thumbnails.formats` | `auto` | The layouts of designed thumbnails: `auto`, `off` or a list of names, see above. |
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
| `thumbnails.skin_finish` | `0.18` | Faint texture-preserving finish in the existing cut-out path. |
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
