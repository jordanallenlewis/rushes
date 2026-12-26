# Make chapters

Rushes divides the video into chapters, gives each a title, and lists them in the description. You can write your own,
and show the title on screen.

## See the chapters

```bash
rushes run my-take --profile talking-head --to cut
```

```text
plan: 1 chapters (rules): ['Intro']; topic 'Lands on a word' (rules)
cut (words): ... warnings: ['chapters dropped: 1 chapters (need at least 3)']
```

`plan` proposes chapters. `cut` then checks them against the rules of YouTube: at least three chapters, each at least
ten seconds long. When they do not meet the rules, none are published and the log says why. A short video such as the
sample take therefore has none.

After a whole run the chapters are in `my-take/_rushes/talking-head/out/description.txt`:

```text
Chapters
0:00 Welcome
0:13 How pauses work
0:24 The last check
```

## Get more or fewer chapters

Rushes aims at one chapter for every two minutes of speech and starts it where the subject changes. For shorter
chapters:

```toml
[plan]
chapter_every = 60
```

The lines go in [your own profile](first-run-profile.md#make-a-profile). `chapter_min_gap` is the shortest chapter
allowed (10 seconds) and `min_chapters` the smallest number (3). You can lower both, but YouTube then may not show the
list.

`short-vertical` makes no chapters. For none in another profile, set `chapters = false` under `[plan]`.

## Get better titles

Without a language model the first chapter is called "Intro" and each other title is a phrase you said in it. With a
model, the titles are written for you. Rushes asks a model server on your own computer when one is running. It asks an
online service only when you set one up: see [Models](../models.md#text-model-tier).

The model only picks where a chapter starts and what it is called. A title with a name nobody said is not used. To leave
the model out, set `llm = false` under `[plan]`.

## Write your own chapters

Find the sentence each chapter starts with in `my-take/_rushes/talking-head/work/transcript.txt`. The number in brackets
is its id. Write `edits.json` in the take folder:

```json
{
 "schema": "rushes.edits/2",
 "chapters": [
  {"id": 0, "title": "Welcome"},
  {"id": 7, "title": "How pauses work"},
  {"id": 9, "title": "The last check"}
 ]
}
```

Run again. Your list replaces all others:

```text
plan: 3 chapters (edits.json): ['Welcome', 'How pauses work', 'The last check']; topic 'Lands on a word' (rules)
```

- When the sentence was cut, the chapter starts at the next one that stays.
- Your list must meet the same rules. The last chapter here is less than nine seconds long, so the sample take needs
  `--set plan.chapter_min_gap=5` to keep it.
- To change one title, say so by its id from the review pack: see [Give feedback on a draft](feedback.md).

## Show the title on screen

A small label can appear for 3.5 seconds at the start of each chapter. It is off by default.

```toml
[chapters]
strip = true
strip_corner = "top-left"             # any corner, when the camera fills the picture
strip_screen_corner = "bottom-left"   # bottom-left or bottom-right, for a screen recording
strip_duration = 3.5
strip_style = "pill"                  # or "plain": text with a soft shadow, no background
```

Look at it in a draft, without waiting for the full video:

```bash
rushes draft my-take --profile talking-head --set chapters.strip=true
```

There is a label only when there are chapters. It stays out of the captions, and hides while a card or a B-roll clip
fills the picture. Upright videos do not get one.

## Where next

- [Set the cuts and the pauses](cuts-and-pauses.md): a chapter moves with the cut.
- [Give feedback on a draft](feedback.md).
- The stage pages: [plan](../stages/plan.md), [chapterstrip](../stages/chapter-strip.md) and
  [package](../stages/package.md), which writes the description.
