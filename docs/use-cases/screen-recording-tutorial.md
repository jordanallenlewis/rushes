# Turn a screen recording into a tutorial

Auto-edit a screen recording with voice-over into a captioned tutorial on your own computer, with your camera in a
corner of the screen, filler words trimmed and chapters in the description.

## You need

- A screen recording with your voice, and optionally a camera file (any file whose name contains `cam`).
- Rushes installed with `matte` and `ocr`: `pipx install --force "rushes[asr,align,face,serve,matte,ocr]"` (set up FFmpeg first, see
  [install](../how-to/install.md)).
- The core models downloaded once: `rushes models fetch --core` (about 400 MB; word timing, face
  finding and skin evening need them). The speech model downloads by itself at the first transcription.

## Steps

1. Put the files in one folder. The camera file is matched by `*cam*` (`ingest.cam`); the other video is the screen.

   ```text
   my-tutorial/
     screen.mp4
     cam.mp4
   ```

   The files need not start together; ingest aligns them by their audio.
2. Run the profile:

   ```bash
   rushes run ./my-tutorial --profile screen-tutorial
   ```

3. Look at the result and the decisions behind it:

   ```bash
   rushes review ./my-tutorial --profile screen-tutorial
   ```

## What you get

```text
my-tutorial/_rushes/screen-tutorial/
  out/master.mp4          the tutorial, captions burned in
  out/captions.srt|vtt    caption tracks
  out/meta.json           title, description with chapters, tags, privacy = private
  out/qa.json             every gate, pass or fail
  work/                   transcript, edit list, what each stage decided
```

The profile pauses are capped at 0.9 s so viewers can read the screen, fillers and false starts are trimmed at word
level, and the screen is padded rather than cropped so UI is never cut off. Your camera sits in a bottom corner
(`camoverlay`, see [camera-overlay.md](../how-to/camera-overlay.md)) and fills the frame for about a third of the
video (`[layout]`).

## Secrets on screen

The scan stage checks the kept transcript for keys, tokens, passwords and personal data. With OCR it also reads kept
frames and blurs a hit on screen instead of failing the run:

```bash
rushes run ./my-tutorial --profile screen-tutorial --set scan.ocr=true
```

You can add your own blur boxes under `redact` in `edits.json` ([scan.md](../stages/scan.md)).

## Steer it

- Change any profile key without editing files: `--set cut.max_pause=0.7`, `--set camoverlay.style=circle`,
  `--set captions.position=0.9`. Only the stages that read that key and the ones that use their results re-run.
- Pin the camera corner with `camoverlay.corner` (`bottom-left`, `bottom-right`, `top-left`, `top-right`).
- Override single decisions in `my-tutorial/edits.json`: `{"cut": [12], "keep": [7]}` (sentence ids are in
  `work/transcript.txt`), plus `chapters` to rename chapters.
- Work in the browser: add the `serve` extra ([Extras](../how-to/install.md#extras)), then `rushes serve --root . --open`. You follow the run,
  change the cut, captions and look, and sign off ([gui.md](../how-to/gui.md)).
- Draw chapter labels on screen with `--set chapters.strip=true` ([chapter-strip.md](../stages/chapter-strip.md)).

## Limits today

- On-screen redaction needs `scan.ocr = true`; moving or scrolling text can leave a blur box between samples, and a
  secret spoken aloud is cut or fails the run (`scan.on_hit`), it is not blurred.
- The camera overlay and the face-based framing need a face track; without a camera file the tutorial is screen only.
- Rushes goes closer to the screen only when its text is too small to read (`screen.reframe`, see
  [zooms](../how-to/zooms.md#zoom-on-a-screen-recording)).
- Rushes is in beta: check the master and `out/qa.json` before you publish.

## Related

- [camera-overlay.md](../how-to/camera-overlay.md), [graphics.md](../how-to/graphics.md)
- [scan stage](../stages/scan.md), [captions stage](../stages/captions.md)
- [local-gpu.md](local-gpu.md), [shorts-from-long-video.md](shorts-from-long-video.md)
