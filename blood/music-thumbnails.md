# Interface 26 checks

Measured on a shared Linux CPU with Python 3.12.16, NumPy 2.5.5, SciPy 1.18.1 and Blood 0.0.28.
One process at a time, no GPU. The inputs exercise the in-memory phases. They do not measure a full edit.

## A. Music, ambience and effects

The sample take supplied the voice and word times. Repeat it on a 50 second grid for 120 and 1,800 seconds
(260 and 3,852 words). Use 16 kHz for the full-length buffers to stay within the memory budget, ten tagged
tracks of equal duration, seeded sample data, and one mixed picture event every 4.1 seconds at 30000/1001 fps.
The short sample test uses two seconds. The short placement test uses eight seconds and two events.

### Where A connects

- `audio/soundrun.py` in `plan_beds` and `_louder_place` enables the sample operations for the audio stage.
  Python selects tracks and licences, loads each distinct chosen track once and makes the report.
  `audio/soundscape.py` mixes up to three stereo runs in order, applies the duck and measures ambience.
  `audio/chain.py` prepares room tone, including the original random draws, and indexes block centres.
  `audiolab.py` searches the same open pause intervals.
- `stages/sfx.py` enables family placement in `_family_mix`. `audio/sfxfamily.py` keeps `arrange` callable.
  Each placement attempt includes all remaining events. If the mix rejects a sound a new pass can fill its place.
  The samples, reviewer mutes, repeated list steps and exclusions are checked separately.
  Small passes below eight events stay in Python. `_generated` narrows the pause search before provider calls.
- `blood/kernels/beds.blood`, `effects.blood`, their tests, `src/rushes/native/music.py` and
  `tests/test_native_music.py` belong to A. Take the `bed_*` and `sfx_*` exports and loader declarations together.
  The switch is off by default. Direct calls and the independent family check use Python.

### Python before changes

Milliseconds from the first phase survey. The catalogue, candidate, role and cap rows are medians of five.
Other rows are single observations to identify work, with overlapping subtotals.

| Decisions | 120 s | 1,800 s |
| --- | ---: | ---: |
| Music sections, catalogue scores and choice | 0.18 | 2.95 |
| Event candidates | 0.018 | 0.18 |
| Graphic roles | 0.086 | 2.15 |
| Ordinary event cap | 0.12 | 13.56 |
| Clear effects of speech, including peak measurement | 2.40 | 309.17 |
| Pause length for all proposed effects | 0.36 | 65.30 |
| Family placement | 3.99 | 1229.80 |
| Speech activity from words | 7.31 | 10803.39 |

| Samples | 120 s | 1,800 s |
| --- | ---: | ---: |
| Music including loudness, fades and duck | 220.13 | 2498.82 |
| Automatic ambience including speech activity | 266.93 | 16731.38 |
| Hold, lookahead and smoothing | 32.69 | 742.13 |
| Interpolation and power of ten | 22.91 | 345.16 |
| Voice loudness | 28.60 | 363.06 |
| Ambience voice levels | 43.78 | 266.46 |
| Room tone | 17.05 | 145.33 |
| Loop seam on one track | 1.00 | 1.06 |
| Loop expansion | 1.67 | 14.61 |
| Dip and measurement | 85.65 | 916.79 |
| Voice gain | 13.74 | 351.45 |
| Word stress | 4.57 | 102.48 |
| Family render and mix | 36.56 | 414.37 |
| Ordinary mix | 8.38 | 63.08 |

### Five-repeat medians

Milliseconds for Python and the library, including array preparation and output, or the complete placement
document and reconstructed plan. Timings vary with other work on the computer.

| Operation | Short Python | Short Blood | 120 s Python | 120 s Blood | 1,800 s Python | 1,800 s Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Duck with interpolation | 1.10 | 0.09 | 76.76 | 4.49 | 1290.25 | 84.01 |
| Voice moving mean square | 0.33 | 0.09 | 26.79 | 4.25 | 308.71 | 105.07 |
| Seeded room tone including donor selection | 0.35 | 0.27 | 24.05 | 19.11 | 341.81 | 209.92 |
| Stereo loop, gain and fades | 0.51 | 0.16 | 59.81 | 4.66 | 645.01 | 134.08 |
| Family arrangement | 0.059 | 0.096 | 1.20 | 0.63 | 22.37 | 8.04 |
| Word power at 16 kHz | 0.035 | 0.020 | 2.09 | 0.48 | 21.65 | 7.63 |
| Word power at 48 kHz | 0.060 | 0.029 | 3.04 | 0.82 | 35.80 | 11.81 |

The Python speech mask took 0.44 and 2.47 ms after testing just the edge blocks. Ordered event caps took
0.08 and 1.04 ms. Indexed clearance with one measurement per asset took 0.92 and 2.10 ms.
The dip and measurement took 4.69 and 20.50 ms after cropping. The remaining full buffer copy preserves the input.
The voice gain took 4.55 and 73.43 ms with the stereo mean simplified. The three dot products retain the
installed BLAS reduction order. Loudness filtering, spectral and convolution work, scalar logarithms, powers
and seeded noise remain in SciPy or NumPy. The family mixer reuses identical rendered sounds and measurements.
The ordinary mixer took 3.63 and 63.36 ms with cached measurements and an indexed overlap test.

A final five-repeat check on two cores timed the remaining work. Narrowing the proposed effects'
pause searches took 0.04 and 0.36 ms. The stress test after word power took 0.58 and 5.24 ms.
The family mix took 18.13 and 198.48 ms. This included sound synthesis (10.09 and 81.18 ms),
comparison with overlapping speech (3.60 and 66.72 ms), momentary loudness (1.58 and 7.79 ms)
and envelope measurements (0.62 and 6.70 ms). These include the seeded draws, filters, convolutions
and independent level comparisons. Copying the stereo input on its own cost 1.22 and 23.37 ms.

The stage uses `sfx_tops` to measure every word before deciding which onsets to protect. Peak power uses
the existing NumPy summation order in `statistics.blood`. The 48 kHz test used the same word times with a
repeated sample buffer. No drawings, audio assets or generated files are added to the repository.

### Sound checks

All 800 mixed family plans, the long muted list, 300 duck and moving power cases, 45 paired beds, and 180
word power cases require a native answer. No eligible case fell back. Separate refusal tests cover bad
shapes, truncated documents, invalid indices and nonfinite data. A comparison with the original source
also matched on the 800 plans and 100 mixed sample and ordinary effect fixtures. The stage test compares
the JSON bytes, rate and every float sample. The WAV PEAK chunk includes a wall-clock timestamp.

Changing the merge cutoff from fewer than three frames to at most three failed
`test_family_placement_preserves_each_ordered_field`. The restored rule passed. The mixed tests also
caught an omitted `more` field on a muted list step before the final run.

## U. Thumbnail selection and composition

The survey uses 120 and 1,800 seconds with one face observation per second, 2.5 words per second,
a scene change every 14 seconds and one nine-second piece every ten seconds. Gaps and sentence
tails produce 510 and 7,790 candidate times. The frame supplier cycles through 20 seeded RGB arrays
at 320 × 180. It does no decoding. The face pass takes 120 candidates for 24 choices and seeks three
usable portraits. The separate picture pass uses 12 and 180 edit windows. A thumbnail uses the
assembly fixture with a 1,600 × 1,000 matte, a 1,280 × 720 canvas and two lines of type. Canvas size
does not vary with take length. These are CPU measurements, not estimates of upload or model time.

### Where U connects

- The two calls to `pick_frame_scores` in `stages/thumbnails.py` enable the preview operations in
  `thumbs/pick.py`. A complete, uniformly sized batch crosses the array interface once as grayscale.
  Python supplies the original NumPy RGB conversion and scalar logarithms. Large reductions stay in
  Python when a probe finds that NumPy sums them in chunks. One ranking pass returns
  the positions of the initial choices and all spares. A hole or change of size leaves measurement in
  Python. The pool still takes all measured rows. Fewer than 32 rows stay in Python.
- The stage's `render_brief` call enables plate shading with up to two darkening regions, the edge lights,
  the subject's adjustment to the plate, the subject blend and a batch of up to 64 cropped text layers
  in `thumbs/compositor.py`. OpenCV, Pillow and the NumPy powers and transcendental functions
  between those operations stay in Python. Each exposure retry uses its own measured gain.
  The stage's cut-out path enables three-scale edge estimation from `thumbs/cutout.py` in
  `thumbs/decontam.py`. Python supplies SciPy's impulse response, identifies the interior and
  nearest donors and uses the result only on the soft boundary. The dense path and PyMatting remain available.
- The Python edits to `thumbs/assemble.py`, `thumbs/pictures.py`, the time searches in `thumbs/pick.py`
  and the activity and exclusion searches in `stages/thumbnails.py` apply with the switch off too.
  The candidate pool never changes the expression rules, the independent judge or the rendered scores.
- U owns `blood/kernels/foreground.blood`, `thumbnail_pool.blood`, `thumbnails.blood`,
  `thumbnails_tests.blood`, the float32 reduction in `statistics.blood`, `src/rushes/native/thumbnails.py`
  and `tests/test_native_thumbnails.py`. The exports and loader declarations start with `thumb_`.

### Python before changes

Milliseconds, one initial observation per take unless noted. Profiling the assembly and render includes
their file and drawing work. Individual lines within them overlap with totals.

| Decision or search | 120 s | 1,800 s |
| --- | ---: | ---: |
| Kept windows for activity and faces | 0.24 | 18.62 |
| Activity peaks | 0.26 | 16.03 |
| Presenter in the edit | 0.07 | 7.37 |
| Whole head | 0.05 | 0.59 |
| Pose | 0.17 | 1.20 |
| Pause times | 0.16 | 2.17 |
| Nearest face at every pause | 2.31 | 520.28 |
| Pause membership | 5.67 | 1626.13 |
| Slices and caps on prepared rows | 0.32 | 4.16 |
| Face search with frozen measurements, including nearest face | 32.77 | 715.54 |
| Distinct stage choices without extraction | 0.09 | 0.06 |
| Concept comparison | 0.008 | 0.006 |
| Picture sample times | 0.17 | 1.24 |
| Picture diversity including preview comparisons and hashes | 744.86 | 182.18 |
| Cover crop | 0.011 | 0.010 |
| Type layout including font measurements | 2.80 | 2.40 |

| Pixel operations | 120 s | 1,800 s |
| --- | ---: | ---: |
| All previews including pause tests and ranking | 135.12 | 3489.71 |
| Single 960 × 540 quality check, median of 12 | 3.47 | 1.13 |
| Face focus | 0.82 | 0.38 |
| Hand occluder | 3.78 | 2.01 |
| Expression from landmarks | 0.09 | 0.09 |
| Assemble, including PNG files | 55.60 | 47.00 |
| Matte bounding box and last row | 8.80 | 8.20 |
| Plate inset including Pillow | 14.20 | 13.30 |
| Complete render | 1034.52 | 946.93 |
| Subject including drawing and colour conversion | 731.80 | 632.40 |
| Plate match | 175.0 | 168.1 |
| Background blur for light wrap, OpenCV | 96.1 | 109.5 |
| Text layers including Pillow | 104.1 | 104.7 |
| Plate including OpenCV and Pillow | 72.8 | 117.5 |
| Subject blend | 10.2 | 7.3 |
| Foreground estimate and resize | 308.77 | 300.15 |
| Three scales of Gaussian filters | 193.7 | 205.6 |

Testing membership in the indexed edit windows took 0.03 and 0.73 ms. Searching the ordered times
brought peaks to 0.22 and 1.13 ms, presenter detection to 0.04 and 0.84 ms,
nearest face to 0.08 and 1.36 ms, and pause tests to 0.11 and 1.97 ms. One conversion per preview and one
comparison per neighbour pair brought the Python preselection to 80 and 1,157 ms. Face search with
memoized scores took 14.44 and 26.89 ms. The expression diversity part took 0.51–1.73 and 0.55–1.90 ms
on 120 rows with 35-value embeddings, including near-duplicates. The remaining search interleaves
measurement requests, Python record construction and NumPy feature calculations. Reusing the distance
to the selected pictures and hashing only compared views brought picture diversity to 7.84 and 7.06 ms,
of which 5.63 and 4.61 ms were outside Pillow. These searches remain in Python. Bounding the matte
now reduces the rows and columns once. Extending its last row already places the bottom at the frame edge.

### Five-repeat medians

Milliseconds, including input packing, allocation and output conversion. The image rows use 192 × 108,
1,280 × 720 and 2,560 × 1,440. Foreground estimates use 192 × 108, 720 × 450 and 1,200 × 720 with
481, 7,228 and 15,000 soft pixels. The preview rows use 8, 510 and 7,790 frames. Pool rows use
64, 510 and 7,790 candidates, with a limit of 120. No GPU or image I/O is included.

| Operation | Small Python | Small Blood | Normal Python | Normal Blood | Large Python | Large Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Grayscale packing and preview metrics | 2.06 | 0.92 | 86.03 | 46.16 | 1146.75 | 678.68 |
| Pool and spares | 0.609 | 0.095 | 3.39 | 0.48 | 101.88 | 5.38 |
| Three foreground scales | 18.39 | 8.13 | 205.84 | 60.32 | 485.14 | 80.49 |
| Edge lighting | 1.356 | 0.299 | 111.44 | 12.93 | 372.97 | 54.11 |
| Lab adjustment | 0.268 | 0.043 | 34.81 | 2.57 | 158.26 | 15.99 |
| Straight alpha blend | 0.130 | 0.039 | 15.91 | 4.60 | 32.73 | 9.25 |
| Plate colour and three masks | 0.237 | 0.049 | 18.24 | 2.19 | 82.87 | 14.09 |
| Crop and blend both text layers | 0.420 | 0.151 | 15.25 | 5.75 | 72.91 | 35.44 |

The last two rows were measured later with affinity to two cores. An in-place NumPy plate pass
already reduced the normal and large times from 18.55 and 89.28 ms. The complete preselection on
that run, including transcript, frame conversion and returned times, took 141.15 versus 122.97 ms
on the normal take and 2,232.99 versus 1,639.79 ms on the long take.

Eight-candidate ranking cost 0.073 ms in Python and 0.211 ms across the interface. An early dense
foreground trial with 28,669 soft pixels at 320 × 180 took 35.96 ms in Python and 47.18 ms in Blood.
The stage uses SciPy when at least a sixth of the boundary's bounding box is translucent. Sparse edges
keep the faster implementation. No unused trial kernel remains.

### Picture checks

No eligible randomized request fell back. The committed comparisons cover 800 pools, 210 batches of four
previews, 65 foreground fixtures and 250 combinations of colour adjustment, lighting, subject blending,
plate masks and overlapping glyphs.
The stage still sees the exact candidate times, original IDs and expression components. Tests cover similar
views, a change to the other framing, missing or differently sized frames, tied scores, overlapping words,
NTSC time bases, absent faces, multilingual type, impossible placements and wide, square and portrait canvases.
They check the ordered records and the whole brief, including the crop and layer instructions, then compare
every byte of the image and masks. A test forbids the independent judge and feed-size scorer from loading Blood.
The existing alpha path in cut-outs already uses the loader. The exact adapters are excluded from the stage key.

The additional comparison against the pre-change sources matched 240 picture selections with second
framings and read-back penalties, 180 pools including missing and unequal frames, 24 assembly results,
65 foregrounds and the pixels, masks and metrics of two complete renders. A separate trial of 600
mixed-size preview batches matched the float32 reductions. Reversing the motion tie-break in Blood
failed `test_thumbnail_pool_time_slices_groups_and_complete_order`. Restoring ascending motion passed.

The refusal tests deliberately ask for nine A refusals (eight in Blood and one in the adapter)
and ten U refusals (five in Blood and five in the adapter). They cover truncated inputs, out-of-range
requests, invalid shapes, nonfinite samples and duplicate or reversed positions. These counts exclude
the separate simulated missing library, wrong interface and trap checks. No compiler or library fault
was found. The compiler caught discarded results and incorrectly typed literals during development.
No other operating system, Python version or GPU was tested.

## Splitting the change

Apply A first. Its shared hunks are the interface number in `blood/kernels/abi.blood` and
`src/rushes/native/__init__.py`, the sound exports and signatures, `pick_arrays` in
`src/rushes/native/exact.py` and the music exclusion in `src/rushes/cache.py`. U uses the same
interface and array comparison and adds the thumbnail exports, signatures and cache exclusion.
In `.github/workflows/blood.yml` and `blood/README.md`, split the test list at
`test_native_music.py` and `test_native_thumbnails.py`. The audio paths and sound paragraphs are A,
the thumbnail paths and paragraph U. Split the two checked steps in `docs/design/plans/blood.md`
and the two sentences in `changelog.d/+blood-music.added.md` in the same order.
This report has one section per block.

## Commands and outcomes

The following use the provided test interpreter, `src` on `PYTHONPATH`, a writable temporary directory,
a virtual memory limit of 3,900,000 KiB, one math thread and the library from this tree.
Test cases also set their own mode to exercise the switch. The thumbnail stage runs used two CPU
cores to bound worker allocation. Optional external Tesseract was off the test path for the final
stage run. FFmpeg and ffprobe were available.

```bash
nice -n 10 bash blood/build.sh
# 0 lint findings
# A after word power: passed=105 failed=0 skipped=0 refused=0
# engine: passed=8 failed=0 skipped=0 refused=0
export RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"
export RUSHES_NATIVE=only
nice -n 10 python -m pytest -q tests/test_native_music.py -k family_placement
# With the deliberately wrong merge: 1 failed, 5 deselected in 0.21s
nice -n 10 python -m pytest -q tests/test_native_music.py tests/test_sfx_family.py tests/test_soundscape.py tests/test_film_sound.py tests/test_sfx_content.py tests/test_sound_stage.py -x
# 202 passed in 154.97s (0:02:34)
nice -n 10 python -m pytest -q tests/test_native_music.py tests/test_sfx_family.py -k 'native_music or under_the_words or under_words or stressed or voice_alone' -x
# After word power: 17 passed, 71 deselected in 7.03s
nice -n 10 python -m pytest -q tests/test_native_thumbnails.py -k pool_time_slices -x
# With the deliberately wrong motion tie-break: 1 failed, 5 deselected in 0.45s
nice -n 10 python -m pytest -q tests/test_native_thumbnails.py -x
# After restoring the rule: 6 passed in 3.89s
```

Earlier diagnostic runs used these commands. The initial music invocation needed a writable
temporary directory. The next two runs identified the PEAK timestamp. The first picture fixture
had an identical preview that correctly ranked below a different one. The cache assertion initially
included the existing alpha loader. The revised tests exercise the intended framing and the two
exact-module exclusions separately.

```bash
nice -n 10 python -m pytest -q tests/test_native_music.py -x
# Initial temporary directory error: 1 error in 0.19s
# With a writable temporary directory: 1 failed, 3 passed in 4.70s
nice -n 10 python -m pytest -q tests/test_native_music.py -k 'stage_bytes or rejections or errors' -vv
# 1 failed, 2 passed, 3 deselected in 4.06s
nice -n 10 python -m pytest -q tests/test_native_thumbnails.py -x
# After adding stage checks: 1 failed, 7 passed in 5.73s
nice -n 10 python -m pytest -q tests/test_native_thumbnails.py -k 'similar or independent or rejected or errors' -x
# 1 failed, 1 passed, 7 deselected in 6.80s
thumbs="tests/test_thumbs.py tests/test_thumbs_assemble.py tests/test_thumbs_compositor.py tests/test_thumbs_parallel.py tests/test_thumbs_speed.py tests/test_thumbs_pictures.py tests/test_thumbs_without_face.py tests/test_thumbs_fewer.py tests/test_thumbs_hair_edge.py"
nice -n 10 python -m pytest -q $thumbs -m 'not budget' -x
# Interrupted during the first full stage test. Exit 130.
nice -n 10 taskset -c 0,1 python -m pytest -q $thumbs -m 'not budget' -x -o faulthandler_timeout=60
# Optional Tesseract triggered the outside-reader check at teardown.
# 3 passed, 2 skipped, 1 deselected, 1 error in 16.88s
```

One existing test expected an “other edge” notice. The shape detector in `thumbs/burned.py`
found text in the FFmpeg test pattern, so the words went beside the face. This happened with
and without RapidOCR. The same test failed after loading the seven unmodified thumbnail
modules from `HEAD` in memory. All three output JPEGs had identical SHA-256 hashes across
the three runs. The detector and the assertion are unchanged. The temporary loader and
restricted path below were local diagnostics. `PY` is the absolute path to the test interpreter.

```bash
nice -n 10 taskset -c 0,1 env PATH="$PWD/_eval/ci-bin" "$PY" -m pytest -q tests/test_native_thumbnails.py $thumbs -m 'not budget' -x -o faulthandler_timeout=75
# 1 failed, 151 passed, 6 skipped, 1 deselected in 465.18s (0:07:45)
nice -n 10 taskset -c 0,1 env PATH="$PWD/_eval/ci-bin" "$PY" _eval/base_test.py -q tests/test_thumbs_without_face.py::test_words_hard_to_read_on_one_edge_take_the_other_edge_of_the_same_portrait
# 1 failed in 37.59s
```

Final checks after restoring the two rules and adding the plate and text passes used the same
library for both blocks. The combined stage run simulates an installation without optional OCR.

```bash
nice -n 10 bash blood/build.sh
# ok: 0 lint findings
# ok listed=0 picked=111 executed=4 passed=111 failed=0 skipped=0 refused=0 cached=107
# ok listed=0 picked=8 executed=0 passed=8 failed=0 skipped=0 refused=0 cached=8
nice -n 10 taskset -c 0,1 env PATH="$PWD/_eval/ci-bin" "$PY" -c 'import sys,pytest; sys.modules["rapidocr"]=None; sys.exit(pytest.main())' -q tests/test_native_music.py tests/test_native_thumbnails.py $thumbs -m 'not budget' -o faulthandler_timeout=120
# 2 failed, 227 passed, 6 skipped, 1 deselected in 444.77s (0:07:24)
nice -n 10 taskset -c 0,1 "$PY" -m pytest -q tests/test_native_music.py tests/test_native_thumbnails.py
# 19 passed in 10.83s
```

The second failure above was in a simulated decoder crash. The restricted path lacked the
`false` executable used by the test. After restoring it, both crash cases passed along with
the cache check and the burned-in text detector's own tests.

```bash
nice -n 10 taskset -c 0,1 env PATH="$PWD/_eval/ci-bin" "$PY" -c 'import sys,pytest; sys.modules["rapidocr"]=None; sys.exit(pytest.main())' -q tests/test_thumbs_fewer.py::test_private_text_stays_out_when_the_computer_drops_decoders tests/test_native_exact.py::test_no_key_names_the_exact_functions tests/test_thumbs_burned.py::test_a_row_of_characters_is_text_and_a_pattern_is_not
# 6 passed in 8.31s
```

The original uv command could not lock the read-only shared cache. Ruff ran in the supplied
environment, first directly and then through uv using a local cache and skipping synchronization.

```bash
nice -n 10 ruff check src tests
# All checks passed!
nice -n 10 ruff format --check src tests
# 1312 files already formatted
export UV_NO_SYNC=1 UV_CACHE_DIR="$PWD/_eval/uvcache"
nice -n 10 uv run -q --only-group dev ruff check src tests
# All checks passed!
nice -n 10 uv run -q --only-group dev ruff format --check src tests
# 1312 files already formatted
nice -n 10 env PYTHONPATH=src "$PY" scripts/docs_check.py
# docs check passed
nice -n 10 scripts/scrub_check.sh
# note: gitleaks not installed locally; CI runs it
# scrub check passed (3034 files)
git diff --check
# exit 0, no output
```
