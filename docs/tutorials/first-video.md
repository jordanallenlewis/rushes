# Your first video

In this tutorial you edit a sample recording into a finished video, with a Short and thumbnails. Then you change one
decision and run it again. You need no recording of your own, no graphics card and no model download: the sample comes
with its transcript. The commands take a few minutes of computer time.

You need Rushes and `ffmpeg`: see [Install](../how-to/install.md). The plain `rushes` install is enough here.

## 1. Check the computer

```bash
rushes doctor
```

`rushes doctor` lists what your computer can use: processor, graphics cards, the video encoders that work, optional
tools and Python extras. Many of them will be missing. That is fine: this tutorial needs only ffmpeg.

## 2. Get the sample

Go to a folder where you want to work. Then:

```bash
rushes project example first-video
ls first-video
```

```text
MANIFEST.md
take.mp4
transcript.json
```

`take.mp4` is 51 seconds of a made-up voice with mistakes put in on purpose: a sentence said twice, an "um", "let me say
that again" and long pauses. Rushes calls such a folder a **take**: one folder per video, with your recordings in it.
`transcript.json` holds the words. For your own recordings Rushes writes the words down itself, once `rushes[asr]` is
installed.

## 3. Run it

```bash
rushes run first-video --profile talking-head
```

Each step prints a line when it starts and when it is done. `--profile` names the style: `talking-head` is for one
person who talks to the camera. The results are in a folder inside the take:

```bash
ls first-video/_rushes/talking-head/out
```

```text
captions.srt
captions.vtt
...
master.mp4
meta.json
qa.json
...
short_1.mp4
...
thumbnail_1.jpg
...
```

| File | What it is |
|---|---|
| `master.mp4` | The finished video, with captions in the picture |
| `captions.srt`, `captions.vtt` | The captions as files |
| `meta.json` | Title, description and tags; private until you say otherwise |
| `thumbnail_1.jpg` | The first thumbnail |
| `short_1.mp4` | An upright clip |
| `qa.json` | Every check, with what was measured |

Open `master.mp4`. It is about 31 seconds long. The repeated sentence, the "um" and the long pauses are gone, and the
captions follow the words.

## 4. See why it cut what it cut

```bash
cat first-video/_rushes/talking-head/work/transcript.txt
```

```text
[0] 0.6-2.4 Welcome to this short sample take.
[1] 3.9-8.5 Today I want to show you how a raw recording becomes a finished video.
[2] 9.4-11.1 The first thing you need to know is that.
[3] 12.9-17.4 The first thing you need to know is that every cut lands on a word boundary.
[4] 18.7-18.7 Um.
[5] 20.8-25.4 Long silences are tightened, so the pacing feels natural instead of rushed.
[6] 27.9-29.2 Oops, let me say that again.
[7] 31.0-34.3 Long silences are tightened, so the pacing stays natural.
...
[11] 48.3-49.0 Thanks for watching.
```

Every sentence has a number and its place in the recording. Rushes left out five of them:

- 2 is a false start.
- 4 is only a filler.
- 5 is the first try of a sentence that was said again.
- 6 is talk aimed at the editor.
- 11 is the last line. Rushes took it for a sentence that breaks off, and ended on the one before.

Now make a page that shows this:

```bash
rushes review first-video --profile talking-head
```

Open `first-video/_rushes/talking-head/out/review/review.md`. It has a strip of pictures and the sound at each cut, every
check, and the transcript with each sentence marked as kept or cut.

## 5. Change one decision

The goodbye was fine. Take it back. A file called `edits.json` in the take holds your own decisions.
On Windows, make the file in a text editor instead of with `echo`:

```bash
echo '{"keep": [11]}' > first-video/edits.json
rushes run first-video --profile talking-head
```

This run is shorter. The words and the analysis of the picture did not change, so Rushes takes them from the first run and
makes again only what depends on the cut. The video now ends with "Thanks for watching."

`"cut": [8]` in the same file would leave sentence 8 out. Delete `edits.json` to go back to what Rushes chose.

You can also change a rule instead of one sentence. This allows no pause longer than half a second. `rushes draft` makes a
small, quick version to look at, and leaves the finished video as it is:

```bash
rushes draft first-video --profile talking-head --set cut.max_pause=0.5
```

Open `first-video/_rushes/talking-head/work/draft/draft.mp4`.

## Where next

- [Your own style](your-own-style.md): the second tutorial. Keep such rules in a file, so every video gets them.
- [The studio](../how-to/gui.md): the same work in your browser.
- [How-to guides](../how-to/README.md): one page per task, for your own recordings.
