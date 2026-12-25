---
name: review-and-apply-notes
description: Apply a person's notes on a finished Rushes video ("tighten the intro", "that caption is wrong", "drop the line about pricing") by turning each note into one edits.json or profile change, re-running and reporting what changed. Use after a Rushes run has finished and someone has notes. Do not use it for the first run of a take (use the `rushes` or `talking-head` skill) or to change Rushes itself.
---

# Review a finished video and apply notes

A note becomes data: one key in the take's `edits.json` (this video only) or one profile key (every video of the
format). Never edit Rushes source code for a note. Below, `./take` is the take folder and `talking-head` stands for the
profile the run used.

## 1. Read what was made

```bash
rushes qa ./take --profile talking-head --json
rushes review-pack ./take --profile talking-head --dest ./take/_rushes/notes-before --json
```

- The QA verdict: `data.pass`, `data.failed`, `data.warned`; measured values are under `info` in `out/qa.json`.
- The plan: `work/plan.json` (chapters, topic, keywords) and `work/edl.json` (`runtime`, `cut_sentences`).
- `work/transcript.txt` gives each sentence's id and take time. The review pack (`review.md`, `review.json`) lists every
  cut, caption and graphic with a stable id and its take time. Keep this copy: it is the "before" for step 5.

## 2. Map each note to one key

Find what the note points at (a sentence id, a take time, a caption), then pick the narrowest key that fixes it.

| Note says | Change |
|---|---|
| "drop that line" | `edits.json` `"cut": [<sentence id>]` |
| "keep that line" (it was cut) | `"keep": [<sentence id>]` |
| "leave that shot out" (an edit without words) | `"cut_spans": ["main:5000-8000"]` (milliseconds of the recording); `"keep_spans"` puts a stretch in |
| "start with the line about X" | `"cold_open": <sentence id>`, or `"off"` for none |
| "that caption is wrong" | `"captions": [{"t": <take time of its first word>, "text": "the right words"}]` |
| "hide that caption" | `"captions": [{"t": <take time>, "hide": true}]` |
| "take out the uh at 1:44" | `"cut_words": ["word:main:41200-41480"]` (the word's `ref`, under `words` of its cut in the review pack); take the entry away to have it back |
| "keep that trimmed word" | `"keep_trims": ["trim:..."]` (the id from the review pack) |
| "rename the chapter" | `"chapters": [{"id": <sentence id>, "title": "New title"}]` |
| "tighter pauses in this video" | `"profile": {"cut.max_pause": 0.6}` (this take only) |
| "tighter pauses in every video" | profile `[cut] max_pause = 0.6` |
| "captions too long" for the format | profile `captions.max_chars` |
| "voice too quiet" | profile `audio.target_lufs` |

One note, one change. If a note needs a key you cannot find in `docs/profile-reference.md` or the `edits.json` table
in `docs/agents.md`, do not guess: tell the person it is not something Rushes can change yet.

For a note tied to a moment, `rushes feedback parse ./take --text "tighten this" --at 12.5 --json` proposes a change
without writing anything. Check its proposal against the table before you use it.

## 3. Write and check

Write `./take/edits.json` with `"schema": "rushes.edits/2"`, so a misspelt field is an error. Keep the entries that are
already there. After a profile edit, run `rushes profile validate my-show`. The run in step 4 checks `edits.json`
before any stage runs: exit code 2 with `error.kind` `usage` names the field and a "did you mean" fix.

## 4. Re-run

```bash
rushes run ./take --profile talking-head --json
```

Only the stages the change touches run again. On failure, do the `error.fix` first.

## 5. Compare before and after

```bash
rushes review-pack ./take --profile talking-head --dest ./take/_rushes/notes-after --json
```

Compare the two `review.json` files: `runtime`, `counts` and the decisions near each note's take time. Check that
`out/qa.json` still has `pass` true and that nothing you did not touch changed. Look at `out/contact.jpg`.

## 6. Report in plain words

For each note, one line: what the person asked, what you changed (the key and value), and what it did ("the intro is
now 4 s shorter", "the caption at 0:12 now reads ..."). Then the runtime before and after, and the QA verdict. Say
which notes you did not apply and why. Do not publish; that is the person's call.

## Stop and ask

- A note is ambiguous (which line? how much tighter?): ask, with the two or three candidates and their ids.
- A change fails QA twice: undo it and report the gate and its measured value.
- A fix would cut a sentence the scan flagged, or hide something the person said matters: ask first.
