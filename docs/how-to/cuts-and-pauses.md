# Set the cuts and the pauses

Rushes takes out failed starts, fillers and long waits. This guide shows how to make the cut tighter or looser, how to
keep or remove a sentence or a word, and how to take a change back.

## See what was cut

```bash
rushes run my-take --taste talking-head --to cut
rushes review-pack my-take --taste talking-head
```

The log says how much is left:

```text
retakes: 4 sentences flagged {'retake': 2, 'filler': 1, 'editor': 1}
cut (words): 6 pieces, 51.0s -> 32.6s, 4 sentences cut, 0 chapters
```

`my-take/_rushes/talking-head/work/draft/review.md` lists every piece that stays and every sentence that went, with the
reason ("you said it again later", "only filler words"). To see and hear it, use the studio's
[Review](gui.md#play-and-change-the-edit-before-it-is-made) or [a draft](draft.md).

## Make the pauses shorter or longer

`cut.max_pause` is the longest wait that stays as you spoke it. In `talking-head` it is 0.9 seconds; `vlog` leaves
1.1, `short-vertical` 0.45. A longer wait is shortened:
a little stays after the last word (`post_roll`) and before the next one (`pre_roll`).

```toml
[cut]
max_pause = 0.5
pre_roll = 0.15
post_roll = 0.2
```

These lines go in [your own taste](first-run-profile.md#make-a-profile). Try a value for one run first:

```bash
rushes run my-take --taste talking-head --set cut.max_pause=0.5 --to cut
```

After an important line a pause may last up to `key_pause` (1.1 seconds), whatever `max_pause` says. A line counts as
important when it asks something, ends with a colon, or a pause and a stressed word follow it. Someone who speaks slowly has
many of these, so lower `key_pause` too. The sample take is 32.6 seconds long with the defaults, 32.5 with `max_pause` at
0.5, and 29.4 with both at 0.5. A wait in which something much louder than your voice happens stays in too;
set `loud_moments = false` to close it.

## Keep or remove fillers

`talking-head`, `short-vertical`, `screen-tutorial`, `news-explainer` and `voiceover-essay` remove "um", repeated words
and false starts inside a sentence. The other tastes keep them. To keep them all:

```toml
[cut]
fillers = "keep"
repeats = "keep"
false_starts = "keep"
```

With an approved storyboard, a broken-off start that it did not show ("a fi- It's the fifth") is cut all the same; a
broken-off "not" stays. To keep such a start, name it under `keep_trims` in `edits.json`.

If you lean on a word, add it: `filler_words = ["basically"]`. Removing fillers needs the exact place of every word,
which works in English with [the speech tools installed](words-and-names.md#install-speech-recognition). Without them
these words stay, and the run warns you. A filler that runs into the next word also stays.

## Keep or cut a sentence

Take the number of the sentence from `my-take/_rushes/talking-head/work/transcript.txt`. Write `edits.json` in the take
folder:

```json
{"schema": "rushes.edits/2", "keep": [5], "cut": [8]}
```

Then run again. A sentence under `keep` stays even when Rushes would drop it. A sentence that [the privacy
check](hide-secrets.md) drops is the exception.

To keep a few repeated sentences, put their numbers under `keep`. To keep all of them, raise the number of equal opening
words from which a sentence counts as said again:

```bash
rushes run my-take --taste talking-head --set retakes.min_shared_words=99 --set 'qa.warn_only=["pause_floor", "screen_readable", "edit_no_repeats"]'
```

The second setting is for the last check. It looks for repeated words as well, and without it the run can end with
`A repeated phrase or a false start is still in the video` ([more](failed-check.md#let-a-check-warn-instead-of-fail)).

Do not use `retakes.enabled=false` for this. It also brings back what you said to the editor, such as "let me say that
again", and sentences of filler words, such as "okay, right". An "um" still goes while `cut.fillers` is `remove`.

You can also say it. `--id` takes a name from `review.md`:

```bash
rushes thread say my-take --taste talking-head --text "remove this" --id cut:bb187e5014
rushes thread say my-take --taste talking-head --text "put this back" --id removed:a60dc490a3
```

Rushes answers what it changed, and writes it into `edits.json`. Run the take again to see it.

## Take out one word

```bash
rushes thread say my-take --taste talking-head --text "take out the raw at 0:05"
```

```text
rushes: Changed: Take out “raw” at 0:05.1. The re-run starts at cut; the stages before it are kept.
```

The time is the time in the edited video. When the word runs into the one beside it, the next run says "listen to it
there". In the studio you [click the word](gui.md#take-out-one-word-or-put-it-back).

## Keep one take of each scripted line

If you read from a script and said lines more than once, put the script in the take folder, one line of text per line:

```bash
rushes run my-take --taste talking-head --set retakes.script=script.txt --to cut
```

Rushes prefers takes that match the numbers, dates and negation in your script. It keeps the last complete take
among those matches. Set `retakes.script_pick=best` for the cleanest one. The log lists each choice and why it won.
You can [choose another take](../stages/retakes.md#the-best-take-of-each-scripted-line) in `edits.json`.

## Take a change back

```bash
rushes edits list my-take --taste talking-head
rushes edits undo my-take --taste talking-head
rushes edits redo my-take --taste talking-head
```

`undo` takes back the last change. Add an id from the list, such as `56e96724`, to take back that one and keep the later
ones. `rushes edits back my-take start` goes back to before the first change. The list starts with what `edits.json` held
when Rushes first read it, so lines you wrote before that are not in it: change those in the file. Run the take again
after an undo.

## Where next

- [Make chapters](chapters.md) from the same sentence numbers.
- [Give feedback on a draft](feedback.md) for every other kind of change.
- The stage pages: [retakes](../stages/retakes.md) and [cut](../stages/cut.md).
