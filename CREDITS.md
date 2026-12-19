# Rushes film and README loop: credits and sources

Files: `rushes-film.mp4` (30.0 s, 1920x1080, 60 fps, H.264 + AAC 48 kHz stereo, -14 LUFS target) and the README
loop `docs/assets/demo/hero.webp` (7.0 s, 800x450, 30 fps, animated WebP).

## Footage

All footage is a US government work in the public domain. NASA does not endorse Rushes.

| Where | Source | Licence |
|---|---|---|
| The Rushes run shown as results (raw take, edited master, Short, thumbnails, captions, decisions) | One Rushes run (`nasa-interview` profile) on a 63.6 s trim of NASA SVS 14553, "NASA Earth Science Subject Matter Experts Interviews", https://svs.gsfc.nasa.gov/14553/ | Public domain; credit NASA's Goddard Space Flight Center |
| B-roll inside that master: temperature map | NASA SVS 5207, "Global Temperature Anomalies from 1880 to 2023", https://svs.gsfc.nasa.gov/5207/ | Public domain; credit NASA's Scientific Visualization Studio, data Robert B. Schmunk (NASA/GSFC GISS) |
| B-roll inside that master: sea-level globe | NASA SVS 4853, sea surface height change 1992-2019, https://svs.gsfc.nasa.gov/4853/ | Public domain; credit NASA's Scientific Visualization Studio |
| Raw pictures in the turning ring (stills only, never shown as Rushes results) | Stills from the Wikimedia Commons clips listed, with author and source URL each, in `SOURCES.json`: NASA, U.S. Space Force, USDA, BLM, U.S. Navy and individual uploaders (rockets, astronaut, food prep, guitar, drums, craft, carnival) | Public domain or CC0, per clip in that file |

The speaker's face and voice are not altered. The speaker is never full frame and never on the end card; the film
uses none of the master's audio.

On-screen credit, at the bottom of the film whenever NASA material shows:
"Footage: NASA GSFC / SVS, public domain"

## Type

- Inter (SIL Open Font License 1.1), from the official Inter release.
- DejaVu Sans Bold (Bitstream Vera licence / public-domain changes) for the caption words, matching the captions
  burned into the master.

## Brand

The Rushes mark and lockup from `docs/assets/brand` (white, solid, unmodified shape).

## Music and sound effects

Written and synthesized in code for this film (a Python script, not published): 120 BPM, A minor, kick, clap, hats, bass,
pads, plucks, riser, sub hit, ticks and key clicks, all generated from oscillators and noise with numpy. No samples, no
third-party recordings. Dedicated to the project under the repository's licence. The track leaves room for a voice:
every on-screen line has a 0.5 s lead-in and no line sits under a hit.

## Tools

Python, skia-python (BSD-3-Clause), numpy and scipy (BSD-3-Clause), OpenCV (Apache-2.0), Pillow (MIT-CMU / HPND),
FFmpeg with libx264 (GPL-2.0+) and libwebp (BSD-3-Clause) for encoding.
