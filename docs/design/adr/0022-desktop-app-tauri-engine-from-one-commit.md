# 0022: The desktop app is a Tauri shell around the engine's own studio, with the engine of the same commit

## Status
Proposed.

## Date
2026-12-20

## Context
ADR 0019 chose a web UI served by `rushes serve` and left a desktop shell for later. The app has to be in Rust, show the
same studio as the browser at all times, install without a terminal, be signed on Windows and macOS, and update itself.

## Decision
- **Tauri 2** (MIT / Apache-2.0) in `desktop/`. The decisions are in a crate without Tauri, so they are tested without
  system libraries.
- **The app contains no studio.** The window loads it from the engine on 127.0.0.1. `tests/test_desktop_sync.py` fails
  when a studio build, a second version number or an incompatible API range gets in.
- **The app carries the engine of its own commit** as the released wheel, the hashed packages of `uv.lock`, and `uv` to
  install them, in a folder of its own.
- **Updates** come from GitHub Releases, signed with a minisign key, offered in stages that each computer works out for
  itself, with a way back to the version before.
- **Signing:** Apple Developer ID with notarization; Azure Trusted Signing on Windows; a signed list of checksums on
  Linux. The workflow publishes only when everything is signed.

## Consequences
- A change in `ui/` reaches the app without work, and there is nothing to keep alike.
- The first start downloads the engine, about 2 GB on disk, and needs the internet.
- The studio must also work in WebKit (macOS, Linux), not only in Chromium.
- Losing the update key would cut off every installed app. The setup in [docs/desktop.md](../../desktop.md) says how to
  keep it.

## Alternatives
Electron (a browser to ship and patch), a native toolkit (a second interface to maintain), a frozen Python in the app
(size, signing, no GPU packages): [desktop-app.md](../desktop-app.md#decisions).
