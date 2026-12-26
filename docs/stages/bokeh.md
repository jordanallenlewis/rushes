# bokeh

**Layer:** picture (after matte and skin, before captions). Off by default: turn on `bokeh.enabled` and `matte.enabled` together.

## What it does

Blurs the background behind the person on camera the way a fast lens would, after the recording: the subject stays
exactly as it was, the room behind goes soft. It needs the subject matte. When `bokeh.enabled = true` but
`matte.enabled = false`, the profile remains valid: bokeh records `needs matte`, passes every piece through and does
not fail the run. On a single-camera take it writes the **mezzanine** (the last pixel stage), on top of skin's retouch.

Blurring a frame that still holds the person smears their colours into the background around them (the glow around
every webcam blur) and leaves the old background in the hair as a rim. Bokeh avoids both by construction (ADR 0009):

1. **Base.** Per kept piece of the presenter rush, at the output rate on the grid render cuts on (as
   [matte](matte.md)): skin's piece when skin retouched it, else the rush. It is decoded as its stored YUV planes.
2. **Clean plate.** Up to 48 frames spread over the piece, at most 960 px wide: each pixel is the temporal median of
   the frames on which it was background (outside the subject's alpha, grown by 0.4 % of the width), so wherever the
   subject moved, the real background behind them comes back; the rest is filled by push-pull interpolation from
   the background around it. The plate keeps that seen/unseen map. If a soft matte lobe hid a real narrow gap in
   every plate sample, pixels below alpha 0.5 whose colour matches definite visible background nearby restore the
   current background into only that unseen region before blur. The transition is filtered, so the guessed fill
   cannot make a straight seam and subject colour cannot make a halo. A piece whose camera moves (analyze activity)
   fills each frame's hole from that frame, and so does a piece whose plate any sample contradicts: its background
   light steps (an exposure jump, black or damaged frames), or more than 0.1 % of a sample's visible background is
   more than 8 % of full level away from the plate, in patches at least 2 % of the frame width across (a chair arm that
   shifts is smaller and stays on the shared plate). A plate like that holds part of the subject (a matte that missed
   them while they stood still), which would show as a duplicate of them once they move.
3. **Depth** (`depth.engine`): `flat` (default) blurs the whole background at one strength. `vda-small` (Video Depth
   Anything Small) gives relative depth: the blur grows with distance behind the subject's plane, and objects nearer
   than the subject by more than `bokeh.keep_sharp` of the depth span (a microphone) stay sharp.
4. **Blur.** Each frame's background (the frame outside the subject, the plate behind them) is blurred in linear light
   with anti-aliased disc kernels: one blur per layer radius, each pixel between the two radii around its own circle
   of confusion. The largest disc's diameter is `bokeh.strength` x 2.5 % of the frame width. No highlight is lifted
   (a lift glowed along window bars on real footage), so a clipped window stays exactly as bright as it was.
5. **Composite.** First the matte's soft band (0.02 <= alpha < 1) is refined: a guided filter guided by the frame's
   luma moves it onto the picture's edge, and a band pixel that lies outside the envelope of every background
   estimate (the plate, the darkest and brightest background within 12 px) by more than 0.05 gets the least alpha
   that explains it (a dark sleeve edge the matte missed comes back as subject). On the soft edge the camera saw
   `I = a F + (1 - a) B_old`; bokeh writes `aF + (1 - a) B_new` with `aF = clip(I - (1 - a) B_old, 0, a)` and
   `B_old` the background under the edge (a full-resolution push-pull of the frame weighted by `(1 - a)^4`: no
   threshold, no erosion), faded in over `B_new` with `smoothstep(0.02, 0.10, a)`. Bounded: no pixel can go below
   `(1 - a) B_new` or above `a + (1 - a) B_new`, so a wrong `B_old` gives no black rim and nothing clips, which is `a F + (1 - a) B_new`: no rim of the old background,
   no division by alpha. Where alpha is 1 the frame is untouched. The default flat-depth path composites in the
   stored YUV planes, where the per-channel RGB clamp and the guided filter do not commute. It keeps the
   refinement's consistency step on luma (bokeh/7): a subject-side band sample (alpha >= 0.5) outside the envelope of
   the old background and the visible background within 12 px at 1920 wide by more than 0.05 of the code span gets the least alpha that explains
   it, with the subject's local luma range as the foreground (black or white without one). Without it a dark,
   motion-blurred hand the matte gave alpha 0.5 over a bright wall had its foreground clamped to black and came out a
   translucent grey ghost; no clamp can repair an alpha that is too low. It keeps the luma form of the clamp (`aF`
   within `[0, a]` in normalised luma, bokeh/5), so a black chair arm seen through a band at alpha 0.1 is blurred like
   the rest of the background instead of staying a sharp dark rim, and a lit shirt edge the matte left mostly
   background does not stay a bright notch. Tighter still (bokeh/6), an edge's foreground colour is
   the subject's own nearby colour: `aF` stays within `a` times the luma range of definite subject samples (alpha >=
   0.95) within 24 px at 1920 wide (at least 12 px). With no definite subject in reach, a target below alpha 0.5 uses
   the old background as both bounds: a gap stays background rather than becoming a black/white foreground patch.
   A thin bright gap of wall between a chair arm and a shirt, which the low-resolution plate under-reads, is then
   blurred with the background instead of staying a sharp sliver brighter than both sides.
6. **Grain.** The camera's noise (robust temporal and spatial estimates on flat background, the smaller one) is added
   back where the blur removed it (`bokeh.grain`), seeded per source frame so a re-run is identical.
7. **Face sharpen** (`bokeh.face_sharpen`, default 0): a very gentle unsharp mask inside an ellipse on the analyze face
   box, detail clipped to 12 levels. Never a model (ADR 0010).
8. **Splice.** The result goes back to the base's YUV layout and every stored sample of a pixel whose alpha is exactly
   1 is copied from the base before the lossless FFV1 encode: the subject is bit-exact (checked on the written file).

Pass-through with a recorded reason, never a failure: no matte (matte off, a matte of a separate camera rush, or a
piece the matte skipped: no face, outside the rush), a piece outside the rush. A passed-through piece that skin
retouched is delivered as skin's file, so the retouch is never lost. When no piece at all was blurred, qa lists a notice
(`bokeh: enabled but no piece was blurred (<reasons>)`) in `qa.json` `notices`: the master has no bokeh although it
was asked for.

**Screen plus camera takes.** `output_ranges()` reports the frame-exact bodies of layout's full-frame face
appearances. Those ranges consume camera bokeh; screen ranges and the rounded/circle/cut-out camera card consume skin
or the raw camera instead. Bokeh may cache a whole intersecting EDL camera piece, but only the reported full-frame
spans read it. The explicit range report also lets matte range scoping count bokeh as a consumer without treating the
cut-out card as blurred.

## Tools

| Tool | Licence | Role |
|---|---|---|
| NumPy, SciPy, Pillow | BSD, BSD, HPND | Plate, blur, composite, YUV. No OpenCV. |
| Video Depth Anything Small, ONNX export (`rushes models fetch video-depth-anything-small-onnx`) | Apache-2.0 (code and Small weights) | Optional depth (`depth.engine = "vda-small"`); ONNX Runtime on CUDA, ROCm, CoreML, DirectML or CPU, or a remote worker's GPU. Base and Large are non-commercial and never used. |
| FFmpeg | LGPL/GPL (external program) | Decode and FFV1 encode. |

The VDA file is a community format conversion of the upstream Small checkpoint (upstream publishes PyTorch weights
only); the registry pins it by sha256 and records the upstream checkpoint it was made from. It takes 32-frame windows at
a short side of `depth.params.vda_short_side` (280 px by default, 504x280 for 16:9); windows overlap by 10 frames and
each one's scale and shift is fitted to the previous one, so a piece has one relative depth scale.

## Profile keys it reads

| Key | Default | Meaning |
|---|---|---|
| `bokeh.enabled` | `false` | Run the stage. |
| `bokeh.strength` | `0.8` | Largest blur disc's diameter as a share of 2.5 % of the frame width (`0.45` in the two presenter built-ins). |
| `bokeh.keep_sharp` | `0.1` | With a depth engine: what is nearer than the subject by this share of the depth span stays sharp. |
| `bokeh.grain` | `true` | Add the camera's noise back where the blur removed it. |
| `bokeh.face_sharpen` | `0.0` | Gentle unsharp mask on the face (0.35 is a typical gentle value). |
| `depth.engine` | `"depth/flat"` | `flat` or `vda-small`. |
| `depth.params.vda_short_side` | `280` | vda-small's input short side (multiple of 14). |
| `stages.skip`, `skin.enabled`, `bokeh.enabled` | | Whether bokeh writes the mezzanine (it does whenever it runs). |
| `render.mezzanine` | `ffv1` | Codec of the pieces written (the bit-exact subject holds for FFV1). |
| `cache.range_max_gb` | `20` | Range cache cap (blurred pieces and depth ranges are cached). |
| `plugins.allow`, `hardware.accel`, `hardware.remote`, `hardware.remote_families` | | Depth engine selection and backend, and whether a [remote worker](../remote-workers.md)'s GPU composites the frames (flat depth, no face sharpening), alone or sharing the pieces with this machine by measured speed. |

## Reads and writes

- Reads `work/layout.json`, `work/matte.json` and `work/matte/<piece>.mkv`, `work/skin.json` and skin's piece,
  `work/analysis.json` (face track, camera activity), the EDL and the presenter rush.
- `work/bokeh/<piece>.mkv`: exactly the piece's frames at the output rate, the rush's size, pixel format and colour tags
  (`work/bokeh/cam/<piece>.mkv` for a separate camera).
- `work/bokeh.json` (`rushes.bokeh/1`): per piece the base (`skin` or `source`), depth engine and backend, plate kind,
  grain, and the gate measurements; or `skipped` with the reason.
- `work/mezz/<piece>.mkv` and `work/mezz.json` (a passed-through skin piece is listed with `passthrough: "skin"`).

## Gates (in qa)

`bokeh_halo` (halo score of the composite at most 0.05 above the source's on the same alpha), `bokeh_halo_p90` (the
90th percentile of the per-pixel halo deviation at most 0.10 above the source's; the 99th saturates at the cap of 1
even in the source), `bokeh_band_range` (on every frame, measured on an at-most-960 px proxy of the stored luma against the alpha the
composite used, after the consistency step: the output, source and background use the same source colour matrix; at most 1e-4 of the soft band's pixel-frames may lie
outside the local [min, max] by more than 0.05 plus one stored luma code of rounding uncertainty, or be clipped:
pushed out of the legal range further than the source sample itself, beyond the half code rounding absorbs. What
the composite itself pushed out always counts. For grain, the small picture locates possible faults. The check
then looks at the affected pixels at full size so a bright neighbour cannot make a black pixel look grey.
Near black or white, a pixel is skipped if its brightness matches a plain composite of the source and the blurred background, to within about 10 codes in black and 5 in
white. So grain on a black chair is no fault, a black rim beside anything brighter is. The processor and a graphics card count
alike),
`bokeh_plate_flicker`
(the blurred background flickers no more than the source's on static frames), `bokeh_subject` (0 alpha-1 samples
changed in the delivered piece; left out when the mezzanine is ProRes, which is not checked bit-exact:
`subject_changed` is null then).

## Speed

The default flat-depth path builds its plate and blur at 960 px, converts that static result straight to full-size
planar YUV once, then composites ordered frames in parallel. It avoids full-size float RGB and keeps solid
subject samples exact. On the synthetic 3840x2160 benchmark (`scripts/bench_bokeh.py --frames 6`, 24-thread CPU),
the bokeh/2 reference steps total 0.45 fps; bokeh/3's serial steps total 4.62 fps and its six-worker frame pool runs
at 15.24 fps. Dynamic depth and opt-in face sharpen retain their more expensive paths. The render-graph alternative
was rejected: it would duplicate the cached plate, matte-edge QA, deterministic per-frame grain and
subject-preservation logic in an ffmpeg graph and make previews and range-cache reuse harder. Both passes (the plate
scan and the composite) and the delivered-file subject check run on the frame pool; only the in-order sums stay on the
feeding thread, and the flicker pairs are measured on a small executor beside it. The pool gets the stage's whole CPU
share, each ffmpeg pipe a slice beside it (a quarter, at most 8 threads; the 16-bit FFV1 alpha, the slowest stream to
decode, three times that), with the decoder taking most of a pipe's threads. Frames in flight are at most two per
worker and their conservative byte estimate at most 40 % of the memory headroom at the piece's start (cgroup-aware;
one frame minimum, and fewer workers when fewer frames fit). Before #318 a fixed 1 GiB cap held a 4K piece to about 7
frames in flight, so about 6 of 24 cores worked. `RUSHES_FRAME_THREADS` controls its worker count and skin's together.

### On a GPU

With PyTorch installed (`pip install "rushes[gpu]"`, or the torch build for your GPU from pytorch.org) and a GPU it
can use, the flat-depth path does all of a frame's work between decoding and encoding on the GPU
(`rushes.picture.bokeh_torch.TorchPiece`, `rushes.picture.plate_torch`): the working-size picture, the clean plate or
the frame's own fill, the lens blur, the composite, the grain and the measurements the QA gates read. The CPU decodes,
encodes and measures how strong the grain is. The delivered file is decoded once and compared with the frames that were
measured, so the check of the subject does not decode the take and the matte a third time. `hardware.accel` picks the
device: `auto` takes CUDA (ROCm builds of torch included), Apple MPS or Intel XPU, in that order; `cpu` keeps the numpy
path, which stays the reference. The record says what composited each piece (`frames_on`: `cpu` or, for example,
`cuda:NVIDIA L4`). The equations are the numpy path's. Stored codes are within two of it (one, on the clips below),
hard subject samples stay bit-exact (`bokeh_subject`), and the grain is the same strength, drawn by torch's generator
on the device. A cached
piece is keyed by the device type, because the grain samples differ. A piece without one shared clean plate (its light
steps, or the camera moves: `plate = "fill"`) fills each frame's background from itself on the GPU, here or on a
remote worker. Depth maps and face sharpen keep their CPU paths.

Measured on an RTX 5080 with 12 CPU threads (120 frames of the public NASA test clip with a real cut-out, one piece,
the mean of three runs): 12.2 frames/s at 1920x1080 and 4.9 at 3840x2160, against 6.1 and 3.1 when only the composite
ran on the GPU, and 4.4 and 1.0 on the CPU. Without grain no stored code is more than one off the CPU path's (at most
0.0022 % of a frame's codes differ), and the subject is the same. At 4K the rest of the time is mostly decoding, encoding
and copying on the CPU.

Older numbers, from before the background moved to the GPU (#1086), on the first 30 s of that clip (3840x2160, 900
frames): 2.31 frames/s on the CPU path before #318 on a 28-thread machine, and 6.0 on an NVIDIA L4 with 24 threads.
FFV1 (the lossless mezzanine) has no GPU encoder. NVDEC decoded the 4K H.264 more slowly than eight CPU
threads, so decoding stays on the CPU.
