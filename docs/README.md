# Rushes documentation

Rushes is a free, open-source video editor that runs AI on your own machine: you steer every edit, or let it run hands-off. It runs on a CPU and is faster with a GPU.

The docs follow the [Diátaxis](https://diataxis.fr/) layout: a tutorial to learn, how-to guides for tasks, reference
to look things up, explanations for the reasons.

## Tutorial

| Page | What |
|---|---|
| [tutorials/first-video.md](tutorials/first-video.md) | The sample take from raw footage to a checked master, then one change and a re-run |

## Use cases

| Page | What you get |
|---|---|
| [use-cases/local-gpu.md](use-cases/local-gpu.md) | Edit on your own GPU with local models; what runs where and what leaves the machine |
| [use-cases/screen-recording-tutorial.md](use-cases/screen-recording-tutorial.md) | A screen recording turned into a captioned tutorial with your camera in a corner |
| [use-cases/podcast-clip.md](use-cases/podcast-clip.md) | A podcast clip cleaned up, levelled and captioned (wide shot only today) |
| [use-cases/shorts-from-long-video.md](use-cases/shorts-from-long-video.md) | Vertical Shorts cut from a long video, and how the windows are chosen |

## How-to guides

| Page | What |
|---|---|
| [how-to/install.md](how-to/install.md) | Install Rushes and check it with `rushes doctor` |
| [how-to/compute.md](how-to/compute.md) | Choose where the heavy steps run: this computer's GPU, a remote GPU worker or the CPU only, per step |
| [how-to/two-computers.md](how-to/two-computers.md) | Your device mesh: pair the devices on your network with a code, and let them share the heavy steps of an edit |
| [how-to/gui.md](how-to/gui.md) | Open the studio in your browser (`rushes serve`), also from another computer on your LAN |
| [desktop.md](desktop.md) | The desktop app: install, update, uninstall, check the signatures; for the maintainer, the signing setup |
| [styles/](styles/README.md) | Ten starter styles for the first day: what each is for, what it needs, why it looks that way |
| [how-to/first-run-profile.md](how-to/first-run-profile.md) | Build a first profile by answering questions or inspecting a local reference video |
| [how-to/background-blur.md](how-to/background-blur.md) | Blur the room behind a speaker and even out skin (matte, skin, bokeh) |
| [how-to/camera-overlay.md](how-to/camera-overlay.md) | Put your camera over a screen recording, clear of the action, captions and cards |
| [how-to/broll-interview.md](how-to/broll-interview.md) | Keep the interview audio while B-roll fills the frame and the speaker moves to a corner |
| [how-to/make-pictures.md](how-to/make-pictures.md) | Make a clip, a photo or a drawing for a part of the storyboard, and choose from a few versions |
| [how-to/wangp.md](how-to/wangp.md) | Generated B-roll clips, music beds, stills and voice lines from a WanGP you run yourself |
| [how-to/voiceover.md](how-to/voiceover.md) | Narrate a screen recording from a written script: synthetic voice at cue times, picture holds on overruns |
| [how-to/graphics.md](how-to/graphics.md) | Lower third, link cards, chapter and end cards, in your brand |
| [how-to/footage-log.md](how-to/footage-log.md) | Log a folder of rushes (length, speech, pauses, repeated attempts, shake, tilt) and find a spoken line (`rushes log`) |
| [how-to/card-template.md](how-to/card-template.md) | Write a card template of your own from a built-in one, and make the template lint pass |
| [how-to/credit-footage.md](how-to/credit-footage.md) | Burn a credit line on screen while credited footage is visible (`graphics.credit`) |
| [how-to/draft.md](how-to/draft.md) | Review a fast 480p/720p draft (placeholder graphics, final captions) before the full render |
| [how-to/add-ons.md](how-to/add-ons.md) | Optional add-ons: motion cards, shader backdrops, made-up sound effects, generated B-roll |
| [how-to/nle-export.md](how-to/nle-export.md) | Finish an edit in Premiere Pro, Resolve, Final Cut Pro or Kdenlive: every decision on its own track (`rushes export`) |
| [how-to/write-an-engine.md](how-to/write-an-engine.md) | Add an engine: in process (permissive) or as an opt-in plugin executable |
| [remote-workers.md](remote-workers.md) | Run heavy engines on another machine's GPU over the LAN |
| [agents.md](agents.md) | Drive Rushes from an AI agent |
| [how-to/mcp.md](how-to/mcp.md) | Connect an agent program over MCP, let it make a video, and choose what it may sign off |
| [review.md](review.md) | Check an edit with `rushes review` (filmstrip + waveform at each cut, gate table) |
| [how-to/nightly.md](how-to/nightly.md) | Try the latest `main`: the rolling nightly wheel and container image, with checksum and attestation checks |
| [how-to/sign-off.md](how-to/sign-off.md) | Sign off cut, look and package before the final render (`rushes signoff`) |
| [how-to/feedback.md](how-to/feedback.md) | Give feedback on a draft by decision id (`feedback.json`, `rushes feedback apply`) |
| [how-to/copy-a-look.md](how-to/copy-a-look.md) | Give Rushes a finished video whose look you like, and edit your recordings that way |
| [how-to/house-style.md](how-to/house-style.md) | Write your house style as measurable targets and score each run (`style.targets`, `rushes style-match`) |
| [how-to/release-notes.md](how-to/release-notes.md) | Write the release notes: the opening, highlights, install and thanks above the generated changelog lists |
| [how-to/reproduce-examples.md](how-to/reproduce-examples.md) | Fetch a public example by hash, compare a run by tolerance, and build its layer reel |
| [how-to/eval.md](how-to/eval.md) | Measure edit quality across several takes with `rushes eval` |

## Reference

| Page | What |
|---|---|
| [reference/](reference/README.md) | Index of the generated reference pages |
| [reference/cli.md](reference/cli.md) | Every command and flag, error kinds and exit codes (generated) |
| [reference/telemetry.md](reference/telemetry.md) | The anonymous usage reports, not switched on yet: every field, its reason, and how to switch them off |
| [reference/events.md](reference/events.md) | The progress event stream of `rushes run`: types, fields, framing |
| [profile-reference.md](profile-reference.md) | Every profile key (generated from the schema) |
| [stages/](stages/README.md) | One page per stage: why this tool, alternatives, keys, inputs/outputs, gates, GPU backends |
| [components/](components/README.md) | Every third-party component (generated from `components/registry.yaml`) |
| [hardware.md](hardware.md) | CPU baseline, GPU acceleration per stage, extras to install |
| [models.md](models.md) | Model weights: listing, fetching, hashes, licences |

## Explanation

| Page | What |
|---|---|
| [architecture.md](architecture.md) | Layers, the stage contract, the files every stage writes |
| [explanation/surfaces.md](explanation/surfaces.md) | Command line, browser studio, desktop app or hosted: what each is for, its pros and cons, and what exists today |
| [explanation/pipeline-order.md](explanation/pipeline-order.md) | Why the stages run in this order: a layered picture, derived outputs built from layers, the master as a leaf |
| [explanation/caching.md](explanation/caching.md) | How Rushes decides what to re-run: stage keys, the range cache, remote workers |
| [explanation/matting.md](explanation/matting.md) | Mattes on video: engines, temporal filtering, how stability and halo are judged |
| [explanation/matting-benchmark.md](explanation/matting-benchmark.md) | A real `rushes bench matte` run: speed, memory, stability and halo per engine |
| [explanation/agent-sessions.md](explanation/agent-sessions.md) | Your own agent program driving Rushes through `rushes mcp` and the `agent` port |
| [explanation/comparison.md](explanation/comparison.md) | Rushes next to cloud editors, desktop NLEs, AI shorts tools and cut-only CLI tools: what each kind does, and what each does better |
| [profiles.md](profiles.md) | The profile concept: one file per video type, `extends`, brand, platform and hardware layers |
| [explanation/house-style.md](explanation/house-style.md) | House style: a profile you refine until Rushes edits like you (settings, measurable targets, learning, locks) |

## Project

| Page | What |
|---|---|
| [ROADMAP.md](ROADMAP.md) | What 1.0 promises, which milestones gate it, where to help |
| [../ROADMAP.md](../ROADMAP.md) | The open issues in every milestone |
| [../CHANGELOG.md](../CHANGELOG.md) | Every change, per release |
| [design/DESIGN.md](design/DESIGN.md) | The design for v0.2 to v1.0: principles, architecture, every stage, budgets, risks |
| [design/PLAN.md](design/PLAN.md) | The phased implementation plan with tasks and acceptance tests |
| [design/GLOSSARY.md](design/GLOSSARY.md) | The project's vocabulary |
| [design/adr/](design/adr/README.md) | Architecture decision records |

## Project

| Page | What |
|---|---|
| [../GOVERNANCE.md](../GOVERNANCE.md) | Who leads Rushes, how decisions are made, how to become a maintainer |
| [../TRADEMARKS.md](../TRADEMARKS.md) | How the Rushes name and logo may be used |
