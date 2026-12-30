# Two-person interview

In a wide shot of two people, the listener stays in view through each pause.

[Two-person interview](../../examples/styles/two-person-interview.rushes-profile.toml) builds on `podcast-2cam`.
The [starter guide](README.md#use-one) explains how to use `two-person-interview.rushes-profile.toml`.

## What it is for

This taste suits a conversation where the listener's smile or hesitation matters as much as the answer.

## What it is not for

Separate close-ups need a different edit. For a single speaker, [Talk to camera](talk-to-camera.md) adds gentle movement.

## What you need

One wide shot with both voices is enough. With several recordings, the taste looks for `wide` in the video
filename and `recorder` in the name of a separate sound recording. Sound shared by both recordings helps
Rushes line them up. A speech model can supply words for captions and an opening quotation. No graphics plugin is needed.

## When something is missing

- Without a separate recorder, Rushes uses the camera sound.
- A [timed transcript](../stages/transcribe.md) works in place of a speech model. Without either, the edit loses
  captions and the opening quotation. Rushes only trims pauses automatically when it can confirm English.
- Without a strong line that makes sense on its own, the conversation starts in order.
- The wide shot and its upright version keep both people in view without a face model.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.4` | Speakers have time to think before they reply. |
| `cut.key_pause = 1.7` | A key point can hang in the air a little longer. |
| `cut.min_piece = 2.0` | The cut leaves room around brief replies where it can. |
| `cut.cold_open = "auto"` | A strong line from later can open the interview and still play in its original place. |
| `cut.cold_open_max_s = 10.0` | The opening quotation lasts at most ten seconds. |
| `captions.position = 0.84` | The line leaves room below both faces. |
| `captions.size = 0.098` | A single line stays readable even when the wide shot is small. |
| `captions.bold = false` | Light strokes keep the line from dominating a quiet exchange. |
| `captions.max_chars = 11` | Short phrases are easy to follow while watching both speakers. |
| `shorts.fit = "blur"` | An upright clip shows the whole wide shot over a blurred copy. |
| `brand_values.text_color = "#FFF6E8"` | The letters have a warm white tint. |
| `brand_values.accent_color = "#FF9FB8"` | Rose marks the spoken word for either speaker. |
| `picture.eq = "contrast=1.02:saturation=0.89:gamma_r=1.09:gamma_b=0.92"` | The room looks a little warmer and the colours softer. |
| `screen.reframe = "off"` | A screen recording stays at its original framing. |
| `moves.style = "off"` | The camera never pushes in on one person at the other's expense. |
| `sound.ambience = "roomtone"` | Quiet sound from the recording softens the gaps between voices without adding music. |
| `thumbnails.style = "band"` | A band gives the cover title its own space. |
| `thumbnails.band.position = "top"` | The title sits above the speakers when the shot leaves room over their heads. |

## What it cannot do yet

This taste cannot switch angles as speakers take turns or give each person a separate caption colour or name.

## Best clip for a preview

A question followed by a pause, an answer and a laugh in one wide shot makes the timing easy to judge.
