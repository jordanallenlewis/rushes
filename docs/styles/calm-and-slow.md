# Calm and slow

Long pauses stay. Soft colours, small captions, a fade at both ends.

File: [`calm-and-slow.rushes-profile.toml`](../../examples/styles/calm-and-slow.rushes-profile.toml). It builds on the built-in `talking-head`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Reading aloud, guided rest, a letter, a quiet thought.
- Evening videos.

## What it is not for

- Teaching or selling: the pace is too slow.
- Complete silence between lines. Even here a pause is shortened to 1.9 seconds, the most Rushes allows. For guided breathing with long gaps set `cut.engine` to `none` in your own profile.

## What you need

- Camera: one, on a stand, soft light from the side.
- Microphone: close and quiet. Low voices show every hiss.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,face]` and the core models.

## When something is missing

- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No face finder: the camera does not drift or push in, and skin evening does nothing. The picture stands still.
- No room before your first word in the recording: the picture fades up from black. That is meant.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 1.9` | The longest pause a shared style can keep. |
| `cut.key_pause = 1.9` | The same after an important line. |
| `cut.key_post = 1.2` | When a longer pause is shortened, more than a second stays. |
| `cut.post_roll = 0.9` | The voice may fade away. |
| `cut.min_piece = 3.0` | Cuts are rare. |
| `cut.lead_in = 1.5` | A moment before the first word. |
| `cut.tail = 2.5` | And a longer one after the last. |
| `cut.edge_fade = 1.5` | Slow fades from black and to black. |
| `cut.lead_pad = false` | Fades up instead of holding a frozen first picture. |
| `cut.fillers = "keep"` | A spoken "um" is human. Cutting it would make a jump. |
| `captions.size = 0.066` | A little smaller than in a talk. The letters stay bold, because thin ones were hard to read on a phone. |
| `captions.animate = "fade"` | A slow fade in. |
| `captions.case = "lower"` | Lower case has no peaks. |
| `captions.position = 0.93` | Low, away from the face. |
| `brand_values.text_color = "#F4F1EA"` | Soft white, less bright in the dark. |
| `brand_values.accent_color = "#9FC8FF"` | Pale blue: you can follow it, and it does not flash. |
| `picture.eq = "contrast=0.94:saturation=0.84:gamma=1.04"` | Less contrast and less colour, with open shadows. |
| `screen.reframe = "off"` | If you put a screen recording in, it is shown whole. |
| `moves.max_per_min = 3.0` | At most three slow moves a minute. |
| `moves.idle_s = 20.0` | One move may take twenty seconds. |
| `audio.target_lufs = -16.0` | A little quieter than usual, with more room between soft and loud. |
| `audio.duck_attack = 0.4` | The music steps back slowly. |
| `audio.duck_release = 2.0` | And comes back slowly. |
| `audio.duck_hold = 3.0` | It does not swell in every breath. |
| `sound.music_mood = "calm"` | A calm track from the first second to the last. Of the tracks that come with Rushes that is `calm-pad`, 72 beats a minute with no drums. |
| `sound.music_under_db = 26.0` | Far under the voice. |
| `sound.music_gap_db = 16.0` | It hardly rises in the pauses. |
| `sound.sfx = "off"` | No effects. |
| `shorts.enabled = false` | A slow talk cut into a Short loses what it is for. |
| `thumbnails.style = "poster"` | A real frame with words. |
| `thumbnails.poster.look = "thin"` | Dark and quiet, thin letters. |
| `thumbnails.poster.position = "top"` | At the top, above the head. |

## What it cannot do yet

- Keep a pause longer than 1.9 seconds, unless nothing is cut at all.

## Best clip for a preview

One person by a window or a lamp who reads ten lines with real pauses of two to four seconds. Low voice, no traffic.
