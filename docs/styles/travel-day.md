# Travel day

Warm light and flowing lowercase letters give a narrated walk the look of a postcard.

[`travel-day.rushes-profile.toml`](../../examples/styles/travel-day.rushes-profile.toml) builds on `vlog`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

This taste suits a walk, a ferry ride or a day out that you describe as you go.
The recording can carry little details like footsteps or rain on the roof.

## What it is not for

A list of tips suits [Talk to camera](talk-to-camera.md). For a long ride with only the occasional
spoken line, [Action and sport](action-and-sport.md) can pick moments from movement and sound.

## What you need

A wide camera shot and a microphone sheltered from the wind give the view and the voice equal space.
[Your own pictures](README.md#your-own-pictures) explains how to add a view of each stop.
A face model helps the camera follow you during stretches when you turn to speak.

## When something is missing

Without extra clips the walk stays in view. Without a face model there are no automatic moves towards you.
A speech model or a [timed transcript](../stages/transcribe.md#inputs-and-outputs) supplies the words for
captions and changes of view. Without either, the warm picture, recorded sound and music still work.
No graphics plugin is needed.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.4` | A brief pause leaves time to look around. |
| `cut.key_pause = 1.9` | The view can linger a little longer after an important line. |
| `cut.post_roll = 0.8` | Some of the street sound stays after you stop speaking. |
| `cut.min_piece = 1.5` | The cut avoids flashes of passing scenery. |
| `captions.case = "lower"` | Lowercase words give the captions the feel of a diary. |
| `captions.max_chars = 17` | A short line leaves the edges of the view open. |
| `captions.size = 0.136` | The tall letters make the fine strokes easier to see. |
| `captions.position = 0.785` | The words sit a little above the bottom edge. |
| `brand_values.font = "Instrument Serif"` | The narrow letters recall the print on an old postcard. |
| `brand_values.accent_color = "#FF8F70"` | The word you hear turns coral. |
| `picture.eq = "contrast=1.08:saturation=1.28:gamma_r=1.16:gamma_b=0.86"` | The main shot takes on richer colours and the warmth of late sun. |
| `screen.reframe = "off"` | Rushes skips automatic zooms on a recorded map. |
| `transitions.broll_in = {"style": "slide", "duration_s": 0.4}` | An extra view you supply slides into the frame. |
| `transitions.broll_out = {"style": "dissolve", "duration_s": 0.5}` | The walk fades back into view over half a second. |
| `sound.music_mood = "warm"` | The included track `warm-keys` keeps a walking pace. |
| `sound.music_under_db = 20.0` | The music sits well below the voice. |
| `sound.music_gap_db = 10.0` | The music can rise during a long look around. |
| `sound.ambience = "roomtone"` | Quiet sound from the recording helps bridge the cuts. |
| `sound.sfx = "off"` | No added effects compete with the sounds of the trip. |
| `shorts.enabled = false` | Rushes leaves out extra upright versions that could crop the view. |
| `thumbnails.style = "poster"` | The cover puts a title over a frame from the trip. |
| `thumbnails.poster.look = "outline"` | The view shows through the outlined letters. |
| `thumbnails.poster.position = "top"` | A shot with open sky leaves room for the title. |

## What it cannot do yet

The taste cannot tell which stretch of scenery you want to linger on. You can mark that part to keep in the studio.

## Best clip for a preview

A walk along a harbour includes a pause to hear the boats and a separate shot of the water as the narrator
mentions the tide.
