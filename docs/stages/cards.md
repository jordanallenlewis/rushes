# Source cards (`cards`)

The experimental, off-by-default `cards` stage floats a named source over the edit for the sentence that cites it.
The capture is tilted 3--6 degrees over a blurred, dim A-roll plate, with a word-timed marker and a publisher/path/date caption.
Each card is a stable, vetoable `card:` decision.

Install browser support for local HTML and network captures:

```bash
pip install 'rushes[cards]' && playwright install chromium
```

Supplied screenshots do not need Playwright. Every card is drawn by the graphics engine, so all three kinds need
`rushes tools install hyperframes` (or another graphics engine); without one the stage skips the cards with a warning.
Missing browser support emits a warning with that exact installation fix and skips the browser-backed cards. When no
other card is left, the stage fails and the run stops there.

## Choose local or network material

Every explicit source has a transcript `phrase` (or `trigger`) and an HTTP(S) URL used as its stable identity and caption.
Add one local `html` or `screenshot` path to use offline material. If neither is present, Rushes captures the URL from
the network. Directly spoken HTTP(S) URLs are network sources.

```toml
[cards]
enabled = true
tilt_deg = 4.5
min_s = 3.0
max_s = 6.0
accent = "#e7c85b"
sources = [
  { phrase = "the field note", url = "https://example.com/notes/field", html = "sources/field.html" },
  { trigger = "on the repository", url = "https://example.com/repo", screenshot = "sources/repo.png" },
  { phrase = "the release notes", url = "https://example.com/releases" },
]
```

Profile paths are relative to the profile file. `cards` in `edits.json` takes `{url, phrase}` or `{url, trigger}`
only: a source with a local `html` or `screenshot` belongs in the profile. Local material paths are not GUI safe-set keys.

Each match stays inside its sentence and lasts at most `max_s`. A sentence shorter than `min_s` gets no card. The take's own screen recording is never turned into a
source card. The registered card box makes later graphics and camera moves avoid it. The card itself keeps out of the
caption band (`captions.place = "band"`): it moves up, or shrinks into the room above the band, with a `decided`
event; the captions never move for it.

## Local capture

A local HTML card opens from `file://` in a fresh Chromium context with JavaScript and service workers disabled.
Rushes parses the page without walking its directory and permits only the HTML file and the bounded set of referenced
stylesheets, images, SVGs, and fonts whose resolved paths remain inside that file's folder. Host/UNC file URLs,
dotfiles, unreferenced files, paths outside the folder, network URLs, and unsupported extensions are refused.
Resource-hint links are removed before loading.

The browser gets none of your environment's keys or proxies. It has QUIC, WebRTC, DNS prefetch, preconnect,
speculative loading, and direct network resolution disabled.
It is pointed at a closed loopback proxy. On Linux Rushes also tries a user and network namespace; if namespaces are
unavailable, local capture continues behind the closed proxy and records that fallback warning in the card reason.
On non-Linux systems local capture uses the same closed-proxy containment and records the warning. Local HTML remains
available off Linux.

A supplied screenshot is validated and copied locally. Because it has no DOM text positions, its marker sweeps along
a deterministic strip near the lower edge. Screenshots never launch Chromium.

## Network capture and containment

Network capture is experimental, Linux-only, and disabled unless `cards.enabled = true`. A cache miss on another
platform is skipped with `network capture needs Linux in this release`; local HTML and screenshot cards still work.

Chromium runs without a usable network path inside a user and network namespace, behind a closed proxy, under a
subreaper supervisor that kills and reaps the worker's descendants. Chromium never fetches a page itself. Each HTTP
request is handed to the Python h11 transport, which resolves DNS in a killable child, accepts only effectively global
unicast addresses and ports 80/443, pins the socket to the validated address, revalidates every redirect hop, and sends
only identity encoding. Request credentials and response cookies/authentication headers are stripped; resource hints
are removed before fulfillment.

Each response, including raw framing and headers, is limited to 5 MB; all responses for one card share a 15 MB budget.
Resolution, fetching, navigation, bounded DOM inspection, and the screenshot share a 30-second wall-clock deadline.
A successful capture is cached by query- and fragment-free URL plus date. A page whose cited phrase cannot be located
is skipped instead of drawing a misleading highlight.

## Review and outputs

Rejecting a card writes a `{url, t, hide}` veto while preserving its source mapping. The stage writes `work/cards.json`,
local captures and alpha clips under `work/cards/`, daily network captures in the user cache, and registrations in
`work/overlays/cards.json`. The edits, feedback, and review-pack flow is the same for local and network cards.

## Pages in the storyboard

[Show a page](../how-to/gui.md#show-the-page-you-talk-about) opens an address with the same capture and the same limits
(`rushes.pages`). It differs in this: the page may be dark or light, a cookie notice is hidden (nothing is pressed; a box goes only when every sentence, link and button in it reads like a part of the notice, else it stays and `notice_left` says so), and a
picture or style sheet that is refused is left out instead of refusing the page. What the page sent is kept in
`_rushes/.pages/`, and the part you choose is drawn from it again without the network, sharp at the video's size. The `broll` step
shows it as a full picture.
