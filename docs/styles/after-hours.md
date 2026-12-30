# After hours

A black and white scene plays in real time with only the sounds you recorded.

[After hours](../../examples/styles/after-hours.rushes-profile.toml) builds on `vlog`.
The [starter guide](README.md#use-one) explains how to try it.

## What it is for

This taste suits a quiet cinematic scene where the pause after a line matters as much as the line itself.
A door closing or footsteps receding can carry the end of the shot.

## What it is not for

A rough recording with several attempts at the same line needs a separate cut first.
The picture loses colour, so a change from a green light to a red one may be hard to follow.

## What you need

One composed shot with a clear difference between light and shade works well. A speech model can time
occasional lines of dialogue. No graphics plugin is needed.

## When something is missing

A [timed transcript](../stages/transcribe.md) can supply subtitles without a model. Without words,
the picture and the recorded sounds still carry the scene.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "none"` | The edit keeps the time between lines, including long silences. |
| `cut.min_piece = 2.5` | If you remove a section, Rushes gives the remaining shots room where it can. |
| `moves.style = "off"` | Nothing draws the eye away from a small movement in the shot. |
| `picture.eq = "saturation=0:contrast=1.09:gamma=0.97"` | The main picture loses its colour and the shadows deepen slightly. |
| `picture.exposure = "off"` | A lamp going out stays a deliberate change in light. |
| `skin.enabled = false` | Faces keep their texture. |
| `screen.reframe = "off"` | A screen recording stays at the same scale. |
| `brand_values.font = "Instrument Serif"` | The fine strokes suit a quiet line of dialogue. |
| `brand_values.text_color = "#FCF9F4"` | A warm white softens the letters against dark scenes. |
| `brand_values.accent_color = "#B7B3F2"` | A lilac word is the only colour in a caption. |
| `captions.max_chars = 25` | Short phrases leave room for larger letters. |
| `captions.bold = false` | The thin strokes stay light. |
| `captions.size = 0.115` | Tall letters help the fine strokes survive on a phone. |
| `captions.position = 0.885` | The dialogue sits close to the bottom edge. |
| `captions.animate = "fade"` | A line appears gradually when someone speaks. |
| `audio.target_lufs = -18.0` | The mix leaves room for a sudden sound in a quiet room. |
| `audio.denoise = "off"` | The noise filter leaves the rustle of clothing alone. |
| `audio.breaths_db = 0.0` | Breaths keep their place in a performance. |
| `audio.expander = false` | Soft sounds between lines stay audible. |
| `sound.ambience = "none"` | Quiet moments keep the sound of the original room. |
| `sound.music = "none"` | The scene sets its own rhythm. |
| `sound.sfx = "off"` | The audience hears only sounds from the recording. |
| `shorts.enabled = false` | A separate short clip could lose the long pause. |
| `thumbnails.style = "poster"` | A single frame carries the cover. |
| `thumbnails.poster.look = "thin"` | Fine lettering leaves space for the image. |

## What it cannot do yet

This taste cannot tell an intentional silence from a forgotten line. The usual sound and picture checks
still apply, so a long quiet stretch may need review.

## Best clip for a preview

A person waits by a window, says a few words and turns out the light while the street is still audible.
