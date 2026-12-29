# Check the language of a recording

New projects listen for the language of each file. At the first storyboard preview, look for a line such as
**Spanish, heard automatically**. Play a few seconds and check the words. Rushes captions the language you speak.
It does not translate the recording or the Studio controls.

## Correct a language in Studio

1. If there are several recordings, select the file you want to check.
2. Select **Change language**, or **Choose language** if Rushes is unsure.
3. Choose the spoken language and press **Read again**. To undo your choice, select **Detect automatically**
   and press **Read again**.

For Chinese, choose Simplified or Traditional to get the right forms of the letters. This choice does not
convert the text between scripts. To fix just one caption, [edit it in Review](gui.md#correct-a-caption).

Saved projects keep their language settings. If the language says **set by the taste**, change
`transcribe.language` in the [profile](first-run-profile.md#make-a-profile).

## What Rushes does with the words

Only confirmed English gets automatic speech cuts. For other languages, uncertain results or a mix of
languages across files, Rushes captions the transcript and keeps all takes, including hesitations and
repeated words. Your own cuts and privacy blocks still apply. A speech recogniser can miss or mishear words,
so check the transcript before sharing the video.

Select **Subtitles** and **On** to put the captions on the video. If Studio offers a
[caption font](../models.md#caption-fonts), download it and run the edit again. If Rushes cannot draw
the letters, it leaves the text off the picture and offers separate subtitles.

## Set one language for the whole take

On the command line, give the language code for this run. This example selects Mexican Spanish.

```bash
rushes run my-take --profile talking-head --set transcribe.language=es-MX
```

The default for new projects is `transcribe.language = "auto"`. An explicit choice takes precedence.
If you supply a transcript, you can also give a JSON file a `language` field alongside `words`.
For an unlabelled transcript, including an SRT or VTT file, choose the language yourself.

## Find the subtitles

Look in the profile's `out/` folder. With both subtitle formats enabled and Spanish confirmed, you get
`captions.srt` and `captions.vtt`, plus copies named `captions.es.srt` and `captions.es.vtt`.
The audio and subtitle tags follow the confirmed speech language. If you wrote a description in another
language, set [`package.language`](../stages/package.md) for that text only.

## Languages and checks

Rushes supports English captions and the 13 languages below. We checked caption frames using
hand-labelled text and times, including both Simplified and Traditional Chinese. The table shows a
separate check of speech detection using one recording in each language.

| Caption language | Speech tag | Model confidence on the recording |
|---|---|---:|
| Spanish | `es` | 0.975 |
| Portuguese | `pt` | 0.990 |
| Hindi | `hi` | 0.926 |
| Arabic | `ar` | 0.998 |
| Indonesian | `id` | 0.982 |
| Russian | `ru` | 0.994 |
| Japanese | `ja` | 0.994 |
| French | `fr` | 0.984 |
| Korean | `ko` | 0.971 |
| Turkish | `tr` | 0.882 |
| Chinese | `zh` | >0.999 |
| German | `de` | 0.995 |
| Italian | `it` | 0.998 |

The multilingual `small` model in faster-whisper identified the expected language in each
[LibriVox reading listed in the plan](../design/plans/languages.md#first-release-in-order-of-known-channel-count).
The trials used CPU int8 weights and 01:00–01:30 of section 01, or section 20 for Turkish. For the
Turkish clip, Rushes produced its first storyboard sketch in 10.3 seconds with the model already
downloaded. This excludes installation and the time for Studio to display the sketch.

These scores describe the model's language guess. We did not measure transcription accuracy.
Mixed recordings and corrections were tested with simulated recognition. No native reader has
checked these examples. [Corrections are welcome](../get-involved.md). Please include the language,
what Rushes wrote or displayed, and what you expected.
