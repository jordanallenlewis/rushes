# motion

Generated from `components/registry.yaml`. Licence tiers: **core** (may be a hard dependency or a called program), **plugin** (opt-in, user-installed, out of process), **reference** (ideas only), **exclude** (not used).

## Cinetic Studio (optional card renderer, graphics/cinetic)

- **Tier:** core (flags: attribution)
- **Licence:** MIT
- **Pinned:** `v3.0.0`  **Update source:** `github:Leonxlnx/cinetic`
- **Repo:** https://github.com/Leonxlnx/cinetic  **Home:** https://github.com/Leonxlnx/cinetic
- **Install:** `user-installed from upstream: npx skills add Leonxlnx/cinetic --skill cinetic-studio (or copy skills/cinetic-studio), then the rushes[cinetic] extra (skia-python, uharfbuzz)`
- **Used by:** motion  **Formats:** all  **Hardware:** cpu
- **Fallback:** HyperFrames when available

The plugin process loads kinetic.py and lettering.py from a verified copy or a personal install ($RUSHES_CINETIC_DIR or an agent skills folder). Its Python tools make no network calls; its Remotion kit (not used) fetches sounds and logos only when asked. Credit Cinetic (MIT) when it draws your cards.

## LUMEN (generative shader backdrops)

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `3c544000253721f4da8be28c70e85ddb7911cb3f`  **Update source:** `github-commits:Leonxlnx/lumenshaders`
- **Repo:** https://github.com/Leonxlnx/lumenshaders  **Home:** https://lumenshaders.vercel.app
- **Install:** `rushes tools install lumen   (the upstream tree at the pinned commit, digest-checked; needs rushes[cards])`
- **Used by:** motion, thumbnail  **Formats:** all  **Hardware:** cpu, vulkan
- **Fallback:** the template's plain surface (graphics.backdrop = plain) and the gradient plate (none provider)

Optional local:lumen provider (docs/generate.md). Its own page is driven headless (Playwright Chromium, network refused, seeded); SwiftShader on CPU, about 0.2 s per 960x540 frame. Nothing vendored.

## HyperFrames

- **Tier:** core (flags: node22, telemetry)
- **Licence:** Apache-2.0
- **Pinned:** `0.10.63`  **Update source:** `npm:hyperframes`
- **Repo:** https://github.com/heygen-com/hyperframes  **Home:** https://hyperframes.heygen.com
- **Install:** `npm i -D hyperframes   (Node >= 22.19)`
- **Used by:** motion, captions, thumbnail, intro  **Formats:** all  **Hardware:** cpu
- **Fallback:** Remotion (plugin), ffmpeg drawtext/overlay

HTML/CSS/GSAP seeked in headless Chrome + ffmpeg. ~450 blocks; Apache skills. Corporate open-core (HeyGen); media-use skill has PostHog telemetry and provider hooks: disable. Needs Node >= 22.19 (check with rushes doctor). Not yet benchmarked inside Rushes.

## Bloodshot (optional layers and orbit film, graphics/bloodshot)

- **Tier:** core (flags: attribution)
- **Licence:** MIT
- **Pinned:** `0.1.0`  **Update source:** `github:anomalyco/bloodshot`
- **Repo:** https://github.com/anomalyco/bloodshot  **Home:** https://github.com/anomalyco/bloodshot
- **Install:** `rushes plugins install graphics/bloodshot --yes`
- **Used by:** motion  **Formats:** all  **Hardware:** cpu
- **Fallback:** Keep the recording if approved, otherwise stop for review.

One reviewed film using the native Scene3D tracer in a separate process. No compiler or linked FFmpeg. Include the MIT licence and third-party notices with the film. The upstream WGSL tracer skips the overlay mask.

## wgpu-native (Bloodshot card test build only)

- **Tier:** reference (flags: attribution)
- **Licence:** MIT OR Apache-2.0
- **Pinned:** `v29.0.1.1`  **Update source:** `manual:gfx-rs/wgpu-native`
- **Repo:** https://github.com/gfx-rs/wgpu-native  **Home:** https://github.com/gfx-rs/wgpu-native
- **Install:** `See docs/reference/bloodshot.md for the release machine.`
- **Used by:** motion  **Formats:** all  **Hardware:** gpu
- **Fallback:** The processor film needs no card runtime.

The optional test build selects MIT and keeps that licence alongside the executable. Review the linked dependencies and verify the coverage pass on real hardware before distribution.

## Node.js (a private runtime for HyperFrames)

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `v22.23.5`  **Update source:** `manual:nodejs/node (the 22.x LTS line; https://nodejs.org/dist/index.json)`
- **Repo:** https://github.com/nodejs/node  **Home:** https://nodejs.org
- **Install:** `rushes tools install hyperframes --yes   (fetches the pinned build below only when no Node >= 22.19 is found)`
- **Used by:** motion, captions, thumbnail  **Formats:** all  **Hardware:** cpu
- **Fallback:** the system Node when it is 22.19 or newer; RUSHES_NODE names any other

HyperFrames needs Node >= 22.19 and Debian 13 ships Node 20, so `rushes tools install hyperframes` offers this pinned build, verified against the sha256 above and unpacked into the user data folder (~/.local/share/rushes/node/<version>). RUSHES_NODE always wins; then the node recorded at install, this private build, node on PATH.

## Remotion

- **Tier:** plugin (flags: source-available)
- **Licence:** Remotion License (source-available; free for individuals / companies <= 3 people; 5.0 counts contractors)
- **Pinned:** `4.0.549 (pin 4.x)`  **Update source:** `npm:remotion`
- **Repo:** https://github.com/remotion-dev/remotion  **Home:** https://www.remotion.dev
- **Install:** `optional plugin; npm i remotion @remotion/cli @remotion/captions`
- **Used by:** motion, captions, thumbnail  **Formats:** all  **Hardware:** cpu
- **Fallback:** HyperFrames

Largest ecosystem (Elements, remocn MIT, @remotion/captions MIT, official skills). Not OSI-open, so never a core dep of a public MIT project.

## Revideo

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `v0.11.0`  **Update source:** `npm:@revideo/core`
- **Repo:** https://github.com/midrender/revideo  **Home:** https://re.video
- **Install:** `n/a (watch)`
- **Used by:** motion  **Formats:** all  **Hardware:** cpu
- **Fallback:** n/a

Last commit 2026-07-15; slower than HyperFrames. Watch list only. Motion Canvas (MIT, 3.17.2 from 2024) editor-first.

## Manim Community

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `0.22.1`  **Update source:** `pypi:manim`
- **Repo:** https://github.com/ManimCommunity/manim  **Home:** https://www.manim.community
- **Install:** `pip install manim`
- **Used by:** motion  **Formats:** explainer  **Hardware:** cpu
- **Fallback:** HyperFrames charts

Diagrams/maths animation for explainers; `manim render -qk scene.py Scene`.

## MLT / melt (Kdenlive engine)

- **Tier:** plugin (flags: gpl)
- **Licence:** LGPL-2.1 (framework); some modules GPL
- **Pinned:** `v7.42.0`  **Update source:** `github:mltframework/mlt`
- **Repo:** https://github.com/mltframework/mlt  **Home:** https://www.mltframework.org
- **Install:** `apt install melt`
- **Used by:** export  **Formats:** all  **Hardware:** cpu
- **Fallback:** OTIO export

The only full AND mature open NLE engine (since 2003). Optional backend: write .kdenlive/MLT XML so a human can open the auto-edit in Kdenlive; auto-editor already exports Kdenlive.

## dotlottie-web / lottie-web

- **Tier:** core
- **Licence:** MIT
- **Pinned:** `0.86.0`  **Update source:** `npm:@lottiefiles/dotlottie-web`
- **Repo:** https://github.com/LottieFiles/dotlottie-web  **Home:** https://lottiefiles.com
- **Install:** `npm (inside a HyperFrames composition)`
- **Used by:** motion  **Formats:** all  **Hardware:** cpu
- **Fallback:** HyperFrames' Lottie-to-MP4 tool

Use only Lottie animations whose licence allows commercial use (LottieFiles "Simple License" per file).

