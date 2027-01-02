# qa

**Layer:** gate

## What it does

Runs deterministic checks on the finished master. If any gate fails, the stage fails and the run stops for the stages that wait for qa. The derived outputs (package, thumbnails, Shorts) are built from the layers, not from the master, so they run beside it and are not held back by its gates. The run exits 1 with `kind: gate_failed`; `out/master.mp4` stays on disk for inspection and `rushes publish` refuses it. When the master passes, `work/render/` is deleted; `work/mezz/` goes at the end of the run once no reframed Short still needs it, unless `render.keep_mezzanine` is true. It writes a JSON report and a contact sheet (a grid of frames) so a person or a model can glance at the whole video quickly.

The gates come in families, one function each in `rushes/stages/qa.py`, run in order from `GATE_FAMILIES`. The main ones: master (size, frames, A/V), storyboard, sound, picture detectors (black, freeze), edit and text, picture layers, notices, overlays, VMAF. A picture stage with its own gate function (`matte_gates`, `skin_gates`, `bokeh_gates`) is listed in `PICTURE_LAYER_GATES` and qa calls it on the stage's artifact when the stage ran; qa never re-implements those measurements. A stage that reports notices is listed in `NOTICE_SOURCES` (camoverlay: the camera mostly lost; skin and bokeh: on but no piece processed, so the master lacks the effect asked for; moves; layout); its notices go to `qa.json` `notices` and never fail the run.

**Opening room.** At the start of a recording with a complete first word, cut rounds the missing part of the
150 ms quiet head up to whole frames and holds the first picture. The hold precedes the finished mix. The timed
opening fade ends by the first word. QA checks the actual held frame count and measures the rest of the window
on the finished voice in 10 ms bins. If processing brings up sound sooner, a hands-off run can request a full
150 ms hold and check the new render once. An edit inside an existing voiced run fails `start.whole_ok` even
with a hold. Sound inside the quiet window alone does not prove a clipped word.

**Skin smoothing.** The skin stage [checks and reduces the blend per piece](skin.md#automatic-repairs) before
the master is made. QA checks the measurements at each delivered strength and lists adjustments in `notices`.

**Failure semantics** (DESIGN 10.15). A failed gate ends the run with exit 1 and `error.kind = "gate_failed"`.
A gate named in `qa.warn_only` is listed under `warned` instead. No stage retries itself to pass a gate.
A hands-off run may ask for one repair of the voice's lead-in or tail, or of an empty card (below).
Each check keeps its own rule for missing evidence. For example, a missing lip sync model skips that check.
When `privacy_reocr` is enabled, a missing text reader fails the check.

**How much was checked.** See `info.coverage` in `out/qa.json` or `rushes qa <take> --json`. Each entry
gives the `unit`, the number of usable readings (`measured`), the `total` in scope and a `state`.

| State | Meaning |
|---|---|
| `measured` | The check covered everything in its stated scope. A reading can still fail. |
| `sampled` | The check looked at selected moments or got readings for only part of the scope. |
| `unavailable` | There was no usable reading. Check the details in `info` and review that part yourself. |
| `exempt` | Nothing needed checking, for example a video with no joins. |

For example, `join_sync.audio` can be measured at 14 of 14 joins while `join_sync.picture` is sampled
at 3 of 14. An offset of zero frames means the picture changed on time. With zero readings, the
picture timing is unknown. Where shown, `selected` counts the points chosen for a check, including
those that gave no reading. The `exempt` count is outside the total. A `null` total means the count is unknown.

Read counts in their own units. Checking all selected windows for lip sync is still a sample.
`master_speech.sound` covers the edit while `master_speech.recognition` can cover just the flagged places.
`caption_alignment` checks the ASS file. For emphasis cards, `captions_render.contrast` and
`captions_render.ocr` report separately on the sampled pictures. For older reports, `rushes qa` and
`rushes eval` use the saved join counts when available and leave the file alone.
An absent entry makes no claim about how much was checked.

For `matte_interior_dips`, `failed_checks` points to the worst failing frame in the finished video, even if it
falls outside the first 30 failures listed in `info`. The check gives the measured fraction, limit, engine and
backend for that part of the cut-out. If a larger, brief dip was exempt, `info.matte_interior_dips.worst`
still shows it and `worst_failure` identifies the frame that failed.

**First-choice tools** (`first_choice`). Rushes checks availability before the edit and lists missing tools with setup instructions. QA uses that same snapshot to check motion graphics, effects, voice clean-up, simple-chain loudness, background blur and generated B-roll. A fallback when the tool was available fails QA by default, including for existing tastes. The failure names the job and a fix. An unavailable tool produces a notice. Disabled jobs, deliberate alternatives and jobs with nothing to do stay quiet.

See `out/qa.json` under `info.tools` for the evidence, including on a failed check. For new renders Rushes matches graphics and generated inserts against the overlay IDs in the master and effects against the delivered mix. The completed run also lists the tools in `out/features.json`. Thumbnails run alongside QA and check their scene result when their own stage finishes. Their row appears in the final summary.

The same gate fails a job a language model did without its editing skills (`work/ai_jobs.json` lists the skills of every
call). Rushes checks the assigned names and forms. A cached stage keeps its evidence across resumes. Running the
stage again replaces that evidence even if only rules ran. Older records without a skills field are marked as legacy.
Jobs that end after QA, such as thumbnails and Shorts, are checked when the run finishes. A failure updates the QA
report, stage state and failure event even if QA was cached.

Each motion graphic needs its own evidence in `work/graphics.json`. A template, font or word entrance Cinetic
does not support can use HyperFrames. A successful card cannot excuse a failed, blank or missing one. For sound
effects, a generated sound that cannot fit between words needs both provider provenance and the recorded reason
for skipping it. A provider failure or a silent file cannot establish that no sound fit.

**VMAF is informational, not a gate.** With an ffmpeg built with libvmaf, qa scores each mezzanine piece against the same master frames (both at the master size) and records `info.vmaf` (`min`, `mean`, `pieces`, `threshold` = `qa.min_vmaf`, `below_threshold`, and the reason it is informational). The reference is the picture before the grade, overlays and captions, which the master carries, so a low score can mean those layers rather than encoding loss; the honest reference, the composed window before captions, is not kept. When the fit gives the master another shape than the mezzanine (pad, crop or blurred fill to another aspect ratio) the score would compare different pixels, so it is not measured (`info.vmaf` says why). Without libvmaf `info.vmaf` says "not available".

**Voice checks.** Rushes follows each spoken word through the cuts, even with captions off. It compares the
same words in the recording and the finished voice for changes in tone. It checks their timing and levels
in the delivered sound after allowing for any intro. A loud passage kept for its sound, such as applause,
does not count as speech or as background noise in a pause. The checks for overall loudness, peaks and
clipping still cover the entire video.

If there is too little speech for a measurement, the report says `not measured` and gives the reason.
If the transcript is empty or the cut removed every word, `info.tone` and `info.harshness` say
`not checked (no speech in this edit)`. A missing or unreadable transcript alone never exempts an edit
from the voice checks. The [audio guide](audio.md#gates) lists the measurements and limits.
If the simple chain skips requested soundscape beds, `out/qa.json` lists the reason in `notices`.

**Voice consistency.** These numbers describe how much the voice varies in volume. They cannot fail a run.
`info.voice_dynamics.voice_lra` measures the difference between the 95th and 10th percentiles of three-second
speech levels. Only time inside words counts toward those three seconds. `speech_p90_30s_lufs` gives the 90th
percentile in each 30 seconds of the edit that contains speech. `speech_p90_spread_db` gives the difference
between the highest and lowest of those values. Without word timings the report says `not measured`.

**The bed's dip before the peak is informational, not a gate (yet).** With `sound.peak_dip_db` on and a music bed, `info.bed_dip_before_peak_db` is how much lower the bed sat (median 50 ms level) in the 1.5 s before the top-salience moment than in the 3 s before that, measured by the audio stage on the bed it mixed (`work/audio.json`). `info.bed_dip` names the moment (`t`, `sid`, `reason`), the planned `db` and `recovered_db`, the bed 1-2 s after the moment against that reference (speech under the moment ducks it, so it is a fact, not a target).

**Clips that can stutter** (`info.uneven_clips`, a notice). Footage of yours whose frame rate does not fit the video's, such
as 24 in a video at 30, has some pictures on screen twice as long. `qa` names each clip that moves and what to do about it. Rushes does
not change your footage; a generated clip is played at a rate that fits instead.

**A rest in the music is no clipped word** (`word_endings`). At a cut where the voice alone (`work/voice_bus.wav`) is
already 25 dB under the word before it, a fall in the sound is the music's. It is noted as `music_db` and does not fail.

**Music that disappears** (`info.music_silent`, a notice). The audio stage measures the music as it goes into the mix;
`qa` names every stretch of more than 3 s in which it cannot be heard. The music's own ending (`audio.music_end`) and
sections that get no music are left out.

**The last second keeps one look** (`tail_continuity`). qa reads the mean Y, U and V of each frame of the master's
last second (at 64x36) and fails a frame-to-frame step larger than `qa.tail_max_jump` (3 levels of luma, half of
that in either chroma) that no planned change explains: a cut join or dissolve, an overlay's edge or fade (graphics,
B-roll, cards), the edit's fade-out or a bumper join, each with a frame either side. It caught a master whose last 14
frames were the source's next, brighter and cooler shot: the cut's tail ran past a scene cut in the source (the cut
stage now stops it there). A step the recording makes itself at that moment, in the same direction and at least half as
large (a click that opens another view in a screen recording), is listed as `recorded` and does not fail.
`info.tail_continuity` lists the steps.

**A repair runs again only what it changes.** When the only fault is one a hands-off run can repair (the lead-in or tail
of the voice), qa asks for one repair. The cut, or the finished voice, is first made again on its own: when it comes out
the same, nothing after it runs again and the run ends with the first verdict.

**A still screen under speech is normal.** `frozen_under_speech` looks at camera pictures only. In a recording that
mixes both, the pieces `work/screen.json` calls a screen are left out, also when a small face sits in the corner.

After excluding authored stills and applying `qa.max_freeze_speech_s`, QA decodes only the remaining
`freezedetect` candidates again at 960×540 in grey. It ignores burned caption boxes and averages 5×5 cells
to suppress grain. A 20×20 block must change by more than four grey levels and three times the median block
change on two consecutive frame pairs to show motion. This catches a moving mouth even when the whole frame
changes very little. The separate `no_freeze` gate still uses the full-frame detector.

**B-roll pictures** (`broll_no_bars`, `broll_not_static`): see [broll.md](broll.md#picture).

For a review pack an agent can read (a filmstrip and waveform at each cut, the gate table, the transcript with flags), run `rushes review <take>` afterwards: see [../review.md](../review.md).

## Status

**Full** for the gates below. VMAF runs only with an ffmpeg built with libvmaf. Lip sync is checked when the face-landmarker model and a full-frame presenter appearance of at least six seconds are available; otherwise the report records why it was not checked.

## Why this tool

Every gate is a measurement against a number, so the same master always gets the same verdict. Loudness and peak are measured on the delivered AAC track, not on the pre-encode mix.

| Gate | What it checks |
|---|---|
| `resolution` | Master size equals `render.width` x `render.height`. |
| `frame_count` | The master has exactly the EDL's frames (sum of `f1 - f0`, which is `round(runtime x fps)`); skipped when an intro or outro is joined. |
| `av_sync` | Video and audio durations differ by no more than `qa.av_sync_ms`. |
| `lip_sync` | The offset the render adds between mouth and voice (#425). Windows on full-frame presenter appearances from `layout.json`, each inside one EDL piece, are mapped back to the source through the EDL. The same `jawOpen`/voice probe reads the master and the source at the same moments. The gate fails only when master minus source differs by more than 67 ms from the shift the applied picture delay asks for (`-video_delay_ms`). A source that reads far from the -133 ms natural mouth lead, rendered exactly, passes: that reading is advice at ingest (`video_delays.<role>.advice`), never a QA failure. With no confident pair of readings the gate is not checked. QA never re-renders automatically. |
| `loudness` | Integrated loudness within `qa.loudness_tolerance` LU of `audio.target_lufs`. |
| `true_peak` | True peak at or below `qa.max_true_peak`. |
| `word_endings` | No word loses its end where the recording itself cuts to another picture and the sound after that cut is surely still the word (`words_cut_off` in `qa.json`, found in the recording's own voice). And no word loses more than 15 dB at a join (`word_end_drops` in `qa.json`): the fall in the last 40 ms before the join and across it, less the fall the unedited voice (`work/voice.wav`) has over the same frames (`source_db`), so a release that decays on its own into the quiet frame the cut chose passes. |
| `accent_sync` | Every sound effect peaks within 80 ms of its picture event (`accent_offsets_ms`). |
| `final_dialogue` | The voice gain changes by no more than 3 dB over the closing words. |
| `audible_tail` | The master ends with no more than 250 ms of silence. |
| `no_clipping` | No clipped samples. |
| `no_black` | No black run of `qa.max_black` seconds or more, except in the last 3 seconds. |
| `no_blank_frames` | No flat or near-uniform master frame; the report calls out hits within 0.5 s of a sting boundary. |
| `soft_insert_edges` | Every configured intro/outro edge is a measured gradual transition unless `render.bumper_transition_s = 0` explicitly requests hard cuts. |
| `no_freeze` | No frozen picture for `qa.max_freeze` seconds (only when above 0). |
| `pauses` | Every pause between words is as the edit planned it. The cut lists the pauses it keeps on purpose in `work/edl.json` `pauses`, each with its length and reason ([the reasons](cut.md#pauses-the-edit-keeps-on-purpose)); such a pause may be as long as planned, plus 0.15 s. Every other pause has to stay within `qa.max_pause`. `info.pauses.over` lists the pauses that fail, with the time and the words before and after, and `info.pauses.planned` counts the longer ones that pass by plan. |
| `edges_clean` | The video neither starts in the first word nor ends on the last (words-engine edits). Start: the first piece begins at least 0.1 s before the voice's onset on the source envelope (faint room sound before the first word, at least 16 dB under it and followed by quiet, does not count when the finished voice starts quiet: `info.edges.start.room_sound`), at or after the scene start, the first 0.15 s of the finished voice (`work/voice_bus.wav`) are quiet (a recording that itself starts on the voice is a notice instead, when the edit starts at its first frame), and the first 0.2 s have no black run of 0.1 s. End: the last kept word is a sentence end and ends at least 0.15 s before the source's end, the level falls under the floor + 6 dB inside the tail, the master runs at least `qa.min_tail_s` (0.3) past the word, and the last 0.1 s of the finished voice are quiet. Also: voice already sounding at the recording's first frame is only a notice and a review warning (`info.edges.start.unconfirmed_open`), never a failure: `keep` says the first word is whole, no voice follows the edit that the transcript and the removed speech do not account for, and the edit ends before the next sentence the recogniser missed (`edges.next_voice`) (`complete_ok`), and the held lead-in frames the render joined (`master.json` `intro_frames`) are the ones the cut planned (`hold_ok`). A cut-off sentence kept on purpose (`edits.json` `keep`) is listed in `info.edges.override`, not failed. Where the edit starts or ends on a stretch without words that belongs there (a loud moment, or one put in in Review), that side's checks of the first or last word do not apply. Details in `qa.json` `info.edges`. |
| `platform_<name>` | Duration within the platform's limit, for platforms whose orientation matches the master. |
| `edl_valid` | The edit list has no validator rejections. |
| `join_sync` | At every join of two pieces the sound changes where the edit plans it, within one frame (at least 25 ms, and 40 ms where `audio.joins` is `fade` or `roomtone` and `cut.fade_ms` is over 30, for the parts themselves fade there): on the picture's cut, or as many frames before or after it as the join is split (`split` in `work/edl.json`: a J-cut, an L-cut, or a word that sounds on). Measured in the spliced voice against the recording; a click the splice takes out of a pause does not count; `audio_offset` lines the delivered sound up with it. The picture's cut is measured in the master too, at every split join and at up to 40 straight ones, where nothing else changes near it and the cut shows clearly. `info.join_sync` counts the joins whose sound was measured (`measured`) and whose picture could be judged (`pictures_measured`), and lists the split ones and the wrong ones. |
| `voice_lead` | With `cut.voice_lead_frames` or `cut.split_edits` set: at every measured picture change the voice leads (or trails) the picture by more than 0 and at most 15 frames (where `cut.split_edits` gives a lead of more than 12 frames, as `strong` does at 48 frames a second: that lead and three frames). Both are measured in the master, the voice in its level and the picture in the difference between frames. A change with no pause in the sound, or no visible step, is listed in `info.voice_lead` as not measured; with none measured there is no gate. |
| `storyboard_match` | Only with an approved storyboard: the finished video is that storyboard, part by part. What each part asks is worked out again from the approval and the full words, compared with the edit list, pictures, cards, camera moves, captions and music, and then with the finished file itself: its sound against the recording where each part plays, frames inside every picture you placed against that file, every card against its drawing, camera moves and captions in the picture. A difference you chose passes and is a note in `notices`: a change you made in Review to that very item, or the recording where you approved it as the replacement for a drawing. Every other difference fails, also when the step gives a reason, and so does a step that records nothing. The step that makes an item is checked in the same way when it ends, so the run stops there and not at the end. `info.storyboard_match` lists every difference and how much was looked at. Speech is compared as a wave, so music, noise removal and a voice finish do not matter; pictures by their points of detail, so a new size, place, colour, caption or camera picture does not; a camera move by how much larger the recording gets; captions by their colours in their place, which can only raise a doubt. `nearest` gives how close the weakest right part came to its limit, `how` what was compared in the finished video and what only in the plan of the edit (dissolves, spelling, music). What the finished video does not show clearly is in `unsure` ("could not tell"): Review shows it and it never fails the check ([how sure it is](#how-sure-storyboard_match-is)). The title and the thumbnail are made after this check; Review compares them with the finished files when it opens. `info.storyboard_left_out` names pictures of the taste that the approved storyboard does not show (file, part, words); it never fails the check. |
| `cold_open_complete` | The line copied to the head of the edit (`cut.cold_open`) plays whole sentences, with no word of it or around it cut off. |
| `cuts_on_beat` | When the cut was laid on the music (`cut.on_beat`): every cut, and the end, is within 1.5 frames or 40 ms (the larger) of a beat of the music in the finished file. Where the music plays is measured by lining the track up with the delivered sound; where a cut is, from the picture when it shows clearly, else from the edit list. Fails too when the track is not heard where it was planned. `info.cuts_on_beat` has the worst distance and the share within the limit. |
| `scene_cut_in_piece` | No kept piece crosses a hard picture cut in the source into another shot (a transition or a card), or over damaged source frames, without a picture hold over it (`edl.json` piece `hold`; `cam_hold` for damage in the separate camera file, checked where the finished video shows that file; a Short alone is not looked at here). |
| `scan_clean` | `scan` left nothing to review. |
| `privacy_reocr` | With `scan.ocr` on: the master is OCR'd again every `qa.reocr_step` seconds (1 by default, plus its last frame), and no secret or personal datum may be readable in it. A blurred hit cannot be read, so a readable one is text the scan's samples missed or a blur that does not cover it. Hits the scan reported under `scan.on_hit = "warn"` are allowed. `info.privacy_reocr` lists when and which rule, masked. Without the OCR extra the gate fails: the master was not checked. |
| `static_stretch` | Only with `qa.max_static_s` above 0: no stretch of the edit longer than that without a picture event, the pattern interrupt that keeps a long talk watched: an overlay starting or ending (B-roll, card, graphic or callout, chapter label, a layout change to or from the face or camera) or a camera move starting that is not the slow flow (punch-in, push-in, cut cover, reframe). Plain cuts and flow moves do not count. Time on a screen recording never counts as too still: it is meant to be. `info.static_stretch.stretches` lists each stretch over the limit with its times. More events: `broll.max_per_min`, `moves.max_per_min`, `graphics.callouts`. |
| `captions` | Caption lint notes stay at or below max(2, one per 20 cues). |
| `caption_alignment` | Checks burned running cues and the ASS for extra rows in one-line mode. With spoken highlighting, each word must have a matching colour event whose start and end are within 80 ms of alignment; after a pause the start may come up to 0.25 s earlier, with the sound of the word. In a caption that keeps the plain colour (`highlight = "plain"` in `captions.json`) the word is looked for in the text colour, and a highlight there fails. |
| `requested_cards` | Rejects graphics types, source cards, chapter labels and emphasis cards the edit did not request. |
| `caption_timing` | Every cue in `captions.json` lasts `captions.min_duration`..`max_duration` (shorter only when the captions stage flagged it `short`, and never under 0.25 s except the one cue of an edit shorter than that), starts at least `captions.min_gap_frames` frames after the previous one, at most `captions.max_late` after its first word and before the edit's runtime, and reads at most `captions.max_cps` unless flagged `fast` (the speech outruns the limit). Flagged cues are listed under `info.caption_fast`, `caption_late` and `caption_short`; `info.caption_fast_share` is the share of fast cues and `caption_fast_count` their number (informational); fast cues also get a plain-language warning in `notices`, never a failure. `info.caption_rows` lists cues wrapped past `captions.lines` + 1 rows (`t0`, row count), with a `caption_rows` notice. |
| `caption_sentences` | No running caption cue runs from one sentence into the next: no full stop followed by more words in the same cue, and no sentence start mid-cue (a capitalised opener such as "And" or "The" the recogniser left without a full stop, never a name or "I"; or a sentence start of `work/sentences.json`). A repeat before the opener ("and And") and a start within a flash of the cue's first word (a forced merge) are allowed; a cue whose text an override changed is skipped. `info.caption_sentences` lists the crossing cues. |
| `caption_picture` | With strict word sync (`max_late = 0`), picture crossings are informational. With a positive allowance, no caption cue shows a flash (under 0.25 s) over a picture it does not belong to: a B-roll span's start or end (`work/broll.json`, at the middle of its crossfade) a few frames after a cue starts or before it ends. The captions stage moves such cue edges onto the change when the cue stays within `captions.max_late` of its first word. `info.caption_picture` lists every cue a picture change splits, with the shorter part (`sliver`). |
| `caption_broll_text` | No caption cue covers text inside the B-roll under it (a year counter, axis values, a legend), as the captions stage read it with OCR (`placement.text_probe`, `placement.cues[].text_overlap`), unless the stage recorded that no clear baseline existed (a placement warning). Skipped when no OCR engine was installed (`info.caption_broll_text.probe` = `"none"`). |
| `captions_render` | Every emphasis cue's hold frame meets `qa.caption_min_contrast`; when RapidOCR or pytesseract is installed, OCR of the recorded card region must equal the normalized intended text. OCR alone is skipped with an info reason when the extra is absent. |
| `captions_no_fillers` | Only for confirmed English with `cut.fillers = "remove"`: no filler sound (uh, um, er, plus `cut.filler_words`; case and punctuation ignored) in the final caption words (`work/words_out.json`). A filler the cut had to keep is left out of the captions (`caption_dropped_words`), and so is one of a cut sentence in a kept lead or tail (`stray_words`), so one here is a miss. Words an `edits.json` `keep_trims` veto kept, or the approved storyboard shows, are allowed. `info.disfluency` lists what was found. |
| `edit_no_repeats` | Only for confirmed English with a word-level trim key set to `remove`: no phrase of three or more words said twice in a row ("we need to, we need to"), and, with `cut.false_starts` / `cut.repeats` on, no false start or repeated phrase the cut's own rules find (`rushes.trims.leftovers`), with the transcript's sentences read as the cut read them. Judged on the words that are heard, not on the captions, so `captions.clean_repeats` never hides a repeat. Words the approved storyboard shows are allowed. One the cut found and refused (`work/trims.json` `action: keep` with `why` `tight`, `min_trim`, `min_piece`, or `unaligned` where the aligner ran) is a notice with the reason (`info.disfluency.kept`), not a failure: no setting or second run changes it. One the cut never listed, or lists as cut, fails. |
| `edit_no_doubles` | Only for confirmed English with a word-level trim key set to `remove`: no doubled word ("so so these are"). Judged on the words that are heard. A warning while `cut.repeats` keeps them, a notice when the cut had no clean place for them (as above), else a failure. Words the approved storyboard shows are allowed. |
| `align_coverage` | Only when transcribe aligned the words (`work/transcribe.json` `timing: aligned`): at most `qa.max_align_spread` seconds of words placed in equal parts with no timing (`work/words.json` `placed: spread`; in a words.json from before `placed`, a run of three or more unaligned words of one length, end to end). A warning only when under `qa.min_align_coverage` of the words aligned (the rest keep the recogniser's times; word-level trims there stay in, `why: unaligned`). `info.alignment` holds `coverage`, `unaligned_s` and `spread_s`. |
| `master_speech` | The finished video is heard again ([how](#heard-again)). Fails on a word cut off at a cut, a word whose sound is gone, words said twice that the transcript has once, and words that were taken out but still sound. Each place is one plain line with its time (`info.master_speech.lines`, `found`) and gets a picture of both sides (`out/qa_joins/`). A cut that can be moved is moved and the video is checked once more; the notice then says what was done. With `qa.listen` on and a speech engine; without the recording's own voice track the recogniser is the only witness and the older comparison word by word applies (`qa.retranscribe`). |
| `sound_in_place` | Measured from the sound alone, piece by piece: it runs at most `qa.max_word_shift_frames` late or early against the picture (`info.master_speech.slipped`). `audio_offset` compares only the start. |
| `master_speech_timing` | With `master_speech`, a warning: a caption that says something else than the voice, or a voice whose words the transcript and so the captions do not have (`info.master_speech.caption_mismatch`). A name spelled differently is not reported. |
| `words_audible` | A warning. Only with `qa.retranscribe` on, and music or effects in the mix: each word they hide is named, with its time and the sound over it (`info.words_audible.hidden`). A word missing from the master's transcript is read again on its own (1.5 s of sound on each side), in the master and in the finished voice without music and effects (`work/voice_bus.wav`); it counts as hidden only when the master still lacks it and the voice alone says it. At most 12 such places are read again; a notice says from when on the rest was not checked. |
| `starts_soon` | A warning when nobody speaks and nothing moves within one second of the first frame (2 % of the picture changing within 0.2 s counts as moving). |
| `graphics_on_word` | A warning when a rendered stat, quote, link or phrase card enters more than 0.5 s before its word: the number its title shows when that number is said within 5 s, else the phrase or sentence it is tied to. Titles, chapters, name labels and end cards belong to no word. A time set in `edits.json` is not judged. |
| `end_screen_captions` | A warning, only with `graphics.end_screen` on: a burned caption lies under the video or the subscribe button while the end screen shows (as drawn, else over the last `hold` seconds, 5 to 20). |
| `lint` | No hard match from `lint.banned` in the caption text. Soft matches (`lint.soft`) are reported only. |
| `matte_stability` | Only when the matte stage matted pieces: each piece's matte flickers at most `qa.matte_stability` (share of pixels crossing alpha 0.5 per frame, static-camera frames). |
| `matte_dropout` | Only when the matte stage matted pieces: no part of the subject disappears from the matte for a few frames while the camera still shows it (every frame is checked). |
| `matte_empty` | Only when the matte stage matted pieces: the subject covers at least `qa.matte_min_area` of the frame where the face track has a face. |
| `matte_refine_area` | Only when the matte stage refined pieces (`matte.refine`): the refinement lost at most 1 % of the coarse matte's subject inside its box (pixels that were at least 0.5 and fell below it, plus alpha lowered where the coarse matte was above 0.9). |
| `matte_refine_blocks` | Only when pieces were refined: the refinement added no block structure (blockiness, the gradient energy on 2/4/8/16 px tile borders against inside the tiles in the soft band, at most 1.5 over the coarse matte's own). |
| `matte_interior_dips` | Checks every stored frame: a quick bound on the largest possible dip first, then the full measurement where the frame could fail. Stored mattes must have no enclosed low-alpha contour or broad soft hole over 0.05 % of their measured interior. With the matching camera frame, the deepest half of a thick low-alpha component is excluded only when its chroma and brightness, or texture, differ from the surrounding solid subject. Where its alpha is below 0.5, a large difference in brightness alone is enough. This accepts a real opening even when its alpha stays above 0.5, while a thin contour or dark clothing fold remains a fault. For a gap opening or closing, an immediately adjacent frame of the same piece must show an opening below half alpha over most of the patch. Its camera pixels must differ from nearby solid material and match the current patch. Pixels that were solid in that neighbour still count as dips. Outside the twelve evenly spaced frames, a dip up to twice the limit must last two frames. During a hold, `frame` names the frame in the piece and `source_frame` names the frame that supplied the still. |
| `matte_strands` | Sampled stored mattes keep no visible low-alpha strand (alpha 0.05-0.5) more than 11 px at 1920 wide from the subject's core whose camera colour lies inside the range of the visible background around it (an alpha-weighted share of the frame above 0.02 %): the ghost outlines a fast gesture leaves. The finished matte already drops such strands (`rushes.picture.strands`); the gate catches an engine or change that brings them back. |
| `camoverlay_interior_alpha` | The same enclosed-dip measurement on final cut-out camera clips, after overlay rendering. Premultiplied colour is divided by its alpha first, so a hole is compared by its own colour. |
| `skin_change_mean` | Only when the skin stage retouched pieces: mean change inside skin at most 1.0/255 per piece (the limit is stated at the default strength and scaled by strength / 0.3 above it). |
| `skin_mask_softness` | Only when skin ran: the narrowest sampled 10--90 % mask edge is at least 1 % of face width. |
| `skin_texture_kept` | Only when skin ran: high-frequency luma energy remains at least 85 % of the source and the face-scaled, locally averaged difference-map gradient stays below 0.6/255 per pixel. |
| `skin_texture` | Compatibility name for the high-frequency luma-energy check. |
| `skin_shimmer` | Only when skin ran: mean frame-to-frame change of the retouch layer in skin at most 0.25/255 at every strength, measured motion-compensated (the previous frame's layer warped by a landmark affine fit; the fixed-position number is reported as `shimmer_static`, not gated). |
| `skin_outside` | Only when skin ran: the written piece, decoded, is byte-identical to the source decode outside the mask grown by 1 px (whole chroma cells); not compared (null) with a lossy mezzanine codec. |
| `bokeh_halo` | Only when the bokeh stage blurred pieces: the composite's halo score (normalised luminance step across the alpha edge band, `picture.halo`) at most 0.05 above the source's on the same alpha. |
| `bokeh_plate_flicker` | Only when bokeh ran: the blurred background's mean frame difference on static-camera frames no higher than the source background's (+0.05/255). |
| `bokeh_halo_p90` | Only when bokeh ran: the 90th percentile of the per-pixel halo deviation at most 0.10 above the source's. |
| `bokeh_band_range` | Only when bokeh ran: on every frame, at most 1e-4 of the soft band's pixels (0.02 <= alpha < 1) outside the local range of subject and blurred-background luma by more than 0.05 plus one stored luma code of rounding uncertainty, or clipped. Grain that is clipped in black on black, or white on white, cannot be seen and is not counted. |
| `caption_band` | Only when captions are burned with `captions.place = "band"` (the default): every cue's baseline in `captions.json` is the reserved band's, within 2 px at 1080p (scaled with the master height), and no floating overlay enters the band while a caption is on screen. A bottom-anchored camera cut-out is checked against the actual cue box instead of the whole theoretical band. Cues the captions stage raised clear of text or drawing inside the B-roll (`lifted = "broll_text"` or `"broll_data"`, at most 20 % of the frame higher, or `slot = "top"`, in the top third; `caption_broll_text`) are not drift: they are listed in `lifted` and their actual boxes are checked for overlays too. `info.caption_band` holds the band, baseline, tolerance, drifting cues, lifted cues and intrusions. |
| `captions_clear_of_faces` | Only for burned captions with placement boxes and a face track: the share of the captions' time over a face. A caption is over a face when it shares at least 20 % of the smaller of the two boxes, counted from the forehead to the mouth (a caption on the chin is normal in an upright close-up). Over 10 % warns, over 60 % fails; with `captions.over_faces` it only warns. The limits come from delivered videos: captions in their usual place measure 0-3 % in landscape and up to 30 % in the tightest upright close-ups, captions across a forehead or the eyes 70-100 %. Faces inside B-roll clips and any face but the largest are not measured here (when the captions stage moves a caption over a clip, it keeps it clear of the faces there if a face finder is installed, see [captions](captions.md)). `info.captions_clear_of_faces` lists the share and the times (`over`). |
| `caption_legibility` | Only for burned running captions with placement boxes: at each cue's middle (over a B-roll span also near its start and end) the picture under the cue's box, without the captions (the B-roll clip while one shows, else the main rush), is darkened by the scrim the cue was given (`captions.scrim`) and measured. A crisp outline of at least one pixel counts toward contrast. A cue fails when the background is busy (strong-edge share above `captions.scrim_busy`) and its brightest detail is within `qa.caption_legible_contrast` (3.0) of the text colour: white glyphs on a white year counter or axis. The words painted in another colour (the highlight, marked words) are measured with their own, and fail too where a word-sized part of the picture under the cue has nearly that colour and the plain text colour would read clearly better: a gold word on yellow, whatever its outline, but not on cream. `info.caption_legibility` lists the failing cues with `busy`, `contrast` and `scrim`, and for a painted word `word_colour` and `close` (the share of the picture under it in its colour). |
| `large_type` | For [large spoken words](spoken-type.md), every settled word must keep 4.5:1 contrast against the ground around its letters on every frame, at full size and at 360 pixels wide. The check includes zooms and leaves out fades. It measures a brief word on its clearest frame. At phone width the smallest font must be at least 10 pixels. The check looks for faces and hands behind the letters whenever the picture near them changes and at least six times a second. One clear overlap counts. For an isolated face it checks the neighbouring frames. Even a slight overlap fails if another frame confirms the face or neither neighbour can be checked. `info.large_type` lists overlaps with faces, hands and text in the footage. It also gives the word, frame and picture width with the lowest contrast. `faces_seen` and `hands_seen` are null when their detectors are unavailable. Rushes tries one repair for the blocks in `refused`. It moves edited words where possible and leaves the rest to the captions. |
| `overlay_captions` | Only when overlays are registered and captions are burned: no caption cue box (`captions.json` placement) overlaps an overlay while both are on screen. Camera cut-outs use their visible `content` crop rather than transparent shadow room. |
| `overlay_overlap` | Only with overlays: no two overlay boxes (camera picture-in-picture, graphics) overlap while both are on screen. A full-frame overlay is exempt from the overlay gates. |
| `overlay_text_size` | Only with text overlays (graphics cards, the chapter strip): each one's smallest text (`text_px`, font size in output pixels; a card without the record is measured from its template) is at least `qa.min_text_px` (30, the lower third's second line) x height / 1080. A text overlay whose size cannot be measured fails. `info.overlay_text` lists the floor, the small and the unmeasured overlays. |
| `broll_overlays_fade` | Only when an overlay is tied to a fading B-roll shot (it names it in `broll`, or shows for exactly its span, as the camera card over a `screen+cam` span): on every output frame of the shot's fade in or out the overlay is either not shown or at the shot's own opacity (within 0.02; a camera card must not show at all), from the plan (alpha fades and the clip's own `pop`). `info.broll_overlay_fades` names the overlay, the shot, the worst difference and when. |
| `card_reading_time` | Only with graphics cards: each card in `work/graphics.json` stays up for its characters (title, subtitle, label, address) at 17 a second (`captions.max_cps` when that is lower) plus `qa.card_reading_margin_s` (0.3 s). A warning; with `qa.end_card_must_read = true` an end card that is too short fails. `info.card_reading_time` lists the short cards with their seconds and the seconds they need. |
| `end_card_clear_of_speech` | Only with an end card: it starts at least 120 ms after the last word and no word plays under it. A warning only with `qa.end_card_over_speech = true`. `info.end_card_clear_of_speech` lists the words under it. |
| `end_card_music` | Only with an end card and a music bed playing at the end of the edit (`work/audio.json`): the card's first half sits within 30 dB of the speech's median level (the bed carries under it, not room air) and its last 50 ms sit at least 15 dB under that (the bed faded out, it did not stop). `info.end_card_music` has the levels. |
| `broll_seams_clear_of_words` | No matched B-roll seam (`transitions.style = "material"`) starts its way in or finishes its way out inside a spoken word (edit time); the seam is picture only and the audio cut is never moved. |
| `broll_seams_caption_contrast` | Each burned caption box on every matched B-roll frame meets `qa.caption_min_contrast` on the master. |
| `sfx_family` | With `sound.sfx_family`: the sounds follow their rules on the finished mix: one sound for each kind of moment, loudness by weight (within 2 dB, under words up to 4 dB softer), a gap of 8 to 12 dB between each small layout sweep and each main reveal, on their frame, lists that rise, repeats that vary, quiet before an important sound (with the room still there) and after the main message, at least 12 dB below the voice alone for every word it meets, nothing on the beginning of a stressed word, the same in mono. `info.sfx_family` has the numbers of every sound: frames from its picture, dB under the voice, under the words and over what plays with it. `nothing_to_measure` lists the rules this edit has nothing for. |
| `sfx_clear_of_speech` | No placed sound effect (`work/sfx.json`, each with its `span`) overlaps a word; the sfx stage moves a sound into a nearby pause or leaves it out. A sound of a family that lies under words is counted (`under_words`) and measured by `sfx_family`. |
| `end_card_face_clear` | When a face overlaps the closing text band, the rendered clip must be at least 85% opaque throughout that band at the midpoint. |
| `end_card_full_frame` | Only with an end card configured (`graphics.end_card`): it was drawn (a review veto aside), covers the whole frame, and shows its configured title and subtitle (the credit) in full. `info.end_card` says what is wrong. |
| `overlay_safe` | Every overlay's visible part (its registered `content`, else its whole box) keeps `qa.overlay_margin` of the frame clear on each side. On a vertical master it also clears the platform controls at the top, right and bottom. A camera card's shadow may reach the frame edge. A `cutout` camera stands on the frame bottom in every format, so its bottom keeps no margin. |
| `cutout_bottom_edge` | Only with cut-out camera overlays: every cut-out's visible crop reaches the bottom of its registered frame box. `info.cutout_bottom_edge.floating` names any overlay that was lifted and would leave a flat horizontal body cut. |
| `cutout_edge_steps` | Only with cut-out camera overlays: on every drawn frame, the cut-out's edge adds at most 0.1 % hard alpha steps to its matte, or fewer than 8 in all, judged frame by frame (neighbouring soft-edge samples, alpha 0.02-0.98, jumping more than 0.25 and at least 0.1 more than 2.7 times the matte's own jump, the steepest the cut-out's smooth edge raise makes any part of an edge, so a crisp edge raised in proportion is no step; `rushes.picture.alpha_health.added_edge_steps`). `info.cutout_edge_steps` names the worst overlay and its frame measure. |
| `moves_smooth` | Only when the moves stage placed moves: per move the sampled scale and crop centre are monotonic and the largest second difference is at most half the largest first difference (no stepped, zoompan-like path); a camera move changes scale and centre by at most 0.005 per frame. The planner applies the same rule, so a planned move cannot fail it. |
| `moves_softness` | Only with moves: the effective upscale (scale / source headroom) at most `moves.max_upscale`. |
| `moves_jump_cuts` | Only with moves: every jump cut without an exemption changes the framing by at least 4% or has its dissolve record. |
| `moves_soft_pose` | Only with moves: no dissolve (soft or morph cut) over a pose that differs (the largest move of any face-box edge across the cut within 8 px at 1080p, recorded as `pose_px`; a dissolve with no measurement fails too), so a dissolve never shows two faces; and no dissolve between two views of the speaker whose hands, arms or body are in two places in the frames it mixes, measured in the recording again (`info.moves.blended_hands`; frames that cannot be read give a notice). The planner leaves such a cut as a clean hard cut, or shows a clearly closer picture after it. `info.moves.mixed_pose_dissolves` lists failures. |
| `moves_cut_step` | Only with moves: the instant scale step at every cut (frame before against first frame after) at most 0.07, so no hard punch jolts. The planner's hard punches step at most 0.06 (1.06x) and get a short soft dissolve; the old instant 1.10x punch fails. A close-up the plan marks (`moves.close_up`) and a closer picture that hides moving hands may step further, by at least `moves.min_cut_step`. Screen cuts, screen-reframe frames and cuts hidden under B-roll are not measured; `info.moves.max_cut_step` and `jarring_cuts` say where. |
| `bokeh_subject` | Only when bokeh ran: no stored sample of an alpha-1 pixel differs from the base in the delivered piece (outside the face-sharpen ellipse when that is on); skipped for a ProRes mezzanine. |
| `subject_step` | Checks cuts within one known camera setup after correction. The limit is `qa.max_subject_step` (18 luma levels by default). With exposure off, violations warn. Under `auto`, a residual step at the correction cap also warns. An uncapped violation can still fail. `info.subject_step` gives the worst failing cut or, if none fails, the largest measured step. |
| `subject_exposure` | Warn-only when the delivered master's camera subject remains low while its scene still has unused highlight range. `info.subject_exposure` records subject p75, scene p95/p99, sample count and the reason. A dark subject alone never fails this test. |
| `audio_offset` | The delivered words are within half a frame of the same words in the cut recording, or within `qa.av_sync_ms` if that is smaller. |
| `crest` | With the voice chain: the voice keeps at least `qa.min_crest` between its peaks and its average. |
| `limiter` | With the voice chain: the master limiter takes more than 0.5 dB off for less than `qa.max_limiter_share` of the time. |
| `pause_floor` | With the voice chain: the room tone between the words is at or under `qa.max_pause_floor`. A warning by default. |
| `harshness` | The finished voice is at most `qa.max_harshness` brighter than its source ([audio](audio.md#gates)). Up to 2 dB over that gives a warning if there are timed words, each lasts more than 0.06 s and together they last less than 1 s. |
| `lowmid` | The finished voice's 150-400 Hz share is within `qa.max_lowmid` of its source's. |
| `boom` | The finished voice's share under 150 Hz is at most `qa.max_boom`, or at most 1 dB over its source's. |
| `sound_licence` | Only with music, ambience or effects: every one has a licence that allows publishing ([soundscape](soundscape.md#assets-and-licences-content-id-safety)). `info.sound_licence` names the refused ones. |
| `sfx_speech_band` | Only when the sfx stage recorded peak frames (moments, laughter, or a denser `sound.sfx_density`): during a word near a sound, the change between 300 and 3400 Hz stays at least 12 dB under the mix without effects. |
| `sting_clear_of_speech` | Only with an intro inside the edit: it starts more than 120 ms after the last word, or the sound before it is already quiet. |
| `insert_start_jump` | A warning, only with an intro inside the edit: its first frame changes more than twice as much as the frames around it. |
| `frozen_under_speech` | No camera picture repeats one frame for longer than `qa.max_freeze_speech_s` (0.5 s) under spoken words. B-roll and the end card do not count. |
| `tail_continuity` | The last second keeps one look (above). |
| `shot_rhythm` | A warning: four pieces in a row of nearly one length, little variation in length over four or more pieces, or a last shot under 3 s. |
| `screen_readable` | Only with a screen recording: the median text height in up to 7 sampled frames is at least 1.2 % of the frame height. A warning by default. |
| `no_os_chrome` | Only with a screen recording: no browser bar, window title bar or taskbar shows in those frames, unless the crop kept it on purpose. |
| `broll_no_bars` | Only with B-roll: no shot shows black bars, unless `broll.fit = "contain"`. |
| `broll_not_static` | Only with B-roll: no still picture without a push-in stays longer than `broll.max_static_s`. |
| `broll_no_flash` | Only with B-roll: no single odd frame inside a shot, and no return to the speaker under 1 s between two shots. |
| `broll_min_on_screen` | Only with B-roll: every insert stays for at least `broll.min_on_screen_s`, or its own longer minimum. |
| `broll_readable` | Only with a chart, map or other data visual: it is fully visible for its reading time. |
| `broll_focus_legible` | Only with a focus box on a screen insert: the box is at least `broll.focus_min_phone_px` wide on a 390 px phone. |
| `broll_seams` | Only with matched seams: each lasts 6 to 30 frames and leaves its shot a fully visible middle. |
| `card_broll_text` | Only when text was read in a B-roll clip: no floating card covers it. |
| `credit_shown` | Only with credited footage: the credit line shows whenever that footage does. |
| `picture_sources` | Only with footage of a public library: each shown picture still has the source that came with it, so its terms are known. |
| `phrase_cards` | Only with `graphics.phrase_cards`: at most five words and one accent word, inside the title-safe area, clear of the face and the caption band. |
| `end_screen_clear` | Only with `graphics.end_screen`: 5 to 20 s long, with the areas for the YouTube elements free of text and of the speaker's face. |
| `final_picture_settled` | Only when a graphic reaches the end: the video does not end in the middle of its animation. |
| `overlays_not_blank` | Only with graphics: no card is an empty box at its start, middle or end. |
| `overlay_geometry_stable` | Only with a camera card and `camoverlay.consistent`: one size, and every change of place is an eased move. |
| `overlay_alpha_stable` | Only with cut-out camera cards: the outline does not flicker and no part of the person drops out. |
| `camoverlay_fragments` | Only with cut-out camera cards: stray pieces of the background are at most 0.5 % of the picture. |
| `moves_region_resolution` | Only with region punch-ins: at least 720 lines of the source stay in the crop. |
| `first_choice` | A tool that could run did its job, and the language model's jobs had their editing skills (above). |
| `expect_features` | A warning: a name in `qa.expect_features` was not used (below). |

### Heard again

A speech recogniser alone cries wolf: it skips words, invents words in a pause, guesses a missing word from its sentence
and gives times that are off by half a second. So a fault needs two witnesses (`rushes.listen`).

1. **The sound** (always, about half a second for a 30 s video). The levels of the recording along the cut list say how
   the finished video must sound. Marked is a cut with a sounding voice on both sides, a voice without a planned word, a
   word whose sound is gone, a caption with other words than the plan, and a piece whose sound runs late or early.
2. **The recogniser** reads only the marked places, about 2 s to each side, all in one go. What it misses there it is
   asked about again: the same word in the uncut recording (it must understand it there), and a lost word or a voice
   without a word on its own, without the neighbours it could guess from.

Only what both agree on is reported. A clean edit has no marked place, so no speech model is loaded at all. The model is the
one of `transcribe.engine` and `transcribe.model`; when it is not on this computer yet, it is not downloaded for this
check and only the sound is measured (`info.master_speech.state`: `clear`, `read` or `skipped`).

**Repair.** A cut through a word moves to the end (or start) of the voice, at most 0.6 s and never over a word that was taken
out; there it goes to the quietest moment between the two. Words said twice or left in are taken out. The cut's own rules
must accept the change, nothing that must not play comes back, and the video is made and checked once more
(`work/edl.json` `moved_cuts`). With `review.signoff` nothing is changed; the check names the place. A lost word, sound
out of place and captions are only reported.

Measured on the public sample and three public-domain NASA interviews (52 to 100 s each, small.en on a CPU), each cut by
Rushes and then broken on purpose, 16 times per kind. "Repair" counts the found ones for which a new cut was worked out:

| Broken on purpose | Made | Found | Missed | Repair |
|---|---|---|---|---|
| 35 to 65 % of a word cut off at its end | 16 | 13 | 3 | 13 |
| 35 to 65 % of a word cut off at its start | 16 | 12 | 4 | 12 |
| A sentence in the recording twice, in the transcript once | 16 | 16 | 0 | 16 |
| One to four removed words left in | 16 | 16 | 0 | 15 |
| A word made silent | 16 | 13 | 3 | reported only |
| Two words of a caption replaced | 16 | 15 | 1 | reported only |
| Sound 150 or 300 ms late or early from a cut on | 16 | 16 | 0 | reported only |

False alarms: none in 25 unbroken edits (105 pieces, 18 minutes), and none away from the fault in the broken ones. Two
places reported in unbroken edits were real: a cut 27 ms inside "that's" (then repaired), and "look back at our planet"
transcribed as "It's a planet". Missed words are mostly ones the recogniser still understands, so it does not agree.

With a transcript whose words are not aligned on the sound (`transcribe.align`, or a subtitle file), a sentence said twice
is not found (0 of 4) and 20 of 28 faults were. A word of up to three letters is never called cut off: recognisers drop
"and" and "the" at random.

Time added: 0.2 to 0.5 s when nothing is marked (0.7 s of measuring for an hour of video), 3 to 5 s when places are read,
up to 18 s when words have to be read again on their own. No GPU needed.

How often the four practice warnings above (`rushes.practice`) were wrong, measured on finished runs before any of them may
fail a run (they never do today):

| Warning | Measured on | Reported | Wrong |
|---|---|---|---|
| `starts_soon` | 13 runs with speech | 0 | 0. None had a dead opening, so what it misses was not measured. |
| `graphics_on_word` | 14 cards in 4 runs | 1 | 0: the card showed its number 2.9 s before it was said. |
| `end_screen_captions` | 6 runs, checked as if an end screen had been asked for | 0 | 0 |
| `words_audible` | 635 words in 6 runs with music | 1 | 1. With a single reading of the master it would have been 57. |

As a control for `words_audible`, 21 words in 7 runs were buried under noise 20 dB over the voice: 16 were named. A
recogniser can guess a buried word from its sentence, so a pass is no proof that a listener hears every word.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| ffmpeg-quality-metrics and VMAF | MIT; BSD-2-Clause-Patent | qa calls ffmpeg's libvmaf filter directly when present. Debian's ffmpeg has no libvmaf filter, so a different build is needed. |
| pyloudnorm | MIT | Loudness measurement alternative. |
| MediaPipe face landmarker | Apache-2.0 | `rushes models fetch face-landmarker`; supplies the deterministic `jawOpen` signal. Missing weights skip the gate. |

## Profile keys it reads

`[qa]`, `[captions]`, `[graphics]`, `[scan]` and, among others, `audio.target_lufs`, `audio.chain`, `render.width`, `render.height`, `captions.max_chars`, `captions.min_duration`, `captions.max_duration`, `captions.max_cps`, `captions.min_gap_frames`, `captions.max_late`, `lint`, `platforms`, `cut.fillers`, `cut.repeats`, `cut.false_starts`, `cut.filler_words`, `cut.max_false_start_words`, `cut.max_restart_words`, `transcribe.language`.

The main ones; every key is in the [taste settings](../profile-reference.md).

| Key | Default | Meaning |
|---|---|---|
| `qa.loudness_tolerance` | `1.0` | Allowed distance from the target, in LU. |
| `qa.max_true_peak` | `"platform"` | True-peak limit in dBTP; `platform` = the first platform's (youtube: -1.0). |
| `qa.max_black` | `0.5` | Longest allowed black run, seconds. |
| `qa.max_freeze` | `0.0` | Longest allowed frozen run, seconds; 0 does not check. |
| `qa.av_sync_ms` | `100.0` | Maximum audio and video duration difference. |
| `qa.max_pause` | `1.2` | Longest pause between words in the master that the edit did not plan. |
| `qa.tail_max_jump` | `3.0` | tail_continuity: largest unexplained mean-luma step between two frames of the last second (chroma: half). |
| `broll.max_static_s` | `3.0` | broll_not_static: longest a still B-roll picture without a push-in may stay on screen. |
| `qa.caption_min_contrast` | `4.5` | Minimum measured emphasis-card text/plate contrast. |
| `qa.caption_legible_contrast` | `3.0` | `caption_legibility`: minimum text contrast against the brightest detail under a busy cue, after its scrim. |
| `qa.contact_sheet` | `true` | Write `out/contact.jpg`. |
| `qa.warn_only` | `["pause_floor", "screen_readable"]` | Gate names that warn instead of failing. A list you set replaces this one. |
| `qa.expect_features` | `[]` | Features this video type should use (see "Features used" below); a missing one is a warning, never a failure. |
| `qa.matte_stability` | `0.010` | matte_stability limit. |
| `qa.matte_min_area` | `0.02` | matte_empty limit. |
| `qa.overlay_margin` | `0.02` | overlay_safe: share of the frame each overlay keeps clear on every side. |
| `qa.min_vmaf` | `90.0` | VMAF level under which `info.vmaf.below_threshold` is set (only with libvmaf; informational). |
| `qa.min_align_coverage` | `0.9` | Share of words that must align on the audio, else `align_coverage` warns. |
| `qa.max_align_spread` | `1.0` | Seconds of words spread evenly (no timing) above which `align_coverage` fails. |
| `qa.max_static_s` | `0.0` | Longest stretch (s) with no picture event before `static_stretch` fails; 0 = off. A creator edit keeps it near 20. |
| `qa.listen` | `true` | Hear the finished video again where the sound does not fit the plan (`master_speech`, `master_speech_timing`, `sound_in_place`). |
| `qa.retranscribe` | `false` | Read the whole finished video, not only those places, and check that music and effects hide no word (`words_audible`). Costs one recogniser pass over the master. |
| `qa.max_word_shift_frames` | `3.0` | Most frames the sound may run late or early against the picture before `sound_in_place` fails. |
| `lint.banned` | `[]` | Regexes that must never appear in public text. |
| `lint.soft` | marketing-words regex | Regexes reported but not failed. |

## Inputs and outputs

- Input: `out/master.mp4`, `work/edl.json`, `work/music.json`, `work/ingest.json`, `work/layout.json`, `work/scan.json`, `work/captions.json`, `work/words_out.json`, and
  `work/voice_bus.wav` for the informational voice measurements and tone gates.
- `out/qa.json`: `pass`, per-gate results, `failed`, `warned`, `notices`, and details (resolution, durations, loudness figures, informational voice LRA and per-30-second speech p90 spread, black runs, long pauses, caption lint notes, overlay collisions, VMAF or why it was not measured). `audio_offset` is measured after the intro when one is joined (`master.json` `intro_frames`); `info.audio_offset_ms.bumpers` then says the intro and outro audio themselves are not checked, and a master joined by a render that did not record `intro_frames` is not measured and gets a notice (`audio_offset: not checked (...)`).
- `out/qa.json` `engines`: one row per stage that ran and engine or external program it used: `stage`, `engine`, `family`, `backend` (for example `cpu`, `remote:cuda`, `encoder libx264`), `version`, `licence`, `isolation` (`inproc`, `subprocess`, `program`). Port engines (matte, face, depth, graphics) come from what `ctx.engines` recorded; external programs and ASR/cut engines get their licence from the component registry. Disabled stages list nothing.
- `out/qa.json` `plugins`: every out-of-process plugin engine used (opted in through `plugins.allow`) with its licence and terms.
- `out/contact.jpg`: contact sheet, one frame every few seconds.

`rushes publish` refuses to run unless `out/qa.json` says `pass`.

## Features used (`out/features.json`)

Every completed run that goes through qa writes `out/features.json` (`rushes.features/1`, module `rushes/features.py`) at its end, a cached re-run included: which tools fired and how often, read from the run's own artifacts, so it says what the video really got rather than what the taste asked for. The same artifacts always give the same file.

```json
{"schema": "rushes.features/1",
 "moves": {"push-in": 3, "punch-in": 2, "cut-cover": 1}, "dissolves": 1,
 "broll": {"inserts": 2, "footage": 1, "data": 1}, "cards": 1,
 "graphics": {"lower-third": 1, "chapter-card": 3, "end-card": 1}, "chapter_strip": 4,
 "layout": {"screen": 2, "appearances": 3}, "camoverlay": 2,
 "music": {"bed": "calm-pad", "where": ["body"]}, "ambience": "roomtone", "sfx": 4,
 "captions": {"mode": "running", "cues": 48, "emphasis": 0, "burned": true},
 "picture": {"matte": true, "skin": true, "bokeh": true, "grade": false, "denoise": false, "pip": false},
 "intro": true, "outro": false, "chapters": 4, "thumbnails": 3, "shorts": 1, "titles": 5,
 "expect": {"key": "qa.expect_features", "expected": ["broll", "moves.push-in"], "missing": []}}
```

Sources: `moves` and `dissolves` from `work/moves.json` (plus camera-card dissolves in `work/camoverlay.json`); `broll` from `work/broll.json` spans; `cards`, `graphics` (by cue kind), `layout` (screen spans and presenter appearances), `camoverlay` (clips) from their stage artifacts; `chapter_strip` from `work/overlays/chapterstrip.json`; `music` (the chosen track and the sections it plays under, or the `audio.music` file), `ambience` from `work/audio.json`; `sfx` from `work/sfx.json` events; `captions` from `work/captions.json` (emphasis = cues with an accent); `picture`: matte, skin and bokeh when the stage processed a piece, grade when `picture.lut` or `picture.eq` is set, denoise, pip; `intro` / `outro` from `out/master.json` (the held lead-in and tail pads do not count); `chapters` from `work/edl.json`; `thumbnails`, `shorts` and `titles` from their stages' records. A missing or unreadable artifact counts as unused.

`qa.expect_features` lists what a video type should use: a section (`"broll"`, `"music"`, `"sfx"`, `"intro"`) or a dotted path into one (`"moves.push-in"`, `"graphics.lower-third"`, `"picture.bokeh"`, `"captions.emphasis"`). A name counts as used when its value is a positive count, true, a name, or a section with anything used. For the features made before qa, qa adds the warn-only gate `expect_features` (always under `warned`, never `failed`), a `notices` line and a `notice` event (kind `warning`) per missing name, naming the feature and the key, and `info.features` (`expected`, `missing`, `after_qa`). Thumbnails, shorts and titles are made after qa, so the run's end checks them; every missing name, of either kind, is listed in `out/features.json` `expect.missing`. A cached re-run keeps qa's earlier result and rewrites `out/features.json`.

### Which tool did each job (`tools`)

The `tools` list in `out/features.json` covers transcription, word alignment, skin retouching, motion graphics,
sound effects, voice clean-up, background blur, generated B-roll and thumbnails. The simple audio chain also
reports loudness. Tool versions come from the records saved during processing. The master must carry the voice
mix directly or through the effects mix. Blurred shots must match the master’s processed pieces or a visible
full-frame camera overlay.

Each row names the first-choice tool (`best`), what ran (`used`), `status` (`best`, `fallback`, `off` in the taste, or `idle` when the job had nothing to do), `why`, and the `fix` that gives the job to the first choice. The run prints the rows at its end. When the first choice could run on this machine and something else did the job, the run also sends a `notice` event, so an installed tool is never left unused without a word. `rushes doctor` lists the same tools under `first-choice tools`.

## GPU and hardware

CPU only. The checks use ffmpeg analysis filters and NumPy.

## How to drive it

```
rushes run <take> --taste talking-head --only qa
rushes run <take> --taste talking-head --set qa.max_freeze=2 --only qa
rushes run <take> --taste talking-head --set 'qa.warn_only=["pause_floor", "screen_readable", "crest"]' --only qa
rushes run <take> --taste talking-head --set 'lint.banned=["\\bsecret project\\b"]' --only qa
```

A list for `warn_only` replaces the default one, so repeat the default names. Use it sparingly, and only for gates you have looked at and accepted.

## How to update the tool

Registry ids: `ffmpeg-detectors`, `pyloudnorm`, `vmaf-ffmpeg-quality-metrics` (roadmap), `caption-metadata-lint` (built into Rushes).

```
rushes deps check ffmpeg-detectors vmaf-ffmpeg-quality-metrics
rushes deps bump vmaf-ffmpeg-quality-metrics
```

## A clean start and end, before anything is made

The storyboard asks the same rule as `edges_clean` (`rushes.edges.unclean_words`) for every word of the recording. The
proposal starts on the first sentence and ends on the last one that pass; what lies outside is left out, unless that
is more than half of the video, all looks at the plan together, or something loud. A last sentence after which the recording simply stops is kept. A small first word ("So", also as
a sentence of its own: "So. Today we ...") stays when the next one follows it without a pause. When you move the start or the end to a place that does not pass, the
storyboard says why at once and names the nearest line that does.

- **Start:** the final check refuses such a start, also an approved one.
- **End:** the final check lets every approved ending pass. The note then says how the end will sound.
- **Not seen before the full edit:** a picture cut between the first sound of the first word and the word itself, mostly a few
  frames. The storyboard knows picture cuts only to 0.1 s, so only the final check can tell. Nor a start you put on the
  single last word of a sentence: the cut makes such a short piece longer, which can take in the end of the word before.

The recording stands in for the finished voice there, and only the sound near a word is looked at (at most 4 s). The notes belong to
the taste the storyboard was made with. A storyboard made before this version has none until it is made again.

## How sure `storyboard_match` is

A good video that is stopped is worse than a doubt that is shown, so a limit only fails a part where finished edits show a
clear gap. The numbers below come from ten finished edits of real footage: talks to camera, a screen tutorial, voice over
pictures with music, walks with noisy sound, highlights without speech, an upright one and one of eight minutes. "Right" is
the part of the recording that the edit list puts there; "wrong" is the same recording 0.5, 2 and 10 seconds beside it, the
same words said again, another part, another clip and another recording. Measure again with
`scripts/bench_storyboard_check.py RUN_FOLDER ...`; it reads finished runs and prints numbers only.

| Compared | Length | Right, lowest | Wrong, highest | Limit | Right ones under it |
|---|---|---|---|---|---|
| Sound, a second of words or more | under 1.5 s | 0.91 (1 pair) | 0.12 (2 pairs) | never fails | 0 |
| | 1.5 to 3 s | 0.84 (37) | 0.16 (233) | 0.35 | 0 |
| | over 3 s | 0.80 (105) | 0.11 (826) | 0.35 | 0 |
| Sound, fewer words or none | under 1.5 s | 0.86 (41) | 0.61 (332), one over the limit | never fails | 0 |
| | 1.5 s and more | 0.73 (38) | 0.19 (414) | never fails | 0 |
| Picture of a part, against another recording | under 1.5 s | 537 points (9) | 0 (9) | 6 | 0 |
| | 1.5 to 3 s | 32 (23) | 4 (23) | 6 | 0 |
| | over 3 s | 314 (56) | 4 (56) | 6 | 0 |
| Picture laid over the voice, against another clip | all | 58 (17) | 5 (62) | 6 | 0 |
| Card, distance from its drawing | all | 20 (23) | 13, two of 23 under the limit | 44 | 0 |
| Camera move, share of the planned growth | all | 0.97 (20) | 0.15 (61) | 0.4 | 0 |
| Captions, share of their box in their colours | all | 0.012 (68) | 0.20, 25 of 68 over the limit | never fails | 0 |

What cannot be told, and is said so:

- **Which moment of one shot is shown.** Half a second beside the right place the picture still matches in 78 of 88 parts.
  The sound tells them apart; a part without words is as sure as the edit list there.
- **Two parts at one place.** They share points as well (up to 722). The right part always shared the most, at the closest
  520 against 455, so another part is only named when it shares half as many points again. Of 88 parts swapped with their
  nearest likeness that names 79; the other 9 are "could not tell".
- **Short and silent parts.** Under 1.5 seconds, or with less than a second of words, the sound can confirm a part but
  not fail it.
- **Plain, dark or heavily changed pictures.** Fewer than 200 points of detail, or between 6 and 12 shared ones.
- **Captions.** Light words cannot be told from a bright picture, nor thin ones from none.
- **Camera moves under 3 %.** Where nothing moves, up to 0.9 % is measured.
- **Dissolves, spelling and music** are compared in the plan of the edit only.
