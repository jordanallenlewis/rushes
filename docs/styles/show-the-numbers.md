# Show the numbers

The spoken word turns mint while figures stay gold for comparison.

[Show the numbers](../../examples/styles/show-the-numbers.rushes-profile.toml) builds on `news-explainer`.
The [starter guide](README.md#use-one) explains how to try it.

## What it is for

This taste suits an explainer that compares the same measure over several years. Each number needs context.
A separate screen recording and camera can alternate between the evidence and the speaker.

## What it is not for

A list of unrelated measurements may produce no chart. For a quick spoken summary, [In brief](in-brief.md)
keeps the speaker on screen.

## What you need

When you give the same measure for several years, Rushes can draw a bar for each value.
A speech model can time those words. The built-in
[drawings](../stages/scenes.md) need no graphics plugin or image model. For a chart from a table,
[Show numbers here](../stages/data-pictures.md) lets you add the data and its source to your own project.

## When something is missing

A [timed transcript](../stages/transcribe.md) works without a speech model. If the words give too little
information or the drawing fails a check, the original footage and highlighted captions stay in view.
Without words there are no automatic charts or captions.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `scenes.enabled = true` | Rushes looks for a comparison it can draw from the spoken words. |
| `scenes.style = "icons"` | Simple lines and bars work offline. |
| `scenes.paper = "#102334"` | A deep blue ground keeps the chart distinct from the footage. |
| `scenes.ink = "#F2FAFC"` | Pale labels stand out against the dark ground. |
| `scenes.accent = "#61E6C0"` | Mint picks out the part of the chart under discussion. |
| `scenes.fonts = "poster"` | Heavy figures stand apart from their labels. |
| `captions.highlight = "both"` | Viewers can follow the voice and still pick out the figures. |
| `captions.accent_numbers = true` | Numbers keep their own colour when a different word is spoken. |
| `captions.keyword_colour = "#FFD55E"` | Gold separates a number from the mint word. |
| `captions.size = 0.115` | Large figures are easier to compare at a glance. |
| `captions.max_chars = 18` | A figure and its unit can share the line. |
| `captions.position = 0.805` | The line leaves the lower edge clear. |
| `brand_values.accent_color = "#64EACA"` | The current word echoes the mint in the drawing. |
| `brand_values.outline_color = "#0A1B2B"` | A dark edge keeps both colours readable over a bright recording. |
| `cut.max_pause = 1.05` | A short pause gives the viewer time to compare two figures. |
| `cut.key_pause = 1.55` | The conclusion can sit on screen a little longer. |
| `cut.pre_roll = 0.3` | There is time to find the next label before the voice starts. |
| `cut.post_roll = 0.5` | A number can sink in before the picture changes. |
| `cut.min_piece = 1.7` | A short answer gets breathing room where possible. |
| `moves.style = "off"` | The camera holds steady between drawings. |
| `picture.fit = "pad"` | A slide keeps its edges when its shape differs from the frame. |
| `picture.eq = "contrast=1.06:saturation=0.46:gamma=1.14:gamma_b=1.17"` | Pale, cool footage separates the presenter from the dark charts. |
| `screen.reframe = "off"` | A screen recording gets no automatic zoom. |
| `sound.music = "auto"` | Quiet music connects the changes of view. |
| `sound.music_mood = "focus"` | The included track `focus-drone` has a steady tone. |
| `sound.music_under_db = 28.0` | The narration stays well above the music. |
| `sound.music_gap_db = 21.0` | A pause for reading stays quiet. |
| `shorts.enabled = false` | The wide comparison stays together. |
| `thumbnails.style = "poster"` | A frame from the explanation carries the title. |
| `thumbnails.poster.look = "outline"` | The picture shows through the lettering. |
| `thumbnails.poster.crop = "detail"` | A closer crop picks out a detailed part of the frame. |

## What it cannot do yet

A shared taste cannot carry a table or time a chart to a specific sentence. Rushes can also draw other
subjects it recognises. There is no setting for charts alone.

## Best clip for a preview

A narrator names a share of the same total in three different years and pauses to compare the bars.
