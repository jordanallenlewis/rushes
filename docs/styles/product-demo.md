# Product demo

Green and white labels rise under the product in a bright square frame.

[Product demo](../../examples/styles/product-demo.rushes-profile.toml) builds on `talking-head`.
The [starter guide](README.md#use-one) explains how to use `product-demo.rushes-profile.toml`.

## What it is for

This taste suits a quick demonstration where someone picks up a product, uses a feature and shows the result.

## What it is not for

The brighter picture can change how a colour looks, so this is a poor fit for matching paint or fabric.
[Screen lesson](screen-lesson.md) gives viewers more time to follow a procedure.

## What you need

A well-lit object near the centre fits the square frame. You can pair [your own close-ups](README.md#your-own-pictures)
with the words that introduce them. A speech model helps time the captions and those changes of view.

If the product has three layers, you can choose a [Bloodshot diagram](../how-to/plugins.md#show-three-layers-in-3d)
on the storyboard. That choice belongs to the project. The taste works without the plugin.

## When something is missing

- Without extra clips, the main recording keeps its bright picture. The zoom needs a separate detail shot.
- A [timed transcript](../stages/transcribe.md) can replace a speech model. Without either, captions and
  changes tied to spoken phrases are unavailable. Rushes only trims pauses automatically when it can confirm English.
- An English word alignment model helps trim hesitations. Uncertain word times can leave them in.
- Chapter labels need at least three chapters with enough space between them.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 0.55` | Short pauses keep the demonstration moving. |
| `cut.key_pause = 0.8` | A key result gets a little longer to register. |
| `cut.pre_roll = 0.2` | The shot starts close to the first word. |
| `cut.post_roll = 0.3` | A small pause separates one step from the next. |
| `cut.min_piece = 1.0` | Brief steps get a second on screen where the recording allows it. |
| `cut.voice_lead_frames = 4` | The voice introduces a detail just before the picture changes. |
| `captions.max_chars = 11` | Each line leaves room for a detail on either side. |
| `captions.case = "upper"` | Capitals give a feature name the shape of a label. |
| `captions.animate = "rise"` | Each line slides up as it appears. |
| `captions.position = 0.835` | Low captions leave space in the centre for the product. |
| `brand_values.accent_color = "#5BF08F"` | Green marks the spoken word. |
| `render.width = 1080` | A square frame suits one object held in the middle. |
| `picture.eq = "contrast=1.08:gamma=1.26"` | Brighter middle tones and extra contrast help edges stand out in the main shot. |
| `skin.enabled = false` | Hands keep their natural texture. |
| `screen.reframe = "off"` | Rushes avoids zooming in on small text in a screen recording. |
| `broll.max_per_min = 6.0` | Up to six extra shots a minute can show details. |
| `broll.min_gap_s = 5.0` | Five seconds between them gives the main shot time to return. |
| `transitions.broll_in = {"style": "zoom", "duration_s": 0.3}` | A detail shot supplied as footage starts tight and quickly pulls back. |
| `moves.flow = false` | The camera skips the slow drift between points. |
| `chapters.strip = true` | A label can mark the start of each section. |
| `chapters.strip_style = "plain"` | Plain lettering keeps the label small. |
| `sound.music_mood = "upbeat"` | The brisk backing track from the built-in collection is `upbeat-pulse`. |
| `sound.ambience = "none"` | The edit adds no extra room sound. |
| `sound.sfx = "off"` | Added effects could mask the click of a switch. |
| `thumbnails.style = "poster"` | The title sits directly on the cover picture. |
| `thumbnails.poster.look = "outline"` | The picture shows through the highlighted letters. |
| `thumbnails.poster.position = "bottom"` | A low title leaves the centre free. |
| `thumbnails.poster.max_words = 2` | A two-word limit keeps the headline compact. |

## What it cannot do yet

This taste cannot follow a moving product, label its parts or infer how it fits together from the recording.

## Best clip for a preview

A tabletop demonstration with a close-up of a switch shows whether the picture changes just as the viewer
hears what the switch does.
