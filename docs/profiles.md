# Profiles

A profile is one human-editable TOML file per video type. It holds everything that makes that kind of video look and
feel right: which stages run, how aggressive the cut is, caption style, sound targets, the look, thumbnails, shorts,
packaging and publishing defaults. Creators iterate on one file per format; agents tune a format by editing that file,
never code.

## Layering

```text
built-in base.toml
  <- extends chain (e.g. vlog extends talking-head)
    <- your profile
      <- --hardware preset (cpu, nvidia, amd, intel, apple)
        <- --set key=value overrides (one run only)
brand.toml fills [brand_values]: fonts, colours, logo, links, credits (shared by all of a creator's profiles)
platforms = ["youtube", "shorts"] loads platform specs used by QA, captions safe zones and packaging
```

Only write what differs. `rushes profile explain <name>` prints every effective value and the file it came from.

Prefix an inheritance target with `builtin:` when it must resolve to the profile shipped with Rushes, regardless of
same-named files earlier on the search path. For example, `extends = "builtin:talking-head"` always inherits the
built-in talking-head profile. First-run profile drafts use this qualified form so their minimized settings remain
stable when a project has its own `profiles/talking-head.toml`.

## Built-in profiles

| Profile | Best starting point for |
|---|---|
| `talking-head` | one speaker on camera with tight pacing |
| `screen-tutorial` | a screen recording with narration and an optional camera overlay |
| `vlog` | handheld footage with looser pacing |
| `short-vertical` | vertical short-form video with highlighted captions |
| `podcast-2cam` | a two-camera conversation |
| `gameplay` | commentary over game capture |
| `news-explainer` | a narrated news or analysis explainer led by designed visuals |
| `voiceover-essay` | a narrated essay led by illustrative footage and chapters |

## Where profiles live

First match wins: `--profile-path DIR`, `$RUSHES_PROFILE_PATH` (path-separated list), `./profiles`,
`~/.config/rushes/profiles`, then the built-ins. A private profile may extend a built-in of the same name
(`talking-head.toml` with `extends = "talking-head"`): Rushes skips the file's own folder when resolving it.

## The iteration loop

```bash
rushes run ./take --profile my-show            # first run
# review out/master.mp4, out/qa.json, work/transcript.txt
$EDITOR profiles/my-show.toml                  # e.g. [cut] max_pause = 0.6
rushes run ./take --profile my-show            # only affected stages re-run
```

Add a line to `changelog = [...]` in the profile for each change so the format's evolution stays readable.

## Validation

`rushes profile validate <name>` checks types, ranges, enums and unknown keys against the schema
(`src/rushes/data/schema/profile.schema.json`) and suggests the closest key for typos:

```text
cut.max_paus: unknown key (in profiles/my-show.toml); did you mean 'max_pause'?
```

## A brand file

```toml
# brand.toml
[brand]
name = "Example Show"
font = "Inter"
font_dir = "fonts"            # relative to this file; fonts must allow redistribution if you commit them
text_color = "#FFFFFF"
outline_color = "#101010"
accent_color = "#F2C14E"
card_color = "#1B2230"         # surface of the graphics cards (#RRGGBBAA sets its opacity too); empty = the template's
templates_dir = "templates"   # optional: your own <kind>/<style> card templates, shadowing built-ins of the same name
credits = "Music: <track> by <artist> (CC BY 4.0)"

[brand.links]
Website = "https://example.org"
```

### A branded sting and a watermark

`rushes style sting` draws a short intro or outro from the brand file: the logo, the name in the brand font and an
accent rule arrive on the card colour, then hold. It is sized from the profile's `render.width` x `render.height`, and
the output goes straight into `render.intro` or `render.outro`:

```bash
rushes style sting --profile my-show --out intro.mp4                          # --kind outro, --seconds 2.5
rushes run <take> --profile my-show --set render.intro=intro.mp4 --set render.watermark=true
```

`render.watermark = true` puts the brand logo (or `render.watermark_image`) in a corner of the video, never over the
stings (docs/stages/render.md).

### Locked keys

`locks = ["captions.size"]` at the top of a profile marks keys you settled for every video: a note or a feedback
`profile` value for one video does not change them, and `rushes feedback apply` reports which lock blocked it.
`rushes profile explain` shows `[locked]`
and, under `[provenance]`, where the value came from. An "always" note (docs/how-to/feedback.md) writes the key, its
lock and its provenance for you, changing only those lines of the file.

### Import a brand kit folder

`rushes style import <folder>` writes the brand file and a profile for you from a folder of assets:

```bash
rushes style import ~/brand-kit --name my-show --extends talking-head   # writes into ~/.config/rushes/profiles
rushes profile explain my-show                                           # each imported key names its source file
```

- **Fonts** (`.ttf`, `.otf`): the family name and licence are read from the font itself. A licence text beside the font
  (`OFL.txt`, `LICENSE`) is used when the font does not name one. A file named after the font (`Inter-LICENSE.txt`,
  `OFL-inter.txt`) applies to that font only. Otherwise the folder's licence files must all name the same licence;
  files that disagree leave the font `unknown`, since nothing says which file goes with which font. A font with no
  licence found is recorded as `unknown`, with a warning. The family with the most files becomes `font`.
- **Colours**: a `colors.txt`, `palette.txt`, `.json` or `.css` file with `#RRGGBB` values. Roles you name
  (`accent: #FF6A13`, `text = #F4F1EA`, `outline: #10131A`, or JSON `{"accent": "#FF6A13"}`) win. Otherwise the most saturated colour becomes the accent,
  the lightest becomes the text colour and the darkest becomes the outline colour.
- **Logo**: `logo.png` (or `.svg`, `.jpg`, `.webp`).
- **LUT**: a 3D `.cube` file becomes `picture.lut`.

It also writes `<name>.tokens.json` with the palette roles, every font with its licence, and the provenance of each key.
A name that already has any of these files is refused before anything is written. `--force` replaces them, after
keeping each one as `<file>.bak-<UTC time>`.

See [examples/profiles/](../examples/profiles/) for a complete example and [profile-reference.md](profile-reference.md)
for every key.
