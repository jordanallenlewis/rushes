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

**Added by [#1069](https://github.com/jordanallenlewis/rushes/issues/1069)**
- What a change brings back has no time in the plan. It plays at the join it opened, with a count of its own beside the
  plan's time, and that join is its first moment.
- What a person asks of a caption or a camera move is laid on what the step planned before anybody asked, never on where
  a caption or a move ended up. The steps write that down (`lay` in `work/captions.json` and `work/moves.json`) and the
  player gets it as it is. So the tenth change ends where the first would, and the player and the video agree.
- The browser follows the rules of the steps (`ui/src/lib/captionRules.ts`, `cameraRules.ts`). The steps themselves
  write the cases both must pass, several rounds of changes long (`tests/fixtures/player_rules.json`).
- What only the update can work out is said under the player: where a caption breaks anew inside a sentence that was
  cut, the camera on a changed cut, the short dissolve over a cut beside a camera move, a slow camera path without one of
  its parts, a close-up beside a changed move, a move that evens out a cut, how a new text breaks into two rows, the line a video opens on, and where a caption stands with `captions.place = "auto"`.
- A message is read when it is sent, and what it was read as is laid on the picture like a change made by hand. When only
  a language model can read it, that happens while the run works, and the run writes what was read. What the player cannot
  draw is said under the player.
- A change that waits for a run is applied as it was when it was sent, each on its own and in the order it was asked. A
  message takes the place of what a change by hand that is still in the feedback file says about the same field, unless
  that one came later; the other fields of it stay. An Apply sends what is new in the file: what differs from the
  file of the Apply that waits before it, else what the edit does not have. The same choice sent twice
  counts once, also when a message came in between.
- A run that reads the recording or plans the cut makes the light copies meanwhile (`rushes.play_copies`), not only one
  the studio started. A run of later steps alone does not. Until there is a copy, the first picture is a still from the
  recording.
- A browser that does not play VP9 with alpha gets one picture of each see-through clip, and says so.

**Added by [#1104](https://github.com/jordanallenlewis/rushes/issues/1104)**
- A sentence that comes back has its captions at once: the captions step lays them out for every sentence it leaves out.
- The camera holds the view it has at the join. The colours are those of the scene the sentence lies in. The next run plans the camera anew,
  so the finished video can move there.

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
