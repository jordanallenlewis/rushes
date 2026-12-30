# In brief

Red and white capitals run low across a steady shot of the newsreader.

[In brief](../../examples/styles/in-brief.rushes-profile.toml) builds on `news-explainer`.
The [starter guide](README.md#use-one) explains how to try it.

## What it is for

This taste suits a presenter reading a short news bulletin or a set of results. The voice has the room to itself.

## What it is not for

A debate needs pauses between speakers. A chart that takes several seconds to read suits
[Show the numbers](show-the-numbers.md).

## What you need

A framed shot of the presenter with space below the shoulders works well. A speech model can supply the words.
A word alignment model can help time cuts around hesitations in English.

## When something is missing

A [timed transcript](../stages/transcribe.md) can replace both models. Without words, the fixed picture and
music-free mix remain. The small chapter labels need enough chapters and a free corner. They need no plugin.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 0.4` | A brief gap separates ordinary sentences. |
| `cut.key_pause = 0.55` | A main point gets a little extra time. |
| `cut.key_post = 0.32` | A little more of the rest stays after an important line. |
| `cut.pre_roll = 0.18` | There is a short lead into the next item. |
| `cut.post_roll = 0.23` | The cut leaves room for the end of a word. |
| `cut.min_piece = 1.0` | A short announcement gets a second where possible. |
| `layout.enabled = false` | A second camera never interrupts the main view. |
| `moves.style = "off"` | The scale stays the same between stories. |
| `screen.reframe = "off"` | A recorded statement on screen stays at its original scale. |
| `picture.fit = "pad"` | The edges stay visible when a clip has a different shape. |
| `picture.eq = "contrast=1.12:saturation=0.85:gamma_b=1.07"` | Cool, restrained colour separates the shot from the red highlight. |
| `chapters.strip = true` | A short label can mark the start of each story when it has a chapter. |
| `chapters.strip_duration = 2.6` | The label disappears after a glance. |
| `captions.case = "upper"` | Each phrase reads like a headline. |
| `captions.size = 0.12` | Tall letters make a headline easier to read on a small screen. |
| `captions.max_chars = 22` | A name and its context can share a line. |
| `captions.bold = false` | The condensed letters keep their internal spaces open. |
| `captions.position = 0.89` | The line stays near the bottom of the shot. |
| `brand_values.font = "Anton"` | Narrow capitals leave room for a place or a number. |
| `brand_values.accent_color = "#FF7669"` | The spoken word stands out in light red. |
| `brand_values.outline_color = "#0B1628"` | A navy edge keeps the headline clear against pale footage. |
| `audio.level_lra = 3.0` | The read stays at a similar level across stories. |
| `audio.breaths_db = 7.0` | Breath sounds between words get quieter. |
| `shorts.enabled = false` | The bulletin stays together in a wide frame. |
| `thumbnails.style = "band"` | A solid strip separates the headline from the cover picture. |

## What it cannot do yet

A chapter label cannot carry a live feed, a clock or a scrolling list of headlines.
The taste cannot check whether the report is accurate.

## Best clip for a preview

A presenter reads three local updates with a deliberate pause before the last one.
