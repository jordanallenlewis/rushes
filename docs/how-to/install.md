# Install Rushes

Goal: `rushes` and FFmpeg on your `PATH`, checked with `rushes doctor`.

## Windows

Not written yet. See [Install](../../README.md#install) in the README.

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

   The second command prints `rushes <version>`.

5. Check the setup.

   ```bash
   rushes doctor
   ```

### Healthy output

Trimmed output from an Apple Silicon Mac. Versions, chip and counts differ per machine.

```text
rushes 0.3.0rc1 on Darwin arm64, 14 CPUs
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

To transcribe your own footage (the `asr` warning) and cut filler words, add those extras:

```bash
brew install python@3.13
pipx uninstall rushes
pipx install --python "$(brew --prefix python@3.13)/bin/python3.13" "rushes[asr,align]"
rushes models fetch --core
```

Python 3.13 is named because some extras have no packages for newer Python versions yet. Reinstall from scratch:
`pipx install --force` keeps the old Python.

For GPU and other extras, see [Hardware](../hardware.md).

### Troubleshooting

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

Tested on: macOS 26.7.3, Apple M3 Max (base steps, on a Mac already in use; extras not tested).
