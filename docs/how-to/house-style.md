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

## 2. Write the targets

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
| `zooms_per_min` | camera moves (push-in, punch-in, Ken Burns) per minute |
| `broll_per_min` | B-roll spans per minute |
| `broll_share` | share of the runtime under B-roll, 0-1 |
| `graphics_per_min` | graphics cards per minute |
| `sfx_per_min` | sound effects per minute |
| `music_share` | share of the runtime with music under it, 0-1 |
| `caption_words_per_cue` | mean words in one caption cue |

`rushes profile validate my-style` checks the names and values. No stage reads the targets, so adding or changing one
re-runs nothing.

Not sure of your numbers? Run `rushes style-match` (step 3) on an edit you already like: the JSON output's `measured`
holds every metric, so you can copy the values in as targets.

## 3. Score a run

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

## 4. Adjust and re-run

Change the keys a target names, re-run, and score again. `rushes profile diff my-style talking-head` shows what your
profile changes. The same score on the same run is always the same number, so a change in score comes from a change in
the edit.
