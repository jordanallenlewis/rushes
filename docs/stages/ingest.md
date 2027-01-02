# ingest

**Layer:** source

## What it does

Finds the media files in the take folder, probes the main video, and extracts the master audio as 48 kHz mono float WAV. If there is a separate camera file or a separate audio recorder file, it measures how far each is offset from the master audio by cross-correlation and records the offset. It also measures picture-only capture latency on the presenter rush when the face-landmarker model is present. Every later stage works on the master audio's clock; only picture reads receive the picture correction.

## Status

**Full.** Same-clock sync (files that share a timeline, such as one recording with several tracks) and cross-correlation sync are implemented. A multi-device drift check (measure the offset at the start and at the end of the take, then correct for clock drift) with audalign is on the roadmap. Today the offset is measured on the first 180 seconds only and treated as constant.

## Why this tool

- **FFmpeg and ffprobe** (LGPL/GPL, called as separate programs, never linked) do the probing and audio extraction.
- **NumPy, SciPy and soundfile** (BSD) do the FFT cross-correlation. It needs no clap or sync tone and works on speech.
- **MediaPipe face landmarker** (Apache-2.0 model; `rushes models fetch face-landmarker`) supplies the `jawOpen` signal for conservative picture/audio lip-sync measurement. Missing weights skip automatic correction; they never trigger a download.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| audalign | MIT | Planned for multi-device sync and drift. Roadmap. |
| syncstart | MIT | Command-line sync of two files. Runner-up. |
| GStreamer | LGPL | Alternative media engine. Not used. |

## Profile keys it reads

The whole `[ingest]` and `[rushes]` sections. When B-roll inserts are set it also reads `[generate]` and `broll.enabled`, `broll.inserts` and `broll.library`: it finds (or generates) their clips, and a B-roll file is never the main or the camera file.

| Key | Default | Meaning |
|---|---|---|
| `ingest.main` | `""` | Glob (file name in the take folder) for the main video; the largest match wins. Empty, or no match, means the largest video that is not the camera file. A file whose name starts with `program` (a finished composite) is taken only when no other video is left. |
| `ingest.clips` | `""` | Join matching videos in name order (`line2` before `line10`). Rushes copies compatible streams. If the clips differ or need conversion, it fits them to the first picture, pads with black and rounds each length to whole frames. It uses 48 kHz audio and fills silent clips with silence. Clips with audio must have the same number of tracks. The joined picture uses lossless FFV1 unless colour conversion calls for near-lossless H.264. See `clips` in `ingest.json` for the boundaries. Leave `ingest.cam` and `ingest.audio` empty. |
| `ingest.cam` | `""` | Glob for a separate camera file (picture-in-picture layouts). Empty means none. |
| `ingest.cam_as_main_when_alone` | `false` | When true, a sole file matched by `ingest.cam` becomes the main video. `news-explainer` enables this for presenter-only takes; other built-in tastes keep the missing-main failure. |
| `ingest.audio` | `""` | Glob for a separate audio recorder file to use as the master audio. Empty means the main file's own audio. |
| `ingest.audio_track` | `"auto"` | Which audio stream is the voice: `auto`, a stream index (`0` = first), or part of a stream title. See below. |
| `ingest.sync` | `"xcorr"` | `xcorr` measures offsets by audio cross-correlation. `none` assumes all files start together (offset 0). |
| `rushes.main.video_delay_ms` | `"auto"` | Picture-only milliseconds for the main rush. A number overrides measurement; positive selects a later picture frame. |
| `rushes.cam.video_delay_ms` | `"auto"` | The same picture-only setting for the camera rush. |

## Saved recordings

An optional `_rushes/sources.json` applies to the whole take. [Save a selection](../how-to/recordings.md#save-an-order-and-a-microphone-for-each-recording)
to set the files and their voices together. Without this file, the settings above work as before.

The `rushes.sources/1` record holds an ordered `sources` list. Each ready entry contains the file name
in the take folder (`file`), its BLAKE2b-256 content `hash`, `role`, zero-based `audio_track` (null for
a file without sound), `duration` in seconds and `state` set to `ready`. A `pending` entry stops the edit
until the import finishes and the list is saved again. Missing files, changed contents and unavailable
tracks stop the edit too.

- `main` is the default role. Several main videos play in list order. The usual join restrictions apply.
- One main video can have a `cam` and an `audio` recording. The latter supplies the master voice.
- Only videos marked `broll` supply local matches for B-roll inserts.

The selection replaces the file globs and track setting for ingest. The same list appears in
`work/ingest.json` under `sources`. For a join, each clip supplies its own voice to `work/voice.wav`.
There is no single `audio_track` for that join. Camera sync and the lip-sync check follow the saved
tracks. The working video keeps its original track order.

## Picture-only lip sync

For a presenter camera (or the main rush of a single-camera talking head), `auto` samples at most six 12-second, 640-pixel windows. It cross-correlates the MediaPipe `jawOpen` blendshape with the rush's own voice envelope in the 1.5-8 Hz speech band. An in-sync jaw naturally leads its sound: `NATURAL_LEAD_MS` is **-133 ms**, measured from an in-sync public broadcast reference. The correction is `median lag - NATURAL_LEAD_MS`, rounded to whole source frames.

Ingest applies a measured value only with at least four strong windows and no more than two frames of lag spread. A reading it does not apply can still agree across most windows: at least two strong windows, more than half of those probed, within two frames. It then becomes advice: the log names the `rushes.<role>.video_delay_ms = N` setting to try and `video_delays.<role>.advice` keeps it. A source reading is not proof that the lips are off, since some faces lead their voice more than others, so check the source by eye before you set it. QA's `lip_sync` gate does not judge this reading: it checks only the offset the render adds. A missing model, no face, weak windows, a wider spread, or a correction under one frame records a zero delay and a reason. `work/ingest.json` stores each role's `video_delay_ms`, `source` (`measured`, `override`, or `none`) and compact measurement evidence under `video_delays`. Audio offsets, transcript times and cuts do not move. Run `rushes doctor sync <take-or-video> [--rush cam|main]` for the same diagnostic in human or `--json` form; its mouth-motion fallback is explicitly low-confidence and is never auto-applied.

## Which audio track is the voice

A multi-track recording (OBS with a finished mix, a raw mic, the desktop, ...) carries several audio streams. With `ingest.audio_track = "auto"` (the default), ingest reads each stream's title, or its handler name when there is no title. It takes the stream marked as the voice to edit, scoring these words with the stronger one winning:

- `edit` +8, `raw` +4, `mic` +2 (`microphone` too), `voice` +1.
- `mix`, `desktop`, `game` and `music` each score -16, so a "Mic mix" is avoided.

The best positive score wins, and a tie goes to the earlier stream. When no title marks a voice, ingest takes the first stream. For the OBS tracks "Mix (polished)", "Mic raw (edit)", "iPad" and "Desktop", it picks "Mic raw (edit)", stream 1.

To override the choice:

- A number picks that stream: `ingest.audio_track = 1`.
- Any other text picks the first stream whose title contains it, ignoring case: `ingest.audio_track = "desktop"`.
- An index past the last stream, or text that no title contains, stops the stage with a usage error that lists the streams.

The choice applies to the file the voice comes from: the main file, or the `ingest.audio` file when one is set.

The choice and the reason are logged and recorded in `work/ingest.json` under `audio_track`: file, index, title, mode, reason, every candidate with its score, the decision id `track:<10 hex>`, and `override_key: "ingest.audio_track"`. When the file has more than one audio stream, the stage also emits a `considering` / `decided` event pair, so the web UI can show the choice. `ingest.audio_track` is a safe set key, so a take's `edits.json`, an agent or the web UI can override it.

## Recordings that need a plain copy first

Rushes leaves your recordings alone. It can make a working copy in `work/clips/` for these cases.

- **Cut off or missing a duration.** Rushes uses the packets it can read. It skips corrupt packets and may convert PCM sound to FLAC. An MP4 missing its index may not open.
- **Interlaced or stretched.** Rushes deinterlaces the picture or scales it to square pixels.
- **HDR, wide colour or more than 8 bits.** Rushes converts the picture to 8-bit BT.709. It uses the recording’s colour tags to interpret HDR.

Picture conversion uses near-lossless H.264 and changes the sound to float PCM. The copy can be larger than the original. The shared cache can keep another copy. In `work/ingest.json`, `originals` names the files behind the copies and `warnings` explains the changes.

Rushes measures length from the first timestamp. The storyboard and the edit use FFmpeg to fill late starts and gaps in the voice. Small gaps can remain uncorrected. Each joined clip’s voice is padded or trimmed to fit its time in the join. Rushes stops if the sound would last more than twice as long as the picture. A recording shorter than half a second is too short to edit.

For `ingest.clips`, copying requires the same stream order, time bases and start times for the picture and every sound track.
Rushes checks each joined stream against the sum of the clip lengths, using the rounded lengths after conversion.
It allows one frame for picture timing, two timestamp ticks for sound packet rounding and up to 1,024 samples
of encoder padding for copied AAC. If a copy fails the check, Rushes converts the clips and checks again.
It stops if the converted file still fails.

## Inputs and outputs

- Input: the video and audio files in the take folder (the folder itself, not subfolders).
- `work/ingest.json`: chosen files, duration, size, frame rate, codec, rotation, audio stream count, the voice track choice (`audio_track`), audio `offsets` (seconds, plus a `_confidence` value per measured file), picture-only `video_delays`, and `picture_end`: where each picture rush's video ends. When the take's sound runs on past that point (a last line spoken after the final video frame), ingest warns, and the render holds the last picture until the sound ends.
- `work/voice.wav`: the master audio, 48 kHz mono. Rushes uses RF64 for files too large for ordinary WAV.
  When joining clips, it checks the saved sample count against the clip boundaries.
- `work/clips/` holds working copies and joined recordings.
- Helper files `work/cam_audio.wav` or `work/main_audio.wav` (8 kHz copies used for sync) when extra files exist.

A confidence below 1.5 prints a "weak peak" warning in the log. Check such an offset by ear before trusting it.

## GPU and hardware

CPU only. Converting a long 4K recording can take longer than playing it.

## How to drive it

```
rushes run <take> --taste screen-tutorial --only ingest
rushes run <take> --taste talking-head --set ingest.main='*main*' --set ingest.audio='*.wav' --only ingest
rushes run <take> --taste talking-head --set ingest.sync=none --only ingest
```

A main video with no sound track, and no `ingest.audio` file, is edited as a silent video (the stage says so). Sound that never gets over -60 dBFS counts as silent: it is not transcribed, not used to line up a camera, and not raised to the loudness target.

The stage fails with a clear message when there is no video file, when `ingest.clips` is used together with `ingest.cam` or `ingest.audio`, when only the camera file matched and `ingest.cam_as_main_when_alone` is false, or when the `ingest.audio` file has no audio stream.

## How to update the tool

Registry ids: `ffmpeg`, `ffprobe-start-time-offsets-ffmpeg-axcorr`, `face-landmarker`, `audalign` (roadmap).

```
rushes deps check ffmpeg audalign
rushes deps bump audalign
```
