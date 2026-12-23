# 0025: On Windows one MSI, for one person, with windows of our own

## Status
Proposed.

## Date
2026-12-23

## Context
The first Windows builds were a setup program (NSIS). An MSI is what people and the tools of administrators expect. It has
to install without an administrator, replace the setup program's version without a second copy, look like Rushes, and work
with the keyboard, a screen reader, high contrast and any scaling.

Facts that decided it:

- Windows Installer compares [three numbers](https://learn.microsoft.com/windows/win32/msi/productversion) and no words.
  Tauri refuses `0.4.0-beta.1` for an MSI unless `bundle.windows.wix.version` gives a number.
- Tauri's own WiX template installs for all users. A package can be
  [for one person](https://learn.microsoft.com/windows/win32/msi/single-package-authoring) with `ALLUSERS=2` and
  `MSIINSTALLPERUSER=1`.
- The dialogs of Windows Installer have grey buttons that nothing can colour, pictures that are stretched at 150 %, and
  only fonts that are installed. An [embedded user interface](https://learn.microsoft.com/windows/win32/msi/using-an-embedded-ui)
  replaces them with a library in the package.
- The updater picks the installer by the file's content, so an app from the setup program can install an MSI.

## Decision
- **One MSI** from our own WiX template (`desktop/src-tauri/windows/`), built by the Tauri CLI. For one person only;
  `ALLUSERS=1` is refused.
- **Its windows are a Rust library** (`desktop/setup/`): real Windows controls with their texts, drawn by us with Direct2D
  from the brand's SVG and Inter. No picture files. When the library cannot open its window, Windows Installer shows its own.
- **The third number** is `patch * 1000` plus 0 to 299 for alphas, 300 for betas, 600 for release candidates, and 999 for
  the finished version. `scripts/app_version.py` writes it.

  | Version | Number |
  |---|---|
  | 0.4.0-beta.1 | 0.4.301 |
  | 0.4.0-beta.2 | 0.4.302 |
  | 0.4.0-rc.1 | 0.4.601 |
  | 0.4.0 | 0.4.999 |
  | 0.4.1-beta.1 | 0.4.1301 |
  | 0.4.1 | 0.4.1999 |

- **The setup program is replaced in the same transaction,** in its folder, so pinned icons and the start with Windows go
  on working, and a failure leaves it as it was. Only names it wrote are removed: the engine's models are in a folder below.
- **An update removes the old version last,** after the new one is complete. In the other order a failure has to bring the
  old one back, and Windows Installer cannot do that for a person who is no administrator: its list of products is in the
  computer's part of the registry. Seen on Windows Server 2025 in CI. The price: files that two versions share must be the
  same component in both, so `scripts/desktop_stage.py` lists the engine's files instead of Tauri, and an update cannot
  move to another folder.
- **Going back** replaces a newer version only with `RUSHES_GO_BACK=1`, which the window and the app set. The app does not
  go back to a version that came as a setup program.
- **Removing** never deletes projects. It offers to delete the engine, the models and the settings.

## Consequences
- Settings shows 0.4.301 as the version number.
- An error in the library stops an install, so it does little, and Desktop CI uses the real package on Windows.
- The upgrade code and the number scheme can never change, or two copies would be installed.
- Patch numbers end at 64 and pre-release numbers at 299.
- WebView2's small installer from Microsoft is in the package. Windows 10 without WebView2 needs the internet once.

## Alternatives
- WiX's own dialogs with our pictures: grey, blurred at 150 %, no Inter.
- A program around the MSI (WiX Burn): two files or an `.exe` again.
- MSIX: needs a certificate that Windows trusts.
