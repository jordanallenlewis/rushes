# 0028: The planned edit plays from the plan, and a run picks changes up

## Status
Proposed.

## Date
2026-12-24

## Context
After the storyboard is approved a person waited for the whole run before they saw their edit, and a change made during
a run waited for its end. The cut, the camera, the captions, the cards and the sound are all decided long before the
film is made ([#1050](https://github.com/jordanallenlewis/rushes/issues/1050)).

## Decision
- **The plan is read, not planned again.** `GET /api/takes/{take}/live` turns the files the render itself reads
  (`work/edl.json`, `moves.json`, `picture.json`, `captions.ass`, `overlays/*.json`, the mix) into output frames. A step
  whose result belongs to an older cut is left out.
- **The browser plays it.** The storyboard's player lays the light copies of the recording on exact frames, with the
  camera, the colours, the captions, the cards and the sound on top.
- **What cannot play is named.** Until the finished picture is there, the line under the player says so: the cut-out of
  the person, the skin retouch, the background blur, the soft sides, the camera picture that is not cut out yet. As soon
  as a piece of the finished picture exists, it takes the place of the recording.
- **A change is laid on the plan in the browser,** so it shows at once. It stays there until the step that makes it has run.
- **A run picks changes up.** `during: true` on feedback and messages keeps the change and answers `202`. The run stops
  as soon as everything it is doing would be made again because of the change; then the change is written and the same
  command goes on. Finished steps are found in the cache, so the film is not made twice. A change that cannot be
  applied is answered with the reason and stays in the list.

| Plays from the plan | Comes with the finished picture |
|---|---|
| Cuts, held frames, dissolves, camera, colours, captions, cards, extra footage, music and effects | Cut-out, skin, background blur, soft sides |

## Alternatives
- A quick low-resolution render after each change: seconds instead of milliseconds, and a second path to keep equal.
- Writing changes into `edits.json` while the run reads it: two steps of one run could follow different edits.
- A queue until the run ends, as before: a second full run for each round of changes.

## Consequences
- Two pieces of code compute the camera, one in Python and one in the browser. Both run the cases in
  `tests/fixtures/live_moves.json`.
- After a change of the cut, the planned mix is cut along until the update has laid the music again. The player says so.
- A run that is stopped for a change loses the step it was in, never a finished one. A long step the change does not
  touch is finished first.
- The held first frames, clips before and after the film and a watermark are only in the finished film.
