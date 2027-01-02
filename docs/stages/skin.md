# skin

**Layer:** picture (after matte, before captions). Off in `base`; on in `talking-head` and `screen-tutorial`.

## What it does

A very faint complexion evening on the face of the person on camera: blotches and red spots calm down, pores, stubble,
lines, eyes, brows and lips stay as they are. It is never generative (ADR 0010): models only place the mask; every
changed pixel comes from classical filters on the frame itself, blended at a low strength.

Per kept piece of the presenter rush selected by `skin.rushes`, at the **output rate** on the grid render cuts on (as
[matte](matte.md)). `auto` uses the separate `cam` role when one exists, otherwise the `main` talking-head role:

1. **Decode** to RGB with the source's matrix and range and ffmpeg's accurate conversion flags (`accurate_rnd`,
   `full_chroma_int`, `full_chroma_inp`). swscale's default rounding darkens a round trip by about 1.3 levels; with these
   flags natural footage comes back within 0.1 level.
2. **Landmarks**: MediaPipe face landmarker (478 points) on a copy at most 1280 px wide, smoothed over frames (EMA
   0.55) and reset when the face jumps more than 1.5 % of its width. Lips use the current frame's landmarks so
   the exclusion follows speech even when the head stays still. Every piece gets a fresh
   landmarker: its tracking never carries over from the piece before, so each candidate at a given strength depends only on
   the frames in that piece.
3. **Mask**: the face oval grown by 3 % of the face width, minus the eyes, brows, lips and nostrils (their hulls plus
   1.75 %, softly excluded); with the selfie multiclass segmenter (every 5th frame, blended) times face-skin and minus hair;
   minus anything with strong fine texture (the hair guard: stubble, brow hair, the hairline), with a threshold set
   relative to the face's own median texture so a noisy or sharp camera keeps its skin covered; all allowed regions
   are unioned and feathered once (Gaussian sigma `skin.feather`, 1.5 % by default), with no hard per-region borders, and
   blended 50/50 with the previous frame's mask. The current feathered feature exclusions cap the blend so history
   cannot fill an opening mouth. Values under 1/512 are 0 after the blend too. `skin.protect_beard` also keeps
   the jaw, chin and moustache region out
   of tone evening (a generic full-beard prior). When that rush has a subject matte, the face mask is multiplied by
   it, so even the feathered face region cannot leave the tracked presenter.
4. **Frequency separation**: `low = Gaussian(I, 0.45 % of the face width, at least 1.5 px)`. `I - low` (pores,
   stubble, lashes) is never modified.
5. **Tone**: a self-guided filter on `low` (radius 2.2 % of the face width, eps 0.016^2) evens blotches and bumps and
   keeps real edges; its change is low-passed again at the split scale, to reduce grain and shimmer.
6. **Redness**: in CIE Lab, a* is pulled toward the *local* skin mean (sigma 14 % of the face width) only where it is
   redder, by `skin.redness` of the excess; a spot that is red and darker is lifted by half its deficit. The face's
   overall colour never moves.
7. **Carry**: the tone and redness changes are blended 50/50 with the previous frame's, warped by the face's motion
   (an affine fit on stable landmarks: eye corners, nose, forehead, temples, cheekbones; bilinear) and reset when the
   face jumps or is lost. The guided filter answers to the camera's grain frame by frame; without
   this the evening flickers slightly at high strength.
8. `change = strength x (tone mask x d_tone + red mask x d_red)`; zero wherever the mask is 0.
9. **Splice in YUV**: the same frames are decoded as YUV planes (same conform, no matrix step); the change goes
   through the matrix (YUV is linear in the gamma-encoded RGB) and is added to them, with chroma averaged per cell.
   Wherever the mask grown by 1 px is 0, and in every chroma cell it does not reach, the source's own samples are
   written: with the lossless mezzanine the delivered piece is byte-identical to the source there.

All radii are shares of the measured face width, so a 720p proxy, a 1080p camera and a 4K camera behave alike.

Pass-through with a recorded reason, never a failure: a piece outside the rush (as matte), a piece where the analyze
face track has no face at any sample (a screen-only piece, the camera pointed away), and a piece where the landmarker
finds no face on any frame. Frames without a face inside a retouched piece are copied unchanged. When no piece at all was
retouched, qa lists a notice (`skin: enabled but no piece was retouched (<reasons>)`) in `qa.json` `notices`.

For a single-camera talking head, when skin is the last enabled pixel-changing stage (bokeh off, or on without a matte), it writes the **mezzanine** through
`rushes.mezzanine.write_piece` / `skip_piece` / `write_manifest` (`work/mezz.json`); with bokeh on, bokeh reads
`work/skin/<piece>.mkv` and writes the mezzanine. Retouched pieces are cached per source range, keyed on the rush hash,
the range, the algorithm version, a hash of both skin modules (to invalidate cached measurements when the code changes),
the strength, redness and beard keys, the models and the output format, so after an
edit only changed pieces are retouched again. Pieces still to retouch run several at once (one per five threads of the
stage's CPU share, at most four, the longest first): a piece's landmarks, masks and encode run in frame order, so one
piece at a time left most cores idle. The pixels and records are those of one piece at a time.

**Screen plus camera takes.** Skin writes camera pieces below `work/skin/cam/`. The full-frame `face` clips made by
[layout](layout.md), the rounded/circle/cut-out card made by [camoverlay](camoverlay.md), and its morph transitions all
read those pieces. The main screen remains unchanged. Bokeh may replace the camera source for full-frame face bodies,
but the card continues to use skin's piece, so a cut-out never grows a synthetic blurred background.

## Tools

| Tool | Licence | Role |
|---|---|---|
| MediaPipe face landmarker (`rushes models fetch mediapipe-face-landmarker`) | Apache-2.0 | Required: places the mask. Needs the `face` extra (`pip install 'rushes[face]'`). Not downloaded: every piece passes through with the fix (fetched first when `models.auto_fetch_core` is on). |
| MediaPipe selfie multiclass (`rushes models fetch mediapipe-selfie-multiclass`) | Apache-2.0 | Optional: face-skin and hair classes sharpen the mask; without it the oval and the hair guard bound it (`skin.json` says so). |
| NumPy, SciPy, Pillow | BSD, BSD, HPND | The filters (the reference path, on the CPU). OpenCV, when installed, only speeds up resizing. |
| PyTorch (optional, `pip install 'rushes[gpu]'`) | BSD-3-Clause | The same filters on a GPU (CUDA, ROCm, Apple MPS): `skin.device`. |

Every open retouch model found is generative (GFPGAN, CodeFormer), so none is used.

## Profile keys it reads

| Key | Default | Meaning |
|---|---|---|
| `skin.enabled` | `false` | Run the stage. |
| `skin.rushes` | `"auto"` | Presenter role: the separate `cam` rush when present, otherwise `main`; `main` or `cam` pins it. |
| `skin.strength` | `0.3` | Blend of the retouch: 0 untouched, 0.3 very faint, at most 0.8 (see Gates). |
| `skin.feather` | `0.015` | Gaussian mask feather as a share of face width; cannot be less than 1.5 %. |
| `skin.redness` | `0.7` | Share of a red spot's excess a* removed at full strength. |
| `skin.protect_beard` | `false` | Keep the jaw, chin and moustache region out of tone evening. |
| `skin.work_height` | `0` | Work resolution in lines (0 = the source's own). On a taller source, landmarks, mask and retouch run on a copy this tall; the change and the mask are resized back and applied to the full-resolution frame (see Speed). |
| `skin.device` | `"auto"` | Where the per-frame filters run: `auto` a [remote worker](../remote-workers.md)'s GPU when one is set (sharing the pieces with this machine when `python -m rushes.stage_bench --save` measured both), else a GPU here through PyTorch when installed and found, else the NumPy path; `torch` PyTorch on its best device; `cpu` always NumPy. |
| `hardware.accel` | `"auto"` | `cpu` keeps `skin.device = auto` on the NumPy path. |
| `stages.skip`, `bokeh.enabled` | | Whether skin writes the mezzanine. |
| `render.mezzanine` | `ffv1` | Codec of the pieces written. |
| `cache.range_max_gb` | `20` | Range cache cap. |

## Writes

- `work/skin/<piece>.mkv`: exactly the piece's frames at the output rate, the rush's size, pixel format family and colour
  tags (`work/skin/cam/<piece>.mkv` for a separate presenter camera).
- `work/skin.json` (`rushes.skin/1`): per piece the frames, rush range, frames with a face and quality measurements in
  full-scale units (1/255 = one 8-bit level): `change_mean` (mean absolute change over skin, mask >= 0.5), `texture`
  (legacy Laplacian variance), `texture_kept` (high-frequency luma energy, retouched over source), `mask_softness`
  (the narrowest 10--90 % edge width divided by face width), and `patch_gradient` (the worst sampled frame's 99th-percentile
  spatial gradient of the luma difference map after a Gaussian average scaled from 1 px to 2 px with face width, normalised inside the skin
  mask so outside zeros do not make an edge). Only locally flat skin contributes to this percentile. The source luma
  gradient after the same Gaussian smoothing must be below 0.01 full scale per pixel throughout a 5×5 neighbourhood.
  Frames without eligible pixels do not raise the maximum. Sampling covers at most 12 face frames.
  `shimmer` is the frame-to-frame change of the unrounded change layer over skin, motion-compensated: the previous frame's layer is
  warped onto this frame by the same landmark affine fit, so a retouch that simply moves with the face does not count.
  `shimmer_static` is the same difference at fixed image positions (informational, not gated), and `outside_changed`
  counts samples of the written piece, decoded, that differ from the source decode outside the grown mask. It is
  `null` with a lossy mezzanine codec such as ProRes, which cannot be compared byte for byte. A skipped piece records
  `skipped` with the reason.
- With skin as the writer: `work/mezz/<piece>.mkv` and `work/mezz.json`.

## Automatic repairs

The requested strength is a ceiling. Skin checks each result against the same limits as QA, including results
read from the range cache. For excess shimmer, change or patch gradient, or lost texture, it estimates a weaker
blend from the largest excess and aims 10% below the limit. For a mask or outside-skin failure it halves the
strength and checks again. Each piece gets at most two additional renders. If it still fails, the original
picture passes through and the failed file stays out of the mezzanine.

Across a join in the same shot, skin compares the mean absolute change on skin in the last frame on the left
and the first on the right. It measures the retouch separately from changes in the lighting of the original.
When the difference exceeds 0.25/255 and the strengths differ, both use the lower strength. Matching counts
toward the same retry budget. A detected scene change between the two source positions stops matching.

`params.strength` records the request. Each piece records its applied `strength` (zero for pass-through),
`first_change` and `last_change` for measured pieces, and `adjustment` when reduced. The QA notes explain
which pieces had less smoothing and why. The stage key includes the algorithm revision and each cached
candidate uses its own strength. Joins are checked again when a new edit reuses those candidates.

## Gates (in qa)

`skin_change_mean` (<= 1.0/255), `skin_mask_softness` (10--90 % edge width >= 1 % of face width everywhere),
`skin_texture_kept` (high-frequency luma energy >= 85 % and p99 change gradient on flat skin <= 0.6/255 per pixel),
`skin_texture` (the compatible texture check), `skin_shimmer` (<= 0.25/255), and `skin_outside` (0 samples).
DESIGN 10.7 states the change limit at the default strength; the change grows linearly with the strength, so above
0.3 that limit scales by strength / 0.3. Texture, softness, patch smoothness, shimmer and outside are absolute.

`skin.strength` is capped at 0.8 because of the shimmer limit. On the NASA GISS interview (30 frames of speech with
head motion, face about 200 px wide), compensated shimmer is 0.138/255 at 0.5, 0.221/255 at 0.8, 0.249/255 at 0.9
(no margin) and 0.276/255 at 1.0. The fixed-position numbers are 0.198, 0.317, 0.357 and 0.396.

The `talking-head` and `screen-tutorial` built-ins use the subtler `0.21` strength and turn
`skin.protect_beard = true` on. `base` remains disabled and retains the neutral `0.3` value for derived tastes.

## Speed

The low-frequency correction field is computed at no more than 480 px of face width, then expanded and applied
through the original full-resolution mask; smaller faces keep the prior path. Its independent spatial work uses the
same ordered six-worker implementation as bokeh, with at most two pending full-resolution frames per worker.
Landmark tracking, mask history, change-layer carry, measurements, splice and encoding remain in frame order, so one
worker and six workers produce the same stored samples. `RUSHES_FRAME_THREADS` changes the worker count for both skin
and bokeh without changing cache keys or pixels.

`skin.work_height` (default `0`, off) trades a little mask precision for speed on sources above 1080p: with
`work_height = 1080` a 4K frame is area-averaged to 1080 lines for landmarks, segmenter, mask and retouch, and only the
smooth change fields and the mask are resized back up (bilinear) and applied to the full-resolution frame. Output size,
the splice that keeps source samples outside the mask, and every `skin_*` gate stay at the source resolution. A source
no taller than `work_height` takes exactly the path without the key (same pixels, same cache key).

**On a GPU** (`skin.device`, issue 61): with PyTorch installed (the `gpu` extra) and a CUDA, ROCm or Apple MPS device,
every per-frame filter (mask, hair guard, guided filter, redness pull, carry, dither, YUV splice and the gate
measurements) runs on the device (`rushes.picture.skin_torch`), while a reader thread decodes the frames and finds the
landmarks on the CPU. It mirrors the NumPy path operation by operation (SciPy's reflect padding and truncation, the
Euclidean grow as an exact disc dilation, the same dither pattern), so the written samples match within one code on
under 0.1 % of samples, and the measurements to float32 rounding (`tests/test_skin_torch.py` checks both, on
PyTorch's CPU device in CI). `work/skin.json` records `device` (`cpu` or `torch:<device>`), and the range cache keys
on it.

The GPU path is a pipeline, so neither side waits for the other: the RGB decode, the YUV decode, the landmarks, the
segmenter, the device work and the encoder each run on their own thread a few frames apart. The device work of a frame
never stops for the host: uploads go through pinned memory, the mask's box is read one frame later, the gate sums stay
on the device, and only the changed boxes of the YUV planes come back. The lossless-outside check fingerprints each
frame's planes on the device as they are written (two exact integer dot products per row) and compares the decoded
piece against them, so the source is not decoded a second time; when a fingerprint differs, the differing samples are
counted exactly against a fresh source decode, as on the CPU path. On NVIDIA GPUs the decodes use NVDEC when
`hardware.accel` allows it and the first frames decode byte-identically both ways; the accurate RGB conversion, the
slow part of the decode, gets most of the decode's threads.

When several pieces are retouched at once on a GPU (CUDA, MPS), each runs in a process of its own. A frame's device
work is about a thousand small kernel launches queued from Python, so pieces sharing one interpreter take turns on its
lock; in processes they queue in parallel. The written pixels and records are the same; each process opens its own
landmarker and segmenter, and live preview frames show the source.

Skin and bokeh remain separate cached stages. Bokeh needs its completed skin piece as a stable, hashed base and scans
it once to build the clean plate before its composite pass. A fused decode would either retain an unbounded piece of
4K frames, still need a second decode, or make bokeh own skin's output/cache and blur the review boundary; none is a
one-pass win that preserves the present stage contracts. Skin's outside check decodes each written piece once more.
On the CPU path it also decodes the source range again, but only when a fingerprint differs or the recording changed
meanwhile.
