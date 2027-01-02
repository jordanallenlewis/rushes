# Camera checks for interface 24

## What crosses the boundary

The moves stage passes one proposed path to the library at a time. Its inputs are the edit's
frame and time intervals, proposed moves and explicit keyframes, measured face boxes, screen
views, review restrictions, covered intervals, headroom-limited scales and style limits.
The answer gives positions and changes to moves, uncertain close-ups, per-cut scale steps,
face jumps, cuts that must stay clean, candidate morph and soft dissolve lengths, and changes
in screen framing. Python builds the records and uses the original words and reasons.
Only the differential tests request the three coordinates at every frame.

The planner drops static holds, carries the previous crop through a short shot, tests
alternative eases and clamps the path in the same order as Python. When a step might be
too large, Python runs the original gates. A second proposal carries the observed cut
indices. A repair may follow a move across a source card. The stage can also propose again
when a close-up lost its step or a reviewer vetoed a renamed move. QA always uses Python.

This moves the final framing pass. Python still generates proposals from salience, prosody,
the flow budget and review requests. It keeps the initial cover and screen target searches,
measurements of pose, hands and text, approval and veto handling, the final dissolve budget
and all checks. Python now reuses the measured piece faces, looks at only the two or three
frames needed to test a small step and shares the final steps with the dissolve passes.

Automatic presenter placement uses the observed times and yaw as binary64 pairs alongside
one group document per variant. Overlapping source spans count each face once. A missing
face preserves the previous side. A hidden group still updates gaze. Score-only placement,
consistent placement, explicit pins and paths with no proposed camera or screen moves stay
on Python. The static presenter crop is needed before measuring occlusion, so it also stays
in Python.

## Numerical checks

The path sampler and smoother use no NumPy reductions. The reference interpolates scalar
scale and reciprocal width separately, clamps the crop rectangle and adds half the width
back to each origin. The smoother keeps successive differences, their largest absolute
values, the largest absolute second differences and both monotonicity flags in frame order.
The maximum of the three jitter ratios passes exactly when all three pass. The same is true
of the rate limit. The smoothness test on the proposed path never replaces the independent
Python check. The tests compare all three arrays as unsigned 64-bit words, including the sign
of zero, and check the record types, ordering and float spellings recursively.

The presenter uses NumPy's float64 median. For an even window, it adds the two central
values before dividing by two. The raw value is compared by float.hex against NumPy
before rendering the two-decimal reason. The camera's piece face box uses Python's upper
middle element instead.

A compiled power with a literal exponent produced the multiplication result in an ease-out.
A minimal numerical example is below. The difference appeared with Blood 0.0.28 and the
local C toolchain. The responsible optimization pass was not isolated.

```python
u = 23 / 238
x = 1.0 - u
assert 1.0 - x**2 == 0.1839382811948308
assert 1.0 - x*x == 0.1839382811948309
```

With the extern declaration in `kernels/layout.blood`, the expression
`1.0 - rushes_kernels.layout.Math.power(1.0 - u, 2.0)` gave the second value in the library.
The sampler takes the exponent from the checked ease code at runtime, keeping the system
pow call. The regression checks frame 323 of a segment starting at 300 and ending before 539.

## Five-repeat comparisons

Median process CPU milliseconds, Python / Blood, including packing and reconstruction.
The full planner includes proposal selection, the numeric pass, any repairs and report
construction. Linux CPU, Python 3.12.16, NumPy 2.5.5 and Blood 0.0.28. No GPU.
Path tests use five-second pieces at 30 fps. The isolated pass uses a 1.00 to 1.05
ease-in-out on each piece. The complete plan uses the energetic style with flow, one
scored sentence per piece and five face observations per second. Presenter groups are
three seconds long with 15 observations each and alternating busyness.

| Operation and sizes | Small | Normal | Large |
| --- | ---: | ---: | ---: |
| Framing, 1 / 12 / 350 pieces | 0.124 / 0.021 | 2.01 / 0.122 | 75.25 / 4.93 |
| Framing with minimum step 0.12 | 0.147 / 0.020 | 7.97 / 0.560 | 557 / 13.09 |
| No proposed movement | 0.003 / 0.022 | 0.074 / 0.060 | 3.73 / 1.85 |
| Full planner, 1 / 12 / 180 pieces | 0.703 / 0.351 | 13.16 / 5.62 | 580 / 145 |
| Gaze, 1 / 20 / 500 groups | 0.018 / 0.021 | 1.22 / 0.101 | 736 / 11.33 |
| Consistent, same sizes | 0.003 / 0.015 | 0.042 / 0.087 | 0.62 / 2.63 |
| No track, same sizes | 0.001 / 0.014 | 0.014 / 0.039 | 0.36 / 0.79 |

The compiled branches for consistent placement and placement without a track were removed
because the stage already uses Python for both.

An earlier set of five measured 0.033 / 0.039 ms for 12 pieces with no moves.
The ordering reversed on the final run. With no reliable saving, the stage skips that call.
The earlier full planner medians were 10.04 / 5.19 ms at 12 pieces. Timings on the
shared CPU varied, particularly on the large inputs.

## Separating the changes

Both blocks share the interface number in `kernels/abi.blood:5` and
`src/rushes/native/__init__.py:81`. Keep the relevant module exclusion in
`src/rushes/cache.py:58`, test command and paths in `.github/workflows/blood.yml:51`
and `blood/README.md:23`, paragraphs under `blood/README.md:179`, steps in
`docs/design/plans/blood.md:91` and matching sentence in `changelog.d/+blood-camera.added.md`.
All kernel paths below are under `blood/kernels`. Python paths start at `src/rushes`.

- **V** owns exports 460–481 of `abi.blood`, the lag and role names and
  two array signatures in `native/__init__.py`. It adds `analysis.blood`, `recording.blood`,
  their Blood tests, the median in `statistics.blood` and its test.
  It owns `native/recording.py`, `tests/test_native_recording.py`, `blood/recording.md`
  and every change to `damage.py`, `exposure.py`, `exposure_match.py`, `scene_cuts.py`,
  `screen.py`, `sync_probe.py`, `stages/ingest.py` and `stages/analyze.py`.
- **M** owns the presenter and camera exports from `abi.blood:482`, the two matching
  registrations in `native/__init__.py`, the cos declaration in `layout.blood` and its
  permission in `package.blood`. It adds `motion.blood`, `camera.blood`, `presenter.blood`,
  `camera_tests.blood` and `presenter_tests.blood`. It reuses V's median.
  It owns `native/camera.py`, `tests/test_native_camera.py`, this report, the stage switch
  and screen handling at `stages/moves.py:1236`, and the switch and four calls in
  `stages/camoverlay.py:231`. In `picture/moves.py` it owns the planner arguments and
  handoff at 291 and 696, re-entry and cut records through 953, softening at 1377,
  the Python framing reference and sparse sampling from 1618, and morph lengths at 1974.

## Bounds and verification

The framing adapter accepts at most 10,000 pieces, 20 million output frames, 100,000
moves and 100,000 screen views. The kernel checks the frame grid, finite inputs, easing
codes, positive lengths, indices, one million path segments, 100 million possible
piece and segment comparisons and a separate 50 million repair-search budget.
The trace used by tests stops at 100,000 frames. The presenter takes at most 100,000
groups, a million samples and a million spans, with a 200 million sample and span
comparison budget. Both kernels reject documents over 64 MiB. Invalid rows and out-of-range
requests leave the entire decision to Python. No partial prefix is used.

Commands ran one at a time with nice -n 10, Python on the source tree, the worktree
library and RUSHES_NATIVE=only unless the test switches modes. Counts come from recording
the name and final status at native._done while running the same pytest arguments.

- `bash blood/build.sh` initially rejected a test's service declaration, then the missing
  cos entry in the package. After fixing both, the build passed 110 kernel and 8 engine
  tests. After the removals, the build passed 107 kernel and 8 engine tests with three
  large-copy advisories for the fixed-size curve, shot and move records.
- `cd blood/kernels && blood test` with the left-gaze boundary changed from <= to <
  gave 109 passed, 1 failed at `presenter_tests.blood:4`. Restoring the inclusive comparison
  brought the build back to 110 passed.
- `python -m pytest -q tests/test_native_camera.py -x --tb=short` first exposed a missing
  review key in the synthetic fixture, then the single-bit power difference, each with
  1 failed. After correction, 9 passed. The added screen test initially gave 9 passed,
  1 failed because a dissolve already covered every cut in its fixture. Disabling those
  dissolves for the test gave 11 passed. With the raw median and artifact checks it gave
  13 passed. There were 323 path and 350 placement successes, two deliberate refusals
  per operation and two simulated traps per operation. No supported input fell back.
- A local comparison of 400 fixed-seed edits from `tests/test_moves_beside_card.py`
  matched all 400 plans against the original `picture/moves.py` from the starting revision.
  A separate sampler comparison covered 417 proposals including repairs. The checked-in
  tests compare each frame of 180 random paths and the proposals from 110 random edits.

For the movement suite and the final combined check the following lists show the exact
pytest selections. The earlier movement run gave 306 passed. The final combined run
gave 341 passed in 89.59 seconds.

```bash
movement=(tests/test_{native_camera,moves,moves_stage,moves_flow,camoverlay,moves_one_pass,moves_no_small_steps,moves_beside_card,moves_close_up,moves_covers,moves_pose,moves_smooth_rule,moves_region,moves_prosody}.py)
recording=(tests/test_native_recording.py tests/test_screen_reframe.py
           tests/test_analyze.py::test_analyze_with_fake_face_engine
           tests/test_exposure_match.py::test_an_interview_whose_light_changes_matches_across_the_cut)
marks='not slow and not e2e and not budget and not smoke'
python -m pytest -q "${movement[@]}" -m "$marks"
python -m pytest -q "${recording[@]}" tests/test_native_exact.py::test_no_key_names_the_exact_functions "${movement[@]}" -m "$marks"
```

The combined run recorded 343 successful path calls and 354 successful presenter calls.
The recording counts were the same as in [the recording checks](recording.md). All
status 3 results were intentional invalid requests, two per document operation.
All status 0 results were simulated traps. No supported input declined.
The tests also exercised missing and wrong libraries, both Python-only score policies,
the independent gate, one-call counts and identical stage artifacts in all four modes.

The development environment used its existing Ruff installation with a writable local
cache. The final repository checks were as follows.

| Command | Result |
| --- | --- |
| `uv run -q --only-group dev ruff check src tests` | All checks passed! |
| `uv run -q --only-group dev ruff format --check src tests` | 1312 files already formatted |
| `PYTHONPATH=src python scripts/docs_check.py` | docs check passed |
| `bash scripts/scrub_check.sh` | scrub check passed (3038 files), gitleaks unavailable locally |
| `git diff --check` | exit 0, no output |
