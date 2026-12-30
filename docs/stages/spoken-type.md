# spokentype

**Layer:** picture, after the chapter strip and before captions. Off by default (`graphics.type.where = "off"`).

## What it does

Only confirmed English uses large type. In [other languages](../how-to/languages.md), or when Rushes
is unsure, the words stay in the regular captions.

Sets the words a person says as large type beside them. The speaker is framed to the side they do not look towards, the
other side falls into shade, and every word sharpens into its final place as it is said. Nothing moves afterwards.

- **Which sentences.** `where = "all"`, or `"key"`: at most a third, the ones `work/salience.json` scores highest. The
  scores come from rules, and from a language model where one is set up. Automatic blocks show a whole sentence or leave
  it to the captions.
- **Which word is large.** Rules (`rushes.bigtype.words`): a figure, an absolute or a comparison, a negation, a word set
  against another ("not the money, the *people*"), the end of the thought, a word the speaker stretches. It is 2 to 3 times
  as large as the rest. At most one in a block, and one in a sentence unless another figure or contrast asks for it. Lines
  keep names such as "Bank of America" and "Johnson and Johnson" together in one size. They also keep numbers such as
  "two thirds", "one hundred and ten" and "twenty one miles" together. False starts and a closing "right?" are left out.
- **Where.** The place is searched over every frame the block shows: clear of the cut-out (without one a quick,
  coarse cut-out made only for this, in B-roll too, and where its engine is not installed a head and shoulders round every
  face and whatever moves in a still shot, and the cut-out can still miss part of somebody in dark clothes in a dark picture), clear of text the footage itself shows (a clock, a counter, a sign), and only where the shaded picture leaves enough contrast. Where all words together have no place they are tried as two blocks; where that fails the sentence stays with
  the captions and `work/type.json` says why.
- **Far-off faces and two people.** The shots of a chosen sentence are looked at again, enlarged: a small face is still
  framed, and a second person is noticed. Between two people with a fifth of the picture between them the words stand there.
- **The final check** measures the letters in the finished video at full size and at 360 pixels wide. If a block covers
  somebody or is hard to read, Rushes tries one more render. An automatic block leaves its sentence to the captions.
  For a block you edited in the storyboard or Review, Rushes looks for another place. If none is clear, the captions
  keep your wording and `type.json` says why. Changing the insert, its starting frame or its contents gives the words
  another try.
- **The shade** follows the soft cut-out when `matte.enabled` is on: it starts behind the head and falls partly on the
  dark side of the person. Where the recording ends beside the words, everything goes into the dark, an outstretched arm
  too. Without a cut-out it is a long gradient that stays clear of the face. Over footage, or with several
  people in the shot, it comes in from the side the words stand at and is only as deep as the words need. The light stays
  on the people; over text that is part of the picture the shade runs evenly.
- **Pauses.** With no block for more than 1.2 s the light slowly comes back, all of it in a pause of 3 s, and goes again
  before the next word. In shorter pauses it stays, so it never pumps. In a wide frame the speaker keeps their place for
  up to 4 s; after that, and in an upright one after 1.4 s, the whole picture glides back.
- **Cuts.** Shots of the same framing in a row share a side, a size and a place for the face. A scene starts and ends on a
  cut when one is near, else it glides over in less than a second.

`work/type.json` (`rushes.type/1`) is the one record of words, sizes, lines, places and frames. The render reads the framing
from it. Each block ends by the frame the next begins. Burned captions return after the block leaves, and the SRT and
VTT files stay complete. The `large_type` check requires 4.5:1 contrast on every frame where a word has settled,
including during camera moves. It also checks that words stay clear of faces, hands and text in the footage.

It is left out of Shorts, and stays away from cards, drawn scenes, full camera beats and screen
recordings: a drawn scene fills the frame, so the captions say what is said meanwhile.

## Profile keys

```toml
[graphics.type]
where = "key"          # off, key, all
fonts = "editorial"    # editorial, contrast, clean, poster
size = 1.0             # times the usual size
colour = ""            # "#rrggbb"; empty: warm white
side = "auto"          # auto, left, right: where the words stand
dark = 0.85            # how deep the shade is, at least; deeper only where the words need it
max_zoom = 1.45        # the closest the speaker is framed
entrance = "words"     # words: as they are said; line, none: a block at once
```

| Fonts | Running words | The word that matters |
|---|---|---|
| `editorial` | Instrument Serif | Instrument Serif Italic |
| `contrast` | Inter Medium | Instrument Serif Italic |
| `clean` | Inter Medium | Inter Bold |
| `poster` | Inter Medium | Anton |

## Change one block

`type` in the take's `edits.json`, by the take time of the block's first word (`at` in `work/type.json`):

```json
{"schema": "rushes.edits/2", "type": [
  {"t": 84.21, "text": "It never stops", "big": 1, "lines": [2, 1], "size": 1.1, "place": [0.3, 0.4], "shift": -0.1},
  {"t": 91.02, "off": true}
]}
```

`shift` moves the whole block in time, as far as the blocks beside it leave room. `words` says how many words the block takes, `big = -1` sets none of them large. The final check can move a block if the place you chose is unsafe.

## In the storyboard

The storyboard plays the large words before anything is rendered (`rushes.storyboard.large_type`). The same functions
choose the sentences, the sizes, the lines and the places, from the light copies instead of the recording, and the page
draws the result with the same fonts and times. It keeps them in `work/storyboard/type.json`.

- **Approve** keeps each block in the place you saw. If the full picture needs a different place,
  `work/followed/spokentype.json` records the change.
- **Change** a block under "Large words" of its part: the text, the big word, line breaks, size, place, time, or captions
  instead. Each change is one entry of the history and can be undone.
- Without a face finder the sketch cannot tell where people are. Then the page says so and the finished video places the
  words itself.
- The sketch has no soft cut-out, so its shade stays clear of the head where the finished one falls partly on it. A block
  changed later in Review wins over the storyboard.
