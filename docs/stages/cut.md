# cut

**Layer:** words

## What it does

Builds the edit decision list (EDL): the list of source time ranges that make up the video. It drops flagged sentences, tightens long pauses (never to maximum tightness: short pauses stay as spoken and a key point keeps its pause), gives the video a lead-in beat before the first word and a tail beat after the last, snaps every boundary to a frame, validates the result, places chapters on output time, and exports an editable timeline so a human can open the same cut in an editor.

With an intro clip and `intro.place = "after_hook"`, cut also chooses the hook boundary. A `work/salience.json` hook sentence wins when it is kept and ends by 20 seconds; otherwise the hook is the first one or two complete sentences whose end is at least 4 seconds and at most 20 seconds. The insertion frame is the first frame after the sentence's last word and may never fall inside a word. If no such sentence exists, the intro stays at the start and the EDL records why. The decision and its reason are stored in `edl.json` `intro`, exported as an intro clip in the editable timeline, and listed as a vetoable `intro:` review-pack decision.

With `cut.cold_open = "auto"` the edit opens on its strongest line from later in the take: one kept sentence, or two in a row, up to `cut.cold_open_max_s` (12 s). The line is copied, not moved, so it plays again in its place. The pick takes the highest salience (`work/salience.json`: rules, or the model's picks when `plan.llm` is on) among complete sentences that stand on their own: none that opens on "and" or "but", or on a pronoun with nothing before it to stand for. With nothing strong enough there is no cold open, and a warning says why. `cut.cold_open = "<words from the line>"` picks the line by hand, and `edits.json` `cold_open` (a sentence id, or `"off"`) wins over both. The copied pieces are at the head of `edl.json` `pieces` with `cold_open: true`; `edl.json` `cold_open` holds the line, the reason and where it ends, and `work/decisions.json` records it. The join after it is a section edge: an intro clip and the title card land there, and chapter 1 starts there. A published chapter list must start at 0:00, so a cold open of 10 s or more is listed as "Intro" and a shorter one belongs to chapter 1. Shorts, b-roll and links use the line in the body.

`cut.voice_lead_frames` lets the voice lead or trail a picture change (a J-cut or an L-cut; 0, the default, is off; -12 to 12). With 5, B-roll, a full-frame card and a layout switch start 5 frames after the words they belong to; with -5 they start 5 frames before the words in front of them end. Only the picture moves: the voice is still cut between words, and lip sync does not change. The change itself therefore falls inside the first (or last) word. It replaces `broll.lead_s` and `broll.join_guard_s` for those starts, and a start set in review wins over it. Cards drawn over the picture stay where they were. QA measures it in the master (`voice_lead`).

### J-cuts and L-cuts

At a straight cut the picture and the sound change on the same frame. With `cut.split_edits` they may lie a few frames apart,
which makes a cut feel less abrupt. It is off by default.

- **J-cut:** the sound of the next piece starts while the last picture still shows.
- **L-cut:** the next picture comes first and the sound of the last piece runs on under it.

| `cut.split_edits` | Between two views of the speaker | To another picture and back |
|---|---|---|
| `off` (default) | 0 | 0 |
| `subtle` | 4 frames | 6 frames |
| `strong` | 7 frames | 10 frames |

The frames are for 30 a second; another rate gets the same time. The cut looks at every join by itself (`src/rushes/split_edits.py`):

1. **Is it a good place?** From the speaker to another picture (the picture first, L), back to the speaker (the voice first, J), and
   where a new thought starts (J): a new chapter, or a sentence that does not lean on the one before it ("And ...", "It
   ..."). Inside a sentence, where the recording runs straight on, and beside a loud moment the cut stays straight.
2. **Is there room?** The offset lies in the pause at the join, clear of the words on both sides. It gets shorter where
   the pause is short; under 3 frames the cut stays straight.
3. **May the picture stay?** Between the picture's cut and the sound's cut one of the two pictures shows for longer. A face in it must have its
   mouth closed all that time, or the lips would not match. The picture never runs into another scene of the recording, damage, or
   something you hid: a sentence, a stretch or words you took out, or a box you drew. When one kind does not fit, the other is tried.

Only the picture's cut moves. Every word and every pause is heard exactly as without it, the captions stay on their words, and the
length does not change.

The mouth is measured in the recording with the face landmarker (`rushes models fetch --core`, extra `face`), only at the
joins that need it. Without it, or without the face engine in `analyze`, the cut stays straight and a warning says what is missing:
the extra, the model, or a system library the engine needs (`libGLESv2.so.2` and `libEGL.so.1`, on Debian and Ubuntu `apt install libgles2 libegl1`).

Every join is in `work/edl.json` `joins` with its kind, frames and reason, also the straight ones, and every one that could be split has an id (`split:...`).
To take one back, reject it in the review pack, or name it:

```
rushes run <take> --set cut.split_edits=subtle --set 'cut.straight_joins=["split:0123456789"]'
```

B-roll and the presenter's full-frame appearances are laid over the edit after the cut. With `cut.split_edits` the voice leads them by 6 or 10 frames, into the picture
and back out of it, as `cut.voice_lead_frames` does; where that key is set it wins there. The lead counts from where the voice
is heard, also where the transcript has the word earlier. Those leads have ids and reasons of their own
in the review pack. QA measures both (`join_sync` and `voice_lead`).

## Status

**Full** for the four engines: word-boundary cutting from the transcript, silence detection, auto-editor, and highlights (the best moments by picture and sound, to a set length). Speaker-driven multicam switching (cut to whoever is talking, for podcasts and interviews) is on the roadmap.

## Why this tool

The default `words` engine cuts on word boundaries from the transcript, so it never slices through a word and it can drop whole sentences. Every engine's result goes through the same validator: whole sentences only, no boundary inside a kept word, no pause left above `max_pause`, no stutter pieces, frame-accurate boundaries. A cut that fails validation stops the run and is written to `work/edl.json` under `reject`. The `silence`, `auto-editor`, `highlights` and `none` engines build their pieces without the transcript, so a sentence the scan dropped (`scan.on_hit = "cut"`) is cut out of their pieces as well, and no piece grows back into it.

| Engine | When to use it |
|---|---|
| `words` | Speech with a transcript (default). |
| `silence` | No transcript, or music-only footage. Uses ffmpeg `silencedetect`. |
| `auto-editor` | Audio analysis by auto-editor (Unlicense), read back from its timeline export. |
| `highlights` | Action footage, little or no speech (a workshop, a sports or space recording with radio talk), or a long take that must come down to a set length. Chooses `cut.target_s` seconds by picture and sound. |
| `none` | Keep everything. |

If `words` is selected but the transcript is empty, the stage switches to `silence` and logs it. When the silence
engine finds nothing louder than `cut.silence_db` (a quiet take with no words), it keeps the whole take with a review
warning instead of failing with an empty edit.

### The highlights engine

`cut.engine = "highlights"` makes an edit of `cut.target_s` seconds (default 60) from the best moments of the take, in
shots of `cut.shot_min_s` to `cut.shot_max_s` seconds (default 2 to 6) played in source order. It needs no transcript
(`src/rushes/highlights.py`). Every quarter second of the take gets a score from five signals, each ranked within the
take so a loud or busy take is judged against itself:

| Signal | From | Weight |
|---|---|---|
| picture | analyze's activity: the mean luma change per second (`work/analysis.json`) | 0.45 |
| loudness | the level of `work/voice.wav`: the sound of the action | 0.25 |
| onsets | how far the level rises over the second before: a hit, a spark, a start | 0.15 |
| speech | a sentence of the transcript covers it | 0.15 |
| view | how much there is to look at: clear colour, sharp detail, enough light (the measure thumbnails use) | 0.2 |

The weights are shares of their sum. A signal that does not vary over the take (no picture analysis, digital silence, no transcript) drops out and the
others share its weight. Shots are taken best first: the window with the highest mean score that stays inside one
picture scene (across a hard cut only to finish a sentence) and never starts or ends inside a spoken sentence (the shot grows to hold the
whole sentence, up to three times `cut.shot_max_s`, or leaves it out; longer sentences are used, whole, only when the
edit would otherwise stay under half the target). Each new shot keeps at least `cut.shot_max_s`
away from the shots already taken, so the edit covers the whole take, unless the best window next to one scores
clearly higher (0.1 on the 0-1 scale). Moments named in `cut.include` (the ignition, the finish line) are taken first
and count towards the target. A take no longer than the target plus one shortest shot is kept whole.

Four more rules look at the picture itself, on one small frame per quarter second:

- **A long recording is shown across its length.** A moment near a chosen shot loses up to 0.25 of score, less the
  further away it is, so an hour is not represented by its busiest five minutes. A part that is clearly better still gets
  several shots. The pull starts when the recording is 5 times as long as the edit and is full at 20 times; under 5
  times it does nothing.
- **A spoiled picture scores low however much it moves**: largely burnt out, black, out of focus or smeared against the
  rest of the take, or covered for a few seconds by something close to the lens (a hand, a cloth). So does a picture
  with almost nothing in it.
- **The same view is not used twice while others are left**, also when it comes back in another light.
- No shot runs across a dissolve of the recording.

Every shot says why it is in the edit, in plain words ("a lot of movement; a clear, colourful view"), as `reason` on its
piece in `work/edl.json` and in `work/decisions.json`. The reason is read from the shot as it is played, after its edges
moved to a beat or off a damaged picture.

When the take is several recordings joined by `ingest.clips`, the places where they meet are known from `ingest` and are
always hard cuts, whether or not the picture shows a change there: no shot runs from one recording into the next, not to
finish a sentence and not for a `cut.include` moment (which is cut at the join; a part under a second goes). A take that
is kept whole is cut there too. No shot is shorter than `cut.shot_min_s` while a scene has room for a longer one. A
montage whose own scenes are all shorter gives shots of at least a second, and only when it has none of those, whole
scenes. Damaged pictures and dropped sentences are chosen around, so no short remains of a shot are left beside them.

### Cuts on the beat

With music under a highlights edit (`sound.music` or `audio.music`), every cut lands on a beat of it, and so does the
end. This is `cut.on_beat`: `auto` (the default) does it when the track has a clear beat and the edit has no speech,
`always` does it with speech too, `off` never. Without music nothing changes. Edits cut on words are never changed.

1. The music is chosen before the cut is final, once, by the audio stage's own rule, for the whole edit. The choice is
   recorded in `work/music.json` and the audio stage plays that track from that place, so the two cannot disagree.
2. The beats are tracked one by one through the whole track (`src/rushes/audio/beats.py`), so a recording that drifts is
   followed, not laid on an even grid. A `bpm` in the licence file settles which pulse is the beat, and `beat0` which
   beat starts a bar, when a beat really is there. Without a `bpm` the tracker also tests whether the music is twice as
   fast as it first seems. Bars are taken to have four beats.
3. The music starts on the first beat of a bar in an energetic part of the track, not in its quiet opening.
   `sound.music_start` (seconds into the track) chooses the place yourself, moved to the nearest beat.
4. Each shot lasts a whole number of beats between `cut.shot_min_s` and `cut.shot_max_s`, keeps the best instant of its
   moment, and stays off joins, damaged pictures and the middle of sentences (`src/rushes/on_beat.py`). Cuts between
   different places prefer the first beat of a bar. The length is within one bar of `cut.target_s` when the recording
   has enough good moments; if not, a notice gives the length it has.
5. A cut is on the frame nearest to its beat, counted from the beat itself, so rounding never adds up.

When the edit follows an approved storyboard, the storyboard comes first: its moments and their order stay as approved,
and only the edges of the stretches without words move to a beat, by a quarter of a second per part at most (what
`storyboard_match` allows). A cut with no beat that near stays where it was approved; a notice says how many, and
`cuts_on_beat` judges the others.

Every cut is listed in plain words ("cut on the bar, 0:08") in `work/music.json` and `work/decisions.json`. A track with
no clear beat, or shot limits that hold no whole number of beats, gives a notice and the edit is cut as with `off`. So
does music made after the cut (`audio.music_generate`). The `cuts_on_beat` gate measures the finished file
([qa](qa.md)).

### Ends of the edit

Shots start and end mid-action, so the edit fades up from and down to black over `cut.edge_fade`. The shots and the
weights used are in `work/highlights.json`. Captions, moves, music and the rest of the pipeline work on the result as
on any other edit: a sentence inside a shot is kept whole and captioned.

```bash
rushes run <take> --profile vlog --set cut.engine=highlights --set cut.target_s=45 --set cut.shot_max_s=3
```

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| auto-editor | Unlicense | Used as an engine. |
| OpenTimelineIO | Apache-2.0 | Used for the timeline export when installed (otherwise a CMX3600 EDL is written). |
| Silero VAD | MIT | Possible future detector. Not used today. |
| pyannote.audio | MIT code; weights CC-BY-4.0, gated | Roadmap: speaker turns for multicam switching. |

## Profile keys it reads

`[cut]`, `plan.chapter_min_gap`, `plan.min_chapters`, `intro.place`, `render.intro`, `render.export_timeline`.

| Key | Default | Meaning |
|---|---|---|
| `cut.engine` | `"words"` | `words`, `silence`, `auto-editor`, `highlights` or `none`. |
| `cut.target_s` | `60` | `highlights` engine: the length of the edit (seconds). |
| `cut.shot_min_s` | `2.0` | `highlights` engine: the shortest shot (seconds). |
| `cut.shot_max_s` | `6.0` | `highlights` engine: the longest shot (seconds); a shot grows past it only to hold a whole sentence. |
| `cut.on_beat` | `"auto"` | `highlights` engine: `auto`, `always` or `off`; every cut on a beat of the music (see above). |
| `cut.include` | `[]` | `highlights` engine: moments that are always in the edit, `[[start, end], ...]` in seconds of the recording. |
| `cut.max_pause` | `0.9` | Pauses longer than this (seconds) are tightened (before 0.3.1: 0.75). When `pre_roll + post_roll` is more than this, they share it in proportion: a tightened pause never keeps more than the limit. A pause up to 0.15 s over the limit that still stays in the edit is a review warning with its place (up to 0.05 s: nothing); a longer one fails the cut. |
| `cut.loud_moments` | `true` | `words` engine: a wait in which something much louder than the voice happens stays in ([below](#loud-moments-without-words)). `false` closes it like any other wait. |
| `cut.loud_max_s` | `8.0` | The most kept of one such stretch (seconds), around where the sound rises. |
| `cut.split_edits` | `"off"` | J-cuts and L-cuts: `off`, `subtle` or `strong` (see [above](#j-cuts-and-l-cuts)). |
| `cut.straight_joins` | `[]` | Ids of joins that stay straight with `cut.split_edits`. |
| `cut.pre_roll` | `0.35` | Seconds kept before speech starts (breath) at internal cuts. |
| `cut.post_roll` | `0.45` | Seconds kept after speech ends (beat) at every cut (before: 0.32). A tightened pause keeps `pre_roll + post_roll` (0.8 s). |
| `cut.lead_in` | `0.25` | Quiet before the first word of the video: the lead-in beat. Measured from the voice's own onset on the envelope, never before the scene start. `0` starts on the first breath. |
| `cut.tail` | `0.7` | Quiet after the last word: the tail beat. Never into cut speech or voice the transcript has no words for, never past the source's end. |
| `cut.key_pause` | `1.1` | After a key point a pause up to this long stays whole. |
| `cut.key_post` | `0.65` | A longer pause after a key point is tightened to this much quiet after the word. |
| `cut.end_complete_within_s` | `15` | The edit never ends on an unfinished sentence when a finished one ended within this many seconds before it: it ends there, plus the tail beat, with the review warning "ending trimmed to the last complete sentence: the source ends mid-sentence" (`edits.json` `keep` overrides it; with none in reach nothing changes and `edges_clean` judges the end; when no ending in reach has a pause after it the text decides, but never for one less than 0.15 s before the recording's end while another is in reach). A sentence is unfinished when its last word is a function word (in, of, the, and, to, is ... even with a full stop; "that" counts as an ending with a full stop and a 0.4 s pause after it), when the recording stops within 0.5 s of it, when the pitch over its last word does not fall (statements; `edges.pitch_falls`, no verdict on unvoiced words), or when it has no terminal punctuation and no 0.4 s pause after it. `0` = off. |
| `cut.edge_fade` | `0.4` | Where the source has less room than `lead_in` or `tail`, the picture fades up from / down to black over this long instead (`edl.json` `fade_in_s`, `fade_out_s`); `0` = never. |
| `cut.min_piece` | `0.6` | Shortest kept piece (seconds). A shorter one grows into the pauses around it, and its neighbours give up as much, so no pause gets longer. It stays shorter only where removed speech, a picture cut or the words next to it leave no room. |
| `cut.fade_ms` | `30` | Audio fade at every cut, in ms. Applied by `audio`. |
| `cut.silence_db` | `-35.0` | `silence` and `auto-editor` engines: level (dBFS) below which audio counts as silence. |
| `cut.max_cuts_per_min` | `12.0` | Warn when there are more jump cuts per minute than this. Joins a word-level trim made are counted apart (`trims.json` `joins`, and the cut's log line), not here. |
| `cut.fillers` | `"keep"` | `remove`: cut filler sounds (uh, um, er; per language) inside kept sentences. `keep`: list them in `work/trims.json` only. `talking-head`, `short-vertical` and `screen-tutorial` set `remove` (with `cut.false_starts` and `cut.repeats`); `vlog` and the rest keep. |
| `cut.repeats` | `"keep"` | Immediate repeats ("the the", "we're, we're, we're"): `keep` or `remove`. |
| `cut.false_starts` | `"keep"` | An abandoned phrase restarted ("if you are, if you have"), or a word broken off ("New- uh, Washington"): `keep` or `remove`. |
| `cut.filler_words` | `[]` | Extra words that count as fillers for this speaker (the built-in lists hold sounds only). |
| `cut.max_false_start_words` | `5` | Longest abandoned run (words) that counts as a false start. |
| `cut.max_restart_words` | `8` | Longest abandoned run (words) that counts as a false start without a break, when the restart repeats its first words and its content. |
| `cut.min_trim` | `0.12` | A word-level removal shorter than this (s) stays. |
| `cut.min_gap` | `0.2` | Quiet (s) left at a word-level join when there is room, half on each side. |
| `plan.chapter_min_gap` | `10.0` | Chapters closer than this are dropped. |
| `plan.min_chapters` | `3` | Fewer chapters than this are dropped entirely, with a warning. |
| `render.export_timeline` | `true` | Also write an editable timeline next to the master. |
| `intro.place` | `"after_hook"` | `after_hook` inserts the intro after a complete 4-20 s hook; `start` explicitly keeps the head placement. |

## How the video begins and ends (PACE)

Pacing rules (findings 52 and 53): the video never starts the instant the speaker does, never cuts all the dead air, keeps a natural rhythm, and never ends in the middle of a sentence. The words engine does this from the voice's own envelope (`work/voice.wav`, 10 ms frames; "voiced" = the quiet floor + 6 dB), never from the recogniser's word times alone (`src/rushes/edges.py`):

- **Lead-in beat.** The first piece uses `cut.lead_in` before the voice's onset, subject to `qa.min_lead_s`. An explicit longer `cut.lead_in` is preserved. The onset is found by walking back from the first kept word along the envelope to the start of the voiced run, so a recogniser time that is 0.6 s late (or a number such as "2023", which the aligner now spells out: "twenty twenty three") cannot start the video inside the word. The start is never before the scene start `analyze` found (a black question card ends there) and never inside speech the cut removes. A piece whose first word lies in a later scene never starts before that scene either.
- **Tail beat.** The last piece ends `cut.tail` after the voice's last sound, held back by the source's end, by cut speech, by the next sentence the recogniser missed (`edges.next_voice`: voice that starts 0.4 s or more after a finished last word; the tail stops 0.07 s before it) and by the next scene start `analyze` found after the last word (`edges.scene_end`): a hard picture cut there is another shot, often another exposure or grade, and must not show for the last frames. When the scene cut shortens the beat (`scene_follows`), the render holds the last frame, silent, for the rest of it (`tail_pad_s`). No piece ends in the scene after the one its last word is in. `edl.json` records `lead_s`, `tail_s` and the facts under `edges` (`onset`, `scene_start`, `voice_end`, `last_word_t1`, `sentence_end`, `source_end_s`, `voice_follows`, `next_voice`). Where the source has less room than the beats, the EDL warns and the render fades the picture up or down (`fade_in_s`, `fade_out_s`, `cut.edge_fade`); the audio stage already fades the voice at both ends over the room tone or the music bookend.
- **A recording that stops mid-sentence.** A last sentence whose last word ends within 0.15 s of the source's end with the voice still 10 dB over the floor is a fragment, also when the recogniser puts that word's end after the end of the recording. It is dropped with an EDL warning (`dropped sentence N ... keep it with edits.json keep: [N]`); `keep` overrides it (`edges.override`). The mirror case is indeterminate and never dropped: voice already sounding at the source's first frame may be a whole first word or half of one, so the cut warns, records `edges.start_open`, and `edges_clean` fails until `edits.json` `keep` names that sentence (`edges.start_keep`); the held lead-in picture cannot prove a word whole. A sentence with no aligned word and no sound under it (at most 5 % of its frames over -60 dBFS: a recogniser's invention over a black card) is dropped as `no_voice`; one that is only quiet next to the floor is kept and listed as a review warning. A validator "partly kept" rejection drops a sentence only when there is no sound under it (repeated until nothing new fails); otherwise, or when `keep` names it, the run fails with the sentence and word. `transcribe` first splits such a run-on last sentence at its last pause of 0.5 s or more, so the complete thought before it is kept ("... longer time series.") and only the cut-off part goes.
- **No room for a breath between sentences.** At a join between two sentences the cut leaves up to 0.15 s of quiet (`cut.min_gap`, at most 0.15 s) between the first sentence's release and the next one's first word. Where removed speech (for example a filler whose sound fills the whole pause) or a scene cut leaves less, the breath shrinks to what fits instead of failing the run: the EDL gets a `short breath ...` warning and a `decided` event, and QA judges the join.
- **Pauses.** Pauses up to `cut.max_pause` stay as spoken; longer ones keep `pre_roll + post_roll`. After a key point the pause stays up to `cut.key_pause`. Key points come behind a small interface (`edges.KeyPoints`): the plan's per-sentence `salience` when `plan.json` has it, else rules (a sentence that asks or introduces with a colon, and one followed, after a pause of 0.5 s or more, by a stressed word: its first 0.3 s peak 6 dB over the speech's median level).

- **One master timeline.** The held lead-in picture is joined in front of the edit like an intro, so the master is `master_offset_s` (`rushes.timeline`) longer in front. Every external track adds that single frame-exact offset: SRT/VTT cues, published chapters and `meta.json` runtime (`package`), the CMX and OTIO exports; a rendered `master.json` (`intro_frames`) wins over the plan. A stage that inserts time before the edit (an intro sting) adds to `edl.json` `master_offset_s` and everything follows. Burned captions and graphics stay in edit time inside the windows.

Every number is a profile key; `short-vertical` keeps its tighter values.

### A word that sounds on over a cut in the recording

A recording that is itself edited can cut to another picture while the last word before it still sounds. A piece never shows
that next shot, so its picture stops at the cut. The sound of the word goes on (`src/rushes/word_over_scene.py`): it is
followed in the voice's level from the word's last letters until it is over (a quiet of up to 0.09 s before a short last letter, as in "got", is part of it), at most 0.6 s, and never into the next word, a
sentence the privacy scan dropped, or a word you took out.

A whoosh, applause or the noise of the next shot often starts on that cut, and is as loud as the word. So the pitch and the colour of the
sound after the cut are compared with the word's last letters (`src/rushes/same_sound.py`). Where that is not surely the
word, the piece ends on the cut in the recording; what the word is written to last beyond it still counts. This errs to
the safe side: a word whose last letters sound unlike the rest of it can lose them there, as before, and the last check, which
listens the same way, does not name it.

- **Under the next picture**, where the quiet before the next word leaves room. No length changes. The piece after the
  join carries `split` (`kind: "L"`, `cause: "word"`, how many frames, and why).
- **Over a held picture**, where there is no room: after the last word of the video, before a sting, or when the next piece starts
  right with its first word. The piece runs on until the word is over and the last picture of its shot is held.

This is part of the `words` engine; the others do not cut by words. Each one is in the review warnings and in `work/decisions.json`. It mends a fault, so `cut.straight_joins` does not take it back. The captions show the word for as long as it sounds. QA's
`word_endings` looks for such a word in the recording itself and fails an edit that still loses one.

**Sound beside the picture.** `src0`/`src1`, `out0`/`out1` and `f0`/`f1` of a piece are its picture. `split.s` on a
piece says how many seconds later than the picture the sound changes at the join before it (negative: earlier).
`timeline.heard_pieces` gives the pieces as they are heard. The audio stage, the captions, the
exported timelines and the last check go by it. An edit without `split` is heard exactly where it is seen.

### Loud moments without words

An edit by words closes every wait. A wait is no wait when an engine lights or a crowd roars in it: a stretch without words that is at least 8 dB louder than the voice's own median level (measured as the mean of 1 s) for 1 s or longer stays in, as a piece of its own, in its place. It starts up to 0.3 s before the sound rises and ends where it has fallen; the quiet before and after it is closed as ever. Of a stretch longer than `cut.loud_max_s` only that much is kept, from its start; when the sound rises once more (6 dB or more) in the second half of that, the kept part moves on until this is in its middle. It ends at the quietest instant of the last second before the limit, or before the picture goes black for 1 s or longer (a shorter fade in the footage stays), and its sound fades out over 0.4 s. When the video ends there while it is still loud, the picture does not fade.

The review warnings say what was kept and what was left out ("Kept 8 s without words at 0:29: something much louder than the voice happens here"). In Review the piece can be left out, made longer or shorter, and the rest of a long one is listed under what was removed, to be put back.

The edit leaves a loud moment out if it comes within 1 s of a sentence the privacy scan dropped, if the picture is damaged, or if both sentences around it were cut. The storyboard follows the same rule (`loud_moments.moments`). Each moment gets its own part. You can bring back unused parts from “Left out”.

The storyboard also uses the same test for a copy of the recogniser’s hint (`voice_activity.made_up`, below). Approving a loud part keeps the sound without restoring the hint as speech or captions. “Left out” lists both the hint and any doubtful line that would bring back a long stretch of black video. It says why each was left out. You can bring either line back. Other doubtful lines play, with a note saying where to listen. Once you approve the storyboard, only privacy, damage and your own cuts take priority over it.

When you remove a sentence or a word, its sound goes too, even if the speech detector missed it in the noise. The exception is when you turn down every sentence and hardly anything would be left (below). A loud moment stops 0.15 s before the removed words and continues 0.15 s after them. The last word before them ends where they begin, even if its sound cannot be told from the noise. At most part of one frame can stay where a cut has to lie on a frame. When Rushes leaves out the hint or a doubtful line over black video, the visible part of the action still plays.

A recogniser may write words over an engine that nobody said. Automatic language detection gives it no hint. When a language was chosen, Rushes treats a sentence as a copy of the hint only when all of these conditions hold.

- it lies in a loud moment, and the speech detector hears no voice under any of its words;
- all of it is the hint Rushes itself gives the recogniser ("So, uh, we, um, we use the, uh, data ...", `rushes.primers`), written back: at least 8 words of it, counted over sentences that follow each other in one loud moment;
- and 8 of these words come in a row as in the hint, or 7 come in a row and nearly all words have no length, or one phrase of 4 words or more from the hint with hesitations comes 4 times in a row (never a greeting from the other hint, "Hello, and welcome ..."). The last one may break off while it starts again ("we use the data, we use").

It is listed as removed with "no voice can be heard here", and `edits.json` `keep` brings it back. No voice, words of no length and a line that comes again are no proof, alone or together: the detector misses real voices about 10 dB under an engine, the aligner gives real words in noise no length, and people chant.

If a sentence would bring back black footage that the edit left out of a loud moment and no voice is heard under any of its words, the edit leaves the sentence out too. This includes the footage kept before and after the words. The transcript keeps it. Every other doubtful sentence stays in the edit and is listed (`edl.json` `unsure`, a review warning, and "Did somebody say this?" in Review, where one "no" takes that sentence out and leaves the loud moment and the sentences beside it in, also when the edit then ends on an unfinished one; only a lone "uh" or "so" next to it can go too, and a warning names it).

A "no" to any first or last line leaves the finished sentence beside it whole, also when the voice runs straight on, when word times overlap or when a word has no length; the last check then takes that ending as the one you asked for.

A lone "uh" the cut takes out as a filler is not listed. The hint itself, when it is not left out, is listed wherever it stands, also when somebody really says it. Over a crowd the detector hears voices everywhere: made-up words there play and are listed only when they are the hint.

When no voice is heard in the whole recording and every sentence is the hint, and these words lie where the recording is loud, it is cut like a recording without words (`silence` engine). When no voice is heard and all sentences lie where it is loud, but not all are the hint, the words cannot tell us how loud a voice is. Both edits count the time under the words when checking for a second of loud action. They keep that action by sound, without the usual `cut.loud_max_s` limit. The doubtful lines still come up for review unless they would bring black video back ([transcribe](transcribe.md#one-transcript-for-the-storyboard-and-the-edit) leaves out what nobody is heard saying under a noise that is even all through).

After approval, removing the last doubtful sentence keeps the action parts you approved. If removing it would leave nothing to play, the edit stays as approved and a warning explains why.

Without a storyboard, when you say "no" and no sentence is left, the recording is cut by sound without the stretches you took out. The preview warns you if you need to apply the update to hear that cut. When these lines hold all the sound there is, the quiet rest of the recording plays. When less than a quarter would be left even so, because the lines run through nearly all of the recording, the lines go and the sound under them stays. One warning says which of the two happened. If one of them was a real voice, you still hear it then. The sound under a line with something private in it, or under one you did not turn down that is out for another reason, does not stay (the hint the cut leaves out by itself keeps its sound). After such a "no" nothing loud beside a sentence the privacy scan dropped plays either, and when the whole recording is loud there the run stops and says that the edit is empty.

Without the speech detector that comes with faster-whisper nothing is left out this way. A transcript you brought yourself is never doubted, and `cut.loud_moments = false` only stops keeping the moments themselves: made-up words are judged the same way with it, and with every other `cut.engine`.

### Pauses the edit keeps on purpose

`work/edl.json` `pauses` lists every pause of 0.3 s or more between two heard words that is in the edit for a reason, with its place in the edit, its length and the reason. The last check (`pauses` in [qa](qa.md)) measures the finished edit against this list. A pause with none of these reasons is not listed, and fails there when it is longer than `qa.max_pause`.

| `kind` | When |
|---|---|
| `pace` | Within `cut.max_pause`. |
| `point` | After a key point, within `cut.key_pause`. Never inside a sentence. |
| `loud` | Something much louder than the voice happens in it (`cut.loud_moments`). |
| `sound` | `cut.engine` `silence` or `auto-editor`: the sound of the place goes on, a tool or a game. A quiet stretch in it may not be longer than the cut allows. Quiet means under `cut.silence_db`, or no more than the even noise of the room (15 dB or more under the voice). |
| `picture` | `cut.engine = "highlights"`: the shots were chosen for their picture. |
| `whole` | `cut.engine = "none"`: nothing is cut out. |
| `asked` | A sentence `edits.json` `keep` holds, in an edit that is not cut by words. |
| `opening` | Between the line copied to the head (`cut.cold_open`) and the start of the video. |

### A single word between two cuts

A removed sentence can leave one word behind that then plays alone between two cuts and sounds like a stutter (`src/rushes/single_words.py`). The words decide, not the length. The word goes when it is the end of a removed sentence that broke off, repeats that sentence's end, is a first try of it, or is an article, a preposition or "and". An answer ("Yes.", "Exactly."), a word after a question and a sentence of its own stay, and so does every doubtful case. The reason is in `edl.json` `cut_reasons`, in the warnings and in the review (removed sentences); `edits.json` `keep` brings the word back. With a script (`retakes.script`) the script decides.

## Inputs and outputs

- Input: `work/ingest.json`, `work/words.json`, `work/sentences.json`, `work/flags.json`, `work/plan.json`, `work/analysis.json` (scene starts), `work/voice.wav` (the envelope), optional `work/salience.json`, the intro clip when hook-first is requested, and `edits.json` in the take folder.
- `work/edl.json` (`rushes.edl/2`, schema in `src/rushes/data/schema/artifacts/edl.json`): `pieces` (`rush`, source start and end, output start and end, output-rate frame indices `f0`/`f1`, sentence ids), `out_fps`, `runtime`, `cut_sentences`, `kept_sentences`, `chapters` (with output-time `t`), `warnings`, `reject`. An after-hook intro adds `intro` and leaves its exact frame span between two pieces; `runtime` and every later output time include that span. The EDL also records `edges`, `lead_s`, `tail_s`, `lead_pad_s`, `tail_pad_s`, `fade_in_s`, `fade_out_s`, and the master-time offsets `master_offset_s` (the held first picture or an intro clip joined in front; an after-hook sting is already inside `runtime` and every cue time) and `master_tail_s` (tail pad and outro).
- `work/music.json` (`rushes.music/1`): with `cut.on_beat`, the track the edit is cut on, where it starts, its beats and each cut, or why the cuts are not on the beat.
- `work/trims.json` (`rushes.trims/1`): every word-level trim candidate (see above). `edl.json` gains `trimmed_words` (word indices) when a trim is cut, and `stray_words` when a lead or tail reaches over a word of a cut sentence.
- `out/timeline.otio` when OpenTimelineIO is installed, otherwise `out/timeline.edl`. Written only for a validated EDL, and never for a restricted project (a sentence the scan dropped, or a redaction box): the timeline points at the original media, which still holds what was dropped or blurred. The cut then warns and the scan removes an earlier export; export the rendered master instead.

Which sentences are cut: those flagged by `retakes` (retake, filler, editor, fragment, false start, tangent, aside), plus `cut` ids from `edits.json`, plus sentences `scan` asked to drop, minus `keep` ids from `edits.json`.

## Word-level trims: fillers, repeats, false starts

Rules first and deterministic (`src/rushes/trims.py`):

- **Fillers:** filler sounds per language (en, de, fr, es, it, pt, nl, sv), plus `cut.filler_words`. A run of fillers is one trim.
- **Repeats:** the same word or phrase twice in a row ("the the"), except grammatical doubles ("had had", "is is").
  A doubled discourse marker ("so", "well", "now") is a repeat when a function word follows it ("and so so these
  are"); elsewhere it stays a word ("it was so-so"). "is, is" before a verb in -ing ("the probe is, is sitting") is a
  repeat too.
- **False starts:** a run of at most `cut.max_false_start_words` words that the speaker restarts with the same 1-3
  words, ending on a break (a comma or dash, a 0.15 s pause or a filler). With one restarted word the run is at most
  two words ("it's the, it's basically"), so "it's cold and it's wet" is never touched.
- **Broken-off words:** a word the recogniser marks with a hyphen, followed at once by the whole word ("cli- climate",
  "c- can't", "the re- result") or by a filler ("the scho- uh, the building"). It goes unless it is known to be a word of
  its own: a form that is written so ("t- test", "D- Day", "re- record", "an A- at school", "U- und Straßenbahn"), or
  before a filler a number, a common whole word or a known pair ("well- uh, known", "New- uh, York"). "pre- and post-war" stays.
  The list of such forms is short: a rare one ("lodge- uh, pole") is taken for a broken-off word.
- **Repeated on purpose, never cut:** emphasis of any length ("very, very, very", "much, much"), digits read out
  ("5 5 5"), "again and again and again", "the year before, and the year before that", and phrases that share an opening
  but introduce different content ("we saw heat, we saw rain"). The next phrase must repeat the content words,
  including numbers and names, before the cut can drop them. The review pack marks kept items as `parallel_list`.
  A phrase that trails off on a function word ("we can open the, we can build the model") is a false start; only a number
  or a name in it is kept.
- **Broken-off start.** A broken-off word ("fi-") goes when it is said again whole soon after and the speaker really began
  again: the words before it are said again ("in the st- in the street"), or
  a new sentence starts ("a fi- It's the fifth", also "This is a fi- It's the fifth"). Only what is said again goes with
  it, and small words that say nothing alone: articles, "my" and the like, and forms of "be" and
  "have" (from a sentence that only got to "This is a", all of it). A similar word later on is
  no proof. Real words that the transcript wrote apart stay: grades and letters ("C- in chemistry", "T- shirt"), prefixes
  ("co- founder", "anti- war"), numbers ("twenty- five"), and "Vor- und Nachteile".
  A transcript writes the same hyphen for a dash ("I love my car- It carries five"). So where the speaker goes back or
  starts a new sentence, only a piece that is a word in none of the languages Rushes knows goes ("fi-", "th-", "sch-").
  Another one ("scho-"), a single letter ("the radius is r- It's really simple") and a form such as "t- test" go only when
  there is an approved storyboard that did not show them, so that what it shows is what is said. The same holds for a piece
  before any other word ("the vehi- car"). In doubt the words stay.
  A common word of negation ("not-", "never-", "nicht-") is no such piece: before any other word, or a new sentence, it stays, also when the
  storyboard did not show it. Only `cut.false_starts = "remove"` still cuts one: when the speaker went on after an "uh" ("I do not- uh,
  eat meat"), went back or said a longer word ("not- notable"). The edit then has a warning with the word and its time. "no- not" needs none.
  A start that only the full transcript heard, and the approved storyboard never showed, is cut whatever
  `cut.false_starts` says (a negation is not), unless `keep_trims` in `edits.json` keeps it; without room for a clean cut no caption shows it, except a negation that is heard.
- **Restarts without a break:** a run of at most `cut.max_restart_words` words restarted with the same first two or
  more words (English contractions expanded, so "we're seeing" restarts "we are seeing") counts as a false start with
  no comma or pause when the content words of the abandoned run come back just after the restart: "we are seeing the
  impacts of those we're seeing those impacts" drops "we are seeing the impacts of those". Parallel phrases with new
  content ("we're seeing heat waves, we're seeing floods") are left alone. Such a restart may cross a sentence end
  the speaker ran straight through (under 0.15 s between the two words): there the recogniser's full stop ("...the
  impacts of those. We're seeing those impacts") is a guess, not a pause. After a real pause the second sentence is a
  new one and stays. Nothing else crosses a sentence end. A hesitation is no sentence end: `transcribe` keeps one
  sentence when the word before the fillers comes back after them ("other, uh... uh... other sources", however long the
  pause) and when "uh..." runs on into a lower-case word.

**What filler cuts need.** A transcript that holds the fillers and aligned word times: `transcribe.align = "auto"`
with the aligner installed (`pip install "rushes[align]"`, `rushes models fetch --core`; `rushes doctor` says whether
it can run), which also turns on the verbatim prompt that makes the recogniser write "um" down; the default
`transcribe.model = "small"` or larger for real takes. Without
alignment the run shows a `notice` whenever `cut.fillers`, `cut.repeats` or `cut.false_starts` is `remove`, even when
it found no trim: an unaligned recogniser leaves most fillers out, so "no trims" there does not mean the take has none.
See [transcribe](transcribe.md#verbatim-words-and-aligned-times-word-level-cuts).

Trims are found only inside sentences the cut keeps. They are cut only on aligned (or JSON sidecar) word times
(`transcribe.align`): whisper's own times can be a second off, and `.srt`/`.vtt` sidecar words are only spread over
their cue. Alignment is judged per word: a trim is cut only when its words and the kept word on each side say
`aligned: true` (`work/words.json`); a chunk the aligner could not place keeps the recogniser's times and its trims
stay (`why: unaligned`). When no word is aligned because the aligner could not run (no onnxruntime, the model not
fetched, `transcribe.align = "none"`), the trims stay too, and the run says so: one `WARNING` and a `notice` event
whose fix names only what is missing (from `work/transcribe.json` `align`), never a silent skip. Once the fix is in,
the next run re-runs transcribe by itself and aligns. A language without an aligner is one info `notice`.
An older `rushes.transcribe/1` align record without all of `problem`, `fix`, `rerun` and `level` is not trusted for
advice: cut derives the advice again from the current language, setting and aligner readiness. Its old singular
`model` field is still exposed as the notice's `models` metadata.

The cut points are not the word times (aligned times
mark letter onsets): each is the quietest 10 ms frame between the kept word and the removed sound, found in the voice
envelope, nearest the kept speech, with `min_gap` of quiet left when there is room and the pause under `max_pause`.
The planner follows the voiced run back from the first removed word and forward from the last, bounded by the
neighbouring kept words when speech runs together. These limits take priority over padding. The cut rounds away
from the removed voice and reserves half of `audio.crossfade_ms` on each side where space permits.

Both sides of the removal are bounded by the deepest quiet frame between the kept word and the removed sound (at or
under the voiced level): the removed sound's voiced run is walked from its aligned time only back to that valley, and
the kept word's sound only forward to it. Sound within 0.2 s after a kept word's last letter, before the removed
sound starts, is that word's release (a decay over the voiced level, or a final stop's burst after its closure, as in
"climate") and stays in the piece; the next kept word's acoustic onset, often before its aligned letter onset, stays
too. A cut never lands inside either kept word, and a filler whose neighbour's decay only looked continuous with it is
removed instead of kept as `tight`. When the speech runs on with no quiet frame at all, the removed sound still ends
at the deepest dip between it and the next kept word, if that dip lies at least 6 dB under both words. The cut then
stays out of the kept word's onset. With no such dip (a flat level), the removal runs to the kept word's onset.

A kept word keeps 80 ms after its last letter, unless its sound is over sooner: it has sunk into the quiet, or it ended
in a stop's closure whose burst already belongs to the filler ("at, uh"). Where no such cut exists, a second try judges
the voice against the background around it, not against the quietest part of the take: the word is over at the deepest
dip when that lies at least 10 dB under it and under the removed sound. So street noise in a pause no longer counts as
the word's own ending. A word that runs straight into the filler still stays, with it (`why: tight`).

A repeat whose first copy has no clean cut (glued to the word before it: "and so, so these") moves the removal: to the
first copy with the connector before it ("and so", when that is and, so or a filler sound), else to the second copy.
The trim keeps its anchor and id, so a veto still names it, and `trims.json` records the words actually removed
(`w0`..`w1`, `words`) with `moved: connector` or `moved: second`.

A dangling "and" / "so" / filler suffix the cut drops before a section break ends its piece at the quiet frame before
the suffix's sound, which can start well before its aligned time (an unwritten "uh" run into "and").

A filler the aligner could not place is cut when both neighbours are placed and one sound of at most a second stands
between them with quiet on both sides; else it stays (`why: unaligned`).

Touching trims are one removal. Its cut points are put on frames (the removal widens to the next frame, so snapping
leaves them be), and no removed word may stay half or more outside it, beyond a slack of two frames that is never
more than a quarter of the word: else `why: tight`. A kept stretch between removals shorter than `min_piece` keeps the later removal
(`why: min_piece`), so the edit never stutters. The audio stage fades every join (`fade_ms`, 30 ms) and the render
extracts each piece and concatenates them losslessly, as for any cut. Captions leave the removed words out
(`trimmed_words` in the EDL). A filler the profile removes but the cut had to keep (`why: tight`, `unaligned`,
`min_trim` or `min_piece`) is still heard but never written: the EDL lists it in `caption_dropped_words` and the
captions leave it out. A repeat or false start the cut had to keep is heard, so the captions show it (unless
`captions.clean_repeats = true`), and qa reports it from the words that are heard, whatever the captions show. The validator rejects an EDL in which a removed word lies half or more inside the
pieces, beyond the same slack (two frames, at most a quarter of the word): what passes refine passes here.

An English “and” or “so,” alone in a piece under one second immediately before a removed false start goes with the
restart. The connector gets its own vetoable `false_start` decision sharing the removal span. Adjacent filler trims
already share that span when enabled. Answers, contrasts such as “but”, and openers that continue without a cut
stay. The same goes for a sentence-opening “and” or “so,” that a removed filler would leave alone in a piece shorter than
`cut.min_piece` (its decision is then a `filler`). A chapter whose first word was trimmed starts at the first surviving piece of that sentence.

**Every trim is a review decision.** `work/trims.json` (`rushes.trims/1`) lists every candidate, cut or not:

| Field | Meaning |
|---|---|
| `anchor` | `trim:<rush>:<ms0>-<ms1>`: the removed words' take time, integer milliseconds (review-pack rounding) |
| `id` | the review pack's id (`rushes review-pack`, section `trims`): `trim:` + 10 hex digits of SHA-256 over the key `[rush, ms0, ms1]` (longer only on a hash clash) |
| `reason` | `filler`, `repeat` or `false_start` |
| `words`, `w0`, `w1`, `t0`, `t1` | the removed words and their indices and times |
| `action`, `why` | `cut`, or `keep` with `veto`, `profile`, `min_trim`, `min_piece`, `tight` or `unaligned` |
| `cut0`, `cut1` | the source span actually removed (cut only) |
| `vetoed_by` | the `keep_trims` entry that kept it when the words had moved (below) |

and, for the whole file: `timing`, `kinds`, `removed_s`, `joins` (joins the cut trims made), `unmatched_vetoes` and `aligned_share` (share of the words alignment placed; absent without alignment).

Keep one (veto) in `edits.json` by its anchor or id; only the cut and later stages re-run:

```json
{"schema": "rushes.edits/2", "keep_trims": ["trim:main:3120-3160"]}
```

A new transcription can move the words a little, and with them the anchor and id. An entry that names no candidate
then falls back to a candidate of the same reason, with words in common, whose ends moved by at most 150 ms from the
item it named in the last `trims.json` (the item with that anchor or id, or the one the entry kept before,
`vetoed_by`). Without that item nothing says which words or kind the entry meant, so there is no fallback. An entry
that still names nothing is logged and listed in `trims.json` `unmatched_vetoes`; it is never silently dropped.

### One word at a time

Take single words out with `cut_words`, by their place in the recording (`word:<rush>:<ms0>-<ms1>`, the word's times in
milliseconds; the review pack lists them under `words` of each cut):

```json
{"schema": "rushes.edits/2", "cut_words": ["word:main:264300-264340"]}
```

What a person takes out comes before everything the cut decides by itself: an approved storyboard, the reasons that keep
a filler in (`unaligned`, `tight`, `min_piece`) and `cut.max_cuts_per_min`. It is taken out of the finished pieces, so
nothing else in the edit moves. The cut points come from the sound, because the aligned times mark letters and not
where a sound begins: the quiet beside the word, else the place where the level falls or the sound changes most, never
inside the word next to it. Three things can happen, and `trims.json` `hand` says which (`join`):

| `join` | Meaning |
|---|---|
| `quiet` | the cut is in the quiet between the words |
| `close` | the word runs into its neighbour without a gap. It is cut at the best place, and a warning asks you to listen there |
| `silent` | no sound belongs to the word: the recogniser wrote one word twice. It leaves the captions, the sound stays, and a warning says so |

`trims.json` `tight_words` lists the words that play and run into a neighbour, so Review can warn before one is taken out.
It is read from the level of the sound alone, which is quick; the cut itself looks closer.

A piece left too short to be seen joins its neighbour or grows into the quiet beside it. A sentence that loses all its
words leaves the edit. After a new transcription an entry finds its word again as a trim does (up to 150 ms); one that
finds none is warned about and listed in `unmatched_words`. In Review and by feedback a word is either taken out or held
in, whichever was chosen last. If a file written by hand names it in both `cut_words` and `keep_trims`, it goes out.

When `cut.fillers`, `cut.false_starts` or `cut.repeats` is `remove` only because a built-in profile says so (no profile of yours,
and no `--set`, set it), the cut logs one line naming the profile and the keys that opt out.

On the README demo take (NASA GSFC interview, 52.3 s; hand-labelled fixture in
`tests/fixtures/disfluency/`): 13 candidates, every labelled filler and false start, all 13 cut, precision 1.0,
recall 1.0; 52.3 s -> 43.7 s.

## Earned-value selection (opt-in)

With `cut.selector = "earned-value"`, the words engine first builds today's cut: the baseline, after every edge
pass and privacy drop. It then asks the selector (`rushes.direct.select`) which of the baseline's sentences do not
pay for their screen time. The selector solves this exactly, per chapter, with one unit per sentence.

- **Value:** salience from `plan` (emotion for turns, emphasis and punchlines; information for numbers and key
  points), plus story for every kept sentence, and almost nothing for a fragment. Screen time costs
  `cut.selector_density` per second.
- **Fixed sentences:** the first and last sentences and user keeps are never dropped.
- **Linked sentences:** a sentence that starts with "this", "it" or "they" needs the one before it. A sentence
  that starts with "but", "only" or "unless" stays with the claim before it.
- **Repeats:** near-repeats in a chapter cost the weaker telling.
- **Target length:** `cut.selector_target_s = 60` brings a long talk to about 60 s. The target is turned into speech
  time at the baseline's own ratio of speech to edit (pauses counted at most `cut.max_pause`, as the cut tightens
  them) and shared out over the chapters by their length; each chapter keeps between 90 % and all of its share, and
  within that the sentences with the highest earned value. Fixed sentences still stay, so the edit can come out a
  little longer when they alone exceed a share. A baseline already under the target is not touched. For footage with
  little speech, use `cut.engine = "highlights"` (it picks by picture and sound) instead.

The drops go in before user keeps, the edge passes run again, and the result is intersected with the baseline, so
the selector can only ever remove sentences. Privacy drops still apply after every keep. If the result fails
validation, the cut falls back to the baseline and says so in the warnings. `work/selection.json` lists the drops
and the digests of what they were computed from. The screen-tutorial profile ignores the flag.

`rushes select compare <take>` renders both cuts as cut-only proxies, A and B in random order, in
`work/compare/` (`key.json` says which is which), so you can pick without knowing which one the selector made. Each
cut goes through the scan stage exactly as the master does (`rushes.safe_output`): its scan drops apply, a
`fail` policy hit stops the compare with the scan's fix, and its redaction boxes are blurred in its proxy.

## GPU and hardware

CPU only.

## How to drive it

```
rushes run <take> --profile talking-head --only cut
rushes run <take> --profile talking-head --set cut.max_pause=0.5 --only cut
rushes run <take> --profile talking-head --set cut.engine=silence --set cut.silence_db=-38 --only cut
rushes run <take> --profile talking-head --set cut.engine=auto-editor --only cut
```

`talking-head`, `short-vertical` and `screen-tutorial` remove fillers, repeats and false starts inside sentences. To keep them:

```
rushes run <take> --profile talking-head --set cut.repeats=keep
rushes run <take> --profile talking-head --set cut.fillers=keep --set cut.false_starts=keep --set cut.repeats=keep
```

Override single decisions in `edits.json` in the take folder, using sentence ids from `work/transcript.txt`:

```json
{"cut": [12, 13], "keep": [4]}
```

A stretch without words goes by its place in the recording instead, in milliseconds: `cut_spans` leaves one out,
`keep_spans` puts one in. In an edit by words that is a loud moment, or a wait you want back: it plays between the
sentences around it, the last check accepts the pause as planned, and a spoken word is never added or removed this way.
In an edit without words (`highlights`, `silence`, `auto-editor`) it is any piece. The engine chooses as it would
without them, so every other piece stays where it is. An edit laid on the beat of its music is then no longer promised to be on it, and a
notice says so.

With an approved storyboard these two lists come after it and before it in rank: a part without words that a person left
out, shortened or made longer in Review stays that way, keeps its place in the approved order, and the final check
(`storyboard_match`) says "changed by you in Review" instead of failing. Take the change back and the approved cut is
there again. Speech goes by its sentences, so a stretch never adds or removes a spoken word of an approved part.

```json
{"cut_spans": ["main:5000-8000"], "keep_spans": ["main:21500-23000"]}
```

The `auto-editor` engine needs the `cut` extra: `pip install "rushes[cut]"`.

## How to update the tool

Registry ids: `auto-editor`, `opentimelineio`, `ffmpeg`, `pyannote-audio` (roadmap), `speaker-driven-camera-switcher` (roadmap, built into Rushes).

```
rushes deps check auto-editor opentimelineio
rushes deps bump auto-editor
```

### Held last picture and master time (PACE review round)

- **Damaged source frames** (`analysis.json` `damaged`) are never shown. A sentence spoken over more than 0.2 s of them is dropped, with a warning that names it, and damage in a pause is cut out of the pause. Shorter damage, and damage under a sentence `edits.json` `keep` names, is covered by the last good picture (the piece's `hold`); over a long one `frozen_under_speech` then fails in QA unless B-roll covers it. Short damage in a separate camera file cannot be held yet: the cut warns and names the times.
- When speech the cut removes runs straight on after the last kept word (no silence to give `cut.tail`), the render holds the last picture over silence for the missing part of the tail beat (`edl.json` `tail_pad_s`, frames in `master.json` `tail_pad_frames`); `cut.lead_pad = false` turns this and the lead hold off. It does not turn off the hold a configured end card needs: the card still gets `hold.min` after the tail beat (`end_card_at`).
- A loud, steady background (a cabin, a street, a fan) is not voice. When a quarter or more of the sound between the
  sentences is loud enough to count as voice, `rushes.voice_activity` marks the speech with Silero VAD (part of faster-whisper, on
  the CPU) and the edges read the level only there; `edges_clean` does the same. A take with quiet pauses is measured as
  before, sample for sample, and so is any take without faster-whisper installed.
- A cut word the recogniser times before the last kept word's voice is over does not shorten the tail beat when that voice is
  followed by quiet: the tail runs up to where the cut word really sounds. Such a word is listed in the EDL's `trimmed_words`
  while nothing sounds in the tail (`edges.silent_words`), so no caption shows it.
- A filler of a cut sentence next to a kept one stays out of the edit where there is room: the tail ends before both its
  aligned letters and its measured sound, and the lead starts after its sound. The release of the last kept word and the
  start of the next one come first. Any word of a cut sentence that a lead or tail still holds half of is listed in the
  EDL's `stray_words`: it may be heard, no caption shows it, and qa still reads it as a word that is heard.
- Voice the transcript has no words for after the last kept word (a clip of a longer talk often ends on the first sound of the next word) is treated the same way: when the last 0.1 s of the planned tail holds 30 ms or more of it, the tail stops 0.07 s before that run of voice (again if the new last 0.1 s still holds some, never into the last word) and, when that leaves less than `cut.tail`, the render holds the last picture over silence for the rest of the beat (`edges.voice_follows`). The edit never ends on that voice, so `edges_clean`'s last-instant check on the finished voice passes without a re-run. When the last kept word ends its thought (a full stop, not a dangling word such as "in" or "to") and that voice starts after a sentence pause (0.4 s or more after the last word's voice ends), it is the next sentence the recogniser has no words for, not the rest of this one: it does not count as unaccounted voice (`edges.unaccounted_s`), its onset is recorded as `edges.next_voice`, and the tail stops 0.07 s before it (with the silent hold when that leaves less than `cut.tail`), however much of that sentence the source happens to hold.
- Voice at the recording's first frame (the first 30 ms over the floor + 10 dB, with no quiet or ramp before it): the start is flagged whatever the recogniser wrote (a capital letter proves nothing, a recording can begin mid-word) as a vetoable review warning plus a QA notice; it never fails `edges_clean` (a whole word looks the same), and `edits.json` `keep` says the first sentence is whole. A start after a beat of quiet or a ramp is never flagged.
- `no_voice` drops need digital silence (at most 2 % of the span over -80 dBFS and no aligned word) or the recogniser's own hint written back over a [loud moment](#loud-moments-without-words); quiet speech is only reviewed.
- A warning, a log line or an event never quotes a sentence with something private in it (`Quotes`): the cut asks the scan's own rules about each sentence it wants to quote, because it runs before the scan. `edl.json` `private` lists these sentences, and the review texts do not quote the ones that are out or doubted.
- `edl.json` `master_offset_s` / `master_tail_s` are what the master carries before and after the edit (the held picture or `render.intro`; the tail pad plus `render.outro`). SRT/VTT, chapters, CMX/OTIO, runtime and the review pack's `master_offset_s` add them.
