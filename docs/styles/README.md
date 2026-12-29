<a id="starter-styles"></a>

# Starter tastes

Ten finished tastes for the first day. Each is one small file that you can use as it is, copy and change, or send to
somebody. They differ in what you see and hear, not only in colour.

| Taste | What a viewer notices | Builds on |
|---|---|---|
| [Talk to camera](talk-to-camera.md) | Large amber-lit captions, slow camera drift, music only at both ends | `talking-head` |
| [Screen lesson](screen-lesson.md) | The whole screen at all times, small low captions, your camera in a corner | `screen-tutorial` |
| [Two-person interview](two-person-interview.md) | Opens on the best answer, long human pauses, no music | `podcast-2cam` |
| [Product demo](product-demo.md) | Bright picture, short lines that slide up, quick zooms into detail shots | `talking-head` |
| [Voice over pictures](voice-over-pictures.md) | Muted film colours, pictures that drift and melt into each other | `voiceover-essay` |
| [Action and sport](action-and-sport.md) | Short shots cut on the beat, very large capitals, real sound | `vlog` |
| [Travel day](travel-day.md) | Warm light, lower-case captions, long looks, the sound of the place | `vlog` |
| [Made by hand](made-by-hand.md) | A still frame, captions at the top, tool sounds instead of music | `vlog` |
| [Calm and slow](calm-and-slow.md) | Pauses that stay, small lower-case captions, soft colours, slow fades | `talking-head` |
| [Fast upright short](fast-upright-short.md) | Upright, popping capitals, almost no pauses | `short-vertical` |

## Use one

The files are in [examples/styles](../../examples/styles/). Download one, then:

```bash
rushes run ./my-take --taste talk-to-camera.rushes-profile.toml     # use it as it is
rushes taste import talk-to-camera.rushes-profile.toml              # or add it to your own tastes, to change it
```

The files come without a [lock](../reference/shared-styles.md#the-lock), so a taste follows the version of Rushes you
have. To keep the look of one version, export the taste yourself: that writes a lock beside it. The taste looks the same
with and without one.

## Your own pictures

Three tastes get much of their look from pictures laid over the voice: product demo, voice over pictures and travel
day. Put the clips into the take folder and name them in a taste of your own that builds on the taste:

```toml
# my-kettle.toml
extends = "product-demo"   # after `rushes taste import product-demo.rushes-profile.toml`

[broll.inserts]
dial = { file = "insert-dial*", kind = "footage", phrases = ["turn the dial"] }
```

- `phrases` are words you really say. The clip shows while you say them.
- Write `kind = "footage"`. Without it Rushes may take a detailed picture for a chart, and then uses a short plain fade
  instead of the transition of the taste.
- Only video files work. Make a clip of eight seconds from a photo with
  `ffmpeg -loop 1 -i photo.jpg -t 8 -r 25 -vf "scale=1920:-2,crop=1920:min(ih\,1080),format=yuv420p" insert-photo.mp4`.

## What they have in common

- Captions are one line with the spoken word in colour. No box, shade or glow behind them.
- No opening or closing cards, and no large cards that pop up.
- Rushes never zooms into a screen recording.
- Where somebody speaks, `cut.min_piece` is one second or more. A single word between two pauses takes more of
  them to get there. It comes out shorter only where there is no room.
- Only fonts and sounds that come with Rushes.
- No taste needs graphics memory. Background blur and cutting a person out are off everywhere, because they are slow
  without a graphics card.

## Good to know

- **The length of the video does not travel.** `cut.target_s` belongs to one video. How long a shot lasts
  (`cut.shot_min_s`, `cut.shot_max_s`) is part of a taste and does.
- **Your own pictures do not travel.** Name them in your own taste, as [above](#your-own-pictures).
- **Music.** A taste asks for a mood, not for one track. Without a music library of your own that is always a track that
  comes with Rushes; with one, the best fit of all of them plays.
- **A cover needs a title.** Rushes takes it from what is said. Where nobody speaks, set `package.title`; otherwise the
  cover is a picture without words.
- **Shorts from a wide taste** take `captions.size` and `captions.max_chars` from that taste when its file sets them.
  Change them in your own copy only together with a look at a Short, or its captions are pressed together.

## For maintainers

`tests/test_starter_styles.py` loads every taste, sends it through export and import, holds it to the rules above, and
compares all 45 pairs. It fails when two tastes differ in fewer than four of these five: shape of the captions, colour
of the picture, rhythm of the cut, framing, thumbnail. Other caption colours alone never count.

The files are in `examples/styles` and not among the built-in tastes for three reasons. A shared taste may not carry
the name of a built-in taste, and every shared taste builds on one. A built-in taste is a promise that other
tastes depend on, while a starter taste may improve at any time. And the same files can be the first tastes of a hub
(see [the design](../design/plans/profile-sharing.md#13-risks)).

Files are written by `rushes taste export` and hold no comments, so the reasons live on these pages. There are no lock
files: a lock keeps an old look alive after an update, and these files are tested with the version they come with.
