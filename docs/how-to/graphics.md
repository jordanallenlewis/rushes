# Add a lower third, link cards and an end card

Goal: designed cards over the video (your name or topic at the start, a card when you mention a link, an end card)
that animate cleanly, never cover your face, the camera overlay or the captions, and use your brand's font and colour.

## 1. Install the renderer once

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
update checks off and can only load files from the template folder. With graphics on but HyperFrames not ready, a run
warns (a `notice` event with the fix) and skips the cards with the reason; `rushes doctor` shows the same.

## 2. Turn graphics on

`screen-tutorial` has graphics on with the lower third. For any other profile:

```toml
[graphics]
enabled = true
subscribe = true
lower_third = { template = "lower-third/clean", at = "first_sentence", title = "Measuring a warming world", subtitle = "Part 2" }
end_card = { template = "end-card/clean", title = "Thanks for watching", subtitle = "" }

[graphics.links]
"the docs" = { label = "Read the docs", url = "https://example.org/docs" }
```

- **Lower third**: shown at the first kept sentence for `graphics.hold` seconds (5 by default). An empty title uses the
  brand's name; no title and no brand means no lower third (recorded as skipped). `at = "off"` turns it off.
- **Link cards**: when a phrase in `graphics.links` is spoken, a card shows the label and the address (without
  `https://`). Each link appears at most once, at least `graphics.min_gap` seconds after the previous card; a mention
  that comes too soon waits for the next one.
- **Chapter cards**: one at each chapter after the first (`graphics.chapter_cards`, off in `screen-tutorial`).
- **Subscribe + bell**: `graphics.subscribe = true` adds one subtle, silent three-second click animation. It follows
  the first salient sentence after 20% when `work/salience.json` is available, or a sentence end or pause near 30%,
  and moves later to avoid B-roll and other graphics. It is skipped with a recorded reason if it cannot stay outside
  the first and last 15 seconds. It never triggers a sound effect.
- **End card**: a full-frame closing card (`end-card/clean`: the title and, below it, a credit or next-step line on
  a dark card) over the last `graphics.hold` seconds, starting after the last spoken word when at least 3 s remain.
  It fades in over the last shot in 0.5 s and covers the whole frame; captions of any last words stay on top. Use the
  subtitle for a footage credit (`subtitle = "Footage: ..."`): qa's `end_card_full_frame` gate fails an end card that
  was skipped, drawn smaller than the frame, or had its title or credit cut short.
- **YouTube end screen** (instead of an end card): most YouTube videos end on the channel's own end-screen elements
  (a "watch next" video or playlist and the subscribe button) over the last seconds, with the music carrying under
  them. `end_screen` draws the background for them and keeps their areas clear:

  ```toml
  end_screen = { layout = "video+subscribe", side = "auto", hold = 12.0, title = "", subtitle = "", background = "auto" }
  ```

  `layout` is `video+subscribe` or `2videos+subscribe` (YouTube Studio's templates; `none`, the default, ends the video
  on its last shot). The last shot keeps playing under a soft grade with a slow drifting light; with
  `graphics.backdrop = "lumen"` (or `background = "lumen"`) a LUMEN backdrop replaces it. `side = "auto"` puts the video
  element on the side clear of the speaker's face; a face that would sit under the elements either way is hidden by the
  LUMEN backdrop when it is installed, else by a plain surface. An optional `title`/`subtitle` sign-off sits in the band
  above the elements. The end screen starts after the last word and lasts 5-20 s (`hold`); with less picture than 5 s
  after the speech, or on a video under 25 s (YouTube's minimum), there is none and a notice says why. The YouTube Data
  API cannot place end-screen elements, so `out/meta.json` `end_screen` lists each element's position and size (as a
  percentage of the frame) and the start and end time, and `rushes publish` prints them as a checklist for YouTube
  Studio (Editor > End screen). qa's `end_screen_clear` gate checks the length, the text and the face.
- **Title card**: `title_card = { template = "title-card/clean", title = "...", subtitle = "...", hold = 3.5 }` opens
  the video. With `lower_third.at = "after_title"` the lower third waits for the first sentence after it.
- **Stat callouts**: a big figure and a label when a number is spoken, at its first mention that can be shown:

  ```toml
  [graphics.callouts]
  "two degrees fahrenheit" = { title = "+2°F", subtitle = "since the 1800s", hold = 4.5 }
  ```

Add a card at a specific sentence without touching the profile with `edits.json`:

```json
{"overlays": [{"sid": 7, "kind": "link-card", "params": {"label": "Source code", "url": "https://example.org/code"}}]}
```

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

## Where cards go

Each card tries its template's anchors, best corner first, and takes the first title-safe box that overlaps neither
a face (from the analyze face track during the card's window) nor any box another stage registered (the camera
overlay, earlier cards). A bottom anchor whose box would reach into the caption band (the fixed strip the
captions keep for the whole video, `captions.place = "band"`) is lifted to sit just above it, or slid beside it when
it fits there; the move is a `decided` event. A card with no clear box is skipped with the reason in
`work/graphics.json`. Captions never move for a card; qa's `caption_band`, `overlay_captions` and `overlay_overlap`
gates check the master.
Every placed card, including the subscribe cue, is a vetoable review-pack decision with its placement reason. Graphic
feedback can change `time` (output seconds) to move it while retaining the original decision anchor.

Every template is linted before it is used: no remote references, the motion rules (eased arrivals and exits, short
overlaps, limited travel and blur) and text contrast of at least 4.5:1.

Reference: [stages/graphics.md](../stages/graphics.md) (templates, motion rules, keys), the brand file in
[profiles.md](../profiles.md).
