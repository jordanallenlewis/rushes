<a id="your-own-style"></a>

# Your own taste

Make a taste of your own and see what each change does. Start with a built-in taste and save only
the settings you want to change in a small text file.

You need Rushes and `ffmpeg`, as in [your first video](first-video.md). You work with quick drafts here: small pictures,
made in less time than the finished video.

## 1. Get the sample

Go to the folder you used before, or to a new one. The sample gets a name of its own:

```bash
rushes project example style-test
```

<a id="2-look-at-a-draft-of-the-usual-style"></a>

## 2. Look at a draft of the usual taste

```bash
rushes draft style-test --taste talking-head
```

Open `style-test/_rushes/talking-head/work/draft/draft.mp4`. This is what you will change.

<a id="3-make-your-style"></a>

## 3. Make your taste

```bash
rushes taste new my-style --extends talking-head
```

Rushes writes `profiles/my-style.toml` in the folder you are in. It has a description and the line
`extends = "talking-head"`: everything you do not write down stays as it is there. Replace the whole file with this:

```bash
cat > profiles/my-style.toml <<'END'
description = "My videos"
extends = "talking-head"

[cut]
max_pause = 0.5
key_pause = 0.5

[captions]
max_chars = 18

[audio]
target_lufs = -16.0
END
```

On Windows, or if you prefer it, open the file in a text editor and paste the lines between the two `END`s.

- `max_pause`: no pause is longer than half a second. A lower number is a quicker video.
- `key_pause`: the same after an important line, where Rushes leaves up to 1.1 seconds otherwise.
- `max_chars`: at most 18 letters of the captions at a time.
- `target_lufs`: how loud the video is. -16 is a little quieter than the -14 of the usual taste.

## 4. Check the file

```bash
rushes taste validate my-style
rushes taste diff my-style talking-head
```

`validate` says `valid`, or names the line that is wrong and the setting you may have meant. `diff` lists what is
different, yours first:

```text
audio.target_lufs                -16.0                          -14.0
captions.max_chars               18                             32
...
cut.key_pause                    0.5                            1.1
cut.max_pause                    0.5                            0.9
...
```

## 5. See the difference

```bash
rushes draft style-test --taste my-style
```

Open `style-test/_rushes/my-style/work/draft/draft.mp4` next to the first draft. Each taste has its own folder, so
nothing was overwritten. Yours is about three seconds shorter, and its captions change more often.

A setting you wonder about has a page: `rushes taste explain` shows every value and the file it comes from.

```bash
rushes taste explain my-style --keys cut.max_pause captions.max_chars
```

```text
captions.max_chars               18 ... my-style.toml
cut.max_pause                    0.5 ... my-style.toml
```

## 6. Make the finished video

```bash
rushes run style-test --taste my-style
```

It is in `style-test/_rushes/my-style/out/master.mp4`. Use the same `--taste my-style` for your next recording, in the
same folder: a taste in `profiles/` is found from there.

## Where next

- [Every setting](../profile-reference.md) a taste can hold, and [how tastes build on each other](../profiles.md).
- You can start with one of sixteen [starter tastes](../styles/README.md).
- [Taste settings](../how-to/house-style.md): write down what your videos should measure, and let Rushes compare.
- [Cuts and pauses](../how-to/cuts-and-pauses.md), [captions](../how-to/captions.md) and [sound](../how-to/sound.md): more to
  change.
