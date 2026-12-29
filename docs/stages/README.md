# Stage reference

Rushes turns raw footage into a finished video in ordered stages plus an explicit `publish` command. Each stage has one job, reads a fixed set of profile keys, writes named files, and is cached on exactly those inputs. Edit one key and re-run: only the stages that read it (and the stages downstream of their outputs) run again.

Every run writes to `<take>/_rushes/<profile>/`:

- `work/` holds intermediate files (transcript, edit list, audio, caption files).
- `out/` holds deliverables (master, captions, metadata, thumbnails, shorts, QA report).
- `state.json` records the status, cache key and timing of each stage.

`package`, `thumbnails` and `shorts` run beside the master and never read it, so a run whose `qa` fails can still
leave their files in `out/`. `rushes publish` refuses such a run. The other way round, a run with
`--to qa` leaves the files of these three as they were: `rushes publish` refuses those that no longer belong to the
video and names the command that makes them ([what to do](../how-to/publish.md#upload-it-as-private)).

## Index

"Full" means the stage does its whole job today. "Simple" means it works, with fewer choices so far. "Guide" is the page that
shows how to use the stage.

| Stage | Layer | What it does | Status | Page | Guide |
|---|---|---|---|---|---|
| ingest | source | Finds the media in the take, probes it, extracts the 48 kHz mono master audio, syncs extra files. | Full | [ingest](ingest.md) | [recordings](../how-to/recordings.md) |
| analyze | source | Face track (face port) and screen activity per rush, shared by later stages. | Full | [analyze](analyze.md) | [recordings](../how-to/recordings.md) |
| transcribe | words | Word-timed transcript and sentences (whisper.cpp, faster-whisper or a sidecar file). | Full | [transcribe](transcribe.md) | [words-and-names](../how-to/words-and-names.md) |
| retakes | words | Flags dropped takes, false starts, pure filler and talk aimed at the editor. | Full | [retakes](retakes.md) | [cuts-and-pauses](../how-to/cuts-and-pauses.md) |
| plan | words | Chapters and a topic line. | Simple | [plan](plan.md) | [chapters](../how-to/chapters.md) |
| cut | words | Builds and validates the edit decision list; exports an editable timeline. | Full | [cut](cut.md) | [cuts-and-pauses](../how-to/cuts-and-pauses.md) |
| scan | safety | Looks for secrets and personal data in what the edit keeps. | Simple | [scan](scan.md) | [hide-secrets](../how-to/hide-secrets.md) |
| picture | picture | Plans layout, fit, denoise, LUT and grade. | Simple | [picture](picture.md) | [picture-and-size](../how-to/picture-and-size.md) |
| broll | picture | B-roll inserts: short clips (a screen recording, a data animation) over the A-roll where their phrases are spoken; the voice goes on, the speaker can sit in the camoverlay card over them. Each span a vetoable `broll:` decision. | Full | [broll](broll.md) | [broll-interview](../how-to/broll-interview.md) |
| cards | picture | Experimental: presents local HTML, screenshots, or Linux-only network captures as tilted, vetoable source cards with a word-timed marker, a line that names the source, and your own picture blurred behind. | Full | [cards](cards.md) | [source-cards](../how-to/source-cards.md) |
| layout | picture | Presenter appearances: the camera full frame for the hook, opinions, section edges and the close of a screen recording, the screen with the card elsewhere; whole sentences, a target share, every beat a vetoable, movable `layout:` decision. | Full | [layout](layout.md) | [presenter](../how-to/presenter.md) |
| audio | picture | Cuts, cleans and levels the voice to a loudness target; mixes the soundscape's music and ambience beds ([soundscape](soundscape.md)). | Full | [audio](audio.md) | [sound](../how-to/sound.md) |
| moves | picture | Camera moves on the base picture: slow push-ins toward the face, punch-ins that hide jump cuts (alternating framing); a screen recording stays whole and still, with close-ups only for text too small to read; crop + one scale, sub-pixel, never on overlays. On, and `subtle`, unless a taste says otherwise. | Full | [moves](moves.md) | [zooms](../how-to/zooms.md) |
| matte | picture | Cuts the speaker out of the room: a soft-edged mask for every kept piece with a face, steady over time. | Full | [matte](matte.md) | [background-blur](../how-to/background-blur.md) |
| skin | picture | Very faint deterministic skin evening on the face (frequency separation, guided filter, redness pull; never generative). | Full | [skin](skin.md) | [background-blur](../how-to/background-blur.md) |
| bokeh | picture | Blurs the room behind the speaker like a fast lens does. The speaker stays as recorded. | Full | [bokeh](bokeh.md) | [background-blur](../how-to/background-blur.md) |
| camoverlay | picture | The camera over the screen, placed from face direction with a busyness tie-break or pinned to an explicit corner (rounded, circle or cut-out), registered as overlays so captions and graphics avoid it. | Full | [camoverlay](camoverlay.md) | [camera-overlay](../how-to/camera-overlay.md) |
| graphics | picture | Lower third, link, chapter and end cards as alpha clips (HyperFrames, pinned, telemetry off) placed clear of the face. | Full | [graphics](graphics.md) | [graphics](../how-to/graphics.md) |
| chapterstrip | picture | Small current-chapter label in a selected corner, hidden for the opening hook, cards, full-screen B-roll and Shorts. | Full | [chapter strip](chapter-strip.md) | [chapters](../how-to/chapters.md) |
| scenes | picture | Pictures drawn over the whole frame while something is explained, each growing out of the last on its word. | Full | [drawn scenes](scenes.md), [data pictures](data-pictures.md) | [drawn-scenes](../how-to/drawn-scenes.md) |
| spokentype | picture | The spoken words as large type beside the speaker, on a side of the picture that falls into shade. | Full | [spoken type](spoken-type.md) | [drawn-scenes](../how-to/drawn-scenes.md) |
| captions | picture | Readable caption chunks, styled ASS for burn-in, SRT and VTT. | Full | [captions](captions.md) | [captions](../how-to/captions.md) |
| sfx | picture | Soft SFX limited to configured picture-event groups, licence-checked and mixed after the picture layers exist. | Full | [soundscape](soundscape.md) | [sound](../how-to/sound.md) |
| render | picture | Renders the master: in one ffmpeg pass when nothing lies over the picture, else in parts, several at a time, joined by one last encode. | Full | [render](render.md) | [picture-and-size](../how-to/picture-and-size.md) |
| qa | gate | Deterministic gates on the master. | Full | [qa](qa.md) | [failed-check](../how-to/failed-check.md) |
| package | derived | Title variants, description, chapters, tags, upload metadata. | Simple | [package](package.md) | [titles-and-thumbnails](../how-to/titles-and-thumbnails.md) |
| thumbnails | derived | Distinct real frames, cached cut-outs, validated direction, deterministic compositor. | Full | [thumbnails](thumbnails.md) | [titles-and-thumbnails](../how-to/titles-and-thumbnails.md) |
| shorts | derived | Stand-alone 9:16 clips with word-highlight captions. | Simple | [shorts](shorts.md) | [shorts](../how-to/shorts.md) |
| publish | (command) | Uploads the passed master to YouTube, private by default. | Full for YouTube | [publish](publish.md) | [publish](../how-to/publish.md) |

<a id="stages-that-are-off-until-a-style-switches-them-on"></a>

## Stages that are off until a taste switches them on

| Stage | On in |
|---|---|
| cards | no built-in taste: you switch it on |
| layout | `news-explainer`, `screen-tutorial` |
| matte | no built-in taste: you switch it on |
| skin | `screen-tutorial`, `short-vertical`, `talking-head`, `vlog` |
| bokeh | no built-in taste: you switch it on |
| camoverlay | `screen-tutorial` |
| graphics | no built-in taste: you switch it on |
| chapterstrip | no built-in taste: you switch it on |
| scenes | no built-in taste: you switch it on |
| spokentype | no built-in taste: you switch it on |
| sfx | `screen-tutorial`, `short-vertical`, `talking-head`, `vlog` |

`rushes taste explain <name> --keys <section>` shows the setting and the file it comes from. Some stages that are on do
nothing without something to do: `broll` needs a clip, `skin` a face.

## The tools behind the stages

What Rushes calls today. Where nothing else is named, the stage is Rushes' own code on NumPy, OpenCV and FFmpeg.

| Stage | Without asking | When you install or choose it |
|---|---|---|
| transcribe | a transcript in the take, else whisper.cpp, else faster-whisper (all MIT) | word times from a wav2vec2 aligner (`align` extra) |
| retakes, plan, package | rules | a language model: local first, or one you set up ([models](../models.md#text-model-tier)) |
| cut | word boundaries from the transcript | silence only (FFmpeg), auto-editor (Unlicense), or the liveliest parts (`cut.engine`) |
| scan | built-in patterns | gitleaks (MIT); RapidOCR (Apache-2.0) for text on screen |
| audio | FFmpeg | DeepFilterNet (MIT/Apache-2.0) |
| matte | BiRefNet (MIT), else MediaPipe (Apache-2.0) | MatAnyone 2, a plugin in `plugins/rushes-matanyone2` with non-commercial weights |
| skin | MediaPipe face landmarks | |
| bokeh | a flat background | depth from Video Depth Anything Small (Apache-2.0) |
| analyze (faces) | YuNet (MIT), else MediaPipe | |
| graphics | HyperFrames (Apache-2.0), installed with `rushes tools install hyperframes` | Cinetic Studio (Apache-2.0) |
| captions | pysubs2 (MIT) and libass (ISC) | |
| render | FFmpeg, on the graphics card when it can encode, else on the processor | |
| qa | FFmpeg filters and Rushes' own measurements | VMAF, for information only, when FFmpeg has it |
| publish | the YouTube API client (Apache-2.0, `publish` extra) | |

Every component with its licence, hardware and update source is in the [component list](../components/README.md);
[coverage](../reference/contract-coverage.md) says which ones Rushes calls today.

## Layers

Stages run in this order, most fundamental first.

1. **source**: ingest, analyze.
2. **words**: transcribe, retakes, plan, cut. These decide what is said and what is kept.
3. **safety**: scan. It runs on what is kept, before any picture work.
4. **picture**: picture, broll, cards, layout, audio, moves, matte, skin, bokeh, camoverlay, graphics, chapterstrip, scenes, spokentype, captions, sfx, render. These build the master.
5. **gate**: qa. A failed gate fails the run.
6. **derived**: package, thumbnails, shorts. `publish` is a separate command and never runs by itself.

## Common ways to drive a stage

```
rushes stages                                   # list stages
rushes run <take> --taste talking-head        # run everything
rushes run <take> --taste talking-head --only <stage>
rushes run <take> --from cut --to render        # a range
rushes run <take> --force                       # ignore the cache
rushes run <take> --set cut.max_pause=0.6       # override one profile key
rushes status <take>                            # stage table for a take
```

`--set key=value` can be repeated. `--out <dir>` changes the output folder. Add `--json` for machine-readable output, which is what an agent should use.

### edits.json

A file named `edits.json` in the take folder lets a human or an agent override decisions without touching the taste:

```json
{"cut": [12, 13], "keep": [4], "chapters": [{"id": 0, "title": "Intro"}, {"id": 21, "title": "Setup"}], "cards": [{"phrase": "the field note", "url": "https://example.com/note"}]}
```

- `cut`: sentence ids to drop from the edit (read by `cut`).
- `keep`: sentence ids to keep even if a stage flagged them (read by `cut`; it wins over `cut` and over flags).
- `chapters`: replaces generated chapters; ids are sentence ids (read by `plan`).
- `cards`: adds explicit source phrase/URL mappings or vetoes one reviewed source card (read by `cards`).

Sentence ids are the numbers in `work/transcript.txt` and `work/sentences.json`. The file can hold more than these four:
[every kind of edit](../reference/edits.md) lists them all with the steps each one makes again. A stage runs again
when a part of the file that it reads has changed, or the result of a stage before it.

## Updating tools

Every third-party tool, library and model is listed in `components/registry.yaml` with its licence tier, pinned version and update source. Each stage page names its registry ids.

```
rushes deps check <id>            # compare the pin with the latest upstream version
rushes deps bump <id>             # rewrite the pin (add --to VERSION to choose)
rushes deps check --tier plugin   # only one licence tier
```

Licence tiers: `core` (permissive, or a GPL/LGPL program called as a separate process), `plugin` (GPL, AGPL, source-available, non-commercial or custom licence: opt-in, installed by the user, run out of process, never a default), `reference` (ideas only, no code is used).

See also the [taste settings](../profile-reference.md) for every profile key.
