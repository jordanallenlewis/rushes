# Blur the background behind a speaker (and even out skin)

Goal: the person on camera stays exactly as filmed, the room behind them goes soft like a fast lens, and optionally
their skin tone is evened a little. Three stages do it, in this order: **matte** (who is the subject), **skin**
(optional retouch) and **bokeh** (the blur). Matte and bokeh are off in every built-in taste. Skin is on, very faint
(`skin.strength = 0.21`), in `talking-head`, `screen-tutorial`, `vlog` and `short-vertical`, and off in the others.

## 1. Install the extras and the models

```bash
pipx install --force "rushes[asr,align,face,serve,matte]"   # name every extra you use
rushes models fetch birefnet-general-lite        # the matte model "auto" picks on CPU or a GPU under 10 GB
rushes models fetch birefnet-portrait            # GPUs with 10 GB up to 24 GB
rushes models fetch birefnet-hr-matting          # GPUs with 24 GB or more
rushes models fetch mediapipe-face-landmarker    # skin's face mesh
rushes models fetch mediapipe-selfie-multiclass  # sharpens skin's mask; also the matte/mediapipe engine
rushes models fetch yunet                        # face track (analyze)
```

`rushes run` does not download these models, unless you set `models.auto_fetch_core = true`. Each file is checked against
its sha256. `rushes doctor` then shows which matte model and backend your machine will use.

<a id="2-turn-the-stages-on-in-your-profile"></a>

## 2. Turn the stages on in your taste

```toml
# profiles/my-show.toml
extends = "talking-head"

[matte]
enabled = true            # bokeh needs it: without the matte nothing is blurred

[bokeh]
enabled = true
strength = 0.8            # largest blur disc = strength x 2.5 % of the frame width

[skin]
enabled = true            # already on in talking-head; false turns it off
strength = 0.5            # 0 untouched ... 0.8 at most
```

```bash
rushes run ./my-take --taste my-show
```

## 3. Pick the matte engine for your hardware

| You have | Use | Cost on a 1080p take |
|---|---|---|
| An NVIDIA GPU with 10 GB or more (or a remote worker with one) | `matte/birefnet` (default), `model = "auto"` picks `portrait`, or `hr-matting` with 24 GB or more | about 2 frames a second on an RTX 5080 over the LAN |
| A smaller GPU, or a CPU and patience | `matte/birefnet`, `auto` picks `general-lite` | about 6.5 s a frame on CPU: fine for a short clip, hours for a long take |
| A CPU and a long take | `matte.engine = "matte/mediapipe"` | about 0.25 s a frame, softer at hair |

Blur over the MediaPipe matte is the riskier choice for qa: its alpha is made at 640 px and its soft edge is wide, so
the blur composite can leave out-of-range pixels in the band (`bokeh_band_range`). `rushes taste validate` and
`rushes run` warn when a taste turns bokeh on over `matte/mediapipe`.

- `matte.refine` (experimental, off by default) re-estimates MediaPipe's soft edge from the frame's colours. On the
  benchmark interview it does not look better than the raw matte (seams at the crown, holes beside the hands) and does
  not pass the gate either, so leave it off; [explanation/matting-benchmark.md](../explanation/matting-benchmark.md)
  has the numbers.
- For a blurred master that must pass qa on any footage, BiRefNet on a GPU or a remote worker is still the safe
  choice.

`model = "auto"` is resolved once per run for the backend in front (CPU, or a GPU's total memory: under 10 GB
`general-lite`, 10 GB or more `portrait`, 24 GB or more `hr-matting`; where that one is not downloaded, the next smaller one that is), and the stage record says
which model ran and why. Set `matte.params.model` to pin one. No GPU here but one on another machine on your network:
[remote workers](../remote-workers.md) send the matte there and keep everything else local.

## 4. Check the result

The last check measures all three: a steady outline, no hand that disappears for a few frames, no bright rim around you,
nothing outside the face changed by the skin stage. A fault fails the run and names the time to look at
([find out why](failed-check.md)). Each measurement is on the [QA page](../stages/qa.md).

When skin or bokeh is on but processed no piece (no face found, matte off for that rush), qa lists a notice instead of
silently passing a master without the effect.

## Why skin stops at 0.8

`skin.strength` above 0.8 is refused: beyond it the retouch starts to flicker ([the measurement](../stages/skin.md)). Skin
never makes, restores or relights a face. It only evens tone and redness.

## Things to know

- **Screen plus camera takes** (`screen-tutorial`): skin and bokeh work on the separate camera file. The small camera
  picture over the screen shows skin's result. The blur shows only where the camera fills the frame.
- **Speed**: skin runs about 4x real time on CPU, bokeh about 1.2-1.5 s a frame on CPU (flat depth). Both cache per
  piece, so editing one sentence later re-renders only the pieces that changed.
- **Depth**: `depth.engine = "depth/flat"` (default) blurs the whole background evenly. `"depth/vda-small"` (fetch
  `video-depth-anything-small-onnx`) grows the blur with distance and keeps objects in front of you (a microphone)
  sharp.
- Measured engine comparisons: [explanation/matting-benchmark.md](../explanation/matting-benchmark.md); how mattes
  work and why the gates are what they are: [explanation/matting.md](../explanation/matting.md).

Reference: [stages/matte.md](../stages/matte.md), [stages/skin.md](../stages/skin.md),
[stages/bokeh.md](../stages/bokeh.md).
