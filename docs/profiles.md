# Profiles

A profile is one human-editable TOML file per video type. It holds everything that makes that kind of video look and
feel right: which stages run, how aggressive the cut is, caption style, sound targets, the look, thumbnails, shorts,
packaging and publishing defaults. Creators iterate on one file per format; agents tune a format by editing that file,
never code.

## Layering

```text
built-in base.toml
  <- this computer's choices (settings.toml, written by rushes setup and the studio's Settings)
  <- extends chain (e.g. vlog extends talking-head)
    <- your profile
      <- --hardware preset (cpu, nvidia, amd, intel, apple)
        <- --set key=value overrides (one run only)
          <- "profile" in the take's edits.json (one video only)
brand.toml fills [brand_values]: fonts, colours, logo, links, credits (shared by all of a creator's profiles)
platforms = ["youtube", "shorts"] loads platform specs used by QA, captions safe zones and packaging
```

Only write what differs. `rushes profile explain <name>` prints every effective value and the file it came from.

Tables keyed by entry name merge across layers: `broll.inserts`, `graphics.callouts`, `graphics.links`,
`lint.proper` and `style.targets`. A child that adds `[broll.inserts.extra]` keeps every insert its parent defines;
an entry of the same name replaces the parent's entry whole (it is not merged key by key), and an empty entry
(`[broll.inserts.old]` with nothing under it, or `old = {}`) removes the parent's one. `profile explain` names the
file of each entry. The single-setting tables (`graphics.logos`, `graphics.lower_third`, `graphics.title_card`, `graphics.end_card`,
`graphics.end_screen`) are one value each: a layer that sets one replaces it whole. `--set` on a table replaces it
whole, so `--set 'broll.inserts={}'` turns every insert off for one run; `--set graphics.lower_third.at=off` changes
only that setting.

Prefix an inheritance target with `builtin:` when it must resolve to the profile shipped with Rushes, regardless of
same-named files earlier on the search path. For example, `extends = "builtin:talking-head"` always inherits the
built-in talking-head profile. First-run profile drafts use this qualified form so their minimized settings remain
stable when a project has its own `profiles/talking-head.toml`.

## Built-in profiles

All formats default to one line of captions with the spoken word in colour. Cards, lower thirds and on-screen chapter labels are opt-in.

| Profile | Best starting point for |
|---|---|
| `talking-head` | one speaker on camera with tight pacing |
| `screen-tutorial` | a screen recording with narration and an optional camera overlay |
| `vlog` | handheld footage with looser pacing |
| `short-vertical` | vertical short-form video with highlighted captions |
| `podcast-2cam` | two people talking, shown by the wide camera for the whole video, with the sound of a separate recorder |
| `gameplay` | a recorded game with your voice: silent stretches taken out, captions, your camera in a corner |
| `news-explainer` | a narrated news or analysis explainer led by designed visuals |
| `voiceover-essay` | a narrated essay led by illustrative footage and chapters |

## Where profiles live

First match wins: `--profile-path DIR`, `$RUSHES_PROFILE_PATH` (path-separated list), `./profiles`,
`~/.config/rushes/profiles`, then the built-ins. A private profile may extend a built-in of the same name
(`talking-head.toml` with `extends = "talking-head"`): Rushes skips the file's own folder when resolving it.

A `./profiles` folder that is just there may have come with somebody else's videos, so its profiles say only how a video
looks. One that sets services, keys, programs or paired workers (`[llm]`, `[generate]`, `[cards]`, `plugins`,
`hardware.remote`, any `..._env` setting) is refused until you choose it, unless it only turns them off (`enabled =
false`, `provider = "none"`) or asks for an AI on this computer (`provider = "auto"`): move it to `~/.config/rushes/profiles`, name
its folder with `--profile-path`, or name the file (`--profile ./profiles/my-show.toml`).

## The iteration loop

```bash
rushes run ./take --profile my-show            # first run
# review out/master.mp4, out/qa.json, work/transcript.txt
$EDITOR profiles/my-show.toml                  # e.g. [cut] max_pause = 0.6
rushes run ./take --profile my-show            # only affected stages re-run
```

Add a line to `changelog = [...]` in the profile for each change so the format's evolution stays readable.

## History, export and import

Every write by a Rushes command (`profile notes --write`, `profile learn --write`, `keep`, an "always" note, the
studio's profile builder, `profile restore`, `profile import`) first keeps the old file in
`<profiles folder>/.history/<name>/<UTC time>.toml`, with a one-line reason beside it. Your own edits in an editor are
not tracked; keep the folder in git for that.

```bash
rushes profile history my-show                 # @1, @2 ... oldest first, with the reason
rushes profile diff my-show@2 my-show          # what changed since version 2
rushes profile restore my-show@2               # put it back (the current file is kept first)
```

An agent session cannot restore a version, or write a profile in the place of another, when that would change what you
are asked (`[review]`: your level, the storyboard, the sign-off), in that profile or in one that builds on it. Do that
yourself. It also cannot restore a version that changes your checks, your hidden words, the steps that are off, or your
locks (`[scan]`, `[qa]`, `[lint]`, `[stages]`, `locks`). The same holds for a profile of yours that no longer loads: an agent cannot tell what it asks, so put an earlier
version back yourself. An agent may look first: over a profile that is there already, `rushes profile import` without
`--yes` shows what would change and writes nothing.

`rushes profile export my-show [-o my-show.rushes-profile.toml]` writes a style to share: your own layers merged over
the built-in profile they extend (`extends = "builtin:talking-head"`), and beside it a lock file that keeps the look the
same when a later Rushes changes its built-in profiles. Send both.
`rushes profile import my-show.rushes-profile.toml [--dir DIR]` checks them, shows the diff against a profile of the
same name and asks before replacing it (`--yes` replaces without asking; the replaced file goes into the history).

Only settings that shape the look travel. What belongs to one video or computer stays with you, and so does everything
private: paths, logo, music, texts, programs that may run (`plugins.allow`, a generation provider's `command`), servers,
the names of variables that hold keys, and publishing. Export lists what it left out and why. Import refuses a file that
holds any of it, even with `--yes`. Otherwise a sender could run a program on your computer, or have your key and your
transcript sent to their server. The format, the classes and the limits are in
[reference/shared-styles.md](reference/shared-styles.md).

An export is not a full copy. To move your own profile to another computer of yours, copy its `.toml` file, the brand
file and the files they name, and `<name>.look.json` when it was made from the look of a video.

## Validation

The file name without `.toml` is the profile's name. The studio, agents and `rushes project` take these names:
letters (accents too), digits, dots, dashes, underscores and, between them, spaces, starting with a letter or a digit, up
to 128 characters (fewer in scripts that take more than one byte a letter). So `promo-0.3-x.toml` and `my show.toml` are
fine and `my+show.toml` is not.
`rushes profile validate` and `rushes profile new` say so when a file needs another name; `rushes run` still takes it.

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

Like the look of a finished video? [Use the look of a video](how-to/copy-a-look.md) reads it and makes a profile.

Want a finished look first? [Starter styles](styles/README.md) are ten ready files in `examples/styles`.

See [examples/profiles/](../examples/profiles/) for a complete example and [profile-reference.md](profile-reference.md)
for every key.
