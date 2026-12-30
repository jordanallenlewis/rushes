# graphics

**Layer:** picture (after skin, before captions). Automatic cards are off by default (`[graphics] enabled = false`). [Setup](../how-to/gui.md#set-up-rushes) selects compatible plugins for storyboard suggestions on new projects. Each use needs approval. Chapters appear in the description. The last shot remains on screen while the audio resolves.

## What it does

Designed cards over the picture: a lower third at the first sentence, a link card when a registered phrase is spoken,
a chapter card at each chapter, an optional silent subscribe-and-bell click and an end card over the last seconds, plus any card the edits file asks for
(`overlays`: `{sid, kind, params}`). Each card is rendered once as an alpha clip and composited by the render; the
browser never touches camera or screen footage (ADR 0008).

An [approved plugin choice](../how-to/plugins.md#choose-what-helps-on-one-part) applies to a single cue.
The stage reads the request from `work/pins/graphics.json`, locates its words in the cut and checks the approved
version, file hashes and template again. The permission lasts for that selection. A timed phrase chosen or
declined on the storyboard takes precedence over automatic phrases. Older storyboards keep their previous rules.
An unavailable plugin can leave the recording in place only with prior agreement. A required drawing that fails
stops the run. The reason goes in `work/followed/graphics.json`.

The receipt in `work/graphics.json` identifies both the returned file and the clip after any blank frames are
trimmed. The compositor records what it read, and `storyboard_match` compares that drawing to the finished master.
Changes to the evidence or the saved clip prevent reuse.

1. **Cues** in output time, snapped to the output frame grid. A card lasts `graphics.hold` seconds, clamped to its
   template's hold window and to the end of the video. Link cards appear at most once per link and at least
   `graphics.min_gap` seconds apart; a mention that comes too soon waits for that link's next mention. Addresses are
   shown without their scheme.
   A stat card ends on the frame boundary at or before the next different spoken number. Repeating the same
   figure (such as "10" followed by "ten") keeps the card up. If the change comes too soon, the card stays
   just long enough to meet its template minimum (2 s for `stat-card/clean`), even if that overlaps the new
   number. The cue's `reason` in `work/graphics.json` records the change time and which rule set the end.
   The subscribe cue appears exactly once when `graphics.subscribe = true`: at the end of the first sentence with
   salience at least 0.7 after 20% of the runtime when `work/salience.json` is present, otherwise at the sentence end
   or speech pause nearest 30%. If its three-second window meets B-roll, a chapter card or another graphic, it advances
   to the first clear sentence end or pause. Its whole window stays outside the first and last 15 seconds; a video too
   short to do that records a skip reason. The on-screen clicks are always silent and never become SFX events.
   With `graphics.phrase_cards = true` each section (the stretch between two chapters, the whole video without
   them) gets one spoken-phrase card (`phrase-card/<style>`, `rushes.phrase_cards`): the best 1-5 word transcript span
   of its most salient kept sentence (`work/salience.json`; time order without it), never wrapped or cut, shorter copy
   instead. Each word arrives at the frame it is spoken; a word at most 2 frames after its group's onset joins that
   group, so every word shows within 2 frames of being said. The words rise 1.5 % of the frame height into their final
   places (the line is laid out once, so it never re-centres) and sharpen from a 6 px blur (half of it gone in about
   2.5 frames). `graphics.type.entrance = "line"` brings the whole line with its first word, `"none"` shows it settled;
   `graphics.type.accent` paints one word in the accent colour. The card holds until the phrase ends (at least its
   reading time, for `card_reading_time`) and leaves in 7 frames. A phrase whose window meets another card waits for the
   section's next sentence. qa's `phrase_cards` gate checks at most 5 words, at most one accent word, and a box inside
   title-safe, off the face boxes seen while it shows and out of the caption band.
   With `graphics.logos` a logo you supply shows beside the speaker the first time its name is said, once per logo (a name
   of one word needs its capital letter, so an ordinary word shows none), and leaves after `graphics.logo_hold` seconds. It stands next to the face at its height, on the side with more room, clear of the
   face, captions, credits, other cards and the text of a B-roll clip. It keeps the safe edges checked by `overlay_safe`.
   Without room at one mention it waits for the next. The logo
   is never recoloured, stretched or cut: it stands on a light, dark or grey plate, whichever it
   reads on, or on its own ground when it has one. It needs no card
   renderer. `work/graphics.json` `logos` lists each logo with its licence note, and why one did not show.
2. **Placement**: the template's anchors (corners, best first) are tried in order; the first box (title-safe margins)
   that overlaps neither a face from the analyze face track during the card's window nor any overlay registered by
   another stage or an earlier card wins. No card enters the caption band (`captions.place = "band"`, the default:
   the strip reserved for the captions): an anchor whose box would reach into it is slid beside the
   band or lifted to sit just above it, and the move is a `decided` event. A card with no clear box is skipped with
   the reason.
3. **Render**: the `graphics` port renders the template at the box's pixel size: ProRes 4444 with alpha holding exactly
   the cue's frames at the output rate. The clip goes to `work/graphics/<id>.mov` and the box to
   `work/overlays/graphics.json` (z 20), which the render composites (PTS-shifted, output time), with the card's
   smallest text size in output pixels (`text_px`, from the template's `font-size` at the output height) for qa's
   `overlay_text_size` gate. The full-frame closing card fades in an 88% dark layer over 0.4 s before the text
   appears. With `graphics.backdrop = "lumen"`, a seamless LUMEN shader loop in the brand colours plays underneath
   and the cue records `backdrop`. Without LUMEN the card stays plain, with a notice
   ([generate.md](../generate.md#shader-backdrops-lumen)). The engine's ProRes render is the card's only lossy encode:
   padding a render one frame short, the backdrop and the trim of blank edge frames rewrite the clip losslessly
   (FFV1 with alpha, intra only), and the render blends cards in 4:4:4 and converts to the delivery format once, at
   the end, so small text and brand colours are never chroma-subsampled before the blend. A card lands on the
   delivery's chroma grid (an even row and column in 4:2:0), rounded down, so a thin edge keeps its colour at any size.

## Templates

`<kind>/<style>` folders with `index.html` and `params.json` (`rushes/data/templates`): `lower-third/clean`,
`lower-third/bar` (the name and role on one line in a bar across the lower edge, under a thin accent rule:
`lower_third = { template = "lower-third/bar" }`), `link-card/clean`, `chapter-card/clean`, `end-card/clean`,
`title-card/clean`, `stat-card/clean`, `subscribe/clean`, `phrase-card/clean`, `quote-card/clean` (a pulled quote,
up to three lines, with who said it; the Cinetic renderer does not draw it, so it always comes from the built-in one). Text comes from parameters with neutral defaults; fonts from
the brand (`brand_values.font` + `font_dir`) or the bundled Inter (OFL-1.1, `rushes/data/fonts/OFL-inter.txt`); the
accent colour from `brand_values.accent_color` (kept out of a template that paints text in the accent when it would
read under 4.5:1 on the surface); the card surface from `brand_values.card_color`, keeping the template's own
transparency unless the colour carries its own alpha byte (`#RRGGBBAA`); the template's surface stays when its text
would read under 4.5:1 on the brand colour. A brand colour kept out this way is a run warning, never a failure. On a portrait
frame a card keeps the size and shape it has on a 16:9 frame of the same width (no wider than the title-safe area), and
its type is scaled by the frame's short side, so a 1080x1920 card reads like a 1920x1080 one. A brand's own template folder (`templates_dir` in brand.toml, relative to
the brand file) is searched first: a `<kind>/<style>` folder there shadows the built-in of the same name, passes the
same template lint, and editing it re-runs the stage. A title starting at frame zero is already
settled and readable, including during a held lead-in. On later cards the surface and text start together,
using `power4.out`, travel 3.5-6.5 % of the frame height by weight, and blur falling from 10 px on text and
18 px on surfaces. Every built-in card's smallest text is at least 30 px at 1080 lines (the lower third's second line,
`qa.min_text_px`). Exits are the mirror (`power4.in`, the same
distance onward, cut at peak velocity). On exit the whole card moves as one group: the `data-exit` wrapper travels the
heavy weight's distance with `power4.in` and blurs to the text peak; the clip's last frame is mid-exit.

**Template lint** (run on every template the stage uses; fails the stage): no `http(s)://` or protocol-relative
reference anywhere, local references stay in the folder, fonts are `var(--font)` or declared, the composition root is
there, arrival eases `power4.out`/`expo.out`, exit `power4.in`, no linear easing, per-part arrivals 0.08-0.30 s, exits
0.15-0.45 s, overlap 1-2 frames, travel at most 12 % of the frame, blur at most 10 px on text and 20 px on surfaces
(18-20 px on a full-frame surface), an exit wrapper (`data-exit`), text contrast at least 4.5 against the surface over
black and white (the accent too when the template paints text in it).

A render that comes back more than one frame short fails the stage (`gate_failed`); one frame short is padded with a
fully transparent frame, never a copy of the card.

QA samples each graphics cue at its intro, midpoint and outro. `overlays_not_blank` rejects a visible box whose inset
has neither text/detail edges nor variance; a hands-off run trims blank edge frames (or drops a blank midpoint cue),
re-renders from graphics onward and checks once more.

## Why this tool

- **HyperFrames** 0.10.63 (Apache-2.0): HTML and CSS seeked frame by frame in headless Chrome, alpha output.
  Installed pinned by `rushes tools install hyperframes` from the committed lockfile
  (`rushes/data/node/hyperframes/package-lock.json`, `npm ci --ignore-scripts`) into
  `~/.cache/rushes/node/hyperframes@0.10.63`, with chrome-headless-shell 158.0.8127.107 checked against the folder
  digests HyperFrames pins. That command is the only network use of the cards: a run never installs or downloads HyperFrames. Every call
  sets `HYPERFRAMES_NO_TELEMETRY=1`, `DO_NOT_TRACK=1`, no update check, no auto-install, a page without a network or your
  environment's secrets ([what a card can reach](../how-to/graphics.md#what-a-card-can-reach)), and keeps
  HyperFrames' config, history and locks inside the install folder. Rushes never runs
  `npx <pkg>@latest` or the cloud, share, auto, publish or transcribe commands. Its dependency tree is permissive except
  sharp's prebuilt libvips (LGPL-3.0), loaded only inside the HyperFrames process.
- Needs Node 22.19 or newer: `RUSHES_NODE=/path/to/node` (recorded at install), or `node` on `PATH`. When neither will do,
  the install command offers to fetch a private, pinned Node (`--yes` fetches it without asking).

Alternatives: Remotion 4.x (plugin only, source-available), Playwright stills (thumbnails fallback).

## Profile keys it reads

`[graphics]`, `brand_values`, `render.width`, `render.height`, `captions.max_cps`, `cut.voice_lead_frames`, `qa.card_reading_margin_s` and the keys that
place the caption band.

| Key | Default | Meaning |
|---|---|---|
| `graphics.enabled` | `false` | Turn the stage on. |
| `graphics.engine` | `"auto"` | `auto` draws with Cinetic where it is installed ([how-to](../how-to/graphics.md#4-optional-the-cinetic-renderer)), else with HyperFrames; a card kind Cinetic does not draw goes to HyperFrames. Name one to fix it: `graphics/cinetic`, `graphics/hyperframes`. |
| `graphics.style` | `"clean"` | Style for rule cues (`<kind>/<style>`). |
| `graphics.lower_third` | `{ template = "", at = "first_sentence", title = "", subtitle = "" }` | Empty title: the brand name; empty template or `at = "off"`: none; `at = "after_title"`: the first sentence that starts after the title card. |
| `graphics.link_cards` | `false` | Link cards for phrases in `graphics.links`. |
| `graphics.links` | `{}` | Spoken phrase -> `{ label, url }`. |
| `graphics.logos` | `{}` | Name -> `{ file, aliases }`: your own logos ([how-to](../how-to/graphics.md#show-a-logo-when-its-name-is-said)). |
| `graphics.logo_dir` | `""` | Their folder, relative to the profile file. |
| `graphics.logo_hold` | `3.0` | Seconds a logo stays. |
| `graphics.chapter_cards` | `false` | A card at each chapter after the first. |
| `graphics.phrase_cards` | `false` | One spoken-phrase card per section, its words arriving as they are spoken. |
| `graphics.type` | `{ entrance = "words", accent = "none" }` | With phrase cards enabled, HyperFrames draws phrases, built-in lower thirds, stats and chapters with the same entrance (`words`, `line`, `none`) and one zero-based accent index. Untimed groups arrive 0.1 s apart. |
| `graphics.subscribe` | `false` | One silent three-second subscribe-and-bell click after value has landed. |
| `graphics.end_card` | `{ template = "", title = "", subtitle = "" }` | End card (off while template or title is empty): `end-card/clean` covers the whole frame for the last `graphics.hold` seconds, starting after the last word and the cut's tail beat (`cut.tail`); the cut holds the last picture so its 3 s minimum always fits there and the card runs on over that hold; the background darkens over 0.4 s; the subtitle carries a credit line. |
| `graphics.end_screen` | `{ layout = "none", side = "auto", hold = 12.0, title = "", subtitle = "", background = "auto" }` | YouTube end screen in place of the end card (`layout = "video+subscribe"` or `"2videos+subscribe"`): `end-screen/clean` over the end card's window (after the last word and the cut's tail beat, over the held last picture the cut reserves for `hold`), 5-20 s, the last shot under a soft grade (or a LUMEN backdrop, or an opaque surface when a face would sit under the elements) with the element areas of `rushes.endscreen` left clear, the video element on the side clear of the face, an optional sign-off line above them. The positions go to `out/meta.json` `end_screen` for YouTube Studio; qa gate `end_screen_clear`. |
| `graphics.backdrop` | `"plain"` | `lumen`: full-frame cards over a looping LUMEN shader backdrop (`rushes tools install lumen`); `plain`: the template's own surface. |
| `graphics.title_card` | `{ template = "", title = "", subtitle = "", hold = 0.0 }` | Title card from the first frame for `hold` seconds (0 = `graphics.hold`); off while template or title is empty. Built-in: `title-card/clean`. |
| `graphics.callouts` | `{}` | Spoken phrase -> `{ title, subtitle, template, hold, at }`: a card (default `stat-card/<style>`, a big figure and a label) at the first mention that can be shown. With `at` (seconds of the recording) the card is placed where the edit shows that moment instead, so footage with little or no speech gets labels too (`orbit = { title = "400 km", subtitle = "above the Pacific", at = 754 }`); a moment the edit leaves out is skipped with the reason in `work/graphics.json`. |
| `graphics.quotes` | `{}` | Spoken phrase -> `{ title, subtitle, template, hold }`: a pulled quote (default `quote-card/<style>`) from the start of the first kept sentence that says it and can show it; an empty title is that sentence (skipped with the reason when it is longer than the card's 90 characters); no clear box: skipped with the reason. |
| `graphics.credit` | `{ text = "", place = "bottom", size = 30.0, when = "with_source", main = false, found = false }` | On-screen credit line for footage used under attribution terms (off while `text` is empty; with `found = true` each clip of a public library also shows its own maker and terms, on as many rows as the frame needs): a still overlay at the right of the top or bottom title-safe edge (the left when another overlay is there), clear of the caption band, `size` px at 1080 lines. `with_source` shows it over the B-roll spans of every insert with `credit = true` (and, with `main = true`, wherever the main source is on screen); `always` for the whole video. qa gate `credit_shown` ([how-to](../how-to/credit-footage.md)). |
| `graphics.min_gap` | `20.0` | Seconds between link cards. |
| `graphics.hold` | `5.0` | Seconds a card stays. |

## Inputs and outputs

- Input: `work/edl.json`, `work/words.json`, `work/sentences.json`, optional `work/salience.json`, `work/broll.json`, `work/analysis.json`, `<take>/edits.json`, other
  stages' `work/overlays/<stage>.json`, the templates, the bundled fonts and the brand's `font_dir` files.
- `work/graphics.json` (`rushes.graphics/1`): each card (template, text, frames, box, clip) and each skipped cue with
  its reason, and the credit line (`credit`: where it shows, where it could not and why). `work/graphics/<id>.mov`: the
  clips; `work/graphics/credit.png`: the credit line. `work/overlays/graphics.json`: the boxes.

## How to drive it

```
rushes tools install hyperframes          # once: the pinned install (network)
rushes tools status hyperframes
rushes run <take> --set graphics.enabled=true --set graphics.subscribe=true --only graphics render
```

## How to update the tool

A new HyperFrames pin changes `HYPERFRAMES_PIN`, `CHROME_PIN` and `CHROME_DIGESTS` in `rushes/tools.py` and the
lockfile, and must pass the `node` golden test (`tests/golden/graphics_lower_third.png`, SSIM >= 0.98).
