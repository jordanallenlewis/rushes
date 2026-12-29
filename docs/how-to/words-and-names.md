# Get the words and names right

Rushes cuts, captions and titles your video by its words. This guide shows how to get those words from your recording,
spell the names right, and correct what was heard wrong.

## Install speech recognition

A plain install has none. This adds it, with the parts that place each word exactly and find faces:

```bash
pipx install --force "rushes[asr,align,face,serve]"
rushes models fetch --core
```

Name every extra you use: the new list replaces the old one ([extras](install.md#extras)).

`models fetch --core` downloads about 400 MB once. The speech model itself is downloaded by the first run that needs it.
After that everything is read on your own computer. Then make the words:

```bash
rushes run my-take --profile talking-head --to transcribe
```

Without speech recognition or a supplied transcript there are no captions. If the language is unclear,
Rushes keeps the recording, including quiet stretches.

## Choose the model and the language

```toml
[transcribe]
language = "de"             # use German for every file, or "auto" to detect each one
model = "large-v3-turbo"    # default "small"
```

A larger model hears more and takes longer. Put the lines in [your own profile](first-run-profile.md#make-a-profile), or
use `--set transcribe.language=de` for one run. New projects [detect the language](languages.md) by default.

Taking out "um" and repeated words inside a sentence works for English only so far. It needs the exact place of each
word, and only English has a model for that. In other languages these words stay in, and the run says so once.

## Spell names right

List the names and terms before the run. The speech model then expects them:

```toml
[transcribe]
vocabulary = ["ICESat", "El Niño"]
```

At most 40 are used. The names in your title, your cards and your B-roll phrases are added by themselves.

A word that is still heard wrong can be replaced everywhere. On the left is the word as it was heard, in small letters.
On the right is how it must be written:

```toml
[lint.proper]
icesat = "ICESat"
```

This replaces one word by another. It also works on a transcript you supply.

With `rushes[ocr]` installed, Rushes also reads names off signs in English recordings, when the name is spoken near the
sign. Set `transcribe.sign_names = false` to leave that out.

## Use a transcript you already have

Put it in the take folder. Rushes looks for `transcript.json`, `words.json`, `transcript.srt` and `transcript.vtt`, in
this order, and uses the first one it finds instead of listening:

```text
transcribe: engine sidecar
transcribe: 107 words, 12 sentences
```

- **SRT or VTT** gives the time of each cue, not of each word. The words are spread evenly over the cue. To take out
  single words, the model from `rushes models fetch --core` must be there.
- **JSON** gives the time of every word in seconds, and Rushes takes those times as exact:

```json
[{"w": "Welcome", "t0": 0.9, "t1": 1.28}, {"w": "to", "t0": 1.34, "t1": 1.38}]
```

To listen to the recording again, take the file out of the folder.

## Check the words

Open `my-take/_rushes/talking-head/work/transcript.txt`. Each line is a sentence, with its number, its time and its
text:

```text
[0] 0.9-2.6 Welcome to this short sample take.
[1] 4.2-8.7 Today I want to show you how a raw recording becomes a finished video.
```

You need these numbers to keep a sentence, cut one, or start a chapter.

Watch the log too. "Check the transcript at 12.40-15.10 seconds" means that somebody speaks there and no words were
found, or that the times look wrong.

## Correct what was heard wrong

One wrong word in one caption is quickest in the studio: [Correct a caption](gui.md#correct-a-caption). To correct the
words themselves, make the transcript your own:

```bash
cp my-take/_rushes/talking-head/work/words.json my-take/transcript.json
```

Change the text after `"w"` in `transcript.json`, leave the times as they are, and run again. Captions, chapters and the
description then use your spelling.

## Where next

- [Set the cuts and the pauses](cuts-and-pauses.md) by these sentence numbers.
- [Hide what must not be seen or heard](hide-secrets.md).
- The stage page: [transcribe](../stages/transcribe.md), with every setting and how the words are placed.
