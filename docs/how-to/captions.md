# Change the captions

By default, upright videos and Shorts show subtitles with the spoken word lit up. Wide and square videos get subtitle
files only. This guide shows how to turn subtitles on or off, change their look and place, correct a word, and find the files.

Try a setting with `--set` for one run. Keep it by putting it in
[your own profile](first-run-profile.md#make-a-profile).

A `[captions]` setting on this page does not repeat the transcript, the cut or the voice. These steps can run again:

- the captions, the last render, the check and the Shorts;
- when their size, their place or the room they need changes, or you turn them off, also everything that keeps clear of
  them: extra footage, source cards, the camera in the corner, cards, the chapter strip and drawn scenes;
- then also what is built on those, as far as your profile uses it: the layout, the camera moves, the cut-out of the
  person, the skin, the background blur, large words, the sound effects, the title text and the thumbnails.

A corrected word in `[lint.proper]` or another language starts earlier, at the transcript. The accent colour also belongs to
the cards, the drawn scenes, the title text and the thumbnails, so they are made again with it.
[What each edit makes again](../reference/edits.md) has the full list.

## Turn the subtitles on or off

| Choice | In the video | In its Shorts | Subtitle files |
|---|---|---|---|
| Automatic | only when it is upright | yes | yes |
| On | yes | yes | yes |
| Off | no | no | yes |

The table assumes the default settings for subtitle files. Rushes writes SRT and VTT when there are cues.
Changing the whole video in the studio or chat clears earlier choices for individual parts.

**In the studio**, choose **Subtitles** when you start an edit or under **Look** in Review.
For a single piece, pause there, check the times under **Look** and choose **On for this part** or
**Off for this part**. Press **Apply** to save your changes.

**In chat**, send one of these commands on its own. You can use “captions” in place of “subtitles”.

- “subtitles on” or “subtitles off”
- “turn subtitles on” or “turn subtitles off”, also “turn off the subtitles”
- “no subtitles” or “automatic subtitles”
- “subtitles on from 0:10 to 0:25” or “subtitles off from 0:10 to 0:25”

Use seconds or minutes and seconds on the finished video’s clock, including any intro.
Each cue follows the setting at its midpoint. The setting stays with the recording if a later cut moves the words.

**In the terminal.**

```bash
rushes run my-take --profile talking-head --set captions.subtitles=on
```

Use `auto`, `on` or `off`. A whole-video choice with `--set` overrides saved subtitle choices for that run.
In a profile, use the same setting.

```toml
[captions]
subtitles = "off"
```

**Earlier projects and profiles.** If an older run showed subtitles, Rushes keeps them on until you choose otherwise.
A custom profile with caption settings and no `subtitles` choice still uses `burn` and `mode`.
To follow the video shape, set `subtitles = "auto"` or choose **Automatic** in the studio.

If Rushes cannot keep the old setting outside a part, choose a whole-video setting first.
These older settings apply when `subtitles` is unset:

- `captions.burn=false` hides subtitles in the main video. Shorts still show them unless the mode is off.
- `captions.mode=off` disables captions and subtitle files. Choosing **Off** instead hides subtitles in both pictures
  and allows enabled subtitle files.
- `captions.mode=emphasis`: no running text, only a card with two or three words now and then.

## Change the size and the look

This is about the subtitles in the picture. A wide video has none until you turn them on; with `--set`, add
`--set captions.subtitles=on` to the commands below.

```bash
rushes run my-take --profile talking-head --set captions.size=0.06 --set captions.lines=2
```

The same in a profile, with the other settings of the look:

```toml
[captions]
size = 0.06            # letter height as a share of the picture's height (0.078)
lines = 2              # 1 or 2
bold = true
case = "upper"         # as_spoken, upper or lower
box = 0.6              # a dark box behind the words, 0 to 1; 0 is none
animate = "pop"        # none, fade, pop, bounce, rise: how a caption comes in
```

The caption files keep the words as spoken, whatever `case` says. The default letter is Inter. Instrument Serif, Anton
and Abril Fatface come with Rushes too: name one as `font` in a [brand file](../profiles.md#a-brand-file). For a font of
your own, give its folder there as well.

## Show fewer or more words at a time

```bash
rushes run my-take --profile talking-head --set captions.max_chars=18
```

`max_chars` is the longest line in letters: 32 by default, 18 in `short-vertical`. Rushes breaks where a phrase ends, so
most lines are shorter. A line can be longer where the words come too fast to show apart.

For one word at a time, set `captions.show = "word"`.

## Move them

`captions.position` is the height of the letters' foot: 0 is the top of the picture, 1 the bottom. The default is
0.879.

```bash
rushes run my-take --profile talking-head --set captions.position=0.2
```

Captions stay on that line, and cards keep out of it. Only over extra footage with text, or the drawing of a chart or map,
under them do they move up, or to the top, while it shows. That needs `rushes[ocr]` and the Tesseract program. When they cover a face too long, the check
`captions_clear_of_faces` warns or fails. In the [studio](gui.md) you can drag the line instead.

## Change the colour of the spoken word

The colour is the accent colour of your brand file. Without one it is yellow.

```bash
rushes run my-take --profile talking-head --set 'brand_values.accent_color=#00E5FF'
rushes run my-take --profile talking-head --set captions.highlight=none
```

The second line turns the light off: every word keeps one colour. A colour that would be hard to read on the dark edge
or too close to the text is made lighter or darker. Where the picture under a caption has nearly the same colour, that
caption keeps the plain text colour when it reads clearly better.

## Fix a wrong word

**Everywhere.** On the left the word as it was heard, in small letters; on the right how to write it:

```toml
[lint.proper]
leveled = "levelled"
```

The next run writes it that way in the captions and the caption files. For names, see
[words and names](words-and-names.md).

**In one caption.** In the studio, select the caption in Review and type. Without the studio, make a list of the
captions:

```bash
rushes review-pack my-take --profile talking-head
```

It writes `work/draft/review.json` in the run folder. Take the `src` time of the caption and put the new text in
`edits.json` in the folder of the recording:

```json
{
 "schema": "rushes.edits/2",
 "captions": [
  {"t": 35.48, "text": "Captions use"},
  {"t": 1.94, "hide": true}
 ]
}
```

`hide` takes one caption away. Then run again. The sound does not change.

## Find the caption files

`my-take/_rushes/talking-head/out/captions.srt` and `captions.vtt` hold the same words with their times in the finished
video. `rushes publish` sends the `.srt` file to YouTube with the video.

## Other languages

The captions are in the language you speak. Set it with `transcribe.language`, for example `de`; the default is `en`.
Set `package.language` to the same code, so that YouTube gets the right language with the file. Rushes does not
translate captions. The rules for commas, capital letters and repeated words work for English only; broken-off words are found in
other languages too. For letters the
default font does not have, your computer needs a font that has them.

## Where next

- Every caption setting: [the captions stage](../stages/captions.md)
- Large words beside the speaker: [drawn-scenes.md](drawn-scenes.md)
- Drag the captions and correct them on the video: [gui.md](gui.md)
