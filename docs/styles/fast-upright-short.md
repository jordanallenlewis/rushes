# Fast upright short

Upright, one idea, almost no pauses. Capitals pop in one or two words at a time.

File: [`fast-upright-short.rushes-profile.toml`](../../examples/styles/fast-upright-short.rushes-profile.toml). It builds on the built-in `short-vertical`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- One tip, one answer, one joke in under a minute.
- Video watched on a phone, often without sound.

## What it is not for

- Wide video. For a wide video that also gives you Shorts take [talk-to-camera](talk-to-camera.md).
- Anything that needs a pause. This style removes nearly all of them.
- Screen recordings.

## What you need

- Camera: a phone held upright, eyes a little above the middle. Upright 4K leaves room for the push-ins; from a wide 1080p picture there is none, and the camera stands still.
- Microphone: one close to the mouth. The style evens out a voice but does not repair a room full of echo.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,align,face]` and the core models. This style gains the most from them.

## When something is missing

- No speech recognition installed: no captions, and the cut works on silence instead of words. For this style that means it does not work.
- No word aligner: the filler sounds and false starts stay in. Rushes says so in a notice.
- No face finder: no push-ins, so no sounds either, because the sounds belong to the push-ins. What is left is the fast cut and the captions.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.key_pause = 0.6` | Even a punch line waits little more than half a second. |
| `cut.pre_roll = 0.15` | Straight into the word. |
| `cut.post_roll = 0.3` | A sentence of three words, with this, still fills a whole second. |
| `cut.min_piece = 1.0` | Fast, but somebody is speaking, so a sentence is not cut under a second. |
| `captions.size = 0.052` | Large on a phone and still inside the buttons at the right. |
| `captions.max_chars = 13` | One to three words. |
| `captions.case = "upper"` | Capitals, readable at a glance. |
| `captions.animate = "pop"` | Each line pops in. |
| `captions.outline = 0.09` | A thick edge: people scroll past in bright light. |
| `captions.position = 0.68` | Under the chin and well above the title and buttons of the apps. |
| `brand_values.accent_color = "#FFE500"` | Pure yellow, the strongest contrast with black. |
| `picture.eq = "contrast=1.1:saturation=1.16"` | More contrast and colour for small screens outdoors. |
| `screen.reframe = "off"` | If you put a screen recording in, it is shown whole. |
| `sound.music_mood = "upbeat"` | A track with a clear pulse. Of the tracks that come with Rushes that is `upbeat-pulse`. |
| `sound.music_under_db = 20.0` | Louder than in a wide video. Phones have small speakers. |
| `sound.ambience = "none"` | No room noise. |
| `sound.sfx = "energetic"` | Short sounds are part of this kind of video. |
| `sound.sfx_on = ["moves"]` | They come with the push-ins, never by themselves. |
| `sound.sfx_density = "lively"` | At most six a minute. |
| `sound.sfx_family = "clean"` | The sounds belong together: a click for a jump, a sweep for a slow push. |
| `thumbnails.width = 1080` | An upright cover. |
| `thumbnails.height = 1920` | In the size of the video. |
| `thumbnails.style = "band"` | A frame with one line on a band. |
| `thumbnails.band.position = "top"` | At the top. The apps put their own text at the bottom. |

## What it cannot do yet

- Cut on the beat of the music. That works for shots chosen by picture and sound (see [action-and-sport](action-and-sport.md)); here the words decide where a cut is.
- Hold every piece to one second. A line of one word comes out shorter where removed speech beside it leaves no room.
- Turn the last picture into the first for an endless loop.

## Best clip for a preview

One person filmed upright on a phone, 25 to 40 seconds, fast talk with three or four false starts and one clear point at the end.
