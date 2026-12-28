# The Rushes desktop app

A [Tauri 2](https://v2.tauri.app) app: a window around the studio that `rushes serve` serves. Installing and updating it:
[docs/desktop.md](../docs/desktop.md). Why it is built this way: [docs/design/desktop-app.md](../docs/design/desktop-app.md).

| Folder | What it is |
|---|---|
| `core/` | every decision the app makes, without Tauri: the engine's life, versions, updates, links. `cargo test` here needs no system libraries |
| `src-tauri/` | the app: window, tray icon, menus, notifications, updater |
| `setup/` | the windows of the Windows installer, a small library inside the MSI ([ADR 0025](../docs/design/adr/0025-windows-msi-with-its-own-windows.md)). `src-tauri/windows/` has the package itself |
| `dmg/` | the picture in the window of the Mac disk image, and the pinned tools that build it |
| `shell/` | the start page, shown until the engine runs. The only HTML the app has of its own |

There is no copy of the studio here, and there must never be one: change `ui/` and both the browser and this app have it
(docs/desktop.md, "Always in sync").

## Build it

You need Rust (stable), Node 22.12 or newer, [uv](https://docs.astral.sh/uv/) and
[Tauri's system packages](https://v2.tauri.app/start/prerequisites/). On Debian and Ubuntu:

```sh
sudo apt install build-essential libwebkit2gtk-4.1-dev libayatana-appindicator3-dev libssl-dev librsvg2-dev libxdo-dev patchelf
```

The Tauri CLI wants `libayatana-appindicator3-dev` because the app has a tray icon, and makes the `.deb` depend on
`libayatana-appindicator3-1`. The app itself draws the icon over D-Bus and never loads that library.

Then, from the repository's root:

```sh
uv build --wheel                                           # the engine, with the studio in it
npm ci --prefix desktop
uv run --no-project --python 3.13 python scripts/desktop_stage.py --wheel dist/rushes-*.whl  # engine, uv and icons into src-tauri
npm --prefix desktop run build                             # installers in desktop/target/release/bundle
```

A build made this way is not signed and does not update itself.

On a Mac that makes `Rushes.app`. The disk image is a step of its own, because Tauri leaves its window bare in CI:

```sh
uv venv --python 3.13 build/dmg && uv pip install --python build/dmg --require-hashes -r desktop/dmg/requirements.txt
bundle=desktop/target/release/bundle
build/dmg/bin/python scripts/desktop_dmg.py build $bundle/macos/Rushes.app $bundle/dmg/Rushes.dmg
build/dmg/bin/python scripts/desktop_dmg.py check $bundle/dmg/Rushes.dmg
```

`dmg/background.svg` is the picture behind the icons, and `desktop_dmg.py` says where the icons go. Nothing drawn from it is in
the repository. To see a change on real Macs, run the workflow Desktop release on your branch: it publishes nothing and keeps
pictures of the open window, in light and in dark, as `desktop-window-macos-15` and `desktop-window-macos-26`.

## Work on it

Look at the installer's windows on Windows, without installing anything (`install`, `update`, `remove` and the others are
in the example's code; add a scaling such as `1.5`, or `contrast`). `resources` holds the three Inter fonts from
`src/rushes/data/fonts/inter` and `Rushes.ico`:

```sh
cargo run --manifest-path desktop/Cargo.toml -p rushes-setup --example windows -- resources install
```

`scripts/desktop_msi.py check` installs, updates, repairs and removes the real MSI. Desktop CI runs it on every change
here and keeps its pictures as `desktop-windows-installer`.

```sh
cargo test --manifest-path desktop/Cargo.toml              # the core
npm --prefix desktop run dev                               # the app, after staging once
```

`RUSHES_DESKTOP_ENGINE=/path/to/rushes` starts that engine instead of the one in the app, for example `.venv/bin/rushes`
of this checkout. Stage again after changing `pyproject.toml` or `uv.lock`.
