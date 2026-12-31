# Rushes brand assets

The Rushes mark is the `r` of the wordmark, the same letter with the same lean, only scaled. The wordmark is custom
lowercase lettering. Use these files as they are. After a change to `rushes-wordmark.svg`, run
`uv run python scripts/build_brand.py` to redraw every mark, icon and the studio's wordmark from it.
`tests/test_brand.py` fails when one no longer matches.

## Files

| File | Use |
| --- | --- |
| `rushes-mark.svg`, `rushes-mark-white.svg` | The mark, black and white, on a 512 × 512 canvas that includes its clear space |
| `rushes-mark-16.svg` | The mark on a 16 px canvas with less clear space, for 16 px only |
| `rushes-wordmark.svg`, `rushes-wordmark-white.svg` | The wordmark, black and white (README header, docs, site, studio) |
| `rushes-wordmark-strands.webp` | The wordmark drawn in strands of light, transparent, for dark backgrounds only (README header). On light backgrounds use `rushes-wordmark.svg` |
| `rushes-ring.svg`, `rushes-ring-white.svg`, `rushes-ring-strands.webp` | **The icon of Rushes:** the `r` with its ring, in black, in white, and in strands of light for dark backgrounds |
| `rushes-ring-small.svg` | The same with a stronger ring, for 48 px and smaller |
| `rushes-cloud-mark.svg`, `rushes-cloud-mark-white.svg` | **The icon of Rushes Cloud:** the `r` without its ring, cut out of a cloud |
| `rushes-wordmark-ring.svg`, `rushes-wordmark-ring-white.svg`, `rushes-wordmark-ring-strands.webp` | The wordmark with the ring around its `r`, in black, white and strands of light (dark backgrounds only). For large places: a film's opening, a banner, a title picture. At 200 px wide or larger; below that use the wordmark |
| `favicon.svg` | Browser-tab icon: the ringed `r`, black on light tab strips and white on dark ones |
| `favicon.ico`, `favicon-16.png`, `favicon-32.png` | Favicon fallbacks (the ICO holds 16, 32 and 48 px) |
| `apple-touch-icon-180.png`, `icon-512.png`, `icon-512-dark.png` | App and home-screen icons, with the ringed `r` |
| `cloud-favicon.svg`, `cloud-favicon-32.png`, `cloud-apple-touch-icon-180.png`, `cloud-icon-512-dark.png` | The same icons for Rushes Cloud |
| `icon-mac.svg` | The app icon for a Mac: a rounded tile with room around it, because macOS draws the file as it is |
| `github-avatar-500.png` | Square avatar for the project's accounts |
| `og-image-1200x630.png` | Link preview image: the `r` with its ring above a black hole, what Rushes is, and the name. The same picture as on rushes.cloud, drawn in code |
| `social-preview.png` | 1280x640 GitHub social preview (same picture as the og image, cropped to GitHub's size). GitHub's API cannot set it: upload it by hand under Settings, General, Social preview. |

## Usage rules

- **Which icon.** The open source version, on a computer, has the `r` with its ring. Rushes Cloud has the plain `r` in the
  cloud, never the ring. The plain `r` alone is the project's mark, for example as the avatar of its accounts.
- **The mark or the name, never both.** The mark is the `r` of the name, so side by side they read as "r rushes". Use the
  wordmark where there is room for it, and the mark alone in small square places (tab, app icon, avatar, a narrow sidebar).
- **Optical centre.** The plain `r` carries its weight up and to the left, so centred by its box it looks high and to the
  left in a tile. Where it sits alone in a tile, circle or square (the avatar), centre the point 60 % of the way from the
  middle of its box to its centre of weight. On the 512 mark the box centre is (256, 256), the centre of weight
  (238.4, 217.2), and the point to centre is (245.4, 232.7). The ringed `r` and the cloud are centred by their box.
- **Clear space.** Keep empty space around the mark of at least a quarter of its height on every side. The SVG
  canvases already include it, so do not crop them tighter or place other elements inside them.
- **Minimum size.** The full mark at 24 px or larger. At 16 px use `rushes-mark-16.svg`, never the full mark scaled
  down. Do not use the mark below 16 px. The wordmark at 64 px wide or larger.
- **Colour.** Keep the logo white on dark backgrounds and dark ink on light backgrounds. Use one solid colour.
- **Do not** rotate, skew, stretch, recolour with other colours or gradients, outline, or add shadows, glows or other
  effects. The official strand and ring files above are the only exception. Do not set the name as a logo in another
  typeface.

## Identity tokens

Official Rushes material (docs, site, studio UI, graphics defaults, promo videos, thumbnails) uses only these. It
never carries a maintainer's or contributor's personal brand (their logo, intro sting, colours or fonts);
`scripts/scrub_check.sh` fails CI on known maintainer personal-brand assets.

| Token | Value | Use |
| --- | --- | --- |
| Ground | `#0b0b0c` | Backgrounds, video plates |
| Surface | `#141416` | Panels, cards |
| Paper | `#f4f4f2` | Light ground for config and code panels |
| Line | `#2e2e33` | Borders, rules |
| Ink | `#ededef` | Text, the main button (emphasis by weight or underline, not hue) |
| Muted | `#8b8b95` | Secondary text |
| Graphics palette | `#ededef`, `#a9a9b2`, `#6b6b75` | Default stroke colours for motion graphics (`graphics/cinetic`) |
| Type | Inter; JetBrains Mono for code and figures | Both under the SIL Open Font License |

### Gold and soft blue

Gold leads. It draws the eye to the playhead or shows where to go. Soft blue comes second.
It marks the person's own choices, edits and keyboard focus. Keep both small. Never tint a surface.
Backgrounds, panels, text and primary buttons stay black, white or grey.

| Accent | On dark | On light | Use |
|---|---|---|---|
| Gold | `#ffc300` | `#a07a00` | Playhead, last arrow on the Mac disk image |
| Soft blue | `#6cc5ff` | `#0066a8` | Focus ring, selected clip, dragged cut and its time label |

Done is a tick in the text colour. Red marks failure or deletion. See `docs/design/DESIGN.md` 8.10
for contrast measurements. A video's colours come from its profile, including `[brand]` and
`[graphics.params] palette`.

## Licence

These files are part of the Rushes documentation and are licensed under Apache-2.0, like the rest of the repository.
Apache-2.0 does not grant rights to the project's name or logo (section 6): use them to refer to Rushes, not to
suggest that a fork, product or service is Rushes or is endorsed by it.
