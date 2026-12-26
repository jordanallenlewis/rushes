# 0029: A video from an idea starts as recordings, one per line

## Status
Proposed.

## Date
2026-12-26

## Context
A person wants a finished video from one sentence and has no recording ([#904](https://github.com/jordanallenlewis/rushes/issues/904)).
Everything in Rushes begins with a recording and its words: the storyboard, the approval, the drawn scenes, the captions,
the checks. Every piece of the video has to be replaceable, with and without an agent.

## Decision
An idea becomes a script, and every line of the script becomes a small recording: a voice over a plain ground, with its
words beside it. From there the video is an ordinary project.

- The script (`script.json`) holds only what must be known before there is a recording: the words and what is wished for
  over them. The storyboard stays the one plan of the video.
- A storyboard made from a script takes its parts from the script. No model cuts, reorders or renames them.
- One file per line, with a number that never changes. A part of the storyboard is known by its file and time, so another
  line can change without touching it.
- A number or a name that is not in the person's words needs a source, and a model cannot give one.

## Alternatives considered
- **A plan of its own for videos from an idea**, with its own page and render. It would repeat the storyboard, the approval
  and the checks, and drift away from them.
- **One narration file for the whole script**, as `rushes voiceover` writes. A longer first line would move every later part, and
  the edits and approvals made on them would be lost.
- **No sound file, only planned times.** The cut, the captions and the checks all measure the sound.

## Consequences
- Every tool for recordings works on such a project, and the person can swap any line for a real one.
- A line without a voice service is a silent recording with its words on the screen.
- A project of many lines has many small files.
