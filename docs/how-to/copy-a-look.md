# Use the look of a video

Give Rushes one finished video whose look you like. It reads the look on your computer and makes a profile that edits your recordings
that way: letters, colours, where words stand, how they come in, pace and sound.

It copies a manner. No picture, music, logo, font or text of the video goes into the profile, and the profile does not name the video.

## In the studio

1. Open **Profiles** and choose **Use the look of a video**.
2. Choose the video. The copy is deleted once it is read.
3. Look through what was read. A still shows it on the sample; choose one of your projects under **Shown on** to see your own recording.
4. Answer the questions at the top: these are the things Rushes could not read well. What you leave open stays as it is.
5. Give it a name and save. Choose the profile when you start a project.

After an edit, open the profile's **Style** tab and choose **Compare the look**.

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

`leave` keeps the setting of the profile it builds on (`--extends`, `talking-head` if you name none).

## With a connected agent

Put the video in the session folder and ask for its look. The agent uses `rushes_style_from_video`, and asks you what Rushes could not read.

## Good to know

- Use a finished video with words on screen and at least four phrases. A small or blurry copy leads to more questions.
- The letters are matched to a free face that comes with Rushes: Inter, Instrument Serif, Anton or Abril Fatface.
- What Rushes has no setting for yet is listed with what happens instead.
- `<name>.look.json` beside the profile holds the numbers that were read, for the comparison. It stays on your computer when you
  share the profile.

How it is measured, and how well: [the design](../design/look-copy.md).
