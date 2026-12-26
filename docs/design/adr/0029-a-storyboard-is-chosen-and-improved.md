# 0029: A storyboard is chosen among several and improved until a written bar is met

## Status
Proposed.

## Date
2026-12-26

## Context
A storyboard was one idea with its faults taken out: one plan, then at most 12 looks that each named one fault and one small
repair ([#1142](https://github.com/jordanallenlewis/rushes/issues/1142)). It could never try another point, another beginning
or another order, and it handed over whatever was left. Making it again put the rules' sketch in the place of a finished one.

## Decision
- **Breadth first.** Beside the plain story the model names other ways to tell it: whole running orders with another point,
  another opening and another order. Code measures the difference in all three, asks once more for what is the same, and turns the runs into a plan that keeps every
  rule of a storyboard (`ideas.py`). What cannot be played is refused with the reason. Where a short
  recording holds no more, an idea that is new in two of the three counts, and the storyboard says so.
- **A blind comparison.** Every pair is shown in both orders to somebody who gets only what a finished video gives: title,
  words, what its pictures are called, times, and what the maker wants from it. No part numbers, no reasons, not which one is new. A win takes three of four answers (`judge.py`).
- **The winner takes over** what the others do better, if that version wins too.
- **Rounds with fresh eyes.** Four readers begin from nothing each time: a stranger with the first quarter of a minute, an
  editor, a check of every statement against the recordings, and one for the pictures. A finding names a beat and words that
  are in it; a score is none. Repairs may make the beginning, the order or the point anew. After a miss the next round goes
  another way, and when every way has lost, some new ideas are tried.
- **A bar in plain words** (`judge.BAR`). It ends when a full round finds nothing that matters. When the time, the rounds or
  the ideas are used up first, the storyboard says what is still weak and asks at most two questions.
  Before it ends, what the editor called a small detour is tried without once.
- **Never worse.** `proposal.json` is the best version so far at every moment. Only a version that wins takes its place, also
  against the storyboard from before and against one another session made meanwhile (`best.py`). The winner of the ideas
  then gets its pictures, titles and reasons, and is compared once more: finished, it must beat the storyboard from before, and
  where there was none it must be no worse than its words alone (a tie, or no answer, lets the first storyboard have its pictures). Otherwise it goes on without the new pictures. Another purpose, style or
  recording is another question and starts anew.
- **The model decides how it is asked.** One with little room gets one idea, one fault and a few parts at a time. What was not
  done is written down.

## Alternatives
- A score per version: a model's score of its own work moves with the wording and says nothing about which video is better.
- Showing the judge the recordings: it then judges the choice, not the video, and favours what holds more of them.
- More small repairs: they never leave the first idea.
- A fixed number of rounds: too many for a good first idea, too few for a hard one.

## Consequences
- It costs more. Measured on ten recordings of two to three and a half minutes with a model that is not on this computer: 43 to
  189 questions against 16 to 41 before, and 2 to 7 minutes until it is ready against 2 to 3. A first version could be played
  after 2 to 5 seconds, as before.
- It is better, not always. The same ten recordings, which nobody had worked with before, were judged blind by two other models:
  6 won, 1 lost, 3 even.
- The rules still hold: whole sentences, no answer before its question. An idea keeps at least 60 % of what can be used when
  no length is asked for. A repair may take out up to 35 % of what plays, as before, and has to win for it; however many
  there are, half of what can be used stays. Small detours may cost a fifth.
- A title or a line that is not true is mended by a comparison in which the judges are told what the recordings say. A written
  reason, which nobody who watches the video sees, is mended without one.
- With a text-only model the pictures are judged by their names, and the storyboard says that nobody saw them. A name such as
  "Slide3" says nothing: nobody guesses then. That the slide is missing stays a weak point, and the maker is asked which one it is.
  Guessing by the number put nearly every slide one place too early, because the first one was a title.
- A comparison that knows a picture only by its name takes the wrong slide for the right one. To measure, the judges of
  `scripts/bench_storyboard_pairs.py` get what is really on each picture (`pictures.json`).
