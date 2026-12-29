# Write a graphics card template

Goal: a card style of your own. In this page you copy the built-in `lower-third/clean`, change its colours, its title
size and one parameter, make the template lint pass, and point a taste at it.

Cards (lower thirds, link cards, stat cards and the rest) are small HTML folders. The graphics stage renders them
frame by frame ([stages/graphics.md](../stages/graphics.md)). Your own styles live in a folder that your brand file names
with `templates_dir`. To add a style to Rushes itself, use `src/rushes/data/templates/` in a checkout instead
([CONTRIBUTING.md](../../CONTRIBUTING.md) sets one up). This page uses a checkout, because the lint runs from there.

## 1. Copy a built-in template

Templates are `<kind>/<style>` folders. The kind is the card (`lower-third`, `link-card`, `chapter-card`,
`end-card`, `title-card`, `stat-card`, `subscribe`, `phrase-card`, `quote-card`). The style is your name for the
look. `_runtime` holds the motion script every template shares; do not copy it.

```bash
cp -r src/rushes/data/templates/lower-third/clean src/rushes/data/templates/lower-third/mine
```

```text
src/rushes/data/templates/lower-third/mine/
  index.html    the card: HTML and CSS, at the box's pixel size
  params.json   its parameters, box, placement, hold, colours and motion
```

To keep the style out of the checkout, put the same `lower-third/mine` folder in a folder of your own and name that one in
the brand file. Rushes looks there first, then at the built-in templates:

```toml
# brand.toml (the profile says brand = "brand.toml")
[brand]
templates_dir = "templates"     # holds lower-third/mine/; relative to this file
```

When it renders, the engine adds three files next to `index.html`: `fonts.css` (the brand font or the bundled Inter,
as `var(--font)`), `vars.js` (the parameters, colours and scale) and `rushes-motion.js` (the motion runtime).

## 2. What `params.json` holds

| Field | What it sets |
|---|---|
| `name`, `kind` | `"lower-third/mine"` and `"lower-third"`: the folder's own name. |
| `params` | The text parameters (`title`, `subtitle`), each with `type`, a neutral `default`, a `maxLength` and a `description`. A longer text is shortened with an ellipsis. |
| `box` | `w` and `h`: the card's size as a share of a 16:9 frame (`0.36` x `0.19`). |
| `anchors` | The corners to try, best first (`bottom-left`, `bottom-right`, `top-left`, `top-right`; `center` for a full-frame card). The stage takes the first one that is clear of the face, other overlays and the caption band. |
| `hold` | `min` and `max` seconds the card may stay; `graphics.hold` is clamped to them. |
| `colors` | `text`, `surface` and `accent` as `#rrggbb` or `#rrggbbaa`. The page reads them as `var(--text)`, `var(--surface)`, `var(--accent)`; the brand's `card_color` and `accent_color` replace them when the text still reads. |
| `motion` | `arrive` (`ease`, `from`, `overlap_frames`, `delay`), `exit` (`ease`, `duration` in seconds), `weights` (`heavy`, `normal`, `light`: `travel` as a share of the frame height and `duration` in seconds) and `blur` (peak px for `text` and `surface`). |

## 3. What the HTML marks

The motion runtime finds the parts by their attributes, so the HTML only lays the card out:

- `data-composition-id="main"` on the root, with `data-width` and `data-height`, the box at 1920x1080.
- `data-var="title"`: filled with that parameter's text.
- `data-part="heavy"`, `"normal"` or `"light"`: arrives by that weight's travel and duration. Give the surface and
  the main line `heavy` and the second line `normal`.
- `data-surface`: marks a surface (its blur peaks at `blur.surface`, not `blur.text`).
- `data-exit`: one wrapper around everything. The parts leave together through it.

Sizes are `calc(<px at 1080 lines> * var(--s))`, so the card scales with the output. Fonts come from `var(--font)`.

## 4. Make the changes

In `params.json`, rename it and change the colours and one parameter:

```json
"name": "lower-third/mine",
"colors": { "text": "#ffffff", "surface": "#0b3d5ce6", "accent": "#ffb000" },
```

and give the title a shorter limit, `"maxLength": 40`. In `index.html`, make the title larger:

```css
.title { font-weight: 700; font-size: calc(52px * var(--s)); line-height: 1.15; letter-spacing: -0.01em; }
```

Keep the smallest text at 30 px or more at 1080 lines (the subtitle's `30px`). qa's `overlay_text_size` gate
(`qa.min_text_px`) fails a smaller one; the lint does not check it.

## 5. Run the lint

```bash
uv run python -c "from pathlib import Path; from rushes.templates.lint import lint_template; print(lint_template(Path('src/rushes/data/templates/lower-third/mine')))"
```

It prints `[]` for a clean template, and a list of messages otherwise. The stage lints every template it uses and
fails on any message. The built-in templates are linted by `tests/test_graphics.py`, which covers every
`<kind>/<style>` folder, so `uv run pytest -q tests/test_graphics.py -k lint` checks yours too.

The three most common messages, and their fixes:

**A network URL.** Loading the font from a web address:

```html
<link rel="stylesheet" href="https://fonts.example.org/inter.css">
```

```text
index.html: remote URL https://fonts.example.org/inter.css (templates never load from the network; bundle the file or use the brand folder)
index.html: must include fonts.css (written by the engine)
```

Put `<link rel="stylesheet" href="fonts.css">` back and use `font-family: var(--font)`. The brand's font reaches the
card through `brand_values.font` and `font_dir`.

**Linear easing.** `"arrive": { "ease": "linear" }`:

```text
params.json: motion.arrive.ease 'linear': arrivals use power4.out (or expo.out); never linear or .inOut
```

Arrivals use `power4.out` (or `expo.out`); exits use `power4.in`.

**Low text contrast.** A light surface under white text, `"surface": "#d0d4d9e6"`:

```text
params.json: text contrast 1.43 against the surface is under 4.5
```

Darken the surface or change `colors.text` until the contrast is at least 4.5:1. The lint measures the surface over
both black and white, because a translucent surface shows the picture through it.

Run the lint again until it prints `[]`.

<a id="6-point-a-profile-at-it"></a>

## 6. Point a taste at it

For one card, name the template where the card is configured:

```toml
[graphics]
enabled = true
lower_third = { template = "lower-third/mine", title = "Your name", subtitle = "Your role" }
```

`graphics.callouts`, `graphics.quotes`, `graphics.title_card` and `graphics.end_card` take a `template` the same way.

`graphics.style = "mine"` switches every card the stage picks by rule (link, chapter, stat, quote, phrase cards and
the edits file's `overlays`) to `<kind>/mine`. Use it only when you have a `mine` folder for each of those kinds the
video uses; a missing one stops the run with `no graphics template 'chapter-card/mine'`. The lower third always
follows its own `template`.

Rendering a card needs HyperFrames (`rushes tools install hyperframes`, Node 22.19 or newer); the lint does not.

Reference: the motion and size rules in [stages/graphics.md](../stages/graphics.md#templates), the lint in
`src/rushes/templates/lint.py`, and [graphics.md](graphics.md) for the cards themselves.
