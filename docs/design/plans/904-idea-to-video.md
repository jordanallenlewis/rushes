# From one sentence to a finished video

Issue: [#904](https://github.com/jordanallenlewis/rushes/issues/904). Decision:
[ADR 0029](../adr/0029-an-idea-becomes-recordings.md). How to use it: [idea.md](../../how-to/idea.md).

## The idea in one line

A script is written, each of its lines is spoken into a small recording of its own, and from there everything Rushes
already does with recordings goes on as it is: storyboard, approval, drawing, sound, render, checks.

```text
one sentence -> script.json -> line-0100.mov, line-0200.mov ... -> storyboard -> approval -> run -> video
 (person)      (director)     (voice)                           (rushes storyboard)        (rushes run)   + vertical cut + still
```

## What is there and is used as it is

| Layer of the issue | What does it | New |
|---|---|---|
| Director | the connected agent program over `rushes mcp`; or `rushes.llm.ask_tiers` (local first); or the person | the tool `rushes_idea`, one question to a model |
| Plan | the storyboard document, its page, its edits, its approval | a storyboard made from a script takes its parts, order and pictures from it instead of asking a model |
| Voice | `rushes.generate.voice`, every provider | nothing |
| Drawings | drawn scenes (`rushes.scenes`), icons or made pictures | a line can say what is drawn on which word |
| Titles and words | large type, captions | a style that turns them on |
| Made pictures | `rushes.generate.image` | a line can ask for one |
| Own and found pictures | files in the project, laid over a part by the storyboard; "shot needed" | a line can name one, or ask for one |
| Music, sound, assembly, render | the steps of `rushes run` | nothing |
| Checks | `qa`, `storyboard_match` | the check of the script |
| Computers | the scheduler of `rushes run` | nothing |

## The script

`<project>/script.json` (`rushes.script/1`): the person's sentence, a title, the point, and lines. A line has a number that
never changes and is never used again, the words that are said, why it is there, and what is seen:

| `picture.kind` | What is seen |
|---|---|
| `auto` | what the words name is drawn; where they name nothing, the words stand large |
| `words` | the words, large |
| `drawn` | the pictograms named in `show`, each on its word, or a whole scene document |
| `file` | a picture or clip in the project |
| `make` | a picture the image service makes from `say`; without a service the storyboard asks for the shot |
| `find` | the storyboard asks for the shot: film it, find it or make it there |

The script is no second storyboard. It holds what has to be known before there is a recording: which words are said. Order,
length, cuts, what is left out, and any later change of a picture belong to the storyboard.

When the lines are spoken, the script they were made from is kept beside them (`_rushes/.idea/made.json`). Storyboard,
drawings and
video follow that one, so a change nobody has seen on a storyboard is never rendered.

**One recording per line** is what makes every piece replaceable. A changed line is spoken again; the others keep their
file, and so their part of the storyboard, its edits and its approval. A person can put a recording of their own in the
place of any line. The run joins the lines with `ingest.clips`, which exists.

## Who writes it

1. A person, line by line. No AI service is needed for anything.
2. The agent program the person connected. It sends the whole script; Rushes checks it.
3. A model through `rushes.llm` (a local one by default), in one question with a schema and a check.
4. Rules, when nobody answers: the person's own sentence, taken apart. Nothing is added to it, and Rushes says so.

**Facts.** The person is their own source. A number or a name somebody else brings in needs a source beside the line. A model
that writes the script cannot give one, so
it cannot bring in a number at all. A person or an agent can. The source is shown on the storyboard as the reason of
the part.

## Where it stops

The level (`review.level`) decides: hands-on after the script and after the storyboard, guided after the storyboard, hands-off
not at all. A script that fails its check stops everywhere, before anything is spoken.

## Other shapes

The vertical cut is a second run of the same recordings and the same storyboard in the style `<style>-tall`. It takes the
approval over only when every part of it is the part that was approved. The still is the last frame of the best drawing, from
the layer
itself, so no caption lies on it.

What is approved about such a part includes its words, its picture and the sound that says it, since its file keeps its name when
they change. Edits that hang on the old words or their times are taken back, and Rushes says so.

## What stays open

- With no writer (no person, agent or AI service) one sentence is a video of one line. A few scenes need somebody who writes them.
- An agent may approve the storyboard of a project it started, which is the rule of the agent connection. `--sign-off none` keeps it
  with the person.
- What a model wants to be seen over a line is used when an image service is there. Without one the line is drawn or set large, and
  the wish is not kept.
- Texts without spaces between the words are a caption on the plain ground.
- When more than about seven lines go in at one place, one after the other, all lines get new numbers, and the edits made on them in
  the storyboard start over. Rushes says so.
- A quick preview of several voices, looks or scripts next to each other for hands-on work. The storyboard asks its own
  questions with options; for voice and look there is one choice, which can be changed.
- Speaking lines and making pictures on paired computers. The steps of `rushes run` already go there.
- A screen recording as a maker. A person can lay one over a line as a file.
- A short loop.
- In the studio: other words for a line, and everything the storyboard changes. A new line, a line of your own voice and the
  pictograms of a line are changed in the terminal or by the agent.
- The rules that find things to draw read English. In another language the words stand large.
- Clips made by a model and footage from public libraries are not asked for by a script. They belong to the storyboard: a
  line with
  `make` or `find` leaves its "shot needed", which is what such tools fill.
- A model as the director is proven against a stand-in server that speaks the real protocol, not yet with a real model. How well
  a small one writes is not known.
- Every line looks alike in one style: pictograms or large words. Real pictures need an image service or the person's files.
- Word times inside a line are estimated unless the word aligner is installed, as for `rushes voiceover`.
