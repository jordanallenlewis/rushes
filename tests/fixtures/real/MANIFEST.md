# Real footage

NASA footage from Wikimedia Commons, public domain (US federal government works).
NASA does not endorse Rushes. Times are seconds from the start of each supplied WebM
piece, with the end excluded. Numbers in source names identify pieces, not verified
timestamps in the full works.

| Source pieces | NASA title | URL |
|---|---|---|
| rocket-* | RS-25 Engine Test, 20 June 2025, Full Duration | https://commons.wikimedia.org/wiki/File:RS-25_Engine_Test_%E2%80%93_2025-6-20_%E2%80%93_Full_Duration_(SSC_2025-06-20_RS-25_Engine_Test).webm |
| spacewalk-* | NASA GoPro Spacewalk with Terry Virts | https://commons.wikimedia.org/wiki/File:NASA_GoPro_Spacewalk_with_Terry_Virts_720p_HD.webm |
| weld-90 | Orion Pressure Vessel V Final Weld | https://commons.wikimedia.org/wiki/File:Orion_Pressure_Vessel_V_Final_Weld_(20250801_Orion_ArtV-FinalWeld_VoY).webm |

The silent WebMs copy the video packets of the identically named source from a keyframe.
The weld excerpt shows only the seam and tooling. Faces elsewhere in weld-90 and weld-40
are excluded. The gold visor in spacewalk-1200 conceals the face.

| File | Source range (s) | SHA-256 |
|---|---|---|
| `rocket-frost.webm` | 5.356–6.356 | `24033f1eb838122143798aeeb4c544d1f40617e71809fd610f889f402cf50284` |
| `rocket-stand.webm` | 0–1.251 | `43274b1ba2a510ab20f749c5b66f8aa54ce3e707decd3e74cc3cf5a87bdd0562` |
| `spacewalk-120.webm` | 0–1.251 | `a9f86740e6c75bc83ae090a681f3cae7b5a78ed5953fde59e64eb8b0aaa9c75e` |
| `spacewalk-600.webm` | 0–1.251 | `b658e487a778c80cacd4e7b002eb0e6985d498682b3a1736672f5cd015f89ebf` |
| `spacewalk-1200.webm` | 0–1.251 | `5835e880b079bc45c51be2b45dc2f4817fcdaf761dcec1a192992287e0fa7bf2` |
| `spacewalk-1800.webm` | 0–1.250 | `9cdb561ef3941a8ac8bf7fef1d76d5704b00afb746f56b0985ab670a77b43125` |
| `weld-90.webm` | 6.715–7.715 | `0b8c47f9901b99fa7a2aa50df4aa04523222d1888b3f869b31b9928d34d2de9a` |
| `engine.mp4` | Four excerpts below | `e570c9101ce01f2c43da003deaabca7778a8d0f40a37be6e2f66e53ae5df1f33` |

## Engine film

The four RS-25 excerpts make 92 frames at 12 fps, scaled without cropping to 960×540
and encoded together as silent H.264 4:2:0 at CRF 26. The stand dissolves into the
frosted pipes from 2.75 to 3.25 s. The other joins are hard cuts.

For each view, `rushes.screen.screen_evidence` compared the native RGB frame at the
listed time to the frame 0.2 s later, using the same FFmpeg seek as the moves stage.
Each pair below gives source then film. The screen threshold is 1.0. All scores stayed
at least 0.82 below it and changed by less than 0.15. These measurements document
encoding fidelity. The tests use the visible facts in `facts.toml`.

| Piece | Range (s) | Sample (s) | Still fraction | Uniform fraction | Stable edges | Score |
|---|---|---|---|---|---|---|
| rocket-ignition | 7.600–9.100 | 8.350 / 0.750 | .191 / .197 | .193 / .124 | .000131 / .000139 | .163 / .173 |
| rocket-stand | 0–1.750 | .500 / 2.000 | .630 / .628 | .536 / .430 | .000005 / .000019 | .006 / .024 |
| rocket-frost | 5.356–8.772667 | 6.606 / 4.000 | .141 / .217 | .143 / .067 | .000021 / .000187 | .027 / .169 |
| rocket-shutdown | 3.500–5.000 | 4.250 / 6.916667 | .196 / .240 | .487 / .364 | .000000 / .000064 | .000 / .080 |

## Studio recording

`studio.mp4` (SHA-256 `4c4067e0438a26208055c47c55c99604907e7cffe200176e0eb4001e11a251c6`) is our own: Rushes Studio with its mock server
and the CC0 sample take, 36 frames at 24 fps, 1280x720, made with `node record-studio.mjs` in `ui/` (needs the UI's
dependencies and Playwright's Chromium). Licence: CC0 1.0, dedicated by the author for the recording (the studio's code stays Apache-2.0); the sample take it shows is CC0 too. No person, file path or hostname is shown.
