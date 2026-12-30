# Approval, clock, advice · [One edit plan](edit-plan.md)

## Approval (package C)

1. **One history, one plan.** Every choice is one `decision` with a typed value: `brief`, `film` (title, thread, format) or one of `items`, `answers`, `rules`, `scenes`, `trims`, `pauses`, `files`, `exceptions` with an ID. The last one of a key counts, null takes it back. A `draft` is this history and its open questions. The approved [plan](edit-plan.schema.json) is written from the history and the examined recordings (`fps`, `voice_map`) alone. IDs survive edits and undo. A split scene keeps the ID in its first half. Import the old `beats/{id}/plugin` choice once. Then retire it, the strategy approval and the later chapter planning.
2. **Approve only a complete plan.** Refuse open words, broken limits, missing host permission, changed inputs, short sources, overlapping words, unavailable checks and unresolved privacy findings. Lettering must repeat its source: the wish, spoken words, a table cell, or text the person gave (`given`: in the taste, the film title, a chapter, typed: `person` is true, its field in `where`). A proposed chapter title counts once the person saved it. Numbers match whole, sign included. Refuse `sound.music_under_db` below 12: it cannot pass check 2. Named parts must be those of the request, in its order. An answer holds the hash of the wish it belongs to. See the [replay](evidence/contract.py).
3. **Any later change needs a new approval** and shows what differs. From now on `review.storyboard` unset, `off` and `ask` wait for a review. Only an `auto` the person chose approves by itself. Open words make it wait once. Suggested limits (pace, stillness) never hold it: the exception is recorded as "automatic run" and named in the file's receipt. Limits from the wish still hold.
4. **Approve and start can be repeated safely.** The same ID returns the first answer. One approval starts one run.
5. **One attempt at a time.** Write item, attempt number, inputs and time limit to disk before starting a tool. After a crash verified output is kept, an unfinished attempt counts as used. Never send a hosted request twice, ask the service first. Stop a tool that writes no frame and no line on stdout or stderr for 300 s. A tool's child processes share its reservation and end with it.
6. **One verdict for leaving.** Studio, downloads, command line, agents, archive and publishing ask one function: does every active row have its receipt for the file as it is now? A plan without rows is never complete. If the version stored with the run is older than these checks, the video leaves as before, marked "made before these checks".
7. **Publishing.** Upload private and without a publishing time. `package.py` copies `publishAt` into the first upload today. Attach everything, read it back, then publish as approved.
8. **A Short may ask a question in its title.** `shorts_choice.verified()` accepts only the Short's own first sentence today (`title_of`). It must accept the `title` its file has in the approved plan, and `stages/shorts.py` keeps it.

## One clock (packages C and D)

Turn each source time into whole 48 kHz samples once. Output time is their running sum. Picture frames are rounded from that sum, and an uncut run is counted from one start. If the last frame ends before the last protected sample, hold it one frame longer. Every stage reads these numbers and none rounds again.

`one_clock` tests:

| Case | Result |
|---|---|
| Split a running shot at 2.05 or 4.15 s (30 fps), 2.30 s (25 fps), 0.25025 s (30000/1001) | No frame skipped or repeated |
| Cut at 9.15 s, 30 fps, sound 6,400 samples early or late | Picture changes at frame 274, sound at sample 432,800 or 445,600 |
| 0 to 1.034367 s, then 2.002 to 3.036367 s, 30000/1001 | Second piece ends at sample 99,300. 62 frames hold 99,299, so 63 frames |
| Speech ends at 2.15, 2.58 or 51.02 s, 30 fps | 65, 78 and 1,531 frames |

## Advice from a model (package B)

- **Four calls instead of one.** Today's five storyboard guides take 7,577 bytes. An 8,192-token model has room for 7,040, counted as one token per byte when there is no tokenizer. Give each call its own guides in `skill_guides.JOBS`: opening and structure (`hook-writing`, `script-structure`), rhythm (`retention-editing`, `pacing-and-cuts`), placement and sound (`graphics-and-text`, `audio-and-sfx`), critique (`hook-and-retention`). 2,079, 1,673, 1,451 and 2,782 bytes stay for the question. Ten minutes of talk need 28 to 43 requests, part by part, with 300 to 700 bytes of offered items.
- **Every checked answer is kept as it arrives.** The limit counts per request (`llm.timeout`, 300 s today), with one correction each. A failed request leaves the rules draft for its part. In an automatic run the first request without an answer ends the advice. The person can go on at any moment.
- Permission, provider choice and privacy check stay as they are. An answer may only name an offered item. Advice never counts as a used tool.

## Repair today's code first

These cases put a wrong number on the picture today. Fix `_clean_emphasis_token`, `exact_emphasis_echo` and `emphasis_candidates` (`stages/captions.py`), `_facts` (`storyboard/propose.py`) and `card_problem` (`storyboard/promise.py`). Refuse each card.

"ROI −10%" became "ROI 10%", "ROI .5%" became "ROI 5%", "≥10 days" became "10 DAYS", "<3 hours" became "3 HOURS", "not 10 percent" became "10 PERCENT".

Test "up to", "about", units and periods the same way (`source_facts`).

## What the tests do

"Replayed": the [evidence scripts](evidence/README.md) show it on the example.

| Test | Input and expected result |
|---|---|
| `passive_open` | A second take opens while the first is being hashed |
| `prepare_shares_threads` | One free thread and a running render: preparation waits |
| `personal_skill` | Its text never reaches a fake hosted model unasked |
| `cold_pick` | 8,192 tokens, no tokenizer, ten minutes of talk, a server that hangs once: answers that arrived stay. An automatic run asks nothing more. Arithmetic replayed |
| `missing_weights` | Nothing downloads |
| `every_wish` | "with a chart", "next to", "followed by", "while soft music plays", "mit einem Chart": only words naming an item are answered, approval stays closed. French, bare names, "Zeig den Globe nicht", "Show no globe, add a chart": nothing is answered. One item claiming the whole sentence, "nothing more" over a request or without another answer, a wrong quotation and "nothing more" set by Rushes: refused. "Compare 2023" changed to 2024, "with no music" to "with my music", "globe" to "ocean": open again. Replayed |
| `answer_with_item` | "No zooms or music", "Without zooms, captions or music", "Don't use captions", "Never use music", "Don't show the globe", "I don't want any music", "Show the globe but no captions, plus a logo", "Montre le globe sans zoom ni logo": nothing suggested, every word open, approval closed, each "without" on top of the list. "Keep it under 2 minutes, no zooms, no music" needs three answers before "that is all". "Show the chart. No globe." with the globe left out: refused while it is in the plan, approved without it. "No planet." with the globe chosen: the same. "No zooms." left out without its limit, or with a push-in still in the plan: refused. "Please skip:" with "the captions" and "the music" on the next lines: nothing suggested, both limits offered. "At least 2 minutes, at most 5 minutes" suggests 5. Replayed |
| `no_wish` | Recordings only: draft, approval and run work. Ten minutes of one speaker with `auto` start, the receipt names the exception. "Under 2 minutes" still holds them. Replayed |
| `name_card` | Name and end card from a taste, no wish, `auto`: approved, both in the film. Another name, a changed taste, a text without a source or typed text nobody typed: refused. "10 %" from "-10 %", "2.5 %" from "12.5 %": refused. Replayed |
| `film_rules` | "Under 5 minutes", "no zooms", "no music", "no captions": 5:01, a camera move, a song or captions in the picture close approval, also in a replacement. Replayed |
| `too_jumpy` | 14 changes a minute in an explainer need a reason. A limit from the wish cannot be lifted. Replayed. The default draft stays within the suggestion |
| `too_still` | Ten minutes of talk without a new picture: approval waits for one or for **Keep it calm here**. Two cameras taking turns pass. Replayed |
| `short_broll` | B-roll visible for one second is refused. Replayed |
| `two_pins_one_scene` | Both orders, undo, reopen. Replayed |
| `required_both_ways` | Any row, field, file or named part changed or gone: refused. Replayed |
| `short_beside_face` | Beside the interview face the drawing does not fit. The plan offers it alone on a plain ground. Replayed |
| `short_question_title` | A Short whose words leave out the question keeps its approved title through `verified()` and publishing |
| `replacement_has_frames` | 90 instead of 300 frames: refused. Replayed |
| `dropped_item` | The replacement takes the phrase along: without it only the replacement may be delivered. Replayed |
| `finished_length` | Words from 0 to 29.8 s give 923 frames, not 900. Replayed |
| `one_clock`, `source_facts` | The tables on this page |
| `lost_reply` | **Approve** sent twice: one run |
| `missing_word`, `clipped_word` | A word gone, covered, shortened or cut by its container, and an empty clip: each fails. Replayed |
| `missing_part`, `closed_globe` | Mantle missing, no artwork, a globe that never opens, core before mantle: each fails. A drawing without words passes. Replayed |
| `mark_over_year` | A 35 % watermark over "2024" fails. Replayed |
| `wrong_broll` | A soft clip passes, another recording fails. Replayed |
| `camera_move`, `dissolve` | Push-in to 1.06, pull-out, a move that goes in and returns, punch-in held at 1.06, close-up held at 1.25 and a pan pass. Each one missing fails, so does a move of 2 % or a framing of 1.005. Between speaker and B-roll, both ways, dissolves of 6, 9 and 24 frames (the defaults and the voice-over taste) and a slide pass, a hard cut in their place fails. A fade between two B-roll clips that touch is refused. A cut filler keeps its join of two frames and `moves_jump_cuts` passes, without the join it fails. Replayed |
| `burned_captions` | Captions on, one cue missing in the Short: fails. Silence between cues passes. Replayed |
| `many_captions` | 320 cues in ten minutes: checking them takes less time than composing that film once. One lost cue is named. After **Fix and continue** only cues whose text, place, time or picture changed are checked. Time and lost cue replayed |
| `missing_speech` | Today's voice chain with default music passes. Word times 100 ms off change nothing, none is used. A muted word of 0.1 s or more, music 15 dB over the voice and one word under a loud effect fail. Silence inside a pause the transcript confirms is allowed. Replayed without that pause |
| `quiet_sound` | Four cues 43 dB or more under their bed fail. One 28 dB under passes. Replayed |
| `lost_frame`, `still_chart` | A lost frame of a still chart fails. The chart itself passes, a frozen speaker fails. Replayed |
| `short_effect` | An effect approved for a Short is heard there |
| `nothing_added` | Talking-head, screen-tutorial, essay and news tastes on a plan without moves, music and sounds: the video has none. Today only B-roll and graphics are held to the storyboard |
| `same_graph` | Forecast and run give the same order. Each check is a step with a duration or "unknown" |
| `checked_as_it_goes` | A bad first drawing stops the run before any long render |
| `fault_only_in_short` | A part covered only in the Short is found before the film's render starts |
| `change_one_title` | Only the title's tool starts, and its film is made again. A new estimate starts nothing. Replayed |
| `next_job_starts` | It starts while a report is blocked |
| `long_chain` | 720 steps in a row |
| `one_generation_left` | Two pictures ready, limit one: one starts |
| `switch_renews_receipts` | After the replacement, film and Short need new receipts. Replayed |
| `resume_after_crash` | Killed during the second tool: the first output stays, the second counts one attempt |
| `child_limits` | A tool that starts four processes stays within its reserved threads and memory |
| `partial_draft` | Decisions and open words reopen unchanged |
| `double_enter` | Enter twice on **Allow** allows one item and does not move the page at 390 px |
| `long_plan` | 40 scenes and 120 items at 1440 and 390 px: every question and failure can be reached |
| `fix_and_continue` | After a stop, kept rows say Ready and the reason for the pace stays. After a new approval no unchanged tool starts |
| `off_requires_review` | Studio, command line, agent |
| `no_drawing_before_approval` | The preview address starts no plugin |
| `failure_named` | Scene, tool, time and reason |
| `missing_attachment` | Failed captions leave the upload private and unscheduled |
| `unchecked_never_leaves` | Every export path. A video of an older Rushes still leaves, with its mark |
