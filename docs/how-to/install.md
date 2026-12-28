# Install Rushes

Goal: `rushes` and FFmpeg on your `PATH`, checked with `rushes doctor`. This is the one install page; the README, the
tutorial and the use cases link here.

## What you need

- **Python 3.11 or newer.** If an extra has no package for your newest Python yet, use Python 3.13.
- **FFmpeg 6 or newer** with the libass subtitle renderer (for burned-in captions).
- **Free disk space:** 0.5 GB for the plain install, 1.5 GB for your own footage (with the models), and a few times the size
  of a recording while Rushes works on it.
- **No graphics card.** One makes the picture steps faster ([Hardware](../hardware.md)).
- **No Node.js.** Only the studio of an install [from git](#from-git-without-node) and motion graphics use it.

For common errors, look for a line starting with `fix:` for the next step.
[Troubleshooting](#troubleshooting) has the rest.

This page describes the newest Rushes. The release before it (0.3) does not print all of these lines yet;
`rushes --version` says which one you have.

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
rushes run my-take --profile talking-head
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

### From git, without Node

To try a branch or a change that is not released:

```bash
pipx install "rushes[serve] @ git+https://github.com/jordanallenlewis/rushes@main"
```

This works without Node.js. The command line is complete, but the pages of the studio (`rushes serve`) are made with
Node.js 22.12 or newer. Without it, or with an older one, the studio shows one page that says how to get them. Installs
from PyPI, the nightly and the desktop app have the studio inside.

To build the pages later, install Node.js 22.12 or newer with npm. Open a new terminal and stop the old server.
Use the same Git address and revision as before in place of `GIT_URL` below, including the `git+` prefix.
Include all your extras in the brackets. These commands bypass cached builds.

| Installed with | Rebuild with the studio |
|---|---|
| pip in an active environment | `python -m pip install --no-cache-dir --force-reinstall "rushes[serve] @ GIT_URL"` |
| pipx | `pipx install --force --pip-args=--no-cache-dir "rushes[serve] @ GIT_URL"` |
| uv tool | `uv tool install --no-cache --force "rushes[serve] @ GIT_URL"` |
| uvx | `uvx --no-cache --from "rushes[serve] @ GIT_URL" rushes serve` |

With uvx, use that command each time. For the other installs, start `rushes serve` after rebuilding.
For a source checkout, follow [the studio build steps](gui.md#if-the-page-says-the-studio-is-missing).

`RUSHES_UI_BUILD` decides what the build does, for `pip`, `pipx`, `uv` and `uv build` alike:

| Value | What it does |
|---|---|
| `auto` (default) | Builds the pages. Without Node.js 22.12 or newer it uses pages that are already built, or goes on without. `rushes doctor` says so; pip and uv show the warning of the build only with `-v` |
| `skip` | Leaves the pages out, also with Node.js. The fastest build |
| `require` | Requires the UI source and a finished build. Needs Node.js and npm unless the pages are prebuilt |

## The container

The container keeps your footage under `/work` and downloaded models in `/cache`. `my-take` is the folder with your
recordings. The first command puts the sample take there; leave it out for your own:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/work" \
  ghcr.io/jordanallenlewis/rushes project example my-take
docker run --rm -v "$PWD/my-take:/work/my-take" -v rushes-cache:/cache \
  ghcr.io/jordanallenlewis/rushes run my-take --profile talking-head
```

It runs as uid 1000. If it says that it has no permission to use a folder, add `--user "$(id -u):$(id -g)"` after
`docker run`. The studio and the parts for a graphics card are not in it: use pipx for those.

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

2. Open a new PowerShell, so that it knows the new programs. Then install Rushes and check the setup.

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

Ready.
```

`Ready` means you can try the sample. The last line also says if you need a transcript.
`Almost ready` warns about an old FFmpeg, missing caption support or no usable H.264 encoder.
Both return exit status 0. `Not ready` means FFmpeg or ffprobe is missing and returns 127.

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

## Add a part, update

Use the row for your installation. For a worker, do this on the worker. These examples add `serve` for the studio.
Replace `serve` with the extras you need, separated by commas. Include any extras and version pin you want to keep.
For Git installs, use [the Git instructions](#from-git-without-node).

| Installed with | Add a part | Update |
|---|---|---|
| pipx | `pipx install --force "rushes[serve]"` | `pipx upgrade rushes` |
| uv tool | `uv tool install "rushes[serve]"` | `uv tool upgrade rushes` |
| uvx | `uvx --from "rushes[serve]" rushes serve` | `uvx rushes@latest --help` |
| pip in an active environment | `python -m pip install "rushes[serve]"` | `python -m pip install -U "rushes[serve]"` |
| Source checkout | `uv sync --inexact --extra serve` | [Contributing](../../CONTRIBUTING.md) |
| Container | Use a Python installation for other extras | `docker pull ghcr.io/jordanallenlewis/rushes` |
| Desktop | Use Hardware for supported add-ons | [Desktop guide](../desktop.md) |

With uvx, repeat your original command after `rushes` each time. For example, to check speech support,
run `uvx --from "rushes[asr]" rushes doctor`.

For browser captures, add the `cards` extra, then install Chromium.

- In an active pip environment, run `python -m playwright install chromium`.
- With pipx, read the version from `pipx runpip rushes show playwright`. Replace `VERSION` in
  `pipx run --spec "playwright==VERSION" playwright install chromium` with that number.
- With uvx or uv tool, use `uvx --from "rushes[cards]" playwright install chromium` with the same Rushes version.
- In a source checkout, run `uv run --extra cards playwright install chromium`.

Installs that use the same models folder can share downloaded models.

## Uninstall

Run `rushes doctor` before uninstalling to see the locations in use.

1. Remove Rushes with `pipx uninstall rushes`, `uv tool uninstall rushes`, or `python -m pip uninstall rushes`
   in its environment. For the container, use `docker rmi ghcr.io/jordanallenlewis/rushes`.
2. To remove saved data, check the default folders below first. Keep models used by other installations.
   In shared or custom locations, remove only Rushes files. `RUSHES_SETTINGS` names one file. Leave its parent folder alone.
   `RUSHES_CACHE`, `RUSHES_DATA` and `RUSHES_MODELS` can each point to a shared folder.

   | | Models and cache | Programs it fetched, notes | Settings and your own profiles |
   |---|---|---|---|
   | Linux | `~/.cache/rushes` | `~/.local/share/rushes` | `~/.config/rushes` |
   | macOS | `~/Library/Caches/rushes` | `~/Library/Application Support/rushes` | `~/.config/rushes` |
   | Windows | `%LOCALAPPDATA%\rushes\cache` | `%LOCALAPPDATA%\rushes\data` | `%USERPROFILE%\.config\rushes` |

3. Three more things are outside these folders. Look before you delete them, because other programs may use them too: speech models in `~/.cache/huggingface/hub`
   (folders that start with `models--Systran--faster-whisper`), the npm cache of a build from git (`~/.cache/rushes-npm`,
   only Rushes uses it), and agent skills, if you ran `rushes skills install`, in the folder it printed.

Your recordings are never touched. The finished videos are in `_rushes` beside each recording: delete that folder if you do
not want them.

## Troubleshooting

`rushes doctor` ends with what to do next. These are the faults we know, by what you see.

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

- **Linux:** `sudo apt install ffmpeg`, or with your package manager.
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

### Fedora: Unknown encoder 'libx264'

Fedora's own `ffmpeg-free` cannot write H.264. Switch on [RPM Fusion](https://rpmfusion.org/Configuration), then
`sudo dnf swap ffmpeg-free ffmpeg --allowerasing`.

### ffmpeg made no progress and was stopped

FFmpeg 9.1 from Homebrew and Chocolatey can stand still while it writes sound. Rushes stops it and tries again in another
way by itself. If a run still ends with this line, run it again: the finished steps stay.

### The disk is full

Check the range cache with `rushes cache info`. If it is large, `rushes cache gc --max-gb 1` trims that cache to
about 1 GB. Downloaded models stay. To store new models on another disk, set `RUSHES_MODELS` to a folder there
before running `rushes models fetch --core`. Once you have space, retry the command.

If the install itself stops with `No space left on device`, `pip` may have run out of room in the folder for temporary
files: set `TMPDIR` (Windows: `TEMP`) to a folder on a bigger disk and try again.

### A slow connection, or one that breaks

Run the same command again. `rushes models fetch --core` goes on where it stopped if the server supports it.
Otherwise it downloads the file again. If the last step failed while saving a verified file, Rushes checks it again
and can finish without another download.

If the install itself times out, give it more time: `pipx install --pip-args="--timeout 120 --retries 10" rushes`,
or `UV_HTTP_TIMEOUT=600 uv tool install rushes`.

### The certificate is not trusted

`does not trust the certificate`, or `CERTIFICATE_VERIFY_FAILED`. (When it says that a certificate `has expired`, look at the
date and the time of your computer first.)

- **macOS** with Python from python.org: open the folder Python 3.x in Applications and run `Install Certificates.command`.
- **Behind a company network:** ask for its certificate file and set `SSL_CERT_FILE` to it.

### no permission to use a folder

- **Linux and macOS:** the folder belongs to another user, often after `sudo`. `sudo chown -R "$USER" <folder>` gives it back.
- **Container:** see [The container](#the-container).
- **Windows:** "Controlled folder access" protects Documents and Videos. Use another folder, or allow Python in Windows
  Security, Virus and threat protection, Ransomware protection.

### a file is open in another program

Windows does not let a program replace a file that another one has open. Close the video player or the editor that shows the
file, then run the same command again. Rushes waits for a virus scanner by itself.

### DLL load failed

On Windows, `DLL load failed while importing` (`cv2`, `onnxruntime` or `ctranslate2`) means that the Microsoft runtime is
missing: `winget install Microsoft.VCRedist.2015+.x64`, then open a new PowerShell. On Windows N, also add the Media Feature
Pack in Settings, Optional features.

### libGL.so.1 or libgthread-2.0.so.0 is missing

A slim Linux image without the desktop libraries: `sudo apt install libgl1 libglib2.0-0`.

### Windows or Linux on ARM

MediaPipe has no package for these. Faces are still found; the parts that need MediaPipe are reported as missing. Windows on
ARM can use the x64 Python, which has every part.

### npm failed while installing from git

Install without the pages of the studio: `RUSHES_UI_BUILD=skip` before the command (PowerShell:
`$env:RUSHES_UI_BUILD="skip"`), or see [the studio's page](gui.md#if-the-page-says-the-studio-is-missing).

### Something else

A message that starts with `Something went wrong inside Rushes` is our fault, not yours. Send it with the lines above it to
[the issues](https://github.com/jordanallenlewis/rushes/issues).
