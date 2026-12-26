# Edit a podcast clip

Clean up, level and caption a two-person podcast or interview recording on your own computer, and cut short clips
from it.

## You need

- A recording of the conversation: a wide-shot video, and optionally a separate audio recorder file.
- Rushes installed for your own footage ([install](../how-to/install.md#pick-your-install)).

## Steps

1. Name the files so the profile finds them: the video matches `*wide*` (`ingest.main`) and the recorder file
   matches `*recorder*` (`ingest.audio`).

   ```text
   my-podcast/
     wide.mp4
     recorder.wav
   ```

2. Run the profile:

   ```bash
   rushes run ./my-podcast --profile podcast-2cam
   ```

3. Check the numbers: `out/qa.json` lists loudness, true peak, pauses and caption reading speed.

## What you get

```text
my-podcast/_rushes/podcast-2cam/
  out/master.mp4          the episode, captions burned in
  out/captions.srt|vtt    caption tracks
  out/meta.json           title, description with chapters, tags
  out/short_1.mp4 ...     three vertical clips (shorts.count = 3, 25 to 60 s)
  out/shorts.json         window, score and text of each clip
  out/qa.json             every gate
```

The profile keeps restarted sentences, and also sentences that are only "um" or talk to the editor (`retakes.enabled =
false`). It caps pauses at 1.0 s, de-esses, and uses a
steady level target of -14 LUFS (the YouTube reference). It adds no music, ambience or sound effects.

## Steer it

- Pacing and sound: `--set cut.max_pause=0.8`, `--set audio.target_lufs=-16`, `--set audio.deess=false`.
- Captions: `--set captions.max_chars=28`, `--set captions.position=0.9`.
- Clips: `--set shorts.count=5 --set shorts.max_s=45` ([shorts-from-long-video.md](shorts-from-long-video.md)).
- Fix one decision: put `{"cut": [41], "keep": [7]}` in `my-podcast/edits.json` (ids from `work/transcript.txt`).
- Inspect a profile before running it: `rushes profile explain podcast-2cam`.

## Limits today

- `podcast-2cam` is a stub: it works on the wide shot only. Switching between two cameras by who is speaking
  (speaker detection) is on the roadmap ([cut.md](../stages/cut.md)).
- There are no speaker labels in the transcript or captions yet; the transcript is a single stream.
- A separate recorder file is used for audio alone, and multi-track mixing per speaker is not done.
- Clip windows come from the transcript, not from audience data: review each clip before posting. Shorts are
  reframed on the face track, so a two-person wide shot may crop to one speaker.
- Rushes is in beta: check `out/qa.json` and the master by eye.

## Related

- [shorts-from-long-video.md](shorts-from-long-video.md)
- [audio stage](../stages/audio.md), [captions stage](../stages/captions.md)
- [profiles.md](../profiles.md), [local-gpu.md](local-gpu.md)
