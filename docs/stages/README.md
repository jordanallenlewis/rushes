# Stage reference

Rushes turns raw footage into a finished video in ordered stages plus an explicit `publish` command. Each stage has one job, reads a fixed set of profile keys, writes named files, and is cached on exactly those inputs. Edit one key and re-run: only the stages that read it (and the stages downstream of their outputs) run again.

Every run writes to `<take>/_rushes/<profile>/`:

- `work/` holds intermediate files (transcript, edit list, audio, caption files).
- `out/` holds deliverables (master, captions, metadata, thumbnails, shorts, QA report).
- `state.json` records the status, cache key and timing of each stage.

`package`, `thumbnails` and `shorts` run beside the master and never read it, so a run whose `qa` fails can still
leave their files in `out/`. `rushes publish` refuses such a run.

## Index

"Full" means the stage does its whole job today. "Simple" means it works and is deterministic, and a stronger version is planned. Each page says what is still planned.

| Stage | Layer | What it does | Status | Page |
|---|---|---|---|---|
| ingest | source | Finds the media in the take, probes it, extracts the 48 kHz mono master audio, syncs extra files. | Full | [ingest](ingest.md) |
| analyze | source | Face track (face port) and screen activity per rush, shared by later stages. | Full | [analyze](analyze.md) |
| transcribe | words | Word-timed transcript and sentences (whisper.cpp, faster-whisper or a sidecar file). | Full | [transcribe](transcribe.md) |
| retakes | words | Flags dropped takes, false starts, pure filler and talk aimed at the editor. | Full | [retakes](retakes.md) |
| plan | words | Chapters and a topic line. | Simple | [plan](plan.md) |
| cut | words | Builds and validates the edit decision list; exports an editable timeline. | Full | [cut](cut.md) |
| scan | safety | Looks for secrets and personal data in what the edit keeps. | Simple | [scan](scan.md) |
| picture | picture | Plans layout, fit, denoise, LUT and grade. | Simple | [picture](picture.md) |
| broll | picture | B-roll inserts: short clips (a screen recording, a data animation) over the A-roll where their phrases are spoken; the voice goes on, the speaker can sit in the camoverlay card over them. Each span a vetoable `broll:` decision. | Full | [broll](broll.md) |
| cards | picture | Experimental, off by default: presents local HTML, screenshots, or Linux-only network captures as tilted, vetoable source cards with a word-timed marker, source caption and blurred A-roll plate. | Full | [cards](cards.md) |
| layout | picture | Presenter appearances: the camera full frame for the hook, opinions, section edges and the close of a screen recording, the screen with the card elsewhere; whole sentences, a target share, every beat a vetoable, movable `layout:` decision. | Full | [layout](layout.md) |
| audio | picture | Cuts, cleans and levels the voice to a loudness target; mixes the soundscape's music and ambience beds ([soundscape](soundscape.md)). | Full | [audio](audio.md) |
| matte | picture | Soft subject alpha per kept piece with a face (matte port: BiRefNet or MediaPipe + temporal filter). Off by default. | Full | [matte](matte.md) |
| skin | picture | Very faint deterministic skin evening on the face (frequency separation, guided filter, redness pull; never generative). Off by default. | Full | [skin](skin.md) |
| bokeh | picture | Background blur behind the subject like a fast lens: clean plate, disc kernels in linear light, edge decontamination, subject bit-exact. Off by default. | Full | [bokeh](bokeh.md) |
| moves | picture | Camera moves on the base picture: slow push-ins toward the face, punch-ins that hide jump cuts (alternating framing); a screen recording stays whole and still, with close-ups only for text too small to read; crop + one scale, sub-pixel, never on overlays. `subtle` by default. | Full | [moves](moves.md) |
| camoverlay | picture | The camera over the screen, placed from face direction with a busyness tie-break or pinned to an explicit corner (rounded, circle or cut-out), registered as overlays so captions and graphics avoid it. Off by default; on in screen-tutorial. | Full | [camoverlay](camoverlay.md) |
| graphics | picture | Lower third, link, chapter and end cards as alpha clips (HyperFrames, pinned, telemetry off) placed clear of the face. Off by default; on in screen-tutorial. | Full | [graphics](graphics.md) |
| chapterstrip | picture | Small current-chapter label in a selected corner, hidden for the opening hook, cards, full-screen B-roll and Shorts. Off by default. | Full | [chapter strip](chapter-strip.md) |
| scenes | picture | Pictures drawn over the whole frame while something is explained, each growing out of the last on its word. Off by default. | Full | [drawn scenes](scenes.md), [data pictures](data-pictures.md) |
| spokentype | picture | The spoken words as large type beside the speaker, on a side of the picture that falls into shade. Off by default. | Full | [spoken type](spoken-type.md) |
| captions | picture | Readable caption chunks, styled ASS for burn-in, SRT and VTT. | Full | [captions](captions.md) |
| sfx | picture | Soft SFX limited to configured picture-event groups, licence-checked and mixed after the picture layers exist. Off in base; talking-head and screen-tutorial default to graphics only, capped at one per minute. | Full | [soundscape](soundscape.md) |
| render | picture | Renders the master in one ffmpeg pass. | Full | [render](render.md) |
| qa | gate | Deterministic gates on the master. | Full | [qa](qa.md) |
| package | derived | Title variants, description, chapters, tags, upload metadata. | Simple | [package](package.md) |
| thumbnails | derived | Distinct real frames, cached cut-outs, validated direction, deterministic compositor. | Full | [thumbnails](thumbnails.md) |
| shorts | derived | Stand-alone 9:16 clips with word-highlight captions. | Simple | [shorts](shorts.md) |
| publish | (command) | Uploads the passed master to YouTube, private by default. | Full for YouTube | [publish](publish.md) |

## The tool behind each stage

| Stage | Default | Alternatives / plugins | Today |
|---|---|---|---|
| Transcribe | whisper.cpp, faster-whisper (MIT) | sidecar transcript; WhisperX, Parakeet (roadmap); CrisperWhisper (plugin, non-commercial weights) | full |
| Retakes and filler | Rushes retake detector (deterministic) + optional LLM | | full |
| Cut | word-boundary EDL; ffmpeg silencedetect; auto-editor (Unlicense) | | full |
| Safety scan | built-in patterns, gitleaks (MIT), RapidOCR (Apache-2.0); on-screen secrets blurred | Presidio (roadmap) | full |
| Audio | ffmpeg voice chain (de-plosive, expander, de-esser, compression, loudness), DeepFilterNet (MIT/Apache), ffmpeg-normalize (MIT) | LSP plugins (plugin) | full |
| Matte | BiRefNet (MIT, ONNX Runtime; model picked for your hardware), MediaPipe selfie (Apache-2.0) | MatAnyone 2 (opt-in plugin in `plugins/rushes-matanyone2`, non-commercial) | full |
| Skin | Rushes frequency separation on a MediaPipe face mesh (no generative model) | | full |
| Background blur | Rushes bokeh: clean plate, disc blur in linear light, edge-aware composite; Video Depth Anything Small (Apache-2.0) for depth | | full |
| Camera overlay | Rushes corner scorer + ffmpeg composite (rounded, circle, cut-out) | | full |
| Motion graphics | HyperFrames (Apache-2.0, pinned): lower thirds, link, chapter and end cards | Remotion (plugin, source-available) | full |
| Captions | pysubs2 (MIT) + libass (ISC), placed clear of faces and overlays | HyperFrames caption blocks (roadmap) | full |
| Picture | ffmpeg (fit, denoise, LUT, grade) | auto-zoom (roadmap) | simple |
| Render | ffmpeg, GPU encoder auto-pick with CPU fallback, lossless mezzanine for pixel stages | | full |
| QA | ffmpeg ebur128 / blackdetect / freezedetect, Rushes gates (matte, skin, bokeh, overlays) | VMAF (informational), lip-sync check (roadmap) | full |
| Thumbnails | real frames, matte cut-out, HTML templates, 320 px scorecard with RapidOCR | | full |
| Package / shorts | Rushes packager, window finder | subject reframing with RF-DETR / MediaPipe (roadmap) | simple |
| Publish | google-api-python-client (Apache-2.0), private by default | other platforms via the Publisher interface (roadmap) | full (YouTube) |

Every component with its licence, hardware and update source is in the [component list](../components/README.md);
[coverage](../reference/contract-coverage.md) says which ones Rushes calls today.

## Layers

Stages run in this order, most fundamental first.

1. **source**: ingest, analyze.
2. **words**: transcribe, retakes, plan, cut. These decide what is said and what is kept.
3. **safety**: scan. It runs on what is kept, before any picture work.
4. **picture**: picture, broll, cards, layout, audio, matte, skin, bokeh, moves, camoverlay, graphics, chapterstrip, scenes, spokentype, captions, sfx, render. These build the master.
5. **gate**: qa. A failed gate fails the run.
6. **derived**: package, thumbnails, shorts. `publish` is a separate command and never runs by itself.

## Common ways to drive a stage

```
rushes stages                                   # list stages
rushes run <take> --profile talking-head        # run everything
rushes run <take> --profile talking-head --only <stage>
rushes run <take> --from cut --to render        # a range
rushes run <take> --force                       # ignore the cache
rushes run <take> --set cut.max_pause=0.6       # override one profile key
rushes status <take>                            # stage table for a take
```

`--set key=value` can be repeated. `--out <dir>` changes the output folder. Add `--json` for machine-readable output, which is what an agent should use.

### edits.json

A file named `edits.json` in the take folder lets a human or an agent override decisions without touching the profile:

```json
{"cut": [12, 13], "keep": [4], "chapters": [{"id": 0, "title": "Intro"}, {"id": 21, "title": "Setup"}], "cards": [{"phrase": "the field note", "url": "https://example.com/note", "screenshot": "sources/note.png"}]}
```

- `cut`: sentence ids to drop from the edit (read by `cut`).
- `keep`: sentence ids to keep even if a stage flagged them (read by `cut`; it wins over `cut` and over flags).
- `chapters`: replaces generated chapters; ids are sentence ids (read by `plan`).
- `cards`: adds explicit source phrase/URL mappings or vetoes one reviewed source card (read by `cards`).

Sentence ids are the numbers in `work/transcript.txt` and `work/sentences.json`. The cache keys of `plan`, `cut` and `scan` include `edits.json`, so changing it re-runs them.

## Updating tools

Every third-party tool, library and model is listed in `components/registry.yaml` with its licence tier, pinned version and update source. Each stage page names its registry ids.

```
rushes deps check <id>            # compare the pin with the latest upstream version
rushes deps bump <id>             # rewrite the pin (add --to VERSION to choose)
rushes deps check --tier plugin   # only one licence tier
```

Licence tiers: `core` (permissive, or a GPL/LGPL program called as a separate process), `plugin` (GPL, AGPL, source-available, non-commercial or custom licence: opt-in, installed by the user, run out of process, never a default), `reference` (ideas only, no code is used).

See also the [profile reference](../profile-reference.md) for every profile key.
