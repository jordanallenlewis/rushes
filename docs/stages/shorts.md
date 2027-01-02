# shorts

**Layer:** derived

## What it does

Finds stand-alone moments in the kept speech and renders each as a vertical 9:16 clip. A window is a run of whole kept sentences that starts on a strong opener and ends on a full stop, so a clip never starts or ends mid-thought.

### Choose them yourself

`edits.json` `"shorts": [{"from": 3, "to": 10}]` makes exactly that Short: from the start of sentence 3 to the end of sentence 10 **in the finished video**. Each entry is one Short, in that order, and the window finder is not asked. These choices override the score, a positive `shorts.count` and the length settings. Both `shorts.enabled = false` and `shorts.count = 0` turn Shorts off and keep your choices for later.

- As soon as the cut is ready, the picker shows the words left in each sentence, even before captions are made.
- The order is the one of the finished video. With an opening taken from later in the recording, sentence 3 can come before sentence 0, and `{"from": 3, "to": 1}` is then a passage. A line that plays twice (in the opening and in its own place) counts where the passage gets shortest; the studio marks the sentences it uses and says so.
- A range whose first or last sentence is not in the finished video, or that runs backwards there, is left out and says so: a `notice` event, the run's `warnings`, and `not_made` in `shorts.json`. It is never another passage.
- When a sentence between the first and the last is not in the finished video, the Short is made without it and says which one: in the run's `warnings`, in the item's `note` in `shorts.json`, and beside the Short in the studio and in `rushes edits shorts`.
- The clip's margins stop at the words before and after it.
- In the studio: **Outputs**, **Choose the Shorts**, then press the first and the last sentence. In a terminal: `rushes edits shorts <take>` lists the sentences with their numbers and `rushes edits shorts <take> 3-10 14-20` chooses (`auto`: Rushes picks again). Each choice is one change that can be undone.

With `shorts.fit = "reframe"` (the default), each Short is built from the master's own picture, not from the raw source:

- **Base.** On a take with a separate camera recording that has a face track, the Short is cut from the camera, with its own grade and redactions (`shorts.base = "auto"`). `main` always takes the main recording, `cam` the camera when there is one.
- **Picture.** The frames come through the render's window path. Those are the mezzanine pieces when skin or bokeh ran (so the retouch and background blur are kept), or else the source pieces, with redaction and the picture plan (denoise, LUT, eq).
- **Crop.** A 9:16 crop the full height of the frame, centred on the face from the [analyze](analyze.md) face track. It holds still for each sentence group (`shorts.group_s`). Between groups it eases (smoothstep, at least `shorts.move_s`, never faster than `shorts.max_speed`), or reframes instantly when the group starts on an edit cut, where the jump cut hides it. A hold is split when the subject would leave it, so the face is inside the crop on every frame. Without a face the crop stays centred, or holds its last position. The face is aimed at the middle of the platform's safe width.
- **Scale.** The crop is applied per frame with `sendcmd` on a `crop`, followed by one lanczos scale. It never uses `zoompan`.
- **Overlays.** Rushes lays out the wide version's overlays again for vertical. The chapter strip, drawn scenes and words shown large are made for the wide frame and never go into a Short. A text card (lower third, number card) keeps its size in pixels at the Short's width, never below `qa.min_text_px` at 1080 px of width, and sits in the free zone nearest its band. A full-screen insert (B-roll) can fill the width above or below the face. A card that has no room beside it can sit in its corner. The small presenter cut-out is left out when the Short already shows the presenter.
- **Captions.** One fixed position for the whole Short: re-burned last in a band just above the platforms' bottom UI zone and centred in the safe width, clear of the right-hand buttons. `captions.mode = "running"` uses the vertical word-highlight style, or what `captions.highlight` asks for when the taste sets it (`keywords`, `none`); `off` burns no captions; `emphasis` reuses only the cards selected for the master that fall in this window, with their exact words, accent and timing shifted into Short-local time. The master's 16:9 captions are never in the Short.
- **Safe zones.** Taken from the vertical platform files: `safe_bottom_px`, `safe_right_px` and `safe_top_px`, stated at 1080x1920. If the taste lists no vertical platform, the built-in `shorts` platform is used.

- **Camera moves are ignored.** The push-ins and punch-ins of the moves stage (`work/moves.json`) are applied to the master only. A Short is cut from the base picture before any move, where the face track is true, so a move is never applied twice and the Short does its own reframing.
- **Picture-in-picture.** `picture.layout = "pip"` is not carried into a reframed Short of the main recording (`pip` in `shorts.json` says so); the [camoverlay](camoverlay.md) camera card is left out of a Short with a face (the Short already shows the presenter).
- **No room.** Rushes leaves out an overlay that has no room or cannot stay readable and lists the reason in `overlays_skipped`.
- **Tall sources.** A source taller than 9:16 (a phone frame) is cropped full width, and the crop's height is placed on the face (static for the Short).
- **Beside the master, not after it.** Shorts never read `out/master.mp4`: they are rebuilt from the layers the master is made of, so the stage starts as soon as those exist and runs alongside the render and qa ([pipeline-order](../explanation/pipeline-order.md)). A master that fails a qa gate does not stop the Shorts, which have their own gates; publishing still needs a passed master.
- **The mezzanine.** Neither qa nor this stage removes `work/mezz`. The runner removes it at the end of a run only when the whole run succeeded and its own qa stage passed the master (a passed `out/qa.json` left by an earlier run does not count), any requested reframed Shorts are done and `render.keep_mezzanine` is off. A run needs those pieces for Shorts only when the step runs with `shorts.enabled = true`, `shorts.count > 0` and `shorts.fit = "reframe"`. A failed or ungated master keeps it for the re-render, and so does a run that stopped before qa or before its Short. A piece that is gone anyway is linked back from the range cache. If it was pruned there too, the Short is built from the source pieces (no skin or bokeh look): a WARNING in the log, a `notice` event (kind `warning`, with the fix), `mezzanine_fallback` in `shorts.json`, and a warning in the review pack.

`blur` (the source letterboxed on a blurred fill), `crop` (a centre crop) and `pad` (bars) are a single pass from the source. When a Short crosses an after-hook sting, source redactions after it are shifted onto the collapsed A-roll stream before the sting picture is inserted, so their frame ranges still match the final timeline.

**Audio.** The finished mix is cut to the window with short fades (50 ms in, 250 ms out), then renormalised to `shorts.target_lufs` / `shorts.true_peak` (default -14 LUFS / -1 dBTP). This uses the audio chain's own gain solver, with the true-peak limiter in the loop.

**Gates.** Like the master's: exactly the window's frames, and audio and picture within one frame of each other.

**Layout warnings.** For each reframed Short, Rushes checks the final pixel boxes of all visible overlays, including credits, against the Short's safe area, face and caption band. It also checks text size and overlaps. An insert may reach the sides of the picture, and a card may sit inside its insert. If a check fails, Rushes warns and still saves the clip. Look under `layout_gates` in `out/shorts.json` for the affected overlays and review them in the clip.

**Review.** Every Short has a review id, `short:<h>`, anchored on the take time of its first sentence, so it survives cuts earlier in the edit. Every crop hold has its own `crop:<h>` id. Both are listed in the review pack (`rushes review-pack`).

## Why this tool

- The window finder is deterministic. Only with saved job choices (`llm.routing`) may a model pick the first of the valid windows ([models](../models.md#choosing-services-by-job)). The finder keeps only windows between `min_s` and `max_s` seconds of output time, skips windows that open with a connective ("and", "so", "but", "this"), ends on a sentence that finishes with `.` or `!`, and scores on opener strength, filler density, back-references ("as I said", "earlier") and closeness to the middle of the length range. Chosen windows do not overlap.
- Rendering reuses the `render` window path and encoder, so the mezzanine, overlays, GPU encoder and CPU fallback behave the same way as for the master.
- Running captions reuse the chunking rules from [captions](captions.md) in `highlight` style: one line in every fit, with aligned word colour. A line targets 18 characters and is never longer than the upright picture's own safe width allows, measured in the font, size and outline that draw it: a longer one becomes more captions, and a single word too wide for the line is drawn smaller. Emphasis Shorts reuse the selected records from `work/captions.json` instead of selecting a denser set.
- Shorts and upright masters share the same 9:16 face crop. Camera moves use the recording's own shape.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| AutoClip | MIT | Clip selection for podcasts and talking heads; a possible helper. |
| OpenShorts | MIT core; some parts source-available commercial | Plugin only. |
| RF-DETR | Apache-2.0 (listed sizes only) | Roadmap: subject tracking. |
| MediaPipe | Apache-2.0 | Used through the face track of the [analyze](analyze.md) stage (engine `face/mediapipe`). |
| PySceneDetect | BSD-3-Clause | Possible shot boundaries for window edges. |
| Ultralytics YOLO | AGPL-3.0 | Plugin only. |

## Profile keys it reads

`[shorts]`, `captions`, `brand_values`, `picture`, `platforms`, `llm`, `transcribe.language`, `scan.words`, `scan.secrets`, `scan.pii`, `render.intro`, `hardware.accel`, `hardware.encode`, `hardware.codec`, `hardware.quality`, `render.audio_bitrate`, `cache.range_max_gb`, `camoverlay.enabled`, `graphics.enabled` and the mezzanine stages' switches.

| Key | Default | Meaning |
|---|---|---|
| `shorts.enabled` | `true` | `false` makes none: an empty list, as with `count = 0`. |
| `shorts.count` | `1` | How many clips to cut when none are chosen in `edits.json`, 0 to 10. 0 writes an empty list. |
| `shorts.min_s` | `20.0` | Shortest clip in seconds. |
| `shorts.max_s` | `60.0` | Longest clip in seconds. |
| `shorts.width` | `1080` | Clip width. |
| `shorts.height` | `1920` | Clip height. |
| `shorts.fit` | `"reframe"` | `reframe`, `blur`, `crop` or `pad`. |
| `shorts.base` | `"auto"` | reframe: which recording is cropped (`auto`, `main`, `cam`), see above. |
| `shorts.group_s` | `6.0` | reframe: sentences are grouped until a group lasts this long; the crop holds still per group. |
| `shorts.move_s` | `0.5` | reframe: the shortest eased move between groups (s). |
| `shorts.max_speed` | `0.6` | reframe: the fastest crop move, in source frame widths per second. |
| `shorts.target_lufs` | `-14.0` | Integrated loudness of each Short. |
| `shorts.true_peak` | `-1.0` | True-peak ceiling of each Short (dBTP). |
| `captions.max_chars` | `32` | The portrait default is 18. A longer setting of your taste is used as far as the safe width allows. |
| `hardware.accel`, `hardware.codec`, `hardware.quality`, `render.audio_bitrate` | see [render](render.md) | Encoder choice and AAC bitrate. |
| `picture.*` | see [picture](picture.md) | Denoise, LUT and eq filters carry over. |
| `platforms` | `["youtube"]` | Vertical platform files give the safe zones (the built-in `shorts` one when none is listed). |

## Inputs and outputs

- Input: `work/edl.json`, `work/ingest.json`, `work/words.json`, `work/trims.json`, `work/transcribe.json`, `work/captions.json`, `work/mix.wav`, `work/picture.json`, `work/sentences.json`, `work/analysis.json`, `work/redact.json`, the mezzanine manifest (when skin or bokeh ran), the overlay manifests and their clips, and the take's `edits.json` (never the master or its qa verdict).
- `out/short_1.mp4`, `out/short_2.mp4`, ...: the clips, each a little longer than its window (up to 0.2 s before, 0.35 s after).
- `out/shorts.json`: `{schema, items: [...]}`, one item per Short; with a choice also `chosen` (the choice they were made for) and `not_made` (`from`, `to`, `message`, `fix`). Each item has: window ids, times, score for an automatic pick, the words left in that window (`text`) and a record of which cut made the clip (`cut_hash`), the file and the encoder used, a title from the start of that text, `audio` (target, gain, measured LUFS and true peak); `id`, `key` and `rev` (review); `generated` (what was generated in it); and for `reframe`, `crop` (the size, holds with their `crop:` ids and reasons, moves), `overlays` (where each was laid out, with `short_text_px` for cards), `overlays_skipped` (and why), `layout_gates` (text size, overlap, face, captions, safe box), `captions` (the band) and `safe` (the safe box).
- `work/short<N>.ass`, `work/short<N>.wav`, `work/short<N>.crop`: the captions, audio and crop path (a `sendcmd` script) of each clip.

The stage deletes clips with higher numbers than it made this time. If it makes none, it deletes all the numbered Shorts in `out/`. Skipping the stage leaves the files alone.

If no window of whole sentences fits the length range, the list is empty and the log says so. If Rushes cannot read the cut or the transcript, or finds no words for a chosen clip, it stops before replacing any clips.

## GPU and hardware

| Role | Backends (fastest first) |
|---|---|
| encode | cuda, videotoolbox, qsv, vaapi, amf, cpu |

Same selection and CPU fallback as `render`.

## How to drive it

```
rushes run <take> --taste talking-head --only shorts
rushes run <take> --taste talking-head --set shorts.count=3 --set shorts.max_s=45 --only shorts
rushes run <take> --taste talking-head --set shorts.fit=crop --only shorts
rushes run <take> --taste short-vertical
rushes publish <take> --taste talking-head --short 1 --dry-run
```

To skip shorts for a video type, set `stages.skip = ["shorts"]` in the taste.

## How to update the tool

Registry ids: `autoclip`, `openshorts` (plugin), `rf-detr` (roadmap), `mediapipe` (see [analyze](analyze.md)), `pyscenedetect`, `ffmpeg`.

```
rushes deps check rf-detr mediapipe
rushes deps bump rf-detr
```
