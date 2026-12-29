# Desktop app: the studio in a window of its own (design)

Status: written in `desktop/`, not yet tried on real computers, not released
([ADR 0022](adr/0022-desktop-app-tauri-engine-from-one-commit.md)).
Installing, updating, signing: [docs/desktop.md](../desktop.md). Building it: [desktop/README.md](../../desktop/README.md).

This page was an exploration of three shapes: a thin GUI over the command line, the local web studio wrapped in a
desktop shell, or a native toolkit. The second was built. The questions the exploration left open are at the end.

## What has to be true

1. **One studio.** The app and the browser show the same interface at all times, without anybody keeping them alike.
2. **Nothing to install first.** No terminal, no Python. Somebody who edits videos opens it and it works.
3. **No warning on install, no chore on update.** Signed, notarized, updated by itself, and a way back. (2026-12-22:
   the installers ship without paid certificates, so the system asks once at first start:
   [desktop.md](../desktop.md#the-first-time-you-open-it).)
4. **The engine stays headless.** The app has no editing capability that the command line lacks.

## Shape

```
Rushes app (Rust, Tauri 2)                            engine (Python, from the app's own wheel)
  start page   shell/, shown until the engine runs
  window  ---- http://127.0.0.1:PORT/?t=TOKEN ------>  rushes serve --supervised 1
  core         starts it, reads one ready line,          serves the studio that is in the wheel
               watches it, stops it by closing stdin     and the API; token and port of this start
```

- **Tauri 2**, not Electron: it uses the system's web view, so the app is a few megabytes and there is no browser of
  ours to keep patched. Its licence fits (MIT / Apache-2.0). The price: three web views instead of one, so the studio
  must work in WebKit as well.
- **Two crates.** `core` holds every decision and needs no system libraries to test. `src-tauri` connects them to
  windows, menus and dialogs, and holds as little as possible.

## Decisions

**The studio is not in the app.** Tauri apps usually carry their web page. Here the window loads it from the engine, so
there is no second copy that could be older. That makes rule 1 true by construction and not by discipline. What the app
does have is a start page, for the time before the engine runs and for when it cannot.

**The engine is installed by uv, not frozen into the app.** The app carries `uv` (under the name `rushes-uv`, so it is
never mistaken for the user's), the wheel, and the packages of `uv.lock` with their hashes. The first start installs
them into a folder for that version. The alternatives were worse:

| Alternative | Why not |
|---|---|
| Freeze Python and every package into the app (PyInstaller) | Close to 2 GB in every download and every update; each library inside would have to be signed and notarized; no way to add GPU packages |
| Use whatever `rushes` is on the PATH | Most people have none, and one of another version breaks rule 1. It is used when its version is exactly the app's |
| Ask the user to install it | Breaks rule 2 |

The price is a download on the first start, so the first start needs the internet.

**On Windows one MSI, with windows of its own.** It installs for one person without an administrator, and its windows are
a small library inside the package, because Windows Installer's own cannot be made to look like Rushes
([ADR 0025](adr/0025-windows-msi-with-its-own-windows.md)).

**A start is one line.** The engine chooses a free port and makes the token, and writes both as JSON to its standard
output. They are never in a command line, where other programs could read them, or in a log. The token is for one start
and is not saved. The app keeps the engine's standard input open: when it closes, because the app quit or crashed, the
engine cancels its runs and ends. This works the same on all three systems and leaves no engine behind.

**Both sides check the version.** The app states its API version, and the engine refuses one it does not take. The
engine states its own, and the app refuses one it does not know. The refusal says which of the two is too old, so the
app can offer the right button. Within one release both always fit; the check is for engines from elsewhere.

**The studio's page is a page, not a part of the app.** It gets no access to Tauri: no command, no file, no shell. A
fault in the page gives an attacker what it would give them in a browser. The window goes to the engine's own address
and nowhere else; other links open in the browser.

**A staged rollout without a server.** `latest.json` on the GitHub Release says what share of computers a version is
for. Each computer has a random number, mixes it with the version, and decides for itself. Nobody learns who updated. 0
percent calls a version back.

**Two ways back.** The app notes each start before anything else happens and clears the note when the studio is on
screen. A loaded page is not enough: it stays empty when its script is refused. So the studio tells the engine that it
drew, the app asks the engine, and the page still has no way to reach the app (`core/src/drawn.rs`). An empty window ends
in the start page with a message, and its note stays.
A new version with two notes and no studio is offered to be replaced by the last one that worked. For the engine there
is a smaller way: the one from before is kept, and used when the new one cannot be installed or started.

**The studio draws first.** The first time a new engine hears that the studio has drawn, it starts reading the large
libraries and checking the hardware in the background (`src/rushes/serve/warm.py`). On Windows a hidden child process
does this work. A virus scanner checking those libraries can then hold up the child while the engine answers requests.

**Optional downloads start in the studio.** The desktop window accepts a small set of actions from the current
studio with its page key. The app chooses every file and destination. It only changes its current managed engine.
FFmpeg comes separately under the GPL, with SHA-256 and executable checks. Extra tools and NVIDIA support use
the app's hash-pinned requirements in separate folders. Before switching engines, Rushes checks NVIDIA support
in a separate process, waits for work to finish and closes the engine to new jobs. The processor engine stays usable.

**Closing the window can keep the engine running.** An edit takes long, and a computer can help others while nobody looks
at it. The first close asks, and an icon in the notification area is the way back. What each event does is one table in
`core/src/background.rs`. Three rules decide the odd cases: a window is hidden only where something brings it back, Quit
ends everything and asks when work would be lost, and a logout is never held up by a question.

**The Linux icon goes over D-Bus** (StatusNotifierItem, Tauri's `linux-ksni`) and not through libappindicator. Then a left
click arrives, and the app can ask whether the desktop shows such icons at all. libappindicator does not say.

**The icon is made from the brand's small mark** when the app starts: white on a dark tile, which can be read on a light
and on a dark bar. A Mac gets the plain mark as a template image and colours it itself.

**The hidden page rests.** WebKit notices that its window is gone; WebView2 is told. The studio then stops asking the engine
for its lists (`ui/src/lib/whileVisible.ts`), and the app itself asks half as often.

## What is open

- **The title bar** follows the system's light or dark mode, not the studio's own setting.
- **An app that cannot open at all** cannot offer the way back. The release page is the only help.
- **The `.deb`** does not update itself. An apt repository would fix that.
- **Windows on Arm and Linux on Arm** have no build.
- **The agent inside the app.** The exploration wanted the user's own agent CLI to run in the same window, behind the
  provider-neutral `agent` port, without the app ever touching its login. That belongs to the studio, so both the
  browser and the app get it ([agent sessions](../explanation/agent-sessions.md)). The vendors' terms are checked in
  [ADR 0023](adr/0023-agent-programs-and-vendor-terms.md): it can only be the user's own choice, not a default.
- **Measurements.** Memory and start time per system have not been taken.
