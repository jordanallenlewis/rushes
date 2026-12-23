# Talk to camera

One person, one camera, one line of large captions with the spoken word in amber. The voice stands alone; music only opens and closes the video.

File: [`talk-to-camera.rushes-profile.toml`](../../examples/styles/talk-to-camera.rushes-profile.toml). It builds on the built-in `talking-head`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Explaining, commenting, an update, a short lesson without a screen.
- Videos of two to fifteen minutes.

## What it is not for

- Two people at once: take [two-person-interview](two-person-interview.md).
- A screen recording: take [screen-lesson](screen-lesson.md).
- A quiet, slow talk: this style tightens every pause over 0.8 seconds. Take [calm-and-slow](calm-and-slow.md).

## What you need

- Camera: one, on a stand, eyes in the upper half. A 4K camera leaves room for the slow drift; from a 1080p picture it stays smaller.
- Microphone: one close to the mouth. The style evens out a voice but does not repair a room full of echo.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr,align,face]` and `rushes models fetch --core` (about 400 MB).

## When something is missing

- No speech recognition installed: no captions, and the cut works on silence instead of words.
- No word aligner: the filler sounds and false starts stay in. Rushes says so in a notice.
- No face finder: the camera does not drift or push in, and skin evening does nothing. The picture stands still.
- Video shorter than 60 seconds: no music at all, because music that only opens and closes a video needs a middle.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.max_pause = 0.8` | Quick enough to hold attention, long enough that a thought still lands. |
| `cut.pre_roll = 0.25` | Keeps the breath before a sentence, so cuts do not sound clipped. |
| `cut.post_roll = 0.35` | A short beat after a sentence. |
| `cut.min_piece = 1.0` | No jump cut is shorter than one second. |
| `captions.max_chars = 18` | Three or four words at a time. The eye can stay on the face. |
| `captions.position = 0.88` | On the chest, under the chin and clear of the player bar. |
| `captions.outline = 0.06` | A slightly thicker edge, because walls and shirts come in every brightness. |
| `brand_values.accent_color = "#FFC83D"` | Amber stands out from skin and from most rooms. |
| `picture.eq = "contrast=1.04:saturation=1.06"` | A small lift. Skin stays skin. |
| `screen.reframe = "off"` | If you put a screen recording in, it is shown whole. |
| `sound.music = "warm-keys"` | A warm track fits a person talking. It is named because a mood does not always pick the track of that mood. |
| `sound.music_where = "bookends"` | Nothing plays under the talk itself, so every word is clear. |
| `sound.bookend_max_s = 12.0` | The opening track is gone before the point is made. |
| `thumbnails.style = "poster"` | A real frame of you with big words. It needs no cut-out model, so the cover is complete on the first day. |

## What it cannot do yet

- The slow drift follows a face. Without the face finder there is none.

## Best clip for a preview

One person at chest height in a normal room, who moves their hands and laughs once. Forty to ninety seconds, with two false starts left in, so the cut has something to show.
