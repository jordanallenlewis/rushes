# Quick tips

A few tall words pop up at a time as the speaker races through a tip.

[Quick tips](../../examples/styles/quick-tips.rushes-profile.toml) builds on `talking-head`.
The [starter guide](README.md#use-one) explains how to try it.

## What it is for

This taste suits a fast answer to camera, a short argument or a list of tips in a 3:2 frame.

## What it is not for

A reflective reading loses the space between thoughts. [Calm and slow](calm-and-slow.md) leaves the reader
more time. A close shot of a group can lose people at the edges.

## What you need

One person with room around their head gives a face model space to guide a closer shot.
An English word alignment model helps trim hesitations. For a phrase you want to single out,
[HyperFrames](../how-to/plugins.md#choose-what-helps-on-one-part) can reveal up to five spoken words
in a scene you choose on the storyboard.

## When something is missing

A [timed transcript](../stages/transcribe.md) works without a speech model. Without words, captions disappear.
Without face detection or enough detail, the view may stay at one distance. The quick cuts, bright captions
and low music work without a graphics plugin.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.lead_in = 0.15` | The speaker gets to the first word quickly. |
| `cut.max_pause = 0.41` | Short gaps keep the argument moving. |
| `cut.pre_roll = 0.16` | The start of the next word has a little room. |
| `cut.post_roll = 0.26` | The last syllable can finish before the cut. |
| `cut.min_piece = 1.0` | A very short line gets a second where possible. |
| `cut.key_pause = 0.63` | The main point can keep an extra beat. |
| `cut.key_post = 0.35` | More of that beat stays after the important word. |
| `moves.style = "energetic"` | The camera can move in quickly on a point the speaker stresses. |
| `moves.close_up = 1.28` | A key sentence can start in close-up when the recording has enough detail. |
| `moves.flow = false` | The frame rests between those moves. |
| `screen.reframe = "off"` | A screen recording gets no automatic zoom. |
| `render.width = 1620` | A 3:2 frame brings the speaker closer while leaving room for a gesture. |
| `picture.eq = "contrast=1.16:saturation=1.05:gamma=1.06:gamma_b=1.15"` | Brighter midtones and cool shadows give the shot a crisp look. |
| `captions.max_chars = 11` | Each line usually holds just a few words. |
| `captions.size = 0.145` | Large lettering keeps up with a fast explanation. |
| `captions.animate = "pop"` | A quick change of size marks the start of a phrase. |
| `captions.position = 0.723` | The words sit near the speaker's chest. |
| `captions.outline = 0.07` | A dark edge keeps the letters clear over a pale shirt. |
| `brand_values.font = "Anton"` | The narrow letters leave room for a long word. |
| `brand_values.accent_color = "#55E5FF"` | A flash of cyan follows the voice. |
| `brand_values.outline_color = "#101631"` | A navy edge suits the cool picture. |
| `sound.music_mood = "focus"` | The included track `focus-drone` gives the fast delivery a steady backdrop. |
| `sound.music_under_db = 21.0` | The music stays well below the words. |
| `sound.ambience = "none"` | The music fills the gaps on its own. |
| `sound.sfx_on = ["moves"]` | A quick move to a closer shot can carry a sound when there is room. |
| `shorts.enabled = false` | The edit stays in one shape. |
| `thumbnails.style = "poster"` | A frame and a few words carry the cover. |
| `thumbnails.poster.crop = "detail"` | The cover looks closer at a busy part of the picture. |

## What it cannot do yet

The taste cannot force a close-up on a particular word. A cut needs a suitable break and the speaker
needs room to move.

## Best clip for a preview

A speaker pauses between two quick tips and stresses a number at the start of the second one.
