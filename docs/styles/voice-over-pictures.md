# Voice over pictures

Cream and gold words fade in over a muted picture in a 4:3 frame.

[`voice-over-pictures.rushes-profile.toml`](../../examples/styles/voice-over-pictures.rushes-profile.toml) builds on `voiceover-essay`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

This taste suits a documentary or family history told over a mix of old photographs and moving footage.

## What it is not for

A presenter who stays on screen may prefer [Talk to camera](talk-to-camera.md). The muted colours also make
this a poor fit for judging paint samples or reproductions of art.

## What you need

The 4:3 frame trims the sides of wide footage. The main video has `footage` in its name. A separate narration can have `voice` in its name.
[Your own pictures](README.md#your-own-pictures) explains how to turn a photo into a short video and connect
each clip to words in the narration. These choices stay in your project.

## When something is missing

Without a separate voice recording, the main video's sound carries the story. Without extra clips, the main
picture keeps its muted colours and cream captions. A speech model can supply the words for captions and
picture changes. A [timed transcript](../stages/transcribe.md#inputs-and-outputs) works without that model
or a graphics plugin. Without words, there are no captions or pictures timed to phrases.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.0` | The narrator has a second to breathe between thoughts. |
| `cut.key_pause = 1.5` | An important line gets a little more time to sink in. |
| `cut.min_piece = 1.5` | The cut avoids leaving a brief flash of the main shot. |
| `cut.voice_lead_frames = 8` | The voice gets eight frames ahead of the new picture. |
| `captions.size = 0.099` | The thick letters stay legible against fine detail in a photograph. |
| `captions.bold = false` | The headline font already has heavy strokes and needs no extra weight. |
| `captions.max_chars = 12` | Short phrases leave more of the picture in view. |
| `captions.animate = "fade"` | Each line appears gradually. |
| `captions.position = 0.897` | The line sits near the bottom of the frame. |
| `brand_values.font = "Abril Fatface"` | The heavy letters and fine strokes recall a printed headline. |
| `brand_values.text_color = "#FFF3D1"` | The line takes the colour of cream paper. |
| `brand_values.accent_color = "#FFB84D"` | The spoken word turns gold. |
| `render.width = 1440` | The 4:3 frame suits older recordings and photographs. |
| `picture.eq = "contrast=1.09:saturation=0.42:gamma_r=1.12:gamma_b=0.86"` | The main shot gains contrast and loses some colour. Any archive clips you supply keep their own colours. |
| `screen.reframe = "off"` | Rushes skips automatic zooms on screen recordings. |
| `broll.push_in = 1.12` | The view moves up to 12% closer over a still clip. |
| `transitions.broll_in = {"style": "dissolve", "duration_s": 0.8}` | An archive clip you supply fades in over the main picture. |
| `transitions.broll_out = {"style": "dissolve", "duration_s": 0.8}` | The main shot returns at the same pace. |
| `sound.music_under_db = 20.0` | The calm music sits well below the narration. The included track is `calm-pad`. |
| `sound.music_gap_db = 10.0` | The music can rise in longer pauses. |
| `thumbnails.style = "poster"` | The cover pairs a title with a frame from the video. |
| `thumbnails.poster.look = "thin"` | Fine letters sit over a darkened image. |
| `thumbnails.poster.position = "bottom"` | The title leaves the upper part of the picture clear. |

## What it cannot do yet

The taste cannot carry photos or choose which sentence each one illustrates. It cannot restore damaged film.

## Best clip for a preview

A narrator recalls a crossing while a still view of the old bridge dissolves into a shot of the river today.
