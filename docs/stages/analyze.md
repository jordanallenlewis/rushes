# analyze

**Layer:** source (after ingest)

## What it does

For every rush with picture (the main file and, when there is one, the camera file), one decode makes a low-rate
proxy: `[analyze] fps` samples per second, at most `[analyze] width` pixels wide. On that proxy it builds:

- **A face track** through the `face` engine port: the largest face per sample, median-filtered over about one second
  that never crosses a scene cut. A sample has a face when most of its window does (a single missed detection inside
  a run is bridged, a single stray hit is dropped); the window's boxes are gated to one face first (two people seen in
  turn are never averaged), and its box, score, yaw and pitch are their medians. Each sample also says whether the face is
  **frontal** (looking roughly at the camera).
- **Screen activity**: the mean absolute luma difference between samples at half the proxy width, 0..1, averaged per
  second of the rush.
- **Scenes**: hard cuts, found where the difference jumps well above its neighbours and then refined to the exact
  source frame by decoding only that stretch. Where `ingest.clips` joined several
  recordings, the joins are listed as well, at the exact frame, however alike the pictures on both sides are: the face
  track, the holds and the cut treat them as the hard cuts they are.
- **Damaged frames**: black or banded pictures a broken recording holds inside an otherwise continuous shot. The same
  decode keeps a tiny grey copy of every source frame (removed after the stage). A frame counts when it goes black
  without a fade, or when many full-width row edges appear at once, and only if the same view returns within 5 s, so
  cuts, fades and cards do not count. Banding is only looked for in camera footage (a separate camera file, or a main
  file with a face in it); elsewhere only a black flash of at most 0.2 s counts. Damaged frames are no scenes, no
  activity and no light samples.

Later stages share this instead of decoding again: matte skips pieces without a face, camoverlay frames the camera on
the median face box and picks calm corners, captions avoid the face, thumbnails pick frontal frames, shorts reframe.

A take with no face visible, or a machine without the face extra under `face.engine = "auto"`, is not an error: the
track is empty and `face_reason` in `analysis.json` says why and how to fix it. An engine named explicitly in
`face.engine` that cannot run fails the stage with the fix (install the extra, fetch the model).

## Engines

| Engine | Licence | Needs | Note |
|---|---|---|---|
| `face/yunet` | MIT | `onnxruntime` (`pip install 'rushes[face]'`) and `rushes models fetch yunet` | Default under `auto`. YuNet 2023mar decoded in numpy; no OpenCV. The model has a fixed 640x640 input, so samples are letterboxed into it. |
| `face/mediapipe` | Apache-2.0 | `mediapipe` (same extra) and `rushes models fetch mediapipe-face-detector` | BlazeFace short range: fast, but misses faces smaller than about a sixth of the frame. |

`face.engine` (default `auto`) picks the engine: `auto` takes the first one whose runtime and model are installed. `[face] params` sets `min_score` (default 0.6) and
`nms` (0.3) for either engine.

## Profile keys it reads

| Key | Default | Meaning |
|---|---|---|
| `analyze.fps` | `5` | Samples per second. |
| `analyze.width` | `960` | Proxy width in pixels (never upscaled); activity uses half of it. YuNet's model has a fixed 640x640 input, so YuNet sees the proxy letterboxed to 640 whatever this is. |
| `analyze.workers` | `0` | Most rushes decoded at once. `0`: as many as the CPU and memory allow (see GPU and hardware). |
| `face.engine` | `auto` | `face/yunet`, `face/mediapipe` or `auto`. |

It also reads `[face] params`, `plugins.allow`, `models.auto_fetch_core`, and the engine choice and memory keys of
`[hardware]`.

## Inputs and outputs

- Input: `work/ingest.json` and the rushes it names (hashed in full for the cache key).
- `work/analysis.json` (`rushes.analysis/1`): per rush role, `faces` (one entry per sample: take time `t`, `box`
  `[x, y, w, h]` normalised or null, `score`, `yaw`, `pitch`, `frontal`), `face_stats` (`found`, `present`,
  `median_box`, `jitter`), `frontal` (`share`, `of_faces`), `activity` (per second), `scenes` (`t`, source `frame`),
  `light` (light samples, for the exposure match), `damaged` (`t0`, `t1`, source `frame`, `frames`, `fps`, `kinds`),
  `face_engine` and `face_reason`. Times are take time: rush time minus the rush's sync offset.

## GPU and hardware

CPU only. The proxy decode always uses FFmpeg's software decoder, whatever `hardware.accel` says: hardware decoders
round differently, and faces and cuts are found close to a threshold. `state.json` `stages.analyze.decode` records
`cpu` for each rush. The face engines run on the CPU too.

The main and camera rushes decode side by side when the stage has at least 8 CPU threads and 4 GB of its memory budget
(one decode for every 4 threads and 2 GB); after both, the face engine runs on one rush at a time.
The proxy (MJPEG, about 50-100 kB a sample at 960 px) needs roughly 1-2 GB per
hour of rush in the run folder while the stage runs and is deleted after it.

Progress: the stage reports samples done for each rush and step (`main: decode 1200/2787`, `cam: face 400/2787`)
as `progress` events; the fraction covers decode and face steps of every rush.

## How to drive it

```
rushes run <take> --profile talking-head --only analyze
rushes run <take> --profile talking-head --set face.engine='"face/mediapipe"' --only analyze
```
