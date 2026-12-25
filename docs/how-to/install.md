# Install Rushes

Goal: `rushes` and FFmpeg on your `PATH`, checked with `rushes doctor`. This is the one install page; the README, the
tutorial and the use cases link here.

Rushes needs Python 3.11 or newer and FFmpeg with the libass subtitle renderer (for burned-in captions). If an extra
has no package for your newest Python yet, use Python 3.13.

## Pick your install

Two installs cover almost everything. The extras are explained once, in [Extras](#extras).

| You want to | Install |
|---|---|
| Try the sample take, no GPU, no model download | `pipx install rushes`, then get the take (below) |
| Edit your own footage | `pipx install "rushes[asr,align,face]"`, then `rushes models fetch --core` (about 400 MB, once). The speech model downloads by itself at the first transcription |

The sample take is in the package. The studio can open it, and this puts a copy into a folder of its own:

```bash
rushes project example my-take
```

Other ways to run it: `uvx rushes --help` (no install, needs [uv](https://docs.astral.sh/uv/)), or the CPU container
`docker run --rm ghcr.io/jordanallenlewis/rushes --help` (FFmpeg and transcription included). To work on Rushes
itself, see [CONTRIBUTING](../../CONTRIBUTING.md). A daily pre-release is described in [nightly](nightly.md); it is
unstable, not for real work.

## The container

The container keeps your footage under `/work` and downloaded models in `/cache`. `my-take` is the folder with your
recordings. The first command puts the sample take there; leave it out for your own:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/work" \
  ghcr.io/jordanallenlewis/rushes project example my-take
docker run --rm -v "$PWD/my-take:/work/my-take" -v rushes-cache:/cache \
  ghcr.io/jordanallenlewis/rushes run my-take --profile talking-head
```

It runs as uid 1000; add `--user "$(id -u):$(id -g)"` if your files belong to another user.

## Linux

Goal: install Rushes on Debian 13 or later or Ubuntu 24.04 or later. Their `apt` ships Python 3.11 or newer and
FFmpeg 6 or newer. Debian 12 ships FFmpeg 5.1, which is too old: install a newer FFmpeg first.

1. Install FFmpeg and pipx. The distribution FFmpeg includes libass.

   ```bash
   sudo apt install ffmpeg pipx
   pipx ensurepath
   ```

2. Open a new terminal, then check FFmpeg. The first line starts with `ffmpeg version`.

   ```bash
   ffmpeg -version
   ```

3. Install Rushes (pick the install from the table above) and check the setup.

   ```bash
   pipx install rushes
   rushes --version
   rushes doctor
   ```

   `rushes --version` prints `rushes <version>`. For a GPU, add the extra for your vendor
   ([Extras](#extras), [Hardware](../hardware.md)).

Other distributions: install `ffmpeg` (with libass), Python 3.11+ and `pipx` with your package manager, then continue
at step 3.

## Windows

Goal: install Rushes natively on Windows.

1. Install FFmpeg, Python and pipx.

   ```powershell
   winget install Gyan.FFmpeg
   winget install Python.Python.3.13
   # open a new PowerShell, then:
   py -m pip install --user pipx
   py -m pipx ensurepath
   ```

2. Open a new PowerShell, then install Rushes and check the setup.

   ```powershell
   pipx install rushes
   rushes --version
   rushes doctor
   ```

Or use WSL2: install Ubuntu in WSL2 and follow [Linux](#linux) inside it.

## macOS

Goal: install Rushes with [Homebrew](https://brew.sh).

1. Install FFmpeg and pipx. Use `ffmpeg-full`: plain `ffmpeg` cannot burn in captions (no libass).

   ```bash
   brew install ffmpeg-full pipx
   pipx ensurepath
   echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zprofile
   ```

2. Open a new terminal.
3. Check FFmpeg. The first line starts with `ffmpeg version`.

   ```bash
   ffmpeg -version
   ```

4. Install Rushes.

   ```bash
   pipx install rushes
   rushes --version
   ```

   The second command prints `rushes <version>`. For your own footage, use the second install from
   [Pick your install](#pick-your-install). If an extra has no package for your Python yet, use Homebrew Python 3.13:

   ```bash
   brew install python@3.13
   pipx install --python "$(brew --prefix python@3.13)/bin/python3.13" "rushes[asr,align]"
   ```

5. Check the setup.

   ```bash
   rushes doctor
   ```

### Healthy output

Trimmed output from an Apple Silicon Mac. Versions, chip and counts differ per machine.

```text
rushes <version> on Darwin arm64, 14 CPUs
GPUs: apple: Apple arm64
ffmpeg: ffmpeg version 9.1 Copyright (c) 2000-2026 the FFmpeg developers
  hwaccels: videotoolbox, vulkan
  encoders: h264_videotoolbox, hevc_videotoolbox, libsvtav1, libx264, libx265
  filters: ass, loudnorm, ebur128, libvmaf, lut3d
suggested hardware profile: apple  (rushes run ... --hardware apple)
```

The setup is healthy when `ffmpeg` is found, and `ass`, `ffmpeg` and `ffprobe` are not marked `(missing)`.

### Lines you can ignore

A plain `pipx install rushes` has no optional engines, so these are expected:

- `(missing)` after `whisper-cli`, `auto-editor`, `deep-filter`, `gitleaks`, `ffmpeg-normalize`, `node`, `npx` or
  `libvmaf`.
- `onnxruntime has no provider for backend ...; dropped`.
- `(-)` after a name in `python extras`.
- `hyperframes ...: not ready` and `graphics: off` (motion graphics).
- `core models missing`, `filler cuts (word alignment): not ready`.
- `remote worker: none configured`.
- `no backend passed its probe` warnings for `face`, `matte`, `graphics` and `asr`.

To transcribe your own footage and cut filler words (the `asr` warning), use the second install from
[Pick your install](#pick-your-install).

## Extras

Extras are optional engines, named in brackets: `pipx install "rushes[asr,align,face]"`. To change the set,
reinstall with the full list: `pipx install --force "rushes[...]"`. Some reference pages write
`pip install "rushes[...]"`: that is for a Python environment of your own; with pipx use the line above. `--force` keeps the old Python; to change it add
`--python /path/to/python3.13`.

| Extra | What it adds | Used by |
|---|---|---|
| `asr` | Transcription (faster-whisper), CPU or CUDA | any footage without a `transcript.json` |
| `align` | Word-accurate timing (ONNX Runtime) | cutting at word boundaries, filler words |
| `face` | Face finding (YuNet on ONNX Runtime, MediaPipe) | framing and the skin stage |
| `matte` | Cut-out of the person (ONNX Runtime, MediaPipe) | camera overlay, [background blur](background-blur.md) |
| `ocr` | Reading on-screen text (RapidOCR, Tesseract) | screen recordings, thumbnail checks |
| `lan`, `discovery` | Sharing work with another computer over an encrypted connection; finding it on the network | [two computers](two-computers.md) |
| `serve` | The local web studio (`rushes serve`) | [the studio](gui.md) |
| `hub` | The signature check of the list of [shared styles](../reference/shared-styles.md) (cryptography). Part of `serve` and `all` | `rushes profile get` |
| `cut`, `audio`, `thumbs`, `graphics`, `cards`, `publish`, `agent` | Alternative cut engine, loudness tools, better thumbnails, on-screen text reading (RapidOCR, Tesseract) for graphics, cards, YouTube upload, MCP server | named in the stage and how-to pages |
| `cinetic`, `llm-anthropic`, `generate-local` | Cinetic Studio renderer, Anthropic model provider, local image generation | named in the stage and how-to pages |
| `audiotag` | Naming the kinds of sound in an audio library (ONNX Runtime) | `rushes style audio` |
| `cuda`, `rocm`, `directml`, `apple` | GPU backends for your vendor | [Hardware](../hardware.md) |
| `gpu` | PyTorch for skin and bokeh frames on a GPU | [Hardware](../hardware.md) |
| `all` | `asr`, `align`, `cut`, `audio`, `ocr`, `matte`, `face`, `thumbs`, `graphics`, `cards`, `publish`, `hub`. Not `serve`, `lan`, `discovery`, `agent`, `audiotag`, `cinetic`, `llm-anthropic`, `generate-local`, `gpu` or a vendor's GPU extra. | |

The use-case pages say which of these they add to the second install, for example "plus `matte` and `ocr`".

### PyTorch for skin and background blur

Run `rushes doctor` on the computer that processes the frames, including the worker. Its PyTorch line checks the
frame runtime separately from video encoding and ONNX models. Install `torch` in the same environment as Rushes.
The `gpu` extra alone does not select a vendor build.

- **NVIDIA** — choose the CUDA build compatible with your driver in the
  [PyTorch installer](https://pytorch.org/get-started/locally/).
- **AMD on Linux** — for a supported GPU choose ROCm in the same installer. Use the ROCm wheel index in its
  command, including for supported integrated graphics. The default PyPI wheel does not provide ROCm.
- **Apple silicon** — use the standard macOS arm64 wheel from PyPI (`python -m pip install torch`).
  It includes [Metal support through MPS](https://developer.apple.com/metal/pytorch/).

If pip reports that a CPU wheel already satisfies the requirement, reinstall `torch` with `--force-reinstall`
using the selected index. Run `rushes doctor` again to check availability.

## Troubleshooting on macOS

`command not found: rushes`:

```bash
pipx ensurepath
```

Then open a new terminal.

`command not found: ffmpeg`, or `ass (missing)` in `rushes doctor`: put `ffmpeg-full` on your `PATH`, then open a new
terminal.

```bash
echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zprofile
```
