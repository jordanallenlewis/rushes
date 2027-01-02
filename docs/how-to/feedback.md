# Give feedback on a draft by decision id

You (or the agent driving Rushes) have looked at a draft and its review pack (`rushes review-pack`,
[reference/review-pack.md](../reference/review-pack.md)). Write what you think of each decision in
`<take>/feedback.json`, and `rushes feedback apply` turns it into edits. Every change it makes is reported with the
decision id it came from.

## 1. Write the feedback file

Copy ids (and, to be safe, `rev` and `key`) from `work/draft/review.json`:

```json
{
 "schema": "rushes.feedback/1",
 "decisions": [
  {"id": "cut:340dd90fdc", "action": "reject", "rev": "f515fa77"},
  {"id": "caption:ad30f9b8c7", "action": "change", "rev": "44cd865d", "text": "Welcome to the sample."},
  {"id": "graphic:lower-third:7cd978e6e8", "action": "change", "hold": 3.0, "place": "top-right"},
  {"id": "chapter:5c1d0e8a7b", "action": "approve"}
 ],
 "notes": [{"t": 12.4, "text": "the card comes in too early"}],
 "text": "Overall a bit long; tighten the middle."
}
```

Rejecting a spoken piece removes **whole sentences**. Check its `sids` in the review pack and look for the
same ids in other pieces. To remove just a few words, use `change` with `words`. If the rejections together
would leave the edit empty, Rushes skips those rejections and explains why in `for_agent.unmapped`.
It also skips a rejection if the same stretch without words plays elsewhere or if it cannot tell which
of several sentences play in the piece.

`action` is `approve`, `reject` or `change`. What each decision takes:

| Decision | `reject` does | `change` takes |
|---|---|---|
| `cut:` (a kept piece) | cuts its sentences (`edits.json` `cut`, and out of `keep`) | `edges`: `{"src0": s, "src1": s}` (either or both), the piece's new start and end in take seconds (a dragged edge). The cut keeps or drops whole sentences, so a removed sentence whose middle the new edge passes comes back (`keep`), a sentence of the piece whose middle it leaves out goes (`cut`), and a cut filler it passes is kept (`keep_trims`). A sentence split over two pieces (by a cut filler or a long pause) is judged on the part inside the dragged piece only; when that part goes, the whole sentence goes, from the other piece too (a warning says so). Where something already holds a sentence where it is, the drag undoes it instead, so dragging back restores `edits.json`: a sentence out only because `edits.json` cuts it leaves `cut`, a sentence `keep` holds against a cut flag leaves `keep`, and a filler kept by a veto leaves `keep_trims`. An edge dragged out into a wait without words brings that part of the wait back (`keep_spans`, as a piece of its own), up to the removed sentence or filler it reaches. An edge stops at the piece next to it and at the ends of the recording (a warning says so). An edge that did not move or passes no sentence's middle and enters no wait changes nothing, and a drag that would leave out every sentence of the piece is refused (select individual words to remove less); both are listed under `for_agent.unmapped` with why. A piece without words (`cut.engine` `highlights`, `silence` or `auto-editor`, a loud moment, or a wait brought back) has no sentences to go by: `reject` leaves that stretch of the recording out (`cut_spans`, such as `main:5000-8000` in milliseconds), and its edges go exactly where they are dragged (`keep_spans` for what comes in, `cut_spans` for what goes out). `src0` / `src1` must be finite numbers, and the start must stay before the end. `words`: `{"out": [ref], "back": [ref]}` (either or both), single words of the edit to take out or to put back, by the `ref` the review pack lists under `words` of each cut. A word taken out goes into `cut_words` and leaves `keep_trims`; a word put back leaves `cut_words`, and when the cut itself or an approved storyboard had left it out, `keep_trims` or `keep` brings it in while its other words stay out. So the later choice stands. See [the cut stage](../stages/cut.md#one-word-at-a-time) |
| `removed:` (a sentence, or a stretch without words, left out) | keeps it (`keep`, and out of `cut`; a stretch leaves `cut_spans`, or goes into `keep_spans` when the cut itself left it out) | nothing |
| `chapter:` | drops it from the chapter list (no chapters left: `plan.chapters = false`) | `title` |
| `intro:` | sets `intro.place = "start"` | — |
| `cold_open:` (the line the video opens on) | no cold open (`edits.json` `cold_open: "off"`); the line stays in its place in the body | `sid`: the id of the sentence to open on instead (`edits.json` `cold_open`), from `work/transcript.txt`. The copied pieces are in `cuts` too, marked `cold_open`: steer them here, a `cut:` decision on one is listed as unmapped |
| `caption:` | hides the cue (`captions` `{t, hide}`) | `text` |
| `graphic:<kind>:` | hides the card (`graphics` `{kind, anchor, hide}`) | `params` (merged into the card's text), `hold` (seconds), `place` (`top-left`, `top-right`, `bottom-left`, `bottom-right`, `top-center`, `bottom-center`, `center`), `time` (output seconds) |
| `overlay:<kind>:` | turns the owner stage off (`profile` `"<owner>.enabled": false`): every overlay of that stage | `params`: keys of the owner's profile section, e.g. `{"style": "circle"}` (again for every overlay of that stage) |
| `move:` | vetoes the camera move: edits.json `moves` `{kind, t, hide}`; the moves stage leaves it out (a vetoed punch-in leaves its jump cut uncovered) | `params`: `{"centre": [x, y], "scale": s}` (either or both; x, y 0-1 of the picture, s 1-3): edits.json `moves` `{kind, t, centre, scale}`. The moves stage keeps the move and its id and frames it there, within the source's headroom and inside the picture; a push-in changes only its end framing. On a screen recording that stays whole, `{"kind": "screen-reframe", "t": ..., "centre": [x, y], "scale": s}` in `edits.json` asks for a close-up at that moment |
| `broll:` | leaves the insert out (`broll` `{insert, t, hide}`) | `hold` (seconds on screen) and `time` (start, output seconds; `edits.json` keeps it in take seconds, so the span stays on its words when a later change recuts the take): `broll` `{insert, t, hold, time}`. The broll stage keeps the span and sets its length and start, stopping at the spans next to it and the end of the video, and never under the span's on-screen floor (`broll.min_on_screen_s`, or the insert's `min_s` when larger); the stage log warns when it had to move or lengthen it, or left the change out for want of room |
| `cover:` (a quiet zoom or dissolve over a cut) | leaves it out (`moves` `{kind, t, hide}`) | not supported |
| `card:` (a source card) | hides it (`cards` `{url, t, hide}`) | not supported |
| `layout:` (the presenter shown large) | stays on the screen there (`layout` `{t, hide}`) | `move`: `{"out0": s, "out1": s}`, output seconds: the veto, plus a pin at the new place |
| `sfx:` | mutes that sound: `profile` `"sound.sfx_mute"` gets the id | not supported |
| `split:` (a join where the sound leads or trails the picture, `cut.split_edits`) | a straight cut there: `profile` `"cut.straight_joins"` gets the id | not supported |
| `music:` | no music: `profile` `"sound.music": "none"` (every section; to swap a track, set `sound.music`) | not supported |
| `ambience:` | no ambience bed: `profile` `"sound.ambience": "none"` | not supported |

The pack also lists `trim:` entries (a filler or a repeat). Feedback takes no `trim:` id: use `words` of the `cut:`, or
`keep_trims` in `edits.json`. `approve` changes nothing; it is recorded. The schema is `src/rushes/data/schema/artifacts/feedback.json`.

A top-level `profile` sets per-take profile values, for example `{"captions.position": 0.82}` (where the captions'
last line sits, as a share of the height). Only the keys the studio may set (`rushes.setkeys.SAFE_SET_KEYS`) are
taken; they go to edits.json `profile`.

`edits.json` belongs to the take, so every taste shares it: `rushes feedback apply` waits for no one. It answers
`locked` while a run of the take (any taste) or another apply is using it; run it again when that is done. The
lock is `<take>/.edits.lock` with a reader file per run in `<take>/.edits.lock.d/` (a file left by a run that died
is removed by the next apply).

`rushes feedback save my-take --file feedback.json` (or `--file -` for stdin, at most 1 MiB) checks a document before writing it:
the schema, each id once, every decision against the current review pack and the profile keys and values. `rushes
feedback show my-take` prints the current one. The studio writes feedback this way.

## 2. Apply it

```sh
rushes feedback apply my-take --taste talking-head --dry-run   # what would change
rushes feedback apply my-take --taste talking-head
rushes run my-take --taste talking-head                         # re-runs only what the edits touch
```

`--json` answers with the v1 envelope. `data` holds:

| Field | What |
|---|---|
| `applied` | one entry per applied decision: `id`, `action`, `rev` (the decision's rev when applied), `changes` |
| `changes` | every change, flat: `source` (the decision id), `path`, `op` (`add`, `remove`, `set`), `value`; taste changes also carry `scope` |
| `approved`, `already` | approvals, and entries the applied-log already holds |
| `conflicts` | decisions whose `rev` is no longer the one you pinned: "changed since you reviewed it", not applied |
| `notes` | one entry per note: `status` (`applied`, `needs_pick` with `options`, `no_target`, `blocked` with the `lock`, `not_understood`, `already`), its `intent`, `scope` and `changes` or `key`/`value` |
| `always` | the keys "always" notes wrote into the profile file: `key`, `value`, `file`, `provenance` |
| `repeats` | `video` (its number for this taste), `rate` (the share of its notes that repeat a note from an earlier video), `repeated`, and `proposals`: a taste note seen in two earlier videos, not yet locked, with the note to write as `always` |
| `for_agent` | the notes not applied (each with `near`: the decisions on screen at that time; a note drawn on the frame also has its `mark` and `still`, a PNG in the run's `work/notes/` of that frame with the shape drawn on it), `text`, and `unmapped` (decisions with nothing in take time to hold an edit, with the reason) |
| `proposals` | only with `--propose` (below) |
| `profile_proposal` | only with `--propose`: per-take profile values proposed from whole-video taste notes (`{}` when none) |
| `profile_changes`, `edits_changed`, `edits`, `log`, `next` | the per-take profile values set, whether `edits.json` changed, the two file paths, the `rushes run` command to run next |
| `history`, `effect`, `dry_run` | the ids of the new rows in `rushes edits list`; with `--dry-run`, what the next run would make again |
| `rerun_from` | the earliest stage the applied changes touch (`null` when nothing changed): the stage that reads the `edits.json` section, or for a profile value the first stage that reads the key. A reject or a restore names one too: `graphics` for a card, `broll` for an insert, `cut` for a piece or a removed sentence. `next` is a plain `rushes run` with no `--from`: the cache re-runs every stage that is out of date, so a stage an earlier Apply left behind (its run failed) is not skipped. The studio runs the take the same way after **Apply**, and only when `edits.json` changed |

## Typed directions

`rushes feedback parse` turns one direction in plain words into proposed feedback entries. It writes no feedback
or edits (it rebuilds the review pack it reads, as `rushes review-pack` does), and refuses a direction over 2000
characters or an `--at` that is not a finite number of seconds; the
studio's Shape panel uses it, and you add the entries you want to `feedback.json`:

```sh
rushes feedback parse my-take --taste talking-head --text "hold the map two seconds longer" --id broll:26fb1483e2
rushes feedback parse my-take --taste talking-head --text "remove this" --at 20.5
```

"This" is the decision named by `--id`, or what is on screen at `--at` (output seconds) when there is none. A
decision picked with `--id` that cannot change that way is refused, not swapped for what is on screen. Rushes reads
these without a language model:

| Direction | Proposes |
|---|---|
| "2 seconds longer", "make the map half a second shorter", "extend this by 2 seconds" | `hold` for a graphic or an insert; `edges` for a piece of the cut (the end moves; the cut still keeps whole sentences) |
| "make this 5 seconds long", "extend this to 10 seconds", "hold this for 5 seconds" | the same, to that length |
| "remove this", "delete it", "cut the lower third", "take this out" | `reject` |
| "remove the last sentence", "cut the second sentence", "drop the next line", "remove sentence 3", "remove the sentence “…”" | `sid`, that sentence of the piece it is in |
| "put this back", "bring it back" | `reject` of the sentence left out there (`removed:`), which keeps it |
| "take out the uh at 1:44", "remove the word uh", "take “uh” out" | `words` of the piece that says it (`out`). A time finds the word within 1.5 seconds of it; without one, the selected piece or the playhead decides, else the word must be said once |
| "put the word uh back", "put back the uh at 1:44" | the same (`back`), for a word that was left out |
| "change the caption “old words” to “new words”", "change this caption to “new words”" | `text` of that caption |
| "add captions", "turn off subtitles" | Show captions for every sentence or turn them off. |
| "add chapters", "turn the chapters off" | Turn chapters on or off without losing saved titles. |
| "turn off the music", "turn sound effects off" | Turn off music or sound effects for this video. |
| "move the camera to the top left" (`top right`, `bottom left`, `bottom right`) | `profile` `camoverlay.corner` |
| "put the captions at the top" (`middle`, `bottom`) | `profile` `captions.position`: the nearest line there that stays clear of faces |
| "put the captions exactly at the top" | the usual height there, whatever it covers (`captions.over_faces`) |

The whole direction must be one of these forms; only "please" or "thanks" and end punctuation may be added. One word
more means it is not understood: "do not remove this", "why did you remove this?", "remove the background noise",
"make this shorter than 3 seconds", "hold this 2 to 3 seconds longer" and "I like the captions at the bottom" propose
nothing. A name ("the map", "the lower third", "piece 2") must be a decision of the review pack; one that is not ("the
intro" when there is none) is not understood, and the selected decision is never changed instead. When several share a
name, the selected one or the one at the playhead is meant; otherwise Rushes asks which. Two directions joined by
"and" or "then" are both proposed, or neither is when Rushes does not understand one of them.

Rushes counts sentences in playback order. “Previous” and “next” start at the playhead.
If a cut is unclear, as in “cut this faster” or “my intro is boring, cut it”, Rushes asks what to cut
and changes nothing. A direction returns `refused` and `ask`. A note returns `needs_pick`.

A place for the captions is checked against the whole video first: Rushes takes the nearest line in that part of the
picture that stays clear of faces and of the camera picture, one line for all captions. When there is none, nothing
changes, `refused` is true and `message` says how long a face would be covered and which place works ("The nearest
place that stays clear is the middle"). With "exactly" you get the place anyway. How a line is chosen:
[Captions](../stages/captions.md#placement).

A length is kept to what is possible: half a second at least, an insert up to the next insert, a graphic up to the end
of the video, a piece up to the end of the take or the next piece. When that is less than you asked for, the proposal
says so ("you asked for 10 s, but the city insert starts at 0:09.0"); a change that cannot happen at all is not
understood.

`data` holds `understood`, `via` (`rules`, `model`, or `null` when it was not understood), `message`, and `changes`: each with the `decision` entry (or a
`profile` value), `say` (what it does, in plain words), `stage` (where the re-run starts) and `t`.

If the direction does not match, Rushes tries it as a [note](#notes-in-plain-words) at the playhead.
The preview includes the resulting change and the same time estimate as a dry run of that note.

With `--propose`, Rushes asks the model in your profile only if neither reader understands the request.
The model can refer only to the decisions Rushes showed it. Rushes checks the answer and gives the model one
short explanation if it needs to try again. If there is still no usable change, `understood` is false and
`message` suggests a request that works without a model. The studio keeps your words as a note.

## Batch notes to a v2 proxy in one pass

```sh
rushes feedback apply my-take --taste talking-head --draft    # apply every note, then render v2 (work/draft/draft.mp4)
```

Write all your notes on one watch of the draft, then apply them in one go. Every note and decision is patched into
`edits.json` first; then a single draft run re-solves the edit once and renders the v2 proxy. Nothing is re-rendered
per note, and nothing goes to `out/`. The goal is 30 notes to v2 in five minutes or less on a desktop-class box; a
slower run says so in `warnings`.

The answer adds:

| Field | What |
|---|---|
| `v2` | the proxy: `file`, `width`, `height`, `frames` |
| `seconds` | `apply`, `draft`, `review` and `total` wall seconds |
| `review` | up to five moments of v2 most likely to be wrong, heaviest first: `t0`, `t1` (output seconds, at most 10 s), `score`, `why`, `signals`, and `clip` (a short proxy of just that moment in `work/draft/risks/`); also written to `work/draft/risks.json` |

The review list never changes the edit. It points at the notes that did not apply (needs a pick, blocked, no target,
not understood), at the new joins your "cut this" and "put it back" notes made, at kept pieces under a second, at
captions faster than 20 characters a second, at words trimmed inside sentences, and at anything stale. Notes are
mapped from the video you watched to v2 through the take, so a note sits where its moment is now. Watch the five
clips, then v2 if you want; the review pack is rebuilt for v2, so your next notes refer to the new ids.

`--draft` cannot be combined with `--dry-run` or `--propose`. If the draft fails, the applied edits stay: fix the
cause and run the same command again (every note is then already applied, and the draft is served from its caches).

## Notes in plain words

A note is `{"t": <output seconds>, "text": "...", "scope": "video" | "always"}` (`video` is the default). A small
phrasebook (`rushes.notes`) reads notes of up to 2,000 characters without a model.

| Note | What it does |
|---|---|
| "cut this", "cut this sentence" | cuts the sentence at `t` or asks which one if several match |
| "remove filler words", "remove the filler words", "remove fillers", "remove the fillers", "remove the ums", "remove the uhs", "cut the ums", "take out the uhs and ums" | sets `cut.fillers` to `"remove"` for this video only |
| "cut the dead air", "remove the dead air", "remove pauses", "remove the pauses", "remove silences" | sets `cut.max_pause` to 80% of the taste limit, with a minimum of 0.1 seconds |
| "put it back", "don't cut this" | keeps the sentence removed at the cut nearest `t` (within 1.5 s) |
| "hide this caption", "no zoom here", "remove the lower third", "no b-roll here" | hides that caption, move, graphic or b-roll |
| "hold this two seconds longer", "show it a little shorter" | the b-roll insert or graphic on screen stays that much longer or shorter (no number: 1 s; never under 0.5 s) |
| "captions too big / too small / higher / lower" | `captions.size` x0.85 / x1.15, `captions.position` -0.03 / +0.03 |
| "music too loud / can't hear the music", "no music" | `sound.music_under_db` +3 / -3 dB, `sound.music = "none"` |
| "shorter pauses" or "pauses too long" / "feels rushed" | `cut.max_pause` x0.8 / x1.25 |
| "too many zooms", "too many sound effects", "no sound effects" | `moves.max_per_min`, `sound.sfx_max_per_min` halved, `sound.sfx = "off"` |

Send each filler or pause request on its own. Extra words after "cut" or "remove" can turn it into a sentence cut.
For filler removal across videos, set `cut.fillers = "remove"` in your taste.

A taste note starts from the video's current setting. Asking again takes another step. Applying the same saved note again leaves the setting alone. With scope
`video` it sets a per-take value in `edits.json`. For settings that support `always`, that scope writes the key into your profile file and
locks it (`locks`, `[provenance]`: which note, which take, when; `rushes taste explain` shows `[locked]` and the
note). A built-in taste is never edited: make your own with `rushes taste new`. A note for this video on a locked
key is `blocked` and names the lock. The file keeps its comments: only the key's line, its provenance and `locks`
change.

Every apply records the take's notes in the taste's notes log (`<user data>/notes/<profile>.json`, user data being
`RUSHES_DATA` or `~/.local/share/rushes`). Two notes are the same when the phrasebook gives them the same meaning
("captions too big" and "the captions are too big here"), or, for notes it does not understand, the same words. The
log keeps each video's repeat-note rate. The second time a taste note that supports `always` repeats, the report proposes
writing it with scope `always`. A dry run reports the same but writes nothing; delete the file to start counting
again.

Notes the phrasebook does not understand are listed (`not_understood`), never guessed; `--propose` asks the LLM port
for them.

### A note drawn on the frame

In Review, **Mark** (next to the note box, or "Mark the frame" in the command palette) pauses the picture: drag to
draw a circle, a box or an arrow, then type the note. With nothing drawn, the note points at the decision picked in the
list (the keyboard and touch way). The note keeps a `mark`: the shape in fractions of the picture as shown (top left
`0, 0`; an arrow from `x0, y0` to its head at `x1, y1`), the take time `src` and the `version` (`master` or `draft`) it
was drawn on, and the `decisions` on screen there, the one it points at first. A local note goes to that decision
without asking ("hold this two seconds longer" on one of two inserts on screen), and a note left for the agent carries
the mark. The marked notes show again on the frame they were drawn on.

## Rules

- **Ids must be current.** An id that is not in the current pack is a usage error (exit 2) and nothing is applied: a
  decision that changed has a new id, so take ids from a fresh `rushes review-pack`. A `key` you copied that no longer
  matches the pack's is a usage error that names the decision. So is a change field the decision does not take, or the
  same id twice.
- **A changed decision is a conflict.** When the pack's `rev` differs from the one you pinned, the decision changed
  since you looked at it (a re-run, another reviewer). It is reported and skipped; `--force` applies it anyway. The
  command still exits 0 when there are conflicts: check `data.conflicts` (each is also in `warnings`).
- **Free text is never applied, and neither is a note the phrasebook does not understand.** They are listed for whoever drives Rushes. With `--propose` and an LLM
  provider configured in the taste (`[llm]`; never from edits.json, which cannot set `llm.*`), the language model reads them and proposes decision entries in the same format; each
  proposal is checked like a feedback entry and returned under `proposals`, never applied (ADR 0002). Copy the ones
  you want into `feedback.json`. A note about the whole video's taste ("fewer zooms", "tighter pauses", "bigger
  captions") becomes `profile_proposal`: values for the keys a take may set (`rushes.setkeys.SAFE_SET_KEYS`), checked
  against the profile schema on top of the take's current values. Put the ones you want into `feedback.json`'s
  `profile` and run `rushes feedback apply` again.
- **Applying twice changes nothing.** Every mapping is a set operation, and `<run>/feedback_log.json`
  (`rushes.feedback_log/1`) records each applied entry (a hash of the entry, its id, action, the rev it was applied
  at, its changes, the time). An entry already in the log is reported under `already` and skipped, even when its
  decision has since left the pack (a rejected piece). `rushes feedback save` (the studio's save) skips those entries
  too, so a file that still holds a change applied before a re-run renamed its piece saves. After **Apply**, the
  studio drops what was applied from its proposed edits and from `feedback.json`. A note about
  one moment that found no single target (`no_target`, `needs_pick`) is logged under `unresolved` and keeps that
  answer: its time belongs to the video it was written on, and the same second of the recut video shows something else.
  Delete the log to apply everything again.
- **It says who decided.** Each entry saved through the studio or `rushes feedback save`, and each applied change,
  has an author: `person`, `agent` or `model` (a language model's suggestion, also when a person pressed Apply). The
  log carries it as `by`; for saved entries it is in `<take>/feedback_by.json`. A `feedback.json` written by hand has
  no author. [`rushes keep`](house-style.md#keep-choices-from-a-finished-video)
  offers only what a `person` decided.
- **Sign-offs follow the normal cascade.** Applying feedback only edits `edits.json`. The next run re-keys the stages
  that read what changed, and the sign-offs over those stages go stale ([sign-off.md](sign-off.md)): a rejected piece
  re-opens `cut` (and every later group whose stages read the EDL), a changed caption re-opens `package`.

## What it writes into edits.json

Besides the fields named in the table above, such as `cut`, `keep`, `chapters`, `moves` and `cards`, feedback uses these
optional `edits.json` fields (schema `rushes.edits/2`). You can write them by hand too:

- `captions: [{"t": 1.53, "text": "New words"}, {"t": 7.2, "hide": true}]`: `t` is the take time of the source word
  the cue starts on (the pack's caption `src`). The cue keeps its source words, so its id stays and its rev changes.
- `graphics: [{"kind": "link-card", "t": 20.6, "hide": true}, {"kind": "lower-third", "sid": 0, "hold": 3.0}, {"kind": "subscribe", "sid": 4, "time": 42.5}]`:
  matched by kind and the graphics stage's anchor (`sid` with `k` for a card from `overlays`, `t` for a spoken link,
  `"end": true` for the end card). `time` moves the graphic in output time without changing that anchor.
- `broll: [{"insert": "map", "t": 35.5, "hide": true}, {"insert": "city", "t": 12.0, "hold": 6.0, "time": 18.0}]`:
  matched by insert name and the take time of the phrase it is anchored on (the pack's `src`). `hide` leaves the span
  out; `hold` and `time` set its length and its start (`time` in take seconds: `rushes feedback apply` converts the
  output time it is given).
- `profile: {"camoverlay.style": "circle"}`: per-take profile values, layered after `--set` for every command on the
  take (overriding a `--set` key logs a warning). edits.json may come from an agent or someone else, so only the
  reviewed creative and quality keys in `rushes.setkeys.SAFE_SET_KEYS` are accepted (the same list agents and serve
  clients use): never `llm.*`, `hardware.*`, `publish.*`, `plugins.*`, the safety gates (`scan.*`, `qa.*`, `lint.*`, `stages.skip`) or a key whose
  value is a path, URL, template name, raw ffmpeg argument or environment variable name. Any other key, or a wrong
  type, is a usage error naming `edits.json`. An overlay `change` is held to the same list.
- The captions stage is keyed on the `captions` overrides alone (copied to `work/edits_captions.json`), so other
  edits reach it only through the EDL.
