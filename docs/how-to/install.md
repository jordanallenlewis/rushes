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

These lines matter. Versions, chip and counts differ per machine.

```text
rushes <version> on Darwin arm64, <n> CPUs
ffmpeg: ffmpeg version <version> ...
  filters: ass, loudnorm, ebur128, ...
tools: ffmpeg, ffprobe, ...
suggested hardware profile: ...
per-stage plan:
```

The setup is healthy when `ffmpeg` is found, and `ass`, `ffmpeg` and `ffprobe` are not marked `(missing)`.

### Lines you can ignore

A plain `pipx install rushes` has no optional engines, so these are expected:

- `(missing)` after `whisper-cli`, `auto-editor`, `deep-filter`, `gitleaks`, `ffmpeg-normalize`, `node`, `npx` or
  `libvmaf`.
- `(-)` after a name in `python extras`.
- `hyperframes ...: not ready` and `graphics: off` (motion graphics).
- `core models missing`, `filler cuts (word alignment): not ready`.
- `remote worker: none configured`.
- `no backend passed its probe` warnings for `face`, `matte`, `graphics` and `asr`.

To transcribe your own footage (the `asr` warning) and cut filler words, add those extras:

```bash
pipx install --force "rushes[asr,align]"
rushes models fetch --core
```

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

Tested on: TODO (macOS version, chip)
