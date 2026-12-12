# Install Rushes and check your setup

## Windows (winget)

In PowerShell, install FFmpeg and Python:

```powershell
winget install Gyan.FFmpeg
winget install Python.Python.3.13
```

Close the terminal and open a new PowerShell. Install pipx and add its commands to your user PATH:

```powershell
py -m pip install --user pipx
py -m pipx ensurepath
```

Close the terminal again and open a new PowerShell. Check FFmpeg, install the published Rushes package, and check the result:

```powershell
ffmpeg -version
pipx install --backend pip rushes
rushes --version
rushes doctor
```

The explicit `pip` backend avoids pipx choosing a locally installed `uv` backend automatically.

**Tested on** Windows AMD64, build 26300: the winget install and PowerShell reopening sequence with Python 3.13.17,
FFmpeg 9.1, pipx 1.21.1, and the published Rushes package. The published package printed `rushes 0.3.0rc1`.
On that installation, these lines appeared in the doctor report:

```text
ffmpeg: ffmpeg version 9.1-full_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers
  filters: ass, loudnorm, ebur128, libvmaf, lut3d
tools: ffmpeg, ffprobe, whisper-cli (missing), auto-editor (missing), deep-filter (missing), gitleaks (missing), node, npx, ffmpeg-normalize (missing)
```

Look for the FFmpeg version and both `ffmpeg` and `ffprobe` on the `tools:` line. The `ass` filter supports
burned-in captions. This machine already had Node.js installed. On a machine without Node.js, `node` and `npx`
can also be reported as missing. The other tools marked `(missing)` above are optional for the base install. Python extras
marked `(-)`, missing models, and disabled stages such as transcription or graphics tell you which features need
more setup. GPU and encoder results vary by machine. See [hardware and extras](../hardware.md).

### If PowerShell cannot find a command

- **`ffmpeg` or `ffprobe`:** Close all terminal windows and start PowerShell again. Run
  `winget list --id Gyan.FFmpeg --exact`. If the package is absent, repeat the FFmpeg install step.
  If it is installed, use `Get-Command ffmpeg, ffprobe` to check whether PowerShell can find both commands on PATH.
- **`pipx` or `rushes`:** Run `py -m pipx ensurepath`, close the terminal and open a new PowerShell.
  Run `py -m pipx list`. If Rushes is absent, run `pipx install --backend pip rushes`. Retry `rushes --version`.

## Debian/Ubuntu

Use Debian 12, Ubuntu 24.04, or a newer release with Python 3.11 or newer. Install FFmpeg and pipx:

```bash
sudo apt update
sudo apt install ffmpeg pipx
pipx ensurepath
```

Close the terminal and open a new one. Check FFmpeg, install Rushes in its own environment, and check the result:

```bash
ffmpeg -version
pipx install rushes
rushes --version
rushes doctor
```

Check that `rushes --version` prints a Rushes version and that the doctor report shows the FFmpeg version,
`ffmpeg` and `ffprobe` on the `tools:` line, and `ass` among the filters. Hardware encoders depend on the machine.
The optional-tool and Python-extra messages described in the Windows section also apply here.

If `ffmpeg` is missing, retry `sudo apt install ffmpeg`, then run `command -v ffmpeg`.
If `rushes` is missing, run `pipx ensurepath`, open a new terminal, and retry `rushes --version`.
Use `pipx list` to confirm Rushes is installed.

**Test status:** the complete Debian/Ubuntu walkthrough has not yet been verified on a clean installation.
See [#68](https://github.com/jordanallenlewis/rushes/issues/68).

## macOS

With Homebrew available, install FFmpeg with subtitle support and pipx:

```bash
brew install ffmpeg-full pipx
pipx ensurepath
echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zprofile
```

Close Terminal and open a new window using the default zsh login shell. Check FFmpeg, install Rushes, and check the result:

```bash
ffmpeg -version
pipx install rushes
rushes --version
rushes doctor
```

Check that `rushes --version` prints a Rushes version and that the doctor report shows the FFmpeg version,
`ffmpeg` and `ffprobe` on the `tools:` line, and `ass` among the filters. The optional-tool and Python-extra
messages described in the Windows section also apply here. GPU results vary by Mac.

If `ffmpeg` is missing, run `brew --prefix ffmpeg-full` to check the install location, then open a new Terminal
window so it reads the PATH setting. If you use another shell, add that formula's `bin` directory to its startup file.
If `rushes` is missing, run `pipx ensurepath`, open a new Terminal window, and retry `rushes --version`.
Use `pipx list` to confirm Rushes is installed.

**Test status:** the macOS walkthrough has not yet been verified on a native Mac.
See [#69](https://github.com/jordanallenlewis/rushes/issues/69).
