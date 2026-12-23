# Both computers at work

Written 2026-12-22 for [#866](https://github.com/jordanallenlewis/rushes/issues/866). It extends
[home-computers.md](home-computers.md): that plan pairs computers, this one keeps every device of a pair busy. The
aim is the best picture in the time given. Speed never comes from a lower quality setting.

## 1. What was measured

A 60 s cut (1547 frames, 4K, 14 pieces). The project is on a mini PC (12 cores, integrated AMD GPU, 64 GB that a local
language model shares). A desktop with an NVIDIA GPU of 16 GB and 16 threads is paired over wired gigabit.

| Step | Seconds | What held it up |
|---|---|---|
| matte | 825 | The NVIDIA GPU worked about 240 s. One piece at a time held all the frame memory here, also while it was away |
| qa | 792 | One alpha check, 3 to 7 s of processor time per 4K frame, on one frame after the other |
| thumbnails | 681 | Whole-recording decodes for a handful of frames; the cut-out model did not fit the GPU and fell to the processor |
| bokeh | 548 | A split fixed at the start from an old speed: the GPU was done after 3 minutes, this computer after 8.5 |
| skin | 211 | In another run 585: one piece on a busy processor for minutes, with the GPU idle |
| render | 127 | Windows on this processor, the final encode on the integrated GPU's encoder |

The desktop's processor stood at about 1 % throughout. The run said nothing about any of this: the GPU reading was
taken only while the worker was silent, so a busy GPU read 0 %.

## 2. The rules

1. **Feed the GPU first.** While a piece is at the worker, the next is prepared here. A piece holds this computer's frame
   memory only while it has frames in it (`stages/matte.py`, `_Room`).
2. **A split is a start, not a promise.** Speeds are updated by each finished piece. A lane without work takes what the
   other has not begun, and the worker starts over a piece this computer is far too slow with; the first copy done is
   kept (`engines/frames.py`, `Shares`).
3. **The other processor is a device.** It has its own places and its own switch, and does not queue behind the GPU.
4. **A device that could have helped and did not is named** in the run's report with the recorded reason (`idle.py`).
   So is every paired device, with what it did.
5. **Any device mesh.** Any number and mix of devices. A piece goes to the device that finishes it first, by learned speed and
   connection, and to a slow one only while the others have enough left (`engines/lanes.py`). No rule names a device.
6. **Plan the run before the heavy work** (`runplan.py`): what there is, what each step takes there, what overlaps, and
   the longest chain, which goes first when that saves at least 5 % and 10 s. The next run starts from the real times.

## 3. The paired processor

A worker already lists the `cpu` backend of its engines; selection ignores it, because for a model a second processor
is rarely the best device. That stays. An engine says `processor = True` when its work is independent pieces of plain
processor work. A stage then asks `engines/processors.py` for places. Nothing new travels: the same `/v1/run`, leases,
file store, pinned TLS and version check. `/v1/health` gains `cpu_jobs`, the number of places (one per eight threads,
bounded by memory). An older worker has no such engine and gets nothing.

The first engine is `matte_finish/tiles`: lifting the GPU's small alpha onto the 4K frames, smoothing, feathering and
encoding, about 1 s of processor time per frame and the limit once the GPU is fed. The rush it needs goes there
anyway for skin. A piece goes there only while this computer is finishing another. With several paired devices the one
that would be done first takes it, and an idle one goes before the second place of a busy one.

**Same picture.** The result shares the range cache with a piece finished here, so the two must agree: within one
16-bit level, the tolerance the matte post-processing already has between processors. Engine versions are hashes of the
code that makes the pixels, so a different Rushes is refused, not mixed.

**Asleep, busy, gone.** The piece comes back and is finished here, once said, and that processor gets no more pieces in
the run. **Private.** Footage goes only to a computer the user paired, as before.

## 4. Order of work

| | Step | Change | State |
|---|---|---|---|
| 1 | all | Read the GPU while it works (#447) | built |
| 2 | matte | Prepare ahead; memory only for frames in hand | built |
| 3 | qa | The alpha check in each region's own box, several pieces at once | built |
| 4 | thumbnails | A cut-out model that fits the GPU; seek instead of decode from the start | built |
| 5 | skin, bokeh | Take over and race while running | built |
| 6 | matte | Finish on the paired processor | built |
| 7 | all | Name idle devices | built |
| 8 | qa | The search for holes in the mattes as a processor engine (`qa_alpha/screen`); what could fail is measured here | built |
| 9 | render | Windows of the final picture on the paired processor; needs every overlay there | after 8, if measured |
| 10 | skin, bokeh | Two pieces on a 16 GB GPU at once | only if the reading of 1 shows room |

## 5. Devices left out, and why

- **Integrated AMD GPU for skin and bokeh.** Measured on 2026-12-18 on this hardware: slower than its own processor, and
  its memory is the computer's, outside any limit set for Rushes. It decodes and encodes video (VAAPI), where it is
  good. Worth another look only with new ROCm kernels for it.
- **Intel Quick Sync on the desktop.** Windows lists no Intel graphics there, most likely because the firmware switches it
  off beside a graphics card. The NVIDIA encoder is there.
- **The NVIDIA encoder for the final encode.** Every lossless 4K frame would travel first. `rushes.stage_bench` decides.

## 6. What the freed time buys

In this order, each with a before and after picture: `matte.stride = 1` (every frame through the model instead of every
third, so up to three times the inference; the prepared and finished frames stay the same), then `hr-matting` for the
video where the GPU has 24 GB, or in tiles on 16 GB.
The defaults change only after the picture was judged better, not because there is time.
