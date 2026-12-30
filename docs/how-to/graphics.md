# Add a lower third, link cards and an end card

Goal: designed cards over the video (your name or topic at the start, a card when you mention a link, an end card)
that animate cleanly, never cover your face, the camera overlay or the captions, and use your brand's font and colour.

## 1. Install the renderer once

Studio setup selects Cinetic for animated titles, HyperFrames for phrases timed to speech and Bloodshot for
3D scenes when they fit this computer. You can untick each one in **Extras** or install it later in
[Settings → Plugins](gui.md#choose-plugins). All three can use the processor. Rushes can install Cinetic and
HyperFrames on Linux x64, Windows x64 and Macs with Apple silicon. Cinetic needs macOS 11 or newer
and HyperFrames needs macOS 13 or newer. The [plugin guide](plugins.md#what-was-tested) lists the
download sizes and pending Windows and Mac checks. You can also keep a personal install.
[Bloodshot](plugins.md#what-was-tested) has reviewed packages for Linux x64
and Windows x64. The package for Apple silicon still needs a test on a hosted Mac.
The command line shows the same catalogue and explains any missing options.

```bash
rushes plugins list --json
rushes plugins install graphics/cinetic --yes
rushes plugins install graphics/hyperframes --yes
```

Use `update` or `remove` in place of `install` to change a managed copy. The checks use the pins shipped with
Rushes and make no update request. An installation test never grants a project permission to run a plugin.
For a profile that uses both managed plugins, allow their exact IDs. Cinetic handles supported titles and
HyperFrames handles timed phrases. Existing personal installations and their profile choices still work.
See [the measured example and release checks](plugins.md).

```toml
[plugins]
allow = ["graphics/cinetic", "graphics/hyperframes"]
```

### Personal HyperFrames installation

Cards are HTML templates rendered frame by frame by HyperFrames in headless Chrome, as clips with an alpha channel.
It needs Node 22.19 or newer.

```bash
rushes tools install hyperframes      # the pinned install from the committed lockfile: the only network step
rushes tools status hyperframes
```

No Node 22.19 or newer (Debian 13 ships Node 20)? The install offers to fetch a pinned private Node, checked against
its sha256 from nodejs.org, into `~/.local/share/rushes/node/<version>` (`$XDG_DATA_HOME/rushes/node/...` when
`XDG_DATA_HOME` is set; `RUSHES_DATA` moves the whole folder), and uses it from then on. `--yes` fetches
without asking (scripts, no terminal); without a terminal and without `--yes` it stops and prints the command:

```bash
rushes tools install hyperframes --yes
```

Your own Node elsewhere? Set `RUSHES_NODE=/path/to/node`; it always wins. HyperFrames always runs with telemetry and
update checks off, without a network and without your API keys ([what a card can reach](#what-a-card-can-reach)). With graphics on but HyperFrames not ready, a run
warns (a `notice` event with the fix) and skips the cards with the reason; `rushes doctor` shows the same.

## 2. Turn graphics on

All built-in tastes leave cards and lower thirds off. Enable graphics and choose the items you want.

```toml
[graphics]
enabled = true
link_cards = true
subscribe = true
lower_third = { template = "lower-third/clean", at = "first_sentence", title = "Measuring a warming world", subtitle = "Part 2" }
end_card = { template = "end-card/clean", title = "Thanks for watching", subtitle = "" }

[graphics.links]
"the docs" = { label = "Read the docs", url = "https://example.org/docs" }
```

- **Lower third**: shown at the first kept sentence for `graphics.hold` seconds (5 by default). An empty title uses the
  brand's name; no title and no brand means no lower third (recorded as skipped). `at = "off"` turns it off.
  Two looks ship: `lower-third/clean` (a boxed name over a role, in a corner) and `lower-third/bar` (name and role on
  one line in a bar across the lower edge, under a thin accent rule):

  ```toml
  [graphics]
  lower_third = { template = "lower-third/bar", at = "first_sentence", title = "A name", subtitle = "A role" }
  ```
- **Link cards**: when a phrase in `graphics.links` is spoken, a card shows the label and the address (without
  `https://`). Each link appears at most once, at least `graphics.min_gap` seconds after the previous card; a mention
  that comes too soon waits for the next one.
- **Chapter cards**: one at each chapter after the first (`graphics.chapter_cards`, off by default).
- **Subscribe + bell**: `graphics.subscribe = true` adds one subtle, silent three-second click animation. It follows
  the first salient sentence after 20% when `work/salience.json` is available, or a sentence end or pause near 30%,
  and moves later to avoid B-roll and other graphics. It is skipped with a recorded reason if it cannot stay outside
  the first and last 15 seconds. It never triggers a sound effect.
- **End card**: a full-frame closing card (`end-card/clean`: the title and, below it, a credit or next-step line on
  a dark card) over the last `graphics.hold` seconds, starting after the last spoken word when at least 3 s remain.
  A dark layer fades in over the last shot in 0.4 s before the centred text appears. Use the
  subtitle for a footage credit (`subtitle = "Footage: ..."`): qa's `end_card_full_frame` gate fails an end card that
  was skipped, drawn smaller than the frame, or had its title or credit cut short.
- **YouTube end screen** (instead of an end card): most YouTube videos end on the channel's own end-screen elements
  (a "watch next" video or playlist and the subscribe button) over the last seconds, with the music carrying under
  them. `end_screen` draws the background for them and keeps their areas clear:

  ```toml
  [graphics]
  end_screen = { layout = "video+subscribe", side = "auto", hold = 12.0, title = "", subtitle = "", background = "auto" }
  ```

  `layout` is `video+subscribe` or `2videos+subscribe` (YouTube Studio's templates; `none`, the default, ends the video
  on its last shot). The last shot keeps playing under a soft grade with a slow drifting light; with
  `graphics.backdrop = "lumen"` (or `background = "lumen"`) a LUMEN backdrop replaces it. `side = "auto"` puts the video
  element on the side clear of the speaker's face; a face that would sit under the elements either way is hidden by the
  LUMEN backdrop when it is installed, else by an opaque plain surface. An optional `title`/`subtitle` sign-off sits in the band
  above the elements. If a face enters this band, the picture darkens behind the sign-off.
  The end screen starts after the last word and the cut's tail beat, like the end card, and the cut holds the last picture for its `hold` (5-20 s); with less picture than 5 s after the speech, or on a video under 25 s (YouTube's minimum), there is none and a notice says why. The YouTube Data
  API cannot place end-screen elements, so `out/meta.json` `end_screen` lists each element's position and size (as a
  percentage of the frame) and the start and end time, and `rushes publish` prints them as a checklist for YouTube
  Studio (Editor > End screen). qa's `end_screen_clear` gate checks the length, that the title and subtitle show in full (they wrap to at most two lines each and step down a size to fit the band; nothing is shortened), the text and the face (over a plain surface it measures the rendered
  clip's opacity under the elements). The example channel taste `examples/profiles/example-tutorials.toml` turns it on.
- **Title card**: `title_card = { template = "title-card/clean", title = "...", subtitle = "...", hold = 3.5 }` opens
  the video. With `lower_third.at = "after_title"` the lower third waits for the first sentence after it.
- **Stat callouts**: a big figure and a label when a number is spoken, at its first mention that can be shown:

  ```toml
  [graphics.callouts]
  "two degrees fahrenheit" = { title = "+2°F", subtitle = "since the 1800s", hold = 4.5 }
  ```

- **Quote cards**: a sentence in large type with who said it, from the start of the first sentence that says the
  phrase (an empty `title` shows that sentence itself, up to 90 characters):

  ```toml
  [graphics.quotes]
  "keep looking" = { title = "We keep looking.", subtitle = "Mission team", hold = 6.0 }
  ```

  The card is placed like the others (clear of the face and the caption band; skipped with the reason in
  `work/graphics.json` when no corner is clear). `edits.json` can ask for one at a sentence too:
  `{"sid": 7, "kind": "quote-card", "params": {"title": "...", "subtitle": "..."}}`.
- **Spoken-phrase cards**: the key phrase of each section (between chapters) said back on screen as the speaker says
  it, one line of up to 5 words, each word group arriving in its final place within 2 frames of being spoken:

  ```toml
  [graphics]
  phrase_cards = true
  type = { entrance = "words", accent = 1 }   # entrance: words / line / none; accent: a word index or "none"
  ```

  The phrase comes from the section's most salient kept sentence (`work/salience.json`), picked by the same rules as
  the video's title. The card holds until the phrase ends (and long enough to read), then leaves in 7 frames; a phrase
  that would meet another card waits for the section's next sentence. qa's `phrase_cards` gate checks the words, the
  accent and that the card stays clear of the face, the caption band and the title-safe margins.

Add a card at a specific sentence without touching the taste with `edits.json`:

```json
{"overlays": [{"sid": 7, "kind": "link-card", "params": {"label": "Source code", "url": "https://example.org/code"}}]}
```

### Show a logo when its name is said

Put your logos in a folder, each with a note that says why you may show it: `harbour-paint.png` and
`harbour-paint.licence.txt` ("We make it", "Permission by letter of 3 May"). A `harbour-paint.licence.json` with `licence`, `source` and
`terms` works too. Then name them in the taste:

```toml
[graphics]
enabled = true
logo_dir = "logos"       # relative to this file
logo_hold = 3.0

[graphics.logos]
"Harbour Paint" = { file = "harbour-paint.png", aliases = ["the paint app"] }
"Tern Desk" = { file = "tern-desk.png" }
```

Each logo shows once, beside the speaker, at the first mention of its name or an alias that has room for it.
If one name is part of another, the longer name wins. A name of one word counts only
where it is said as a name, with its capital letter: a product called "Lantern" shows its logo, "a lantern in the harbour" does
not. At the start of a sentence it does not count when the same word is also said in small letters. A name you write in small
letters yourself matches them. The logo stays inside the safe edges and clear of the face, captions, credits and other cards.
A PNG with a transparent ground looks best. A logo without a note is not shown, and the run says so.
Rushes brings no logos, and a shared taste leaves yours out. To take one out of a single video, add
`{"kind": "logo-card", "t": <src from work/graphics.json>, "hide": true}` to `graphics` in `edits.json`.

## 3. Brand it

```toml
# brand.toml (the profile says brand = "brand.toml")
[brand]
name = "My Show"
font = "Inter"
font_dir = "fonts"          # the font files; without them the bundled Inter (OFL) is used
accent_color = "#F2C14E"    # kept off text where it would read under 4.5:1
```

The same font is used by the thumbnails, so cards and thumbnails match.

## 4. Optional: the Cinetic renderer

[Cinetic](https://github.com/Leonxlnx/cinetic) by Leonxlnx (MIT) is a motion-design toolkit for coding agents. Its
Studio's type tools shape a line with HarfBuzz, centre it optically and bring each word into its final slot. With it,
`graphics/cinetic` draws the same cards (lower third, chapter, link, stat, title and end cards): words arrive 3 to 4
frames apart with a short focus shift, and the card leaves in 0.3 s. End cards bring both lines in together without
a stroke and hold to the last frame. Stat cards show a large bold number above a smaller label in a panel sized to the text.

For a personal installation, get Cinetic from its upstream and install the Python extra. Rushes imports the two lettering scripts only in the plugin process.

```bash
npx skills add Leonxlnx/cinetic --skill cinetic-studio   # or copy skills/cinetic-studio from the Cinetic repository
uv pip install 'rushes[cinetic]'                         # skia-python (BSD-3-Clause) and uharfbuzz (Apache-2.0)
export RUSHES_CINETIC_DIR=/path/to/cinetic-studio         # only if it is not in an agent skills folder
```

Once it is installed, `graphics.engine = "auto"` (the default) draws with it.

```toml
[graphics]
enabled = true

[graphics.params]
palette = ["#f2c14e", "#ededef", "#8b8b95"]   # the stroke's colours; empty: the brand accent, else the Rushes palette
```

- **End screen.** To reserve space for YouTube elements, set `graphics.end_screen.layout` to
  `"video+subscribe"` or `"2videos+subscribe"`. A plain end card keeps the closing text centred.
- **Fonts.** Cinetic shapes TrueType or OpenType files: the brand's `font_dir` is used when it holds a `.ttf` or
  `.otf`, otherwise Cinetic uses the bundled Inter Medium for titles and Inter Regular for secondary text.
- **Cards Cinetic does not draw.** The subscribe click, the end-screen sign-off (`end-screen/clean`), quote cards,
  spoken-phrase cards and source cards are drawn by the built-in renderer. With
  `graphics.engine = "graphics/cinetic"` the run says so once per card kind (a `notice`); it never fails because of it.
- **Without Cinetic** the built-in renderer draws the cards, and `out/features.json` `tools` says so with the install
  command. A taste that names `graphics/cinetic` gets a `notice` too. To keep the built-in look, set
  `graphics.engine = "graphics/hyperframes"`.

Credit: Cinetic is MIT licensed, copyright Leonxlnx; see its LICENSE in your install.

## What a card can reach

A card is a small web page, so Rushes draws it closed. This holds for the built-in templates and for your own:

- **Your keys stay out.** The renderer gets a short list of variables (`PATH`, the home and temporary folders, the
  language, fonts, graphics drivers, what Windows needs to start a program). Anything else in your environment, such as
  an API key or the address of a proxy, is not passed on.
- **No network.** Everything the page needs must be in the template folder. How that is enforced depends on the system:

| System | How the network is closed |
|---|---|
| Linux | The renderer starts in a network namespace that holds nothing but its own loopback, so there is no network to reach. The settings of the next row apply as well |
| Linux without user namespaces (some containers and distributions), Windows, macOS | By settings: the browser and ffmpeg are pointed at a local port that nothing answers on, and Node refuses every connection and name lookup that is not to this computer. On Windows, a path to a share (`\\server\share`) is refused too, unless your own folders are on that share. The operating system itself does not block the renderer |

`work/graphics.json` says for each card which it was (`network`: `namespace` or `settings`, with the reason in
`network_why`). A Linux run that gets no namespace also shows a warning. To allow them on Ubuntu 24.04 or newer, see
`kernel.apparmor_restrict_unprivileged_userns`; in a container, its seccomp profile decides.

"By settings" holds for what a web page can ask for. It is no wall around a program: a flaw in the browser, Node or
ffmpeg that let a page run its own code would also let it reach the network, and such code could read your files as you
can. Only use templates you trust, most of all where there is no namespace. A drive letter you connected to a share
counts as a local folder.

A template that asks for something on the network does not get it: a missing script, picture or video fails the card
with the renderer's message, a request made by a script simply fails. The Cinetic renderer draws no web page.

`rushes tools install` is the one step that downloads. It keeps your proxy and certificate settings, and passes each
installer only the sign-in that installer reads itself (npm's, pip's and uv's, git's, or Hugging Face's).

## Where cards go

Each card tries its template's anchors, best corner first, and takes the first title-safe box that overlaps neither
a face (from the analyze face track during the card's window) nor any box an earlier stage registered (the camera
overlay). Cards are not compared with each other: two cards on screen at the same time can land in the same corner, and
qa's `overlay_overlap` gate then fails the run. Move or drop one of them with feedback.
A bottom anchor whose box would reach into the caption band (the strip
reserved for the captions, `captions.place = "band"`) is lifted to sit just above it, or slid beside it when
it fits there; the move is a `decided` event. A card with no clear box is skipped with the reason in
`work/graphics.json`. Captions never move for a card; qa's `caption_band`, `overlay_captions` and `overlay_overlap`
gates check the master.
Every placed card, including the subscribe cue, is a vetoable review-pack decision with its placement reason. Graphic
feedback can change `time` (output seconds) to move it while retaining the original decision anchor.

Every template is linted before it is used: no remote references, the motion rules (eased arrivals and exits, short
overlaps, limited travel and blur) and text contrast of at least 4.5:1.

To burn a credit line over footage used under attribution terms, see
[credit-footage.md](credit-footage.md). To design a card style of your own, see [card-template.md](card-template.md).

Reference: [stages/graphics.md](../stages/graphics.md) (templates, motion rules, keys), the brand file in
[profiles.md](../profiles.md).
