# The review pack with decision ids (`rushes review-pack`)

`rushes review-pack <take> --profile <name> [--out RUN] [--dest DIR] [--json]` lists every reviewable decision of an
edit, each with an id that stays the same while the decision does. Feedback (a person's notes, an agent, the v0.3
feedback file) refers to decisions by these ids. The command reads only files the run already wrote and never runs a
stage. It needs `work/edl.json`: run at least `rushes run <take> --to cut` (or a draft) first.

It writes two files, by default to `<run>/work/draft/`, where the draft video goes:

| File | What |
|---|---|
| `review.json` | The pack (`rushes.review_pack/1`, schema in `src/rushes/data/schema/artifacts/review_pack.json`) |
| `review.md` | The same as tables, ids first, for reading next to the draft |

`--json` prints the pack in the v1 envelope, plus `path` and `summary` (the two files). Writing the same pack twice
gives identical bytes: there is no timestamp in it.

To answer the pack decision by decision, see [how-to/feedback.md](../how-to/feedback.md) (`rushes feedback apply`).

This is not the `rushes review` pack. That one ([review.md](../review.md)) is written to `out/review/` from a
finished master: filmstrips and waveforms at each cut, the gate table and a contact sheet. When it exists, this pack
links to it under `links.review`.

## Contents

Every entry starts with five fields:

| Field | What |
|---|---|
| `id` | Which decision this is. Stays the same while its take-time anchor does (see below). Refer to it in feedback |
| `rev` | What the decision is now: 8 hex digits over everything a person can change about it (text, title, parameters, box, placement, duration, end). Editing a caption's text keeps its `id` and changes its `rev` |
| `n` | The entry's 1-based position (output order; source order for removed sentences), for display only. Never refer to an entry by `n` |
| `anchor` | `take` (anchored in take time; `src` is that time), `sentence` (anchored on a sentence id whose take time is unknown, because there is no `sentences.json`; `src` is `null`), `end` (tied to the end of the video: an end card; `src` is `null`), `out` (no take-time anchor, because it sits outside every kept piece; `src` is `null`) or `section` (music and ambience, which belong to a part of the video and have no `src`) |
| `key` | The canonical anchor the id hashes. A consumer (the feedback step) can refuse an id whose key no longer matches |

and `stale`: `true` when the stage that wrote the entry ran on an earlier `work/edl.json` than the current one, which
means it has not re-run since the cut changed (for example after `rushes run --only cut captions`, graphics and the
camera card are stale and captions are not). Each finished stage records in `state.json` the fingerprint of every
run-folder file it read (`stages.<stage>.inputs`), the same fingerprint its cache key uses, and the pack compares the
recorded `work/edl.json` fingerprint with the current one. So a forced re-run of the cut that writes the same EDL
under the same key leaves its consumers fresh, as it leaves them cached. For a run from before stages recorded their
inputs, the file's modification time against `work/edl.json` decides. Each stale file is named in `warnings`, with
the stage that wrote it and the command that re-runs that stage (`rushes run <take> --profile <profile> --force
--only <stage>`).

Times are seconds. `src*` is take (source) time, `out*` and `t*` are output time, and `f0`/`f1` are output frames at
`out_fps`.

| Key | Entry | Fields |
|---|---|---|
| `cuts` | a kept piece of the EDL | `rush`, `src0`, `src1`, `out0`, `out1`, `f0`, `f1`, `frames`, `sids` (its sentences), `text`, `sentences` (each sentence's `sid`, `src0`, `src1`: its whole take time, which a split sentence runs past the piece; a dragged edge must pass the middle of the part inside the piece. `reasons`, when there are any: the cut flags that drop it unless `edits.json` `keep` holds it), `words` (each word of its sentences: `ref`, `text`, `src0`, `src1`; one that does not play has `out`: `hand` a person took it out, `trim` the cut did, `left` the approved storyboard or the cut left it out; `rest` says that a piece ends right beside it, so a part of its sound can still be heard and `out` cuts it closer. `tight` on one that plays: it runs into the word beside it, so taking it out may be heard. Feedback `words` takes the `ref`); a piece without words has no `text` or `sentences` but a `reason`: why it is in the edit, in plain words |
| `removed` | a sentence outside the edit, or a stretch without words a person left out | `sid`, `src0`, `src1`, `text`, `reasons`, `says`, `stays` (below) |
| `trims` | a word-level trim inside a kept sentence (`work/trims.json`: filler, repeat, false start), cut or kept | `rush`, `reason`, `text` (its words), `action` (`cut`/`keep`), `why`, `src0`, `src1` (the words), `cut0`, `cut1` (the span removed, cut only), `says`, `stays` (below), `ref` (the `trim:<rush>:<ms0>-<ms1>` anchor) |
| `chapters` | a chapter | `t`, `title`, `plan_sid` (the planned sentence, its anchor), `sid` (the kept sentence it opens on), `src` |
| `captions` | a caption cue | `t0`, `t1`, `text` (one line per row), `src`, `placement` (`baseline`, `style`, `box`) when placed |
| `graphics` | a graphics card | `kind`, `template`, `params`, `reason`, `out0`, `out1`, `f0`, `f1`, `src`, `box`, `clip`, `ref` (the stage's own `gfx-NNN-kind` id) |
| `overlays` | an overlay of another stage (the camera card) | `kind`, `owner`, `out0`, `out1`, `src0`, `src1`, `box`, `ref` |
| `moves` | a camera move or a cover over a cut (`work/moves.json`), present when the moves stage placed any | `kind`, `out0`, `out1`, `src`, `scale0`, `scale1`, `ease`, `centre`, `reason`, `ref` |
| `joins` | a join where the sound leads or trails the picture, present with `cut.split_edits` when one was split | `kind` (`J` the sound first, `L` the picture first), `frames`, `out0`, `reason`; it has no `src` |
| `sound` | a soundscape choice (only when the soundscape made any): the music per section, the ambience bed, each SFX | `kind` (`music`, `ambience`, `sfx`), `choice` (track, source or SFX asset; `none`), `out0`, `out1`, `reason`, `ref` (the id in `work/audio.json` or `work/sfx.json`), `candidates` (what was weighed), `track` (music of your own or generated: where in the track it starts and ends, its outline and what was done to it) |
| `broll` | a B-roll span (`work/broll.json`), present when the broll stage placed any | `kind` and `insert` (the insert name), `phrase`, `layout`, `out0`, `out1`, `src` (take time of the anchor word), `reason`, `ref` (the stage's own id) |
| `cards` | a local or network source card (`work/cards.json`) | `url`, `phrase`, `out0`, `out1`, `src`, `reason`, `ref` (the stage's own id) |
| `intro` | where the intro goes, present with an intro | `place`, `requested`, `src`, `out0`, `hook_sid`, `duration`, `reason` |
| `cold_open` | the line copied to the front, present with a cold open | `sids`, `source`, `reason`, `text`, `out0`, `out1` |
| `layout` | a face beat (`work/layout.json`), present when the layout stage placed any | `kind` (`face`), `out0`, `out1`, `src` (take time of the first word), `text`, `reason`, `cues`, `ref` (the stage's own id) |

Top level: `id_scheme` (`rushes.decision-id/1`), `out_fps`, `runtime`, `source_duration`, `counts` per key,
`warnings`, `inputs` (the run files it read), `missing` (optional files that were absent and what that leaves out) and
`links` (`draft`: the draft video under `work/draft/` if there is one; `review`: `out/review/review.md`).

Where the entries come from:

- **Captions** come from the cue list the captions stage writes into `captions.json` (`cues`: output times, text and
  `w0`/`w1`, the first and last source word). A `captions.json` from an older run has no cue list. Then the cues are
  rebuilt from `work/words_out.json` with the profile's `captions.max_chars` and `captions.lines`, with a warning, and
  their anchors are found by snapping (below).
- **A caption's `src`** is the take-time start of the source word the cue starts on. When that word starts before its
  piece (the cut clips its head), `src` is the word's real start, before the piece.
- **Graphics** come from `work/graphics.json`, not from their overlay file, so each card is listed once with its
  template, text and placement reason. The graphics stage records what each card is tied to (`anchor`: a sentence, with the card's
  ordinal there for an `edits.json` card; the take time of a spoken word; or the end). A card with nothing to tie it
  to has no `anchor` and is snapped (below).
- **Pieces without words** (`cut.engine` `highlights`, `silence` or `auto-editor`): the `reason` comes from
  `edl.json` (what the cut wrote on the piece), and stays away when no record says it. A
  stretch `edits.json` `cut_spans` leaves out is listed under `removed` with `rush` and without a `sid`. In an edit by
  words the loud moments and the waits put back in Review are such pieces, and what the cut left out of a loud moment
  (`edl.json` `left_out`) is listed the same way.
- **Overlays** of a stage that the profile switches off are left out, as the render leaves them out. An overlay
  without a box has no `box`.
- **Removed** lists every sentence that is not in the EDL's kept list, with `reasons`: its retake flags (`retake`,
  `filler` ...), `edits.json` when the take's edits file cuts it, or else the code of the record that knows it:
  `length` (`work/selection.json`: left out to keep the video short), `cut_off`, `damaged`,
  `no_voice`, `no_clean_cut` or `fragment` (the cut's own notes in `edl.json` `warnings`), `not_chosen` (the highlights
  engine took other moments), `quiet` (the silence and auto-editor engines heard no sound) and `partly` (they kept only a
  part of it). With an approved storyboard `storyboard` says that it is on
  no part of it. `unknown` says that no record has a reason. A flagged
  sentence the silence and auto-editor engines still keep is not listed. A privacy cut takes precedence over other
  reasons. Its reason is `scan` and its text reads “a private sentence”.

## Why something is cut

`says` on every entry of `removed`, `trims` and `gaps` is why, in one plain sentence: "Cut: starts the sentence again",
"Cut: filler word", "Cut: says it twice". All sentences come from one table, `src/rushes/why_cut.py`. The studio, `review.md`,
`rushes review`, `rushes review-pack` and the MCP tools show this text and have no words of their own. `reasons`, `reason` and
`why` stay the codes for programs. A run made before the reason was stored gets it from the kind.

`stays` is there for a repeat, a false start or another take when the words that stayed are clear: `text`, their place in the
recording (`src0`, `src1`) and when they are said in the edit (`out0`). A restart can drop an opening word or add a word
in the middle. For example, “and we are seeing the impacts” can link to “we’re now seeing impacts”.
The link starts on the repeated words, skipping a hesitation before them. A hesitation in the middle still appears
in the quote. The link shows up to eight words, even when a later word helps identify the restart.
Without a clear match there is no link.

`gaps` lists every stretch of the recording between two parts of the edit, before the first and after the last: `rush`, `src0`,
`src1`, `out0` (where the edit jumps over it), `says`, `stays` and `of`, the `removed:` and `trim:` ids that lie in it. A wait has
an empty `of`. A gap is no decision and has no id.

To add a kind of cut, write its sentence into the table first: `tests/test_why_cut.py` fails for a kind without one.

## Decision ids

An id is `<kind>:<h>`, where `<h>` is at least the first 10 hex digits of SHA-256 over the canonical JSON (sorted keys,
no spaces) of the entry's `key`. Graphics and overlays carry their kind, normalised to `[a-z0-9-]`:
`graphic:link-card:3fa9c1e2b0`, `overlay:camera:b4d67da1c9`.

| Decision | `key` (the anchor) |
|---|---|
| `cut:` | rush, source start and end in milliseconds |
| `removed:` | the sentence's source start and end; for a stretch without words its rush too |
| `trim:` | rush, and the removed words' source start and end (rev: action, why, cut points). `keep_trims` in `edits.json` takes this id or the `ref` anchor |
| `chapter:` | the plan's sentence: the take-time start of its first word (`["sid", <id>]` without `sentences.json`) |
| `caption:` | the take-time start of the source word the cue starts on |
| `graphic:<kind>:` | kind, and the take-time start of the word it is tied to (a sentence's first word, a spoken link's word), then for a card from `edits.json` its ordinal among the cards at that sentence; or `end` |
| `overlay:<kind>:` | owner, kind, and the rush and take-time start |
| `move:`, `cover:` | the move's kind (for example `push-in`, `punch-in`, `ken-burns`, `screen-reframe`; for `cover:` `cut-cover` or `dissolve`), rush and the take-time start of its first frame; listed under `moves` only when the moves stage placed any (`work/moves.json`, the same ids); feedback `reject` vetoes the move; `change` of a `move:` takes its framing |
| `music:` | `["music", <section>]` (intro, body, outro, or `full` for one track under everything); feedback `reject` sets `sound.music = "none"` for the whole video |
| `intro:` | the clean take-time sentence boundary after the hook; feedback `reject` sets `intro.place = "start"` |
| `cold_open:` | `["main", <start ms>, <end ms>]` of the copied line in take time; feedback `reject` turns the cold open off, `change` with `sid` opens on another sentence. Its copied pieces carry `cold_open: true` in `cuts`, and their `cut:` key ends in `"cold_open"` so it never equals the body piece's |
| `ambience:` | `["ambience"]`; feedback `reject` sets `sound.ambience = "none"` |
| `split:` | listed under `joins`, only with `cut.split_edits`. In the cut: rush, the end of the last word before the join and the start of the first one after it in ms (and `"cold_open"` for a join inside the copied opening). For B-roll `["broll", <insert>, <ms>, in or out]`, for the presenter `["layout", <ms>]`. Feedback `reject` adds the id to `cut.straight_joins` |
| `sfx:` | the event kind (graphic, transition, punch-in ...), rush and the take time of the event in ms. The pack keeps the id from `work/sfx.json`, including any number such as `-2` when another sound at the same time was left out. Feedback `reject` adds the id to `sound.sfx_mute` |
| `broll:` | the insert name and the take-time start of the span's anchor word (the first matched word); the same ids the broll stage writes to `work/broll.json`; feedback `reject` vetoes the span (edits.json `broll`), `change` takes `hold` and `time` |
| `card:` | the URL and take-time start of the trigger phrase; feedback `reject` vetoes the card (`edits.json` `cards`), `change` is not supported |
| `layout:` | `["face", <take-time ms of the beat's first word>]`; the same ids the layout stage writes to `work/layout.json`; feedback `reject` vetoes the beat (edits.json `layout` `{t, hide}`), `change` with `move: {out0, out1}` moves it (a veto plus a pin) |

The rules that make ids stable:

- **Take time, never output time or position.** Cutting or lengthening one piece shifts the output time of everything
  after it. Every key is in take time, so only the decision that changed gets a new id: a changed piece gets a new
  `cut:` id, and its neighbours, the captions and the cards keep theirs.
- **Which, not what.** The key says which decision it is. Everything about what it is now (a caption's text and
  placement, a card's parameters, box and duration, a camera card's end and box, a chapter's title) is in `rev`.
- **The plan's sentence for a chapter.** When the planned sentence is cut, the cut stage opens the chapter on the next
  kept sentence. The chapter's key stays on the planned sentence, so keeping that sentence again does not make it a
  new chapter. Only its `rev` changes. The graphics stage ties a chapter card to the same planned sentence.
- **Snapped to words when there is no recorded anchor.** For older files without the captions cue list or the graphics
  anchor, a start in output time is mapped back to take time from the one piece that shows it (at a cut instant, the
  next piece, as for its rush). It then becomes the start of the word that contains it, or the next word in a gap
  (within 5 ms for a caption, half a frame for a card), so rounding never moves it.
- **Integer milliseconds with an off-centre edge.** Seconds become milliseconds with `floor(t * 1000 + 0.4863)`.
  Frame instants at 29.97 and 59.94 fps can land exactly on a half millisecond, where float noise could round either
  way. The rounding edge is moved away from them.
- **Clashes without position.** Two different keys whose hashes share the first 10 digits both get longer hashes, one
  digit at a time, until they differ (as git abbreviates commits). Only identical keys (two cues starting on the same
  word, two camera cards from one start) are numbered `-2`, `-3` and so on, in the order of an ordinal nobody edits:
  where they start in the output, then the stage's own id (a cue's place in the captions stage's list). Editing one
  of them changes only its `rev`; no `-N` moves to the other. Two `edits.json` cards at one sentence are not
  duplicates: each carries its ordinal at that sentence in its key. Shuffling the inputs never changes an id.

A changed piece still changes the entries that start with it: a camera card that starts at a moved piece start gets a
new id, and one that only ends there gets a new `rev`. A caption whose start word is now cut is a new cue.

Tests: `tests/test_review_pack.py` checks the rules with Hypothesis, with camera rates at 24, 25, 29.97, 30 and
59.94 fps and an output rate that may differ from the camera's. The properties are:

- A re-run gives identical ids and revs.
- Moving one piece's start and/or end changes only that `cut:` id.
- Moving one anchor (a caption's start word, a card's sentence, a chapter's planned sentence, a removed sentence's
  span, a camera card's start) changes only that id.
- Editing a caption's text, a card's hold or parameters, a camera card's box, a chapter's title or a removed
  sentence's reason keeps every id and changes only that rev.
- Ids are unique, forced hash clashes (one-digit hashes) are resolved by length, and shuffling the inputs changes
  nothing.
- With duplicate anchors (two cues on one start word, two cards on one anchor, two camera cards on one start),
  editing one duplicate keeps every id.

On the sample take, a re-run without edits and one sentence cut in `edits.json` (`--only cut captions`) are checked
as well, and that a forced re-run of the cut alone leaves nothing stale.

## Example

```json
{
 "schema": "rushes.review_pack/1",
 "id_scheme": "rushes.decision-id/1",
 "out_fps": 30.0,
 "runtime": 41.2,
 "source_duration": 52.0,
 "counts": {"cuts": 8, "removed": 4, "trims": 0, "chapters": 0, "captions": 31, "graphics": 1, "overlays": 0},
 "cuts": [{"id": "cut:340dd90fdc", "rev": "f515fa77", "n": 1, "anchor": "take", "key": ["main", 300, 8600],
           "rush": "main", "src0": 0.3, "src1": 8.6, "out0": 0.0, "out1": 8.3, "f0": 0, "f1": 249, "frames": 249,
           "sids": [0, 1], "stale": false, "text": "Welcome to this short sample take. ..."}],
 "captions": [{"id": "caption:ad30f9b8c7", "rev": "44cd865d", "n": 1, "anchor": "take", "key": [560],
               "t0": 0.26, "t1": 2.25, "src": 0.56, "text": "Welcome to this short sample take.", "stale": false}],
 "graphics": [{"id": "graphic:lower-third:7cd978e6e8", "rev": "c132cd33", "n": 1, "anchor": "take",
               "key": ["lower-third", 560], "kind": "lower-third", "template": "lower-third/clean",
               "params": {"title": "...", "subtitle": "..."}, "out0": 0.0, "out1": 5.0, "f0": 0, "f1": 150,
               "src": 0.56, "box": {"x": 0.04, "y": 0.75, "w": 0.36, "h": 0.19}, "ref": "gfx-000-lower-third",
               "clip": "work/graphics/gfx-000-lower-third.mov", "stale": false}]
}
```

(Shortened: `removed`, `trims`, `chapters`, `overlays`, `warnings`, `inputs`, `missing` and `links` are always present.)
