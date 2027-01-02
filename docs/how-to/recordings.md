# Bring in your recordings

You put the files of one video in one folder and tell Rushes which file is which. It joins them, lines them up by their
sound, and says what it found.

## Use one folder per video

Make a folder and copy the recording into it. Rushes reads the folder itself, not the folders inside it.

```bash
rushes run my-take --taste talking-head --only ingest
```

```text
ingest: main=take.mp4 640x360@30.00 51.0s
```

Everything Rushes makes goes into `my-take/_rushes/`. Your recordings are never changed. Video files are `.mp4`, `.mov`,
`.mkv`, `.webm`, `.avi`, `.m4v`, `.mts` and `.mxf`. Sound files are `.wav`, `.flac`, `.mp3`, `.m4a`, `.aac`, `.ogg` and
`.opus`. Other files are left alone.

The settings below work for one run with `--set`. To keep them, write them in [your own
taste](first-run-profile.md#make-a-profile).

## Save an order and a microphone for each recording

With Rushes installed, run this Python example after copying the recordings into the project folder.
Use your file names and put the clips in the order you want. Track numbers start at zero.

```python
from pathlib import Path
from rushes import sources

sources.save(Path("my-take"), [
    {"file": "opening.mkv", "audio_track": 1},
    {"file": "answer.mkv", "audio_track": 0},
])
```

Leave out `audio_track` to let Rushes choose by track name for that file. Run the example again to
change the choices. The [saved list](../stages/ingest.md#saved-recordings) applies to every taste.
It takes priority over file patterns and the taste's track setting. Move `_rushes/sources.json` out
of the project to go back to folder discovery.

The storyboard lists the files in your order and uses each saved track for playback and speech
recognition. If you change a microphone, make the storyboard again to hear that track and see its
words. A transcript you supply still takes priority over speech recognition.

## Choose the main file

With one video in the folder there is nothing to choose. With more than one, Rushes takes the largest. Name the right
one with a pattern:

```bash
rushes run my-take --taste talking-head --set 'ingest.main=screen*' --only ingest
```

A pattern is the start of a file name and a `*`, or `*word*` for a word anywhere in it. Capitals do not matter. When no
file matches, Rushes takes the largest video again, so read the `main=` line. A video that no setting names is not used,
and nothing is said about it.

## Join several recordings

Name the clips so that they sort in the right order. `line2` comes before `line10`.

```bash
rushes run my-take --taste talking-head --set 'ingest.clips=line*' --only ingest
```

```text
ingest: joined 2 clips (line2.mp4, line10.mp4)
```

Rushes copies compatible clips. When their formats or timing differ, it fits them to the first picture and fills
gaps with black. Two clips can have the same frame rate and still count time in different units.
Rushes checks the length of the joined picture and each sound track. If a copy fails this check, Rushes
converts the clips and checks again.
The joined picture uses lossless FFV1 unless a clip needs colour conversion. You can mix HDR and standard clips.
Rushes then uses near-lossless H.264 in ordinary colours. Allow space for a large working file and a cached copy.

Silent clips are fine. Clips with sound must have the same number of tracks. You cannot join clips and use a
separate camera or microphone file in the same edit.

## Add a camera beside the screen

Put both files in the folder and use the `screen-tutorial` taste. It takes the file with `cam` in its name as the
camera and the other one as the screen:

```bash
rushes run my-take --taste screen-tutorial --only ingest
```

```text
ingest: main=screen.mp4 640x360@30.00 51.0s cam=webcam.mp4
ingest: cam offset -1.500s (confidence 24.7)
```

The two do not have to start together. Rushes compares their sound, so both files need sound. It listens to the first
three minutes and finds a difference of up to ten seconds. A confidence under 1.5 is marked `WARNING: weak peak`: check
the lips yourself. If the files already start together, set `ingest.sync=none`.

In another taste, name the camera with `ingest.cam`. How it is shown is in [the camera overlay
guide](camera-overlay.md).

## Use a separate microphone

Name the sound file. Its sound replaces the sound of the video, and the video is lined up with it:

```bash
rushes run my-take --taste talking-head --set 'ingest.audio=recorder*' --only ingest
```

```text
ingest: main=video.mp4 640x360@30.00 51.0s audio=recorder.wav
ingest: main offset +0.800s (confidence 25.6)
```

A recording can also hold several sound tracks, such as a mix and a raw microphone. Rushes picks by the track names. To
choose yourself, give the number of the track (`0` is the first) or a word from its name:

```toml
[ingest]
audio_track = "mic"
```

When there is no such track, the run stops and lists the tracks there are.

## See what was found and what was skipped

```bash
rushes run my-take --taste talking-head --to analyze
```

The second step looks at the picture. Its line gives the share of the video with a face, and the number of hard cuts:

```text
analyze: main 255 samples, face 0% (raw 0%), frontal 0%, 0 cut(s)
```

- **Faces** need an extra and a model: `pipx install --force "rushes[asr,align,face,serve]"`
  ([extras](install.md#extras)), then `rushes models fetch --core`.
  Without them the run goes on, warns once, and nothing is placed by the face.
- **Black or broken pictures** are listed as damaged frames. The cut leaves them out or covers them.
- **No sound track, or one with nothing on it:** the video is edited as a silent one.
- **A phone video with a changing frame rate** is set to a steady one, with a warning.

The full list is in `my-take/_rushes/talking-head/work/ingest.json` and `analysis.json` beside it.

## Where next

- [Get the words and names right](words-and-names.md), the next step for your own footage.
- [Put B-roll over an interview](broll-interview.md): extra clips are named there, not here.
- The stage pages: [ingest](../stages/ingest.md) and [analyze](../stages/analyze.md).
