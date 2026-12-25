# Copy the look of a video

Issue [#1049](https://github.com/jordanallenlewis/rushes/issues/1049). A person gives one finished video. Rushes reads its look on
their computer, asks about what it cannot read well, and writes a normal profile. How to use it:
[copy a look](../how-to/copy-a-look.md). Code: `src/rushes/look/`.

## Decisions

1. **A manner, never material.** The reading holds numbers and words. No picture, sound, text, font or file name of the video is
   stored. The letters are matched to a free face that comes with Rushes, and that face is named.
2. **By rules, on this computer.** Nothing is sent. What the text says is never read: letters are found by their shape.
3. **Unsure is a question.** Every value has a confidence. Under 0.7 it is asked and stays out of the profile until answered.
4. **The result is a profile.** No new settings and no second path through the edit. It can be changed, shared and undone like any other.
5. **The edit is judged from its finished picture.** The same reader reads the edit; settings that were written prove nothing.

## What is measured

A video up to 2 minutes is read whole, a longer one in 8 pieces of 15 s from start to end: 5 looks a second at 540 lines, then up to
14 phrases again at up to 1080 lines.

| Part | How | Sure when | Settings |
|---|---|---|---|
| Captions or large words | captions share one baseline; large words change place and mix sizes | many phrases, all of one kind | `graphics.type.where`, `captions.mode`, `captions.burn` |
| Letters | widths of upright and level strokes at one size: thin level strokes mean serifs; thick upright ones, bold; narrow letters, a poster face; the lean, italics | far from the line between two kinds, all lines agree | `brand_values.font`, `captions.bold`, `graphics.type.fonts` |
| Capitals | letters of one height only | all lines agree | `captions.case` |
| Size, place, lines | height of a capital, baseline, letters in a line | little spread | `captions.size`, `.position`, `.lines`, `.max_chars`, `.show`; `graphics.type.size`, `.side` |
| Colours and their job | colours in the middle of the strokes, grouped as an eye would; the second one has the job "word being said" when it moves along a standing line | in most phrases; faded ink is no colour | `brand_values.text_color`, `.accent_color`, `captions.highlight` |
| Ground and paper | what lies behind the words; pictures mostly in one flat colour | most pictures agree | `graphics.type.dark`, `scenes.paper`, `brand_values.card_color` |
| Outline and box | brightness from the letter outwards | only where the picture behind is light enough to show it | `captions.outline`, `captions.box` |
| How words come in | each letter's strength per frame, and where the row stood before | most of 8 phrases agree | `captions.animate`, `graphics.type.entrance` |
| Shape, bars | size; edges that are black in every picture | not on a dark drawn ground | `render.width`, `render.height` |
| Camera, pace | hard cuts; two shots of one scene at two sizes; slow moves inside a shot | filmed, not drawn | `moves.style`, `style.targets` |
| Music, hits | level and spectrum in the pauses of the voice; a strike in the treble at a cut | clear tones or clear noise; 3 cuts or more | `sound.music`, `.music_under_db`, `.sfx*` |

Text that is there all the time (a camera's clock, a name in a corner) is left out.

## The match

`rushes style-match <take> --look` reads the finished edit and compares 13 parts. A trait that nearly every video has counts a
quarter when both have it. A part that could not be told in one of the two is shown and not counted. What the person chose
differently, and what Rushes has no setting for, is named with the reason and not counted.

Measured on five made references in unlike looks, each used to edit the bundled sample:

| | Score |
|---|---|
| A reference against itself | 100 |
| Two different references | 6 to 38 |
| An edit against its own reference, on-purpose differences left out | 93 to 100, always the highest of the five; an edit of another reference gets 63 at most |
| The same without leaving them out | 49 to 99; the edit of the dark-on-light reference (49) is then nearer to another one (63) |

These references are drawn, so they are cleaner than real videos. No person has yet picked references from results alone.

## What Rushes cannot express yet

Said to the person as "not possible yet", with what happens instead:

- dark words on a light ground: large words stand on a dark shade, so they take the light colour;
- large words smaller than the usual size: they are set a little larger, so that every word can be read;
- large words that are there at once or move into place: they sharpen where they stand;
- a second colour for the big word of a large block; large words in capitals;
- captions that build up word by word, or stand beside the middle;
- black bars.

## What is not read yet

Said to the person each time: who is in the picture, how large and on which side; the order and length of the parts; soft changes
between two pictures. Also not built: asking a connected AI service about pictures. It would need the person's yes for each video and
would only fill in rows, with a confidence of its own.
