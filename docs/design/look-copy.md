# Copy the look of a video

Issue [#1049](https://github.com/jordanallenlewis/rushes/issues/1049). A person gives one finished video. Rushes reads its look on
their computer, asks about what it cannot read well, and writes a normal profile. How to use it:
[copy a look](../how-to/copy-a-look.md). Code: `src/rushes/look/`.

## Decisions

1. **A manner, never material.** The reading holds numbers and words. No picture, sound, text, font or file name of the video is
   stored. The letters are matched to a free face that comes with Rushes, and that face is named.
2. **By rules, on this computer.** Nothing is sent. What the text says is never read: letters are found by their shape.
3. **Unsure is a question.** Every value has a confidence. Under 0.7 it is asked and stays out of the profile until answered. The
   rules that lower a confidence were set by hand until [the table below](#how-often-it-is-right) held: what is said to be sure is nearly always right.
4. **The result is a profile.** No new settings and no second path through the edit. It can be changed, shared and undone like any other.
5. **The edit is judged from its finished picture.** The same reader reads the edit; settings that were written prove nothing.

## What is measured

The words of a video up to 2 minutes are read whole, of a longer one in 8 pieces of 15 s from start to end: 5 looks a second at 540
lines, then up to 14 phrases again at up to 1080 lines. Its shots and camera are followed for up to 8 minutes, at its own rate and in
small pictures. Pictures come one at a time, so the memory does not grow with the video. Read once by
hand on 4 cores, an hour of 720p took 76 s and 450 MB.

| Part | How | Sure when | Settings |
|---|---|---|---|
| Captions or large words | captions share one baseline; large words change place and mix sizes. A row is writing when its shapes stand on one foot, at two heights, drawn with one pen in one or two colours | many phrases, all of one kind; "no words" only in a picture sharp enough to show them, in which nothing like words was seen to come and go | `graphics.type.where`, `captions.mode`, `captions.burn` |
| Letters | widths of upright and level strokes at one size, and feet on the baseline: thin level strokes and feet mean serifs; thick upright ones, bold; narrow letters, a poster face; the lean, italics | far from the line between two kinds, all lines agree, strokes over two edge widths thick | `brand_values.font`, `captions.bold`, `graphics.type.fonts` |
| Capitals | letters of one height only | all lines agree | `captions.case` |
| Size, place, lines | height of a capital between the half-strength points of its edges, baseline, letters in a line | little spread, sharp edges | `captions.size`, `.position`, `.lines`, `.max_chars`, `.show`; `graphics.type.size`, `.side` |
| Colours and their job | colours in the middle of the strokes, grouped as an eye would. What an edge shuts in between the letters has the colour of the picture over and under it and is left out. The second colour has the job "word being said" when it moves along a standing line | in most phrases; strokes thick enough to hold a colour of their own | `brand_values.text_color`, `.accent_color`, `captions.highlight` |
| Ground and paper | what lies behind the words; pictures mostly in one flat colour | most pictures agree | `graphics.type.dark`, `scenes.paper`, `brand_values.card_color` |
| Outline and box, with their colour | colours from the letter outwards: an edge has one colour and an end, a shadow fades | where the picture behind can show it; a faint box and a shadow are asked | `captions.outline`, `captions.box`, `brand_values.outline_color` |
| Box behind one word | one even colour behind a few letters, in another place each time | the same colour in most phrases | the colour goes to the word: `brand_values.accent_color`, `captions.highlight` |
| How words come in | each letter's strength per frame, and where the row stood before | most of 8 phrases agree | `captions.animate`, `graphics.type.entrance` |
| Shape, bars, frame, split | size; edges of one colour in every picture; one line from edge to edge between two pictures | a frame of another colour than the picture; a split that stays through a change | `render.width`, `render.height` |
| Changes | a jump of the picture; a dissolve is halfway the mean of both sides; a dip has a moment of one colour | most changes agree | `transitions.broll_in`, `.broll_out`, `.layout` |
| Camera, pace | at each jump both sides are matched: one scene at two sizes is a step closer, from 8 % on. Within a shot the size is followed from second to second | filmed, not drawn, and the shot could be followed | `moves.style`, `moves.close_up`, `style.targets` |
| Order | filmed and drawn parts one after the other, for a video of up to 2 minutes | told, not set | none |
| Music, hits | tones against noise in the pauses of the voice; how a change of the picture sounds against all other moments | clear tones or a steady room; 3 changes or more | `sound.music`, `.music_under_db`, `.sfx*` |

Letters that join, hang from a line or fill a square can escape a reader of shapes. As the letter reader works, `passing.py` checks
the same pictures for thin strokes in rows or columns that appear, stand still and disappear together in one or two colours.
This check stops as soon as a strong row of letters appears. If that row turns out to be a clock or sign, the check can run again.
On a nearly still picture a second pass can find faint strokes. Keeping all the pictures for that pass would cost too much memory.
Two such things after each other in one place, three in any places, or one as long as a line, make "no words" a question. So do
poor rows of letters that follow each other on one line, as captions that change with the picture leave. A very blurred copy, one short
word in the whole video, one line that stands nearly all the time, and Hindi captions that change only with the picture can still be
missed. Drawn icons or bars that appear or go away can be asked about without need. Captions are never switched off from a question: it
stays open until the person answers.

Text that is there all the time (a camera's clock, a name in a corner) is left out: the same letters in the same place. The colours of an
HDR video are always asked, because its brightness is coded in another way.

## How often it is right

`python -m tests.look_set` makes videos with known values and reads them. Two programs draw the words (Pillow, and libass through
ffmpeg), two make the scenes, and the sounds come from two voices and two makers of music. The grounds are flat colours from black to
white, busy drawings and public-domain footage; some copies are small or blurred; wide and upright. Captions stand in the middle or
flush left, in one line or two, word by word or one word at a time, with an edge, a shadow, a dark or a coloured box, or as large type.
The reader was made with four sets and corrected after a fifth and a sixth, which are no longer kept. The table is of a seventh, new when
it was read. After one more repair it was read again, and no value had changed. Its texts, two of its fonts, its highlight colours, flat grounds and drawings are new; its footage is the
same few files, for there is no other in this repository.

| Reading | Clips | Right | Said to be sure | Right when sure |
|---|---|---|---|---|
| Captions or large words | 84 | 99 % | 94 % | 100 % |
| No words (in the scenes) | 20 | 100 % | 65 % | 100 % |
| Serifs | 83 | 100 % | 92 % | 100 % |
| Bold | 82 | 100 % | 91 % | 100 % |
| Narrow poster letters | 82 | 99 % | 93 % | 99 % |
| Capitals | 82 | 100 % | 93 % | 100 % |
| Size | 83 | 99 % | 78 % | 98 % |
| Height in the picture | 71 | 100 % | 94 % | 100 % |
| Side | 83 | 92 % | 87 % | 99 % |
| Lines | 71 | 100 % | 93 % | 100 % |
| One word at a time | 71 | 100 % | 94 % | 100 % |
| Longest line | 67 | 85 % | 0 % | - |
| How they come in | 83 | 96 % | 65 % | 98 % |
| Outline | 70 | 86 % | 54 % | 100 % |
| Box | 70 | 100 % | 87 % | 100 % |
| Colour of the words | 83 | 96 % | 88 % | 97 % |
| Second colour | 82 | 98 % | 85 % | 99 % |
| Its job | 70 | 99 % | 90 % | 100 % |
| Ground | 31 | 100 % | 100 % | 100 % |
| Large word: serifs | 12 | 100 % | 92 % | 100 % |
| Large word: narrow | 12 | 100 % | 92 % | 100 % |
| Colour of the box | 4 | 100 % | 100 % | 100 % |
| Pace | 40 | 98 % | 70 % | 100 % |
| Steps closer | 40 | 100 % | 70 % | 100 % |
| Slow pushes | 40 | 100 % | 70 % | 100 % |
| Hard, melting or through black | 38 | 100 % | 95 % | 100 % |
| Bars | 40 | 100 % | 88 % | 100 % |
| Two pictures | 40 | 100 % | 95 % | 100 % |
| Frame in a colour | 40 | 100 % | 88 % | 100 % |
| Length of a soft change | 8 | 100 % | 100 % | 100 % |
| Music under the voice | 30 | 90 % | 83 % | 100 % |
| Sounds on changes | 30 | 100 % | 100 % | 100 % |
| How far under | 15 | 100 % | 100 % | 100 % |

Wrong and sure were 7 of about 1,140 values in the clips with words, in 6 clips, four of them set in a wide monospaced face: twice the
colour of the words, and once each narrow letters, size, side, a missing second colour, and how the words come in. Nothing was wrong
and sure in the scenes and sounds. The longest line came out right in 93 of 100 cases that had been called sure; since then it never is,
and the setting for it stays as it was.

Pace, steps and pushes are never sure in the clips with words, because those last under 10 s; the scenes judge them. The fast tests read
a few made clips and check the rules one by one; the end-to-end tests read a third of the judging sets.

"Right" means: a colour that has the same name (at most 14 apart in CIE76, where 2 can just be seen); a size within 15 %, a place within
2 % of the height, the longest line within 5 letters, a level within 4 dB, a box within 0.2 of its opacity, bars within 2 %, the length
of a soft change within 35 %, camera steps within a fifth and slow pushes within a third of their number; an outline only as there or
not there. Everything else exactly.

A third program, a browser, drew 33 more clips for an independent check, among them boxes behind the spoken word, coloured edges and
glows. With colours allowed to be 22 apart, because the browser shifts them, 8 readings were
sure and wrong on the way; at the end there were none among 203. In 14 more, made after
that repair, 5 had a sure and wrong value; two still have: the weight of letters with a hard shadow, and serifs on heavy capitals. Those clips were used to make the reader and are not in this
repository, so they prove less than the table.

What it does not show: these videos are made, not published ones; the footage is without people; all words are English. Lean of the
letters, colour of drawn paper, how far a step goes, share and order of drawn parts are read, but judged in no table.

**Other scripts.** 156 more clips, 26 for each script, were drawn whole lines at a time with the fonts of one Linux computer: Arabic and
Hebrew (DejaVu Sans), Hindi (FreeSans), Thai (Loma), Chinese and Korean (WenQuanYi Zen Hei), in one line, two lines and one word at a
time, on flat grounds, drawings and footage. Words were found in 129, in 39 of these with a question how they are shown; in 27 more
Rushes asked whether there are words, and "no words" was sure in none (before the second look: in 15, of them 11 Arabic). How the
letters look is not read as well as for Latin: where captions were read, the colour of the words was wrong and sure in 27 clips, 14 of
them Hindi with a dark edge, and the weight in 20. Of 120 clips without words, 34 were questions or misread before the second look, and
as many after it.

## The match

`rushes style-match <take> --look` reads the finished edit and compares 15 parts, only those that are sure in both. A trait that nearly every video has counts a
quarter when both have it. From the whole, 30 % is taken off for what unrelated videos agree on by chance. A part that could not be told
in one of the two is shown and not counted, and so is a question nobody answered. What the person chose differently or changed later in
the profile, and what Rushes has no setting for, is named with the reason and not counted. With less than half of the look left to
compare there is no score.

| | Score |
|---|---|
| A video against itself, 37 made ones | 100; six have no score, because too little of them could be read |
| Five made references in unlike looks against each other | 0 to 5 |
| Every second clip of the judging set (`python -m tests.look_set strangers`), 325 pairs | 14 in the middle, 82 % under 40, the highest 100; 171 more pairs have no score |
| An edit of the sample take against its own look, what was wanted left out | 80 or more, in `tests/test_look_e2e.py` |

So about one pair in six misses the aim of "an unrelated video under 40". The clips share faces, colours and
places from a short list, and some come out as twins by chance: the pair with 100 is one white and one cream word at a time in the same
face, size, height and edge. A high score means "looks alike", not "was made from it".

No person has yet picked references from results alone.

## What Rushes cannot express yet

Said to the person as "not possible yet", with what happens instead:

- dark words on a light ground: large words stand on a dark shade, so they take the light colour;
- large words smaller than the usual size: they are set a little larger, so that every word can be read;
- large words that are there at once or move into place: they sharpen where they stand;
- a second colour for the big word of a large block; large words in capitals;
- captions that build up word by word, stand beside the middle, or lean;
- a box behind the word being said: the word itself takes its colour;
- bars, a frame round the picture, two pictures beside or over each other;
- the order of filmed and drawn parts: a recording keeps its own.

## What is not read yet

- **Who is in the picture, how large and on which side.** Said to the person each time. It needs the face model, which is an optional
  download, and there are no freely licensed clips of faces here to measure how often it would be right.
- **A connected AI service that looks at pictures** and names what the measures cannot. It would need the person's yes for each video,
  and would only fill in rows, with a confidence of its own, measured like the others.
- **Shadows.** One is noticed where it makes the picture darker beside the letters, and then their edge is asked; how strong it is, is not read.
- **Wipes, slides and other changes with a movement of their own** count as cuts or not at all.
- **Music as loud as the voice, or drums alone,** is asked about.
