# captions

**Layer:** picture

## What it does

The standard running caption is one line of bold text. Spoken highlights normally start at the aligned word time.
After a gap of at least 60 ms, Rushes listens for the voice rising out of quiet before the first letter.
The highlight can start up to 250 ms earlier, within the same edit piece. If the word opens a cue, the cue
can start earlier too. Cut points and the word times in `words.json` and `words_out.json` stay unchanged.
The light stays on a word until the next one starts, or until the caption goes, so it never blinks; the line never moves. A crisp dark edge separates both colours from the picture.
Rushes uses the brand accent when it is bright on the outline (4.5:1) and plainly another colour than the text, otherwise it
adjusts lightness. It never darkens a yellow to raise its contrast with white text: that turns it into mustard.
At 1920×1080 the line centres near 84% of frame height, with a 4.2 px stroke. At 1080×1920 the centre is near 68%,
with a 5.4 px stroke. The portrait taste uses 18 characters, size 0.056, position 0.708 and outline 0.05.
The renderer measures the whole line once and fits wide text within 68% of landscape width or 80% of portrait width.
The same scale applies to every colour change. Set `captions.lines = 2` for balanced rows.
When a cut leaves several zero-duration tokens at one instant, they share one highlighted frame.

The stroke widths were measured with bold Inter rendered over white, dark grey and diagonal stripes,
then downsampled to a 390 px wide phone view. For near-white glyph edges, the darkest neighbour
within two pixels had to reach 3:1 contrast for at least 95% of samples. At 0.1 px increments the
first passing strokes were 2.6 px landscape and 1.9 px portrait. The defaults are wider, because on real sky those were
still faint. These are source pixels.

Maps the transcript words onto output time, groups them into readable caption chunks, and writes three things: a styled ASS file that `render` burns in, and SRT and VTT tracks for platforms that take separate captions. It also runs a lint pass (line length, lines per cue, reading speed) and reports the results for `qa`.

`captions.mode` selects `running` (that full-caption path, unchanged), `emphasis` (sparse spoken-word cards), or `off`.

## Caption languages

Check the [recording language](../how-to/languages.md) before adjusting the captions. Outside confirmed
English, running captions retain the original punctuation, letter case and word joins. They show whole cues
even if a style requests sparse emphasis or one word at a time. Separate word colours are disabled for
Arabic and Hindi, and when the times or letter boundaries cannot support them.

Rushes measures the shaped line and uses Unicode line breaks, sentence punctuation and pauses. When a word
is too wide, it can wrap between whole letter clusters. A phrase with only one timestamp can use extra
rows to keep every letter on screen. Check the preview if Rushes warns that it needs more lines.

Burned captions normally use a brand font or bundled Inter. Instrument Serif, Anton and Abril Fatface
also come with Rushes. For Arabic, Hindi, Japanese, Korean and Chinese, Studio offers a verified
[Noto font pack](../models.md#caption-fonts). If the letters cannot be drawn together, Rushes warns and
keeps the separate subtitles. With both subtitle formats disabled it stops so you can enable one.

## Status

**Full.** Chunking rules, ASS styling, SRT and VTT, the lint report and placement (below) are done.

## Emphasis mode

`captions.mode = "emphasis"` scores deterministic candidates from the edited `work/words_out.json`: every numeric
token with a neighbouring word (including `%` and `x` suffixes), number/unit pairs, superlatives, opinion/problem
markers, repeated content terms, the plan's topic keywords, and optional
`work/salience.json` terms with their reasons. It takes at most `captions.emphasis_max_per_min` (2 by default), keeps
starts at least `captions.emphasis_min_gap` (20 s) apart, and leaves out graphics cards and B-roll unless
`captions.emphasis_overlays` is true.

Before selection, ASR variants `24 -7`, `24-7`, `24 7` and `twenty four seven` become the timed quantity `24/7`.
Cleanup removes sentence punctuation but keeps signs, decimal places and units, as in `−10%`, `.50%` and `2.5 mW`.
The card keeps a separate sign or unit with its number, including phrases like `minus five percent` and
`10 degrees Fahrenheit`. If the whole quantity needs more than three words, Rushes skips it. Review text must
also keep the quantity intact. See `captions.json` for the reasons Rushes skipped a phrase or a bare number.

Each selected card is an exact consecutive spoken echo (normally 2-3 words; canonical `24/7` may stand alone). It
starts on the first word, holds 1.0-2.8 s, and can reveal one word at a time with `captions.emphasis_build`. The look is
an opaque dark lower-third plate with fully opaque, 1080p-readable heavy Inter Bold (bundled under OFL-1.1; a configured
brand font still wins), fading only over 0.1 s at its edges, with exactly one keyword in
`brand_values.accent_color` (warm yellow `#FFD34D` when no brand accent is configured). Placement stays above the
running-caption baseline and out of the busy centre. No model is needed for selection; any future
model ranking or phrase proposal must pass the same exact-substring validator before it can affect a card.

Cards are caption review decisions with their deterministic reason. Rejecting a `caption:` decision writes the normal
caption `hide` edit and vetoes that card on the next run. Their time and box are also registered in
`work/overlays/captions.json` with `layer = "caption"`; this is metadata for review/coordination, not a second clip for
the renderer to composite. Emphasis cards use the normal placement candidates to stay clear of faces, floating
camera overlays and graphics with `captions.place = "auto"`; with the default band every card keeps the emphasis
baseline and the others keep out of its band. The baseline drives both the ASS event and registered box.

`captions.mode = "off"` writes the empty burn-in ASS file but removes SRT/VTT tracks, including stale tracks from an
earlier mode, so publishing cannot mistake an empty caption track for an upload.

## Placement

**The caption band (default, `captions.place = "band"`).** Captions keep one fixed position.
Every cue sits on `captions.position` (clamped above a vertical platform's bottom UI), centred, so captions never jump when
a lower third or a camera card appears. The one exception is a B-roll clip with something of its own under the captions (below). The band is the box the widest possible cue can
draw there: `captions.lines` rows of `captions.max_chars` characters at `captions.size`, plus the largest outline,
shadow, halo or box padding. With the shipped keys that is about 0.80-0.90 of the frame height, inside
title-safe; in emphasis mode it is the emphasis card's box, on `captions.position` but never lower than 0.86 of the height. The band is reserved:
no other element may enter it. Lower thirds, link, chapter and end cards, stat callouts (graphics), the chapter
strip, the camera card and source cards move instead: beside the band if they fit there, else lifted to sit just
above it, else (source cards) shrunk into the room above it, else left out with the reason. Each move is a `decided`
event of the stage that made it. In emphasis mode the band only has to be clear while a card shows: with
`captions.emphasis_overlays = false` the cards are timed around graphics and source cards, so those keep their own
anchors and only the chapter strip and the camera card keep out of the band. While spoken words are set as large type ([spoken type](spoken-type.md)) the burned line steps aside. The next line waits until the last large word has left. If it highlights each word, it returns with the next spoken word. The SRT and VTT files keep every cue. The optional halo follows picture brightness. A cue that an overlay
enters anyway (one forced by an edit) keeps its place with a warning, and qa gate `caption_band` fails the run:
every cue's baseline must be the band's within 2 px at 1080p (scaled with the height), except cues raised clear of what a B-roll clip shows, and no overlay box may enter
the band while a caption shows. `work/captions.json` records the band (`placement.band`: `x`, `y`, `w`, `h`,
`baseline`). Code: `rushes.caption_band`.

**A named place ("put the captions at the top").** The top, middle and bottom are thirds of the picture. Rushes looks
at every caption of the last edit and the face on screen with it (after cuts, camera moves and layouts) and takes the
line nearest to the usual height (0.2, 0.55, 0.879) that no caption touches a face on, forehead and hair included,
for at least 98 % of the time, inside 5 % margins and above the buttons of the upright platforms. It also keeps clear
of the camera picture; cards are avoided when there is a line for that, else they move aside. When somebody leans in
for a moment (up to 15 % of the time) the line is still used and the answer says so. Otherwise the place is refused
with the nearest one that works. In an upright close-up no line may be clear; then the place that covers least is
used. Code: `rushes.caption_faces`. qa gate `captions_clear_of_faces` measures the result.

**Captions that move (`captions.place = "auto"`, the older rule).** Nothing is reserved; each cue is placed on its own, in output time. Candidates are the default baseline (`captions.position`), then `captions.candidates` in order. The first candidate whose box is clear wins:

1. clear of every face box (the `analyze` face track, mapped to output time) and of every overlay box registered by other stages (`work/overlays/<stage>.json`: camera picture-in-picture, graphics) that is active during the cue;
2. not on busy UI: the share of strong-edge pixels of the base picture behind the box is at most `captions.busy`. The rule applies only to confirmed screen pieces and is skipped while a face is visible. If every clear candidate is busy, the first clear one is used (faces and overlays matter more than a busy backdrop).

Over a B-roll span (`work/broll.json`) the B-roll is the content, so a cue that touches a span keeps the default baseline, busy or not. Only text in the clip, or the drawing of a chart or map, moves it up (below). If an overlay (the speaker's card) blocks the centred cue, the cue steps sideways clear of it, inside a 5% side margin. If no step clears it, it rewraps narrower onto one more row and steps again. If nothing clears it, it stays centred at the bottom with a warning. `placement.cues` marks such cues `over_broll`, with `cx` (the centre, share of the width) and `wrap` (the narrower line length) when they moved.

If no candidate is clear, the least-overlapping one is used and a warning is written to `work/captions.json` (`placement.warnings`) and shown by `qa`. When the mean luma behind the chosen box is above `captions.halo_above`, the cue gets the halo style: a wide, soft, dark glow instead of the plain outline (never a box). Captions stay the last burned layer. The default halo threshold of 255 disables the effect. `captions.box` adds a translucent box for busier footage. `captions.place = "off"` keeps every cue at `captions.position`.

The picture probe samples the picture under the captions at 320 px wide: the main rush (2 frames a second, at each cue's middle) and, while a B-roll span shows, its rendered clip (`work/broll/span-*.mkv`, near the cue's start, middle and end, since a clip's graphics change while the cue shows). Without any picture it is skipped (faces and overlays still apply).

**Clear of text inside the B-roll.** A B-roll clip often carries its own text where the captions sit: an animated map's year counter and timeline, a chart's axis values, a legend. Covering it hides what the viewer needs to read the picture. When tesseract is installed (the program, and the `ocr` extra that calls it), the captions stage reads the lower part of each B-roll clip (up to 6 frames, about one a second) and, for a span whose text meets the captions' columns, raises every cue over that span to one baseline just clear of the text (by at most 20% of the frame height and never into an overlay or [large spoken words](spoken-type.md)). A lift that lands on more of the clip's text above (a chart's legend or data labels over its axis) rises again until none meets it (#694). This is the usual place; where such a lift is not possible, it is the bottom.

Then the stage looks at what is under the captions there (#433): more of the clip's text (headlines, lines that only show in a larger part of the picture) and, under captions that were raised, also something drawn on a ground of one colour (letters nobody could read, a half-filled bar, buttons; thin lines right across do not count) or, where a face finder runs, a face. Under captions at the bottom, drawings are looked for only over a chart or map (below) and faces are not. If there is something, the cues that lie within the span go together to the first place that is surely clear: up to 20% higher, else at the top. Surely clear means that the clip shows nothing at all there while the caption is on screen: no text, no overlay, no spoken words that still stand there as large type, no letter, sign or texture in any of the three colour channels (a red title on a blue sky is not to be seen in gray), only a smooth ground and thin level lines. And no face: the face finder (the `face` extra and its model, `rushes models fetch --core`) looks through the clip four times a second; without it the place must show one flat colour. With no such place, or any doubt, the captions take the usual place, with a warning that says what is there and what was at the top (no warning when only the drawing of a chart or map is under them: `slot_why` says so). So they never go onto text that the usual place keeps clear. A cue that runs on over the speaker, or shows while the clip fades in or out over the speaker, always takes the usual place, and so do captions over a clip longer than 100 s. On a photo, a large figure low in the picture that the text reader misses is still not seen. Code: `rushes.broll_room`. `placement.cues` records for every cue the chosen `slot` (`bottom`, `lifted`, `top`, or `moved` with `captions.place = "auto"`) and the reason, `slot_why`. Tokens are kept only when they read as type: at least 50% OCR confidence, a type-sized height, and either a neighbour on the same row or 75% confidence, so map and cloud textures do not count. Headlines count too: type from 6 % to 35 % of the frame height that reads with 75% confidence and, alone on its row, is a figure ("7", "2.4"; not a single 0 or 1, which a ring or a pole reads as too) or has three letters; they are looked for in a taller part of the picture and in a smaller copy of it too, where the reader finds large type better; what it finds in the lower part alone always counts. `placement.text_probe` says how the clips were read (`"none"` without OCR: nothing moves), `placement.text_lifted` counts the raised cues, and each cue over B-roll records `text_overlap` (the share of its box over the clip's text). qa gate `caption_broll_text` checks it. Code: `rushes.broll_text`.

**Scrim over busy detail (`captions.scrim`).** A B-roll clip can carry its own graphics in the caption band (a year counter, a timeline axis, a chart's labels); the caption's glyphs would sit on them. With the optional `captions.scrim = "auto"` a cue whose box holds detail (strong-edge share above `captions.scrim_busy`, 0.12; a speaker's band measures about 0.05) gets a scrim: a soft, rounded, dark box (`captions.scrim_opacity`, 0.55, in `brand.outline_color`) drawn behind the text on its own layer. Back-to-back cues with a scrim share one, so it never blinks between them. The baseline never moves. `"always"` puts it behind every cue, `"off"` never. `placement.cues` records each cue's measured `busy` and its `scrim` opacity, `placement.scrim` the count. Code: `rushes.caption_scrim`.

**Clear of what a data clip draws.** Over a chart or map on a flat ground (declared `kind = "data"`, or full of fine detail) the same three places are tried against what the clip draws as well: bars, areas and coloured curves, in any of its sampled frames; thin gray grid lines do not count. The first place clear of the clip's text and of its drawing is taken (`lifted = "broll_data"`, counted in `placement.data_lifted`, or `"broll_text"`, counted in `placement.text_lifted`, when the clip's text was under the caption too); when there is none, the captions take the usual place, clear of the clip's small text where they can be. A picture without a flat ground (footage, a map that fills the frame) has no free place. This needs the same text reader: without it a title at the top would go unseen, so nothing moves. Code: `rushes.caption_colour`.

**A highlight that can be read.** A gold word on a yellow bar is a yellow patch with a thin dark line round it. So every colour a caption paints words in (the spoken word, marked words) is measured against the picture under the caption: where a word-sized part of it has nearly the same colour (35 % of the part within 0.11 in Oklab, 0.14 on a vivid ground, after the scrim or box behind it) and the plain text colour stands out clearly better there (at least 1.8 times as far away), that caption keeps the plain text colour for all its words. Their times stay as they are. On cream, wheat or sand white is only 1.1 to 1.6 times as far away as gold, so the highlight stays. The caption also stays plain where the picture is busy and the highlight has less contrast than `qa.caption_legible_contrast`. With `captions.place = "off"` nothing is measured. `placement.cues` records `highlight = "plain"` and what was measured (`highlight_why`), `placement.highlight_plain` the count. qa gate `caption_legibility` measures the same on the burned captions.

**English text corrections** run before the words become cues.

- **Names** are spelled the way the run shows them (`rushes.vocab`). `transcribe.vocabulary` and `lint.proper` are
  trusted. Names in the title, the cards, the callouts, the B-roll phrases, the plan's topic and the text read in the
  B-roll clips (below) are guesses: they replace only words with the same letters that cannot be an ordinary phrase
  ("ice sat" becomes ICESat; "El Nino" becomes El Niño; "salt" never becomes SALT). A word that sounds like a name but
  has other letters ("voyages" for Voyager) is not changed here; listing the name lets the recogniser hear it.
  Earlier, [transcribe](transcribe.md#camera-signs) can use repeated camera signs to correct a name by sound in
  the shared transcript. Set `transcribe.sign_names = false` to turn that off. Manual cue edits still win.
- **Commas** the recogniser wrote for a pause go (English): after a word the sentence cannot stop on ("the, changes
  in, aerosols"), and inside the same halting phrase. Commas of lists, clauses and asides stay.
- **Capitals** inside a sentence go (English) when the word is no name: a function word ("All", "Other") or one the
  transcript mostly writes small. A noun it only ever writes with a capital is left alone.
- **A word broken off and said again** ("a fi- It's the fifth") is shown once, whole, with
  `captions.clean_repeats = true`. The default `false` shows every word that is heard, except a filler sound the cut
  had to keep and a broken-off word that the approved storyboard does not show. A broken-off "not" that is heard is
  always written. The cut lists the hidden words in `caption_dropped_words`.
- **A broken-off word nobody said** is left out whatever the style: the recogniser sometimes writes a stumble ("a fi-
  Fifth") that is not in the sound. It goes only when the letter model of the [word aligner](transcribe.md) hears
  nothing of it and the sound has no time for it: less than 0.12 s of voice between the words around it, or 0.24 s when
  the short word before it was not heard surely. A word before it that is drawn out ("aaa fifth") does not count as
  time, unless the fragment starts with the letter that word ends in ("a a- apple"). A word before a long dash ("of—")
  and an everyday little word ("of", "a", "I") before a hyphen, unless the next word begins with it, are no fragments:
  they stay (`captions.clean_repeats = true` may still take a hyphened one for a word said again). Without the aligner nothing is known about it and it stays. A real false start stays, or is cut with `cut.false_starts`.
- **Words of a cut sentence** that the lead or tail of a kept one still holds (`stray_words` in the EDL) are never shown.

## Why this tool

- **pysubs2** (MIT) writes ASS. **libass** (ISC) burns it through the ffmpeg `ass` filter, so there is no browser or extra renderer.
- The English rules use [phrase and punctuation lists](../../src/rushes/caption_english.py) to group the words.
  - a cue ends at a sentence end or at a natural pause longer than `captions.pause_split` (0.5 s). A sentence start
    is a hard break too where the recogniser left out the full stop: a capitalised opener ("clear effects | And
    people"; function words only, never a name or "I") or a sentence the transcript (`work/sentences.json`) ended on a
    long pause the cut has since shortened. Two sentences never share a cue unless the cue could not be shown
    otherwise (the second starts within a flash of the first); a repeated word before the opener ("and And") moves
    with the sentence it restarts. A gap across a
    cut is the editor's, not a pause, and splits a phrase only when it is longer than 1.2 s (a silence left in the
    edit).
  - even when the text fits, the planner aims to show each word at most a second before it is spoken. It prefers
    pauses and repeated list openings ("in town | in the fields | in the hills"). Both parts need enough time for
    the minimum duration, reading speed and gap. If there is no clean break with that much room, the words stay
    together and some can appear earlier;
  - a sentence that does not fit splits at punctuation first (a semicolon or colon, then a comma), then before a
    clause opener ("colder | and so we've", "but", "because", "which", ...), then before a phrase opener (a
    preposition, a subject or a relative "that": "those impacts | in heat waves"), then at the widest pause (a breath over 0.15 s, or an edit cut whatever its gap, so trimming the cut never moves the split), then
    near the middle, preferring balanced halves over tiny fragments. Both rows of a two-row cue break the
    same way (comma first, never after a function word);
  - a line is longer than `max_chars` only after a forced merge (below);
  - a cue never ends on a dangling function word (a preposition, article, conjunction, auxiliary or pronoun: "of",
    "the", "to", "and", "was", ...) unless it ends the sentence, and never starts on a verb particle after an
    unpunctuated break ("finding | out"); the word moves to the next cue (`DANGLING` and `PARTICLES` in `rushes.caption_english`);
  - tiny or function-word-only chunks join a neighbour; when the joined text no longer fits the lines, the pair is
    re-split at its best phrase break instead, so a lone word such as "We" (left behind when the auxiliaries after it
    moved on) reads with the phrase it belongs to and never flashes on its own. The same holds for a one-word cue the
    reading rules find too short to read. qa (`caption_timing`) fails a one-word cue under `min_duration` that does
    not end a sentence, flagged `short` or not;
  - a cue holds for a beat after its last word and never overlaps the next cue.
- Then the reading rules (Netflix / BBC subtitle practice) time every cue:
  - a cue lasts at least `captions.min_duration` (0.5 s) and at most `captions.max_duration` (7 s); a longer chunk is
    split after punctuation or at its widest pause;
  - consecutive cues are at least `captions.min_gap_frames` (0) output frames apart; a gap under 0.5 s closes to exactly
    that (chained cues). Cue times snap to the output frame grid, and the ASS event edges are written frame-exactly
    (a whole centisecond 2-12 ms before the frame time), so libass shows exactly the planned blank frames at any rate
    up to 60 fps (tested by rendering at 24, 29.97 and 60 fps). The gap is for cue files and bare text: where two
    chained cues both sit on a scrim, the burned-in words stay until the next ones, so the plate is never empty;
  - reading speed is at most `captions.max_cps` (28 characters per second, spaces counted). A cue extends into the gap
    after it to meet its minimum and its reading speed; when the gap is too short it merges with the neighbour across
    the smaller pause, if the merged text still fits the line limit, the pause is under 1.2 s, the two are not two
    sentences (the cue reads slightly fast instead) and no cut lies between
    them (a join between pieces is a hard edge, and a cue whose words straddle a cut never asks for a merge, so
    trimming a cut regroups only the cues at that cut; output word times are kept to the microsecond so a piece shifted
    by a frame decides every threshold the same way);
  - a cue never starts more than `captions.max_late` (0 s) after its first word. When a cue's minimum would push
    the next one later than that, it gives way instead: it ends early and is flagged `short` if that takes it under
    the minimum. So lateness never builds up over a run of short phrases or jump cuts;
  - with a positive lateness allowance, a cue avoids showing a sliver over the picture before or after its own: a B-roll span's start or end (at the middle
    of its crossfade) up to 0.35 s after a cue starts delays the cue to the change (within `max_late` of its first
    word), and one up to 0.35 s before a cue ends ends it there. A cue that spans a change with more on both sides
    stays (one phrase over both pictures). qa fails a remaining flash over the wrong picture (`caption_picture`);
  - every cue ends by the edit's runtime (cues near the end move earlier, keeping their gaps), so none is lost past
    the last frame;
  - when no rule can fit a cue, the speech itself is faster than the limit: the cue keeps its words and is flagged
    `fast` in `captions.json` (`late` when it starts more than a frame after its first word). qa lists flagged cues,
    warns about fast ones in plain words (`notices`, never a failure) and fails unflagged violations (`caption_timing`).
  - no cue is ever shown for less than 0.25 s, even one flagged `short` (only an edit shorter than that shows its cue
    for the whole edit). A phrase that starts too soon after the previous one to be shown on its own (within
    `min_gap_frames` + 0.25 s inside a piece; across a cut or at the end, only when it would otherwise flash or push
    the next cue too late) joins its neighbour. A single-line cue scales to fit even when a long word or
    a forced merge exceeds the character target. With two lines, a forced merge can use extra rows.
- Static cues fade in and out only at the ends of a chain.
- A word is captioned only when at least half of it lies inside kept pieces (its times are clipped to the kept part), so captions follow the cut and a mostly-cut word never leaks in. A word that starts a sentence after a cut gets a capital letter.
- Spoken highlighting writes one ASS event per word state and marks the active word by colour only (`accent_color`),
  at the same weight: a bold active word is wider and would shift the centred line on every word.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| HyperFrames caption blocks | Apache-2.0 | Roadmap option for animated styles (needs Node). |
| pycaps | MIT | Early-stage; watch list. Install from git, not PyPI (the PyPI name is a different project). |
| Remotion captions | Source-available | Plugin only. |

## Profile keys it reads

`[captions]`, `brand_values`, `render.width`, `render.height`, `platforms`, `[face]` (the face finder for B-roll clips), `qa.caption_legible_contrast`, `models.auto_fetch_core`, `transcribe.language`, and for the names `transcribe.vocabulary`, `lint.proper`, `package.title`, `graphics.title_card`, `graphics.lower_third`, `graphics.end_card`, `graphics.end_screen`, `graphics.callouts` and `broll.inserts`. Also reads `work/analysis.json`, `work/ingest.json`, the main rush and every stage's overlay file.

| Key | Default | Meaning |
|---|---|---|
| `captions.mode` | `"running"` | `running`: full readable captions; `emphasis`: sparse exact-word cards; `off`: no captions. |
| `captions.burn` | `true` | Burn captions into the master (read by `render`). |
| `captions.clean_repeats` | `false` | `true`: a repeated short word (English), a restart or a broken-off word that is still heard is written once. |
| `captions.style` | `"clean"` | Both styles use spoken highlighting by default. |
| `captions.highlight` | `"spoken"` | What the running captions emphasise. `spoken`: the active word stays lit until the next word or the end of the cue. `keywords`: the `accent_numbers` / `accent_words` marks. `both`: the active word plus the keywords in `keyword_colour` (an active keyword shows the active colour). `none`: plain lines. Colour only, so the centred line never reflows. `auto` follows `style` (highlight = spoken, clean = keywords); in Shorts it always follows the speech. A value you set applies to Shorts too. |
| `captions.animate` | `"none"` | How each burned-in caption enters: `none` (no motion), `fade` (a slow 250 ms fade-in, for a calm documentary), `pop` (from 80 % scale to full in 120 ms), `bounce` (from 70 % past full and back in 220 ms, playful) or `rise` (up from 0.6 font sizes below its baseline while it fades in). A running cue animates once as it appears; the active word then only changes colour. With `show = "word"` every word enters on its own. |
| `captions.case` | `"as_spoken"` | Letter case of the burned-in text: `as_spoken`, `upper` or `lower`. Placement measures the text in that case; `captions.srt` and `captions.vtt` keep the words as spoken. |
| `captions.show` | `"cue"` | `cue`: the whole phrase. `word`: only the word being spoken, one at a time on the highlight times (big kinetic type for vertical videos; keywords keep their accent colour). Cue timing and the cue files do not change. |
| `captions.keyword_colour` | `""` | `highlight = both`: the keywords' colour (`#RRGGBB`); empty = a light tint opposite the accent colour. |
| `captions.max_chars` | `32` | Maximum characters per caption line. |
| `captions.lines` | `1` | Lines per caption (1 or 2). |
| `captions.size` | `0.078` | Font size as a share of the frame height. |
| `captions.position` | `0.879` | Baseline of the last line as a share of the frame height from the top. |
| `captions.place` | `"band"` | `band`: every cue at `position` and the caption band reserved (other elements move); `auto`: faces, overlays and busy UI steer each cue; `off`: fixed at `position`, nothing reserved. |
| `captions.over_faces` | `false` | `true`: captions may cover a face at `position`; qa gate `captions_clear_of_faces` only warns. |
| `captions.candidates` | `[0.82, 0.7, 0.16]` | Alternative baselines tried after `position`, in order (`place = "auto"` only). |
| `captions.busy` | `0.06` | Share of strong-edge pixels behind the caption above which a spot is busy UI. |
| `captions.halo_above` | `255` | Mean background luma (0-255) above which the halo style is used. |
| `captions.scrim` | `"off"` | `auto`: a soft dark box behind a cue over busy detail; `always`: behind every cue; `off`: never. |
| `captions.scrim_busy` | `0.12` | Strong-edge share in a cue's box above which `auto` draws the scrim (and qa checks its contrast). |
| `captions.scrim_opacity` | `0.55` | The scrim's opacity. |
| `captions.outline` | `0.05` | Outline width as a share of the font size. |
| `captions.bold` | `true` | Bold captions (the whole line; the highlight style still changes colour only). |
| `captions.shadow` | `0.0` | Soft drop shadow depth as a share of the font size (0 = none). |
| `captions.box` | `0.0` | Opacity of a translucent dark box behind each line (0 = none; the halo is then not used). |
| `captions.srt` | `true` | Write `captions.srt`. |
| `captions.vtt` | `true` | Write `captions.vtt`. |
| `captions.max_cps` | `28.0` | Maximum reading speed in characters per second; enforced by extending and merging cues. |
| `captions.min_duration` | `0.5` | Shortest cue (s). |
| `captions.max_duration` | `7.0` | Longest cue (s). |
| `captions.min_gap_frames` | `0` | Smallest gap between consecutive cues, in output frames. |
| `captions.pause_split` | `0.5` | A pause longer than this (s) ends a caption phrase. |
| `captions.max_late` | `0.0` | Longest a cue may start after its first word (s). |
| `captions.accent_numbers` | `false` | Running captions, highlight = keywords or both: numbers (a digit or a number word) in the accent colour. |
| `captions.accent_words` | `[]` | Running captions, highlight = keywords or both: phrases in the accent colour wherever a cue holds them whole. |
| `captions.emphasis_build` | `false` | Reveal an emphasis phrase one spoken word at a time. |
| `captions.emphasis_overlays` | `false` | Allow emphasis cards during graphics cards or B-roll. |
| `captions.emphasis_max_per_min` | `2.0` | Maximum emphasis cards per edited minute. |
| `captions.emphasis_min_gap` | `20.0` | Minimum seconds between emphasis-card starts. |
| `brand_values.*` | from the brand file | `font`, `font_dir`, `text_color`, `outline_color`, `accent_color` style the captions. |

For vertical frames, a platform profile's `safe_bottom_px` moves the caption position up so it stays clear of the app's interface.

## Inputs and outputs

- Input: `work/voice.wav` (when available for spoken highlights), `work/edl.json`, `work/transcribe.json`, `work/words.json`, `work/analysis.json` (faces), `work/ingest.json`, `work/overlays/*.json`; emphasis mode also reads `work/plan.json` and optional `work/salience.json`.
- `work/words_out.json`: `{schema, words: [[start, end, text]]}` in output time.
- `work/captions.ass`: styled captions for burn-in.
- `out/captions.srt`, `out/captions.vtt`: caption tracks when the selected mode produces cues and the corresponding output is enabled; absent in `off` mode.
- When speech has a confirmed language, each track also has a copy with the full tag in the name, such as
  `captions.es-MX.srt` or `captions.es-MX.vtt`.
- `work/captions.json`: chunk count, lint notes, count of chunks ending on a function word, longest line, `cues` (output `t0`/`t1`, `text`, the first word's output start `word_t0`, source words `w0`/`w1`, `flags`; emphasis cues also carry exact `words` and `accent_i` for Shorts), `reading` (the rules used), `fast`, `late` and `short` counts, `placement` (mode, the reserved `band` with `place = "band"`, lifted and halo counts, warnings, each cue's baseline, style and box).
- `work/overlays/captions.json`: emphasis-card timing and boxes (`layer = "caption"`); absent in running/off mode.

## GPU and hardware

CPU only.

## How to drive it

```
rushes run <take> --taste talking-head --only captions
rushes run <take> --taste talking-head --set captions.max_chars=28 --set captions.lines=2 --only captions render
rushes run <take> --taste short-vertical --set captions.style=highlight --only captions
rushes run <take> --taste talking-head --set captions.mode=emphasis --set captions.emphasis_build=true --only captions render
rushes run <take> --taste talking-head --set captions.burn=false --only render
```

Fix one misheard word in every caption by adding it to `lint.proper` in the taste (heard spelling in small letters -> right spelling) and running again: `transcribe` reads that key.

## How to update the tool

Registry ids: `pysubs2-libass`, `pycaps` (watch), `hyperframes` (roadmap).

```
rushes deps check pysubs2-libass
rushes deps bump pysubs2-libass
```
