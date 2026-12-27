# Use the style of thumbnails

Give Rushes 1 to 12 thumbnails that share a style you like. It measures what they have in common, shows it in plain words, and saves it as
settings. From then on Rushes makes the thumbnails of every video in that profile this way.

It copies a manner. No picture, face, logo or word of an example goes into the profile, and nothing is downloaded: you give picture files.

## In the studio

1. Open **Profiles** and choose **Use the style of thumbnails**.
2. Choose the pictures (JPEG, PNG or WebP). They are read one by one on the computer Rushes runs on, and not kept: only to look
   for faces does Rushes write a temporary copy, which it deletes at once.
3. Compare. A thumbnail in this style stands above your examples; choose one of your projects under **Shown on** to see your own recording.
4. Answer the questions at the top: here your examples differ, or Rushes is not sure. What you leave open stays as it is.
5. Save it as a new profile, or choose one of yours under **Save in**. A profile of yours keeps everything else, and what you have locked.
   The studio names the locked settings under the picture and again after saving.

## On the command line

```sh
rushes profile suggest a.jpg b.jpg c.jpg --thumbnails                  # read them; writes nothing
rushes profile suggest a.jpg b.jpg c.jpg --thumbnails --as my-look     # and make a profile
rushes profile suggest a.jpg b.jpg c.jpg --thumbnails --into my-look   # or change one of yours
rushes run my-take --profile my-look
```

Each line says how many of the examples show it. A line that starts with `?` is a question. Answer it, or change anything else, with
`--answer`, for example `--answer letters=serif --answer ink=#ffcc00 --answer light=leave`. `leave` keeps the setting of the profile.
The colours are fitted to each other after your answers: a box gets a colour the words stand out from, unless you
chose that colour or left it.

You can also name the example videos themselves when their thumbnail is at hand: a picture of the same name beside the video
(`film.jpg` or `film-thumbnail.jpg` for `film.mp4`), or the cover picture inside the file.

## What is read, and what it sets

| Read | Setting |
|---|---|
| Number of large words | `thumbnails.poster.max_words` (0 = no words, 6 at most) |
| Where they stand: an edge, a side or a corner | `position` |
| Letters: plain, bold, narrow and heavy, with serifs, heavy with serifs | `font`, one of the faces that come with Rushes |
| Size, capitals or small letters, colour | `letters`, `case`, `text_color` |
| A soft shade, an edge round the letters or a box behind them | `behind` |
| A second colour | `accent` |
| A person close up, or seen from further away | `crop` |
| Light, strength of the colours, warmth | `light`, `colours`, `warmth` |

All of these belong to `thumbnails.style = "poster"`. The words themselves still come from your own video.

## Good to know

- **Three or more examples that really look alike work best.** One picture is enough, but Rushes cannot know which part of it is the style.
- It works without a graphics card and without an AI service, and no AI is asked while the examples are read.
- **What is not copied:** arrows, circles, stickers, logos, frames, several pictures put together, leaning or rounded letters, words behind
  the person, and a background that was replaced or blurred. The picture is always a frame of your recording. The words stand on the
  person's free side; which side the person was on in the examples is shown and not forced.
- Where the words would cover a face, they take the same place on the other side, then the same place on the whole frame, and only then
  another place. The thumbnail says what changed.
- **Give pictures at least 1280 pixels wide if you have them.** Smaller ones are read too, down to 320 pixels, but Rushes then asks before
  it says that there are no words. A picture whose longer side is over 3 times the shorter one is refused. Of an animated picture the
  first one is read.
- Rushes says how many words it counted, and writes 6 at most. An edge in a colour becomes a black edge, or a white one round dark letters.
- A band over the whole width becomes a box as wide as the words. Letters under 10 % of the height are set at 10 %, so that a phone shows them.
- Your colour is moved towards black or white when the words could not be read otherwise.
- The words are found by the shape of Latin letters. Three letters in a row are the least, so a lone "5" or "VS" is not seen. Other
  scripts and very busy pictures lead to more questions or to "No large words". Look through the rows before you save.
- People are found with the face model (`rushes models fetch --core`). Without it that row is missing and Rushes says so.

See also: [use the look of a video](copy-a-look.md), [titles and thumbnails](titles-and-thumbnails.md).
