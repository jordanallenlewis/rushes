# moves

**Layer:** picture (after bokeh, before camoverlay)

## What it does

Plans the camera moves a talking-head editor makes by hand, on the base picture only. Camoverlay, graphics and
captions are composited after it and never move.

**A moment's move is intentional: driven by the content, and few. A first render had 70 moves in 8:47 and they read as noise.**
Between the moments the flow (below) keeps the camera slowly moving, with no hard cuts of its own. Every moment's move
is placed on something the speaker says, and its reason says what, in the speaker's words:

- **What is said** is `work/salience.json` (`rushes.salience/1`, written by plan): a score 0-1 and a reason
  (`key_point`, `emphasis`, `number`, `punchline`, `turn`) per kept sentence. A sentence needs `moves.min_salience`
  (subtle 0.5) to get a move; everything under it is left alone.
- **How it is said** (`rushes.picture.prosody`, cheap and CPU only: the cut stage's RMS envelope plus a short
  autocorrelation pitch estimate on `voice.wav`, a stage input, resampled to 16 kHz in blocks and processed in chunks; the
  autocorrelation is corrected for the analysis window's own decay and the shortest peak within 1 % of the best wins, so a loud second harmonic is not read as an octave error): a pause of 0.4 s or more before the sentence, a loudness peak and
  a pitch peak (each at least 0.75 standard deviations above the take's usual sentence). The strongest cue adds up to
  0.15 to the salience, and only when the salience is already 0.2 or more: delivery can tip a borderline point over the
  line, never make a flat sentence a point. The cues that did are named in the reason.

| Move | When | Reason shown in the review pack (examples) |
|---|---|---|
| **Punch-in** (cut-in) | a salient sentence starts within 2.5 s of a jump cut (a piece start): the framing tightens for that piece (1.04x or 1.06x, never more) and the cut back to wide is covered by the same change. With the flow on, only where the face visibly jumps at the cut (a hard punch only covers a jump cut) | `punch-in on a key point: 'The key thing to take away...' (after a 0.9 s pause, pitch peak)` |
| **Push-in** | a face piece of at least 6 s with a salient sentence in it: an eased push toward the face that starts at least 1 s before the sentence and ends on the piece's last frame at 1.06x at most, so the cut back to wide steps at most 6% | `push-in before the number '1.5 degrees'; 6% over 7.2 s toward the face` |

Every move records its moment (`moment`: sentence id, score, salience reason, cues, text, delivery cues) in
`work/moves.json`. An empty plan always says why (#452): on a take with face pieces and no camera move, and no planning
warning already explaining it, `warnings` gets one line, `no camera moves: N candidate(s) refused (...)` with the
refusals' reasons (each is in the agent-mind decisions), or `no camera moves: none was tried (...)`.

### Flow: the camera is rarely still (`moves.flow`, on by default)

The moments alone leave most of an interview static, and a hard punch-in at a cut reads as a jolt. With
`moves.flow = true` (the default in every built-in profile) the face pieces no moment took get one continuous, slowly
eased camera path, the way an editor keeps a talking head alive:

| Flow move | What it does | Reason (example) |
|---|---|---|
| **Slow push-in** (the default) | 1.00x to `push[1]` (subtle 1.08x, energetic 1.10x) toward the face, over about `idle_s` (a sentence or two), `ease-in-out`; never faster than a full push in `push_dur[0]` seconds | `slow push-in 1.00x to 1.08x over 8.0 s (flow: the frame is never still for more than 8 s) during 'So what we found was...'` |
| **Gentle drift** | after a push, a sideways pan at that scale by a quarter of the crop's free room, the face box always inside the crop | `gentle drift at 1.08x over 8.0 s (flow: ...)` |
| **Slow pull-out** | after a drift, back to 1.00x, eased | `slow pull-out 1.08x to 1.00x over 8.0 s (flow: ...)` |

- Each flow move lasts about `moves.idle_s` (subtle 8 s, energetic 6 s; at least `min_gap_s` and 3 s) and the next
  starts where it ends, so the frame is never still for longer than `idle_s`. Flow moves count in `max_per_min` and
  `min_gap_s` like every move, after the moments' moves (which always win the slots); a flow move the budget refuses
  leaves the one before running longer (slower), or the piece wide, and is recorded as a skipped decision.
- Each part of a slow zoom, including the last, can change scale by at most `(push[1] - 1) / push_dur[0]` per
  output second (about 0.0133 for subtle and 0.025 for energetic). If easing would make one part too fast, the planner
  divides the scale change in proportion to each part’s duration and shortens the zoom as needed. If a source
  card leaves only a fast part visible, the camera holds that framing. Before reversing within a shot, the flow
  holds scale for half a second or drifts sideways at constant scale.
- **Across cuts.** Where the face does not visibly jump, one move runs on across the cut (split at each cut:
  `ease-in`, `linear`, `ease-out`, so the speed carries across; `stroke` = `[part, parts]`, all `flow: true`) and the
  cut needs no cover. A move ends on a cut with a big face jump (30 px or more, or a cut retake / filler) near its
  planned end, and the next one starts 5% tighter or wider there: that small step covers the jump. Never two hard steps
  at neighbouring cuts; other jumps inside the flow follow the face matching rule below.
- **Where the flow meets other moves** (a punch-in, a chapter start, a screen piece) its scale ends within 6% of the
  next piece's, and at least 4% away from it across a visible jump, so that cut both covers the jump and stays soft.
- Flow moves are decisions (`move:<hash>`, a `considering` / `decided` pair each, reason quoting what is said) and are
  listed in the review pack. Rejecting one drops that move (its time goes to the move before it, so the path stays
  whole); review framings do not apply to flow moves. They never carry an SFX (`sfx`, `flow: true`).
- `moves.flow = false` turns it off (only the moments and the cut covers move the camera); `moves.style = "off"` too.

### What the approved storyboard says

Where the approved storyboard moves the camera in, that move is made whatever the budget and the gaps say. Where somebody
decided to hold the picture still, no push-in, punch-in or flow is planned; only a cut cover may change the framing there.
A part that says nothing about the camera is left to the profile.

### Hard punches and soft cuts

A hard punch (a punch-in, a static cut cover, the cut back to wide after either) is kept only where it covers a jump
cut and is at most 1.06x (a 6% step). Where face matching allows it, steps of 5.5% or more get a **4-frame soft dissolve**
(2 frames when a piece beside it is shorter than 6 frames), so the change mixes over a few frames instead of landing on
one. The framing change still covers the jump; the dissolve (`dissolves[]` with `soften: true`, `cuts[].soft` = its
frames, id `cover:<hash>`) only softens it, so rejecting it in review leaves the cut covered. Two punch-ins are never
neighbours. qa's `moves_cut_step` measures the instant scale step at every cut and fails above 7% (below).

### Close-ups (`moves.close_up`, off by default)

One 4K recording is usually cut as if there were a second camera. `moves.close_up` gives a style that cut: a number from
1 (off) to 1.5, the scale of a deliberate closer framing. A step of 4 to 10% looks like a mistake; one of 15 to 35% reads
as another shot.

- **When.** A sentence that matters (the same score as every moment) starts within 2.5 s of a cut between two face
  pieces. Its piece opens in the close-up and holds it; the next cut goes back to wide. The face does not have to jump at
  the cut: the new framing is the point. Never two in a row, never on a chapter start, never on a piece under 1 s, and
  within `max_per_min`, `min_gap_s` and the headroom cap. The eye line sits on the upper third.
- **Clear steps only.** Into and out of a close-up the scale changes by at least `moves.min_cut_step` (12% when that is 0
  or no more than the 7% qa allows any cut). So `close_up` has to be at least `1 + min_cut_step`. A push-in or the flow
  before it ends at most 6% above wide, and always that clear step below the close-up; the flow after it starts wide. A
  close-up that still has no clear step is dropped, and the edit is planned again without it.
- **It stays a cut.** No soft cut, morph cut, cover or storyboard dissolve mixes the frames around it.
- **Yours to change.** It is a `punch-in` move with `close: true`, so a review veto or framing works as on any punch-in. A
  reviewed scale too near the framing beside it is raised to the smallest clear step, and the reason says so; dragged out
  to the whole picture it is a veto. The approved storyboard's still and move wishes win.
- **It says when it cannot.** `warnings` names a recording without the room, a close-up smaller than asked, a value under
  `1 + min_cut_step`, and an edit where none could be placed, with the reasons.

While it is on, close-ups take the place of the small hard punch-ins. The reason reads
`close-up on a key point: 'The key thing to take away...'; held at 1.30x until the next cut`.

```
rushes run <take> --set moves.close_up=1.3 --set moves.max_upscale=1.35
```

### Region and reaction punch-ins (`moves.style = "energetic"`, #412)

On the main camera, a sentence whose loudness is at least two standard deviations above the take average
can trigger a `reaction-punch-in`. It targets the median face box within a quarter second of the loudest
sample. Without a nearby face detection there is no reaction move. These moves share the region zoom's
timing, spacing, rate and resolution limits. Review can reject either kind or change its peak scale and centre.

Commentary over game capture needs zooms driven by what happens in the picture, not by what is said. With
`energetic`, a piece of the main rush with no face and no screen (a camera picture: a game capture) gets a **region
punch-in** (kind `region-punch-in`) onto the box where something happens. The target is deterministic: the piece is
sampled 4 times a second in small gray frames, and a run of frames whose change is local (0.2% to 20% of the picture
moves by more than 24 luma levels; more is a pan, a cut or a fade) is one event, its box the union of the largest
moved area. The punch is a quick eased zoom in over 0.4 s that lands as the event starts, a hold while it lasts (at
least 1 s, plus 0.5 s) and the same zoom back out, all inside the piece, so every cut stays wide. The scale fits the
box with a 30% margin around it, up to 1.5x, and keeps at least 720 source lines (a 1080p source reaches 1.5x, a
720p one gets none); the crop is clamped inside the picture, so a box at the edge is in view without the crop ever
passing the source edge. It counts in `max_per_min` and `min_gap_s` like any move, ranks with the moments (score 0.6
to 0.9 with the event's strength), its reason names the event (`region punch-in 1.50x on the on-screen action at
3.00 s; holds 2.0 s`) and a review veto removes it. Its path is
sampled per frame (`path`) with its box (`box`). `moves_smooth` checks the zoom in, the hold and the zoom out each
on their own, at most 8% of scale per frame; qa's `moves_region_resolution` (present with either kind of punch-in)
fails one that leaves fewer than 720 source lines, or an artifact without `source_size`. `subtle` plans none and its
`moves.json` is unchanged. Gameplay moments (#411) and OCR changes are still pending as targets.

### Screen reframing (hands-off default)

**A screen recording stays whole and still.** That is the default for every kind of screen: a program, a browser, a
design tool, slides, a terminal. The picture goes closer only for a reason, and the reason is written down in plain words
(`work/screen.json` `framing`, the decision record and the move itself):

- the text being worked on is too small to read at normal size, or
- the person asks: `screen.reframe = "follow"` in the profile, or a framing on the moment in `edits.json`.

A salient sentence, a cut or a long still stretch is no reason. `screen.reframe = "auto"` does not depend on
`moves.style`. `screen.reframe = "off"` disables the screen framing and the QA path even for an explicit screen.

With `screen.source = "auto"`, each edit piece gets its own decision. A separate camera file
assigns the main file to the screen. `picture.layout = "pip"` alone does not: one recording can hold full-frame camera
shots and screen, so its pieces are measured. Set `screen.source` to `"camera"` or
`"screen"` to override detection. Use `"screen"` for a recording of a full-screen player whose controls stay hidden.

Auto compares two native frames up to 0.2 seconds apart. It looks for exactly matching pixels, flat runs in both
directions and sharp steps that persist at the same coordinates. A flat, still page with lines of text on it is a screen even with
few sharp steps (a nearly empty page, a 4K recording). A moving video can also qualify through a stable
progress track on a flat control strip. Uncertain pieces stay camera footage. Neither a missing face nor OCR or
chrome detections can turn a camera shot into a screen.

`work/screen.json` records the source, reason and measures in `decisions` for each piece. The measured score reaches
1 when all required cues for either pattern meet their thresholds. Screen pieces share 18 framing targets by
duration, at least four seconds apart within a piece. Each piece gets at least one target, even when there are
more than 18 screen pieces. Up to seven usable targets spread across the screen pieces determine one shared
content rectangle. Camera pieces neither contribute to the rectangle nor receive a crop. Only visible screen intervals are sampled for readability and OS chrome in QA.
The main source file is a stage input, so a changed screen recording invalidates this analysis.
Screen classification and framing share one ffmpeg pass. On screens at least 1280 pixels wide, framing reuses
RapidOCR lines from matching privacy scan frames, including frames with no text. Other targets use optional
Tesseract word boxes. The `ocr_engine` field reports `mixed` when both contribute.

- **When text is too small.** The stage measures the small letters (the height of an x) on frames at the recording's own
  size, from the shapes on the screen, without OCR. Under 0.52% of the picture height (5.6 px on a 1080p picture, about
  a 10 px font) they are too small; from there a close-up brings them to 0.75% (8 px). What counts is the text being
  worked on: the lines that changed since the last sample or hold the words being said. When nothing says where the work
  is, it is all the text on the screen. A few tiny marks among larger text count as part of that text.
- **A close-up is worth its size.** It is at least 1.25x; anything smaller is a nudge, so the whole screen stays. The
  zoom is capped by `screen.max_zoom` (2.5x, scaled down for sources below 4K: a 1080p recording reaches 1.25x). On a
  source of at least 3840x2160 the cap is at least headroom x `screen.max_upscale` (1.3, #485), so a 4K screen on a
  1080p master may reach 2.6x. `work/screen.json` `zoom_cap` records the cap used. When the recording has too few pixels
  the screen stays whole, and the reason says so.
- **It stays as long as its subject.** Views are settled over each run of neighbouring screen pieces, not piece by piece.
  A close-up holds while its subject is still inside it, a view seen before is used again exactly, and near-equal views
  become one. A view that would last under 4 s gives way to its neighbour.
- **It moves calmly.** One eased move of 1.2 s. When a cut comes with a new view, the move starts after the cut, so the
  picture never jumps at the cut itself.
- **`follow`** goes closer (1.25x or more) to where the work is even when the text is readable, with the same rules.

**Browser and system bars** (`screen.crop_chrome`) are decided once for the whole recording; `chrome_crop` in
`work/screen.json` gives the answer and why. Leaving a bar out needs a small zoom, because the crop keeps the picture's
shape, and that also takes a strip off the sides. A bar at the edge is seldom worth that, so `"auto"` (the default)
leaves bars out only when they are clearly a browser's or the system's (an address, browser menus, a clock) and nothing
else is cut off with them. `true` always leaves out what it finds, with the same crop from start to end; `false` keeps
everything. A program's own menu and toolbars ("File", "Edit", "Window", "Help" with no address or clock beside them)
are part of the program: no setting counts these words as a bar.

- No view of empty canvas (#468). A crop whose region has under 2% non-flat pixels (a pixel is flat when its 3x3
  neighbourhood spans 6 luma levels or less) is refused at planning time: the whole screen stays, and `work/screen.json` `rejected` records the refused view
  with its fill and reason.
- What a view contains (#484). Every sample records `fill` (the share of the view holding content) and `cut_text`
  (the share of its four edges that run through content) in `work/screen.json` `samples`, and each hold carries its
  `fill` in `work/moves.json`. Before that, a close-up whose edge cuts through a line of text moves (same zoom, at most 8%
  of its size, inside the content rect when it was inside it) to the nearest position where its edges lie in empty
  gutters; a view already clean is kept exactly. qa notices a hold of 8 s or more on a view under 5% fill
  (`info.moves.sparse_screen_holds`): `moves: sparse screen view at 12.40 s: held 9.0 s with 3% of it holding content`.
- Review decisions apply to screen reframes too (#469). Each hold and pan is a `move:` id of kind `screen-reframe` in
  the review pack; an edits.json `moves` veto (`rushes feedback apply` of a reject) leaves the view that move shows
  out (the source shows as recorded; a pan into it or out of it still eases), and a framing (`centre`, `scale`) gives
  that view the reviewer's crop, the scale kept within the screen zoom cap and the crop inside the picture. A framing
  at a moment that has no move is a close-up someone asks for: it holds from there to the end of its piece. Both are
  applied to the planned views before the holds and pans are built, so the other moves keep their ids; a vetoed view
  is listed in `work/screen.json` `rejected` and as a decision.

The whole screen needs no move at all. A close-up is a `screen-reframe` hold with eased moves around it. They live in `work/moves.json`, so render still has one authoritative transform path and applies one
source-resolution perspective crop before the picture fit.

- **Punch-in scales and framing.** The scale is the style's larger one (1.06x) for a moment of 0.75 or more (or right
  after a cut retake, filler or false start), otherwise the smaller (1.04x); two punch-ins in a row never share a scale.
  Two punch-ins are never neighbours (the cut after a punch-in is already covered by the return to wide). A chapter
  start skips the punch and returns to wide only when the cut or glide allows it. A push-in's end scale stays
  0.04 below the next punch-in, so that cut still changes framing (in practice a push-in no longer leads straight into a punch-in), and at most 1.06x.
- **Jump cuts are covered by the quiet category, not by more moves.** Moves are rare on purpose, so the jump cuts
  between them are handled by **cut covers** (below). `moves_jump_cuts` only checks cuts with no exemption and no
  dissolve, so the gate stays honest: it still fails when a planned cover does not change the framing, and when a cut recorded as `no visible jump` carries a measured face jump (`cuts[].jump_px`) of 6 px or more. Without `salience.json` no decorative move is placed but the covers still are.
- **Framing:** the crop is centred on the piece's median face box from the analyze track with the eye line on the
  upper third, and clamped inside the picture, so a move is never off-frame. Through a move the crop centre follows the
  share of the crop-width change, so every frame's rectangle mixes the start and end ones: a face at the picture's
  edge is never cropped mid-push. Without a face engine no move is placed and the reason is recorded; without
  `work/salience.json` none is placed either (nothing says where a point is).

### Cut covers (the quiet category)

A jump cut is hidden the standard editing way, separately from the moves: never animated, no SFX, not counted in
`max_per_min` or `min_gap_s`. For each jump cut that no move already reframes, the planner compares the face box over
the second before the cut with the second after it (analyze track; eye line, horizontal centre and width, in pixels
at 1080p) and chooses:

| Face jump | Cover | Decision id and reason (examples) |
|---|---|---|
| under 6 px | none: the cut is invisible and stays as it is, with the reason in `cuts` | `no visible jump (the face moves 3 px at 1080p)` |
| 6-30 px | Clean cut unless the boxes nearly coincide, when a two-frame dissolve can cover the jump | `clean cut to avoid mixing displaced faces` |
| 30 px and up | Static reframe at up to 1.06x when the piece and its neighbours allow it, otherwise the same matching rule applies | `static reframe 1.06x` |

**Face matching.** Two faces on the same rush are treated as the same presenter. All four corresponding box edges
must land within 8 pixels at 1920×1080, both in the source and after applying the final camera crops on the frames
either side of the cut. This applies to two-frame covers, soft cuts and presenter cards, including after retakes.
Otherwise the existing reframe or plain cut stands. Transitions to other rushes and screen crossfades are unchanged.

**The body across the cut** (#695). A still face says nothing about the hands: a dissolve between two talking-head
pieces whose hands, arms or shoulders moved shows two poses at once (ghosted hands and faces). So the stage measures
every join of two main-rush pieces (two camera pieces, or two screen pieces: see below): the last frame before the cut against the first after it,
160 px wide in gray, as the share of the picture whose luma changes by more than 24 (`pose_distance`, recorded as
`cuts[].pose`). Over 0.03 (`POSE_MATCH`) no dissolve of any kind is made there (cover, soft cut, morph cut or card
dissolve): the cut stays straight, with `clean cut: the body moves at the cut (5% of the picture changes)...` as its
reason. From 0.08 (`POSE_JUMP`) the pose visibly jumps however still the face is: the cut gets the static reframe
(a deliberate 1.06x punch-in, which a 4K source still allows on a 4K master within `moves.max_upscale`) when the
piece and its neighbours leave room, the cover records `pose`, and the flow counts it as a big jump; without room
it stays a straight cut.

**The hands across the cut** (#1000). A hand in a wider shot is far less than 3 % of the picture, it can be as bright as
the shirt behind it, and it can move while the dissolve runs. Rushes checks the frames each cut can blend, even with
camera moves off. An automatic blend needs up to four frames on each side. A requested dissolve uses its own length,
limited by the two shots. Rushes checks in colour for the hand-sized square (96 px of 1920) that differs most
(`hand_distance`, recorded as `cuts[].hands`). Lips that move are no hand, so a change that lies in the mouth is left out; one that reaches out of it is a hand. A few fingers right in front of the lips can be missed. A change of light over the whole picture is left out too. From 0.4
(`HAND_MATCH`, a hand about 30 px away) no dissolve is made. A join whose frames cannot be read gets none either.
Rushes checks each side separately. A shot counts as a view of the speaker if a face appears for most of the shot
or beside the cut. Even when samples are far apart, a face in the nearest sample within one second of the cut counts.
Both shots must count for the body and hand checks to apply. A blend you approved on the
storyboard between the speaker and a landscape or a screen, or between two of those, is made as asked: everything changes there. (A part that mostly shows the speaker
counts as the speaker also where it ends on something else: the blend then stays a cut.)
Where the face alone would have been blended, the cut is hidden another way: the piece is shown a clear step closer
(`moves.min_cut_step`, 12 %; `cover: "closer"`) when no other move is on it, both neighbours leave a full step, and the
source has the pixels. Without that room it is a straight cut, and `cuts[].exempt` says why.

Chapter starts and cuts hidden under the opaque part of a B-roll span get no
cover (a cover under a span's opaque part is dropped; a hidden cut is exempt as before). Covers are
decisions with ids `cover:<hash>`, listed in the review pack's moves section next to the moves; rejecting one writes
the usual `moves` veto (`kind` `cut-cover` or `dissolve`) and removes exactly that cover. Static covers sit in
`moves.json` `moves` (kind `cut-cover`, `ease` `hold`, so captions, graphics and the camera overlay keep clear of the
framed face like any move); dissolves are listed in `dissolves` and a `cuts` entry carries `cover: "dissolve"`.
Render applies the dissolves to the base picture in both the fast path and the window path. A covered cut that falls
on a window edge (an overlay edge, or the split at eight runs) is still drawn: each window reads the one neighbouring
frame, mixes it in and drops it, so the windows together equal one window. QA fails a `cover: "dissolve"` cut with no record in `dissolves`
and a `no visible jump` cut with no measured `jump_px`. B-roll hides a cut only in a span's opaque frames
(`rushes.broll.opaque_frames`); a `screen+cam` span, whose presenter card shows the A-roll without the moves, hides no cut while `camoverlay.enabled` is on (that setting is part of the moves key). A covered cut eligible for a dissolve inside such a card is tagged `cuts[].card`; camoverlay then mixes the 2-frame dissolve into the card's own pieces (the styled RGBA frames: picture, cut-out silhouette and shadow alike) (same frame count, `camoverlay.json` `dissolves`), and `moves_jump_cuts` counts the cut as covered only when that record exists.

Moves never run on a B-roll insert's own picture. A screen recording's push toward the UI that matters (its focus
box or `.focus.json` track) and its optional tilt or fan entry are planned by the broll stage on the same renderer
(`rushes.render.camera`): see [broll](broll.md) "Focus push for screen recordings".

**A cut between two moments of a screen** never moves the picture. The share of the screen that differs across the cut
decides: under 0.2% it looks the same and stays a plain cut. When any part of the screen (a quarter as wide and high)
changes by over 3%, a dissolve would show two pages, or ghost a presenter's face in the corner, so it stays a plain cut
too; in between (or unmeasured) the picture crossfades for `layout.transition_s`. `cuts[].coverage` records
`crossfade`, `cuts[].exempt` the reason for a plain cut. This works with `moves.style = "off"` too and does not count in
`max_per_min` or `min_gap_s`; `moves.cover_screen_cuts = false` gives plain cuts only. (Older runs may hold
`screen-zoom` covers and `ken-burns` moves; both are still read.)

**What the style says about cuts.** `transitions.cut` and `transitions.chapter` (`{ style, duration_s }`) decide the join
instead: `none` is a straight cut everywhere (a reframe may still land on it), `dissolve` a dissolve of that length. They
hold with `moves.style = "off"` and without a face finder too. A dissolve is left out, with the reason on the cut, where
the face or the body is in another place after it, where a close-up starts, where the shot is too short and where the intro plays between the two shots (that place gets no
dissolve of any other kind either). `chapter` counts only where a chapter starts on the cut. One cut can
differ from the style: reject or change its `transition:` in review.

Approving the proposed storyboard keeps the length set for each cut or chapter. A lone dissolve can use all but
one frame of either shot. When two blends share a short shot, Rushes leaves room for both.

### Density: why these defaults

Moments earn attention by being rare. The first version placed a punch-in at every other jump cut (70 in 8:47, about 8 a
minute, a move on most sentences, so none of them meant anything). A viewer reads a sudden camera change as "this
matters", which only works if few have one, so the salience threshold still keeps the moments' moves rare. The flow is
the other half: a slow continuous drift the viewer does not read as an event, but whose absence reads as a static,
locked-off shot. The budget is shared, with the moments first. The defaults:

| `moves.style` | max_per_min (any 60 s) | min_gap_s | min_salience | idle_s (flow) | push-in | push length | punch-in scales | cut cover | max_upscale |
|---|---|---|---|---|---|---|---|---|---|
| `subtle` (default) | 8 | 6 | 0.5 | 8 | 1.06-1.08x | 6-12 s | 1.04x / 1.06x | 1.06x | 1.10 |
| `energetic` (short-vertical) | 10 | 4 | 0.4 | 6 | 1.06-1.10x | 4-8 s | 1.04x / 1.06x | 1.06x | 1.15 |

- `max_per_min` counts every move (the moments' moves and each flow move; a flow move that runs across cuts counts
  once) in any 60 s window; `min_gap_s` is the least time between two moves' starts. The salience threshold keeps the
  moments far under the cap (a salience of 0.5 is a number, a turn, an emphasis or a signposted point, roughly one
  sentence in five); the flow fills the rest, about one move per `idle_s`.
- The best moments win the slots (score = salience plus delivery lift); a moment that lost to the cap, the gap or a
  neighbour is recorded as a skipped decision with the reason.
- Override with `--set moves.max_per_min=2`, `moves.min_gap_s=20`, `moves.min_salience=0.65` for fewer, or lower for more.

short-vertical crops to 1080x1920: a 16:9 1080p source has headroom 0.56 there (the fit already upscales it), so its
moves are capped at 0.56 x 1.15 = 0.64x, below 1: it gets no moves. A vertical (phone) or 4K source has the room.

## Resolution headroom

Headroom is source pixels per output pixel through the picture fit: a 4K source on a 1080p master has 2x, so its
moves stay lossless. The effective upscale of a move is its scale divided by the headroom. `moves.max_upscale` is the
largest effective upscale a move may add past the source resolution (0 = the style's preset). With
`moves.over_headroom = "cap"` (default) the scale is capped at headroom x max_upscale; with `"warn"` the planned scale
is kept. qa reports any effective upscale above 1.0 with its value and fails above `max_upscale`.

The headroom uses the decoded size of the main rush (rotated phone footage counts as rotated) and the master's frame:
the draft tier renders at 480p but plans against the master size (`moves.headroom_size`, set by the draft only), so a
draft shows exactly the moves the master will have.

## How render applies it

`rushes.render.camera`, shared with the zoom stage: per output frame, a crop rectangle (scale and centre, eased) as
one ffmpeg `perspective` filter with per-frame expressions (`eval=frame`, cubic), so the crop is sub-pixel accurate and
is resampled once. It runs at source resolution before the picture fit, whose lanczos scale is the only other resample
(none when the source is already the master size). `zoompan` and whole-pixel `crop` steps judder and are never used.
Both paths apply it after the picture plan and before the fit (window path: per base run; fast path: once on the
joined main picture, on output frames). The filter's timeline (`enable`) covers only the frames a move touches; every
other frame passes through untouched. With no move the filter graph is exactly what it was without the stage.
Shorts rebuild from the base pieces and carry no moves.

Placement follows the zoom: captions and graphics keep clear of the face where the moved frame shows it, and the
camera overlay scores every screen area a corner can show over the moves. These stages (and render) key on
`work/moves.json` only when a move is placed.

## Writes

- `work/screen.json` (`rushes.screen/1`): the cache-keyed sampled analysis, median source-pixel `content_rect`, OCR and
  estimated line-height evidence, warnings, and the screen segments mirrored into the authoritative moves artifact.
- `work/moves.json` (`rushes.moves/1`): the style and its resolved limits (`max_per_min`, `min_gap_s`, `min_salience`), the headroom, every move (`id`, `kind`,
  `out0`/`out1`, `f0`/`f1`, `scale0`/`scale1`, `centre` start and end, `ease`, `reason`, `moment`, `upscale`, its Take-time
  anchor) and every jump cut with its exemption and coverage choice. Screen cuts may also carry the requested camera
  overlay pop. Moves may carry an explicit `path` of keyframes instead of an ease.

Each move is an R2 decision `move:<hash>` (kind, rush, Take time of its first frame) and is listed in the review pack.
A `reject` of a `move:` id in `rushes feedback` writes an edits.json `moves` veto (`{kind, t, hide}`); the stage leaves
that move out and records "vetoed in review". Vetoes come off after planning: the alternation, push end scales,
per-minute slots and ids stay as if the move were placed, so rejecting one move removes exactly that id and changes
no other. A vetoed punch-in shows its piece wide, and the next piece stays wide too ("after a vetoed punch-in").
The veto lives in edits.json `moves`, which is left out of edits.json's key for every other stage (plan, cut, scan,
graphics, thumbnails, shorts, render): only the moves stage re-runs, through its own copy `work/edits_moves.json`,
and the stages after it see the change through `work/moves.json`.
The stage emits one `considering` (candidates, criteria, scores) and one `decided` (choice, reason, rejected options,
confidence, decision id) event per decision, including the moves it left out, the jump cuts it left uncovered, and
why.

## Gates (qa)

- `moves_smooth`: per move the sampled scale and centre are monotonic, and the largest frame-to-frame second
  difference is at most half the largest first difference (a stepped, zoompan-like path fails); a camera move (not a
  screen reframe) also changes the scale and the crop centre by at most 0.005 per frame (`MAX_RATE`), so a move squeezed
  into a few frames fails as the step it is. The planner checks every move it makes against the same rule
  (`smoothness`). A short still can hold the previous framing when a glide would be too fast.
- QA reports the fastest automatic slow zoom in `info.moves.max_slow_scale_per_s` in `out/qa.json`. It measures
  the absolute scale change divided by output duration for each push-in or pull-out, excluding punches and
  reviewer framings. A plan without slow zooms reports zero.
- `moves_softness`: effective upscale at most `max_upscale`.
- `moves_jump_cuts`: every jump cut that is not exempt has a verified framing change or crossfade; this includes
  visible cuts on screen-main takes.
- `moves_cut_step`: the instant scale step at every cut (the scale on the cut's first frame against the frame before)
  is at most 0.07. The planner keeps every step at 0.06 or less (hard punches at 1.06x; flow steps 0.05), so the
  defaults pass with margin, and the old instant 1.10x punch (a 0.10 step) fails. The one exception is a cut into or
  out of a close-up the plan marks (`close: true`), when its step is at least the plan's `min_cut_step`
  (`info.moves.close_ups`, `max_close_up_step`; `max_cut_step` leaves these out). Screen cuts, cuts into or out of a
  `screen-reframe` and cuts hidden under a B-roll span are not measured. `info.moves.max_cut_step`, `cut_step_limit`
  and `jarring_cuts` (the failing cut frames) are in `out/qa.json`.
- `moves_soft_pose`: no dissolve (soft cut or morph cut) whose two sides' face boxes differ by more than 8 px at
  1080p (`MATCH_PX`: the largest move of any of the four box edges, measured within 0.25 s of the join), which would
  show two faces for a few frames. Every planned soft or morph dissolve records that measure as `pose_px`; the
  planner makes no dissolve where it cannot measure it: each side of the join is looked up in the face track of its own
  rush, and a side whose rush has no track (today only the main rush has one) or no face sample within 0.25 s of the join (`JOIN_REACH_S`, the same window: a matching box from further away is no measurement of the frames a dissolve mixes, #440; the `analyze.fps` default of 5 samples per second puts one there on each side, a lower rate leaves some joins unmeasured) is unmeasured: the cut stays clean and `considered` says why. The gate fails a dissolve above 8 px
  (`info.moves.mixed_pose_dissolves`) and one with no `pose_px` (`unmeasured_pose_dissolves`). It also reads the frames
  of every dissolve between two views of the speaker from the recording again and fails one whose hands or body are in two places
  (`info.moves.blended_hands`), whatever the plan says.
- **No accidental steps, morph cuts** (`moves.min_cut_step`, default 0.12, #195). An instant scale change at a face cut
  smaller than this (the 4-6% hard punches, a push-in's reset to wide at the cut) reads as an accident, not a new
  shot. The planner leaves out a held punch-in or static cut cover that would make one (its decision
  says why). A hard punch-in steps at most 6%, so above that value none is planned at all and the piece stays free for
  a push-in or the flow (#452). When time permits, a move starting on the cut eases from the previous framing.
  A still piece can glide back to wide over at least 1.5 s, allowing half a second at wide before the next move
  in that shot. If the glide and rest do not fit, the camera holds the previous scale and centre across the cut,
  even at a chapter start. The next automatic push or pull starts from that framing if it can do so smoothly
  within the speed limit. If it reverses the zoom, the hold lasts at least half a second. With no move in
  the piece, the hold lasts to the next cut.
  A same-angle cut where the face still visibly jumps (`SEE_PX`, or a retake / filler /
  false start was cut there) and nothing covers it (no B-roll or card, no dissolve, a chapter start or a clean cut
  included) gets a **morph cut**: the 8 frames around the join are blended (`dissolves`, `morph: true`, a `cover:`
  id; no frame added or lost, audio untouched; 4-6 beside a short piece, none under 4). qa counts it as covered. A face-box
  move over 8 px (`MORPH_MAX_PX`, the largest edge move; a crossfade would show two faces) gets no morph and stays a clean cut, and at most 6
  morph cuts fall in any 60 s (`MORPH_PER_MIN`); `considered` says why (#426).
  `0` keeps the old small hard punches.
- Uncovered jump cuts (a notice, never a failure; `info.moves.uncovered_jumps`, #195): every cut where the face
  visibly jumps (`jump_px` at least 6 px at 1080p) and nothing covers it is listed with its time, the jump and why:
  no B-roll or presenter card hides it, no dissolve mixes it, and the framing does not change by a deliberate size
  (at least 12%, `DELIBERATE_STEP`). Exempt cuts are listed too: a chapter start, a clean cut kept to avoid mixing
  displaced faces, no room. The small hard punches the planner makes (4-6%) are listed as "reads as an accident, not
  a new shot": the review of the NASA example found exactly those cuts. Each one is a line in qa's notices
  (`moves: visible jump cut at 37.84 s (the face moves 15 px): chapter start`).
- `screen_readable`: sampled rendered screen text is estimated at 1.2% or more of master height, from OCR boxes or an
  edge-component estimate. A warning is no reason to move: a still screen is fine when it can be read. The edge estimate leaves out straight edges longer than a text line (column boundaries,
  table rules, box outlines) first, so text set against them is measured rather than merged into a shape too big to
  be text. The gate's limit and method are unchanged. It warns by default, so uncertain/no-OCR
  evidence or text that remains too small at `screen.max_zoom` does not stop a hands-off run.
- `no_os_chrome`: sampled master frames on screen segments contain no detected browser/OS chrome. This is a failure,
  only for bars the moves stage left out or did not judge. Bars it kept on purpose (`chrome_crop`) are reported as
  `info.screen.chrome_kept` with the reason and never fail.
  OS chrome is recognised by what it shows: a clock, browser or menu words, or a busy edge strip (a dock or taskbar).
  "File", "Edit", "View", "Window" and "Help" alone are the recorded program's own menu bar; they count only next to a
  clock or browser words (an address, bookmarks, history) at the top of the frame.
  A busy edge strip that OCR reads app words in (a web app's own side nav or bottom tab bar) is the app, not chrome;
  without OCR (no Tesseract) a busy strip still counts.

## How to drive it

```
rushes run <take> --profile talking-head
rushes run <take> --set moves.style=energetic --only moves render
rushes run <take> --set moves.flow=false
rushes run <take> --set moves.idle_s=10
rushes run <take> --set moves.style=off
rushes run <take> --set moves.over_headroom=warn --set moves.max_upscale=1.15
rushes run <take> --set screen.reframe=follow   # close-ups on a screen recording
rushes run <take> --set screen.reframe=off
```
