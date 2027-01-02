# Measure edit quality across takes (`rushes eval`)

`rushes eval` runs every take of a corpus and reports, per take, the state of each quality criterion, plus a summary.
Use it before and after a change to see whether the edits got better or worse across more than one take.

```bash
rushes eval examples/corpus/public.toml            # the CC0 sample take
rushes eval my-corpus.toml --replay --json         # model decisions from each clip's reply cache
```

## The corpus file

```toml
schema = "rushes.corpus/1"
name = "public"
profile_path = ["profiles"]            # optional extra profile folders, relative to this file

[[clip]]
id = "sample"                          # lowercase letters, digits, ".", "_", "-"; unique
take = "../sample-take"                # the take folder, relative to this file
profile = "talking-head"
hardware = "cpu"                       # optional hardware preset
set = ['cut.max_pause=0.6']            # optional taste overrides, as with `rushes run --set`
sha256 = { "take.mp4" = "b919..." }    # optional: pinned hashes of the take's files, checked before the run
```

A corpus with real footage is private: keep it outside the repository. Short takes (30 to 60 s, one complete thought)
keep an eval fast; never use long recordings as an eval corpus.

## What it reports

Each clip runs the normal pipeline into `<out>/<clip id>/` (default out: `<corpus folder>/_eval/<corpus name>`). The
stage cache applies, so a second eval with no change re-uses every stage; `--force` re-runs them, `--only` picks clips.
Clips run one at a time. As with `rushes run`, the take's media are never changed, but the run keeps its lock file
(`.edits.lock`) and the shared stage store (`_rushes/.stages`) in the take folder, so it must be writable.

The criteria are today's QA gates (`out/qa.json`, see [qa](../stages/qa.md)). Each has one state:

| State | Meaning |
|---|---|
| `verified` | the gate passed |
| `failed` | the gate failed (a `warn_only` gate is also listed under `warned`) |
| `unavailable` | the run stopped before QA, so nothing was measured (the clip has no criteria and a `reason`) |
| `unmeasured` | under `--replay`, a model reply was not in the reply cache: the decisions are not the recorded ones |

When QA records [coverage](../stages/qa.md), the clip also includes `coverage` with the counts behind the
checks. A `verified` join check can have a sound reading for every join and no usable picture readings.
Compare `join_sync.audio` and `join_sync.picture` before drawing conclusions about timing.
Clips without a QA report and replays with missing replies omit coverage.

`<out>/eval.json` (`rushes.eval/1`) holds `clips` (per clip: `take`, `profile`, `pass`, `criteria`, `warned`,
`reason`, `replay` hits and misses) and `summary` (`clips`, `passed`, `unavailable`, `states`, `failing`, and per
criterion the count of each state). It holds no timestamps or absolute paths, so two evals that replay the same
recorded replies write the same bytes. `--replay=strict` stops the eval at the first clip with a missing reply.
See [models](../models.md#replaying-model-decisions) for the reply cache.
