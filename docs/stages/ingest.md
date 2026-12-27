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
| `ingest.clips` | `""` | Glob for several recordings to join into the main one, in name order (`line2` before `line10`). When size, frame rate, codecs and audio format all match, their streams are copied, not encoded again. When any clip differs (another device, a clip with no sound), every clip is conformed to the first one: its shown size (others scaled to fit, padded black), constant frame rate, pixel format and colour, sound at 48 kHz, silence for a clip without sound. Each clip keeps its length rounded to whole frames, and the result is lossless FFV1 in `work/clips/joined.mkv`, which is large. HDR and 10-bit clips are brought to ordinary colours on the way; the result is then near-lossless H.264. Clips with different numbers of audio tracks are refused. `ingest.json` `clips` says where each lies. Not with `ingest.cam` or `ingest.audio`. |
| `ingest.cam` | `""` | Glob for a separate camera file (picture-in-picture layouts). Empty means none. |
| `ingest.cam_as_main_when_alone` | `false` | When true, a sole file matched by `ingest.cam` becomes the main video. `news-explainer` enables this for presenter-only takes; other built-in profiles keep the missing-main failure. |
| `ingest.audio` | `""` | Glob for a separate audio recorder file to use as the master audio. Empty means the main file's own audio. |
| `ingest.audio_track` | `"auto"` | Which audio stream is the voice: `auto`, a stream index (`0` = first), or part of a stream title. See below. |
| `ingest.sync` | `"xcorr"` | `xcorr` measures offsets by audio cross-correlation. `none` assumes all files start together (offset 0). |
| `rushes.main.video_delay_ms` | `"auto"` | Picture-only milliseconds for the main rush. A number overrides measurement; positive selects a later picture frame. |
| `rushes.cam.video_delay_ms` | `"auto"` | The same picture-only setting for the camera rush. |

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

Most recordings are read as they are. Four kinds get a copy in `work/clips/` once, so that every later step sees the same whole pictures. The log and `warnings` in `work/ingest.json` say so. `originals` names the recording behind each copy, and `clips` and `clip_files` name the one behind the main copy, as for joined clips. Your own file is never changed.

- **Cut off** (the recorder crashed, or the copy stopped): the streams are copied unchanged up to the last whole packet, and the take is as long as that. An MP4 without its index cannot be opened by any player; Rushes says that the file is not complete.
- **Interlaced** (camcorders, tape): each pair of fields becomes one whole frame at the recording's frame rate, so moving edges have no comb lines.
- **Stretched pixels** (HDV, DV): scaled to square pixels, so the picture has its real shape.
- **HDR (HLG, PQ) and every recording with more than 8 bits:** brought to ordinary colours, BT.709 in 8 bits, and marked as that. HDR brightness is rolled off so that white paper stays a bright white and only the lights above it are pressed together (`rushes/sdr.py` names the standards). The step from 10 to 8 bits is dithered, so skies and walls get no bands. It needs no optional FFmpeg filter.

All but the first are encoded near-lossless (H.264, CRF 12) with the sound as it was. That is one more encode of the whole recording, and the copy can be larger than a phone's file. It is made once and used again while the recording is the same. Joined clips (`ingest.clips`) are made plain while they are joined, so HDR and ordinary clips can be mixed. Extra clips, an intro and an outro are converted where they are read, without a copy.

The voice is read by the time stamps in the recording: when it starts later than the picture, or has a hole, the gap is silence. Only a step that lasts counts (40 ms or more), so a recorder that stamps its sound unevenly loses nothing (`rushes/sound_clock.py`). Every joined clip is heard on its own clock, so sound that is some milliseconds shorter than its picture does not add up. The final check measures the result ([`recording_sync`](qa.md)). A recording shorter than half a second is refused.

## Inputs and outputs

- Input: the video and audio files in the take folder (the folder itself, not subfolders).
- `work/ingest.json`: chosen files, duration, size, frame rate, codec, rotation, audio stream count, the voice track choice (`audio_track`), audio `offsets` (seconds, plus a `_confidence` value per measured file), picture-only `video_delays`, and `picture_end`: where each picture rush's video ends. When the take's sound runs on past that point (a last line spoken after the final video frame), ingest warns, and the render holds the last picture until the sound ends.
- `work/voice.wav`: the master audio, 48 kHz mono.
- `work/clips/`: the joined recording, when `ingest.clips` matched more than one file.
- Helper files `work/cam_audio.wav` or `work/main_audio.wav` (8 kHz copies used for sync) when extra files exist.

A confidence below 1.5 prints a "weak peak" warning in the log. Check such an offset by ear before trusting it.

## GPU and hardware

CPU only. Decoding and the correlation are cheap.

## How to drive it

```
rushes run <take> --profile screen-tutorial --only ingest
rushes run <take> --profile talking-head --set ingest.main='*main*' --set ingest.audio='*.wav' --only ingest
rushes run <take> --profile talking-head --set ingest.sync=none --only ingest
```

A main video with no sound track, and no `ingest.audio` file, is edited as a silent video (the stage says so). Sound that never gets over -60 dBFS counts as silent: it is not transcribed, not used to line up a camera, and not raised to the loudness target.

The stage fails with a clear message when there is no video file, when `ingest.clips` is used together with `ingest.cam` or `ingest.audio`, when only the camera file matched and `ingest.cam_as_main_when_alone` is false, or when the `ingest.audio` file has no audio stream.

## How to update the tool

Registry ids: `ffmpeg`, `ffprobe-start-time-offsets-ffmpeg-axcorr`, `face-landmarker`, `audalign` (roadmap).

```
rushes deps check ffmpeg audalign
rushes deps bump audalign
```
