# Talk to camera

A closer view frames one speaker as an amber highlight follows the voice.

[`talk-to-camera.rushes-profile.toml`](../../examples/styles/talk-to-camera.rushes-profile.toml) builds on `talking-head`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

This taste suits a personal update, a short lesson or a few minutes of commentary from one speaker.
The middle of the talk is free of music.

## What it is not for

The camera may crop out a second speaker. [Two-person interview](two-person-interview.md) keeps the wide shot.
The large captions can hide small controls in a demonstration. [Screen lesson](screen-lesson.md) leaves more room.
For a reading with deliberate pauses, [Calm and slow](calm-and-slow.md) leaves longer gaps.

## What you need

One steady camera and a close microphone are enough. A face model can guide a slow move towards the speaker.
A speech model supplies captions, and a word alignment model can help trim false starts in English.

## When something is missing

A [transcript with word times](../stages/transcribe.md#inputs-and-outputs) can replace the speech models.
Without words, there are no captions. Without face detection, the 3:2 frame stays centred.
No graphics plugin is needed. Edits shorter than a minute have no music.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 0.8` | Brief pauses stay while longer waits between ordinary sentences get shorter. |
| `cut.pre_roll = 0.25` | A little room before the first syllable keeps the cut from sounding abrupt. |
| `cut.post_roll = 0.35` | A final consonant has time to sound before the cut. |
| `cut.min_piece = 1.0` | The cut tries to leave at least a second of picture around a short line. |
| `captions.size = 0.104` | Large letters keep even short phrases easy to read on a phone. |
| `captions.max_chars = 10` | A few words fit in a glance. |
| `captions.position = 0.87` | The line sits below the chin in a chest-up shot. |
| `captions.outline = 0.06` | A dark edge helps the letters stand out on a light shirt. |
| `brand_values.accent_color = "#FFC83D"` | Amber picks out the spoken word. |
| `render.width = 1620` | A 3:2 frame brings a lone speaker closer and trims the edges of a wide recording. |
| `picture.eq = "contrast=1.06:saturation=1.1:gamma=1.12"` | The room gains a little contrast and colour. |
| `screen.reframe = "off"` | A screen recording gets no automatic zoom. |
| `sound.music_mood = "warm"` | The included track `warm-keys` gives the talk a gentle opening. |
| `sound.music_where = "bookends"` | Only the opening and closing sections can have music. |
| `sound.bookend_max_s = 12.0` | Each musical section lasts at most twelve seconds. |
| `thumbnails.style = "poster"` | The cover puts large words on a frame of the speaker. |

## What it cannot do yet

Camera moves need room around the face. A tight close-up leaves little space to move without losing detail.

## Best clip for a preview

A speaker pauses, starts a sentence again and makes a point with a hand gesture. A finished talk over a
minute long also lets you hear the music drop away and return.
