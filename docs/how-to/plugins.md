# Choose and test a plugin

Open [Settings → Plugins](gui.md#choose-plugins) to compare a title or a spoken phrase with the original shot.
Choose **Cinetic** when bringing in the words of a title helps introduce the subject. Choose **HyperFrames**
when the viewer needs to follow words in time with the speaker. Keep the recording if it already explains the point.

**Install** verifies the files and draws a small example. For a [graphics profile](graphics.md), allow only the
plugins you want that taste to use. This example uses a managed copy of Cinetic for a title.

```toml
[plugins]
allow = ["graphics/cinetic"]

[graphics]
enabled = true
engine = "graphics/cinetic"
title_card = { template = "title-card/clean", title = "Find your rhythm", hold = 2.5 }
```

For timed words, use `graphics/hyperframes` in both places, omit the title and set `phrase_cards = true`
under `[graphics]`. Existing personal installations can stay in place. The studio keeps its verified copies
separate. Both plugins run on the processor with no per-render fee. No model is needed.

## Choose what helps on one part

Turn on graphics for your taste and tell Rushes what the viewer needs. For example, ask for a title card
called “Find your rhythm” and add *Show “Long silences” as I say it* to the brief for the sample take. Make a storyboard.
Rushes looks for a requested title or the actual words and their timing. An instruction spoken in the
recording cannot authorize an effect. Simple cuts, missing words, an unsuitable picture or a plugin
that cannot run here can leave a part without a suggestion.

1. Select the part. Read why the plugin could help and compare **Example** with the recording.
   **Install here** shows the download size and runs the same installer as Settings. You still choose what to use.
2. Choose **Use Cinetic** or **Use HyperFrames** to see a still with your own words. If you want the edit to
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

## What was tested

The managed builds have been checked on Linux x64. Both need FFmpeg, ffprobe and Rushes' bundled Inter fonts.
The [registry](../../components/registry.yaml) lists the reviewed versions and terms.

- **Cinetic Studio 3.0.0** uses the two pinned MIT scripts and the [locked wheels](../../src/rushes/data/cinetic-requirements.txt)
  for Skia, HarfBuzz and pybind11. It shares NumPy with Rushes.
- **HyperFrames 0.10.63** uses the [npm lock](../../src/rushes/data/node/hyperframes/package-lock.json),
  Chrome Headless Shell 158.0.8127.107 and Node 22.19 or newer. Rushes can install private Node 22.23.5.
  The browser needs its Linux runtime libraries, including NSS and NSPR.

These are individual observations on Ubuntu 24.04 x64, Python 3.12.3, FFmpeg 6.1.1 and an existing Node 22.24.0,
with three logical CPUs available to the test. Each plugin drew 75 silent ProRes 4444 frames with transparency at 30 fps.

| Plugin | Overlay in pixels | Private files | Sample time | Peak RSS |
| --- | --- | --- | --- | --- |
| Cinetic | 400 × 144 | 58.6 MB | 1.60 s | 129 MiB |
| HyperFrames | 448 × 80 | 428.2 MB | 5.97 s | 160 MiB |

Private file sizes come from `rushes plugins list --json` after clean installs and exclude shared programs and
package caches. Download sizes in the studio remain estimates. Sample time includes startup, drawing and checking
the result with `rushes.plugin_render.sample`. Peak RSS is the largest individual process reported by GNU time
(`%M`), so a whole job can use more memory. These measurements cannot predict how long another scene will take.
Windows, macOS, other architectures and graphics cards were outside this test.

## Repeat the checks

In a source checkout with the development environment active, install both plugins in the studio or use the
[terminal commands](graphics.md#1-install-the-renderer-once). Check that both are ready before running these tests.
The stage tests skip when either verified install is missing.

```bash
rushes plugins list
python -m pytest -q -rs tests/test_managed_graphics.py tests/test_plugin_samples.py
```

The tests check the actual word arrivals, clip dimensions, frame counts, alpha edges, overlay registration and
the hashes of the offline examples. A second test takes the CC0 recording through sketch, choices, approval,
render and the finished picture check with both plugins. It repeats the run and checks that the clips were reused.
To make new examples for release, follow the
[recipe and rights record](../../src/rushes/data/plugin-samples/MANIFEST.md) and review the resulting loops.
