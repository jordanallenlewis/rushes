# broll

Lays short B-roll clips (a screen recording, a data animation) over the A-roll picture while the speaker talks about
them. The voice goes on: the A-roll's audio is the master throughout, and a B-roll's own sound is never mixed.

Layer: picture. Runs after `picture`, before `audio`, `matte`, `skin`, `bokeh`, `moves` and `camoverlay`.

## Why a stage of its own, here

- **Not part of `plan`.** `plan` runs before the cut and works on source sentences. B-roll spans live on the output
  timeline of the finished cut, and they must never start next to a cut join.
- **Not part of render.** Each span is a review decision (`broll:<hash>`) that a reviewer can veto. Moves, bokeh and
  camoverlay must know the spans before they run: moves places nothing under a span, bokeh skips hidden pieces, and
  camoverlay draws the speaker over the span.
- **After `picture`.** The stage needs the cut (`edl.json`), the transcript (`words.json`, `sentences.json`) and the
  picture fit.

## Inputs and outputs

| Reads | Writes |
|---|---|
| `work/ingest.json` (`broll`: each insert's file, probed), `work/edl.json`, `work/words.json`, `work/sentences.json`, the B-roll files and their `.focus.json` sidecars, `work/edits_broll.json` (vetoes), `work/voice.wav` (only with `cut.split_edits`: where the voice really starts) | `work/broll.json` (`rushes.broll/1`), `work/broll/span-NNNN.mkv`, `work/overlays/broll.json` |

When B-roll is enabled, the stage logs a suggestion for each full minute without an insert, including
the opening and tail. `work/broll.json` stores these under `suggestions`. Each gives an output window
(`out0`, `out1`), a time in seconds (`at`) and either a footage search query from kept speech or a crop
suggestion when the window has no usable phrase. Suggestions also work with an empty library.
They leave the rendered picture and review decisions unchanged.

Footage of a public library that was put on a part of the storyboard ([find footage](../how-to/find-footage.md)) lies in
`<take>/found`, with a source file beside it. `work/broll.json` `sources` says where each shown one is from, `null` when the
source file is missing or belongs to another file. An insert can show several of them: a reel (`rushes showcase`) or a
wall (`rushes montage`) lists its pictures in the file beside it, and `within` says which of `sources` such an insert
shows. The description's credit, the credit on screen and qa's
`picture_sources` read it.

Profile keys: `broll.*` (see the profile reference), plus `render.width`, `render.height`, `picture.fit`, `transitions.*`, `cut.voice_lead_frames`, `cut.split_edits`, `cut.straight_joins` and the caption band's keys (`rushes.caption_band.KEYS`).

The take folder holds the A-roll and the B-roll files. Clips shared by many takes can live in one folder instead,
`broll.library` (not searched recursively; a relative path is relative to the take folder): an insert whose glob
matches nothing in the take is looked up there, and the take's own file always wins. Ingest keeps every file that matches a `broll.inserts` glob out
of the main and camera picks, so the A-roll is `main`. `ingest.main = "cam*"` names it explicitly. Each insert's file
goes into `ingest.json` with its duration, rate, frames, size and `has_audio`. A B-roll without audio is fine; one
with audio is muted (`muted = true`).

A spoken idea with no footage can have a generated picture instead: an insert with a `generate` prompt and no matching
file gets a clip from a `video-clip` provider, or with `generate_as = "still"` an image from an image provider that
draws the prompt, held `generate_s` seconds ([generate](../generate.md#b-roll-stills-for-spoken-ideas)). Either is
footage shown `screen+cam` and labelled `generated`; with no provider that can make it the insert is left out.

## Placement (`rushes.broll.plan`, deterministic)

1. **Match.** A phrase matches a run of kept words, ignoring case. Every word of the phrase but the last must equal
   its word; the last must be a prefix of its word (`"temperature anomal"` matches "temperature anomalies").
2. **Span.** A span starts `broll.lead_s` before its spoken clause (the first matched word, or up to three function
   words said just before it that belong to the phrase: "in heat waves" starts at "in", so the picture changes with
   the spoken item and its caption, not mid-phrase) and runs to the end of that word's sentence
   (its last kept word). It is then clamped to the insert's `[min_s, max_s]`, to the chapter it starts in (an EDL
   chapter boundary) and to the runtime. If its start falls within `broll.join_guard_s` (0.3 s) of a cut join, it
   moves to just after the join. The edges snap to output frames. With `cut.voice_lead_frames` (or `cut.split_edits`) set, the start is
   that many frames after the clause's first word instead (negative: before the end of the word in front of it). With `cut.split_edits` a span that ends in a
   pause also stays until the next words have led it by those frames, plus its fade, also past `max_s`. It stays as it was where
   that takes more than 1.6 s, where its clip or the video ends first, where another picture comes within a second, or where you
   set its length in review.

   **On-screen floor** (#407). Every span stays on screen at least `broll.min_on_screen_s` (2.5 s; 0 = no floor),
   up to `BUSY_EXTRA_S` (1.5 s) longer for a busy or detailed picture (scaled by its measured `detail`, full at
   0.06), or the insert's `min_s` when that is larger; a smaller `max_s` is raised to it. A span whose sentence ends
   before the floor runs on to the next phrase boundary past it (a sentence end, or a pause of `PAUSE_S`, 0.25 s,
   between two kept words), and is padded to the floor only when no boundary is in reach. A span that still cannot
   reach its floor (a chapter, a section break or the video ends) is dropped with its reason, never cut short; so is
   a span whose floor runs into the next insert's phrase ("would flash by"), and the later one keeps its place.
   **Montages.** When the profile lets pictures run back to back (`broll.min_gap_s = 0`), such a span is a montage
   shot instead: it cuts straight to the next insert's picture (it ends where that one starts, a butt join, so the
   speaker never flashes between), the floor does not apply (`montage: true`, `min_on_screen_s: 0`) and it is never
   dropped for being short. The floor keeps a picture up before the speaker returns; quick picture-to-picture cuts
   are a montage's point.
   Each span records its floor (`min_on_screen_s`). qa's `broll_min_on_screen` fails any span on screen for less
   than its floor and lists every insert's duration (`info.broll_insert_durations`, `info.broll_too_short`).

   A **data** insert (`kind = "data"`, the default: a chart or a map that viewers read) must stay up long enough to
   read. It runs on through the following sentences until it has been up `min_read_s` (8 s by default), ending on a
   sentence end. It then runs on through every further sentence that speaks one of its phrases again (the same
   thought), while it stays within the clip's length and `max_s`. A data span that still cannot stay up
   `min_read_s` (a chapter, such as a question card, or the video ends first) is left out: a visual too quick to read
   is worse than none. `kind = "footage"` keeps the sentence rule and `min_s`. The span's `length` says which rule set
   its end.

   **Read time from the picture** (#196). Before placing, the stage samples six frames of each insert's clip and
   measures its `detail` (`rushes.broll.detail`, pure, no OCR): the share of 8-pixel blocks that hold thin
   high-contrast strokes, as text, axes, legends and outlines do (speaker footage and a smooth globe measure about
   0.01-0.02, a chart 0.12 and up). From `DATA_DETAIL` (0.06) up, the insert is a data visual whatever its declared
   kind, with a read time of 2.5 s plus 20 s per unit of detail over 0.06, at most 8 s (`read_time`;
   `broll.json` `inserts.<name>.detail`, `read_measured_s`). The read time counts only fully visible frames: the span
   is lengthened by its fades (and the two frames' margin `opaque_frames` keeps), and a measured read time wins over
   a smaller `max_s` (the reason says "max_s raised to its read time"). A `min_read_s` the profile sets on the insert
   (0 or more, capped at `max_s`) is the editor's call and wins over the measured read time, for a fast montage of busy
   screens (`broll.json` `inserts.<name>.read_declared`; the span's `length` names both); unset or -1 keeps the
   measured floor. Narration order is never changed to make room: a data visual that cannot stay up its read time before
   the next B-roll's phrase is spoken is left out ("too quick to read"), and the later one keeps its place. qa's
   `broll_readable` fails a data span fully visible for less than its read time (`info.broll_unreadable`).
3. **Merge.** Spans of one insert that overlap, or sit within `broll.merge_gap_s` of each other, become one span (at
   most `max_s` long; a data span at most the clip's length or `min_read_s`, whichever is longer). A later mention
   extends the span to the end of its own sentence.
   **Never against the words** (#694). An insert's `shows` lists the places and things its clip depicts
   (`shows = ["Greenland", "Arctic"]`). The names a span's words are checked against are the continents, oceans,
   poles, big regions and planets of `rushes.broll.PLACES`, plus everything any insert `shows`. Where the span's own
   sentence names some of them and none the clip shows, the clip is left out ("contradicts the words"). A span that
   would run on into a sentence like that (a data visual staying up its read time, or a span padded to its floor)
   ends where that sentence starts, or is left out when it can no longer be read. Naming a shown place next to
   another one is no contradiction. An insert without `shows` is not checked.
4. **Spacing.** Spans are kept in time order. A span is kept only if it starts at least `broll.min_gap_s` after the
   previous kept span ends, and while fewer than `broll.max_per_min` spans start in the 60 s before it.
   **Once per video** (#694). A clip shows once: a later span of a clip already kept is left out ("already shown"),
   unless its insert sets `repeat = true` or `playback = "continue"` (resuming across spans asks for more than one).
   Inserts whose files are the same clip count as one clip.
5. **Vetoes.** Review vetoes (edits.json `broll`) come off last, so rejecting one span removes exactly that id; every
   other span keeps its place and id.
   **Butt joins.** Two kept spans less than 1 s apart (`FLASH_S`) would only flash the speaker:
   the earlier span runs on to the next one's first frame (unless a section break lies between), and two spans that
   touch cut shot to shot with no fade to the A-roll. qa's `broll_no_flash` gate fails any sliver of A-roll under
   1 s between two spans, and a touching pair that still fades (`info.broll_flashes`).
   It also checks every interior frame of each span on the final master, including both sides of piece and
   overlay borders. A large change from both neighbours that immediately reverses fails the gate.
   `info.broll_flash_frames` lists zero-based master indices including the intro.
   A storyboard never proposes such a gap (`src/rushes/storyboard/run_on.py`): the first clip runs on until the second
   one comes, also over the start of the next part. (Where only a moment of that part would be left, less than
   0.5 s, the second clip starts with the part instead.) A clip whose years follow the words starts earlier in its
   file when it runs on, so it still ends with the year that is meant, and in the next part it goes on where it was. Where its file is too short for that, or a shot still to be filmed or a very short part lies between, the second clip is left out. The part
   says which of the two happened, and why. Pictures chosen by hand on the storyboard page run up to each other the
   same way, on the page and in the video, but where the file is too short, the second one starts earlier and is not left out.

6. **Window.** Each kept span picks the part of the clip that matches what is said, in this order:
   - `at_s`: a clip-time hint in the insert; the window starts there.
   - `years = [first, last]`: the years the clip runs through (the GISTEMP map: `[1880, 2023]`). The latest
     time spoken in the span, or else in the same sentence, sets where the window ends (`clip_f1`): a year ("2023",
     "nineteen fifty"), a decade ("the 1950s"), a century ("the 20th century"), a time counted back ("forty years ago"),
     or the clip's end for words about now ("today", "this decade", "in recent years"). "Since 1950" and "from 1950 on"
     run to the clip's end too, and so does a year later than the clip's last ("by 2100"). "After 1950" shows the thirty
     years that came next. With two years
     spoken ("from 1880 to 1950"), it starts no earlier than the first. An early year bounds the window: the
     clip plays up to it and then holds (or slows), never past it.
   - Words that are not clear choose nothing, and the clip plays as if no time were named: a number of things ("2000
     people", but "in 2012 people noticed" is a year), an age ("in her early thirties"), and "now", "today" or "so far"
     about the video ("now you see how", "I uploaded this today"). A year something is compared with does not count
     either: "warmer today than in 1950" is about now. The words are read in English (`rushes.clip_time`)
     and by rules, so a sentence can be missed; `at_s` and `window` in the insert, or **Earlier part** and **Later part** on
     the storyboard, settle it by hand.
   - A year that is named comes before words about now: "in 1950 there was more ice than today" shows 1950. So does "in
     1950 it was cool. Today it is hot." for a clip that shows during both sentences. Both count where they are joined
     ("from 1950 to today", "between 1950 and now") or set against each other ("in 1950 it was cool, but now it is hot").
   - `window = "end"`, or `"auto"` with `cumulative = true` (an animation that builds up, such as a map of warming
     over time): the window ends at the clip's end, where the data is latest.
   - Otherwise the clip plays from its `playback` position.

   A window shorter than the span holds its last frame (`overrun = "hold"`), slows down to fill the span
   (`"slow"`, never below half speed, then holds) or loops (`"loop"`). The span records `window`
   (`mode`, `clip_f0`, `speed`, `reason`), and its reason ends with the window choice.

### With an approved storyboard

An approved storyboard says where each picture shows, for how long and which part of the clip. A clip that an insert
names (its `file` matches) keeps the insert's other settings: `layout`, `transition_s`, `min_s`, `kind`, `focus` and
`screen`. Whether the speaker stays over a clip can be changed on the storyboard, and that comes before the insert.
Every other clip is shown `screen+cam`, unless you hide the speaker on the storyboard. A new storyboard notes the `layout` when it is made. When several inserts show one file, each picture follows the insert it was chosen
by, or else the one whose phrase is said there. When two inserts have a phrase on the same word, the storyboard shows the
first by name and offers the other in its place.

A clip with `min_s` that would be too short after its own word comes in on an earlier word. It leaves the picture before it
that one's own `min_s`, or else `broll.min_on_screen_s`, and `min_s` never asks for more than the clip's own length. Where
there is no room it shows for as long as there is.

The storyboard reads the words the same way. Without `at_s` or `window = "start"`, its part of a clip ends at the last year that is meant and is as long as the
clip shows, so it can start before the first of two years, and a year right at the start of the clip is followed by later
ones. It knows the years a clip runs through from the
insert (`years`), from a year counter in the picture (this needs the `ocr` extra or Tesseract) or from the file name
("warming_1880-2023.mp4"). It chooses the part again when you shorten or lengthen a part of the video, or add, move or
remove a picture beside the clip. A part of a clip you chose by hand stays, unless it is the one the words had chosen, or the
clip's start where they choose none.

Rushes reads the counter in a clip once: when it makes the storyboard, or when the storyboard page shows or offers the clip.
Until then a clip you add starts at its beginning. **It does not follow the words by itself when its years become known**, so
nothing you approved changes without you, and it can stay at its beginning after later changes too. The storyboard then
names the years it shows. If they do not fit, remove the clip and add it again, or choose **Later part**. When you work with
commands only, no page reads the counter: set `years` in the insert, or give the start (`from`) with the change.

When you take `years` (or `at_s`, `window`, `cumulative`) out of an insert, they no longer count from the next change of a
part on: the clip then starts where the last change of its pictures, or else the storyboard, had laid it. Years from its
file name or from the counter in its picture still count. Until you change the part, it stays as it is.

Ids are R2 decision ids, `broll:<hash>`, hashed over the insert name and the take time of the anchor word (key
`[insert, ms]`). The length and window choices never change the id, so a veto still finds its span after either
changes. For every candidate, kept or dropped, the stage emits a `considering` / `decided` event pair with
the reason.

## Picture

For each span the stage writes one lossless FFV1 clip with exactly the span's frames at the output rate, fitted to the
master frame with `picture.fit`:

- `playback = "restart"` plays the clip from its start each time; `"continue"` resumes where the insert's last span
  stopped (and starts over once the clip is used up).
- `overrun = "hold"` freezes the clip's last frame when the span outlasts it; `"slow"` stretches the window first
  (down to half speed); `"loop"` starts the clip again with a crossfade (`broll.transition_s`, at most a third of the
  clip).

**Black bars and still pictures.** Before it renders a span the stage measures the part of the clip the span shows,
on small gray frames (`rushes.broll.bar_shares`, `motion`, `picture_plan`), and records what it found and did under
the span's `picture` in `work/broll.json`:

- A **pillarbox or letterbox** (a matched pair of black bars, centred as a fit pads them, while the picture reaches the
  other two edges) is cropped away, and the picture then fills the frame. `broll.fit = "auto"` (the default) crops it
  to fill (`cover`) when that loses at most 12% of it, else uses `blur`. You can force `"cover"` or `"blur"`.
  The `"contain"` setting keeps `picture.fit` and the bars. A chart
  or globe on its own black background with margins all round (or off-centre) has no bars and keeps those margins.
- When the picture needs space filled on two sides, Rushes samples both edges after cropping across six points
  in the insert. If both edges share a steady plain colour, that colour extends to the frame edges. Otherwise the
  picture blends into a dimmer, less saturated blur over about 2% of the frame width. The choice and reason appear
  in `work/broll.json`, in the span's `picture` under `fill`, and apply to every use of the insert. A dark colour extended this way counts as part of the picture.
- A **still picture** (mean luma change over one second under `broll.static_motion`, 10 on 0..255: a slowly turning
  globe, a held chart) gets a slow push-in, eased in and out (`ease-in-out`, centred, the moves stage's sub-pixel
  `perspective` path) from 1.0 to `broll.push_in` (1.06) over the span, never faster than 0.02 scale per second, so a
  short insert pushes less. `broll.push_in = 1` turns it off.

**Focus push for screen recordings** (#300, `rushes.broll_focus`). A full-frame screen recording on a 390 px wide
phone shows its UI about a fifth of its size: unreadable. An insert can say where the viewer should look:

- `focus = [x, y, w, h]` on the insert (clip pixels): one box for the whole clip; or
- a sidecar next to the clip, `<clip stem>.focus.json` (or `<clip file>.focus.json`): a list of `{t, x, y, w, h}`
  (`t` in clip seconds, each box holding until the next; `w = 0` or `h = 0` asks for the whole picture again). The
  profile's box wins over a sidecar.

For each span, the boxes its window shows (following `playback`, `overrun` and `speed`, so a held or looped clip keeps
the right box) become eased camera moves on the moves stage's renderer (`rushes.render.camera`, the same sub-pixel
`perspective` path as the still push-in, which the focus push replaces). Each box is pushed in on until it fills
`broll.focus_fill` (0.7) of the frame on its binding axis, at most `broll.focus_max_scale` (3x), with its centre in
the middle of the rows above the caption band (`rushes.caption_band`, with the band's gap), so captions never sit on
it. The crop stays inside the clip's picture: no pad, blur fill or edge comes into view. When the clip's edge keeps a
box low, the push goes on until the box clears the band, while it still fits. Every move eases in and out (it starts
and ends at rest) and lasts at least 0.5 s and long enough that no frame pans faster than `broll.focus_speed` frame
widths per second or zooms faster than that in natural-log scale. A later box starts when the clip reaches it, after
the previous move has settled; one that cannot settle before the span ends is left out with its reason
(`picture.focus.left_out`), and a first push the span is too short for goes as far as it can at rest (`partial`).
`picture.focus` in `broll.json` records the `moves` (span frames) and, per box, the `settled` state: `scale`, the box
on screen, its width on a phone (`phone_px`) and `clear_of_band`. qa's `broll_focus_legible` fails a settled box
narrower than `broll.focus_min_phone_px` (180 px, about half the phone) or left in the caption band
(`info.broll_focus`, `info.broll_focus_small`). A focus push counts as movement for `broll_not_static`. Without a box
or a sidecar nothing changes.

**Screen entries.** `broll.screen` (or the insert's own `screen`) adds a short 3D entry: `tilt` rotates the recording
plane about its vertical axis by `broll.screen_max_tilt_deg` (8, at most 12) and eases it flat and to full size over
0.6 s; `fan` starts the window's top strip (its chrome, the top 8%) lifted in front of the content plane, which sits
deeper, and settles both into one picture over 12-20 frames. Both use a real perspective transform (cubic) over a soft
backdrop (the picture blurred and dimmed), so no black corner shows, and take at most a third of the span. Only the
entry frames are composited: every later frame is the flat picture, pixel for pixel, so the read area is never shown
below 1.0x once the entry ends. `flat` (the default) and a 0-degree tilt add nothing to the graph.

qa measures the same on the master between each span's crossfades: `broll_no_bars` fails a pillarbox or letterbox
(unless `broll.fit = "contain"`), and `broll_not_static` fails a still picture without a push-in on screen longer than
`broll.max_static_s` (3 s). In the review that added them, a slowly turning sea-level globe sat pillarboxed on black
for 3.5 s.

Each clip is registered as a **base-layer overlay** (`layer = "base"`, the full frame, z 5). The render composites it
like any overlay (the window path), with an alpha crossfade at both ends (at most a third of the span). A data insert
eases in and out over 0.2 s, about six frames (`transition_s` per insert; a smoothstep curve, `fade.ease = "smooth"`
in the overlay manifest, drawn as six linear alpha pieces). Footage uses `broll.transition_s` (0.2 s), linear; a house style
sets each side separately. For example, to cut everywhere in B-roll except for a quick whip on the way in, use

```toml
[transitions]
style = "cut"
broll_in = { style = "whip", duration_s = 0.2 }
```

The style in `broll_in` or `broll_out` overrides `transitions.style`. Choose `none` for a hard cut,
`dissolve` for the usual opacity fade, `dip` to pass through black, `zoom` to settle from a closer crop,
`slide` to move in from the right or `whip` for a slide with horizontal motion blur. Exits reverse the motion.
The insert's `transition_s` sets the length of timed effects, followed by the side's `duration_s`, then
`broll.transition_s`. (Until
0.3 these were 1 s and 0.4 s: a review found the long dissolves between the speaker and a saturated map read as
muddy double exposures, the map's colours washing over his face.) It sits under the camera card (z 10), the graphics and the captions. Captions, graphics placement and qa's
overlay gates ignore base-layer overlays, so they do not keep clear of the whole frame.

**Matched seams** (`transitions.style = "material"`, rushes#297; the default `"dissolve"` is the fade above, `"cut"`
has none). Instead of the same short opacity fade at every seam, each side of a span that joins the A-roll is chosen
from the frames themselves (`rushes.picture.transitions`, pure functions of two frames and `t`):

1. **Regions.** The A-roll frame at the seam (the last one before the span, or the first one after it, fitted like
   the master) and the insert's first (or last) frame each give a key region: an author-given **focus box** when the
   clip has a focus track (the same one the focus push reads, `rushes.broll_focus`: the insert's `focus` box, else
   `<clip>.focus.json`; the main rush's `.focus.json` for the A-roll), mapped through the insert's crop, fit and the
   push or focus move on that frame, else the **salient region**:
   the strongest blob of colour contrast against the frame's median colour (70 %) plus spectral-residual saliency
   (30 %, the same helper the thumbnail score uses), its box, mean colour and clarity (the blob holds the frame's
   standout mass alone and is not most of the frame).
2. **Match.** The score is the two clarities times shape (aspect), size and colour similarity, 0..1; a move that
   would scale the insert by more than 4x is never matched. A side scoring below `transitions.min_match` (0.45)
   cuts directly. Two focus boxes always map box to box.
3. **Move.** Over `transitions.match_frames` (12; 6-30, at most a third of the span, and a data visual keeps its
   read time) the insert starts scaled and moved so its region sits on the A-roll region, its colour shifted to the
   A-roll region's, and eases (ease-in-out, scale geometric) to rest; it is fully opaque after half the seam, so the
   second half is the shape settling. The way out is the same move backwards onto the next A-roll frame's region.
   The first frame of the seam is exactly the A-roll, the last exactly the insert (tests check pixel equality).

The seams are baked into the span clip's alpha (lossless FFV1 `yuva420p`), so the overlay itself gets no fade on a
matched side; broll.json records each one under the span's `seams` (`in` / `out`: frames, score, both regions) and its
frames count as fade for the opaque part below. qa's `broll_seams` gate checks every matched seam lies in 6-30 frames
and leaves its span a fully visible middle; `broll_seams_clear_of_words` checks no matched seam starts its way in
or finishes its way out inside a spoken word (the picture may move under continuing speech).
`broll_seams_caption_contrast` checks the rendered box of each burned caption on every matched frame
against `qa.caption_min_contrast`. Butt joins between two spans stay straight cuts. The audio is never
moved.

What happens to the A-roll frames under a span. The opaque part is the same frames everywhere
(`rushes.broll.opaque_frames`): from two frames after the first frame at or after `out0 + fade` (ffmpeg's fade
ramp can lag that long) through the last frame at or before `out1 - fade`. A test measures the rendered alpha at
23.976, 29.97 and 59.94 fps.

- **moves:** a span hides the A-roll only in its opaque part, inside the crossfades. A move that lies wholly in that
  part (with the frame after it) is left out; every move that shows, even partly, stays as planned, so it still covers
  its cut. A jump cut is exempt only when the frames on both sides of it are opaque and no kept punch-in covers it.
  A cut at a span's edge, or in a crossfade, is on screen and is covered as usual. Every other move keeps its id.
- **bokeh:** passes a piece through untouched when the opaque part of a span hides it whole. The crossfades show the
  A-roll, so a piece that shows in a crossfade keeps its blur, and the blur never changes mid-fade.
- **camoverlay** (`layout = "screen+cam"`, in a take without a camera rush): the overlay source for the span is the
  A-roll itself. It draws the span's frames of every piece the span crosses, in the camoverlay card; the cut-out reads
  each piece's matte from the right frame. The corner is scored on the span's B-roll clip, with the same
  busy/calm rules the camera overlay uses. A span without a face in the A-roll gets no card. With
  `layout = "screen"`, the B-roll plays alone. A take that has a camera rush keeps the camera card as before.
- **captions** do not avoid the A-roll face in the opaque part of a span (it is off screen there), but still avoid it
  in the crossfades. A cue that touches a span keeps the bottom baseline (`captions.position`), also when the picture
  is busy. It moves up, or to the top, only when the clip has text, or the drawing of a chart or map, under it
  ([captions](captions.md#placement)). If the speaker's card, or the A-roll face
  still showing through a crossfade, blocks the centred cue, the cue steps sideways clear of it (inside a 5% side
  margin); if no step clears it, it rewraps narrower onto one more row and steps again. If only the face cannot be
  cleared, the cue keeps clear of the card (a qa gate) with a warning. Only when nothing clears the card does it stay
  centred at the bottom, with a warning.
- **thumbnails** take the presenter from the recording, never from B-roll. B-roll frames can be a background or, in the
  `band` and `poster` styles, the whole picture. They use the analyzed camera presenter automatically for a
  screen-main take and the main-rush presenter otherwise.
- **shorts** cut from the master and may include B-roll spans.

## Review

`rushes review-pack` lists each span under `broll`, with its id, insert, layout, output times, the take time of the
anchor word (`src`) and the reason. A feedback `reject` writes edits.json `broll: [{insert, t, hide}]`. The broll
stage reads it through `work/edits_broll.json`: the veto re-runs the broll stage and the stages after it, and no
other stage that reads edits.json.

## Cache

With broll off (or no inserts), ingest's key leaves out the broll keys, and no stage keys on `work/broll.json`
(moves, bokeh, camoverlay) or on a broll overlay file (render, captions, graphics). Existing takes keep their keys.
