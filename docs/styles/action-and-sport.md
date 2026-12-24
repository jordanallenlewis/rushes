# Action and sport

The best shots of a long recording, picked by movement and sound and cut on the beat of a driving track. Strong contrast, real sound, and very large capitals when somebody shouts.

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
- No title: nobody speaks, so Rushes has no words for the cover, and the picture stands alone. Set `package.title` in your own profile to get big words on it.
- No track with a clear beat (your own library, a slow or soft track): the cuts ignore the music, and Rushes says so.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "highlights"` | Picks shots by movement, loudness and sudden sounds. The edit is about one minute long. |
| `cut.on_beat = "always"` | Every cut and the end land on a beat of the track, bigger changes on the first beat of a bar. Also when somebody shouts: a spoken sentence is still never split. |
| `cut.shot_min_s = 1.0` | No shot under one second: shorter ones cannot be read. |
| `cut.shot_max_s = 2.5` | Two to four beats a shot with the track that comes with Rushes. Only a whole spoken sentence may take longer. |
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
| `sound.music_mood = "upbeat"` | A driving track, from 100 beats a minute. Of the tracks that come with Rushes that is `upbeat-pulse`, 112 beats a minute with a clear pulse. |
| `sound.music_under_db = 14.0` | Loud, just under a shout. |
| `sound.music_gap_db = 6.0` | Louder still between shouts. |
| `sound.ambience = "none"` | No added room noise. |
| `sound.sfx = "off"` | The real hits are better than added ones. |
| `shorts.enabled = false` | Shorts are cut from whole spoken sentences, and there are none. |
| `thumbnails.style = "poster"` | One real moment, big words. |
| `thumbnails.poster.position = "bottom"` | At the bottom, under the jump. |

## What it cannot do yet

- Slow a shot down.
- Put a hit in the recording exactly on a beat. The hit is in the shot; the cut is on the beat.
- Know how long your video should be. It is about one minute; set `cut.target_s` in your own profile for another length.

## Best clip for a preview

Five to ten minutes from a helmet or chest camera with at least three places, two jumps or hits with a clear sound, and one shout. Not wind only.
