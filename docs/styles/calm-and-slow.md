# Calm and slow

Lowercase words fade in over soft colours, with room for a breath between lines.

[`calm-and-slow.rushes-profile.toml`](../../examples/styles/calm-and-slow.rushes-profile.toml) builds on `talking-head`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

This taste suits one person reading a letter aloud or telling a quiet story to the camera.

## What it is not for

A timed breathing exercise needs exact silences. This taste shortens long waits between spoken lines.

## What you need

A steady camera, soft light and a close microphone suit a low voice. A face model lets the frame move
gently towards the reader when the picture has room.

## When something is missing

Without a face model the 4:3 frame stays centred. A speech model can time the captions, or you can
supply a [timed transcript](../stages/transcribe.md#inputs-and-outputs). Without either, the video keeps
its soft colours and quiet music but loses the captions. No graphics plugin is needed.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.9` | Ordinary pauses of up to 1.9 seconds can stay. |
| `cut.key_pause = 1.9` | The reader gets the same time after an important line. |
| `cut.key_post = 1.2` | A longer wait after a key point keeps more than a second of quiet after the voice. |
| `cut.post_roll = 0.9` | A soft ending has time to trail off. |
| `cut.min_piece = 3.0` | The cut favours longer stretches of uninterrupted speech. |
| `cut.lead_in = 0.6` | The picture settles briefly before the first word. |
| `cut.tail = 2.5` | The last line gets a longer rest. |
| `cut.edge_fade = 1.5` | A slow fade can soften a short opening or ending when the picture is not held. |
| `cut.fillers = "keep"` | An occasional “um” stays in the sentence. |
| `captions.max_chars = 14` | Short phrases leave room for larger letters. |
| `captions.size = 0.108` | Larger letters make the lowercase text easier to read. |
| `captions.animate = "fade"` | Each line appears gradually. |
| `captions.case = "lower"` | Lowercase letters keep the line even. |
| `captions.position = 0.82` | The line leaves room for a book or notes below. |
| `brand_values.text_color = "#F4F1EA"` | The text is a soft white. |
| `brand_values.accent_color = "#9FC8FF"` | Pale blue marks the word you hear. |
| `render.width = 1440` | The 4:3 frame draws attention to the reader and trims the sides of a wide shot. |
| `picture.eq = "contrast=0.94:saturation=0.74:gamma=1.08:gamma_b=1.04"` | Softer contrast and muted colours take the edge off bright rooms. |
| `screen.reframe = "off"` | A screen recording gets no automatic zoom. |
| `moves.max_per_min = 3.0` | The camera plans at most three moves a minute. |
| `moves.idle_s = 20.0` | A slow drift can take about twenty seconds. |
| `audio.target_lufs = -18.0` | The finished video plays a little more quietly than a typical talk. |
| `audio.duck_attack = 0.4` | The music eases down before the voice comes in. |
| `audio.duck_release = 2.0` | The music comes back gradually. |
| `audio.duck_hold = 3.0` | The music stays low through ordinary pauses. |
| `sound.music_mood = "calm"` | The included `calm-pad` track has no drums to hurry the reader. |
| `sound.music_under_db = 26.0` | The voice stands well above the music. |
| `sound.music_gap_db = 16.0` | Even in longer gaps the music stays quiet. |
| `sound.sfx = "off"` | No added sound effects interrupt the reading. |
| `shorts.enabled = false` | The reading stays in one piece without extra short versions. |
| `thumbnails.style = "poster"` | The cover uses a frame from the reading. |
| `thumbnails.poster.look = "thin"` | Fine letters sit over a darkened picture. |
| `thumbnails.poster.position = "top"` | The title uses the space above the reader. |

## What it cannot do yet

The taste cannot tell a dramatic pause from a forgotten line. For readings where every silence matters,
your own copy can use `cut.engine` set to `none`.

## Best clip for a preview

A reader by a window pauses for a second between lines and takes four seconds to turn a page.
