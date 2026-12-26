# Control the zooms

Rushes moves the picture a little, the way an editor does: slow push-ins on the speaker, and closer views of a screen
when its text is too small. You choose how much, and you can take back a single move.

Moves on a speaker need to know where the face is. Install the `face` extra and fetch its model once:

```bash
pipx install --force "rushes[asr,align,face,serve]"
rushes models fetch yunet
```

Name every extra you use: the new list replaces the old one ([extras](install.md#extras)).

Without them the video has no moves on the speaker, and the last check says
`no face track (no face engine): decorative subject moves were skipped`.

## Choose how much moves

```toml
[moves]
style = "subtle"
```

| `style` | What you get |
|---|---|
| `off` | No moves on the speaker. |
| `subtle` | The default in most profiles. Slow push-ins of up to 8 %, 8 moves a minute at most. |
| `energetic` | Stronger and faster: up to 10 %, 10 moves a minute at most, and quick zooms onto something that happens in the picture or a loud reaction. The default in `short-vertical`. |

`gameplay` starts with `off`. An upright video cut out of a wide 1080p recording has no pixels to spare, so it gets no
moves whatever the style. To try one for a single run:

```bash
rushes run my-take --profile talking-head --set moves.style=energetic
```

The log then counts them, for example `moves (energetic): 8 move(s)`.

## Keep the picture still between the points

By default the picture drifts slowly all the time. To move only when you say something that matters:

```bash
rushes run my-take --profile talking-head --set moves.flow=false
```

A video with no strong sentence then has no moves, and the last check tells you why. Two things can still move the picture: a
move in the storyboard you approved, and a cut where your hands moved. There the next piece can be shown 12 % closer to hide
the cut, when the recording has pixels to spare. To get fewer moves, not
none, lower `moves.max_per_min` or raise `moves.min_gap_s`.

## Cut to a close-up on a key point

A punch-in goes closer at a cut and stays there until the next one, as if you had a second camera. On a key
point it is off by default.

```bash
rushes run my-take --profile talking-head --set moves.close_up=1.3 --set moves.max_upscale=1.35
```

- `1.3` is 30 % closer. Use 1.15 to 1.35. Under 1.12 Rushes makes none, because a small step looks like a mistake.
- `moves.max_upscale` says how much softer than your recording the picture may get. With a 4K recording and a 1080p
  video there are pixels to spare, so you can leave it out.
- A close-up needs a sentence that matters, right after a cut. If there is none, the last check says
  `moves.close_up: no close-up was placed`.

## Zoom on a screen recording

A screen stays whole and still. Rushes goes closer only when the text being worked on is too small to read. To follow
the work even when the text is readable, or to never go closer:

```toml
[screen]
reframe = "follow"    # "auto" = only for small text (the default), "off" = never
```

This does not depend on `moves.style`. It needs spare pixels: a 1080p recording can go to 1.25x, a 4K recording to 2.5x
or a little more. A smaller one stays whole. If Rushes takes a screen for a camera picture, set `source = "screen"`
under `[screen]`. The reason for every view is in the run folder, in `work/screen.json` under `framing`.

## Take back one move

In the [studio](gui.md), open **Review**, click the move in the rows under the picture and press **Reject**, then
**Apply**. You can also seek into a move and drag its frame.

Without the studio, list the decisions first:

```bash
rushes review-pack my-take --profile talking-head
```

Open the `review.md` it names, in the run folder under `work/draft/`. Each move has an id such as `move:bc3f70a675`,
a time and a reason. Write the id in `my-take/feedback.json`:

```json
{
 "schema": "rushes.feedback/1",
 "decisions": [
  {"id": "move:bc3f70a675", "action": "reject"}
 ]
}
```

```bash
rushes feedback apply my-take --profile talking-head
rushes run my-take --profile talking-head
```

The move is gone and stays gone in later runs. The slow drift around it is planned again, so its other parts can
change a little. To bring the move back, take the id from the list and undo it:

```bash
rushes edits list my-take
rushes edits undo my-take b5c4dd50
```

## Where next

- [Camera moves](../stages/moves.md): every rule and setting.
- [Give feedback by decision id](feedback.md).
- [Show yourself large or in the corner](presenter.md) of a screen recording.
