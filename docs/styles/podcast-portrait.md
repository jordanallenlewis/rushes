# Podcast portrait

One guest fills the upright frame as a line of mint and white words rises below the chin.

[Podcast portrait](../../examples/styles/podcast-portrait.rushes-profile.toml) builds on `short-vertical`.
The [starter guide](README.md#use-one) explains how to try it.

## What it is for

This taste suits a single guest telling a story or answering a question in a passage you have already chosen.
Breaths, hesitations and repeated words stay in.

## What it is not for

The crop can leave a second guest out of view. [Two-person interview](two-person-interview.md)
keeps both people in a wide shot.

## What you need

A chest-up view with space below the chin leaves room for captions. A face detector can follow the guest
in a wide recording. A speech model can time the words. No graphics plugin is needed.

## When something is missing

A [timed transcript](../stages/transcribe.md) works without speech recognition. Without either, there are
no captions. Without face detection the crop stays in the middle, so a centred guest works best.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `picture.eq = "contrast=1.02:saturation=0.68:gamma=1.12:gamma_b=1.09"` | Muted colours and lighter middle tones help separate faces from a busy room. |
| `moves.style = "off"` | The view stays at one distance as the guest speaks. |
| `screen.reframe = "off"` | A shared screen keeps its scale. |
| `skin.enabled = false` | The close view keeps the texture of the guest's skin. |
| `retakes.enabled = false` | A second attempt at a question can be part of the exchange. |
| `cut.fillers = "keep"` | A hesitation can show doubt. |
| `cut.false_starts = "keep"` | The listener can hear where one person interrupted the other. |
| `cut.repeats = "keep"` | An emphatic repetition stays in the conversation. |
| `cut.max_pause = 0.85` | Short silences between turns stay intact. |
| `cut.key_pause = 1.2` | An important line gets more time to land. |
| `cut.pre_roll = 0.25` | A breath before the reply can stay. |
| `cut.post_roll = 0.4` | A laugh has room to start after the words. |
| `cut.min_piece = 1.35` | A short reply gets some space on either side when possible. |
| `captions.max_chars = 14` | Short phrases fit the narrow screen. |
| `captions.position = 0.758` | The words rest below the chin and above the bottom controls. |
| `captions.animate = "rise"` | Each phrase rises into place. |
| `captions.outline = 0.075` | A firm edge helps the words stand out on a light background. |
| `brand_values.accent_color = "#54F4D1"` | Mint marks the word being spoken. |
| `brand_values.outline_color = "#082024"` | A dark green edge separates the letters from the soft picture. |
| `sound.ambience = "pack"` | A little room sound from the included pack softens the gaps. |
| `sound.music = "none"` | The voices set the pace. |
| `sound.sfx = "off"` | An interruption needs no extra sound. |
| `thumbnails.width = 1080` | The cover matches the width of the upright edit. |
| `thumbnails.height = 1920` | The cover also matches its height. |
| `thumbnails.style = "poster"` | A moment from the exchange carries the cover. |
| `thumbnails.poster.look = "outline"` | The picture shows through the letters. |
| `thumbnails.poster.position = "bottom"` | A low title leaves the guest's face in view. |

## What it cannot do yet

This taste cannot pick an excerpt from a full episode, switch to whoever is speaking or label each voice.

## Best clip for a preview

A guest pauses, laughs and starts a sentence again while leaning to one side.
