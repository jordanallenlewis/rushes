# README demo: provenance and licence

| File | What | Licence |
|---|---|---|
| `hero.webp` | 9.95 s seamless silent loop as an animated WebP, 1600x900 (shown 800 px wide), 20 fps, 199 frames, 4.9 MB, see-through rounded corners (the README hero): the name filled with the recording, the recording as a strip whose dull parts are cut and drop out, a cut part dragged back, the liftoff, the climbing rocket reframed as an upright video | Public domain footage; the motion design, type and mark are Apache-2.0 like the repository (the mark also follows `docs/assets/brand/README.md`) |
| `before-after.webp` | 24 s silent loop as an animated WebP, 800x490, 12 fps (the Example section): a wipe between the raw take and the Rushes edit of the same moment, over a strip of the raw take's cuts | Public domain footage; the frame, labels and strip are Apache-2.0 like the repository |

`hero.webp` is drawn in code (Python with skia-python) from one recording, NASA's coverage of a rocket launch. The cuts
are those of one Rushes run on a 65.6 s part of it: the parts that dim and drop out are the ones the run cut, and
the sound under the pictures is the recording's own level. The part that a pointer drags back shows an editor
overruling a cut; it was staged for the loop. The upright picture at the end shows a later moment of the same coverage;
its crop follows the rocket and was measured by a small script for the loop, not taken from a Rushes run. The rows of
pictures and the frame are drawings of the idea, not screenshots of the studio. The engine close-ups were cleaned of
compression blocks, sharpened and given light grain; no content was added, removed or generated, and the shots play at
their natural speed.

The loop links to a 30 s film with sound, `rushes-film.mp4` (1920x1080, 60 fps, H.264 + AAC, -14 LUFS), published on
the `media` branch so the video stays out of the main history. The film is drawn the same way from one Rushes run of
`examples/profiles/nasa-interview.toml` on a 63.6 s trim of the SVS 14553 interview: its raw take, waveform, cut list,
word timings, captions, B-roll decisions, master, Short and thumbnails. Every number on screen comes from that run
(63.6 s in, 54.1 s out, 11 cuts, 5 fillers, 2 repeats, 2 false starts, 23 caption lines, -24.7 to -14.0 LUFS). The
ring's raw clips are stills from public-domain and CC0 Wikimedia Commons videos (NASA, U.S. Space Force, USDA, BLM,
U.S. Navy and individual uploaders), shown only as raw pictures, never as Rushes results. Type: Inter (OFL-1.1) and
DejaVu Sans Bold for the caption words, rendered into the pixels. The film's music and sound effects are synthesized
in code for it, with no samples or third-party recordings. The speaker is never full frame and is not on the end card;
their face and voice are not altered, and the film uses none of the master's audio.

The loop's 3840x2160 master is not committed: large media stays out of git history (see `docs/design/demo-plan.md`,
section 4).

Use: the README hero (`hero.webp`), the Example section (`before-after.webp`), and the docs. Not as the link-preview / social card or `og:image` on its
own, and never the speaker there (the card is `docs/assets/brand/og-image-1200x630.png`).

## Decision (maintainer, 2026-12-10)

Since 2026-12-24 the hero shows a rocket launch, with no identifiable person and no NASA insignia in close-up. The
decision below still covers `before-after.webp` in the Example section and the 30 s film; the credit line under the hero
now names the footage of the loop, and the Example section credits its own.

The README hero is this public-domain NASA example. NASA's media guidelines say current employees' likenesses should
not appear on promotional material; after weighing that, the maintainer decided on 2026-12-10 to keep the NASA
interview as the hero, with these mitigations:

- a visible credit line under the hero: "Footage: NASA / Goddard Scientific Visualization Studio (public domain). NASA
  does not endorse this project.";
- no NASA logo or insignia in any frame or caption (none is visible in the trim, and the profile adds no lower third
  or title card);
- neutral wording that shows what the tool did, never that NASA or the speaker uses or endorses it;
- not used as the social card or `og:image`, except one speaker-free B-roll frame (the globe) inside the studio
  screenshot on the card (maintainer, 2026-12-16): no person, no NASA insignia, no endorsement wording.

The footage is a US government work in the public domain, so it meets the repository's media rule (AGENTS.md rule 7).
It is the one documented exception to the sample-take rule on identifiable people without a written release.

sha256:

```text
0c29aeb363cd983505fe0857645d14f23a1bffe3639b07976c5b054b4120d4a1  hero.webp
f46d68943d900b204a9cfe7960194965f7e5fc00688de84e8d888e5d4b6a172e  before-after.webp
e3a83fbab66a4e274dc675a97f68a15fae2f9354969f3900f2c5cd0f102ec81e  rushes-film.mp4 (media branch)
```

## Source footage

| Role | Source | Used | Licence | Credit requested by the source |
|---|---|---|---|---|
| Hero loop: rocket launch | NASA image library `KSC-20260401-VP-JCR01-0001`, "Artemis II Live Launch Coverage 4K Tech Feed", https://images.nasa.gov/details/KSC-20260401-VP-JCR01-0001-Artemis_II_Live_Launch_Coverage_4K_Tech_Feed-M19183 (3840x2160, 59.94 fps; the working trim, 20070-20340 s of the feed, has sha256 `6877685e2e18f8538888eeaafd8049cb72c72d9a600a3f693b099724c365cb61`) | the take: about 20116.6-20182.1 s of the feed; the upright picture: about 20183.5-20186 s | Public domain (US government work) | NASA / Kennedy Space Center |
| A-roll: interview (Example section and film) | NASA SVS 14553, "NASA Earth Science Subject Matter Experts Interviews" (2024-03-25), https://svs.gsfc.nasa.gov/14553/, file `Gavin_SVS_Final_Questions_2.mp4` (3840x2160, 29.97 fps, 631.3 s, sha256 `035a49b9893665a3eb41139e03b67271a0afd2ae1c6116f67abb57d9d41d42db`) | 129.45-181.75 s, one complete answer between two question cards, scaled to 1920x1080 | Public domain (US government work) | NASA's Goddard Space Flight Center |
| B-roll: sea-level globe (film) | NASA SVS 4853, sea surface height change 1992-2019 on a turning globe, https://svs.gsfc.nasa.gov/4853/, cut in by the run's B-roll stage | 41.6-45.1 s of the run's master | Public domain (US government work) | NASA's Scientific Visualization Studio |
| B-roll: data map | NASA SVS 5207, "Global Temperature Anomalies from 1880 to 2023" (2024-01-12), https://svs.gsfc.nasa.gov/5207/, file `2023GISTEMP_Map_HD.mp4` (1920x1080, 30 fps, 30 s, no audio, sha256 `888c5d450880de8fd0831a5809ce1c693108347ea0d98a3dde240a7de922a42e`) | whole file, as a B-roll insert | Public domain (US government work) | NASA's Scientific Visualization Studio; data provided by Robert B. Schmunk (NASA/GSFC GISS) |

Licence evidence: the SVS states "All of our content is in the public domain (unless otherwise noted)"
(https://svs.gsfc.nasa.gov/help/); neither item page notes an exception, and neither file carries music. Accessed
2026-12-09. The launch coverage falls under NASA's media guidelines (link below): NASA content is generally not subject
to copyright in the United States.

Short credit line used in the README:

> Footage in the loop: NASA / Kennedy Space Center (public domain). NASA does not endorse this project.

The Example section's detailed credit names NASA Goddard Space Flight Center / Scientific Visualization Studio and the
GISTEMP data.

Conditions kept, from NASA's media guidelines (https://www.nasa.gov/nasa-brand-center/images-and-media/): no NASA logo
or insignia is shown or added; the speaker's name and title appear in no Rushes graphic or caption, and in no text
beyond NASA's own source file name (the profile's lower third is off); nothing says or implies that NASA or the
speaker uses or endorses Rushes.

## How the files were made

`hero.webp`: the pictures are drawn at 3840x2160 and 60 fps, then scaled to 1600x900 at 20 fps and saved with Pillow
(quality 47, method 6). Every frame is a whole picture (`kmin=0, kmax=1`), because WebP's difference frames leave
blotches on flat dark areas.

`before-after.webp`:

1. The take folder: the interview trim as `take/cam.mp4` and the map as `take/screen-gistemp.mp4`, with the commands
   in `docs/how-to/reproduce-examples.md`.
2. `rushes run ./take --profile nasa-interview --profile-path examples/profiles`.
3. `python scripts/make_readme_demo.py take/_rushes/nasa-interview take/cam.mp4 docs/assets/demo --font <Inter variable
   font>` (the poster it also writes is not committed). The script reads the run's `work/edl.json` and `out/master.json`, maps every output frame
   to its source frame, and draws the labels with Inter (OFL-1.1; rendered into the pixels, the font file is not
   included).

Numbers in the README and in `docs/how-to/reproduce-examples.md` come from that run: `work/edl.json` (52.3 s source, 46.1 s output, 11 pieces) and `out/qa.json`
(integrated loudness -14.0 LUFS, true peak -2.8 dBTP); the raw take's -27.6 LUFS is ffmpeg's `ebur128` on `take/cam.mp4`.
