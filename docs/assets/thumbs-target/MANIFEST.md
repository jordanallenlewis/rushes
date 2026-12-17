# Thumbnail reference set: provenance and licence

The quality bar for the thumbnails stage (#92, #281): three hand-built targets for each public benchmark take, each one
a `rushes.thumb-brief/1` brief (`brief.json`) plus the assets it names and its render (`target.jpg`, 1280x720).
`targets.json` lists the take, the source moment, the concept and whether the subject is a face.

Re-render one with:

```bash
python -m rushes.thumbs.compositor docs/assets/thumbs-target/nasa-2-degrees/brief.json out.png
```

`tests/test_thumbs_score.py` re-renders every brief, checks the render still matches `target.jpg`, scores it with the
feed-size scorer (`rushes.thumbs.score`) and fails when a deliberately weak version (flat plate, ungraded small subject,
long low-contrast headline) scores as high as any reference. `scripts/thumb_rank.py` puts a run's
`out/thumbnails.json` candidates on the same scale.

The briefs began from the thumbnails stage's own briefs for the same moments and were then adjusted by hand (subject
size, plate darkening behind the type, headline copy and colour, a different plate per concept). Retouch is off in
every brief so the render does not depend on the optional face landmark model.

## nasa-* (NASA public-domain interview)

| File | What | Licence | Source |
|---|---|---|---|
| `subject.jpg`, `subject-alpha.png` | The speaker's cut-out (BiRefNet portrait matte, the thumbnails stage's cut-out), downscaled to 60% | Public domain (US federal government work) | 4K frames of the interview the benchmark clip is cut from (NASA SVS item 14553, https://svs.gsfc.nasa.gov/14553/); `source_t` is the moment the thumbnails stage picked in the `nasa-interview` example take |
| `plate.jpg` in `nasa-2-degrees`, `nasa-finding-out` | 2023 temperature anomaly map frame, 1280x720 | Public domain | NASA SVS item 5207, https://svs.gsfc.nasa.gov/5207/ |
| `plate.jpg` in `nasa-ice-age` | Sea level change globe frame, 1280x720 | Public domain | NASA SVS item 4853, https://svs.gsfc.nasa.gov/4853/ |
| `brief.json`, `target.jpg` | Brief and its render | Public domain dedication (CC0-1.0) for the brief; the render carries the footage's credit | This repository |

Headlines are taken from what the speaker says in the clip ("over two degrees Fahrenheit", "a fifth of an ice age but in
the other direction", "2023 was the year of finding out").

Credit line (use it wherever these images appear):

> Footage: NASA Goddard Space Flight Center / Scientific Visualization Studio (public domain). NASA does not endorse Rushes.

The NASA media conditions in `examples/bench/MANIFEST.md` apply: no name or title of the speaker, no NASA logo, no
implied endorsement.

## sample-* (the CC0 sample take)

| File | What | Licence | Source |
|---|---|---|---|
| `subject.png`, `subject-alpha.png` | The take's moving block, cut out by colour threshold, 4% darker | CC0-1.0 | `examples/sample-take/take.mp4` at `source_t` |
| `plate.jpg` | The same frame with the block and the timer inpainted (OpenCV Telea), 1280x720 | CC0-1.0 | `examples/sample-take/take.mp4` at `source_t` |
| `brief.json`, `target.jpg` | Brief and its render | CC0-1.0 | This repository |

The sample take shows no person, so these three are object-led: the block is the subject, and the face-share rule does
not apply (`"face": false` in `targets.json`).
