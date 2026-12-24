# Product demo

Bright, brisk and honest about colour. Short captions slide up; detail shots zoom in on the word that names them.

File: [`product-demo.rushes-profile.toml`](../../examples/styles/product-demo.rushes-profile.toml). It builds on the built-in `talking-head`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Showing a thing or an app and what it does, in one to three minutes.
- A clear order: problem, use, result.

## What it is not for

- Teaching a program step by step: take [screen-lesson](screen-lesson.md).
- A long review with opinions: take [talk-to-camera](talk-to-camera.md).

## What you need

- Camera: one, with the product in even light. Daylight or two lamps.
- Detail shots: short extra clips, named with the words they belong to. See [Your own pictures](README.md#your-own-pictures).
- Microphone: one close to the mouth. The style evens out a voice but does not repair a room full of echo.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,align,face]` and the core models.

## When something is missing

- No detail shots: the main picture runs through. The style then looks plainer, because the zooms belong to those shots.
- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No word aligner: the filler sounds and false starts stay in. Rushes says so in a notice.
- Fewer than three chapters, or a video under half a minute: no labels.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 0.55` | Brisk. The product fills the pauses, not the breath. |
| `cut.key_pause = 0.8` | A result may stand for a moment. |
| `cut.pre_roll = 0.2` | Cuts sit close to the first word. |
| `cut.post_roll = 0.3` | And close to the last. |
| `cut.min_piece = 1.0` | Brisk, but a sentence is not cut under a second. |
| `cut.voice_lead_frames = 4` | The voice names a detail a moment before you see it. |
| `captions.max_chars = 18` | Two to four words, so they are read at a glance. |
| `captions.animate = "rise"` | Each line slides up a little: tidy, not playful. |
| `captions.position = 0.9` | Low, under the product. |
| `brand_values.accent_color = "#5BF08F"` | Clear green, a colour few products have. |
| `picture.eq = "contrast=1.06:gamma=1.08"` | Brighter with firm edges, and no tint, so the colour of the product is right. |
| `skin.enabled = false` | The product matters, not the skin of the hand. |
| `screen.reframe = "off"` | An app is shown whole. |
| `broll.max_per_min = 6.0` | Up to six detail shots a minute. |
| `broll.min_gap_s = 5.0` | They may follow each other closely. |
| `transitions.broll_in = {"style": "zoom", "duration_s": 0.3}` | A quick zoom into the detail. It moves between two shots and never hides a part of a screen. A third of a second. |
| `moves.flow = false` | No slow drift: the product stands still, so its shape can be read. |
| `chapters.strip = true` | A small label names the feature. |
| `chapters.strip_style = "plain"` | Plain letters without a pill, for a clean picture. |
| `sound.music_mood = "upbeat"` | An active track. Of the tracks that come with Rushes that is `upbeat-pulse`. |
| `sound.ambience = "none"` | No room noise under a clean demo. |
| `sound.sfx = "off"` | Effects would cover the real click of the product. |
| `thumbnails.style = "poster"` | Words straight on the picture. |
| `thumbnails.poster.look = "outline"` | The key word as a glowing outline, so the product shows through. |
| `thumbnails.poster.position = "bottom"` | Under the product, which usually stands in the middle. |
| `thumbnails.poster.max_words = 2` | One line only, so the words do not cover the product. |

## What it cannot do yet

- Draw labels with lines to parts of the product.
- Track the product and keep it in the middle.
- Hold every piece to one second. A line of one word comes out shorter where removed speech beside it leaves no room.

## Best clip for a preview

A small coloured object on a light table, two hands using it, and three close-up clips. Forty to sixty seconds with the parts named aloud.
