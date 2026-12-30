# Screen lesson

A low line of blue and white text leaves the full screen in view.

[Screen lesson](../../examples/styles/screen-lesson.rushes-profile.toml) builds on `screen-tutorial`.
The [starter guide](README.md#use-one) explains how to use `screen-lesson.rushes-profile.toml`.

## What it is for

This taste suits a lesson where viewers follow a pointer from a menu to a button and need time to find both.

## What it is not for

Tiny labels stay tiny, and captions can hide controls at the bottom. [Product demo](product-demo.md) suits a quick
tour with separate close-ups.

## What you need

A narrated screen recording with large, readable text is enough. A second video with `cam` in its name can put you
in a corner. A face model helps frame that view. The chapter labels work without a graphics plugin.

## When something is missing

- Without a camera file, viewers see just the screen and any captions or labels. Without a face model, the corner
  shows the whole camera picture.
- A [timed transcript](../stages/transcribe.md) can supply captions without a speech model. Without either, there
  are no captions. Rushes only trims silence automatically when it can confirm English.
- An English word alignment model helps time cuts around hesitations. With uncertain word times, those sounds stay.
- Chapter labels need at least three chapters with enough space between them.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.2` | A short wait gives viewers time to find the pointer. |
| `cut.key_pause = 1.5` | A key step gets a little more time. |
| `cut.pre_roll = 0.3` | Viewers can see where a step begins before they hear it. |
| `cut.post_roll = 0.6` | The result lingers after the last word. |
| `cut.min_piece = 1.5` | The cut keeps short steps in view longer when there is room. |
| `captions.max_chars = 22` | Short phrases leave room for larger letters. |
| `captions.size = 0.094` | The words stay readable when the lesson fills a phone screen. |
| `captions.position = 0.885` | The line sits close to the bottom edge. |
| `brand_values.accent_color = "#4FD8FF"` | Light blue marks the word being spoken. |
| `camoverlay.size = 0.18` | The framed face takes up less than a fifth of the screen width. |
| `layout.enabled = false` | The presenter never replaces the screen, even at the start of the lesson. |
| `screen.reframe = "off"` | The view stays wide when the pointer moves. |
| `screen.crop_chrome = false` | Tabs and address bars stay in view. |
| `moves.style = "off"` | The frame stays still between steps. |
| `chapters.strip = true` | A small label marks each chapter when there is space. |
| `sound.music_under_db = 30.0` | Quiet music leaves the instructions easy to hear. |
| `sound.sfx = "off"` | Viewers hear the program's own clicks without added effects. |
| `shorts.enabled = false` | An upright crop would lose much of the screen. |
| `thumbnails.style = "band"` | A solid band separates the cover title from a busy screen. |
| `thumbnails.band.position = "bottom"` | The menus at the top of the cover stay visible. |

## What it cannot do yet

This taste cannot point out a button with an arrow or enlarge just the text in the recording.

## Best clip for a preview

A short recording of someone filling in a form shows whether the pointer and field labels stay easy to follow.
A second camera lets you check how much space the presenter takes up.
