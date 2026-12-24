# Made by hand

A still frame, the sound of the tool, no music. Captions sit at the top, so the bench stays free.

File: [`made-by-hand.rushes-profile.toml`](../../examples/styles/made-by-hand.rushes-profile.toml). It builds on the built-in `vlog`; what the
file does not name comes from there. [How to use a starter style](README.md#use-one).

## What it is for

- Wood, food, clay, sewing, repair. Camera on the hands.
- Work that makes a sound.

## What it is not for

- **Silent work**, such as painting or knitting. The cut removes stretches quieter than -50 dB that last longer than 1.9 seconds. Set `cut.engine` to `none` in your own profile to keep everything.
- Fast recipe clips with music: take [fast-upright-short](fast-upright-short.md).
- **Long work with a few spoken lines may stop at the last check.** It refuses gaps of more than 2 seconds between two spoken words, and here the tool fills them. Add `pauses` to `qa.warn_only` in your own profile.

## What you need

- Camera: fixed, from above or from the front, focus locked. Leave some room above the hands for the captions.
- Microphone: near the work, not near the mouth.
- Graphics memory: none. Everything here runs on the processor. A graphics card only makes speech recognition and the export faster.
- Optional: `rushes[asr]` for the captions.

## When something is missing

- No speech recognition: no captions. The cut works on sound here, so it stays the same.
- No sound: nothing can be cut and the recording stays whole.
- No face finder: the covers and the main video do not need one. The Short shows the middle of the picture, where the hands usually are.

## Why it looks and sounds like this

| Setting | Reason |
|---|---|
| `cut.engine = "silence"` | Cuts by sound, not by words. Work without talking stays in. |
| `cut.silence_db = -50.0` | Very low, so a soft plane or a knife still counts as sound. |
| `cut.max_pause = 1.9` | Only real standstill goes. |
| `cut.min_piece = 2.0` | A movement of the hand is seen to its end. |
| `captions.position = 0.16` | **At the top.** The hands and the tool are in the middle and at the bottom. |
| `brand_values.text_color = "#FFF9EC"` | Warm white, like the light over a bench. |
| `brand_values.accent_color = "#8FE0A0"` | Soft green, which wood, dough and clay do not have. |
| `picture.eq = "contrast=1.03:saturation=1.08:gamma=1.06:gamma_r=1.03:gamma_b=0.96"` | Lifts the shadows between the hands and warms the material. |
| `picture.denoise = "off"` | Grain, crumbs and threads must stay sharp. |
| `skin.enabled = false` | Working hands look like working hands. |
| `screen.reframe = "off"` | A plan on a screen is shown whole. |
| `moves.style = "off"` | The frame stands still. A zoom would push a hand out of the picture. |
| `audio.chain = "simple"` | The short sound chain. The full one is built for a voice alone; with a tool running it made the sound sharper, and the last check refused it. The short chain plays no music, room tone or effects, so do not switch those on without the full one. |
| `audio.compress = false` | Loud stays loud and soft stays soft. Levelling would lift the hiss of the tool. |
| `audio.target_lufs = -16.0` | A little quieter than a talk, so a loud tool keeps its force. |
| `audio.denoise = "off"` | The noise is the tool. |
| `sound.music = "none"` | None. The work is the rhythm. |
| `sound.ambience = "none"` | No added bed. The recording has its own room. |
| `sound.sfx = "off"` | Added sounds beside real ones feel false. |
| `thumbnails.style = "poster"` | The work itself, with words on it. |
| `thumbnails.poster.position = "top"` | At the top, as in the video, clear of the hands. |
| `thumbnails.poster.max_words = 2` | Two words are enough. The work explains itself. |

## What it cannot do yet

- Speed up a long, even stretch of work.
- Show the finished piece first by itself.

## Best clip for a preview

Hands planing wood, kneading dough or throwing clay from a fixed camera close by, with clear tool sounds, two standstills of three seconds and four spoken lines.
