# render

**Layer:** picture

## What it does

Renders the master video. Every kept piece is cut by frame index on a stream conformed to a constant frame rate (the
exact output rate, e.g. `30000/1001`): a piece starts on source frame `round((src0 + offset) x fps)` and lasts exactly `f1 - f0`
frames, so the master always has `sum(f1 - f0) = round(runtime x fps)` frames (checked; a mismatch fails with
`gate_failed`). Two paths:

- **Fast path** (no mezzanine stage enabled, no overlay in `work/overlays/<stage>.json`, no redaction box in `work/redact.json`, no intro/outro, no held first or last picture, no recording whose picture ends before the edit does, pieces in source
  order): one ffmpeg pass. The kept pieces, the
  picture plan (look, fit, optional camera picture-in-picture), burned captions and the finished audio go to the
  fastest encoder that works on the machine. The picture is encoded once.
- **Window path** (a pixel-changing stage such as skin or bokeh is enabled, overlays are registered, redaction boxes exist, or any other condition above is not met): the last
  enabled pixel-changing stage (the writer) writes `work/mezz/<piece>.mkv` and the manifest `work/mezz.json`
  (`rushes.mezz/1`: each piece written, with its range cache key, or skipped with a reason). Render reads `work/mezz`
  only when a writer is enabled, and only the pieces the manifest lists; skipped pieces are read from the source. A
  missing manifest, or a listed piece found neither in `work/mezz` nor in the range cache, fails the stage with the fix
  (re-run the writer); there is no silent fallback to the source. **Every per-piece writer produces output-rate
  frames**: exactly `f1 - f0` frames at the EDL's `out_fps`. Like matte, a writer decodes on the output grid
  (`range_cache.piece_range(p, out_fps, out_fps, offset)` through `media.cfr_filter(out_fps)`, so a 25 fps camera in a
  30 fps edit is converted once, at that decode). `rushes.mezzanine.write_piece` never converts: another rate or count
  is `gate_failed`, and render checks every piece's count again. The output is split into windows wherever the set of active overlays changes.
  Picture and overlays share integer timestamps (1001 ticks per frame at 30000/1001 fps) so the last frame
  before a window boundary keeps all its overlays. Each window reads
  its pieces through the picture plan, adds the camera picture-in-picture, blurs the redaction boxes of `work/redact.json` active in the window on each source piece before the picture plan and fit (24x down, up, Gaussian; windows also split where a box starts or ends), composites only its own overlays bottom to
  top (each shifted so its own frame 0 lands on its start) and burns the captions last in output time.
  Windows that need temporary files are written as lossless FFV1 parts. Intro and outro clips
  are conformed to FFV1 parts (plan size, exact rate, the master's colour). The intro sits in
  the EDL's frame-exact gap after the hook (the default), or at the head; the outro remains at the tail. Their audio is
  joined to the mix as PCM. Each sting part is trimmed to its counted CFR frame span and its joins dissolve in place
  for `render.bumper_transition_s` (0.3 s by default), changing no part or master frame count; 0 explicitly requests
  hard cuts. An after-hook sting also lets the presenter's natural post-word tail finish under its opening audio. The
  parts are made several at a time (below) and read as one ffconcat list with explicit durations and encoded once for
  delivery. Audio and picture must end within one frame of each other.

When a recording plays in order with occasional cards, Rushes can read the plain stretches directly during the
final encode. It makes the parts with cards in parallel and puts them back at their exact frame numbers. When
shrinking an 8-bit 4:2:0 recording, Rushes can prepare just the rectangles covered by cards of the same size.
Each card keeps its own position. An opaque card needs no background. For a translucent card, Rushes blends in the
recording inside that rectangle. If the transparency check changes from frame to frame or fails, Rushes blends the
full pictures as usual and says so. Rushes makes the full set of parts when you keep the temporary files, use a remote
worker or apply effects such as dissolves.

**Upright framing.** When a wider recording fills a 9:16 frame with `picture.fit = "crop"`, both paths use
the [Shorts face crop](shorts.md) after camera moves and before captions. The crop can follow the speaker
and change position at a new shot. It follows the largest detected face. Without a face track it stays
centred. A separate camera keeps the main screen out of face tracking.

**Several parts at a time.** On the window path the parts do not wait for each other. As many are made at once as the
step has threads (at most 8), as fit into `hardware.max_memory_gb` beside the other running steps, and as fit into the
memory that is free when the next one is about to start. If two large parts cannot fit together, Rushes can start
a smaller part while the next large one waits.
Each part counts both recordings it needs at a dissolve. If a part is too large to run alone, Rushes can divide
it at existing cuts even when keyframes are far apart. It budgets one thread per decoder first and adds threads
only when their extra pictures fit. One part always runs, even when memory is short.
Rushes splits long parts near existing cuts to avoid reading the same pictures twice. It keeps a part whole when a
filter needs earlier pictures (denoising), or when reading from an earlier keyframe would cost too much.
The frames, the order of the parts and the live picture stay the same.

For H.264 and HEVC, Rushes compares three frames at the start and three in the middle of each recording. It uses
CUDA or VA-API only when both samples match the software decode byte for byte. If a hardware decode fails, the part is
retried in software. With CUDA, available graphics memory also limits how many parts can run together.

**Uneven frame times.** A screen recorder writes a picture only when something changes. Every read starts from a
keyframe that is shown before the piece begins, so a piece that begins while nothing changes shows the picture that stood
there. FFmpeg finds a place in MP4, MOV and MPEG streams by when pictures are decoded, which can be seconds before they
are shown, so Rushes asks which keyframe a seek lands on and goes back until one is right. Where none is (or
where an editor took a stretch out of an MP4 or MOV file without encoding it again), the recording is read from its
start: slower, never another picture; the event stream says so for a file cut that way. Where the
picture ends before its file does, the last picture is held to the planned length. The log says so, and
the event stream too: in the ingest step for half a second or longer, and in the render or Shorts step, whatever the length,
for a project whose ingest did not know. A plan
that asks for more than half a second past the end of the file, and past the hold the ingest planned, fails: the
recording was replaced by a shorter one. The camera in the corner may stop before the main recording does: its last
picture is held to the end. The fast path hands an edit whose recording ends early to the window path.

**Colour** is decided once per render: the source's tags when it has a known matrix, otherwise BT.709 for HD (720 lines
and up) and BT.601 (smpte170m) for SD, always limited range. Every picture run is tagged with it, RGB(A) overlays are
converted into it, and the master carries `colorspace`, `color_primaries`, `color_trc` and `color_range`.

The picture plan's measured exposure curve is role-aware: the main camera and a separate camera picture-in-picture use their own recorded constant curve. Camera overlays and presenter clips consume that same record before render, while a screen base remains unchanged.

**Render gates:** the master has exactly the planned frames (edit plus bumpers) and A/V durations within one frame.
Render deletes `out/qa.json` when it starts and writes a failing one (`render.frame_count` or `render.av_duration`)
when one of its gates fails, so `rushes publish` (which also needs render then qa done in `state.json`) never ships an
ungated master.

## Status

Fast path and window path, frame-exact. Overlays come from `work/overlays/<stage>.json` (`{id, kind, owner, out0, out1, box, clip, z}`, one file per registering stage, cleared when that stage starts,
box normalised to the frame); [camoverlay](camoverlay.md) and [graphics](graphics.md) are two stages that register them.

## Why this tool

- **FFmpeg** (LGPL, GPL when built with x264 or x265; called as a separate program) is the only engine that covers every hardware encoder.
- `auto` picks the first GPU encoder that passes a real 0.2 s test encode (listing an encoder is not proof that it works). The probe result is cached per ffmpeg build in `~/.cache/rushes` (set `RUSHES_CACHE` to move it).
- If the GPU encode fails at run time, render retries on CPU.
- Codec per accel: h264, hevc and av1 are mapped to `h264_nvenc`, `h264_vaapi`, `h264_qsv`, `h264_videotoolbox`, `h264_amf` (and the hevc and av1 equivalents where they exist), with `libx264`, `libx265` and `libsvtav1` on CPU.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| SVT-AV1 | BSD-3-Clause-Clear plus AOM patent licence | Used for CPU AV1. |
| HyperFrames | Apache-2.0 | Draws the cards of the [graphics](graphics.md) stage as alpha clips, which this stage composites. |
| Remotion | Source-available | Plugin only. |
| MLT / melt | LGPL-2.1, some modules GPL | Plugin only; an export target, not the renderer. |
| MoviePy, Blender VSE | MIT, GPL | Not used (too slow for this job). |

## Profile keys it reads

`[render]`, `hardware.accel`, `hardware.encode`, `hardware.where.render`, `hardware.codec`, `hardware.quality`, `captions.burn`, `captions.mode`, `brand_values.font`, `brand_values.font_dir`, `brand_values.logo`, `brand_values.templates_dir` (whether a card holds a generated picture), `transitions.bumper`, `cache.range_max_gb` (mezzanine pieces restored from the range cache), `stages.skip`, `skin.enabled`, `bokeh.enabled` (which stage writes the mezzanine).

| Key | Default | Meaning |
|---|---|---|
| `render.width` | `1920` | Master width in pixels. |
| `render.height` | `1080` | Master height in pixels. |
| `render.fps` | `0.0` | Master frame rate; 0 keeps the source rate. |
| `render.upscale` | `false` | `false`: a main rush smaller than `width` x `height` in both directions is rendered at its own size (see below). `true`: always `width` x `height`. |
| `render.audio_bitrate` | `"384k"` | AAC bitrate. |
| `render.intro` | `""` | Intro clip; played after the opening hook, or in front of the edit with `intro.place = "start"` or when the edit is too short for a hook. |
| `render.outro` | `""` | Outro clip joined after the edit. |
| `render.bumper_transition_s` | `0.3` | In-place picture dissolve and presenter-tail overlap at sting edges; `0` requests hard cuts. |
| `render.watermark` | `false` | Lay a brand mark (watermark / corner bug) over the delivered video (below). |
| `render.watermark_image` | `""` | The mark's image (a PNG keeps its transparency); empty = the brand file's `logo`. |
| `render.watermark_corner` | `"top-right"` | `top-left`, `top-right`, `bottom-left` or `bottom-right`. |
| `render.watermark_size` | `0.1` | The mark's width as a share of the frame's short side. |
| `render.watermark_opacity` | `0.8` | Opacity of the mark. |
| `render.watermark_start` / `render.watermark_end` | `0.0` | Seconds of the delivered video the mark shows between; end `0` = to the end. |
| `render.export_timeline` | `true` | Read by `cut`, which writes the timeline. `"layered"`: this stage also writes `out/timeline-layered.otio`, every layer on its own track. |
| `render.mezzanine` | `"ffv1"` | Codec of the pieces that skin and bokeh write: `ffv1` (lossless) or `prores` (ProRes 422 HQ, one more near-lossless generation). Window parts are always FFV1. |
| `render.keep_mezzanine` | `false` | Keep `work/mezz/` after the master passes QA, and `work/render/` until then (a pass always removes it). With `false`, window parts go after every render and the mezzanine at the end of a run whose own QA passed and that succeeded (once a reframed Short is done with it); a later render links the pieces back from the range cache (the writer does not run again unless its inputs changed), so only the window render is repeated. |
| `hardware.accel` | `"auto"` | `auto`, `cpu`, `cuda`, `rocm`, `vulkan`, `vaapi`, `qsv`, `amf`, `metal`, `videotoolbox`, `directml`, `openvino`. |
| `hardware.codec` | `"h264"` | `h264`, `hevc` or `av1`. |
| `hardware.quality` | `20` | CRF, CQ or QP scale; lower is better. 18 to 22 is visually lossless for most footage. |
| `captions.burn` | `true` | Burn captions in. |
| `brand_values.font` | from the brand file | The caption font. For Inter, Instrument Serif, Anton and Abril Fatface, which come with Rushes, no folder is needed. |
| `brand_values.font_dir` | from the brand file | Font folder passed to libass. Empty: the folder of the font above when it comes with Rushes, else Inter's. |

**No upscaling.** A 640x360 rush under the default 1920x1080 frame renders at 640x360: upscaling costs encode time
and file size and adds no detail. The frame keeps the taste's aspect ratio, and its sides are the smallest even
sizes not below the rush's (a 640x480 rush under 1920x1080 gives 854x480). The cap applies only when the main rush
(after rotation) is smaller in both directions, so a landscape rush under a vertical taste keeps the taste's size.
It is applied when the run starts, so every stage, the QA `resolution` gate and the cache keys use the same size, and
the log of the run says it (`render: 640x360 for the 640x360 source (not upscaled to 1920x1080; ...)`). A taste or platform that needs a
fixed size sets `render.upscale = true`.

Intro and outro clips are conformed to the master size, frame rate and colour as lossless parts and go through the same single delivery encode.
`rushes style sting [--kind outro]` draws one from the brand file (docs/profiles.md).

**Montage opener or closer.** `rushes montage <take> [--kind outro] [--bpm B --beat0 S] [--protect X,Y,W,H]
[--contact-sheet sheet.png]` builds a wall of outputs for a release or promo video: only the files `montage.source`
supplies (a folder of clips and stills, or `runs`, the take's earlier outputs), each listed with its sha256 in the
manifest beside the clip (`<clip>.json`). The grid multiplies 1, 4, 16, 64, ... tiles up to `montage.max_tiles`, one
step per beat on the given beat grid (else every 0.5 s); each tile is cut from the middle of a real frame at its own
aspect, touching tiles come from different files, and `montage.seed` fixes the layout. `montage.tilt` tips the last wall back like a floor over 24 frames.
`montage.resolve_to` (an SVG or PNG logo) resolves the wall into the mark: the cells it covers keep their tiles, the
others fade, and the mark holds 1.25 s with no picture change. No tile covers the taste's one-line caption read or a
`--protect` box (a face). The manifest's gates: `montage_read_clear`, `montage_sources_supplied`,
`montage_mark_coverage` (lit cells within 2 % of the mask's area), `montage_mark_shape` (they hold at least 92 % of
the mask's ink, so the wall reads as the mark; raise `montage.max_tiles`, often to 1024, when either fails) and
`montage_hold_still`; the command fails when one does. Off by default (`montage.source = ""`).

**Sound peaks.** A lossy sound encode adds a little to the loudest peaks, and on drums or room noise now and then a
lot. After the encode, Rushes reads the finished sound back. If the peaks stay at or below half of full scale,
it skips a second scan of the mix. Otherwise it checks for peaks more than 0.4 dB above the mix's loudest one.
It turns the mix down for those moments only (about a tenth of a second) and makes the sound again, copying the
picture. The log says when it did.

**Watermark.** With `render.watermark = true` the mark (`render.watermark_image`, else the brand logo) is laid over
the picture in that same delivery encode (fast path: the single-pass graph), after the captions and before the
fade-up and fade-down, so it fades with the picture and adds no pass. It sits `3.5 %` of the short side in from its
corner, never over an intro or outro sting (a sting carries its own branding). Turned on with no image, or a missing
one, the render fails with the fix. Shorts do not carry it.

With `intro.place = "after_hook"` (the default) the video opens on speech. The audio stage makes the EDL's sting span part of the mix timeline and replaces that span—not the whole mix—with the conformed intro audio before finishing, so music starts once under the hook and ambience, captions and later cues keep their final output times. Render inserts the conformed intro picture into the same span and muxes the already-finished mix.

## Inputs and outputs

- Input: `work/edl.json`, `work/picture.json`, `work/captions.ass`, `work/mix.wav`, `work/ingest.json`, and when present `work/overlays/<stage>.json` (with its clips); with a writer enabled, `work/mezz.json` (the render is keyed on the manifest, not on the folder) and the pieces it lists.
- `out/master.mp4`: the master (faststart MP4, AAC audio). Like every video Rushes makes, it carries nothing the camera or phone wrote into the recording (location, device, owner, recording time, chapters).
- `out/master.json`: file, runtime, size, encoder used, whether captions were burned, piece count, path (`fast` or `windows`), frames, what in it was generated (`generated`), and on the window path the number of windows before long ones were split (`windows`), the codec of the parts (`mezzanine`, always `ffv1`), the writer, and the size of the parts (`parts_bytes`, with which the next run reckons the space it needs).
- `work/render/` (window path; kept only with `render.keep_mezzanine`, and only until QA passes): `window_NNNN.mkv` parts, `intro.mkv`/`outro.mkv`, `joined.ffconcat`, `audio_full.wav` (with bumpers), filter scripts.
- `work/master.filter`: the ffmpeg filter graph, useful when debugging a look.

## GPU and hardware

| Role | Backends (fastest first) |
|---|---|
| encode | cuda, videotoolbox, qsv, vaapi, amf, cpu |
| decode (declared) | cuda, videotoolbox, qsv, vaapi, cpu |

`hardware.encode` names the encoder, apart from `hardware.accel`. On the window path an NVIDIA card also decodes H.264 and HEVC recordings when its pictures match the software decode byte for byte. `hardware.accel = "cpu"` or `hardware.where.render = "cpu"` turns that off; `hardware.encode = "cpu"` does not. The fast path decodes in software. A paired computer can do the last encode ([remote workers](../remote-workers.md)). Run `rushes doctor` to see which encoders were detected and which passed the live probe.

## How to drive it

```
rushes run <take> --taste talking-head --only render
rushes run <take> --taste talking-head --set hardware.accel=cpu --only render
rushes run <take> --taste talking-head --set hardware.codec=hevc --set hardware.quality=22 --only render
rushes run <take> --taste talking-head --set render.intro=./intro.mp4 --set render.outro=./outro.mp4 --only render
rushes run <take> --taste talking-head --set render.intro=./intro.mp4 --set intro.place=start --from cut
rushes run <take> --taste vlog --set render.width=3840 --set render.height=2160 --only picture captions render
```

## How to update the tool

Registry ids: `ffmpeg`, `hardware-encoder-auto-select`, `svt-av1`, `opentimelineio`, `hyperframes` (see [graphics](graphics.md)), `remotion` and `mlt-melt` (plugins).

```
rushes deps check ffmpeg svt-av1
rushes deps bump svt-av1
```

FFmpeg is installed from your system package manager. The registry pin records the version Rushes was tested with.
