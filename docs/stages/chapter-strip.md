# chapterstrip

**Layer:** picture, after graphics and before captions. Off by default (`[chapters] strip = false`).

## What it does

Shows each output chapter as a small label for `chapters.strip_duration` seconds from that chapter's start, with a
0.2 s eased alpha fade on each side. Consecutive chapters with the same normalised title merge. The cut supplies the
specific plan title and output time in `work/edl.json`. When the cut drops the chapters (fewer than
`plan.min_chapters`, or too close together), there is no strip.

The strip is rendered as a transparent still with the bundled font, then registered in
`work/overlays/chapterstrip.json` at z 25. The normal overlay compositor draws it. It never enters the caption band (the fixed strip the captions keep for
the whole video, `captions.place = "band"`): a label that would is slid beside the band or lifted just above it, with
a `decided` event. It needs no graphics engine and makes no network call.

The strip is absent while a base-layer B-roll insert, a designed card, or another full-frame overlay is active. On a
screen layout it prefers `strip_screen_corner` in the lower third, keeps clear of the caption band, and tries the other lower
corner, then the top ones, when a camera overlay occupies that space, keeping clear of browser/application chrome. Profiles targeting
Shorts do not create it, and the derived `shorts` stage does not carry a long-form strip into a vertical clip.

## Profile keys

```toml
[chapters]
strip = true
strip_duration = 3.5
strip_corner = "top-left"         # camera-first layouts: any of the four corners
strip_screen_corner = "bottom-left" # bottom-left, bottom-right
strip_style = "pill"       # pill, plain
```

`pill` uses a translucent dark surface. `plain` uses light text with a soft shadow. Both are understated and use
title-safe margins, but the text is on the cards' type scale: 34 px at 1080 lines (scaled with the height), above
the lower third's second line and qa's `overlay_text_size` floor (`qa.min_text_px`, 30). Each overlay records its
size (`text_px`).
