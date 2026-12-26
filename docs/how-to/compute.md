# Choose where the heavy work runs

Transcription, the subject cut-out (matte), skin, background blur (bokeh) and thumbnails are the slow steps. Each can
run on this computer's CPU, this computer's GPU, or a remote worker: another computer with a GPU that runs
`rushes worker` ([remote-workers.md](../remote-workers.md)). `rushes setup` and the studio's first run ask once; this
page is the same choice by hand.

## Three setups

**This computer only, with its GPU.** The default. `hardware.accel = "auto"` uses the fastest GPU backend each engine
can use here, and the CPU otherwise. `rushes doctor` lists what it found and the backend of every stage.

**A remote GPU.** Start `rushes worker` on the GPU machine and set `RUSHES_REMOTE_URL` and `RUSHES_REMOTE_TOKEN_FILE`
here ([remote-workers.md](../remote-workers.md)). With `hardware.remote = "auto"` every stage whose engine the worker
offers runs there. One exception: a storyboard always listens on this computer, and the edit then uses its words, so the
worker has nothing left to transcribe. Media goes only to a worker on your own network, unless you set `RUSHES_REMOTE_TRUSTED=1` for your own
machine elsewhere. When the worker does not answer, the run says so and does that work here. To stop before any work
instead, choose the worker by name: `hardware.remote = "on"` with `hardware.missing = "stop"`.

**CPU only.** `hardware.accel = "cpu"` and `hardware.remote = "off"`. Nothing asks a GPU driver or a worker. The run
plan gives the CPU time it expects, so a long job is never a surprise.

## One step somewhere else

`hardware.where.<step>` overrides the choice above for one step: `auto`, `cpu`, `gpu` (this computer's GPU) or
`remote`. For example, skin on the worker and the cut-out here:

```toml
[hardware.where]
skin = "remote"
matte = "gpu"
```

Or for one run: `rushes run take --set hardware.where.matte=cpu`. In the studio, open **Where steps run** and pick a
device per step; the next run you start uses it. A step whose chosen device cannot run it says so in the run, with the
device it runs on instead. `remote` never overrides `hardware.remote = "off"`.

## The final encode

`hardware.where.render` places render's one delivery encode: `cpu` (the CPU encoder), `gpu` (this computer's hardware
encoder, the default under `auto`) or `remote` (the worker's encoder, NVENC on an NVIDIA card). `cpu` also keeps an NVIDIA
card from decoding the recording for render. On the worker, every
lossless frame of the edit is uploaded first and the finished video comes back, so `auto` uses the worker only when a
bench measured it faster with that transfer counted; a run-wide `hardware.remote = "on"` does not send it there. A worker
that fails hands the encode back to this computer, with a warning. Only the [window path](../stages/render.md) (for
example with a pixel stage, overlays, bumpers, redactions or a held picture) can encode on a worker; the single-pass fast path always encodes here.

## Measured speed

`python -m rushes.stage_bench TAKE.mp4 --stages skin,bokeh,render --save` measures frames per second on every device for
skin, blur and the final encode (on the worker: with the upload and the download). With the numbers saved, `auto` shares
skin and blur between a remote worker and this computer by those speeds (all of it to one side when the other is far
slower), sends the encode to the device that was faster, and the run plan quotes the numbers.
