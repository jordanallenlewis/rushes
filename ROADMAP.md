# Rushes roadmap

Each minor release has a milestone below. Before 1.0, a minor release can break compatibility with the CLI,
profiles or output layout. Patch releases fix bugs.

To pick work, start with the highest-priority unclaimed issue in [the backlog](docs/TODO.md) and follow
[AGENTS.md](AGENTS.md) to claim it. See the [design plan](docs/design/PLAN.md) for implementation details
and the [changelog](CHANGELOG.md) for released changes.

## Roadmap by version

The To-do workflow refreshes this section from [GitHub milestones](https://github.com/jordanallenlewis/rushes/milestones).
Edit the issues and milestones on GitHub to update it.

<!-- roadmap:start -->

### 0.3: Finish the first formats

19 of 40 done

Talking-head, screen tutorial and the review loop work end to end on every supported OS, with the web studio and agent pane.

- [ ] [#88](https://github.com/jordanallenlewis/rushes/issues/88) camera overlay: thin dark contour lines appear inside the cut-out subject (P0) (in progress)
- [ ] [#92](https://github.com/jordanallenlewis/rushes/issues/92) feat(thumbnails): design-led thumbnails with a reference bar (expression, subject grade, focal object, curiosity text) (P0)
- [ ] [#11](https://github.com/jordanallenlewis/rushes/issues/11) Render hangs in the AAC encode with FFmpeg 9.1 (macOS and Windows installs) (P1)
- [ ] [#63](https://github.com/jordanallenlewis/rushes/issues/63) Interview edit quality: captions, fillers, cues, end card, grade, dissolves, B-roll (P1) (in progress)
- [ ] [#64](https://github.com/jordanallenlewis/rushes/issues/64) Thumbnail quality: hook text, frame choice, 4K source, no halo, B-roll background (P1)
- [ ] [#86](https://github.com/jordanallenlewis/rushes/issues/86) feat(generate): vendor-neutral media generation (local models first, any API or subscription CLI opt-in) (P1)
- [ ] [#89](https://github.com/jordanallenlewis/rushes/issues/89) skin: the retouch leaves visible patches with hard borders (P1)
- [ ] [#90](https://github.com/jordanallenlewis/rushes/issues/90) edit: a sting or transition can start before the preceding word has fully ended (P1)
- [ ] [#181](https://github.com/jordanallenlewis/rushes/issues/181) thumbnails: headline-band style (full-bleed frame, one bold band, accent keywords) as an opt-in second style (P1)
- [ ] [#194](https://github.com/jordanallenlewis/rushes/issues/194) Captions cover text inside B-roll (timelines, chart axes) (P1)
- [ ] [#195](https://github.com/jordanallenlewis/rushes/issues/195) Visible jump cuts are left uncovered (P1)
- [ ] [#75](https://github.com/jordanallenlewis/rushes/issues/75) Docs: word-level filler trims need word alignment; the tiny model hides them (P2)
- [ ] [#76](https://github.com/jordanallenlewis/rushes/issues/76) Render at the source resolution when it is smaller than the profile's size (P2)
- [ ] [#120](https://github.com/jordanallenlewis/rushes/issues/120) tests: test_planar_composite_edge_band_recovers_the_premultiplied_foreground fails on a fixed counterexample (flaky on main) (P2)
- [ ] [#131](https://github.com/jordanallenlewis/rushes/issues/131) thumbnails: picked frames look flat, purple light tints dark hair, and the screenshot looks washed out (P2)
- [ ] [#136](https://github.com/jordanallenlewis/rushes/issues/136) captions: trimming one cut can regroup a cue far from it (P2)
- [ ] [#179](https://github.com/jordanallenlewis/rushes/issues/179) Matte: ghost outlines after a fast hand and window showing at blurred fingertips (P2)
- [ ] [#196](https://github.com/jordanallenlewis/rushes/issues/196) Data B-roll (charts) is on screen too briefly to read (P2)
- [ ] [#197](https://github.com/jordanallenlewis/rushes/issues/197) Single-word caption cues flash for a fraction of a second (P2)
- [ ] [#198](https://github.com/jordanallenlewis/rushes/issues/198) Last words play under the end card and fade early (P2)
- [ ] [#205](https://github.com/jordanallenlewis/rushes/issues/205) matte: temporary .mkv.<pid>.tmp files are left in work/matte (P3)
- [x] [#16](https://github.com/jordanallenlewis/rushes/issues/16) `rushes profile explain --keys <typo>` prints nothing and exits 0
- [x] [#17](https://github.com/jordanallenlewis/rushes/issues/17) `rushes tools status` should not need the tool name
- [x] [#18](https://github.com/jordanallenlewis/rushes/issues/18) Add the broll-interview how-to to the docs index
- [x] [#59](https://github.com/jordanallenlewis/rushes/issues/59) Remote GPU worker: GPU memory grows per job until matte slows to a crawl
- [x] [#60](https://github.com/jordanallenlewis/rushes/issues/60) QA gate `bokeh_band_range` fails on the interview example
- [x] [#62](https://github.com/jordanallenlewis/rushes/issues/62) Every stage reports progress at least once a minute
- [x] [#122](https://github.com/jordanallenlewis/rushes/issues/122) align: two words can be placed on the same frames (stale kept tail place), found by a property test
- [x] [#166](https://github.com/jordanallenlewis/rushes/issues/166) qa: matte_interior_dips rejects a real dark gap between arm and torso on a colour cliff
- [x] [#169](https://github.com/jordanallenlewis/rushes/issues/169) matte: a fast-moving hand disappears for two frames and no check notices
- [x] [#170](https://github.com/jordanallenlewis/rushes/issues/170) captions: backing box is much wider than the text, splits phrases, and shows as a grey smudge
- [x] [#171](https://github.com/jordanallenlewis/rushes/issues/171) end card and dissolves: the last half second is a frozen blurred title, and dissolves show the presenter twice
- [x] [#172](https://github.com/jordanallenlewis/rushes/issues/172) shorts: graphics from the wide version are shrunk until they cannot be read
- [x] [#177](https://github.com/jordanallenlewis/rushes/issues/177) Dialogue joins clip word endings; effect accents land late; ending fades the last words
- [x] [#182](https://github.com/jordanallenlewis/rushes/issues/182) QA word_endings gate flags a word's normal release as a clipped ending
- [x] [#185](https://github.com/jordanallenlewis/rushes/issues/185) QA harshness gate counts a low-cut as added brightness
- [x] [#186](https://github.com/jordanallenlewis/rushes/issues/186) QA matte checks miss the skin picture for camera-role mattes
- [x] [#187](https://github.com/jordanallenlewis/rushes/issues/187) QA matte gates fail on areas the layout crops out
- [x] [#188](https://github.com/jordanallenlewis/rushes/issues/188) QA skin_texture_kept fails on one local edge (uses the maximum gradient)
- [x] [#189](https://github.com/jordanallenlewis/rushes/issues/189) A mouth click before the first word lands in the lead-in

### 0.4: Steer the edit

3 of 19 done

The web studio lets you steer the edit by conversation or notes, see real progress, open result cards and move between versions.

- [ ] [#84](https://github.com/jordanallenlewis/rushes/issues/84) compute: never fall back silently to a multi-hour CPU crawl when a remote worker is unavailable (part of #56) (P1)
- [ ] [#40](https://github.com/jordanallenlewis/rushes/issues/40) Web studio: steer the edit by conversation or notes (P2)
- [ ] [#41](https://github.com/jordanallenlewis/rushes/issues/41) Web studio: live progress checklist with measured figures (P2)
- [ ] [#42](https://github.com/jordanallenlewis/rushes/issues/42) Web studio: result cards for each turn (P2)
- [ ] [#43](https://github.com/jordanallenlewis/rushes/issues/43) Web studio: version history with compare and revert (P2)
- [ ] [#44](https://github.com/jordanallenlewis/rushes/issues/44) Web studio: add media and first-run setup in the browser (P2)
- [ ] [#56](https://github.com/jordanallenlewis/rushes/issues/56) Compute choice: see and pick where each heavy stage runs (P2)
- [ ] [#93](https://github.com/jordanallenlewis/rushes/issues/93) Per-stage device override: let the run API and scheduler honour a chosen device (P2)
- [ ] [#115](https://github.com/jordanallenlewis/rushes/issues/115) thumbnails: headlines can still be fragments (for example a bare date range or a number plus half a phrase) (P2)
- [ ] [#116](https://github.com/jordanallenlewis/rushes/issues/116) thumbnails: hair edge reads soft next to the hand-made reference (P2)
- [ ] [#117](https://github.com/jordanallenlewis/rushes/issues/117) thumbnails: pairwise judge to choose between candidates (milestone 3 of the thumbnail work) (P2)
- [ ] [#132](https://github.com/jordanallenlewis/rushes/issues/132) ui: a failed final check shows one long technical paragraph instead of a short list (P2)
- [ ] [#77](https://github.com/jordanallenlewis/rushes/issues/77) rushes run --events: mark stages the profile leaves off (P3)
- [ ] [#99](https://github.com/jordanallenlewis/rushes/issues/99) Frame events should say whether captions are burned in (P3)
- [ ] [#118](https://github.com/jordanallenlewis/rushes/issues/118) thumbnails: frame picker uses hand-tuned scores, learn the ranking from labelled frames (P3)
- [ ] [#206](https://github.com/jordanallenlewis/rushes/issues/206) ui(phone): finished run shows two Review buttons in the bottom bar (P3)
- [x] [#65](https://github.com/jordanallenlewis/rushes/issues/65) Run page redesign, stage 1: status strip, semantic colours, failed and needs-you states, phone layout
- [x] [#66](https://github.com/jordanallenlewis/rushes/issues/66) Run page redesign, stage 2: agent rail, grouped decisions, compute line
- [x] [#95](https://github.com/jordanallenlewis/rushes/issues/95) Home page and new-project flow on the Studio design system

### 0.5: Short-form action reels

0 of 15 done

Action footage (riding, sports, POV cameras) in, a vertical reel out: highlights from motion, telemetry and sound, cuts on the beat, a 9:16 crop that follows the subject, platform safe zones and export presets, measured by QA gates on a 30 s benchmark clip.

- [ ] [#219](https://github.com/jordanallenlewis/rushes/issues/219) Action-footage ingest and telemetry extraction (P1)
- [ ] [#220](https://github.com/jordanallenlewis/rushes/issues/220) Signals-first highlight scoring (P1)
- [ ] [#221](https://github.com/jordanallenlewis/rushes/issues/221) Airtime and jump detection from accelerometer (P1)
- [ ] [#222](https://github.com/jordanallenlewis/rushes/issues/222) Beat, downbeat and section analysis of the music track (P1)
- [ ] [#223](https://github.com/jordanallenlewis/rushes/issues/223) Beat-synced reel planner and cutter (P1)
- [ ] [#224](https://github.com/jordanallenlewis/rushes/issues/224) 9:16 subject-following reframe with smooth virtual camera (P1)
- [ ] [#225](https://github.com/jordanallenlewis/rushes/issues/225) Per-platform export presets and safe-zone masks (P1)
- [ ] [#226](https://github.com/jordanallenlewis/rushes/issues/226) 30-second benchmark clip and QA gates for action reels (P1)
- [ ] [#227](https://github.com/jordanallenlewis/rushes/issues/227) Gyro-based stabilisation and horizon lock (P2)
- [ ] [#228](https://github.com/jordanallenlewis/rushes/issues/228) Speed ramps and slow motion (P2)
- [ ] [#229](https://github.com/jordanallenlewis/rushes/issues/229) Action-friendly transitions and colour looks (P2)
- [ ] [#230](https://github.com/jordanallenlewis/rushes/issues/230) Telemetry overlays, hook text and cover frame (P2)
- [ ] [#231](https://github.com/jordanallenlewis/rushes/issues/231) Mobile audio mix: music bed, ride sound, wind control (P2)
- [ ] [#232](https://github.com/jordanallenlewis/rushes/issues/232) Batch reels from a folder and seeded variants (P2)
- [ ] [#22](https://github.com/jordanallenlewis/rushes/issues/22) Verify and cite the Instagram Reels and TikTok platform limits (P3)

### 0.6: Edit anything

0 of 12 done

Every AI decision is an editable object on a timeline; manual edits are locked and survive re-runs.

- [ ] [#160](https://github.com/jordanallenlewis/rushes/issues/160) Understand the video before editing it: one context timeline that every edit decision follows (P1)
- [ ] [#57](https://github.com/jordanallenlewis/rushes/issues/57) Timeline editor: every AI decision is an editable object (P2)
- [ ] [#58](https://github.com/jordanallenlewis/rushes/issues/58) Manual edits are locked and survive re-runs (P2)
- [ ] [#159](https://github.com/jordanallenlewis/rushes/issues/159) J-cuts and L-cuts: let the sound lead or trail the picture at a cut (P2)
- [ ] [#161](https://github.com/jordanallenlewis/rushes/issues/161) Scene behind the presenter: show the topic without losing the face (P2)
- [ ] [#162](https://github.com/jordanallenlewis/rushes/issues/162) Text and cards between the presenter and the background (P2)
- [ ] [#163](https://github.com/jordanallenlewis/rushes/issues/163) Colour as a signal: grey for an aside, colour for the active speaker (P2)
- [ ] [#167](https://github.com/jordanallenlewis/rushes/issues/167) Old television and tape look for the presenter, for one phrase at a time (P2)
- [ ] [#174](https://github.com/jordanallenlewis/rushes/issues/174) shorts: split the frame for a wide insert instead of floating it on the presenter (P2)
- [ ] [#87](https://github.com/jordanallenlewis/rushes/issues/87) feat(ui): right-click context menus in the studio (P3)
- [ ] [#164](https://github.com/jordanallenlewis/rushes/issues/164) Object showcase: cut-out objects on a brand backdrop, one per spoken name (P3)
- [ ] [#165](https://github.com/jordanallenlewis/rushes/issues/165) Conversation scene: rebuild a chat and follow it message by message (P3)

### 0.7: Formats proven on a public benchmark

0 of 8 done

Every default format passes the QA gates on a public benchmark set, with published speed and memory numbers.

- [ ] [#61](https://github.com/jordanallenlewis/rushes/issues/61) Speed: thumbnails, skin evening and background blur dominate a CPU run (P1)
- [ ] [#91](https://github.com/jordanallenlewis/rushes/issues/91) thumbnails: pick candidates cheaply, batch the cut-outs, and show the real compute lanes (part of #61) (P1)
- [ ] [#45](https://github.com/jordanallenlewis/rushes/issues/45) Public benchmark set and a QA gate per default format (P2)
- [ ] [#46](https://github.com/jordanallenlewis/rushes/issues/46) Performance budgets in `rushes bench` (P2)
- [ ] [#74](https://github.com/jordanallenlewis/rushes/issues/74) A CPU-safe demo hardware preset and profile (P2)
- [ ] [#83](https://github.com/jordanallenlewis/rushes/issues/83) feat(profiles): product launch video profile (P2)
- [ ] [#147](https://github.com/jordanallenlewis/rushes/issues/147) Background blur should use a free GPU worker instead of only the local CPU (P2)
- [ ] [#73](https://github.com/jordanallenlewis/rushes/issues/73) Torch-based matte, depth and speech engines for ZeroGPU-style hosts (P3)

### 0.8: Publish and accessible outputs

1 of 3 done

Private-by-default publishing with read-back to the main platforms, and captions delivered as accessible files.

- [ ] [#47](https://github.com/jordanallenlewis/rushes/issues/47) Publishing: idempotent, private-by-default uploads with read-back (P3)
- [ ] [#48](https://github.com/jordanallenlewis/rushes/issues/48) Accessibility of outputs: caption files and caption QA (P3)
- [x] [#23](https://github.com/jordanallenlewis/rushes/issues/23) New built-in platform preset: LinkedIn

### 0.9: Stable contract and trust

3 of 15 done

Stable CLI, profile schema and output layout with a deprecation policy; install, docs and security work on all three OSes.

- [ ] [#101](https://github.com/jordanallenlewis/rushes/issues/101) macOS and Windows test suites must pass (nightly gate) (P1)
- [ ] [#201](https://github.com/jordanallenlewis/rushes/issues/201) tests: test_python_fetch_watchdog_interrupts_a_close_delimited_slow_body is flaky under CPU load (P2)
- [ ] [#215](https://github.com/jordanallenlewis/rushes/issues/215) tests: test_cross_process_infer_lock_serializes_split_style_inference is flaky under coverage on 3.11 (thread dies in settrace) (P2)
- [ ] [#19](https://github.com/jordanallenlewis/rushes/issues/19) Write an install how-to with expected rushes doctor output per OS (P3) (in progress)
- [ ] [#20](https://github.com/jordanallenlewis/rushes/issues/20) Unit tests for `util.extract_json`, `mmss` and `srt_time` (P3) (in progress)
- [ ] [#21](https://github.com/jordanallenlewis/rushes/issues/21) Unit test for `redact.pad_box` clamping at the frame edge (P3) (in progress)
- [ ] [#49](https://github.com/jordanallenlewis/rushes/issues/49) Stability contract and deprecation policy (P3)
- [ ] [#50](https://github.com/jordanallenlewis/rushes/issues/50) Profile schema version and `rushes profile migrate` (P3)
- [ ] [#51](https://github.com/jordanallenlewis/rushes/issues/51) Install and run on Linux, macOS and Windows in CI (P3)
- [ ] [#52](https://github.com/jordanallenlewis/rushes/issues/52) Docs complete per Diataxis, with a drift check (P3)
- [ ] [#53](https://github.com/jordanallenlewis/rushes/issues/53) Security and privacy guarantees, documented and tested (P3)
- [ ] [#68](https://github.com/jordanallenlewis/rushes/issues/68) docs: Debian/Ubuntu section of the install how-to (P3)
- [x] [#24](https://github.com/jordanallenlewis/rushes/issues/24) Make `test_docs_generated` fail when the committed component pages are stale
- [x] [#69](https://github.com/jordanallenlewis/rushes/issues/69) docs: macOS section of the install how-to
- [x] [#79](https://github.com/jordanallenlewis/rushes/issues/79) ci: nightly builds (rolling pre-release, cross-platform tests, benchmark)

### 1.0: Launch

0 of 2 done

The 1.0 contract is met, launch assets are ready and the project is announced.

- [ ] [#81](https://github.com/jordanallenlewis/rushes/issues/81) Launch: product-release video for 1.0 (P2)
- [ ] [#54](https://github.com/jordanallenlewis/rushes/issues/54) Launch assets: repo card and README hero (P3)

### No milestone yet

- [ ] [#233](https://github.com/jordanallenlewis/rushes/issues/233) 360 footage: auto-reframe to flat (P3)
- [ ] [#234](https://github.com/jordanallenlewis/rushes/issues/234) Semantic highlight scoring and learned feedback (P3)

<!-- roadmap:end -->

## Later

Ideas without a target release include export to editing suites, opt-in stock media and music services,
generated media, scheduled runs, watch folders and shared workspaces.

## Needs the maintainer

A test YouTube channel with an OAuth client for the publishing integration tests (0.8).
