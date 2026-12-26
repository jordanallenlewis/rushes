# Measure how close an edit is to your house style

You have a style you want every video to have, such as tight cuts, a punch-in every so often, a little B-roll, and
short caption cues. This guide shows how to write that style down as numbers in your profile and score each run
against them with `rushes style-match`. The ideas behind it are in
[explanation/house-style.md](../explanation/house-style.md).

## 1. Start your own profile

Targets go in your own profile, never in a built-in one:

```sh
rushes profile new my-style --extends talking-head
```

## 2. Describe your style in words

A sentence or two is enough to start. `rushes profile notes` maps each phrase onto profile values and shows the
mapping; it writes nothing until you say so:

```sh
rushes profile notes my-style --text "tight cuts, big bold captions, no music"
```

```text
you said "tight cuts", so cut.max_pause goes from 0.9 to 0.5: a lower pause limit tightens the pacing
you said "big bold captions", so captions.size goes from 0.05 to 0.065: caption font size, as a share of the frame height
you said "no music", so sound.music goes from "auto" to "none": no music bed
already: "big bold captions": captions.bold is true
nothing written: add --write (and --accept key1,key2 to take only some rows)
```

`--write` writes the rows into your profile file (comments kept, each value with its provenance) and keeps the notes
in `style.notes`, so they travel with the profile; `--accept cut.max_pause,sound.music` takes only those rows. Run
`rushes profile notes my-style` with no `--text` to map the stored notes again, for example after an upgrade.
`--file notes.md` reads longer notes.

A built-in phrasebook (`src/rushes/data/style_phrases.toml`) maps the common phrases with no model. Phrases it does not
know are listed as `unmapped`; with an AI service set up (`[llm]`, a local one is asked first) the model proposes
values for them within 60 seconds, and each one is checked against the schema before it is shown. A model's proposals
are guesses: the studio leaves them unticked, and the command prints a `--write --rows '...'` line that writes exactly
the rows you saw, without asking the model again. A wish no setting fits stays listed as not set. A key in `locks` is never proposed:
the row is listed as `blocked_by_lock`.

“No fades into B-roll” changes only how extra clips start. “Hard cuts everywhere, except a quick whip into B-roll”
keeps the whip. You can name more than one exception, as in “Hard cuts everywhere except a whip into B-roll,
a whip out of B-roll, and soft cuts between chapters.” If Rushes cannot tell which join you meant, it leaves the whole wish unset.
“Avoid quick dissolves into B-roll” leaves the entrance alone. “I hate zooms and also hard cuts” leaves both settings
alone. “I hate zooms and I’d like big captions” proposes only larger captions.

### Learn from your corrections

When you make the same fix take after take (drag the captions up, reject the music, reject every punch-in,
shorten the lower thirds), `rushes profile learn` reads those corrections from the takes that used the profile and
proposes the profile change, with its evidence:

```sh
rushes profile learn my-style --takes take-01 take-02 take-03 take-04
```

```text
read 4 take(s); a rule needs 3 takes and 60% of them
captions.position: 0.879 -> 0.82 (set on 3 of 4 takes; the median; confidence 75%; takes take-01, take-02, take-03)
moves.max_per_min: 0 -> 4 (ken-burns moves rejected on 3 of 4 takes; confidence 75%; takes ...; decisions move:...)
nothing written: add --write (and --accept key1,key2 to take only some rows, --reject to drop rows)
```

It reads each take's applied-feedback log (`_rushes/<profile>/feedback_log.json`) and its `edits.json`. A rule fires
only on at least 3 takes and 60 % of the takes read (`--min-takes`, `--min-share`). Without `--takes` it reads the
current folder and the folders in it. `--write --accept captions.position` writes the rows you take;
`--reject moves.max_per_min` drops a row and does not offer it again until the evidence changes.

Answers in the storyboard's conversation count too: the same answer about the camera or the sound in your last three videos
becomes a row ([Stop being asked the same thing](agent-panel.md#stop-being-asked-the-same-thing)). `--as NAME` writes the
rows into a new profile built on this one, and `--ask-again sound` takes such an answer out again.

In the studio, the same rows come to you: after you apply feedback in Review, "Make this part of your style?" says each
one as a sentence ("Captions 64 px high instead of 80"), with the videos you did it in. **Every video** writes it into your
style, **Only this video** leaves the style alone and is not asked again for the same videos. With a built-in style, the
first "Every video" makes your own copy. The Style tab in Profiles shows the same rows, to add or to leave out.

### See, change and undo your rules

Every setting your own profile holds is a rule. The Style tab lists them, one sentence each, with where each came from and
when. You can change a rule, switch it off (it keeps its value; what your style builds on holds meanwhile), take it out,
lock it, or undo its last change. Undo is about that one rule: the others stay as they are.
After you unlock a setting, check its button. **Fixed** means the value in your profile still holds.

```sh
rushes profile rules my-style
rushes profile rules my-style --set captions.size=0.06
rushes profile rules my-style --off moves.max_per_min
rushes profile rules my-style --undo captions.size
```

```text
on  Captions 65 px high  [captions.size = 0.06]
      changed by you, 2026-12-25; undo brings back: Captions 54 px high
OFF At most 4 camera moves a minute  [moves.max_per_min = 4]
      learned from your corrections, 2026-12-20; undo brings back: At most 4 camera moves a minute
```

Before you accept a suggestion you see the older rule it goes against: a rule it would replace or that you switched off, a
wish in your style notes, or a target of the style it would keep out of reach. A locked setting is named, not offered.

### Keep choices from a finished video

One video is enough when you say so yourself. When a finished video is signed off
([cut, look and package](sign-off.md)), Rushes asks once: "Keep any of this for your next video?" It lists what you
decided while editing that video, and you answer each line on its own: always, only this video, or ask me again.

```bash
rushes keep take-01 --profile my-style
```

In the studio the question opens on the video's Outputs page, with one scene before and after your changes when a
picture can show them.

- **Only your own decisions.** What Rushes, an agent or a language model chose is not in the list. Rushes records who
  made each edit from this version on, so edits from before it, and a `feedback.json` you wrote by hand, are not
  offered.
- **Nothing about the video's subject.** Only settings that are on or off, a number, or one of a fixed list of words.
  Titles, names, tags, your own word lists and a track you picked stay with the video. The length of one card or one
  camera move you took out counts only when you did the same to at least three of them.
- **One sentence each**, with its number (sizes in pixels of a video at the size your style makes), and the older rule it would replace. When you made
  the same change in several videos, it says in how many.
- **Last one wins.** A setting you changed three times is listed once, with the value the video was finished with.
- **Nothing without an answer.** Closing the question saves nothing. It does not come back for this video, but you can
  open it again on the Outputs page or with `rushes keep`.
- **Your profile, or a new one.** "Always" goes into the profile in use, or into a new one under a name you give. A
  built-in profile is never changed: you save a copy. A [locked key](../profiles.md#locked-keys) is not offered.
- **One step back.** The old version is in the profile's history: "Undo" in the studio, or
  `rushes profile restore my-style@<n>`.

The answers are kept in `<run>/keep.json` (`rushes.keep/1`): the keys, the answer to each and the value it was for.

A program uses the same command with `--json`: without an answer it only lists, and `--picture` adds the scene as two
files.

```bash
rushes keep take-01 --profile my-style --json
rushes keep take-01 --profile my-style --json --rev <rev> --always captions.position,cut.max_pause --video sound.music
rushes keep take-01 --profile talking-head --json --always captions.position --as my-clips
```

## 3. Write the targets

Add a `[style.targets]` table. Each metric gets a `value`, and optionally a `tolerance` (how far off still counts as
on target, default 15 % of the value) and a `weight` (its share of the score, default 1):

```toml
[style.targets]
cuts_per_min = { value = 9, tolerance = 1.5 }
mean_piece_s = { value = 6 }
zooms_per_min = { value = 3, tolerance = 1, weight = 2 }
broll_share = { value = 0.2, tolerance = 0.05 }
caption_words_per_cue = { value = 4, tolerance = 1 }
music_share = { value = 0.9, tolerance = 0.1 }
```

| Metric | What it measures |
|---|---|
| `runtime_s` | output runtime in seconds |
| `cuts_per_min` | joins between kept pieces per minute |
| `mean_piece_s` | mean length of a kept piece, in output seconds |
| `zooms_per_min` | camera moves (push-in, punch-in) per minute |
| `broll_per_min` | B-roll spans per minute |
| `broll_share` | share of the runtime under B-roll, 0-1 |
| `graphics_per_min` | graphics cards per minute |
| `sfx_per_min` | sound effects per minute |
| `music_share` | share of the runtime with music under it, 0-1 |
| `caption_words_per_cue` | mean words in one caption cue |
| `median_piece_s` | median length of a kept piece, in output seconds |
| `lower_thirds_per_min` | lower thirds per minute |
| `chapters_per_10min` | chapters per 10 minutes of output |
| `face_share` | share of the runtime in face beats (the speaker full frame over a screen recording), 0-1 |
| `trim_share` | word-level trims cut (fillers, repeats, false starts) per minute |
| `caption_chars_per_line` | mean characters in one caption line |

`rushes profile validate my-style` checks the names and values. No stage reads the targets, so adding or changing one
re-runs nothing.

Already have finished videos in your style? Measure them:

```sh
rushes profile suggest my-video-1.mp4 my-video-2.mp4 my-video-3.mp4 --style
```

It finds the shot changes with FFmpeg's scene detection and proposes `cuts_per_min`, `mean_piece_s` and `runtime_s`.
At each shot change it also compares the frames either side (feature matching in OpenCV): two shots of the same scene
at a different size are a punch-in or a punch-out, which gives `zooms_per_min` (a slow push-in within one shot has no
shot change, so it is not counted). With several videos, each target is the median and half the spread is the
tolerance. It prints a `[style.targets]` block to
paste into your profile and writes nothing. Use only videos you made or have the rights to: it reads the local files
you name, never downloads anything, and keeps only the numbers, never a frame or the audio.

This is rhythm only. For letters, colours, places and sound as well, see [use the look of a video](copy-a-look.md).

Not sure of your numbers? Run `rushes style-match` (step 4) on an edit you already like: the JSON output's `measured`
holds every metric, so you can copy the values in as targets.

## 4. Score a run

After `rushes run` (or `rushes draft`) on a take:

```sh
rushes style-match my-take --profile my-style
```

```text
style match: 92.9/100
  broll_share: 0.1 (target 0.2 +/- 0.05) too low; adjust broll.max_per_min, broll.inserts
  caption_words_per_cue: 5 (target 4 +/- 1) ok
  cuts_per_min: 8 (target 9 +/- 1.5) ok
  mean_piece_s: 6.667 (target 6 +/- 0.9) ok
  music_share: 0.9 (target 0.9 +/- 0.1) ok
  zooms_per_min: 2 (target 3 +/- 1) ok
```

Each target scores 1 within its tolerance and falls in a straight line to 0 at three tolerances out. The overall score
is the weighted mean. A target that is off names the profile keys that move it. A target the run cannot measure (no
graphics file, no caption cues) is shown as not measured and left out of the score.

`--json` gives the same result for scripts and agents: `score`, `targets` (metric, value, tolerance, weight, measured,
error, score, direction, keys), `measured` (every metric), `unmeasured`, and `pack`. The command rebuilds the run's
review pack (`work/draft/review.json`) first, because that is what it measures.

## 5. Adjust and re-run

Change the keys a target names, re-run, and score again. `rushes profile diff my-style talking-head` shows what your
profile changes. The same score on the same run is always the same number, so a change in score comes from a change in
the edit.

## 6. Keep it reproducible

- **Locks.** List the keys you own in the profile's top-level `locks` (an "always" note adds one). No proposal
  (style notes, corrections, reference videos, a model) changes a locked key; such rows are listed as
  `blocked_by_lock`. An agent's `set` on a locked key is refused with `blocked_by_lock` (your own `--set` still
  applies).
- **What the AI may choose.** `style.choose` lists the keys a model may set per take when you ask it to
  (`rushes feedback apply --propose`); every other key stays as the profile sets it. Empty means every key a take may
  set.
- **Seed.** `llm.seed` (default 0) goes with every request to a provider that takes a seed (openai-compatible,
  openai). Each model choice in the run's `decided` events and in `plan.json` / `copy.json` records `chosen_by:
  "model"`, the provider, model, seed and a prompt digest, and chapters a model chose carry `chosen_by: "model"` in
  the review pack. So do retake labels (`retakes.llm`): each batch the model labelled is a `decided` event, the
  labels it added are `model` in `flags.json`, and a sentence it cut is `chosen_by: "model"` in the pack.
- **Stability.** Run the same take twice and compare: `rushes style-match my-take --out run-1 --compare run-2`
  reports both scores and whether they are within 5 points.
