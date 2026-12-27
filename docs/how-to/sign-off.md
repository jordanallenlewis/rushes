# Sign off cut, look and package before the final render

With sign-off turned on, Rushes asks you three things in order: the **cut**, the **look** (look and sound) and the
**package**. It asks for the cut as soon as the cut is made, before the cut-out, the blur and the grading, so you never wait
for slow work on a cut you do not want. It holds the final render, the most expensive pass, until all three are approved. Each approval is recorded with the stage keys it covered, so
a later change re-opens only the approvals it touched.

## Turn it on

Sign-off is off in every built-in profile: `rushes run` goes straight through, as before. Turn it on in your profile:

```toml
[review]
signoff = true
```

or for one run with `--set review.signoff=true`. The cut reads this setting too, because it repairs less by itself when you
look first, so switching it can make the cut again.

What you ask for once, there or by starting a run with **Hands-on** in the studio, also holds for every later run of an
[agent program](mcp.md) on the same recordings and profile, and for everything it makes in the same run folder, whatever it
sends: it waits for you after the cut, and again before the final video. Your own next run does what it says itself. `--no-signoff` (**Hands-off** in the studio) or `--set review.signoff=false` takes the
request back. In a profile that has `signoff = true` these two are about that one run: the next run waits again, and so does every run of an
agent, whatever profile it sends to that folder. Where you asked, a sign-off an agent gave does not count, also an earlier one, unless you
let it sign for you with `rushes mcp --sign-off all`; what it signed before that, it signs again. In a session with `--sign-off none` that leave does not count either. The request is kept in `<take>/_rushes/signoff-modes.json` and in the `project.json` of the run folder.
A run an agent holds for its own sign-offs is no request of yours: your runs go on as before.

Where you asked for the sign-offs, an agent also cannot put another finished video in place in other ways. Going back to an earlier
version, taking a project out of the trash or undoing a change brings back only a video you signed, and new vertical cuts wait
like the final video.

## The loop

```sh
rushes run my-take --profile talking-head --to scan        # pieces and chapters exist
rushes signoff cut my-take --profile talking-head --note "pieces and chapters ok"
rushes run my-take --profile talking-head --to camoverlay  # the picture layer
rushes signoff look my-take --profile talking-head --sample "pieces 2, 7 and 11 at full quality"
rushes run my-take --profile talking-head --to captions    # graphics and captions
rushes signoff package my-take --profile talking-head
rushes run my-take --profile talking-head                  # the render starts
```

You can leave out `--to`: `rushes run` stops by itself after the cut, and once the cut is signed before the render, with
`gate_failed` (exit 1). That is no failure: its
events end with `held` and `waits_for: "signoff"` ([events](../reference/events.md#a-run-that-waits-for-a-person)), and the
studio says what it waits for. The message names each sign-off that is missing or stale and the fix names the next command. Before you sign the cut, watch
it: **Review** in the studio plays it with its sound from a small copy of the recording, or make a file with `rushes draft`.
When you change the cut, only the cut is made again and you are asked again. The time the studio shows before a change
counts only the pieces it touches, up to the next question.

The steps that wait are then `held` in `rushes status`. What they made before stays and is used again when nothing about it
changed; it cannot be signed or published meanwhile, because it was made for the cut before. The render keeps the stage key of the master already on disk (if any), so nothing about that master is
forgotten, but `rushes publish` refuses while the render is held, because the current inputs no longer match it.
`rushes run --no-signoff` renders anyway and writes a note in `state.json` saying whether the gate would have held the
render, and why.

`rushes signoff status my-take --profile talking-head` shows where you are:

```text
sign-offs in my-take/_rushes/talking-head/signoff.json
  cut      signed    2026-12-09T10:02:11Z
  look     stale     2026-12-09T10:20:40Z  changed: matte
  package  signed    2026-12-09T10:31:05Z
render gate: on (review.signoff)
```

Every command takes `--json` and answers with the v1 envelope; `data` holds `path`, `enforced`, `signed` (the
group just signed, or null) and `groups`, one entry per sign-off with `state` (`unsigned`, `signed`, `stale`),
`changed`, `missing`, `waiting`, `drafts_changed`, `can_sign`, `at`, `by` (`person` or `agent`), `note` and `sample`.

## What each sign-off covers

| Sign-off | Stages | You are approving |
|---|---|---|
| `cut` | ingest, analyze, transcribe, retakes, plan, cut, scan | the kept pieces, their order and the chapters (scan is included because its redactions rewrite the EDL) |
| `look` | picture, audio, matte, skin, bokeh, camoverlay | look and sound: grade, the mix, matte, skin, bokeh and the camera overlay, judged on a sample |
| `package` | graphics, chapterstrip, scenes, spokentype, captions | graphics, chapter labels, drawn scenes, large spoken words and captions as they will be burned in |

A stage that is skipped (`stages.skip`) is approved as skipped. A stage that has not finished cannot be signed: the
error tells you how far to run.

Titles, descriptions, thumbnails and Shorts are made beside the finished video, and no sign-off covers them. The package
sign-off notes the state of the text and the thumbnails, and `status` lists them under `drafts_changed` when they change; that blocks nothing. The
render settings and the last check are not part of any sign-off of yours either.

An [agent program](mcp.md) is held more strictly: it may only make the
video and the vertical cuts exactly as they were when you signed the package, with the same settings, inserts, moves, sound effects and
blurred areas. A package sign-off from an older Rushes does not say those, so an agent asks you to sign it again.

The audio stage checks the mix against the QA loudness thresholds, so its key holds `qa.loudness_tolerance`,
`qa.max_true_peak`, `qa.min_crest`, `qa.max_limiter_share`, `qa.max_pause_floor`, `qa.max_boom` and `qa.warn_only`: changing one of
those re-opens `look`. The captions stage reads `qa.caption_legible_contrast`: changing it re-opens `package`.

## Rules

- **In order.** `look` needs `cut` signed for the current keys, and `package` needs both. Signing out of order is a
  usage error (exit 2). Re-signing a stale group is always allowed once the groups before it are signed.
- **Only what changed re-opens.** A sign-off is valid while every stage key it recorded equals that stage's current
  key in `state.json`. Changing a caption style re-keys captions, so only `package` goes stale. Stage keys cascade
  through the files stages read, so a changed cut also re-keys the picture and caption stages that read the EDL, and
  all three re-open: the pieces themselves changed.
- **A sign-off stays good for what it was given for.** When you undo a change, or go back to a version you signed, that
  sign-off counts again. After you go back to an earlier version, `status` and the studio show what was signed for that
  version, not for the newer one, and a new sign-off is for the version that is there. `rushes version list` says which versions have every sign-off.
- **The gate checks a render that would run or bring back an earlier video.** A cached master is not re-checked; a render whose inputs changed is.
- **Your changes come first.** When `edits.json` changed since the stages of a sign-off ran, those stages are listed as
  `waiting` and the sign-off (and every later one) is refused: run first, then sign the result. The studio offers the
  build instead of the sign-off. A change that changes nothing (a default asked for again, a change taken
  back before a build made it) holds up nothing; at most one build, which makes nothing again, ends the waiting. Stages finished by an older
  Rushes do not say which edits they were made with, so nothing waits for them until the next build.
- **Style changes are not looked for.** Signing records the keys in `state.json`: the stages as they last ran. A profile
  change (`--set`, an edited profile file) that has not been run yet is not part of what you sign; the next run re-keys
  the stages it touches and those sign-offs go stale then.

## After the last sign-off

When the video is finished and all three are signed, Rushes asks once which of your choices you want to
[keep for your next video](house-style.md#keep-choices-from-a-finished-video).

## The record

`<run>/signoff.json`, schema `rushes.signoff/1` (`src/rushes/data/schema/artifacts/signoff.json`):

```json
{
 "schema": "rushes.signoff/1",
 "signoffs": {
  "cut": {"at": "2026-12-09T10:02:11Z", "by": "person", "stages": {"ingest": "<key>", "cut": "<key>", "scan": "<key>"},
          "drafts": {}, "note": "pieces and chapters ok", "sample": "", "rushes": "0.1.0"}
 },
 "history": [{"at": "2026-12-09T10:02:11Z", "group": "cut", "action": "sign", "by": "person"}]
}
```

When the run has a review pack (`work/draft/review.json`), the sign-off also records its hash as `review_pack`, so
you can tell which pack was looked at. A sign-off that a later one took the place of moves to `earlier`. A package sign-off also has
`beside`: the settings (also those of the vertical cuts), inserts, cards, the places where you are shown large, moves, sound
effects and blurred areas an agent has to keep. `leave: true` marks one an agent
gave with your leave (`--sign-off all`). Deleting `signoff.json` clears every sign-off.
