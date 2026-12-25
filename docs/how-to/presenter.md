# Show yourself large, or in the corner

You record your screen and your camera at the same time. Rushes shows the screen with you in a corner, and brings you
to the full frame for a few sentences: at the start, for an opinion, between two parts and at the end.

## Start

Put both files in one folder. The camera file needs `cam` in its name, so Rushes knows which is which.

```text
my-tutorial/
  screen.mp4
  cam.mp4
```

```bash
rushes run my-tutorial --profile screen-tutorial
```

In `screen-tutorial` all of this is on. In another profile, set `cam = "*cam*"` under `[ingest]` and `enabled = true`
under both `[layout]` (you large) and `[camoverlay]` (you in the corner). Without a camera file nothing happens: the log says
`needs a camera rush`.

The log lists every time you are shown large, with the reason:

```text
layout: layout:90cc4b8378 0.00-8.20 s: face for the hook
layout: layout:80e6815e24 23.43-30.60 s: face for the close
layout: 2 appearance(s), face 50% of the runtime (target 33%)
```

Rushes changes only between sentences, so in a short video the share can be far from the target. With the `face` extra
and its model ([install](install.md#extras)) it also leaves out the moments when you are not in the camera picture.

## Choose how often you are large

```toml
[layout]
share = 0.2             # a fifth of the video (screen-tutorial: 0.33)
max_s = 12.0            # one time large lasts at most this long (20)
max_screen_s = 60.0     # the longest stretch of screen it aims for (40)
```

The numbers in brackets are those of `screen-tutorial`.

- `min_s` is the shortest time you are large, 3 seconds. `min_screen_s` is the shortest screen between two of them, 6
  seconds.
- A sentence longer than `max_s` never shows you large.

## Start on the screen

`screen-tutorial` opens on your face. To keep the first 30 seconds on the screen:

```bash
rushes run my-tutorial --profile screen-tutorial --set layout.first_beat_s=30
```

## Only the screen, or only you

```bash
rushes run my-tutorial --profile screen-tutorial --set layout.mode=screen
rushes run my-tutorial --profile screen-tutorial --set layout.mode=face
```

`screen` never shows you large; you stay in the corner. `face` shows you large wherever the camera can. The default is
`auto`.

## Tell Rushes which words mean what

Phrases such as "I think" bring you forward, "click" and "on the screen" keep the screen. The lists are English. For
another language, give your own:

```toml
[layout]
opinion = ["ich finde", "ehrlich gesagt"]
demo = ["hier", "klick", "auf dem bildschirm"]
```

## Change one moment

To keep one moment on the screen, reject its id from the log in `my-tutorial/feedback.json`:

```json
{
 "schema": "rushes.feedback/1",
 "decisions": [
  {"id": "layout:80e6815e24", "action": "reject"}
 ]
}
```

```bash
rushes review-pack my-tutorial --profile screen-tutorial
rushes feedback apply my-tutorial --profile screen-tutorial
rushes run my-tutorial --profile screen-tutorial
```

To choose a moment yourself, write it in `my-tutorial/edits.json`. The times are seconds in your recording, not in the
finished video:

```json
{
 "schema": "rushes.edits/2",
 "layout": [
  {"t0": 35.0, "t1": 36.0, "layout": "face"}
 ]
}
```

Every sentence that starts between `t0` and `t1` shows you large. `"layout": "screen"` keeps those sentences on the
screen. If a moment does not fit the limits above, the log says `pins ignored` and Rushes plans without it.

## Change the switch

In `screen-tutorial` the card in the corner grows into the full frame. For a soft fade, or a straight cut:

```toml
[layout]
transition = "crossfade"    # "morph" = the card grows
transition_s = 0.4          # 0 = a straight cut
```

## Where next

- [Your camera over a screen recording](camera-overlay.md): the place, the size and the shape of the corner picture.
- [Zooms](zooms.md) on the screen.
- [Layout](../stages/layout.md): how the moments are chosen.
