# Rushes roadmap: issues by milestone

What 1.0 promises and which milestones gate it are on the [road to 1.0](docs/ROADMAP.md). This page is the issue list
for every milestone; to take one, see [Get involved](docs/get-involved.md) and the [changelog](CHANGELOG.md) for
released changes.

Rushes is free and open source. It runs on your own computer and includes a [desktop app](docs/desktop.md) from 0.4.
See [how to use Rushes](docs/explanation/surfaces.md).

## Roadmap by version

The To-do workflow refreshes this section from [GitHub milestones](https://github.com/jordanallenlewis/rushes/milestones).
Edit the issues and milestones on GitHub to update it.

<!-- roadmap:start -->

### 0.3: Finish the first formats

62 of 63 done

Talking-head, screen tutorial and the review loop work end to end on every supported OS, with the web studio and agent pane.

- [ ] [#383](https://github.com/jordanallenlewis/rushes/issues/383) Order of operations: keep a clean layered picture; derived outputs compose from layers, the master is a leaf (P1)
- [x] [#11](https://github.com/jordanallenlewis/rushes/issues/11) Render hangs in the AAC encode with FFmpeg 9.1 (macOS and Windows installs)
- [x] [#16](https://github.com/jordanallenlewis/rushes/issues/16) `rushes profile explain --keys <typo>` prints nothing and exits 0
- [x] [#17](https://github.com/jordanallenlewis/rushes/issues/17) `rushes tools status` should not need the tool name
- [x] [#18](https://github.com/jordanallenlewis/rushes/issues/18) Add the broll-interview how-to to the docs index
- [x] [#59](https://github.com/jordanallenlewis/rushes/issues/59) Remote GPU worker: GPU memory grows per job until matte slows to a crawl
- [x] [#60](https://github.com/jordanallenlewis/rushes/issues/60) QA gate `bokeh_band_range` fails on the interview example
- [x] [#62](https://github.com/jordanallenlewis/rushes/issues/62) Every stage reports progress at least once a minute
- [x] [#63](https://github.com/jordanallenlewis/rushes/issues/63) Interview edit quality: captions, fillers, cues, end card, grade, dissolves, B-roll
- [x] [#64](https://github.com/jordanallenlewis/rushes/issues/64) Thumbnail quality: hook text, frame choice, 4K source, no halo, B-roll background
- [x] [#75](https://github.com/jordanallenlewis/rushes/issues/75) Docs: word-level filler trims need word alignment; the tiny model hides them
- [x] [#76](https://github.com/jordanallenlewis/rushes/issues/76) Render at the source resolution when it is smaller than the profile's size
- [x] [#88](https://github.com/jordanallenlewis/rushes/issues/88) camera overlay: thin dark contour lines appear inside the cut-out subject
- [x] [#89](https://github.com/jordanallenlewis/rushes/issues/89) skin: the retouch leaves visible patches with hard borders
- [x] [#90](https://github.com/jordanallenlewis/rushes/issues/90) edit: a sting or transition can start before the preceding word has fully ended
- [x] [#92](https://github.com/jordanallenlewis/rushes/issues/92) feat(thumbnails): design-led thumbnails with a reference bar (expression, subject grade, focal object, curiosity text)
- [x] [#120](https://github.com/jordanallenlewis/rushes/issues/120) tests: test_planar_composite_edge_band_recovers_the_premultiplied_foreground fails on a fixed counterexample (flaky on main)
- [x] [#122](https://github.com/jordanallenlewis/rushes/issues/122) align: two words can be placed on the same frames (stale kept tail place), found by a property test
- [x] [#131](https://github.com/jordanallenlewis/rushes/issues/131) thumbnails: picked frames look flat, purple light tints dark hair, and the screenshot looks washed out
- [x] [#136](https://github.com/jordanallenlewis/rushes/issues/136) captions: trimming one cut can regroup a cue far from it
- [x] [#166](https://github.com/jordanallenlewis/rushes/issues/166) qa: matte_interior_dips rejects a real dark gap between arm and torso on a colour cliff
- [x] [#169](https://github.com/jordanallenlewis/rushes/issues/169) matte: a fast-moving hand disappears for two frames and no check notices
- [x] [#170](https://github.com/jordanallenlewis/rushes/issues/170) captions: backing box is much wider than the text, splits phrases, and shows as a grey smudge
- [x] [#171](https://github.com/jordanallenlewis/rushes/issues/171) end card and dissolves: the last half second is a frozen blurred title, and dissolves show the presenter twice
- [x] [#172](https://github.com/jordanallenlewis/rushes/issues/172) shorts: graphics from the wide version are shrunk until they cannot be read
- [x] [#177](https://github.com/jordanallenlewis/rushes/issues/177) Dialogue joins clip word endings; effect accents land late; ending fades the last words
- [x] [#179](https://github.com/jordanallenlewis/rushes/issues/179) Matte: ghost outlines after a fast hand and window showing at blurred fingertips
- [x] [#181](https://github.com/jordanallenlewis/rushes/issues/181) thumbnails: headline-band style (full-bleed frame, one bold band, accent keywords) as an opt-in second style
- [x] [#182](https://github.com/jordanallenlewis/rushes/issues/182) QA word_endings gate flags a word's normal release as a clipped ending
- [x] [#185](https://github.com/jordanallenlewis/rushes/issues/185) QA harshness gate counts a low-cut as added brightness
- [x] [#186](https://github.com/jordanallenlewis/rushes/issues/186) QA matte checks miss the skin picture for camera-role mattes
- [x] [#187](https://github.com/jordanallenlewis/rushes/issues/187) QA matte gates fail on areas the layout crops out
- [x] [#188](https://github.com/jordanallenlewis/rushes/issues/188) QA skin_texture_kept fails on one local edge (uses the maximum gradient)
- [x] [#189](https://github.com/jordanallenlewis/rushes/issues/189) A mouth click before the first word lands in the lead-in
- [x] [#194](https://github.com/jordanallenlewis/rushes/issues/194) Captions cover text inside B-roll (timelines, chart axes)
- [x] [#195](https://github.com/jordanallenlewis/rushes/issues/195) Visible jump cuts are left uncovered
- [x] [#196](https://github.com/jordanallenlewis/rushes/issues/196) Data B-roll (charts) is on screen too briefly to read
- [x] [#197](https://github.com/jordanallenlewis/rushes/issues/197) Single-word caption cues flash for a fraction of a second
- [x] [#198](https://github.com/jordanallenlewis/rushes/issues/198) Last words play under the end card and fade early
- [x] [#205](https://github.com/jordanallenlewis/rushes/issues/205) matte: temporary .mkv.<pid>.tmp files are left in work/matte
- [x] [#256](https://github.com/jordanallenlewis/rushes/issues/256) Projects are named after the video's own title
- [x] [#257](https://github.com/jordanallenlewis/rushes/issues/257) Delete projects from the studio
- [x] [#259](https://github.com/jordanallenlewis/rushes/issues/259) generate: optional WanGP provider for local B-roll, music and voice
- [x] [#264](https://github.com/jordanallenlewis/rushes/issues/264) Camera overlay crops the hand with a straight vertical edge
- [x] [#265](https://github.com/jordanallenlewis/rushes/issues/265) Thumbnail picker scores a wide-open-mouth grin as a smile
- [x] [#268](https://github.com/jordanallenlewis/rushes/issues/268) Remove a take's card from the project list without touching its footage
- [x] [#269](https://github.com/jordanallenlewis/rushes/issues/269) Carry the music bed under the end card
- [x] [#270](https://github.com/jordanallenlewis/rushes/issues/270) sound: optional earshot provider for generated sound effects
- [x] [#271](https://github.com/jordanallenlewis/rushes/issues/271) motion: optional Cinetic renderer for motion-graphic inserts
- [x] [#272](https://github.com/jordanallenlewis/rushes/issues/272) backgrounds: optional generated shader backdrops (LUMEN)
- [x] [#273](https://github.com/jordanallenlewis/rushes/issues/273) Replace the static end card with a real YouTube end screen (or nothing)
- [x] [#280](https://github.com/jordanallenlewis/rushes/issues/280) thumbnails: score every candidate at 168 px and 320 px (readability, subject contrast, saliency, word count)
- [x] [#281](https://github.com/jordanallenlewis/rushes/issues/281) thumbnails: commit a public reference set and check the scorer ranks it above weak outputs
- [x] [#282](https://github.com/jordanallenlewis/rushes/issues/282) thumbnails: accept a presenter-supplied still as the preferred subject source
- [x] [#290](https://github.com/jordanallenlewis/rushes/issues/290) Footage credit overlay can cover chart axis labels in data B-roll
- [x] [#295](https://github.com/jordanallenlewis/rushes/issues/295) Graphics default palette should be Rushes' own, and CI should block personal-brand assets
- [x] [#349](https://github.com/jordanallenlewis/rushes/issues/349) feedback --propose: turn whole-video style notes into per-take profile values
- [x] [#358](https://github.com/jordanallenlewis/rushes/issues/358) cut: 'No breath after' fails a whole headless run instead of keeping the adjacent phrase
- [x] [#359](https://github.com/jordanallenlewis/rushes/issues/359) talking-head: cut places joins that the word_endings QA gate then fails (stock profile, public clip)
- [x] [#384](https://github.com/jordanallenlewis/rushes/issues/384) perf(shorts): build Shorts beside the master render, not after render and qa
- [x] [#417](https://github.com/jordanallenlewis/rushes/issues/417) B-roll: a profile's min_read_s should win over the measured read time
- [x] [#437](https://github.com/jordanallenlewis/rushes/issues/437) fix(render): overlay fade start goes negative when the span starts before the window
- [x] [#442](https://github.com/jordanallenlewis/rushes/issues/442) Graphics: callout and link phrases never match words with inner punctuation (0.3, B-roll)

### 0.4: Steer the edit

193 of 203 done

The web studio lets you steer the edit by conversation or notes, see real progress, open result cards and move between versions.

- [ ] [#1207](https://github.com/jordanallenlewis/rushes/issues/1207) Learn a thumbnail style from example thumbnails (P1) (in progress)
- [ ] [#1216](https://github.com/jordanallenlewis/rushes/issues/1216) A slow graphics check makes a paired computer look unreachable (P1) (in progress)
- [ ] [#1274](https://github.com/jordanallenlewis/rushes/issues/1274) Thumbnails: never use a frame whose private text no crop can hide (P1)
- [ ] [#1247](https://github.com/jordanallenlewis/rushes/issues/1247) perf(render): too few parts of a long video run at once with FFmpeg 8.1 and newer (P2) (in progress)
- [ ] [#1273](https://github.com/jordanallenlewis/rushes/issues/1273) Small faults left over from #1230 (P2)
- [ ] [#1275](https://github.com/jordanallenlewis/rushes/issues/1275) Thumbnail headlines: four small gaps (P2)
- [ ] [#1240](https://github.com/jordanallenlewis/rushes/issues/1240) Typed requests to a local model fail: incomplete changes and cut-off answers
- [ ] [#1252](https://github.com/jordanallenlewis/rushes/issues/1252) A word that ends before it starts is only noticed at the Shorts stage
- [ ] [#1256](https://github.com/jordanallenlewis/rushes/issues/1256) Model downloads: go on after a break, never lose what is there
- [ ] [#1282](https://github.com/jordanallenlewis/rushes/issues/1282) Final check: a kept loud passage without words makes the voice fail the tone check
- [x] [#40](https://github.com/jordanallenlewis/rushes/issues/40) Web studio: steer the edit by conversation or notes
- [x] [#41](https://github.com/jordanallenlewis/rushes/issues/41) Web studio: live progress checklist with measured figures
- [x] [#42](https://github.com/jordanallenlewis/rushes/issues/42) Web studio: result cards for each turn
- [x] [#43](https://github.com/jordanallenlewis/rushes/issues/43) Web studio: version history with compare and revert
- [x] [#44](https://github.com/jordanallenlewis/rushes/issues/44) Web studio: add media and first-run setup in the browser
- [x] [#56](https://github.com/jordanallenlewis/rushes/issues/56) Compute choice: see and pick where each heavy stage runs
- [x] [#65](https://github.com/jordanallenlewis/rushes/issues/65) Run page redesign, stage 1: status strip, semantic colours, failed and needs-you states, phone layout
- [x] [#66](https://github.com/jordanallenlewis/rushes/issues/66) Run page redesign, stage 2: agent rail, grouped decisions, compute line
- [x] [#77](https://github.com/jordanallenlewis/rushes/issues/77) rushes run --events: mark stages the profile leaves off
- [x] [#84](https://github.com/jordanallenlewis/rushes/issues/84) compute: never fall back silently to a multi-hour CPU crawl when a remote worker is unavailable (part of #56)
- [x] [#95](https://github.com/jordanallenlewis/rushes/issues/95) Home page and new-project flow on the Studio design system
- [x] [#99](https://github.com/jordanallenlewis/rushes/issues/99) Frame events should say whether captions are burned in
- [x] [#115](https://github.com/jordanallenlewis/rushes/issues/115) thumbnails: headlines can still be fragments (for example a bare date range or a number plus half a phrase)
- [x] [#116](https://github.com/jordanallenlewis/rushes/issues/116) thumbnails: hair edge reads soft next to the hand-made reference
- [x] [#117](https://github.com/jordanallenlewis/rushes/issues/117) thumbnails: pairwise judge to choose between candidates (milestone 3 of the thumbnail work)
- [x] [#132](https://github.com/jordanallenlewis/rushes/issues/132) ui: a failed final check shows one long technical paragraph instead of a short list
- [x] [#206](https://github.com/jordanallenlewis/rushes/issues/206) ui(phone): finished run shows two Review buttons in the bottom bar
- [x] [#236](https://github.com/jordanallenlewis/rushes/issues/236) ui(phone): the bottom bar shows Review twice when a run is done
- [x] [#300](https://github.com/jordanallenlewis/rushes/issues/300) moves: 3D tilt, push and layer fan for screen-recording inserts
- [x] [#303](https://github.com/jordanallenlewis/rushes/issues/303) thumbnails: stat-card hook in the default style, and tests for 4K source frames and the B-roll background option
- [x] [#312](https://github.com/jordanallenlewis/rushes/issues/312) profile validate rejects documented generate.providers keys
- [x] [#314](https://github.com/jordanallenlewis/rushes/issues/314) Profile extends replaces whole keyed tables (broll.inserts, graphics.callouts) without notice
- [x] [#316](https://github.com/jordanallenlewis/rushes/issues/316) Long 4K takes: matte and skin use far more memory than the stage budget (16 parallel 4K encoders)
- [x] [#317](https://github.com/jordanallenlewis/rushes/issues/317) fix(graphics): the Cinetic engine fails the run on card kinds it does not draw (subscribe)
- [x] [#318](https://github.com/jordanallenlewis/rushes/issues/318) perf(bokeh): use all cores (and a remote GPU lane) at 4K; about 6 of 24 cores used today
- [x] [#320](https://github.com/jordanallenlewis/rushes/issues/320) bokeh at 2160p uses about 3 of 24 cores: the 1 GiB frame-pool cap starves the workers
- [x] [#335](https://github.com/jordanallenlewis/rushes/issues/335) docs: how-to for writing a graphics card template
- [x] [#339](https://github.com/jordanallenlewis/rushes/issues/339) feat(generate): `voice` provider for a command-line text-to-speech program
- [x] [#341](https://github.com/jordanallenlewis/rushes/issues/341) feat(graphics): a second `lower-third` style, and lint every built-in template
- [x] [#345](https://github.com/jordanallenlewis/rushes/issues/345) feat(graphics): a `quote-card` card kind, from template to transcript trigger
- [x] [#351](https://github.com/jordanallenlewis/rushes/issues/351) ui: run Details panel overflows its column on a finished run
- [x] [#352](https://github.com/jordanallenlewis/rushes/issues/352) ui: finished project with a profile that is not installed blocks Run, Review and Outputs
- [x] [#353](https://github.com/jordanallenlewis/rushes/issues/353) ui: Review "Propose" reads as an instant agent reply but only queues a note
- [x] [#354](https://github.com/jordanallenlewis/rushes/issues/354) ui: finished run shows the low-res last rendered frame instead of the master
- [x] [#369](https://github.com/jordanallenlewis/rushes/issues/369) Captions show 'long -term' and '2 ,000': split ASR tokens are joined with a space
- [x] [#373](https://github.com/jordanallenlewis/rushes/issues/373) Thumbnails crash when opencv-python-headless (from rapidocr) overwrites opencv-contrib's cv2
- [x] [#375](https://github.com/jordanallenlewis/rushes/issues/375) YouTube end screen: the sign-off text is cut short with an ellipsis instead of wrapping
- [x] [#377](https://github.com/jordanallenlewis/rushes/issues/377) picture: match exposure across a take whose light changes (per-piece exposure match)
- [x] [#378](https://github.com/jordanallenlewis/rushes/issues/378) cut: false-start removal deletes list items ('in Greenland, in the Alps' -> 'the Alps')
- [x] [#386](https://github.com/jordanallenlewis/rushes/issues/386) fix(graphics): one lossy encode per card clip; composite overlays before chroma subsampling
- [x] [#387](https://github.com/jordanallenlewis/rushes/issues/387) perf(moves,scan): decode screen samples in one pass and OCR each frame once
- [x] [#389](https://github.com/jordanallenlewis/rushes/issues/389) feat(profiles): style-match score against measurable targets in the profile
- [x] [#390](https://github.com/jordanallenlewis/rushes/issues/390) style-match: more metrics (median piece, lower thirds, chapters, face share, trims, caption line length)
- [x] [#391](https://github.com/jordanallenlewis/rushes/issues/391) feat(profiles): style notes to profile values, with the mapping shown
- [x] [#392](https://github.com/jordanallenlewis/rushes/issues/392) feat(profiles): learn from my corrections: propose a profile diff from repeated feedback
- [x] [#395](https://github.com/jordanallenlewis/rushes/issues/395) feat(profiles): locks, seeds and recorded AI choices for a reproducible house style
- [x] [#396](https://github.com/jordanallenlewis/rushes/issues/396) feat(profiles): profile history, export and import
- [x] [#400](https://github.com/jordanallenlewis/rushes/issues/400) Source title-card and transition frames leak into pieces at cut joins
- [x] [#408](https://github.com/jordanallenlewis/rushes/issues/408) cut: cold open: lift the strongest line from later in the take to the head of the edit
- [x] [#409](https://github.com/jordanallenlewis/rushes/issues/409) qa: flag long stretches with no picture change (pattern-interrupt gap)
- [x] [#410](https://github.com/jordanallenlewis/rushes/issues/410) feat(captions): highlight the spoken word, the keywords, or both
- [x] [#412](https://github.com/jordanallenlewis/rushes/issues/412) parity: action- and reaction-driven zooms (region and reaction punch-ins, energetic preset)
- [x] [#413](https://github.com/jordanallenlewis/rushes/issues/413) parity: sound effects on content moments (hits, fails, punchlines) with density presets
- [x] [#420](https://github.com/jordanallenlewis/rushes/issues/420) cut: 'No room for the release' fails a run when the next piece starts on the release floor
- [x] [#425](https://github.com/jordanallenlewis/rushes/issues/425) qa: lip_sync should measure the offset the render adds, not the source's absolute probe reading
- [x] [#426](https://github.com/jordanallenlewis/rushes/issues/426) moves: soft-cut dissolves mix two different poses (double face) when the framing steps at a cut
- [x] [#428](https://github.com/jordanallenlewis/rushes/issues/428) analyze: fractional frame rates (29.97) fail with an off-by-one sample count
- [x] [#429](https://github.com/jordanallenlewis/rushes/issues/429) captions: a caption position change ends the cue mid-word and leaves a blank while the word is still spoken
- [x] [#430](https://github.com/jordanallenlewis/rushes/issues/430) cut: a repeat blocked by min_piece keeps both copies instead of removing just the doubled word
- [x] [#434](https://github.com/jordanallenlewis/rushes/issues/434) tests: intermittent KeyError 'duration' when ingesting a generated sample video on CI (xdist)
- [x] [#439](https://github.com/jordanallenlewis/rushes/issues/439) Graphics: burn a credit line on screen while credited footage is visible
- [x] [#440](https://github.com/jordanallenlewis/rushes/issues/440) moves: join pose lookup accepts face samples outside the documented 0.25 s window
- [x] [#452](https://github.com/jordanallenlewis/rushes/issues/452) Moves: style "energetic" plans no moves on a short take where "subtle" plans five
- [x] [#453](https://github.com/jordanallenlewis/rushes/issues/453) Review: a typed direction never reaches the agent, so Apply cannot act on it
- [x] [#454](https://github.com/jordanallenlewis/rushes/issues/454) Review: Apply after rejecting a decision starts no re-run, so the picture never changes
- [x] [#455](https://github.com/jordanallenlewis/rushes/issues/455) Review: Before / after cannot compare the skin or bokeh stage on a finished run
- [x] [#456](https://github.com/jordanallenlewis/rushes/issues/456) Review: a rejected decision is not marked on the picture
- [x] [#457](https://github.com/jordanallenlewis/rushes/issues/457) Review: undoing the only pending change leaves Save feedback marked unsaved
- [x] [#458](https://github.com/jordanallenlewis/rushes/issues/458) Review, Edit cuts: a click on the voice strip to seek can grab a cut handle and add a no-op edit
- [x] [#459](https://github.com/jordanallenlewis/rushes/issues/459) Review: show cuts in source time, so a removed pause or retake can be seen open and closed
- [x] [#460](https://github.com/jordanallenlewis/rushes/issues/460) Agent panel: "Worth a look" music suggestion wording is confusing on a talking-head take
- [x] [#463](https://github.com/jordanallenlewis/rushes/issues/463) feat(llm): schema-constrained output for structured LLM calls, with the failed rules fed back on retry
- [x] [#465](https://github.com/jordanallenlewis/rushes/issues/465) feat(voiceover): a stage that turns a written script into narration placed at cue times
- [x] [#466](https://github.com/jordanallenlewis/rushes/issues/466) ingest: join several source clips into one take
- [x] [#467](https://github.com/jordanallenlewis/rushes/issues/467) render: hold the last picture when narration or audio runs past the end of the video
- [x] [#468](https://github.com/jordanallenlewis/rushes/issues/468) Reframe: screen reframe can zoom into an empty region and hold it
- [x] [#469](https://github.com/jordanallenlewis/rushes/issues/469) moves: edits.json `moves` cannot veto or re-frame screen-reframe moves
- [x] [#470](https://github.com/jordanallenlewis/rushes/issues/470) sound: earshot provider fails with a seed outside the signed 32-bit range
- [x] [#471](https://github.com/jordanallenlewis/rushes/issues/471) brand: a brand cannot style card surfaces, and its accent is rejected on some templates
- [x] [#472](https://github.com/jordanallenlewis/rushes/issues/472) thumbnails: `[thumbnails.band]` settings are ignored
- [x] [#473](https://github.com/jordanallenlewis/rushes/issues/473) brand: add an optional watermark or bug on the video
- [x] [#474](https://github.com/jordanallenlewis/rushes/issues/474) scan: OCR false positives (phone numbers) fail the run when they have no box to blur
- [x] [#475](https://github.com/jordanallenlewis/rushes/issues/475) qa: `no_os_chrome` flags a web app's own navigation as OS chrome
- [x] [#476](https://github.com/jordanallenlewis/rushes/issues/476) brand: generate a branded intro/outro sting from brand.toml
- [x] [#477](https://github.com/jordanallenlewis/rushes/issues/477) render: the edit fade-in blacks out a `render.intro` bumper (same for a fade-out before an outro)
- [x] [#478](https://github.com/jordanallenlewis/rushes/issues/478) hardware: the Vulkan probe has no timeout and can hang a run forever
- [x] [#479](https://github.com/jordanallenlewis/rushes/issues/479) Replay model decisions from a reply cache (rushes run --replay)
- [x] [#480](https://github.com/jordanallenlewis/rushes/issues/480) cut: earned-value clause selection as a pure, exactly tested library
- [x] [#481](https://github.com/jordanallenlewis/rushes/issues/481) scan: a keep in edits.json can bring back a sentence the scan dropped
- [x] [#483](https://github.com/jordanallenlewis/rushes/issues/483) feat(edit): paint out a transient on-screen element (hover tooltip, notification) from a clean frame
- [x] [#484](https://github.com/jordanallenlewis/rushes/issues/484) feat(framing): content-fill and cut-text check for screen framing
- [x] [#485](https://github.com/jordanallenlewis/rushes/issues/485) feat(framing): allow a small capped upscale on high-DPI sources
- [x] [#488](https://github.com/jordanallenlewis/rushes/issues/488) audio: the join crossfade reads 10 ms of a dropped sentence into the mix
- [x] [#494](https://github.com/jordanallenlewis/rushes/issues/494) fix(cache): atomic_write fails when a concurrent GC deletes the target between exists() and stat()
- [x] [#495](https://github.com/jordanallenlewis/rushes/issues/495) rushes eval: run a corpus of takes and report a per-clip criteria vector
- [x] [#496](https://github.com/jordanallenlewis/rushes/issues/496) cut: opt-in earned-value selector against a frozen baseline, with blinded A/B compare
- [x] [#500](https://github.com/jordanallenlewis/rushes/issues/500) audio: room tone under joins can come from a sentence the scan dropped
- [x] [#507](https://github.com/jordanallenlewis/rushes/issues/507) cut: the editable-timeline export is written for rejected cuts and for redacted projects
- [x] [#509](https://github.com/jordanallenlewis/rushes/issues/509) scan: OCR and redaction cover only the main rush, and a missing OCR engine reads as clean
- [x] [#512](https://github.com/jordanallenlewis/rushes/issues/512) privacy: transcript text reaches remote models before any local check
- [x] [#514](https://github.com/jordanallenlewis/rushes/issues/514) privacy: decide what coverage clears media sent to a remote worker
- [x] [#515](https://github.com/jordanallenlewis/rushes/issues/515) privacy: cut engines, the intro tail and thumbnails read sentences the scan dropped
- [x] [#517](https://github.com/jordanallenlewis/rushes/issues/517) feat(transcribe): ASR primer and vocabulary in every window, whisper.cpp flags, batched path with clip timestamps
- [x] [#520](https://github.com/jordanallenlewis/rushes/issues/520) render: finished master runs a constant 1-4 frames early against edl.json output times
- [x] [#525](https://github.com/jordanallenlewis/rushes/issues/525) test: two timing-sensitive tests fail on slow CI runners
- [x] [#528](https://github.com/jordanallenlewis/rushes/issues/528) scan: an email address in a screen recording stays visible in frames the OCR scan did not sample
- [x] [#529](https://github.com/jordanallenlewis/rushes/issues/529) test(cards): the DNS-deadline test fails when another test's server thread ends meanwhile
- [x] [#531](https://github.com/jordanallenlewis/rushes/issues/531) style: import a brand kit folder (fonts, colours, logo, LUT) into brand.toml and profile keys with provenance
- [x] [#535](https://github.com/jordanallenlewis/rushes/issues/535) style: import an audio library folder with one licence declaration, auto-tags and a correction table
- [x] [#538](https://github.com/jordanallenlewis/rushes/issues/538) moves: a clamped pull-out of 3 frames fails moves_smooth (the planner emits a step it meant to hide)
- [x] [#542](https://github.com/jordanallenlewis/rushes/issues/542) captions: an empty caption plate flashes between back-to-back burned-in cues
- [x] [#546](https://github.com/jordanallenlewis/rushes/issues/546) Invocation contracts and "what ran" records for ASR, matte and the encoders
- [x] [#548](https://github.com/jordanallenlewis/rushes/issues/548) feedback: apply plain-words notes with a this-video / always scope, locked keys and a change report
- [x] [#552](https://github.com/jordanallenlewis/rushes/issues/552) Invocation contracts for every component Rushes calls, with a coverage table
- [x] [#556](https://github.com/jordanallenlewis/rushes/issues/556) test(serve): run waiter thread dies on 3.11 when coverage's settrace races a concurrent thread start
- [x] [#559](https://github.com/jordanallenlewis/rushes/issues/559) test: test_start_and_api_delete_racing_at_a_barrier_never_both_win is flaky under load
- [x] [#562](https://github.com/jordanallenlewis/rushes/issues/562) cut: pick the best take of each scripted line across many clips
- [x] [#563](https://github.com/jordanallenlewis/rushes/issues/563) agent: complete the MCP server (feedback and export tools, contract drift test, how-to)
- [x] [#564](https://github.com/jordanallenlewis/rushes/issues/564) ingest: a footage log for a folder of rushes, and find-by-words
- [x] [#565](https://github.com/jordanallenlewis/rushes/issues/565) audio: attenuate breaths, mouth clicks and mic bumps
- [x] [#571](https://github.com/jordanallenlewis/rushes/issues/571) feedback: batch notes to a v2 proxy in one pass, with a risk-ranked review list
- [x] [#577](https://github.com/jordanallenlewis/rushes/issues/577) skills: SKILL.md to edit a talking-head take end to end
- [x] [#579](https://github.com/jordanallenlewis/rushes/issues/579) skills: a skill for reviewing a finished video and applying notes
- [x] [#580](https://github.com/jordanallenlewis/rushes/issues/580) cli: `rushes skills install` copies the bundled agent skills into your agent's folder
- [x] [#587](https://github.com/jordanallenlewis/rushes/issues/587) doctor: list the AI agent CLIs and local models already on this machine
- [x] [#588](https://github.com/jordanallenlewis/rushes/issues/588) agent: a second adapter for the agent port, to prove it is vendor-neutral
- [x] [#589](https://github.com/jordanallenlewis/rushes/issues/589) agent: check vendor terms for driving a user's own agent CLI, and record the outcome
- [x] [#590](https://github.com/jordanallenlewis/rushes/issues/590) Desktop app: spike a small native shell around the local studio
- [x] [#596](https://github.com/jordanallenlewis/rushes/issues/596) setup: find other computers on the network that can lend a GPU
- [x] [#597](https://github.com/jordanallenlewis/rushes/issues/597) setup: connect AI services from one screen
- [x] [#598](https://github.com/jordanallenlewis/rushes/issues/598) setup: a guided first run for footage, AI and hardware
- [x] [#601](https://github.com/jordanallenlewis/rushes/issues/601) Review: circle something on the frame and attach the note to that spot
- [x] [#602](https://github.com/jordanallenlewis/rushes/issues/602) Review: dragging a cut edge in Edit cuts is saved as a note and never changes the cut
- [x] [#651](https://github.com/jordanallenlewis/rushes/issues/651) About one in six first runs on the sample take fails its final check
- [x] [#663](https://github.com/jordanallenlewis/rushes/issues/663) qa: reading time for cards and end cards, sharing the captions' max_cps
- [x] [#664](https://github.com/jordanallenlewis/rushes/issues/664) cut: let the voice lead (or trail) a picture change, and measure the offset in the output
- [x] [#665](https://github.com/jordanallenlewis/rushes/issues/665) audio: dip the music bed before the top-salience moment, with a QA measurement
- [x] [#683](https://github.com/jordanallenlewis/rushes/issues/683) thumbnails: concept validator rejects 'the' as a video name, then fallback headlines are filler words
- [x] [#684](https://github.com/jordanallenlewis/rushes/issues/684) studio: a run with many failed checks says 'failed a check' and offers only the first gate's remedy
- [x] [#689](https://github.com/jordanallenlewis/rushes/issues/689) bokeh: a duplicate silhouette of the speaker shows in the blurred background (white or black ghost)
- [x] [#690](https://github.com/jordanallenlewis/rushes/issues/690) render: picture freezes for 1.5 s while speech continues
- [x] [#691](https://github.com/jordanallenlewis/rushes/issues/691) cut: video ends mid-word and the caption pretends the sentence finished
- [x] [#692](https://github.com/jordanallenlewis/rushes/issues/692) trims: stutters, abandoned restarts and long filled pauses stay in; captions hide them
- [x] [#693](https://github.com/jordanallenlewis/rushes/issues/693) captions: words split across cues, pause commas, stray capitals, domain terms misheard
- [x] [#694](https://github.com/jordanallenlewis/rushes/issues/694) b-roll: clips contradict the words, repeat, and captions or the inset cover charts
- [x] [#695](https://github.com/jordanallenlewis/rushes/issues/695) edit: dissolves across moving hands ghost; big pose jumps between near-identical framings
- [x] [#696](https://github.com/jordanallenlewis/rushes/issues/696) ingest: detect damaged source frames (black or banded) and keep them out of the cut and the plates
- [x] [#701](https://github.com/jordanallenlewis/rushes/issues/701) test: test_worker_jobs_abort_on_lease_expiry_and_explicit_cancel is flaky (thread still alive)
- [x] [#717](https://github.com/jordanallenlewis/rushes/issues/717) render: window path fails when a take's video starts after its sound
- [x] [#723](https://github.com/jordanallenlewis/rushes/issues/723) serve: real endpoints for the studio's hardware, workers and profile screens
- [x] [#724](https://github.com/jordanallenlewis/rushes/issues/724) studio: keep every saved preference across desktop launches
- [x] [#730](https://github.com/jordanallenlewis/rushes/issues/730) smoke: give the screen fixture real readable text so screen_readable measures text
- [x] [#732](https://github.com/jordanallenlewis/rushes/issues/732) review pack: trimming one cut regroups captions far from it
- [x] [#733](https://github.com/jordanallenlewis/rushes/issues/733) edits schema: allow pull-out and drift move kinds so they can be vetoed
- [x] [#771](https://github.com/jordanallenlewis/rushes/issues/771) studio: per-project device choices and profile choices are lost when serve starts on another port
- [x] [#775](https://github.com/jordanallenlewis/rushes/issues/775) llm: use a signed-in agent program (Claude Code, Codex) for the text steps
- [x] [#776](https://github.com/jordanallenlewis/rushes/issues/776) workers: use several computers on your network from one studio
- [x] [#777](https://github.com/jordanallenlewis/rushes/issues/777) ai: give each job to the service that is good at it, and review the draft
- [x] [#778](https://github.com/jordanallenlewis/rushes/issues/778) hardware page: say what each device does instead of "not used"
- [x] [#817](https://github.com/jordanallenlewis/rushes/issues/817) A connected agent cannot start an edit before it has read the Rushes skills
- [x] [#836](https://github.com/jordanallenlewis/rushes/issues/836) remote worker: return to the graphics card after a failed start, and show the real device
- [x] [#852](https://github.com/jordanallenlewis/rushes/issues/852) cut: one tight word must not stop the whole video
- [x] [#882](https://github.com/jordanallenlewis/rushes/issues/882) Captions: a word after a pause lights up when its sound starts
- [x] [#883](https://github.com/jordanallenlewis/rushes/issues/883) Moves: no 4 % framing jump at a chapter start
- [x] [#894](https://github.com/jordanallenlewis/rushes/issues/894) Captions show "Uh," from a dropped sentence that starts in the kept tail
- [x] [#1025](https://github.com/jordanallenlewis/rushes/issues/1025) Review: let people correct the words of a caption
- [x] [#1030](https://github.com/jordanallenlewis/rushes/issues/1030) Profiles: choosing how much it asks at first shows an error although it is saved
- [x] [#1032](https://github.com/jordanallenlewis/rushes/issues/1032) Desktop app: offer the graphics filters, so skin and blur run on the computer's own card
- [x] [#1033](https://github.com/jordanallenlewis/rushes/issues/1033) MCP: an agent can do the whole edit, from a new project to a signed-off result
- [x] [#1115](https://github.com/jordanallenlewis/rushes/issues/1115) Publishing can upload a Short that is older than the edit
- [x] [#1117](https://github.com/jordanallenlewis/rushes/issues/1117) publish: an old description can go out with a sentence that was cut
- [x] [#1119](https://github.com/jordanallenlewis/rushes/issues/1119) An agent can switch off "ask me about the storyboard"
- [x] [#1217](https://github.com/jordanallenlewis/rushes/issues/1217) A paused edit locks its project when the studio crashes
- [x] [#1220](https://github.com/jordanallenlewis/rushes/issues/1220) A paused agent run locks its project when the agent program is killed
- [x] [#1225](https://github.com/jordanallenlewis/rushes/issues/1225) A run fails after the project folder was renamed or moved
- [x] [#1227](https://github.com/jordanallenlewis/rushes/issues/1227) An agent is refused a project's status when a step key reads as a card number
- [x] [#1231](https://github.com/jordanallenlewis/rushes/issues/1231) On a Mac, Stop leaves the project locked until the studio is started again
- [x] [#1233](https://github.com/jordanallenlewis/rushes/issues/1233) On a Mac, an emoji can stop an edit, and captions in other scripts are measured wrongly
- [x] [#1235](https://github.com/jordanallenlewis/rushes/issues/1235) Studio: "Remove filler words." cuts a whole sentence
- [x] [#1238](https://github.com/jordanallenlewis/rushes/issues/1238) The loudest moment without words is no longer the one that is kept
- [x] [#1239](https://github.com/jordanallenlewis/rushes/issues/1239) An id Rushes made itself is refused as a phone number, so an AI service gets no request
- [x] [#1241](https://github.com/jordanallenlewis/rushes/issues/1241) Studio: AI settings show raw ids, and a clip of hands is described as the speaker
- [x] [#1245](https://github.com/jordanallenlewis/rushes/issues/1245) A change typed in the studio is recorded as the model's and never offered to keep
- [x] [#1248](https://github.com/jordanallenlewis/rushes/issues/1248) "Bigger captions" makes them smaller when the video has its own caption size
- [x] [#1249](https://github.com/jordanallenlewis/rushes/issues/1249) Pausing an edit does not pause commands that generate media
- [x] [#1251](https://github.com/jordanallenlewis/rushes/issues/1251) Studio: five small faults seen in a full pass (made changes still offered, "Not now" forgotten, inspector over the player)
- [x] [#1253](https://github.com/jordanallenlewis/rushes/issues/1253) Subtitle files are early by the length of the intro in emphasis mode
- [x] [#1254](https://github.com/jordanallenlewis/rushes/issues/1254) A time in a request for a caption setting is ignored, and the whole video changes
- [x] [#1258](https://github.com/jordanallenlewis/rushes/issues/1258) A note such as "Drop its volume by 3 dB" cuts the sentence
- [x] [#1259](https://github.com/jordanallenlewis/rushes/issues/1259) After a typed change the finished video stays empty until the page is reloaded
- [x] [#1297](https://github.com/jordanallenlewis/rushes/issues/1297) Linux app: the storyboard does not play when the sound output does not run
- [x] [#1300](https://github.com/jordanallenlewis/rushes/issues/1300) The example project shows a real recording
- [x] [#1303](https://github.com/jordanallenlewis/rushes/issues/1303) A held last picture is sometimes the one before it

### 0.5: Shared styles

55 of 120 done

Browse styles other people made and use, look at examples, get one with a click, and rate or comment on it. Free, with no account needed to browse or download. Ships before the announcement.

- [ ] [#810](https://github.com/jordanallenlewis/rushes/issues/810) desktop: use the graphics card without a terminal step (P0)
- [ ] [#815](https://github.com/jordanallenlewis/rushes/issues/815) The bundled editing skills guide every AI job, loaded by Rushes itself (P0)
- [ ] [#816](https://github.com/jordanallenlewis/rushes/issues/816) A finished edit proves that the best tools were used, or says why not (P0)
- [ ] [#824](https://github.com/jordanallenlewis/rushes/issues/824) feat(profiles): a profile file that is safe to share and looks the same later (P0)
- [ ] [#825](https://github.com/jordanallenlewis/rushes/issues/825) feat(profiles): get, try, update and publish styles from rushes.cloud (P0)
- [ ] [#826](https://github.com/jordanallenlewis/rushes/issues/826) feat(ui): browse styles, look at examples and get one in the studio (P0)
- [ ] [#827](https://github.com/jordanallenlewis/rushes/issues/827) feat(ui): ratings, comments and reports for shared styles (P0)
- [ ] [#829](https://github.com/jordanallenlewis/rushes/issues/829) docs: a starter set of polished styles for the first day (P0)
- [ ] [#849](https://github.com/jordanallenlewis/rushes/issues/849) storyboard: a playable sketch of the whole video before any heavy work (P0)
- [ ] [#850](https://github.com/jordanallenlewis/rushes/issues/850) edits: undo anything, in any order, and remake only what changed (P0)
- [ ] [#1034](https://github.com/jordanallenlewis/rushes/issues/1034) Storyboard: a request in words changes the board (today: "There is no cut to edit") (P0)
- [ ] [#1045](https://github.com/jordanallenlewis/rushes/issues/1045) An update during a sign-off makes a Hands-on edit start over (P0)
- [ ] [#1047](https://github.com/jordanallenlewis/rushes/issues/1047) Spoken words as large type beside the speaker (P0)
- [ ] [#1048](https://github.com/jordanallenlewis/rushes/issues/1048) Explainer scenes drawn for the video, each picture growing out of the last (P0)
- [ ] [#1049](https://github.com/jordanallenlewis/rushes/issues/1049) Copy the look of a video you like, not only its rhythm (P0)
- [ ] [#1099](https://github.com/jordanallenlewis/rushes/issues/1099) Make a clip or a picture for a storyboard part, inside the studio (P0)
- [ ] [#1100](https://github.com/jordanallenlewis/rushes/issues/1100) Find free footage for a storyboard part, with its source and terms kept (P0)
- [ ] [#1142](https://github.com/jordanallenlewis/rushes/issues/1142) Storyboard: several ideas, compared and improved over rounds until it is strong, before anyone is asked (P0)
- [ ] [#1143](https://github.com/jordanallenlewis/rushes/issues/1143) Thumbnails: many ideas, looked at and improved over rounds, only strong ones shown (P0)
- [ ] [#1146](https://github.com/jordanallenlewis/rushes/issues/1146) The whole studio works like the Storyboard: one plan from four design reviews (P0)
- [ ] [#1147](https://github.com/jordanallenlewis/rushes/issues/1147) Studio 1: a change does exactly what was asked, and the result is what was approved (P0)
- [ ] [#1148](https://github.com/jordanallenlewis/rushes/issues/1148) Studio 2: everything is saved at once, and one line says what is happening (P0)
- [ ] [#1284](https://github.com/jordanallenlewis/rushes/issues/1284) A library of references that every edit and thumbnail uses, with proof (P0)
- [ ] [#828](https://github.com/jordanallenlewis/rushes/issues/828) feat(profiles): a signed list of shared styles that works when the site is down (P1)
- [ ] [#864](https://github.com/jordanallenlewis/rushes/issues/864) studio: the right bar is one conversation with the agent (P1)
- [ ] [#866](https://github.com/jordanallenlewis/rushes/issues/866) perf: use a paired computer's processor and GPU for every heavy stage (P1)
- [ ] [#870](https://github.com/jordanallenlewis/rushes/issues/870) feat(ai): prove every AI step keeps its editing skills for the whole run (P1)
- [ ] [#903](https://github.com/jordanallenlewis/rushes/issues/903) Device mesh: share every heavy step between all paired devices, the hardest work on the strongest (P1)
- [ ] [#904](https://github.com/jordanallenlewis/rushes/issues/904) Make a whole video from an idea: a director agent on top, one maker per piece (P1)
- [ ] [#905](https://github.com/jordanallenlewis/rushes/issues/905) Anonymous usage and speed reports, on by default, easy to see and switch off (P1)
- [ ] [#910](https://github.com/jordanallenlewis/rushes/issues/910) Device mesh: pairing works in both directions (P1)
- [ ] [#997](https://github.com/jordanallenlewis/rushes/issues/997) A broken-off sentence start stays in the video although the storyboard shows it clean (P1)
- [ ] [#1019](https://github.com/jordanallenlewis/rushes/issues/1019) Storyboard: the loud moment nobody talks over is left out and cannot be brought back (P1)
- [ ] [#1031](https://github.com/jordanallenlewis/rushes/issues/1031) Profiles: allow an AI service for one profile only, from the studio (P1)
- [ ] [#1062](https://github.com/jordanallenlewis/rushes/issues/1062) Hands-on: ask for the cut before the slow steps, with a picture to judge it (P1)
- [ ] [#1069](https://github.com/jordanallenlewis/rushes/issues/1069) Live player: chat changes, camera moves, captions, and edits planned outside the studio (P1)
- [ ] [#1073](https://github.com/jordanallenlewis/rushes/issues/1073) Thumbnails: never build one on a broken frame or on a moment the edit left out (P1)
- [ ] [#1101](https://github.com/jordanallenlewis/rushes/issues/1101) Light matching turns bright windows cyan and shifts a shirt's colour (P1)
- [ ] [#1104](https://github.com/jordanallenlewis/rushes/issues/1104) Live player: a part that was brought back plays without captions and framing until the update (P1)
- [ ] [#1107](https://github.com/jordanallenlewis/rushes/issues/1107) Every cut says why in one plain sentence, everywhere the same (P1)
- [ ] [#1150](https://github.com/jordanallenlewis/rushes/issues/1150) Studio 4: one look, with a clear start on every page (P1)
- [ ] [#1151](https://github.com/jordanallenlewis/rushes/issues/1151) Studio 5: one Edit page and one Export page (P1)
- [ ] [#1152](https://github.com/jordanallenlewis/rushes/issues/1152) Words and captions: the small faults left after #1144 (P1)
- [ ] [#1154](https://github.com/jordanallenlewis/rushes/issues/1154) The mark for generated media: a yes in meta.json must reach the upload, and other small faults (P1)
- [ ] [#1156](https://github.com/jordanallenlewis/rushes/issues/1156) Whole edit through an assistant: hidden words that are patterns still show, and other small faults (P1)
- [ ] [#1169](https://github.com/jordanallenlewis/rushes/issues/1169) Continue in another editor: export the whole project from the studio, proven in Premiere, Resolve, Final Cut and Kdenlive (P1)
- [ ] [#1178](https://github.com/jordanallenlewis/rushes/issues/1178) Report a problem from the studio, with everything needed to repeat it (P1)
- [ ] [#1206](https://github.com/jordanallenlewis/rushes/issues/1206) Graphics plugins that run as their own program fail after drawing (P1)
- [ ] [#1408](https://github.com/jordanallenlewis/rushes/issues/1408) The 20 largest improvements to Rushes (P1)
- [ ] [#1411](https://github.com/jordanallenlewis/rushes/issues/1411) Desktop app: a switch for nightly versions (P1)
- [ ] [#979](https://github.com/jordanallenlewis/rushes/issues/979) A run that waits for its storyboard is shown as failed (P2)
- [ ] [#988](https://github.com/jordanallenlewis/rushes/issues/988) studio: a failed final check is called "failed" and "ready" on the same page (P2)
- [ ] [#995](https://github.com/jordanallenlewis/rushes/issues/995) A word that sounds on over a scene cut in the recording loses its end (P2)
- [ ] [#996](https://github.com/jordanallenlewis/rushes/issues/996) Light matching leaves a visible step between two differently graded stretches and does not say so (P2)
- [ ] [#1018](https://github.com/jordanallenlewis/rushes/issues/1018) Phone: a long project name breaks into one word per line and runs under the status label (P2)
- [ ] [#1075](https://github.com/jordanallenlewis/rushes/issues/1075) Thumbnails: change the words and the frame of each one in the studio (P2)
- [ ] [#1126](https://github.com/jordanallenlewis/rushes/issues/1126) Tests: whole-video tests should share one finished sample edit (3.7x the computing time since 21 December) (P2)
- [ ] [#1128](https://github.com/jordanallenlewis/rushes/issues/1128) Render: one repeated picture in the crossfade from the intro (FFmpeg 6.1) (P2)
- [ ] [#1153](https://github.com/jordanallenlewis/rushes/issues/1153) Model server, styles and agent panel: the small faults left after #1144 (P2)
- [ ] [#1157](https://github.com/jordanallenlewis/rushes/issues/1157) Copy a look: vertical captions are missed, and other small faults (P2)
- [ ] [#1209](https://github.com/jordanallenlewis/rushes/issues/1209) Thumbnails: the face style stops when a video has a fixed headline but no title (P2)
- [ ] [#969](https://github.com/jordanallenlewis/rushes/issues/969) Device mesh: every device sees the same devices and projects
- [ ] [#1121](https://github.com/jordanallenlewis/rushes/issues/1121) Say "style" everywhere people read "profile"
- [ ] [#1159](https://github.com/jordanallenlewis/rushes/issues/1159) Run the page picture tests with a real browser in CI
- [ ] [#1162](https://github.com/jordanallenlewis/rushes/issues/1162) Publish, sound, picture and docs: the small faults left after #1161
- [x] [#831](https://github.com/jordanallenlewis/rushes/issues/831) feat(publish): connect YouTube in the studio, publish and schedule from there
- [x] [#832](https://github.com/jordanallenlewis/rushes/issues/832) feat(publish): publish to Instagram, TikTok and other platforms from the studio
- [x] [#865](https://github.com/jordanallenlewis/rushes/issues/865) feat(ui): name each computer and list its parts under it
- [x] [#868](https://github.com/jordanallenlewis/rushes/issues/868) fix(captions): spell names as the signs in the picture show them
- [x] [#869](https://github.com/jordanallenlewis/rushes/issues/869) feat(captions): one line, the spoken word highlighted, and no cards by default
- [x] [#877](https://github.com/jordanallenlewis/rushes/issues/877) Moves: a slow zoom must not hurry back and turn round
- [x] [#893](https://github.com/jordanallenlewis/rushes/issues/893) studio: the Run page shows the video first and only the steps this edit needs
- [x] [#895](https://github.com/jordanallenlewis/rushes/issues/895) Pairing: say what a computer is missing, and download it with one approval
- [x] [#896](https://github.com/jordanallenlewis/rushes/issues/896) Desktop: keep running in the background when the window is closed
- [x] [#898](https://github.com/jordanallenlewis/rushes/issues/898) Highlights: a long recording's shots can all come from one part of it
- [x] [#900](https://github.com/jordanallenlewis/rushes/issues/900) Covers: footage without a face gets an empty background instead of its best frame
- [x] [#901](https://github.com/jordanallenlewis/rushes/issues/901) Cut: a pause slightly over the limit stops the whole edit
- [x] [#902](https://github.com/jordanallenlewis/rushes/issues/902) The start check calls faint room sound speech and refuses a good edit
- [x] [#906](https://github.com/jordanallenlewis/rushes/issues/906) Keep the choices from a finished video as my style
- [x] [#907](https://github.com/jordanallenlewis/rushes/issues/907) Screen recordings: no small zooms and shifts at every cut
- [x] [#908](https://github.com/jordanallenlewis/rushes/issues/908) Sharing on Windows: say what the firewall question is, and when it blocks the other computer
- [x] [#909](https://github.com/jordanallenlewis/rushes/issues/909) Windows: one MSI installer that looks like Rushes
- [x] [#921](https://github.com/jordanallenlewis/rushes/issues/921) A helping device keeps copies of footage until its disk is full
- [x] [#922](https://github.com/jordanallenlewis/rushes/issues/922) Covers: offer fewer rather than a weak one
- [x] [#939](https://github.com/jordanallenlewis/rushes/issues/939) cut.min_piece is not kept for a single word between two long pauses
- [x] [#940](https://github.com/jordanallenlewis/rushes/issues/940) The final pause check refuses pauses the edit kept on purpose
- [x] [#974](https://github.com/jordanallenlewis/rushes/issues/974) A local model that is still loading costs five minutes and then counts as missing
- [x] [#975](https://github.com/jordanallenlewis/rushes/issues/975) Thumbnails for a video without a face: same line three times, weak frames
- [x] [#983](https://github.com/jordanallenlewis/rushes/issues/983) A recording whose sound track is silent is cut to its last half second, then the run stops
- [x] [#987](https://github.com/jordanallenlewis/rushes/issues/987) studio: agent messages that only say "I found something worth checking"
- [x] [#989](https://github.com/jordanallenlewis/rushes/issues/989) Captions moved to a named place can cover the speaker's face, and no check says so
- [x] [#991](https://github.com/jordanallenlewis/rushes/issues/991) Background blur: bokeh_band_range fails on near-black pixels nobody can see
- [x] [#992](https://github.com/jordanallenlewis/rushes/issues/992) A piece that starts one frame inside a title card gets its cut-out from the card
- [x] [#993](https://github.com/jordanallenlewis/rushes/issues/993) Storyboard: an opening line without quiet before it is only noticed by the final check
- [x] [#994](https://github.com/jordanallenlewis/rushes/issues/994) Storyboard: two clips close together leave a flash of the speaker between them
- [x] [#998](https://github.com/jordanallenlewis/rushes/issues/998) Captions: the highlighted word can be unreadable over a chart of the same colour
- [x] [#999](https://github.com/jordanallenlewis/rushes/issues/999) Clips that run through years start at the beginning, so the dates contradict the words
- [x] [#1000](https://github.com/jordanallenlewis/rushes/issues/1000) A blended cut shows moving hands twice
- [x] [#1003](https://github.com/jordanallenlewis/rushes/issues/1003) A clip's own layout in the profile is ignored once a storyboard is approved
- [x] [#1016](https://github.com/jordanallenlewis/rushes/issues/1016) Storyboard: speech is missed, and the same recording gives different words each time
- [x] [#1017](https://github.com/jordanallenlewis/rushes/issues/1017) Sound: peaky speech misses the loudness target, and the voice's volume wanders
- [x] [#1043](https://github.com/jordanallenlewis/rushes/issues/1043) Moves: a style can't cut to a closer framing, two limits rule each other out
- [x] [#1050](https://github.com/jordanallenlewis/rushes/issues/1050) Play and change the finished edit at once, before the full render
- [x] [#1061](https://github.com/jordanallenlewis/rushes/issues/1061) Review: cut a single word by clicking it
- [x] [#1063](https://github.com/jordanallenlewis/rushes/issues/1063) Mark a video as containing generated pictures by itself
- [x] [#1064](https://github.com/jordanallenlewis/rushes/issues/1064) A misheard "false start" is written into the captions
- [x] [#1070](https://github.com/jordanallenlewis/rushes/issues/1070) The bundled sample fails two final checks with the default settings
- [x] [#1074](https://github.com/jordanallenlewis/rushes/issues/1074) The Short you choose in edits.json is ignored
- [x] [#1076](https://github.com/jordanallenlewis/rushes/issues/1076) A build that waits for a sign-off reports an internal error
- [x] [#1077](https://github.com/jordanallenlewis/rushes/issues/1077) A small change waits for all thumbnails before the video renders
- [x] [#1080](https://github.com/jordanallenlewis/rushes/issues/1080) Generated music with long silent parts is used as it is, so the music stops before the end
- [x] [#1082](https://github.com/jordanallenlewis/rushes/issues/1082) Generated clips stutter: made at 24 frames per second, shown in a 30 fps film
- [x] [#1086](https://github.com/jordanallenlewis/rushes/issues/1086) Background blur runs mostly on the processor even with a graphics card
- [x] [#1088](https://github.com/jordanallenlewis/rushes/issues/1088) Pictures added to a style after the storyboard is approved never show, and nothing says so
- [x] [#1089](https://github.com/jordanallenlewis/rushes/issues/1089) Your own music track: choose where it starts, or let its ending meet the end of the video
- [x] [#1098](https://github.com/jordanallenlewis/rushes/issues/1098) Charts and maps from a data file, drawn by Rushes and timed to the words
- [x] [#1102](https://github.com/jordanallenlewis/rushes/issues/1102) Show the real page when you name it: from the storyboard, on the word
- [x] [#1108](https://github.com/jordanallenlewis/rushes/issues/1108) Making a picture with the local scene model fills the computer's memory
- [x] [#1149](https://github.com/jordanallenlewis/rushes/issues/1149) Studio 3: from an empty start to a storyboard in two clicks
- [x] [#1210](https://github.com/jordanallenlewis/rushes/issues/1210) Subtitles only where they help: choose Automatic, On or Off for each video

### 0.6: Edit anything

0 of 32 done

Every AI decision is an editable object on a timeline; manual edits are locked and survive re-runs.

- [ ] [#86](https://github.com/jordanallenlewis/rushes/issues/86) feat(generate): vendor-neutral media generation (local models first, any API or subscription CLI opt-in) (P1)
- [ ] [#160](https://github.com/jordanallenlewis/rushes/issues/160) Understand the video before editing it: one context timeline that every edit decision follows (P1)
- [ ] [#297](https://github.com/jordanallenlewis/rushes/issues/297) transitions: shape- and colour-matched transitions chosen from the frames (P1)
- [ ] [#299](https://github.com/jordanallenlewis/rushes/issues/299) montage: a wall of outputs that can resolve into a mark (P1)
- [ ] [#388](https://github.com/jordanallenlewis/rushes/issues/388) House style: refine a profile until Rushes edits in your style (P1)
- [ ] [#1177](https://github.com/jordanallenlewis/rushes/issues/1177) A style that explains on paper beside the speaker (P1)
- [ ] [#57](https://github.com/jordanallenlewis/rushes/issues/57) Timeline editor: every AI decision is an editable object (P2)
- [ ] [#58](https://github.com/jordanallenlewis/rushes/issues/58) Manual edits are locked and survive re-runs (P2)
- [ ] [#159](https://github.com/jordanallenlewis/rushes/issues/159) J-cuts and L-cuts: let the sound lead or trail the picture at a cut (P2)
- [ ] [#161](https://github.com/jordanallenlewis/rushes/issues/161) Scene behind the presenter: show the topic without losing the face (P2)
- [ ] [#162](https://github.com/jordanallenlewis/rushes/issues/162) Text and cards between the presenter and the background (P2)
- [ ] [#163](https://github.com/jordanallenlewis/rushes/issues/163) Colour as a signal: grey for an aside, colour for the active speaker (P2)
- [ ] [#167](https://github.com/jordanallenlewis/rushes/issues/167) Old television and tape look for the presenter, for one phrase at a time (P2)
- [ ] [#174](https://github.com/jordanallenlewis/rushes/issues/174) shorts: split the frame for a wide insert instead of floating it on the presenter (P2)
- [ ] [#393](https://github.com/jordanallenlewis/rushes/issues/393) feat(profiles): learn from my own reference videos: measure pacing, zooms and captions (P2)
- [ ] [#397](https://github.com/jordanallenlewis/rushes/issues/397) feat(ui): a style panel with progressive disclosure (P2)
- [ ] [#541](https://github.com/jordanallenlewis/rushes/issues/541) Narration-led shot list: map each script sentence to its proof region and let that drive the take build (P2)
- [ ] [#813](https://github.com/jordanallenlewis/rushes/issues/813) Ask "why this cut?" while editing and get an answer from the edit's own reasons (P2)
- [ ] [#1112](https://github.com/jordanallenlewis/rushes/issues/1112) Explainer maps: calmer arrival, a living sea while the camera rises, and the ink style (P2)
- [ ] [#1175](https://github.com/jordanallenlewis/rushes/issues/1175) Library: see everything Rushes can use, moving, and pick it for your next video (P2)
- [ ] [#87](https://github.com/jordanallenlewis/rushes/issues/87) feat(ui): right-click context menus in the studio (P3)
- [ ] [#164](https://github.com/jordanallenlewis/rushes/issues/164) Object showcase: cut-out objects on a brand backdrop, one per spoken name (P3)
- [ ] [#165](https://github.com/jordanallenlewis/rushes/issues/165) Conversation scene: rebuild a chat and follow it message by message (P3)
- [ ] [#346](https://github.com/jordanallenlewis/rushes/issues/346) feat(sound): installable sound packs with hash-checked manifests and a sound per card kind (P3)
- [ ] [#394](https://github.com/jordanallenlewis/rushes/issues/394) feat(profiles): one transitions section for the house default per join kind (P3)
- [ ] [#666](https://github.com/jordanallenlewis/rushes/issues/666) sfx: one bridge sound across two or three close cuts (P3)
- [ ] [#667](https://github.com/jordanallenlewis/rushes/issues/667) sfx/graphics: snap events (never cuts) to the beat under a music bed (P3)
- [ ] [#668](https://github.com/jordanallenlewis/rushes/issues/668) qa: report subject position on both sides of each cut (info only) (P3)
- [ ] [#669](https://github.com/jordanallenlewis/rushes/issues/669) qa: check the final hold is still and long enough to read (P3)
- [ ] [#814](https://github.com/jordanallenlewis/rushes/issues/814) Measured scores for real AI services in the per-job benchmark (P3)
- [ ] [#1174](https://github.com/jordanallenlewis/rushes/issues/1174) Try Bloodshot as an optional tool for 3D inserts and openings (P3)
- [ ] [#1255](https://github.com/jordanallenlewis/rushes/issues/1255) Subtitles on or off for one part of a video

### 0.7: Formats proven on a public benchmark

0 of 14 done

Every default format passes the QA gates on a public benchmark set, with published speed and memory numbers.

- [ ] [#61](https://github.com/jordanallenlewis/rushes/issues/61) Speed: thumbnails, skin evening and background blur dominate a CPU run (P0)
- [ ] [#91](https://github.com/jordanallenlewis/rushes/issues/91) thumbnails: pick candidates cheaply, batch the cut-outs, and show the real compute lanes (part of #61) (P1)
- [ ] [#301](https://github.com/jordanallenlewis/rushes/issues/301) Matte: motion-blurred fingertips keep their alpha to the blur's edge, without hard steps in the cut-out (P1)
- [ ] [#561](https://github.com/jordanallenlewis/rushes/issues/561) qa: re-transcribe the finished master and compare it with the plan (P1)
- [ ] [#45](https://github.com/jordanallenlewis/rushes/issues/45) Public benchmark set and a QA gate per default format (P2)
- [ ] [#46](https://github.com/jordanallenlewis/rushes/issues/46) Performance budgets in `rushes bench` (P2)
- [ ] [#74](https://github.com/jordanallenlewis/rushes/issues/74) A CPU-safe demo hardware preset and profile (P2)
- [ ] [#83](https://github.com/jordanallenlewis/rushes/issues/83) feat(profiles): product launch video profile (P2)
- [ ] [#302](https://github.com/jordanallenlewis/rushes/issues/302) NASA benchmark: prove the interview qa gates and the thumbnail scorecard end to end (P2)
- [ ] [#304](https://github.com/jordanallenlewis/rushes/issues/304) thumbnails: complete the appeal score, distinct concept families, face scale, typography presets, capture help (P2)
- [ ] [#336](https://github.com/jordanallenlewis/rushes/issues/336) feat(profiles): `lecture` built-in profile for a recorded talk or class (P2)
- [ ] [#73](https://github.com/jordanallenlewis/rushes/issues/73) Torch-based matte, depth and speech engines for ZeroGPU-style hosts (P3)
- [ ] [#118](https://github.com/jordanallenlewis/rushes/issues/118) thumbnails: frame picker uses hand-tuned scores, learn the ranking from labelled frames (P3)
- [ ] [#305](https://github.com/jordanallenlewis/rushes/issues/305) thumbnails: 2.5D relighting, 12-20 judged candidates, study-set win rate, hero objects (P3)

### 0.8: Publish and accessible outputs

2 of 8 done

Private-by-default publishing with read-back to the main platforms, and captions delivered as accessible files.

- [ ] [#414](https://github.com/jordanallenlewis/rushes/issues/414) parity: layered timeline export with every decision on its own track (Premiere, Resolve, Final Cut) (P1)
- [ ] [#343](https://github.com/jordanallenlewis/rushes/issues/343) feat(language): a word aligner for a second language, so word-level trims work outside English (P2)
- [ ] [#344](https://github.com/jordanallenlewis/rushes/issues/344) feat(captions): line-break rules per language instead of English-only word lists (P2)
- [ ] [#47](https://github.com/jordanallenlewis/rushes/issues/47) Publishing: idempotent, private-by-default uploads with read-back (P3)
- [ ] [#48](https://github.com/jordanallenlewis/rushes/issues/48) Accessibility of outputs: caption files and caption QA (P3)
- [ ] [#338](https://github.com/jordanallenlewis/rushes/issues/338) trims: grammatical doubles for one more language, so valid repeats are not cut (P3)
- [x] [#23](https://github.com/jordanallenlewis/rushes/issues/23) New built-in platform preset: LinkedIn
- [x] [#337](https://github.com/jordanallenlewis/rushes/issues/337) fix(language): keep accented letters in `phrases.tokens` and `util.norm_words`

### 0.9: Stable contract and trust

11 of 31 done

Stable CLI, profile schema and output layout with a deprecation policy; install, docs and security work on all three OSes.

- [ ] [#101](https://github.com/jordanallenlewis/rushes/issues/101) macOS and Windows test suites must pass (nightly gate) (P1)
- [ ] [#93](https://github.com/jordanallenlewis/rushes/issues/93) Per-stage device override: let the run API and scheduler honour a chosen device (P2)
- [ ] [#340](https://github.com/jordanallenlewis/rushes/issues/340) ui: automated accessibility scan in the browser tests, and fix what it finds (P2)
- [ ] [#595](https://github.com/jordanallenlewis/rushes/issues/595) setup: reserve the selected GPUs and workers for Rushes (P2)
- [ ] [#725](https://github.com/jordanallenlewis/rushes/issues/725) desktop: title bar and start page follow the studio's theme (P2)
- [ ] [#19](https://github.com/jordanallenlewis/rushes/issues/19) Write an install how-to with expected rushes doctor output per OS (P3) (in progress)
- [ ] [#49](https://github.com/jordanallenlewis/rushes/issues/49) Stability contract and deprecation policy (P3)
- [ ] [#50](https://github.com/jordanallenlewis/rushes/issues/50) Profile schema version and `rushes profile migrate` (P3)
- [ ] [#51](https://github.com/jordanallenlewis/rushes/issues/51) Install and run on Linux, macOS and Windows in CI (P3)
- [ ] [#52](https://github.com/jordanallenlewis/rushes/issues/52) Docs complete per Diataxis, with a drift check (P3)
- [ ] [#53](https://github.com/jordanallenlewis/rushes/issues/53) Security and privacy guarantees, documented and tested (P3)
- [ ] [#68](https://github.com/jordanallenlewis/rushes/issues/68) docs: Debian/Ubuntu section of the install how-to (P3)
- [ ] [#239](https://github.com/jordanallenlewis/rushes/issues/239) ui: unit tests for the hash route helpers `parseHash` and `hashFor` (P3)
- [ ] [#240](https://github.com/jordanallenlewis/rushes/issues/240) ui: unit tests for keyboard shortcut dispatch (`bindKeys`, `dispatchKey`, `typing`) (P3)
- [ ] [#330](https://github.com/jordanallenlewis/rushes/issues/330) ui: unit tests for the untested branches of `remedyFor`, `costText` and `plainStage` (P3)
- [ ] [#331](https://github.com/jordanallenlewis/rushes/issues/331) cli: add help text to every option that has none, and a test that keeps it that way (P3)
- [ ] [#332](https://github.com/jordanallenlewis/rushes/issues/332) doctor: warn when the installed ffmpeg is older than version 6 (P3)
- [ ] [#333](https://github.com/jordanallenlewis/rushes/issues/333) sound: add a new `sfx_character` preset for generated sound effects (P3)
- [ ] [#334](https://github.com/jordanallenlewis/rushes/issues/334) docs: how-to for adding your own music and sound effects (`sound.library`) (P3)
- [ ] [#342](https://github.com/jordanallenlewis/rushes/issues/342) feat(cli): `rushes sound check <folder>` to validate a sound library before a run (P3)
- [x] [#20](https://github.com/jordanallenlewis/rushes/issues/20) Unit tests for `util.extract_json`, `mmss` and `srt_time`
- [x] [#21](https://github.com/jordanallenlewis/rushes/issues/21) Unit test for `redact.pad_box` clamping at the frame edge
- [x] [#24](https://github.com/jordanallenlewis/rushes/issues/24) Make `test_docs_generated` fail when the committed component pages are stale
- [x] [#69](https://github.com/jordanallenlewis/rushes/issues/69) docs: macOS section of the install how-to
- [x] [#79](https://github.com/jordanallenlewis/rushes/issues/79) ci: nightly builds (rolling pre-release, cross-platform tests, benchmark)
- [x] [#201](https://github.com/jordanallenlewis/rushes/issues/201) tests: test_python_fetch_watchdog_interrupts_a_close_delimited_slow_body is flaky under CPU load
- [x] [#215](https://github.com/jordanallenlewis/rushes/issues/215) tests: test_cross_process_infer_lock_serializes_split_style_inference is flaky under coverage on 3.11 (thread dies in settrace)
- [x] [#237](https://github.com/jordanallenlewis/rushes/issues/237) tests: unit tests for `util.norm_words` and `util.vhash`
- [x] [#238](https://github.com/jordanallenlewis/rushes/issues/238) tests: unit tests for `trims.norm` and `trims.removed_slack`
- [x] [#328](https://github.com/jordanallenlewis/rushes/issues/328) tests: unit tests for `projects.check_name` and `projects.video_title`
- [x] [#329](https://github.com/jordanallenlewis/rushes/issues/329) tests: unit tests for `hardware.pick_encoder` and `hardware.mezzanine_pix_fmt`

### 1.0: Launch

0 of 3 done

The 1.0 contract is met, launch assets are ready and the project is announced.

- [ ] [#81](https://github.com/jordanallenlewis/rushes/issues/81) Launch: product-release video for 1.0 (P2)
- [ ] [#688](https://github.com/jordanallenlewis/rushes/issues/688) site: 'See it' package showcase from one passing run, media hosted outside git (P2)
- [ ] [#54](https://github.com/jordanallenlewis/rushes/issues/54) Launch assets: repo card and README hero (P3)

### Later: Move to Blood

0 of 1 done

Rushes moves to the Blood language step by step, behind a switch that is off by default. Order of work: docs/design/plans/blood.md. No due date.

- [ ] [#1357](https://github.com/jordanallenlewis/rushes/issues/1357) Move Rushes to Blood, behind a switch (P1) (in progress)

### Later: Short-form action reels

3 of 33 done

Action footage (riding, sports, POV cameras) in, a vertical reel out: highlights from motion, telemetry and sound, cuts on the beat, a 9:16 crop that follows the subject, platform safe zones and export presets, measured by QA gates on a 30 s benchmark clip.

- [ ] [#702](https://github.com/jordanallenlewis/rushes/issues/702) perf: skin, bokeh and thumbnail picture work on the GPU (local or remote), render on the fastest encoder (P0)
- [ ] [#147](https://github.com/jordanallenlewis/rushes/issues/147) Skin and background blur should use a free GPU worker instead of only the local CPU (P1)
- [ ] [#220](https://github.com/jordanallenlewis/rushes/issues/220) Signals-first highlight scoring (P1)
- [ ] [#221](https://github.com/jordanallenlewis/rushes/issues/221) Airtime and jump detection from accelerometer (P1)
- [ ] [#222](https://github.com/jordanallenlewis/rushes/issues/222) Beat, downbeat and section analysis of the music track (P1)
- [ ] [#223](https://github.com/jordanallenlewis/rushes/issues/223) Beat-synced reel planner and cutter (P1)
- [ ] [#224](https://github.com/jordanallenlewis/rushes/issues/224) 9:16 subject-following reframe with smooth virtual camera (P1)
- [ ] [#225](https://github.com/jordanallenlewis/rushes/issues/225) Per-platform export presets and safe-zone masks (P1)
- [ ] [#226](https://github.com/jordanallenlewis/rushes/issues/226) 30-second benchmark clip and QA gates for action reels (P1)
- [ ] [#228](https://github.com/jordanallenlewis/rushes/issues/228) Speed ramps and slow motion (P1)
- [ ] [#229](https://github.com/jordanallenlewis/rushes/issues/229) Action-friendly transitions and colour looks (P1)
- [ ] [#230](https://github.com/jordanallenlewis/rushes/issues/230) Telemetry overlays, hook text and cover frame (P1)
- [ ] [#298](https://github.com/jordanallenlewis/rushes/issues/298) graphics: animated spoken-phrase cards and grouped word entrances (P1)
- [ ] [#315](https://github.com/jordanallenlewis/rushes/issues/315) perf(matte): overlap piece upload, GPU compute and download on a remote worker (P1)
- [ ] [#411](https://github.com/jordanallenlewis/rushes/issues/411) parity: gameplay profile that edits the whole video around detected moments (P1)
- [ ] [#784](https://github.com/jordanallenlewis/rushes/issues/784) copilot: a connected AI service directs the edit and sends helpers (P1)
- [ ] [#219](https://github.com/jordanallenlewis/rushes/issues/219) Action-footage ingest and telemetry extraction (P2)
- [ ] [#231](https://github.com/jordanallenlewis/rushes/issues/231) Mobile audio mix: music bed, ride sound, wind control (P2)
- [ ] [#232](https://github.com/jordanallenlewis/rushes/issues/232) Batch reels from a folder and seeded variants (P2)
- [ ] [#415](https://github.com/jordanallenlewis/rushes/issues/415) parity: emphasis effects catalogue (shake, flash, glow, callouts, title pops) placed on moments (P2)
- [ ] [#416](https://github.com/jordanallenlewis/rushes/issues/416) parity: music that follows the content's energy inside the body, not only intro/body/outro (P2)
- [ ] [#578](https://github.com/jordanallenlewis/rushes/issues/578) skills: SKILL.md to make Shorts from a long video (P2)
- [ ] [#812](https://github.com/jordanallenlewis/rushes/issues/812) Zooms that react to detected moments, on-screen text changes and expressions (P2)
- [ ] [#22](https://github.com/jordanallenlewis/rushes/issues/22) Verify and cite the Instagram Reels and TikTok platform limits (P3)
- [ ] [#242](https://github.com/jordanallenlewis/rushes/issues/242) docs: how-to for choosing and adding a platform spec (`platforms = [...]`) (P3)
- [ ] [#566](https://github.com/jordanallenlewis/rushes/issues/566) graphics: show a product logo on the first spoken mention (P3)
- [ ] [#567](https://github.com/jordanallenlewis/rushes/issues/567) graphics: a social call-to-action card (P3)
- [ ] [#972](https://github.com/jordanallenlewis/rushes/issues/972) Upright crop: follow the body when no face is visible
- [ ] [#1181](https://github.com/jordanallenlewis/rushes/issues/1181) Final listening check misses three narrow cases
- [ ] [#1182](https://github.com/jordanallenlewis/rushes/issues/1182) Review preview drops a moved zoom when its first place is cut
- [x] [#241](https://github.com/jordanallenlewis/rushes/issues/241) tests: platform spec files stay consistent (name, dates, safe zones, limits)
- [x] [#385](https://github.com/jordanallenlewis/rushes/issues/385) feat(shorts): pick the base layer per span (camera layer on screen+camera and PiP takes), not always the main rush
- [x] [#890](https://github.com/jordanallenlewis/rushes/issues/890) feat(publish): test titles and thumbnails against each other on YouTube

### No milestone yet

- [ ] [#370](https://github.com/jordanallenlewis/rushes/issues/370) render: window writes one frame short of the plan on a variable-frame-rate source ("wrote 883 frames, the plan needs 884") (P1)
- [ ] [#371](https://github.com/jordanallenlewis/rushes/issues/371) perf: GPU-first lane for every heavy stage, with a per-stage lane audit in the bench (P1)
- [ ] [#445](https://github.com/jordanallenlewis/rushes/issues/445) perf(matte): BiRefNet runs at 2.7 inferences/s on a 16 GB CUDA GPU; fold the graph and default to TensorRT fp16 (P1)
- [ ] [#446](https://github.com/jordanallenlewis/rushes/issues/446) perf(thumbnails): creative and plate requests run one candidate at a time (7 of 9 minutes are waits) (P1)
- [ ] [#462](https://github.com/jordanallenlewis/rushes/issues/462) feat(llm): release a local model's memory after the run's last LLM stage (P1)
- [ ] [#1020](https://github.com/jordanallenlewis/rushes/issues/1020) matte: a dark gap between arm and body stays half see-through for a few frames and fails the final check (P1)
- [ ] [#1027](https://github.com/jordanallenlewis/rushes/issues/1027) perf(render): put the pieces of a long video together several at a time (P1)
- [ ] [#1046](https://github.com/jordanallenlewis/rushes/issues/1046) Thumbnail words are scraps of the transcript that mean nothing alone (P1)
- [ ] [#1056](https://github.com/jordanallenlewis/rushes/issues/1056) Sound effects that belong together: one family per style, louder for big moments, silence on purpose (P1)
- [ ] [#1312](https://github.com/jordanallenlewis/rushes/issues/1312) Plugins: install motion tools in the studio and get suggestions in the storyboard (P1)
- [ ] [#1313](https://github.com/jordanallenlewis/rushes/issues/1313) Local models: suggestions for your computers, installed inside the studio (P1)
- [ ] [#1314](https://github.com/jordanallenlewis/rushes/issues/1314) Studio: weak spots from the first file to the finished video (P1)
- [ ] [#1315](https://github.com/jordanallenlewis/rushes/issues/1315) Cleaner edges when cutting out the speaker (P1)
- [ ] [#1325](https://github.com/jordanallenlewis/rushes/issues/1325) A short "so" is cut as if it were an "um" (P1)
- [ ] [#1326](https://github.com/jordanallenlewis/rushes/issues/1326) One detailed edit plan before any work starts, checked while the video is made (P1)
- [ ] [#1328](https://github.com/jordanallenlewis/rushes/issues/1328) Cinetic and HyperFrames on Windows and Mac (P1)
- [ ] [#1345](https://github.com/jordanallenlewis/rushes/issues/1345) Rushes looks at its own edit, fixes the weakest thing and repeats until it is good (P1) (in progress)
- [ ] [#368](https://github.com/jordanallenlewis/rushes/issues/368) Install from git fails without Node: the UI build needs node at install time (P2)
- [ ] [#372](https://github.com/jordanallenlewis/rushes/issues/372) ui: an internal stage error shows the raw Python traceback full-screen on phones (cut off sideways) (P2)
- [ ] [#447](https://github.com/jordanallenlewis/rushes/issues/447) bug(utilization): remote GPU busy reads 0% while the worker is inferring (P2)
- [ ] [#636](https://github.com/jordanallenlewis/rushes/issues/636) Working files of stopped and older runs are never removed (P2)
- [ ] [#652](https://github.com/jordanallenlewis/rushes/issues/652) Thumbnail formats: three candidates use three different proven layouts (P2)
- [ ] [#1090](https://github.com/jordanallenlewis/rushes/issues/1090) Name a style with # in the message box (P2)
- [ ] [#1320](https://github.com/jordanallenlewis/rushes/issues/1320) Send an edit to somebody for review as one file (P2)
- [ ] [#1321](https://github.com/jordanallenlewis/rushes/issues/1321) Match presentation slides to the recording (P2)
- [ ] [#227](https://github.com/jordanallenlewis/rushes/issues/227) Gyro-based stabilisation and horizon lock (P3)
- [ ] [#233](https://github.com/jordanallenlewis/rushes/issues/233) 360 footage: auto-reframe to flat (P3)
- [ ] [#234](https://github.com/jordanallenlewis/rushes/issues/234) Semantic highlight scoring and learned feedback (P3)
- [ ] [#1094](https://github.com/jordanallenlewis/rushes/issues/1094) Browser test: a project line on Home moved by 1 px while the page loaded, once (P3)
- [ ] [#1116](https://github.com/jordanallenlewis/rushes/issues/1116) Studio on a server without updates or devices: small leftovers (P3)
- [ ] [#1127](https://github.com/jordanallenlewis/rushes/issues/1127) Desktop: move to windows 0.101 and zbus 6 (P3)
- [ ] [#950](https://github.com/jordanallenlewis/rushes/issues/950) Storyboard player: after a jump the picture sometimes does not arrive
- [ ] [#954](https://github.com/jordanallenlewis/rushes/issues/954) Tests: the shared sample run has no lock on Windows
- [ ] [#955](https://github.com/jordanallenlewis/rushes/issues/955) Skills: an install that is interrupted can leave half a skill
- [ ] [#956](https://github.com/jordanallenlewis/rushes/issues/956) Desktop app: writing its files should wait when Windows has one in use
- [ ] [#1006](https://github.com/jordanallenlewis/rushes/issues/1006) HDR recordings: the video is 8-bit but still marked HDR, thumbnails are not converted
- [ ] [#1007](https://github.com/jordanallenlewis/rushes/issues/1007) A clean recording with one short sentence fails the final check for harshness
- [ ] [#1008](https://github.com/jordanallenlewis/rushes/issues/1008) H.264 in AVI: double frame rate, picture late, and a cut-off file is refused
- [ ] [#1009](https://github.com/jordanallenlewis/rushes/issues/1009) An upright, square or very wide recording is cropped to 16:9 without a word
- [ ] [#1010](https://github.com/jordanallenlewis/rushes/issues/1010) run: the time plan stops with KeyError 'graphics' when graphics are left out
- [ ] [#1024](https://github.com/jordanallenlewis/rushes/issues/1024) Transcript: words made up over loud sound are played as speech
- [ ] [#1038](https://github.com/jordanallenlewis/rushes/issues/1038) Windows suite fails now and then on slow runners: three tests depend on wall-clock time
- [ ] [#1055](https://github.com/jordanallenlewis/rushes/issues/1055) Six small faults an agent meets when it makes a video over MCP
- [ ] [#1145](https://github.com/jordanallenlewis/rushes/issues/1145) Difficult recordings: damaged files, full disks and late sound must end in a clear sentence, never a wrong film
- [ ] [#1242](https://github.com/jordanallenlewis/rushes/issues/1242) A supplied word file with a word that ends before it starts is only noticed at the Shorts step
- [ ] [#1261](https://github.com/jordanallenlewis/rushes/issues/1261) Starting an edit can hold up the studio, and Co-pilot from the command line lets go of the project between its phases
- [ ] [#1263](https://github.com/jordanallenlewis/rushes/issues/1263) Single black frames at the end of loud moments and words
- [ ] [#1350](https://github.com/jordanallenlewis/rushes/issues/1350) Render only the seconds a change touches

<!-- roadmap:end -->

## Needs the maintainer

A test YouTube channel with an OAuth client for the publishing integration tests (0.8).
