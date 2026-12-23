# Travel day

Warm light, lower-case captions and long looks between the sentences. You hear the place.

File: [`travel-day.rushes-profile.toml`](../../examples/styles/travel-day.rushes-profile.toml). It builds on the built-in `vlog`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- A trip, a walk, a day out, told while you are there.
- Footage with its own sound: a harbour, a street, rain.

## What it is not for

- Facts and lists: take [talk-to-camera](talk-to-camera.md).
- A trip without any talking: the cut keeps at most 1.9 seconds of silence between two sentences, so long shots without words are lost. Take [action-and-sport](action-and-sport.md) for those.

## What you need

- Camera: a phone or a small camera, held wide.
- Microphone: the one in the camera is fine, a small one on the collar is better in wind.
- Place pictures: name extra clips, see [Your own pictures](README.md#your-own-pictures).
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,face]` and the core models.

## When something is missing

- No extra clips: no slides between pictures, only straight cuts.
- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No face finder: the camera does not drift or push in, and skin evening does nothing. The picture stands still.
- No quiet moment in the recording: added room tone stays away and only the track fills the gaps.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.6` | Time to look around. |
| `cut.key_pause = 1.9` | The view after a sentence stays as long as Rushes allows. |
| `cut.post_roll = 0.8` | The place is heard after you stop talking. |
| `cut.min_piece = 1.5` | No hurry. |
| `captions.case = "lower"` | Lower case reads like a diary. |
| `captions.max_chars = 24` | Short lines beside a wide view. |
| `captions.size = 0.066` | Smaller than in a talk. The view matters more. |
| `captions.position = 0.86` | A little higher, over the path and not on the edge. |
| `brand_values.accent_color = "#FF8F70"` | Coral, the colour of an evening sky. |
| `picture.eq = "contrast=1.05:saturation=1.2:gamma_r=1.05:gamma_b=0.94"` | Warmer and richer, like late sun. |
| `screen.reframe = "off"` | A map on a screen is shown whole. |
| `transitions.broll_in = {"style": "slide", "duration_s": 0.4}` | The next place slides in, like turning a page. Quick enough to stay light. |
| `transitions.broll_out = {"style": "dissolve", "duration_s": 0.5}` | And melts back to you. Half a second. |
| `sound.music_mood = "warm"` | Warm, at walking pace. Of the tracks that come with Rushes that is `warm-keys`. |
| `sound.music_under_db = 20.0` | Under the voice. |
| `sound.music_gap_db = 10.0` | It rises in the long looks. |
| `sound.ambience = "roomtone"` | The sound of the place carries over the cuts. |
| `sound.sfx = "off"` | No effects over real places. |
| `shorts.enabled = false` | Wide views lose their point in an upright crop. Turn it on when you talk to the camera a lot. |
| `thumbnails.style = "poster"` | A real view with words on it. |
| `thumbnails.poster.look = "outline"` | The name of the place as a glowing outline, with the view behind it. |
| `thumbnails.poster.position = "top"` | In the sky. |

## What it cannot do yet

- Draw a route on a map.
- Keep a long shot without words because it is beautiful. Mark it in the studio yourself.

## Best clip for a preview

A handheld walk through a small town or along water in low sun, with three spoken sentences, two seconds of quiet after each, and four extra views.
