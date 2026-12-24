# 0026: One history for every edit, and earlier results kept

## Status
Proposed.

## Date
2026-12-23

## Context
Only storyboard edits could be undone in any order. An applied decision could not be taken back on its own. Any change of
`edits.json` ran 21 of 26 stages again, and so did taking it back. [The plan](../plans/850-undo-any-order.md) has the
places where edits were stored and the measured keys.

## Decision
- **The edit log is the history.** `<take>/edit-log.ndjson` gets a row for each decision, whoever wrote it. An undo is a
  row as well and may undo several. A named version is a row with a name. `edits.json` is written from the log.
- **Dependencies are recorded with the change** (`needs`) and checked again at each undo. The answer names the later
  changes and nothing happens without a yes.
- **A stage declares the sections of `edits.json` it reads,** and only these are in its key.
- **The storyboard is in the same history,** with its answers, edits and versions. An approved storyboard asks each stage
  for something (its pins), and only a stage whose pins changed is made again. An approval is not a row of the history: it
  belongs to a run. A change of the storyboard, an undo too, leaves the approval in place, but the next run waits for a new one.
- **Every stage keeps its earlier results** in `<run>/.stages`, found by key and checked by SHA-256.

## Alternatives
- Snapshots of `edits.json` for each step: undoing one older change would lose the later ones.
- A second store for undo beside the log: two truths after a crash.
- Only the range cache: it holds pieces of the picture, and the cut, sound, graphics and render would still run.

## Consequences
- A run folder grows by up to 20 GB of earlier results (`RUSHES_UNDO_CACHE_GB`).
- The keys of the stages that read edits change once, so the first run after the update makes those stages again.
- An edit in the log can be ahead of `edits.json` while a run reads the file. Whoever opens the take next writes it.
- A stage that reads a new section has to declare it. A test compares the declarations with the code.
