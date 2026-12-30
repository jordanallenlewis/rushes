# One edit plan · #1326

[Sketch](edit-plan.html) · [Schema](edit-plan.schema.json) · [Editing rules](edit-craft.md) · [Approval, clock, advice](for-c.md) · [Measurements](evidence/README.md) · [Who is believed](edit-plan-trust.md)

## The promise

For every approved item: the named tool ran for this plan, or an unchanged item keeps its checked output. Its output says what was approved: words, numbers, named parts, order. It is visible or audible in the finished file at its time, uncovered. If not, the run stops and says which item and why.

**The run adds nothing that is not an item.** Camera moves, transitions, music, sounds, cards or a watermark that a taste suggests stand in the draft, visible and removable, or do not happen. Skin, blur and colour are settings of the recording. The blended frames that soften a cut (two to eight) belong to it and stay under `moves_jump_cuts`.

We trust FFmpeg and the operating system. Today's QA stays. A receipt never claims that the speaker is right or artwork has no stray mark.

## What the person sees

**Storyboard** shows each scene's purpose, picture, sound and pace. **Technical plan** shows tools and what can run together. Both edit one plan. **Approve plan** starts the work.

- **Opening is passive.** Saved results show, new recordings are "not examined". No hashing, tool or download.
- **Prepare recordings** reads tracks, transcripts, shots, faces, screen text, tables, notes, with installed models only.
- **One list of tools** joins plugins, guides, personal skills, models and paired computers, with version, licence and reason. Hosted models get a personal skill only with permission.
- **The draft works without a model.** One only chooses among offered items.
- **A draft can be reopened.** The page says why approval is closed.

## From the wish to the required list

A 30-second explainer. The person wrote: *Open with the title "Our changing planet". Show "The surface" as I say it. Show the layers inside the globe in 3D.*

1. **Keep the wish word for word.** Every word without an answer is underlined and keeps approval closed.
   - **Rushes reads only plain sentences:** in a language with a word list (`LANGUAGES`: English, German) and without a word of refusal (no, not, never, only …). There it answers words that name an item (`names`) or quote its lettering, and preselects the next request it recognises. Elsewhere nothing. A line ending in a colon includes the lines after it.
   - **The person chooses from a list:** limits on top, then items, "Ask for something new" (opens matching offers), "Leave out", "Guidance, not checked". An answer closes only the words it names. **What is left out leaves the plan too**, until the answer is taken back. Leaving out a kind is its limit: "without music". If words name nothing in the plan, Rushes says so and the person picks the item.
   - **Nothing more in here** closes the rest of an answered sentence, never a request Rushes recognises. One button may do both: **Allow Cinetic, that is all**, beside **Allow, there is more** and **Leave it out**. The words it covers show before the click.

   Only the person says "nothing more", guidance or "left out". A quotation must stand in its item's lettering, be guidance or left out. An automatic run with open words waits once. A changed sentence is open again. No wish is fine.
2. **A limit for the whole film is compared by code:** seconds, changes per minute, or "without" a kind of item, such as music, captions in the picture or camera moves with held close-ups. Replacements too.
3. **Decide per item.** Each has its own key. Only the host allows a plugin.
4. **Write the required list from the decisions alone**, before any file list: file, item, main choice or replacement, appearance, time, box, named parts. A second function crosses off the decisions. Nothing may be left on either side.
5. **Finish the layout first.** Resolve lead-in, tail, bumpers and end card. Shorts use the speaker's real face. A drawing that does not fit beside it stands alone on a plain ground or is left out.
6. **A replacement is a full choice**, agreed in advance with its loss. Its source must have the frames. The loss names items it takes along.

## Three checks

**1. The tool's own output, when the tool finishes.** The pinned version made it.

- The tool returns the words it laid out, with the box of each and its container. The text must match letter by letter, signs included. A shortened word or one leaving its container fails. If a tool cannot return them, Rushes draws the words.
- Compare with a frame drawn without its letters. Each word must change 1 % of its box by over 44 levels (`INK` and `2 * FAR` in `storyboard/check.py`).
- The same for each **named part**, drawn without it. It must be there at its time, in its box, later ones not. A tool whose drawing names no part is not offered.

**2. The composition, before any long render.** One step after captions and sound, before film and Shorts. Compare frames with and without the item at the start, middle and end of its hold: same 1 % and 44 levels. Read a file's frames in one pass. The hold starts after the entrance.

- No later layer (watermark, captions, camera, card) may touch the box of a word or named part.
- **Captions in the picture** have one row per cue, with text and box, checked once at its middle. Silence has no row.
- **A camera move that changes size**, in or out, is judged by that change from start to end (`growth` in `storyboard/check.py`). One that returns is judged at its hold. Under 3 % (`GROWS`), or on a picture with too little detail, none is offered. A held closer framing or a pan is compared with and without. **A transition** must differ at its middle from the picture before and after, or is not offered. Speaker and B-roll join as today. Two B-roll clips that touch get a cut.
- Recordings and B-roll are composed from the approved file, start frame and crop.
- **Speech:** where the approved recording itself speaks (`voiced` in [checks.py](evidence/checks.py), no word times), the finished voice may not fall under −60 dBFS for 100 ms. In 400 ms windows it usually lies ≥12 dB over music and effects (`audio.duck_db`) and never below them.
- **Effects** are heard over their span, music and room sound in the nearest word gap: at most 30 dB below everything playing with them (`END_CARD_BED_DB`, `stages/qa.py`) and at least −60 dBFS.

**3. The finished file, when it closes.** Its time stamps are exactly the planned frames without a gap. At the middle of each item its picture is the composed one (under 1 % beyond 44 levels), its sound the checked mix (`SAME_SOUND`). Every active row has one receipt.

A receipt names row, tool, version, output, input hashes and run. A checked full-frame hold is exempt from the freeze check for its time.

**When a check fails:** hold what depends on the item, retry once, then the agreed replacement once. The run (package E) reopens the item's stage and those that use it. Otherwise stop, show scene, tool, time and reason, and offer **Fix and continue**. The next approval makes only items whose request, inputs or tool version changed. Checks 2 and 3 run again, captions only where text, place, time or the picture under them changed.

## One timetable

Forecast and run use one function: `pipeline.stage_graph`, with the approved items inside their stages. An item waits for all its stage waits for. Drawings in one stage may run together. Reserve threads, memory and graphics card for the whole request or wait.

- Reserve generated pictures before the call.
- Unknown durations say unknown. The checks are steps of the forecast. Savings come only from that computer's measurements.

## Who builds it

A ships alone and first. B to F build in parallel against the [schema](edit-plan.schema.json), merge in order and switch on together. See [today's files](evidence/README.md#where-to-connect), [the tests](for-c.md#what-the-tests-do) and [trust](edit-plan-trust.md).

| Package | Acceptance tests |
|---|---|
| **A** Guard | `one_lost_pin`: three approved, two drawn, today's run fails |
| **B** Context | `passive_open` · `prepare_shares_threads` · `personal_skill` · `cold_pick` · `missing_weights` |
| **C** Contract | `every_wish` · `answer_with_item` · `no_wish` · `name_card` · `film_rules` · `too_jumpy` · `too_still` · `short_broll` · `two_pins_one_scene` · `required_both_ways` · `short_beside_face` · `short_question_title` · `replacement_has_frames` · `dropped_item` · `finished_length` · `one_clock` · `source_facts` · `lost_reply` |
| **D** Checks | `missing_word` · `clipped_word` · `missing_part` · `closed_globe` · `mark_over_year` · `wrong_broll` · `camera_move` · `dissolve` · `burned_captions` · `many_captions` · `missing_speech` · `quiet_sound` · `lost_frame` · `still_chart` · `short_effect` |
| **E** Run | `nothing_added` · `same_graph` · `checked_as_it_goes` · `fault_only_in_short` · `change_one_title` · `next_job_starts` · `long_chain` · `one_generation_left` · `switch_renews_receipts` · `resume_after_crash` · `child_limits` |
| **F** Views | `partial_draft` · `double_enter` · `long_plan` · `fix_and_continue` · `off_requires_review` · `no_drawing_before_approval` · `failure_named` · `missing_attachment` · `unchecked_never_leaves` |
