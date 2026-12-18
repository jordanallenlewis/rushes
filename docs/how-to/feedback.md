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

`action` is `approve`, `reject` or `change`. What each decision takes:

| Decision | `reject` does | `change` takes |
|---|---|---|
| `cut:` (a kept piece) | cuts its sentences (`edits.json` `cut`, and out of `keep`) | nothing: reject it, or keep a removed sentence |
| `removed:` (a sentence left out) | keeps it (`keep`, and out of `cut`) | nothing |
| `chapter:` | drops it from the chapter list (no chapters left: `plan.chapters = false`) | `title` |
| `intro:` | sets `intro.place = "start"` | — |
| `caption:` | hides the cue (`captions` `{t, hide}`) | `text` |
| `graphic:<kind>:` | hides the card (`graphics` `{kind, anchor, hide}`) | `params` (merged into the card's text), `hold` (seconds), `place` (`top-left`, `top-right`, `bottom-left`, `bottom-right`, `top-center`, `bottom-center`, `center`), `time` (output seconds) |
| `overlay:<kind>:` | turns the owner stage off (`profile` `"<owner>.enabled": false`): every overlay of that stage | `params`: keys of the owner's profile section, e.g. `{"style": "circle"}` (again for every overlay of that stage) |
| `move:` | vetoes the camera move: edits.json `moves` `{kind, t, hide}`; the moves stage leaves it out (a vetoed punch-in leaves its jump cut uncovered) | `params`: `{"centre": [x, y], "scale": s}` (either or both; x, y 0-1 of the picture, s 1-3): edits.json `moves` `{kind, t, centre, scale}`. The moves stage keeps the move and its id and frames it there, within the source's headroom and inside the picture; a push-in or Ken Burns changes only its end framing |
| `sfx:` | mutes that sound: `profile` `"sound.sfx_mute"` gets the id | not supported |
| `music:` | no music: `profile` `"sound.music": "none"` (every section; to swap a track, set `sound.music`) | not supported |
| `ambience:` | no ambience bed: `profile` `"sound.ambience": "none"` | not supported |

`approve` changes nothing; it is recorded. The schema is `src/rushes/data/schema/artifacts/feedback.json`.

A top-level `profile` sets per-take profile values, for example `{"captions.position": 0.82}` (where the captions'
last line sits, as a share of the height). Only the keys the studio may set (`rushes.setkeys.SAFE_SET_KEYS`) are
taken; they go to edits.json `profile`.

`edits.json` belongs to the take, so every profile shares it: `rushes feedback apply` waits for no one. It answers
`locked` while a run of the take (any profile) or another apply is using it; run it again when that is done. The
lock is `<take>/.edits.lock` with a reader file per run in `<take>/.edits.lock.d/` (a file left by a run that died
is removed by the next apply).

`rushes feedback save my-take --file feedback.json` (or `--file -` for stdin, at most 1 MiB) checks a document before writing it:
the schema, each id once, every decision against the current review pack and the profile keys and values. `rushes
feedback show my-take` prints the current one. The studio writes feedback this way.

## 2. Apply it

```sh
rushes feedback apply my-take --profile talking-head --dry-run   # what would change
rushes feedback apply my-take --profile talking-head
rushes run my-take --profile talking-head                         # re-runs only what the edits touch
```

`--json` answers with the v1 envelope. `data` holds:

| Field | What |
|---|---|
| `applied` | one entry per applied decision: `id`, `action`, `rev` (the decision's rev when applied), `changes` |
| `changes` | every change, flat: `source` (the decision id), `path`, `op` (`add`, `remove`, `set`), `value`; profile changes also carry `scope` |
| `approved`, `already` | approvals, and entries the applied-log already holds |
| `conflicts` | decisions whose `rev` is no longer the one you pinned: "changed since you reviewed it", not applied |
| `notes` | one entry per note: `status` (`applied`, `needs_pick` with `options`, `no_target`, `blocked` with the `lock`, `not_understood`, `already`), its `intent`, `scope` and `changes` or `key`/`value` |
| `always` | the keys "always" notes wrote into the profile file: `key`, `value`, `file`, `provenance` |
| `repeats` | `video` (its number for this profile), `rate` (the share of its notes that repeat a note from an earlier video), `repeated`, and `proposals`: a style note seen in two earlier videos, not yet locked, with the note to write as `always` |
| `for_agent` | the notes not applied (each with `near`: the decisions on screen at that time), `text`, and `unmapped` (decisions with nothing in take time to hold an edit, with the reason) |
| `proposals` | only with `--propose` (below) |
| `profile_proposal` | only with `--propose`: per-take profile values proposed from whole-video style notes (`{}` when none) |
| `profile_changes`, `edits_changed`, `edits`, `log`, `next` | the per-take profile values set, whether `edits.json` changed, the two file paths, the `rushes run` command to run next |

## Batch notes to a v2 proxy in one pass

```sh
rushes feedback apply my-take --profile talking-head --draft    # apply every note, then render v2 (work/draft/draft.mp4)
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
phrasebook (`rushes.notes`) applies the common ones without a model:

| Note | What it does |
|---|---|
| "cut this", "don't need that" | cuts the sentence on screen at `t` (several in the piece: `needs_pick`) |
| "put it back", "don't cut this" | keeps the sentence removed at the cut nearest `t` (within 1.5 s) |
| "hide this caption", "no zoom here", "remove the lower third", "no b-roll here" | hides that caption, move, graphic or b-roll |
| "captions too big / too small / higher / lower" | `captions.size` x0.85 / x1.15, `captions.position` -0.03 / +0.03 |
| "music too loud / can't hear the music", "no music" | `sound.music_under_db` +3 / -3 dB, `sound.music = "none"` |
| "pauses too long" / "feels rushed" | `cut.max_pause` x0.8 / x1.25 |
| "too many zooms", "too many sound effects", "no sound effects" | `moves.max_per_min`, `sound.sfx_max_per_min` halved, `sound.sfx = "off"` |

A style note changes the value the profile gives the key, so applying it twice sets the same value. With scope
`video` it sets a per-take value in `edits.json`. With scope `always` it writes the key into your profile file and
locks it (`locks`, `[provenance]`: which note, which take, when; `rushes profile explain` shows `[locked]` and the
note). A built-in profile is never edited: make your own with `rushes profile new`. A note for this video on a locked
key is `blocked` and names the lock. The file keeps its comments: only the key's line, its provenance and `locks`
change.

Every apply records the take's notes in the profile's notes log (`<user data>/notes/<profile>.json`, user data being
`RUSHES_DATA` or `~/.local/share/rushes`). Two notes are the same when the phrasebook gives them the same meaning
("captions too big" and "the captions are too big here"), or, for notes it does not understand, the same words. The
log keeps each video's repeat-note rate. The second time a style note repeats (a third video), the report proposes
writing it with scope `always`. A dry run reports the same but writes nothing; delete the file to start counting
again.

Notes the phrasebook does not understand are listed (`not_understood`), never guessed; `--propose` asks the LLM port
for them.

## Rules

- **Ids must be current.** An id that is not in the current pack is a usage error (exit 2) and nothing is applied: a
  decision that changed has a new id, so take ids from a fresh `rushes review-pack`. A `key` you copied that no longer
  matches the pack's is a usage error that names the decision. So is a change field the decision does not take, or the
  same id twice.
- **A changed decision is a conflict.** When the pack's `rev` differs from the one you pinned, the decision changed
  since you looked at it (a re-run, another reviewer). It is reported and skipped; `--force` applies it anyway. The
  command still exits 0 when there are conflicts: check `data.conflicts` (each is also in `warnings`).
- **Notes and free text are never applied.** They are listed for whoever drives Rushes. With `--propose` and an LLM
  provider configured in the profile (`[llm]`; never from edits.json, which cannot set `llm.*`), the LLM port reads them and proposes decision entries in the same format; each
  proposal is checked like a feedback entry and returned under `proposals`, never applied (ADR 0002). Copy the ones
  you want into `feedback.json`. A note about the whole video's style ("fewer zooms", "tighter pauses", "bigger
  captions") becomes `profile_proposal`: values for the keys a take may set (`rushes.setkeys.SAFE_SET_KEYS`), checked
  against the profile schema on top of the take's current values. Put the ones you want into `feedback.json`'s
  `profile` and run `rushes feedback apply` again.
- **Applying twice changes nothing.** Every mapping is a set operation, and `<run>/feedback_log.json`
  (`rushes.feedback_log/1`) records each applied entry (a hash of the entry, its id, action, the rev it was applied
  at, its changes, the time). An entry already in the log is reported under `already` and skipped, even when its
  decision has since left the pack (a rejected piece). Delete the log to apply everything again.
- **Sign-offs follow the normal cascade.** Applying feedback only edits `edits.json`. The next run re-keys the stages
  that read what changed, and the sign-offs over those stages go stale ([sign-off.md](sign-off.md)): a rejected piece
  re-opens `cut` (and every later group whose stages read the EDL), a changed caption re-opens `package`.

## What it writes into edits.json

Besides `cut`, `keep` and `chapters`, feedback uses three optional `edits.json` fields (schema `rushes.edits/2`).
You can write them by hand too:

- `captions: [{"t": 1.53, "text": "New words"}, {"t": 7.2, "hide": true}]`: `t` is the take time of the source word
  the cue starts on (the pack's caption `src`). The cue keeps its source words, so its id stays and its rev changes.
- `graphics: [{"kind": "link-card", "t": 20.6, "hide": true}, {"kind": "lower-third", "sid": 0, "hold": 3.0}, {"kind": "subscribe", "sid": 4, "time": 42.5}]`:
  matched by kind and the graphics stage's anchor (`sid` with `k` for a card from `overlays`, `t` for a spoken link,
  `"end": true` for the end card). `time` moves the graphic in output time without changing that anchor.
- `profile: {"camoverlay.style": "circle"}`: per-take profile values, layered after `--set` for every command on the
  take (overriding a `--set` key logs a warning). edits.json may come from an agent or someone else, so only the
  reviewed creative and quality keys in `rushes.setkeys.SAFE_SET_KEYS` are accepted (the same list agents and serve
  clients use): never `llm.*`, `hardware.*`, `publish.*`, `plugins.*`, the safety gates (`scan.*`, `qa.*`, `lint.*`, `stages.skip`) or a key whose
  value is a path, URL, template name, raw ffmpeg argument or environment variable name. Any other key, or a wrong
  type, is a usage error naming `edits.json`. An overlay `change` is held to the same list.
- The captions stage is keyed on the `captions` overrides alone (copied to `work/edits_captions.json`), so other
  edits reach it only through the EDL.
