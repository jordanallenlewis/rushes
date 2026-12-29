# Plugin examples

These eight files are dedicated to the public domain under CC0-1.0. Each still shows the same
moment at 1.8 seconds. The 2.5-second loops share the same moving landscape and speech.

| Files | Picture |
| --- | --- |
| `before.webm`, `before.webp` | The original sun and hills drawn in `scripts/plugin_samples.py`. |
| `cinetic.webm`, `cinetic.webp` | Cinetic Studio 3.0.0 brings in the title “Find your rhythm” and underlines it. |
| `hyperframes.webm`, `hyperframes.webp` | HyperFrames 0.10.63 brings in “So the pacing stays natural” in time with the speaker. |
| `bloodshot.webm`, `bloodshot.webp` | Bloodshot 0.1.0 separates three rings drawn by [the Rushes film](../../../../scripts/bloodshot/layers.c) on the processor. |

The WebM files use 32.9 to 35.4 seconds of the CC0 [sample take](../../../../examples/sample-take/MANIFEST.md).
The sample uses a synthetic stock voice. Its transcript supplies the word times. There is no music.
The cards use the Inter typeface supplied with Rushes under the SIL Open Font License.

To make these files again, install all three plugins in Rushes and run `python scripts/plugin_samples.py` in the source tree.
Rushes draws each overlay through the same plugin test it runs after installation.
FFmpeg places the overlay on the landscape and adds the sample audio.
[The release record](manifest.json) gives the requests, versions, source revisions and SHA-256 hashes of
the original take, templates, returned clips and all eight published files.
