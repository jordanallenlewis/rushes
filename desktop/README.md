# The Rushes desktop app

A [Tauri 2](https://v2.tauri.app) app: a window around the studio that `rushes serve` serves. Installing and updating it:
[docs/desktop.md](../docs/desktop.md). Why it is built this way: [docs/design/desktop-app.md](../docs/design/desktop-app.md).

| Folder | What it is |
|---|---|
| `core/` | every decision the app makes, without Tauri: the engine's life, versions, updates, links. `cargo test` here needs no system libraries |
| `src-tauri/` | the app: window, tray icon, menus, notifications, updater |
| `shell/` | the start page, shown until the engine runs. The only HTML the app has of its own |

There is no copy of the studio here, and there must never be one: change `ui/` and both the browser and this app have it
(docs/desktop.md, "Always in sync").

## Build it

You need Rust (stable), Node 22, [uv](https://docs.astral.sh/uv/) and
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

## Work on it

```sh
cargo test --manifest-path desktop/Cargo.toml              # the core
npm --prefix desktop run dev                               # the app, after staging once
```

`RUSHES_DESKTOP_ENGINE=/path/to/rushes` starts that engine instead of the one in the app, for example `.venv/bin/rushes`
of this checkout. Stage again after changing `pyproject.toml` or `uv.lock`.
