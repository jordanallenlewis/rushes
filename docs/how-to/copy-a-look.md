# Use the look of a video

Give Rushes one finished video whose look you like. It reads the look on your computer and makes a profile that edits your recordings
that way: letters, colours, where words stand, how they come in, how the picture moves and changes, pace and sound.

It copies a manner. No picture, music, logo, font or text of the video goes into the profile, and the profile does not name the video.

## In the studio

1. Open **Profiles** and choose **Use the look of a video**.
2. Choose the video. The copy is deleted once it is read. **Cancel** stops the reading at once.
3. Look through what was read. A still shows it on the sample; choose one of your projects under **Shown on** to see your own recording.
4. Answer the questions at the top: these are the things Rushes could not read well. What you leave open stays as it is.
5. Give it a name and save. If a brand file overrides any choices, the studio lists them. Choose the profile when you start a project.

After an edit, open the profile's **Style** tab and choose **Compare the look**. If the tab reports a damaged look file,
choose **Use the look of a video** again and save under a new name.

## On the command line

```sh
rushes profile suggest film.mp4 --look                 # read it; writes nothing
rushes profile suggest film.mp4 --look --as my-look    # and make a profile
rushes run my-take --profile my-look
rushes style-match my-take --profile my-look --look    # how close the edit came, part by part
```

A line that starts with `?` is a question. Answer it, or change anything else, with `--answer`:

```sh
rushes profile suggest film.mp4 --look --as my-look --answer letters=serif --answer ink=#ffcc00 --answer music=leave
```

`leave` keeps the setting of the profile it builds on (`--extends`, `talking-head` if you name none). Everything the look does not set
stays as it is there. The folder of fonts that profile may name is left out when you take the letters of the video, because those come
with Rushes. A brand file it uses keeps the last word: the command says which parts that file decides. With `--dir` the profile goes into a folder of your own, and the printed command names that folder.
If you give `--extends` a file, the new profile stores its full path so you can run it from another folder.

## With a connected agent

Put the video in the session folder and ask for its look. The agent uses `rushes_style_from_video`, and asks you what Rushes could not read.

## Good to know

- Use a finished video with words on screen and at least four phrases, and a sharp copy in ordinary colours (SDR, not HDR). A small or blurry copy leads to more
  questions, also when Rushes finds no words in it.
- **Scripts.** The reader was made with Latin letters. Captions in Arabic, Hebrew, Hindi, Thai, Chinese and Korean were tried as well,
  on made clips: 26 for each script, in one font each. Rushes found the captions or asked whether there are words, and never said for
  sure that there are none. Other scripts were not tried.
  - Rushes also checks for vertical captions. It can ask about a column of words, but it cannot copy the vertical layout.
  - It can still miss words in any script in a very blurred copy, where one short word is all there is, where one line stands nearly the
    whole time, or where captions in letters that join change only when the whole picture does.
  - What it reads about these letters is less reliable. Their colour, weight and place can be wrong even without a question mark, so
    look through these rows before you save.
- The letters are matched to a free face that comes with Rushes: Inter, Instrument Serif, Anton or Abril Fatface.
- What Rushes has no setting for yet, such as black bars, leaning letters or a box behind the word being said, is listed with what happens instead.
- A video of over two minutes is read in pieces from start to end. An hour takes a minute or two on a computer with 4 cores.
- **The comparison** counts only what could be read. A question you left open is shown as "could not be told", and where little is
  left to compare there is no score. A setting you change later in the profile is named and not counted.
- `<name>.look.json` beside the profile holds the numbers that were read, for the comparison. It stays on your computer when you
  share the profile, and it is not used for another profile that later gets the same name.

How it is measured, and how often it is right: [the design](../design/look-copy.md).
