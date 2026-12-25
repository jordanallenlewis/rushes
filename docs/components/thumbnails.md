# thumbnails

Generated from `components/registry.yaml`. Licence tiers: **core** (may be a hard dependency or a called program), **plugin** (opt-in, user-installed, out of process), **reference** (ideas only), **exclude** (not used).

## FLUX.2 [klein] 4B (local scene model, via diffusers)

- **Tier:** core (flags: weights-separate)
- **Licence:** Apache-2.0 (weights); diffusers Apache-2.0
- **Pinned:** `diffusers 0.43.0 (Flux2KleinPipeline); weights from the model repository's main branch`  **Update source:** `hf:black-forest-labs/FLUX.2-klein-4B`
- **Repo:** https://github.com/huggingface/diffusers  **Home:** https://huggingface.co/black-forest-labs/FLUX.2-klein-4B
- **Install:** `pip install "rushes[generate-local]"; hf download black-forest-labs/FLUX.2-klein-4B (the user runs it; Rushes never downloads the weights)`
- **Used by:** thumbnails  **Formats:** all  **Hardware:** cuda, rocm
- **Fallback:** the thumbnails stage's frame-and-plate recipe; next local image provider

Optional generate provider local:flux2-klein (rushes/generate/scene.py). Staged thumbnail scenes with no people; the real presenter is composited from the take, never generated. Needs a GPU with 10 GB and 3 GB of free system memory; its two halves are read from the files to the card one after the other, never together.

## pytesseract (Tesseract Python adapter)

- **Tier:** core
- **Licence:** Apache-2.0
- **Pinned:** `pytesseract 0.3.13`  **Update source:** `pypi:pytesseract`
- **Repo:** https://github.com/madmaze/pytesseract  **Home:** https://github.com/madmaze/pytesseract
- **Install:** `pip install 'rushes[ocr]'; install the tesseract executable with the operating system`
- **Used by:** thumbnail screen chrome removal  **Formats:** all  **Hardware:** cpu
- **Fallback:** deterministic horizontal-strip and UI-density heuristics

The Apache-2.0 Python adapter calls the Apache-2.0 Tesseract program as a subprocess; neither is vendored.

## ImageHash

- **Tier:** core
- **Licence:** BSD-2-Clause
- **Pinned:** `5.0.3`  **Update source:** `pypi:ImageHash`
- **Repo:** https://github.com/JohannesBuchner/imagehash  **Home:** https://github.com/JohannesBuchner/imagehash
- **Install:** `pip install ImageHash`
- **Used by:** thumbnail near-duplicate gate  **Formats:** all  **Hardware:** cpu
- **Fallback:** built-in scipy DCT pHash with the same 64-bit Hamming-distance gate

Optional convenience implementation; scipy is already a core dependency.

## Codex CLI (optional generate and creative-thumbnail provider)

- **Tier:** plugin (flags: cloud-key)
- **Licence:** Apache-2.0
- **Pinned:** `0.179.0`  **Update source:** `npm:@openai/codex`
- **Repo:** https://github.com/openai/codex  **Home:** https://github.com/openai/codex
- **Install:** `npm i -g @openai/codex   (user-installed; Rushes only calls the `codex` executable)`
- **Used by:** thumbnails, generate  **Formats:** all  **Hardware:** cpu
- **Fallback:** the local providers

Opt-in provider (data/generate/cli.toml); needs the user's own account. Never required.

