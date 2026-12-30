# Action and sport

Lime capitals bounce over vivid action, with short shots on the beat for longer recordings.

[Action and sport](../../examples/styles/action-and-sport.rushes-profile.toml) builds on `vlog`.
[How to use a starter taste](README.md#use-one) explains how to try it.

## What it is for

A long ride, match or climb can become about a minute of action. Rushes looks for movement and sudden sounds
and plays the chosen shots in their original order.

## What it is not for

A running commentary needs room for complete sentences. [Travel day](travel-day.md) leaves more space for a story,
and [Made by hand](made-by-hand.md) suits slower work.

## What you need

Several minutes of clear footage give Rushes a choice of shots. A microphone close to the action helps it pick out
a landing or a whistle. An optional speech model with `rushes[asr]` can transcribe commentary for captions.

## When something is missing

A [timed transcript](../stages/transcribe.md) saved as transcript.json beside the recording can supply captions without a model.
Rushes needs confirmed English for automatic cuts, even for highlights. The transcript can supply that language.
Without confirmation the picture and sound still change, but Rushes keeps the recording in full.

Without a clear beat, Rushes can still choose shots from a long recording. A 30-second sample is already shorter
than the usual target, so it shows the colour, captions and sound without demonstrating the choice of shots.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "highlights"` | Movement and sharp sounds help a jump or a tackle stand out. |
| `cut.on_beat = "always"` | Rushes tries to cut on the beat even when someone speaks. |
| `cut.shot_min_s = 1.0` | A second gives the eye time to follow a change of direction. |
| `cut.shot_max_s = 2.5` | Short shots keep the pace up, though a whole sentence can last longer. |
| `captions.size = 0.17` | Large letters are easier to follow over a moving background. |
| `captions.max_chars = 11` | A short line leaves room for the large type. |
| `captions.case = "upper"` | Capitals give a shout more weight. |
| `captions.animate = "bounce"` | Each line bounces into view. |
| `captions.outline = 0.08` | A dark edge separates the letters from bright sky or snow. |
| `captions.position = 0.86` | The line leaves a strip of ground visible below it. |
| `brand_values.font = "Anton"` | The tall, narrow letters give a short call the look of a scoreboard. |
| `brand_values.accent_color = "#C8FF2E"` | Lime marks the word being spoken. |
| `picture.eq = "contrast=1.18:saturation=1.38:gamma=1.05"` | Stronger colours and deeper shadows make the action stand out. |
| `picture.denoise = "off"` | Skipping smoothing preserves detail during fast movement. |
| `skin.enabled = false` | Small faces in the crowd need no retouching. |
| `screen.reframe = "off"` | Rushes avoids zooming in on screen recordings. |
| `moves.style = "off"` | The recording supplies the camera movement. |
| `audio.target_lufs = -18.0` | A quieter mix leaves room for sudden hits. |
| `audio.true_peak = -2.2` | A limit on sudden peaks reduces the risk of distortion during export. |
| `audio.breaths_db = 0.0` | Heavy breathing between words adds to the sense of effort. |
| `audio.expander = false` | Rushes skips the step that would quiet the crowd between calls. |
| `audio.denoise = "off"` | The noise filter leaves the sound of tyres and rushing water alone. |
| `sound.music_mood = "upbeat"` | The built-in track `upbeat-pulse` sets a pace of 112 beats a minute. |
| `sound.music_under_db = 14.0` | The music drops under the voice during a call. |
| `sound.music_gap_db = 6.0` | The music comes forward between calls. |
| `sound.ambience = "none"` | The recording supplies the background sound. |
| `sound.sfx = "off"` | Recorded impacts play without added effects. |
| `shorts.enabled = false` | Rushes makes one highlights edit and skips separate clips based on speech. |
| `thumbnails.style = "poster"` | A frame from the action fills the cover. |
| `thumbnails.poster.position = "bottom"` | A low title leaves space above it for a jump. |

## What it cannot do yet

Rushes can line up a cut with a beat. It cannot move a landing within a shot to hit that beat or slow the landing down.
The length of the highlights edit belongs to the project, so the taste cannot set it.

## Best clip for a preview

Five minutes from a helmet camera with turns, two audible landings and a short call show how the cuts follow the music.
