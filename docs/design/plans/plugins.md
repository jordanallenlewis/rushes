# Choosing plugins for a video

Design proposal, 29 December 2026. Someone asks, “Show how the three layers of the filter fit together in 3D.”
While they watch the first storyboard, they can see which computer could draw it, try a still and keep the original shot instead.
After the edit they can see what actually drew it.

For the implemented controls see [the plugin guide](../../how-to/plugins.md). Release stewards can
follow [the signed list procedure](../../reference/updates.md) and [the film and hardware checks](../../reference/bloodshot.md).

## Settings → Plugins

A **plugin** gives Rushes another way to do a job. That's the one word in the studio and guides.
**Models** is still where people choose model files and **Hardware** where they choose computers. Both link to the same installs.
Existing commands and profile names still work. Developers can track several components behind one plugin.
For example, installing HyperFrames can also bring Node and a browser.

Rushes comes with the catalogue, examples, ordinary cuts, captions and its own [drawn scenes](../../../src/rushes/storyboard/drawn.py).
The three motion plugins are each one press away on a compatible computer. None is needed to open the studio or finish a plain edit.
Each plugin gets one row with a choice of computer, including directly paired ones.

> **Cinetic** · On this computer · **Install**
>
> Bring the words of a title into place one at a time.
>
> About 50 MB to download · MIT · Runs on the processor

Beside each sentence a short, muted loop shows the result **made in Rushes by that version**.
People can pause, compare the same shot without it or turn sound on. Reduced motion gets a still with a text description.
Release tests make the loops from our own shapes and the [CC0 take](../../../examples/sample-take/MANIFEST.md).
Small verified copies ship for offline viewing before install, each with its recipe, rights, version and result hash.

Each row gives the download still needed, installed size, licence and use limits, cost, system, memory and graphics needs.
The row shows **Ready**, **Install**, **Update** or the precise reason it cannot run. **Remove** lists affected projects, shared files and space recovered.
Only idle Rushes copies can be removed. Approved choices stay marked missing until the person reinstalls. Personal installs can be disconnected.
The in-studio installer from [#1310](https://github.com/jordanallenlewis/rushes/pull/1310) (`feat/install-inside`) already proposes a thin progress bar, pause, resume, cancel, retry and **Details**.
Its shared job could take one plugin ID as well as the current group action. Leaving the page keeps progress. Failures open Details.
Setup, Hardware, the storyboard and Updates all show that same job. The person can keep editing with the current versions.

## What ran before the proposal

- [Cinetic](../../../src/rushes/engines/graphics_cinetic.py) already draws six kinds of card. Automatic selection prefers it when ready.
  Today Rushes imports two Python files from a private install or a skills folder. The plugin would move those imports into its own process.
- [HyperFrames](../../../src/rushes/engines/graphics.py) already draws HTML cards in a child process. It covers missing Cinetic and unsupported cards such as timed phrases.
  Its [locked install](../../../src/rushes/tools.py) checks the browser and offers a private Node. Rendering disables telemetry, self-updates and downloads.
  “Built-in” in the [guide](../../how-to/graphics.md) describes a renderer Rushes knows how to call. Its files still need installing.
- [LUMEN and earshot](../../how-to/add-ons.md) already make backdrops and sound effects. [WanGP](../../how-to/wangp.md) is a server the person runs.
  No Bloodshot engine exists here yet. A registry entry or a writing skill alone cannot make a scene.

## Which projects fit

These December 2026 sizes cover different things. A clean install on each system would replace [Setup's estimates](../../../src/rushes/tools.py#L521) with measured totals.
Windows, Mac and Linux are targets for testing. Only combinations that pass in Rushes get an Install button.

| First three | Licence and size | What runs where |
| --- | --- | --- |
| [Cinetic Studio](https://github.com/Leonxlnx/cinetic) for kinetic text | MIT. [3.0.0 Studio zip](https://github.com/Leonxlnx/cinetic/releases/expanded_assets/v3.0.0) 222 KB, about 50 MB with helpers by Setup's estimate. | CPU, Python, NumPy, Skia, HarfBuzz, local font and FFmpeg. Test wheels on Windows, Mac and Linux. The lettering path needs neither Node nor Remotion. |
| [HyperFrames](https://github.com/heygen-com/hyperframes) for cards timed to speech | Apache-2.0. [0.10.63 package](https://registry.npmjs.org/hyperframes/0.10.63) 28.5 MB unpacked. Setup estimates 250 MB including browser and Node. | HTML, CSS and JavaScript, Node 22.19+, headless Chrome and FFmpeg. Software drawing on Windows, Mac and Linux where the pinned browser exists. |
| [Bloodshot](https://github.com/anomalyco/bloodshot) for one exploded 3D view | MIT. About 5 MB per compiled film before runtime libraries. Its [Blood language and compiler](https://github.com/anomalyco/blood) are MIT too. | Native film, no Node. Apple Silicon Mac, headless Linux and experimental Windows x64 have different renderers. See below. |

| Other options | Licence and size | What they could add |
| --- | --- | --- |
| [LUMEN](https://github.com/Leonxlnx/lumenshaders) | MIT. [Pinned tree](https://data.jsdelivr.com/v1/package/gh/Leonxlnx/lumenshaders@3c544000253721f4da8be28c70e85ddb7911cb3f/flat) 8.37 MB of files plus browser. | Loop a brand colour behind an end screen. [Rushes](../../../src/rushes/generate/lumen.py) uses Playwright Chromium, WebGL2 or CPU SwiftShader. Test all three systems. |
| [earshot](https://github.com/Leonxlnx/earshot#install) | MIT. About 350 MB installed with libraries. | Make a matching click on the CPU. Python 3.10+, WAV, no weights. Test Windows and Linux and verify Mac wheels. The Git release is the right one. The PyPI name belongs to another project. |
| [WanGP](https://github.com/deepbeepmeep/WanGP) | [Community Licence 2.0](https://github.com/deepbeepmeep/WanGP/blob/main/LICENSE.txt). Video weights alone can take tens of GB. | Generate a missing shot. Python, PyTorch, NVIDIA or AMD on Windows or Linux. A Mac installer alone gives no assurance a model runs. Keep the external service opt-in. Check each model's rights, output credits and restrictions on paid hosting and embedding. |
| [Remotion](https://www.remotion.dev/docs/) | [4.x company terms](https://github.com/remotion-dev/remotion/blob/main/LICENSE.md), source-available. [4.0.549](https://registry.npmjs.org/remotion/4.0.549) 2.21 MB unpacked before CLI, browser and dependencies. | React, Node and headless Chrome on Windows, Mac and Linux. Individuals and for-profit companies with up to three employees qualify for free use under 4.x. Larger for-profit companies need a [paid licence](https://www.remotion.dev/docs/license/pricing). [5.0 would count contractors](https://github.com/remotion-dev/remotion/pull/3750). Manual only. |
| [Blender](https://www.blender.org/download/) | [GPL](https://www.blender.org/about/license/). 5.3 downloads about 366 MB Windows x64, 343 MB Apple Silicon, 388 MB Linux. | Render existing models with Cycles on CPU or a supported GPU. User-installed background executable, separate process. Keep its Python API outside Rushes. |
| [Manim Community](https://pypi.org/project/manim/0.22.1/) | MIT. 701 kB wheel before dependencies. | Explain an equation. [Python, Cairo and Pango](https://docs.manim.community/en/stable/installation/uv.html) on CPU across all three systems, optional LaTeX for formulae. Use fixed scenes. |
| [Vega-Lite](https://github.com/vega/vega-lite) with [VL Convert](https://pypi.org/project/vl-convert-python/1.9.0.post1/) | BSD-3-Clause. Python wheels 29.7–33.5 MB. | For a chart beyond the built-in ones, draw each step from checked numbers on CPU. Windows, Mac and Linux, no browser or Node. |
| [D3 Geo](https://github.com/d3/d3-geo) | ISC. [3.1.2](https://registry.npmjs.org/d3-geo/3.1.2) 255 kB unpacked before dependencies and map data. | Trace a route from local coordinates in a HyperFrames template on all three systems. Reuse its browser. Check boundary data rights separately. |

## Adding a plugin

The [registry](../../../components/registry.yaml) remains the one list under [ADR 0015](../adr/0015-component-registry-and-nightly-bumps.md).
It supplies the studio entries and release list. An extended [engine manifest](../../../src/rushes/engines/ports.py#L147)
describes one version and tells the storyboard exactly what it can ask for.

| Field | Example or rule |
| --- | --- |
| Identity | Stable ID such as `graphics/bloodshot`, family, protocol, version, compatible Rushes versions, adapter and template revisions. |
| Jobs | Controlled names such as 3D scene, kinetic text, chart, map or sound effect. List templates, supported writing systems, transparency and limits per renderer. |
| Inputs and result | Typed parameters with bounds, required assets, units, frame rate, dimensions, colour and audio format. Name the check, sample and alternative for each job. |
| Needs | System and architecture, libraries, CPU features, graphics API and driver, tested peak RAM, card memory, temporary space and timing for a stated workload. |
| Files and rights | Source, immutable revision, download and installed bytes, SHA-256 per file, dependencies, code and weights licences, tier, terms, credits and any fees. |

For an existing job a contributor could submit one registry entry, a small adapter or template and a contract test with a sample recipe.
For example, another chart renderer could take the same checked numbers and return the same kind of clip without changing the storyboard or adding a stage.
With [the subprocess protocol](../../../src/rushes/engines/subprocess_adapter.py) each process reads one JSON request on standard input, with `manifest`, `probe` or `run`.
It writes progress and one typed result on standard output. Large files travel in the job folder. A mismatch with the reviewed manifest stops the job.
The studio can list a plugin without running it. No project supplies executable names, install commands, scripts or a download address.

Keep [licence tiers](../adr/0003-licence-tiers-and-out-of-process-plugins.md) separate from the word people see.
The three optional renderers have permissive source licences. Review every helper, font, example and model separately.
Keep [the subprocess permission check](../../../src/rushes/engines/select.py#L34). **Install** authorizes verification and the sample test.
**Use for this video** grants that exact managed ID in the run's `plugins.allow`. **Allow in this style** saves it to the profile.
For existing installs, compare all file hashes first. Offer **Keep my copy** or **Install a verified copy** beside it. Unverified copies stay out of suggestions.
Preserve old IDs, explicit choices and personal folders. A matching name on the system path cannot replace a managed program.
Restricted plugins still require an explicit profile entry and terms acceptance. No bundling, core download, default or automatic suggestion.
Keep reference and excluded entries out of the choices. Show licences used before publishing.

**What a job can reach.** [Today's protections](../../../src/rushes/closed.py) filter the environment and block page requests.
Linux can isolate the network. Browser settings alone cannot confine native code, and checking returned paths cannot prevent other reads.
Run even probes and previews under OS restrictions inherited by all children. Try [Linux namespaces](https://github.com/containers/bubblewrap),
[Windows AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation) and a [Mac sandboxed helper](https://developer.apple.com/documentation/security/app-sandbox).
Allow read-only runtime files, required drivers and staged inputs, with a private temporary home and writable output only for this job.
No credentials, shares, outside files, host services or network access. A browser needing a local server gets only its own isolated endpoint.
Cap memory, time, children and output bytes. Cancel the whole process tree. Refuse escaping paths, links and unexpected results.
The first three plugins are reviewed by Rushes, pinned by hash and take only typed requests, so they may start with today's protections on every system.
These OS restrictions come before any plugin from someone else is offered. Until then only plugins on the reviewed list can be installed. Keep downloading in a separate trusted installer.

## How Bloodshot could draw the filter

The OpenCode team's [Bloodshot films are programs](https://github.com/anomalyco/bloodshot/blob/dev/.github/SECURITY.md).
Building one reviewed film in release tests and offering it for each tested system keeps the compiler off the editing computer.
Pin the Bloodshot commit, its matching Blood compiler and library sources together. The [0.0.23 compiler downloads](https://github.com/anomalyco/blood/releases/expanded_assets/v0.0.23)
alone are 114 MB on Windows, 124 MB on Mac and 126–128 MB on Linux. The standalone viewer cannot build the film.

| [Upstream setup](https://github.com/anomalyco/bloodshot/blob/dev/docs/setup.md) | What to test without a display |
| --- | --- |
| Mac with Apple Silicon, macOS 15+ | Render frames directly with Metal. Check MetalRT and the mask on the actual chip. Leave Intel Macs out. |
| Linux | Headless Vulkan with wgpu. Upstream tested AMD RADV and Mesa software Vulkan on x64. Test NVIDIA and Intel drivers separately. |
| Windows x64, experimental | Headless wgpu with Vulkan or Direct3D 12. Check the actual tracer used because some drivers fall back to CPU. |

Linux and Windows also need media and font libraries. Review the FFmpeg 8 builds and linked libraries before redistribution.
Avoid the Windows development build with GPL DLLs. Keep GPL programs separate and use a reviewed LGPL build where the external film needs linked FFmpeg.
An encoder test alone cannot tell whether a card can draw this scene. A short offscreen render checks the actual device, driver, memory and requested output after install or a driver change.
Without a card, try the CPU tracer only with a working software canvas, such as Mesa on Linux, and show the longer time.
Otherwise offer an eligible paired computer, a flat drawing of the same three layers or the recording.

1. The [graphics request](../../../src/rushes/engines/graphics.py#L51) sets the box, frame rate and duration. Map verified layer order, spacing and brand RGB values to bounded [film parameters](https://github.com/anomalyco/bloodshot/blob/dev/docs/editing.md) in `--params-json`. No project or model supplies Blood source.
2. For a texture, stage just the approved, trimmed, silent frames under a fixed asset ID. Usually the camera picture stays with Rushes, which places the result over it. No need to send the recording to draw a filter.
3. A full-screen view can use opaque frames. [Transparent PNG works for 2D](https://github.com/anomalyco/bloodshot/blob/dev/skills/bloodshot/references/rendering.md), but a 3D frame stays opaque. For an overlay use solid parts on black, no motion blur, with matching [linear colour](https://github.com/anomalyco/bloodshot/blob/dev/skills/bloodshot/references/grade.md#keep-a-negative) and [coverage mask](https://github.com/anomalyco/bloodshot/blob/dev/skills/bloodshot/references/rendering.md#inspect-the-light-passes) per frame.
4. Mark the parts as `matte_group=1`. Take alpha from the red channel of the `matte` EXR, undo premultiplication in linear light and clear pixels at zero coverage. MetalRT and the Linux and Windows CPU tracers supply this mask. The WGSL GPU tracer skips it. Offer a full-screen shot separately where only that path works.
5. Return a silent ProRes 4444 clip with straight alpha to `GraphicsRes`. Check the dimensions, rate, exactly `round(duration × fps)` frames and edges over light and dark footage. Reject a missing mask. Rushes handles placement, captions and sound.

## Settings → Updates

One [Updates page](../../../ui/src/components/UpdateSettings.svelte) for Rushes, plugins, models and supporting programs.
Each computer shows installed and tested versions, what changed, extra space, revised terms and **Update**, **Later** or **Keep this version**.
For example, “The new version fixes a dark edge on transparent titles. Your current video will keep its version.”
The app keeps its existing update schedule. Plugins, models and programs share the following check.

**When and where.** The studio checks at the first idle moment and then at most once every 24 hours while open.
The existing **Look for updates automatically** switch starts on for new installs and respects any previous opt-out. **Check now** works separately.
The proposed address serves one signed file, identical for everyone, covering all systems and versions.

`https://github.com/jordanallenlewis/rushes/releases/download/catalog-v1/catalog.json`

The public request carries no account, cookies, identifiers, parameters, machine details, installed list or project data.
The host sees the usual connection address and time. Rushes compares versions locally. It contacts publishers only for chosen downloads.
Offline or switched off, automatic requests stop. The last verified list and date remain visible. A failed check waits until the next day.
Installed versions still work offline. An offline machine can install a complete cached copy while its approval remains valid.
Opening a project or running an edit at the command line never triggers this check. Only the local owner can start an install or change the switch.

**Which releases qualify.** The [nightly check](../../../src/rushes/deps.py#L244) follows upstream versions and weight revisions for maintainers.
Candidates wait seven days, then go through licence review, locked dependencies, a clean install, sample comparisons and a reviewed pull request.
After merge, release CI signs only combinations that passed. Manual pins face the same tests. The list carries per-system hashes, compatible Rushes versions,
release notes, expiry and a rising list number. The app and CLI verify the whole list with a public key shipped in Rushes.
The desktop's [unsigned version list](../../desktop.md#what-is-signed-and-how-to-check-it) cannot authorize these downloads.
Reject altered, older or expired lists. Keep working installs, block known withdrawals and explain the safe replacement. Refresh signatures before expiry.

**What changes.** The check covers every installed ID, including speech and other model files, Node, Chrome, FFmpeg, command-line helpers and shared dependencies.
App-owned files update with Rushes. System packages, personal folders and external services show a tested version or **Cannot verify**. Their owners handle changes.
Checks only announce updates. The person chooses what to install. Manual pins stay selected. Changed permissions, terms or costs need fresh consent.

1. **Update** waits for idle time. Preparation pauses if an edit starts. One lock covers the switch and the start of any edit, preview, export or paired job. Each edit holds its exact versions until it finishes.
2. The installer counts the download, unpacked files, test, previous copy and edit on each disk, [leaving the smaller of 10 GB or 5% free](../../../src/rushes/copies.py#L83). A full disk pauses the job and shows how much space to free.
3. Build on [readiness](../../../src/rushes/readiness.py), [model downloads](../../../src/rushes/models.py) and [speech downloads](../../../src/rushes/speech_model.py). Resume into a new folder and verify each file's size and hash, including helpers. Run installers only from reviewed recipes with locked packages and automatic install scripts off.
4. Once idle, Rushes rechecks approval and tests the candidate privately. It renders a tiny scene, transcribes known speech, makes a mask or encodes a clip, then checks the actual content. A successful test lets it switch one pointer to the complete set by atomic rename.
5. Failure, timeout or an interrupted switch automatically returns to the last good set. “The test title came out blank. We restored the previous version.” Mark the failed hash to avoid a retry loop. A failed first install stays unavailable.
6. Keep the previous working set and any versions pinned by projects. **Undo update** restores a safe set. A known withdrawal blocks restoration too.

## What the storyboard suggests

In the [storyboard](../../../ui/src/views/StoryboardView.svelte), put the choice beside **what you see** on the [selected part](../../../ui/src/components/BeatPanel.svelte).
For the filter, show a small still of the layers apart alongside the original camera frame.

> **Part 4 · How the filter fits together**
>
> “You asked for 3D, so Bloodshot could separate the three layers on your paired RTX 5080 in about two minutes.”
>
> **Use Bloodshot** · **Keep the close-up** · **Don't suggest Bloodshot again…**

That time is illustrative. An estimate needs a matching measurement for the same film, renderer, card, resolution and quality.
Multiply time per frame by frame count and add startup, queue and transfer. Without evidence show **No estimate yet**.
After permission, the plugin draws one small still using the scene's data, camera and colours. Until then the catalogue still says **Example**.
For a missing compatible plugin, **Install here** shows its size alongside the working alternative. Installing leaves the choice open.

**No** can mean **Just this scene**, **For this video** or **Always**. Remember the first by part and suggestion across a refresh,
the second in project history and the third in private preferences for future videos. Show what each would hide. Undo in the storyboard or reset in Plugins.
Respect the choice on regeneration and on paired computers. Never rewrite a previously approved edit in the background.

### How a suggestion earns its place

1. At project start Rushes reads the maker's words, style, brand, enabled references and prior refusals. Alongside the [light read](../../../src/rushes/storyboard/read.py), it collects installed versions and recent tests here and on enabled paired computers. The first sketch need not wait for a worker.
2. For each kept part in the [rules sketch](../../../src/rushes/storyboard/propose.py), what would help the viewer? The words, available footage, timing and safe space may rule out an effect. A clear shot needs no extra drawing. A card still needs the maker's request. Someone saying “3D” in the recording gives no such permission.
3. A requested title can use Cinetic. Words that need to arrive as the speaker says them can use HyperFrames. The 3D filter can use Bloodshot when the layer order is known. Otherwise the person can supply it or keep the shot. A chart or map already drawn well by Rushes can stay as it is.
4. Explicit choices, job switches, licence terms and refusals come first. Each remaining template needs the right facts, fonts, output format, allowed computer, available memory, disk, time and budget. Only a verified installation with a passing test can run. A missing compatible plugin can only offer installation.
5. Rank exact matches to the request first, then matches to the chosen style, ready local work, earlier estimated finish and stable ID. A tie with the recording keeps the recording. Give one sentence explaining the choice and an alternative without plugins. Recheck just the affected parts when an offer changes.

For example, “only simple cuts” rules out an animated title. “Show the total as I say it” offers a single callout at the spoken number.
If the style prefers little movement, the alternative could be the same number drawn once and held still. No verified number means no callout.

**Optional refinement.** With no model the rules produce the whole suggestion. With permission the existing [storyboard job](../../../src/rushes/llm.py#L893)
can rank a short list of eligible part and plugin IDs or choose none. Use the local or explicitly chosen service under the existing disclosure and cost limits.
Send only necessary text, never machine details. Pictures need separate `llm.frames` permission. Treat shared tips and transcripts as data.
Check the reply against the offered IDs, supporting facts, references and current eligibility. Code supplies hardware, time and cost.
Reject invented plugins, extra actions and unsupported claims. Allow one correction, then keep the rules result. Replay uses the recorded choice.
These three plugins run locally or on an allowed computer without a fee per render. No paid service, media transfer or generation is enabled by a suggestion.
Before a paid request show its estimated charge and remaining budget. An unknown cost needs a separate yes. **No AI** leaves all three renderers usable.

**Paired computers.** Extend [readiness](../../../src/rushes/readiness.py) with dated, verified IDs, hashes, versions, renderer tests and room for work.
Use local descriptions. An old or missing reply means unknown. The [worker](../../../src/rushes/worker.py#L471) and [remote selector](../../../src/rushes/engines/remote.py#L1382)
currently limit remote engines to in-process ones and the selector expects a GPU. Add a narrow route for reviewed graphics requests on permitted, directly paired workers.
Both ends check the exact version, template, rights, sandbox and free resources before sending approved inputs. The owner there controls installation.
Only the typed request and needed assets travel. A worker cannot supply code, choose another version or forward the job.
The worker reserves memory, rechecks before drawing and returns the actual version and file hashes with the clip.
Placement and busy settings still apply. On disconnect, wait within the chosen limit, stop or use an agreed fallback.

## What the edit proves

- **Offered.** Extend `work/storyboard/proposal.json` per beat with its stable ID, purpose, source anchors, references and versions, eligible candidates, recommended ID, reason, computer, estimate source, preview ID and plain alternative. Record why none fit. Keep paths and private preferences out.
- **Chosen.** Put accept, decline and change in the existing [edit log](../../../src/rushes/storyboard/edits.py), with the same undo in the studio and CLI. [Approval](../../../src/rushes/storyboard/approve.py) freezes the choice in `storyboard.json` with plugin, template and file hashes, version, parameters, input hashes, target, timing and agreed fallback. Changing it reopens only that part. Old boards without choices keep working.
- **Drawn.** [Binding](../../../src/rushes/storyboard/bind.py) ties each choice to its words in `work/pins/graphics.json`. The [graphics stage](../../../src/rushes/stages/graphics.py#L356) finds the output frames and selects per cue. The runner records the verified program it launched, version, computer, backend, licence, request and output hashes, frame range and result in `work/graphics.json`. A cache hit needs the original evidence and matching bytes.
- **Visible.** Match the clip hash to the overlay the compositor read. Extend [storyboard_match](../../../src/rushes/storyboard/check.py) to sample the finished master at the expected times and positions against that drawing. Show inconclusive comparisons as **Could not tell**. A missing receipt, substituted clip or unexplained difference fails the final check.

Show **Suggested**, **Used** and **Why it changed** beside the result and in `out/features.json` and `out/qa.json`.
Replace [the fixed Cinetic preference in the report](../../../src/rushes/toolreport.py#L92) with the best eligible choice per cue.
Keep the [job report](../../../src/rushes/job_report.py) and [#815](https://github.com/jordanallenlewis/rushes/issues/815) check for missing skill versions on model requests.
Following [#1284](https://github.com/jordanallenlewis/rushes/issues/1284), record which references were given, what each choice took from them and what can be measured on screen.
Check any cited ID against the request. Record “none fit” or “switched off” where applicable. Missing required evidence fails the check. Visual similarity is a score.
Start with today's style and skills. The full library can come later. A prompt mentioning a plugin is no evidence it ran.

**When drawing fails.** “Bloodshot ran out of memory. We kept the close-up you chose instead.” Write `adjusted` or `not_possible` and why in `work/followed/graphics.json`.
An approved alternative gets its own checks. Without one, hold a required shot for **Retry** or **Keep the recording**. Never silently lose a credit.
Bad inputs, broken isolation and cancellation stop the job. The existing `first_choice` check still fails an unexpected fallback when the first choice was ready.
Key each render by approved inputs, engine, backend, helper and template versions, brand and settings. A fallback gets its own key.
Timing estimates and machine names stay out. Declare stage reads and update the storyboard's style keys together.

## Build order

**First release.** Three working plugins, one choice per scene, paired availability, one Updates list and proof in the finished video.
Start with a title, a timed phrase and the three-layer view. Existing card types still work. Each renderer gets its own pull request.
The release test starts with a fresh studio and no model. It installs the three from the storyboard, accepts two suggestions, declines one,
finishes the edit offline and shows exactly what ran. A failed update between two edits leaves the first edit reproducible.

| Pull request | What to deliver | Tests before merging |
| --- | --- | --- |
| 1. Catalogue | Manifest, supported jobs, inventory shared by Setup, Plugins, `doctor` and the CLI. | Old installs, unknown IDs, terms, false capabilities and listing offline without executing anything. |
| 2. Separate jobs | One launcher with today's protections, typed requests, limits and cancellation. OS restrictions follow in their own pull request, before plugins from others. | Fake renderer with a clean environment, bad paths, malformed replies, timeout and the whole process tree ended. |
| 3. Updates | Signed list, single check, version folders and rollback for plugins, tools and models. | Fake clock, empty request data, disabled checks, wrong signature, stale list, corrupt file, interrupted switch, full disk, simultaneous edit and failed sample for each kind. |
| 4–6. Renderers | Cinetic, HyperFrames, then Bloodshot. Each brings its installer, real example, fallback and measurements. | Check fonts, word timing, headless output, driver changes, CPU, alpha edges and exact frames on every advertised build. |
| 7. Paired work | Owner-approved preparation, inventory, transfer and receipts. | Old worker, mismatched hashes, permission denied, busy, disconnect and a shot made on the other computer. |
| 8. Storyboard | Rules, optional ranking, previews, three refusal scopes, edits and approval. | No model, invented ID, missing facts, no useful effect, missing plugin, captured request with skills, privacy, undo, replay and matching Python and studio results. |
| 9. Finished edit | Per-cue rendering, cache, reports and checks. | One edit uses all three. Swap a clip, lose a receipt, reuse an old cache, exercise agreed fallback and verify the master. |
| 10. Studio | Plugins and Updates, shared progress, controls on the part, guides and showcase. | Fresh install, keyboard, reduced motion, leave and return, remove shared files safely, restart offline and finish without plugins. |

Use small fixtures for routine tests. Request full CI for pipeline, stage and rendering changes. Publish only after real renders pass on the listed machines.
**Later** could bring LUMEN and earshot into the same page, then charts, routes and Manim where the built-in drawing falls short.
Keep arbitrary user programs, external servers and commercial licences outside the first three installs.
