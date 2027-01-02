# The desktop app

The [studio](how-to/gui.md) in a window of its own, for Windows, macOS and Linux. It starts the engine for you, so you
need no terminal and no Python. Your footage stays where it is. It leaves the computer only through something you set up or start: another
computer of yours, a hosted AI service or an upload ([the full list](../SECURITY.md#what-can-use-the-network)).

**Status:** new with Rushes 0.4. The installers are on the
[releases page](https://github.com/jordanallenlewis/rushes/releases). Test versions are marked Pre-release there.

## Install

These links give the newest finished version, from Rushes 0.4 on. Every version, with its notes and checksums, is on the
[releases page](https://github.com/jordanallenlewis/rushes/releases). If a link fails, look for the same
filename on the release marked **Latest**.

| Computer | Download | How |
|---|---|---|
| Windows 10 or 11 | [Rushes-windows-x64.msi](https://github.com/jordanallenlewis/rushes/releases/latest/download/Rushes-windows-x64.msi) | Open it and press Install. It installs for you only and asks for no administrator |
| Mac with Apple silicon, macOS 15 or newer | Look for `Rushes-macos-arm64.dmg` on the [releases page](https://github.com/jordanallenlewis/rushes/releases) | If the release has no Mac app, use the [command line install](how-to/install.md#macos) |
| Linux from 2022 or newer (glibc 2.35) | [Rushes-linux-x86_64.AppImage](https://github.com/jordanallenlewis/rushes/releases/latest/download/Rushes-linux-x86_64.AppImage) | Allow it to run (see below), then double-click it. Updates itself |
| Debian, Ubuntu | [Rushes-linux-x86_64.deb](https://github.com/jordanallenlewis/rushes/releases/latest/download/Rushes-linux-x86_64.deb) | Double-click it. Does not update itself |

There is no app for Intel Macs: several packages the engine needs no longer come for them. On Linux older than
Ubuntu 24.04 or Debian 13 the optional cut engine `auto-editor` is left out; the default one needs nothing extra.

### The first time you open it

The installers do not carry a paid certificate from Apple or Microsoft, so the system asks once whether you trust them.
You need no terminal on any system.

- **Windows** shows "Windows protected your PC" when you open the installer, and names an unknown publisher. Press More
  info, then Run anyway. Windows counts how often each file is downloaded, so this comes back with every new version you
  download yourself. Updates that the app installs are not affected.
  - **Smart App Control,** which some new Windows 11 computers have switched on, can block Rushes completely. Windows has
    no exception for one program: you would have to
    [switch it off](https://learn.microsoft.com/windows/apps/develop/smart-app-control/overview) for all, so think about
    it first.
  - **A computer from work or school** can forbid installers for one person. Windows then says that the installation is
    forbidden by system policy, and only the people who look after the computer can change that. Windows Server forbids it
    from the start for everybody who is no administrator
    ([DisableMSI](https://learn.microsoft.com/windows/win32/msi/disablemsi)).
- **Ubuntu, Debian:** double-click the `.deb` and press Install.
- **AppImage:** open the file's Properties, allow it to run as a program, then double-click it.
  Video plays through GStreamer, which most desktops have. If the preview stays black, install its plugins "good",
  "bad" and "libav", on Ubuntu and Debian `gstreamer1.0-plugins-good`, `gstreamer1.0-plugins-bad` and `gstreamer1.0-libav`.

You can [check that a file is the one this project built](#what-is-signed-and-how-to-check-it) first.

### On a Mac

The same steps with pictures: [rushes.cloud/install/mac](https://rushes.cloud/install/mac).

1. **Drag Rushes to Applications.** Open the file you downloaded. A window shows both.
2. **Open Rushes once.** Your Mac says "Rushes" Not Opened, because Apple could not verify it. Press **Done**, not Move to
   Trash.
3. **Go to Privacy & Security.** Open System Settings, choose Privacy & Security and scroll down to Security.
4. **Press Open Anyway** beside the line about Rushes. Press Open Anyway again when your Mac asks, then use Touch ID or your
   password.

You do this once. Updates that the app installs do not ask again.

- **No Open Anyway?** It is there only after you tried to open Rushes, for
  [about an hour](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unknown-developer-mh40616/mac). Open
  Rushes again, press Done and look once more. Holding Control while you click no longer helps, since macOS 15.
- **A Mac from work or school** [can forbid it](https://support.apple.com/en-us/102445). Then only the people who look after
  it can allow Rushes.
- **If your Mac says Rushes is damaged,** the download is not complete. Put it in the Trash and download it again.
- **If Rushes says it is still running from the download,** quit it and do step 1.

### What the app does then

The first screen asks whether Rushes should look for updates. It sets up Python and the editing engine
(about 2 GB on disk) and opens the studio. **Details** shows package messages and opens if setup fails.

**Hardware** lets you choose what else to add. You can leave that page while a download runs, or go back to
pause, resume, cancel or try again. When the installer cannot report bytes, the bar moves without a percentage.
Resuming can restart the current file. Rushes keeps editing on the processor while NVIDIA support downloads.
Once work finishes, the engine switches over in the same window.

- **[FFmpeg](https://ffmpeg.org)** reads and exports video. After the studio opens, Rushes downloads both FFmpeg
  and FFprobe automatically if either is missing or cannot run. The bar shows the size when the server provides it.
  **Cancel** stops automatic downloads of FFmpeg, even after a restart. Use **Install FFmpeg** in **Hardware**
  to start it yourself. Rushes also waits for you on a connection reported as metered or in data saver mode.
  If you're offline, reconnect and press **Try again**.
  The GPL builds come from [BtbN](https://github.com/BtbN/FFmpeg-Builds) on Windows and
  Linux and [Martin Riedl](https://ffmpeg.martin-riedl.de) on Mac. Rushes checks the SHA-256 of each download
  and runs both programs before putting them in place.
- **NVIDIA support** speeds up speech and picture models on Windows and Linux. When the driver reports a card,
  the studio shows the download size and [NVIDIA's licence](https://docs.nvidia.com/cuda/eula/index.html).
  You can choose **Install** or **Stay on the processor**, and change your mind in Hardware.
  Rushes checks the speech libraries and runs a small model on the card. If that fails, it keeps the processor
  engine. An app update refreshes previously installed NVIDIA support in the background using the new engine's
  checked packages. A Mac uses the built-in Core ML provider where available.
- **Extra tools** adds auto-editor (Unlicense) for cutting silences. The usual cut works without it.
  **Tools on this computer** lists more optional tools for sound, graphics and pictures. On Windows, pausing
  this group stops the current attempt. Resume checks which tools are still missing and installs those.
- **Models** add individual features such as finding faces or separating people from the background.
  Hardware lists the size and licence of each available download.

**Which windows remain?** The first installer runs before the app exists. Windows Installer also shows progress
when it replaces the closed app, repairs it or removes it. If the installer cannot draw its own window,
Windows Installer uses the standard one. Choosing a different installation folder opens the system folder picker.
If WebView2 is missing, Microsoft's bootstrapper installs it silently so Windows can display the studio.
The Mac disk image opens in Finder so you can copy the app to Applications. A Linux package manager handles
installation and replacement of a `.deb`.
Only the operating system can grant permission to open or install an app, including the trust checks above.
Optional downloads need no separate installer window.

**Graphics filters** are available in **Hardware**. With them, smoothing the
skin and blurring the background run on this computer's graphics card instead of its processor, also for the computers
paired with it.

| Computer | Download | On disk |
|---|---|---|
| Windows with an NVIDIA card | 2.1 GB | 3.1 GB |
| Linux with an NVIDIA card | 2.7 GB | 4.4 GB |
| Mac with Apple silicon | 0.15 GB | 0.6 GB |

- They are [PyTorch](https://pytorch.org) (BSD-3-Clause). For NVIDIA cards NVIDIA's libraries come with it, under
  [NVIDIA's licence](https://docs.nvidia.com/cuda/eula/index.html). They need NVIDIA driver 580 or newer. Other graphics
  are not supported, and Hardware says so.
- The app checks the SHA-256 of every file, then runs a small sum on the card. If that fails, it removes them again.
- **Cancel** deletes what has arrived. After a lost connection it is kept for a week, and trying again goes on from there.
- An update of the app keeps them. **Remove** in Hardware takes them away.

Projects go to a folder `Rushes` in your videos folder until you open another one.

**Open footage** by dropping a folder on the window, or with File, Open Footage. Files dropped while the studio asks for
footage go into that project. A notification tells you when a run ends or needs your answer while the window is closed or minimized.

**No account needed.** To see your website saves, choose **Sign in** in the sidebar and confirm once in your
browser. Back in Rushes, open **Taste Library > Saved**. [Account choices and help](how-to/account.md) cover
signing in on another device, managing permissions and signing out offline.

**Links.** `rushes://` opens the app, for example `rushes://take/holiday` or, for the page of a [shared
taste](reference/shared-styles.md#a-link-to-a-style), `rushes://style/paper-boat/quick-cuts`. A link only shows a page: it
cannot start a run or change anything.

## Keep it running in the background

The first time you close the window, Rushes asks: **Keep running** or **Quit**. It remembers the answer. To change it, use
**Keep Running When the Window Is Closed** in the File menu (on a Mac, in the Rushes menu).

While it keeps running, edits go on and a small Rushes icon stays:

| Computer | Where the icon is |
|---|---|
| Windows | At the right end of the taskbar. Windows may put it behind the small arrow there; drag it out to always see it |
| Mac | In the menu bar. The red button hides the window without a question, as in other Mac apps, and a click on the Dock icon brings it back |
| Linux | In the bar of desktops that show such icons, for example KDE Plasma, Cinnamon and Ubuntu. GNOME elsewhere needs its AppIndicator extension |

- **Left click** opens the window. Starting Rushes again, a `rushes://` link and footage opened with Rushes do the same.
- **Right click** shows the menu: Open Rushes, what it is doing ("Editing, about 12 min left"), Others May Use This Device, and
  Quit Rushes. The time appears once Rushes knows how long each step takes, which is after the first full run of a project.
- **A notification** says when a run finishes, fails or needs your answer. Click it to open the window.
- **On a desktop without a place for icons** there would be no way back, so closing the window quits. Rushes says so once.
  If the place disappears later, the window comes back by itself.

**Quit ends everything.** It asks first when an edit is going, or when another computer is using this one. Only the Quit of
the Mac's Dock menu does not ask. Logging out and shutting down are never held up: the edit stops, what is finished is kept,
and the next run continues from there.

**Start Rushes with This Computer**, in the same menu, is off until you switch it on. Rushes then starts without its window
when you log in. It is set for you only and needs no administrator. If you
shared this computer before, sharing comes back too ([how](how-to/two-computers.md#after-a-restart)).

## Always in sync

The app, the studio and the engine are one product with one version number, built from one commit. This is the rule:

1. **The app has no studio.** Its window loads the page from the engine, as a browser does. A change in `ui/` is in both
   without any more work. The only page of the app's own is the start page.
2. **The app carries its engine:** the very wheel that is published on PyPI for that version, and the exact packages of
   `uv.lock`. It installs them in a folder of its own and touches no other Python on the computer.
3. **They update together.** An app update brings the engine of the same release. There is no second update to wait for.
4. **Each side refuses the wrong other half.** The engine says which API version it speaks and the app says which one it
   needs. If they do not fit, for example with an engine you installed yourself, the app says which of the two to update
   and offers the button.

`tests/test_desktop_sync.py` fails when a change breaks this: a studio build in the app, two version numbers, an app and
an engine that would refuse each other, or other colours on the start page.

**Use your own engine.** The app takes a `rushes` from your PATH when it is exactly the app's version. To use another
one, for example with GPU packages you added, put its path in `state.json` (in the data folder below) as
`"engine": "/path/to/rushes"`, or set `RUSHES_DESKTOP_ENGINE`.

## Windows: options, repair and the command line

The first window has one button to press. **Options** has the folder, the icon on the desktop and the licence.

**Repair or remove:** open the same installer again, or press Modify beside Rushes in Settings, Apps. Repair puts back
files that are damaged or missing. Projects, settings and models stay.

**Without a window,** for scripts and for people who look after many computers. Run it as the person who will use Rushes:

```powershell
msiexec /i Rushes-windows-x64.msi /qn
```

| Add | What it does |
|---|---|
| `INSTALLDIR="D:\Apps\Rushes"` | Another folder than `%LOCALAPPDATA%\Programs\Rushes`. Counts for a first install; an update stays where Rushes is |
| `RUSHES_DESKTOP=""` | No icon on the desktop. Counts for a first install; an update leaves the icon as it is |
| `RUSHES_GO_BACK=1` | Let this version replace a newer one |
| `/l*v install.log` | Write down what happens, to add to a report |

`msiexec /fvamus Rushes-windows-x64.msi /qn` repairs, and `msiexec /x Rushes-windows-x64.msi /qn` removes. Add
`RUSHES_REMOVE_DATA=1` when removing to delete the engine, the models and the settings too. An open Rushes is closed first;
what an edit has finished is kept.

Windows Installer knows only numbers, so Settings can show 0.4.301 for 0.4.0-beta.1. The installer's own windows and the
app show the usual version.

**From the setup program** (`Rushes-windows-x64-setup.exe`, test versions before the MSI): install the MSI over it, or let
the app update itself. It stays in its folder, and Windows lists Rushes once.

## Updates

Rushes checks for a new release in the background when the app starts or you bring its hidden window back
from the tray or Dock. It checks again every six hours, and ten minutes after a check that failed. Other installations check when you open the local
studio in a browser and daily while it stays open. The first screen or Setup suggests leaving checks on
and waits for your choice. A saved off setting stays off.

Automatic version checks run at most once in ten minutes per installation, even across windows, reloads
and failed attempts. A failed check stays quiet. The small version request can use a metered connection.
The app waits for an unmetered connection to download an update automatically, then checks its signature.
A card in the studio offers the update and says **Rushes X is ready** once the download finishes.

- **Update and restart** installs it. If it was not downloaded yet, the card shows how far the download is.
- While something is going the button says what it waits for, as in **Update when this edit finishes**. The update never
  interrupts an edit, a storyboard that is being made, files you are adding, feedback that is being applied, a download or a
  paired device that uses this one: it waits, then says that it restarts in ten seconds, and you can still say **Not now**.
  In the last moment before the restart the studio takes no new work, so nothing you start then is lost halfway.
- Right before it installs, Rushes checks the newest release again. If a newer version is available, Rushes downloads
  that one, checks its signature and restarts once. If the connection is offline, it can use an update it already
  downloaded and verified since you opened the app. A recall, invalid release list, different signature or failed
  new download prevents it from using the earlier file.
- Rushes keeps the engine that worked before the update. A later start can remove it once the new one has
  shown the studio and nothing still runs from the old one, such as an edit you started in a terminal.
- **Later** leaves you alone about this version for three days. A newer version is offered at once.
- If something goes wrong, the card says what, and Rushes goes on as before.

If the studio cannot open yet, the start screen can check for updates in the same window.
On Windows, once Rushes exits, Windows Installer shows progress while it replaces the app.

**Settings, Updates** shows the version that runs and whether there is a newer one, with **Check for updates** and the
switch **Look for updates automatically**. Turn it off to stop all automatic checks, including on opening.
The menu has the same controls. **Check for updates** always checks now. The version is also at the
foot of the sidebar; click it to get there. **Copy** puts the versions and the system on the clipboard for a bug report.

**Get nightly versions**, below it, is off by default. On, the app also offers [each night's build](how-to/nightly.md#in-the-desktop-app)
of the newest code. Off again, it offers the newest release, also when that is older.

**Look for updates automatically** covers the [signed list](reference/updates.md) for plugins, local models and supporting programs.
Rushes checks it at the first idle moment and once a day while open. This list waits for an unmetered connection.
[Update all](how-to/plugins.md#check-for-updates) tests these items together. The app keeps its own installer and restart.

With `.deb`, `pip`, `pipx`, `uv`, Docker or a source checkout, the card shows the upgrade command or
points to the installer. Command-line use never checks for a Rushes release. With `rushes serve`, opening
the local page starts the check. Hosted studios and paired viewers do not check.

If paired computers run different versions, **Hardware** says which one to update. A paired computer cannot update this app,
and neither can a web page: the app hears only its own window.

The app asks GitHub for `latest.json` and downloads the offered file from GitHub. Other installations ask
GitHub’s API for the latest release, falling back to the latest release page if rate limited.
GitHub sees your IP address. The check sends no installed version, device ID or project data.
See [What can use the network](../SECURITY.md).

- **New versions arrive in stages.** A release is first offered to a share of the installed apps. Your app draws a random
  number once, keeps it, and decides by itself when it is its turn. Check for Updates does not wait.
- **If a new version does not work:** when two starts in a row did not show the studio, the third offers to go back to
  the version that worked, and that computer does not take the bad one by itself again. If only the new engine fails, the app runs the one from
  before and tells you.
- **If the app does not open at all,** it cannot offer that. Install the version before from the
  [releases page](https://github.com/jordanallenlewis/rushes/releases) over it. Your projects and settings stay. On
  Windows the installer asks whether you want to go back. To a test version that came as a setup program (`.exe`), remove
  Rushes first.
- **The `.deb`** is replaced by installing the newer one. The app tells you where it is.

## Uninstall

On a Mac and on Linux, switch off Start Rushes with This Computer first, if you use it. Windows forgets it by itself.

| Computer | The app | Its data: engine, settings, logs |
|---|---|---|
| Windows | Settings, Apps, Rushes, Uninstall. It says what stays, and removes the engine, the models and the settings too if you tick that | `%LOCALAPPDATA%\cloud.rushes.desktop`, and the models in `%LOCALAPPDATA%\rushes` |
| macOS | Drag Rushes from Applications to the Trash | `~/Library/Application Support/cloud.rushes.desktop` and `~/Library/Logs/cloud.rushes.desktop` |
| Linux | Delete the AppImage, or remove Rushes in your software app | `~/.local/share/cloud.rushes.desktop` |

Delete the data folder as well to get its space back (on Windows the tick does that). Your projects are in the folders you chose and are not touched.

## What is signed, and how to check it

| File | Signed with | Check it |
|---|---|---|
| All installers | Their SHA-256 in `SHA256SUMS-desktop.txt`, signed with the update key | `sha256sum --check --ignore-missing SHA256SUMS-desktop.txt`, and `minisign -Vm SHA256SUMS-desktop.txt -P KEY` |
| All installers | A statement by GitHub of the commit and workflow that built them | `gh attestation verify FILE --repo OWNER/rushes`, with the owner from this repository's address |
| Updates | The update key. The app checks this before it installs anything | by the app |
| Nightlies | A key of their own, [nightly.pub](../desktop/nightly.pub), which the app accepts only from the nightly list with the switch on | by the app |

`KEY` is the second line of what `plugins.updater.pubkey` in
[tauri.conf.json](../desktop/src-tauri/tauri.conf.json) holds, decoded from base64.

Not signed with a certificate from Microsoft or Apple: the Windows installer and the Mac app. That is why the system asks
at the first start. The Mac app has an ad hoc signature over the whole app, which names nobody. It still shows a changed or
broken file: macOS then says the app is damaged. Each release is checked for it before it goes out.

Not signed either: `latest.json` itself, the list of versions. Someone who could change it on GitHub could hide an update or
offer an older one that was signed. They could not make an app install anything that the update key did not sign. The
engine's packages come from PyPI, and the graphics filters from PyPI and pytorch.org. Each file must have the SHA-256 that
is written in the signed app.

## Signing setup

For the maintainer, once. Nothing here is in the repository except the public update key. The workflow
([desktop-release.yml](../.github/workflows/desktop-release.yml)) only names the secrets. With none of them it builds
unsigned installers and keeps them with the run; with only some of a group it stops and says which are missing. **A
release gets the installers when the update key is set.** Apple and Windows signing are optional and remove the question at
the first start.

| What to get | Cost | For |
|---|---|---|
| [Apple Developer Program](https://developer.apple.com/programs/) | 99 USD a year | Optional. macOS: without it people press Open Anyway in System Settings once |
| [Azure Trusted Signing](https://azure.microsoft.com/products/trusted-signing), Basic | about 10 USD a month | Optional. Windows: the publisher's name instead of "unknown publisher" |
| An update key | free | Updates, and the checksums |

These prices are from memory and were not checked when this was written. Look at the linked pages before you pay.

### 1. A protected place for the secrets

In the repository's settings, under Environments, create `desktop-signing`. Under deployment branches and tags allow
only the tag pattern `v*`. Add yourself as a required reviewer if you want to approve each signing. Every secret below
goes into this environment, not into the repository's own secrets, so no branch and no pull request can read them.

### 2. Updates

```sh
npm ci --prefix desktop
node desktop/node_modules/@tauri-apps/cli/tauri.js signer generate -w ~/rushes-update.key
```

1. Choose a long password. Put the content of `rushes-update.key` into the secret `TAURI_SIGNING_PRIVATE_KEY` and the
   password into `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`.
2. Put the content of `rushes-update.key.pub` into `plugins.updater.pubkey` in `desktop/src-tauri/tauri.conf.json` and
   commit that. It is public.
3. Keep the key file and the password in two safe places offline, then delete the file. **If the key is lost, no
   installed app can ever be updated again:** everybody has to install by hand. If it is stolen, whoever has it and can
   write to the releases can send code to every installed app.

**Nightlies** have a second key, made the same way. Its two secrets have the same names, in an environment `nightly-signing`
that allows only the tag `nightly`. Its public half is `desktop/nightly.pub`. Whoever steals it can reach only the apps with
the nightly switch on.

### 3. Apple (optional)

1. Join the Apple Developer Program. As an individual your name is shown as the developer; an organisation needs a
   D-U-N-S number.
2. In Certificates, Identifiers & Profiles, create a **Developer ID Application** certificate from a request made in
   Keychain Access. Export it with its key as a `.p12` with a password.
3. In App Store Connect, under Users and Access, Integrations, create a team key with the role Developer. Download the
   `.p8`; it can be downloaded once.

| Secret | Content |
|---|---|
| `APPLE_CERTIFICATE` | the `.p12`, as `base64 -i certificate.p12` |
| `APPLE_CERTIFICATE_PASSWORD` | its password |
| `APPLE_SIGNING_IDENTITY` | `Developer ID Application: NAME (TEAMID)`, as `security find-identity -v -p codesigning` shows it |
| `APPLE_API_ISSUER` | the issuer ID above the list of keys |
| `APPLE_API_KEY` | the key's ID |
| `APPLE_API_KEY_P8` | the text of the `.p8` |

### 4. Windows (optional)

**Recommended: Azure Trusted Signing.** Microsoft now also calls it Artifact Signing.

| | Trusted Signing | OV certificate | EV certificate |
|---|---|---|---|
| Cost (from memory, please check) | about 10 USD a month | about 200 to 400 USD a year | about 300 to 600 USD a year |
| Where the key is | Microsoft's hardware, used through a login | a USB token or a paid cloud HSM | the same |
| Works in GitHub Actions | yes, with no stored password | only with the cloud HSM | only with the cloud HSM |
| SmartScreen | reputation belongs to the verified identity and carries over to each version | reputation starts at zero with each new certificate | the same: since 2024 EV no longer skips the warning |

No certificate removes the SmartScreen warning on the first day. All of them need some weeks of downloads. Trusted
Signing is the cheapest, has no key that can be stolen, and keeps its reputation when certificates are renewed.

1. Check that your country and kind of account can use it: for individuals it has been limited to a few countries. If it
   is not open to you, take an OV certificate with a cloud HSM and change `desktop/scripts/sign-windows.ps1`.
2. In Azure, create a Trusted Signing account, finish the identity validation, and create a certificate profile of the
   type Public Trust.
3. In Entra ID, register an application. Under federated credentials add GitHub Actions with the account
   that owns this repository, the repository `rushes` and the environment `desktop-signing`. No client secret is needed.
4. Give that application the role Trusted Signing Certificate Profile Signer on the account.
5. Choose the version of Microsoft's signing client, the package
   [Microsoft.Trusted.Signing.Client](https://www.nuget.org/packages/Microsoft.Trusted.Signing.Client) on NuGet.
   Download it and take its SHA-256. The workflow uses that file and no other.

| Secret | Content |
|---|---|
| `AZURE_TENANT_ID` | the directory (tenant) ID |
| `AZURE_CLIENT_ID` | the application (client) ID |
| `AZURE_SIGNING_ENDPOINT` | the account's address, for example `https://eus.codesigning.azure.net` |
| `AZURE_SIGNING_ACCOUNT` | the account's name |
| `AZURE_SIGNING_PROFILE` | the certificate profile's name |
| `AZURE_SIGNING_CLIENT_VERSION` | the version of the package from step 5 |
| `AZURE_SIGNING_CLIENT_SHA256` | its SHA-256 |

### 5. Try it, then release

1. Commit `desktop/Cargo.lock`. The Desktop CI run offers it as the file `desktop-cargo-lock`.
2. Run Desktop release by hand on a branch. It builds all four installers unsigned and publishes nothing.
   On each system, the installed engine must pass `rushes doctor`. If FFmpeg is too old, cannot draw captions
   or cannot encode H.264, follow the fix in the first start log and rerun the job.
3. Tag a release candidate. Its installers are attached, and no installed app is offered a pre-release.
4. From then on every release starts the workflow by itself. It offers the new version to 10 percent of the installed
   apps. Widen that with the workflow Desktop rollout: 50, then 100. **To call a version back, set it to 0.** That stops
   new updates to it; computers that already have it go back by themselves only if it does not start, so publish a fixed
   version as well.

**When a version becomes current.** PyPI and the version's GitHub page can be ready before the apps.
The website and installed apps both use `releases/latest/download/`. They stay on the previous version
while Linux and Windows are staged and the Mac finishes. The workflow checks the public links for all
the tagged files before it writes `latest.json`. The last step checks the release has all four installers,
the Mac update archive, the signed checksums and a reachable manifest before it moves Latest forward.
Reruns keep the rollout percentage, including 0.

If GitHub has no Mac available, [automatic retries](../.github/workflows/no-runner-retry.yml) run up to four times.
Retry failed jobs with `gh run rerun ID --failed` within 14 days, or start a fresh build with
`gh workflow run desktop-release.yml --ref vX.Y.Z`. If the Mac build cannot be fixed for this version,
the steward can [release without Mac](how-to/release-notes.md#desktop-downloads) with `without_mac=true`.
Mac users then keep their current app. Rerunning a version already marked Latest leaves its files alone.
