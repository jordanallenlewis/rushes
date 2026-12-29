# Put your camera over a screen recording

Goal: a screen tutorial with your face in a bottom corner that keeps out of the way of the action on screen, never
covers the captions or a lower third, and never shows an empty frame.

## 1. Lay out the take

Two files in one folder: the screen recording and the camera. In the `screen-tutorial` taste the camera file is any
file whose name matches `*cam*` (`ingest.cam`); the other video is the screen (`ingest.main`). A separate audio
recorder is optional (`ingest.audio`).

```text
my-tutorial/
  screen.mp4
  cam.mp4
```

The files do not need to start together: ingest finds the offset by cross-correlating their audio (`ingest.sync`).

<a id="2-run-with-the-screen-tutorial-profile"></a>

## 2. Run with the screen-tutorial taste

```bash
pipx install --force "rushes[asr,align,face,serve]"   # name every extra you use
rushes models fetch yunet                             # finds the face, for the framing and the skip rule
rushes run ./my-tutorial --taste screen-tutorial
```

`screen-tutorial` has `camoverlay.enabled = true`. With the default `camoverlay.corner = "auto"`, Rushes compares the two
bottom corners over the whole take and puts the camera in the calmer one, with one size and one crop. Short changes on the
screen do not move or hide it. The camera moves only when the screen under it stays busy for at least 20 seconds, and then
between two sentences.

With `camoverlay.consistent = false` each group of sentences is decided on its own: the direction you look in picks the
side, a busy screen breaks a tie, a move waits at least `camoverlay.min_dwell` seconds, and the camera leaves the picture
while both bottom corners are busy.

To pin it, set `camoverlay.corner` to `bottom-left`, `bottom-right`, `top-left` or `top-right`; screen busyness then
never moves or hides it. `left` and `right` are shorter aliases for the bottom corners. In the studio's Review, choose
**Arrange** and drag the camera to a corner: that sets the corner for this take ([the studio](gui.md)).

## 3. Choose a look

| `camoverlay.style` | Look | Needs |
|---|---|---|
| `rounded` (default) | 16:9 rounded rectangle, head and shoulders, soft shadow | nothing more |
| `circle` | circle, a bit tighter on the face | nothing more |
| `cutout` | you without your room, standing on the bottom edge | `matte.enabled = true` (and its extra and model, see [background blur](background-blur.md)) |

```bash
rushes run ./my-tutorial --taste screen-tutorial --set camoverlay.style=circle --only camoverlay render
```

`camoverlay.size` (share of the frame width, default 0.22), `margin`, `face_share` (how much of the frame height the
face fills), `shadow` and `morph_s` (the pop in and out) are in the [stage page](../stages/camoverlay.md).

## How it stays out of the way

Cards keep clear of the camera box and of faces. Captions keep one fixed place, except over a B-roll clip with something of its own under them. A rounded or circle
card that would reach into the captions is lifted above them. A cut-out always stands on the bottom edge: captions that
would run into it move to the side or get narrower while it shows, and a very wide cut-out is made smaller.

The last check looks at the finished video: no captions over the camera, no two cards over each other, nothing outside
the safe area. A fault there fails the run ([find out why](failed-check.md)). The rules and names are on the
[stage page](../stages/camoverlay.md).

## When the camera is not shown

The camera is skipped, with the reason recorded in `work/camoverlay.json`, for pieces the camera file does not cover
and pieces where no face is found (you looked away, stepped out). A take without a camera file skips the stage: the
screen is never drawn over itself. When fewer than half the pieces show the camera, qa lists a notice.

The camera picture is cropped and scaled. In `screen-tutorial` it also has the faint skin evening (`skin.enabled = false`
turns it off). Background blur never reaches the small picture, only the moments when the camera fills the frame.

Reference: [stages/camoverlay.md](../stages/camoverlay.md), [stages/captions.md](../stages/captions.md),
[stages/qa.md](../stages/qa.md).
