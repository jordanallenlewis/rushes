# Install Rushes

Goal: `rushes` and FFmpeg on your `PATH`, checked with `rushes doctor`. This is the one install page; the README, the
tutorial and the use cases link here.

## What you need

- **Python 3.11 or newer.** If an extra has no package for your newest Python yet, use Python 3.13.
- **FFmpeg 6 or newer** with ffprobe, the libass caption filter and a working H.264 encoder.
- A graphics card is optional. See [Hardware](../hardware.md).
- Installing [from Git](#from-git) needs Node.js 22.12 or newer and npm to build the studio pages.

Run `rushes doctor` to check your setup. Look for `fix:` or see [Troubleshooting](#troubleshooting).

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

Then make the first video:

```bash
rushes run my-take --taste talking-head
```

It is `my-take/_rushes/talking-head/out/master.mp4`.

### Other ways

| Way | Install | Remove |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | `uv tool install rushes` | `uv tool uninstall rushes` |
| uv, without installing | `uvx rushes --help` | `uv cache clean rushes` |
| pip, in an environment of its own | `python3 -m venv rushes-env`, then `rushes-env/bin/pip install rushes` (Windows: `py -m venv rushes-env`, then `rushes-env\Scripts\pip install rushes`) | delete the folder `rushes-env` |
| Container, processor only | `docker run --rm ghcr.io/jordanallenlewis/rushes --help` | `docker rmi ghcr.io/jordanallenlewis/rushes` |
| Desktop app | [an installer for each system](../desktop.md) | [Uninstall](../desktop.md#uninstall) |

To work on Rushes itself, see [CONTRIBUTING](../../CONTRIBUTING.md). A daily pre-release is described in
[nightly](nightly.md); it is unstable, not for real work.

### From Git

Install Node.js 22.12 or newer with npm, then open a new terminal. To try the current development version, run

```bash
pipx install "rushes[serve] @ git+https://github.com/jordanallenlewis/rushes@main"
```

This builds the studio pages. The published wheels include them, so you can use
`pipx install "rushes[serve]"` without Node.js. Start the studio with `rushes serve`.

If the studio pages are missing in a source checkout, follow
[the studio build steps](gui.md#if-the-page-says-the-studio-is-missing).

## The container

The container keeps your footage under `/work` and downloaded models in `/cache`. `my-take` is the folder with your
recordings. The first command puts the sample take there; leave it out for your own:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/work" \
  ghcr.io/jordanallenlewis/rushes project example my-take
docker run --rm -v "$PWD/my-take:/work/my-take" -v rushes-cache:/cache \
  ghcr.io/jordanallenlewis/rushes run my-take --taste talking-head
```

It runs as uid 1000. If you see `Permission denied`, add `--user "$(id -u):$(id -g)"` after
`docker run`. Use pipx for the studio or GPU support.

## Linux

Goal: install Rushes on Debian 13 or later or Ubuntu 24.04 or later. Their `apt` ships Python 3.11 or newer and
FFmpeg 6 or newer. On an older one, see [Python is too old](#python-is-too-old) and
[ffmpeg is too old](#ffmpeg-is-too-old).

1. Install FFmpeg and pipx. The distribution FFmpeg includes libass.

   ```bash
   sudo apt install ffmpeg pipx
   pipx ensurepath
   ```

2. Open a new terminal, then check FFmpeg. The first line starts with `ffmpeg version` and a number from 6 on.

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

If a command is still missing, run `command -v ffmpeg` to find FFmpeg or `pipx list` to check whether Rushes is installed.
Not yet tested on a clean Debian or Ubuntu install.

## Windows

Goal: install Rushes natively on Windows.

1. Install FFmpeg and Python in PowerShell.

   ```powershell
   winget install Gyan.FFmpeg
   winget install Python.Python.3.13
   ```

2. Close that terminal and open a new PowerShell, so that it can find Python. Install pipx and add its commands to your PATH.

   ```powershell
   py -m pip install --user pipx
   py -m pipx ensurepath
   ```

3. Close the terminal again and open a new PowerShell. Check FFmpeg, then install Rushes and check the setup.

   ```powershell
   ffmpeg -version
   pipx install --backend pip rushes
   rushes --version
   rushes doctor
   ```

   The explicit `pip` backend avoids pipx automatically choosing a locally installed uv backend.

**Tested on:** Windows AMD64 (build 26300), Python 3.13.17, FFmpeg 9.1, pipx 1.21.1, and the published Rushes
0.3.0rc1 package, including both PowerShell restarts. On that version, the doctor report included:

```text
ffmpeg: ffmpeg version 9.1-full_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers
  filters: ass, loudnorm, ebur128, libvmaf, lut3d
tools: ffmpeg, ffprobe, whisper-cli (missing), auto-editor (missing), deep-filter (missing), gitleaks (missing), node, npx, ffmpeg-normalize (missing)
```

Check that FFmpeg and ffprobe are available and the `ass` filter is present. The optional tools may be missing on a plain install;
see [Lines you can ignore](#lines-you-can-ignore). GPU and encoder results vary by computer. Current versions and output can differ.

Or use WSL2: install Ubuntu in WSL2 and follow [Linux](#linux) inside it.

### If PowerShell cannot find a command

- **`ffmpeg` or `ffprobe`:** Close all terminal windows and start PowerShell again. Run
  `winget list --id Gyan.FFmpeg --exact`. If the package is absent, repeat the FFmpeg install step.
  If it is installed, run `Get-Command ffmpeg, ffprobe` to see whether both commands are on PATH.
- **`pipx` or `rushes`:** Run `py -m pipx ensurepath`, close the terminal and open a new PowerShell.
  Run `py -m pipx list`. If Rushes is absent, run `py -m pipx install --backend pip rushes`. Retry `rushes --version`.

## macOS

Goal: install Rushes with [Homebrew](https://brew.sh). The desktop app for the Mac follows shortly; this install works now
and has the same studio, in your browser.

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

## Healthy output

Trimmed output from an Apple Silicon Mac. Versions, chip and counts differ per machine.

```text
rushes <version> on Darwin arm64, 14 CPUs
GPUs: apple: Apple arm64
ffmpeg: ffmpeg version 9.1 Copyright (c) 2000-2026 the FFmpeg developers
  hwaccels: videotoolbox, vulkan
  encoders: h264_videotoolbox, hevc_videotoolbox, libsvtav1, libx264, libx265
  filters: ass, loudnorm, ebur128, libvmaf, lut3d
suggested hardware profile: apple  (rushes run ... --hardware apple)

FFmpeg checks passed.
```

`rushes doctor` returns 0 when the FFmpeg checks pass. It returns 127 if FFmpeg or ffprobe is missing,
FFmpeg is older than 6, the caption filter is missing or the selected H.264 encoder fails its probe.
Follow the `fix:` line and run the check again. Optional tools are listed separately.

## Lines you can ignore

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

Extras add optional features. To change them, see [Add a part, update](#add-a-part-update).

| Extra | What it adds | Used by |
|---|---|---|
| `asr` | Transcription (faster-whisper), CPU or CUDA | any footage without a `transcript.json` |
| `align` | Word-accurate timing (ONNX Runtime) | cutting at word boundaries, filler words |
| `face` | Face finding (YuNet on ONNX Runtime, MediaPipe) | framing and the skin stage |
| `matte` | Cut-out of the person (ONNX Runtime, MediaPipe) | camera overlay, [background blur](background-blur.md) |
| `ocr` | Reading on-screen text (RapidOCR, Tesseract) | screen recordings, thumbnail checks |
| `lan`, `discovery` | Sharing work with another computer over an encrypted connection; finding it on the network | [two computers](two-computers.md) |
| `serve` | The local web studio (`rushes serve`) | [the studio](gui.md) |
| `hub` | The signature check of the list of [shared tastes](../reference/shared-styles.md) (cryptography). Part of `serve` and `all` | `rushes taste get` |
| `cut`, `audio`, `thumbs`, `graphics`, `cards`, `publish`, `agent` | Alternative cut engine, loudness tools, better thumbnails, on-screen text reading (RapidOCR, Tesseract) for graphics, cards, YouTube upload, MCP server | named in the stage and how-to pages |
| `cinetic`, `llm-anthropic`, `generate-local` | Cinetic Studio renderer, Anthropic model provider, local image generation | named in the stage and how-to pages |
| `audiotag` | Naming the kinds of sound in an audio library (ONNX Runtime) | `rushes style audio` |
| `cuda`, `rocm`, `webgpu`, `directml`, `apple` | GPU backends for your vendor | [Hardware](../hardware.md) |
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

## Add a part, update

Use the row for your installation. For a worker, do this on the worker. These examples add `serve` for the studio.
Replace `serve` with the extras you need, separated by commas. Include any extras and version pin you want to keep.
For Git installs, use [the Git instructions](#from-git).

| Installed with | Add a part | Update |
|---|---|---|
| pipx | `pipx install --force "rushes[serve]"` | `pipx upgrade rushes` |
| uv tool | `uv tool install "rushes[serve]"` | `uv tool upgrade rushes` |
| uvx | `uvx --from "rushes[serve]" rushes serve` | `uvx rushes@latest --help` |
| pip in an active environment | `python -m pip install "rushes[serve]"` | `python -m pip install -U "rushes[serve]"` |
| Source checkout | `uv sync --inexact --extra serve` | [Contributing](../../CONTRIBUTING.md) |
| Container | Use a Python installation for other extras | `docker pull ghcr.io/jordanallenlewis/rushes` |
| Desktop | Use Hardware for supported add-ons | [Desktop guide](../desktop.md) |

With uvx, include the extra each time. For example, start the MCP server with
`uvx --from "rushes[agent]" rushes mcp`. In the desktop app, if auto-editor is missing, choose the silence cutting engine.

For browser captures, add the `cards` extra, then install Chromium.

- In an active pip environment, run `python -m playwright install chromium`.
- With pipx, read the version from `pipx runpip rushes show playwright`. Replace `VERSION` in
  `pipx run --spec "playwright==VERSION" playwright install chromium` with that number.
- With uvx or uv tool, use `uvx --from "rushes[cards]" playwright install chromium` with the same Rushes version.
- In a source checkout, run `uv run --extra cards playwright install chromium`.

## Uninstall

The table shows the default folders. Check `RUSHES_CACHE`, `RUSHES_DATA`, `RUSHES_SETTINGS`,
`XDG_CACHE_HOME` and `XDG_DATA_HOME` for custom locations.

1. Remove Rushes with `pipx uninstall rushes`, `uv tool uninstall rushes`, or `python -m pip uninstall rushes`
   in its environment. For the container, use `docker rmi ghcr.io/jordanallenlewis/rushes`.
2. Check the folders below before removing saved data. In shared or custom locations, remove only Rushes files.
   `RUSHES_SETTINGS` names one file. Leave its parent folder alone.

   | | Cache | Data | Settings and tastes |
   |---|---|---|---|
   | Linux | `~/.cache/rushes` | `~/.local/share/rushes` | `~/.config/rushes` |
   | macOS | `~/Library/Caches/rushes` | `~/Library/Application Support/rushes` | `~/.config/rushes` |
   | Windows | `%LOCALAPPDATA%\rushes\cache` | `%LOCALAPPDATA%\rushes\data` | `%USERPROFILE%\.config\rushes` |

Keep the `_rushes` folder beside each recording if you want to keep your edits and finished videos.

## Troubleshooting

### rushes: command not found

Also: `The term 'rushes' is not recognized` (Windows). The folder of the program is not on your `PATH` yet:

```bash
pipx ensurepath        # with uv: uv tool update-shell
```

Then open a new terminal.

### pipx: command not found

On Windows, write `py -m pipx` instead of `pipx`, or open a new PowerShell after `py -m pipx ensurepath`. On Linux and macOS
install it again with the first step for your system above.

### pipx cannot trust the Python interpreter

pipx 1.22 and newer install Rushes, but then refuse to update it or to add a part, when other users of this computer may write
to the folder of its Python. Python from python.org on macOS is such a case. Give Rushes a Python from Homebrew, uv or your
system instead:

```bash
pipx reinstall --python python3.13 rushes
```

Or, on a computer of your own, take that right away from the folder that pipx names, on macOS usually:
`sudo chmod -R go-w /Library/Frameworks/Python.framework/Versions`.

### Python opens the Microsoft Store

On Windows, `python` without Python installed opens the Store. Run `winget install Python.Python.3.13`, open a new
PowerShell and use `py` instead of `python`.

### Python is too old

`requires a different Python`, or `Could not find a version that satisfies the requirement rushes`: this Python is older than
3.11 (Ubuntu 22.04 has 3.10, macOS brings 3.9). uv brings a Python of its own and leaves yours alone:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh      # Windows: winget install astral-sh.uv
uv tool install --python 3.13 rushes
```

With pipx and a newer Python that is already there: `pipx install --python python3.13 rushes`.

### externally-managed-environment

Debian, Ubuntu, Fedora and Homebrew protect the Python of the system from `pip install`. Use pipx, as above, or an
environment of its own ([Other ways](#other-ways)).

### ffmpeg not found

- **Linux:** `sudo apt install ffmpeg`, or with your package manager. Debian 12 and Ubuntu 22.04 have one that is
  [too old](#ffmpeg-is-too-old).
- **Windows:** `winget install Gyan.FFmpeg`, then open a new PowerShell. Old windows do not know the new `PATH`.
- **macOS:** `brew install ffmpeg-full`, then put it on your `PATH`, because Homebrew does not:

  ```bash
  echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zprofile
  ```

  Then open a new terminal.

### ffmpeg is too old

Debian 12 has FFmpeg 5.1 and Ubuntu 22.04 has 4.4. Rushes needs 6. Upgrade the system, use
[the container](#the-container), which has its own, or put a newer build for Linux from
[ffmpeg.org](https://ffmpeg.org/download.html#build-linux) in a folder on your `PATH`.

### ffmpeg cannot draw captions

`ass (missing)` in `rushes doctor`: this build has no libass. On macOS plain `ffmpeg` is such a build: install `ffmpeg-full`
as [above](#ffmpeg-not-found).

### H.264 encoder unavailable

Run `ffmpeg -encoders` and check for `libx264`. If it is missing or fails the test in `rushes doctor`,
install a build with a working libx264 encoder and check again.

### Fedora: Unknown encoder 'libx264'

Fedora's own `ffmpeg-free` cannot write H.264. Switch on [RPM Fusion](https://rpmfusion.org/Configuration), then
`sudo dnf swap ffmpeg-free ffmpeg --allowerasing`.

### The disk is full

If pip runs out of space during installation, set `TMPDIR` (Windows `TEMP`) to a folder on a larger disk and try again.

### A slow connection, or one that breaks

If installation times out, try `pipx install --pip-args="--timeout 120 --retries 10" rushes`
or `UV_HTTP_TIMEOUT=600 uv tool install rushes`.

### The certificate is not trusted

If you see `CERTIFICATE_VERIFY_FAILED`, check the date and time on your computer.

- **macOS** with Python from python.org: open the folder Python 3.x in Applications and run `Install Certificates.command`.
- **Behind a company network:** ask for its certificate file and set `SSL_CERT_FILE` to it.

### no permission to use a folder

- **Linux and macOS:** choose a folder you can read and write to.
- **Container:** see [The container](#the-container).
- **Windows:** "Controlled folder access" protects Documents and Videos. Use another folder, or allow Python in Windows
  Security, Virus and threat protection, Ransomware protection.

### DLL load failed

On Windows, `DLL load failed while importing` (`cv2`, `onnxruntime` or `ctranslate2`) can mean the Microsoft runtime is
missing. Try `winget install Microsoft.VCRedist.2015+.x64`, then open a new PowerShell. On Windows N, also add the Media Feature
Pack in Settings, Optional features.

### libGL.so.1 or libgthread-2.0.so.0 is missing

A slim Linux image without the desktop libraries: `sudo apt install libgl1 libglib2.0-0`.

### Windows or Linux on ARM

MediaPipe has no package for these. Faces are still found; the parts that need MediaPipe are reported as missing. On Windows on ARM, try x64 Python if an extra is missing.

### npm failed while installing from git

Check `node --version` and `npm --version` in the terminal where you install Rushes.
Install Node.js 22.12 or newer with npm if needed, then open a new terminal and try again.
You can also use [a published wheel](#pick-your-install).

### Something else

If you [report an issue](https://github.com/jordanallenlewis/rushes/issues), include the Rushes version and the error.
Remove private paths and network details first.
