# Event recap

Pink words rise over rich violet shadows as each reaction plays out.

[Event recap](../../examples/styles/event-recap.rushes-profile.toml) builds on `vlog`.
The [starter guide](README.md#use-one) explains how to try it.

## What it is for

A festival, a reunion or a prize ceremony can fit into a short recap. The chosen moments stay in order,
so an arrival can lead into a speech and then the applause.

## What it is not for

The edit may leave out a quiet guest or part of a long speech. A full record of the occasion needs a different edit.

## What you need

A long recording with a mix of movement and distinct sounds gives Rushes a choice of moments.
A face detector can guide a gentle zoom. A speech model helps Rushes find whole sentences. For an optional opening title, [Cinetic](../how-to/plugins.md#choose-what-helps-on-one-part)
can add waves of light behind words you choose for that project.

## When something is missing

A [timed transcript](../stages/transcribe.md) can replace the speech model. Automatic selection needs
confirmed English. Without it the footage stays in order at full length. Without a title plugin the recording
opens directly, with music from the included sounds.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "highlights"` | Movement and changes in sound help Rushes pick moments from a longer recording. |
| `cut.shot_min_s = 3.0` | A reaction has time to develop. |
| `cut.shot_max_s = 5.5` | The edit moves on after a few seconds unless a sentence needs longer. |
| `cut.on_beat = "off"` | The end of a cheer can decide the cut even if it falls between beats. |
| `picture.fit = "pad"` | A group shot fits inside the frame before any camera moves. |
| `picture.eq = "contrast=1.13:saturation=1.18:gamma_r=1.13:gamma_b=1.19"` | Richer colour with a violet tint suits stage lights. |
| `skin.enabled = false` | The faces in the crowd keep their texture. |
| `screen.reframe = "off"` | A recorded presentation keeps its scale. |
| `brand_values.font = "Abril Fatface"` | Rounded letters give a short toast the look of an invitation. |
| `brand_values.accent_color = "#FF92D1"` | Pink carries the stage colour into the captions. |
| `brand_values.outline_color = "#220E29"` | A deep plum edge separates the words from the lights. |
| `captions.bold = false` | The letters already have thick strokes. |
| `captions.size = 0.115` | A large line stands out against a busy crowd. |
| `captions.max_chars = 17` | A short phrase leaves room for the speaker on either side. |
| `captions.position = 0.798` | The line leaves the lower edge clear. |
| `captions.animate = "rise"` | Each new phrase lifts into place. |
| `audio.denoise = "off"` | The sound of the crowd belongs in the recording. |
| `audio.breaths_db = 0.0` | The edit avoids treating a soft cheer between words as a breath. |
| `audio.target_lufs = -16.0` | The mix leaves room for applause. |
| `sound.music_mood = "upbeat"` | The included track `upbeat-pulse` connects the different parts of the occasion. |
| `sound.music_under_db = 19.0` | The music drops while someone speaks. |
| `sound.music_gap_db = 11.0` | The pulse comes back between remarks. |
| `sound.ambience = "none"` | The audience supplies the background sound. |
| `sound.sfx = "off"` | Added sounds could compete with a cheer. |
| `shorts.enabled = false` | The recap itself is the short edit. |
| `thumbnails.style = "poster"` | A frame from the event fills the cover. |
| `thumbnails.poster.look = "outline"` | The scene shows through the title. |

## What it cannot do yet

Rushes cannot recognise the guest of honour or guarantee a particular moment makes the cut.
A 30-second recording fits inside the usual minute, so it stays whole. The target length belongs to the project.

## Best clip for a preview

Several minutes of arrivals, a toast and a round of applause show whether the cut gives each reaction enough time.
