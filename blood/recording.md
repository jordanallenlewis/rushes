# Recording checks for interface 24

## CPU profile before changes

Linux, one process at a time, no GPU, Python 3.12 and NumPy 2.5.5. The only offline interview
in the worktree is a 6.5 second excerpt. These are 60 second H.264 encodes of that NASA
[interview](../examples/example-interview/MANIFEST.md), repeated at 30 fps and scaled to each size.
They exercise the decoders at both sizes. The scene detail and repetition do not represent
a continuous minute of native 4K footage. No footage is included with the change.

CPU milliseconds, one run per size on a shared machine. The driver timed the production functions
with the process CPU clock and charged child CPU separately to FFmpeg and FFprobe. It used
960 pixel, 5 Hz proxies, default 32 × 180 damage frames, 160 pixel light samples and the
same decoded sound on both sides of the sync search. Model figures include their wrappers.
The six jaw windows are 12 seconds each and overlap. They are a separate pass over the same files.

| Work | 1080p | 2160p |
| --- | ---: | ---: |
| FFmpeg source decode, resize and proxy outputs | 9147 | 26932 |
| FFmpeg proxy reads for face, grey, light | 3702 | 3294 |
| FFmpeg static exposure reads | 3475 | 12170 |
| FFmpeg sound and file probes including picture start | 368 | 510 |
| FFmpeg and probe for jaw windows | 32131 | 79546 |
| YuNet detection | 8066 | 7482 |
| Jaw model including feeding frames | 33221 | 33610 |
| SciPy FFT convolution | 37.8 | 40.5 |
| SciPy maximum filter | 1.4 | 2.4 |
| Read and downsample sound | 11.3 | 14.1 |
| Other cross-correlation work | 18.1 | 20.1 |
| RMS envelope and lag including NumPy FFT | 16.6 | 17.9 |
| Damage excluding SciPy | 113 | 205 |
| Frame differences and cuts | 35 | 23 |
| Face track, coverage and activity | 27 | 28 |
| Light samples including structure and setup identification | 399 | 331 |
| Static exposure including pipe handling | 96 | 84 |
| Exposure plan | 5.6 | 3.2 |

## Decisions and measurements

Python slices the contiguous lag window and partitions one rank, reduces groups of three audio
frames with the original sample boundaries, shares channel maxima, reuses the previous grey
buffer and avoids building coarse pictures before a damage candidate. A screen zoom retry
reuses edge, component and integral maps. OCR, face observations, FFTs, scene refinement,
rational frame grids, device and file choices, HDR conversion and rendering stay in Python.

The lag search takes all filtered windows at once. A first maximum wins even on silence.
For the damage scan an upper median of 32 integers exceeds 14 exactly when at least 16 of
them exceed 14. A candidate still has to pass all of Python's original tests. Proxy light uses
bounded batches of 128 frames. The library computes float32 luma, shared clipping histograms
and the eight brightest-channel percentiles. Python still measures the face and surroundings,
identifies fixed setups and revisits missed detections. The role document combines scene
cuts, known joins, activity and windowed face selection. Python computes coverage and jitter.

## Five-repeat comparisons

Median process CPU milliseconds including packing, calling and unpacking on the same shared CPU.
Sizes are small, normal and large in that order. Each cell gives Python / Blood. The input was
the decoded recording above, repeated or shortened, except for generated labels, normalized
window signals, seeded differences and a second light trace with a step every 50 samples.

| Operation and sizes | Small | Normal | Large |
| --- | ---: | ---: | ---: |
| Audio labels, 1 / 3 / 100 streams | 0.008 / 0.023 | 0.018 / 0.022 | 0.460 / 0.192 |
| Sync, 1 / 6 / 300 windows of 360 | 0.144 / 0.033 | 0.964 / 0.072 | 46.06 / 3.31 |
| Damage, 12 / 1,800 / 36,000 frames | 0.26 / 0.06 | 73.55 / 6.98 | 1121 / 144 |
| Grey stream, 5 / 300 / 6,000 samples | 0.39 / 0.34 | 17.86 / 20.49 | 365 / 437 |
| Faces, cuts and activity, 6 / 300 / 6,000 samples | 0.70 / 0.10 | 33.29 / 1.98 | 590 / 23.61 |
| Light measurements, 4 / 300 / 3,000 samples | 2.09 / 1.23 | 155.55 / 86.00 | 1849 / 1079 |
| Light plan, 6 / 300 / 8,192 samples | 0.63 / 0.40 | 9.16 / 8.40 | 136 / 126 |
| Light plan with steps, same sizes | 0.47 / 0.42 | 13.65 / 7.59 | 288 / 291 |

We removed the unused audio label and grey stream calls, both slower on normal takes,
and the compiled light plan, which saved too little time to justify a second implementation.
No configuration or artifact version changes.

The lag reduction uses statistics.total on at most 8,192 samples per window.
The role document takes up to a million differences and 100 million window pairs. An ambiguous
two-axis face distance at the BLAS rounding boundary returns 3. A damage scan takes at most
two million frames. Missing values, bad dimensions and data outside the supported domain
are left to Python. Explicitly malformed inputs are tested separately.

The final role comparison used the same Python function as the stage, with one scene search.
The activity totals reproduce NumPy bincount in sample order. Sync uses NumPy's float64
pairwise sum with eight lanes, blocks up to 128 entries, and the same multiple-of-eight
split above 128. Peak ties stay in lag order. The face and context medians use the mean
of the middle two for even counts. The RGB histograms locate the two order statistics and
use NumPy's linear percentile from the nearer end. Python keeps the model calls, including
face tracking observations and jaw motion, separate from those reductions.

## Checks

With PYTHONPATH=src, RUSHES_NATIVE_LIB pointing at the worktree build, RUSHES_NATIVE=only
unless a test selects another mode, and one worker, the following checks ran with nice -n 10.
The test temporary directory was inside the worktree after the shared pytest directory refused writes.

- bash blood/build.sh passed 107 kernel and 8 engine tests. Changing the wide-edge test
  from >= 16 to > 16 in an earlier run gave one failure at recording_tests.blood:9.
  The restored rule passed.
- python -m pytest -q tests/test_{native_recording,ingest_tracks,analyze,sync_probe,damage,exposure,exposure_match,screen_reframe,canvas,sdr}.py
  -m 'not slow and not e2e and not budget and not smoke' gave 595 passed, 3 deselected, 2 errors.
  The two needs_toy_model fixtures could not create a loopback socket. Approval for the separate
  retry of those tests was rejected.
- pytest -q tests/test_native_recording.py tests/test_screen_reframe.py
  tests/test_analyze.py::test_analyze_with_fake_face_engine
  tests/test_exposure_match.py::test_an_interview_whose_light_changes_matches_across_the_cut
  gave 30 passed in the original run, including unchanged artifact bytes. Counting final statuses
  at native._done gave 646 role, 205 damage, 13 RGB and 5 lag successes.
  No supported case declined. Deliberate invalid requests returned 3 twice each for role and lag.
  Each simulated trap returned 0 twice.
