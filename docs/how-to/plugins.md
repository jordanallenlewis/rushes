# Choose and test a plugin

**Set up everything suggested** includes compatible plugins for new projects. The first page and
**Extras** show the selection and download size. Untick any plugin to leave it out. Rushes checks the
system, processor, graphics requirements, free space and licence. All three current plugins can use
the processor alone. Offline, you can keep installed plugins and edit with the built-in tools.

If you already use BiRefNet to cut out the speaker, [Best edge](gui.md#cutout-edge) uses the same
model and needs no extra plugin.

Only plugins that pass their installation test are available for suggestions when you start a project.
A failed download leaves the first edit available. Retry in **Settings → Plugins**. Existing projects keep
their choices, and installing a plugin never approves a scene.

Watch the three silent examples in **Extras** or [Settings → Plugins](gui.md#choose-plugins).
Each starts with a still and plays while in view. **Pause examples** stops all three. With reduced motion,
choose **Play examples** to start them. In **Extras**, tick the plugins you want and choose **Install and continue**.
**Change** opens the installation details.

**Install** verifies the files and draws a small example. For a [graphics profile](graphics.md), allow only the
plugins you want that taste to use. This example uses a managed copy of Cinetic for a title.

```toml
[plugins]
allow = ["graphics/cinetic"]

[graphics]
enabled = true
engine = "graphics/cinetic"
title_card = { template = "title-card/waves", title = "Find your rhythm", hold = 5.0 }
```

To roll the final word as in the example, add this entry to the `graphics` list in the project's
`edits.json` for that opening title. The words cycle back to “rhythm”. Leave it out to keep the same title.

```json
{"kind":"title-card","t":0,"params":{"next_word":"voice","last_word":"flow"}}
```

For timed words, use `graphics/hyperframes` in both places, omit the title and set `phrase_cards = true`
under `[graphics]`. Existing personal installations can stay in place. The studio keeps its verified copies
separate. All three plugins work on the processor with no per-render fee. No model is needed.

## Choose what helps on one part

Ask for a scene in the brief, then make a storyboard. These templates fill the frame for the chosen moment.
Rushes draws the scene for your project and keeps the recording’s sound.

- **Cinetic** frames your opening title with waves of light (`title-card/waves`).
  Try *Title card “Find your rhythm” with waves.*
- **HyperFrames** reveals up to five spoken words over a moonlit fjord (`phrase-card/night`).
  On the sample take, try *Show “Long silences” as I say it over a night landscape.*
- **Bloodshot** draws rings and satellites around a planet (`orbit/clean`).
  Try *Add a 3D orbit.* Rushes prefers a part about planets, moons or satellites.

For a simpler title or phrase, leave out the waves or landscape. Bloodshot can also
[show how three layers fit together](#show-three-layers-in-3d).
For plugins selected in Setup, a direct request can bring up a suggestion even with automatic graphics off. Unticking a plugin also
leaves it out of storyboard suggestions when automatic graphics are on.
Rushes looks for a requested title or the actual words and their timing. An instruction spoken in the
recording cannot authorize an effect. Simple cuts, missing words, an unsuitable picture or a plugin
that cannot run here can leave a part without a suggestion.

1. Select the part. Read why the plugin could help and compare **Example** with the recording.
   **Install here** shows the download size and runs the same installer as Settings. You still choose what to use.
2. Choose **Use Cinetic**, **Use HyperFrames** or **Use Bloodshot** to preview your scene. If you want the edit to
   continue when the plugin cannot draw, select **Keep the recording if drawing fails** before choosing it.
   Otherwise Rushes stops so you can retry or choose the recording. **Allow in this taste** is a separate
   choice for your own editable copy. It saves the plugin ID in the profile for other videos using that taste.
3. Choose **Keep the recording** to decline. Under **Don’t suggest … again**, **Just this scene** hides this
   suggestion on one part, **For this video** hides the plugin throughout the project, and **Always** remembers
   your preference on this computer. Undo the choice on the storyboard or reset suggestions in **Settings → Plugins**.
4. Approve the storyboard. Rushes saves the chosen version, verified files, template, words, timing and
   fallback in `storyboard.json`. Changing a choice reopens the affected part. A saved edit keeps its choice
   when a plugin is removed.

The [terminal uses the same choices](../reference/storyboard-changes.md#choose-a-plugin-for-a-part).
To see the result, open **Review** and look for **Plugins in the finished video**. The report shows the
suggestion, what ran, its licence and why anything changed. Rushes compares the drawing with the finished
picture at the expected time and position. **Could not tell** means the comparison was inconclusive.

For an audit, follow the approved part through `work/pins/graphics.json`, the renderer receipt in
`work/graphics.json` and the result in `work/followed/graphics.json`. The compositor records the overlay it
read. See `info.storyboard_match.plugins` in `out/qa.json` and `plugin_choices` in `out/features.json`.
Missing evidence or a substituted clip fails the check. A cached drawing also needs matching files.

## Show three layers in 3D

Try *Show how the three layers of the filter fit together in 3D* in the brief.
If you chose Bloodshot in Setup, a direct request for 3D can offer one scene even with automatic graphics
off. Older projects keep their existing 3D suggestions. Choosing a scene leaves the taste unchanged. A request for simple cuts or a skipped graphics step rules out the suggestion.
Rushes looks for a part that mentions the filter or its layers. For a general request like *Add a 3D animation*,
it offers the example on one free part. Existing pictures, opening titles and words timed to speech take priority.

Bloodshot draws three coloured layers. The example uses layers 1, 2 and 3 from front to back.
Layer 1 uses the accent colour, layer 2 the light colour and layer 3 the background colour.
To change their order, add *Layer order 3, 1, 2* to the brief. Rushes skips a request for a different
number of layers or an order it cannot read. Check that the example explains your subject before choosing it.

Choose **Use Bloodshot** to preview your colours. The recording and fonts stay with Rushes.
You can **Keep the recording** or use **Add a picture** when you have your own diagram.
The same three choices under **Don’t suggest Bloodshot again** apply here. Approval saves the version,
layer order, spacing and colours. In the finished video, **Used** shows the version that drew the scene.

## Check for updates

Open **Settings → Updates** on the computer that runs Rushes. The page shows Rushes itself, your installed
plugins, local models and supporting programs. Expand **Full versions** to compare long model numbers.
**Check for updates** checks now. If automatic checks are on, the studio checks the [signed list](../reference/updates.md) when it
first has a free moment and every 24 hours while open. A failed automatic check waits a day too.

Setup suggests **Check for updates automatically** and keeps any choice you made in the desktop installer.
Change it later with **Look for updates automatically** in Settings. Checks wait while offline or on a
metered connection. You choose when to install each update. You can still see the last verified list and its date.
Rushes compares versions on this computer. Opening a project sends nothing about its contents.

- Choose **Update** for one item. **Update all** covers the eligible plugins, models and programs listed here.
  Rushes itself has its own [installation and restart](../desktop.md#updates).
- **Later** skips this offer in the notice and in **Update all**. **Keep this version** lasts until you
  choose **Show updates**. Personal copies, changed terms and unverified programs have separate instructions.
- Rushes checks each download and tries a small example before it switches. If any example fails,
  your previous versions stay in use. After a successful change, **Undo update** can restore a previous
  version that still passes its checks and has not been withdrawn.
- Approval keeps the versions for that video. In Review, **Used** shows the plugin and version that made
  the picture. If that version is missing or withdrawn, follow the choice saved for that part.
  An update never rewrites the approval.

At the command line, `rushes updates list` reads the saved list offline. `rushes updates check` asks for a
fresh one. Use the ID from the list, for example `rushes updates update graphics/bloodshot --yes`,
`rushes updates update all --yes` or `rushes updates undo graphics/bloodshot --yes`.
Add `--offline` to an update to use complete cached downloads only.

## What was tested

All three plugins need FFmpeg and ffprobe. The two text plugins use the Inter fonts supplied with Rushes.
The [registry](../../components/registry.yaml) lists the reviewed versions and terms.

- **Cinetic Studio 3.0.0** has separate Python packages for
  [Linux x64](../../src/rushes/data/cinetic-requirements.txt),
  [Windows x64](../../src/rushes/data/cinetic-win-x64-requirements.txt) and
  [Apple silicon](../../src/rushes/data/cinetic-darwin-arm64-requirements.txt) (macOS 11 or newer).
  The Windows and Mac packages need standard 64-bit CPython 3.11 through 3.15.
  Windows also needs the Microsoft Visual C++ runtime for x64.
  Rushes checks the two MIT scripts and installs Skia, HarfBuzz and pybind11 privately. It shares NumPy and OpenCV.
- **HyperFrames 0.10.63** uses the [npm lock](../../src/rushes/data/node/hyperframes/package-lock.json),
  Chrome Headless Shell 158.0.8127.107 and a private Node 22.23.5 on Windows x64 and Apple silicon
  (macOS 13 or newer). Rushes checks the browser ZIP and its extracted files for this processor.
  Linux x64 can also use an existing Node 22.19 or newer and needs NSS and NSPR.
- **Bloodshot 0.1.0** draws three layers and an orbit on the processor with NumPy and OpenCV.
  The [reviewed Linux x64 film](../reference/bloodshot.md#reproduce-the-linux-release) needs glibc 2.27 or newer.
  The Windows x64 package passed the [picture comparison](../reference/bloodshot.md#check-both-scenes-on-each-system)
  on a Windows 11 PC. The Mac package needs Apple silicon and macOS 13 or newer.
  It still needs a test on a hosted Mac.
  There’s no package for Linux or Windows on ARM, or for Intel Macs.

The macOS versions above apply to the plugins. The [desktop app](../desktop.md) needs macOS 15 or newer.
The Windows and Mac text plugins still need the [hosted comparison](#repeat-the-checks).
These download sizes use the desktop app's Python 3.13 and empty caches.

| System | Cinetic wheels | HyperFrames including Chrome and Node | HyperFrames with private Node already verified |
| --- | ---: | ---: | ---: |
| Windows x64 | 13,057,338 bytes | 199,565,356 bytes | 163,935,010 bytes |
| Mac with Apple silicon | 16,664,556 bytes | 165,309,753 bytes | 139,389,913 bytes |

Settings and Setup round up to whole MB. Cinetic also downloads two small scripts and their licence.
Its [package sizes](../../src/rushes/cinetic_wheels.py) vary with Python. The
[HyperFrames sizes](../../src/rushes/tools.py) count the browser ZIP, locked npm packages and any missing
private Node distribution. A package cache can reduce the transfer. After installation, Settings measures the
private files on disk. Removing HyperFrames leaves the shared Node installation in place.

The following installation tests ran on Ubuntu 24.04 x64, Python 3.12.3, FFmpeg 6.1.1 and an existing Node 22.24.0,
with three logical CPUs available to the test. Each plugin drew 75 silent ProRes 4444 frames with transparency at 30 fps.

| Plugin | Overlay in pixels | Private files | Sample time | Peak RSS |
| --- | --- | --- | --- | --- |
| Cinetic | 400 × 144 | 58.6 MB | 1.60 s | 129 MiB |
| HyperFrames | 448 × 80 | 428.2 MB | 5.97 s | 160 MiB |
| Bloodshot | 260 × 260 | 0.7 MB | 7.94 s | 130 MiB |

Private file sizes come from `rushes plugins list --json` after clean installs and exclude shared programs and
package caches. Linux keeps its original download estimates. Sample time includes startup, drawing and checking
the result with `rushes.plugin_render.sample`. Peak RSS is the largest individual process reported by GNU time
(`%M`), so a whole job can use more memory. These measurements cannot predict how long another scene will take.
Windows, macOS, other architectures and graphics cards were outside this test.

## Repeat the checks

The [Windows workflow](../../.github/workflows/windows.yml) uses the studio installer on Linux x64,
Windows x64 and Apple silicon. The Windows and Mac runners start with empty plugin folders whose names
include spaces and accents. The [comparison](../../tests/test_text_plugin_systems.py) checks all 75 frames
of each installer clip and all 300 frames of the five-second waves and night scenes at 320 × 180.
Linux draws the references from the reviewed project templates with the same word timings on all three systems.
The compressed previews in Settings have their own loop timing.

Each frame must reach the graphics similarity threshold of 0.98 SSIM and meet the
[Bloodshot limits](../reference/bloodshot.md#check-both-scenes-on-each-system) on mean absolute error.
These are 0.001 for each linear colour channel and 0.0001 for transparency. The log records the worst frames.
The runners check the installer clips again after a locally signed test update and after undoing it.
These checks use a temporary test key and publish nothing.

In a source checkout with the development environment active, install the text plugins in the studio or use the
[terminal commands](graphics.md#1-install-the-renderer-once). For Bloodshot, follow the
[film checks](../reference/bloodshot.md#reproduce-the-linux-release) and keep `RUSHES_TEST_BLOODSHOT` set to
the reviewed archive. The tests skip missing text plugins or a missing archive.

```bash
rushes plugins list
python -m pytest -q -rs tests/test_managed_graphics.py tests/test_plugin_samples.py
```

The tests check the actual word arrivals, clip dimensions, frame counts, alpha edges, overlay registration and
the hashes of the offline examples. Four edits take the CC0 recording through sketch, choices, approval,
render and the finished picture check. Two use both text plugins, first with the plain cards and then with
waves and a night landscape. Two install Bloodshot offline to draw layers and an orbit. Each edit runs again
to check that Rushes reuses the clips.
To make new examples for release, follow the
[recipe and rights record](../../src/rushes/data/plugin-samples/MANIFEST.md) and review the resulting loops.
