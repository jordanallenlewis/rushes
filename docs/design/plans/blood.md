# Moving Rushes to Blood

Tracked in [#1357](https://github.com/jordanallenlewis/rushes/issues/1357).

The decision and its limits are in [ADR 0029](../adr/0029-blood-behind-a-switch.md). How to build and add a function is
in [blood/README.md](../../../blood/README.md).

## What must not change
Command line and its JSON, profiles, artifacts, the engine and plugin protocol, `pip install rushes` on Python 3.11 and
newer, and FFmpeg, the model libraries, HyperFrames and Node as separate tools. A system without a Blood build uses Python.

## Steps

### 1. The seam and the first functions
- [x] Loader, switch, trap check and fallback (`src/rushes/native`)
- [x] Brightness of RGB pixels and the matte's smoothing over time (`picture/alpha.py`)
- [x] The guided filter's low-resolution half (`guided_lo`)
- [x] Builds and passes on Linux x86-64, Windows x86-64 and a Mac with Apple silicon
- [x] Profile a 4K take, a 10-minute 1080p take and a 4K take with a matte, with and without a graphics card
      ([what it showed](#what-the-profile-showed))
- [x] A CI job that builds the library on Linux, a Mac and Windows and runs `tests/test_native.py` (`.github/workflows/blood.yml`)
- [x] The version that made a matte in its cache key: the library's content, on this computer or on the worker that
      made it. With `off` and `shadow` the keys are the ones from before
- [ ] Full takes in `shadow`, with the largest difference written down

### 2. More maths, and one engine
- [x] The rest of `MattePost`: the full-resolution half of the guided filter (no difference), feather and the 16-bit step
      (at most 1 level of 65,535)
- [x] The median over time in `picture/plate.py` and `picture/dropout.py` (no difference): the two functions that took the
      most Python time on an interview
- [x] Growing a mask by a round distance in `picture/plate.py` and `picture/skin.py` (no difference)
- [x] The last change layer moved with the face in `stages/skin.py`, which measures shimmer (no difference)
- [x] The strands the picture does not support, in `picture/strands.py` (no difference)
- [x] The matte tiles that need work, their brightness, the full-size guided matte (at most 1 level of 65,535), the subject mask in
      `picture/dropout.py` and the box around unsupported strands (no difference)
- [x] Skin retouch in `picture/skin.py` and `stages/skin.py`, including the change layer, dither and splice into YUV
      (identical pixels and keep masks)
- [x] Background blur on the CPU in `picture/bokeh.py`. `_masked_range`, `composite_yuv` and `band_range_luma`
      match Python exactly, including the clipping mask and all three counts
- [x] Colour conversion, resizing, background repair and foreground unmixing. The largest accepted difference is
      **none**. Pixels (including float32 bits), masks and counts must be identical to Python's on the same
      computer, with its own resize backend. `frame_agrees`, `plate_agrees` and `lighting_steady` stay in Python.
      - [x] Crop the existing round grow and take the RGB maximum in two NumPy operations.
      - [x] Convert between RGB and YUV in Blood, including quarter-size luma and rounding the resized planes.
      - [x] Find the colour range and soften the repair only around the pixels that need them in Python.
      - [x] Unmix only the samples the luma filter reads, on the original block grid.
- [x] CPU picture reconstruction (V2, interface 19). Correct alpha and find both foreground bounds in one call.
      Sample the dropout grid directly, label only the occupied part of a pocket window and keep track of the
      area reached by the skin mask. Compare the delivered planes, masks, counts and repair decisions exactly.
- [x] One whole `rushes-engine-<id>` in Blood that passes `rushes.engines.testing.engine_contract`:
      `qa_alpha/screen-blood`, which says which frames of a matte cannot fail the check for holes. No accepted difference
- [ ] The check for holes can use it: Rushes hands it the matte as PGM frames when a taste chooses it
- [ ] Built libraries in an optional package, with their hashes in `components/registry.yaml`
- [ ] `auto` as the default, one system at a time, after a release in `shadow`

- [x] Decoded audio (interface 20). Assemble the kept pieces, compute voice and limiter envelopes, reduce
      oversampled peaks, apply trial gains and mix stereo beds. Samples and decisions match Python bit for bit.
      SciPy still filters and resamples. Python measures loudness and checks the result.
      [Processor time per minute](../../../blood/audio.md).

### 3. Decisions: time, words, captions, layout, cuts, profiles
Work starts now, behind the switch. Text and JSON results have to be the same as Python's. `stages/qa.py` stays in Python, so the check
does not change together with what it checks.

- [x] How text and JSON cross: UTF-8 bytes in, a buffer from Python out, a status and the needed length
      ([blood/README.md](../../../blood/README.md#text-and-json))
- Time and clips (`timeline.py`) and spoken times (`clip_time.py`) stay in Python as public functions. On a real edit of
  10 minutes, with 284 s of computing, the two modules together are 0.1 percent. An edit asks for one word or one instant at a
  time, and a call into the library costs more than that answer in Python: all calls of `words_in_pieces` in a real edit took
  180 ms in Python and 1,415 ms through the library. Their logic moves only inside one whole block, as it did for cards and
  B-roll. `frame_pieces`, `words_in_pieces`, `to_output` and `to_take` stay written and compared in Blood.
- [ ] Words to sentences: `sentences_from_words` (`stages/transcribe.py`), with the fillers it looks past, the space between
      two words and the split of an open last sentence. Written and compared, but Python still answers: with the words
      crossing as JSON, English takes 1.4 to 3.3 times as long through the library. It moves with the code that calls it
- [ ] The other word function: `join_words`
- [x] English caption grouping in one call from `stages/captions.py`, including reading time and trial splits.
      Python slices the original word list at the returned positions. International captions stay in Python.
- [ ] Caption text and files
- [x] Automatic layout (`layout_auto` in `layout.py`). One call searches the prepared units and retries with fewer pins
      when needed. Above the work budget it checks the bucketed plans against the exact overrun and share. Python answers
      when the array fourth power could change the screen choice or the stored score
- [ ] The rest of layout, including scoring the units and writing the timeline
- [x] Earned-value sections (`selector.py`). One call chooses the drops for the take. Python handles infeasible sections
      and sections over 512 units. The 15-minute test took 578 ms in Python and 55 ms through the library, including
      packing and reading the answer (median of five, seed 0).
- [x] Automatic Shorts windows (`stages/shorts.py`). With no saved choices or model routing, one call returns the
      spans and winners. On 150 sentences with 1,200 edited words the median of five calls was 65 ms in Python and
      4 ms through the library, including packing and reading the answer.
- [x] Speech trim candidates in one call from `stages/cut.py`. Python sends the word lists, builds the candidates
      from their positions and still checks the final words with its own detector in `trims.leftovers`.
- [x] Retakes and script attempts (`stages/retakes.py`). One flagging pass before model labels and one script
      search afterwards. The script search uses the same speech detector as the cut.
- [x] Chapters, topic, keywords and salience (`stages/plan.py`). A checked proposal gets a second pass.
      The cut can use the library for automatic and phrase openings. Packaging can use it for transcript titles.
      Scoring a few title variants and assembling tags cost less in Python.
- [x] Highlights without picture signatures, reasons for the finished shots, one search per beat grid,
      storyboard edges and montage cells. Preparing all view comparisons cost more than choosing in Python.

- [x] Transcript construction after sign recognition and one array search over the CTC emissions in
      `stages/transcribe.py`. Python supplies the acoustic measurements and checks the resulting words.
- [x] B-roll placement and named clip windows, then page and focus moves together in `stages/broll.py`.
      Fit, fades and material matches stay in Python because the library took longer.

- [x] Speech pieces and edge repairs in one call from `build_edl` for English speech in source order. Python checks
      the proposal and retries rejected edits. Five minutes of speech took 4.53 ms in Python and 1.00 ms through
      the library including conversion (median of five).
- Placement was written, compared and removed because it took 1,329 ms instead of 312 ms on a 30-minute take with measured mouth positions.

- [x] Recording analysis, sync lags and light measurements. The proxy scan can rule out damage.
      Python checks possible damage, plans exposure and chooses the audio track.
      See [recording checks](../../../blood/recording.md).
- [x] Resolve proposed camera paths and screen changes in one pass, with another pass if the
      independent check asks for a repair. Place the presenter by gaze across each variant.
      See [camera checks](../../../blood/camera.md).

- [x] Source triggers, cue timing, logo mentions, phrase choices and face samples for cards. Spoken type
      batches repetitions, grouping, emphasis and measured line breaks. The chapter strip stays in Python.
- [x] Render windows, visible camera curves and camera keys on the layered cut. Resource checks and
      filter and export text stay in Python.

- [x] Sound effects in one placement pass per mix attempt. Music and ambience can use the library for
      crossfades, ducking, voice power and room tone. Python keeps the choice of tracks and the seeded draws.
- [x] Thumbnail preview measurements and candidate order, foreground edge colours, edge lighting,
      plate matching and blending the subject and text. Python keeps the layout, the judge and the rendered scores.
- [x] Tableau flight search against measured text at half-frame intervals. Python places the crowd and checks the scene.
- [x] Storyboard previews reuse matching units and layouts. Apply the existing speech trim batch to English proposals.
- [x] Reference colours in one batch. Frame edges, splits and the comparison against the finished edit use Python.
      See the [interface 27 measurements](../../../blood/scenes.md).
- [ ] Cut and retake planning
- [ ] Schemas and profiles

### 4. The core: stage graph, command line, local server and MCP server
Work starts once step 3 has moved the parts it calls. A project has to open in the release before and after the change.

## Gates
The gates do not hold up the writing of Blood code. They decide when it may run by default and when Python code may go:
the logic of step 3 becomes the default at gate A, the core of step 4 at gate B.

| Gate | Conditions |
| --- | --- |
| **A** | Step 2 runs by default on Linux and one other system. Three Blood upgrades in a row kept every limit. Blood no longer calls its Windows version experimental |
| **B** | Blood 1.0 or a written promise of compatibility. No warning about unsafe programs in its README. A tested Blood build for every system Rushes supports |

No Python version is deleted before gate B.

## What stays
FFmpeg, CTranslate2, ONNX Runtime, PyTorch, MediaPipe, OpenCV, the Svelte studio, the Tauri shell, pairing, uploads and
update signatures.

## What the profile showed
Measured on Linux with Rushes 0.4.7. The shares are processor time in Rushes' own Python and NumPy, as a part of the whole edit.

| Edit | Without a graphics card | With one |
| --- | ---: | ---: |
| 4K take, skin retouch | 19% | about 5% |
| 1080p interview with matte, skin and background blur | about 29% | about 15% |

The rest is FFmpeg, models and libraries that are compiled already. So moving all of the picture maths can make a whole edit about
1.2 to 1.4 times as fast without a card, and less with one. The matte comes first: it has no version for the graphics card, so
every computer gains. A ten-minute take has the same shape as a short one. The decisions in step 3 are about 1% of a run or less:
they move to have one language, not for speed.

The thumbnail picker's `hand_occluder` stays in Python. It only needs the area around the chin and neck. A one-pixel
border of zeros inside the frame keeps the same connected components as opening the mask over the whole picture.

## CPU picture timings

One thread on a busy Linux machine, median milliseconds per synthetic frame over five repeats, including the Python
call and copies. The skin box is a third of the frame width and half the height. The blur uses a soft-edged subject
and prepared 8-bit 4:2:0 backgrounds. The hand check compares the full frame with the Python crop. All other rows
compare `off` with `only`. Pixels, masks and counts matched exactly.

| Work | Python 1080p | New 1080p | Python 4K | New 4K |
| --- | ---: | ---: | ---: | ---: |
| Hand near the face | 54.16 | 9.88 | 177.54 | 27.67 |
| Render the skin change | 16.44 | 5.19 | 38.87 | 13.89 |
| Splice the change into YUV | 41.88 | 4.55 | 149.98 | 14.93 |
| Masked luma range | 51.09 | 5.69 | 114.44 | 14.20 |
| YUV composite including ranges | 201.93 | 36.56 | 535.35 | 128.35 |
| Count bad and clipped edge pixels | 129.47 | 14.82 | 329.90 | 62.59 |

### Colour conversion and background repair

Median CPU milliseconds per frame over five repeats on one thread on a busy Linux computer, including the Python
call and copies. Before is the Python on main. The other columns are the new Python and the optional library.
The frames are synthetic 8-bit 4:2:0, limited-range BT.709. Both proxy conversions use 960 × 540. The subject
is a soft-edged disc with radius one fifth of the width. The background agrees outside it and the soft band
needs repair. Pixels, masks, counts and decisions matched exactly.

| Work | Before 1080p | Off 1080p | Only 1080p | Before 4K | Off 4K | Only 4K |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Grow the hole | 50.80 | 14.70 | 1.50 | 278.83 | 75.89 | 7.62 |
| Check the frame, including the hole | 113.78 | 23.58 | 12.86 | 536.25 | 120.15 | 56.43 |
| RGB proxy to stored planes | 15.33 | 12.33 | 6.17 | 41.29 | 23.32 | 9.73 |
| Stored planes to RGB proxy | 14.34 | 9.98 | 6.15 | 15.75 | 14.20 | 5.27 |
| Luma area resize alone | 1.66 | 1.44 | 1.05 | 7.40 | 8.10 | 1.60 |
| Stored planes to full RGB | 37.25 | 36.35 | 5.65 | 211.16 | 148.45 | 32.93 |
| Repair unseen background | 129.28 | 43.73 | Same Python | 883.54 | 338.98 | Same Python |
| Unmix foreground alone | 2.79 | 0.95 | Same Python | 15.50 | 4.41 | Same Python |
| Subject luma range including unmixing | 27.69 | 25.35 | 4.22 | 70.13 | 54.78 | 10.53 |

The stage actually grows, checks and repairs at 960 × 540 for both inputs. At that size Python went from 12.41
to 3.76 ms for the hole, 22.93 to 4.62 ms for the check and 25.96 to 8.81 ms for repair. With the existing Blood
grow, the crop took the hole from 0.99 to 0.40 ms and the check including it from 15.96 to 1.90 ms.

OpenCV 5.1 used float32 `INTER_AREA` for luma and `INTER_LINEAR` for colour and expansion. Pillow uses mode F
with BOX and BILINEAR. Both give the exact mean of sixteen stored codes, even at 16 bits, so Blood handles
that case. A 2 × 2 trial took 0.57 ms against 0.62 ms in Python. It and all other ratios stay with the installed
backend. Rounding to an integer happens only at the destination, with ties to even.

For repair, using Blood's existing range filter per channel took 63.01 ms against 100.02 ms at 1080p and
384.96 against 514.34 ms at 4K after cropping. Python with OpenCV extrema for finite RGB and SciPy's Gaussian
on the verified region was faster. SciPy also handles the extrema without OpenCV or for non-finite data.
For unmixing, indexing the edge once avoided a full background conversion and a second copy of the luma.

### One whole edit

A 47 second interview at 1080p (1,403 frames) edited twice from nothing on the same Linux computer, with the small
`mediapipe` matte model and all the picture work on the CPU, one step at a time. With the large model on a graphics card
less of this work is left, so the gain is smaller. One run each, with other work going on, so read the times as
about right. The library was interface 13, before the colour conversion above.

| | Python | Blood |
| --- | ---: | ---: |
| Whole edit | 792 s | 663 s |
| Processor time of Rushes itself | 1,825 s | 1,317 s |
| Processor time of FFmpeg and other programs | 1,794 s | 1,813 s |
| The ported functions alone | 866 s | 214 s |
| Most memory in the main process | 3.1 GB | 2.8 GB |

The ported functions ran about four times as fast, and the edit took 16% less time. Words, captions, the edit list and
every sound sample were the same. So was every frame after skin retouching. Mattes differed by at most 1 level of 65,535.
In the blur that moved a few samples per frame across a threshold, by up to 16 of 255. The finished video is compressed
again, which spreads such a change: 700 frames were identical, the worst of the others has a PSNR of 53 dB, and half of them are above 60 dB.

### CPU picture reconstruction (V2)

The first 178 frames of the interview, 1920×1080 at 30000/1001, with `RUSHES_NATIVE=only`. This measures the
three CPU stage functions, including the dropout scan, face tracking and checks on the delivered pictures.
The multiclass matte ran at stride two with the standard edge. No optional edge search or refinement ran.
The profiler used process time, with one frame in flight and frame work run inline so it could see the workers.
FFmpeg ran separately. These seconds describe this piece only. The earlier 47 second edit used a different library.
The sample does not measure how its remaining 1,103 seconds were divided up.

| Process seconds | Before | Interface 19 |
| --- | ---: | ---: |
| Matte including scan | 30.48 | 36.05 |
| Skin | 18.95 | 20.20 |
| Blur | 28.05 | 31.37 |
| Total | 77.48 | 87.62 |

These runs give no evidence of an overall speedup. MediaPipe alone took 17.52 then 21.54 seconds.
Even the unchanged SciPy FFT calls rose from 2.23 to 3.36 seconds. Elapsed times were 107.68 and 122.27
seconds. Waiting on pipes or scheduling adds elapsed time without necessarily consuming processor time.

Adding self time in Rushes outside the native adapters to NumPy and explicit copies gives 28.83 then 24.94
seconds. The functions addressed here accounted for about 15.4 of the original 28.8 seconds,
attributing shared NumPy calls in proportion to time charged to their callers. This estimates coverage.
It includes the Python checks and leaves out models, external filters and native adapters. The adapters
took 9.87 then 15.30 seconds including the calls into Blood.

| Selected functions, seconds including callees | Before | Interface 19 |
| --- | ---: | ---: |
| Dropout windows `scan` | 0.57 | 0.46 |
| Dropout grid `sample` | 0.93 | 0.33 |
| Stride reconstruction `_pocket_share` | 0.57 | 0.14 |
| Pocket window `plan` including shot and colour decisions | 1.96 | 2.10 |
| Pocket window excluding `_shot` and `_decide` | 0.67 | 0.13 |
| Skin mask `_floor` | 0.35 | 0.05 |
| Skin preparation excluding `_retouch_deltas` | 0.82 | 0.13 |
| `composite_yuv` including edge correction, chroma resize and splice | 5.35 | 6.41 |
| Flicker `_pair_difference` | 2.82 | 1.50 |
| Delivered subject `_subject_changed` | 2.50 | 0.91 |

The component labels keep their time slices and only lose empty spatial borders. A label passes a minimum
threshold if none of its pixels fall below it. This removes a sort. Skin keeps the union of face boxes until tracking
resets, so the old mask can fade where the face used to be. The blur checks still use the original matte.
Python keeps the random draws, checks, colour and movement decisions, and the installed filters.

The next table alternates implementations on the same inputs. It gives median CPU milliseconds per frame
over five repeats, including packing and reading the output. The old native path already ran the range filters
and final composite in Blood. The new call also reads the camera and background luma codes directly and uses
the corrected alpha for the last range. The ten interview frames include the actual plate and blurred background.
The other frames have a synthetic soft circular edge on 8-bit 4:2:0 planes.

| Work | Python | Previous native path | Interface 19 |
| --- | ---: | ---: | ---: |
| Composite, interview at 1080p | 150.44 | 35.18 | 31.63 |
| Edge ranges, 320×180 | 2.60 | 1.02 | 0.69 |
| Edge ranges, 1080p | 89.00 | 22.03 | 18.13 |
| Edge ranges, 4K | 223.71 | 84.56 | 59.29 |
| Composite, 320×180 | 3.09 | 1.39 | 1.01 |
| Composite, 1080p | 120.20 | 33.58 | 29.14 |
| Composite, 4K | 359.95 | 115.71 | 89.65 |

Two Python changes on the same synthetic frames, with the existing kernels enabled in both versions.
The dropout grid is at most 640 pixels wide. The skin test uses a fixed 120 pixel face and the previous
mask, including subject multiplication and preparation of the retouch. A larger or moving face saves less.

| Work | 320×180 before / after | 1080p before / after | 4K before / after |
| --- | ---: | ---: | ---: |
| RGB grid, ms | 0.554 / 0.007 | 2.14 / 1.24 | 2.00 / 0.48 |
| Skin preparation, ms | 9.16 / 8.99 | 24.99 / 10.80 | 82.57 / 14.74 |

Every decoded alpha, skin and blur frame matched the previous native path byte for byte. The same two dropouts
were restored at frames 8 and 162 and the same patch settled at frame 20. Of 3,953,565 band pixels, 269 clipped.
No hard subject sample changed. The new call returned no refusals in 178 frames or in the 400 seeded edge cases.
The existing temporal matte kernel left 211 of 354 tile batches to Python in both runs.

## First results
One thread on a busy Core i9-11900K with Windows 11 and OpenCV installed. Made-up 1080p frames whose matte is full size,
so a real take can differ.

| Work | Python | Blood | Faster | Difference |
| --- | ---: | ---: | ---: | --- |
| Brightness, one frame | 9.6 ms | 1.9 ms | 5.1x | None |
| Smoothing over time, 64 tiles | 6.6 ms | 1.5 ms | 4.3x | Last bits |
| Guided filter's maps, one frame | 107 ms | 55 ms | 1.9x | None |
| All of `MattePost`, one frame | 313 ms | 183 ms | 1.7x | At most 1 level of 65,535 |
