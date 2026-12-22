# Log a folder of rushes and find a line

Before you edit, find out what you shot. `rushes log` reads every video in a folder (not its subfolders) and writes
one page about them. Nothing leaves the computer.

```bash
rushes log ./rushes                                 # writes ./rushes/_rushes/log/log.md and log.json
rushes log ./rushes --find "plug in the camera"     # clip and time range of a spoken phrase
rushes log ./rushes --json                          # the same entries as data (an agent's dossier)
```

## What each clip gets

- **Length**, and where its transcript came from.
- **Speech**: words, speaking time, words a minute and the most frequent content words.
- **First and last spoken line.**
- **Pauses** of 1 s or more between words: how many, and the longest three with their times.
- **Repeated attempts**: a sentence restarted by one of the next two, by the same rule as the retakes stage
  (`retakes.min_shared_words`, `retakes.filler_words`, `retakes.editor_phrases`).
- **Probable mishearings**: a word heard once in the whole folder that is spelled almost like a word heard three
  times or more ("pipelime" beside "pipeline"), and words the aligner could not hear (`transcribe.align`).
- **Shake**: frame-to-frame jitter beyond a smooth camera path, in % of the frame width, read at 5 frames a second.
  A still camera or a steady pan reads 0; 0.6 % or more is flagged `shaky`.
- **Tilt**: the angle of the strongest straight edges near level or plumb (a horizon, a door frame), from 8 frames.
  Positive means the picture is turned clockwise; 2 degrees or more is flagged `tilted`. Footage with no straight
  edges has no tilt reading.

## Transcripts

A subtitle or words file next to a clip is its transcript: `<clip name>.srt`, `.vtt` or `.json` (the
`transcript.json` format). Without one, the transcribe stage's recogniser runs on the clip's sound with the profile's
`[transcribe]` and `[asr]` settings (`--profile`, `--set` and `--hardware` work as for `rushes run`). With no recogniser
installed the clip is logged without speech, and the page says why.

## Run it again

Each clip's entry is kept in `_rushes/log/clips/<clip>/`. A second run measures only the clips whose file or
transcript changed, or all of them when a transcribe or retakes setting changed. `--find` reads `log.json` only, so it
answers in well under a second; run `rushes log <folder>` again after adding clips.

## Not yet

Finding a shot by what it shows (a local vision model describing frames) is not part of the log yet.
