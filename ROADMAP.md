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

61 of 63 done

Talking-head, screen tutorial and the review loop work end to end on every supported OS, with the web studio and agent pane.

- [ ] [#383](https://github.com/jordanallenlewis/rushes/issues/383) Order of operations: keep a clean layered picture; derived outputs compose from layers, the master is a leaf (P1)
- [ ] [#442](https://github.com/jordanallenlewis/rushes/issues/442) Graphics: callout and link phrases never match words with inner punctuation (0.3, B-roll) (P1)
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

### 0.4: Steer the edit

28 of 151 done

The web studio lets you steer the edit by conversation or notes, see real progress, open result cards and move between versions.

- [ ] [#318](https://github.com/jordanallenlewis/rushes/issues/318) perf(bokeh): use all cores (and a remote GPU lane) at 4K; about 6 of 24 cores used today (P0)
- [ ] [#84](https://github.com/jordanallenlewis/rushes/issues/84) compute: never fall back silently to a multi-hour CPU crawl when a remote worker is unavailable (part of #56) (P1)
- [ ] [#86](https://github.com/jordanallenlewis/rushes/issues/86) feat(generate): vendor-neutral media generation (local models first, any API or subscription CLI opt-in) (P1)
- [ ] [#297](https://github.com/jordanallenlewis/rushes/issues/297) transitions: shape- and colour-matched transitions chosen from the frames (P1)
- [ ] [#298](https://github.com/jordanallenlewis/rushes/issues/298) graphics: animated spoken-phrase cards and grouped word entrances (P1)
- [ ] [#299](https://github.com/jordanallenlewis/rushes/issues/299) montage: a wall of outputs that can resolve into a mark (P1)
- [ ] [#301](https://github.com/jordanallenlewis/rushes/issues/301) Matte: motion-blurred fingertips keep their alpha to the blur's edge, without hard steps in the cut-out (P1)
- [ ] [#315](https://github.com/jordanallenlewis/rushes/issues/315) perf(matte): overlap piece upload, GPU compute and download on a remote worker (P1)
- [ ] [#316](https://github.com/jordanallenlewis/rushes/issues/316) Long 4K takes: matte and skin use far more memory than the stage budget (16 parallel 4K encoders) (P1)
- [ ] [#352](https://github.com/jordanallenlewis/rushes/issues/352) ui: finished project with a profile that is not installed blocks Run, Review and Outputs (P1)
- [ ] [#378](https://github.com/jordanallenlewis/rushes/issues/378) cut: false-start removal deletes list items ('in Greenland, in the Alps' -> 'the Alps') (P1)
- [ ] [#388](https://github.com/jordanallenlewis/rushes/issues/388) House style: refine a profile until Rushes edits in your style (P1)
- [ ] [#389](https://github.com/jordanallenlewis/rushes/issues/389) feat(profiles): style-match score against measurable targets in the profile (P1) (in progress)
- [ ] [#400](https://github.com/jordanallenlewis/rushes/issues/400) Source title-card and transition frames leak into pieces at cut joins (P1)
- [ ] [#412](https://github.com/jordanallenlewis/rushes/issues/412) parity: action- and reaction-driven zooms (region and reaction punch-ins, energetic preset) (P1)
- [ ] [#414](https://github.com/jordanallenlewis/rushes/issues/414) parity: layered timeline export with every decision on its own track (Premiere, Resolve, Final Cut) (P1)
- [ ] [#425](https://github.com/jordanallenlewis/rushes/issues/425) qa: lip_sync should measure the offset the render adds, not the source's absolute probe reading (P1)
- [ ] [#428](https://github.com/jordanallenlewis/rushes/issues/428) analyze: fractional frame rates (29.97) fail with an off-by-one sample count (P1)
- [ ] [#452](https://github.com/jordanallenlewis/rushes/issues/452) Moves: style "energetic" plans no moves on a short take where "subtle" plans five (P1)
- [ ] [#453](https://github.com/jordanallenlewis/rushes/issues/453) Review: a typed direction never reaches the agent, so Apply cannot act on it (P1)
- [ ] [#454](https://github.com/jordanallenlewis/rushes/issues/454) Review: Apply after rejecting a decision starts no re-run, so the picture never changes (P1)
- [ ] [#468](https://github.com/jordanallenlewis/rushes/issues/468) Reframe: screen reframe can zoom into an empty region and hold it (P1)
- [ ] [#474](https://github.com/jordanallenlewis/rushes/issues/474) scan: OCR false positives (phone numbers) fail the run when they have no box to blur (P1)
- [ ] [#477](https://github.com/jordanallenlewis/rushes/issues/477) render: the edit fade-in blacks out a `render.intro` bumper (same for a fade-out before an outro) (P1)
- [ ] [#478](https://github.com/jordanallenlewis/rushes/issues/478) hardware: the Vulkan probe has no timeout and can hang a run forever (P1)
- [ ] [#496](https://github.com/jordanallenlewis/rushes/issues/496) cut: opt-in earned-value selector against a frozen baseline, with blinded A/B compare (P1) (in progress)
- [ ] [#517](https://github.com/jordanallenlewis/rushes/issues/517) feat(transcribe): ASR primer and vocabulary in every window, whisper.cpp flags, batched path with clip timestamps (P1)
- [ ] [#520](https://github.com/jordanallenlewis/rushes/issues/520) render: finished master runs a constant 1-4 frames early against edl.json output times (P1)
- [ ] [#528](https://github.com/jordanallenlewis/rushes/issues/528) scan: an email address in a screen recording stays visible in frames the OCR scan did not sample (P1)
- [ ] [#535](https://github.com/jordanallenlewis/rushes/issues/535) style: import an audio library folder with one licence declaration, auto-tags and a correction table (P1) (in progress)
- [ ] [#546](https://github.com/jordanallenlewis/rushes/issues/546) Invocation contracts and "what ran" records for ASR, matte and the encoders (P1)
- [ ] [#548](https://github.com/jordanallenlewis/rushes/issues/548) feedback: apply plain-words notes with a this-video / always scope, locked keys and a change report (P1) (in progress)
- [ ] [#552](https://github.com/jordanallenlewis/rushes/issues/552) Invocation contracts for every component Rushes calls, with a coverage table (P1)
- [ ] [#561](https://github.com/jordanallenlewis/rushes/issues/561) qa: re-transcribe the finished master and compare it with the plan (P1)
- [ ] [#562](https://github.com/jordanallenlewis/rushes/issues/562) cut: pick the best take of each scripted line across many clips (P1)
- [ ] [#571](https://github.com/jordanallenlewis/rushes/issues/571) feedback: batch notes to a v2 proxy in one pass, with a risk-ranked review list (P1) (in progress)
- [ ] [#602](https://github.com/jordanallenlewis/rushes/issues/602) Review: dragging a cut edge in Edit cuts is saved as a note and never changes the cut (P1)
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
- [ ] [#236](https://github.com/jordanallenlewis/rushes/issues/236) ui(phone): the bottom bar shows Review twice when a run is done (P2)
- [ ] [#302](https://github.com/jordanallenlewis/rushes/issues/302) NASA benchmark: prove the interview qa gates and the thumbnail scorecard end to end (P2)
- [ ] [#303](https://github.com/jordanallenlewis/rushes/issues/303) thumbnails: stat-card hook in the default style, and tests for 4K source frames and the B-roll background option (P2)
- [ ] [#304](https://github.com/jordanallenlewis/rushes/issues/304) thumbnails: complete the appeal score, distinct concept families, face scale, typography presets, capture help (P2)
- [ ] [#314](https://github.com/jordanallenlewis/rushes/issues/314) Profile extends replaces whole keyed tables (broll.inserts, graphics.callouts) without notice (P2)
- [ ] [#339](https://github.com/jordanallenlewis/rushes/issues/339) feat(generate): `voice` provider for a command-line text-to-speech program (P2)
- [ ] [#341](https://github.com/jordanallenlewis/rushes/issues/341) feat(graphics): a second `lower-third` style, and lint every built-in template (P2)
- [ ] [#345](https://github.com/jordanallenlewis/rushes/issues/345) feat(graphics): a `quote-card` card kind, from template to transcript trigger (P2)
- [ ] [#351](https://github.com/jordanallenlewis/rushes/issues/351) ui: run Details panel overflows its column on a finished run (P2)
- [ ] [#353](https://github.com/jordanallenlewis/rushes/issues/353) ui: Review "Propose" reads as an instant agent reply but only queues a note (P2)
- [ ] [#354](https://github.com/jordanallenlewis/rushes/issues/354) ui: finished run shows the low-res last rendered frame instead of the master (P2)
- [ ] [#369](https://github.com/jordanallenlewis/rushes/issues/369) Captions show 'long -term' and '2 ,000': split ASR tokens are joined with a space (P2)
- [ ] [#377](https://github.com/jordanallenlewis/rushes/issues/377) picture: match exposure across a take whose light changes (per-piece exposure match) (P2)
- [ ] [#386](https://github.com/jordanallenlewis/rushes/issues/386) fix(graphics): one lossy encode per card clip; composite overlays before chroma subsampling (P2)
- [ ] [#387](https://github.com/jordanallenlewis/rushes/issues/387) perf(moves,scan): decode screen samples in one pass and OCR each frame once (P2)
- [ ] [#390](https://github.com/jordanallenlewis/rushes/issues/390) style-match: more metrics (median piece, lower thirds, chapters, face share, trims, caption line length) (P2)
- [ ] [#391](https://github.com/jordanallenlewis/rushes/issues/391) feat(profiles): style notes to profile values, with the mapping shown (P2)
- [ ] [#392](https://github.com/jordanallenlewis/rushes/issues/392) feat(profiles): learn from my corrections: propose a profile diff from repeated feedback (P2)
- [ ] [#393](https://github.com/jordanallenlewis/rushes/issues/393) feat(profiles): learn from my own reference videos: measure pacing, zooms and captions (P2)
- [ ] [#395](https://github.com/jordanallenlewis/rushes/issues/395) feat(profiles): locks, seeds and recorded AI choices for a reproducible house style (P2)
- [ ] [#396](https://github.com/jordanallenlewis/rushes/issues/396) feat(profiles): profile history, export and import (P2)
- [ ] [#397](https://github.com/jordanallenlewis/rushes/issues/397) feat(ui): a style panel with progressive disclosure (P2)
- [ ] [#408](https://github.com/jordanallenlewis/rushes/issues/408) cut: cold open: lift the strongest line from later in the take to the head of the edit (P2)
- [ ] [#409](https://github.com/jordanallenlewis/rushes/issues/409) qa: flag long stretches with no picture change (pattern-interrupt gap) (P2)
- [ ] [#413](https://github.com/jordanallenlewis/rushes/issues/413) parity: sound effects on content moments (hits, fails, punchlines) with density presets (P2)
- [ ] [#439](https://github.com/jordanallenlewis/rushes/issues/439) Graphics: burn a credit line on screen while credited footage is visible (P2)
- [ ] [#440](https://github.com/jordanallenlewis/rushes/issues/440) moves: join pose lookup accepts face samples outside the documented 0.25 s window (P2)
- [ ] [#455](https://github.com/jordanallenlewis/rushes/issues/455) Review: Before / after cannot compare the skin or bokeh stage on a finished run (P2)
- [ ] [#456](https://github.com/jordanallenlewis/rushes/issues/456) Review: a rejected decision is not marked on the picture (P2)
- [ ] [#458](https://github.com/jordanallenlewis/rushes/issues/458) Review, Edit cuts: a click on the voice strip to seek can grab a cut handle and add a no-op edit (P2)
- [ ] [#459](https://github.com/jordanallenlewis/rushes/issues/459) Review: show cuts in source time, so a removed pause or retake can be seen open and closed (P2)
- [ ] [#465](https://github.com/jordanallenlewis/rushes/issues/465) feat(voiceover): a stage that turns a written script into narration placed at cue times (P2)
- [ ] [#466](https://github.com/jordanallenlewis/rushes/issues/466) ingest: join several source clips into one take (P2)
- [ ] [#467](https://github.com/jordanallenlewis/rushes/issues/467) render: hold the last picture when narration or audio runs past the end of the video (P2)
- [ ] [#469](https://github.com/jordanallenlewis/rushes/issues/469) moves: edits.json `moves` cannot veto or re-frame screen-reframe moves (P2)
- [ ] [#471](https://github.com/jordanallenlewis/rushes/issues/471) brand: a brand cannot style card surfaces, and its accent is rejected on some templates (P2)
- [ ] [#472](https://github.com/jordanallenlewis/rushes/issues/472) thumbnails: `[thumbnails.band]` settings are ignored (P2)
- [ ] [#475](https://github.com/jordanallenlewis/rushes/issues/475) qa: `no_os_chrome` flags a web app's own navigation as OS chrome (P2)
- [ ] [#483](https://github.com/jordanallenlewis/rushes/issues/483) feat(edit): paint out a transient on-screen element (hover tooltip, notification) from a clean frame (P2)
- [ ] [#484](https://github.com/jordanallenlewis/rushes/issues/484) feat(framing): content-fill and cut-text check for screen framing (P2)
- [ ] [#541](https://github.com/jordanallenlewis/rushes/issues/541) Narration-led shot list: map each script sentence to its proof region and let that drive the take build (P2)
- [ ] [#542](https://github.com/jordanallenlewis/rushes/issues/542) captions: an empty caption plate flashes between back-to-back burned-in cues (P2)
- [ ] [#563](https://github.com/jordanallenlewis/rushes/issues/563) agent: complete the MCP server (feedback and export tools, contract drift test, how-to) (P2)
- [ ] [#564](https://github.com/jordanallenlewis/rushes/issues/564) ingest: a footage log for a folder of rushes, and find-by-words (P2)
- [ ] [#565](https://github.com/jordanallenlewis/rushes/issues/565) audio: attenuate breaths, mouth clicks and mic bumps (P2)
- [ ] [#577](https://github.com/jordanallenlewis/rushes/issues/577) skills: SKILL.md to edit a talking-head take end to end (P2)
- [ ] [#580](https://github.com/jordanallenlewis/rushes/issues/580) cli: `rushes skills install` copies the bundled agent skills into your agent's folder (P2)
- [ ] [#587](https://github.com/jordanallenlewis/rushes/issues/587) doctor: list the AI agent CLIs and local models already on this machine (P2)
- [ ] [#589](https://github.com/jordanallenlewis/rushes/issues/589) agent: check vendor terms for driving a user's own agent CLI, and record the outcome (P2)
- [ ] [#595](https://github.com/jordanallenlewis/rushes/issues/595) setup: reserve the selected GPUs and workers for Rushes (P2)
- [ ] [#596](https://github.com/jordanallenlewis/rushes/issues/596) setup: find other computers on the network that can lend a GPU (P2)
- [ ] [#597](https://github.com/jordanallenlewis/rushes/issues/597) setup: connect AI services from one screen (P2)
- [ ] [#598](https://github.com/jordanallenlewis/rushes/issues/598) setup: a guided first run for footage, AI and hardware (P2)
- [ ] [#601](https://github.com/jordanallenlewis/rushes/issues/601) Review: circle something on the frame and attach the note to that spot (P2)
- [ ] [#77](https://github.com/jordanallenlewis/rushes/issues/77) rushes run --events: mark stages the profile leaves off (P3)
- [ ] [#118](https://github.com/jordanallenlewis/rushes/issues/118) thumbnails: frame picker uses hand-tuned scores, learn the ranking from labelled frames (P3)
- [ ] [#305](https://github.com/jordanallenlewis/rushes/issues/305) thumbnails: 2.5D relighting, 12-20 judged candidates, study-set win rate, hero objects (P3)
- [ ] [#335](https://github.com/jordanallenlewis/rushes/issues/335) docs: how-to for writing a graphics card template (P3)
- [ ] [#394](https://github.com/jordanallenlewis/rushes/issues/394) feat(profiles): one transitions section for the house default per join kind (P3)
- [ ] [#457](https://github.com/jordanallenlewis/rushes/issues/457) Review: undoing the only pending change leaves Save feedback marked unsaved (P3)
- [ ] [#460](https://github.com/jordanallenlewis/rushes/issues/460) Agent panel: "Worth a look" music suggestion wording is confusing on a talking-head take (P3)
- [ ] [#473](https://github.com/jordanallenlewis/rushes/issues/473) brand: add an optional watermark or bug on the video (P3)
- [ ] [#476](https://github.com/jordanallenlewis/rushes/issues/476) brand: generate a branded intro/outro sting from brand.toml (P3)
- [ ] [#485](https://github.com/jordanallenlewis/rushes/issues/485) feat(framing): allow a small capped upscale on high-DPI sources (P3)
- [ ] [#579](https://github.com/jordanallenlewis/rushes/issues/579) skills: a skill for reviewing a finished video and applying notes (P3)
- [ ] [#588](https://github.com/jordanallenlewis/rushes/issues/588) agent: a second adapter for the agent port, to prove it is vendor-neutral (P3)
- [ ] [#481](https://github.com/jordanallenlewis/rushes/issues/481) scan: a keep in edits.json can bring back a sentence the scan dropped
- [ ] [#488](https://github.com/jordanallenlewis/rushes/issues/488) audio: the join crossfade reads 10 ms of a dropped sentence into the mix
- [ ] [#500](https://github.com/jordanallenlewis/rushes/issues/500) audio: room tone under joins can come from a sentence the scan dropped
- [ ] [#507](https://github.com/jordanallenlewis/rushes/issues/507) cut: the editable-timeline export is written for rejected cuts and for redacted projects
- [ ] [#509](https://github.com/jordanallenlewis/rushes/issues/509) scan: OCR and redaction cover only the main rush, and a missing OCR engine reads as clean
- [ ] [#512](https://github.com/jordanallenlewis/rushes/issues/512) privacy: transcript text reaches remote models before any local check
- [ ] [#514](https://github.com/jordanallenlewis/rushes/issues/514) privacy: decide what coverage clears media sent to a remote worker
- [ ] [#515](https://github.com/jordanallenlewis/rushes/issues/515) privacy: cut engines, the intro tail and thumbnails read sentences the scan dropped
- [ ] [#556](https://github.com/jordanallenlewis/rushes/issues/556) test(serve): run waiter thread dies on 3.11 when coverage's settrace races a concurrent thread start
- [x] [#65](https://github.com/jordanallenlewis/rushes/issues/65) Run page redesign, stage 1: status strip, semantic colours, failed and needs-you states, phone layout
- [x] [#66](https://github.com/jordanallenlewis/rushes/issues/66) Run page redesign, stage 2: agent rail, grouped decisions, compute line
- [x] [#95](https://github.com/jordanallenlewis/rushes/issues/95) Home page and new-project flow on the Studio design system
- [x] [#99](https://github.com/jordanallenlewis/rushes/issues/99) Frame events should say whether captions are burned in
- [x] [#206](https://github.com/jordanallenlewis/rushes/issues/206) ui(phone): finished run shows two Review buttons in the bottom bar
- [x] [#300](https://github.com/jordanallenlewis/rushes/issues/300) moves: 3D tilt, push and layer fan for screen-recording inserts
- [x] [#312](https://github.com/jordanallenlewis/rushes/issues/312) profile validate rejects documented generate.providers keys
- [x] [#317](https://github.com/jordanallenlewis/rushes/issues/317) fix(graphics): the Cinetic engine fails the run on card kinds it does not draw (subscribe)
- [x] [#320](https://github.com/jordanallenlewis/rushes/issues/320) bokeh at 2160p uses about 3 of 24 cores: the 1 GiB frame-pool cap starves the workers
- [x] [#373](https://github.com/jordanallenlewis/rushes/issues/373) Thumbnails crash when opencv-python-headless (from rapidocr) overwrites opencv-contrib's cv2
- [x] [#375](https://github.com/jordanallenlewis/rushes/issues/375) YouTube end screen: the sign-off text is cut short with an ellipsis instead of wrapping
- [x] [#410](https://github.com/jordanallenlewis/rushes/issues/410) feat(captions): highlight the spoken word, the keywords, or both
- [x] [#420](https://github.com/jordanallenlewis/rushes/issues/420) cut: 'No room for the release' fails a run when the next piece starts on the release floor
- [x] [#426](https://github.com/jordanallenlewis/rushes/issues/426) moves: soft-cut dissolves mix two different poses (double face) when the framing steps at a cut
- [x] [#429](https://github.com/jordanallenlewis/rushes/issues/429) captions: a caption position change ends the cue mid-word and leaves a blank while the word is still spoken
- [x] [#430](https://github.com/jordanallenlewis/rushes/issues/430) cut: a repeat blocked by min_piece keeps both copies instead of removing just the doubled word
- [x] [#434](https://github.com/jordanallenlewis/rushes/issues/434) tests: intermittent KeyError 'duration' when ingesting a generated sample video on CI (xdist)
- [x] [#463](https://github.com/jordanallenlewis/rushes/issues/463) feat(llm): schema-constrained output for structured LLM calls, with the failed rules fed back on retry
- [x] [#470](https://github.com/jordanallenlewis/rushes/issues/470) sound: earshot provider fails with a seed outside the signed 32-bit range
- [x] [#479](https://github.com/jordanallenlewis/rushes/issues/479) Replay model decisions from a reply cache (rushes run --replay)
- [x] [#480](https://github.com/jordanallenlewis/rushes/issues/480) cut: earned-value clause selection as a pure, exactly tested library
- [x] [#494](https://github.com/jordanallenlewis/rushes/issues/494) fix(cache): atomic_write fails when a concurrent GC deletes the target between exists() and stat()
- [x] [#495](https://github.com/jordanallenlewis/rushes/issues/495) rushes eval: run a corpus of takes and report a per-clip criteria vector
- [x] [#525](https://github.com/jordanallenlewis/rushes/issues/525) test: two timing-sensitive tests fail on slow CI runners
- [x] [#529](https://github.com/jordanallenlewis/rushes/issues/529) test(cards): the DNS-deadline test fails when another test's server thread ends meanwhile
- [x] [#531](https://github.com/jordanallenlewis/rushes/issues/531) style: import a brand kit folder (fonts, colours, logo, LUT) into brand.toml and profile keys with provenance
- [x] [#538](https://github.com/jordanallenlewis/rushes/issues/538) moves: a clamped pull-out of 3 frames fails moves_smooth (the planner emits a step it meant to hide)
- [x] [#559](https://github.com/jordanallenlewis/rushes/issues/559) test: test_start_and_api_delete_racing_at_a_barrier_never_both_win is flaky under load

### 0.5: Short-form action reels

0 of 23 done

Action footage (riding, sports, POV cameras) in, a vertical reel out: highlights from motion, telemetry and sound, cuts on the beat, a 9:16 crop that follows the subject, platform safe zones and export presets, measured by QA gates on a 30 s benchmark clip.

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
- [ ] [#411](https://github.com/jordanallenlewis/rushes/issues/411) parity: gameplay profile that edits the whole video around detected moments (P1)
- [ ] [#219](https://github.com/jordanallenlewis/rushes/issues/219) Action-footage ingest and telemetry extraction (P2)
- [ ] [#231](https://github.com/jordanallenlewis/rushes/issues/231) Mobile audio mix: music bed, ride sound, wind control (P2)
- [ ] [#232](https://github.com/jordanallenlewis/rushes/issues/232) Batch reels from a folder and seeded variants (P2)
- [ ] [#385](https://github.com/jordanallenlewis/rushes/issues/385) feat(shorts): pick the base layer per span (camera layer on screen+camera and PiP takes), not always the main rush (P2)
- [ ] [#415](https://github.com/jordanallenlewis/rushes/issues/415) parity: emphasis effects catalogue (shake, flash, glow, callouts, title pops) placed on moments (P2)
- [ ] [#416](https://github.com/jordanallenlewis/rushes/issues/416) parity: music that follows the content's energy inside the body, not only intro/body/outro (P2)
- [ ] [#578](https://github.com/jordanallenlewis/rushes/issues/578) skills: SKILL.md to make Shorts from a long video (P2)
- [ ] [#22](https://github.com/jordanallenlewis/rushes/issues/22) Verify and cite the Instagram Reels and TikTok platform limits (P3)
- [ ] [#241](https://github.com/jordanallenlewis/rushes/issues/241) tests: platform spec files stay consistent (name, dates, safe zones, limits) (P3)
- [ ] [#242](https://github.com/jordanallenlewis/rushes/issues/242) docs: how-to for choosing and adding a platform spec (`platforms = [...]`) (P3)
- [ ] [#566](https://github.com/jordanallenlewis/rushes/issues/566) graphics: show a product logo on the first spoken mention (P3)
- [ ] [#567](https://github.com/jordanallenlewis/rushes/issues/567) graphics: a social call-to-action card (P3)

### 0.6: Edit anything

0 of 13 done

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
- [ ] [#346](https://github.com/jordanallenlewis/rushes/issues/346) feat(sound): installable sound packs with hash-checked manifests and a sound per card kind (P3)

### 0.7: Formats proven on a public benchmark

0 of 9 done

Every default format passes the QA gates on a public benchmark set, with published speed and memory numbers.

- [ ] [#61](https://github.com/jordanallenlewis/rushes/issues/61) Speed: thumbnails, skin evening and background blur dominate a CPU run (P0)
- [ ] [#91](https://github.com/jordanallenlewis/rushes/issues/91) thumbnails: pick candidates cheaply, batch the cut-outs, and show the real compute lanes (part of #61) (P1)
- [ ] [#45](https://github.com/jordanallenlewis/rushes/issues/45) Public benchmark set and a QA gate per default format (P2)
- [ ] [#46](https://github.com/jordanallenlewis/rushes/issues/46) Performance budgets in `rushes bench` (P2)
- [ ] [#74](https://github.com/jordanallenlewis/rushes/issues/74) A CPU-safe demo hardware preset and profile (P2)
- [ ] [#83](https://github.com/jordanallenlewis/rushes/issues/83) feat(profiles): product launch video profile (P2)
- [ ] [#147](https://github.com/jordanallenlewis/rushes/issues/147) Background blur should use a free GPU worker instead of only the local CPU (P2)
- [ ] [#336](https://github.com/jordanallenlewis/rushes/issues/336) feat(profiles): `lecture` built-in profile for a recorded talk or class (P2)
- [ ] [#73](https://github.com/jordanallenlewis/rushes/issues/73) Torch-based matte, depth and speech engines for ZeroGPU-style hosts (P3)

### 0.8: Publish and accessible outputs

1 of 7 done

Private-by-default publishing with read-back to the main platforms, and captions delivered as accessible files.

- [ ] [#337](https://github.com/jordanallenlewis/rushes/issues/337) fix(language): keep accented letters in `phrases.tokens` and `util.norm_words` (P2)
- [ ] [#343](https://github.com/jordanallenlewis/rushes/issues/343) feat(language): a word aligner for a second language, so word-level trims work outside English (P2)
- [ ] [#344](https://github.com/jordanallenlewis/rushes/issues/344) feat(captions): line-break rules per language instead of English-only word lists (P2)
- [ ] [#47](https://github.com/jordanallenlewis/rushes/issues/47) Publishing: idempotent, private-by-default uploads with read-back (P3)
- [ ] [#48](https://github.com/jordanallenlewis/rushes/issues/48) Accessibility of outputs: caption files and caption QA (P3)
- [ ] [#338](https://github.com/jordanallenlewis/rushes/issues/338) trims: grammatical doubles for one more language, so valid repeats are not cut (P3)
- [x] [#23](https://github.com/jordanallenlewis/rushes/issues/23) New built-in platform preset: LinkedIn

### 0.9: Stable contract and trust

4 of 28 done

Stable CLI, profile schema and output layout with a deprecation policy; install, docs and security work on all three OSes.

- [ ] [#101](https://github.com/jordanallenlewis/rushes/issues/101) macOS and Windows test suites must pass (nightly gate) (P1)
- [ ] [#215](https://github.com/jordanallenlewis/rushes/issues/215) tests: test_cross_process_infer_lock_serializes_split_style_inference is flaky under coverage on 3.11 (thread dies in settrace) (P2)
- [ ] [#340](https://github.com/jordanallenlewis/rushes/issues/340) ui: automated accessibility scan in the browser tests, and fix what it finds (P2)
- [ ] [#19](https://github.com/jordanallenlewis/rushes/issues/19) Write an install how-to with expected rushes doctor output per OS (P3) (in progress)
- [ ] [#20](https://github.com/jordanallenlewis/rushes/issues/20) Unit tests for `util.extract_json`, `mmss` and `srt_time` (P3) (in progress)
- [ ] [#21](https://github.com/jordanallenlewis/rushes/issues/21) Unit test for `redact.pad_box` clamping at the frame edge (P3) (in progress)
- [ ] [#49](https://github.com/jordanallenlewis/rushes/issues/49) Stability contract and deprecation policy (P3)
- [ ] [#50](https://github.com/jordanallenlewis/rushes/issues/50) Profile schema version and `rushes profile migrate` (P3)
- [ ] [#51](https://github.com/jordanallenlewis/rushes/issues/51) Install and run on Linux, macOS and Windows in CI (P3)
- [ ] [#52](https://github.com/jordanallenlewis/rushes/issues/52) Docs complete per Diataxis, with a drift check (P3)
- [ ] [#53](https://github.com/jordanallenlewis/rushes/issues/53) Security and privacy guarantees, documented and tested (P3)
- [ ] [#68](https://github.com/jordanallenlewis/rushes/issues/68) docs: Debian/Ubuntu section of the install how-to (P3)
- [ ] [#237](https://github.com/jordanallenlewis/rushes/issues/237) tests: unit tests for `util.norm_words` and `util.vhash` (P3)
- [ ] [#238](https://github.com/jordanallenlewis/rushes/issues/238) tests: unit tests for `trims.norm` and `trims.removed_slack` (P3)
- [ ] [#239](https://github.com/jordanallenlewis/rushes/issues/239) ui: unit tests for the hash route helpers `parseHash` and `hashFor` (P3)
- [ ] [#240](https://github.com/jordanallenlewis/rushes/issues/240) ui: unit tests for keyboard shortcut dispatch (`bindKeys`, `dispatchKey`, `typing`) (P3)
- [ ] [#328](https://github.com/jordanallenlewis/rushes/issues/328) tests: unit tests for `projects.check_name` and `projects.video_title` (P3)
- [ ] [#329](https://github.com/jordanallenlewis/rushes/issues/329) tests: unit tests for `hardware.pick_encoder` and `hardware.mezzanine_pix_fmt` (P3)
- [ ] [#330](https://github.com/jordanallenlewis/rushes/issues/330) ui: unit tests for the untested branches of `remedyFor`, `costText` and `plainStage` (P3)
- [ ] [#331](https://github.com/jordanallenlewis/rushes/issues/331) cli: add help text to every option that has none, and a test that keeps it that way (P3)
- [ ] [#332](https://github.com/jordanallenlewis/rushes/issues/332) doctor: warn when the installed ffmpeg is older than version 6 (P3)
- [ ] [#333](https://github.com/jordanallenlewis/rushes/issues/333) sound: add a new `sfx_character` preset for generated sound effects (P3)
- [ ] [#334](https://github.com/jordanallenlewis/rushes/issues/334) docs: how-to for adding your own music and sound effects (`sound.library`) (P3)
- [ ] [#342](https://github.com/jordanallenlewis/rushes/issues/342) feat(cli): `rushes sound check <folder>` to validate a sound library before a run (P3)
- [x] [#24](https://github.com/jordanallenlewis/rushes/issues/24) Make `test_docs_generated` fail when the committed component pages are stale
- [x] [#69](https://github.com/jordanallenlewis/rushes/issues/69) docs: macOS section of the install how-to
- [x] [#79](https://github.com/jordanallenlewis/rushes/issues/79) ci: nightly builds (rolling pre-release, cross-platform tests, benchmark)
- [x] [#201](https://github.com/jordanallenlewis/rushes/issues/201) tests: test_python_fetch_watchdog_interrupts_a_close_delimited_slow_body is flaky under CPU load

### 1.0: Launch

0 of 2 done

The 1.0 contract is met, launch assets are ready and the project is announced.

- [ ] [#81](https://github.com/jordanallenlewis/rushes/issues/81) Launch: product-release video for 1.0 (P2)
- [ ] [#54](https://github.com/jordanallenlewis/rushes/issues/54) Launch assets: repo card and README hero (P3)

### No milestone yet

- [ ] [#574](https://github.com/jordanallenlewis/rushes/issues/574) Edit breaks when the recogniser splits sentences differently (wheel smoke word_endings, nasa stranded hesitation) (P0) (in progress)
- [ ] [#370](https://github.com/jordanallenlewis/rushes/issues/370) render: window writes one frame short of the plan on a variable-frame-rate source ("wrote 883 frames, the plan needs 884") (P1)
- [ ] [#371](https://github.com/jordanallenlewis/rushes/issues/371) perf: GPU-first lane for every heavy stage, with a per-stage lane audit in the bench (P1)
- [ ] [#445](https://github.com/jordanallenlewis/rushes/issues/445) perf(matte): BiRefNet runs at 2.7 inferences/s on a 16 GB CUDA GPU; fold the graph and default to TensorRT fp16 (P1)
- [ ] [#446](https://github.com/jordanallenlewis/rushes/issues/446) perf(thumbnails): creative and plate requests run one candidate at a time (7 of 9 minutes are waits) (P1)
- [ ] [#462](https://github.com/jordanallenlewis/rushes/issues/462) feat(llm): release a local model's memory after the run's last LLM stage (P1)
- [ ] [#604](https://github.com/jordanallenlewis/rushes/issues/604) moves: the planner can still emit a move that fails moves_smooth (P1)
- [ ] [#368](https://github.com/jordanallenlewis/rushes/issues/368) Install from git fails without Node: the UI build needs node at install time (P2)
- [ ] [#372](https://github.com/jordanallenlewis/rushes/issues/372) ui: an internal stage error shows the raw Python traceback full-screen on phones (cut off sideways) (P2)
- [ ] [#433](https://github.com/jordanallenlewis/rushes/issues/433) Captions: a lifted cue can land on other text inside the B-roll it avoids (P2)
- [ ] [#447](https://github.com/jordanallenlewis/rushes/issues/447) bug(utilization): remote GPU busy reads 0% while the worker is inferring (P2)
- [ ] [#227](https://github.com/jordanallenlewis/rushes/issues/227) Gyro-based stabilisation and horizon lock (P3)
- [ ] [#233](https://github.com/jordanallenlewis/rushes/issues/233) 360 footage: auto-reframe to flat (P3)
- [ ] [#234](https://github.com/jordanallenlewis/rushes/issues/234) Semantic highlight scoring and learned feedback (P3)
- [ ] [#590](https://github.com/jordanallenlewis/rushes/issues/590) Desktop app: spike a small native shell around the local studio (P3)
- [ ] [#348](https://github.com/jordanallenlewis/rushes/issues/348) Flaky test: test_cancel_kills_children_that_outlive_the_leader
- [ ] [#401](https://github.com/jordanallenlewis/rushes/issues/401) serve: a profile whose name contains a dot validates and lists, but runs started from the web API refuse it

<!-- roadmap:end -->

## Later

Ideas without a target release include export to editing suites, opt-in stock media and music services,
generated media, scheduled runs, watch folders and shared workspaces.

## Needs the maintainer

A test YouTube channel with an OAuth client for the publishing integration tests (0.8).
