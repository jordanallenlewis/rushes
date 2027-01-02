# Card and render planning on interface 25

These are CPU measurements of the decision code on Linux with CPython 3.12 and Blood 0.0.28.
Each number is the median of five calls in milliseconds. The inputs are synthetic takes at 30000/1001 fps.
A take has a ten-second piece followed by half a second cut out, two sentences per piece, face observations
at 5 Hz and an overlay roughly every 45 seconds. The two-minute and thirty-minute takes have 282 and
4,230 words. The long one has 180 pieces, ten source triggers, 40 overlay windows and 20 chapters.
One sentence in three is selected for type. The scene test reuses measured advances by spelling and level
and a seeded 160 by 90 backdrop with a blocked area. It includes the Python placement retries.
These are separate runs on a shared machine. Several phases use the same words or timings, so adding
the rows would count some work twice.

## G. Cards, overlays, spoken type and chapter strips

### Python before the change

| Phase | 2 min | 30 min |
| --- | ---: | ---: |
| Faces under overlays | 2.37 | 3626.50 |
| Automatic type scenes with line trials | 309.48 | 3559.58 |
| Source card plan | 5.38 | 353.85 |
| Shots with median faces | 1.09 | 246.59 |
| Subscription pauses including word timing | 0.96 | 135.06 |
| Playback words | 1.37 | 90.27 |
| All trigger mentions in playback | 0.22 | 84.06 |
| Grouping and emphasis | 5.37 | 75.35 |
| Section phrase search including timing | 1.05 | 52.15 |
| Remove repeated openings before selection | 2.29 | 44.99 |
| Emphasis within grouping | 0.52 | 11.64 |
| Logo mentions on prepared words | 0.48 | 11.40 |
| First phrase choices on prepared words | 0.37 | 5.26 |

Small decisions that still run in Python follow. The new timing and phrase batches also supply sentence
starts and term counts when those batches run.

| Phase | 2 min | 30 min |
| --- | ---: | ---: |
| Words within the selected phrase windows | 0.020 | 4.994 |
| Term counts alone | 0.195 | 4.37 |
| Sentence starts alone | 0.015 | 4.30 |
| Stat card number changes | 0.018 | 3.62 |
| Form scenes from shots | 0.038 | 3.29 |
| Anchor and caption clearance | 0.028 | 0.571 |
| Credit needs and placement | 0.016 | 0.551 |
| Chapter spans and label positions | 0.012 | 0.441 |
| End screen placement | 0.098 | 0.092 |
| Logo margins | 0.0014 | 0.0013 |

### Paired measurements

Python and Blood columns include the Python work on each path. The Blood column includes preparing
the request, the library call, reading the reply and rebuilding the result.

| Phase | 10 s Python | Blood | 2 min Python | Blood | 30 min Python | Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Faces for all overlay windows | 0.047 | 0.090 | 1.85 | 0.33 | 4960.23 | 23.32 |
| Automatic scene plans | 23.44 | 14.83 | 203.32 | 77.82 | 2484.35 | 1192.32 |
| Source cards | 0.163 | 0.186 | 2.43 | 0.98 | 174.64 | 15.21 |
| Shots including face medians | 0.199 | 0.252 | 1.29 | 1.19 | 156.33 | 32.66 |
| Playback, cue mentions and pauses | 0.101 | 0.086 | 1.41 | 0.799 | 169.47 | 9.93 |
| Playback and logo mentions | 0.170 | 0.167 | 1.51 | 1.19 | 73.49 | 21.41 |
| First phrase choices | 0.219 | 0.069 | 0.61 | 0.23 | 8.43 | 3.51 |
| Repeated openings | 0.444 | 0.190 | 3.79 | 0.861 | 46.35 | 9.84 |
| Group breaks and emphasis | 0.337 | 0.160 | 2.39 | 0.99 | 39.53 | 14.92 |
| Emphasis alone | 0.073 | 0.051 | 0.486 | 0.213 | 7.27 | 2.19 |

The short cases include some losses to call overhead. The selection criterion uses the long take.
The reference phrase search tries one label per section when every first choice fits. The library
scores all the sentences together so the next choice is ready if a window is taken.

### G files and boundaries

- `blood/kernels/abi.blood` and `src/rushes/native/__init__.py` set the interface and register
  `card_words`, `card_phrases`, `face_windows`, `type_words` and `type_layout`.
  `blood/kernels/package.blood` allows the system logarithm for the line cost.
- `timeline.blood` shares the piece reader and word landing positions with the existing timeline code.
  `shorts.blood` uses that reader. The change to `phrases.blood` allows the one-word retry.
- Under `blood/kernels/`, `card_words.blood`, `card_phrases.blood`, `face_windows.blood`, `type_words.blood`,
  `type_weights.blood`, `type_layout.blood` and the corresponding tests belong to G.
  The grouping test covers sentence emphasis. `src/rushes/native/cards.py` packs these calls and
  `src/rushes/cache.py` excludes that module from the keys.
- Under `src/rushes/`, `stages/cards.py` selects the source plan. The optional positions in `cards.py`
  feed the original URL, scheduling and review rules. Python still supplies the date and handles missing
  images, permissions, fetching and browser work.
- `stages/graphics.py` selects the playback and phrase batches for cards and the mention batch for logos.
  `logos.py` accepts token positions and still checks spelling, capitalization and collisions.
  Face selection runs per set of windows. Camera transforms and checks after shortening a cue use Python.
- `stages/spokentype.py` selects repetitions before choosing sentences, observations for shots and
  grouping across all automatic scenes. The line search sees every candidate split and room at once.
  A common measured size can require a second call. Python keeps backdrop masks, the search for clear
  space that depends on the preceding placement, font measurement, glyph checks, manual and rejected
  layouts and rendering. Direct reference functions and QA do not select the library.
- `tests/test_native_cards.py` and its workflow paths and test command, the cards paragraph in
  `blood/README.md`, the cards checklist item in `docs/design/plans/blood.md` and
  `changelog.d/+blood-cards.added.md` accompany G.

## F. Render windows, camera filters and layered export

The same take lengths have 1, 12 and 180 cut pieces. The long input has 100 mixed B-roll and graphic
overlays, including overlaps and smooth fades, 201 composite windows, 380 source runs and 90 moves.
The planner gets four threads, a 3 GB allowance, a 0.7 second keyframe gap and the measured cost
constants for the leaner decoder. The test uses no hardware decoder. Each move lasts 3.6 seconds.
The in-memory export includes missing audio assets. File reads, audio probes and FFmpeg are outside
the times.

### Python before the change

| Phase | 2 min | 30 min |
| --- | ---: | ---: |
| Layer model including move keys | 0.834 | 18.70 |
| Camera keys on master clips | 0.515 | 16.82 |
| Window plan including resource decisions | 0.203 | 6.15 |
| Camera descriptions for the base runs | 0.568 | 5.90 |
| Resource decisions alone | 0.147 | 3.88 |
| Fast-path video graph | 0.572 | 3.81 |
| Base source intersections alone | 0.043 | 3.52 |
| Aside framing | 0.264 | 2.33 |
| Source filters including holds | 0.232 | 2.31 |
| Decoder limit alone | 0.029 | 1.63 |
| Overlay fades | 0.097 | 0.79 |
| Overlay boundaries alone | 0.032 | 0.69 |
| Cut clips | 0.058 | 0.55 |
| Subtitle escaping and output timestamps | 0.034 | 0.31 |
| Overlay clips and lanes | 0.034 | 0.28 |
| Sound effects | 0.005 | 0.036 |
| Watermark | 0.008 | 0.004 |
| OTIO serialization | 2.22 | 26.09 |
| XMEML serialization | 0.40 | 4.05 |
| FCPXML serialization | 0.65 | 10.98 |

The combined window phase passes the threshold. The compiled part covers the active sets, intro gap and
decoder splits together. Python still measures available resources, estimates memory per part and chooses
the worker count. The camera call selects source intersections and visible curves after all splits. Python
formats the numeric terms, paths and filter text, including the branches that extend beyond a run.
The smaller independent operations stay in Python. The inventory leaves final file serialization there too.

### Paired measurements at the callers

| Phase | 10 s Python | Blood | 2 min Python | Blood | 30 min Python | Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Window boundaries and decoder limit | 0.029 | 0.030 | 0.163 | 0.071 | 9.33 | 0.49 |
| Window plan with resource decisions | 0.066 | 0.065 | 0.356 | 0.314 | 16.98 | 9.80 |
| Camera expressions | 0.196 | 0.086 | 0.706 | 0.478 | 12.34 | 4.58 |
| Camera keys | 0.102 | 0.075 | 0.794 | 0.321 | 39.13 | 5.16 |
| Complete layer model | 0.205 | 0.523 | 1.509 | 0.700 | 44.06 | 8.49 |

The camera comparison gives Python the input runs the compositor already has. The compiled time includes
preparing their spans and retrieving each finished expression. Neither block had a slower library phase
on the thirty-minute input. No trial kernel was left disconnected.

### F files and boundaries

- `blood/kernels/nle.blood` samples moves, resolves clips in master time and adds rest keys.
  `render_windows.blood` splits the edit and resolves the camera intervals per run. Their
  `_tests.blood` files are F tests.
- F adds the `nle_keys`, `render_windows` and `camera_runs` exports in `blood/kernels/abi.blood`,
  the matching text entries in `src/rushes/native/__init__.py`, and `cos` in `blood/kernels/package.blood`.
  The interface number 25 and the positional JSON helper in `src/rushes/native/exact.py` serve both
  blocks. Keep those two hunks with whichever block lands first.
- Under `src/rushes/`, `native/render.py` is the adapter and `cache.py` excludes it.
  In `stages/render.py`, `window_path` uses `_edit_windows` before measuring resources and
  `_camera_filters` after the final split. `render/compose.py` reads those descriptions for each run.
  `render/camera.py` formats the visible stretches with the same corner, branch and filter syntax.
  In `nle.py`, `write_layered` and `export_zip` opt into the sampled keys through `build`.
  Direct `build`, `move_filter`, `sample` and `split_windows` keep the reference paths.
- `tests/test_native_render.py` and its paths and test command in `.github/workflows/blood.yml`
  and `blood/README.md` belong to F, as do the render paragraph in that README, the render checklist
  item in `docs/design/plans/blood.md` and the second line of the single changelog fragment.

## Exactness and limits

- G used 300 mixed-sentence takes for sources, cues, logos and phrase choices, 120 face and shot cases,
  140 measured type cases and 20 further scenes across four rates. These exercise Unicode, source and URL
  order, a fixed leap-day date, absent pictures, repeated speech, copied pieces, competing anchors,
  ties, small frames, blocked regions and layout retries. The cue comparison includes UTF-8 JSON.
- F used 300 window and camera cases and 180 layered models. It compares all three encoded formats for
  each model, including track order, missing audio, escaped names and caption text. A separate test
  compares actual compositor filter files before invoking FFmpeg. The rendered edit and the independent
  NLE reader are outside those byte comparisons.
- The supported randomized cases had zero refusals in either block. The G limits test counts nine
  intentional status 3 replies and one nonfinite time rejected while packing. F has six intentional
  status 3 replies. The missing-library, wrong-interface, injected failure and shadow tests are separate.
  Inputs beyond the checked size, work, frame or layout limits use Python in automatic mode.
  Only mode raises on an unsupported request. The default remains off.
- G changed the required pause from 0.35 to 0.70 seconds. A half-second gap failed the playback test.
  F changed quadratic ease-in to linear. At frame 4 the test saw scale 1.11765 instead of 1.02768.
  Both changes were restored before the final build. No compiler or standard-library fault was identified.
- These checks cover the supplied Linux interpreter. Other Python versions, operating systems and
  math libraries were not exercised. The existing picture engines already depend on the array loader
  in these stages. The tests check that neither exact adapter enters their cache keys.

## Commands and results

Here `python` is the supplied test interpreter, with `PYTHONPATH=src`, one BLAS and OpenMP thread,
no visible GPU, a worktree-local pytest temporary directory and
`RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"`. The tests switch modes explicitly.
The commands below group reruns of the same selection. The build runs Blood checks, lint and tests
for the kernels and the screen engine.

```text
nice -n 10 bash blood/build.sh
ok: 0 lint findings
ok listed=0 picked=110 executed=4 passed=110 failed=0 skipped=0 refused=0 cached=106
ok listed=0 picked=8 executed=0 passed=8 failed=0 skipped=0 refused=0 cached=8

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_cards.py
12 errors in 0.35s (default pytest temporary directory unavailable)
12 passed in 3.63s (worktree-local temporary directory)
12 passed in 3.83s (pause restored, emphasis included)

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_cards.py::test_card_sources_mentions_and_phrases_in_playback_order
1 failed in 0.10s (deliberate pause mutation)

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_cards.py \
  tests/test_graphics.py \
  tests/test_graphics_phrase.py \
  tests/test_graphics_trim.py \
  tests/test_chapterstrip.py \
  tests/test_bigtype_words.py \
  tests/test_spokentype_stage.py \
  tests/test_logos.py \
  tests/test_cards.py::test_card_timing_is_three_to_six_seconds_and_sentence_bounded \
  tests/test_cards.py::test_missing_playwright_skips_with_exact_notice \
  tests/test_cards.py::test_source_caption_prefers_local_html_metadata \
  tests/test_credit_everywhere.py::test_many_credits_fit_what_youtube_takes \
  -m "not budget and not e2e and not smoke"
6 failed, 366 passed, 1 deselected in 312.80s (0:05:12)

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_cards.py \
  tests/test_spokentype_stage.py::test_key_takes_the_most_telling_third \
  tests/test_native_planning.py \
  tests/test_native_exact.py::test_words_are_pythons \
  tests/test_native_exact.py::test_short_windows_all_spans_and_winners \
  tests/test_native_exact.py::test_no_key_names_the_exact_functions
1 failed, 28 passed in 22.13s (cache assertion included the existing picture loader)
29 passed in 16.25s (checks the two exact adapters)

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_render.py::test_layered_move_keys_and_all_writer_bytes
1 failed in 0.55s (deliberate ease-in mutation)

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_render.py
8 passed in 15.12s (ease-in restored)

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_nle_export.py \
  tests/test_render_windows.py::test_windows_partition_runtime \
  tests/test_render_windows.py::test_limit_runs_keeps_partition \
  tests/test_render_windows.py::test_ntsc_overlay_survives_last_frame_of_multi_piece_window \
  tests/test_render_windows.py::test_a_dissolve_shows_every_frame_once_at_its_own_time \
  tests/test_render_timing.py::test_master_time_is_edl_output_time[intro] \
  tests/test_render_timing.py::test_last_picture_held_while_the_sound_runs_past_the_video[windows] \
  tests/test_render_several.py::test_the_memory_limit_of_the_run_is_kept \
  tests/test_render_several.py::test_a_large_camera_beside_a_small_screen_counts_by_its_own_size \
  tests/test_render_several.py::test_a_filter_that_remembers_pictures_keeps_its_window_whole \
  tests/test_render_several.py::test_a_recording_with_few_keyframes_is_split_less
37 passed, 1 skipped in 59.23s

RUSHES_NATIVE=only nice -n 10 python -m pytest -q \
  tests/test_native_cards.py \
  tests/test_native_render.py \
  tests/test_graphics.py::test_subscribe_template_renders_and_registers_for_caption_avoidance \
  tests/test_graphics.py::test_quote_card_renders_and_registers_like_any_card \
  tests/test_graphics_phrase.py::test_the_stage_draws_a_phrase_card_clear_of_the_face_and_the_gate_passes \
  tests/test_logos.py::test_two_names_at_once_and_an_earlier_card_stand_apart \
  tests/test_cards.py::test_missing_playwright_skips_with_exact_notice \
  tests/test_spokentype_stage.py::test_key_takes_the_most_telling_third \
  tests/test_spokentype_stage.py::test_words_come_on_time
32 passed in 50.68s

```

The broad G run found one incompatible keyword on a direct Python call. The corrected call to
`spoken(ctx)` passed in both subsequent runs. Five other cases stopped at the socket creation in
`closed_proxy` in `src/rushes/closed.py`. The sandbox denied that socket and the request for an
outside-sandbox rerun was rejected before execution. These five remain unverified.

- `test_hyperframes_env_disables_telemetry`
- `test_hyperframes_lower_third_golden`
- `test_graphics_on_without_hyperframes_is_a_loud_notice_not_silence`
- `test_night_landscape_uses_the_spoken_timing`
- `test_hyperframes_settled_phrase_card_equals_the_static_render_pixel_for_pixel`

The NLE skip is the optional OpenTimelineIO reader. The byte comparisons use the project writers.
During development the build caught a missing logarithm declaration in the package allowlist,
a missing numeric type, a fixed-size vector declaration and a camera test expectation that dropped
an expression branch beyond the end of a run. The corrected build above includes that branch.

The following commands use the supplied development environment for Ruff and a writable local cache.
The first lint runs reported two findings per block. The final runs after the corrections are shown here.

```text
nice -n 10 uv run -q --only-group dev ruff format src tests
6 files reformatted, 1306 files left unchanged
nice -n 10 uv run -q --only-group dev ruff check src tests
All checks passed!
nice -n 10 uv run -q --only-group dev ruff format --check src tests
1312 files already formatted
PYTHONPATH=src nice -n 10 python scripts/docs_check.py
docs check passed
nice -n 10 scripts/scrub_check.sh
note: gitleaks not installed locally; CI runs it
scrub check passed (3041 files)
git diff --check
exit 0
```
