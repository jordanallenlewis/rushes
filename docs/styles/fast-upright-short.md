# Fast upright short

A speaker fills the phone screen as yellow capitals pop into view.

[Fast upright short](../../examples/styles/fast-upright-short.rushes-profile.toml) builds on `short-vertical`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

One quick answer, tip or joke from a single speaker works well on a phone, even with the sound off.

## What it is not for

An upright frame can lose people at the edges of a group shot. [Two-person interview](two-person-interview.md)
keeps the wide view. A joke that depends on a long silence may lose its timing here.

## What you need

A clear voice and a chest-up shot give the captions room. A face detector can follow one speaker in a wide
recording. Optional speech models can transcribe the speech and time individual words.

## When something is missing

A [timed transcript](../stages/transcribe.md) saved as transcript.json beside the recording can supply the words
without a model. An English language label and accurate times for each word let Rushes shorten pauses
and trim hesitations. Without confirmed English the automatic cuts stay off. Without words there are no captions.

Without face detection, Rushes crops the middle of a wide shot. A centred speaker or a recording
that is already upright works well. A small recording may leave too little detail for extra zooms.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.key_pause = 0.6` | An important line can keep a slightly longer pause than the usual 0.45 seconds. |
| `cut.pre_roll = 0.15` | A short breath leads into the next phrase. |
| `cut.post_roll = 0.3` | The last sound of a phrase has room to finish. |
| `cut.min_piece = 1.0` | Rushes gives a short answer a second where there is room. |
| `captions.size = 0.075` | The letters stay large on an upright phone. |
| `captions.max_chars = 10` | The narrow frame has room for a few words at a time. |
| `captions.case = "upper"` | Capitals make a short phrase stand out. |
| `captions.animate = "pop"` | Each line pops into view as the speaker reaches it. |
| `captions.outline = 0.068` | A thick edge keeps the letters clear against a bright background. |
| `captions.position = 0.705` | The words sit across the chest, clear of the chin and the playback controls. |
| `brand_values.accent_color = "#FFE500"` | Bright yellow draws the eye to the spoken word. |
| `brand_values.font = "Anton"` | Tall, narrow letters leave room for longer words on a phone. |
| `picture.eq = "contrast=1.1:saturation=1.16"` | Stronger colours and contrast help the picture read on a small screen. |
| `screen.reframe = "off"` | Rushes skips extra zooms on a screen recording. |
| `sound.music_mood = "upbeat"` | The built-in track `upbeat-pulse` adds a quick, steady beat. |
| `sound.music_under_db = 20.0` | The music sits well below the voice. |
| `sound.ambience = "none"` | Rushes adds no background room sound. |
| `sound.sfx = "energetic"` | Both quick and gradual zooms can carry a sound. |
| `sound.sfx_on = ["moves"]` | Only camera moves can trigger effects. |
| `sound.sfx_density = "lively"` | Effects stay at least a second apart, with at most six a minute. |
| `sound.sfx_family = "clean"` | A click marks a quick change and a sweep follows a longer move. |
| `thumbnails.width = 1080` | The cover matches the width of the upright video. |
| `thumbnails.height = 1920` | The full height leaves room for the speaker. |
| `thumbnails.style = "band"` | A single strip holds the cover title. |
| `thumbnails.band.position = "top"` | A high title leaves the bottom of the cover clear. |

## What it cannot do yet

The cuts follow the words. [Action and sport](action-and-sport.md) can follow the beat of the music instead.
A single word between two cuts can still run shorter than a second when the surrounding speech has to go.

## Best clip for a preview

A 30-second answer filmed upright with a false start, a pause and a clear final line shows how the timing changes.
