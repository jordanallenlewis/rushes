# Blood kernels and engines

Parts of Rushes written in [Blood](https://github.com/anomalyco/blood), built as a C library that Python loads: array
maths and whole decisions: the automatic layout, the earned-value sections, the automatic Shorts windows, speech trims
and the grouping of English captions. The smaller time and word functions are written and compared, but no step calls
those: one call per word costs more than Python's answer.
Python keeps its own version of everything here, and is what runs unless you ask for the library. The decision is in
[ADR 0029](../docs/design/adr/0029-blood-behind-a-switch.md), the order of work in
[the plan](../docs/design/plans/blood.md).

Whole engines are separate programs in `engines/`. One exists: `qa_alpha/screen-blood`, described below.

## Build

You need exactly the Blood version in `BLOOD_VERSION` (`BLOOD_SHA256` has the hash of each download), Clang 16 or newer, and one of these systems: Linux x86-64,
Windows x86-64, or a Mac with Apple silicon and macOS 15. Blood calls its Windows version experimental.
Every change is built and compared with Python on all three.

```bash
blood/build.sh        # checks, tests, builds the library and prints its path
export RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"
export RUSHES_NATIVE=auto
uv run pytest -q tests/test_native.py tests/test_native_exact.py tests/test_native_v2.py tests/test_alpha.py tests/test_timeline.py tests/test_blood_engine.py tests/test_native_audio.py tests/test_native_retakes.py tests/test_native_planning.py tests/test_native_highlights.py tests/test_native_transcript.py tests/test_native_broll.py tests/test_native_edl.py tests/test_native_camera.py tests/test_native_recording.py tests/test_native_cards.py tests/test_native_render.py tests/test_native_music.py tests/test_native_thumbnails.py tests/test_native_tableau.py tests/test_native_storyboard.py tests/test_native_reference.py
```

On Windows, run the script in Git Bash, with the Visual Studio Build Tools and the Windows SDK installed. The library is
`librushes_kernels.dll`.

Some Clang versions build loops wrongly (23.1.5 is one). Blood warns about them, and `build.sh` then stops. Set `BLOOD_CC`
to another Clang.

| `RUSHES_NATIVE` | What runs |
| --- | --- |
| `off` (default) | Python |
| `auto` | The library, or Python when it does not load |
| `shadow` | Both. Python's answer is used and the largest difference is noted in `rushes.native.differences` |
| `only` | The library, or an error. For tests |

## Files

| File | What it holds |
| --- | --- |
| `kernels/matte.blood` | Brightness, and the matte's smoothing over time |
| `kernels/guide.blood` | Bilinear resizing of the guide for non-integer ratios |
| `kernels/guided.blood` | The guided filter's box averages and maps |
| `kernels/tiles.blood` | Matte tile bounds, constant fills, brightness and full-size guided maps |
| `kernels/finish.blood` | The matte at full size, its soft edge and the 16-bit step |
| `kernels/dropout.blood` | The subject and its two-pixel margin to exclude from the background |
| `kernels/median.blood` | The median over time, for the background without the subject |
| `kernels/grow.blood` | A mask grown by a round distance |
| `kernels/skin.blood` | Colour matrices, beard mask, dither, retouch layer and splice into the original YUV planes |
| `kernels/yuv.blood` | Stored YUV to RGB, quarter-size luma and the conversion and rounding around a background resize |
| `kernels/bokeh.blood` | Masked luma ranges, the soft edge of the YUV composite and counts of bad and clipped pixels |
| `kernels/warp.blood` | A layer moved with the face |
| `kernels/strands.blood` | Which thin strands the picture supports and the box holding the rest |
| `kernels/layout.blood` | Automatic layout, minimum screen overrun, reachable face times and pin retries |
| `kernels/layout_exact.blood` | Cue and spacing search within the work budget |
| `kernels/layout_coarse.blood` | Bucketed plans above the budget and their checks against the first two ranks |
| `kernels/fields.blood`, `kernels/masks.blood` | Reading fields of JSON arrays and sets of frame counts |
| `kernels/timeline.blood` | Clips on the output, take time to output time, and the words on them |
| `kernels/sentences.blood` | Words to sentences: full stops, long pauses, hesitations and the space between two words |
| `kernels/letters.blood` | Which characters are letters, spaces and marks, and their small form, as Python has them |
| `kernels/python.blood` | Rounding, `min`, `max` and `sum` as Python does them |
| `kernels/shorts.blood` | Automatic Shorts spans, scores and winning windows |
| `kernels/short_words.blood` | Openers, fillers, back-references and the slices of a title |
| `kernels/select.blood` | Earned-value sections, label counts and the take's drops |
| `kernels/masks.blood` | Keep vectors and the part of each vector later decisions can see |
| `kernels/stable.blood` | Descending order that keeps ties in input order |
| `kernels/reader.blood` | Required fields of positional JSON records |
| `kernels/words.blood` | Reading word rows, case and word lists supplied by Python |
| `kernels/example_words.blood` | Ordered word overlap and timing drift for example edits |
| `kernels/positions.blood` | Stable order by word position |
| `kernels/trims.blood`, `kernels/broken_words.blood` | Fillers, repeats, broken words and restarts for the cut |
| `kernels/caption_words.blood`, `kernels/captions.blood`, `kernels/caption_reading.blood` | Caption boundaries and reading time |
| `kernels/emphasis.blood` | Whole quantities that emphasis cards must keep together |
| `kernels/text.blood` | How text is handed back, and what a call returns |
| `kernels/edge.blood` | Correct the matte at a soft edge and find the foreground luma bounds |
| `kernels/*_tests.blood` | Blood's own tests |
| `kernels/abi.blood` | The functions Python calls |
| `engines/screen-blood/` | The program `rushes-engine-screen-blood`: which frames of a matte cannot fail the check for holes |
| `../src/rushes/native/__init__.py` | The loader, the switch and the fallback |
| `../src/rushes/native/exact.py` | The functions whose answers are the same as Python's |
| `../src/rushes/native/v2.py` | The typed planes and crops for the soft edge |
| `../tests/test_native.py` | Python and Blood compared, within a limit |
| `../tests/test_native_exact.py` | Python and Blood compared, to the last bit |
| `../tests/test_native_v2.py` | CPU picture decisions, masks, counts and pixel bits |
| `../tests/test_blood_engine.py` | The program and the Python engine compared |

## The engine `qa_alpha/screen-blood`

It gives the same answer as Python's `qa_alpha/screen`: the frames of a matte that need no closer look for holes. The
largest accepted difference is none, because the answer is a list of frame numbers. It has no dependencies, uses no
network and writes no files.

`blood/build.sh` puts it in `blood/dist`. Rushes finds it on `PATH`, and only when a taste lists it in `plugins.allow`.
No step of a run asks for it yet: the check for holes still calls Python's engine directly.

It reads the matte as 16-bit PGM frames, one after another in one file, because it does not decode video. FFmpeg makes
such a file from a stored matte:

```bash
ffmpeg -i matte.mkv -f image2pipe -c:v pgm -pix_fmt gray16be matte.pgm
```

A frame may have up to 16,384 pixels on a side and 67,108,864 in all, and a request up to 1 MiB. Anything else is
answered with `bad_input` or `protocol`.

## Text and JSON

A function that takes or gives text has this form in `abi.blood`, and Python calls it with `native.text(name, data)`:

```
pub fn c_name(json: [u8], mut out: [u8], mut need: u64) -> i32
```

Input and answer are UTF-8 bytes, JSON where they have structure. Python owns both buffers, so nothing has to be freed
across the border. Numbers cross as the shortest decimal that reads back as the same number.

| Returned | Meaning |
| --- | --- |
| 1 | Done. `need` is the length of the answer |
| 2 | `out` is too small and nothing was written. Python calls once more with `need` bytes |
| 3 | Python has to answer: a value the library does not take, or an input Python answers with an error |
| 4 | Done, and the answer is None (functions that give one number) |
| 0 | It stopped (a trap). Python answers, or with `only` it is an error |

Blood's Unicode is newer than any Python's. `kernels/letters.blood` names every character that came after Unicode 14
(Python 3.11), and text that has one is left to Python. A test compares all other characters, so an upgrade of Blood that
reads one of them otherwise fails there.

### Automatic layout

`layout_auto` takes the scored units in frame order. It returns segment boundaries and kinds, the pins still in force
and whether it dropped any. Python keeps the words, reasons, warnings and output files.

The exact search uses the system `pow` for the same scalar powers as NumPy. Above the work budget, NumPy can compute
an array's fourth powers slightly differently. The library checks a range around each fourth power before comparing
screen scores and storing the winner as a 32-bit float. If either choice is uncertain, it returns 3 for the whole
layout. The same applies outside its size limits, including 4,096 units, 4,000,000 frames and the separate limits
on the graph, masks and queued paths in `kernels/layout*.blood`.

### Sections and Shorts windows

`select_sections` takes up to 512 units per section (eight 64-bit words), a 16 MiB request, and up to a million
pair checks per section. Ticks, limits, penalties and absolute values can be at most 10¹². A retained layer can hold
400,000 labels and eight million evidence gaps in all. Beyond these bounds, or for an infeasible section, status 3
leaves the whole take to Python, which also supplies the constraint diagnostics.

`short_windows` takes automatic choices with model routing off. Python reads the EDL rows once. Blood uses the
pieces as heard, scores the spans and returns word ranges and title slices. Python keeps the original text, checks
the words and renders the clips. Requests over 16 MiB, times over a billion seconds in magnitude, more than 500,000
candidates or over 16 million code points across spans (counting four per word range) return status 3.

### Speech trims and captions

For speech trims and English captions, Python sends the word lists with each request. Non-ASCII words also carry
Python’s lower-case spelling and character properties. The library returns positions and decisions. Python uses the
original words to build trim records and caption chunks. With `only`, an eligible stage call that returns no answer
raises an error. QA and international captions still use Python.

For emphasis, Python sends the cleaned words, numeral matches and English word lists in one request.
`rushes_emphasis_quantities` returns the start, first number and exclusive end of every quantity.
Selection and review use those positions to keep signs and units with the right words. Requests over 16 MiB
return status 3.

### CPU picture reconstruction

With interface 19, `picture.bokeh.composite_yuv` sends the camera and background luma planes and a private
float32 matte to `rushes_edge_u8` or `rushes_edge_u16` in one call. The first pass can raise alpha from 0.5
upwards. The second uses the corrected matte to bound foreground luma, including at lower alpha. It returns
the bounds in row order for soft pixels only. Python keeps the original matte for checks and resizes the
corrected matte with the usual chroma filter before the existing composite.

The adapter checks plane types, sizes and code limits. The limit is 65,536 per side and 67,108,864 samples.
Invalid block sizes, crops or output lengths return 3. A refusal discards the private buffers. In `only`
it fails the composite. In `shadow` Python returns its own planes, clipping mask and matte.

### Decoded audio

Interface 20 takes typed sample buffers. Each call handles one complete pass between filters, measurements or
NumPy powers. The joins take the whole edit at once. Peak reduction uses the existing ten-second chunks after
SciPy resamples them, with the same padding and overlap. Files, click detection, room tone, spectral analysis,
loudness and quality checks stay in Python.

`kernels/joins.blood` assembles the voice. `kernels/envelopes.blood` computes gain curves and
`kernels/audio.blood` handles peaks, bed power and mixing. Import adapters with
`from ..native.audio import name` at the processing call. Shadow compares the dtype, shape and every bit of
each result, including float64 gain curves. A wrong buffer length, a step outside 1 to 1,000,000 samples
(4,000,000 after oversampling) or an unsupported detector returns no answer. See the
[measurements and limits](audio.md) and `tests/test_native_audio.py`.

### Retakes, planning and highlights

Interface 21 takes one document for sentence flags and one for script attempts. For the latter, Python passes the
decoded voice envelope as a contiguous float64 array alongside the JSON. Blood matches words with no popularity
filter, uses the trim detector on each attempt and returns positions, scores and choices. Python supplies editor
expression matches, applies model labels, formats the report and writes the file. Both documents have a 16 MiB
limit. Script matching also leaves more than 200,000 words, 8,192 lines, 4,096 tokens per line or words per sentence,
overlapping sentences, spaces within a word, or more than 500 million matching cells to Python.

Planning sends one document for the rules. Blood returns phrase positions and both scores for each sentence,
with and without a topic ending. A second call uses the checked proposal to update salience. The cut can search
for a cold open by score or phrase. Packaging can search the transcript for a fallback title. Python still checks
titles and claims, ranks the few title variants and writes the description. The compiled ranking and tag decisions
are tested separately.

For highlights, Python reads the media, prepares the signals and detects beats. Blood can choose shots, give
reasons for the finished edit, or try up to six lengths in one call on a beat grid. The score array travels
alongside the JSON. For the spacing penalty Python supplies NumPy logarithms. A missing value leaves the whole
grid to Python. Shots with picture signatures stay in Python because preparing the view comparisons costs more
than the search saves. Storyboard edges use a separate call, limited to CPython's small sets of frame changes.
The montage call uses the seeded draws from Python and returns tile and mark positions. Python checks the
sources and measures coverage. See [measurements and checks](decisions.md).

### Transcript and alignment

Interface 22 takes the words after sign recognition in one document. `transcript.blood` applies the proper-name
dictionary before calling `sentences.blood`. It returns spelling edits, spaces, sentence ends and time labels.
Python builds the records with their original types. Inputs over 16 MiB or 200,000 words go to Python.

`align.blood` and `ctc.blood` search all the windows of one recording in one call. Python supplies float64 log
probabilities, token IDs, frame evidence and recogniser times. It fits the remaining words around the accepted
frames and checks fillers. A broken word that needs a separate acoustic check, an uncertain score comparison or
a trellis over 32 million cells leaves the search to Python. The recogniser and quality checks always run outside
the library.

### B-roll, spoken dates and pages

The B-roll stage sends the whole edit once for placement, including the case with no inserts. Python supplies
word lists, token spellings, clip measurements and late voice times. Blood returns anchors, changes in order,
window and search choices. The stage builds the same records and reasons from those positions. A plan over
16 MiB, 100,000 words, 1,024 inserts or 5,000 matches goes back to Python.

After sampling the clips, a second call chooses moves for every focus track and page together. Python still
reads files, measures bars, renders pages and draws the overlays. The separate fit and fade batch and the
material seam batch were slower including packing, so the stage calls Python for those. Direct calls to the
Python planners and independent checks never select a kernel.

### Edit decisions

`speech_pieces` takes the kept words, trim spans and observations for a source-order English cut. The JSON travels
with a contiguous array of measured levels, one per 10 ms. Python measures clicks and faces at the proposed opening.
Blood checks the measurement window and returns source spans, sentence positions, trim changes, edge facts and join
reasons. Python builds the records, checks the proposal and retries a rejected cut. Reordered scripts, storyboards
and other languages use Python. A changed measurement window, more than 30,000 words, 2,048 trims, four million
levels or 16 MiB of JSON gives no proposal. Interface 23.

### Recording analysis and camera plans

Interface 24 takes one lag search per recording and one track and activity decision per role.
The grey damage scan and RGB light measurements take decoded arrays. Python handles
models, exact frame clocks, checks and curve fitting.
See [recording checks](recording.md) for the measurements and limits.

The moves stage sends the proposed curves, face boxes, screen views and cuts together.
Blood returns changes to the framing and the choices at each cut. Python checks the result
and supplies any cuts that need repair on the next pass. Automatic placement by gaze takes
the whole presenter track in one call per variant. A still take and score-only placements
stay in Python. See [camera checks](camera.md) for the frame comparisons and timings.

### Cards, spoken type and render planning

Interface 25 takes the words, edit and triggers together for source cards, graphics cues or logo mentions.
Python supplies spelling, dates and the source records. Blood returns positions, times and pauses. A separate
phrase search picks the first label per sentence. Python measures it and retries shorter labels as needed.
Face samples are selected together for the graphic windows or the speaker shots.

Spoken type drops repetitions before selection. For automatic scenes the next call scores whole sentences
and groups words between camera turns. Python measures the words and asks for line breaks across all scenes,
then repeats for scenes that need a common size. Picture masks, placement checks, manual changes, rejected
layouts and final glyphs stay in Python. See [measurements and checks](cards-render.md).

For composite renders a call returns window boundaries and active layer positions, leaving the thread
and memory limits in Python. After those splits another call selects the stretches of each camera curve
for the filter expressions. For layered exports one call samples moves across all clips. Python still
formats the filters and writes OTIO, XMEML and FCPXML.

### Sound and thumbnails

Interface 26 takes a whole pass of sound effects in one call. Python supplies the frame times and speech
measurements. Blood returns the event and word positions, timing and reasons for each omission. Fewer than
eight events stay in Python. A new pass after mixing can leave out sounds that would drown out a word.
The limit is 4,096 events, 200,000 words and 50 million event and word pairs.

For beds, the library can mix the three sections, smooth and interpolate a ducking curve, measure the voice
power and overlap the grains of room tone. Each operation takes the whole array. Python chooses the music,
draws the grain order, computes the gains and checks the sound.

For thumbnails, one call measures the grayscale previews and one orders the whole pool, including the
spares for relaxed face limits. Python measures incomplete batches and ranks fewer than 32 previews.
The limits are 500 million preview pixels, 200,000 candidates, a pool of 4,096 and 50 million candidate
and pool pairs. The cut-out can use all three blur scales in one pass over a narrow edge. Separate calls
shade the plate, apply the edge lights, adjust the subject colours, blend the subject onto its plate
and draw the cropped text layers together. The judge and
rendered-picture scores use Python. See the [interface 26 measurements and checks](music-thumbnails.md).

### Drawn scenes, storyboards and reference pictures

Interface 27 searches all flights of a tableau against the measured words in one call. Python supplies the camera,
cutout extents and independent NumPy draws, then reconstructs the chosen paths. The frame checker always uses
Python. See the [measurements and checks](scenes.md).

The storyboard maker reuses unchanged units and layouts while pictures arrive. English proposals can send
each recording to the existing speech trim call. Other languages and independent board reads use Python.

The reference reader sends all the 96 × 54 colour previews in one batch. OpenCV resizes them first.
The comparison against a finished video always reads the pictures in Python.

### Example comparisons

Interface 28 compares both word lists in one call. Python supplies lowercase NFC text and optional start and end
times. Blood finds the longest common subsequence, preferring complete times and then the smallest maximum drift
for repeated words. Identical spellings need only a single pass over the times. The 16 MiB request limit,
200,000 tokens per list, times beyond a million seconds, or more than 500 million cells after trimming unchanged
ends leave the comparison to Python. The counts and largest shift must agree exactly.

## New code starts here

New code that computes something goes into `blood/` from the start, as one whole block: one call with everything it needs, not
one library call per small function. In a real edit, `words_in_pieces` called once per word took 180 ms in Python and
1,415 ms through the library.

- Blood stays optional and off by default. A complete Python version stays beside it, with equal results. The next two
  sections say how to add both and compare them.
- This does not apply to models, FFmpeg, the web interface or `stages/qa.py`.
- A pull request with new computing code outside Blood says why in one line.

## Move a decision

Times, words, captions, layout, cuts and profiles have to come out the same as Python's, to the last bit.

1. Put the function in `kernels/`, its exported form in `abi.blood`, and raise `rushes_abi` and `ABI` together.
2. Add the call to `native/exact.py`. Return None for every input the library does not take, so Python's own answer or
   error comes out.
3. Measure it in a real edit, with the number of words each call really carries. A function that takes longer through the
   library stays in Python until its callers move. That is so for every function called once per instant or word. For one
   that is faster, keep the Python version as `_<name>_python` and choose with `exact.pick`.
4. Compare both by `repr` in `tests/test_native_exact.py`: empty, very long, fractions, NTSC rates and non-Latin text.
   Then break a rule in the Blood code and see a test fail.
5. Import as `from .native.exact import name`. These answers are Python's, so no cache key names the library, and any
   other import would put the loader in every step's key.

## Move another array function

For `MattePost`, the largest accepted difference in a 16-bit matte is 2 levels of 65,535.
Tile decisions, masks, counts and boxes must match byte for byte. The dropout background and strand
keep factors must match Python exactly, including the positions of any missing values.
Skin and background blur require identical pixels, masks and counts. For these calls `only` also rejects an input
the library cannot handle. For instance, a masked range containing both signs of zero needs Python to settle ties.

1. Measure first. Move a function only when its Python and NumPy time matters in a real run.
2. Write down the largest difference you accept before you port it. For a matte that is 2 levels of 65,535.
3. Put the maths in `kernels/`, the exported function in `abi.blood`, and raise `rushes_abi` and `ABI` together.
4. Keep the Python version under its own name and choose with `native.pick`.
5. Compare both in `tests/test_native.py`, on random input and on a clip.
6. Hand over only arrays that Rushes has decoded. Anything that reads a file belongs in a separate
   `rushes-engine-<id>` program ([ADR 0004](../docs/design/adr/0004-engine-ports-and-plugin-protocol.md)).
