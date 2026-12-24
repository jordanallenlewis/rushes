<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand/rushes-lockup-horizontal-white.svg">
    <img src="docs/assets/brand/rushes-lockup-horizontal.svg" alt="Rushes" width="300">
  </picture>
</h1>

<p align="center"><b>The open-source AI video editor that runs on your own machine.</b><br>
Your GPU, your local models, no cloud upload. You sit in the pilot seat and steer every edit with the AI,
or hand it the whole run.</p>

<!-- HERO: a 7-second loop (docs/assets/demo/hero.webp, provenance in docs/assets/demo/MANIFEST.md), linked to the
     30-second film with sound on rushes.cloud; the full-quality file and its credits are on the media branch. -->
<p align="center">
  <a href="https://rushes.cloud/media/rushes-film.mp4"><img src="docs/assets/demo/hero.webp" width="800"
    alt="An animated loop. The Rushes logo and tagline sit in a turning ring of raw video clips. The camera dives into a raw interview take shown as its waveform; the silences and fillers snap shut and the take gets shorter. The joined line opens onto the edited picture, where the spoken words are captions and a temperature map has arrived as B-roll. The frame splits into the wide video, a vertical Short and thumbnails, these multiply into a wall, and the wall folds back into the Rushes mark."></a><br>
  <sub><a href="https://rushes.cloud/media/rushes-film.mp4">Watch with sound (30 s film)</a>
  · <a href="#example">The example run</a><br>
  Footage: NASA / Goddard Scientific Visualization Studio (public domain). NASA does not endorse this project.</sub>
</p>

<p align="center">
  <a href="https://pypi.org/project/rushes/"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/pypi/rushes.svg?variant=outline&amp;size=xs&amp;mode=dark"><img alt="PyPI version" src="https://shieldcn.dev/pypi/rushes.svg?variant=outline&amp;size=xs&amp;mode=light"></picture></a>
  <a href="docs/how-to/install.md"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/python-3.11%2B.svg?variant=outline&amp;size=xs&amp;mode=dark&amp;logo=python"><img alt="Python 3.11 or newer" src="https://shieldcn.dev/badge/python-3.11%2B.svg?variant=outline&amp;size=xs&amp;mode=light&amp;logo=python"></picture></a>
  <a href="LICENSE"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/license-Apache--2.0.svg?variant=outline&amp;size=xs&amp;mode=dark"><img alt="License: Apache-2.0" src="https://shieldcn.dev/badge/license-Apache--2.0.svg?variant=outline&amp;size=xs&amp;mode=light"></picture></a>
  <a href="https://github.com/jordanallenlewis/rushes/labels/good%20first%20issue"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/good%20first%20issues-open.svg?variant=outline&amp;size=xs&amp;mode=dark&amp;logo=github"><img alt="Good first issues" src="https://shieldcn.dev/badge/good%20first%20issues-open.svg?variant=outline&amp;size=xs&amp;mode=light&amp;logo=github"></picture></a>
  <a href="ROADMAP.md"><picture><source media="(prefers-color-scheme: dark)" srcset="https://shieldcn.dev/badge/status-beta-8b8b95.svg?variant=outline&amp;size=xs&amp;mode=dark"><img alt="Status: beta" src="https://shieldcn.dev/badge/status-beta-8b8b95.svg?variant=outline&amp;size=xs&amp;mode=light"></picture></a>
</p>

<p align="center">
  <a href="#quick-start-60-seconds">Quick start</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="https://github.com/jordanallenlewis/rushes/discussions">Discussions</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="#features">Features</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="https://rushes.cloud">Website</a>
</p>

```bash
pipx install "rushes[asr,align,face]"                # needs Python 3.11+ and FFmpeg
rushes models fetch --core                           # one download, about 400 MB
rushes doctor                                        # FFmpeg, encoders that actually work, GPUs
rushes run ./my-footage --profile talking-head       # raw takes in, finished video out
```

Rushes is a self-hosted AI video editor: local AI video editing on your own hardware, with no cloud upload. Point
it at a folder of raw footage (an interview, a talking-head take, a screen recording, a vlog, a podcast, gameplay) and
it removes silences, retakes and filler words, adds captions, zooms, B-roll, motion graphics and sound, levels the
audio, checks the result, and writes the title, description and chapters. For example, it turns a raw talking-head +
screen recording into a finished YouTube video, Shorts and thumbnails, open source, on your own machine. You edit with
the AI and stay in control: every decision is yours to change, or you let it run hands-off.

**What you get from one recording:**

- **The finished video:** dead air, retakes and fillers cut at word level, sound cleaned up and levelled, captions
  burned in, B-roll and cards where they are spoken about.
- **More from the same footage:** vertical Shorts, thumbnail candidates with a scorecard, a title, a description with
  chapters, and caption files.
- **The edit itself:** every cut has a reason you can read and overrule, and you can [export editable layers](docs/how-to/nle-export.md)
  for Resolve, Premiere, Final Cut Pro or Kdenlive.

## Ways to use Rushes

| Way | Status | For |
|---|---|---|
| **On your computer** (command line and studio) | Available now, free and open source | Anyone: it runs on a CPU and is faster with a GPU; start at the [quick start](#quick-start-60-seconds) |
| **Rushes Cloud** ([rushes.cloud](https://rushes.cloud)) | Hosted, opening soon | People without a GPU, or who want to try it first |
| **Desktop app** (Windows, macOS, Linux) | Comes with Rushes 0.4 | The studio without a terminal, with optional NVIDIA support on Windows and Linux; see [the desktop app](docs/desktop.md) and [which one to use](docs/explanation/surfaces.md) |

On Windows the app comes as an ordinary MSI. The desktop installers carry no paid certificate, so Windows and macOS warn at first start. Windows shows "Windows
protected your PC": press More info, then Run anyway. On a Mac, drag Rushes to Applications and open it once. Your Mac
says "Rushes" Not Opened: press Done, then open System Settings, Privacy & Security, scroll down to Security and press Open
Anyway ([the steps](docs/desktop.md#on-a-mac), or [with pictures](https://rushes.cloud/install/mac)).

## Why Rushes

1. **You're in the pilot seat, or hands-off.** Watch the run in the studio, change any decision (a cut, a
   caption, a card) by clicking, by a note, from the command line or through your own AI agent, and only what changed
   re-renders. In [Agent](docs/how-to/agent-panel.md), ask questions during a run, compare takes, queue a change
   and undo it after reopening the project. The optional [co-pilot](docs/models.md#co-pilot) can write an edit brief, suggest changes or apply
   them and have a fresh critic check the draft before the final quality checks. In Studio, choose the level
   for each project, then open Review to apply or undo individual changes and jump to the critic’s findings.
2. **Local-first and vendor-neutral.** It runs on your CPU or your own GPU (NVIDIA, AMD, Intel, Apple), with open
   models picked per stage. For optional text suggestions, choose a local server, an API or your signed-in
   Claude Code or Codex program. [Choose services by job](docs/models.md#choosing-services-by-job) or keep everything
   local. Rushes loads the bundled editing skills for each job. Studio lists the versions used under Outputs.
   Draft review can flag caption, picture, cut and sound issues. Sharing frames needs separate permission.
3. **Real output, checked.** Cuts, captions, B-roll, motion graphics, sound, end screen, Shorts and thumbnails, with
   quality gates (loudness, true peak, A/V sync, leftover pauses, caption reading speed, secrets on screen) before
   anything is called done.

## Quick start (60 seconds)

Needs Python 3.11+ and [FFmpeg](https://ffmpeg.org/download.html) on your `PATH`. This edits the 51-second CC0 sample
take that ships with the repository:

```bash
python3 -m venv .venv && . .venv/bin/activate          # or use pipx / uv
pip install rushes
mkdir my-take && cd my-take
curl -fLO https://github.com/jordanallenlewis/rushes/raw/main/examples/sample-take/take.mp4
curl -fLO https://github.com/jordanallenlewis/rushes/raw/main/examples/sample-take/transcript.json
cd .. && rushes run my-take --profile talking-head
```

About a minute on a laptop CPU: the 51-second take with deliberate retakes, a filler and long pauses comes back as a
32-second captioned master, a vertical short and thumbnails in `my-take/_rushes/talking-head/out/`. The sample ships
its transcript, so the plain install is enough.

For your own footage, add transcription, the filler aligner and face tracking, then run on any folder with your
recording in it:

```bash
pip install "rushes[asr,align,face]"
rushes models fetch --core          # one download, about 400 MB
rushes doctor                       # FFmpeg, encoders that actually work, GPUs, optional tools
rushes run ./my-footage --profile talking-head      # or screen-tutorial, vlog, podcast-2cam, ...
```

Prefer a window? `pip install "rushes[serve]"`, then `rushes serve --open` opens the studio in your browser. Watch
the preview, open a phase to see which steps your edit needs, and review choices at the moment they happen ([docs/how-to/gui.md](docs/how-to/gui.md)).

If Rushes saved you an edit, a star helps others find it.

## Features

| | What it does | Built on |
|---|---|---|
| **[Footage log](docs/how-to/footage-log.md)** | Find a spoken phrase or describe a shot to get matching clips and time ranges | Word timestamps, optional local SigLIP 2 |
| **Cut** | Silences, retakes, false starts and filler words removed at word boundaries; you can keep or cut any sentence | whisper.cpp / faster-whisper, CTC alignment, auto-editor |
| **Sound** | De-plosive, de-ess, compression, noise reduction, loudness to the platform's target | FFmpeg, DeepFilterNet, ffmpeg-normalize |
| **Captions** | One line of burned captions with the spoken word in colour, plus SRT and VTT files | pysubs2, libass |
| **Picture** | Subject matte, background blur, subtle skin evening, push-ins and punch-ins driven by what is said, camera overlay on screen recordings | BiRefNet, MediaPipe, Video Depth Anything |
| **B-roll and graphics** | Inserts cut in on spoken cues. Optional phrase cards appear word by word, with grouped entrances for lower thirds, chapters and stats. Link and end cards are also available. | HyperFrames or the built-in renderer |
| **Storyboard** | The video as a sketch you can play and change before anything is rendered. Approve it and the full edit follows it; the finished video is compared with it part by part, and Review gives the reason for each difference | Rushes |
| **Shorts and packaging** | Vertical Shorts, thumbnail candidates with a scorecard, title, description, chapters | Rushes packager |
| **Quality gates** | Loudness, true peak, A/V sync, black frames, leftover pauses, caption reading speed and word timing, requested graphics, platform limits, secrets on screen | FFmpeg, RapidOCR, gitleaks |
| **Steering** | Web studio, `--set` overrides, `edits.json`, sign-off, keeping your choices from a finished video for the next one, an MCP server for your own agent; editable OTIO, EDL, Premiere XML and FCPXML timelines | Rushes |
| **Publishing** | YouTube upload, private by default, privacy read back | google-api-python-client |

**Optional add-ons**, each pulled from its upstream project when you install it (Rushes contains none of their code):

| Add-on | What it adds | Install |
|---|---|---|
| [Cinetic Studio](https://github.com/Leonxlnx/cinetic) | Typographic motion cards: words arrive one by one, an accent stroke opens under the title ([guide](docs/how-to/graphics.md#4-optional-the-cinetic-renderer)) | pulled from upstream: `npx skills add Leonxlnx/cinetic --skill cinetic-studio`, then `pip install "rushes[cinetic]"` |
| [LUMEN](https://github.com/Leonxlnx/lumenshaders) | Generative shader backdrops behind cards and end screens ([guide](docs/generate.md)) | pulled from upstream at a pinned commit: `rushes tools install lumen` (needs `rushes[cards]`) |
| [earshot](https://github.com/Leonxlnx/earshot) | Sound effects made from plain words, on the CPU, timed to cuts and cards ([guide](docs/generate.md)) | pulled from upstream at a pinned release: `pip install "earshot @ git+https://github.com/Leonxlnx/earshot@v1.0.0"` |
| [WanGP](https://github.com/deepbeepmeep/WanGP) | Generated B-roll clips, music beds, stills and voice lines from open models on your own GPU ([guide](docs/how-to/wangp.md)) | pulled from upstream: you install and run WanGP yourself, then point a profile at it |

Heavy stages can run on several of your own devices at once: paired, they are your **device mesh**
([how to pair them](docs/how-to/two-computers.md)). Pair two with one code and each may use the other. In **Hardware**,
name each device and see all of them together. Check for missing parts and download models with the owner’s approval. [Setup](docs/how-to/first-run-profile.md)
times a sample edit and estimates first-cut and export times separately.

<details>
<summary><b>Every stage and the tool behind it</b></summary>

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

Heavy engines can run on another machine's GPU over the LAN ([remote workers](docs/remote-workers.md)); `rushes bench
matte` measures speed, memory, stability and halo per engine and backend
([benchmark](docs/explanation/matting-benchmark.md)).

The full registry (107 entries with licence tier, hardware backends and update source) is
[components/registry.yaml](components/registry.yaml), rendered as [docs/components/](docs/components/README.md).
Rushes calls 41 of them today ([coverage](docs/reference/contract-coverage.md)); the others are roadmap or reference
entries, Rushes' own code or vendored text. `rushes deps check` reports pinned vs latest.

</details>

## Example

<p align="center">
  <img src="docs/assets/demo/before-after.webp" width="800"
    alt="Before and after: a wipe moves between a raw interview take and the same moment edited by Rushes, with the pauses and fillers cut, captions, a blurred background and a temperature-map B-roll with the speaker in a corner card. A strip below marks the 10 cuts across the 52-second raw take."><br>
  <sub>Raw take on the left, the same moment after <code>rushes run</code> on the right: 52 s in, 46 s out, one profile.</sub>
</p>

This before/after is a reproducible example: one complete, unscripted answer from a public-domain NASA science
interview, 52 seconds with fillers, false starts, pauses and quiet audio, plus a 30-second temperature-map animation
as B-roll. Rushes edited it in one run with one profile,
[`examples/profiles/nasa-interview.toml`](examples/profiles/nasa-interview.toml). The clip wipes between the raw take
and the same moment of the edit, and its strip marks the cuts across the raw take. The loop and film at the top show
a separate run of the same profile on a 63.6-second trim of the same interview.

| | Raw take | Rushes |
|---|---|---|
| Length | 52.3 s | 46.1 s (10 cuts: pauses, fillers and a false start) |
| Loudness | -27.6 LUFS integrated | -14.0 LUFS, true peak -2.8 dBTP |
| Picture | as shot | background blur from a subject matte, slow push-ins, burned-in captions |
| B-roll | separate file | the map cut in when the speaker says "temperature anomalies", speaker in a corner card, a link card for the data source |

Footage: [NASA SVS 14553](https://svs.gsfc.nasa.gov/14553/) (the interview, 129.45-181.75 s) and
[NASA SVS 5207](https://svs.gsfc.nasa.gov/5207/) (the map), NASA Goddard Space Flight Center / Scientific
Visualization Studio, public domain (US government work); map data: NASA GISS GISTEMP. No NASA logo is shown or
added, and NASA does not endorse Rushes. Full provenance, hashes and credits: [docs/assets/demo/MANIFEST.md](docs/assets/demo/MANIFEST.md).

Re-make it from a checkout of this repository. `ffmpeg` range-seeks into NASA's file, so you download about the 52
seconds you need rather than the whole 5.9 GB interview. The profile uses word-level cuts, the filler aligner, the subject
matte and a link card, so install those extras, their models and the card renderer (Node 22.19+) first:

```bash
pipx install "rushes[asr,align,matte,face,graphics]"
rushes models fetch --core
rushes tools install hyperframes
SVS=https://svs.gsfc.nasa.gov/vis
mkdir -p take
ffmpeg -y -ss 129.45 -to 181.75 -i "$SVS/a010000/a014500/a014553/Gavin_SVS_Final_Questions_2.mp4" \
  -vf scale=1920:1080 -c:v libx264 -crf 16 -c:a aac -b:a 256k take/cam.mp4
curl --fail --location -o take/screen-gistemp.mp4 "$SVS/a000000/a005200/a005207/2023GISTEMP_Map_HD.mp4"
rushes run ./take --profile nasa-interview --profile-path examples/profiles
rushes showcase ./take/_rushes/nasa-interview      # 60-90 s layer-by-layer reel of what each stage did
```

The before/after clip is built from that run by [`scripts/make_readme_demo.py`](scripts/make_readme_demo.py). For
examples registered with pinned hashes, `rushes examples fetch <slug>` and `rushes examples check <slug> <run>` fetch
the footage into your user cache and compare your run with the recorded result; see the
[example reproduction guide](docs/how-to/reproduce-examples.md).

## How it works

A take is a folder with your media (one video, optionally a camera file and a separate audio recorder). Output:

```text
my-take/_rushes/talking-head/
  out/master.mp4        the finished video (captions burned in)
  out/captions.srt|vtt  caption tracks for the platform
  out/meta.json         title, description with chapters, tags, privacy = private
  out/thumbnail_*.jpg   thumbnail candidates + thumbnails.json scorecard
  out/short_*.mp4       vertical clips
  out/qa.json           every gate, pass/fail, measured values
  out/features.json     which tools fired and how often (moves, B-roll, graphics, music, ...)
  work/                 transcript, flags, EDL, audio report (what each stage decided)
```

Change something and re-run: `rushes run ./my-take --set cut.max_pause=0.5` re-runs only the stages that read
`cut.max_pause` and the ones downstream of them. Override a single decision without touching the profile by dropping an
`edits.json` (`{"cut": [12], "keep": [7]}`, sentence ids from `work/transcript.txt`) into the take folder.

```mermaid
flowchart LR
  P[[profile.toml]] -.-> W & S & PIC & Q & D
  subgraph W[words]
    T[transcribe] --> R[retakes] --> PL[plan] --> C[cut / EDL]
  end
  I[ingest] --> W --> S[safety scan] --> PIC
  subgraph PIC[picture]
    PX[picture] --> A[audio] --> CA[captions] --> RE[render]
  end
  PIC --> Q{QA gates}
  PIC --> D
  subgraph D[derived]
    PK[package] --> TH[thumbnails]
    SH[shorts]
  end
  Q -. must pass .-> PUB[publish: explicit, private by default]
  D -.-> PUB
```

Stages run in layers, most fundamental first. Each stage's cache key is its code, the files it reads and exactly the
profile keys it reads. Details: [docs/architecture.md](docs/architecture.md), one page per stage in
[docs/stages/](docs/stages/README.md).

## Profiles

```toml
# profiles/my-tutorials.toml
description = "My screen tutorials"
extends = "screen-tutorial"          # inherit everything, change only what differs
brand = "brand.toml"                 # fonts, colours, links shared by all my profiles

[cut]
max_pause = 0.8                      # viewers need a beat to read the screen

[captions]
max_chars = 28
position = 0.93

[audio]
target_lufs = -14.0
```

| Built-in profile | For |
|---|---|
| `talking-head` | one person talking to camera; removes fillers and false starts inside sentences |
| `screen-tutorial` | screen recording with voice-over, optional webcam picture-in-picture; removes fillers and false starts |
| `vlog` | handheld footage with speech, looser pacing |
| `short-vertical` | 9:16 short-form, punchy pacing, word-highlight captions; removes fillers and false starts |
| `podcast-2cam` | two-person podcast (v0.1: wide shot only, camera switching on the roadmap) |
| `gameplay` | commentary over game capture (v0.1: silence tightening and captions) |
| `news-explainer` | narrated news or analysis with designed visuals and periodic presenter beats |
| `voiceover-essay` | narration over illustrative footage with chapters in the description |

```bash
rushes profile new my-tutorials --extends screen-tutorial   # start your own
rushes profile explain my-tutorials --keys cut              # every effective value and the file it came from
rushes profile diff talking-head vlog                       # what differs
rushes profile validate my-tutorials                        # schema check with did-you-mean for typos
```

Platform profiles (`youtube`, `shorts`, `tiktok`, `reels`, `vimeo`, `linkedin`) and hardware presets (`cpu`, `nvidia`, `amd`,
`intel`, `apple`) layer on top. Every key is documented in [docs/profile-reference.md](docs/profile-reference.md);
the concept is in [docs/profiles.md](docs/profiles.md).

## Install

Rushes needs Python 3.11 or newer (Debian 12, Ubuntu 24.04 and later ship it) and FFmpeg on your `PATH`. Install
FFmpeg and pipx first, then open a new terminal:

```bash
sudo apt install ffmpeg pipx && pipx ensurepath   # Debian, Ubuntu
```

On macOS, Homebrew's plain `ffmpeg` has no subtitle renderer (libass) for burned-in captions; `ffmpeg-full` has it
but is not on your `PATH` by itself:

```bash
brew install ffmpeg-full pipx && pipx ensurepath
echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zprofile
```

```powershell
winget install Gyan.FFmpeg
winget install Python.Python.3.13
# open a new PowerShell, then:
py -m pip install --user pipx
py -m pipx ensurepath
```

Then any one of:

```bash
pipx install "rushes[asr,align]"                        # its own environment, `rushes` on your PATH
uvx rushes --help                                       # run it without installing (needs uv)
docker run --rm ghcr.io/jordanallenlewis/rushes --help  # CPU image: FFmpeg and transcription included
```

To work on Rushes itself, install from a clone:

```bash
git clone https://github.com/jordanallenlewis/rushes && cd rushes
pipx install --editable ".[asr,align]"
```

Want the latest `main` instead? A nightly pre-release wheel and container image are published every day ([docs/how-to/nightly.md](docs/how-to/nightly.md)); unstable, not for real work.

Optional engines are extras: `pipx install "rushes[asr,align]"` (the Quickstart's set), or `matte`, `face`, `graphics`,
`ocr`, `publish`, `serve`, `all` ([docs/hardware.md](docs/hardware.md)); with uv, `uvx --from "rushes[asr,align]" rushes`.
The container keeps your footage under `/work` and downloaded models in `/cache`:

```bash
docker run --rm -v "$PWD/my-take:/work/my-take" -v rushes-cache:/cache \
  ghcr.io/jordanallenlewis/rushes run my-take --profile talking-head
```

It runs as uid 1000; add `--user "$(id -u):$(id -g)"` if your files belong to another user.

## FAQ

### How is Rushes different from other ways to edit?

- **Cloud AI editors** upload your footage to someone else's servers, usually on a subscription with export limits.
  Rushes runs on your own computer and GPU, is free and Apache-2.0, and your footage stays with you.
- **Manual timeline editors** give you full control, but every cut, caption and zoom is your time. Rushes does the
  repetitive edit for you, explains each decision, and hands you an editable timeline when you want to finish by hand.
- **Silence cutters** remove dead air, and that is all. Rushes also cuts retakes and filler words, adds captions,
  graphics, B-roll and sound, checks the result, and makes Shorts and thumbnails from the same run.
- **Clip generators** find short clips in a long video. Rushes edits the long video itself too, and you choose which
  windows become Shorts.

### Do I need a GPU?

No. Every stage runs on a plain CPU; a GPU (NVIDIA, AMD, Intel or Apple) is picked up automatically and makes the
picture stages much faster. See [docs/hardware.md](docs/hardware.md) and
[Edit on your own GPU with local models](docs/use-cases/local-gpu.md).

### Does my footage leave my computer?

No, unless you set something up that needs it: a hosted AI service, a remote GPU worker, or source cards that open web
pages you cite. [SECURITY.md](SECURITY.md#what-can-use-the-network) lists every case. Model weights are downloaded once,
hash-checked, by `rushes models fetch`. Rushes has no telemetry, and it turns off the usage reports ONNX Runtime sends
to Microsoft by default.

### Do I need an AI model or an API key?

No. Cuts, retake detection, captions, loudness and the quality gates are code. A language model is optional and only
proposes (titles, some edit choices); code validates. Use a local server (llama.cpp, Ollama, vLLM, LM Studio) or any
OpenAI-compatible API. In **Settings → AI services**, you can also [choose a signed-in program for text](docs/agents.md#using-a-model-inside-the-pipeline).

### What kinds of video does it edit?

One profile per video type: talking head, screen tutorial, vlog, vertical short, podcast, gameplay commentary, news
explainer and voice-over essay are built in, and `rushes profile new` starts your own. Guides by task:
[docs/use-cases/](docs/use-cases/README.md).

### Can I edit by hand afterwards?

Yes. Override any decision with `edits.json` or in the studio and re-run, or use the [timeline export](docs/how-to/nle-export.md)
for DaVinci Resolve, Premiere Pro, Final Cut Pro or Kdenlive.

## For AI agents

Agents drive Rushes the same way people do: run a command, read the JSON, edit a profile or `edits.json`, re-run.

- [`skills/rushes/SKILL.md`](skills/rushes/SKILL.md): how an agent drives Rushes end to end.
- Vendored skills with their licences and pins: [auto-editor](skills/auto-editor/), [HyperFrames](skills/hyperframes/),
  [video-use rules + cut-review filmstrip](skills/video-use/), [packaging doctrine](skills/packaging/).
- [`AGENTS.md`](AGENTS.md) for agents working on this repository; [docs/agents.md](docs/agents.md) for agents using it.

Setup prompt to paste into your agent:

```text
Install Rushes (pip install "rushes[asr]"), run `rushes doctor --json`, then read skills/rushes/SKILL.md from the
Rushes package or repository. Edit my take in ./footage with the talking-head profile. Change profiles or edits.json,
never code, and stop when out/qa.json passes. Do not publish.
```

## Contributing in 5 minutes

Rushes is built in the open, and the easiest contributions are small and concrete: a profile for a kind of video you
make, a graphics template, an adapter for a model you like, a sound pack, support for your language, a docs page.

```bash
git clone https://github.com/jordanallenlewis/rushes && cd rushes
uv sync --group dev                         # Python 3.11+, uv and FFmpeg on your PATH
uv run pytest -q -m "not budget and not e2e and not smoke"   # the unit tests: no GPU, no model downloads
```

1. Pick an issue: [good first issue](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3A%22good+first+issue%22)
   (about an hour), [help wanted](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3A%22help+wanted%22)
   (about a day) or [project](https://github.com/jordanallenlewis/rushes/issues?q=is%3Aopen+is%3Aissue+label%3Aproject)
   (about a week, mentored). Each one names the files to touch and how to test it. Comment to claim it.
2. Read [CONTRIBUTING.md](CONTRIBUTING.md): the map of where everything lives, and step-by-step guides for adding a
   profile, a graphics template, a provider or a sound pack.
3. Open a pull request. A maintainer answers quickly, and every contributor is credited below and in the release notes.

Questions and ideas: [Start here](https://github.com/jordanallenlewis/rushes/discussions/322) and
[Discussions](https://github.com/jordanallenlewis/rushes/discussions). Made something with Rushes? Post it in
[Show and tell](https://github.com/jordanallenlewis/rushes/discussions/categories/show-and-tell). Coding agents start at
[AGENTS.md](AGENTS.md); security issues go privately, see [SECURITY.md](SECURITY.md).

## Contributors

Thanks to everyone who has made Rushes better. You do not need to add yourself: once your first pull request is merged,
a check makes sure you are listed here (in the [all-contributors](https://allcontributors.org) style) before the next release.

<!-- ALL-CONTRIBUTORS-LIST:START - Do not remove or modify this section -->
<!-- prettier-ignore-start -->
<!-- markdownlint-disable -->
<table>
  <tbody>
    <tr>
      <td align="center" valign="top" width="20%"><a href="https://github.com/chenxiaokeng666-prog"><img src="https://github.com/chenxiaokeng666-prog.png?size=100" width="100px;" alt="chenxiaokeng666-prog"/><br /><sub><b>chenxiaokeng666-prog</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Achenxiaokeng666-prog" title="Code">code</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Numxhaux"><img src="https://github.com/Numxhaux.png?size=100" width="100px;" alt="Numxhaux"/><br /><sub><b>zkin</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ANumxhaux" title="Documentation">docs</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Iamgs05"><img src="https://github.com/Iamgs05.png?size=100" width="100px;" alt="Iamgs05"/><br /><sub><b>Iamgs05</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3AIamgs05" title="Code">code</a> · <a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3AIamgs05" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/MRVirus007"><img src="https://github.com/MRVirus007.png?size=100" width="100px;" alt="MRVirus007"/><br /><sub><b>Mohammed Rokerya</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3AMRVirus007" title="Documentation">docs</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/mehmetalikaner"><img src="https://github.com/mehmetalikaner.png?size=100" width="100px;" alt="mehmetalikaner"/><br /><sub><b>Mehmet Ali Kaner</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Amehmetalikaner" title="Tests">tests</a></td>
    </tr>
    <tr>
      <td align="center" valign="top" width="20%"><a href="https://github.com/kanalia7355"><img src="https://github.com/kanalia7355.png?size=100" width="100px;" alt="kanalia7355"/><br /><sub><b>kanalia7355</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Akanalia7355" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/Dani-Google"><img src="https://github.com/Dani-Google.png?size=100" width="100px;" alt="Dani-Google"/><br /><sub><b>Dani-Google</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ADani-Google" title="Code">code</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/NANA-YMS"><img src="https://github.com/NANA-YMS.png?size=100" width="100px;" alt="NANA-YMS"/><br /><sub><b>NANA-YMS</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3ANANA-YMS" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/2572604069-wq"><img src="https://github.com/2572604069-wq.png?size=100" width="100px;" alt="2572604069-wq"/><br /><sub><b>2572604069-wq</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3A2572604069-wq" title="Tests">tests</a></td>
      <td align="center" valign="top" width="20%"><a href="https://github.com/vidde7"><img src="https://github.com/vidde7.png?size=100" width="100px;" alt="vidde7"/><br /><sub><b>vidde7</b></sub></a><br /><a href="https://github.com/jordanallenlewis/rushes/pulls?q=is%3Apr+is%3Amerged+author%3Avidde7" title="Code">code</a></td>
    </tr>
  </tbody>
</table>
<!-- markdownlint-restore -->
<!-- prettier-ignore-end -->
<!-- ALL-CONTRIBUTORS-LIST:END -->

## Open source, for good

The Rushes core is Apache-2.0 and stays that way: nothing in it will be moved behind a paywall or taken out of the
open-source project. No contributor licence agreement either; what you contribute stays under the same licence as
everyone else's.

No GPU of your own? There is a quiet [Rushes Cloud waitlist](https://github.com/jordanallenlewis/rushes/discussions/324)
for when you don't have the hardware.

## Sponsors

Rushes is free and stays that way. If it saves you time, you can support its development through
[GitHub Sponsors](https://github.com/sponsors/jordanallenlewis). Sponsors at $25/mo and up are listed there.

## Status

Pre-alpha, under heavy development (v0.x). The CLI, the JSON contract (`rushes contract --json`), the profile format,
the stage contract and the output layout work today, and any 0.x minor release may change them in breaking ways; the
changelog says what changed and how to migrate. 1.0 comes only once the pipeline is stable and proven on real videos,
not on a date. The picture stages (subject matte, skin evening, background blur, camera overlay, motion graphics,
thumbnail cut-outs, on-screen redaction) each have their own QA gates. Some stages are still simple working versions
with the stronger tool on the roadmap (marked above and in each stage page). What each release added is in
[CHANGELOG.md](CHANGELOG.md); what comes next is in [ROADMAP.md](ROADMAP.md).

## About

Rushes is created and maintained by [Jordan Allen Lewis](https://jordanallenlewis.com/?utm_source=github&utm_medium=readme&utm_campaign=rushes). How the project is run is in [GOVERNANCE.md](GOVERNANCE.md); the rules for the name and logo are in [TRADEMARKS.md](TRADEMARKS.md).

## Acknowledgements

Rushes is glue and judgement on top of other people's excellent work: FFmpeg, whisper.cpp, faster-whisper,
auto-editor, pysubs2 and libass, DeepFilterNet, ffmpeg-normalize, gitleaks, RapidOCR, OpenTimelineIO, HyperFrames,
video-use and many more listed in the registry.

## License

Copyright 2026 Jordan Allen Lewis and the Rushes contributors. Licensed under Apache-2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)). Third-party tools keep their own licences; GPL, AGPL,
source-available and non-commercial components are only ever opt-in plugins, run as separate programs, and are
flagged in [components/registry.yaml](components/registry.yaml).
