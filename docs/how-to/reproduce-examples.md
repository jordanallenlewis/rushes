# Reproduce and compare an example

Rushes keeps example media out of the repository. For an example you can download, a checked-in `media.toml` pins every
public source file by exact byte count and SHA-256; `SOURCE.md` carries its licence and attribution. No such example is
registered yet: `rushes examples list` says so. The [README example](#the-example-in-the-readme) below is made by hand.

List examples without using the network, then explicitly fetch one:

```bash
rushes examples list
rushes examples fetch <slug>
```

`fetch` is the only examples command that opens a network connection. It tries the official public HTTPS URL, then an
optional mirror, streams to `<name>.part`, verifies both pins, and atomically renames the file into the Rushes user
cache. It never writes media under the repository and never reads credentials. The command prints the cached path.

Run the example with its documented profile. Compare the resulting run folder with the small recorded artifacts:

```bash
rushes examples check <slug> <run>
rushes examples check <slug> <run> --json
```

The table reports `match`, `close`, or `differs`. Cut boundaries may move by two frames, kept-word overlap must be at
least 98%, every QA gate must pass, and integrated loudness may differ by 0.5 LU. Deterministic decision ids must be
equal. Titles and chapter names from an optional model tier are reported but never fail the comparison. When a run
belongs to a known example, `rushes doctor <run>` prints the check command as a hint.

## The example in the README

The before/after picture in the [README](../../README.md#example) is a reproducible example: one
complete, unscripted answer from a public-domain NASA science interview, 52 seconds with fillers, false starts, pauses and quiet audio, plus a 30-second temperature-map animation
as B-roll. Rushes edited it in one run with one profile, an earlier version of
[`examples/profiles/nasa-interview.toml`](../../examples/profiles/nasa-interview.toml). Today's version of that
profile draws no cards, so a new run has no link card and its numbers can differ from the table. The clip wipes between the raw take
and the same moment of the edit, and its strip marks the cuts across the raw take.

| | Raw take | Rushes |
|---|---|---|
| Length | 52.3 s | 46.1 s (10 cuts: pauses, fillers and a false start) |
| Loudness | -27.6 LUFS integrated | -14.0 LUFS, true peak -2.8 dBTP |
| Picture | as shot | background blur from a subject matte, slow push-ins, burned-in captions |
| B-roll | separate file | the map cut in when the speaker says "temperature anomalies", speaker in a corner card, a link card for the data source |

Footage: [NASA SVS 14553](https://svs.gsfc.nasa.gov/14553/) (the interview, 129.45-181.75 s) and
[NASA SVS 5207](https://svs.gsfc.nasa.gov/5207/) (the map), NASA Goddard Space Flight Center / Scientific
Visualization Studio, public domain (US government work); map data: NASA GISS GISTEMP. No NASA logo is shown or
added, and NASA does not endorse Rushes. Full provenance, hashes and credits: [docs/assets/demo/MANIFEST.md](../assets/demo/MANIFEST.md).

Re-make it from a checkout of this repository. `ffmpeg` range-seeks into NASA's file, so you download about the 52
seconds you need rather than the whole 5.9 GB interview. The profile uses word-level cuts, the filler aligner and the
subject matte, so install those extras and their models first (on a GPU with 10 GB or more, fetch the matte model
`rushes doctor` names instead of `birefnet-general-lite`):

```bash
pipx install --force "rushes[asr,align,face,serve,matte]"   # name every extra you use
rushes models fetch --core
rushes models fetch birefnet-general-lite
SVS=https://svs.gsfc.nasa.gov/vis
mkdir -p take
ffmpeg -y -ss 129.45 -to 181.75 -i "$SVS/a010000/a014500/a014553/Gavin_SVS_Final_Questions_2.mp4" \
  -vf scale=1920:1080 -c:v libx264 -crf 16 -c:a aac -b:a 256k take/cam.mp4
curl --fail --location -o take/screen-gistemp.mp4 "$SVS/a000000/a005200/a005207/2023GISTEMP_Map_HD.mp4"
rushes run ./take --profile nasa-interview --profile-path examples/profiles
rushes showcase ./take/_rushes/nasa-interview      # 60-90 s layer-by-layer reel of what each stage did
```

The before/after clip is built from that run by [`scripts/make_readme_demo.py`](../../scripts/make_readme_demo.py).

## Build the layer reel

After QA passes, build the deterministic 60-90 second progression:

```bash
rushes showcase <run>
rushes showcase <run> --length 75 --layers raw,cuts,audio,captions,final --out reel.mp4
```

Rushes selects high-change 3-8 second windows from the EDL, captions, moves, overlays, B-roll and sound decisions. It
uses the canonical order—raw, cuts, mastered audio, captions, moves, the combined matte/bokeh/camera-overlay layer,
the combined graphics/B-roll layer, soundscape, final—and omits a layer that the run profile switched off. Combined
labels are intentional: those stages cannot always be demonstrated independently from their shared output.

Each clip is content-addressed in the same user range-cache area used by heavy stages. Repeating the command is a
cache hit. The reel gets small labels and short crossfades, and `showcase.json` beside it records every layer, label,
window and cache result. A missing or failed `out/qa.json` refuses the command before it writes output.

See [the source-record template](../templates/SOURCE.md) when registering another example.
