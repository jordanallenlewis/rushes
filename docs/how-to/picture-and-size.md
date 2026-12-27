# Set the picture, the size and the quality

You choose the colour, the size, the frame rate and the quality of the finished video, and the clips it opens and
closes with. Everything here is a setting. Your recording is never changed.

Each command below sets a value for one run. To keep a value, write the lines in your own profile. This command makes
one, `profiles/my-show.toml` in the folder you are in:

```bash
rushes profile new my-show --extends talking-head
```

## Change the colour

```toml
[picture]
eq = "contrast=1.03:saturation=1.05"
```

or for one run:

```bash
rushes run my-take --profile talking-head --set picture.eq=contrast=1.03:saturation=1.05
```

`1` means no change. Small steps are enough. The names are those of the ffmpeg `eq` filter: `contrast`, `brightness`
(where `0` is no change), `saturation`, `gamma`.

## Use a LUT

A LUT is a colour look saved as a `.cube` file.

```bash
rushes run my-take --profile talking-head --set picture.lut=./looks/warm.cube
```

A path like `./looks/warm.cube` starts at the folder you run the command in. In a profile, write the full path or one
that starts with `~/`. If the file is not there, the run stops with `picture: LUT not found`.

The colour, the LUT and the noise setting work on the main video. A separate camera file keeps its own colours.

## Let Rushes even out the light, or keep yours

On by default. Rushes looks for light that changes while the camera stands still, and matches it. A dark take gets one
lift over its whole length. If you have one recording and no separate camera file, both need a face in the picture, so
they need the `face` extra and its model ([install](install.md#extras)).

If you changed the light on purpose, turn it off:

```toml
[picture]
exposure = "off"      # "match" = only match changes, no lift
```

## Take noise out of the picture

Off by default, except in the `vlog` profile.

```bash
rushes run my-take --profile talking-head --set picture.denoise=light
```

`medium` is stronger and softens fine detail more.

## Set the size and the frame rate

```toml
[render]
width = 3840
height = 2160
fps = 25          # 0 = the rate of your recording
```

- For a smaller recording, Rushes reduces the frame size and keeps the style's shape. A 640x360 recording in a
  1920x1080 style gives a 640x360 video. Set `upscale = true` under `[render]` when a site needs the exact size.
- When the shapes differ, `picture.fit` decides how to fill the frame. `crop` cuts off the edges, `pad` adds black bars,
  and `blur` fills the bars with a blurred copy. `talking-head` crops, `screen-tutorial` pads.
  Cropping can enlarge the part you keep. If it cuts off at least a quarter of the picture, Rushes tells you how much
  at the start of the run and in the final check. Add `--set picture.fit=blur` to keep the whole picture.
- For an upright video, start from the profile `short-vertical` (1080x1920).

## Set the quality

```bash
rushes run my-take --profile talking-head --set hardware.quality=18 --set render.audio_bitrate=256k
```

- `hardware.quality` is 20 by default. Lower is better and makes a bigger file. 18 to 22 looks the same as the
  source for most footage.
- `render.audio_bitrate` is `384k` by default.
- `hardware.codec` is `h264`, which plays everywhere. `hevc` and `av1` give smaller files and take longer to make on
  a processor.

The log names the result, for example `render: master.mp4 1280x720 765 frames via libx265`.

## Add an intro and an outro

```bash
rushes run my-take --profile talking-head --set render.intro=./intro.mp4 --set render.outro=./outro.mp4
```

Any size and frame rate will do: Rushes fits the clips to the video. The intro does not come first. It plays after your
opening line, because `intro.place` is `after_hook`. A very short edit has no room for that and starts with the intro.
To always start with it:

```toml
[intro]
place = "start"
```

An outro that shows one flat colour, even for a moment, fails the last check with `The picture briefly goes blank`. So
does such an intro when the video starts with it. After your opening line such an intro passes, unless it is black: more
than a moment of black fails with `Part of the picture went black`. If your profile has a
brand file, `rushes style sting` draws an intro from it ([profiles](../profiles.md)).

## Where next

- [Picture](../stages/picture.md) and [render](../stages/render.md): every setting, and how it works.
- [Blur the background](background-blur.md) and even out skin.
- [Zooms](zooms.md): how the camera moves.
- [Review a fast draft](draft.md) before the full render.
