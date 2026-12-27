# Edit on your own GPU with local models

Rushes edits video on your own computer. Transcription, subject mattes, background blur and encoding run on your own
GPU when it passes a quick test, and on the CPU when it does not. No cloud service is needed.

## You need

- Python 3.11 or newer and FFmpeg on your `PATH` ([install](../how-to/install.md)).
- Footage in a folder, for example `./my-take`.
- Optional: a GPU (NVIDIA, AMD, Intel or Apple), and a local language model server.

## Steps

1. Install Rushes with `matte` and the extra for your GPU from [Extras](../how-to/install.md#extras), in one command
   (here `cuda`; use your own): `pipx install --force "rushes[asr,align,face,serve,matte,cuda]"`. Set up FFmpeg first, see
   [install](../how-to/install.md). The core models are a one-time download of about 400 MB. Two more
   downloads are separate: the speech model, which the first transcription fetches by itself, and the matte model for
   background blur and the cut-out camera, which `rushes doctor` names.

   ```bash
   rushes models fetch --core
   ```

2. Ask Rushes what it found and which backend each stage will use:

   ```bash
   rushes doctor
   ```

   Each accelerator is picked per stage, only if it passes a live probe, and the CPU is always the last fallback
   ([hardware.md](../hardware.md)). Encoders are probed with a short test encode, so one that FFmpeg lists but your
   driver cannot open is never chosen.
3. Optionally pin a hardware preset (`cpu`, `nvidia`, `amd`, `intel`, `apple`, in
   `src/rushes/data/profiles/hardware/`). A preset sets `hardware.accel` and a transcription model size:

   ```bash
   rushes run ./my-take --profile talking-head --hardware nvidia
   rushes run ./my-take --profile talking-head --set hardware.accel=cpu   # force the CPU path
   ```

## What runs locally

| Job | Engine | Where it runs |
|---|---|---|
| Transcription | faster-whisper or whisper.cpp (`transcribe.engine`) | CUDA, Vulkan, Metal or ROCm when available, else CPU |
| Subject matte (background blur, cut-out camera) | `matte/birefnet` on ONNX Runtime | CUDA, ROCm, DirectML, CoreML or CPU |
| Depth | `depth/flat` by default | CPU |
| Audio finishing | ffmpeg filters, DeepFilterNet if installed | CPU |
| Encoding | NVENC, VideoToolbox, QSV, VAAPI, AMF, or x264/x265/SVT-AV1 | GPU encoder if it passes its probe |

## Local language model (optional)

Every stage has a rule-based path, so a model is optional. When one is available it only proposes chapters, titles and
similar wording; code checks every reply. `[llm] provider` is `auto` (default), `none`, `openai-compatible`, `openai` or
`anthropic`. With `auto`, Rushes looks for a server on loopback (`http://127.0.0.1:8080/v1` for llama.cpp,
`:11434/v1` for Ollama, `:1234/v1` for LM Studio) and uses it if one answers. To pin one, or to rule models out:

```bash
rushes run ./my-take --set llm.provider=openai-compatible --set llm.base_url=http://127.0.0.1:11434/v1 \
  --set llm.model=your-model
rushes run ./my-take --set llm.provider=none
```

## Local generation

Generated stills, B-roll clips, music, sound effects and voice lines are opt-in under `[generate]`. Local providers are
`local:diffusers`, `local:flux2-klein`, `local:lumen`, `local:earshot` and `local:wangp`; a hosted API is used only if
you name it ([generate.md](../generate.md),
[wangp.md](../how-to/wangp.md)).

## Another machine's GPU

A small always-on box can send matting and transcription to a desktop GPU on the same network: run
`rushes worker share` on the desktop and pair the two with a code ([two computers](../how-to/two-computers.md)), or run
`python -m rushes.worker serve` there and set `RUSHES_REMOTE_URL` (plus a token) on the editing machine
([remote-workers.md](../remote-workers.md)). When the other machine does not answer, the work runs here. When it is busy,
the run waits for it for up to 30 minutes and then goes on here (`hardware.remote_busy`, `hardware.remote_wait_max`).

## What leaves the machine

No footage, unless you configure it ([SECURITY.md](../../SECURITY.md)). `rushes run` downloads the speech model at the
first transcription. It contacts an AI service only when you choose one, in **Settings** or in a profile; that service
then gets [text about the video](../models.md#choosing-services-by-job), and pictures when you allow them. It also asks
a model server on this computer, the pages of source cards when you turn those on, and the computers you paired or named
in `RUSHES_REMOTE_URL`. Those computers can receive whole input files: paired ones over an encrypted connection, the one
in `RUSHES_REMOTE_URL` over plain HTTP, so keep that one on a trusted network. Uploads are private by default and only
happen with `rushes publish`.

## Limits today

- Speed depends on your hardware; the CPU path works everywhere but is slower for matting and transcription.
- Some accelerator paths are roadmap (for example mlx-whisper and PyTorch-device picture plugins).
- Model downloads (`rushes models fetch`) and tool installs need internet once.

## Related

- [hardware.md](../hardware.md) and [models.md](../models.md)
- [remote-workers.md](../remote-workers.md) and [generate.md](../generate.md)
- [screen-recording-tutorial.md](screen-recording-tutorial.md), [shorts-from-long-video.md](shorts-from-long-video.md)
