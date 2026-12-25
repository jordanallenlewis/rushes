---
name: talking-head
description: Edit one talking-head take end to end with Rushes, from the raw take to a finished, QA-passed video uploaded privately. Use when a person speaks to camera in a single take (a vlog-style update, a lesson, an announcement) and wants the finished video. Do not use it for screen recordings, two-camera podcasts, gameplay, vertical shorts or voice-over essays (use the general `rushes` skill and that format's style), or to change Rushes itself.
---

# Edit a talking-head take

You drive Rushes from the shell. You change the edit only through the take's `edits.json` or a style key. Never
edit Rushes source code to fix one video. Every command below takes `--help`.

## 1. Check the machine

```bash
rushes doctor --json
```

Read `data.suggested_hardware_profile` and `data.best_tools`. CPU always works. If transcription is missing, install
`pip install "rushes[asr]"` or put a `transcript.json` beside the media. Tell the person about any tool that is
missing and what the video goes without.

<a id="2-choose-the-profile"></a>

## 2. Choose the style

```bash
rushes style explain talking-head --keys cut captions audio
```

Use the built-in `talking-head` style. If the person wants a lasting change to their format (for example their
show's look of captions), make their own style once and use it from then on:

```bash
rushes style new my-show --extends talking-head
rushes style validate my-show
```

## 3. Run

```bash
rushes run ./take --style talking-head --json
```

`./take` is the folder with the media. Output goes to `./take/_rushes/talking-head/`: decisions in `work/`,
deliverables in `out/`. Exit code 0 means every stage and the QA gate passed. On failure the JSON envelope has
`error.kind`, `error.stage` and `error.fix`: do the `fix` first.

## 4. Read the QA verdict

```bash
rushes qa ./take --style talking-head --json
```

`data.pass` is the verdict. `data.failed` lists the gates that failed and `data.warned` the ones to look at. Each
gate's measured value and limit are under `info` in `out/qa.json`. Then read, in this order:

| File | What it tells you |
|---|---|
| `work/transcript.txt` | what was said, with sentence ids |
| `work/flags.json` | sentences flagged as retake, filler or editor talk, and why |
| `work/edl.json` | the kept pieces, `cut_sentences` and the runtime |
| `out/features.json` `tools` | which tool did each job; a `fallback` row has a `fix` |
| `out/contact.jpg` | one picture of the whole master |

For a closer look at each cut: `rushes review ./take --style talking-head --json` writes `out/review/`.

## 5. Fix with data, then re-run

| Problem | Fix |
|---|---|
| A sentence that should go is kept | `./take/edits.json`: `{"cut": [12]}` (ids from `transcript.txt`) |
| A sentence that should stay is cut | `{"keep": [7]}` |
| Chapter titles | `{"chapters": [{"id": 0, "title": "Intro"}]}` |
| A name or term is spelled wrong | style `transcribe.vocabulary` (heard right) or `lint.proper` (spelled right) |
| Pauses too long everywhere | style `cut.max_pause`; try it first with `--set cut.max_pause=0.5` |
| Scan found a secret or personal data | cut that sentence in `edits.json`; never turn the scan off |

Write `edits.json` with `"schema": "rushes.edits/2"` so a misspelt field is an error, not ignored. Then re-run
`rushes run ./take --style talking-head --json`; only the stages the change touches run again. If it exits 2, the file or the style is
wrong: read `error.message` and fix the key.

## 6. Show the person, then stop or go on

Before anything is published, show the person:

- the runtime and what was cut (`work/edl.json` `cut_sentences`, with the sentence text);
- `out/contact.jpg` and the path to the master in `out/`;
- the title, description and chapters in `out/meta.json`;
- any gate that failed and any tool that fell back.

Ask them to approve. Stop and ask instead of guessing when a gate still fails after two targeted fixes, when a fix
would cut something they said matters, or when the scan flags something on screen or in speech. Report the gate, its
value and what you tried.

## 7. Publish privately

Only when the person asks for an upload. Dry-run first and show them the request:

```bash
rushes publish ./take --style talking-head --dry-run
rushes publish ./take --style talking-head
```

The upload is private, and Rushes reads the privacy back. Publishing stays private unless the person explicitly asks
for unlisted or public in this task; only then pass `--privacy unlisted`, or `--privacy public --confirm-public`.

## Rules

- Never edit Rushes source code, and never delete the take's own media. Rushes writes only under `_rushes/`.
- Every model suggestion is checked by code; do not bypass that check.
- A job done by a fallback while its tool is ready (`out/features.json` `tools`) is not finished: do the `fix`.
