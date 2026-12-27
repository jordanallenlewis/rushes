# Optional add-ons

Each one is pulled from its own project when you install it. Rushes contains none of their code.

| Add-on | What it adds | Install |
|---|---|---|
| [Cinetic Studio](https://github.com/Leonxlnx/cinetic) | Typographic motion cards: words arrive one by one, an accent stroke opens under the title ([guide](graphics.md#4-optional-the-cinetic-renderer)) | pulled from upstream: `npx skills add Leonxlnx/cinetic --skill cinetic-studio`, then `pip install "rushes[cinetic]"` |
| [LUMEN](https://github.com/Leonxlnx/lumenshaders) | Generative shader backdrops behind cards and end screens ([guide](../generate.md)) | pulled from upstream at a pinned commit: `rushes tools install lumen` (needs `rushes[cards]`) |
| [earshot](https://github.com/Leonxlnx/earshot) | Sound effects made from plain words, on the CPU, timed to cuts and cards ([guide](../generate.md)) | pulled from upstream at a pinned release: `pip install "earshot @ git+https://github.com/Leonxlnx/earshot@v1.0.0"` |
| [WanGP](https://github.com/deepbeepmeep/WanGP) | Generated B-roll clips, music beds, stills and voice lines from open models on your own GPU ([guide](wangp.md)) | pulled from upstream: you install and run WanGP yourself, then point a profile at it |
