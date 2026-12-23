# Screen lesson

The whole screen, always. Small captions sit low, the pace leaves time to read, and your camera waits in a corner.

File: [`screen-lesson.rushes-profile.toml`](../../examples/styles/screen-lesson.rushes-profile.toml). It builds on the built-in `screen-tutorial`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Showing how a program works, step by step.
- Viewers who follow along and pause.

## What it is not for

- Fast product videos: take [product-demo](product-demo.md).
- Upright video. A screen does not fit an upright frame, so this style makes no Shorts.
- Screens with very small text, see below.

## What you need

- Screen recording: 1920 x 1080 with the program enlarged to 125 or 150 percent. **Rushes will not zoom in for you in this style**, so text must be large in the recording itself.
- Camera: optional, a second file with `cam` in its name. It goes into a corner and now and then fills the frame.
- Microphone: one close to the mouth. The style evens out a voice but does not repair a room full of echo.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,align,face]` and the core models.

## When something is missing

- No camera file: the lesson is the screen alone. Nothing else changes.
- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No word aligner: the filler sounds and false starts stay in. Rushes says so in a notice.
- No face finder: the whole camera picture goes into the corner instead of a crop around your face.
- Fewer than three chapters: no chapter labels.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.2` | People need a moment to find what you point at. |
| `cut.key_pause = 1.5` | After an important step the pause stays. |
| `cut.pre_roll = 0.3` | The picture is there before the voice explains it. |
| `cut.post_roll = 0.6` | The result stays visible after the last word. |
| `cut.min_piece = 1.5` | A screen that jumps often is hard to follow. |
| `captions.size = 0.058` | Smaller than in the other styles, because captions cover part of the program. |
| `captions.position = 0.955` | As low as it reads well: most programs keep only a status line there. |
| `brand_values.accent_color = "#4FD8FF"` | Light blue reads on white windows and on dark ones, inside the dark edge. |
| `camoverlay.size = 0.18` | A small camera. The screen is the subject. |
| `layout.share = 0.15` | You fill the frame about a seventh of the time: at the start, for an opinion, at the end. |
| `layout.target_gap_s = 45.0` | Long stretches of screen, so a procedure is not interrupted. |
| `layout.max_screen_s = 90.0` | A minute and a half of screen in one piece is allowed. |
| `layout.transition = "crossfade"` | A plain crossfade. A growing camera would pull the eye off the screen. |
| `screen.reframe = "off"` | No zoom hides a part of what you show. |
| `screen.crop_chrome = false` | Address bars and tabs stay, because lessons often point at them. |
| `moves.style = "off"` | No camera moves on a screen, not even to hide a cut. |
| `chapters.strip = true` | A small label names each part, so people find their place. |
| `sound.music_under_db = 30.0` | So quiet that it only fills the silence. The track is a very even one: the built-in `screen-tutorial` asks for the mood `focus`. |
| `sound.sfx = "off"` | No clicks or whooshes that could be mistaken for the program. |
| `shorts.enabled = false` | An upright crop would cut off most of the screen. |
| `thumbnails.style = "band"` | A real picture of the screen with one line on a solid band. A busy screen needs the band. |
| `thumbnails.band.position = "bottom"` | At the bottom, so the top of the program stays recognisable. |

## What it cannot do yet

- Point at a button with a ring or an arrow by itself.
- Enlarge only the text while the whole screen stays in view.

## Best clip for a preview

A 1080p recording of a program with large text, a visible pointer and one form being filled in. Add a camera file. Sixty to one hundred and twenty seconds, so three chapters fit.
