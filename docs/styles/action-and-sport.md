# Action and sport

The best shots of a long recording, picked by movement and sound. Strong contrast, real sound, a driving track and very large capitals when somebody shouts.

File: [`action-and-sport.rushes-profile.toml`](../../examples/styles/action-and-sport.rushes-profile.toml). It builds on the built-in `vlog`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Riding, climbing, a match, a jump, a race. Little or no talking.
- A long recording that must become one minute.

## What it is not for

- A talk with some action in it: take [travel-day](travel-day.md).
- Slow craft work: take [made-by-hand](made-by-hand.md).
- **A video in which people speak now and then.** The last check refuses gaps of more than 1.2 seconds between two spoken words, and in an edit like this such gaps are normal. If that happens, add `pauses` to `qa.warn_only` in your own profile.

## What you need

- Camera: any action camera, 1080p or more, 50 or 60 pictures a second.
- Microphone: the one in the camera. Wind noise stays; the style does not clean the sound.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr]`, only for shouts and comments.

## When something is missing

- No speech recognition: nothing is missing unless somebody talks. The shots are picked by picture and sound.
- No sound in the recording: shots are picked by movement alone.
- Recording of about a minute or less: it is kept whole, without a choice of shots.
- **No title:** nobody speaks, so Rushes has no words for the cover and writes "Untitled video" on it. Set `package.title` in your own profile.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "highlights"` | Picks shots by movement, loudness and sudden sounds. The edit is about one minute long. |
| `captions.size = 0.095` | The largest captions of the set, because the picture moves. |
| `captions.max_chars = 12` | One or two words at a time. |
| `captions.case = "upper"` | Capitals: these are shouts. |
| `captions.animate = "bounce"` | A bounce that matches the energy. |
| `captions.outline = 0.08` | A thick edge, because the background changes all the time. |
| `captions.position = 0.84` | Higher than usual, so the ground and the wheels stay visible. |
| `brand_values.accent_color = "#C8FF2E"` | Signal lime, visible against sky, grass and snow. |
| `picture.eq = "contrast=1.16:saturation=1.28"` | Strong contrast and strong colour. |
| `picture.denoise = "off"` | Fast movement smears when the picture is smoothed. |
| `skin.enabled = false` | Faces are small and behind helmets. |
| `screen.reframe = "off"` | If you put a screen recording in, it is shown whole. |
| `moves.style = "off"` | The footage moves enough. |
| `audio.target_lufs = -18.0` | Quieter than a talk. Hard hits need the room, or the last check stops them. |
| `audio.true_peak = -2.2` | Room above a hit, so it does not crackle after export. |
| `audio.breaths_db = 0.0` | Hard breathing belongs here. |
| `audio.expander = false` | Quiet moments keep their sound. |
| `audio.denoise = "off"` | Tyres, water and the crowd are the sound, not noise. |
| `sound.music = "upbeat-pulse"` | 112 beats a minute with a clear pulse. No soft bed. |
| `sound.music_under_db = 14.0` | Loud, just under a shout. |
| `sound.music_gap_db = 6.0` | Louder still between shouts. |
| `sound.ambience = "none"` | No added room noise. |
| `sound.sfx = "off"` | The real hits are better than added ones. |
| `shorts.enabled = false` | Shorts are cut from whole spoken sentences, and there are none. |
| `thumbnails.style = "poster"` | One real moment, big words. |
| `thumbnails.poster.position = "bottom"` | At the bottom, under the jump. |

## What it cannot do yet

- **Cut on the beat of the music.** This was wanted for this style and does not exist. The picker likes sudden sounds in the recording, so many shots hold a hit, but a cut does not land on a beat of the track. `sound.beat_align` sounds like it would help; it only lines up a second track with a change of music.
- Slow a shot down.
- **Fast cuts by itself.** Shots may last 2 to 6 seconds, and in our test with a made-up recording all of them came out at 6 seconds or longer. A shared style cannot carry shot lengths. For a quicker edit set `cut.shot_max_s = 2.5` in your own profile, and `cut.target_s` for another length.

## Best clip for a preview

Five to ten minutes from a helmet or chest camera with at least three places, two jumps or hits with a clear sound, and one shout. Not wind only.
