# Edit on your own GPU with local models

Rushes edits video on your own computer. Transcription, subject mattes, background blur and encoding run on your own
GPU when it passes a quick test, and on the CPU when it does not. No cloud service is needed.

## You need

- Python 3.11 or newer and FFmpeg on your `PATH` ([install](../how-to/install.md)).
- Footage in a folder, for example `./my-take`.
- Optional: a GPU (NVIDIA, AMD, Intel or Apple), and a local language model server.

## Steps

1. Install Rushes with `matte` and the extra for your GPU from [Extras](../how-to/install.md#extras), in one command
   (here `cuda`; use your own): `pipx install "rushes[asr,align,face,matte,cuda]"`. Set up FFmpeg first, see
   [install](../how-to/install.md). The core models are a one-time download of about 400 MB and the only
   download `rushes run` depends on; the run itself never fetches anything.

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
| Subject matte (background blur, cut-out camera) | `matte/birefnet` on ONNX Runtime | CUDA, ROCm, DirectML, CoreML, OpenVINO or CPU |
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

When the model and Rushes share one graphics card, a model that Rushes loaded is freed after the last question of a run,
unless another program uses it, and you can make that question an early one. For a server that works for Rushes alone, set
`llm.release = "always"`. A llama.cpp server with a single model cannot free it: use its router mode or a short idle sleep
([how](../models.md#give-the-memory-back)).

## Local generation

Generated stills, B-roll clips, music and voice lines are opt-in under `[generate]`. Local providers are
`local:diffusers` and `local:wangp`; a hosted API is used only if you name it ([generate.md](../generate.md),
[wangp.md](../how-to/wangp.md)).

## Another machine's GPU

A small always-on box can send matting and transcription to a desktop GPU on the same network: run
`python -m rushes.worker serve` on the desktop and set `RUSHES_REMOTE_URL` (plus a token) on the editing machine. A
busy or unreachable worker means a local fallback. Setup, token handling and firewall advice: [remote-workers.md](../remote-workers.md).

## What leaves the machine

Nothing, unless you configure it ([SECURITY.md](../../SECURITY.md)). `rushes run` contacts only an LLM endpoint your
profile names and, if `RUSHES_REMOTE_URL` is set, your worker. A remote worker receives whole input files over plain
HTTP, so keep it on a trusted network. Uploads are private by default and only happen with `rushes publish`.

## Limits today

- Speed depends on your hardware; the CPU path works everywhere but is slower for matting and transcription.
- Some accelerator paths are roadmap (for example mlx-whisper and PyTorch-device picture plugins).
- Model downloads (`rushes models fetch`) and tool installs need internet once.

## Related

- [hardware.md](../hardware.md) and [models.md](../models.md)
- [remote-workers.md](../remote-workers.md) and [generate.md](../generate.md)
- [screen-recording-tutorial.md](screen-recording-tutorial.md), [shorts-from-long-video.md](shorts-from-long-video.md)
