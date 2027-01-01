# Interface 21 decision checks

Linux CPU, Python 3.12.16, NumPy 2.5.5 and Blood 0.0.28. No GPU or model service was used. The numbers below are
median milliseconds over five calls on the same inputs, including Python packing, the call and unpacking. They
measure decision time on a shared computer. They exclude file access, decoding and model time.

## Which changes go together

The three blocks share the interface number in `kernels/abi.blood` and `src/rushes/native/__init__.py`.
For each block take its named exports and matching registrations, its adapter exclusion in `src/rushes/cache.py`,
its paths and test name in `.github/workflows/blood.yml`, and its lines in `README.md` here, the Blood plan and
`changelog.d/+blood-plan.added.md`. The tests share `tests/native_decisions.py`. Kernel filenames below are
relative to `blood/kernels`. The switch stays off by default. The reference functions, model calls, validators,
file handling and text formatting stay in Python.

### R

- `retake_flags` and `script_attempts` in `src/rushes/stages/retakes.py`, in `retakes` and `pick_takes`.
  `src/rushes/native/retakes.py`, `tests/test_native_retakes.py`, `retakes.blood`, `script_takes.blood`,
  `sequence.blood` and its tests. The `candidates` extraction in `trims.blood` shares the existing detector.
- Shared additions with tests in `words.blood` (normalised words), `text.blood` (binary64 output),
  `statistics.blood` (NumPy percentile and summation), and the optional contiguous samples argument of
  `native.text`. The script takes float64 voice levels, bounded to 16 million samples and magnitude one million.
- The sentence flags precede model labels. Script decisions follow them. Configured regex matches, preparation
  of the line words, spelling, explanations and table formatting stay in Python. Blood returns the selected
  takes, runner-ups and flag actions. The first validly named line edit takes precedence even if its time misses.

The test recording was repeated 1, 8 and 32 times with the same repeated script, best mode and a seeded float64
envelope (seed 21). Repeated script lines exercise ties. At 120 and 480 sentences, computing just the
whole-sentence similarity table in Python cost more than the complete native search. This excludes the cost
of serializing the table or testing split points. The library therefore reproduces `SequenceMatcher` with
`autojunk=False`, including the first matching position on each side of a tie.

| R | 15 sentences | 120 | 480 |
| --- | ---: | ---: | ---: |
| Flags, Python / Blood | 0.0766 / 0.0826 | 0.6263 / 0.3366 | 1.5151 / 0.7463 |
| Script, Python / Blood | 8.5428 / 0.7935 | 126.3091 / 4.9762 | 894.2925 / 23.3083 |
| Python table alone | 0.4563 | 21.2446 | 433.5132 |

The approved inputs in the differential loops had 0 declines in 501 flag calls and 302 script calls.
Three deliberate unsupported cases returned no answer. Changing the longest-match update from `>` to `>=`
made the tie test fail at `sequence_tests.blood` with `0 != 2`. The original comparison was restored.

### P

- `plan_rules` and `plan_proposal` in `src/rushes/stages/plan.py`, `checked_picks` in `salience.py`,
  `opening` in the cold-open part of `stages/cut.py` with the manual check in `cold_open.py`, and
  `package_phrase` in `stages/package.py`. The `package_copy` export has no production caller.
- `src/rushes/native/planning.py`, `tests/test_native_planning.py`, `phrases.blood`, `planning.blood`,
  `planning_tests.blood`, `opening.blood` and `packaging.blood`. The numeric comparison in `stable.blood`
  and its test are shared.
- Python supplies regex matches, clause and token boundaries and original spelling. It validates the proposal,
  including support for names and claims, and repairs unsafe titles. It retains the first-pass result on rejection.
  With accepted chapters, the second call selects the corresponding topic endings and applies checked scores.
  Python keeps manual id and disabled openings and checks named lines against the actual edit.

| P, Python / Blood | Small | Normal | Very large |
| --- | ---: | ---: | ---: |
| Rules | 2.0323 / 0.8567 | 60.2402 / 2.9190 | 507.9219 / 30.0075 |
| Accepted salience | 0.3972 / 0.0343 | 3.0921 / 0.1146 | 36.0710 / 3.1532 |
| Transcript title | 1.6165 / 0.2990 | 15.7734 / 1.1489 | 162.6447 / 36.1857 |
| Auto opening | 0.1616 / 0.1374 | 2.4911 / 0.8641 | 38.5299 / 14.7292 |
| Phrase search, absent | 0.0925 / 0.1073 | 1.5353 / 0.9713 | 25.1820 / 14.5671 |
| Phrase search, early | 0.0356 / 0.0317 | 0.7213 / 0.4082 | 11.3350 / 6.4305 |
| Copy, 1 / 6 / 150 titles up to 45 characters | 0.0071 / 0.0199 | 0.0281 / 0.0321 | 0.7621 / 0.5167 |

The six planning sentences and nine opening lines from the tests were repeated 1, 20 and 200 times.
The accepted pass starts with the rules result already available. At six titles up to 67 characters the copy
times were 0.0414 / 0.0328, but one title on a normal transcript took 0.0049 / 0.0131. Ranking titles, selecting
the lead and limiting tags therefore stay in Python. Description formatting and credits stay there too.
Changing the unlisted score cap from 0.4 to 0.5 failed the proposal test in `planning_tests.blood`, then was restored.

The planning loops used 360 documents each for rules, checked proposals and title phrases, and 250 each for
scored openings, requested phrases and copy. No decline in those 1,830 calls. Five truncated records and two
unsupported inputs were rejected on purpose. Stage tests compare the bytes with a model disabled, a rejected
proposal and an accepted proposal supplied in process.

### H

- `src/rushes/stages/cut.py` has separate hunks for `HighlightChoice.shots`, `HighlightChoice.reasons`,
  the reference loop `_beat_attempts_python` and its switch in `beat_cuts`, and the `board_beats` switch.
  The later `lift_cold_open` hunk belongs to P. The H exports are `highlight_shots`, `highlight_reasons`,
  `beat_edits`, `board_beats` and `montage_plan`. The last one runs inside `src/rushes/montage.py:plan`.
  Its other hunks separate the raster measurement, the coverage report and `_layout_python`.
- `src/rushes/native/highlights.py`, `tests/test_native_highlights.py`, `highlights.blood`, `reasons.blood`,
  `beat_edits.blood`, `nudge.blood`, `montage.blood`, `highlights_tests.blood` and `montage_tests.blood`.
  H adds quarter-second interpolation to R's `statistics.blood` and uses its float64 reduction, with tests
  for both blocks in `statistics_tests.blood`.
- Python measures motion, sound and speech and prepares the weighted score once. Blood searches this array
  and ranks signals for the reasons after the edges move. Python supplies the scalar NumPy logarithms for
  intermediate pull strengths. An unlisted retry strength in that range declines the entire grid. Python
  keeps beat detection, audio and video decoding, the final blocked-interval check, diagnostic wording,
  the independent QA gate, seeded random generation, file checks and mask rasterisation and coverage.
- NumPy view comparisons are needed for the exact picture penalty. Preparing them for every possible shot
  costs more than the Python search. The picture implementation is tested directly and left disconnected
  for both shots and beat fitting. Shots with view signatures and their reasons use Python throughout.

| H, Python / Blood | Small | Normal | Very large |
| --- | ---: | ---: | ---: |
| Shots | 0.1761 / 0.0333 | 1.2555 / 0.1893 | 6.3908 / 1.8429 |
| All attempts | 0.5278 / 0.0504 | 4.9612 / 0.7293 | 16.5167 / 1.9457 |
| Finished shot reasons | 0.1281 / 0.0469 | 0.5223 / 0.3001 | 4.2490 / 3.0187 |
| Shots with views | 0.2918 / 1.5871 | 1.7334 / 6.6466 | 4.4579 / 28.3220 |
| Attempts with views | 0.8165 / 1.3337 | 4.0946 / 4.4559 | 10.4960 / 30.2152 |
| Storyboard | 0.0416 / 0.0388 | 5.7418 / 0.2605 | 512.1404 / 16.9741 |
| Montage | 0.0326 / 0.0597 | 0.2579 / 0.1141 | 61.1660 / 24.9270 |

Seed 2112. The shot searches had 48, 960 and 12,000 quarter-second steps with 4, 30 and 60 second targets.
The picture searches had 48, 240 and 800 steps with 12 values per view. Beats were half a second apart.
The storyboard had 3, 30 and 120 silent parts. Montage used 4, 64 and 4,096 tiles with 3, 12 and 60 sources
respectively, a protected top band and a seeded generator. Small flag and montage calls sometimes cost more.
The normal sizes determined the switches. Timings varied with other work on the computer.

Reducing the join margin to one frame broke the two-frame test with `3 != 2` scenes. The margin was restored.
A separate 1,000-recording sweep found NumPy scalars at blocked edges. Blood now records which bounds came
from step indices and applies NumPy rounding to them. Python restores the scalar types. The repeated sweep
had no differences. The tests include that case, silent and equal scores, near joins, missed beats, NTSC rates,
and three grids where all six attempts fail. The board calculation declines before a fifth distinct frame change
would resize CPython's set. Score arrays are bounded to one million steps and view tables to 4,096 steps.

## Checks

Commands below use Bash with the worktree as the current directory, `py` set to the test environment's Python,
Blood 0.0.28 on PATH and BLAS, OpenMP and Rayon limited to one thread. The final combined run counts the
status passed to `native._done` before calling the original handler. The same tests can be run without the
counter with the following commands.

```bash
export PYTHONPATH=src RUSHES_NATIVE=only RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 RAYON_NUM_THREADS=1 CUDA_VISIBLE_DEVICES=""
check_decisions() {
    nice -n 10 "$py" -m pytest -q --tb=short --basetemp="$PWD/blood/dist/test-work" "$@"
}
R=(tests/test_{native_retakes,retakes_split,script_takes,cut,keep_speech}.py
   tests/test_skills_kept.py::test_retakes_in_parts
   tests/test_skills_kept.py::test_retakes_stop_keeps_only_rules
   tests/test_style_determinism.py::test_retakes_without_a_model_record_no_model_labels)
P=(tests/test_{native_planning,salience,phrases,cold_open,copytext,no_ai}.py
   tests/test_plan_package_text.py::{test_rules_topic_and_chapters_are_phrases,test_rules_chapter_title_never_a_keyword_bag,test_no_phrase_gives_empty_topic,test_fallback_title_never_a_label,test_chapters_start_at_topic_shifts_not_every_n_seconds,test_chapter_rules_hold_for_any_spacing,test_plan_checks_chapter_gaps_on_the_compressed_output_timeline})
H=(tests/test_{native_highlights,highlights,on_beat,beats,montage,storyboard_beat}.py)
shared=(tests/test_native_exact.py::{test_no_key_names_the_exact_functions,test_trim_candidates_match_every_field,test_random_trim_candidates,test_only_cut_uses_compiled_trims,test_trim_document_bounds_and_retry}
        tests/test_native.py::{test_a_library_that_does_not_load,test_only_the_steps_that_use_it_carry_the_loader})
p_filter='not merges_model_salience and not master_plays'
h_filter='not audio_stages_bed and not clip_ends and not rushes_montage_builds'
```

- `nice -n 10 bash blood/build.sh` passed after each block. Kernel and screen counts progressed through
  91 + 8, 94 + 8, 98 + 8, 99 + 8 and 100 + 8. The last two builds had 100 and 8 passes with zero lint findings.
- `check_decisions tests/test_{native_retakes,retakes_split,script_takes,cut,keep_speech,skills_kept,style_determinism}.py`
  had 153 setup errors before moving the pytest temporary directory into the worktree. With that directory,
  the result was `1 failed, 151 passed, 2 errors`. Two local fake servers could not bind a socket. Approval
  to rerun the socket tests outside the sandbox failed. A separate package test triggered the external-reader
  audit for Tesseract. The focused tests use in-process proposals and avoid a sample render.
- `check_decisions "${R[@]}"` gave `70 passed in 18.04s`.
- `check_decisions tests/test_native_planning.py` first gave `2 failed, 6 passed`. An integer zero and
  an unsupported-input fixture needed correction. `check_decisions "${P[@]}" -k "$p_filter"` first gave
  `4 failed, 114 passed, 2 deselected`. After correcting punctuation handling and a test edit fixture,
  the same command gave `118 passed, 2 deselected in 17.56s`.
- `check_decisions tests/test_native_highlights.py` gave `4 passed in 1.86s` on the initial loops.
  `check_decisions "${H[@]}" -k "$h_filter"` gave `124 passed, 3 deselected in 44.53s`.
  `check_decisions tests/test_native_highlights.py -k 'uneven_shots or numpy_step'` gave
  `2 passed, 9 deselected in 0.60s` after the scalar correction.
- The three deliberate failures used the commands below in `blood/kernels` or the tests in the build.
  Each broken rule produced one failing test. The restored versions pass in the final build.

```bash
nice -n 10 blood test 'rushes_kernels.sequence.the earliest occurrence in a wins before the earliest in b' --engine native
nice -n 10 blood test 'rushes_kernels.planning.a checked pick wins and an unlisted punchline is capped' --engine native
nice -n 10 blood test 'rushes_kernels.highlights.a cut within two frames of a join leaves the two safety frames' --engine native
```

### Combined run

`check_decisions "${R[@]}" "${P[@]}" "${H[@]}" "${shared[@]}" -k "$p_filter and $h_filter"` with the
status counter gave `321 passed, 5 deselected in 76.36s`. After adding reversed shot limits to the
random inputs the same command gave `321 passed, 5 deselected in 100.79s`. This includes the original
trim detector and cache-key checks. The five excluded cases need a socket or a rendered sample or master.
The table uses the last run. Fourteen fewer random grids had a whole beat within the limits and reached
the fitter. The counter ignores
buffer retries and the two simulated trap returns for each export.

| Calls to the library | Answered | Deliberate status 3 | Unexpected status 3 |
| --- | ---: | ---: | ---: |
| R flags / script | 529 / 321 | 1 / 2 | 0 |
| P rules / proposal / title / copy / opening | 373 / 364 / 366 / 250 / 516 | 2 / 1 / 1 / 1 / 1 | 0 |
| H shots / attempts / reasons / board / wall | 472 / 448 / 238 / 304 / 216 | 2 / 1 / 1 / 2 / 1 | 0 |

The library answered 4,397 calls. All 16 status 3 results were intentional. The malformed title list was rejected by the Python adapter
before reaching the library. Separate switch tests simulate no library, an old interface and a trap.
Real audio processing in the existing tests and in-process model replies exercise different boundaries.
The measurements and bit checks cover this CPU and interpreter. Other platforms and NumPy builds remain untested.

### Repository checks

The first Ruff invocation could not lock the default cache. The approval request for that cache failed.
With `UV_CACHE_DIR` in the ignored build directory and `UV_PROJECT_ENVIRONMENT` set to the supplied lint
environment, these commands completed.

- `nice -n 10 uv run -q --only-group dev ruff check src tests` initially reported two loop variables and
  import ordering. After the fixes it reported `All checks passed!`.
- `nice -n 10 uv run -q --only-group dev ruff format src tests` formatted the changed files.
  The same command with `format --check src tests` reported `1308 files already formatted`.
- `PYTHONPATH=src nice -n 10 "$py" scripts/docs_check.py` reported `docs check passed`.
- `nice -n 10 scripts/scrub_check.sh` reported `scrub check passed (3020 files)`. The optional
  gitleaks program was unavailable locally.
- `git diff --check` exited 0.

### Compiler observation

With a package named `repro`, `blood check` on this reduced example reported `invalid_bir`, rule 33.
Passing the word slice to `measure` as an argument avoids keeping the local view across the branch.

```blood
namespace repro
struct Bag { w: Vec<u64> }
fn count(s: Bag, n: u64) -> u64 {
    let ws: view [u64] = s.w.view_of()[0..n]
    let content = [i for i in 0..ws.len() if ws[i] > 0]
    let x = 0u64
    if !content.is_empty() { x = ws[0] }
    x
}
```
