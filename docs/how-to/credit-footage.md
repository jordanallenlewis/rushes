# Credit example footage on screen

Goal: footage you use under attribution terms carries its credit line on screen whenever it is visible. Examples are
public-domain agency footage that asks for a "does not endorse" line, or a CC BY clip. The line stays clear of the
captions and inside the title-safe area, and qa fails the run if credited footage is ever on screen without it.

The brand's `credits` line (`brand_values.credits`) still fills the `{credits}` field of the description (`package.description`). The on-screen line is
separate, and you can use both.

Footage you bring in with [Find footage](find-footage.md) needs none of this for the description: Rushes writes its credit
there by itself. To show it on the picture as well, set `graphics.credit = { found = true }` with `graphics.enabled = true`.
Each clip whose terms ask for credit then shows its own maker and terms, on two or more rows where the frame is narrow. A
line of your own (`text`) does not stand for it: the final check asks for the maker's line over each clip.

## 1. Tag the credited clips

Mark each B-roll insert that must carry the credit with `credit = true`:

```toml
[broll.inserts]
launch = { file = "launch-*", phrases = ["the launch"], kind = "footage", credit = true }
chart = { file = "chart-*", phrases = ["the numbers"] }   # your own chart: no credit
```

If the main recording itself is the credited footage (a talk recorded by an agency, say), set `main = true` in the
next step. The line then shows wherever the main picture is on screen, which is every moment except a `screen`-layout
B-roll span that hides the camera.

## 2. Write the line

```toml
[graphics]
enabled = true
credit = { text = "Footage: NASA. NASA does not endorse this video.", place = "bottom" }
```

- `place`: `bottom` (the default) or `top`. The line sits at the right of that title-safe edge, or at the left when a
  lower third or the camera overlay is on the right at the time. At the bottom it is lifted above the caption band.
- `size`: font size in pixels at 1080 lines, scaled with the output height (default 30, the smallest size qa's
  `overlay_text_size` accepts).
- `when`: `with_source` (the default) shows the line only while a tagged clip (or, with `main = true`, the main
  picture) is on screen. `always` shows it for the whole video.

The line is near-white text on a translucent dark plate, so it reads over bright and dark footage. It needs
`graphics.enabled = true`, but it does not need the card renderer (HyperFrames).

## 3. Run and check

```bash
rushes run ./my-take --profile my-show
```

The graphics stage records the line in `work/graphics.json` under `credit`: `shown` lists each interval with the
clips it credits, and `skipped` lists any interval it could not cover, with the reason. That happens when the text
is wider than the title-safe width, or when no place at the chosen edge is clear of the caption band and the other
overlays.

qa's `credit_shown` gate works out again, from `work/broll.json`, when credited footage is on screen, and fails when
a credit overlay does not cover any of that time (more than a frame). For example, the text is empty, graphics is
off, or the line was skipped. `out/qa.json` `info.credit` lists the uncovered times. To fix it, shorten the text,
try `place = "top"`, or move the other overlay, then re-run from `graphics`.

Reference: `graphics.credit` and `broll.inserts` in [profile-reference.md](../profile-reference.md), and the stage in
[stages/graphics.md](../stages/graphics.md).
