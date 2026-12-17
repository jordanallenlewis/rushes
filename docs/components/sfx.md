# sfx

Generated from `components/registry.yaml`. Licence tiers: **core** (may be a hard dependency or a called program), **plugin** (opt-in, user-installed, out of process), **reference** (ideas only), **exclude** (not used).

## earshot (sound effects from words)

- **Tier:** core
- **Licence:** MIT (code); rendered sounds free for any use; learned sounds from CC0 / public-domain recordings
- **Pinned:** `v1.0.0`  **Update source:** `github:Leonxlnx/earshot`
- **Repo:** https://github.com/Leonxlnx/earshot  **Home:** https://leonxlnx.github.io/earshot-site/
- **Install:** `uv sync --group earshot (git dependency at the v1.0.0 commit; the PyPI name earshot is another project)`
- **Used by:** sfx  **Formats:** all  **Hardware:** cpu
- **Fallback:** the starter pack's synthesised sounds (sound.sfx_source = pack)

Optional local:earshot provider for the sfx capability (docs/generate.md). CPU only, no model download for make.

## Kenney audio packs

- **Tier:** core
- **Licence:** CC0-1.0
- **Pinned:** `n/a`  **Update source:** `manual:kenney.nl`
- **Repo:**   **Home:** https://kenney.nl/assets?q=audio
- **Install:** `fetch script into assets/sfx (CC0 may be redistributed)`
- **Used by:** sfx  **Formats:** all  **Hardware:** cpu
- **Fallback:** Freesound CC0 via API (token), @remotion/sfx (per-sound licences), game-sfx skill synth

Only CC0 audio may ship in the public repo. Sonniss GDC (royalty-free, no redistribution, no ML training), Mixkit and ZapSplat: point to, never ship.

