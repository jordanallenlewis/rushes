# Copy the look of a video

Issue [#1049](https://github.com/jordanallenlewis/rushes/issues/1049). A person gives one finished video. Rushes reads its look on
their computer, asks about what it cannot read well, and writes a normal profile. How to use it:
[copy a look](../how-to/copy-a-look.md). Code: `src/rushes/look/`.

## Decisions

1. **A manner, never material.** The reading holds numbers and words. No picture, sound, text, font or file name of the video is
   stored. The letters are matched to a free face that comes with Rushes, and that face is named.
2. **By rules, on this computer.** Nothing is sent. What the text says is never read: letters are found by their shape.
3. **Unsure is a question.** Every value has a confidence. Under 0.7 it is asked and stays out of the profile until answered. How
   sure a value may be is set from [the table below](#how-often-it-is-right), not from how clean the measure looks.
4. **The result is a profile.** No new settings and no second path through the edit. It can be changed, shared and undone like any other.
5. **The edit is judged from its finished picture.** The same reader reads the edit; settings that were written prove nothing.

## What is measured

The words of a video up to 2 minutes are read whole, of a longer one in 8 pieces of 15 s from start to end: 5 looks a second at 540
lines, then up to 14 phrases again at up to 1080 lines. Its shots and camera are followed for up to 8 minutes, at its own rate and in
small pictures. Pictures come one at a time, so the memory does not grow with the video: an hour took 76 s and 450 MB on 4 cores.

| Part | How | Sure when | Settings |
|---|---|---|---|
| Captions or large words | captions share one baseline; large words change place and mix sizes. A row is writing when its shapes stand on one foot, at two heights, drawn with one pen in one or two colours | many phrases, all of one kind; "no words" only in a picture sharp enough to show them | `graphics.type.where`, `captions.mode`, `captions.burn` |
| Letters | widths of upright and level strokes at one size, and feet on the baseline: thin level strokes and feet mean serifs; thick upright ones, bold; narrow letters, a poster face; the lean, italics | far from the line between two kinds, all lines agree, strokes over two edge widths thick | `brand_values.font`, `captions.bold`, `graphics.type.fonts` |
| Capitals | letters of one height only | all lines agree | `captions.case` |
| Size, place, lines | height of a capital between the half-strength points of its edges, baseline, letters in a line | little spread, sharp edges | `captions.size`, `.position`, `.lines`, `.max_chars`, `.show`; `graphics.type.size`, `.side` |
| Colours and their job | colours in the middle of the strokes, grouped as an eye would. What an edge shuts in between the letters has the colour of the picture over and under it and is left out. The second colour has the job "word being said" when it moves along a standing line | in most phrases; strokes thick enough to hold a colour of their own | `brand_values.text_color`, `.accent_color`, `captions.highlight` |
| Ground and paper | what lies behind the words; pictures mostly in one flat colour | most pictures agree | `graphics.type.dark`, `scenes.paper`, `brand_values.card_color` |
| Outline and box | brightness from the letter outwards | only where the picture behind is light enough to show it; a faint box is asked | `captions.outline`, `captions.box` |
| How words come in | each letter's strength per frame, and where the row stood before | most of 8 phrases agree | `captions.animate`, `graphics.type.entrance` |
| Shape, bars, frame, split | size; edges of one colour in every picture; one line from edge to edge between two pictures | a frame of another colour than the picture; a split that stays through a change | `render.width`, `render.height` |
| Changes | a jump of the picture; a dissolve is halfway the mean of both sides; a dip has a moment of one colour | most changes agree | `transitions.broll_in`, `.broll_out`, `.layout` |
| Camera, pace | at each jump both sides are matched: one scene at two sizes is a step closer, from 8 % on. Within a shot the size is followed from second to second | filmed, not drawn, and the shot could be followed | `moves.style`, `moves.close_up`, `style.targets` |
| Order | filmed and drawn parts one after the other, for a video of up to 2 minutes | told, not set | none |
| Music, hits | tones against noise in the pauses of the voice; how a change of the picture sounds against all other moments | clear tones or a steady room; 3 changes or more | `sound.music`, `.music_under_db`, `.sfx*` |

Text that is there all the time (a camera's clock, a name in a corner) is left out: the same letters in the same place.

## How often it is right

`python -m tests.look_set` makes videos with known values and reads them. Two programs draw the words (Pillow, and libass through
ffmpeg), two make the scenes, and the sounds come from two voices and two makers of music. The grounds are flat colours from black to
white, busy drawings and public-domain footage; some copies are small or blurred; wide and upright. The reader was made with four sets.
The table is of a fifth, with other colours, grounds and texts, read once after the last change to the reader.

<!-- table -->

Pace, steps and pushes are never sure in the clips with words, because those last under 10 s; the scenes judge them.

"Right" means: colours no further than an eye would call the same (14 in CIE76), sizes within 15 %, places within 2 % of the height,
levels within 4 dB, everything else exactly. The unit tests read a few of these clips, the end-to-end tests a third.

What it does not show: these videos are made, not published ones; the footage is without people; all words are English.

## The match

`rushes style-match <take> --look` reads the finished edit and compares 14 parts. A trait that nearly every video has counts a
quarter when both have it. From the whole, 30 % is taken off for what unrelated videos agree on by chance. A part that could not be told
in one of the two is shown and not counted, and so is a question nobody answered. What the person chose differently or changed later in
the profile, and what Rushes has no setting for, is named with the reason and not counted. With less than half of the look left to
compare there is no score.

<!-- match -->

No person has yet picked references from results alone.

## What Rushes cannot express yet

Said to the person as "not possible yet", with what happens instead:

- dark words on a light ground: large words stand on a dark shade, so they take the light colour;
- large words smaller than the usual size: they are set a little larger, so that every word can be read;
- large words that are there at once or move into place: they sharpen where they stand;
- a second colour for the big word of a large block; large words in capitals;
- captions that build up word by word, or stand beside the middle;
- bars, a frame round the picture, two pictures beside or over each other;
- the order of filmed and drawn parts: a recording keeps its own.

## What is not read yet

- **Who is in the picture, how large and on which side.** Said to the person each time. It needs the face model, which is an optional
  download, and there are no freely licensed clips of faces here to measure how often it would be right.
- **A connected AI service that looks at pictures** and names what the measures cannot. It would need the person's yes for each video,
  and would only fill in rows, with a confidence of its own, measured like the others.
- **Wipes, slides and other changes with a movement of their own** count as cuts or not at all.
- **Music as loud as the voice, or drums alone,** is asked about.
