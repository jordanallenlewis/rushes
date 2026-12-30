# Plugin examples

The original motion, graphics and six preview files are dedicated to the public domain under CC0-1.0.
Each five-second WebM plays 300 silent frames at 960 × 540 and 60 fps. The studio shows its WebP still first.

| Files | Scene | Still frame |
| --- | --- | --- |
| `cinetic.webm`, `cinetic.webp` | Cinetic Studio 3.0.0 rolls the last word of a title between two waves of light. | 17 |
| `hyperframes.webm`, `hyperframes.webp` | HyperFrames 0.10.63 reveals five words over a moonlit fjord. | 279 |
| `bloodshot.webm`, `bloodshot.webp` | Bloodshot 0.1.0 traces a planet, rings and satellites in 3D. | 0 |

The text uses the [bundled Inter typeface](../fonts/README.md) under the SIL Open Font License.
The renderers retain their [own licences](../../../../docs/components/motion.md).
A project renders the [chosen scene](../../../../docs/how-to/plugins.md#choose-what-helps-on-one-part)
with its own timing and text. Installation uses a separate, smaller test drawing.

To reproduce the studio files, put the reviewed 1920 × 1080 MP4 and WebP masters in
`.look/site-plugins` and their source manifest in `.look/site-scenes/manifest.json`.
Run `python scripts/plugin_samples.py` with FFmpeg, libvpx-vp9 and libwebp in the development environment.
The [release record](manifest.json) identifies the renderers, source revisions, project templates,
master hashes and six studio file hashes.
