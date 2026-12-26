# Why the stages run in this order

An edit is a stack of decisions: which words stay, what the picture looks like, what goes on top of it, and what is
cut from it for other places (a thumbnail, a Short). If a later decision has to work from an earlier one's flattened
result, its options are limited. A thumbnail picked from a frame with a lower third burned in has to be cropped around
the card. A vertical Short cut from the finished 16:9 master carries captions sized for the wrong screen.

So Rushes keeps the picture **layered** for as long as it can, and makes every output from the layers. This page
explains that rule, shows the stage graph it produces, and lists what each stage reads. The order itself is not a list
someone maintains: it is derived from what each stage declares it reads and writes (`needs` and `writes` in
`@stage(...)`, [ADR 0020](../design/adr/0020-stage-graph-and-placement.md)), and tests check the declarations against
real file access.

## The rule

1. **One clean, layered picture.** The source rushes are never modified. The picture plan (exposure, LUT, denoise,
   fit, in `work/picture.json`) is a filter plan applied when pixels are read, not a baked copy. The matte, depth and
   face tracks are their own files. Each overlay (b-roll, cards, camera card, graphics, chapter strip) is a separate
   clip with its timing, placement and z-order in `work/overlays/<stage>.json`. Captions are a subtitle file
   (`work/captions.ass`) burned in last.
2. **Derived outputs compose from the layers.** Thumbnails, Shorts, vertical reframes, cards and the end screen pick the
   layers they want and place them for their own frame.
3. **The final composite is a leaf.** `out/master.mp4` has everything burned in. Only `qa` reads it, to gate it. No other
   stage takes it as an input.
4. **Expensive analysis happens once, on the right source, and is reused.** The face track, scene cuts and screen
   activity come from `analyze`; the matte from `matte`; stages that need them read those files.

## The stage graph

Each arrow means "waits for". This is the graph with every picture stage switched on, with redundant arrows removed
(a stage that waits for `skin` also waits for everything `skin` waits for). `rushes status --json` lists a run's full
graph under `schedule.deps`.

```mermaid
flowchart TD
  subgraph source
    ingest --> analyze
  end
  subgraph words
    transcribe --> retakes --> plan
    plan --> cut
  end
  ingest --> transcribe
  analyze --> cut
  cut --> scan
  analyze --> picture
  subgraph layers["picture layers"]
    scan --> broll & cards & audio
    broll --> layout
    picture --> layout
    cards --> moves
    layout --> moves
    moves --> matte --> skin
    skin --> bokeh
    skin --> camoverlay --> graphics --> chapterstrip --> scenes --> spokentype --> captions
    audio --> sfx
    spokentype --> sfx
  end
  bokeh --> render
  captions --> render
  sfx --> render
  render --> qa
  subgraph derived
    package --> thumbnails
    shorts
  end
  graphics --> package
  bokeh --> shorts
  captions --> shorts
  audio --> shorts
```

In words:

- **Source.** `ingest` probes and syncs the rushes. `analyze` decodes each one once into a small proxy (5 fps, 960 px
  wide) and records face tracks, scene cuts and screen activity in `work/analysis.json`.
- **Words.** The edit is decided on the transcript before any pixel work: `transcribe`, `retakes`, `plan`, `cut`
  (`work/edl.json`). `scan` may then rewrite the EDL to remove secrets, so everything that reads the EDL waits for it.
- **Picture layers.** `picture` measures the exposure on the source and writes the plan. `matte` writes the subject's
  alpha. `skin` and `bokeh` change camera pixels, and the last one enabled writes the **mezzanine**
  (`work/mezz/<piece>.mkv`, lossless FFV1 by default,
  [ADR 0006](../design/adr/0006-words-before-pixels-mezzanine-captions-last.md)). `broll`, `cards`, `layout`,
  `camoverlay`, `graphics`, `chapterstrip`, `scenes` and `spokentype` each write overlay clips and register them. `captions` writes the
  subtitle file, placed around the overlays and the face.
- **Composite.** `render` reads the mezzanine (or the source pieces through the picture plan), lays the overlays over it
  in z-order, burns the captions in last, and encodes `out/master.mp4` once.
- **Gate.** `qa` checks the master.
- **Derived.** `package` writes titles and the description. `thumbnails` and `shorts` make their pictures from the
  layers.

## What each stage reads

The picture sources a stage can read, best first: the **source** rush (full resolution, untouched), the **mezzanine**
(source plus skin and bokeh, lossless), an **overlay layer** (one clip, with alpha), the **analysis proxy** (small,
for measuring only) and the **composite** (everything burned in).

| Stage | Pixels it reads | What it writes |
|---|---|---|
| analyze | source, decoded once to the 960 px proxy | face tracks, scenes, activity (`analysis.json`) |
| picture | 7 source frames at 480 px | the picture plan (`picture.json`), never pixels |
| cut | source frames beside a join, only with `cut.split_edits` (is the mouth closed?) | the edit list (`edl.json`) |
| scan | source frames, only with `scan.ocr` | redaction boxes, a possibly shorter EDL |
| moves | source frames at 960 px: of screens, and of the speaker beside each cut; OCR | camera moves (`moves.json`, `screen.json`) |
| layout | source, cropped on the face track | full-frame face clips (FFV1), refreshed from the mezzanine |
| matte | source, full size | alpha (`work/matte/`, FFV1 16-bit grey) |
| skin, bokeh | source (bokeh: skin's piece) and the alpha | the mezzanine (FFV1) |
| camoverlay | source or skin's camera piece, the alpha | the camera card clip (ProRes 4444 with alpha) |
| scenes | its own drawings and, for a paper panel, the camera and screen through the picture plan | lossless scene clips |
| broll, cards, graphics, chapterstrip | their own media and templates, no take pixels | overlay clips with alpha |
| captions | small pictures of the source and of the B-roll clips under the captions, the face track, the overlay boxes | `captions.ass`, placed clear of faces, cards and what a clip shows |
| render | mezzanine or source, every overlay, captions | `out/master.mp4`, the only lossy encode of camera pixels |
| qa | the composite (it is the gate), and source frames beside cuts to compare | `qa.json`, a contact sheet for people |
| thumbnails | source frames with the exposure plan applied, a still matte of their own, b-roll and screen frames as plates | thumbnail JPEGs |
| shorts | mezzanine or source pieces, every overlay re-placed for 9:16, captions made again for the vertical frame | `short_*.mp4` |
| package | none | titles, description, chapters |

Three points worth knowing:

- **Thumbnails never see a card or a caption.** They pick frames from the raw take (the whole take, not only the kept
  pieces, minus redacted spans), apply the same exposure correction as the master, and cut the presenter out with a
  high-resolution still matte. `graphics.json` gives them only the on-screen text, as headline ideas; `broll.json`
  gives them inserts to use as plates.
- **Shorts are rebuilt, not cut down.** A Short reads the same base picture the master was built from (on a screen +
  camera take, the speaker's camera layer rather than the screen, `shorts.base`), crops it on the face track, re-places each overlay for the vertical safe zones (leaving out the long-form chapter strip) and burns in
  its own vertical captions. Nothing from the master's 16:9 layout is inherited.
- **One lossy encode for camera pixels.** With the default codecs, the mezzanine, alpha, layout clips and render windows
  are all lossless (FFV1), so the delivery encode is the only lossy generation camera pixels go through.
  `render.mezzanine = "prores"` trades that for disk space.

## Why analysis runs on a proxy, and pixels on the source

Measuring needs far fewer pixels than making a picture. A face box, a scene cut or a motion score from a 960 px frame is
the same as from a 4K one, and decoding once at 960 px is many times cheaper. Every stage that **makes** pixels (matte,
skin, bokeh, layout, render, thumbnails, shorts) reads the source or the lossless mezzanine at full size and uses the
proxy's measurements only to aim. The picture plan is the same idea: exposure is measured once and applied as a filter
wherever pixels are read, so the master, the camera card, the layout clips and the thumbnails get the same correction
without a corrected copy of the take on disk.

## How the rule is kept

- `tests/test_stage_graph.py` derives the graph for several profiles and asserts that no stage except `qa` declares the
  composite as an input, and that no stage but `qa` waits for the render (`package`, `thumbnails` and `shorts` run
  beside it).
- `test_recorded_access_matches_declarations` runs the sample take under an audit hook that records every file each
  stage opens, and fails when a stage reads something it did not declare. A stage that quietly started reading the
  master would fail it.
- A new derived output should read the layers. If it seems to need the composite, it needs a new layer or a new field
  in an overlay manifest instead.

## What the audit changed

The audit behind this page ([#383](https://github.com/jordanallenlewis/rushes/issues/383)) found two gaps, both closed:

- Overlays are blended in 4:4:4, before the chroma is subsampled for delivery
  ([#386](https://github.com/jordanallenlewis/rushes/issues/386)).
- `moves` and `scan` decode their sampled frames in one ffmpeg pass per rush, and `moves` reuses the text `scan` read in
  a frame ([#387](https://github.com/jordanallenlewis/rushes/issues/387)).
