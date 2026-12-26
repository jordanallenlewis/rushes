# Sign off cut, look and package before the final render

With sign-off turned on, Rushes asks you three things in order: the **cut**, the **look** (look and sound) and the
**package**. It asks for the cut as soon as the cut is made, before the cut-out, the blur and the grading, so you never
wait for slow work on a cut you do not want. It holds the final render, the most expensive pass, until all three are
approved. Each approval is recorded with the stage keys it covered, so
a later change re-opens only the approvals it touched.

## Turn it on

Sign-off is off in every built-in profile: `rushes run` goes straight through, as before. Turn it on in your profile:

```toml
[review]
signoff = true
```

or for one run with `--set review.signoff=true`. The cut reads this setting too, because it repairs less by itself when you
look first (a run without sign-off also pads the start of the video by itself), so switching it can make the cut again,
and what follows from it.

What you ask for once, there or by starting a run with **Hands-on** in the studio, also holds for every later run of an
[agent program](mcp.md) on the same recordings and profile, and for everything it makes in the same run folder, whatever it
sends: it waits for you after the cut, and again before the final video. Your own next run does what it says itself. `--no-signoff` (**Hands-off** in the studio) or `--set review.signoff=false` takes the
request back. In a profile that has `signoff = true` these two are about that one run: the next run waits again, and so does every run of an
agent, whatever profile it sends to that folder. Where you asked, a sign-off an agent gave does not count, also an earlier one, unless you
let it sign for you with `rushes mcp --sign-off all`; what it signed before that, it signs again. In a session with `--sign-off none` that leave does not count either. The request is kept in `<take>/_rushes/signoff-modes.json` and in the `project.json` of the run folder.
A run an agent holds for its own sign-offs is no request of yours: your runs go on as before.

Where the sign-offs are yours, an agent also cannot put another finished video in place in other ways. Going back to an earlier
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

You can leave out `--to`: `rushes run` stops by itself after the cut, and once the cut is signed before the render. It
says `WAITING FOR YOU` and what it waits for (exit 1, `gate_failed`); the fix names the next command. Nothing failed, and
the run is not recorded as failed: its events end with `held` and `waits_for: "signoff"`, also in `data` of the JSON, with the
`group` to sign ([events](../reference/events.md#a-run-that-waits-for-a-person)), and the studio shows the run as waiting.
Before you sign the cut, watch it: the studio plays it with its sound from a small copy
of the recording, or make a file with `rushes draft`. When you change the cut, only the cut is made again and you are
asked again. The first steps that wait are `held` in `rushes status`; those after them follow.

A video that is on disk and passed its final check can be published as long as it is the video of your edit. Whether
another step waits, failed or was signed does not matter: with new shorts or covers that wait for your sign-off,
`rushes publish` still takes the finished video. It refuses when a step the video was made from changed or failed since,
or waits to be made for a change, also after you signed, until the new video is made. Take the change back and run again: when every result is there again, the
video on disk is the right one and may be published. A change counts once a run has seen it; after an edit, run first and
then publish. A storyboard you approved and then changed counts as a change as well.

While the run waits for you, a failure of an earlier run is not shown, unless it is in the steps you are asked to sign or
in a step they are made from: those have to work before you can sign.

In the studio you sign in **Run** or in **Review**. When you signed in the menu of Review, press **Continue** there or in
Run (**Build** when everything is signed), and the edit goes on.

`rushes run --no-signoff` (not for an agent program where the sign-offs are yours) renders anyway and writes a note in `state.json` saying whether the gate would have held the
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
`changed`, `missing`, `waiting`, `drafts_changed`, `can_sign`, `at`, `note` and `sample`.

## What each sign-off covers

| Sign-off | Stages | You are approving |
|---|---|---|
| `cut` | ingest, analyze, transcribe, retakes, plan, cut, scan | the kept pieces, their order and the chapters (scan is included because its redactions rewrite the EDL) |
| `look` | picture, audio, matte, skin, bokeh, camoverlay | look and sound: grade, the mix, matte, skin, bokeh and the camera overlay, judged on a sample |
| `package` | graphics, chapterstrip, scenes, spokentype, captions | graphics and captions as they will be burned in |

A stage that is skipped (`stages.skip`) is approved as skipped. A stage that has not finished cannot be signed: the
error tells you how far to run.

Title and description drafts (the `package` stage) and thumbnails are made after the master, because they read the
QA report and each other. They cannot hold the render that makes them, so the package sign-off records their keys
when they exist and `status` lists them under `drafts_changed` when they change, without blocking anything. Render
settings, QA and shorts are not part of any sign-off of yours. An [agent program](mcp.md) is held more strictly: it may only make the
video and the vertical cuts exactly as they were when you signed the package, with the same settings, inserts, moves, sound effects and
blurred areas. A package sign-off from an older Rushes does not say those, so an agent asks you to sign it again.

The audio stage checks the mix against the QA loudness thresholds, so its key holds `qa.loudness_tolerance`,
`qa.max_true_peak`, `qa.min_crest`, `qa.max_limiter_share`, `qa.max_pause_floor` and `qa.warn_only`: changing one of
those re-opens `look`.

Planned: title and description drafts made before the final render (so the package sign-off can hold them) are a
later follow-up, and whether any built-in profile turns sign-off on is decided at the v0.3 release.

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
- **The gate checks a step that would run, and a render that would bring back an earlier video.** A cached master is not re-checked; a render whose inputs changed is.
- **Your changes come first.** When `edits.json` changed since the stages of a sign-off ran, those stages are listed as
  `waiting` and the sign-off (and every later one) is refused: run first, then sign the result. The studio offers the
  build instead of the sign-off. After a new cut the look and the package wait the same way: what is there was made for the
  cut before. A change that changes nothing (a default asked for again, a change taken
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
  "cut": {"at": "2026-12-09T10:02:11Z", "stages": {"ingest": "<key>", "cut": "<key>", "scan": "<key>"},
          "drafts": {}, "note": "pieces and chapters ok", "sample": "", "rushes": "0.1.0"}
 },
 "history": [{"at": "2026-12-09T10:02:11Z", "group": "cut", "action": "sign"}]
}
```

When the run has a review pack (`work/draft/review.json`), the sign-off also records its hash as `review_pack`, so
you can tell which pack was looked at. A sign-off that a later one took the place of moves to `earlier`. Deleting `signoff.json` clears every sign-off.
