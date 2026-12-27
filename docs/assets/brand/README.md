# Rushes brand assets

The Rushes mark is the `r` of the wordmark: the same letter with the same lean, only scaled. The Rushes Cloud mark is
that `r` cut out of a cloud, so the hosted service can be told apart from Rushes OSS, the free, open source version. The
wordmark is custom lowercase lettering. Use these files as they are. After a change to `rushes-wordmark.svg`, run
`uv run python scripts/build_brand.py` to redraw every mark, icon and lockup from it; `tests/test_brand.py` fails when
one no longer matches.

## Files

| File | Use |
| --- | --- |
| `rushes-mark.svg`, `rushes-mark-white.svg` | The mark, black and white, on a 512 × 512 canvas that includes its clear space |
| `rushes-mark-16.svg` | The mark on a 16 px canvas with less clear space, for 16 px only |
| `rushes-cloud-mark.svg`, `rushes-cloud-mark-white.svg` | The Rushes Cloud mark: the same `r` cut out of a cloud, on a 512 × 512 canvas. Only for the hosted service |
| `rushes-cloud-mark-16.svg` | The Rushes Cloud mark with a larger cloud and `r`, for sizes below 32 px |
| `rushes-wordmark.svg` | The wordmark on its own |
| `rushes-lockup-horizontal.svg`, `rushes-lockup-horizontal-white.svg` | Mark and wordmark side by side (README header, docs) |
| `rushes-lockup-stacked.svg` | Mark above the wordmark |
| `favicon.svg` | Browser-tab icon: the 16 px mark, optically centred, black on light tab strips and white on dark ones |
| `favicon.ico`, `favicon-16.png`, `favicon-32.png` | Favicon fallbacks (the ICO holds 16, 32 and 48 px) |
| `apple-touch-icon-180.png`, `icon-512.png`, `icon-512-dark.png` | App and home-screen icons |
| `icon-mac.svg` | The app icon for a Mac: a rounded tile with room around it, because macOS draws the file as it is |
| `github-avatar-500.png` | Square avatar for the project's accounts |
| `og-image-1200x630.png` | Link preview image: the web studio mid-run. The player shows NASA GSFC/SVS globe B-roll (public domain) from the example edit; no person appears, per the media decision in `docs/assets/demo/MANIFEST.md`. |
| `social-preview.png` | 1280x640 GitHub social preview (same card as the og image, cropped and upscaled to GitHub's size). GitHub's API cannot set it: upload it by hand under Settings, General, Social preview. |

## Usage rules

- **Which mark.** The plain `r` stands for Rushes and for Rushes OSS, the open source project: the code, the command
  line, the studio, the docs and anything you run on your own computer. The cloud mark stands only for Rushes Cloud, the
  hosted service. Do not use the cloud mark for the project, and do not use the plain `r` for the hosted service.
- **Optical centre.** The `r` carries its weight up and to the left, so centred by its box it looks high and to the
  left in a tile. Where it sits alone in a tile, circle or square (app icons, favicons, the avatar, the apple-touch
  icon), centre the point 60 % of the way from the middle of its box to its centre of weight. On the 512 mark the box
  centre is (256, 256), the centre of weight (238.4, 217.2), and the point to centre is (245.4, 232.7).
  `scripts/build_brand.py` (`OPTICAL`) applies it to every icon and to the cloud mark. In lockups beside text, and on
  the `rushes-mark` canvases, the box centre stays.
- **Clear space.** Keep empty space around the mark of at least a quarter of its height on every side. The SVG
  canvases already include it, so do not crop them tighter or place other elements inside them.
- **Minimum size.** The full mark at 24 px or larger. At 16 px use `rushes-mark-16.svg`, never the full mark scaled
  down; do not use the mark below 16 px. The cloud mark at 32 px or larger, `rushes-cloud-mark-16.svg` below that,
  never below 16 px. The horizontal lockup at 120 px wide or larger.
- **Colour.** Black (`#000000`) or white (`#ffffff`) only, whichever contrasts with the background. In a UI that has
  its own text colour, the mark may take that colour (`currentColor`) as long as it stays a single solid colour.
- **Do not** rotate, skew, stretch, recolour with other colours or gradients, outline, or add shadows, glows or other
  effects. Do not rearrange the mark and wordmark or set the name in another typeface next to the mark.

## Identity tokens

Official Rushes material (docs, site, studio UI, graphics defaults, promo videos, thumbnails) uses only these. It
never carries a maintainer's or contributor's personal brand (their logo, intro sting, colours or fonts);
`scripts/scrub_check.sh` fails CI on known maintainer personal-brand assets.

| Token | Value | Use |
| --- | --- | --- |
| Ground | `#0b0b0c` | Backgrounds, video plates |
| Surface | `#141416` | Panels, cards |
| Line | `#2e2e33` | Borders, rules |
| Ink | `#ededef` | Text, the main button (emphasis by weight or underline, not hue) |
| Muted | `#8b8b95` | Secondary text |
| Graphics palette | `#ededef`, `#a9a9b2`, `#6b6b75` | Default stroke colours for motion graphics (`graphics/cinetic`) |
| Type | Inter; JetBrains Mono for code and figures | Both under the SIL Open Font License |

### The one accent: green

Rushes is black, white and neutral grey with one accent, green. Official material uses no other
hue: no gradients, colour fields or glows in other colours, in the program, on the site or in films.

| Token | Value | Meaning |
|---|---|---|
| Green | `#4dff4d` | You: what the person picked, did or changed (Undo, Keep, a dragged cut, Star) |
| Green on light | `#0a7a1f` | Lines, fills and words on a light ground, where `#4dff4d` is too pale to read |
| Paper | `#f4f4f2` | Light ground for config and code panels |

What Rushes built and keeps is white (solid, in the text colour); what it cut out is dim grey and hatched, struck
through, hollow or lower. Green is rare: one or two places in a frame, or it says nothing. It never means "done": that
is a tick in the text colour. The full grammar, with the measured contrast, is in `docs/design/DESIGN.md` 8.10. The
mark itself stays one solid black or white as described above: never green.

A profile's own `[brand]` and `[graphics.params] palette` replace these for a user's videos; that is their brand, not
Rushes'.

## Licence

These files are part of the Rushes documentation and are licensed under Apache-2.0, like the rest of the repository.
Apache-2.0 does not grant rights to the project's name or logo (section 6): use them to refer to Rushes, not to
suggest that a fork, product or service is Rushes or is endorsed by it.
