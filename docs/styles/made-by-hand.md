# Made by hand

The words sit at the top of the picture, leaving the workbench clear below.

[Made by hand](../../examples/styles/made-by-hand.rushes-profile.toml) builds on `vlog`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

It suits a fixed view of someone carving wood, cutting dough or stitching cloth. The sound of the work sets the pace.

## What it is not for

A long, quiet brushstroke can look like a pause to Rushes. For a quick recipe with music,
[Fast upright short](fast-upright-short.md) suits a spoken tip.

## What you need

A microphone near the work picks up small sounds. An overhead shot with the hands near the middle leaves room for captions above them.
An optional speech model with `rushes[asr]` can pick up spoken instructions.

## When something is missing

A [timed transcript](../stages/transcribe.md) saved as transcript.json beside the recording can supply the captions without a model.
Automatic cuts need confirmed English, which the transcript can specify. Otherwise Rushes keeps the pauses.
If the entire recording falls below the sound threshold, it stays whole.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "silence"` | Rushes listens for gaps between sounds, so the tool can carry a stretch without words. |
| `cut.silence_db = -50.0` | A low threshold helps a soft scrape count as sound. |
| `cut.max_pause = 1.9` | A shorter pause between strokes stays in. |
| `cut.min_piece = 2.0` | Rushes extends short shots to two seconds where there is room. |
| `captions.size = 0.084` | Short instructions fit between the top edge and the work below. |
| `captions.max_chars = 12` | Short phrases leave room for larger letters. |
| `captions.position = 0.107` | The line sits near the top, clear of the work surface below. |
| `brand_values.text_color = "#FFF9EC"` | Warm white matches the light over the bench. |
| `brand_values.accent_color = "#8FE0A0"` | The spoken word turns pale green against the warm picture. |
| `render.width = 1440` | A 4:3 frame concentrates on the bench between the tools. |
| `picture.eq = "contrast=1.03:saturation=1.08:gamma=1.06:gamma_r=1.03:gamma_b=0.96"` | The shadows between the hands lighten and the wood takes on a warmer tone. |
| `picture.denoise = "off"` | Skipping smoothing preserves the texture of grain and thread. |
| `skin.enabled = false` | Rushes leaves skin texture alone. |
| `screen.reframe = "off"` | The camera does not zoom in on a plan shown on screen. |
| `moves.style = "off"` | The framing stays still as the hands move. |
| `audio.chain = "simple"` | The shorter sound treatment skips the extra processing for speech. |
| `audio.compress = false` | The difference between a tap and a scrape stays unless a loud peak needs taming. |
| `audio.target_lufs = -16.0` | A quieter mix leaves room for a hard knock. |
| `audio.denoise = "off"` | A steady rasp can sound like background noise, so the noise filter stays off. |
| `sound.music = "none"` | The strokes supply the rhythm. |
| `sound.ambience = "none"` | The recording supplies the room sound. |
| `sound.sfx = "off"` | No added effects compete with the tools. |
| `thumbnails.style = "poster"` | The cover puts the title over a frame of the work. |
| `thumbnails.poster.position = "top"` | The title leaves the bench visible below. |
| `thumbnails.poster.max_words = 2` | Two words leave space for detail in the picture. |

## What it cannot do yet

Rushes cannot tell from a quiet stretch whether the work has stopped. It also cannot speed up a repetitive task on its own.

## Best clip for a preview

A close view of a plane shaving wood works well when you can hear the blade, a pause to check the edge and a short explanation.
